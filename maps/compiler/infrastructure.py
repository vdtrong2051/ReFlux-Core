"""New loader seam for B1–D2, with registry generated against the new native
map. No R2 paths. The full visual/operational acceptance remains REBUILD-C."""

from .packages import *
from core.infrastructure.catalog import (
    inputs,
    compile_catalog,
    validate_catalog,
    read_json,
    map_identity,
    xml,
)
from core.perception.coverage import LaneIndex, Camera, compile_coverage
from core.perception.engine import SensorEngine
from .native import allowed


def load(key):
    folder = data_root() / key
    m, s, n = load_package(folder)
    native, tls, probe, ways, focus = inputs(folder, n)
    d = compile_catalog(n, key, native, tls, probe, ways, focus)
    validate_catalog(d, n, native, tls)
    eligible = []
    for e in xml(folder / "network.net.xml").findall("edge"):
        if n.map.road_index[e.get("id")].internal:
            continue
        for l in e.findall("lane"):
            if (
                any(allowed(l, c) for c in ("passenger", "motorcycle", "bus", "truck"))
                and n.map.lane_index[l.get("id")].geometry.stations()[-1] > 0
            ):
                eligible.append(l.get("id"))
    index = LaneIndex(n, eligible)
    cams = [
        Camera.from_row(r)
        for r in d["devices"]
        if r["subtype"] == "CCTV_CAMERA" and r["config_enabled"]
    ]
    cov = compile_coverage(index, cams)
    need(cams and all(cov[c.device_id] for c in cams), "camera missing coverage")
    return folder, s, n, d, index, cams, cov, focus


def config_for(map_id):
    key = folder_for(map_id).name
    folder, s, n, d, *_ = load(key)
    return d
