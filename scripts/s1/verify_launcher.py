"""Real child API process, two authenticated WS clients, graceful stop and no stale run."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from urllib.request import Request, urlopen


def need(ok, msg):
    if not ok:
        raise AssertionError(msg)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--out", type=Path, required=True)
    args = a.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    admin = secrets.token_urlsafe(24)
    observer = secrets.token_urlsafe(24)
    active = out / "active.json"
    env = {**os.environ, "REFLUX_S1_ADMIN_TOKEN": admin, "REFLUX_S1_OBSERVER_TOKEN": observer}

    def get(path, token=admin, method="GET"):
        with urlopen(
            Request(base + path, method=method, headers={"X-Reflux-Token": token}), timeout=25
        ) as r:
            return json.load(r)

    with (out / "server.log").open("wb") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "scripts.s1.run_kernel",
                "--map",
                "m02",
                "--profile",
                "probe",
                "--port",
                str(port),
                "--out",
                str(out / "run"),
                "--active-file",
                str(active),
                "--manual-clock",
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
        )
        stopped = False
        try:
            end = time.monotonic() + 35
            while time.monotonic() < end:
                need(proc.poll() is None, "server process exited")
                try:
                    if get("/health")["status"] == "READY":
                        break
                except OSError:
                    time.sleep(0.2)
            else:
                raise RuntimeError("server startup timeout")
            need(active.exists(), "active marker missing")
            get("/api/v1/session/start", method="POST")
            get("/api/v1/session/pause", method="POST")
            for _ in range(15):
                get("/api/v1/session/step", method="POST")

            async def clients():
                from websockets.asyncio.client import connect

                uri = f"ws://127.0.0.1:{port}/ws/session"
                async with (
                    connect(uri, max_size=8 * 1024 * 1024, open_timeout=10, proxy=None) as urban,
                    connect(uri, max_size=8 * 1024 * 1024, open_timeout=10, proxy=None) as center,
                ):
                    await urban.send(json.dumps({"token": admin}))
                    await center.send(json.dumps({"token": observer}))
                    u, c = await asyncio.wait_for(asyncio.gather(urban.recv(), center.recv()), 30)
                    u = json.loads(u)
                    c = json.loads(c)
                    need(
                        u["session"] == c["session"] and u["session"]["tick"] == 15,
                        "clients diverged",
                    )
                    need(
                        "traffic" in u
                        and "traffic" not in c
                        and c["observation"]["status"] == "AVAILABLE",
                        "client projection",
                    )
                    page = await asyncio.to_thread(
                        get, "/api/v1/observation/stations?limit=5", observer
                    )
                    need(
                        page["total"] > 0 and page["identity"]["run_id"] == c["session"]["run_id"],
                        "station page mismatch",
                    )
                    old = c["session"]["run_id"]
                    await asyncio.to_thread(get, "/api/v1/session/reset", admin, "POST")
                    for _ in range(25):
                        r = json.loads(await asyncio.wait_for(center.recv(), 10))
                        if r["session"]["run_id"] != old:
                            need(
                                r["session"]["tick"] == 0
                                and r["observation"]["identity"]["run_id"]
                                == r["session"]["run_id"],
                                "reset observation mismatch",
                            )
                            return {
                                "old": old,
                                "new": r["session"]["run_id"],
                                "tick": 15,
                                "stations": page["total"],
                            }
                    raise AssertionError("client reset not observed")

            result = asyncio.run(clients())
            get("/api/v1/shutdown", method="POST")
            proc.wait(timeout=30)
            stopped = True
            need(proc.returncode == 0 and not active.exists(), "server cleanup")
            result["cleanup"] = True
            result["exit"] = proc.returncode
            (out / "launcher.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
            print("[PASS] native two-client launcher", flush=True)
        finally:
            if not stopped and proc.poll() is None:
                try:
                    get("/api/v1/shutdown", method="POST")
                    proc.wait(timeout=20)
                except Exception:
                    proc.terminate()
                    proc.wait(timeout=10)


if __name__ == "__main__":
    main()
