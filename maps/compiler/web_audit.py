"""Read native geometry; distinguish warning from proof of safe movement."""
import math, re, json, xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
def points(s,z=0):
    return [tuple(a) if len(a)==3 else (*a,z) for a in (tuple(map(float,t.split(','))) for t in (s or '').split())]
def grade(p):
    return max((abs(a[2]-b[2])/d for a,b in zip(p,p[1:]) if (d:=math.dist(a[:2],b[:2]))>1e-5),default=0.)
def way(e):
    return e.lstrip('-').split('#')[0]
def audit(folder):
    folder=Path(folder); root=ET.parse(folder/'network.net.xml').getroot()
    edges={e.get('id'):e for e in root.findall('edge')}; bad=[]; counts=defaultdict(int)
    for e in edges.values():
        for l in e.findall('lane'):
            g=grade(points(l.get('shape')))
            if g>.09:bad.append(dict(edge=e.get('id'),lane=l.get('id'),grade=g,name=e.get('name',''),internal=e.get('function')=='internal'))
    moves=defaultdict(set)
    for c in root.findall('connection'):
        a,b=c.get('from'),c.get('to')
        if a in edges and b in edges:moves[(way(a),edges[a].get('to'))].add(way(b))
    d=json.loads((folder/'source.json').read_text(encoding='utf-8')); rows=[]
    for rel in d['restrictions']:
        tag=rel['tags']; m=defaultdict(list)
        for t,i,r in rel['members']:m[r].append((t,str(i)))
        restriction=tag.get('restriction','')
        status='REVIEW_COMPLEX'
        if len(m['from'])==len(m['to'])==len(m['via'])==1 and m['via'][0][0]=='n' and not any(k.startswith('restriction:') or k=='except' for k in tag):
            f,t,v=m['from'][0][1],m['to'][0][1],m['via'][0][1]
            actual=moves.get((f,v))
            if actual is None:status='NO_MATCHING_NATIVE_APPROACH'
            elif restriction.startswith('no_'):status='VIOLATION' if t in actual else 'RESPECTED'
            elif restriction.startswith('only_'):status='VIOLATION' if actual-{t} else 'RESPECTED'
        rows.append(dict(id=rel['id'],type=restriction,status=status));counts[status]+=1
    return dict(max_grade=max((x['grade'] for x in bad),default=0),steep_lanes=sorted(bad,key=lambda x:-x['grade']),restriction_counts=dict(counts),restrictions=rows,scope='native lane grades; node-via simple restriction audit, not legal survey')
