from collections import defaultdict,Counter
import xml.etree.ElementTree as ET
import random,math,json
import numpy as np
import networkx as nx
from .common import *
from .extract import select
from .geometry import layer
from .event_engine import EventEngine
CLASSES=('passenger','motorcycle','bus','truck')
PROFILES={'low':300,'normal':700,'peak':1200,'saturated':1800}
def allowed(lane,cls):
    return (not lane.get('allow') or 'all' in lane.get('allow','').split() or cls in lane.get('allow','').split()) and 'all' not in lane.get('disallow','').split() and cls not in lane.get('disallow','').split()
def osm_id(s):
    # Netconvert keeps the source way ID, direction prefix and split suffix.
    return s.lstrip('-').split('#',1)[0]
def compile_native(folder,home):
    run([binary(home,'netconvert'),'--osm-files',folder/'roads.osm','--output-file',folder/'network.net.xml','--osm.elevation','true','--osm.layer-elevation','0','--geometry.remove','true','--no-turnarounds','true','--junctions.join','false','--tls.guess','false','--tls.default-type','static','--output.street-names','true','--output.original-names','true','--precision','5'],folder/'netconvert.log',900)
    root=ET.parse(folder/'network.net.xml').getroot()
    need(root.tag=='net','SUMO net missing')
    return root
def graph(root,cls,blocked=()):
    E={e.get('id'):e for e in root.findall('edge') if e.get('function','normal')=='normal' and not e.get('id','').startswith(':')}
    G=nx.DiGraph();blocked=set(blocked)
    all_lanes={l.get('id'):l for e in root.findall('edge') for l in e.findall('lane') if l.get('id')}
    def usable(l):return l is not None and l.get('id') not in blocked and allowed(l,cls)
    lanes={id:{l.get('index'):l for l in e.findall('lane')} for id,e in E.items()}
    for id,ls in lanes.items():
        if any(usable(l) for l in ls.values()):G.add_node(id,length=max(float(l.get('length')) for l in ls.values() if usable(l)))
    for c in root.findall('connection'):
        a,b=c.get('from'),c.get('to')
        if a not in G or b not in G:continue
        if not usable(lanes[a].get(c.get('fromLane'))) or not usable(lanes[b].get(c.get('toLane'))):continue
        via=c.get('via')
        if via and not usable(all_lanes.get(via)):continue
        G.add_edge(a,b,weight=G.nodes[b]['length'])
    return G,E

def path_length(G,path):return sum(G.nodes[e]['length'] for e in path)

def through_routes(G,target,existing=(),limit=12):
    """Simple directed paths through target. Extend upstream paths without
    revisiting their edges; do not discard all paths using overlapping trees."""
    if target not in G:return []
    result=[];seen=set()
    def add(p):
        p=tuple(p)
        if target in p and len(p)>=2 and len(p)==len(set(p)) and all(G.has_edge(a,b) for a,b in zip(p,p[1:])) and p not in seen:
            seen.add(p);result.append(p)
    for p in existing:
        if target in p:add(p)
    back=nx.single_source_dijkstra_path(G.reverse(copy=False),target,cutoff=1200,weight='weight')
    parents=sorted(back.values(),key=lambda p:(abs(path_length(G,p)-G.nodes[target]['length']-120),len(p),tuple(p)))
    # Include target-start routes, so the demand actually exercises the target.
    for rev in [[target]]+parents[:32]:
        upstream=list(reversed(rev));excluded=set(upstream[:-1])
        F=nx.subgraph_view(G,filter_node=lambda n:n not in excluded)
        forward=nx.single_source_dijkstra_path(F,target,cutoff=1800,weight='weight')
        choices=sorted(forward.values(),key=lambda p:(-min(path_length(G,p),700),len(p),tuple(p)))
        for p in choices[:3]:add(upstream+p[1:])
        if len(result)>=limit:break
    if not result:
        for a in sorted(G.predecessors(target)):
            if a!=target:add([a,target])
        for b in sorted(G.successors(target)):
            if b!=target:add([target,b])
    return sorted(result,key=lambda p:(len(p)<3,path_length(G,p)<200,p[0]!=target,abs(path_length(G,p)-650),p))[:limit]

def edge_source_ids(edge):
    ids={osm_id(edge.get('id',''))}
    for p in list(edge.findall('param'))+[p for l in edge.findall('lane') for p in l.findall('param')]:
        if p.get('key')=='origId':
            ids.update(osm_id(x) for x in p.get('value','').replace(',',' ').split())
    return ids

def choose_event(root,case,names,source,graphs,pools):
    ways={str(w['id']):w for w in source['ways'] if any(match(w['tags'],name) for name in names)}
    candidates=[]
    for edge in graphs['passenger'][1].values():
        ids=edge_source_ids(edge)&ways.keys()
        native_name=edge.get('name','')
        if not ids and not any(match({'name':native_name},n) for n in names):continue
        ranks=[i for i,n in enumerate(names) if any(match(ways[id]['tags'],n) for id in ids) or match({'name':native_name},n)]
        rank=min(ranks,default=len(names));eid=edge.get('id')
        if eid not in graphs['passenger'][0]:continue
        lanes=[l for l in edge.findall('lane') if allowed(l,'passenger') and float(l.get('speed'))>4 and float(l.get('length'))>=20]
        if not lanes:continue
        if not graphs['passenger'][0].in_degree(eid) and not graphs['passenger'][0].out_degree(eid):continue
        candidates.append((rank,-max(float(l.get('length')) for l in lanes),eid,edge,lanes,sorted(ids)))
    need(candidates,case+' has no connected source-backed event lane; names='+str(names))
    for _,__,eid,edge,lanes,ids in sorted(candidates,key=lambda row:row[:3]):
        focus={}
        for cls in pools:
            routes=through_routes(graphs[cls][0],eid,pools[cls])
            if routes:focus[cls]=routes
        if 'passenger' not in focus:continue
        lane=max(lanes,key=lambda l:(float(l.get('length')),l.get('id')))
        action=dict(kind='speed_cap',lane_id=lane.get('id'),speed_mps=round(float(lane.get('speed'))*.35,3))
        policy='MODELED_SPEED_RESTRICTION'
        # Partial closure only when all modeled class edge movements survive.
        if case in ('construction','diff','highway'):
            for l in sorted(lanes,key=lambda l:int(l.get('index','0'))):
                classes=[cls for cls in CLASSES if allowed(l,cls)]
                ok=True
                for cls in classes:
                    base=graphs[cls][0]
                    if eid not in base:continue
                    if not any(o.get('id')!=l.get('id') and allowed(o,cls) for o in edge.findall('lane')):ok=False;break
                    restricted,_=graph(root,cls,[l.get('id')])
                    if eid not in restricted or set(base.predecessors(eid))!=set(restricted.predecessors(eid)) or set(base.successors(eid))!=set(restricted.successors(eid)):
                        ok=False;break
                if ok:
                    action=dict(kind='class_close',lane_id=l.get('id'),classes=classes)
                    policy='MODELED_PARTIAL_LANE_CLOSURE';lane=l;break
        return edge,lane,action,focus,dict(source_way=ids[0] if ids else osm_id(eid),source_way_candidates=ids,target_edge=eid,target_name=edge.get('name',''),candidate_count=len(candidates),policy=policy)
    raise ValueError(case+' no legal passenger route through any of '+str(len(candidates))+' source-backed candidates')

def route_pool(G,rng,count=100):
    comps=sorted(nx.strongly_connected_components(G),key=len,reverse=True)
    need(comps and len(comps[0])>=5,'No usable strongly connected route component')
    S=G.subgraph(comps[0]);ids=sorted(S)
    result=[];used=set()
    for a in rng.sample(ids,min(100,len(ids))):
        paths=nx.single_source_dijkstra_path(S,a,cutoff=4500,weight='weight')
        end=[b for b,p in paths.items() if 4<=len(p)<=100 and sum(S.nodes[e]['length'] for e in p)>=350]
        if not end:continue
        for b in rng.sample(end,min(3,len(end))):
            p=tuple(paths[b])
            if p not in used:used.add(p);result.append(p)
        if len(result)>=count:break
    need(result,'no OD routes')
    return result[:count],{'edges':len(G),'largest_scc':len(S),'fraction':len(S)/max(len(G),1),'components':len(comps)}
def route_xml(path,pools,rate,seed=101,focus=None,plan=None,root=None):
    rng=random.Random(seed)
    rt=ET.Element('routes')
    spec={'passenger':(4.5,1.8),'motorcycle':(2.,.8),'bus':(10.,2.5),'truck':(8.,2.5)}
    for c in pools:
        l,w=spec[c];ET.SubElement(rt,'vType',id='car' if c=='passenger' else c,vClass=c,length=str(l),width=str(w),sigma='0.5')
    choices=[c for c in ('passenger','motorcycle','motorcycle','passenger','bus','truck') if c in pools]
    target=plan['target']['target_edge'] if plan else None
    action=plan['actions'][0] if plan else None
    closure=bool(action and action['kind']=='class_close')
    target_lanes={l.get('index'):l for e in root.findall('edge') if e.get('id')==target for l in e.findall('lane')} if plan is not None else {}
    connections=defaultdict(set)
    if plan is not None:
        for x in root.findall('connection'):
            if x.get('from')==target:connections[x.get('to')].add(x.get('fromLane'))
    focused_departure=False
    for i in range(max(10,round(rate*900/3600))):
        c=choices[i%len(choices)];depart=i*3600/rate
        first_active=bool(plan and plan['start_s']<=depart<plan['end_s'] and not focused_departure)
        if first_active:c='passenger'
        selected=(focus or {}).get(c,[]) if i%3==0 or first_active else []
        if plan and depart<plan['start_s']:
            # Same baseline/event demand. No pre-event vehicle can occupy the
            # soon-to-close lane, which avoids timing-dependent drain failure.
            selected=[]
            available=[p for p in pools[c] if target not in p]
            if not available:available=[p for p in pools['passenger'] if target not in p];c='passenger'
            need(available,'no pre-event route outside target')
        else:available=pools[c]
        depart_lane='best'
        if first_active and selected:
            # Prefer target-start with an explicit valid native lane, exercising
            # the intervention during the smoke window rather than far upstream.
            candidates=[]
            for p in selected:
                if p[0]!=target:continue
                for idx in sorted(connections.get(p[1],set()),key=int):
                    l=target_lanes.get(idx)
                    if l is None or not allowed(l,c):continue
                    if closure and l.get('id')==action['lane_id']:continue
                    candidates.append((l.get('id')!=action['lane_id'] if not closure else False,p,idx))
            if candidates:
                _,route,depart_lane=min(candidates)
            else:route=rng.choice(selected)
            focused_departure=True
        else:
            route=rng.choice(selected or available)
            if closure and route[0]==target:
                valid=[idx for idx in connections.get(route[1],set()) if idx in target_lanes and allowed(target_lanes[idx],c) and target_lanes[idx].get('id')!=action['lane_id']]
                if valid:depart_lane=min(valid,key=int)
        v=ET.SubElement(rt,'vehicle',id=f'v{i}',type='car' if c=='passenger' else c,depart=f'{depart:.2f}',departLane=depart_lane,departSpeed='max')
        ET.SubElement(v,'route',edges=' '.join(route))
    ET.ElementTree(rt).write(path,encoding='utf-8',xml_declaration=True)
def demand_events(folder,root,key,source):
    pools={};counts={};graphs={c:graph(root,c) for c in CLASSES}
    for c,(G,E) in graphs.items():
        if len(G)<5:
            need(c not in ('passenger','motorcycle'),key+' missing '+c+' network')
            continue
        try:pools[c],counts[c]=route_pool(G,random.Random(101))
        except ValueError:
            if c in ('passenger','motorcycle'):raise
    (folder/'profiles').mkdir(exist_ok=True)
    for name,rate in PROFILES.items():route_xml(folder/'profiles'/f'{name}.rou.xml',pools,rate)
    import shutil
    shutil.copyfile(folder/'profiles/normal.rou.xml',folder/'demand.rou.xml')
    events={};meta={}
    for case,names in REGIONS[key]['events'].items():
        e,l,action,focus,target=choose_event(root,case,names,source,graphs,pools)
        plan=dict(case=case,map_id=REGIONS[key]['id'],revision=REV,network_sha256=sha(folder/'network.net.xml'),start_s=5.,end_s=15.,teleport_wait_s=-1,actions=[action],full_closed_edges=[],preclosure_vehicle_ids=[],diverted_vehicle_ids=[],scope=target['policy'],source_way=target['source_way'],target=target)
        d=folder/'events'/case;d.mkdir(parents=True,exist_ok=True);write(d/'plan.json',plan)
        route_xml(d/'b0.rou.xml',pools,PROFILES['normal'],focus=focus,plan=plan,root=root)
        shutil.copyfile(d/'b0.rou.xml',d/'event.rou.xml')
        vehicles=ET.parse(d/'event.rou.xml').getroot().findall('vehicle')
        focused=[v for v in vehicles if target['target_edge'] in v.find('route').get('edges','').split()]
        need(focused,case+' generated no focused vehicles')
        events[case]=plan;meta[case]=sorted({str(w['id']) for w in source['ways'] if any(match(w['tags'],name) for name in names)})
        print('[PASS event route]',key,case,target['target_edge'],action['kind'],len(focused),'focused vehicles',flush=True)
    # Validate every emitted vehicle against class-specific native connection graph.
    for path in [*sorted((folder/'profiles').glob('*.rou.xml')), *sorted((folder/'events').glob('*/*.rou.xml'))]:
        for v in ET.parse(path).getroot().findall('vehicle'):
            cls='passenger' if v.get('type')=='car' else v.get('type')
            G=graphs[cls][0];p=v.find('route').get('edges').split()
            need(len(p)>=2 and all(x in G for x in p) and all(G.has_edge(a,b) for a,b in zip(p,p[1:])),f'invalid native route {path.name} {v.get("id")}')
    write(folder/'event_metadata.json',{'named_anchor_ways':meta,'events':events,'revision':REV})
    # Source-backed scenario and config; no stale R2 paths.
    cfg=ET.Element('configuration');inp=ET.SubElement(cfg,'input');ET.SubElement(inp,'net-file',value='network.net.xml');ET.SubElement(inp,'route-files',value='demand.rou.xml')
    ET.ElementTree(cfg).write(folder/'simulation.sumocfg',encoding='utf-8',xml_declaration=True)
    write(folder/'scenario.json',dict(schema_version=1,map_id=REGIONS[key]['id'],map_revision=REV,config_file='simulation.sumocfg',step_ms=100,seed=101))
    return {'route_graphs':counts,'route_pool':{k:len(v) for k,v in pools.items()},'profiles':PROFILES,'events':list(events),'tls':len({x.get('id') for x in root.findall('tlLogic')})}
def smoke(folder,home):
    import traci
    results={}
    # All profiles/event arms are loaded independently by native SUMO, with
    # route steps=0 (entire demand), no ignore-route-errors/repair.
    configs={p.stem.split('.')[0]:(p,None) for p in sorted((folder/'profiles').glob('*.rou.xml'))}
    for p in sorted((folder/'events').glob('*/plan.json')):
        configs[p.parent.name+'-b0']=(p.parent/'b0.rou.xml',None)
        configs[p.parent.name+'-event']=(p.parent/'event.rou.xml',read(p))
    for name,(route,plan) in configs.items():
        cmd=[str(binary(home,'sumo')),'-c',str(folder/'simulation.sumocfg'),'--route-files',str(route),'--route-steps','0','--ignore-route-errors','false','--step-length','0.1','--no-step-log','true','--time-to-teleport','-1','--seed','101','--log',str(folder/f'smoke-{name}.log')]
        # TraCI starts the real executable; stop in finally.
        label='rebuild-a-'+folder.name+'-'+name
        traci.start(cmd,label=label)
        c=traci.getConnection(label);peak=0;departed=0;activated=False;restored=False;original={};frames=0;collisions=0
        try:
            event=EventEngine(c,plan,'event') if plan else None
            signals=c.trafficlight.getIDList();target_visits=set()
            for j in range(250 if plan or name=='normal' else 150):
                if event:
                    event.advance(c.simulation.getTime())
                    activated=event.active_s is not None;restored=event.restored_s is not None
                c.simulationStep();frames+=1;peak=max(peak,c.vehicle.getIDCount());departed+=c.simulation.getDepartedNumber();collisions+=c.simulation.getCollidingVehiclesNumber()
                need(c.simulation.getStartingTeleportNumber()==0,'native teleport')
                if j%10==0 or j==0:
                    for id in signals:
                        need(bool(c.trafficlight.getRedYellowGreenState(id)),'native TLS readback')
                if event and event.phase=='ACTIVE':
                    target=plan['target']['target_edge'];target_visits.update(c.edge.getLastStepVehicleIDs(target))
            need(peak>0 and departed>0,'no actual native vehicles')
            if plan:need(activated and restored,'event activation/restoration not exercised')
            need(collisions==0,'native collisions')
        finally:c.close()
        results[name]={'steps':frames,'peak_vehicles':peak,'departed':departed,'event_activated':activated,'event_restored':restored,'collisions':collisions,'event_target_vehicles':len(target_visits)}
        print('[PASS native]',folder.name,name,results[name],flush=True)
    return results
