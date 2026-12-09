"""Deterministic Vietnamese-style presentation archetypes and screened street landscape.
No claim of individual facade, roof type or plant location accuracy.
"""
import collections, hashlib, math
import numpy as np
import shapely as sh
from shapely.geometry import Point, LineString, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import split
from . import r1_ef as e, r2, r3

WALL=['#e3d7c3','#d5d9d4','#e4cdb0','#c2d4d1','#dcd9cb','#e5e3d9']
ROOF=['#9b6650','#858c8c','#6b8c8a','#b19b80','#9a9c98','#9e5140']
GLASS='#526b74';FRAME='#e9e4d8';DOOR='#7d8583'
def seed(s):return int(hashlib.sha256(str(s).encode()).hexdigest()[:16],16)
def quad(a,b,z0,z1):
    a=np.asarray(a);b=np.asarray(b);p=np.array([[*a,z0],[*b,z0],[*b,z1],[*a,z1]])
    return p[[[0,1,2],[0,2,3]]]
def rectangle_axis(p):
    a=np.asarray(p.minimum_rotated_rectangle.exterior.coords)[:4,:2];d=np.roll(a,-1,axis=0)-a;length=np.linalg.norm(d,axis=1);i=np.argmax(length);u=d[i]/length[i];n=np.array([-u[1],u[0]]);return a.mean(0),u,n,float(length[i]),float(length[(i+1)%4])

def roof_type(p,h,s):
    c,u,n,L,W=rectangle_axis(p);ratio=p.area/max(L*W,1e-8)
    if p.area>400 and ratio>.7:return 'industrial_gable'
    if W<7 and L/W>1.45 and p.area<210:return 'tube_flat' if h>4.8 and s%4 else 'tube_gable'
    if h<4.9 and ratio>.72:return 'low_gable'
    if ratio>.75 and s%3==0:return 'town_gable'
    return 'town_flat' if p.area<250 else 'large_flat'

def house_geometry(p,base,top,style):
    """Roof height never exceeds the occupancy envelope. Exact projected roof area."""
    p=orient(p,sign=1.0);c,u,n,L,W=rectangle_axis(p);pitch=min(1.7,W*.22,(top-base)*.30);gable=style.endswith('gable') and W>1.2 and p.area>6 and not p.interiors
    if not gable:
        roof,wall=e.building_mesh(p,base,top-base);return roof,wall,top,'flat'
    ridge=LineString([c-u*(L+5),c+u*(L+5)]);pieces=list(split(p,ridge).geoms)
    if len(pieces)<2:
        roof,wall=e.building_mesh(p,base,top-base);return roof,wall,top,'flat'
    def height(x):return top-pitch*np.minimum(1,abs((x-c)@n)/max(W*.5,.01))
    roofs=[];walls=[]
    for q in pieces:
        t=e.triangles(q);roofs.append(e.level(t,height(t)))
    # Split original boundary at ridge, not the internal seam.
    a=np.asarray(p.exterior.coords)[:,:2]
    for x,y in zip(a[:-1],a[1:]):
        dx,dy=(x-c)@n,(y-c)@n;pp=[x]
        if dx*dy< -1e-12:pp.append(x+(y-x)*dx/(dx-dy))
        pp.append(y)
        for v,w in zip(pp[:-1],pp[1:]):
            if np.linalg.norm(v-w)<1e-8:continue
            z0,z1=height(np.array([v,w]));wall=np.array([[*v,base],[*w,base],[*w,z1],[*v,z0]]);walls.extend(wall[[[0,1,2],[0,2,3]]])
    return np.concatenate(roofs),np.asarray(walls),top-pitch,'gable'

class Urban:
    def __init__(self,build,road_lines,physical_ground):
        self.build=list(build.geometry);self.bt=sh.STRtree(self.build);self.roads=list(road_lines);self.rt=sh.STRtree(self.roads);self.ground=physical_ground;self.types=collections.Counter();self.roofs=collections.Counter();self.facades=0;self.details=0;self.furniture=[];self.trees=[];self.treepoints=[]
    def facade_edge(self,p):
        a=np.asarray(orient(p,sign=1.).exterior.coords)[:,:2];candidates=[]
        for x,y in zip(a[:-1],a[1:]):
            d=y-x;L=np.linalg.norm(d)
            if L<2.2:continue
            u=d/L;n=np.array([u[1],-u[0]]);mid=(x+y)/2;test=Point(mid+n*.38)
            # A shared wall or an opposing facade at sub-metre distance gets no detail.
            if any(self.build[int(i)].distance(test)<.13 for i in self.bt.query(test.buffer(.14))):continue
            j=self.rt.nearest(test);dist=test.distance(self.roads[j]) if j is not None else 1e9
            if dist>35:continue
            candidates.append((dist,-L,x,y,n))
        return min(candidates,key=lambda v:v[:2]) if candidates else None
    def house(self,tiles,g,base,h,sid,group):
        rng=seed(sid);anchor=np.asarray(g.representative_point().coords[0]);styles=[];detail_layer='facades' if group=='buildings' else 'facades_conflict';top=base+h
        for p in e.parts(g):
            style=roof_type(p,h,rng);roof,wall,eave,kind=house_geometry(p,base,top,style);tiles.add(roof,group,ROOF[rng%len(ROOF)],anchor);tiles.add(wall,group,WALL[(rng//7)%len(WALL)],anchor);self.types[style]+=1;self.roofs[kind]+=1;styles.append(style)
            if p.area<8 or h<2.4:continue
            face=self.facade_edge(p)
            if face is None:continue
            _,_,x,y,n=face;L=np.linalg.norm(y-x);u=(y-x)/L;floors=min(5,max(1,int((eave-base)/2.8)));bay=min(5,max(1,int(L/2.4)));self.facades+=1
            colors=collections.defaultdict(list)
            def panel(a,b,z0,z1,color,offset=.018):
                if b-a<.1 or z1-z0<.1:return
                q=quad(x+u*a+n*offset,x+u*b+n*offset,z0,z1);colors[color].append(q)
            floor_h=(eave-base)/floors
            for k in range(floors):
                for j in range(bay):
                    left=(j+.20)*L/bay;right=(j+.80)*L/bay;z=base+k*floor_h
                    if k==0 and j==0:panel(left,right,z+.18,min(z+2.2,eave-.2),DOOR)
                    else:
                        panel(left-.06,right+.06,z+.62,min(z+2.05,eave-.12),FRAME,.014);panel(left,right,z+.70,min(z+1.96,eave-.18),GLASS,.029)
                if k and style.startswith('tube'):
                    # shallow balcony/parapet visual strips; no protruding volume over neighbours.
                    panel(.15,L-.15,base+k*floor_h+.08,base+k*floor_h+.29,FRAME,.035)
            for color,ts in colors.items():t=np.concatenate(ts);tiles.add(t,detail_layer,color,anchor);self.details+=len(t)
        return styles

class ObstacleIndex:
    def __init__(self,geoms):
        self.geoms=[g for g in geoms if not g.is_empty];self.tree=sh.STRtree(self.geoms)
    def distance(self,p):
        i=self.tree.nearest(p);return p.distance(self.geoms[i]) if i is not None else float('inf')

def landmark_model(tiles,ring,occupied):
    # Abstract silhouette inspired by the recognizable outstretched arm and cloak;
    # no scanned model or exact sculpture reconstruction. Orientation illustrative.
    p=ring.centroid; x,y=p.x,p.y
    if occupied.distance(p)<4.3:return False
    for radius,z0,z1,color in [(3.5,0,.5,'#ad9480'),(2.8,.5,1.2,'#8b7160'),(2.2,1.2,1.65,'#b19d84')]:
        roof,wall=e.building_mesh(p.buffer(radius,quad_segs=10),z0,z1-z0);tiles.add(np.concatenate([roof,wall]),'landmarks',color,(x,y))
    outline=Polygon([(-1.1,1.65),(1.0,1.65),(1.25,5.5),(3.6,4.9),(3.8,6.2),(1.8,8.1),(.75,9.05),(.72,10.4),(.35,11.1),(-.35,11.05),(-.78,10.5),(-.65,9.1),(-1.7,8.8),(-4.0,10.25),(-4.3,9.8),(-2.3,7.7),(-2.35,5.3),(-1.2,5.1)])
    t=e.triangles(outline);front=np.stack([x+t[:,:,0],np.full(t.shape[:2],y-.55),t[:,:,1]],-1);back=front.copy();back[:,:,1]=y+.55;ts=[front[:,[0,2,1]],back];a=np.asarray(outline.exterior.coords)
    for v,w in zip(a[:-1],a[1:]):
        q=np.array([[x+v[0],y-.55,v[1]],[x+w[0],y-.55,w[1]],[x+w[0],y+.55,w[1]],[x+v[0],y+.55,v[1]]]);ts.append(q[[[0,1,2],[0,2,3]]])
    tiles.add(np.concatenate(ts),'landmarks','#706b59',(x,y));return True

def terrain_safe_tree(x,y,radius,excluded,boundary,existing):
    p=Point(x,y);return boundary.covers(p.buffer(radius)) and excluded.distance(p)>=radius+.35 and all((x-a)**2+(y-b)**2>=(radius+r+.7)**2 for a,b,r in existing)
def pole(tiles,x,y,h,layer,color,r=.07):
    g=Point(x,y).buffer(r,quad_segs=2);roof,wall=e.building_mesh(g,0,h);tiles.add(np.concatenate([roof,wall]),layer,color,(x,y))
def crown(tiles,x,y,r,h):
    pole(tiles,x,y,h*.65,'vegetation','#796b51',max(.085,r*.085));n=9;ang=np.linspace(0,2*np.pi,n,endpoint=False);rings=[]
    for z,s in [(h*.36,.55),(h*.61,1.),(h*.85,.65)]:rings.append(np.c_[x+np.cos(ang)*r*s,y+np.sin(ang)*r*s,np.full(n,z)])
    ts=[]
    for a,b in zip(rings,rings[1:]):
        for i in range(n):j=(i+1)%n;ts.extend([[a[i],a[j],b[j]],[a[i],b[j],b[i]]])
    for i in range(n):j=(i+1)%n;ts.extend([[rings[0][i],rings[0][j],[x,y,h*.27]],[rings[-1][j],rings[-1][i],[x,y,h]]])
    tiles.add(np.asarray(ts),'vegetation',['#507748','#60854d','#739352'][seed((round(x,2),round(y,2)))%3],(x,y))

def decorate(tiles,urban,build,road_rows,ground,land,med,rail,water,boundary,bcd,o,pbf=None,ring=None):
    """Conservative space screening against final projected carriageways, buildings and rail/water."""
    print('[R4-E/F] landscape and street furniture',flush=True)
    mesh=[r3.xy(t,o) for name,t in e.glb_triangles(bcd/'physical_candidate.glb') if name in r3.ROAD|{'deck'}];proj=r2.surface_slice(np.concatenate(mesh),-100,1000)
    concept=r2.surface_slice(np.concatenate([r3.xy(t,o) for _,t in e.glb_triangles(bcd/'structure_concept.glb')]),-100,1000)
    occupied=ObstacleIndex([*e.parts(ground),*e.parts(proj),*e.parts(concept),*build.geometry,*water.geometry,*[g.buffer(1.7) for g in rail.geometry]])
    planted=[];furn=[]
    def add_tree(p,r,h,reason):
        if len(planted)>=2200 or (ring is not None and p.distance(ring.centroid)<6) or any(p.distance(Point(x,y))<r+1 for x,y in furn):return False
        if not terrain_safe_tree(p.x,p.y,r,occupied,boundary,planted):return False
        crown(tiles,p.x,p.y,r,h);planted.append((p.x,p.y,r));urban.trees.append(dict(x=p.x,y=p.y,radius_m=r,height_m=h,source=reason));return True
    # Source trees and signals remain traceable; modeled fixtures never assert live signal state.
    source_trees=0;signals=0
    if pbf:
        import osmium
        from pyproj import Transformer
        tr=Transformer.from_crs(4326,32649,always_xy=True);nodes=[]
        class Nodes(osmium.SimpleHandler):
            def node(self,node):
                if not node.location.valid():return
                k='tree' if node.tags.get('natural')=='tree' else 'signal' if node.tags.get('highway')=='traffic_signals' else None
                if k:
                    x,y=tr.transform(node.location.lon,node.location.lat);p=Point(x,y)
                    if boundary.covers(p):nodes.append((k,str(node.id),p))
        Nodes().apply_file(str(pbf),locations=False)
        for k,sid,p in nodes:
            if k=='tree':
                if add_tree(p,1.5,4.5,'OSM_TREE:'+sid):source_trees+=1
            else:
                # Place fixture near source node only if a screened roadside point exists.
                for radius in (4,6,8,10,12):
                    opts=[Point(p.x+radius*math.cos(a),p.y+radius*math.sin(a)) for a in np.arange(0,2*math.pi,math.pi/8)]
                    safe=[q for q in opts if boundary.covers(q.buffer(.3)) and occupied.distance(q)>.55 and all(q.distance(Point(x,y))>1.7 for x,y,_ in planted) and all(q.distance(Point(x,y))>5 for x,y in furn)]
                    if not safe:continue
                    q=min(safe,key=lambda q:occupied.distance(q));pole(tiles,q.x,q.y,3.6,'street_furniture','#777f80');g=Point(q.x,q.y).buffer(.17,quad_segs=2);roof,wall=e.building_mesh(g,3.6,.75);tiles.add(np.concatenate([roof,wall]),'street_furniture','#3d4546',(q.x,q.y));furn.append((q.x,q.y));urban.furniture.append(dict(type='signal_fixture_unlit',x=q.x,y=q.y,source='OSM_SIGNAL:'+sid,source_x=p.x,source_y=p.y));signals+=1;break
    # Use source green polygons and sufficiently broad medians, not random infill of the whole city.
    greens=[]
    import json
    for x in land.itertuples():
        tag=json.loads(x.tags)
        if tag.get('leisure') in ('park','garden') or tag.get('landuse') in ('grass','meadow','forest'):greens.append((x.geometry,'RULE_GREEN_AREA'))
    greens.extend((x.geometry,'RULE_MEDIAN') for x in med.itertuples())
    for g,reason in greens:
        safe=g.buffer(-2.1).intersection(boundary)
        if safe.is_empty:continue
        x0,y0,x1,y1=safe.bounds;step=8 if reason=='RULE_GREEN_AREA' else 10
        for x in np.arange(x0+step/2,x1,step):
            for y in np.arange(y0+step/2,y1,step):
                p=Point(x,y)
                if safe.covers(p):add_tree(p,1.65,4.5,reason)
    # Screen actual geometry, not just the estimated offset. Keep large trees out of small alleys.
    for r in road_rows:
        if r.highway not in ('primary','trunk','secondary','tertiary') or r.structure_role!='GROUND':continue
        line=r.geometry
        for s in np.arange(12,line.length-8,14):
            p=np.asarray(line.interpolate(s).coords[0]);a=np.asarray(line.interpolate(max(0,s-1)).coords[0]);b=np.asarray(line.interpolate(min(line.length,s+1)).coords[0]);u=(b-a)/max(np.linalg.norm(b-a),1e-9);n=np.array([-u[1],u[0]])
            for sign in (-1,1):
                # A row of roadside trees and lights, with placement rejected if space is occupied.
                for offset in (r.width_m/2+3,r.width_m/2+4.5):
                    q=Point(p+n*sign*offset)
                    if add_tree(q,1.5,4.2,'RULE_ROADSIDE'):break
        for s in np.arange(20,line.length-12,38):
            p=np.asarray(line.interpolate(s).coords[0]);a=np.asarray(line.interpolate(s-1).coords[0]);b=np.asarray(line.interpolate(s+1).coords[0]);u=(b-a)/max(np.linalg.norm(b-a),1e-9);n=np.array([-u[1],u[0]])
            for sign in (-1,1):
                q=Point(p+n*sign*(r.width_m/2+1.1))
                if not boundary.covers(q.buffer(.3)) or occupied.distance(q)<.5 or any(q.distance(Point(x,y))<3 for x,y,_ in planted) or any(q.distance(Point(x,y))<15 for x,y in furn):continue
                pole(tiles,q.x,q.y,6.5,'street_furniture','#878e8a');arm=np.asarray(q.coords[0])-n*sign*.8;tiles.add(quad(np.asarray(q.coords[0]),arm,6.37,6.53),'street_furniture','#838a87',(q.x,q.y));furn.append((q.x,q.y));urban.furniture.append(dict(type='street_light',x=q.x,y=q.y,source='RULE_ROADSIDE'))
    # Railway sleepers at simplified visual spacing; no rail traffic simulation.
    for x in rail.itertuples():
        for line in ([x.geometry] if x.geometry.geom_type=='LineString' else list(x.geometry.geoms)):
            for s in np.arange(.5,line.length,.75):
                p=np.asarray(line.interpolate(s).coords[0]);a=np.asarray(line.interpolate(max(0,s-.3)).coords[0]);b=np.asarray(line.interpolate(min(line.length,s+.3)).coords[0]);u=(b-a)/max(np.linalg.norm(b-a),1e-9);n=np.array([-u[1],u[0]]);g=Polygon([p-u*.10-n*.77,p+u*.10-n*.77,p+u*.10+n*.77,p-u*.10+n*.77]);
                if g.is_valid and boundary.covers(g) and g.area>.05:tiles.add(e.level(e.triangles(g),.003),'rail','#77736a')
    landmark=landmark_model(tiles,ring,occupied) if ring is not None else False
    return dict(procedural_trees=len(planted)-source_trees,source_trees=source_trees,signal_fixtures=signals,street_lights=sum(x['type']=='street_light' for x in urban.furniture),landmark=landmark,tree_sources=dict(collections.Counter(x['source'] for x in urban.trees)),screened_against='final road/deck projected mesh, structure, all footprints, rail and water')
