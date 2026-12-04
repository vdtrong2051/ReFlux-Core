"""FastAPI application factory. Loopback only; read-only simulator integration."""
import asyncio
import contextlib
import logging
import math
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Annotated
from fastapi import FastAPI, HTTPException, Query, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware
from shared.contracts.observer_v1 import encode, encode_wire, MAX_BYTES
from .storage import Store
from .telemetry import ReadModel, follow
from .perception_api import PerceptionReadModel, follow_perception, install_perception_routes

LOG=logging.getLogger(__name__)
ID=Annotated[str,StringConstraints(min_length=1,max_length=80,pattern=r'^[A-Za-z0-9_.:-]+$')]
Kind=Literal['IOC','EDGE_STATION','COMMAND_UAV','SIGNAL_UAV','GUIDE_UAV','SCOUT_UAV','GROUND_INFRASTRUCTURE','ZONE']

@dataclass(frozen=True)
class Settings:
    db:Path
    observer_port:int=8766
    origins:tuple=('http://127.0.0.1:5173','http://localhost:5173')

    def __post_init__(self):
        if not 1<=self.observer_port<=65535:raise ValueError('invalid port')

class SpatialInput(BaseModel):
    model_config=ConfigDict(extra='forbid', strict=True)
    map_id: str=Field(min_length=1,max_length=256)
    map_revision: str=Field(min_length=1,max_length=256)
    map_hash: str=Field(pattern=r'^[a-f0-9]{64}$')
    shape: Literal['point','rectangle']
    coordinates: list[float]=Field(min_length=2,max_length=4)

    @model_validator(mode='after')
    def validate_shape(self):
        p=self.coordinates
        if not all(math.isfinite(x) and abs(x)<=1e8 for x in p):raise ValueError('invalid coordinates')
        if self.shape=='point' and len(p)!=2:raise ValueError('point needs x,y')
        if self.shape=='rectangle' and (len(p)!=4 or p[2]-p[0]<1 or p[3]-p[1]<1):raise ValueError('rectangle needs ordered corners and sides >= 1m')
        return self


class RegistryInput(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    kind:Kind
    name:str=Field(min_length=1,max_length=120)
    parent_id:ID|None=None
    zone_id:ID|None=None
    availability:Literal['AVAILABLE','UNAVAILABLE','UNKNOWN']='UNKNOWN'
    capabilities:list[Annotated[str,StringConstraints(min_length=1,max_length=80)]]=Field(default_factory=list,max_length=32)
    spatial: SpatialInput|None=None

    @model_validator(mode='after')
    def spatial_kind(self):
        if self.spatial and (self.kind=='ZONE')!=(self.spatial.shape=='rectangle'):
            raise ValueError('zones require rectangles; other entities require points')
        return self


class TelemetryWire:
    """Cache only the latest immutable frame and metric JSON, not status/age."""
    def __init__(self):
        self.frame = self.metrics = None
        self.tail = ',"frame":null,"metrics":null}'

    def tail_for(self, frame, metrics):
        if frame is not self.frame or metrics is not self.metrics:
            tail = ',"frame":' + encode_wire(frame) + ',"metrics":' + encode_wire(metrics) + '}'
            if len(tail.encode('utf-8')) + 4096 > MAX_BYTES:
                raise ValueError('browser telemetry exceeds bound')
            self.frame, self.metrics, self.tail = frame, metrics, tail
        return self.tail

    def packet(self, status, frame, metrics):
        return '{"schema_version":1,"status":' + encode_wire(status) + self.tail_for(frame,metrics)


def create_app(settings:Settings):
    model=ReadModel()
    perception=PerceptionReadModel()
    @contextlib.asynccontextmanager
    async def lifespan(app):
        app.state.store=Store(settings.db)
        app.state.model=model
        app.state.store.event('service.start','local backend')
        task=asyncio.create_task(follow(model,f'ws://127.0.0.1:{settings.observer_port}/observe/v1'))
        perception_task=asyncio.create_task(follow_perception(perception,f'ws://127.0.0.1:{settings.observer_port}/perception/v1'))
        async def record():
            previous=None
            while True:
                status=model.status(); key=(status['state'],status['session_id'],status['run_id'])
                if key!=previous:
                    await asyncio.to_thread(app.state.store.event,'telemetry.state',encode(dict(state=key[0],session_id=key[1],run_id=key[2])))
                    LOG.info('telemetry_state=%s',key[0]);previous=key
                await asyncio.sleep(.2)
        monitor=asyncio.create_task(record())
        from .command_service import heartbeat_loop
        heartbeat=asyncio.create_task(heartbeat_loop())
        try:yield
        finally:
            for t in (task,monitor,heartbeat,perception_task):t.cancel()
            await asyncio.gather(task,monitor,heartbeat,perception_task,return_exceptions=True)
            app.state.store.event('service.stop','local backend')
    app=FastAPI(title='ReFlux Command Center',version='0.1.0',lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=['127.0.0.1','localhost','testserver'])
    app.add_middleware(CORSMiddleware,allow_origins=list(settings.origins),allow_methods=['GET','PUT','DELETE'],allow_headers=['Content-Type'])
    @app.middleware('http')
    async def local_writes(request,call_next):
        if request.method not in ('GET','HEAD','OPTIONS'):
            origin=request.headers.get('origin')
            if origin is not None and origin not in settings.origins:return JSONResponse({'error':{'code':'origin','message':'origin not allowed'}},403)
            if request.method=='PUT':
                if request.headers.get('content-type','').split(';')[0]!='application/json':return JSONResponse({'error':{'code':'content_type','message':'JSON required'}},415)
                size=request.headers.get('content-length')
                if size is None or not size.isdecimal() or int(size)>32768:return JSONResponse({'error':{'code':'body_size','message':'bounded JSON required'}},413)
        response=await call_next(request)
        if request.url.path in ('/api/v1/status','/api/v1/map','/api/v1/snapshot','/api/v1/metrics'):
            response.headers['X-ReFlux-Data-Mode']='LEGACY_DIAGNOSTIC'
        return response
    @app.exception_handler(RequestValidationError)
    async def validation(_request,exc):
        return JSONResponse({'error':{'code':'validation','message':'invalid request','fields':[{'loc':e['loc'],'msg':e['msg']} for e in exc.errors()]}},422)
    @app.exception_handler(HTTPException)
    async def http_error(_request,exc):return JSONResponse({'error':{'code':str(exc.status_code),'message':str(exc.detail)}},exc.status_code)
    @app.get('/health')
    async def health():return {'status':'ok','service':'command-center'}
    @app.get('/ready')
    def ready():
        with app.state.store.connect() as db:db.execute('SELECT 1').fetchone()
        return {'status':'ready','database_schema':2}
    @app.get('/api/v1/status')
    async def status():return model.status()
    @app.get('/api/v1/map')
    async def map_():return {'status':model.status(),'map':model.map}
    @app.get('/api/v1/snapshot')
    async def snapshot():return {'status':model.status(),'frame':model.frame}
    @app.get('/api/v1/metrics')
    async def metrics():return {'status':model.status(),'metrics':model.metrics}
    @app.get('/api/v1/registry')
    def registry():return app.state.store.list()
    @app.put('/api/v1/registry/{id_}')
    def put(id_:ID,data:RegistryInput):
        try:
            payload=data.model_dump()
            old=next((r for r in app.state.store.list() if r['id']==id_),None)
            if old and 'spatial' not in data.model_fields_set:
                payload['spatial']=old['spatial']
            if data.spatial:
                if not old or old['spatial']!=payload['spatial']:
                    m=model.map
                    if not m or any(getattr(data.spatial,k)!=m[k] for k in ('map_id','map_revision','map_hash')):
                        raise ValueError('spatial configuration must match the current canonical map')
            return app.state.store.put(id_,payload)
        except (ValueError,sqlite3.IntegrityError) as e:raise HTTPException(409,str(e)) from e
    @app.delete('/api/v1/registry/{id_}')
    def delete(id_:ID):
        try:app.state.store.delete(id_)
        except KeyError:raise HTTPException(404,'not found') from None
        except sqlite3.IntegrityError:raise HTTPException(409,'referenced entity') from None
        return {'deleted':id_}
    @app.get('/api/v1/events')
    def events(limit:int=Query(100,ge=1,le=500)):return app.state.store.history('events',limit)
    @app.get('/api/v1/audit')
    def audit(limit:int=Query(100,ge=1,le=500)):return app.state.store.history('audit',limit)
    clients=0
    wire=TelemetryWire()
    @app.websocket('/api/v1/telemetry')
    async def telemetry(ws:WebSocket):
        nonlocal clients
        if ws.headers.get('host','').split(':')[0] not in ('localhost','127.0.0.1','testserver') or ws.headers.get('origin') not in (None,*settings.origins) or clients>=8:
            await ws.close(code=1008);return
        compact=ws.query_params.get('mode')=='compact'
        await ws.accept();clients+=1
        async def receive():
            event=await ws.receive()
            if event['type']!='websocket.disconnect':await ws.close(code=1008)
        reader=asyncio.create_task(receive())
        try:
            last=None; sent=0.; last_frame=object();last_map=object()
            while not reader.done():
                event=model.changed
                status=model.status()
                key=(model.seq,status['state'],status['session_id'],status['run_id'],status['tick'])
                if key!=last or time.monotonic()-sent>=.25:
                    last=key;sent=time.monotonic()
                    frame,map_data=model.frame,model.map
                    if compact:
                        map_id={k:map_data[k] for k in ('session_id','map_id','map_revision','map_hash','geometry_hash')} if map_data else None
                        header={'schema_version':1,'status':status,'map_identity':map_id}
                        if frame is last_frame and map_data is last_map:
                            raw=encode_wire({**header,'unchanged':True})
                        else:
                            raw=encode_wire(header)[:-1]+wire.tail_for(frame,model.metrics)
                        last_frame,last_map=frame,map_data
                    else:
                        raw=wire.packet(status,frame,model.metrics)
                    await asyncio.wait_for(ws.send_text(raw),1)
                # Immediate publication wakeup; timer only for freshness/heartbeat.
                try:await asyncio.wait_for(event.wait(),max(0.,.25-(time.monotonic()-sent)))
                except TimeoutError:pass
        except Exception:pass
        finally:
            reader.cancel();await asyncio.gather(reader,return_exceptions=True);clients-=1
    from .command_service import install_routes
    install_routes(app,settings)
    install_perception_routes(app,perception,settings)
    from .graph_api import install_graph_routes
    graph=install_graph_routes(app,perception)
    from .cluster_api import install_cluster_routes
    install_cluster_routes(app,graph,perception)
    return app
