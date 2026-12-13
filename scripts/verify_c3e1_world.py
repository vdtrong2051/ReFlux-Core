"""Live topology/geometry regression on the E1 sandbox. No performance claim."""

import contextlib, json, math, threading
from geometry_pipeline.mesh import lane_distance
from core.traffic.sumo_adapter import SumoAdapter
from core.traffic.runtime import SimulationRuntime
from urban_world.world import build_world
from urban_world.live import CATALOG


def verify_world(out, install, catalog_entry):
    out.mkdir(parents=True, exist_ok=False)
    scenario, network = catalog_entry
    world = build_world(network)
    second = build_world(network)
    if world != second:
        raise AssertionError("nondeterministic world")
    if world["building_count"] != 100:
        raise AssertionError("wrong sandbox building count")
    m = network.map
    bridges = set(world["bridge_edges"])
    tls = set(world["traffic_lights"])
    if len(tls) != 6:
        raise AssertionError("six signalized intersections required")
    if not bridges <= set(m.road_index):
        raise AssertionError("missing bridge roads")
    # Explicit via-chain topology; a bridge must not connect to ground junctions at crossings.
    ground_junctions = tls
    for l in m.lanes:
        r = m.road_index[l.road_id]
        if r.road_id in bridges and ({r.from_junction, r.to_junction} & ground_junctions):
            raise AssertionError("bridge crosses into ground topology")
    for c in m.connections:
        a = m.road_index[m.lane_index[c.from_lane].road_id]
        b = m.road_index[m.lane_index[c.to_lane].road_id]
        if a.road_id in bridges and ({b.from_junction, b.to_junction} & ground_junctions):
            raise AssertionError("invalid bridge connection to ground intersection")
    a = SumoAdapter(scenario, install, out / "sumo.log")
    rt = SimulationRuntime(scenario, lambda s: a)
    timed_out = threading.Event()

    def watchdog():
        timed_out.set()
        if a.proc is not None and a.proc.poll() is None:
            a.forced_shutdown = True
            with contextlib.suppress(OSError):
                a.proc.kill()

    timer = threading.Timer(180, watchdog)
    timer.daemon = True
    timer.start()
    types = set()
    elevated_types = set()
    peak = 0
    departed = set()
    arrived = set()
    signal_states = {}
    elevated = set()
    ground = set()
    alignment = 0.0
    samples = 0
    try:
        rt.start()
        for i in range(1, 1801):
            snap = rt.step()
            s = snap.engine
            if snap.session.tick != i or s.simulation_ms != i * 100 or s.unavailable:
                raise AssertionError("inconsistent live state")
            if (
                a.conn.simulation.getCollidingVehiclesNumber()
                or a.conn.simulation.getStartingTeleportNumber()
            ):
                raise AssertionError("collision/teleport")
            peak = max(peak, len(s.vehicles))
            departed.update(s.departed)
            arrived.update(s.arrived)
            for light in s.signals:
                signal_states.setdefault(light.signal_id, set()).add(light.state)
            for v in s.vehicles:
                l = m.lane_index[v.lane_id]
                x, y, z = v.position_sumo
                alignment = max(alignment, lane_distance((x, y, z), l.geometry.points))
                samples += 1
                types.add(v.type_id)
                if (
                    v.type_id not in CATALOG
                    or abs(v.length_m - CATALOG[v.type_id]["length"]) > 0.001
                ):
                    raise AssertionError("vehicle type/length mismatch")
                if z > 4:
                    elevated.add(v.vehicle_id)
                    elevated_types.add(v.type_id)
                if (
                    v.type_id not in CATALOG
                    or abs(v.length_m - CATALOG[v.type_id]["length"]) > 0.001
                ):
                    raise AssertionError("vehicle type/length mismatch")
                if abs(z) < 0.1:
                    ground.add(v.vehicle_id)
    finally:
        try:
            rt.stop()
        finally:
            timer.cancel()
    if timed_out.is_set() or a.exit_code != 0 or a.forced_shutdown:
        raise AssertionError("shutdown failure")
    if not tls <= set(signal_states) or not all(len(signal_states[k]) > 1 for k in tls):
        raise AssertionError("signal transitions absent")
    if not elevated or not ground or not arrived or peak < 10:
        raise AssertionError("incomplete sandbox traffic / elevation traversal")
    if alignment > 0.25:
        raise AssertionError(f"position mismatch {alignment:.4f} m")
    result = dict(
        status="PASS",
        ticks=1800,
        peak=peak,
        departed=len(departed),
        arrived=len(arrived),
        elevated_vehicle_count=len(elevated),
        ground_vehicle_count=len(ground),
        alignment_max_m=alignment,
        samples=samples,
        signal_state_counts={k: len(v) for k, v in signal_states.items()},
        world_hash=world["world_hash"],
        buildings=world["building_count"],
        surfaces=world["counts"],
        sumo_exit=a.exit_code,
        vehicle_types=sorted(types),
        elevated_types=sorted(elevated_types),
    )
    (out / "world.json").write_text(
        json.dumps(world, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("[PASS] E1 sandbox actual SUMO: " + str(result), flush=True)
    return result
