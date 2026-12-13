"""Generate the synthetic test world from explicit source data and the actual SUMO network.
All source geometry in SUMO metres; output vertices and placements in Godot axes.
Static decoration never modifies SUMO topology. No traffic signal state is synthesized.
"""

import hashlib, json, math, random, re, subprocess
from pathlib import Path
from xml.etree import ElementTree as ET
from geometry_pipeline.mesh import strip, surface, polygon_triangles, lane_distance
from geometry_pipeline.network import points as sumo_shape_points
from core.traffic.scenario import Scenario

ROOT = Path(__file__).resolve().parents[4]
DEFINITION = ROOT / "scenarios/urban-sandbox-01/world.json"
ASSETS = ROOT / "third_party/urban-world-assets.json"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def digest(x):
    return hashlib.sha256(
        json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def definition(path=DEFINITION):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    require(
        set(d)
        == {
            "schema_version",
            "map_id",
            "revision",
            "seed",
            "nodes",
            "links",
            "routes",
            "buildings",
            "bridge_links",
            "support_points",
            "bounds",
        },
        "world definition fields",
    )
    require(type(d["schema_version"]) is int and d["schema_version"] == 1, "world schema version")
    valid_id = lambda v: isinstance(v, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]+", v))
    require(valid_id(d["map_id"]) and valid_id(d["revision"]), "invalid map id")
    nodes = d["nodes"]
    ids = {n["id"] for n in nodes}
    require(
        len(ids) == len(nodes) and len(ids) > 0 and all(valid_id(i) for i in ids),
        "unique valid nodes",
    )
    require(all(set(n) == {"id", "x", "y", "z", "type"} for n in nodes), "node fields")
    require(
        all(
            all(number(n[k]) for k in ("x", "y", "z"))
            and n["type"] in ("priority", "traffic_light")
            for n in nodes
        ),
        "invalid nodes",
    )
    node_index = {n["id"]: n for n in nodes}
    pairs = set()
    for l in d["links"]:
        require(set(l) in ({"a", "b", "lanes"}, {"a", "b", "lanes", "shape"}), "link fields")
        a, b = l["a"], l["b"]
        require(
            a in ids and b in ids and a != b and type(l["lanes"]) is int and 1 <= l["lanes"] <= 4,
            "invalid link",
        )
        require((a, b) not in pairs and (b, a) not in pairs, "duplicate link")
        pairs.update(((a, b), (b, a)))
        if "shape" in l:
            shape = l["shape"]
            require(
                isinstance(shape, list)
                and len(shape) >= 1
                and all(
                    isinstance(p, list) and len(p) == 3 and all(number(v) for v in p) for p in shape
                ),
                "invalid link shape",
            )
        pts = link_points(l, node_index)
        require(
            all(math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-6 for a, b in zip(pts, pts[1:])),
            "zero horizontal link segment",
        )
    for r in d["routes"]:
        require(len(r) >= 2 and all((a, b) in pairs for a, b in zip(r, r[1:])), "invalid route")
    require(all(tuple(x) in pairs for x in d["bridge_links"]), "unknown bridge link")
    b = d["bounds"]
    require(
        len(b) == 4 and all(number(v) for v in b) and b[0] < b[2] and b[1] < b[3],
        "bad world bounds",
    )
    rule = d["buildings"]
    require(set(rule) == {"count", "spacing_m", "margin_m", "clearance_m"}, "building rule fields")
    require(
        type(rule["count"]) is int
        and 1 <= rule["count"] <= 10000
        and all(number(rule[k]) and rule[k] > 0 for k in ("spacing_m", "margin_m", "clearance_m")),
        "bad building rules",
    )
    require(
        type(d["seed"]) is int
        and 0 <= d["seed"] <= 2147483647
        and all(len(p) == 3 and all(number(v) for v in p) for p in d["support_points"]),
        "invalid seed/supports",
    )
    return d


def link_points(link, node_index):
    """Interior shape points are geometric control points, not traffic junctions."""
    point = lambda n: tuple(n[k] for k in ("x", "y", "z"))
    return [
        point(node_index[link["a"]]),
        *[tuple(p) for p in link.get("shape", [])],
        point(node_index[link["b"]]),
    ]


def network_geometry_report(path, d):
    """Inspect the actual NetConvert output; never edit or drop invalid lanes."""
    root = ET.parse(path).getroot()
    errors = []
    count = 0
    bridge_profiles = []
    require(root.tag == "net", "expected NetConvert network")
    bypair = {(l["a"], l["b"]): l for l in d["links"]}
    node_index = {n["id"]: n for n in d["nodes"]}
    expected = {}
    for a, b in d["bridge_links"]:
        link = bypair.get((a, b)) or bypair[(b, a)]
        pts = link_points(link, node_index)
        z = [p[2] for p in pts]
        for eid in (a + "_" + b, b + "_" + a):
            expected[eid] = (min(z), max(z))
    for edge in root.findall("edge"):
        eid = edge.attrib["id"]
        for lane in edge.findall("lane"):
            count += 1
            lid = lane.attrib["id"]
            try:
                pts = sumo_shape_points(lane.attrib["shape"])
                if len(pts) < 2:
                    errors.append({"lane_id": lid, "reason": "fewer than two shape points"})
                    continue
                for i, (a, b) in enumerate(zip(pts, pts[1:])):
                    if math.hypot(b[0] - a[0], b[1] - a[1]) <= 1e-9:
                        errors.append(
                            {
                                "lane_id": lid,
                                "reason": "zero horizontal segment",
                                "segment_index": i,
                                "points": [a, b],
                                "sumo_length_m": float(lane.attrib["length"]),
                            }
                        )
                if eid in expected:
                    lo, hi = expected[eid]
                    z = [p[2] for p in pts]
                    bridge_profiles.append(
                        {
                            "edge_id": eid,
                            "lane_id": lid,
                            "min_z_m": min(z),
                            "max_z_m": max(z),
                            "point_count": len(pts),
                        }
                    )
                    if abs(min(z) - lo) > 0.05 or abs(max(z) - hi) > 0.05:
                        errors.append(
                            {
                                "lane_id": lid,
                                "reason": "bridge elevation range mismatch",
                                "expected_z_m": [lo, hi],
                                "actual_z_m": [min(z), max(z)],
                            }
                        )
            except (KeyError, ValueError) as e:
                errors.append({"lane_id": lid, "reason": "invalid lane shape: " + str(e)})
    if not count:
        errors.append({"reason": "no lanes"})
    missing = sorted(set(expected) - {x["edge_id"] for x in bridge_profiles})
    if missing:
        errors.append({"reason": "missing bridge edges", "edges": missing})
    return {
        "status": "FAIL" if errors else "PASS",
        "lane_count": count,
        "invalid_lane_count": len({x["lane_id"] for x in errors if "lane_id" in x}),
        "bridge_profiles": bridge_profiles,
        "errors": errors,
        "raw_sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
    }


def write_fixture(work, install, d=None):
    d = definition() if d is None else d
    work.mkdir(parents=True, exist_ok=False)
    nodes = ET.Element("nodes")
    edges = ET.Element("edges")
    routes = ET.Element("routes")
    for n in d["nodes"]:
        ET.SubElement(nodes, "node", **{k: str(v) for k, v in n.items()})
    node_index = {n["id"]: n for n in d["nodes"]}
    for l in d["links"]:
        for a, b in ((l["a"], l["b"]), (l["b"], l["a"])):
            attrs = {
                "from": a,
                "to": b,
                "numLanes": str(l["lanes"]),
                "speed": "13.89",
                "width": "3.2",
            }
            if "shape" in l:
                pts = link_points(l, node_index)
                if a != l["a"]:
                    pts.reverse()
                attrs["shape"] = " ".join(",".join(str(v) for v in p) for p in pts)
            ET.SubElement(edges, "edge", id=a + "_" + b, **attrs)
    ET.SubElement(
        routes,
        "vType",
        id="car",
        length="4.5",
        minGap="2.5",
        maxSpeed="13.89",
        accel="2.6",
        decel="4.5",
        sigma="0",
        speedFactor="1",
    )
    for i, r in enumerate(d["routes"]):
        ET.SubElement(
            routes, "route", id=f"route{i}", edges=" ".join(a + "_" + b for a, b in zip(r, r[1:]))
        )
    for tick in range(0, 180, 5):
        for i in range(len(d["routes"])):
            ET.SubElement(
                routes,
                "vehicle",
                id=f"v{tick}_{i}",
                type="car",
                route=f"route{i}",
                depart=str(tick),
                departLane="best",
                departSpeed="max",
            )
    for el, name in (
        (nodes, "nodes.nod.xml"),
        (edges, "edges.edg.xml"),
        (routes, "routes.rou.xml"),
    ):
        ET.ElementTree(el).write(work / name, encoding="utf-8", xml_declaration=True)
    with (work / "netconvert.log").open("w", encoding="utf-8") as log:
        subprocess.run(
            [
                str(install.netconvert),
                "--node-files",
                "nodes.nod.xml",
                "--edge-files",
                "edges.edg.xml",
                "--output-file",
                "sandbox.net.xml",
                "--offset.disable-normalization",
                "true",
                "--no-turnarounds",
                "true",
            ],
            cwd=work,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=60,
        )
    report = network_geometry_report(work / "sandbox.net.xml", d)
    (work / "network_geometry_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    require(
        report["status"] == "PASS",
        "NetConvert geometry preflight failed: " + json.dumps(report["errors"], ensure_ascii=False),
    )
    print(
        f"[PASS] Sandbox NetConvert geometry: {report['lane_count']} lanes, {len(report['bridge_profiles'])} bridge lanes.",
        flush=True,
    )
    (work / "sandbox.sumocfg").write_text(
        '<configuration><input><net-file value="sandbox.net.xml"/><route-files value="routes.rou.xml"/></input><time><begin value="0"/><step-length value="0.1"/></time></configuration>',
        encoding="utf-8",
    )
    (work / "scenario.json").write_text(
        json.dumps(
            dict(
                schema_version=1,
                map_id=d["map_id"],
                map_revision=d["revision"],
                config_file="sandbox.sumocfg",
                step_ms=100,
                seed=d["seed"],
            )
        ),
        encoding="utf-8",
    )
    return Scenario.load(work / "scenario.json")


def asset_check(root=ROOT):
    data = json.loads((root / "third_party/urban-world-assets.json").read_text(encoding="utf-8"))
    for a in data["assets"]:
        require(a["license"] == "CC0-1.0", "license missing")
        for f in a["files"]:
            p = (root / f["path"]).resolve()
            require(p.is_relative_to(root.resolve()) and p.is_file(), "missing asset: " + f["path"])
            require(
                hashlib.sha256(p.read_bytes()).hexdigest() == f["sha256"],
                "asset mismatch: " + f["path"],
            )
    return data["assets"]


def offset(points, side):
    """Shift a lane polyline using the already validated C3-B miter strip."""
    if not side:
        return list(points)
    tris = strip(points, abs(side) * 2)
    # strip emits (left,right,next_left), (right,next_right,next_left).
    return [tris[0][0 if side > 0 else 1]] + [
        tris[i][2] if side > 0 else tris[i + 1][1] for i in range(0, len(tris), 2)
    ]


def subsegments(points, start, end):
    """Clip a polyline by planar arclength; keep intermediate height vertices."""
    result = []
    pos = 0.0
    for a, b in zip(points, points[1:]):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        lo = max(start, pos)
        hi = min(end, pos + length)
        if hi - lo > 1e-6:
            for s in (lo, hi):
                p = tuple(x + (y - x) * (s - pos) / length for x, y in zip(a, b))
                if not result or math.dist(result[-1], p) > 1e-6:
                    result.append(p)
        pos += length
    return result


def length(points):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))


def raised(points, h):
    return [(p[0], p[1], p[2] + h) for p in points]


def profile_runs(points, elevated):
    """Consecutive segments in the ramp/deck or flat approach, retaining grade changes."""
    run = []
    for a, b in zip(points, points[1:]):
        active = (max(abs(a[2]), abs(b[2])) > 0.01) == elevated
        if active:
            if not run:
                run = [a]
            run.append(b)
        elif run:
            yield run
            run = []
    if run:
        yield run


def generic_surface(kind, ident, tris, ref):
    """Clockwise Godot mesh triangles, including vertical sides."""
    vertices = []
    normals = []
    for t in tris:
        a, b, c = [ref.sumo_to_godot(p) for p in t]
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        size = math.sqrt(sum(x * x for x in n))
        if size < 1e-8:
            continue
        vertices.extend([a, b, c])
        normals.extend([tuple(-x / size for x in n)] * 3)
    return dict(kind=kind, id=ident, vertices=vertices, normals=normals)


def prism_walls(points, depth, ref, kind, ident):
    """Extrude downward from top perimeter; two-sided material in renderer."""
    tris = []
    for a, b in zip(points, points[1:] + points[:1]):
        c = (b[0], b[1], b[2] - depth)
        d = (a[0], a[1], a[2] - depth)
        tris.extend([(a, b, c), (a, c, d)])
    return generic_surface(kind, ident, tris, ref)


def distance_xy(p, lane):
    return lane_distance((p[0], p[1], 0), [(q[0], q[1], 0) for q in lane.geometry.points])


def clearance(p, r, lanes, margin):
    return all(distance_xy(p, l) >= r + l.width_m / 2 + margin for l in lanes)


def build_world(network, d=None):
    d = definition() if d is None else d
    m = network.map
    ref = m.georeference
    require(m.map_id == d["map_id"] and m.revision == d["revision"], "world/map mismatch")
    lanes = [l for l in m.lanes if not m.road_index[l.road_id].internal]
    all_lanes = list(m.lanes)
    bridge_edges = {a + "_" + b for x, y in d["bridge_links"] for a, b in ((x, y), (y, x))}
    byroad = {}
    surfaces = []
    objects = []
    counts = {}

    def add(s):
        if s["vertices"]:
            surfaces.append(s)
            counts[s["kind"]] = counts.get(s["kind"], 0) + 1

    def ribbon(kind, id_, p, w, delta):
        if len(p) >= 2:
            add(surface(kind, id_, strip(raised(p, delta), w), ref))

    def place(id_, asset, category, p, size):
        objects.append(
            dict(id=id_, asset=asset, category=category, position=ref.sumo_to_godot(p), size=size)
        )

    for l in lanes:
        byroad.setdefault(l.road_id, []).append(l)
    for eid, group in sorted(byroad.items()):
        # SUMO lane index 0 is rightmost. Preserve native IDs; no inferred topology.
        group.sort(key=lambda l: int(l.lane_id.rsplit("_", 1)[1]))
        outer = group[0]
        inner = group[-1]
        for l in group[1:]:
            p = offset(l.geometry.points, -l.width_m / 2)
            dist = length(p)
            for at in range(5, max(5, int(dist) - 5), 10):
                ribbon(
                    "lane_mark",
                    l.lane_id + ":" + str(at),
                    subsegments(p, at, min(at + 3, dist - 2)),
                    0.12,
                    0.025,
                )
        road = m.road_index[eid]
        rev = road.to_junction + "_" + road.from_junction
        if rev in byroad and eid < rev:
            p = offset(inner.geometry.points, inner.width_m / 2)
            ribbon("center_mark", eid, subsegments(p, 3, length(p) - 3), 0.16, 0.025)
        if eid in bridge_edges:
            for l in group:
                for k, p in enumerate(profile_runs(l.geometry.points, True)):
                    ident = f"{l.lane_id}:{k}"
                    left = offset(p, l.width_m / 2)
                    right = offset(p, -l.width_m / 2)
                    add(prism_walls(left + right[::-1], 0.7, ref, "bridge_deck", ident))
                    ribbon("bridge_soffit", ident, p, l.width_m, -0.7)
            for j, p in enumerate(profile_runs(outer.geometry.points, True)):
                side = offset(p, -outer.width_m / 2 + 0.12)
                ident = f"{eid}:{j}"
                ribbon("rail_top", ident, side, 0.18, 0.65)
                for k, (a, b) in enumerate(zip(side, side[1:])):
                    c = (b[0], b[1], b[2] + 0.65)
                    e = (a[0], a[1], a[2] + 0.65)
                    add(generic_surface("rail_side", f"{ident}:{k}", [(a, b, c), (a, c, e)], ref))
            for j, p in enumerate(profile_runs(outer.geometry.points, False)):
                p = offset(p, -outer.width_m / 2 - 1.15)
                ribbon(
                    "sidewalk", f"{eid}:approach:{j}", subsegments(p, 3, length(p) - 3), 2.1, 0.13
                )
        elif all(abs(p[2]) < 0.01 for p in outer.geometry.points):
            p = offset(outer.geometry.points, -outer.width_m / 2 - 1.15)
            ribbon("sidewalk", eid, subsegments(p, 3, length(p) - 3), 2.1, 0.13)
    # Stop lines only at explicitly signalled junctions in this synthetic dataset.
    tls = {n["id"] for n in d["nodes"] if n["type"] == "traffic_light"}
    for l in lanes:
        if m.road_index[l.road_id].to_junction in tls:
            p = l.geometry.points
            dist = length(p)
            ribbon(
                "stop_mark",
                l.lane_id,
                subsegments(p, max(0, dist - 1.2), max(0, dist - 0.8)),
                l.width_m - 0.12,
                0.03,
            )
    for i, p in enumerate(d["support_points"]):
        require(
            clearance(p, 3, [l for l in all_lanes if l.road_id not in bridge_edges], 2),
            "bridge support intersects ground traffic",
        )
        place(f"column{i}", "prototype-kit", "infrastructure", p, [2.4, 5.3, 3.2])
    # Stable grid-lot generator with conservative footprint-vs-lane clearance, including internal lanes.
    rule = d["buildings"]
    rng = random.Random(d["seed"])
    x0, y0, x1, y1 = d["bounds"]
    candidates = []
    x = x0 + rule["margin_m"]
    while x <= x1 - rule["margin_m"]:
        y = y0 + rule["margin_m"]
        while y <= y1 - rule["margin_m"]:
            w = rng.choice([16, 18, 22, 24])
            dep = rng.choice([16, 20, 24])
            p = (x, y, 0.0)
            if clearance(p, math.hypot(w, dep) / 2, all_lanes, rule["clearance_m"]):
                candidates.append((p, w, dep))
            y += rule["spacing_m"]
        x += rule["spacing_m"]
    rng.shuffle(candidates)
    require(len(candidates) >= rule["count"] + 8, "not enough safe lots")
    footprints = []
    for i, (p, w, dep) in enumerate(candidates[: rule["count"]]):
        x, y, z = p
        h = rng.choice([12, 16, 20, 28]) if i % 3 == 0 else rng.choice([5, 7, 9])
        cat = "commercial" if i % 3 == 0 else "suburban"
        foot = [
            (x - w / 2, y - dep / 2),
            (x + w / 2, y - dep / 2),
            (x + w / 2, y + dep / 2),
            (x - w / 2, y + dep / 2),
        ]
        footprints.append(dict(id=f"b{i}", footprint=foot, height_m=h))
        if i % 8 == 0:
            top = [(*q, h) for q in foot]
            add(surface("building_roof", f"b{i}", polygon_triangles(top), ref))
            add(prism_walls(top, h, ref, "building_wall", f"b{i}"))
        else:
            place(f"b{i}", "city-kit-" + cat, "buildings", p, [w, h, dep])
    # Reserved independent lots: private paved service pads (not SUMO roads), and trees.
    for i, (p, w, dep) in enumerate(candidates[rule["count"] : rule["count"] + 8]):
        if i < 4:
            place(f"pad{i}", "city-kit-roads", "infrastructure", p, [10, 0.16, 10])
        else:
            for j, dx in enumerate((-5, 5)):
                q = (p[0] + dx, p[1], 0)
                place(f"tree{i}_{j}", "tree", "greenery", q, [4, 6, 4])
    data = dict(
        schema_version=1,
        map_hash=m.content_hash(),
        geometry_hash=network.geometry_hash(),
        source_hash=digest(d),
        bounds=d["bounds"],
        surfaces=surfaces,
        objects=objects,
        footprints=footprints,
        counts=counts,
        traffic_lights=sorted(tls),
        bridge_edges=sorted(bridge_edges),
        building_count=len(footprints),
    )
    data["world_hash"] = digest(data)
    return data
