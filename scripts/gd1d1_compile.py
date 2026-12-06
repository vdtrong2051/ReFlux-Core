"""D1 GIS compiler, run only in the separate GIS tool environment.
OSM WGS84 -> exact R2 projected coordinates. No changes to SUMO/Observer.
Outputs bounded, independently streamed, vertex-coloured binary visual tiles.
"""
import argparse, collections, gzip, hashlib, json, math, os, re, struct, time, urllib.request, zlib
from pathlib import Path
import xml.etree.ElementTree as ET
import numpy as np
import shapely as sh
from shapely.geometry import Point, LineString, Polygon, box
from shapely.ops import polygonize, unary_union
from shapely.strtree import STRtree
from pyproj import CRS, Transformer

MAPS={'m01':'dn-urban-arterial','m02':'dn-hoaxuan-construction','m03':'dn-hanriver-event','m04':'dn-tuyloan-incident'}
TILE=512; OVERVIEW=2048; PAD=80; SCHEMA=1
COL={'land':(.61,.65,.49),'field':(.67,.71,.47),'park':(.46,.60,.36),'water':(.20,.48,.63),'road':(.42,.45,.48),'sidewalk':(.74,.72,.67),'mark':(.96,.95,.86),'yellow':(.95,.75,.27),'roof':(.69,.42,.33),'wall':(.83,.79,.70),'tree':(.32,.51,.25),'bridge':(.50,.52,.54)}

def req(x,msg):
    if not x:raise ValueError(msg)
def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(2**20),b''):h.update(b)
    return h.hexdigest()
def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def write(p,x):Path(p).write_text(json.dumps(x,ensure_ascii=False,separators=(',',':'),allow_nan=False),encoding='utf-8')
def bbox_of(folder):return tuple(map(float,ET.parse(folder/'network.net.xml').getroot().find('location').get('origBoundary').split(',')))
def inside(b,p):return b[0]<=p[0]<=b[2] and b[1]<=p[1]<=b[3]
def kind(tags):
    if tags.get('building') not in (None,'no'):return 'building'
    if tags.get('natural') in ('water','bay') or tags.get('waterway')=='riverbank' or tags.get('landuse') in ('reservoir','basin'):return 'water'
    if tags.get('leisure') in ('park','garden','nature_reserve','pitch') or tags.get('landuse') in ('grass','forest','meadow','farmland','orchard','recreation_ground') or tags.get('natural') in ('wood','grassland','scrub'):return 'green'
    return None

def extract(pbf,boxes,cache):
    """Single sequential PBF pass, storing only nodes in padded union. No global location index.
    Missing ring members are reported, never closed by inventing a segment.
    """
    import osmium
    b=(min(x[0] for x in boxes)-.025,min(x[1] for x in boxes)-.025,max(x[2] for x in boxes)+.025,max(x[3] for x in boxes)+.025)
    identity={'schema':SCHEMA,'pbf_sha256':sha(pbf),'bounds':list(b)}
    if cache.exists():
        with gzip.open(cache,'rt',encoding='utf-8') as f:row=json.load(f)
        req(row['identity']==identity,'GIS cache provenance differs; use a new cache directory');print('[D1 GIS] reuse verified source cache',flush=True);return row
    class Handler(osmium.SimpleHandler):
        def __init__(self):super().__init__();self.nodes={};self.ways={};self.areas=[];self.trees=[];self.labels=[];self.relations=[];self.partial_water=[];self.pending_water_rel=[];self.touched=set();self.count=collections.Counter();self.t=time.monotonic()
        def node(self,n):
            self.count['nodes_scanned']+=1
            if self.count['nodes_scanned']%5000000==0:print('[D1 GIS] nodes',self.count['nodes_scanned'],'local',len(self.nodes),flush=True)
            if not n.location.valid():return
            p=(n.location.lon,n.location.lat)
            if not inside(b,p):return
            self.nodes[n.id]=p
            if n.tags.get('natural')=='tree':self.trees.append([str(n.id),p,n.tags.get('height','')])
            if n.tags.get('name') and (n.tags.get('place') or n.tags.get('tourism') or n.tags.get('amenity')):self.labels.append([n.tags.get('name'),p,'place'])
        def way(self,w):
            self.count['ways_scanned']+=1
            if self.count['ways_scanned']%1000000==0:print('[D1 GIS] ways',self.count['ways_scanned'],'local',len(self.ways),flush=True)
            refs=[n.ref for n in w.nodes]
            if not refs or not any(x in self.nodes for x in refs):return
            tags={t.k:t.v for t in w.tags};k=kind(tags);self.touched.add(str(w.id))
            if not all(x in self.nodes for x in refs):
                if k=='water' and refs[0]==refs[-1]:self.partial_water.append((str(w.id),refs,{x:tags[x] for x in ('name','natural','waterway','landuse') if x in tags}))
                if k:self.count['incomplete_'+k]+=1
                return
            coords=[self.nodes[x] for x in refs];wid=str(w.id)
            if len(coords)>=2:self.ways[wid]=coords
            if k and len(coords)>=4 and refs[0]==refs[-1]:self.areas.append({'id':'w'+wid,'kind':k,'rings':[coords],'tags':{x:tags[x] for x in ('height','building:levels','building','name','roof:colour','building:colour','natural','landuse','leisure') if x in tags}})
        def relation(self,r):
            self.count['relations_scanned']+=1
            if r.tags.get('type')!='multipolygon':return
            k=kind(r.tags)
            if not k:return
            members=[(str(m.ref),m.role or 'outer') for m in r.members if m.type=='w']
            if not members or not any(i in self.touched for i,_ in members):return
            if len(members)!=len(r.members):self.count['unsupported_relation_'+k]+=1;return
            if not all(i in self.ways for i,_ in members):
                if k=='water':self.pending_water_rel.append((str(r.id),members,{x:r.tags[x] for x in ('name','natural','waterway','landuse') if x in r.tags}))
                else:self.count['incomplete_relation_'+k]+=1
                return
            outer=list(polygonize([LineString(self.ways[i]) for i,role in members if role=='outer']))
            inner=list(polygonize([LineString(self.ways[i]) for i,role in members if role=='inner']))
            if not outer:self.count['unassembled_relation_'+k]+=1;return
            geom=unary_union(outer).difference(unary_union(inner)) if inner else unary_union(outer)
            polys=list(polygons(geom))
            if not polys:self.count['unassembled_relation_'+k]+=1;return
            used={i for i,_ in members};self.relations.append((used,k))
            for j,p in enumerate(polys):self.areas.append({'id':f'r{r.id}_{j}','kind':k,'rings':[list(p.exterior.coords)]+[list(x.coords) for x in p.interiors],'tags':{x:r.tags[x] for x in ('height','building:levels','building','name','natural','landuse','leisure') if x in r.tags}})
    h=Handler();print('[D1 GIS] scan source PBF once (nodes / ways / multipolygons)',flush=True);h.apply_file(str(pbf),locations=False)
    # Rare large river multipolygons can extend outside the padded node cache.
    # Recover full source rings rather than drawing guessed boundary closures.
    if h.partial_water or h.pending_water_rel:
        wanted={int(i) for i,_,_ in h.partial_water}|{int(i) for _,members,_ in h.pending_water_rel for i,_ in members if i not in h.ways}
        recovered={int(i):refs for i,refs,_ in h.partial_water};missing=wanted-set(recovered)
        if missing:
            class Ways(osmium.SimpleHandler):
                def way(self,w):
                    if w.id in missing:recovered[w.id]=[n.ref for n in w.nodes]
            print('[D1 GIS] targeted water way recovery',len(missing),flush=True);Ways().apply_file(str(pbf),locations=False)
        wanted_nodes={n for refs in recovered.values() for n in refs if n not in h.nodes};found={}
        if wanted_nodes:
            class Nodes(osmium.SimpleHandler):
                def node(self,n):
                    if n.id in wanted_nodes and n.location.valid():found[n.id]=(n.location.lon,n.location.lat)
            print('[D1 GIS] targeted water node recovery',len(wanted_nodes),flush=True);Nodes().apply_file(str(pbf),locations=False)
        for wid,refs in recovered.items():
            if all(n in h.nodes or n in found for n in refs):h.ways[str(wid)]=[h.nodes[n] if n in h.nodes else found[n] for n in refs]
        for wid,refs,tags in h.partial_water:
            if wid in h.ways:h.areas.append({'id':'w'+wid,'kind':'water','rings':[h.ways[wid]],'tags':tags});h.count['recovered_water_ways']+=1
        for rid,members,tags in h.pending_water_rel:
            if not all(i in h.ways for i,_ in members):h.count['unresolved_water_relations']+=1;continue
            outer=list(polygonize([LineString(h.ways[i]) for i,role in members if role=='outer']));inner=list(polygonize([LineString(h.ways[i]) for i,role in members if role=='inner']))
            if not outer:h.count['unresolved_water_relations']+=1;continue
            geom=unary_union(outer).difference(unary_union(inner)) if inner else unary_union(outer);h.relations.append(({i for i,_ in members},'water'))
            for j,p in enumerate(polygons(geom)):h.areas.append({'id':f'r{rid}_{j}','kind':'water','rings':[list(p.exterior.coords)]+[list(x.coords) for x in p.interiors],'tags':tags})
            h.count['recovered_water_relations']+=1
    dup={(i,k) for ids,k in h.relations for i in ids};areas=[a for a in h.areas if not(a['id'].startswith('w') and (a['id'][1:],a['kind']) in dup)]
    row={'identity':identity,'areas':areas,'trees':h.trees,'labels':h.labels,'counts':dict(h.count),'source':'Geofabrik Vietnam PBF, ODbL 1.0'}
    cache.parent.mkdir(parents=True,exist_ok=True);tmp=cache.with_suffix('.tmp')
    with gzip.open(tmp,'wt',encoding='utf-8',compresslevel=5) as f:json.dump(row,f,ensure_ascii=False,separators=(',',':'))
    tmp.replace(cache);print('[D1 GIS] areas',len(areas),'trees',len(h.trees),flush=True);return row

def polygons(g):
    if g.is_empty:return
    if g.geom_type=='Polygon':yield g
    elif hasattr(g,'geoms'):
        for p in g.geoms:yield from polygons(p)

def tris(g):
    """Constrained triangulation preserves holes. Reject invalid or tiny polygons."""
    for p in polygons(g):
        if p.area<.05:continue
        for t in sh.constrained_delaunay_triangles(p).geoms:
            c=list(t.exterior.coords)[:3]
            if len(c)==3 and t.area>1e-7:yield c

def height(tags):
    for k,scale in [('height',1),('building:levels',3.2)]:
        s=str(tags.get(k,'')).strip();m=re.fullmatch(r'(\d+(?:\.\d+)?)\s*(?:m)?',s)
        if m and 1.8<=float(m[1])*scale<=250:return float(m[1])*scale,k
    return {'garage':3.,'shed':3.,'industrial':7.,'warehouse':7.,'apartments':15.,'commercial':9.,'house':6.4}.get(tags.get('building'),7.5),'estimated'

def tilekey(x,y,step=TILE):return (math.floor(x/step),math.floor(y/step))
def tilebox(k,step=TILE):return box(k[0]*step,k[1]*step,(k[0]+1)*step,(k[1]+1)*step)
class Meshes:
    def __init__(self):self.bins=collections.defaultdict(list);self.triangles=collections.Counter()
    def tri(self,k,layer,points,col,level='detail'):
        a,b,c=points;ux,uy,uz=(b[i]-a[i] for i in range(3));vx,vy,vz=(c[i]-a[i] for i in range(3))
        if (uy*vz-uz*vy)**2+(uz*vx-ux*vz)**2+(ux*vy-uy*vx)**2<1e-12:return
        step=TILE if level=='detail' else OVERVIEW;ox,oy=k[0]*step,k[1]*step
        # local Godot coords x,elevation,-north; source triangles always finite.
        a=self.bins[level,k,layer];a.extend(v for x,y,z in points for v in (x-ox,z,-(y-oy),*col));self.triangles[level,layer]+=1
    def flat(self,k,layer,g,z,col,level='detail'):
        for p in tris(g):self.tri(k,layer,[(x,y,z(x,y) if callable(z) else z) for x,y in p],col,level)
    def wall(self,k,p,z,h,col):
        for ring in [p.exterior,*p.interiors]:
            for a,b in zip(ring.coords,list(ring.coords)[1:]):
                x,y=a;X,Y=b
                if math.hypot(X-x,Y-y)<.01:continue
                self.tri(k,'buildings',[(x,y,z),(X,Y,z),(X,Y,z+h)],col);self.tri(k,'buildings',[(x,y,z),(X,Y,z+h),(x,y,z+h)],col)
    def save(self,out,trees,labels):
        tiles={};p=out/'tiles.d1pack'
        with p.open('wb') as f:
            for (level,k,layer),v in sorted(self.bins.items()):
                step=TILE if level=='detail' else OVERVIEW;a=np.asarray(v,dtype='<f4');req(a.size%18==0 and np.isfinite(a).all(),'invalid mesh');req(a.size<=18*400000,'tile exceeds bound')
                raw=b'D1Z1'+struct.pack('<I',a.size//6)+zlib.compress(a.tobytes(),level=4);offset=f.tell();f.write(raw);key=f'{level}_{k[0]}_{k[1]}';t=tiles.setdefault(key,dict(id=key,level=level,origin=[k[0]*step,0,-k[1]*step],centre=[(k[0]+.5)*step,0,-(k[1]+.5)*step],size=step,meshes=[],trees=[]));t['meshes'].append({'layer':layer,'file':'tiles.d1pack','offset':offset,'size':len(raw),'vertices':int(a.size//6),'sha256':hashlib.sha256(raw).hexdigest()})
        for k,rows in trees.items():
            key=f'detail_{k[0]}_{k[1]}'
            if key in tiles:tiles[key]['trees']=rows
        return list(tiles.values())

class Terrain:
    """DSM-derived, road-relative visual ground; never writes road elevation.
    Grid corner caps cover every road-buffer-intersecting cell, guaranteeing
    the visual ground remains below each R2 lane in that cell.
    """
    def __init__(self,bounds,roads,waters,dem,inv,step,cuts=()):
        self.step=step;self.x0=math.floor(bounds[0]/step)*step;self.y0=math.floor(bounds[1]/step)*step
        self.nx=math.ceil((bounds[2]-self.x0)/step)+1;self.ny=math.ceil((bounds[3]-self.y0)/step)+1
        req(self.nx*self.ny<800000,'terrain grid too large')
        xx,yy=np.meshgrid(self.x0+np.arange(self.nx)*step,self.y0+np.arange(self.ny)*step);self.values=np.full(xx.shape,-.45,dtype=float);self.dem_status='ROAD_RELATIVE_FLAT_FALLBACK';self.offset=None
        if dem is not None:
            lon,lat=inv(xx.ravel(),yy.ravel());vals=dem.sample(lon,lat).reshape(xx.shape);ok=np.isfinite(vals);coverage=float(ok.mean())
            if coverage>.97:
                sample=[]
                for line,z in roads:
                    if z<1.0:
                        p=line.representative_point();i=round((p.x-self.x0)/step);j=round((p.y-self.y0)/step)
                        if 0<=i<self.nx and 0<=j<self.ny and ok[j,i]:sample.append(float(vals[j,i])-z)
                if sample:
                    self.offset=float(np.median(sample));self.values=np.where(ok,np.clip(vals-self.offset,-3,1200),-.45);self.dem_status='COPERNICUS_DSM_RELATIVE_ROAD_CONSTRAINED'
            self.dem_coverage=coverage
        else:self.dem_coverage=0.
        self.caps=np.full(xx.shape,np.inf);self.water_cells=0
        for line,z in roads:self.cap(line.bounds,z-.30)
        self.water_level=min(-.55,min((z for _,z in roads),default=0)-.20)
        for g in waters:
            # Water cells are identified by intersections, not full bounding box.
            for i,j in self.cells(g.bounds):
                if g.intersects(box(self.x0+i*step,self.y0+j*step,self.x0+(i+1)*step,self.y0+(j+1)*step)):
                    self.caps[j:j+2,i:i+2]=np.minimum(self.caps[j:j+2,i:i+2],self.water_level-.7);self.water_cells+=1
        self.values=np.minimum(self.values,self.caps)
        self.cuts=list(cuts);self.cut_index=STRtree(self.cuts) if self.cuts else None
        req(np.isfinite(self.values).all(),'terrain finite')
    def cells(self,b):
        s=self.step
        for j in range(max(0,math.floor((b[1]-self.y0)/s)),min(self.ny-1,math.floor((b[3]-self.y0)/s)+1)):
            for i in range(max(0,math.floor((b[0]-self.x0)/s)),min(self.nx-1,math.floor((b[2]-self.x0)/s)+1)):yield i,j
    def cap(self,b,z):
        for i,j in self.cells(b):self.caps[j:j+2,i:i+2]=np.minimum(self.caps[j:j+2,i:i+2],z)
    def at(self,x,y):
        a=max(0,min(self.nx-1.000001,(x-self.x0)/self.step));b=max(0,min(self.ny-1.000001,(y-self.y0)/self.step));i=int(a);j=int(b);u=a-i;v=b-j;q=self.values
        # same diagonal interpolation as mesh below, not bilinear.
        return float(q[j,i]+u*(q[j,i+1]-q[j,i])+v*(q[j+1,i]-q[j,i])) if u+v<=1 else float(q[j+1,i+1]+(1-u)*(q[j+1,i]-q[j+1,i+1])+(1-v)*(q[j,i+1]-q[j+1,i+1]))
    def emit(self,m,greens):
        index=STRtree(greens) if greens else None
        for j in range(self.ny-1):
            for i in range(self.nx-1):
                x=self.x0+i*self.step;y=self.y0+j*self.step;s=self.step;v=self.values
                a=(x,y,float(v[j,i]));b=(x+s,y,float(v[j,i+1]));c=(x,y+s,float(v[j+1,i]));d=(x+s,y+s,float(v[j+1,i+1]));k=tilekey(x+s/2,y+s/2);o=tilekey(x+s/2,y+s/2,OVERVIEW)
                if self.cut_index is not None:
                    cell=box(x,y,x+s,y+s);ids=self.cut_index.query(cell,predicate='intersects')
                    if len(ids):
                        # Exact XY cutaway, rather than a coarse lowered terrain
                        # cell concealing the underground native road surface.
                        part=cell.difference(unary_union([self.cuts[i] for i in ids]))
                        col=COL['park'] if index is not None and len(index.query(Point(x+s/2,y+s/2),predicate='within')) else COL['land']
                        m.flat(k,'ground',part,self.at,col);m.flat(o,'ground',part,self.at,col,'overview')
                        continue
                col=COL['park'] if index is not None and len(index.query(Point(x+s/2,y+s/2),predicate='within')) else COL['land'];m.tri(k,'ground',[a,b,c],col);m.tri(k,'ground',[b,d,c],col);m.tri(o,'ground',[a,b,c],col,'overview');m.tri(o,'ground',[b,d,c],col,'overview')

class Dem:
    def __init__(self,paths):
        import rasterio
        self.ds=[rasterio.open(p) for p in paths];req(all(d.crs is not None and d.crs.to_epsg()==4326 for d in self.ds),'DEM must be WGS84 geographic');self.arr=[d.read(1) for d in self.ds];self.paths=paths
    def sample(self,lon,lat):
        a=np.full(len(lon),np.nan)
        for d,v in zip(self.ds,self.arr):
            inv=~d.transform;cols=inv.a*lon+inv.b*lat+inv.c;rows=inv.d*lon+inv.e*lat+inv.f
            c=cols.astype(int);r=rows.astype(int);ok=(rows>=0)&(cols>=0)&(r<d.height)&(c<d.width);idx=np.where(ok)[0];values=v[r[idx],c[idx]].astype(float);good=np.isfinite(values)&(values>-500)&(values<9000);a[idx[good]]=values[good]
        return a
    def close(self):
        for d in self.ds:d.close()

def dem_files(cache,allow_download):
    cache.mkdir(parents=True,exist_ok=True);paths=[];errors=[]
    for n in (15,16):
        name=f'Copernicus_DSM_COG_10_N{n}_00_E108_00_DEM';p=cache/(name+'.tif');url=f'https://copernicus-dem-30m.s3.amazonaws.com/{name}/{name}.tif'
        if not p.exists() and allow_download:
            print('[D1 DEM]',name,flush=True)
            try:
                temp=p.with_suffix('.part');start=time.monotonic()
                with urllib.request.urlopen(url,timeout=15) as r,temp.open('wb') as f:
                    size=0
                    while True:
                        b=r.read(2**20)
                        if not b:break
                        size+=len(b);req(size<150*2**20 and time.monotonic()-start<90,'DEM download budget');f.write(b)
                temp.replace(p)
            except Exception as exc:errors.append({'url':url,'error':str(exc)});p.with_suffix('.part').unlink(missing_ok=True)
        if p.is_file():paths.append(p)
    return paths,errors

def parse_network(pkg,cutaway_edges=()):
    net=ET.parse(pkg/'network.net.xml').getroot();loc=net.find('location');proj=Transformer.from_crs('EPSG:4326',CRS.from_proj4(loc.get('projParameter')),always_xy=True);inv0=Transformer.from_crs(CRS.from_proj4(loc.get('projParameter')),'EPSG:4326',always_xy=True);ox,oy=map(float,loc.get('netOffset').split(','))
    def forward(x,y):a,b=proj.transform(x,y);return np.asarray(a)+ox,np.asarray(b)+oy
    def inverse(x,y):return inv0.transform(np.asarray(x)-ox,np.asarray(y)-oy)
    lanes=[];roadbuf=[];caps=[];edges={};stops=set((c.get('from'),c.get('fromLane')) for c in net.findall('connection') if c.get('tl'));cutaway_edges=set(cutaway_edges)
    cutaway_junctions={e.get(k) for e in net.findall('edge') if e.get('id') in cutaway_edges for k in ('from','to')}
    for e in net.findall('edge'):
        if e.get('id').startswith(':') or e.get('function','normal')!='normal':continue
        es=[]
        for l in e.findall('lane'):
            pts=[tuple(map(float,p.split(','))) for p in l.get('shape').split()];pts=[(*p,0.) if len(p)==2 else p for p in pts];line=LineString([(p[0],p[1]) for p in pts]);w=float(l.get('width',3.2));
            if line.length<.02:continue
            # Buffer exact lane width + tiny clearance. Junction polygons included below.
            b=line.buffer(w/2+.25,cap_style=2,join_style=2,mitre_limit=2);roadbuf.append(b)
            for a,c in zip(pts,pts[1:]):
                if a[:2]!=c[:2] and e.get('id') not in cutaway_edges:caps.append((LineString([a[:2],c[:2]]).buffer(w/2+.35,cap_style=3),min(a[2],c[2])))
            row=(e.get('id'),l.get('id'),int(l.get('index')),w,pts,line,(e.get('id'),l.get('index')) in stops);es.append(row);lanes.append(row)
        edges[e.get('id')]=es
    for j in net.findall('junction'):
        if j.get('type')=='internal' or not j.get('shape'):continue
        pts=[tuple(map(float,p.split(','))) for p in j.get('shape').split()];p=sh.make_valid(Polygon([p[:2] for p in pts])) if len(pts)>=3 else None
        if p is not None and not p.is_empty:
            roadbuf.append(p.buffer(.15))
            if j.get('id') not in cutaway_junctions:caps.append((p.buffer(.2),min([x[2] if len(x)>2 else float(j.get('z',0)) for x in pts])))
    return forward,inverse,lanes,edges,roadbuf,caps,tuple(map(float,loc.get('convBoundary').split(',')))

def emit_tunnel_cutaway(mesh,lanes,terrain,edge_id,structure_id):
    """Explicitly modeled open-cutaway walls and portal frames, never a survey.

    Floor and plan alignment follow authoritative native lane XYZ. Clearance,
    wall thickness and frame depth are disclosed visual assumptions only; they
    are not written back into SUMO, a design standard, or physical acceptance.
    """
    clearance=5.;thickness=.35;depth=.60;wall_segments=0
    def quad(a,b,c,d):
        k=tilekey((a[0]+b[0])/2,(a[1]+b[1])/2)
        mesh.tri(k,'infrastructure',[a,b,c],COL['bridge']);mesh.tri(k,'infrastructure',[b,d,c],COL['bridge'])
    def prism(cx,cy,z0,z1,dx,dy,halfwidth,halfdepth):
        # Cross section width is perpendicular to the native travel tangent.
        ring=[(cx-dy*w+dx*d,cy+dx*w+dy*d) for w,d in [(-halfwidth,-halfdepth),(halfwidth,-halfdepth),(halfwidth,halfdepth),(-halfwidth,halfdepth)]]
        lo=[(x,y,z0) for x,y in ring];hi=[(x,y,z1) for x,y in ring]
        quad(lo[0],lo[1],lo[3],lo[2]);quad(hi[0],hi[1],hi[3],hi[2])
        for i in range(4):j=(i+1)%4;quad(lo[i],lo[j],hi[i],hi[j])
    for lane,sign in ((lanes[0],-1),(lanes[-1],1)):
        width,points=lane[3],lane[4]
        for a,b in zip(points,points[1:]):
            dx,dy=b[0]-a[0],b[1]-a[1];length=math.hypot(dx,dy)
            if length<.03:continue
            off=sign*(width/2+1.);aa=(a[0]-dy/length*off,a[1]+dx/length*off,a[2]-.15);bb=(b[0]-dy/length*off,b[1]+dx/length*off,b[2]-.15)
            cc=(aa[0],aa[1],max(aa[2]+.2,terrain.at(*aa[:2])));dd=(bb[0],bb[1],max(bb[2]+.2,terrain.at(*bb[:2])))
            quad(aa,bb,cc,dd);wall_segments+=1
    portals=[]
    for endpoint in (0,-1):
        sides=[];tangents=[]
        for lane,sign in ((lanes[0],-1),(lanes[-1],1)):
            width,points=lane[3],lane[4];p=points[endpoint];a,b=points[:2] if endpoint==0 else points[-2:]
            dx,dy=b[0]-a[0],b[1]-a[1];length=math.hypot(dx,dy)
            if length<1e-8:continue
            dx/=length;dy/=length;off=sign*(width/2+1.)
            sides.append((p[0]-dy*off,p[1]+dx*off,p[2]));tangents.append((dx,dy))
        if len(sides)!=2:continue
        left,right=sides;dx,dy=tangents[0];beam_z=max(p[2] for p in sides)+clearance
        for p in sides:prism(p[0],p[1],p[2]-.15,beam_z+thickness,dx,dy,thickness/2,depth/2)
        prism((left[0]+right[0])/2,(left[1]+right[1])/2,beam_z,beam_z+thickness,dx,dy,math.dist(left[:2],right[:2])/2+thickness/2,depth/2)
        portals.append({'endpoint':'start' if endpoint==0 else 'end','outer_sides_xyz_m':sides,'modeled_soffit_z_m':beam_z})
    return {'edge_id':edge_id,'structure_id':structure_id,'source':'SOURCE_GRAPH_IS_TUNNEL_AND_NATIVE_LANE_XYZ','confidence':'INFERRED_RELATIVE_VISUAL_MODEL','physical_status':'NOT_MEASURABLE','clearance_assumption_m':clearance,'frame_thickness_assumption_m':thickness,'portal_depth_assumption_m':depth,'cut_margin_assumption_m':1.,'portals':len(portals),'portal_geometry':portals,'retaining_wall_segments':wall_segments,'native_geometry_changed':False}

def compile_map(pkg,identity,source,dem,out):
    out.mkdir(parents=True,exist_ok=False);m=Meshes();source_graph=read(pkg/'source_graph.json')['edges'] if (pkg/'source_graph.json').is_file() else {};tunnel_ids={k for k,e in source_graph.items() if 'is_tunnel' in e.get('flags',[])} if identity.get('revision')=='r4' else set();fwd,inv,lanes,edges,roadbuf,caps,b=parse_network(pkg,tunnel_ids);bounds=(b[0]-PAD,b[1]-PAD,b[2]+PAD,b[3]+PAD);extent=box(*bounds);geo=bbox_of(pkg);geo=(geo[0]-.002,geo[1]-.002,geo[2]+.002,geo[3]+.002);counts=collections.Counter();labels=[];trees=collections.defaultdict(list);water=[];greens=[];buildings=[];visuals=[]
    def project_ring(r):x,y=fwd(*zip(*r));return list(zip(x,y))
    for a in source['areas']:
        rings=a['rings'];xs,ys=zip(*rings[0]);bb=(min(xs),min(ys),max(xs),max(ys))
        if bb[2]<geo[0] or bb[0]>geo[2] or bb[3]<geo[1] or bb[1]>geo[3]:continue
        p=sh.make_valid(Polygon(project_ring(rings[0]),[project_ring(r) for r in rings[1:]]));p=p.intersection(extent)
        for poly in polygons(p):
            if poly.area<2:continue
            if a['kind']=='building':buildings.append((a,poly))
            elif a['kind']=='water':water.append(poly)
            else:greens.append(poly)
    # Mask buildings/trees against real lanes and all visual roads.
    visual_file=pkg/'visual_roads.json'
    for r in read(visual_file)['roads'] if visual_file.is_file() else []:
        pts=project_ring(r['lonlat']);line=LineString(pts)
        if line.length<1 or not line.intersects(extent):continue
        width={'motorway':8,'trunk':7,'primary':6,'secondary':5.5,'tertiary':5,'residential':3.5,'unclassified':3.5,'service':2.3,'living_street':2.5}.get(r['highway'],1.5)
        p=line.buffer(width/2,cap_style=2,join_style=2,mitre_limit=2).intersection(extent);visuals.append((r,line,p));roadbuf.append(p.buffer(.25))
        if r.get('name'):q=line.interpolate(.5,normalized=True);labels.append([r['name'],q.x,q.y,'road'])
    index=STRtree(roadbuf);windex=STRtree(water) if water else None
    # Terrain caps use small actual segments, not the entire long edge bounding box.
    tunnel_cuts=[row[5].buffer(row[3]/2+1.,cap_style=2,join_style=2,mitre_limit=2) for eid in sorted(tunnel_ids) for row in edges.get(eid,[])]
    terrain=Terrain(bounds,caps,water,dem,inv,32 if identity['map_id']!=MAPS['m04'] else 64,tunnel_cuts);terrain.emit(m,greens)
    def visible_polys(g,step=TILE):
        b=g.bounds
        for x in range(math.floor(b[0]/step),math.floor(b[2]/step)+1):
            for y in range(math.floor(b[1]/step),math.floor(b[3]/step)+1):
                k=(x,y);p=g.intersection(tilebox(k,step))
                if not p.is_empty:yield k,p
    counts['green_polygons']=len(greens)
    for layer,geoms,col,z in [('water',water,COL['water'],terrain.water_level)]:
        for g in geoms:
            for k,p in visible_polys(g):m.flat(k,layer,p,z,col)
            for k,p in visible_polys(g,OVERVIEW):m.flat(k,layer,p,z,col,'overview')
            counts[layer+'_polygons']+=1
    for r,line,p in visuals:
        # Subtract active road polygons (only nearby); avoid z-fighting or fake driveable lanes.
        idx=index.query(p,predicate='intersects');near=[roadbuf[i] for i in idx if i<len(roadbuf)-len(visuals)]
        if near:p=p.difference(unary_union(near))
        if windex is not None:
            ids=windex.query(p,predicate='intersects')
            if len(ids):p=p.difference(unary_union([water[i] for i in ids]))
        for k,part in visible_polys(p) if not p.is_empty else []:m.flat(k,'infrastructure',part,lambda x,y:terrain.at(x,y)+.055,COL['road'])
        if r['highway'] in ('primary','secondary','tertiary','trunk','motorway','residential') and not p.is_empty:
            for k,part in visible_polys(p,OVERVIEW):m.flat(k,'infrastructure',part,lambda x,y:terrain.at(x,y)+.065,COL['road'],'overview')
        counts['visual_roads']+=1
    building_polys=[];per_tile=collections.Counter();height_sources=collections.Counter();building_conflicts=[]
    for a,p in sorted(buildings,key=lambda q:(-q[1].area,q[0]['id'])):
        if p.area<6:counts['building_small_skipped']+=1;continue
        q=p.representative_point();k=tilekey(q.x,q.y);o=tilekey(q.x,q.y,OVERVIEW)
        if identity.get('revision')!='r4' and per_tile[k]>=350:counts['building_budget_skipped']+=1;continue
        ids=index.query(p,predicate='intersects')
        overlaps=[p.intersection(roadbuf[i]).area for i in ids]
        if overlaps and max(overlaps)>max(.1,p.area*.025):
            counts['building_road_conflict_skipped']+=1
            building_conflicts.append({'source_id':a['id'],'footprint_area_m2':p.area,'maximum_road_overlap_m2':max(overlaps),'classification':'FOOTPRINT_INTERSECTS_NATIVE_ROAD_BUFFER','status':'UNRESOLVED_SOURCE_CONFLICT','render_action':'EXCLUDED_FROM_RENDER_ONLY','source_geometry_deleted':False})
            continue
        if windex is not None and len(windex.query(p,predicate='intersects')):
            counts['building_water_conflict_skipped']+=1
            building_conflicts.append({'source_id':a['id'],'footprint_area_m2':p.area,'classification':'FOOTPRINT_INTERSECTS_SOURCED_WATER','status':'UNRESOLVED_SOURCE_CONFLICT','render_action':'EXCLUDED_FROM_RENDER_ONLY','source_geometry_deleted':False})
            continue
        h,src=height(a['tags']);z=min(terrain.at(x,y) for x,y in p.exterior.coords);height_sources[src]+=1;per_tile[k]+=1;building_polys.append(p);counts['buildings']+=1
        # vary colours deterministically using OSM identity (not random spatial geometry)
        variant=(int(hashlib.sha256(a['id'].encode()).hexdigest()[:4],16)%7-3)*.025;wall=tuple(max(.2,min(.95,c+variant)) for c in COL['wall']);roof=tuple(max(.15,min(.95,c+variant)) for c in COL['roof'])
        m.flat(k,'buildings',p,z+h,roof);m.wall(k,p,z,h,wall)
        # Far LOD: roof only, in actual footprint, same roof height.
        m.flat(o,'buildings',p,z+h,roof,'overview')
        if a['tags'].get('name'):labels.append([a['tags']['name'],q.x,q.y,'building'])
    bi=STRtree(building_polys) if building_polys else None
    def add_tree(id,x,y,h,src):
        p=Point(x,y);k=tilekey(x,y)
        if not extent.contains(p) or len(trees[k])>=90:return False
        if len(index.query(p.buffer(1.8),predicate='intersects')) or (bi is not None and len(bi.query(p.buffer(1.8),predicate='intersects'))) or (windex is not None and len(windex.query(p.buffer(1.8),predicate='intersects'))):return False
        trees[k].append([round(x-k[0]*TILE,2),round(terrain.at(x,y),2),round(-(y-k[1]*TILE),2),round(h,2)]);counts['trees_'+src]+=1;return True
    for id,p,h in source['trees']:
        if inside(geo,p):x,y=fwd(*p);hh,_=height({'height':h,'building':'shed'});add_tree(id,float(x),float(y),max(3,min(12,hh)),'osm')
    # Sparse deterministic contextual trees adjacent to sourced green polygons only.
    for i,g in enumerate(greens):
        b=g.bounds
        for x in range(math.ceil(b[0]/24)*24,math.ceil(b[2]/24)*24,24):
            for y in range(math.ceil(b[1]/24)*24,math.ceil(b[3]/24)*24,24):
                if g.contains(Point(x,y)):add_tree(str(i),x,y,5.5+((x+y)%5)*.2,'procedural')
    for name,p,k in source['labels']:
        if inside(geo,p):x,y=fwd(*p);labels.append([name,float(x),float(y),k])
    # Lane markings and sidewalks, purely visual. Use true lane shapes and native stop links.
    def lane_at(pts,line,d):
        # project to original segment by arclength; interpolate native Z.
        remain=max(0,min(line.length,d))
        for a,b in zip(pts,pts[1:]):
            length=math.hypot(b[0]-a[0],b[1]-a[1]);
            if length<=1e-8:continue
            if remain<=length:return (a[0]+(b[0]-a[0])*remain/length,a[1]+(b[1]-a[1])*remain/length,a[2]+(b[2]-a[2])*remain/length,(b[0]-a[0])/length,(b[1]-a[1])/length)
            remain-=length
        a,b=pts[-2:];length=max(.001,math.hypot(b[0]-a[0],b[1]-a[1]));return (*b,(b[0]-a[0])/length,(b[1]-a[1])/length)
    def stripe(a,b,off,width,col,layer='infrastructure'):
        def edge(p,d):x,y,z,dx,dy=p;return (x-dy*d,y+dx*d,z+.035)
        aa,bb,cc,dd=edge(a,off-width/2),edge(a,off+width/2),edge(b,off-width/2),edge(b,off+width/2);k=tilekey(a[0],a[1]);m.tri(k,layer,[aa,bb,cc],col);m.tri(k,layer,[bb,dd,cc],col)
    for eid,lid,i,w,pts,line,stop in lanes:
        es=edges[eid]
        if i<len(es)-1:
            for d in range(4,int(line.length)-3,12):stripe(lane_at(pts,line,d),lane_at(pts,line,min(d+4,line.length-1)),w/2,.12,COL['mark'])
        if stop and line.length>3:stripe(lane_at(pts,line,line.length-1.8),lane_at(pts,line,line.length-1.45),0,w*.85,COL['mark']);counts['stop_marks']+=1
        # Approximate sidewalk only where explicitly tagged in OSM; avoid bridge/highway guesses.
    focus_options=[];focus_name={MAPS['m01']:'Cầu vượt Ngã ba Huế',MAPS['m02']:'Cầu Hòa Xuân',MAPS['m03']:'Cầu Sông Hàn',MAPS['m04']:'Cầu Đỏ - Túy Loan'}[identity['map_id']]
    osm=pkg/'source.osm'
    waytags={w.get('id'):{t.get('k'):t.get('v') for t in w.findall('tag')} for w in ET.parse(osm).getroot().findall('way')} if osm.is_file() else {}
    structure_models=[]
    for eid,es in edges.items():
        if not es:continue
        tags=waytags.get(eid.lstrip('-').split('#')[0],{})
        if eid in source_graph:
            row=source_graph[eid];tags={**tags,'name':row.get('name',''),'highway':row.get('class',''),'bridge':'yes' if 'is_bridge' in row.get('flags',[]) else 'no','tunnel':'yes' if 'is_tunnel' in row.get('flags',[]) else 'no'}
        name=tags.get('name','')
        if name==focus_name:
            lane=es[0];p=lane_at(lane[4],lane[5],lane[5].length/2);focus_options.append((lane[5].length,eid,[p[0],p[2],-p[1]],name))
        if name and tags.get('highway') in ('trunk','primary','secondary','tertiary','motorway'):
            p=es[0][5].interpolate(.5,normalized=True);labels.append([name,p.x,p.y,'road'])
        if tags.get('bridge') not in (None,'no'):
            for row,sign in [(es[0],-1),(es[-1],1)]:
                _,_,_,w,pts,line,_=row
                for a,b in zip(pts,pts[1:]):
                    dx,dy=b[0]-a[0],b[1]-a[1];l=math.hypot(dx,dy)
                    if l<.03:continue
                    off=sign*w/2;aa=(a[0]-dy/l*off,a[1]+dx/l*off,a[2]-.025);bb=(b[0]-dy/l*off,b[1]+dx/l*off,b[2]-.025);cc=(aa[0],aa[1],aa[2]-.55);dd=(bb[0],bb[1],bb[2]-.55);k=tilekey(aa[0],aa[1]);m.tri(k,'infrastructure',[aa,bb,cc],COL['bridge']);m.tri(k,'infrastructure',[bb,dd,cc],COL['bridge']);counts['bridge_fascia_segments']+=1
        if eid in tunnel_ids:
            model=emit_tunnel_cutaway(m,es,terrain,eid,source_graph[eid].get('segment',eid))
            structure_models.append(model)
            counts['modeled_tunnel_portals']+=model['portals'];counts['retaining_wall_segments']+=model['retaining_wall_segments']
        if tags.get('sidewalk') not in ('both','left','right','yes') or tags.get('bridge') not in (None,'no'):continue
        # Outer edge of the outermost lane, per explicit sidewalk side.
        for row,sign in [(es[0],-1),(es[-1],1)]:
            if tags.get('sidewalk')=='left' and sign<0 or tags.get('sidewalk')=='right' and sign>0:continue
            _,_,_,w,pts,line,_=row
            for d in range(0,int(line.length),8):
                if line.length-d<.5:continue
                stripe(lane_at(pts,line,d),lane_at(pts,line,min(d+8,line.length)),sign*(w/2+.7),1.2,COL['sidewalk']);counts['sidewalk_segments']+=1
    # Ground-safe native roadway cap validation at every road segment bounding cell.
    violations=0
    for g,z in caps:
        for i,j in terrain.cells(g.bounds):
            if float(terrain.values[j:j+2,i:i+2].max())>z-.299:violations+=1
    req(violations==0,'terrain covers canonical road clearance')
    tiles=m.save(out,trees,labels);inventory={'tiles.d1pack':sha(out/'tiles.d1pack')};req(len(tiles)<3000,'tile inventory bound');req((out/'tiles.d1pack').stat().st_size<90*2**20,'visual pack exceeds Git-safe 90 MiB bound')
    # Name dedup by 180 m cell, location and original source; nearest 12 labels rendered at close zoom.
    dedup={}
    for name,x,y,typ in labels:
        if name and extent.covers(Point(x,y)):dedup.setdefault((name,int(x/180),int(y/180)),[name[:100],round(x,2),round(terrain.at(x,y)+3,2),round(-y,2),typ])
    focus=max(focus_options,default=(0,'',[(bounds[0]+bounds[2])/2,0,-(bounds[1]+bounds[3])/2],'Map centre'))
    result={'schema_version':SCHEMA,**identity,'focus':{'edge_id':focus[1],'position':focus[2],'name':focus[3]},'source_pbf_sha256':source['identity']['pbf_sha256'],'source':'OSM / Geofabrik ODbL 1.0; Copernicus DSM when available','terrain_status':terrain.dem_status,'dem_coverage':terrain.dem_coverage,'dem_tiles':[{'file':p.name,'sha256':sha(p)} for p in dem.paths] if dem is not None else [],'dem_vertical_offset_m':terrain.offset,'terrain_grid_step_m':terrain.step,'terrain_clearance_violations':violations,'terrain3d':'NOT_ACTIVE_ROAD_CONSTRAINED_MESH','counts':dict(counts),'height_sources':dict(height_sources),'source_extraction_counts':source['counts'],'tile_count':len(tiles),'triangles':{f'{k[0]}_{k[1]}':v for k,v in m.triangles.items()},'labels':list(dedup.values()),'tiles':tiles,'files':inventory,'scope':'visual only; estimated heights and procedural tree placement marked; unchanged R2 topology'}
    result['scope']='visual only; estimated heights and procedural trees marked; native topology unchanged'
    result['building_conflict_count']=len(building_conflicts)
    if structure_models:
        result['tunnel_visualization']={'mode':'OPEN_CUTAWAY_RELATIVE_MODEL_NOT_SURVEYED','terrain_cut_area_m2':unary_union(tunnel_cuts).area,'native_geometry_changed':False,'models':structure_models}
    if building_conflicts and identity.get('revision')=='r4':
        write(out/'building_conflicts.json',building_conflicts);result['files']['building_conflicts.json']=sha(out/'building_conflicts.json')
    req(counts['buildings']>0 or source.get('fixture'),'no buildings in real-map extent; check source');write(out/'manifest.json',result);return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--pbf',type=Path,required=True);p.add_argument('--identities',type=Path,required=True);p.add_argument('--cache',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--revision',choices=('r2','r4'),default='r2');p.add_argument('--no-dem-download',action='store_true');a=p.parse_args();a.cache.mkdir(parents=True,exist_ok=True);a.output.mkdir(parents=True,exist_ok=True)
    identities=read(a.identities);boxes=[bbox_of(a.repo/'scenarios'/mid/a.revision) for mid in MAPS.values()];source=extract(a.pbf,boxes,a.cache/'osm-context.json.gz');paths,errors=dem_files(a.cache/'dem',not a.no_dem_download);dem=None
    try:
        if paths:dem=Dem(paths)
    except Exception as exc:errors.append({'error':str(exc)});dem=None
    try:
        reports={}
        for key,mid in MAPS.items():
            pkg=a.repo/'scenarios'/mid/a.revision;identity=identities[key];target=a.output/mid if a.revision=='r2' else a.output/mid/a.revision;target.parent.mkdir(parents=True,exist_ok=True);print('[D1 compile]',key,flush=True);req(identity['revision']==a.revision and sha(pkg/'network.net.xml')==identity['network_sha256'],'network/revision changed')
            if target.exists():
                r=read(target/'manifest.json');req(all(r[k]==v for k,v in identity.items()) and r['source_pbf_sha256']==source['identity']['pbf_sha256'] and all(sha(target/k)==h for k,h in r['files'].items()),'cached visual asset differs');print('[D1 compile] cached',key,flush=True)
            else:
                tmp=a.output/(mid+'.partial-'+str(time.time_ns()));r=compile_map(pkg,identity,source,dem,tmp);tmp.replace(target)
            reports[key]={k:v for k,v in r.items() if k not in ('tiles','files','labels')};print('[D1 compile]',key,r['counts'],r['terrain_status'],flush=True)
        write(a.output/'BUILD_REPORT.json',{'maps':reports,'pbf_sha256':source['identity']['pbf_sha256'],'dem_sources':[{'file':p.name,'sha256':sha(p)} for p in paths],'dem_errors':errors,'compiler_sha256':sha(Path(__file__))})
    finally:
        if dem:dem.close()
if __name__=='__main__':main()
