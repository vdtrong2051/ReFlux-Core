"""Retained characterization suites by functional module; exact A1 coverage retained."""

import sys
import os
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
OC06_SECURITY = [
    "oc06c_desktop_and_security",
    "oc06e_finalfix_authority",
]


def main():
    loader = unittest.TestLoader()
    baseline = unittest.TestSuite(loader.loadTestsFromName("test_" + n) for n in FOUNDATION)
    count = baseline.countTestCases()
    if count != 265:
        raise RuntimeError(f"A1 regression inventory mismatch: {count}, expected 265")
    result = unittest.TextTestRunner(verbosity=2).run(baseline)
    if not result.wasSuccessful() or result.skipped or result.testsRun != 265:
        return 1
    print(f"A1_REGRESSION={result.testsRun}", flush=True)
    additional = unittest.TestSuite(
        loader.loadTestsFromName("test_" + n)
        for n in ADDITIONAL + (["process_handoff"] if os.name == "nt" else [])
    )
    result = unittest.TextTestRunner(verbosity=2).run(additional)
    if not result.wasSuccessful() or result.skipped:
        return 1
    print(f"A2_ADDITIONAL={result.testsRun}", flush=True)
    oc06_suite = unittest.TestSuite(loader.loadTestsFromName("test_" + n) for n in OC06_SECURITY)
    result = unittest.TextTestRunner(verbosity=2).run(oc06_suite)
    if not result.wasSuccessful() or result.skipped:
        return 1
    print(f"OC06_SECURITY={result.testsRun}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
