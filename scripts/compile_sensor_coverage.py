"""Read-only R2 and B1 validation; compile coverage and controlled mask/overlap experiments."""

import argparse, json, sys, time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from core.infrastructure.catalog import (
    inputs,
    validate_catalog,
    read_json,
    need,
    xml,
    map_identity,
    digest,
)
from core.perception.coverage import LaneIndex, Camera, compile_coverage, coverage_report
from scripts.compile_infrastructure import MAPS, OUT


def write(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(obj, indent=2, sort_keys=True, allow_nan=False, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def eligible_lanes(folder, n):
    classes = {"passenger", "motorcycle", "truck", "bus", "delivery", "taxi"}
    out = []
    for e in xml(folder / "network.net.xml").findall("edge"):
        if n.map.road_index[e.get("id")].internal:
            continue
        for l in e.findall("lane"):
            allow = set(l.get("allow", "").split())
            deny = set(l.get("disallow", "").split())
            permitted = classes if not allow or "all" in allow else classes & allow
            if (
                "all" not in deny
                and permitted - deny
                and n.map.lane_index[l.get("id")].geometry.stations()[-1] > 0
            ):
                out.append(l.get("id"))
    return sorted(out)


def load(key):
    from geometry_pipeline.map_packages import load_package

    folder = ROOT / "scenarios" / MAPS[key] / "r2"
    meta, scenario, n = load_package(folder)
    before = map_identity(n)
    need(meta["key"] == key and meta["revision"] == "r2", "map key/revision")
    native, tls, probe, ways, focus = inputs(folder, n)
    d = read_json(OUT / (key + ".json"))
    validate_catalog(d, n, native, tls)
    index = LaneIndex(n, eligible_lanes(folder, n))
    cams = [
        Camera.from_row(r)
        for r in d["devices"]
        if r["subtype"] == "CCTV_CAMERA" and r["config_enabled"]
    ]
    coverage = compile_coverage(index, cams)
    need(map_identity(n) == before, "canonical mutation")
    need(
        len(cams) > 0 and all(coverage[c.device_id] for c in cams),
        "camera with no eligible visible segment: "
        + str([c.device_id for c in cams if not coverage[c.device_id]]),
    )
    return folder, scenario, n, d, index, cams, coverage, focus


def controlled(index, cams, coverage, focus):
    # Controlled mask and co-mounted redundant camera, research-only configuration.
    c, lid, a, b = max(
        (
            (c, lid, a, b)
            for c in cams
            for lid, spans in coverage[c.device_id].items()
            for a, b in spans
        ),
        key=lambda x: x[3] - x[2],
    )
    mid = (a + b) / 2
    half = min(5.0, (b - a) / 4)
    mask = {(c.device_id, lid): [(mid - half, mid + half)]}
    masked = compile_coverage(index, cams, mask)
    base_length = sum(y - x for x, y in coverage[c.device_id][lid])
    masked_length = sum(y - x for x, y in masked[c.device_id].get(lid, ()))
    need(abs(base_length - masked_length - 2 * half) < 1e-5, "mask subtraction mismatch")
    duplicate = replace(
        c, device_id=c.device_id + "-research-redundant", heading_deg=(c.heading_deg + 5) % 360
    )
    extra = compile_coverage(index, [duplicate])
    aug = {**coverage, **extra}
    without = {k: v for k, v in coverage.items() if k != c.device_id}
    aug_without = {k: v for k, v in aug.items() if k != c.device_id}
    r = coverage_report(index, coverage, focus)
    r0 = coverage_report(index, without, focus)
    r1 = coverage_report(index, aug, focus)
    r2 = coverage_report(index, aug_without, focus)
    pair_overlap = coverage_report(index, {c.device_id: coverage[c.device_id], **extra}, focus)[
        "overlap_m"
    ]
    need(
        r2["union_m"] + 1e-5 >= r0["union_m"] and pair_overlap > 0,
        "controlled overlap not demonstrated",
    )
    return dict(
        scope="RESEARCH_ONLY_CO_MOUNTED_NOT_IN_B1_NO_INDEPENDENT_POWER_CLAIM",
        primary=c.device_id,
        mask_lane=lid,
        mask_start_m=mid - half,
        mask_end_m=mid + half,
        masked_primary_delta_m=base_length - masked_length,
        base_union_m=r["union_m"],
        base_overlap_m=r["overlap_m"],
        primary_removed_union_m=r0["union_m"],
        extra_camera=duplicate.__dict__,
        augmented_union_m=r1["union_m"],
        augmented_overlap_m=r1["overlap_m"],
        primary_redundant_pair_overlap_m=pair_overlap,
        augmented_primary_removed_union_m=r2["union_m"],
        base_loss_m=r["union_m"] - r0["union_m"],
        redundant_loss_m=r1["union_m"] - r2["union_m"],
    )


def run(out):
    summaries = {}
    for key in MAPS:
        t = time.monotonic()
        folder, s, n, d, index, cams, cov, focus = load(key)
        r = coverage_report(index, cov, focus)
        r.update(
            map_identity=d["map_identity"],
            b1_config_hash=d["config_hash"],
            coverage_hash=digest(cov),
            controlled=controlled(index, cams, cov, focus),
            elapsed_s=round(time.monotonic() - t, 3),
        )
        need(
            0 < r["union_m"] <= r["eligible_length_m"] + 1e-5
            and 0 <= r["overlap_m"] <= r["union_m"] + 1e-5,
            "coverage union",
        )
        # Separate complete external-lane denominator for comparability with B1.
        r["external_lane_length_m"] = sum(
            l.geometry.stations()[-1]
            for l in n.map.lanes
            if not n.map.road_index[l.road_id].internal
        )
        summaries[key] = r
        write(
            out / (key + "-coverage.json"),
            dict(
                map_identity=d["map_identity"],
                b1_config_hash=d["config_hash"],
                cameras=[c.__dict__ for c in cams],
                visible_segments=cov,
                coverage_hash=r["coverage_hash"],
            ),
        )
        print(
            f"[PASS] {key}: {len(cams)} cameras; union {r['union_m']:.2f}m, overlap {r['overlap_m']:.2f}m, focus {r['focus_fraction']:.4%}",
            flush=True,
        )
    write(out / "coverage-summary.json", summaries)
    return summaries


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--report-dir", type=Path, required=True)
    run(p.parse_args().report_dir)
