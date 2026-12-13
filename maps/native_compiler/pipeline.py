"""Resumable, hash-bound M01 native build. Each stage publishes atomically."""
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

def b1_inputs(setup,workspace):
    folder=setup/"Data/Compiled"/B1_REV
    if not (folder/"manifest.json").is_file():raise BlockedData("B1 manifest missing: "+str(folder))
    need(sha(folder/"manifest.json")==B1_SHA,"accepted B1 manifest changed")
    manifest=read(folder/"manifest.json")
    expected={"raw_receipt.json"}|{k+"/"+f for k in ("m01","m02","m03","m04") for f in ("raw.json","canonical.json","migration.json")}
    need(manifest["revision"]==B1_REV and set(manifest["files"])==expected,"B1 manifest identity")
    for f,h in manifest["files"].items():need(sha(safe(folder,f))==h,"B1 artifact hash mismatch: "+f)
    p=setup/"Data/Manifests"/(B1_REV+".json");need(sha(p)==B1_SHA,"B1 index mismatch")
    for name,h in manifest["inputs"]["code_sha256"].items():
        need(sha(safe(workspace/"maps/canonical",name))==h,"B1 source code digest mismatch: "+name)
    for field,rel in (("region_config_sha256","config/maps/canonical_regions.json"),("schema_sha256","config/maps/canonical.schema.json")):
        need(sha(workspace/rel)==manifest["inputs"][field],"B1 config changed: "+rel)
    evidence=setup/"Evidence/S1/B1/20261213T070015698600Z/LATEST.json"
    if not evidence.is_file():raise BlockedData("accepted B1 Verify evidence missing: "+str(evidence))
    r=read(evidence);need(r["phase"]=="S1-B1" and r["status"]=="PASS" and r["mode"]=="Verify" and r["summary"]["PASS"]==17
                          and r["checks"]["verify_reproducibility"]["detail"]["sha256"]==B1_SHA,"B1 acceptance mismatch")
    return folder,manifest,{"revision":B1_REV,"manifest_sha256":B1_SHA,"files_verified":len(expected),
                            "source_sha256":manifest["source"]["sha256"],"pbf_rescan":False}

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
    """Immutable stage folders; do not trust an old output without receipt."""
    target=out/name; receipt=target/"receipt.json"
    if target.exists():
        need(receipt.is_file(),"stage exists without receipt: "+str(target))
        d=read(receipt);need(d["inputs"]==inputs and d["stage"]==name,"stage input changed: "+name)
        actual={p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file() and p!=receipt}
        need(actual==set(d["files"]),"stage inventory changed "+name)
        for f,h in d["files"].items():need(sha(safe(target,f))==h,"stage artifact changed: "+name+"/"+f)
        print("[REUSE]",name,flush=True);return target,d
    if not build:raise BlockedData("missing completed stage "+name+"; use -Mode All")
    tmp=out/(".work-"+name+"-"+uuid.uuid4().hex);tmp.mkdir(parents=True)
    try:
        detail=fn(tmp)
        files={p.relative_to(tmp).as_posix():sha(p) for p in sorted(tmp.rglob("*")) if p.is_file()}
        need(files,"empty stage "+name)
        d={"schema":1,"stage":name,"inputs":inputs,"files":files,"detail":detail}
        save(tmp/"receipt.json",d);tmp.rename(target)
        print("[STAGE PASS]",name,flush=True);return target,d
    except BaseException:
        # Preserve failed native logs for diagnosis but never use as cache.
        print("[INCOMPLETE STAGE]",tmp,flush=True);raise

def stage_hash(p):return sha(p/"receipt.json")

def tls_check(net):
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
    need(controlled>0,"no native controlled movement in M01")
    return {"programs":sum(map(len,programs.values())),"controlled_movements":controlled,"scope":"structural TLS validation and smoke; adaptive control later"}

def pipeline(workspace,setup,home,run,build,check):
    bfolder,bmanifest,bdetail=check("b1_artifacts",lambda:b1_inputs(setup,workspace),detail=lambda x:x[2])
    data=read(bfolder/"m01/canonical.json")
    need(data["map_key"]=="m01" and data["source_sha256"]==bmanifest["source"]["sha256"],"canonical map identity")
    model.validate(data)
    exe=binary(home,"netconvert");sumo=binary(home,"sumo")
    tool_hash={"netconvert":sha(exe),"sumo":sha(sumo)}
    import importlib.metadata as md
    identity={"schema":1,"map_key":"m01","b1_revision":B1_REV,"b1_manifest_sha256":B1_SHA,
              "canonical_sha256":sha(bfolder/"m01/canonical.json"),
              "compiler_sha256":{p.name:sha(p) for p in sorted((workspace/"maps/native_compiler").glob("*.py"))},
              "tools":tool_hash,"pyproj":md.version("pyproj")}
    revision="native-m01-"+model.digest(identity)[:20]
    out=setup/"Data/Compiled"/revision;out.mkdir(parents=True,exist_ok=True)
    save(run/"revision.json",{"revision":revision,"directory":str(out),"identity":identity})
    print("[REVISION]",revision,flush=True)
    def prep_build(tmp):
        prep=c.prepare(data);c.export_osm(data,prep,tmp/"roads.osm")
        ledger=c.ledger(prep);save(tmp/"source_ledger.json",ledger)
        return {"selected_ways":len(prep["selected"]),"excluded_ways":len(prep["selection"])-len(prep["selected"]),
                "staged_nodes":len(prep["nodes"]),"split_nodes":sum(len(x["native_candidate_nodes"])>1 for x in prep["grade_decisions"]),
                "grade_reviews":len(prep["grade_decisions"]),"structure":prep["structure"],"height_policy":prep["height_policy"],"fixed_deck_nodes":len(prep["deck_anchors"])}
    def preparation():
        p,r=stage(out,"source",identity,build,prep_build)
        ledger=read(p/"source_ledger.json");sel=set(ledger["selected_ids"])
        prep=ledger|{"selected":{w["id"]:w for w in data["ways"] if w["id"] in sel}}
        need(len(prep["selected"])==len(sel) and prep["structure"]["ready"],"source stage mismatch")
        return p,prep,r["detail"]
    src,prep,_=check("source_selection_grade",preparation,detail=lambda x:x[2])
    def compile_build(tmp):
        # Import traffic semantics first, then persist editable PlainXML.
        run_native([exe,"--osm-files",src/"roads.osm","--output-file",tmp/"import.net.xml",
                    "--plain-output-prefix",tmp/"roads","--plain-output.lanes","true",
                    "--osm.elevation","true","--osm.layer-elevation","0","--osm.skip-duplicates-check","true",
                    "--osm.lane-access","true","--osm.turn-lanes","true","--geometry.remove","false",
                    "--junctions.join","false","--no-turnarounds.except-deadend","true",
                    "--tls.guess","false","--tls.default-type","static","--output.street-names","true",
                    "--output.original-names","true","--precision","6"],tmp,tmp/"import.log",600)
        for ext in ("nod","edg","con"):need((tmp/f"roads.{ext}.xml").is_file(),"missing PlainXML "+ext)
        initial=n.read_net(tmp/"import.net.xml")
        correction=n.correct_plain(initial,prep,tmp)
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
        if (tmp/"roads.typ.xml").exists():args+=["--type-files",tmp/"roads.typ.xml"]
        run_native(args,tmp,tmp/"plain_compile.log",600)
        final=n.read_net(tmp/"network.net.xml")
        n.preview_svg(tmp/"m01_native_preview.svg",final,prep)
        detail=n.validate_corrected(initial,final,correction);detail["tls"]=tls_check(final)
        warnings=[]
        for name in ("import.log","plain_compile.log"):
            warnings.extend({"file":name,"message":l} for l in (tmp/name).read_text(encoding="utf-8",errors="replace").splitlines() if "warning" in l.lower())
        save(tmp/"native_warnings.json",warnings)
        detail["warning_count"]=len(warnings);return detail
    def compiled():
        p,r=stage(out,"compile",{"source_receipt":stage_hash(src),"tools":tool_hash},build,compile_build)
        net=n.read_net(p/"network.net.xml")
        d=n.validate_corrected(n.read_net(p/"import.net.xml"),net,read(p/"access_correction.json"));d["tls"]=tls_check(net)
        shutil.copyfile(p/"m01_native_preview.svg",run/"m01_native_preview.svg")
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
    def structures():
        d=n.structure_routes(net,prep,gs);save(run/"structure_routes.json",d)
        need(not d["missing"],"M01 structure route gaps "+str(d["missing"]))
        return d
    structure=check("m01_structure_routes",structures,detail=lambda d:{"roles":d["roles"],"ring_cycle_edges":len(d["ring_cycle"]),"probe_routes":len(d["routes"]),"ramp_ways_reviewed":len(d["ramp_transitions"]),"elevation_approaches":d["elevation_approaches"]})
    def grade():
        d=n.grade_geometry(net,prep);d["central_slope_conflicts"]=n.central_slopes(net,prep,[x["path"] for x in (structure or {}).get("elevation_approaches",{}).values()]);save(run/"grade_clearance.json",d)
        need(not d["central_slope_conflicts"],"M01 vertical step or steep structural slope "+str(d["central_slope_conflicts"][:8]))
        need(d["crossings"]>0,"no native separated crossing observed at M01")
        need(not d["violations"],"native structure clearance conflicts "+str(d["violations"][:8]))
        return {k:v for k,v in d.items() if k!="samples"}
    audit_ok.append(check("m01_clearance",grade) is not None)
    def portals():
        d=n.portal_routes(net,data,gs);save(run/"portal_routes.json",d)
        need(d["sample_paths"],"no connected distinct source portals")
        return d
    portal=check("portal_routes",portals,detail=lambda d:{"native_portal_edges":d["native_portal_edges"],"passenger_portal_edges":d["passenger_portal_edges"],"sample_paths":len(d["sample_paths"])})
    need(all(audit_ok) and structure is not None and portal is not None,"one or more independent native QA gates failed; see full evidence")
    routes=structure["routes"]+[{"class":"passenger","role":"portal","edges":x} for x in portal["sample_paths"][:2]]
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
        cfg=ET.Element("configuration");inp=ET.SubElement(cfg,"input")
        # Paths relative to this stage folder survive atomic rename.
        ET.SubElement(inp,"net-file",value="../compile/network.net.xml");ET.SubElement(inp,"route-files",value="probe.rou.xml")
        ET.ElementTree(cfg).write(tmp/"probe.sumocfg",encoding="utf-8",xml_declaration=True)
        run_native([sumo,"-c",tmp/"probe.sumocfg","--seed","101","--step-length","0.5","--end","1800",
                    "--time-to-teleport","300","--collision.action","warn","--no-step-log","true",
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
        save(tmp/"native_geometry.json",g);save(tmp/"source_mapping.json",m);save(tmp/"route_policy.json",route_policy);n.preview_svg(tmp/"m01_native_preview.svg",net,prep)
        return {"lanes":len(g["lanes"]),"junctions":len(g["junctions"]),"connections":len(g["connections"]),
                "mapping_edges":len(m["native_edges"]),"network_sha256":g["network_sha256"]}
    def exports():
        p,r=stage(out,"geometry",{"network":sha(comp/"network.net.xml"),"canonical":identity["canonical_sha256"]},build,export_build)
        return p,r["detail"]
    geo,_=check("geometry_mapping",exports,detail=lambda x:x[1])
    def reproducibility():
        files={p.relative_to(out).as_posix():sha(p) for folder in (src,comp,sm,geo) for p in sorted(folder.rglob("*")) if p.is_file()}
        manifest={"schema_version":1,"revision":revision,"identity":identity,"map_key":"m01",
                  "network_sha256":sha(comp/"network.net.xml"),"geometry_sha256":sha(geo/"native_geometry.json"),"route_policy_sha256":sha(geo/"route_policy.json"),
                  "files":files,"scope":"M01 native model and route admission policy; no surveyed geometry, scene or complete R2 remap; arbitrary native rerouting is not route-history compliant"}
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
