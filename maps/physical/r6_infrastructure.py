"""Da Nang-inspired static signal pole kits. Two cameras share each physical pole.
Source signal/link identity retained; generated placement is not a survey.
"""
from collections import defaultdict
import math
import numpy as np
from shapely.geometry import Point, LineString
from shapely import STRtree
from pyproj import Transformer
from .r6_binding import tangent
from . import r5_tiles as tiles

TF=Transformer.from_crs(32649,4978,always_xy=True)

def world(x):
    a=np.asarray(x);flat=a.reshape(-1,3);return np.column_stack(TF.transform(*flat.T)).reshape(a.shape)

def fixtures(rows,lanes,connections,profiles,extent,building_geometries=()):
    groups=defaultdict(lambda:defaultdict(list))
    for c in connections:
        if c.get('tl') and c.get('from_lane') in lanes:groups[c['tl']][lanes[c['from_lane']]['edge_id']].append(c)
    roadkeys=list(profiles);surfaces=[LineString(profiles[k]['axis_xy']).buffer(float(profiles[k]['width_m'])/2,cap_style='flat') for k in roadkeys];tree=STRtree(surfaces);records=[];unresolved=[];buildtree=STRtree(list(building_geometries))
    for tl,approaches in sorted(groups.items()):
        major=sum(1 for cons in approaches.values() if any(profiles.get(rows.get(c['from_lane'],{}).get('road_id'),{}).get('tags',{}).get('highway','').removesuffix('_link') in ('primary','trunk','secondary') for c in cons))
        large=len(approaches)>=3 and (major>=2 or len({c['from_lane'] for cs in approaches.values() for c in cs})>=4)
        for edge,cs in sorted(approaches.items()):
            valid=[c for c in cs if rows.get(c['from_lane'],{}).get('status') in ('SOURCE_BOUND_CANDIDATE','SOURCE_SURFACE_PASS') and rows[c['from_lane']].get('role')=='GROUND']
            if not valid:unresolved.append(dict(tl_id=tl,edge_id=edge,reason='NO_RECONCILED_GROUND_APPROACH'));continue
            # Select the rightmost usable inbound lane (SUMO index 0 is rightmost).
            c=min(valid,key=lambda c:lanes[c['from_lane']]['index']);rec=rows[c['from_lane']];p=profiles[rec['road_id']];a=np.asarray(rec['xyz_utm49n']);line=LineString(a[:,:2]);s=max(0,line.length-2.5);q=np.asarray(line.interpolate(s).coords[0]);v=tangent(line,s);right=np.array([v[1],-v[0]]);axis=LineString(p['axis_xy']);z=float(np.interp(axis.project(Point(q)),p['station_m'],p['z_m']));chosen=None
            for delta in np.arange(.65,3.2,.5):
                center=np.asarray(axis.interpolate(axis.project(Point(q))).coords[0]);pt=Point(center+right*(float(p['width_m'])/2+delta));
                if extent is not None and not extent.covers(pt):continue
                if any(surfaces[int(i)].distance(pt)<.25 for i in tree.query(pt.buffer(.25),predicate='intersects')):continue
                if len(buildtree.query(pt.buffer(.5),predicate="intersects")):continue
                chosen=np.array(pt.coords[0]);break
            if chosen is None:unresolved.append(dict(tl_id=tl,edge_id=edge,reason='NO_CLEAR_ROADSIDE_POLE'));continue
            heading=math.degrees(math.atan2(v[0],v[1]))%360;pid=f'{tl}:{edge}';directions=sorted({str(x.get('dir','')).lower() for x in cs if str(x.get('dir','')).lower() in ('s','l','r','t')});
            if large and not directions:unresolved.append(dict(tl_id=tl,edge_id=edge,reason='STATIC_SIGN_DIRECTIONS_UNKNOWN'))
            records.append(dict(pole_id=pid,tl_id=tl,edge_id=edge,road_id=rec['road_id'],position_utm49n=[*chosen,z],forward_xy=v.tolist(),heading_deg=heading,large_intersection=large,sign={'type':'STATIC_DIRECTION_BOARD','directions':directions,'electronic':False} if large else None,cameras=[dict(id=pid+':towards_pole',yaw_deg=(heading+180)%360,pitch_deg=-18,mount_height_m=6.2,view='INCOMING_TOWARDS_POLE'),dict(id=pid+':away_from_pole',yaw_deg=heading,pitch_deg=-18,mount_height_m=6.2,view='OUTGOING_AWAY_FROM_POLE')],signal_links=[dict(link_index=x.get('linkIndex'),from_lane=x['from_lane'],to_lane=x['to_lane'],dir=x.get('dir')) for x in cs],status='GENERATED_FROM_SUMO_TOPOLOGY_SCREENED_MODELED_ROADS_AND_FOOTPRINTS'))
    return records,unresolved

def box(center,size,axis):
    c=np.array(center);d=np.array(axis);n=np.array([-d[1],d[0]]);basis=np.array([[*n,0],[*d,0],[0,0,1]]);verts=np.array([[i,j,k] for i in (-.5,.5) for j in (-.5,.5) for k in (-.5,.5)])*size;verts=verts@basis+c;faces=[[0,2,3],[0,3,1],[4,5,7],[4,7,6],[0,1,5],[0,5,4],[2,6,7],[2,7,3],[0,4,6],[0,6,2],[1,3,7],[1,7,5]];return verts[faces]

def mesh(records,out):
    groups=defaultdict(lambda:defaultdict(list));N=0
    for p in records:
        q=np.asarray(p['position_utm49n']);d=np.asarray(p['forward_xy']);n=np.array([-d[1],d[0]]);key=f'{math.floor(q[0]/1024)}_{math.floor(q[1]/1024)}';g=groups[key];
        def add(color,center,size,axis=d):g[color].append(box(center,np.asarray(size),axis))
        def pos(x=0,y=0,z=0):return q+np.array([*(n*x+d*y),z])
        add('#a9adb0',pos(z=3.35),[.17,.17,6.7]);add('#30383c',pos(z=4.55),[.33,.35,1.05]);
        # Static unlit lenses, active states are R6.2. Face approaching traffic.
        for z,color in [(4.88,'#652323'),(4.55,'#746021'),(4.22,'#295438')]:add(color,pos(y=-.20,z=z),[.22,.065,.22]);
        for sign in (-1,1):
            add('#ecebea',pos(y=sign*.28,z=6.2),[.20,.43,.17]);add('#171c20',pos(y=sign*.51,z=6.2),[.15,.08,.13]);N+=1
        if p['sign']:
            dirs=p['sign']['directions'];w=max(1.1,.42*len(dirs));add('#244f87',pos(z=5.55),[w,.10,.54]);
            # Physical arrow marks on the board, not an LED display.
            for i,turn in enumerate(dirs):
                x=(i-(len(dirs)-1)/2)*.40;add('#f3f5f0',pos(x=x,y=-.057,z=5.5),[.06,.014,.21]);
                if turn=='s':add('#f3f5f0',pos(x=x,y=-.057,z=5.65),[.20,.014,.06]);
                else:
                    side=-1 if turn in ('l','t') else 1;add('#f3f5f0',pos(x=x+side*.085,y=-.057,z=5.61),[.20,.014,.055]);add('#f3f5f0',pos(x=x+side*.16,y=-.057,z=5.61),[.055,.014,.16]);
    writer=tiles.Writer(out)
    for key,g in groups.items():
        data={k:world(np.concatenate(v)) for k,v in g.items()};origin=np.concatenate(list(data.values())).reshape(-1,3).mean(0);writer.add(key,'traffic_infrastructure',origin,{k:v-origin for k,v in data.items()})
    layers=writer.finish()
    if 'traffic_infrastructure' in layers:layers['traffic_infrastructure']['near_only']=True
    return layers,writer.files,N
