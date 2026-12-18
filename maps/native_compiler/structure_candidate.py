"""Immutable geometry-only native candidate from an accepted SUMO build.
No OSM import, no permission rewriting, no accepted-manifest replacement.
"""
from __future__ import annotations
import collections,math,shutil,xml.etree.ElementTree as ET
from pathlib import Path
from maps.canonical import model
from . import native as n,structure_profile as p
from .pipeline import run_native,stage,stage_hash,tls_check,binary

need=p.need
sha=model.sha;read=model.load;save=model.save

def movement_key(c):return tuple(c.get(k,"") for k in ("from","to","fromLane","toLane"))
def norm_float(v,default):
    return round(float(v if v is not None else default),6)
def tls_snapshot(net):
    def elem(el):return (el.tag,tuple(sorted(el.attrib.items())),tuple(elem(x) for x in el))
    return { (t.get("id"),t.get("programID")):elem(t) for t in net["root"].findall("tlLogic")}
def edge_snapshot(net):
    rows={}
    for eid,e in net["normal"].items():
        rows[eid]=(e.get("from"),e.get("to"),e.get("type"),e.get("priority"),tuple(
            (l.get("id"),l.get("index"),tuple(sorted(n.permission_mask(l.attrib))),
             norm_float(l.get("speed"),0),norm_float(l.get("width"),3.2),
             l.get("changeLeft","all"),l.get("changeRight","all"),
             tuple(sorted(tuple(sorted(x.attrib.items())) for x in l.findall("stopOffset"))))
            for l in e.findall("lane")))
    return rows
def connection_mask(net,c):
    a=net["byindex"][c.get("from"),c.get("fromLane")]
    b=net["byindex"][c.get("to"),c.get("toLane")]
    mask=n.permission_mask(a.attrib)&n.permission_mask(b.attrib)&n.permission_mask(c.attrib)
    via=c.get("via");seen=set()
    while via:
        need(via in net["lanes"] and via not in seen,"broken connector chain: "+str(via));seen.add(via)
        mask &= n.permission_mask(net["lanes"][via].attrib)
        eid,idx=net["lane_edge"][via]
        link=net["internal_connections"].get((eid,idx,c.get("to"),c.get("toLane")))
        if link is None:break
        mask &= n.permission_mask(link.attrib);via=link.get("via")
    return tuple(sorted(mask))
def movement_snapshot(net):
    rows={}
    for c in net["connections"]:
        k=movement_key(c);need(k not in rows,"duplicate normal movement "+str(k))
        rows[k]=(connection_mask(net,c),c.get("tl",""),c.get("linkIndex",""),c.get("linkIndex2",""),c.get("dir",""),c.get("state",""))
    return rows
def compare_inventory(a,b,limit=30):
    return {"missing":sorted(set(a)-set(b),key=str)[:limit],
            "extra":sorted(set(b)-set(a),key=str)[:limit],
            "changed":[k for k in sorted(set(a)&set(b),key=str) if a[k]!=b[k]][:limit],
            "missing_count":len(set(a)-set(b)),"extra_count":len(set(b)-set(a)),
            "changed_count":sum(a[k]!=b[k] for k in set(a)&set(b))}
def semantic_regression(old,new):
    a=edge_snapshot(old);b=edge_snapshot(new);x=movement_snapshot(old);y=movement_snapshot(new)
    t=tls_snapshot(old);u=tls_snapshot(new)
    report={"normal_edges":len(a),"normal_lanes":sum(len(v[4]) for v in a.values()),
            "lane_movements":len(x),"tls_programs":len(t),
            "edge_diff":compare_inventory(a,b),"movement_diff":compare_inventory(x,y),
            "tls_diff":compare_inventory(t,u),"internal_lane_counts":[len(old["lanes"])-sum(len(v[4]) for v in a.values()),len(new["lanes"])-sum(len(v[4]) for v in b.values())]}
    report["unchanged"]=all(not report[k][i] for k in ("edge_diff","movement_diff","tls_diff") for i in ("missing_count","extra_count","changed_count"))
    # Normal lane IDs / masks and exact per-connection effective class mask,
    # right of way, TLS link binding and TLS phase content are all compared.
    return report

def xy_shape_regression(old,new,affected):
    bad=[];max_error=0.;count=0
    for eid,e in old["normal"].items():
        if eid not in new["normal"]:continue
        for l in e.findall("lane"):
            lid=l.get("id")
            if lid not in new["lanes"]:continue
            a=p.xyz(l.get("shape"));b=p.xyz(new["lanes"][lid].get("shape"))
            if [(x,y) for x,y,z in a]==[(x,y) for x,y,z in b]:count+=1;continue
            # Shape resampling is allowed, not a new planar road alignment.
            err=max(max(min(p.projection(q,u,v)[0] for u,v in zip(dst,dst[1:])) for q in src)
                    for src,dst in ((a,b),(b,a)))
            max_error=max(max_error,err);count+=1
            if err>.25:bad.append({"lane":lid,"xy_m":err,"patched":eid in affected})
    return {"lanes_checked":count,"max_xy_deviation_m":max_error,"violations":bad[:100],"violation_count":len(bad)}

def continuity(net):
    by=net["byindex"];lanes=net["lanes"];out={}
    for c in net["root"].findall("connection"):
        a=by.get((c.get("from"),c.get("fromLane")))
        b=lanes.get(c.get("via")) if c.get("via") else by.get((c.get("to"),c.get("toLane")))
        if a is None or b is None:continue
        x=p.xyz(a.get("shape"))[-1];y=p.xyz(b.get("shape"))[0]
        out[(a.get("id"),b.get("id"))]=(math.dist(x[:2],y[:2]),abs(x[2]-y[2]))
    return out
def continuity_regression(old,new):
    before=continuity(old);after=continuity(new);bad=[]
    for k,(xy,dz) in after.items():
        a,b=before.get(k,(0.,0.))
        if (xy>.25 and xy>a+.05) or (dz>.15 and dz>b+.05):
            bad.append({"lanes":k,"before":[a,b],"after":[xy,dz]})
    return {"connections_checked":len(after),"new_seams":bad[:100],"new_seam_count":len(bad)}

def connector_patch(old,pred,folder):
    root=ET.Element("connections");count=0
    for c in old["connections"]:
        a=old["byindex"][c.get("from"),c.get("fromLane")]
        b=old["byindex"][c.get("to"),c.get("toLane")]
        aa=p.xyz(a.get("shape"));bb=p.xyz(b.get("shape"))
        ap=pred.get(a.get("id"),aa);bp=pred.get(b.get("id"),bb)
        da=ap[-1][2]-aa[-1][2];db=bp[0][2]-bb[0][2]
        if max(abs(da),abs(db))<1e-6 or not c.get("via"):continue
        pts=[];via=c.get("via");seen=set()
        while via:
            need(via not in seen and via in old["lanes"],"broken old connector chain");seen.add(via)
            q=p.xyz(old["lanes"][via].get("shape"))
            for v in q:
                if not pts or math.dist(v,pts[-1])>1e-8:pts.append(v)
            eid,ix=old["lane_edge"][via]
            cc=old["internal_connections"].get((eid,ix,c.get("to"),c.get("toLane")))
            via=cc.get("via") if cc is not None else None
        if len(pts)<2:continue
        length=sum(math.dist(x[:2],y[:2]) for x,y in zip(pts,pts[1:]));acc=0.;result=[]
        for i,q in enumerate(pts):
            if i:acc+=math.dist(pts[i-1][:2],q[:2])
            f=acc/length if length>1e-8 else i/(len(pts)-1)
            result.append((q[0],q[1],q[2]+(1-f)*da+f*db))
        attrs={k:c.get(k) for k in ("from","to","fromLane","toLane","allow","disallow") if c.get(k) is not None}
        attrs["shape"]=p.shape_text(result)
        ET.SubElement(root,"connection",attrs);count+=1
    ET.ElementTree(root).write(folder/"profile.con.xml",encoding="utf-8",xml_declaration=True)
    return count

def _patch_values(net,folder):
    """Explicit geometry changes only, computed on the accepted native graph.

    Lane lengths are logical simulation lengths and are deliberately unchanged.
    No requests, priority, TLS, movement, access or routing IDs are regenerated.
    """
    updates={}
    def put(tag,e,attrs):
        key=(tag,e.get("id"))
        row=updates.setdefault(key,{})
        for k,v in attrs.items():
            need(k in ({"z","shape"} if tag=="junction" else {"shape"}),"invalid geometry attribute")
            need(k not in row or row[k]==v,"conflicting geometry patch "+str(key))
            if e.get(k)!=v:row[k]=v
    junctions={j.get("id"):j for j in net["root"].findall("junction")}
    for x in ET.parse(folder/"profile.nod.xml").getroot():
        j=junctions[x.get("id")]
        need(all(float(j.get(k))==float(x.get(k)) for k in ("x","y")),"node XY drift")
        put("junction",j,{k:x.get(k) for k in ("z","shape") if k in x.attrib})
    pred={}
    for x in ET.parse(folder/"profile.edg.xml").getroot():
        e=net["normal"][x.get("id")]
        put("edge",e,{"shape":x.get("shape")})
        for y in x.findall("lane"):
            l=net["byindex"][(e.get("id"),y.get("index"))]
            pred[l.get("id")]=p.xyz(y.get("shape"))
            put("lane",l,{"shape":y.get("shape")})
    chains=0
    for c in net["connections"]:
        a=net["byindex"][(c.get("from"),c.get("fromLane"))]
        b=net["byindex"][(c.get("to"),c.get("toLane"))]
        aa=p.xyz(a.get("shape"));bb=p.xyz(b.get("shape"))
        da=pred.get(a.get("id"),aa)[-1][2]-aa[-1][2]
        db=pred.get(b.get("id"),bb)[0][2]-bb[0][2]
        if max(abs(da),abs(db))<1e-6:continue
        via=c.get("via");seen=set();parts=[]
        while via:
            need(via not in seen and via in net["lanes"],"broken accepted connector chain")
            seen.add(via);l=net["lanes"][via];pts=p.xyz(l.get("shape"))
            need(len(pts)>=2,"invalid internal lane shape")
            lengths=[math.dist(u[:2],v[:2]) for u,v in zip(pts,pts[1:])]
            parts.append((l,pts,lengths))
            eid,idx=net["lane_edge"][via]
            nxt=net["internal_connections"].get((eid,idx,c.get("to"),c.get("toLane")))
            via=nxt.get("via") if nxt is not None else None
        if not parts:continue
        chains+=1
        total=sum(sum(x[2]) for x in parts)
        count=sum(len(x[2]) for x in parts)
        need(total>1e-8 or abs(da-db)<.15,"zero-span connector with divergent endpoint heights")
        acc=0.;i=0
        for l,pts,lengths in parts:
            result=[];start_delta=None
            for k,q in enumerate(pts):
                if k:acc+=lengths[k-1];i+=1
                f=min(1.,acc/total) if total>1e-8 else i/count
                delta=(1-f)*da+f*db
                if start_delta is None:start_delta=delta
                result.append((q[0],q[1],q[2]+delta))
            put("lane",l,{"shape":p.shape_text(result)})
            # Internal junction ID identifies the downstream internal lane.
            # Its planar position and all conflict / incoming lane metadata stay fixed.
            if l.get("id") in junctions:
                j=junctions[l.get("id")]
                need(j.get("type")=="internal","unexpected junction/lane ID collision")
                attrs={"z":f'{float(j.get("z","0"))+start_delta:.6f}'}
                if j.get("shape"):
                    attrs["shape"]=p.shape_text([(x,y,z+start_delta) for x,y,z in p.xyz(j.get("shape"))])
                put("junction",j,attrs)
    updates={k:v for k,v in updates.items() if v}
    return updates,chains

def verify_geometry_only(old,new,updates):
    """Exact comparison of the full XML tree, not merely selected movement fields."""
    import itertools
    for (tag,ident),row in updates.items():
        need(tag in ("junction","edge","lane") and bool(ident) and row
             and set(row)<=({"z","shape"} if tag=="junction" else {"shape"}),
             "invalid geometry-only field allowlist")
    seen=set();count=0
    for a,b in itertools.zip_longest(old.iter(),new.iter()):
        need(a is not None and b is not None,"native XML inventory changed")
        key=(a.tag,a.get("id"));expected=dict(a.attrib)
        if key in updates:
            need(key not in seen,"ambiguous patch target "+str(key))
            expected.update(updates[key]);seen.add(key)
        need(a.tag==b.tag and expected==b.attrib and len(a)==len(b)
             and (a.text or "").strip()==(b.text or "").strip(),
             "non-authorized native XML change: "+str(key))
        count+=1
    need(seen==set(updates),"missing geometry patch targets")
    return {"xml_elements_checked":count,"patched_elements":len(seen),
            "patched_attributes":sum(len(x) for x in updates.values()),
            "all_other_xml_attributes_unchanged":True}

def geometry_only_candidate(old,path,folder):
    # Deliberate bounded exception to netconvert re-generation:
    # start from the accepted net, not a rejected regenerated net.
    updates,chains=_patch_values(old,folder)
    candidate=ET.parse(path)
    for e in candidate.getroot().iter():
        row=updates.get((e.tag,e.get("id")))
        if row:e.attrib.update(row)
    from maps.road_model.junction_patch import apply_native_fields
    junction_updates,junction_report=apply_native_fields(candidate.getroot())
    for key,row in junction_updates.items():updates.setdefault(key,{}).update(row)
    save(folder/"junction_fields.json",junction_report)
    report=verify_geometry_only(old["root"],candidate.getroot(),updates)
    # Internal lane XY must remain exactly at its accepted sampled coordinates.
    # Check the resulting shapes for new steep segments before serialization.
    for (tag,lid),row in updates.items():
        if tag!="lane":continue
        pts=p.xyz(row["shape"]);old_pts=p.xyz(old["lanes"][lid].get("shape"))
        if lid.startswith(":"):
            need(len(pts)==len(old_pts) and all(math.dist(a[:2],b[:2])<=1e-6 for a,b in zip(pts,old_pts)),
                 "internal planar alignment changed: "+lid)
        for a,b in zip(pts,pts[1:]):
            dz=abs(b[2]-a[2]);ds=math.dist(a[:2],b[:2])
            need(dz<=.25 or dz/max(ds,1e-9)<=.20,"patched lane grade too steep: "+lid)
    report["connector_chains"]=chains
    report["by_element"]={tag:sum(k[0]==tag for k in updates) for tag in ("edge","lane","junction")}
    # Validate the serialized bytes again in compile_candidate after read_net.
    dest=folder/"geometry_only.net.xml"
    candidate.write(dest,encoding="utf-8",xml_declaration=True)
    save(folder/"geometry_only_changes.json",report)
    return dest,updates

def modeled_structure(net,way):
    edges=net["byway"].get(way,[])
    need(edges,"missing native structure "+way)
    return any(n.permitted(l.attrib,cl) for eid in edges
               for l in net["normal"][eid].findall("lane") for cl in n.CLASSES)

def probe_routes(old_b2,net,profile,policy,patched_edges):
    old=read(old_b2/"smoke/route_inventory.json");routes=list(old.values())
    graphs=n.graphs(net)
    reverse={cl:collections.defaultdict(list) for cl in graphs}
    for cl,g in graphs.items():
        for a,bs in g.items():
            for b in bs:reverse[cl][b].append(a)
    candidates=set(w for w,v in profile.ways.items() if v["structure"]["tunnel"] not in (None,"no"))
    for eid in patched_edges:
        for w in net["ids"][eid]:
            if profile.ways[w]["structure"]["bridge"] not in (None,"no"):candidates.add(w)
    for w in sorted(candidates,key=int):
        if not modeled_structure(net,w):
            print("[STRUCTURE] no modeled vehicle class admitted",w,flush=True)
            continue
        chosen=None
        for eid in sorted(net["byway"].get(w,[])):
            edge=net["normal"][eid]
            for cl in ("passenger","motorcycle","bus","truck"):
                if not any(n.permitted(l.attrib,cl) for l in edge.findall("lane")):continue
                g=graphs[cl];pre=sorted(reverse[cl].get(eid,[]));post=sorted(g.get(eid,[]))
                options=([a,eid,b] for a in pre[:6] for b in post[:6] if a!=b and a!=eid and b!=eid)
                opts=list(options)+[[a,eid] for a in pre[:6] if a!=eid]+[[eid,b] for b in post[:6] if b!=eid]+[[eid]]
                for path in opts:
                    if n.route_policy_violations(policy,cl,path):continue
                    if len(path)==1 and float(edge.find("lane").get("length"))<12:continue
                    chosen={"class":cl,"role":"structure:"+w,"edges":path};break
                if chosen:break
            if chosen:break
        need(chosen is not None,"no legal probe for structure "+w);routes.append(chosen)
    return routes

def build_candidate(workspace,setup,home,run,b1,old_b2,old_manifest,code_hashes):
    from maps.urban_scene.structure_scene import registry
    map_key=old_manifest.get("map_key","m01")
    need(map_key in ("m01","m02","m03","m04"),"invalid map key")
    canonical_file=b1/map_key/"canonical.json"
    data=read(canonical_file)
    need(data["map_key"]==map_key,"canonical map mismatch")
    ledger=read(old_b2/"source/source_ledger.json")
    old=n.read_net(old_b2/"compile/network.net.xml")
    original=read(old_b2/"geometry/native_geometry.json")
    need(original["network_sha256"]==old_manifest["network_sha256"] and original["map_key"]==map_key,"old native geometry identity")
    ident={"schema":1,"source_native":old_manifest["revision"],"source_manifest_sha256":sha(old_b2/"manifest.json"),
           "canonical_sha256":sha(canonical_file),"code_sha256":code_hashes,"tools":old_manifest["identity"]["tools"]}
    revision="native-"+map_key+"-structure-"+model.digest(ident)[:20]
    out=setup/"Data/Compiled"/revision;out.mkdir(parents=True,exist_ok=True)
    save(run/"revision.json",{"revision":revision,"directory":str(out),"identity":ident})
    print("[NATIVE CANDIDATE]",revision,flush=True)
    prof=None
    def prepare(tmp):
        nonlocal prof
        from maps.execution.snapshot import save_object
        prof=p.Profile(data,ledger,original["native_location"])
        profile_report=prof.solve(original,old["normal"])
        save(tmp/"profile_solver.json",profile_report);save_object(tmp/"profile_state.json",prof)
        predicted,detail=prof.make_patch(old["root"],original,old["normal"],tmp)
        detail["patched_connections"]=connector_patch(old,predicted,tmp)
        d=p.audit_native_samples(prof,original,predicted);save(tmp/"predicted_clearance.json",d)
        need(not d["violations"],"predicted native crossing gap")
        slopes=[]
        for lid,pts in predicted.items():
            for a,b in zip(pts,pts[1:]):
                dz=abs(b[2]-a[2]);ds=math.dist(a[:2],b[:2])
                if dz>.25 and dz/max(ds,1e-9)>.20:slopes.append([lid,ds,dz])
        need(not slopes,"predicted steep segment "+str(slopes[:10]))
        save(tmp/"patch_report.json",detail);return detail
    source_inputs={"canonical":sha(canonical_file),"network":sha(old_b2/'compile/network.net.xml'),"geometry":sha(old_b2/'geometry/native_geometry.json'),"ledger":sha(old_b2/'source/source_ledger.json'),"implementation":code_hashes,"tools":{"netconvert":ident['tools']['netconvert']}}
    source,sr=stage(out,"source",source_inputs,True,prepare)
    if (source/"profile_state.json").exists():
        from maps.execution.snapshot import restore_object
        prof=restore_object(source/"profile_state.json",p.Profile.__new__(p.Profile))
        profile_report=read(source/"profile_solver.json")
    else:
        # Published legacy receipts remain immutable and readable.
        prof=p.Profile(data,ledger,original["native_location"]);profile_report=prof.solve(original,old["normal"])
    save(run/"profile_solver.json",profile_report)
    patch=read(source/"patch_report.json")
    exe=binary(home,"netconvert");sumo=binary(home,"sumo")
    need(sha(exe)==ident["tools"]["netconvert"] and sha(sumo)==ident["tools"]["sumo"],"native tools differ from accepted B2")
    def compile_candidate(tmp):
        for name in ("profile.nod.xml","profile.edg.xml","profile.con.xml"):shutil.copyfile(source/name,tmp/name)
        old_compile=old_b2/"compile"
        attempts=[]
        # Geometry-only patch to accepted native XML, verified against the entire
        # original tree. Never allow netconvert to regenerate accepted movement semantics.
        for strategy in ("geometry_only",):
            net=None;g=None
            try:
                path,updates=geometry_only_candidate(old,old_compile/"network.net.xml",tmp)
                net=n.read_net(path);reg=semantic_regression(old,net)
                exact=verify_geometry_only(old["root"],net["root"],updates)
                save(tmp/(strategy+"_exact_xml.json"),exact)
                save(tmp/(strategy+"_semantics.json"),reg)
                need(reg["unchanged"],"native traffic semantics changed")
                # Keep CRS and planar alignments. Source geometry is not shifted.
                a=old["root"].find("location");b=net["root"].find("location")
                need(a.get("netOffset")==b.get("netOffset") and a.get("projParameter")==b.get("projParameter"),"native reference changed")
                xy=xy_shape_regression(old,net,set(patch["edge_ids"]));save(tmp/(strategy+"_xy.json"),xy)
                need(not xy["violation_count"],"native XY alignment changed")
                seams=continuity_regression(old,net);save(tmp/(strategy+"_continuity.json"),seams)
                need(not seams["new_seam_count"],"new native connector gaps")
                prep=ledger|{"selected":prof.ways}
                g=n.geometry_export(net,prep,data)
                clearance=p.audit_native_samples(prof,g)
                # Also check new crossings; original XY samples cannot vanish by
                # densifying a lane segment into two segments.
                extra=prof.native_crossings(g,net["normal"])
                newbad=[x for x in extra if x["clearance_m"]<p.MIN_CLEARANCE-1e-5]
                clearance["new_crossing_conflicts"]=newbad
                save(tmp/(strategy+"_clearance.json"),clearance)
                need(not clearance["violations"] and not newbad,"candidate separated crossing clearance failed")
                # Every source tunnel has a physically below-ground body.
                tunnel_depth={}
                for w,rows in registry(data,prof,g,net["normal"])["tunnels"].items():
                    ids=set(rows);depth=min(v[2] for l in g["lanes"] if l["id"] in ids for v in l["shape_xyz_m"])
                    tunnel_depth[w]=depth
                need(all(v<=-4.4 for v in tunnel_depth.values()),"tunnel body depth missing")
                policy=n.via_way_policy(net,prep)
                r=n.restriction_check(net,prep,n.graphs(net));audit=n.audit_route_policy(policy,r)
                need(not audit["native_local_violations"],"native local restriction regression")
                need(policy["rules"]==read(old_b2/"geometry/route_policy.json")["rules"],"route history rule regression")
                if any(c.get("tl") for c in old["connections"]):
                    tls_check(net)
                else:
                    need(not any(c.get("tl") for c in net["connections"]),"unexpected TLS movement")
                # Retain failed-attempt logs; only a verified network gets the
                # canonical candidate filename and stage receipt.
                path.replace(tmp/"network.net.xml")
                save(tmp/"grade_clearance.json",clearance);save(tmp/"tunnel_depths.json",tunnel_depth)
                attempts.append({"strategy":strategy,"status":"PASS"});save(tmp/"attempts.json",attempts)
                return {"strategy":strategy,"semantics":reg,"exact_xml":exact,"xy":xy,"continuity":seams,
                        "crossings":clearance["crossings"],"min_clearance_m":clearance["min_clearance_m"],"tunnel_depths":tunnel_depth}
            except Exception as exc:
                attempts.append({"strategy":strategy,"status":"FAIL","error":str(exc)})
                save(tmp/"attempts.json",attempts);print("[CANDIDATE REJECTED]",strategy,str(exc),flush=True)
        raise ValueError("geometry-only native candidate rejected; inspect exact XML, clearance and continuity evidence")
    comp,cr=stage(out,"compile",{"source":stage_hash(source),"tools":{"netconvert":ident['tools']['netconvert']}},True,compile_candidate)
    net=n.read_net(comp/"network.net.xml")
    prep=ledger|{"selected":prof.ways}
    policy=n.via_way_policy(net,prep);policy["network_sha256"]=sha(comp/"network.net.xml")
    def export(tmp):
        g=n.geometry_export(net,prep,data);g["network_sha256"]=policy["network_sha256"]
        g["structure_registry"]=registry(data,prof,g,net["normal"])
        need(not g["structure_registry"]["unresolved_cycles"],"unresolved source roundabout cycle")
        mapping=n.mapping(net,data,prep);mapping["network_sha256"]=policy["network_sha256"]
        save(tmp/"native_geometry.json",g);save(tmp/"source_mapping.json",mapping);save(tmp/"route_policy.json",policy)
        return {"lanes":len(g["lanes"]),"roundabouts":len(g["structure_registry"]["rings"]),
                "tunnel_ways":len(g["structure_registry"]["tunnels"]),"bridge_ways":len(g["structure_registry"]["bridges"])}
    gg,gr=stage(out,"geometry",{"network":policy["network_sha256"],"source":stage_hash(source)},True,export)
    routes=probe_routes(old_b2,net,prof,policy,patch["edge_ids"])
    gs=n.graphs(net)
    for row in routes:
        n.require_legal_route(policy,row["class"],row["edges"])
        g=gs[row["class"]]
        need(all(e in g for e in row["edges"]) and all(b in g.get(a,()) for a,b in zip(row["edges"],row["edges"][1:])),
             "probe path is not class-legal: "+str(row))
    def smoke(tmp):
        inv=n.write_routes(tmp/"probe.rou.xml",routes);save(tmp/"route_inventory.json",inv)
        from .pipeline import write_smoke_config
        write_smoke_config(tmp,comp/"network.net.xml",policy["network_sha256"])
        run_native([sumo,"-c",tmp/"probe.sumocfg","--seed","101","--step-length","0.5","--end","1800",
                    "--time-to-teleport","300","--collision.action","warn","--no-step-log","true",
                    "--fcd-output",tmp/"fcd.xml","--fcd-output.attributes","id,x,y,z,angle,type,speed,lane,pos",
                    "--fcd-output.geo","false","--precision","6","--tripinfo-output",tmp/"tripinfo.xml",
                    "--tripinfo-output.write-unfinished","true","--summary-output",tmp/"summary.xml"],tmp,tmp/"sumo.log",360)
        result=n.verify_smoke(tmp/"tripinfo.xml",tmp/"summary.xml",inv)
        need(result["arrived"]==len(inv),"SUMO probe arrival inventory")
        tunnel_ids={w for w,v in prof.ways.items() if v["structure"]["tunnel"] not in (None,"no") and modeled_structure(net,w)}
        tunnel_probes={vid:row["role"].split(":",1)[1] for vid,row in inv.items()
                       if row["role"].startswith("structure:") and row["role"].split(":",1)[1] in tunnel_ids}
        samples=collections.Counter()
        for _,frame in ET.iterparse(tmp/"fcd.xml",events=("end",)):
            if frame.tag!="timestep":continue
            for vehicle in frame.findall("vehicle"):
                wid=tunnel_probes.get(vehicle.get("id"))
                if wid is None:continue
                eid=net["lane_edge"].get(vehicle.get("lane"),("",None))[0]
                if wid in net["ids"].get(eid,[]) and float(vehicle.get("z","inf"))<=-4.4:
                    samples[wid]+=1
            frame.clear()
        result["tunnel_body_fcd_samples"]=dict(samples)
        save(tmp/"tunnel_fcd.json",{"expected":sorted(tunnel_ids),"samples":dict(samples)})
        need(set(samples)==tunnel_ids,"SUMO probes did not exercise every modeled tunnel body")
        return result
    sm,sr2=stage(out,"smoke",{"network":policy["network_sha256"],"route_intent":model.digest(routes),"sumo":ident["tools"]["sumo"]},True,smoke)
    files={f.relative_to(out).as_posix():sha(f) for d in (source,comp,gg,sm) for f in sorted(d.rglob("*")) if f.is_file()}
    manifest={"schema_version":1,"revision":revision,"map_key":map_key,"identity":ident,"network_sha256":policy["network_sha256"],
              "geometry_sha256":sha(gg/"native_geometry.json"),"route_policy_sha256":sha(gg/"route_policy.json"),"files":files,
              "scope":"structure-only candidate; prior B2 immutable; candidate not accepted until local visual review"}
    for dest in (out/"manifest.json",setup/"Data/Manifests"/(revision+".json")):
        if dest.exists():need(sha(dest)==model.digest(manifest),"candidate manifest changed")
        else:save(dest,manifest)
    report={"revision":revision,"manifest_sha256":sha(out/"manifest.json"),"profile":profile_report,
            "compile":cr["detail"],"geometry":gr["detail"],"smoke":sr2["detail"],"probe_count":len(routes)}
    save(run/"native_candidate.json",report)
    # Export concise exact evidence; failed attempts remain in immutable compile stage.
    for name in ("attempts.json","grade_clearance.json","tunnel_depths.json","geometry_only_exact_xml.json","geometry_only_semantics.json","geometry_only_changes.json","geometry_only_xy.json","geometry_only_continuity.json"):
        shutil.copyfile(comp/name,run/name)
    return out,manifest,comp,report
