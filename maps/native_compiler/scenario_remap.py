"""Derived source-station scenario mapping; protected inputs stay read-only."""
import collections,copy,os,subprocess,tempfile,xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
from shapely.geometry import LineString,Point
from pyproj import Transformer
from maps.native_compiler import native,compiler
from maps.canonical import model
from core.simulation.native_scenario import search,legal_path

def geometry_stations(lane):
 pts=np.asarray(native.shape(lane.get('shape')))
 return pts,np.r_[0.,np.cumsum(np.linalg.norm(np.diff(pts,axis=0),axis=1))]

def geometry_sample(lane,station):
 pts,dist=geometry_stations(lane)
 return np.array([np.interp(station,dist,pts[:,i]) for i in range(3)])

def projected_geometry_station(lane,point):
 pts,dist=geometry_stations(lane);xy=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(pts[:,:2],axis=0),axis=1))]
 projected=LineString(pts[:,:2]).project(Point(point))
 return float(np.interp(projected,xy,dist))

def policy_search(graph,policy,cl,start,end):
 if start not in graph or end not in graph:return None
 rules=[]
 for r in policy['rules']:
  if cl in r['classes']:rules.append((set(r['from_edges']),[set(x) for x in r['via_edge_groups']],set(r['to_edges'])))
 def advance(state,edge):
  out=[]
  for active,(starts,via,ends) in zip(state,rules):
   advanced=set()
   for i in active:
    if i==len(via) and edge in ends:return None
    if i>0 and edge in via[i-1]:advanced.add(i)
    if i<len(via) and edge in via[i]:advanced.add(i+1)
   if edge in starts:advanced.add(0)
   out.append(tuple(sorted(advanced)))
  return tuple(out)
 first=(start,advance(tuple(() for _ in rules),start));todo=collections.deque([first]);previous={first:None}
 while todo:
  key=todo.popleft();edge,state=key
  if edge==end:
   result=[]
   while key is not None:result.append(key[0]);key=previous[key]
   return result[::-1]
  for nxt in sorted(graph[edge]):
   after=advance(state,nxt)
   if after is None:continue
   target=nxt,after
   if target not in previous:previous[target]=key;todo.append(target)
 return None

def sumo_same_od_route(net_path,origin,destination,vehicle_class,timeout=240):
 """Use the installed SUMO duarouter for a lane-aware same-OD correction candidate."""
 from core.traffic.sumo_adapter import SumoInstallation
 home=SumoInstallation.from_environment().home
 binary=home/'bin'/('duarouter.exe' if os.name=='nt' else 'duarouter')
 if not binary.is_file():raise ValueError('installed SUMO duarouter unavailable for lane-aware route correction')
 dims={'passenger':('4.5','1.8','27.78'),'motorcycle':('2.1','.8','16.67'),'bus':('10','2.5','19.44'),'truck':('8.5','2.5','22.22')}.get(vehicle_class,('4.5','1.8','27.78'))
 with tempfile.TemporaryDirectory(prefix='reflux-lane-route-') as temporary:
  folder=Path(temporary);inp=folder/'trip.rou.xml';out=folder/'corrected.rou.xml'
  root=ET.Element('routes');ET.SubElement(root,'vType',dict(id='routeCorrection',vClass=vehicle_class,length=dims[0],width=dims[1],minGap='2.5',accel='2.6',decel='4.5',maxSpeed=dims[2],sigma='0',speedFactor='1',speedDev='0',tau='1.0'))
  ET.SubElement(root,'trip',dict(id='lane-correction',type='routeCorrection',depart='0',**{'from':origin,'to':destination}))
  ET.ElementTree(root).write(inp,encoding='utf8',xml_declaration=True)
  cmd=[str(binary),'-n',str(Path(net_path).resolve()),'-r',str(inp),'-o',str(out),'--no-step-log','--ignore-errors','--seed','42','--no-warnings']
  completed=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
  info={'tool':'duarouter','sumo_home':str(home),'origin_edge':origin,'destination_edge':destination,'class':vehicle_class,'command':cmd,'returncode':completed.returncode,'stderr_tail':completed.stderr[-300:]}
  if completed.returncode or not out.is_file():return None,info
  output=ET.parse(out).getroot()
  rows=[v for v in output.findall('vehicle') if v.get('id')=='lane-correction']
  if not rows:return None,info
  route=rows[0].find('route');edges=(route.get('edges') if route is not None else rows[0].get('edges') or '').split()
  if not edges:return None,info
  info['route_edges']=len(edges);return edges,info


class Remapper:
 def __init__(self,old,new,canonical,ledger,policy,net_path=None):
  self.old,self.new,self.ledger,self.policy=old,new,ledger,policy
  self.net_path=Path(net_path) if net_path is not None else None
  self.lane_access=native.LaneAccess(new);self.lane_route_cache={}
  self.ways={w["id"]:w for w in canonical["ways"]};self.endpoint_ledger=[];self.route_cache={};self.zone_candidates={}
  self.to_old=Transformer.from_crs(new["root"].find("location").get("projParameter"),old["root"].find("location").get("projParameter"),always_xy=True)
  self.graphs=native.graphs(new);self.cache={};self.axis={};self.stations={};self.rows=collections.defaultdict(list);self.edge_map={};self.route_audit=[]
  loc=new['root'].find('location');oloc=old['root'].find('location');self.offset=np.array(list(map(float,loc.get('netOffset').split(','))));self.oldoffset=np.array(list(map(float,oloc.get('netOffset').split(','))))
  self.project=Transformer.from_crs(4326,loc.get('projParameter'),always_xy=True)
  self.reproject=Transformer.from_crs(oloc.get('projParameter'),loc.get('projParameter'),always_xy=True)
  ways={w['id']:w for w in canonical['ways']}
  for wid,w in ways.items():
   xy=np.array([self.project.transform(canonical['nodes'][n]['lon'],canonical['nodes'][n]['lat']) for n in w['nodes']])+self.offset
   axis=LineString(xy);ss=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(xy,axis=0),axis=1))];self.axis[wid]=axis;self.stations[wid]=collections.defaultdict(list)
   for n,s in zip(w['nodes'],ss):self.stations[wid][n].append(float(s))
  for eid,e in new['normal'].items():
   ids=[w for w in new['ids'][eid] if w in self.axis]
   if len(ids)!=1:raise ValueError('ambiguous new source '+eid)
   w=ids[0];d=native.native_direction(eid,e,ledger['way_nodes'][w]);a,b=self.span(new,eid,w,d,False)
   self.rows[w,d].append((a,b,eid))
  for rows in self.rows.values():rows.sort()
 def point(self,net,eid,end,old):
  p=np.array(native.shape(net['normal'][eid].find('lane').get('shape'))[-1 if end else 0][:2])
  if old:
   x,y=self.reproject.transform(*(p-self.oldoffset));return np.array([x,y])+self.offset
  return p
 def span(self,net,eid,w,d,old):
  e=net['normal'][eid];axis=self.axis[w];values=[];options=[]
  for end,key in ((False,'from'),(True,'to')):
   nid=e.get(key);sid=nid if old else self.ledger['nodes'].get(nid,{}).get('source',nid)
   choices=self.stations[w].get(sid,[]);projected=axis.project(Point(self.point(net,eid,end,old)))
   options.append(choices or [projected])
   values.append(min(choices,key=lambda s:abs(s-projected)) if choices else projected)
  a,b=values
  # A way may return to a previously visited node without being a ring.
  # Select the adjacent occurrence in travel order, not the nearest arm.
  if not axis.is_ring and any(len(x)>1 for x in options):
   pairs=[(x,y) for x in options[0] for y in options[1] if (x>y if d=='backward' else x<y)]
   if pairs:a,b=min(pairs,key=lambda pair:abs(pair[1]-pair[0]))
  if d=='backward':a,b=axis.length-a,axis.length-b
  if b<a and axis.is_ring:b+=axis.length
  if b<a-1.:raise ValueError('source reverse interval '+eid)
  return a,max(a,b)
 def edges(self,eid,cl):
  key=eid,cl
  if key in self.cache:return self.cache[key]
  ids=[w for w in self.old['ids'][eid] if w in self.axis]
  if len(ids)!=1:raise ValueError('missing source way '+eid)
  w=ids[0];e=self.old['normal'][eid];d='backward' if eid.startswith('-') else 'forward';a,b=self.span(self.old,eid,w,d,True)
  options=[(u,v,n) for u,v,n in self.rows[w,d] if min(v,b)-max(u,a)>.001 and n in self.graphs[cl]]
  if not options:raise ValueError('no class-admitted source interval '+str((eid,w,d,a,b,cl)))
  result=[]
  for u,v,n in options:
   if result and n not in self.graphs[cl].get(result[-1],()):
    constrained={x:{y for y in ys if y in {r[2] for r in self.rows[w,d]}} for x,ys in self.graphs[cl].items() if x in {r[2] for r in self.rows[w,d]}}
    link=search(constrained,result[-1],n,limit=len(constrained)+1)
    if not link:raise ValueError('disconnected source section '+str((eid,result[-1],n)))
    result+=link[1:]
   elif not result or result[-1]!=n:result.append(n)
  self.cache[key]=result;self.edge_map[eid]={'way':w,'direction':d,'source_station_interval_m':[a,b],'targets':result};return result
 def route(self,edges,cl):
  result=[];repairs=[]
  for old in edges:
   part=self.edges(old,cl)
   for edge in part:
    if result and result[-1]==edge:continue
    if result and edge not in self.graphs[cl].get(result[-1],()):
     path=search(self.graphs[cl],result[-1],edge,limit=len(self.graphs[cl])+1)
     if not path:raise ValueError('no connected route '+str((old,result[-1],edge,cl)))
     repairs.append({'old_edge':old,'from':result[-1],'to':edge,'path':path});result+=path[1:]
    else:result.append(edge)
  if not legal_path(self.graphs[cl],self.policy,cl,result):raise ValueError('route policy rejection '+str(edges))
  if repairs:self.route_audit.append({'source':edges,'class':cl,'connections_rebuilt':repairs})
  return result
 def zone(self,p):
  x0,y0,x1,y1=self.bounds
  return 'Z'+str(max(0,min(2,int(3*(p[0]-x0)/(x1-x0)))))+str(max(0,min(2,int(3*(p[1]-y0)/(y1-y0)))))
 def midpoint(self,net,eid,to_old=False):
  pts=native.shape(net['normal'][eid].find('lane').get('shape'));p=np.array(pts[len(pts)//2][:2])
  if to_old:
   x,y=self.to_old.transform(*(p-self.offset));p=np.array([x,y])+self.oldoffset
  return p
 def endpoints(self,eid,cl,end,allow_zone=False):
  try:
   edges=self.edges(eid,cl)
   if not allow_zone:return [(edges[-1] if end else edges[0],None)]
   raise ValueError('source OD has no admitted path under current access and route policy')
  except ValueError as error:
   wid=next(w for w in self.old['ids'][eid] if w in self.ways);direction='backward' if eid.startswith('-') else 'forward';tags=self.ways[wid]['tags']
   if not allow_zone and compiler.access_value(tags,cl,direction) not in compiler.DENIED:raise
   point=self.midpoint(self.old,eid);zone=self.zone(point);cache=cl,zone
   if cache not in self.zone_candidates:
    self.zone_candidates[cache]=[(e,self.midpoint(self.new,e,True)) for e in self.graphs[cl] if self.zone(self.midpoint(self.new,e,True))==zone]
   options=sorted((float(np.linalg.norm(pt-point)),e,pt) for e,pt in self.zone_candidates[cache])
   return [(e,{'source_edge':eid,'target_edge':e,'class':cl,'source_zone':zone,'target_zone':self.zone(pt),'model_displacement_m':distance,'source_tags':tags,'reason':str(error),'authorization':'user approved nearest legal endpoint within the same protected OD zone'}) for distance,e,pt in options]
 def _sumo_lane_route(self,path,cl,status):
  origin,destination=path[0],path[-1];key=origin,destination,cl
  if key not in self.lane_route_cache:
   if self.net_path is None:raise ValueError('lane-infeasible route correction requires pinned network path')
   self.lane_route_cache[key]=sumo_same_od_route(self.net_path,origin,destination,cl)
  corrected,info=self.lane_route_cache[key]
  if corrected is None:raise ValueError('no SUMO same-OD route for '+str((origin,destination,cl)))
  if not legal_path(self.graphs[cl],self.policy,cl,corrected):
   raise ValueError('SUMO same-OD route violates route policy '+str((origin,destination,cl)))
  checked=self.lane_access.route_status(corrected,cl)
  if not checked['valid']:raise ValueError('SUMO same-OD route remains lane-infeasible '+str((origin,destination,cl,checked)))
  detail=dict(info,lane_feasibility=checked)
  return list(corrected),detail

 def admitted_route(self,old,cl):
  key=tuple(old),cl
  if key in self.route_cache:return self.route_cache[key]
  result=None;lane_corrected=False
  try:result=self.route(old,cl)
  except ValueError as error:
   origins=self.endpoints(old[0],cl,False);destinations=self.endpoints(old[-1],cl,True);result=None
   # One denied endpoint can expose a disconnected opposite approach.
   # Prove that no candidate can reach it before applying the existing
   # disconnected-OD zone policy. Never relax a reachable fixed endpoint.
   disconnected=False
   if len(origins)>1 and len(destinations)==1:
    reverse=collections.defaultdict(set)
    for edge,targets in self.graphs[cl].items():
     for target in targets:reverse[target].add(edge)
    reachable={destinations[0][0]};pending=list(reachable)
    while pending:
     for edge in reverse[pending.pop()]:
      if edge not in reachable:reachable.add(edge);pending.append(edge)
    disconnected=not any(edge in reachable for edge,_ in origins)
   if disconnected or (len(origins)==len(destinations)==1 and policy_search(self.graphs[cl],self.policy,cl,origins[0][0],destinations[0][0]) is None):
    origins=self.endpoints(old[0],cl,False,True);destinations=self.endpoints(old[-1],cl,True,True)
   # Exact source endpoint stays fixed when admitted; a source-denied endpoint
   # is moved only within its original protected zone, in increasing distance.
   for rank in range(max(len(origins),len(destinations))):
    candidates=[]
    if rank<len(origins):candidates.extend((origins[rank],d) for d in destinations[:rank+1])
    if rank<len(destinations):candidates.extend((o,destinations[rank]) for o in origins[:rank])
    for (a,oa),(b,ob) in candidates:
     path=policy_search(self.graphs[cl],self.policy,cl,a,b)
     if not legal_path(self.graphs[cl],self.policy,cl,path):continue
     edge_level=list(path);status=self.lane_access.route_status(path,cl);proof=None
     if not status['valid']:
      try:path,info=self._sumo_lane_route(path,cl,status)
      except ValueError:continue
      proof={'edge_level_same_od_path':edge_level,'lane_infeasibility':status,'lane_correction':info};lane_corrected=True
     audit={'source':old,'class':cl,'reason':str(error),'admitted_same_od_path':path}
     if proof:audit.update(edge_level_same_od_path=proof['edge_level_same_od_path'],lane_infeasibility=proof['lane_infeasibility'],lane_correction=proof['lane_correction'])
     result=path;self.route_audit.append(audit)
     for row in (oa,ob):
      if row:self.endpoint_ledger.append(row)
     break
    if result is not None:break
   if result is None:raise ValueError('no lane-feasible source-admitted route retaining authorized OD zones '+str((old[0],old[-1],cl)))
  if not lane_corrected:
   status=self.lane_access.route_status(result,cl)
   if not status['valid']:
    original=list(result);result,info=self._sumo_lane_route(result,cl,status)
    self.route_audit.append({'source':old,'class':cl,'reason':'lane-infeasible route: '+status['reason'],
     'edge_level_same_od_path':original,'lane_infeasibility':status,'lane_correction':info,'admitted_same_od_path':result})
  if not legal_path(self.graphs[cl],self.policy,cl,result):raise ValueError('lane-corrected route policy rejection '+str((old[0],old[-1],cl)))
  self.route_cache[key]=result;return result
 def lane_anchor(self,lid,station,vehicle_class=None):
  lane=self.old['lanes'][lid];eid,index=self.old['lane_edge'][lid];w=next(w for w in self.old['ids'][eid] if w in self.axis);d='backward' if eid.startswith('-') else 'forward'
  pt=geometry_sample(lane,station)
  x,y=self.reproject.transform(*(pt[:2]-self.oldoffset));target=np.array([x,y])+self.offset;s=self.axis[w].project(Point(target));s=self.axis[w].length-s if d=='backward' else s
  candidates=[]
  for a,b,e in self.rows[w,d]:
   options=[self.new['byindex'].get((e,index))] if vehicle_class is None else [l for l in self.new['normal'][e].findall('lane') if native.permitted(l.attrib,vehicle_class)]
   old_options=[l for l in self.old['normal'][eid].findall('lane') if vehicle_class is None or native.permitted(l.attrib,vehicle_class)]
   old_indices=[l.get('index') for l in old_options];rank=old_indices.index(index) if index in old_indices else 0;fraction=(rank+.5)/max(1,len(old_options))
   for rank,l in enumerate(options):
    if l is None:continue
    dist=max(a-s,s-b,0.);lp=LineString(np.array(native.shape(l.get('shape')))[:,:2]);side=0. if vehicle_class is None else abs((rank+.5)/len(options)-fraction)
    candidates.append((dist,side,lp.distance(Point(target)),e,l.get('id'),projected_geometry_station(l,target)))
  if not candidates:raise ValueError('no lane anchor '+lid)
  candidates.sort();best=candidates[0]
  if best[0]>(.25 if vehicle_class is None else float(lane.get('width','3.2'))/2):raise ValueError('uncovered source station '+str((lid,station,s,best)))
  if len(candidates)>1 and all(abs(candidates[1][i]-best[i])<1e-6 for i in (0,1,2)):raise ValueError('ambiguous lane anchor '+lid)
  return {'lane_id':best[4],'station_m':best[5],'source_way':w,'direction':d,'source_station_m':s,'candidate_count':len(candidates),'station_gap_m':best[0],'planar_model_offset_m':best[2],'relative_lane_rank_error':best[1]}

 def vehicle_placement(self,vehicle,old_path,path,cl):
  path=list(path);ledger=[]
  for prefix,end in (('depart',False),('arrival',True)):
   lane_value=vehicle.get(prefix+'Lane');position=vehicle.get(prefix+'Pos')
   numeric_lane=lane_value is not None and lane_value.isdecimal()
   try:numeric_position=float(position) if position is not None else None
   except ValueError:numeric_position=None
   if not numeric_lane and numeric_position is None:continue
   old_edge=old_path[-1 if end else 0];new_edge=path[-1 if end else 0]
   eligible=[l for l in self.old['normal'][old_edge].findall('lane') if native.permitted(l.attrib,cl)]
   source_lane=self.old['byindex'].get((old_edge,lane_value)) if numeric_lane else (eligible[0] if eligible else None)
   if source_lane is None:raise ValueError('source vehicle placement lane unavailable')
   logical_length=float(source_lane.get('length'));logical_position=numeric_position if numeric_position is not None else (logical_length if end else 0.)
   if logical_position<0:logical_position+=logical_length
   pts,gs=geometry_stations(source_lane);xy=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(pts[:,:2],axis=0),axis=1))]
   station=float(np.interp(logical_position/logical_length*xy[-1],xy,gs))
   old_ways=set(self.old['ids'][old_edge]);new_ways=set(self.new['ids'][new_edge]);mapping=None
   if old_ways&new_ways:
    mapping=self.lane_anchor(source_lane.get('id'),station,cl);target_lane=self.new['lanes'][mapping['lane_id']];target_edge=self.new['lane_edge'][mapping['lane_id']][0]
    if target_edge not in path:raise ValueError('mapped vehicle placement not on admitted source route')
    index=(len(path)-1-path[::-1].index(target_edge)) if end else path.index(target_edge)
    path=path[:index+1] if end else path[index:];target_station=mapping['station_m']
   else:
    # A source-denied OD was explicitly relocated within its protected zone.
    options=[l for l in self.new['normal'][new_edge].findall('lane') if native.permitted(l.attrib,cl)]
    if not options:raise ValueError('relocated OD has no class-admitted lane')
    target_lane=options[0];target_station=geometry_stations(target_lane)[1][-1] if end else 0.
   before={k:vehicle.get(k) for k in (prefix+'Lane',prefix+'Pos') if vehicle.get(k) is not None}
   if numeric_lane:vehicle.set(prefix+'Lane',target_lane.get('index'))
   if numeric_position is not None:
    target_pts,target_gs=geometry_stations(target_lane);target_xy=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(target_pts[:,:2],axis=0),axis=1))]
    value=float(np.interp(target_station,target_gs,target_xy))/target_xy[-1]*float(target_lane.get('length'));vehicle.set(prefix+'Pos',f'{value:.6f}')
   ledger.append({'endpoint':prefix,'source_lane_id':source_lane.get('id'),'target_lane_id':target_lane.get('id'),'source_fields':before,'target_fields':{k:vehicle.get(k) for k in before},'station_mapping':mapping,'reason':'source station and class-admitted relative lane rank on the modeled native section'})
  if not legal_path(self.graphs[cl],self.policy,cl,path):raise ValueError('vehicle placement route policy rejection')
  return path,ledger
 def route_file(self,source,dest):
  source_hash=model.sha(source)
  tree=ET.parse(source);root=tree.getroot();original=copy.deepcopy(root);types={v.get('id'):v.get('vClass','passenger') for v in root.findall('vType')};routes={r.get('id'):r for r in root.findall('route')};done={};fail=[];admissions=[]
  source_edges={id(r):r.get('edges').split() for r in root.iter('route')}
  for vehicle in root.findall('vehicle'):
   r=vehicle.find('route');r=r if r is not None else routes.get(vehicle.get('route'))
   if r is None:raise ValueError('missing vehicle route')
   old=source_edges[id(r)];cl=types[vehicle.get('type')];key=tuple(old),cl
   try:
    if key not in done:done[key]=self.admitted_route(old,cl)
    source_attributes=dict(vehicle.attrib);placed,placement=self.vehicle_placement(vehicle,old,done[key],cl)
    r.set('edges',' '.join(placed))
    admissions.append({'vehicle_id':vehicle.get('id'),'class':cl,'source_attributes':source_attributes,'attributes':dict(vehicle.attrib),'source_edges':old,'target_edges':placed,'placement_ledger':placement})
   except ValueError as e:fail.append({'vehicle':vehicle.get('id'),'class':cl,'source_edges':old,'reason':str(e)})
  if model.sha(source)!=source_hash:raise ValueError('protected demand changed during remap')
  if not fail:
   for a,b in zip(original.iter(),root.iter(),strict=True):
    expected=dict(a.attrib)
    if a.tag=='route':expected['edges']=b.get('edges')
    if a.tag=='vehicle':
     for field in ('departLane','departPos','arrivalLane','arrivalPos'):
      if field in expected:expected[field]=b.get(field)
    if a.tag!=b.tag or expected!=b.attrib or len(a)!=len(b) or (a.text or '').strip()!=(b.text or '').strip():raise ValueError('non-route demand attributes changed')
   tree.write(dest,encoding='utf8',xml_declaration=True)
   readback=ET.parse(dest).getroot()
   for vehicle,row in zip(readback.findall('vehicle'),admissions,strict=True):
    route=vehicle.find('route');route=route if route is not None else next(r for r in readback.findall('route') if r.get('id')==vehicle.get('route'))
    if vehicle.attrib!=row['attributes'] or not legal_path(self.graphs[row['class']],self.policy,row['class'],route.get('edges').split()):raise ValueError('derived route readback failed')
  return {'source':str(source),'source_sha256':source_hash,'vehicles':len(root.findall('vehicle')),'unique_routes':len(done),'failures':fail,'admissions':admissions,'all_non_placement_xml_unchanged':not fail,'vehicle_ids_classes_departure_times_preserved':not fail,'output_sha256':model.sha(dest) if dest.exists() else None}

 def lane_ranges(self,row):
  lid=row['lane_id'];eid,index=self.old['lane_edge'][lid];lane=self.old['lanes'][lid]
  w=next(w for w in self.old['ids'][eid] if w in self.axis);direction='backward' if eid.startswith('-') else 'forward'
  _,dist=geometry_stations(lane);length=dist[-1];ss=[]
  for position in (row.get('start_m',0.),row.get('end_m',length)):
   point=geometry_sample(lane,position);x,y=self.reproject.transform(*(point[:2]-self.oldoffset));station=self.axis[w].project(Point(np.array([x,y])+self.offset));ss.append(self.axis[w].length-station if direction=='backward' else station)
  lo,hi=sorted(ss);targets=[]
  for a,b,e in self.rows[w,direction]:
   low,high=max(a,lo),min(b,hi)
   if high-low<=1e-6:continue
   target=self.new['byindex'].get((e,index))
   if target is None:raise ValueError('range lane index unavailable '+str((lid,e,index)))
   target_line=LineString(np.array(native.shape(target.get('shape')))[:,:2]);positions=[]
   for station in (low,high):
    point=self.axis[w].interpolate(self.axis[w].length-station if direction=='backward' else station);positions.append(projected_geometry_station(target,point.coords[0]))
   start,end=sorted(positions)
   if end-start>1e-6:targets.append({'lane_id':target.get('id'),'start_m':start,'end_m':end})
  if not targets:raise ValueError('source service range has no physical lane '+str(row))
  return targets
 def catalog(self,source,identity):
  original=model.load(source);doc=copy.deepcopy(original);ledger=[];old_by={d['device_id']:d for d in original['devices']};new_by={d['device_id']:d for d in doc['devices']};pending=set(new_by)
  junctions={j.get('id'):j for j in self.new['root'].findall('junction')};tls={t.get('id') for t in self.new['root'].findall('tlLogic')}
  while pending:
   ready=[k for k in sorted(pending) if not new_by[k].get('parent_id') or new_by[k]['parent_id'] not in pending]
   if not ready:raise ValueError('cyclic infrastructure parent graph')
   for k in ready:
    d=new_by[k];old=old_by[k];anchor=d.get('anchor');parent=d.get('parent_id');signal=d.get('native_tls_id')
    if anchor:
     mapped=self.lane_anchor(anchor['lane_id'],anchor['station_m']);lane=self.new['lanes'][mapped['lane_id']];station=mapped['station_m']
     point=geometry_sample(lane,station);tangent=geometry_sample(lane,station+.1)[:2]-geometry_sample(lane,max(0.,station-.1))[:2]
     tangent=tangent/np.linalg.norm(tangent)
     # GD2 catalog lateral is positive to the right; station is geometric XYZ
     # arc length, independent of SUMO's logical simulation lane length.
     point[:2]+=float(anchor.get('lateral_m',0.))*np.array([tangent[1],-tangent[0]]);point[2]+=float(anchor.get('height_m',0.))
     d['position_xyz_m']=list(map(float,point));d['anchor']=dict(anchor,lane_id=mapped['lane_id'],station_m=station);kind='SOURCE_STATION_ANCHOR';details=mapped
    elif signal:
     if signal not in tls or signal not in junctions:raise ValueError('historical signal unavailable '+signal)
     j=junctions[signal];d['position_xyz_m']=[float(j.get(v,'0')) for v in ('x','y','z')];kind='RETAINED_NATIVE_TLS';details={'native_tls_id':signal,'controlled_lanes':sorted({self.new['byindex'][c.get('from'),c.get('fromLane')].get('id') for c in self.new['connections'] if c.get('tl')==signal})}
    elif parent:
     if parent not in new_by:raise ValueError('missing infrastructure parent '+parent)
     delta=np.array(old['position_xyz_m'])-np.array(old_by[parent]['position_xyz_m']);d['position_xyz_m']=(np.array(new_by[parent]['position_xyz_m'])+delta).tolist();kind='INHERITED_PARENT_POSITION';details={'parent_id':parent,'relative_xyz_m':delta.tolist()}
    else:
     point=np.array(old['position_xyz_m']);x,y=self.reproject.transform(*(point[:2]-self.oldoffset));d['position_xyz_m']=[x+self.offset[0],y+self.offset[1],point[2]];kind='GEOGRAPHIC_MODEL_POSITION';details={'vertical_provenance':old.get('provenance')}
    ranges=[]
    if signal:
     ranges=[{'lane_id':lid,'start_m':0.,'end_m':float(geometry_stations(self.new['lanes'][lid])[1][-1])} for lid in details['controlled_lanes']]
    else:
     for row in old.get('lane_segment_refs',[]):ranges+=self.lane_ranges(row)
    d['lane_segment_refs']=ranges;ledger.append({'device_id':k,'mapping':kind,'details':details,'old_position_xyz_m':old['position_xyz_m'],'new_position_xyz_m':d['position_xyz_m'],'source_lane_segment_refs':old.get('lane_segment_refs',[]),'target_lane_segment_refs':ranges});pending.remove(k)
  links=[]
  for device in doc['devices']:
   for capability in device['capability_set']:
    for target in device['lane_segment_refs']:links.append({'resource_id':device['device_id'],'capability':capability,'target':target})
  links.sort(key=lambda row:__import__('json').dumps(row,sort_keys=True,separators=(',',':')))
  doc['schema_version']=2
  doc['service_links']=links;doc['source_provenance']={'path':str(source),'sha256':model.sha(source),'config_revision':original['config_revision'],'config_hash':original['config_hash']};doc['map_identity']=identity;doc['config_revision']='native-derived-'+model.digest({'source':model.sha(source),'identity':identity})[:20];doc.pop('config_hash',None);doc['config_hash']=model.digest(doc)
  return doc,{'devices':len(ledger),'source_service_links':len(original['service_links']),'target_service_links':len(links),'device_ledger':ledger,'source_sha256':model.sha(source),'source_identity':original['map_identity']}


def validate_catalog(doc,source,net):
 original=model.load(source);old={d['device_id']:d for d in original['devices']};new={d['device_id']:d for d in doc['devices']}
 if len(new)!=len(doc['devices']) or set(old)!=set(new):raise ValueError('source device inventory changed')
 if doc['source_provenance']['sha256']!=model.sha(source):raise ValueError('catalog source identity changed')
 if doc['config_hash']!=model.digest({k:v for k,v in doc.items() if k!='config_hash'}):raise ValueError('derived catalog hash')
 changed={'position_xyz_m','anchor','lane_segment_refs'};ranges=0;tls_count=0;anchors=0
 for key,device in new.items():
  if {k:v for k,v in device.items() if k not in changed}!={k:v for k,v in old[key].items() if k not in changed}:raise ValueError('non-placement source device fields changed: '+key)
  for row in device['lane_segment_refs']:
   if row['lane_id'] not in net['lanes']:raise ValueError('unmapped device lane')
   length=geometry_stations(net['lanes'][row['lane_id']])[1][-1]
   if not 0<=row['start_m']<row['end_m']<=length+1e-6:raise ValueError('device range exceeds native geometry')
   ranges+=1
  anchor=device.get('anchor')
  if anchor:
   lane=net['lanes'][anchor['lane_id']];s=anchor['station_m'];p=geometry_sample(lane,s);a=geometry_sample(lane,max(0.,s-.1));b=geometry_sample(lane,s+.1);t=b[:2]-a[:2];t/=np.linalg.norm(t);p[:2]+=anchor['lateral_m']*np.array([t[1],-t[0]]);p[2]+=anchor['height_m']
   if np.linalg.norm(p-np.array(device['position_xyz_m']))>1e-4:raise ValueError('device native anchor mismatch')
   anchors+=1
  if device.get('native_tls_id'):
   signal=device['native_tls_id'];controlled={net['byindex'][c.get('from'),c.get('fromLane')].get('id') for c in net['connections'] if c.get('tl')==signal}
   if {r['lane_id'] for r in device['lane_segment_refs']}!=controlled:raise ValueError('remapped TLS controlled lanes mismatch')
   tls_count+=1
  if device['subtype'].endswith('_UAV'):
   if device['position_xyz_m']!=new[device['parent_id']]['position_xyz_m']:raise ValueError('undeployed UAV parent placement changed')
 expected=[{'resource_id':d['device_id'],'capability':c,'target':r} for d in new.values() for c in d['capability_set'] for r in d['lane_segment_refs']]
 if sorted(map(model.digest,expected))!=sorted(map(model.digest,doc['service_links'])):raise ValueError('derived service link inventory mismatch')
 return {'source_devices':len(old),'mapped_devices':len(new),'anchors_checked':anchors,'tls_bindings_checked':tls_count,'ranges_checked':ranges,'service_links_checked':len(expected),'missing':0,'ambiguous':0}


def derive(workspace,setup,folder,manifest,canonical,out,*,profiles=None,event_cases=None):
 """Remap all applicable protected inputs, binding outputs to final native."""
 from .historical import history
 out=Path(out);out.mkdir(parents=True,exist_ok=True);key=manifest['map_key']
 if model.sha(folder/'compile/network.net.xml')!=manifest['network_sha256']:raise ValueError('remap final native identity')
 # Scenario remapping reads the canonical axes and final pinned network.
 # A source ledger is useful for generated junction aliases when published.
 ledger_name='source/source_ledger.json'
 if ledger_name in manifest['files']:
  if model.sha(folder/ledger_name)!=manifest['files'][ledger_name]:raise ValueError('remap source ledger identity')
  ledger=model.load(folder/ledger_name)
 else:
  ledger={'way_nodes':{w['id']:w['nodes'] for w in canonical['ways']},'nodes':{}}
 inputs=list((workspace/'scenarios/demand'/key).glob('*'))+[workspace/'config/infrastructure/gd2-b1'/(key+'.json')]
 events=[p for p in (workspace/'scenarios/events').glob('*/plan.json') if model.load(p)['map_key']==key]
 if event_cases is not None:events=[p for p in events if p.parent.name in event_cases]
 for p in events:inputs+=list(p.parent.glob('*'))
 protected={str(p):model.sha(p) for p in inputs if p.is_file()}
 old,_,history_provenance=history(workspace,key);net=native.read_net(folder/'compile/network.net.xml');policy=model.load(folder/'geometry/route_policy.json')
 mapper=Remapper(old,net,canonical,ledger,policy,net_path=folder/'compile/network.net.xml')
 source=workspace/'scenarios/demand'/key;source_od=model.load(source/'od.json');mapper.bounds=source_od['bounds_m'];dest=out/'demand';dest.mkdir(exist_ok=True)
 identity={k:manifest[k] for k in ('map_key','revision','network_sha256')};identity['manifest_sha256']=model.sha(folder/'manifest.json')
 reports=[]
 for route in sorted(source.glob('*.rou.xml')):
  if profiles is not None and route.name.removesuffix('.rou.xml') not in profiles:continue
  report=mapper.route_file(route,dest/route.name);reports.append(report)
  if report['failures']:raise ValueError('demand remap rejected: '+str(report['failures'][:3]))
 model.save(out/'demand_admissions.json',reports)
 od=copy.deepcopy(source_od)
 for row in od['routes']:
  path=mapper.admitted_route(row['edges'],'passenger' if row['kind']=='car' else row['kind']);row['source_edges']=row['edges'];row['source_origin']=row['origin'];row['source_destination']=row['destination'];row.update(edges=path,origin=path[0],destination=path[-1])
 for row in od.get('same_od_detours',[]):
  for field in ('edges','base','detour','route'):
   if isinstance(row.get(field),list) and row[field]:row[field]=mapper.admitted_route(row[field],'passenger' if row.get('kind','car')=='car' else row['kind'])
 od['source_provenance']={'sha256':model.sha(source/'od.json'),'coverage':source_od['coverage'],'coordinate_reference':'protected historical native grid; source identity retained through split edges'};od['native_identity']=identity;model.save(dest/'od.json',od)
 b0=model.load(source/'b0.json');source_b0=copy.deepcopy(b0);b0['source_provenance']={'sha256':model.sha(source/'b0.json'),'reference':source_b0};b0['native_identity']=identity;b0['network_sha256']=identity['network_sha256'];b0['revision']=identity['revision']
 b0['signal_programs']=[{'id':t.get('id'),'program':t.get('programID'),'offset_s':float(t.get('offset','0')),'phases':[{'duration_s':float(p.get('duration')),'state':p.get('state')} for p in t.findall('phase')]} for t in net['root'].findall('tlLogic')];model.save(dest/'b0.json',b0)
 profiles=model.load(source/'profiles.json');profiles['source_provenance']={'sha256':model.sha(source/'profiles.json')};profiles.update(native_identity=identity,revision=identity['revision'],network_sha256=identity['network_sha256'],map_manifest_sha256=identity['manifest_sha256'],b0_sha256=model.sha(dest/'b0.json'),od_sha256=model.sha(dest/'od.json'),route_policy_sha256=model.sha(folder/'geometry/route_policy.json'))
 admitted={Path(r['source']).name.removesuffix('.rou.xml') for r in reports}
 profiles['profiles']={name:row for name,row in profiles['profiles'].items() if name in admitted}
 for name,row in profiles['profiles'].items():row['source_sha256']=row['sha256'];row['sha256']=model.sha(dest/(name+'.rou.xml'))
 model.save(dest/'profiles.json',profiles)
 event_reports=[]
 for source_plan in events:
  plan=model.load(source_plan);original=copy.deepcopy(plan);event_dest=out/'events'/plan['case'];event_dest.mkdir(parents=True,exist_ok=True);actions=[];action_ledger=[]
  for action in plan['actions']:
   lid=action['lane_id'];ranges=mapper.lane_ranges({'lane_id':lid,'start_m':0.,'end_m':float(geometry_stations(old['lanes'][lid])[1][-1])})
   targets=sorted({r['lane_id'] for r in ranges})
   for target in targets:actions.append(dict(action,lane_id=target))
   action_ledger.append({'source_action':action,'target_lanes':targets})
  unique={model.digest(a):a for a in actions};plan['actions']=list(unique.values());plan['full_closed_edges']=sorted({e for old_edge in plan['full_closed_edges'] for e in mapper.edges(old_edge,'passenger')});plan['queue_corridor']=[e for old_edge in plan['queue_corridor'] for e in mapper.edges(old_edge,'passenger')]
  arms=[]
  for arm in ('b0','event'):
   report=mapper.route_file(source_plan.parent/(arm+'.rou.xml'),event_dest/(arm+'.rou.xml'))
   if report['failures']:raise ValueError('event demand remap rejected')
   arms.append(report)
  paired=[ET.parse(event_dest/(arm+'.rou.xml')).getroot().findall('vehicle') for arm in ('b0','event')]
  for a,b in zip(*paired,strict=True):
   if a.attrib!=b.attrib:raise ValueError('paired event demand schedule/class changed')
   pa,pb=a.find('route').get('edges').split(),b.find('route').get('edges').split()
   if (pa[0],pa[-1])!=(pb[0],pb[-1]):raise ValueError('paired event OD changed')
  plan.update(native_identity=identity,revision=identity['revision'],network_sha256=identity['network_sha256'],map_manifest_sha256=identity['manifest_sha256'],route_sha256={arm:model.sha(event_dest/(arm+'.rou.xml')) for arm in ('b0','event')},source_provenance={'sha256':model.sha(source_plan),'original_plan':original},action_ledger=action_ledger)
  model.save(event_dest/'plan.json',plan);event_reports.append({'case':plan['case'],'arms':arms,'source_actions':len(original['actions']),'mapped_actions':len(plan['actions']),'start_s':plan['start_s'],'end_s':plan['end_s'],'horizon_s':plan['horizon_s']})
 catalog_source=workspace/'config/infrastructure/gd2-b1'/(key+'.json');catalog,device_ledger=mapper.catalog(catalog_source,identity);devices=validate_catalog(catalog,catalog_source,net);model.save(out/'infrastructure.json',catalog);model.save(out/'device_mapping.json',device_ledger)
 model.save(out/'endpoint_ledger.json',mapper.endpoint_ledger);model.save(out/'route_corrections.json',mapper.route_audit);model.save(out/'source_edge_mapping.json',mapper.edge_map)
 if protected!={str(p):model.sha(Path(p)) for p in protected}:raise ValueError('protected scenario source changed')
 report={'native_identity':identity,'historical_provenance':history_provenance,'demand_profiles':len(reports),'demand_vehicles':sum(r['vehicles'] for r in reports),'od_routes':len(od['routes']),'events':event_reports,'devices':devices,'endpoint_corrections':len(mapper.endpoint_ledger),'protected_inputs_verified':protected,'calibration':source_b0['calibration'],'scope':'full protected M01/M02 demand/OD/profile/event/device remap; synthetic provenance retained; live execution is verified separately'}
 model.save(out/'remap.json',report)
 files={p.relative_to(out).as_posix():model.sha(p) for p in out.rglob('*') if p.is_file() and p.name!='manifest.json'};model.save(out/'manifest.json',{'native_identity':identity,'implementation_sha256':model.sha(Path(__file__)),'files':files})
 return report


def main():
 from argparse import ArgumentParser
 from maps import registry

 parser=ArgumentParser(description='Admit official demand against a published native map')
 parser.add_argument('--setup',type=Path,required=True)
 parser.add_argument('--map',choices=tuple(registry.MAPS),required=True)
 args=parser.parse_args()
 root=Path(__file__).resolve().parents[2]
 setup=args.setup.resolve()
 registry.scenario_catalog(root)
 entry=registry.catalog(root)['maps'][args.map]
 folder,manifest=registry.native_package(setup,entry)
 pin=entry['canonical']
 canonical=registry.resolve_path(setup/'Data/Compiled'/pin['revision'],pin['path'])
 if (model.sha(canonical.parent.parent/'manifest.json')!=pin['manifest_sha256']
     or model.sha(canonical)!=manifest['identity']['canonical_sha256']):
  raise ValueError('canonical identity differs from the native build')
 out=setup/'Data/Runtime'/('scenario-'+manifest['revision'])
 if out.exists():
  parser.error(f'derived destination already exists: {out}')
 selection=dict(profiles={'low','normal','peak'},event_cases=set()) if args.map=='m01' else {}
 derive(root,setup,folder,manifest,model.load(canonical),out,**selection)
 print(out)


if __name__=='__main__':
 main()
