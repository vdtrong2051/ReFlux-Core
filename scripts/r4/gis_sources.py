"""Read-only ArcGIS acquisition and spatial matching. No inferred lane widths.
Raw source features remain candidates until provenance/licence and field scope are verified.
"""
import argparse, hashlib, json, math, datetime, urllib.request, urllib.parse, re, unicodedata
from pathlib import Path
from shapely.geometry import shape, LineString, mapping
from shapely.ops import transform
from shapely.strtree import STRtree
from pyproj import Transformer
T = Transformer.from_crs(4326, 32649, always_xy=True).transform
INV = Transformer.from_crs(32649, 4326, always_xy=True).transform
SERVICE='https://xahiem-map-server.fint.vn/arcgis/rest/services/Base_Map_Viet_Nam_34_tinh/MapServer/6'
CITY='https://gisportal.danang.gov.vn/server/rest/services'
MAPS=('m01','m02','m03','m04')
def read(p): return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(p,v):
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf-8')
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def req(b,m):
 if not b: raise ValueError(m)
def fetch(url,params,timeout=20):
 u=url+'?'+urllib.parse.urlencode(params)
 with urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'ReFlux research GIS/1.0'}),timeout=timeout) as r:
  x=json.load(r)
 req('error' not in x,str(x.get('error')));return x

def bbox(graph):
 p=[p for e in graph['edges'].values() for p in e['ll']];return [min(x[0] for x in p),min(x[1] for x in p),max(x[0] for x in p),max(x[1] for x in p)]
def acquire(layer, bounds, out, getter=fetch):
 """Use object IDs, not offsets; fail if server omits any requested feature."""
 out=Path(out);meta=getter(layer,{'f':'json'});write(out/'layer.json',meta)
 req(meta.get('geometryType') in ('esriGeometryPolyline','esriGeometryPolygon'),'not road geometry layer')
 q={'where':'1=1','geometry':','.join(map(str,bounds)),'geometryType':'esriGeometryEnvelope','inSR':4326,'spatialRel':'esriSpatialRelIntersects'}
 idr=getter(layer+'/query',{**q,'returnIdsOnly':'true','f':'json'});ids=idr.get('objectIds');oid=idr.get('objectIdFieldName')
 req(isinstance(ids,list) and len(ids)==len(set(ids)) and oid,'invalid ID response');write(out/'object_ids.json',idr)
 fields=[x['name'] for x in meta.get('fields',[]) if x['type'] not in ('esriFieldTypeGeometry','esriFieldTypeBlob') and not re.search('user|editor',x['name'],re.I)]
 fields=list(dict.fromkeys([oid]+fields));features=[];got=set();size=min(200,int(meta.get('maxRecordCount',200)))
 req(size>0,'invalid server record limit')
 for i in range(0,len(ids),size):
  batch=ids[i:i+size];v=getter(layer+'/query',{'objectIds':','.join(map(str,batch)),'outFields':','.join(fields),'outSR':4326,'returnGeometry':'true','f':'geojson'});req(v.get('type')=='FeatureCollection','not GeoJSON')
  for f in v['features']:
   k=f['properties'].get(oid,f.get('id'));req(k in batch and k not in got,'duplicate or unexpected object ID');req(f.get('geometry') is not None,'missing geometry');got.add(k);features.append(f)
 req(got==set(ids),'incomplete feature inventory');p=out/'source.geojson';write(p,{'type':'FeatureCollection','features':features})
 receipt={'url':layer,'bbox_wgs84':bounds,'count':len(got),'sha256':sha(p),'retrieved_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'geometry_type':meta['geometryType'],'license_status':'UNVERIFIED','evidence_status':'SOURCE_CANDIDATE'};write(out/'receipt.json',receipt);return receipt

def normalize(s):
 s=unicodedata.normalize('NFKD',str(s or '').lower().replace('đ','d'));s=''.join(c for c in s if not unicodedata.combining(c));s=re.sub(r'[^a-z0-9]+',' ',s).strip();return re.sub(r'^duong ','',s)
def line_candidates(graph,fc,maxdist=8.,mincover=.9):
 """Match by geometry + name, never assign a width or claim grade from proximity."""
 fs=[];geoms=[]
 for f in fc['features']:
  g=transform(T,shape(f['geometry']))
  if g.geom_type not in ('LineString','MultiLineString') or g.is_empty or not g.is_valid:continue
  fs.append(f);geoms.append(g)
 tree=STRtree(geoms); rows=[]
 for k,e in graph['edges'].items():
  line=LineString(e['xy']);n=normalize(e.get('name'));cand=[]
  if line.length<=0:continue
  for i in tree.query(line.buffer(maxdist)):
   i=int(i);f=fs[i];p=f['properties'];g=geoms[i];name=normalize(p.get('ten') or p.get('tendaydu'))
   if n and name and name!=n:continue
   cover=line.intersection(g.buffer(maxdist)).length/line.length
   if cover<mincover:continue
   ds=[line.interpolate(t,normalized=True).distance(g) for t in (.1,.3,.5,.7,.9)]
   if max(ds)>maxdist:continue
   cand.append({'object_id':p.get('objectid',f.get('id')),'name':p.get('ten'),'width_raw':p.get('dorong'),'oneway_raw':p.get('sochieuduong'),'structure_raw':p.get('loaiketcau'),'source_date':p.get('ngaycapnhat') or p.get('ngaythunhan'),'coverage':round(cover,5),'mean_distance_m':round(sum(ds)/5,3)})
  rows.append({'edge_id':k,'level':e['level'],'status':'UNIQUE_SPATIAL_CANDIDATE' if len(cand)==1 else 'AMBIGUOUS' if cand else 'UNMATCHED','candidates':cand})
 return rows

def main():
 a=argparse.ArgumentParser();a.add_argument('--graphs',type=Path,required=True);a.add_argument('--out',type=Path,required=True);a.add_argument('--layer',default=SERVICE);x=a.parse_args();report={}
 try:write(x.out/'municipal_catalog.json',fetch(CITY,{'f':'json'}))
 except Exception as e:write(x.out/'municipal_catalog_error.json',{'error':str(e)})
 for m in MAPS:
  d=x.out/m;g=read(x.graphs/m/'source_graph.json');print('GIS',m,flush=True)
  try:
   rec=acquire(x.layer,bbox(g),d);fc=read(d/'source.geojson');rows=line_candidates(g,fc);write(d/'edge_candidates.json',rows)
   rec['unique_candidates']=sum(r['status']=='UNIQUE_SPATIAL_CANDIDATE' for r in rows);rec['edges']=len(g['edges']);report[m]=rec
  except Exception as e:report[m]={'status':'SOURCE_UNAVAILABLE_OR_INCOMPLETE','error':str(e)}
 write(x.out/'GIS_ACQUISITION.json',report);return 0 if all('count' in v for v in report.values()) else 3
if __name__=='__main__':raise SystemExit(main())
