"""B3 scene pipeline pinned to accepted M01; render QA is separate from mesh cache."""
from __future__ import annotations
import hashlib,math,os,shutil,struct,threading,time,collections
from pathlib import Path
import numpy as np
from maps.canonical import model
from maps.native_compiler import native
from maps.native_compiler.pipeline import stage,stage_hash,run_native,b1_inputs,BlockedData
from . import mesh,build,replay,server,recovery,structure_scene

B2_REV="native-m01-827290faf5eaac335848"
B2_SHA="dbf55a3ca35d76355dd47040cfb028132ce60cce7be79caf24e1094fcbf4dbff"
NET_SHA="6b0f701ee5e918e4cb5e0c8604f45bb928046daa94b9210536dc48ac0cf681d7"
GEO_SHA="d0d46753a04ee81852a41e0bff86c13b40e8e99e99f8e2e6d344e707c27c0ebd"
POLICY_SHA="faa2f868d167625b362b7066fc77a430e8b40a0cf5300ab8f637867653640911"
GRADE_SHA="3cde9ed49db68096c4077eef2a148906ba86847bd62e30baa81026dcf202ad31"
STRUCT_SHA="6743edb9af9d2b501133f28f915b1d0ab49439445781eb60d3843f2211c35075"
GATES=("accepted_inputs","coordinate_reference","native_surface_mesh","structure_clearance","terrain_alignment",
       "urban_environment","asset_provenance","scene_contract","native_pose_replay","cesium_camera_qa","reproducibility")
need=mesh.require
read=model.load;save=model.save;sha=model.sha

def safe(root,name):
    p=root/name;need(p.resolve().is_relative_to(root.resolve()) and not p.is_symlink(),"unsafe artifact "+str(name));return p

def accepted(setup,workspace):
    b1,manifest1,detail=b1_inputs(setup,workspace)
    b2=setup/"Data/Compiled"/B2_REV;m=b2/"manifest.json"
    if not m.is_file():raise BlockedData("accepted B2 manifest missing")
    need(sha(m)==B2_SHA and sha(setup/"Data/Manifests"/(B2_REV+".json"))==B2_SHA,"B2 manifest changed")
    manifest=read(m);need(manifest["revision"]==B2_REV and manifest["network_sha256"]==NET_SHA and manifest["geometry_sha256"]==GEO_SHA and len(manifest["files"])==32,"B2 identity mismatch")
    for n,h in manifest["files"].items():need(sha(safe(b2,n))==h,"B2 artifact changed "+n)
    for n,h in manifest["identity"]["compiler_sha256"].items():need(sha(safe(workspace/"maps/native_compiler",n))==h,"B2 compiler changed "+n)
    need(sha(b2/"compile/network.net.xml")==NET_SHA and sha(b2/"geometry/native_geometry.json")==GEO_SHA,"B2 network or geometry hash mismatch")
    accepted_file=setup/"Evidence/S1/B2/ACCEPTED.json"
    if not accepted_file.is_file():raise BlockedData("B2 ACCEPTED.json missing")
    r=read(accepted_file);need(r["status"]=="PASS" and r["summary"]["PASS"]==19 and r["checks"]["reproducibility"]["detail"]["sha256"]==B2_SHA,"B2 acceptance mismatch")
    evidence=setup/"Evidence/S1/B2/20261213T090359878082Z/native"
    for name,h in (("grade_clearance.json",GRADE_SHA),("structure_routes.json",STRUCT_SHA),("route_policy.json",POLICY_SHA)):
        need(sha(evidence/name)==h,"B2 accepted evidence changed "+name)
    policy=read(evidence/"route_policy.json")
    need(policy["network_sha256"]==NET_SHA and model.digest(policy)==POLICY_SHA,"B2 policy identity")
    inv=read(b2/"smoke/route_inventory.json")
    for route in inv.values():native.require_legal_route(policy,route["class"],route["edges"])
    need(len(inv)==19,"B2 probe inventory")
    dem=[]
    for tile in manifest1["terrain"]:
        p=setup/"Data/Sources/Terrain/Copernicus-GLO30"/(tile["name"]+".tif")
        if not p.is_file():raise BlockedData("B1 terrain missing "+str(p))
        need(sha(p)==tile["sha256"],"B1 terrain checksum mismatch")
        dem.append(p)
    return b1,b2,manifest1,manifest,evidence,dem,{"b1":detail,"b2_revision":B2_REV,"b2_manifest_sha256":B2_SHA,"b2_files_verified":32,
        "network_sha256":NET_SHA,"geometry_sha256":GEO_SHA,"admitted_probe_routes":len(inv),"terrain_tiles":len(dem)}

def assets(workspace):
    front=workspace/"apps/urban-simulator/frontend";root=front/"public/assets"
    table={
     "visual_v2/tree.glb":"523116f74ffbcae9a40690fad988f5d72ba683284f19a89a8c379d290eadc337",
     "visual_v2/bus.glb":"68e48d3d9a555033a0713ee2ce024ab55f66ddb88c672f7e56f84732c05a980e",
     "visual_v2/truck.glb":"2c6204ddbfd19dcc358622ded1405c4e575bd6725f252318055e2c183ebc9e2c",
     "visual_v2/scooter.glb":"ea7ccb1804ce41b3703e76da7df9774f2276e5c4fcd5148af5303562bad9612c",
     "visual_v3/streetlamp.glb":"6187c15c04bc8d4883bd1a27a1d9789d98aa7c2599531dca77b9b58e7bf3d61f"}
    rows={}
    for name,h in table.items():
        p=root/name;need(p.is_file() and sha(p)==h,"asset hash mismatch "+name)
        license=root/name.split("/")[0]/"SOURCES.md";need("CC0" in license.read_text(encoding="utf-8-sig"),"asset license missing")
        rows[name]={"sha256":h,"license":"CC0-1.0 per repository source receipt","receipt":str(license.relative_to(root))}
    license=root/"car-kit/License.txt"
    need("Creative Commons Zero" in license.read_text(encoding="utf-8-sig"),"Kenney license missing")
    for name in ("sedan.glb", "suv.glb"):
        car = "car-kit/Models/GLB format/" + name
        rows[car] = {"sha256":sha(root/car),"license":"CC0-1.0","receipt":"car-kit/License.txt"}
    need((root/"car-kit/Models/GLB format/Textures/colormap.png").is_file(),"Kenney texture missing")
    rows["car-kit/Models/GLB format/Textures/colormap.png"]={"sha256":sha(root/"car-kit/Models/GLB format/Textures/colormap.png"),"license":"CC0-1.0","receipt":"car-kit/License.txt"}
    return rows

def check_tile(path,row):
    with path.open("rb") as f:
        head=f.read(8);need(len(head)==8,"truncated tile")
        n,i=struct.unpack("<II",head);need(n>0 and i%3==0 and i//3==row["triangles"] and path.stat().st_size==8+n*12+i*4,"tile binary mismatch")
        p=np.fromfile(f,dtype="<f4",count=n*3)
        ids=np.fromfile(f,dtype="<u4",count=i)
    need(len(p)==n*3 and len(ids)==i and np.isfinite(p).all() and int(ids.max())<n,"invalid tile geometry")
    need(row["radius"]>0 and all(math.isfinite(x) for x in row["origin"]),"tile georeference")
    return n,i

def clearance(road_file,evidence,tmp=None):
    idx=build.load_index(road_file);d=read(evidence/"grade_clearance.json");checks=[]
    for row in d["samples"]:
        x,y=row["xy"];expected=sorted(row["z"])
        actual=idx.heights(x,y)
        # Report only surfaces at their expected grade: no nearest-road reassignment.
        found=[min(actual,key=lambda z:abs(z-target)) if actual else None for target in expected]
        need(all(a is not None and abs(a-b)<=.25 for a,b in zip(found,expected)),"mesh missing separated surface "+str(row))
        gap=found[1]-found[0]-.55
        need(gap>=3.6,"mesh deck clearance below model clearance "+str(row))
        checks.append({"edges":row["edges"],"xy":row["xy"],"surface_z":found,"modeled_clearance_below_deck_m":gap})
    need(len(checks)==len(d["samples"]) and checks,"candidate crossing sample inventory")
    return {"samples":checks,"crossings":len(checks),"min_clearance_below_deck_m":min(x["modeled_clearance_below_deck_m"] for x in checks),
            "scope":"all revalidated native crossing samples; model bridge deck 0.55m; no surveyed clearance"}

def cameras(ref,geometry,canonical,environment,evidence):
    from maps.canonical.model import m01_structure_evidence
    focus=m01_structure_evidence(canonical)["focus_lon_lat"]
    x,y=ref.xy(*focus);cx,cy=(ref.bounds[0]+ref.bounds[2])/2,(ref.bounds[1]+ref.bounds[3])/2
    def row(id,label,p,range,pitch,heading,overview=False):
        return {"id":id,"label":label,"focus":ref.geographic(p),"range":range,"pitch":pitch,"heading":heading,"overview":overview}
    edge={l["edge"]:l for l in geometry["lanes"] if not l["internal"]}
    def point(e,default):
        l=edge.get(e)
        if not l:return default
        p=l["shape_xyz_m"];return p[len(p)//2]
    features=read(environment/"features.json")
    def feature(kind,fallback):
        rows=[r for r in features if r["kind"]==kind]
        if not rows:return fallback
        if kind=="buildings":
            bins=collections.defaultdict(list)
            for r in rows:
                a,b=ref.xy(*r["focus"][:2]);bins[(math.floor(a/180),math.floor(b/180))].append((a,b,r))
            best=max(bins.values(),key=lambda q:(len(q),-math.dist((q[0][0],q[0][1]),(x,y))))
            p0=min(best,key=lambda q:math.dist(q[:2],(sum(z[0] for z in best)/len(best),sum(z[1] for z in best)/len(best))))[2]["focus"]
            return (*ref.xy(*p0[:2]),p0[2])
        p=min(rows,key=lambda r:math.dist(ref.xy(*r["focus"][:2]),(x,y)))["focus"]
        return (*ref.xy(*p[:2]),p[2])
    junction=next((j["xyz_m"] for j in geometry["junctions"] if j["type"]=="traffic_light" and 450<math.dist(j["xyz_m"][:2],(x,y))<1100),(x+450,y,0))
    ground_sample=min((r for r in read(evidence/"grade_clearance.json")["samples"] if 0 in r["layers"] and max(r["layers"])>0),
                      key=lambda r:math.dist(r["xy"],(x,y)))
    # Ground-level camera on the lower source edge, looking along the lane
    # towards the crossing. The eye is on the lower level rather than an
    # arbitrary orbit point above the deck.
    gx,gy=ground_sample["xy"]
    low_edge=ground_sample["edges"][ground_sample["layers"].index(0)]
    lower=edge.get(low_edge)
    cam04=row("CAM04","Mặt đất dưới cầu",(gx,gy,1.4),25,-3,0)
    if lower:
        pts=lower["shape_xyz_m"]
        candidates=[]
        for a,b in zip(pts,pts[1:]):
            dx,dy=b[0]-a[0],b[1]-a[1];den=dx*dx+dy*dy
            if den<1e-8:continue
            u=max(0.,min(1.,((gx-a[0])*dx+(gy-a[1])*dy)/den))
            q=build.mix(a,b,u);candidates.append((math.dist(q[:2],(gx,gy)),a,b,u))
        if candidates:
            _,a,b,u=min(candidates,key=lambda q:q[0])
            length=math.dist(a[:2],b[:2])
            # Place the eye upstream if possible, otherwise downstream and
            # look back. Preserve the source lane elevation.
            v=max(0.,u-12/length)
            if (u-v)*length<3:v=min(1.,u+12/length)
            eye=build.mix(a,b,v);hd=math.degrees(math.atan2(gx-eye[0],gy-eye[1]))%360
            cam04.update(eye=ref.geographic((eye[0],eye[1],eye[2]+1.5)),heading=hd,pitch=-2,range=100)
    core=[
      row("CAM01","Toàn cảnh M01",(cx,cy,0),15500,-89,0,True),
      row("CAM02","Ngã ba Huế — từ trên",(x,y,3),620,-85,0),
      row("CAM03","Ngã ba Huế — ba tầng",(x,y,5),390,-35,42),
      cam04,
      row("CAM05","Vòng xuyến",point("1281158251",(x,y,6.5)),125,-27,90),
      row("CAM06","Cầu vượt",point("583538126",(x,y,13)),170,-25,135),
      row("CAM07","Đường dẫn",point("583538129",(x,y,3)),125,-40,70),
      row("CAM08","Nút giao thông thường",junction,155,-55,45),
      row("CAM09","Cụm dân cư theo footprint nguồn",feature("buildings",(x+300,y,0)),300,-48,35),
      row("CAM10","Mặt nước / địa hình",feature("water",(x+300,y+400,0)),380,-50,30)]
    reg=geometry["structure_registry"]
    lane_by_id={l["id"]:l for l in geometry["lanes"]}
    for i,r in enumerate(reg["rings"],1):
        p=r["polygon"];cx=sum(v[0] for v in p)/len(p);cy=sum(v[1] for v in p)/len(p);z=sum(r["z_range"])/2
        extent=max(math.dist(v[:2],(cx,cy)) for v in p)
        core.append(row(f"RB{i:02d}",r["id"],(cx,cy,z),max(85,extent*4),-70,25))
    for i,(wid,ids) in enumerate(sorted(reg["tunnels"].items()),1):
        l=lane_by_id[ids[0]];p=l["shape_xyz_m"]
        # Top/oblique portal inspection, not a camera buried inside terrain.
        v=min(p,key=lambda v:abs(v[2]+3.0))
        core.append(row(f"TN{i:02d}","Hầm "+wid,(v[0],v[1],-1),125,-35,40))
    # Representative corrected grade crossings, one per source way pair,
    # in addition to the original Ngã ba Huế cameras.
    seen=set()
    for sample in read(evidence/"grade_clearance.json")["samples"]:
        if sample.get("old_gap",99)>=4.15:continue
        key=tuple(sorted(sample["ways"]))
        if key in seen:continue
        seen.add(key);a,b=sample["xy"];z=max(sample["z"])
        core.append(row(f"GC{len(seen):02d}","Giao cắt "+"/".join(key),(a,b,z),160,-40,35))
    return core

def pipeline(workspace,setup,home,run,allow_build,check,native_input=None,rejected_scene=None,qa_script=None):
    need(native_input is not None and rejected_scene is not None and qa_script is not None,
         "structure recovery requires explicit immutable native candidate")
    b1,b2,man1,man2,evidence,dem,detail=check("accepted_inputs",lambda:native_input,detail=lambda x:x[-1])
    B2_REV=man2["revision"];B2_SHA=sha(b2/"manifest.json")
    NET_SHA=man2["network_sha256"];GEO_SHA=man2["geometry_sha256"];POLICY_SHA=man2["route_policy_sha256"]
    old=rejected_scene;probe_count=len(read(b2/"smoke/route_inventory.json"))
    geo=read(b2/"geometry/native_geometry.json");canon=read(b1/"m01/canonical.json")
    need(geo["network_sha256"]==NET_SHA and geo["map_key"]=="m01" and geo["structure_registry"]["rings"],"candidate geometry identity")
    ref=build.Reference(geo["native_location"])
    check("coordinate_reference",ref.check)
    recovery.audit_native(geo,canon,ref,run)
    import importlib.metadata as md
    identity={"schema":2,"recovery_of":sha(old/"manifest.json"),"b2_revision":B2_REV,"b2_manifest_sha256":B2_SHA,"network_sha256":NET_SHA,"geometry_sha256":GEO_SHA,
        "canonical_sha256":sha(b1/"m01/canonical.json"),"terrain_sha256":[sha(p) for p in dem],
        "builder_sha256":{p.name:sha(p) for p in sorted(Path(__file__).parent.glob("*.py")) if p.name in ("build.py","mesh.py","replay.py","pipeline.py","surface.py","recovery.py","structure_scene.py")},
        "pyproj":md.version("pyproj"),"rasterio":md.version("rasterio"),"numpy":md.version("numpy")}
    revision="scene-m01-"+model.digest(identity)[:20];out=setup/"Data/Compiled"/revision;out.mkdir(parents=True,exist_ok=True)
    save(run/"revision.json",{"revision":revision,"directory":str(out),"identity":identity})
    print("[REVISION]",revision,flush=True)
    def road_stage():
        p,r=stage(out,"roads",identity,allow_build,lambda tmp:build.build_roads(geo,ref,tmp));d=r["detail"]
        need(d["lane_surfaces"]==len(geo["lanes"]) and not d["lane_issues"],"lane mesh incomplete")
        return p,d
    roads,_=check("native_surface_mesh",road_stage,detail=lambda x:x[1])
    recovery.compare(geo,canon,ref,old/"roads",roads,run)
    def crossing_check():
        d=clearance(roads/"road_triangles.npy",evidence);save(run/"structure_clearance.json",d)
        return {k:v for k,v in d.items() if k!="samples"}
    check("structure_clearance",crossing_check)
    def terrain_stage():
        p,r=stage(out,"terrain",{"road_receipt":stage_hash(roads),"dem":identity["terrain_sha256"]},allow_build,
                  lambda tmp:build.build_terrain(ref,dem,roads/"road_triangles.npy",tmp,roads/"tunnel_roof_triangles.npy"))
        t=build.Terrain.load(p/"terrain.npz");arr=np.load(roads/"road_triangles.npy",mmap_mode="r")
        # Every sampled low road vertex must remain above the terrain.
        tested=0;bad=[];max_intrusion=-1e9;roof=build.load_index(roads/"tunnel_roof_triangles.npy");buried=0
        for start in range(0,len(arr),20000):
            a=np.asarray(arr[start:start+20000]).reshape(-1,3);a=a[a[:,2]<=2.8]
            if not len(a):continue
            deep=np.flatnonzero(a[:,2]<=structure_scene.FLOOR_LIMIT+1e-6)
            keep=np.ones(len(a),dtype=bool)
            for k in deep:
                if structure_scene.roof_covers(roof,a[k]):keep[k]=False;buried+=1
            a=a[keep]
            if not len(a):continue
            i=np.clip((a[:,0]-t.x0)/t.step,0,t.z.shape[1]-1.00001);j=np.clip((a[:,1]-t.y0)/t.step,0,t.z.shape[0]-1.00001)
            u=i.astype(int);v=j.astype(int);f=i-u;g=j-v
            A,B,C,D=t.z[v,u],t.z[v,u+1],t.z[v+1,u+1],t.z[v+1,u]
            h=np.where(f>=g,A+(B-A)*f+(C-B)*g,A+(C-D)*f+(D-A)*g)
            delta=h-a[:,2];max_intrusion=max(max_intrusion,float(delta.max()));tested+=len(a)
            if (delta>-.05).any():bad.extend(a[delta>-.05][:5].tolist())
        need(tested and not bad,"terrain intrudes low road vertices "+str(bad[:10]))
        return p,r["detail"]|{"road_vertices_tested":tested,"max_terrain_minus_road_m":max_intrusion,"covered_tunnel_vertices":buried}
    terrain,_=check("terrain_alignment",terrain_stage,detail=lambda x:x[1])
    def env_stage():
        p,r=stage(out,"environment",{"roads":stage_hash(roads),"terrain":stage_hash(terrain),"canonical":identity["canonical_sha256"]},allow_build,
                  lambda tmp:build.build_environment(canon,ref,roads/"road_triangles.npy",terrain/"terrain.npz",tmp,roads/"signal_heads.json"))
        return p,r["detail"]
    env,_=check("urban_environment",env_stage,detail=lambda x:x[1])
    ar=check("asset_provenance",lambda:assets(workspace))
    def scene_contract():
        rows=[]
        for folder in (roads,terrain,env):
            for t in read(folder/"tiles.json"):
                path=safe(folder,t["path"]);need(sha(path)==t["sha256"],"tile hash changed")
                check_tile(path,t);rows.append(t|{"path":folder.name+"/"+t["path"]})
        need(len(rows)==len({r["path"] for r in rows}),"duplicate tile path")
        layers=sorted({r["layer"] for r in rows})
        need({"roads","junctions","markings","structures","terrain","buildings","overview_roads","overview_terrain"}<=set(layers),"missing mandatory scene layer")
        doc={"schema_version":1,"revision":revision,"map_key":"m01","network_sha256":NET_SHA,"geometry_sha256":GEO_SHA,
             "native_revision":B2_REV,"native_location":geo["native_location"],"tiles":rows,
             "cameras":cameras(ref,geo,canon,env,evidence),"asset_provenance":ar,
             "attribution":["© OpenStreetMap contributors (ODbL 1.0)","Copernicus DEM GLO-30 (DSM), European Union / ESA / Airbus","Kenney and Visual V2/V3 source receipts"],
             "scope":"reconstructed native surface and verified recorded SUMO pose; visual approval pending"}
        target=out/"scene.json"
        if target.exists():need(sha(target)==model.digest(doc),"immutable scene contract changed")
        elif allow_build:save(target,doc)
        else:raise BlockedData("scene contract missing")
        return {"tiles":len(rows),"triangles":sum(r["triangles"] for r in rows),"layers":layers,"camera_presets":len(doc["cameras"]),"scene_sha256":sha(target)}
    check("scene_contract",scene_contract)
    def replay_stage():
        exe=home/"bin"/("sumo.exe" if os.name=="nt" else "sumo")
        need(sha(exe)==man2["identity"]["tools"]["sumo"],"SUMO binary changed since B2")
        p,r=stage(out,"replay",{"network":NET_SHA,"policy":POLICY_SHA,"roads":stage_hash(roads),
                       "sumo":man2["identity"]["tools"]["sumo"]},allow_build,
                  lambda tmp:replay.record(b2,home,ref,roads/"road_triangles.npy",tmp,b2/"smoke"))
        d=r["detail"];need(d["vehicles"]==probe_count and all(d["tier_counts"].get(k,0)>0 for k in ("ground","ring","flyover")) and not d["off_surface_examples"],"incomplete pose evidence")
        return p,{k:v for k,v in d.items() if k not in ("tier_examples","off_surface_examples")}
    rep,_=check("native_pose_replay",replay_stage,detail=lambda x:x[1])
    def browser():
        front=workspace/"apps/urban-simulator/frontend";qa=qa_script
        node=shutil.which("node")
        if not node or not (front/"node_modules/playwright-core/package.json").is_file():
            raise BlockedData("Existing frontend node_modules/playwright-core missing; npm ci from existing lock/cache required")
        dest=run/"camera_qa";dest.mkdir(exist_ok=True)
        try:srv=server.make_server(workspace,out)
        except FileNotFoundError as e:raise BlockedData(str(e))
        thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
        try:run_native([node,qa,f"http://127.0.0.1:{srv.server_port}/",dest,front],front,run/"browser.log",1800)
        finally:srv.shutdown();srv.server_close();thread.join(timeout=5)
        d=read(dest/"browser_qa.json")
        camera_count=len(read(out/"scene.json")["cameras"])
        need(d["status"]=="PASS" and len(d["cameras"])==camera_count and len(d["poses"])==3 and not d["errors"] and not d["externalRequests"],"incomplete browser QA")
        images={p.name:sha(p) for p in sorted(dest.glob("*.png"))}
        need(len(images)==camera_count+3 and all((dest/n).stat().st_size>2000 for n in images),"missing screenshots")
        return {"cameras":len(d["cameras"]),"poses":len(d["poses"]),"screenshot_sha256":images,
                "report_sha256":sha(dest/"browser_qa.json"),"camera_interaction":d["cameraInteraction"],
                "max_ecef_error_m":max(p["max_ecef_error_m"] for p in d["poses"]),
                "max_tiles":max(p["tiles"] for p in d["cameras"]),"scope":"actual local Cesium WebGL screenshot and pose checks; visual review still required"}
    browser_result=check("cesium_camera_qa",browser)
    def reproducibility():
        files={p.relative_to(out).as_posix():sha(p) for folder in (roads,terrain,env,rep) for p in sorted(folder.rglob("*")) if p.is_file()}
        files["scene.json"]=sha(out/"scene.json")
        doc={"schema_version":1,"revision":revision,"identity":identity,"native_revision":B2_REV,
             "network_sha256":NET_SHA,"geometry_sha256":GEO_SHA,"scene_sha256":files["scene.json"],"files":files,
             "scope":"structure recovery scene bound to separately verified native candidate; accepted B2 unchanged"}
        manifest=out/"manifest.json";index=setup/"Data/Manifests"/(revision+".json")
        for p in (manifest,index):
            if p.exists():need(sha(p)==model.digest(doc),"scene manifest differs")
            elif allow_build:save(p,doc)
            else:raise BlockedData("scene manifest missing")
        # Native input, prior accepted B2 and B1 remain immutable.
        accepted(setup,workspace)
        for name,h in man2["files"].items():need(sha(safe(b2,name))==h,"candidate native artifact changed "+name)
        return {"revision":revision,"manifest":str(manifest),"sha256":sha(manifest),"files":len(files),
                "scene_sha256":doc["scene_sha256"],"network_sha256":NET_SHA,
                "preview_url":"http://127.0.0.1:8773/","camera_evidence":str(run/"camera_qa")}
    return check("reproducibility",reproducibility)
