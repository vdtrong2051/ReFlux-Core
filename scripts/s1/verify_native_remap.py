"""Execute remapped demand and events using existing SUMO tools and owner."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import math,time,xml.etree.ElementTree as ET
from maps.canonical import model
from maps.native_compiler.pipeline import binary,run_native
from maps.native_compiler.scenario_remap import geometry_stations,validate_catalog


def verify(setup,folder,remapped,out):
    from core.traffic.sumo_adapter import SumoAdapter,SumoInstallation
    from core.traffic.scenario import Scenario
    from scripts.compile_events import EventEngine
    from maps.native_compiler import native
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    receipt=model.load(remapped/'manifest.json');identity=receipt['native_identity']
    for name,h in receipt['files'].items():
        if model.sha(remapped/name)!=h:raise ValueError('remap artifact changed: '+name)
    network=folder/'compile/network.net.xml'
    if model.sha(network)!=identity['network_sha256']:raise ValueError('scenario native identity')
    installation=SumoInstallation.from_environment();net=native.read_net(network)
    catalog=model.load(remapped/'infrastructure.json');source=Path(catalog['source_provenance']['path'])
    catalog_check=validate_catalog(catalog,source,net)
    profiles=model.load(remapped/'demand/profiles.json');admissions=model.load(remapped/'demand_admissions.json')
    def profile(admission):
        name=Path(admission['source']).name;route=remapped/'demand'/name;dest=out/name.removesuffix('.rou.xml');dest.mkdir()
        root=ET.parse(route).getroot();vehicles={v.get('id'):v for v in root.findall('vehicle')}
        last=max(float(v.get('depart')) for v in vehicles.values());horizon=math.ceil(last)+300
        started=time.monotonic()
        run_native([installation.sumo,'--net-file',network,'--route-files',route,'--seed','101','--step-length','0.1','--end',str(horizon),
                    '--time-to-teleport','300','--collision.action','warn','--no-step-log','true','--tripinfo-output',dest/'tripinfo.xml',
                    '--tripinfo-output.write-unfinished','true','--tripinfo-output.write-undeparted','true','--summary-output',dest/'summary.xml',
                    '--collision-output',dest/'collisions.xml'],dest,dest/'sumo.log',600)
        trips={t.get('id'):t for t in ET.parse(dest/'tripinfo.xml').getroot().findall('tripinfo')}
        if set(trips)!=set(vehicles):raise ValueError('scheduled vehicle inventory differs after SUMO: '+name)
        collisions=ET.parse(dest/'collisions.xml').getroot().findall('.//collision')
        if collisions:raise ValueError('collision in remapped demand: '+name)
        for ident,trip in trips.items():
            if trip.get('vType')!=vehicles[ident].get('type'):raise ValueError('SUMO vehicle class/type changed')
        steps=ET.parse(dest/'summary.xml').getroot().findall('step')
        result={'profile':name,'vehicles':len(vehicles),'native_trip_records':len(trips),'arrived':sum(float(t.get('arrival','-1'))>=0 for t in trips.values()),
                'undeparted':sum(float(t.get('depart','-1'))<0 for t in trips.values()),'collisions':len(collisions),
                'teleports_reported':max((int(s.get('teleports','0')) for s in steps),default=0),'simulation_horizon_s':horizon,
                'elapsed_s':time.monotonic()-started,'source_sha256':admission['source_sha256'],'route_sha256':model.sha(route),
                'scope':'all scheduled vehicles accounted for; queue delays/unfinished stress demand are reported, not removed or called throughput success'}
        model.save(dest/'result.json',result);print('[DEMAND EXECUTED]',name,len(trips),flush=True);return result
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(profile,admissions))
    event_results=[];device_readback=None
    for planpath in sorted((remapped/'events').glob('*/plan.json')):
        plan=model.load(planpath)
        for arm in ('b0','event'):
            dest=out/(plan['case']+'-'+arm);dest.mkdir();config=ET.Element('configuration');inp=ET.SubElement(config,'input')
            ET.SubElement(inp,'net-file',value=str(network.resolve()));ET.SubElement(inp,'route-files',value=str((planpath.parent/(arm+'.rou.xml')).resolve()))
            proc=ET.SubElement(config,'processing');ET.SubElement(proc,'time-to-teleport',value=str(plan['teleport_wait_s']))
            ET.ElementTree(config).write(dest/'run.sumocfg',encoding='utf8',xml_declaration=True)
            scenario=Scenario(plan['map_id'],identity['revision'],dest/'run.sumocfg',plan['step_ms'],plan['seed'])
            adapter=SumoAdapter(scenario,installation,dest/'sumo.log');seen=set();arrived=set();diverted_seen=set();collisions=0;teleports=0;engine=None
            desired={v.get('id'):v.find('route').get('edges').split() for v in ET.parse(planpath.parent/(arm+'.rou.xml')).getroot().findall('vehicle')}
            try:
                state=adapter.open();engine=EventEngine(adapter.conn,plan,arm);adapter.event_engine=engine
                if device_readback is None:
                    available=set(adapter.conn.lane.getIDList());tls=set(adapter.conn.trafficlight.getIDList());range_count=0
                    for d in catalog['devices']:
                        for row in d['lane_segment_refs']:
                            if row['lane_id'] not in available:raise ValueError('device lane absent in live SUMO')
                            actual=adapter.conn.lane.getShape(row['lane_id']);expected=native.shape(net['lanes'][row['lane_id']].get('shape'))
                            if len(actual)!=len(expected) or any(math.dist(a,b[:2])>1e-4 for a,b in zip(actual,expected)):raise ValueError('live native device geometry mismatch')
                            range_count+=1
                        signal=d.get('native_tls_id')
                        if signal and (signal not in tls or set(adapter.conn.trafficlight.getControlledLanes(signal))!={r['lane_id'] for r in d['lane_segment_refs']}):raise ValueError('live TLS binding mismatch')
                    device_readback=dict(catalog_check,live_lane_ranges_checked=range_count,all_native_tls_read=len(tls),single_existing_sumo_adapter_owner=True)
                while state.simulation_ms<plan['horizon_s']*1000:
                    state=adapter.step();seen.update(state.departed);arrived.update(state.arrived)
                    collisions+=adapter.conn.simulation.getCollidingVehiclesNumber();teleports+=adapter.conn.simulation.getStartingTeleportNumber()
                    for vehicle in state.vehicles:
                        if vehicle.vehicle_id in set(plan['diverted_vehicle_ids']) and vehicle.vehicle_id not in diverted_seen:
                            if list(adapter.conn.vehicle.getRoute(vehicle.vehicle_id))!=desired[vehicle.vehicle_id]:raise ValueError('actual diverted route differs from admitted route')
                            diverted_seen.add(vehicle.vehicle_id)
                if collisions:raise ValueError('event collision')
                if arm=='event' and (engine.phase!='RESTORED' or len([r for r in engine.audit if r['operation']=='APPLY'])!=len(plan['actions']) or len([r for r in engine.audit if r['operation']=='RESTORE'])!=len(plan['actions'])):raise ValueError('full event apply/restore readback incomplete')
                if set(plan['diverted_vehicle_ids'])-diverted_seen:raise ValueError('not every declared diverted vehicle was witnessed')
                result={'case':plan['case'],'arm':arm,'phase':engine.phase,'scheduled_vehicles':len(desired),'departed':len(seen),'arrived':len(arrived),'diverted_witnessed':sorted(diverted_seen),'collisions':collisions,'teleports':teleports,'event_audit':engine.audit,'original_window_s':[plan['start_s'],plan['end_s']],'horizon_s':plan['horizon_s']}
            finally:
                if engine and engine.phase=='ACTIVE':engine.restore(adapter.last_simulation_s)
                adapter.close()
            result['sumo_exit_code']=adapter.exit_code;model.save(dest/'result.json',result);event_results.append(result);print('[EVENT EXECUTED]',plan['case'],arm,flush=True)
    if device_readback is None:raise ValueError('no actual device readback session')
    report={'status':'PASS','native_identity':identity,'profiles':results,'events':event_results,'device_readback':device_readback,'protected_source_remap_manifest_sha256':model.sha(remapped/'manifest.json')}
    model.save(out/'scenario_execution.json',report);return report
