"""Bounded, source-preserving recovery of existing physical bindings.
No changes to OSM, SUMO topology, vehicle permissions or compiled road meshes.
Only publish candidates after physical surface validation; do not claim surveyed geometry.
"""
from collections import Counter, defaultdict
import math
import numpy as np
import shapely as sh
from shapely.geometry import LineString, Point
from . import r6_binding as b

PASS={'SOURCE_SURFACE_PASS','INTERNAL_SURFACE_PASS','UNIFIED_SURFACE_PASS','UNIFIED_INTERNAL_SURFACE_PASS'}
EXTERNAL=PASS-{'INTERNAL_SURFACE_PASS','UNIFIED_INTERNAL_SURFACE_PASS'}
# Model assumptions, not survey dimensions. Explicit SUMO vType widths take precedence.
WIDTHS={'passenger':1.8,'private':1.8,'taxi':1.8,'motorcycle':.8,'moped':.75,'delivery':2.2,'truck':2.55,'trailer':2.55,'bus':2.55,'coach':2.55,'emergency':2.55}
MOTOR=set(b.MOTOR); WALK={'footway','pedestrian','cycleway','path','steps','corridor','track'}

def envelope_width(lane, widths):
    allow=set(lane['allow']); deny=set(lane['disallow']); old=float(lane['width_m'])
    if not allow:return old  # unrestricted class set must not be narrowed by accident
    classes=allow-deny
    if not classes or not classes <= widths.keys():return old
    w=max(widths[c] for c in classes)+.30
    return w if w<=old+1e-8 else None

def scenario_envelope(lane,widths,complete):
    """For an explicitly enumerated scenario fleet only. Does not change lane capacity or permissions."""
    if not complete or not widths:return envelope_width(lane,WIDTHS)
    allow=set(lane['allow']);deny=set(lane['disallow']);classes=set(widths)-deny
    if allow:classes &= allow
    if not classes:return envelope_width(lane,WIDTHS)
    w=max(widths[c] for c in classes)+.30
    return w if w<=float(lane['width_m'])+1e-8 else None

def roadkey(x):return str(x) if str(x).startswith('way/') else 'way/'+str(x)

def access_ok(p,lane):
    t=p.get('tags',{});allow=set(lane.get('allow',[]));
    # Explicit prohibitions only. Conditional restrictions are not erased or interpreted as all-day.
    if str(t.get('motor_vehicle',t.get('vehicle',t.get('access','')))).lower() in {'no','private'}:return False
    if 'passenger' in allow and str(t.get('motorcar','')).lower()=='no':return False
    if 'truck' in allow and str(t.get('hgv','')).lower()=='no':return False
    return True

class SourceMatcher:
    def __init__(self,profiles):
        self.p=profiles;self.lines={};self.axes={};self.nodepos={};self.nodes={}
        for k,p in profiles.items():
            s=LineString(p['source_xy']);a=LineString(p['axis_xy'])
            if s.length<.05 or a.length<.05:continue
            self.lines[k]=s;self.axes[k]=a;self.nodes[k]=set(map(str,p['nodes']))
            for n,xy in zip(p['nodes'],p['source_xy']):self.nodepos[str(n)]=np.asarray(xy,float)
    def shared(self,a,c,xy,radius=15):
        if a==c:return True
        common=self.nodes.get(a,set())&self.nodes.get(c,set())
        return any(np.linalg.norm(self.nodepos[n]-xy)<=radius for n in common if n in self.nodepos)
    def match(self,lane,width):
        if width is None or not lane.get('vehicle') or lane.get('internal'):return None
        pts=np.asarray(lane['points'],float)
        if len(pts)<2 or not np.isfinite(pts).all():return None
        line=LineString(pts)
        if line.length<.05:return None
        # Require source identity evidence; do not snap to an unrelated parallel road.
        keys=sorted({roadkey(i) for i in lane['ids']} & self.lines.keys())
        keys=[k for k in keys if self.p[k].get('tags',{}).get('highway','').removesuffix('_link') in MOTOR and access_ok(self.p[k],lane)]
        if not keys or len(keys)>24:return None
        ss,qq=b.sampled(line,step=2.)
        if len(ss)>3000:return None  # bounded recovery, never truncate a route
        states=[]
        for i,(s,q) in enumerate(zip(ss,qq)):
            d=b.tangent(line,s);opts={}
            for k in keys:
                p=self.p[k];src=self.lines[k];ax=self.axes[k];st=src.project(Point(q));c=np.asarray(src.interpolate(st).coords[0]);v=b.tangent(src,st);dot=float(d@v)
                if abs(dot)<.5:continue
                sign=1 if dot>=0 else -1;tag=str(p.get('tags',{}).get('oneway','')).lower()
                if (tag in ('yes','true','1') or (p.get('oneway') and tag!='-1')) and sign<0 or tag=='-1' and sign>0:continue
                if p.get('role')=='TUNNEL':continue
                # Longitudinal extrapolation beyond a source segment is never permitted.
                longitudinal=float((q-c)@v)
                if abs(longitudinal)>.75:continue
                lat=float((q-c)@np.array([-v[1],v[0]]));half=float(p['width_m'])/2
                if abs(lat)+width/2>half+.10:continue
                t=st/src.length*ax.length;ac=np.asarray(ax.interpolate(t).coords[0]);av=b.tangent(ax,t);xy=ac+np.array([-av[1],av[0]])*lat
                if np.linalg.norm(xy-q)>3.:continue
                z=float(np.interp(t,p['station_m'],p['z_m']))+(.06 if p.get('role')=='GROUND' else 0.)
                opts[k]=(st,sign,np.r_[xy,z],abs(lat)+.5*(1-abs(dot)))
            if not opts:return None
            states.append(opts)
        # Minimum-cost source chain, only switch on shared OSM nodes. Retain distinct
        # histories to reject ambiguous near-equal parallel chains rather than pick arbitrarily.
        dp={k:[(v[3],(k,))] for k,v in states[0].items()}
        for i,opts in enumerate(states[1:],1):
            nxt={};step=ss[i]-ss[i-1]
            for k,v in opts.items():
                cand=[]
                for prev,hist in dp.items():
                    ov=states[i-1][prev]
                    if prev==k:
                        if v[1]!=ov[1] or (v[0]-ov[0])*v[1]<-.25 or abs(v[0]-ov[0])>step+2:continue
                    elif not self.shared(prev,k,(qq[i]+qq[i-1])/2,radius=step+2.):continue
                    if np.linalg.norm(v[2][:2]-ov[2][:2])>step+2.5 or abs(v[2][2]-ov[2][2])>max(.35,.15*step):continue
                    cand.extend((cost+v[3]+(.5 if prev!=k else 0),path+(k,)) for cost,path in hist)
                if cand:nxt[k]=sorted(cand,key=lambda x:(x[0],x[1]))[:2]
            dp=nxt
            if not dp:return None
        ranked=sorted((x for h in dp.values() for x in h),key=lambda x:(x[0],x[1]));cost,path=ranked[0]
        def chain(path):return [k for i,k in enumerate(path) if i==0 or k!=path[i-1]]
        seq=chain(path)
        if len(ranked)>1 and chain(ranked[1][1])!=seq and ranked[1][0]-cost<1.:return None
        xyz=np.array([opts[k][2] for opts,k in zip(states,path)])
        if len(xyz)<2:return None
        # Do not publish curves with discontinuous slopes or nearly zero movement.
        ds=np.linalg.norm(np.diff(xyz[:,:2],axis=0),axis=1);dz=abs(np.diff(xyz[:,2]));
        if np.any((ds<.01)&(dz>.02)) or np.any(dz>np.maximum(.1,ds*.12+.03)):return None
        return dict(lane_id=lane['lane_id'],edge_id=lane['edge_id'],length_m=lane['length_m'],vehicle=True,allow=lane['allow'],disallow=lane['disallow'],road_id=seq[-1],road_chain=seq,role=self.p[seq[-1]]['role'],status='SOURCE_BOUND_CANDIDATE',source_match=True,xyz_utm49n=xyz.tolist(),sumo_station_m=(ss/line.length*lane['length_m']).tolist(),model_envelope_width_m=width,recovery_method='SOURCE_NODE_CHAIN_DP')

def blend_connector(parts,start,end):
    if not parts or any(len(p)<2 for p in parts):return None
    start,end=np.asarray(start,float),np.asarray(end,float);gaps=[np.linalg.norm(parts[0][0]-start[:2]),np.linalg.norm(parts[-1][-1]-end[:2])]
    gaps.extend(np.linalg.norm(p[-1]-q[0]) for p,q in zip(parts,parts[1:]))
    if max(gaps)>5.:return None
    # Smooth endpoint displacement, with the original connector curvature retained.
    ps=[np.asarray(p,float).copy() for p in parts]
    for a,c in zip(ps,ps[1:]):a[-1]=c[0]=(a[-1]+c[0])/2
    lengths=[LineString(p).length for p in ps];total=sum(lengths)
    if min(lengths)<.05 or total<.1:return None
    d0=start[:2]-ps[0][0];d1=end[:2]-ps[-1][-1];out=[];walk=0.
    for p,L in zip(ps,lengths):
        s,q=b.sampled(LineString(p),step=1.);t=(walk+s)/total;h=t*t*(3-2*t);xy=q+(1-h[:,None])*d0+h[:,None]*d1;z=start[2]+t*(end[2]-start[2]);xyz=np.c_[xy,z];ds=np.linalg.norm(np.diff(xy,axis=0),axis=1)
        if np.any(ds<.01) or np.any(abs(np.diff(z))>ds*.12+.02):return None
        out.append(xyz);walk+=L
    out[0][0]=start;out[-1][-1]=end
    return out

def endpoint_road(row,first):
    chain=row.get('road_chain') or [row.get('road_id')]
    return chain[0 if first else -1]

def conservation(records,profiles,extent,nodes):
    rows=[]
    for r in records:
        k=str(r['id']);tags=r['tags'];g=sh.force_2d(r['geometry']);c=g.intersection(extent);L=float(c.length)
        if L<=.05:continue
        h=tags.get('highway','').removesuffix('_link');p=profiles.get(k)
        if h not in MOTOR|WALK:
            # Preserve inventory of unsupported source categories without silently deleting them.
            status='NON_NETWORK_FEATURE' if h in {'construction','proposed','platform','raceway','bus_stop','rest_area','services','elevator','escape','corridor'} else 'UNCLASSIFIED_SOURCE_FEATURE'
        elif p is None:status='MISSING_PHYSICAL_ROAD'
        elif list(map(str,nodes.get(k.removeprefix('way/'),[])))!=list(map(str,p.get('nodes',[]))):status='SOURCE_NODE_SEQUENCE_CHANGED'
        else:
            src=LineString(p['source_xy']);axis=LineString(p['axis_xy']);delta=g.hausdorff_distance(src)
            status='PRESERVED' if delta<=.05 else 'SOURCE_GEOMETRY_CHANGED'
            if status=='PRESERVED' and c.difference(axis.buffer(3.)).length>.5:status='AXIS_DEVIATION_REVIEW'
        rows.append(dict(road_id=k,highway=h,source_length_in_extent_m=L,status=status))
    counts=Counter(r['status'] for r in rows);blocking=[r for r in rows if r['status'] not in {'PRESERVED','NON_NETWORK_FEATURE'}]
    return dict(pass_=not blocking and bool(rows),counts=dict(counts),blocking=blocking,rows=rows,**{'pass':not blocking and bool(rows)})

def acceptance(gates,missing_evidence=()):
    # Missing implementation/evidence is explicitly distinct from measured failures.
    if missing_evidence:return 'R61U_INCOMPLETE_SCOPE',2
    return ('R61U_PASS',0) if gates and all(v is True for v in gates.values()) else ('R61U_BLOCKED',2)


def via_chain(c,lanes,nexts):
    target=c['to_lane'];v=c.get('via');chain=[];seen=set()
    while v:
        if v in seen or v not in lanes or not lanes[v]['internal']:return None
        seen.add(v);chain.append(v)
        candidates={x.get('via') or x['to_lane'] for x in nexts.get(v,[]) if x['to_lane']==target or lanes.get(x['to_lane'],{}).get('internal')}
        if not candidates:return None
        if len(candidates)!=1:return None
        v=next(iter(candidates))
        if v==target:return chain
    return chain if not c.get('via') else None

def scenario_fleet(files):
    import xml.etree.ElementTree as ET
    types={};refs=set();complete=True;route_sequences=[];dynamic=0
    for file in files:
        with b.openxml(file) as f:root=ET.parse(f).getroot()
        for e in root.iter():
            if e.tag=='vType':
                cl=e.get('vClass','passenger');w=float(e.get('width',WIDTHS.get(cl,0)))
                if not math.isfinite(w) or w<=0:complete=False;continue
                types.setdefault(e.get('id',''),[]).append((cl,w))
            elif e.tag in ('vehicle','flow','trip'):
                refs.add(e.get('type','DEFAULT_VEHTYPE'))
                if e.get('from') and e.get('to') and not e.get('route') and e.find('route') is None:dynamic+=1
            elif e.tag in ('vTypeDistribution','routeDistribution','include'):complete=False
            elif e.tag=='route' and e.get('edges'):route_sequences.append(tuple(e.get('edges').split()))
    widths={}
    if not refs:complete=False
    for ref in refs:
        items=[('passenger',1.8)] if ref=='DEFAULT_VEHTYPE' else types.get(ref,[])
        if not items:complete=False
        for cl,w in items:widths[cl]=max(widths.get(cl,0),w)
    return widths,complete,sorted(set(route_sequences)),dynamic

def restriction_index(restrictions):
    index=defaultdict(list)
    for r in restrictions:
        for m in r.get('members',[]):
            if m.get('role')=='from':index[roadkey(m.get('ref'))].append(r)
    return index

def source_restrictions(c,a,z,restrictions,common=None):
    # Do not guess conditional rules or via-way restrictions. Preserve them in the audit.
    f=endpoint_road(a,False);t=endpoint_road(z,True)
    for r in (restrictions.get(f,[]) if isinstance(restrictions,dict) else restrictions):
        tags=r.get('tags',{});members=r.get('members',[])
        fr={roadkey(m.get('ref')) for m in members if m.get('role')=='from'};to={roadkey(m.get('ref')) for m in members if m.get('role')=='to'}
        if f not in fr:continue
        via_nodes={str(m.get('ref')) for m in members if m.get('role')=='via' and m.get('type') in ('n','node')}
        if via_nodes and common is not None and not (via_nodes&common):continue
        # via-node applicability established by the caller's shared-source node check;
        # unknown or conditional semantics must not be silently relaxed.
        kind=tags.get('restriction','');complex_rule=any(str(k).startswith('restriction:') for k in tags) or bool(tags.get('except')) or any(m.get('role')=='via' and m.get('type') not in ('n','node') for m in members)
        if complex_rule and (t in to or str(kind).startswith('only_')):return False
        if str(kind).startswith('no_') and t in to:return False
        if str(kind).startswith('only_') and t not in to:return False
    return True

def source_connection(matcher,a,z,restrictions):
    f=endpoint_road(a,False);t=endpoint_road(z,True)
    if f not in matcher.lines or t not in matcher.lines:return False
    start=np.asarray(a['xyz_utm49n'][-1]);end=np.asarray(z['xyz_utm49n'][0]);mid=(start[:2]+end[:2])/2
    common={n for n in matcher.nodes[f]&matcher.nodes[t] if np.linalg.norm(matcher.nodepos[n]-mid)<=15}
    if f!=t:
        if not common:return False
    else:
        # Same way may be split by SUMO; cannot connect opposite ends of a long way.
        if np.linalg.norm(start[:2]-end[:2])>20:return False
    return source_restrictions({},a,z,restrictions,common)

def recover(root,meta,profiles,rows,lanes,connections,restrictions,widths,complete):
    from . import r6_surface as surface
    matcher=SourceMatcher(profiles);old_status={k:r['status'] for k,r in rows.items()};attempts=Counter();proposed={};qa_lanes={}
    eligible={'WIDTH_CONFLICT','SOURCE_ID_GEOMETRY_CONFLICT','MESH_SURFACE_CONFLICT','UNMAPPED','AMBIGUOUS','SPATIAL_SURFACE_PASS_ID_REVIEW'}
    for k,r in rows.items():
        l=lanes[k]
        if l['internal'] or old_status[k] not in eligible:continue
        w=scenario_envelope(l,widths,complete);attempts['external_attempted']+=1
        candidate=matcher.match(l,w)
        if candidate is None:continue
        # Preserve actual centerline and source direction. The vehicle envelope is a
        # separate verification contract, not a change to SUMO lane width or capacity.
        proposed[k]=candidate;qa_lanes[k]=dict(l,width_m=w+.30);attempts['external_candidate']+=1
    qa1=surface.validate_surfaces(root,meta,proposed,qa_lanes) if proposed else {'lanes_checked':0,'lanes_passed':0,'failed_lanes':[]}
    for k,r in proposed.items():
        if r['status']=='SOURCE_SURFACE_PASS':
            r['status']='UNIFIED_SURFACE_PASS';rows[k]=r;attempts['external_recovered']+=1
    # Previously verified lanes never move. Reconcile missing connectors only after
    # the exterior candidates have passed the actual road triangles.
    nexts=defaultdict(list)
    for c in connections:nexts[c['from_lane']].append(c)
    options=defaultdict(list);candidate_chains=[]
    for c in connections:
        f,t=c['from_lane'],c['to_lane'];a=rows.get(f,{});z=rows.get(t,{})
        if a.get('status') not in EXTERNAL or z.get('status') not in EXTERNAL or not c.get('via'):continue
        chain=via_chain(c,lanes,nexts)
        if not chain or all(rows[v]['status'] in PASS for v in chain):continue
        if not source_connection(matcher,a,z,restrictions):continue
        # Do not partially repair a shared connector chain with conflicting endpoints.
        if any(rows[v]['status'] in PASS for v in chain):continue
        xyz=blend_connector([lanes[v]['points'] for v in chain],a['xyz_utm49n'][-1],z['xyz_utm49n'][0]);attempts['internal_chain_attempted']+=1
        if xyz is None:continue
        staged=[]
        for v,p in zip(chain,xyz):
            l=lanes[v];w=scenario_envelope(l,widths,complete)
            if w is None:break
            dist=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1))]
            r=dict(rows[v],status='INTERNAL_CANDIDATE_SURFACE_REVIEW',xyz_utm49n=p.tolist(),sumo_station_m=(dist/dist[-1]*l['length_m']).tolist(),from_lane=f,to_lane=t,model_envelope_width_m=w,recovery_method='SOURCE_JUNCTION_ENDPOINT_BLEND')
            staged.append((v,r))
        if len(staged)==len(chain):
            candidate_chains.append(tuple(chain))
            for v,r in staged:options[v].append(r)
    proposed={};qa_lanes={}
    for k,opts in options.items():
        a=opts[0];p=np.asarray(a['xyz_utm49n']);
        if any(np.asarray(o['xyz_utm49n']).shape!=p.shape or not np.allclose(o['xyz_utm49n'],p,atol=.03,rtol=0) for o in opts[1:]):continue
        proposed[k]=a;qa_lanes[k]=dict(lanes[k],width_m=a['model_envelope_width_m']+.30)
    qa2=surface.validate_surfaces(root,meta,proposed,qa_lanes) if proposed else {'lanes_checked':0,'lanes_passed':0,'failed_lanes':[]}
    complete_chains={v for ch in candidate_chains if all(k in proposed and proposed[k]['status']=='INTERNAL_SURFACE_PASS' for k in ch) for v in ch}
    for k,r in proposed.items():
        if k in complete_chains:r['status']='UNIFIED_INTERNAL_SURFACE_PASS';rows[k]=r;attempts['internal_recovered']+=1
    # Old pass rows stay byte-for-byte semantically unchanged; rejected candidates are discarded.
    assert all(rows[k]['status']==s for k,s in old_status.items() if s in PASS)
    return dict(attempts=dict(attempts),before=dict(Counter(old_status.values())),after=dict(Counter(r['status'] for r in rows.values())),external_surface=qa1,internal_surface=qa2)

def route_proof(sequences,rows,edges,lanes,connections,matcher,restrictions):
    nexts=defaultdict(list);by_pair=defaultdict(list)
    for c in connections:
        nexts[c['from_lane']].append(c)
        if c['from_lane'] in lanes and c['to_lane'] in lanes and not lanes[c['from_lane']]['internal'] and not lanes[c['to_lane']]['internal']:by_pair[(lanes[c['from_lane']]['edge_id'],lanes[c['to_lane']]['edge_id'])].append(c)
    required_edges={e for seq in sequences for e in seq};required_lanes={k for e in required_edges for k in edges.get(e,{}).values() if lanes[k]['vehicle']};missing=sorted(k for k in required_lanes if rows[k]['status'] not in EXTERNAL or any(p not in matcher.p or not access_ok(matcher.p[p],lanes[k]) for p in (rows[k].get('road_chain') or [rows[k].get('road_id')])))
    unknown=sorted(required_edges-edges.keys());pairs={p for seq in sequences for p in zip(seq,seq[1:])};bad=[];valid_links=defaultdict(list)
    for a,c in sorted(pairs):
        for x in by_pair[(a,c)]:
            f,t=x['from_lane'],x['to_lane']
            if rows[f]['status'] not in EXTERNAL or rows[t]['status'] not in EXTERNAL:continue
            if not source_connection(matcher,rows[f],rows[t],restrictions):continue
            chain=via_chain(x,lanes,nexts)
            if chain is None or any(rows[v]['status'] not in PASS for v in chain):continue
            path=[f,*chain,t]
            if any(np.linalg.norm(np.asarray(rows[v]['xyz_utm49n'][-1])-np.asarray(rows[w]['xyz_utm49n'][0]))>.25 for v,w in zip(path,path[1:])):continue
            valid_links[(a,c)].append((f,t))
        if not valid_links[(a,c)]:bad.append([a,c])
    # Require a connected lane path through each explicit route; pairwise reachability alone is insufficient.
    bad_routes=[]
    for seq in sequences:
        active={k for k in edges.get(seq[0],{}).values() if rows[k]['status'] in EXTERNAL} if seq else set()
        for a,c in zip(seq,seq[1:]):active={t for f,t in valid_links[(a,c)] if f in active}
        if not active:bad_routes.append(list(seq))
    return dict(required_lanes=len(required_lanes),missing_lanes=missing,unknown_edges=unknown,required_pairs=len(pairs),blocked_pairs=bad,explicit_unique_routes=len(sequences),blocked_routes=bad_routes,**{'pass':bool(sequences) and not(missing or unknown or bad or bad_routes)})
