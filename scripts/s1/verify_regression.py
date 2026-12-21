"""Retained A1 regression baseline + automatic portable unit/contract test discovery."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "scripts"),
    str(ROOT / "tests/unit"),
]

CLASSIFICATION_PATH = ROOT / "tests" / "TEST_CLASSIFICATION.json"

FOUNDATION = [
    "simulation_runtime",
    "command_protocol",
    "authority_and_control",
    "infrastructure_catalog",
    "virtual_sensors",
    "station_perception",
    "dual_graphs",
    "cluster_coordination",
]
ADDITIONAL = [
    "geospatial_foundation",
    "network_geometry",
    "render_frame_encoding",
    "simulation_counters",
    "session_kernel",
    "foundation_pipeline",
]


def load_exclusions(classification_path: Path = CLASSIFICATION_PATH) -> set[str]:
    if not classification_path.is_file():
        return set()
    data = json.loads(classification_path.read_text(encoding="utf-8"))
    return set((data.get("auto_discovered_unit_exclusions") or {}).keys())


def discover_portable_unit_modules(
    unit_dir: Path | None = None,
    *,
    exclude: set[str] | None = None,
    already_run: set[str] | None = None,
) -> list[str]:
    """Automatically discover all portable tests/unit/test_*.py modules without manual allowlists."""
    target_dir = unit_dir or (ROOT / "tests" / "unit")
    ex = load_exclusions() if exclude is None else exclude
    seen = set() if already_run is None else already_run
    mods: list[str] = []
    for p in sorted(target_dir.glob("test_*.py")):
        stem = p.stem
        if stem in ex or stem in seen:
            continue
        mods.append(stem)
    return mods


def main() -> int:
    loader = unittest.TestLoader()
    baseline = unittest.TestSuite(loader.loadTestsFromName("test_" + n) for n in FOUNDATION)
    count = baseline.countTestCases()
    if count != 265:
        raise RuntimeError(f"A1 regression inventory mismatch: {count}, expected 265")
    result = unittest.TextTestRunner(verbosity=1).run(baseline)
    if not result.wasSuccessful() or result.skipped or result.testsRun != 265:
        return 1
    print(f"A1_REGRESSION={result.testsRun}", flush=True)

    additional_names = ADDITIONAL + (["process_handoff"] if os.name == "nt" else [])
    additional = unittest.TestSuite(loader.loadTestsFromName("test_" + n) for n in additional_names)
    result = unittest.TextTestRunner(verbosity=1).run(additional)
    if not result.wasSuccessful() or result.skipped:
        return 1
    print(f"A2_ADDITIONAL={result.testsRun}", flush=True)

    already = {"test_" + n for n in FOUNDATION + additional_names}
    portable_mods = discover_portable_unit_modules(already_run=already)
    print(f"AUTO_DISCOVERED_PORTABLE_MODULES={len(portable_mods)}", flush=True)
    portable_suite = unittest.TestSuite(loader.loadTestsFromName(m) for m in portable_mods)
    result = unittest.TextTestRunner(verbosity=1).run(portable_suite)
    if not result.wasSuccessful():
        return 1
    print(f"AUTO_DISCOVERED_PORTABLE_TESTS={result.testsRun} SKIPPED={len(result.skipped)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
