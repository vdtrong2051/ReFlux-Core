"""Metric native surfaces. XY is SUMO, Z is the accepted model datum."""
import math
from collections import defaultdict
import numpy as np

def require(ok,msg):
    if not ok: raise ValueError(msg)

def clean(points):
    out=[]
    for p in points:
        p=tuple(map(float,p))
        require(len(p)==3 and all(map(math.isfinite,p)),"nonfinite XYZ")
        if not out or math.dist(p,out[-1])>1e-7:
            if out and math.dist(p[:2],out[-1][:2])<=1e-7:
                require(abs(p[2]-out[-1][2])<=.02,"vertical-only native lane segment")
                continue
            out.append(p)
    return out

def area(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])

def normal(a,b):
    d=math.dist(a[:2],b[:2]);require(d>1e-8,"zero XY segment")
    return (-(b[1]-a[1])/d,(b[0]-a[0])/d)

def offset(p,n,v,z=0):
    return (p[0]+n[0]*v,p[1]+n[1]*v,p[2]+z)

def oriented(a,b,c):
    v=area(a,b,c)
    if abs(v)<1e-9:return None
    return (a,b,c) if v>0 else (a,c,b)

def strip(points,width):
    """Bounded bevels, independent of sharp-join angle; no long miter spikes.
    Quads contain their source centerline; bevel triangles close outside corners.
    """
    p=clean(points);require(len(p)>=2 and width>0,"empty lane or width")
    ns=[normal(a,b) for a,b in zip(p,p[1:])];h=width/2;result=[]
    for a,b,n in zip(p,p[1:],ns):
        l,r,ll,rr=offset(a,n,h),offset(a,n,-h),offset(b,n,h),offset(b,n,-h)
        result.extend(x for x in (oriented(l,r,ll),oriented(r,rr,ll)) if x)
    for v,a,b in zip(p[1:-1],ns,ns[1:]):
        for sign in (-1,1):
            t=oriented(v,offset(v,a,sign*h),offset(v,b,sign*h))
            if t:result.append(t)
    return result

def polygon_tris(rings,z=None):
    """Even-odd trapezoid tessellation, supports concavity and inner rings.
    Vertices are interpolated only along source polygon edges.
    """
    edges=[];ys=set()
    for ring in rings:
        p=clean(ring)
        if p and p[0]==p[-1]:p.pop()
        if len(p)<3:continue
        for a,b in zip(p,p[1:]+p[:1]):
            ys.update((a[1],b[1]))
            if abs(a[1]-b[1])>1e-9:
                if a[1]>b[1]:a,b=b,a
                edges.append((a,b))
    ys=sorted(ys);result=[]
    def at(e,y):
        a,b=e;t=(y-a[1])/(b[1]-a[1])
        return (a[0]+(b[0]-a[0])*t,y,float(z) if z is not None else a[2]+(b[2]-a[2])*t)
    for lo,hi in zip(ys,ys[1:]):
        if hi-lo<1e-9:continue
        mid=(lo+hi)/2
        active=sorted((e for e in edges if e[0][1]<mid<e[1][1]),key=lambda e:at(e,mid)[0])
        require(len(active)%2==0,"unclosed polygon scanline")
        for l,r in zip(active[::2],active[1::2]):
            a,b,c,d=at(l,lo),at(r,lo),at(r,hi),at(l,hi)
            for t in (oriented(a,b,c),oriented(a,c,d)):
                if t:result.append(t)
    return result

def wall(a,b,depth):
    c=(a[0],a[1],a[2]-depth);d=(b[0],b[1],b[2]-depth)
    return [(a,c,b),(b,c,d)]

def prism(rings,base,height):
    roof=polygon_tris(rings,base+height);out=list(roof)
    for ring in rings:
        p=clean(ring)
        if p and p[0]==p[-1]:p.pop()
        for a,b in zip(p,p[1:]+p[:1]):
            out.extend(wall((*a[:2],base+height),(*b[:2],base+height),height))
    return out

def within_xy(p,t,eps=1e-7):
    a,b,c=t;s=area(a,b,c)
    if abs(s)<1e-9:return False
    u=area(a,b,p)/s;v=area(b,c,p)/s;w=area(c,a,p)/s
    return min(u,v,w)>=-eps

def z_at(p,t):
    a,b,c=t;s=area(a,b,c)
    if abs(s)<1e-9:return None
    return (area(p,b,c)*a[2]+area(a,p,c)*b[2]+area(a,b,p)*c[2])/s

def bbox(t):
    return min(p[0] for p in t),min(p[1] for p in t),max(p[0] for p in t),max(p[1] for p in t)

def box_intersects(a,b):
    return a[0]<=b[2] and b[0]<=a[2] and a[1]<=b[3] and b[1]<=a[3]

def segments_intersect(a,b,c,d):
    if not box_intersects(bbox((a,b)),bbox((c,d))):return False
    return area(a,b,c)*area(a,b,d)<=1e-9 and area(c,d,a)*area(c,d,b)<=1e-9

def triangles_overlap(a,b):
    if not box_intersects(bbox(a),bbox(b)):return False
    if any(within_xy(p,b) for p in a) or any(within_xy(p,a) for p in b):return True
    return any(segments_intersect(x,y,u,v) for x,y in zip(a,a[1:]+a[:1]) for u,v in zip(b,b[1:]+b[:1]))

class RoadIndex:
    """Spatial hash of actual surface triangles; no source-coordinate snapping."""
    def __init__(self,cell=32):
        self.cell=cell;self.bins=defaultdict(list);self.triangles=[]
    def cells(self,b):
        s=self.cell
        for i in range(math.floor(b[0]/s),math.floor(b[2]/s)+1):
            for j in range(math.floor(b[1]/s),math.floor(b[3]/s)+1):yield i,j
    def add(self,t):
        i=len(self.triangles);self.triangles.append(t)
        for k in self.cells(bbox(t)):self.bins[k].append(i)
    def candidates(self,b):
        ids=set()
        for k in self.cells(b):ids.update(self.bins.get(k,()))
        return (self.triangles[i] for i in ids)
    def hits(self,t):
        return any(triangles_overlap(t,b) for b in self.candidates(bbox(t)))
    def heights(self,x,y):
        p=(x,y,0)
        return [z_at(p,t) for t in self.candidates((x,y,x,y)) if within_xy(p,t)]
    def ground_clear(self,x,y,r=1):
        t=((x-r,y-r,0),(x+r,y-r,0),(x+r,y+r,0),(x-r,y+r,0))
        for a in ((t[0],t[1],t[2]),(t[0],t[2],t[3])):
            for b in self.candidates(bbox(a)):
                if min(p[2] for p in b)<3.5 and triangles_overlap(a,b):return False
        return True

class Tiles:
    """ECEF-relative float32 tile positions, identical binary contract to old viewer."""
    def __init__(self,ref,folder,cell=512):
        self.ref=ref;self.folder=folder;self.cell=cell;self.groups=defaultdict(list);self.total=defaultdict(int)
    def add(self,layer,tri):
        a,b,c=tri
        if not all(math.isfinite(x) for p in tri for x in p):raise ValueError("nonfinite triangle")
        u=tuple(y-x for x,y in zip(a,b));v=tuple(y-x for x,y in zip(a,c))
        # Avoid np.cross per triangle: millions of tiny arrays are expensive.
        cross=(u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0])
        if sum(x*x for x in cross)<1e-14:return False
        i=math.floor((a[0]+b[0]+c[0])/(3*self.cell));j=math.floor((a[1]+b[1]+c[1])/(3*self.cell))
        self.groups[(layer,i,j)].extend(tri);self.total[layer]+=1
        return True
    def extend(self,layer,tris):
        for t in tris:self.add(layer,t)
    def write(self):
        from maps.canonical.model import sha
        import struct
        rows=[];self.folder.mkdir(parents=True,exist_ok=True)
        for (layer,i,j),pts in sorted(self.groups.items()):
            arr=np.asarray(pts,dtype=np.float64)
            origin=np.asarray(self.ref.ecef([(i+.5)*self.cell],[(j+.5)*self.cell],[0.]))[:,0]
            xyz=np.asarray(self.ref.ecef(arr[:,0],arr[:,1],arr[:,2])).T-origin
            f=xyz.astype("<f4");require(np.isfinite(f).all(),"tile nonfinite")
            err=float(np.max(np.linalg.norm(f.astype("f8")-xyz,axis=1)))
            require(err<.02,"tile precision lost")
            count=len(f);indices=np.arange(count,dtype="<u4")
            path=f"tiles/{layer}_{i}_{j}.bin";target=self.folder.parent/path
            with target.open("wb") as stream:
                stream.write(struct.pack("<II",count,count));stream.write(f.tobytes());stream.write(indices.tobytes())
            radius=float(np.max(np.linalg.norm(xyz,axis=1)))+1
            rows.append({"path":path,"origin":origin.tolist(),"radius":radius,"triangles":count//3,
                         "layer":layer,"sha256":sha(target),"tile_xy":[i,j],"max_quantization_error_m":err})
        return rows
