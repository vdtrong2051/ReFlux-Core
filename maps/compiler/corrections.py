"""Structure corrections derived from public design and fresh OSM way tags.
Never source coordinates from old packages. No arbitrary ID hardcoding."""
import networkx as nx
import math
from .common import *
from .geometry import layer
def hue(source):
    ways=source['ways']
    # Find the elevated closed cycle using native nodes, not a guessed circle.
    candidates=[w for w in ways if layer(w['tags'])==1 and (w['tags'].get('junction') in ('roundabout','circular') or match(w['tags'],'Ngã ba Huế'))]
    g=nx.Graph()
    for w in candidates:
        ns=[n[0] for n in w['nodes']]
        for a,b in zip(ns,ns[1:]):g.add_edge(a,b,way=w['id'])
    cycles=nx.cycle_basis(g)
    need(cycles,'M01 elevated Ngã ba Huế ring not identified in fresh PBF; inspect source tags')
    # The largest cycle in named/elevated ring candidates is the ring.
    ring=max(cycles,key=len);ring_edges={frozenset((a,b)) for a,b in zip(ring,ring[1:]+ring[:1])}
    selected=[w for w in candidates if any(frozenset((a[0],b[0])) in ring_edges for a,b in zip(w['nodes'],w['nodes'][1:]))]
    need(selected,'M01 ring missing')
    nodes=source['nodes'];cx=sum(nodes[str(i)]['lon'] for i in ring)/len(ring);cy=sum(nodes[str(i)]['lat'] for i in ring)/len(ring)
    from shapely.geometry import LineString,Point
    def near(w,r):return LineString([((n[1]-cx)*106900,(n[2]-cy)*110900) for n in w['nodes']]).distance(Point(0,0))<=r
    fly=[w for w in ways if layer(w['tags'])>=2 and not w['tags']['highway'].endswith('_link') and near(w,250)]
    need(fly,'M01 third-level through flyover not identified in fresh PBF')
    # Keep geometry/oneway/vehicle permissions from fresh data. Set model cross
    # section from municipal design: ring 15m/4 lanes; through deck 17m/4 total.
    corrections=[]
    def change(w,l,width):
        t=w['tags'];before={k:t.get(k) for k in ('lanes','width','lanes:forward','lanes:backward')}
        t['lanes']=str(l);t['width']=str(width)
        if t.get('oneway') in ('yes','1','-1') or t.get('junction')=='roundabout':
            t.pop('lanes:forward',None);t.pop('lanes:backward',None)
        else:
            t['lanes:forward']=str(l//2);t['lanes:backward']=str(l-l//2)
        corrections.append(dict(way=w['id'],before=before,after={k:t.get(k) for k in before}))
    for w in selected:change(w,4,15.)
    for w in fly:
        one=w['tags'].get('oneway') in ('yes','1','-1') or w['tags'].get('highway')=='motorway'
        change(w,2 if one else 4,8.5 if one else 17.)
    ramps=[w['id'] for w in ways if w['tags']['highway'].endswith('_link') and near(w,300)]
    need(len(ramps)>=4,'M01 fewer than four source-backed ramp ways near ring')
    source['structures']={'ring_nodes':ring}
    return dict(focus=[cx,cy],ring_ways=[w['id'] for w in selected],flyover_ways=[w['id'] for w in fly],ramps=ramps,corrections=corrections,reference='https://cttdt.danangportal.gov.vn/vi/w/nut-giao-thong-nga-ba-hue-i',scope='MODELED_CROSS_SECTION')
