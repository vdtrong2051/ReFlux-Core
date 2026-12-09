"""Incremental cross-section reconciliation. Never delete lanes or widen source roads.
An LP chooses a bounded constant lateral shift per lane; previously verified lanes are locked.
A candidate must subsequently pass actual mesh checks and all overlapping sections are checked
as a group. This is a static binding repair, not a new SUMO network or a swept-volume proof.
"""
from dataclasses import dataclass
from collections import defaultdict, Counter
from pathlib import Path
import numpy as np
from scipy.optimize import linprog
from shapely.geometry import LineString, Point
from . import r6_binding as b, r61u as u

@dataclass
class Section:
    lane_id: str
    station: list
    offset: list
    width: float
    locked: bool


def solve_section(road_width, sections, max_shift=1.0):
    """Conservative simultaneous lateral clearance, preserving lane order and capacity."""
    if not sections:return {}
    n=len(sections); A=[];B=[];bounds=[];h=road_width/2
    def add(i,j,rhs):
        row=np.zeros(2*n);row[i]=1
        if j is not None:row[j]=-1
        A.append(row);B.append(rhs)
    for i,x in enumerate(sections):
        o=np.asarray(x.offset,float);t=np.asarray(x.station,float)
        if not len(o) or len(o)!=len(t) or not np.isfinite(o).all() or not np.isfinite(t).all() or x.width<=0 or np.any(np.diff(t)<=0):return None
        l=max(-max_shift,-h+x.width/2-o.min());r=min(max_shift,h-x.width/2-o.max())
        if x.locked:l=max(l,0.);r=min(r,0.)
        if l>r+1e-8:return None
        bounds.append((l,max(l,r)))
    for i,x in enumerate(sections):
        for j in range(i+1,n):
            y=sections[j];lo=max(x.station[0],y.station[0]);hi=min(x.station[-1],y.station[-1])
            if hi-lo<=.05:continue
            t=np.unique(np.r_[lo,hi,[v for v in x.station if lo<v<hi],[v for v in y.station if lo<v<hi]])
            d=np.interp(t,y.station,y.offset)-np.interp(t,x.station,x.offset)
            if np.min(d)<=0<=np.max(d):return None
            gap=(x.width+y.width)/2
            if d.min()>0:add(i,j,float(d.min()-gap))
            else:add(j,i,float(-d.max()-gap))
    for i in range(n):
        row=np.zeros(2*n);row[i]=1;row[n+i]=-1;A.append(row);B.append(0.)
        row=np.zeros(2*n);row[i]=-1;row[n+i]=-1;A.append(row);B.append(0.)
    res=linprog(np.r_[np.zeros(n),np.ones(n)],A_ub=np.array(A),b_ub=np.array(B),bounds=bounds+[(0,None)]*n,method='highs')
    return {s.lane_id:float(v) for s,v in zip(sections,res.x[:n])} if res.success else None


def allowed(lane,cl):
    a=lane['allow'];d=lane['disallow'];return (not a or 'all' in a or cl in a) and cl not in d and 'all' not in d


def route_path(seq,cl,edges,lanes,links):
    """Sufficient witness only: no unproven lane changes are assumed."""
    if not seq:return False
    active={k for k in edges.get(seq[0],{}).values() if allowed(lanes[k],cl)}
    for a,c in zip(seq,seq[1:]):
        active={t for f,t,ch in links.get((a,c),[]) if f in active and all(allowed(lanes[k],cl) for k in [t,*ch])}
    return bool(active)


def demand_routes(files):
    """Parse each file's own type and route namespace; do not merge unrelated IDs."""
    import xml.etree.ElementTree as ET
    result=set();unresolved=[]
    for file in files:
        with b.openxml(file) as f:r=ET.parse(f).getroot()
        types={x.get('id'):x.get('vClass','passenger') for x in r.findall('vType')};routes={x.get('id'):tuple(x.get('edges','').split()) for x in r.findall('route') if x.get('id')}
        for x in r:
            if x.tag not in ('vehicle','flow','trip'):continue
            cl=types.get(x.get('type','DEFAULT_VEHTYPE'),'passenger' if x.get('type','DEFAULT_VEHTYPE')=='DEFAULT_VEHTYPE' else None)
            ch=x.find('route');seq=tuple(ch.get('edges','').split()) if ch is not None else routes.get(x.get('route'))
            if cl and seq:result.add((cl,seq))
            else:unresolved.append((str(file),x.get('id')))
    return sorted(result),unresolved


def decision(gates):
    if any(v is False for v in gates.values()):return 'FAIL'
    if not gates or any(v is not True for v in gates.values()):return 'EVIDENCE_MISSING'
    return 'PASS'


def cross_section(p,row,lane,width,locked):
    """Extract offsets from already mapped coordinates. Reject ambiguous projection."""
    if width is None or not row.get('xyz_utm49n') or p.get('role')!='GROUND':return None
    q=np.asarray(row['xyz_utm49n'],float);axis=LineString(p['axis_xy']);st=np.array([axis.project(Point(x[:2])) for x in q]);d=np.diff(st)
    if abs(st[-1]-st[0])<.05:return None
    reverse=st[-1]<st[0]
    if np.any(d*(-1 if reverse else 1)<-.10):return None
    tangent=np.array([b.tangent(axis,t) for t in st]);normal=np.c_[-tangent[:,1],tangent[:,0]];center=np.array([axis.interpolate(t).coords[0] for t in st]);offset=np.sum((q[:,:2]-center)*normal,axis=1)
    order=np.argsort(st);t=st[order];v=offset[order];keep=np.r_[True,np.diff(t)>1e-6]
    if len(t[keep])<2:return None
    return Section(lane['lane_id'],t[keep].tolist(),v[keep].tolist(),width,locked),normal


def section_candidates(profiles, rows, lanes, widths, complete):
    """Only width conflicts with explicit matching road are shifted, alongside all
    known overlapping motor lanes. Missing/ambiguous neighbouring rows block a shift.
    Group must pass surface validation atomically; don't mutate original rows here.
    """
    groups=defaultdict(list);uncertain=defaultdict(set);targets=set();counts=Counter()
    for k,l in lanes.items():
        if l['internal'] or not l['vehicle']:continue
        r=rows.get(k,{});ids={u.roadkey(i) for i in l['ids']} & profiles.keys();road=r.get('road_id')
        if len(ids)!=1 or road not in ids or not r.get('source_match',False):
            for i in ids:uncertain[i].add(k)
            continue
        if r['status'] not in u.EXTERNAL|{'WIDTH_CONFLICT','SOURCE_BOUND_CANDIDATE','MESH_SURFACE_CONFLICT'}:
            uncertain[road].add(k);continue
        if r['status']=='WIDTH_CONFLICT':targets.add(road)
        groups[road].append((k,r,l))
    out={};atomic={}
    for road in sorted(targets):
        if uncertain[road]:counts['ambiguous_neighbour']+=1;continue
        p=profiles[road];records=[];normals={}
        for k,r,l in groups[road]:
            w=u.scenario_envelope(l,widths,complete);sc=cross_section(p,r,l,w,r['status']!='WIDTH_CONFLICT')
            if sc is None:break
            rec,normal=sc;records.append(rec);normals[k]=normal
        if len(records)!=len(groups[road]):counts['unsupported_section']+=1;continue
        if len(records)>80:counts['large_group']+=1;continue
        sol=solve_section(float(p['width_m']),records)
        if sol is None:counts['infeasible_section']+=1;continue
        members=[]
        for k,r,l in groups[road]:
            if r['status']!='WIDTH_CONFLICT':continue
            if not u.access_ok(p,l):break
            xyz=np.array(r['xyz_utm49n'],float);xyz[:,:2]+=normals[k]*sol[k]
            d=np.linalg.norm(np.diff(xyz[:,:2],axis=0),axis=1)
            if np.any(d<1e-5) or np.any(abs(np.diff(xyz[:,2]))>np.maximum(.10,d*.12+.03)):break
            candidate=dict(r,xyz_utm49n=xyz.tolist(),status='SOURCE_BOUND_CANDIDATE',road_chain=[road],model_envelope_width_m=u.scenario_envelope(l,widths,complete),recovery_method='JOINT_CROSS_SECTION_LP',lateral_shift_m=sol[k]);out[k]=candidate;members.append(k)
        if len(members)!=sum(r['status']=='WIDTH_CONFLICT' for k,r,l in groups[road]):
            for k in members:out.pop(k,None)
            counts['invalid_candidate']+=1;continue
        atomic[road]=members;counts['feasible_section']+=1
    return out,atomic,dict(counts)


def validate_sections(root,meta,profiles,rows,lanes,widths,complete):
    from . import r6_surface as surface
    candidates,atomic,counts=section_candidates(profiles,rows,lanes,widths,complete)
    qa_lanes={k:dict(lanes[k],width_m=r['model_envelope_width_m']+.30) for k,r in candidates.items()}
    qa=surface.validate_surfaces(root,meta,candidates,qa_lanes)
    accepted=0
    for members in atomic.values():
        if all(candidates[k]['status']=='SOURCE_SURFACE_PASS' for k in members):
            for k in members:candidates[k]['status']='UNIFIED_SURFACE_PASS';rows[k]=candidates[k];accepted+=1
    return dict(groups=counts,candidates=len(candidates),accepted=accepted,surface=qa)

class EndpointChains:
    """Bounded fallback for explicit origId chains. Enumerate directed source
    endpoint joins, not geographic nearest neighbours; no source edits.
    """
    def __init__(self, profiles):
        self.p=profiles
    def match(self,lane,width):
        import shapely as sh
        if width is None or lane['internal'] or not lane['vehicle']:return None
        keys=sorted({u.roadkey(k) for k in lane['ids']} & self.p.keys())
        if not 2<=len(keys)<=8:return None
        line=LineString(lane['points']);length=line.length
        if length<.05:return None
        s,q=b.sampled(line,step=2.);points=sh.points(q);options={};heads=defaultdict(list)
        for k in keys:
            p=self.p[k];tag=p['tags'];h=tag.get('highway','').removesuffix('_link')
            if h not in u.MOTOR or not u.access_ok(p,lane) or p.get('role')=='TUNNEL':continue
            for sign in (1,-1):
                on=str(tag.get('oneway','')).lower()
                if (on in ('yes','1','true') or p.get('oneway') and on!='-1') and sign==-1 or on=='-1' and sign==1:continue
                src=np.asarray(p['source_xy'],float)[::sign];axis=np.asarray(p['axis_xy'],float)[::sign];stations=np.asarray(p['station_m'],float);z=np.asarray(p['z_m'],float)[::sign]
                if sign==-1:stations=stations[-1]-stations[::-1]
                if len(src)<2 or len(axis)<2:continue
                n=p['nodes'][::sign];key=(k,sign);options[key]=(src,axis,stations,z,str(n[0]),str(n[-1]));heads[str(n[0])].append(key)
        paths=[];budget=128;overflow=False
        def walk(path):
            nonlocal overflow
            if len(paths)>=budget:overflow=True;return
            paths.append(tuple(path));tail=options[path[-1]][-1]
            for nxt in heads[tail]:
                if nxt[0] in {x[0] for x in path}:continue
                prev=options[path[-1]];cur=options[nxt]
                if np.linalg.norm(prev[0][-1]-cur[0][0])>.05 or np.linalg.norm(prev[1][-1]-cur[1][0])>.25 or abs(prev[3][-1]-cur[3][0])>.20:continue
                walk(path+[nxt])
        for k in options:walk([k])
        if overflow:return None
        candidates=[]
        for path in paths:
            if len(path)<2:continue
            srcs=[options[k][0] for k in path];src=LineString(np.concatenate([srcs[0],*[v[1:] for v in srcs[1:]]]))
            st=sh.line_locate_point(src,points);d=sh.distance(src,points)
            if st[-1]-st[0]<min(2.,.6*length) or np.any(np.diff(st)<-.15) or np.max(d)>max(float(self.p[k]['width_m'])/2 for k,_ in path)+.1:continue
            # Disallow folding along a much longer path (projection must track station).
            if np.max(abs(np.diff(st)))>max(8.,np.max(np.diff(s))+3.):continue
            lengths=np.array([LineString(v).length for v in srcs]);bounds=np.r_[0,np.cumsum(lengths)];which=np.clip(np.searchsorted(bounds,st,side='right')-1,0,len(path)-1)
            if len(set(which))<2:continue
            xyz=np.empty((len(st),3));ok=True
            for i,key in enumerate(path):
                ids=np.flatnonzero(which==i)
                if not len(ids):continue
                k,sign=key;pr=self.p[k];a,ax,stations,z,_,_=options[key];ls=LineString(a);la=LineString(ax);t=np.clip(st[ids]-bounds[i],0,ls.length);v=t/ls.length*la.length
                sc=sh.get_coordinates(sh.line_interpolate_point(ls,t));ac=sh.get_coordinates(sh.line_interpolate_point(la,v));sv=np.array([b.tangent(ls,x) for x in t]);av=np.array([b.tangent(la,x) for x in v]);sn=np.c_[-sv[:,1],sv[:,0]];an=np.c_[-av[:,1],av[:,0]];rel=q[ids]-sc;lat=np.sum(rel*sn,axis=1);long=np.sum(rel*sv,axis=1)
                # Preserve both longitudinal and transverse residuals at bends, but
                # never extrapolate beyond the original directed source chain ends.
                if np.max(abs(lat))+width/2>float(pr['width_m'])/2+.10 or np.max(abs(long))>2.0:ok=False;break
                xx=ac+an*lat[:,None]+av*long[:,None];zz=np.interp(v,stations,z)+(.06 if pr['role']=='GROUND' else 0.)
                xyz[ids]=np.c_[xx,zz]
            if not ok or np.max(np.linalg.norm(xyz[:,:2]-q,axis=1))>3:continue
            ds=np.linalg.norm(np.diff(xyz[:,:2],axis=0),axis=1)
            if np.any(ds<1e-6) or np.any(abs(np.diff(xyz[:,2]))>np.maximum(.10,.12*ds+.03)):continue
            used=[path[i][0] for i in sorted(set(which))];score=float(d.mean()+.5*abs(length-(st[-1]-st[0]))/length);candidates.append((score,used,xyz))
        if not candidates:return None
        candidates.sort(key=lambda x:(x[0],x[1]));best=candidates[0]
        if any(c[1]!=best[1] and c[0]-best[0]<.15 for c in candidates[1:]):return None
        _,seq,xyz=best
        return dict(lane_id=lane['lane_id'],edge_id=lane['edge_id'],length_m=lane['length_m'],vehicle=True,allow=lane['allow'],disallow=lane['disallow'],road_id=seq[-1],road_chain=seq,role=self.p[seq[-1]]['role'],status='SOURCE_BOUND_CANDIDATE',source_match=True,xyz_utm49n=xyz.tolist(),sumo_station_m=(s/length*lane['length_m']).tolist(),model_envelope_width_m=width,recovery_method='DIRECTED_ENDPOINT_CHAIN')


def source_ledger(records,profiles,extent,nodes):
    """Retain explicitly non-road infrastructure in the ledger, not in motor-road gates."""
    tags={str(r['id']):r['tags'] for r in records};result=u.conservation(records,profiles,extent,nodes)
    for row in result['rows']:
        t=tags[row['road_id']]
        if row['status']=='UNCLASSIFIED_SOURCE_FEATURE' and not t.get('highway') and (t.get('railway') or t.get('waterway') or t.get('man_made')=='bridge'):
            row['status']='NON_ROAD_INFRASTRUCTURE';row['reason']='explicit railway/waterway/structure tag; retained in inventory, not motor-road graph'
    result['counts']=dict(Counter(r['status'] for r in result['rows']));result['blocking']=[r for r in result['rows'] if r['status'] not in ('PRESERVED','NON_NETWORK_FEATURE','NON_ROAD_INFRASTRUCTURE')];result['pass']=result['pass_']=not result['blocking'] and bool(result['rows'])
    return result


def network_class_proof(net,files,lanes,edges,connections):
    """Permission reachability only: permits legal adjacent changes on an edge.
    This is not proof that a lane change fits at a particular speed or density.
    """
    import xml.etree.ElementTree as ET
    with b.openxml(net) as file:root=ET.parse(file).getroot()
    rules={l.get('id'):(l.get('changeLeft','all').split(),l.get('changeRight','all').split()) for e in root.findall('edge') for l in e.findall('lane')}
    routes,unresolved=demand_routes(files);nexts=defaultdict(list);links=defaultdict(list)
    for c in connections:nexts[c['from_lane']].append(c)
    for c in connections:
        a,z=c['from_lane'],c['to_lane']
        if a not in lanes or z not in lanes or lanes[a]['internal'] or lanes[z]['internal']:continue
        chain=u.via_chain(c,lanes,nexts)
        if chain is not None:links[(lanes[a]['edge_id'],lanes[z]['edge_id'])].append((a,z,chain,c))
    def closure(active,e,cl):
        indices={int(i):k for i,k in edges.get(e,{}).items()};active=set(active);stack=list(active)
        while stack:
            lid=stack.pop();i=lanes[lid]['index']
            for delta,r in [(1,rules[lid][0]),(-1,rules[lid][1])]:
                t=indices.get(i+delta)
                if t is not None and t not in active and ('all' in r or cl in r) and allowed(lanes[t],cl):active.add(t);stack.append(t)
        return active
    blocked=[];direct=0;required=set()
    for cl,seq in routes:
        for e in seq:required.update(k for k in edges.get(e,{}).values() if allowed(lanes[k],cl))
        direct_links={}
        active={k for k in edges.get(seq[0],{}).values() if allowed(lanes[k],cl)}
        for a,z in zip(seq,seq[1:]):
            active=closure(active,a,cl);valid=[]
            for f,t,ch,c in links.get((a,z),[]):
                ca=c.get('allow','').split();cd=c.get('disallow','').split()
                if (not ca or 'all' in ca or cl in ca) and cl not in cd and 'all' not in cd and all(allowed(lanes[k],cl) for k in [f,t,*ch]):valid.append((f,t,ch))
            direct_links[(a,z)]=valid;active={t for f,t,ch in valid if f in active}
        if not active:blocked.append(dict(vclass=cl,edges=list(seq)))
        elif route_path(seq,cl,edges,lanes,direct_links):direct+=1
    return dict(scope='SUMO_PERMISSION_GRAPH_ONLY_NOT_SOURCE_OR_PHYSICAL_VALIDATION',class_routes=len(routes),direct_lane_witness=direct,with_adjacent_lane_change_witness=len(routes)-len(blocked),blocked_routes=blocked,unresolved_demands=unresolved,required_class_permitted_lanes=sorted(required),**{'pass':bool(routes) and not(blocked or unresolved)})
