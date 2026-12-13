"""Run the S1 API or headless simulation on the same kernel using A1's environment."""

import argparse
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
]
from core.simulation.kernel import Kernel
from core.traffic.scenario import Scenario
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
    if scenario is None:
        folder = ROOT / "scenarios" / MAPS[key] / "r2"
        scenario = Scenario.load(folder / "scenario.json")
        network_path = folder / "network.net.xml"
    if seed is not None:
        scenario = replace(scenario, seed=seed)
    if profile is not None:
        scenario = replace(scenario, demand_profile=profile)
    net = read_network(network_path, scenario.map_id, scenario.map_revision)
    install = SumoInstallation.from_environment()
    index = 0

    def factory(s):
        nonlocal index
        index += 1
        return SumoAdapter(s, install, out / f"sumo-{index}.log")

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
    p = argparse.ArgumentParser()
    p.add_argument("--map", choices=MAPS, default="m02")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--headless", type=int)
    p.add_argument("--port", type=int, default=8767)
    p.add_argument("--seed", type=int)
    p.add_argument("--profile", choices=["probe", "pilot", "low", "normal", "peak", "saturated"])
    p.add_argument("--manual-clock", action="store_true")
    args = p.parse_args()
    out = args.out.resolve()
    if out.is_relative_to(ROOT):
        p.error("Runtime output must be outside Git workspace")
    if args.headless is not None:
        if not 1 <= args.headless <= 1000000:
            p.error("headless ticks out of range")
        k = make_kernel(args.map, out, seed=args.seed, profile=args.profile)
        try:
            k.action("start")
            for _ in range(args.headless):
                k.advance()
            print(json.dumps(k.view("truth"), ensure_ascii=True))
        finally:
            k.close()
    else:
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
        # Token printed only to interactive local terminal, never included in acceptance evidence.
        if not os.environ.get("REFLUX_S1_ADMIN_TOKEN"):
            print("Urban token:", admin, flush=True)
        if not os.environ.get("REFLUX_S1_OBSERVER_TOKEN"):
            print("Command Center token:", obs, flush=True)
        app = create_app(
            SessionService(
                lambda: make_kernel(args.map, out, seed=args.seed, profile=args.profile),
                live=not args.manual_clock,
            ),
            roles,
            root=ROOT,
        )
        uvicorn.run(app, host="127.0.0.1", port=args.port, ws_max_size=8192, access_log=False)


if __name__ == "__main__":
    main()
