"""Deterministic render-only repair of self-crossing SUMO junction rings.
No lane, node, connection, SUMO file or coordinate is edited. No convex hull fallback.
Reject unrepairable rings; retain existing zero-area junction policy. Derived ledger
is bound to the native XML and recomputed at load time, not trusted as geometry.
"""
from dataclasses import replace
from hashlib import sha256
from math import hypot, isfinite
import json
import xml.etree.ElementTree as ET
from pathlib import Path

EPS=1e-8

def need(v,msg):
    if not v:raise ValueError(msg)

def cross(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
def signed_area(p):return sum(cross(p[0],a,b) for a,b in zip(p[1:-1],p[2:]))/2 if len(p)>=3 else 0.
def proper(a,b,c,d):
    x,y,z,w=cross(a,b,c),cross(a,b,d),cross(c,d,a),cross(c,d,b)
    return ((x>EPS and y< -EPS) or (y>EPS and x< -EPS)) and ((z>EPS and w< -EPS) or (w>EPS and z< -EPS))
def on_segment(a,b,c):
    return abs(cross(a,b,c))<=EPS and all(min(a[i],b[i])-EPS<=c[i]<=max(a[i],b[i])+EPS for i in (0,1))
def segment_pairs(p):
    for i in range(len(p)):
        for j in range(i+2,len(p)):
            if i==0 and j==len(p)-1:continue
            yield i,j,p[i],p[(i+1)%len(p)],p[j],p[(j+1)%len(p)]
def shape_digest(p):return sha256(json.dumps(p,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def inspect_ring(points):
    p=tuple(tuple(v) for v in points)
    need(all(len(v)==3 and all(isfinite(x) for x in v) for v in p),'invalid ring coordinate')
    order=[]
    for i,v in enumerate(p):
        if order and p[order[-1]][:2]==v[:2]:
            need(p[order[-1]]==v,'coincident XY with different Z')
        else:order.append(i)
    if len(order)>1 and p[order[0]][:2]==p[order[-1]][:2]:
        need(p[order[0]]==p[order[-1]],'closing XY with different Z');order.pop()
    q=[p[i] for i in order]
    if len(q)<3:return None,True
    # Distinguish a zero signed area bow-tie from truly collinear geometry.
    a=q[0];b=next((v for v in q[1:] if v[:2]!=a[:2]),None)
    if b is None or all(abs(cross(a,b,v))<=EPS for v in q):return None,True
    need(len({v[:2] for v in q})==len(q),'repeated non-adjacent boundary vertex')
    reversals=0
    for _ in range(len(q)**2+1):
        hit=next(((i,j) for i,j,a,b,c,d in segment_pairs(q) if proper(a,b,c,d)),None)
        if hit is None:break
        i,j=hit
        before=hypot(q[i][0]-q[i+1][0],q[i][1]-q[i+1][1])+hypot(q[j][0]-q[(j+1)%len(q)][0],q[j][1]-q[(j+1)%len(q)][1])
        after=hypot(q[i][0]-q[j][0],q[i][1]-q[j][1])+hypot(q[i+1][0]-q[(j+1)%len(q)][0],q[i+1][1]-q[(j+1)%len(q)][1])
        need(after<before,'non-decreasing boundary repair')
        q[i+1:j+1]=reversed(q[i+1:j+1]);order[i+1:j+1]=reversed(order[i+1:j+1]);reversals+=1
    else:raise ValueError('ring repair iteration limit')
    for _,_,a,b,c,d in segment_pairs(q):
        need(not (proper(a,b,c,d) or on_segment(a,b,c) or on_segment(a,b,d) or on_segment(c,d,a) or on_segment(c,d,b)),'non-simple boundary remains')
    area=abs(signed_area(q));need(area>EPS,'non-collinear ring has zero area')
    if not reversals:return None,False
    # Every coordinate remains an original native vertex. No synthetic XY or Z.
    return dict(original_shape_sha256=shape_digest(p),permutation=order,method='reverse_crossing_boundary_subchains',crossing_reversals=reversals,repaired_area_m2=round(area,8)),False

def derive(shapes,raw_sha):
    repairs=[];degenerate=[];corrected=[]
    for jid,p in sorted(shapes):
        try:row,deg=inspect_ring(p)
        except ValueError as exc:raise ValueError('junction '+jid+': '+str(exc)) from exc
        if deg:degenerate.append(jid)
        if row is not None:
            repairs.append(dict(junction_id=jid,**row));p=tuple(p[i] for i in row['permutation'])
        corrected.append((jid,p))
    ledger=dict(schema_version=1,network_sha256=raw_sha,checked_junctions=len(corrected),degenerate_junctions=degenerate,repairs=repairs)
    return ledger,tuple(corrected)

def network_ledger(path):
    raw=Path(path).read_bytes();need(b'<!DOCTYPE' not in raw.upper() and b'<!ENTITY' not in raw.upper(),'unsafe network XML');root=ET.fromstring(raw);need(root.tag=='net','expected net')
    shapes=[]
    for j in root.findall('junction'):
        if j.get('type')=='internal' or not j.get('shape'):continue
        z=float(j.get('z','0'));p=[]
        for token in j.get('shape').split():
            v=tuple(float(x) for x in token.split(','));need(len(v) in (2,3),'invalid shape dimension');p.append(v if len(v)==3 else (*v,z))
        shapes.append((j.get('id'),tuple(p)))
    return derive(shapes,sha256(raw).hexdigest())[0]

def repair_network(network,ledger):
    expected,shapes=derive(network.junction_shapes,network.raw_sha256)
    need(ledger==expected,'render repair ledger differs from deterministic native boundary audit')
    return replace(network,junction_shapes=shapes)
