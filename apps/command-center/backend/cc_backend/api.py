"""FastAPI application factory. Loopback only; read-only simulator integration."""
import asyncio
import contextlib
import logging
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Annotated
from fastapi import FastAPI, HTTPException, Query, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware
from shared.contracts.observer_v1 import encode, encode_wire, MAX_BYTES
from .storage import Store
from .telemetry import ReadModel, follow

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

class RegistryInput(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    kind:Kind
    name:str=Field(min_length=1,max_length=120)
    parent_id:ID|None=None
    zone_id:ID|None=None
    availability:Literal['AVAILABLE','UNAVAILABLE','UNKNOWN']='UNKNOWN'
    capabilities:list[Annotated[str,StringConstraints(min_length=1,max_length=80)]]=Field(default_factory=list,max_length=32)


class TelemetryWire:
    """Cache only the latest immutable frame and metric JSON, not status/age."""
    def __init__(self):
        self.frame = self.metrics = None
        self.tail = ',"frame":null,"metrics":null}'

    def packet(self, status, frame, metrics):
        if frame is not self.frame or metrics is not self.metrics:
            tail = ',"frame":' + encode_wire(frame) + ',"metrics":' + encode_wire(metrics) + '}'
            if len(tail.encode('utf-8')) + 4096 > MAX_BYTES:
                raise ValueError('browser telemetry exceeds bound')
            self.frame, self.metrics, self.tail = frame, metrics, tail
        return '{"schema_version":1,"status":' + encode_wire(status) + self.tail


def create_app(settings:Settings):
    model=ReadModel()
    @contextlib.asynccontextmanager
    async def lifespan(app):
        app.state.store=Store(settings.db)
        app.state.model=model
        app.state.store.event('service.start','local backend')
        task=asyncio.create_task(follow(model,f'ws://127.0.0.1:{settings.observer_port}/observe/v1'))
        async def record():
            previous=None
            while True:
                status=model.status(); key=(status['state'],status['session_id'],status['run_id'])
                if key!=previous:
                    await asyncio.to_thread(app.state.store.event,'telemetry.state',encode(dict(state=key[0],session_id=key[1],run_id=key[2])))
                    LOG.info('telemetry_state=%s',key[0]);previous=key
                await asyncio.sleep(.2)
        monitor=asyncio.create_task(record())
        try:yield
        finally:
            for t in (task,monitor):t.cancel()
            await asyncio.gather(task,monitor,return_exceptions=True)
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
        return await call_next(request)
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
        return {'status':'ready','database_schema':1}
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
        try:return app.state.store.put(id_,data.model_dump())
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
        await ws.accept();clients+=1
        async def receive():
            event=await ws.receive()
            if event['type']!='websocket.disconnect':await ws.close(code=1008)
        reader=asyncio.create_task(receive())
        try:
            last=None; sent=0.
            while not reader.done():
                event=model.changed
                status=model.status()
                key=(model.seq,status['state'],status['session_id'],status['run_id'],status['tick'])
                if key!=last or time.monotonic()-sent>=.25:
                    last=key;sent=time.monotonic()
                    raw=wire.packet(status,model.frame,model.metrics)
                    await asyncio.wait_for(ws.send_text(raw),1)
                # Immediate publication wakeup; timer only for freshness/heartbeat.
                try:await asyncio.wait_for(event.wait(),max(0.,.25-(time.monotonic()-sent)))
                except TimeoutError:pass
        except Exception:pass
        finally:
            reader.cancel();await asyncio.gather(reader,return_exceptions=True);clients-=1
    return app
