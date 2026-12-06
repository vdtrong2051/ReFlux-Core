extends SceneTree
## Static comparison and explicitly synthetic renderer load. No SUMO process is launched here.
const Visual=preload("res://visual_v2/visual_assets.gd")
const GIS=preload("res://urban_world/gis_environment.gd")
const StaticWorld=preload("res://urban_world/static_world.gd")
const Mixed=preload("res://urban_world/mixed_renderer.gd")
var reports: Array=[]
func _initialize() -> void:
    call_deferred("run")
func vec(a: Array) -> Vector3:
    return Vector3(float(a[0]),float(a[1]),float(a[2]))
func save_report(path: String) -> void:
    var f:=FileAccess.open(path,FileAccess.WRITE)
    if f!=null:f.store_string(JSON.stringify(reports,"  "));f.close()
func sample_frames(count: int=45) -> Dictionary:
    var times: Array[float]=[];var draws: Array[int]=[];var memory: int=0
    for i in range(count+8):
        var t: int=Time.get_ticks_usec();await process_frame;await RenderingServer.frame_post_draw
        if i>=8:
            times.append(float(Time.get_ticks_usec()-t)/1000.0)
            draws.append(int(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME)))
            memory=maxi(memory,int(Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED)))
    times.sort();draws.sort()
    return {"frames":times.size(),"median_ms":times[floori(float(times.size())*.5)],"fps_median":1000.0/maxf(.001,times[floori(float(times.size())*.5)]),"p95_ms":times[ceili(times.size()*.95)-1],"draw_calls_median":draws[floori(float(draws.size())*.5)],"video_memory_peak_bytes":memory}
func capture(path: String) -> bool:
    await RenderingServer.frame_post_draw
    var img:=root.get_texture().get_image()
    return img!=null and not img.is_empty() and img.save_png(path)==OK
func render_view(row: Dictionary,out: String,load_test: bool) -> bool:
    var world:=Node3D.new();root.add_child(world)
    var env:=WorldEnvironment.new();env.environment=Environment.new();env.environment.background_mode=Environment.BG_COLOR;env.environment.background_color=Color("adc7d7");env.environment.ambient_light_source=Environment.AMBIENT_SOURCE_COLOR;env.environment.ambient_light_color=Color.WHITE;env.environment.ambient_light_energy=.62;world.add_child(env)
    var sun:=DirectionalLight3D.new();sun.rotation_degrees=Vector3(-48,-35,0);sun.light_energy=1.08;world.add_child(sun);Visual.lighting(env.environment,sun)
    var roads:=StaticWorld.new();world.add_child(roads);var gis:=GIS.new();world.add_child(gis)
    if not roads.build(row["urban"],row["surfaces"]) or not gis.open_package(row["map_data"],row["urban"]):
        reports.append({"id":row["id"],"ok":false,"error":"package: "+gis.error});world.free();return false
    var camera:=Camera3D.new();world.add_child(camera);camera.near=.15;camera.far=15000.0;camera.current=true;camera.size=float(row["size"])
    var target: Vector3=vec(row["target"])
    if row.get("eye")!=null:
        camera.projection=Camera3D.PROJECTION_PERSPECTIVE;camera.fov=68.0;camera.position=vec(row["eye"])
    else:
        camera.projection=Camera3D.PROJECTION_ORTHOGONAL;camera.position=target+Vector3(.55,.52,.73).normalized()*camera.size*1.6
    camera.look_at(target,Vector3.UP);gis.set_preset(1);gis.set_view(target,camera.size,true)
    var start: int=Time.get_ticks_msec()
    while not gis.ready_for_capture() and gis.error.is_empty() and Time.get_ticks_msec()-start<60000:
        gis.pump();await process_frame
    if not gis.ready_for_capture():
        reports.append({"id":row["id"],"ok":false,"error":"tiles: "+gis.error,"gis":gis.stats()});world.free();return false
    var stats: Dictionary=await sample_frames(45)
    var ok: bool=await capture(out.path_join(str(row["id"])+".png"))
    var rec: Dictionary={"id":row["id"],"ok":ok,"renderer":RenderingServer.get_current_rendering_method(),"camera":"perspective" if row.get("eye")!=null else "orthographic","stats":stats,"gis":gis.stats(),"loads":[]}
    # Renderer stress is deliberately separate from no-vehicle visual review and the native SUMO gate.
    if load_test and row.has("render_poses"):
        var model=Mixed.new();world.add_child(model)
        var ready: bool=model.configure_catalog(row["catalog"],-80.0,120.0) and model.self_test()
        if ready:
            model.enable_gis_budget();model.set_view(camera.size,float(root.size.y));model.set_gis_target(target,float(root.size.x)/maxf(1.0,float(root.size.y)))
            for requested: int in [200,500,1000]:
                var poses: Dictionary={};var available: int=mini(requested,row["render_poses"].size())
                for i in range(available):
                    var p: Dictionary=row["render_poses"][i];poses[str(i)]={"p":vec(p["p"]),"yaw":float(p["yaw"]),"type_id":p["type_id"],"length":float(p["length"])}
                var timings: Array[float]=[]
                for frame in range(38):
                    var t: int=Time.get_ticks_usec();model.render_poses(poses);await process_frame;await RenderingServer.frame_post_draw
                    if frame>=8:timings.append(float(Time.get_ticks_usec()-t)/1000.0)
                timings.sort();var p95: float=timings[ceili(timings.size()*.95)-1];var fps: float=1000.0/maxf(.001,timings[floori(float(timings.size())*.5)]);var passed: bool=available==requested and model.last_count==requested and not model.invalid
                rec["loads"].append({"scope":"SYNTHETIC_RENDER_POSES_NOT_NATIVE_TRAFFIC","requested":requested,"submitted":available,"rendered":model.last_count,"near":model.lod_detail,"far":model.lod_far,"fps_median":fps,"p95_ms":p95,"inventory_ok":passed,"budget_ok":fps>=30 and p95<=50})
                if requested==200:await capture(out.path_join(str(row["id"])+"-load200.png"))
        else:rec["loads"].append({"status":"MODEL_SETUP_FAILED"})
        model.free()
    reports.append(rec);world.free();await process_frame;return ok
func run() -> void:
    var args:=OS.get_cmdline_user_args()
    if args.size()!=3:quit(2);return
    var index: Variant=JSON.parse_string(FileAccess.get_file_as_string(args[0]));var out: String=args[1];var kind: String=args[2]
    if not index is Dictionary:quit(2);return
    var ok: bool=true
    for entry: Dictionary in index["rows"]:
        var id: String=entry["id"]
        if kind=="compare" and not id.ends_with("-urban"):continue
        if kind=="before" and not (id.ends_with("-focus") or id.ends_with("-urban")):continue
        var row: Variant=JSON.parse_string(FileAccess.get_file_as_string(str(entry["file"])))
        if not row is Dictionary:ok=false;continue
        var good: bool=await render_view(row,out,kind=="final" and id.ends_with("-urban"));ok=ok and good;save_report(out.path_join("review.json"))
    save_report(out.path_join("review.json"));quit(0 if ok else 2)
