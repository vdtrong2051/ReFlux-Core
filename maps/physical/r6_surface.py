"""Sample candidate lane footprints against actual fine road GLBs (no LOD approximation).
Checks XY support and modeled Z; not a survey-grade clearance certificate.
"""
from pathlib import Path
from collections import defaultdict,Counter
import math
import numpy as np
import shapely as sh
from shapely import STRtree
from . import r5_final as f
from .r6_overlay import root_box

CELL=1024

def utm(world):
    lon,lat,z=f.GEO.transform(*world.T);x,y=f.UTM.transform(lon,lat);return np.c_[x,y,z]

def triangles(path,mat):
    j,b=f.parse_glb(path);parts=[]
    for prim in j['meshes'][0]['primitives']:
        v=f.arr(j,b,prim['attributes']['POSITION']);
        if 'indices' in prim:raise ValueError('Unexpected indexed fine road GLB')
        q=utm(f.ecef(v,mat)).reshape(-1,3,3);a=q[:,1,:2]-q[:,0,:2];c=q[:,2,:2]-q[:,0,:2];den=a[:,0]*c[:,1]-a[:,1]*c[:,0];parts.append(q[abs(den)>1e-9])
    return np.concatenate(parts) if parts else np.empty((0,3,3))

def samples(row,lane):
    p=np.asarray(row['xyz_utm49n'],float);xy=p[:,:2];d=np.gradient(xy,axis=0);n=np.linalg.norm(d,axis=1);good=n>1e-8;d[good]/=n[good,None]
    if not good.all():
        valid=np.flatnonzero(good)
        if not len(valid):return p
        for i in np.flatnonzero(~good):d[i]=d[valid[np.argmin(abs(valid-i))]]
    side=np.c_[-d[:,1],d[:,0],np.zeros(len(p))];w=max(0.,float(lane['width_m'])/2-.15)
    return np.concatenate([p,p+side*w,p-side*w])

def check_points(tri,pts,tol_xy=.10):
    """Return min absolute Z difference to any actual triangle supporting XY."""
    result=np.full(len(pts),np.inf)
    if not len(tri) or not len(pts):return result
    poly=sh.polygons(tri[:,:,:2]);tree=STRtree(poly);points=sh.points(pts[:,:2]);pairs=tree.query(points,predicate='dwithin',distance=tol_xy)
    if not pairs.size:return result
    i,j=pairs;t=tri[j];q=pts[i];a=t[:,1]-t[:,0];b=t[:,2]-t[:,0];p=q-t[:,0];den=a[:,0]*b[:,1]-a[:,1]*b[:,0];u=(p[:,0]*b[:,1]-p[:,1]*b[:,0])/den;v=(a[:,0]*p[:,1]-a[:,1]*p[:,0])/den;z=t[:,0,2]+u*a[:,2]+v*b[:,2];np.minimum.at(result,i,abs(z-q[:,2]));return result

def validate_surfaces(out,meta,rows,lanes,tol_z=.45):
    out=Path(out);ts=out/meta['layers']['roads']['uri'];nodes=[(n,m) for n,m in f.visits(f.read(ts)['root']) if not Path(n['content']['uri']).stem.endswith('_far')];positions=[];owners=[];offset=0;groups=defaultdict(list);ranges={};report=[]
    accepted={'SOURCE_BOUND_CANDIDATE','INTERNAL_CANDIDATE_SURFACE_REVIEW','SPATIAL_CANDIDATE_REVIEW'}
    for k,r in rows.items():
        if r['status'] not in accepted:continue
        p=samples(r,lanes[k]);ranges[k]=(offset,offset+len(p));positions.append(p);offset+=len(p)
    if not positions:return dict(status='NO_CANDIDATE_LANES',lanes_checked=0,lanes_failed=0,samples=0,failed_samples=0,failed_lanes=[])
    p=np.concatenate(positions);best=np.full(len(p),np.inf);cells=np.floor(p[:,:2]/CELL).astype(int)
    for i,key in enumerate(cells):groups[tuple(key)].append(i)
    for idx,(node,mat) in enumerate(nodes):
        lo,hi=root_box(node);corners=np.array([[x,y,z] for x in [lo[0],hi[0]] for y in [lo[1],hi[1]] for z in [lo[2],hi[2]]]);world=corners@mat[:3,:3].T+mat[:3,3];q=utm(world);mn=q[:,:2].min(0)-.15;mx=q[:,:2].max(0)+.15;ids=[]
        for i in range(math.floor(mn[0]/CELL),math.floor(mx[0]/CELL)+1):
            for j in range(math.floor(mn[1]/CELL),math.floor(mx[1]/CELL)+1):ids.extend(groups.get((i,j),[]))
        if not ids:continue
        ids=np.asarray(ids,int);a=p[ids];ids=ids[((a[:,:2]>=mn)&(a[:,:2]<=mx)).all(1)]
        if not len(ids):continue
        tri=triangles((ts.parent/node['content']['uri']).resolve(),mat);z=check_points(tri,p[ids]);best[ids]=np.minimum(best[ids],z)
        if (idx+1)%50==0:print('[SURFACE]',idx+1,'/',len(nodes),flush=True)
    failed=[];passed=0;total_fail=0
    for k,(a,b) in ranges.items():
        x=best[a:b];bad=x>tol_z;count=int(bad.sum());r=rows[k];prev=r['status'];r['surface_qa']=dict(samples=len(x),failed=count,missing_xy=int(np.isinf(x).sum()),max_z_error_m=float(x[np.isfinite(x)].max()) if np.isfinite(x).any() else None,xy_tolerance_m=.10,z_tolerance_m=tol_z)
        if count:
            r['status']='MESH_SURFACE_CONFLICT';total_fail+=count;indices=np.flatnonzero(bad)[:12];failed.append(dict(lane_id=k,road_id=r.get('road_id'),previous_status=prev,**r['surface_qa'],failed_points=p[a:b][indices].tolist()))
        elif prev=='SOURCE_BOUND_CANDIDATE':r['status']='SOURCE_SURFACE_PASS';passed+=1
        elif prev=='INTERNAL_CANDIDATE_SURFACE_REVIEW':r['status']='INTERNAL_SURFACE_PASS';passed+=1
        else:r['status']='SPATIAL_SURFACE_PASS_ID_REVIEW';passed+=1
    return dict(status='PASS_SAMPLED_SURFACE' if not failed else 'REVIEW_REQUIRED',lanes_checked=len(ranges),lanes_passed=passed,lanes_failed=len(failed),samples=len(p),failed_samples=total_fail,failed_lanes=failed)
