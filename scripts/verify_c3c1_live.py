"""Live one-viewer smoke test. No mock substitution or scalability claim."""

import argparse, contextlib, json, os, shutil, subprocess, sys, tempfile, threading, time, traceback, hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend"), str(ROOT / "scripts")]
from verify_native_traffic import make_fixture
from core.traffic.sumo_adapter import SumoInstallation, SumoAdapter
from core.traffic.runtime import SimulationRuntime
from geometry_pipeline.network import read_network
from geometry_pipeline.mesh import build_geometry
from render_stream.frames import FrameEncoder, LatestFrame


def gate(ok, name):
    if not ok:
        raise AssertionError(name)
    print("[PASS] " + name, flush=True)


def run(out):
    import websockets
    from websockets.sync.server import serve

    gate(websockets.__version__ == "16.1.1", "C3C1-L01 locked WebSocket dependency")
    godot = Path(os.environ["REFLUX_GODOT_CONSOLE"]).resolve()
    version = subprocess.check_output([str(godot), "--version"], text=True, timeout=15).strip()
    gate(version.startswith("4.7.2."), "C3C1-L02 Godot 4.7.2")
    m = json.loads((ROOT / "third_party/kenney-car-kit.json").read_text(encoding="utf-8"))
    for x in m["files"]:
        gate(
            hashlib.sha256((ROOT / m["destination"] / x["path"]).read_bytes()).hexdigest()
            == x["sha256"],
            "C3C1-L03 pinned " + x["path"],
        )
    install = SumoInstallation.from_environment()
    scenario = make_fixture(out / "fixture", install)
    network = read_network(out / "fixture/cross.net.xml", scenario.map_id, scenario.map_revision)
    geometry = build_geometry(network)
    (out / "geometry.json").write_text(json.dumps(geometry), encoding="utf-8")
    enc = FrameEncoder(network)
    mail = LatestFrame()
    connected = threading.Event()
    ack = threading.Event()
    errors = []
    client_lock = threading.Lock()
    sent = []
    ticks = 300

    def handler(ws):
        if not client_lock.acquire(blocking=False):
            ws.close(code=1008, reason="one viewer")
            return
        try:
            if connected.is_set():
                ws.close(code=1008, reason="one session")
                return
            connected.set()
            seq = 0
            while True:
                item = mail.read_after(seq, timeout=5)
                if item is None:
                    if mail.closed:
                        return
                    continue
                seq, text = item
                ws.send(text)
                data = json.loads(text)
                sent.append(data["tick"])
                if data["complete"]:
                    response = json.loads(ws.recv(timeout=5))
                    if response == {"received_tick": ticks, "run_id": data["run_id"]}:
                        ack.set()
                    else:
                        errors.append("invalid final acknowledgement")
                    return
        except Exception as e:
            errors.append(repr(e))
        finally:
            client_lock.release()

    adapters = []

    def factory(s):
        a = SumoAdapter(s, install, out / "sumo.log")
        adapters.append(a)
        return a

    runtime = SimulationRuntime(scenario, factory)
    with tempfile.TemporaryDirectory(prefix="reflux-c3c1-") as temp:
        project = Path(temp) / "project"
        shutil.copytree(
            ROOT / "apps/urban-simulator/godot/rendering",
            project,
            ignore=shutil.ignore_patterns(".godot"),
        )
        with (out / "godot-import.log").open("w", encoding="utf-8") as log:
            subprocess.run(
                [str(godot), "--headless", "--editor", "--path", str(project), "--import"],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=90,
            )
        import_log = (out / "godot-import.log").read_text(encoding="utf-8", errors="replace")
        gate(
            not any(
                x in import_log
                for x in ("SCRIPT ERROR", "Parse Error", "Failed to load resource", "ERROR:")
            ),
            "C3C1-L04 clean asset import",
        )
        with serve(handler, "127.0.0.1", 0, close_timeout=2, ping_interval=10) as server:
            port = server.socket.getsockname()[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            proc = None
            timer = None

            def watchdog():
                for a in adapters:
                    if a.proc is not None and a.proc.poll() is None:
                        a.forced_shutdown = True
                        with contextlib.suppress(OSError):
                            a.proc.kill()

            try:
                with (out / "godot-runtime.log").open("w", encoding="utf-8") as log:
                    proc = subprocess.Popen(
                        [
                            str(godot),
                            "--path",
                            str(project),
                            "--",
                            str(out / "geometry.json"),
                            f"ws://127.0.0.1:{port}",
                            str(out / "godot-report.json"),
                        ],
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
                    gate(connected.wait(20), "C3C1-L05 Godot connected")
                    timer = threading.Timer(80, watchdog)
                    timer.daemon = True
                    timer.start()
                    runtime.start()
                    t0 = time.monotonic()
                    peak = 0
                    with (out / "frames.jsonl").open("w", encoding="utf-8") as trace:
                        for i in range(1, ticks + 1):
                            if proc.poll() is not None:
                                raise RuntimeError("Godot exited before stream completed")
                            delay = t0 + i * 0.1 - time.monotonic()
                            if delay > 0:
                                time.sleep(delay)
                            snap = runtime.step()
                            if snap.engine.unavailable:
                                raise RuntimeError("SUMO unavailable vehicle state")
                            peak = max(peak, len(snap.engine.vehicles))
                            frame = enc.encode(snap, complete=i == ticks)
                            trace.write(frame + "\n")
                            mail.publish(frame)
                    gate(ack.wait(8), "C3C1-L06 final frame acknowledged")
                    gate(proc.wait(timeout=15) == 0, "C3C1-L07 Godot clean exit")
            finally:
                mail.close()
                try:
                    runtime.stop()
                finally:
                    if timer:
                        timer.cancel()
                    if proc is not None and proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)
                    server.shutdown()
                    thread.join(timeout=5)
            gate(not errors and not thread.is_alive(), "C3C1-L08 WebSocket lifecycle clean")
    r = json.loads((out / "godot-report.json").read_text(encoding="utf-8"))
    log = (out / "godot-runtime.log").read_text(encoding="utf-8", errors="replace")
    gate(
        not any(x in log for x in ("SCRIPT ERROR", "Parse Error", "ERROR:")),
        "C3C1-L09 runtime log clean",
    )
    gate(
        r["status"] == "PASS"
        and r["last_tick"] == ticks
        and r["run_id"] == runtime.snapshot.session.run_id
        and r["geometry_hash"] == geometry["geometry_hash"],
        "C3C1-L10 frame identity",
    )
    gate(
        r["received"] >= ticks * 0.95
        and r["received"] <= len(sent) <= ticks
        and r["max_cars"] == peak
        and r["moving"]
        and peak > 0,
        "C3C1-L11 moving real vehicles / delivery >=95%",
    )
    gate(
        all(abs(a - b) < 0.002 for a, b in zip(r["asset_bounds"], [1.5, 1.3, 2.55])),
        "C3C1-L12 original sedan bounds match B07",
    )
    gate(
        adapters[0].exit_code == 0 and not adapters[0].forced_shutdown,
        "C3C1-L13 SUMO clean shutdown",
    )
    return {
        "status": "PASS",
        "ticks": ticks,
        "sent": len(sent),
        "received": r["received"],
        "peak_vehicles": peak,
        "asset_bounds": r["asset_bounds"],
        "geometry_hash": geometry["geometry_hash"],
        "sumo_exit": adapters[0].exit_code,
        "visual_review": "PENDING",
        "scope": "16-car live smoke, not MultiMesh or benchmark",
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    out = args.output.resolve()
    if out.is_relative_to(ROOT):
        raise ValueError("evidence outside repo required")
    out.mkdir(parents=True, exist_ok=False)
    try:
        r = run(out)
    except Exception as e:
        traceback.print_exc()
        r = {"status": "FAIL", "error": repr(e)}
    (out / "runtime_report.json").write_text(json.dumps(r, indent=2), encoding="utf-8")
    print(json.dumps(r, indent=2))
    return 0 if r["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
