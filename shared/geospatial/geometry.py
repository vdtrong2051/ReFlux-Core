from dataclasses import dataclass
from math import dist
from bisect import bisect_right
from shared.foundation.validation import require, number
from .coordinates import vector, Vec3

@dataclass(frozen=True, slots=True)
class Polyline:
    points: tuple[Vec3, ...]

    def __post_init__(self):
        require(isinstance(self.points,(list,tuple)),"geometry: expected point array")
        p=tuple(vector(x,3,"geometry point") for x in self.points)
        require(len(p)>=2,"geometry needs at least two points")
        require(all(dist(a[:2],b[:2])>0 for a,b in zip(p,p[1:])),"geometry has zero horizontal segment")
        object.__setattr__(self,"points",p)

    def stations(self):
        """Geometric horizontal arc length, NOT SUMO logical lane position."""
        result=[0.0]
        for a,b in zip(self.points,self.points[1:]):
            result.append(number(result[-1]+dist(a[:2],b[:2]),"station"))
        return tuple(result)

    def sample(self, station_m):
        s=number(station_m,"station"); stations=self.stations()
        require(0<=s<=stations[-1],"station outside geometry")
        if s==stations[-1]: return self.points[-1]
        i=bisect_right(stations,s)-1
        t=(s-stations[i])/(stations[i+1]-stations[i])
        return tuple(a+(b-a)*t for a,b in zip(self.points[i],self.points[i+1]))

    def bounds(self):
        return tuple(min(p[i] for p in self.points) for i in range(3)), tuple(max(p[i] for p in self.points) for i in range(3))
