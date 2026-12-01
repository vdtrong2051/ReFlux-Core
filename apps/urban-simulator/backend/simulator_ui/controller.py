"""Single-owner local session controller. All traffic state comes from C3-A."""
import json
from traffic_engine.runtime import RuntimeStatus, SimulationRuntime
from render_stream.frames import FrameEncoder
from geometry_pipeline.mesh import build_geometry

ALLOWED = {'NEW': {'start','select'}, 'STOPPED': {'start','select','reset'},
           'RUNNING': {'pause','reset','stop'}, 'PAUSED': {'resume','reset','stop'},
           'FAILED': {'stop'}}

class WorkspaceController:
    def __init__(self, catalog, factory, initial='cross'):
        self.catalog, self.factory = catalog, factory
        self.adapters = []
        self.select(initial)

    def select(self, key):
        if not isinstance(key,str) or key not in self.catalog: raise ValueError('unknown scenario')
        if hasattr(self,'runtime') and self.status not in ('NEW','STOPPED'):
            raise ValueError('stop simulation before selection')
        self.key = key
        scenario, network = self.catalog[key]
        self.geometry = build_geometry(network)
        self.urban = None
        self.heads = []
        if scenario.map_id=="urban-sandbox-01":
            from urban_world.world import build_world
            self.urban=build_world(network)
            from urban_world.live import signal_heads
            self.heads=signal_heads(scenario.config_file.parent/"sandbox.net.xml",network.map.georeference)
        self.encoder = FrameEncoder(network)
        def tracked(s):
            a = self.factory(s, len(self.adapters)+1)
            self.adapters.append(a)
            return a
        self.runtime = SimulationRuntime(scenario, tracked)
        self.frame = None

    @property
    def status(self): return self.runtime.status.value

    def state(self):
        snap = self.runtime.snapshot
        return dict(kind='state', status=self.status, scenario=self.key,
                    tick=snap.session.tick if snap else 0,
                    run_id=snap.session.run_id if snap else '',
                    allowed=sorted(ALLOWED[self.status]),
                    vehicle_count=len(snap.engine.vehicles) if snap and self.status in ('RUNNING','PAUSED') else 0)

    def map_message(self):
        from urban_world.live import CATALOG
        return dict(kind='map', scenario=self.key, geometry=self.geometry, urban=self.urban, signal_heads=self.heads, vehicle_catalog=CATALOG)

    def publish(self,snap):
        self.frame = json.loads(self.encoder.encode(snap))
        self.frame['signals'] = [dict(id=s.signal_id, phase=s.phase_index, state=s.state) for s in snap.engine.signals]
        self.frame['min_expected'] = snap.engine.min_expected
        return self.frame

    def command(self, msg):
        if not isinstance(msg,dict) or set(msg)-{'kind','action','request_id','scenario'} or msg.get('kind')!='control':
            raise ValueError('invalid control envelope')
        req = msg.get('request_id'); action = msg.get('action')
        if not isinstance(req,str) or not req or len(req)>80 or not isinstance(action,str):
            raise ValueError('invalid request')
        if action not in ALLOWED[self.status]: raise ValueError('action not allowed in current state')
        if action=='select': self.select(msg.get('scenario'))
        elif action in ('start','reset'):
            snap = getattr(self.runtime,action)()
            self.encoder = FrameEncoder(self.catalog[self.key][1])
            self.publish(snap)
        elif action=='stop': self.runtime.stop(); self.frame=None
        else: getattr(self.runtime,action)()
        return self.state()

    def step(self):
        if self.status!='RUNNING': raise RuntimeError('not running')
        return self.publish(self.runtime.step())

    def close(self):
        self.runtime.stop()
        self.frame=None
