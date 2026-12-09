"""SUMO lane source binding, offline only. Missing/ambiguous rows remain explicit."""
from pathlib import Path
import gzip,re,collections,xml.etree.ElementTree as ET
import numpy as np
from pyproj import CRS,Transformer
from shapely.geometry import LineString,Point
from . import r1_bcd as b

def bind_network(net,profiles,out):
    net=Path(net);by={k.removeprefix('way/'):v for k,v in profiles.items()};result=[];counts=collections.Counter();transform=None;offset=None
    with (gzip.open(net,'rb') if net.suffix=='.gz' else net.open('rb')) as f:
        for _,el in ET.iterparse(f,events=('end',)):
            if el.tag=='location':
                proj=el.get('projParameter');offset=np.array(list(map(float,el.attrib['netOffset'].split(','))))
                if not proj or proj in ('!','-','.'):raise ValueError('SUMO network has no usable CRS')
                transform=Transformer.from_crs(CRS.from_user_input(proj),32649,always_xy=True)
            if el.tag!='edge':continue
            if transform is None:raise ValueError('SUMO location metadata missing')
            edge=el.get('id','');internal=el.get('function')=='internal' or edge.startswith(':');params={p.get('key'):p.get('value','') for p in el.findall('param')};ids=set(re.findall(r'\d+',params.get('origId',''))) if params.get('origId') else set();m=re.match(r'^-?(\d+)(?:[#.].*)?$',edge)
            if m:ids.add(m.group(1))
            for lane in el.findall('lane'):
                key=lane.get('id');rec=dict(lane_id=key,edge_id=edge,length_m=float(lane.get('length','0')))
                if internal:rec['status']='INTERNAL_JUNCTION_DEFERRED';result.append(rec);counts[rec['status']]+=1;continue
                points=np.array([list(map(float,x.split(',')))[:2] for x in lane.get('shape','').split()]);candidates=[]
                if len(points)>=2:
                    q=points-offset;x,y=transform.transform(q[:,0],q[:,1]);q=np.c_[x,y];line=LineString(q)
                    for id in ids:
                        if id not in by:continue
                        p=by[id];src=LineString(p['source_xy']);axis=LineString(p['axis_xy']);d=[src.distance(Point(v)) for v in q];s=np.array([src.project(Point(v)) for v in q]);delta=s[-1]-s[0];limit=max(8.,p['width_m']/2+4)
                        if max(d)>limit or abs(delta)<min(line.length*.5,3.):continue
                        # Map lane positions by projected source station and signed lateral offset.
                        coords=[]
                        for v,st in zip(q,s):
                            t=src.interpolate(st);a=src.interpolate(max(0,st-.5));c=src.interpolate(min(src.length,st+.5));dv=np.array([c.x-a.x,c.y-a.y]);dv/=max(np.linalg.norm(dv),1e-8);side=np.array([-dv[1],dv[0]]);lateral=float((v-np.array([t.x,t.y]))@side);ss=st/src.length*axis.length;center=axis.interpolate(ss);a=axis.interpolate(max(0,ss-.5));c=axis.interpolate(min(axis.length,ss+.5));dv=np.array([c.x-a.x,c.y-a.y]);dv/=max(np.linalg.norm(dv),1e-8);lateral=float(np.clip(lateral,-max(.1,p['width_m']/2-.35),max(.1,p['width_m']/2-.35)));xy=np.array([center.x,center.y])+np.array([-dv[1],dv[0]])*lateral;z=float(np.interp(ss,p['station_m'],p['z_m']));coords.append([*xy,z])
                        candidates.append((float(np.mean(d)),p['id'],coords))
                candidates.sort(key=lambda x:x[0])
                if not candidates:rec['status']='UNMAPPED'
                elif len(candidates)>1 and candidates[1][0]-candidates[0][0]<1.:rec['status']='AMBIGUOUS'
                else:
                    d,id,coords=candidates[0];rec.update(status='CANDIDATE_BOUND',road_id=id,mean_source_offset_m=d,xyz_utm49n=coords)
                result.append(rec);counts[rec['status']]+=1
            el.clear()
    report=dict(status='CANDIDATE_BINDINGS_REVIEW_REQUIRED',network_sha256=b.sha(net),mapped=counts['CANDIDATE_BOUND'],counts=dict(counts),lanes=result,internal_junctions='R6 connector validation required',coordinate_reference='UTM49N, model height');b.dump(out,report);return {k:v for k,v in report.items() if k!='lanes'}
