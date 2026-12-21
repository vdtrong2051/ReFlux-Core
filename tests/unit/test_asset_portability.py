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
        # Procedural representations are available and do not masquerade as missing GLBs
        guard = by_cat["GUARD_STATION"]
        self.assertEqual(guard["status"], "AVAILABLE")
        self.assertEqual(guard["representation_type"], "procedural")
        self.assertEqual(guard["fallback_asset_id"], "procedural-guard-station")
        self.assertEqual(len(reg.keys()), 23)
        self.assertFalse(any(r["status"] == "PLACEHOLDER_REQUIRED" for r in rows))
        for category in ("FIXED_TRAFFIC_SIGNAL", "VARIABLE_MESSAGE_SIGN", "BARRIER", "CONE", "EMERGENCY_VEHICLE"):
            row = by_cat[category]
            self.assertTrue(row["web_url"].startswith("/assets/"))
            self.assertTrue(row["exists_on_disk"])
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
