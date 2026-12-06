"""One SUMO subprocess and TraCI connection per engine instance.
Only the owning runtime accesses this adapter. No raw signal write API in C3-A.
"""
import importlib, os, socket, subprocess, sys, math, time
from pathlib import Path
from .model import EngineState, SignalState, VehicleState
from shared.geospatial.coordinates import vector

class SumoInstallation:
    def __init__(self,home):
        self.home=Path(home).resolve(); self.tools=self.home/'tools'
        suffix='.exe' if os.name=='nt' else ''
        self.sumo=self.home/'bin'/('sumo'+suffix); self.netconvert=self.home/'bin'/('netconvert'+suffix)
        for f in (self.sumo,self.netconvert,self.tools/'traci/__init__.py',self.tools/'sumolib/__init__.py'):
            if not f.is_file(): raise FileNotFoundError(str(f))
    @classmethod
    def from_environment(cls):
        home=os.environ.get('SUMO_HOME')
        if not home: raise RuntimeError('SUMO_HOME must point to validated SUMO 1.28.0 installation')
        return cls(home)
    def api(self):
        if str(self.tools) not in sys.path: sys.path.insert(0,str(self.tools))
        traci=importlib.import_module('traci'); sumolib=importlib.import_module('sumolib')
        for m in (traci,sumolib):
            if not Path(m.__file__).resolve().is_relative_to(self.tools.resolve()): raise RuntimeError('TraCI/sumolib must come from SUMO_HOME/tools')
        return traci,importlib.import_module('traci.constants')

class SubscriptionManager:
    def __init__(self,vehicle,tc):
        self.vehicle=vehicle; self.tc=tc; self.subscribed=set()
        self.fields=(tc.VAR_POSITION3D,tc.VAR_SPEED,tc.VAR_ANGLE,tc.VAR_LANE_ID,tc.VAR_TYPE,tc.VAR_LENGTH)
    def collect(self):
        active=set(self.vehicle.getIDList()); self.subscribed.intersection_update(active)
        for vid in sorted(active-self.subscribed):
            self.vehicle.subscribe(vid,self.fields); self.subscribed.add(vid)
        data=self.vehicle.getAllSubscriptionResults() or {}; vehicles=[]; unavailable=[]; t=self.tc
        for vid in sorted(active):
            row=data.get(vid)
            if not row or any(k not in row for k in self.fields): unavailable.append(vid); continue
            pos=vector(row[t.VAR_POSITION3D],3,'SUMO position'); speed=float(row[t.VAR_SPEED]); angle=float(row[t.VAR_ANGLE]); length=float(row[t.VAR_LENGTH]); lane=row[t.VAR_LANE_ID]; kind=row[t.VAR_TYPE]
            if any(x<=-2**30 for x in pos) or not all(math.isfinite(x) for x in (speed,angle,length)) or speed<0 or length<=0 or not lane or not kind:
                unavailable.append(vid);continue
            vehicles.append(VehicleState(vid,pos,angle%360,speed,lane,kind,length))
        return tuple(vehicles),tuple(unavailable)

class SumoAdapter:
    def __init__(self,scenario,installation,log_file):
        self.scenario=scenario;self.installation=installation;self.log_file=Path(log_file)
        self.proc=None;self.conn=None;self.log=None;self.subs=None;self.version=None;self.exit_code=None;self.forced_shutdown=False;self.signal_subs=None;self.event_engine=None;self.simulation_subs=None;self.last_step_profile={};self.last_simulation_s=0.0
    def open(self):
        if self.proc is not None: raise RuntimeError('SUMO already opened')
        self._guard_route_history={}
        traci,tc=self.installation.api()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        self.log_file.parent.mkdir(parents=True,exist_ok=True);self.log=self.log_file.open('w',encoding='utf-8')
        try:
            s=self.scenario
            args=[str(self.installation.sumo),'-c',str(s.config_file),'--remote-port',str(port),'--seed',str(s.seed),'--step-length',str(s.step_ms/1000),'--no-step-log','true']
            event_plan=None
            if (getattr(s,'demand_profile',None) or '').startswith('c2-'):
                from scripts.gd1c2_events import resolve
                route,event_plan,arm=resolve(s)
                args.extend(['--route-files',str(route),'--time-to-teleport',str(event_plan['teleport_wait_s'])])
            elif getattr(s,'demand_profile',None) is not None:
                from scripts.gd1c1_demand import resolve
                args.extend(['--route-files',str(resolve(s))])
            self.proc=subprocess.Popen(args,cwd=s.config_file.parent,stdout=self.log,stderr=subprocess.STDOUT)
            self.conn=traci.connect(port=port,host='127.0.0.1',numRetries=30,proc=self.proc,waitBetweenRetries=.25)
            self.version=self.conn.getVersion()
            if self.version[0]!=22 or '1.28.0' not in self.version[1]: raise RuntimeError(f'SUMO/TraCI version differs from B09: {self.version}')
            self.subs=SubscriptionManager(self.conn.vehicle,tc)
            from .signal_subscriptions import SignalSubscriptions
            self.signal_subs=SignalSubscriptions(self.conn.trafficlight,tc)
            from .simulation_counters import SimulationCounters
            self.simulation_subs=SimulationCounters(self.conn.simulation,tc)
            if event_plan is not None:
                from scripts.gd1c2_events import EventEngine
                self.event_engine=EventEngine(self.conn,event_plan,arm)
            return self._collect(initial=True)
        except BaseException as exc:
            try:self.close()
            except Exception as cleanup:exc.add_note(f'SUMO cleanup: {cleanup}')
            raise
    def _collect(self,initial=False):
        c=self.conn; simulation=c.simulation
        t0=time.perf_counter();vehicles,unavailable=self.subs.collect();t1=time.perf_counter()
        signals=self.signal_subs.collect() if self.signal_subs is not None else tuple(SignalState(i,c.trafficlight.getProgram(i),c.trafficlight.getPhase(i),c.trafficlight.getRedYellowGreenState(i)) for i in sorted(c.trafficlight.getIDList()))
        t2=time.perf_counter()
        if self.simulation_subs is not None:
            seconds,departed,arrived,expected=self.simulation_subs.collect(initial)
        else:
            seconds=simulation.getTime();departed=() if initial else tuple(sorted(simulation.getDepartedIDList()));arrived=() if initial else tuple(sorted(simulation.getArrivedIDList()));expected=simulation.getMinExpectedNumber()
        ms=round(seconds*1000)
        if not math.isfinite(seconds) or abs(seconds*1000-ms)>1e-4: raise RuntimeError('noninteger simulation milliseconds')
        self.last_simulation_s=seconds
        self.last_step_profile.update(vehicles_ms=(t1-t0)*1000,signals_ms=(t2-t1)*1000,counters_ms=(time.perf_counter()-t2)*1000,counter_fallbacks=self.simulation_subs.fallbacks if self.simulation_subs is not None else 0)
        return EngineState(ms,vehicles,signals,departed,arrived,unavailable,expected)
    def step(self):
        if self.conn is None: raise RuntimeError('SUMO not connected')
        t0=time.perf_counter()
        if self.event_engine is not None:self.event_engine.advance(self.last_simulation_s)
        t1=time.perf_counter();self.conn.simulationStep();t2=time.perf_counter()
        self.last_step_profile={'event_ms':(t1-t0)*1000,'native_step_ms':(t2-t1)*1000}
        return self._collect()
    def close(self):
        error=None
        try:
            if self.conn is not None:
                try:self.conn.close(wait=False)
                except Exception as exc:error=exc
        finally:
            self.conn=None;self.subs=None;self.signal_subs=None;self.event_engine=None;self.simulation_subs=None;self._guard_route_history={}
            try:
                if self.proc is not None:
                    try:self.proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        self.forced_shutdown=True;self.proc.kill();self.proc.wait(timeout=5)
                    self.exit_code=self.proc.returncode
            finally:
                self.proc=None
                if self.log is not None:self.log.close();self.log=None
        if error is not None:raise RuntimeError('TraCI close failed') from error
        if self.forced_shutdown or self.exit_code not in (None,0):raise RuntimeError(f'SUMO shutdown not clean: {self.exit_code}')

    def set_route_guarded(self,vehicle_id,route):
        """R4 route mutation stays on the owner and validates driven history."""
        if self.scenario.map_revision!='r4' or self.conn is None:raise RuntimeError('R4 live owner required')
        from geometry_pipeline.r4_packages import verify,route_context
        folder=self.scenario.config_file.parent;meta,_=verify(folder)
        _,guard,edges,pairs=route_context(str(folder.resolve()),meta['files']['source_graph.json'],meta['files']['network.net.xml'])
        c=self.conn;old,index,history=self._guarded_route_history(vehicle_id)
        cls=c.vehicle.getVehicleClass(vehicle_id);route=list(route)
        if not route or route[0]!=old[index] or not guard.legal(cls,history+route):raise ValueError('route violates source history')
        allows,movement=self._live_route_permissions(cls,edges,pairs)
        if any(not any(allows(l.get('id')) for l in edges[k].findall('lane')) for k in route):raise ValueError('route violates live lane permissions')
        if any(not movement(x,y) for x,y in zip(route,route[1:])):raise ValueError('route has no live movement')
        c.vehicle.setRoute(vehicle_id,route)
        actual=list(c.vehicle.getRoute(vehicle_id));actual_index=c.vehicle.getRouteIndex(vehicle_id)
        # SUMO can retain the driven prefix. Compare the remaining route at its
        # native index, then anchor stored history there rather than duplicating it.
        if actual_index<0 or actual[actual_index:]!=route:raise RuntimeError('route native readback mismatch')
        self._guard_route_history[vehicle_id]=(history,tuple(actual),actual_index)
        return route

    def _guarded_route_history(self,vehicle_id):
        c=self.conn;old=list(c.vehicle.getRoute(vehicle_id));index=c.vehicle.getRouteIndex(vehicle_id)
        if index<0 or index>=len(old):raise ValueError('vehicle has not departed or route index invalid')
        if c.vehicle.getRoadID(vehicle_id).startswith(':'):raise ValueError('route mutation inside native junction is unavailable')
        if not hasattr(self,'_guard_route_history'):self._guard_route_history={}
        past,expected,anchor=self._guard_route_history.get(vehicle_id,([],tuple(old),0))
        if tuple(old)!=expected:raise ValueError('route changed outside guarded owner')
        if index<anchor:raise ValueError('native route index regressed')
        return old,index,list(past)+old[anchor:index]

    def _live_route_permissions(self,cls,edges,pairs):
        # Cache only inside one mutation, never across ticks/events. Search touches
        # reachable candidates instead of issuing 20k+ TraCI calls for every map.
        c=self.conn;cache={};movement_cache={}
        def permits(allowed,denied):
            return (not allowed or cls in allowed or 'all' in allowed) and cls not in denied and 'all' not in denied
        def allows(lid):
            if lid not in cache:cache[lid]=permits(c.lane.getAllowed(lid),c.lane.getDisallowed(lid))
            return cache[lid]
        def movement(left,right):
            key=(left,right)
            if key not in movement_cache:
                movement_cache[key]=any(permits(connection.get('allow','').split(),connection.get('disallow','').split()) and
                    allows(a.get('id')) and allows(b.get('id')) and
                    (not connection.get('via') or allows(connection.get('via')))
                    for a,b,connection in pairs.get(key,()))
            return movement_cache[key]
        return allows,movement

    def reroute_guarded(self,vehicle_id):
        if self.scenario.map_revision!='r4' or self.conn is None:raise RuntimeError('R4 live owner required')
        from geometry_pipeline.r4_packages import verify,route_context
        folder=self.scenario.config_file.parent;meta,_=verify(folder)
        _,guard,edges,pairs=route_context(str(folder.resolve()),meta['files']['source_graph.json'],meta['files']['network.net.xml'])
        c=self.conn;old,index,history=self._guarded_route_history(vehicle_id);cls=c.vehicle.getVehicleClass(vehicle_id)
        allowed,movement=self._live_route_permissions(cls,edges,pairs)
        route=guard.path(cls,history+[old[index]],old[-1],edge_allowed=lambda k:any(allowed(l.get('id')) for l in edges[k].findall('lane')),movement_allowed=movement)
        if route is None:raise ValueError('no legal live reroute')
        return self.set_route_guarded(vehicle_id,route)
