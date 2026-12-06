"""Reconcile verified R4 evidence; reported and inferred dimensions stay separate."""
import json, collections, hashlib, zipfile, math
from pathlib import Path
import networkx as nx
from shapely.geometry import LineString, Point, mapping
from shapely.ops import transform
from shapely.strtree import STRtree
from reconcile import norm, width, numeric, INV, T
MAPS=('m01','m02','m03','m04')
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(p,v):Path(p).parent.mkdir(parents=True,exist_ok=True);Path(p).write_text(json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf8')
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def extract(zpath,dst):
 with zipfile.ZipFile(zpath) as z:
  ix=json.loads(z.read('checksums.json'));assert set(ix)|{'checksums.json'}==set(z.namelist()) and len(set(z.namelist()))==len(z.namelist()),'evidence inventory mismatch'
  for n,h in ix.items():
   p=(dst/n).resolve();assert p.is_relative_to(dst.resolve()),'unsafe archive path';b=z.read(n);assert hashlib.sha256(b).hexdigest()==h,'bad checksum '+n;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
 return len(ix)
def name(s):
 n=norm(s);return {'cau tran thi ly':'tran thi ly','cau vuot nga ba hue':'nga ba hue'}.get(n,n)
def integer(v):
 v=numeric(v);return int(v) if v and v==int(v) else None
def lanes(row):
 direct=[];hyp=[]
 for o in row['fresh_osm_evidence']:
  t=o['tags'];d=o['direction'];other='backward' if d=='forward' else 'forward';total=integer(t.get('lanes'));opp=integer(t.get('lanes:'+other));mid=integer(t.get('lanes:both_ways'))
  if o.get('count'):direct.append((o['count'],o['way'],'REPORTED_DIRECTION_OR_ONEWAY_TOTAL'))
  elif t.get('oneway') in ('yes','true','1','-1'):continue
  elif total and opp is not None and total>opp+(mid or 0):hyp.append((total-opp-(mid or 0),o['way'],'TOTAL_MINUS_OPPOSITE_CENTER_UNKNOWN' if mid is None else 'TOTAL_MINUS_OPPOSITE_AND_CENTER'))
  elif total and (total-(mid or 0))%2==0 and total>(mid or 0):hyp.append(((total-(mid or 0))//2,o['way'],'SYMMETRIC_ALLOCATION_HYPOTHESIS'))
 a={x[0] for x in direct};b={x[0] for x in hyp};return (next(iter(a)) if len(a)==1 else None,next(iter(b)) if not a and len(b)==1 else None,direct,hyp,len(a)>1)
class Geometry:
 def __init__(self,g):
  self.E=g['edges'];self.keys=list(self.E);self.lines={k:LineString(e['xy']) for k,e in self.E.items()};self.nodes={k:Point(T(*p)) for k,p in g['nodes'].items()};self.tree=STRtree([self.lines[k] for k in self.keys]);self.byname=collections.defaultdict(list);self.inc=collections.defaultdict(list);self.graphs={};self.pairs={};self.anchor_cache={}
  for k,e in self.E.items():
   self.byname[name(e['name'])].append(k)
   for p in (e['from'],e['to']):self.inc[p].append(k)
 def graph(self,n):
  if n not in self.graphs:
   G=nx.DiGraph()
   for k in self.byname[n]:
    e=self.E[k];u,v=e['from'],e['to'];d=self.lines[k].length
    if d<=0:continue
    if G.has_edge(u,v):G[u][v]['ambiguous']=True
    else:G.add_edge(u,v,weight=d,key=k,ambiguous=False)
   self.graphs[n]=G
  return self.graphs[n]
 def anchors(self,n,label,G):
  a=name(label);cache=(n,a)
  if cache in self.anchor_cache:return self.anchor_cache[cache]
  out={};self.anchor_cache[cache]=out
  if not a or a==n:return out
  bridge=a in ('dau cau','cuoi cau')
  if not bridge and a not in self.byname:return out
  for p in G:
   es=[self.E[k] for k in self.inc[p] if name(self.E[k]['name'])==n];levels={e['level'] for e in es}
   if bridge:
    if any('is_bridge' in e['flags'] for e in es) and any('is_bridge' not in e['flags'] for e in es):out[p]=('BRIDGE_TRANSITION',0.)
    continue
   if any(name(self.E[k]['name'])==a and self.E[k]['level'] in levels for k in self.inc[p]):out[p]=('NAMED_CONNECTOR',0.);continue
   pt=self.nodes[p];ds=[pt.distance(self.lines[self.keys[int(i)]]) for i in self.tree.query(pt.buffer(20)) if name(self.E[self.keys[int(i)]]['name'])==a and self.E[self.keys[int(i)]]['level'] in levels]
   if ds and min(ds)<=20:out[p]=('NEAR_NAMED_CROSSING_CANDIDATE',round(min(ds),3))
  return out
 def paths(self,r):
  n=name(r['name']);G=self.graph(n);length=numeric(r.get('length_km_raw'))
  if not length or not width(r.get('carriageway_width_m_raw')) or not G:return []
  length*=1000;aa=self.anchors(n,r['start'],G);bb=self.anchors(n,r['end'],G);out={}
  for direction,starts,ends in ((1,aa,bb),(-1,bb,aa)):
   for u,anchor in starts.items():
    ds,ps=nx.single_source_dijkstra(G,u,cutoff=length+max(25,length*.2),weight='weight')
    for v in ends.keys()&ds.keys():
     d=ds[v];p=ps[v]
     if u==v or abs(d-length)>max(25,length*.2) or any(G[x][y]['ambiguous'] for x,y in zip(p,p[1:])):continue
     ks=tuple(G[x][y]['key'] for x,y in zip(p,p[1:]));axis=frozenset((self.E[k]['segment'],round(self.E[k]['a'],8),round(self.E[k]['b'],8)) for k in ks);score=(abs(d-length)+anchor[1]+ends[v][1])/length
     rec={'keys':ks,'score':score,'length_m':d,'endpoints':[u,v],'anchors':[anchor,ends[v]],'direction':direction}
     if axis not in out or score<out[axis]['score']:out[axis]=rec
  return sorted(out.values(),key=lambda v:v['score'])
 def opposite(self,k):
  if k in self.pairs:return self.pairs[k]
  e=self.E[k];l=self.lines[k];n=name(e['name']);out=[]
  if n and l.length>.1:
   pts=[l.interpolate(f,normalized=True) for f in (.2,.5,.8)]
   for j in self.tree.query(l.buffer(45)):
    q=self.keys[int(j)];v=self.E[q];w=self.lines[q]
    if q==k or e['segment']==v['segment'] or v['level']!=e['level'] or name(v['name'])!=n or v['class']!=e['class'] or w.length<=.1:continue
    if ('is_bridge' in e['flags'])!=('is_bridge' in v['flags']) or ('is_tunnel' in e['flags'])!=('is_tunnel' in v['flags']):continue
    d=[p.distance(w) for p in pts];a,b=w.project(pts[0]),w.project(pts[-1])
    if max(d)>45 or min(d)<.5 or a-b<l.length*.25:continue
    out.append({'edge':q,'offset_m':round(sum(d)/len(d),3)})
  self.pairs[k]=sorted(out,key=lambda x:x['offset_m']);return self.pairs[k]
def dimensions(row,authority,paired):
 same=row['same_axis_direction_ids'];out=[]
 for a in authority:
  dim=a.get('width')
  if not dim:continue
  parts=dim['parts_m'];v=dim['total_m'];base={'record_no':a['record_no'],'source_url':a.get('source_url'),'evidence_status':a['status'],'sidewalk':a.get('sidewalk'),'formation':a.get('formation')}
  equal=parts and len(parts)==2 and parts[0]==parts[1]
  if len(same)==2:out.append(dict(base,scope='SHARED_AXIS_SPLIT_TOTAL' if parts else 'SHARED_AXIS_TOTAL',width_m=v,directional_width_m=parts[0] if equal else None))
  elif paired:
   out.append(dict(base,scope='DIVIDED_PAIR_PART' if equal else 'DIVIDED_CORRIDOR_TOTAL_NOT_PER_DIRECTION',width_m=v,directional_width_m=parts[0] if equal else None,parallel_candidates=paired[:3]))
  elif not parts and any(o['oneway'] in ('yes','1','true','-1') for o in row['fresh_osm_evidence']):out.append(dict(base,scope='SINGLE_ONEWAY_CARRIAGEWAY_CANDIDATE',width_m=v,directional_width_m=v))
 for o in row['fresh_osm_evidence']:
  dim=o.get('width')
  if dim and not dim['parts_m']:
   direct=len(same)==1 and o['oneway'] in ('yes','1','true','-1');out.append({'scope':'OSM_ONEWAY_WIDTH' if direct else 'OSM_ROAD_WIDTH','width_m':dim['total_m'],'directional_width_m':dim['total_m'] if direct else None,'way':o['way'],'evidence_status':'SAME_LINEAGE_REPORTED'})
 return out
def published_components(row):
 n=norm(row['name']);flags=row['flags'];lev=row['level'];docs=[]
 if n=='cau tran thi ly' and 'is_bridge' in flags:
  docs.append({'scope':'BRIDGE_DESIGN_CROSS_SECTION','deck_total_m':34.5,'carriageway_total_m':22.5,'directional_width_m':11.25,'lane_count_per_direction':3,'lane_widths_m':[3.75]*3,'median_m':5.,'sidewalk_each_m':3.5,'source_urls':['https://cttdt.danangportal.gov.vn/vi/web/dng/w/cau-tran-thi-ly-i','https://scholar.dlu.edu.vn/thuvienso/bitstream/DLU123456789/188874/1/CVv287V73S52022588.pdf#page=5'],'status':'DESIGN_SOURCE_NOT_CURRENT_SURVEY'})
 if n=='cau vuot duong 2 thang 9' and 'is_bridge' in flags:
  docs.append({'scope':'OVERPASS_DESIGN','deck_total_m':14.,'lanes_total':4,'source_urls':['https://nhandan.vn/thong-xe-cau-vuot-nut-giao-thong-phia-tay-cau-tran-thi-ly-post655087.html'],'status':'DESIGN_SOURCE_CHECK_CURRENT_LANES'})
 if n=='nguyen huu tho' and lev==0 and not flags:
  docs.append({'scope':'REPORTED_TYPICAL_CORRIDOR_SECTION_NOT_LOCATED','carriageway_total_m':21.,'directional_width_m':10.5,'median_m':3.,'sidewalk_each_m':5.,'source_urls':['https://doanhnghiepvn.vn/tin-tuc/da-nang-cai-tao-dieu-chinh-to-chuc-giao-thong-tuyen-duong-huyet-mach-de-giam-un-tac/20210728082926499'],'status':'CORRIDOR_REFERENCE_NOT_ASSIGNED_TO_EDGE'})
 return docs

def process(src,out):
 rows=read(src/'authority_acquired.json');summ={};all_audit={}
 for m in MAPS:
  print('RECONCILE '+m,flush=True);d=src/m;g=read(d/'source_graph.json');model=read(d/'road_cross_sections.json');geo=Geometry(g);extra=collections.defaultdict(list);paths=[]
  for r in rows:
   n=name(r['name'])
   if not n or n not in geo.byname:continue
   pp=geo.paths(r)
   if not pp:continue
   # Exact/near endpoints may yield alternatives. No arbitrary best-path selection.
   selected=pp if len(pp)==1 else []
   if len(pp)==2:
    a,b=pp;bs=set(b['keys']);aas=set(a['keys']);la=sum(geo.lines[k].length for k in aas if any(x['edge'] in bs for x in geo.opposite(k)));lb=sum(geo.lines[k].length for k in bs if any(x['edge'] in aas for x in geo.opposite(k)))
    if a['direction']!=b['direction'] and la>=a['length_m']*.6 and lb>=b['length_m']*.6:selected=pp
   paths.append({'record_no':r['record_no'],'name':r['name'],'candidates':pp,'assignment':'UNIQUE_OR_PAIRED_CANDIDATE' if selected else 'AMBIGUOUS_NO_ASSIGNMENT'})
   for p in selected:
    a={'record_no':r['record_no'],'name':r['name'],'width':width(r.get('carriageway_width_m_raw')),'sidewalk':width(r.get('sidewalk_raw')),'formation':width(r.get('formation_width_m_raw')),'source_url':r.get('source_url'),'status':'SPATIAL_ENDPOINT_LENGTH_CANDIDATE','anchors':p['anchors'],'matched_length_m':p['length_m']}
    for k in p['keys']:
     for q in model[k]['same_axis_direction_ids']:extra[q].append(a)
  stats=collections.Counter();corr=collections.defaultdict(collections.Counter);polys=[];seen=set()
  for k,row in model.items():
   reported,hyp,dr,hr,lconf=lanes(row);a={str(x['record_no']):x for x in row['authority_evidence']+extra[k]};ww=dimensions(row,list(a.values()),geo.opposite(k) if a and len(row['same_axis_direction_ids'])==1 else []);base=row['carriageway_width_total_m_candidate'];dw={x['directional_width_m'] for x in ww if x['directional_width_m'] is not None};tw={x['width_m'] for x in ww};conflict=len(dw)>1 or len(tw)>1 or row['width_conflict'];directional=next(iter(dw)) if len(dw)==1 and not conflict else None;total=next(iter(tw)) if len(tw)==1 and not conflict else (base if not conflict and not tw else None)
   pub=published_components(row);row['published_cross_section_evidence']=pub;doc=row.get('structure_component_evidence');dc=doc.get('reported_lanes_per_direction') if doc else None
   if dc and reported and dc!=reported:lconf=True;reported=None
   elif dc and not lconf:reported=dc
   if lconf:reported=None
   for p in pub:
    if p['scope']=='BRIDGE_DESIGN_CROSS_SECTION' and reported==p['lane_count_per_direction'] and not conflict:
     if directional is not None and abs(directional-p['directional_width_m'])>1e-6:conflict=True;directional=None
     elif total is not None and abs(total-p['carriageway_total_m'])>1e-6:conflict=True;directional=None
     else:
      directional=p['directional_width_m'];total=p['carriageway_total_m'];row['design_lane_widths_m']=p['lane_widths_m']
    elif p['scope']=='OVERPASS_DESIGN' and reported is not None and reported*2!=p['lanes_total']:
     row['published_design_lane_count_conflict']=True
   if directional and row['lane_widths_m'] and sum(row['lane_widths_m'])>directional+1e-6:conflict=True;directional=None
   row.update(authority_spatial_candidates=extra[k],width_scope_candidates=ww,reported_lane_count=reported,lane_count_hypothesis=hyp,lane_count_reported_evidence=dr,lane_count_hypothesis_evidence=hr,directional_carriageway_width_m_candidate=directional,road_total_width_m_candidate=total,dimension_conflict=conflict,lane_count_conflict=lconf,geometry_status='CANDIDATE_NOT_SURVEYED')
   flags={'edges':1,'municipal_interval':bool(a),'new_spatial_match':bool(extra[k]),'total_width':total is not None,'directional_width':directional is not None,'reported_lanes':reported is not None,'lane_hypothesis':hyp is not None,'width_and_reported_lanes':(total is not None or directional is not None) and reported is not None,'direction_width_and_reported_lanes':directional is not None and reported is not None,'explicit_lane_widths':bool(row['lane_widths_m']),'design_lane_widths':bool(row.get('design_lane_widths_m')),'published_component_refs':bool(pub),'design_lane_conflicts':bool(row.get('published_design_lane_count_conflict')),'conflicts':conflict or lconf};stats.update({x:int(y) for x,y in flags.items()})
   for n in ('duy tan','nguyen huu tho','2 thang 9','tran thi ly','nga ba hue','hoa xuan','tuy loan'):
    if n in name(row['name']):corr[n].update({x:int(y) for x,y in flags.items()})
   axis=tuple(sorted(row['same_axis_direction_ids']));w=directional if len(axis)==1 else total
   if len(axis)==2 and any(x['scope']=='SHARED_AXIS_SPLIT_TOTAL' for x in ww):w=None
   if w and axis not in seen and not conflict:
    seen.add(axis);polys.append({'type':'Feature','geometry':mapping(transform(INV,geo.lines[k].buffer(w/2,cap_style=2,join_style=1))),'properties':{'edge_ids':axis,'name':row['name'],'width_m':w,'status':'CENTERLINE_BUFFER_CANDIDATE_NOT_SURVEYED'}})
  dest=out/m;write(dest/'road_cross_sections.json',model);write(dest/'road_surfaces_candidates.geojson',{'type':'FeatureCollection','features':polys});write(dest/'authority_spatial_paths.json',paths);summ[m]={'counts':dict(stats),'corridors':{k:dict(v) for k,v in corr.items()},'candidate_surfaces':len(polys),'scope_preserved':set(model)==set(g['edges'])};all_audit[m]={'candidate_rows':len(paths),'unique_or_paired':sum(p['assignment']=='UNIQUE_OR_PAIRED_CANDIDATE' for p in paths)};print(m,summ[m]['counts'],flush=True)
 result={'maps':summ,'authority_spatial_summary':all_audit,'status':'R4A_BLOCKED_PHYSICAL_EVIDENCE_INCOMPLETE','native_networks_compiled':0,'product_loader_installed':False,'note':'Candidate geometry and reported/inferred lane counts separated; no lane widths invented.'};write(out/'R4A_ACCEPTANCE.json',result);return result
