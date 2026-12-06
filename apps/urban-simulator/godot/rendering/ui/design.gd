extends RefCounted
# One theme and one localized string catalog for the desktop workspace.
const TEXT := {
    "NEW":"Chưa chạy", "RUNNING":"Đang mô phỏng", "PAUSED":"Đã tạm dừng",
    "STOPPED":"Đã kết thúc", "FAILED":"Lỗi mô phỏng", "DISCONNECTED":"Mất kết nối",
    "CONNECTING":"Đang kết nối", "start":"Bắt đầu", "pause":"Tạm dừng",
    "resume":"Tiếp tục", "reset":"Đặt lại", "stop":"Kết thúc", "cross":"Nút giao thử nghiệm",
    "sandbox":"Đô thị thử nghiệm 01", "200":"Hành lang · 200 xe", "500":"Hành lang · 500 xe", "1000":"Hành lang · 1.000 xe"
}
static func box(fill: String, line: String, radius: int = 8, shadow: bool = false) -> StyleBoxFlat:
    var b := StyleBoxFlat.new()
    b.bg_color = Color(fill)
    b.border_color = Color(line)
    b.set_border_width_all(1)
    b.set_corner_radius_all(radius)
    b.content_margin_left = 12.0
    b.content_margin_right = 12.0
    b.content_margin_top = 8.0
    b.content_margin_bottom = 8.0
    if shadow:
        b.shadow_color = Color(0.09,0.16,0.25,0.11)
        b.shadow_size = 3
        b.shadow_offset = Vector2(0,2)
    return b
static func build() -> Theme:
    var t := Theme.new()
    var font := SystemFont.new()
    font.font_names = PackedStringArray(["Segoe UI", "Noto Sans", "Arial"])
    t.default_font = font
    t.default_font_size = 16
    for typ in ["Label","Button","OptionButton","CheckButton","CheckBox"]:
        t.set_color("font_color",typ,Color("172b4d"))
        t.set_color("font_hover_color",typ,Color("172b4d"))
        t.set_color("font_pressed_color",typ,Color("172b4d"))
        t.set_color("font_hover_pressed_color",typ,Color("172b4d"))
        t.set_color("font_focus_color",typ,Color("172b4d"))
        t.set_color("font_disabled_color",typ,Color("64748b"))
    for typ in ["Button","OptionButton","CheckBox","CheckButton"]:
        t.set_stylebox("normal",typ,box("ffffff","cbd5e1",7))
        t.set_stylebox("hover",typ,box("eaf2ff","93b9f7",7))
        t.set_stylebox("pressed",typ,box("dbeafe","2563eb",7))
        t.set_stylebox("hover_pressed",typ,box("bfdbfe","2563eb",7))
        t.set_stylebox("disabled",typ,box("edf2f6","e2e8f0",7))
        var focus := box("ffffff","2563eb",7)
        focus.draw_center = false
        focus.set_border_width_all(2)
        t.set_stylebox("focus",typ,focus)
    # Windows/dialogs use their own theme items; never fall back to the dark engine panel.
    for typ in ["AcceptDialog","ConfirmationDialog"]:
        t.set_stylebox("panel",typ,box("ffffff","cbd5e1",8))
        t.set_constant("buttons_min_height",typ,42)
        t.set_constant("buttons_min_width",typ,104)
        t.set_constant("buttons_separation",typ,12)
    t.set_color("title_color","Window",Color("172b4d"))
    t.set_font("title_font","Window",font)
    t.set_font_size("title_font_size","Window",18)
    t.set_constant("title_height","Window",36)
    var border := box("ffffff","cbd5e1",8,true)
    border.expand_margin_top = 36.0
    t.set_stylebox("embedded_border","Window",border)
    t.set_stylebox("embedded_unfocused_border","Window",border.duplicate() as StyleBoxFlat)
    var close_image := Image.new()
    if close_image.load_svg_from_string('<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 18 18"><path d="M4 4L14 14M14 4L4 14" stroke="#475569" stroke-width="2" stroke-linecap="round"/></svg>') == OK:
        var close_texture := ImageTexture.create_from_image(close_image)
        t.set_icon("close","Window",close_texture)
        t.set_icon("close_pressed","Window",close_texture)
    t.set_stylebox("panel","PopupMenu",box("ffffff","cbd5e1",7,true))
    # PopupPanel is its own Window-derived theme type. A PanelContainer style
    # does not provide its background, leaving dark engine defaults behind
    # the workspace's dark text unless this style is explicitly assigned.
    t.set_stylebox("panel","PopupPanel",box("ffffff","cbd5e1",8,true))
    t.set_stylebox("hover","PopupMenu",box("eaf2ff","93b9f7",5))
    t.set_color("font_color","PopupMenu",Color("172b4d"))
    t.set_color("font_hover_color","PopupMenu",Color("172b4d"))
    t.set_color("font_disabled_color","PopupMenu",Color("64748b"))
    t.set_stylebox("panel","PanelContainer",box("ffffff","dce4ee",8,true))
    t.set_constant("separation","VBoxContainer",8)
    t.set_constant("separation","HBoxContainer",8)
    return t

static func primary(b: Button) -> void:
    b.add_theme_stylebox_override("normal",box("2563eb","2563eb",7))
    b.add_theme_stylebox_override("hover",box("1d4ed8","1d4ed8",7))
    b.add_theme_stylebox_override("pressed",box("1e40af","1e40af",7))
    b.add_theme_stylebox_override("hover_pressed",box("1e40af","1e40af",7))
    for key in ["font_color","font_hover_color","font_pressed_color","font_hover_pressed_color","font_focus_color"]:
        b.add_theme_color_override(key,Color.WHITE)

static func style_dialog(dialog: AcceptDialog, workspace_theme: Theme) -> void:
    dialog.theme = workspace_theme
    dialog.get_label().add_theme_color_override("font_color",Color("172b4d"))
    dialog.get_label().add_theme_font_size_override("font_size",16)
    dialog.get_label().autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
    dialog.get_ok_button().custom_minimum_size = Vector2(104,42)
    primary(dialog.get_ok_button())
    var confirm := dialog as ConfirmationDialog
    if confirm != null:
        confirm.get_cancel_button().custom_minimum_size = Vector2(104,42)

static func luminance(c: Color) -> float:
    var linear := c.srgb_to_linear()
    return 0.2126*linear.r + 0.7152*linear.g + 0.0722*linear.b

static func contrast(a: Color,b: Color) -> float:
    var x := luminance(a)
    var y := luminance(b)
    return (maxf(x,y)+0.05)/(minf(x,y)+0.05)

static func button_readable(b: Button) -> bool:
    var pairs := {"normal":"font_color","hover":"font_hover_color","pressed":"font_pressed_color","hover_pressed":"font_hover_pressed_color"}
    for state in pairs:
        var style := b.get_theme_stylebox(state) as StyleBoxFlat
        if style==null or contrast(b.get_theme_color(pairs[state]),style.bg_color)<4.5:
            return false
    var normal := b.get_theme_stylebox("normal") as StyleBoxFlat
    return normal!=null and contrast(b.get_theme_color("font_focus_color"),normal.bg_color)>=4.5

static func dialog_readable(dialog: AcceptDialog) -> bool:
    var bg := dialog.get_theme_stylebox("panel","AcceptDialog") as StyleBoxFlat
    var frame := dialog.get_theme_stylebox("embedded_border","Window") as StyleBoxFlat
    return bg!=null and frame!=null and luminance(bg.bg_color)>0.8 and contrast(dialog.get_label().get_theme_color("font_color"),bg.bg_color)>=4.5 and contrast(dialog.get_theme_color("title_color","Window"),frame.bg_color)>=4.5 and button_readable(dialog.get_ok_button())

static func popup_readable(popup: PopupPanel) -> bool:
    var bg := popup.get_theme_stylebox("panel","PopupPanel") as StyleBoxFlat
    return bg!=null and bg.bg_color.a>=0.999 and luminance(bg.bg_color)>0.8 and contrast(popup.get_theme_color("font_color","Label"),bg.bg_color)>=4.5
