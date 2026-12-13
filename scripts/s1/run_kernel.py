"""Unified local server/headless entry point, using A1's shared environment."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
]
from core.simulation.kernel import Kernel
from core.simulation.integrated import IntegratedKernel
from core.traffic.sumo_adapter import SumoAdapter, SumoInstallation
from geometry_pipeline.network import read_network
from core.simulation.service import SessionService

MAPS = {
    "m01": "dn-urban-arterial",
    "m02": "dn-hoaxuan-construction",
    "m03": "dn-hanriver-event",
    "m04": "dn-tuyloan-incident",
}


def make_kernel(
    key, out, *, seed=None, profile=None, policy=None, scenario=None, network_path=None
):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    real_map = scenario is None
    if real_map:
        folder = ROOT / "scenarios" / MAPS[key] / "r2"
        from geometry_pipeline.map_packages import load_package
        from core.infrastructure.catalog import map_identity, read_json
        from scripts.compile_infrastructure import OUT

        _, scenario, net = load_package(folder)
        expected = read_json(OUT / (key + ".json"))["map_identity"]
        actual = map_identity(net)
        differences = {
            name: {"catalog": expected.get(name), "kernel": value}
            for name, value in actual.items()
            if expected.get(name) != value
        }
        if differences:
            raise ValueError(
                "R2 catalog identity mismatch: " + json.dumps(differences, sort_keys=True)
            )
    else:
        net = read_network(network_path, scenario.map_id, scenario.map_revision)
    if seed is not None:
        scenario = replace(scenario, seed=seed)
    if profile is not None:
        scenario = replace(scenario, demand_profile=profile)
    install = SumoInstallation.from_environment()
    index = 0

    def factory(s):
        nonlocal index
        index += 1
        return SumoAdapter(s, install, out / f"sumo-{index}.log")

    if real_map:
        from core.simulation.perception_pipeline import PerceptionPipeline

        return IntegratedKernel(
            key,
            scenario,
            net.map.content_hash(),
            net.geometry_hash(),
            net.raw_sha256,
            factory,
            out / "commands.sqlite",
            policy=policy,
            pipeline_factory=PerceptionPipeline,
        )
    return Kernel(
        key,
        scenario,
        net.map.content_hash(),
        net.geometry_hash(),
        net.raw_sha256,
        factory,
        out / "commands.sqlite",
        policy=policy,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--map", choices=MAPS, default="m02")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--headless", type=int)
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--seed", type=int)
    parser.add_argument(
        "--profile",
        choices=["probe", "pilot", "low", "normal", "peak", "saturated"]
        + [
            f"c2-{c}-{a}"
            for c in ("urban", "construction", "diff", "flood", "highway", "demo")
            for a in ("b0", "event")
        ],
    )
    parser.add_argument("--manual-clock", action="store_true")
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--active-file", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if out.is_relative_to(ROOT):
        parser.error("Runtime output must be outside Git workspace")
    policy = None
    if args.policy:
        from shared.contracts.control_v1 import validate_policy

        policy = validate_policy(json.loads(args.policy.read_text(encoding="utf-8-sig")))
    if args.headless is not None:
        if not 1 <= args.headless <= 1000000:
            parser.error("headless ticks out of range")
        k = make_kernel(args.map, out, seed=args.seed, profile=args.profile, policy=policy)
        try:
            k.action("start")
            for _ in range(args.headless):
                k.advance()
            print(json.dumps(k.view("truth"), ensure_ascii=True))
        finally:
            k.close()
        return
    import uvicorn
    from adapters.websocket.api import create_app

    admin = os.environ.get("REFLUX_S1_ADMIN_TOKEN") or secrets.token_urlsafe(24)
    obs = os.environ.get("REFLUX_S1_OBSERVER_TOKEN") or secrets.token_urlsafe(24)
    if admin == obs:
        raise ValueError("Use distinct tokens")
    roles = {
        admin: dict(audience="truth", actor="ioc", admin=True),
        obs: dict(audience="observation", actor="observer", admin=False),
    }
    if not os.environ.get("REFLUX_S1_ADMIN_TOKEN"):
        print("Urban token:", admin, flush=True)
    if not os.environ.get("REFLUX_S1_OBSERVER_TOKEN"):
        print("Command Center token:", obs, flush=True)
    server = None

    def shutdown():
        server.should_exit = True

    app = create_app(
        SessionService(
            lambda: make_kernel(args.map, out, seed=args.seed, profile=args.profile, policy=policy),
            live=not args.manual_clock,
        ),
        roles,
        root=ROOT,
        shutdown=shutdown,
    )
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=args.port,
            ws_max_size=8192,
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    )
    active = args.active_file.resolve() if args.active_file else None
    if active and active.is_relative_to(ROOT):
        parser.error("Active file must be outside Git workspace")
    if active:
        active.parent.mkdir(parents=True, exist_ok=True)
        with active.open("x", encoding="utf-8") as f:
            json.dump(dict(pid=os.getpid(), port=args.port, token=admin, out=str(out)), f)
    try:
        print(f"Urban: http://127.0.0.1:{args.port}/urban/", flush=True)
        print(f"Command Center: http://127.0.0.1:{args.port}/command/", flush=True)
        server.run()
        if not server.started:
            raise RuntimeError("API server did not start")
    finally:
        if active:
            active.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
