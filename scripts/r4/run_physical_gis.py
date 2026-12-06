"""Resume verified source graph evidence and build GIS candidates/contracts.
No network product activation, no Recovery, no implicit measurements.
"""
import argparse,datetime,hashlib,json,sys,zipfile,tempfile,traceback,os
from pathlib import Path
from physical_contract import build,source_registry,read,write,sha,MAPS
from gis_sources import acquire,bbox,line_candidates,fetch,SERVICE,CITY

def graph_evidence(archive,out):
 """Read only necessary graph files from a checksummed R4 evidence ZIP."""
 with zipfile.ZipFile(archive) as z:
  names=z.namelist();ix=json.loads(z.read('checksums.json'))
  if len(set(names))!=len(names) or set(names)!=set(ix)|{'checksums.json'}:raise ValueError('evidence inventory mismatch')
  for m in MAPS:
   for file in ('source_graph.json','road_cross_sections.json'):
    n=f'{m}/{file}'
    if n not in ix:raise ValueError('missing '+n)
    b=z.read(n)
    if hashlib.sha256(b).hexdigest()!=ix[n]:raise ValueError('evidence checksum mismatch '+n)
    p=out/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
 return out

def find_evidence(phase):
 paths=sorted((phase/'R4'/'Evidence').glob('*.zip'),key=lambda p:p.stat().st_mtime,reverse=True)
 for p in paths:
  try:
   with zipfile.ZipFile(p) as z:
    names=set(z.namelist());ix=json.loads(z.read('checksums.json'))
    if all(f'{m}/source_graph.json' in names and f'{m}/road_cross_sections.json' in names for m in MAPS):return p
  except (OSError,ValueError,KeyError,zipfile.BadZipFile):continue
 raise FileNotFoundError('No existing checksummed R4 acquisition/reconciliation evidence with four source graphs')

def export_gpkg(p,g,rows,source):
 """Real GIS layers for QGIS; preserve the raw observed attributes, never buffer them as truth."""
 import fiona
 from shapely.geometry import shape,mapping
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
 if p.exists():raise ValueError('output already exists')
 idx={r['edge_id']:r for r in rows}
 schema={'geometry':'LineString','properties':{'edge_id':'str','segment':'str','name':'str','level':'int','status':'str','candidates':'str','classes':'str'}}
 with fiona.open(p,'w',driver='GPKG',layer='source_edges',crs='EPSG:4326',schema=schema) as f:
  f.writerecords({'geometry':{'type':'LineString','coordinates':e['ll']},'properties':{'edge_id':k,'segment':e['segment'],'name':e.get('name') or '', 'level':e['level'],'status':idx.get(k,{}).get('status','UNMATCHED'),'candidates':json.dumps(idx.get(k,{}).get('candidates',[]),ensure_ascii=False),'classes':','.join(e['classes'])}} for k,e in g['edges'].items())
 with fiona.open(p,'w',driver='GPKG',layer='source_nodes',crs='EPSG:4326',schema={'geometry':'Point','properties':{'node_id':'str'}}) as f:
  f.writerecords({'geometry':{'type':'Point','coordinates':v},'properties':{'node_id':k}} for k,v in g['nodes'].items())
 if source:
  with fiona.open(p,'w',driver='GPKG',layer='external_gis_candidates',crs='EPSG:4326',schema={'geometry':'Unknown','properties':{'object_id':'str','attributes':'str'}}) as f:
   f.writerecords({'geometry':mapping(shape(x['geometry'])),'properties':{'object_id':str(x['properties'].get('objectid',x.get('id',''))),'attributes':json.dumps(x['properties'],ensure_ascii=False)}} for x in source['features'])
 return p

def main():
 a=argparse.ArgumentParser();a.add_argument('--phase',type=Path,required=True);a.add_argument('--evidence',type=Path);a.add_argument('--reviewed',type=Path);a.add_argument('--inputs',type=Path);a.add_argument('--sumo-home',type=Path);a.add_argument('--r3-evidence',type=Path);a.add_argument('--offline',action='store_true');a.add_argument('--layer',default=SERVICE);x=a.parse_args()
 out=x.phase/'R4'/'Evidence'/('R4A_GIS_'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'));out.mkdir(parents=True);result={'status':'R4A_BLOCKED_PHYSICAL_EVIDENCE_INCOMPLETE','maps':{},'native_networks_compiled':0,'product_loader_installed':False,'acquisition_repeated':False};rc=3
 try:
  archive=x.evidence or find_evidence(x.phase);result['input_evidence']={'path':str(archive),'sha256':sha(archive)};groot=graph_evidence(archive,out/'graphs')
  if not x.offline:
   try:write(out/'municipal_catalog.json',fetch(CITY,{'f':'json'}))
   except Exception as e:write(out/'municipal_catalog_error.json',{'error':str(e)})
  for m in MAPS:
   g=read(groot/m/'source_graph.json');d=out/m;d.mkdir();cache=x.phase/'R4'/'Cache'/'PhysicalGIS'/m;rows=[];source=None
   print('R4 GIS',m,flush=True)
   try:
    # Reuse only a complete byte-verified matching cache; otherwise fetch new source.
    if (cache/'receipt.json').is_file() and (cache/'source.geojson').is_file():
     r=read(cache/'receipt.json');valid=r['url']==x.layer and r['bbox_wgs84']==bbox(g) and r['sha256']==sha(cache/'source.geojson')
    else:valid=False
    if not valid:
     if x.offline:raise FileNotFoundError('No matching GIS cache; offline requested')
     acquire(x.layer,bbox(g),cache)
    r=read(cache/'receipt.json');source=read(cache/'source.geojson');rows=line_candidates(g,source);write(d/'edge_candidates.json',rows);write(d/'GIS_RECEIPT.json',r)
    result['maps'][m]={'source_candidates':r['count'],'unique_candidates':sum(z['status']=='UNIQUE_SPATIAL_CANDIDATE' for z in rows),'status':'CANDIDATE_NOT_PHYSICALLY_ACCEPTED'}
   except Exception as e:result['maps'][m]={'status':'SOURCE_UNAVAILABLE_OR_INCOMPLETE','error':str(e)}
   export_gpkg(d/'physical_workbench.gpkg',g,rows,source);result['maps'][m]['edges']=len(g['edges'])
  if x.reviewed:
   reg=source_registry(x.reviewed);cdir=out/'contracts';cs={}
   for m in MAPS:
    p=groot/m/'source_graph.json';cs[m]=build(read(p),read(x.reviewed/(m+'.json')),reg,sha(p))
   for m,c in cs.items():write(cdir/(m+'.json'),c)
   result['status']='R4A_GIS_CONTRACTS_READY_NATIVE_PENDING';result['contracts_built']=4
   if all((x.inputs,x.sumo_home,x.r3_evidence)):
    from native_stage import compile_all
    from physical_native import native_compile
    result['native_results']=compile_all(groot,cdir,out,x.inputs,x.sumo_home,x.r3_evidence,compiler=native_compile)
    result['native_networks_compiled']=4;result['status']='R4A_NATIVE_CANDIDATE_REVIEW_REQUIRED';rc=4
 except Exception:
  result.update(status='EXECUTION_ERROR',traceback=traceback.format_exc());print(result['traceback'],flush=True);rc=2
 finally:
  result['exit_code']=rc;write(out/'R4A_ACCEPTANCE.json',result)
  files=[p for p in out.rglob('*') if p.is_file()];write(out/'checksums.json',{p.relative_to(out).as_posix():sha(p) for p in files})
  z=out.with_suffix('.zip')
  with zipfile.ZipFile(z,'w',zipfile.ZIP_DEFLATED,compresslevel=5) as f:
   for p in out.rglob('*'):
    if p.is_file():f.write(p,p.relative_to(out).as_posix())
  print('STATUS:',result['status'],'exit',rc,'Evidence:',z,flush=True)
 return rc
if __name__=='__main__':sys.exit(main())
