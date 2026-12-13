"""Read-only postprocessor for Fix03. Original content is never overwritten.
An overview raster is generated from compiled mesh, not remote map imagery.
"""
import hashlib,json,math,struct,time,os,gzip,collections,xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
from pyproj import Transformer
from shapely.geometry import LineString,Point,box
from PIL import Image,ImageDraw
GEO=Transformer.from_crs(4978,4979,always_xy=True)
UTM=Transformer.from_crs(4326,32649,always_xy=True)
LL=Transformer.from_crs(32649,4326,always_xy=True)
CORE=('terrain','green','water','roads','rail','buildings','structures','concept','concept_piers','landmarks')
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def sha(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def write(p,obj):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);t=p.with_name(p.name+'.tmp');t.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8');t.replace(p)
def verified(base,name,digest):
    p=(base/name).resolve()
    if not p.is_relative_to(base.resolve()) or not p.is_file() or sha(p)!=digest:raise ValueError('Baseline checksum mismatch: '+str(p))
    return p

def parse_glb(p):
    data=Path(p).read_bytes();magic,ver,size=struct.unpack_from('<4sII',data)
    if (magic,ver,size)!=(b'glTF',2,len(data)):raise ValueError('Invalid GLB '+str(p))
    n,typ=struct.unpack_from('<I4s',data,12);length,bt=struct.unpack_from('<I4s',data,20+n)
    if typ!=b'JSON' or bt!=b'BIN\0' or 28+n+length!=len(data):raise ValueError('GLB chunk error')
    return json.loads(data[20:20+n]),data[28+n:]
def arr(j,b,i):
    a=j['accessors'][i];v=j['bufferViews'][a['bufferView']]
    if a['componentType']!=5126 or a['type']!='VEC3' or v.get('byteStride',12)!=12:raise ValueError('Unexpected Fix03 accessor')
    return np.frombuffer(b,dtype='<f4',count=a['count']*3,offset=v.get('byteOffset',0)+a.get('byteOffset',0)).reshape(-1,3)
def ecef(p,mat):
    v=p[:,[0,2,1]].astype(float);v[:,1]*=-1;return v@mat[:3,:3].T+mat[:3,3]
def visits(node,mat=None):
    mat=np.eye(4) if mat is None else mat
    if 'transform' in node:mat=mat@np.array(node['transform']).reshape(4,4).T
    if 'content' in node:yield node,mat
    for c in node.get('children',[]):yield from visits(c,mat)
def overview_nodes(node,mat=None):
    mat=np.eye(4) if mat is None else mat
    if 'transform' in node:mat=mat@np.array(node['transform']).reshape(4,4).T
    if 'content' in node:yield node,mat;return
    for c in node.get('children',[]):yield from overview_nodes(c,mat)
def fix_hierarchy(node):
    # A contentless parent cannot serve as a visual LOD. Force traversal at city scale.
    n=0
    if node.get('children') and not node.get('content') and not node.get('contents'):
        node['geometricError']=max(float(node.get('geometricError',0)),1e6);n+=1
    for c in node.get('children',[]):n+=fix_hierarchy(c)
    return n

def rgb(material):
    v=material.get('pbrMetallicRoughness',{}).get('baseColorFactor',[.5,.5,.5,1])[:3]
    return tuple(int(np.clip(255*(12.92*x if x<=.0031308 else 1.055*x**(1/2.4)-.055),0,255)) for x in v)
def preview(base,meta,out,size=1400):
    west,south,east,north=meta['bbox'];aspect=(east-west)*math.cos(math.radians((south+north)/2))/(north-south);w,h=(size,max(1,round(size/aspect))) if aspect>=1 else (max(1,round(size*aspect)),size)
    im=Image.new('RGB',(w,h),'#cbd9e3');draw=ImageDraw.Draw(im);counts=collections.Counter()
    for layer in CORE:
        if layer not in meta['layers'] or layer in meta['default_hidden']:continue
        ts=base/meta['layers'][layer]['uri'];root=read(ts)['root']
        for node,mat in overview_nodes(root):
            file=(ts.parent/node['content']['uri']).resolve()
            if not file.is_relative_to(base.resolve()):raise ValueError('Unsafe content path')
            j,b=parse_glb(file)
            for prim in j['meshes'][0]['primitives']:
                v=arr(j,b,prim['attributes']['POSITION']);world=ecef(v,mat);lon,lat,_=GEO.transform(*world.T);xy=np.stack([(lon-west)/(east-west)*(w-1),(north-lat)/(north-south)*(h-1)],axis=-1).reshape(-1,3,2)
                # Projected wall faces contribute little/no area. Rasterize horizontal silhouettes only.
                q=np.rint(xy).astype(np.int32);a=q[:,1]-q[:,0];c=q[:,2]-q[:,0];area=np.abs(a[:,0].astype('int64')*c[:,1]-a[:,1].astype('int64')*c[:,0]);ok=(q[:,:,0].max(1)>=0)&(q[:,:,0].min(1)<w)&(q[:,:,1].max(1)>=0)&(q[:,:,1].min(1)<h)
                col=rgb(j['materials'][prim['material']]);big=q[ok&(area>0)]
                for poly in big.tolist():draw.polygon([tuple(x) for x in poly],fill=col)
                small=q[ok&(area==0)][:,0,:]
                if len(small) and layer in ('buildings','roads','rail'):draw.point([tuple(x) for x in np.unique(small,axis=0).tolist()],fill=col)
                counts[layer]+=int(ok.sum())
    out=Path(out);out.parent.mkdir(parents=True,exist_ok=True);im.save(out,optimize=True);return dict(width=w,height=h,bytes=out.stat().st_size,projected_triangles=dict(counts),sha256=sha(out))

def encode_glb(j,b):
    raw=json.dumps(j,separators=(',',':')).encode();raw+=b' '*((-len(raw))%4);b=bytes(b)+b'\0'*((-len(b))%4)
    return struct.pack('<4sII',b'glTF',2,28+len(raw)+len(b))+struct.pack('<I4s',len(raw),b'JSON')+raw+struct.pack('<I4s',len(b),b'BIN\0')+b

def texture_glb(src,dst,mat,jpeg,period=8.):
    j,b=parse_glb(src);blob=bytearray(b)
    def append(raw,target=None):
        blob.extend(b'\0'*((-len(blob))%4));view=dict(buffer=0,byteOffset=len(blob),byteLength=len(raw));blob.extend(raw)
        if target:view['target']=target
        j['bufferViews'].append(view);return len(j['bufferViews'])-1
    img=append(jpeg);j['images']=[dict(bufferView=img,mimeType='image/jpeg')];j['samplers']=[dict(wrapS=10497,wrapT=10497,magFilter=9729,minFilter=9987)];j['textures']=[dict(sampler=0,source=0)]
    for p in j['meshes'][0]['primitives']:
        v=arr(j,b,p['attributes']['POSITION']);world=ecef(v,mat);lon,lat,_=GEO.transform(*world.T);x,y=UTM.transform(lon,lat);uv=np.c_[x/period,y/period];uv-=np.floor(uv[0]);uv=np.ascontiguousarray(uv,dtype='<f4');i=append(uv.tobytes(),34962);j['accessors'].append(dict(bufferView=i,componentType=5126,count=len(uv),type='VEC2'));p['attributes']['TEXCOORD_0']=len(j['accessors'])-1
        m=j['materials'][p['material']]['pbrMetallicRoughness'];m['baseColorTexture']={'index':0};m['baseColorFactor']=[1,1,1,1]
    j['buffers'][0]['byteLength']=len(blob);dst=Path(dst);dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(encode_glb(j,blob))
    # Position and normal buffers unchanged; check byte-for-byte before accepting.
    jj,bb=parse_glb(dst)
    for p,q in zip(j['meshes'][0]['primitives'],jj['meshes'][0]['primitives']):
        for attr in ('POSITION','NORMAL'):
            if not np.array_equal(arr(j,b,p['attributes'][attr]),arr(jj,bb,q['attributes'][attr])):raise ValueError('Geometry changed')

def camera_profile(meta,profiles):
    if not profiles:return None
    fx,fy=UTM.transform(*meta['focus']);f=Point(fx,fy);extent=box(*UTM.transform(meta['bbox'][0],meta['bbox'][1]),*UTM.transform(meta['bbox'][2],meta['bbox'][3]));candidates=[]
    for id,p in profiles.items():
        if p.get('role')!='GROUND' or p.get('tags',{}).get('highway') not in ('primary','secondary','tertiary','trunk','residential'):continue
        axis=LineString(p['axis_xy']);L=axis.length
        if L<65:continue
        st=float(np.clip(axis.project(f),20,L-40));a=axis.interpolate(st);b=axis.interpolate(st+35)
        if not extent.buffer(-20).covers(a) or not extent.buffer(-20).covers(b) or a.distance(b)<28:continue
        lon,lat=LL.transform(a.x,a.y);lon2,lat2=LL.transform(b.x,b.y);heading=math.degrees(math.atan2((lon2-lon)*math.cos(math.radians(lat)),lat2-lat));z=float(np.interp(st,p['station_m'],p['z_m']));score=a.distance(f)+(35-a.distance(b))*20+(0 if p['tags']['highway']!='residential' else 100);candidates.append((score,dict(position=[lon,lat,z+2.2],heading_deg=heading,road_id=id)))
    return min(candidates,key=lambda v:v[0])[1] if candidates else None

def geometry_audit(profiles,accept):
    grades=[];landmarks=[]
    for id,p in profiles.items():
        if p.get('role')=='BRIDGE':
            s=np.asarray(p['station_m']);z=np.asarray(p['z_m']);d=np.diff(s);g=np.abs(np.diff(z)[d>1e-6]/d[d>1e-6]);mx=float(g.max()) if len(g) else 0
            if mx>.12:grades.append(dict(road_id=id,max_grade=mx,name=p.get('tags',{}).get('name',''),source_xy=p['source_xy'],affected_cells=[f'{i}_{j}' for i in range(math.floor(min(x[0] for x in p['axis_xy'])/1024),math.floor(max(x[0] for x in p['axis_xy'])/1024)+1) for j in range(math.floor(min(x[1] for x in p['axis_xy'])/1024),math.floor(max(x[1] for x in p['axis_xy'])/1024)+1)]))
        name=p.get('tags',{}).get('name','')
        if name and p.get('role') in ('BRIDGE','TUNNEL'):
            a=LineString(p['axis_xy']);q=a.interpolate(.5,normalized=True);lon,lat=LL.transform(q.x,q.y);z=float(np.interp(a.length*.5,p['station_m'],p['z_m']));landmarks.append(dict(road_id=id,name=name,role=p['role'],position=[lon,lat,z]))
    return dict(status='NO_PROFILES_REFERENCE' if not profiles else 'REVIEW_REQUIRED' if grades or accept.get('tunnel_unresolved') else 'NO_FLAGGED_PROFILE',bridge_grade_over_12pct=sorted(grades,key=lambda x:-x['max_grade']),tunnel_unresolved=accept.get('tunnel_unresolved',[]),named_structures=landmarks,geometry_rebuilt=False)

def overview_mesh(base,meta,out,grid=40):
    """Native far-LOD: geodetic terrain grid textured with mesh-derived plan view.
    This is deliberately a coarse representation, not a building extrusion."""
    from scipy.spatial import cKDTree
    west,south,east,north=meta['bbox'];lons,lats=np.meshgrid(np.linspace(west,east,grid+1),np.linspace(north,south,grid+1));q=np.c_[lons.ravel(),lats.ravel()];samples=[]
    terrain=meta['layers'].get('terrain')
    if terrain:
        ts=base/terrain['uri']
        for node,mat in overview_nodes(read(ts)['root']):
            j,b=parse_glb((ts.parent/node['content']['uri']).resolve())
            for prim in j['meshes'][0]['primitives']:
                v=arr(j,b,prim['attributes']['POSITION']);world=ecef(np.unique(v,axis=0),mat);lon,lat,z=GEO.transform(*world.T);samples.append(np.c_[lon,lat,z])
    if not samples:raise ValueError('No compiled terrain for overview')
    a=np.concatenate(samples);x,y=UTM.transform(a[:,0],a[:,1]);qx,qy=UTM.transform(q[:,0],q[:,1]);tree=cKDTree(np.c_[x,y]);_,idx=tree.query(np.c_[qx,qy]);z=a[idx,2]+.05
    tf=Transformer.from_crs(4979,4978,always_xy=True);world=np.column_stack(tf.transform(q[:,0],q[:,1],z));origin=world.mean(0);loc=world-origin;pos=np.ascontiguousarray(loc[:,[0,2,1]],dtype='<f4');pos[:,2]*=-1
    u,v=np.meshgrid(np.linspace(0,1,grid+1),np.linspace(0,1,grid+1));uv=np.ascontiguousarray(np.c_[u.ravel(),v.ravel()],dtype='<f4');inds=[]
    for y0 in range(grid):
        for x0 in range(grid):
            i=y0*(grid+1)+x0;inds.extend([i,i+grid+1,i+1,i+1,i+grid+1,i+grid+2])
    idx=np.array(inds,dtype='<u4');blob=bytearray();views=[]
    def add(a,target=None):
        blob.extend(b'\0'*((-len(blob))%4));d=dict(buffer=0,byteOffset=len(blob),byteLength=len(a));blob.extend(a)
        if target:d['target']=target
        views.append(d);return len(views)-1
    add(pos.tobytes(),34962);add(uv.tobytes(),34962);add(idx.tobytes(),34963);add((out/'preview.png').read_bytes())
    j=dict(asset=dict(version='2.0',generator='ReFlux R5 Final far LOD'),extensionsUsed=['KHR_materials_unlit'],scene=0,scenes=[dict(nodes=[0])],nodes=[dict(mesh=0)],meshes=[dict(primitives=[dict(attributes=dict(POSITION=0,TEXCOORD_0=1),indices=2,material=0,mode=4)])],materials=[dict(pbrMetallicRoughness=dict(baseColorTexture={'index':0},metallicFactor=0,roughnessFactor=1),extensions={'KHR_materials_unlit':{}},doubleSided=True)],textures=[dict(source=0,sampler=0)],samplers=[dict(wrapS=33071,wrapT=33071,magFilter=9729,minFilter=9729)],images=[dict(bufferView=3,mimeType='image/png')],bufferViews=views,accessors=[dict(bufferView=0,componentType=5126,count=len(pos),type='VEC3',min=pos.min(0).tolist(),max=pos.max(0).tolist()),dict(bufferView=1,componentType=5126,count=len(uv),type='VEC2'),dict(bufferView=2,componentType=5125,count=len(idx),type='SCALAR',min=[int(idx.min())],max=[int(idx.max())])],buffers=[dict(byteLength=len(blob))]);path=out/'content/overview_lod/overview.glb';path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(encode_glb(j,blob));lo=loc.min(0);hi=loc.max(0);center=(lo+hi)/2;h=np.maximum((hi-lo)/2,.02);root=dict(boundingVolume=dict(box=[*center.tolist(),float(h[0]),0,0,0,float(h[1]),0,0,0,float(h[2])]),geometricError=0,transform=[1,0,0,0,0,1,0,0,0,0,1,0,*origin.tolist(),1],content=dict(uri='../content/overview_lod/overview.glb'));ts=out/'tilesets/overview_lod.json';write(ts,dict(asset=dict(version='1.1'),geometricError=0,root=root));return dict(uri='tilesets/overview_lod.json',triangles=len(idx)//3,coarse_triangles=0,tiles=1,near_only=False),{p.relative_to(out).as_posix():sha(p) for p in (path,ts)}

def prepare_map(base,out,textures=None,network=None):
    base=Path(base).resolve();out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True);start=time.perf_counter()
    if out==base or out.is_relative_to(base):raise ValueError('Overlay must be outside baseline')
    files=read(base/'CHECKSUMS.json');meta=read(verified(base,'map.json',files['map.json']));accept=read(base/'R5_MAP_ACCEPTANCE.json');n=0;bytes_read=0
    for name,digest in files.items():
        p=verified(base,name,digest);n+=1;bytes_read+=p.stat().st_size
    new=dict(files);changed=0;texture_count=0;texture_bytes=0;texture_sources={}
    for layer,info in meta['layers'].items():
        name=info['uri'];ts=base/name;j=read(ts);changed+=fix_hierarchy(j['root']);j['geometricError']=j['root']['geometricError'];write(out/name,j);new[name]=sha(out/name)
        if textures and layer in textures:
            import io
            source=Path(textures[layer]);im=Image.open(source).convert('RGB');im.thumbnail((256,256));bio=io.BytesIO();im.save(bio,format='JPEG',quality=84,optimize=True);jpeg=bio.getvalue();texture_sources[layer]=dict(path=str(source),sha256=sha(source),period_m=8 if layer=='roads' else 3)
            for node,mat in visits(j['root']):
                old=(ts.parent/node['content']['uri']).resolve();rel=old.relative_to(base).as_posix();dest=out/rel
                texture_glb(old,dest,mat,jpeg,texture_sources[layer]['period_m']);new[rel]=sha(dest);texture_count+=1;texture_bytes+=dest.stat().st_size
    print('[PREVIEW]',meta['id'],flush=True);pv=preview(base,meta,out/'preview.png');new['preview.png']=pv['sha256'];meta['preview']='preview.png';meta['revision']='R5-Finalization';lod,hashes=overview_mesh(base,meta,out);meta['layers']['overview_lod']=lod;new.update(hashes);profiles=read(base/'road_profiles.json') if (base/'road_profiles.json').is_file() else {}
    cam=camera_profile(meta,profiles)
    if cam:meta['street_camera']=cam
    # Keep reference camera unless a source-backed replacement exists.
    audit=geometry_audit(profiles,accept);named={}
    for x in audit['named_structures']:
        lon,lat,_=x['position'];w,s,e,n=meta['bbox']
        if w<=lon<=e and s<=lat<=n:named.setdefault(x['name'],x)
    meta['named_landmarks']=list(named.values());write(out/'map.json',meta);new['map.json']=sha(out/'map.json');write(out/'BASELINE.json',dict(root=str(base),checksums_sha256=sha(base/'CHECKSUMS.json')));write(out/'CHECKSUMS.json',new)
    write(out/'R5_FINAL_GEOMETRY.json',audit)
    binding={'status':'NETWORK_NOT_SUPPLIED','mapped':0}
    if network and profiles:
        from .r5_final_binding import finalize_binding
        try:binding=finalize_binding(network,profiles,out)
        except Exception as exc:
            import traceback
            (out/'BINDING_ERROR.log').write_text(traceback.format_exc(),encoding='utf-8');binding=dict(status='BINDING_FAILED',mapped=0,error=str(exc))
    report=dict(status='OVERLAY_READY',map=meta['id'],baseline_verified_files=n,baseline_bytes=bytes_read,baseline_unchanged=True,contentless_nodes_fixed=changed,preview=pv,overview_triangles=lod['triangles'],texture_tiles=texture_count,texture_overlay_bytes=texture_bytes,texture_sources=texture_sources,camera=cam,geometry=dict(status=audit['status'],flagged_bridges=len(audit['bridge_grade_over_12pct']),unresolved_tunnels=len(audit['tunnel_unresolved']),named_structures=len(audit['named_structures'])),binding=binding,seconds=time.perf_counter()-start)
    write(out/'R5_FINAL_MAP.json',report);return report

# Read-only map network discovery: never guess between equally ranked versions.
def discover_networks(roots,profiles_by_map):
    candidates={mid:[] for mid in profiles_by_map};seen=set();skip={'node_modules','.git','.venv','venv','content','tilesets','reference','freshmap','backup','source','fused','cache','tools'}
    for root in roots:
        if not Path(root).is_dir():continue
        for d,dirs,files in os.walk(root):
            dirs[:]=[x for x in dirs if x.lower() not in skip and not x.startswith('Run-')]
            for f in files:
                if not f.lower().endswith(('.net.xml','.net.xml.gz')):continue
                p=(Path(d)/f).resolve()
                if p in seen:continue
                seen.add(p);s=str(p).lower().replace('\\','/');import re
                matches=[mid for mid in candidates if re.search(r'(?<![a-z0-9])'+mid+r'(?![a-z0-9])',s)]
                if len(matches)!=1:continue
                mid=matches[0];candidates[mid].append(str(p))
    # Prefer exact canonical package names only if unique; otherwise explicit review.
    selected={};report={}
    for mid,paths in candidates.items():
        groups={}
        for p in paths:groups.setdefault(sha(p),[]).append(p)
        if len(groups)==1:
            selected[mid]=sorted(next(iter(groups.values())),key=lambda p:(len(p),p))[0]
        report[mid]=dict(status='UNIQUE' if mid in selected else 'AMBIGUOUS' if paths else 'MISSING',candidates=sorted(paths),distinct_hashes=len(groups))
    return selected,report
