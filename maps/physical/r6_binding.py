"""R6.1 static lane reconciliation. Never silently clamp lane positions or invent routes."""
from pathlib import Path
from collections import defaultdict, Counter
import gzip, math, re, xml.etree.ElementTree as ET
import numpy as np
from pyproj import Transformer, CRS
from shapely.geometry import LineString, Point
from shapely import STRtree

MOTOR={'motorway','trunk','primary','secondary','tertiary','unclassified','residential','service','living_street','road','track'}
def openxml(p):
    p=Path(p);return gzip.open(p,'rb') if p.suffix=='.gz' else p.open('rb')
def parse_network(path):
    with openxml(path) as f: root=ET.parse(f).getroot()
    loc=root.find('location')
    if loc is None or loc.get('projParameter') in (None,'!','-','.') :raise ValueError('Missing usable SUMO CRS')
    tf=Transformer.from_crs(CRS.from_user_input(loc.get('projParameter')),32649,always_xy=True);off=np.asarray([float(v) for v in loc.get('netOffset').split(',')]);lanes={};edges={}
    for edge in root.findall('edge'):
        eid=edge.get('id'); ids=set(); m=re.match(r'^-?(\d+)(?:[#.].*)?$',eid)
        if m:ids.add(m.group(1))
        def add_ids(s):
            for word in re.split(r'[\s,;]+',s.strip()):
                m=re.fullmatch(r'(?:way/)?-?(\d+)(?:[#.].*)?',word)
                if m:ids.add(m.group(1))
        for p in edge.findall('param'):
            if p.get('key')=='origId':add_ids(p.get('value',''))
        edges[eid]={}
        for lane in edge.findall('lane'):
            lid=lane.get('id');idx=lane.get('index','0');edges[eid][idx]=lid
            localids=set(ids)
            for p in lane.findall('param'):
                if p.get('key')=='origId':
                    for word in re.split(r'[\s,;]+',p.get('value','')):
                        m=re.fullmatch(r'(?:way/)?-?(\d+)(?:[#.].*)?',word)
                        if m:localids.add(m.group(1))
            pts=np.asarray([list(map(float,x.split(',')))[:2] for x in lane.get('shape','').split()],float).reshape(-1,2)
            if len(pts):
                pts-=off;x,y=tf.transform(pts[:,0],pts[:,1]);pts=np.c_[x,y]
            allow=lane.get('allow','').split();disallow=lane.get('disallow','').split();vehicle=not allow or bool(set(allow)-{'pedestrian','bicycle','wheelchair','ignoring'});vehicle=vehicle and 'all' not in disallow
            lanes[lid]=dict(lane_id=lid,edge_id=eid,index=int(idx),ids=sorted(localids),internal=eid.startswith(':') or edge.get('function')=='internal',vehicle=vehicle,allow=allow,disallow=disallow,length_m=float(lane.get('length','0')),width_m=float(lane.get('width','3.2')),points=pts)
    cons=[]
    for el in root.findall('connection'):
        c=dict(el.attrib);c['from_lane']=edges.get(c.get('from'),{}).get(c.get('fromLane','0'));c['to_lane']=edges.get(c.get('to'),{}).get(c.get('toLane','0'));cons.append(c)
    return lanes,edges,cons

def sampled(line,step=4.):
    p=np.asarray(line.coords);s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p,axis=0),axis=1))];a=np.unique(np.r_[s,np.linspace(0,line.length,max(2,int(math.ceil(line.length/step))+1))]);return a,np.array([line.interpolate(v).coords[0] for v in a])

def tangent(line,s):
    a=np.array(line.interpolate(max(0,s-.4)).coords[0]);b=np.array(line.interpolate(min(line.length,s+.4)).coords[0]);d=b-a;n=np.linalg.norm(d)
    if n<1e-8:raise ValueError('Zero tangent')
    return d/n

class Binder:
    def __init__(self,profiles,extent=None):
        self.profiles=profiles;self.keys=list(profiles);self.source=[LineString(profiles[k]['source_xy']) for k in self.keys];self.axes=[LineString(profiles[k]['axis_xy']) for k in self.keys];self.idx=STRtree(self.source);self.ids=defaultdict(list);self.extent=extent
        for i,k in enumerate(self.keys):self.ids[k.removeprefix('way/')].append(i)
    def match(self,l):
        row={k:l[k] for k in ('lane_id','edge_id','length_m','vehicle','allow','disallow')};p=l['points']
        if l['internal']:return dict(row,status='INTERNAL_PENDING')
        if not l['vehicle']:return dict(row,status='NON_MOTOR_LANE')
        if len(p)<2 or not np.isfinite(p).all() or LineString(p).length<.05:return dict(row,status='INVALID_LANE_SHAPE')
        line=LineString(p);ss,q=sampled(line);indices=list(dict.fromkeys(i for k in l['ids'] for i in self.ids.get(k,[])));source_match=bool(indices)
        if not indices:indices=list(map(int,self.idx.query(line.buffer(8),predicate='intersects')))
        candidates=[];rejected=[]
        for i in indices:
            k=self.keys[i];pr=self.profiles[k];src=self.source[i];axis=self.axes[i]
            if pr.get('tags',{}).get('highway','').removesuffix('_link') not in MOTOR:continue
            if src.length<.05 or axis.length<.05:continue
            d=np.array([src.distance(Point(v)) for v in q]);s=np.array([src.project(Point(v)) for v in q]);delta=s[-1]-s[0];sign=1 if delta>=0 else -1
            if abs(delta)<min(.6*line.length,2.) or np.any(np.diff(s)*sign<-.5) or np.max(d)>max(8.,float(pr['width_m'])/2+3.):continue
            # One-way direction is explicit only; OSM '-1' is reverse.
            tag=str(pr.get('tags',{}).get('oneway','')).lower()
            if (tag in ('yes','true','1') and sign<0) or (tag=='-1' and sign>0):continue
            coords=[];offsets=[]
            for xy,st in zip(q,s):
                a=np.asarray(src.interpolate(st).coords[0]);v=tangent(src,st);side=np.array([-v[1],v[0]]);lat=float((xy-a)@side);t=st/src.length*axis.length;c=np.asarray(axis.interpolate(t).coords[0]);v=tangent(axis,t);coords.append([*(c+np.array([-v[1],v[0]])*lat),float(np.interp(t,pr['station_m'],pr['z_m']))+(.06 if pr.get('role')=='GROUND' else 0.)]);offsets.append(lat)
            overflow=float(max(0.,np.max(abs(np.asarray(offsets)))+l['width_m']/2-float(pr['width_m'])/2));score=float(d.mean()+.5*abs(line.length-abs(delta))/max(line.length,1));candidates.append((score,k,coords,overflow,float(d.max())))
        candidates.sort(key=lambda c:(c[0],c[1]))
        if not candidates:
            outside=self.extent is not None and not self.extent.buffer(.5).covers(line)
            return dict(row,status='OUTSIDE_RENDER_EXTENT' if outside else 'SOURCE_ID_GEOMETRY_CONFLICT' if source_match else 'UNMAPPED',source_ids=l['ids'])
        best=candidates[0];score,k,xyz,overflow,dmax=best
        if len(candidates)>1 and candidates[1][0]-score<1.:return dict(row,status='AMBIGUOUS',candidates=[c[1] for c in candidates[:5]])
        if self.extent is not None and not self.extent.buffer(.5).covers(LineString(np.asarray(xyz)[:,:2])):status='OUTSIDE_RENDER_EXTENT'
        elif overflow>.20:status='WIDTH_CONFLICT'
        elif self.profiles[k].get('role')=='TUNNEL':status='TUNNEL_MESH_RECONCILIATION_REQUIRED'
        elif self.profiles[k].get('role')=='BRIDGE' and np.max(abs(np.diff(self.profiles[k]['z_m'])/np.diff(self.profiles[k]['station_m'])))>.120001:status='BRIDGE_GRADE_CONFLICT'
        else:status='SOURCE_BOUND_CANDIDATE' if source_match else 'SPATIAL_CANDIDATE_REVIEW'
        return dict(row,status=status,road_id=k,source_match=source_match,xyz_utm49n=xyz,sumo_station_m=(ss/line.length*l['length_m']).tolist(),max_source_offset_m=dmax,road_width_overflow_m=overflow,role=self.profiles[k].get('role'))


def reconcile(net,profiles,extent=None):
    lanes,edges,cons=parse_network(net);b=Binder(profiles,extent);rows={k:b.match(l) for k,l in lanes.items()}
    # A direct connection can use a chain of internal lanes, not just the first via.
    nexts=defaultdict(list)
    for c in cons:
        if c['from_lane']:nexts[c['from_lane']].append(c)
    options=defaultdict(list);junction_problems=[]
    good={'SOURCE_BOUND_CANDIDATE'}
    for c in cons:
        f,t,via=c['from_lane'],c['to_lane'],c.get('via');a=rows.get(f,{});z=rows.get(t,{})
        if not via or a.get('status') not in good or z.get('status') not in good:continue
        chain=[via];seen={via};cur=via
        while cur in lanes and lanes[cur]['internal']:
            nxt=[x for x in nexts[cur] if x['to_lane']==t or x['to_lane'] in lanes and lanes[x['to_lane']]['internal']]
            if not nxt:break
            target=nxt[0].get('via') or nxt[0]['to_lane']
            if len({x.get('via') or x['to_lane'] for x in nxt})!=1 or target in seen:chain=[];break
            if target==t:break
            if target not in lanes or not lanes[target]['internal']:chain=[];break
            chain.append(target);seen.add(target);cur=target
        if not chain or any(v not in lanes or len(lanes[v]['points'])<2 for v in chain):continue
        parts=[lanes[v]['points'].copy() for v in chain];start=np.asarray(a['xyz_utm49n'][-1]);end=np.asarray(z['xyz_utm49n'][0]);gaps=[np.linalg.norm(parts[0][0]-start[:2]),*[np.linalg.norm(x[-1]-y[0]) for x,y in zip(parts,parts[1:])],np.linalg.norm(parts[-1][-1]-end[:2])]
        if max(gaps)>1.5:junction_problems.append(dict(from_lane=f,to_lane=t,chain=chain,reason='ENDPOINT_GAP',max_gap_m=float(max(gaps))));continue
        parts[0][0]=start[:2];parts[-1][-1]=end[:2]
        for x,y in zip(parts,parts[1:]):m=(x[-1]+y[0])/2;x[-1]=m;y[0]=m
        lengths=[float(LineString(p).length) for p in parts];total=sum(lengths)
        if total<.05 or abs(end[2]-start[2])/total>.12:continue
        walked=0.
        for v,p,L in zip(chain,parts,lengths):
            if L<.01:continue
            s,q=sampled(LineString(p));zz=start[2]+(end[2]-start[2])*(walked+s)/total;walked+=L;options[v].append(dict(xyz_utm49n=np.c_[q,zz].tolist(),sumo_station_m=(s/L*lanes[v]['length_m']).tolist(),from_lane=f,to_lane=t,max_endpoint_gap_m=float(max(gaps))))
    for k,opts in options.items():
        if len(opts)>1 and any(o['xyz_utm49n']!=opts[0]['xyz_utm49n'] for o in opts[1:]):rows[k]['status']='AMBIGUOUS_INTERNAL_CHAIN'
        else:rows[k].update(opts[0],status='INTERNAL_CANDIDATE_SURFACE_REVIEW')
    for r in rows.values():
        if r['status']=='INTERNAL_PENDING':r['status']='INTERNAL_UNRESOLVED'
    return rows,lanes,edges,cons,junction_problems


def route_audit(folder,edges,rows):
    files=sorted(set(Path(folder).rglob('*.rou.xml'))|set(Path(folder).rglob('*.rou.xml.gz')));route_edges=set();dynamic=0;route_count=0;unknown=[]
    for p in files:
        with openxml(p) as f:root=ET.parse(f).getroot()
        for x in root.iter():
            if x.tag=='route' and x.get('edges'):route_edges.update(x.get('edges').split());route_count+=1
            elif x.tag in ('trip','flow') and x.get('from') and x.get('to') and not x.get('route') and x.find('route') is None:
                dynamic+=1;route_edges.update([x.get('from'),*x.get('via','').split(),x.get('to')])
    required=set()
    for e in route_edges:
        if e not in edges:unknown.append(e);continue
        required.update(k for k in edges[e].values() if rows[k]['vehicle'])
    incomplete=[k for k in sorted(required) if rows[k]['status'] not in ('SOURCE_BOUND_CANDIDATE','SOURCE_SURFACE_PASS')]
    return dict(files=[p.name for p in files],explicit_routes=route_count,dynamic_demands_unexpanded=dynamic,unknown_edges=sorted(unknown),required_motor_lane_candidates=len(required),required_not_source_bound=incomplete,status='REVIEW_REQUIRED' if not files or dynamic or unknown or incomplete else 'REQUIRED_SOURCE_LANES_BOUND_CHECK_INTERNAL_AND_SURFACE_QA')
