"""B4 source-backed network revision; no online extraction or inferred turns."""
import collections, gzip, hashlib, heapq, json, math, shutil, subprocess, xml.etree.ElementTree as ET
from pathlib import Path
from scripts import prepare_gd1b2 as b2, prepare_gd1b3 as b3
from scripts.gd1b2_render_geometry import network_ledger
MAPS={'m01':'dn-urban-arterial','m02':'dn-hoaxuan-construction','m03':'dn-hanriver-event','m04':'dn-tuyloan-incident'}
NAMES={'m01': ['tran cao van','dien bien phu','nguyen tri phuong','nguyen van linh','duy tan','nguyen huu tho','le dinh ly','le do','ly thai to','ham nghi','ton duc thang','truong chinh','hoang thi loan'], **{k:v['required']+v['anchors'] for k,v in b2.MAPS.items()}}
REQ={'m01':['tran cao van','dien bien phu','nguyen tri phuong','nguyen van linh','duy tan'],**{k:v['required'] for k,v in b2.MAPS.items()}}
BOUNDS={'m01':(16.042,108.169,16.074,108.222),**{k:v['bbox'] for k,v in b2.MAPS.items()}}
req=b2.req

def old_source(folder):return folder/('m01-candidate.osm' if folder.parent.name==MAPS['m01'] else 'source.osm')
def tags(w):return b2.tags(w)
def choose(key,raw,old,profile=0):
    r,d,_=b2.osm_index(raw); W=d['way'];N=d['node'];T={k:tags(w) for k,w in W.items()}; R={k:b2.refs(w) for k,w in W.items()}; xy={k:(float(v.get('lon')),float(v.get('lat'))) for k,v in N.items()}; names={k:b2.norm(t.get('name','')) for k,t in T.items()}
    oldnet=b2.xml(old/'network.net.xml','net'); oldways={b2.source_id(e.get('id')) for e in oldnet.findall('edge') if not e.get('id').startswith(':')};oldxml=b2.xml(old_source(old),'osm');oldselected={w.get('id') for w in oldxml.findall('way')};req(oldselected<=set(W),'source snapshot lacks old way IDs')
    eligible={k for k,t in T.items() if b3.eligible(t)}; oldprobe={b2.source_id(e) for v in b2.xml(old/'demand.rou.xml','routes').findall('vehicle') for e in v.find('route').get('edges').split()};req(oldprobe<=eligible,'old probe source not eligible')
    oldledger=b2.read(old/'candidate_manifest.json');req(b2.sha(raw)==b2.read(old/'manifest.json')['source']['sha256'],'raw archive digest differs from accepted source'); groups={};anchor=None
    if key!='m04':
        s,w,n,e=BOUNDS[key]
        def inside(k):return any(w<=xy[x][0]<=e and s<=xy[x][1]<=n for x in R[k])
        # M01 expands the main-road envelope. M02/03 preserve accepted backbone and
        # complete named corridor source segments; unrelated side streets not added.
        core={k for k in eligible if (k in oldselected and T[k]['highway'] in b2.MAJOR) or (inside(k) and ((names[k] in NAMES[key] and (key!='m01' or T[k]['highway'] in b2.MAJOR)) or (key=='m01' and profile!=2 and T[k]['highway'] in b2.MAJOR)))}
        if key=='m01':
            core|={k for k in eligible if names[k]=='tran cao van' and T[k]['highway'] in b2.MAJOR}
            for label,ids in oldledger['groups'].items():groups[label]=sorted(set(ids)&eligible);core.update(groups[label])
        else:
            for label,aliases in [('main',b2.MAPS[key]['bridge']),('alternate',b2.MAPS[key]['alternate'])]:
                ids={k for k in eligible if names[k] in aliases and T[k].get('bridge') not in (None,'no') and (inside(k) or k in oldselected)};req(ids,'missing source bridge '+label);groups[label]=sorted(ids);core.update(ids)
        required={name:sorted(k for k in core if names[k]==name) for name in REQ[key]};req(all(required.values()),'missing required road names '+str(required))
    else:
        a,_,_=b3.source_anchor(d);anchor=a;cx,cy=b3.xy((a['lon'],a['lat']))
        def inside(k):return any(-8500<=b3.xy(xy[x])[0]-cx<=4000 and -3500<=b3.xy(xy[x])[1]-cy<=6500 for x in R[k])
        Q={k for k in eligible if b3.ql14b(T[k]) and (inside(k) or k in oldselected)};H={k for k in eligible if b3.motorway(T[k]) and (inside(k) or k in oldselected)}
        # Follow the actual highway alignment west of the previous rectangular cut.
        # Keep only motorway components touching the accepted motorway, not distant roads.
        oldH=set(oldledger['corridors']['motorway']);touch={x for k in oldH for x in R[k]}; keep=set(oldH)
        while True:
            more={k for k in H-keep if touch.intersection(R[k])}
            if not more:break
            keep|=more;touch.update(x for k in more for x in R[k])
        H=keep; links={k for k in eligible if b3.ramp(T[k]) and (inside(k) or k in oldselected)}-Q-H; ramps=set();touch={x for k in H for x in R[k]}
        while True:
            more={k for k in links-ramps if touch.intersection(R[k])}
            if not more:break
            ramps|=more;touch.update(x for k in more for x in R[k])
        core=Q|H|ramps|{k for k in oldselected&eligible if T[k]['highway'] in b2.MAJOR};groups={'ql14b':sorted(Q),'motorway':sorted(H),'ramps':sorted(ramps)};required={}
    core|=oldprobe
    # Keep public roundabouts touching the core; complete source relation members
    # remain auditable even when omitted from the simulated network.
    nodeways=collections.defaultdict(set)
    for k in eligible:
        for x in R[k]:nodeways[x].add(k)
    for _ in range(4):
        add={k for x in {n for k in core for n in R[k]} for k in nodeways[x] if T[k].get('junction')=='roundabout'}-core
        if not add:break
        core|=add
    # Select local connectors by source-node shortest paths between backbone gateways.
    # A local dead end cannot connect distinct gateways. Old representative probe ways
    # are protected; no claim about actual residential OD until C1.
    local={k for k in oldselected&eligible if k not in core and T[k]['highway'] in ('residential','unclassified','living_street','service')}
    core_nodes={x for k in core for x in R[k]}; graph=collections.defaultdict(list)
    for k in sorted(local):
        for a,b in zip(R[k],R[k][1:]):
            distance=math.dist(b3.xy(xy[a]),b3.xy(xy[b]));
            if distance>0:graph[a].append((b,distance,k));graph[b].append((a,distance,k))
    gateways=set(graph)&core_nodes; connectors=set(); witness=[]
    for start in sorted(gateways):
        prev={start:None};dist={start:0.};heap=[(0.,start)];found=[]
        while heap:
            cost,x=heapq.heappop(heap)
            if cost!=dist[x]:continue
            if x!=start and x in gateways:
                found.append(x)
                if len(found)>= (2 if profile==0 else 4):break
                continue
            for y,weight,k in graph[x]:
                n=cost+weight
                if n<= (600 if profile==0 else 1200) and n<dist.get(y,float('inf')):dist[y]=n;prev[y]=(x,k);heapq.heappush(heap,(n,y))
        for end in found:
            x=end;path=[]
            while x!=start:x,k=prev[x];path.append(k)
            connectors.update(path);witness.append({'from_node':start,'to_node':end,'ways':list(reversed(path)),'length_m':round(dist[end],2)})
    selected=core|connectors
    # Profiles 0/1 differ only in bounded connector search. Profile 2 omits optional
    # newly introduced unnamed/nonpriority M01 backbone while preserving all accepted
    # major ways, named corridors, structures and original probe ways.
    # Components with no core are excluded, core is never silently dropped.
    rem=set(selected);components=[]
    while rem:
        first=min(rem);rem.remove(first);comp={first};q=[first]
        for k in q:
            for x in R[k]:
                for v in sorted(nodeways[x]&rem):rem.remove(v);q.append(v);comp.add(v)
        components.append(comp)
    selected=set().union(*(c for c in components if c&core));req(core<=selected,'core lost')
    nn={x for k in selected for x in R[k]};rels=[];included=[]
    for k,v in sorted(d['relation'].items()):
        t=tags(v);typ=t.get('type','');members=[m.attrib for m in v.findall('member')]
        if not (typ=='restriction' or typ.startswith('restriction:')):continue
        if not any(m['type']=='way' and m['ref'] in selected for m in members):continue
        rels.append(dict(id=k,tags=t,members=members))
        if all(m['type'] in ('way','node') and m['ref'] in (selected if m['type']=='way' else nn) for m in members):included.append(v)
    dest=ET.Element('osm',version='0.6',generator='ReFlux GD1B4 functional selection');dest.append(r.find('meta'))
    for k in sorted(nn):dest.append(N[k])
    for k in sorted(selected):dest.append(W[k])
    for v in included:dest.append(v)
    for el in dest:
        for attr in ('user','uid','changeset'):el.attrib.pop(attr,None)
    # Visual-only road context uses real source way points; not part of canonical topology.
    # Limit to the active envelope and eligible road ways; do not imply traffic permissions.
    visual=[]
    for k in sorted(eligible-selected):
        if inside(k):visual.append(dict(osm_way=k,highway=T[k]['highway'],name=T[k].get('name',''),lonlat=[list(xy[x]) for x in R[k]]))
    ledger=dict(required=required,groups=groups,core=sorted(core),connectors=sorted(connectors),connector_witnesses=witness,selected=sorted(selected),old_active=sorted(oldways),old_source=sorted(oldselected),added=sorted(selected-oldselected),removed=sorted(oldselected-selected),restriction_relations=rels,blocked_source_ways=sorted({m['ref'] for row in rels for m in row['members'] if m['type']=='way'}),profile=profile,source_sha256=b2.sha(raw),counts=dict(nodes=len(nn),ways=len(selected),relations=len(included)),components=sorted([len(c) for c in components],reverse=True),retained_extent=[min(xy[x][0] for x in nn),min(xy[x][1] for x in nn),max(xy[x][0] for x in nn),max(xy[x][1] for x in nn)])
    if key=='m04':ledger.update(anchor=anchor,anchor_nodes=sorted(nn,key=lambda k:(math.dist(b3.xy(xy[k]),(cx,cy)),k))[:40],corridors={**groups,'local':sorted(selected-set().union(*(set(v) for v in groups.values())))})
    return dest,ledger,visual

def shortest(edges,adj,start,ends,limit=12000.):
    dist={start:b3.length(edges[start])};prev={start:None};heap=[(dist[start],start)]
    while heap:
        d,k=heapq.heappop(heap)
        if d!=dist[k]:continue
        if k!=start and k in ends:
            p=[]
            while k is not None:p.append(k);k=prev[k]
            return list(reversed(p))
        for x in sorted(adj.get(k,())):
            n=d+b3.length(edges[x])
            if n<=limit and n<dist.get(x,float('inf')):dist[x]=n;prev[x]=k;heapq.heappush(heap,(n,x))
    return None

def opposite_probes(edges,valid,adj,ways,bridge=False):
    group={k for k in valid if b2.source_id(k) in set(ways)};req(group,'corridor not represented in native graph')
    # Pick opposite ends along dominant geographic axis of source corridor.
    coords=[p for k in group for p in b3.geom(edges[k])];axis=max(range(2),key=lambda i:max(p[i] for p in coords)-min(p[i] for p in coords))
    if bridge:
        # Search approach->bridge->exit through directed bridge edges, independently by sign.
        reverse=collections.defaultdict(set)
        for a,bs in adj.items():
            for b in bs:reverse[b].add(a)
        result=[]
        for sign in (1,-1):
            opts=[]
            for k in sorted(group):
                points=b3.geom(edges[k]);
                if (points[-1][axis]-points[0][axis])*sign<=0:continue
                before=shortest(edges,reverse,k,valid-group,2500);after=shortest(edges,adj,k,valid-group,2500)
                if before and after:
                    p=list(reversed(before))+after[1:]
                    if len(p)>=3 and len(set(p))==len(p) and (b3.geom(edges[p[-1]])[-1][axis]-b3.geom(edges[p[0]])[0][axis])*sign>30:opts.append((sum(b3.length(edges[x]) for x in p),p))
            req(opts,'missing bridge direction '+str(sign));result.append(min(opts)[1])
        return result,axis
    # A named road may cross a roundabout or differently named link. Search all
    # legal movements, prefer maximum separation of two edges on the corridor.
    result=[]
    for sign in (1,-1):
        starts=sorted(group,key=lambda k:(sign*b3.geom(edges[k])[0][axis],k))[:24]
        ends=sorted(group,key=lambda k:(-sign*b3.geom(edges[k])[-1][axis],k))[:24];opts=[]
        for a in starts:
            p=shortest(edges,adj,a,set(ends))
            if p:
                delta=(b3.geom(edges[p[-1]])[-1][axis]-b3.geom(edges[p[0]])[0][axis])*sign
                if delta>30 and len(set(p))==len(p):opts.append((-delta,sum(b3.length(edges[x]) for x in p),p))
        if opts:result.append(min(opts)[2])
    if not result:
        result=b2.probe_group(edges,valid,adj,ways)[:1]
    return result,axis

def tcv_restored_paths(edges,valid,adj,ways):
    """Representative through-trips on restored secondary corridor in each direction.
    Search the named main road, not service/residential ways sharing its name.
    """
    required={'696204911','35950952'};group={k for k in valid if b2.source_id(k) in set(ways)};result=[]
    for sign in (1,-1):
        starts=sorted(group,key=lambda k:(sign*b3.geom(edges[k])[0][0],k));best=None
        for start in starts:
            dist,paths=b3.walk(edges,adj,start,group,7500.)
            for end,p in paths.items():
                if not required<=set(map(b2.source_id,p)):continue
                delta=(b3.geom(edges[end])[-1][0]-b3.geom(edges[start])[0][0])*sign
                if delta<1500 or len(p)<2:continue
                # Longest longitudinal coverage first; deterministic shortest tie.
                score=(-delta,dist[end],tuple(p))
                if best is None or score<best[0]:best=(score,p)
        req(best,'restored Tran Cao Van has no continuous directed path sign '+str(sign));result.append(best[1])
    return result

def paired_detours(edges,valid,adj,groups,main_paths):
    main={k for k in valid if b2.source_id(k) in set(groups['main'])};alternate={k for k in valid if b2.source_id(k) in set(groups['alternate'])};allowed=valid-main
    rev=collections.defaultdict(set)
    for a,bs in adj.items():
        for b in bs:rev[b].add(a)
    witnesses=[]
    for route in main_paths:
        up,upaths=b3.walk(edges,rev,route[0],valid,2200.);down,dpaths=b3.walk(edges,adj,route[-1],valid,2200.)
        starts=sorted((k for k in up if k in allowed),key=lambda k:(up[k],k))[:80];ends=sorted((k for k in down if k in allowed),key=lambda k:(down[k],k))[:80];best=None
        for start in starts:
            dist,paths=b3.walk(edges,adj,start,allowed,16000.)
            for end in ends:
                if end==start or end not in paths:continue
                alt=paths[end];primary=list(reversed(upaths[start]))+route[1:]+dpaths[end][1:]
                if len(set(primary))!=len(primary) or len(alt)<2 or not set(alt)&alternate:continue
                score=(up[start]+down[end],dist[end],start,end)
                if best is None or score<best[0]:best=(score,dict(origin=start,destination=end,normal=primary,detour=alt,detour_m=round(dist[end],2)))
            if best and up[start]>best[0][0]:break
        req(best,'no common-OD bridge detour on retained network');witnesses.append(best[1])
    return witnesses

def urban_plan(key,net,ledger):
    policy=b2.restriction_policy(net,ledger['restriction_relations']);edges,valid,adj=b2.route_graph(net,policy);paths=[];coverage={}
    targets=ledger['required'] if key=='m01' else ledger['groups']
    for name,ways in targets.items():
        p,axis=opposite_probes(edges,valid,adj,ways,bridge=key!='m01');req(p,'no representative corridor '+name)
        if name=='tran cao van' and {'696204911','35950952'}<=set(map(b2.source_id,edges)):
            p=tcv_restored_paths(edges,valid,adj,ways);axis=0
        if key!='m01' or name=='tran cao van':req(len(p)==2,'both directions required '+name)
        for i,route in enumerate(p):paths.append(dict(group=name+'-'+str(i),type='car',edges=route))
        coverage[name]={'axis':axis,'paths':p,'directions':len(p)}
    if key!='m01':
        witnesses=paired_detours(edges,valid,adj,ledger['groups'],coverage['main']['paths']);coverage['same_od_detours']=witnesses
        for i,w in enumerate(witnesses):
            paths.extend([dict(group=f'od-{i}-normal',type='car',edges=w['normal']),dict(group=f'od-{i}-detour',type='car',edges=w['detour'])])
    # Preserve representative access to B1 structures using existing directed graph.
    if key=='m01':
        for name,ways in ledger['groups'].items():
            p=b2.probe_group(edges,valid,adj,ways)
            req(p,'missing structure access '+name);paths.append(dict(group=name,type='car',edges=p[0]))
    return dict(policy=policy,paths=paths,coverage=coverage)

def validate(net,rou,restr,ledger):
    policy=b2.restriction_policy(net,ledger['restriction_relations']);req(policy==restr['movement_policy'] and policy['blocked_source_ways']==restr['blocked_source_ways'],'movement policy differs');req(restr['relations']==ledger['restriction_relations'],'relation inventory differs')
    if restr['map_key']=='m04':
        b3.validate_routes(net,rou,restr['highway'],ledger);req(restr['highway']['probes']['north_approach']['north_reach_m']>=4000 and restr['highway']['probes']['north_approach']['path_length_m']>=4000,'M04 north approach <4km');req(not set(restr['highway']['probes']['unavailable'])&{'ql14b_to_motorway','motorway_to_ql14b'},'M04 required transitions missing')
    plan=restr['paths'];vs=rou.findall('vehicle');req(all(x.tag in ('vehicle','vType') for x in rou),'unexpected demand element');req(len(vs)==len(plan)>0,'probe count');req(len({v.get('id') for v in vs})==len(vs),'duplicate probe ID');cache={};types={v.get('id'):v.get('vClass') for v in rou.findall('vType')}
    for v,row in zip(vs,plan):
        cls=b3.TYPE_CLASS[row['type']];req(types.get(row['type'])==cls and v.get('type')==row['type'],'vehicle type');req(set(v.attrib)<={'id','type','depart','departLane'} and math.isfinite(float(v.get('depart'))) and float(v.get('depart'))>=0,'invalid probe departure');req(len(v)==1 and v[0].tag=='route' and v[0].get('edges').split()==row['edges'],'fixed route mismatch')
        if cls not in cache:cache[cls]=b3.route_graph(net,policy,cls)
        edges,valid,adj=cache[cls];b2.check_probe_path(row['edges'],edges,valid,adj)
    actual={b2.source_id(e.get('id')) for e in net.findall('edge') if not e.get('id').startswith(':')};req(actual<=set(ledger['selected']),'native edges outside source inventory');required_core=set(ledger['core'])-(set(ledger['old_source'])-set(ledger['old_active']));req(required_core<=actual,'native removed required source ways '+str(sorted(required_core-actual)[:20]))
    if restr['map_key']=='m01':
        for p in restr['coverage']['tran cao van']['paths']:req({'696204911','35950952'}<=set(map(b2.source_id,p)),'TCV restored segments not traversed')
    if restr['map_key']!='m04':
        expected=urban_plan(restr['map_key'],net,ledger);req(expected['paths']==plan and expected['coverage']==restr['coverage'],'corridor proof mismatch')
    return len(vs)

def build(key,raw,old,folder,netconvert,profile,corner):
    folder.mkdir(parents=True);source,ledger,visual=choose(key,raw,old,profile);b2.dump(folder/'source.osm',source);b2.osm_index(folder/'source.osm');ledger['candidate_sha256']=b2.sha(folder/'source.osm');b2.write(folder/'candidate_manifest.json',ledger)
    # Reuse original exact network if selected OSM inventory is unchanged.
    if set(ledger['selected'])==set(ledger['old_source']):shutil.copyfile(old/'network.net.xml',folder/'network.net.xml');shutil.copyfile(old/'elevation.json',folder/'elevation.json')
    else:
        native=folder.parent/'native.net.xml';args=[str(netconvert),'--osm-files',str(folder/'source.osm'),'--output-file',str(native),'--junctions.join','false','--osm.layer-elevation','5','--osm.turn-lanes','true','--junctions.corner-detail',str(corner)]
        with (folder.parent/'netconvert.log').open('w',encoding='utf-8') as f:subprocess.run(args,stdout=f,stderr=subprocess.STDOUT,check=True,timeout=120)
        grade=b2.harden(native,folder/'network.net.xml',folder/'source.osm');req(b3.topology_signature(b2.xml(native,'net'))==b3.topology_signature(b2.xml(folder/'network.net.xml','net')),'harden changed native topology');req(not grade['grade_failures'] and not grade['slope_violations'],'relative elevation validation');b2.write(folder/'elevation.json',grade)
    net=b2.xml(folder/'network.net.xml','net');highway=None
    if key=='m04':
        signature=b3.topology_signature(net);changes=b3.restrict_motorway(net,ledger);req(signature==b3.topology_signature(net),'motorway permission edit changed topology');b2.dump(folder/'network.net.xml',net);plan=b3.plan_routes(net,ledger);highway=dict(kind='m04_corridor',blocked_source_ways=plan['policy']['blocked_source_ways'],relations=ledger['restriction_relations'],movement_policy=plan['policy'],corridors=ledger['corridors'],probes=plan);b3.write_routes(folder/'demand.rou.xml',plan)
    else:plan=urban_plan(key,net,ledger);b3.write_routes(folder/'demand.rou.xml',plan)
    restr=dict(kind='b4_refined',map_key=key,relations=ledger['restriction_relations'],movement_policy=plan['policy'],blocked_source_ways=plan['policy']['blocked_source_ways'],paths=plan['paths'],coverage=plan.get('coverage',{}),highway=highway);b2.write(folder/'restrictions.json',restr);validate(net,b2.xml(folder/'demand.rou.xml','routes'),restr,ledger)
    b2.write(folder/'render_junction_repairs.json',network_ledger(folder/'network.net.xml'))
    meta=b2.read(old/'manifest.json');scenario=b2.read(old/'scenario.json');scenario['map_revision']='r2';b2.write(folder/'scenario.json',scenario);shutil.copyfile(old/'simulation.sumocfg',folder/'simulation.sumocfg');shutil.copyfile(old/'LICENSE.md',folder/'LICENSE.md')
    w,s,e,n=ledger['retained_extent'];b2.write(folder/'boundary.geojson',dict(type='FeatureCollection',features=[dict(type='Feature',properties={'kind':'retained_envelope'},geometry={'type':'Polygon','coordinates':[[[w,s],[e,s],[e,n],[w,n],[w,s]]]})]))
    event=b2.read(old/'event_metadata.json') if (old/'event_metadata.json').exists() else {'kind':'urban','status':'DOCUMENTED_NOT_ACTUATED'}
    if key in ('m02','m03'):event['named_anchor_ways']={**event.get('named_anchor_ways',{}),**ledger['required']};event['main_bridge_ways']=ledger['groups']['main'];event['alternate_bridge_ways']=ledger['groups']['alternate']
    if key=='m04':event['north_approach']=plan['north_approach'];event['unavailable_movements']=plan['unavailable'];edges,_=b3.edge_groups(net,ledger);event['ground_approaches']=[dict(group=x['group'],route=x['edges'],start_sumo=list(b3.geom(edges[x['edges'][0]])[0]),distance_m=round(sum(b3.length(edges[k]) for k in x['edges']),3),scope='hypothetical ground departure') for x in plan['paths'] if x['group'] in ('ql14b_to_motorway','motorway_to_ql14b')]
    b2.write(folder/'event_metadata.json',event);b2.write(folder/'visual_roads.json',dict(schema_version=1,map_id=meta['map_id'],revision='r2',scope='source WGS84 context only; not in SUMO or observer; render deferred D1/D2',roads=visual))
    meta.update(revision='r2',files={p.name:b2.sha(p) for p in folder.iterdir() if p.is_file()});meta['source']={**meta['source'],'b4_raw_sha256':ledger['source_sha256'],'b4_source':'archived raw OSM from B1/B2/B3 evidence'};b2.write(folder/'manifest.json',meta)
    return ledger,restr
