import tempfile, unittest, xml.etree.ElementTree as ET
from pathlib import Path
from maps.native_compiler import compiler as c, native as n
from maps.native_compiler.pipeline import stage, BlockedData

def w(wid,refs,level=0,ramp=False,**tags):
    t={"highway":"primary_link" if ramp else "primary",**tags}
    return {"id":str(wid),"nodes":list(map(str,refs)),"tags":t,
            "structure":{"layer":level,"ramp_candidate":ramp,"bridge":t.get("bridge"),"tunnel":t.get("tunnel")},
            "directions":["forward","backward"],"edge_ids":[]}
def netfile(path,extra=""):
    path.write_text('''<net><location netOffset="0,0" convBoundary="0,0,40,40" origBoundary="108,16,108.1,16.1" projParameter="+proj=utm +zone=49"/>
      <edge id="1" from="1" to="2"><lane id="1_0" index="0" length="20" speed="10" width="3" shape="0,0 20,0"/></edge>
      <edge id="2" from="2" to="3"><lane id="2_0" index="0" length="20" speed="10" width="3" shape="20,0 40,0"/></edge>
      <edge id="3" from="2" to="4"><lane id="3_0" index="0" allow="bus" length="20" speed="10" width="3" shape="20,0 20,20"/></edge>
      <edge id=":2_0" function="internal"><lane id=":2_0_0" index="0" length="1" speed="10" shape="19,0 20,0"/></edge>
      <connection from="1" to="2" fromLane="0" toLane="0" via=":2_0_0"/>
      <connection from="1" to="3" fromLane="0" toLane="0"/>'''+extra+"</net>",encoding="utf-8")
    return n.read_net(path)

class GradeTests(unittest.TestCase):
    def test_divided_approach_connects_only_at_named_deck_endpoint(self):
        deck=w(1,[1,2],1,bridge="yes",name="A")
        arms=[w(2,[2,3],name="A"),w(3,[4,2],name="A")]
        for arm in arms:arm["directions"]=["forward"]
        self.assertEqual(len(c.partition_node([deck,*arms],"2")[0]),1)
        arms[0]["tags"]["name"]="B"
        self.assertEqual(len(c.partition_node([deck,*arms],"2")[0]),2)

    def test_duplicate_highway_endpoints_require_matching_grade_and_approach(self):
        prep=dict(selected={i:dict(directions=["forward"]) for i in "ab"},
                  way_nodes={"a":["1","2","3"],"b":["1","2","4"]},
                  nodes={i:dict(modeled_lon_lat=[108,16],layers=[0],z_model_m=0) for i in "34"})
        self.assertEqual(n.coincident_approaches(prep),{"3":{"4"},"4":{"3"}})
        prep["nodes"]["4"]["layers"]=[1]
        self.assertFalse(n.coincident_approaches(prep))
        prep["nodes"]["4"]["layers"]=[0]
        prep["way_nodes"]["a"][0]="5"
        self.assertFalse(n.coincident_approaches(prep))

    def test_crossing_different_layers_split(self):
        groups,state=c.partition_node([w(1,[1,2,3]),w(2,[4,2,5],2,bridge="yes")],"2")
        self.assertEqual(len(groups),2);self.assertEqual(state,"SEPARATE_CONFLICTING_LAYERS")
    def test_endpoint_structure_continuation(self):
        groups,state=c.partition_node([w(1,[1,2],name="A"),w(2,[2,3],1,bridge="yes",name="A")],"2")
        self.assertEqual(len(groups),1);self.assertIn("CONTINUATION",state)
    def test_ramp_transition(self):
        groups,_=c.partition_node([w(1,[1,2,3],1),w(2,[2,4],0,True)],"2")
        self.assertEqual(len(groups),1)
    def test_ambiguous_ramp_not_merge_levels(self):
        groups,_=c.partition_node([w(1,[1,2,3]),w(2,[4,2,5],2),w(3,[2,6],1,True)],"2")
        self.assertEqual(len(groups),3)
    def test_ramp_interior_crossing_does_not_merge(self):
        groups,state=c.partition_node([w(1,[1,2,3]),w(2,[4,2,5],1,True)],"2")
        self.assertEqual(len(groups),2);self.assertIn("SEPARATE",state)
    def test_static_access_specific_override(self):
        self.assertEqual(c.access_value({"access":"no","bus":"yes"},"bus"),"yes")
        self.assertEqual(c.access_value({"access":"no","bus":"yes"},"passenger"),"no")
    def test_signed_elevation_envelope(self):
        d={"map_key":"fixture","nodes":{str(i):{"lon":108.17+i*.0002,"lat":16.06,"tags":{}} for i in range(1,6)},
           "ways":[w(1,[1,2],name="A"),w(2,[2,3,4,5],1,bridge="yes",name="A")],
           "coverage":{},"restrictions":[]}
        p=c.prepare(d);z=[p["nodes"][str(i)]["z_model_m"] for i in range(2,6)]
        self.assertEqual(z[0],0);self.assertEqual(z,sorted(z));self.assertLessEqual(max(z),c.DECK)
    def test_negative_dijkstra_initial(self):
        self.assertEqual(c.shortest({"a":{"b":2},"b":{"a":2,"c":2}},{"a":-3})["c"],1)
    def test_crossing_z(self):
        self.assertEqual(n.crossing((0,0,6),(2,2,6),(0,2,0),(2,0,0)),(1.,1.,6.,0.))
    def test_mandatory_private_rejected(self):
        d={"ways":[w(1,[1,2],access="private")],"coverage":{"road":["1"]}}
        with self.assertRaises(ValueError):c.select_ways(d,{})

class NativeTests(unittest.TestCase):
    def test_lane_permissions_graph(self):
        with tempfile.TemporaryDirectory() as d:
            g=n.graphs(netfile(Path(d)/"net.xml"))
            self.assertEqual(g["passenger"]["1"],{"2"});self.assertEqual(g["bus"]["1"],{"2","3"})
    def test_no_turn_violation_detected(self):
        with tempfile.TemporaryDirectory() as d:
            net=netfile(Path(d)/"net.xml")
            row={"id":"9","tags":{"restriction":"no_right_turn"},"status":"IMPORTED",
                 "staged_members":[{"type":"w","ref":"1","role":"from"},{"type":"w","ref":"3","role":"to"},{"type":"n","ref":"2","role":"via"}]}
            p={"restriction_ledger":[row],"selected":{}}
            self.assertEqual(n.restriction_check(net,p,n.graphs(net))["violations"][0]["movement"][0],"bus")
    def test_roundtrip_semantics(self):
        with tempfile.TemporaryDirectory() as d:
            a=netfile(Path(d)/"a.xml");b=netfile(Path(d)/"b.xml")
            self.assertEqual(n.roundtrip(a,b)["normal_edges"],3)
            b["normal"]["3"].find("lane").set("allow","passenger")
            with self.assertRaises(ValueError):n.roundtrip(a,b)
    def test_smoke_requires_arrival_and_no_teleports(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);t=p/"trip.xml";s=p/"sum.xml"
            t.write_text('<tripinfos><tripinfo id="v" arrival="10" routeLength="20" vaporized=""/></tripinfos>')
            s.write_text('<summary><step teleports="0" collisions="0"/></summary>')
            self.assertEqual(n.verify_smoke(t,s,{"v":{"class":"bus"}})["arrived"],1)
            s.write_text('<summary><step teleports="1" collisions="0"/></summary>')
            with self.assertRaises(ValueError):n.verify_smoke(t,s,{"v":{"class":"bus"}})
    def test_source_ids(self):
        e=ET.fromstring('<edge id="-123#2"><lane><param key="origId" value="123 456"/></lane></edge>')
        self.assertEqual(n.way_ids(e),["123","456"])
    def test_bfs_respects_connectivity(self):
        self.assertEqual(n.bfs({"a":{"b"},"b":{"c"}},"a",lambda x:x=="c"),["a","b","c"])
        self.assertIsNone(n.bfs({"a":{"b"}},"a",lambda x:x=="c"))
    def test_stage_resume_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);calls=[]
            def build(tmp):calls.append(1);(tmp/"a").write_text("data");return {"done":True}
            with self.assertRaises(BlockedData):stage(p,"test",{"x":1},False,build)
            f,r=stage(p,"test",{"x":1},True,build)
            self.assertEqual(stage(p,"test",{"x":1},False,build)[1],r)
            self.assertEqual(calls,[1]);(f/"a").write_text("bad")
            with self.assertRaises(ValueError):stage(p,"test",{"x":1},True,build)


class Fix01Tests(unittest.TestCase):
    def test_direction_specific_access(self):
        self.assertEqual(c.access_value({"motorcar":"no","motorcar:backward":"yes"},"passenger","backward"),"yes")
        self.assertEqual(c.access_value({"motorcar":"no","motorcar:backward":"yes"},"passenger","forward"),"no")
    def test_lane_order_and_conditional_separation(self):
        tags={"oneway":"yes","motor_vehicle":"no","motorcar:lanes":"yes|no","motorcar:conditional":"yes @ (Su)"}
        self.assertEqual(c.explicit_static_lane_intent(tags,"passenger","forward",0,2),"no")
        self.assertEqual(c.explicit_static_lane_intent(tags,"passenger","forward",1,2),"yes")
        self.assertIsNone(c.explicit_static_lane_intent(tags,"passenger","forward",0,1))
    def test_duplicate_import_coordinates(self):
        data={"nodes":{"1":{"lon":108.18,"lat":16.06},"2":{"lon":108.18,"lat":16.06}}}
        prep={"nodes":{"1":{"source":"1"},"2":{"source":"2"},"3":{"source":"1"}}}
        points,ledger=c.import_coordinates(data,prep)
        self.assertEqual(len(set(points.values())),3)
        self.assertEqual(len(ledger),2)
        self.assertEqual(data["nodes"]["1"]["lat"],16.06)
    def test_global_slope_envelope(self):
        z={"a":0.,"b":6.5,"c":6.5}
        coords={"a":(0.,0.),"b":(2.,0.),"c":(60.,0.)}
        out=c.smooth_heights(z,coords,{"w":["a","b","c"]})
        self.assertLessEqual(abs(out["b"]-out["a"]),.240001)
        self.assertLessEqual(abs(out["c"]-out["b"]),6.960001)
    def test_permission_subtraction_preserves_other_classes(self):
        result=n.subtract_permissions({"allow":"passenger bus motorcycle"} ,{"passenger","truck"})
        self.assertFalse(n.permitted(result,"passenger"))
        self.assertTrue(n.permitted(result,"bus"))
        self.assertTrue(n.permitted(result,"motorcycle"))
        self.assertEqual(n.subtract_permissions({"allow":"passenger"},{"passenger"})["disallow"],"all")
        self.assertFalse(n.permitted(n.subtract_permissions({},{"truck"}),"truck"))
    def test_correct_plain_before_connections(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);net=netfile(p/"native.xml")
            (p/"roads.edg.xml").write_text('<edges><edge id="1" from="1" to="2" numLanes="1"/><edge id="2" from="2" to="3" numLanes="1"/><edge id="3" from="2" to="4" numLanes="1"/></edges>')
            prep={"selected":{"1":w(1,[1,2],motorcar="no"),"2":w(2,[2,3]),"3":w(3,[2,4])},
                  "way_nodes":{"1":["1","2"],"2":["2","3"],"3":["2","4"]},"restriction_ledger":[]}
            report=n.correct_plain(net,prep,p)
            ed=ET.parse(p/"corrected.edg.xml").getroot().find("edge").find("lane")
            self.assertFalse(n.permitted(ed.attrib,"passenger"))
            self.assertTrue(n.permitted(ed.attrib,"bus"))
            self.assertEqual(len(report["lane_changes"]),1)
            pairs={(a,b):cs for a,b,cs in report["expected_class_pairs"]}
            self.assertNotIn("passenger",pairs["1","2"])
            self.assertIn("bus",pairs["1","3"])

class Fix02Tests(unittest.TestCase):
    def test_deck_anchors_survive_smoothing(self):
        z={"g":0.,"r":6.5,"f":6.5,"a":0.,"b":0.}
        coords={"g":(0.,0.),"a":(60.,0.),"r":(120.,0.),"b":(180.,0.),"f":(240.,0.)}
        out=c.constrain_heights(z,coords,{"w":["g","a","r","b","f"]},{"r":6.5,"f":13.0,"g":0.})
        self.assertAlmostEqual(out["r"],6.5);self.assertAlmostEqual(out["f"],13.0)
        self.assertAlmostEqual(out["g"],0.)
        for a,b in zip(["g","a","r","b"],["a","r","b","f"]):
            self.assertLessEqual(abs(out[a]-out[b]),.12*60+1e-8)
    def test_incompatible_deck_anchors_fail(self):
        with self.assertRaises(ValueError):
            c.constrain_heights({"a":0.,"b":0.},{"a":(0.,0.),"b":(1.,0.)},{"w":["a","b"]},{"a":6.5,"b":13.})
    def test_via_way_route_guard_exact_history(self):
        policy={"rules":[{"id":"9643201","classes":["passenger","truck"],"from_edges":["693839075"],"via_edge_groups":[["693839074#0","693839074#1"]],"to_edges":["693839073"]}]}
        path=["693839075","693839074#0","693839074#1","693839073"]
        self.assertEqual(n.route_policy_violations(policy,"passenger",path)[0]["id"],"9643201")
        with self.assertRaises(ValueError):n.require_legal_route(policy,"truck",path)
        for legal in (path[1:],["other",*path[1:]],path[:-1]+["other"],[path[0],"other",*path[1:]]):
            self.assertFalse(n.route_policy_violations(policy,"passenger",legal))
        self.assertFalse(n.route_policy_violations(policy,"motorcycle",path))
    def test_via_way_order_and_multiple_segments(self):
        policy={"rules":[{"id":"r","classes":["bus"],"from_edges":["a"],"via_edge_groups":[["b","b2"],["c"]],"to_edges":["d"]}]}
        self.assertTrue(n.route_policy_violations(policy,"bus",["a","b","b2","c","d"]))
        self.assertFalse(n.route_policy_violations(policy,"bus",["a","c","b","d"]))
        self.assertFalse(n.route_policy_violations(policy,"bus",["a","b","d"]))
    def test_policy_witness_not_native_pair_override(self):
        policy={"rules":[{"id":"r","classes":["passenger"],"from_edges":["a"],"via_edge_groups":[["b"]],"to_edges":["c"]}]}
        report={"violations":[{"id":"r","movement":["passenger","a","b","c"]},{"id":"local","movement":["passenger","x","y"]}]}
        d=n.audit_route_policy(policy,report)
        self.assertEqual(d["guarded_witness_count"],1)
        self.assertEqual(d["native_local_violations"][0]["id"],"local")
    def test_non_link_elevated_approach_routes(self):
        # Synthetic network with a ring, flyover, and ordinary primary approaches.
        # Nearby _link ways are not required for reaching the deck.
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"n.xml";root=ET.Element("net")
            ET.SubElement(root,"location",netOffset="0,0",convBoundary="0,0,100,100",origBoundary="108,16,108.1,16.1",projParameter="+proj=utm +zone=49")
            spec=[("1","a","b","0,0,0 10,0,0"),("2","b","c","10,0,0 75,0,6.5"),
                  ("3","c","d","75,0,6.5 85,0,6.5"),("4","d","c","85,0,6.5 75,0,6.5"),
                  ("5","d","e","85,0,6.5 150,0,0"),("6","e","f","150,0,0 160,0,0"),
                  ("7","h","i","75,-70,13 75,70,13"),("8","g","h","75,-130,6.5 75,-70,13"),("9","i","j","75,70,13 75,130,6.5")]
            for eid,a,b,sh in spec:
                edge=ET.SubElement(root,"edge",id=eid,**{"from":a,"to":b})
                ET.SubElement(edge,"lane",id=eid+"_0",index="0",length="10",width="3",speed="10",shape=sh)
            for a,b in [("1","2"),("2","3"),("3","4"),("4","3"),("3","5"),("5","6"),("8","7"),("7","9")]:
                ET.SubElement(root,"connection",**{"from":a,"to":b,"fromLane":"0","toLane":"0"})
            ET.ElementTree(root).write(p)
            net=n.read_net(p)
            prep={"structure":{"ring_candidates":["3","4"],"flyover_candidates":["7"],"ramp_candidates":[]},"selected":{e:w(e,[1,2],1 if e in ("3","4") else 2 if e=="7" else 0) for e,*_ in spec}}
            report=n.structure_routes(net,prep,n.graphs(net))
            self.assertEqual(report["elevation_approaches"]["ground_to_ring"]["path"],["1","2","3"])
            self.assertEqual(report["elevation_approaches"]["ring_to_ground"]["path"],["3","5","6"])
