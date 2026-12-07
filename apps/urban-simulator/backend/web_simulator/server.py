"""Local web simulator. SUMO remains owned by one worker thread.
Observer compatibility retains original frame semantics; web receives geographic frames.
"""
import argparse, asyncio, concurrent.futures, json, os, queue, threading, time, uuid, math
from pathlib import Path
from contextlib import asynccontextmanager
from dataclasses import replace
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from maps.compiler.common import REGIONS
from maps.compiler.packages import load_package
from maps.compiler.web_geometry import Projection, read, sha
from maps.compiler.web_elevation import vehicle_height
from simulator_ui.controller import WorkspaceController
from simulator_ui.observer import Observer
from traffic_engine.sumo_adapter import SumoAdapter, SumoInstallation

class Owner:
    def __init__(self,data,web,logs,observer_port=8766):
        self.data,self.web,self.logs=map(Path,(data,web,logs));self.observer_port=observer_port
        self.q=queue.Queue(maxsize=16);self.stop_flag=threading.Event()
        self.lock=threading.Lock();self.state={'status':'NEW','scenario':None,'vehicle_count':0,'tick':0,'allowed':['select']};self.latest=None;self.heads=[];self.serial=0;self.error=None;self.controller=None;self.proj=None;self.map_key=None;self.event_positions=[]
        self.rules={};self.fatal=None;self.started=threading.Event();self.thread=threading.Thread(target=self.run,name='ReFlux-SUMO-owner',daemon=False)
    def maps(self):
        rows=[]
        for k,r in REGIONS.items():
            m=read(self.web/k/'manifest.json')
            rows.append(dict(key=k,label=m['label'],map_id=m['map_id'],profiles=['low','normal','peak','saturated'],events=list(r['events']),bounds=m['bounds']))
        return rows
    def catalog(self,k):
        m,s,n=load_package(self.data/k);d={k:(s,n)}
        for p in ('low','normal','peak','saturated'):d[k+'-'+p]=(replace(s,demand_profile=p),n)
        for case in REGIONS[k]['events']:
            for arm in ('b0','event'):d[k+'-c2-'+case+'-'+arm]=(replace(s,demand_profile='c2-'+case+'-'+arm),n)
        return d
    def factory(self,s,i):
        return SumoAdapter(s,SumoInstallation.from_environment(),self.logs/(uuid.uuid4().hex+'.log'))
    def select(self,cmd):
        k=cmd.get('map');p=cmd.get('profile','normal');event=cmd.get('event','');arm=cmd.get('arm','event')
        if k not in REGIONS or p not in ('low','normal','peak','saturated') or (event and event not in REGIONS[k]['events']) or arm not in ('b0','event'):raise ValueError('invalid selection')
        if self.controller and self.controller.status not in ('NEW','STOPPED'):raise ValueError('Kết thúc phiên trước khi đổi bản đồ')
        selected=k+('-c2-'+event+'-'+arm if event else '-'+p)
        d=self.catalog(k) if self.map_key!=k else self.controller.catalog
        if self.controller is None or self.map_key!=k:self.controller=WorkspaceController(d,self.factory,selected)
        else:self.controller.select(selected)
        self.map_key=k;manifest=read(self.web/k/'manifest.json');self.proj=Projection(manifest['coordinate_system']);self.rules=manifest.get('visual_elevation',{})
        ref=d[selected][1].map.georeference
        self.heads=[]
        for h in self.controller.heads:
            pos=ref.godot_to_sumo(h['position']);mount=ref.godot_to_sumo(h['mount'])
            x,y,z=pos;correct=vehicle_height(self.rules,h['from_lane'],(x,y,z-5.0))
            delta=correct[2]-(z-5.0)
            self.heads.append({**h,'position':self.proj.geo((x,y,z+delta)).tolist(),'mount':self.proj.geo((mount[0],mount[1],mount[2]+delta)).tolist()})
        self.event_positions=[]
        if event:
            plan=read(self.data/k/'events'/event/'plan.json')
            for row in plan['actions']:
                lane=d[selected][1].map.lane_index[row['lane_id']];pts=lane.geometry.points
                self.event_positions.append(dict(lane=row['lane_id'],position=self.proj.geo(pts[len(pts)//2]).tolist(),kind=row['kind']))
        self.latest=None
    def publish(self,observer,step_ms=0):
        c=self.controller
        if c is None:return
        state=c.state();state.update(map=self.map_key,step_wall_ms=step_ms,error=self.error)
        snap=c.runtime.snapshot
        frame=None
        if snap and c.status in ('RUNNING','PAUSED'):
            e=snap.engine
            vehicles=[]
            for v in e.vehicles:
                h=math.radians(v.heading_deg)
                x,y,z=v.position_sumo
                # front bumper -> model centre; preserve native vertical coordinate
                native=(x-math.sin(h)*v.length_m/2,y-math.cos(h)*v.length_m/2,z)
                p=self.proj.geo(vehicle_height(self.rules,v.lane_id,native)).tolist()
                vehicles.append(dict(id=v.vehicle_id,position=p,heading=v.heading_deg,type=v.type_id,length=v.length_m,speed=v.speed_mps,lane=v.lane_id))
            frame=dict(map=self.map_key,run_id=snap.session.run_id,tick=snap.session.tick,simulation_ms=e.simulation_ms,vehicles=vehicles,signals={s.signal_id:s.state for s in e.signals},event=(c.frame or {}).get('c2_event'),event_positions=self.event_positions)
        with self.lock:
            self.state=state;self.latest=frame;self.serial+=1
        observer.safe_publish(c)
    async def loop(self):
        observer=Observer()
        try:
            async with observer.listen(self.observer_port):
                self.started.set();deadline=time.monotonic()
                while not self.stop_flag.is_set():
                    try:cmd,f=self.q.get_nowait()
                    except queue.Empty:cmd=None
                    if cmd is not None:
                        try:
                            action=cmd.get('action');self.error=None
                            if action=='select':self.select(cmd)
                            else:
                                if self.controller is None:raise ValueError('Chọn bản đồ trước')
                                self.controller.command(dict(kind='control',action=action,request_id=uuid.uuid4().hex))
                            self.publish(observer);f.set_result(self.state.copy())
                        except Exception as exc:
                            self.error=str(exc);self.publish(observer);f.set_exception(exc)
                        deadline=time.monotonic()
                    if self.controller and self.controller.status=='RUNNING' and time.monotonic()>=deadline:
                        t=time.monotonic()
                        try:self.controller.step();self.publish(observer,(time.monotonic()-t)*1000)
                        except Exception as exc:self.error=str(exc);self.publish(observer)
                        deadline=max(deadline+.1,time.monotonic())
                    await asyncio.sleep(.005 if self.controller and self.controller.status=='RUNNING' else .025)
        finally:
            if self.controller:self.controller.close()
    def run(self):
        try:asyncio.run(self.loop())
        except BaseException as e:self.fatal=self.error=repr(e);self.started.set()
    def get(self):
        with self.lock:return dict(state=self.state.copy(),frame=self.latest,serial=self.serial,error=self.error)
    async def command(self,msg):
        if not self.thread.is_alive():raise RuntimeError(self.error or 'owner unavailable')
        f=concurrent.futures.Future();self.q.put_nowait((msg,f))
        return await asyncio.shield(asyncio.wrap_future(f))
    def close(self):
        self.stop_flag.set();self.thread.join(30)
        if self.thread.is_alive():raise RuntimeError('owner shutdown timeout')

class ReviewOwner(Owner):
    """Static visual workspace; no SUMO, TraCI, perception worker or observer socket."""
    def __init__(self,data,web,logs):
        super().__init__(data,web,logs,None)
    async def loop(self):
        self.started.set()
        while not self.stop_flag.is_set():
            await asyncio.sleep(.05)
    async def command(self,msg):
        if msg.get('action')!='select':raise ValueError('Map Review: SUMO is disabled')
        k=msg.get('map')
        if k not in REGIONS:raise ValueError('Unknown map')
        self.map_key=k
        def static_heads():
            from shared.geospatial.coordinates import GeoReference
            from urban_world.live import signal_heads
            manifest=read(self.web/k/'manifest.json')
            loc=manifest['coordinate_system'];proj=Projection(loc);rules=manifest.get('visual_elevation',{})
            ref=GeoReference(loc['projParameter'],tuple(map(float,loc['netOffset'].split(','))),(0,0,0))
            out=[]
            for h in signal_heads(self.data/k/'network.net.xml',ref):
                pos=ref.godot_to_sumo(h['position']);mount=ref.godot_to_sumo(h['mount'])
                x,y,z=pos;correct=vehicle_height(rules,h['from_lane'],(x,y,z-5.0));delta=correct[2]-(z-5.0)
                out.append({**h,'position':proj.geo((x,y,z+delta)).tolist(),'mount':proj.geo((mount[0],mount[1],mount[2]+delta)).tolist()})
            return out
        self.heads=await asyncio.to_thread(static_heads)
        with self.lock:
            self.state=dict(status='NEW',scenario=k,map=k,vehicle_count=0,tick=0,allowed=['select'],mode='MAP_REVIEW')
            self.serial+=1;self.error=None
        return self.state.copy()

def app_for(owner,frontend):
    @asynccontextmanager
    async def lifespan(app):
        owner.thread.start()
        await asyncio.to_thread(owner.started.wait,20)
        if not owner.thread.is_alive():raise RuntimeError(owner.error or 'owner startup failed')
        try:yield
        finally:await asyncio.to_thread(owner.close)
    app=FastAPI(lifespan=lifespan)
    def local(request):
        origin=request.headers.get('origin')
        if origin and origin not in ('http://'+request.headers.get('host',''),):raise HTTPException(403,'local origin required')
    @app.get('/ready')
    def ready():return {'status':'READY' if owner.thread.is_alive() else 'FAILED','launch_id':os.environ.get('REFLUX_LAUNCH_ID','')}
    @app.get('/api/v1/maps')
    def maps():return owner.maps()
    @app.get('/api/v1/maps/{key}/manifest')
    def manifest(key:str):
        if key not in REGIONS:raise HTTPException(404)
        return read(owner.web/key/'manifest.json')
    @app.get('/api/v1/maps/{key}/assets/{name}')
    def asset(key:str,name:str):
        if key not in REGIONS:raise HTTPException(404)
        path=owner.web/key/name
        if name not in ('environment.geojson','geometry_audit.json','scene_assets.json','structure_review.json') and not any(t['path']==name for t in read(owner.web/key/'manifest.json')['tiles']):raise HTTPException(404)
        if not path.is_file():raise HTTPException(404)
        return FileResponse(path,headers={'Cache-Control':'no-cache'})
    @app.get('/api/v1/simulation/status')
    def status():return owner.get()
    @app.get('/api/v1/simulation/heads')
    def heads():return {'map':owner.map_key,'heads':owner.heads}
    @app.post('/api/v1/simulation/control')
    async def control(request:Request):
        local(request);msg=await request.json()
        if not isinstance(msg,dict) or set(msg)-{'action','map','profile','event','arm'}:raise HTTPException(400,'invalid command')
        try:return await owner.command(msg)
        except Exception as e:raise HTTPException(409,str(e))
    @app.websocket('/ws/simulation')
    async def stream(ws:WebSocket):
        if ws.headers.get('origin') not in (None,'http://'+ws.headers.get('host','')):
            await ws.close(code=1008);return
        await ws.accept();last=-1
        async def watch_disconnect():
            while True:
                msg=await ws.receive()
                if msg["type"]=="websocket.disconnect":return
        reader=asyncio.create_task(watch_disconnect())
        try:
            while not reader.done() and not owner.stop_flag.is_set():
                d=owner.get()
                if d['serial']!=last:
                    await asyncio.wait_for(ws.send_json(d),2);last=d['serial']
                await asyncio.wait((reader,),timeout=.05)
        except (WebSocketDisconnect,RuntimeError,OSError,TimeoutError,asyncio.CancelledError):pass
        finally:
            reader.cancel()
            await asyncio.gather(reader,return_exceptions=True)
            try:await asyncio.wait_for(ws.close(),1)
            except (Exception,asyncio.CancelledError):pass
    app.mount('/',StaticFiles(directory=frontend,html=True),name='frontend')
    return app

def main():
    import uvicorn
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,required=True);p.add_argument('--web',type=Path,required=True);p.add_argument('--frontend',type=Path,required=True);p.add_argument('--logs',type=Path,required=True);p.add_argument('--port',type=int,default=8770);p.add_argument('--observer-port',type=int,default=8766);a=p.parse_args()
    os.environ['REFLUX_MAP_ROOT']=str(a.data.resolve());a.logs.mkdir(parents=True,exist_ok=True)
    owner=Owner(a.data,a.web,a.logs,a.observer_port)
    uvicorn.run(app_for(owner,a.frontend),host='127.0.0.1',port=a.port,workers=1,timeout_graceful_shutdown=5)
if __name__=='__main__':main()
