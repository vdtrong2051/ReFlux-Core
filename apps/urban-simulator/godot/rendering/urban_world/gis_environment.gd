extends Node3D
## D1 read-only visual tiles. No GIS dependency or additional observer payload.
const MAX_VERTICES: int = 1200000
const LAYERS := ["ground","water","buildings","greenery","infrastructure"]
var manifest: Dictionary = {}
var base_path: String = ""
var material: StandardMaterial3D
var facade_material: ShaderMaterial
var tree_material: StandardMaterial3D
var bark_material: StandardMaterial3D
var crown_mesh: SphereMesh
var trunk_mesh: CylinderMesh
var loaded: Dictionary = {}
var desired: Dictionary = {}
var pending: Array[String] = []
var layer_state: Dictionary = {"roads":true,"buildings":true,"greenery":true,"infrastructure":true}
var preset: int = 1
var current_target := Vector3.ZERO
var current_size: float = 0.0
var last_update: int = 0
var labels_root: Node3D
var last_label_pos := Vector3(INF,0,INF)
var error: String = ""
var high_water: int = 0
var loaded_vertices: int = 0
var load_count: int = 0
var unload_count: int = 0

func vec(a: Array) -> Vector3:
    return Vector3(float(a[0]),float(a[1]),float(a[2]))

func open_package(map_data: Dictionary, urban: Dictionary) -> bool:
    var mid: String = str(map_data.get("map_id", ""))
    if mid.is_empty() or mid.contains("/") or mid.contains(".."):
        error="invalid visual map id";return false
    var revision: String=str(map_data.get("map_revision","r2"))
    if not ["r1","r2","r4"].has(revision):
        error="unsupported visual revision";return false
    base_path="res://gis/"+mid
    if revision=="r4":base_path=base_path.path_join(revision)
    var path: String=base_path.path_join("manifest.json")
    if not FileAccess.file_exists(path):
        error="visual package missing";return false
    var raw: Variant=JSON.parse_string(FileAccess.get_file_as_string(path))
    if not raw is Dictionary:
        error="invalid visual manifest";return false
    manifest=raw
    if int(manifest.get("schema_version",0))!=1 or manifest.get("map_id")!=mid or manifest.get("revision")!=revision or manifest.get("map_hash")!=map_data.get("map_hash") or manifest.get("geometry_hash")!=map_data.get("geometry_hash") or manifest.get("network_sha256")!=urban.get("source_hash"):
        error="visual package identity mismatch";return false
    var tiles: Array=manifest.get("tiles",[])
    if tiles.is_empty() or tiles.size()>3000:
        error="visual tile inventory invalid";return false
    var seen: Dictionary={}
    for row: Dictionary in tiles:
        var id: String=str(row.get("id",""))
        if id.is_empty() or seen.has(id) or not ["overview","detail"].has(row.get("level")):
            error="duplicate/invalid tile";return false
        seen[id]=true
        for item: Dictionary in row.get("meshes",[]):
            var file: String=str(item.get("file",""))
            var n: int=int(item.get("vertices",0))
            if not LAYERS.has(item.get("layer")) or file.contains("/") or file.contains("..") or file!="tiles.d1pack" or n<=0 or n>MAX_VERTICES or n%3!=0:
                error="invalid tile mesh inventory";return false
    material=StandardMaterial3D.new();material.vertex_color_use_as_albedo=true;material.roughness=1.0;material.cull_mode=BaseMaterial3D.CULL_DISABLED
    # Procedural near-field facade shading: no textures or network assets.
    facade_material=ShaderMaterial.new()
    var shader:=Shader.new()
    shader.code="""shader_type spatial;
render_mode cull_disabled;
varying vec3 p_local;
varying vec3 n_local;
varying vec4 tint;
void vertex(){ p_local=VERTEX; n_local=NORMAL; tint=COLOR; }
void fragment(){
    vec3 base=tint.rgb;
    if(abs(n_local.y)<0.4){
        float along=abs(n_local.x)>abs(n_local.z)?p_local.z:p_local.x;
        vec2 uv=fract(vec2(along/2.8,p_local.y/3.2));
        float win=step(0.18,uv.x)*(1.0-step(0.72,uv.x))*step(0.30,uv.y)*(1.0-step(0.76,uv.y));
        vec2 footprint=fwidth(vec2(along/2.8,p_local.y/3.2));
        float detail=1.0-smoothstep(0.12,0.46,max(footprint.x,footprint.y));
        base=mix(base,vec3(0.20,0.28,0.31),win*0.64*detail);
    }
    ALBEDO=base; ROUGHNESS=0.9;
}
"""
    facade_material.shader=shader
    tree_material=StandardMaterial3D.new();tree_material.albedo_color=Color("527c43");tree_material.roughness=1.0
    bark_material=StandardMaterial3D.new();bark_material.albedo_color=Color("796044")
    crown_mesh=SphereMesh.new();crown_mesh.radius=0.5;crown_mesh.height=1.0;crown_mesh.radial_segments=8;crown_mesh.rings=3
    trunk_mesh=CylinderMesh.new();trunk_mesh.top_radius=0.08;trunk_mesh.bottom_radius=0.12;trunk_mesh.height=1.0;trunk_mesh.radial_segments=6
    labels_root=Node3D.new();add_child(labels_root)
    return true

func set_layer(key: String,on: bool) -> void:
    layer_state[key]=on
    for id: String in loaded:
        var row: Dictionary=loaded[id]
        for layer: String in row["layers"]:
            var node: Node3D=row["layers"][layer]
            node.visible=layer_visible(layer)
    if is_instance_valid(labels_root):labels_root.visible=layer_state.get("infrastructure",true) and preset!=0

func layer_visible(layer: String) -> bool:
    if layer=="infrastructure":return layer_state.get("roads",true) and layer_state.get("infrastructure",true)
    return layer_state.get(layer,true)

func set_preset(value: int) -> void:
    preset=clampi(value,0,2);last_update=0
    for id: String in loaded:
        var layers: Dictionary=loaded[id]["layers"]
        if layers.has("buildings"):
            for child in layers["buildings"].get_children():
                if child is MeshInstance3D:
                    child.material_override=facade_material if id.begins_with("detail_") and preset>0 else material
    if current_size>0.0:set_view(current_target,current_size,true)

func set_view(target: Vector3,size: float,force: bool=false) -> void:
    if manifest.is_empty():return
    var now: int=Time.get_ticks_msec()
    if not force and now-last_update<180:return
    if not force and current_size>0.0 and absf(size-current_size)<maxf(1.0,current_size*0.035) and target.distance_to(current_target)<12.0:return
    last_update=now;current_target=target;current_size=size
    # Overview geometry stays bounded, detail tiles are independently streamed.
    # Camera size is orthographic height; include wide viewport and movement margin.
    var use_detail: bool=size<= (450.0 if preset==0 else (750.0 if preset==1 else 1100.0))
    var radius: float=maxf(420.0,size*1.4+420.0)
    var all_tiles: Array=manifest["tiles"]
    var want: Dictionary={}
    for row: Dictionary in all_tiles:
        var centre: Vector3=vec(row["centre"]);var dist: float=Vector2(centre.x-target.x,centre.z-target.z).length()
        if use_detail:
            if row["level"]=="detail" and dist<=radius:want[row["id"]]=row
        elif row["level"]=="overview":want[row["id"]]=row
    # In overview load nearest first. In close mode release far detail tiles promptly.
    for id: String in loaded.keys():
        if not want.has(id):
            var old: Dictionary=loaded[id];var node: Node3D=old["node"]
            loaded_vertices-=int(old["vertices"]);node.free();loaded.erase(id);unload_count+=1
    desired=want;pending.clear()
    for id: String in want:
        if not loaded.has(id):pending.append(id)
    pending.sort_custom(func(a: String,b: String):return vec(desired[a]["centre"]).distance_squared_to(target)<vec(desired[b]["centre"]).distance_squared_to(target))
    if use_detail and preset!=0 and (force or not last_label_pos.is_finite() or last_label_pos.distance_to(target)>100.0):
        rebuild_labels(target,size);last_label_pos=target
    elif not use_detail or preset==0:
        for child in labels_root.get_children():child.free()
        last_label_pos=Vector3(INF,0,INF)

func rebuild_labels(target: Vector3,size: float) -> void:
    for child in labels_root.get_children():child.free()
    if size>650:return
    var rows: Array=[]
    for row: Array in manifest.get("labels",[]):
        var p:=Vector3(float(row[1]),float(row[2]),float(row[3]))
        var dist: float=Vector2(p.x-target.x,p.z-target.z).length()
        if dist<=size*0.8:rows.append({"row":row,"position":p,"distance":dist})
    rows.sort_custom(func(a: Dictionary,b: Dictionary):return float(a["distance"])<float(b["distance"]))
    var used: Dictionary={}
    for entry: Dictionary in rows:
        var row: Array=entry["row"];var name_text: String=str(row[0])
        if used.has(name_text):continue
        used[name_text]=true
        var lab:=Label3D.new();lab.text=name_text;lab.font_size=42;lab.outline_size=9;lab.pixel_size=0.085;lab.billboard=BaseMaterial3D.BILLBOARD_ENABLED;lab.modulate=Color("fff8e8");lab.position=entry["position"];labels_root.add_child(lab)
        if used.size()>=12:break
    labels_root.visible=layer_state.get("infrastructure",true)

func read_mesh(row: Dictionary,level: String) -> MeshInstance3D:
    var path: String=base_path.path_join(str(row["file"]));var f:=FileAccess.open(path,FileAccess.READ)
    if f==null:error="tile missing: "+path;return null
    var n: int=int(row["vertices"])
    var offset: int=int(row.get("offset",-1));var length: int=int(row.get("size",0))
    if offset<0 or length<=8 or length>8+n*24+65536 or offset+length>f.get_length():
        error="tile range differs: "+path;return null
    f.seek(offset)
    if f.get_buffer(4).get_string_from_ascii()!="D1Z1" or f.get_32()!=n:
        error="tile header differs: "+path;return null
    var compressed: PackedByteArray=f.get_buffer(length-8);f.close()
    var bytes: PackedByteArray=compressed.decompress(n*24,FileAccess.COMPRESSION_DEFLATE)
    if bytes.size()!=n*24:error="truncated tile";return null
    var data: PackedFloat32Array=bytes.to_float32_array();var vs:=PackedVector3Array();var ns:=PackedVector3Array();var cs:=PackedColorArray();vs.resize(n);ns.resize(n);cs.resize(n)
    for i in range(n):
        var j: int=i*6;var v:=Vector3(data[j],data[j+1],data[j+2])
        if not v.is_finite():error="nonfinite tile vertex";return null
        vs[i]=v;cs[i]=Color(data[j+3],data[j+4],data[j+5],1.0)
    for i in range(0,n,3):
        var normal: Vector3=(vs[i+1]-vs[i]).cross(vs[i+2]-vs[i]).normalized()
        # Surface orientation does not alter road geometry. Keep roof normals upward.
        if normal.y<0:normal=-normal
        ns[i]=normal;ns[i+1]=normal;ns[i+2]=normal
    var arrays: Array=[];arrays.resize(Mesh.ARRAY_MAX);arrays[Mesh.ARRAY_VERTEX]=vs;arrays[Mesh.ARRAY_NORMAL]=ns;arrays[Mesh.ARRAY_COLOR]=cs
    var mesh:=ArrayMesh.new();mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES,arrays)
    var node:=MeshInstance3D.new();node.mesh=mesh;node.material_override=facade_material if row["layer"]=="buildings" and level=="detail" and preset>0 else material
    node.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    return node

func trees_into(root: Node3D,rows: Array) -> void:
    if rows.is_empty():return
    for part in range(2):
        var mm:=MultiMesh.new();mm.transform_format=MultiMesh.TRANSFORM_3D;mm.mesh=trunk_mesh if part==0 else crown_mesh;mm.instance_count=rows.size()
        for i in range(rows.size()):
            var r: Array=rows[i];var h: float=float(r[3]);var scale:=Vector3(h*.20,h*.42,h*.20) if part==0 else Vector3(h*.65,h*.72,h*.65)
            var p:=Vector3(float(r[0]),float(r[1])+h*(.21 if part==0 else .65),float(r[2]));mm.set_instance_transform(i,Transform3D(Basis.from_scale(scale),p))
        var inst:=MultiMeshInstance3D.new();inst.multimesh=mm;inst.material_override=bark_material if part==0 else tree_material;inst.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF;root.add_child(inst)

func load_tile(row: Dictionary) -> bool:
    var id: String=str(row["id"]);var root:=Node3D.new();root.position=vec(row["origin"]);var layers: Dictionary={};var count: int=0
    for item: Dictionary in row["meshes"]:
        var layer: String=str(item["layer"])
        if not layers.has(layer):
            var group:=Node3D.new();root.add_child(group);layers[layer]=group;group.visible=layer_visible(layer)
        var node: MeshInstance3D=read_mesh(item,str(row["level"]))
        if node==null:root.free();return false
        layers[layer].add_child(node);count+=int(item["vertices"])
    if not row.get("trees",[]).is_empty():
        var tree_group:=Node3D.new();root.add_child(tree_group);layers["greenery"]=tree_group;tree_group.visible=layer_visible("greenery");trees_into(tree_group,row["trees"])
    add_child(root);loaded[id]={"node":root,"layers":layers,"vertices":count};loaded_vertices+=count;high_water=maxi(high_water,loaded_vertices);load_count+=1
    return true

func pump() -> void:
    if pending.is_empty() or not error.is_empty():return
    # One tile per frame. Heavy parsing stays off the SUMO owner thread.
    var id: String=pending.pop_front()
    if desired.has(id) and not loaded.has(id):load_tile(desired[id])

func ready_for_capture() -> bool:
    return error.is_empty() and pending.is_empty() and not loaded.is_empty()

func stats() -> Dictionary:
    return {"terrain_status":manifest.get("terrain_status",""),"counts":manifest.get("counts",{}),"height_sources":manifest.get("height_sources",{}),"total_tiles":manifest.get("tile_count",0),"loaded_tiles":loaded.size(),"pending_tiles":pending.size(),"loaded_vertices":loaded_vertices,"high_water_vertices":high_water,"loads":load_count,"unloads":unload_count,"preset":preset,"error":error}
