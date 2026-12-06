"""Bounded route mutation checks called by the integrated R4 execution runner.

Uses the official package and owner adapter; no independent candidate runner and
no SUMO repair, topology edits, vehicle deletion, or simulated PASS receipts.
"""
import hashlib
import json
from pathlib import Path
import time
import traceback
from shared.infrastructure.catalog import need


def write(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf-8')


def check(folder,out):
    from geometry_pipeline.map_packages import load_package
    from geometry_pipeline.r4_packages import route_context
    from traffic_engine.sumo_adapter import SumoAdapter,SumoInstallation
    folder=Path(folder);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    result={'scope':'OFFICIAL_R4_NATIVE_ROUTE_PERMISSION_AND_DYNAMIC_RESTRICTION_READBACK_NOT_TRAFFIC_BENCHMARK',
            'status':'FAIL','classes':{},'dynamic_reroute':{'status':'NOT_RUN'}}
    adapter=None;original={};begin=time.monotonic()
    try:
        meta,scenario,_=load_package(folder)
        graph,guard,edges,pairs=route_context(str(folder.resolve()),meta['files']['source_graph.json'],meta['files']['network.net.xml'])
        result.update(map_key=meta['key'],map_id=scenario.map_id,network_sha256=meta['files']['network.net.xml'],
                      source_graph_sha256=meta['files']['source_graph.json'],source_restriction_records=len(graph['rules']))
        # Exhaustive source-class negatives are separate from the four live
        # witnesses: absence of a disallowed class in a map is not a fabricated test.
        result['class_negative_inventory']={cls:sum(cls not in e['classes'] for e in graph['edges'].values())
            for cls in ('passenger','motorcycle','truck','bus')}
        for cls,count in result['class_negative_inventory'].items():
            if count:
                forbidden=next(k for k,e in graph['edges'].items() if cls not in e['classes'])
                need(not guard.legal(cls,[forbidden]),'source forbidden class accepted')
        adapter=SumoAdapter(scenario,SumoInstallation.from_environment(),out/'sumo.log');adapter.open();c=adapter.conn
        seen={};collisions=teleports=0
        for tick in range(250):
            adapter.step()
            collisions+=c.simulation.getCollidingVehiclesNumber();teleports+=c.simulation.getStartingTeleportNumber()
            for vid in c.vehicle.getIDList():
                cls=c.vehicle.getVehicleClass(vid)
                if cls not in ('passenger','motorcycle','truck','bus') or cls in seen or c.vehicle.getRoadID(vid).startswith(':'):continue
                old=list(c.vehicle.getRoute(vid));index=c.vehicle.getRouteIndex(vid)
                if index<0 or len(old[index:])<2:continue
                # Positive native write/readback on the currently occupied edge.
                route=old[index:];adapter.set_route_guarded(vid,route)
                baseline=list(c.vehicle.getRoute(vid))
                # Deterministically choose a source-illegal next edge. Rejection
                # must occur before TraCI mutation, and native route stays intact.
                invalid=next((k for k in sorted(edges) if k!=route[0] and k not in graph['adjacency'].get(route[0],())),None)
                need(invalid is not None,'missing negative route candidate')
                rejected=False
                try:adapter.set_route_guarded(vid,[route[0],invalid])
                except ValueError:rejected=True
                need(rejected and list(c.vehicle.getRoute(vid))==baseline,'illegal route mutation was not rejected atomically')
                result['classes'][cls]={'status':'TECHNICAL_PASS','vehicle_id':vid,'tick':tick+1,
                    'route_readback':baseline,'source_illegal_rejected':True,'native_route_unchanged':True}
                seen[cls]=vid
            if len(seen)==4:break
        need(len(seen)==4,'not all four native vehicle classes witnessed within 25s')
        result['native_classes']=len(seen)
        # Lock the dynamic witness before actuation. Find a source-legal alternate
        # for the same OD, and only close empty lanes; no simulation tick occurs
        # between closure and guarded reroute/readback/restore.
        witness=None
        for vid in c.vehicle.getIDList():
            if c.vehicle.getRoadID(vid).startswith(':'):continue
            cls=c.vehicle.getVehicleClass(vid)
            old,index,history=adapter._guarded_route_history(vid);route=old[index:]
            for blocked in route[1:-1][:12]:
                lids=[l.get('id') for l in edges[blocked].findall('lane')]
                if any(c.lane.getLastStepVehicleNumber(lid)>0 for lid in lids):continue
                alternate=guard.path(cls,history+[route[0]],route[-1],frozenset([blocked]))
                if alternate and blocked not in alternate and alternate!=route:
                    witness=(vid,cls,route,blocked,lids,alternate);break
            if witness:break
        if witness is None:
            result['dynamic_reroute']={'status':'NOT_MEASURABLE','reason':'No empty-lane single-edge closure with a same-OD source-legal alternate among locked live witnesses; no alternate invented.'}
        else:
            vid,cls,oldroute,blocked,lids,alternate=witness
            for lid in lids:original[lid]={'allowed':list(c.lane.getAllowed(lid)),'disallowed':list(c.lane.getDisallowed(lid))}
            for lid in lids:c.lane.setDisallowed(lid,sorted(set(original[lid]['disallowed'])|{'passenger','motorcycle','truck','bus'}))
            need(all(cls in c.lane.getDisallowed(lid) for lid in lids),'dynamic closure native readback')
            rejected=False
            try:adapter.set_route_guarded(vid,oldroute)
            except ValueError:rejected=True
            need(rejected,'route across native closed edge accepted')
            before=time.monotonic();rerouted=adapter.reroute_guarded(vid);elapsed=time.monotonic()-before
            need(blocked not in rerouted and rerouted[-1]==oldroute[-1] and rerouted[0]==oldroute[0], 'dynamic reroute changed OD or crossed closure')
            for lid,p in original.items():
                if p['allowed']:c.lane.setAllowed(lid,p['allowed'])
                else:c.lane.setDisallowed(lid,p['disallowed'])
                need(list(c.lane.getAllowed(lid))==p['allowed'] and list(c.lane.getDisallowed(lid))==p['disallowed'],'dynamic lane restoration')
            original.clear()
            result['dynamic_reroute']={'status':'TECHNICAL_PASS','vehicle_id':vid,'class':cls,'closed_edge':blocked,
                'closed_lanes':lids,'before_route':oldroute,'alternate_locked_before_actuation':alternate,'native_route_readback':rerouted,
                'native_full_route':list(c.vehicle.getRoute(vid)),'native_route_index':c.vehicle.getRouteIndex(vid),
                'closed_route_rejected':True,'restored':True,'reroute_elapsed_s':elapsed}
        need(not collisions and not teleports,'route witness collision or teleport')
        result.update(status='TECHNICAL_PASS' if result['dynamic_reroute']['status']=='TECHNICAL_PASS' else 'PARTIAL',
                      collisions=collisions,teleports=teleports,native_classes=len(seen),ticks=tick+1)
    except Exception:result.update(status='FAIL',error=traceback.format_exc())
    finally:
        if adapter is not None:
            try:
                if adapter.conn is not None:
                    for lid,p in original.items():
                        if p['allowed']:adapter.conn.lane.setAllowed(lid,p['allowed'])
                        else:adapter.conn.lane.setDisallowed(lid,p['disallowed'])
                adapter.close();result['clean_shutdown']=adapter.exit_code==0 and not adapter.forced_shutdown
            except Exception:result.update(status='FAIL',shutdown_error=traceback.format_exc())
        result['elapsed_s']=time.monotonic()-begin;write(out/'RESULT.json',result)
    return result


def check_motorway_permissions(folder,out):
    """Native motorcycle negatives for the locked M02/M04 motorway inventory.

    This checks the modeled source road classification and SUMO class policy;
    it does not establish current legal signage or field-survey correctness.
    """
    from geometry_pipeline.r4_packages import verify,read
    from shared.geospatial.route_guard import RouteGuard
    from traffic_engine.sumo_adapter import SumoAdapter,SumoInstallation
    folder=Path(folder);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    result={'status':'FAIL','scope':'NATIVE_MODELED_MOTORWAY_CLASS_PERMISSION_NOT_FIELD_SIGNAGE_OR_LEGAL_VERIFICATION',
        'physical_status':'NOT_MEASURABLE','source_classification':'OSM_OVERTURE_SOURCE_GRAPH_ROAD_CLASS_POLICY',
        'lanes':[],'negative_native_routes':[]}
    adapter=None;begin=time.monotonic()
    try:
        meta,scenario=verify(folder);graph=read(folder/'source_graph.json');guard=RouteGuard(graph)
        expected={'m02':4,'m04':64};need(meta['key'] in expected,'motorway witness only M02/M04')
        motorways=sorted(k for k,e in graph['edges'].items() if e['class']=='motorway')
        need(len(motorways)==expected[meta['key']],'locked motorway edge count changed')
        need(all('motorcycle' not in graph['edges'][k]['classes'] and not guard.legal('motorcycle',[k]) for k in motorways),
             'source motorway permits motorcycle')
        result.update(map_key=meta['key'],map_id=meta['map_id'],motorway_edges=len(motorways),
            network_sha256=meta['files']['network.net.xml'],source_graph_sha256=meta['files']['source_graph.json'])
        # Do not rebuild network/geometry or launch a GUI for this targeted readback.
        adapter=SumoAdapter(scenario,SumoInstallation.from_environment(),out/'sumo.log');adapter.open();c=adapter.conn
        traci,_=adapter.installation.api()
        for edge in motorways:
            for i in range(c.edge.getLaneNumber(edge)):
                lid=edge+'_'+str(i);allowed=list(c.lane.getAllowed(lid));disallowed=list(c.lane.getDisallowed(lid))
                effective=(not allowed or 'motorcycle' in allowed or 'all' in allowed) and 'motorcycle' not in disallowed and 'all' not in disallowed
                result['lanes'].append({'lane_id':lid,'allowed':allowed,'disallowed':disallowed,'motorcycle_effectively_allowed':effective})
                need(not effective,'native motorway lane allows motorcycle '+lid)
            # Real native routing query with a forbidden source edge. Empty route
            # or a typed SUMO refusal is expected; no route is installed in a vehicle.
            try:
                stage=c.simulation.findRoute(edge,edge,vType='motorcycle')
                route=list(stage.edges)
                row={'edge_id':edge,'route':route,'result':'REJECTED_EMPTY_NATIVE_ROUTE' if not route else 'UNEXPECTED_NATIVE_ROUTE'}
            except traci.TraCIException as exc:
                row={'edge_id':edge,'route':[],'result':'REJECTED_NATIVE_EXCEPTION','native_reason':str(exc)}
            result['negative_native_routes'].append(row)
            need(row['result']!='UNEXPECTED_NATIVE_ROUTE','native router admitted motorcycle motorway source '+edge)
        result.update(status='TECHNICAL_PASS',native_lanes=len(result['lanes']),negative_routes=len(result['negative_native_routes']),
            source_guard_all_rejected=True,native_motorcycle_admissions=0,simulation_ticks=0)
    except Exception:result.update(status='FAIL',error=traceback.format_exc())
    finally:
        if adapter is not None:
            try:adapter.close();result['clean_shutdown']=adapter.exit_code==0 and not adapter.forced_shutdown
            except Exception:result.update(status='FAIL',shutdown_error=traceback.format_exc())
        result['elapsed_s']=time.monotonic()-begin;write(out/'RESULT.json',result)
    return result
