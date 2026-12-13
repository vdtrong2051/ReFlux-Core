"""Deterministic B0-Reference demand on immutable R2 packages. Stdlib only.
OD zones are synthetic 3x3 spatial cells, not census TAZ or measured flows.
No guessed connections; conservative B4 restrictions plus native lane permissions.
"""

import argparse, collections, hashlib, heapq, json, math, random, re, xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAPS = {
    "m01": "dn-urban-arterial",
    "m02": "dn-hoaxuan-construction",
    "m03": "dn-hanriver-event",
    "m04": "dn-tuyloan-incident",
}
SEED = 101
PROFILES = {"low": 0.5, "normal": 0.8, "peak": 1.0, "saturated": 1.2}
# Synthetic offered demand, not measured capacity or observed traffic composition.
RATES = {"m01": 3600, "m02": 3000, "m03": 3000, "m04": 2400}
KINDS = ("car", "motorcycle", "truck", "bus")
WEIGHTS = {
    "m01": (30, 62, 6, 2),
    "m02": (33, 50, 15, 2),
    "m03": (32, 63, 3, 2),
    "m04": (49, 13, 35, 3),
}
TYPES = {
    "car": dict(
        vClass="passenger",
        length="4.5",
        width="1.8",
        height="1.5",
        minGap="2.5",
        accel="2.6",
        decel="4.5",
        maxSpeed="27.78",
    ),
    "motorcycle": dict(
        vClass="motorcycle",
        length="2.1",
        width=".8",
        height="1.35",
        minGap="1.2",
        accel="3",
        decel="5",
        maxSpeed="16.67",
    ),
    "truck": dict(
        vClass="truck",
        length="8.5",
        width="2.5",
        height="3.3",
        minGap="3",
        accel="1.2",
        decel="4",
        maxSpeed="22.22",
    ),
    "bus": dict(
        vClass="bus",
        length="10",
        width="2.5",
        height="3.2",
        minGap="3",
        accel="1.3",
        decel="4",
        maxSpeed="19.44",
    ),
}
# Dimensions and acceleration from the existing renderer catalog; speed caps are assumptions.
# Default SUMO emissions class per vClass; no real fleet emissions calibration.
for _v in TYPES.values():
    _v.update(sigma="0", speedFactor="1", speedDev="0", tau="1.0")
MAJOR = {
    "motorway",
    "motorway_link",
    "trunk",
    "trunk_link",
    "primary",
    "primary_link",
    "secondary",
    "secondary_link",
    "tertiary",
    "tertiary_link",
}


def req(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def read(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def write(p, x):
    Path(p).write_text(
        json.dumps(x, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def xml(p, tag):
    raw = Path(p).read_bytes()
    req(b"<!DOCTYPE" not in raw.upper() and b"<!ENTITY" not in raw.upper(), "unsafe XML")
    r = ET.fromstring(raw)
    req(r.tag == tag, "XML root " + tag)
    return r


def dump(p, r):
    ET.indent(r, space="  ")
    ET.ElementTree(r).write(p, encoding="utf-8", xml_declaration=True)


def way(k):
    return k.lstrip("-").split("#", 1)[0]


def allows(l, cls):
    return (
        l.get("allow") is None
        or cls in l.get("allow", "").split()
        or "all" in l.get("allow", "").split()
    ) and not {cls, "all"} & set(l.get("disallow", "").split())


def pos(l):
    pts = [tuple(map(float, x.split(","))) for x in l.get("shape").split()]
    return pts[len(pts) // 2][:2]


class Network:
    def __init__(self, pkg):
        self.pkg = Path(pkg)
        self.meta = read(self.pkg / "manifest.json")
        self.key = self.meta["key"]
        req(
            self.key in MAPS
            and self.meta["map_id"] == MAPS[self.key]
            and self.meta["revision"] == "r2",
            "C1 requires selected R2",
        )
        for n, h in self.meta["files"].items():
            req(
                Path(n).name == n and not (self.pkg / n).is_symlink() and sha(self.pkg / n) == h,
                "R2 hash mismatch " + n,
            )
        self.net = xml(self.pkg / "network.net.xml", "net")
        self.restr = read(self.pkg / "restrictions.json")
        self.ledger = read(self.pkg / "candidate_manifest.json")
        self.policy = self.restr["movement_policy"]
        self.edges = {
            e.get("id"): e
            for e in self.net.findall("edge")
            if e.get("function", "normal") == "normal" and not e.get("id").startswith(":")
        }
        self.lanes = {l.get("id"): l for e in self.net.findall("edge") for l in e.findall("lane")}
        self.length = {k: float(e.find("lane").get("length")) for k, e in self.edges.items()}
        self.pos = {k: pos(e.find("lane")) for k, e in self.edges.items()}
        self.tags = {
            w.get("id"): {t.get("k"): t.get("v") for t in w.findall("tag")}
            for w in xml(self.pkg / "source.osm", "osm").findall("way")
        }
        self.core = set(self.ledger["core"])
        self.graphs = {}
        self.x0 = min(p[0] for p in self.pos.values())
        self.y0 = min(p[1] for p in self.pos.values())
        self.dx = max(1.0, max(p[0] for p in self.pos.values()) - self.x0)
        self.dy = max(1.0, max(p[1] for p in self.pos.values()) - self.y0)
        self.tls = []
        for t in self.net.findall("tlLogic"):
            req(t.get("type") == "static", "non-static TLS in B0 " + t.get("id"))
            ph = [
                {"duration_s": float(p.get("duration")), "state": p.get("state")}
                for p in t.findall("phase")
            ]
            req(ph and all(p["duration_s"] > 0 for p in ph), "invalid B0 phases")
            self.tls.append(
                dict(
                    id=t.get("id"),
                    program=t.get("programID"),
                    offset_s=float(t.get("offset", "0")),
                    phases=ph,
                )
            )
        self.tls.sort(key=lambda t: (t["id"], t["program"]))

    def zone(self, k):
        x, y = self.pos[k]
        return (
            f"Z{min(2, int(3 * (x - self.x0) / self.dx))}{min(2, int(3 * (y - self.y0) / self.dy))}"
        )

    def graph(self, kind):
        if kind in self.graphs:
            return self.graphs[kind]
        cls = TYPES[kind]["vClass"]
        p = self.policy
        banned = {tuple(x) for x in p["banned_source_pairs"]}
        blocked = set(p["blocked_source_ways"])
        only = collections.defaultdict(set)
        for f, j, t in p["only_at_nodes"]:
            only[f, j].add(t)
        # All motorway links explicitly unavailable to motorcycles, even if source tag incomplete.
        prohibited = (
            set(self.ledger.get("corridors", {}).get("motorway", []))
            | set(self.ledger.get("corridors", {}).get("ramps", []))
            if kind == "motorcycle" and self.key == "m04"
            else set()
        )
        valid = {
            k
            for k, e in self.edges.items()
            if way(k) not in blocked | prohibited
            and not (
                kind == "motorcycle"
                and self.tags.get(way(k), {}).get("highway") in ("motorway", "motorway_link")
            )
            and any(allows(l, cls) for l in e.findall("lane"))
        }
        li = {(k, l.get("index")): l for k, e in self.edges.items() for l in e.findall("lane")}
        adj = collections.defaultdict(set)
        start = collections.defaultdict(set)
        for c in self.net.findall("connection"):
            a, b = c.get("from"), c.get("to")
            if a not in valid or b not in valid:
                continue
            f, t = way(a), way(b)
            target = only.get((f, self.edges[a].get("to")))
            if (f, t) in banned or (target and (len(target) != 1 or t not in target)):
                continue
            if not allows(li[a, c.get("fromLane")], cls) or not allows(li[b, c.get("toLane")], cls):
                continue
            via = c.get("via")
            if via and (via not in self.lanes or not allows(self.lanes[via], cls)):
                continue
            adj[a].add(b)
            start[a, b].add(c.get("fromLane"))
        self.graphs[kind] = (valid, adj, start)
        return self.graphs[kind]

    def legal(self, kind, path):
        valid, adj, _ = self.graph(kind)
        return (
            len(path) >= 2
            and all(k in valid for k in path)
            and all(b in adj.get(a, set()) for a, b in zip(path, path[1:]))
        )

    def distance(self, path):
        return sum(self.length[k] for k in path)

    def search(self, kind, start, limit=16000):
        valid, adj, _ = self.graph(kind)
        req(start in valid, "invalid origin")
        dist = {start: self.length[start]}
        prev = {}
        h = [(dist[start], start)]
        while h:
            d, a = heapq.heappop(h)
            if d != dist[a]:
                continue
            for b in sorted(adj.get(a, ())):
                nd = d + self.length[b]
                if nd <= limit and nd < dist.get(b, math.inf):
                    dist[b] = nd
                    prev[b] = a
                    heapq.heappush(h, (nd, b))
        return dist, prev

    @staticmethod
    def path(prev, end):
        p = [end]
        while p[-1] in prev:
            p.append(prev[p[-1]])
        return p[::-1]

    def pool(self):
        rows = []
        unreachable = {}
        coverage = {}
        targets = []
        for row in self.restr["paths"]:
            if "-detour" not in row["group"]:
                targets.append((row["group"], row["edges"]))
        if self.key == "m04":
            targets.append(
                ("north-full", self.restr["highway"]["probes"]["north_approach"]["path"])
            )
        for kind in KINDS:
            valid, adj, _ = self.graph(kind)
            origins = collections.defaultdict(list)
            ends = collections.defaultdict(list)
            for k in sorted(valid):
                if way(k) not in self.core or self.tags.get(way(k), {}).get("highway") not in MAJOR:
                    continue
                if self.length[k] < max(16, float(TYPES[kind]["length"]) + 8):
                    continue
                ends[self.zone(k)].append(k)
                if adj.get(k):
                    origins[self.zone(k)].append(k)
            seen = set()
            hit = set()
            missing = []

            def add(p, group):
                t = tuple(p)
                if t in seen or not self.legal(kind, p):
                    return
                seen.add(t)
                rows.append(
                    dict(
                        id=f"R{len(rows):04d}",
                        kind=kind,
                        origin=p[0],
                        destination=p[-1],
                        origin_zone=self.zone(p[0]),
                        destination_zone=self.zone(p[-1]),
                        distance_m=round(self.distance(p), 2),
                        group=group,
                        edges=list(p),
                    )
                )

            for name, p in targets:
                add(p, name)
            # Sample up to 3 spatially distributed origins per zone. One shortest legal
            # route per reachable destination zone per origin. No random disconnected trips.
            for oz, keys in sorted(origins.items()):
                keys = sorted(keys, key=lambda k: (self.pos[k][0], self.pos[k][1], k))
                starts = [keys[i] for i in sorted({0, len(keys) // 2, len(keys) - 1})]
                for a in starts:
                    dist, prev = self.search(kind, a)
                    for dz, ds in sorted(ends.items()):
                        if dz == oz:
                            continue
                        cand = [
                            b
                            for b in ds
                            if b in dist and (700 if self.key == "m04" else 400) <= dist[b] <= 12000
                        ]
                        if cand:
                            b = min(cand, key=lambda x: (dist[x], x))
                            add(self.path(prev, b), "od-grid")
                            hit.add((oz, dz))
                for dz in sorted(ends):
                    if oz != dz and (oz, dz) not in hit:
                        missing.append([oz, dz])
            own = [r for r in rows if r["kind"] == kind]
            req(
                len(own) >= 4 and len({r["origin"] for r in own}) >= 3,
                "insufficient class OD routes " + self.key + " " + kind,
            )
            coverage[kind] = dict(
                routes=len(own),
                origin_zones=sorted(origins),
                destination_zones=sorted(ends),
                reachable_sampled_od=[list(x) for x in sorted(hit)],
                unreachable_sampled_od=missing,
                eligible_edges=len(valid),
                sampled_origin_edges=sum(min(3, len(x)) for x in origins.values()),
            )
            unreachable[kind] = missing
        return rows, coverage


def routes_root():
    r = ET.Element("routes")
    for kind in KINDS:
        ET.SubElement(r, "vType", id=kind, **TYPES[kind])
    return r


def append_vehicle(r, ident, kind, p, depart, **attrs):
    v = ET.SubElement(r, "vehicle", id=ident, type=kind, depart=f"{depart:.1f}", **attrs)
    ET.SubElement(v, "route", edges=" ".join(p))
    return v


def scheduled(key, pool, rate, duration, seed=SEED):
    req(
        key in MAPS
        and type(rate) is int
        and 1 <= rate <= 20000
        and type(duration) is int
        and 10 <= duration <= 3600
        and type(seed) is int
        and 0 <= seed <= 2147483647,
        "custom bounds",
    )
    rng = random.Random(seed)
    r = routes_root()
    n = round(rate * duration / 3600)
    req(0 < n <= 20000, "vehicle count bound")
    by = {k: [x for x in pool if x["kind"] == k] for k in KINDS}
    req(all(by.values()), "missing vehicle class")
    classes = []
    # Largest remainder makes stated mix exact to the nearest vehicle (not a claim of real mix).
    quotas = [n * w / 100 for w in WEIGHTS[key]]
    cnt = [int(x) for x in quotas]
    for i in sorted(range(len(KINDS)), key=lambda i: (-(quotas[i] - cnt[i]), i))[: n - sum(cnt)]:
        cnt[i] += 1
    for k, c in zip(KINDS, cnt):
        classes.extend([k] * c)
    rng.shuffle(classes)
    # Weight targeted corridors relative to general sampled OD; choose fixed routes at departure.
    for i, kind in enumerate(classes):
        selected = by[kind]
        target = [x for x in selected if x["group"] != "od-grid"]
        p = rng.choice(target if target and rng.random() < 0.25 else selected)
        # Uniform departure grid plus a small seeded offset; no simultaneous artificial burst.
        depart = math.floor((i + rng.random() * 0.5) * duration / n * 10) / 10
        append_vehicle(r, f"V{i:06d}", kind, p["edges"], depart, departLane="best")
    return r


def probes(net, pool):
    r = routes_root()
    selected = []
    for kind in KINDS:
        rows = [p for p in pool if p["kind"] == kind and p["distance_m"] >= 300]
        req(rows, "missing probe")
        selected.append(min(rows, key=lambda p: (abs(p["distance_m"] - 700), p["id"])))
    if net.key == "m04":
        for kind in ("car", "truck"):
            p = next(x for x in pool if x["kind"] == kind and x["group"] == "north-full")
            req(p["distance_m"] >= 4000, "long corridor absent")
            selected.append(p)
    if net.key == "m01":
        # Explicitly drive the actual sharp lane edge. Prefer entering and leaving it.
        edge = "1282715053"
        valid, adj, _ = net.graph("car")
        req(edge in valid, "sharp lane absent")
        options = []
        for a in sorted(valid):
            if edge not in adj.get(a, ()):
                continue
            for b in sorted(adj.get(edge, ())):
                p = [a, edge, b]
                if len(set(p)) == 3:
                    options.append(p)
        req(options, "sharp-lane probe unavailable")
        p = max(options, key=net.distance)
        selected.append(dict(kind="car", edges=p, group="sharp-lane", distance_m=net.distance(p)))
    for i, p in enumerate(selected):
        append_vehicle(r, "P" + str(i), p["kind"], p["edges"], i * 15, departLane="best")
    return r, selected


def stress(net, count):
    # Technical load only: a distributed, stopped, legal initial placement on M01.
    # Prefer long remaining paths. No forced insertion or collision overrides.
    req(net.key == "m01" and count in (200, 500, 1000, 2000), "stress scope")
    valid, adj, starts = net.graph("car")
    rev = collections.defaultdict(set)
    for a, bs in adj.items():
        for b in bs:
            rev[b].add(a)
    ends = sorted(valid, key=lambda k: (net.pos[k][0], net.pos[k][1], k))
    dest = [ends[i] for i in sorted({int((len(ends) - 1) * f / 11) for f in range(12)})]
    options = {}
    for end in dest:
        dist = {end: net.length[end]}
        nxt = {}
        h = [(dist[end], end)]
        while h:
            d, b = heapq.heappop(h)
            if d != dist[b]:
                continue
            for a in sorted(rev.get(b, ())):
                nd = d + net.length[a]
                if nd < dist.get(a, math.inf) and nd <= 12000:
                    dist[a] = nd
                    nxt[a] = b
                    heapq.heappush(h, (nd, a))
        for a, d in dist.items():
            if a not in nxt or d - net.length[a] < 1800:
                continue
            if a not in options or d > options[a][0]:
                p = [a]
                while p[-1] in nxt:
                    p.append(nxt[p[-1]])
                options[a] = (d, p)
    # Distinct lanes, front to back. At most one insertion per lane in each pass.
    slots = []
    for a, (_, p) in sorted(options.items()):
        for l in net.edges[a].findall("lane"):
            if l.get("index") not in starts[a, p[1]]:
                continue
            if float(l.get("length")) < 26:
                continue
            slots.append([a, l.get("index"), float(l.get("length")) - 12, p])
    rng = random.Random(SEED)
    rng.shuffle(slots)
    r = routes_root()
    made = 0
    while made < count:
        progress = False
        for row in slots:
            if row[2] < 12:
                continue
            append_vehicle(
                r,
                f"S{made:05d}",
                "car",
                row[3],
                0,
                departLane=row[1],
                departPos=f"{row[2]:.2f}",
                departSpeed="0",
            )
            row[2] -= 13
            made += 1
            progress = True
            if made == count:
                break
        req(progress, "insufficient safe stress placement slots")
    return r


def validate_routes(net, root):
    req(
        root.tag == "routes" and all(x.tag in ("vType", "vehicle") for x in root),
        "unexpected route elements",
    )
    types = {
        v.get("id"): {k: v.get(k) for k in v.attrib if k != "id"} for v in root.findall("vType")
    }
    req(types == TYPES and len(root.findall("vType")) == len(TYPES), "vehicle types mismatch")
    seen = set()
    last = -1
    counts = collections.Counter()
    od = collections.Counter()
    used = collections.defaultdict(list)
    for v in root.findall("vehicle"):
        i = v.get("id")
        kind = v.get("type")
        req(
            i and re.fullmatch(r"[A-Za-z0-9_-]+", i) and i not in seen and kind in TYPES,
            "vehicle ID/class",
        )
        seen.add(i)
        req(
            set(v.attrib) <= {"id", "type", "depart", "departLane", "departPos", "departSpeed"}
            and len(v) == 1
            and v[0].tag == "route"
            and set(v[0].attrib) == {"edges"},
            "route attributes",
        )
        t = float(v.get("depart"))
        req(math.isfinite(t) and 0 <= t >= last and t <= 3600, "departure order/bounds")
        last = t
        p = v[0].get("edges").split()
        req(net.legal(kind, p), "forbidden route " + i)
        lane = v.get("departLane")
        req(lane is not None, "missing departure lane")
        if lane != "best":
            _, _, starts = net.graph(kind)
            req(lane in starts[p[0], p[1]], "invalid initial lane")
            x = float(v.get("departPos"))
            req(
                v.get("departSpeed") == "0"
                and t == 0
                and 12
                <= x
                <= float(net.edges[p[0]].findall("lane")[int(lane)].get("length")) - 12 + 1e-6,
                "initial position",
            )
            used[p[0], lane].append(x)
        else:
            req(
                "departPos" not in v.attrib and "departSpeed" not in v.attrib,
                "unexpected insertion override",
            )
        counts[kind] += 1
        od[net.zone(p[0]), net.zone(p[-1]), kind] += 1
    for positions in used.values():
        req(
            all(b - a >= 12.99 for a, b in zip(sorted(positions), sorted(positions)[1:])),
            "overlapping stress starts",
        )
    req(0 < len(seen) <= 20000, "vehicle count")
    return dict(
        vehicles=len(seen),
        by_type=dict(counts),
        od=[
            {"origin_zone": a, "destination_zone": b, "kind": k, "count": n}
            for (a, b, k), n in sorted(od.items())
        ],
    )


def build(pkg, out):
    net = Network(pkg)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    pool, cov = net.pool()
    write(
        out / "od.json",
        {
            "schema_version": 1,
            "zone_model": "synthetic 3x3 cells; sampled reachability, not full pairwise reachability",
            "bounds_m": [net.x0, net.y0, net.x0 + net.dx, net.y0 + net.dy],
            "coverage": cov,
            "routes": pool,
            "same_od_detours": net.restr["coverage"].get("same_od_detours", []),
        },
    )
    write(
        out / "b0.json",
        dict(
            schema_version=1,
            baseline="B0_FIXED_REFERENCE",
            calibration="UNCALIBRATED_SYNTHETIC",
            map_id=net.meta["map_id"],
            revision="r2",
            network_sha256=sha(net.pkg / "network.net.xml"),
            signal_programs=net.tls,
            signal_source="native static netconvert programs, not field timings",
            unsignalized="native SUMO priority",
            routing="fixed explicit routes",
            sublane=False,
            interventions=False,
            emissions="SUMO default per class; not calibrated",
        ),
    )
    profiles = {}

    def save(name, r, scope, **data):
        path = out / (name + ".rou.xml")
        dump(path, r)
        profiles[name] = dict(
            sha256=sha(path), scope=scope, seed=SEED, **data, **validate_routes(net, r)
        )

    for k, m in PROFILES.items():
        rate = round(RATES[net.key] * m)
        save(
            k,
            scheduled(net.key, pool, rate, 900),
            "synthetic offered rate, not measured capacity",
            rate_veh_h=rate,
            duration_s=900,
        )
    p, selected = probes(net, pool)
    save(
        "probe",
        p,
        "native safety probe",
        witnesses=[{k: x[k] for k in ("group", "kind", "distance_m", "edges")} for x in selected],
    )
    save(
        "pilot",
        scheduled(net.key, pool, round(RATES[net.key] * 0.8), 120),
        "short B0 pilot",
        rate_veh_h=round(RATES[net.key] * 0.8),
        duration_s=120,
    )
    if net.key == "m01":
        for n in (200, 500, 1000, 2000):
            save(
                "stress" + str(n),
                stress(net, n),
                "technical car load only; scheduled at tick zero, actual insertion measured",
                requested=n,
            )
    write(
        out / "profiles.json",
        dict(
            schema_version=1,
            map_id=net.meta["map_id"],
            map_key=net.key,
            revision="r2",
            map_manifest_sha256=sha(net.pkg / "manifest.json"),
            network_sha256=sha(net.pkg / "network.net.xml"),
            restriction_sha256=sha(net.pkg / "restrictions.json"),
            od_sha256=sha(out / "od.json"),
            b0_sha256=sha(out / "b0.json"),
            profiles=profiles,
        ),
    )
    return read(out / "profiles.json")


def resolve(scenario, root=ROOT):
    """Returns only a hash-verified local route variant. Never accepts user paths."""
    name = scenario.demand_profile
    req(
        isinstance(name, str)
        and name
        in set(PROFILES) | {"pilot", "probe", "stress200", "stress500", "stress1000", "stress2000"},
        "unknown C1 profile",
    )
    pkg = Path(scenario.config_file).parent
    req(
        scenario.map_id in MAPS.values()
        and pkg.resolve() == (Path(root) / "scenarios" / scenario.map_id / "r2").resolve()
        and Path(scenario.config_file).name == "simulation.sumocfg",
        "C1 profile requires repository R2 package",
    )
    net = Network(pkg)
    req(
        (scenario.map_id, scenario.map_revision, scenario.step_ms, scenario.seed)
        == (net.meta["map_id"], "r2", 100, SEED),
        "scenario identity or seed differs",
    )
    folder = Path(root) / "scenarios/_c1_demand" / net.key
    req(
        not folder.is_symlink() and folder.resolve().is_relative_to(Path(root).resolve()),
        "unsafe C1 path",
    )
    m = read(folder / "profiles.json")
    req(
        m["schema_version"] == 1
        and (m["map_id"], m["revision"], m["map_key"]) == (net.meta["map_id"], "r2", net.key),
        "C1 manifest identity",
    )
    req(
        m["map_manifest_sha256"] == sha(pkg / "manifest.json")
        and m["network_sha256"] == sha(pkg / "network.net.xml")
        and m["restriction_sha256"] == sha(pkg / "restrictions.json"),
        "C1 map mismatch",
    )
    req(
        sha(folder / "od.json") == m["od_sha256"] and sha(folder / "b0.json") == m["b0_sha256"],
        "C1 metadata digest",
    )
    req(name in m["profiles"], "profile unavailable on map")
    p = folder / (name + ".rou.xml")
    req(
        p.is_file()
        and not p.is_symlink()
        and p.stat().st_size < 8 * 1024 * 1024
        and sha(p) == m["profiles"][name]["sha256"],
        "demand digest",
    )
    v = validate_routes(net, xml(p, "routes"))
    req(all(m["profiles"][name][k] == v[k] for k in v), "profile inventory differs")
    return p.resolve()


def extend_profiles(catalog):
    from dataclasses import replace

    for k in MAPS:
        if k not in catalog:
            continue
        s, n = catalog[k]
        req(s.map_revision == "r2", "expected R2")
        for name in PROFILES:
            key = k + "-" + name
            req(key not in catalog, "duplicate C1 scenario")
            catalog[key] = (replace(s, demand_profile=name), n)
    return catalog


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--map", choices=MAPS, required=True)
    p.add_argument("--custom-rate", type=int, required=True)
    p.add_argument("--duration", type=int, default=900)
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    out = a.output.resolve()
    req(not out.is_relative_to(ROOT) and not out.exists(), "new external output required")
    net = Network(ROOT / "scenarios" / MAPS[a.map] / "r2")
    pool, _ = net.pool()
    r = scheduled(a.map, pool, a.custom_rate, a.duration, a.seed)
    out.mkdir(parents=True)
    dump(out / "demand.rou.xml", r)
    write(
        out / "custom.json",
        dict(
            map_id=net.meta["map_id"],
            revision="r2",
            seed=a.seed,
            rate_veh_h=a.custom_rate,
            duration_s=a.duration,
            network_sha256=sha(net.pkg / "network.net.xml"),
            route_sha256=sha(out / "demand.rou.xml"),
            **validate_routes(net, r),
        ),
    )
    print(out)


if __name__ == "__main__":
    main()
