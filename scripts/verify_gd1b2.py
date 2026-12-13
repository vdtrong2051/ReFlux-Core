"""Native B2 acceptance, not a B0 calibration or GD0 performance replay."""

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
    from shared.geospatial.map_model import MapDefinition

    catalog = extend_catalog({})
    req(set(catalog) >= {"m01", "m02", "m03"}, "missing real maps")
    result = {}
    for key in ("m02", "m03"):
        scenario, n = catalog[key]
        m = n.map
        folder = scenario.config_file.parent
        geom = build_geometry(n)
        heads = signal_heads(folder / "network.net.xml", m.georeference)
        req(MapDefinition(m.to_dict()).content_hash() == m.content_hash(), "map roundtrip")
        LaneSpatialIndex(m)
        ws = WorkspaceController(catalog, lambda *_: None, key)
        viewer = len(
            json.dumps(ws.map_message(), separators=(",", ":"), allow_nan=False).encode("utf-8")
        )
        observer = check_observer(n, heads)
        req(viewer <= MAX_BYTES and observer <= MAX_BYTES, "payload bound")
        req(heads and ws.urban["world_kind"] == "real_l1", "signal/geometry scope")
        req(not read(folder / "elevation.json")["grade_failures"], "grade separation")
        req(
            math.dist(
                m.georeference.godot_to_sumo(m.georeference.sumo_to_godot(m.junctions[0].position)),
                m.junctions[0].position,
            )
            <= 0.1,
            "CRS axes",
        )
        result[key] = dict(
            map_id=m.map_id,
            map_hash=m.content_hash(),
            geometry_hash=n.geometry_hash(),
            lanes=len(m.lanes),
            connections=len(m.connections),
            heads=len(heads),
            observer_bytes=observer,
            viewer_bytes=viewer,
            triangles=sum(len(x["vertices"]) // 3 for x in geom["surfaces"]),
        )
    req(result["m02"]["map_hash"] != result["m03"]["map_hash"], "duplicate map identity")
    write(out / "static-maps.json", result)


def native(out, install):
    from core.traffic.sumo_adapter import SumoAdapter

    catalog = extend_catalog({})
    for key in ("m02", "m03"):
        folder = out / key
        folder.mkdir()
        s, n = catalog[key]
        pkg = s.config_file.parent
        count = len(ET.parse(pkg / "demand.rou.xml").getroot().findall("vehicle"))
        req(count >= 2, "missing probes")
        adapter = SumoAdapter(s, install, folder / "projection.log")
        err = 0.0
        try:
            adapter.open()
            for j in n.map.junctions[:: max(1, len(n.map.junctions) // 40)]:
                x, y = j.position[:2]
                lon, lat = adapter.conn.simulation.convertGeo(x, y)
                a, b = adapter.conn.simulation.convertGeo(lon, lat, fromGeo=True)
                err = max(err, math.hypot(x - a, y - b))
            req(err <= 0.1, "native projection")
        finally:
            adapter.close()
        run(
            [
                install.sumo,
                "-c",
                s.config_file,
                "--seed",
                "101",
                "--step-length",
                "0.1",
                "--end",
                "360",
                "--summary-output",
                folder / "summary.xml",
                "--tripinfo-output",
                folder / "tripinfo.xml",
                "--no-step-log",
                "true",
            ],
            folder / "sumo.log",
            75,
        )
        last = ET.parse(folder / "summary.xml").getroot().findall("step")[-1].attrib
        trips = ET.parse(folder / "tripinfo.xml").getroot().findall("tripinfo")
        req(
            all(int(last[x]) == count for x in ("loaded", "inserted", "arrived"))
            and len(trips) == count,
            "not all probe vehicles arrived " + key,
        )
        req(
            all(int(last.get(x, -1)) == 0 for x in ("collisions", "teleports", "discarded")),
            "collision/teleport/discard " + key,
        )
        req(
            not any(
                x in (folder / "sumo.log").read_text(encoding="utf-8", errors="replace").lower()
                for x in ("teleporting vehicle", "collision at", "error:")
            ),
            "native error log",
        )
        write(
            folder / "native-summary.json",
            dict(status="PASS", last=last, trips=count, projection_roundtrip_m=err),
        )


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
        # Native GUI has an explicit B2 test mode; no legacy 600-tick or mixed-class gate is reused as evidence.
        task = asyncio.create_task(
            serve_session(
                session,
                project,
                godot,
                install,
                catalog,
                "manual",
                "m02",
                "1280x720",
                obs,
                gui_mode="gd1b2",
            )
        )
        for tag, key in (("m02", "m02"), ("m03", "m03"), ("return", "m02")):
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
                scope="M02/M03 functional smoke, not sustained FPS benchmark",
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
