"""E2 vehicle specifications, exact SUMO signal link mapping, deterministic urban load."""

import json, math, shutil, random
from pathlib import Path
from collections import defaultdict
from xml.etree import ElementTree as ET
from core.traffic.scenario import Scenario
from geometry_pipeline.network import points

ROOT = Path(__file__).resolve().parents[4]
CATALOG = {
    "car": dict(
        length=4.5,
        width=1.8,
        height=1.5,
        gap=2.5,
        accel=2.6,
        decel=4.5,
        vclass="passenger",
        speed=13.89,
        label="Ô tô con",
        color="e88c51",
    ),
    "motorcycle": dict(
        length=2.1,
        width=0.8,
        height=1.35,
        gap=1.2,
        accel=3.0,
        decel=5.0,
        vclass="motorcycle",
        speed=12.5,
        label="Xe máy",
        color="3b82c4",
    ),
    "truck": dict(
        length=8.5,
        width=2.5,
        height=3.3,
        gap=3.0,
        accel=1.2,
        decel=4.0,
        vclass="truck",
        speed=11.1,
        label="Xe tải",
        color="e0a33b",
    ),
    "bus": dict(
        length=10.0,
        width=2.5,
        height=3.2,
        gap=3.0,
        accel=1.3,
        decel=4.0,
        vclass="bus",
        speed=11.1,
        label="Xe buýt",
        color="25a18e",
    ),
}
MIX = (
    "car",
    "motorcycle",
    "car",
    "motorcycle",
    "truck",
    "car",
    "motorcycle",
    "bus",
    "car",
    "motorcycle",
)


def add_types(root):
    for name, s in CATALOG.items():
        ET.SubElement(
            root,
            "vType",
            id=name,
            vClass=s["vclass"],
            length=str(s["length"]),
            width=str(s["width"]),
            height=str(s["height"]),
            minGap=str(s["gap"]),
            accel=str(s["accel"]),
            decel=str(s["decel"]),
            maxSpeed=str(s["speed"]),
            sigma="0",
            speedFactor="1",
            speedDev="0",
        )


def mixed_routes(path):
    """Only change vehicle types; preserve E1 departure times and topology."""
    root = ET.parse(path).getroot()
    for x in root.findall("vType"):
        root.remove(x)
    types = ET.Element("routes")
    add_types(types)
    for x in reversed(list(types)):
        root.insert(0, x)
    for i, v in enumerate(root.findall("vehicle")):
        v.set("type", MIX[i % len(MIX)])
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def signal_heads(path, ref):
    root = ET.parse(path).getroot()
    lanes = {
        (e.get("id"), l.get("index")): l for e in root.findall("edge") for l in e.findall("lane")
    }
    programs = defaultdict(set)
    for tl in root.findall("tlLogic"):
        programs[tl.get("id")].update(len(p.get("state")) for p in tl.findall("phase"))
    connections = defaultdict(list)
    for c in root.findall("connection"):
        if "tl" in c.attrib:
            connections[(c.get("tl"), c.get("from"), c.get("fromLane"))].append(c.attrib)
    heads = []
    for (tls, edge, lane), rows in sorted(connections.items()):
        pts = points(lanes[edge, lane].get("shape"))
        a, b = pts[-2:]
        dx, dy = b[0] - a[0], b[1] - a[1]
        norm = math.hypot(dx, dy)
        dx /= norm
        dy /= norm
        right = (dy, -dx)
        outer = points(lanes[edge, "0"].get("shape"))[-1]
        width = float(lanes[edge, "0"].get("width", "3.2"))
        mount = (
            outer[0] - dx * 2 + right[0] * (width / 2 + 0.8),
            outer[1] - dy * 2 + right[1] * (width / 2 + 0.8),
            outer[2],
        )
        for i, c in enumerate(sorted(rows, key=lambda x: int(x["linkIndex"]))):
            idx = int(c["linkIndex"])
            shift = (i - (len(rows) - 1) / 2) * 0.8
            if tls not in programs or any(idx >= n for n in programs[tls]) or idx < 0:
                raise ValueError("signal link index out of phase bounds")
            p = (b[0] - dx * 2 + right[0] * shift, b[1] - dy * 2 + right[1] * shift, b[2] + 5.0)
            heads.append(
                dict(
                    id=f"{tls}:{idx}:{edge}:{lane}:{i}",
                    tls=tls,
                    index=idx,
                    from_lane=lanes[edge, lane].get("id"),
                    to_lane=lanes[c["to"], c["toLane"]].get("id"),
                    direction=c.get("dir", ""),
                    position=ref.sumo_to_godot(p),
                    mount=ref.sumo_to_godot(mount),
                    approach=edge,
                )
            )
    for tls, ns in programs.items():
        if len(ns) != 1 or {h["index"] for h in heads if h["tls"] == tls} != set(
            range(next(iter(ns)))
        ):
            raise ValueError("incomplete SUMO signal mapping " + tls)
    return heads


def signal_vector(heads, signals):
    states = {s["id"]: s["state"] for s in signals}
    return {h["id"]: states[h["tls"]][h["index"]] if h["tls"] in states else "?" for h in heads}


def load_routes(net_path, count):
    """Route walks on the actual directed connection graph; no synthetic bypass roads.
    Front-first stopped insertion, no safety overrides. All walks exceed 60s max travel.
    """
    if count not in (200, 500, 1000, 2000, 5000):
        raise ValueError("unsupported urban load")
    root = ET.parse(net_path).getroot()
    edges = {e.get("id"): e for e in root.findall("edge") if not e.get("id").startswith(":")}
    successors = defaultdict(set)
    first = defaultdict(set)
    for c in root.findall("connection"):
        a, b = c.get("from"), c.get("to")
        if a in edges and b in edges:
            successors[a].add(b)
            first[a, c.get("fromLane")].add(b)
    alive = set(edges)
    while True:
        next_alive = {e for e in alive if successors[e] & alive}
        if next_alive == alive:
            break
        alive = next_alive
    lengths = {e: float(edges[e].find("lane").get("length")) for e in edges}
    rng = random.Random(42)
    lanes = []
    for edge in sorted(alive):
        for lane in edges[edge].findall("lane"):
            opts = sorted(first[edge, lane.get("index")] & alive)
            if not opts:
                continue
            # Deterministic, distributed paths with no dead-end termination.
            route = [edge, rng.choice(opts)]
            while sum(lengths[x] for x in route[1:]) < 1800:
                route.append(rng.choice(sorted(successors[route[-1]] & alive)))
            lanes.append(
                dict(
                    edge=edge,
                    lane=lane.get("index"),
                    route=route,
                    pos=float(lane.get("length")) - 12,
                    used=0,
                )
            )
    # Round robin lane occupancy; each follower has explicit front-bumper separation.
    vehicles = []
    index = 0
    while len(vehicles) < count:
        progressed = False
        for row in lanes:
            kind = MIX[index % len(MIX)]
            s = CATALOG[kind]
            if row["pos"] < s["length"] + 8:
                continue
            vehicles.append((row.copy(), kind))
            row["pos"] -= s["length"] + 5.0
            row["used"] += 1
            index += 1
            progressed = True
            if len(vehicles) == count:
                break
        if not progressed:
            raise ValueError(
                f"urban load capacity {len(vehicles)} < {count}; no artificial safety override"
            )
    routes = ET.Element("routes")
    add_types(routes)
    for i, row in enumerate(lanes):
        if row["used"]:
            ET.SubElement(routes, "route", id=f"R{i}", edges=" ".join(row["route"]))
    lookup = {(r["edge"], r["lane"]): i for i, r in enumerate(lanes)}
    for i, (row, kind) in enumerate(vehicles):
        ET.SubElement(
            routes,
            "vehicle",
            id=f"U{i:05d}",
            type=kind,
            route=f"R{lookup[row['edge'], row['lane']]}",
            depart="0",
            departPos=f"{row['pos']:.3f}",
            departSpeed="0",
            departLane=row["lane"],
            speedFactor="1",
        )
    return routes


def make_urban_load(out, scenario, count):
    out.mkdir(parents=True, exist_ok=False)
    source = scenario.config_file.parent / "sandbox.net.xml"
    shutil.copyfile(source, out / "sandbox.net.xml")
    ET.ElementTree(load_routes(source, count)).write(
        out / "routes.rou.xml", encoding="utf-8", xml_declaration=True
    )
    (out / "sandbox.sumocfg").write_text(
        '<configuration><input><net-file value="sandbox.net.xml"/><route-files value="routes.rou.xml"/></input><time><step-length value="0.1"/></time><processing><eager-insert value="true"/></processing></configuration>',
        encoding="utf-8",
    )
    (out / "scenario.json").write_text(
        json.dumps(
            dict(
                schema_version=1,
                map_id=scenario.map_id,
                map_revision=scenario.map_revision,
                step_ms=100,
                seed=scenario.seed,
                config_file="sandbox.sumocfg",
            )
        ),
        encoding="utf-8",
    )
    return Scenario.load(out / "scenario.json")
