extends Node3D
const VisualV2 = preload("res://visual_v2/visual_assets.gd")
## Read-only static scene assembly. Each mesh/material group is bounded spatially.
const CHUNK := 128.0
var chunk_size: float=CHUNK
const SOURCES := {
    "city-kit-roads":"res://assets/city-kit-roads/Models/GLB format/road-straight.glb",
    "city-kit-suburban":"res://assets/city-kit-suburban/Models/GLB format/building-type-a.glb",
    "city-kit-commercial":"res://assets/city-kit-commercial/Models/GLB format/building-a.glb",
    "prototype-kit":"res://assets/prototype-kit/Models/GLB format/shape-cube.glb"
}
const COLORS := {"lane_mark":"f7f7ed","center_mark":"e5be52","stop_mark":"ffffff","sidewalk":"bfc5c9","bridge_deck":"a2a8ad","bridge_soffit":"939ca3","rail_top":"e4e9eb","rail_side":"c3cdd3","building_roof":"b7b4ad","building_wall":"e8dfcd","road":"505c69"}
var roots: Dictionary = {}
var registry: Dictionary = {}
var materials: Dictionary = {}
var stats: Dictionary = {}
var batches := 0
var static_instances := 0
var imported_assets: Array[String] = []

func v(a: Array) -> Vector3:
    return Vector3(float(a[0]),float(a[1]),float(a[2]))
func chunk(p: Vector3) -> Vector2i:
    return Vector2i(floori(p.x/chunk_size),floori(p.z/chunk_size))
func origin(k: Vector2i) -> Vector3:
    return Vector3(k.x*chunk_size,0,k.y*chunk_size)
func material(kind: String) -> Material:
    if kind=="road" and VisualV2.enabled():return VisualV2.material(4)
    if not materials.has(kind):
        var mat := StandardMaterial3D.new()
        mat.albedo_color=Color(COLORS.get(kind,"d8d7cc"))
        mat.roughness=1.0
        mat.cull_mode=BaseMaterial3D.CULL_DISABLED
        materials[kind]=mat
    return materials[kind]
func collect_meshes(node: Node3D,parent: Transform3D,parts: Array[Dictionary],boxes: Array[AABB]) -> void:
    var pose := parent*node.transform
    if node is MeshInstance3D:
        var m := node as MeshInstance3D
        if m.mesh!=null:
            var mesh: Mesh=m.mesh
            for i in range(mesh.get_surface_count()):
                if m.get_surface_override_material(i)!=null:
                    mesh=mesh.duplicate() as Mesh
                    break
            for i in range(mesh.get_surface_count()):
                if m.get_surface_override_material(i)!=null:mesh.surface_set_material(i,m.get_surface_override_material(i))
            parts.append({"mesh":mesh,"pose":pose,"material":m.material_override})
            boxes.append(pose*mesh.get_aabb())
    for child in node.get_children():
        if child is Node3D:collect_meshes(child as Node3D,pose,parts,boxes)
func prepare_asset(id: String) -> bool:
    if registry.has(id):return true
    var parts: Array[Dictionary]=[]
    var boxes: Array[AABB]=[]
    if id=="tree":
        var trunk:=CylinderMesh.new();trunk.top_radius=.07;trunk.bottom_radius=.09;trunk.height=.35;trunk.radial_segments=6
        var leaves:=SphereMesh.new();leaves.radius=.45;leaves.height=.75;leaves.radial_segments=8;leaves.rings=4
        var bark:=StandardMaterial3D.new();bark.albedo_color=Color("8b694b")
        var leaf:=StandardMaterial3D.new();leaf.albedo_color=Color("688e55")
        parts.append({"mesh":trunk,"pose":Transform3D(Basis.IDENTITY,Vector3(0,.175,0)),"material":bark})
        parts.append({"mesh":leaves,"pose":Transform3D(Basis.IDENTITY,Vector3(0,.62,0)),"material":leaf})
        boxes.append(AABB(Vector3(-.45,0,-.45),Vector3(.9,1,.9)))
    else:
        if not SOURCES.has(id):return false
        var packed:=load(SOURCES[id]) as PackedScene
        if packed==null:return false
        var node:=packed.instantiate() as Node3D
        if node==null:return false
        collect_meshes(node,Transform3D.IDENTITY,parts,boxes);node.free()
        imported_assets.append(id)
    if boxes.is_empty() or parts.is_empty():return false
    var bounds:=boxes[0]
    for box in boxes:bounds=bounds.merge(box)
    if minf(bounds.size.x,minf(bounds.size.y,bounds.size.z))<=0.000001:return false
    registry[id]={"parts":parts,"bounds":bounds}
    return true
func build(data: Dictionary,road_surfaces: Array) -> bool:
    if int(data.get("schema_version",0))!=1:return false
    # Larger real-map static batches; sandbox remains on the validated 128m grid.
    chunk_size=512.0 if data.get("world_kind", "")=="real_l1" else CHUNK
    for category in ["roads","buildings","greenery","infrastructure"]:
        var layer:=Node3D.new();layer.name=category;add_child(layer);roots[category]=layer
    var bins: Dictionary={}
    var all_surfaces: Array=data["surfaces"].duplicate()
    # The road triangles are from C3-B, never re-inferred from assets.
    for row: Dictionary in road_surfaces:
        all_surfaces.append({"kind":"road","vertices":row["vertices"],"normals":row["normals"]})
    var triangle_count:=0
    for row: Dictionary in all_surfaces:
        var kind:=str(row["kind"])
        var category: String="roads" if kind=="road" else ("buildings" if kind.begins_with("building_") else "infrastructure")
        var vs: Array=row["vertices"];var ns: Array=row["normals"]
        if vs.size()!=ns.size() or vs.size()%3!=0:return false
        for i in range(0,vs.size(),3):
            var a:=v(vs[i]);var b:=v(vs[i+1]);var c:=v(vs[i+2]);var key:=chunk((a+b+c)/3.0)
            var name_key: String=category+":"+kind+":"+str(key)
            if not bins.has(name_key):bins[name_key]={"category":category,"kind":kind,"key":key,"v":[],"n":[]}
            var item: Dictionary=bins[name_key];var o:=origin(key)
            item["v"].append_array([a-o,b-o,c-o]);item["n"].append_array([v(ns[i]),v(ns[i+1]),v(ns[i+2])]);triangle_count+=1
    for bin: Dictionary in bins.values():
        var arrays:=[];arrays.resize(Mesh.ARRAY_MAX)
        arrays[Mesh.ARRAY_VERTEX]=PackedVector3Array(bin["v"]);arrays[Mesh.ARRAY_NORMAL]=PackedVector3Array(bin["n"])
        var mesh:=ArrayMesh.new();mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES,arrays)
        var inst:=MeshInstance3D.new();inst.mesh=mesh;inst.material_override=material(bin["kind"])
        inst.position=origin(bin["key"]);roots[bin["category"]].add_child(inst);batches+=1
    var groups: Dictionary={}
    var seen: Dictionary={}
    for row: Dictionary in data["objects"]:
        var id:=str(row["id"]);var asset:=str(row["asset"]);var cat:=str(row["category"])
        if seen.has(id) or not roots.has(cat) or not prepare_asset(asset):return false
        seen[id]=true
        var pos:=v(row["position"]);var size:=v(row["size"]);var k:=chunk(pos)
        if minf(size.x,minf(size.y,size.z))<=0.0:return false
        var group_key:=cat+":"+asset+":"+str(k)
        if not groups.has(group_key):groups[group_key]={"cat":cat,"asset":asset,"key":k,"rows":[]}
        groups[group_key]["rows"].append(row);static_instances+=1
    for group: Dictionary in groups.values():
        var entry: Dictionary=registry[group["asset"]];var bounds: AABB=entry["bounds"]
        var rows: Array=group["rows"];var o:=origin(group["key"])
        var centre:=bounds.get_center();var shift:=Vector3(-centre.x,-bounds.position.y,-centre.z)
        for part: Dictionary in entry["parts"]:
            var mm:=MultiMesh.new();mm.transform_format=MultiMesh.TRANSFORM_3D;mm.mesh=part["mesh"];mm.instance_count=rows.size()
            var total:=AABB();var first:=true
            for i in range(rows.size()):
                var row: Dictionary=rows[i];var size:=v(row["size"]);var scale:=size/bounds.size
                var t:=Transform3D(Basis.from_scale(scale),v(row["position"])-o+shift*scale)
                var pose: Transform3D=t*part["pose"];mm.set_instance_transform(i,pose)
                var box: AABB=pose*mm.mesh.get_aabb();total=box if first else total.merge(box);first=false
            mm.custom_aabb=total.grow(.01)
            var inst:=MultiMeshInstance3D.new();inst.multimesh=mm;inst.material_override=part["material"];inst.position=o
            roots[group["cat"]].add_child(inst);batches+=1
    stats={"world_hash":data["world_hash"],"buildings":data["building_count"],"objects":static_instances,"triangle_count":triangle_count,"batches":batches,"imported_assets":imported_assets.duplicate(),"surface_groups":bins.size(),"object_groups":groups.size()}
    var assets_ok: bool = imported_assets.size()==4
    if data.get("world_kind", "") == "real_l1":
        assets_ok = imported_assets.is_empty() and data["objects"].is_empty()
    return assets_ok and static_instances==data["objects"].size() and triangle_count>0
func set_layer(key: String,on: bool) -> void:
    if roots.has(key):roots[key].visible=on
