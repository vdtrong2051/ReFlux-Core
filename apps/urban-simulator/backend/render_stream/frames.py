"""Canonical full frames for a local Godot viewer. No extrapolation or traffic ownership."""
import math,json,time,threading
from shared.geospatial.coordinates import sumo_heading_to_godot_yaw

class FrameEncoder:
    def __init__(self,network):
        self.network=network;self.map=network.map;self.ref=self.map.georeference
        self.map_hash=self.map.content_hash();self.geometry_hash=network.geometry_hash()
        self.run_id=None;self.last_tick=-1
    def encode_dict(self,snapshot,complete=False):
        s=snapshot.session;e=snapshot.engine
        if (s.map_id,s.map_revision)!=(self.map.map_id,self.map.revision):raise ValueError('map mismatch')
        if s.simulation_ms!=e.simulation_ms:raise ValueError('clock mismatch')
        if self.run_id==s.run_id and s.tick<=self.last_tick:raise ValueError('stale snapshot')
        if self.run_id is not None and self.run_id!=s.run_id and s.tick!=0:raise ValueError('new run requires tick zero')
        rows=[];seen=set()
        for v in e.vehicles:
            if v.vehicle_id in seen:raise ValueError('duplicate ID')
            seen.add(v.vehicle_id)
            if v.lane_id not in self.map.lane_index:raise ValueError('unknown lane')
            if not math.isfinite(v.length_m) or v.length_m<=0:raise ValueError('invalid length')
            if not math.isfinite(v.speed_mps):raise ValueError('invalid speed')
            front=self.ref.sumo_to_godot(v.position_sumo);yaw=sumo_heading_to_godot_yaw(v.heading_deg)
            # Forward vector of model -Z rotated by yaw: (-sin(yaw), 0, -cos(yaw)).
            centre=(front[0]+math.sin(yaw)*v.length_m/2,front[1],front[2]+math.cos(yaw)*v.length_m/2)
            rows.append(dict(id=v.vehicle_id,lane_id=v.lane_id,type_id=v.type_id,front=list(front),centre=list(centre),yaw=yaw,length_m=v.length_m,speed_mps=v.speed_mps))
        data=dict(schema_version=1,kind='render_snapshot',source='SUMO',map_id=s.map_id,map_revision=s.map_revision,map_hash=self.map_hash,geometry_hash=self.geometry_hash,run_id=s.run_id,tick=s.tick,simulation_ms=e.simulation_ms,step_ms=s.step_ms,vehicles=rows,unavailable=list(e.unavailable),complete=bool(complete),sent_ms=time.time_ns()/1e6)
        self.run_id=s.run_id;self.last_tick=s.tick
        return data
    def encode(self,snapshot,complete=False):
        return json.dumps(self.encode_dict(snapshot,complete),separators=(',',':'),allow_nan=False)

class LatestFrame:
    """Bounded capacity one; consumers may skip intermediate full frames, never block engine."""
    def __init__(self):self.cv=threading.Condition();self.seq=0;self.frame=None;self.closed=False
    def publish(self,text):
        with self.cv:
            if self.closed:raise RuntimeError('stream closed')
            self.seq+=1;self.frame=text;self.cv.notify_all()
    def read_after(self,seq,timeout=5):
        with self.cv:
            self.cv.wait_for(lambda:self.seq>seq or self.closed,timeout)
            return (self.seq,self.frame) if self.seq>seq else None
    def close(self):
        with self.cv:self.closed=True;self.cv.notify_all()
