"""Map-bound Godot overlays derived exclusively from the accepted B1/B2/D1/D2 definitions.
Static scene is a separate bounded packet, not a modification of canonical geometry.
"""
from collections import defaultdict
from math import cos,sin,radians,dist,isfinite
from shared.infrastructure.catalog import need,canonical,digest,UAV
from shared.perception.coverage import merge,subtract,EPS
from shared.perception.station import union_by_lane,length

MAX_SCENE_BYTES=7*1024*1024
# B1 declared service spans are rounded to six decimals; D1 validates them at 1e-6 m.
DECLARED_SERVICE_END_TOLERANCE_M=1e-6
MAP_KEYS=('map_id','map_revision','map_hash','geometry_hash')
# Display-only offsets in Godot east/up/south axes, not surveyed placements.
OFFSETS={'IOC':(-8.,0.,0.),'CONTROL_CABINET':(2.8,0.,1.8),'COMMAND_UAV':(-3.5,0.,3.5),'SIGNAL_UAV':(0.,0.,4.5),'GUIDE_UAV':(3.5,0.,3.5),'SCOUT_UAV':(0.,0.,-3.5)}
FAULTABLE={'EDGE_STATION','CCTV_CAMERA','VARIABLE_MESSAGE_SIGN','CONTROL_CABINET'}

def xyz(ref,p):
    v=list(ref.sumo_to_godot(p));need(len(v)==3 and all(isfinite(x) for x in v),'invalid scene coordinate');return [round(x,5) for x in v]

def interval_points(geom,a,b,*,end_tolerance=EPS):
    stations=geom.stations();L=stations[-1]
    need(isfinite(a) and isfinite(b) and 0<=a<b<=L+end_tolerance,'invalid overlay interval')
    b=min(b,L)
    need(a<b,'empty clipped overlay interval')
    p=[geom.sample(a)];p.extend(pt for s,pt in zip(stations,geom.points) if a<s<b);p.append(geom.sample(b));return p

def polyline(n,lid,a,b,*,end_tolerance=EPS):
    l=n.map.lane_index[lid]
    try:return [xyz(n.map.georeference,p) for p in interval_points(l.geometry,a,b,end_tolerance=end_tolerance)]
    except ValueError as exc:raise ValueError(f'{exc}: lane={lid}, start={a!r}, end={b!r}, length={l.geometry.stations()[-1]!r}, tolerance={end_tolerance!r}') from exc

def service_polyline(n,relation):
    # Clamp only the display endpoint of validated B1-declared links. B2 FOV and
    # cluster geometry retain strict EPS; never change the underlying R(t) offsets.
    tol=DECLARED_SERVICE_END_TOLERANCE_M if relation.get('source')=='B1_DECLARED_SERVICE' else EPS
    return polyline(n,relation['lane_id'],relation['start_m'],relation['end_m'],end_tolerance=tol)

def spans_geometry(n,spans):
    return [dict(lane_id=lid,start_m=a,end_m=b,points=polyline(n,lid,a,b)) for lid,rs in sorted(spans.items()) for a,b in rs if b-a>EPS]

def overlap_intervals(coverage):
    by=defaultdict(list)
    for cid,lanes in coverage.items():
        for lid,spans in lanes.items():
            for a,b in spans:by[lid].append((a,b,cid))
    result={}
    for lid,rows in by.items():
        cuts=sorted({v for a,b,_ in rows for v in (a,b)})
        r=merge([(a,b) for a,b in zip(cuts,cuts[1:]) if len({c for x,y,c in rows if x<=a and b<=y})>=2]);
        if r:result[lid]=r
    return result

def build_scene(n,t,c):
    ref=n.map.georeference;devices=[];cameras={};clusters=[];boundary=[];nominal=union_by_lane(t.coverage);overlap=overlap_intervals(t.coverage)
    for did,d in sorted(t.devices.items()):
        subtype=d['subtype'];p=xyz(ref,d['position_xyz_m']);off=(0.,0.,0.) if getattr(n.map,'revision',None)=='r4' else OFFSETS.get(subtype,(0.,0.,0.));display=[round(x+y,5) for x,y in zip(p,off)]
        a=d.get('anchor');height=a['height_m'] if a else 0.;ground=[p[0],round(p[1]-height,5),p[2]]
        row=dict(device_id=did,subtype=subtype,parent_id=d['parent_id'],position=p,display_position=display,ground_position=ground,display_offset=list(off),heading_deg=d['heading_deg'],pitch_deg=d['pitch_deg'],fov_h_deg=d['fov_h_deg'],range_m=d['range_m'],sample_period_ms=d['sample_period_ms'],capability_set=d['capability_set'],deployment_state=d['deployment_state'],native_tls_id=d['native_tls_id'],faultable=subtype in FAULTABLE,cluster_ids=sorted({c.membership[r['lane_id']] for r in t.links if r['resource_id']==did}|{r['cluster_id'] for r in c.station_mapping if r['station_id']==did}))
        if subtype=='CCTV_CAMERA':
            lines=spans_geometry(n,t.coverage[did]);row['nominal_m']=sum(x['end_m']-x['start_m'] for x in lines)
            h=d['heading_deg'];f=d['fov_h_deg'];r=d['range_m'];# horizontal footprint; not optical 3D
            arc=[[round(ground[0]+r*sin(radians(h-f/2+i*f/16)),5),ground[1],round(ground[2]-r*cos(radians(h-f/2+i*f/16)),5)] for i in range(17)]
            cameras[did]=dict(intervals=lines,fov=[ground,*arc,ground])
        devices.append(row)
    for cid,cl in sorted(c.clusters.items()):
        # All canonical membership retained in D2; only external eligible centre lines rendered.
        lines=[polyline(n,lid,0,t.lanes[lid]['length_m']) for lid in c.members[cid] if t.lanes[lid]['eligible'] and t.lanes[lid]['length_m']>EPS]
        clusters.append(dict(cluster_id=cid,residual=cl['residual_component'],member_count=cl['lane_count'],eligible_lane_count=cl['eligible_lane_count'],lines=lines))
    for bid,b in sorted(c.boundaries.items()):
        a=n.map.lane_index[b['from_lane']].geometry;z=n.map.lane_index[b['to_lane']].geometry
        p=xyz(ref,a.sample(max(0,a.stations()[-1]-min(3,a.stations()[-1]/2))));q=xyz(ref,z.sample(min(3,z.stations()[-1]/2)))
        boundary.append(dict(boundary_id=bid,from_cluster=b['from_cluster'],to_cluster=b['to_cluster'],points=[p,q]))
    blind={lid:subtract(((0,L),),nominal.get(lid,())) for lid,L in sorted(t.lane_lengths.items())}
    # R(t) service links retained for selection; camera scope already rendered exactly.
    relations=defaultdict(list)
    for r in t.links:
        if r['capability']=='OBSERVE':continue
        relations[r['resource_id']].append(dict(capability=r['capability'],lane_id=r['lane_id'],points=service_polyline(n,r)))
    result=dict(schema_version=1,kind='gd2_scene',identity=dict(t.identity),topology_hash=t.topology_hash,cluster_hash=c.cluster_hash,devices=devices,cameras=cameras,clusters=clusters,boundaries=boundary,nominal=spans_geometry(n,nominal),overlap=spans_geometry(n,overlap),blind=spans_geometry(n,blind),relations=dict(relations),counts=dict(devices=len(devices),rendered_devices=sum(d['subtype']!='TRAFFIC_LIGHT' for d in devices),tls=sum(d['subtype']=='TRAFFIC_LIGHT' for d in devices),cameras=len(cameras),clusters=len(clusters),lanes=len(c.membership),boundaries=len(boundary)),nominal_m=sum(length(v) for v in nominal.values()),overlap_m=sum(length(v) for v in overlap.values()),eligible_m=sum(t.lane_lengths.values()),scope='MODELED_CONFIG_AND_GEOMETRIC_LANE_COVERAGE_NOT_FIELD_SURVEY')
    need(abs(result['nominal_m']+sum(length(v) for v in blind.values())-result['eligible_m'])<1e-4,'nominal/blind conservation');need(len(canonical(result).encode('utf-8'))<=MAX_SCENE_BYTES,'GD2 scene exceeds message budget');return result

class PreparedSensorLoader:
    """One validated, map-bound static template. Each call creates a fresh run engine.
    No native connection or mutable per-run state shared between owners and worker.
    """
    def __init__(self,layout,engine):
        from dataclasses import replace
        self.layout=replace(layout,graph_network=None,graph_folder=None)
        self.index=engine.index
        self.profile=engine.profile
        need(engine.profile_hash==layout.profile_hash,'prepared sensor profile mismatch')
    def __call__(self,job,session):
        from dataclasses import replace
        from shared.perception.engine import SensorEngine
        ident=dict(self.layout.identity)
        need(tuple(ident[k] for k in MAP_KEYS)==(job.map_id,job.revision,job.map_hash,job.geometry_hash),'prepared sensor map mismatch')
        need(job.status in ('RUNNING','PAUSED') and isinstance(job.run_id,str) and bool(job.run_id) and isinstance(session,str) and bool(session),'prepared sensor run mismatch')
        ident.update(session_id=session,run_id=job.run_id)
        e=SensorEngine(index=self.index,cameras=list(self.layout.cameras.values()),coverage=self.layout.coverage,identity=ident,profile=self.profile)
        need(e.profile_hash==self.layout.profile_hash,'prepared sensor profile drift')
        return replace(self.layout,identity=ident),e

def load_scene(network, *, prepare_worker=False):
    from scripts.gd2b1_catalog import MAPS,OUT
    from shared.infrastructure.catalog import map_identity,read_json
    from shared.graphs.loader import load_graph
    from shared.clusters.model import ClusterTopology
    mi=map_identity(network);key=next((k for k,v in MAPS.items() if v==mi['map_id']),None)
    if key is None or mi['map_revision'] not in ('r2','r4'):
        unsupported=dict(schema_version=1,kind='gd2_scene',identity=None,scope='UNSUPPORTED_FIXTURE')
        return (unsupported,None) if prepare_worker else unsupported
    from pathlib import Path
    from scripts.gd2b1_catalog import ROOT
    config=ROOT/'scenarios'/mi['map_id']/'r4'/'infrastructure.json' if mi['map_revision']=='r4' else OUT/(key+'.json')
    d=read_json(config);need(d['map_identity']==mi,'scene/owner map mismatch');ident={k:mi[k] for k in MAP_KEYS};ident.update(config_hash=d['config_hash'],session_id='scene-static',run_id='scene-static')
    from shared.perception.station import load_layout
    layout,engine=load_layout(ident,retain_network=True)
    t=load_graph(ident,layout);c=ClusterTopology(t);scene=build_scene(network,t,c)
    # All expensive R2 verification/FOV compilation occurs while selecting the map,
    # before the owner receives a start command. The worker rebinds static inputs only.
    return (scene,PreparedSensorLoader(layout,engine)) if prepare_worker else scene

def visual_health(scene,wire,state):
    """Owner-local compact readback; no effect on operational C transport or policy."""
    i=scene.get('identity');run=state['run_id'];tick=state['tick'];live=state['status'] in ('RUNNING','PAUSED')
    valid=bool(i and wire and live and wire.get('identity') and wire['identity']['run_id']==run and all(wire['identity'].get(k)==v for k,v in i.items()) and wire['status'] in ('RUNNING','PAUSED') and 0<=tick-wire['tick']<=30)
    packets={p['device_id']:p for p in wire['packets']} if valid else {};faults=wire['faults'] if valid else {};active={};rows={};devices={d['device_id']:d for d in scene.get('devices',[])}
    for did,d in devices.items():
        k=d['subtype'];fault=faults.get(did) or faults.get(d['parent_id']);p=packets.get(did);quality='UNKNOWN';readback=None;sample=None
        if k in UAV:quality='NOT_DEPLOYED'
        elif valid and fault:quality=fault
        elif k=='CCTV_CAMERA' and p:
            sample=p['sample_tick'];age=(tick-sample)*100
            if age<=2*d['sample_period_ms'] and age>=0:
                qs={m['quality'] for m in p['measurements']};quality='PARTIAL' if 'PARTIAL' in qs else 'ESTIMATED' if 'ESTIMATED' in qs else 'OBSERVED';sp=defaultdict(list)
                for r in scene['cameras'][did]['intervals']:sp[r['lane_id']].append((r['start_m'],r['end_m']))
                active[did]=dict(sp)
            else:quality='STALE'
        elif valid and k=='TRAFFIC_LIGHT' and did in wire['tls']:quality='READBACK';readback=wire['tls'][did]
        elif valid and k=='VARIABLE_MESSAGE_SIGN' and did in wire['vms']:quality='READBACK';readback=wire['vms'][did]
        elif valid and k in ('EDGE_STATION','IOC','CONTROL_CABINET'):quality='MODELED_ONLINE'
        rows[did]=dict(state=quality,sample_tick=sample,active_observe=did in active,readback=readback)
    return dict(schema_version=1,kind='gd2_health',identity=i,run_id=run if live else '',tick=tick,status=state['status'],valid=valid,devices=rows,available_m=sum(length(v) for v in union_by_lane(active).values()),active_cameras=sorted(active))

def validate_fault(msg,state,scene):
    need(isinstance(msg,dict) and set(msg)=={'kind','request_id','device_id','fault','run_id','map_hash'} and msg['kind']=='gd2_fault','invalid local fault envelope')
    need(isinstance(msg['request_id'],str) and 0<len(msg['request_id'])<=80,'invalid fault request id');need(state['status'] in ('RUNNING','PAUSED') and msg['run_id']==state['run_id'] and scene.get('identity') and msg['map_hash']==scene['identity']['map_hash'],'wrong fault run/map')
    need(msg['fault'] in ('LINK_OFFLINE','HARDWARE_FAULT',None),'invalid modeled fault');need(any(d['device_id']==msg['device_id'] and d['faultable'] for d in scene['devices']),'fault target not allowed');return msg['device_id'],msg['fault']
