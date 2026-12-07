"""Road markings and modeled bridge fascia, anchored to actual native lane paths."""
import argparse,math,json,xml.etree.ElementTree as ET
from pathlib import Path
from collections import defaultdict
import numpy as np
from .web_geometry import Projection,read,write,sha,tile_bytes,read_tile
from .web_audit import points,way
def curve(p):
    p=np.asarray(p,float)
    if len(p)<2:return None
    keep=np.r_[True,np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1)>1e-4];p=p[keep]
    if len(p)<2:return None
    s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1))]
    return p,s
def strip(p,s,a,b,offset,width,depth=0):
    stations=np.linspace(a,b,max(2,math.ceil((b-a)/3)+1))
    xyz=np.stack([np.interp(stations,s,p[:,i]) for i in range(3)],axis=1)
    tang=np.gradient(xyz[:,:2],axis=0);norm=np.maximum(np.linalg.norm(tang,axis=1),1e-8);n=np.c_[-tang[:,1]/norm,tang[:,0]/norm]
    l=xyz.copy();r=xyz.copy();l[:,:2]+=n*(offset+width/2);r[:,:2]+=n*(offset-width/2);l[:,2]+=.035;r[:,2]+=.035-depth
    return np.stack([np.stack([l[:-1],r[:-1],l[1:]],axis=1),np.stack([r[:-1],r[1:],l[1:]],axis=1)],axis=1).reshape(-1,3,3)
def build(folder,out):
    folder,out=Path(folder),Path(out);m=read(out/'manifest.json');proj=Projection(m['coordinate_system'])
    m['tiles']=[t for t in m['tiles'] if t['layer']=='roads'];rows=defaultdict(list)
    def add(layer,tr):
        if not len(tr):return
        cells=np.floor(tr[:,:,:2].mean(axis=1)/512).astype(int)
        for cell in np.unique(cells,axis=0):rows[(layer,*cell)].append(tr[np.all(cells==cell,axis=1)])
    d=read(folder/'source.json');tags={str(w['id']):w['tags'] for w in d['ways']}
    root=ET.parse(folder/'network.net.xml').getroot()
    for e in root.findall('edge'):
        if e.get('function','normal')!='normal':continue
        ls=sorted(e.findall('lane'),key=lambda l:int(l.get('index')))
        if not ls:continue
        t=tags.get(way(e.get('id')),{});bridge=t.get('bridge') not in (None,'no') or t.get('layer','0') in ('1','2','3')
        for i,l in enumerate(ls):
            q=curve(points(l.get('shape')))
            if q is None:continue
            p,s=q;w=float(l.get('width','3.2'))
            if i<len(ls)-1:
                for a in np.arange(1.,max(1.,s[-1]-1.),8.):
                    b=min(a+3,s[-1]-1)
                    if b>a:add('markings',strip(p,s,a,b,w/2,.12))
            elif s[-1]>1:add('markings',strip(p,s,.4,s[-1]-.4,w/2-.10,.10))
            if i==0 and s[-1]>1:add('markings',strip(p,s,.4,s[-1]-.4,-w/2+.10,.10))
            if bridge and i in (0,len(ls)-1) and s[-1]>1:
                off=-w/2 if i==0 else w/2
                add('structures',strip(p,s,0,s[-1],off,.22,.8))
    # Flat modeled ground. Toggle off to inspect buried lanes.
    x0,y0,x1,y1=map(float,m['coordinate_system']['convBoundary'].split(','))
    for x in np.arange(x0-200,x1+200,1024):
        for y in np.arange(y0-200,y1+200,1024):
            a=np.array([x,y,-.25]);b=a+[1024,0,0];c=a+[1024,1024,0];d=a+[0,1024,0]
            add('terrain',np.array([[a,b,c],[a,c,d]]))
    for (layer,x,y),parts in sorted(rows.items()):
        blob,origin,radius,n=tile_bytes(np.concatenate(parts),proj);read_tile(blob)
        name=f'{layer}_{x}_{y}.bin';(out/name).write_bytes(blob);m['tiles'].append(dict(path=name,origin=origin,radius=radius,triangles=n,bytes=len(blob),sha256=sha(out/name),layer=layer))
    write(out/'manifest.json',m);return {l:sum(t['triangles'] for t in m['tiles'] if t['layer']==l) for l in ('roads','markings','structures','terrain')}
def main():
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    for k in ('m01','m02','m03','m04'):print(k,build(a.data/k,a.out/k),flush=True)
if __name__=='__main__':main()
