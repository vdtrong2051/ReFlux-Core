"""Read-only cluster APIs share the D1 graph service; no independent topology load."""

import asyncio
from fastapi import HTTPException, Query
from core.clusters.model import ClusterTopology


class ClusterService:
    def __init__(self, graph):
        self.graph = graph
        self.lock = asyncio.Lock()
        self.topology = None
        self.input = None
        self.cached = None

    async def current(self):
        async with self.lock:
            for _ in range(3):
                t, p = await self.graph.current()
                if t is None or p is None:
                    self.input = self.cached = None
                    return None, None
                if self.topology is None or self.topology.topology_hash != t.topology_hash:
                    c = await asyncio.to_thread(ClusterTopology, t)
                    t, p = await self.graph.current()
                    if t is None or p is None or t.topology_hash != c.topology_hash:
                        continue
                    self.topology = c
                    self.input = self.cached = None
                if p is not self.input:
                    self.cached = self.topology.project(p)
                    self.input = p
                return self.topology, self.cached
            return None, None


def install_cluster_routes(app, graph, model):
    service = ClusterService(graph)

    async def get():
        try:
            return await service.current()
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise HTTPException(503, "cluster projection unavailable") from e

    def header(p):
        return dict(
            schema_version=1,
            source="P_SIM",
            identity=p["identity"] if p else None,
            status=p["status"] if p else model.status(),
            tick=p["tick"] if p else None,
            topology_hash=p["topology_hash"] if p else None,
            cluster_hash=p["cluster_hash"] if p else None,
        )

    def page(p, rows, offset, limit):
        return dict(
            **header(p),
            offset=offset,
            limit=limit,
            total=len(rows),
            items=rows[offset : offset + limit],
        )

    def check(c, cid):
        if c is None or cid not in c.clusters:
            raise HTTPException(404, "unknown cluster")

    def scoped(c, sid, cid):
        if c is None or sid not in c.station_lanes or cid not in c.station_lanes[sid]:
            raise HTTPException(404, "unknown station-cluster scope")

    @app.get("/api/v1/clusters/summary")
    async def summary():
        c, p = await get()
        return dict(
            **header(p),
            stats=c.stats() if c else None,
            coverage=p["coverage"] if p else None,
            clusters=p["clusters"] if p else [],
            scope="WEAK_NATIVE_CONNECTED_PARTITION_NO_CONTROL_AUTHORITY",
        )

    @app.get("/api/v1/clusters/membership")
    async def membership(
        cluster_id: str | None = None,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
    ):
        c, p = await get()
        if cluster_id is not None:
            check(c, cluster_id)
        ls = (c.members[cluster_id] if cluster_id else sorted(c.membership)) if c else []
        return dict(
            **header(p),
            offset=offset,
            limit=limit,
            total=len(ls),
            items=[
                dict(
                    lane_id=l,
                    cluster_id=c.membership[l],
                    upstream_root=c.root[l],
                    internal=c.t.lanes[l]["internal"],
                )
                for l in ls[offset : offset + limit]
            ],
        )

    @app.get("/api/v1/clusters/adjacency")
    async def adjacency():
        c, p = await get()
        ids = sorted(c.clusters) if c else []
        pairs = (
            {(r["from_cluster"], r["to_cluster"]): r["boundary_count"] for r in c.adjacency}
            if c
            else {}
        )
        return dict(
            **header(p),
            cluster_ids=ids,
            items=c.adjacency if c else [],
            matrix=[[int((a, b) in pairs) for b in ids] for a in ids],
            boundary_counts=[[pairs.get((a, b), 0) for b in ids] for a in ids],
        )

    @app.get("/api/v1/clusters/boundaries")
    async def boundaries(
        cluster_id: str | None = None,
        direction: str = "both",
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
    ):
        c, p = await get()
        if direction not in ("both", "inbound", "outbound"):
            raise HTTPException(422, "invalid direction")
        if cluster_id is not None:
            check(c, cluster_id)
        ids = sorted(c.boundaries) if c else []
        if cluster_id:
            ids = sorted(
                set(
                    b
                    for d in ("inbound", "outbound")
                    if direction in ("both", d)
                    for b in c.by_cluster[cluster_id][d]
                )
            )
        rows = []
        for bid in ids[offset : offset + limit]:
            b = c.boundaries[bid]
            rows.append(
                dict(
                    **b,
                    upstream=p["exchange"].messages[(bid, "outbound")],
                    downstream=p["exchange"].messages[(bid, "inbound")],
                )
            )
        return dict(**header(p), offset=offset, limit=limit, total=len(ids), items=rows)

    @app.get("/api/v1/clusters/stations")
    async def stations():
        c, p = await get()
        return dict(**header(p), items=c.station_mapping if c else [])

    @app.get("/api/v1/clusters/stations/{station_id}/{cluster_id}/local")
    async def station_local(
        station_id: str,
        cluster_id: str,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
    ):
        c, p = await get()
        scoped(c, station_id, cluster_id)
        try:
            rows = c.station_view(p, model.projection(station_id), station_id, cluster_id)
        except ValueError as exc:
            raise HTTPException(503, "station projection unavailable") from exc
        return dict(
            **page(p, rows, offset, limit),
            station_id=station_id,
            cluster_id=cluster_id,
            scope="LOCAL_STATION_OBSERVATION_ONLY",
        )

    @app.get("/api/v1/clusters/stations/{station_id}/{cluster_id}/received")
    async def received(
        station_id: str,
        cluster_id: str,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
    ):
        c, p = await get()
        scoped(c, station_id, cluster_id)
        # Disconnected or faulted station cannot claim it received neighbor data.
        local = model.projection(station_id)
        s = next((x for x in local["stations"] if x["station_id"] == station_id), None)
        rows = (
            p["exchange"].received(cluster_id)
            if s
            and s["link_state"] == "ONLINE"
            and p["status"] in ("RUNNING", "PAUSED")
            and local["identity"] == p["identity"]
            and local["tick"] == p["tick"]
            else []
        )
        return dict(
            **page(p, rows, offset, limit),
            station_id=station_id,
            cluster_id=cluster_id,
            scope="LOGICAL_NEIGHBOR_ENDPOINT_MESSAGES_NOT_PHYSICAL_DELIVERY",
        )

    return service
