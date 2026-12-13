"""Map package resolver, independent of GD1/R2/R4 directory layout."""

from functools import lru_cache
from pathlib import Path
from dataclasses import replace
import re, sys
from .common import *

sys.path[:0] = [str(ROOT / "apps/urban-simulator/backend")]


def verify(folder):
    folder = Path(folder).resolve()
    m = read(folder / "manifest.json")
    need(
        m.get("schema_version") == 2 and m.get("revision") == REV and m.get("key") in REGIONS,
        "invalid map package",
    )
    need(m["map_id"] == REGIONS[m["key"]]["id"] and folder.name == m["key"], "map identity")
    need(
        m["source"]["md5"] == EXPECTED_MD5 and m["source"]["replication"] == 4992,
        "map source mismatch",
    )
    required = {
        "network.net.xml",
        "scenario.json",
        "simulation.sumocfg",
        "demand.rou.xml",
        "canonical.json",
        "road_surfaces.json",
        "event_metadata.json",
    }
    need(required <= set(m["files"]), "missing package inputs")
    for name, h in m["files"].items():
        p = folder / name
        need(
            not Path(name).is_absolute()
            and ".." not in Path(name).parts
            and p.is_file()
            and p.resolve().is_relative_to(folder)
            and not p.is_symlink()
            and re.fullmatch("[0-9a-f]{64}", h)
            and sha(p) == h,
            "map digest " + name,
        )
    return m


def folder_for(map_id):
    k = next((k for k, v in REGIONS.items() if v["id"] == map_id), None)
    need(k is not None, "unknown map " + str(map_id))
    return data_root() / k


@lru_cache(maxsize=2)
def _load(folder, digest):
    from core.traffic.scenario import Scenario
    from geometry_pipeline.network import read_network

    m = verify(folder)
    s = Scenario.load(Path(folder) / "scenario.json")
    need(s.map_id == m["map_id"] and s.map_revision == REV, "scenario identity")
    return m, s, read_network(Path(folder) / "network.net.xml", s.map_id, s.map_revision)


def load_package(folder):
    folder = Path(folder).resolve()
    return _load(str(folder), sha(folder / "manifest.json"))


def real_metadata(scenario):
    p = scenario.config_file.parent / "manifest.json"
    if not p.is_file():
        return None
    m = read(p)
    need(m["map_id"] == scenario.map_id and m["revision"] == scenario.map_revision, "map identity")
    return m


def verify_selected_package(scenario, network):
    from core.traffic.scenario import Scenario

    m = verify(scenario.config_file.parent)
    need(network.raw_sha256 == m["files"]["network.net.xml"], "network drift")
    need(
        replace(scenario, demand_profile=None)
        == Scenario.load(scenario.config_file.parent / "scenario.json"),
        "scenario drift",
    )


def resolve_profile(s):
    folder = s.config_file.parent
    m = verify(folder)
    need(s.map_revision == REV, "obsolete map revision")
    name = s.demand_profile
    need(name in ("low", "normal", "peak", "saturated"), "invalid profile")
    rel = "profiles/" + name + ".rou.xml"
    need(rel in m["files"], "profile unavailable")
    return folder / rel


def resolve_event(s):
    folder = s.config_file.parent
    m = verify(folder)
    parts = s.demand_profile.split("-")
    need(
        len(parts) == 3 and parts[0] == "c2" and parts[2] in ("b0", "event"),
        "invalid event profile",
    )
    case, arm = parts[1:]
    need(case in REGIONS[m["key"]]["events"], "event unavailable")
    rel = f"events/{case}/"
    need(
        rel + "plan.json" in m["files"] and rel + arm + ".rou.xml" in m["files"],
        "event files unavailable",
    )
    return folder / (rel + arm + ".rou.xml"), read(folder / (rel + "plan.json")), arm


def extend_catalog(catalog, root=None):
    for key in REGIONS:
        folder = (Path(root) if root else data_root()) / key
        m, s, n = load_package(folder)
        catalog[key] = (s, n)
        for p in ("low", "normal", "peak", "saturated"):
            catalog[key + "-" + p] = (replace(s, demand_profile=p), n)
        for case in REGIONS[key]["events"]:
            for arm in ("b0", "event"):
                catalog[key + "-c2-" + case + "-" + arm] = (
                    replace(s, demand_profile="c2-" + case + "-" + arm),
                    n,
                )
    return catalog
