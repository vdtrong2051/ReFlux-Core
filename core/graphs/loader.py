"""Read-only local topology loader, never from legacy telemetry."""

from pathlib import Path
from core.infrastructure.catalog import read_json, need, xml
from core.perception.station import Layout
from core.perception.engine import SensorEngine
from .model import GraphTopology


def load_graph(identity, layout=None):
    from scripts.compile_infrastructure import MAPS
    from scripts.compile_sensor_coverage import load, ROOT

    if layout is not None and layout.graph_network is not None:
        need(
            layout.identity == identity and layout.graph_folder is not None,
            "graph layout identity mismatch",
        )
        l = layout
        n = l.graph_network
        folder = Path(l.graph_folder)
    else:
        key = next((k for k, v in MAPS.items() if v == identity["map_id"]), None)
        need(key is not None, "unknown graph map")
        folder, s, n, d, index, cams, cov, focus = load(key)
        need(d["config_hash"] == identity["config_hash"], "graph config mismatch")
        e = SensorEngine(index=index, cameras=cams, coverage=cov, identity=identity)
        l = Layout(
            dict(identity),
            {r["device_id"]: r for r in d["devices"]},
            {c.device_id: c for c in cams},
            cov,
            {lid: x.geometry.stations()[-1] for lid, x in index.lanes.items()},
            e.profile_hash,
        )
    plans = {}
    for path in sorted((ROOT / "scenarios/_c2_events").glob("*/plan.json")):
        p = read_json(path)
        if p["map_id"] == identity["map_id"]:
            plans[p["case"]] = p
    permissions = {
        x.get("id"): dict(allow=x.get("allow"), disallow=x.get("disallow"))
        for edge in xml(folder / "network.net.xml").findall("edge")
        for x in edge.findall("lane")
    }
    return GraphTopology(n, l, plans, permissions)
