"""M04: source-driven QL14B / Tuy Loan motorway corridor. No invented topology.
The broad extract is searched for the real crossing, then the network retains the
north approach, both main axes and a bounded feeder envelope. All routes use
explicit SUMO connections and conservative B2 turn restrictions. No UAV actuation.
"""
import collections, heapq, math, json, re, subprocess, xml.etree.ElementTree as ET
from pathlib import Path
try:
    from . import prepare_gd1b2 as b2
    from .gd1b2_render_geometry import network_ledger
except ImportError:
    import prepare_gd1b2 as b2
    from gd1b2_render_geometry import network_ledger

MAP_ID='dn-tuyloan-incident'
LABEL='M04 · Túy Loan / QL14B'
KEY='m04'
# Search envelope (S,W,N,E), not claimed as the exact interchange location.
SEARCH=(15.94,108.015,16.13,108.215)
# Density profiles preserve the same 5.8km N / 3.5km S / 3.4km E-W backbone.
PROFILES=(('balanced',1800,850),('major',1250,450),('corridor',850,250),('dense',2400,1400))
BAN={'motorcycle','moped','bicycle','pedestrian'}
TYPE_CLASS={'car':'passenger','truck':'truck','motorcycle':'motorcycle'}
# Fixed probe parameters match the existing S1 catalog dimensions. No calibrated demand.
TYPES={'car':dict(vClass='passenger',length='4.5',width='1.8',minGap='2.5',maxSpeed='22.22',accel='2.6',decel='4.5'),
       'truck':dict(vClass='truck',length='8.5',width='2.5',minGap='3',maxSpeed='16.67',accel='1.2',decel='4'),
       'motorcycle':dict(vClass='motorcycle',length='2.1',width='.8',minGap='1.2',maxSpeed='12.5',accel='3',decel='5')}
LAW='https://vbpl.moj.gov.vn/hanam/Pages/vbpq-toanvan.aspx?ItemID=170620'
HISTORY=['https://cms.baochinhphu.vn/ubnd-thanh-pho-da-nang-quan-ly-nut-giao-tuy-loan-102250513105126379.htm','https://moc.gov.vn/vn/Pages/chitiettin.aspx?ChuyenmucID=1184&IDNews=97646','https://tuoitre.vn/ket-xe-nghiem-trong-tren-cao-toc-hoa-lien-tuy-loan-3-gio-di-chua-duoc-4km-100261010222721687.htm']
req=b2.req

def eligible(t):
    return t.get('highway') in b2.DRIVABLE and t.get('access') not in ('private','no') and t.get('motor_vehicle') not in ('private','no') and t.get('vehicle') not in ('private','no')

def ql14b(t):
    # Ref and name are both used; punctuation/accent/space differences are normal.
    return eligible(t) and bool(re.search(r'(?<![a-z0-9])(?:ql\s*|quoc lo\s*|nh\s*)?14\s*b(?![a-z0-9])',b2.norm(' '.join(t.get(k,'') for k in ('ref','name','official_name','alt_name')))))

def motorway(t):
    if not eligible(t):return False
    return t.get('highway')=='motorway' or (t.get('highway') in ('trunk','primary') and ('cao toc' in b2.norm(t.get('name','')) or bool(re.search(r'\bct\s*0?1\b',b2.norm(t.get('ref',''))))))

def ramp(t):return eligible(t) and t.get('highway') in ('motorway_link','trunk_link','primary_link')

def xy(ll):
    lon,lat=ll;return (lon*106850.,lat*110650.)
def seg_distance(a,b,c,d):
    # Closest points on 2D segments; a crossing gives a distance of zero.
    def sub(x,y):return (x[0]-y[0],x[1]-y[1])
    def cross(x,y):return x[0]*y[1]-x[1]*y[0]
    u,v=sub(b,a),sub(d,c);den=cross(u,v);w=sub(c,a)
    if abs(den)>1e-8:
        t,s=cross(w,v)/den,cross(w,u)/den
        if 0<=t<=1 and 0<=s<=1:return 0.,(a[0]+t*u[0],a[1]+t*u[1])
    def proj(p,a,b):
        v=sub(b,a);l=v[0]**2+v[1]**2;t=max(0.,min(1.,((p[0]-a[0])*v[0]+(p[1]-a[1])*v[1])/l)) if l else 0.
        q=(a[0]+t*v[0],a[1]+t*v[1]);return math.dist(p,q),((p[0]+q[0])/2,(p[1]+q[1])/2)
    return min(proj(a,c,d),proj(b,c,d),proj(c,a,b),proj(d,a,b))

def source_anchor(d):
    nodes,ways=d['node'],d['way'];ll={k:(float(v.get('lon')),float(v.get('lat'))) for k,v in nodes.items()};T={k:b2.tags(v) for k,v in ways.items()}
    Q={k for k,t in T.items() if ql14b(t)};H={k for k,t in T.items() if motorway(t)};req(Q and H,'source does not contain QL14B and motorway tags')
    # Find a crossing/nearest approach from source geometry, never infer connectivity.
    # A coarse spatial grid avoids quadratic comparisons along the whole extract.
    grid=collections.defaultdict(list);cell=400.
    def boxes(a,b,pad=0):
        return ((i,j) for i in range(math.floor((min(a[0],b[0])-pad)/cell),math.floor((max(a[0],b[0])+pad)/cell)+1) for j in range(math.floor((min(a[1],b[1])-pad)/cell),math.floor((max(a[1],b[1])+pad)/cell)+1))
    for k in sorted(H):
        r=b2.refs(ways[k]);
        for a,b in zip(r,r[1:]):
            a,b=xy(ll[a]),xy(ll[b]);item=(k,a,b)
            for g in boxes(a,b):grid[g].append(item)
    hits=[]
    for k in sorted(Q):
        r=b2.refs(ways[k])
        for a,b in zip(r,r[1:]):
            a,b=xy(ll[a]),xy(ll[b]);items=set(t for g in boxes(a,b,250) for t in grid.get(g,()))
            for h,c,e in items:
                dist,p=seg_distance(a,b,c,e)
                if dist<=250:
                    lon,lat=p[0]/106850.,p[1]/110650.
                    if SEARCH[0]<=lat<=SEARCH[2] and SEARCH[1]<=lon<=SEARCH[3]:hits.append((dist,lon,lat,k,h))
    req(hits,'no QL14B/motorway crossing or approach within 250m in search envelope')
    dist,lon,lat,q,h=min(hits)
    # Independent clusters mean ambiguous interchange identification, not guesswork.
    near=[(x,y) for dd,x,y,_,_ in hits if dd<=max(30.,dist+10.)]
    req(all(math.dist(xy((lon,lat)),xy(p))<2500 for p in near),'multiple distant QL14B/motorway crossing clusters; source identity ambiguous')
    return dict(lon=lon,lat=lat,source_ql14b_way=q,source_motorway_way=h,separation_m=round(dist,3),method='source segment intersection or closest approach; not a topology inference'),ll,T

def subset(raw,folder,source,profile):
    root,d,_=b2.osm_index(raw);a,ll,T=source_anchor(d);cx,cy=xy((a['lon'],a['lat']));name,major_radius,local_radius=profile
    ways,nodes=d['way'],d['node'];P={k:xy(p) for k,p in ll.items()}
    def local(k):return [(P[x][0]-cx,P[x][1]-cy) for x in b2.refs(ways[k])]
    def inside(k):return any(-3400<=x<=3400 and -3500<=y<=5800 for x,y in local(k))
    def near(k,r):return any(x*x+y*y<=r*r for x,y in local(k))
    Q={k for k,t in T.items() if ql14b(t) and inside(k)};H={k for k,t in T.items() if motorway(t) and inside(k)}
    # Include actual ramps anywhere along the retained central section, feeder roads near the interchange.
    # Only links attached to motorway source nodes (possibly through other links)
    # are classified as motorway ramps. Unrelated primary links remain local roads.
    candidates={k for k,t in T.items() if ramp(t) and near(k,2300)}-Q-H
    R=set();touch={n for k in H for n in b2.refs(ways[k])}
    while True:
        add={k for k in candidates-R if touch.intersection(b2.refs(ways[k]))}
        if not add:break
        R|=add;touch.update(n for k in add for n in b2.refs(ways[k]))
    R|={k for k in candidates if T[k].get('highway')=='motorway_link'}
    core=Q|H|R
    selected=core|{k for k,t in T.items() if eligible(t) and ((t.get('highway') in b2.MAJOR and near(k,major_radius)) or (t.get('highway') in ('residential','unclassified','service','living_street') and near(k,local_radius)))}
    # Keep connected one-hop connectors, including unnamed roads that may connect ramps.
    nodeways=collections.defaultdict(set)
    for k,t in T.items():
        if eligible(t) and near(k,2400):
            for n in b2.refs(ways[k]):nodeways[n].add(k)
    for _ in range(2):
        touched={n for k in selected for n in b2.refs(ways[k])}
        selected|={k for n in touched for k in nodeways[n] if near(k,major_radius) and (T[k].get('highway') in b2.MAJOR or T[k].get('junction')=='roundabout' or T[k].get('highway')=='unclassified')}
    # Retain every component containing one of the real backbone groups; do not discard a
    # temporarily disconnected motorway approach merely because the urban component is larger.
    incidence=collections.defaultdict(set)
    for k in selected:
        for n in b2.refs(ways[k]):incidence[n].add(k)
    rem=set(selected);keep=set();components=[]
    while rem:
        k=min(rem);rem.remove(k);comp={k};queue=[k]
        for x in queue:
            for n in b2.refs(ways[x]):
                for v in sorted(incidence[n]&rem):rem.remove(v);comp.add(v);queue.append(v)
        components.append(len(comp))
        if comp&core:keep|=comp
    selected=keep;nn={n for k in selected for n in b2.refs(ways[k])};req(Q<=selected and H<=selected and Q and H,'missing source backbone')
    relations=[];included={}
    for k,v in sorted(d['relation'].items()):
        t=b2.tags(v);typ=t.get('type','')
        if not (typ=='restriction' or typ.startswith('restriction:')):continue
        members=[m.attrib for m in v.findall('member')];ww={m['ref'] for m in members if m['type']=='way'}
        if ww&selected:relations.append(dict(id=k,tags=t,members=members))
        if ww&selected and all(m['type'] in ('node','way') and m['ref'] in (nn if m['type']=='node' else selected) for m in members):included[k]=v
    dest=folder/'source.osm';out=ET.Element('osm',version='0.6',generator='ReFlux GD1B3 source corridor');out.append(root.find('meta'))
    for k in sorted(nn):out.append(nodes[k])
    for k in sorted(selected):out.append(ways[k])
    for k,v in sorted(included.items()):out.append(v)
    b2.dump(dest,out);b2.osm_index(dest)
    # Source anchors for native map coordinate localization; nearest retained OSM nodes.
    nearest=sorted(nn,key=lambda k:(math.dist(P[k],(cx,cy)),k))[:40]
    return dict(source=source,source_sha256=b2.sha(raw),candidate_sha256=b2.sha(dest),anchor=a,anchor_nodes=nearest,profile=name,bbox=list(SEARCH),core_extent_m=dict(north=5800,south=3500,east=3400,west=3400),retained_extent=[min(ll[k][0] for k in nn),min(ll[k][1] for k in nn),max(ll[k][0] for k in nn),max(ll[k][1] for k in nn)],corridors={'ql14b':sorted(Q),'motorway':sorted(H),'ramps':sorted(R),'local':sorted(selected-Q-H-R)},counts=dict(nodes=len(nn),ways=len(selected),relations=len(included)),components=sorted(components,reverse=True),restriction_relations=relations,blocked_source_ways=sorted({m['ref'] for row in relations for m in row['members'] if m['type']=='way'}),missing_tags={k:sum(k not in T[x] for x in selected) for k in ('lanes','maxspeed','width','oneway')},scope='whole source ways; no geographic intersection implies a connection')

def edge_groups(net,ledger):
    edges={e.get('id'):e for e in net.findall('edge') if e.get('function','normal')=='normal' and not e.get('id','').startswith(':')};groups={k:{e for e in edges if b2.source_id(e) in set(ids)} for k,ids in ledger['corridors'].items()}
    return edges,groups

def restrict_motorway(net,ledger):
    edges,groups=edge_groups(net,ledger);high=groups['motorway']|groups['ramps'];changed=[]
    for e in high:
        for l in edges[e].findall('lane'):
            before={k:l.get(k) for k in ('allow','disallow') if k in l.attrib}
            if 'allow' in l.attrib and 'all' not in l.get('allow','').split():
                new=set(l.get('allow','').split())-BAN
                # An empty allow-list is not silently interpreted as unrestricted.
                if new:l.set('allow',' '.join(sorted(new)))
                else:l.attrib.pop('allow',None);l.set('disallow','all')
            else:
                l.attrib.pop('allow',None);l.set('disallow',' '.join(sorted(set(l.get('disallow','').split())|BAN)))
            after={k:l.get(k) for k in ('allow','disallow') if k in l.attrib}
            if before!=after:changed.append(dict(lane=l.get('id'),before=before,after=after))
    return sorted(changed,key=lambda x:x['lane'])

def route_graph(net,policy,cls):
    edges={e.get('id'):e for e in net.findall('edge') if e.get('function','normal')=='normal' and not e.get('id','').startswith(':')};blocked=set(policy['blocked_source_ways']);bans={tuple(x) for x in policy['banned_source_pairs']};only=collections.defaultdict(set)
    for f,j,t in policy['only_at_nodes']:only[f,j].add(t)
    valid={k for k,e in edges.items() if b2.source_id(k) not in blocked and any(b2.allowed(l,cls) for l in e.findall('lane'))};adj=collections.defaultdict(set);li={(k,l.get('index')):l for k,e in edges.items() for l in e.findall('lane')};all_lanes={l.get('id'):l for e in net.findall('edge') for l in e.findall('lane')}
    for c in net.findall('connection'):
        a,b=c.get('from'),c.get('to')
        if a not in valid or b not in valid:continue
        f,t=b2.source_id(a),b2.source_id(b);target=only.get((f,edges[a].get('to')))
        if (f,t) in bans or (target and (len(target)!=1 or t not in target)):continue
        if not b2.allowed(li[a,c.get('fromLane')],cls) or not b2.allowed(li[b,c.get('toLane')],cls):continue
        via=c.get('via')
        if via and (via not in all_lanes or not b2.allowed(all_lanes[via],cls)):continue
        adj[a].add(b)
    return edges,valid,adj

def geom(e):return b2.points(e.find('lane').get('shape'))
def length(e):return float(e.find('lane').get('length'))
def center_for(net,ledger,edges):
    J={j.get('id'):(float(j.get('x')),float(j.get('y'))) for j in net.findall('junction')}
    # SUMO may remove geometry-only source nodes. Fall back to closest actual lane vertices
    # between the identified two source ways, not to a made-up geographic projection.
    a=ledger['anchor'];q=[(x[:2],y[:2]) for k,e in edges.items() if b2.source_id(k)==a['source_ql14b_way'] for x,y in zip(geom(e),geom(e)[1:])];h=[(x[:2],y[:2]) for k,e in edges.items() if b2.source_id(k)==a['source_motorway_way'] for x,y in zip(geom(e),geom(e)[1:])]
    if q and h:
        dist,p=min(seg_distance(x,y,u,v) for x,y in q for u,v in h);return p
    for k in ledger['anchor_nodes']:
        if k in J:return J[k]
    raise ValueError('source interchange cannot be bound to native geometry')

def walk(edges,adj,start,allowed,max_m=6500.):
    if start not in allowed:return {},{}
    best={start:length(edges[start])};paths={start:[start]};heap=[(best[start],start)]
    while heap:
        d,k=heapq.heappop(heap)
        if d!=best[k]:continue
        for nxt in sorted(adj.get(k,set())&allowed):
            n=d+length(edges[nxt])
            if n<=max_m and n<best.get(nxt,float('inf')):
                best[nxt]=n;paths[nxt]=paths[k]+[nxt];heapq.heappush(heap,(n,nxt))
    return best,paths

def axis_probe(edges,valid,adj,group,center,axis,sign):
    group=group&valid
    # Prefer a short connected path close to the interchange with the correct direction.
    def proximity(k):return min(math.dist(p[:2],center) for p in geom(edges[k]))
    starts=sorted(group,key=lambda k:(proximity(k),k))[:90];candidates=[]
    for start in starts:
        _,paths=walk(edges,adj,start,group)
        for end,path in paths.items():
            if len(path)<2:continue
            p,q=geom(edges[start])[0],geom(edges[end])[-1];delta=(q[axis]-p[axis])*sign;total=sum(length(edges[k]) for k in path)
            if delta<35 or total<80 or total>6500:continue
            candidates.append((proximity(start)+proximity(end)+total*.12,total,tuple(path)))
        if len(candidates)>1000:break
    return list(min(candidates)[2]) if candidates else None

def transition_probe(edges,valid,adj,source,target,allowed,center):
    src=source&valid;dest=target&valid;allowed=allowed&valid;req(not src&dest,'overlap corridor groups')
    def proximity(k):return min(math.dist(p[:2],center) for p in geom(edges[k]))
    candidates=[]
    for a in sorted(src,key=lambda k:(proximity(k),k))[:80]:
        d,paths=walk(edges,adj,a,allowed)
        for b in sorted(dest&set(paths)):
            p=paths[b];total=d[b]
            if len(p)>=2 and total>=80:candidates.append((proximity(a)+proximity(b)+total*.12,total,tuple(p)))
        if len(candidates)>1000:break
    return list(min(candidates)[2]) if candidates else None

def north_extent(edges,valid,adj,group,center):
    """Connected incoming motorway north approach, horizontal extent and path length.
    Measure model coverage, not observed queue. Shorter than 4 km is right-censored.
    """
    group=group&valid;reverse=collections.defaultdict(set)
    for a in group:
        for b in adj.get(a,set())&group:reverse[b].add(a)
    near=sorted(group,key=lambda k:(math.dist(geom(edges[k])[-1][:2],center),k))[:30];candidates=[]
    for k in near:
        end=geom(edges[k])[-1];start=geom(edges[k])[0]
        if math.dist(end[:2],center)>1600 or start[1]<=end[1]:continue
        d,paths=walk(edges,reverse,k,group,20000.)
        for e,p in paths.items():
            z=geom(edges[e])[0];reach=max(0.,z[1]-center[1]);candidates.append((reach,d[e],tuple(reversed(p))))
    if not candidates:return dict(north_reach_m=0.,path_length_m=0.,path=[],censored_below_4km=True,reference_m=4000)
    reach,total,p=max(candidates);return dict(north_reach_m=round(reach,3),path_length_m=round(total,3),path=list(p),censored_below_4km=reach<4000,reference_m=4000)

def plan_routes(net,ledger):
    policy=b2.restriction_policy(net,ledger['restriction_relations']);edges,groups=edge_groups(net,ledger);Q,H,R,L=(groups[k] for k in ('ql14b','motorway','ramps','local'));req(Q and H,'native QL14B or motorway missing');center=center_for(net,ledger,edges);req(not Q&H,'overlapping source corridor categories')
    _,valid,adj=route_graph(net,policy,'passenger');paths=[];missing=[]
    for label,group,axis,sign in [('ql14b_east',Q,0,1),('ql14b_west',Q,0,-1),('motorway_north',H,1,1),('motorway_south',H,1,-1)]:
        p=axis_probe(edges,valid,adj,group,center,axis,sign)
        if p:paths.append(dict(group=label,type='car',edges=p))
        else:missing.append(label)
    for label,src,dst in [('ql14b_to_motorway',Q,H),('motorway_to_ql14b',H,Q)]:
        p=transition_probe(edges,valid,adj,src,dst,Q|H|R|L,center)
        if p:paths.append(dict(group=label,type='car',edges=p))
        else:missing.append(label)
    # Critical real-map scope: both axes have actual routes, both QL14B directions,
    # and both directions on each axis, plus at least one interchange transition.
    # Any unavailable reverse transition is documented rather than invented.
    got={x['group'] for x in paths};req({'ql14b_east','ql14b_west','motorway_north','motorway_south'}<=got and bool(got&{'ql14b_to_motorway','motorway_to_ql14b'}),'critical corridor/approach missing: '+str(missing))
    _,tv,ta=route_graph(net,policy,'truck');p=axis_probe(edges,tv,ta,H,center,1,-1) or axis_probe(edges,tv,ta,H,center,1,1) or axis_probe(edges,tv,ta,Q,center,0,1)
    req(p,'no class-legal truck probe');paths.append(dict(group='truck_corridor',type='truck',edges=p))
    _,mv,ma=route_graph(net,policy,'motorcycle');p=axis_probe(edges,mv,ma,Q|L,center,0,1) or axis_probe(edges,mv,ma,Q|L,center,0,-1)
    if p:paths.append(dict(group='local_motorcycle',type='motorcycle',edges=p))
    else:missing.append('local_motorcycle')
    # Stagger probes; all trips explicit, no rerouting or safety overrides.
    return dict(policy=policy,paths=paths,unavailable=missing,center_sumo=list(center),north_approach=north_extent(edges,valid,adj,H,center),scope='representative fixed routes; unavailable movements not invented')

def write_routes(path,plan):
    root=ET.Element('routes')
    for kind in sorted({x['type'] for x in plan['paths']}):ET.SubElement(root,'vType',id=kind,**TYPES[kind],sigma='0',speedFactor='1',speedDev='0')
    for i,row in enumerate(plan['paths']):
        v=ET.SubElement(root,'vehicle',id=f'b3-{i:02}',type=row['type'],depart=str(i*5),departLane='best');ET.SubElement(v,'route',edges=' '.join(row['edges']))
    b2.dump(path,root)

def validate_routes(net,rou,restr,ledger=None):
    """Runtime/CI verification independent of route planner output. No changes to B1/B2 validation."""
    req(restr.get('kind')=='m04_corridor','M04 restrictions kind');policy=b2.restriction_policy(net,restr['relations']);req(policy==restr['movement_policy'] and set(policy['blocked_source_ways'])==set(restr['blocked_source_ways']),'movement policy mismatch')
    if ledger is not None:
        req(ledger['restriction_relations']==restr['relations'],'source relation inventory mismatch');req(set(ledger['blocked_source_ways'])=={m['ref'] for row in restr['relations'] for m in row['members'] if m['type']=='way'},'incomplete restriction inventory');req(ledger['corridors']==restr['corridors'],'corridor inventory mismatch')
    else:ledger={'corridors':restr['corridors']}
    edges,groups=edge_groups(net,ledger);H=groups['motorway']|groups['ramps'];req(groups['ql14b'] and groups['motorway'],'native backbone missing')
    req(all(not b2.allowed(l,c) for k in H for l in edges[k].findall('lane') for c in BAN),'motorway class restriction missing')
    plan=restr['probes'];rows=plan['paths'];vehicles=rou.findall('vehicle');req(0<len(vehicles)==len(rows)<=20,'invalid probe count');req(all(x.tag in ('vehicle','vType') for x in rou),'unexpected demand element')
    used={r['type'] for r in rows};types={x.get('id'):x.get('vClass') for x in rou.findall('vType')};req(used<=set(TYPE_CLASS) and types=={k:TYPE_CLASS[k] for k in used} and {'car','truck'}<=used,'invalid vehicle class catalog')
    req(len(rou.findall('vType'))==len(types),'duplicate type ID');cache={c:route_graph(net,policy,c) for c in types.values()};seen=set();labels=set();center=tuple(plan['center_sumo']);req(len(center)==2 and all(math.isfinite(x) for x in center),'invalid center')
    for v,row in zip(vehicles,rows):
        k=row['type'];ident=v.get('id');label=row['group'];req(ident and ident not in seen and label not in labels and v.get('type')==k,'vehicle or group mismatch');seen.add(ident);labels.add(label)
        req(set(v.attrib)<={'id','type','depart','departLane'} and len(v)==1 and v[0].tag=='route' and set(v[0].attrib)=={'edges'},'immutable explicit route required');req(math.isfinite(float(v.get('depart'))) and float(v.get('depart'))>=0,'invalid departure')
        p=v[0].get('edges','').split();req(p==row['edges'],'route plan mismatch');_,valid,adj=cache[TYPE_CLASS[k]];b2.check_probe_path(p,edges,valid,adj);req(len(set(p))==len(p),'cyclic probe')
        if k=='motorcycle':req(not set(p)&H,'motorcycle on motorway')
        if label in ('ql14b_east','ql14b_west','motorway_north','motorway_south'):
            req(k=='car','axis probe class')
            group,axis,sign={'ql14b_east':('ql14b',0,1),'ql14b_west':('ql14b',0,-1),'motorway_north':('motorway',1,1),'motorway_south':('motorway',1,-1)}[label]
            req(set(p)<=groups[group] and (geom(edges[p[-1]])[-1][axis]-geom(edges[p[0]])[0][axis])*sign>=35,'direction/corridor mismatch')
        elif label in ('ql14b_to_motorway','motorway_to_ql14b'):
            req(k=='car','transition probe class');a,b=('ql14b','motorway') if label=='ql14b_to_motorway' else ('motorway','ql14b');req(p[0] in groups[a] and p[-1] in groups[b],'approach endpoints wrong')
        elif label=='truck_corridor':req(k=='truck' and set(p)<=groups['motorway']|groups['ql14b'],'truck route class/corridor')
        elif label=='local_motorcycle':req(k=='motorcycle' and not set(p)&H,'local motorcycle route')
        else:raise ValueError('unexpected probe group '+label)
    req({'ql14b_east','ql14b_west','motorway_north','motorway_south','truck_corridor'}<=labels and bool(labels&{'ql14b_to_motorway','motorway_to_ql14b'}),'missing required probe groups')
    _,pv,pa=cache['passenger'];ext=north_extent(edges,pv,pa,groups['motorway'],center);req(ext==plan['north_approach'],'north approach coverage differs from graph')
    return len(vehicles)

def topology_signature(net):
    return dict(edges=[(e.get('id'),e.get('from'),e.get('to'),e.get('function'),[(l.get('id'),l.get('index'),l.get('length'),l.get('speed')) for l in e.findall('lane')]) for e in net.findall('edge')],junctions=[(j.get('id'),j.get('type'),j.get('x'),j.get('y'),j.get('incLanes'),j.get('intLanes')) for j in net.findall('junction')],connections=[dict(c.attrib) for c in net.findall('connection')],tls=[ET.tostring(x,encoding='unicode') for x in net.findall('tlLogic')])

def build(raw,source,folder,cache,netconvert,profile,corner_detail=5):
    folder.mkdir(parents=True,exist_ok=False);cache.mkdir(parents=True,exist_ok=True);ledger=subset(raw,folder,source,profile);b2.write(folder/'candidate_manifest.json',ledger)
    rawnet=cache/'native.net.xml';args=[str(netconvert),'--osm-files',str(folder/'source.osm'),'--output-file',str(rawnet),'--junctions.join','false','--osm.layer-elevation','5','--osm.turn-lanes','true','--junctions.corner-detail',str(corner_detail)];b2.write(cache/'netconvert_args.json',args)
    with (cache/'netconvert.log').open('w',encoding='utf-8') as f:subprocess.run(args,stdout=f,stderr=subprocess.STDOUT,check=True,timeout=120)
    netpath=folder/'network.net.xml';grade=b2.harden(rawnet,netpath,folder/'source.osm');b2.write(folder/'elevation.json',grade);req(not grade['grade_failures'] and not grade['slope_violations'],'relative Z constraints unresolved')
    net=b2.xml(netpath,'net');changes=restrict_motorway(net,ledger);req(topology_signature(net)==topology_signature(b2.xml(rawnet,'net')),'native topology changed by geometry or class refinement');b2.dump(netpath,net);plan=plan_routes(net,ledger);write_routes(folder/'demand.rou.xml',plan)
    restr=dict(kind='m04_corridor',blocked_source_ways=plan['policy']['blocked_source_ways'],relations=ledger['restriction_relations'],movement_policy=plan['policy'],corridors=ledger['corridors'],motorway_class_policy=dict(source=LAW,article=25,excluded_classes=sorted(BAN),changed_lanes=changes,scope='ordinary traffic only; conservative motorway and ramp exclusion'),probes=plan);b2.write(folder/'restrictions.json',restr);validate_routes(net,b2.xml(folder/'demand.rou.xml','routes'),restr,ledger)
    b2.write(folder/'render_junction_repairs.json',network_ledger(netpath))
    b2.write(folder/'scenario.json',dict(schema_version=1,map_id=MAP_ID,map_revision='r1',config_file='simulation.sumocfg',step_ms=100,seed=101));(folder/'simulation.sumocfg').write_text('<configuration><input><net-file value="network.net.xml"/><route-files value="demand.rou.xml"/></input></configuration>',encoding='utf-8')
    w,s,e,n=ledger['retained_extent'];lon,lat=ledger['anchor']['lon'],ledger['anchor']['lat'];dx,dy=500/106850.,500/110650.
    def box(w,s,e,n):return [[w,s],[e,s],[e,n],[w,n],[w,s]]
    b2.write(folder/'boundary.geojson',dict(type='FeatureCollection',features=[dict(type='Feature',properties={'kind':'retained_envelope'},geometry={'type':'Polygon','coordinates':[box(w,s,e,n)]}),dict(type='Feature',properties={'kind':'hypothetical_incident_study_area','not_actual_incident':True},geometry={'type':'Polygon','coordinates':[box(lon-dx,lat-dy,lon+dx,lat+dy)]}),dict(type='Feature',properties={'kind':'source_interchange_anchor'},geometry={'type':'Point','coordinates':[lon,lat]})]))
    # Ground approach metadata from actual validated path; starting point is a simulation candidate, not a real depot.
    approaches=[x for x in plan['paths'] if x['group'] in ('ql14b_to_motorway','motorway_to_ql14b')];edges,_=edge_groups(net,ledger)
    b2.write(folder/'event_metadata.json',dict(kind='remote_incident',status='DOCUMENTED_NOT_ACTUATED',sources=HISTORY,historical_reference_queue_m=4000,reference='reported October 2026 queue >4km; not calibration',anchor=ledger['anchor'],north_approach=plan['north_approach'],unavailable_movements=plan['unavailable'],ground_approaches=[dict(group=x['group'],route=x['edges'],start_sumo=list(geom(edges[x['edges'][0]])[0]),distance_m=round(sum(length(edges[k]) for k in x['edges']),3),scope='hypothetical ground departure; no station location verified') for x in approaches],scenario_targets=['normal','high-demand/incident','recovery'],limitations='C1 demand, C2 incident/recovery logic, D1 terrain and UAV response deferred; no as-built claim'))
    (folder/'LICENSE.md').write_text('# OSM database\n© OpenStreetMap contributors — ODbL 1.0\nhttps://www.openstreetmap.org/copyright\nhttps://opendatacommons.org/licenses/odbl/1-0/\nSource snapshot, retrieval and SHA256: manifest.json. Source subset and derived SUMO network distributed under ODbL. Relative elevation and probe routes are modeling assumptions.\n',encoding='utf-8')
    files={p.name:b2.sha(p) for p in folder.iterdir() if p.is_file()};b2.write(folder/'manifest.json',dict(schema_version=1,map_id=MAP_ID,revision='r1',key=KEY,label=LABEL,quality='L1',files=files,source=source,scope='representative-fixed-routes-read-only'));(folder.parent/'.gitattributes').write_text('r1/* -text\n',encoding='ascii')
    return plan
