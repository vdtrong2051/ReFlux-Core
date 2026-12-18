"""OC-05B B6: portable asset resolution and missing-resource reporting tests."""

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]

from core.infrastructure.assets import AssetRegistry, AssetResolver


class AssetPortabilityTests(unittest.TestCase):
    def test_resolves_workspace_assets_portably_without_hardcoded_paths(self):
        reg = AssetRegistry.load()
        rows = reg.audit_all()
        by_cat = {r["category"]: r for r in rows}
        # Local repo assets must resolve cleanly via default workspace roots
        cam = by_cat["FIXED_CAMERA"]
        self.assertEqual(cam["status"], "AVAILABLE")
        self.assertTrue(cam["exists_on_disk"])
        self.assertIsNotNone(cam["web_url"])
        # Placeholder items stay explicitly flagged
        self.assertEqual(by_cat["GUARD_STATION"]["status"], "PLACEHOLDER_REQUIRED")
        self.assertFalse(by_cat["GUARD_STATION"]["exists_on_disk"])
        # Lookup by logical asset_id
        by_id = reg.resolve_portable("asset-quadcopter-v2")
        self.assertEqual(by_id["category"], "UAV_AIRFRAME")
        self.assertTrue(by_id["exists_on_disk"])

    def test_custom_empty_root_flags_missing_explicitly(self):
        with tempfile.TemporaryDirectory() as td:
            resolver = AssetResolver(roots={"ReFlux": td, "_setup_ReFlux": td, "_reference_ReFlux": td})
            reg = AssetRegistry.load(resolver=resolver)
            cam = reg.resolve_portable("FIXED_CAMERA")
            self.assertEqual(cam["status"], "MISSING")
            self.assertFalse(cam["exists_on_disk"])


if __name__ == "__main__":
    unittest.main()
