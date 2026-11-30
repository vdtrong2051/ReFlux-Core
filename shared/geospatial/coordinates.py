"""SUMO planar metres (east,north,up) -> Godot (east,up,-north).

SUMO network offset is already included in TraCI positions. Never add it twice.
The projected CRS is metadata here; geographic conversion is injected by importer.
"""
from dataclasses import dataclass
from math import radians
from typing import Protocol
from shared.foundation.validation import array, number, obj, require, text

Vec3 = tuple[float, float, float]
Vec2 = tuple[float, float]

def vector(value, length, name):
    require(isinstance(value, (tuple,list)) and len(value)==length, f"{name}: expected {length} coordinates")
    return tuple(number(x,name) for x in value)

class Projection(Protocol):
    """Adapter for the exact CRS of the imported SUMO network, not a guessed CRS."""
    crs: str
    def forward(self, longitude: float, latitude: float) -> Vec2: ...
    def inverse(self, east: float, north: float) -> Vec2: ...

@dataclass(frozen=True, slots=True)
class GeoReference:
    crs: str
    net_offset: Vec2
    render_origin_sumo: Vec3

    def __post_init__(self):
        text(self.crs,"crs")
        object.__setattr__(self,"net_offset",vector(self.net_offset,2,"net_offset"))
        object.__setattr__(self,"render_origin_sumo",vector(self.render_origin_sumo,3,"render_origin_sumo"))

    @classmethod
    def from_dict(cls, value):
        d=obj(value, ("crs","net_offset","render_origin_sumo"),"georeference")
        return cls(d["crs"],d["net_offset"],d["render_origin_sumo"])

    def to_dict(self):
        return {"crs":self.crs,"net_offset":list(self.net_offset),"render_origin_sumo":list(self.render_origin_sumo)}

    def projected_to_sumo(self, point):
        x,y,z=vector(point,3,"projected position"); ox,oy=self.net_offset
        return vector((x+ox,y+oy,z),3,"SUMO position")

    def sumo_to_projected(self, point):
        x,y,z=vector(point,3,"SUMO position"); ox,oy=self.net_offset
        return vector((x-ox,y-oy,z),3,"projected position")

    def sumo_to_godot(self, point):
        x,y,z=vector(point,3,"SUMO position"); a,b,c=self.render_origin_sumo
        return vector((x-a,z-c,-(y-b)),3,"Godot position")

    def godot_to_sumo(self, point):
        x,y,z=vector(point,3,"Godot position"); a,b,c=self.render_origin_sumo
        return vector((x+a,b-z,y+c),3,"SUMO position")

    def geographic_to_sumo(self, lon, lat, height, projection: Projection):
        lon,lat=number(lon,"longitude"),number(lat,"latitude")
        require(-180<=lon<=180 and -90<=lat<=90,"Invalid longitude/latitude")
        require(projection.crs==self.crs and self.crs!="LOCAL_METRIC", "Projection CRS mismatch or local fixture")
        x,y=vector(projection.forward(lon,lat),2,"projected position")
        return self.projected_to_sumo((x,y,height))

    def sumo_to_geographic(self, point, projection: Projection):
        require(projection.crs==self.crs and self.crs!="LOCAL_METRIC", "Projection CRS mismatch or local fixture")
        x,y,z=self.sumo_to_projected(point)
        lon,lat=vector(projection.inverse(x,y),2,"geographic position")
        require(-180<=lon<=180 and -90<=lat<=90,"Invalid inverse longitude/latitude")
        return lon,lat,z

def sumo_heading_to_godot_yaw(heading_deg, model_forward_offset_rad=0.0):
    """SUMO clockwise from north; Godot model forward -Z; offset added in radians."""
    return -radians(number(heading_deg,"heading") % 360)+number(model_forward_offset_rad,"model offset")
