"""Full-network shared-port and fillet diagnostics on authoritative native XML."""
from __future__ import annotations
from collections import Counter
from pathlib import Path
import math
import numpy as np
from shapely.geometry import LineString
from maps.native_compiler import native
from maps.canonical import model


def tangent(points,end):
    p=np.asarray(points,dtype=float)
    if end:p=p[::-1]
    lengths=np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1);keep=np.r_[True,lengths>1e-8];p=p[keep]
    if len(p)<2:return None
    u=p[1,:2]-p[0,:2];h1=np.linalg.norm(u);v=u/h1
    if len(p)>2:
        w=p[2,:2]-p[1,:2];h2=np.linalg.norm(w)
        v=((2*h1+h2)*v-h1*w/h2)/(h1+h2)
    if end:v=-v
    return v/np.linalg.norm(v)


def verify(folder,out):
    manifest=model.load(folder/'manifest.json');network=folder/'compile/network.net.xml'
    if model.sha(network)!=manifest['network_sha256']:raise ValueError('cluster native identity')
    net=native.read_net(network);shapes={lid:native.shape(l.get('shape')) for lid,l in net['lanes'].items()}
    invalid=[];angles=[];ports=0;max_xy=0.;max_z=0.;junctions=set();via_lanes=set();missing=[];angle_examples=[]
    for eid,edge in net['normal'].items():
        for lane in edge.findall('lane'):
            p=np.array(shapes[lane.get('id')]);line=LineString(p[:,:2])
            if not np.isfinite(p).all() or not line.is_simple or line.length<=0:invalid.append(lane.get('id'))
    for c in net['connections']:
        a=net['byindex'][c.get('from'),c.get('fromLane')];b=net['byindex'][c.get('to'),c.get('toLane')]
        chain=[];via=c.get('via');seen=set();junctions.add(net['normal'][c.get('from')].get('to'))
        while via:
            if via in seen or via not in net['lanes']:missing.append(dict(c.attrib));break
            seen.add(via);via_lanes.add(via);chain+=shapes[via]
            edge,index=net['lane_edge'][via];following=net['internal_connections'].get((edge,index,c.get('to'),c.get('toLane')))
            if following is None:missing.append(dict(c.attrib));break
            via=following.get('via')
        ap,bp=shapes[a.get('id')],shapes[b.get('id')]
        if not chain:chain=[ap[-1],bp[0]]
        for x,y in ((ap[-1],chain[0]),(chain[-1],bp[0])):max_xy=max(max_xy,math.dist(x[:2],y[:2]));max_z=max(max_z,abs(x[2]-y[2]));ports+=1
        for ta,tb in ((tangent(ap,True),tangent(chain,False)),(tangent(chain,True),tangent(bp,False))):
            if ta is None or tb is None:continue
            angle=math.degrees(math.acos(float(np.clip(ta@tb,-1.,1.))));angles.append(angle)
            if angle>2. and len(angle_examples)<50:angle_examples.append({'movement':[c.get(k) for k in ('from','fromLane','to','toLane')],'extrapolated_angle_degrees':angle})
    bins=Counter('<=2' if a<=2 else '<=5' if a<=5 else '<=10' if a<=10 else '>10' for a in angles)
    expected={lid for lid,(eid,_) in net['lane_edge'].items() if eid.startswith(':')}
    result={'native_revision':manifest['revision'],'network_sha256':manifest['network_sha256'],'normal_lanes_checked':sum(len(e.findall('lane')) for e in net['normal'].values()),'normal_lane_invalid_count':len(invalid),'invalid_normal_lanes':invalid[:100],'junctions_with_movements':len(junctions),'lane_movements':len(net['connections']),'shared_ports_checked':ports,'maximum_xy_gap_m':max_xy,'maximum_z_gap_m':max_z,'broken_chains':missing,'internal_lanes_accounted':len(via_lanes),'unassigned_internal_lanes':sorted(expected-via_lanes)[:100],'unassigned_count':len(expected-via_lanes),'tangent_angle_bins_degrees':dict(bins),'maximum_extrapolated_tangent_angle_degrees':max(angles,default=0.),'tangent_examples':angle_examples,'tangent_method':'endpoint quadratic extrapolation over native arc-length samples; diagnostic until explicit modeled acceptance bound is applied'}
    model.save(Path(out),result);return result
