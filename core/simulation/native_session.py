"""Run admitted native map revisions through the existing single-owner kernel."""
from __future__ import annotations
import copy,json,math,xml.etree.ElementTree as ET
from pathlib import Path
from maps.canonical import model
from maps.registry import MAPS
from maps.native_compiler import native
from maps.geometry.finishing import Index
from core.simulation.native_scenario import ScheduledClosure,NativeLaneSensors,event_target,legal_path
from core.simulation.static_cache import STATIC_CACHE

def validate_coordination(graph, net, graphs, policy):
    retained = graph["edges"]
    local = graph["local_edges"]
    if retained.keys() & local.keys() or retained.keys() | local.keys() != net["normal"].keys():
        raise ValueError("coordination edge partition")
    for edge, element in net["normal"].items():
        row = retained.get(edge) or local[edge]
        if any(row[k] != element.get(k) for k in ("from", "to")):
            raise ValueError("coordination endpoints " + edge)
    if graph["route_policy"] != policy or graph["successors"].keys() != graphs.keys():
        raise ValueError("coordination route policy/classes")
    for cls, full in graphs.items():
        expected = {e: sorted(turns - local.keys()) for e, turns in full.items() if e in retained}
        if graph["successors"][cls] != expected:
            raise ValueError("coordination turns " + cls)


def _load_net_bundle(netpath: Path, net_sha: str, policy_path: Path, policy_sha: str):
    """Cache strictly immutable parsed net, graphs, and route policy keyed by content SHA-256."""
    def _build():
        net = native.read_net(netpath)
        policy = model.load(policy_path)
        graphs = native.graphs(net)
        return net, policy, graphs
    return STATIC_CACHE.get_or_build(("net_bundle", net_sha, policy_sha), _build)


def _load_geo_bundle(geo_path: Path, geo_sha: str):
    """Cache strictly immutable lane geometry lookup keyed by geometry SHA-256."""
    def _build():
        geo = model.load(geo_path)
        tls = sorted({c["tl"] for c in geo["connections"] if c.get("tl")})
        byid = {l["id"]: l for l in geo["lanes"]}
        return tls, byid
    return STATIC_CACHE.get_or_build(("geo_bundle", geo_sha), _build)


def prepare(workspace,folder,manifest,out,remapped=None,*,probes_only=False,coordination=None,profile=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    netpath=folder/"compile/network.net.xml"
    net_sha=STATIC_CACHE.file_sha256(netpath)
    if net_sha!=manifest["network_sha256"]:raise ValueError("runtime network mismatch")
    policy_path=folder/"geometry/route_policy.json"
    policy_sha=STATIC_CACHE.file_sha256(policy_path)
    net,policy,graphs=_load_net_bundle(netpath,net_sha,policy_path,policy_sha)
    if policy["network_sha256"]!=manifest["network_sha256"]:raise ValueError("runtime route policy mismatch")
    source=model.load(folder/"smoke/route_inventory.json")
    routes=list(source.values())
    plan=None
    if manifest["map_key"]=="m02" and not probes_only and profile is None:
        old=model.load(workspace/"scenarios/events/construction/plan.json")
        plan=event_target(net,policy,old)
        routes=[{"class":"passenger","role":"construction_control","edges":plan["base_path"]},
                {"class":"passenger","role":"construction_diverted","edges":plan["alternate_path"]}]+routes
    if coordination is not None:
        coord_sha=manifest.get("coordination_sha256") or manifest["network_sha256"]
        STATIC_CACHE.get_or_build(("coord_validated",net_sha,policy_sha,coord_sha),lambda:(validate_coordination(coordination,net,graphs,policy),True)[1])
    for r in routes:
        if not legal_path(graphs[r["class"]],policy,r["class"],r["edges"]):raise ValueError("runtime route illegal")
    inv=native.write_routes(out/"live.rou.xml",routes)
    tree=ET.parse(out/"live.rou.xml")
    if plan:
        for i,v in enumerate(tree.getroot().findall("vehicle")):
            v.set("depart",str(0 if i==0 else 5 if i==1 else 12+3*(i-2)))
        tree.write(out/"live.rou.xml",encoding="utf-8",xml_declaration=True)
    cfg=ET.Element("configuration");inp=ET.SubElement(cfg,"input")
    ET.SubElement(inp,"net-file",value=str(netpath.resolve()))
    ET.SubElement(inp,"route-files",value="live.rou.xml")
    ET.ElementTree(cfg).write(out/"live.sumocfg",encoding="utf-8",xml_declaration=True)
    lanes=set()
    for r in routes:
        for edge in r["edges"]:
            lanes.update(l.get("id") for l in net["normal"][edge].findall("lane"))
    if plan:lanes.add(plan["lane_id"])
    geo_path=folder/"geometry/native_geometry.json"
    geo_sha=STATIC_CACHE.file_sha256(geo_path)
    tls,byid=_load_geo_bundle(geo_path,geo_sha)
    selected=sorted(lanes)[:256]
    if plan and plan["lane_id"] not in selected:selected.append(plan["lane_id"])
    devices=[{"id":"sensor:"+lid,"lane_id":lid,"position_xyz_m":byid[lid]["shape_xyz_m"][len(byid[lid]["shape_xyz_m"])//2],
              "provenance":"MODELED_NATIVE_LANE"} for lid in selected]
    map_hash=STATIC_CACHE.file_sha256(folder/"manifest.json")
    doc={"network_sha256":manifest["network_sha256"],"revision":manifest["revision"],"map_key":manifest["map_key"],
         "map_id":manifest.get("map_id") or MAPS[manifest["map_key"]],
         "geometry_sha256":manifest["geometry_sha256"],"map_hash":map_hash,"seed":101,"step_ms":500,
         "event":plan,"route_inventory":inv,"route_sha256":STATIC_CACHE.file_sha256(out/"live.rou.xml"),"config_sha256":STATIC_CACHE.file_sha256(out/"live.sumocfg"),"network_path":str(netpath.resolve()),"route_policy_path":str(policy_path.resolve()),"devices":devices,"signal_ids":tls,
         "scope":"synthetic admitted native probe demand, modeled lane sensors, no calibrated R2 demand remap"}
    if remapped is not None:
        from maps.native_compiler.scenario_remap import validate_catalog
        remap_manifest_sha=STATIC_CACHE.file_sha256(remapped/'manifest.json')
        receipt=model.load(remapped/'manifest.json')
        identity=dict(map_key=doc['map_key'],revision=doc['revision'],network_sha256=doc['network_sha256'],manifest_sha256=doc['map_hash'])
        if receipt['native_identity']!=identity:raise ValueError('runtime remap native identity')
        for name,h in receipt['files'].items():
            if STATIC_CACHE.file_sha256(remapped/name)!=h:raise ValueError('runtime remap artifact changed')
        catalog=STATIC_CACHE.get_or_build(
            ("remap_catalog",remap_manifest_sha),
            lambda:(lambda c:(validate_catalog(c,Path(c['source_provenance']['path']),net),c)[1])(model.load(remapped/'infrastructure.json'))
        )
        doc.update(infrastructure=catalog,remap_manifest_path=str((remapped/'manifest.json').resolve()),remap_manifest_sha256=remap_manifest_sha,geometry_path=str(geo_path.resolve()),scope='native probes for interactive controls; full protected scenario remap bound separately; original modeled device identities and sensor ranges active')
        if profile:
            import shutil
            arm = None
            profiles = model.load(remapped/'demand/profiles.json')
            if profile in profiles['profiles']:
                name = f'demand/{profile}.rou.xml'
                from core.traffic.scenario import Scenario
                r2 = Scenario.load(workspace/'scenarios'/doc['map_id']/'r2/scenario.json')
                seed_record = dict(seed=profiles['profiles'][profile]['seed'],step_ms=r2.step_ms)
            else:
                case, sep, arm = profile.rpartition('-')
                if not sep or not case.isascii() or not case.isalnum() or arm not in ('b0','event'):
                    raise ValueError('unknown native scenario profile')
                plan_name = f'events/{case}/plan.json'
                if plan_name not in receipt['files']:
                    raise ValueError('native event is not admitted for this map')
                seed_record = model.load(remapped/plan_name)
                if seed_record['native_identity'] != identity:
                    raise ValueError('native event identity')
                name = f'events/{case}/{arm}.rou.xml'
            if name not in receipt['files']:
                raise ValueError('native demand missing from remap manifest')
            shutil.copyfile(remapped/name,out/'live.rou.xml')
            if arm:
                ET.SubElement(cfg,'processing').append(ET.Element('time-to-teleport',value=str(seed_record['teleport_wait_s'])))
                ET.ElementTree(cfg).write(out/'live.sumocfg',encoding='utf-8',xml_declaration=True)
            doc.update(profile=profile, event=None, event_plan=seed_record if arm else None, event_arm=arm,
                       seed=seed_record['seed'],step_ms=seed_record['step_ms'],
                       route_inventory=None,route_sha256=STATIC_CACHE.file_sha256(out/'live.rou.xml'),
                       config_sha256=STATIC_CACHE.file_sha256(out/'live.sumocfg'),
                       scope='official uncalibrated demand and modeled devices remapped from protected R2 inputs')
    elif profile:
        raise ValueError('native scenario profile requires a verified remap')
    model.save(out/"runtime.json",doc)
    return doc

def make_kernel(runtime,doc,*,optimizer_config=None,enable_infrastructure=False):
    from core.simulation.integrated import IntegratedKernel
    from core.traffic.scenario import Scenario
    from core.traffic.sumo_adapter import SumoAdapter,SumoInstallation
    runtime=Path(runtime)
    if STATIC_CACHE.file_sha256(runtime/"live.rou.xml")!=doc["route_sha256"]:raise ValueError("runtime route hash")
    if STATIC_CACHE.file_sha256(runtime/"live.sumocfg")!=doc["config_sha256"] or STATIC_CACHE.file_sha256(Path(doc["network_path"]))!=doc["network_sha256"]:raise ValueError("runtime configuration/network hash")
    scenario=Scenario(doc["map_id"],doc["revision"],runtime/"live.sumocfg",doc["step_ms"],doc["seed"])
    install=SumoInstallation.from_environment()
    catalog=doc.get('infrastructure');lane_shapes={}
    if catalog:
        geo_path=Path(doc['geometry_path'])
        if STATIC_CACHE.file_sha256(geo_path)!=doc['geometry_sha256'] or STATIC_CACHE.file_sha256(Path(doc['remap_manifest_path']))!=doc['remap_manifest_sha256']:raise ValueError('runtime sensor input identity')
        needed=frozenset(r['lane_id'] for d in catalog['devices'] for r in d['lane_segment_refs'])
        _,byid=_load_geo_bundle(geo_path,doc['geometry_sha256'])
        lane_shapes={lid:byid[lid]['shape_xyz_m'] for lid in needed if lid in byid}
    optimizer_factory=None
    topo=None
    if optimizer_config is not None or (enable_infrastructure and catalog):
        from core.optimizer import OptimizerTopology
        coord_path=(doc.get("coordination") or {}).get("network.json",{}).get("path")
        policy_path=doc.get("route_policy_path")
        if not policy_path:
            candidate_policy=Path(doc["network_path"]).resolve().parents[1]/"geometry/route_policy.json"
            if candidate_policy.is_file():policy_path=str(candidate_policy)
        policy_sha=STATIC_CACHE.file_sha256(policy_path) if policy_path else None
        coord_sha=STATIC_CACHE.file_sha256(coord_path) if coord_path else None
        def _build_topo():
            net,policy,_=_load_net_bundle(Path(doc["network_path"]),doc["network_sha256"],Path(policy_path),policy_sha) if policy_path else (native.read_net(Path(doc["network_path"])),None,None)
            coord_data=model.load(Path(coord_path)) if coord_path else None
            return OptimizerTopology(net,policy,coord_data)
        topo=STATIC_CACHE.get_or_build(("optimizer_topo",doc["network_sha256"],policy_sha,coord_sha),_build_topo)
    if optimizer_config is not None:
        from core.optimizer import TrafficOptimizerEngine
        preassigned=frozenset((doc.get("event_plan") or {}).get("diverted_vehicle_ids",()))
        def optimizer_factory(session):
            eng=TrafficOptimizerEngine(topo,optimizer_config,preassigned_diversion_ids=preassigned)
            eng.bind_run(session.get("run_id"))
            return eng
    infrastructure_factory=None
    if enable_infrastructure and catalog:
        from core.infrastructure.runtime import InfrastructureRuntime
        infra_template=STATIC_CACHE.get_or_build(
            ("infra_registry_template",doc["network_sha256"],doc.get("remap_manifest_sha256")),
            lambda:InfrastructureRuntime.from_runtime_doc(doc,topology=topo,lane_shapes=lane_shapes).registry,
        )
        def infrastructure_factory(session):
            # Deep-copy cached template so device failures / health mutations never leak across runs
            fresh_registry=copy.deepcopy(infra_template)
            rt=InfrastructureRuntime(fresh_registry,step_ms=int(doc["step_ms"]),topology=topo,lane_shapes=lane_shapes,service_links=catalog.get("service_links"))
            rt.bind_run(session.get("run_id"),session.get("simulation_ms",0),seed=int(doc.get("seed",101)))
            return rt
    logs=0
    class EventAdapter(SumoAdapter):
        def open(self):
            result=super().open()
            if doc["event"]:self.event_engine=ScheduledClosure(self.conn,doc["event"])
            if doc.get('event_plan'):
                from scripts.compile_events import EventEngine
                try:
                    self.event_engine=EventEngine(self.conn,doc['event_plan'],doc['event_arm'])
                except BaseException:
                    super().close()
                    raise
            return result
        def close(self):
            try:
                if self.event_engine is not None and self.event_engine.phase=="ACTIVE":
                    self.event_engine.restore(self.last_simulation_s)
            finally:super().close()
    def factory(s):
        nonlocal logs
        logs+=1
        return EventAdapter(s,install,runtime/f"sumo-live-{logs}.log")
    return IntegratedKernel(doc["map_key"],scenario,doc["map_hash"],doc["geometry_sha256"],doc["network_sha256"],
        factory,runtime/"commands.sqlite",
        pipeline_factory=lambda session:NativeLaneSensors(session,[d["lane_id"] for d in doc["devices"]],doc["signal_ids"],catalog,lane_shapes),
        optimizer_factory=optimizer_factory,
        infrastructure_factory=infrastructure_factory)

def smoke(runtime,doc,scene,report):
    """Actual live TraCI verification; never substitute mock results for this gate."""
    import numpy as np
    idx=Index(np.load(scene/"roads/road_triangles.npy",mmap_mode="r",allow_pickle=False))
    k=make_kernel(runtime,doc);poses=0;active=set();observed=0;event_audit=[];diverted_seen=False;maxerr=0.
    try:
        first=k.action("start");k.action("pause")
        paused=k.session()["tick"];k.action("step")
        if k.session()["tick"]!=paused+1 or k.status!="PAUSED":raise ValueError("pause/step invalid")
        k.action("resume")
        for i in range(100):
            k.advance()
            snap=k.runtime.snapshot
            for v in snap.engine.vehicles:
                x,y,z=v.position_sumo;hs=idx.heights(x,y)
                if not hs or min(abs(h-z) for h in hs)>.35:raise ValueError("live vehicle outside surface: "+v.vehicle_id)
                maxerr=max(maxerr,min(abs(h-z) for h in hs));poses+=1;active.add(v.vehicle_id)
            o=k.view("observation")
            if "traffic" in o:raise ValueError("truth leaked")
            observed+=int(o["observation"]["status"]=="AVAILABLE")
            e=k.runtime.engine.event_engine
            if e:
                event_audit=list(e.audit)
                if "probe-001" in k.runtime.engine.conn.vehicle.getIDList():
                    path=list(k.runtime.engine.conn.vehicle.getRoute("probe-001"))
                    if path!=doc["event"]["alternate_path"]:raise ValueError("diverted vehicle route mismatch")
                    diverted_seen=True
        if not poses or not observed:raise ValueError("no real live poses or observations")
        if doc["event"] and ([r["phase"] for r in event_audit]!=["ACTIVE","RESTORED"] or not diverted_seen):
            raise ValueError("event closure, restore or diversion not witnessed")
        prev=k.session()["run_id"];reset=k.action("reset")
        if reset["tick"]!=0 or reset["run_id"]==prev:raise ValueError("reset identity")
        k.action("stop")
        d={"live_pose_samples":poses,"vehicles_seen":len(active),"max_pose_z_error_m":maxerr,"observed_ticks":observed,
           "event_readback":event_audit,"diverted_vehicle_seen":diverted_seen,"reset_verified":True,"single_owner":True}
        model.save(report,d);return d
    finally:k.close()
