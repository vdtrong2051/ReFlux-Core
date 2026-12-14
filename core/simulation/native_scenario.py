"""Native scenario admission, lane-event planning and modeled lane sensors."""
from __future__ import annotations
from collections import defaultdict,deque
import math
from maps.native_compiler import native

CLASSES=("passenger","motorcycle","bus","truck")

def search(graph, start, end, forbidden=(), limit=20000):
    if start not in graph or end not in graph or start in forbidden or end in forbidden:return None
    forbidden=set(forbidden);todo=deque([start]);previous={start:None}
    while todo and len(previous)<=limit:
        a=todo.popleft()
        if a==end:
            path=[]
            while a is not None:path.append(a);a=previous[a]
            return list(reversed(path))
        for b in sorted(graph[a]):
            if b not in forbidden and b not in previous:
                previous[b]=a;todo.append(b)
    return None

def legal_path(graph,policy,cl,path):
    return bool(path) and all(a in graph for a in path) and all(b in graph[a] for a,b in zip(path,path[1:])) and not native.route_policy_violations(policy,cl,path)

def construction_pair(net,policy,source_edge):
    """Choose an actual same-OD detour, never fake a route by deleting an edge."""
    g=native.graphs(net)["passenger"]
    if source_edge not in g:raise ValueError("construction edge does not admit passenger")
    incoming=sorted(a for a,bs in g.items() if source_edge in bs and a!=source_edge)
    outgoing=sorted(b for b in g[source_edge] if b!=source_edge)
    for a in incoming[:16]:
        for b in outgoing[:16]:
            base=[a,source_edge,b]
            if a==b or not legal_path(g,policy,"passenger",base):continue
            alt=search(g,a,b,{source_edge})
            if legal_path(g,policy,"passenger",alt):return base,alt
    raise ValueError("no verified same-OD construction detour: "+source_edge)

def event_target(net,policy,old_plan):
    """Exact ID first; unique source-way/direction/lane-index mapping second.
    Do not guess between different split segments.
    """
    old=next(a["lane_id"] for a in old_plan["actions"] if a["kind"]=="class_close")
    eid,index=old.rsplit("_",1);way=eid.lstrip("-").split("#",1)[0]
    options=[]
    for e in net["normal"].values():
        name=e.get("id")
        if way not in net["ids"].get(name,[]) or name.startswith("-")!=eid.startswith("-"):continue
        for l in e.findall("lane"):
            if l.get("index")==index and native.permitted(l.attrib,"passenger"):
                options.append((name,l.get("id")))
    exact=[x for x in options if x[1]==old]
    options=exact or options
    if len(options)!=1:raise ValueError("construction target is missing/ambiguous; candidates "+str(options))
    edge,lane=options[0];base,alt=construction_pair(net,policy,edge)
    return {"kind":"class_close","edge":edge,"lane_id":lane,"classes":list(CLASSES),"start_s":3.0,"end_s":10.0,
            "source_lane":old,"base_path":base,"alternate_path":alt,"scope":"modeled short construction demonstration; not calibrated event"}

class ScheduledClosure:
    arm="event"
    def __init__(self,conn,plan):
        self.conn=conn;self.plan=dict(plan,case="construction");self.phase="PENDING";self.audit=[]
        self.original=None
    def advance(self,t):
        lane=self.conn.lane;lid=self.plan["lane_id"]
        if self.phase=="PENDING" and t>=self.plan["start_s"]:
            self.original=(tuple(lane.getAllowed(lid)),tuple(lane.getDisallowed(lid)))
            # If allowed is explicit, remove classes from it. Otherwise retain
            # all existing disallowed classes and add the event set.
            allowed,denied=self.original;closed=set(self.plan["classes"])
            if allowed:
                kept=set(allowed)-closed
                if kept:lane.setAllowed(lid,sorted(kept))
                else:lane.setDisallowed(lid,sorted(set(denied)|closed))
            else:lane.setDisallowed(lid,sorted(set(denied)|closed))
            after=set(lane.getAllowed(lid));blocked=set(lane.getDisallowed(lid))
            if not (closed<=blocked or after and not closed&after):raise RuntimeError("closure readback mismatch")
            self.phase="ACTIVE";self.audit.append({"phase":self.phase,"time_s":t,"lane":lid})
        if self.phase=="ACTIVE" and t>=self.plan["end_s"]:
            self.restore(t)
    def restore(self,t):
        if self.original is None or self.phase!="ACTIVE":return
        lane=self.conn.lane;lid=self.plan["lane_id"];a,d=self.original
        if a:lane.setAllowed(lid,list(a))
        else:lane.setDisallowed(lid,list(d))
        actual=(set(lane.getAllowed(lid)),set(lane.getDisallowed(lid)))
        if actual!=(set(a),set(d)):raise RuntimeError("restore readback mismatch")
        self.phase="RESTORED";self.audit.append({"phase":self.phase,"time_s":t,"lane":lid})

class NativeLaneSensors:
    """Modeled sensors on selected native lanes, not real roadside sensors.
    Truth input is private; observation exposes aggregate counts and TLS only.
    """
    def __init__(self,session,lanes,signal_ids,catalog=None,lane_shapes=None):
        self.identity={k:session[k] for k in ("session_id","run_id","map_id","map_revision","map_hash","geometry_hash")}
        self.lanes=tuple(sorted(set(lanes)));self.signal_ids=set(signal_ids)
        self.prev={};self.last=-1;self.rows=[];self.signals=[];self.notice=None;self.available=False
        self.catalog=catalog;self.lane_shapes=lane_shapes or {}
        self.sensor_specs=[d for d in catalog['devices'] if d['subtype'] in ('CCTV_CAMERA','RGBD_CAMERA','TRAFFIC_DETECTOR')] if catalog else []
        self.tls_devices={d['native_tls_id']:d['device_id'] for d in catalog['devices'] if d.get('native_tls_id')} if catalog else {}
    def update(self,session,snapshot,notice=None):
        if session["run_id"]!=self.identity["run_id"]:raise ValueError("sensor run mismatch")
        tick=session["tick"];state=snapshot.engine
        if tick<self.last:raise ValueError("sensor clock regression")
        if tick==self.last:return
        self.last=tick;self.notice=notice
        self.available=not state.unavailable
        if not self.available:self.prev={};self.rows=[];self.signals=[];return
        current=defaultdict(list)
        for v in state.vehicles:current[v.lane_id].append(v)
        dt=session["step_ms"]/1000
        rows=[]
        for lid in self.lanes:
            vs=current[lid];ids={v.vehicle_id for v in vs}
            arrivals=len(ids-self.prev.get(lid,set())) if tick else 0
            rows.append({"device_id":"sensor:"+lid,"lane_id":lid,"count":len(vs),
                         "speed_mps":sum(v.speed_mps for v in vs)/len(vs) if vs else None,
                         "halting_count":sum(v.speed_mps<.1 for v in vs),
                         "entries_this_tick":arrivals,"interval_s":dt,
                         "flow_veh_per_hour_instantaneous":arrivals*3600/dt,
                         "sample_tick":tick})
            self.prev[lid]=ids
        if self.catalog:
            def station(vehicle):
                pts=self.lane_shapes[vehicle.lane_id];best=None;acc=0.
                for a,b in zip(pts,pts[1:]):
                    delta=[b[i]-a[i] for i in range(3)];length=math.dist(a,b);den=length*length
                    t=max(0.,min(1.,sum((vehicle.position_sumo[i]-a[i])*delta[i] for i in range(3))/den)) if den else 0.
                    distance=sum((vehicle.position_sumo[i]-a[i]-t*delta[i])**2 for i in range(3));candidate=(distance,acc+t*length)
                    if best is None or candidate<best:best=candidate
                    acc+=length
                return best[1] if best else 0.
            rows=[];positions={}
            for spec in self.sensor_specs:
                matched={}
                for ref in spec['lane_segment_refs']:
                    for vehicle in current[ref['lane_id']]:
                        if vehicle.vehicle_id not in positions:positions[vehicle.vehicle_id]=station(vehicle)
                        if ref['start_m']<=positions[vehicle.vehicle_id]<=ref['end_m']:matched[vehicle.vehicle_id]=vehicle
                ids=set(matched);arrivals=len(ids-self.prev.get(spec['device_id'],set())) if tick else 0;self.prev[spec['device_id']]=ids
                rows.append({'device_id':spec['device_id'],'count':len(ids),'speed_mps':sum(v.speed_mps for v in matched.values())/len(ids) if ids else None,'halting_count':sum(v.speed_mps<.1 for v in matched.values()),'entries_this_tick':arrivals,'interval_s':dt,'flow_veh_per_hour_instantaneous':arrivals*3600/dt,'sample_tick':tick})
        self.rows=rows
        self.signals=[{"device_id":self.tls_devices.get(s.signal_id,"tls:"+s.signal_id),"native_tls_id":s.signal_id,"phase_index":s.phase_index,"state":s.state,"sample_tick":tick}
                      for s in state.signals if s.signal_id in self.signal_ids]
    def summary(self):
        return {"status":"AVAILABLE" if self.available else "UNAVAILABLE","source":"P_SIM_NATIVE_LANE",
                "identity":self.identity,"tick":self.last,"lane_sensor_count":len(self.sensor_specs) if self.catalog else len(self.lanes),
                "traffic":self.rows,"tls":self.signals,"road_notice":self.notice}
    def page(self,kind,offset,limit):
        if kind not in ("traffic","devices") or not 0<=offset or not 1<=limit<=100:raise ValueError("page range/kind")
        rows=self.rows if kind=="traffic" else self.rows+self.signals
        return {"status":"AVAILABLE" if self.available else "UNAVAILABLE","identity":self.identity,"tick":self.last,"total":len(rows),"items":rows[offset:offset+limit]}
    def close(self):self.prev.clear();self.rows=[];self.signals=[];self.available=False
