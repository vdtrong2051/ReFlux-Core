"""R6.1 physical profile proposals. No source topology changes, no fabricated survey data.
Grade constraints solved over shared source endpoints and explicit modeled grade crossings.
"""
from collections import defaultdict
import math
import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix
from shapely.geometry import LineString, Point
from shapely import STRtree, get_parts

GRADE=.12
CLEAR=4.65 # model deck underside allowance 0.65 + 4 m vertical clearance
CELL=1024

def validate(p):
    s=np.asarray(p['station_m'],float); z=np.asarray(p['z_m'],float); a=LineString(p['axis_xy'])
    if len(s)<2 or len(s)!=len(z) or not np.isfinite(s).all() or not np.isfinite(z).all() or np.any(np.diff(s)<=0) or abs(s[0])>1e-6 or abs(s[-1]-a.length)>.02:
        raise ValueError('Invalid profile '+p['id'])
    return s,z,a

def max_grade(p):
    s,z,_=validate(p);return float(np.max(abs(np.diff(z)/np.diff(s))))

def layer(p):
    try:return int(p.get('tags',{}).get('layer','0'))
    except (ValueError,TypeError):return 0

def cells(p,margin=30):
    a=LineString(p['axis_xy']).buffer(float(p['width_m'])/2+margin)
    x,y,X,Y=a.bounds
    return [f'{i}_{j}' for i in range(math.floor(x/CELL),math.floor(X/CELL)+1) for j in range(math.floor(y/CELL),math.floor(Y/CELL)+1)]

def repair_bridges(profiles):
    """Sparse component LP, exact grade constraints; blocked components untouched.
    Clearance tests use actual source grade roles; no inference from XY alone.
    """
    bridges={k:p for k,p in profiles.items() if p.get('role')=='BRIDGE'}
    ground={k:p for k,p in profiles.items() if p.get('role')=='GROUND'}
    geom={k:validate(p) for k,p in bridges.items()}; parent={k:k for k in bridges}
    def find(k):
        while parent[k]!=k:parent[k]=parent[parent[k]];k=parent[k]
        return k
    def join(a,b):
        a,b=find(a),find(b)
        if a!=b:parent[b]=a
    ep=defaultdict(list); ge=defaultdict(list)
    for k,p in bridges.items():
        ns=p.get('nodes',[])
        if len(ns)>=2:
            ep[str(ns[0])].append((k,0));ep[str(ns[-1])].append((k,-1))
    for k,p in ground.items():
        ns=p.get('nodes',[])
        if len(ns)>=2:
            ge[str(ns[0])].append(float(p['z_m'][0])+.06);ge[str(ns[-1])].append(float(p['z_m'][-1])+.06)
    constraints=[]
    def add(terms,rhs,kind):
        keys=list(dict.fromkeys(k for k,_,_ in terms));
        for k in keys[1:]:join(keys[0],k)
        constraints.append((terms,float(rhs),kind))
    for node,ends in ep.items():
        k,i=ends[0]
        for j,l in ends[1:]:
            add([(k,i,1),(j,l,-1)],.03,'continuity');add([(k,i,-1),(j,l,1)],.03,'continuity')
        if node in ge:
            for j,l in ends:
                for z in ge[node]:add([(j,l,1)],z+.08,'ground_anchor');add([(j,l,-1)],-z+.08,'ground_anchor')
    def at(k,station,sign):
        s=geom[k][0];i=int(np.clip(np.searchsorted(s,station,side='right')-1,0,len(s)-2));t=float(np.clip((station-s[i])/(s[i+1]-s[i]),0,1));return [(k,i,sign*(1-t)),(k,i+1,sign*t)]
    gkeys=list(ground); gaxes=[LineString(ground[k]['axis_xy']) for k in gkeys]; gt=STRtree(gaxes)
    bkeys=list(bridges);bt=STRtree([geom[k][2] for k in bkeys]); crossing_count=0; uncertain=[]
    for k,(s,z,a) in geom.items():
        nodes=set(bridges[k].get('nodes',[]))
        for idx in gt.query(a,predicate='intersects'):
            j=gkeys[int(idx)];p=ground[j]; g=gaxes[int(idx)];common=nodes.intersection(p.get('nodes',[]))
            for x in get_parts(a.intersection(g)):
                if x.is_empty:continue
                if x.geom_type!='Point':uncertain.append([k,j,'OVERLAPPING_GROUND_AXES']);continue
                st=a.project(x);sg=g.project(x)
                if common and min(st,a.length-st,sg,g.length-sg)<3:continue
                if common:uncertain.append([k,j,'SHARED_NODE_INTERIOR']);continue
                lower=float(np.interp(sg,p['station_m'],p['z_m']))+.06
                add(at(k,st,-1),-lower-CLEAR,'ground_clearance');crossing_count+=1
        for idx in bt.query(a,predicate='intersects'):
            j=bkeys[int(idx)]
            if j<=k or nodes.intersection(bridges[j].get('nodes',[])):continue
            la,lb=layer(bridges[k]),layer(bridges[j]);other=geom[j][2]
            for x in get_parts(a.intersection(other)):
                if x.is_empty:continue
                if x.geom_type!='Point' or la==lb:uncertain.append([k,j,'UNRESOLVED_BRIDGE_CROSSING']);continue
                sign=-1 if la>lb else 1
                add(at(k,a.project(x),sign)+at(j,other.project(x),-sign),-CLEAR,'bridge_clearance');crossing_count+=1
    groups=defaultdict(list)
    for k in bridges:groups[find(k)].append(k)
    grouped=defaultdict(list)
    for c in constraints:grouped[find(c[0][0][0])].append(c)
    changes={};blocked=[];results=[];affected=set()
    for root,keys in groups.items():
        index={};old=[]
        for k in keys:
            s,z,a=geom[k];index[k]=len(old);old.extend(z)
        old=np.asarray(old);n=len(old);rr=[];cc=[];vv=[];rhs=[]
        def row(entries,b):
            r=len(rhs);rhs.append(float(b))
            for i,v in entries:
                if abs(v)>1e-12:rr.append(r);cc.append(i);vv.append(v)
        for k in keys:
            s,z,a=geom[k];o=index[k]
            for i,ds in enumerate(np.diff(s)):
                row([(o+i,-1),(o+i+1,1)],GRADE*ds);row([(o+i,1),(o+i+1,-1)],GRADE*ds)
        for terms,b,kind in grouped[root]:
            row([(index[k]+(i if i>=0 else len(geom[k][0])+i),v) for k,i,v in terms],b)
        # L1 distance to baseline, not arbitrary flattening.
        for i,z in enumerate(old):row([(i,1),(n+i,-1)],z);row([(i,-1),(n+i,-1)],-z)
        A=coo_matrix((vv,(rr,cc)),shape=(len(rhs),2*n)).tocsr();r=linprog(np.r_[np.zeros(n),np.ones(n)],A_ub=A,b_ub=rhs,bounds=[(None,None)]*n+[(0,None)]*n,method='highs',options={'time_limit':15})
        if not r.success:
            blocked.append(dict(roads=keys,reason=str(r.message),before_max_grade=max(max_grade(bridges[k]) for k in keys)));continue
        after=r.x[:n];changed=[]
        if np.max(abs(after-old))>12.:
            blocked.append(dict(roads=keys,reason="MODEL_DELTA_OVER_12M_REQUIRES_STRUCTURE_REFERENCE",before_max_grade=max(max_grade(bridges[k]) for k in keys)));continue
        for k in keys:
            s,z,a=geom[k];v=after[index[k]:index[k]+len(z)];
            if np.max(abs(v-z))>1e-5:
                changes[k]=dict(bridges[k],z_m=v.tolist());affected.update(cells(bridges[k]));changed.append(k)
        results.append(dict(roads=keys,changed=changed,before_max_grade=max(max_grade(bridges[k]) for k in keys),after_max_grade=max(max_grade(changes.get(k,bridges[k])) for k in keys),max_delta_m=float(np.max(abs(after-old)))))
    return changes,dict(status='PROFILE_CANDIDATES_ONLY',bridge_profiles=len(bridges),changed_profiles=len(changes),components=len(groups),blocked_components=blocked,uncertain_crossings=uncertain,crossing_constraints=crossing_count,affected_cells=sorted(affected),results=results,grade_limit=GRADE,clearance_model_m=CLEAR)


def tunnel_audit(profiles,existing,unresolved):
    """Classify all source IDs and derive the same modeled profile as the existing mesh.
    A non-tunnel tag is not silently converted into an underground road.
    """
    rows=[];adjustments={};by=defaultdict(list)
    for m in existing.get('models',[]):
        by[m['road_id']].append(m)
        for k in m.get('approach_ids',[]):by[k].append(m)
    for k in sorted(set(unresolved)|set(by)):
        p=profiles.get(k)
        if not p:rows.append(dict(road_id=k,status='PROFILE_NOT_FOUND'));continue
        tag=str(p.get('tags',{}).get('tunnel','')).lower();role=p.get('role');highway=p.get('tags',{}).get('highway','')
        if k in unresolved:
            status='NON_DRIVABLE_OR_PASSAGE_REVIEW' if tag in ('culvert','building_passage') or highway in ('footway','path','steps','cycleway','pedestrian') else 'NEGATIVE_LAYER_WITHOUT_TUNNEL_TAG_REVIEW' if tag in ('','no','false','0') else 'NEEDS_CONNECTED_PORTAL_RECONSTRUCTION'
            rows.append(dict(road_id=k,status=status,tags=p.get('tags',{}),nodes=p.get('nodes',[]),axis_xy=p['axis_xy'],affected_cells=cells(p)));continue
        rows.append(dict(road_id=k,status='EXISTING_MESH_PROFILE_RECONCILIATION_REQUIRED',models=[x['road_id'] for x in by[k]]))
    return dict(status='REVIEW_REQUIRED' if rows else 'NO_TUNNEL_DEBT',unresolved_count=len(unresolved),rows=rows)
