"""Resumable, hash-bound native build. Each stage publishes atomically."""
from __future__ import annotations
import hashlib, json, os, shutil, subprocess, time, uuid, xml.etree.ElementTree as ET
from pathlib import Path
from maps.canonical import model
from . import compiler as c, native as n

B1_REV="canonical-b04caf3cb840ec0a41c6"
B1_SHA="f463e83f775a3d6c055b84c518cc764144013a6819ce527c3047468ad10c4ff7"
BASE="33584182e0567ab327c4033c3c994696cb897156"
GATES=("b1_artifacts","source_selection_grade","plain_native_compile","native_topology_access",
       "native_restriction","m01_structure_routes","m01_clearance","portal_routes",
       "native_smoke","geometry_mapping","reproducibility")

class BlockedData(RuntimeError):pass

def need(ok,msg):c.need(ok,msg)
def save(p,d):model.save(p,d)
def read(p):return model.load(p)
def sha(p):return model.sha(p)
def safe(root,rel):
    p=root/rel;need(p.resolve().is_relative_to(root.resolve()) and not p.is_symlink(),"unsafe path "+str(rel));return p

# Accepted B1 inventory code may undergo the exact B4 scenario path relocation.
# All other code, configuration, artifacts and manifests remain hash-bound.
B1_MIGRATION_SOURCE = "d424116dc3be0bcfac4d6080ebb4a25c7d64bf998aa385368612674eec901720"
B1_MIGRATION_RELOCATED = "fb77263e269ba3008e2a8b49baec1cfbc9b7a0c06cb137d181cf02f941b72d9b"

def verify_b1_source(workspace, name, expected):
    source=safe(workspace/"maps/canonical",name)
    actual=sha(source)
    if actual==expected:
        return "original"
    if name=="migration.py" and expected==B1_MIGRATION_SOURCE and actual==B1_MIGRATION_RELOCATED:
        # Reverse only the two approved path literals, not arbitrary edits or
        # whitespace normalization. Check the exact original byte digest.
        before=source.read_bytes().replace(b"scenarios/demand",b"scenarios/_c1_demand").replace(
            b"scenarios/events",b"scenarios/_c2_events")
        need(hashlib.sha256(before).hexdigest()==expected,"B1 relocation reverse digest mismatch")
        return "verified_scenario_path_relocation"
    need(False,"B1 source code digest mismatch: "+name)

def b1_inputs(setup,workspace):
    folder=setup/"Data/Compiled"/B1_REV
    if not (folder/"manifest.json").is_file():raise BlockedData("B1 manifest missing: "+str(folder))
    need(sha(folder/"manifest.json")==B1_SHA,"accepted B1 manifest changed")
    manifest=read(folder/"manifest.json")
    expected={"raw_receipt.json"}|{k+"/"+f for k in ("m01","m02","m03","m04") for f in ("raw.json","canonical.json","migration.json")}
    need(manifest["revision"]==B1_REV and set(manifest["files"])==expected,"B1 manifest identity")
    for f,h in manifest["files"].items():need(sha(safe(folder,f))==h,"B1 artifact hash mismatch: "+f)
    p=setup/"Data/Manifests"/(B1_REV+".json");need(sha(p)==B1_SHA,"B1 index mismatch")
    code_status={name:verify_b1_source(workspace,name,h)
                 for name,h in manifest["inputs"]["code_sha256"].items()}
    for field,rel in (("region_config_sha256","config/maps/canonical_regions.json"),("schema_sha256","config/maps/canonical.schema.json")):
        need(sha(workspace/rel)==manifest["inputs"][field],"B1 config changed: "+rel)
    evidence=setup/"Evidence/S1/B1/20261213T070015698600Z/LATEST.json"
    if not evidence.is_file():
        from maps.registry import catalog
        for key,entry in catalog(workspace)["maps"].items():
            pin=entry["canonical"]
            need((pin["revision"],pin["manifest_sha256"],pin["path"])==
                 (B1_REV,B1_SHA,key+"/canonical.json"),"canonical catalog mismatch: "+key)
    else:
        r=read(evidence);need(r["phase"]=="S1-B1" and r["status"]=="PASS" and r["mode"]=="Verify" and r["summary"]["PASS"]==17
                          and r["checks"]["verify_reproducibility"]["detail"]["sha256"]==B1_SHA,"B1 acceptance mismatch")
    return folder,manifest,{"revision":B1_REV,"manifest_sha256":B1_SHA,"files_verified":len(expected),
                            "source_sha256":manifest["source"]["sha256"],"pbf_rescan":False,"canonical_code_verification":code_status}

def binary(home,name):
    p=home/"bin"/(name+(".exe" if os.name=="nt" else ""))
    need(p.is_file(),"SUMO binary missing: "+str(p));return p

def run_native(args,cwd,log,timeout):
    """Native binaries are required to actually exit successfully."""
    argv=list(map(str,args));print("[NATIVE]",subprocess.list2cmdline(argv),flush=True)
    start=time.monotonic();beat=start
    with log.open("wb",buffering=0) as sink:
        p=subprocess.Popen(argv,cwd=cwd,stdout=sink,stderr=subprocess.STDOUT)
        try:
            while p.poll() is None:
                now=time.monotonic()
                if now-start>timeout:raise TimeoutError("native timeout: "+str(log))
                if now-beat>=20:print("[RUNNING NATIVE]",p.pid,round(now-start,1),log.name,flush=True);beat=now
                time.sleep(.2)
        except BaseException:
            if p.poll() is None:p.kill();p.wait(timeout=15)
            raise
    need(p.returncode==0,"native exit "+str(p.returncode)+": "+str(log)+"\n"+log.read_text(encoding="utf-8",errors="replace")[-4000:])
    print("[NATIVE EXIT]",p.returncode,round(time.monotonic()-start,2),flush=True)

def stage(out,name,inputs,build,fn):
    """Verify old receipts; publish new checkpoints through the common store."""
    from maps.execution.runtime import active
    execution=active.get()
    if execution is not None:return execution.stage(out,name,inputs,build,fn)
    from maps.execution.artifacts import StageStore
    target=out/name
    try:return StageStore(out/".execution").run_at(target,name,inputs,fn if build else None)
    except FileNotFoundError as exc:raise BlockedData(str(exc)) from exc


def write_smoke_config(folder,network,expected_hash):
    """Bind execution to the verified, already published compilation stage."""
    network=Path(network).resolve()
    need(sha(network)==expected_hash,"smoke network checksum mismatch")
    cfg=ET.Element("configuration");inp=ET.SubElement(cfg,"input")
    ET.SubElement(inp,"net-file",value=str(network))
    ET.SubElement(inp,"route-files",value="probe.rou.xml")
    ET.ElementTree(cfg).write(folder/"probe.sumocfg",encoding="utf-8",xml_declaration=True)


def publish_stage(source,target):
    """Bound Windows sharing violations without rerunning a completed build.

    The receipt and files are already closed. Antivirus/indexer handles can
    briefly deny a directory rename; an existing destination is never replaced.
    """
    for attempt in range(8):
        need(not target.exists(),"stage destination already exists: "+str(target))
        try:
            source.rename(target)
            return
        except PermissionError as exc:
            if os.name!="nt" or exc.winerror not in (5,32,33) or attempt==7:raise
            time.sleep(min(.1*2**attempt,2.))

def stage_hash(p):return sha(p/"receipt.json")

def reuse_verified_import(workspace,setup,source,target,tools):
    """Reuse an import only when XML, binary and exact import recipe agree.

    Final compile/geometry changes do not require another OSM import. A prior
    completed compile receipt binds imported files and an explicit recipe/XML/
    binary attestation. Transaction folders are never runtime dependencies.
    """
    import ast
    def recipe(code):
        tree=ast.parse(code)
        for node in ast.walk(tree):
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=="run_native" and node.args:
                if any(isinstance(x,ast.Constant) and x.value=="--osm-files" for x in ast.walk(node.args[0])):
                    return ast.dump(node.args[0],include_attributes=False)
        raise ValueError("native import recipe missing")
    current_recipe=recipe((workspace/"maps/native_compiler/pipeline.py").read_text(encoding="utf8"))
    wanted=sha(source/"roads.osm");proofs={}
    recipe_hash=hashlib.sha256(current_recipe.encode()).hexdigest()
    for candidate in sorted((setup/"Data/Compiled").glob("native-*/compile/receipt.json")):
        root=candidate.parent.parent;sp=root/"source/receipt.json"
        if not sp.is_file() or root==source.parent:continue
        sr=read(sp);cr=read(candidate)
        if sr.get("files",{}).get("roads.osm")!=wanted or cr.get("inputs",{}).get("tools")!=tools:continue
        attestation=candidate.parent/"import_reuse.json"
        if not attestation.is_file() or cr.get("files",{}).get("import_reuse.json")!=sha(attestation):continue
        proof=read(attestation)
        if proof.get("recipe_ast_sha256")!=recipe_hash or proof.get("source_xml_sha256")!=wanted or proof.get("netconvert_sha256")!=tools["netconvert"]:continue
        from maps.execution.artifacts import verify
        verify(root/"source",inputs=sr["inputs"]);verify(root/"compile",inputs=cr["inputs"])
        need(sha(root/"source/roads.osm")==wanted,"import cache source changed")
        names=["import.net.xml","import.log",*[n for n in cr["files"] if n.startswith("roads.") and n.endswith(".xml")]]
        for name in names:
            need(name in cr["files"] and sha(candidate.parent/name)==cr["files"][name],"import cache artifact changed "+name)
            shutil.copyfile(candidate.parent/name,target/name)
        save(target/"import_reuse.json",{"source_revision":root.name,"source_receipt_sha256":sha(sp),"compile_receipt_sha256":sha(candidate),"source_xml_sha256":wanted,"netconvert_sha256":tools["netconvert"],"recipe_ast_sha256":hashlib.sha256(current_recipe.encode()).hexdigest(),"files":{name:sha(target/name) for name in names}})
        print("[REUSE IMPORT]",root.name,flush=True);return True
    return False

def tls_check(net,require_controlled=True):
    programs={}
    for el in net["root"].findall("tlLogic"):
        phases=[(p.get("state"),float(p.get("duration","0"))) for p in el.findall("phase")]
        need(phases and all(s and d>0 for s,d in phases),"invalid TLS program "+el.get("id",""))
        programs.setdefault(el.get("id"),[]).append(phases)
    controlled=0
    for row in net["connections"]:
        if row.get("tl"):
            controlled+=1;idx=int(row.get("linkIndex","-1"))
            need(idx>=0 and row.get("tl") in programs and all(idx<len(s) for ps in programs[row.get("tl")] for s,_ in ps),"invalid TLS connection")
    need(not require_controlled or controlled>0,"no required native controlled movement")
    return {"programs":sum(map(len,programs.values())),"controlled_movements":controlled,"scope":"structural TLS validation and smoke; adaptive control later"}

def class_probes(net,graphs,policy):
    """Deterministic minimal traffic smoke for a newly imported map.
    Full structural clearance and scenario remap are downstream gates.
    """
    rows=[]
    for cls in c.CLASSES:
        graph=graphs[cls];chosen=None
        for a in sorted(graph):
            for b in sorted(graph[a]):
                if b==a:continue
                for d in sorted(graph.get(b,())):
                    if d in (a,b):continue
                    path=[a,b,d]
                    if not n.route_policy_violations(policy,cls,path):
                        chosen=path;break
                if chosen:break
            if chosen:break
        need(chosen is not None,"no class-legal smoke path: "+cls)
        rows.append({"class":cls,"role":"class_probe","edges":chosen})
    return rows

def pipeline(workspace,setup,home,run,build,check,map_key="m01",road_plan=None):
    need(map_key in ("m01","m02","m03","m04"),"unknown map key")
    bfolder,bmanifest,bdetail=check("b1_artifacts",lambda:b1_inputs(setup,workspace),detail=lambda x:x[2])
    canonical_file=bfolder/map_key/"canonical.json"
    data=read(canonical_file)
    need(data["map_key"]==map_key and data["source_sha256"]==bmanifest["source"]["sha256"],"canonical map identity")
    model.validate(data)
    corrections=[]
    if road_plan is not None:
        from maps.road_model.native_adapter import project_lane_corrections
        need(road_plan["map_key"]==map_key and road_plan["source_sha256"]==data["source_sha256"] and not road_plan["errors"] and not road_plan["missing_segments"],"invalid TCPRR source plan")
        data,corrections=project_lane_corrections(data)
    exe=binary(home,"netconvert");sumo=binary(home,"sumo")
    tool_hash={"netconvert":sha(exe),"sumo":sha(sumo)}
    import importlib.metadata as md
    from maps.execution.identity import identity as stage_identity,implementation
    source_identity=stage_identity(workspace,"osm_materialization",{"canonical_sha256":sha(canonical_file),"road_model_sha256":model.digest(road_plan) if road_plan is not None else None},{"pyproj":md.version("pyproj")},{"source_lane_corrections":corrections})
    identity={"schema":2,"map_key":map_key,"b1_revision":B1_REV,"b1_manifest_sha256":B1_SHA,"canonical_sha256":sha(canonical_file),"source_identity":source_identity,"tools":tool_hash,"native_import":implementation(workspace,"native_import"),"native_compilation":implementation(workspace,"native_compilation"),"native_geometry":implementation(workspace,"native_geometry")}
    identity['versions']={name:md.version(name) for name in ('numpy','scipy','shapely','pyproj')}
    revision="native-"+map_key+"-"+model.digest(identity)[:20]
    out=setup/"Data/Compiled"/revision;out.mkdir(parents=True,exist_ok=True)
    save(run/"revision.json",{"revision":revision,"directory":str(out),"identity":identity})
    print("[REVISION]",revision,flush=True)
    def prep_build(tmp):
        prep=c.prepare(data);c.export_osm(data,prep,tmp/"roads.osm")
        if road_plan is not None:
            from maps.road_model.source_model import materialize_osm
            d=materialize_osm(tmp/"roads.osm",road_plan,prep)
            save(tmp/"road_model.json",road_plan);save(tmp/"road_model_export.json",d|{"source_lane_corrections":corrections})
        ledger=c.ledger(prep);save(tmp/"source_ledger.json",ledger)
        return {"selected_ways":len(prep["selected"]),"excluded_ways":len(prep["selection"])-len(prep["selected"]),
                "staged_nodes":len(prep["nodes"]),"split_nodes":sum(len(x["native_candidate_nodes"])>1 for x in prep["grade_decisions"]),
                "grade_reviews":len(prep["grade_decisions"]),"structure":prep["structure"],"height_policy":prep["height_policy"],"fixed_deck_nodes":len(prep["deck_anchors"])}
    def preparation():
        p,r=stage(out,"source",source_identity,build,prep_build)
        ledger=read(p/"source_ledger.json");sel=set(ledger["selected_ids"])
        prep=ledger|{"selected":{w["id"]:w for w in data["ways"] if w["id"] in sel}}
        need(len(prep["selected"])==len(sel) and (map_key!="m01" or prep["structure"]["ready"]),"source stage mismatch")
        return p,prep,r["detail"]
    src,prep,_=check("source_selection_grade",preparation,detail=lambda x:x[2])
    def import_build(tmp):
        # Import traffic semantics first, then persist editable PlainXML.
        if road_plan is None or not reuse_verified_import(workspace,setup,src,tmp,tool_hash):
            run_native([exe,"--osm-files",src/"roads.osm","--output-file",tmp/"import.net.xml",
                        "--plain-output-prefix",tmp/"roads","--plain-output.lanes","true",
                        "--osm.elevation","true","--osm.layer-elevation","0","--osm.skip-duplicates-check","true",
                        "--osm.lane-access","true","--osm.turn-lanes","true","--geometry.remove","false",
                        "--junctions.join","false","--no-turnarounds.except-deadend","true",
                        "--tls.guess","false","--tls.default-type","static","--output.street-names","true",
                        "--output.original-names","true","--precision","6",*(["--junctions.corner-detail","12","--junctions.internal-link-detail","12"] if road_plan is not None else [])],tmp,tmp/"import.log",900)
        for ext in ("nod","edg","con"):need((tmp/f"roads.{ext}.xml").is_file(),"missing PlainXML "+ext)
        return {"source_xml_sha256":sha(src/"roads.osm"),"tools":{"netconvert":tool_hash['netconvert']}}
    imported,import_receipt=stage(out,"import",{"source_xml_sha256":sha(src/"roads.osm"),"tools":{"netconvert":tool_hash['netconvert']},"recipe":implementation(workspace,"native_import")},build,import_build)
    def compile_build(tmp):
        for p in imported.iterdir():
            if p.is_file() and p.name!="receipt.json":shutil.copyfile(p,tmp/p.name)
        initial=n.read_net(tmp/"import.net.xml")
        correction=n.correct_plain(initial,prep,tmp)
        if road_plan is not None:
            from . import historical
            admission=historical.admit(workspace,map_key,initial,prep,tmp,correction,data)
            need(not admission["unresolved"],"unresolved historical source movements: "+str(admission["unresolved"][:5]))
            if admission["supplemental_lane_pairs"]:
                correction=n.correct_plain(initial,prep,tmp)
        if road_plan is not None:
            from maps.road_model.native_adapter import write_ring_connections,prepare_plain_lane_shapes
            try:
                write_ring_connections(initial,road_plan,tmp)
                save(tmp/"plain_lane_shape_policy.json",prepare_plain_lane_shapes(tmp))
            finally:
                # Keep per-movement diagnostics in the downloadable evidence
                # even when this immutable compile stage does not publish.
                report=tmp/"ring_connection_solver.json"
                if report.is_file():shutil.copyfile(report,run/report.name)
        save(run/"access_review.json",{k:v for k,v in correction.items() if k!="expected_class_pairs"})
        print("[ACCESS] corrected lanes",len(correction["lane_changes"]),"removed connections",correction["connections_removed"],flush=True)
        args=[exe,"--node-files",tmp/"roads.nod.xml","--edge-files",tmp/"corrected.edg.xml",
              "--connection-files",tmp/"corrected.con.xml","--output-file",tmp/"network.net.xml",
              "--offset.disable-normalization","true","--junctions.join","false","--geometry.remove","false",
              "--no-turnarounds.except-deadend","true","--output.street-names","true",
              "--output.original-names","true","--precision","6"]
        # Signal programs regenerated on corrected movement set; importing old
        # link indices after removing connections would bind wrong signals.
        args+=["--tls.default-type","static"]
        if road_plan is not None:args+=["--junctions.corner-detail","12","--junctions.internal-link-detail","12"]
        if (tmp/"roads.typ.xml").exists():args+=["--type-files",tmp/"roads.typ.xml"]
        run_native(args,tmp,tmp/"plain_compile.log",600)
        if road_plan is not None:
            from maps.road_model.native_adapter import publish_solved_native_geometry
            publish_solved_native_geometry(tmp)
        final=n.read_net(tmp/"network.net.xml")
        if road_plan is not None:
            comparison=historical.compare(workspace,map_key,final,prep,admission)
            save(tmp/"historical_movements.json",comparison)
            need(not comparison["unexplained_missing"],"historical legal movements lost: "+str(comparison["unexplained_missing"][:5]))
        if road_plan is not None:
            from maps.road_model.native_adapter import verify_shared_port_movements,verify_lane_pair_inventory
            shared=verify_shared_port_movements(final,read(tmp/"ring_connection_solver.json"))
            save(tmp/"shared_port_movements.json",shared)
            save(run/"shared_port_movements.json",shared)
            need(not shared["missing"],"native shared-port lane movement lost: "+str(shared["missing"][:10]))
            pairs=verify_lane_pair_inventory(final,tmp/"corrected.con.xml")
            save(tmp/"lane_pair_inventory.json",pairs);save(run/"lane_pair_inventory.json",pairs)
            need(not pairs["missing"] and not pairs["extra"],"final native lane pair inventory changed: "+str(pairs))
        n.preview_svg(tmp/(map_key+"_native_preview.svg"),final,prep,map_key=map_key)
        detail=n.validate_corrected(initial,final,correction);detail["tls"]=tls_check(final,require_controlled=map_key!="m04")
        warnings=[]
        for name in ("import.log","plain_compile.log"):
            warnings.extend({"file":name,"message":l} for l in (tmp/name).read_text(encoding="utf-8",errors="replace").splitlines() if "warning" in l.lower())
        save(tmp/"native_warnings.json",warnings)
        detail["warning_count"]=len(warnings);return detail
    def compiled():
        p,r=stage(out,"compile",{"source_receipt":stage_hash(src),"import_receipt":stage_hash(imported),"tools":{"netconvert":tool_hash['netconvert']}},build,compile_build)
        net=n.read_net(p/"network.net.xml")
        d=n.validate_corrected(n.read_net(p/"import.net.xml"),net,read(p/"access_correction.json"));d["tls"]=tls_check(net,require_controlled=map_key!="m04")
        shutil.copyfile(p/(map_key+"_native_preview.svg"),run/(map_key+"_native_preview.svg"))
        if road_plan is not None:
            from maps.road_model.native_adapter import verify_lane_pair_inventory
            pairs=verify_lane_pair_inventory(net,p/"corrected.con.xml")
            need(not pairs["missing"] and not pairs["extra"],"cached final lane pair inventory changed")
            save(run/"lane_pair_inventory.json",pairs)
            for name in ("ring_connection_solver.json","shared_port_movements.json"):
                if (p/name).is_file():shutil.copyfile(p/name,run/name)
            d["shared_port_movements"]=read(p/"shared_port_movements.json")
            d["solved_native_geometry"]=read(p/"solved_native_geometry.json")
            history=read(p/"historical_movements.json")
            need(not history["unexplained_missing"],"cached historical movement conservation failed")
            save(run/"historical_movements.json",history)
            save(run/"historical_admission.json",read(p/"historical_admission.json"))
            save(run/"solved_native_geometry.json",d["solved_native_geometry"])
            need(not d["shared_port_movements"]["missing"],"shared-port movement receipt failed")
        return p,net,d
    comp,net,compiled_detail=check("plain_native_compile",compiled,detail=lambda x:{k:v for k,v in x[2].items() if k not in ("lost_class_pair_detail","extra_class_pair_detail")})
    save(run/"movement_preservation.json",{k:compiled_detail[k] for k in ("lost_class_pair_detail","extra_class_pair_detail","still_legal_class_pairs_lost","unexpected_pairs")})
    gs=n.graphs(net)
    access_report=read(comp/"access_correction.json")
    save(run/"access_review.json",{k:v for k,v in access_report.items() if k!="expected_class_pairs"})
    def topology():
        d=n.check_topology(net,data,prep)
        d["still_legal_class_pairs_lost"]=compiled_detail["still_legal_class_pairs_lost"]
        d["unexpected_class_pairs"]=compiled_detail["unexpected_pairs"]
        save(run/"topology.json",d)
        for k in ("unmapped_native_edges","direction_conflicts","static_access_conflicts","topology_conflicts","missing_structure_ways"):
            need(not d[k],k+": "+str(d[k][:10]))
        need(all(d["named_native_edges"].values()),"named corridor lost")
        need(not d["still_legal_class_pairs_lost"] and not d["unexpected_class_pairs"],"movement preservation mismatch: see movement_preservation.json")
        return {k:v for k,v in d.items() if k!="selected_not_imported"}|{"selected_not_imported_count":len(d["selected_not_imported"])}
    audit_ok=[]
    audit_ok.append(check("native_topology_access",topology) is not None)
    route_policy=n.via_way_policy(net,prep)
    route_policy["network_sha256"]=sha(comp/"network.net.xml")
    save(run/"route_policy.json",route_policy)
    def restrictions():
        d=n.restriction_check(net,prep,gs)
        save(run/"restriction_review.json",d)
        audit=n.audit_route_policy(route_policy,d)
        d["route_policy_audit"]=audit
        save(run/"restriction_review.json",d)
        need(not audit["native_local_violations"],"unconditional native local restriction violations "+str(audit["native_local_violations"][:8]))
        from collections import Counter
        return {"relation_states":dict(Counter(x["status"] for x in d["relations"])),
                "native_local_violations":len(audit["native_local_violations"]),
                "guarded_relation_count":audit["guarded_relation_count"],
                "guarded_witness_count":audit["guarded_witness_count"],
                "route_policy_rules":audit["route_policy_rules"],
                "dynamic_and_dimension_rules":len(d["dynamic_and_dimension_rules"]),
                "scope":audit["scope"]}
    audit_ok.append(check("native_restriction",restrictions) is not None)
    if map_key=="m01":
        def structures():
            d=n.structure_routes(net,prep,gs);save(run/"structure_routes.json",d)
            need(not d["missing"],"M01 structure route gaps "+str(d["missing"]))
            return d
        structure=check("m01_structure_routes",structures,detail=lambda d:{"roles":d["roles"],"ring_cycle_edges":len(d["ring_cycle"]),"probe_routes":len(d["routes"]),"ramp_ways_reviewed":len(d["ramp_transitions"]),"elevation_approaches":d["elevation_approaches"]})
        def grade():
            d=n.grade_geometry(net,prep);d["central_slope_conflicts"]=n.central_slopes(net,prep,[x["path"] for x in (structure or {}).get("elevation_approaches",{}).values()]);save(run/"grade_clearance.json",d)
            if road_plan is None:need(not d["central_slope_conflicts"],"M01 vertical step or steep structural slope "+str(d["central_slope_conflicts"][:8]))
            need(d["crossings"]>0,"no native separated crossing observed at M01")
            if road_plan is None:need(not d["violations"],"native structure clearance conflicts "+str(d["violations"][:8]))
            else:d["acceptance_scope"]="PROVISIONAL; FINAL CLEARANCE REQUIRED IN STRUCTURE RECOVERY"
            return {k:v for k,v in d.items() if k!="samples"}
        audit_ok.append(check("m01_clearance",grade) is not None)
    else:
        # The generic import is a precursor, not clearance acceptance.
        # The structure_candidate solver must verify actual crossings later.
        structure={"routes":class_probes(net,gs,route_policy)}
        save(run/"structure_routes.json",{"status":"DEFERRED_TO_STRUCTURE_RECOVERY","routes":structure["routes"]})
    def portals():
        d=n.portal_routes(net,data,gs);save(run/"portal_routes.json",d)
        need(d["sample_paths"],"no connected distinct source portals")
        return d
    portal=check("portal_routes",portals,detail=lambda d:{"native_portal_edges":d["native_portal_edges"],"passenger_portal_edges":d["passenger_portal_edges"],"sample_paths":len(d["sample_paths"])})
    need(all(audit_ok) and structure is not None and portal is not None,"one or more independent native QA gates failed; see full evidence")
    portal_probes=[{"class":"passenger","role":"portal","edges":x} for x in portal["sample_paths"][:2] if not n.route_policy_violations(route_policy,"passenger",x)]
    need(portal_probes,"no route-policy-compliant portal probe")
    routes=structure["routes"]+portal_probes
    # Verify every consecutive movement against class graph before starting SUMO.
    for row in routes:
        g=gs[row["class"]];need(all(b in g.get(a,()) for a,b in zip(row["edges"],row["edges"][1:])),"probe route not native legal")
        n.require_legal_route(route_policy,row["class"],row["edges"])
    def smoke_build(tmp):
        # Dispatch only fixed, pre-admitted routes. No autonomous rerouting in this smoke.
        for row in routes:n.require_legal_route(route_policy,row["class"],row["edges"])
        inventory=n.write_routes(tmp/"probe.rou.xml",routes);save(tmp/"route_inventory.json",inventory)
        save(tmp/"route_admission.json",{"network_sha256":route_policy["network_sha256"],
             "policy_sha256":model.digest(route_policy),"admitted":len(inventory),"rejected":0,
             "scope":"fixed smoke routes only; all later route producers must use same guard"})
        write_smoke_config(tmp,comp/"network.net.xml",route_policy["network_sha256"])
        run_native([sumo,"-c",tmp/"probe.sumocfg","--seed","101","--step-length","0.5","--end","1800",
                    "--time-to-teleport","300","--collision.action","warn","--no-step-log","true",
                    "--fcd-output",tmp/"fcd.xml","--fcd-output.attributes","id,x,y,z,angle,type,speed,lane,pos",
                    "--fcd-output.geo","false","--precision","6",
                    "--tripinfo-output",tmp/"tripinfo.xml","--tripinfo-output.write-unfinished","true",
                    "--summary-output",tmp/"summary.xml"],tmp,tmp/"sumo.log",360)
        return n.verify_smoke(tmp/"tripinfo.xml",tmp/"summary.xml",inventory)
    def smoke():
        p,r=stage(out,"smoke",{"network":sha(comp/"network.net.xml"),"route_intent":model.digest(routes),"sumo":tool_hash["sumo"]},build,smoke_build)
        inventory=read(p/"route_inventory.json")
        for row in inventory.values():n.require_legal_route(route_policy,row["class"],row["edges"])
        admission=read(p/"route_admission.json")
        need(admission["policy_sha256"]==model.digest(route_policy) and admission["admitted"]==len(inventory),"route admission receipt mismatch")
        d=n.verify_smoke(p/"tripinfo.xml",p/"summary.xml",inventory)
        d["route_admission"]=admission
        need(set(d["classes"])==set(c.CLASSES),"missing vehicle class in smoke");return p,d
    sm,_=check("native_smoke",smoke,detail=lambda x:x[1])
    def export_build(tmp):
        g=n.geometry_export(net,prep,data);m=n.mapping(net,data,prep)
        g["network_sha256"]=sha(comp/"network.net.xml");m["network_sha256"]=g["network_sha256"]
        save(tmp/"native_geometry.json",g);save(tmp/"source_mapping.json",m);save(tmp/"route_policy.json",route_policy);n.preview_svg(tmp/(map_key+"_native_preview.svg"),net,prep,map_key=map_key)
        return {"lanes":len(g["lanes"]),"junctions":len(g["junctions"]),"connections":len(g["connections"]),
                "mapping_edges":len(m["native_edges"]),"network_sha256":g["network_sha256"]}
    def exports():
        p,r=stage(out,"geometry",{"network":sha(comp/"network.net.xml"),"canonical":identity["canonical_sha256"]},build,export_build)
        return p,r["detail"]
    geo,_=check("geometry_mapping",exports,detail=lambda x:x[1])
    def reproducibility():
        files={p.relative_to(out).as_posix():sha(p) for folder in (src,imported,comp,sm,geo) for p in sorted(folder.rglob("*")) if p.is_file()}
        manifest={"schema_version":1,"revision":revision,"identity":identity,"map_key":map_key,
                  "network_sha256":sha(comp/"network.net.xml"),"geometry_sha256":sha(geo/"native_geometry.json"),"route_policy_sha256":sha(geo/"route_policy.json"),
                  "files":files,"scope":"native import and route admission; non-M01 structural clearance requires subsequent structure recovery; no surveyed geometry or complete R2 remap"}
        p=out/"manifest.json"
        if p.exists():need(sha(p)==model.digest(manifest),"native manifest differs")
        elif build:save(p,manifest)
        else:raise BlockedData("native manifest missing")
        index=setup/"Data/Manifests"/(revision+".json")
        if index.exists():need(sha(index)==sha(p),"native manifest index differs")
        elif build:save(index,manifest)
        else:raise BlockedData("native manifest index missing")
        # Read-only check of immutable B1 artifacts after native build.
        b1_inputs(setup,workspace)
        return {"revision":revision,"manifest":str(p),"sha256":sha(p),"files":len(files),
                "network_sha256":manifest["network_sha256"],"geometry_sha256":manifest["geometry_sha256"],
                "sumo_gui_config":str(sm/"probe.sumocfg"),"scope":"hash-verified immutable stages; Verify does not rescan or rebuild"}
    return check("reproducibility",reproducibility)
