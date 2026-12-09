"""Extend offline lane binding with conservative junction and signal candidate anchors."""
from pathlib import Path
import gzip,xml.etree.ElementTree as ET,collections,math
import numpy as np
from pyproj import CRS,Transformer
from .r5_final import read,write
from .r5_binding import bind_network

def finalize_binding(net,profiles,out):
    out=Path(out);summary=bind_network(net,profiles,out/'SUMO_BINDING.json');report=read(out/'SUMO_BINDING.json');rows={x['lane_id']:x for x in report['lanes']};edges={};shapes={};connections=[];tf=None;offset=None
    opener=gzip.open if Path(net).suffix=='.gz' else open
    with opener(net,'rb') as f:
        for _,el in ET.iterparse(f,events=('end',)):
            if el.tag=='location':
                tf=Transformer.from_crs(CRS.from_user_input(el.attrib['projParameter']),32649,always_xy=True);offset=np.array(list(map(float,el.attrib['netOffset'].split(','))))
            elif el.tag=='edge':
                edge=el.get('id');edges[edge]={}
                for lane in el.findall('lane'):
                    lid=lane.get('id');edges[edge][lane.get('index','0')]=lid
                    if lid.startswith(':'):
                        pts=np.asarray([list(map(float,t.split(',')))[:2] for t in lane.get('shape','').split()]);
                        if len(pts)>=2 and tf is not None:
                            p=pts-offset;x,y=tf.transform(p[:,0],p[:,1]);shapes[lid]=np.c_[x,y]
                el.clear()
            elif el.tag=='connection':connections.append(dict(el.attrib));el.clear()
    signals=[];internals={};unresolved=collections.Counter();junctions=[]
    for c in connections:
        f=edges.get(c.get('from'),{}).get(c.get('fromLane','0'));t=edges.get(c.get('to'),{}).get(c.get('toLane','0'));a=rows.get(f,{});b=rows.get(t,{});via=c.get('via');aa=a.get('xyz_utm49n');bb=b.get('xyz_utm49n')
        if c.get('tl') and aa:
            signals.append(dict(tl_id=c['tl'],link_index=c.get('linkIndex'),from_lane=f,to_lane=t,position_utm49n=aa[-1],status='CANDIDATE_STOP_LINE_ANCHOR'))
        if not via or not aa or not bb or via not in shapes:continue
        p=shapes[via];start=np.asarray(aa[-1]);end=np.asarray(bb[0]);ds=np.linalg.norm(p[0]-start[:2]);de=np.linalg.norm(p[-1]-end[:2]);s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p,axis=0),axis=1))];L=float(s[-1]);
        if ds>5 or de>5 or L<.1 or abs(end[2]-start[2])/(L+ds+de)>.12:unresolved['endpoint_or_grade']+=1;continue
        z=start[2]+(end[2]-start[2])*s/L;xyz=np.c_[p,z].tolist();rec=dict(lane_id=via,from_lane=f,to_lane=t,xyz_utm49n=xyz,endpoint_offsets_m=[float(ds),float(de)],status='CANDIDATE_INTERNAL_CONNECTOR')
        internals.setdefault(via,[]).append(rec)
    for via,c in internals.items():
        if len(c)==1:junctions.append(c[0])
        else:unresolved['multiple_connections']+=1
    # Existing binding uses source station. Flag source profile grades and tunnels rather than certify lane placement.
    unsafe=[]
    for r in report['lanes']:
        p=profiles.get(r.get('road_id'))
        if not p:continue
        st=np.asarray(p['station_m']);z=np.asarray(p['z_m']);ds=np.diff(st);g=np.abs(np.diff(z)[ds>1e-6]/ds[ds>1e-6]);
        if p.get('role')=='TUNNEL' or (p.get('role')=='BRIDGE' and len(g) and float(g.max())>.12):unsafe.append(dict(lane_id=r['lane_id'],road_id=r['road_id'],reason='TUNNEL_PROFILE_REVIEW' if p.get('role')=='TUNNEL' else 'BRIDGE_GRADE_REVIEW'))
    n=sum(v for k,v in report['counts'].items() if k!='INTERNAL_JUNCTION_DEFERRED');summary.update(external_lanes=n,external_candidate_coverage=summary['mapped']/max(1,n),internal_candidate_connectors=len(junctions),signal_anchors=len(signals),flagged_geometry_lanes=len(unsafe),status='CANDIDATE_BINDINGS_REVIEW_REQUIRED')
    write(out/'R5_JUNCTION_SIGNAL_BINDING.json',dict(summary=summary,internal_connectors=junctions,signals=signals,unresolved_internal_reasons=dict(unresolved),unsafe_geometry_lanes=unsafe,notes='No simulation; positions are source-bound candidates, not validated lane surface clearance. Existing GD2 sensors and UAV sites must be remapped to final topology.'))
    return summary
