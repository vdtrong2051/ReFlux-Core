"""R3 display geometry refinement on accepted R2 Reconstruction. All coordinates are model values.
Source topology and building footprints are immutable. No SUMO, no network.
"""
from __future__ import annotations
import argparse, collections, json, math, shutil, time
from pathlib import Path
import numpy as np
import geopandas as gp
import shapely as sh
from shapely.geometry import Point, LineString, Polygon
from scipy.spatial import cKDTree
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import percentile_filter, gaussian_filter
import rasterio
from rasterio.warp import reproject, Resampling
from rasterio.transform import from_origin
from . import r1_bcd as b, r1_ef as e, r2

ROAD={'ground_road','HUE_RING','HUE_UPPER','HUE_APPROACH_CANDIDATE','generic_bridge'}
ELEVATED=ROAD-{'ground_road'}
def log(*a):print('[R3]',*a,flush=True)
def xy(t,o):
    q=np.asarray(t,dtype=float).reshape(-1,3,3)[:,:,[0,2,1]].copy();q[:,:,1]*=-1;q[:,:,:2]+=o;return q

def local(t,o):
    q=np.asarray(t,dtype=float).reshape(-1,3,3).copy();q[:,:,:2]-=o;q[:,:,1]*=-1;return q[:,:,[0,2,1]]

def area3(t):return np.linalg.norm(np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]),axis=1)*.5

def smoothstep(x):x=np.clip(x,0,1);return x*x*(3-2*x)

class Straightening:
    """Small, tapered lateral correction of near-straight ground ways, never source nodes.
    Protected junctions and rings; no change to topology or deliberate bends.
    """
    def __init__(self,roads):
        self.entries=[];self.selected=[];count=collections.Counter(n for r in roads for n in set(json.loads(r.profile_nodes_json)))
        for r in roads:
            if r.structure_role!='GROUND' or r.highway not in ('primary','secondary','tertiary','trunk','residential','unclassified'):continue
            if json.loads(r.tags).get('junction')=='roundabout':continue
            a=np.asarray(r.geometry.coords)[:,:2];d=a[-1]-a[0];L=np.linalg.norm(d)
            if len(a)<3 or L<30 or L/r.geometry.length<.997:continue
            u=d/L;n=np.array([-u[1],u[0]]);s=(a-a[0])@u;v=(a-a[0])@n
            if np.any(np.diff(s)<=1e-5) or not .18<=np.max(abs(v))<=1.6:continue
            # Every shared node remains exactly at its source position.
            nodes=json.loads(r.profile_nodes_json);anchors=np.array([s[i] for i,k in enumerate(nodes) if count[k]>1]+[0,L]);width=max(2.,r.width_m*.5+1.5)
            self.entries.append((a[0],u,n,s,v,anchors,width));self.selected.append(dict(road_id=r.road_id,length_m=float(L),max_source_deviation_m=float(np.max(abs(v))),geometry=LineString([a[0],a[-1]])))
        self.shapes=[x['geometry'].buffer(ent[-1]+2) for x,ent in zip(self.selected,self.entries)]
        self.tree=sh.STRtree(self.shapes)
    def transform(self,points):
        p=np.asarray(points,dtype=float);flat=p.reshape(-1,2);out=flat.copy()
        if not self.entries or not len(flat):return out.reshape(p.shape)
        # At overlapping correction fields use strongest weight, not accumulated movement.
        pairs=self.tree.query(sh.points(flat),predicate='intersects');best=np.zeros(len(flat))
        for k in np.unique(pairs[1]):
            ix=pairs[0,pairs[1]==k];a,u,n,s,v,anchors,w=self.entries[k];rel=flat[ix]-a;st=rel@u;lat=rel@n;off=np.interp(st,s,v);dist=np.abs(lat-off)
            weight=smoothstep((w+1.5-dist)/1.5)*smoothstep(np.min(abs(st[:,None]-anchors),axis=1)/8.)*((st>=0)&(st<=s[-1]));delta=-off*weight;use=abs(delta)>best[ix];ii=ix[use];out[ii]=flat[ii]+delta[use,None]*n;best[ii]=abs(delta[use])
        return out.reshape(p.shape)
    def geometry(self,g):return sh.transform(g,self.transform)

class HeightField:
    """Low-pass bounded DSM proxy, common to terrain, buildings and infrastructure.
    Not a DTM. Smooth, small variations avoid imprinting DSM rooftops onto roads.
    """
    def __init__(self,dsm,bounds,datum):
        x0,y0,x1,y1=bounds;step=10.;self.x=np.arange(x0-30,x1+41,step);self.y=np.arange(y0-30,y1+41,step);raw=np.full((len(self.y),len(self.x)),np.nan,np.float32)
        tf=from_origin(self.x[0]-step/2,self.y[-1]+step/2,step,step)
        with rasterio.open(dsm) as src:
            a=src.read(1,masked=True).filled(np.nan).astype('float32');e.need(np.isfinite(a).all(),'DSM nodata');low=percentile_filter(a,15,size=5,mode='nearest');reproject(low,raw,src_transform=src.transform,src_crs=src.crs,dst_transform=tf,dst_crs='EPSG:32649',dst_nodata=np.nan,resampling=Resampling.bilinear)
        e.need(np.isfinite(raw).all(),'DSM coverage');self.z=np.clip((gaussian_filter(raw[::-1],6)-datum)*.45,-1.5,2.0);self.f=RegularGridInterpolator((self.y,self.x),self.z,bounds_error=False,fill_value=None)
    def __call__(self,p):
        a=np.asarray(p);return self.f(np.stack([np.clip(a[...,1],self.y[0],self.y[-1]),np.clip(a[...,0],self.x[0],self.x[-1])],axis=-1))
    def report(self):return dict(min_m=float(self.z.min()),max_m=float(self.z.max()),max_axis_gradient=float(max(abs(np.diff(self.z,axis=0)).max(),abs(np.diff(self.z,axis=1)).max())/10),mode='SMOOTH_BOUNDED_DSM_LOWER_ENVELOPE_DISPLAY_PROXY')

def seam_snap(groups,tol=.012):
    """Weld coincident elevated pavement vertices in XYZ, not across grades.
    Preserve every nondegenerate triangle; skip welds if they'd collapse one.
    """
    keys=[k for k in groups if k in ELEVATED];arrays=[groups[k] for k in keys];n=[len(a) for a in arrays]
    if not n or not sum(n):return dict(welded_vertices=0,split_triangles=0)
    orig=np.concatenate(arrays);v,inv=np.unique(orig.reshape(-1,3),axis=0,return_inverse=True);tree=cKDTree(v);pairs=tree.query_pairs(tol,output_type='ndarray');parent=np.arange(len(v))
    # deterministic representatives, bounded displacement (no chain of distant points)
    for a,c in pairs:
        a=int(a);c=int(c)
        while parent[a]!=a:a=parent[a]
        while parent[c]!=c:c=parent[c]
        if a!=c and np.linalg.norm(v[a]-v[c])<=tol:parent[max(a,c)]=min(a,c)
    for i in range(len(parent)):
        j=i
        while parent[j]!=j:j=parent[j]
        if np.linalg.norm(v[i]-v[j])<=tol:parent[i]=j
        else:parent[i]=i
    q=v[parent[inv]].reshape(orig.shape);bad=area3(q)<1e-8
    if bad.any():
        protect=set(inv.reshape(-1,3)[bad].ravel());parent[list(protect)]=list(protect);q=v[parent[inv]].reshape(orig.shape)
    if np.any(area3(q)<1e-8):q=orig.copy()
    # Split T junctions where an existing vertex lies on a neighbor edge in 3D.
    vv=np.unique(q.reshape(-1,3),axis=0);tree=cKDTree(vv);fixed=[];splits=0;cursor=0
    for k,nn in zip(keys,n):
        out=[]
        for t in q[cursor:cursor+nn]:
            boundary=[];changed=False
            for a,c in zip(t,np.roll(t,-1,axis=0)):
                boundary.append(a);d=c-a;L=np.linalg.norm(d)
                if L<.12:continue
                cand=vv[tree.query_ball_point((a+c)*.5,L*.5+tol)];u=(cand-a)@d/(L*L);dist=np.linalg.norm(cand-a-u[:,None]*d,axis=1);valid=(u>.025/L)&(u<1-.025/L)&(dist<.004)
                points=cand[valid];us=u[valid];last=a
                for pt in points[np.argsort(us)]:
                    if np.linalg.norm(pt-last)>.02:boundary.append(pt);last=pt;changed=True
            if changed:
                ring=np.asarray(boundary);mid=t.mean(axis=0);nt=np.stack([np.broadcast_to(mid,ring.shape),ring,np.roll(ring,-1,axis=0)],axis=1)
                if np.all(area3(nt)>1e-8):out.extend(nt);splits+=1;continue
            out.append(t)
        groups[k]=np.asarray(out).reshape(-1,3,3);cursor+=nn
    return dict(welded_vertices=int(np.count_nonzero(np.linalg.norm(q-orig,axis=2)>1e-9)),split_triangles=splits,tolerance_m=tol,scope='elevated pavement only; existing 3D edge points; no cross-grade merging')

class SurfaceIndex:
    def __init__(self,t):
        t=np.asarray(t).reshape(-1,3,3);a=np.abs(np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0])[:,2]);self.t=t[a>1e-8];self.p=sh.polygons(self.t[:,:,:2]);self.tree=sh.STRtree(self.p)
    def heights(self,p):
        out=[];q=np.array([p.x,p.y]);ix=self.tree.query(p.buffer(.002),predicate='intersects')
        for i in ix:
            a,c,d=self.t[i];M=np.column_stack([c[:2]-a[:2],d[:2]-a[:2]]);v=np.linalg.solve(M,q-a[:2]);
            if min(v)>=-.015 and v.sum()<=1.015:out.append(float(a[2]+v[0]*(c[2]-a[2])+v[1]*(d[2]-a[2])))
        return out

def subdivide_long(t,max_edge=15.):
    """Shared midpoint on any long edge; split patterns preserve adjacency and winding."""
    t=np.asarray(t,dtype=float).reshape(-1,3,3)
    for _ in range(16):
        edge=np.linalg.norm(np.roll(t,-1,axis=1)-t,axis=2)>max_edge;mask=edge@np.array([1,2,4]);
        if not mask.any():return t
        result=[t[mask==0]]
        for k in range(1,8):
            z=t[mask==k]
            if not len(z):continue
            # Rotate to canonical patterns: single edge AB; double AB, BC; all three.
            if k in (1,2,4):
                z=np.roll(z,-{1:0,2:1,4:2}[k],axis=1);a,c,d=z.transpose(1,0,2);m=(a+c)/2;result.extend([np.stack([a,m,d],1),np.stack([m,c,d],1)])
            elif k in (3,6,5):
                z=np.roll(z,-{3:0,6:1,5:2}[k],axis=1);a,c,d=z.transpose(1,0,2);m=(a+c)/2;n=(c+d)/2;result.extend([np.stack([m,c,n],1),np.stack([a,m,d],1),np.stack([m,n,d],1)])
            else:
                a,c,d=z.transpose(1,0,2);m=(a+c)/2;n=(c+d)/2;p=(d+a)/2;result.extend([np.stack([a,m,p],1),np.stack([m,c,n],1),np.stack([p,n,d],1),np.stack([m,n,p],1)])
        t=np.concatenate(result)
    raise ValueError('Subdivision did not converge')

def align_markings(groups):
    """Sample final pavement in 3D, use nearest matching layer, retain unmatched diagnostics."""
    if 'lane_marking' not in groups:return dict(vertices_adjusted=0,unmatched=0)
    pavement=np.concatenate([groups[k] for k in ROAD if k in groups]);idx=SurfaceIndex(pavement);t=groups['lane_marking'];v,inv=np.unique(t.reshape(-1,3),axis=0,return_inverse=True);z=v[:,2].copy();q=sh.points(v[:,:2]);pairs=idx.tree.query(q,predicate='intersects');best=np.full(len(v),np.inf)
    # Vectorized barycentric interpolation on exact projected pavement triangles.
    if pairs.shape[1]:
        ix,ti=pairs;tri=idx.t[ti];a=tri[:,0];d=tri[:,1]-a;f=tri[:,2]-a;p=v[ix,:2]-a[:,:2];det=d[:,0]*f[:,1]-d[:,1]*f[:,0];u=(p[:,0]*f[:,1]-p[:,1]*f[:,0])/det;w=(d[:,0]*p[:,1]-d[:,1]*p[:,0])/det;h=a[:,2]+u*d[:,2]+w*f[:,2];diff=abs(h-(z[ix]-.025));order=np.argsort(diff)[::-1]
        for j in order:
            k=ix[j]
            if diff[j]<=.30 and diff[j]<best[k]:best[k]=diff[j];v[k,2]=h[j]+.035
    groups['lane_marking']=v[inv].reshape(t.shape);return dict(vertices_adjusted=int(np.isfinite(best).sum()),unmatched=int((~np.isfinite(best)).sum()),max_adjustment_m=float(abs(v[:,2]-z).max(initial=0)),scope='closest elevation surface; no moving markings across grades')

def prism(g,z0,z1):
    roof,wall=e.building_mesh(g,z0,z1-z0);return np.concatenate([roof,wall,roof[:,[0,2,1],:]-np.array([0,0,z1-z0])])

def barrier(a,c,za,zc,width=.22,height=.72):
    a=np.asarray(a);c=np.asarray(c);d=c-a;L=np.linalg.norm(d)
    if L<.035:return np.empty((0,3,3))
    n=np.array([-d[1],d[0]])/L*width*.5;v=np.array([[*(a+n),za],[*(a-n),za],[*(c-n),zc],[*(c+n),zc]]);top=v+[0,0,height];t=[]
    for i in range(4):j=(i+1)%4;t.extend([v[[i,j]][[0,1]].tolist()+[top[j].tolist()],[v[i],top[j],top[i]]])
    t.extend([top[[0,1,2]],top[[0,2,3]],v[[2,1,0]],v[[3,2,0]]]);return np.asarray(t)

def bridge_edges(groups):
    """Boundary of connected elevated pavement at a single tier, not each way."""
    out=[];length=0.;skip=0
    # Separate upper carriageway from ring. Approaches split by median height and contact with upper.
    ring=groups.get('HUE_RING',np.empty((0,3,3)));upper=groups.get('HUE_UPPER',np.empty((0,3,3)));ramp=groups.get('HUE_APPROACH_CANDIDATE',np.empty((0,3,3)))
    # The 3D edge incidence, not XY overlaps, determines exterior boundary.
    for ts in [np.concatenate([ring,upper,ramp]),groups.get('generic_bridge',np.empty((0,3,3)))]:
        if not len(ts):continue
        v=ts.reshape(-1,3);quant=np.round(v/.025).astype('int64');_,inv=np.unique(quant,axis=0,return_inverse=True);inv=inv.reshape(-1,3);edges=np.stack([inv[:,[0,1]],inv[:,[1,2]],inv[:,[2,0]]],axis=1).reshape(-1,2);_,ids,counts=np.unique(np.sort(edges,axis=1),axis=0,return_inverse=True,return_counts=True);coords=np.stack([ts[:,[0,1]],ts[:,[1,2]],ts[:,[2,0]]],axis=1).reshape(-1,2,3)
        # Boundary may include triangulation T seams. Exclude edges with pavement on both sides at same elevation.
        idx=SurfaceIndex(ts)
        for a,c in coords[counts[ids]==1]:
            L=np.linalg.norm(c[:2]-a[:2]);mid=(a+c)*.5
            if L<.10 or min(a[2],c[2])<.65:continue
            n=np.array([-(c-a)[1],(c-a)[0]])/L;tests=[idx.heights(Point(mid[:2]+n*s*.17)) for s in [-1,1]]
            if all(any(abs(z-mid[2])<.30 for z in hs) for hs in tests):skip+=1;continue
            out.append(barrier(a[:2],c[:2],a[2],c[2]));length+=L
    return np.concatenate(out) if out else np.empty((0,3,3)),dict(rail_length_m=float(length),internal_edges_skipped=skip)

def supports(groups,roads,build,rail,water,ground,center):
    ts=np.concatenate([groups[k] for k in ELEVATED if k in groups]);idx=SurfaceIndex(ts);deck=SurfaceIndex(groups['deck']);obstacle=r2.union([ground,rail,water,*build.geometry]);sh.prepare(obstacle);chosen=[];mesh=[];attempts=0
    # Candidate supports along mapped deck axes; choose clear lateral sites under slab.
    for r in sorted(roads,key=lambda x:x.road_id):
        if r.structure_role not in ('HUE_RING','HUE_APPROACH_CANDIDATE','HUE_UPPER'):continue
        line=r.geometry;L=line.length
        if L<8:continue
        stations=np.arange(min(12,L/2),L,26.)
        for s in stations:
            p=line.interpolate(s);a=line.interpolate(max(0,s-1));c=line.interpolate(min(L,s+1));d=np.array([c.x-a.x,c.y-a.y]);d/=np.linalg.norm(d);n=np.array([-d[1],d[0]])
            if r.structure_role=='HUE_UPPER' and p.distance(center)<98:continue
            for offset in (0.,1.5,-1.5,3.,-3.,4.5,-4.5):
                attempts+=1;q=Point(np.array([p.x,p.y])+n*offset);foot=q.buffer(.85,quad_segs=4)
                if obstacle.intersects(foot) or any(q.distance(v)<15 for v in chosen):continue
                hh=idx.heights(q);under=deck.heights(q)
                if not hh or not under:continue
                h=min(hh);z=min(under)
                if h<2.4 or z<1.7 or h-z>3.2:continue
                # No lower roadway crossing through the column volume; sample full footprint.
                if any(0.25<j<z-.1 for pp in [q,*[Point(x) for x in foot.exterior.coords[::3]]] for j in idx.heights(pp)):continue
                mesh.append(prism(foot,-.3,z));chosen.append(q);break
    return np.concatenate(mesh) if mesh else np.empty((0,3,3)),chosen,dict(support_count=len(chosen),candidate_attempts=attempts,scope='model support sites screened against all source footprints, ground roads, rail, water and lower deck at sampled points')

def generic_bridges(roads,water,ground,rail,district):
    """Restore mapped short water bridges. Other unresolved grades remain review items."""
    pav=[];deck=[];records=[];skips=[]
    for r in roads:
        if r.structure_role!='OTHER_GRADE_SEPARATED':continue
        line=r.geometry
        if not r.bridge or r.tunnel or line.length<5 or not line.intersects(water):skips.append(r.road_id);continue
        # Model short bridges over water only. Do not create a low bridge over rail or road.
        core=line.interpolate(.5,normalized=True);inner=line.buffer(max(.5,r.width_m/2),cap_style='flat').intersection(district)
        if rail.intersects(inner) or ground.intersection(inner).difference(Point(line.coords[0]).buffer(r.width_m+1).union(Point(line.coords[-1]).buffer(r.width_m+1))).area>1:skips.append(r.road_id);continue
        L=line.length;rd=r2.road_dict(r);st=np.linspace(0,L,max(3,int(L/2)+1));# endpoints continuous with ground; raised shallow deck
        h=min(.65,L*.012);z=h*np.sin(np.pi*st/L)**2;rd['geometry']=LineString([line.interpolate(s).coords[0] for s in st]);rd['z']=z.tolist();rd['deck_width_m']=r.width_m+.5
        def height(p):return float(np.interp(line.project(p),st,z))
        # Reuse profile-aware triangulation, with explicit sample stations.
        o=np.asarray(line.coords[0]);t=b.profile_triangles(inner,rd,o);pav.append(xy(t,o));bottom=xy(t,o).copy();bottom[:,:,2]-=.35;deck.extend([bottom[:,[0,2,1],:],xy(b.deck_walls(inner,height,o,.35),o)]);records.append(dict(road_id=r.road_id,height_model_m=h,geometry=inner))
    return (np.concatenate(pav) if pav else np.empty((0,3,3)),np.concatenate(deck) if deck else np.empty((0,3,3)),records,skips)

def tunnel_model(axis,width=8.,depth=5.2,approach=85.,*,cut_union=None):
    """Reusable model tunnel with portals, open cuts, roof and retaining walls.
    Input axis must include approach portions; no fictitious geographical placement.
    """
    L=axis.length;aa,bb=(approach,approach) if np.isscalar(approach) else approach
    if L<aa+bb+8 or min(aa,bb)<=0 or width<=0 or depth<=0:raise ValueError('Tunnel axis insufficient for approaches and covered section')
    # Keep exact portal stations, but avoid near-duplicate samples and zero tangents.
    mandatory=np.array([0.,aa,L-bb,L]);regular=np.linspace(0,L,int(L/2)+2)
    stations=np.sort(np.r_[mandatory,regular[np.min(abs(regular[:,None]-mandatory),axis=1)>1e-6]])
    p=np.array([axis.interpolate(s).coords[0][:2] for s in stations]);u=np.gradient(p,axis=0)
    for i in np.flatnonzero(np.linalg.norm(u,axis=1)<1e-8):
        for j in (min(i+1,len(p)-1),max(i-1,0)):
            d=p[j]-p[i] if j>i else p[i]-p[j]
            if np.linalg.norm(d)>1e-8:u[i]=d;break
    if not np.isfinite(u).all() or np.any(np.linalg.norm(u,axis=1)<1e-8):raise ValueError('Tunnel axis has unresolved tangent')
    u/=np.linalg.norm(u,axis=1)[:,None];n=np.column_stack([-u[:,1],u[:,0]]);z=-depth*smoothstep(np.minimum(stations/aa,(L-stations)/bb));left=p+n*width/2;right=p-n*width/2;road=[];walls=[];roof=[];cuts=[];portal=[];folds=[];collapsed=0
    for i in range(len(stations)-1):
        a,c=stations[i:i+2];v=np.array([[*left[i],z[i]],[*right[i],z[i]],[*right[i+1],z[i+1]],[*left[i+1],z[i+1]]]);road.extend([v[[0,1,2]],v[[0,2,3]]]);covered=a>=aa-1e-7 and c<=L-bb+1e-7
        top=np.array([[*left[i],0],[*right[i],0],[*right[i+1],0],[*left[i+1],0]])
        for j,k in [(0,3),(1,2)]:walls.extend([np.array([v[j],v[k],top[k]]),np.array([v[j],top[k],top[j]])])
        if covered:roof.extend([top[[0,1,2]],top[[0,2,3]]])
        else:
            # The four offset corners can self-intersect at tight bends even when
            # the source LineString is valid. The rendered pavement is two triangles,
            # so derive the excavation from those SAME triangles, never a bow-tie.
            quad=Polygon(v[:,:2])
            if not quad.is_valid:folds.append(dict(station_m=float(a),end_m=float(c),reason=sh.is_valid_reason(quad)))
            for indices in ([0,1,2],[0,2,3]):
                tri=Polygon(v[indices,:2])
                if tri.is_empty or tri.area<=1e-10:collapsed+=1;continue
                if not tri.is_valid:raise ValueError('Invalid nondegenerate tunnel cut triangle')
                cuts.append(tri)
    for s in [aa,L-bb]:
        i=int(np.argmin(abs(stations-s)));q=p[i];g=LineString([left[i],right[i]]).buffer(.35,cap_style='flat');portal.append(prism(g,-.40,.4))
    def clean(t):t=np.asarray(t).reshape(-1,3,3);return t[area3(t)>1e-8]
    if cut_union is not None:cut=cut_union(cuts)
    else:
        for grid in (0.,.001,.01,.05):
            try:
                cut=sh.union_all(cuts,grid_size=grid)
                if cut.is_valid:break
            except sh.errors.GEOSException:continue
        else:raise ValueError('Tunnel cut union failed at all precision levels')
    if not cut.is_valid or cut.is_empty:raise ValueError('Invalid or empty tunnel excavation')
    return dict(road=clean(road),walls=clean(walls),roof=clean(roof),portals=np.concatenate(portal),terrain_cut=cut,profile=np.column_stack([stations,z]),cut_audit=dict(folded_sections=folds,collapsed_projected_triangles=collapsed,valid_cut_triangles=len(cuts)))

def compile_r3(src,dsm,out):
    src,dsm,out=map(Path,(src,dsm,out));r,m=e.load_source(src,dsm);e.need((src/'R2_RECONSTRUCTION_QA.json').exists(),'R2-Reconstruction evidence required');out.mkdir(parents=True,exist_ok=False);p=out/'physical_district.gpkg';shutil.copy2(src/p.name,p)
    for name in ['source_topology.json','structure_concept.json','continuous_upper_profiles.json','R2_RECONSTRUCTION_QA.json','R2_ACCEPTANCE.json']:
        shutil.copy2(src/name,out/name)
    def layer(n):return gp.read_file(p,layer=n)
    roads=list(layer('source_roads').itertuples(index=False));o=np.array(m['origin_utm49n']);district=b.metric_bounds(m['bbox_wgs84']);build=layer('building_context_candidates');ground=layer('ground_render_union').geometry.iloc[0];water=r2.union(layer('water_context').geometry);rail=r2.union(g.buffer(1.5,cap_style='flat') for g in layer('railway_context').geometry);sw=layer('sidewalk_candidates');center=Point(m['structure']['center_metric']);groups={k:xy(t,o) for k,t in e.glb_triangles(src/'physical_candidate.glb')};before=sum(map(len,groups.values()))
    log('A display-only straightening');warp=Straightening(roads);max_move=0.;moved=0
    for k,t in groups.items():
        if k not in ('ground_road','lane_marking','sidewalk'):continue
        # Markings on elevated deck must not be moved by ground correction.
        mask=np.all(abs(t[:,:,2])<.12,axis=1);q=warp.transform(t[mask,:,:2]);d=np.linalg.norm(q-t[mask,:,:2],axis=2);moved+=int((d>1e-6).sum());max_move=max(max_move,float(d.max(initial=0)));t[mask,:,:2]=q
    ground=r2.poly(warp.geometry(ground));e.need(ground.is_valid and not ground.is_empty,'straightened ground invalid');r2.save(p,'r3_display_alignment',[dict(**x) for x in warp.selected]) if warp.selected else None;r2.save(p,'ground_render_union',[dict(geometry=ground)])
    # Preserve physical and source GPKG layers separately. Display surface used for occupancy.
    log('A elevated seam welding');weld=seam_snap(groups);log(weld)
    log('C water bridges and bridge fittings');small,small_deck,bridges,skips=generic_bridges(roads,water,ground,rail,district)
    if len(small):groups['generic_bridge']=small;groups['deck']=np.concatenate([groups['deck'],small_deck]);r2.save(p,'r3_water_bridges',bridges)
    markqa=align_markings(groups);log('markings',markqa);rails,railqa=bridge_edges(groups);piers,sites,pierqa=supports(groups,roads,build,rail,water,ground,center);log(railqa,pierqa)
    if sites:r2.save(p,'r3_support_sites',[dict(geometry=x,source='MODEL_SCREENED_SITE') for x in sites])
    # Retain the source tower/cable concept, replace old unscreened piers. Fittings default visible.
    concept={k:xy(t,o) for k,t in e.glb_triangles(src/'structure_concept.glb') if k!='concept_piers'}
    if len(piers):concept['concept_piers']=piers
    if len(rails):concept['concept_railings']=rails
    def export(path,g):return b.export_glb(path,[(k,[local(t,o).reshape(-1,3)],[.5,.52,.54,1] if k in ('deck','concept_piers','concept_railings') else [.2,.23,.25,1]) for k,t in g.items()],o)
    mesh=export(out/'physical_candidate.glb',groups);export(out/'structure_concept.glb',concept);qa=b.audit_glb(out/'physical_candidate.glb');cq=b.audit_glb(out/'structure_concept.glb');e.need(qa['bad_count']==0 and cq['bad_count']==0,'mesh integrity failure');e.write(out/'GLB_AUDIT.json',qa);e.write(out/'R3_STRUCTURE_GLB_AUDIT.json',cq);meta=e.read(out/'structure_concept.json');meta.update(mesh_qa=cq,mesh=dict(triangles=cq['triangles'],materials=len(cq['groups']),sha256=cq['sha256']),pier_candidates=len(sites),railings=railqa,warning='Model supports screened, not surveyed; visual presentation geometry');e.write(out/'structure_concept.json',meta)
    # Update occupancy using final relative pavement and support meshes. Existing unresolved grade source polygons remain conservative.
    log('D occupancy on refined mesh');unknown=r2.union(x.geometry for x in layer('road_surface_candidates').itertuples() if x.role=='OTHER_GRADE_SEPARATED' and x.road_id in skips)
    records,overlays,stats,reasons,dupes=r2.occupancy(build,ground,out/'physical_candidate.glb',rail,water,r2.union(sw.geometry),unknown,o,out/'structure_concept.glb')
    r2.save(p,'r2_occupancy_inventory',records);r2.save(p,'building_road_conflicts',overlays);e.write(out/'R2_OCCUPANCY.json',[{k:v for k,v in x.items() if k!='geometry'} for x in records]);rr=e.read(out/'R2_ACCEPTANCE.json');rr['building_classes']=stats;rr['review_buildings']=len(overlays);rr['clean_model_candidates']=len(build)-len(overlays);e.write(out/'R2_ACCEPTANCE.json',rr)
    # Clearance check based on actual relative mesh; retain legacy four cases explicitly.
    elevated=np.concatenate([groups[k] for k in ELEVATED if k in groups]);idx=SurfaceIndex(elevated);di=SurfaceIndex(groups['deck']);crossings=layer('grade_crossings');clear=[]
    for x in crossings.itertuples():
        g=x.geometry
        if g.is_empty:continue
        point=g.representative_point();h=sorted(idx.heights(point));d=di.heights(point);levels=[]
        for z in h:
            if not levels or z-levels[-1]>.45:levels.append(z)
        if ground.covers(point):levels=[0.]+[v for v in levels if v>.45]
        if len(levels)<2:continue
        for lo,hi in zip(levels,levels[1:]):
            ds=[z for z in d if lo-.1<z<=hi+.1];under=min(ds,key=lambda z:abs(z-(hi-1.4))) if ds else hi-1.4;clear.append(dict(x=point.x,y=point.y,lower=lo,upper=hi,clearance_m=under-lo,underside='MESH_SAMPLE' if ds else 'ESTIMATE'))
    e.write(out/'R3_CLEARANCE_SAMPLES.json',clear);field=HeightField(dsm,district.bounds,m['vertical_reference']['datum_dsm_m']);report=dict(status='R3_MODEL_COMPILED_VISUAL_REVIEW_REQUIRED',source_roads=len(roads),footprints=len(build),straightening=dict(selected=len(warp.selected),moved_vertex_occurrences=moved,max_shift_m=max_move),seams=weld,markings=markqa,bridge_railings=railqa,supports=pierqa,water_bridges=len(bridges),unresolved_other_grade=skips,clearance_samples=len(clear),clearance_below_4m=sum(x['clearance_m']<4 for x in clear),clearance_scope='sampled model surfaces only; inherited unresolved crossings not cleared',terrain=field.report(),tunnel_scope='NO_TAGGED_TUNNEL_IN_DISTRICT' if not any(x.tunnel for x in roads) else 'TAGGED_TUNNEL_REQUIRES_CONNECTED_APPROACH_BINDING',mesh_triangles_before=before,mesh_triangles_after=mesh['triangles'],building_classes=stats,source_topology_unchanged=e.digest(src/'source_topology.json')==e.digest(out/'source_topology.json'))
    check=layer('building_context_candidates');e.need(list(check.source_id)==list(build.source_id) and all(a.equals_exact(c,0) for a,c in zip(check.geometry,build.geometry)),'source footprints changed');e.need(report['source_topology_unchanged'],'topology changed')
    m['mesh']=mesh;m['render_policy']='R3 refined relative geometry; apply common R3 terrain height field at scene compile; no surveyed height claim';e.write(out/'physical_scene_manifest.json',m);r['gates'].update(r3_geometry='MODEL_REVIEW',r3_mesh=qa['status'],r3_supports='MODEL_SCREENED_SITES',r3_clearance='PARTIAL_MODEL_SAMPLES',r3_tunnels=report['tunnel_scope']);r['layers']['building_road_conflicts']=len(overlays)
    for name in ['physical_district.gpkg','physical_candidate.glb','physical_scene_manifest.json','source_topology.json','structure_concept.glb','continuous_upper_profiles.json']:
        f=out/name;r['artifacts'][name]={'sha256':e.digest(f),'bytes':f.stat().st_size}
    e.write(out/'R1_BCD_ACCEPTANCE.json',r);e.write(out/'R3_ACCEPTANCE.json',report);log(json.dumps(report,ensure_ascii=False));return report

def main():
    p=argparse.ArgumentParser();p.add_argument('--r2',type=Path,required=True);p.add_argument('--dsm',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();compile_r3(a.r2,a.dsm,a.out)
if __name__=='__main__':main()
