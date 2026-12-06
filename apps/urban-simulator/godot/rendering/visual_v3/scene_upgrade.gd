extends RefCounted
## V3 visual-only asset placement. No traffic state, signal controller or geometry identity mutation.
const Visual=preload("res://visual_v2/visual_assets.gd")
static var closure_toned: Dictionary={}
static func vec(a: Array) -> Vector3:
    return Vector3(float(a[0]),float(a[1]),float(a[2]))
static func open_scene(mid: String,map_data: Dictionary,urban: Dictionary) -> Dictionary:
    if not Visual.v3_enabled():return {}
    var path: String="res://visual_v3/scene_data/"+mid+".json"
    if not FileAccess.file_exists(path):return {}
    var d: Variant=JSON.parse_string(FileAccess.get_file_as_string(path))
    if not d is Dictionary:return {}
    if d.get("map_id")!=mid or d.get("map_hash")!=map_data.get("map_hash") or d.get("geometry_hash")!=map_data.get("geometry_hash") or d.get("network_sha256")!=urban.get("source_hash"):return {}
    return d
static func tile(d: Dictionary,id: String) -> Dictionary:
    var tiles: Dictionary=d.get("tiles",{});var r: Dictionary=tiles.get(id,{})
    if r.is_empty():return {}
    # Never suppress original geometry unless every substitute mesh is available.
    for p: Dictionary in r.get("placements",[]):
        if Visual.entry(str(p["key"])).is_empty():return {}
    return r
static func modeled_enabled() -> bool:
    # A separate presentation layer; switch off for strict geographic inspection.
    return OS.get_environment("REFLUX_VISUAL_INFILL")=="1"
static func envelope_ok(e: Dictionary,size: Vector3) -> bool:
    if e.is_empty() or not size.is_finite() or minf(size.x,minf(size.y,size.z))<=0.0:return false
    var fit: Transform3D=Visual.fit(e["bounds"],size)
    var half: Vector3=size*.5
    var expected:=AABB(Vector3(-half.x,0,-half.z),size).grow(.025)
    for part: Dictionary in e["parts"]:
        var mesh: Mesh=part["mesh"]
        var pose: Transform3D=fit*part["pose"]
        var b: AABB=pose*mesh.get_aabb()
        if not b.position.is_finite() or not b.size.is_finite() or not expected.encloses(b):return false
    return true
static func attach_rows(root: Node3D,rows: Array,tag: String) -> int:
    var groups: Dictionary={}
    for p: Dictionary in rows:
        var key: String=str(p["key"])
        if not groups.has(key):groups[key]=[]
        groups[key].append(p)
    var total: int=0
    for key: String in groups:
        var e: Dictionary=Visual.entry(key)
        if e.is_empty():return -1
        var subset: Array=groups[key];var bounds: AABB=e["bounds"]
        for row: Dictionary in subset:
            if not envelope_ok(e,vec(row["size"])):return -1
        for part: Dictionary in e["parts"]:
            var mm:=MultiMesh.new();mm.transform_format=MultiMesh.TRANSFORM_3D;mm.mesh=part["mesh"];mm.instance_count=subset.size()
            var whole:=AABB();var first: bool=true
            for i in range(subset.size()):
                var row: Dictionary=subset[i];var fit: Transform3D=Visual.fit(bounds,vec(row["size"]))
                var rot:=Transform3D(Basis(Vector3.UP,float(row["yaw"])),vec(row["at"]))
                var pose: Transform3D=rot*fit*part["pose"];mm.set_instance_transform(i,pose)
                var b: AABB=pose*mm.mesh.get_aabb();whole=b if first else whole.merge(b);first=false
            mm.custom_aabb=whole.grow(.05)
            var inst:=MultiMeshInstance3D.new();inst.multimesh=mm;inst.material_override=part["material"];inst.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_ON if tag=="replacement" else GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
            if tag in ["replacement","modeled_infill"]:
                # Duplicate mesh resource per part/tile; preserve source bytes and material parameters.
                var cache_id: int=mm.mesh.get_instance_id()
                var toned: Mesh=closure_toned.get(cache_id) as Mesh
                if toned==null:
                    toned=mm.mesh.duplicate() as Mesh
                if toned!=null and not closure_toned.has(cache_id):
                    for j in range(toned.get_surface_count()):
                        var original: Material=toned.surface_get_material(j)
                        if original is StandardMaterial3D:
                            var m: StandardMaterial3D=original.duplicate() as StandardMaterial3D
                            var c: Color=m.albedo_color
                            var gray: float=c.r*.2126+c.g*.7152+c.b*.0722
                            m.albedo_color=Color(c.r*.74+gray*.26,c.g*.74+gray*.26,c.b*.74+gray*.26,c.a)
                            toned.surface_set_material(j,m)
                    closure_toned[cache_id]=toned
                if toned!=null:mm.mesh=toned
            inst.set_meta("visual_v3_asset",key);inst.set_meta("visual_v3_class",tag);root.add_child(inst)
        total+=subset.size()
    return total
static func filtered_trees(rows: Array,overlay: Dictionary) -> Array:
    if not modeled_enabled():return rows
    var result: Array=[]
    for r: Array in rows:
        var clear: bool=true
        for p: Dictionary in overlay.get("infill",[]):
            var at: Array=p["at"];var size: Array=p["size"]
            if absf(float(r[0])-float(at[0]))<float(size[0])*.5+1.5 and absf(float(r[2])-float(at[2]))<float(size[2])*.5+1.5:clear=false;break
        if clear:result.append(r)
    return result
static func gold(m: Material) -> bool:
    if not m is BaseMaterial3D:return false
    var c: Color=(m as BaseMaterial3D).albedo_color
    return c.r>.44 and c.g>.28 and c.b<.46 and c.r>c.b*1.35 and c.g>c.b*1.2
static func median_at(profile: Array,t: float) -> Vector3:
    var x: float=clampf(t,0.0,1.0)*float(profile.size()-1);var i: int=mini(floori(x),profile.size()-2)
    return vec(profile[i]).lerp(vec(profile[i+1]),x-float(i))
static func landmark(parent: Node3D,spec: Variant) -> Dictionary:
    if not spec is Dictionary or spec.get("status")!="MEDIAN_DECORATION_CANDIDATE":return {"status":"NOT_APPLICABLE_OR_PARTIAL"}
    var profile: Array=spec.get("profile",[])
    if profile.size()<78:return {"status":"INVALID_PROFILE"}
    var e: Dictionary=Visual.entry("landmark")
    if e.is_empty():return {"status":"ASSET_UNAVAILABLE"}
    # Select the gold decorative surfaces from the actual GLB; never copy its deck.
    var verts:=PackedVector3Array();var centre:=Vector2.ZERO
    for part: Dictionary in e["parts"]:
        var mesh: Mesh=part["mesh"];var pose: Transform3D=part["pose"]
        for surface in range(mesh.get_surface_count()):
            var mat: Material=part["material"]
            if mat==null:mat=mesh.surface_get_material(surface)
            if not gold(mat):continue
            if mesh is ArrayMesh and (mesh as ArrayMesh).surface_get_primitive_type(surface)!=Mesh.PRIMITIVE_TRIANGLES:continue
            var arrays: Array=mesh.surface_get_arrays(surface);var points: PackedVector3Array=arrays[Mesh.ARRAY_VERTEX]
            var idx: Variant=arrays[Mesh.ARRAY_INDEX]
            if idx!=null and idx.size()>0:
                if idx.size()%3!=0:continue
                for k in idx:
                    var p: Vector3=pose*points[int(k)];verts.append(p);centre+=Vector2(p.x,p.z)
            elif points.size()%3==0:
                for p0 in points:
                    var p: Vector3=pose*p0;verts.append(p);centre+=Vector2(p.x,p.z)
    if verts.size()<90 or verts.size()>500000:return {"status":"NO_USABLE_GOLD_SURFACES","vertices":verts.size()}
    centre/=float(verts.size());var xx: float=0.0;var zz: float=0.0;var xz: float=0.0
    for p in verts:
        var a:=Vector2(p.x,p.z)-centre;xx+=a.x*a.x;zz+=a.y*a.y;xz+=a.x*a.y
    var angle: float=.5*atan2(2.0*xz,xx-zz);var axis:=Vector2(cos(angle),sin(angle));var side:=Vector2(-axis.y,axis.x)
    var lo:=Vector3(INF,INF,INF);var hi:=Vector3(-INF,-INF,-INF)
    for p in verts:
        var q:=Vector2(p.x,p.z)-centre;var v:=Vector3(q.dot(axis),p.y,q.dot(side));lo=lo.min(v);hi=hi.max(v)
    var size: Vector3=hi-lo
    if size.x<.01 or size.y<.01 or size.z<.01 or size.x<size.z*3.0:return {"status":"GOLD_GEOMETRY_NOT_ELONGATED"}
    # Head usually has the greater terminal height; inferred orientation is recorded.
    var start_h: float=-INF;var end_h: float=-INF
    for p in verts:
        var x: float=(Vector2(p.x,p.z)-centre).dot(axis)
        if x<lo.x+size.x*.18:start_h=maxf(start_h,p.y)
        if x>hi.x-size.x*.18:end_h=maxf(end_h,p.y)
    var reverse: bool=start_h>end_h
    var source_bounds: AABB=e["bounds"];var full_length: float=absf(axis.x)*source_bounds.size.x+absf(axis.y)*source_bounds.size.z
    var fraction: float=clampf(size.x/maxf(full_length,size.x),.55,.88)
    var length_m: float=float(spec["length"])*fraction
    var width_m: float=minf(float(spec["median_min_gap_m"])*.72, size.z*length_m/size.x)
    var height_m: float=minf(24.0,size.y*length_m/size.x)
    var tangent: Vector3=vec(profile[-1])-vec(profile[0]);tangent.y=0.0;tangent=tangent.normalized();var lateral:=Vector3(-tangent.z,0,tangent.x)
    var st:=SurfaceTool.new();st.begin(Mesh.PRIMITIVE_TRIANGLES)
    for p in verts:
        var q:=Vector2(p.x,p.z)-centre;var u: float=(q.dot(axis)-lo.x)/size.x;var side_u: float=(q.dot(side)-(lo.z+hi.z)*.5)/size.z
        if reverse:u=1.0-u;side_u=-side_u
        var t: float=(1.0-fraction)*.5+u*fraction;var v: Vector3=median_at(profile,t)+lateral*side_u*width_m
        v.y+=(p.y-lo.y)/size.y*height_m+.15;st.add_vertex(v)
    st.generate_normals();var mesh:=st.commit()
    if mesh==null:return {"status":"MESH_BUILD_FAILED"}
    var mat:=StandardMaterial3D.new();mat.albedo_color=Color("e6b544");mat.metallic=.42;mat.roughness=.36;mat.cull_mode=BaseMaterial3D.CULL_DISABLED
    var instance:=MeshInstance3D.new();instance.name="DragonBridgeDecoration";instance.mesh=mesh;instance.material_override=mat;instance.cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF;parent.add_child(instance)
    instance.set_meta("visual_v3_asset","dragon_bridge_gold_only")
    return {"status":"PLACED_MODELED_MEDIAN_FIT","triangles":verts.size()/3,"length_m":length_m,"width_m":width_m,"height_m":height_m,"source":"3DMR CC0 gold surfaces only","source_gold_size":[size.x,size.y,size.z],"scale_xyz":[length_m/size.x,height_m/size.y,width_m/size.z],"orientation":"inferred terminal height; eastward head candidate"}
