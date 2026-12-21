"""Unit tests for the unified infrastructure registry, M01-M04 bindings, and asset registry."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from core.infrastructure import (
    AssetRegistry,
    DeviceAuthorityPolicy,
    DeviceRecord,
    DeviceType,
    InfrastructureRegistry,
)
from core.infrastructure.registry import FIXED_DEVICE_TYPES
from core.infrastructure.state import DeviceHealth

ROOT = Path(__file__).resolve().parents[2]
SETUP = ROOT.parent / "_setup_ReFlux"


class UnifiedInfrastructureRegistryTests(unittest.TestCase):
    def test_asset_registry_loads_and_flags_placeholders(self):
        assets = AssetRegistry.load()
        self.assertEqual(assets.resolve("FIXED_CAMERA").status, "AVAILABLE")
        self.assertEqual(assets.resolve("COMMAND_UAV").status, "AVAILABLE")
        self.assertEqual(assets.resolve("UAV_DOCK").status, "AVAILABLE")
        self.assertEqual(assets.resolve("UAV_DOCK").representation_type, "procedural")
        self.assertEqual(assets.resolve("DIRECTIONAL_BOARD").status, "AVAILABLE")
        self.assertEqual(assets.resolve("DIRECTIONAL_BOARD").representation_type, "model")

    def test_schema_covers_all_thirteen_device_groups_and_direct_station_links(self):
        schema = InfrastructureRegistry.schema_dict()
        self.assertEqual(len(schema["device_types"]), 13)
        expected = {
            "IOC", "GUARD_STATION", "COMMAND_UAV", "MEMBER_UAV", "FIXED_CAMERA",
            "UAV_CAMERA", "TRAFFIC_SENSOR", "FIXED_TRAFFIC_SIGNAL", "TEMPORARY_TRAFFIC_SIGNAL",
            "VARIABLE_MESSAGE_SIGN", "DIRECTIONAL_BOARD", "UAV_DOCK", "COMMUNICATION_NODE",
        }
        self.assertEqual(set(schema["device_types"]), expected)
        self.assertTrue(schema["software_defined_direct_station_link"])

    def test_rejects_duplicate_device_id_and_duplicate_native_tls(self):
        reg = InfrastructureRegistry("m01", "rev-1")
        common = dict(
            legacy_subtype="TRAFFIC_LIGHT",
            map_key="m01",
            position_xyz_m=(0.0, 0.0, 0.0),
            orientation_deg=(0.0, 0.0, 0.0),
            coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
            authority_owner="st-1",
            parent_station_id="st-1",
            parent_device_id=None,
            cluster_id="st-1",
            capabilities=("SIGNAL",),
            operational_state="READY",
            connectivity_state="ONLINE",
            observation_capability=None,
            execution_capability={"native_tls_id": "tls-1"},
            timestamp_sim_ms=None,
            freshness_s=None,
            config_ref="fixture",
            asset_ref=reg.asset_registry.resolve("FIXED_TRAFFIC_SIGNAL"),
            provenance="MAP_NATIVE_BOUND",
            deployment_category="MAP_EXISTING",
            native_tls_id="tls-1",
            direct_station_link=True,
        )
        reg.add_device(DeviceRecord(device_id="d1", device_type=DeviceType.FIXED_TRAFFIC_SIGNAL, health=DeviceHealth("d1"), **common))
        with self.assertRaises(ValueError):
            reg.add_device(DeviceRecord(device_id="d1", device_type=DeviceType.FIXED_TRAFFIC_SIGNAL, health=DeviceHealth("d1"), **common))
        with self.assertRaises(ValueError):
            reg.add_device(DeviceRecord(device_id="d2", device_type=DeviceType.FIXED_TRAFFIC_SIGNAL, health=DeviceHealth("d2"), **common))

    @unittest.skipUnless(SETUP.is_dir(), "Requires shared _setup_ReFlux runtime artifacts")
    def test_loads_all_four_accepted_maps_without_duplicate_ids_or_tls(self):
        expected_tls = {"m01": 272, "m02": 216, "m03": 208}
        for m in ("m01", "m02", "m03", "m04"):
            reg = InfrastructureRegistry.from_native_map(SETUP, m)
            res = reg.validate()
            self.assertTrue(res["valid"])
            if m in expected_tls:
                self.assertGreaterEqual(res["bound_tls_count"], expected_tls[m])
            # Fixed devices allow direct station links (not forced through Command UAV)
            fixed = [d for d in reg.all_devices() if d.device_type in FIXED_DEVICE_TYPES]
            self.assertTrue(all(d.direct_station_link for d in fixed))
            self.assertTrue(all(DeviceAuthorityPolicy.can_command("GUARD_STATION", d) for d in fixed))
            # Simulated UAV_DOCK and UAV_CAMERA overlays are explicitly tagged SIMULATED_OVERLAY
            docks = reg.by_type(DeviceType.UAV_DOCK)
            uav_cams = reg.by_type(DeviceType.UAV_CAMERA)
            self.assertTrue(docks and all(d.provenance == "SIMULATED_OVERLAY" for d in docks))
            self.assertTrue(uav_cams and all(d.provenance == "SIMULATED_OVERLAY" for d in uav_cams))


if __name__ == "__main__":
    unittest.main()
