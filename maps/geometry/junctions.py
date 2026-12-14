"""Render-only reconstruction from native lane mouths and swept paths.

No raw junction polygon is used for eligible flat junctions. Grade transitions
retain their native strips. Roundabout clipping happens in build_roads.
"""
from __future__ import annotations
import collections
import math
from maps.urban_scene import mesh as m, surface as s

FLAT = 0.075
CLEARANCE = 4.15

def hull(points):
    pts=sorted(set((float(p[0]),float(p[1])) for p in points))
    if len(pts)<3:return []
    def half(rows):
        out=[]
        for p in rows:
            while len(out)>=2 and m.area(out[-2],out[-1],p)<=1e-8:
                out.pop()
            out.append(p)
        return out
    return half(pts)[:-1]+half(reversed(pts))[:-1]

def round_convex(poly, distance=.65):
    """Cut only a bounded portion of each convex corner; no overshooting spline."""
    if len(poly)<3:return poly
    out=[]
    for a,b,c in zip(poly[-1:]+poly[:-1],poly,poly[1:]+poly[:1]):
        da,db=math.dist(a,b),math.dist(b,c)
        if min(da,db)<.02:out.append(b);continue
        d=min(distance,.18*da,.18*db)
        u=tuple(b[k]+(a[k]-b[k])*d/da for k in (0,1))
        v=tuple(b[k]+(c[k]-b[k])*d/db for k in (0,1))
        for i in range(5):
            t=i/4
            out.append(tuple((1-t)**2*u[k]+2*t*(1-t)*b[k]+t*t*v[k] for k in (0,1)))
    return out

def rounded_strip(points,width):
    """Use round outer joins instead of miter spikes on planar bends.

    Sloped lanes retain exact original centerline-constrained triangulation.
    Segment quads cover native centers. Round sectors never exceed half-width.
    """
    p=m.clean(points)
    if len(p)<3 or max(v[2] for v in p)-min(v[2] for v in p)>1e-6:
        return s.lane_strip(p,width)
    turns=[]
    for a,b,c in zip(p,p[1:],p[2:]):
        da,db=math.dist(a[:2],b[:2]),math.dist(b[:2],c[:2])
        if min(da,db)<.02:return s.lane_strip(p,width)
        u=((b[0]-a[0])/da,(b[1]-a[1])/da)
        v=((c[0]-b[0])/db,(c[1]-b[1])/db)
        angle=math.atan2(u[0]*v[1]-u[1]*v[0],u[0]*v[0]+u[1]*v[1])
        if abs(angle)>math.radians(150):return s.lane_strip(p,width)
        if abs(angle)>1e-6:
            sign=-1 if angle>0 else 1
            start=math.atan2(u[0]*sign,-u[1]*sign)
            turns.append((b,start,angle))
    if not turns or max(abs(a) for _,_,a in turns)<math.radians(12):return s.lane_strip(p,width)
    result=[]
    for a,b in zip(p,p[1:]):result.extend(m.strip([a,b],width))
    r=width/2
    for b,start,angle in turns:
        n=max(2,math.ceil(abs(angle)/math.radians(12)))
        arc=[(b[0]+r*math.cos(start+angle*i/n),b[1]+r*math.sin(start+angle*i/n),b[2]) for i in range(n+1)]
        result.extend(t for a,c in zip(arc,arc[1:]) if (t:=m.oriented(b,a,c)))
    return result

def section(pts,end,width):
    a,b=(pts[-2],pts[-1]) if end else (pts[1],pts[0])
    n=m.normal(a,b)
    return b,[m.offset(b,n,width/2),m.offset(b,n,-width/2)]

def groups(angles,tolerance=math.radians(28)):
    if not angles:return 0
    angles=sorted(a%(2*math.pi) for a in angles)
    gaps=[b-a for a,b in zip(angles,angles[1:]+[angles[0]+2*math.pi])]
    return max(1,sum(g>=tolerance for g in gaps))

def near_segment(p,a,b,w):
    dx,dy=b[0]-a[0],b[1]-a[1];den=dx*dx+dy*dy
    t=max(0,min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/den)) if den else 0
    return max(0,math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy)-w/2)

class Reconstruction:
    def __init__(self,geo,protected=None):
        self.lanes={l["id"]:l for l in geo["lanes"]}
        self.lookup={(l["edge"],str(l["index"])):l["id"] for l in geo["lanes"]}
        self.by_from=collections.defaultdict(list)
        for c in geo["connections"]:
            a=self.lookup.get((c.get("from"),str(c.get("fromLane"))))
            b=self.lookup.get((c.get("to"),str(c.get("toLane"))))
            if a and b and not self.lanes[b]["internal"]:self.by_from[a].append((b,c.get("via")))
        reg=geo.get("structure_registry",{})
        self.merges=set(reg.get("merge_junctions",()))
        self.roles=reg.get("edge_roles",{})
        self.protected=protected
        self.stats=collections.Counter()
        self.examples=[];self.records=[]
    def strip(self,l,pts,width,role):
        if l["internal"] or role=="tunnel":
            return s.lane_strip(pts,width)
        result=rounded_strip(pts,width)
        return result
    def junction(self,j):
        if j["id"] in self.merges:return [],"structural_merge"
        if j.get("type")=="internal" or len(j.get("shape_xyz_m",()))<3:return None,"degenerate_or_internal"
        inc=[i for i in j.get("inc_lanes",()) if i in self.lanes and not self.lanes[i]["internal"]]
        ints=set(j.get("int_lanes",()))
        outgoing=set()
        for a in inc:
            for b,via in self.by_from.get(a,()):
                if not via or via in ints:outgoing.add(b)
        if not inc or not outgoing or not ints:return None,"unresolved_mouths"
        z=float(j["xyz_m"][2]);center=j["xyz_m"][:2]
        points=[];angles=[];segments=[]
        for ident,end in [(i,True) for i in inc]+[(i,False) for i in sorted(outgoing)]:
            l=self.lanes[ident];role=self.roles.get(l["edge"],"road")
            if role in ("ramp","bridge","tunnel"):return None,"grade_transition"
            pts=m.clean(l["shape_xyz_m"])
            if len(pts)<2:return None,"unresolved_mouths"
            p,mouth=section(pts,end,float(l["width_m"]))
            if abs(p[2]-z)>FLAT:return None,"grade_transition"
            other=pts[-2] if end else pts[1]
            if abs(other[2]-p[2])>FLAT:return None,"grade_transition"
            # Tangent points OUT of the junction; lane offsets must not be
            # mistaken for distinct road arms at a two-way split.
            dx,dy=other[0]-p[0],other[1]-p[1]
            angles.append(math.atan2(dy,dx))
            points.extend(mouth)
            segments.append((p,other,float(l["width_m"])))
        for ident in sorted(ints):
            l=self.lanes.get(ident)
            if not l:continue
            pts=m.clean(l["shape_xyz_m"]);width=float(l["width_m"])
            if any(abs(p[2]-z)>FLAT for p in pts):return None,"grade_transition"
            for a,b in zip(pts,pts[1:]):
                segments.append((a,b,width))
                n=m.normal(a,b)
                for v in (a,b):points.extend((m.offset(v,n,width/2),m.offset(v,n,-width/2)))
        if groups(angles)<3:return [],"swept_only"
        if not points or max(math.dist(v[:2],center) for v in points)>48:
            return [],"large_swept_only"
        poly=hull(points)
        if len(poly)<3:return [],"swept_only"
        # A hull may span a real median between separated approaches. Only
        # permit a new surface whose interior stays close to incident paths.
        xmin,ymin,xmax,ymax=m.bbox(poly)
        if (xmax-xmin)*(ymax-ymin)>3500:return [],"large_swept_only"
        raw=m.polygon_tris([[(*p[:2],z) for p in poly]],z)
        # Reject broad new plazas. The small gap limit is a model tolerance,
        # not a claim about a surveyed road width.
        for t in raw:
            a,b,c=t
            samples=[tuple((a[k]+b[k]+c[k])/3 for k in (0,1))]
            for u,v in ((a,b),(b,c),(c,a)):
                steps=max(1,math.ceil(math.dist(u[:2],v[:2])/2))
                samples.extend(tuple(u[k]+(v[k]-u[k])*i/steps for k in (0,1)) for i in range(steps+1))
            for q in samples:
                if min(near_segment(q,a,b,w) for a,b,w in segments)>2.25:
                    return [],"separated_mouths_swept_only"
        smooth=round_convex(poly)
        result=m.polygon_tris([[(*p,z) for p in smooth]],z)
        return result,"mouth_envelope"
    def safe_parts(self,t,index):
        """Subtract protected footprint and refuse new grade clashes."""
        bb=m.bbox(t);z=min(p[2] for p in t)
        parts=[list(t)]
        if self.protected:
            for other in self.protected.idx.candidates(bb):
                lo,hi,_=self.protected.tags[id(other)]
                if z<lo or z>hi or not s.positive_bbox(bb,m.bbox(other)):continue
                keep=[]
                for poly in parts:
                    outside,ov=s.partition(poly,other)
                    keep.extend(outside if ov else [poly])
                parts=keep
                if not parts:return []
                if len(parts)>128:return []
        out=[]
        for poly in parts:
            for tri in s.triangulate(poly):
                unsafe=False
                for other in index.candidates(m.bbox(tri)):
                    if not s.positive_bbox(m.bbox(tri),m.bbox(other)):continue
                    lo=min(v[2] for v in other);hi=max(v[2] for v in other)
                    if hi<=z-CLEARANCE or lo>=z+CLEARANCE or (lo>=z-FLAT and hi<=z+FLAT):continue
                    _,ov=s.partition(list(tri),other)
                    if not ov:continue
                    ds=[z-m.z_at(v,other) for v in ov]
                    if max(abs(d) for d in ds)>FLAT and not (min(ds)>=CLEARANCE or max(ds)<=-CLEARANCE):
                        unsafe=True;break
                if not unsafe:out.append(tri)
        return out
    def record(self,j,reason,count,proposed=None):
        self.stats[reason]+=1
        self.stats["emitted_junction_triangles"]+=count
        if reason=="mouth_envelope":self.stats["reconstructed_junctions"]+=1
        row={"id":j["id"],"method":reason,"emitted_triangles":count,"xyz":j["xyz_m"]}
        if proposed is not None:
            raw=j.get("shape_xyz_m",[])
            row["raw_area_m2"]=abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(raw,raw[1:]+raw[:1])))/2
            row["replacement_envelope_area_m2"]=sum(s.polygon_area(x) for x in proposed)
        self.records.append(row)
    def report(self):
        return {"stats":dict(self.stats),"junctions":self.records,
                "scope":"mouth-envelope replaces eligible raw junction fill; protected footprints and grades; structural swept fallback"}
