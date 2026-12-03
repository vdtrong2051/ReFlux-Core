extends Node3D
## Render-only, one packed instance group per mesh part and spatial chunk.
## No vehicle nodes; the live ID set is rebuilt from each authoritative full snapshot.
const CHUNK_M := 128.0
var chunk_span: float = CHUNK_M
var parts: Array[Dictionary] = []
var groups: Dictionary = {}
var asset_bounds := AABB()
var low_y := 0.0
var high_y := 0.0
var peak_groups := 0
var peak_capacity := 0
var transfers := 0
var previous_chunks: Dictionary = {}
var last_count := 0
var last_part_instances := 0
var invalid := false
var normalization_cache: Dictionary = {}
# Inspection evidence: original sedan appears +Z-facing; correct only imported asset.
var asset_yaw_correction := 0.0

func gather(node: Node3D, parent_pose: Transform3D, boxes: Array[AABB]) -> void:
    var pose := parent_pose * node.transform
    if node is MeshInstance3D:
        var m := node as MeshInstance3D
        if m.mesh != null:
            var mesh: Mesh = m.mesh
            var has_override := false
            for i in range(mesh.get_surface_count()):
                if m.get_surface_override_material(i) != null:
                    has_override = true
            if has_override:
                mesh = mesh.duplicate() as Mesh
                for i in range(mesh.get_surface_count()):
                    var material := m.get_surface_override_material(i)
                    if material != null:
                        mesh.surface_set_material(i, material)
            parts.append({"mesh": mesh, "pose": pose, "material": m.material_override})
            boxes.append(pose * mesh.get_aabb())
    for child in node.get_children():
        if child is Node3D:
            gather(child as Node3D, pose, boxes)

func configure(mode: String, height_min: float, height_max: float) -> bool:
    low_y = height_min
    high_y = height_max
    if mode == "primitive":
        var mesh := BoxMesh.new()
        mesh.size = Vector3.ONE
        var mat := StandardMaterial3D.new()
        mat.albedo_color = Color("efb44c")
        parts.append({"mesh":mesh,"pose":Transform3D.IDENTITY,"material":mat})
        asset_bounds = AABB(Vector3(-0.5,-0.5,-0.5), Vector3.ONE)
    else:
        asset_yaw_correction = PI
        var scene := load("res://assets/car-kit/Models/GLB format/sedan.glb") as PackedScene
        if scene == null:
            return false
        var root := scene.instantiate() as Node3D
        if root == null:
            return false
        var boxes: Array[AABB] = []
        gather(root, Transform3D.IDENTITY, boxes)
        root.free()
        if boxes.is_empty():
            return false
        asset_bounds = boxes[0]
        for box in boxes:
            asset_bounds = asset_bounds.merge(box)
    return not parts.is_empty() and minf(asset_bounds.size.x,minf(asset_bounds.size.y,asset_bounds.size.z)) > 0.0

func chunk_key(p: Vector3) -> Vector2i:
    return Vector2i(floori(p.x / chunk_span), floori(p.z / chunk_span))

func normalized_pose(part: Dictionary, length_m: float) -> Transform3D:
    var centre := asset_bounds.get_center()
    var shift := Vector3(-centre.x, -asset_bounds.position.y, -centre.z)
    var scale := Vector3(1.8/asset_bounds.size.x,1.5/asset_bounds.size.y,length_m/asset_bounds.size.z)
    var correction := Transform3D(Basis.from_scale(scale), shift * scale)
    var raw: Transform3D = part["pose"]
    var facing := Transform3D(Basis(Vector3.UP,asset_yaw_correction),Vector3.ZERO)
    return facing * correction * raw

func new_group(key: Vector2i) -> Array[MultiMeshInstance3D]:
    var nodes: Array[MultiMeshInstance3D] = []
    for part in parts:
        var node := MultiMeshInstance3D.new()
        var mm := MultiMesh.new()
        mm.transform_format = MultiMesh.TRANSFORM_3D
        mm.mesh = part["mesh"]
        mm.custom_aabb = AABB(Vector3(-20.0,low_y-2.0,-20.0),Vector3(chunk_span+40.0,high_y-low_y+12.0,chunk_span+40.0))
        node.multimesh = mm
        node.material_override = part["material"]
        node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
        add_child(node)
        node.position = Vector3(key.x*chunk_span,0,key.y*chunk_span)
        nodes.append(node)
    return nodes

# Godot 3D MultiMesh buffer: 3 rows, each with basis row and origin component.
func put_pose(buffer: PackedFloat32Array, index: int, t: Transform3D) -> void:
    var i := index * 12
    buffer[i] = t.basis.x.x
    buffer[i+1] = t.basis.y.x
    buffer[i+2] = t.basis.z.x
    buffer[i+3] = t.origin.x
    buffer[i+4] = t.basis.x.y
    buffer[i+5] = t.basis.y.y
    buffer[i+6] = t.basis.z.y
    buffer[i+7] = t.origin.y
    buffer[i+8] = t.basis.x.z
    buffer[i+9] = t.basis.y.z
    buffer[i+10] = t.basis.z.z
    buffer[i+11] = t.origin.z

func self_test() -> bool:
    var assumed_front := Vector3.BACK if asset_yaw_correction != 0.0 else Vector3.FORWARD
    if not (Basis(Vector3.UP,asset_yaw_correction)*assumed_front).is_equal_approx(Vector3.FORWARD):
        return false
    if chunk_key(Vector3(-0.01,0,128.0)) != Vector2i(-1,1):
        return false
    var mm := MultiMesh.new()
    mm.transform_format = MultiMesh.TRANSFORM_3D
    mm.mesh = BoxMesh.new()
    mm.instance_count = 1
    var buf := PackedFloat32Array()
    buf.resize(12)
    var t := Transform3D(Basis(Vector3.UP,0.73).scaled(Vector3(1.2,0.8,2.3)),Vector3(5,6,7))
    put_pose(buf,0,t)
    mm.buffer = buf
    if not mm.get_instance_transform(0).is_equal_approx(t):
        return false
    var a := {"p":Vector3(127,0,1),"yaw":0.0,"length":4.5}
    var b := {"p":Vector3(129,0,1),"yaw":0.0,"length":4.5}
    render_poses({"a":a,"b":b})
    var good := last_count == 2 and groups.size() == 2 and not invalid
    render_poses({"a":b})
    good = good and last_count == 1 and transfers == 1 and not invalid
    for node: MultiMeshInstance3D in groups[Vector2i(0,0)]:
        good = good and node.multimesh.visible_instance_count == 0
    for node: MultiMeshInstance3D in groups[Vector2i(1,0)]:
        good = good and node.multimesh.visible_instance_count == 1
    for key in groups:
        for node: MultiMeshInstance3D in groups[key]:
            node.free()
    groups.clear()
    previous_chunks.clear()
    peak_groups = 0
    peak_capacity = 0
    transfers = 0
    last_count = 0
    last_part_instances = 0
    invalid = false
    return good

func render_poses(poses: Dictionary) -> void:
    var bins: Dictionary = {}
    var next_chunks: Dictionary = {}
    for id in poses:
        var row: Dictionary = poses[id]
        var p: Vector3 = row["p"]
        var key := chunk_key(p)
        if previous_chunks.has(id) and previous_chunks[id] != key:
            transfers += 1
        next_chunks[id] = key
        if not bins.has(key):
            bins[key] = []
        bins[key].append(row)
    previous_chunks = next_chunks
    last_count = 0
    last_part_instances = 0
    var allocated := 0
    for key: Vector2i in groups:
        if not bins.has(key):
            for node: MultiMeshInstance3D in groups[key]:
                node.multimesh.visible_instance_count = 0
    for key: Vector2i in bins:
        if not groups.has(key):
            groups[key] = new_group(key)
        var rows: Array = bins[key]
        var nodes: Array = groups[key]
        var offset := Vector3(key.x*chunk_span,0,key.y*chunk_span)
        last_count += rows.size()
        var world_poses: Array[Transform3D] = []
        for row: Dictionary in rows:
            var p: Vector3 = row["p"]
            world_poses.append(Transform3D(Basis(Vector3.UP,float(row["yaw"])),p-offset))
            var length_m := float(row["length"])
            if not normalization_cache.has(length_m):
                var transforms: Array[Transform3D] = []
                for part in parts:
                    transforms.append(normalized_pose(part,length_m))
                normalization_cache[length_m] = transforms
        for j in range(parts.size()):
            var node: MultiMeshInstance3D = nodes[j]
            var mm := node.multimesh
            if mm.instance_count < rows.size():
                var capacity := maxi(8,mm.instance_count)
                while capacity < rows.size():
                    capacity *= 2
                mm.instance_count = capacity
            var buf := PackedFloat32Array()
            buf.resize(mm.instance_count*12)
            for i in range(rows.size()):
                var row: Dictionary = rows[i]
                var local_pose: Transform3D = normalization_cache[float(row["length"])][j]
                put_pose(buf,i,world_poses[i] * local_pose)
            mm.buffer = buf
            mm.visible_instance_count = rows.size()
            last_part_instances += mm.visible_instance_count
    for key: Vector2i in groups:
        for node: MultiMeshInstance3D in groups[key]:
            allocated += node.multimesh.instance_count
    peak_groups = maxi(peak_groups,groups.size()*parts.size())
    peak_capacity = maxi(peak_capacity,allocated)
    if last_count != poses.size() or last_part_instances != poses.size()*parts.size():
        invalid = true
