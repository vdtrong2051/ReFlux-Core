extends "res://chunked_renderer.gd"
const VisualV2 = preload("res://visual_v2/visual_assets.gd")
## Original procedural low-poly models, one mesh/material per class, forward -Z.
var physical_size := Vector3.ONE
var empty_age: Dictionary = {}
var evicted := 0

func append_mesh(st: SurfaceTool, mesh: Mesh, at: Vector3, color: Color, basis: Basis = Basis.IDENTITY) -> void:
    var arrays := mesh.surface_get_arrays(0)
    var vertices: PackedVector3Array=arrays[Mesh.ARRAY_VERTEX]
    var normals: PackedVector3Array=arrays[Mesh.ARRAY_NORMAL]
    var indices: PackedInt32Array=arrays[Mesh.ARRAY_INDEX]
    for idx in indices:
        st.set_color(color)
        st.set_normal(basis*normals[idx])
        st.add_vertex(basis*vertices[idx]+at)

func box(st: SurfaceTool,size: Vector3,at: Vector3,color: Color) -> void:
    var mesh:=BoxMesh.new();mesh.size=size;append_mesh(st,mesh,at,color)

func wheel(st: SurfaceTool,radius: float,width: float,at: Vector3,color: Color) -> void:
    var mesh:=CylinderMesh.new();mesh.top_radius=radius;mesh.bottom_radius=radius;mesh.height=width;mesh.radial_segments=10;mesh.rings=1
    append_mesh(st,mesh,at,color,Basis(Vector3.BACK,PI/2))

func configure_class(kind: String, spec: Dictionary, detail: bool, height_min: float, height_max: float, use_asset: bool=true) -> bool:
    if kind=="car" and detail:return configure("kenney",height_min,height_max)
    low_y=height_min;high_y=height_max
    var w:=float(spec["width"]);var h:=float(spec["height"]);var l:=float(spec["length"])
    physical_size=Vector3(w,h,l)
    if detail and use_asset and VisualV2.enabled() and kind in ["bus","truck","motorcycle"]:
        var entry: Dictionary=VisualV2.entry(kind)
        if not entry.is_empty():
            var bounds: AABB=entry["bounds"]
            # Cidade bus/truck headlights are at negative Z. Scooter axis is inferred from its bounds.
            var yaw: float=0.0
            if kind=="motorcycle":
                yaw=PI/2.0 if bounds.size.x>bounds.size.z else 0.0
                var override_yaw: String=OS.get_environment("REFLUX_SCOOTER_YAW_DEG")
                if override_yaw.is_valid_float():yaw=deg_to_rad(float(override_yaw))
            var facing:=Transform3D(Basis(Vector3.UP,yaw),Vector3.ZERO)
            var fit: Transform3D=VisualV2.fit(facing*bounds,physical_size)*facing
            for p: Dictionary in entry["parts"]:parts.append({"mesh":p["mesh"],"pose":fit*p["pose"],"material":p["material"]})
            asset_bounds=AABB(Vector3(-w/2,0,-l/2),physical_size)
            return not parts.is_empty()
    var color:=Color(str(spec["color"]));var dark:=Color("263649");var glass:=Color("9ccad8")
    var st:=SurfaceTool.new();st.begin(Mesh.PRIMITIVE_TRIANGLES)
    if not detail:
        box(st,Vector3(w,h,l),Vector3(0,h/2,0),color)
    elif kind=="motorcycle":
        box(st,Vector3(w*.34,h*.42,l*.72),Vector3(0,h*.42,0),color)
        for z in [-l*.34,l*.34]:wheel(st,minf(h*.22,l*.14),w*.24,Vector3(0,minf(h*.22,l*.14),z),dark)
        box(st,Vector3(w*.85,h*.08,l*.12),Vector3(0,h*.76,-l*.25),dark)
        box(st,Vector3(w*.48,h*.12,l*.3),Vector3(0,h*.64,l*.12),dark)
        box(st,Vector3(w*.45,h*.13,l*.12),Vector3(0,h*.64,-l*.42),Color("fff3b0"))
    elif kind=="truck":
        box(st,Vector3(w,h*.22,l),Vector3(0,h*.22,0),dark)
        box(st,Vector3(w*.98,h*.76,l*.29),Vector3(0,h*.62,-l*.345),color)
        box(st,Vector3(w*.92,h*.79,l*.65),Vector3(0,h*.605,l*.16),Color("dbe2e9"))
        box(st,Vector3(w*.78,h*.23,.045),Vector3(0,h*.76,-l*.5+.02),glass)
    else:
        box(st,Vector3(w,h*.77,l),Vector3(0,h*.60,0),color)
        for x in [-w*.5,w*.5]:
            box(st,Vector3(.045,h*.24,l*.80),Vector3(x,h*.77,0),glass)
            for z in [-l*.30,-l*.1,l*.1,l*.30]:box(st,Vector3(.06,h*.24,.08),Vector3(x,h*.77,z),color)
        box(st,Vector3(w*.85,h*.24,.05),Vector3(0,h*.76,-l*.5+.02),glass)
    if detail and kind!="motorcycle":
        for x in [-w*.43,w*.43]:
            for z in [-l*.33,l*.33]:wheel(st,h*.14,w*.19,Vector3(x,h*.14,z),dark)
    var mesh:=st.commit();var mat:=StandardMaterial3D.new();mat.vertex_color_use_as_albedo=true
    parts.append({"mesh":mesh,"pose":Transform3D.IDENTITY,"material":mat})
    asset_bounds=AABB(Vector3(-w/2,0,-l/2),physical_size)
    return mesh!=null

func normalized_pose(part: Dictionary,length_m: float) -> Transform3D:
    if asset_yaw_correction!=0.0:return super.normalized_pose(part,length_m)
    return Transform3D(Basis.from_scale(Vector3(1,1,length_m/physical_size.z)),Vector3.ZERO)*part["pose"]

func evict_empty() -> void:
    # Keep short-lived empty groups for reuse, release groups that remain empty.
    for key in groups.keys():
        var nodes: Array=groups[key]
        if nodes.is_empty():continue
        if nodes[0].multimesh.visible_instance_count>0:
            empty_age.erase(key);continue
        empty_age[key]=int(empty_age.get(key,0))+1
        if int(empty_age[key])>=120:
            for node: MultiMeshInstance3D in nodes:node.queue_free()
            groups.erase(key);empty_age.erase(key);evicted+=1
