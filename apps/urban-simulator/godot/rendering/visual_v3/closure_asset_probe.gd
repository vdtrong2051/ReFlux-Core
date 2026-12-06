extends SceneTree
const Visual=preload("res://visual_v2/visual_assets.gd")
const Upgrade=preload("res://visual_v3/scene_upgrade.gd")
func _initialize() -> void:
    call_deferred("run")
func run() -> void:
    var args:=OS.get_cmdline_user_args()
    if args.size()!=1:quit(2);return
    var results: Dictionary={};var errors: Array=[];var maps: Dictionary={}
    for key in ["bus","truck","motorcycle","palm","tree","camera","uav","landmark","house","townhouse","shop","hotel","apartment","tower","streetlamp","bench"]:
        var e: Dictionary=Visual.entry(key)
        if e.is_empty():errors.append(str(key)+": missing imported mesh");continue
        var b: AABB=e["bounds"];var parts: Array=e["parts"]
        results[key]={"parts":parts.size(),"bounds_size":[b.size.x,b.size.y,b.size.z]}
        if parts.is_empty() or not b.size.is_finite() or minf(b.size.x,minf(b.size.y,b.size.z))<=0.0:errors.append(str(key)+": invalid asset bounds")
    for mid in ["dn-urban-arterial","dn-hoaxuan-construction","dn-hanriver-event","dn-tuyloan-incident"]:
        var d: Variant=JSON.parse_string(FileAccess.get_file_as_string("res://visual_v3/scene_data/"+mid+".json"))
        if not d is Dictionary:errors.append(mid+": invalid scene data");continue
        var counts: Dictionary={"placements":0,"infill":0,"props":0};var failures: Array=[]
        for tid in d["tiles"]:
            var tile: Dictionary=d["tiles"][tid]
            for category in counts.keys():
                for p: Dictionary in tile.get(category,[]):
                    counts[category]=int(counts[category])+1
                    if not Upgrade.envelope_ok(Visual.entry(str(p["key"])),Upgrade.vec(p["size"])):failures.append({"tile":tid,"class":category,"asset":p["key"]})
        if not failures.is_empty():errors.append(mid+": imported transformed envelopes")
        var temp:=Node3D.new();root.add_child(temp)
        var landmark: Dictionary=Upgrade.landmark(temp,d.get("landmark"))
        if landmark.get("status")=="PLACED_MODELED_MEDIAN_FIT":
            var mesh_node: MeshInstance3D=temp.get_child(0) as MeshInstance3D
            if mesh_node==null or mesh_node.mesh==null:errors.append(mid+": missing landmark mesh")
            else:
                var b: AABB=mesh_node.mesh.get_aabb()
                landmark["actual_aabb_size"]=[b.size.x,b.size.y,b.size.z]
                var gap: float=float(d["landmark"]["median_min_gap_m"])
                landmark["median_min_gap_m"]=gap
                if not b.position.is_finite() or not b.size.is_finite() or float(landmark["width_m"])>gap*.72+.001:errors.append(mid+": invalid modeled landmark bounds")
        elif mid in ["dn-hoaxuan-construction","dn-hanriver-event"]:errors.append(mid+": landmark not instantiated")
        temp.free();maps[mid]={"counts":counts,"envelope_failures":failures,"landmark":landmark}
    var f:=FileAccess.open(args[0],FileAccess.WRITE)
    if f==null:quit(2);return
    f.store_string(JSON.stringify({"status":"PASS" if errors.is_empty() else "FAIL","assets":results,"maps":maps,"errors":errors,"scope":"imported geometry envelopes, modeled landmark dimensions; not survey or independent physical verification"},"  "));f.close()
    quit(0 if errors.is_empty() else 2)
