"""Low-detail whole-map road overview from native road centreline/width.
The high-detail mesh remains the authority at road level.
"""
import argparse,math
from pathlib import Path
import numpy as np
from shapely.geometry import LineString
from .web_geometry import Projection,read,write,sha,tile_bytes,read_tile
from .web_details import curve,strip
def build(folder,out):
    folder,out=Path(folder),Path(out);m=read(out/'manifest.json');proj=Projection(m['coordinate_system'])
    parts=[]
    for f in read(folder/'roads.geojson')['features']:
        v=np.array(f['geometry']['coordinates'],float)
        x,y=proj.from_geo.transform(v[:,0],v[:,1]);p=np.c_[x+proj.offset[0],y+proj.offset[1],v[:,2]]
        if len(p)<2:continue
        p=np.array(LineString(p).simplify(.8,preserve_topology=False).coords)
        q=curve(p)
        if q is None:continue
        p,s=q
        # Use vertices themselves, not 3m densification of the detailed mesh.
        tang=np.gradient(p[:,:2],axis=0);norm=np.maximum(np.linalg.norm(tang,axis=1),1e-8);n=np.c_[-tang[:,1]/norm,tang[:,0]/norm]
        a=p.copy();b=p.copy();w=max(2.,float(f['properties'].get('width',3.2)))
        a[:,:2]+=n*w/2;b[:,:2]-=n*w/2
        parts.append(np.stack([np.stack([a[:-1],b[:-1],a[1:]],axis=1),np.stack([b[:-1],b[1:],a[1:]],axis=1)],axis=1).reshape(-1,3,3))
    blob,o,r,n=tile_bytes(np.concatenate(parts),proj);read_tile(blob)
    name='overview.bin';(out/name).write_bytes(blob)
    m['tiles']=[x for x in m['tiles'] if x['layer']!='overview'];m['tiles'].append(dict(path=name,origin=o,radius=r,triangles=n,bytes=len(blob),sha256=sha(out/name),layer='overview'));write(out/'manifest.json',m)
    return n
def main():
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    for k in ('m01','m02','m03','m04'):print(k,build(a.data/k,a.out/k),flush=True)
if __name__=='__main__':main()
