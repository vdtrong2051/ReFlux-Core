import unittest, copy, math
from dataclasses import replace
from types import SimpleNamespace as NS
from core.perception.coverage import (
    Camera,
    LaneIndex,
    compile_coverage,
    coverage_report,
    merge,
    subtract,
)
from core.perception.engine import (
    TruthVehicle,
    TruthFrame,
    SensorEngine,
    Profile,
    LatestMailbox,
    queue_metric,
)
from core.perception.observation import validate_observation


class Line:
    def __init__(self, a, b):
        self.points = (a, b)
        self.length = math.dist(a[:2], b[:2])

    def stations(self):
        return (0.0, self.length)


def fixture():
    lanes = {
        k: NS(geometry=Line(a, b))
        for k, a, b in [
            ("L", (0.0, 0.0, 0.0), (0.0, 100.0, 0.0)),
            ("P", (3.0, 0.0, 0.0), (3.0, 100.0, 0.0)),
            ("HIGH", (0.0, 0.0, 8.0), (0.0, 100.0, 8.0)),
            ("BACK", (0.0, -100.0, 0.0), (0.0, -1.0, 0.0)),
            ("SIDE", (100.0, 0.0, 0.0), (100.0, 100.0, 0.0)),
        ]
    }
    return LaneIndex(NS(map=NS(lane_index=lanes)), lanes)


def camera(id="cam1", **kw):
    d = dict(
        device_id=id,
        station_id="station1",
        position=(0.0, 0.0, 6.0),
        heading_deg=0.0,
        pitch_deg=25.0,
        fov_h_deg=90.0,
        range_m=75.0,
        ground_z=0.0,
        period_ms=1000,
    )
    d.update(kw)
    return Camera(**d)


IDENTITY = dict(
    map_id="fixture",
    map_revision="r2",
    map_hash="a" * 64,
    geometry_hash="b" * 64,
    config_hash="c" * 64,
    session_id="session",
    run_id="run",
)


def vehicle(i="private-truth-id", lane="L", s=25.0, speed=10.0, length=4.0):
    return TruthVehicle(
        i, lane, (3.0 if lane == "P" else 0.0, s, 8.0 if lane == "HIGH" else 0.0), speed, length
    )


class Tests(unittest.TestCase):
    def setUp(self):
        self.index = fixture()
        self.cam = camera()
        self.cov = compile_coverage(self.index, [self.cam])

    def engine(self, profile=Profile(), cams=None, cov=None):
        cams = cams or [self.cam]
        return SensorEngine(
            index=self.index,
            cameras=cams,
            coverage=cov if cov is not None else compile_coverage(self.index, cams),
            identity=IDENTITY,
            profile=profile,
        )

    def packet(self, engine, rows=lambda t: ()):
        out = []
        for t in range(11):
            out += engine.ingest(TruthFrame(t, tuple(rows(t))))
        return out[0]

    def get(self, p, lid="L"):
        return next(x for x in p["measurements"] if x["lane_id"] == lid)

    def test_range(self):
        self.assertAlmostEqual(self.cov["cam1"]["L"][0][1], 75)

    def test_multiple_lanes(self):
        self.assertIn("P", self.cov["cam1"])

    def test_wedge(self):
        self.assertAlmostEqual(self.cov["cam1"]["P"][0][0], 3)

    def test_back(self):
        self.assertNotIn("BACK", self.cov["cam1"])

    def test_side(self):
        self.assertNotIn("SIDE", self.cov["cam1"])

    def test_grade(self):
        self.assertNotIn("HIGH", self.cov["cam1"])

    def test_heading(self):
        self.assertIn("BACK", compile_coverage(self.index, [camera(heading_deg=180)])["cam1"])

    def test_mask(self):
        self.assertEqual(
            compile_coverage(self.index, [self.cam], {("cam1", "L"): [(20, 30)]})["cam1"]["L"],
            ((0.0, 20), (30, 75.0)),
        )

    def test_mask_bounds(self):
        with self.assertRaises(ValueError):
            compile_coverage(self.index, [self.cam], {("cam1", "L"): [(20, 110)]})

    def test_union_overlap(self):
        c2 = camera("cam2")
        cov = compile_coverage(self.index, [self.cam, c2])
        one = coverage_report(self.index, self.cov, ["L"])
        two = coverage_report(self.index, cov, ["L"])
        self.assertAlmostEqual(one["union_m"], two["union_m"])
        self.assertAlmostEqual(two["overlap_m"], two["union_m"])

    def test_count_speed(self):
        p = self.packet(self.engine(), lambda t: [vehicle(), vehicle("second", s=35, speed=20)])
        m = self.get(p)
        self.assertEqual(m["count_visible"], 2)
        self.assertEqual(m["mean_speed_mps"], 15)

    def test_hidden_perturbation(self):
        a = self.packet(self.engine(), lambda t: [vehicle()])
        b = self.packet(
            self.engine(), lambda t: [vehicle(), vehicle("outside", s=90), vehicle("high", "HIGH")]
        )
        self.assertEqual(a, b)

    def test_no_truth_id(self):
        self.assertNotIn("private-truth-id", str(self.packet(self.engine(), lambda t: [vehicle()])))

    def test_zero_speed_null(self):
        m = self.get(self.packet(self.engine()))
        self.assertEqual(m["count_visible"], 0)
        self.assertIsNone(m["mean_speed_mps"])
        self.assertEqual(m["crossing_count"], 0)

    def test_crossing_subsecond(self):
        m = self.get(self.packet(self.engine(), lambda t: [vehicle(s=32 + t)]))
        self.assertEqual(m["crossing_count"], 1)
        self.assertEqual(m["flow_vph"], 3600)

    def test_backward_no_crossing(self):
        self.assertEqual(
            self.get(self.packet(self.engine(), lambda t: [vehicle(s=42 - t)]))["crossing_count"], 0
        )

    def test_mask_hidden(self):
        cov = compile_coverage(self.index, [self.cam], {("cam1", "L"): [(20, 30)]})
        p = self.packet(self.engine(cov=cov), lambda t: [vehicle()])
        self.assertTrue(all(m["count_visible"] == 0 for m in p["measurements"]))

    def test_queue_duration(self):
        p = self.packet(
            self.engine(), lambda t: [vehicle(s=65, speed=0), vehicle("second", s=58, speed=0)]
        )
        m = self.get(p)
        self.assertAlmostEqual(m["queue_visible_m"], 11)
        self.assertTrue(m["queue_censored"])

    def test_queue_not_immediate(self):
        self.assertEqual(queue_metric([(20, 4, 900, 0)], 0, 50)[0], 0)

    def test_occupancy_union(self):
        self.assertAlmostEqual(queue_metric([(20, 4, 1000, 0), (22, 4, 1000, 0)], 0, 40)[1], 6 / 40)

    def test_gap_unknown_crossing(self):
        e = self.engine()
        e.ingest(TruthFrame(0, ()))
        p = e.ingest(TruthFrame(10, (vehicle(),)))[0]
        m = self.get(p)
        self.assertIsNone(m["crossing_count"])
        self.assertEqual(m["quality"], "PARTIAL")
        self.assertEqual(m["count_visible"], 1)

    def test_stale_tick(self):
        e = self.engine()
        e.ingest(TruthFrame(0, ()))
        with self.assertRaises(ValueError):
            e.ingest(TruthFrame(0, ()))

    def test_delay(self):
        e = self.engine(Profile(delay_ms=250))
        out = []
        for t in range(13):
            out += e.ingest(TruthFrame(t, ()))
        self.assertFalse(out)
        self.assertEqual(len(e.ingest(TruthFrame(13, ()))), 1)

    def test_drop(self):
        e = self.engine(Profile(drop_probability=1))
        out = []
        for t in range(11):
            out += e.ingest(TruthFrame(t, ()))
        self.assertEqual(out, [])
        self.assertEqual(e.stats["dropped"], 1)

    def test_noise_reproducible(self):
        f = Profile(detection_probability=0.9, speed_sigma_mps=0.5)
        rows = lambda t: [vehicle(str(i), s=10 + i) for i in range(20)]
        a = self.packet(self.engine(f), rows)
        b = self.packet(self.engine(f), rows)
        self.assertEqual(a, b)
        self.assertEqual(self.get(a)["quality"], "ESTIMATED")

    def test_zero_detection_estimate(self):
        p = self.packet(self.engine(Profile(detection_probability=0)), lambda t: [vehicle()])
        m = self.get(p)
        self.assertEqual(m["count_visible"], 0)
        self.assertEqual(m["quality"], "ESTIMATED")

    def test_mailbox(self):
        m = LatestMailbox()
        m.publish(TruthFrame(0, ()))
        m.publish(TruthFrame(1, ()))
        self.assertEqual(m.dropped, 1)
        self.assertEqual(m.take().tick, 1)
        self.assertIsNone(m.take())

    def test_contract_valid(self):
        e = self.engine()
        p = self.packet(e)
        self.assertIs(
            validate_observation(p, IDENTITY, self.cam, self.cov["cam1"], e.profile_hash), p
        )

    def reject(self, fn):
        e = self.engine()
        p = self.packet(e)
        fn(p)
        with self.assertRaises(ValueError):
            validate_observation(p, IDENTITY, self.cam, self.cov["cam1"], e.profile_hash)

    def test_contract_wrong_map(self):
        self.reject(lambda p: p.update(map_hash="bad"))

    def test_contract_raw_truth(self):
        self.reject(lambda p: p.update(vehicles=[]))

    def test_contract_unknown_lane(self):
        self.reject(lambda p: p["measurements"][0].update(lane_id="bad"))

    def test_contract_missing(self):
        self.reject(lambda p: p["measurements"].pop())

    def test_contract_nan(self):
        self.reject(lambda p: p["measurements"][0].update(queue_visible_m=float("nan")))

    def test_contract_false_zero_speed(self):
        self.reject(lambda p: p["measurements"][0].update(mean_speed_mps=0))

    def test_density(self):
        m = self.get(self.packet(self.engine(), lambda t: [vehicle()]))
        self.assertAlmostEqual(m["density_veh_per_km"], 1000 / 75)

    def test_contract_wrong_density(self):
        self.reject(lambda p: p["measurements"][0].update(density_veh_per_km=1))

    def test_contract_quality(self):
        self.reject(lambda p: p["measurements"][0].update(quality="ESTIMATED"))

    def test_contract_wrong_flow(self):
        self.reject(lambda p: p["measurements"][0].update(flow_vph=1))

    def test_contract_duplicate_seq(self):
        e = self.engine()
        p = self.packet(e)
        with self.assertRaises(ValueError):
            validate_observation(
                p, IDENTITY, self.cam, self.cov["cam1"], e.profile_hash, last_seq=0
            )

    def test_pending_bound(self):
        e = self.engine(Profile(delay_ms=1000))
        out = []
        for t in range(41):
            out += e.ingest(TruthFrame(t, ()))
        self.assertLessEqual(e.stats["max_pending"], 2)
        self.assertEqual(len(out), 3)


if __name__ == "__main__":
    unittest.main()
