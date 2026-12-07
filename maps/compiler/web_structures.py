"""Derived visual structures. Preserve native XY, IDs, top deck and traffic topology.
Modeled piers and portals, not a surveyed civil-engineering design."""
import math, json, xml.etree.ElementTree as ET
from collections import defaultdict, Counter
from pathlib import Path
import numpy as np
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree
from shapely import constrained_delaunay_triangles
from .web_geometry import Projection, read, write, sha, tile_bytes, read_tile
from .web_details import curve
from .web_audit import points, way
from .web_elevation import rules_for, height, rebuild_detail

def sources(e):
    ids={way(e.get('id'))}
    for item in [e,*e.findall('lane')]:
        for q in item.findall('param'):
            if q.get('key')=='origId':
                ids.update(way(s) for s in q.get('value','').split())
    return ids

def bridge_tag(t):
    return t.get('bridge') not in (None,'no') or t.get('layer','0') in ('1','2','3')

def tunnel_tag(t):
    return t.get('tunnel') not in (None,'no','building_passage') or t.get('layer')=='-1'

def band(a,b):
    return np.stack((np.stack((a[:-1],b[:-1],a[1:]),axis=1),
                     np.stack((b[:-1],b[1:],a[1:]),axis=1)),axis=1).reshape(-1,3,3)

def deck_shell(t,depth=.8):
    t=np.asarray(t,float)
    if not len(t):return np.zeros((0,3,3))
    u,inv=np.unique(np.round(t.reshape(-1,3),5),axis=0,return_inverse=True)
    f=inv.reshape(-1,3)
    edges=np.sort(np.concatenate((f[:,[0,1]],f[:,[1,2]],f[:,[2,0]])),axis=1)
    es,n=np.unique(edges,axis=0,return_counts=True)
    sides=es[n==1];a=u[sides[:,0]];b=u[sides[:,1]]
    c=a-[0,0,depth];d=b-[0,0,depth]
    # Native road top retained separately; shell supplies underside and fascia.
    return np.concatenate((t[:,::-1,:]-[0,0,depth],np.stack((a,c,b),axis=1),np.stack((b,c,d),axis=1)))

def rail(p,s,offset,height=.65,width=.24):
    x=np.arange(0,s[-1],3.0)
    x=np.unique(np.r_[0,x,s[-1]])
    if len(x)<2:return np.zeros((0,3,3))
    q=np.stack([np.interp(x,s,p[:,i]) for i in range(3)],axis=1)
    tang=np.gradient(q[:,:2],axis=0);norm=np.linalg.norm(tang,axis=1)
    if np.any(norm<1e-8):return np.zeros((0,3,3))
    n=np.c_[-tang[:,1]/norm,tang[:,0]/norm]
    l=q.copy();r=q.copy();l[:,:2]+=n*(offset+width/2);r[:,:2]+=n*(offset-width/2)
    l[:,2]+=.035;r[:,2]+=.035
    lt=l+[0,0,height];rt=r+[0,0,height]
    return np.concatenate((band(l,lt),band(rt,r),band(lt,rt)))

def column(x,y,z0,z1,r=.75):
    if z1-z0<.5:return np.zeros((0,3,3))
    theta=np.linspace(0,2*math.pi,13)
    xy=np.c_[x+r*np.cos(theta),y+r*np.sin(theta)]
    return band(np.c_[xy,np.full(len(xy),z0)],np.c_[xy,np.full(len(xy),z1)])

def classify(root,src):
    tags={str(w['id']):w['tags'] for w in src['ways']}
    bridges={};tunnels={};paths={};ground=[];lower=[]
    for e in root.findall('edge'):
        if e.get('function','normal')!='normal':continue
        eid=e.get('id');ls=sorted(e.findall('lane'),key=lambda l:int(l.get('index')))
        if not ls:continue
        ps=[]
        for l in ls:
            q=curve(points(l.get('shape')))
            if q is not None:ps.append((l,*q))
        if not ps:continue
        paths[eid]=ps
        tt=[tags.get(i,{}) for i in sources(e)]
        if any(bridge_tag(t) for t in tt) and max(p[:,2].max() for _,p,_ in ps)>1.2:bridges[eid]=e
        if any(tunnel_tag(t) for t in tt) and min(p[:,2].min() for _,p,_ in ps)<-.6:tunnels[eid]=e
        for l,p,s in ps:
            g=LineString(p[:,:2]).buffer(float(l.get('width','3.2'))/2+1.0,cap_style=2)
            lower.append((eid,g,float(p[:,2].min()),float(p[:,2].max())))
            if eid not in bridges and eid not in tunnels:ground.append(g)
    return bridges,tunnels,paths,ground,lower

def build(folder,out):
    folder,out=Path(folder),Path(out)
    m=read(out/'manifest.json');p=Projection(m['coordinate_system'])
    if sha(folder/'network.net.xml')!=m['network_sha256']:raise ValueError('network identity differs')
    src=read(folder/'source.json');root=ET.parse(folder/'network.net.xml').getroot()
    bridges,tunnels,paths,ground,lower=classify(root,src)
    rows=defaultdict(list);counts=Counter();landmarks=[]
    def add(layer,t,cell_size=512):
        t=np.asarray(t,float).reshape(-1,3,3)
        if not len(t):return
        if not np.isfinite(t).all():raise ValueError('nonfinite structure')
        cells=np.floor(t[:,:,:2].mean(axis=1)/cell_size).astype(int)
        for c in np.unique(cells,axis=0):rows[(layer,*c)].append(t[np.all(cells==c,axis=1)])
    surfaces=read(folder/'road_surfaces.json')['surfaces']
    rules=rules_for(root,src)
    rebuilt=rebuild_detail(out,m,p,surfaces,root,rules)
    for eid,ls in paths.items():
        if eid in rules:paths[eid]=[(l,height(rules[eid],q),s) for l,q,s in ls]
    # Only raised junctions that connect to a tagged bridge get a structural shell.
    raised_junctions={j for e in bridges.values() for j in (e.get('from'),e.get('to'))}
    for s in surfaces:
        t=height(rules.get(s['id']),np.asarray(s['triangles'],float))
        if s['id'] in bridges or (s['kind']=='junction' and s['id'] in raised_junctions and len(t) and np.median(t[:,:,2])>1.5):
            add('bridge_decks',deck_shell(t));counts['deck_sections']+=1
    for s in surfaces:
        if s['id'] not in tunnels:continue
        t=np.asarray(s['triangles'],float)
        deep=t[np.max(t[:,:,2],axis=1)<-3.2]
        if len(deep):
            roof=deep.copy();roof[:,:,2]=-.18
            add('tunnel_roofs',roof);add('tunnel_roofs',deck_shell(roof,.35))
    del surfaces
    geom=[g for _,g,_,_ in lower];tree=STRtree(geom);g_tree=STRtree(ground)
    used=[]
    for eid,e in bridges.items():
        ls=paths[eid]
        for l,q,s in (ls[0],ls[-1]):
            w=float(l.get('width','3.2'));off=(-1 if l is ls[0][0] else 1)*(w/2-.12)
            add('barriers',rail(q,s,off));counts['barriers']+=1
        # Actual native centre, test lower road clearance; never insert columns
        # on a lower carriageway. Model support spacing, not surveyed piers.
        _,q,s=ls[len(ls)//2]
        for v in np.arange(12,max(12,s[-1]-10),24):
            a=np.array([np.interp(v,s,q[:,i]) for i in range(3)])
            if a[2]<3.0:continue
            g=Point(a[:2]).buffer(1.05)
            if len(g_tree.query(g,predicate='intersects')):continue
            if any(lower[int(i)][0]!=eid and lower[int(i)][2]<a[2]-1.2 and lower[int(i)][3]>.4 for i in tree.query(g,predicate='intersects')):continue
            if any(np.linalg.norm(a[:2]-x)<7 for x in used):continue
            used.append(a[:2]);add('bridge_piers',column(*a[:2],-.25,a[2]-.8));counts['piers']+=1
    cuts=[]
    for eid,e in tunnels.items():
        ls=paths[eid]
        # Open approach cutaway and retaining walls following actual native lanes.
        # Deep covered section represented by a roof slab at ground elevation.
        for l,q,s in (ls[0],ls[-1]):
            w=float(l.get('width','3.2'));off=(-1 if l is ls[0][0] else 1)*(w/2+.35)
            tang=np.gradient(q[:,:2],axis=0);norm=np.maximum(np.linalg.norm(tang,axis=1),1e-8)
            a=q.copy();a[:,:2]+=np.c_[-tang[:,1]/norm,tang[:,0]/norm]*off
            b=a.copy();b[:,2]=np.maximum(a[:,2],-.12)
            add('tunnel_walls',band(a,b))
        for l,q,s in ls:
            width=float(l.get('width','3.2'))
            cuts.append(LineString(q[:,:2]).buffer(width/2+.65,cap_style=2,join_style=2))
        _,q,s=ls[len(ls)//2];idx=int(np.argmin(q[:,2]))
        portal=q[0] if q[0,2]>q[-1,2] else q[-1]
        landmarks.append(dict(kind='tunnel',name=e.get('name') or eid,position=p.geo(portal).tolist(),deepest=p.geo(q[idx]).tolist(),edge=eid))
        counts['tunnel_sections']+=1
    # Terrain is cut at actual tunnel corridors rather than covering the lanes.
    # Tunnels are rendered in cutaway mode (no invented surveyed portal length).
    holes=unary_union(cuts) if cuts else Polygon()
    x0,y0,x1,y1=map(float,m['coordinate_system']['convBoundary'].split(','))
    for x in range(math.floor((x0-150)/1024),math.ceil((x1+150)/1024)):
        for y in range(math.floor((y0-150)/1024),math.ceil((y1+150)/1024)):
            g=box(x*1024,y*1024,(x+1)*1024,(y+1)*1024).difference(holes)
            ts=[]
            for poly in (list(g.geoms) if hasattr(g,'geoms') else [g]):
                if poly.geom_type!='Polygon' or poly.is_empty:continue
                for t in constrained_delaunay_triangles(poly).geoms:
                    xy=np.asarray(t.exterior.coords[:3]);ts.append(np.c_[xy,np.full(3,-.25)])
            if ts:rows[('terrain_detail',x,y)].append(np.array(ts))
    # Bridge targets based on true native paths, not generic bbox centre.
    for eid,e in bridges.items():
        _,q,s=paths[eid][len(paths[eid])//2]
        i=len(q)//2
        landmarks.append(dict(kind='bridge',name=e.get('name') or eid,position=p.geo(q[i]).tolist(),edge=eid))
    old_layers={'structures','terrain','bridge_decks','barriers','bridge_piers','tunnel_walls','terrain_detail','tunnel_roofs'}
    m['tiles']=[t for t in m['tiles'] if t['layer'] not in old_layers]
    for (layer,x,y),parts in sorted(rows.items()):
        blob,origin,radius,n=tile_bytes(np.concatenate(parts),p);read_tile(blob)
        name=f'{layer}_{x}_{y}.bin';(out/name).write_bytes(blob)
        m['tiles'].append(dict(path=name,origin=origin,radius=radius,triangles=n,bytes=len(blob),sha256=sha(out/name),layer=layer))
    m['landmarks']=landmarks
    m['visual_structure_revision']='visual-recovery-1'
    write(out/'manifest.json',m)
    report=dict(status='MODELED_STRUCTURE_GEOMETRY_COMPILED',**counts,bridge_edges=len(bridges),tunnel_edges=len(tunnels),landmarks=len(landmarks),native_sha256=m['network_sha256'],modeled_elevation_edges=len(rules),recompiled_detail_tiles=rebuilt,scope='Native deck shell, modeled pier positions, tunnel roof and cutaway; consistent modeled display elevations; native network unchanged')
    write(out/'structure_review.json',report)
    return report

if __name__=='__main__':
    import argparse
    a=argparse.ArgumentParser();a.add_argument('--data',type=Path,required=True);a.add_argument('--web',type=Path,required=True);v=a.parse_args()
    for k in ('m01','m02','m03','m04'):print(k,build(v.data/k,v.web/k),flush=True)
