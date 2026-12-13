"""Elevation-aware planar overlay. Never move native vertices or merge decks."""
import math
from collections import Counter
from . import mesh as m

EPS=1e-8
def polygon_area(p):
    if len(p)<3:return 0.
    # Local origin avoids cancellation for projected coordinates.
    return abs(sum(m.area(p[0],a,b) for a,b in zip(p[1:-1],p[2:])))/2

def split(p,a,b):
    inside=[];outside=[]
    if not p:return inside,outside
    u=p[-1];du=m.area(a,b,u)
    for v in p:
        dv=m.area(a,b,v)
        if (du>=0)!=(dv>=0):
            t=du/(du-dv)
            q=tuple(x+(y-x)*t for x,y in zip(u,v))
            inside.append(q);outside.append(q)
        (inside if dv>=0 else outside).append(v)
        u,du=v,dv
    return inside,outside

def partition(p,clip):
    """Convex subject minus CCW triangle; retained pieces preserve subject Z."""
    outside=[]
    for a,b in zip(clip,clip[1:]+clip[:1]):
        p,q=split(p,a,b)
        if polygon_area(q)>EPS:outside.append(q)
        if polygon_area(p)<=EPS:return outside,[]
    return outside,p

def triangulate(p):
    # Clipping can repeat a vertex when the boundary passes through a corner.
    # Remove exact/near-exact duplicates, not meaningful geometry.
    q=[]
    for v in p:
        if not q or math.dist(v,q[-1])>1e-10:q.append(v)
    if len(q)>1 and math.dist(q[0],q[-1])<=1e-10:q.pop()
    p=q
    for i in range(1,len(p)-1):
        t=m.oriented(p[0],p[i],p[i+1])
        if t and abs(m.area(*t))>2*EPS:yield t

def positive_bbox(a,b):
    return min(a[2],b[2])-max(a[0],b[0])>EPS and min(a[3],b[3])-max(a[1],b[1])>EPS

class Surface:
    """Prioritize normal lanes, then internal movement envelopes, then junction fill.
    Clip only genuinely coplanar overlaps. Noncoplanar crossings survive unchanged.
    All emitted triangles (not invisible lane masks) enter the pose index.
    """
    def __init__(self,cell=12,tolerance=.075):
        self.index=m.RoadIndex(cell);self.tolerance=tolerance
        self.stats=Counter();self.examples=[];self.bounds=[];self.zbounds=[]
    def add(self,t):
        self.stats["input_triangles"]+=1
        t=m.oriented(*t)
        if t is None:return []
        pieces=[list(t)];bb=m.bbox(t)
        lo=min(p[2] for p in t);hi=max(p[2] for p in t)
        ids=set()
        for key in self.index.cells(bb):ids.update(self.index.bins.get(key,()))
        # Stable order; avoid repeatedly calculating bounds of clipped fragments.
        for idx in sorted(ids):
            ob=self.bounds[idx];oz0,oz1=self.zbounds[idx]
            if not positive_bbox(bb,ob):continue
            if lo>oz1+self.tolerance or oz0>hi+self.tolerance:continue
            old=self.index.triangles[idx]
            remaining=[]
            for p in pieces:
                if not positive_bbox(m.bbox(p),ob):remaining.append(p);continue
                # Fully covered convex pieces need no polygon splitting.
                if all(m.within_xy(v,old,eps=0.0) for v in p) and all(abs(v[2]-m.z_at(v,old))<=self.tolerance for v in p):
                    self.stats["removed_overlap_area_m2"]+=polygon_area(p)
                    self.stats["fast_containment"]+=1
                    continue
                outside,overlap=partition(p,old)
                if not overlap:remaining.append(p);continue
                dz=max(abs(q[2]-m.z_at(q,old)) for q in overlap)
                if dz>self.tolerance:
                    self.stats["noncoplanar_overlap_pairs"]+=1
                    if len(self.examples)<80:self.examples.append({"xyz":list(overlap[0]),"delta_z_m":dz})
                    remaining.append(p);continue
                self.stats["removed_overlap_area_m2"]+=polygon_area(overlap)
                remaining.extend(outside)
            pieces=remaining
            m.require(len(pieces)<=512,"pathological surface overlay fragmentation at "+str(t[0]))
            if not pieces:break
        out=[q for p in pieces for q in triangulate(p)]
        if not out:self.stats["fully_covered_triangles"]+=1
        for q in out:
            self.index.add(q);self.bounds.append(m.bbox(q))
            self.zbounds.append((min(v[2] for v in q),max(v[2] for v in q)))
        self.stats["output_triangles"]+=len(out)
        return out

def clip_building(tris,idx,base,height):
    """Clip a footprint only where a road overlaps its modeled vertical volume.
    Large conflicts are left for review. No invented shifts or new footprint area.
    """
    original=sum(polygon_area(t) for t in tris);kept=[]
    for t in tris:
        parts=[list(t)];bb=m.bbox(t)
        for road in idx.candidates(bb):
            if not positive_bbox(bb,m.bbox(road)):continue
            if min(p[2] for p in road)>base+height+.65 or max(p[2] for p in road)<base-.2:continue
            nxt=[]
            for p in parts:
                outside,overlap=partition(p,road)
                nxt.extend(outside if overlap else [p])
            parts=nxt
            if not parts:break
        kept.extend(q for p in parts for q in triangulate(p))
    remain=sum(polygon_area(t) for t in kept)
    return kept, max(0.,1-remain/original) if original else 1.

def clipped_prism(tris,base,height):
    # Roof triangles share a single plane. Extract exposed edges by splitting
    # collinear segments at all existing vertices before cancelling opposite edges.
    from collections import defaultdict
    def key(p):return (round(p[0],6),round(p[1],6))
    pts={key(p):p for t in tris for p in t};edges=Counter()
    for t in tris:
        yield tuple((x,y,base+height) for x,y,_ in t)
        for a,b in zip(t,t[1:]+t[:1]):
            u,v=key(a),key(b);dx=v[0]-u[0];dy=v[1]-u[1];den=dx*dx+dy*dy
            if den<1e-12:continue
            row=[(0.,u),(1.,v)]
            for q in pts:
                if q in (u,v):continue
                f=((q[0]-u[0])*dx+(q[1]-u[1])*dy)/den
                if 1e-7<f<1-1e-7 and abs((q[0]-u[0])*dy-(q[1]-u[1])*dx)<1e-6*math.sqrt(den):row.append((f,q))
            row.sort()
            for (_,p),(_,q) in zip(row,row[1:]):
                if p!=q:edges[(p,q)]+=1
    for (p,q),count in edges.items():
        if count>edges[(q,p)]:
            yield from m.wall((*p,base+height),(*q,base+height),height)

def lane_strip(points,width):
    """Use shared cross sections for ordinary bends, bounded bevel for sharp
    joins. Native vertices remain the center of every cross section."""
    p=m.clean(points)
    m.require(len(p)>=2 and width>0,"empty lane or width")
    normals=[m.normal(a,b) for a,b in zip(p,p[1:])]
    pairs=[]
    for i,v in enumerate(p):
        a,b=normals[max(i-1,0)],normals[min(i,len(normals)-1)]
        x,y=a[0]+b[0],a[1]+b[1];d=math.hypot(x,y)
        if d<1e-6:return m.strip(p,width)
        n=x/d,y/d;den=n[0]*b[0]+n[1]*b[1]
        # Limit miter amplification and avoid reversals / acute spikes.
        if den<.80:return m.strip(p,width)
        h=width/(2*den)
        pairs.append((m.offset(v,n,h),m.offset(v,n,-h)))
    result=[]
    for a,b,(l,r),(ll,rr) in zip(p,p[1:],pairs,pairs[1:]):
        if abs(a[2]-b[2])<1e-8:
            candidates=((l,r,ll),(r,rr,ll))
        else:
            # Include the source centerline as a constrained edge: miter
            # vertices are shifted horizontally but keep native vertex Z.
            candidates=((a,l,ll),(a,ll,b),(a,b,rr),(a,rr,r))
        local=[t for xyz in candidates if (t:=m.oriented(*xyz))]
        for f in (0.,.25,.5,.75,1.):
            q=tuple(u+(v-u)*f for u,v in zip(a,b))
            if not any(m.within_xy(q,t) and abs(m.z_at(q,t)-q[2])<=.01 for t in local):
                # Short/acute connectors can invert a miter quad. The original
                # segment/bevel envelope is source-native and covers its center.
                return m.strip(p,width)
        result.extend(local)
    return result

def lane_samples(l):
    p=m.clean(l["shape_xyz_m"])
    if len(p)<=1:return p
    # Preserve the exact existing acceptance sample policy.
    a,b=p[len(p)//2-1],p[len(p)//2]
    q=tuple((u+v)/2 for u,v in zip(a,b))
    return [q] if l["internal"] else [q,p[0],p[-1]]

# Display policy for effectively point-sized internal SUMO connectors.
# This is not a routing threshold, and does not change native positions.
POINT_CONNECTOR_MAX_LENGTH_M = .001
LOCAL_PRECISION_CAP_HALF_M = .01

def is_point_connector(l, points):
    return bool(l.get("internal") and points and
                sum(math.dist(a,b) for a,b in zip(points,points[1:]))
                <= POINT_CONNECTOR_MAX_LENGTH_M)

def point_connector_cap(points,width):
    """Use the existing collapsed-connector junction cap policy for sub-mm
    internal paths as well as exact coincident endpoints."""
    m.require(points and math.isfinite(width) and width>0,"invalid point connector")
    a,b=points[0],points[-1]
    x,y,z=(.5*(u+v) for u,v in zip(a,b))
    h=width/2
    ring=[(x+h*math.cos(k*math.pi/4),y+h*math.sin(k*math.pi/4),z) for k in range(8)]
    return m.polygon_tris([ring],z)

def _covered(assembly,q):
    return any(abs(h-q[2])<=.15 for h in assembly.index.heights(*q[:2]))

def _precision_cap(q,width,assembly):
    """Last-resort finite-area visual patch for a proven sub-mm native
    connector only. A tiny residual hole can be smaller than the polygon
    clipping area threshold. Do not accept an invisible triangle or weaken
    the coverage gate. A bounded coplanar patch is preferable to a lost
    connector. It is explicitly reported, not counted as a disjoint union.
    """
    x,y,z=q
    h=min(LOCAL_PRECISION_CAP_HALF_M,width/4)
    a,b,c,d=(x-h,y-h,z),(x+h,y-h,z),(x+h,y+h,z),(x-h,y+h,z)
    tris=[t for t in (m.oriented(a,b,c),m.oriented(a,c,d)) if t]
    m.require(len(tris)==2 and all(abs(m.area(*t))>=1e-7 for t in tris),
              "microscopic connector cap not renderable")
    for t in tris:
        assembly.index.add(t)
        assembly.bounds.append(m.bbox(t))
        assembly.zbounds.append((z,z))
    assembly.stats["precision_caps"]+=1
    assembly.stats["precision_cap_area_m2"]+=sum(polygon_area(t) for t in tris)
    assembly.stats["output_triangles"]+=len(tris)
    return tris

def repair_source_segment(l,q,assembly):
    """Restore a missing native segment envelope, not an arbitrary fill disk.
    Only actual source triangles at the sample's original elevation are used.
    Overlay is applied again; success is decided on emitted surface, not intent.
    """
    p=m.clean(l["shape_xyz_m"])
    width=float(l["width_m"])
    if is_point_connector(l,p):
        # Only repair a sample on this exact point-like source path.
        m.require(min(math.dist(q,v) for v in p)<=POINT_CONNECTOR_MAX_LENGTH_M,
                  "point connector repair outside native source")
        if _covered(assembly,q):return []
        out=[]
        # First try the regular, elevation-aware junction cap.
        for tri in point_connector_cap(p,width):out.extend(assembly.add(tri))
        # If the remaining gap is below the clipping precision, emit a
        # finite-size patch centered on the true source sample, at its Z.
        if not _covered(assembly,q):
            out.extend(_precision_cap(q,width,assembly))
        return out
    if len(p)<2:return []
    candidates=[]
    for a,b in zip(p,p[1:]):
        dx,dy=b[0]-a[0],b[1]-a[1]
        den=dx*dx+dy*dy
        if den<=1e-16:continue
        f=max(0.,min(1.,((q[0]-a[0])*dx+(q[1]-a[1])*dy)/den))
        v=tuple(x+(y-x)*f for x,y in zip(a,b))
        if math.dist(v,q)<1e-5:candidates.append((a,b))
    out=[]
    for a,b in candidates:
        if is_point_connector(l,[a,b]):
            for tri in point_connector_cap([a,b],width):
                out.extend(assembly.add(tri))
            if not _covered(assembly,q):
                out.extend(_precision_cap(q,width,assembly))
        else:
            for tri in m.strip([a,b],width):
                out.extend(assembly.add(tri))
    return out
