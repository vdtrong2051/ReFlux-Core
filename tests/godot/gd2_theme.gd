extends "res://ui/workspace.gd"
## Isolated native component check: use the product's actual GD2 panel builder.
## No socket, SUMO process, simulation state or synthetic PASS for runtime gates.

var theme_checks: Array=[]

func inspect_theme(node: Node, background: Color) -> void:
    if node is Label:
        var ratio: float=Design.contrast(node.get_theme_color("font_color"),background)
        theme_checks.append({"kind":"Label","text":node.text,"contrast":ratio,"pass":ratio>=4.5})
    elif node is BaseButton:
        var readable: bool=Design.button_readable(node)
        theme_checks.append({"kind":node.get_class(),"text":node.text,"pass":readable})
    for child in node.get_children():inspect_theme(child,background)

func _ready() -> void:
    theme=Design.build()
    get_window().gui_embed_subwindows=true
    var backdrop:=ColorRect.new();backdrop.color=Color("cbd5e1");backdrop.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT);add_child(backdrop)
    gd2_init_panel()
    gd2_cluster.add_item("Tất cả cụm giao thông")
    gd2_device.add_item("m01-station-01 · EDGE_STATION")
    for i in range(8):await get_tree().process_frame
    gd2_open()
    gd2_info.text="Phủ khả dụng: 1587.0 / 3674.0 m làn\nm01-station-01 · HARDWARE_FAULT\nLỗi mô phỏng cục bộ · chưa triển khai thực địa"
    for i in range(8):await get_tree().process_frame
    gd2_panel.popup_centered(Vector2i(550,580))
    for i in range(8):await get_tree().process_frame
    await RenderingServer.frame_post_draw
    var style:=gd2_panel.get_theme_stylebox("panel","PopupPanel") as StyleBoxFlat
    var passed: bool=Design.popup_readable(gd2_panel) and gd2_panel.theme==theme
    if style!=null:inspect_theme(gd2_panel,style.bg_color)
    else:passed=false
    for row in theme_checks:passed=passed and bool(row["pass"])
    var args:=OS.get_cmdline_user_args();var folder: String=args[0]
    # PopupPanel owns a separate Viewport even when its Window is embedded.
    # Capture that actual rendered viewport; the root texture can omit windows.
    var image: Image=gd2_panel.get_texture().get_image()
    var screenshot_error: Error=image.save_png(folder.path_join("gd2-popup-panel.png"))
    passed=passed and screenshot_error==OK
    var report: Dictionary={"status":"PASS" if passed else "FAIL","scope":"ISOLATED_ACTUAL_GODOT_GD2_PANEL_NOT_NATIVE_TRAFFIC_ACCEPTANCE","background_rgba":[style.bg_color.r,style.bg_color.g,style.bg_color.b,style.bg_color.a] if style!=null else [],"label_contrast":Design.contrast(gd2_panel.get_theme_color("font_color","Label"),style.bg_color) if style!=null else 0,"checks":theme_checks,"screenshot_error":screenshot_error,"panel_rect":[gd2_panel.position.x,gd2_panel.position.y,gd2_panel.size.x,gd2_panel.size.y],"version":Engine.get_version_info()}
    var file:=FileAccess.open(folder.path_join("report.json"),FileAccess.WRITE);file.store_string(JSON.stringify(report,"  "));file.close()
    get_tree().quit(0 if passed else 1)

func _process(_delta: float) -> void:
    pass
