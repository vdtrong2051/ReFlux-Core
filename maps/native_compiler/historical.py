"""Source-identity conservation of protected historical native movements.

No SUMO connection or scenario source file is owned or modified here. Historical
movements are admitted only through current directed topology, lane access and
unconditional source restrictions, before the final native compile.
"""
from __future__ import annotations
from collections import defaultdict
import xml.etree.ElementTree as ET
from maps.canonical import model
from . import native,compiler

SLUG={"m01":"dn-urban-arterial","m02":"dn-hoaxuan-construction"}

def history(workspace,key):
    folder=workspace/"scenarios"/SLUG[key]/"r2";manifest=model.load(folder/"manifest.json")
    for name in ("network.net.xml","source.osm"):
        if model.sha(folder/name)!=manifest["files"][name]:raise ValueError("historical provenance changed: "+name)
    net=native.read_net(folder/"network.net.xml");root=ET.parse(folder/"source.osm").getroot()
    ledger={"way_nodes":{e.get("id"):[n.get("ref") for n in e.findall("nd")] for e in root.findall("way")},
            "nodes":{e.get("id"):{"source":e.get("id")} for e in root.findall("node")}}
    provenance={"network_sha256":manifest["files"]["network.net.xml"],"source_sha256":manifest["files"]["source.osm"],"manifest_sha256":model.sha(folder/"manifest.json")}
    return net,ledger,provenance

def edge_identity(net,ledger,eid):
    ways=[w for w in net["ids"][eid] if w in ledger["way_nodes"]]
    if len(ways)!=1:raise ValueError("ambiguous historical source identity "+eid)
    way=ways[0];edge=net["normal"][eid]
    return way,native.native_direction(eid,edge,ledger["way_nodes"][way])

def movement_identity(net,ledger,a,b,cl):
    wa,da=edge_identity(net,ledger,a);wb,db=edge_identity(net,ledger,b)
    junction=net["normal"][a].get("to");source=ledger["nodes"].get(junction,{}).get("source",junction)
    return source,wa,da,wb,db,cl

def inventory(net,ledger):
    result=set()
    for c in net["connections"]:
        for cl in native.classes_for_connection(net,c):
            key=movement_identity(net,ledger,c.get("from"),c.get("to"),cl)
            # Same-way, same-direction continuity is checked by source section
            # paths during remap. Native split nodes are not traffic movements.
            if key[1]!=key[3] or key[2]!=key[4]:result.add(key)
    return result

def admit(workspace,key,net,prep,folder,correction,canonical):
    old,ledger,provenance=history(workspace,key);expected=inventory(old,ledger)
    allways={w["id"]:w for w in canonical["ways"]}
    current=set()
    for a,b,classes in correction["expected_class_pairs"]:
        current.update(movement_identity(net,prep,a,b,cl) for cl in classes)
    fixed={}
    for edge in ET.parse(folder/"corrected.edg.xml").getroot().findall("edge"):
        for lane in edge.findall("lane"):fixed[edge.get("id"),lane.get("index")]=dict(edge.attrib)|dict(lane.attrib)
    incoming=defaultdict(list);outgoing=defaultdict(list)
    for eid,edge in net["normal"].items():
        way,direction=edge_identity(net,prep,eid)
        for end,index in (("to",incoming),("from",outgoing)):
            junction=edge.get(end);source=prep["nodes"].get(junction,{}).get("source",junction)
            index[source,way,direction].append(eid)
    restrictions,relations=native.node_restriction_denials(net,prep)
    additions={};intentional=[];unresolved=[];native_keys=set()
    for identity in sorted(expected-current,key=str):
        sid,wa,da,wb,db,cl=identity
        aa=incoming.get((sid,wa,da),[]);bb=outgoing.get((sid,wb,db),[])
        if wa not in prep["selected"] or wb not in prep["selected"]:
            excluded=[w for w in (wa,wb) if w not in prep["selected"]]
            proof=[{ "way":w,"tags":allways[w]["tags"],"decision":prep["selection"].get(w),"access":compiler.access_value(allways[w]["tags"],cl,d)} for w,d in ((wa,da),(wb,db)) if w in excluded and w in allways]
            if any(r["access"] in compiler.DENIED for r in proof):intentional.append({"movement":identity,"reason":"CURRENT_SOURCE_ACCESS_DENIAL","evidence":proof})
            else:unresolved.append({"movement":identity,"reason":"SOURCE_SELECTION_REQUIRES_REVIEW","evidence":proof})
            continue
        ways=(prep["selected"][wa],prep["selected"][wb])
        if da not in ways[0]["directions"] or db not in ways[1]["directions"]:
            intentional.append({"movement":identity,"reason":"CURRENT_SOURCE_DIRECTION","directions":[w["directions"] for w in ways]});continue
        pairs=[(a,b) for a in aa for b in bb if net["normal"][a].get("to")==net["normal"][b].get("from")]
        if not pairs:
            proof=[{ "way":w,"source_nodes":allways[w]["nodes"]} for w in (wa,wb)]
            grade=[r for r in prep["grade_decisions"] if r["source_node"]==sid]
            if any(sid not in allways[w]["nodes"] for w in (wa,wb)):
                intentional.append({"movement":identity,"reason":"CURRENT_SOURCE_HAS_NO_SHARED_JUNCTION","evidence":proof})
            elif grade:
                intentional.append({"movement":identity,"reason":"SOURCE_BACKED_GRADE_SPLIT","evidence":grade})
            else:unresolved.append({"movement":identity,"reason":"NO_UNAMBIGUOUS_CURRENT_SOURCE_JUNCTION","incoming":aa,"outgoing":bb,"evidence":proof})
            continue
        admitted=False;denials=[]
        for a,b in pairs:
            if cl in restrictions.get((a,b),set()):
                denials.append({"reason":"UNCONDITIONAL_SOURCE_RESTRICTION","relations":[r["relation"] for r in relations if [a,b] in r["edge_pairs"] and cl in r["restricted_classes"]]});continue
            a_lanes=[l.get("index") for l in net["normal"][a].findall("lane") if native.permitted(fixed[a,l.get("index")],cl)]
            b_lanes=[l.get("index") for l in net["normal"][b].findall("lane") if native.permitted(fixed[b,l.get("index")],cl)]
            if not a_lanes or not b_lanes:
                denials.append({"reason":"CURRENT_SOURCE_LANE_ACCESS","source_tags":[w["tags"] for w in ways]});continue
            i=max(a_lanes,key=int);j=max(b_lanes,key=int);k=(a,i,b,j)
            additions.setdefault(k,set()).add(cl);native_keys.add(k);admitted=True
        if not admitted:
            if denials:intentional.append({"movement":identity,"reason":"CURRENT_SOURCE_CORRECTION","evidence":denials})
            else:unresolved.append({"movement":identity,"reason":"NO_ADMITTED_CURRENT_LANE_PAIR"})
    for (a,i,b,j),classes in sorted(additions.items()):
        net["connections"].append(ET.Element("connection",{"from":a,"fromLane":i,"to":b,"toLane":j,"allow":" ".join(sorted(classes))}))
    net["historical_movement_keys"]=native_keys
    report={"provenance":provenance,"historical_class_movements":len(expected),"already_preserved":len(expected&current),
            "supplemental_lane_pairs":len(additions),"supplemental_class_movements":sum(map(len,additions.values())),
            "intentional_corrections":intentional,"unresolved":unresolved,
            "scope":"All historical source-node/way/direction/class turns and reversals; through-section continuity is a separate remap check."}
    model.save(folder/"historical_admission.json",report)
    return report

def compare(workspace,key,final,prep,admission):
    old,ledger,provenance=history(workspace,key);a=inventory(old,ledger);b=inventory(final,prep)
    explanations={tuple(r["movement"]):r for r in admission["intentional_corrections"]}
    missing=a-b;unexplained=missing-set(explanations)
    common=set(ledger["way_nodes"])
    introduced={r for r in b-a if r[1] in common and r[3] in common}
    return {"provenance":provenance,"historical_class_movements":len(a),"preserved":len(a&b),"intentional_corrections":[explanations[r] for r in sorted(missing&set(explanations),key=str)],
            "unexplained_missing":[list(r) for r in sorted(unexplained,key=str)],"new_source_movements":[list(r) for r in sorted(introduced,key=str)],
            "scope":"New source movements still require the native topology/access/restriction/grade gates; this inventory does not waive them."}
