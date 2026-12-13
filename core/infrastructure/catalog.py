"""Deterministic GD2-B1 sidecar. SUMO coordinates (east,north,up), heading clockwise north.
Nominal lane targets are not measured FOV or field installations. No TraCI or DB writes.
"""

from collections import Counter, defaultdict
from hashlib import sha256
import json, math, re
from pathlib import Path
import xml.etree.ElementTree as ET

BUDGET = {"m01": (3, 18, 4), "m02": (2, 12, 3), "m03": (2, 12, 3), "m04": (2, 8, 2)}
CAPS = {
    "IOC": (),
    "EDGE_STATION": (),
    "CCTV_CAMERA": ("OBSERVE",),
    "RGBD_CAMERA": ("OBSERVE",),
    "TRAFFIC_DETECTOR": ("OBSERVE",),
    "TRAFFIC_LIGHT": ("SIGNAL",),
    "VARIABLE_MESSAGE_SIGN": ("ADVISE",),
    "CONTROL_CABINET": (),
    "COMMAND_UAV": (),
    "SIGNAL_UAV": ("SIGNAL",),
    "GUIDE_UAV": ("ADVISE",),
    "SCOUT_UAV": ("OBSERVE",),
}
UAV = frozenset(k for k in CAPS if k.endswith("_UAV"))
SENSORS = frozenset(("CCTV_CAMERA", "RGBD_CAMERA", "TRAFFIC_DETECTOR"))
PARENTS = {k: ("EDGE_STATION",) for k in CAPS if k != "IOC"}
PARENTS.update(
    EDGE_STATION=("IOC",),
    SIGNAL_UAV=("COMMAND_UAV",),
    GUIDE_UAV=("COMMAND_UAV",),
    SCOUT_UAV=("COMMAND_UAV",),
)


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def canonical(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(v):
    return sha256(canonical(v).encode("utf-8")).hexdigest()


def read_json(path):
    def pairs(items):
        out = {}
        for k, v in items:
            need(k not in out, "duplicate JSON key " + k)
            out[k] = v
        return out

    def bad(v):
        raise ValueError("nonfinite JSON " + v)

    return json.loads(
        Path(path).read_text(encoding="utf-8"), object_pairs_hook=pairs, parse_constant=bad
    )


def xml(path):
    raw = Path(path).read_bytes()
    need(b"<!DOCTYPE" not in raw.upper() and b"<!ENTITY" not in raw.upper(), "unsafe XML")
    return ET.fromstring(raw)


def roundp(p):
    return [round(float(x), 6) for x in p]


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def way_id(edge):
    return edge.lstrip("-").split("#", 1)[0]


def map_identity(n):
    return dict(
        map_id=n.map.map_id,
        map_revision=n.map.revision,
        map_hash=n.map.content_hash(),
        geometry_hash=n.geometry_hash(),
        network_sha256=n.raw_sha256,
    )


def lane_length(lane):
    return lane.geometry.stations()[-1]


def anchor(lane, s, height=0, lateral=0):
    """Geometry station in metres, not logical SUMO lane position."""
    length = lane_length(lane)
    need(length > 0 and 0 <= s <= length, "invalid geometry station")
    p = lane.geometry.sample(s)
    a = lane.geometry.sample(max(0, s - 0.1))
    b = lane.geometry.sample(min(length, s + 0.1))
    dx, dy = b[0] - a[0], b[1] - a[1]
    norm = math.hypot(dx, dy)
    need(norm > 0, "zero tangent")
    return roundp((p[0] + dy / norm * lateral, p[1] - dx / norm * lateral, p[2] + height))


def heading(p, q):
    return round(math.degrees(math.atan2(q[0] - p[0], q[1] - p[1])) % 360, 6) % 360


def inputs(folder, n):
    net = xml(folder / "network.net.xml")
    need(net.tag == "net", "invalid net")
    routes = xml(folder / "demand.rou.xml")
    need(routes.tag == "routes", "invalid routes")
    native = {x.get("id") for x in net.findall("tlLogic")}
    need(None not in native, "invalid TLS")
    lane_indices = {
        (e.get("id"), l.get("index")): l.get("id")
        for e in net.findall("edge")
        for l in e.findall("lane")
    }
    tls = defaultdict(set)
    for c in net.findall("connection"):
        ident = c.get("tl")
        if ident in native:
            lid = lane_indices[(c.get("from"), c.get("fromLane"))]
            need(lid in n.map.lane_index, "unknown TLS lane")
            tls[ident].add(lid)
    need(set(tls) == native, "native TLS without controlled connection")
    probe = Counter(e for r in routes.iter("route") for e in r.get("edges", "").split())
    event = read_json(folder / "event_metadata.json")
    ways = set()
    for ids in event.get("named_anchor_ways", {}).values():
        ways.update(ids)
    for k in ("main_bridge_ways", "alternate_bridge_ways"):
        ways.update(event.get(k, []))
    ways.update(way_id(e) for e in event.get("north_approach", {}).get("path", []))
    for x in event.get("ground_approaches", []):
        ways.update(way_id(e) for e in x.get("route", []))
    eligible = []
    for e in net.findall("edge"):
        rid = e.get("id")
        road = n.map.road_index[rid]
        if road.internal:
            continue
        for l in e.findall("lane"):
            allow = set(l.get("allow", "").split())
            deny = set(l.get("disallow", "").split())
            classes = {"passenger", "motorcycle", "truck", "bus", "delivery", "taxi"}
            permitted = classes if not allow or "all" in allow else classes & allow
            if "all" in deny or not (permitted - deny):
                continue
            lid = l.get("id")
            lane = n.map.lane_index[lid]
            if lane_length(lane) < 15:
                continue
            if probe[rid] or way_id(rid) in ways:
                eligible.append(lid)
    return native, dict(tls), probe, ways, sorted(eligible)


def compile_catalog(n, key, native, tls, probe, ways, eligible, budget=None):
    stations, cameras, vms = budget or BUDGET[key]
    m = n.map
    prefix = key + "-"
    controlled = {l for ids in tls.values() for l in ids}

    # Rank focus lanes by event, probe and native signal; avoid one street monopolizing placement.
    def score(lid):
        l = m.lane_index[lid]
        return (
            int(way_id(l.road_id) in ways),
            int(lid in controlled),
            probe[l.road_id],
            min(lane_length(l), 75),
        )

    candidates = sorted(eligible, key=lambda lid: (tuple(-x for x in score(lid)), lid))
    need(len(candidates) >= cameras, "insufficient eligible focus lanes")
    positions = {
        lid: anchor(
            m.lane_index[lid],
            max(0, lane_length(m.lane_index[lid]) - 5),
            6,
            m.lane_index[lid].width_m / 2 + 1.5,
        )
        for lid in candidates
    }
    chosen = []
    # Deterministic spatial diversity with soft minimum spacing; no topology inference.
    for spacing in (100, 50, 20, 0):
        for lid in candidates:
            if lid in chosen or len(chosen) >= cameras:
                continue
            if all(math.dist(positions[lid][:2], positions[x][:2]) >= spacing for x in chosen):
                chosen.append(lid)
        if len(chosen) == cameras:
            break
    need(len(chosen) == cameras, "camera budget cannot be placed")
    hubs = [chosen[0]]
    while len(hubs) < stations:
        hubs.append(
            max(
                (x for x in chosen if x not in hubs),
                key=lambda x: (min(math.dist(positions[x][:2], positions[y][:2]) for y in hubs), x),
            )
        )

    def sid(i):
        return prefix + f"station-{i + 1:02d}"

    def owner(p):
        return sid(
            min(range(stations), key=lambda i: (math.dist(p[:2], positions[hubs[i]][:2]), i))
        )

    rows = []

    def add(id, kind, parent, p, refs=(), **kw):
        row = dict(
            device_id=id,
            subtype=kind,
            parent_id=parent,
            position_xyz_m=roundp(p),
            heading_deg=0.0,
            pitch_deg=0.0,
            fov_h_deg=None,
            range_m=None,
            sample_period_ms=None,
            lane_segment_refs=list(refs),
            blind_mask_refs=[],
            capability_set=list(CAPS[kind]),
            config_enabled=True,
            provenance="MODELED_GD2_NOT_SURVEYED",
            deployment_state="NOT_DEPLOYED" if kind in UAV else "CONFIGURED_ONLY",
            native_tls_id=None,
            vms=None,
            anchor=None,
            registry_id=None,
        )
        row.update(kw)
        rows.append(row)
        return row

    def segment(lid, start=0, end=None):
        length = lane_length(m.lane_index[lid])
        return dict(
            lane_id=lid, start_m=round(start, 6), end_m=round(length if end is None else end, 6)
        )

    def attached(lid, s, h, lat):
        return dict(lane_id=lid, station_m=round(s, 6), height_m=h, lateral_m=lat)

    first = m.lane_index[hubs[0]]
    add(
        prefix + "ioc", "IOC", None, anchor(first, lane_length(first) - 5, 0, first.width_m / 2 + 5)
    )
    for i, lid in enumerate(hubs):
        lane = m.lane_index[lid]
        s = lane_length(lane) - 5
        lat = lane.width_m / 2 + 5
        p = anchor(lane, s, 0, lat)
        add(sid(i), "EDGE_STATION", prefix + "ioc", p, anchor=attached(lid, s, 0, lat))
        add(sid(i) + "-cabinet", "CONTROL_CABINET", sid(i), p, anchor=attached(lid, s, 0, lat))
        cmd = sid(i) + "-command"
        add(cmd, "COMMAND_UAV", sid(i), p)
        for role in ("SIGNAL_UAV", "GUIDE_UAV", "SCOUT_UAV"):
            add(sid(i) + "-" + role.lower().replace("_", "-"), role, cmd, p)
    for i, lid in enumerate(chosen):
        lane = m.lane_index[lid]
        s = lane_length(lane) - 5
        lat = lane.width_m / 2 + 1.5
        p = positions[lid]
        start = max(0, s - 50)
        q = lane.geometry.sample(max(0, s - 25))
        add(
            prefix + f"cam-{i + 1:03d}",
            "CCTV_CAMERA",
            owner(p),
            p,
            [segment(lid, start, s)],
            anchor=attached(lid, s, 6, lat),
            heading_deg=heading(p, q),
            pitch_deg=25.0,
            fov_h_deg=90.0,
            range_m=75.0,
            sample_period_ms=1000,
        )
    for i, lid in enumerate(chosen[:vms]):
        lane = m.lane_index[lid]
        s = max(0, lane_length(lane) - 10)
        lat = lane.width_m / 2 + 2
        p = anchor(lane, s, 5, lat)
        add(
            prefix + f"vms-{i + 1:02d}",
            "VARIABLE_MESSAGE_SIGN",
            owner(p),
            p,
            [segment(lid)],
            anchor=attached(lid, s, 5, lat),
            heading_deg=heading(p, lane.geometry.sample(max(0, s - 10))),
            vms={
                "desired_version": 0,
                "desired_message": "",
                "observed_version": None,
                "observed_message": None,
                "ack_status": "UNKNOWN",
            },
        )
    for ident in sorted(native):
        ids = sorted(tls[ident])
        need(ids, "empty TLS links")
        lid = ids[0]
        lane = m.lane_index[lid]
        p = lane.geometry.points[-1]
        # Existing native program binding only. No new signal geometry/controller.
        refs = [segment(x) for x in ids if lane_length(m.lane_index[x]) > 0]
        need(refs, "TLS has no nonzero target geometry")
        add(
            prefix + "tls-" + sha256(ident.encode()).hexdigest()[:20],
            "TRAFFIC_LIGHT",
            owner(p),
            p,
            refs,
            native_tls_id=ident,
        )
    d = dict(
        schema_version=1,
        map_identity=map_identity(n),
        config_revision="gd2-b1-r1",
        devices=sorted(rows, key=lambda r: r["device_id"]),
        clusters=[],
        service_links=sorted(
            [
                dict(resource_id=r["device_id"], capability=c, target=ref)
                for r in rows
                for c in r["capability_set"]
                for ref in r["lane_segment_refs"]
            ],
            key=canonical,
        ),
    )
    d["config_hash"] = digest(d)
    validate_catalog(d, n, native, tls)
    return d


def validate_catalog(d, n, native, tls):
    need(
        set(d)
        == {
            "schema_version",
            "map_identity",
            "config_revision",
            "devices",
            "clusters",
            "service_links",
            "config_hash",
        },
        "sidecar fields",
    )
    need(
        type(d["schema_version"]) is int
        and d["schema_version"] == 1
        and d["config_revision"] == "gd2-b1-r1",
        "schema/revision",
    )
    need(d["map_identity"] == map_identity(n), "wrong map identity")
    need(
        d["config_hash"] == digest({k: v for k, v in d.items() if k != "config_hash"}),
        "config hash",
    )
    need(d["clusters"] == [], "clusters deferred D2")
    need(isinstance(d["devices"], list) and 0 < len(d["devices"]) <= 10000, "device count")
    by = {}
    found_tls = set()
    m = n.map
    fields = {
        "device_id",
        "subtype",
        "parent_id",
        "position_xyz_m",
        "heading_deg",
        "pitch_deg",
        "fov_h_deg",
        "range_m",
        "sample_period_ms",
        "lane_segment_refs",
        "blind_mask_refs",
        "capability_set",
        "config_enabled",
        "provenance",
        "deployment_state",
        "native_tls_id",
        "vms",
        "anchor",
        "registry_id",
    }
    for r in d["devices"]:
        need(isinstance(r, dict) and set(r) == fields, "device fields")
        i = r["device_id"]
        k = r["subtype"]
        need(
            isinstance(i, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", i) and i not in by,
            "duplicate/invalid device ID",
        )
        by[i] = r
        need(k in CAPS and r["capability_set"] == list(CAPS[k]), "unsupported role/capability")
        need(
            type(r["config_enabled"]) is bool
            and r["provenance"] == "MODELED_GD2_NOT_SURVEYED"
            and r["registry_id"] is None,
            "invalid config provenance",
        )
        need(
            r["deployment_state"] == ("NOT_DEPLOYED" if k in UAV else "CONFIGURED_ONLY"),
            "invalid deployment",
        )
        need(r["blind_mask_refs"] == [], "blind masks deferred B2")
        p = r["position_xyz_m"]
        need(
            isinstance(p, list) and len(p) == 3 and all(number(x) and abs(x) <= 1e8 for x in p),
            "position",
        )
        need(
            number(r["heading_deg"])
            and 0 <= r["heading_deg"] < 360
            and number(r["pitch_deg"])
            and -90 <= r["pitch_deg"] <= 90,
            "orientation",
        )
        refs = r["lane_segment_refs"]
        need(
            isinstance(refs, list) and len({canonical(x) for x in refs}) == len(refs),
            "duplicate segment",
        )
        for ref in refs:
            need(
                set(ref) == {"lane_id", "start_m", "end_m"} and ref["lane_id"] in m.lane_index,
                "unknown lane",
            )
            a, b = ref["start_m"], ref["end_m"]
            need(
                number(a)
                and number(b)
                and 0 <= a < b <= lane_length(m.lane_index[ref["lane_id"]]) + 1e-6,
                "segment bounds",
            )
        if k in UAV or k in ("IOC", "EDGE_STATION", "CONTROL_CABINET"):
            need(not refs, "un-deployed/nonservice resource has targets")
        if k in SENSORS:
            need(
                refs
                and number(r["fov_h_deg"])
                and 0 < r["fov_h_deg"] <= 180
                and number(r["range_m"])
                and 0 < r["range_m"] <= 1000
                and type(r["sample_period_ms"]) is int
                and r["sample_period_ms"] in (1000, 2000, 5000),
                "sensor config",
            )
        else:
            need(
                all(r[x] is None for x in ("fov_h_deg", "range_m", "sample_period_ms")),
                "unexpected sensor config",
            )
        if r["anchor"] is not None:
            a = r["anchor"]
            need(
                set(a) == {"lane_id", "station_m", "height_m", "lateral_m"}
                and a["lane_id"] in m.lane_index
                and all(number(a[x]) for x in ("station_m", "height_m", "lateral_m"))
                and 0 <= a["height_m"] <= 20
                and abs(a["lateral_m"]) <= 20,
                "anchor",
            )
            lane = m.lane_index[a["lane_id"]]
            need(
                math.dist(
                    p,
                    anchor(
                        lane, min(a["station_m"], lane_length(lane)), a["height_m"], a["lateral_m"]
                    ),
                )
                < 1e-4
                and 0 <= a["station_m"] <= lane_length(lane) + 1e-6,
                "position/anchor mismatch",
            )
        elif k in SENSORS or k in ("VARIABLE_MESSAGE_SIGN", "EDGE_STATION", "CONTROL_CABINET"):
            raise ValueError("required placement anchor")
        if k == "TRAFFIC_LIGHT":
            ident = r["native_tls_id"]
            need(ident in native and ident not in found_tls, "invented/duplicate TLS")
            found_tls.add(ident)
            need(
                {x["lane_id"] for x in refs}
                == {x for x in tls[ident] if lane_length(m.lane_index[x]) > 0},
                "TLS target mismatch",
            )
        else:
            need(r["native_tls_id"] is None, "non TLS binding")
        if k == "VARIABLE_MESSAGE_SIGN":
            need(
                r["vms"]
                == {
                    "desired_version": 0,
                    "desired_message": "",
                    "observed_version": None,
                    "observed_message": None,
                    "ack_status": "UNKNOWN",
                }
                and refs,
                "invalid initial VMS",
            )
        else:
            need(r["vms"] is None, "unexpected VMS")
    need(found_tls == native, "missing native TLS")
    need(sum(r["subtype"] == "IOC" for r in by.values()) == 1, "IOC count")
    for r in by.values():
        k = r["subtype"]
        p = r["parent_id"]
        if k == "IOC":
            need(p is None, "IOC parent")
        else:
            need(
                p in by and by[p]["subtype"] in PARENTS[k] and p != r["device_id"],
                "invalid parent scope",
            )
            if k in UAV:
                need(
                    r["position_xyz_m"] == by[p]["position_xyz_m"],
                    "un-deployed UAV must be at parent anchor",
                )
    expected = sorted(
        [
            dict(resource_id=r["device_id"], capability=c, target=ref)
            for r in by.values()
            for c in r["capability_set"]
            for ref in r["lane_segment_refs"]
        ],
        key=canonical,
    )
    need(d["service_links"] == expected, "service link mismatch")
    return by


def report(d, n, eligible):
    intervals = defaultdict(list)
    for r in d["devices"]:
        if r["subtype"] in SENSORS:
            for s in r["lane_segment_refs"]:
                intervals[s["lane_id"]].append((s["start_m"], s["end_m"]))
    union = overlap = 0.0
    for spans in intervals.values():
        events = sorted({v for s in spans for v in s})
        for a, b in zip(events, events[1:]):
            count = sum(x <= a and b <= y for x, y in spans)
            union += (b - a) if count else 0
            overlap += (b - a) if count > 1 else 0
    target = sum(lane_length(n.map.lane_index[x]) for x in eligible)
    network = sum(lane_length(l) for l in n.map.lanes if not n.map.road_index[l.road_id].internal)
    return dict(
        map_identity=d["map_identity"],
        config_hash=d["config_hash"],
        counts=dict(Counter(r["subtype"] for r in d["devices"])),
        focus_lane_count=len(eligible),
        focus_length_m=round(target, 3),
        external_lane_length_m=round(network, 3),
        nominal_target_union_m=round(union, 3),
        nominal_overlap_m=round(overlap, 3),
        nominal_focus_unassigned_m=round(max(0, target - union), 3),
        nominal_focus_fraction=union / target if target else None,
        nominal_external_fraction=union / network if network else None,
        active_capabilities=0,
        scope="DECLARED_SEGMENTS_ONLY_NOT_FOV_NOT_FIELD_COVERAGE",
    )
