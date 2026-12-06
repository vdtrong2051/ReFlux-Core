extends Control
const VisualV2 = preload("res://visual_v2/visual_assets.gd")
const Design = preload("res://ui/design.gd")
const GD2Scene = preload("res://urban_world/gd2_scene.gd")
var gd2_scene: Variant
var gd2_panel: PopupPanel
var gd2_device: OptionButton
var gd2_cluster: OptionButton
var gd2_info: Label
var gd2_layers: Dictionary={}
var gd2_fault_buttons: Dictionary={}
var gd2_health_at: int=0
const Renderer = preload("res://chunked_renderer.gd")
const MixedRenderer = preload("res://urban_world/mixed_renderer.gd")
const Signals = preload("res://urban_world/signal_renderer.gd")
var signal_renderer: Variant
var signal_selected := ""
var signal_samples: Dictionary={}
var vehicle_catalog: Dictionary={}
var render_classes: Dictionary={}
var overview_frames: Array[float]=[]
var close_frames: Array[float]=[]
var close_view:=false
var draw_samples: Array[int]=[]
var video_samples: Array[int]=[]
var primitive_samples: Array[int]=[]
var lod_seen: Dictionary={"near":0,"far":0}
const StaticWorld = preload("res://urban_world/static_world.gd")
var urban_world: Variant
var world_stats: Dictionary = {}
var peer := WebSocketPeer.new()
const MAP_PAGE_BYTES: int=1048576
const MAP_TRANSFER_LIMIT: int=134217728
var map_transfer: Dictionary={}
var map_parts: Array[PackedByteArray]=[]
var map_transfer_started: int=0
var url := ""
var mode := "manual"
var managed_dir := ""
var managed_ready := false
var managed_poll_at := 0
var report_path := ""
var initial := "cross"
var connected := false
var closing := false
var close_at := 0
var started_at := 0
var status := "CONNECTING"
var allowed: Array = []
var request_no := 0
var pending := ""
var pending_at := 0
var last_ack := true
var scenario := "cross"
var geometry: Dictionary = {}
# D1-R render-only headroom. Never modify the native 100ms clock or vehicle set.
var d1r_heavy: bool=false
var d1r_saved_fps: int=0
var d1r_saved_vsync: DisplayServer.VSyncMode=DisplayServer.VSYNC_ENABLED

func d1r_render_budget() -> void:
    var wanted: bool=is_instance_valid(d1_scene) and targets.size()>=(350 if d1r_heavy else 500)
    if wanted==d1r_heavy:return
    if wanted:
        d1r_saved_fps=Engine.max_fps
        d1r_saved_vsync=DisplayServer.window_get_vsync_mode()
        DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
        Engine.max_fps=40
    else:
        Engine.max_fps=d1r_saved_fps
        DisplayServer.window_set_vsync_mode(d1r_saved_vsync)
    d1r_heavy=wanted

const GISScene = preload("res://urban_world/gis_environment.gd")
var d1_scene: Variant
var d1_preset: int=1
var d1_status: String="L1"
var c2_event: Dictionary = {}
var c2_overlay: Node3D
var run_id := ""
var tick := 0
var targets: Dictionary = {}
var prior: Dictionary = {}
var poses: Dictionary = {}
var metadata: Dictionary = {}
var arrival_ms := 0
var interval_ms := 100.0
var selected := ""
var following := false
var present := false
var saved_window_mode := Window.MODE_WINDOWED
var selected_marker: MeshInstance3D
var signal_count := 0
var d3_control: Dictionary={}
var d3_seen: Dictionary={}
var min_steady := 2147483647
var missing_data := 0
var left_hidden := false
var right_hidden := false
var view_mode := "3d"
var v3_perspective: bool=false
var camera_target := Vector3.ZERO
var overview_center := Vector3.ZERO
var overview_size := 200.0
var overview_bounds := AABB()
var auto_fit := true
var layout_checks: Array = []
var header_row: HBoxContainer
var toolbar_row: HBoxContainer
var yaw := 0.785398
var pitch := 0.9
var renderer: Variant
var world: Node3D
var roads: Node3D
var camera: Camera3D
var viewport: SubViewport
var canvas: SubViewportContainer
var left: PanelContainer
var right: PanelContainer
var header: Control
var toolbar: Control
var footer: Label
var feedback: Label
var summary: Label
var inspector: Label
var performance: Label
var choice: OptionButton
var reconnect: Button
var buttons: Dictionary = {}
var layers: Dictionary = {}
var confirmation: ConfirmationDialog
var queued_action := ""
var update_at := 0
var test_error := ""
var checks: Array[String] = []
var received: Array[int] = []
var lags: Array[float] = []
var frames: Array[float] = []
var last_frame_us := 0
var first_tick_ms := 0
var last_tick_ms := 0
var max_vehicles := 0
var interpolated := 0
var last_part_count := 0

func label(text: String, size_px: int = 16, muted: bool = false, wrap: bool = true) -> Label:
    var l := Label.new()
    l.text = text
    l.add_theme_font_size_override("font_size",size_px)
    if muted: l.add_theme_color_override("font_color",Color("475569"))
    l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART if wrap else TextServer.AUTOWRAP_OFF
    if not wrap:
        l.size_flags_vertical = Control.SIZE_SHRINK_CENTER
    return l
func button(parent: Node, text: String, action: Callable, primary: bool = false) -> Button:
    var b := Button.new()
    b.text = text
    b.custom_minimum_size.y = 42
    if parent is HBoxContainer:
        b.size_flags_vertical = Control.SIZE_SHRINK_CENTER
    b.pressed.connect(action)
    if primary:
        Design.primary(b)
    parent.add_child(b)
    return b
func panel(parent: Node, width: float) -> PanelContainer:
    var p := PanelContainer.new()
    p.custom_minimum_size.x = width
    parent.add_child(p)
    return p
func section(p: Node) -> VBoxContainer:
    # Scrollable side panels cannot force the entire workspace to exceed window height.
    var scroll := ScrollContainer.new()
    scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
    scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO
    scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
    p.add_child(scroll)
    var v := VBoxContainer.new()
    v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    scroll.add_child(v)
    return v
func sep(p: Node) -> void:
    p.add_child(HSeparator.new())
func spacer(p: Node) -> void:
    var c := Control.new()
    c.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    p.add_child(c)

func _ready() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size()!=4 and args.size()!=5:
        push_error("Workspace launcher required")
        get_tree().quit(1)
        return
    url=args[0];mode=args[1];report_path=args[2];initial=args[3]
    if args.size()==5:managed_dir=args[4]
    get_window().title="ReFlux — Mô phỏng đô thị"
    get_window().min_size=Vector2i(1150,680)
    get_tree().auto_accept_quit=false
    theme=Design.build()
    var bg := ColorRect.new()
    bg.color=Color("f1f5f9")
    bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    bg.mouse_filter=Control.MOUSE_FILTER_IGNORE
    add_child(bg)
    var margin := MarginContainer.new()
    margin.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    for k in ["margin_left","margin_right","margin_top","margin_bottom"]:
        margin.add_theme_constant_override(k,10)
    add_child(margin)
    var stack := VBoxContainer.new()
    margin.add_child(stack)
    var hp := panel(stack,0)
    header=hp
    var h := HBoxContainer.new();hp.add_child(h);header_row=h
    hp.size_flags_vertical=Control.SIZE_SHRINK_BEGIN
    h.add_child(label("ReFlux",24,false,false));h.add_child(label("/  Mô phỏng đô thị",18,true,false));spacer(h)
    button(h,"ReFlux GD2",gd2_open)
    button(h,"Trợ giúp",show_help)
    buttons["present"]=button(h,"Trình diễn",toggle_presentation)
    button(h,"Thoát",request_exit)
    var tp := panel(stack,0);toolbar=tp
    var t := HBoxContainer.new();tp.add_child(t);toolbar_row=t
    tp.size_flags_vertical=Control.SIZE_SHRINK_BEGIN
    t.add_child(label("Kịch bản",15,true,false))
    choice=OptionButton.new();choice.custom_minimum_size=Vector2(218,42)
    choice.size_flags_vertical=Control.SIZE_SHRINK_CENTER
    for k in ["cross","200","500","1000","sandbox"]:
        choice.add_item(Design.TEXT[k]);choice.set_item_metadata(choice.item_count-1,k)
    choice.item_selected.connect(select_scenario);t.add_child(choice)
    buttons["start"]=button(t,"Bắt đầu",func(): send_control("start"),true)
    buttons["pause"]=button(t,"Tạm dừng",pause_resume)
    buttons["reset"]=button(t,"Đặt lại",func(): confirm_control("reset"))
    buttons["stop"]=button(t,"Kết thúc",func(): confirm_control("stop"))
    spacer(t)
    reconnect=button(t,"Kết nối lại",connect_peer)
    feedback=label("Đang chuẩn bị môi trường mô phỏng…",15,true,false);feedback.clip_text=true;stack.add_child(feedback)
    var content := HBoxContainer.new();content.size_flags_vertical=Control.SIZE_EXPAND_FILL;stack.add_child(content)
    left=panel(content,220);var lv:=section(left)
    lv.add_child(label("Không gian",19));lv.add_child(label("Góc nhìn",14,true))
    buttons["overview"]=button(lv,"Toàn cảnh",reset_camera)
    buttons["top"]=button(lv,"Bản đồ 2D",top_camera)
    buttons["3d"]=button(lv,"Góc nhìn 3D",orbit_camera)
    sep(lv);lv.add_child(label("Lớp hiển thị",17))
    for k in ["roads","vehicles"]:
        var ch:=CheckBox.new();ch.text="Đường bộ" if k=="roads" else "Phương tiện";ch.button_pressed=true
        ch.toggled.connect(func(on: bool): change_layer(k,on));lv.add_child(ch);layers[k]=ch
    for k in ["buildings","greenery","infrastructure","signals"]:
        var ch:=CheckBox.new();ch.text={"buildings":"Công trình","greenery":"Cây xanh","infrastructure":"Hạ tầng","signals":"Đèn tín hiệu"}[k];ch.button_pressed=true;ch.disabled=true
        ch.toggled.connect(func(on: bool): change_layer(k,on));lv.add_child(ch);layers[k]=ch
    lv.add_child(label("Chất lượng cảnh quan",14,true))
    var graphics:=OptionButton.new()
    graphics.add_item("Performance",0);graphics.add_item("Balanced",1);graphics.add_item("Presentation",2);graphics.select(d1_preset)
    graphics.item_selected.connect(func(i: int):
        d1_preset=i
        if is_instance_valid(d1_scene):d1_scene.set_preset(i)
    )
    lv.add_child(graphics)
    lv.add_child(label("© OpenStreetMap contributors",12,true))
    sep(lv);lv.add_child(label("Điều hướng",17));lv.add_child(label("Cuộn: thu phóng\nChuột giữa: di chuyển\nChuột phải: xoay\nNhấp xe: chọn\nHome: toàn cảnh",14,true))
    var center:=VBoxContainer.new();center.size_flags_horizontal=Control.SIZE_EXPAND_FILL;content.add_child(center)
    var viewbar:=HBoxContainer.new();center.add_child(viewbar)
    buttons["left"]=button(viewbar,"Lớp hiển thị",toggle_left)
    buttons["right"]=button(viewbar,"Thông tin",toggle_right)
    spacer(viewbar)
    button(viewbar,"−",func(): zoom(1.2));button(viewbar,"+",func(): zoom(0.8));button(viewbar,"Toàn cảnh",reset_camera)
    canvas=SubViewportContainer.new();canvas.stretch=true;canvas.size_flags_vertical=Control.SIZE_EXPAND_FILL;canvas.size_flags_horizontal=Control.SIZE_EXPAND_FILL;canvas.mouse_filter=Control.MOUSE_FILTER_STOP;center.add_child(canvas)
    viewport=SubViewport.new();viewport.own_world_3d=true;viewport.render_target_update_mode=SubViewport.UPDATE_ALWAYS;canvas.add_child(viewport)
    canvas.gui_input.connect(camera_input)
    canvas.resized.connect(func():
        if auto_fit and is_instance_valid(camera):call_deferred("fit_camera")
    )
    right=panel(content,260);var rv:=section(right)
    rv.add_child(label("Thông tin mô phỏng",18));summary=label("Chưa có phiên",16);rv.add_child(summary)
    sep(rv);rv.add_child(label("Đối tượng đã chọn",18));inspector=label("Nhấp vào xe hoặc đèn tín hiệu.",15,true);rv.add_child(inspector)
    buttons["follow"]=button(rv,"Theo dõi phương tiện",toggle_follow)
    buttons["clear"]=button(rv,"Bỏ chọn",clear_selection)
    sep(rv);rv.add_child(label("Hiệu năng",18));performance=label("FPS —",15);rv.add_child(performance)
    footer=label("Đang kết nối • SUMO chưa chạy",15,true,false);footer.clip_text=true;stack.add_child(footer)
    confirmation=ConfirmationDialog.new();confirmation.title="Xác nhận thao tác";confirmation.ok_button_text="Xác nhận";confirmation.cancel_button_text="Hủy";confirmation.confirmed.connect(func(): send_control(queued_action));add_child(confirmation)
    Design.style_dialog(confirmation,theme)
    gd2_init_panel();create_world();connect_peer();refresh_controls()
    if mode=="bench" and initial=="1000" and DisplayServer.screen_get_size().x>=1920 and DisplayServer.screen_get_size().y>=1080:
        get_window().mode=Window.MODE_FULLSCREEN
    if mode!="manual":call_deferred("automated")

func show_help() -> void:
    var dialog:=AcceptDialog.new();dialog.title="Hướng dẫn sử dụng";dialog.dialog_text="Chọn kịch bản rồi Bắt đầu. Tạm dừng để xem trạng thái.\nCuộn chuột để thu phóng; kéo chuột giữa để di chuyển; chuột phải để xoay.\nNhấp xe để xem thông tin; nhấp đúp hoặc F để theo dõi.\nHome: toàn cảnh. Esc: bỏ chọn hoặc thoát trình diễn.\nĐặt lại tạo phiên SUMO mới. Kết thúc đóng phiên hiện tại.";dialog.ok_button_text="Đóng";add_child(dialog);Design.style_dialog(dialog,theme);dialog.confirmed.connect(dialog.queue_free);dialog.canceled.connect(dialog.queue_free);dialog.popup_centered(Vector2i(580,310))
func reject_map_transfer(reason: String) -> Variant:
    map_transfer.clear();map_parts.clear();fail_test(reason)
    peer.close(1008,"invalid static map transfer")
    return null

func acknowledge_map_page(data: Dictionary) -> void:
    var ack: Dictionary={"schema_version":1,"kind":"map_page_ack","transfer_id":data["transfer_id"],"index":int(data["index"])}
    if peer.send_text(JSON.stringify(ack))!=OK:reject_map_transfer("map page acknowledgement failed")

func accept_map_page(data: Dictionary) -> Variant:
    if data.get("kind")!="map_page":
        if not map_transfer.is_empty():return reject_map_transfer("interleaved map transfer")
        return data
    if data.size()!=8 or data.get("schema_version")!=1 or not ["map","observer_map","gd2_scene"].has(data.get("transfer_kind")):
        return reject_map_transfer("map page fields")
    for key in ["index","count","total_bytes"]:
        if not data.has(key) or not (data[key] is float or data[key] is int) or not is_finite(float(data[key])) or float(data[key])!=floorf(float(data[key])):
            return reject_map_transfer("map page integer")
    var index: int=int(data["index"]);var count: int=int(data["count"]);var total: int=int(data["total_bytes"])
    if index<0 or index>=count or count>128 or total<=8388608 or total>MAP_TRANSFER_LIMIT or count!=int(ceil(float(total)/float(MAP_PAGE_BYTES))):
        return reject_map_transfer("map page bounds")
    if not data.get("transfer_id") is String or str(data["transfer_id"]).length()!=64 or not data.get("payload") is String or str(data["payload"]).length()>1398104:
        return reject_map_transfer("map page identity/payload")
    if map_transfer.is_empty():
        if index!=0:return reject_map_transfer("map transfer must start at zero")
        map_transfer={"transfer_id":data["transfer_id"],"count":count,"total_bytes":total,"transfer_kind":data["transfer_kind"]};map_transfer_started=Time.get_ticks_msec()
    if map_transfer["transfer_id"]!=data["transfer_id"] or int(map_transfer["count"])!=count or int(map_transfer["total_bytes"])!=total or map_transfer["transfer_kind"]!=data["transfer_kind"] or index!=map_parts.size() or Time.get_ticks_msec()-map_transfer_started>30000:
        return reject_map_transfer("map page sequence/timeout")
    var bytes: PackedByteArray=Marshalls.base64_to_raw(str(data["payload"]))
    var wanted: int=MAP_PAGE_BYTES if index<count-1 else total-MAP_PAGE_BYTES*(count-1)
    if bytes.size()!=wanted:return reject_map_transfer("map page length")
    map_parts.append(bytes)
    if map_parts.size()<count:
        acknowledge_map_page(data)
        return null
    var payload: PackedByteArray=PackedByteArray()
    for part in map_parts:payload.append_array(part)
    var hasher:=HashingContext.new();hasher.start(HashingContext.HASH_SHA256);hasher.update(payload)
    if payload.size()!=total or hasher.finish().hex_encode()!=str(map_transfer["transfer_id"]):
        return reject_map_transfer("map transfer checksum")
    var complete: Variant=JSON.parse_string(payload.get_string_from_utf8())
    if not complete is Dictionary or complete.get("kind")!=map_transfer["transfer_kind"]:
        return reject_map_transfer("map transfer payload kind")
    acknowledge_map_page(data)
    map_transfer.clear();map_parts.clear()
    return complete

func connect_peer() -> void:
    if closing or connected:return
    map_transfer.clear();map_parts.clear()
    peer=WebSocketPeer.new();peer.inbound_buffer_size=8388608
    status="CONNECTING";started_at=Time.get_ticks_msec();pending="";feedback.text="Đang kết nối dịch vụ mô phỏng…"
    if peer.connect_to_url(url)!=OK:status="DISCONNECTED"
    refresh_controls()
func send_control(action: String, key: String = "") -> void:
    if not connected or not pending.is_empty() or action not in allowed:return
    request_no+=1;pending=str(request_no);pending_at=Time.get_ticks_msec();last_ack=false
    var msg: Dictionary={"kind":"control","action":action,"request_id":pending}
    if action=="select":msg["scenario"]=key
    if peer.send_text(JSON.stringify(msg))!=OK:pending="";feedback.text="Không thể gửi yêu cầu. Kiểm tra kết nối."
    refresh_controls()
func select_scenario(index: int) -> void:
    send_control("select",str(choice.get_item_metadata(index)))
func pause_resume() -> void:
    send_control("resume" if status=="PAUSED" else "pause")
func confirm_control(action: String) -> void:
    if action not in allowed:return
    queued_action=action
    confirmation.dialog_text="Phiên hiện tại sẽ được thay thế bằng phiên mới. Tiếp tục?" if action=="reset" else "Kết thúc phiên mô phỏng hiện tại?"
    confirmation.popup_centered(Vector2i(520,156))
func refresh_controls() -> void:
    if buttons.is_empty():return
    var ready:=connected and pending.is_empty() and not geometry.is_empty()
    for k in ["start","reset","stop"]:buttons[k].disabled=not (ready and k in allowed)
    buttons["pause"].text="Tiếp tục" if status=="PAUSED" else "Tạm dừng"
    buttons["pause"].disabled=not (ready and ("pause" in allowed or "resume" in allowed))
    choice.disabled=not (ready and "select" in allowed)
    reconnect.disabled=connected or status=="CONNECTING"
    buttons["follow"].disabled=selected.is_empty()
    buttons["clear"].disabled=selected.is_empty() and signal_selected.is_empty() and (not is_instance_valid(gd2_scene) or gd2_scene.selected_id.is_empty())
    buttons["follow"].text="Ngừng theo dõi" if following else "Theo dõi phương tiện"
func create_world() -> void:
    if is_instance_valid(world):world.free()
    gd2_scene=null;gd2_health_at=0
    d1_scene=null;d1_status="L1"
    urban_world=null;signal_renderer=null;world_stats={};signal_selected=""
    world=Node3D.new();viewport.add_child(world)
    roads=Node3D.new();world.add_child(roads)
    var env:=WorldEnvironment.new();env.environment=Environment.new();env.environment.background_mode=Environment.BG_COLOR;env.environment.background_color=Color("adc7d7");env.environment.ambient_light_source=Environment.AMBIENT_SOURCE_COLOR;env.environment.ambient_light_color=Color.WHITE;env.environment.ambient_light_energy=0.62;world.add_child(env)
    var sun:=DirectionalLight3D.new();sun.rotation_degrees=Vector3(-48,-35,0);sun.light_energy=1.08;world.add_child(sun)
    if VisualV2.enabled():VisualV2.lighting(env.environment,sun)
    camera=Camera3D.new();world.add_child(camera);camera.projection=Camera3D.PROJECTION_ORTHOGONAL;camera.keep_aspect=Camera3D.KEEP_HEIGHT;camera.far=20000;camera.current=true
    selected_marker=MeshInstance3D.new();var ring:=TorusMesh.new();ring.inner_radius=1.8;ring.outer_radius=2.0;selected_marker.mesh=ring
    var highlight:=StandardMaterial3D.new();highlight.albedo_color=Color("06b6d4");highlight.shading_mode=BaseMaterial3D.SHADING_MODE_UNSHADED;selected_marker.material_override=highlight;world.add_child(selected_marker);selected_marker.visible=false
    renderer=null
func vec(a: Array) -> Vector3:return Vector3(float(a[0]),float(a[1]),float(a[2]))
func load_map(g: Dictionary, urban: Variant = null, signal_heads: Array = [], specs: Dictionary = {}) -> void:
    geometry=g;create_world();clear_state();vehicle_catalog=specs;signal_samples.clear();render_classes.clear()
    var road_mat:=StandardMaterial3D.new();road_mat.albedo_color=Color("505c69")
    var bounds:=AABB();var first:=true
    for row: Dictionary in g["surfaces"]:
        var vertices:=PackedVector3Array();var normals:=PackedVector3Array()
        for p: Array in row["vertices"]:vertices.append(vec(p))
        for p: Array in row["normals"]:normals.append(vec(p))
        if urban!=null and urban.get("world_kind", "")=="real_l1":
            for p: Vector3 in vertices:
                if first:bounds=AABB(p,Vector3.ZERO);first=false
                else:bounds=bounds.expand(p)
        else:
            var arrays:=[];arrays.resize(Mesh.ARRAY_MAX);arrays[Mesh.ARRAY_VERTEX]=vertices;arrays[Mesh.ARRAY_NORMAL]=normals
            var mesh:=ArrayMesh.new();mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES,arrays)
            if urban==null:
                var road:=MeshInstance3D.new();road.mesh=mesh;road.material_override=road_mat;roads.add_child(road)
            bounds=mesh.get_aabb() if first else bounds.merge(mesh.get_aabb());first=false
    if first:fail_test("empty map");return
    var ground:=MeshInstance3D.new();var gm:=BoxMesh.new();gm.size=Vector3(bounds.size.x+30,0.2,bounds.size.z+30);ground.mesh=gm
    var mat:=StandardMaterial3D.new();mat.albedo_color=Color("a6bd91");ground.material_override=mat;world.add_child(ground);ground.position=Vector3(bounds.get_center().x,bounds.position.y-0.15,bounds.get_center().z)
    if urban!=null:
        if urban["map_hash"]!=g["map_hash"] or urban["geometry_hash"]!=g["geometry_hash"]:fail_test("world/map identity mismatch");return
        urban_world=StaticWorld.new();world.add_child(urban_world)
        if not urban_world.build(urban,g["surfaces"]):fail_test("static world build failed");return
        world_stats=urban_world.stats
        for k in ["roads","buildings","greenery","infrastructure"]:urban_world.set_layer(k,layers[k].button_pressed)
    for k in ["buildings","greenery","infrastructure","signals"]:layers[k].disabled=urban==null
    if urban!=null:
        renderer=MixedRenderer.new();world.add_child(renderer)
        if not renderer.configure_catalog(specs,bounds.position.y,bounds.end.y) or not renderer.self_test():fail_test("mixed renderer self test failed");return
        signal_renderer=Signals.new();world.add_child(signal_renderer)
        if not signal_renderer.build(signal_heads):fail_test("signal geometry failed");return
        signal_renderer.visible=layers["signals"].button_pressed
    else:
        renderer=Renderer.new();world.add_child(renderer)
        if not renderer.configure("kenney",bounds.position.y,bounds.end.y) or not renderer.self_test():fail_test("renderer self test failed");return
    overview_bounds=bounds;overview_center=bounds.get_center();overview_size=maxf(bounds.size.x,bounds.size.z)*1.05
    if urban!=null and urban.get("world_kind", "")=="real_l1":
        d1_scene=GISScene.new();world.add_child(d1_scene)
        if d1_scene.open_package(g,urban):
            d1_scene.set_preset(d1_preset)
            ground.visible=false
            d1_status="GIS / L2"
            renderer.enable_gis_budget()
            for k in ["roads","buildings","greenery","infrastructure"]:d1_scene.set_layer(k,layers[k].button_pressed)
        else:
            d1_status="GIS fallback: "+str(d1_scene.error);push_warning(d1_status);d1_scene.free();d1_scene=null
    reset_camera()
    roads.visible=layers["roads"].button_pressed;renderer.visible=layers["vehicles"].button_pressed
func clear_state() -> void:
    if is_instance_valid(gd2_scene):gd2_scene.apply_health({})
    gd2_health_at=0
    d3_control.clear();d3_seen.clear()
    set_c2_event({})
    targets.clear();prior.clear();poses.clear();metadata.clear();run_id="";tick=0;signal_count=0;clear_selection()
    if renderer!=null:renderer.render_poses({})
    if signal_renderer!=null:signal_renderer.update_signals([])
func blend(now: int) -> void:
    var a:=clampf(float(now-arrival_ms)/interval_ms,0.0,1.0)
    if status=="PAUSED":a=1.0
    poses.clear();var moved:=false
    for id in targets:
        var end: Dictionary=targets[id];var begin: Dictionary=prior.get(id,end)
        var p0: Vector3=begin["p"];var p1: Vector3=end["p"]
        if a>0.0 and a<1.0 and p0.distance_to(p1)>0.001:moved=true
        poses[id]={"p":p0.lerp(p1,a),"yaw":lerp_angle(float(begin["yaw"]),float(end["yaw"]),a),"length":end["length"],"type_id":end.get("type_id","car")}
    if moved:interpolated+=1
func frame(data: Dictionary) -> void:
    if geometry.is_empty() or data.get("map_hash")!=geometry.get("map_hash") or data.get("geometry_hash")!=geometry.get("geometry_hash") or data.get("source")!="SUMO" or data.get("schema_version")!=1:
        fail_test("map/session mismatch");return
    var incoming:=str(data["run_id"]);var new_tick:=int(data["tick"])
    if incoming!=run_id:
        if new_tick!=0:fail_test("new session must begin at tick zero");return
        clear_state();run_id=incoming
    elif new_tick<=tick:fail_test("non-monotonic tick");return
    var now:=Time.get_ticks_msec();blend(now);prior=poses.duplicate()
    var next: Dictionary={};metadata.clear()
    for row: Dictionary in data["vehicles"]:
        var id:=str(row["id"])
        var pos:=vec(row["centre"])
        if next.has(id) or not pos.is_finite():fail_test("invalid vehicle snapshot");return
        next[id]={"p":pos,"yaw":float(row["yaw"]),"length":float(row["length_m"]),"type_id":str(row["type_id"])};metadata[id]=row
    if not selected.is_empty() and not next.has(selected):clear_selection()
    d3_control=data.get("d3_control",{})
    set_c2_event(data.get("c2_event",{}))
    if mode=="bench":
        for lease: Dictionary in d3_control.get("targets",[]):
            d3_seen[str(lease.get("target",""))]=str(lease.get("action",""))
    signal_count=data.get("signals",[]).size()
    if signal_renderer!=null:
        signal_renderer.update_signals(data.get("signals",[]))
        if new_tick>0 and (mode=="worldcheck" or (mode=="bench" and new_tick%10==0)):
            signal_samples[str(new_tick)]=signal_renderer.sample()
    missing_data=data.get("unavailable",[]).size()
    if mode=="bench" and new_tick>=10:min_steady=mini(min_steady,next.size())
    targets=next;interval_ms=clampf(float((new_tick-tick)*100),100.0,200.0);arrival_ms=now;tick=new_tick
    if mode=="bench" and tick>0:
        if received.is_empty():first_tick_ms=now
        received.append(tick);lags.append(maxf(0.0,Time.get_unix_time_from_system()*1000.0-float(data["sent_ms"])));last_tick_ms=now;max_vehicles=maxi(max_vehicles,targets.size())
func receive(data: Dictionary) -> void:
    match data.get("kind"):
        "map":
            if data.has("catalog"):
                choice.clear()
                for row: Dictionary in data["catalog"]:
                    var key: String = str(row["key"])
                    var name_text: String = str(row["label"])
                    if name_text.is_empty():name_text=str(Design.TEXT.get(key,key))
                    choice.add_item(name_text);choice.set_item_metadata(choice.item_count-1,key)
            scenario=str(data["scenario"]);load_map(data["geometry"],data.get("urban"),data.get("signal_heads",[]),data.get("vehicle_catalog",{}))
            if mode=="bench" and data.get("urban")!=null:
                for i in range(choice.item_count):
                    if str(choice.get_item_metadata(i))==scenario:choice.set_item_text(i,"Đô thị · "+scenario+" xe")
            for i in range(choice.item_count):
                if choice.get_item_metadata(i)==scenario:choice.select(i)
        "state":
            var was_connecting: bool=status=="CONNECTING"
            status=str(data["status"]);allowed=data["allowed"]
            if was_connecting and status=="NEW":feedback.text="Map đã sẵn sàng. Chọn Bắt đầu để mô phỏng."
            d3_control=data.get("d3_control",{})
            if status in ["STOPPED","NEW","FAILED"] and (not targets.is_empty() or not run_id.is_empty()):clear_state()
            refresh_controls()
        "ack":
            if str(data.get("request_id"))==pending:
                pending="";last_ack=bool(data.get("ok",false));feedback.text="Đã cập nhật phiên mô phỏng." if last_ack else "Không thể thực hiện. Kiểm tra trạng thái phiên và nhật ký."
                refresh_controls()
        "render_snapshot":frame(data)
        "gd2_scene":gd2_load(data)
        "gd2_health":gd2_accept_health(data)
func update_camera() -> void:
    if not is_instance_valid(camera):return
    camera.projection=Camera3D.PROJECTION_PERSPECTIVE if v3_perspective and not auto_fit and view_mode!="top" else Camera3D.PROJECTION_ORTHOGONAL
    camera.fov=37.0
    var direction:=Vector3(sin(yaw)*cos(pitch),sin(pitch),cos(yaw)*cos(pitch))
    var distance: float=maxf(camera.size,8.0 if v3_perspective else 30.0)*1.5
    # Compute conservative depth interval from the complete road AABB, not a fixed 20km.
    var half: Vector3=overview_bounds.size*0.5
    var radius: float=absf(direction.x)*half.x+absf(direction.y)*half.y+absf(direction.z)*half.z
    var offset: float=direction.dot(overview_bounds.get_center()-camera_target)
    if auto_fit:distance=maxf(distance,offset+radius+10.0)
    camera.position=camera_target+direction*distance
    camera.look_at(camera_target,Vector3.UP)
    camera.far=maxf(100.0,distance-offset+radius+maxf(10.0,radius*0.01))
    if is_instance_valid(d1_scene):
        camera.far+=600.0
        d1_scene.set_view(camera_target,camera.size)
func fit_camera() -> void:
    if not auto_fit or not is_instance_valid(camera) or geometry.is_empty():return
    camera_target=overview_center
    update_camera()
    var axis_x:=camera.global_transform.basis.x
    var axis_y:=camera.global_transform.basis.y
    var half:=overview_bounds.size*0.5
    var span_x:=2.0*(absf(axis_x.x)*half.x+absf(axis_x.y)*half.y+absf(axis_x.z)*half.z)
    var span_y:=2.0*(absf(axis_y.x)*half.x+absf(axis_y.y)*half.y+absf(axis_y.z)*half.z)
    var aspect:=float(maxi(viewport.size.x,1))/float(maxi(viewport.size.y,1))
    camera.size=maxf(10.0,1.16*maxf(span_y,span_x/aspect))
    update_camera()
func overview_yaw() -> float:
    if overview_bounds.size.x>2.0*overview_bounds.size.z:return 0.0
    if overview_bounds.size.z>2.0*overview_bounds.size.x:return PI*0.5
    return 0.785398
func reset_camera() -> void:
    if not is_instance_valid(camera):return
    v3_perspective=false;following=false;auto_fit=true;view_mode="3d";yaw=overview_yaw();pitch=0.9;camera_target=overview_center;camera.size=maxf(overview_size,10.0);fit_camera();refresh_controls()
func top_camera() -> void:
    following=false;view_mode="top";pitch=1.569; yaw=overview_yaw() if auto_fit else 0.0
    if auto_fit:fit_camera()
    else:update_camera()
func orbit_camera() -> void:
    following=false;view_mode="3d";pitch=0.9;yaw=overview_yaw()
    if auto_fit:fit_camera()
    else:update_camera()
func zoom(factor: float) -> void:
    auto_fit=false
    camera.size=clampf(camera.size*factor,8.0,maxf(overview_size*3,100.0));update_camera()
func clear_selection() -> void:
    selected="";signal_selected="";following=false
    if is_instance_valid(gd2_scene):gd2_scene.select_device("")
    if is_instance_valid(gd2_device) and gd2_device.item_count>0:gd2_device.select(0)
    refresh_controls()
func toggle_follow() -> void:
    if not poses.has(selected):return
    following=not following
    if following:auto_fit=false;camera.size=24;camera_target=poses[selected]["p"];update_camera()
    refresh_controls()
func pick(at: Vector2) -> String:
    if renderer==null or not renderer.visible:return ""
    var best:="";var dist:=18.0
    for id in poses:
        var p: Vector3=poses[id]["p"]+Vector3.UP*0.7
        if camera.is_position_behind(p):continue
        var d:=camera.unproject_position(p).distance_to(at)
        if d<dist:dist=d;best=id
    return best
func camera_input(event: InputEvent) -> void:
    if event is InputEventMouseButton and event.pressed:
        match event.button_index:
            MOUSE_BUTTON_WHEEL_UP:zoom(0.85)
            MOUSE_BUTTON_WHEEL_DOWN:zoom(1.18)
            MOUSE_BUTTON_LEFT:
                if is_instance_valid(gd2_scene):
                    var gd2_id: String=gd2_scene.pick(camera,event.position)
                    if not gd2_id.is_empty():gd2_select(gd2_id);return
                    gd2_scene.select_device("")
                selected=pick(event.position);following=false;signal_selected=""
                if selected.is_empty() and signal_renderer!=null:signal_selected=signal_renderer.pick(camera,event.position)
                if event.double_click and not selected.is_empty():toggle_follow()
                refresh_controls()
    elif event is InputEventMouseMotion:
        if event.button_mask & MOUSE_BUTTON_MASK_MIDDLE:
            following=false;auto_fit=false;var scale:=camera.size/maxf(float(viewport.size.y),1.0)
            var right_axis:=camera.global_transform.basis.x;var forward_axis:=Vector3(-sin(yaw),0,-cos(yaw))
            camera_target-=right_axis*event.relative.x*scale;camera_target-=forward_axis*event.relative.y*scale;update_camera()
        elif event.button_mask & MOUSE_BUTTON_MASK_RIGHT:
            following=false;auto_fit=false;view_mode="3d";yaw-=event.relative.x*0.007;pitch=clampf(pitch+event.relative.y*0.007,0.055 if v3_perspective else 0.25,1.52);update_camera()
func _unhandled_key_input(event: InputEvent) -> void:
    if not event is InputEventKey or not event.pressed or event.echo:return
    match event.keycode:
        KEY_HOME:reset_camera()
        KEY_P:
            if is_instance_valid(camera):
                v3_perspective=not v3_perspective;auto_fit=false;view_mode="3d";following=false;update_camera()
        KEY_G:
            if is_instance_valid(camera):
                v3_perspective=true;auto_fit=false;view_mode="3d";following=false;pitch=.10;camera.size=35.0;update_camera()
        KEY_F:
            if not following:toggle_follow()
        KEY_ESCAPE:
            if present:toggle_presentation()
            else:clear_selection()
func change_layer(key: String,on: bool) -> void:
    if is_instance_valid(urban_world):urban_world.set_layer(key,on)
    if is_instance_valid(d1_scene):d1_scene.set_layer(key,on)
    if key=="roads" and is_instance_valid(roads):roads.visible=on
    if key=="signals" and signal_renderer!=null:
        signal_renderer.visible=on
        if not on:signal_selected="";refresh_controls()
    if key=="vehicles" and renderer!=null:
        renderer.visible=on
        if not on:clear_selection()
func toggle_left() -> void:
    left_hidden=not left_hidden;left.visible=not left_hidden and not present
func toggle_right() -> void:
    right_hidden=not right_hidden;right.visible=not right_hidden and not present
func toggle_presentation() -> void:
    present=not present
    if present:
        saved_window_mode=get_window().mode;get_window().mode=Window.MODE_FULLSCREEN
    else:get_window().mode=saved_window_mode
    left.visible=not present and not left_hidden;right.visible=not present and not right_hidden;toolbar.visible=not present
    buttons["present"].text="Thoát trình diễn" if present else "Trình diễn"
func request_exit() -> void:
    closing=true;close_at=Time.get_ticks_msec();peer.close(1000,"workspace exit")
func _notification(what: int) -> void:
    if what==NOTIFICATION_WM_CLOSE_REQUEST:request_exit()
func _process(_dt: float) -> void:
    peer.poll();var now:=Time.get_ticks_msec()
    if is_instance_valid(d1_scene):
        d1_scene.set_view(camera_target,camera.size)
        d1_scene.pump()
        if not d1_scene.error.is_empty():d1_status="GIS error: "+str(d1_scene.error)
    if not managed_dir.is_empty() and not closing and now>=managed_poll_at:
        managed_poll_at=now+100
        if FileAccess.file_exists(managed_dir.path_join("stop-request")):
            request_exit()
        elif not managed_ready and connected and not geometry.is_empty() and test_error.is_empty():
            if (mode=="manual" and status in ["NEW","STOPPED","RUNNING","PAUSED"]) or (mode=="autostart" and status=="RUNNING" and tick>=10):
                var marker:=FileAccess.open(managed_dir.path_join("owner-ready"),FileAccess.WRITE)
                if marker==null:
                    fail_test("managed readiness marker could not be written")
                    request_exit()
                else:
                    marker.store_string("ready")
                    marker.close()
                    managed_ready=true
    if closing:
        if peer.get_ready_state()==WebSocketPeer.STATE_CLOSED or now-close_at>2500:get_tree().quit(0 if test_error.is_empty() else 1)
        return
    if peer.get_ready_state()==WebSocketPeer.STATE_OPEN:
        connected=true
        while peer.get_available_packet_count()>0:
            var d: Variant=JSON.parse_string(peer.get_packet().get_string_from_utf8())
            if d is Dictionary:
                var complete: Variant=accept_map_page(d)
                if complete is Dictionary:receive(complete)
            else:fail_test("invalid protocol message")
    elif peer.get_ready_state()==WebSocketPeer.STATE_CLOSED or (status=="CONNECTING" and now-started_at>15000):
        if status!="DISCONNECTED":
            connected=false;pending="";status="DISCONNECTED";allowed=[];clear_state();feedback.text="Mất kết nối. Chọn Kết nối lại để tạo phiên mới.";refresh_controls()
    if not pending.is_empty() and now-pending_at>15000:
        feedback.text="Yêu cầu quá thời gian. Kết nối lại để kiểm tra trạng thái.";peer.close(1000,"request timeout")
    d1r_render_budget()
    if is_instance_valid(gd2_scene):
        gd2_scene.set_view(camera_target,camera.size)
        if gd2_health_at>0 and now-gd2_health_at>3000:gd2_scene.apply_health({});gd2_health_at=0
    if renderer!=null:
        blend(now)
        if signal_renderer!=null:
            renderer.set_view(camera.size,float(viewport.size.y))
            if is_instance_valid(d1_scene):renderer.set_gis_target(camera_target,float(viewport.size.x)/maxf(float(viewport.size.y),1.0))
        renderer.render_poses(poses);last_part_count=renderer.last_count
        if signal_renderer!=null:
            render_classes.merge(renderer.rendered_types,true)
            lod_seen["near"]=maxi(int(lod_seen["near"]),renderer.lod_detail)
            lod_seen["far"]=maxi(int(lod_seen["far"]),renderer.lod_far)
        if renderer.invalid:fail_test("invalid MultiMesh instance count")
        if following and poses.has(selected):camera_target=poses[selected]["p"];update_camera()
        selected_marker.visible=poses.has(selected) and renderer.visible
        if selected_marker.visible:selected_marker.position=poses[selected]["p"]+Vector3.UP*0.06
        if canvas.get_global_rect().has_point(get_global_mouse_position()) and not confirmation.visible:
            var move:=Vector2((1.0 if Input.is_physical_key_pressed(KEY_D) else 0.0)-(1.0 if Input.is_physical_key_pressed(KEY_A) else 0.0),(1.0 if Input.is_physical_key_pressed(KEY_S) else 0.0)-(1.0 if Input.is_physical_key_pressed(KEY_W) else 0.0))
            var lift: float=(1.0 if Input.is_physical_key_pressed(KEY_E) else 0.0)-(1.0 if Input.is_physical_key_pressed(KEY_Q) else 0.0) if v3_perspective else 0.0
            if move.length_squared()>0.0 or absf(lift)>0.0:
                following=false;auto_fit=false;camera_target+=Vector3(cos(yaw),0,-sin(yaw))*move.x*camera.size*_dt
                camera_target+=Vector3(sin(yaw),0,cos(yaw))*move.y*camera.size*_dt
                camera_target.y+=lift*maxf(5.0,camera.size*.4)*_dt;update_camera()
    var us:=Time.get_ticks_usec()
    if mode=="bench" and status=="RUNNING" and tick>=10 and last_frame_us>0:
        var ms:=float(us-last_frame_us)/1000.0;frames.append(ms)
        if close_view:close_frames.append(ms)
        else:overview_frames.append(ms)
    last_frame_us=us
    if now-update_at>=200:
        update_at=now
        if mode=="bench" and status=="RUNNING" and tick>=10:
            draw_samples.append(int(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME)))
            primitive_samples.append(int(Performance.get_monitor(Performance.RENDER_TOTAL_PRIMITIVES_IN_FRAME)))
            video_samples.append(int(Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED)))
        summary.text="%s\n%d phương tiện\nThời gian: %.1f giây\nĐèn tín hiệu: %d"%[Design.TEXT.get(status,status),targets.size(),float(tick)/10.0,signal_count]
        footer.text="%s  |  SUMO: %s  |  Bước %d  |  FPS %d"%[Design.TEXT.get(status,status),"Đã kết nối" if connected and status in ["RUNNING","PAUSED"] else "Chưa chạy",tick,Engine.get_frames_per_second()]
        if not c2_event.is_empty():summary.text+="\nC2: "+str(c2_event.get("case",""))+" · "+str(c2_event.get("phase",""))
        if not d3_control.is_empty():
            var controlled: Array=d3_control.get("targets",[])
            footer.text+="  |  Điều hành: %d"%controlled.size()
            if d3_control.get("fallback")!=null:footer.text+=" · Dự phòng"
            if controlled.size()>0:
                var first: Dictionary=controlled[0]
                footer.text+=" · %s (%s)"%[str(first.get("target","")),str(first.get("action",""))]
        performance.text="FPS: %d\nĐối tượng: %d\nLượt vẽ: %d\nThiếu dữ liệu: %d"%[Engine.get_frames_per_second(),last_part_count,int(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME)),missing_data]
        if is_instance_valid(d1_scene):
            var gis_stats: Dictionary=d1_scene.stats()
            performance.text+="\nGIS: %s · %d/%d tile\nNhà OSM: %d"%[d1_status,int(gis_stats["loaded_tiles"]),int(gis_stats["total_tiles"]),int(gis_stats["counts"].get("buildings",0))]
        elif d1_status!="L1":performance.text+="\n"+d1_status
        if d1r_heavy:performance.text+="\nNgân sách hiển thị: 40 FPS"
        if not world_stats.is_empty():performance.text+="\nCông trình: %d\nNhóm tĩnh: %d"%[world_stats["buildings"],world_stats["batches"]]
        if signal_renderer!=null:performance.text+="\nChi tiết / giản lược: %d / %d"%[renderer.lod_detail,renderer.lod_far]
        gd2_refresh()
        if is_instance_valid(gd2_scene) and not gd2_scene.selected_id.is_empty():
            inspector.text=gd2_scene.describe()
        elif not signal_selected.is_empty() and signal_renderer!=null:
            inspector.text=signal_renderer.describe(signal_selected)
        elif metadata.has(selected):
            var row: Dictionary=metadata[selected];inspector.text="%s\nLoại: %s\nTốc độ: %.1f km/h\nLàn: %s"%[selected,vehicle_catalog.get(str(row["type_id"]),{}).get("label",row["type_id"]),float(row["speed_mps"])*3.6,row["lane_id"]]
        else:inspector.text="Nhấp vào xe hoặc đèn tín hiệu."
func fail_test(msg: String) -> void:
    test_error=msg;push_error(msg)
    if mode!="manual":write_report(false);request_exit()
    else:feedback.text="Lỗi dữ liệu mô phỏng. Kết nối lại để khôi phục.";peer.close(1000,"invalid state")
func wait_state(wanted: String, min_tick: int = 0, timeout: float = 20.0) -> bool:
    var end:=Time.get_ticks_msec()+int(timeout*1000)
    while Time.get_ticks_msec()<end and test_error.is_empty():
        if status==wanted and tick>=min_tick and pending.is_empty():return true
        await get_tree().process_frame
    return false
func check(ok: bool,name: String) -> bool:
    if not ok:fail_test(name);return false
    checks.append(name);return true
func layout_snapshot(tag: String) -> bool:
    var root_rect:=get_global_rect()
    var hr:=header.get_global_rect()
    var tr:=toolbar.get_global_rect()
    var cr:=canvas.get_global_rect()
    var fr:=footer.get_global_rect()
    var problems: Array[String]=[]
    if hr.size.y<42.0 or hr.size.y>80.0:problems.append("header height")
    if toolbar.visible and (tr.size.y<42.0 or tr.size.y>80.0):problems.append("toolbar height")
    if cr.size.x<root_rect.size.x*0.50 or cr.size.y<root_rect.size.y*0.60:problems.append("map usable area")
    for node: Control in [header,toolbar,canvas,footer,left,right]:
        if node.visible and not root_rect.grow(2.0).encloses(node.get_global_rect()):problems.append("out of bounds: "+str(node.name))
    if hr.end.y>cr.position.y or (toolbar.visible and tr.end.y>cr.position.y) or cr.end.y>fr.position.y+1.0:problems.append("vertical overlap")
    for row: HBoxContainer in [header_row,toolbar_row]:
        if not row.is_visible_in_tree():continue
        var previous_end: float=row.get_global_rect().position.x
        for child: Control in row.get_children():
            if not child.visible:continue
            var rect:=child.get_global_rect()
            if rect.position.x<previous_end-1.0 or not row.get_global_rect().grow(1.0).encloses(rect):problems.append("row overlap/out of bounds: "+str(child.name))
            if child is Label or child is Button:
                if rect.size.x+1.0<child.get_combined_minimum_size().x:problems.append("clipped row text: "+str(child.name))
                if child is Button and (rect.size.y<40.0 or rect.size.y>56.0):problems.append("button height")
                if child is Label and rect.size.y>40.0:problems.append("row label wrapped")
            previous_end=rect.end.x
    var result: Dictionary={"tag":tag,"root":[root_rect.size.x,root_rect.size.y],"header_height":hr.size.y,"toolbar_height":tr.size.y,"map":[cr.size.x,cr.size.y],"footer_bottom":fr.end.y,"problems":problems}
    layout_checks.append(result)
    print("[LAYOUT] "+JSON.stringify(result))
    return problems.is_empty()
func settle_layout() -> void:
    await get_tree().create_timer(0.35).timeout
    for i in range(3):await get_tree().process_frame
func capture_layout(tag: String) -> bool:
    await RenderingServer.frame_post_draw
    var image:=get_viewport().get_texture().get_image()
    return image!=null and image.save_png(report_path.get_base_dir().path_join("layout-"+tag+".png"))==OK
func check_resizes() -> bool:
    var saved_size:=get_window().size
    var tested:=0
    var usable:=DisplayServer.screen_get_usable_rect().size
    for target: Vector2i in [Vector2i(1150,680),Vector2i(1280,720),Vector2i(1366,768),Vector2i(1920,1080),Vector2i(2560,1440)]:
        if target.x+16>usable.x or target.y+48>usable.y:continue
        get_window().size=target
        await settle_layout()
        if not check(get_window().size==target,"actual resize "+str(target)):return false
        tested+=1
        var tag: String=str(target.x)+"x"+str(target.y)
        if not check(layout_snapshot(tag),"layout "+tag):return false
        if not check(await capture_layout(tag),"capture layout "+tag):return false
    if not check(tested>0,"at least one supported window size"):return false
    get_window().size=saved_size
    await settle_layout()
    return check(layout_snapshot("restored"),"restored layout")
func write_report(ok: bool) -> void:
    var f:=FileAccess.open(report_path,FileAccess.WRITE)
    if f==null:return
    var win:=get_window().size;var vs:=viewport.size;var screen:=DisplayServer.screen_get_size()
    f.store_string(JSON.stringify({"status":"PASS" if ok else "FAIL","world_stats":world_stats,"d3_seen":d3_seen,"signal_samples":signal_samples,"signal_mismatches":signal_renderer.mismatch if signal_renderer!=null else 0,"rendered_types":render_classes.keys(),"lod_seen":lod_seen,"evicted":renderer.evicted if signal_renderer!=null else 0,"draw_samples":draw_samples,"primitive_samples":primitive_samples,"video_samples":video_samples,"overview_frames":overview_frames,"close_frames":close_frames,"error":test_error,"checks":checks,"layout_checks":layout_checks,"ticks":received,"lag_ms":lags,"frame_ms":frames,"max_vehicles":max_vehicles,"min_steady":min_steady,"transfers":renderer.transfers if renderer!=null else 0,"interpolated":interpolated,"duration_ms":last_tick_ms-first_tick_ms,"window":[win.x,win.y],"viewport":[vs.x,vs.y],"screen":[screen.x,screen.y],"root_viewport":[get_viewport().get_texture().get_size().x,get_viewport().get_texture().get_size().y]}));f.close()
func automated() -> void:
    if not check(await wait_state("NEW"),"connect and initial map"):return
    if not check(not buttons["start"].disabled and buttons["pause"].disabled,"initial controls"):return
    if mode=="autostart":
        buttons["start"].pressed.emit()
        if not check(await wait_state("RUNNING",10,40.0),"managed local start"):return
        return
    if mode=="gd2e1":
        await gd2_automated()
        return
    if mode=="gd1b1":
        await gd1b1_automated()
        return
    if mode=="gd1b2":
        await gd1b2_automated()
        return
    if mode=="gd1b3":
        await gd1b3_automated()
        return
    if mode=="gd1c2":
        await gd1c2_automated()
        return
    await settle_layout()
    if not check(layout_snapshot("initial"),"initial layout"):return
    if mode=="worldcheck":
        if not check(world_stats.get("buildings",0)>=80 and world_stats.get("imported_assets",[]).size()==4 and world_stats.get("batches",0)>0,"world built from pinned assets"):return
        for k in ["buildings","greenery","infrastructure"]:
            layers[k].button_pressed=false
            if not check(not urban_world.roots[k].visible,"hide "+k):return
            layers[k].button_pressed=true
            if not check(urban_world.roots[k].visible,"show "+k):return
        if not check(await capture_layout("urban-overview"),"capture urban overview"):return
        buttons["top"].pressed.emit();await settle_layout()
        if not check(await capture_layout("urban-top"),"capture urban top"):return
        buttons["3d"].pressed.emit();buttons["start"].pressed.emit()
        if not check(await wait_state("RUNNING",50),"sandbox live SUMO"):return
        buttons["pause"].pressed.emit()
        if not check(await wait_state("PAUSED"),"sandbox pause"):return
        if not check(not poses.is_empty(),"live vehicles in sandbox"):return
        if not check(signal_renderer!=null and signal_renderer.heads.size()>0,"live signal heads"):return
        var saved: Dictionary=signal_renderer.sample();await get_tree().create_timer(.5).timeout
        if not check(saved==signal_renderer.sample(),"paused signal state"):return
        layers["signals"].button_pressed=false
        if not check(not signal_renderer.visible,"hide signals"):return
        layers["signals"].button_pressed=true
        if not check(signal_renderer.visible,"show signals"):return
        var head: Dictionary=signal_renderer.heads[0];auto_fit=false;camera_target=vec(head["position"]);camera.size=28;update_camera()
        signal_selected=signal_renderer.pick(camera,camera.unproject_position(camera_target));refresh_controls()
        if not check(not signal_selected.is_empty() and not signal_renderer.describe(signal_selected).is_empty(),"signal inspector"):return
        await settle_layout()
        if not check(await capture_layout("signal-inspector"),"capture signal inspector"):return
        reset_camera()
        if not check(await capture_layout("urban-live"),"capture live sandbox"):return
        send_control("stop")
        if not check(await wait_state("STOPPED"),"sandbox stop"):return
        write_report(true);request_exit();return
    if mode=="smoke":
        if not await check_resizes():return
        if not check(Design.button_readable(layers["roads"]) and Design.button_readable(layers["vehicles"]) and Design.button_readable(buttons["start"]),"theme readable button states"):return
    buttons["start"].pressed.emit()
    if mode=="bench":
        if signal_renderer!=null:
            if not check(await wait_state("RUNNING",100,40.0),"urban overview ticks"):return
            if not check(await capture_layout("urban-overview"),"urban benchmark overview"):return
            if not check(await wait_state("RUNNING",300,50.0),"urban overview segment"):return
            auto_fit=false;camera_target=vec(signal_renderer.heads[0]["position"]);camera.size=65;update_camera();close_view=true
            if not check(await wait_state("RUNNING",400,30.0),"urban close segment"):return
            if not check(await capture_layout("urban-close"),"urban benchmark close view"):return
        if not check(await wait_state("PAUSED",600,100.0),"600 actual ticks"):return
        if not check(last_part_count==int(initial) and max_vehicles==int(initial) and min_steady==int(initial),"instance count"):return
        if not check(layout_snapshot("benchmark-end"),"benchmark layout"):return
        if not check(await capture_layout("benchmark-end"),"capture benchmark layout"):return
        write_report(true);send_control("stop")
        if not await wait_state("STOPPED"):fail_test("stop failed");return
        request_exit();return
    if not check(await wait_state("RUNNING",30),"start and actual tick"):return
    buttons["pause"].pressed.emit()
    if not check(await wait_state("PAUSED"),"pause acknowledged"):return
    var paused_tick:=tick;var old_run:=run_id
    await get_tree().create_timer(0.8).timeout
    if not check(tick==paused_tick and not buttons["pause"].disabled and not poses.is_empty(),"paused clock and vehicles"):return
    buttons["top"].pressed.emit()
    if not check(view_mode=="top","top camera"):return
    buttons["3d"].pressed.emit()
    if not check(view_mode=="3d","orbit camera"):return
    var id:=str(poses.keys()[0]);var p: Vector3=poses[id]["p"]
    auto_fit=false;camera_target=p;camera.size=20;update_camera()
    selected=pick(camera.unproject_position(p+Vector3.UP*0.7));refresh_controls()
    if not check(selected==id,"screen-space vehicle selection"):return
    buttons["follow"].pressed.emit()
    if not check(following,"follow camera"):return
    toggle_left();toggle_right()
    if not check(not left.visible and not right.visible,"collapse panels"):return
    toggle_left();toggle_right();toggle_presentation()
    if not check(not toolbar.visible and not left.visible,"presentation mode"):return
    await settle_layout()
    if not check(layout_snapshot("presentation"),"presentation layout"):return
    if not check(await capture_layout("presentation"),"capture presentation"):return
    toggle_presentation();await settle_layout()
    if not check(layout_snapshot("presentation-restored"),"presentation restored layout"):return
    layers["vehicles"].button_pressed=false
    if not check(not renderer.visible,"vehicle layer"):return
    layers["vehicles"].button_pressed=true;reset_camera()
    buttons["pause"].pressed.emit()
    if not check(await wait_state("RUNNING",paused_tick+3),"resume advances same run"):return
    if not check(run_id==old_run,"resume identity"):return
    buttons["reset"].pressed.emit()
    await settle_layout()
    if not check(confirmation.visible and Design.dialog_readable(confirmation) and Design.button_readable(confirmation.get_cancel_button()),"theme readable confirmation"):return
    if not check(await capture_layout("confirmation"),"capture confirmation"):return
    confirmation.get_cancel_button().pressed.emit()
    await get_tree().process_frame
    if not check(not confirmation.visible and run_id==old_run and status=="RUNNING","cancel preserves run"):return
    buttons["reset"].pressed.emit();confirmation.get_ok_button().pressed.emit()
    if not check(await wait_state("RUNNING",3) and run_id!=old_run,"reset creates fresh run"):return
    buttons["stop"].pressed.emit();confirmation.get_ok_button().pressed.emit()
    if not check(await wait_state("STOPPED"),"stop acknowledged"):return
    choice.select(1);choice.item_selected.emit(1)
    var end:=Time.get_ticks_msec()+10000
    while (scenario!="200" or not pending.is_empty()) and Time.get_ticks_msec()<end:await get_tree().process_frame
    if not check(scenario=="200" and status=="NEW","scenario selector changes map"):return
    peer.close(1000,"test reconnect")
    if not check(await wait_state("DISCONNECTED"),"disconnect clears live state"):return
    await get_tree().create_timer(0.6).timeout;reconnect.pressed.emit()
    if not check(await wait_state("STOPPED"),"reconnect to safe stopped state"):return
    write_report(true);request_exit()


func gd1b1_phase(tag: String) -> bool:
    var base: String=report_path.get_base_dir()
    var f:=FileAccess.open(base.path_join("phase-"+tag+".json"),FileAccess.WRITE)
    if f==null:return false
    f.store_string(JSON.stringify({"scenario":scenario,"run_id":run_id,"tick":tick,"map_hash":geometry["map_hash"],"geometry_hash":geometry["geometry_hash"],"vehicles":targets.size()}));f.close()
    var deadline:=Time.get_ticks_msec()+25000
    while Time.get_ticks_msec()<deadline and test_error.is_empty():
        if FileAccess.file_exists(base.path_join("ack-"+tag)):return true
        await get_tree().process_frame
    return false

func gd1b1_choose(key: String) -> bool:
    for i in range(choice.item_count):
        if str(choice.get_item_metadata(i))==key:
            choice.select(i);choice.item_selected.emit(i)
            var deadline:=Time.get_ticks_msec()+15000
            while Time.get_ticks_msec()<deadline and test_error.is_empty():
                if scenario==key and status=="NEW" and pending.is_empty():return true
                await get_tree().process_frame
    return false

func gd1b1_automated() -> void:
    if not check(scenario=="m01" and signal_renderer!=null and world_stats.get("triangle_count",0)>0,"real M01 loaded"):return
    if not check(world_stats.get("buildings",-1)==0,"L1 no fabricated buildings"):return
    if not check(await capture_layout("m01-map"),"capture M01 map"):return
    send_control("start")
    if not check(await wait_state("RUNNING",30,25.0),"M01 SUMO ticks"):return
    if not check(not targets.is_empty() and signal_count>0,"M01 traffic and native signals"):return
    var old_run: String=run_id
    var old_hash: String=str(geometry["map_hash"])
    if not check(await gd1b1_phase("m01"),"M01 Command Center identity"):return
    if not check(await capture_layout("m01-live"),"capture M01 traffic"):return
    send_control("stop")
    if not check(await wait_state("STOPPED"),"stop M01"):return
    if not check(await gd1b1_choose("sandbox"),"switch to M00"):return
    if not check(str(geometry["map_hash"])!=old_hash and run_id.is_empty() and targets.is_empty(),"M00 state isolation"):return
    send_control("start")
    if not check(await wait_state("RUNNING",20),"M00 native ticks"):return
    if not check(await gd1b1_phase("m00"),"M00 Command Center identity"):return
    send_control("stop")
    if not check(await wait_state("STOPPED"),"stop M00"):return
    if not check(await gd1b1_choose("m01"),"return M01"):return
    if not check(str(geometry["map_hash"])==old_hash and run_id.is_empty() and targets.is_empty(),"M01 restored map and no stale state"):return
    send_control("start")
    if not check(await wait_state("RUNNING",20) and run_id!=old_run,"fresh M01 run"):return
    if not check(await gd1b1_phase("return"),"returned M01 Command Center identity"):return
    send_control("stop")
    if not check(await wait_state("STOPPED"),"final clean stop"):return
    write_report(true);request_exit()

func gd1b2_automated() -> void:
    if not check(scenario=="m02" and signal_renderer!=null and world_stats.get("triangle_count",0)>0,"M02 map loaded"):return
    var old_hash: String=str(geometry["map_hash"])
    send_control("start")
    if not check(await wait_state("RUNNING",30,30.0) and not targets.is_empty(),"M02 native traffic"):return
    var old_run: String=run_id
    if not check(await gd1b1_phase("m02"),"M02 CC identity"):return
    if not check(await capture_layout("m02-live"),"M02 screenshot"):return
    send_control("stop")
    if not check(await wait_state("STOPPED"),"stop M02"):return
    if not check(await gd1b1_choose("m03"),"switch M03"):return
    if not check(str(geometry["map_hash"])!=old_hash and run_id.is_empty() and targets.is_empty(),"M03 isolation"):return
    send_control("start")
    if not check(await wait_state("RUNNING",30,30.0) and not targets.is_empty() and run_id!=old_run,"M03 native traffic"):return
    if not check(await gd1b1_phase("m03"),"M03 CC identity"):return
    if not check(await capture_layout("m03-live"),"M03 screenshot"):return
    send_control("stop")
    if not check(await wait_state("STOPPED"),"stop M03"):return
    if not check(await gd1b1_choose("m02"),"return M02"):return
    if not check(str(geometry["map_hash"])==old_hash and run_id.is_empty() and targets.is_empty(),"M02 isolation"):return
    send_control("start")
    if not check(await wait_state("RUNNING",20,30.0) and run_id!=old_run and not targets.is_empty(),"fresh M02 run"):return
    if not check(await gd1b1_phase("return"),"return CC identity"):return
    send_control("stop")
    if not check(await wait_state("STOPPED"),"final stop"):return
    write_report(true);request_exit()

func gd1b3_automated() -> void:
    if not check(scenario=="m04" and world_stats.get("triangle_count",0)>0,"M04 map loaded"):return
    if not check(signal_renderer!=null and signal_renderer.heads.is_empty() and signal_renderer.sample().is_empty(),"M04 empty signal layer"):return
    var old_hash: String=str(geometry["map_hash"])
    send_control("start")
    if not check(await wait_state("RUNNING",30,30.0) and not targets.is_empty(),"M04 native traffic"):return
    if not check(signal_count==0 and signal_renderer.sample().is_empty() and signal_renderer.mismatch==0,"M04 zero native signals"):return
    var old_run: String=run_id
    if not check(await gd1b1_phase("m04"),"M04 CC identity"):return
    if not check(await capture_layout("m04-live"),"M04 screenshot"):return
    send_control("stop")
    if not check(await wait_state("STOPPED"),"stop M04"):return
    if not check(await gd1b1_choose("m02"),"switch M02"):return
    if not check(str(geometry["map_hash"])!=old_hash and run_id.is_empty() and targets.is_empty(),"M02 isolation"):return
    send_control("start")
    if not check(await wait_state("RUNNING",30,30.0) and not targets.is_empty() and run_id!=old_run,"M02 native traffic"):return
    if not check(signal_renderer!=null and not signal_renderer.heads.is_empty() and signal_count>0 and signal_renderer.mismatch==0,"M02 real signal layer"):return
    if not check(await gd1b1_phase("m02"),"M02 CC identity"):return
    if not check(await capture_layout("m02-live"),"M02 screenshot"):return
    send_control("stop")
    if not check(await wait_state("STOPPED"),"stop M02"):return
    if not check(await gd1b1_choose("m04"),"return M04"):return
    if not check(str(geometry["map_hash"])==old_hash and run_id.is_empty() and targets.is_empty(),"M04 isolation"):return
    send_control("start")
    if not check(await wait_state("RUNNING",20,30.0) and run_id!=old_run and not targets.is_empty(),"fresh M04 run"):return
    if not check(signal_renderer!=null and signal_renderer.heads.is_empty() and signal_count==0 and signal_renderer.sample().is_empty() and signal_renderer.mismatch==0,"M04 empty signal layer restored"):return
    if not check(await gd1b1_phase("return"),"return CC identity"):return
    send_control("stop")
    if not check(await wait_state("STOPPED"),"final stop"):return
    write_report(true);request_exit()


func set_c2_event(row: Dictionary) -> void:
    if c2_event==row:return
    var changed: bool = c2_event.get("phase", "")!=row.get("phase", "") or c2_event.get("lanes", [])!=row.get("lanes", [])
    c2_event=row.duplicate(true)
    if not changed:return
    if is_instance_valid(c2_overlay):c2_overlay.free()
    c2_overlay=null
    if row.get("phase", "")!="ACTIVE" or not is_instance_valid(world):return
    var targets_c2: Array = row.get("lanes", [])
    var mat := StandardMaterial3D.new()
    mat.albedo_color=Color("d34235")
    mat.shading_mode=BaseMaterial3D.SHADING_MODE_UNSHADED
    mat.cull_mode=BaseMaterial3D.CULL_DISABLED
    var mesh := ImmediateMesh.new()
    mesh.surface_begin(Mesh.PRIMITIVE_TRIANGLES,mat)
    var count := 0
    for surface_row: Dictionary in geometry.get("surfaces", []):
        if surface_row.get("kind")!="lane" or not targets_c2.has(surface_row.get("id")):continue
        for point: Array in surface_row["vertices"]:
            mesh.surface_add_vertex(vec(point)+Vector3.UP*0.06)
            count+=1
    if count==0:return
    mesh.surface_end()
    c2_overlay=Node3D.new();world.add_child(c2_overlay)
    var inst:=MeshInstance3D.new();inst.mesh=mesh;c2_overlay.add_child(inst)

func wait_c2_phase(wanted: String, limit_s: float=40.0) -> bool:
    var deadline:=Time.get_ticks_msec()+int(limit_s*1000)
    while Time.get_ticks_msec()<deadline and test_error.is_empty():
        if c2_event.get("phase", "")==wanted:return true
        await get_tree().process_frame
    return false

func gd1c2_automated() -> void:
    send_control("start")
    if not check(await wait_state("RUNNING",1,35.0),"C2 native start"):return
    if not check(await wait_c2_phase("ACTIVE"),"C2 native active"):return
    send_control("pause")
    if not check(await wait_state("PAUSED"),"C2 pause active"):return
    if not check(is_instance_valid(c2_overlay) and not targets.is_empty(),"C2 active overlay and vehicles"):return
    # Focus on the actual affected lane surface, not on an invented landmark.
    var ids: Array=c2_event.get("lanes",[])
    for surface_row: Dictionary in geometry.get("surfaces",[]):
        if surface_row.get("kind")=="lane" and ids.has(surface_row.get("id")):
            auto_fit=false;camera_target=vec(surface_row["vertices"][0]);camera.size=220;update_camera();break
    await settle_layout()
    if not check(await capture_layout("c2-active"),"C2 active screenshot"):return
    if not check(await gd1b1_phase("active"),"C2 CC active identity"):return
    send_control("resume")
    if not check(await wait_state("RUNNING"),"C2 resumed"):return
    if not check(await wait_c2_phase("RESTORED"),"C2 native restored"):return
    send_control("pause")
    if not check(await wait_state("PAUSED"),"C2 pause restored"):return
    if not check(not is_instance_valid(c2_overlay),"C2 overlay removed"):return
    await settle_layout()
    if not check(await capture_layout("c2-restored"),"C2 restored screenshot"):return
    if not check(await gd1b1_phase("restored"),"C2 CC restored identity"):return
    send_control("stop")
    if not check(await wait_state("STOPPED"),"C2 clean stop"):return
    write_report(true);request_exit()

# GD2 panel is separate from the existing layout; no extra tall sidebar.
func gd2_init_panel() -> void:
    gd2_panel=PopupPanel.new();gd2_panel.theme=theme;add_child(gd2_panel)
    var margin:=MarginContainer.new();margin.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    for key in ["margin_left","margin_right","margin_top","margin_bottom"]:margin.add_theme_constant_override(key,14)
    gd2_panel.add_child(margin)
    var column:=VBoxContainer.new();margin.add_child(column)
    column.add_child(label("ReFlux GD2 · Hạ tầng mô phỏng",20))
    column.add_child(label("Màu làn: cụm · lam: phủ hình học · xanh: khả dụng\nTím: chồng lấn danh định · xám: điểm mù · cam: biên",14,true))
    var grid:=GridContainer.new();grid.columns=2;column.add_child(grid)
    for key in ["devices","nominal","available","overlap","blind","clusters","boundaries","selected"]:
        var cb:=CheckBox.new();cb.text={"devices":"Thiết bị ReFlux","nominal":"Phủ hình học","available":"Phủ khả dụng","overlap":"Chồng lấn danh định","blind":"Điểm mù danh định","clusters":"Cụm giao thông","boundaries":"Biên có hướng","selected":"Phạm vi đã chọn"}[key]
        cb.button_pressed=key in ["devices","selected"]
        cb.toggled.connect(func(on: bool):
            if is_instance_valid(gd2_scene):gd2_scene.set_layer(key,on)
        )
        gd2_layers[key]=cb;grid.add_child(cb)
    gd2_cluster=OptionButton.new();gd2_cluster.custom_minimum_size=Vector2(450,32);gd2_cluster.clip_text=true;column.add_child(gd2_cluster)
    gd2_cluster.item_selected.connect(func(i: int):
        if is_instance_valid(gd2_scene):
            gd2_scene.select_cluster(str(gd2_cluster.get_item_metadata(i)))
            gd2_layers["clusters"].button_pressed=true
            gd2_layers["boundaries"].button_pressed=true
    )
    gd2_device=OptionButton.new();gd2_device.custom_minimum_size=Vector2(450,42);gd2_device.clip_text=true;column.add_child(gd2_device)
    gd2_device.item_selected.connect(func(i: int):gd2_select(str(gd2_device.get_item_metadata(i))))
    gd2_info=label("Chờ cấu hình bản đồ.",15,true);column.add_child(gd2_info)
    button(column,"Đến thiết bị đã chọn",gd2_focus)
    column.add_child(label("Tạo lỗi cục bộ — chỉ thế giới mô phỏng",14,true))
    var actions:=HBoxContainer.new();column.add_child(actions)
    gd2_fault_buttons["LINK_OFFLINE"]=button(actions,"Mất kết nối",func():gd2_send_fault("LINK_OFFLINE"))
    gd2_fault_buttons["HARDWARE_FAULT"]=button(actions,"Lỗi thiết bị",func():gd2_send_fault("HARDWARE_FAULT"))
    gd2_fault_buttons["RESTORE"]=button(actions,"Khôi phục",func():gd2_send_fault(null))
    button(column,"Đóng",func():gd2_panel.hide())

func gd2_open() -> void:
    gd2_refresh()
    gd2_panel.popup_centered(Vector2i(550,580))

func gd2_load(data: Dictionary) -> void:
    if is_instance_valid(gd2_scene):gd2_scene.free()
    gd2_scene=null;gd2_device.clear();gd2_device.add_item("Chọn thiết bị");gd2_device.set_item_metadata(0,"");gd2_device.select(0)
    gd2_cluster.clear();gd2_cluster.add_item("Tất cả cụm");gd2_cluster.set_item_metadata(0,"");gd2_cluster.select(0)
    if data.get("identity")==null:gd2_refresh();return
    var ident: Dictionary=data["identity"]
    if ident.get("map_hash")!=geometry.get("map_hash") or ident.get("geometry_hash")!=geometry.get("geometry_hash"):
        fail_test("GD2 scene map mismatch");return
    gd2_scene=GD2Scene.new();world.add_child(gd2_scene)
    if not gd2_scene.build(data):fail_test("GD2 scene inventory mismatch");return
    for key in gd2_layers:gd2_scene.set_layer(key,gd2_layers[key].button_pressed)
    for row: Dictionary in data["clusters"]:
        gd2_cluster.add_item(str(row["cluster_id"])+" · "+str(row["member_count"])+" làn");gd2_cluster.set_item_metadata(gd2_cluster.item_count-1,row["cluster_id"])
    for row: Dictionary in data["devices"]:
        # Native TLS geometry stays in the existing signal renderer; still selectable in list.
        gd2_device.add_item(str(row["device_id"])+" · "+str(row["subtype"]));gd2_device.set_item_metadata(gd2_device.item_count-1,row["device_id"])
    gd2_scene.set_view(camera_target,camera.size);gd2_refresh()

func gd2_select(id: String) -> void:
    if not is_instance_valid(gd2_scene):return
    selected="";signal_selected="";following=false;gd2_scene.select_device(id)
    for i in range(gd2_device.item_count):
        if str(gd2_device.get_item_metadata(i))==gd2_scene.selected_id:gd2_device.select(i);break
    gd2_refresh();refresh_controls()

func gd2_focus() -> void:
    if not is_instance_valid(gd2_scene) or gd2_scene.selected_id.is_empty():return
    camera_target=gd2_scene.v(gd2_scene.device_rows[gd2_scene.selected_id]["display_position"]);camera.size=65.0;auto_fit=false;following=false;view_mode="3d";update_camera();gd2_panel.hide()

func gd2_send_fault(fault: Variant) -> void:
    if not is_instance_valid(gd2_scene) or not connected or not pending.is_empty() or status not in ["RUNNING","PAUSED"]:return
    var id: String=gd2_scene.selected_id
    if id.is_empty() or not bool(gd2_scene.device_rows[id]["faultable"]) or run_id.is_empty():return
    request_no+=1;pending=str(request_no);pending_at=Time.get_ticks_msec();last_ack=false
    var msg: Dictionary={"kind":"gd2_fault","request_id":pending,"device_id":id,"fault":fault,"run_id":run_id,"map_hash":geometry["map_hash"]}
    if peer.send_text(JSON.stringify(msg))!=OK:pending="";feedback.text="Không gửi được yêu cầu lỗi mô phỏng."
    refresh_controls();gd2_refresh()

func gd2_refresh() -> void:
    if not is_instance_valid(gd2_info):return
    var enabled: bool=is_instance_valid(gd2_scene) and not gd2_scene.selected_id.is_empty()
    var editable: bool=enabled and connected and pending.is_empty() and status in ["RUNNING","PAUSED"] and bool(gd2_scene.device_rows[gd2_scene.selected_id]["faultable"])
    for key in gd2_fault_buttons:gd2_fault_buttons[key].disabled=not editable
    if not is_instance_valid(gd2_scene):gd2_info.text="Bản đồ không có cấu hình GD2.";return
    var total: float=float(gd2_scene.scene_data["nominal_m"]);var current: float=float(gd2_scene.health.get("available_m",0.0))
    gd2_info.text="Phủ khả dụng: %.1f / %.1f m làn\n%s"%[current,total,gd2_scene.describe()]

func gd2_accept_health(data: Dictionary) -> void:
    if not is_instance_valid(gd2_scene):return
    if data.get("identity")!=gd2_scene.scene_data["identity"]:return
    if data.get("run_id","")!=run_id or int(data.get("tick",-1))>tick:return
    gd2_scene.apply_health(data);gd2_health_at=Time.get_ticks_msec();gd2_refresh()

func gd2_wait_health(id: String,wanted: String,all_active: bool=false,limit: float=15.0) -> bool:
    var deadline: int=Time.get_ticks_msec()+int(limit*1000.0)
    while Time.get_ticks_msec()<deadline and test_error.is_empty():
        if is_instance_valid(gd2_scene) and not gd2_scene.health.is_empty():
            var row: Dictionary=gd2_scene.health.get("devices",{}).get(id,{})
            if all_active:
                if gd2_scene.health.get("active_cameras",[]).size()==int(gd2_scene.scene_data["counts"]["cameras"]):return true
            elif str(row.get("state","UNKNOWN"))==wanted:return true
        await get_tree().process_frame
    return false

func closure_wait_tiles(limit: float=25.0) -> bool:
    var deadline: int=Time.get_ticks_msec()+int(limit*1000.0)
    while Time.get_ticks_msec()<deadline:
        if not is_instance_valid(d1_scene) or not d1_scene.error.is_empty():return false
        if d1_scene.ready_for_capture():
            await settle_layout();return d1_scene.ready_for_capture()
        await get_tree().process_frame
    return false

func closure_native(key: String) -> Dictionary:
    var path: String="res://visual_v3/E1_DEVICE_EXPECTATIONS.json"
    var fixture: Variant=JSON.parse_string(FileAccess.get_file_as_string(path))
    if not check(fixture is Dictionary and fixture.has(key),key+" Closure registry fixture"):return {}
    var ex: Dictionary=fixture[key];var inv: Dictionary=gd2_scene.closure_inventory()
    var subtype_match: bool=inv["subtypes"].size()==ex["subtypes"].size()
    for subtype in ex["subtypes"]:
        subtype_match=subtype_match and int(inv["subtypes"].get(subtype,-1))==int(ex["subtypes"][subtype])
    if not check(inv["invalid"].is_empty() and subtype_match and inv["device_ids"]==ex["device_ids"] and inv["rendered"]==int(ex["rendered"]) and inv["native_tls_ids"]==ex["native_tls_ids"],key+" Closure exact registry and imported device models"):return {}
    if not check(signal_renderer!=null,key+" Closure native signal renderer"):return {}
    var tls: Dictionary=signal_renderer.closure_readback()
    if not check(tls["errors"].is_empty() and int(tls["head_count"])==int(ex["native_head_count"]) and tls["controller_ids"]==ex["native_tls_ids"] and tls["live_controller_ids"]==ex["native_tls_ids"] and int(tls["mismatch_counter"])==0,key+" Closure raw TLS linkIndex/lamp readback"):return {}
    var captures: Array=[];var chosen: Dictionary={};var first: Dictionary={}
    for id in gd2_scene.device_rows:
        var kind: String=str(gd2_scene.device_rows[id]["subtype"])
        if not first.has(kind):first[kind]=str(id)
    gd2_layers["devices"].button_pressed=true
    var kinds: Array=["IOC","EDGE_STATION","COMMAND_UAV"]
    if key=="m01":kinds.append_array(["SIGNAL_UAV","GUIDE_UAV","SCOUT_UAV","VARIABLE_MESSAGE_SIGN","CONTROL_CABINET"])
    for kind in kinds:
        if not check(first.has(kind),key+" Closure required subtype "+str(kind)):return {}
        var id: String=first[kind];gd2_select(id);gd2_focus();v3_perspective=true;camera.size=18.0;pitch=.42;yaw=.8;update_camera()
        if not check(await closure_wait_tiles(),key+" Closure device tiles "+str(kind)):return {}
        if not check(gd2_scene.device_nodes[id].is_visible_in_tree() and gd2_scene.role_labels[id].is_visible_in_tree(),key+" Closure visible selected model "+str(kind)):return {}
        var tag: String="closure-"+key+"-"+str(kind).to_lower()
        if not check(await capture_layout(tag),tag):return {}
        captures.append(tag);chosen[kind]=id
    if not signal_renderer.heads.is_empty():
        gd2_select("");camera_target=vec(signal_renderer.heads[0]["position"]);camera.size=28.0;auto_fit=false;following=false;v3_perspective=true;view_mode="3d";pitch=.35;update_camera()
        layers["signals"].button_pressed=true
        if not check(await closure_wait_tiles(),key+" Closure TLS tiles"):return {}
        if not check(signal_renderer.visible and await capture_layout("closure-"+key+"-tls"),key+" Closure TLS screenshot"):return {}
        captures.append("closure-"+key+"-tls")
    # Drive the actual workspace key handlers; both modes must be reachable and tiles reload.
    v3_perspective=false;update_camera();var input:=InputEventKey.new();input.keycode=KEY_P;input.pressed=true;_unhandled_key_input(input)
    if not check(camera.projection==Camera3D.PROJECTION_PERSPECTIVE,key+" Closure P perspective"):return {}
    input.keycode=KEY_G;_unhandled_key_input(input)
    if not check(camera.projection==Camera3D.PROJECTION_PERSPECTIVE and absf(camera.size-35.0)<.01,key+" Closure G low view"):return {}
    if not check(await closure_wait_tiles(),key+" Closure street tiles"):return {}
    if not check(await capture_layout("closure-"+key+"-street"),key+" Closure perspective capture"):return {}
    captures.append("closure-"+key+"-street")
    input.keycode=KEY_P;_unhandled_key_input(input)
    if not check(camera.projection==Camera3D.PROJECTION_ORTHOGONAL,key+" Closure P orthographic"):return {}
    var old_loads: int=d1_scene.load_count
    reset_camera()
    if not check(await closure_wait_tiles(),key+" Closure overview stream"):return {}
    if not check(d1_scene.load_count>old_loads and d1_scene.unload_count>0,key+" Closure tile load/unload"):return {}
    return {"inventory":inv,"signals":tls,"capture_tags":captures,"selected_ids":chosen,"camera":"P_G_ORTHO_PASS","streaming":d1_scene.stats()}

func gd2_phase(key: String,rows: Array) -> bool:
    if not check(is_instance_valid(gd2_scene),key+" scene present"):return false
    var data: Dictionary=gd2_scene.scene_data
    var expected: Dictionary={"m01":[313,41,18,11,281,8861],"m02":[244,28,12,14,195,6537],"m03":[236,28,12,18,124,5238],"m04":[23,23,8,5,60,1610]}
    var locked: Dictionary={}
    if FileAccess.file_exists("res://gd2-acceptance.json"):
        var fixture: Variant=JSON.parse_string(FileAccess.get_file_as_string("res://gd2-acceptance.json"))
        if not check(fixture is Dictionary and fixture.has(key),key+" immutable fixture"):return false
        locked=fixture[key]
        if not check(locked.get("map_hash")==data["identity"]["map_hash"] and locked.get("config_hash")==data["identity"]["config_hash"] and locked.get("cluster_hash")==data["cluster_hash"],key+" fixture identity"):return false
        expected[key]=locked["counts"]
    var e: Array=[]
    for value in expected[key]:e.append(int(value))
    var cnt: Dictionary=data["counts"]
    var actual_counts: Array=[int(cnt["devices"]),gd2_scene.device_nodes.size(),int(cnt["cameras"]),int(cnt["clusters"]),int(cnt["boundaries"]),int(cnt["lanes"])]
    if not check(actual_counts==e,key+" exact scene counts actual="+str(actual_counts)+" expected="+str(e)):return false
    for id in gd2_scene.device_nodes:
        if not check(gd2_scene.device_nodes[id].position.distance_to(gd2_scene.v(gd2_scene.device_rows[id]["display_position"]))<0.01,key+" placement "+id):return false
    gd2_layers["clusters"].button_pressed=true;gd2_layers["boundaries"].button_pressed=true
    await settle_layout()
    if not check(gd2_scene.overlay_roots["clusters"].visible and gd2_scene.overlay_roots["boundaries"].visible,key+" layers on"):return false
    if not check(await capture_layout("gd2-"+key+"-clusters"),key+" cluster screenshot"):return false
    if not locked.is_empty():
        gd2_layers["clusters"].button_pressed=false;gd2_layers["boundaries"].button_pressed=false
        var before_pan: Vector3=camera_target
        var pan_event:=InputEventMouseMotion.new();pan_event.button_mask=MOUSE_BUTTON_MASK_MIDDLE;pan_event.relative=Vector2(12,8);camera_input(pan_event)
        if not check(camera_target.distance_to(before_pan)>0.01,key+" native pan input"):return false
        var before_zoom: float=camera.size
        var zoom_event:=InputEventMouseButton.new();zoom_event.button_index=MOUSE_BUTTON_WHEEL_UP;zoom_event.pressed=true;camera_input(zoom_event)
        if not check(camera.size<before_zoom,key+" native zoom input"):return false
        var before_yaw: float=yaw
        var rotate_event:=InputEventMouseMotion.new();rotate_event.button_mask=MOUSE_BUTTON_MASK_RIGHT;rotate_event.relative=Vector2(20,10);camera_input(rotate_event)
        if not check(absf(yaw-before_yaw)>0.01 and view_mode=="3d",key+" native orbit input"):return false
        var locations: Array=locked.get("key_locations",[])
        if not check(locations.size()>=20,key+" locked review inventory"):return false
        for i in range(locations.size()):
            auto_fit=false;following=false;camera_target=vec(locations[i]["position"]);camera.size=220.0
            view_mode="3d";pitch=0.9;yaw=0.6;update_camera();await settle_layout()
            if not check(await capture_layout("gd2-"+key+"-anchor-%02d"%i),key+" anchor capture "+str(i)):return false
        top_camera();await settle_layout()
        if not check(view_mode=="top" and await capture_layout("gd2-"+key+"-top"),key+" top down"):return false
        view_mode="3d";pitch=0.9;yaw=0.6;update_camera()
    gd2_cluster.select(1);gd2_cluster.item_selected.emit(1)
    if not check(not gd2_scene.selected_cluster.is_empty(),key+" cluster selection"):return false
    gd2_cluster.select(0);gd2_cluster.item_selected.emit(0)
    gd2_layers["clusters"].button_pressed=false;gd2_layers["boundaries"].button_pressed=false
    buttons["start"].pressed.emit()
    if not check(await wait_state("RUNNING",10,25.0),key+" native start"):return false
    if not check(await gd2_wait_health("","",true,20.0),key+" fresh camera coverage"):return false
    var base: float=float(gd2_scene.health["available_m"])
    if not check(absf(base-float(data["nominal_m"]))<0.01,key+" coverage conservation"):return false
    var closure: Dictionary={}
    if OS.get_environment("REFLUX_E1_CLOSURE")=="1":
        closure=await closure_native(key)
        if closure.is_empty():return false
    var cid: String=str(locked["camera"]) if not locked.is_empty() else ("m01-cam-017" if key=="m01" else str(data["cameras"].keys()[0]))
    for i in range(gd2_device.item_count):
        if gd2_device.get_item_metadata(i)==cid:gd2_device.select(i);gd2_device.item_selected.emit(i);break
    if not check(gd2_scene.selected_id==cid and gd2_scene.selected_node.get_child_count()>=3,key+" camera inspector and FOV"):return false
    gd2_focus();gd2_layers["available"].button_pressed=true
    await settle_layout()
    if not check(await capture_layout("gd2-"+key+"-camera"),key+" camera screenshot"):return false
    var record: Dictionary={"map":key,"identity":data["identity"],"cluster_hash":data["cluster_hash"],"topology_hash":data["topology_hash"],"counts":cnt,"nominal_m":data["nominal_m"],"available_m":base,"run_id":run_id,"tick":tick,"selected_camera":cid}
    if not closure.is_empty():record["closure"]=closure
    if key=="m01":
        gd2_fault_buttons["LINK_OFFLINE"].pressed.emit()
        if not check(await gd2_wait_health(cid,"LINK_OFFLINE"),"camera offline UI readback"):return false
        var lost: float=float(gd2_scene.health["available_m"])
        if not check(base-lost>1.0 and not gd2_scene.coverage_nodes[cid].visible,"camera loss removes available overlay"):return false
        record["camera_loss_m"]=base-lost
        gd2_fault_buttons["RESTORE"].pressed.emit()
        if not check(await gd2_wait_health("","",true,15.0),"camera fresh recovery"):return false
        if not check(absf(float(gd2_scene.health["available_m"])-base)<0.01,"camera restoration coverage"):return false
        var station_id: String=str(locked["station"]) if not locked.is_empty() else "m01-station-01"
        gd2_select(station_id);gd2_fault_buttons["HARDWARE_FAULT"].pressed.emit()
        if not check(await gd2_wait_health(station_id,"HARDWARE_FAULT"),"station fault UI readback"):return false
        record["station_loss_m"]=base-float(gd2_scene.health["available_m"])
        if not check(float(record["station_loss_m"])>float(record["camera_loss_m"]),"station dependency loss"):return false
        gd2_open();await settle_layout()
        if not check(await capture_layout("gd2-m01-fault"),"fault panel screenshot"):return false
        gd2_fault_buttons["RESTORE"].pressed.emit();gd2_panel.hide()
        if not check(await gd2_wait_health("","",true,15.0),"station fresh recovery"):return false
        if not check(absf(float(gd2_scene.health["available_m"])-base)<0.01,"station restoration coverage"):return false
        gd2_select(cid);gd2_focus();await settle_layout()
    if key=="m01" or not locked.is_empty():
        var samples: Array[float]=[];var draws: Array[float]=[];var memory: Array[float]=[]
        var duration: int=int(locked.get("benchmark_seconds",5))
        var until: int=Time.get_ticks_msec()+duration*1000;var prior_us: int=Time.get_ticks_usec()
        while Time.get_ticks_msec()<until:
            await get_tree().process_frame
            var now_us: int=Time.get_ticks_usec();samples.append(float(now_us-prior_us)/1000.0);prior_us=now_us
            draws.append(float(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME)))
            memory.append(float(Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED)))
        record["frame_ms"]=samples;record["draw_calls"]=draws;record["video_memory"]=memory
        record["window"]=[get_window().size.x,get_window().size.y];record["benchmark_seconds"]=duration
    if not closure.is_empty():
        var post: Dictionary=signal_renderer.closure_readback()
        if not check(post["errors"].is_empty() and post["controller_ids"]==closure["signals"]["controller_ids"] and post["live_controller_ids"]==closure["signals"]["live_controller_ids"] and int(post["mismatch_counter"])==0,key+" Closure post-benchmark TLS readback"):return false
        record["closure"]["signals_after_benchmark"]=post
        record["closure"]["rendered_vehicle_types"]=render_classes.keys()
    rows.append(record)
    var progress:=FileAccess.open(report_path.get_base_dir().path_join("gd2-scene-progress.json"),FileAccess.WRITE)
    if progress!=null:progress.store_string(JSON.stringify({"status":"PARTIAL","maps":rows,"checks":checks}));progress.close()
    gd2_layers["available"].button_pressed=false
    send_control("stop")
    if not check(await wait_state("STOPPED",0,15.0),key+" native stop"):return false
    return true

func gd2_automated() -> void:
    var rows: Array=[]
    for key in ["m01","m02","m03","m04"]:
        if key!=scenario:
            var found: bool=false
            for i in range(choice.item_count):
                if str(choice.get_item_metadata(i))==key:choice.select(i);choice.item_selected.emit(i);found=true;break
            if not check(found,key+" selector"):return
            if not check(await wait_state("NEW",0,30.0),key+" switch"):return
        if not (await gd2_phase(key,rows)):return
    var f:=FileAccess.open(report_path.get_base_dir().path_join("gd2-scene-report.json"),FileAccess.WRITE)
    if f==null:fail_test("GD2 evidence file unavailable");return
    f.store_string(JSON.stringify({"status":"PASS","maps":rows,"checks":checks}));f.close();write_report(true);request_exit()
