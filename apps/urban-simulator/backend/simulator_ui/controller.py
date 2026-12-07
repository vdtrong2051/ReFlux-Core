"""Headless owner, independent of renderer. The Web transport is added in B."""
from traffic_engine.runtime import SimulationRuntime
from render_stream.frames import FrameEncoder
from maps.compiler.packages import real_metadata,verify_selected_package
ALLOWED={'NEW':{'start','select'},'STOPPED':{'start','select','reset'},'RUNNING':{'pause','reset','stop'},'PAUSED':{'resume','reset','stop'},'FAILED':{'stop'}}
class WorkspaceController:
    def __init__(self,catalog,factory,initial='m01'):
        self.catalog,self.factory=catalog,factory;self.adapters=[];self.select(initial)
    def select(self,key):
        if not isinstance(key,str) or key not in self.catalog:raise ValueError('unknown scenario')
        if hasattr(self,'runtime') and self.status not in ('NEW','STOPPED'):raise ValueError('stop before select')
        scenario,network=self.catalog[key]
        metadata=real_metadata(scenario) if hasattr(scenario,'config_file') else None
        heads=[]
        if metadata:
            from urban_world.live import signal_heads
            heads=signal_heads(scenario.config_file.parent/'network.net.xml',network.map.georeference)
        self.key=key;self.geometry=dict(map_id=network.map.map_id,map_hash=network.map.content_hash(),geometry_hash=network.geometry_hash(),asset='road_surfaces.json' if metadata else None)
        self.urban=None;self.heads=heads;self.encoder=FrameEncoder(network)
        def tracked(s):
            a=self.factory(s,len(self.adapters)+1);self.adapters.append(a);return a
        self.runtime=SimulationRuntime(scenario,tracked);self.frame=None
    @property
    def status(self):return self.runtime.status.value
    def state(self):
        snap=self.runtime.snapshot
        return dict(kind='state',status=self.status,scenario=self.key,tick=snap.session.tick if snap else 0,run_id=snap.session.run_id if snap else '',allowed=sorted(ALLOWED[self.status]),vehicle_count=len(snap.engine.vehicles) if snap and self.status in ('RUNNING','PAUSED') else 0)
    def catalog_message(self):
        rows=[]
        for key,(s,_) in self.catalog.items():
            meta=real_metadata(s) if hasattr(s,'config_file') else None
            rows.append(dict(key=key,label=(meta['label'] if meta else key)+((' / '+s.demand_profile) if getattr(s,'demand_profile',None) else '')))
        return rows
    def map_message(self):
        from urban_world.live import CATALOG
        return dict(kind='map',scenario=self.key,geometry=self.geometry,urban=None,signal_heads=self.heads,vehicle_catalog=CATALOG,catalog=self.catalog_message())
    def publish(self,snap):
        self.frame=self.encoder.encode_dict(snap)
        self.frame['signals']=[dict(id=s.signal_id,phase=s.phase_index,state=s.state) for s in snap.engine.signals]
        self.frame['min_expected']=snap.engine.min_expected
        event=getattr(self.runtime.engine,'event_engine',None)
        if event is not None:self.frame['c2_event']=event.view()
        return self.frame
    def command(self,msg):
        if not isinstance(msg,dict) or set(msg)-{'kind','action','request_id','scenario'} or msg.get('kind')!='control':raise ValueError('invalid control envelope')
        req=msg.get('request_id');action=msg.get('action')
        if not isinstance(req,str) or not req or len(req)>80 or action not in ALLOWED[self.status]:raise ValueError('invalid control request')
        if action=='select':self.select(msg.get('scenario'))
        elif action in ('start','reset'):
            s,n=self.catalog[self.key]
            if hasattr(s,'config_file') and real_metadata(s):verify_selected_package(s,n)
            snap=getattr(self.runtime,action)();self.encoder=FrameEncoder(n);self.publish(snap)
        elif action=='stop':self.runtime.stop();self.frame=None
        else:getattr(self.runtime,action)()
        return self.state()
    def step(self):
        if self.status!='RUNNING':raise RuntimeError('not running')
        return self.publish(self.runtime.step())
    def close(self):self.runtime.stop();self.frame=None
