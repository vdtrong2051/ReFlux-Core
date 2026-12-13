"""Native B1 acceptance, not a B0 calibration or GD0 performance replay."""

import argparse, asyncio, contextlib, json, math, os, shutil, statistics, subprocess, sys, time, traceback, xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "scripts"),
]
from geometry_pipeline.map_packages import load_package, extend_catalog, check_observer
from geometry_pipeline.mesh import build_geometry
from urban_world.live import signal_heads
from simulator_ui.controller import WorkspaceController
from run_simulator_ui import fixture_catalog, serve_session, SumoInstallation, asset_check
from verify_c4a_live import api, free_port
from verify_c4b_live import Browser
from shared.contracts.observer_v1 import MAX_BYTES, encode_wire
from shared.geospatial.geometry import PointConnector
from shared.geospatial.spatial import LaneSpatialIndex

PACKAGE = ROOT / "scenarios/dn-urban-arterial/r1"


def req(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def write(p, x):
    p.write_text(json.dumps(x, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def run(args, log, timeout=90):
    with log.open("w", encoding="utf-8") as f:
        subprocess.run(
            [str(x) for x in args], stdout=f, stderr=subprocess.STDOUT, check=True, timeout=timeout
        )


def static(out):
    m, s, n = load_package(PACKAGE)
    map_ = n.map
    pc = [l for l in map_.lanes if isinstance(l.geometry, PointConnector)]
    req(len(pc) == 76, "point connector count drift")
    req(
        len(map_.lanes) == 9114 and len(map_.connections) == 11579,
        "native lane or connection count drift",
    )
    req(len(map_.roads) == 7211 and len(map_.junctions) == 1918, "map inventory drift")
    # Same exact topology and preserved native logical lengths, strict point exception.
    from shared.geospatial.map_model import MapDefinition

    req(
        MapDefinition(map_.to_dict()).content_hash() == map_.content_hash(),
        "map roundtrip/hash mismatch",
    )
    LaneSpatialIndex(map_)
    geom = build_geometry(n)
    heads = signal_heads(s.config_file.parent / "network.net.xml", map_.georeference)
    req(len(heads) == 393, "signal link count drift")
    observer = check_observer(n, heads)
    ws = WorkspaceController({m["key"]: (s, n)}, lambda *_: None, m["key"])
    message = ws.map_message()
    viewer = len(json.dumps(message, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    req(viewer <= MAX_BYTES, "viewer wire bound")
    req(
        geom["map_hash"] == map_.content_hash() and geom["geometry_hash"] == n.geometry_hash(),
        "geometry identity",
    )
    req(ws.urban["building_count"] == 0 and ws.urban["world_kind"] == "real_l1", "L1 scope")
    # CRS and render round trips: verify numeric coordinate conversions on all junctions.
    ref = map_.georeference
    err = max(
        math.dist(j.position, ref.godot_to_sumo(ref.sumo_to_godot(j.position)))
        for j in map_.junctions
    )
    req(err <= 0.1, "render roundtrip")
    result = dict(
        status="PASS",
        map_hash=map_.content_hash(),
        geometry_hash=n.geometry_hash(),
        lanes=len(map_.lanes),
        connectors=len(pc),
        connections=len(map_.connections),
        signal_heads=len(heads),
        triangles=sum(len(v["vertices"]) // 3 for v in geom["surfaces"]),
        observer_bytes=observer,
        viewer_bytes=viewer,
        roundtrip_m=err,
        projection_roundtrip_status="native stage",
        scope="L1 representative only",
    )
    write(out / "static-map.json", result)
    return result


def native(out, install):
    # Native projection through TraCI (SUMO owns PROJ; no unpinned pyproj).
    from core.traffic.sumo_adapter import SumoAdapter

    _, scenario, network = load_package(PACKAGE)
    adapter = SumoAdapter(scenario, install, out / "projection-sumo.log")
    error = 0.0
    try:
        adapter.open()
        for j in network.map.junctions[:: max(1, len(network.map.junctions) // 40)]:
            x, y = j.position[:2]
            lon, lat = adapter.conn.simulation.convertGeo(x, y)
            x2, y2 = adapter.conn.simulation.convertGeo(lon, lat, fromGeo=True)
            error = max(error, math.hypot(x2 - x, y2 - y))
        req(error <= 0.1, "native CRS roundtrip")
    finally:
        adapter.close()
    # Fresh native run is necessary because elevation and one lane shape changed.
    args = [
        install.sumo,
        "-c",
        PACKAGE / "simulation.sumocfg",
        "--seed",
        "101",
        "--step-length",
        "0.1",
        "--end",
        "180",
        "--summary-output",
        out / "summary.xml",
        "--tripinfo-output",
        out / "tripinfo.xml",
        "--no-step-log",
        "true",
    ]
    run(args, out / "native-sumo.log", 60)
    last = ET.parse(out / "summary.xml").getroot().findall("step")[-1].attrib
    trips = ET.parse(out / "tripinfo.xml").getroot().findall("tripinfo")
    req(
        int(last["loaded"]) == 6
        and int(last["inserted"]) == 6
        and int(last["arrived"]) == 6
        and len(trips) == 6,
        "six native trips must arrive",
    )
    req(
        int(last.get("collisions", -1)) == 0
        and int(last.get("teleports", -1)) == 0
        and int(last.get("discarded", -1)) == 0,
        "collision/teleport/discard",
    )
    log = (out / "native-sumo.log").read_text(encoding="utf-8", errors="replace").lower()
    req(
        not any(x in log for x in ("teleporting vehicle", "collision at", "error:")),
        "native error log",
    )
    write(
        out / "native-summary.json",
        dict(status="PASS", last=last, trips=len(trips), projection_roundtrip_m=error),
    )
    return last


async def live(out, install):
    # Fresh external DB and loopback ports; never reuse operator credentials, registry or policy.
    for key in ("REFLUX_D1_ACCESS", "REFLUX_D2_POLICY"):
        os.environ.pop(key, None)
    godot = Path(os.environ["REFLUX_GODOT_CONSOLE"]).resolve()
    asset_check()
    port, obs = free_port(), free_port()
    req(port != obs, "port collision")
    out.mkdir(parents=True, exist_ok=False)
    serverlog = (out / "backend.log").open("w", encoding="utf-8")
    p = None
    browser = None
    task = None
    trace = []
    try:
        p = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "scripts/run_command_center.py"),
                "--database",
                str(out / "registry.sqlite3"),
                "--port",
                str(port),
                "--observer-port",
                str(obs),
                "--frontend",
                str(ROOT / "apps/command-center/frontend/dist"),
                "--stdin-shutdown",
            ],
            stdin=subprocess.PIPE,
            stdout=serverlog,
            stderr=subprocess.STDOUT,
        )
        until = time.monotonic() + 15
        while time.monotonic() < until:
            req(p.poll() is None, "backend exited")
            try:
                if api(port, "/ready")["status"] == "ready":
                    break
            except Exception:
                pass
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError("backend readiness timeout")
        browser = Browser(out / "browser", port, (1280, 720))
        browser.url = f"http://127.0.0.1:{port}/"
        await browser.start(require_probe=False)
        project = out / "godot-project"
        shutil.copytree(
            ROOT / "apps/urban-simulator/godot/rendering",
            project,
            ignore=shutil.ignore_patterns(".godot"),
        )
        await asyncio.to_thread(
            run,
            [godot, "--headless", "--editor", "--path", project, "--import"],
            out / "godot-import.log",
            120,
        )
        req(
            not any(
                x in (out / "godot-import.log").read_text(encoding="utf-8", errors="replace")
                for x in ("SCRIPT ERROR", "Parse Error", "Failed to load resource")
            ),
            "Godot import error",
        )
        from urban_world.world import write_fixture
        from urban_world.live import mixed_routes
        from geometry_pipeline.network import read_network

        sandbox = write_fixture(out / "fixtures" / "sandbox", install)
        mixed_routes(sandbox.config_file.parent / "routes.rou.xml")
        catalog = extend_catalog(
            {
                "sandbox": (
                    sandbox,
                    read_network(
                        sandbox.config_file.parent / "sandbox.net.xml",
                        sandbox.map_id,
                        sandbox.map_revision,
                    ),
                )
            }
        )
        session = out / "session"
        # Native GUI has an explicit B1 test mode; no legacy 600-tick or mixed-class gate is reused as evidence.
        task = asyncio.create_task(
            serve_session(
                session,
                project,
                godot,
                install,
                catalog,
                "manual",
                "m01",
                "1280x720",
                obs,
                gui_mode="gd1b1",
            )
        )
        for tag, key in (("m01", "m01"), ("m00", "sandbox"), ("return", "m01")):
            marker = session / ("phase-" + tag + ".json")
            until = time.monotonic() + 55
            while time.monotonic() < until:
                if task.done():
                    await task
                    raise RuntimeError("Godot finished before " + tag)
                try:
                    phase = read(marker)
                    break
                except (FileNotFoundError, json.JSONDecodeError):
                    await asyncio.sleep(0.1)
            else:
                raise RuntimeError("Godot phase timeout " + tag)
            req(
                phase["scenario"] == key and phase["run_id"] and phase["vehicles"] > 0,
                "invalid GUI phase " + tag,
            )
            expected = catalog[key][1].map
            req(phase["map_hash"] == expected.content_hash(), "Godot map identity")
            until = time.monotonic() + 12
            while time.monotonic() < until:
                try:
                    status = await asyncio.to_thread(api, port, "/api/v1/status")
                    message = await asyncio.to_thread(api, port, "/api/v1/map")
                    m = message["map"]
                    if (
                        status["state"] == "Running"
                        and status["run_id"] == phase["run_id"]
                        and status["tick"] >= phase["tick"]
                        and m["map_hash"] == phase["map_hash"]
                        and m["geometry_hash"] == phase["geometry_hash"]
                    ):
                        break
                except (OSError, KeyError, TypeError, AssertionError):
                    pass
                await asyncio.sleep(0.15)
            else:
                raise RuntimeError("CC observer map/run mismatch " + tag)
            expr = (
                "document.querySelector('.map-header p')?.textContent?.includes("
                + json.dumps(expected.map_id)
                + ") && document.querySelectorAll('canvas').length>0 && Number(document.querySelector('[data-testid=vehicle-count]')?.textContent)>0"
            )
            await browser.wait(expr, timeout=8)
            await browser.screenshot(out / f"cc-{tag}.png")
            trace.append(
                dict(
                    phase=phase,
                    status=status,
                    observed_map_id=m["map_id"],
                    observed_hash=m["map_hash"],
                )
            )
            write(out / "cc-trace.json", trace)
            (session / ("ack-" + tag)).write_text("ok", encoding="ascii")
        server = await asyncio.wait_for(task, 30)
        task = None
        ui = read(session / "ui.json")
        req(ui["status"] == "PASS" and len(trace) == 3, "GUI/CC acceptance incomplete")
        req(
            len({x["phase"]["run_id"] for x in trace}) == 3
            and trace[0]["observed_hash"] == trace[2]["observed_hash"] != trace[1]["observed_hash"],
            "map switch identity",
        )
        steps = sorted(server["steps_ms"])
        req(bool(steps), "no native steps")
        p95 = steps[max(0, math.ceil(len(steps) * 0.95) - 1)]
        req(p95 <= 100, "SUMO step p95 exceeds 100 ms")
        req(
            len(server["adapters"]) == 3
            and all(
                x["exit"] == 0 and x["process_closed"] and not x["forced"]
                for x in server["adapters"]
            ),
            "native process cleanup",
        )
        write(
            out / "live-report.json",
            dict(
                status="PASS",
                steps=len(steps),
                p95_step_ms=p95,
                checks=ui["checks"],
                map_switches=2,
                scope="functional smoke, not sustained FPS benchmark",
            ),
        )
    finally:
        if task is not None:
            # serve_session cleans its owned process in its finally path.
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        try:
            if browser is not None:
                await browser.stop()
        finally:
            try:
                if p is not None:
                    if p.poll() is None:
                        p.stdin.write(b"stop\n")
                        p.stdin.flush()
                        p.stdin.close()
                    try:
                        code = await asyncio.to_thread(p.wait, 12)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        await asyncio.to_thread(p.wait, 5)
                        raise RuntimeError("backend forced shutdown")
                    req(code == 0, "backend exit")
            finally:
                serverlog.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--stage", choices=("static", "native", "live", "all"), default="all")
    a = ap.parse_args()
    out = a.output.resolve()
    req(not out.is_relative_to(ROOT), "external evidence required")
    out.mkdir(parents=True, exist_ok=False)
    try:
        install = SumoInstallation.from_environment()
        if a.stage in ("static", "all"):
            static(out)
        if a.stage in ("native", "all"):
            native(out, install)
        if a.stage in ("live", "all"):
            asyncio.run(live(out / "live", install))
        write(out / "status.json", dict(status="PASS", stage=a.stage))
    except BaseException:
        (out / "traceback.txt").write_text(traceback.format_exc(), encoding="utf-8")
        write(out / "status.json", dict(status="FAIL", stage=a.stage))
        raise


if __name__ == "__main__":
    main()
