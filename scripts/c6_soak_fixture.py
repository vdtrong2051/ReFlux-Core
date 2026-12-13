"""C6 Fix01 test-only long-duration fixture. Keep all SUMO safety defaults.
Two fixed, opposite perimeter loops on a capacity-expanded derivative of the
synthetic city. No production map, signal, car-following or renderer changes.
"""

import copy, json, math, threading, time
from pathlib import Path
from xml.etree import ElementTree as ET
from c6_checks import require, sha, write

CYCLE = ("J00", "J01", "J11", "J21", "J20", "J10")
SCALES = (4, 6)
DURATION = 1800


def scaled_definition(original, scale):
    require(scale in SCALES, "unsupported fixture scale")
    d = copy.deepcopy(original)
    d["revision"] = "c6-soak-s" + str(scale)
    for n in d["nodes"]:
        for k in ("x", "y"):
            n[k] *= scale
    for l in d["links"]:
        for p in l.get("shape", []):
            p[0] *= scale
            p[1] *= scale
    for p in d["support_points"]:
        p[0] *= scale
        p[1] *= scale
    d["bounds"] = [x * scale for x in d["bounds"]]
    # Keep the original number of buildings and candidate grid resolution in
    # normalized coordinates; retain physical footprint/clearance dimensions.
    d["buildings"]["spacing_m"] *= scale
    return d


def balanced_routes(net, target, types, mix, add_types, seconds=DURATION, count=1000):
    root = ET.parse(net).getroot()
    edges = {e.get("id"): e for e in root.findall("edge") if not e.get("id").startswith(":")}
    links = {(c.get("from"), c.get("to"), c.get("fromLane")) for c in root.findall("connection")}
    speed = max(float(l.get("speed")) for e in edges.values() for l in e.findall("lane"))
    target_distance = 2 * speed * (seconds + 120) + 1800
    out = ET.Element("routes")
    add_types(out)
    slots = []
    route_info = []
    for direction, nodes in enumerate((CYCLE, tuple(reversed(CYCLE)))):
        cycle = [a + "_" + b for a, b in zip(nodes, nodes[1:] + nodes[:1])]
        group = []
        for i, edge in enumerate(cycle):
            walk = cycle[i:] + cycle[:i]
            nxt = walk[1]
            require(edge in edges and nxt in edges, "missing loop edge " + edge)
            require(
                all(
                    any(a == x and b == y for a, b, _ in links)
                    for x, y in zip(walk, walk[1:] + walk[:1])
                ),
                "illegal loop connection",
            )
            length = sum(
                min(float(l.get("length")) for l in edges[x].findall("lane")) for x in walk
            )
            repeats = math.ceil(target_distance / length) + 1
            route_id = f"L{direction}-{i}"
            ET.SubElement(out, "route", id=route_id, edges=" ".join(walk * repeats))
            route_info.append({"id": route_id, "cycle": walk, "distance_m": length * repeats})
            for lane in edges[edge].findall("lane"):
                idx = lane.get("index")
                if (edge, nxt, idx) in links:
                    size = float(lane.get("length"))
                    group.append(
                        {
                            "route": route_id,
                            "edge": edge,
                            "lane": idx,
                            "length": size,
                            "pos": size - 12,
                            "count": 0,
                        }
                    )
        require(group, "no legal insertion lanes for loop")
        slots.append(group)
    # Equal flow per direction, fill front to back and rotate lanes proportional
    # to lane length to avoid packing the short approaches at startup.
    used = [0, 0]
    allocated = []
    for i in range(count):
        direction = i % 2
        kind = mix[(i // 2 + direction * 3) % len(mix)]
        length = types[kind]["length"]
        candidates = [x for x in slots[direction] if x["pos"] >= length + 12]
        require(candidates, "fixture has insufficient safe lane capacity")
        row = min(candidates, key=lambda x: (x["count"] / x["length"], x["edge"], x["lane"]))
        allocated.append((i, kind, row, row["pos"], row["count"]))
        row["pos"] -= length + 8
        row["count"] += 1
        used[direction] += 1
    for i, kind, row, pos, index in allocated:
        extra = max(0, row["pos"] - 12) / max(1, row["count"])
        pos -= index * extra
        ET.SubElement(
            out,
            "vehicle",
            id=f"U{i:05d}",
            type=kind,
            route=row["route"],
            depart="0",
            departPos=f"{pos:.3f}",
            departSpeed="0",
            departLane=row["lane"],
            speedFactor="1",
        )
    ET.ElementTree(out).write(target, encoding="utf-8", xml_declaration=True)
    return {
        "vehicles": count,
        "direction_counts": used,
        "route_distance_floor_m": target_distance,
        "routes": route_info,
        "lanes": [x for g in slots for x in g],
    }


def fixture_hashes(s):
    return {
        p: sha(s.config_file.parent / p)
        for p in ("sandbox.net.xml", "routes.rou.xml", "sandbox.sumocfg", "scenario.json")
    }


def headless(out, install, scenario, seconds=DURATION):
    """Real, unpaced TraCI validation of the *same* bytes later used in GUI soak."""
    from core.traffic.sumo_adapter import SumoAdapter
    from core.traffic.runtime import SimulationRuntime
    from benchmark_c3c2 import check_load_tick

    out.mkdir(parents=True, exist_ok=False)
    adapter = SumoAdapter(scenario, install, out / "sumo.log")
    runtime = SimulationRuntime(scenario, lambda _: adapter)
    start = time.monotonic()
    report = {"status": "FAIL", "ticks": 0, "fixture": fixture_hashes(scenario), "windows": []}
    samples = []

    def kill():
        if adapter.proc is not None and adapter.proc.poll() is None:
            adapter.forced_shutdown = True
            adapter.proc.kill()

    timer = threading.Timer(1500, kill)
    timer.daemon = True
    timer.start()
    try:
        runtime.start()
        for tick in range(1, seconds * 10 + 1):
            require(time.monotonic() - start < 1500, "headless preflight time budget exceeded")
            snap = runtime.step()
            e = snap.engine
            check_load_tick(
                tick,
                len(e.vehicles),
                1000,
                len(e.arrived),
                len(e.unavailable),
                adapter.conn.simulation.getCollidingVehiclesNumber(),
                adapter.conn.simulation.getStartingTeleportNumber(),
            )
            report["ticks"] = tick
            if tick >= 10 and tick % 10 == 0:
                speeds = [v.speed_mps for v in e.vehicles]
                samples.append(
                    (sum(speeds) / len(speeds), sum(v > 0.1 for v in speeds) / len(speeds))
                )
            if tick % 600 == 0:
                mean = sum(x[0] for x in samples) / len(samples)
                moving = sum(x[1] for x in samples) / len(samples)
                row = {"tick": tick, "mean_speed_mps": mean, "moving_fraction": moving}
                report["windows"].append(row)
                samples = []
                require(mean >= 2 and moving >= 0.5, "fixture sustained movement gate " + str(row))
                if tick % 3000 == 0:
                    print(f"[PREFLIGHT] {tick}/{seconds * 10}", flush=True)
        runtime.stop()
        require(
            adapter.exit_code == 0 and not adapter.forced_shutdown and adapter.proc is None,
            "headless shutdown not clean",
        )
        require(fixture_hashes(scenario) == report["fixture"], "fixture changed during preflight")
        report["status"] = "PASS"
    except Exception as exc:
        report["error"] = repr(exc)
    finally:
        try:
            runtime.stop()
        except Exception as exc:
            report.update(status="FAIL", cleanup_error=repr(exc))
        timer.cancel()
        report.update(
            elapsed_s=time.monotonic() - start,
            exit=adapter.exit_code,
            forced=adapter.forced_shutdown,
            process_closed=adapter.proc is None,
        )
        write(out / "preflight.json", report)
    require(
        report["process_closed"] and not report["forced"] and report["exit"] == 0,
        "preflight did not cleanly release SUMO",
    )
    return report


def choose_fixture(out, install, seconds=DURATION):
    from urban_world import world
    from urban_world.live import CATALOG, MIX, add_types
    from geometry_pipeline.network import read_network

    original = world.definition()
    out.mkdir(parents=True, exist_ok=False)
    attempts = []
    for scale in SCALES:
        base = out / f"candidate-{scale}"
        base.mkdir()
        try:
            d = scaled_definition(original, scale)
            write(base / "definition.json", d)
            s = world.write_fixture(base / "network", install, d)
            plan = balanced_routes(
                s.config_file.parent / "sandbox.net.xml",
                s.config_file.parent / "routes.rou.xml",
                CATALOG,
                MIX,
                add_types,
                seconds,
            )
            # Match the previous safe eager insertion policy, with default teleport.
            cfg = ET.parse(s.config_file)
            processing = ET.SubElement(cfg.getroot(), "processing")
            ET.SubElement(processing, "eager-insert", value="true")
            cfg.write(s.config_file, encoding="utf-8", xml_declaration=True)
            write(base / "route-plan.json", plan)
            r = headless(base / "headless", install, s, seconds)
            attempts.append(
                {
                    "scale": scale,
                    "status": r["status"],
                    "ticks": r["ticks"],
                    "error": r.get("error"),
                    "fixture": r["fixture"],
                }
            )
            write(
                out / "selection.json",
                {"attempts": attempts, "selected": scale if r["status"] == "PASS" else None},
            )
            if r["status"] == "PASS":
                n = read_network(s.config_file.parent / "sandbox.net.xml", s.map_id, s.map_revision)
                return s, n, d, r
        except Exception as exc:
            attempts.append({"scale": scale, "status": "FAIL", "error": repr(exc)})
            write(out / "selection.json", {"attempts": attempts, "selected": None})
            # An unclean process exit is an infrastructure failure, not a fixture retry.
            if "release SUMO" in str(exc):
                raise
    raise RuntimeError("bounded headless preflight exhausted; no GUI soak started")
