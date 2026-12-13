"""Actual Windows SUMO acceptance. Run from repo, artifacts outside repository."""

import argparse, json, sys, subprocess, time, hashlib, traceback, threading, contextlib
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from core.traffic.sumo_adapter import SumoInstallation, SumoAdapter
from core.traffic.scenario import Scenario
from core.traffic.runtime import SimulationRuntime, RuntimeStatus


def make_fixture(work, install):
    work.mkdir(parents=True, exist_ok=False)
    nodes = ET.Element("nodes")
    edges = ET.Element("edges")
    routes = ET.Element("routes")
    ET.SubElement(nodes, "node", id="J", x="0", y="0", type="traffic_light")
    for name, x, y in [("W", -130, 0), ("E", 130, 0), ("N", 0, 130), ("S", 0, -130)]:
        ET.SubElement(nodes, "node", id=name, x=str(x), y=str(y), type="priority")
        for a, b in [(name, "J"), ("J", name)]:
            ET.SubElement(
                edges,
                "edge",
                id=f"{a}_{b}",
                **{"from": a, "to": b, "numLanes": "1", "speed": "13.89"},
            )
    ET.SubElement(
        routes,
        "vType",
        id="car",
        length="4.5",
        minGap="2.5",
        maxSpeed="13.89",
        accel="2.6",
        decel="4.5",
        sigma="0",
        speedFactor="1",
    )
    ET.SubElement(routes, "route", id="WE", edges="W_J J_E")
    ET.SubElement(routes, "route", id="NS", edges="N_J J_S")
    for k in range(8):
        for r in ("WE", "NS"):
            ET.SubElement(
                routes,
                "vehicle",
                id=f"{r}_{k}",
                type="car",
                route=r,
                depart=str(k * 2),
                departLane="0",
                departSpeed="max",
            )
    for root, name in [
        (nodes, "nodes.nod.xml"),
        (edges, "edges.edg.xml"),
        (routes, "routes.rou.xml"),
    ]:
        ET.ElementTree(root).write(work / name, encoding="utf-8", xml_declaration=True)
    with (work / "netconvert.log").open("w", encoding="utf-8") as log:
        subprocess.run(
            [
                str(install.netconvert),
                "--node-files",
                "nodes.nod.xml",
                "--edge-files",
                "edges.edg.xml",
                "--output-file",
                "cross.net.xml",
                "--offset.disable-normalization",
                "true",
                "--no-turnarounds",
                "true",
            ],
            cwd=work,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=45,
        )
    (work / "cross.sumocfg").write_text(
        '<configuration><input><net-file value="cross.net.xml"/><route-files value="routes.rou.xml"/></input><time><begin value="0"/><step-length value="0.1"/></time></configuration>',
        encoding="utf-8",
    )
    (work / "scenario.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "map_id": "c3a-cross",
                "map_revision": "v1",
                "config_file": "cross.sumocfg",
                "step_ms": 100,
                "seed": 42,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return Scenario.load(work / "scenario.json")


def gate(ok, name):
    if not ok:
        raise AssertionError(name)
    print("[PASS] " + name, flush=True)


def run(out):
    install = SumoInstallation.from_environment()
    scenario = make_fixture(out / "fixture", install)
    adapters = []
    lane_ids = {lane.attrib["id"] for lane in ET.parse(out / "fixture/cross.net.xml").iter("lane")}

    def factory(s):
        a = SumoAdapter(s, install, out / f"sumo-{len(adapters) + 1}.log")
        adapters.append(a)
        return a

    runtime = SimulationRuntime(scenario, factory)
    ticks = 600
    histories = []
    stats = []
    runids = []
    timed_out = threading.Event()

    def watchdog():
        timed_out.set()
        for adapter in adapters:
            proc = adapter.proc
            if proc is not None and proc.poll() is None:
                adapter.forced_shutdown = True
                with contextlib.suppress(OSError):
                    proc.kill()

    timer = threading.Timer(120, watchdog)
    timer.daemon = True
    timer.start()
    try:
        snap = runtime.start()
        gate(
            snap.session.tick == 0 and snap.engine.simulation_ms == 0,
            "C3A-L01 start / locked TraCI version / tick zero",
        )
        for n in range(2):
            runids.append(runtime.snapshot.session.run_id)
            departed = set()
            arrived = set()
            phases = set()
            lanes = set()
            peak = 0
            positions = {}
            moved = False
            history = hashlib.sha256()
            t0 = time.perf_counter()
            with (out / f"ticks-{n + 1}.jsonl").open("w", encoding="utf-8") as trace:
                for i in range(1, ticks + 1):
                    if i == 21 and n == 0:
                        before = runtime.snapshot
                        runtime.pause()
                        try:
                            runtime.step()
                        except RuntimeError:
                            pass
                        else:
                            raise AssertionError("pause accepted step")
                        gate(
                            runtime.snapshot is before and runtime.status == RuntimeStatus.PAUSED,
                            "C3A-L02 pause prevents step",
                        )
                        runtime.resume()
                    snap = runtime.step()
                    e = snap.engine
                    if snap.session.tick != i or e.simulation_ms != i * 100:
                        raise AssertionError("clock mismatch")
                    if e.unavailable:
                        raise AssertionError(
                            "fixture contains unavailable positions: " + repr(e.unavailable)
                        )
                    if any(v.lane_id not in lane_ids for v in e.vehicles):
                        raise AssertionError("unknown SUMO lane in snapshot")
                    ids = [v.vehicle_id for v in e.vehicles]
                    if len(set(ids)) != len(ids):
                        raise AssertionError("duplicate vehicle")
                    departed.update(e.departed)
                    arrived.update(e.arrived)
                    peak = max(peak, len(ids))
                    lanes.update(v.lane_id for v in e.vehicles)
                    phases.update((s.signal_id, s.phase_index, s.state) for s in e.signals)
                    for v in e.vehicles:
                        if v.vehicle_id in positions and v.position_sumo != positions[v.vehicle_id]:
                            moved = True
                        positions[v.vehicle_id] = v.position_sumo
                    data = snap.to_dict()
                    data.pop("run_id")
                    line = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
                    history.update(line.encode())
                    history.update(b"\n")
                    trace.write(line + "\n")
            histories.append(history.hexdigest())
            stats.append(
                {
                    "ticks": ticks,
                    "duration_s": time.perf_counter() - t0,
                    "peak_vehicles": peak,
                    "departed": len(departed),
                    "arrived": len(arrived),
                    "signal_states": len(phases),
                    "lanes": sorted(lanes),
                    "trace_sha256": histories[-1],
                }
            )
            gate(
                len(departed) == 16 and peak > 0 and moved,
                "C3A-L03 live vehicles and subscriptions / run " + str(n + 1),
            )
            gate(len(arrived) > 0, "C3A-L04 arrivals / run " + str(n + 1))
            gate(len(phases) > 1, "C3A-L05 live signal transitions / run " + str(n + 1))
            gate(
                runtime.snapshot.session.simulation_ms == 60000,
                "C3A-L06 exact 600 steps / run " + str(n + 1),
            )
            if n == 0:
                initial = runtime.reset()
                gate(
                    initial.session.run_id != runids[0]
                    and initial.session.tick == 0
                    and adapters[0].exit_code == 0,
                    "C3A-L07 reset creates run and closes old SUMO",
                )
        gate(
            histories[0] == histories[1],
            "C3A-L08 deterministic replay of fixture (same seed/version)",
        )
    finally:
        try:
            runtime.stop()
        finally:
            timer.cancel()
    if timed_out.is_set():
        raise RuntimeError("live gate watchdog expired")
    gate(
        all(a.exit_code == 0 and not a.forced_shutdown for a in adapters),
        "C3A-L09 clean shutdown both SUMO processes",
    )
    return {
        "status": "PASS",
        "version": list(adapters[0].version),
        "runs": stats,
        "run_ids": runids,
        "sumo_exit_codes": [a.exit_code for a in adapters],
        "network_sha256": hashlib.sha256((out / "fixture/cross.net.xml").read_bytes()).hexdigest(),
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    out = args.output.resolve()
    if out.is_relative_to(ROOT):
        raise ValueError("evidence output must be outside repository")
    out.mkdir(parents=True, exist_ok=False)
    try:
        report = run(out)
    except Exception as exc:
        traceback.print_exc()
        report = {"status": "FAIL", "error": repr(exc)}
    (out / "runtime_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
