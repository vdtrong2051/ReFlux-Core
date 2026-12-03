"""Build metric triangle surfaces in Godot axes. No traffic state or collision inference.
Junction polygons are ear-clipped (simple polygons only); internal lanes retained in map,
not drawn as overlapping asphalt over the junction surface.
"""
from math import hypot, sqrt
from shared.foundation.validation import require


def cross2(a,b,c): return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])

def bounded_bevel_strip(points, width, normals):
    """Render-only fallback for pathological native lane bends.
    Segment quads and bounded bevels stay within the half-width of the source
    centreline; no miter spikes or modifications to canonical lane geometry.
    A near reversal can overlap its own asphalt; this is not a topology repair.
    """
    require(width>0 and len(normals)==len(points)-1,'Invalid bevel input')
    h=width/2
    def offset(p,n,sign):return (p[0]+sign*h*n[0],p[1]+sign*h*n[1],p[2])
    tris=[]
    for a,b,n in zip(points,points[1:],normals):
        l,r=offset(a,n,1),offset(a,n,-1)
        ll,rr=offset(b,n,1),offset(b,n,-1)
        tris.extend(((l,r,ll),(r,rr,ll)))
    for p,a,b in zip(points[1:-1],normals,normals[1:]):
        turn=a[0]*b[1]-a[1]*b[0]
        sign=-1 if turn>0 else 1
        l,r=offset(p,a,sign),offset(p,b,sign)
        # Exactly reversed segments already meet at their cross section.
        if abs(cross2(p,l,r))>1e-8:tris.append((p,l,r))
    return tris


def strip(points, width, *, bounded_joins=False):
    normals=[]
    for a,b in zip(points,points[1:]):
        dx,dy=b[0]-a[0],b[1]-a[1];d=hypot(dx,dy);require(d>1e-9,'Zero-length lane segment');normals.append((-dy/d,dx/d))
    pairs=[]
    for i,p in enumerate(points):
        n=normals[min(i,len(normals)-1)];a=normals[max(0,i-1)]
        sx,sy=n[0]+a[0],n[1]+a[1];d=hypot(sx,sy)
        if bounded_joins and d<=1e-6:return bounded_bevel_strip(points,width,normals)
        require(d>1e-6,'Reversal requires lane geometry repair')
        mx,my=sx/d,sy/d;den=mx*n[0]+my*n[1]
        if bounded_joins and den<=0.25:return bounded_bevel_strip(points,width,normals)
        require(den>0.25,'Sharp join requires lane geometry repair')
        h=width/2/den
        pairs.append(((p[0]+mx*h,p[1]+my*h,p[2]),(p[0]-mx*h,p[1]-my*h,p[2])))
    tris=[]
    for (l,r),(ll,rr) in zip(pairs,pairs[1:]):tris.extend(((l,r,ll),(r,rr,ll)))
    return tris


def polygon_triangles(points):
    p=[]
    for v in points:
        if not p or v[:2]!=p[-1][:2]:p.append(v)
    if len(p)>1 and p[0][:2]==p[-1][:2]:p.pop()
    # remove collinear vertices for stable ear clipping
    changed=True
    while changed and len(p)>3:
        changed=False
        for i in range(len(p)):
            if abs(cross2(p[i-1],p[i],p[(i+1)%len(p)]))<1e-8:
                p.pop(i);changed=True;break
    if len(p)<3:return []
    area=sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(p,p[1:]+p[:1]))
    if abs(area)<1e-8:return []
    if area<0:p.reverse()
    result=[];idx=list(range(len(p)))
    while len(idx)>3:
        for j,i in enumerate(idx):
            a,b,c=p[idx[j-1]],p[i],p[idx[(j+1)%len(idx)]]
            if cross2(a,b,c)<=1e-9:continue
            if any(min(cross2(a,b,p[k]),cross2(b,c,p[k]),cross2(c,a,p[k]))>=-1e-9 for k in idx if k not in (idx[j-1],i,idx[(j+1)%len(idx)])):continue
            result.append((a,b,c));idx.pop(j);break
        else:raise ValueError('Junction polygon is not triangulable; repair network')
    result.append(tuple(p[k] for k in idx));return result


def surface(kind, id_, triangles, ref):
    vertices=[];normals=[]
    for t in triangles:
        a,b,c=[ref.sumo_to_godot(p) for p in t]
        u=tuple(y-x for x,y in zip(a,b));v=tuple(y-x for x,y in zip(a,c));n=(u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]);d=sqrt(sum(x*x for x in n));require(d>1e-8 and abs(n[1])>1e-8,'Degenerate road triangle')
        # Godot front face is clockwise: geometric cross product points down.
        if n[1]>0:b,c=c,b;n=tuple(-x for x in n)
        vertices.extend((a,b,c));normals.extend((tuple(-x/d for x in n),)*3)
    return dict(kind=kind,id=id_,vertices=vertices,normals=normals)


def build_geometry(network):
    m=network.map;ref=m.georeference;surfaces=[];skipped=[]
    for l in m.lanes:
        if not m.road_index[l.road_id].internal:surfaces.append(surface('lane',l.lane_id,strip(l.geometry.points,l.width_m,bounded_joins=m.revision=='r2'),ref))
    for jid,p in network.junction_shapes:
        tris=polygon_triangles(p)
        if tris:surfaces.append(surface('junction',jid,tris,ref))
        else:skipped.append(jid)
    require(bool(surfaces),'No road surfaces')
    return dict(schema_version=1,map_id=m.map_id,map_hash=m.content_hash(),geometry_hash=network.geometry_hash(),surfaces=surfaces,skipped_degenerate_junctions=skipped)


def lane_distance(point, polyline):
    """3D distance to the lane centreline, not a map-matching algorithm."""
    result=float('inf')
    for a,b in zip(polyline,polyline[1:]):
        v=tuple(y-x for x,y in zip(a,b));w=tuple(y-x for x,y in zip(a,point));den=sum(x*x for x in v)
        t=max(0.,min(1.,sum(x*y for x,y in zip(v,w))/den))
        result=min(result,sqrt(sum((x-y-t*z)**2 for x,y,z in zip(point,a,v))))
    return result
