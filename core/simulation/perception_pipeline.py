"""Deterministic tick-driven sensing, station fusion and graph projection.
Only the sensor input sees native vehicles. Graph/cluster use station projection.
No extra native connection; no unbounded history. Projection is lazy and cached.
"""

from collections import Counter
import time

from core.clusters.model import ClusterTopology
from core.graphs.loader import load_graph
from core.infrastructure.catalog import UAV, read_json
from core.perception.engine import TruthFrame, TruthVehicle
from core.perception.station import PerceptionReadModel, load_layout, WORKER_KEYS
from shared.contracts.session_v1 import json_copy


class PerceptionPipeline:
    def __init__(self, session):
        from scripts.compile_infrastructure import MAPS, OUT

        key = next(k for k, v in MAPS.items() if v == session["map_id"])
        config = read_json(OUT / (key + ".json"))
        identity = {
            k: session[k]
            for k in ("session_id", "run_id", "map_id", "map_revision", "map_hash", "geometry_hash")
        }
        identity["config_hash"] = config["config_hash"]
        self.layout, self.sensor = load_layout(identity, retain_network=True)
        self.graph = load_graph(identity, self.layout)
        self.cluster = ClusterTopology(self.graph)
        self.model = PerceptionReadModel()
        self.model.connect()
        self.packets = {}
        self.faults = {}
        self.cutoffs = {}
        self.seq = 0
        self.cache = None
        self.signature = None
        self.force = True
        self.closed = False
        self.last_tick = -1

    def set_fault(self, device_id, fault, tick):
        d = self.layout.devices.get(device_id)
        if d is None or d["subtype"] in UAV or d["subtype"] == "IOC":
            raise ValueError("INVALID_FAULT_TARGET")
        if fault not in ("LINK_OFFLINE", "HARDWARE_FAULT", None):
            raise ValueError("INVALID_FAULT")
        if fault is None and device_id not in self.faults:
            raise ValueError("NOT_FAULTED")
        # Use the same recovery rule as the existing sensor worker: no old sample.
        if fault is None:
            if d["subtype"] in ("CCTV_CAMERA", "EDGE_STATION"):
                self.faults[device_id] = "RECOVERING"
            else:
                self.faults.pop(device_id)
        else:
            self.faults[device_id] = fault
        for cid, c in self.layout.cameras.items():
            if device_id in (cid, c.station_id):
                self.packets.pop(cid, None)
                self.cutoffs[cid] = tick
        self.force = True

    def update(self, session, snapshot, notice=None):
        if self.closed or session["run_id"] != self.layout.identity["run_id"]:
            raise ValueError("PERCEPTION_RUN_MISMATCH")
        tick = session["tick"]
        state = snapshot.engine
        if tick < self.last_tick:
            raise ValueError("PERCEPTION_TICK_REGRESSION")
        changed = False
        if tick > self.last_tick:
            self.last_tick = tick
            if state.unavailable:
                self.packets.clear()
                # A missing native frame invalidates crossings; next ingest sees a gap.
                changed = True
            else:
                fresh = self.sensor.ingest(
                    TruthFrame(tick, tuple(TruthVehicle.from_native(v) for v in state.vehicles)),
                    wall_ms=time.time_ns() // 1000000,
                )
                for p in fresh:
                    cid = p["device_id"]
                    c = self.layout.cameras[cid]
                    if any(
                        self.faults.get(x) in ("LINK_OFFLINE", "HARDWARE_FAULT")
                        for x in (cid, c.station_id)
                    ) or p["sample_tick"] <= max(
                        self.cutoffs.get(cid, -1), self.model.cutoffs.get(cid, -1)
                    ):
                        continue
                    self.packets[cid] = p
                    changed = True
                for did, f in list(self.faults.items()):
                    if f != "RECOVERING":
                        continue
                    affected = [
                        cid
                        for cid, c in self.layout.cameras.items()
                        if did in (cid, c.station_id)
                        and all(
                            self.faults.get(x) not in ("LINK_OFFLINE", "HARDWARE_FAULT")
                            for x in (cid, c.station_id)
                        )
                    ]
                    if affected and all(
                        cid in self.packets
                        and self.packets[cid]["sample_tick"] > self.model.cutoffs.get(cid, -1)
                        for cid in affected
                    ):
                        self.faults.pop(did)
                        changed = True
        sig = (session["status"], notice)
        if not (
            self.force
            or changed
            or sig != self.signature
            or self.model.wire is None
            or tick - self.model.wire["tick"] >= 5
        ):
            # Keep receiver connection live without pretending a new sample arrived.
            self.model.accept(self.model.wire)
            return
        self.signature = sig
        self.force = False
        public = {
            cid: p
            for cid, p in self.packets.items()
            if cid not in self.faults and self.layout.cameras[cid].station_id not in self.faults
        }
        tls = {}
        vms = {}
        signals = {s.signal_id: s for s in state.signals}
        for did, d in self.layout.devices.items():
            if did in self.faults or d["parent_id"] in self.faults or not d["config_enabled"]:
                continue
            if d["subtype"] == "TRAFFIC_LIGHT" and d["native_tls_id"] in signals:
                s = signals[d["native_tls_id"]]
                tls[did] = dict(
                    native_tls_id=s.signal_id,
                    phase_index=s.phase_index,
                    state=s.state,
                    sample_tick=tick,
                )
            elif d["subtype"] == "VARIABLE_MESSAGE_SIGN":
                vms[did] = dict(
                    desired_version=0,
                    observed_version=0,
                    observed_message="",
                    ack_status="CONFIRMED",
                    provenance="MODELED_SIMULATOR_READBACK",
                )
        self.seq += 1
        stats = {k: 0 for k in WORKER_KEYS}
        stats.update(self.sensor.stats)
        wire = dict(
            schema_version=1,
            kind="perception_latest",
            session_id=session["session_id"],
            seq=self.seq,
            status=session["status"],
            identity=dict(self.layout.identity),
            tick=tick,
            profile_hash=self.layout.profile_hash,
            packets=[public[k] for k in sorted(public)],
            faults=dict(self.faults),
            tls=tls,
            vms=vms,
            worker=stats,
        )
        if notice is not None:
            wire["road_notice"] = dict(notice)
        self.model.accept(wire, self.layout)
        self.cache = None

    def projections(self):
        if self.closed or self.model.wire is None:
            raise ValueError("NO_PERCEPTION_DATA")
        self.model.accept(self.model.wire)
        key = (self.model.seq, self.model.status())
        if self.cache is None or self.cache[0] != key:
            p = self.model.projection()
            g = self.graph.project(p)
            c = self.cluster.project(g)
            self.cache = (key, p, g, c)
        return self.cache[1:]

    def summary(self):
        p, g, c = self.projections()
        count = Counter(
            r["observation_state"] for r in p["devices"] if r["subtype"] == "CCTV_CAMERA"
        )
        observed = sum(r["available_camera_count"] for r in p["stations"])
        return json_copy(
            dict(
                status="AVAILABLE"
                if observed > 0 and p["status"] in ("RUNNING", "PAUSED")
                else "UNAVAILABLE",
                source="P_SIM",
                identity=p["identity"],
                tick=p["tick"],
                quality=p["status"],
                stations=p["stations"],
                device_count=len(p["devices"]),
                camera_quality=dict(count),
                coverage=p["coverage"],
                graph=dict(
                    topology_hash=g["topology_hash"],
                    lanes=len(self.graph.lanes),
                    roads=len(self.graph.roads),
                    connections=len(self.graph.connections),
                    devices=len(self.graph.devices),
                    relations=len(self.graph.links),
                    observed_lanes=sum(r["count_visible"] is not None for r in g["lanes"].values()),
                    coverage=g["coverage"],
                ),
                clusters=dict(
                    cluster_hash=c["cluster_hash"],
                    count=len(c["clusters"]),
                    boundary_messages=len(c["exchange"].messages),
                    adjacency_count=len(self.cluster.adjacency),
                ),
                road_notice=p.get("road_notice"),
                worker=p["worker"],
            )
        )

    def page(self, kind, offset, limit):
        if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 100:
            raise ValueError("PAGE_RANGE")
        p, g, c = self.projections()
        if kind == "stations":
            rows = p["stations"]
        elif kind == "devices":
            rows = g["devices"]
        elif kind == "traffic":
            ids = sorted(self.graph.lanes)
            return json_copy(
                dict(
                    status=p["status"],
                    identity=p["identity"],
                    tick=p["tick"],
                    total=len(ids),
                    items=[self.graph.lane_state(g, lid) for lid in ids[offset : offset + limit]],
                )
            )
        elif kind == "relations":
            rows = list(self.graph.relation_rows(g))
        elif kind == "clusters":
            rows = c["clusters"]
        elif kind == "boundaries":
            rows = [c["exchange"].messages[k] for k in sorted(c["exchange"].messages)]
        elif kind == "adjacency":
            rows = self.cluster.adjacency
        else:
            raise ValueError("UNKNOWN_OBSERVATION_PAGE")
        return json_copy(
            dict(
                status=p["status"],
                identity=p["identity"],
                tick=p["tick"],
                total=len(rows),
                items=rows[offset : offset + limit],
            )
        )

    def close(self):
        self.closed = True
        self.model.disconnect()
        self.cache = None
        self.packets.clear()
