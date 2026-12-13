"""R1 static presentation compiler. Does not mutate BCD, SUMO, R0 or source footprints."""
from __future__ import annotations
import argparse, hashlib, json, math, struct, time, collections, sqlite3
from pathlib import Path
import numpy as np
import geopandas as gp
import shapely as sh
from shapely.geometry import Polygon, box, LineString, Point
from shapely.geometry.polygon import orient
from pyproj import Transformer
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import reproject, Resampling
from rasterio.features import rasterize
from scipy.ndimage import percentile_filter, distance_transform_edt, gaussian_filter

CELL=256.; STEP=10.
WALLS=['#d5c6b4','#d5d1c7','#c5cdd0','#e1d7c2','#c9c2b7','#e4dfd6']
ROOFS=['#a5a6a0','#ba8b75','#b7b3a9','#859b9b','#c7bbae','#a8b0b4']
ROAD_COLORS={'ground_road':('roads','#52565b'),'HUE_APPROACH_CANDIDATE':('roads','#5c6268'),'HUE_RING':('roads','#5c6268'),'HUE_UPPER':('roads','#61666b'),'deck':('structures','#a6a8a5'),'sidewalk':('sidewalks','#c6bdb1'),'lane_marking':('markings','#f1eee2'),'generic_bridge':('roads','#52565b')}
CONCEPT_COLORS={'concept_tower':('concept','#d5dadb'),'concept_stays':('concept','#d6d9db'),'concept_piers':('concept_piers','#a6aaa9'),'concept_railings':('railings','#b5b6b1')}

def digest(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(p,v):Path(p).write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def need(ok,msg):
    if not ok:raise ValueError(msg)
def parts(g):
    if g.geom_type=='Polygon':return [g]
    if g.geom_type in ('MultiPolygon','GeometryCollection'):return [p for v in g.geoms for p in parts(v)]
    return []
def triangles(poly):
    """Constrained triangulation: no hole fill, no clipping/shrinking."""
    p=orient(poly,sign=1.0)
    a=[]
    for t in sh.constrained_delaunay_triangles(p).geoms:
        if t.area>1e-10:a.append(np.asarray(orient(t,sign=1.0).exterior.coords)[:3,:2])
    result=np.asarray(a,dtype=float).reshape(-1,3,2)
    need(len(result)>0,'empty polygon triangulation')
    d=result[:,1]-result[:,0];e=result[:,2]-result[:,0]
    area=np.sum(np.abs(d[:,0]*e[:,1]-d[:,1]*e[:,0]))*.5
    need(abs(area-p.area)<=max(1e-5,p.area*1e-7),'roof area not preserved')
    return result

def level(t,z):
    t=np.asarray(t);return np.concatenate([t,np.broadcast_to(np.asarray(z),t.shape[:-1])[...,None]],axis=-1)

def building_mesh(g,base,height):
    roofs=[];walls=[]
    for p in parts(g):
        p=orient(p,sign=1.0);roofs.append(level(triangles(p),base+height))
        for ring in [p.exterior,*p.interiors]:
            pts=np.asarray(ring.coords)[:,:2];a=pts[:-1];b=pts[1:];keep=np.linalg.norm(b-a,axis=1)>1e-8;a=a[keep];b=b[keep]
            a0=level(a,base);b0=level(b,base);a1=level(a,base+height);b1=level(b,base+height)
            walls.extend((np.stack([a0,b0,b1],axis=1),np.stack([a0,b1,a1],axis=1)))
    return np.concatenate(roofs),np.concatenate(walls)

def height_for(raw,area):
    if raw is not None and math.isfinite(float(raw)) and float(raw)>0:return float(raw),'SOURCE_HEIGHT'
    # Explicit neutral LoD1 archetypes, not inferred actual floor count.
    return (3.4 if area<22 else 6.6 if area<160 else 9.8 if area<450 else 8.0),'ARCHETYPE_AREA_ESTIMATE'

def glb_triangles(path):
    b=Path(path).read_bytes();magic,ver,size=struct.unpack_from('<4sII',b);need(magic==b'glTF' and ver==2 and size==len(b),'invalid GLB header')
    n,typ=struct.unpack_from('<I4s',b,12);need(typ==b'JSON','GLB JSON missing');j=json.loads(b[20:20+n]);off=20+n;bn,bt=struct.unpack_from('<I4s',b,off);need(bt==b'BIN\x00','GLB BIN missing');data=memoryview(b)[off+8:off+8+bn]
    def acc(i):
        a=j['accessors'][i];v=j['bufferViews'][a['bufferView']];need('sparse' not in a and 'byteStride' not in v and v.get('buffer',0)==0,'unsupported GLB accessor');dt={5126:'<f4',5125:'<u4',5123:'<u2',5121:'u1'}[a['componentType']];k={'VEC3':3,'SCALAR':1}[a['type']];return np.frombuffer(data,dtype=dt,count=a['count']*k,offset=v.get('byteOffset',0)+a.get('byteOffset',0)).reshape(-1,k)
    for node in j['nodes']:
        need(set(node)<= {'mesh','name'},'unexpected GLB node transform')
        for p in j['meshes'][node['mesh']]['primitives']:
            need(p.get('mode',4)==4,'non-triangle GLB');v=acc(p['attributes']['POSITION']).astype(float);v=v[acc(p['indices']).ravel()] if 'indices' in p else v
            yield j['materials'][p['material']]['name'],v.reshape(-1,3,3)

class Tiles:
    def __init__(self,out,origin):
        self.heightfield=None;self.out=Path(out);self.origin=np.asarray(origin);self.data=collections.defaultdict(lambda:collections.defaultdict(list));self.quantization_drops=collections.Counter();self.quantization_area=collections.defaultdict(float);self.to_geo=Transformer.from_crs(32649,4326,always_xy=True);self.to_ecef=Transformer.from_crs(4979,4978,always_xy=True)
    def add(self,t,layer,color,anchor=None):
        t=np.asarray(t,dtype=float).reshape(-1,3,3)
        if not len(t):return
        if self.heightfield is not None and layer!='dsm':
            if layer in ('roads','structures','markings','sidewalks','water','green','medians','rail','frontage'):
                from .r3 import subdivide_long
                t=subdivide_long(t,15.)
            t=t.copy();t[:,:,2]+=self.heightfield(t[:,:,:2])
        need(np.isfinite(t).all(),'nonfinite geometry')
        cross=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);need(np.all(np.linalg.norm(cross,axis=1)>1e-10),'degenerate triangle')
        xy=np.broadcast_to(anchor,(len(t),2)) if anchor is not None else t[:,:,:2].mean(1)
        ij=np.floor((xy-self.origin)/CELL).astype(int)
        for key in np.unique(ij,axis=0):
            i,j=key;self.data[(layer,int(i),int(j))][color].append(t[np.all(ij==key,axis=1)])
    def ecef(self,p):
        lon,lat=self.to_geo.transform(p[...,0],p[...,1]);return np.stack(self.to_ecef.transform(lon,lat,p[...,2]),axis=-1)
    def export(self):
        root=self.out/'tiles';root.mkdir(parents=True,exist_ok=True);rows=[]
        for (layer,i,j),groups in sorted(self.data.items()):
            origin=self.ecef(np.array([*(self.origin+CELL*(np.array([i,j])+.5)),0.]));arr=[];meta=[];start=0;radius=0.
            for color,chunks in sorted(groups.items()):
                t=np.concatenate(chunks).reshape(-1,3);v=self.ecef(t)-origin;radius=max(radius,float(np.max(np.linalg.norm(v,axis=1))));a=v.astype('<f4');q=a.astype(float).reshape(-1,3,3);area=np.linalg.norm(np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]),axis=1)*.5;bad=area<=1e-10
                if np.any(bad):
                    need(layer in ('conflict_overlay','frontage','medians'),'core geometry lost at float32 quantization '+layer)
                    original=v.reshape(-1,3,3)[bad];lost=float(np.linalg.norm(np.cross(original[:,1]-original[:,0],original[:,2]-original[:,0]),axis=1).sum()*.5);self.quantization_drops[layer]+=int(bad.sum());self.quantization_area[layer]+=lost;need(self.quantization_area[layer]<=.01,'diagnostic geometry quantization loss exceeds 0.01 m2');a=a.reshape(-1,3,3)[~bad].reshape(-1,3)
                if len(a):arr.append(a);meta.append(dict(color=color,start=start,count=len(a)));start+=len(a)
            if not arr:continue
            path=f'tiles/{layer}_{i}_{j}.bin';file=self.out/path;file.write_bytes(np.concatenate(arr).tobytes());rows.append(dict(path=path,layer=layer,origin=origin.tolist(),radius=radius,groups=meta,vertices=start,triangles=start//3,bytes=file.stat().st_size,sha256=digest(file)))
        return rows

def load_source(bcd,dsm):
    r=read(bcd/'R1_BCD_ACCEPTANCE.json');m=read(bcd/'physical_scene_manifest.json')
    for name in ['physical_district.gpkg','physical_candidate.glb','structure_concept.glb','physical_scene_manifest.json','source_topology.json','continuous_upper_profiles.json']:
        need(digest(bcd/name)==r['artifacts'][name]['sha256'],f'BCD checksum mismatch: {name}')
    need(digest(dsm)==r['inputs']['dsm'],'DSM checksum mismatch');need(r['gates']['vertical_alignment']=='PASS_MODEL_PROFILE','Fix02 vertical profile not accepted');need(m['horizontal_crs']=='EPSG:32649' and m['mesh_axes']=='east,relative_up,-north','unexpected mesh CRS or axes')
    with sqlite3.connect(f'file:{(bcd/"physical_district.gpkg").as_posix()}?mode=ro',uri=True) as db:need(db.execute('pragma quick_check').fetchone()[0]=='ok','GPKG integrity')
    return r,m

def grid_terrain(dsm,bounds,support,datum):
    minx,miny,maxx,maxy=bounds;nx=math.ceil((maxx-minx)/STEP)+1;ny=math.ceil((maxy-miny)/STEP)+1
    xs=minx+np.arange(nx)*STEP;ys=maxy-np.arange(ny)*STEP;tf=from_origin(xs[0]-STEP/2,ys[0]+STEP/2,STEP,STEP)
    raw=np.full((ny,nx),np.nan,dtype=np.float32);low=raw.copy()
    with rasterio.open(dsm) as src:
        a=src.read(1,masked=True).filled(np.nan).astype('float32');need(np.isfinite(a).all(),'DSM nodata needs explicit recovery');filtered=percentile_filter(a,20,size=3,mode='nearest')
        for v,srca in [(raw,a),(low,filtered)]:reproject(srca,v,src_transform=src.transform,src_crs=src.crs,dst_transform=tf,dst_crs='EPSG:32649',dst_nodata=np.nan,resampling=Resampling.bilinear)
    need(np.isfinite(raw).all() and np.isfinite(low).all(),'terrain outside DSM')
    mask=rasterize(((g,1) for g in support if not g.is_empty),out_shape=raw.shape,transform=tf,fill=0,all_touched=True,dtype='uint8')
    distance=distance_transform_edt(mask==0)*STEP;blend=np.clip((distance-STEP*2)/40,0,1);smooth=gaussian_filter(low,1)-datum
    # inherited road plane: support at -0.18 m in built/water/road areas, derived proxy elsewhere
    z=-.18+blend*smooth
    x,y=np.meshgrid(xs,ys);return np.stack([x,y,z],-1),np.stack([x,y,raw-datum],-1),tf,dict(grid=[ny,nx],dsm_min=float(raw.min()),dsm_max=float(raw.max()),support_fraction=float((blend==0).mean()),proxy_min=float(z.min()),proxy_max=float(z.max()),mode='DSM_LOWER_ENVELOPE_BLENDED_TO_BCD_FLAT_SUPPORT_NOT_DTM')

def grid_tris(g):
    a=g[:-1,:-1];b=g[1:,:-1];c=g[1:,1:];d=g[:-1,1:];return np.concatenate([np.stack([a,b,c],-2).reshape(-1,3,3),np.stack([a,c,d],-2).reshape(-1,3,3)])

def compile_scene(bcd,dsm,out,pbf=None):
    t0=time.monotonic();bcd=Path(bcd);dsm=Path(dsm);out=Path(out);out.mkdir(parents=True,exist_ok=False);r,m=load_source(bcd,dsm);o=np.asarray(m['origin_utm49n']);tiles=Tiles(out,o);gpkg=bcd/'physical_district.gpkg'
    def layer(name):
        a=gp.read_file(gpkg,layer=name);need(a.crs.to_epsg()==32649,f'{name} CRS');return a
    print('[E1] Input checksums verified',flush=True)
    build=layer('building_context_candidates');conf=layer('building_road_conflicts');roads=layer('road_surface_candidates');land=layer('landuse_context');water=layer('water_context');rail=layer('railway_context');med=layer('median_gap_candidates');deck=layer('deck_candidates');sidewalk=layer('sidewalk_candidates');
    r2=(bcd/'R2_ACCEPTANCE.json').is_file();r3=(bcd/'R3_ACCEPTANCE.json').is_file();r4=(bcd/'R4_ACCEPTANCE.json').is_file();occupancy={};urban=None
    if r4:
        from .r4_urban import Urban, decorate
        source_roads=layer('source_roads');urban=Urban(build,source_roads.geometry,layer('ground_render_union').geometry.iloc[0])
    if r3:
        from .r3 import HeightField
        from .r1_bcd import metric_bounds
        tiles.heightfield=HeightField(dsm,metric_bounds(m['bbox_wgs84']).bounds,float(m['vertical_reference']['datum_dsm_m']))
    if r2:
        occ=layer('r2_occupancy_inventory');occupancy={(str(x.source_layer),str(x.source_id)):str(x.classification) for x in occ.itertuples()};need(len(occupancy)==len(build),'R2 occupancy inventory incomplete')
    conflicts={(str(x.source_layer),str(x.source_id)):float(x.building_overlap_fraction) for x in conf.itertuples()};need(len(conflicts)==len(conf),'duplicate conflict IDs')
    need(len(build)==r['layers']['building_context_candidates'],'building count mismatch');need(not build.duplicated(['source_layer','source_id']).any(),'duplicate building IDs')
    nheight=collections.Counter();nconf=collections.Counter();nparts=0;area=0.;records=[]
    for i,x in enumerate(build.itertuples()):
        g=x.geometry;need(g.is_valid and not g.is_empty,f'invalid footprint {x.source_id}');h,hs=height_for(x.height_m,g.area);nheight[hs]+=1;nparts+=len(parts(g));area+=g.area
        key=(str(x.source_layer),str(x.source_id));f=conflicts.get(key,0.);group='building_conflicts' if key in conflicts else 'buildings';nconf[group]+=1
        if r2:need((occupancy[key] not in ('NO_DETECTED_CONFLICT','VALID_GRADE_SEPARATION_MODEL'))==(key in conflicts),'occupancy group mismatch')
        styles=[]
        if r4:styles=urban.house(tiles,g,-.25,h+.15,str(x.source_id),group)
        else:
            color=int(hashlib.sha256(str(x.source_id).encode()).hexdigest()[:8],16)%len(WALLS);roof,wall=building_mesh(g,-.25 if r3 else -.1,h+.15 if r3 else h);anchor=np.asarray(g.representative_point().coords)[0];tiles.add(roof,group,ROOFS[color],anchor);tiles.add(wall,group,WALLS[color],anchor)
        records.append(dict(source_layer=key[0],source_id=key[1],height_m=h,height_origin=hs,area_m2=g.area,road_overlap_fraction=f,layer=group,classification=occupancy.get(key,'R1_LEGACY'),architecture_archetypes=styles))
        if i%3000==0:print(f'[E2] Buildings {i}/{len(build)}',flush=True)
    need(nconf['building_conflicts']==len(conflicts),'missing conflicting footprint')
    write(out/'building_inventory.json',records)
    print('[E3] Preserve road GLB triangles, reproject exact UTM vertices to ECEF',flush=True)
    meshcounts={}
    for f,colors in [('physical_candidate.glb',ROAD_COLORS),('structure_concept.glb',CONCEPT_COLORS)]:
        count=0
        for name,t in glb_triangles(bcd/f):
            need(name in colors,f'unexpected mesh material {name}');q=t[:,:,[0,2,1]].copy();q[:,:,1]*=-1;q[:,:,:2]+=o;group,color=colors[name];tiles.add(q,group,color);count+=len(q)
        meshcounts[f]=count
    need(meshcounts['physical_candidate.glb']==m['mesh']['triangles'],'road triangle count changed')
    # Green/water are source polygons clipped to review area; no inferred tree placement.
    tr=Transformer.from_crs(4326,32649,always_xy=True);w,s,e,n=m['bbox_wgs84'];boundary=Polygon([tr.transform(x,y) for x,y in [(w,s),(e,s),(e,n),(w,n)]]);bounds=boundary.bounds
    support=[*build.geometry,*roads.geometry,*deck.geometry,*sidewalk.geometry,*water.geometry,*med.geometry,*land.geometry]
    grid,raw,tf,terrain=grid_terrain(dsm,bounds,support,float(m['vertical_reference']['datum_dsm_m']))
    if r3:
        grid[:,:,2]=-.18;terrain.update(tiles.heightfield.report());terrain['mode']='R3_COMMON_SMOOTH_DSM_PROXY';terrain['proxy_min']=float(tiles.heightfield.z.min()-.18);terrain['proxy_max']=float(tiles.heightfield.z.max()-.18)
    tiles.add(grid_tris(grid),'terrain','#c9c5b8')
    if r2:
        # Sparse elevation grid: no opaque DSM plane covering the city.
        strips=[]
        for arr in (raw[::4,:,:],raw[:,::4,:].transpose(1,0,2)):
            for line in arr:
                for a,c in zip(line[:-1],line[1:]):
                    v=c[:2]-a[:2];n=np.array([-v[1],v[0]])/np.linalg.norm(v)*.12;d=np.array([*n,0]);strips.extend(([a+d,a-d,c+d],[a-d,c-d,c+d]))
        tiles.add(np.asarray(strips),'dsm','#477b85')
    else:tiles.add(grid_tris(raw),'dsm','#9caca0')
    def surface(g,group,color,z):
        for p in parts(sh.make_valid(g).intersection(boundary)):
            if p.area<.005:continue
            t=triangles(p);tiles.add(level(t,z),group,color)
    water_n=0;green_n=0
    for x in water.itertuples():surface(x.geometry,'water','#6f9eae',-.045);water_n+=1
    for x in land.itertuples():
        tag=json.loads(x.tags)
        if tag.get('landuse') in ('grass','meadow','forest','recreation_ground') or tag.get('leisure') in ('park','garden','pitch'):
            surface(x.geometry,'green','#98ab85' if tag.get('leisure')!='pitch' else '#7f9b76',-.035);green_n+=1
    for x in med.itertuples():surface(x.geometry,'medians','#a5ad87',-.02)
    if r2 and 'r2_pedestrian_frontage_candidates' in set(gp.list_layers(gpkg)['name']):
        for x in layer('r2_pedestrian_frontage_candidates').itertuples():surface(x.geometry,'frontage','#d2b68b',.018)
    for x in rail.itertuples():
        tag=json.loads(x.tags)
        try:gauge=float(tag.get('gauge','1000'))/1000
        except ValueError:gauge=1.
        if not .5<=gauge<=2:gauge=1.
        for line in ([x.geometry] if x.geometry.geom_type=='LineString' else list(x.geometry.geoms)):
            surface(line.buffer(1.5,cap_style='flat'),'rail','#a29d90',-.015)
            for side in [-1,1]:surface(line.offset_curve(side*gauge/2).buffer(.055,cap_style='flat'),'rail','#595857',.012)
    # Retain conflict surface overlay; do not subtract it from any source object.
    for x in conf.itertuples():surface(x.geometry,'conflict_overlay','#e05247',.06)
    tree_count=0;tree_status='NO_CACHED_PBF_SUPPLIED'
    if pbf and not r4:
        import osmium
        class Trees(osmium.SimpleHandler):
            def node(self,node):
                nonlocal tree_count
                if node.tags.get('natural')!='tree' or not node.location.valid():return
                x,y=tr.transform(node.location.lon,node.location.lat)
                if not boundary.covers(Point(x,y)):return
                # stylized crown at source node only; dimensions are estimates.
                g=Point(x,y).buffer(1.8,quad_segs=3);roof,wall=building_mesh(g,1.2,2.8);tiles.add(roof,'vegetation','#7d966e',(x,y));tiles.add(wall,'vegetation','#78916a',(x,y));tree_count+=1
        Trees().apply_file(str(pbf),locations=False);tree_status='OSM_MAPPED_NODE_LOCATIONS_ESTIMATED_CROWNS'
    urban_report={}
    if r4:
        rings=layer('reconstruction_unified_rings');gr=rings[rings.role=='GROUND'];ring=gr.geometry.iloc[0] if len(gr) else None
        urban_report=decorate(tiles,urban,build,list(source_roads.itertuples()),urban.ground,land,med,rail,water,boundary,bcd,o,pbf,ring)
        tree_count=urban_report['source_trees'];tree_status='R4_SCREENED_OSM_AND_RULE_PLACEMENT'
        urban_report.update(building_archetypes=dict(urban.types),roof_types=dict(urban.roofs),facade_count=urban.facades,facade_triangles=urban.details,heights='R3 occupancy envelope preserved; architecture procedural')
        write(out/'R4_LANDSCAPE_INVENTORY.json',dict(trees=urban.trees,street_furniture=urban.furniture))
    print('[F1] Export spatial mesh chunks',flush=True);rows=tiles.export();counts=collections.Counter();tri=collections.Counter()
    for x in rows:counts[x['layer']]+=1;tri[x['layer']]+=x['triangles']
    focus=m['structure']['focus_wgs84']
    # Street camera follows a real profile rather than an arbitrary landmark.
    pr=read(bcd/'continuous_upper_profiles.json')[0];node_rows=layer('grade_profile_nodes');by_node={str(x.node_id):x.geometry for x in node_rows.itertuples()};st=np.asarray(pr['station_m']);k=int(np.argmin(np.abs(st-75.)));k=min(k,len(st)-2);p1=by_node[str(pr['node_ids'][k])];p2=by_node[str(pr['node_ids'][k+1])];to_geo=Transformer.from_crs(32649,4326,always_xy=True);lon,lat=to_geo.transform(p1.x,p1.y);lon2,lat2=to_geo.transform(p2.x,p2.y);from pyproj import Geod
    heading=Geod(ellps='WGS84').inv(lon,lat,lon2,lat2)[0];street_camera=dict(position=[lon,lat,float(pr['z_rel_m'][k])+2.1+(float(tiles.heightfield([p1.x,p1.y]).item()) if r3 else 0.)],heading_deg=heading,source=pr['upper_road_id'])
    manifest=dict(schema_version=1,mode='R1_STATIC_REVIEW',bbox=m['bbox_wgs84'],focus=focus,street_camera=street_camera,origin_utm49n=o.tolist(),vertical_reference='LOCAL_MODEL_ZERO_MAPPED_TO_ELLIPSOID_ZERO_FOR_DISPLAY_ONLY',terrain=terrain,tiles=rows,counts=dict(counts),triangles=dict(tri),building_count=len(build),building_parts=nparts,building_height_sources=dict(nheight),building_layers=dict(nconf),footprint_area_m2=area,water_count=water_n,green_count=green_n,median_count=len(med),rail_count=len(rail),tree_count=tree_count,tree_status=tree_status,source_mesh_triangles=meshcounts,source_hashes={k:r['artifacts'][k]['sha256'] for k in ['physical_district.gpkg','physical_candidate.glb','structure_concept.glb','physical_scene_manifest.json','source_topology.json']},dsm_sha256=digest(dsm),pbf_sha256=digest(pbf) if pbf else None,inventory_sha256=digest(out/'building_inventory.json'),inherited_gates=r['gates'],source_attribution='OSM contributors (ODbL); Overture, Google Open Buildings, Microsoft building candidates (R0 provenance); Copernicus DSM; TEDI design reference; display archetypes not surveyed.',default_hidden=['dsm','conflict_overlay','concept_piers']+(['building_conflicts','frontage'] if r2 else []))
    if r2:manifest['revision']='R2';manifest['occupancy_summary']=read(bcd/'R2_ACCEPTANCE.json')['building_classes'];manifest['terrain']['dsm_display']='SPARSE_HEIGHT_GRID_NOT_OPAQUE_SURFACE';manifest['diagnostic_quantization_drops']=dict(tiles.quantization_drops);manifest['diagnostic_quantization_area_m2']=dict(tiles.quantization_area)
    if r2 and (bcd/'R2_RECONSTRUCTION_QA.json').exists():
        manifest['revision']='R2-Reconstruction'
        ring_rows=layer('reconstruction_unified_rings');ground_rings=ring_rows[ring_rows.role=='GROUND']
        if len(ground_rings):
            c=ground_rings.geometry.iloc[0].centroid;manifest['me_nhu_focus']=list(Transformer.from_crs(32649,4326,always_xy=True).transform(c.x,c.y))
    if r3:
        manifest['revision']='R3';manifest['default_hidden']=[k for k in manifest['default_hidden'] if k!='concept_piers'];manifest['r3_summary']=read(bcd/'R3_ACCEPTANCE.json');manifest['vertical_reference']='R3_COMMON_SMOOTH_RELATIVE_DSM_PROXY_NOT_SURVEYED';manifest['terrain']['dsm_display']='SPARSE_HEIGHT_GRID_NOT_OPAQUE_SURFACE'
        samples=read(bcd/'R3_CLEARANCE_SAMPLES.json');ground_samples=[x for x in samples if x['lower']==0 and x['clearance_m']>=4.]
        if ground_samples:
            center=np.array(m['structure']['center_metric']);q=min(ground_samples,key=lambda x:np.linalg.norm(np.array([x['x'],x['y']])-center));lon0,lat0=to_geo.transform(q['x'],q['y']);az=Geod(ellps='WGS84').inv(lon0,lat0,*focus)[0];manifest['under_camera']={'position':[lon0,lat0,float(tiles.heightfield([q['x'],q['y']]).item())+1.7],'heading_deg':az}
    if r4:
        # Select an under-bridge sample away from modeled structural supports.
        from .r4_urban import ObstacleIndex
        from .r3 import xy
        from .r2 import surface_slice
        blockers=ObstacleIndex([surface_slice(xy(t,o),0,2.5) for k,t in glb_triangles(bcd/'structure_concept.glb') if k in ('concept_tower','concept_piers')])
        safe=[q for q in ground_samples if blockers.distance(Point(q['x'],q['y']))>4.]
        if safe:
            q=min(safe,key=lambda x:np.linalg.norm(np.array([x['x'],x['y']])-np.array(m['structure']['center_metric'])));lon0,lat0=to_geo.transform(q['x'],q['y']);az=Geod(ellps='WGS84').inv(lon0,lat0,*focus)[0];manifest['under_camera']={'position':[lon0,lat0,float(tiles.heightfield([q['x'],q['y']]).item())+1.7],'heading_deg':az}
        manifest['revision']='R4';manifest['r4_summary']=read(bcd/'R4_ACCEPTANCE.json');manifest['urban_summary']=urban_report;manifest['default_hidden'].append('facades_conflict');manifest['detail_distance_m']=400;
        if ring is not None:
            center=ring.centroid;candidates=[]
            for row in source_roads.itertuples():
                if row.structure_role!='GROUND' or row.highway not in ('primary','secondary','tertiary','residential') or row.geometry.length<35:continue
                line=row.geometry;st=line.project(center);st=float(np.clip(st,10,line.length-10));p0=line.interpolate(st);p1=line.interpolate(st+5);d=p0.distance(center)
                if 45<d<140 and urban.ground.covers(p0) and urban.bt.query(p0.buffer(2),predicate='intersects').size==0:candidates.append((abs(d-85),p0,p1))
            if candidates:
                _,p0,p1=min(candidates,key=lambda x:x[0]);lon,lat=to_geo.transform(p0.x,p0.y);lon1,lat1=to_geo.transform(p1.x,p1.y);manifest['neighborhood_camera']={'position':[lon,lat,float(tiles.heightfield([p0.x,p0.y]).item())+2.0],'heading_deg':Geod(ellps='WGS84').inv(lon,lat,lon1,lat1)[0]}
        manifest['source_attribution']+='; procedural Vietnamese-style roofs, facades and landscape.'
        write(out/'R4_URBAN_ACCEPTANCE.json',urban_report)
    write(out/'manifest.json',manifest)
    report=dict(status='SCENE_COMPILED_BROWSER_REVIEW_REQUIRED',source_checksums='PASS',footprint_count_preserved=len(build),roof_area_preserved='PASS_PER_POLYGON',conflicts_preserved=len(conflicts),source_road_triangles_preserved=meshcounts['physical_candidate.glb'],tile_count=len(rows),triangles=sum(tri.values()),terrain=terrain,estimated_heights=nheight['ARCHETYPE_AREA_ESTIMATE'],measured_height_candidates=nheight['SOURCE_HEIGHT'],tree_status=tree_status,inherited_unresolved=r['gates'],runtime='NOT_RUN',seconds=round(time.monotonic()-t0,2))
    write(out/'R1_EF_COMPILER_ACCEPTANCE.json',report);print(json.dumps(report,ensure_ascii=False),flush=True);return manifest

def main():
    p=argparse.ArgumentParser();p.add_argument('--bcd',type=Path,required=True);p.add_argument('--dsm',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--pbf',type=Path);a=p.parse_args();compile_scene(a.bcd,a.dsm,a.out,a.pbf)
if __name__=='__main__':main()
