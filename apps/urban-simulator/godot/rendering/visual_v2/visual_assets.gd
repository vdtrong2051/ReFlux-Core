extends RefCounted
## Asset-only helpers; no traffic topology, no new simulated devices.
const BASE="res://assets/visual_v2/"
const MODELS={"bus":"bus.glb","truck":"truck.glb","motorcycle":"scooter.glb","palm":"palm.glb","tree":"tree.glb","camera":"cctv.glb","uav":"quadcopter.glb","landmark":"dragon_bridge.glb"}
const V3_MODELS={"house":"house.glb","townhouse":"townhouse.glb","shop":"shop.glb","hotel":"hotel.glb","apartment":"apartment.glb","tower":"tower.glb","streetlamp":"streetlamp.glb","bench":"bench.glb"}
static var models: Dictionary={}
static var materials: Dictionary={}
static func enabled() -> bool:
    return OS.get_environment("REFLUX_VISUAL_BASELINE")!="1"
static func v3_enabled() -> bool:
    return enabled() and OS.get_environment("REFLUX_VISUAL_V3")!="0"
static func collect(node: Node3D,parent: Transform3D,parts: Array[Dictionary],boxes: Array[AABB]) -> void:
    var pose: Transform3D=parent*node.transform
    if node is MeshInstance3D:
        var mi:=node as MeshInstance3D
        if mi.mesh!=null:
            var mesh: Mesh=mi.mesh
            parts.append({"mesh":mesh,"pose":pose,"material":mi.material_override})
            boxes.append(pose*mesh.get_aabb())
    for child in node.get_children():
        if child is Node3D:collect(child as Node3D,pose,parts,boxes)
static func entry(key: String) -> Dictionary:
    if models.has(key):return models[key]
    if not MODELS.has(key) and not V3_MODELS.has(key):return {}
    var path: String=BASE+str(MODELS[key]) if MODELS.has(key) else "res://assets/visual_v3/"+str(V3_MODELS[key])
    var scene:=load(path) as PackedScene
    if scene==null:return {}
    var root:=scene.instantiate() as Node3D
    if root==null:return {}
    var parts: Array[Dictionary]=[];var boxes: Array[AABB]=[]
    collect(root,Transform3D.IDENTITY,parts,boxes);root.free()
    if boxes.is_empty():return {}
    var bounds: AABB=boxes[0]
    for b: AABB in boxes:bounds=bounds.merge(b)
    if minf(bounds.size.x,minf(bounds.size.y,bounds.size.z))<=0.0001:return {}
    var value: Dictionary={"parts":parts,"bounds":bounds};models[key]=value;return value
static func fit(bounds: AABB,size: Vector3,centred_y: bool=false) -> Transform3D:
    var scale: Vector3=size/bounds.size
    var centre: Vector3=bounds.get_center()
    var origin:=Vector3(-centre.x,-centre.y if centred_y else -bounds.position.y,-centre.z)*scale
    return Transform3D(Basis.from_scale(scale),origin)
static func attach(parent: Node3D,key: String,size: Vector3,at: Vector3,centred_y: bool=false) -> bool:
    var e: Dictionary=entry(key)
    if e.is_empty():return false
    var t: Transform3D=fit(e["bounds"],size,centred_y);t.origin+=at
    for p: Dictionary in e["parts"]:
        var instance:=MeshInstance3D.new();instance.mesh=p["mesh"];instance.material_override=p["material"];parent.add_child(instance)
        instance.transform=t*p["pose"];instance.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
        instance.set_meta("visual_v2_asset",key)
    return true
static func tree_instances(root: Node3D,rows: Array) -> bool:
    var variants: Array[String]=["palm","tree"]
    for key: String in variants:
        if entry(key).is_empty():return false
    for variant in range(variants.size()):
        var e: Dictionary=entry(variants[variant]);var b: AABB=e["bounds"]
        var subset: Array=[]
        for i in range(rows.size()):
            if i%variants.size()==variant:subset.append(rows[i])
        if subset.is_empty():continue
        for p: Dictionary in e["parts"]:
            var mm:=MultiMesh.new();mm.transform_format=MultiMesh.TRANSFORM_3D;mm.mesh=p["mesh"];mm.instance_count=subset.size()
            for i in range(subset.size()):
                var r: Array=subset[i];var h: float=float(r[3]);var s: float=h/b.size.y
                var t:=Transform3D(Basis.from_scale(Vector3.ONE*s),Vector3(-b.get_center().x,-b.position.y,-b.get_center().z)*s)
                var rot:=Transform3D(Basis(Vector3.UP,float(i*37%360)*PI/180.0),Vector3(float(r[0]),float(r[1]),float(r[2])))
                mm.set_instance_transform(i,rot*t*p["pose"])
            var node:=MultiMeshInstance3D.new();node.multimesh=mm;node.material_override=p["material"];node.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF;root.add_child(node)
            node.set_meta("visual_v2_asset",variants[variant])
    return true
static func material(layer: int,urban: bool=false) -> ShaderMaterial:
    var cache_key: String=str(layer)+":"+str(urban)+":"+str(v3_enabled())
    if materials.has(cache_key):return materials[cache_key] as ShaderMaterial
    if layer==3 and v3_enabled():
        var river:=ShaderMaterial.new();river.shader=load("res://visual_v3/closure_river.gdshader") as Shader
        materials[cache_key]=river;return river
    var shader:=load("res://visual_v3/urban_material_v3.gdshader" if v3_enabled() else "res://visual_v2/urban_material.gdshader") as Shader
    var mat:=ShaderMaterial.new();mat.shader=shader;mat.set_shader_parameter("layer_kind",layer)
    if v3_enabled():mat.set_shader_parameter("urban_ground",1.0 if urban else 0.0)
    for key: String in ["asphalt","concrete","paving","grass"]:
        for channel: String in ["color","normal","rough"]:
            var tex:=load(BASE+key+"_"+channel+".jpg") as Texture2D
            mat.set_shader_parameter(key+"_"+channel,tex)
    materials[cache_key]=mat;return mat
static func lighting(env: Environment,sun: DirectionalLight3D) -> void:
    var sky:=Sky.new();var sky_mat:=ProceduralSkyMaterial.new()
    sky_mat.sky_top_color=Color("6499cc");sky_mat.sky_horizon_color=Color("c6deec");sky_mat.ground_bottom_color=Color("69735e");sky_mat.ground_horizon_color=Color("c6d1c5")
    sky.sky_material=sky_mat;env.sky=sky;env.background_mode=Environment.BG_SKY
    env.ambient_light_source=Environment.AMBIENT_SOURCE_COLOR;env.ambient_light_color=Color("e6efff");env.ambient_light_energy=0.66
    sun.light_color=Color("fff0d8");sun.light_energy=1.15;sun.shadow_enabled=true;sun.directional_shadow_max_distance=280.0
    if v3_enabled():
        sky_mat.sky_top_color=Color("6896c3");sky_mat.sky_horizon_color=Color("c6d7df");sky_mat.ground_bottom_color=Color("767769")
        env.ambient_light_color=Color("dbe4ec");env.ambient_light_energy=.56
        sun.light_color=Color("fff1e3");sun.light_energy=1.0;sun.directional_shadow_max_distance=220.0
        if RenderingServer.get_current_rendering_method()=="forward_plus":
            env.ssao_enabled=true;env.ssao_radius=1.6;env.ssao_intensity=1.25
