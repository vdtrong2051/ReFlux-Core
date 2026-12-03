"""Verify the GD1 runtime inventory offline, without Git/network or tool installation."""
import argparse, hashlib, json
from pathlib import Path, PurePosixPath
ROOT=Path(__file__).resolve().parents[1]
TEXT={'.py','.ts','.tsx','.js','.mjs','.css','.html','.md','.json','.xml','.yml','.yaml','.txt','.ps1','.gd','.godot','.tscn','.tres','.gdshader','.cfg','.sumocfg','.svg','.ini','.csv','.gitattributes','.gitignore','.geojson','.osm'}
def sha(b):return hashlib.sha256(b).hexdigest()
def verify(root,manifest):
    root=root.resolve();errors=[];rows=manifest['runtime_files'];seen=set()
    if manifest['schema_version']!=1 or not rows:raise ValueError('invalid release manifest')
    for row in rows:
        k=row['path'];rel=PurePosixPath(k)
        if rel.is_absolute() or '..' in rel.parts or '\\' in k or ':' in k or k in seen:raise ValueError('invalid inventory path '+k)
        seen.add(k);p=root/k
        if not p.resolve().is_relative_to(root) or p.is_symlink() or not p.is_file():errors.append(k+' missing/unsafe');continue
        b=p.read_bytes();h=sha(b)
        if h!=row['sha256'] and ((p.suffix.lower() not in TEXT and p.name not in TEXT) or sha(b.replace(b'\r\n',b'\n'))!=row.get('lf_sha256',row['sha256'])):errors.append(k+' digest mismatch')
    return {'status':'PASS' if not errors else 'FAIL','files':len(rows),'errors':errors,'baseline':manifest['baseline_commit'],'scope':'byte inventory only; does not replace doctor/native acceptance'}
def main():
    a=argparse.ArgumentParser();a.add_argument('--root',type=Path,default=ROOT);b=a.parse_args();manifest=json.loads((b.root/'docs/development/GD1_RELEASE_MANIFEST.json').read_text(encoding='utf-8'));r=verify(b.root,manifest);print(json.dumps(r,ensure_ascii=False,indent=2));return int(r['status']!='PASS')
if __name__=='__main__':raise SystemExit(main())
