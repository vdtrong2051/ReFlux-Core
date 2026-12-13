"""D1 static four-map sensitivity and short actual owner + CC graph API acceptance.
No Godot/browser, no physical closure, no hidden truth used by graph.
"""

import argparse, asyncio, csv, gzip, json, logging, math, os, socket, sys, time, uuid, urllib.request
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
]
from core.infrastructure.catalog import need, canonical
from core.graphs.loader import load_graph
from core.perception.station import union_by_lane, length
from scripts.compile_infrastructure import MAPS
from scripts.compile_sensor_coverage import load, write

EXPECTED = {
    "m01": (8861, 313, 18, 3),
    "m02": (6537, 244, 12, 2),
    "m03": (5238, 236, 12, 2),
    "m04": (1610, 23, 8, 2),
}


def csv_rows(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(
                {
                    k: canonical(v) if isinstance(v, (dict, list, tuple)) else v
                    for k, v in r.items()
                    if k in fields
                }
            )


def p95(v):
    return sorted(v)[max(0, math.ceil(0.95 * len(v)) - 1)] if v else None


def identity(n, d, key):
    return dict(
        **{
            k: d["map_identity"][k] for k in ("map_id", "map_revision", "map_hash", "geometry_hash")
        },
        config_hash=d["config_hash"],
        session_id="d1-static",
        run_id=key,
    )


def static(out):
    from core.perception.station import Layout, PerceptionReadModel, WORKER_KEYS
    from core.perception.engine import SensorEngine
    from core.graphs.model import GraphTopology
    from core.infrastructure.catalog import read_json, xml

    out.mkdir(parents=True, exist_ok=True)
    summary = {}
    all_critical = []
    all_pairs = []
    notices = []
    for key in MAPS:
        t0 = time.perf_counter()
        folder, s, n, d, index, cams, cov, focus = load(key)
        i = identity(n, d, key)
        e = SensorEngine(index=index, cameras=cams, coverage=cov, identity=i)
        l = Layout(
            i,
            {x["device_id"]: x for x in d["devices"]},
            {c.device_id: c for c in cams},
            cov,
            {lid: x.geometry.stations()[-1] for lid, x in index.lanes.items()},
            e.profile_hash,
        )
        plans = {
            p["case"]: p
            for path in sorted((ROOT / "scenarios/_c2_events").glob("*/plan.json"))
            if (p := read_json(path))["map_id"] == s.map_id
        }
        perm = {
            x.get("id"): dict(allow=x.get("allow"), disallow=x.get("disallow"))
            for edge in xml(folder / "network.net.xml").findall("edge")
            for x in edge.findall("lane")
        }
        g = GraphTopology(n, l, plans, perm)
        need(
            (len(g.lanes), len(g.devices), len(g.cameras), len(l.stations)) == EXPECTED[key],
            "unexpected canonical inventory " + key,
        )
        need(
            len(g.connections) == len(n.map.connections)
            and len(g.roads) == len(n.map.roads)
            and len(g.junctions) == len(n.map.junctions),
            "topology count",
        )
        need(
            {(x["from_lane"], x["to_lane"], x["via_lane"]) for x in g.connections}
            == {(x.from_lane, x.to_lane, x.via_lane) for x in n.map.connections},
            "topology triples changed",
        )
        m = PerceptionReadModel()
        m.connect()
        w = dict(
            schema_version=1,
            kind="perception_latest",
            session_id=i["session_id"],
            seq=0,
            status="RUNNING",
            identity=i,
            tick=0,
            profile_hash=e.profile_hash,
            packets=[],
            faults={},
            tls={},
            vms={},
            worker={k: 0 for k in WORKER_KEYS},
        )
        m.accept(w, l)
        p = m.projection()
        v = g.project(p)
        need(
            v["coverage"]["available_m"] == 0
            and all(x["count_visible"] is None for x in v["lanes"].values())
            and not any(x["available"] for x in g.relation_rows(v)),
            "no sample must not imply capacity",
        )
        need(
            sum(x["subtype"] == "TRAFFIC_LIGHT" for x in g.devices.values())
            == (272, 216, 208, 0)[int(key[-1]) - 1],
            "native TLS count",
        )
        # Counterfactual all nominal cameras available; NOT an observed live state.
        sensitivity = g.criticality(g.cameras, True)
        base = sensitivity["baseline_m"]
        need(abs(base - g.nominal_m) < 1e-5, "nominal sensitivity union")
        for r in sensitivity["rows"]:
            removed = set(r["resource_ids"])
            cam_removed = {cid for cid in cov if cid in removed or g.station_of[cid] in removed}
            independent = sum(
                length(x)
                for x in union_by_lane(
                    {cid: c for cid, c in cov.items() if cid not in cam_removed}
                ).values()
            )
            need(
                abs(independent - r["remaining_m"]) < 1e-5,
                "counterfactual independent union mismatch " + str(r["resource_ids"]),
            )
            rr = dict(map_key=key, scope="NOMINAL_GEOMETRIC_COUNTERFACTUAL_NOT_LIVE", **r)
            (all_pairs if r["kind"] == "CAMERA_PAIR" else all_critical).append(rr)
        # Real GD1-C2 plans, synthetic announced state replay (not native closure).
        for case, plan in plans.items():
            for phase, at in [("ACTIVE", plan["start_s"]), ("RESTORED", plan["end_s"])]:
                test = dict(
                    p,
                    tick=at * 10,
                    road_notice=dict(source="MODELED_SCENARIO_NOTICE", case=case, phase=phase),
                )
                a = g.project(test)
                for action in plan["actions"]:
                    state = a["lanes"][action["lane_id"]]
                    expected = (
                        "BASELINE_RESTORED"
                        if phase == "RESTORED"
                        else "CLOSED_MODELED_CLASSES"
                        if action["kind"] == "class_close"
                        else "RESTRICTED_SPEED"
                    )
                    need(
                        state["road_status"] == expected
                        and state["count_visible"] is None
                        and a["topology_hash"] == g.topology_hash,
                        "notice scope/replay mismatch",
                    )
                    notices.append(
                        dict(
                            map_key=key,
                            case=case,
                            phase=phase,
                            lane_id=action["lane_id"],
                            status=expected,
                            scope="ACTUAL_PLAN_SYNTHETIC_ANNOUNCEMENT_REPLAY",
                        )
                    )
        dest = out / key
        dest.mkdir()
        csv_rows(dest / "traffic_nodes.csv", g.junctions, ["junction_id", "position_xyz_m"])
        csv_rows(
            dest / "traffic_edges.csv.gz",
            g.lanes.values(),
            [
                "lane_id",
                "road_id",
                "internal",
                "length_m",
                "sumo_length_m",
                "width_m",
                "speed_limit_mps",
                "eligible",
                "native_permissions",
            ],
        )
        csv_rows(dest / "connections.csv.gz", g.connections, ["from_lane", "to_lane", "via_lane"])
        csv_rows(
            dest / "roads.csv.gz", g.roads, ["road_id", "from_junction", "to_junction", "internal"]
        )
        csv_rows(
            dest / "infrastructure_nodes.csv",
            g.devices.values(),
            [
                "device_id",
                "subtype",
                "parent_id",
                "position_xyz_m",
                "capability_set",
                "deployment_state",
                "native_tls_id",
            ],
        )
        csv_rows(
            dest / "infrastructure_edges.csv",
            g.infrastructure_edges,
            ["source_id", "target_id", "relation", "overlap_m"],
        )
        csv_rows(
            dest / "capability_mapping_nominal.csv.gz",
            g.links,
            ["resource_id", "capability", "lane_id", "start_m", "end_m", "source"],
        )
        summary[key] = dict(
            map_identity=i,
            network_sha256=g.network_sha256,
            topology_hash=g.topology_hash,
            junctions=len(g.junctions),
            roads=len(g.roads),
            lanes=len(g.lanes),
            connections=len(g.connections),
            devices=len(g.devices),
            cameras=len(g.cameras),
            stations=len(l.stations),
            infrastructure_edges=len(g.infrastructure_edges),
            relations=len(g.links),
            nominal_m=base,
            overlap_m=sensitivity["overlap_m"],
            eligible_m=g.eligible_m,
            elapsed_s=round(time.perf_counter() - t0, 3),
        )
        print(
            "[PASS] graph topology / sensitivity",
            key,
            summary[key]["lanes"],
            summary[key]["relations"],
            flush=True,
        )
    fields = [
        "map_key",
        "scope",
        "resource_ids",
        "kind",
        "baseline_m",
        "lost_m",
        "remaining_m",
        "criticality",
    ]
    csv_rows(out / "resource_criticality.csv", all_critical, fields)
    csv_rows(out / "failure_sensitivity.csv", all_pairs, fields)
    csv_rows(
        out / "notice_replay.csv",
        notices,
        ["map_key", "case", "phase", "lane_id", "status", "scope"],
    )
    need(
        len(all_critical) == 59
        and len(all_pairs) == 313
        and any(r["status"] == "CLOSED_MODELED_CLASSES" for r in notices),
        "research scenario inventory",
    )
    write(out / "graph-summary.json", summary)
    write(
        out / "static-summary.json",
        dict(
            status="PASS",
            maps=len(summary),
            lanes=sum(x["lanes"] for x in summary.values()),
            devices=sum(x["devices"] for x in summary.values()),
            single_resources=len(all_critical),
            camera_pairs=len(all_pairs),
            notice_replay_rows=len(notices),
        ),
    )


def request(port, path):
    t = time.perf_counter()
    # Explicit loopback connection; Windows proxy autodetection must not affect gates.
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
        f"http://127.0.0.1:{port}" + path, timeout=10
    ) as r:
        data = json.loads(r.read())
    return data, (time.perf_counter() - t) * 1000


async def native(out):
    import uvicorn
    from cc_backend.api import Settings, create_app
    from simulator_ui.observer import Observer
    from simulator_ui.controller import WorkspaceController
    from core.traffic.sumo_adapter import SumoAdapter, SumoInstallation
    from core.infrastructure.catalog import read_json

    os.environ.pop("REFLUX_D1_ACCESS", None)
    os.environ.pop("REFLUX_D2_POLICY", None)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    out.mkdir(parents=True, exist_ok=False)
    deadline = time.monotonic() + 180
    install = SumoInstallation.from_environment()
    folder, s, n, d, index, cams, cov, focus = load("m01")
    s2, n2 = load("m04")[1:3]
    plan = read_json(ROOT / "scenarios/_c2_events/demo/plan.json")
    s = replace(s, demand_profile="c2-demo-event", seed=plan["seed"])
    target = plan["actions"][0]["lane_id"]
    controller = WorkspaceController(
        {"m01": (s, n), "m04": (s2, n2)},
        lambda scenario, i: SumoAdapter(scenario, install, out / f"sumo-{i}.log"),
        "m01",
    )
    observer = Observer()
    checks = {}
    timeline = []
    owner_ms = []
    handoff_ms = []
    http_ms = []
    traffic = []
    relations = []
    server = task = None
    port = None

    def gate(name, ok):
        need(ok, name)
        checks[name] = "PASS"
        print("[PASS]", name, flush=True)

    def cmd(action, **kw):
        controller.command(dict(kind="control", action=action, request_id=uuid.uuid4().hex, **kw))
        observer.safe_publish(controller)

    async def start_center(obsport):
        nonlocal server, task, port
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(Settings(out / "acceptance.sqlite3", obsport)),
                host="127.0.0.1",
                port=port,
                log_level="warning",
                timeout_graceful_shutdown=5,
                ws_max_size=1024,
                ws_per_message_deflate=False,
            )
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        end = time.monotonic() + 10
        while not server.started:
            need(not task.done() and time.monotonic() < end, "CC readiness")
            await asyncio.sleep(0.02)

    async def stop_center():
        nonlocal server, task
        if task is not None:
            server.should_exit = True
            await asyncio.wait_for(task, 12)
            server = None
            task = None

    async def read(path="/api/v1/graphs/summary"):
        data, elapsed = await asyncio.to_thread(request, port, path)
        http_ms.append(elapsed)
        return data

    async def until(pred, name, seconds=20, path="/api/v1/graphs/summary"):
        end = min(deadline, time.monotonic() + seconds)
        last = None
        while time.monotonic() < end:
            last = await read(path)
            if pred(last):
                return last
            await asyncio.sleep(0.08)
        diag = await read("/api/v1/perception/snapshot")
        print(
            "[BOOTSTRAP DIAGNOSTIC]",
            canonical(
                {k: diag.get(k) for k in ("status", "identity", "tick", "rejected", "worker")}
            ),
            flush=True,
        )
        raise RuntimeError(name + " timeout; last=" + str(last)[:400])

    async def lane(lid):
        return (await read("/api/v1/graphs/traffic/lanes/" + quote(lid, safe="")))["lane"]

    async def step_to(tick):
        while controller.runtime.snapshot.session.tick < tick:
            need(time.monotonic() < deadline, "native budget exceeded")
            t = time.perf_counter()
            controller.step()
            owner_ms.append((time.perf_counter() - t) * 1000)
            t = time.perf_counter()
            observer.safe_publish(controller)
            handoff_ms.append((time.perf_counter() - t) * 1000)
            await asyncio.sleep(0.004)

    async def at(tick, name):
        await step_to(tick)
        p = await until(lambda x: x["tick"] is not None and x["tick"] >= tick, name)
        timeline.append(dict(label=name, **p))
        return p

    async def capture(label, p):
        # sample actual API rows with exact run/tick, no full raw truth; owner paused by verifier pacing.
        r = await read("/api/v1/graphs/traffic?limit=500")
        need(r["identity"] == p["identity"], "capture identity")
        traffic.extend(
            dict(label=label, run_id=r["identity"]["run_id"], tick=r["tick"], **x)
            for x in r["items"]
        )
        r = await read("/api/v1/graphs/relations?limit=500")
        relations.extend(
            dict(label=label, run_id=r["identity"]["run_id"], tick=r["tick"], **x)
            for x in r["items"]
        )

    try:
        async with observer.listen(0) as obsport:
            # Prepare synchronous native owner before launching the HTTP server in this same loop.
            cmd("start")
            await start_center(obsport)
            await until(
                lambda x: x["identity"] is not None and x["identity"]["map_id"] == s.map_id,
                "perception bootstrap",
                path="/api/v1/perception/snapshot",
            )
            p = await until(
                lambda x: x["identity"] is not None and x["identity"]["map_id"] == s.map_id,
                "graph bootstrap",
            )
            top = p["topology_hash"]
            run = p["identity"]["run_id"]
            gate(
                "canonical_topology", p["counts"]["lanes"] == 8861 and p["counts"]["devices"] == 313
            )
            gate("unannounced_road_unknown", (await lane(target))["road_status"] == "UNKNOWN")
            q = await at(20, "before_event")
            q = await until(
                lambda x: x["tick"] is not None
                and x["tick"] >= 20
                and x["coverage"]["available_m"] > 0,
                "before_event observation",
            )
            base = q["coverage"]["available_m"]
            need(base > 0, "no camera samples")
            gate("native_observe_active", abs(base - q["coverage"]["nominal_m"]) < 1e-5)
            q = await at(40, "event_active")
            gate(
                "native_announced_speed_restriction",
                q["road_notice"]
                and q["road_notice"]["phase"] == "ACTIVE"
                and (await lane(target))["road_status"] == "RESTRICTED_SPEED"
                and q["topology_hash"] == top,
            )
            await capture("event_active", q)
            q = await at(120, "event_restored")
            gate(
                "native_road_restore",
                q["road_notice"]
                and q["road_notice"]["phase"] == "RESTORED"
                and (await lane(target))["road_status"] == "BASELINE_RESTORED"
                and q["topology_hash"] == top,
            )
            rows = (await read("/api/v1/graphs/criticality"))["criticality"]["rows"]
            r = max((x for x in rows if x["kind"] == "CAMERA"), key=lambda x: x["lost_m"])
            cid = r["resource_ids"][0]
            expected = r["remaining_m"]
            need(r["lost_m"] > 0, "no exclusive camera")
            observer.perception.set_fault(cid, "LINK_OFFLINE")
            q = await until(
                lambda x: abs(x["coverage"]["available_m"] - expected) < 1e-5, "camera loss"
            )
            timeline.append(dict(label="camera_loss", **q))
            gate("camera_loss_matches_criticality", q["topology_hash"] == top)
            await capture("camera_loss", q)
            observer.perception.set_fault(cid, None)
            q = await at(140, "camera_recovery")
            gate("camera_fresh_restore", abs(q["coverage"]["available_m"] - base) < 1e-5)
            rows = (await read("/api/v1/graphs/criticality"))["criticality"]["rows"]
            r = max((x for x in rows if x["kind"] == "STATION"), key=lambda x: x["lost_m"])
            sid = r["resource_ids"][0]
            expected = r["remaining_m"]
            observer.perception.set_fault(sid, "LINK_OFFLINE")
            q = await until(
                lambda x: abs(x["coverage"]["available_m"] - expected) < 1e-5, "station loss"
            )
            timeline.append(dict(label="station_loss", **q))
            gate("station_loss_matches_criticality", q["topology_hash"] == top)
            observer.perception.set_fault(sid, None)
            q = await at(160, "station_recovery")
            gate("station_fresh_restore", abs(q["coverage"]["available_m"] - base) < 1e-5)
            u = next(k for k in index.lanes if not any(k in c for c in cov.values()))
            r = await lane(u)
            gate(
                "unknown_not_zero",
                r["count_visible"] is None
                and r["quality"] == "UNKNOWN"
                and r["remaining_storage_proxy"] is None,
            )
            infra = (await read("/api/v1/graphs/infrastructure?limit=500"))["items"]
            gate(
                "uav_no_capability_or_grant",
                all(not x["active_capabilities"] for x in infra if x["subtype"].endswith("_UAV"))
                and all(x["control_authority"] == "NOT_EVALUATED_NO_GRANT" for x in infra),
            )
            gate(
                "tls_readback_not_grant",
                sum(x["readback"] is not None for x in infra if x["subtype"] == "TRAFFIC_LIGHT")
                == 272
                and all(
                    not x["active_capabilities"] for x in infra if x["subtype"] == "TRAFFIC_LIGHT"
                ),
            )
            page = await read("/api/v1/graphs/traffic?offset=10&limit=5")
            gate("bounded_pagination", len(page["items"]) == 5 and page["total"] == 8861)
            gate(
                "no_raw_truth",
                not any(k in page for k in ("frame", "vehicles", "metrics"))
                and all(
                    not any("vehicle_id" in x or "id" in x for x in r["selected"])
                    for r in page["items"]
                ),
            )
            cmd("pause")
            q = await until(lambda x: x["status"] == "PAUSED", "pause")
            await asyncio.sleep(0.4)
            r = await read()
            gate("pause_identity", q["tick"] == r["tick"] and q["coverage"] == r["coverage"])
            cmd("resume")
            cmd("reset")
            q = await until(lambda x: x["identity"] and x["identity"]["run_id"] != run, "reset")
            gate(
                "reset_clears_graph_state",
                q["tick"] == 0
                and q["coverage"]["available_m"] == 0
                and q["road_notice"] is None
                and q["topology_hash"] == top,
            )
            cmd("stop")
            await until(lambda x: x["identity"] is None, "stop")
            cmd("select", scenario="m04")
            cmd("start")
            q = await until(
                lambda x: x["identity"] and x["identity"]["map_id"] == s2.map_id, "M04 switch"
            )
            gate(
                "map_switch_isolation",
                q["counts"]["lanes"] == 1610
                and q["counts"]["devices"] == 23
                and q["topology_hash"] != top
                and q["road_notice"] is None,
            )
            q = await at(20, "m04_observed")
            gate(
                "m04_no_fake_tls",
                not any(
                    x["subtype"] == "TRAFFIC_LIGHT"
                    for x in (await read("/api/v1/graphs/infrastructure?limit=500"))["items"]
                ),
            )
            cmd("stop")
            await stop_center()
    finally:
        if task is not None:
            await stop_center()
        controller.close()
        with gzip.open(out / "graph-timeline.jsonl.gz", "wt", encoding="utf-8") as f:
            for p in timeline:
                f.write(canonical(p) + "\n")
        csv_rows(
            out / "traffic_state_sample.csv.gz",
            traffic,
            [
                "label",
                "run_id",
                "tick",
                "lane_id",
                "quality",
                "count_visible",
                "mean_speed_mps",
                "queue_visible_m",
                "queue_censored",
                "nominal_union_m",
                "available_union_m",
                "selected_union_m",
                "road_status",
                "declared_speed_cap_mps",
                "restricted_classes",
                "remaining_storage_proxy",
                "selected",
            ],
        )
        csv_rows(
            out / "capability_mapping_sample.csv.gz",
            relations,
            [
                "label",
                "run_id",
                "tick",
                "resource_id",
                "capability",
                "lane_id",
                "start_m",
                "end_m",
                "available",
                "readback_known",
                "control_authority",
            ],
        )
        csv_rows(
            out / "graph_performance.csv",
            [dict(request_index=i, wall_ms=x) for i, x in enumerate(http_ms)],
            ["request_index", "wall_ms"],
        )
        for suffix in ("", "-wal", "-shm", "-journal"):
            db = out / ("acceptance.sqlite3" + suffix)
            if db.is_file():
                db.unlink()
        write(
            out / "native-progress.json",
            dict(
                checks=checks,
                owner_step_p95_ms=p95(owner_ms),
                observer_publish_p95_ms=p95(handoff_ms),
                graph_http_p95_ms=p95(http_ms),
                owned_adapters=[
                    dict(exit_code=a.exit_code, forced_shutdown=a.forced_shutdown)
                    for a in controller.adapters
                ],
            ),
        )
    gate(
        "owned_clean_shutdown",
        all(a.exit_code == 0 and not a.forced_shutdown for a in controller.adapters)
        and observer.perception.thread is not None
        and not observer.perception.thread.is_alive(),
    )
    write(
        out / "native-summary.json",
        dict(
            status="PASS",
            checks=checks,
            owner_step_p95_ms=p95(owner_ms),
            observer_publish_p95_ms=p95(handoff_ms),
            graph_http_p95_ms=p95(http_ms),
            scope="HEADLESS_NATIVE_C2_DEMO_SPEED_RESTRICTION_NOT_NATIVE_CLASS_CLOSURE_OR_TWO_GUI_LOAD",
        ),
    )


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--mode", choices=["static", "native"], required=True)
    ns = a.parse_args()
    static(ns.out) if ns.mode == "static" else asyncio.run(native(ns.out))
