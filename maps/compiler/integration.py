"""Check the new package through the retained native/graph/perception interfaces."""

import argparse, sys, time
from pathlib import Path
from .common import *
from .packages import load_package, verify_selected_package


def run(out):
    sys.path[:0] = [
        str(ROOT / "apps/urban-simulator/backend"),
        str(ROOT / "apps/command-center/backend"),
    ]
    from core.infrastructure.catalog import map_identity
    from core.perception.station import Layout
    from core.perception.engine import SensorEngine
    from core.graphs.loader import load_graph
    from core.clusters.model import ClusterTopology
    from .infrastructure import load

    result = {}
    for key in REGIONS:
        started = time.monotonic()
        folder, s, n, d, index, cams, cov, focus = load(key)
        verify_selected_package(s, n)
        ident = {
            k: d["map_identity"][k] for k in ("map_id", "map_revision", "map_hash", "geometry_hash")
        }
        ident.update(config_hash=d["config_hash"], session_id="rebuild-a", run_id="rebuild-a")
        engine = SensorEngine(index=index, cameras=cams, coverage=cov, identity=ident)
        l = Layout(
            ident,
            {r["device_id"]: r for r in d["devices"]},
            {c.device_id: c for c in cams},
            cov,
            {lid: x.geometry.stations()[-1] for lid, x in index.lanes.items()},
            engine.profile_hash,
            n,
            folder,
        )
        g = load_graph(ident, l)
        c = ClusterTopology(g)
        need(set(c.membership) == set(g.lanes), "cluster membership")
        result[key] = {
            "status": "PASS",
            "map_identity": map_identity(n),
            "devices": len(d["devices"]),
            "cameras": len(cams),
            "lanes": len(g.lanes),
            "clusters": len(c.clusters),
            "seconds": round(time.monotonic() - started, 3),
        }
        write(out, result)
        print("[PASS adapter]", key, result[key], flush=True)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    run(a.out)
