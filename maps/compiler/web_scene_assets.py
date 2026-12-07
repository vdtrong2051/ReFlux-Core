"""Use supplied GLBs at real mapped footprints and safe modeled street positions.
No network or survey claim; no PBF re-extraction."""
import json, math, struct
from pathlib import Path
from collections import Counter
import numpy as np
from shapely.geometry import shape, Point, LineString
from shapely.ops import transform
from shapely.strtree import STRtree
import xml.etree.ElementTree as ET
from .web_geometry import Projection,read,write,sha
from .web_audit import points

MODELS={'house':'visual_v3/house.glb','townhouse':'visual_v3/townhouse.glb','shop':'visual_v3/shop.glb',
'hotel':'visual_v3/hotel.glb','apartment':'visual_v3/apartment.glb','tower':'visual_v3/tower.glb',
'tree':'visual_v2/tree.glb','palm':'visual_v2/palm.glb','streetlamp':'visual_v3/streetlamp.glb','bench':'visual_v3/bench.glb'}
def glb_bounds(path):
    with Path(path).open('rb') as f:
        magic,version,total=struct.unpack('<4sII',f.read(12))
        n,kind=struct.unpack('<I4s',f.read(8));d=json.loads(f.read(n).decode('utf-8').rstrip('\x00 '))
    if magic!=b'glTF' or version!=2 or kind!=b'JSON':raise ValueError('invalid GLB '+str(path))
    def matrix(node):
        if 'matrix' in node:return np.array(node['matrix'],float).reshape(4,4).T
        x,y,z,w=node.get('rotation',[0,0,0,1]);r=np.eye(4)
        r[:3,:3]=[[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],[2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],[2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]]
        r[:3,:3]=r[:3,:3]@np.diag(node.get('scale',[1,1,1]));r[:3,3]=node.get('translation',[0,0,0]);return r
    corners=[]
    def visit(i,parent):
        node=d['nodes'][i];m=parent@matrix(node)
        if 'mesh' in node:
            for prim in d['meshes'][node['mesh']]['primitives']:
                a=d['accessors'][prim['attributes']['POSITION']]
                lo,hi=a['min'],a['max']
                v=np.array([[x,y,z,1] for x in [lo[0],hi[0]] for y in [lo[1],hi[1]] for z in [lo[2],hi[2]]])
                corners.extend((v@m.T)[:,:3])
        for j in node.get('children',[]):visit(j,m)
    for i in d['scenes'][d.get('scene',0)]['nodes']:visit(i,np.eye(4))
    if not corners:raise ValueError('empty GLB '+str(path))
    p=np.array(corners);lo=p.min(0);hi=p.max(0)
    if np.any(hi-lo<1e-6) or not np.isfinite(p).all():raise ValueError('degenerate GLB '+str(path))
    return lo,hi

def build(folder,out,assetroot):
    folder,out,assetroot=map(Path,(folder,out,assetroot))
    m=read(out/'manifest.json');proj=Projection(m['coordinate_system'])
    model={k:glb_bounds(assetroot/v) for k,v in MODELS.items()}
    d=read(out/'environment.geojson');roads=[];roadlines=[]
    for e in ET.parse(folder/'network.net.xml').getroot().findall('edge'):
        if e.get('function','normal')!='normal':continue
        for l in e.findall('lane'):
            p=np.array(points(l.get('shape')),float)
            if len(p)<2 or np.max(p[:,2])>1.0 or np.min(p[:,2])<-.5:continue
            line=LineString(p[:,:2]);w=float(l.get('width','3.2'))
            if line.length>0:roads.append(line.buffer(w/2+.6,cap_style=2))
            if l.get('index')=='0' and line.length>=40:roadlines.append((line,w))
    road_tree=STRtree(roads)
    def project(x,y,z=None):
        a,b=proj.from_geo.transform(x,y);return np.asarray(a)+proj.offset[0],np.asarray(b)+proj.offset[1]
    polygons=[];buildings=[];trees=[];parks=[]
    for f in d['features']:
        props=f['properties'];kind=props.get('layer')
        if kind not in ('buildings','water','green','vegetation'):continue
        g=transform(project,shape(f['geometry']))
        if g.is_empty:continue
        if not g.is_valid:g=g.buffer(0)
        if kind=='buildings' and g.area>12:
            buildings.append((props,g));polygons.append(g)
        elif kind=='water':polygons.append(g)
        elif kind=='green':parks.append(g)
        elif kind=='vegetation' and g.geom_type=='Point':trees.append(g)
    blocked=STRtree(polygons);park_tree=STRtree(parks)
    # Actual mapped landmarks: M01 focus from source corrections, M02/M03/M04
    # also keep the configured scenario focus. Add tunnel/bridge review targets.
    from .common import REGIONS
    focus=[REGIONS[m['key']]['focus']]
    if m['key']=='m01':focus.insert(0,read(folder/'corrections.json')['structure']['focus'])
    focus.extend([q['position'][:2] for q in m.get('landmarks',[]) if q['kind']=='tunnel'][:3])
    focus=[np.array(project(*q)) for q in focus]
    def distance(pt):return min(np.linalg.norm(np.asarray(pt.coords[0])-a) for a in focus)
    rows=[];placed=[];counts=Counter()
    def place(k,pt,scale,heading=0,feature_id=None,layer='vegetation',max_distance=600):
        lo,hi=model[k]
        # Model bottom touches modeled ground; horizontal placement is at
        # actual source feature / checked clear roadside location.
        pos=proj.geo([pt.x,pt.y,-float(lo[1])*scale]).tolist()
        rows.append(dict(id=f'{k}-{len(rows)}',model='/assets/'+MODELS[k],position=pos,scale=scale,heading=heading,feature_id=feature_id,layer=layer,max_distance=max_distance))
        counts[k]+=1
    def kind(p):
        tag=p.get('building','');h=float(p['height'])
        if tag in ('hotel',):return 'hotel'
        if tag in ('commercial','retail','supermarket','office'):return 'shop'
        if h>=28:return 'tower'
        if h>=12:return 'apartment'
        if h>=7:return 'townhouse'
        return 'house'
    candidates=sorted(buildings,key=lambda q:distance(q[1].representative_point()))
    for props,g in candidates:
        if sum(counts[k] for k in ('house','townhouse','shop','hotel','apartment','tower'))>=220:break
        pt=g.representative_point()
        if distance(pt)>1100:break
        if len(road_tree.query(g,predicate='intersects')):continue
        k=kind(props);lo,hi=model[k];dims=hi-lo
        radius=pt.distance(g.boundary)
        if radius<1.5:continue
        scale=min(2*radius/float(np.hypot(dims[0],dims[2])),float(props['height'])/dims[1])
        if scale<=0 or dims[1]*scale<float(props['height'])*.38:continue
        # Reject models with a far-off origin (would not fit the footprint).
        if max(abs(lo[0]),abs(hi[0]),abs(lo[2]),abs(hi[2]))*scale>radius*1.05:continue
        place(k,pt,float(scale),feature_id=str(props['id']),layer='buildings',max_distance=750)
    def clear(pt,radius):
        g=pt.buffer(radius)
        return not len(road_tree.query(g,predicate='intersects')) and not len(blocked.query(g,predicate='intersects')) and all(pt.distance(x)>max(5,radius*2) for x in placed)
    def plant(pt,k):
        lo,hi=model[k];height=5.8 if k=='tree' else 7.5;scale=height/(hi[1]-lo[1])
        rad=max(1.5,float(np.hypot(hi[0]-lo[0],hi[2]-lo[2]))*scale*.5)
        if clear(pt,rad):
            place(k,pt,float(scale),layer='vegetation',max_distance=600);placed.append(pt);return True
        return False
    for pt in sorted(trees,key=distance)[:250]:
        if distance(pt)<1200:plant(pt,'tree')
    # Roadside trees and street furniture are explicitly modeled, not real inventory.
    roadlines.sort(key=lambda x:distance(x[0].interpolate(.5,normalized=True)))
    for line,w in roadlines[:650]:
        if distance(line.interpolate(.5,normalized=True))>1400:continue
        for station in np.arange(18,line.length-12,32):
            a=line.interpolate(station);b=line.interpolate(min(line.length,station+1))
            dxy=np.array([b.x-a.x,b.y-a.y]);norm=np.linalg.norm(dxy)
            if norm<.01:continue
            normal=np.array([dxy[1],-dxy[0]])/norm
            pt=Point(np.array([a.x,a.y])+normal*(w/2+3.2))
            if counts['tree']+counts['palm']<160:plant(pt,'palm' if m['key']=='m03' else 'tree')
            if counts['streetlamp']<120:
                q=Point(np.array([a.x,a.y])+normal*(w/2+1.8));lo,hi=model['streetlamp'];sc=6.5/(hi[1]-lo[1])
                if clear(q,.65):
                    place('streetlamp',q,float(sc),heading=math.degrees(math.atan2(dxy[0],dxy[1])),layer='infrastructure',max_distance=500);placed.append(q)
    for g in sorted(parks,key=lambda g:distance(g.representative_point()))[:24]:
        pt=g.representative_point()
        if distance(pt)<1000 and clear(pt,1):
            lo,hi=model['bench'];sc=1.0/(hi[1]-lo[1]);place('bench',pt,float(sc),layer='infrastructure',max_distance=300);placed.append(pt)
    result=dict(schema_version=1,network_sha256=m['network_sha256'],environment_sha256=sha(out/'environment.geojson'),models=rows,counts=dict(counts),scope='Footprint-fitted assets and modeled street furniture; not surveyed individual buildings')
    write(out/'scene_assets.json',result);return result['counts']

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,required=True);p.add_argument('--web',type=Path,required=True);p.add_argument('--assets',type=Path,required=True);a=p.parse_args()
    for k in ('m01','m02','m03','m04'):print(k,build(a.data/k,a.web/k,a.assets),flush=True)
