"""Read-only paginated graph projections; independent of legacy telemetry."""

import asyncio
from fastapi import HTTPException, Query
from core.graphs.loader import load_graph
from core.infrastructure.catalog import need


class GraphService:
    def __init__(self, model, loader=load_graph):
        self.model = model
        self.loader = loader
        self.lock = asyncio.Lock()
        self.topology = None
        self.cache_key = None
        self.cached = None

    async def current(self):
        # Load static topology off the API loop once per map/config. Re-read identity
        # after await so a switched/reset run never receives a stale projection.
        async with self.lock:
            for _ in range(3):
                l = self.model.layout
                if l is None:
                    self.cached = None
                    self.cache_key = None
                    return None, None
                i = dict(l.identity)
                key = {k: v for k, v in i.items() if k not in ("session_id", "run_id")}
                if self.topology is None or self.topology.identity != key:
                    t = (
                        await asyncio.to_thread(self.loader, i, l)
                        if self.loader is load_graph
                        else await asyncio.to_thread(self.loader, i)
                    )
                    # A reconnect may clear the receiver temporarily. Keep only static topology;
                    # never project until the current validated layout is present again.
                    if t.identity != key:
                        raise ValueError("graph loader returned wrong topology")
                    self.topology = t
                    self.cache_key = None
                    if self.model.layout is None or self.model.layout.identity != i:
                        continue
                status = self.model.status()
                cache = (i["session_id"], i["run_id"], self.model.seq, status, id(self.model.wire))
                if cache != self.cache_key:
                    self.cached = self.topology.project(self.model.projection())
                    self.cache_key = cache
                return self.topology, self.cached
            return None, None


def install_graph_routes(app, model, *, loader=load_graph):
    service = GraphService(model, loader)

    async def get():
        try:
            return await service.current()
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise HTTPException(503, "graph projection unavailable") from exc

    def header(p):
        return dict(
            schema_version=1,
            source="P_SIM",
            identity=p["identity"] if p else None,
            status=p["status"] if p else model.status(),
            tick=p["tick"] if p else None,
            topology_hash=p["topology_hash"] if p else None,
        )

    def page(p, rows, offset, limit):
        return dict(
            **header(p),
            offset=offset,
            limit=limit,
            total=len(rows),
            items=rows[offset : offset + limit],
        )

    @app.get("/api/v1/graphs/summary")
    async def summary():
        t, p = await get()
        return dict(
            **header(p),
            counts=None
            if t is None
            else dict(
                junctions=len(t.junctions),
                roads=len(t.roads),
                lanes=len(t.lanes),
                connections=len(t.connections),
                devices=len(t.devices),
                relations=len(t.links),
            ),
            coverage=p["coverage"] if p else None,
            road_notice=p["road_notice"] if p else None,
            scope="OBSERVED_INTERVALS_ONLY_NO_CONTROL_AUTHORITY",
        )

    @app.get("/api/v1/graphs/traffic")
    async def traffic(offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
        t, p = await get()
        ids = sorted(t.lanes) if t else []
        return dict(
            **header(p),
            offset=offset,
            limit=limit,
            total=len(ids),
            items=[t.lane_state(p, k) for k in ids[offset : offset + limit]],
        )

    @app.get("/api/v1/graphs/traffic/lanes/{lane_id:path}")
    async def lane(lane_id: str):
        t, p = await get()
        if t is None or lane_id not in t.lanes:
            raise HTTPException(404, "unknown lane")
        return dict(
            **header(p), lane=t.lane_state(p, lane_id), relations=list(t.relation_rows(p, lane_id))
        )

    @app.get("/api/v1/graphs/topology/{kind}")
    async def topology(
        kind: str, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)
    ):
        if kind not in ("junctions", "roads", "connections"):
            raise HTTPException(404, "unknown topology kind")
        t, p = await get()
        return page(p, getattr(t, kind) if t else [], offset, limit)

    @app.get("/api/v1/graphs/infrastructure")
    async def infrastructure(offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
        t, p = await get()
        return page(p, p["devices"] if p else [], offset, limit)

    @app.get("/api/v1/graphs/infrastructure/edges")
    async def infrastructure_edges(
        offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)
    ):
        t, p = await get()
        return page(p, t.infrastructure_edges if t else [], offset, limit)

    @app.get("/api/v1/graphs/relations")
    async def relations(offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
        t, p = await get()
        return page(p, list(t.relation_rows(p)) if t else [], offset, limit)

    @app.get("/api/v1/graphs/criticality")
    async def criticality():
        t, p = await get()
        return dict(**header(p), criticality=p["criticality"] if p else None)

    return service
