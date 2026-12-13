"""GD2-C operational receiver. Only modeled observation packets and typed device readback.
No truth frame, TraCI, registry mutation, authority or cross-cluster decisions.
"""

from collections import defaultdict, deque
from dataclasses import dataclass
from math import isfinite
import time
from core.infrastructure.catalog import need, digest, canonical, UAV
from .coverage import merge, EPS
from .observation import validate_observation

IDENTITY_KEYS = (
    "map_id",
    "map_revision",
    "map_hash",
    "geometry_hash",
    "config_hash",
    "session_id",
    "run_id",
)
MAX_WIRE = 8 * 1024 * 1024
STATUSES = ("NEW", "STOPPED", "RUNNING", "PAUSED", "FAILED", "UNSUPPORTED", "ERROR")
WIRE_FIELDS = {
    "schema_version",
    "kind",
    "session_id",
    "seq",
    "status",
    "identity",
    "tick",
    "profile_hash",
    "packets",
    "faults",
    "tls",
    "vms",
    "worker",
}
FAULTS = ("LINK_OFFLINE", "HARDWARE_FAULT", "RECOVERING")
WORKER_KEYS = {
    "mailbox_drops",
    "frames",
    "gaps",
    "packets",
    "dropped",
    "delivered",
    "max_pending",
    "processing_us",
}


def integer(x):
    return type(x) is int and x >= 0


def length(spans):
    return sum(b - a for a, b in merge(spans))


def union_by_lane(cov):
    spans = defaultdict(list)
    for rows in cov.values():
        for lid, ranges in rows.items():
            spans[lid].extend(ranges)
    return {lid: merge(v) for lid, v in spans.items()}


@dataclass(frozen=True)
class Layout:
    identity: dict
    devices: dict
    cameras: dict
    coverage: dict
    lane_lengths: dict
    profile_hash: str
    graph_network: object = None
    graph_folder: object = None

    def __post_init__(self):
        need(set(self.identity) == set(IDENTITY_KEYS), "layout identity")
        need(set(self.cameras) == set(self.coverage), "camera coverage mismatch")
        for cid, c in self.cameras.items():
            need(
                cid in self.devices
                and self.devices[cid]["parent_id"] == c.station_id
                and self.devices[c.station_id]["subtype"] == "EDGE_STATION",
                "camera scope",
            )

    @property
    def stations(self):
        return sorted(k for k, r in self.devices.items() if r["subtype"] == "EDGE_STATION")


def load_layout(identity, *, retain_network=False):
    # Local canonical/config only, independently recomputed on each map/run bootstrap.
    from scripts.compile_sensor_coverage import load
    from scripts.compile_infrastructure import MAPS
    from .engine import SensorEngine

    key = next((k for k, v in MAPS.items() if v == identity["map_id"]), None)
    need(key is not None, "unsupported map")
    folder, s, n, d, index, cams, cov, focus = load(key)
    need(
        all(
            d["map_identity"][k] == identity[k]
            for k in ("map_id", "map_revision", "map_hash", "geometry_hash")
        )
        and d["config_hash"] == identity["config_hash"],
        "layout differs from local baseline",
    )
    engine = SensorEngine(index=index, cameras=cams, coverage=cov, identity=identity)
    return Layout(
        dict(identity),
        {r["device_id"]: r for r in d["devices"]},
        {c.device_id: c for c in cams},
        cov,
        {lid: l.geometry.stations()[-1] for lid, l in index.lanes.items()},
        engine.profile_hash,
        n if retain_network else None,
        folder if retain_network else None,
    ), engine


def validate_wire(w):
    need(
        isinstance(w, dict)
        and set(w) in (WIRE_FIELDS, WIRE_FIELDS | {"road_notice"})
        and type(w["schema_version"]) is int
        and w["schema_version"] == 1
        and w["kind"] == "perception_latest",
        "perception envelope",
    )
    need(
        isinstance(w["session_id"], str)
        and 0 < len(w["session_id"]) <= 128
        and integer(w["seq"])
        and w["status"] in STATUSES,
        "perception status",
    )
    need(
        isinstance(w["packets"], list)
        and len(w["packets"]) <= 100
        and isinstance(w["faults"], dict)
        and len(w["faults"]) <= 1000
        and isinstance(w["tls"], dict)
        and len(w["tls"]) <= 1000
        and isinstance(w["vms"], dict)
        and len(w["vms"]) <= 1000,
        "perception bounds",
    )
    need(
        isinstance(w["worker"], dict)
        and set(w["worker"]) == WORKER_KEYS
        and all(integer(v) for v in w["worker"].values()),
        "worker counters",
    )
    active = w["status"] in ("RUNNING", "PAUSED")
    if active:
        i = w["identity"]
        need(
            isinstance(i, dict)
            and set(i) == set(IDENTITY_KEYS)
            and all(isinstance(v, str) and 0 < len(v) <= 256 for v in i.values())
            and i["session_id"] == w["session_id"]
            and integer(w["tick"])
            and isinstance(w["profile_hash"], str)
            and len(w["profile_hash"]) == 64,
            "run identity",
        )
    else:
        need(
            w["identity"] is None
            and w["tick"] is None
            and w["profile_hash"] is None
            and not any(w[k] for k in ("packets", "faults", "tls", "vms")),
            "inactive payload",
        )
    if "road_notice" in w:
        from core.graphs.model import notice_shape

        need(active, "notice on inactive stream")
        notice_shape(w["road_notice"])
    need(len(canonical(w).encode("utf-8")) <= MAX_WIRE, "wire size")
    return w


class EdgeStationAgent:
    def __init__(self, station_id, layout):
        self.station_id = station_id
        self.layout = layout
        self.latest = {}
        self.last_seq = {}
        self.received_wall_ms = {}
        self.cameras = {cid: c for cid, c in layout.cameras.items() if c.station_id == station_id}

    def ingest(self, p, current_tick):
        cid = p["device_id"]
        need(cid in self.cameras, "station scope")
        c = self.cameras[cid]
        need(p["sample_tick"] <= current_tick, "future observation")
        prior = self.latest.get(cid)
        last = self.last_seq.get(cid, -1)
        if p["seq"] == last:
            need(prior is not None and p == prior, "conflicting repeat")
            return False
        validate_observation(
            p,
            self.layout.identity,
            c,
            self.layout.coverage[cid],
            self.layout.profile_hash,
            last_seq=last,
        )
        self.latest[cid] = p
        self.last_seq[cid] = p["seq"]
        self.received_wall_ms[cid] = time.time_ns() // 1000000
        return True


QUALITY_ORDER = {"OBSERVED": 0, "ESTIMATED": 1, "PARTIAL": 2}


def fuse_lane(rows, lane_length):
    """Greedy disjoint whole intervals at one sample tick. Never split an aggregate.
    Coverage union != metric coverage. Distinct crossing lines remain separate.
    """
    if not rows:
        return dict(
            quality="UNKNOWN",
            available_union_m=0.0,
            selected_union_m=0.0,
            count_visible=None,
            mean_speed_mps=None,
            queue_visible_m=None,
            queue_censored=True,
            selected=[],
            overlap_ambiguous=False,
        )
    newest = max(r["sample_tick"] for r in rows)
    selected = []
    for r in sorted(
        (r for r in rows if r["sample_tick"] == newest),
        key=lambda r: (
            QUALITY_ORDER[r["quality"]],
            -(r["end_m"] - r["start_m"]),
            r["device_id"],
            r["start_m"],
        ),
    ):
        if any(
            min(r["end_m"], x["end_m"]) >= max(r["start_m"], x["start_m"]) - EPS for x in selected
        ):
            continue
        selected.append(r)
    spans = lambda rs: [(r["start_m"], r["end_m"]) for r in rs]
    available = length(spans(rows))
    selected_len = length(spans(selected))
    count = sum(r["count_visible"] for r in selected)
    samples = sum(r["sample_n"] for r in selected)
    speed = (
        sum(r["mean_speed_mps"] * r["sample_n"] for r in selected if r["sample_n"]) / samples
        if samples
        else None
    )
    # A selected interval's local queue is a lower-scope metric, not a concatenated queue.
    ambiguous = any(
        (r["start_m"], r["end_m"]) not in {(x["start_m"], x["end_m"]) for x in selected}
        for r in rows
        if r["sample_tick"] == newest
        and any(
            min(r["end_m"], x["end_m"]) > max(r["start_m"], x["start_m"]) + EPS for x in selected
        )
    )
    partial = selected_len + EPS < lane_length or any(r["quality"] == "PARTIAL" for r in selected)
    return dict(
        quality="PARTIAL"
        if partial
        else "ESTIMATED"
        if any(r["quality"] == "ESTIMATED" for r in selected)
        else "OBSERVED",
        available_union_m=available,
        selected_union_m=selected_len,
        count_visible=count,
        mean_speed_mps=speed,
        queue_visible_m=max(r["queue_visible_m"] for r in selected),
        queue_censored=partial or len(selected) > 1 or any(r["queue_censored"] for r in selected),
        selected=selected,
        overlap_ambiguous=ambiguous,
        sample_tick=newest,
    )


class PerceptionReadModel:
    """Latest state only, bounded event ring; clock is receiver monotonic wall time."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.layout = None
        self.agents = {}
        self.wire = None
        self.connected = False
        self.last_seen = None
        self.last_progress = None
        self.events = deque(maxlen=256)
        self.rejected = 0
        self.retired = set()
        self.session = None
        self.seq = -1
        self.cutoffs = {}
        self.faults = {}

    def connect(self):
        self.connected = True
        self.last_seen = None
        self.last_progress = None
        self.wire = None
        self.layout = None
        self.agents = {}
        self.retired.clear()
        self.seq = -1
        self.session = None
        self.cutoffs = {}
        self.faults = {}
        self.events.clear()

    def disconnect(self):
        self.connected = False

    def accept(self, w, layout=None):
        # Validate and commit atomically: stage bounded packet dictionaries, never mutate on reject.
        try:
            self._accept(w, layout)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            self.rejected += 1
            raise ValueError("invalid perception message") from None

    def _accept(self, w, layout):
        validate_wire(w)
        need(self.connected, "not connected")
        now = self.clock()
        need(self.session is None or self.session == w["session_id"], "session changed")
        need(w["seq"] >= self.seq, "old stream sequence")
        if w["seq"] == self.seq:
            need(w == self.wire, "conflicting heartbeat")
            self.last_seen = now
            return
        i = w["identity"]
        old = self.wire
        old_i = old["identity"] if old else None
        same = i is not None and i == old_i
        if i is not None:
            need(i["run_id"] not in self.retired, "retired run")
            if same:
                need(w["tick"] >= old["tick"], "old tick")
            else:
                need(old_i is None or i["run_id"] != old_i["run_id"], "same run changed identity")
            l = self.layout if same else layout
            need(
                l is not None and l.identity == i and l.profile_hash == w["profile_hash"],
                "layout/profile mismatch",
            )
            agents = {s: EdgeStationAgent(s, l) for s in l.stations}
            if same:
                for sid, a in agents.items():
                    a.latest = dict(self.agents[sid].latest)
                    a.last_seq = dict(self.agents[sid].last_seq)
                    a.received_wall_ms = dict(self.agents[sid].received_wall_ms)
            faults = w["faults"]
            need(
                all(
                    k in l.devices
                    and l.devices[k]["subtype"] not in UAV
                    and l.devices[k]["subtype"] != "IOC"
                    and v in FAULTS
                    for k, v in faults.items()
                ),
                "fault scope",
            )
            # Recovery cannot reuse a sample preceding a fault or recovery transition.
            cutoffs = dict(self.cutoffs) if same else {}
            prior_faults = self.faults if same else {}

            def blocked(cid, fs):
                return cid in fs or l.cameras[cid].station_id in fs

            for cid, c in l.cameras.items():
                if blocked(cid, faults) or blocked(cid, prior_faults):
                    if blocked(cid, faults):
                        cutoffs[cid] = max(cutoffs.get(cid, -1), w["tick"])
                    elif blocked(cid, prior_faults):
                        cutoffs[cid] = max(cutoffs.get(cid, -1), old["tick"] if same else -1)
                    agents[c.station_id].latest.pop(cid, None)
            seen = set()
            for p in w["packets"]:
                cid = p["device_id"]
                need(
                    cid in l.cameras and cid not in seen and not blocked(cid, faults),
                    "duplicate/blocked camera",
                )
                seen.add(cid)
                need(p["sample_tick"] > cutoffs.get(cid, -1), "pre-recovery observation")
                agents[l.cameras[cid].station_id].ingest(p, w["tick"])
            # Sender snapshot is complete latest set; absent camera is not a valid zero or old measurement.
            for a in agents.values():
                for cid in set(a.latest) - seen:
                    a.latest.pop(cid)
            for did, r in w["tls"].items():
                need(
                    did in l.devices
                    and l.devices[did]["subtype"] == "TRAFFIC_LIGHT"
                    and did not in faults
                    and l.devices[did]["parent_id"] not in faults
                    and isinstance(r, dict)
                    and set(r) == {"native_tls_id", "phase_index", "state", "sample_tick"}
                    and r["native_tls_id"] == l.devices[did]["native_tls_id"]
                    and integer(r["phase_index"])
                    and isinstance(r["state"], str)
                    and 0 < len(r["state"]) <= 2048
                    and all(c in "rRyYgGoOuUsS" for c in r["state"])
                    and integer(r["sample_tick"])
                    and r["sample_tick"] <= w["tick"],
                    "TLS readback",
                )
            for did, r in w["vms"].items():
                need(
                    did in l.devices
                    and l.devices[did]["subtype"] == "VARIABLE_MESSAGE_SIGN"
                    and did not in faults
                    and l.devices[did]["parent_id"] not in faults
                    and r
                    == {
                        "desired_version": 0,
                        "observed_version": 0,
                        "observed_message": "",
                        "ack_status": "CONFIRMED",
                        "provenance": "MODELED_SIMULATOR_READBACK",
                    },
                    "VMS readback",
                )
        else:
            l = None
            agents = {}
            cutoffs = {}
            faults = {}
            prior_faults = {}
        if old_i and old_i != i:
            need(len(self.retired) < 10000, "retired run bound")
            self.retired.add(old_i["run_id"])
        if not same or old["tick"] != w["tick"] or old["status"] != w["status"]:
            self.last_progress = now
        if same:
            for did in sorted(set(prior_faults) | set(faults)):
                if prior_faults.get(did) != faults.get(did):
                    self.events.append(
                        dict(
                            tick=w["tick"],
                            device_id=did,
                            before=prior_faults.get(did),
                            after=faults.get(did),
                            source="MODELED_DEVICE_READBACK",
                        )
                    )
        else:
            self.events.clear()
        self.layout = l
        self.agents = agents
        self.cutoffs = cutoffs
        self.faults = dict(faults)
        self.wire = w
        self.seq = w["seq"]
        self.session = w["session_id"]
        self.last_seen = now

    def status(self):
        if not self.connected:
            return "DISCONNECTED"
        if not self.wire:
            return "RESYNC"
        if self.last_seen is None or self.clock() - self.last_seen > 3:
            return "DISCONNECTED"
        if self.wire["status"] == "RUNNING" and (
            self.last_progress is None or self.clock() - self.last_progress > 3
        ):
            return "STALE"
        return self.wire["status"]

    def projection(self, station_id=None, lane_id=None):
        status = self.status()
        l = self.layout
        w = self.wire
        result = dict(
            schema_version=1,
            source="P_SIM",
            status=status,
            identity=None if l is None else dict(l.identity),
            tick=None if l is None else w["tick"],
            stations=[],
            devices=[],
            coverage=None,
            lanes={},
            events=list(self.events),
            rejected=self.rejected,
            worker=None if not w else dict(w["worker"]),
        )
        if l is None:
            return result
        if station_id is not None:
            need(station_id in self.agents, "unknown station")
        if lane_id is not None:
            need(lane_id in l.lane_lengths, "unknown eligible lane")
        ids = set(l.cameras) if station_id is None else set(self.agents[station_id].cameras)
        if station_id is not None:
            result["events"] = [
                e
                for e in result["events"]
                if e["device_id"] == station_id
                or l.devices[e["device_id"]]["parent_id"] == station_id
            ]
            result["worker"] = None
            result["rejected"] = None
        nominal = union_by_lane({k: l.coverage[k] for k in ids})
        active = {}
        rows = defaultdict(list)
        states = {}
        tick = w["tick"]
        live = status in ("RUNNING", "PAUSED")
        for cid in sorted(ids):
            c = l.cameras[cid]
            p = self.agents[c.station_id].latest.get(cid)
            fault = self.faults.get(cid) or self.faults.get(c.station_id)
            age = None if p is None else (tick - p["sample_tick"]) * 100
            quality = (
                "UNKNOWN"
                if fault or p is None
                else "STALE"
                if status == "STALE" or live and age > 2 * c.period_ms
                else "UNKNOWN"
                if not live
                else "OBSERVED"
            )
            if quality == "OBSERVED":
                active[cid] = l.coverage[cid]
                qualities = {m["quality"] for m in p["measurements"]}
                quality = (
                    "PARTIAL"
                    if "PARTIAL" in qualities
                    else "ESTIMATED"
                    if "ESTIMATED" in qualities
                    else "OBSERVED"
                )
                for m in p["measurements"]:
                    rows[m["lane_id"]].append(
                        dict(
                            m,
                            device_id=cid,
                            sample_tick=p["sample_tick"],
                            window_start_sim_ms=p["window_start_sim_ms"],
                            window_end_sim_ms=p["window_end_sim_ms"],
                            produced_wall_ms=p["produced_wall_ms"],
                            received_wall_ms=self.agents[c.station_id].received_wall_ms.get(cid),
                        )
                    )
            states[cid] = dict(
                device_id=cid,
                station_id=c.station_id,
                subtype="CCTV_CAMERA",
                link_state="UNKNOWN"
                if not live
                else "OFFLINE"
                if fault == "LINK_OFFLINE"
                else "UNKNOWN"
                if fault == "RECOVERING"
                else "ONLINE",
                hardware_state="FAULT"
                if live and fault == "HARDWARE_FAULT"
                else "UNKNOWN"
                if not live or fault
                else "OK",
                observation_state=quality,
                last_sample_sim_ms=None if p is None else p["sample_tick"] * 100,
                age_sim_ms=age,
                produced_wall_ms=None if p is None else p["produced_wall_ms"],
                received_wall_ms=None
                if p is None
                else self.agents[c.station_id].received_wall_ms.get(cid),
                active_capabilities=["OBSERVE"] if cid in active else [],
                reason=fault
                or ("NO_CURRENT_SAMPLE" if cid not in active else "MODELED_OBSERVATION"),
            )
        available = union_by_lane(active)
        n = sum(length(v) for v in nominal.values())
        a = sum(length(v) for v in available.values())
        den = sum(l.lane_lengths.values()) if station_id is None else n
        result["coverage"] = dict(
            scope="ELIGIBLE_NETWORK" if station_id is None else "STATION_NOMINAL_SCOPE",
            denominator_m=den,
            nominal_union_m=n,
            available_union_m=a,
            missing_nominal_m=max(0, n - a),
            unknown_target_m=max(0, den - a),
            available_fraction=a / den if den else None,
        )
        if lane_id is not None and station_id is not None:
            need(lane_id in nominal, "lane outside station scope")
        for lid in [lane_id] if lane_id is not None else sorted(nominal):
            result["lanes"][lid] = dict(
                fuse_lane(rows[lid], l.lane_lengths[lid]),
                lane_length_m=l.lane_lengths[lid],
                nominal_union_m=length(nominal.get(lid, ())),
                available_intervals=available.get(lid, ()),
                scope="SELECTED_OBSERVED_INTERVALS_NOT_WHOLE_LANE",
            )
        for sid in [station_id] if station_id is not None else l.stations:
            cids = set(self.agents[sid].cameras)
            result["stations"].append(
                dict(
                    station_id=sid,
                    link_state="OFFLINE"
                    if live and self.faults.get(sid) == "LINK_OFFLINE"
                    else "UNKNOWN"
                    if not live or sid in self.faults
                    else "ONLINE",
                    camera_count=len(cids),
                    available_camera_count=len(cids & set(active)),
                )
            )
        result["devices"] = list(states.values())
        for did, d in sorted(l.devices.items()):
            if (
                did in l.cameras
                or station_id is not None
                and not (
                    did == station_id
                    or d["parent_id"] == station_id
                    or d["parent_id"] in l.devices
                    and l.devices[d["parent_id"]]["parent_id"] == station_id
                )
            ):
                continue
            fault = self.faults.get(did) or self.faults.get(d["parent_id"])
            readback = (w["tls"].get(did) or w["vms"].get(did)) if live and not fault else None
            result["devices"].append(
                dict(
                    device_id=did,
                    station_id=d["parent_id"],
                    subtype=d["subtype"],
                    link_state="UNKNOWN"
                    if not live or d["subtype"] in UAV
                    else "OFFLINE"
                    if fault == "LINK_OFFLINE"
                    else "UNKNOWN"
                    if fault == "RECOVERING"
                    else "ONLINE",
                    hardware_state="FAULT" if live and fault == "HARDWARE_FAULT" else "UNKNOWN",
                    observation_state="OBSERVED" if readback is not None else "UNKNOWN",
                    active_capabilities=[],
                    deployment_state=d["deployment_state"],
                    readback=readback,
                    reason=fault or "NO_ACTUATION_GRANT",
                )
            )
        if station_id is None and live and "road_notice" in w:
            result["road_notice"] = dict(w["road_notice"])
        return result
