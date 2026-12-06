extends SceneTree
## Standalone, no SUMO process or traffic mutation. Uses the product tile and road renderers.
const Visual=preload("res://visual_v2/visual_assets.gd")
const GIS=preload("res://urban_world/gis_environment.gd")
const StaticWorld=preload("res://urban_world/static_world.gd")
var reports: Array=[]
func _initialize() -> void:
    call_deferred("run")
func vec(a: Array) -> Vector3:
    return Vector3(float(a[0]),float(a[1]),float(a[2]))
func write_report(path: String) -> void:
    var f:=FileAccess.open(path,FileAccess.WRITE)
    if f!=null:f.store_string(JSON.stringify(reports,"  "));f.close()
func render_view(row: Dictionary,out: String) -> bool:
    var world:=Node3D.new();root.add_child(world)
    var env:=WorldEnvironment.new();env.environment=Environment.new();env.environment.background_mode=Environment.BG_COLOR;env.environment.background_color=Color("adc7d7");env.environment.ambient_light_source=Environment.AMBIENT_SOURCE_COLOR;env.environment.ambient_light_color=Color.WHITE;env.environment.ambient_light_energy=.62;world.add_child(env)
    var sun:=DirectionalLight3D.new();sun.rotation_degrees=Vector3(-48,-35,0);sun.light_energy=1.08;world.add_child(sun)
    if Visual.enabled():Visual.lighting(env.environment,sun)
    var roads:=StaticWorld.new();world.add_child(roads)
    var gis:=GIS.new();world.add_child(gis)
    var data: Dictionary=row["map_data"];var urban: Dictionary=row["urban"]
    if not roads.build(urban,row["surfaces"]) or not gis.open_package(data,urban):
        reports.append({"id":row["id"],"ok":false,"error":"road or GIS package failure: "+gis.error});world.free();return false
    var camera:=Camera3D.new();world.add_child(camera);camera.projection=Camera3D.PROJECTION_ORTHOGONAL;camera.size=float(row["size"]);camera.near=.1;camera.far=10000;camera.current=true
    var target: Vector3=vec(row["target"]);camera.position=target+Vector3(.55,.52,.73).normalized()*camera.size*1.6;camera.look_at(target,Vector3.UP)
    gis.set_preset(1);gis.set_view(target,camera.size,true)
    var start: int=Time.get_ticks_msec()
    while not gis.ready_for_capture() and gis.error.is_empty() and Time.get_ticks_msec()-start<45000:
        gis.pump();await process_frame
    if not gis.ready_for_capture():
        reports.append({"id":row["id"],"ok":false,"error":"tiles not ready: "+gis.error,"gis":gis.stats()});world.free();return false
    var times: Array[float]=[]
    for i in range(35):
        var t: int=Time.get_ticks_usec();await process_frame;await RenderingServer.frame_post_draw
        if i>=5:times.append(float(Time.get_ticks_usec()-t)/1000.0)
    times.sort();var img:=root.get_texture().get_image();var ok: bool=img!=null and not img.is_empty() and img.save_png(out.path_join(str(row["id"])+".png"))==OK
    reports.append({"id":row["id"],"ok":ok,"size":row["size"],"target":row["target"],"gis":gis.stats(),"roads":roads.stats,"frame_p95_ms":times[clampi(ceili(times.size()*.95)-1,0,times.size()-1)],"asset_mode":"v2" if Visual.enabled() else "baseline"})
    world.free();await process_frame;return ok
func gallery(out: String) -> bool:
    var world:=Node3D.new();root.add_child(world)
    var env:=WorldEnvironment.new();env.environment=Environment.new();world.add_child(env)
    var sun:=DirectionalLight3D.new();sun.rotation_degrees=Vector3(-48,-35,0);world.add_child(sun);Visual.lighting(env.environment,sun)
    var camera:=Camera3D.new();world.add_child(camera);camera.projection=Camera3D.PROJECTION_ORTHOGONAL;camera.size=19;camera.position=Vector3(10,13,22);camera.look_at(Vector3.ZERO,Vector3.UP);camera.current=true
    var floor_node:=MeshInstance3D.new();var ground:=BoxMesh.new();ground.size=Vector3(32,.2,22);floor_node.mesh=ground;floor_node.position.y=-.1;var mat:=StandardMaterial3D.new();mat.albedo_color=Color("788b7a");floor_node.material_override=mat;world.add_child(floor_node)
    var items: Array=[{"key":"bus","size":Vector3(2.5,3.2,7.5),"at":Vector3(-8,0,-4)},{"key":"truck","size":Vector3(2.5,3.2,6),"at":Vector3(-3,0,-4)},{"key":"motorcycle","size":Vector3(.8,1.4,2),"at":Vector3(1,0,-3)},{"key":"palm","size":Vector3(3,6,3),"at":Vector3(7,0,-3)},{"key":"tree","size":Vector3(4,5,4),"at":Vector3(10,0,-2)},{"key":"camera","size":Vector3(.8,.5,1.0),"at":Vector3(-3,1,4)},{"key":"uav","size":Vector3(2,.6,2),"at":Vector3(1,0,4)}]
    var ok: bool=true;var keys: Array=[]
    for item: Dictionary in items:
        var good: bool=Visual.attach(world,item["key"],item["size"],item["at"]);ok=ok and good
        keys.append({"key":item["key"],"loaded":good})
    await process_frame;await RenderingServer.frame_post_draw
    var img:=root.get_texture().get_image();ok=ok and img!=null and img.save_png(out.path_join("asset-gallery.png"))==OK
    world.free();await process_frame
    # Separate inspection of the actual landmark, never silently place it on a road.
    var landmark:=Visual.entry("landmark");var landmark_ok: bool=not landmark.is_empty()
    if landmark_ok:
        var w:=Node3D.new();root.add_child(w);var e:=WorldEnvironment.new();e.environment=Environment.new();w.add_child(e);var s:=DirectionalLight3D.new();s.rotation_degrees=Vector3(-50,-35,0);w.add_child(s);Visual.lighting(e.environment,s)
        var b: AABB=landmark["bounds"];var dim: Vector3=b.size/maxf(b.size.x,b.size.z)*22.0;landmark_ok=Visual.attach(w,"landmark",dim,Vector3.ZERO)
        var c:=Camera3D.new();w.add_child(c);c.projection=Camera3D.PROJECTION_ORTHOGONAL;c.size=19;c.position=Vector3(14,18,23);c.look_at(Vector3.ZERO,Vector3.UP);c.current=true
        await process_frame;await RenderingServer.frame_post_draw
        var image:=root.get_texture().get_image();landmark_ok=landmark_ok and image!=null and image.save_png(out.path_join("dragon-bridge-asset.png"))==OK
        w.free()
    reports.append({"id":"asset_gallery","ok":ok,"models":keys,"landmark_preview":landmark_ok,"landmark_placement":"NOT_REGISTERED_IN_MAP"});return ok
func run() -> void:
    var args:=OS.get_cmdline_user_args()
    if args.size()!=2:quit(2);return
    var data: Variant=JSON.parse_string(FileAccess.get_file_as_string(args[0]));var out: String=args[1]
    if not data is Array:quit(2);return
    var ok: bool=true
    for row: Dictionary in data:
        var good: bool=await render_view(row,out);ok=ok and good;write_report(out.path_join("review.json"))
    if Visual.enabled():
        var good: bool=await gallery(out);ok=ok and good
    write_report(out.path_join("review.json"));quit(0 if ok else 2)
