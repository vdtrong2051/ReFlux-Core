"""R2 physical corridor candidates + occupancy audit against exported GLB.
No source edits. Geometry estimates are not surveyed curbs or structural clearance.
"""
from __future__ import annotations
import argparse, collections, json, math, shutil, time
from pathlib import Path
import numpy as np
import geopandas as gp
import shapely as sh
from shapely.geometry import Point, LineString, Polygon, MultiPoint
from . import r1_bcd as b
from . import r1_ef as e
from . import road_reconstruction as recon

EPS=.01
MAJOR={'trunk','primary','secondary','tertiary'}
def log(*a): print('[R2]',*a,flush=True)
def poly(g): return b.polygon(g)
def union(gs): return poly(sh.union_all(list(gs)))
def nodes(r):return set(json.loads(r.source_nodes_json))
def normal(line,d):
    a=line.interpolate(max(0,d-1.5));c=line.interpolate(min(line.length,d+1.5));v=np.array([c.x-a.x,c.y-a.y]);n=np.linalg.norm(v)
    return np.array([-v[1],v[0]])/n if n>1e-8 else None
def road_dict(x):
    r=x._asdict();r['nodes']=json.loads(x.profile_nodes_json);r['z']=None if not isinstance(x.profile_vertex_z_rel_json,str) else json.loads(x.profile_vertex_z_rel_json)
    for k in ('corridor_sections_json','local_envelope_json','deck_partner_ids','section_center_xy'):
        if not isinstance(r.get(k),str):r.pop(k,None)
    for k in ('deck_width_m',):
        if not np.isfinite(r.get(k,np.nan)):r[k]=None
    return r

def pair_eligible(a,c,p):
    if a.structure_role!='GROUND' or c.structure_role!='GROUND' or a.lanes<=0 or c.lanes<=0:return False
    if a.width_source!='CLASS_OR_LANE_ESTIMATE' or c.width_source!='CLASS_OR_LANE_ESTIMATE':return False
    # A merge can share its terminal node. Decide by local separation, not
    # minimum distance of the entire pair of ways.
    if a.geometry.distance(p)<.05 and c.geometry.distance(p)<.05:return False
    if b.local_angle(a.geometry,c.geometry,p)>25:return False
    # Same named corridor OR parallel major/side/service carriageways.
    ca,cb=a.highway.removesuffix('_link'),c.highway.removesuffix('_link')
    return bool((a.name and a.name==c.name) or (ca in MAJOR and cb in MAJOR|{'service'}) or (cb in MAJOR and ca in MAJOR|{'service'}))

def partition_pair(a,c,overlap,district):
    clip=overlap.buffer(max(a.width_m,c.width_m)+6);sites=[];owners=[];seen=set()
    for i,r in enumerate((a,c)):
        for line in b.parts(r.geometry.intersection(clip),'LineString'):
            for xy in sh.segmentize(line,1.5).coords:
                key=tuple(round(v,5) for v in xy)
                if key not in seen:sites.append(Point(key));owners.append(i);seen.add(key)
    if len(sites)<4 or len(set(owners))!=2:return None
    cells=sh.voronoi_polygons(MultiPoint(sites),extend_to=overlap.envelope,ordered=True)
    return [union(cell.intersection(overlap) for cell,k in zip(cells.geoms,owners) if k==i) for i in (0,1)]

def reconcile(surfaces,by,district):
    rows=[dict(x._asdict()) for x in surfaces.itertuples(index=False)];original=[r['geometry'] for r in rows];tree=sh.STRtree(original);changes=[];pairs=[]
    for i,j in zip(*tree.query(original,predicate='intersects')):
        i,j=int(i),int(j)
        if i>=j:continue
        a,c=rows[i],rows[j];p=poly(a['geometry'].intersection(c['geometry']))
        if p.area<.05:continue
        ra,rc=by[a['road_id']],by[c['road_id']]
        shared=nodes(ra)&nodes(rc)
        if shared:
            sa=dict(zip(json.loads(ra.profile_nodes_json),ra.geometry.coords))
            keep=union(Point(sa[n]).buffer(max(ra.width_m,rc.width_m)*.65) for n in shared if n in sa)
            p=poly(p.difference(keep))
        if p.area<.05:continue
        if not pair_eligible(ra,rc,p.representative_point()):continue
        pairs.append((a['road_id'],c['road_id']))
        try:half=partition_pair(ra,rc,p,district)
        except sh.errors.GEOSException:continue
        if half is None or any(x.is_empty for x in half):continue
        old=[a['geometry'],c['geometry']];new=[poly(g.difference(p).union(h)) for g,h in zip(old,half)]
        if any(x.is_empty or not x.is_valid for x in new):continue
        if any(r.geometry.intersection(og.buffer(.01)).difference(g.buffer(.025)).length>.15 for r,og,g in zip((ra,rc),old,new)):continue
        if union(old).symmetric_difference(union(new)).area>.02 or new[0].intersection(new[1]).area>old[0].intersection(old[1]).area-p.area+.01:continue
        a['geometry'],c['geometry']=new;a['surface_adjustment']=c['surface_adjustment']='R2_CORRIDOR_ALLOCATION_ESTIMATE'
        changes.append(dict(road_a=a['road_id'],road_b=c['road_id'],area_m2=p.area,source='JOINT_ESTIMATED_CARRIAGEWAY_PARTITION',geometry=p))
    return rows,changes,pairs

def side_envelopes(rows,by,build):
    geoms=list(build.geometry);tree=sh.STRtree(geoms);changes=[]
    for r in rows:
        src=by[r['road_id']];line=src.geometry;shape=r['geometry']
        if src.structure_role!='GROUND' or src.highway not in ('residential','service','living_street','unclassified') or src.lane_source!='CLASS_ESTIMATE' or src.width_source!='CLASS_OR_LANE_ESTIMATE' or line.length<15:continue
        samples=[]
        for d in np.linspace(0,line.length,max(4,math.ceil(line.length/4)+1)):
            x=cross_section(line,shape,d,src.width_m)
            if x is None:continue
            l,rr,xy,n=x
            if min(l,rr)<.25:continue
            lim=[l,rr];hits=[False,False];pt=Point(xy)
            for side in (0,1):
                sign=1 if side==0 else -1;ray=LineString([xy,xy+n*sign*(lim[side]+.2)])
                for k in tree.query(ray,predicate='intersects'):
                    f=geoms[int(k)]
                    if f.intersects(line):continue
                    v=f.intersection(ray)
                    if v.is_empty:continue
                    candidate=max(.9,lim[side]-.65,v.distance(pt)-.15)
                    if candidate<lim[side]-.12:lim[side]=candidate;hits[side]=True
            samples.append((d,l,rr,xy,n,lim,hits))
        if len(samples)<4:continue
        orig=np.array([[v[1],v[2]] for v in samples]);target=orig.copy()
        for i,v in enumerate(samples):
            if i==0 or i==len(samples)-1:continue
            for side in (0,1):
                if v[6][side] and (samples[i-1][6][side] or samples[i+1][6][side]):target[i,side]=v[5][side]
        # Limit lateral taper rates; do not narrow below 2.75 m total (or original width).
        for i in range(1,len(samples)):
            delta=(samples[i][0]-samples[i-1][0])*.12;target[i]=np.minimum(target[i],target[i-1]+delta)
        for i in range(len(samples)-2,-1,-1):
            delta=(samples[i+1][0]-samples[i][0])*.12;target[i]=np.minimum(target[i],target[i+1]+delta)
        floor=np.minimum(2.75,orig.sum(axis=1));target=np.minimum(orig,target+np.maximum(0,floor-target.sum(axis=1))[:,None]/2)
        if np.max(orig-target)<.15:continue
        # Trim only the side strip between old/new station envelopes. No entire
        # corridor regeneration that would erase unobserved portions at bends.
        strips=[]
        for i in range(len(samples)-1):
            if samples[i+1][0]-samples[i][0]>5:continue
            for side in (0,1):
                if max(orig[i,side]-target[i,side],orig[i+1,side]-target[i+1,side])<.08:continue
                sign=1 if side==0 else -1;a,c=samples[i],samples[i+1];v=a[3];w=c[3];n=a[4]*sign;m=c[4]*sign
                strip=poly(Polygon([v+n*target[i,side],v+n*(orig[i,side]+.05),w+m*(orig[i+1,side]+.05),w+m*target[i+1,side]]))
                if not strip.is_empty:strips.append(strip)
        cut=union(strips).intersection(shape);new=poly(shape.difference(cut))
        if cut.area<.1 or new.is_empty or line.intersection(shape.buffer(.01)).difference(new.buffer(.025)).length>.1:continue
        r['geometry']=new;r['surface_adjustment']='R2_ASYMMETRIC_ADJACENT_FOOTPRINT_ESTIMATE';changes.append(dict(road_id=src.road_id,area_m2=cut.area,source='REPEATED_ADJACENT_EVIDENCE_BOUNDED_NOT_SURVEYED',geometry=cut))
    return changes


def cross_section(line,shape,d,width):
    p=line.interpolate(d);n=normal(line,d)
    if n is None:return None
    xy=np.array([p.x,p.y]);span=max(25.,width*3);cut=LineString([xy-n*span,xy+n*span]);g=shape.intersection(cut)
    seg=[x for x in b.parts(g,'LineString') if x.distance(p)<.035]
    if not seg:return None
    vals=np.array([np.dot(np.array(q)-xy,n) for x in seg for q in x.coords]);return max(0.,float(vals.max())),max(0.,float(-vals.min())),xy,n

def sections(rows,by):
    out=[];profiles={}
    for row in rows:
        r=by[row['road_id']];g=r.geometry;shape=row['geometry'];samples=[]
        for d in np.linspace(0,g.length,max(2,int(math.ceil(g.length/5))+1)):
            s=cross_section(g,shape,d,r.width_m)
            if s is None:continue
            l,rr,xy,n=s;samples.append((float(d),l,rr,xy,n));out.append(dict(road_id=r.road_id,corridor=r.name or r.road_id,station_m=float(d),left_m=l,right_m=rr,source=row['width_source'],geometry=LineString([xy-n*rr,xy+n*l])))
        profiles[r.road_id]=samples
    return profiles,out

def junction_rebuild(old,rows,by,node_xy,district):
    # Only mapped shared source nodes. Recompute seam from actual local width,
    # and retain source junction identities. Never infer a crossing connection.
    sm={r['road_id']:r['geometry'] for r in rows};out=[]
    for x in old.itertuples(index=False):
        ids=[i for i in json.loads(x.road_ids) if i in sm and by[i].structure_role=='GROUND'];p=Point(node_xy[str(x.node_id)])
        if len(ids)<2:continue
        widths=[]
        for i in ids:
            r=by[i];s=cross_section(r.geometry,sm[i],r.geometry.project(p),r.width_m)
            if s:widths.append(sum(s[:2]))
        if not widths:continue
        seam=p.buffer(min(widths)/2,quad_segs=6);region=p.buffer(max(by[i].width_m for i in ids)*1.5)
        g=union([seam,*[sm[i].intersection(region) for i in ids]]).intersection(district)
        if not g.is_empty:out.append(dict(node_id=str(x.node_id),degree=int(x.degree),road_ids=json.dumps(ids),source='R2_SHARED_NODE_REBUILT_FROM_CROSS_SECTIONS',geometry=poly(g)))
    return out

def corridor_gaps(rows,by,profiles,ground,build,water,rail,existing_med,existing_sw):
    """Potential median gaps from paired opposite carriageways, plus explicit
    mapped sidewalk polygons. Unmapped pedestrian frontage is a REVIEW layer,
    not a claimed sidewalk; all source footprints remain unchanged."""
    major=[x for x in rows if x['role']=='GROUND' and by[x['road_id']].highway in MAJOR and by[x['road_id']].oneway and by[x['road_id']].name]
    axes=[by[x['road_id']].geometry for x in major];tree=sh.STRtree(axes);med=[];side=[]
    blocked=union([ground,water,rail,*build.geometry]);used=union(existing_med.geometry)
    for i,j in zip(*tree.query([x.buffer(30) for x in axes],predicate='intersects')):
        i,j=int(i),int(j)
        if i>=j:continue
        a,c=major[i],major[j];ra,rc=by[a['road_id']],by[c['road_id']]
        if ra.name!=rc.name:continue
        run=[];runs=[];prev=None
        for d,l,r,xy,n in profiles[ra.road_id]:
            p=Point(xy);g=rc.geometry;q=g.interpolate(g.project(p));v=np.array(q.coords[0])-xy;sep=float(v@n)
            nc=normal(g,g.project(q));direction=(-1 if ra.reverse else 1)*(-1 if rc.reverse else 1)
            eligible=nc is not None and (n@nc)*direction<-.85 and 3<abs(sep)<30 and abs(v@n)>.85*np.linalg.norm(v)
            if eligible:
                ss=cross_section(g,c['geometry'],g.project(q),rc.width_m)
                if ss:
                    # Bound gap by the two actual facing surface edges.
                    side_sign=1 if sep>0 else -1;near=xy+n*side_sign*(l if sep>0 else r);other_side=np.dot(nc,xy-np.array(q.coords[0]));far=np.array(q.coords[0])+nc*(ss[0] if other_side>0 else -ss[1]);gap=float((far-near)@n)*side_sign
                    if 0.8<=gap<=15 and (prev is None or d-prev<=7):run.append((near,far));prev=d;continue
            if len(run)>=4:runs.append(run)
            run=[];prev=None
        if len(run)>=4:runs.append(run)
        for run in runs:
            g=poly(Polygon([x[0] for x in run]+[x[1] for x in run[::-1]])).difference(blocked).difference(used)
            for p in b.parts(g):
                if p.area>=12:med.append(dict(road_a=ra.road_id,road_b=rc.road_id,gap_at_mid_m=None,source='R2_OPPOSITE_CARRIAGEWAY_GAP_NOT_VERIFIED_MEDIAN',geometry=p));used=union([used,p])
    # Detect available pedestrian frontage on arterials, using actual gap to
    # nearby buildings. Do not synthesize pavement in empty city blocks.
    building_tree=sh.STRtree(list(build.geometry));footprints=list(build.geometry);old=union(existing_sw.geometry)
    for row in rows:
        r=by[row['road_id']]
        if r.structure_role!='GROUND' or r.highway not in MAJOR or r.lanes<2:continue
        tag=json.loads(r.tags)
        if str(tag.get('sidewalk','')).lower() in ('no','none','separate'):continue
        for sign in (1,-1):
            run=[];runs=[];prev=None
            for d,l,rr,xy,n in profiles[r.road_id]:
                edge=xy+n*sign*(l if sign>0 else rr);ray=LineString([edge,edge+n*sign*5]);near=[]
                for k in building_tree.query(ray,predicate='intersects'):
                    v=footprints[int(k)].intersection(ray)
                    if not v.is_empty:near.append(v.distance(Point(edge)))
                if near and 1.5<=min(near)<=5 and (prev is None or d-prev<=7):run.append((edge,edge+n*sign*min(1.8,min(near)-.1)));prev=d;continue
                if len(run)>=4:runs.append(run)
                run=[];prev=None
            if len(run)>=4:runs.append(run)
            for run in runs:
                g=poly(Polygon([x[0] for x in run]+[x[1] for x in run[::-1]])).difference(blocked).difference(old)
                for p in b.parts(g):
                    if p.area>=12:side.append(dict(road_id=r.road_id,side='left' if sign>0 else 'right',width_m=1.8,source='R2_POTENTIAL_PEDESTRIAN_FRONTAGE_NOT_MAPPED_SIDEWALK',geometry=p));old=union([old,p])
    return med,side


def marking_mesh(rows,by,profiles,junctions,origin):
    # Continuous station-relative lane offsets. Stroke polygons, not merely
    # center lines, must be contained by the actual road polygon.
    mask=union(x['geometry'] for x in junctions if x['degree']>=3);marks=[];tri=[];outside=0.;count=0
    for row in rows:
        r=by[row['road_id']];rd=road_dict(r);n=int(r.lanes);shape=row['geometry'];ss=profiles[r.road_id]
        if n<2 or rd['z'] is None or len(ss)<2:continue
        safe=shape.buffer(-.06)
        if r.structure_role=='GROUND':safe=safe.difference(mask)
        for k in range(1,n):
            pts=[];prev=None;runs=[]
            for d,l,rr,xy,norm in ss:
                if l+rr<.15:continue
                q=xy+norm*(-rr+(l+rr)*k/n)
                if prev is not None and d-prev>8 and len(pts)>1:runs.append(pts);pts=[]
                pts.append(q);prev=d
            if len(pts)>1:runs.append(pts)
            for run in runs:
                line=LineString(run);stroke=poly(line.buffer(.055,cap_style='flat',join_style='round').intersection(safe))
                if stroke.area<.005:continue
                outside+=stroke.difference(shape).area;count+=1
                marks.append(dict(road_id=r.road_id,marking_id=f'{r.road_id}:{k}:{count}',role=r.structure_role,source='R2_STATION_RELATIVE_LANE_ESTIMATE',geometry=stroke));tri.append(b.profile_triangles(stroke,rd,origin,.025))
    return marks,tri,outside

def surface_slice(tris,z0,z1):
    """Clip triangle exactly to prism vertical range before projecting to XY."""
    res=[]
    for t in tris:
        if t[:,2].min()>z1 or t[:,2].max()<z0:continue
        a=list(t)
        for z,sgn in ((z0,1),(z1,-1)):
            out=[]
            if not a:break
            prev=a[-1];pv=(prev[2]-z)*sgn>=0
            for cur in a:
                cv=(cur[2]-z)*sgn>=0
                if pv!=cv:out.append(prev+(cur-prev)*((z-prev[2])/(cur[2]-prev[2])))
                if cv:out.append(cur)
                prev,pv=cur,cv
            a=out
        if len(a)>=3:
            g=Polygon(np.array(a)[:,:2]);
            if g.is_valid and g.area>1e-10:res.append(g)
    return union(res)

def local_mesh(path,origin):
    for name,t in e.glb_triangles(path):
        q=t[:,:,[0,2,1]].copy();q[:,:,1]*=-1;q[:,:,:2]+=origin;yield name,q

def occupancy(build,ground,mesh,rail,water,sidewalk,unknown,origin,concept):
    ground_triangles=[Polygon(t[:,:2]) for name,ts in local_mesh(mesh,origin) if name=="ground_road" for t in ts]; ground_tree=sh.STRtree(ground_triangles)
    for geom in (rail,water,sidewalk,unknown):sh.prepare(geom)
    elevated=[];concepts=[]
    for name,t in local_mesh(mesh,origin):
        if name in ('HUE_RING','HUE_UPPER','HUE_APPROACH_CANDIDATE','deck','generic_bridge'):elevated.append(t)
    concept_mesh=list(local_mesh(concept,origin));screened=any(n=='concept_railings' for n,_ in concept_mesh)
    for name,t in concept_mesh:
        if name!='concept_piers' or screened:concepts.append(t)
    elev=np.concatenate(elevated) if elevated else np.empty((0,3,3));con=np.concatenate(concepts) if concepts else np.empty((0,3,3))
    proj=surface_slice(elev,-100,1000);cache={};records=[];overlays=[];stats=collections.Counter();source_conf=collections.Counter()
    for i,x in enumerate(build.itertuples(index=False)):
        g=x.geometry;h,_=e.height_for(x.height_m,g.area);z0=-.1;z1=z0+h
        if h not in cache:cache[h]=(surface_slice(elev,z0,z1),surface_slice(con,z0,z1))
        ev,co=cache[h];hits={k:poly(g.intersection(v)) for k,v in [('ELEVATED_MESH',ev),('CONCEPT_STRUCTURE',co),('RAIL',rail),('WATER',water),('SIDEWALK',sidewalk),('UNRESOLVED_VERTICAL',unknown)] if not v.is_empty and sh.intersects(v,g)}
        hits['GROUND_SURFACE']=union(g.intersection(ground_triangles[int(k)]) for k in ground_tree.query(g,predicate='intersects'))
        hits={k:v for k,v in hits.items() if v.area>EPS};area=union(hits.values()).area;fraction=area/g.area
        projected=proj.intersects(g) and proj.intersection(g).area>EPS if not proj.is_empty else False
        actual=set(hits)-{'UNRESOLVED_VERTICAL'}
        if actual:
            cls='VERTICAL_CONFLICT' if actual&{'ELEVATED_MESH','CONCEPT_STRUCTURE'} else 'BUILDING_SOURCE_SUSPECT' if fraction>=.5 and actual&{'GROUND_SURFACE','RAIL','WATER'} else 'ROAD_GEOMETRY_OR_BUILDING_REVIEW'
        elif hits:cls='UNRESOLVED'
        elif projected:cls='VALID_GRADE_SEPARATION_MODEL'
        else:cls='NO_DETECTED_CONFLICT'
        stats[cls]+=1;source_conf.update(hits.keys());key=dict(source_layer=str(x.source_layer),source_id=str(x.source_id));record={**key,'classification':cls,'height_model_m':h,'overlap_m2':area,'building_overlap_fraction':fraction,'reasons_json':json.dumps({k:round(v.area,6) for k,v in hits.items()}),'geometry':g};records.append(record)
        if hits:overlays.append({**key,'issue':cls,'overlap_m2':area,'building_overlap_fraction':fraction,'axis_road_ids_json':'[]','geometry':union(hits.values())})
        if i%4000==0:log('occupancy',i,'/',len(build))
    # Duplicate candidates: report separately; no source footprint is deleted.
    geoms=list(build.geometry);tree=sh.STRtree(geoms);dupes=[]
    for i,j in zip(*tree.query(geoms,predicate='intersects')):
        i,j=int(i),int(j)
        if i>=j:continue
        a,c=geoms[i],geoms[j];area=a.intersection(c).area
        if area/(a.area+c.area-area)>=.85:dupes.append(dict(a=str(build.iloc[i].source_id),b=str(build.iloc[j].source_id),iou=area/(a.area+c.area-area)))
    return records,overlays,dict(stats),dict(source_conf),dupes

def save(p,name,rows):
    if isinstance(rows,gp.GeoDataFrame):g=rows
    else:g=b.frame(rows)
    # Existing layer overwrite only within private copied GPKG.
    g.to_file(p,layer=name,driver='GPKG',index=False,mode='w')

def compile_r2(src,dsm,out,reference=None):
    src,dsm,out=map(Path,(src,dsm,out));out.mkdir(parents=True,exist_ok=False);t=time.monotonic();r,m=e.load_source(src,dsm);p=out/'physical_district.gpkg';shutil.copy2(src/p.name,p)
    for name in ['source_topology.json','structure_concept.glb','structure_concept.json','continuous_upper_profiles.json']:
        shutil.copy2(src/name,out/name)
    def layer(n):return gp.read_file(p,layer=n)
    roads=layer('source_roads');by={x.road_id:x for x in roads.itertuples(index=False)};surfaces=layer('road_surface_candidates');district=b.metric_bounds(m['bbox_wgs84']);origin=np.array(m['origin_utm49n']);build=layer('building_context_candidates');top=e.read(out/'source_topology.json');xy={str(x['id']):x['xy_m'] for x in top['nodes']};oldground=layer('ground_render_union').geometry.iloc[0]
    log('B corridor allocation and station sections');rows,changes,pairs=reconcile(surfaces,by,district);sidechanges=side_envelopes(rows,by,build);profiles,sec=sections(rows,by)
    log('C reconstruct unified ground boundary and periodic roundabouts');ground,junc,ground_rings,ground_qa=recon.ground_geometry(rows,by,district,list(layer('osm_road_area_patches').geometry));decks=layer('deck_candidates').to_dict('records');log('C elevated ring and ramp seams');elevated,elevated_records,elevated_qa=recon.elevated_geometry(rows,decks,by,origin,district);marks,marktris,outside,ring_marks=recon.rebuilt_markings(rows,by,ground,ground_rings,elevated_records,junc,origin)
    # Retain mapped sidewalks; crop them against final vehicle surface only
    # when their original mapping is not itself a path surface.
    sw=layer('sidewalk_candidates');med=layer('median_gap_candidates');med=med.copy();med.geometry=med.geometry.map(lambda g:poly(g.difference(ground)));med=med[~med.geometry.is_empty].copy();water=union(layer('water_context').geometry);rail=union(g.buffer(1.5,cap_style='flat') for g in layer('railway_context').geometry);log('C median and pedestrian frontage candidates');newmed,frontage=corridor_gaps(rows,by,profiles,ground,build,water,rail,med,sw);med=b.frame([*med.to_dict('records'),*newmed,*[dict(road_a=next(iter(g)),road_b='',gap_at_mid_m=None,source='RECONSTRUCTION_PROTECTED_ROUNDABOUT_ISLAND',geometry=island) for g,axis,shape,island in ground_rings]])
    old_glb=src/'physical_candidate.glb';groups=[]
    for name,tri in e.glb_triangles(old_glb):
        if name=='sidewalk':groups.append((name,[tri.reshape(-1,3)],[.63,.61,.57,1]))
    groups.extend([(name,arr,[.52,.53,.55,1] if name=='deck' else [.18,.21,.24,1]) for name,arr in elevated.items()]);groups.extend([('ground_road',[b.mesh_triangles(ground,lambda _:0,origin)],[.18,.21,.24,1]),('lane_marking',marktris,[.87,.87,.78,1])]);mesh=b.export_glb(out/'physical_candidate.glb',groups,origin);qa=b.audit_glb(out/'physical_candidate.glb');e.write(out/'GLB_AUDIT.json',qa)
    log('A/D occupancy on final mesh');ground_ts=np.concatenate([t for name,t in local_mesh(out/'physical_candidate.glb',origin) if name=='ground_road']);ground_mesh_delta=abs(float(sh.area(sh.polygons(ground_ts[:,:,:2])).sum())-ground.area);sidewalk=union(sw.geometry);unknown=union(x['geometry'] for x in rows if x['role']=='OTHER_GRADE_SEPARATED');records,overlays,stats,reasons,dupes=occupancy(build,ground,out/'physical_candidate.glb',rail,water,sidewalk,unknown,origin,out/'structure_concept.glb')
    # Keep all original footprints; overlays are evidence, not building geometry.
    for name,data in [('road_surface_candidates',rows),('deck_candidates',decks),('junction_candidates',junc),('ground_render_union',[dict(geometry=ground)]),('median_gap_candidates',med),('building_road_conflicts',overlays),('r2_occupancy_inventory',records),('r2_cross_sections',sec),('r2_lane_strokes',marks)]:save(p,name,data)
    ringout=[dict(role='GROUND',road_ids=json.dumps(list(g)),geometry=shape) for g,axis,shape,island in ground_rings]+[dict(role='HUE_RING',road_ids=json.dumps(list(x['group'])),geometry=x['geometry']) for x in elevated_records if 'group' in x]
    if ringout:save(p,'reconstruction_unified_rings',ringout)
    e.write(out/'R2_RECONSTRUCTION_QA.json',dict(ground=ground_qa,elevated=elevated_qa,continuous_ring_markings=ring_marks,scope='Visual candidate. No surveyed boundary requirement. Source topology unchanged.'))
    if changes:save(p,'r2_parallel_allocations',changes)
    if sidechanges:save(p,'r2_asymmetric_envelope_changes',sidechanges)
    if frontage:save(p,'r2_pedestrian_frontage_candidates',frontage)
    # Verify no source geometry or IDs changed after output serialization.
    check=layer('building_context_candidates');e.need(list(check.source_id)==list(build.source_id) and all(a.equals_exact(c,0) for a,c in zip(check.geometry,build.geometry)),'footprint changed');e.need(e.digest(out/'source_topology.json')==e.digest(src/'source_topology.json'),'topology changed')
    e.write(out/'R2_DUPLICATE_CANDIDATES.json',dupes);e.write(out/'R2_OCCUPANCY.json',[{k:v for k,v in x.items() if k!='geometry'} for x in records]);
    # Report remaining same-level overlaps; local node joins are explicitly identified.
    overlap=[];gg=[x['geometry'] for x in rows];tree=sh.STRtree(gg)
    for i,j in zip(*tree.query(gg,predicate='intersects')):
        i,j=int(i),int(j)
        if i>=j or rows[i]['role']!='GROUND' or rows[j]['role']!='GROUND':continue
        g=poly(gg[i].intersection(gg[j]));a,c=by[rows[i]['road_id']],by[rows[j]['road_id']]
        if g.area<.05:continue
        shared=nodes(a)&nodes(c);local=union(Point(xy[k]).buffer(max(a.width_m,c.width_m)*1.5) for k in shared if k in xy)
        if g.difference(local).area>.05:overlap.append(dict(road_a=a.road_id,road_b=c.road_id,area_m2=g.difference(local).area,geometry=g.difference(local)))
    if overlap:save(p,'r2_remaining_same_level_overlap',overlap)
    ref={'status':'MISSING_INDEPENDENT_BOUNDARIES'}
    if reference:
        f=gp.read_file(reference);e.need(f.crs is not None,'reference CRS required');f=f.to_crs(32649);e.need(len(f)>0 and f.geometry.is_valid.all(),'invalid reference');ref={'status':'REFERENCE_COMPARISON_NOT_SURVEY_CERTIFICATION','sha256':e.digest(reference),'area_m2':float(f.geometry.area.sum()),'intersection_m2':float(ground.intersection(union(f.geometry)).area)}
    clean=stats.get('NO_DETECTED_CONFLICT',0)+stats.get('VALID_GRADE_SEPARATION_MODEL',0);gates={'topology':'PASS_BYTE_IDENTICAL','footprints':'PASS_UNCHANGED','mesh':qa['status'],'markings':'PASS_CONTAINMENT' if outside<.001 and marks else 'FAIL','ground_mesh_agreement':'PASS_MODEL' if ground_mesh_delta<1.0 else 'REVIEW_REQUIRED','independent_boundaries':ref['status'],'same_level_overlap':'REVIEW_REQUIRED' if overlap else 'NO_DETECTED_OVERLAP','occupancy':'MODEL_CLASSIFIED_NOT_GROUND_TRUTH','junctions':'CANDIDATE_REVIEW_REQUIRED','clearance':'DEFERRED_R3','visual':'WINDOWS_REVIEW_REQUIRED'}
    report=dict(reconstruction=dict(ground=ground_qa,elevated=elevated_qa,continuous_ring_markings=ring_marks),status='R2_RECONSTRUCTION_VISUAL_REVIEW_REQUIRED',source_bcd_sha256=e.digest(src/'physical_district.gpkg'),source_topology_sha256=e.digest(out/'source_topology.json'),roads=len(roads),buildings=len(build),corridor_names=len({x.name for x in by.values() if x.name}),parallel_allocations=len(changes),asymmetric_road_adjustments=len(sidechanges),asymmetric_area_removed_m2=sum(x['area_m2'] for x in sidechanges),parallel_allocation_area_m2=sum(x['area_m2'] for x in changes),sections=len(sec),junctions=len(junc),marking_strokes=len(marks),new_median_candidates=len(newmed),potential_frontage_candidates=len(frontage),ground_mesh_total_area_difference_m2=ground_mesh_delta,marking_outside_area_m2=outside,ground_area_before=float(oldground.area),ground_area_after=float(ground.area),same_level_unconnected=len(overlap),building_classes=stats,building_reason_counts=reasons,clean_model_candidates=clean,review_buildings=len(build)-clean,duplicates_pairs=len(dupes),reference=ref,mesh=qa,gates=gates,seconds=round(time.monotonic()-t,2))
    e.write(out/'R2_ACCEPTANCE.json',report);m['mesh']=mesh;m['render_policy']='R2 reconstruction: joined boundary fillets, continuous ring lanes; unresolved grades remain excluded';e.write(out/'physical_scene_manifest.json',m)
    r['gates'].update({'r2_'+k:v for k,v in gates.items()});r['layers']['building_road_conflicts']=len(overlays);r['layers']['lane_marking_candidates']=len(marks)
    for name in ['physical_district.gpkg','physical_candidate.glb','physical_scene_manifest.json','source_topology.json','structure_concept.glb','continuous_upper_profiles.json']:
        f=out/name;r['artifacts'][name]={'sha256':e.digest(f),'bytes':f.stat().st_size}
    e.write(out/'R1_BCD_ACCEPTANCE.json',r);log(json.dumps(report,ensure_ascii=False));return report

def main():
    p=argparse.ArgumentParser();p.add_argument('--bcd',type=Path,required=True);p.add_argument('--dsm',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--reference',type=Path);a=p.parse_args();compile_r2(a.bcd,a.dsm,a.out,a.reference)
if __name__=='__main__':main()
