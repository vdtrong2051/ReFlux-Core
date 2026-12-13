"""Validated local real-map packages. SUMO owns topology; never run commands from manifests."""

from pathlib import Path
from hashlib import sha256
import json, re, xml.etree.ElementTree as ET
from shared.foundation.validation import require, identifier
from shared.contracts.observer_v1 import MAX_BYTES, encode_wire
from geometry_pipeline.network import read_network
from core.traffic.scenario import Scenario

ROOT = Path(__file__).resolve().parents[4]
MAPS = ROOT / "scenarios"
FILES = {
    "network.net.xml",
    "scenario.json",
    "simulation.sumocfg",
    "demand.rou.xml",
    "boundary.geojson",
    "candidate_manifest.json",
    "m01-candidate.osm",
    "elevation.json",
    "restrictions.json",
    "LICENSE.md",
}

B2_FILES = (FILES - {"m01-candidate.osm"}) | {
    "source.osm",
    "event_metadata.json",
    "render_junction_repairs.json",
}

B4_FILES = B2_FILES | {"visual_roads.json"}


def package_files(meta):
    if meta["revision"] == "r2":
        return B4_FILES
    return FILES if meta["map_id"] == "dn-urban-arterial" else B2_FILES


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def safe_file(root, name):
    require(
        isinstance(name, str) and name in FILES | B2_FILES | B4_FILES, "unexpected package path"
    )
    path = root / name
    require(
        path.is_file() and not path.is_symlink() and path.resolve().parent == root.resolve(),
        "missing/escaped package file " + name,
    )
    require(path.stat().st_size <= 16 * 1024 * 1024, "package file exceeds limit")
    return path


def way_id(edge):
    return edge.lstrip("-").split("#", 1)[0]


def xml(path, tag):
    raw = path.read_bytes()
    require(b"<!DOCTYPE" not in raw.upper() and b"<!ENTITY" not in raw.upper(), "unsafe XML")
    root = ET.fromstring(raw)
    require(root.tag == tag, "unexpected XML root")
    return root


def validate_routes(net, rou, restrictions):
    """B1/B2 passenger probes; M04 has a distinct verified class/corridor contract."""
    if restrictions.get("kind") == "m04_corridor":
        from scripts.prepare_gd1b3 import validate_routes as validate_m04

        return validate_m04(net, rou, restrictions)
    edges = {
        e.get("id"): e
        for e in net.findall("edge")
        if e.get("function", "normal") == "normal" and not e.get("id", "").startswith(":")
    }
    connections = {(c.get("from"), c.get("to")) for c in net.findall("connection")}
    blocked_raw = restrictions["blocked_source_ways"]
    require(
        isinstance(blocked_raw, list) and all(isinstance(x, str) and x for x in blocked_raw),
        "invalid restriction quarantine",
    )
    blocked = set(blocked_raw)
    movement = restrictions.get("movement_policy")
    if movement is not None:
        from scripts.prepare_gd1b2 import restriction_policy, route_graph

        require(
            movement == restriction_policy(net, restrictions["relations"]),
            "movement policy differs from source relations",
        )
        require(blocked == set(movement["blocked_source_ways"]), "movement quarantine mismatch")
        _, valid, adj = route_graph(net, movement)
    types = {v.get("id"): v.get("vClass") for v in rou.findall("vType")}
    require(types == {"car": "passenger"}, "B1 only has fixed passenger probe")
    require(all(x.tag in ("vType", "vehicle") for x in rou), "unexpected demand entry")
    vehicles = rou.findall("vehicle")
    require(0 < len(vehicles) <= 100, "invalid B1 vehicle count")
    seen = set()
    for v in vehicles:
        ident = v.get("id")
        require(ident and ident not in seen and v.get("type") == "car", "invalid vehicle ID/type")
        seen.add(ident)
        require(
            set(v.attrib) <= {"id", "type", "depart", "departLane"}
            and len(v) == 1
            and v[0].tag == "route"
            and set(v[0].attrib) == {"edges"},
            "route must be explicit and immutable",
        )
        require(float(v.get("depart")) >= 0, "invalid depart")
        path = v[0].get("edges", "").split()
        require(len(path) >= 2, "short route")
        for edge in path:
            require(
                edge in edges and way_id(edge) not in blocked, "unsafe or quarantined route " + edge
            )
            require(
                any(
                    (
                        "allow" not in l.attrib
                        or "passenger" in l.get("allow", "").split()
                        or "all" in l.get("allow", "").split()
                    )
                    and not {"passenger", "all"} & set(l.get("disallow", "").split())
                    for l in edges[edge].findall("lane")
                ),
                "passenger forbidden " + edge,
            )
        require(all((a, b) in connections for a, b in zip(path, path[1:])), "route discontinuity")
        if movement is not None:
            require(
                all(k in valid for k in path)
                and all(b in adj.get(a, set()) for a, b in zip(path, path[1:])),
                "probe violates source movement rule or lane permission",
            )
    return len(vehicles)


def load_package(folder):
    folder = Path(folder)
    require(folder.is_dir() and not folder.is_symlink(), "invalid package folder")
    mp = folder / "manifest.json"
    require(mp.is_file() and not mp.is_symlink() and mp.stat().st_size <= 65536, "invalid manifest")
    m = json.loads(mp.read_text(encoding="utf-8"))
    require(
        set(m)
        == {
            "schema_version",
            "map_id",
            "revision",
            "key",
            "label",
            "quality",
            "files",
            "source",
            "scope",
        },
        "manifest fields",
    )
    require(
        type(m["schema_version"]) is int and m["schema_version"] == 1 and m["quality"] == "L1",
        "unsupported map package",
    )
    for k in ("map_id", "revision", "key"):
        identifier(m[k], k)
    require(
        folder.name == m["revision"] and folder.parent.name == m["map_id"],
        "package identity/path mismatch",
    )
    require(
        isinstance(m["label"], str)
        and 0 < len(m["label"]) <= 100
        and m["scope"] == "representative-fixed-routes-read-only",
        "unsupported scope",
    )
    require(set(m["files"]) == package_files(m), "manifest inventory mismatch")
    for name, h in m["files"].items():
        require(
            re.fullmatch("[0-9a-f]{64}", h) is not None and digest(safe_file(folder, name)) == h,
            "package digest mismatch " + name,
        )
    require(m["source"]["license"] == "ODbL 1.0", "source license missing")
    scenario = Scenario.load(folder / "scenario.json")
    require(
        (scenario.map_id, scenario.map_revision, scenario.step_ms)
        == (m["map_id"], m["revision"], 100),
        "scenario mismatch",
    )
    require(scenario.config_file == (folder / "simulation.sumocfg").resolve(), "config mismatch")
    cfg = xml(scenario.config_file, "configuration")
    require(len(cfg) == 1 and cfg[0].tag == "input", "unexpected SUMO config sections")
    require(
        [(x.tag, x.attrib) for x in cfg[0]]
        == [
            ("net-file", {"value": "network.net.xml"}),
            ("route-files", {"value": "demand.rou.xml"}),
        ],
        "unexpected SUMO input",
    )
    net = xml(folder / "network.net.xml", "net")
    rou = xml(folder / "demand.rou.xml", "routes")
    restr = json.loads((folder / "restrictions.json").read_text(encoding="utf-8"))
    if m["revision"] == "r2":
        from scripts.prepare_gd1b4 import validate as validate_b4, MAPS as b4_maps

        ledger = json.loads((folder / "candidate_manifest.json").read_text(encoding="utf-8"))
        require(
            b4_maps.get(m["key"]) == m["map_id"]
            and restr.get("map_key") == m["key"]
            and restr.get("kind") == "b4_refined",
            "B4 identity",
        )
        require(ledger["candidate_sha256"] == m["files"]["source.osm"], "B4 source digest")
        validate_b4(net, rou, restr, ledger)
        event = json.loads((folder / "event_metadata.json").read_text(encoding="utf-8"))
        require(event["status"] == "DOCUMENTED_NOT_ACTUATED", "B4 event scope")
        visual = json.loads((folder / "visual_roads.json").read_text(encoding="utf-8"))
        require(
            (visual["map_id"], visual["revision"]) == (m["map_id"], m["revision"]),
            "B4 visual identity",
        )
        require(
            not set(ledger["selected"]) & {x["osm_way"] for x in visual["roads"]},
            "visual-only road in selected network",
        )
    elif m["map_id"] == "dn-tuyloan-incident":
        from scripts.prepare_gd1b3 import validate_routes as validate_m04

        ledger = json.loads((folder / "candidate_manifest.json").read_text(encoding="utf-8"))
        require(
            m["key"] == "m04" and restr.get("kind") == "m04_corridor", "M04 identity/route contract"
        )
        require(ledger["candidate_sha256"] == m["files"]["source.osm"], "M04 source digest differs")
        validate_m04(net, rou, restr, ledger)
        event = json.loads((folder / "event_metadata.json").read_text(encoding="utf-8"))
        require(
            event["status"] == "DOCUMENTED_NOT_ACTUATED"
            and event["north_approach"] == restr["probes"]["north_approach"],
            "M04 incident scope/coverage",
        )
    elif m["map_id"] != "dn-urban-arterial":
        require(restr.get("kind") != "m04_corridor", "M04 rules used for another map")
        ledger = json.loads((folder / "candidate_manifest.json").read_text(encoding="utf-8"))
        require(isinstance(restr.get("relations"), list), "missing relation ledger")
        blocked = {
            x["ref"] for row in restr["relations"] for x in row["members"] if x["type"] == "way"
        }
        require(
            blocked == set(ledger["blocked_source_ways"]), "incomplete source relation inventory"
        )
        require(isinstance(restr.get("movement_policy"), dict), "missing B2 movement policy")
        groups = restr.get("probes", {}).get("groups", {})
        require(
            set(groups) == {"main", "alternate"}
            and all(isinstance(v, list) and v for v in groups.values()),
            "missing bridge probe groups",
        )
        expected_paths = []
        for tag, key in (("main", "bridge_ways"), ("alternate", "alternate_bridge_ways")):
            ways = set(ledger[key])
            for path in groups[tag]:
                require(
                    isinstance(path, list)
                    and len(path) >= 3
                    and any(way_id(k) in ways for k in path)
                    and way_id(path[0]) not in ways
                    and way_id(path[-1]) not in ways,
                    "bridge probe missing approach or exit",
                )
                expected_paths.append(path)
        require(
            expected_paths
            == [v.find("route").get("edges", "").split() for v in rou.findall("vehicle")],
            "bridge probe demand mismatch",
        )
        require(
            restr["relations"] == ledger["restriction_relations"], "restriction ledger mismatch"
        )
        require(
            json.loads((folder / "event_metadata.json").read_text(encoding="utf-8"))["status"]
            == "DOCUMENTED_NOT_ACTUATED",
            "invalid event scope",
        )
    else:
        require(
            "movement_policy" not in restr and restr.get("kind") != "m04_corridor",
            "B1 policy must stay unchanged",
        )
    if m["revision"] != "r2":
        validate_routes(net, rou, restr)
    n = read_network(folder / "network.net.xml", m["map_id"], m["revision"])
    if m["revision"] == "r2" or m["map_id"] != "dn-urban-arterial":
        from scripts.gd1b2_render_geometry import repair_network

        n = repair_network(
            n, json.loads((folder / "render_junction_repairs.json").read_text(encoding="utf-8"))
        )
    return m, scenario, n


def extend_catalog(catalog, root=MAPS):
    """Called by product launch only; legacy test fixture factory remains unchanged."""
    # r1 is retained for reproducibility; r2 takes precedence for the same map only.
    # Unknown revisions or duplicate keys across map IDs remain errors.
    groups = {}
    for path in sorted(Path(root).glob("*/*/manifest.json")):
        require(not path.parent.parent.is_symlink(), "map directory symlink")
        rev = path.parent.name
        require(rev in ("r1", "r2"), "unsupported map revision")
        groups.setdefault(path.parent.parent.name, {})[rev] = path.parent
    for map_id, revisions in sorted(groups.items()):
        m, s, n = load_package(revisions.get("r2") or revisions["r1"])
        require(m["key"] not in catalog, "duplicate scenario key")
        catalog[m["key"]] = (s, n)
    return catalog


def real_metadata(scenario):
    folder = scenario.config_file.parent
    p = folder / "manifest.json"
    if not p.is_file():
        return None
    m = json.loads(p.read_text(encoding="utf-8"))
    require(
        (m["map_id"], m["revision"]) == (scenario.map_id, scenario.map_revision),
        "real metadata identity",
    )
    return m


def compact_geometry(geometry):
    """Quantization only on viewer mesh; canonical coords, hash and topology untouched."""
    for s in geometry["surfaces"]:
        s["vertices"] = [tuple(round(v, 4) for v in p) for p in s["vertices"]]
        s["normals"] = [tuple(round(v, 6) for v in p) for p in s["normals"]]
    return geometry


def check_observer(n, heads):
    m = n.map
    wire = dict(
        schema_version=1,
        kind="observer_map",
        session_id="f" * 32,
        map_id=m.map_id,
        map_revision=m.revision,
        map_hash=m.content_hash(),
        geometry_hash=n.geometry_hash(),
        canonical=m.to_dict(),
        signal_heads=heads,
    )
    size = len(encode_wire(wire).encode("utf-8"))
    require(size <= MAX_BYTES, "observer map exceeds limit")
    return size


def verify_selected_package(scenario, network):
    meta = real_metadata(scenario)
    if meta is None:
        return
    folder = scenario.config_file.parent
    require(set(meta["files"]) == package_files(meta), "package inventory changed")
    for name, h in meta["files"].items():
        require(digest(safe_file(folder, name)) == h, "package changed after load " + name)
    require(
        meta["files"]["network.net.xml"] == network.raw_sha256, "network changed after map load"
    )
    base_scenario = scenario
    if getattr(scenario, "demand_profile", None) is not None:
        from dataclasses import replace

        require(meta["revision"] == "r2", "C1 demand requires R2")
        base_scenario = replace(scenario, demand_profile=None)
    require(
        Scenario.load(folder / "scenario.json") == base_scenario, "scenario changed after selection"
    )
    if meta["revision"] == "r2" or meta["map_id"] != "dn-urban-arterial":
        from scripts.gd1b2_render_geometry import network_ledger

        require(
            network_ledger(folder / "network.net.xml")
            == json.loads((folder / "render_junction_repairs.json").read_text(encoding="utf-8")),
            "render ledger changed after selection",
        )
    if meta["revision"] == "r2":
        from scripts.prepare_gd1b4 import validate as validate_b4

        require(
            validate_b4(
                xml(folder / "network.net.xml", "net"),
                xml(folder / "demand.rou.xml", "routes"),
                json.loads((folder / "restrictions.json").read_text(encoding="utf-8")),
                json.loads((folder / "candidate_manifest.json").read_text(encoding="utf-8")),
            )
            > 0,
            "B4 route validation failed",
        )
    else:
        require(
            validate_routes(
                xml(folder / "network.net.xml", "net"),
                xml(folder / "demand.rou.xml", "routes"),
                json.loads((folder / "restrictions.json").read_text(encoding="utf-8")),
            )
            > 0,
            "route validation failed",
        )
