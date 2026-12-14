"""Tile-bounded planar corridor union. Sloped lanes use native XYZ strips.

A GEOS polygon union is a replacement surface, not a layer of additional
patches. The native network is never edited by this module.
"""
from __future__ import annotations
import collections, math
from shapely import union_all, set_precision, constrained_delaunay_triangles
from shapely.geometry import LineString, Point, box
from shapely.geometry.polygon import orient

GRID=.001
# Four grid units keep original lane mouths strictly inside the flat cap
# after precision reduction, clipping and union. No lateral widening.
END_PAD_M=4*GRID

def polys(g):
    if g.geom_type=="Polygon":
        if not g.is_empty and g.area>1e-9:yield g
    elif hasattr(g,"geoms"):
        for p in g.geoms:yield from polys(p)

def polygon_for(points,width):
    xy=[]
    for p in points:
        q=tuple(p[:2])
        if not xy or q!=xy[-1]:xy.append(q)
    if len(xy)<2:return Point(xy[0]).buffer(width/2,quad_segs=4)
    # Closed centerlines have no mouth: preserve their annular geometry.
    # For open centerlines extend the cap longitudinally, without modifying
    # native coordinates or lane width. Flat caps at the exact native point
    # are otherwise rounded inward by the 1 mm GEOS grid.
    if xy[0]!=xy[-1]:
        def outward(a,b):
            dx,dy=a[0]-b[0],a[1]-b[1]
            length=math.hypot(dx,dy)
            return (a[0]+END_PAD_M*dx/length,a[1]+END_PAD_M*dy/length)
        xy=[outward(xy[0],xy[1]),*xy,outward(xy[-1],xy[-2])]
    return LineString(xy).buffer(width/2,cap_style="flat",join_style="round",quad_segs=4)

class FlatCorridors:
    def __init__(self,lanes,cell=256,exclude=()):
        self.cell=cell;self.ids=set();self.groups=collections.defaultdict(list);self.stats=collections.Counter()
        excluded=set(exclude)
        for i,l in enumerate(lanes):
            if i%20000==0 and len(lanes)>20000:print("[CORRIDOR INPUT]",i,"/",len(lanes),flush=True)
            pts=l["shape_xyz_m"];w=float(l["width_m"])
            if l["id"] in excluded or not pts or w<=0 or max(p[2] for p in pts)-min(p[2] for p in pts)>1e-7:continue
            z=float(pts[0][2])
            # Keep exact native elevation, not a rounded road layer.
            if len(set(tuple(p[:2]) for p in pts))<2:continue
            g=set_precision(polygon_for(pts,w),GRID)
            if g.is_empty:continue
            self.ids.add(l["id"])
            x,y,u,v=g.bounds
            a0,a1=math.floor(x/cell),math.floor(u/cell)
            b0,b1=math.floor(y/cell),math.floor(v/cell)
            if a0==a1 and b0==b1:
                # Already snapped and wholly within this tile; an additional
                # overlay is unnecessary and can introduce rounding noise.
                self.groups[(z,a0,b0)].append(g)
                continue
            for a in range(a0,a1+1):
                for b in range(b0,b1+1):
                    clip=g.intersection(box(a*cell,b*cell,(a+1)*cell,(b+1)*cell),grid_size=GRID)
                    if clip.area>1e-9:self.groups[(z,a,b)].append(clip)
        self.stats["flat_lanes"]=len(self.ids)
        self.stats["tile_grade_groups"]=len(self.groups)

    def triangles(self):
        for n,(key,rows) in enumerate(sorted(self.groups.items())):
            z,a,b=key
            if n%100==0 and len(self.groups)>100:print("[CORRIDOR UNION]",n,"/",len(self.groups),flush=True)
            merged=union_all(rows,grid_size=GRID)
            self.stats["input_polygons"]+=len(rows)
            for p in polys(merged):
                self.stats["union_polygons"]+=1
                self.stats["preserved_holes"]+=len(p.interiors)
                tri=constrained_delaunay_triangles(p)
                area=0.
                for t in polys(tri):
                    area+=t.area
                    q=list(orient(t,sign=1.0).exterior.coords)[:-1]
                    if len(q)!=3:raise ValueError("nontriangle CDT result")
                    self.stats["triangles"]+=1
                    yield tuple((float(x),float(y),z) for x,y in q)
                if abs(area-p.area)>max(1e-6,p.area*1e-9):
                    raise ValueError(f"polygon coverage mismatch {key}: {area} vs {p.area}")

def lane_audit(canonical,geometry,ways=None):
    """Compare native lane cardinality per directional edge, not per whole way.

    The sum of edges along a way is not the number of parallel lanes.
    Unknown OSM counts are explicitly distinguished from verified counts.
    """
    edges=collections.defaultdict(lambda:collections.defaultdict(set))
    for l in geometry["lanes"]:
        if l["internal"]:continue
        for w in l.get("source_way_ids",()):
            edges[str(w)][l["edge"]].add(l["id"])
    wanted=set(str(w) for w in ways) if ways is not None else None
    result=[]
    for w in canonical["ways"]:
        wid=w["id"]
        if wanted is not None and wid not in wanted:continue
        by=edges.get(wid,{})
        counts={"forward":sorted({len(v) for k,v in by.items() if not k.startswith("-")}),
                "backward":sorted({len(v) for k,v in by.items() if k.startswith("-")})}
        intent=w["lanes"];directions=w["directions"];expected={}
        for d in ("forward","backward"):
            val=intent.get(d)
            if d in directions and val is None and len(directions)==1:val=intent.get("total")
            if val is not None:expected[d]=int(val)
        total=intent.get("total")
        if not by:status="NOT_IMPORTED"
        elif any(counts[d]!=[v] for d,v in expected.items()) or any(counts[d] for d in counts if d not in directions):status="MISMATCH"
        elif any(not counts[d] for d in directions):status="MISMATCH"
        elif total is not None and len(directions)==2 and intent.get("both_ways") in (None,0) and all(len(counts[d])==1 for d in directions):
            status="MATCH" if sum(counts[d][0] for d in directions)==total else "MISMATCH"
        elif len(expected)==len(directions):status="MATCH"
        else:status="UNSPECIFIED"
        result.append({"way":wid,"name":w["tags"].get("name"),"source_total":total,"source_directional":expected,
                       "native_counts":counts,"status":status,"native_edges":sorted(by)})
    return result

from maps.geometry.junctions import Reconstruction

class CorridorReconstruction(Reconstruction):
    corridor_mode=True
    def strip(self,l,pts,width,role):
        from maps.urban_scene import surface
        return surface.lane_strip(pts,width)
    def junction(self,j):
        # No raw junction polygon or convex hull. Native swept connections and
        # merged corridor polygons already represent valid movements.
        return [],"corridor_union"
    def record(self,j,reason,count,proposed=None):
        super().record(j,reason,count,proposed)
        if reason=="corridor_union":self.stats["reconstructed_junctions"]+=1
    def report(self):
        d=super().report()
        d["scope"]="tile-bounded flat corridor polygon union, native graded strips, no raw junction fill"
        return d
