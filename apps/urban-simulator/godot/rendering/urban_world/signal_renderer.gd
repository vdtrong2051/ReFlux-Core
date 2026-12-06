extends Node3D
const VisualV2 = preload("res://visual_v2/visual_assets.gd")
## One head per controlled movement; raw SUMO linkIndex is the sole authority.
var heads: Array=[]
var states: Dictionary={}
var source: Dictionary={}
var lamps: MultiMesh
var mismatch:=0
const DARK=Color("35404a")
const RED=Color("e74742")
const AMBER=Color("ffce4d")
const GREEN=Color("31d76d")

func vec(v: Array) -> Vector3:return Vector3(float(v[0]),float(v[1]),float(v[2]))
func multimesh(mesh: Mesh,count: int,material: Material,colors: bool=false) -> MultiMesh:
    var mm:=MultiMesh.new();mm.transform_format=MultiMesh.TRANSFORM_3D;mm.use_colors=colors;mm.mesh=mesh;mm.instance_count=count
    var instance:=MultiMeshInstance3D.new();instance.multimesh=mm;instance.material_override=material;instance.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF;add_child(instance)
    return mm
func build(rows: Array) -> bool:
    heads=rows
    # Unsignalized networks have a valid empty signal layer.
    if heads.is_empty():return true
    var dark_mat:=StandardMaterial3D.new();dark_mat.albedo_color=Color("263649")
    var support_mat:=StandardMaterial3D.new();support_mat.albedo_color=Color("8998a9")
    if VisualV2.enabled():
        dark_mat.roughness=.55;support_mat.metallic=.48;support_mat.roughness=.42
    var lamp_mat:=StandardMaterial3D.new();lamp_mat.vertex_color_use_as_albedo=true;lamp_mat.shading_mode=BaseMaterial3D.SHADING_MODE_UNSHADED
    var box:=BoxMesh.new();box.size=Vector3(.62,1.48,.62)
    var housing:=multimesh(box,heads.size(),dark_mat)
    var sphere:=SphereMesh.new();sphere.radius=.22;sphere.height=.44;sphere.radial_segments=8;sphere.rings=4
    lamps=multimesh(sphere,heads.size()*3,lamp_mat,true)
    var approaches: Dictionary={}
    var seen: Dictionary={}
    for i in range(heads.size()):
        var row: Dictionary=heads[i];var ident:=str(row["id"])
        if seen.has(ident):return false
        seen[ident]=true
        var p:=vec(row["position"]);var m:=vec(row["mount"])
        housing.set_instance_transform(i,Transform3D(Basis.IDENTITY,p))
        for j in range(3):
            # Lamps offset just above/below housing; spherical lens visible from orbit angles.
            lamps.set_instance_transform(i*3+j,Transform3D(Basis.from_scale(Vector3(1.55,1,1.55)),p+Vector3(0,.48-j*.48,0)))
        var key:=str(row["tls"])+":"+str(row["approach"])
        if not approaches.has(key):approaches[key]={"mount":m,"end":p}
        elif m.distance_to(p)>m.distance_to(approaches[key]["end"]):approaches[key]["end"]=p
    var unit:=BoxMesh.new();unit.size=Vector3.ONE
    var supports:=multimesh(unit,approaches.size()*2,support_mat)
    var idx:=0
    for row: Dictionary in approaches.values():
        var m: Vector3=row["mount"];var end: Vector3=row["end"];var top:=Vector3(m.x,end.y+.8,m.z)
        supports.set_instance_transform(idx,Transform3D(Basis.from_scale(Vector3(.16,top.y-m.y,.16)),(m+top)*.5));idx+=1
        var arm_end:=Vector3(end.x,top.y,end.z);var direction:=arm_end-top;var dist:=maxf(direction.length(),.1)
        var basis:=Basis.looking_at(direction.normalized() if direction.length()>.001 else Vector3.FORWARD,Vector3.UP)
        basis=basis*Basis.from_scale(Vector3(.16,.16,dist))
        supports.set_instance_transform(idx,Transform3D(basis,(top+arm_end)*.5));idx+=1
    update_signals([]);return true

func color_for(code: String,j: int) -> Color:
    if j==0 and code in ["r","u"]:return RED
    if j==1 and code in ["y","Y"]:return AMBER
    if j==2 and code in ["g","G","s"]:return GREEN
    if j==1 and code in ["o","u"]:return AMBER
    return DARK
func update_signals(signals: Array) -> void:
    source.clear()
    for s: Dictionary in signals:source[str(s["id"])]=s
    for i in range(heads.size()):
        var h: Dictionary=heads[i];var id:=str(h["id"]);var tls:=str(h["tls"]);var code:="?"
        if source.has(tls):
            var raw:=str(source[tls]["state"]);var index:=int(h["index"])
            if index<0 or index>=raw.length():mismatch+=1
            else:code=raw.substr(index,1)
        if states.get(id,"")==code:continue
        states[id]=code
        for j in range(3):lamps.set_instance_color(i*3+j,color_for(code,j))
func sample() -> Dictionary:
    for i in range(heads.size()):
        var code:=str(states.get(str(heads[i]["id"]),"?"))
        for j in range(3):
            var actual:=lamps.get_instance_color(i*3+j);var expected:=color_for(code,j)
            if absf(actual.r-expected.r)>.04 or absf(actual.g-expected.g)>.04 or absf(actual.b-expected.b)>.04:mismatch+=1
    return states.duplicate()
func closure_readback() -> Dictionary:
    var controllers: Dictionary={};var errors: Array=[];var observed: Dictionary={}
    for i in range(heads.size()):
        var h: Dictionary=heads[i];var tls: String=str(h["tls"]);var id: String=str(h["id"]);var idx: int=int(h["index"])
        controllers[tls]=true
        if not source.has(tls):errors.append(id+":missing controller state");continue
        var raw: String=str(source[tls]["state"])
        if idx<0 or idx>=raw.length():errors.append(id+":linkIndex");continue
        var code: String=raw.substr(idx,1);observed[code]=int(observed.get(code,0))+1
        if states.get(id,"?")!=code:errors.append(id+":state mismatch")
        for j in range(3):
            var actual: Color=lamps.get_instance_color(i*3+j);var wanted: Color=color_for(code,j)
            if absf(actual.r-wanted.r)>.04 or absf(actual.g-wanted.g)>.04 or absf(actual.b-wanted.b)>.04:errors.append(id+":lamp mismatch")
    var ids: Array=controllers.keys();ids.sort();var live: Array=source.keys();live.sort()
    return {"head_count":heads.size(),"controller_ids":ids,"live_controller_ids":live,"codes":observed,"errors":errors,"mismatch_counter":mismatch}

func pick(camera: Camera3D,at: Vector2) -> String:
    if not visible:return ""
    var best:="";var distance:=18.0
    for row: Dictionary in heads:
        var p:=vec(row["position"])
        if camera.is_position_behind(p):continue
        var d:=camera.unproject_position(p).distance_to(at)
        if d<distance:distance=d;best=str(row["id"])
    return best
func describe(id: String) -> String:
    for row: Dictionary in heads:
        if str(row["id"])!=id:continue
        var tls:=str(row["tls"]);var code:=str(states.get(id,"?"));var text: String={"G":"Xanh (ưu tiên)","g":"Xanh (nhường đường)","r":"Đỏ","y":"Vàng","Y":"Vàng","o":"Chế độ nhấp nháy","O":"Tắt điều khiển","u":"Đỏ/vàng","s":"Rẽ sau khi dừng"}.get(code,"Chưa có dữ liệu")
        return "Nút giao: %s\nLuồng: %s → %s\nChỉ số: %d\nPha: %s\nTín hiệu: %s"%[tls,row["from_lane"],row["to_lane"],int(row["index"]),str(source.get(tls,{}).get("phase","—")),text]
    return ""
