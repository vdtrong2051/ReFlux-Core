import copy, math, unittest, tempfile
from pathlib import Path
from collections import Counter
from types import SimpleNamespace as NS
from core.infrastructure.catalog import (
    compile_catalog,
    validate_catalog,
    report,
    digest,
    anchor,
    inputs,
)
from core.infrastructure.state import DeviceHealth, VmsState


class Straight:
    def __init__(self, x, y):
        self.points = ((x, y, 0.0), (x + 100, y, 0.0))

    def stations(self):
        return (0.0, 100.0)

    def sample(self, s):
        return (self.points[0][0] + s, self.points[0][1], 0.0)


def fixture():
    lanes = [
        NS(lane_id=f"L{i}", road_id=f"R{i}", width_m=3.2, geometry=Straight(i * 150, 0))
        for i in range(6)
    ]
    m = NS(
        map_id="fixture",
        revision="r2",
        content_hash=lambda: "a" * 64,
        lanes=lanes,
        lane_index={l.lane_id: l for l in lanes},
        road_index={l.road_id: NS(internal=False) for l in lanes},
    )
    return NS(map=m, geometry_hash=lambda: "b" * 64, raw_sha256="c" * 64)


class TestB1(unittest.TestCase):
    def setUp(self):
        self.n = fixture()
        self.native = {"TLS-1"}
        self.tls = {"TLS-1": {"L0"}}
        self.eligible = list(self.n.map.lane_index)
        self.d = self.compile()

    def compile(self):
        return compile_catalog(
            self.n,
            "m01",
            self.native,
            self.tls,
            Counter({f"R{i}": 1 for i in range(6)}),
            set(),
            self.eligible,
            (2, 4, 2),
        )

    def reject(self, fn):
        d = copy.deepcopy(self.d)
        fn(d)
        d["config_hash"] = digest({k: v for k, v in d.items() if k != "config_hash"})
        with self.assertRaises(ValueError):
            validate_catalog(d, self.n, self.native, self.tls)

    def row(self, d, k):
        return next(r for r in d["devices"] if r["subtype"] == k)

    def test_deterministic(self):
        self.assertEqual(self.d, self.compile())

    def test_counts(self):
        r = report(self.d, self.n, self.eligible)
        self.assertEqual(r["counts"]["CCTV_CAMERA"], 4)
        self.assertEqual(r["counts"]["EDGE_STATION"], 2)
        self.assertEqual(r["counts"]["SCOUT_UAV"], 2)
        self.assertEqual(r["nominal_target_union_m"], 200)
        self.assertEqual(r["nominal_focus_unassigned_m"], 400)
        self.assertEqual(r["active_capabilities"], 0)

    def test_map(self):
        self.reject(lambda d: d["map_identity"].update(map_hash="0" * 64))

    def test_duplicate(self):
        self.reject(lambda d: d["devices"].append(copy.deepcopy(d["devices"][0])))

    def test_lane(self):
        self.reject(
            lambda d: self.row(d, "CCTV_CAMERA")["lane_segment_refs"][0].update(lane_id="bad")
        )

    def test_offset(self):
        self.reject(lambda d: self.row(d, "CCTV_CAMERA")["lane_segment_refs"][0].update(end_m=101))

    def test_position(self):
        self.reject(lambda d: self.row(d, "CCTV_CAMERA").update(position_xyz_m=[0, 0, 0]))

    def test_parent(self):
        self.reject(lambda d: self.row(d, "CCTV_CAMERA").update(parent_id="m01-ioc"))

    def test_role(self):
        self.reject(lambda d: self.row(d, "CCTV_CAMERA").update(subtype="FAKE"))

    def test_fake_tls(self):
        self.reject(lambda d: self.row(d, "TRAFFIC_LIGHT").update(native_tls_id="invented"))

    def test_tlsless(self):
        d = compile_catalog(
            self.n,
            "m04",
            set(),
            {},
            Counter({f"R{i}": 1 for i in range(6)}),
            set(),
            self.eligible,
            (2, 4, 2),
        )
        self.assertFalse(any(r["subtype"] == "TRAFFIC_LIGHT" for r in d["devices"]))

    def test_uav(self):
        self.reject(lambda d: self.row(d, "SCOUT_UAV").update(deployment_state="DEPLOYED"))
        u = self.row(self.d, "SCOUT_UAV")
        self.assertEqual(DeviceHealth(u["device_id"]).active_capabilities(u), ())

    def test_capability(self):
        self.reject(lambda d: self.row(d, "CCTV_CAMERA").update(capability_set=["SIGNAL"]))

    def test_readback(self):
        c = self.row(self.d, "CCTV_CAMERA")
        h = DeviceHealth(c["device_id"])
        self.assertEqual(h.observation_state, "UNKNOWN")
        self.assertEqual(h.active_capabilities(c), ())
        h = h.update(seq=0, wall_ms=10, link="ONLINE", hardware="OK", sample_ms=100)
        self.assertEqual(h.observation_state, "OBSERVED")
        h = h.update(seq=1, wall_ms=20, link="OFFLINE", hardware="UNKNOWN")
        self.assertEqual(h.observation_state, "UNKNOWN")
        h = h.update(seq=2, wall_ms=30, link="ONLINE", hardware="OK")
        self.assertEqual(h.observation_state, "STALE")
        with self.assertRaises(ValueError):
            h.update(seq=3, wall_ms=40, link="ONLINE", hardware="OK", sample_ms=100)
        self.assertEqual(
            h.update(
                seq=3, wall_ms=40, link="ONLINE", hardware="OK", sample_ms=200
            ).observation_state,
            "OBSERVED",
        )

    def test_heartbeat_does_not_refresh_or_erase(self):
        c = self.row(self.d, "CCTV_CAMERA")
        h = DeviceHealth(c["device_id"]).update(
            seq=0, wall_ms=10, link="ONLINE", hardware="OK", sample_ms=100
        )
        h = h.update(seq=1, wall_ms=20, link="ONLINE", hardware="OK")
        self.assertEqual(h.observation_state, "OBSERVED")
        self.assertEqual(h.last_sample_sim_ms, 100)
        with self.assertRaises(ValueError):
            h.update(seq=1, wall_ms=30, link="ONLINE", hardware="OK")

    def test_uav_dock(self):
        self.reject(lambda d: self.row(d, "SCOUT_UAV").update(position_xyz_m=[1, 2, 3]))

    def test_vms(self):
        v = VmsState().request("CAUTION")
        self.assertIsNone(v.observed_message)
        self.assertEqual(v.ack_status, "PENDING")
        v = v.readback(1, "CAUTION")
        self.assertEqual(v.ack_status, "CONFIRMED")
        self.assertEqual(v.disconnected().observed_message, "CAUTION")
        self.assertEqual(v.disconnected().ack_status, "UNKNOWN")
        with self.assertRaises(ValueError):
            v.readback(2, "CAUTION")

    def test_vms_mismatch(self):
        self.assertEqual(VmsState().request("A").readback(1, "B").ack_status, "MISMATCH")

    def test_service_link(self):
        self.reject(lambda d: d["service_links"].pop())

    def test_no_mutation(self):
        self.assertEqual(self.n.map.content_hash(), "a" * 64)
        self.assertEqual(len(self.n.map.lanes), 6)

    def test_config_hash(self):
        d = copy.deepcopy(self.d)
        d["config_hash"] = "0" * 64
        with self.assertRaises(ValueError):
            validate_catalog(d, self.n, self.native, self.tls)

    def test_inputs_real_xml_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "network.net.xml").write_text(
                '<net><edge id="R0"><lane id="L0" index="0" allow="passenger"/></edge><edge id="R1"><lane id="L1" index="0" allow="pedestrian"/></edge><tlLogic id="TLS-1"/><connection from="R0" fromLane="0" tl="TLS-1"/></net>'
            )
            (folder / "demand.rou.xml").write_text(
                '<routes><vehicle><route edges="R0 R1"/></vehicle></routes>'
            )
            (folder / "event_metadata.json").write_text("{}")
            native, tls, probe, ways, eligible = inputs(folder, self.n)
            self.assertEqual(native, {"TLS-1"})
            self.assertEqual(tls, {"TLS-1": {"L0"}})
            self.assertEqual(eligible, ["L0"])
            self.assertEqual(probe["R0"], 1)

    def test_anchor_axes(self):
        self.assertEqual(anchor(self.n.map.lane_index["L0"], 50, 6, 3), [50, -3, 6])


if __name__ == "__main__":
    unittest.main()
