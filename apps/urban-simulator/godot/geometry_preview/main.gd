extends Node3D
# Consume Python-generated Godot-space triangles; no independent road topology.
func _ready() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() < 2:
        push_error("Expected geometry JSON and report path")
        get_tree().quit(1)
        return
    var input := FileAccess.get_file_as_string(args[0])
    var data: Variant = JSON.parse_string(input)
    if not data is Dictionary or not data.has("surfaces"):
        push_error("Invalid geometry JSON")
        get_tree().quit(1)
        return
    var counts := {"surfaces": 0, "vertices": 0, "triangles": 0}
    var bounds := AABB()
    var first := true
    var material := StandardMaterial3D.new()
    material.albedo_color = Color(0.28, 0.33, 0.38)
    material.roughness = 0.9
    var junction_material := StandardMaterial3D.new()
    junction_material.albedo_color = Color(0.34, 0.40, 0.44)
    for row: Dictionary in data["surfaces"]:
        var vertices := PackedVector3Array()
        var normals := PackedVector3Array()
        for p: Array in row["vertices"]:
            vertices.append(Vector3(p[0], p[1], p[2]))
        for p: Array in row["normals"]:
            normals.append(Vector3(p[0], p[1], p[2]))
        if vertices.is_empty() or vertices.size() % 3 != 0 or normals.size() != vertices.size():
            push_error("Invalid triangle arrays")
            get_tree().quit(2)
            return
        var arrays := []
        arrays.resize(Mesh.ARRAY_MAX)
        arrays[Mesh.ARRAY_VERTEX] = vertices
        arrays[Mesh.ARRAY_NORMAL] = normals
        var mesh := ArrayMesh.new()
        mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
        if mesh.get_surface_count() != 1 or mesh.surface_get_array_len(0) != vertices.size():
            push_error("ArrayMesh creation failed")
            get_tree().quit(3)
            return
        var instance := MeshInstance3D.new()
        instance.mesh = mesh
        instance.material_override = junction_material if row["kind"] == "junction" else material
        add_child(instance)
        bounds = mesh.get_aabb() if first else bounds.merge(mesh.get_aabb())
        first = false
        counts["surfaces"] += 1
        counts["vertices"] += mesh.surface_get_array_len(0)
        counts["triangles"] += int(mesh.surface_get_array_len(0) / 3.0)
    if first:
        push_error("Empty mesh set")
        get_tree().quit(4)
        return
    var centre := bounds.get_center()
    var span := maxf(bounds.size.x, bounds.size.z)
    var camera := Camera3D.new()
    add_child(camera)
    camera.projection = Camera3D.PROJECTION_ORTHOGONAL
    camera.size = maxf(10.0, span * 1.6)
    camera.far = 10000.0
    camera.position = centre + Vector3(0.65, 1.0, 0.65) * maxf(20.0, span)
    camera.look_at(centre)
    camera.current = true
    var light := DirectionalLight3D.new()
    add_child(light)
    light.rotation_degrees = Vector3(-60, -30, 0)
    light.light_energy = 1.2
    var world := WorldEnvironment.new()
    world.environment = Environment.new()
    world.environment.background_mode = Environment.BG_COLOR
    world.environment.background_color = Color(0.08, 0.12, 0.16)
    world.environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    world.environment.ambient_light_color = Color.WHITE
    world.environment.ambient_light_energy = 0.65
    add_child(world)
    var label := Label.new()
    label.text = "ReFlux C3-B | %s | %d surfaces | %d triangles" % [data["map_id"], counts["surfaces"], counts["triangles"]]
    label.position = Vector2(16, 16)
    add_child(label)
    counts["status"] = "PASS"
    counts["geometry_hash"] = data["geometry_hash"]
    counts["bounds_size"] = [bounds.size.x, bounds.size.y, bounds.size.z]
    var report := FileAccess.open(args[1], FileAccess.WRITE)
    if report == null:
        push_error("Cannot write mesh report")
        get_tree().quit(5)
        return
    report.store_string(JSON.stringify(counts))
    report.close()
    if args.has("--preview"):
        await get_tree().create_timer(25.0).timeout
    else:
        await get_tree().process_frame
    get_tree().quit(0)
