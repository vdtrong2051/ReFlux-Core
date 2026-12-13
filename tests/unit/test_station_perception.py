import copy, json, time, unittest
from types import SimpleNamespace as NS
from dataclasses import replace
from test_virtual_sensors import fixture, camera, IDENTITY, vehicle
from core.perception.engine import SensorEngine, TruthFrame
from core.perception.coverage import compile_coverage
from core.perception.station import (
    Layout,
    PerceptionReadModel,
    EdgeStationAgent,
    validate_wire,
    WORKER_KEYS,
    fuse_lane,
)
from core.perception.live import SensorWorker, Job


def make(identity=None, cams=None):
    i = dict(identity or IDENTITY)
    ix = fixture()
    cams = cams or [camera(), camera("cam2", station_id="station2")]
    cov = compile_coverage(ix, cams)
    e = SensorEngine(index=ix, cameras=cams, coverage=cov, identity=i)
    devices = {
        s: dict(
            device_id=s,
            parent_id="ioc",
            subtype="EDGE_STATION",
            deployment_state="CONFIGURED_ONLY",
            config_enabled=True,
        )
        for s in {c.station_id for c in cams}
    }
    devices.update(
        {
            c.device_id: dict(
                device_id=c.device_id,
                parent_id=c.station_id,
                subtype="CCTV_CAMERA",
                deployment_state="CONFIGURED_ONLY",
                config_enabled=True,
            )
            for c in cams
        }
    )
    devices["ioc"] = dict(
        device_id="ioc",
        parent_id=None,
        subtype="IOC",
        deployment_state="CONFIGURED_ONLY",
        config_enabled=True,
    )
    devices["uav"] = dict(
        device_id="uav",
        parent_id="station1",
        subtype="SCOUT_UAV",
        deployment_state="NOT_DEPLOYED",
        config_enabled=True,
    )
    return Layout(
        i,
        devices,
        {c.device_id: c for c in cams},
        cov,
        {k: v.geometry.stations()[-1] for k, v in ix.lanes.items()},
        e.profile_hash,
    ), e


def packet(l, e, tick=10, rows=None):
    out = []
    for t in range(e.last + 1, tick + 1):
        out += e.ingest(TruthFrame(t, tuple(rows or [vehicle()])))
    return out


def wire(l, ps, tick=10, seq=1, status="RUNNING", faults=None):
    return dict(
        schema_version=1,
        kind="perception_latest",
        session_id=l.identity["session_id"],
        seq=seq,
        status=status,
        identity=l.identity,
        tick=tick,
        profile_hash=l.profile_hash,
        packets=ps,
        faults=faults or {},
        tls={},
        vms={},
        worker={k: 0 for k in WORKER_KEYS},
    )


def wait_for(fn, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(0.005)
    raise AssertionError("worker wait timed out")


class Tests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.l, self.e = make()
        self.ps = packet(self.l, self.e)
        self.w = wire(self.l, self.ps)
        self.m = PerceptionReadModel(lambda: self.now)
        self.m.connect()
        self.m.accept(self.w, self.l)

    def reject(self, modify):
        w = copy.deepcopy(self.w)
        w["seq"] = 2
        modify(w)
        with self.assertRaises(ValueError):
            self.m.accept(w, self.l)
        self.assertEqual(self.m.seq, 1)

    def test_dedup_exact_scope(self):
        p = self.m.projection()
        self.assertEqual(p["lanes"]["L"]["count_visible"], 1)
        self.assertEqual(len(p["lanes"]["L"]["selected"]), 1)

    def test_unknown_not_zero(self):
        self.assertIsNone(self.m.projection(lane_id="BACK")["lanes"]["BACK"]["count_visible"])

    def test_station_scope(self):
        p = self.m.projection("station1")
        self.assertEqual([s["station_id"] for s in p["stations"]], ["station1"])
        self.assertNotIn("cam2", str(p))
        self.assertIsNone(p["worker"])

    def test_station_ingest_scope(self):
        a = EdgeStationAgent("station1", self.l)
        with self.assertRaises(ValueError):
            a.ingest(self.ps[1], 10)

    def test_unknown_station(self):
        with self.assertRaises(ValueError):
            self.m.projection("absent")

    def test_unknown_station_lane(self):
        with self.assertRaises(ValueError):
            self.m.projection("station1", "BACK")

    def test_no_raw_truth(self):
        self.assertNotIn("private-truth-id", json.dumps(self.m.projection()))

    def test_poison_envelope(self):
        self.reject(lambda w: w.update(vehicles=[]))

    def test_poison_packet(self):
        self.reject(lambda w: w["packets"][0].update(raw_vehicle_id="private"))

    def test_future(self):
        self.reject(lambda w: w.update(tick=9))

    def test_wrong_map(self):
        self.reject(lambda w: w["identity"].update(map_hash="bad"))

    def test_wrong_session(self):
        self.reject(lambda w: w.update(session_id="wrong"))

    def test_wrong_profile(self):
        self.reject(lambda w: w.update(profile_hash="f" * 64))

    def test_duplicate_camera(self):
        self.reject(lambda w: w["packets"].append(w["packets"][0]))

    def test_wrong_scope(self):
        self.reject(lambda w: w["packets"][0].update(station_id="station2"))

    def test_old_seq(self):
        with self.assertRaises(ValueError):
            self.m.accept(dict(self.w, seq=0))

    def test_repeat(self):
        self.now = 1.0
        self.m.accept(self.w)
        self.assertEqual(self.m.last_seen, 1.0)
        self.assertEqual(self.m.last_progress, 0.0)

    def test_conflicting_repeat(self):
        with self.assertRaises(ValueError):
            self.m.accept(dict(self.w, tick=11))

    def test_stale_heartbeat(self):
        self.now = 4.0
        self.m.accept(self.w)
        self.assertEqual(self.m.status(), "STALE")
        self.assertIsNone(self.m.projection()["lanes"]["L"]["count_visible"])

    def test_disconnected(self):
        self.m.disconnect()
        self.assertEqual(self.m.projection()["coverage"]["available_union_m"], 0)

    def test_pause(self):
        self.m.accept(dict(self.w, seq=2, status="PAUSED"))
        self.now = 2.0
        self.m.accept(dict(self.w, seq=2, status="PAUSED"))
        self.now = 4.0
        self.assertEqual(self.m.status(), "PAUSED")
        self.assertEqual(self.m.projection()["lanes"]["L"]["count_visible"], 1)

    def test_stale_sample(self):
        self.m.accept(dict(self.w, seq=2, tick=31))
        p = self.m.projection()
        self.assertEqual(p["coverage"]["available_union_m"], 0)
        self.assertEqual(p["devices"][0]["observation_state"], "STALE")

    def test_camera_fault_redundancy(self):
        before = self.m.projection()["coverage"]["available_union_m"]
        self.m.accept(wire(self.l, [self.ps[1]], 11, 2, faults={"cam1": "LINK_OFFLINE"}))
        self.assertEqual(self.m.projection()["coverage"]["available_union_m"], before)

    def test_station_failure(self):
        self.m.accept(wire(self.l, [self.ps[1]], 11, 2, faults={"station1": "LINK_OFFLINE"}))
        self.assertEqual(self.m.projection("station1")["coverage"]["available_union_m"], 0)

    def test_recovery_reject_old_sample(self):
        self.m.accept(wire(self.l, [self.ps[1]], 11, 2, faults={"cam1": "LINK_OFFLINE"}))
        self.m.accept(wire(self.l, [self.ps[1]], 12, 3, faults={"cam1": "RECOVERING"}))
        with self.assertRaises(ValueError):
            self.m.accept(wire(self.l, self.ps, 12, 4))
        ps = packet(self.l, self.e, 20)
        self.m.accept(wire(self.l, ps, 20, 5))
        self.assertEqual(self.m.projection()["devices"][0]["observation_state"], "OBSERVED")

    def test_unavailable_not_zero(self):
        self.m.accept(wire(self.l, [], 11, 2))
        self.assertIsNone(self.m.projection()["lanes"]["L"]["count_visible"])

    def test_uav_inactive(self):
        self.assertEqual(
            next(d for d in self.m.projection()["devices"] if d["device_id"] == "uav")[
                "active_capabilities"
            ],
            [],
        )

    def test_fault_invalid(self):
        self.reject(lambda w: w["faults"].update(uav="LINK_OFFLINE"))

    def test_new_run(self):
        l, e = make(dict(IDENTITY, run_id="run2"))
        self.m.accept(wire(l, packet(l, e), 10, 2), l)
        with self.assertRaises(ValueError):
            self.m.accept(dict(self.w, seq=3), self.l)

    def test_hidden_perturbation(self):
        l, e = make()
        ps = packet(l, e, rows=[vehicle(), vehicle("hidden", lane="BACK", s=20)])
        self.assertEqual(ps, self.ps)

    def test_partial_overlap(self):
        r = dict(self.ps[0]["measurements"][0], device_id="a", sample_tick=10)
        r.update(start_m=0, end_m=50, count_visible=8, sample_n=8, mean_speed_mps=10)
        s = dict(r, device_id="b", start_m=30, end_m=80, count_visible=10, sample_n=10)
        f = fuse_lane([r, s], 100)
        self.assertEqual(f["available_union_m"], 80)
        self.assertEqual(f["selected_union_m"], 50)
        self.assertEqual(f["count_visible"], 8)
        self.assertTrue(f["overlap_ambiguous"])

    def test_disjoint(self):
        r = dict(self.ps[0]["measurements"][0], device_id="a", sample_tick=10)
        r.update(start_m=0, end_m=40, count_visible=2, sample_n=2, mean_speed_mps=10)
        s = dict(
            r, device_id="b", start_m=50, end_m=80, count_visible=3, sample_n=3, mean_speed_mps=20
        )
        f = fuse_lane([r, s], 100)
        self.assertEqual(f["count_visible"], 5)
        self.assertEqual(f["mean_speed_mps"], 16)

    def test_no_mixed_tick(self):
        r = dict(self.ps[0]["measurements"][0], device_id="a", sample_tick=10)
        s = dict(r, device_id="b", sample_tick=11)
        self.assertEqual(fuse_lane([r, s], 100)["selected"][0]["device_id"], "b")

    def test_worker_actual_thread_fault_reset(self):
        worker = SensorWorker(
            "session", lambda job, session: make(dict(IDENTITY, run_id=job.run_id))
        )

        def job(t, run="run", status="RUNNING"):
            v = NS(
                vehicle_id="private",
                lane_id="L",
                position_sumo=(0, 25, 0),
                speed_mps=10,
                length_m=4,
            )
            return Job(
                status,
                "fixture",
                "r2",
                "a" * 64,
                "b" * 64,
                run,
                t,
                NS(vehicles=(v,), signals=(), unavailable=()),
            )

        def received(t):
            return wait_for(
                lambda: worker.latest
                and json.loads(worker.latest)["tick"] == t
                and json.loads(worker.latest)
            )

        worker.start()
        try:
            worker.publish(job(0))
            received(0)
            for t in range(1, 11):
                worker.publish(job(t))
                time.sleep(0.007)
            self.assertEqual(len(received(10)["packets"]), 2)
            worker.set_fault("cam1", "LINK_OFFLINE")
            wait_for(
                lambda: worker.latest
                and json.loads(worker.latest)["faults"].get("cam1") == "LINK_OFFLINE"
            )
            self.assertEqual(len(json.loads(worker.latest)["packets"]), 1)
            worker.set_fault("cam1", None)
            wait_for(
                lambda: worker.latest
                and json.loads(worker.latest)["faults"].get("cam1") == "RECOVERING"
            )
            for t in range(11, 21):
                worker.publish(job(t))
                time.sleep(0.007)
            self.assertEqual(len(received(20)["packets"]), 2)
            self.assertNotIn("private", worker.latest)
            worker.publish(job(0, "new"))
            self.assertEqual(received(0)["identity"]["run_id"], "new")
        finally:
            worker.close()
        self.assertFalse(worker.thread.is_alive())

    def test_worker_bounded_mailbox(self):
        w = SensorWorker("session")
        w.publish(Job("NEW"))
        w.publish(Job("STOPPED"))
        self.assertEqual(w.drops, 1)
        self.assertEqual(w.slot[1].status, "STOPPED")
        w.close()


if __name__ == "__main__":
    unittest.main()
