"""Compile/check map-bound GD2-B1 sidecars using the released R2 loader.
Run from repo root. --write is for explicitly authorized candidate generation only.
No runtime, network downloads, or mutation of R2 packages.
"""

import argparse, json, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from core.infrastructure.catalog import (
    BUDGET,
    inputs,
    compile_catalog,
    validate_catalog,
    report,
    read_json,
    map_identity,
    need,
)

MAPS = {
    "m01": "dn-urban-arterial",
    "m02": "dn-hoaxuan-construction",
    "m03": "dn-hanriver-event",
    "m04": "dn-tuyloan-incident",
}
OUT = ROOT / "config" / "infrastructure" / "gd2-b1"


def write(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(
        (
            json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        ).encode("utf-8")
    )


def run(mode, report_dir=None):
    from geometry_pipeline.map_packages import load_package

    summaries = {}
    for key, name in MAPS.items():
        start = time.monotonic()
        folder = ROOT / "scenarios" / name / "r2"
        meta, s, n = load_package(folder)
        before = map_identity(n)
        need(
            meta["key"] == key and meta["map_id"] == name and meta["revision"] == "r2",
            "map package identity",
        )
        native, tls, probe, ways, eligible = inputs(folder, n)
        if key == "m04":
            need(not native, "M04 native TLS must remain absent")
        d = compile_catalog(n, key, native, tls, probe, ways, eligible)
        p = OUT / (key + ".json")
        if mode == "write":
            if p.exists():
                need(read_json(p) == d, "existing sidecar differs: " + str(p))
            else:
                write(p, d)
        actual = read_json(p)
        validate_catalog(actual, n, native, tls)
        need(actual == d, "sidecar differs from deterministic compiler " + key)
        need(map_identity(n) == before, "canonical identity changed")
        # Byte-level package checks are performed by released load_package above.
        result = report(actual, n, eligible)
        result["elapsed_s"] = round(time.monotonic() - start, 3)
        summaries[key] = result
        if report_dir:
            write(report_dir / (key + ".json"), result)
        print(
            f"[PASS] {key} {result['counts']} nominal focus fraction={result['nominal_focus_fraction']}",
            flush=True,
        )
    if report_dir:
        write(report_dir / "map-summary.json", summaries)
    return summaries


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", action="store_true")
    g.add_argument("--check", action="store_true")
    p.add_argument("--report-dir", type=Path)
    a = p.parse_args()
    run("write" if a.write else "check", a.report_dir)
