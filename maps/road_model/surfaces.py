"""A07/A09/A11/A13/A14 source-defined boundaries and tessellation."""
import numpy as np
from shapely.geometry import Polygon, LineString
from shapely import constrained_delaunay_triangles, union_all
from .alignment import sample_curve, norm

def transition_width(u,w0,w1):
    u=np.asarray(u,dtype=float)
    if np.any((u<0)|(u>1)) or min(w0,w1)<0:raise ValueError("invalid transition")
    return w0+(w1-w0)*(3*u**2-2*u**3)

def section_boundaries(curve,t,offsets):
    p=curve.evaluate(t);tan=norm(curve.derivative(t))
    n=np.stack((-tan[:,1],tan[:,0]),axis=-1)
    offsets=np.asarray(offsets,dtype=float)
    if offsets.ndim==1: offsets=offsets[:,None]
    return p[None,:,:]+offsets[...,None]*n[None,:,:]

def ring_surface(curve,width):
    if width<=0 or not curve.periodic:raise ValueError("invalid ring width/curve")
    t,xy=sample_curve(curve)
    b=section_boundaries(curve,t,[-width/2,width/2]);b[:,-1]=b[:,0]
    # Verify local offset regularity: the inner edge must not reverse as
    # curvature exceeds radius permitted by the full carriageway.
    tangent=norm(curve.derivative(t))
    for side in b:
        ds=np.diff(side,axis=0)
        if np.any(np.sum(ds*(tangent[:-1]+tangent[1:]),axis=1)<=1e-9):
            raise ValueError("offset cusp/reversal")
    a,c=map(Polygon,b)
    if not a.is_valid or not c.is_valid:raise ValueError("self-intersecting offset")
    outer,inner=sorted((a,c),key=lambda p:p.area,reverse=True)
    if inner.area<=.01 or not outer.contains(inner) or outer.boundary.intersects(inner.boundary):
        raise ValueError("no positive separated island")
    ring=Polygon(outer.exterior.coords,[inner.exterior.coords])
    if not ring.is_valid or not ring.covers(LineString(xy)):raise ValueError("invalid ring surface")
    return ring

def _corner(a,b,ta,tb,scale):
    # cubic with exact tangent directions at the junction mouths
    p0,p3=np.asarray(a),np.asarray(b)
    p1=p0+scale*np.asarray(ta);p2=p3-scale*np.asarray(tb)
    u=np.linspace(0,1,17)[:,None]
    return (1-u)**3*p0+3*(1-u)**2*u*p1+3*(1-u)*u**2*p2+u**3*p3

def junction_surface(ports):
    if len(ports)<3:raise ValueError("junction needs three or more distinct ports")
    ctr=np.mean([p.center[:2] for p in ports],axis=0)
    ordered=sorted(ports,key=lambda p:np.arctan2(p.center[1]-ctr[1],p.center[0]-ctr[0]))
    if len({p.id for p in ports})!=len(ports):raise ValueError("duplicate port")
    # Planar patch only; nonplanar junction requires explicit elevation patch.
    if max(p.center[2] for p in ports)-min(p.center[2] for p in ports)>1e-6:
        raise ValueError("nonplanar junction")
    for factor in (.28,.18,.1,.05):
        boundary=[]
        for p,q in zip(ordered,ordered[1:]+ordered[:1]):
            right,left=p.boundary[:,:2];nr,nl=q.boundary[:,:2]
            boundary.extend((right,left))
            d=np.linalg.norm(nr-left)
            if d<=1e-8:continue
            curve=_corner(left,nr,-norm(np.asarray(p.tangent)),norm(np.asarray(q.tangent)),factor*d)
            boundary.extend(curve[1:-1])
        poly=Polygon(boundary)
        if poly.is_valid and poly.area>0 and all(poly.covers(LineString(p.boundary[:,:2])) for p in ports):
            return poly
    raise ValueError("no feasible junction boundary for fixed ports")

def triangulate(poly):
    if not poly.is_valid or poly.area<=0:raise ValueError("invalid surface before triangulation")
    tris=list(constrained_delaunay_triangles(poly).geoms)
    if not tris or any(t.area<=0 or not poly.covers(t) for t in tris):
        raise ValueError("triangulation invalid")
    if abs(sum(t.area for t in tris)-poly.area)>max(1e-7,poly.area*1e-10):
        raise ValueError("triangulation area loss")
    return tris
