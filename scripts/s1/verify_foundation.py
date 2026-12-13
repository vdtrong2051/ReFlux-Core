"""Native A3 verification: bounded, evidence-producing runs on accepted R2 packages."""

import argparse
import asyncio
import json
from pathlib import Path

from scripts.s1.run_kernel import make_kernel, MAPS
from scripts.s1.verify_native import fixture_test, live_test


def need(ok, msg):
    if not ok:
        raise AssertionError(msg)


def save(out, name, data):
    (out / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def native_map(key, out):
    profile = "c2-demo-event" if key == "m01" else "probe"
    k = make_kernel(key, out, profile=profile)
    adapters = []
    try:
        k.action("start")
        adapters.append(k.runtime.engine)
        first = k.session()["run_id"]
        p = k.pipeline
        need(p.layout.identity["run_id"] == first, "pipeline run identity")
        saw_vehicle = False
        departed = set()
        restricted = False
        restored = False
        initial = None
        if key == "m01":
            ev = k.runtime.engine.event_engine
            initial = {l: ev.read(l) for l in ev.original}
        # 12s for all maps; 1s camera windows; demo starts at 3s and ends at 10s.
        for _ in range(120):
            k.advance()
            need(k.runtime.engine is adapters[-1], "native owner changed within run")
            state = k.runtime.snapshot.engine
            departed.update(state.departed)
            saw_vehicle |= bool(state.vehicles)
            if key == "m01":
                ev = k.runtime.engine.event_engine
                if ev.phase == "ACTIVE" and not restricted:
                    v = k.view("observation")["observation"]
                    need(v["road_notice"]["phase"] == "ACTIVE", "active event notice lost")
                    g = p.projections()[1]
                    need(
                        any(x["road_status"] == "RESTRICTED_SPEED" for x in g["lanes"].values()),
                        "event not projected into graph",
                    )
                    need(
                        all(
                            abs(ev.read(a["lane_id"])["speed_mps"] - a["speed_mps"]) < 0.001
                            for a in ev.plan["actions"]
                        ),
                        "native speed cap not applied",
                    )
                    restricted = True
                if ev.phase == "RESTORED" and not restored:
                    v = k.view("observation")["observation"]
                    need(v["road_notice"]["phase"] == "RESTORED", "restore notice lost")
                    need(
                        all(ev.same(ev.read(l), before) for l, before in initial.items()),
                        "event restore mismatch",
                    )
                    restored = True
        k.action("pause")
        view = k.view("observation")
        v = view["observation"]
        p0, g, c = p.projections()
        tick = k.session()["tick"]
        need("traffic" not in view and "vehicles" not in v, "truth leaked")
        need(tick == 120 and v["tick"] == tick, "projection clock mismatch")
        need(
            v["status"] == "AVAILABLE"
            and v["worker"]["delivered"] > 0
            and v["coverage"]["available_union_m"] > 0,
            "no sensor samples",
        )
        need(saw_vehicle and departed, "native demand did not insert vehicles")
        need(
            v["device_count"] == len(p.layout.devices)
            and len(v["stations"]) == len(p.layout.stations),
            "catalog scope",
        )
        need(
            v["graph"]["lanes"] == len(p.graph.lanes) and v["graph"]["observed_lanes"] > 0,
            "graph missing native observations",
        )
        need(
            v["graph"]["relations"] > 0 and v["clusters"]["count"] > 0,
            "missing graph relations or clusters",
        )
        need(
            any(r["available_camera_count"] > 0 for r in v["stations"]),
            "station has no observations",
        )
        need(
            abs(g["coverage"]["available_m"] - c["coverage"]["available_m"]) < 1e-5,
            "cluster coverage mismatch",
        )
        need(
            len(c["exchange"].messages) == 2 * len(p.cluster.boundaries),
            "boundary message inventory",
        )
        need(
            all(
                x["identity"]["run_id"] == first
                and x["tick"] == tick
                and x["movement_flow_vph"] is None
                for x in c["exchange"].messages.values()
            ),
            "boundary identity or invented movement flow",
        )
        tls = {x.signal_id: x for x in k.runtime.snapshot.engine.signals}
        observed_tls = [
            d["readback"]
            for d in p0["devices"]
            if d["subtype"] == "TRAFFIC_LIGHT" and d.get("readback")
        ]
        need(
            all(
                r["state"] == tls[r["native_tls_id"]].state
                and r["phase_index"] == tls[r["native_tls_id"]].phase_index
                for r in observed_tls
            ),
            "native signal readback mismatch",
        )
        need(bool(observed_tls) == bool(tls), "unexpected missing/fabricated TLS")
        # One camera failure + recovery on M02; verify fresh data and no false zero.
        faults = None
        reset = None
        if key == "m02":
            cid = next(
                r["device_id"]
                for r in p0["devices"]
                if r["subtype"] == "CCTV_CAMERA" and r["active_capabilities"]
            )
            k.set_sensor_fault(cid, "LINK_OFFLINE")
            off = next(r for r in p.projections()[0]["devices"] if r["device_id"] == cid)
            need(
                off["link_state"] == "OFFLINE"
                and off["observation_state"] == "UNKNOWN"
                and not off["active_capabilities"],
                "offline camera retained observation",
            )
            k.set_sensor_fault(cid, None)
            rec = next(r for r in p.projections()[0]["devices"] if r["device_id"] == cid)
            need(not rec["active_capabilities"], "recovery reused stale sample")
            k.action("resume")
            for _ in range(35):
                k.advance()
            k.action("pause")
            fresh = next(r for r in p.projections()[0]["devices"] if r["device_id"] == cid)
            need(
                "OBSERVE" in fresh["active_capabilities"]
                and fresh["last_sample_sim_ms"] > tick * 100,
                "camera did not recover with fresh sample",
            )
            faults = {"camera": cid, "offline": off, "recovering": rec, "fresh": fresh}
            k.action("reset")
            adapters.append(k.runtime.engine)
            new = k.view("observation")["observation"]
            need(
                k.session()["run_id"] != first
                and new["identity"]["run_id"] == k.session()["run_id"]
                and new["tick"] == 0
                and new["status"] == "UNAVAILABLE",
                "run reset leaked observations",
            )
            reset = {"old": first, "new": k.session()["run_id"]}
        if key == "m01":
            need(restricted and restored, "event activation/restoration not verified")
        row = {
            "map": key,
            "tick": tick,
            "departed": len(departed),
            "signals": len(tls),
            "signal_readbacks": len(observed_tls),
            "observations": v,
            "event": {"active": restricted, "restored": restored},
            "faults": faults,
            "reset": reset,
        }
    finally:
        k.close()
    need(
        all(a.proc is None and a.exit_code == 0 and not a.forced_shutdown for a in adapters),
        "native shutdown",
    )
    row["cleanup"] = True
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--maps", nargs="+", choices=MAPS, default=list(MAPS))
    parser.add_argument("--native-control", action="store_true")
    a = parser.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    for key in a.maps:
        print("[RUN]", key, flush=True)
        r = native_map(key, a.out / key)
        save(a.out, key + ".json", r)
        print(
            "[PASS]", key, r["departed"], r["observations"]["graph"]["observed_lanes"], flush=True
        )
    if a.native_control:
        (a.out / "authority").mkdir(exist_ok=True)
        r = fixture_test(a.out / "authority")
        save(a.out, "authority.json", r)
        r = asyncio.run(live_test(a.out / "repeatability"))
        save(a.out, "repeatability.json", r)


if __name__ == "__main__":
    main()
