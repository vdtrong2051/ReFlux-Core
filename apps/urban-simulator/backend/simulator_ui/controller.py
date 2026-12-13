"""Single-owner local session controller. All traffic state comes from C3-A."""

import json
from core.traffic.runtime import RuntimeStatus, SimulationRuntime
from render_stream.frames import FrameEncoder
from geometry_pipeline.mesh import build_geometry
from geometry_pipeline.map_packages import (
    real_metadata,
    compact_geometry,
    check_observer,
    verify_selected_package,
)
from shared.contracts.observer_v1 import MAX_BYTES, encode_wire

ALLOWED = {
    "NEW": {"start", "select"},
    "STOPPED": {"start", "select", "reset"},
    "RUNNING": {"pause", "reset", "stop"},
    "PAUSED": {"resume", "reset", "stop"},
    "FAILED": {"stop"},
}


class WorkspaceController:
    def __init__(self, catalog, factory, initial="cross"):
        self.catalog, self.factory = catalog, factory
        self.adapters = []
        self.select(initial)

    def select(self, key):
        if not isinstance(key, str) or key not in self.catalog:
            raise ValueError("unknown scenario")
        if hasattr(self, "runtime") and self.status not in ("NEW", "STOPPED"):
            raise ValueError("stop simulation before selection")
        scenario, network = self.catalog[key]
        geometry = build_geometry(network)
        urban = None
        heads = []
        # Legacy test Scenario stubs may not have a config_file.
        metadata = real_metadata(scenario) if hasattr(scenario, "config_file") else None
        if scenario.map_id == "urban-sandbox-01":
            from urban_world.world import build_world

            urban = build_world(network)
            from urban_world.live import signal_heads

            heads = signal_heads(
                scenario.config_file.parent / "sandbox.net.xml", network.map.georeference
            )
        elif metadata is not None:
            from urban_world.real_world import build_real_world
            from urban_world.live import signal_heads, CATALOG

            geometry = compact_geometry(geometry)
            urban = build_real_world(network, metadata)
            heads = signal_heads(
                scenario.config_file.parent / "network.net.xml", network.map.georeference
            )
            check_observer(network, heads)
            probe = dict(
                kind="map",
                scenario=key,
                geometry=geometry,
                urban=urban,
                signal_heads=heads,
                vehicle_catalog=CATALOG,
                catalog=self.catalog_message(),
            )
            if len(encode_wire(probe).encode("utf-8")) > MAX_BYTES:
                raise ValueError("Godot map message exceeds buffer")
        # Commit only after successful preparation; selection cannot partially replace the owner.
        self.key = key
        self.geometry = geometry
        self.urban = urban
        self.heads = heads
        self.encoder = FrameEncoder(network)

        def tracked(s):
            a = self.factory(s, len(self.adapters) + 1)
            self.adapters.append(a)
            return a

        self.runtime = SimulationRuntime(scenario, tracked)
        self.frame = None

    @property
    def status(self):
        return self.runtime.status.value

    def state(self):
        snap = self.runtime.snapshot
        return dict(
            kind="state",
            status=self.status,
            scenario=self.key,
            tick=snap.session.tick if snap else 0,
            run_id=snap.session.run_id if snap else "",
            allowed=sorted(ALLOWED[self.status]),
            vehicle_count=len(snap.engine.vehicles)
            if snap and self.status in ("RUNNING", "PAUSED")
            else 0,
        )

    def catalog_message(self):
        rows = []
        for key, (scenario, _) in self.catalog.items():
            meta = real_metadata(scenario) if hasattr(scenario, "config_file") else None
            label = meta["label"] if meta else ""
            profile = getattr(scenario, "demand_profile", None)
            if (profile or "").startswith("c2-"):
                from scripts.compile_events import label as event_label

                label = event_label(profile)
            elif profile is not None:
                label += " / B0 " + profile.upper()
            rows.append(dict(key=key, label=label))
        return rows

    def map_message(self):
        from urban_world.live import CATALOG

        result = dict(
            kind="map",
            scenario=self.key,
            geometry=self.geometry,
            urban=self.urban,
            signal_heads=self.heads,
            vehicle_catalog=CATALOG,
        )
        rows = self.catalog_message()
        if any(r["label"] for r in rows):
            result["catalog"] = rows
        return result

    def publish(self, snap):
        self.frame = self.encoder.encode_dict(snap)
        self.frame["signals"] = [
            dict(id=s.signal_id, phase=s.phase_index, state=s.state) for s in snap.engine.signals
        ]
        self.frame["min_expected"] = snap.engine.min_expected
        event = getattr(self.runtime.engine, "event_engine", None)
        if event is not None:
            self.frame["c2_event"] = event.view()
        return self.frame

    def command(self, msg):
        if (
            not isinstance(msg, dict)
            or set(msg) - {"kind", "action", "request_id", "scenario"}
            or msg.get("kind") != "control"
        ):
            raise ValueError("invalid control envelope")
        req = msg.get("request_id")
        action = msg.get("action")
        if not isinstance(req, str) or not req or len(req) > 80 or not isinstance(action, str):
            raise ValueError("invalid request")
        if action not in ALLOWED[self.status]:
            raise ValueError("action not allowed in current state")
        if action == "select":
            self.select(msg.get("scenario"))
        elif action in ("start", "reset"):
            scenario, network = self.catalog[self.key]
            if hasattr(scenario, "config_file"):
                verify_selected_package(scenario, network)
            snap = getattr(self.runtime, action)()
            self.encoder = FrameEncoder(self.catalog[self.key][1])
            self.publish(snap)
        elif action == "stop":
            self.runtime.stop()
            self.frame = None
        else:
            getattr(self.runtime, action)()
        return self.state()

    def step(self):
        if self.status != "RUNNING":
            raise RuntimeError("not running")
        return self.publish(self.runtime.step())

    def close(self):
        self.runtime.stop()
        self.frame = None
