"""Short official R4 owner -> Observer WS -> CC API functional acceptance.

An orchestrated verifier may import both independent applications; neither
application gains an import of the other. Expectations are locked before live IO.
"""
import asyncio
import json
from pathlib import Path
import socket
import sys
import time
import traceback
import urllib.request
import uuid

ROOT=Path(__file__).resolve().parents[2]


def write(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf-8')


async def check(key,out,timeout_s=300):
    sys.path[:0]=[str(ROOT),str(ROOT/'apps/urban-simulator/backend'),str(ROOT/'apps/command-center/backend')]
    import uvicorn
    from cc_backend.api import Settings,create_app
    from scripts.gd2b2_coverage import load
    from shared.infrastructure.catalog import need
    from shared.perception.station import Layout,union_by_lane,length
    from shared.perception.engine import SensorEngine
    from shared.visualization.scene import PreparedSensorLoader
    from shared.graphs.loader import load_graph
    from shared.clusters.model import ClusterTopology
    from simulator_ui.observer import Observer
    from simulator_ui.controller import WorkspaceController
    from traffic_engine.sumo_adapter import SumoAdapter,SumoInstallation
    out=Path(out);out.mkdir(parents=True,exist_ok=True);begin=time.monotonic();deadline=begin+timeout_s
    result={'map_key':key,'status':'FAIL','scope':'LIVE_NATIVE_SUMO_OBSERVER_WS_CC_PERCEPTION_GRAPH_CLUSTER_API_40_TICKS_NOT_BENCHMARK','checks':{}}
    controller=observer=server=server_task=None;sock=None;captures={};port=None
    def gate(name,ok):
        need(ok,name);result['checks'][name]='TECHNICAL_PASS'
    def coverage_without(cov,removed):
        return sum(length(v) for v in union_by_lane({k:v for k,v in cov.items() if k not in removed}).values())
    async def read(path):
        def request():
            with urllib.request.urlopen(f'http://127.0.0.1:{port}'+path,timeout=10) as response:
                return json.loads(response.read())
        return await asyncio.to_thread(request)
    async def until(path,predicate,label,seconds=70):
        limit=min(deadline,time.monotonic()+seconds);last=None;failure=None
        while time.monotonic()<limit:
            try:
                last=await read(path)
                if predicate(last):return last
            except Exception as exc:failure=repr(exc)
            await asyncio.sleep(.08)
        raise RuntimeError(label+' timeout; last='+str(last)[:600]+' request_error='+str(failure))
    def command(action):
        controller.command({'kind':'control','action':action,'request_id':uuid.uuid4().hex});observer.safe_publish(controller)
    async def step_to(tick):
        while controller.runtime.snapshot.session.tick<tick:
            need(time.monotonic()<deadline,'pipeline execution budget');controller.step();observer.safe_publish(controller)
            await asyncio.sleep(.01)
    def device(p,did):return next(x for x in p['devices'] if x['device_id']==did)
    async def page_all(path):
        rows=[];total=None
        for offset in range(0,200000,500):
            p=await read(path+('?' if '?' not in path else '&')+f'offset={offset}&limit=500')
            if total is None:total=p['total']
            need(p['total']==total and p['identity']==runtime_identity,'paged API identity/total drift')
            rows.extend(p['items'])
            if len(rows)>=total:break
        need(len(rows)==total,'incomplete paged API inventory')
        return rows
    try:
        print('[PIPELINE PRELOCK]',key,flush=True)
        folder,s,n,d,index,cams,cov,focus=load(key,'r4')
        mi=d['map_identity'];ident={k:mi[k] for k in ('map_id','map_revision','map_hash','geometry_hash')}
        ident.update(config_hash=d['config_hash'],session_id='prelocked',run_id=key)
        engine=SensorEngine(index=index,cameras=cams,coverage=cov,identity=ident)
        layout=Layout(ident,{r['device_id']:r for r in d['devices']},{c.device_id:c for c in cams},cov,
                      {lid:l.geometry.stations()[-1] for lid,l in index.lanes.items()},engine.profile_hash,n,folder)
        topology=load_graph(ident,layout);clusters=ClusterTopology(topology)
        cuts={(c.from_lane,c.via_lane or c.to_lane) for c in n.map.connections
              if clusters.membership[c.from_lane]!=clusters.membership[c.via_lane or c.to_lane]}
        need(cuts=={(b['from_lane'],b['to_lane']) for b in clusters.boundaries.values()},'prelocked native cut semantics')
        base=coverage_without(cov,set())
        camera=max(cov,key=lambda cid:base-coverage_without(cov,{cid}))
        stations=layout.stations;station=max(stations,key=lambda sid:base-coverage_without(cov,{cid for cid,c in layout.cameras.items() if c.station_id==sid}))
        station_cameras={cid for cid,c in layout.cameras.items() if c.station_id==station}
        expected={'identity':{k:ident[k] for k in ident if k not in ('session_id','run_id')},'topology_hash':topology.topology_hash,
            'cluster_hash':clusters.cluster_hash,'counts':{'lanes':len(n.map.lanes),'devices':len(d['devices']),
            'connections':len(n.map.connections),'clusters':len(clusters.clusters),'boundaries':len(cuts),
            'tls':sum(r['subtype']=='TRAFFIC_LIGHT' for r in d['devices'])},'nominal_m':base,'camera':camera,'station':station,
            'camera_loss_remaining_m':coverage_without(cov,{camera}),'station_loss_remaining_m':coverage_without(cov,station_cameras)}
        write(out/'IMMUTABLE_EXPECTATIONS.json',expected)
        install=SumoInstallation.from_environment()
        controller=WorkspaceController({key:(s,n)},lambda scenario,i:SumoAdapter(scenario,install,out/f'sumo-{i}.log'),key)
        observer=Observer();observer.perception.loader=PreparedSensorLoader(layout,engine)
        async with observer.listen(0) as obsport:
            sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen(128);port=sock.getsockname()[1]
            server=uvicorn.Server(uvicorn.Config(create_app(Settings(out/'isolated.sqlite3',obsport)),host='127.0.0.1',port=port,
                log_level='warning',timeout_graceful_shutdown=5,ws_max_size=1024,ws_per_message_deflate=False))
            server_task=asyncio.create_task(server.serve(sockets=[sock]));ready=time.monotonic()+10
            while not server.started:need(not server_task.done() and time.monotonic()<ready,'isolated CC readiness');await asyncio.sleep(.02)
            command('start')
            p=await until('/api/v1/perception/snapshot',lambda p:p['identity'] is not None and p['identity']['map_revision']=='r4','R4 perception bootstrap')
            runtime_identity=p['identity'];gate('r4_identity',all(runtime_identity[k]==v for k,v in expected['identity'].items()))
            g=await until('/api/v1/graphs/summary',lambda p:p['identity']==runtime_identity,'R4 graph bootstrap')
            q=await until('/api/v1/clusters/summary',lambda p:p['identity']==runtime_identity,'R4 cluster bootstrap')
            gate('graph_topology_identity',g['topology_hash']==expected['topology_hash'] and g['counts']['lanes']==expected['counts']['lanes'] and g['counts']['connections']==expected['counts']['connections'] and g['counts']['devices']==expected['counts']['devices'])
            gate('cluster_identity',q['cluster_hash']==expected['cluster_hash'] and q['topology_hash']==expected['topology_hash'])
            await step_to(20)
            p=await until('/api/v1/perception/snapshot',lambda p:p['tick'] is not None and p['tick']>=20 and abs(p['coverage']['available_union_m']-base)<1e-5,'fresh native observations')
            command('pause');p=await until('/api/v1/perception/snapshot',lambda p:p['status']=='PAUSED','pause for API checks')
            captures['baseline_perception']=p
            q=await until('/api/v1/clusters/summary',lambda p:p['status']=='PAUSED','cluster paused readback')
            gate('coverage_union_conservation',abs(sum(x['available_m'] for x in q['clusters'])-base)<1e-5 and abs(q['coverage']['nominal_m']-base)<1e-5)
            membership=await page_all('/api/v1/clusters/membership')
            gate('full_native_membership',len(membership)==len(n.map.lanes) and {r['lane_id']:r['cluster_id'] for r in membership}==clusters.membership)
            boundaries=await page_all('/api/v1/clusters/boundaries');captures['boundary_messages']=boundaries
            gate('native_boundary_cuts',{(b['from_lane'],b['to_lane']) for b in boundaries}==cuts)
            gate('boundary_exchange_scope',all(b['upstream']['sender_cluster']==b['from_cluster'] and b['upstream']['receiver_cluster']==b['to_cluster'] and b['downstream']['sender_cluster']==b['to_cluster'] and b['downstream']['receiver_cluster']==b['from_cluster'] for b in boundaries))
            gate('no_fabricated_boundary_flow',all(b[k]['movement_flow_vph'] is None and b[k]['endpoint']['receiving_flow_vph'] is None and (b[k]['endpoint']['count_visible'] is None if b[k]['endpoint']['quality'] in ('UNKNOWN','STALE') else True) for b in boundaries for k in ('upstream','downstream')))
            tls=[r for r in p['devices'] if r['subtype']=='TRAFFIC_LIGHT']
            gate('native_tls_readback',len(tls)==expected['counts']['tls'] and all(r['readback'] is not None for r in tls))
            gate('no_ground_truth_leak',all(k not in p for k in ('vehicles','frame','metrics','min_expected')))
            observer.perception.set_fault(camera,'LINK_OFFLINE')
            lost=await until('/api/v1/perception/snapshot',lambda p:device(p,camera)['link_state']=='OFFLINE','camera fault')
            gate('camera_loss',abs(lost['coverage']['available_union_m']-expected['camera_loss_remaining_m'])<1e-5)
            observer.perception.set_fault(camera,None);command('resume');await step_to(30)
            p=await until('/api/v1/perception/snapshot',lambda p:p['tick'] is not None and p['tick']>=30 and abs(p['coverage']['available_union_m']-base)<1e-5,'camera fresh restore')
            gate('camera_restore',device(p,camera)['last_sample_sim_ms']>2000)
            command('pause');await until('/api/v1/perception/snapshot',lambda p:p['status']=='PAUSED','pause station fault')
            observer.perception.set_fault(station,'LINK_OFFLINE')
            lost=await until('/api/v1/perception/snapshot',lambda p:next(r for r in p['stations'] if r['station_id']==station)['link_state']=='OFFLINE','station fault')
            gate('station_loss',abs(lost['coverage']['available_union_m']-expected['station_loss_remaining_m'])<1e-5)
            observer.perception.set_fault(station,None);command('resume');await step_to(40)
            p=await until('/api/v1/perception/snapshot',lambda p:p['tick'] is not None and p['tick']>=40 and abs(p['coverage']['available_union_m']-base)<1e-5,'station fresh restore')
            gate('station_restore',all(device(p,cid)['last_sample_sim_ms']>3000 for cid in station_cameras))
            q=await until('/api/v1/clusters/summary',lambda p:p['tick'] is not None and p['tick']>=40,'restored cluster projection')
            gate('post_fault_cluster_consistency',q['cluster_hash']==expected['cluster_hash'] and abs(sum(r['available_m'] for r in q['clusters'])-base)<1e-5)
            captures['restored_perception']=p;captures['restored_clusters']=q
            command('stop');server.should_exit=True;await asyncio.wait_for(server_task,15);server_task=None
        controller.close()
        gate('owned_clean_shutdown',all(a.exit_code==0 and not a.forced_shutdown for a in controller.adapters) and not observer.perception.thread.is_alive())
        result.update(status='TECHNICAL_PASS',identity=runtime_identity,counts=expected['counts'],ticks=40)
    except Exception:result['error']=traceback.format_exc()
    finally:
        if server_task is not None:
            try:server.should_exit=True;await asyncio.wait_for(server_task,15)
            except Exception as exc:result['cc_shutdown_error']=repr(exc)
        if controller is not None:
            try:controller.close()
            except Exception as exc:result['owner_shutdown_error']=repr(exc)
        for suffix in ('','-wal','-shm','-journal'):
            path=out/('isolated.sqlite3'+suffix)
            if path.is_file():path.unlink()
        result['elapsed_s']=time.monotonic()-begin;write(out/'RESULT.json',result);write(out/'API_CAPTURES.json',captures)
    print('[PIPELINE]',key,result['status'],round(result['elapsed_s'],2),result.get('error',''),flush=True)
    return result
