import unittest
import xml.etree.ElementTree as ET

from maps.native_compiler.native import LaneAccess, read_net


class LaneContinuation(unittest.TestCase):
    def setUp(self):
        root = ET.fromstring("""
        <net><location/>
          <edge id="a"><lane id="a_1" index="1"/><lane id="a_2" index="2"/></edge>
          <edge id=":j"><lane id=":j_0" index="0" disallow="passenger"/></edge>
          <edge id="b">
            <lane id="b_0" index="0"/><lane id="b_1" index="1" allow="bus"/>
            <lane id="b_2" index="2"/><lane id="b_3" index="3"/>
          </edge>
          <edge id="c"><lane id="c_0" index="0"/></edge>
          <connection from="a" to="b" fromLane="1" toLane="0" via=":j_0"/>
          <connection from="a" to="b" fromLane="2" toLane="2"/>
          <connection from="a" to="b" fromLane="2" toLane="3"/>
          <connection from="b" to="c" fromLane="0" toLane="0"/>
        </net>""")
        self.access = LaneAccess(read_net(root))

    def test_internal_permission_excludes_lane_one_only_for_passengers(self):
        self.assertEqual(self.access.valid_movement("a", "b", "passenger"), [2])
        self.assertEqual(self.access.valid_movement("a", "b", "bus"), [1, 2])

    def test_pairwise_legal_turns_cannot_cross_a_bus_only_lane(self):
        route = ["a", "b", "c"]
        self.assertTrue(self.access.route_feasible(route, "bus"))
        status = self.access.route_status(route, "passenger")
        self.assertFalse(status["valid"])
        self.assertEqual(status["reachable_source_lanes"], [2, 3])
        self.assertEqual(status["valid_movement_source_lanes"], [0])

    def test_lateral_permission_is_directional_and_class_specific(self):
        root = self.access.net["root"]
        root.find("./edge/lane[@id='b_1']").attrib.pop("allow")
        root.find("./edge/lane[@id='b_2']").set("changeRight", "bus")
        access = LaneAccess(read_net(root))
        self.assertFalse(access.route_feasible(["a", "b", "c"], "passenger"))
        self.assertIn(0, access._reachable_lanes("b", {2}, "bus"))
        self.assertIn(2, access._reachable_lanes("b", {0}, "passenger"))
