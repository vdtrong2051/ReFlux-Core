"""Continuous elevation on the connected road model, not independent edge lifts.
Nominal elevations are soft targets, not surveyed hard anchors.
Actual separated crossings are hard constraints. Shared derivatives and
Bernstein bounds provide continuous vertical curves along through roads.
"""
from collections import defaultdict
import math
import numpy as np
import networkx as nx
from scipy.optimize import linprog
from scipy.sparse import coo_matrix
from pyproj import Transformer
from .common import *
FWD=Transformer.from_crs(4326,32649,always_xy=True)
INV=Transformer.from_crs(32649,4326,always_xy=True)
GRADE=.065
DECK=6.5
def layer(t):
    try:v=int(t.get('layer','0'))
    except ValueError:v=0
    if v==0 and t.get('bridge') not in (None,'no'):v=1
    if v==0 and t.get('tunnel') not in (None,'no'):v=-1
    return max(-2,min(3,v))
def length(a,b):return float(np.linalg.norm(np.asarray(a)-np.asarray(b)))
def hermite(z0,z1,m0,m1,L,u):
    t=np.asarray(u)/L
    return (2*t**3-3*t**2+1)*z0+(t**3-2*t**2+t)*L*m0+(-2*t**3+3*t**2)*z1+(t**3-t**2)*L*m1
def derivative(z0,z1,m0,m1,L,u):
    t=np.asarray(u)/L
    return ((6*t*t-6*t)*z0+(3*t*t-4*t+1)*L*m0+(-6*t*t+6*t)*z1+(3*t*t-2*t)*L*m1)/L
def horizontal_segment(a,b,ta,tb,u,bound=.75):
    L=length(a,b)
    axis=(b-a)/L
    t=np.asarray(u)/L
    base=a+(b-a)*t[:,None]
    # Catmull-Rom style tangent directions, preserve source vertices; bounded
    # displacement protects separation and road topology.
    ca=ta*L;cb=tb*L
    curve=(2*t**3-3*t**2+1)[:,None]*a+(t**3-2*t**2+t)[:,None]*ca+(-2*t**3+3*t**2)[:,None]*b+(t**3-t**2)[:,None]*cb
    delta=curve-base
    maximum=float(np.max(np.linalg.norm(delta,axis=1)))
    return base+delta*min(1.,bound/max(maximum,1e-12))
def tangent(a,b,c):
    v=np.asarray(c)-np.asarray(a);L=np.linalg.norm(v)
    return v/L if L>1e-9 else np.zeros(2)

def _crossings(source, paths):
    """Crossings of the actual sampled XY paths. Interpolate on the two
    adjacent sample points; each point carries a linear elevation expression.
    A shared node at the crossing is a junction, not a separated crossing.
    Ramp tags alone are not sufficient to infer the ramp's local level.
    """
    from shapely.geometry import LineString, Point
    from shapely.strtree import STRtree
    ways=[];lines=[];samples=[];stations=[]
    for w in source['ways']:
        rows=paths[w['id']]
        if len(rows)<2:continue
        keep=[rows[0]]
        for row in rows[1:]:
            if length(row[0],keep[-1][0])>1e-5:keep.append(row)
        if len(keep)<2:continue
        arr=np.array([r[0] for r in keep])
        ways.append(w);lines.append(LineString(arr));samples.append(keep)
        stations.append(np.r_[0.,np.cumsum(np.linalg.norm(np.diff(arr,axis=0),axis=1))])
    if not lines:return
    tree=STRtree(lines)
    def interp(k,s):
        ds=stations[k];i=int(np.clip(np.searchsorted(ds,s,side='right')-1,0,len(ds)-2))
        u=(s-ds[i])/(ds[i+1]-ds[i])
        a,b=samples[k][i][1],samples[k][i+1][1]
        d=defaultdict(float)
        for j,v in a.items():d[j]+=(1-u)*v
        for j,v in b.items():d[j]+=u*v
        return dict(d)
    for i,a in enumerate(lines):
        w=ways[i];lv=layer(w['tags'])
        for jj in tree.query(a,predicate='intersects'):
            j=int(jj);v=ways[j]
            if j<=i or lv==layer(v['tags']):continue
            # A link's layer describes its nominal structure, not its changing
            # altitude. Do not invent vertical ordering of a ramp from that tag.
            if w['tags']['highway'].endswith('_link') or v['tags']['highway'].endswith('_link'):continue
            q=a.intersection(lines[j])
            points=[q] if q.geom_type=='Point' else [p for p in getattr(q,'geoms',()) if p.geom_type=='Point']
            common={x[0] for x in w['nodes']}&{x[0] for x in v['nodes']}
            xy={x[0]:FWD.transform(x[1],x[2]) for x in w['nodes'] if x[0] in common}
            for pt in points:
                if any(pt.distance(Point(p))<.5 for p in xy.values()):continue
                s=a.project(pt);t=lines[j].project(pt)
                if min(s,a.length-s,t,lines[j].length-t)<3:continue
                hi,lo=(interp(i,s),interp(j,t)) if lv>layer(v['tags']) else (interp(j,t),interp(i,s))
                coeff=defaultdict(float)
                for k,x in hi.items():coeff[k]+=x
                for k,x in lo.items():coeff[k]-=x
                yield dict(a=w['id'],b=v['id'],higher=w['id'] if lv>layer(v['tags']) else v['id'],xy=[pt.x,pt.y],coeff=dict(coeff))
def build(source):
    xy={int(i):np.array(FWD.transform(n['lon'],n['lat'])) for i,n in source['nodes'].items()}
    G=nx.Graph();inc=defaultdict(list);edge_levels=defaultdict(set)
    G.add_nodes_from(xy)
    for w in source['ways']:
        t=w['tags'];lv=layer(t);link=t['highway'].endswith('_link')
        refs=[v[0] for v in w['nodes']]
        for a,b in zip(refs,refs[1:]):
            if a==b:continue
            L=length(xy[a],xy[b])
            G.add_edge(a,b,length=L);edge_levels[tuple(sorted((a,b)))].add(lv)
            inc[a].append((lv,link,w['id']));inc[b].append((lv,link,w['id']))
    need(G.number_of_edges()>0,'empty geometry graph')
    bad=[k for k,v in edge_levels.items() if len(v)>1]
    # Shared source node/edge stays shared. Conflicting level tags on duplicate
    # segments are recorded; only actual separated crossings impose clearance.
    ids=sorted(G);ix={v:i for i,v in enumerate(ids)};n=len(ids)
    ring=source.get('structures',{}).get('ring_nodes',[])
    ring_next={i:(ring[j-1],ring[(j+1)%len(ring)]) for j,i in enumerate(ring)}
    targets={};weight={};sgn={};slope_free=set()
    for i in ids:
        rows=inc[i];rigid={lv for lv,link,w in rows if not link}
        if i in ring_next:
            targets[i]=DECK;weight[i]=3.
        elif len(rigid)==1:
            targets[i]=next(iter(rigid))*DECK;weight[i]=2. if targets[i] else 1.
        elif len(rigid)>1:
            targets[i]=sum(rigid)/len(rigid)*DECK;weight[i]=.25
        else:
            targets[i]=0.;weight[i]=.08
        js=sorted(j for j in G[i] if G[i][j]['length']>1e-5)
        # A single signed derivative is shared by both halves of a through
        # road. At true branches/crests use a common zero derivative.
        if len(js)==2 and i not in ring_next:
            a,b=js
            ua=(xy[a]-xy[i])/G[a][i]['length'];ub=(xy[b]-xy[i])/G[b][i]['length']
            if float(np.dot(ua,ub))<.25:
                sgn[i,a]=-1.;sgn[i,b]=1.;slope_free.add(i)
    def s_coeff(i,j):return sgn.get((i,j),0.)
    def direction(i,j,prev_node,next_node):
        if i in ring_next and j in ring_next[i]:
            a,b=ring_next[i]
            if j==a:a,b=b,a
            return tangent(xy[a],xy[i],xy[b])
        if prev_node is not None and next_node is not None:
            v=tangent(xy[prev_node],xy[i],xy[next_node])
            if np.linalg.norm(v)>0:return v
        js=[k for k in G[i] if k!=j and G[i][k]['length']>1e-5]
        if len(js)==1:return tangent(xy[js[0]],xy[i],xy[j])
        return (xy[j]-xy[i])/max(length(xy[j],xy[i]),1e-9)
    # Generate horizontal sampling first. Each sample z is an affine function
    # of node heights and shared derivatives. This makes crossing constraints
    # part of the actual cubic geometry instead of a post-hoc approximation.
    paths={}
    for w in source['ways']:
        refs=[v[0] for v in w['nodes']];rows=[]
        for j,(a,b) in enumerate(zip(refs,refs[1:])):
            x,y=xy[a],xy[b];L=length(x,y)
            if not rows:rows.append((x,{ix[a]:1.},a))
            if L<1e-5:
                rows.append((y,{ix[b]:1.},b));continue
            axis=(y-x)/L
            prev=refs[j-1] if j else None;following=refs[j+2] if j+2<len(refs) else None
            ta=direction(a,b,prev,b);tb=-direction(b,a,following,a)
            if np.dot(ta,axis)<.15:ta=axis
            if np.dot(tb,axis)<.15:tb=axis
            u=np.linspace(0,L,max(2,int(math.ceil(L/2.5))+1))
            horizontal=horizontal_segment(x,y,ta,tb,u)
            for pos,q in zip(horizontal[1:-1],u[1:-1]/L):
                coeff={ix[a]:2*q**3-3*q*q+1,ix[b]:-2*q**3+3*q*q,
                       n+ix[a]:(q**3-2*q*q+q)*L*s_coeff(a,b),
                       n+ix[b]:-(q**3-q*q)*L*s_coeff(b,a)}
                rows.append((pos,coeff,None))
            rows.append((y,{ix[b]:1.},b))
        paths[w['id']]=rows
    crossing=list(_crossings(source,paths))
    # No fixed 0/6.5/13 m anchors. Minimize deviation from nominal heights,
    # require actual separation at crossings, and retain a level ring.
    # Cubic derivative is a quadratic Bezier with controls m0, 3d-m0-m1, m1;
    # bounding all three guarantees the grade along the entire segment.
    edges=list(G.edges(data=True));rr=[];cc=[];vv=[];rhs=[]
    def row(d,b):
        r=len(rhs);rhs.append(b)
        for k,v in d.items():
            if abs(v)>1e-12:rr.append(r);cc.append(k);vv.append(v)
    # variables: heights, signed node slopes, abs nominal errors,
    # abs slope-change/curvature proxies, optional grade bound variable.
    N=3*n+len(edges)+1;gi=N-1
    for i in ids:
        k=ix[i];t=targets[i]
        row({k:1,2*n+k:-1},t);row({k:-1,2*n+k:-1},-t)
    for q,(a,b,e) in enumerate(edges):
        k,j=ix[a],ix[b];L=e['length']
        if L<1e-5:
            row({k:1,j:-1},0.);row({k:-1,j:1},0.);continue
        m0={n+k:s_coeff(a,b)};m1={n+j:-s_coeff(b,a)}
        middle={k:-3/L,j:3/L,n+k:-s_coeff(a,b),n+j:s_coeff(b,a)}
        for expr in (m0,m1,middle):
            for sign in (1,-1):row({**{i:sign*v for i,v in expr.items()},gi:-1},0.)
        # Penalize the differences between tangent and secant, distributing
        # curvature across the ramp rather than creating alternating slopes.
        for expr in ({k:1/L,j:-1/L,n+k:s_coeff(a,b)},
                     {k:1/L,j:-1/L,n+j:-s_coeff(b,a)}):
            for sign in (1,-1):row({**{i:sign*v for i,v in expr.items()},3*n+q:-1},0.)
    for a,b in zip(ring,ring[1:]+ring[:1]):
        row({ix[a]:1,ix[b]:-1},0.);row({ix[a]:-1,ix[b]:1},0.)
    for c in crossing:row({i:-v for i,v in c['coeff'].items()},-4.25)
    A=coo_matrix((vv,(rr,cc)),shape=(len(rhs),N)).tocsr()
    weights=np.r_[np.zeros(2*n),[weight[i] for i in ids],np.full(len(edges),12.),30.]
    bounds=[(-26.,26.)]*n+[(-.09,.09) if i in slope_free else (0.,0.) for i in ids]+[(0,None)]*(n+len(edges))+[(0.,GRADE)]
    sol=linprog(weights,A_ub=A,b_ub=rhs,bounds=bounds,method='highs')
    grade_limit=GRADE
    if sol.status==2:
        # Explicit modeled ramp allowance, only if 6.5% is infeasible.
        # No clearance relaxation, no dropped structures.
        bounds[-1]=(GRADE,.09);grade_limit=.09
        sol=linprog(weights,A_ub=A,b_ub=rhs,bounds=bounds,method='highs')
    if not sol.success:
        # Diagnose actual conflicts with named source way pairs. Slack is
        # solely diagnostic, never used to export an accepted map.
        from scipy.sparse import hstack,eye,vstack,csr_matrix
        k=len(crossing);diag=[]
        if k:
            B=vstack([csr_matrix((len(rhs)-k,k)),-eye(k,format='csr')],format='csr')
            ds=linprog(np.r_[weights,np.full(k,1e6)],A_ub=hstack([A,B],format='csr'),b_ub=rhs,bounds=bounds+[(0,None)]*k,method='highs')
            if ds.success:
                diag=[{**{k:v for k,v in c.items() if k!='coeff'},'missing_clearance_m':round(float(s),3)} for c,s in zip(crossing,ds.x[N:]) if s>1e-5]
                diag.sort(key=lambda x:-x['missing_clearance_m'])
        raise ValueError('Actual crossing/grade constraints infeasible; source way diagnostics: '+str(diag[:20])+'; '+sol.message)
    z={i:float(sol.x[ix[i]]) for i in ids};shapes={}
    for w in source['ways']:
        shapes[w['id']]=[(ref,*INV.transform(*p),float(sum(sol.x[k]*v for k,v in c.items()))) for p,c,ref in paths[w['id']]]
    maxgrade=0.;maxjump=0.
    for a,b,e in edges:
        L=e['length']
        if L<1e-5:continue
        m0=sol.x[n+ix[a]]*s_coeff(a,b);m1=-sol.x[n+ix[b]]*s_coeff(b,a)
        maxgrade=max(maxgrade,float(np.max(np.abs(derivative(z[a],z[b],m0,m1,L,np.linspace(0,L,51))))))
    for i in slope_free:
        js=[j for j in G[i] if (i,j) in sgn]
        if len(js)==2:
            maxjump=max(maxjump,abs(sum(sol.x[n+ix[i]]*s_coeff(i,j) for j in js)))
    minimum=None
    failures=[]
    for c in crossing:
        dz=sum(sol.x[k]*v for k,v in c['coeff'].items())
        minimum=dz if minimum is None else min(minimum,dz)
        if dz<4.-1e-5:failures.append(dict(a=c['a'],b=c['b'],clearance_m=dz))
    need(not failures,'insufficient grade separation '+str(failures[:8]))
    need(maxgrade<=grade_limit+1e-6,'grade constraint violated')
    report={'crossings':{'count':len(crossing),'minimum_m':minimum,'failures':failures},
            'nodes':n,'structure_anchor_count':sum(targets[i]!=0 for i in ids),
            'hard_nominal_anchor_count':0,'nominal_target_max_deviation_m':max(abs(z[i]-targets[i]) for i in ids),'conflicting_layer_duplicate_segments':bad[:100],
            'max_grade':maxgrade,'grade_limit_used':grade_limit,
            'max_degree2_slope_jump':maxjump,'levels':sorted({layer(w['tags']) for w in source['ways']}),
            'z_range':[min(z.values()),max(z.values())],'ring_height_m':z[ring[0]] if ring else None,
            'scope':'MODELED_ELEVATION_NOT_SURVEY'}
    return z,shapes,report

def check_crossings(source,shapes):
    from shapely.geometry import LineString,Point
    from shapely.strtree import STRtree
    ways=[];lines=[];coords=[]
    for w in source['ways']:
        path=shapes[w['id']]
        if len(path)<2:continue
        arr=np.array([(*FWD.transform(lon,lat),z) for _,lon,lat,z in path])
        keep=np.r_[True,np.linalg.norm(np.diff(arr[:,:2],axis=0),axis=1)>1e-5];arr=arr[keep]
        if len(arr)<2:continue
        ways.append(w);lines.append(LineString(arr[:,:2]));coords.append(arr)
    tree=STRtree(lines);fail=[];count=0;minimum=None
    for i,a in enumerate(lines):
        w=ways[i];lv=layer(w['tags'])
        for j0 in tree.query(a,predicate='intersects'):
            j=int(j0)
            if j<=i or lv==layer(ways[j]['tags']):continue
            if {x[0] for x in w['nodes']} & {x[0] for x in ways[j]['nodes']}:continue
            if w['tags']['highway'].endswith('_link') or ways[j]['tags']['highway'].endswith('_link'):continue
            q=a.intersection(lines[j]);points=[q] if q.geom_type=='Point' else list(q.geoms) if q.geom_type=='MultiPoint' else []
            for pt in points:
                s1=a.project(pt);s2=lines[j].project(pt)
                if min(s1,a.length-s1,s2,lines[j].length-s2)<3:continue
                def z(k,d):
                    ar=coords[k];dist=np.r_[0.,np.cumsum(np.linalg.norm(np.diff(ar[:,:2],axis=0),axis=1))]
                    return float(np.interp(d,dist,ar[:,2]))
                dz=z(i,s1)-z(j,s2)
                if lv<layer(ways[j]['tags']):dz=-dz
                count+=1;minimum=dz if minimum is None else min(minimum,dz)
                if dz<4.:fail.append(dict(a=w['id'],b=ways[j]['id'],clearance_m=round(dz,3)))
    return {'count':count,'minimum_m':minimum,'failures':fail}
