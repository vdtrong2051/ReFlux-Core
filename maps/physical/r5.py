"""R5 map compiler: region-wide source topology, cell-bounded visual compilation.
No new source downloads, no SUMO simulation. R4 district remains an independent reference.
"""
import argparse, collections, math, json, time
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import shapely as sh
import geopandas as gp
from shapely.geometry import Point, LineString, Polygon, box
from shapely.ops import substring
from scipy.ndimage import gaussian_filter, percentile_filter
from scipy.interpolate import RegularGridInterpolator
import rasterio
from rasterio.warp import reproject, Resampling
from rasterio.transform import from_origin
from .r5_geometry import GeometryAudit
from . import r1_bcd as b, r1_ef as e, r3, r4, r4_urban as u, road_reconstruction as rr, r5_tiles as tt

MAPS={
 'm01':dict(label='M01 · Giao thông đô thị',bbox=[108.158,16.015,108.235,16.087],focus=[108.178844,16.062029],events=['urban']),
 'm02':dict(label='M02 · Hòa Xuân',bbox=[108.151,15.981,108.259,16.072],focus=[108.224,16.013],events=['construction']),
 'm03':dict(label='M03 · Trung tâm / sông Hàn',bbox=[108.185,16.041,108.253,16.104],focus=[108.226,16.067],events=['diff','flood']),
 'm04':dict(label='M04 · Túy Loan / QL14B',bbox=[108.055,15.923,108.209,16.083],focus=[108.126,15.992],events=['highway'])}
CELL=1024.
FAILED_CELLS={"m01":"191_1735","m02":"190_1727","m03":"194_1734","m04":"180_1729"}
class Terrain:
    def __init__(self,dsm,extent):
        x0,y0,x1,y1=extent.bounds;step=20.;self.x=np.arange(math.floor(x0/step)*step-40,x1+61,step);self.y=np.arange(math.floor(y0/step)*step-40,y1+61,step);a=np.full((len(self.y),len(self.x)),np.nan,np.float32)
        tf=from_origin(self.x[0]-step/2,self.y[-1]+step/2,step,step)
        with rasterio.open(dsm) as src:
            raw=src.read(1,masked=True).astype('float32').filled(np.nan);e.need(np.isfinite(raw).all(),'DSM missing values');raw=percentile_filter(raw,15,size=5,mode='nearest');reproject(raw,a,src_transform=src.transform,src_crs=src.crs,dst_transform=tf,dst_crs='EPSG:32649',dst_nodata=np.nan,resampling=Resampling.bilinear)
        e.need(np.isfinite(a).all(),'DSM does not cover full map');self.z=gaussian_filter(a[::-1],2.5);self.f=RegularGridInterpolator((self.y,self.x),self.z,bounds_error=False,fill_value=None)
    def __call__(self,p):
        a=np.asarray(p,dtype=float)
        if a.ndim<1 or a.shape[-1]!=2:
            raise ValueError(f'Terrain expects (..., 2) XY coordinates, got {a.shape}')
        if not np.isfinite(a).all():raise ValueError('Terrain coordinates must be finite')
        if a.size==0:return np.empty(a.shape[:-1],dtype=float)
        z=self.f(np.stack([a[...,1],a[...,0]],axis=-1))
        # RGI returns shape (1,) for a single XY pair. NumPy >=2.4 rejects float(array).
        # Preserve the leading shape for batch/triangle queries; scalar only for a single pair.
        if a.ndim==1:return float(np.asarray(z).item())
        return np.asarray(z).reshape(a.shape[:-1])

class Index:
    def __init__(self,rows):self.rows=list(rows);self.tree=sh.STRtree([x.geometry for x in self.rows])
    def query(self,g):return [self.rows[int(i)] for i in self.tree.query(g,predicate='intersects')]

def cells(extent):
    x0,y0,x1,y1=extent.bounds
    for i in range(math.floor(x0/CELL),math.ceil(x1/CELL)):
        for j in range(math.floor(y0/CELL),math.ceil(y1/CELL)):
            q=box(i*CELL,j*CELL,(i+1)*CELL,(j+1)*CELL).intersection(extent)
            if q.area>1:yield f'{i}_{j}',q

def clean(t):
    t=np.asarray(t,float).reshape(-1,3,3);return t[r3.area3(t)>1e-9]
class Collector:
    def __init__(self,terrain,writer,key,origin,ga=None):self.ga=ga;self.terrain=terrain;self.writer=writer;self.key=key;self.origin=origin;self.data=collections.defaultdict(lambda:collections.defaultdict(list));self.coarse=collections.defaultdict(lambda:collections.defaultdict(list));self.ecef=e.Tiles(writer.out,[0,0]).ecef;self.offset=self.ecef(np.array([*origin,0.]))
    def add(self,t,layer,color,anchor=None,far=False,absolute=False):
        t=clean(t)
        if not len(t):return
        t=t.copy()
        if not absolute:t[:,:,2]+=self.terrain(t[:,:,:2])
        q=self.ecef(t)-self.offset;(self.coarse if far else self.data)[layer][color].append(q)
    def surface(self,g,layer,color,z=0.,far=False):
        for p in e.parts(self.ga.polygon(g) if self.ga else b.polygon(g)):
            if p.area<.002:continue
            t=e.level(e.triangles(p),z);self.add(r3.subdivide_long(t,25.),layer,color,far=far)
    def flush(self):
        for layer,groups in self.data.items():self.writer.add(self.key,layer,self.offset,{k:np.concatenate(v) for k,v in groups.items()},{k:np.concatenate(v) for k,v in self.coarse.get(layer,{}).items()})

def road_records(raw,nodes):
    roads,issues=b.roads_from_source(raw,nodes);result=[]
    for r in roads:
        role='TUNNEL' if r['tunnel'] or r['layer']<0 else 'BRIDGE' if r['bridge'] or r['layer']>0 else 'GROUND';r['structure_role']=role;r['profile_nodes_json']=json.dumps(r['nodes']);r['source_nodes_json']=r['profile_nodes_json'];result.append(SimpleNamespace(**r))
    return result,issues

def make_roads(roads):
    # Same R4 corridor warp applied to all nearby centerlines; source IDs untouched.
    warp=r4.CorridorAlignment(roads);out=[]
    for r in roads:
        axis=warp.geometry(r.geometry);axis=rr.curve(axis,5.,axis.is_ring,.65) if axis.length>6 else axis
        if not axis.is_simple:axis=warp.geometry(r.geometry)
        r.axis=axis;r.surface=b.polygon(axis.buffer(r.width_m/2,cap_style='flat',join_style='round',quad_segs=6));out.append(SimpleNamespace(geometry=r.surface,road=r))
    return out,warp

def tagged_rings(roads):
    by={r.road_id:r for r in roads};rings=[]
    for group,axis in rr.ring_groups(by,set(by)):
        # Only actual closed source rings; no invented landmark.
        try:surf,island=rr.ring_surface(axis,float(np.median([r.width_m for r in group.values()])))
        except ValueError:continue
        rings.append(SimpleNamespace(geometry=surf,island=island,ids=set(group),axis=axis,width=float(np.median([r.width_m for r in group.values()])),lanes=int(np.median([r.lanes for r in group.values()]))))
    return rings

def height_profile(r,terrain,inc):
    # Generic bridge profile: shared bridge endpoints use same target; ground tie-ins taper.
    # Never infer crossings from XY. Unresolved clearance is explicitly reported.
    L=r.axis.length;s=np.unique(np.r_[np.linspace(0,L,max(2,int(L/5)+2)),0,L]);p=np.array([r.axis.interpolate(x).coords[0] for x in s]);z=terrain(p)
    if r.structure_role=='BRIDGE':
        target=max(1,r.layer)*5.8;aa=any(q.structure_role=='GROUND' for q in inc[r.nodes[0]]);bb=any(q.structure_role=='GROUND' for q in inc[r.nodes[-1]])
        d=np.full(len(s),1.);a=max(1.,min(85.,L*.5));
        if aa:d=np.minimum(d,r3.smoothstep(s/a))
        if bb:d=np.minimum(d,r3.smoothstep((L-s)/a))
        z=np.interp(s,[0,L],[z[0],z[-1]])+target*d
    elif r.structure_role=='TUNNEL':z-=5.2
    return s,z

def mark_lines(r):
    if r.lanes<2 or r.highway in ('service','living_street','track'):return []
    return [r.axis.offset_curve(r.width_m*(i/r.lanes-.5)) for i in range(1,r.lanes)]

def compile_map(map_id,conf,raw,build,land,water,rail,nodes,dsm,out,restrictions=(),binding_net=None,geometry_audit=None,probe_cells=None,profile_overrides=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=True);ga=geometry_audit or GeometryAudit(out)
    if geometry_audit is None:
        raw=ga.sanitize(raw,'roads','road');build=ga.sanitize(build,'building_candidates','polygon');land=ga.sanitize(land,'landuse','polygon');water=ga.sanitize(water,'water','polygon');rail=ga.sanitize(rail,'rail','rail')
    ga.stage='road_profiles';ga.save();extent=b.metric_bounds(conf['bbox']);terrain=Terrain(dsm,extent);roads,issues=road_records(raw,nodes);e.need(bool(roads),'No road sources in map');surfaces,warp=make_roads(roads);rs=Index(surfaces);rings=tagged_rings(roads);ri=Index(rings);bi=Index(build.itertuples());li=Index(land.itertuples());wi=Index(water.itertuples());rai=Index(rail.itertuples());inc=collections.defaultdict(list)
    for r in roads:
        for node in (r.nodes[0],r.nodes[-1]):inc[node].append(r)
    # Persist source geometry separately from visual profiles; no routing changes.
    from . import r5_binding as bind
    profiles={};bridge=[];tunnels=[];max_grade=0.
    for r in roads:
        s,z=height_profile(r,terrain,inc)
        if profile_overrides and r.road_id in profile_overrides:
            override=profile_overrides[r.road_id]
            if not np.allclose(s,override['station_m'],rtol=0,atol=1e-6) or not np.allclose(np.asarray(r.axis.coords),override['axis_xy'],rtol=0,atol=1e-6):raise ValueError('R6 profile override does not match compiler axis: '+r.road_id)
            z=np.asarray(override['z_m'],float)
            if not np.isfinite(z).all() or np.max(abs(np.diff(z)/np.diff(s)))>.120001:raise ValueError('R6 invalid repaired profile: '+r.road_id)
        profiles[r.road_id]={'id':r.road_id,'nodes':r.nodes,'source_xy':list(r.geometry.coords),'axis_xy':list(r.axis.coords),'station_m':s.tolist(),'z_m':z.tolist(),'width_m':r.width_m,'lanes':r.lanes,'oneway':r.oneway,'role':r.structure_role,'tags':json.loads(r.tags)}
        if r.structure_role=='BRIDGE':bridge.append(r.road_id);max_grade=max(max_grade,float(np.max(abs(np.diff(z)/np.diff(s)))))
        if r.structure_role=='TUNNEL':tunnels.append(r.road_id)
    b.dump(out/'road_profiles.json',profiles);ids={r.road_id.removeprefix('way/') for r in roads};b.dump(out/'source_topology.json',dict(roads=[{k:v for k,v in x.items() if k not in ('axis_xy','station_m','z_m')} for x in profiles.values()],restrictions=[r for r in restrictions if any(m.get('type')=='w' and str(m.get('ref')) in ids for m in r.get('members',[]))],source_issues=issues))
    # Use actual mapped tunnel approaches, not invented locations. Unbound tags stay in report.
    from .r3_tunnel_review import choose_approach, is_tunnel
    network=[(r.road_id,r.axis,json.loads(r.tags)) for r in roads];tunnel_models=[];used=set()
    ga.stage='tunnel_model';tunnel_audit=[]
    for r in roads:
        if r.structure_role!='TUNNEL' or not is_tunnel(json.loads(r.tags)):continue
        a=np.asarray(r.axis.coords);v0=a[0]-a[1];v1=a[-1]-a[-2]
        if min(np.linalg.norm(v0),np.linalg.norm(v1))<1e-6:continue
        aa,la,ia=choose_approach(a[0],v0,network,{r.road_id}|used);bb,lb,ib=choose_approach(a[-1],v1,network,{r.road_id}|used|set(ia))
        if min(la,lb)<15 or r.axis.length<8:continue
        axis=LineString(np.vstack([aa[::-1],a[1:],bb[1:]]))
        if not axis.is_simple or not extent.covers(axis):continue
        ga.feature=r.road_id
        context=dict(road_id=r.road_id,width_m=r.width_m,approaches_m=[la,lb],approach_ids=ia+ib,axis_wkt=axis.wkt)
        try:
            model=r3.tunnel_model(axis,r.width_m,5.2,(la,lb),cut_union=ga.union)
        except Exception as exc:
            b.dump(out/'R5_TUNNEL_FAILURE.json',dict(**context,error=str(exc)));ga.save();raise
        qa=model['cut_audit'];tunnel_audit.append(dict(**context,**qa,cut_area_m2=model['terrain_cut'].area))
        if qa['folded_sections']:
            ga.record(action='TUNNEL_FOLDED_CUT_REBUILT',count=len(qa['folded_sections']))
        tunnel_models.append((r.road_id,axis,model));used.update(ia+ib)
    b.dump(out/'R5_TUNNEL_AUDIT.json',dict(models=tunnel_audit));ga.feature=None
    ga.stage='tunnel_cut';ga.save();cut=ga.union(m['terrain_cut'] for _,_,m in tunnel_models);tunnel_ok={k for k,_,_ in tunnel_models}
    writer=tt.Writer(out);counts=collections.Counter();inventory=[];all_cells=list(cells(extent));camera=None
    if probe_cells is not None:
        wanted=set(probe_cells);all_cells=[x for x in all_cells if x[0] in wanted]
        e.need(bool(wanted) and {x[0] for x in all_cells}==wanted,'Probe cells outside map')
    elif map_id in FAILED_CELLS:
        # Revisit the known failing cell first, instead of spending time on preceding cells.
        all_cells.sort(key=lambda x:x[0]!=FAILED_CELLS[map_id])
    scalar_samples=collections.Counter()
    for ci,(key,cell) in enumerate(all_cells):
        ga.cell=key;ga.stage='ground';ga.feature=None
        print(f'[R5 {map_id}] cell {ci+1}/{len(all_cells)} {key}',flush=True);halo=cell.buffer(25);near=rs.query(halo);active=[x for x in near if x.road.structure_role=='GROUND'];near_rings=ri.query(halo);ringids=set().union(*(x.ids for x in near_rings));base=ga.union(ga.intersection(x.geometry,halo) for x in active if x.road.road_id not in ringids);ground=ga.union([base,*[ga.intersection(x.geometry,halo) for x in near_rings]]);islands=ga.union(x.island for x in near_rings);ground=ga.intersection(ga.difference(rr.fillet(ground,.65),islands),halo);ground=ga.polygon(ga.difference(ga.union([ground,base]),islands));local_cut=ga.intersection(cut,cell);visible_ground=ga.polygon(ga.difference(ga.intersection(ground,cell),local_cut))
        co=Collector(terrain,writer,key,list(cell.centroid.coords[0]),ga);co.surface(visible_ground,'roads','#45494c',.06)
        # Common grid, globally anchored; same terrain heights at tile boundaries.
        ga.stage='terrain';x0,y0,x1,y1=cell.bounds;step=32.;xx=np.unique(np.r_[x0,np.arange(math.ceil(x0/step)*step,x1,step),x1]);yy=np.unique(np.r_[y0,np.arange(math.ceil(y0/step)*step,y1,step),y1]);
        terrain_tri=[]
        for i in range(len(xx)-1):
            for j in range(len(yy)-1):
                g=ga.difference(ga.intersection(box(xx[i],yy[j],xx[i+1],yy[j+1]),cell),local_cut)
                for p in e.parts(g):
                    if p.area>.001:terrain_tri.append(e.level(e.triangles(p),-.08))
        if terrain_tri:co.add(np.concatenate(terrain_tri),'terrain','#bcbba9')
        # Unified ground markings, per-way direction and ring strokes, clipped to pavement.
        ga.stage='markings';marks=[]
        for x in active:
            r=x.road
            if r.road_id in ringids:continue
            for line in mark_lines(r):marks.append(ga.intersection(line.buffer(.055,cap_style='flat'),visible_ground))
            if camera is None and r.highway in ('primary','secondary','trunk') and r.axis.length>70 and cell.covers(r.axis.interpolate(.5,normalized=True)):
                a=r.axis.interpolate(.5,normalized=True);c=r.axis.interpolate(min(r.axis.length,r.axis.length*.5+6));lon,lat=b.TO_GEO.transform(a.x,a.y);camera=dict(position=[lon,lat,terrain([a.x,a.y])+2.4],heading_deg=math.degrees(math.atan2(c.x-a.x,c.y-a.y)));scalar_samples["camera"]+=1
        for ring in near_rings:
            for i in range(1,ring.lanes):marks.append(ga.intersection(ring.axis.offset_curve(ring.width*(i/ring.lanes-.5)).buffer(.055),visible_ground))
            co.surface(ga.intersection(ring.island,cell),'green','#91a77c',.02)
        co.surface(ga.union(marks),'markings','#efede2',.09)
        # Render each bound tunnel once; terrain cut is applied across all cells.
        for tid,axis,model in tunnel_models:
            a=axis.interpolate(.5,normalized=True)
            if math.floor(a.x/CELL)!=int(key.split('_')[0]) or math.floor(a.y/CELL)!=int(key.split('_')[1]):continue
            for name,layer,color in [('road','roads','#45494c'),('walls','structures','#9b9c96'),('roof','structures','#aaa9a1'),('portals','structures','#b2b2ab')]:co.add(model[name],layer,color)
        # Generic bridges: exterior barriers only; screen columns against other roads/buildings/rail.
        ga.stage='bridges';elevated=[x for x in near if x.road.structure_role=='BRIDGE'];bridge_index=Index(elevated);pier_obstacles=u.ObstacleIndex([ground,*[x.geometry for x in bi.query(halo)],*[x.geometry.buffer(1.7) for x in rai.query(halo)]]);pier_sites=[]
        for x in near:
            r=x.road
            if r.structure_role!='BRIDGE':continue
            ga.feature=r.road_id;g=ga.polygon(ga.intersection(x.geometry,cell));pr=profiles[r.road_id]
            def zfun(p):return float(np.interp(r.axis.project(Point(p)),pr['station_m'],pr['z_m']))
            for poly in e.parts(g):
                if poly.area<.002:continue
                t=r3.subdivide_long(e.level(e.triangles(poly),0.),12.);t[:,:,2]=np.array([zfun(p) for p in t[:,:,:2].reshape(-1,2)]).reshape(-1,3);co.add(t,'roads','#45494c',absolute=True);lower=t.copy();lower[:,:,2]-=.65;co.add(lower[:,[0,2,1]],'structures','#a3a5a0',absolute=True)
                for ring in [poly.exterior,*poly.interiors]:
                    a=np.asarray(ring.coords); 
                    for p,q in zip(a[:-1],a[1:]):
                        if np.linalg.norm(q-p)<.05 or cell.boundary.distance(Point((p+q)/2))<.02:continue
                        za,zb=zfun(p),zfun(q);v=np.array([[*p,za],[*q,zb],[*q,zb-.65],[*p,za-.65]]);co.add(v[[[0,1,2],[0,2,3]]],'structures','#a3a5a0',absolute=True)
                        mid=Point((p+q)/2);zm=(za+zb)*.5;shared=False
                        for other in bridge_index.query(mid.buffer(.18)):
                            if other.road.road_id==r.road_id:continue
                            op=profiles[other.road.road_id];oz=float(np.interp(other.road.axis.project(mid),op['station_m'],op['z_m']))
                            if abs(oz-zm)<.4:shared=True;break
                        if not shared:scalar_samples["bridge_clearance"]+=1
                        if not shared and zm-terrain([mid.x,mid.y])>.7 and r.axis.project(mid)>1.2 and r.axis.project(mid)<r.axis.length-1.2:
                            co.add(r3.barrier(p,q,za,zb),'railings','#b2b4af',absolute=True)
            for st in np.arange(13,r.axis.length-10,28):
                pt=r.axis.interpolate(st);q=np.array([pt.x,pt.y]);base=terrain(q);scalar_samples["pier_base"]+=1;top=zfun(q)-.65
                if not cell.buffer(-1.2).covers(pt) or top-base<2.5 or pier_obstacles.distance(pt)<1.1 or any(pt.distance(v)<14 for v in pier_sites):continue
                # A lower bridge below the proposed pier top is an obstacle too.
                if any(y.road.road_id!=r.road_id and base+.4<float(np.interp(y.road.axis.project(pt),profiles[y.road.road_id]['station_m'],profiles[y.road.road_id]['z_m']))<top+.3 for y in bridge_index.query(pt.buffer(.85))):continue
                co.add(r3.prism(pt.buffer(.65,quad_segs=4),base-.2,top),'concept_piers','#a4a7a4',absolute=True);pier_sites.append(pt);counts['piers']+=1
            for line in mark_lines(r):
                for p in e.parts(b.polygon(ga.intersection(line.buffer(.055,cap_style='flat'),g))):
                    if p.area<.002:continue
                    t=r3.subdivide_long(e.level(e.triangles(p),0.),12.);t[:,:,2]=np.array([zfun(v)+.035 for v in t[:,:,:2].reshape(-1,2)]).reshape(-1,3);co.add(t,'markings','#f4f0e2',absolute=True)
        ga.stage='land_water';ga.feature=None;waters=wi.query(halo);lands=li.query(halo);rails=rai.query(halo)
        for x in waters:
            ga.feature=str(getattr(x,'id',getattr(x,'source_id','unknown')));co.surface(ga.intersection(x.geometry,cell),'water','#73a7b8',.01)
        for x in lands:
            ga.feature=str(getattr(x,'id',getattr(x,'source_id','unknown')));t=b.tags(x.tags);k=t.get('landuse','');l=t.get('leisure','');color='#8fa87c' if k in ('grass','forest','meadow','orchard','farmland') or l in ('park','garden','pitch') else '#c5b79e' if k=='construction' else None
            if color:co.surface(ga.intersection(x.geometry,cell),'green',color,.005)
        for x in rails:co.surface(ga.intersection(x.geometry.buffer(1.35,cap_style='flat'),cell),'rail','#8c8171',.03)
        ga.stage='buildings';localbuild=bi.query(halo);df=b.frame([dict(geometry=x.geometry) for x in localbuild]);urban=u.Urban(df,[x.road.axis for x in near],ground);obstacles=u.ObstacleIndex([ground,*[x.geometry for x in near if x.road.structure_role!='GROUND'],*df.geometry,*[x.geometry for x in waters],*[x.geometry.buffer(1.5) for x in rails]])
        for x in localbuild:
            g=x.geometry;ga.feature=str(x.source_id);anchor=g.representative_point()
            if not extent.covers(anchor) or not cell.covers(anchor) or (math.floor(anchor.x/CELL)!=int(key.split('_')[0]) or math.floor(anchor.y/CELL)!=int(key.split('_')[1])):continue
            h,hs=e.height_for(x.height_m,g.area);overlap=ga.intersection(g,ground).area/max(g.area,1e-9);grade_review=any(ga.intersection(g,x.geometry).area/max(g.area,1e-9)>.10 for x in elevated if x.geometry.intersects(g));group='building_conflicts' if overlap>.025 or grade_review else 'buildings';counts[group]+=1;counts[hs]+=1
            # Full footprints retained, details from R4; one owner cell only.
            try:urban.house(co,g,-.18,h+.18,str(x.source_id),group)
            except sh.errors.GEOSException as exc:
                ga.failure('building_mesh',[g],exc);raise
            for p in e.parts(g):
                roof,wall=e.building_mesh(p,-.18,h+.18);co.add(roof,group,u.ROOF[u.seed(x.source_id)%len(u.ROOF)],far=True);co.add(wall,group,u.WALL[(u.seed(x.source_id)//7)%len(u.WALL)],far=True)
            inventory.append(dict(source_id=str(x.source_id),source_layer=str(x.source_layer),height_m=h,height_origin=hs,group=group,overlap_fraction=overlap))
        # Deterministic screened roadside/green planting; no infill of empty housing plots.
        ga.stage='vegetation';ga.feature=None;planted=[]
        for x in active:
            r=x.road
            if r.highway not in ('trunk','primary','secondary','tertiary'):continue
            for s in np.arange(15,r.axis.length-10,24):
                p=np.array(r.axis.interpolate(s).coords[0]);v=np.array(r.axis.interpolate(s+1).coords[0])-np.array(r.axis.interpolate(s-1).coords[0]);v/=max(1e-8,np.linalg.norm(v));n=np.array([-v[1],v[0]])
                for sign in (-1,1):
                    q=p+n*sign*(r.width_m/2+3.5);pt=Point(q)
                    if cell.buffer(-3).covers(pt) and u.terrain_safe_tree(*q,1.5,obstacles,cell,planted):u.crown(co,*q,1.5,4.8);planted.append((*q,1.5));counts['trees']+=1
        counts['facades']+=urban.facades;co.flush();ga.save()
        print(f'[R5 {map_id}] cell {key} OK',flush=True)
    ga.stage='finalize';ga.save();layers=writer.finish();meta=dict(id=map_id,**conf,layers=layers,default_hidden=['building_conflicts','facades_conflict'],building_count=len(inventory),fine_triangles=sum(writer.tris.values()),coarse_triangles=sum(writer.coarse.values()),source_attribution='OSM · Overture · Google Open Buildings · Microsoft · Copernicus DSM; modeled visual geometry',street_camera=camera,counts=dict(counts),source='R0 Fix03')
    e.write(out/'map.json',meta);b.dump(out/'building_inventory.json',inventory)
    # Anchors for R6 are model candidates, not live/verified incident or camera locations.
    focus=Point(*b.TO_METRIC.transform(*conf['focus']));major=[r for r in roads if r.lanes and r.structure_role=='GROUND' and r.highway.removesuffix('_link') in ('motorway','trunk','primary','secondary','tertiary')];anchors=[]
    if major:
        near=min(major,key=lambda r:r.axis.distance(focus));q=near.axis.interpolate(near.axis.project(focus));lon,lat=b.TO_GEO.transform(q.x,q.y);anchors=[dict(event=ev,road_id=near.road_id,lonlat=[lon,lat],station_m=near.axis.project(q),height_m=terrain([q.x,q.y]),status='MODEL_CANDIDATE_NOT_EVENT_SOURCE') for ev in conf.get('events',[])]
    b.dump(out/'SCENARIO_ANCHORS.json',dict(events=anchors,signal_camera_uav='NOT_BOUND_TO_GD2_INFRASTRUCTURE_YET'))
    binding=bind.bind_network(binding_net,profiles,out/'SUMO_BINDING.json') if binding_net else {'status':'NETWORK_NOT_SUPPLIED','mapped':0}
    for name in ('map.json','building_inventory.json','road_profiles.json','source_topology.json','SCENARIO_ANCHORS.json','SUMO_BINDING.json','R5_GEOMETRY_AUDIT.json','R5_TUNNEL_AUDIT.json'):
        if (out/name).exists():writer.files[name]=e.digest(out/name)
    e.write(out/'CHECKSUMS.json',writer.files);report=dict(status='COMPILED_MODEL_REVIEW_REQUIRED',map=map_id,cells=len(all_cells),roads=len(roads),source_issues=issues,geometry_audit={'layers':ga.layers,'events':len(ga.events),'quarantined':sum(x['action']=='QUARANTINE' for x in ga.events)},buildings=len(inventory),counts=dict(counts),roundabouts=len(rings),corridors=len(warp.records),bridge_candidates=bridge,tunnel_bound=sorted(tunnel_ok),tunnel_folded_sections=sum(len(t['folded_sections']) for t in tunnel_audit),tunnel_unresolved=sorted(set(tunnels)-tunnel_ok),bridge_max_grade_model=max_grade,terrain=dict(min_m=float(terrain.z.min()),max_m=float(terrain.z.max()),model='DSM_LOWER_ENVELOPE'),scenario_anchors=len(anchors),landmarks='REFERENCE_R4_ONLY; others pending',binding=binding,scalar_samples=dict(scalar_samples),integrity=tt.verify(out));
    if probe_cells is not None:
        report.update(status='PROBE_ONLY',probe_cells=[x[0] for x in all_cells]);b.dump(out/'R5_PROBE_ACCEPTANCE.json',report)
    else:b.dump(out/'R5_MAP_ACCEPTANCE.json',report)
    return report
