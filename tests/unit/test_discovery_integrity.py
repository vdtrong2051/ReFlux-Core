"""Proves verify_regression.py automatically discovers newly added portable unit tests."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("verify_regression_mod", ROOT / "scripts" / "s1" / "verify_regression.py")
VR = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(VR)


class DiscoveryIntegrityTests(unittest.TestCase):
    def test_new_portable_test_auto_discovered_without_allowlist_edit(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "test_synthetic_new_portable.py").write_text("import unittest\n", encoding="utf-8")
            (d / "test_excluded_native.py").write_text("import unittest\n", encoding="utf-8")
            found = VR.discover_portable_unit_modules(
                unit_dir=d,
                exclude={"test_excluded_native"},
                already_run=set(),
            )
            self.assertEqual(found, ["test_synthetic_new_portable"])

    def test_all_unit_files_accounted_for_in_classification_manifest(self):
        import json

        manifest = json.loads((ROOT / "tests" / "TEST_CLASSIFICATION.json").read_text(encoding="utf-8"))
        listed = {row["path"] for row in manifest["all_tests"]}
        actual_unit = {
            p.relative_to(ROOT).as_posix()
            for p in (ROOT / "tests" / "unit").glob("test_*.py")
        }
        missing = sorted(actual_unit - listed)
        # Allow this test itself if newly added before manifest refresh
        missing = [m for m in missing if not m.endswith("test_discovery_integrity.py")]
        self.assertEqual(missing, [], f"Unclassified unit tests: {missing}")


if __name__ == "__main__":
    unittest.main()
