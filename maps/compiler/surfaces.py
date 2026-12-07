"""Render-ready road surfaces from *native* lane paths. Entire carriageway,
native internal movements, and per-junction surfaces; no layer-union across
different junction IDs. Preview uses filled surfaces, not line scatter."""
import math,xml.etree.ElementTree as ET
from collections import defaultdict
import numpy as np
from shapely.geometry import Polygon,LineString,Point
from shapely.ops import triangulate,unary_union
from shapely import constrained_delaunay_triangles
from scipy.spatial import cKDTree
from .common import *
from .native import osm_id,allowed,edge_source_ids
from .geometry import layer
def shape(v,z_default=0.):
    """SUMO omits a zero Z per vertex, not necessarily for the whole shape."""
    rows=[]
    tokens=(v or '').split()
    if any(len(t.split(','))==3 for t in tokens):z_default=0.
    for token in tokens:
        p=tuple(float(x) for x in token.split(','))
        need(len(p) in (2,3) and all(math.isfinite(x) for x in p),'invalid native shape token '+token)
        rows.append(p if len(p)==3 else (*p,float(z_default)))
    return np.asarray(rows,dtype=float).reshape(-1,3)

class Projection:
    """Same projected XY/offset contract as SUMO convertXY2LonLat."""
    def __init__(self,root):
        from pyproj import CRS,Transformer
        loc=root.find('location');need(loc is not None,'missing native location')
        self.offset=np.array([float(x) for x in loc.get('netOffset').split(',')])
        self.fwd=Transformer.from_crs('EPSG:4326',CRS.from_user_input(loc.get('projParameter')),always_xy=True)
        self.inv=Transformer.from_crs(CRS.from_user_input(loc.get('projParameter')),'EPSG:4326',always_xy=True)
    def convertXY2LonLat(self,x,y):
        return self.inv.transform(x-self.offset[0],y-self.offset[1])
    def convertLonLat2XY(self,x,y):
        a,b=self.fwd.transform(x,y);return a+self.offset[0],b+self.offset[1]

def clean(p):
    if len(p)==0:return p
    keep=np.r_[True,np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1)>.0001];return p[keep]
def station(p):
    return np.r_[0.,np.cumsum(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1))]
def sample(p,u):
    p=clean(p);need(len(p)>=2,'zero horizontal lane shape')
    s=station(p);return np.stack([np.interp(u*s[-1],s,p[:,i]) for i in range(3)],axis=1)
def border(p,width,side):
    d=np.gradient(p[:,:2],axis=0);norm=np.linalg.norm(d,axis=1)
    valid=np.flatnonzero(norm>1e-8)
    need(len(valid)>0,'zero tangent in sampled road')
    for i in np.flatnonzero(norm<=1e-8):d[i]=d[valid[np.argmin(abs(valid-i))]]
    norm=np.linalg.norm(d,axis=1)
    n=np.c_[-d[:,1]/norm,d[:,0]/norm]
    result=p.copy();result[:,:2]+=n*width/2*side;return result
def ribbon(lanes):
    lanes=sorted(lanes,key=lambda l:int(l.get('index','0')))
    paths=[clean(shape(l.get('shape'))) for l in lanes]
    need(all(len(p)>=2 for p in paths),'zero length lane')
    # Union normalized station samples of all native lane paths. Use outer
    # boundaries of carriageway, not N independent lane asphalt meshes.
    u=np.unique(np.concatenate([station(p)/station(p)[-1] for p in paths]+[np.linspace(0,1,max(2,math.ceil(max(station(p)[-1] for p in paths)/3)+1))]))
    # Avoid tiny numerical differences in normalized positions.
    u=np.unique(np.round(u,8));right=border(sample(paths[0],u),float(lanes[0].get('width','3.2')),-1)
    left=border(sample(paths[-1],u),float(lanes[-1].get('width','3.2')),1)
    tris=[];quads=[]
    for i in range(len(u)-1):
        a,b,c,d=right[i],left[i],right[i+1],left[i+1]
        q=Polygon([a[:2],c[:2],d[:2],b[:2]]);q=q if q.is_valid else q.buffer(0)
        if not q.is_empty:quads.append(q)
        for t in ((a,c,b),(b,c,d)):
            cross=np.cross(t[1]-t[0],t[2]-t[0]);area=float(np.linalg.norm(cross))
            if abs(cross[2])>1e-7:
                if cross[2]<0:t=(t[0],t[2],t[1])
                tris.append(np.array(t))
    surface=unary_union(quads)
    # A sharp corner can fold the ribbon. Use the union of carriageway sections
    # and actual lane corridor only where the native path would otherwise be outside.
    missing=[p for p in paths if not surface.buffer(.2).covers(LineString(p[:,:2]))]
    if missing or not tris:
        for lane,p in zip(lanes,paths):
            quads.append(LineString(p[:,:2]).buffer(float(lane.get('width','3.2'))/2,cap_style=2,join_style=2,mitre_limit=2))
        surface=unary_union(quads)
        tris=poly_tris(surface,np.concatenate([right,left,*paths]))
    need(all(surface.buffer(.2).covers(LineString(p[:,:2])) for p in paths),'carriageway does not contain native lane')
    return tris,paths
def poly_tris(poly,points):
    if poly.is_empty:return []
    if poly.geom_type in ('MultiPolygon','GeometryCollection'):
        return [t for p in poly.geoms for t in poly_tris(p,points)]
    if poly.geom_type!='Polygon':return []
    pts=np.asarray(points,dtype=float).reshape(-1,3)
    need(len(pts)>0,'surface has no elevation samples')
    triangles=list(constrained_delaunay_triangles(poly).geoms)
    if not triangles:return []
    tree=cKDTree(pts[:,:2]);res=[]
    # Native junction samples include both lane endpoints and junction shapes.
    # Exact sample points retain their Z; other boundary vertices interpolate
    # nearby samples. Do not mix samples between separate junction IDs.
    for t in triangles:
        if t.area<=1e-10:continue
        xy=np.asarray(t.exterior.coords[:3])
        ds,ids=tree.query(xy,k=min(4,len(pts)))
        if len(pts)==1:z=np.repeat(pts[0,2],3)
        else:
            weights=1/np.maximum(ds,1e-7)**2
            z=np.sum(weights*pts[ids,2],axis=1)/np.sum(weights,axis=1)
            z=np.where(ds[:,0]<1e-7,pts[ids[:,0],2],z)
        a=np.c_[xy,z]
        if np.cross(a[1]-a[0],a[2]-a[0])[2]<0:a=a[[0,2,1]]
        res.append(a)
    return res

def build(folder,root,source,structure=None):
    net=Projection(root)
    source_ways={str(w['id']):w for w in source['ways']}
    edges={e.get('id'):e for e in root.findall('edge')};lane_paths={};surfaces=[];geo=[];issues=[];jpaths=defaultdict(list);max_grade=0.;lane_count=0;collapsed_internal=[]
    def renderable(l):return any(allowed(l,c) for c in ('passenger','motorcycle','bus','truck'))
    def ll(p):
        a,b=net.convertXY2LonLat(float(p[0]),float(p[1]));return [a,b,float(p[2])]
    for id,e in edges.items():
        ls=[l for l in e.findall('lane') if renderable(l)]
        if not ls:continue
        for l in ls:
            raw=shape(l.get('shape'));p=clean(raw)
            if len(p)<2:
                if e.get('function','normal')=='normal':issues.append({'edge':id,'lane':l.get('id'),'error':'zero horizontal lane shape'})
                elif len(raw):
                    # Native zero-horizontal internal movements are topological
                    # connections, not roads. Keep their coordinates; no invented asphalt.
                    lane_paths[l.get('id')]=raw.tolist();collapsed_internal.append(l.get('id'));lane_count+=1
            if len(p)>=2:
                ds=np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1)
                max_grade=max(max_grade,float(np.max(np.abs(np.diff(p[:,2]))/ds)))
                lane_paths[l.get('id')]=p.tolist();lane_count+=1
        if e.get('function','normal')=='internal':
            # The native junction ID prefixes the internal edge ID.
            jid=id[1:].rsplit('_',1)[0] if id.startswith(':') else None
            if jid:
                for l in ls:
                    p=clean(shape(l.get('shape')))
                    if len(p)>=2:jpaths[jid].append((p,float(l.get('width','3.2'))))
            continue
        if e.get('function','normal')!='normal':continue
        t=source_ways.get(osm_id(id),{}).get('tags',{})
        try:tri,paths=ribbon(ls)
        except ValueError as exc:issues.append({'edge':id,'error':str(exc)});continue
        if not tri:issues.append({'edge':id,'error':'empty carriageway'});continue
        surfaces.append(dict(id=id,kind='carriageway',level=layer(t),triangles=np.asarray(tri).round(5).tolist()))
        geo.append(dict(type='Feature',properties=dict(id=id,name=e.get('name',t.get('name','')),highway=t.get('highway',''),layer=layer(t),lanes=len(ls),width=sum(float(l.get('width','3.2')) for l in ls)),geometry=dict(type='LineString',coordinates=[ll(p) for p in paths[len(paths)//2]])))
    for j in root.findall('junction'):
        jid=j.get('id')
        if j.get('type')=='internal':continue
        polys=[];points=[]
        if j.get('shape'):
            p=shape(j.get('shape'),float(j.get('z','0')));points.extend(p)
            if len(p)>=3:
                poly=Polygon(p[:,:2])
                if not poly.is_valid:poly=poly.buffer(0)
                if not poly.is_empty:polys.append(poly)
        for p,width in jpaths[jid]:
            polys.append(LineString(p[:,:2]).buffer(width/2,cap_style=2,join_style=2,mitre_limit=2));points.extend(p)
        if polys:
            poly=unary_union(polys)
            triangles=poly_tris(poly,points)
            if triangles:surfaces.append(dict(id=jid,kind='junction',triangles=np.asarray(triangles).round(5).tolist()))
    need(surfaces and lane_count,'empty native surfaces')
    need(not issues,'unrenderable native carriageways '+str(issues[:12]))
    # Preserve native lanes for exact vehicle mapping. Keep SUMO's projected XY
    # and offset; browser can convert to WGS84 via metadata/precomputed mesh.
    loc=root.find('location');meta=dict(loc.attrib) if loc is not None else {}
    write(folder/'road_surfaces.json',dict(schema_version=1,map_id=source['map_id'],revision=REV,coordinate_system=meta,surfaces=surfaces,lanes=lane_paths))
    write(folder/'roads.geojson',dict(type='FeatureCollection',features=geo))
    kml=ET.Element('kml',xmlns='http://www.opengis.net/kml/2.2');doc=ET.SubElement(kml,'Document')
    for f in geo:
        p=ET.SubElement(doc,'Placemark');ET.SubElement(p,'name').text=f['properties']['name'] or f['properties']['id']
        line=ET.SubElement(p,'LineString');ET.SubElement(line,'altitudeMode').text='relativeToGround';ET.SubElement(line,'coordinates').text=' '.join(','.join(str(x) for x in v) for v in f['geometry']['coordinates'])
    ET.ElementTree(kml).write(folder/'roads.kml',encoding='utf-8',xml_declaration=True)
    # M01 structure check against native import: preserve four ring lanes and
    # actual source way coverage; no synthetic level crossings.
    verification={}
    if structure:
        ring=set(map(str,structure['ring_ways']));fly=set(map(str,structure['flyover_ways']))
        for name,ids in [('ring',ring),('flyover',fly)]:
            found=[e for e in edges.values() if edge_source_ids(e)&ids and e.get('function','normal')=='normal']
            need(found,'M01 structure absent after netconvert '+name)
            verification[name]=dict(native_edges=len(found),lane_counts=sorted({len(e.findall('lane')) for e in found}))
        need(min(verification['ring']['lane_counts'])>=4,'M01 native ring has fewer than four lanes')
    preview(folder,surfaces,net,structure['focus'] if structure else REGIONS[source['map']]['focus'])
    return dict(surface_count=len(surfaces),native_lane_count=lane_count,triangles=sum(len(s['triangles']) for s in surfaces),native_max_grade=max_grade,collapsed_internal_lane_count=len(collapsed_internal),structure=verification,issues=issues,visual_review='REQUIRED')
def preview(folder,surfaces,net,focus):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.collections import PolyCollection
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    x,y=net.convertLonLat2XY(*focus)
    alltri=[np.array(t) for s in surfaces for t in s['triangles']]
    selected=[t for t in alltri if np.linalg.norm(t[:,:2].mean(0)-[x,y])<450]
    if not selected:
        selected=alltri[:min(3000,len(alltri))];x,y=np.concatenate(selected)[:,:2].mean(0)
    a=np.array(selected);a[:,:,0]-=x;a[:,:,1]-=y
    colors=plt.cm.viridis(np.clip((a[:,:,2].mean(1)+7)/27,0,1))
    fig=plt.figure(figsize=(12,8));ax=fig.add_subplot(221)
    ax.add_collection(PolyCollection(a[:,:,:2],facecolors=colors,edgecolors='none'));ax.autoscale_view();ax.set_aspect('equal');ax.set_title('Native surface • top')
    ax=fig.add_subplot(222);ax.add_collection(PolyCollection(a[:,:,[0,2]],facecolors=colors,edgecolors='none'));ax.autoscale_view();ax.set_title('Elevation • east-west (z not exaggerated)')
    for i,(el,az) in enumerate(((35,-60),(8,20)),3):
        ax=fig.add_subplot(220+i,projection='3d');ax.add_collection3d(Poly3DCollection(a,facecolors=colors,edgecolors='none'))
        xyz=a.reshape(-1,3);mn=xyz.min(0);mx=xyz.max(0);extent=np.maximum(mx-mn,[1,1,1]);ax.set_xlim(mn[0],mx[0]);ax.set_ylim(mn[1],mx[1]);ax.set_zlim(mn[2]-.5,mx[2]+.5);ax.set_box_aspect(extent);ax.view_init(el,az);ax.set_title('Perspective' if i==3 else 'Road-level')
    fig.tight_layout();fig.savefig(folder/'surface_review.png',dpi=180);plt.close(fig)
