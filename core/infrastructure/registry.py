"""Unified OC-05A infrastructure registry extending GD2-B1 catalogs and native TLS bindings."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from enum import Enum
import json
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET

from .assets import AssetRef, AssetRegistry
from .catalog import need
from .state import DeviceHealth, VmsState

ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


class DeviceType(str, Enum):
    IOC = "IOC"
    GUARD_STATION = "GUARD_STATION"
    COMMAND_UAV = "COMMAND_UAV"
    MEMBER_UAV = "MEMBER_UAV"
    FIXED_CAMERA = "FIXED_CAMERA"
    UAV_CAMERA = "UAV_CAMERA"
    TRAFFIC_SENSOR = "TRAFFIC_SENSOR"
    FIXED_TRAFFIC_SIGNAL = "FIXED_TRAFFIC_SIGNAL"
    TEMPORARY_TRAFFIC_SIGNAL = "TEMPORARY_TRAFFIC_SIGNAL"
    VARIABLE_MESSAGE_SIGN = "VARIABLE_MESSAGE_SIGN"
    DIRECTIONAL_BOARD = "DIRECTIONAL_BOARD"
    UAV_DOCK = "UAV_DOCK"
    COMMUNICATION_NODE = "COMMUNICATION_NODE"


FIXED_DEVICE_TYPES = frozenset(
    {
        DeviceType.FIXED_CAMERA,
        DeviceType.TRAFFIC_SENSOR,
        DeviceType.FIXED_TRAFFIC_SIGNAL,
        DeviceType.TEMPORARY_TRAFFIC_SIGNAL,
        DeviceType.VARIABLE_MESSAGE_SIGN,
        DeviceType.DIRECTIONAL_BOARD,
        DeviceType.UAV_DOCK,
        DeviceType.COMMUNICATION_NODE,
    }
)

MOBILE_UAV_TYPES = frozenset({DeviceType.COMMAND_UAV, DeviceType.MEMBER_UAV, DeviceType.UAV_CAMERA})

LEGACY_SUBTYPE_MAP: dict[str, DeviceType] = {
    "IOC": DeviceType.IOC,
    "EDGE_STATION": DeviceType.GUARD_STATION,
    "COMMAND_UAV": DeviceType.COMMAND_UAV,
    "SIGNAL_UAV": DeviceType.MEMBER_UAV,
    "GUIDE_UAV": DeviceType.MEMBER_UAV,
    "SCOUT_UAV": DeviceType.MEMBER_UAV,
    "CCTV_CAMERA": DeviceType.FIXED_CAMERA,
    "RGBD_CAMERA": DeviceType.FIXED_CAMERA,
    "TRAFFIC_DETECTOR": DeviceType.TRAFFIC_SENSOR,
    "TRAFFIC_LIGHT": DeviceType.FIXED_TRAFFIC_SIGNAL,
    "VARIABLE_MESSAGE_SIGN": DeviceType.VARIABLE_MESSAGE_SIGN,
    "CONTROL_CABINET": DeviceType.COMMUNICATION_NODE,
}

DEFAULT_CAPABILITIES: dict[DeviceType, tuple[str, ...]] = {
    DeviceType.IOC: ("GOVERN", "APPROVE", "DISPATCH"),
    DeviceType.GUARD_STATION: ("AGGREGATE", "ALLOCATE", "DIRECT_CONTROL", "HANDOVER"),
    DeviceType.COMMAND_UAV: ("COMMAND", "OBSERVE", "RELAY"),
    DeviceType.MEMBER_UAV: ("OBSERVE", "GUIDE", "SIGNAL"),
    DeviceType.FIXED_CAMERA: ("OBSERVE",),
    DeviceType.UAV_CAMERA: ("OBSERVE",),
    DeviceType.TRAFFIC_SENSOR: ("OBSERVE",),
    DeviceType.FIXED_TRAFFIC_SIGNAL: ("SIGNAL",),
    DeviceType.TEMPORARY_TRAFFIC_SIGNAL: ("SIGNAL_TEMPORARY",),
    DeviceType.VARIABLE_MESSAGE_SIGN: ("ADVISE",),
    DeviceType.DIRECTIONAL_BOARD: ("ADVISE",),
    DeviceType.UAV_DOCK: ("DOCK", "CHARGE", "DEPLOY"),
    DeviceType.COMMUNICATION_NODE: ("TELEMETRY", "RELAY"),
}


@dataclass
class DeviceRecord:
    """Unified infrastructure entity covering fixed, mobile, command, and un-deployed assets."""

    device_id: str
    device_type: DeviceType
    legacy_subtype: str
    map_key: str
    position_xyz_m: tuple[float, float, float]
    orientation_deg: tuple[float, float, float]  # (heading, pitch, roll)
    coordinate_reference: str
    authority_owner: str
    parent_station_id: str | None
    parent_device_id: str | None
    cluster_id: str | None
    capabilities: tuple[str, ...]
    operational_state: str  # CONFIGURED_ONLY | READY | ACTIVE | NOT_DEPLOYED | CHARGING | FAULT
    connectivity_state: str  # ONLINE | DEGRADED | OFFLINE | UNKNOWN
    health: DeviceHealth
    observation_capability: dict[str, Any] | None
    execution_capability: dict[str, Any] | None
    timestamp_sim_ms: int | None
    freshness_s: float | None
    config_ref: str
    asset_ref: AssetRef
    provenance: str  # MAP_NATIVE_BOUND | MODELED_GD2_NOT_SURVEYED | SIMULATED_OVERLAY
    deployment_category: str  # MAP_EXISTING | SIMULATED_FIXED | MOBILE | UNDEPLOYED
    native_tls_id: str | None = None
    direct_station_link: bool = False
    lane_segment_refs: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        need(bool(ID_RE.fullmatch(self.device_id)), f"invalid device_id: {self.device_id}")
        if isinstance(self.device_type, str):
            self.device_type = DeviceType(self.device_type)
        need(len(self.position_xyz_m) == 3, "position_xyz_m must have 3 floats")
        need(len(self.orientation_deg) == 3, "orientation_deg must have 3 floats")

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "device_type": self.device_type.value,
            "legacy_subtype": self.legacy_subtype,
            "map_key": self.map_key,
            "position_xyz_m": list(self.position_xyz_m),
            "orientation_deg": list(self.orientation_deg),
            "coordinate_reference": self.coordinate_reference,
            "authority_owner": self.authority_owner,
            "parent_station_id": self.parent_station_id,
            "parent_device_id": self.parent_device_id,
            "cluster_id": self.cluster_id,
            "capabilities": list(self.capabilities),
            "operational_state": self.operational_state,
            "connectivity_state": self.connectivity_state,
            "health": {
                "link_state": self.health.link_state,
                "hardware_state": self.health.hardware_state,
                "observation_state": self.health.observation_state,
                "last_sample_sim_ms": self.health.last_sample_sim_ms,
                "reason": self.health.reason,
            },
            "observation_capability": self.observation_capability,
            "execution_capability": self.execution_capability,
            "timestamp_sim_ms": self.timestamp_sim_ms,
            "freshness_s": self.freshness_s,
            "config_ref": self.config_ref,
            "asset_ref": self.asset_ref.to_dict(),
            "provenance": self.provenance,
            "deployment_category": self.deployment_category,
            "native_tls_id": self.native_tls_id,
            "direct_station_link": self.direct_station_link,
            "lane_segment_refs": list(self.lane_segment_refs),
            "metadata": dict(self.metadata),
        }


class InfrastructureRegistry:
    """Single unified device registry for M01-M04 and runtime simulation overlays."""

    def __init__(
        self,
        map_key: str,
        map_revision: str,
        asset_registry: AssetRegistry | None = None,
    ) -> None:
        self.map_key = map_key
        self.map_revision = map_revision
        self.asset_registry = asset_registry or AssetRegistry.load()
        self._devices: dict[str, DeviceRecord] = {}
        self._tls_to_device: dict[str, str] = {}

    def add_device(self, record: DeviceRecord) -> None:
        need(record.device_id not in self._devices, f"duplicate device_id: {record.device_id}")
        if record.native_tls_id is not None:
            need(
                record.device_type == DeviceType.FIXED_TRAFFIC_SIGNAL,
                "only FIXED_TRAFFIC_SIGNAL may bind native_tls_id",
            )
            need(
                record.native_tls_id not in self._tls_to_device,
                f"duplicate native_tls_id binding: {record.native_tls_id}",
            )
            self._tls_to_device[record.native_tls_id] = record.device_id
        self._devices[record.device_id] = record

    def get(self, device_id: str) -> DeviceRecord | None:
        return self._devices.get(device_id)

    def by_native_tls(self, tls_id: str) -> DeviceRecord | None:
        did = self._tls_to_device.get(tls_id)
        return self._devices.get(did) if did else None

    def all_devices(self) -> list[DeviceRecord]:
        return [self._devices[k] for k in sorted(self._devices)]

    def by_type(self, dtype: DeviceType | str) -> list[DeviceRecord]:
        target = DeviceType(dtype) if isinstance(dtype, str) else dtype
        return [d for d in self.all_devices() if d.device_type == target]

    def by_station(self, station_id: str) -> list[DeviceRecord]:
        return [d for d in self.all_devices() if d.parent_station_id == station_id]

    def validate(self) -> dict[str, Any]:
        seen_tls: set[str] = set()
        for d in self._devices.values():
            if d.parent_device_id is not None:
                need(
                    d.parent_device_id in self._devices,
                    f"missing parent_device_id {d.parent_device_id} for {d.device_id}",
                )
            if d.device_type in FIXED_DEVICE_TYPES and d.parent_station_id is not None:
                need(d.direct_station_link, f"fixed device {d.device_id} must allow direct station link")
            if d.native_tls_id is not None:
                need(d.native_tls_id not in seen_tls, f"duplicate tls {d.native_tls_id}")
                seen_tls.add(d.native_tls_id)
        return {"valid": True, "device_count": len(self._devices), "bound_tls_count": len(seen_tls)}

    def summary(self) -> dict[str, Any]:
        counts = Counter(d.device_type.value for d in self._devices.values())
        prov = Counter(d.provenance for d in self._devices.values())
        dep = Counter(d.deployment_category for d in self._devices.values())
        return {
            "map_key": self.map_key,
            "map_revision": self.map_revision,
            "total_devices": len(self._devices),
            "bound_native_tls": len(self._tls_to_device),
            "counts_by_type": dict(sorted(counts.items())),
            "counts_by_provenance": dict(sorted(prov.items())),
            "counts_by_deployment": dict(sorted(dep.items())),
            "asset_registry": self.asset_registry.summary(),
        }

    def map_binding_report(self) -> dict[str, Any]:
        return {
            **self.summary(),
            "stations": [d.device_id for d in self.by_type(DeviceType.GUARD_STATION)],
            "docks": [d.device_id for d in self.by_type(DeviceType.UAV_DOCK)],
            "uavs": [
                {
                    "device_id": d.device_id,
                    "device_type": d.device_type.value,
                    "role": d.metadata.get("uav_role"),
                    "station_id": d.parent_station_id,
                }
                for d in self.all_devices()
                if d.device_type in (DeviceType.COMMAND_UAV, DeviceType.MEMBER_UAV)
            ],
            "native_tls_ids_sample": sorted(self._tls_to_device)[:10],
        }

    @classmethod
    def schema_dict(cls) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "device_types": [t.value for t in DeviceType],
            "fixed_device_types": sorted(t.value for t in FIXED_DEVICE_TYPES),
            "mobile_uav_types": sorted(t.value for t in MOBILE_UAV_TYPES),
            "default_capabilities": {k.value: list(v) for k, v in DEFAULT_CAPABILITIES.items()},
            "provenance_values": [
                "MAP_NATIVE_BOUND",
                "MODELED_GD2_NOT_SURVEYED",
                "SIMULATED_OVERLAY",
            ],
            "deployment_categories": ["MAP_EXISTING", "SIMULATED_FIXED", "MOBILE", "UNDEPLOYED"],
            "software_defined_direct_station_link": True,
        }

    @classmethod
    def capability_matrix(cls) -> list[dict[str, Any]]:
        rows = []
        for dt in DeviceType:
            rows.append(
                {
                    "device_type": dt.value,
                    "capabilities": "|".join(DEFAULT_CAPABILITIES[dt]),
                    "direct_station_link": dt in FIXED_DEVICE_TYPES,
                    "requires_battery_model": dt in (DeviceType.COMMAND_UAV, DeviceType.MEMBER_UAV),
                    "native_sumo_binding_supported": dt == DeviceType.FIXED_TRAFFIC_SIGNAL,
                }
            )
        return rows

    @classmethod
    def from_catalog_data(
        cls,
        catalog: dict[str, Any],
        *,
        map_key: str,
        map_revision: str,
        network_path: Path | str | None = None,
        config_ref: str = "runtime/infrastructure.json",
        asset_registry: AssetRegistry | None = None,
        include_simulated_overlays: bool = True,
    ) -> InfrastructureRegistry:
        reg = cls(map_key=map_key, map_revision=map_revision, asset_registry=asset_registry)
        raw_devices = catalog.get("devices", [])
        by_raw_id = {d["device_id"]: d for d in raw_devices}

        def resolve_station(raw_dev: dict[str, Any]) -> str | None:
            cur = raw_dev
            seen = set()
            while cur is not None and cur["device_id"] not in seen:
                seen.add(cur["device_id"])
                if cur["subtype"] == "EDGE_STATION":
                    return cur["device_id"]
                pid = cur.get("parent_id")
                cur = by_raw_id.get(pid) if pid else None
            return None

        for raw in raw_devices:
            sub = raw["subtype"]
            dtype = LEGACY_SUBTYPE_MAP.get(sub)
            need(dtype is not None, f"unsupported catalog subtype: {sub}")
            did = raw["device_id"]
            station_id = resolve_station(raw)
            pos = tuple(float(x) for x in raw["position_xyz_m"])
            orient = (float(raw.get("heading_deg", 0.0)), float(raw.get("pitch_deg", 0.0)), 0.0)
            caps = tuple(raw.get("capability_set") or DEFAULT_CAPABILITIES[dtype])

            obs_cap = None
            exec_cap = None
            if dtype == DeviceType.FIXED_CAMERA:
                obs_cap = {
                    "observation_class": "SENSOR_OBSERVATION",
                    "fov_h_deg": raw.get("fov_h_deg", 90.0),
                    "range_m": raw.get("range_m", 75.0),
                    "sample_period_ms": raw.get("sample_period_ms", 1000),
                }
            elif dtype == DeviceType.FIXED_TRAFFIC_SIGNAL:
                exec_cap = {"native_tls_id": raw.get("native_tls_id"), "mode": "SUMO_SAFE_SUCCESSOR"}
            elif dtype == DeviceType.VARIABLE_MESSAGE_SIGN:
                exec_cap = {"advisory_only": True, "vms": raw.get("vms") or VmsState().__dict__}

            meta: dict[str, Any] = {}
            if dtype in (DeviceType.COMMAND_UAV, DeviceType.MEMBER_UAV):
                role = "COMMAND" if dtype == DeviceType.COMMAND_UAV else sub.replace("_UAV", "")
                meta["uav_role"] = role
                meta["energy_model"] = "SIMULATED_ASSUMPTION_NOT_MEASURED"

            is_fixed = dtype in FIXED_DEVICE_TYPES
            dep_cat = (
                "UNDEPLOYED"
                if dtype in (DeviceType.COMMAND_UAV, DeviceType.MEMBER_UAV)
                else "MAP_EXISTING"
                if dtype == DeviceType.FIXED_TRAFFIC_SIGNAL
                else "SIMULATED_FIXED"
            )
            prov = (
                "MAP_NATIVE_BOUND"
                if dtype == DeviceType.FIXED_TRAFFIC_SIGNAL
                else raw.get("provenance", "MODELED_GD2_NOT_SURVEYED")
            )
            authority = (
                "IOC"
                if dtype in (DeviceType.IOC, DeviceType.GUARD_STATION)
                else station_id or "IOC"
                if is_fixed
                else raw.get("parent_id") or station_id or "IOC"
            )
            if dtype == DeviceType.MEMBER_UAV and meta.get("uav_role") == "SIGNAL":
                exec_cap = {"temporary_signal_authority": True, "creates_synthetic_sumo_tls": False}
            elif dtype == DeviceType.MEMBER_UAV and meta.get("uav_role") == "GUIDE":
                exec_cap = {"advisory_only": True}

            reg.add_device(
                DeviceRecord(
                    device_id=did,
                    device_type=dtype,
                    legacy_subtype=sub,
                    map_key=map_key,
                    position_xyz_m=pos,  # type: ignore[arg-type]
                    orientation_deg=orient,
                    coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
                    authority_owner=authority,
                    parent_station_id=station_id,
                    parent_device_id=raw.get("parent_id"),
                    cluster_id=station_id,
                    capabilities=caps,
                    operational_state=raw.get("deployment_state", "CONFIGURED_ONLY"),
                    connectivity_state="ONLINE" if is_fixed else "UNKNOWN",
                    health=DeviceHealth(device_id=did, link_state="ONLINE" if is_fixed else "UNKNOWN"),
                    observation_capability=obs_cap,
                    execution_capability=exec_cap,
                    timestamp_sim_ms=None,
                    freshness_s=None,
                    config_ref=config_ref,
                    asset_ref=reg.asset_registry.resolve(dtype.value),
                    provenance=prov,
                    deployment_category=dep_cat,
                    native_tls_id=raw.get("native_tls_id"),
                    direct_station_link=is_fixed,
                    lane_segment_refs=tuple(raw.get("lane_segment_refs", ())),
                    metadata=meta,
                )
            )

        # Bind any native SUMO <tlLogic> not yet present in catalog (e.g. M04 OSM TLS) without duplication
        if network_path is not None and Path(network_path).is_file():
            net_root = ET.parse(Path(network_path)).getroot()
            stations = reg.by_type(DeviceType.GUARD_STATION)
            default_station = stations[0].device_id if stations else None
            junc_pos = {
                j.get("id"): (float(j.get("x", "0")), float(j.get("y", "0")), float(j.get("z", "0")))
                for j in net_root.findall("junction")
                if j.get("id")
            }
            for tl_el in sorted(net_root.findall("tlLogic"), key=lambda x: x.get("id", "")):
                tid = tl_el.get("id")
                if not tid or tid in reg._tls_to_device:
                    continue
                pos = junc_pos.get(tid, stations[0].position_xyz_m if stations else (0.0, 0.0, 0.0))
                nearest_st = (
                    min(
                        stations,
                        key=lambda st: (
                            (st.position_xyz_m[0] - pos[0]) ** 2 + (st.position_xyz_m[1] - pos[1]) ** 2,
                            st.device_id,
                        ),
                    ).device_id
                    if stations
                    else default_station
                )
                did = f"{map_key}-native-tls-{tid}"
                reg.add_device(
                    DeviceRecord(
                        device_id=did,
                        device_type=DeviceType.FIXED_TRAFFIC_SIGNAL,
                        legacy_subtype="NATIVE_TL_LOGIC",
                        map_key=map_key,
                        position_xyz_m=pos,
                        orientation_deg=(0.0, 0.0, 0.0),
                        coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
                        authority_owner=nearest_st or "IOC",
                        parent_station_id=nearest_st,
                        parent_device_id=nearest_st,
                        cluster_id=nearest_st,
                        capabilities=DEFAULT_CAPABILITIES[DeviceType.FIXED_TRAFFIC_SIGNAL],
                        operational_state="READY",
                        connectivity_state="ONLINE",
                        health=DeviceHealth(device_id=did, link_state="ONLINE", hardware_state="OK"),
                        observation_capability=None,
                        execution_capability={"native_tls_id": tid, "mode": "SUMO_SAFE_SUCCESSOR"},
                        timestamp_sim_ms=None,
                        freshness_s=None,
                        config_ref=str(network_path),
                        asset_ref=reg.asset_registry.resolve(DeviceType.FIXED_TRAFFIC_SIGNAL.value),
                        provenance="MAP_NATIVE_BOUND",
                        deployment_category="MAP_EXISTING",
                        native_tls_id=tid,
                        direct_station_link=True,
                        metadata={"native_overlay_bound": True},
                    )
                )

        if include_simulated_overlays:
            # One simulated UAV_DOCK per GUARD_STATION
            for st in reg.by_type(DeviceType.GUARD_STATION):
                dock_id = f"{st.device_id}-dock"
                if dock_id not in reg._devices:
                    reg.add_device(
                        DeviceRecord(
                            device_id=dock_id,
                            device_type=DeviceType.UAV_DOCK,
                            legacy_subtype="SIMULATED_UAV_DOCK",
                            map_key=map_key,
                            position_xyz_m=st.position_xyz_m,
                            orientation_deg=(0.0, 0.0, 0.0),
                            coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
                            authority_owner=st.device_id,
                            parent_station_id=st.device_id,
                            parent_device_id=st.device_id,
                            cluster_id=st.device_id,
                            capabilities=DEFAULT_CAPABILITIES[DeviceType.UAV_DOCK],
                            operational_state="READY",
                            connectivity_state="ONLINE",
                            health=DeviceHealth(device_id=dock_id, link_state="ONLINE", hardware_state="OK"),
                            observation_capability=None,
                            execution_capability={"dock_bays": 4, "charge_rate_pct_per_min": 5.0},
                            timestamp_sim_ms=None,
                            freshness_s=None,
                            config_ref="simulated_overlay/uav_dock",
                            asset_ref=reg.asset_registry.resolve(DeviceType.UAV_DOCK.value),
                            provenance="SIMULATED_OVERLAY",
                            deployment_category="SIMULATED_FIXED",
                            direct_station_link=True,
                            metadata={"dock_bays": 4},
                        )
                    )
            # One simulated UAV_CAMERA per SCOUT_UAV / COMMAND_UAV
            for uav in reg.by_type(DeviceType.COMMAND_UAV) + reg.by_type(DeviceType.MEMBER_UAV):
                if uav.metadata.get("uav_role") not in ("COMMAND", "SCOUT"):
                    continue
                cam_id = f"{uav.device_id}-cam"
                if cam_id not in reg._devices:
                    reg.add_device(
                        DeviceRecord(
                            device_id=cam_id,
                            device_type=DeviceType.UAV_CAMERA,
                            legacy_subtype="SIMULATED_UAV_CAMERA",
                            map_key=map_key,
                            position_xyz_m=uav.position_xyz_m,
                            orientation_deg=(0.0, 45.0, 0.0),
                            coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
                            authority_owner=uav.device_id,
                            parent_station_id=uav.parent_station_id,
                            parent_device_id=uav.device_id,
                            cluster_id=uav.cluster_id,
                            capabilities=DEFAULT_CAPABILITIES[DeviceType.UAV_CAMERA],
                            operational_state="NOT_DEPLOYED",
                            connectivity_state="UNKNOWN",
                            health=DeviceHealth(device_id=cam_id),
                            observation_capability={
                                "observation_class": "SENSOR_OBSERVATION",
                                "fov_h_deg": 90.0,
                                "range_m": 120.0,
                                "sample_period_ms": 1000,
                                "owner_uav_id": uav.device_id,
                            },
                            execution_capability=None,
                            timestamp_sim_ms=None,
                            freshness_s=None,
                            config_ref="simulated_overlay/uav_camera",
                            asset_ref=reg.asset_registry.resolve(DeviceType.UAV_CAMERA.value),
                            provenance="SIMULATED_OVERLAY",
                            deployment_category="MOBILE",
                            direct_station_link=False,
                            metadata={"owner_uav_id": uav.device_id},
                        )
                    )

        reg.validate()
        return reg

    @classmethod
    def from_native_map(
        cls,
        setup_root: Path | str,
        map_key: str,
        *,
        catalog_path: Path | str | None = None,
        asset_registry: AssetRegistry | None = None,
    ) -> InfrastructureRegistry:
        setup = Path(setup_root)
        repo_root = Path(__file__).resolve().parents[2]
        cat_file = Path(catalog_path) if catalog_path else repo_root / "config/maps/catalog.json"
        entry = json.loads(cat_file.read_text(encoding="utf-8"))["maps"][map_key]
        native_rev = entry["native"]["revision"]
        infra_file = setup / "Data/Runtime" / f"scenario-{native_rev}" / "infrastructure.json"
        net_file = setup / "Data/Compiled" / native_rev / "compile/network.net.xml"
        data = json.loads(infra_file.read_text(encoding="utf-8"))
        return cls.from_catalog_data(
            data,
            map_key=map_key,
            map_revision=native_rev,
            network_path=net_file if net_file.is_file() else None,
            config_ref=str(infra_file),
            asset_registry=asset_registry,
        )
