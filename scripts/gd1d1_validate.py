"""Runtime-free validation of D1 visual packages; no GIS dependencies in B09."""
import argparse,hashlib,json,math,re,struct,sys,zlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
MAPS={'m01':'dn-urban-arterial','m02':'dn-hoaxuan-construction','m03':'dn-hanriver-event','m04':'dn-tuyloan-incident'}
LAYERS={'ground','water','buildings','greenery','infrastructure'}
def req(x,msg):
    if not x:raise ValueError(msg)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def write(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def identities(repo=ROOT):
    sys.path[:0]=[str(repo),str(repo/'apps/urban-simulator/backend'),str(repo/'scripts')]
    from geometry_pipeline.map_packages import extend_catalog
    cat=extend_catalog({});return {k:dict(map_id=cat[k][1].map.map_id,revision=cat[k][1].map.revision,map_hash=cat[k][1].map.content_hash(),geometry_hash=cat[k][1].geometry_hash(),network_sha256=cat[k][1].raw_sha256) for k in MAPS}
def validate_tile(path,row):
    with path.open('rb') as f:
        f.seek(row.get('offset',0));raw=f.read(row.get('size',path.stat().st_size))
    req(len(raw)>8 and raw[:4]==b'D1Z1','tile header '+path.name);n=struct.unpack_from('<I',raw,4)[0];req(n==row['vertices'] and 0<n<=1200000 and n%3==0,'tile vertex count');req(hashlib.sha256(raw).hexdigest()==row['sha256'],'tile hash');obj=zlib.decompressobj();b=obj.decompress(raw[8:],n*24+1);req(len(b)==n*24 and obj.eof and not obj.unused_data and not obj.unconsumed_tail,'tile payload size')
    # Check finite vertices and RGB without constructing a large tuple.
    for v in struct.iter_unpack('<6f',b):req(all(math.isfinite(x) for x in v) and all(0<=x<=1 for x in v[3:]),'invalid mesh vertex')
    return n

def validate_map(folder,identity,deep=True):
    m=read(folder/'manifest.json');req(m['schema_version']==1 and all(m[k]==v for k,v in identity.items()),'visual identity differs');req(m['terrain_clearance_violations']==0,'terrain intersects road clearance');req(m['counts']['buildings']>0,'building coverage empty');req(m['tile_count']==len(m['tiles']) and 0<len(m['tiles'])<=3000,'tile count');req({t['level'] for t in m['tiles']}=={'detail','overview'},'missing LOD');ids=set();ranges=[];verts=0;layers=set();pack=folder/'tiles.d1pack';req(pack.is_file() and not pack.is_symlink(),'missing visual pack')
    allowed={'tiles.d1pack','building_conflicts.json'} if identity['revision']=='r4' else {'tiles.d1pack'}
    req('tiles.d1pack' in m['files'] and set(m['files'])<=allowed,'visual file inventory')
    for name,h in m['files'].items():
        file=folder/name;req(file.is_file() and not file.is_symlink() and sha(file)==h,'visual file hash '+name)
    req({p.name for p in folder.iterdir() if p.is_file()}==set(m['files'])|{'manifest.json'},'unexpected package file')
    if 'building_conflicts.json' in m['files']:
        conflicts=read(folder/'building_conflicts.json');req(isinstance(conflicts,list) and len(conflicts)==m['building_conflict_count'],'building conflict ledger count')
    for t in m['tiles']:
        req(t['id'] not in ids and t['level'] in ('overview','detail'),'duplicate tile');ids.add(t['id']);req(t['size']==(512 if t['level']=='detail' else 2048),'tile spacing');req(len(t['trees'])<=90,'tree budget')
        for row in t['meshes']:
            req(row['file']=='tiles.d1pack' and row['layer'] in LAYERS,'tile inventory');req(type(row['offset']) is int and type(row['size']) is int and row['offset']>=0 and row['size']>8,'tile range');ranges.append((row['offset'],row['offset']+row['size']));layers.add(row['layer']);verts+=validate_tile(pack,row) if deep else row['vertices']
    cursor=0
    for start,end in sorted(ranges):req(start==cursor and end>start,'pack gaps or overlap');cursor=end
    req(cursor==pack.stat().st_size,'pack size differs');req({'ground','buildings','infrastructure'}<=layers,'required visual layers missing')
    if identity['map_id'] in ('dn-hanriver-event','dn-hoaxuan-construction'):req(m['counts'].get('water_polygons',0)>0 and 'water' in layers,'water coverage missing')
    return {'identity':identity,'vertices':verts,'tiles':len(ids),'mesh_records':len(ranges),'counts':m['counts'],'height_sources':m['height_sources'],'terrain_status':m['terrain_status'],'dem_coverage':m['dem_coverage'],'focus':m['focus'],'source_pbf_sha256':m['source_pbf_sha256'],'bytes':pack.stat().st_size}

def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,default=ROOT);p.add_argument('--identities',type=Path);p.add_argument('--visual',type=Path);p.add_argument('--output',type=Path);a=p.parse_args();ids=identities(a.repo)
    if a.identities:write(a.identities,ids)
    if a.visual:
        result={k:validate_map(a.visual/mid/'r4' if ids[k]['revision']=='r4' else a.visual/mid,ids[k]) for k,mid in MAPS.items()};req(len({r['source_pbf_sha256'] for r in result.values()})==1,'inconsistent GIS snapshot');write(a.output,result);print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
