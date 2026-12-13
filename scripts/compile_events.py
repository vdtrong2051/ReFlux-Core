"""Map-bound event scenarios. C1 OD/permissions remain authoritative. No external actuation.
Plans are immutable inputs; all mutations and readback occur on the owning TraCI connection.
"""

from pathlib import Path
from dataclasses import replace
import collections, math, xml.etree.ElementTree as ET
from scripts import generate_demand as d

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "urban": "m01",
    "construction": "m02",
    "diff": "m03",
    "flood": "m03",
    "highway": "m04",
    "demo": "m01",
}
LABELS = {
    "urban": "Ùn tắc Điện Biên Phủ",
    "construction": "Thi công cầu Hòa Xuân",
    "diff": "DIFF · phân luồng cầu Sông Hàn",
    "flood": "Ngập giả định ven sông Hàn",
    "highway": "Sự cố hành lang Túy Loan",
    "demo": "Kiểm tra sự kiện ngắn",
}
CLASSES = tuple(v["vClass"] for v in d.TYPES.values())


def native_lanes(net, edges):
    return [l.get("id") for e in edges for l in net.edges[e].findall("lane")]


def pick_path(net, group):
    return next(x["edges"] for x in net.restr["paths"] if x["group"] == group)


def vehicles(root):
    return {x.get("id"): x for x in root.findall("vehicle")}


def path(v):
    return v.find("route").get("edges").split()


def valid_input(net, case, plan, base, event):
    d.req(
        case in CASES
        and net.key == CASES[case]
        and plan["case"] == case
        and plan["map_key"] == net.key,
        "C2 map/case mismatch",
    )
    d.req(
        plan["schema_version"] == 1
        and plan["revision"] == "r2"
        and plan["seed"] == d.SEED
        and plan["step_ms"] == 100,
        "C2 identity",
    )
    d.req(
        plan["network_sha256"] == d.sha(net.pkg / "network.net.xml")
        and plan["map_manifest_sha256"] == d.sha(net.pkg / "manifest.json")
        and plan["restriction_sha256"] == d.sha(net.pkg / "restrictions.json"),
        "C2 bound map hash",
    )
    start, end, horizon = (plan[k] for k in ("start_s", "end_s", "horizon_s"))
    d.req(
        all(type(x) is int for x in (start, end, horizon)) and 0 < start < end < horizon <= 7200,
        "event clock",
    )
    d.req(plan["teleport_wait_s"] in (-1, 300), "teleport policy")
    d.validate_routes(net, base)
    d.validate_routes(net, event)
    a, b = vehicles(base), vehicles(event)
    d.req(set(a) == set(b), "paired demand ID mismatch")
    changes = []
    for i, v in a.items():
        w = b[i]
        p, q = path(v), path(w)
        d.req(
            v.attrib == w.attrib and (p[0], p[-1]) == (q[0], q[-1]),
            "paired OD/type/time mismatch " + i,
        )
        if p != q:
            d.req(start <= float(v.get("depart")) < end, "detour outside scheduled event")
            changes.append(i)
    d.req(sorted(changes) == plan["diverted_vehicle_ids"], "diversion ledger mismatch")
    seen = set()
    for action in plan["actions"]:
        mode = action["kind"]
        lane = action["lane_id"]
        d.req(
            mode in ("speed_cap", "class_close")
            and lane in net.lanes
            and not lane.startswith(":")
            and lane not in seen,
            "invalid/duplicate target lane",
        )
        seen.add(lane)
        if mode == "speed_cap":
            d.req(
                0 < float(action["speed_mps"]) < float(net.lanes[lane].get("speed")),
                "invalid native speed cap",
            )
        else:
            d.req(set(action["classes"]) == set(CLASSES), "closure must cover modeled classes")
    d.req(bool(seen), "empty action set")
    # Full closure cannot strand scheduled traffic in the active window: explicit detours.
    closed = {x["lane_id"] for x in plan["actions"] if x["kind"] == "class_close"}
    full = {e for e in net.edges if set(native_lanes(net, [e])) <= closed}
    d.req(sorted(full) == plan["full_closed_edges"], "full closure ledger mismatch")
    d.req(
        sorted(
            i for i, v in b.items() if float(v.get("depart")) < start and full.intersection(path(v))
        )
        == plan["preclosure_vehicle_ids"],
        "preclosure ledger mismatch",
    )
    for v in b.values():
        if start <= float(v.get("depart")) < end:
            p = path(v)
            d.req(not full.intersection(p), "event route crosses fully closed edge")
            if closed:
                cls = d.TYPES[v.get("type")]["vClass"]
                li = {(e, l.get("index")): l for e in p for l in net.edges[e].findall("lane")}
                # Each transition touching a closed lane must retain a class-legal lane pair.
                affected = {e for e in p if set(native_lanes(net, [e])) & closed}
                if affected:
                    for x, y in zip(p, p[1:]):
                        if x not in affected and y not in affected:
                            continue
                        d.req(
                            any(
                                c.get("from") == x
                                and c.get("to") == y
                                and li[x, c.get("fromLane")].get("id") not in closed
                                and li[y, c.get("toLane")].get("id") not in closed
                                and d.allows(li[x, c.get("fromLane")], cls)
                                and d.allows(li[y, c.get("toLane")], cls)
                                for c in net.net.findall("connection")
                            ),
                            "no alternate open lane movement " + x + " -> " + y,
                        )
    corridor = plan["queue_corridor"]
    if corridor:
        d.req(
            net.legal("car", corridor)
            and len(set(corridor)) == len(corridor)
            and net.distance(corridor) >= 4000,
            "queue corridor not legal/long enough",
        )
        d.req(
            not set(native_lanes(net, corridor)) & seen,
            "queue witness includes artificially slowed lane",
        )
    return dict(
        vehicles=len(a),
        diverted=len(changes),
        targets=len(seen),
        queue_corridor_m=round(net.distance(corridor), 2) if corridor else 0,
    )


def create(net, case, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    start, end, horizon = 60, 210, 600
    actions = []
    corridor = []
    rows = []
    teleport = 300

    def speed(edges, limit):
        for lid in native_lanes(net, edges):
            actions.append(dict(kind="speed_cap", lane_id=lid, speed_mps=limit))

    def close(lids):
        for lid in lids:
            actions.append(dict(kind="class_close", lane_id=lid, classes=list(CLASSES)))

    def add(kind, p, t, q=None):
        d.req(
            net.legal(kind, p) and (q is None or net.legal(kind, q)),
            "invalid scenario route " + case,
        )
        rows.append((float(t), kind, p, q or p))

    if case in ("urban", "demo"):
        paths = [pick_path(net, "dien bien phu-0"), pick_path(net, "dien bien phu-1")]
        speed(["699752464#1", "698765532#0"], 2.0)
        if case == "demo":
            start, end, horizon = 3, 10, 30
            for i in range(20):
                add("car", paths[i % 2], i * 0.7)
        else:
            # Synthetic two directional pulses through the affected arterial, not traffic census.
            for i in range(90):
                p = paths[i % 2]
                kind = ("car", "motorcycle", "truck")[i % 3]
                kind = kind if net.legal(kind, p) else "car"
                add(kind, p, i * 2.5)
    elif case in ("construction", "diff"):
        start, end, horizon = 240, 360, 1200
        detours = net.restr["coverage"]["same_od_detours"]
        d.req(len(detours) == 2, "B4 same-OD pairs missing")
        if case == "construction":
            # One native bridge lane unavailable; opposite direction and sibling lane remain.
            close(["1175814889_1"])
            speed(["1175814890"], 3.0)
        # Half of event trips are pre-planned detours; keep route on sibling lane for car.
        else:
            close(native_lanes(net, ["1164109462", "-1164109462"]))
        for i in range(2):
            add("car", detours[i]["normal"], i * 3)
        # Identical offered demand and OD in paired arms. Surge is explicit schedule, not an inferred field rate.
        for i in range(24):
            row = detours[i % 2]
            kind = ("car", "motorcycle", "truck", "bus")[i % 4]
            p = row["normal"]
            q = row["detour"] if case == "diff" or i % 3 == 0 or kind == "truck" else p
            add(kind, p, 260 + i * 3.5, q)
        for i in range(8):
            add("car", detours[i % 2]["normal"], 380 + i * 5)
    elif case == "flood":
        # Historical named anchor only; depth/location not field-calibrated. Choose one long legal
        # approach on Bạch Đằng / Trần Hưng Đạo with a route witness from C1 OD pool.
        # Source anchor is resolved from selected R2 OSM name, not guessed coordinates.
        anchors = set(
            d.read(net.pkg / "event_metadata.json")["named_anchor_ways"]["bach dang"]
        ) | set(d.read(net.pkg / "event_metadata.json")["named_anchor_ways"]["tran hung dao"])
        pool, _ = net.pool()
        options = []
        for row in pool:
            if row["kind"] != "car":
                continue
            for e in row["edges"][1:-1]:
                if d.way(e) in anchors and 30 <= net.length[e] <= 400:
                    options.append((net.length[e], e, row["edges"]))
        d.req(bool(options), "flood anchor lacks route witness")
        _, e, p = max(options, key=lambda x: (x[0], x[1], tuple(x[2])))
        speed([e], 1.5)
        for i in range(72):
            k = ("car", "motorcycle", "truck")[i % 3]
            add(k if net.legal(k, p) else "car", p, i * 3)
    elif case == "highway":
        # Source-backed north approach ends just before a 110m downstream trunk segment.
        # Keep upstream 9.49km untouched so measured queue is not the imposed speed cap itself.
        corridor = net.restr["highway"]["probes"]["north_approach"]["path"]
        target = "1417985452"
        p = list(corridor) + [target, "1417985453"]
        d.req(net.legal("car", p) and net.legal("truck", p), "M04 downstream route missing")
        speed([target], 0.35)
        start, end, horizon = 120, 2500, 3600
        teleport = -1
        # Intentional stress experiment. No collision or insertion safety override.
        for i in range(2400):
            add("truck" if i % 5 == 0 else "car", p, i * 1.0)
    else:
        raise ValueError(case)
    a, b = d.routes_root(), d.routes_root()
    div = []
    for i, (t, k, p, q) in enumerate(sorted(rows, key=lambda x: x[0])):
        ident = f"E{i:05d}"
        d.append_vehicle(a, ident, k, p, t, departLane="best")
        d.append_vehicle(b, ident, k, q, t, departLane="best")
        if p != q:
            div.append(ident)
    plan = dict(
        schema_version=1,
        case=case,
        map_key=net.key,
        map_id=net.meta["map_id"],
        revision="r2",
        seed=d.SEED,
        step_ms=100,
        network_sha256=d.sha(net.pkg / "network.net.xml"),
        map_manifest_sha256=d.sha(net.pkg / "manifest.json"),
        restriction_sha256=d.sha(net.pkg / "restrictions.json"),
        start_s=start,
        end_s=end,
        horizon_s=horizon,
        actions=actions,
        queue_corridor=corridor,
        diverted_vehicle_ids=sorted(div),
        teleport_wait_s=teleport,
        scope="UNCALIBRATED_SYNTHETIC; scheduled lane event; no ReFlux adaptive policy; paired same OD/type/departure",
    )
    closed = {x["lane_id"] for x in actions if x["kind"] == "class_close"}
    full = {e for e in net.edges if set(native_lanes(net, [e])) <= closed}
    plan["full_closed_edges"] = sorted(full)
    plan["preclosure_vehicle_ids"] = sorted(
        i
        for i, v in vehicles(b).items()
        if float(v.get("depart")) < start and full.intersection(path(v))
    )
    inventory = valid_input(net, case, plan, a, b)
    d.dump(out / "b0.rou.xml", a)
    d.dump(out / "event.rou.xml", b)
    plan["route_sha256"] = {arm: d.sha(out / (arm + ".rou.xml")) for arm in ("b0", "event")}
    plan["inventory"] = inventory
    d.write(out / "plan.json", plan)
    return plan


def profile_name(case, arm):
    return "c2-" + case + "-" + arm


def resolve(scenario, root=ROOT):
    profile = getattr(scenario, "demand_profile", None)
    d.req(isinstance(profile, str) and profile.startswith("c2-"), "not C2 profile")
    parts = profile.split("-")
    d.req(
        len(parts) == 3 and parts[1] in CASES and parts[2] in ("b0", "event"), "unknown C2 profile"
    )
    case, arm = parts[1:]
    pkg = Path(scenario.config_file).parent
    root = Path(root).resolve()
    d.req(
        pkg.resolve() == (root / "scenarios" / d.MAPS[CASES[case]] / "r2").resolve()
        and scenario.config_file.name == "simulation.sumocfg",
        "C2 package path",
    )
    net = d.Network(pkg)
    d.req(
        (scenario.map_id, scenario.map_revision, scenario.step_ms, scenario.seed)
        == (net.meta["map_id"], "r2", 100, d.SEED),
        "C2 scenario identity",
    )
    folder = root / "scenarios/_c2_events" / case
    d.req(
        folder.is_dir() and not folder.is_symlink() and folder.resolve().is_relative_to(root),
        "C2 folder",
    )
    plan = d.read(folder / "plan.json")
    d.req(plan["map_id"] == scenario.map_id, "C2 map ID")
    files = {a: folder / (a + ".rou.xml") for a in ("b0", "event")}
    d.req(
        all(
            p.is_file()
            and not p.is_symlink()
            and p.stat().st_size < 8 * 1024 * 1024
            and d.sha(p) == plan["route_sha256"][a]
            for a, p in files.items()
        ),
        "C2 route hash",
    )
    d.req(
        valid_input(net, case, plan, d.xml(files["b0"], "routes"), d.xml(files["event"], "routes"))
        == plan["inventory"],
        "C2 plan inventory",
    )
    return files[arm].resolve(), plan, arm


def extend_events(catalog):
    for case, k in CASES.items():
        if k not in catalog or case == "demo":
            continue
        s, n = catalog[k]
        for arm in ("b0", "event"):
            key = k + "-" + profile_name(case, arm)
            d.req(key not in catalog, "duplicate C2 profile")
            catalog[key] = (replace(s, demand_profile=profile_name(case, arm)), n)
    return catalog


def label(profile):
    _, case, arm = profile.split("-")
    return CASES[case].upper() + " · " + LABELS[case] + (" · B0" if arm == "b0" else " · Sự kiện")


class EventEngine:
    """Transactional, owner-thread lane scheduler. No external control authority.
    All published state follows native readback; failure aborts the simulation.
    """

    def __init__(self, conn, plan, arm):
        self.conn = conn
        self.plan = plan
        self.arm = arm
        self.phase = "WAITING" if arm == "event" else "BASELINE"
        self.original = {}
        self.audit = []
        self.active_s = None
        self.restored_s = None
        self.last = -1
        for a in plan["actions"]:
            l = a["lane_id"]
            self.original[l] = self.read(l)
            if a["kind"] == "speed_cap":
                d.req(
                    a["speed_mps"] < self.original[l]["speed_mps"], "native speed differs from plan"
                )

    def read(self, l):
        c = self.conn.lane
        return {
            "speed_mps": float(c.getMaxSpeed(l)),
            "allowed": sorted(c.getAllowed(l)),
            "disallowed": sorted(c.getDisallowed(l)),
        }

    @staticmethod
    def same(a, b):
        return (
            abs(a["speed_mps"] - b["speed_mps"]) <= 0.001
            and a["allowed"] == b["allowed"]
            and a["disallowed"] == b["disallowed"]
        )

    def restore(self, now):
        for a in reversed(self.plan["actions"]):
            l = a["lane_id"]
            old = self.original[l]
            c = self.conn.lane
            if a["kind"] == "speed_cap":
                c.setMaxSpeed(l, old["speed_mps"])
            elif old["allowed"]:
                c.setAllowed(l, old["allowed"])
            else:
                c.setDisallowed(l, old["disallowed"])
            after = self.read(l)
            d.req(self.same(old, after), "native restoration failed " + l)
            self.audit.append(dict(at_s=now, operation="RESTORE", lane_id=l, native=after))

    def advance(self, now):
        now = round(float(now), 3)
        d.req(now >= self.last, "event time regressed")
        self.last = now
        if self.arm != "event":
            return
        start, end = self.plan["start_s"], self.plan["end_s"]
        c = self.conn.lane
        if self.phase in ("WAITING", "DRAINING") and now >= start:
            d.req(now < end, "event activation missed window")
            # Full closure only on empty lanes. No vehicle removal, forced route or teleport.
            occupied = [
                a["lane_id"]
                for a in self.plan["actions"]
                if a["kind"] == "class_close" and c.getLastStepVehicleNumber(a["lane_id"]) > 0
            ]
            # Also refuse full modeled-class closure while a pre-event vehicle is still
            # approaching it or waiting for insertion. Future planned detours avoid it.
            crossing = []
            if self.plan.get("full_closed_edges"):
                full = set(self.plan["full_closed_edges"])
                v = self.conn.vehicle
                for ident in v.getIDList():
                    if full.intersection(v.getRoute(ident)[max(0, v.getRouteIndex(ident)) :]):
                        crossing.append(ident)
                pending = set(self.conn.simulation.getPendingVehicles())
                crossing += sorted(pending & set(self.plan["preclosure_vehicle_ids"]))
            if occupied or crossing:
                self.phase = "DRAINING"
                d.req(
                    now < min(end, start + 18),
                    "closure could not drain " + str(occupied + crossing),
                )
                return
            try:
                for a in self.plan["actions"]:
                    l = a["lane_id"]
                    before = self.original[l]
                    d.req(self.same(self.read(l), before), "native target drift before event " + l)
                    if a["kind"] == "speed_cap":
                        c.setMaxSpeed(l, a["speed_mps"])
                    else:
                        # Preserve all existing permissions and remove only modeled classes.
                        c.setDisallowed(l, sorted(set(before["disallowed"]) | set(a["classes"])))
                    after = self.read(l)
                    if a["kind"] == "speed_cap":
                        d.req(
                            abs(after["speed_mps"] - a["speed_mps"]) <= 0.001, "speed readback " + l
                        )
                    else:
                        d.req(
                            set(a["classes"]) <= set(after["disallowed"]), "closure readback " + l
                        )
                    self.audit.append(dict(at_s=now, operation="APPLY", lane_id=l, native=after))
                self.phase = "ACTIVE"
                self.active_s = now
            except BaseException:
                self.restore(now)
                raise
        if self.phase == "ACTIVE" and now >= end:
            self.restore(now)
            self.phase = "RESTORED"
            self.restored_s = now

    def view(self):
        return dict(
            case=self.plan["case"],
            arm=self.arm,
            phase=self.phase,
            start_s=self.plan["start_s"],
            end_s=self.plan["end_s"],
            active_s=self.active_s,
            restored_s=self.restored_s,
            lanes=[a["lane_id"] for a in self.plan["actions"]],
        )

    def report(self):
        return dict(
            **self.view(),
            audit=self.audit,
            original=self.original,
            planned_diverted=len(self.plan["diverted_vehicle_ids"]) if self.arm == "event" else 0,
        )


def contiguous_queue(net, corridor, lanes):
    """Lane-connected estimate from native downstream queue extents. No parallel sum.
    Adjacent lane segments must have a native directed connection; downstream queue
    must reach its own lane entrance within 20m. Excludes the imposed bottleneck.
    """
    successors = getattr(net, "_queue_successors", None)
    if successors is None:
        successors = collections.defaultdict(set)
        for c in net.net.findall("connection"):
            successors[c.get("from") + "_" + c.get("fromLane", "")].add(
                c.get("to") + "_" + c.get("toLane", "")
            )
        net._queue_successors = successors
    best = 0.0
    down = {}
    for e in reversed(corridor):
        cur = {}
        for l in native_lanes(net, [e]):
            length = float(net.lanes[l].get("length"))
            q = max(0.0, min(length, float(lanes.get(l, 0))))
            extension = max(
                (span for lid, (span, reaches) in down.items() if reaches and lid in successors[l]),
                default=0.0,
            )
            span = q + extension if q > 0 else 0.0
            cur[l] = (span, q > 0 and q >= max(0.0, length - 20.0))
            best = max(best, span)
        down = cur
    return round(best, 2)
