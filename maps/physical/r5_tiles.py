"""Offline 3D Tiles 1.1 writer. GLB local coordinates; tile transforms translate ECEF.
Far LOD uses explicit lower-detail geometry if supplied, otherwise a lossless leaf.
"""
import json, struct, hashlib, collections, math
from pathlib import Path
import numpy as np
from . import r1_ef as e

DETAIL={'facades','facades_conflict','street_furniture','vegetation','markings','railings','conflict_overlay','dsm'}
def glb(path,groups):
    """Groups are local ECEF triangles. Convert to glTF Y-up (X,Z,-Y)."""
    blob=bytearray(); views=[]; access=[]; materials=[]; primitives=[]
    def accessor(a,typ):
        a=np.ascontiguousarray(a,dtype='<f4');offset=len(blob);blob.extend(a.tobytes());views.append(dict(buffer=0,byteOffset=offset,byteLength=a.nbytes,target=34962));v=dict(bufferView=len(views)-1,componentType=5126,count=len(a),type=typ)
        if typ=='VEC3':v.update(min=a.min(0).tolist(),max=a.max(0).tolist())
        access.append(v);return len(access)-1
    total=0
    for color,arr in sorted(groups.items()):
        t=np.asarray(arr,float).reshape(-1,3,3);t=t[:,:,[0,2,1]].copy();t[:,:,2]*=-1;t=t.astype('<f4');n=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);length=np.linalg.norm(n,axis=1);good=length>1e-10;t=t[good];n=n[good];length=length[good]
        if not len(t):continue
        pos=t.reshape(-1,3);norm=np.repeat(n/length[:,None],3,axis=0);i=accessor(pos,'VEC3');j=accessor(norm,'VEC3');rgb=[int(color[k:k+2],16)/255 for k in (1,3,5)];rgb=[x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in rgb];materials.append(dict(pbrMetallicRoughness=dict(baseColorFactor=[*rgb,1],metallicFactor=0,roughnessFactor=1),doubleSided=True));primitives.append(dict(attributes=dict(POSITION=i,NORMAL=j),material=len(materials)-1,mode=4));total+=len(t)
    if not total:return 0
    j=dict(asset=dict(version='2.0',generator='ReFlux R5'),scene=0,scenes=[dict(nodes=[0])],nodes=[dict(mesh=0)],meshes=[dict(primitives=primitives)],materials=materials,accessors=access,bufferViews=views,buffers=[dict(byteLength=len(blob))]);raw=json.dumps(j,separators=(',',':')).encode();raw+=b' '*((-len(raw))%4);blob.extend(b'\0'*((-len(blob))%4));data=struct.pack('<4sII',b'glTF',2,12+8+len(raw)+8+len(blob))+struct.pack('<I4s',len(raw),b'JSON')+raw+struct.pack('<I4s',len(blob),b'BIN\0')+blob;path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);return total

def bounds(a):
    a=np.asarray(a,float).reshape(-1,3);return a.min(0),a.max(0)
def bv(lo,hi):
    c=(lo+hi)/2;h=np.maximum((hi-lo)/2,.02);return dict(box=[*c.tolist(),h[0],0,0,0,h[1],0,0,0,h[2]])
def translation(o):return [1,0,0,0,0,1,0,0,0,0,1,0,*map(float,o),1]
def combine(items):return np.min([x[0] for x in items],0),np.max([x[1] for x in items],0)

class Writer:
    def __init__(self,out):self.out=Path(out);self.out.mkdir(parents=True,exist_ok=True);self.layers=collections.defaultdict(list);self.files={};self.tris=collections.Counter();self.coarse=collections.Counter()
    def add(self,key,layer,origin,groups,coarse=None):
        origin=np.asarray(origin,float);groups={k:np.asarray(v,float).reshape(-1,3,3) for k,v in groups.items() if len(v)}
        if not groups:return
        loc=bounds(np.concatenate(list(groups.values())));global_b=loc[0]+origin,loc[1]+origin
        name=f'content/{layer}/{key}.glb';n=glb(self.out/name,groups)
        if not n:return
        self.files[name]=e.digest(self.out/name);self.tris[layer]+=n
        node=dict(boundingVolume=bv(*loc),geometricError=0,transform=translation(origin),content=dict(uri='../'+name))
        if coarse:
            c={k:np.asarray(v,float).reshape(-1,3,3) for k,v in coarse.items() if len(v)}
            if c:
                cn=f'content/{layer}/{key}_far.glb';nc=glb(self.out/cn,c)
                if 0<nc<n:
                    self.files[cn]=e.digest(self.out/cn);self.coarse[layer]+=nc;cb=bounds(np.concatenate(list(c.values())));loc=combine([loc,cb]);global_b=loc[0]+origin,loc[1]+origin
                    node.pop('transform');node=dict(boundingVolume=bv(*loc),geometricError=8.,refine='REPLACE',transform=translation(origin),content=dict(uri='../'+cn),children=[node])
                elif (self.out/cn).exists():(self.out/cn).unlink()
        self.layers[layer].append((global_b,node))
    def finish(self):
        result={}
        for layer,items in sorted(self.layers.items()):
            # Hierarchy of 1 km groups; child transforms are relative to identity ECEF parent.
            clusters=collections.defaultdict(list)
            for box,node in items:clusters[tuple(np.floor((box[0]+box[1])/2000).astype(int))].append((box,node))
            children=[]
            for xs in clusters.values():children.append(dict(boundingVolume=bv(*combine([v[0] for v in xs])),geometricError=64,refine='REPLACE',children=[v[1] for v in xs]))
            root=dict(boundingVolume=bv(*combine([v[0] for v in items])),geometricError=256,refine='REPLACE',children=children)
            path=f'tilesets/{layer}.json';(self.out/'tilesets').mkdir(exist_ok=True);e.write(self.out/path,dict(asset=dict(version='1.1'),geometricError=256,root=root));self.files[path]=e.digest(self.out/path);result[layer]=dict(uri=path,triangles=self.tris[layer],coarse_triangles=self.coarse[layer],tiles=len(items),near_only=layer in DETAIL)
        return result

def from_r4(scene,out):
    """Real replay: preserve all R4 fine triangles, generate reduced distant building LOD."""
    scene=Path(scene);m=e.read(scene/'manifest.json');w=Writer(out)
    for t in m['tiles']:
        p=scene/t['path'];e.need(e.digest(p)==t['sha256'],'R4 tile checksum');a=np.fromfile(p,dtype='<f4').reshape(-1,3);g={x['color']:a[x['start']:x['start']+x['count']].reshape(-1,3,3) for x in t['groups']};coarse=None
        if t['layer'] in ('buildings','building_conflicts'):
            # Quantized 1.5 m distant mesh, full fine mesh retained. Deduplicate per material.
            coarse={}
            for color,v in g.items():
                q=np.round(v/1.5)*1.5;area=np.linalg.norm(np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]),axis=1);q=q[area>1e-8];_,i=np.unique(q.reshape(-1,9),axis=0,return_index=True);coarse[color]=q[np.sort(i)]
        w.add(Path(t['path']).stem,t['layer'],t['origin'],g,coarse)
    layers=w.finish();e.need(sum(w.tris.values())==sum(m['triangles'].values()),'R4 fine triangle count changed');meta=dict(id='reference',label='Ngã ba Huế — R4 chuẩn',bbox=m['bbox'],focus=m['focus'],street_camera=m['street_camera'],layers=layers,default_hidden=m['default_hidden'],source='R4 real replay',building_count=m['building_count'],source_triangles=sum(m['triangles'].values()),fine_triangles=sum(w.tris.values()),coarse_triangles=sum(w.coarse.values()),source_attribution=m['source_attribution'],me_nhu_focus=m.get('me_nhu_focus'),under_camera=m.get('under_camera'),neighborhood_camera=m.get('neighborhood_camera'));e.write(Path(out)/'map.json',meta);w.files['map.json']=e.digest(Path(out)/'map.json');e.write(Path(out)/'CHECKSUMS.json',w.files);return meta

def verify(out):
    out=Path(out);files=e.read(out/'CHECKSUMS.json');meta=e.read(out/'map.json');total=0; fine=0; far=0; min_area=float('inf')
    for name,digest in files.items():
        p=(out/name).resolve();e.need(p.is_relative_to(out.resolve()) and p.is_file() and e.digest(p)==digest,'R5 checksum '+name)
        if name.endswith('.glb'):
            data=p.read_bytes();magic,version,size=struct.unpack_from('<4sII',data);e.need(magic==b'glTF' and version==2 and size==len(data),'R5 GLB invalid');n,typ=struct.unpack_from('<I4s',data,12);j=json.loads(data[20:20+n]);e.need(typ==b'JSON' and bool(j['meshes'][0]['primitives']),'R5 empty GLB');total+=1
            blen,btype=struct.unpack_from('<I4s',data,20+n);e.need(btype==b'BIN\0' and 28+n+blen==len(data),'GLB binary size');nt=0
            for primitive in j['meshes'][0]['primitives']:
                acc=j['accessors'][primitive['attributes']['POSITION']];view=j['bufferViews'][acc['bufferView']];q=np.frombuffer(data,dtype='<f4',count=acc['count']*3,offset=28+n+view.get('byteOffset',0)+acc.get('byteOffset',0)).astype(float).reshape(-1,3,3);e.need(np.isfinite(q).all(),'nonfinite position');areas=np.linalg.norm(np.cross(q[:,1]-q[:,0],q[:,2]-q[:,0]),axis=1)*.5;e.need((areas>0).all(),'degenerate GLB triangle');min_area=min(min_area,float(areas.min()));nt+=len(q)
            if name.endswith('_far.glb'):far+=nt
            else:fine+=nt
    def visit(node,base):
        if 'content' in node:
            p=(base/node['content']['uri']).resolve();e.need(p.is_relative_to(out.resolve()) and p.relative_to(out.resolve()).as_posix() in files,'invalid content URI')
        for c in node.get('children',[]):visit(c,base)
    for l in meta['layers'].values():
        p=out/l['uri'];visit(e.read(p)['root'],p.parent)
    e.need(fine==meta['fine_triangles'] and far==meta['coarse_triangles'],'serialized triangle totals');return dict(status='PASS_TILE_INTEGRITY',glb_files=total,files=len(files),fine_triangles=fine,coarse_triangles=far,degenerate_triangles=0,minimum_triangle_area_m2=min_area if total else None)
