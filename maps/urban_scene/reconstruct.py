"""Revision-bound, render-only scene reconstruction. Native files are read-only."""
from __future__ import annotations
import importlib.metadata
import json
import math
import shutil
import threading
from pathlib import Path
import numpy as np
from maps.canonical import model
from maps.native_compiler.pipeline import stage,stage_hash,binary,run_native
from maps.urban_scene import build,mesh as m,pipeline as legacy,replay,structure_scene,preview_server
from maps.geometry import finishing as f,junctions
from maps.geometry.corridor import CorridorReconstruction,lane_audit
from maps.registry import resolve_path

def need(ok,msg):
    if not ok:raise ValueError(msg)
def verified_manifest(setup,folder,expected_hash):
    path=folder/"manifest.json"
    need(model.sha(path)==expected_hash,"manifest checksum mismatch: "+str(path))
    d=model.load(path)
    need(d["revision"]==folder.name,"manifest directory identity")
    need(model.sha(setup/"Data/Manifests"/(folder.name+".json"))==expected_hash,"manifest index mismatch")
    for name,h in d["files"].items():
        need(model.sha(resolve_path(folder,name))==h,"artifact changed: "+name)
    return d

def compact(folder):
    rows=model.load(folder/"tiles.json");totals={}
    for row in rows:
        if row["layer"] in ("structures","buildings"):continue
        p=resolve_path(folder,row["path"]);temp=p.with_suffix(".compact")
        new,stats=f.compact_tile(p,temp,row)
        temp.replace(p);row.update(new)
        for key,value in stats.items():totals[key]=totals.get(key,0)+value
    model.save(folder/"tiles.json",rows)
    return totals

def terrain_check(roads,terrain):
    t=build.Terrain.load(terrain/"terrain.npz")
    arr=np.load(roads/"road_triangles.npy",mmap_mode="r",allow_pickle=False)
    roof=build.load_index(roads/"tunnel_roof_triangles.npy")
    tested=buried=0;max_intrusion=-1e9;bad=[]
    for start in range(0,len(arr),20000):
        a=np.asarray(arr[start:start+20000]).reshape(-1,3);a=a[a[:,2]<=2.8]
        if not len(a):continue
        deep=np.flatnonzero(a[:,2]<=structure_scene.FLOOR_LIMIT+1e-6)
        keep=np.ones(len(a),dtype=bool)
        for k in deep:
            if structure_scene.roof_covers(roof,a[k]):keep[k]=False;buried+=1
        a=a[keep]
        if not len(a):continue
        i=np.clip((a[:,0]-t.x0)/t.step,0,t.z.shape[1]-1.00001)
        j=np.clip((a[:,1]-t.y0)/t.step,0,t.z.shape[0]-1.00001)
        u=i.astype(int);v=j.astype(int);p=i-u;q=j-v
        A,B,C,D=t.z[v,u],t.z[v,u+1],t.z[v+1,u+1],t.z[v+1,u]
        h=np.where(p>=q,A+(B-A)*p+(C-B)*q,A+(C-D)*p+(D-A)*q)
        delta=h-a[:,2];max_intrusion=max(max_intrusion,float(delta.max()));tested+=len(a)
        if (delta>-.05).any() and len(bad)<20:bad.extend(a[delta>-.05][:5].tolist())
    need(tested and not bad,"terrain intrudes low road vertices "+str(bad[:10]))
    return {"road_vertices_tested":tested,"max_terrain_minus_road_m":max_intrusion,"covered_tunnel_vertices":buried}

def deep_island_check(geo,new_index,base_roads=None):
    """Independent island samples, excluding the real lane corridor.
    For a revision with a baseline, protect its genuinely empty deep core.
    """
    if base_roads is None:return {"status":"not_applicable_without_prior_scene"}
    baseline=f.Index(np.load(base_roads/"road_triangles.npy",mmap_mode="r",allow_pickle=False))
    rows=[];total=0;bad=[]
    widths={}
    for lane in geo["lanes"]:
        if lane["internal"]:continue
        for way in lane.get("source_way_ids",()):
            widths[way]=max(widths.get(way,0),float(lane["width_m"]))
    for ring in geo["structure_registry"]["rings"]:
        p=ring["polygon"];lo,hi=ring["z_range"];x,y,u,v=m.bbox(p)
        tris=m.polygon_tris([p],(lo+hi)/2);protected=0
        # Exclude the boundary zone; legitimate changes at carriageway
        # edges are permitted but the deep empty island cannot be paved.
        segs=[(a,b,0.) for a,b in zip(p,p[1:]+p[:1])]
        boundary=max(2.,max((widths.get(w,0.) for w in ring["ways"]),default=0.)+.75)
        for i in range(1,16):
            for j in range(1,16):
                q=(x+(u-x)*i/16,y+(v-y)*j/16,0.)
                if not any(m.within_xy(q,t) for t in tris):continue
                if min(junctions.near_segment(q,a,b,w) for a,b,w in segs)<boundary:continue
                if any(lo-.35<=z<=hi+.35 for z in baseline.heights(*q[:2])):continue
                protected+=1
                if any(lo-.35<=z<=hi+.35 for z in new_index.heights(*q[:2])):
                    bad.append({"ring":ring["id"],"xy":q[:2]})
        total+=protected;rows.append({"id":ring["id"],"protected_samples":protected})
    need(not bad,"prior deep island core paved: "+str(bad[:10]))
    return {"rings":rows,"protected_samples":total,"newly_paved_samples":len(bad)}

def cameras(ref,geo,base_doc,reconstruction):
    if base_doc is not None:rows=list(base_doc["cameras"])
    else:
        x,y,u,v=ref.bounds;mid=((x+u)/2,(y+v)/2,0.)
        focus=next((j["xyz_m"] for j in geo["junctions"] if j["type"]=="traffic_light"),mid)
        def row(id,label,p,d,pitch):
            return {"id":id,"label":label,"focus":ref.geographic(p),"range":d,"pitch":pitch,"heading":25,"overview":id=="CAM01"}
        rows=[row("CAM01","Map overview",mid,max(u-x,v-y)*1.5,-89),
              row("CAM02","Traffic intersection",focus,220,-60),
              row("CAM03","Road level",focus,100,-30)]
    ids={r["id"] for r in rows};chosen=[]
    if base_doc is None:
        reg=geo["structure_registry"];byid={l["id"]:l for l in geo["lanes"]}
        for i,ring in enumerate(reg["rings"],1):
            p=ring["polygon"];focus=tuple(sum(q[k] for q in p)/len(p) for k in range(3))
            x,y,u,v=m.bbox(p)
            rows.append(row(f"RB{i:02d}","Roundabout "+ring["id"],focus,max(80,3*max(u-x,v-y)),-78))
        for kind,pre in (("bridges","BR"),("tunnels","TN")):
            for i,(way,ls) in enumerate(sorted(reg[kind].items()),1):
                candidates=[byid[l] for l in ls if l in byid]
                if candidates:
                    lane=max(candidates,key=lambda l:l["length_m"])
                    p=lane["shape_xyz_m"][len(lane["shape_xyz_m"])//2]
                    rows.append(row(f"{pre}{i:03d}",kind+" "+way,p,150,-65))

    if geo["map_key"]=="m01":
        bridge_groups=[("SH01","Cau Song Han - deck",{"696348478","1164109461","1164109462"}),
                       ("SH02","Cau Song Han - approach",{"118609224","118609278","1282340769","1067770062"})]
        for ident,label,ways in bridge_groups:
            candidates=[l for l in geo["lanes"] if not l["internal"] and ways.intersection(l.get("source_way_ids",()))]
            if candidates and ident not in ids:
                l=max(candidates,key=lambda v:v["length_m"])
                p=l["shape_xyz_m"][len(l["shape_xyz_m"])//2]
                rows.append({"id":ident,"label":label,"focus":ref.geographic(p),"range":180,"pitch":-75,"heading":25,"overview":False})

    ranked=sorted((r for r in reconstruction["junctions"] if r.get("method")=="mouth_envelope" and r.get("emitted_triangles",0)>0),
                  key=lambda r:abs(r.get("raw_area_m2",0)-r.get("replacement_envelope_area_m2",0)),reverse=True)
    for r in ranked:
        if any(math.dist(r["xyz"][:2],q[:2])<30 for q in chosen):continue
        chosen.append(r["xyz"])
        ident=f"JX{len(chosen):02d}"
        if ident in ids:continue
        rows.append({"id":ident,"label":"Reconstructed junction "+r["id"],"focus":ref.geographic(r["xyz"]),
                     "range":max(90,4*math.sqrt(max(1,r["replacement_envelope_area_m2"]))),"pitch":-75,"heading":25,"overview":False})
        if len(chosen)==8:break
    return rows

def build_scene(workspace,setup,home,native_folder,native_manifest,canonical_path,dem,run,base_scene=None,base_manifest=None):
    geo=model.load(native_folder/"geometry/native_geometry.json");canon=model.load(canonical_path)
    key=canon["map_key"];net=native_manifest["network_sha256"];geoh=native_manifest["geometry_sha256"]
    need(geo["map_key"]==key and native_manifest["map_key"]==key and geo["network_sha256"]==net,"map mismatch")
    need(model.sha(native_folder/"compile/network.net.xml")==net and model.sha(native_folder/"geometry/native_geometry.json")==geoh,"native identity")
    need(model.sha(binary(home,"sumo"))==native_manifest["identity"]["tools"]["sumo"],"SUMO executable changed")
    need("structure_registry" in geo,"structure recovery is required before scene reconstruction")
    need(not geo["structure_registry"].get("unresolved_cycles"),"unresolved roundabout topology")
    ref=build.Reference(geo["native_location"]);ref.check()
    grade=model.load(native_folder/"compile/grade_clearance.json")
    need(not grade.get("violations") and not grade.get("new_crossing_conflicts"),"native clearance failed")
    model.save(run/"lane_semantics.json",lane_audit(canon,geo))
    base_doc=None
    if base_scene is not None:
        need(base_manifest is not None and base_manifest["native_revision"]==native_manifest["revision"] and base_manifest["network_sha256"]==net,"previous scene bound to different native")
        base_doc=model.load(base_scene/"scene.json")
    builder={}
    for sub in ("maps/geometry","maps/urban_scene"):
        for p in sorted((workspace/sub).glob("*.py")):builder[p.relative_to(workspace).as_posix()]=model.sha(p)
    identity={"schema":1,"kind":"native-constrained scene reconstruction","map_key":key,"native_revision":native_manifest["revision"],
              "native_manifest_sha256":model.sha(native_folder/"manifest.json"),"network_sha256":net,"geometry_sha256":geoh,
              "canonical_sha256":model.sha(canonical_path),"dem_sha256":[model.sha(p) for p in dem],"builder":builder,
              "versions":{n:importlib.metadata.version(n) for n in ("numpy","pyproj","rasterio","shapely")},
              "previous_scene_sha256":model.sha(base_scene/"manifest.json") if base_scene else None}
    rev="scene-"+key+"-corridor-"+model.digest(identity)[:20]
    out=setup/"Data/Compiled"/rev;out.mkdir(parents=True,exist_ok=True)
    model.save(run/"revision.json",{"revision":rev,"directory":str(out),"identity":identity})
    print("[REVISION]",rev,flush=True)
    def roads_fn(tmp):
        protected,inventory=f.protect(geo,canon,ref,[])
        r=CorridorReconstruction(geo,protected)
        result=build.build_roads(geo,ref,tmp,reconstruction=r)
        need(result["lane_surfaces"]==len(geo["lanes"]) and not result["lane_issues"],"lane coverage")
        result["tile_weld"]=compact(tmp);result["protected_features"]=inventory
        return result
    roads,rr=stage(out,"roads",identity,True,roads_fn)
    report=model.load(roads/"junction_reconstruction.json")
    need(len(report["junctions"])==len(geo["junctions"]),"junction inventory incomplete")
    need(rr["detail"]["reconstruction"]["union_flat_lanes"]>0,"no planar corridor surface produced")
    shutil.copyfile(roads/"junction_reconstruction.json",run/"junction_reconstruction.json")
    # No extra build is required when a valid receipt already exists.
    def terrain_fn(tmp):
        detail=build.build_terrain(ref,dem,roads/"road_triangles.npy",tmp,roads/"tunnel_roof_triangles.npy")
        detail["tile_weld"]=compact(tmp)
        return detail
    terrain,tr=stage(out,"terrain",{"road_geometry":model.sha(roads/"road_triangles.npy"),"roof_geometry":model.sha(roads/"tunnel_roof_triangles.npy"),"dem":identity["dem_sha256"]},True,terrain_fn)
    terrain_qa=terrain_check(roads,terrain)
    model.save(run/"terrain_alignment.json",terrain_qa)
    def env_fn(tmp):
        d=build.build_environment(canon,ref,roads/"road_triangles.npy",terrain/"terrain.npz",tmp,roads/"signal_heads.json")
        d["tile_weld"]=compact(tmp);return d
    environment,er=stage(out,"environment",{"road_geometry":model.sha(roads/"road_triangles.npy"),"signals":model.sha(roads/"signal_heads.json"),"terrain":model.sha(terrain/"terrain.npz"),"canonical":identity["canonical_sha256"]},True,env_fn)
    # Reuse accepted recorded poses, never create a second SUMO session.
    source_replay=base_scene/"replay" if base_scene else native_folder/"smoke"
    need(model.sha(source_replay/"fcd.xml")==model.sha(native_folder/"smoke/fcd.xml"),"FCD does not match native smoke")
    def replay_fn(tmp):
        if base_scene is not None:
            f.copy_stage(source_replay,tmp)
            return {"mode":"verified_existing_replay","fcd_sha256":model.sha(tmp/"fcd.xml")}
        d=replay.record(native_folder,home,ref,roads/"road_triangles.npy",tmp,source_replay,required_tiers=())
        return d
    rep,rp=stage(out,"replay",{"native":net,"roads":model.sha(roads/"road_triangles.npy"),"source_fcd":model.sha(source_replay/"fcd.xml"),
                             "source_replay_receipt":stage_hash(source_replay)},True,replay_fn)
    need(model.sha(rep/"fcd.xml")==model.sha(native_folder/"smoke/fcd.xml"),"replay FCD changed")
    repdoc=model.load(rep/"replay.json")
    index=f.Index(np.load(roads/"road_triangles.npy",mmap_mode="r",allow_pickle=False))
    # The accepted pose and lane gate is independent of camera QA.
    checks=f.verify(f.Repair(index),geo,grade,repdoc,require_crossings=bool(grade["samples"]))
    island_qa=deep_island_check(geo,index,base_scene/"roads" if base_scene else None)
    model.save(run/"geometry_qa.json",{"native_coverage":checks,"deep_islands":island_qa,"terrain":terrain_qa,
                                     "reconstruction":report["stats"],"native_network_sha256":net})
    del index
    rows=[]
    for folder in (roads,terrain,environment):
        for row in model.load(folder/"tiles.json"):
            p=resolve_path(folder,row["path"]);need(model.sha(p)==row["sha256"],"tile hash")
            legacy.check_tile(p,row);rows.append(row|{"path":folder.name+"/"+row["path"]})
    need(len(rows)==len({r["path"] for r in rows}),"duplicate tile paths")
    need({"roads","terrain","overview_roads","overview_terrain"}<={r["layer"] for r in rows},"missing scene layers")
    doc={"schema_version":1,"revision":rev,"map_key":key,"network_sha256":net,"geometry_sha256":geoh,
         "native_revision":native_manifest["revision"],"native_location":geo["native_location"],"tiles":rows,
         "cameras":cameras(ref,geo,base_doc,report),"asset_provenance":legacy.assets(workspace),
         "attribution":["© OpenStreetMap contributors (ODbL 1.0)","Copernicus DEM GLO-30 (DSM), European Union / ESA / Airbus","Kenney and Visual V2/V3 source receipts"],
         "scope":"native-constrained reconstruction; visual acceptance separate"}
    def immutable(p,d):
        if p.exists():need(model.sha(p)==model.digest(d),"immutable revision differs: "+str(p))
        else:model.save(p,d)
    immutable(out/"scene.json",doc)
    files={p.relative_to(out).as_posix():model.sha(p) for folder in (roads,terrain,environment,rep) for p in sorted(folder.rglob("*")) if p.is_file()}
    files["scene.json"]=model.sha(out/"scene.json")
    man={"schema_version":1,"revision":rev,"identity":identity,"native_revision":native_manifest["revision"],"map_key":key,
         "network_sha256":net,"geometry_sha256":geoh,"scene_sha256":files["scene.json"],"files":files,
         "scope":"render-only candidate; no native rebuild"}
    immutable(out/"manifest.json",man);immutable(setup/"Data/Manifests"/(rev+".json"),man)
    result={"revision":rev,"manifest_sha256":model.sha(out/"manifest.json"),"scene_sha256":man["scene_sha256"],"files":len(files),
            "tiles":len(rows),"triangles":sum(r["triangles"] for r in rows),"coverage":checks,"deep_islands":island_qa,
            "reconstruction":report["stats"],"cameras":len(doc["cameras"]),"native_revision":native_manifest["revision"],"network_sha256":net,
            "pose_tiers":sorted(repdoc["tier_examples"])}
    return out,result


def build_model_scene(workspace,setup,home,native_folder,native_manifest,canonical_path,dem,run,road_plan,reference_cameras=None):
    geo=model.load(native_folder/"geometry/native_geometry.json");canon=model.load(canonical_path)
    key=canon["map_key"];net=native_manifest["network_sha256"];geoh=native_manifest["geometry_sha256"]
    need(geo["map_key"]==key and native_manifest["map_key"]==key and geo["network_sha256"]==net,"map mismatch")
    need(model.sha(native_folder/"compile/network.net.xml")==net and model.sha(native_folder/"geometry/native_geometry.json")==geoh,"native identity")
    need(model.sha(binary(home,"sumo"))==native_manifest["identity"]["tools"]["sumo"],"SUMO executable changed")
    need("structure_registry" in geo,"structure recovery is required before scene reconstruction")
    need(not geo["structure_registry"].get("unresolved_cycles"),"unresolved roundabout topology")
    ref=build.Reference(geo["native_location"]);ref.check()
    grade=model.load(native_folder/"compile/grade_clearance.json")
    need(not grade.get("violations") and not grade.get("new_crossing_conflicts"),"native clearance failed")
    model.save(run/"lane_semantics.json",lane_audit(canon,geo))
    from maps.execution.identity import implementation
    builder={name:implementation(workspace,name) for name in ("carriageways","junction_domains","semantic_domains","road_surface","road_details","terrain","environment","scene_manifest")}
    identity={"schema":1,"kind":"TCPRR source-led semantic road model","map_key":key,"native_revision":native_manifest["revision"],
              "native_manifest_sha256":model.sha(native_folder/"manifest.json"),"network_sha256":net,"geometry_sha256":geoh,
              "canonical_sha256":model.sha(canonical_path),"road_model_sha256":model.digest(road_plan),"dem_sha256":[model.sha(p) for p in dem],"builder":builder,
              "versions":{n:importlib.metadata.version(n) for n in ("numpy","pyproj","rasterio","shapely","scipy")},
              "reference_cameras_sha256":model.digest(reference_cameras) if reference_cameras else None}
    rev="scene-"+key+"-tcprr-"+model.digest(identity)[:20]
    out=setup/"Data/Compiled"/rev;out.mkdir(parents=True,exist_ok=True)
    model.save(run/"revision.json",{"revision":rev,"directory":str(out),"identity":identity})
    print("[REVISION]",rev,flush=True)
    def roads_fn(tmp):
        result=build.build_model_roads(geo,ref,tmp,road_plan)
        need(result["lane_surfaces"]==len(geo["lanes"]) and not result["lane_issues"],"lane coverage")
        need(result["source_segment_repairs"]==0,"forbidden mesh repair")
        result["tile_weld"]=compact(tmp)
        return result
    roads,rr=stage(out,"roads",identity,True,roads_fn)
    report=model.load(roads/"junction_reconstruction.json")
    need(len(report["junctions"])==len(geo["junctions"]),"junction inventory incomplete")
    need(rr["detail"]["reconstruction"]["flat_carriageways"]>0,"no physical road domain produced")
    need(len(report["rings"])==len(road_plan["rings"]),"roundabout inventory mismatch")
    shutil.copyfile(roads/"junction_reconstruction.json",run/"junction_reconstruction.json")
    # No extra build is required when a valid receipt already exists.
    def terrain_fn(tmp):
        detail=build.build_terrain(ref,dem,roads/"road_triangles.npy",tmp,roads/"tunnel_roof_triangles.npy")
        detail["tile_weld"]=compact(tmp)
        return detail
    terrain,tr=stage(out,"terrain",{"road_geometry":model.sha(roads/"road_triangles.npy"),"roof_geometry":model.sha(roads/"tunnel_roof_triangles.npy"),"dem":identity["dem_sha256"]},True,terrain_fn)
    terrain_qa=terrain_check(roads,terrain)
    model.save(run/"terrain_alignment.json",terrain_qa)
    def env_fn(tmp):
        d=build.build_environment(canon,ref,roads/"road_triangles.npy",terrain/"terrain.npz",tmp,roads/"signal_heads.json")
        d["tile_weld"]=compact(tmp);return d
    environment,er=stage(out,"environment",{"road_geometry":model.sha(roads/"road_triangles.npy"),"signals":model.sha(roads/"signal_heads.json"),"terrain":model.sha(terrain/"terrain.npz"),"canonical":identity["canonical_sha256"]},True,env_fn)
    # Reuse accepted recorded poses, never create a second SUMO session.
    source_replay=native_folder/"smoke"
    need(model.sha(source_replay/"fcd.xml")==model.sha(native_folder/"smoke/fcd.xml"),"FCD does not match native smoke")
    def replay_fn(tmp):
        d=replay.record(native_folder,home,ref,roads/"road_triangles.npy",tmp,source_replay,required_tiers=())
        return d
    rep,rp=stage(out,"replay",{"native":net,"roads":model.sha(roads/"road_triangles.npy"),"source_fcd":model.sha(source_replay/"fcd.xml"),
                             "source_replay_receipt":stage_hash(source_replay)},True,replay_fn)
    need(model.sha(rep/"fcd.xml")==model.sha(native_folder/"smoke/fcd.xml"),"replay FCD changed")
    repdoc=model.load(rep/"replay.json")
    index=f.Index(np.load(roads/"road_triangles.npy",mmap_mode="r",allow_pickle=False))
    # The accepted pose and lane gate is independent of camera QA.
    checks=f.verify(f.Repair(index),geo,grade,repdoc,require_crossings=bool(grade["samples"]))
    island_qa={"rings":report["rings"],"semantic_islands":len(report["rings"])}
    model.save(run/"geometry_qa.json",{"native_coverage":checks,"deep_islands":island_qa,"terrain":terrain_qa,
                                     "reconstruction":report["stats"],"native_network_sha256":net})
    del index
    return publish_scene({'workspace':workspace,'setup':setup,'roads':roads,'terrain':terrain,'environment':environment,'rep':rep,'ref':ref,'geo':geo,'report':report,'reference_cameras':reference_cameras,'native_manifest':native_manifest,'identity':identity,'rev':rev,'net':net,'geoh':geoh,'out':out,'checks':checks,'island_qa':island_qa,'repdoc':repdoc})


def publish_scene(context):
    workspace,setup,roads,terrain,environment,rep,ref,geo,report,reference_cameras,native_manifest,identity,rev,net,geoh,out,checks,island_qa,repdoc=(context[k] for k in ['workspace', 'setup', 'roads', 'terrain', 'environment', 'rep', 'ref', 'geo', 'report', 'reference_cameras', 'native_manifest', 'identity', 'rev', 'net', 'geoh', 'out', 'checks', 'island_qa', 'repdoc'])
    key=geo["map_key"]
    need(native_manifest["map_key"]==identity["map_key"]==key,"publication map mismatch")
    need(identity["native_revision"]==native_manifest["revision"],"publication native revision mismatch")
    need(geo["network_sha256"]==net==native_manifest["network_sha256"]==identity["network_sha256"],"publication network mismatch")
    need(geoh==native_manifest["geometry_sha256"]==identity["geometry_sha256"]==model.digest(geo),"publication geometry mismatch")
    rows=[]
    for folder in (roads,terrain,environment):
        for row in model.load(folder/"tiles.json"):
            p=resolve_path(folder,row["path"]);need(model.sha(p)==row["sha256"],"tile hash")
            legacy.check_tile(p,row);rows.append(row|{"path":folder.name+"/"+row["path"]})
    need(len(rows)==len({r["path"] for r in rows}),"duplicate tile paths")
    need({"roads","terrain","overview_roads","overview_terrain"}<={r["layer"] for r in rows},"missing scene layers")
    camera_rows=cameras(ref,geo,None,report)
    if reference_cameras:
        existing={r["id"] for r in camera_rows}
        camera_rows.extend(r for r in reference_cameras if r["id"] not in existing)
    existing={r["id"] for r in camera_rows}
    junctions={j["id"]:j for j in geo["junctions"]}
    selected=[]
    for r in sorted(report["junctions"],key=lambda x:(-x["movement_count"],x["id"])):
        if r["movement_count"]<3:continue
        xyz=junctions[r["id"]]["xyz_m"]
        if any(math.dist(xyz[:2],p[:2])<80 for p in selected):continue
        selected.append(xyz)
        ident=f"TCJ{len(selected):02d}"
        if ident not in existing:camera_rows.append({"id":ident,"label":"TCPRR junction "+r["id"],"focus":ref.geographic(xyz),"range":180,"pitch":-75,"heading":25,"overview":False})
        if len(selected)==15:break
    doc={"schema_version":1,"revision":rev,"map_key":key,"network_sha256":net,"geometry_sha256":geoh,
         "native_revision":native_manifest["revision"],"native_location":geo["native_location"],"tiles":rows,
         "cameras":camera_rows,"asset_provenance":legacy.assets(workspace),
         "attribution":["© OpenStreetMap contributors (ODbL 1.0)","Copernicus DEM GLO-30 (DSM), European Union / ESA / Airbus","Kenney and Visual V2/V3 source receipts"],
         "scope":"TCPRR modeled geometry; automated geometric and render gates"}
    def immutable(p,d):
        if p.exists():need(model.sha(p)==model.digest(d),"immutable revision differs: "+str(p))
        else:model.save(p,d)
    immutable(out/"scene.json",doc)
    files={p.relative_to(out).as_posix():model.sha(p) for folder in (roads,terrain,environment,rep) for p in sorted(folder.rglob("*")) if p.is_file()}
    files["scene.json"]=model.sha(out/"scene.json")
    man={"schema_version":1,"revision":rev,"identity":identity,"native_revision":native_manifest["revision"],"map_key":key,
         "network_sha256":net,"geometry_sha256":geoh,"scene_sha256":files["scene.json"],"files":files,
         "scope":"TCPRR scene bound to freshly compiled native and source model"}
    immutable(out/"manifest.json",man);immutable(setup/"Data/Manifests"/(rev+".json"),man)
    result={"revision":rev,"manifest_sha256":model.sha(out/"manifest.json"),"scene_sha256":man["scene_sha256"],"files":len(files),
            "tiles":len(rows),"triangles":sum(r["triangles"] for r in rows),"coverage":checks,"deep_islands":island_qa,
            "reconstruction":report["stats"],"cameras":len(doc["cameras"]),"native_revision":native_manifest["revision"],"network_sha256":net,
            "pose_tiers":sorted(repdoc["tier_examples"])}
    from maps.execution.runtime import active
    execution=active.get()
    if execution is not None:
        from maps.execution.identity import identity as stage_identity
        inputs=stage_identity(workspace,"scene_manifest",{"manifest_sha256":model.sha(out/"manifest.json")},identity["versions"])
        def publication(tmp):
            shutil.copyfile(out/"manifest.json",tmp/"manifest.json")
            shutil.copyfile(out/"scene.json",tmp/"scene.json")
            return result
        checkpoint,receipt=execution.store.run("scene_manifest",inputs,publication)
        execution.record("scene_manifest",checkpoint,receipt)
    return out,result

def _camera_qa(workspace,scene,run,required_tiers):
    front=workspace/"apps/urban-simulator/frontend";node=shutil.which("node")
    need(node and (front/"node_modules/playwright-core/package.json").is_file(),"existing playwright-core and Node required")
    expected={c["id"] for c in model.load(scene/"scene.json")["cameras"]}
    attempts=[]
    for attempt in (1,2):
        dest=run/("camera_attempt_"+str(attempt));dest.mkdir()
        srv=preview_server.make_server(workspace,scene,log=dest/"server.log")
        thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
        error=None
        try:
            run_native([node,front/"scripts/qa-map-preview.mjs",f"http://127.0.0.1:{srv.server_port}/",dest,front,json.dumps(required_tiers)],front,dest/"browser.log",1800)
        except Exception as exc:error=str(exc)
        finally:srv.shutdown();srv.server_close();thread.join(timeout=5)
        if error is None:
            d=model.load(dest/"browser_qa.json")
            need(d["status"]=="PASS" and {c["id"] for c in d["cameras"]}==expected and len(d["cameras"])==len(expected)
                 and {c["tier"] for c in d["poses"]}==set(required_tiers) and len(d["poses"])==len(required_tiers)
                 and not d["errors"] and not d["externalRequests"] and all(d["cameraInteraction"].values()),"camera inventory")
            images={p.name:model.sha(p) for p in dest.glob("*.png")}
            need(set(images)=={k+".png" for k in expected}|{"POSE_"+k+".png" for k in required_tiers}
                 and all((dest/n).stat().st_size>2000 for n in images),"missing QA images")
            attempts.append({"attempt":attempt,"status":"PASS"});model.save(run/"browser_attempts.json",attempts)
            return {"cameras":len(expected),"poses":len(required_tiers),"directory":dest.name,
                    "screenshot_sha256":images,"report_sha256":model.sha(dest/"browser_qa.json")}
        attempts.append({"attempt":attempt,"status":"FAIL","error":error});model.save(run/"browser_attempts.json",attempts)
        if attempt==2 or not any(s in error for s in ("ERR_CONNECTION_REFUSED","ERR_CONNECTION_RESET","ERR_CONNECTION_CLOSED","ERR_TIMED_OUT","Failed to fetch")):raise RuntimeError(error)
        print("[CAMERA RETRY] cached scene retained",flush=True)


def camera_qa(workspace,scene,run,required_tiers):
    from maps.execution.runtime import active
    execution=active.get()
    if execution is None:return _camera_qa(workspace,scene,run,required_tiers)
    from maps.execution.identity import identity
    import os,platform,uuid
    # Without an explicit GPU/driver identity, render evidence is deliberately
    # fresh. Native and scene identities never include this volatile QA token.
    tools={"platform":platform.platform(),"device":os.environ.get("REFLUX_QA_DEVICE_ID") or uuid.uuid4().hex}
    inputs=identity(workspace,"camera_qa",{"scene_manifest":model.sha(scene/"manifest.json")},tools,{"tiers":required_tiers,"hardware":os.environ.get("REFLUX_HARDWARE_WEBGL")!="0"})
    folder,receipt=execution.store.run("camera_qa",inputs,lambda tmp:_camera_qa(workspace,scene,tmp,required_tiers))
    if run.exists() and not any(run.iterdir()):
        import shutil
        shutil.copytree(folder,run,dirs_exist_ok=True)
    else:execution.store.bind(folder,run)
    execution.record("camera_qa",folder,receipt);return receipt["detail"]
