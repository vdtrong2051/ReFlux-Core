"""Regenerate/run real C3-A SUMO fixture, verify map alignment, instantiate real Godot meshes."""

import argparse, json, math, os, shutil, subprocess, sys, traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from geometry_pipeline.network import read_network
from geometry_pipeline.mesh import build_geometry, lane_distance


def gate(ok, name):
    if not ok:
        raise AssertionError(name)
    print("[PASS] " + name, flush=True)


def dump(path, value):
    path.write_text(json.dumps(value, allow_nan=False, indent=2), encoding="utf-8")


# ArrayMesh AABBs may pad zero-extent dimensions; do not use them as exact
# geometric elevation measurements. Keep a tight, explicit 0.1 mm runtime bound.
AABB_ABS_TOL_M = 0.0001


def validate_bounds(geom, report, *, elevation=False):
    vertices = [p for surface in geom["surfaces"] for p in surface["vertices"]]
    if not vertices or any(len(p) != 3 or not all(math.isfinite(x) for x in p) for p in vertices):
        raise ValueError("Missing or invalid geometry vertices")
    expected = [max(p[i] for p in vertices) - min(p[i] for p in vertices) for i in range(3)]
    if elevation and not math.isclose(expected[1], 6.0, rel_tol=0.0, abs_tol=1e-9):
        raise AssertionError("C3B-L09 source geometry must have 6 m height span")
    actual = report["bounds_size"]
    if (
        not isinstance(actual, list)
        or len(actual) != 3
        or any(
            not isinstance(x, (int, float)) or isinstance(x, bool) or not math.isfinite(x) or x < 0
            for x in actual
        )
    ):
        raise ValueError("Invalid Godot AABB size")
    errors = [abs(a - b) for a, b in zip(actual, expected)]
    if any(e > AABB_ABS_TOL_M for e in errors):
        raise AssertionError(
            f"C3B-L09 AABB mismatch: expected={expected}, actual={actual}, errors_m={errors}"
        )
    return {
        "geometry_span_m": expected,
        "godot_aabb_span_m": actual,
        "absolute_errors_m": errors,
        "aabb_tolerance_m": AABB_ABS_TOL_M,
    }


def godot_exe():
    value = os.environ.get("REFLUX_GODOT_CONSOLE")
    if not value:
        raise RuntimeError(
            "Set REFLUX_GODOT_CONSOLE to validated Godot console executable (see kit README)"
        )
    p = Path(value)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    if (
        p.name.endswith("_console.exe")
        and not p.with_name(p.name.removesuffix("_console.exe") + ".exe").is_file()
    ):
        raise FileNotFoundError("Paired Godot GUI executable missing")
    version = subprocess.check_output([str(p), "--version"], text=True, timeout=15).strip()
    gate(version.startswith("4.7.2."), "C3B-L01 Godot 4.7.2")
    return p, version


def run(out):
    exe, version = godot_exe()
    with (out / "c3a_regression.log").open("w", encoding="utf-8") as log:
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts/verify_native_traffic.py"),
                "--output",
                str(out / "sumo"),
            ],
            cwd=ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=180,
        )
    gate(
        json.loads((out / "sumo/runtime_report.json").read_text())["status"] == "PASS",
        "C3B-L02 real SUMO regression",
    )
    network = read_network(out / "sumo/fixture/cross.net.xml", "c3a-cross", "v1")
    m = network.map
    gate(
        len(m.lanes) == 24 and len(m.connections) == 28 and sum(r.internal for r in m.roads) == 16,
        "C3B-L03 lane IDs / internal connections preserved",
    )
    worst = 0.0
    count = 0
    used = set()
    for line in (out / "sumo/ticks-1.jsonl").read_text().splitlines():
        for v in json.loads(line)["vehicles"]:
            lane = m.lane_index[v["lane_id"]]
            used.add(lane.lane_id)
            worst = max(worst, lane_distance(v["position_sumo"], lane.geometry.points))
            count += 1
    gate(
        count > 0
        and any(m.road_index[m.lane_index[l].road_id].internal for l in used)
        and worst <= 0.25,
        "C3B-L04 SUMO front position vs lane centreline <= 0.25 m",
    )
    ref = read_network(ROOT / "shared/fixtures/c3b_cross.net.xml", "c3a-cross", "v1")
    gate(
        network.geometry_hash() == ref.geometry_hash(),
        "C3B-L05 canonical geometry reproducible (ignores generation comments)",
    )
    elevated = read_network(ROOT / "shared/fixtures/c3b_elevation.net.xml", "c3b-elevation", "v1")
    gate(
        elevated.map.lane_successors("ground_0") == ()
        and elevated.map.lane_successors("bridge_0") == ("ramp_0",),
        "C3B-L06 grade separation topology fixture",
    )
    project = out / "project"
    shutil.copytree(
        ROOT / "apps/urban-simulator/godot/geometry_preview",
        project,
        ignore=shutil.ignore_patterns(".godot"),
    )
    summaries = []
    for name, net in [("cross", network), ("elevation", elevated)]:
        geom = build_geometry(net)
        dump(out / f"{name}.geometry.json", geom)
        net.map.save(out / f"{name}.map.json")
        dump(
            out / f"{name}.import.json",
            {
                "raw_sha256": net.raw_sha256,
                "geometry_hash": net.geometry_hash(),
                "warnings": net.warnings,
            },
        )
        report = out / f"{name}.godot.json"
        log = out / f"{name}.godot.log"
        with log.open("w", encoding="utf-8") as f:
            subprocess.run(
                [
                    str(exe),
                    "--headless",
                    "--path",
                    str(project),
                    "--",
                    str(out / f"{name}.geometry.json"),
                    str(report),
                ],
                stdout=f,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=45,
            )
        raw = log.read_text(encoding="utf-8", errors="replace")
        gate(
            not any(s in raw for s in ("SCRIPT ERROR", "Parse Error", "ERROR:", "Failed loading")),
            "C3B-L07 Godot headless clean log / " + name,
        )
        r = json.loads(report.read_text())
        total = sum(len(s["vertices"]) for s in geom["surfaces"])
        gate(
            r["status"] == "PASS"
            and r["geometry_hash"] == geom["geometry_hash"]
            and r["surfaces"] == len(geom["surfaces"])
            and r["vertices"] == total
            and r["triangles"] == total // 3,
            "C3B-L08 actual ArrayMesh surface counts / " + name,
        )
        r["bounds_validation"] = validate_bounds(geom, r, elevation=(name == "elevation"))
        dump(out / f"{name}.bounds.json", r["bounds_validation"])
        gate(True, "C3B-L09 geometry span and Godot AABB agree / " + name)
        summaries.append(r)
    # Do not bundle Godot cache/project copies in evidence.
    shutil.rmtree(project)
    return {
        "status": "PASS",
        "godot_version": version,
        "aligned_samples": count,
        "max_lane_distance_m": worst,
        "lane_count": len(m.lanes),
        "connection_count": len(m.connections),
        "geometry_hash": network.geometry_hash(),
        "godot": summaries,
        "visual_review": "PENDING_OPERATOR",
        "limitations": [
            "elevation is geometry-only fixture, not a real SUMO bridge run",
            "no buildings or markings",
            "no real map or addon integration",
        ],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    out = args.output.resolve()
    if out.is_relative_to(ROOT):
        raise ValueError("Evidence outside repository required")
    out.mkdir(parents=True, exist_ok=False)
    try:
        r = run(out)
    except Exception as exc:
        traceback.print_exc()
        r = {"status": "FAIL", "error": repr(exc)}
    finally:
        if (out / "project").exists():
            shutil.rmtree(out / "project", ignore_errors=True)
    dump(out / "runtime_report.json", r)
    print(json.dumps(r, indent=2))
    return 0 if r["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
