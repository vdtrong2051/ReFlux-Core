"""Native-network verification and deterministic short traffic probes."""
from __future__ import annotations
import math, re, collections, xml.etree.ElementTree as ET
from pathlib import Path
from .compiler import CLASSES, access_value, explicit_static_lane_intent, DENIED, need
from maps.canonical import model

def shape(s):
    rows=[]
    for item in s.split():
        p=tuple(float(x) for x in item.split(","))
        need(len(p) in (2,3) and all(math.isfinite(x) for x in p),"invalid native shape")
        rows.append(p if len(p)==3 else (*p,0.))
    return rows

def permitted(attrs, cls):
    allow=attrs.get("allow"); deny=attrs.get("disallow","").split()
    return (allow is None or cls in allow.split() or "all" in allow.split()) and cls not in deny and "all" not in deny

def way_ids(edge):
    values=[edge.get("id","")]
    for el in [edge,*edge.findall("lane")]:
        for p in el.findall("param"):
            if p.get("key")=="origId":values+=re.split(r"[,;\s]+",p.get("value",""))
    return sorted({m.group(1) for s in values if (m:=re.fullmatch(r"-?(\d+)(?:[#.].*)?",s))})

def read_net(path):
    # Geometry-only candidates can be indexed before serializing their audited
    # XML tree. This creates no simulation connection or alternate owner.
    root=path if isinstance(path,ET.Element) else ET.parse(path).getroot()
    need(root.tag=="net" and root.find("location") is not None,"missing native location")
    edges={e.get("id"):e for e in root.findall("edge")}
    normal={k:e for k,e in edges.items() if not k.startswith(":") and e.get("function","normal")=="normal"}
    lanes={l.get("id"):l for e in edges.values() for l in e.findall("lane")}
    byindex={(k,l.get("index")):l for k,e in edges.items() for l in e.findall("lane")}
    con=[c for c in root.findall("connection") if c.get("from") in normal and c.get("to") in normal]
    need(normal and lanes and con,"empty native network")
    ids={k:way_ids(e) for k,e in normal.items()}
    byway=collections.defaultdict(list)
    for k,values in ids.items():
        for w in values:byway[w].append(k)
    return {"root":root,"edges":edges,"normal":normal,"lanes":lanes,"byindex":byindex,
            "connections":con,"ids":ids,"byway":dict(byway),
            "internal_connections":{(c.get("from"),c.get("fromLane"),c.get("to"),c.get("toLane")):c
              for c in root.findall("connection") if c.get("from","").startswith(":")},
            "lane_edge":{l.get("id"):(eid,l.get("index")) for eid,e in edges.items() for l in e.findall("lane")}}

def classes_for_connection(n,c):
    a=n["byindex"].get((c.get("from"),c.get("fromLane")))
    b=n["byindex"].get((c.get("to"),c.get("toLane")))
    need(a is not None and b is not None,"dangling native lane connection")
    via=c.get("via"); v=n["lanes"].get(via)
    need(via is None or v is not None,"dangling via lane")
    # A connection may traverse more than one internal lane. Follow the actual
    # internal connection chain if one is present; do not infer geometry joins.
    attrs=[a.attrib,b.attrib,c.attrib]
    if v is not None:
        attrs.append(v.attrib)
        seen={via}
        while via:
            ei,ix=n["lane_edge"][via]
            next_con=n["internal_connections"].get((ei,ix,c.get("to"),c.get("toLane")))
            if next_con is None:break
            attrs.append(next_con.attrib)
            via=next_con.get("via")
            if via:
                need(via in n["lanes"] and via not in seen,"broken internal connector chain")
                seen.add(via);attrs.append(n["lanes"][via].attrib)
    return {cls for cls in CLASSES if all(permitted(x,cls) for x in attrs)}

def semantic(n):
    e={k:{"from":v.get("from"),"to":v.get("to"),
          "lanes":[[l.get("index"),sorted(c for c in CLASSES if permitted(l.attrib,c))]
                   for l in v.findall("lane")]} for k,v in n["normal"].items()}
    moves=sorted((c.get("from"),c.get("to"),c.get("fromLane"),c.get("toLane"),
                  tuple(sorted(classes_for_connection(n,c)))) for c in n["connections"])
    return {"edges":e,"movements":moves}

def roundtrip(initial,final):
    a,b=semantic(initial),semantic(final)
    bad=sorted(k for k in a["edges"].keys()|b["edges"].keys() if a["edges"].get(k)!=b["edges"].get(k))
    ma,mb=set(a["movements"]),set(b["movements"])
    need(not bad and ma==mb,"PlainXML roundtrip semantic mismatch: edges="+str(bad[:15])+" removed/added movements="+str((len(ma-mb),len(mb-ma))))
    # Netconvert may shift projected offset; compare relative coordinates and
    # ensure geographic reference remains available in final network.
    loc=final["root"].find("location").attrib
    orig=initial["root"].find("location").attrib
    need(loc.get("projParameter") not in (None,"","!","-"),"native georeference lost during PlainXML roundtrip")
    # Projected positions must retain the same geographic reference.
    from pyproj import CRS, Transformer
    try:
        crs=CRS.from_user_input(loc["projParameter"]); prev=CRS.from_user_input(orig["projParameter"])
        need(crs==prev,"projection changed during PlainXML roundtrip")
        off=lambda d:tuple(map(float,d["netOffset"].split(",")))
        ox,oy=off(orig);nx,ny=off(loc)
        oldj={j.get("id"):j for j in initial["root"].findall("junction") if not j.get("id","").startswith(":")}
        newj={j.get("id"):j for j in final["root"].findall("junction") if not j.get("id","").startswith(":")}
        need(set(oldj)==set(newj),"junction IDs changed in roundtrip")
        errors=[]
        for jid,j in oldj.items():
            k=newj[jid]
            errors.append(math.hypot((float(j.get("x"))-ox)-(float(k.get("x"))-nx),
                                     (float(j.get("y"))-oy)-(float(k.get("y"))-ny)))
        need(not errors or max(errors)<=.5,"junction geographic positions changed by >0.5m")
    except (KeyError,TypeError) as exc:raise ValueError("native location metadata incomplete") from exc
    return {"normal_edges":len(b["edges"]),"lane_movements":len(mb),"projection":loc,
            "scope":"exact normal edge and per-class lane movement equivalence"}

def graphs(n):
    gs={c:collections.defaultdict(set) for c in CLASSES}
    for eid,e in n["normal"].items():
        for c in CLASSES:
            if any(permitted(l.attrib,c) for l in e.findall("lane")):gs[c][eid]
    for row in n["connections"]:
        for c in classes_for_connection(n,row):
            a,b=row.get("from"),row.get("to");gs[c][a].add(b)
    return gs


class LaneAccess:
    """Lane-level class access and route continuation on the pinned network."""
    def __init__(self,n):
        self.net=n;self._lanes={};self._edge_lanes={};self._changes={}
        for eid,e in n["normal"].items():
            rows={}
            for lane in e.findall("lane"):
                index=int(lane.get("index","0"));lid=lane.get("id");rows[index]=lid
                self._lanes[lid]=frozenset(c for c in CLASSES if permitted(lane.attrib,c))
                for delta,field in ((-1,"changeRight"),(1,"changeLeft")):
                    if field in lane.attrib:
                        self._changes[eid,index,delta]=frozenset(lane.get(field).split())
            self._edge_lanes[eid]=rows
        self._pairs=collections.defaultdict(list)
        for row in n["connections"]:self._pairs[(row.get("from"),row.get("to"))].append(row)
        self._moves={}

    def lane_classes(self,lane_id):
        return self._lanes.get(lane_id,frozenset())

    def _moves_for(self,source,target):
        key=(source,target)
        if key not in self._moves:
            self._moves[key]=tuple((int(c.get("fromLane")),int(c.get("toLane")),frozenset(classes_for_connection(self.net,c))) for c in self._pairs.get(key,()))
        return self._moves[key]

    def valid_movement(self,source_edge,target_edge,vehicle_class):
        """Class-admitted source lane indices for one consecutive edge pair."""
        return sorted({fl for fl,_tl,classes in self._moves_for(source_edge,target_edge) if vehicle_class in classes})

    def valid_movements(self,source_edge,target_edge,vehicle_class):
        return [{"from_lane":fl,"to_lane":tl} for fl,tl,classes in self._moves_for(source_edge,target_edge) if vehicle_class in classes]

    def _reachable_lanes(self,edge,seeds,vehicle_class):
        if not seeds:return set()
        allowed=sorted(index for index,lid in self._edge_lanes.get(edge,{}).items() if vehicle_class in self._lanes[lid])
        reach=set(allowed).intersection(seeds)
        pending=list(reach)
        while pending:
            source=pending.pop()
            for delta in (-1,1):
                target=source+delta
                if target in reach or target not in allowed:continue
                classes=self._changes.get((edge,source,delta))
                if classes is not None and "all" not in classes and vehicle_class not in classes:continue
                reach.add(target);pending.append(target)
        return reach

    def initial_lanes(self,edge,vehicle_class):
        return self._reachable_lanes(edge,{i for i,lid in self._edge_lanes.get(edge,{}).items() if vehicle_class in self._lanes[lid]},vehicle_class)

    def route_status(self,edges,vehicle_class):
        if not edges or edges[0] not in self._edge_lanes:
            return {"valid":False,"reason":"start edge unavailable","edge":edges[0] if edges else None,"class":vehicle_class}
        reach=self.initial_lanes(edges[0],vehicle_class)
        if not reach:
            return {"valid":False,"reason":"no class-admitted start lane","edge":edges[0],"class":vehicle_class}
        for source,target in zip(edges,edges[1:]):
            if target not in self._edge_lanes:
                return {"valid":False,"reason":"edge unavailable","edge":target,"class":vehicle_class}
            moves=self._moves_for(source,target)
            arrivals={tl for fl,tl,classes in moves if fl in reach and vehicle_class in classes}
            if not arrivals:
                return {"valid":False,"reason":"infeasible lane transition","source_edge":source,"target_edge":target,
                        "class":vehicle_class,"reachable_source_lanes":sorted(reach),
                        "valid_movement_source_lanes":self.valid_movement(source,target,vehicle_class),
                        "connections":[{"from_lane":fl,"to_lane":tl,"allows_class":vehicle_class in classes} for fl,tl,classes in moves]}
            allowed={index for index,lid in self._edge_lanes[target].items() if vehicle_class in self._lanes[lid]}
            reach=self._reachable_lanes(target,arrivals&allowed,vehicle_class)
            if not reach:
                return {"valid":False,"reason":"no reachable class-admitted target lane","source_edge":source,"target_edge":target,
                        "class":vehicle_class,"arrival_lanes":sorted(arrivals),"target_allowed_lanes":sorted(allowed)}
        return {"valid":True,"class":vehicle_class,"edges":len(edges),"final_reachable_lanes":sorted(reach)}

    def route_feasible(self,edges,vehicle_class):
        return self.route_status(edges,vehicle_class)["valid"]

def native_direction(eid,e,way_nodes):
    a,b=e.get("from"),e.get("to")
    # Explicit staged endpoint order outranks an importer's reverse-ID convention.
    if a!=b and way_nodes.count(a)==1 and way_nodes.count(b)==1:
        return "forward" if way_nodes.index(a)<way_nodes.index(b) else "backward"
    return "backward" if eid.startswith("-") else "forward"

def lane_static_intent(w,e,d,lane,cls):
    # Lane index is unambiguous only when source list length matches the
    # native motor carriageway. Auxiliary-only lanes are not candidates.
    road_lanes=e.findall("lane")
    return explicit_static_lane_intent(w["tags"],cls,d,int(lane.get("index","0")),len(road_lanes))

def coincident_approaches(prep):
    sel=prep["selected"]; staged=prep["nodes"]
    # netconvert coalesces coincident ends of duplicate directed ways.
    # Accept the alias only with an identical approach and grade witness.
    aliases={}
    approaches={}
    for wid,nodes in prep["way_nodes"].items():
        if len(nodes)<3 or wid not in sel or sel[wid]["directions"]!=["forward"]:continue
        end=nodes[-1];row=staged[end]
        if not row.get("modeled_lon_lat"):continue
        key=(tuple(nodes[:-1]),tuple(row["modeled_lon_lat"]),tuple(row["layers"]),row["z_model_m"])
        other=approaches.setdefault(key,end)
        if other!=end:
            aliases.setdefault(other,set()).add(end)
            aliases.setdefault(end,set()).add(other)
    return aliases

def check_topology(n,data,prep):
    sel=prep["selected"]; staged=prep["nodes"]; dirs={}
    aliases=coincident_approaches(prep)
    missing_source=[]; denied=[]; direction=[]; topology=[]
    for eid,e in n["normal"].items():
        ids=[i for i in n["ids"][eid] if i in sel]
        if not ids:missing_source.append(eid);continue
        # Import does not join unrelated edges. Every normal edge must retain
        # source provenance even if a way was split into multiple native edges.
        if len(ids)==1:
            wid=ids[0]; w=sel[wid]; tags=w["tags"]
            d=native_direction(eid,e,prep["way_nodes"][wid]); dirs[eid]=d
            if d not in w["directions"]:direction.append([eid,wid,d])
            for c in CLASSES:
                for lane in e.findall("lane"):
                    value=lane_static_intent(w,e,d,lane,c)
                    if value in DENIED and permitted(lane.attrib,c):
                        denied.append([eid,wid,c]);break
        for endpoint in ("from","to"):
            node=e.get(endpoint)
            if node not in staged or not set(staged[node]["ways"])&set(ids):
                if any(set(ids)&set(staged[a]["ways"]) for a in aliases.get(node,())):continue
                topology.append([eid,endpoint,node,ids])
    for c in n["connections"]:
        a,b=n["normal"][c.get("from")],n["normal"][c.get("to")]
        if a.get("to")!=b.get("from"):topology.append([a.get("id"),b.get("id"),"different junction"])
    required=set(prep["structure"].get("ring_candidates",[])+prep["structure"].get("flyover_candidates",[])+prep["structure"].get("ramp_candidates",[]))
    required.update(w for ids in data["coverage"].values() for w in ids)
    # Some source ways are inaccessible to modeled vehicles. Named-corridor
    # coverage is checked by group; all central structural ways must map.
    missing_structure=sorted(set(prep["structure"].get("ring_candidates",[])+prep["structure"].get("flyover_candidates",[])+prep["structure"].get("ramp_candidates",[]))-n["byway"].keys())
    coverage={name:sorted({e for wid in ids for e in n["byway"].get(wid,[])}) for name,ids in data["coverage"].items()}
    report={"normal_edges":len(n["normal"]),"native_lanes":len(n["lanes"]),"native_connections":len(n["connections"]),
            "unmapped_native_edges":missing_source,"direction_conflicts":direction,"static_access_conflicts":denied,
            "topology_conflicts":topology,"missing_structure_ways":missing_structure,
            "named_native_edges":{k:len(v) for k,v in coverage.items()},
            "selected_not_imported":sorted(set(sel)-n["byway"].keys()),
            "coincident_approach_aliases":{k:sorted(v) for k,v in aliases.items()},
            "source_grade_decisions":len(prep["grade_decisions"])}
    return report

def restriction_check(n,prep,gs):
    rows=[]; violations=[]
    for row in prep["restriction_ledger"]:
        tags=row["tags"]; rid=row["id"]; typ=tags.get("restriction","")
        if row["status"]!="IMPORTED":
            rows.append({"id":rid,"status":row["status"],"detail":"no invented connection; requires source review"});continue
        if not typ.startswith(("no_","only_")):
            rows.append({"id":rid,"status":"DYNAMIC_OR_CLASS_SPECIFIC_REVIEW","tags":tags});continue
        ms=row["staged_members"]
        fw={m["ref"] for m in ms if m["role"]=="from" and m["type"]=="w"}
        tw={m["ref"] for m in ms if m["role"]=="to" and m["type"]=="w"}
        vn=[m["ref"] for m in ms if m["role"]=="via" and m["type"]=="n"]
        vw=[m["ref"] for m in ms if m["role"]=="via" and m["type"]=="w"]
        excepts={x.strip() for x in tags.get("except","").replace(",",";").split(";")}
        skip={"passenger":{"motorcar","motor_vehicle","vehicle"},"motorcycle":{"motorcycle","motor_vehicle","vehicle"},
              "bus":{"bus","psv","motor_vehicle","vehicle"},"truck":{"hgv","goods","motor_vehicle","vehicle"}}
        considered=[c for c in CLASSES if not excepts&skip[c]]
        incoming={e for w in fw for e in n["byway"].get(w,[])}
        outgoing={e for w in tw for e in n["byway"].get(w,[])}
        bad=[]; pairs=0
        if len(vn)==1 and not vw:
            node=vn[0]; incoming={e for e in incoming if n["normal"][e].get("to")==node}
            outgoing={e for e in outgoing if n["normal"][e].get("from")==node}
            if not incoming or not outgoing:
                rows.append({"id":rid,"status":"NO_NATIVE_ENDPOINT_REVIEW","from":sorted(incoming),"to":sorted(outgoing)});continue
            for cls in considered:
                for a in incoming:
                    for b in gs[cls].get(a,()):
                        pairs+=1
                        target=b in outgoing
                        # Same-way U-turn does not prohibit forward continuation.
                        if target and set(n["ids"][a])&set(n["ids"][b]) and fw&tw:
                            if typ.endswith("u_turn"):
                                target=a.startswith("-")!=b.startswith("-")
                            elif typ.endswith("straight_on"):
                                target=a.startswith("-")==b.startswith("-")
                        if (typ.startswith("no_") and target) or (typ.startswith("only_") and not target):
                            bad.append([cls,a,b])
        elif vw and not vn:
            # Check prohibited via-way sequences against actual class-specific
            # movement graph. A path must traverse the ordered source via ways.
            if typ.startswith("only_"):
                rows.append({"id":rid,"status":"ONLY_VIA_WAY_POLICY_REVIEW","tags":tags});continue
            for cls in considered:
                g=gs[cls]
                q=collections.deque((a,0,[a]) for a in sorted(incoming))
                seen=set()
                while q:
                    a,i,route=q.popleft()
                    if (a,i) in seen:continue
                    seen.add((a,i))
                    for b in sorted(g.get(a,())):
                        wids=set(n["ids"][b])
                        if i==len(vw) and b in outgoing:
                            bad.append([cls,*route,b]);continue
                        if i and vw[i-1] in wids:q.append((b,i,route+[b]))
                        if i<len(vw) and vw[i] in wids:q.append((b,i+1,route+[b]))
                pairs+=len(seen)
        else:
            rows.append({"id":rid,"status":"COMPLEX_RELATION_REVIEW","tags":tags});continue
        rows.append({"id":rid,"status":"VIOLATION" if bad else "NO_PROHIBITED_NATIVE_MOVEMENT_FOUND",
                     "checked_movements_or_states":pairs,"violations":bad[:20]})
        violations+= [{"id":rid,"movement":v} for v in bad[:20]]
    dynamic=[]
    for wid,w in prep["selected"].items():
        tags={k:v for k,v in w["tags"].items() if ":conditional" in k or k.startswith(("maxheight","maxweight","maxwidth","maxlength","maxaxleload"))}
        if tags:dynamic.append({"way":wid,"tags":tags,"state":"MODEL_POLICY_REVIEW_NOT_BLANKET_DENY"})
    return {"relations":rows,"violations":violations,"dynamic_and_dimension_rules":dynamic,
            "scope":"static unqualified no/only turns tested; temporal, class-specific, complex or dimension rules explicitly deferred; no full policy claim"}


def via_way_policy(n,prep):
    """Static no-via-way restrictions require route history, not a global turn ban.
    Export native edge membership for every relation and vClass; no duplicated road.
    """
    rules=[]
    for row in prep["restriction_ledger"]:
        if row["status"]!="IMPORTED":continue
        tags=row["tags"];typ=tags.get("restriction","")
        ms=row["staged_members"]
        vias=[m["ref"] for m in ms if m["role"]=="via" and m["type"]=="w"]
        if not vias or any(m["role"]=="via" and m["type"]!="w" for m in ms):continue
        if not typ.startswith("no_"):continue
        fw={m["ref"] for m in ms if m["role"]=="from" and m["type"]=="w"}
        tw={m["ref"] for m in ms if m["role"]=="to" and m["type"]=="w"}
        exceptions={x.strip() for x in tags.get("except","").replace(",",";").split(";")}
        classes=[cls for cls in CLASSES if not exceptions&EXCEPT[cls]]
        start=sorted({e for w in fw for e in n["byway"].get(w,[])})
        middle=[sorted(n["byway"].get(w,[])) for w in vias]
        end=sorted({e for w in tw for e in n["byway"].get(w,[])})
        if not start or not end or not all(middle):continue
        rules.append({"id":row["id"],"type":typ,"classes":classes,"from_edges":start,
                      "via_edge_groups":middle,"to_edges":end,"source_via_ways":vias})
    return {"schema_version":1,"rules":rules,"scope":"route-history no-via-way constraints; check complete route before dispatch or reroute"}

def route_policy_violations(policy,cls,path):
    """Match a contiguous from -> ordered via groups -> to sequence.
    Each via way may span multiple native edges; entry without the from-edge
    is not the forbidden maneuver. Keep overlapping prefix states.
    """
    result=[]
    for rule in policy["rules"]:
        if cls not in rule["classes"]:continue
        starts=set(rule["from_edges"]);via=[set(v) for v in rule["via_edge_groups"]];ends=set(rule["to_edges"])
        active=set()
        for idx,e in enumerate(path):
            advanced=set()
            for start,i in active:
                if i==len(via) and e in ends:
                    result.append({"id":rule["id"],"start_index":start,"end_index":idx,"edges":path[start:idx+1]})
                if i>0 and e in via[i-1]:advanced.add((start,i))
                if i<len(via) and e in via[i]:advanced.add((start,i+1))
            if e in starts:advanced.add((idx,0))
            active=advanced
    return result

def require_legal_route(policy,cls,path):
    violations=route_policy_violations(policy,cls,path)
    need(not violations,"route-history restriction violated: "+str(violations[:4]))

def audit_route_policy(policy,report):
    """Prove the actual native violation witnesses are rejected by the route
    admission layer. The local graph is deliberately not claimed restriction-free.
    """
    rules={r["id"]:r for r in policy["rules"]};native=[];guarded=[]
    for row in report["violations"]:
        rid=row["id"];cls,*path=row["movement"]
        if rid not in rules:
            native.append(row);continue
        hits=route_policy_violations(policy,cls,path)
        need(any(h["id"]==rid for h in hits),"via-way guard failed negative witness "+rid)
        # Removing the triggering from-edge should not trigger THIS relation.
        need(not any(h["id"]==rid for h in route_policy_violations(policy,cls,path[1:])),
             "via-way guard rejected non-triggering suffix "+rid)
        guarded.append(row)
    return {"native_local_violations":native,"route_history_witnesses":guarded,
            "guarded_relation_count":len({r["id"] for r in guarded}),
            "guarded_witness_count":len(guarded),"route_policy_rules":len(rules),
            "scope":"native local restrictions + route admission for no-via-way; raw SUMO routing alone is not history-aware"}

def reverse_graph(g):
    rev={a:set() for a in g}
    for a,bs in g.items():
        for b in bs:rev.setdefault(b,set()).add(a)
    return rev

def bfs(g,start,goal,max_depth=40,forbid=()):
    blocked=set(forbid);q=collections.deque([(start,[start])]);seen={start}|blocked
    while q:
        a,path=q.popleft()
        if len(path)>1 and goal(a):return path
        if len(path)>=max_depth:continue
        for b in sorted(g.get(a,())):
            if b not in seen:seen.add(b);q.append((b,path+[b]))
    return None

def role_edges(n,structure,prep):
    role={k:{e for w in structure.get(k+"_candidates",[]) for e in n["byway"].get(w,[])} for k in ("ring","flyover","ramp")}
    role["ground"]={e for e,ids in n["ids"].items() if any(w in prep["selected"] and prep["selected"][w]["structure"]["layer"]==0 and not prep["selected"][w]["structure"]["ramp_candidate"] for w in ids)}
    return role

def structure_routes(n,prep,gs):
    roles=role_edges(n,prep["structure"],prep)
    if not prep["structure"]:return {"roles":{},"routes":[],"missing":[]}
    ring,fly,ramps,ground=(roles[k] for k in ("ring","flyover","ramp","ground"))
    routes=[]; missing=[]; evidence={}
    # Test actual directed ring continuity, not merely tag counts.
    g=gs["passenger"]; ring_graph={a:set(g.get(a,()))&ring for a in ring}
    cycle=None
    for a in sorted(ring):
        for b in sorted(ring_graph[a]):
            tail=bfs(ring_graph,b,lambda x:x==a,max_depth=len(ring)+1)
            if tail:cycle=[a,*tail];break
        if cycle:break
    if not cycle:missing.append("passenger directed ring cycle")
    evidence["ring_cycle"]=cycle
    if cycle and len(cycle)>2:routes.append({"class":"passenger","role":"ring_loop","edges":cycle[:-1]})
    # For every ramp way classify actual approach/exit roles; at least one
    # ground->ring and one ring->ground must exist for the M01 challenge.
    transitions={}
    rev=reverse_graph(g)
    reverse_role_graphs={k:{e:set(rev.get(e,()))&(ramps|v) for e in ramps} for k,v in (("ground",ground),("ring",ring),("flyover",fly))}
    forward_role_graphs={k:{e:set(g.get(e,()))&(ramps|v) for e in ramps} for k,v in (("ground",ground),("ring",ring),("flyover",fly))}
    for wid in prep["structure"]["ramp_candidates"]:
        candidates=sorted(set(n["byway"].get(wid,()))&ramps); options=[]
        for e in candidates:
            for a_name,a_set in (("ground",ground),("ring",ring),("flyover",fly)):
                rgraph=reverse_role_graphs[a_name]
                a=bfs(rgraph,e,lambda x:x in a_set,32)
                if not a:continue
                for b_name,b_set in (("ground",ground),("ring",ring),("flyover",fly)):
                    fgraph=forward_role_graphs[b_name]
                    b=bfs(fgraph,e,lambda x:x in b_set,32,forbid=a[1:])
                    if b and all(x in ramps for x in a[1:-1]+b[1:-1]):
                        path=list(reversed(a))+b[1:]
                        options.append({"from":a_name,"to":b_name,"path":path})
        transitions[wid]=options
    # B1's nine _link candidates are not an exhaustive deck-ramp inventory.
    # Infer approach roles from actual native topology AND native height, not
    # the highway suffix. Search locally from a ring edge to a ground edge.
    heights={}
    for eid,edge in n["normal"].items():
        lane=edge.find("lane")
        if lane is None:continue
        pts=shape(lane.get("shape",""))
        if pts:heights[eid]=pts
    # Derive the local focus from the ring itself, avoiding another CRS transform.
    ring_pts=[p for e in ring for p in heights.get(e,[])]
    cx=sum(p[0] for p in ring_pts)/len(ring_pts) if ring_pts else 0.
    cy=sum(p[1] for p in ring_pts)/len(ring_pts) if ring_pts else 0.
    local={e for e,pts in heights.items() if any(math.hypot(p[0]-cx,p[1]-cy)<=500 for p in pts)}
    at_grade={e for e in ground&local if max(abs(p[2]) for p in heights[e])<=1.5}
    def deck_path(graph,reverse=False):
        # A real approach is a connected route from the ring to low ground,
        # with a net change in elevation. It may have primary/secondary tags.
        q=collections.deque((e,[e]) for e in sorted(ring&graph.keys()))
        seen=set(ring)
        while q:
            edge,path=q.popleft()
            if len(path)>32:continue
            for nxt in sorted(graph.get(edge,())):
                if nxt in seen or nxt in fly or nxt not in local:continue
                seen.add(nxt);candidate=path+[nxt]
                if nxt in at_grade:
                    ordered=list(reversed(candidate)) if reverse else candidate
                    z0=heights[ordered[0]][0][2];z1=heights[ordered[-1]][-1][2]
                    if (z1-z0>=3.6 if reverse else z0-z1>=3.6):
                        return ordered
                    continue
                q.append((nxt,candidate))
        return None
    approaches={}
    for a,b,graph,revflag in (("ground","ring",rev,True),("ring","ground",g,False)):
        path=deck_path(graph,revflag)
        if not path:missing.append(a+" -> "+b+" elevation-connected approach")
        else:
            approaches[a+"_to_"+b]={"path":path,"source_ways":sorted({w for e in path[1:-1] for w in n["ids"][e]}),
                "source_link_candidates":sorted(set(path)&ramps),"start_z_m":heights[path[0]][0][2],"end_z_m":heights[path[-1]][-1][2]}
            routes.append({"class":"passenger","role":a+"_to_"+b,"edges":path})
    evidence["elevation_approaches"]=approaches
    evidence["ramp_transitions"]=transitions
    # Exercise representative source-backed through paths for each class and
    # structure. A class not permitted on a structure is not forced onto it.
    def through(g,targets):
        rev=reverse_graph(g)
        for a in sorted(targets&g.keys()):
            prev=bfs(rev,a,lambda x:x not in targets,25)
            nxt=bfs(g,a,lambda x:x not in targets,25,forbid=(prev or [])[1:])
            if prev and nxt:return list(reversed(prev))+nxt[1:]
            if nxt:return nxt
            if prev:return list(reversed(prev))
        return None
    for role in ("ring","flyover"):
        for cls in CLASSES:
            legal=roles[role]&gs[cls].keys()
            if not legal:
                if cls=="passenger":missing.append("passenger "+role)
                continue
            r=through(gs[cls],roles[role])
            if r:routes.append({"class":cls,"role":role,"edges":r})
            elif cls=="passenger":missing.append("passenger route "+role)
    # Both source flyover ways must participate in directed connected routes.
    for wid in prep["structure"]["flyover_candidates"]:
        r=through(g,set(n["byway"].get(wid,[])))
        if r:routes.append({"class":"passenger","role":"flyover_way_"+wid,"edges":r})
        else:missing.append("unroutable flyover way "+wid)
    tls={c.get("from") for c in n["connections"] if c.get("tl")}
    for cls in CLASSES:
        graph=gs[cls]
        # Prefer an actually controlled ground movement, not just a TLS edge.
        controlled=sorted((c.get("from"),c.get("to")) for c in n["connections"]
                          if c.get("tl") and c.get("from") in ground and c.get("to") in ground
                          and cls in classes_for_connection(n,c))
        r=list(controlled[0]) if controlled else None
        if not r:
            r=next(([a,b] for a in sorted(ground&graph.keys()) for b in sorted(graph[a]&ground)),None)
        if r:routes.append({"class":cls,"role":"ground_tls" if controlled else "ground","edges":r})
        else:missing.append("ground "+cls)
    evidence["roles"]={k:len(v) for k,v in roles.items()}
    evidence["routes"]=routes;evidence["missing"]=missing
    return evidence

def portal_routes(n,data,gs):
    portal=set(e for w in data["portal_way_candidates"] for e in n["byway"].get(w,[]))
    g=gs["passenger"]; allowed=portal&g.keys(); pairs=[]
    # Find real directed paths between distinct source portals. No demand from
    # arbitrary nearest-road snapping, nor requirement that every portal reach every other.
    for start in sorted(allowed):
        targets={e for e in allowed if set(n["ids"][e]).isdisjoint(n["ids"][start])}
        path=bfs(g,start,lambda e:e in targets,150)
        if path and len(path)>=3:pairs.append(path)
        if len(pairs)>=4:break
    return {"native_portal_edges":len(portal),"passenger_portal_edges":len(allowed),"sample_paths":pairs}

def crossing(a,b,c,d):
    ax,ay,az=a; bx,by,bz=b; cx,cy,cz=c; dx,dy,dz=d
    ux,uy=bx-ax,by-ay; vx,vy=dx-cx,dy-cy; den=ux*vy-uy*vx
    if abs(den)<1e-9:return None
    t=((cx-ax)*vy-(cy-ay)*vx)/den
    s=((cx-ax)*uy-(cy-ay)*ux)/den
    if -1e-8<=t<=1+1e-8 and -1e-8<=s<=1+1e-8:return (ax+t*ux,ay+t*uy,az+t*(bz-az),cz+s*(dz-cz))
    return None

def grade_geometry(n,prep):
    """Check actual lane centerline crossings of distinct structure levels
    around the Huế challenge. No renderer or independent road reconstruction."""
    if not prep["structure"]:return {"scope":"not M01"}
    roles=role_edges(n,prep["structure"],prep)
    high=roles["ring"]|roles["flyover"]
    # Include all native ordinary lane segments in spatial grid, not just named roads.
    bins=collections.defaultdict(list); segments=[]
    for eid,e in n["normal"].items():
        levels={prep["selected"][w]["structure"]["layer"] for w in n["ids"][eid] if w in prep["selected"] and not prep["selected"][w]["structure"]["ramp_candidate"]}
        if len(levels)!=1 or eid in roles["ramp"]:continue
        lv=next(iter(levels))
        # One representative lane per edge; actual lane width/mesh QA in B3.
        lane=e.find("lane")
        if lane is None:continue
        pts=shape(lane.get("shape",""))
        for a,b in zip(pts,pts[1:]):
            idx=len(segments);segments.append((eid,lv,a,b))
            for i in range(math.floor(min(a[0],b[0])/30),math.floor(max(a[0],b[0])/30)+1):
                for j in range(math.floor(min(a[1],b[1])/30),math.floor(max(a[1],b[1])/30)+1):bins[(i,j)].append(idx)
    hits=[]; bad=[]; tested=set()
    for i,(eid,lv,a,b) in enumerate(segments):
        if eid not in high:continue
        others=set()
        for x in range(math.floor(min(a[0],b[0])/30),math.floor(max(a[0],b[0])/30)+1):
            for y in range(math.floor(min(a[1],b[1])/30),math.floor(max(a[1],b[1])/30)+1):others.update(bins[(x,y)])
        for j in sorted(others):
            if j==i:continue
            key=tuple(sorted((i,j)))
            if key in tested:continue
            tested.add(key)
            fid,other,c,d=segments[j]
            if lv==other or eid==fid:continue
            ea,eb=n["normal"][eid],n["normal"][fid]
            if {ea.get("from"),ea.get("to")}&{eb.get("from"),eb.get("to")}:continue
            hit=crossing(a,b,c,d)
            if hit:
                x,y,z,t=hit; gap=(z-t)*(1 if lv>other else -1)
                row={"edges":[eid,fid],"layers":[lv,other],"xy":[round(x,3),round(y,3)],"clearance_m":round(gap,3)}
                hits.append(row)
                # Tallest modeled road vehicle = bus/truck ~3.3 m; 0.3 m
                # allowance for model deck. This is not a legal clearance claim.
                if gap<3.6:bad.append(row)
    return {"crossings":len(hits),"min_clearance_m":min((r["clearance_m"] for r in hits),default=None),
            "violations":bad,"samples":hits,"scope":"native centerline crossings around central structures; B3 mesh clearance separate"}

def geometry_export(n,prep,data):
    lanes=[]; junctions=[]; connections=[]
    for eid,e in n["edges"].items():
        for l in e.findall("lane"):
            pts=shape(l.get("shape",""));need(len(pts)>=2,"missing native lane shape "+l.get("id",""))
            width=float(l.get("width","3.2"));length=float(l.get("length","0"))
            need(width>0 and length>0,"nonpositive native lane dimension")
            lanes.append({"id":l.get("id"),"edge":eid,"index":int(l.get("index","0")),"shape_xyz_m":pts,
                          "length_m":length,"width_m":width,"internal":eid.startswith(":"),
                          "source_way_ids":n["ids"].get(eid,[]),"allow":l.get("allow"),"disallow":l.get("disallow")})
    for j in n["root"].findall("junction"):
        junctions.append({"id":j.get("id"),"type":j.get("type"),"xyz_m":[float(j.get(k,"0")) for k in ("x","y","z")],
                          "shape_xyz_m":shape(j.get("shape","")),"inc_lanes":j.get("incLanes","").split(),
                          "int_lanes":j.get("intLanes","").split()})
    for c in n["root"].findall("connection"):connections.append(dict(c.attrib))
    return {"schema_version":1,"map_key":data["map_key"],"native_location":dict(n["root"].find("location").attrib),
            "vertical_reference":prep["height_policy"]["datum"],"lanes":lanes,"junctions":junctions,
            "connections":connections,"tls_programs":[ET.tostring(e,encoding="unicode") for e in n["root"].findall("tlLogic")],
            "scope":"authoritative native lane/connector/junction geometry; no scene mesh"}

def mapping(n,data,prep):
    byedge=collections.defaultdict(list)
    for e in data["edges"]:byedge[(e["source_way"],e["direction"])].append(e["id"])
    rows={}
    for eid,ids in n["ids"].items():
        e=n["normal"][eid]
        candidates=sorted({x for w in ids if w in prep["way_nodes"] for x in byedge[(w,native_direction(eid,e,prep["way_nodes"][w]))]})
        rows[eid]={"source_way_ids":ids,"canonical_directed_candidates":candidates,
                   "native_lane_ids":[l.get("id") for l in n["normal"][eid].findall("lane")],
                   "state":"SOURCE_AND_DIRECTION_CANDIDATES_NOT_FINAL_SEGMENT_REMAP"}
    return {"native_edges":rows,"source_way_to_native_edges":n["byway"],"scope":"one-to-many mapping; demand/catalog remap B4/B5"}

def write_routes(path,routes):
    r=ET.Element("routes")
    dims={"passenger":("4.5","1.8","1.5"),"motorcycle":("2.1",".8","1.35"),"bus":("10","2.5","3.2"),"truck":("8.5","2.5","3.3")}
    for c,(l,w,h) in dims.items():
        ET.SubElement(r,"vType",id=c,vClass=c,length=l,width=w,height=h,sigma="0",speedFactor="1")
    inventory={}
    for i,row in enumerate(routes):
        name=f"probe-{i:03d}"; el=ET.SubElement(r,"vehicle",id=name,type=row["class"],depart=str(i*3),departLane="best",departSpeed="0")
        ET.SubElement(el,"route",edges=" ".join(row["edges"]));inventory[name]=row
    ET.ElementTree(r).write(path,encoding="utf-8",xml_declaration=True)
    return inventory

def verify_smoke(trip_path,summary_path,inventory):
    root=ET.parse(trip_path).getroot()
    rows={t.get("id"):t for t in root.findall("tripinfo")}
    missing=sorted(set(inventory)-rows.keys());bad=[]
    for k in inventory.keys()&rows.keys():
        t=rows[k]
        if float(t.get("arrival","-1"))<0 or float(t.get("routeLength","0"))<=0 or t.get("vaporized","") not in ("","0","false"):bad.append(k)
    summary=ET.parse(summary_path).getroot().findall("step");need(summary,"empty SUMO summary")
    final=summary[-1].attrib
    teleports=max(int(s.get("teleports","0")) for s in (x.attrib for x in summary))
    collisions=max(int(s.get("collisions","0")) for s in (x.attrib for x in summary))
    need(not missing and not bad and not teleports and not collisions,
         "SUMO smoke failed: missing="+str(missing)+" bad="+str(bad)+" teleports="+str(teleports)+" collisions="+str(collisions))
    return {"scheduled":len(inventory),"arrived":len(rows),"teleports":teleports,"collisions":collisions,
            "classes":sorted({r["class"] for r in inventory.values()}),"final_summary":final}


def preview_svg(path,net,prep,map_key="m01"):
    """Static overhead view of final native lanes. It is not a separate mesh."""
    from pyproj import Transformer, CRS
    loc=net["root"].find("location").attrib
    tf=Transformer.from_crs(4326,CRS.from_user_input(loc["projParameter"]),always_xy=True)
    ox,oy=map(float,loc["netOffset"].split(","))
    focus=prep.get("structure",{}).get("focus_lon_lat")
    if focus:
        x,y=tf.transform(*focus);x+=ox;y+=oy
    else:
        a,b,c,d=map(float,loc["convBoundary"].split(","));x,y=(a+c)/2,(b+d)/2
    # 1 km focus view, not a clipping operation on the network.
    size=1000.;left=x-size/2;top=y+size/2;scale=.95
    colors={"ground":"#a0a8af","ring":"#2375b8","flyover":"#ae443b","ramp":"#cf8a22","other":"#7a8690"}
    roles=role_edges(net,prep["structure"],prep) if focus else {k:set() for k in ("ground","ring","flyover","ramp")}
    root=ET.Element("svg",xmlns="http://www.w3.org/2000/svg",width="1100",height="1060",viewBox="0 0 1100 1060")
    ET.SubElement(root,"rect",width="1100",height="1060",fill="white")
    title=ET.SubElement(root,"text",x="35",y="35",fill="#17283b",**{"font-size":"22","font-family":"sans-serif"});title.text=map_key.upper()+" — Native lane preview"
    caption=ET.SubElement(root,"text",x="35",y="62",fill="#536173",**{"font-size":"13","font-family":"sans-serif"});caption.text="SUMO native geometry / relative modeled elevation / top view"
    defs=ET.SubElement(root,"defs");clip=ET.SubElement(defs,"clipPath",id="map");ET.SubElement(clip,"rect",x="35",y="78",width="950",height="950")
    layer_group=ET.SubElement(root,"g",**{"clip-path":"url(#map)"})
    for role in ("ground","other","ramp","ring","flyover"):
        for eid,e in net["normal"].items():
            label=next((k for k in ("flyover","ring","ramp","ground") if eid in roles[k]),"other")
            if label!=role:continue
            for lane in e.findall("lane"):
                pts=shape(lane.get("shape",""))
                if not pts or max(v[0] for v in pts)<left or min(v[0] for v in pts)>left+size or max(v[1] for v in pts)<top-size or min(v[1] for v in pts)>top:continue
                coords=" ".join(f"{35+(a-left)*scale:.2f},{78+(top-b)*scale:.2f}" for a,b,_ in pts)
                ET.SubElement(layer_group,"polyline",points=coords,fill="none",stroke=colors[role],
                              **{"stroke-width":str(max(1.,float(lane.get("width","3.2"))*scale)),"stroke-linejoin":"round","stroke-linecap":"round"})
    for i,role in enumerate(("ground","ring","flyover","ramp")):
        ET.SubElement(root,"rect",x="1001",y=str(95+i*32),width="14",height="14",fill=colors[role])
        text=ET.SubElement(root,"text",x="1021",y=str(107+i*32),**{"font-size":"12","font-family":"sans-serif"});text.text=role
    ET.ElementTree(root).write(path,encoding="utf-8",xml_declaration=True)


# Known SUMO vehicle classes; used only to detect empty intersection. All
# unmodeled lane permissions are otherwise preserved from the importer.
VCLASSES=set("private emergency authority army vip passenger hov taxi bus coach delivery truck trailer tram rail_urban rail rail_electric rail_fast motorcycle moped bicycle pedestrian evehicle ship custom1 custom2 container cable_car subway aircraft wheelchair scooter drone".split())

def permission_mask(attrs):
    return {c for c in VCLASSES if permitted(attrs,c)}

def subtract_permissions(attrs, denied):
    """Keep original non-model vehicle classes. Empty set is disallow=all,
    never allow='' (which may mean unrestricted in some contexts)."""
    attrs=dict(attrs)
    allow=attrs.get("allow")
    if allow is not None and "all" not in allow.split():
        remaining=set(allow.split())-set(denied)
        attrs.pop("allow",None)
        if remaining:attrs["allow"]=" ".join(sorted(remaining))
        else:attrs["disallow"]="all"
    else:
        attrs.pop("allow",None)
        blocked=set(attrs.get("disallow","").split())|set(denied)
        if blocked:attrs["disallow"]="all" if "all" in blocked else " ".join(sorted(blocked))
    return attrs

def set_permissions(el,attrs):
    for k in ("allow","disallow"):el.attrib.pop(k,None)
    for k in ("allow","disallow"):
        if k in attrs:el.set(k,attrs[k])

EXCEPT={"passenger":{"motorcar","motor_vehicle","vehicle"},"motorcycle":{"motorcycle","motor_vehicle","vehicle"},
        "bus":{"bus","psv","motor_vehicle","vehicle"},"truck":{"hgv","motor_vehicle","vehicle"}}

def node_restriction_denials(n,prep):
    """Explicit unconditional node-via no/only movements, including exceptions.
    A via-way relation cannot always be reduced to a local turn; leave its
    route-level validation intact rather than forbidding unrelated traffic.
    """
    masks=collections.defaultdict(set); rows=[]
    for row in prep["restriction_ledger"]:
        if row["status"]!="IMPORTED":continue
        tags=row["tags"];typ=tags.get("restriction","")
        if not typ.startswith(("no_","only_")):continue
        ms=row["staged_members"]
        fw={m["ref"] for m in ms if m["role"]=="from" and m["type"]=="w"}
        tw={m["ref"] for m in ms if m["role"]=="to" and m["type"]=="w"}
        vn=[m["ref"] for m in ms if m["role"]=="via" and m["type"]=="n"]
        vw=[m["ref"] for m in ms if m["role"]=="via" and m["type"]=="w"]
        if len(vn)!=1 or vw:continue
        node=vn[0]
        incoming={e for w in fw for e in n["byway"].get(w,[]) if n["normal"][e].get("to")==node}
        outgoing={e for w in tw for e in n["byway"].get(w,[]) if n["normal"][e].get("from")==node}
        if not incoming or not outgoing:continue
        all_out={e for e,v in n["normal"].items() if v.get("from")==node}
        excepts={x.strip() for x in tags.get("except","").replace(",",";").split(";")}
        considered={k for k in CLASSES if not excepts&EXCEPT[k]}
        affected=[]
        for a in incoming:
            for b in all_out:
                target=b in outgoing
                if target and set(n["ids"][a])&set(n["ids"][b]) and fw&tw:
                    if typ.endswith("u_turn"):target=a.startswith("-")!=b.startswith("-")
                    elif typ.endswith("straight_on"):target=a.startswith("-")==b.startswith("-")
                if (typ.startswith("no_") and target) or (typ.startswith("only_") and not target):
                    masks[a,b].update(considered);affected.append([a,b])
        rows.append({"relation":row["id"],"restricted_classes":sorted(considered),"edge_pairs":affected})
    return masks,rows

def correct_plain(imported,prep,folder):
    """Correct lane permissions BEFORE final connection synthesis.
    Use only native import edge pairs, keep legal original lane movements,
    restore a class to an already-known turn via another eligible lane only
    when the source does not specify lane turn signs. Regenerate TLS on final
    connections. No unbounded access or arbitrary geometric connections.
    """
    folder=Path(folder)
    et=ET.parse(folder/"roads.edg.xml");root=et.getroot()
    plain_edges={e.get("id"):e for e in root.findall("edge")}
    need(set(imported["normal"])<=set(plain_edges),"plain edge inventory differs")
    fixed={};changes=[];uncertain=[];wid_of={}
    for eid,e in imported["normal"].items():
        ids=[w for w in imported["ids"][eid] if w in prep["selected"]]
        need(len(ids)==1,"ambiguous native way provenance "+eid)
        wid=ids[0];wid_of[eid]=wid;w=prep["selected"][wid]
        direction=native_direction(eid,e,prep["way_nodes"][wid])
        pe=plain_edges[eid];pl={l.get("index"):l for l in pe.findall("lane")}
        for lane in e.findall("lane"):
            idx=lane.get("index");attrs=dict(lane.attrib)
            values={cls:lane_static_intent(w,e,direction,lane,cls) for cls in CLASSES}
            denies={cls for cls,val in values.items() if val in DENIED and permitted(attrs,cls)}
            result=subtract_permissions(attrs,denies) if denies else attrs
            fixed[eid,idx]=result
            if denies:
                el=pl.get(idx)
                if el is None:el=ET.SubElement(pe,"lane",index=idx)
                set_permissions(el,result)
                changes.append({"edge":eid,"lane":idx,"source_way":wid,"direction":direction,
                                "denied":sorted(denies),"tags":w["access_intent"] if "access_intent" in w else w["tags"]})
            if any(":lanes" in key for key in w["tags"]) and any(v is None for v in values.values()):
                uncertain.append({"edge":eid,"lane":idx,"source_way":wid,"reason":"LANE_TAGS_RETAINED_IMPORTER_WHERE_NOT_UNAMBIGUOUS"})
    et.write(folder/"corrected.edg.xml",encoding="utf-8",xml_declaration=True)
    restrictions,relation_rows=node_restriction_denials(imported,prep)
    # Start with imported lane-level connection intent. Use its native
    # attributes but never reuse stale signal link indices or internal IDs.
    bypair=collections.defaultdict(list)
    for row in imported["connections"]:
        a,b=row.get("from"),row.get("to")
        bypair[a,b].append(row)
    con=ET.Element("connections");planned={};pair_expected={}
    dropped=0;added=0;missing=[]
    out_from=collections.defaultdict(set)
    for a,b in bypair:out_from[a].add(b)
    for (a,b),rows in sorted(bypair.items()):
        if imported["normal"][a].get("to")!=imported["normal"][b].get("from"):
            dropped+=len(rows);continue
        deny=restrictions.get((a,b),set())
        old=set().union(*(classes_for_connection(imported,r) for r in rows))
        a_lanes=[l.get("index") for l in imported["normal"][a].findall("lane")]
        b_lanes=[l.get("index") for l in imported["normal"][b].findall("lane")]
        possible={cls for cls in CLASSES if any(permitted(fixed[a,i],cls) for i in a_lanes) and any(permitted(fixed[b,j],cls) for j in b_lanes)}
        expected=(old&possible)-deny
        pair_expected[a,b]=expected
        pairs={}
        for row in rows:
            i,j=row.get("fromLane"),row.get("toLane")
            mask=permission_mask(fixed[a,i])&permission_mask(fixed[b,j])&permission_mask(row.attrib)-deny
            mask-=set(CLASSES)-classes_for_connection(imported,row)
            if not mask:dropped+=1;continue
            # Preserve original connection permission semantics, intersected
            # with source restriction and corrected lane permissions.
            pairs[i,j]=pairs.get((i,j),set())|mask
        available=set().union(*pairs.values()) if pairs else set()
        tags=prep["selected"][wid_of[a]]["tags"]
        has_turn_lanes=any(k.startswith("turn:lanes") for k in tags)
        for cls in sorted(expected-available):
            options=[(i,j) for i in a_lanes for j in b_lanes if permitted(fixed[a,i],cls) and permitted(fixed[b,j],cls)]
            if has_turn_lanes:
                original_from={r.get("fromLane") for r in rows}
                options=[(i,j) for i,j in options if i in original_from]
            if not options:
                if has_turn_lanes:
                    # A class whose only source-indicated turning lanes are now
                    # prohibited cannot legally retain that movement.
                    pair_expected[a,b].discard(cls)
                    missing.append([a,b,cls,"REMOVED_SOURCE_TURN_LANES_NOT_COMPATIBLE"])
                else:
                    missing.append([a,b,cls,"NO_COMPATIBLE_LANE_AFTER_ACCESS"])
                continue
            i,j=min(options,key=lambda v:(abs(int(v[0])-int(v[1])),int(v[0]),int(v[1])))
            pairs.setdefault((i,j),set()).add(cls);added+=1
        if not pairs:
            ET.SubElement(con,"delete",{"from":a,"to":b});continue
        for (i,j),mask in sorted(pairs.items()):
            # Specify disallow only for modeled bans when the full imported
            # class mask is unrestricted; otherwise allow exactly the mask.
            attrs={"from":a,"to":b,"fromLane":i,"toLane":j}
            # Avoid emitting hypothetical class names unknown to installed SUMO:
            # derive allowed mask only from actual native explicit class tokens,
            # plus the modeled classes; when no explicit tokens, disallow set.
            explicit=set()
            for v in (fixed[a,i],fixed[b,j],*[r.attrib for r in rows]):
                for key in ("allow","disallow"):explicit.update(v.get(key,"").split())
            if mask==VCLASSES:
                pass
            elif VCLASSES-mask<=set(CLASSES)|explicit:
                attrs["disallow"]=" ".join(sorted(VCLASSES-mask))
            else:
                attrs["allow"]=" ".join(sorted(mask))
            ET.SubElement(con,"connection",attrs);planned[a,b,i,j]=sorted(mask&set(CLASSES))
    # When no outgoing movement is retained, explicitly prohibit all other
    # outgoing pairs at that junction so netconvert cannot invent a turn.
    outgoing=collections.defaultdict(list)
    for eid,e in imported["normal"].items():outgoing[e.get("from")].append(eid)
    for a,e in imported["normal"].items():
        for b in outgoing[e.get("to")]:
            if b not in out_from[a]:
                ET.SubElement(con,"delete",{"from":a,"to":b})
    ET.ElementTree(con).write(folder/"corrected.con.xml",encoding="utf-8",xml_declaration=True)
    plan={"lane_changes":changes,"ambiguous_lane_intent":uncertain,"node_restrictions":relation_rows,
          "connections_removed":dropped,"alternate_lane_movements":added,"unresolved_movement_candidates":missing,
          "expected_class_pairs":[[a,b,sorted(v)] for (a,b),v in sorted(pair_expected.items())],
          "planned_lane_movements":len(planned)}
    model.save(folder/"access_correction.json",plan)
    return plan

def validate_corrected(initial,final,plan):
    """Do not compare intentional access edits to the faulty import as if
    they were a byte-equivalent roundtrip. Verify topology, projected location,
    and preservation of still-legal class-level movement pairs."""
    a,b=initial["normal"],final["normal"]
    need(set(a)==set(b),"corrected compile changed edge inventory")
    changed=[k for k in a if (a[k].get("from"),a[k].get("to"))!=(b[k].get("from"),b[k].get("to"))]
    need(not changed,"corrected compile changed junction endpoints "+str(changed[:10]))
    graphs_final=graphs(final)
    expected={(x,y):set(cs) for x,y,cs in plan["expected_class_pairs"]}
    lost=[];extra=[]
    for (x,y),cs in expected.items():
        for cls in cs:
            if y not in graphs_final[cls].get(x,set()):lost.append([x,y,cls])
    for cls,g in graphs_final.items():
        for x,ys in g.items():
            for y in ys:
                if cls not in expected.get((x,y),set()):extra.append([x,y,cls])
    loc=final["root"].find("location").attrib
    need(loc.get("projParameter")==initial["root"].find("location").get("projParameter"),"corrected native georeference changed")
    return {"normal_edges":len(b),"lane_movements":len(final["connections"]),
            "projection":loc,"corrected_lane_count":len(plan["lane_changes"]),
            "removed_connections":plan["connections_removed"],"alternate_lane_movements":plan["alternate_lane_movements"],
            "still_legal_class_pairs_lost":len(lost),"unexpected_pairs":len(extra),
            "lost_class_pair_detail":lost,"extra_class_pair_detail":extra,
            "scope":"corrected permissions before final compile, original topology and still-legal movement preservation"}


def central_slopes(net,prep,approach_paths=()):
    roles=role_edges(net,prep["structure"],prep)
    ids=roles["ring"]|roles["flyover"]|roles["ramp"]|{e for path in approach_paths for e in path}
    rows=[]
    for eid in sorted(ids):
        for lane in net["normal"][eid].findall("lane"):
            pts=shape(lane.get("shape",""))
            for a,b in zip(pts,pts[1:]):
                dx=math.hypot(b[0]-a[0],b[1]-a[1])
                # Check meaningful vertical steps, not short numerical
                # tessellation segments at native junction boundaries.
                dz=abs(b[2]-a[2])
                if dz>.25 and (dx<1e-6 or dz/dx>.20):
                    rows.append({"edge":eid,"lane":lane.get("id"),"horizontal_m":round(dx,4),"rise_m":round(dz,4)})
    return rows
