"""Deterministic visual elevations for the Ngã ba Huế through deck and approach.
Native SUMO elevations remain intact; render and vehicle display use this same
modeled height transform. No surveying claim and no traffic topology change."""
import numpy as np
from .web_audit import points,way
from .web_details import curve,strip
from .web_geometry import tile_bytes,read_tile,sha
from collections import defaultdict

def smoothstep(x):
    x=np.clip(x,0,1);return x*x*(3-2*x)

def rules_for(root,source):
    # Use source OSM tags, not a guessed circular bridge.
    tags={str(w['id']):w['tags'] for w in source['ways']}
    rows={}
    for e in root.findall('edge'):
        if e.get('function','normal')!='normal':continue
        t=tags.get(way(e.get('id')),{})
        if 'Ngã ba Huế' not in (e.get('name') or t.get('name','')):continue
        ls=sorted(e.findall('lane'),key=lambda x:int(x.get('index')))
        if not ls:continue
        q=curve(points(ls[len(ls)//2].get('shape')))
        if q is None:continue
        p,s=q
        if t.get('layer')=='2' and t.get('bridge')=='yes' and t.get('junction')!='roundabout' and s[-1]>200:
            a=p[0,:2];d=p[-1,:2]-a;length=np.linalg.norm(d)
            if length<100:continue
            d=d/length
            # Modeled common deck height: both directions use the same plateau.
            rows[e.get('id')]=dict(kind='through_deck',origin=a.tolist(),axis=d.tolist(),length=float(length),plateau=12.8,blend=min(100.,float(length)/3))
        elif e.get('name')=='Cầu vượt Ngã ba Huế' and t.get('junction')!='roundabout' and abs(p[-1,2]-p[0,2])>1.5 and s[-1]>25:
            # Straight, monotonic grade along the actual curved plan alignment,
            # preserving terminal elevations and avoiding abrupt vertical kinks.
            # Store path samples for exact same renderer/vehicle transformation.
            step=max(2.,s[-1]/160)
            u=np.unique(np.r_[0,np.arange(0,s[-1],step),s[-1]])
            path=np.stack([np.interp(u,s,p[:,i]) for i in range(3)],axis=1)
            rows[e.get('id')]=dict(kind='approach',xy=path[:,:2].tolist(),station=u.tolist(),length=float(s[-1]),start=float(p[0,2]),end=float(p[-1,2]),blend=min(12.,float(s[-1])/5))
    return rows

def height(rule,xyz):
    q=np.asarray(xyz,dtype=float)
    if not rule:return q.copy()
    shape=q.shape;a=q.reshape(-1,3).copy()
    if rule['kind']=='through_deck':
        s=(a[:,:2]-np.asarray(rule['origin']))@np.asarray(rule['axis'])
        w=smoothstep(np.minimum(s,rule['length']-s)/rule['blend'])
        a[:,2]=a[:,2]*(1-w)+rule['plateau']*w
    else:
        xy=np.asarray(rule['xy']);d=np.diff(xy,axis=0)
        den=np.maximum(np.sum(d*d,axis=1),1e-12);st=np.asarray(rule['station'])
        # Bounded working set, including large native mesh arrays.
        for i in range(0,len(a),512):
            b=a[i:i+512];delta=b[:,None,:2]-xy[None,:-1,:]
            u=np.clip(np.sum(delta*d,axis=2)/den,0,1)
            err=np.sum((delta-u[:,:,None]*d)**2,axis=2)
            k=err.argmin(axis=1);t=u[np.arange(len(b)),k]
            s=st[k]+t*(st[k+1]-st[k]);ratio=s/rule['length']
            target=rule['start']+(rule['end']-rule['start'])*ratio
            w=smoothstep(np.minimum(s,rule['length']-s)/rule['blend'])
            b[:,2]=b[:,2]*(1-w)+target*w
    return a.reshape(shape)

def corrected_path(rules,eid,p):
    return height(rules.get(eid),p)

def vehicle_height(rules,lane,xyz):
    eid=lane.rsplit('_',1)[0]
    return tuple(height(rules.get(eid),xyz).tolist())

def affected_cells(surfaces,rules):
    cells=set()
    for row in surfaces:
        if row['id'] not in rules:continue
        p=np.asarray(row['triangles'],float).reshape(-1,3)
        if not len(p):continue
        # Include neighboring marking cells at outer lane edges.
        lo=np.floor((p[:,:2].min(0)-12)/512).astype(int);hi=np.floor((p[:,:2].max(0)+12)/512).astype(int)
        cells.update((x,y) for x in range(lo[0],hi[0]+1) for y in range(lo[1],hi[1]+1))
    return cells

def rebuild_detail(out,m,proj,surfaces,root,rules):
    affected=affected_cells(surfaces,rules);rows=defaultdict(list)
    if not affected:return 0
    def add(layer,t):
        t=np.asarray(t,float).reshape(-1,3,3)
        if not len(t):return
        cells=np.floor(t[:,:,:2].mean(axis=1)/512).astype(int)
        for c in np.unique(cells,axis=0):
            key=tuple(map(int,c))
            if key in affected:rows[(layer,*key)].append(t[np.all(cells==c,axis=1)])
    # Every native triangle in an affected cell is preserved; only its
    # explicitly modeled Z changes. No road is cut or moved in XY.
    for row in surfaces:
        t=np.asarray(row['triangles'],float).reshape(-1,3,3)
        if len(t):add('roads',height(rules.get(row['id']),t))
    for e in root.findall('edge'):
        if e.get('function','normal')!='normal':continue
        ls=sorted(e.findall('lane'),key=lambda l:int(l.get('index')))
        for i,l in enumerate(ls):
            q=curve(points(l.get('shape')))
            if q is None:continue
            p,s=q
            lo=np.floor((p[:,:2].min(0)-8)/512).astype(int);hi=np.floor((p[:,:2].max(0)+8)/512).astype(int)
            if not any((x,y) in affected for x in range(lo[0],hi[0]+1) for y in range(lo[1],hi[1]+1)):continue
            p=height(rules.get(e.get('id')),p);w=float(l.get('width','3.2'))
            if i<len(ls)-1:
                for a in np.arange(1.,max(1.,s[-1]-1.),8.):
                    b=min(a+3,s[-1]-1)
                    if b>a:add('markings',strip(p,s,a,b,w/2,.12))
            elif s[-1]>1:add('markings',strip(p,s,.4,s[-1]-.4,w/2-.10,.10))
            if i==0 and s[-1]>1:add('markings',strip(p,s,.4,s[-1]-.4,-w/2+.10,.10))
    old={t['path']:t for t in m['tiles']}
    for (layer,x,y),parts in rows.items():
        name=f'{"road" if layer=="roads" else "markings"}_{x}_{y}.bin'
        blob,origin,radius,n=tile_bytes(np.concatenate(parts),proj);read_tile(blob)
        if layer=='roads' and name in old and n!=old[name]['triangles']:raise ValueError('road triangle loss '+name)
        (out/name).write_bytes(blob)
        old[name]=dict(path=name,origin=origin,radius=radius,triangles=n,bytes=len(blob),sha256=sha(out/name),layer=layer)
    m['tiles']=list(old.values());m['visual_elevation']=rules
    return len(rows)
