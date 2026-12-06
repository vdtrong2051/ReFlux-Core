"""Reconstruct executable candidates, not surveyed maps. No network requests."""
import argparse, collections as C, hashlib, json, math, statistics, zipfile
from pathlib import Path
import xml.etree.ElementTree as ET
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import lsqr
from scipy.optimize import linprog
from pyproj import Transformer
from shapely.geometry import LineString
from shapely.strtree import STRtree
MAPS={'m01':'dn-urban-arterial','m02':'dn-hoaxuan-construction','m03':'dn-hanriver-event','m04':'dn-tuyloan-incident'}
PROJ='+proj=utm +zone=49 +datum=WGS84 +units=m +no_defs'
T=Transformer.from_crs(4326,32649,always_xy=True)
INV=Transformer.from_crs(32649,4326,always_xy=True)
CLASSES=('passenger','motorcycle','truck','bus')
PRIORITY={'motorway':7,'trunk':6,'primary':5,'secondary':4,'tertiary':3,'unclassified':2,'residential':2,'living_street':1,'service':1}
# Explicit modelling priors, NOT statutory dimensions or measurements.
PRIORS={'motorway':(2,3.75),'trunk':(2,3.5),'primary':(2,3.5),'secondary':(2,3.25),'tertiary':(1,3.25),'unclassified':(1,3.0),'residential':(1,3.0),'living_street':(1,2.8),'service':(1,2.8)}
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(p,v):
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf8')
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def positive(v):
 try:
  n=float(v);return n if math.isfinite(n) and n>0 else None
 except (ValueError,TypeError):return None
def count(v):
 n=positive(v);return int(n) if n and n.is_integer() and n<=16 else None
def unique(vs):
 a=set(v for v in vs if v is not None);return next(iter(a)) if len(a)==1 else None
def evidence(z):
 ix=json.loads(z.read('checksums.json')); names=z.namelist()
 if set(names)!=set(ix)|{'checksums.json'} or len(names)!=len(set(names)):raise ValueError('evidence inventory mismatch')
 for n,h in ix.items():
  if hashlib.sha256(z.read(n)).hexdigest()!=h:raise ValueError('checksum '+n)
 return len(ix)
def guard(rules,a,b,state=()):
 if a['segment']==b['segment'] and a['heading']==b['heading']:return state
 t=(a['segment'],a['heading'],a['to'],b['segment'],b['heading']);active=[]
 for i,j in list(state)+[(i,0) for i,r in enumerate(rules) if r['start']==t[0]]:
  r=rules[i];seq=r['sequence'];c,s=seq[j];pred=(r['start'] if j==0 else seq[j-1][1],r['heading'] if j==0 else None,c,s,r['final_heading'] if j==len(seq)-1 else None)
  if all(x is None or x==y for x,y in zip(pred,t)):
   if j==len(seq)-1:return None
   active.append((i,j+1))
 return tuple(sorted(set(active)))
def legal(g,p,c):
 E=g['edges'];state=()
 if not p or any(k not in E or c not in E[k]['classes'] for k in p):return False
 for a,b in zip(p,p[1:]):
  if b not in g['adjacency'][a]:return False
  state=guard(g['rules'],E[a],E[b],state)
  if state is None:return False
 return True
def direct_count(e,r):
 v=count(r.get('lane_count'));src='OPEN_DATA_DIRECTION'
 if v:return v,src
 opts=[]
 for o in r.get('fresh_osm_evidence',[]):
  t=o['tags'];d=o.get('direction',e['heading']);total=count(t.get('lanes'));opp=count(t.get('lanes:'+('backward' if d=='forward' else 'forward')));mid=count(t.get('lanes:both_ways')) or 0
  if total and opp and total>opp+mid:opts.append(total-opp-mid)
  elif total and len(r['same_axis_direction_ids'])==2 and total>mid and (total-mid)%2==0:opts.append((total-mid)//2)
 v=unique(opts)
 if v:return v,'INFERRED_DIRECTION_SPLIT_OSM_TOTAL'
 doc=r.get('structure_component_evidence') or {};v=count(doc.get('reported_lanes_per_direction')) or count(doc.get('reported_motor_lanes'))
 return (v,'PUBLIC_REPORT_COMPONENT') if v else (None,None)
def clean(e):
 pts=[]
 for p in e['ll']:
  q=tuple(p[:2]);
  if not pts or q!=pts[-1]:pts.append(q)
 if len(pts)<2:raise ValueError('degenerate edge')
 return pts
def reconstruct(g,rows):
 E=g['edges'];base={k:direct_count(e,rows[k]) for k,e in E.items()};groups=C.defaultdict(list)
 for k,e in E.items():
  for w in e['ways']:groups[(w,e['heading'],e['level'],e['class'])].append(k)
 waycounts={key:unique(base[k][0] for k in ks) for key,ks in groups.items()}
 # Width transfer along the same OSM way, direction, class and level only;
 # conflicting source measurements are not propagated.
 waywidths={key:unique(positive(rows[k].get('carriageway_width_total_m_candidate')) for k in ks if not rows[k].get('width_conflict') and len(rows[k]['same_axis_direction_ids'])==2) for key,ks in groups.items()}
 empirical=C.defaultdict(list)
 for k,e in E.items():
  n,src=base[k]
  if n and src=='OPEN_DATA_DIRECTION':empirical[(e['class'],len(rows[k]['same_axis_direction_ids'])==2,'is_link' in e['flags'])].append(n)
 result={};hist=C.Counter();conflicts=[]
 for k,e in E.items():
  r=rows[k];n,ns=base[k];paired=len(r['same_axis_direction_ids'])==2;prior,ref=PRIORS[e['class']];doc=r.get('structure_component_evidence') or {}
  sample=empirical.get((e['class'],paired,'is_link' in e['flags']),[])
  learned=len(sample)>=12
  if learned:prior=round(statistics.median(sample))
  elif 'is_link' in e['flags']:prior=1
  w=None;ws=None;lw=r.get('lane_widths_m');total=positive(r.get('carriageway_width_total_m_candidate'))
  if lw and all(positive(x) for x in lw) and (n is None or n==len(lw)) and not r.get('width_conflict'):
   n=len(lw);w=sum(lw);ws='OPEN_DATA_LANE_WIDTHS';ns=ns or 'OPEN_DATA_LANE_WIDTHS'
  else:lw=None
  transferred=False
  if not total and paired and not r.get('width_conflict'):
   total=unique(waywidths.get((way,e['heading'],e['level'],e['class'])) for way in e['ways']);transferred=total is not None
  if not w and total and not r.get('width_conflict'):
   # Whole shared axis width is not a per-direction width. Allocate in proportion to known lane counts.
   if paired:
    other=next((x for x in r['same_axis_direction_ids'] if x!=k),None);on=base.get(other,(None,None))[0]
    frac=n/(n+on) if n and on else .5;w=total*frac;ws='INFERRED_SAME_WAY_WIDTH' if transferred else 'INFERRED_ALLOCATION_SOURCE_TOTAL'
   elif any(o.get('oneway') in ('yes','true','1','-1') for o in r['fresh_osm_evidence']):w=total;ws='OPEN_DATA_ONEWAY_WIDTH'
  if not w and doc.get('component')=='Tran Thi Ly tunnel' and positive(doc.get('reported_total_width_m')):
   # reported 14.5m includes shoulders; do not call it a lane width
   w=(doc['reported_total_width_m']-2*doc.get('edge_shoulder_m',0))/2;ws='INFERRED_PUBLIC_REPORT_ALLOCATION'
  if not n:
   prop=unique(waycounts.get((way,e['heading'],e['level'],e['class'])) for way in e['ways'])
   if prop:n,ns=prop,'INFERRED_SAME_WAY_CONSENSUS'
   elif w:n,ns=max(1,min(8,round(w/ref))),'INFERRED_WIDTH_COUNT'
   else:n,ns=prior,'INFERRED_EMPIRICAL_CLASS_CONTEXT' if learned else 'INFERRED_CLASS_CONTEXT'
  if w and not lw and not 2.1<=w/n<=5.5:
   conflicts.append({'edge':k,'width_candidate':w,'count':n,'width_per_lane':w/n,'reason':'source width/count incompatible with modelling envelope; use explicit prior, retain conflict'});w=None;ws=None
  if not w:w=n*ref;ws='INFERRED_CLASS_WIDTH'
  if lw is None:lw=[w/n]*n
  # Graph class policy is preserved. Lane-specific restrictions are not independently surveyed.
  row={'edge_id':k,'name':e['name'],'segment':e['segment'],'source_ways':e['ways'],'level':e['level'],'flags':e['flags'],'lane_count':n,'lane_count_source':ns,'carriageway_width_m':round(w,6),'width_source':ws,'lane_width_source':ws if ws=='OPEN_DATA_LANE_WIDTHS' else 'INFERRED_ALLOCATION','lane_permissions_source':'SOURCE_GRAPH_EDGE_ACCESS_SHARED_ACROSS_LANES_NOT_SURVEYED','lanes':[{'width_m':round(v,6),'classes':e['classes']} for v in lw],'width_conflict':bool(r.get('width_conflict')),'source_refs':r.get('source_refs',[]),'source_record_ids':[a['record_no'] for a in r.get('authority_evidence',[])],'geometry_status':'RECONSTRUCTED_CANDIDATE','elevation_source':'INFERRED_RELATIVE_PROFILE_NO_DTM'}
  result[k]=row;hist['count:'+ns]+=1;hist['width:'+ws]+=1;hist['lanes']+=n
 return result,dict(hist),conflicts

def elevation(g):
 # Joint grade/clearance optimization. Relative heights remain model assumptions.
 E=g['edges'];nodes=sorted(g['nodes']);idx={k:i for i,k in enumerate(nodes)};inc=C.defaultdict(list);pairs={};axes={}
 for k,e in E.items():
  for q in (e['from'],e['to']):inc[q].append(e)
  pair=tuple(sorted((e['from'],e['to'])));pairs[pair]=min(pairs.get(pair,float('inf')),max(e['length'],.1))
  axes.setdefault((e['segment'],pair,e['level']),k)
 keys=list(axes.values());lines=[LineString(E[k]['xy']) for k in keys];tree=STRtree(lines);cross=[]
 for i,line in enumerate(lines):
  a=E[keys[i]]
  for jj in tree.query(line,predicate='intersects'):
   j=int(jj)
   if j<=i:continue
   b=E[keys[j]]
   if a['level']==b['level'] or {a['from'],a['to']}&{b['from'],b['to']}:continue
   hit=line.intersection(lines[j]);pts=[hit] if hit.geom_type=='Point' else list(hit.geoms) if hit.geom_type=='MultiPoint' else []
   for pt in pts:
    f=line.project(pt,normalized=True);h=lines[j].project(pt,normalized=True)
    hi,lo=(a,b) if a['level']>b['level'] else (b,a);hf,lf=(f,h) if hi is a else (h,f)
    cross.append((keys[i],keys[j],[(hi['from'],1-hf),(hi['to'],hf),(lo['from'],-(1-lf)),(lo['to'],-lf)],5.0*abs(a['level']-b['level'])))
 N=len(nodes);cost=[0.]*N;bounds=[(-40,65)]*N;rr=[];cc=[];vv=[];rhs=[]
 def variable(c):
  i=len(cost);cost.append(c);bounds.append((0,None));return i
 def row(vals,limit):
  i=len(rhs);rhs.append(limit)
  for j,v in vals:
   if abs(v)>1e-14:rr.append(i);cc.append(j);vv.append(v)
 for k in nodes:
  es=inc[k];core=[e['level'] for e in es if 'is_link' not in e['flags']];levels=core or [e['level'] for e in es];nonzero=[v for v in levels if v];target=6.5*statistics.median(nonzero or levels or [0]);weight=5 if nonzero and len(set(levels))==1 else (1 if nonzero else .7)
  if all('is_link' in e['flags'] for e in es):weight=.07
  sl=variable(weight);row([(idx[k],1),(sl,-1)],target);row([(idx[k],-1),(sl,-1)],-target)
 for (a,b),d in pairs.items():
  if a==b:continue
  # Soft 10% ceiling to expose inconsistent source topology instead of suppressing it.
  sl=variable(60);row([(idx[a],1),(idx[b],-1),(sl,-1)],.10*d);row([(idx[a],-1),(idx[b],1),(sl,-1)],.10*d)
  sm=variable(.05);row([(idx[a],1),(idx[b],-1),(sm,-1)],0);row([(idx[a],-1),(idx[b],1),(sm,-1)],0)
 for _,_,vs,clear in cross:
  sl=variable(150);row([(idx[k],-v) for k,v in vs]+[(sl,-1)],-clear)
 A=coo_matrix((vv,(rr,cc)),shape=(len(rhs),len(cost))).tocsr();sol=linprog(cost,A_ub=A,b_ub=rhs,bounds=bounds,method='highs',options={'time_limit':120})
 if sol.x is None or not sol.success:raise ValueError('elevation optimization failed: '+str(sol.message))
 nz={k:round(float(sol.x[idx[k]]),5) for k in nodes};steep=[];mixed=[];clear_fail=[]
 for k,e in E.items():
  grade=abs(nz[e['to']]-nz[e['from']])/max(.01,e['length'])
  if grade>.1001:steep.append({'edge':k,'grade':round(grade,4),'level':e['level'],'flags':e['flags']})
 for k,es in inc.items():
  if len({e['level'] for e in es})>1 and not any('is_link' in e['flags'] for e in es):mixed.append(k)
 for a,b,vs,clear in cross:
  actual=sum(nz[k]*v for k,v in vs)
  if actual<clear-.01:clear_fail.append({'edges':[a,b],'actual_m':round(actual,3),'assumed_clearance_m':clear})
 return nz,{'grade_over_10pct':steep,'mixed_level_nodes_without_link':mixed,'crossings_checked':len(cross),'clearance_conflicts':clear_fail,'vertical_datum':'RELATIVE_MODEL_NOT_DTM','layer_prior_m':6.5,'assumed_clearance_per_level_m':5.,'optimizer':'HiGHS sparse linear program with disclosed slacks'}

def points3(e,z,g):
 ll=clean(e);ll[0]=tuple(g['nodes'][e['from']]);ll[-1]=tuple(g['nodes'][e['to']]);xy=[T.transform(*p) for p in ll];d=[0.]
 for a,b in zip(xy,xy[1:]):d.append(d[-1]+math.dist(a,b))
 a,b=z[e['from']],z[e['to']];return [[*p,round(a+(b-a)*s/max(d[-1],1e-9),4)] for p,s in zip(ll,d)]
def connections(g,rows):
 E=g['edges'];out=[];reject=[]
 for a,bs in g['adjacency'].items():
  for b in bs:
   if E[a]['to']!=E[b]['from'] or guard(g['rules'],E[a],E[b]) is None:reject.append([a,b]);continue
   cs=sorted(set(E[a]['classes'])&set(E[b]['classes']));
   if not cs:continue
   n,m=rows[a]['lane_count'],rows[b]['lane_count']
   pairs={(i,min(m-1,round(i*(m-1)/max(1,n-1)))) for i in range(n)}|{(min(n-1,round(j*(n-1)/max(1,m-1))),j) for j in range(m)}
   for i,j in sorted(pairs):out.append({'from':a,'to':b,'from_lane':i,'to_lane':j,'classes':cs,'sources':['SOURCE_GRAPH_MOVEMENT','INFERRED_MONOTONIC_LANE_MAPPING']})
 return out,reject
def dump(p,r):
 ET.ElementTree(r).write(p,encoding='utf-8',xml_declaration=True)
def plain(g,rows,con,z,out,signals=()):
 out.mkdir(parents=True,exist_ok=True);nodes=ET.Element('nodes');edges=ET.Element('edges');cs=ET.Element('connections');signals=set(signals)
 for k,p in sorted(g['nodes'].items()):ET.SubElement(nodes,'node',id=k,x=str(p[0]),y=str(p[1]),z=str(z[k]),type='traffic_light' if k in signals else 'priority')
 for k,e in g['edges'].items():
  r=rows[k];shape=' '.join(','.join(f'{v:.9f}' for v in p) for p in points3(e,z,g));other=rows[k].get('paired',False)
  el=ET.SubElement(edges,'edge',id=k,**{'from':e['from'],'to':e['to'],'numLanes':str(r['lane_count']),'speed':str(e['speed']),'priority':str(PRIORITY[e['class']]),'shape':shape,'spreadType':'right' if other else 'center','allow':' '.join(e['classes']),'name':e['name'] or k})
  for i,l in enumerate(r['lanes']):ET.SubElement(el,'lane',index=str(i),width=str(l['width_m']),allow=' '.join(l['classes']))
  for key,v in [('reflux.segment',e['segment']),('reflux.level',e['level']),('reflux.lane_model','R4_RECONSTRUCTED_CANDIDATE')]:ET.SubElement(el,'param',key=key,value=str(v))
 connected=set()
 for x in con:
  connected.add(x['from']);ET.SubElement(cs,'connection',**{'from':x['from'],'to':x['to'],'fromLane':str(x['from_lane']),'toLane':str(x['to_lane']),'allow':' '.join(x['classes'])})
 for k in set(g['edges'])-connected:ET.SubElement(cs,'connection',**{'from':k})
 for f,r in [('nodes.nod.xml',nodes),('edges.edg.xml',edges),('connections.con.xml',cs)]:dump(out/f,r)

def run(src,out):
 out=Path(out);out.mkdir(parents=True,exist_ok=True);reports={}
 with zipfile.ZipFile(src) as zf:
  n=evidence(zf)
  for m in MAPS:
   prefix='graphs/'+m+'/';g=json.loads(zf.read(prefix+'source_graph.json'));r=json.loads(zf.read(prefix+'road_cross_sections.json'));rows,stats,conflicts=reconstruct(g,r);z,vertical=elevation(g);con,removed=connections(g,rows);d=out/m;d.mkdir(exist_ok=True)
   for k in rows:rows[k]['paired']=len(r[k]['same_axis_direction_ids'])==2
   # Keep source graph intact, record direct bans separately. Validate all locked OD including via-way history.
   movements={(x['from'],x['to'],c) for x in con for c in x['classes']};bad=[]
   for i,od in enumerate(g['locked_od']):
    p,c=od['path'],od['class']
    if not legal(g,p,c) or any((a,b,c) not in movements for a,b in zip(p,p[1:])):bad.append(i)
   contract={'source_graph_sha256':hashlib.sha256(zf.read(prefix+'source_graph.json')).hexdigest(),'edges':rows,'connections':con,'node_elevation_m':z,'scope':'RECONSTRUCTED_UNCALIBRATED_CANDIDATE'}
   write(d/'contract.json',contract);(d/'source_graph.json').write_bytes(zf.read(prefix+'source_graph.json'));plain(g,rows,con,z,d)
   report={'edges':len(rows),'source_edges':len(g['edges']),'lane_count':stats['lanes'],'lane_width_count_sources':stats,'width_count_conflicts':conflicts,'vertical':vertical,'connection_count':len(con),'source_movements_rejected':removed,'locked_od_total':len(g['locked_od']),'locked_od_valid':len(g['locked_od'])-len(bad),'locked_od_failed_indices':bad,'all_source_edges_preserved':set(rows)==set(g['edges']),'native_compiled':False};write(d/'RECONSTRUCTION.json',report);reports[m]={**report,'width_count_conflicts':len(conflicts),'vertical':{**vertical,'grade_over_10pct':len(vertical['grade_over_10pct']),'mixed_level_nodes_without_link':len(vertical['mixed_level_nodes_without_link']),'clearance_conflicts':len(vertical['clearance_conflicts'])},'source_movements_rejected':len(removed)};print(m,len(rows),stats['lanes'],'OD',report['locked_od_valid'],'/',report['locked_od_total'],flush=True)
 write(out/'RECONSTRUCTION_SUMMARY.json',{'source_sha256':sha(src),'checksums_verified':n,'maps':reports,'status':'FOUR_MAP_RECONSTRUCTED_PLAINXML_NOT_NATIVE'});return reports
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--evidence',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();run(a.evidence,a.out)
