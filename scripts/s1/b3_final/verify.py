"""Run exactly the B3 checkpoint's 110 source regression tests."""
import sys
import unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT), str(HERE), str(ROOT / "tests/unit"), str(HERE / "tests")]
NAMES = ("test_native_compiler", "test_urban_scene", "test_structure_recovery",
         "test_finishing", "test_native_inventory")
suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(n) for n in NAMES)
result = unittest.TextTestRunner(verbosity=2).run(suite)
if result.testsRun != 110 or not result.wasSuccessful() or result.skipped:
    raise SystemExit(1)
print("B3_SOURCE_REGRESSION=110", flush=True)
