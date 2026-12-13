"""Native Windows acceptance: real SUMO, actual readback, lease and repeatability."""

import argparse
import asyncio
import hashlib
import json
import time
from pathlib import Path
from uuid import uuid4

from core.traffic.sumo_adapter import SumoInstallation
from core.simulation.service import SessionService
from scripts.s1.run_kernel import make_kernel
from scripts.verify_native_traffic import make_fixture
from geometry_pipeline.network import read_network
from shared.contracts.command_v1 import IDENTITY, now_ms
from shared.contracts.control_v1 import COMMANDS


def need(ok, message):
    if not ok:
        raise AssertionError(message)


def policy_for(scenario, net):
    return {
        "schema_version": 1,
        "map": dict(
            map_id=scenario.map_id,
            map_revision=scenario.map_revision,
            map_hash=net.map.content_hash(),
            geometry_hash=net.geometry_hash(),
        ),
        "constraints": dict(
            min_speed_mps=2,
            max_speed_mps=13.89,
            min_green_s=5,
            max_green_s=60,
            max_lease_ms=30000,
            heartbeat_timeout_ms=1000,
        ),
        "targets": {"W_J_0": dict(kind="LANE", zone="west")},
        "actors": {
            "ioc": dict(kind="IOC", parent_id=None, zones=["west"], capabilities=sorted(COMMANDS)),
            "scout": dict(
                kind="SCOUT_UAV",
                parent_id="command",
                zones=["west"],
                capabilities=["INSPECT_TARGET"],
            ),
            "command": dict(
                kind="COMMAND_UAV",
                parent_id="edge",
                zones=["west"],
                capabilities=["INSPECT_TARGET"],
            ),
            "edge": dict(
                kind="EDGE_STATION",
                parent_id="ioc",
                zones=["west"],
                capabilities=["INSPECT_TARGET"],
            ),
        },
    }


def command(k, action, *, actor="ioc", target="W_J_0", body=None, issued=None, ttl=10000):
    s = k.session()
    return dict(
        schema_version=1,
        command_id=uuid4().hex,
        issuer_id=actor,
        target_id=target,
        command_type=action,
        issued_ms=now_ms() if issued is None else issued,
        ttl_ms=ttl,
        payload=body or {},
        **{key: s[key] for key in IDENTITY},
    )


def fixture_test(out):
    install = SumoInstallation.from_environment()
    scenario = make_fixture(out / "fixture", install)
    path = scenario.config_file.parent / "cross.net.xml"
    net = read_network(path, scenario.map_id, scenario.map_revision)
    k = make_kernel(
        "fixture",
        out / "fixture-run",
        scenario=scenario,
        network_path=path,
        policy=policy_for(scenario, net),
    )
    adapters = []
    try:
        k.action("start")
        adapters.append(k.runtime.engine)
        for _ in range(5):
            k.advance()
        native = k.runtime.engine.conn
        before = native.lane.getMaxSpeed("W_J_0")
        wrong = command(
            k, "SET_SPEED_LIMIT", actor="scout", body={"speed_mps": 5, "lease_ms": 1000}
        )
        try:
            k.approve(wrong, "ioc")
        except ValueError:
            pass
        else:
            raise AssertionError("unauthorized plan approved")
        rejected = k.command(wrong, "scout")
        need(rejected["status"] == "REJECTED", "wrong actor")
        expired = command(k, "INSPECT_TARGET", issued=now_ms() - 2000, ttl=1000)
        need(k.command(expired, "ioc")["code"] == "EXPIRED", "expired command")
        unapproved = command(k, "SET_SPEED_LIMIT", body={"speed_mps": 5, "lease_ms": 1000})
        need(k.command(unapproved, "ioc")["code"] == "APPROVAL_REQUIRED", "approval required")
        good = command(k, "SET_SPEED_LIMIT", body={"speed_mps": 5, "lease_ms": 1000})
        k.approve(good, "ioc")
        k.heartbeat()
        row = k.command(good, "ioc")
        need(row["status"] == "APPLIED", str(row))
        need(abs(native.lane.getMaxSpeed("W_J_0") - 5) < 0.02, "native readback")
        need(k.command(good, "ioc") == row, "duplicate result changed")
        need(k._ledger.applied == 1, "duplicate side effect")
        time.sleep(1.1)
        k.maintain()
        need(abs(native.lane.getMaxSpeed("W_J_0") - before) < 0.02, "lease fallback failed")
        need(k._journal.get(good["command_id"])["result"] == row, "journal readback")
        old = command(k, "PROBE", target="simulator")
        first_run = k.session()["run_id"]
        k.action("pause")
        tick = k.session()["tick"]
        k.action("step")
        need(k.session()["tick"] == tick + 1 and k.status == "PAUSED", "paused step")
        k.action("reset")
        adapters.append(k.runtime.engine)
        need(k.session()["run_id"] != first_run and k.session()["tick"] == 0, "reset")
        need(k.command(old, "ioc")["code"] == "CONTEXT_MISMATCH", "old run command")
        need(
            all(e["run_id"] == k.session()["run_id"] for e in k.view("truth")["events"]),
            "old run events",
        )
    finally:
        k.close()
    need(
        all(a.proc is None and a.exit_code == 0 and not a.forced_shutdown for a in adapters),
        "clean SUMO shutdown",
    )
    return {
        "native_mutation": True,
        "native_readback": True,
        "authority": True,
        "ttl": True,
        "fallback": True,
        "duplicate": True,
        "journal": True,
        "reset": True,
        "cleanup": True,
        "runs": len(adapters),
    }


async def live_test(out):
    service = SessionService(lambda: make_kernel("m02", out / "live", profile="probe"), live=True)
    await service.start()
    try:
        await service.call("action", "start")
        async with asyncio.timeout(25):
            while (await service.call("session"))["tick"] < 12:
                await asyncio.sleep(0.05)
        await service.call("action", "pause")
        row = await service.call("view", "truth")
        tick = row["session"]["tick"]
        need(tick >= 12, "live pacing")
        await asyncio.sleep(0.25)
        need((await service.call("session"))["tick"] == tick, "pause clock")
        need(row["traffic"]["vehicles"], "native traffic empty")
    finally:
        await service.close()

    def headless():
        k = make_kernel("m02", out / "headless", profile="probe")
        try:
            k.action("start")
            for _ in range(tick):
                k.advance()
            return k.view("truth")["traffic"]
        finally:
            k.close()

    replay = await asyncio.to_thread(headless)
    need(replay == row["traffic"], "live/headless native state differs")
    return {
        "map": "m02",
        "tick": tick,
        "vehicles": len(replay["vehicles"]),
        "equal": True,
        "state_sha256": hashlib.sha256(json.dumps(replay, sort_keys=True).encode()).hexdigest(),
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    report = {"fixture": fixture_test(a.out), "live_headless": asyncio.run(live_test(a.out))}
    (a.out / "native.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
