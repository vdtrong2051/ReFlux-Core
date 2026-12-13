"""GD2-D2 static R2 partitions and short actual headless native + CC API gate."""

import argparse, asyncio, gzip, json, logging, os, socket, sys, time, uuid, urllib.error
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
]
from core.infrastructure.catalog import need, canonical, read_json
from core.clusters.model import ClusterTopology, BUDGETS
from core.graphs.loader import load_graph
from core.perception.station import Layout, PerceptionReadModel, WORKER_KEYS
from core.perception.engine import SensorEngine
from scripts.compile_infrastructure import MAPS
from scripts.compile_sensor_coverage import load, write
from scripts.verify_gd2d1 import csv_rows, p95, identity, request, EXPECTED

PILOT_EXPECTED = {
    "m01": (11, 4, 281, 23),
    "m02": (14, 10, 195, 16),
    "m03": (18, 14, 124, 15),
    "m04": (5, 2, 60, 8),
}


def static(out):
    out.mkdir(parents=True, exist_ok=True)
    summary = {}
    variants = []
    for key in MAPS:
        folder, s, n, d, index, cams, cov, focus = load(key)
        i = identity(n, d, key)
        e = SensorEngine(index=index, cameras=cams, coverage=cov, identity=i)
        l = Layout(
            i,
            {r["device_id"]: r for r in d["devices"]},
            {c.device_id: c for c in cams},
            cov,
            {lid: x.geometry.stations()[-1] for lid, x in index.lanes.items()},
            e.profile_hash,
            n,
            folder,
        )
        t = load_graph(i, l)
        need(
            (len(t.lanes), len(t.devices), len(t.cameras), len(l.stations)) == EXPECTED[key],
            "canonical inventory",
        )
        m = PerceptionReadModel()
        m.connect()
        m.accept(
            dict(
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
            ),
            l,
        )
        p = t.project(m.projection())
        default = None
        for method in ("MULTISOURCE_BFS", "BALANCED_FRONTIER"):
            for budget in BUDGETS[s.map_id]:
                start = time.perf_counter()
                c = ClusterTopology(t, budget, method)
                elapsed = (time.perf_counter() - start) * 1000
                stats = c.stats()
                variants.append(
                    dict(
                        map_key=key,
                        primary_budget=budget,
                        **stats,
                        build_ms=elapsed,
                        scope="LOCAL_R2_STATIC",
                    )
                )
                expected = {
                    (x.from_lane, x.via_lane or x.to_lane)
                    for x in n.map.connections
                    if c.membership[x.from_lane] != c.membership[x.via_lane or x.to_lane]
                }
                need(
                    expected == {(x["from_lane"], x["to_lane"]) for x in c.boundaries.values()},
                    "native cut mismatch",
                )
                need(
                    set(c.membership) == set(t.lanes)
                    and sum(x["lane_count"] for x in c.clusters.values()) == len(t.lanes),
                    "membership inventory",
                )
                if budget == BUDGETS[s.map_id][1] and method == "BALANCED_FRONTIER":
                    default = c
        c = default
        stats = c.stats()
        need(
            (
                stats["clusters"],
                stats["components"],
                stats["boundaries"],
                stats["directed_adjacencies"],
            )
            == PILOT_EXPECTED[key],
            "partition differs from validated D1 evidence pilot",
        )
        need(ClusterTopology(t).cluster_hash == c.cluster_hash, "unstable partition")
        v = c.project(p)
        need(
            all(x["available_m"] == 0 and x["observed_lane_count"] == 0 for x in v["clusters"])
            and all(
                x["endpoint"]["count_visible"] is None for x in v["exchange"].messages.values()
            ),
            "no sample is not zero traffic",
        )
        dest = out / key
        dest.mkdir()
        csv_rows(
            dest / "clusters.csv",
            c.clusters.values(),
            [
                "cluster_id",
                "component",
                "seed_lane",
                "root_count",
                "lane_count",
                "eligible_lane_count",
                "eligible_m",
                "internal_lane_count",
                "residual_component",
            ],
        )
        csv_rows(
            dest / "cluster_membership.csv.gz",
            [
                dict(
                    lane_id=k,
                    cluster_id=v,
                    upstream_root=c.root[k],
                    internal=t.lanes[k]["internal"],
                )
                for k, v in sorted(c.membership.items())
            ],
            ["lane_id", "cluster_id", "upstream_root", "internal"],
        )
        csv_rows(
            dest / "cluster_adjacency.csv",
            c.adjacency,
            ["from_cluster", "to_cluster", "boundary_count"],
        )
        csv_rows(
            dest / "boundaries.csv",
            c.boundaries.values(),
            [
                "boundary_id",
                "from_cluster",
                "to_cluster",
                "from_lane",
                "to_lane",
                "upstream_observation_lane",
                "downstream_observation_lane",
            ],
        )
        csv_rows(
            dest / "logical_movements.csv.gz",
            c.logical_movements,
            ["from_lane", "to_lane", "via_lane", "from_cluster", "to_cluster"],
        )
        csv_rows(
            dest / "station_cluster_mapping.csv",
            c.station_mapping,
            ["station_id", "cluster_id", "service_lane_count", "relation_count"],
        )
        write(
            dest / "cluster-config.json",
            dict(
                schema_version=1,
                identity=c.identity,
                topology_hash=t.topology_hash,
                cluster_hash=c.cluster_hash,
                method=c.method,
                budget=c.budget,
                membership=c.membership,
                clusters=list(c.clusters.values()),
                boundaries=list(c.boundaries.values()),
                adjacency=c.adjacency,
                station_mapping=c.station_mapping,
            ),
        )
        summary[key] = dict(**stats, devices=len(t.devices), nominal_m=t.nominal_m)
        print(
            "[PASS]",
            key,
            stats["clusters"],
            "clusters",
            stats["boundaries"],
            "directed cuts",
            flush=True,
        )
    csv_rows(out / "partition-comparison.csv", variants, list(variants[0]))
    write(out / "cluster-summary.json", summary)
    write(
        out / "static-summary.json",
        dict(
            status="PASS",
            maps=len(summary),
            lanes=sum(x["lanes"] for x in summary.values()),
            devices=sum(x["devices"] for x in summary.values()),
            clusters=sum(x["clusters"] for x in summary.values()),
            boundaries=sum(x["boundaries"] for x in summary.values()),
            variants=len(variants),
        ),
    )


async def native(out):
    import uvicorn
    from cc_backend.api import Settings, create_app
    from simulator_ui.observer import Observer
    from simulator_ui.controller import WorkspaceController
    from core.traffic.sumo_adapter import SumoAdapter, SumoInstallation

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
    controller = WorkspaceController(
        {"m01": (s, n), "m04": (s2, n2)},
        lambda scenario, i: SumoAdapter(scenario, install, out / f"sumo-{i}.log"),
        "m01",
    )
    observer = Observer()
    checks = {}
    timeline = []
    boundary_samples = []
    owner_ms = []
    handoff_ms = []
    http_ms = []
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

    async def read(path="/api/v1/clusters/summary"):
        v, elapsed = await asyncio.to_thread(request, port, path)
        http_ms.append(dict(path=path, wall_ms=elapsed))
        return v

    async def until(pred, name, seconds=20, path="/api/v1/clusters/summary"):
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

    async def boundaries(label, p):
        b = await read("/api/v1/clusters/boundaries?limit=500")
        need(
            b["identity"] == p["identity"]
            and b["cluster_hash"] == p["cluster_hash"]
            and b["tick"] == p["tick"]
            and b["total"] == len(b["items"]),
            "boundary capture identity",
        )
        boundary_samples.extend(
            dict(label=label, run_id=b["identity"]["run_id"], tick=b["tick"], **x)
            for x in b["items"]
        )
        return b

    try:
        async with observer.listen(0) as obsport:
            cmd("start")
            await start_center(obsport)
            await until(
                lambda x: x["identity"] is not None and x["identity"]["map_id"] == s.map_id,
                "perception bootstrap",
                path="/api/v1/perception/snapshot",
            )
            await until(
                lambda x: x["identity"] is not None and x["identity"]["map_id"] == s.map_id,
                "graph bootstrap",
                path="/api/v1/graphs/summary",
            )
            p = await until(
                lambda x: x["identity"] is not None and x["identity"]["map_id"] == s.map_id,
                "cluster bootstrap",
            )
            ch = p["cluster_hash"]
            run = p["identity"]["run_id"]
            gate(
                "canonical_membership",
                p["stats"]["lanes"] == 8861
                and p["stats"]["clusters"] == 11
                and p["stats"]["boundaries"] == 281
                and sum(x["lane_count"] for x in p["clusters"]) == 8861,
            )
            gate(
                "initial_unknown",
                p["tick"] == 0
                and p["coverage"]["available_m"] == 0
                and all(x["quality"] == "UNKNOWN" for x in p["clusters"]),
            )
            q = await at(20, "before_event")
            q = await until(
                lambda x: x["tick"] is not None
                and x["tick"] >= 20
                and x["coverage"]["available_m"] > 0,
                "camera samples",
            )
            base = q["coverage"]["available_m"]
            cmd("pause")
            q = await until(lambda x: x["status"] == "PAUSED", "pause for scoped reads")
            gate(
                "native_coverage_conservation",
                abs(sum(x["available_m"] for x in q["clusters"]) - base) < 1e-5
                and abs(base - q["coverage"]["nominal_m"]) < 1e-5,
            )
            adj = await read("/api/v1/clusters/adjacency")
            ids = adj["cluster_ids"]
            gate(
                "directed_adjacency",
                sum(sum(r) for r in adj["boundary_counts"]) == 281
                and all(
                    adj["matrix"][ids.index(r["from_cluster"])][ids.index(r["to_cluster"])] == 1
                    for r in adj["items"]
                )
                and all(adj["matrix"][i][i] == 0 for i in range(len(ids))),
            )
            b = await boundaries("before_event", q)
            gate(
                "boundary_endpoint_scope",
                all(
                    x["upstream"]["sender_cluster"] == x["from_cluster"]
                    and x["upstream"]["receiver_cluster"] == x["to_cluster"]
                    and x["downstream"]["sender_cluster"] == x["to_cluster"]
                    and x["downstream"]["receiver_cluster"] == x["from_cluster"]
                    for x in b["items"]
                ),
            )
            endpoints = [x[k]["endpoint"] for x in b["items"] for k in ("upstream", "downstream")]
            gate(
                "unknown_boundary_not_zero",
                any(x["quality"] == "UNKNOWN" for x in endpoints)
                and all(
                    x["count_visible"] is None
                    for x in endpoints
                    if x["quality"] in ("UNKNOWN", "STALE")
                ),
            )
            gate(
                "no_inferred_movement_flow",
                all(
                    x[k]["movement_flow_vph"] is None
                    and x[k]["endpoint"]["receiving_flow_vph"] is None
                    for x in b["items"]
                    for k in ("upstream", "downstream")
                ),
            )
            m = (await read("/api/v1/clusters/stations"))["items"]
            row = next(
                x
                for x in m
                if any(
                    z["cluster_id"] == x["cluster_id"]
                    and z["inbound_count"] + z["outbound_count"] > 0
                    for z in q["clusters"]
                )
            )
            sid, cid = row["station_id"], row["cluster_id"]
            prefix = f"/api/v1/clusters/stations/{sid}/{cid}"
            local = await read(prefix + "/local?limit=500")
            received = await read(prefix + "/received?limit=500")
            gate(
                "station_scope",
                local["total"] == row["service_lane_count"]
                and local["scope"] == "LOCAL_STATION_OBSERVATION_ONLY"
                and received["total"] > 0
                and all(
                    x["receiver_cluster"] == cid and x["sender_cluster"] != cid
                    for x in received["items"]
                ),
            )
            try:
                await read("/api/v1/clusters/stations/not-a-station/" + cid + "/local")
                rejected = False
            except urllib.error.HTTPError as ex:
                rejected = ex.code == 404
            gate("foreign_station_rejected", rejected)
            page = await read("/api/v1/clusters/membership?offset=10&limit=5")
            gate(
                "bounded_pagination",
                page["total"] == 8861 and len(page["items"]) == 5 and page["cluster_hash"] == ch,
            )
            cmd("resume")
            q = await at(40, "event_active")
            gate(
                "announced_road_state",
                sum(x["restricted_lane_count"] for x in q["clusters"]) == len(plan["actions"])
                and q["cluster_hash"] == ch,
            )
            q = await at(120, "event_restored")
            gate(
                "announced_road_restore",
                sum(x["restricted_lane_count"] for x in q["clusters"]) == 0
                and q["cluster_hash"] == ch,
            )
            cmd("pause")
            q = await until(lambda x: x["status"] == "PAUSED", "pause for fault reads")
            r = max(
                (
                    x
                    for x in (await read("/api/v1/graphs/criticality"))["criticality"]["rows"]
                    if x["kind"] == "STATION"
                ),
                key=lambda x: x["lost_m"],
            )
            sid = r["resource_ids"][0]
            observer.perception.set_fault(sid, "LINK_OFFLINE")
            q = await until(
                lambda x: x["coverage"] is not None
                and abs(x["coverage"]["available_m"] - r["remaining_m"]) < 1e-5,
                "station loss",
            )
            timeline.append(dict(label="station_loss", **q))
            gate(
                "station_loss_conservation",
                q["cluster_hash"] == ch
                and abs(sum(x["available_m"] for x in q["clusters"]) - r["remaining_m"]) < 1e-5,
            )
            await boundaries("station_loss", q)
            cids = [x["cluster_id"] for x in m if x["station_id"] == sid]
            gate(
                "offline_station_no_received_messages",
                (await read(f"/api/v1/clusters/stations/{sid}/{cids[0]}/received"))["total"] == 0,
            )
            observer.perception.set_fault(sid, None)
            cmd("resume")
            q = await at(140, "station_recovery")
            gate(
                "station_recovery",
                abs(q["coverage"]["available_m"] - base) < 1e-5 and q["cluster_hash"] == ch,
            )
            cmd("pause")
            q = await until(lambda x: x["status"] == "PAUSED", "pause")
            await boundaries("station_recovery", q)
            await asyncio.sleep(0.4)
            z = await read()
            gate(
                "pause_identity",
                q["tick"] == z["tick"]
                and q["cluster_hash"] == z["cluster_hash"]
                and q["coverage"] == z["coverage"],
            )
            cmd("resume")
            cmd("reset")
            q = await until(lambda x: x["identity"] and x["identity"]["run_id"] != run, "reset")
            gate(
                "reset_isolation",
                q["tick"] == 0 and q["coverage"]["available_m"] == 0 and q["cluster_hash"] == ch,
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
                q["stats"]["lanes"] == 1610
                and q["stats"]["clusters"] == 5
                and q["stats"]["boundaries"] == 60
                and q["cluster_hash"] != ch,
            )
            q = await at(20, "m04_observed")
            gate(
                "m04_coverage_conservation",
                q["coverage"]["available_m"] > 0
                and abs(sum(x["available_m"] for x in q["clusters"]) - q["coverage"]["available_m"])
                < 1e-5,
            )
            cmd("pause")
            q = await until(lambda x: x["status"] == "PAUSED", "M04 capture pause")
            await boundaries("m04_observed", q)
            cmd("stop")
            await stop_center()
    finally:
        if task is not None:
            await stop_center()
        controller.close()
        with gzip.open(out / "cluster-timeline.jsonl.gz", "wt", encoding="utf-8") as f:
            for p in timeline:
                f.write(canonical(p) + "\n")
        with gzip.open(out / "boundary-observations.jsonl.gz", "wt", encoding="utf-8") as f:
            for b in boundary_samples:
                f.write(canonical(b) + "\n")
        csv_rows(out / "cluster-performance.csv", http_ms, ["path", "wall_ms"])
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
                cluster_http_p95_ms=p95(
                    [x["wall_ms"] for x in http_ms if x["path"].startswith("/api/v1/clusters")]
                ),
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
            cluster_http_p95_ms=p95(
                [x["wall_ms"] for x in http_ms if x["path"].startswith("/api/v1/clusters")]
            ),
            boundary_rows=len(boundary_samples),
            scope="HEADLESS_NATIVE_CLUSTER_API_LOGICAL_BOUNDARY_NOT_MOVEMENT_FLOW_OR_TWO_GUI_LOAD",
        ),
    )


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--mode", choices=["static", "native"], required=True)
    ns = a.parse_args()
    static(ns.out) if ns.mode == "static" else asyncio.run(native(ns.out))
