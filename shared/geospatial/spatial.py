"""Conservative AABB queries in SUMO metric space. Candidates, not exact polygon hits."""
from math import floor
from types import MappingProxyType
from shared.foundation.validation import number, require
from .coordinates import vector

class LaneSpatialIndex:
    def __init__(self, map_definition, cell_size_m=100.0, max_cells=100_000):
        self.cell_size_m=number(cell_size_m,"cell_size_m")
        require(self.cell_size_m>0,"cell size must be positive")
        require(type(max_cells) is int and max_cells>0,"invalid cell budget")
        self.max_cells=max_cells
        cells={};bounds={}
        budget=0
        for lane in map_definition.lanes:
            low,high=lane.geometry.bounds(); w=lane.width_m/2
            lo=(low[0]-w,low[1]-w,low[2]);hi=(high[0]+w,high[1]+w,high[2]);bounds[lane.lane_id]=(lo,hi)
            xs,ys=self._ranges(lo,hi)
            budget+=len(xs)*len(ys)
            require(budget<=max_cells,"Spatial index cell assignment budget exceeded")
            for i in xs:
                for j in ys: cells.setdefault((i,j),set()).add(lane.lane_id)
        self.cells=MappingProxyType({k:frozenset(v) for k,v in cells.items()})
        self.bounds=MappingProxyType(bounds)

    def cell_for(self,point):
        x,y,_=vector(point,3,"point")
        return floor(x/self.cell_size_m),floor(y/self.cell_size_m)

    def _ranges(self,lo,hi):
        a,b=self.cell_for(lo),self.cell_for(hi)
        nx,ny=b[0]-a[0]+1,b[1]-a[1]+1
        require(nx*ny<=self.max_cells,"Spatial query/geometry cell budget exceeded")
        return range(a[0],b[0]+1),range(a[1],b[1]+1)

    def query(self,low,high):
        lo,hi=vector(low,3,"query low"),vector(high,3,"query high")
        require(all(a<=b for a,b in zip(lo,hi)),"Reversed spatial bounds")
        xs,ys=self._ranges(lo,hi);ids=set()
        for i in xs:
            for j in ys: ids.update(self.cells.get((i,j),()))
        return tuple(sorted(k for k in ids if all(a<=d and c<=b for a,b,c,d in zip(lo,hi,*self.bounds[k]))))
