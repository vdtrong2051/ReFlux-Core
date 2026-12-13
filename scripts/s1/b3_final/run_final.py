"""B3 finalization over checksum-verified completed StructureRecovery stages."""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,os,shutil,sys,threading,traceback,unittest,zipfile
from pathlib import Path
KIT=Path(__file__).resolve().parent
OLD_RUN="20261213T160917970375Z"
REPORT_HASH="721d827f3b455e7ffc74919a18e1c080570ec799b28ecb2bac31a34f5a90065a"
IDENT_HASH="7b57ed931ef4280c10bba74e3a3628ebc14f88a0274f4be6b031d90416684ce6"
OLD_SCENE="scene-m01-8a063c954c0dabe42394"
SCENE_HASH="e40a26cbb2686a37ed14e89a0bed86d649195f277988e4f9d29987b92ec32a98"
NATIVE="native-m01-structure-9ed15d01ae5a47749c96"
MAN_HASH="46b546a4e789fa84245611a33b5daf81d53b63a219bb028c259aa2d02a26d242"
NET="8c269b36d747cfebaf7a24c8fce0ed7976c89d3d29af12f49339f3e71ce836db"
GEO="693c820f54792269799bb996ee2d6288663f30602bed549378846318d790faf6"
sys.dont_write_bytecode=True
def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def sha(p):
    with Path(p).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def read(p):return json.loads(Path(p).read_text(encoding="utf-8-sig"))
def save(p,d):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix(p.suffix+".tmp")
    tmp.write_text(json.dumps(d,indent=2,sort_keys=True,ensure_ascii=False)+"\n",encoding="utf8");tmp.replace(p)
def safe(root,rel):
    f=root/rel;need(f.resolve().is_relative_to(root.resolve()) and not f.is_symlink(),"unsafe artifact path");return f
def inventory(folder,manifest):
    for name,h in manifest["files"].items():need(sha(safe(folder,name))==h,"artifact changed: "+str(folder/name))
def verify_native_inventory(folder,manifest):
    # The manifest hash is pinned to the completed StructureRecovery candidate.
    # B2's artifact count is NOT the candidate's inventory.
    expected_fields={"revision":NATIVE,"network_sha256":NET,"geometry_sha256":GEO}
    for key,want in expected_fields.items():
        need(manifest.get(key)==want,"native identity "+key+": expected "+str(want)+", got "+str(manifest.get(key)))
    files=manifest.get("files")
    need(isinstance(files,dict) and bool(files),"native manifest inventory missing")
    required={"compile/network.net.xml","compile/grade_clearance.json","geometry/native_geometry.json",
              "geometry/source_mapping.json","geometry/route_policy.json","smoke/route_inventory.json",
              "smoke/tripinfo.xml","smoke/summary.xml","smoke/fcd.xml","smoke/tunnel_fcd.json"}
    need(required<=set(files),"native manifest missing required artifacts: "+str(sorted(required-set(files))))
    collected={}
    for stage_name in ("source","compile","geometry","smoke"):
        stage_dir=folder/stage_name;receipt=stage_dir/"receipt.json"
        key=stage_name+"/receipt.json"
        need(key in files and sha(safe(folder,key))==files[key],"native stage receipt changed: "+stage_name)
        d=read(receipt)
        need(d.get("stage")==stage_name and isinstance(d.get("files"),dict),"native stage receipt invalid: "+stage_name)
        actual={a.relative_to(stage_dir).as_posix() for a in stage_dir.rglob("*") if a.is_file() and a!=receipt}
        need(actual==set(d["files"]),"native stage inventory changed: "+stage_name+
             " missing="+str(sorted(set(d["files"])-actual))+" extra="+str(sorted(actual-set(d["files"]))))
        for name,h in d["files"].items():
            need(sha(safe(stage_dir,name))==h,"native stage artifact changed: "+stage_name+"/"+name)
            collected[stage_name+"/"+name]=h
        collected[key]=sha(receipt)
    need(collected==files,"native manifest/receipt inventory mismatch: missing="+str(sorted(set(files)-set(collected)))+
         " extra="+str(sorted(set(collected)-set(files)))+
         " changed="+str(sorted(k for k in set(files)&set(collected) if files[k]!=collected[k])))
    return len(collected)
def kit_check():
    rows=read(KIT/"KIT_HASHES.json")
    for name,h in rows.items():need(sha(safe(KIT,name))==h,"final kit checksum: "+name)
    return {"files":len(rows)}
def context(setup):
    kit_check()
    original=setup/"S1/StructureRecovery"
    need((original/"run_structure.py").is_file(),"existing StructureRecovery Fix01 required")
    # Pin exact prior kit source, not a guessed version or arbitrary module.
    for name,h in read(KIT/"PRIOR_KIT_HASHES.json").items():
        need(sha(safe(original,name))==h,"prior recovery kit changed: "+name)
    sys.path.insert(0,str(original))
    import run_structure as base
    base.check_kit();workspace,home,cfg=base.context(setup)
    return base,workspace,home,cfg

def baseline(setup,workspace,home):
    from maps.urban_scene import pipeline as scene
    from maps.native_compiler import native
    from maps.native_compiler.pipeline import stage,stage_hash,binary
    from maps.canonical import model
    prior=setup/"Evidence/S1/StructureRecovery"/OLD_RUN
    need(sha(prior/"LATEST.json")==REPORT_HASH and sha(prior/"scene/revision.json")==IDENT_HASH,"previous run evidence changed")
    d=read(prior/"LATEST.json");checks=d["checks"]
    need(d["summary"]=={"PASS":19,"FAIL":1} and [k for k,v in checks.items() if v["status"]!="PASS"]==["cesium_camera_qa"],"expected only camera QA failure")
    b1,_,_,_,_,_,_=scene.accepted(setup,workspace)
    nf=setup/"Data/Compiled"/NATIVE;nm=read(nf/"manifest.json")
    need(sha(nf/"manifest.json")==MAN_HASH and sha(setup/"Data/Manifests"/(NATIVE+".json"))==MAN_HASH,"native manifest changed")
    native_files=verify_native_inventory(nf,nm)
    print("[NATIVE CACHE VERIFIED]",NATIVE,native_files,"artifacts; no native rebuild",flush=True)
    need(sha(nf/"compile/network.net.xml")==NET and sha(nf/"geometry/native_geometry.json")==GEO,"native bytes changed")
    need(sha(binary(home,"sumo"))==nm["identity"]["tools"]["sumo"],"SUMO binary changed")
    routes=read(nf/"smoke/route_inventory.json");smoke=native.verify_smoke(nf/"smoke/tripinfo.xml",nf/"smoke/summary.xml",routes)
    need(len(routes)==33 and smoke["arrived"]==33 and smoke["collisions"]==0 and smoke["teleports"]==0,"actual SUMO results mismatch")
    tunnel=read(nf/"smoke/tunnel_fcd.json")
    need(len(tunnel["expected"])==5 and set(tunnel["expected"])==set(tunnel["samples"]) and all(tunnel["samples"].values()),"tunnel probe results missing")
    old=setup/"Data/Compiled"/OLD_SCENE;ident=read(prior/"scene/revision.json")["identity"]
    from importlib.metadata import version
    for name in ("numpy","pyproj","rasterio"):need(version(name)==ident[name],"shared dependency changed: "+name)
    need("scene-m01-"+model.digest(ident)[:20]==OLD_SCENE and ident["network_sha256"]==NET and ident["geometry_sha256"]==GEO,"old scene identity")
    need(sha(old/"scene.json")==SCENE_HASH,"old scene contract changed")
    def reuse(name,inputs):return stage(old,name,inputs,False,lambda _:None)[0]
    roads=reuse("roads",ident)
    terrain=reuse("terrain",{"road_receipt":stage_hash(roads),"dem":ident["terrain_sha256"]})
    env=reuse("environment",{"roads":stage_hash(roads),"terrain":stage_hash(terrain),"canonical":ident["canonical_sha256"]})
    rep=reuse("replay",{"network":NET,"policy":nm["route_policy_sha256"],"roads":stage_hash(roads),"sumo":nm["identity"]["tools"]["sumo"]})
    need(sha(rep/"fcd.xml")==sha(nf/"smoke/fcd.xml"),"base replay not real SUMO FCD")
    doc=read(old/"scene.json");expected=[]
    for folder in (roads,terrain,env):
        for row in read(folder/"tiles.json"):
            need(sha(safe(folder,row["path"]))==row["sha256"],"base tile changed")
            expected.append(row|{"path":folder.name+"/"+row["path"]})
    need(doc["native_revision"]==NATIVE and doc["network_sha256"]==NET and len(doc["cameras"])==52 and doc["tiles"]==expected and len(expected)==1944,"base scene contract")
    return {"b1":b1,"nf":nf,"nm":nm,"roads":roads,"terrain":terrain,"environment":env,"replay":rep,"doc":doc,
            "smoke":smoke,"native_files":native_files,"receipts":{a.name:stage_hash(a) for a in (roads,terrain,env,rep)},"lane_samples":checks["native_surface_mesh"]["detail"]["lane_samples"]}
def tests(base,run):
    suites=[unittest.TestLoader().discover(str(base.KIT/"tests"),pattern="test_*.py"),
            unittest.TestLoader().discover(str(KIT/"tests"),pattern="test_*.py")]
    with (run/"unit_tests.log").open("w",encoding="utf8") as f:
        result=unittest.TextTestRunner(stream=f,verbosity=2).run(unittest.TestSuite(suites))
    need(result.wasSuccessful() and result.testsRun>=83,"unit tests failed; inspect log")
    return {"tests":result.testsRun,"errors":len(result.errors),"failures":len(result.failures)}
def final_scene(setup,info,run,check):
    import finishing as f
    from maps.canonical import model
    from maps.native_compiler.pipeline import stage
    from maps.urban_scene import build,pipeline as scene
    ident={"schema":1,"kind":"render-only finishing","base_scene":OLD_SCENE,"base_scene_sha256":SCENE_HASH,
           "native_revision":NATIVE,"native_manifest_sha256":MAN_HASH,"network_sha256":NET,
           "base_receipts":info["receipts"],"finishing_sha256":sha(KIT/"finishing.py")}
    rev="scene-m01-final-"+model.digest(ident)[:20];out=setup/"Data/Compiled"/rev;out.mkdir(exist_ok=True)
    save(run/"revision.json",{"revision":rev,"identity":ident,"directory":str(out)})
    geo=read(info["nf"]/"geometry/native_geometry.json");canon=read(info["b1"]/"m01/canonical.json")
    ref=build.Reference(geo["native_location"]);grade=read(info["nf"]/"compile/grade_clearance.json")
    def road():
        target,r=stage(out,"roads",ident,True,lambda tmp:f.finish(geo,canon,ref,info["roads"],info["terrain"],info["environment"],info["replay"],grade,tmp))
        d=r["detail"];q=d["checks"]
        need(q["lane_samples"]==info["lane_samples"] and q["pose_samples"]==2312 and q["vehicles"]==33 and q["crossings"]==331 and q["coverage_gaps"]==0,"sample inventory")
        return target,d
    roads,rd=check("constrained_surface",road,lambda x:x[1]);save(run/"finishing_qa.json",rd)
    def copy(name):
        def fn(tmp):
            rows,c=f.copy_stage(info[name],tmp);return {"tiles":len(rows),"weld":c,"base_receipt":info["receipts"][name]}
        return stage(out,name,{"source":info["receipts"][name],"final":model.digest(ident)},True,fn)
    terrain,_=check("terrain_preserved",lambda:copy("terrain"),lambda x:x[1]["detail"])
    env,_=check("environment_preserved",lambda:copy("environment"),lambda x:x[1]["detail"])
    rep,_=check("replay_preserved",lambda:copy("replay"),lambda x:x[1]["detail"])
    for name in ("fcd.xml","replay.json","pose_qa.json","tripinfo.xml","summary.xml"):
        need(sha(rep/name)==sha(info["replay"]/name),"replay changed")
    def contract():
        rows=[]
        for folder in (roads,terrain,env):
            for row in read(folder/"tiles.json"):
                target=safe(folder,row["path"]);need(sha(target)==row["sha256"],"tile hash mismatch")
                scene.check_tile(target,row);rows.append(row|{"path":folder.name+"/"+row["path"]})
        need(len(rows)==len({r["path"] for r in rows}),"duplicate tile paths")
        doc=info["doc"]|{"revision":rev,"tiles":rows,"scope":"render-only finishing; native SUMO locked"}
        path=out/"scene.json"
        if path.exists():need(sha(path)==model.digest(doc),"scene contract differs")
        else:model.save(path,doc)
        files={a.relative_to(out).as_posix():sha(a) for folder in (roads,terrain,env,rep) for a in sorted(folder.rglob("*")) if a.is_file()}
        files["scene.json"]=sha(path)
        man={"schema_version":1,"revision":rev,"identity":ident,"native_revision":NATIVE,"network_sha256":NET,"geometry_sha256":GEO,
             "scene_sha256":files["scene.json"],"files":files,"scope":"finished candidate, visual approval separate"}
        for a in (out/"manifest.json",setup/"Data/Manifests"/(rev+".json")):
            if a.exists():need(sha(a)==model.digest(man),"manifest differs")
            else:model.save(a,man)
        return {"revision":rev,"sha256":sha(out/"manifest.json"),"scene_sha256":man["scene_sha256"],"network_sha256":NET,"files":len(files),
                "tiles":len(rows),"triangles":sum(r["triangles"] for r in rows)}
    return out,check("scene_contract",contract)
def camera_qa(workspace,folder,run):
    import finish_server
    from maps.native_compiler.pipeline import run_native
    front=workspace/"apps/urban-simulator/frontend";node=shutil.which("node")
    need(node and (front/"node_modules/playwright-core/package.json").is_file(),"existing playwright-core and node required")
    expected={c["id"] for c in read(folder/"scene.json")["cameras"]};attempts=[]
    for attempt in (1,2):
        dest=run/("camera_attempt_"+str(attempt));dest.mkdir()
        srv=finish_server.make_server(workspace,folder,KIT/"preview",log=dest/"server.log")
        t=threading.Thread(target=srv.serve_forever,daemon=True);t.start();error=None
        try:run_native([node,KIT/"qa-final.mjs",f"http://127.0.0.1:{srv.server_port}/",dest,front],front,dest/"browser.log",1800)
        except Exception as e:error=str(e)
        finally:srv.shutdown();srv.server_close();t.join(timeout=5)
        if error is None:
            d=read(dest/"browser_qa.json")
            need(d["status"]=="PASS" and {c["id"] for c in d["cameras"]}==expected and len(d["cameras"])==len(expected)
                 and {c["tier"] for c in d["poses"]}=={"ground","ring","flyover"} and len(d["poses"])==3 and not d["errors"] and not d["externalRequests"] and all(d["cameraInteraction"].values()),"camera QA inventory")
            images={p.name:sha(p) for p in dest.glob("*.png")}
            need(set(images)=={k+".png" for k in expected}|{"POSE_"+k+".png" for k in ("ground","ring","flyover")} and all((dest/n).stat().st_size>2000 for n in images),"missing QA images")
            attempts.append({"attempt":attempt,"status":"PASS"});save(run/"browser_attempts.json",attempts)
            return {"cameras":len(expected),"poses":3,"attempt":attempt,"directory":dest.name,"screenshot_sha256":images,
                    "report_sha256":sha(dest/"browser_qa.json"),"renderer_sha256":sha(KIT/"preview/viewer.js"),"qa_sha256":sha(KIT/"qa-final.mjs")}
        attempts.append({"attempt":attempt,"status":"FAIL","error":error});save(run/"browser_attempts.json",attempts)
        if attempt==2 or not any(s in error for s in ("ERR_CONNECTION_REFUSED","ERR_CONNECTION_RESET","ERR_CONNECTION_CLOSED","ERR_TIMED_OUT","Failed to fetch")):
            raise RuntimeError(error)
        print("[CAMERA RETRY] transport only; cached geometry retained",flush=True)
def verify_final(setup,detail):
    out=setup/"Data/Compiled"/detail["revision"];m=read(out/"manifest.json")
    need(sha(out/"manifest.json")==detail["sha256"] and sha(out/"scene.json")==detail["scene_sha256"] and m["network_sha256"]==NET and m["native_revision"]==NATIVE,"final manifest mismatch")
    need(sha(setup/"Data/Compiled"/NATIVE/"compile/network.net.xml")==NET,"native network changed")
    inventory(out,m);return out
def preview(setup,ev,workspace):
    import finish_server
    detail=read(ev/"CANDIDATE.json");out=verify_final(setup,detail)
    srv=finish_server.make_server(workspace,out,KIT/"preview",8773)
    print("[PREVIEW] http://127.0.0.1:8773/ — candidate; acceptance separate",flush=True)
    try:srv.serve_forever()
    except KeyboardInterrupt:pass
    finally:srv.server_close()
    return 0
def approve(setup,ev):
    d=read(ev/"TECHNICAL.json")
    need(d==read(ev/"LATEST.json") and d["status"]=="TECHNICAL_PASS_VISUAL_PENDING","technical acceptance not complete")
    verify_final(setup,d["checks"]["scene_contract"]["detail"])
    qa=d["checks"]["cesium_camera_qa"]["detail"];folder=Path(d["run_directory"])/qa["directory"]
    need(sha(KIT/"preview/viewer.js")==qa["renderer_sha256"] and sha(KIT/"qa-final.mjs")==qa["qa_sha256"],"renderer changed since QA")
    need(sha(folder/"browser_qa.json")==qa["report_sha256"],"browser report changed")
    for n,h in qa["screenshot_sha256"].items():need(sha(safe(folder,n))==h,"QA image changed")
    save(ev/"ACCEPTED.json",d|{"status":"PASS","visual_acceptance":True,"approved_utc":dt.datetime.now(dt.timezone.utc).isoformat(),"technical_sha256":sha(ev/"TECHNICAL.json")})
    print("[B3 LOCAL ACCEPTED]",ev/"ACCEPTED.json",flush=True);return 0
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--setup",type=Path,required=True);ap.add_argument("--mode",choices=("All","Preview","ApproveVisual"),default="All")
    args=ap.parse_args();setup=args.setup.resolve();ev=setup/"Evidence/S1/B3-Final";ev.mkdir(parents=True,exist_ok=True)
    state=KIT/".state";state.mkdir(exist_ok=True);lock=state/"running.lock"
    try:
        with lock.open("x",encoding="utf8") as f:f.write(str(os.getpid()))
    except FileExistsError:print("Runner already locked");return 2
    try:
        for phase in ("B1","B2","B3","B3-R","StructureRecovery"):
            need(not (setup/"S1"/phase/".state/running.lock").exists(),"another kit running: "+phase)
        if args.mode=="Preview":
            _,workspace,_,_=context(setup);return preview(setup,ev,workspace)
        if args.mode=="ApproveVisual":context(setup);return approve(setup,ev)
        now=dt.datetime.now(dt.timezone.utc);run=ev/now.strftime("%Y%m%dT%H%M%S%fZ");run.mkdir()
        checks={};result={"phase":"S1-B3-Final","started_utc":now.isoformat(),"run_directory":str(run),"checks":checks,"visual_acceptance":False}
        def check(name,fn,detail=lambda x:x):
            print("[CHECK]",name,flush=True)
            try:
                x=fn();checks[name]={"status":"PASS","detail":detail(x)};return x
            except Exception as e:checks[name]={"status":"FAIL","detail":str(e)};raise
        rc=1;error=None
        try:
            base,workspace,home,cfg=check("kit_integrity",lambda:context(setup),lambda _:{"prior_and_final_hashes_verified":True})
            before=check("workspace_before",lambda:base.workspace_snapshot(workspace,cfg))
            check("protected_before",lambda:base.protected(workspace))
            check("unit_regression",lambda:tests(base,run))
            info=check("native_and_scene_cache",lambda:baseline(setup,workspace,home),lambda x:{"native_revision":NATIVE,"network_sha256":NET,"smoke":x["smoke"],"base_scene":OLD_SCENE,"native_files":x["native_files"],"receipts":x["receipts"],"new_sumo_run":False})
            folder,detail=final_scene(setup,info,run,check)
            # A complete geometry candidate is previewable even if the subsequent
            # camera automation fails. That is NOT technical acceptance.
            save(ev/"CANDIDATE.json",detail)
            check("cesium_camera_qa",lambda:camera_qa(workspace,folder,run))
            def unchanged():
                native_files=verify_native_inventory(info["nf"],info["nm"])
                need(sha(info["nf"]/"manifest.json")==MAN_HASH and sha(setup/"Data/Manifests"/(NATIVE+".json"))==MAN_HASH,"native manifest changed during finishing")
                for name,h in info["receipts"].items():
                    need(sha(info[name]/"receipt.json")==h,"base receipt changed");inventory(info[name],read(info[name]/"receipt.json"))
                verify_final(setup,detail)
                return {"network_sha256":NET,"native_files":native_files,"new_sumo_run":False}
            check("immutable_native_and_manifest",unchanged)
            check("protected_after",lambda:base.protected(workspace))
            after=check("workspace_after",lambda:base.workspace_snapshot(workspace,cfg));need(before==after,"workspace changed")
            rc=0
        except Exception as e:
            error=str(e);traceback.print_exc();(run/"error.log").write_text(traceback.format_exc(),encoding="utf8")
        result.update(status="TECHNICAL_PASS_VISUAL_PENDING" if rc==0 else "FAIL",error=error,finished_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                      summary={k:sum(v["status"]==k for v in checks.values()) for k in ("PASS","FAIL")})
        save(run/"LATEST.json",result);save(ev/"LATEST.json",result)
        if rc==0:save(ev/"TECHNICAL.json",result)
        archive=ev/(run.name+".zip")
        with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=4,allowZip64=True) as z:
            for f in sorted(run.rglob("*")):
                if f.is_file():z.write(f,f.relative_to(run.parent).as_posix())
        print("[RESULT]",result["status"],result["summary"],flush=True);print("[EVIDENCE]",archive,flush=True)
        return rc
    finally:lock.unlink(missing_ok=True)
if __name__=="__main__":sys.exit(main())
