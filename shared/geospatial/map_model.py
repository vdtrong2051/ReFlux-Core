"""Immutable validated derived map. IDs preserve SUMO lane/edge IDs verbatim.
Explicit connections, never infer topology from a geometric crossing.
"""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from shared.foundation.validation import (array, decode, encode, identifier, number, obj, require, text, version)
from .coordinates import GeoReference, vector
from .geometry import Polyline, PointConnector

@dataclass(frozen=True, slots=True)
class Lane:
    lane_id: str
    road_id: str
    width_m: float
    speed_limit_mps: float
    sumo_length_m: float
    geometry: Polyline | PointConnector

@dataclass(frozen=True, slots=True)
class Junction:
    junction_id: str
    position: tuple

@dataclass(frozen=True, slots=True)
class Road:
    road_id: str
    from_junction: str | None
    to_junction: str | None
    internal: bool

@dataclass(frozen=True, slots=True)
class Connection:
    from_lane: str
    to_lane: str
    via_lane: str | None

@dataclass(frozen=True, slots=True)
class Building:
    building_id: str
    footprint: tuple
    height_m: float | None

@dataclass(frozen=True, slots=True)
class Device:
    device_id: str
    kind: str
    position: tuple
    lane_id: str | None


def optional_id(v,name): return None if v is None else identifier(v,name)
def positive(v,name):
    v=number(v,name); require(v>0,f"{name}: must be positive"); return v

def unique(items, field):
    d={}
    for item in items:
        key=getattr(item,field); require(key not in d,f"Duplicate {field}: {key}"); d[key]=item
    return MappingProxyType(d)

@dataclass(frozen=True, slots=True, init=False)
class MapDefinition:
    map_id: str
    revision: str
    georeference: GeoReference
    roads: tuple
    lanes: tuple
    junctions: tuple
    connections: tuple
    buildings: tuple
    devices: tuple
    lane_index: object
    road_index: object
    junction_index: object

    def __init__(self,data):
        d=obj(data,("schema_version","map_id","revision","georeference","roads","lanes","junctions","connections","buildings","devices"),"map")
        version(d["schema_version"])
        set_=lambda k,v: object.__setattr__(self,k,v)
        set_("map_id",identifier(d["map_id"],"map_id")); set_("revision",identifier(d["revision"],"revision"))
        set_("georeference",GeoReference.from_dict(d["georeference"]))
        roads=[];lanes=[];junctions=[];connections=[];buildings=[];devices=[]
        for x in array(d["junctions"],"junctions"):
            x=obj(x,("junction_id","position"),"junction")
            junctions.append(Junction(identifier(x["junction_id"],"junction_id"),vector(x["position"],3,"junction position")))
        ji=unique(junctions,"junction_id")
        for x in array(d["roads"],"roads"):
            x=obj(x,("road_id","from_junction","to_junction","internal"),"road")
            require(type(x["internal"]) is bool,"internal must be bool")
            a,b=(optional_id(x[k],k) for k in ("from_junction","to_junction"))
            require(all(v is None or v in ji for v in (a,b)),"Unknown road junction")
            require(x["internal"] or (a is not None and b is not None),"External road needs junction endpoints")
            roads.append(Road(identifier(x["road_id"],"road_id"),a,b,x["internal"]))
        ri=unique(roads,"road_id")
        for x in array(d["lanes"],"lanes"):
            x=obj(x,("lane_id","road_id","width_m","speed_limit_mps","sumo_length_m","geometry"),"lane")
            r=identifier(x["road_id"],"road_id");require(r in ri,"Unknown lane road")
            length=positive(x["sumo_length_m"],"sumo_length_m");pts=tuple(array(x["geometry"],"geometry"))
            ident=identifier(x["lane_id"],"lane_id")
            # SUMO netconvert's zero-shape internal connector: preserve exact IDs and points.
            is_point=ri[r].internal and r.startswith(':') and ident.startswith(r+'_') and length==0.1 and len(pts)==2 and pts[0]==pts[1]
            geometry=PointConnector(pts) if is_point else Polyline(pts)
            lanes.append(Lane(ident,r,positive(x["width_m"],"width_m"),positive(x["speed_limit_mps"],"speed_limit_mps"),length,geometry))
        li=unique(lanes,"lane_id"); require(bool(li),"Map must have lanes")
        require({l.road_id for l in lanes}==set(ri),"Road has no lane")
        for x in array(d["connections"],"connections"):
            x=obj(x,("from_lane","to_lane","via_lane"),"connection")
            a,b=identifier(x["from_lane"],"from_lane"),identifier(x["to_lane"],"to_lane");v=optional_id(x["via_lane"],"via_lane")
            require(a in li and b in li and (v is None or v in li),"Unknown connection lane")
            require(v is None or (v not in (a,b) and ri[li[v].road_id].internal),"Invalid via lane")
            connections.append(Connection(a,b,v))
        require(len(set(connections))==len(connections),"Duplicate connection")
        for x in array(d["buildings"],"buildings"):
            x=obj(x,("building_id","footprint","height_m"),"building")
            p=tuple(vector(v,2,"footprint") for v in array(x["footprint"],"footprint"))
            require(len(set(p))>=3 and len(set(p))==len(p),"Footprint needs distinct vertices (unclosed ring)")
            area=sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(p,p[1:]+p[:1]))/2
            require(abs(area)>0,"Zero area footprint")
            h=None if x["height_m"] is None else positive(x["height_m"],"height_m")
            buildings.append(Building(identifier(x["building_id"],"building_id"),p,h))
        unique(buildings,"building_id")
        for x in array(d["devices"],"devices"):
            x=obj(x,("device_id","kind","position","lane_id"),"device")
            lane=optional_id(x["lane_id"],"lane_id");require(lane is None or lane in li,"Unknown device lane")
            devices.append(Device(identifier(x["device_id"],"device_id"),identifier(x["kind"],"kind"),vector(x["position"],3,"device position"),lane))
        unique(devices,"device_id")
        for name,values,key in (("roads",roads,lambda x:x.road_id),("lanes",lanes,lambda x:x.lane_id),("junctions",junctions,lambda x:x.junction_id),("connections",connections,lambda x:(x.from_lane,x.to_lane,x.via_lane or "")),("buildings",buildings,lambda x:x.building_id),("devices",devices,lambda x:x.device_id)):
            set_(name,tuple(sorted(values,key=key)))
        set_("lane_index",li);set_("road_index",ri);set_("junction_index",ji)

    def to_dict(self):
        return {"schema_version":1,"map_id":self.map_id,"revision":self.revision,"georeference":self.georeference.to_dict(),
            "roads":[{"road_id":x.road_id,"from_junction":x.from_junction,"to_junction":x.to_junction,"internal":x.internal} for x in self.roads],
            "lanes":[{"lane_id":x.lane_id,"road_id":x.road_id,"width_m":x.width_m,"speed_limit_mps":x.speed_limit_mps,"sumo_length_m":x.sumo_length_m,"geometry":[list(p) for p in x.geometry.points]} for x in self.lanes],
            "junctions":[{"junction_id":x.junction_id,"position":list(x.position)} for x in self.junctions],
            "connections":[{"from_lane":x.from_lane,"to_lane":x.to_lane,"via_lane":x.via_lane} for x in self.connections],
            "buildings":[{"building_id":x.building_id,"footprint":[list(p) for p in x.footprint],"height_m":x.height_m} for x in self.buildings],
            "devices":[{"device_id":x.device_id,"kind":x.kind,"position":list(x.position),"lane_id":x.lane_id} for x in self.devices]}

    def canonical_json(self): return encode(self.to_dict())
    def content_hash(self): return sha256(self.canonical_json().encode("utf-8")).hexdigest()
    def lane_successors(self,lane_id):
        require(lane_id in self.lane_index,"Unknown lane")
        # Follow the explicit internal lane if supplied. No geometric inference.
        return tuple(sorted({c.via_lane or c.to_lane for c in self.connections if c.from_lane==lane_id}))
    @classmethod
    def load(cls,path): return cls(decode(Path(path).read_bytes()))
    def save(self,path): Path(path).write_text(self.canonical_json()+"\n",encoding="utf-8")
