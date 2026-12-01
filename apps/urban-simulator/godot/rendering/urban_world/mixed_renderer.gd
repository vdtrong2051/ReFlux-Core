extends Node3D
const Model = preload("res://urban_world/vehicle_model.gd")
var models: Dictionary={}
var catalog: Dictionary={}
var rendered_types: Dictionary={}
var previous_chunks: Dictionary={}
var last_count:=0
var transfers:=0
var invalid:=false
var lod_detail:=0
var lod_far:=0
var evicted:=0
var camera_size:=1000.0
var pixel_height:=720.0
var detail_by_type: Dictionary={}

func configure_catalog(specs: Dictionary,lo: float,hi: float) -> bool:
    catalog=specs
    for kind: String in catalog:
        for detail: bool in [true,false]:
            var model=Model.new();add_child(model)
            if not model.configure_class(kind,catalog[kind],detail,lo,hi):return false
            models[kind+":"+("near" if detail else "far")]=model
        detail_by_type[kind]=false
    return models.size()==8

func self_test() -> bool:
    # Reuse exact C3-C2 packed-transform test on the imported sedan.
    return models["car:near"].self_test()

func set_view(size: float,height_px: float) -> void:
    camera_size=maxf(size,1.0);pixel_height=maxf(height_px,1.0)

func render_poses(poses: Dictionary) -> void:
    var bins: Dictionary={};var next_chunks: Dictionary={}
    for key in models:bins[key]={}
    for kind: String in catalog:
        var pixels:=float(catalog[kind]["length"])*pixel_height/camera_size
        detail_by_type[kind]=pixels>=7.0 if not bool(detail_by_type[kind]) else pixels>=5.0
    lod_detail=0;lod_far=0
    for id in poses:
        var row: Dictionary=poses[id];var kind:=str(row.get("type_id",""))
        if not catalog.has(kind):invalid=true;continue
        var detail: bool=detail_by_type[kind];var key:=kind+":"+("near" if detail else "far")
        bins[key][id]=row
        var p: Vector3=row["p"];var chunk:=Vector2i(floori(p.x/128.0),floori(p.z/128.0))
        if previous_chunks.has(id) and previous_chunks[id]!=chunk:transfers+=1
        next_chunks[id]=chunk
        if detail:lod_detail+=1
        else:lod_far+=1
    previous_chunks=next_chunks;last_count=0;evicted=0
    for key in models:
        var model: Variant=models[key];model.render_poses(bins[key]);model.evict_empty()
        last_count+=model.last_count;evicted+=model.evicted
        if model.invalid:invalid=true
        if model.last_count>0:rendered_types[str(key).get_slice(":",0)]=true
    if last_count!=poses.size() or lod_detail+lod_far!=last_count:invalid=true
