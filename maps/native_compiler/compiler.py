"""Source selection, explicit grade-node resolution and SUMO import materialization.
All generated heights are modeled relative heights; no terrain survey is implied.
"""
from __future__ import annotations
from collections import defaultdict, Counter
from pathlib import Path
import heapq, math, re, xml.etree.ElementTree as ET
from maps.canonical import model

CLASSES = ("passenger", "motorcycle", "bus", "truck")
CLASS_KEYS = {"passenger":("motorcar",), "motorcycle":("motorcycle",),
              "bus":("psv","bus"), "truck":("hgv",)}
DENIED = {"no","private"}
DECK = 6.5
GRADE = .10

def need(ok,msg):
    if not ok: raise ValueError(msg)

def access_value(tags,cls,direction=None):
    value=None
    for k in ("access","vehicle","motor_vehicle",*CLASS_KEYS[cls]):
        if k in tags: value=tags[k]
        if direction and k+":"+direction in tags:value=tags[k+":"+direction]
    return value

def static_lane_access(tags,cls,direction,index,road_lanes):
    """OSM lane lists left-to-right in travel direction; SUMO lane index right-to-left.
    Do not infer list assignment when the lane count differs (e.g. added bike lanes).
    Conditional tags are separate time-dependent intent, not static overrides.
    """
    value=None
    for k in ("access","vehicle","motor_vehicle",*CLASS_KEYS[cls]):
        if k in tags:value=tags[k]
        if k+":"+direction in tags:value=tags[k+":"+direction]
        keys=[k+":lanes:"+direction]
        if tags.get("oneway") in ("yes","1","true","-1") or tags.get("junction") in ("roundabout","circular"):
            keys.insert(0,k+":lanes")
        for key in keys:
            if key in tags:
                parts=tags[key].split("|")
                if len(parts)==road_lanes and 0<=index<road_lanes:
                    val=parts[road_lanes-1-index].strip()
                    if val:value=val
    return value

def explicit_static_lane_intent(tags,cls,direction,index,road_lanes):
    keys=("access","vehicle","motor_vehicle",*CLASS_KEYS[cls])
    value=None
    uncertain=False
    for k in keys:
        for key in (k,k+":"+direction):
            if key in tags:value=tags[key];uncertain=False
        lane_keys=[k+":lanes:"+direction]
        if tags.get("oneway") in ("yes","1","true","-1") or tags.get("junction") in ("roundabout","circular"):
            lane_keys.insert(0,k+":lanes")
        for key in lane_keys:
            if key not in tags:continue
            parts=[v.strip() for v in tags[key].split("|")]
            if len(parts)==road_lanes and 0<=index<road_lanes:
                val=parts[road_lanes-1-index]
                if val:value=val;uncertain=False
            elif len(set(parts))==1 and parts[0]:
                value=parts[0];uncertain=False
            elif parts and any(v and v!=value for v in parts):
                uncertain=True
    return None if uncertain else value


def import_coordinates(data,prep):
    """Prevent SUMO OSM reader from collapsing distinct source identities at identical XY.
    Unique deterministic import-only offsets (~1 cm/step); no source rewrite.
    """
    groups=defaultdict(list)
    for nid,row in prep["nodes"].items():
        a=data["nodes"][row["source"]];groups[(a["lon"],a["lat"])].append(nid)
    occupied=set(groups); result={}; adjusted=[]
    for (lon,lat),ids in sorted(groups.items()):
        for i,nid in enumerate(sorted(ids,key=int)):
            point=(lon,lat)
            if i:
                step=1
                while (lon,round(lat+step*1e-7,10)) in occupied:step+=1
                point=(lon,round(lat+step*1e-7,10));occupied.add(point)
                adjusted.append({"node":nid,"source_lon_lat":[lon,lat],"import_lon_lat":list(point),"reason":"KEEP_DISTINCT_SOURCE_NODE_ID"})
            result[nid]=point
    return result,adjusted

def smooth_heights(z,coords,way_nodes,max_grade=.12):
    """Lipschitz envelope on source topology, not on spatially crossing roads.
    If anchors conflict, the central structure clearance gate still must pass.
    """
    graph=defaultdict(dict)
    for refs in way_nodes.values():
        for a,b in zip(refs,refs[1:]):
            if a==b:continue
            cost=math.dist(coords[a],coords[b])*max_grade
            graph[a][b]=min(graph[a].get(b,math.inf),cost);graph[b][a]=graph[a][b]
    lo=shortest(graph,{k:-v for k,v in z.items()})
    hi=shortest(graph,z)
    return {k:(hi[k]-lo[k])/2 for k in z}


def constrain_heights(z,coords,way_nodes,anchors,max_grade=.12):
    """Hold source-backed modeled deck elevations; adjust approaches along topology.
    No XY snapping and no grade constraint across a disconnected crossing.
    """
    graph=defaultdict(dict)
    for refs in way_nodes.values():
        for a,b in zip(refs,refs[1:]):
            if a==b:continue
            cost=math.dist(coords[a],coords[b])*max_grade
            graph[a][b]=min(graph[a].get(b,math.inf),cost);graph[b][a]=graph[a][b]
    if not anchors:return smooth_heights(z,coords,way_nodes,max_grade)
    lower=shortest(graph,{k:-v for k,v in anchors.items()})
    upper=shortest(graph,anchors)
    for k,h in anchors.items():
        need(-lower[k]<=h+1e-7 and upper[k]>=h-1e-7,
             "incompatible modeled deck anchors at source node "+k)
    base=smooth_heights(z,coords,way_nodes,max_grade)
    return {k:max(-lower.get(k,math.inf),min(upper.get(k,math.inf),h)) for k,h in base.items()}

def select_ways(data,structure):
    """Do not remove a public road by length, name or arbitrary retention quota."""
    mandatory=set(structure.get("ring_candidates",[])+structure.get("flyover_candidates",[])+structure.get("ramp_candidates",[]))
    selected={}; ledger={}
    for w in data["ways"]:
        t=w["tags"]; wid=w["id"]
        if not w["directions"] or w["structure"]["layer"] is None:
            reason="UNRESOLVED_DIRECTION_OR_LAYER"
        elif all(access_value(t,c) in DENIED for c in CLASSES) and not any(":conditional" in k or ":lanes" in k or k.endswith((":forward",":backward")) for k in t):
            reason="STATIC_NONPUBLIC_ALL_MODELED_CLASSES"
        else: reason="RETAIN_PUBLIC_OR_UNCERTAIN_ROAD"
        if reason.startswith("RETAIN"): selected[wid]=w
        ledger[wid]=reason
    missing=sorted(mandatory-set(selected))
    need(not missing,"mandatory road excluded: "+str(missing[:20]))
    need(all(set(ids)&selected.keys() for ids in data["coverage"].values()),"named corridor has no eligible way")
    need(selected,"empty selection")
    return selected,ledger

def same_corridor(a,b):
    return any(model.norm(a["tags"].get(k,"")) and model.norm(a["tags"].get(k,""))==model.norm(b["tags"].get(k,""))
               for k in ("name","ref","name:vi"))

def partition_node(inc, node):
    """Return incident way groups, not coordinate-based merging.
    An endpoint continuation can change layer. A through/through crossing cannot.
    A ramp endpoint joins the unambiguous non-ramp layer at its source node.
    """
    levels=defaultdict(list); ramps=[]
    for w in inc:
        if w["structure"]["ramp_candidate"]: ramps.append(w)
        else: levels[w["structure"]["layer"]].append(w)
    if not levels:
        return [list(inc)],"RAMP_CHAIN"
    if len(levels)==1:
        lv=next(iter(levels))
        attached=list(levels[lv]); separated=defaultdict(list)
        for w in ramps:
            if w["structure"]["layer"]==lv or node in (w["nodes"][0],w["nodes"][-1]):
                attached.append(w)
            else:separated[w["structure"]["layer"]].append(w)
        if separated:return [attached,*[separated[k] for k in sorted(separated)]],"SEPARATE_INTERIOR_RAMP_CROSSING"
        return [attached],"SAME_LAYER_OR_UNAMBIGUOUS_RAMP"
    flat=[w for group in levels.values() for w in group]
    ends=lambda w: node in (w["nodes"][0],w["nodes"][-1])
    # A two-way deck can terminate at paired one-way approaches.
    if len(flat)==3 and len(levels)==2 and not ramps and all(ends(w) for w in flat):
        deck=[w for w in flat if w["structure"].get("bridge") not in (None,"no")]
        if len(deck)==1 and set(deck[0]["directions"])=={"forward","backward"}:
            arms=[w for w in flat if w is not deck[0]]
            if (arms[0]["structure"]["layer"]==arms[1]["structure"]["layer"]
                    and all(w["directions"]==["forward"] and same_corridor(deck[0],w) for w in arms)
                    and sum(w["nodes"][0]==node for w in arms)==1):
                return [list(inc)],"DIVIDED_BRIDGE_APPROACH"
    # A shared source node at a normal deck/portal boundary is not a crossing.
    if len(flat)==2 and len(levels)==2 and all(ends(w) for w in flat):
        a,b=flat
        if same_corridor(a,b) or any(w["structure"].get("bridge") not in (None,"no") or w["structure"].get("tunnel") not in (None,"no") for w in flat):
            return [list(inc)],"SOURCE_ENDPOINT_STRUCTURE_CONTINUATION"
    groups={k:list(v) for k,v in levels.items()}
    for w in ramps:
        lv=w["structure"]["layer"]
        if lv in groups and ends(w): groups[lv].append(w)
        else: groups.setdefault(("ramp",lv),[]).append(w)
    return [groups[k] for k in sorted(groups,key=str)],"SEPARATE_CONFLICTING_LAYERS"

def shortest(adj,initial):
    dist={}; q=[]
    for k,v in initial.items(): dist[k]=float(v); heapq.heappush(q,(float(v),k))
    while q:
        d,n=heapq.heappop(q)
        if d!=dist[n]: continue
        for nxt,length in adj.get(n,{}).items():
            v=d+length
            if v<dist.get(nxt,math.inf):
                dist[nxt]=v;heapq.heappush(q,(v,nxt))
    return dist

def prepare(data):
    from pyproj import Transformer
    structure=model.m01_structure_evidence(data) if data["map_key"]=="m01" else {}
    if data["map_key"]=="m01": need(structure.get("ready"),"M01 structure source missing")
    selected,selection=select_ways(data,structure)
    inc=defaultdict(list)
    for w in selected.values():
        for n in set(w["nodes"]): inc[n].append(w)
    next_id=max(map(int,data["nodes"]))+1
    bynode={}; lookup={}; decisions=[]; source_nodes={}
    for n in sorted(inc,key=int):
        groups,reason=partition_node(sorted(inc[n],key=lambda w:int(w["id"])),n)
        # Preserve original ID on ground when the source node has multiple levels.
        groups.sort(key=lambda g:(not any(w["structure"]["layer"]==0 and not w["structure"]["ramp_candidate"] for w in g),min(int(w["id"]) for w in g)))
        ids=[]
        for i,group in enumerate(groups):
            nid=n if i==0 else str(next_id)
            if i: next_id+=1
            ids.append(nid)
            for w in group: lookup[(w["id"],n)]=nid
            ls=sorted({w["structure"]["layer"] for w in group if not w["structure"]["ramp_candidate"]})
            bynode[nid]={"source":n,"ways":[w["id"] for w in group],"layers":ls}
        source_nodes[n]=ids
        if len({w["structure"]["layer"] for w in inc[n]})>1:
            decisions.append({"source_node":n,"native_candidate_nodes":ids,"reason":reason,"groups":[bynode[k] for k in ids]})
    project=Transformer.from_crs(4326,32649,always_xy=True)
    coords={}
    for nid,row in bynode.items():
        p=data["nodes"][row["source"]]; x,y=project.transform(p["lon"],p["lat"])
        coords[nid]=(x,y)
    way_nodes={wid:[lookup[(wid,n)] for n in w["nodes"]] for wid,w in selected.items()}
    # Preserve shared endpoints; smoothly transition ordinary bridge approaches.
    # Every connected non-ramp layer graph uses a common target deck level.
    z={}; layergraphs=defaultdict(lambda:defaultdict(dict)); transitions=defaultdict(dict); rampgraph=defaultdict(dict)
    for nid,row in bynode.items():
        ls=row["layers"]
        if ls:
            z[nid]=min(ls,key=lambda x:(abs(x),x))*DECK
            for lv in ls:
                if len(ls)>1: transitions[lv][nid]=0.
    def add(g,a,b):
        if a==b:return
        length=max(.01,math.dist(coords[a],coords[b]))
        g[a][b]=min(g[a].get(b,math.inf),length);g[b][a]=g[a][b]
    for wid,w in selected.items():
        s=w["structure"];g=rampgraph if s["ramp_candidate"] else layergraphs[s["layer"]]
        for a,b in zip(way_nodes[wid],way_nodes[wid][1:]): add(g,a,b)
    for lv,g in layergraphs.items():
        if lv==0:continue
        target=lv*DECK
        # Dijkstra envelopes around shared transition nodes.
        dist=shortest(g,{n:abs(target-z[n])/GRADE*-1 for n in transitions[lv]})
        # Initial offsets are allowed; edge lengths remain nonnegative.
        for n,d in dist.items():
            if len(bynode[n]["layers"])>1:continue
            z[n]=target+(1 if target>0 else -1)*min(0.,d)*GRADE
    anchors=defaultdict(dict)
    for n in rampgraph:
        if n in z: anchors[round(z[n],6)][n]=0.
    # A ramp chain interpolates by distance to the two nearest distinct anchor heights.
    distances=[(h,shortest(rampgraph,src)) for h,src in sorted(anchors.items())]
    for n in rampgraph:
        if n in z:continue
        near=sorted((d[n],h) for h,d in distances if n in d)
        if len(near)>=2:
            (a,u),(b,v)=near[:2]; z[n]=(u*b+v*a)/(a+b) if a+b else u
        elif near:z[n]=near[0][1]
        else:
            ls=[selected[w]["structure"]["layer"] for w in bynode[n]["ways"]]
            z[n]=min(ls,key=abs)*DECK
    for n,row in bynode.items():
        if n not in z:
            z[n]=min((selected[w]["structure"]["layer"] for w in row["ways"]),key=abs)*DECK
    # The central ring and flyover are distinct source-backed decks. A free
    # smoothing envelope must not collapse their heights into a common plane.
    fixed={}; fixed_roles={}
    for role,lv in (("ring",1),("flyover",2)):
        for wid in structure.get(role+"_candidates",[]):
            for nid in way_nodes[wid]:
                h=lv*DECK
                need(nid not in fixed or fixed[nid]==h,"ring and flyover share source topology at "+nid)
                fixed[nid]=h;fixed_roles[nid]=role
    z=constrain_heights(z,coords,way_nodes,fixed)
    for n,row in bynode.items():row["z_model_m"]=round(z[n],4)
    # Preserve relation intent, remapping via nodes only if the source groups
    # provide exactly one common incidence. Never silently reattach a turn.
    relations=[]; relation_ledger=[]
    for r in data["restrictions"]:
        ends=[m for m in r["members"] if m["type"]=="w" and m["role"] in ("from","to")]
        if not any(m["ref"] in selected for m in ends):continue
        missing=[m for m in r["members"] if m["type"]=="w" and m["ref"] not in selected or m["type"]=="r" or m["type"]=="n" and m["ref"] not in source_nodes]
        row={"id":r["id"],"tags":r["tags"],"members":r["members"],"source_state":r["state"]}
        if missing or not {"from","via","to"}<={m["role"] for m in r["members"]}:
            row.update(status="BOUNDARY_OR_EXCLUDED_REVIEW",missing=missing); relation_ledger.append(row);continue
        ms=[]; ambiguous=False
        for m in r["members"]:
            m=dict(m)
            if m["type"]=="n":
                n=m["ref"]; candidates=set(source_nodes[n])
                for end in ends:
                    key=(end["ref"],n)
                    if key in lookup:candidates &= {lookup[key]}
                if len(candidates)!=1:ambiguous=True;break
                m["ref"]=next(iter(candidates))
            ms.append(m)
        if ambiguous:
            row["status"]="GRADE_AMBIGUOUS_REVIEW";relation_ledger.append(row);continue
        row.update(status="IMPORTED",staged_members=ms)
        relation_ledger.append(row);relations.append({**r,"members":ms})
    return {"selected":selected,"selection":selection,"nodes":bynode,"way_nodes":way_nodes,
            "grade_decisions":decisions,"relations":relations,"restriction_ledger":relation_ledger,
            "structure":structure,"deck_anchors":{k:{"role":fixed_roles[k],"height_m":v} for k,v in fixed.items()},"height_policy":{"deck_spacing_m":DECK,"approach_target_grade":GRADE,"global_source_slope_envelope":.12,
            "datum":"MODELED_RELATIVE_GROUND_ZERO","terrain_alignment":"B3; road surface is authoritative"}}

def export_osm(data,prep,path):
    root=ET.Element("osm",version="0.6",generator="ReFlux canonical native compiler")
    points,adjustments=import_coordinates(data,prep)
    prep["import_coordinate_adjustments"]=adjustments
    for nid,row in sorted(prep["nodes"].items(),key=lambda a:int(a[0])):
        p=data["nodes"][row["source"]];lon,lat=points[nid]
        node=ET.SubElement(root,"node",id=nid,version="1",lon=str(lon),lat=str(lat))
        tags=dict(p.get("tags",{}))
        # Do not duplicate a ground traffic signal onto every split grade node.
        if nid!=row["source"]:
            if tags.get("highway")=="traffic_signals":tags.pop("highway")
        tags["ele"]=str(row["z_model_m"])
        for k,v in sorted(tags.items()):ET.SubElement(node,"tag",k=k,v=str(v))
    for wid,w in sorted(prep["selected"].items(),key=lambda a:int(a[0])):
        el=ET.SubElement(root,"way",id=wid,version="1")
        for n in prep["way_nodes"][wid]:ET.SubElement(el,"nd",ref=n)
        tags=dict(w["tags"])
        # Explicit direction already resolved by canonical B1; preserve reversed way.
        if w["directions"]==["backward"]:tags["oneway"]="-1"
        elif w["directions"]==["forward"]:tags["oneway"]="yes"
        elif len(w["directions"])==2:tags["oneway"]="no"
        for k,v in sorted(tags.items()):ET.SubElement(el,"tag",k=k,v=str(v))
    for r in prep["relations"]:
        e=ET.SubElement(root,"relation",id=r["id"],version="1")
        for m in r["members"]:ET.SubElement(e,"member",type={"n":"node","w":"way","r":"relation"}[m["type"]],ref=m["ref"],role=m["role"])
        for k,v in sorted(r["tags"].items()):ET.SubElement(e,"tag",k=k,v=str(v))
    ET.ElementTree(root).write(path,encoding="utf-8",xml_declaration=True)

def ledger(prep):
    return {k:v for k,v in prep.items() if k!="selected"} | {"selected_ids":sorted(prep["selected"],key=int)}
