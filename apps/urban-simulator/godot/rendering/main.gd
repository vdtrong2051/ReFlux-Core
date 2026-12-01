extends Node3D
# First checkpoint: actual imported sedan instances, not the final MultiMesh renderer.
var peer := WebSocketPeer.new()
var geometry: Dictionary
var model: PackedScene
var model_bounds := AABB()
var cars: Dictionary = {}
var hud: Label
var output_path: String
var run_id := ""
var last_tick := 0
var count := 0
var max_cars := 0
var moving := false
var valid := true
var completed := false
var start_ms := 0
var finish_ms := 0
var positions: Dictionary = {}
var frame_lag: Array[float] = []
var launched := 0

func fail(msg: String) -> void:
    push_error(msg)
    get_tree().quit(1)

func collect_bounds(node: Node3D, parent_transform: Transform3D, boxes: Array[AABB]) -> void:
    var transform_here := parent_transform * node.transform
    if node is MeshInstance3D:
        var mesh_node := node as MeshInstance3D
        if mesh_node.mesh != null:
            boxes.append(transform_here * mesh_node.mesh.get_aabb())
    for child in node.get_children():
        if child is Node3D:
            collect_bounds(child as Node3D, transform_here, boxes)

func vector(value: Array) -> Vector3:
    return Vector3(float(value[0]), float(value[1]), float(value[2]))

func _ready() -> void:
    launched = Time.get_ticks_msec()
    var args := OS.get_cmdline_user_args()
    if args.size() != 3:
        fail("Expected geometry, WebSocket URL and report path")
        return
    output_path = args[2]
    var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(args[0]))
    if not parsed is Dictionary:
        fail("Invalid geometry")
        return
    geometry = parsed
    model = load("res://assets/car-kit/Models/GLB format/sedan.glb") as PackedScene
    if model == null:
        fail("Pinned sedan could not be loaded")
        return
    var prototype := model.instantiate() as Node3D
    if prototype == null:
        fail("Sedan root is not Node3D")
        return
    var boxes: Array[AABB] = []
    collect_bounds(prototype, Transform3D.IDENTITY, boxes)
    prototype.free()
    if boxes.is_empty():
        fail("Sedan contains no mesh")
        return
    model_bounds = boxes[0]
    for box in boxes:
        model_bounds = model_bounds.merge(box)
    if minf(model_bounds.size.x, minf(model_bounds.size.y, model_bounds.size.z)) <= 0.0:
        fail("Invalid asset dimensions")
        return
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
    var camera := Camera3D.new()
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
    hud.text = "ReFlux C3-C1 | Connecting..."
    peer.inbound_buffer_size = 4194304
    if peer.connect_to_url(args[1]) != OK:
        fail("WebSocket connection failed")

func add_car(row: Dictionary) -> Node3D:
    var root := Node3D.new()
    add_child(root)
    var scaled := Node3D.new()
    root.add_child(scaled)
    # Same model-local +Z to -Z correction as the scalable renderer.
    scaled.rotation.y = PI
    scaled.scale = Vector3(1.8 / model_bounds.size.x, 1.5 / model_bounds.size.y, float(row["length_m"]) / model_bounds.size.z)
    var origin_fix := Node3D.new()
    scaled.add_child(origin_fix)
    origin_fix.position = Vector3(-model_bounds.get_center().x, -model_bounds.position.y, -model_bounds.get_center().z)
    origin_fix.add_child(model.instantiate())
    return root

func apply_frame(data: Dictionary) -> void:
    if completed or data.get("source") != "SUMO" or data.get("kind") != "render_snapshot" or data.get("schema_version") != 1 or data.get("map_hash") != geometry.get("map_hash") or data.get("geometry_hash") != geometry.get("geometry_hash"):
        valid = false
        return
    var tick := int(data["tick"])
    if run_id.is_empty():
        run_id = str(data["run_id"])
        start_ms = Time.get_ticks_msec()
    if str(data["run_id"]) != run_id or tick <= last_tick or int(data["simulation_ms"]) != tick * int(data["step_ms"]):
        valid = false
        return
    var present := {}
    for row: Dictionary in data["vehicles"]:
        var id := str(row["id"])
        if present.has(id):
            valid = false
            return
        present[id] = true
        if not cars.has(id):
            cars[id] = add_car(row)
        var car: Node3D = cars[id]
        var position_now := vector(row["centre"])
        if positions.has(id):
            var previous: Vector3 = positions[id]
            if previous.distance_to(position_now) > 0.01:
                moving = true
        positions[id] = position_now
        car.position = position_now
        car.rotation.y = float(row["yaw"])
    for id in cars.keys():
        if not present.has(id):
            (cars[id] as Node3D).queue_free()
            cars.erase(id)
            positions.erase(id)
    last_tick = tick
    count += 1
    max_cars = maxi(max_cars, cars.size())
    frame_lag.append(maxf(0.0, Time.get_unix_time_from_system() * 1000.0 - float(data["sent_ms"])))
    if bool(data["complete"]):
        completed = true
        finish_ms = Time.get_ticks_msec()
        if peer.send_text(JSON.stringify({"received_tick":last_tick,"run_id":run_id})) != OK:
            valid = false

func _process(_delta: float) -> void:
    peer.poll()
    if peer.get_ready_state() == WebSocketPeer.STATE_OPEN:
        while peer.get_available_packet_count() > 0:
            var data: Variant = JSON.parse_string(peer.get_packet().get_string_from_utf8())
            if data is Dictionary:
                apply_frame(data)
            else:
                valid = false
    if hud != null:
        hud.text = "ReFlux C3-C1 | Live SUMO / Kenney sedan\nTick %d | Vehicles %d | FPS %.0f | %s\nModel front orientation: visual review required" % [last_tick, cars.size(), float(Engine.get_frames_per_second()), "COMPLETED" if completed else "LIVE"]
    if not valid or (not completed and Time.get_ticks_msec() - launched > 75000):
        fail("Invalid or incomplete live rendering session")
        return
    if completed and Time.get_ticks_msec() - finish_ms > 3000:
        var report := FileAccess.open(output_path, FileAccess.WRITE)
        if report == null:
            fail("Cannot write report")
            return
        report.store_string(JSON.stringify({"status":"PASS", "run_id":run_id, "last_tick":last_tick, "received":count, "max_cars":max_cars, "moving":moving, "asset_bounds":[model_bounds.size.x,model_bounds.size.y,model_bounds.size.z], "lag_ms":frame_lag, "duration_ms":finish_ms-start_ms, "geometry_hash":geometry["geometry_hash"]}))
        report.close()
        get_tree().quit(0)
