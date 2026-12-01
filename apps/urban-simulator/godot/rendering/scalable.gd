extends Node3D
const ChunkRenderer = preload("res://chunked_renderer.gd")
var peer := WebSocketPeer.new()
var geometry: Dictionary
var renderer: Variant
var hud: Label
var camera: Camera3D
var arrow: MeshInstance3D
var output_path: String
var mode := ""
var expected := 0
var run_id := ""
var last_tick := 0
var count := 0
var max_cars := 0
var min_steady := 2147483647
var valid := true
var completed := false
var start_ms := 0
var finish_ms := 0
var launched := 0
var arrival_ms := 0
var interval_ms := 100.0
var targets: Dictionary = {}
var prior: Dictionary = {}
var poses: Dictionary = {}
var moving := false
var interpolated_frames := 0
var lag_ms: Array[float] = []
var frame_ms: Array[float] = []
var draw_calls: Array[float] = []
var primitives: Array[float] = []
var video_mem: Array[float] = []
var last_process_us := 0
var inspect_id := ""
var received_ticks: Array[int] = []
var hello_sent := false

func fail(msg: String) -> void:
    push_error(msg)
    get_tree().quit(1)

func vector(value: Array) -> Vector3:
    return Vector3(float(value[0]),float(value[1]),float(value[2]))

func _ready() -> void:
    launched = Time.get_ticks_msec()
    var args := OS.get_cmdline_user_args()
    if args.size() != 5:
        fail("Expected geometry, WebSocket, report, mode and expected count")
        return
    output_path = args[2]
    mode = args[3]
    expected = int(args[4])
    if mode not in ["primitive","kenney","inspect"] or expected <= 0:
        fail("Invalid benchmark mode")
        return
    get_window().title = "ReFlux C3-C2 | " + mode + " | " + str(expected) + " vehicles"
    get_window().content_scale_size = Vector2i(1920,1080)
    get_window().content_scale_aspect = Window.CONTENT_SCALE_ASPECT_KEEP
    get_window().content_scale_mode = Window.CONTENT_SCALE_MODE_VIEWPORT
    var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(args[0]))
    if not parsed is Dictionary:
        fail("Invalid geometry")
        return
    geometry = parsed
    var road_mat := StandardMaterial3D.new()
    road_mat.albedo_color = Color("424c57")
    var bounds := AABB()
    var first := true
    for row: Dictionary in geometry["surfaces"]:
        var vertices := PackedVector3Array()
        var normals := PackedVector3Array()
        for p: Array in row["vertices"]:
            vertices.append(vector(p))
        for p: Array in row["normals"]:
            normals.append(vector(p))
        var arrays := []
        arrays.resize(Mesh.ARRAY_MAX)
        arrays[Mesh.ARRAY_VERTEX] = vertices
        arrays[Mesh.ARRAY_NORMAL] = normals
        var mesh := ArrayMesh.new()
        mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
        var road := MeshInstance3D.new()
        road.mesh = mesh
        road.material_override = road_mat
        add_child(road)
        bounds = mesh.get_aabb() if first else bounds.merge(mesh.get_aabb())
        first = false
    if first:
        fail("Empty geometry")
        return
    var centre := bounds.get_center()
    var span := maxf(bounds.size.x, bounds.size.z)
    var ground := MeshInstance3D.new()
    var ground_mesh := BoxMesh.new()
    ground_mesh.size = Vector3(bounds.size.x + 30, 0.2, bounds.size.z + 30)
    var ground_mat := StandardMaterial3D.new()
    ground_mat.albedo_color = Color("9eb58c")
    ground.mesh = ground_mesh
    ground.material_override = ground_mat
    add_child(ground)
    ground.position = Vector3(centre.x, bounds.position.y - 0.15, centre.z)
    camera = Camera3D.new()
    add_child(camera)
    camera.position = centre + Vector3(0.55, 1.0, 0.55) * span
    camera.look_at(centre)
    camera.projection = Camera3D.PROJECTION_ORTHOGONAL
    camera.size = span * 0.92
    camera.far = 10000.0
    camera.current = true
    var world := WorldEnvironment.new()
    world.environment = Environment.new()
    world.environment.background_mode = Environment.BG_COLOR
    world.environment.background_color = Color("a8c1d0")
    world.environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    world.environment.ambient_light_color = Color.WHITE
    world.environment.ambient_light_energy = 0.8
    add_child(world)
    var light := DirectionalLight3D.new()
    add_child(light)
    light.rotation_degrees = Vector3(-55, -30, 0)
    var layer := CanvasLayer.new()
    add_child(layer)
    hud = Label.new()
    layer.add_child(hud)
    hud.position = Vector2(16, 16)
    hud.add_theme_font_size_override("font_size", 22)
    hud.add_theme_color_override("font_outline_color", Color.BLACK)
    hud.add_theme_constant_override("outline_size", 6)
    hud.text = "ReFlux C3-C2 | Connecting..."
    renderer = ChunkRenderer.new()
    add_child(renderer)
    if not renderer.configure(mode,bounds.position.y,bounds.end.y) or not renderer.self_test():
        fail("MultiMesh asset or buffer transform self-test failed")
        return
    if mode == "inspect":
        arrow = MeshInstance3D.new()
        var tip := BoxMesh.new()
        tip.size = Vector3(0.3,0.3,1.2)
        arrow.mesh = tip
        var mat := StandardMaterial3D.new()
        mat.albedo_color = Color("00e8ff")
        mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
        arrow.material_override = mat
        add_child(arrow)
        arrow.visible = false
    peer.inbound_buffer_size = 8388608
    if peer.connect_to_url(args[1]) != OK:
        fail("WebSocket connection failed")

func blend(now: int) -> bool:
    var alpha := clampf(float(now-arrival_ms)/interval_ms,0.0,1.0)
    var intermediate := false
    poses.clear()
    for id in targets:
        var end: Dictionary = targets[id]
        var begin: Dictionary = prior.get(id,end)
        var p0: Vector3 = begin["p"]
        var p1: Vector3 = end["p"]
        var y0 := float(begin["yaw"])
        var y1 := float(end["yaw"])
        if alpha > 0.0 and alpha < 1.0 and p0.distance_to(p1)>0.001:
            intermediate = true
        poses[id] = {"p":p0.lerp(p1,alpha),"yaw":lerp_angle(y0,y1,alpha),"length":end["length"]}
    return intermediate

func apply_frame(data: Dictionary) -> void:
    if completed or data.get("source") != "SUMO" or data.get("kind") != "render_snapshot" or data.get("schema_version") != 1 or data.get("map_hash") != geometry.get("map_hash") or data.get("geometry_hash") != geometry.get("geometry_hash"):
        valid = false
        return
    var tick := int(data["tick"])
    if run_id.is_empty():
        run_id = str(data["run_id"])
        start_ms = Time.get_ticks_msec()
    if str(data["run_id"]) != run_id or tick <= last_tick or int(data["step_ms"]) != 100 or int(data["simulation_ms"]) != tick*100 or not data["unavailable"].is_empty():
        valid = false
        return
    var now := Time.get_ticks_msec()
    blend(now)
    prior = poses.duplicate(true)
    var next: Dictionary = {}
    for row: Dictionary in data["vehicles"]:
        var id := str(row["id"])
        var p := vector(row["centre"])
        var yaw := float(row["yaw"])
        var length_m := float(row["length_m"])
        if id.is_empty() or next.has(id) or not p.is_finite() or not is_finite(yaw) or not is_finite(length_m) or length_m <= 0.0 or length_m > 20.0:
            valid = false
            return
        if targets.has(id):
            var old: Vector3 = targets[id]["p"]
            if old.distance_to(p)>0.01:
                moving = true
        next[id] = {"p":p,"yaw":yaw,"length":length_m}
    targets = next
    interval_ms = clampf(float((tick-last_tick)*100),100.0,200.0)
    arrival_ms = now
    last_tick = tick
    received_ticks.append(tick)
    count += 1
    max_cars = maxi(max_cars,targets.size())
    if tick >= 10:
        min_steady = mini(min_steady,targets.size())
    lag_ms.append(maxf(0.0,Time.get_unix_time_from_system()*1000.0-float(data["sent_ms"])))
    if bool(data["complete"]):
        completed = true
        finish_ms = now
        if peer.send_text(JSON.stringify({"received_tick":last_tick,"run_id":run_id})) != OK:
            valid = false

func _process(_delta: float) -> void:
    if not valid:
        fail("Invalid scalable session")
        return
    if renderer == null:
        return
    peer.poll()
    if peer.get_ready_state() == WebSocketPeer.STATE_OPEN:
        if not hello_sent:
            hello_sent = true
            if peer.send_text(JSON.stringify({"kind":"ready","pid":OS.get_process_id()})) != OK:
                fail("Ready handshake failed")
                return
        while peer.get_available_packet_count() > 0:
            var data: Variant = JSON.parse_string(peer.get_packet().get_string_from_utf8())
            if data is Dictionary:
                apply_frame(data)
            else:
                valid = false
    var now := Time.get_ticks_msec()
    var us := Time.get_ticks_usec()
    if blend(now):
        interpolated_frames += 1
    renderer.render_poses(poses)
    if renderer.invalid:
        valid = false
    if mode == "inspect" and not poses.is_empty():
        if not poses.has(inspect_id):
            inspect_id = str(poses.keys()[0])
        var row: Dictionary = poses[inspect_id]
        var p: Vector3 = row["p"]
        var forward := Basis(Vector3.UP,float(row["yaw"])) * Vector3.FORWARD
        arrow.visible = true
        arrow.position = p + forward*(float(row["length"])*0.5+0.8) + Vector3.UP*0.6
        arrow.rotation.y = float(row["yaw"])
        camera.position = p + Vector3(8,10,8)
        camera.look_at(p)
        camera.size = 16.0
    if not completed and last_tick >= 10 and last_process_us > 0:
        frame_ms.append(float(us-last_process_us)/1000.0)
        if frame_ms.size()%30 == 0:
            draw_calls.append(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME))
            primitives.append(Performance.get_monitor(Performance.RENDER_TOTAL_PRIMITIVES_IN_FRAME))
            video_mem.append(Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED))
    last_process_us = us
    hud.text = "ReFlux C3-C2 | %s | MultiMesh | target %d\nTick %d | vehicles %d | chunks %d | FPS %.0f | %s\n%s" % [mode,expected,last_tick,poses.size(),renderer.groups.size(),float(Engine.get_frames_per_second()),"COMPLETED" if completed else "LIVE","Cyan marker = expected FRONT. Inspect actual headlights." if mode=="inspect" else "Benchmark: keep window visible and unchanged"]
    if not valid or (not completed and now-launched > 105000):
        fail("Invalid or incomplete scalable session")
        return
    if completed and now-finish_ms > 1500:
        var report := FileAccess.open(output_path,FileAccess.WRITE)
        if report == null:
            fail("Cannot write report")
            return
        var res := get_viewport().get_texture().get_size()
        var win := get_window().size
        report.store_string(JSON.stringify({"status":"PASS","mode":mode,"run_id":run_id,"last_tick":last_tick,"received":count,"received_ticks":received_ticks,"max_cars":max_cars,"min_steady":min_steady,"moving":moving,"parts":renderer.parts.size(),"peak_groups":renderer.peak_groups,"peak_capacity":renderer.peak_capacity,"transfers":renderer.transfers,"last_count":renderer.last_count,"last_part_instances":renderer.last_part_instances,"interpolated_frames":interpolated_frames,"lag_ms":lag_ms,"frame_ms":frame_ms,"draw_calls":draw_calls,"primitives":primitives,"video_mem":video_mem,"duration_ms":finish_ms-start_ms,"geometry_hash":geometry["geometry_hash"],"viewport":[res.x,res.y],"window":[win.x,win.y],"asset_bounds":[renderer.asset_bounds.size.x,renderer.asset_bounds.size.y,renderer.asset_bounds.size.z]}))
        report.close()
        get_tree().quit(0)
