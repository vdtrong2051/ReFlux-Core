"""Managed product windows; use the accepted C3/C4 launchers without changing ownership."""

import argparse, asyncio, os, shutil, subprocess, sys, tempfile, threading, time, json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def notify(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


async def simulator(a, stop):
    from run_simulator_ui import serve_session, fixture_catalog, SumoInstallation, asset_check

    a.output.mkdir(parents=True, exist_ok=False)
    godot = Path(os.environ["REFLUX_GODOT_CONSOLE"]).resolve()
    install = SumoInstallation.from_environment()
    asset_check()
    from geometry_pipeline.map_packages import extend_catalog
    from scripts.generate_demand import extend_profiles
    from scripts.compile_events import extend_events

    catalog = extend_events(
        extend_profiles(extend_catalog(fixture_catalog(a.output / "fixtures", install)))
    )
    with tempfile.TemporaryDirectory(prefix="reflux-managed-") as temp:
        project = Path(temp) / "project"
        shutil.copytree(
            ROOT / "apps/urban-simulator/godot/rendering",
            project,
            ignore=shutil.ignore_patterns(".godot"),
        )
        with (a.output / "import.log").open("w", encoding="utf-8") as log:
            subprocess.run(
                [str(godot), "--headless", "--editor", "--path", str(project), "--import"],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=120,
            )
        if stop.is_set():
            return

        def ready():
            notify(a.ready, {"service": "simulator", "ready": True})

        await serve_session(
            a.output / "session",
            project,
            godot,
            install,
            catalog,
            "manual",
            "sandbox",
            a.size,
            a.observer_port,
            window_position="0,0",
            shutdown_event=stop,
            on_ready=ready,
            gui_mode="autostart" if a.auto_start else None,
        )


async def browser(a, stop):
    from verify_c4b_live import Browser

    # Reuse accepted App Mode/isolated profile, but do not enable acceptance tracing in product mode.
    b = Browser(a.output, a.port, tuple(map(int, a.size.split("x"))))
    b.url = f"http://127.0.0.1:{a.port}/"
    # Production UI lacks the acceptance probe; use explicit readiness expression in Browser.start.
    try:
        await b.start(require_probe=False)
        notify(a.ready, {"service": "browser", "ready": True})
        while not stop.is_set() and b.proc.poll() is None:
            await asyncio.sleep(0.2)
    finally:
        await b.stop()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("kind", choices=("simulator", "browser"))
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--ready", type=Path, required=True)
    p.add_argument("--port", type=int, default=8767)
    p.add_argument("--observer-port", type=int, default=8766)
    p.add_argument("--size", default="1280x720")
    p.add_argument("--auto-start", action="store_true")
    a = p.parse_args()
    stop = threading.Event()

    def listen():
        sys.stdin.readline()
        stop.set()

    threading.Thread(target=listen, daemon=True).start()
    asyncio.run(simulator(a, stop) if a.kind == "simulator" else browser(a, stop))


if __name__ == "__main__":
    main()
