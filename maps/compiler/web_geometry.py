"""Binary spatial mesh, exact native surface coordinates transformed to ECEF.
No resampling of traffic geometry here. Assets are versioned by native manifest.
"""
import argparse, hashlib, json, math, struct, time
from collections import defaultdict
from pathlib import Path
import numpy as np
from pyproj import Transformer
from .web_audit import audit
def sha(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def write(p,v):Path(p).write_text(json.dumps(v,ensure_ascii=False,separators=(',',':'),allow_nan=False),encoding='utf-8')
class Projection:
    def __init__(self,loc):
        self.offset=np.array(list(map(float,loc['netOffset'].split(','))))
        self.to_geo=Transformer.from_crs(loc['projParameter'],4326,always_xy=True)
        self.to_ecef=Transformer.from_crs(loc['projParameter'],4978,always_xy=True)
        self.from_geo=Transformer.from_crs(4326,loc['projParameter'],always_xy=True)
    def geo(self,p):
        a=np.asarray(p);x,y=self.to_geo.transform(a[...,0]-self.offset[0],a[...,1]-self.offset[1]);return np.stack((x,y,a[...,2]),axis=-1)
    def ecef(self,p):
        a=np.asarray(p);x,y,z=self.to_ecef.transform(a[...,0]-self.offset[0],a[...,1]-self.offset[1],a[...,2]);return np.stack((x,y,z),axis=-1)
def tile_bytes(tris,proj):
    p=np.asarray(tris,dtype=np.float64).reshape(-1,3)
    if not np.isfinite(p).all():raise ValueError('nonfinite mesh')
    # Weld at original precision, maintain winding.
    unique,inv=np.unique(np.round(p,5),axis=0,return_inverse=True)
    ecef=proj.ecef(unique);origin=ecef.mean(axis=0);rel=(ecef-origin).astype('<f4')
    if not np.isfinite(rel).all():raise ValueError('nonfinite ECEF')
    idx=inv.astype('<u4')
    return struct.pack('<II',len(rel),len(idx))+rel.tobytes()+idx.tobytes(),origin.tolist(),float(np.linalg.norm(rel,axis=1).max()),len(idx)//3
def read_tile(blob):
    n,i=struct.unpack_from('<II',blob);assert len(blob)==8+12*n+4*i and i%3==0
    p=np.frombuffer(blob,dtype='<f4',count=n*3,offset=8).reshape(-1,3);idx=np.frombuffer(blob,dtype='<u4',offset=8+12*n)
    assert len(idx) and idx.max()<n and np.isfinite(p).all();return n,i//3
def chunks(rows,size=512):
    groups=defaultdict(list)
    for s in rows:
        t=np.asarray(s['triangles'],dtype=np.float64)
        if not len(t):continue
        cells=np.floor(t[:,:,:2].mean(axis=1)/size).astype(int)
        for c in np.unique(cells,axis=0):
            q=t[np.all(cells==c,axis=1)]
            groups[tuple(c)].append(q)
    return groups
def build(folder,out):
    folder=Path(folder);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    m=read(folder/'manifest.json'); d=read(folder/'road_surfaces.json')
    for name in ('network.net.xml','road_surfaces.json','canonical.json','source.json'):
        if sha(folder/name)!=m['files'][name]:raise ValueError('A package checksum mismatch '+name)
    proj=Projection(d['coordinate_system']);rows=[];total=0
    groups=chunks(d['surfaces'])
    for (x,y),parts in sorted(groups.items()):
        blob,origin,radius,n=tile_bytes(np.concatenate(parts),proj);read_tile(blob)
        name=f'road_{x}_{y}.bin';(out/name).write_bytes(blob)
        rows.append(dict(path=name,origin=origin,radius=radius,triangles=n,bytes=len(blob),sha256=sha(out/name),layer='roads'));total+=n
    if total!=sum(len(s['triangles']) for s in d['surfaces']):raise ValueError('triangle loss')
    loc=d['coordinate_system'];a=list(map(float,loc['origBoundary'].split(',')))
    result=dict(schema_version=1,key=m['key'],map_id=m['map_id'],revision=m['revision'],label=m['label'],network_sha256=m['files']['network.net.xml'],source_manifest_sha256=sha(folder/'manifest.json'),bounds=a,tiles=rows,triangles=total,coordinate_system=loc,quality='MODELED_A_NATIVE_UNREPAIRED')
    write(out/'manifest.json',result);write(out/'geometry_audit.json',audit(folder))
    return result
def main():
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    for k in ('m01','m02','m03','m04'):
        st=time.monotonic();r=build(a.data/k,a.out/k);print(k,len(r['tiles']),r['triangles'],round(time.monotonic()-st,2),flush=True)
if __name__=='__main__':main()
