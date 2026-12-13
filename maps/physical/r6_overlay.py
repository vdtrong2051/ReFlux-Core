"""Copy-on-write R6 overlay and selective GLB-cell replacement.
No change to baseline files. Rebuild affected cells through the original compiler.
"""
import copy, os, shutil, io, math, collections
from pathlib import Path
import numpy as np
from PIL import Image
from . import r5_final as f
from . import r5_tiles as tiles

def link(src,dst):
    src,dst=Path(src),Path(dst);dst.parent.mkdir(parents=True,exist_ok=True)
    if dst.exists():dst.unlink()
    # Same E: NTFS volume expected. Do not copy gigabytes silently.
    os.link(src,dst)

def root_box(node):
    v=np.asarray(node['boundingVolume']['box']);c=v[:3];h=np.abs(v[3:].reshape(3,3)).sum(axis=0);return c-h,c+h

def replace_overview_metadata(path):
    p=Path(path);j=f.read(p);r=j['root'];before=(j.get('geometricError'),r.get('geometricError'),r.get('refine'))
    # Tileset error drives visibility of the root; a leaf may have zero error.
    j['geometricError']=max(1_000_000.,float(j.get('geometricError',0)));r['refine']='REPLACE';r['geometricError']=0
    f.write(p,j);return dict(before=list(before),after=[j['geometricError'],r['geometricError'],r['refine']])

def verify_overview(out,meta):
    p=Path(out)/meta['layers']['overview_lod']['uri'];j=f.read(p);r=j['root'];path=(p.parent/r['content']['uri']).resolve();g,b=f.parse_glb(path);prim=g['meshes'][0]['primitives'][0];a=f.arr(g,b,prim['attributes']['POSITION']);xyz=a[:,[0,2,1]].astype(float);xyz[:,1]*=-1;lo,hi=root_box(r)
    if not np.isfinite(xyz).all() or np.any(xyz<lo-.1) or np.any(xyz>hi+.1):raise ValueError('Overview content outside local bounding volume')
    idx=g['accessors'][prim['indices']];v=g['bufferViews'][idx['bufferView']];n=np.frombuffer(b,dtype='<u4',count=idx['count'],offset=v.get('byteOffset',0)+idx.get('byteOffset',0));
    if int(n.max())>=len(a):raise ValueError('Overview GLB invalid indices')
    tri=a[n.reshape(-1,3)];area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)
    if not (area>0).all():raise ValueError('Overview degenerate triangles')
    if j['geometricError']<=0 or r.get('refine')!='REPLACE':raise ValueError('Overview traversal metadata invalid')
    return dict(triangles=len(tri),bytes=path.stat().st_size,bounds_valid=True,sha256=f.sha(path),status='PASS_OFFLINE_GEOMETRY_NOT_BROWSER')

def copy_overlay(final,out):
    final,out=Path(final),Path(out);baseline=f.read(final/'BASELINE.json');base=Path(baseline['root']);
    if f.sha(base/'CHECKSUMS.json')!=baseline['checksums_sha256']:raise ValueError('R5 baseline manifest changed')
    manifest=f.read(final/'CHECKSUMS.json');out.mkdir(parents=True,exist_ok=False);actual=0
    for rel,digest in manifest.items():
        if rel not in ('map.json','preview.png') and not rel.startswith(('content/','tilesets/')):continue
        src=final/rel if (final/rel).is_file() else base/rel
        if not src.is_file() or not src.resolve().is_relative_to((final if (final/rel).is_file() else base).resolve()):raise ValueError('Missing overlay asset '+rel)
        if f.sha(src)!=digest:raise ValueError('Overlay content hash mismatch '+rel)
        link(src,out/rel);actual+=1
    meta=f.read(out/'map.json');return base,meta,{k:v for k,v in manifest.items() if (out/k).is_file()},actual

def count_glb(path):
    j,b=f.parse_glb(path);n=0
    for prim in j['meshes'][0]['primitives']:
        a=j['accessors'][prim.get('indices',prim['attributes']['POSITION'])];n+=a['count']//3
    return n

def prune(node,keys,removed):
    if 'content' in node:
        uri=node['content']['uri'];stem=Path(uri).stem.removesuffix('_far')
        if stem in keys:
            for n,_ in f.visits(node):removed.append(n['content']['uri'])
            return None
    n=copy.deepcopy(node)
    if 'children' in n:
        n['children']=[v for c in n['children'] if (v:=prune(c,keys,removed)) is not None]
        if not n['children']:
            n.pop('children')
            if 'content' not in n:return None
    return n

def merge_cells(out,meta,manifest,patch,keys,textures):
    """Prune selected cell subtrees and install matching raw rebuilt subtrees.
    Both old and new root boxes are ECEF, root transforms are forbidden here.
    """
    out,patch=Path(out),Path(patch);pm=f.read(patch/'map.json');keys=set(keys);audit={}
    for layer in sorted(set(meta['layers'])|set(pm['layers'])):
        if layer=='overview_lod':continue
        old=meta['layers'].get(layer);new=pm['layers'].get(layer);name=(old or new)['uri'];target=out/name;removed=[];oldtree=f.read(target) if old else None;newtree=f.read(patch/new['uri']) if new else None
        if oldtree and 'transform' in oldtree['root'] or newtree and 'transform' in newtree['root']:raise ValueError('Unexpected transformed map root')
        oldroot=prune(oldtree['root'],keys,removed) if oldtree else None
        if not removed and not newtree:continue
        fine=int(old['triangles']) if old else 0;coarse=int(old['coarse_triangles']) if old else 0;removed_fine=0;new_fine=0
        for uri in set(removed):
            p=(target.parent/uri).resolve();rel=p.relative_to(out.resolve()).as_posix();n=count_glb(p)
            if p.stem.endswith('_far'):coarse-=n
            else:fine-=n;removed_fine+=1
            p.unlink();manifest.pop(rel,None)
        roots=[]
        if oldroot:roots.append(oldroot)
        if newtree:
            root=newtree['root'];roots.append(root)
            jpeg=None
            if layer in textures:
                im=Image.open(textures[layer]).convert('RGB');im.thumbnail((256,256));buf=io.BytesIO();im.save(buf,format='JPEG',quality=84,optimize=True);jpeg=buf.getvalue()
            for n,mat in f.visits(root):
                source=(patch/new['uri']).parent/n['content']['uri'];source=source.resolve();rel=source.relative_to(patch.resolve()).as_posix();dest=out/rel
                if dest.exists():raise ValueError('Cell merge did not remove original '+rel)
                if jpeg:f.texture_glb(source,dest,mat,jpeg,8 if layer=='roads' else 3)
                else:link(source,dest)
                manifest[rel]=f.sha(dest);k=count_glb(dest)
                if source.stem.endswith('_far'):coarse+=k
                else:fine+=k;new_fine+=1
        if not roots:
            if target.exists():target.unlink()
            meta['layers'].pop(layer,None);manifest.pop(name,None);continue
        bounds=[root_box(r) for r in roots];lo=np.min([x[0] for x in bounds],0);hi=np.max([x[1] for x in bounds],0);root=dict(boundingVolume=tiles.bv(lo,hi),geometricError=1e6,refine='REPLACE',children=roots)
        f.fix_hierarchy(root);f.write(target,dict(asset=dict(version='1.1'),geometricError=1e6,root=root));manifest[name]=f.sha(target)
        meta['layers'][layer]=dict(uri=name,triangles=fine,coarse_triangles=coarse,tiles=(old['tiles'] if old else 0)-removed_fine+new_fine,near_only=(old or new)['near_only']);audit[layer]=dict(removed_files=len(set(removed)),added_fine=new_fine,fine_triangles=fine,coarse_triangles=coarse)
        if fine<0 or coarse<0:raise ValueError('Negative merged triangle count')
    return audit

def refresh_overview(out,meta,manifest,geometry_changed=False):
    out=Path(out)
    if geometry_changed:
        # Atomic COW: never write into a shared hardlink.
        (out/'preview.png').unlink(missing_ok=True);f.preview(out,meta,out/'preview.png');manifest['preview.png']=f.sha(out/'preview.png')
        (out/'content/overview_lod/overview.glb').unlink(missing_ok=True);lod,hashes=f.overview_mesh(out,meta,out);meta['layers']['overview_lod']=lod;manifest.update(hashes)
    path=out/meta['layers']['overview_lod']['uri'];change=replace_overview_metadata(path);manifest[path.relative_to(out).as_posix()]=f.sha(path);return dict(metadata=change,**verify_overview(out,meta))
