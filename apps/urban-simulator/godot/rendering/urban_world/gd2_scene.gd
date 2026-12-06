extends Node3D
const VisualV2 = preload("res://visual_v2/visual_assets.gd")
## Render-only scene. Existing native TLS renderer is authoritative; no duplicate lights.
const COLORS = [Color("2563eb"),Color("0f766e"),Color("d97706"),Color("9333ea"),Color("db2777"),Color("0891b2"),Color("65a30d"),Color("475569")]
const DEVICE_COLORS = {"IOC":Color("1d4ed8"),"EDGE_STATION":Color("0e7490"),"CCTV_CAMERA":Color("334155"),"VARIABLE_MESSAGE_SIGN":Color("334155"),"CONTROL_CABINET":Color("64748b"),"COMMAND_UAV":Color("1d4ed8"),"SIGNAL_UAV":Color("dc2626"),"GUIDE_UAV":Color("d97706"),"SCOUT_UAV":Color("0f766e")}
const STATE_COLORS = {"OBSERVED":Color("16a34a"),"PARTIAL":Color("ca8a04"),"ESTIMATED":Color("2563eb"),"STALE":Color("ea580c"),"LINK_OFFLINE":Color("dc2626"),"HARDWARE_FAULT":Color("be123c"),"RECOVERING":Color("d97706"),"READBACK":Color("16a34a"),"MODELED_ONLINE":Color("0f766e"),"NOT_DEPLOYED":Color("94a3b8"),"UNKNOWN":Color("64748b")}
var scene_data: Dictionary={}
var device_rows: Dictionary={}
var device_nodes: Dictionary={}
var markers: Dictionary={}
var role_labels: Dictionary={}
var overlay_roots: Dictionary={}
var coverage_nodes: Dictionary={}
var cluster_nodes: Dictionary={}
var cluster_colors: Dictionary={}
var selected_cluster: String=""
var selected_boundaries: MeshInstance3D
var health: Dictionary={}
var selected_id: String=""
var selected_node: Node3D
var materials: Dictionary={}
var box: BoxMesh=BoxMesh.new()
var cylinder: CylinderMesh=CylinderMesh.new()
var sphere: SphereMesh=SphereMesh.new()
var lod_close: bool=false
var last_view_size: float=0.0
var last_target: Vector3=Vector3.INF
var options: Dictionary={"devices":true,"nominal":false,"available":false,"overlap":false,"blind":false,"clusters":false,"boundaries":false,"selected":true}

func v(a: Array) -> Vector3:
    return Vector3(float(a[0]),float(a[1]),float(a[2]))

func mat(col: Color) -> StandardMaterial3D:
    var key: String=col.to_html()
    if not materials.has(key):
        var m:=StandardMaterial3D.new()
        m.albedo_color=col;m.shading_mode=BaseMaterial3D.SHADING_MODE_UNSHADED;m.cull_mode=BaseMaterial3D.CULL_DISABLED
        materials[key]=m
    return materials[key]

func part(parent: Node3D,mesh: Mesh,at: Vector3,size: Vector3,col: Color) -> MeshInstance3D:
    var node:=MeshInstance3D.new()
    node.mesh=mesh;node.position=at;node.scale=size;node.material_override=mat(col);node.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF;parent.add_child(node)
    return node

func root_for(key: String) -> Node3D:
    var node:=Node3D.new();add_child(node);overlay_roots[key]=node;node.visible=bool(options.get(key,false));return node

func make_model(d: Dictionary) -> void:
    var ident: String=str(d["device_id"]);var k: String=str(d["subtype"])
    if k=="TRAFFIC_LIGHT":return
    var node:=Node3D.new();overlay_roots["devices"].add_child(node);node.position=v(d["display_position"]);node.rotation.y=-deg_to_rad(float(d["heading_deg"]));device_nodes[ident]=node
    var col: Color=DEVICE_COLORS.get(k,Color("64748b"));var dark:=Color("172554");var white:=Color("e2e8f0")
    match k:
        "IOC":
            if not VisualV2.v3_enabled() or not VisualV2.attach(node,"shop",Vector3(6,4,5),Vector3.ZERO):
                part(node,box,Vector3(0,2,0),Vector3(6,4,5),col)
                part(node,box,Vector3(0,4.25,0),Vector3(6.4,0.5,5.4),white)
            part(node,box,Vector3(0,2.5,-2.51),Vector3(4,0.8,0.12),col)
            part(node,cylinder,Vector3(0,5.2,0),Vector3(0.12,1.4,0.12),dark)
        "EDGE_STATION":
            if not VisualV2.v3_enabled() or not VisualV2.attach(node,"house",Vector3(3,2.2,2.6),Vector3.ZERO):
                part(node,box,Vector3(0,1.1,0),Vector3(3,2.2,2.6),col)
                part(node,box,Vector3(0,2.35,0),Vector3(3.4,0.25,3),white)
            part(node,box,Vector3(0,1.7,-1.31),Vector3(1.8,.45,.08),col)
            part(node,cylinder,Vector3(0.8,3.5,0),Vector3(0.10,2,0.10),dark)
            part(node,sphere,Vector3(0.8,4.6,0),Vector3(0.35,0.35,0.35),white)
        "CCTV_CAMERA":
            var h: float=maxf(0.2,float(d["position"][1])-float(d["ground_position"][1]))
            part(node,cylinder,Vector3(0,-h/2,0),Vector3(0.15,h,0.15),white)
            var head:=Node3D.new();node.add_child(head);head.rotation.x=-deg_to_rad(float(d["pitch_deg"]))
            if not VisualV2.enabled() or not VisualV2.attach(head,"camera",Vector3(.48,.34,.90),Vector3(0,0,-.28),true):
                part(head,box,Vector3(0,0,-0.28),Vector3(0.48,0.34,0.9),white)
                part(head,box,Vector3(0,0,-0.75),Vector3(0.34,0.25,0.12),dark)
        "VARIABLE_MESSAGE_SIGN":
            var h: float=maxf(0.2,float(d["position"][1])-float(d["ground_position"][1]))
            part(node,cylinder,Vector3(0,-h/2,0),Vector3(0.18,h,0.18),white)
            part(node,box,Vector3(0,0,0),Vector3(2.7,1.05,0.24),col)
            # Blank modeled readback: no fake message or directive on the panel.
            part(node,box,Vector3(0,0,-0.15),Vector3(2.45,0.8,0.06),Color("0b1220"))
        "CONTROL_CABINET":
            part(node,box,Vector3(0,0.72,0),Vector3(0.9,1.44,0.6),col)
            part(node,box,Vector3(0,0.85,-0.32),Vector3(0.55,0.45,0.06),white)
        _:
            # Parked role-specific silhouettes: platform, cross frame, and different mission payloads.
            part(node,box,Vector3(0,0.06,0),Vector3(2.4,0.12,2.4),Color("475569"))
            if not VisualV2.enabled() or not VisualV2.attach(node,"uav",Vector3(1.9,.55,1.9),Vector3(0,.13,0)):
                part(node,box,Vector3(0,0.48,0),Vector3(0.8,0.32,0.9),col)
                part(node,box,Vector3(0,0.48,0),Vector3(1.9,0.10,0.20),dark)
                part(node,box,Vector3(0,0.48,0),Vector3(0.20,0.10,1.9),dark)
                for at in [Vector3(-0.85,0.54,0),Vector3(0.85,0.54,0),Vector3(0,0.54,-0.85),Vector3(0,0.54,0.85)]:
                    part(node,cylinder,at,Vector3(0.48,0.04,0.48),white)
            match k:
                "COMMAND_UAV":part(node,cylinder,Vector3(0,0.85,0),Vector3(0.12,0.55,0.12),white)
                "SIGNAL_UAV":
                    for i in range(3):part(node,sphere,Vector3(float(i-1)*0.28,0.42,-0.53),Vector3(0.22,0.22,0.22),Color("46505a"))
                "GUIDE_UAV":part(node,box,Vector3(0,0.82,-0.15),Vector3(1.0,0.5,0.13),Color("fbbf24"))
                "SCOUT_UAV":part(node,sphere,Vector3(0,0.33,-0.53),Vector3(0.38,0.38,0.38),Color("0f172a"))
    var badge:=Label3D.new();badge.font_size=26;badge.outline_size=5;badge.pixel_size=.025
    badge.billboard=BaseMaterial3D.BILLBOARD_ENABLED;badge.modulate=Color("f5fbff")
    var role: String={"IOC":"IOC","EDGE_STATION":"STATION","CCTV_CAMERA":"CCTV","VARIABLE_MESSAGE_SIGN":"VMS","CONTROL_CABINET":"TỦ ĐIỀU KHIỂN","COMMAND_UAV":"COMMAND UAV","SIGNAL_UAV":"SIGNAL UAV","GUIDE_UAV":"GUIDE UAV","SCOUT_UAV":"SCOUT UAV"}.get(k,k)
    badge.text=role+(" · ĐỖ" if k.ends_with("_UAV") else "")
    badge.position=Vector3.UP*float({"IOC":6.2,"EDGE_STATION":5.4,"CCTV_CAMERA":.8,"VARIABLE_MESSAGE_SIGN":1.1,"CONTROL_CABINET":1.9}.get(k,1.5))
    badge.visible=false;node.add_child(badge);role_labels[ident]=badge
    var marker:=MeshInstance3D.new();marker.mesh=sphere;marker.position=v(d["display_position"])+Vector3.UP*float({"IOC":6.5,"EDGE_STATION":5.7,"CCTV_CAMERA":1.0,"VARIABLE_MESSAGE_SIGN":1.35,"CONTROL_CABINET":2.0}.get(k,1.8));marker.material_override=mat(STATE_COLORS["UNKNOWN"]);marker.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF;overlay_roots["devices"].add_child(marker);markers[ident]=marker

func append_line(vertices: PackedVector3Array, points: Array, height: float, width: float) -> PackedVector3Array:
    # One batched strip per category, no lane/segment MeshInstance explosion.
    for j in range(points.size()-1):
        var a: Vector3=v(points[j])+Vector3.UP*height;var b: Vector3=v(points[j+1])+Vector3.UP*height
        var flat:=Vector3(b.x-a.x,0,b.z-a.z)
        if flat.length_squared()<0.00000001:continue
        var side:=Vector3(-flat.z,0,flat.x).normalized()*width/2
        vertices.append(a-side);vertices.append(b-side);vertices.append(b+side);vertices.append(a-side);vertices.append(b+side);vertices.append(a+side)

    return vertices

func batch(parent: Node3D, lines: Array, col: Color, height: float, width: float) -> MeshInstance3D:
    var vertices:=PackedVector3Array()
    for points in lines:vertices=append_line(vertices,points,height,width)
    var instance:=MeshInstance3D.new();parent.add_child(instance)
    if not vertices.is_empty():
        var arrays: Array=[];arrays.resize(Mesh.ARRAY_MAX);arrays[Mesh.ARRAY_VERTEX]=vertices
        var mesh:=ArrayMesh.new();mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES,arrays);instance.mesh=mesh;instance.material_override=mat(col);instance.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    return instance

func paths(rows: Array) -> Array:
    var result: Array=[]
    for row: Dictionary in rows:result.append(row["points"])
    return result

func build(data: Dictionary) -> bool:
    if data.get("identity")==null:return false
    cylinder.radial_segments=12;cylinder.rings=1;cylinder.height=1.0;cylinder.top_radius=0.5;cylinder.bottom_radius=0.5;sphere.radius=0.5;sphere.height=1.0;sphere.radial_segments=12;sphere.rings=6
    scene_data=data
    for key in options:root_for(key)
    selected_node=overlay_roots["selected"]
    for d: Dictionary in data["devices"]:
        var did: String=d["device_id"]
        if device_rows.has(did):return false
        device_rows[did]=d;make_model(d)
    var i: int=0
    for c: Dictionary in data["clusters"]:
        var cid: String=c["cluster_id"]
        var color: Color=Color("94a3b8") if c["residual"] else COLORS[i%COLORS.size()]
        cluster_colors[cid]=color
        cluster_nodes[cid]=batch(overlay_roots["clusters"],c["lines"],color,0.13,1.1)
        if not c["lines"].is_empty() and cluster_nodes[cid].mesh==null:return false
        i+=1
    batch(overlay_roots["nominal"],paths(data["nominal"]),Color("0891b2"),0.19,1.2)
    batch(overlay_roots["overlap"],paths(data["overlap"]),Color("a855f7"),0.25,1.7)
    batch(overlay_roots["blind"],paths(data["blind"]),Color("94a3b8"),0.17,0.7)
    for cid in data["cameras"]:
        coverage_nodes[cid]=batch(overlay_roots["available"],paths(data["cameras"][cid]["intervals"]),Color("16a34a"),0.23,1.1);coverage_nodes[cid].visible=false
        if coverage_nodes[cid].mesh==null:return false
    selected_boundaries=batch(overlay_roots["boundaries"],boundary_paths(""),Color("f59e0b"),0.35,0.7)
    return device_rows.size()==int(data["counts"]["devices"]) and device_nodes.size()==int(data["counts"]["rendered_devices"])

func boundary_paths(cid: String) -> Array:
    var arrows: Array=[]
    for row: Dictionary in scene_data["boundaries"]:
        if not cid.is_empty() and cid not in [row["from_cluster"],row["to_cluster"]]:continue
        var a: Vector3=v(row["points"][0]);var b: Vector3=v(row["points"][1]);var flat:=Vector3(b.x-a.x,0,b.z-a.z)
        if flat.length_squared()<0.0001:continue
        var back: Vector3=-flat.normalized()*minf(2.0,flat.length()/2.0);var side:=Vector3(-back.z,0,back.x)*0.55
        var h1: Vector3=b+back+side;var h2: Vector3=b+back-side
        arrows.append([[a.x,a.y,a.z],[b.x,b.y,b.z],[h1.x,h1.y,h1.z]])
        arrows.append([[b.x,b.y,b.z],[h2.x,h2.y,h2.z]])
    return arrows

func select_cluster(cid: String) -> void:
    selected_cluster=cid if cluster_nodes.has(cid) else ""
    var adjacent: Dictionary={}
    for row: Dictionary in scene_data["boundaries"]:
        if row["from_cluster"]==selected_cluster:adjacent[row["to_cluster"]]=true
        if row["to_cluster"]==selected_cluster:adjacent[row["from_cluster"]]=true
    for key in cluster_nodes:
        cluster_nodes[key].visible=selected_cluster.is_empty() or key==selected_cluster or adjacent.has(key)
        cluster_nodes[key].material_override=mat(Color("06b6d4") if key==selected_cluster else cluster_colors[key])
    if is_instance_valid(selected_boundaries):selected_boundaries.free()
    selected_boundaries=batch(overlay_roots["boundaries"],boundary_paths(selected_cluster),Color("f59e0b"),0.35,0.7)

func set_layer(key: String,on: bool) -> void:
    if not overlay_roots.has(key):return
    options[key]=on;overlay_roots[key].visible=on

func set_view(target: Vector3,view_size: float) -> void:
    var close: bool=view_size<300.0
    if last_view_size>0 and close==lod_close and absf(view_size-last_view_size)<1 and target.distance_to(last_target)<3:return
    lod_close=close;last_view_size=view_size;last_target=target
    for id in device_nodes:
        var p: Vector3=device_nodes[id].position
        var near: bool=close and Vector2(p.x-target.x,p.z-target.z).length()<maxf(70.0,view_size*1.2)
        device_nodes[id].visible=near or id==selected_id and close
        markers[id].visible=true
        var s: float=0.28 if near else clampf(view_size*0.009,2.2,40.0);markers[id].scale=Vector3(s,s,s)
        var lab: Label3D=role_labels[id]
        lab.visible=near and (id==selected_id or (view_size<=65.0 and Vector2(p.x-target.x,p.z-target.z).length()<14.0))
        lab.pixel_size=clampf(view_size/720.0*.65,.008,.10)

func apply_health(row: Dictionary) -> void:
    health=row
    var active: Array=row.get("active_cameras",[])
    for cid in coverage_nodes:coverage_nodes[cid].visible=cid in active
    var states: Dictionary=row.get("devices",{})
    for id in markers:
        var state: String=str(states.get(id,{}).get("state","NOT_DEPLOYED" if str(device_rows[id]["subtype"]).ends_with("_UAV") else "UNKNOWN"))
        markers[id].material_override=mat(STATE_COLORS.get(state,STATE_COLORS["UNKNOWN"]))

func select_device(id: String) -> void:
    selected_id=id if device_rows.has(id) else ""
    for child in selected_node.get_children():child.free()
    if selected_id.is_empty():return
    var d: Dictionary=device_rows[id]
    var p: Vector3=v(d["display_position"]);var a: Vector3=v(d["position"])
    part(selected_node,cylinder,p+Vector3.UP*0.18,Vector3(3.6,0.05,3.6),Color("06b6d4"))
    if p.distance_to(a)>0.1:batch(selected_node,[[d["position"],d["display_position"]]],Color("06b6d4"),0.3,0.28)
    if scene_data["cameras"].has(id):
        var c: Dictionary=scene_data["cameras"][id]
        batch(selected_node,[c["fov"]],Color("22d3ee"),0.32,0.5)
        batch(selected_node,paths(c["intervals"]),Color("06b6d4"),0.31,1.5)
    elif scene_data["relations"].has(id):batch(selected_node,paths(scene_data["relations"][id]),Color("06b6d4"),0.31,1.5)
    elif d["subtype"] in ["IOC","EDGE_STATION","COMMAND_UAV"]:
        var links: Array=[];var lines: Array=[]
        for child_id in device_rows:
            var r: Dictionary=device_rows[child_id]
            if r.get("parent_id")==id:
                if r["subtype"]!="TRAFFIC_LIGHT":links.append([d["display_position"],r["display_position"]])
                if scene_data["cameras"].has(child_id):lines.append_array(paths(scene_data["cameras"][child_id]["intervals"]))
        batch(selected_node,links,Color("0891b2"),1.0,0.35);batch(selected_node,lines,Color("06b6d4"),0.31,1.4)
    last_view_size=0.0

func pick(camera: Camera3D,at: Vector2) -> String:
    if not bool(options["devices"]):return ""
    var best: String="";var distance: float=15.0
    for id in markers:
        var marker: MeshInstance3D=markers[id];var p: Vector3=marker.global_position
        if camera.is_position_behind(p):continue
        var delta: float=camera.unproject_position(p).distance_to(at)
        if delta<distance:best=id;distance=delta
    return best

func closure_inventory() -> Dictionary:
    var counts: Dictionary={};var meshes: Dictionary={};var assets: Dictionary={};var ids: Array=[];var tls: Array=[];var invalid: Array=[]
    for id in device_rows:
        var d: Dictionary=device_rows[id];var k: String=str(d["subtype"]);ids.append(str(id));counts[k]=int(counts.get(k,0))+1
        if k=="TRAFFIC_LIGHT":
            tls.append(str(d.get("native_tls_id","")))
            if device_nodes.has(id):invalid.append(str(id)+":duplicate TLS device mesh")
            continue
        if not device_nodes.has(id):invalid.append(str(id)+":no model");continue
        var node: Node3D=device_nodes[id];var amount: int=0;var imported: bool=false
        for c in node.find_children("*","MeshInstance3D",true,false):
            var mi: MeshInstance3D=c as MeshInstance3D
            if mi!=null and mi.mesh!=null:
                amount+=1
                if mi.has_meta("visual_v2_asset"):imported=true
        meshes[k]=int(meshes.get(k,0))+amount
        if imported:assets[k]=int(assets.get(k,0))+1
        if amount==0 or not role_labels.has(id):invalid.append(str(id)+":missing visual")
        if k in ["IOC","EDGE_STATION","CCTV_CAMERA","COMMAND_UAV","SIGNAL_UAV","GUIDE_UAV","SCOUT_UAV"] and not imported:invalid.append(str(id)+":asset fallback")
        if node.position.distance_to(v(d["display_position"]))>=.01:invalid.append(str(id)+":anchor")
    ids.sort();tls.sort()
    return {"subtypes":counts,"device_ids":ids,"native_tls_ids":tls,"rendered":device_nodes.size(),"mesh_parts_by_type":meshes,"imported_by_type":assets,"invalid":invalid,"uav_scope":"CONFIGURED_PARKED_NOT_DEPLOYED"}

func describe() -> String:
    if selected_id.is_empty():return "Chọn thiết bị ReFlux trên bản đồ hoặc danh sách."
    var d: Dictionary=device_rows[selected_id];var h: Dictionary=health.get("devices",{}).get(selected_id,{})
    var s: String="%s\n%s · %s\nTrạm/cha: %s"%[selected_id,d["subtype"],str(h.get("state","UNKNOWN")),str(d.get("parent_id","—"))]
    if d["subtype"]=="CCTV_CAMERA":s+="\nFOV %.0f° · %.0f m\nPhủ hình học %.1f m làn"%[float(d["fov_h_deg"]),float(d["range_m"]),float(d["nominal_m"])]
    if d["subtype"]=="VARIABLE_MESSAGE_SIGN":s+="\nReadback: "+("trống (xác nhận mô phỏng)" if h.get("readback")!=null else "UNKNOWN")
    if str(d["subtype"]).ends_with("_UAV"):s+="\nĐỗ cấu hình · chưa triển khai"
    s+="\nCụm: %d · %s"%[d["cluster_ids"].size(),str(d["capability_set"])]
    return s
