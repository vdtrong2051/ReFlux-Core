"""Run shared wire fixture against the Python and TypeScript validators."""

import argparse
import json
import subprocess
from pathlib import Path
from shared.contracts.session_v1 import validate_projection

ROOT = Path(__file__).resolve().parents[2]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    session = dict(
        schema_version=1,
        session_id="session",
        run_id="run",
        scenario_id="fixture",
        map_id="fixture",
        map_revision="v1",
        map_hash="a" * 64,
        geometry_hash="b" * 64,
        network_hash="c" * 64,
        seed=17,
        tick=2,
        step_ms=100,
        simulation_ms=200,
        status="PAUSED",
        playback_rate=1.0,
    )
    view = dict(
        schema_version=1,
        session=session,
        observation={"status": "UNAVAILABLE"},
        events=[
            dict(schema_version=1, run_id="run", seq=1, kind="simulation.tick", tick=2, payload={})
        ],
    )
    bad = [
        {**view, "session": {**session, "simulation_ms": 100}},
        {**view, "events": [dict(view["events"][0], run_id="old")]},
        {**view, "traffic": None},
    ]
    validate_projection(view, "observation")
    for v in bad:
        try:
            validate_projection(v, "observation")
        except ValueError:
            pass
        else:
            raise AssertionError("Python accepted invalid fixture")
    fixture = a.out / "fixture.json"
    fixture.write_text(json.dumps({"valid": view, "invalid": bad}), encoding="utf-8")
    compiler = ROOT / "apps/command-center/frontend/node_modules/typescript/bin/tsc"
    subprocess.run(
        [
            "node",
            str(compiler),
            "--strict",
            "--target",
            "ES2022",
            "--module",
            "commonjs",
            "--outDir",
            str(a.out),
            str(ROOT / "shared/contracts/session_v1.ts"),
        ],
        check=True,
        timeout=30,
    )
    script = "const fs=require('node:fs');const v=require(process.argv[1]);const f=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));v.validateView(f.valid,'observation');for(const x of f.invalid){let rejected=false;try{v.validateView(x,'observation')}catch{rejected=true}if(!rejected)throw new Error('TS accepted invalid fixture')}console.log('PASS shared contract fixtures')"
    subprocess.run(
        ["node", "-e", script, str(a.out / "session_v1.js"), str(fixture)], check=True, timeout=20
    )


if __name__ == "__main__":
    main()
