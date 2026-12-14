"""Build road/structure, terrain and source scene as separately cached stages."""
from __future__ import annotations
import math,re,collections,struct
from pathlib import Path
import numpy as np
from pyproj import CRS,Transformer
from maps.canonical import model
from . import mesh as m, surface, structure_scene as st

def need(ok,msg):m.require(ok,msg)
class Reference:
    def __init__(self,location):
        crs=CRS.from_user_input(location["projParameter"])
        self.offset=tuple(map(float,location["netOffset"].split(",")))
        self.bounds=tuple(map(float,location["convBoundary"].split(",")))
        self.to_ll=Transformer.from_crs(crs,4326,always_xy=True)
        self.to_xy=Transformer.from_crs(4326,crs,always_xy=True)
        self.to_ecef=Transformer.from_crs(4979,4978,always_xy=True)
        self.location=location
    def xy(self,lon,lat):
        x,y=self.to_xy.transform(lon,lat);return x+self.offset[0],y+self.offset[1]
    def ll(self,x,y):
        return self.to_ll.transform(np.asarray(x)-self.offset[0],np.asarray(y)-self.offset[1])
    def ecef(self,x,y,z):
        lon,lat=self.ll(x,y);return self.to_ecef.transform(lon,lat,z)
    def point(self,p):return [float(v[0]) for v in self.ecef([p[0]],[p[1]],[p[2]])]
    def geographic(self,p):
        lon,lat=self.ll(p[0],p[1]);return [float(lon),float(lat),float(p[2])]
    def check(self):
        x0,y0,x1,y1=self.bounds
        pts=[(x0,y0),(x1,y1),((x0+x1)/2,(y0+y1)/2)]
        err=max(math.dist(p,self.xy(*self.ll(*p))) for p in pts)
        need(err<.01,"native CRS roundtrip")
        return {"max_roundtrip_error_m":err,"location":self.location,
                "vertical_policy":"B2 model z interpreted as local relative ellipsoidal height; DSM adapted, not EGM2008 survey conversion"}

def quad_line(a,b,n,at,width,z=.035):
    h=width/2
    l,r=m.offset(a,n,at+h,z),m.offset(a,n,at-h,z)
    ll,rr=m.offset(b,n,at+h,z),m.offset(b,n,at-h,z)
    return [t for t in (m.oriented(l,r,ll),m.oriented(r,rr,ll)) if t]

def mix(a,b,t):return tuple(x+(y-x)*t for x,y in zip(a,b))

def build_roads(data,ref,tmp,reconstruction=None):
    writer=m.Tiles(ref,tmp/"tiles");overview=m.Tiles(ref,tmp/"tiles",cell=2048)
    assembly=surface.Surface();road_index=assembly.index;count=collections.Counter();junction_skipped=[];lane_issues=[];degenerate_internal=[];lanes=data["lanes"]
    reg=data.get("structure_registry",{"rings":[],"edge_roles":{},"merge_junctions":[],"tunnels":{},"bridges":{}});islands=st.Islands(reg)
    roof_assembly=surface.Surface();roof_index=roof_assembly.index
    merges=set(reg["merge_junctions"]);tunnel_walls=[];mark_candidates=[]
    merge_skips=[];roof_portals=0;roof_lane_ids=set()
    # Ground and structural surfaces share precisely the native XYZ.
    by_edge=collections.defaultdict(list)
    for l in lanes:
        if not l["internal"]:by_edge[l["edge"]].append(l)
    outer={e:(min(ls,key=lambda l:l["index"])["id"],max(ls,key=lambda l:l["index"])["id"]) for e,ls in by_edge.items()}
    elevated_edges=set();support_candidates=[];boundary_candidates=[]
    corridor_mode=bool(getattr(reconstruction,"corridor_mode",False))
    flat_ids=set()
    if corridor_mode:
        from maps.geometry.corridor import FlatCorridors
        # Tunnel bodies require their existing roof/portal construction.
        # All other exactly planar corridors share one tile union per Z.
        excluded={l["id"] for l in lanes if reg["edge_roles"].get(l["edge"])=="tunnel"}
        flat=FlatCorridors(lanes,exclude=excluded)
        flat_ids=flat.ids
        for t in flat.triangles():
            road_index.add(t);assembly.bounds.append(m.bbox(t))
            assembly.zbounds.append((t[0][2],t[0][2]))
            assembly.stats["output_triangles"]+=1
            writer.add("roads",t);overview.add("overview_roads",tuple((x,y,z+.12) for x,y,z in t))
            if t[0][2]>2.8:writer.add("structures",tuple((x,y,z-.55) for x,y,z in reversed(t)))
        reconstruction.stats.update({"union_"+k:v for k,v in flat.stats.items()})
        print("[CORRIDOR UNION COMPLETE]",dict(flat.stats),flush=True)
        del flat
    # A paired directed edge represents one two-way carriageway.
    # Generate its center marking once, not two exterior rails.
    paired={e for e in by_edge if (e[1:] if e.startswith("-") else "-"+e) in by_edge}
    for i,l in enumerate(sorted(lanes,key=lambda l:(bool(l["internal"]),l["edge"],int(l["index"])))):
        if i%10000==0:print("[LANES]",i,"/",len(lanes),flush=True)
        width=float(l["width_m"]);role=reg["edge_roles"].get(l["edge"],"road")
        try:p=m.clean(l["shape_xyz_m"])
        except ValueError as exc:lane_issues.append({"lane":l["id"],"reason":str(exc)});continue
        if l["id"] in flat_ids:
            tris=[]
        elif surface.is_point_connector(l,p) and width>0:
            tris=surface.point_connector_cap(p,width)
            degenerate_internal.append(l["id"])
        elif len(p)<2:
            lane_issues.append({"lane":l["id"],"reason":"no planar surface"});continue
        else:
            try:tris=(reconstruction.strip(l,p,width,role) if reconstruction is not None else surface.lane_strip(p,width))
            except ValueError as exc:lane_issues.append({"lane":l["id"],"reason":str(exc)});continue
        if not tris and l["id"] not in flat_ids:lane_issues.append({"lane":l["id"],"reason":"empty strip"});continue
        count["lane_surfaces"]+=1
        count["internal_lane_surfaces"]+=int(l["internal"])
        # Exact segment strip proof: each nondegenerate native segment has a quad.
        # Carriageway and junction envelopes share a non-overlapping surface
        # at equal elevation. Native connector strips are coverage constraints,
        # not separately overdrawn asphalt.
        for t in tris:
            if role=="tunnel":
                for roof in st.roof_triangles(t):
                    roof_lane_ids.add(l["id"])
                    for q in roof_assembly.add(roof):
                        writer.add("structures",q)
                        writer.add("structures",tuple((x,y,st.ROOF_BOTTOM) for x,y,z in reversed(q)))
            for q in assembly.add(t):
                writer.add("roads",q)
                if min(v[2] for v in q)>2.8 or role=="bridge" and min(v[2] for v in q)>=-.1 or role=="ramp" and min(v[2] for v in q)>.6:
                    writer.add("structures",tuple((x,y,z-.55) for x,y,z in reversed(q)))
                overview.add("overview_roads",tuple((x,y,z+.12) for x,y,z in q))
        if l["internal"]:continue
        left,right=outer[l["edge"]][1]==l["id"],outer[l["edge"]][0]==l["id"]
        if role=="tunnel":
            for side,enabled in enumerate(reg.get("portal_sides",{}).get(l["edge"],(False,False))):
                p0=p[0] if side==0 else p[-1]
                if enabled and p0[2]<=st.FLOOR_LIMIT:
                    n=m.normal(p[0],p[1]) if side==0 else m.normal(p[-2],p[-1])
                    A=m.offset((p0[0],p0[1],st.ROOF_TOP),n,width/2)
                    B=m.offset((p0[0],p0[1],st.ROOF_TOP),n,-width/2)
                    writer.extend("structures",m.wall(A,B,st.ROOF_TOP-st.ROOF_BOTTOM));roof_portals+=1
        dist=0.;last_pier=-50.
        han_deck=bool(corridor_mode and role=="bridge" and l["edge"] in paired and
                      {"696348478","1164109461","1164109462"}.intersection(l.get("source_way_ids",())))
        shoulder=1.25 if han_deck else 0.
        for a,b in zip(p,p[1:]):
            n=m.normal(a,b);length=math.dist(a[:2],b[:2]);zmin=min(a[2],b[2])
            # Dashed separator only on the left side of a lane that has another
            # lane in the same direction. Exterior boundaries are solid.
            if left:
                if corridor_mode and l["edge"] in paired:
                    if not l["edge"].startswith("-"):writer.extend("markings",quad_line(a,b,n,width/2,.13))
                elif corridor_mode or role!="road":mark_candidates.append((a,b,n,1,width))
                else:writer.extend("markings",quad_line(a,b,n,width/2-.07,.10))
            else:
                start=dist;end=dist+length;k=math.floor(start/8)
                while k*8<end:
                    lo=max(start,k*8);hi=min(end,k*8+3.0)
                    if hi>lo:writer.extend("markings",quad_line(mix(a,b,(lo-start)/length),mix(a,b,(hi-start)/length),n,width/2-.04,.09))
                    k+=1
            if right:
                if corridor_mode or role!="road":mark_candidates.append((a,b,n,-1,width))
                else:writer.extend("markings",quad_line(a,b,n,-width/2+.07,.10))
            if han_deck and right:
                # Model a non-traffic sidewalk on each exterior side of the
                # named bridge. The existing two native lanes remain exactly
                # two lanes; this surface does not enter the routing index.
                for tri in quad_line(a,b,n,-(width/2+shoulder/2),shoulder,-.025):
                    writer.add("structures",tri)
                    writer.add("structures",tuple((x,y,z-.525) for x,y,z in reversed(tri)))
                count["modeled_bridge_sidewalk_segments"]+=1
            if zmin>2.8 or role=="bridge" and zmin>=-.1 or role=="ramp" and zmin>.6:
                elevated_edges.add(l["edge"])
                for sign,enabled in ((1,left),(-1,right)):
                    if not enabled or (corridor_mode and sign==1 and l["edge"] in paired):continue
                    boundary_candidates.append((a,b,n,sign,width+2*shoulder if han_deck and sign==-1 else width))
                if right and zmin>2.8 and dist-last_pier>=50 and length>=2:
                    support_candidates.append(mix(a,b,.5));last_pier=dist
            elif role=="tunnel" or role=="ramp" and zmin<-.25:
                for sign,enabled in ((1,left),(-1,right)):
                    if enabled:tunnel_walls.append((a,b,n,sign,width))
                # A portal face is a cross-section of the modeled roof, not
                # a cap across the carriageway. Free clearance is retained.
                if role=="tunnel" and (a[2]<=st.FLOOR_LIMIT)!=(b[2]<=st.FLOOR_LIMIT):
                    p0=mix(a,b,(st.FLOOR_LIMIT-a[2])/(b[2]-a[2]))
                    A=m.offset((p0[0],p0[1],st.ROOF_TOP),n,width/2)
                    B=m.offset((p0[0],p0[1],st.ROOF_TOP),n,-width/2)
                    writer.extend("structures",m.wall(A,B,st.ROOF_TOP-st.ROOF_BOTTOM));roof_portals+=1
            dist+=length
        # Stopline for actually controlled incoming lane, deduplicated later.
    controlled=set()
    normal_by_index={(l["edge"],str(l["index"])):l for l in lanes if not l["internal"]}
    heads=[]
    for c in data["connections"]:
        if not c.get("tl"):continue
        l=normal_by_index.get((c.get("from"),str(c.get("fromLane"))))
        if not l or l["id"] in controlled:continue
        controlled.add(l["id"]);p=m.clean(l["shape_xyz_m"])
        if len(p)<2:continue
        a,b=p[-2:];n=m.normal(a,b);length=math.dist(a[:2],b[:2])
        q=mix(a,b,max(0,1-.6/length));v=mix(a,b,max(0,1-.28/length))
        writer.extend("markings",quad_line(q,v,n,0,max(.2,l["width_m"]-.20),.055))
        # A signal indication is modeled at the approach, not a surveyed device.
        pos=m.offset(b,n,-l["width_m"]/2-.35,2.7)
        heads.append({"id":l["id"],"tls":c["tl"],"link_index":c.get("linkIndex"),"position":ref.geographic(pos),"provenance":"MODELED_NATIVE_APPROACH",
                      "roadside_xyz":list(m.offset(b,n,-l["width_m"]/2-2.0)) if outer[l["edge"]][0]==l["id"] else None})
    gaps=[];tested=0;repairs=[];remaining=0
    for sample_i,l in enumerate(lanes):
        if corridor_mode and sample_i%10000==0:print("[COVERAGE]",sample_i,"/",len(lanes),flush=True)
        for q in surface.lane_samples(l):
            x,y,z=q;tested+=1
            if any(abs(h-z)<=.15 for h in road_index.heights(x,y)):continue
            # Repair before declaring failure; the exact native segment is
            # inserted through the same elevation-aware overlay as all roads.
            caps_before=assembly.stats["precision_caps"]
            emitted=surface.repair_source_segment(l,q,assembly)
            written=0
            for tri in emitted:
                written+=int(writer.add("roads",tri))
                if min(v[2] for v in tri)>2.8:
                    writer.add("structures",tuple((a,b,c-.55) for a,b,c in reversed(tri)))
                overview.add("overview_roads",tuple((a,b,c+.12) for a,b,c in tri))
            ok=any(abs(h-z)<=.15 for h in road_index.heights(x,y))
            local_caps=assembly.stats["precision_caps"]-caps_before
            if local_caps:
                need(written>=2*local_caps,"precision cap not emitted to road tiles")
            repairs.append({"lane":l["id"],"xyz":list(q),"emitted":len(emitted),
                            "written":written,"precision_caps":local_caps,"covered":ok})
            if not ok:
                remaining+=1
                if len(gaps)<100:gaps.append({"lane":l["id"],"xyz":list(q),"shape_xyz_m":l["shape_xyz_m"],"width_m":l["width_m"]})
    model.save(tmp/"surface_review.json",{"overlay":dict(assembly.stats),"noncoplanar_examples":assembly.examples,"lane_samples":tested,"coverage_gaps":gaps,"coverage_gap_count":remaining,"source_segment_repairs":repairs})
    need(not remaining,"render surface coverage gap "+str(gaps[:5]))
    islands.capture_core(road_index)
    # Raw junction polygons are routing/right-of-way geometry, not a physical
    # paving authority. Complex merges retain the swept connector envelope.
    # Native junction polygon fills only uncovered surface; no artificial Z offset.
    for ji,j in enumerate(data["junctions"]):
        if corridor_mode and ji%5000==0:print("[JUNCTIONS]",ji,"/",len(data["junctions"]),flush=True)
        if j["id"] in merges:
            merge_skips.append(j["id"])
            if reconstruction is not None:reconstruction.record(j,"structural_merge",0)
            continue
        p=j.get("shape_xyz_m",[])
        if len(p)<3:
            if reconstruction is not None:reconstruction.record(j,"degenerate_or_internal",0)
            continue
        try:
            proposed,method=(reconstruction.junction(j) if reconstruction is not None else (None,"legacy"))
            if corridor_mode and proposed is None:
                proposed=[];method="native_corridors_only"
            if proposed is None:
                pts=[(float(x),float(y),float(z)) for x,y,z in p]
                if all(abs(x[2])<1e-7 for x in pts) and abs(j["xyz_m"][2])>.1:
                    pts=[(x,y,float(j["xyz_m"][2])) for x,y,_ in pts]
                tris=m.polygon_tris([pts])
                if not tris:
                    junction_skipped.append({"id":j["id"],"reason":"zero-area polygon"})
                    if reconstruction is not None:reconstruction.record(j,method,0)
                    continue
            else:tris=proposed
            emitted=0
            for t in tris:
                for part in islands.clip(t,j):
                    # Never introduce a flat replacement across a real island,
                    # a building footprint or another vertical surface.
                    pieces=(reconstruction.safe_parts(part,road_index)
                            if reconstruction is not None and proposed is not None else [part])
                    for piece in pieces:
                        for q in assembly.add(piece):
                            emitted+=1
                            writer.add("junctions",q)
                            overview.add("overview_roads",tuple((x,y,z+.12) for x,y,z in q))
                            if min(v[2] for v in q)>2.8:
                                writer.add("structures",tuple((x,y,z-.55) for x,y,z in reversed(q)))
            if reconstruction is not None:reconstruction.record(j,method,emitted,proposed)
            count["junction_surfaces"]+=int(bool(tris))
        except ValueError as exc:junction_skipped.append({"id":j["id"],"reason":str(exc)})
    island_report=islands.verify(road_index)
    model.save(tmp/"roundabout_review.json",island_report)
    need(not island_report["violations"],"roundabout protected core overwritten")
    # Generate edge markings only after the physical surface is assembled.
    mark_suppressed=0
    for mi,(a,b,n,sign,width) in enumerate(mark_candidates):
        if corridor_mode and mi%50000==0:print("[MARKINGS]",mi,"/",len(mark_candidates),flush=True)
        steps=max(1,math.ceil(math.dist(a[:2],b[:2])/4))
        for i in range(steps):
            u,v=mix(a,b,i/steps),mix(a,b,(i+1)/steps)
            if not st.exposed(road_index,mix(u,v,.5),n,sign,width):
                mark_suppressed+=1;continue
            writer.extend("markings",quad_line(u,v,n,sign*(width/2-.07),.10))
    # Tunnel portal/retaining walls, on exposed carriageway boundaries only.
    tunnel_wall_count=0
    for a,b,n,sign,width in tunnel_walls:
        steps=max(1,math.ceil(math.dist(a[:2],b[:2])/4))
        for i in range(steps):
            u,v=mix(a,b,i/steps),mix(a,b,(i+1)/steps);mid=mix(u,v,.5)
            if mid[2]>-.35 or not st.exposed(road_index,mid,n,sign,width):continue
            A=m.offset(u,n,sign*width/2);B=m.offset(v,n,sign*width/2)
            C=(A[0],A[1],max(A[2],st.ROOF_TOP));D=(B[0],B[1],max(B[2],st.ROOF_TOP))
            writer.extend("structures",[(C,A,D),(D,A,B)]);tunnel_wall_count+=1
    # Rails and deck walls only on exposed outer boundaries. Suppress rails
    # across merges and same-height neighboring carriageways. Subdivide long
    # segments for local decisions rather than creating gaps along whole edges.
    boundary_kept=0;boundary_suppressed=0
    for a,b,n,sign,width in boundary_candidates:
        steps=max(1,math.ceil(math.dist(a[:2],b[:2])/4))
        for i in range(steps):
            u,v=mix(a,b,i/steps),mix(a,b,(i+1)/steps)
            mid=mix(u,v,.5);test=m.offset(mid,n,sign*(width/2+.22))
            if not st.exposed(road_index,mid,n,sign,width):
                boundary_suppressed+=1;continue
            boundary_kept+=1
            A=m.offset(u,n,sign*width/2);B=m.offset(v,n,sign*width/2)
            writer.extend("structures",m.wall(A,B,.55))
            writer.extend("structures",quad_line(u,v,n,sign*(width/2+.10),.18,.65))
            writer.extend("structures",m.wall(m.offset(u,n,sign*(width/2+.10),.65),m.offset(v,n,sign*(width/2+.10),.65),.65))
    # Piers only where their modeled footprint is clear of lower road surfaces.
    supports=0
    for p in support_candidates:
        x,y,z=p
        if not road_index.ground_clear(x,y,.9):continue
        ring=[(x-.7,y-.7,0),(x+.7,y-.7,0),(x+.7,y+.7,0),(x-.7,y+.7,0)]
        writer.extend("structures",m.prism([ring],-.2,z-.35));supports+=1
    model.save(tmp/"road_review.json",{"lane_issues":lane_issues,"junction_degenerate":junction_skipped,
             "modeled_degenerate_internal_caps":degenerate_internal,
             "point_connector_max_length_m":surface.POINT_CONNECTOR_MAX_LENGTH_M,"lane_count":len(lanes),"surface_count":count["lane_surfaces"]})
    need(not lane_issues,"unrenderable lanes: "+str(lane_issues[:10]))
    need(count["lane_surfaces"]==len(lanes),"lane surface coverage mismatch")
    # Nondegenerate junction polygons must not disappear; degenerate polygons
    # are documented and retain their native connector strips.
    bad=[r for r in junction_skipped if r["reason"]!="zero-area polygon"]
    need(not bad,"unrenderable junction polygons: "+str(bad[:10]))
    tiles=writer.write()+overview.write()
    # Store native road triangle index as compact numeric cache for other stages.
    np.save(tmp/"road_triangles.npy",np.asarray(road_index.triangles,dtype="<f8"),allow_pickle=False)
    np.save(tmp/"tunnel_roof_triangles.npy",np.asarray(roof_index.triangles,dtype="<f8").reshape(-1,3,3),allow_pickle=False)
    need(not reg["tunnels"] or roof_index.triangles,"no modeled tunnel roof")
    missing_roof=[w for w,ids in reg["tunnels"].items() if not set(ids)&roof_lane_ids]
    need(not missing_roof,"tunnel body roof missing "+str(missing_roof))
    model.save(tmp/"structure_registry.json",reg)
    model.save(tmp/"structure_mesh_review.json",{"tunnel_roof_triangles":len(roof_index.triangles),
               "portal_faces":roof_portals,"retaining_wall_segments":tunnel_wall_count,
               "merge_polygon_fills_suppressed":merge_skips,"outer_markings_suppressed":mark_suppressed,
               "source_roundabouts":len(reg["rings"]),"source_tunnel_ways":len(reg["tunnels"]),
               "source_bridge_ways":len(reg["bridges"]),"scope":"modeled physical envelopes, tunnel roof and portals; no surveyed dimensions"})
    model.save(tmp/"tiles.json",tiles);model.save(tmp/"signal_heads.json",heads)
    report=dict(count)|{"elevated_edges":len(elevated_edges),"pier_candidates":len(support_candidates),"piers":supports,
            "signal_heads":len(heads),"junction_degenerate":junction_skipped,"modeled_degenerate_internal_caps":degenerate_internal,"lane_issues":lane_issues,
            "triangles":dict(writer.total),"tiles":len(tiles),
            "roundabout_protected_samples":island_report["protected_samples"],"roundabout_count":len(reg["rings"]),
            "tunnel_roof_triangles":len(roof_index.triangles),"merge_polygon_fills_suppressed":len(merge_skips),
            "tunnel_portal_faces":roof_portals,
            "overlay":dict(assembly.stats),"boundary_segments_kept":boundary_kept,"boundary_segments_suppressed":boundary_suppressed,"lane_samples":tested,"source_segment_repairs":len(repairs),"scope":"elevation-aware carriageway and junction overlay; native coverage retained; no network mutation"}
    if reconstruction is not None:
        result=reconstruction.report()
        model.save(tmp/"junction_reconstruction.json",result)
        report["reconstruction"]=result["stats"]
    model.save(tmp/"road_qa.json",report);return report


def build_model_roads(data,ref,tmp,road_model):
    from maps.execution.runtime import active
    execution=active.get()
    if execution is not None:
        from maps.execution.scene import SceneExecution
        return SceneExecution(execution,data,ref,road_model).roads(tmp)
    state=build_model_road_surface(data,ref,tmp,road_model)
    return build_model_road_details(data,ref,tmp,road_model,state)


def build_model_road_surface(data,ref,tmp,road_model,checkpoints=None):
    writer=m.Tiles(ref,tmp/"tiles");overview=m.Tiles(ref,tmp/"tiles",cell=2048)
    assembly=surface.Surface();road_index=assembly.index;count=collections.Counter();junction_skipped=[];lane_issues=[];degenerate_internal=[];lanes=data["lanes"]
    reg=data.get("structure_registry",{"rings":[],"edge_roles":{},"merge_junctions":[],"tunnels":{},"bridges":{}});islands=st.Islands(reg)
    roof_assembly=surface.Surface();roof_index=roof_assembly.index
    merges=set(reg["merge_junctions"]);tunnel_walls=[];mark_candidates=[]
    merge_skips=[];roof_portals=0;roof_lane_ids=set()
    # Ground and structural surfaces share precisely the native XYZ.
    by_edge=collections.defaultdict(list)
    for l in lanes:
        if not l["internal"]:by_edge[l["edge"]].append(l)
    outer={e:(min(ls,key=lambda l:l["index"])["id"],max(ls,key=lambda l:l["index"])["id"]) for e,ls in by_edge.items()}
    elevated_edges=set();support_candidates=[];boundary_candidates=[]
    from maps.road_model.network_surface import NetworkSurface,carriageway,partition_tiles,plane_triangles,sweep_grade,flat
    physical=NetworkSurface(data,road_model,ref,checkpoints)
    for t in physical.triangles():
        road_index.add(t)
        assembly.bounds.append(m.bbox(t));assembly.zbounds.append((min(v[2] for v in t),max(v[2] for v in t)))
        assembly.stats["output_triangles"]+=1
        writer.add("roads",t)
        overview.add("overview_roads",tuple((x,y,z+.12) for x,y,z in t))
        if min(v[2] for v in t)>2.8:writer.add("structures",tuple((x,y,z-.55) for x,y,z in reversed(t)))
    # Roof geometry is generated separately from the whole tunnel cross section.
    tunnel_rows=[]
    for edge,ls in by_edge.items():
        if reg["edge_roles"].get(edge)!="tunnel":continue
        roof_lane_ids.update(l["id"] for l in ls)
        if flat(ls) and ls[0]["shape_xyz_m"][0][2]<=st.FLOOR_LIMIT:
            tunnel_rows.append((edge,st.ROOF_TOP,carriageway(ls)))
        elif not flat(ls):
            for t in sweep_grade(ls):
                for roof in st.roof_triangles(t):
                    roof_index.add(roof);writer.add("structures",roof)
                    writer.add("structures",tuple((x,y,st.ROOF_BOTTOM) for x,y,z in reversed(roof)))
    for key,poly in partition_tiles(tunnel_rows):
        for t in plane_triangles(poly,st.ROOF_TOP):
            roof_index.add(t);writer.add("structures",t)
            writer.add("structures",tuple((x,y,st.ROOF_BOTTOM) for x,y,z in reversed(t)))
    return {'writer':writer,'overview':overview,'assembly':assembly,'road_index':road_index,'count':count,'junction_skipped':junction_skipped,'lane_issues':lane_issues,'degenerate_internal':degenerate_internal,'lanes':lanes,'reg':reg,'islands':islands,'roof_assembly':roof_assembly,'roof_index':roof_index,'merges':merges,'tunnel_walls':tunnel_walls,'mark_candidates':mark_candidates,'merge_skips':merge_skips,'roof_portals':roof_portals,'roof_lane_ids':roof_lane_ids,'by_edge':by_edge,'outer':outer,'elevated_edges':elevated_edges,'support_candidates':support_candidates,'boundary_candidates':boundary_candidates,'physical':physical}


def build_model_road_details(data,ref,tmp,road_model,state):
    from maps.road_model.network_surface import carriageway,partition_tiles,plane_triangles,sweep_grade,flat
    writer,overview,assembly,road_index,count,junction_skipped,lane_issues,degenerate_internal,lanes,reg,islands,roof_assembly,roof_index,merges,tunnel_walls,mark_candidates,merge_skips,roof_portals,roof_lane_ids,by_edge,outer,elevated_edges,support_candidates,boundary_candidates,physical=(state[k] for k in ['writer', 'overview', 'assembly', 'road_index', 'count', 'junction_skipped', 'lane_issues', 'degenerate_internal', 'lanes', 'reg', 'islands', 'roof_assembly', 'roof_index', 'merges', 'tunnel_walls', 'mark_candidates', 'merge_skips', 'roof_portals', 'roof_lane_ids', 'by_edge', 'outer', 'elevated_edges', 'support_candidates', 'boundary_candidates', 'physical'])
    writer.folder=tmp/"tiles";overview.folder=tmp/"tiles"
    # A paired directed edge represents one two-way carriageway.
    # Generate its center marking once, not two exterior rails.
    paired={e for e in by_edge if (e[1:] if e.startswith("-") else "-"+e) in by_edge}
    for i,l in enumerate(sorted(lanes,key=lambda l:(bool(l["internal"]),l["edge"],int(l["index"])))):
        if i%10000==0:print("[LANES]",i,"/",len(lanes),flush=True)
        width=float(l["width_m"]);role=reg["edge_roles"].get(l["edge"],"road")
        try:p=m.clean(l["shape_xyz_m"])
        except ValueError as exc:lane_issues.append({"lane":l["id"],"reason":str(exc)});continue
        count["lane_surfaces"]+=1
        count["internal_lane_surfaces"]+=int(l["internal"])
        if l["internal"]:continue
        left,right=outer[l["edge"]][1]==l["id"],outer[l["edge"]][0]==l["id"]
        if role=="tunnel":
            for side,enabled in enumerate(reg.get("portal_sides",{}).get(l["edge"],(False,False))):
                p0=p[0] if side==0 else p[-1]
                if enabled and p0[2]<=st.FLOOR_LIMIT:
                    n=m.normal(p[0],p[1]) if side==0 else m.normal(p[-2],p[-1])
                    A=m.offset((p0[0],p0[1],st.ROOF_TOP),n,width/2)
                    B=m.offset((p0[0],p0[1],st.ROOF_TOP),n,-width/2)
                    writer.extend("structures",m.wall(A,B,st.ROOF_TOP-st.ROOF_BOTTOM));roof_portals+=1
        dist=0.;last_pier=-50.
        han_deck=bool(role=="bridge" and l["edge"] in paired and
                      {"696348478","1164109461","1164109462"}.intersection(l.get("source_way_ids",())))
        shoulder=1.25 if han_deck else 0.
        for a,b in zip(p,p[1:]):
            n=m.normal(a,b);length=math.dist(a[:2],b[:2]);zmin=min(a[2],b[2])
            # Dashed separator only on the left side of a lane that has another
            # lane in the same direction. Exterior boundaries are solid.
            if left:
                if l["edge"] in paired:
                    if not l["edge"].startswith("-"):writer.extend("markings",quad_line(a,b,n,width/2,.13))
                else:mark_candidates.append((a,b,n,1,width))
            else:
                start=dist;end=dist+length;k=math.floor(start/8)
                while k*8<end:
                    lo=max(start,k*8);hi=min(end,k*8+3.0)
                    if hi>lo:writer.extend("markings",quad_line(mix(a,b,(lo-start)/length),mix(a,b,(hi-start)/length),n,width/2-.04,.09))
                    k+=1
            if right:
                mark_candidates.append((a,b,n,-1,width))
            if han_deck and right:
                # Model a non-traffic sidewalk on each exterior side of the
                # named bridge. The existing two native lanes remain exactly
                # two lanes; this surface does not enter the routing index.
                for tri in quad_line(a,b,n,-(width/2+shoulder/2),shoulder,-.025):
                    writer.add("structures",tri)
                    writer.add("structures",tuple((x,y,z-.525) for x,y,z in reversed(tri)))
                count["modeled_bridge_sidewalk_segments"]+=1
            if zmin>2.8 or role=="bridge" and zmin>=-.1 or role=="ramp" and zmin>.6:
                elevated_edges.add(l["edge"])
                for sign,enabled in ((1,left),(-1,right)):
                    if not enabled or (sign==1 and l["edge"] in paired):continue
                    boundary_candidates.append((a,b,n,sign,width+2*shoulder if han_deck and sign==-1 else width))
                if right and zmin>2.8 and dist-last_pier>=50 and length>=2:
                    support_candidates.append(mix(a,b,.5));last_pier=dist
            elif role=="tunnel" or role=="ramp" and zmin<-.25:
                for sign,enabled in ((1,left),(-1,right)):
                    if enabled:tunnel_walls.append((a,b,n,sign,width))
                # A portal face is a cross-section of the modeled roof, not
                # a cap across the carriageway. Free clearance is retained.
                if role=="tunnel" and (a[2]<=st.FLOOR_LIMIT)!=(b[2]<=st.FLOOR_LIMIT):
                    p0=mix(a,b,(st.FLOOR_LIMIT-a[2])/(b[2]-a[2]))
                    A=m.offset((p0[0],p0[1],st.ROOF_TOP),n,width/2)
                    B=m.offset((p0[0],p0[1],st.ROOF_TOP),n,-width/2)
                    writer.extend("structures",m.wall(A,B,st.ROOF_TOP-st.ROOF_BOTTOM));roof_portals+=1
            dist+=length
        # Stopline for actually controlled incoming lane, deduplicated later.
    controlled=set()
    normal_by_index={(l["edge"],str(l["index"])):l for l in lanes if not l["internal"]}
    heads=[]
    for c in data["connections"]:
        if not c.get("tl"):continue
        l=normal_by_index.get((c.get("from"),str(c.get("fromLane"))))
        if not l or l["id"] in controlled:continue
        controlled.add(l["id"]);p=m.clean(l["shape_xyz_m"])
        if len(p)<2:continue
        a,b=p[-2:];n=m.normal(a,b);length=math.dist(a[:2],b[:2])
        q=mix(a,b,max(0,1-.6/length));v=mix(a,b,max(0,1-.28/length))
        writer.extend("markings",quad_line(q,v,n,0,max(.2,l["width_m"]-.20),.055))
        # A signal indication is modeled at the approach, not a surveyed device.
        pos=m.offset(b,n,-l["width_m"]/2-.35,2.7)
        heads.append({"id":l["id"],"tls":c["tl"],"link_index":c.get("linkIndex"),"position":ref.geographic(pos),"provenance":"MODELED_NATIVE_APPROACH",
                      "roadside_xyz":list(m.offset(b,n,-l["width_m"]/2-2.0)) if outer[l["edge"]][0]==l["id"] else None})
    gaps=[];tested=0;repairs=[];remaining=0
    for sample_i,l in enumerate(lanes):
        if sample_i%10000==0:print("[COVERAGE]",sample_i,"/",len(lanes),flush=True)
        for q in surface.lane_samples(l):
            x,y,z=q;tested+=1
            if any(abs(h-z)<=.15 for h in road_index.heights(x,y)):continue
            remaining+=1
            if len(gaps)<100:gaps.append({"lane":l["id"],"xyz":list(q),"shape_xyz_m":l["shape_xyz_m"],"width_m":l["width_m"]})
    model.save(tmp/"surface_review.json",{"overlay":dict(assembly.stats),"noncoplanar_examples":assembly.examples,"lane_samples":tested,"coverage_gaps":gaps,"coverage_gap_count":remaining,"source_segment_repairs":repairs})
    need(not remaining,"render surface coverage gap "+str(gaps[:5]))
    island_report={"violations":[],"protected_samples":len(physical.rings),"rings":physical.rings,
                   "scope":"positive-area semantic islands and native alignment exclusion"}
    model.save(tmp/"roundabout_review.json",island_report)
    count["junction_surfaces"]=sum(1 for x in physical.junctions if x["planar_groups"])
    # Generate edge markings only after the physical surface is assembled.
    mark_suppressed=0
    for mi,(a,b,n,sign,width) in enumerate(mark_candidates):
        if mi%50000==0:print("[MARKINGS]",mi,"/",len(mark_candidates),flush=True)
        steps=max(1,math.ceil(math.dist(a[:2],b[:2])/4))
        for i in range(steps):
            u,v=mix(a,b,i/steps),mix(a,b,(i+1)/steps)
            if not st.exposed(road_index,mix(u,v,.5),n,sign,width):
                mark_suppressed+=1;continue
            writer.extend("markings",quad_line(u,v,n,sign*(width/2-.07),.10))
    # Tunnel portal/retaining walls, on exposed carriageway boundaries only.
    tunnel_wall_count=0
    for a,b,n,sign,width in tunnel_walls:
        steps=max(1,math.ceil(math.dist(a[:2],b[:2])/4))
        for i in range(steps):
            u,v=mix(a,b,i/steps),mix(a,b,(i+1)/steps);mid=mix(u,v,.5)
            if mid[2]>-.35 or not st.exposed(road_index,mid,n,sign,width):continue
            A=m.offset(u,n,sign*width/2);B=m.offset(v,n,sign*width/2)
            C=(A[0],A[1],max(A[2],st.ROOF_TOP));D=(B[0],B[1],max(B[2],st.ROOF_TOP))
            writer.extend("structures",[(C,A,D),(D,A,B)]);tunnel_wall_count+=1
    # Rails and deck walls only on exposed outer boundaries. Suppress rails
    # across merges and same-height neighboring carriageways. Subdivide long
    # segments for local decisions rather than creating gaps along whole edges.
    boundary_kept=0;boundary_suppressed=0
    for a,b,n,sign,width in boundary_candidates:
        steps=max(1,math.ceil(math.dist(a[:2],b[:2])/4))
        for i in range(steps):
            u,v=mix(a,b,i/steps),mix(a,b,(i+1)/steps)
            mid=mix(u,v,.5);test=m.offset(mid,n,sign*(width/2+.22))
            if not st.exposed(road_index,mid,n,sign,width):
                boundary_suppressed+=1;continue
            boundary_kept+=1
            A=m.offset(u,n,sign*width/2);B=m.offset(v,n,sign*width/2)
            writer.extend("structures",m.wall(A,B,.55))
            writer.extend("structures",quad_line(u,v,n,sign*(width/2+.10),.18,.65))
            writer.extend("structures",m.wall(m.offset(u,n,sign*(width/2+.10),.65),m.offset(v,n,sign*(width/2+.10),.65),.65))
    # Piers only where their modeled footprint is clear of lower road surfaces.
    supports=0
    for p in support_candidates:
        x,y,z=p
        if not road_index.ground_clear(x,y,.9):continue
        ring=[(x-.7,y-.7,0),(x+.7,y-.7,0),(x+.7,y+.7,0),(x-.7,y+.7,0)]
        writer.extend("structures",m.prism([ring],-.2,z-.35));supports+=1
    model.save(tmp/"road_review.json",{"lane_issues":lane_issues,"junction_degenerate":junction_skipped,
             "modeled_degenerate_internal_caps":degenerate_internal,
             "point_connector_max_length_m":surface.POINT_CONNECTOR_MAX_LENGTH_M,"lane_count":len(lanes),"surface_count":count["lane_surfaces"]})
    need(not lane_issues,"unrenderable lanes: "+str(lane_issues[:10]))
    need(count["lane_surfaces"]==len(lanes),"lane surface coverage mismatch")
    # Nondegenerate junction polygons must not disappear; degenerate polygons
    # are documented and retain their native connector strips.
    bad=[r for r in junction_skipped if r["reason"]!="zero-area polygon"]
    need(not bad,"unrenderable junction polygons: "+str(bad[:10]))
    tiles=writer.write()+overview.write()
    # Store native road triangle index as compact numeric cache for other stages.
    np.save(tmp/"road_triangles.npy",np.asarray(road_index.triangles,dtype="<f8"),allow_pickle=False)
    np.save(tmp/"tunnel_roof_triangles.npy",np.asarray(roof_index.triangles,dtype="<f8").reshape(-1,3,3),allow_pickle=False)
    need(not reg["tunnels"] or roof_index.triangles,"no modeled tunnel roof")
    missing_roof=[w for w,ids in reg["tunnels"].items() if not set(ids)&roof_lane_ids]
    need(not missing_roof,"tunnel body roof missing "+str(missing_roof))
    model.save(tmp/"structure_registry.json",reg)
    model.save(tmp/"structure_mesh_review.json",{"tunnel_roof_triangles":len(roof_index.triangles),
               "portal_faces":roof_portals,"retaining_wall_segments":tunnel_wall_count,
               "merge_polygon_fills_suppressed":merge_skips,"outer_markings_suppressed":mark_suppressed,
               "source_roundabouts":len(reg["rings"]),"source_tunnel_ways":len(reg["tunnels"]),
               "source_bridge_ways":len(reg["bridges"]),"scope":"modeled physical envelopes, tunnel roof and portals; no surveyed dimensions"})
    model.save(tmp/"tiles.json",tiles);model.save(tmp/"signal_heads.json",heads)
    report=dict(count)|{"elevated_edges":len(elevated_edges),"pier_candidates":len(support_candidates),"piers":supports,
            "signal_heads":len(heads),"junction_degenerate":junction_skipped,"modeled_degenerate_internal_caps":degenerate_internal,"lane_issues":lane_issues,
            "triangles":dict(writer.total),"tiles":len(tiles),
            "roundabout_protected_samples":island_report["protected_samples"],"roundabout_count":len(reg["rings"]),
            "tunnel_roof_triangles":len(roof_index.triangles),"merge_polygon_fills_suppressed":len(merge_skips),
            "tunnel_portal_faces":roof_portals,
            "overlay":dict(assembly.stats),"boundary_segments_kept":boundary_kept,"boundary_segments_suppressed":boundary_suppressed,"lane_samples":tested,"source_segment_repairs":len(repairs),"scope":"elevation-aware carriageway and junction overlay; native coverage retained; no network mutation"}
    result={"junctions":physical.junctions,"stats":dict(physical.stats),"rings":physical.rings,
            "scope":"source-led model with whole carriageways, explicit junction domains and semantic roundabout offsets; no triangle repair"}
    model.save(tmp/"junction_reconstruction.json",result)
    report["reconstruction"]=result["stats"]
    report["scope"]=result["scope"]
    model.save(tmp/"road_qa.json",report);return report

def load_index(path):
    idx=m.RoadIndex()
    arr=np.load(path,mmap_mode="r",allow_pickle=False)
    for row in arr:idx.add(tuple(tuple(map(float,p)) for p in row))
    return idx

class Terrain:
    def __init__(self,x0,y0,step,z):
        self.x0=x0;self.y0=y0;self.step=step;self.z=z
    def height(self,x,y):
        i=(x-self.x0)/self.step;j=(y-self.y0)/self.step
        i=max(0.,min(self.z.shape[1]-1.00001,i));j=max(0.,min(self.z.shape[0]-1.00001,j))
        a,b=int(i),int(j);u,v=i-a,j-b
        A,B,C,D=self.z[b,a],self.z[b,a+1],self.z[b+1,a+1],self.z[b+1,a]
        return float(A+(B-A)*u+(C-B)*v if u>=v else A+(C-D)*u+(D-A)*v)
    def save(self,path):np.savez(path,x0=self.x0,y0=self.y0,step=self.step,z=self.z)
    @classmethod
    def load(cls,path):
        with np.load(path,allow_pickle=False) as d:return cls(float(d["x0"]),float(d["y0"]),float(d["step"]),d["z"])

def build_terrain(ref,tiles,road_file,tmp,roof_file=None):
    import rasterio
    x0,y0,x1,y1=ref.bounds;step=24.
    x0=math.floor(x0/step)*step-step;y0=math.floor(y0/step)*step-step
    xs=np.arange(x0,x1+step*2,step);ys=np.arange(y0,y1+step*2,step)
    x,y=np.meshgrid(xs,ys);lon,lat=ref.ll(x.ravel(),y.ravel());values=np.full(x.size,np.nan)
    for path in tiles:
        with rasterio.open(path) as ds:
            b=ds.bounds;mask=(lon>=b.left)&(lon<=b.right)&(lat>=b.bottom)&(lat<=b.top)
            ids=np.flatnonzero(mask)
            if not len(ids):continue
            inv=~ds.transform;cols,rows=inv*(lon[ids],lat[ids])
            rows=np.clip(np.floor(rows).astype(int),0,ds.height-1);cols=np.clip(np.floor(cols).astype(int),0,ds.width-1)
            band=ds.read(1,masked=True);samples=band[rows,cols].astype("f8").filled(np.nan);values[ids]=samples
    need(np.isfinite(values).all(),"terrain coverage missing at "+str(int(np.isnan(values).sum()))+" samples")
    datum=float(np.median(values));grid=np.clip(values.reshape(x.shape)-datum,-6.,15.)
    # DSM includes building tops. Smooth and bound relief; no survey claim.
    padded=np.pad(grid,1,mode="edge");grid=sum(padded[j:j+grid.shape[0],i:i+grid.shape[1]] for j in range(3) for i in range(3))/9.
    upper=np.full(grid.shape,np.inf);arr=np.load(road_file,mmap_mode="r",allow_pickle=False)
    roof=load_index(roof_file) if roof_file is not None else m.RoadIndex()
    buried=0
    # All terrain cells intersecting a low road are constrained below its
    # minimum native Z. Elevated decks are excluded unless near grade.
    for start in range(0,len(arr),20000):
        a=np.asarray(arr[start:start+20000]);mins=a.min(axis=1);maxs=a.max(axis=1)
        for tri,lo,hi in zip(a,mins,maxs):
            if lo[2]>2.8:continue
            if hi[2]<=st.FLOOR_LIMIT+1e-6 and all(st.roof_covers(roof,p) for p in tri):
                buried+=1;continue
            i0=max(0,int(math.floor((lo[0]-x0)/step)));i1=min(grid.shape[1]-1,int(math.ceil((hi[0]-x0)/step)))
            j0=max(0,int(math.floor((lo[1]-y0)/step)));j1=min(grid.shape[0]-1,int(math.ceil((hi[1]-y0)/step)))
            if i1>=i0 and j1>=j0:
                upper[j0:j1+1,i0:i1+1]=np.minimum(upper[j0:j1+1,i0:i1+1],float(lo[2])-.20)
    constrained=np.isfinite(upper);grid=np.minimum(grid,upper)
    # Blend surrounding cells downward to prevent sharp terrain cliffs.
    for _ in range(2):
        p=np.pad(grid,1,mode="edge");near=np.minimum.reduce([p[0:-2,1:-1],p[2:,1:-1],p[1:-1,0:-2],p[1:-1,2:]])
        grid=np.minimum(grid,near+step*.12)
    terrain=Terrain(x0,y0,step,grid);terrain.save(tmp/"terrain.npz")
    writer=m.Tiles(ref,tmp/"tiles");overview=m.Tiles(ref,tmp/"tiles",cell=2048)
    for j in range(len(ys)-1):
        for i in range(len(xs)-1):
            a=(xs[i],ys[j],grid[j,i]);b=(xs[i+1],ys[j],grid[j,i+1]);c=(xs[i+1],ys[j+1],grid[j+1,i+1]);d=(xs[i],ys[j+1],grid[j+1,i])
            tris=[(a,b,c),(a,c,d)];writer.extend("terrain",tris);overview.extend("overview_terrain",tris)
    rows=writer.write()+overview.write();model.save(tmp/"tiles.json",rows)
    report={"samples":int(grid.size),"grid_step_m":step,"roof_protected_floor_triangles":buried,"dsm_relative_reference_m":datum,"road_constrained_samples":int(constrained.sum()),
            "terrain_z_range_m":[float(grid.min()),float(grid.max())],"triangles":dict(writer.total),"tiles":len(rows),
            "scope":"source DSM adapted to immutable native z; enclosed tunnel body is exempt from open-road terrain cutting"}
    model.save(tmp/"terrain_qa.json",report);return report


def clip_halfplane(poly, fn):
    if not poly:return []
    result=[]
    a=poly[-1];fa=fn(a)
    for b in poly:
        fb=fn(b)
        if (fa>=-1e-8)!=(fb>=-1e-8):
            t=fa/(fa-fb);result.append((a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t))
        if fb>=-1e-8:result.append(b)
        a,fa=b,fb
    return result

def drape(tri,terrain):
    b=m.bbox(tri);step=terrain.step;x0=terrain.x0;y0=terrain.y0
    i0=max(0,int(math.floor((b[0]-x0)/step)));i1=min(terrain.z.shape[1]-2,int(math.floor((b[2]-x0)/step)))
    j0=max(0,int(math.floor((b[1]-y0)/step)));j1=min(terrain.z.shape[0]-2,int(math.floor((b[3]-y0)/step)))
    for j in range(j0,j1+1):
        for i in range(i0,i1+1):
            x=x0+i*step;y=y0+j*step;poly=[p[:2] for p in tri]
            for fn in (lambda p:p[0]-x,lambda p:x+step-p[0],lambda p:p[1]-y,lambda p:y+step-p[1]):
                poly=clip_halfplane(poly,fn)
                if len(poly)<3:break
            if len(poly)<3:continue
            for sign in (-1,1):
                part=clip_halfplane(poly,lambda p:sign*((p[0]-x)-(p[1]-y)))
                if len(part)<3:continue
                pp=[(a,b,terrain.height(a,b)+.025) for a,b in part]
                for k in range(1,len(pp)-1):
                    t=m.oriented(pp[0],pp[k],pp[k+1])
                    if t:yield t

def assemble_rings(members,ways):
    """Join relation members by exact node ID, never by nearest coordinates."""
    pool=[list(ways[w]["nodes"]) for w in members if w in ways]
    if len(pool)!=len(members):return None
    rings=[]
    while pool:
        r=pool.pop(0)
        while r[0]!=r[-1]:
            i=next((i for i,p in enumerate(pool) if r[-1] in (p[0],p[-1])),None)
            if i is None:return None
            p=pool.pop(i)
            if p[-1]==r[-1]:p.reverse()
            r.extend(p[1:])
        rings.append(r)
    return rings

def feature_kind(t):
    if t.get("building") not in (None,"no") or t.get("building:part") not in (None,"no"):return "buildings"
    if t.get("natural")=="water" or "water" in t or t.get("waterway")=="riverbank" or t.get("landuse") in ("reservoir","basin"):return "water"
    if t.get("landuse") in ("grass","forest","recreation_ground","meadow","orchard","village_green") or t.get("natural") in ("wood","scrub","grassland") or t.get("leisure") in ("park","garden","pitch"):return "green"
    return None

def height(t):
    for key,mult in (("height",1),("building:levels",3.1)):
        v=re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:m)?\s*",str(t.get(key,"")))
        if v and float(v[1])>0:return min(250.,float(v[1])*mult),"SOURCE_TAG" if key=="height" else "MODELED_FROM_LEVELS"
    return ({"apartments":12.4,"commercial":9.3,"industrial":6.,"garage":3.,"shed":2.8}.get(t.get("building"),6.2),"MODELED_DEFAULT")

def build_environment(canonical,ref,road_file,terrain_path,tmp,signal_file=None):
    terrain=Terrain.load(terrain_path);idx=load_index(road_file);writer=m.Tiles(ref,tmp/"tiles")
    nodes=canonical["nodes"];ways={w["id"]:w for w in canonical["scene_ways"]};used=set();features=[];review=[];counts=collections.Counter()
    def coords(refs):
        return [(*ref.xy(nodes[n]["lon"],nodes[n]["lat"]),0.) for n in refs]
    for r in canonical["scene_relations"]:
        kind=feature_kind(r["tags"])
        if not kind:continue
        outer=[q["ref"] for q in r["members"] if q["type"]=="w" and q["role"] in ("outer","")]
        inner=[q["ref"] for q in r["members"] if q["type"]=="w" and q["role"]=="inner"]
        rs=assemble_rings(outer,ways);holes=assemble_rings(inner,ways)
        if not rs or holes is None:
            review.append({"id":"r"+r["id"],"state":"INCOMPLETE_MULTIPOLYGON"});continue
        used.update(outer+inner);features.append(("r"+r["id"],kind,r["tags"],rs+holes))
    for wid,w in ways.items():
        kind=feature_kind(w["tags"])
        if not kind or wid in used:continue
        if len(w["nodes"])<4 or w["nodes"][0]!=w["nodes"][-1]:
            review.append({"id":"w"+wid,"state":"NONCLOSED_SOURCE_FEATURE"});continue
        features.append(("w"+wid,kind,w["tags"],[w["nodes"]]))
    accepted=[];vegetation=[];building_index=m.RoadIndex()
    for i,(fid,kind,t,refs) in enumerate(features):
        if i%1000==0:print("[SCENE FEATURES]",i,"/",len(features),flush=True)
        rings=[coords(r) for r in refs];flat=[p for r in rings for p in r]
        if not flat:continue
        try:tris=m.polygon_tris(rings,0)
        except ValueError:
            review.append({"id":fid,"state":"INVALID_POLYGON"});continue
        if not tris:review.append({"id":fid,"state":"ZERO_AREA"});continue
        cx=sum(p[0] for p in flat)/len(flat);cy=sum(p[1] for p in flat)/len(flat)
        if kind=="buildings":
            h,prov=height(t);base=min(terrain.height(p[0],p[1]) for p in flat)-.08
            kept,loss=surface.clip_building(tris,idx,base,h)
            if loss>.30 or not kept:
                review.append({"id":fid,"state":"ROAD_FOOTPRINT_CONFLICT_OMITTED","area_fraction":loss});counts["buildings_conflict_omitted"]+=1;continue
            if loss>1e-6:
                writer.extend(kind,surface.clipped_prism(kept,base,h))
                review.append({"id":fid,"state":"MODELED_PARTIAL_FOOTPRINT_CLIP","area_fraction":loss})
                counts["buildings_conflict_clipped"]+=1
            else:writer.extend(kind,m.prism(rings,base,h))
            counts["building_height_"+prov]+=1
            for tri in kept:building_index.add(tri)
        else:
            h=0;prov="SOURCE_FOOTPRINT"
            # Clip each feature triangle to the terrain grid and its diagonal
            # so the overlay conforms to the exact triangular terrain surface.
            for tri in tris:
                for t3 in drape(tri,terrain):
                    writer.add(kind,t3)
        counts[kind]+=1;accepted.append({"id":fid,"kind":kind,"height_m":h,"height_provenance":prov,"focus":ref.geographic((cx,cy,terrain.height(cx,cy)))})
    # Reuse licensed tree asset only at real tagged source tree nodes; no random buildings.
    for nid,p in sorted(nodes.items()):
        if p.get("tags",{}).get("natural")!="tree":continue
        x,y=ref.xy(p["lon"],p["lat"])
        if idx.ground_clear(x,y,1.2) and building_index.ground_clear(x,y,1.2):
            vegetation.append({"id":"tree-"+nid,"position":ref.geographic((x,y,terrain.height(x,y))),
                               "model":"visual_v2/tree.glb","provenance":"SOURCE_NODE_MODELED_ASSET"})
    # Add sparse deterministic modeled vegetation on source green polygons,
    # restricted to candidate points inside a tessellated green feature.
    for fid,kind,t,refs in features:
        if kind!="green" or t.get("natural") not in ("wood","scrub") and t.get("landuse") not in ("forest","orchard") and t.get("leisure") not in ("park","garden"):continue
        try:tris=m.polygon_tris([coords(r) for r in refs],0)
        except ValueError:continue
        for i,tri in enumerate(tris):
            if i%3:continue
            x=sum(p[0] for p in tri)/3;y=sum(p[1] for p in tri)/3
            if abs(m.area(*tri))<25 or not idx.ground_clear(x,y,1.5) or not building_index.ground_clear(x,y,1.5):continue
            vegetation.append({"id":"green-"+fid+"-"+str(i),"position":ref.geographic((x,y,terrain.height(x,y))),
                               "model":"visual_v2/tree.glb","provenance":"MODELED_WITHIN_SOURCE_GREEN_POLYGON"})
    if signal_file:
        # Model furniture rather than claim surveyed lamp coordinates. Use only
        # positions clear of the actual ground road and restrict density.
        lamps=[]
        for h in model.load(signal_file):
            p=h.get("roadside_xyz")
            if not p or abs(p[2])>1 or not idx.ground_clear(p[0],p[1],.8) or not building_index.ground_clear(p[0],p[1],.8):continue
            if any(math.dist(p[:2],q[:2])<35 for q in lamps):continue
            lamps.append(p)
            vegetation.append({"id":"lamp-"+h["id"],"position":ref.geographic((p[0],p[1],terrain.height(p[0],p[1]))),
                               "model":"visual_v3/streetlamp.glb","provenance":"MODELED_ROADSIDE_FURNITURE"})
    rows=writer.write();model.save(tmp/"tiles.json",rows);model.save(tmp/"features.json",accepted)
    model.save(tmp/"vegetation.json",vegetation);model.save(tmp/"environment_review.json",review)
    report=dict(counts)|{"source_features":len(features),"accepted_features":len(accepted),"review_count":len(review),
                         "vegetation_instances":len(vegetation),"tiles":len(rows),"triangles":dict(writer.total),
                         "scope":"source footprints; minor conflicts clipped, major conflicts omitted; no fabricated buildings"}
    need(counts["buildings"]>0,"no source building surfaces")
    model.save(tmp/"environment_qa.json",report);return report
