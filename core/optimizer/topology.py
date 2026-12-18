"""Static native topology and coordination graph index built once per run."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from maps.native_compiler import native

AVG_VEHICLE_SPACING_M = 6.5


@dataclass(frozen=True, slots=True)
class LaneInfo:
    lane_id: str
    edge_id: str
    index: int
    length_m: float
    free_speed_mps: float
    allowed_classes: frozenset[str]
    storage_capacity_veh: float


@dataclass(frozen=True, slots=True)
class EdgeInfo:
    edge_id: str
    from_node: str
    to_node: str
    lane_ids: tuple[str, ...]
    length_m: float
    free_speed_mps: float
    free_travel_time_s: float
    storage_capacity_veh: float
    level: int


@dataclass(frozen=True, slots=True)
class TlsLinkInfo:
    link_index: int
    from_edge: str
    to_edge: str
    from_lane: str
    to_lane: str
    via_lane: str | None


@dataclass(frozen=True, slots=True)
class CorridorInfo:
    corridor_id: str
    edge_ids: tuple[str, ...]
    tls_ids: tuple[str, ...]
    adjacent_corridors: tuple[str, ...]


class OptimizerTopology:
    """Immutable run-scoped index over native network, LaneAccess, route policy, and corridors."""

    def __init__(
        self,
        net: dict[str, Any],
        route_policy: dict[str, Any] | None = None,
        coordination_graph: dict[str, Any] | None = None,
    ) -> None:
        self.net = net
        self.route_policy = route_policy or {"schema_version": 1, "rules": []}
        self.coordination_graph = coordination_graph
        self.class_graphs = native.graphs(net)
        self.lane_access = native.LaneAccess(net)

        coord_edges = (coordination_graph or {}).get("edges", {})
        self.lanes: dict[str, LaneInfo] = {}
        self.edges: dict[str, EdgeInfo] = {}
        self.lane_to_edge: dict[str, str] = {}
        self.outgoing_edges: dict[str, tuple[str, ...]] = {}
        self.incoming_edges: dict[str, tuple[str, ...]] = {}

        out_map: dict[str, set[str]] = defaultdict(set)
        in_map: dict[str, set[str]] = defaultdict(set)

        for eid, el in sorted(net["normal"].items()):
            lane_els = sorted(el.findall("lane"), key=lambda x: int(x.get("index", "0")))
            lane_ids: list[str] = []
            lengths: list[float] = []
            speeds: list[float] = []
            total_cap = 0.0
            for lane_el in lane_els:
                lid = lane_el.get("id", "")
                idx = int(lane_el.get("index", "0"))
                length_m = max(1.0, float(lane_el.get("length", "1.0")))
                speed_mps = max(0.5, float(lane_el.get("speed", "13.89")))
                allowed = frozenset(c for c in native.CLASSES if native.permitted(lane_el.attrib, c))
                cap = max(1.0, length_m / AVG_VEHICLE_SPACING_M)
                self.lanes[lid] = LaneInfo(
                    lane_id=lid,
                    edge_id=eid,
                    index=idx,
                    length_m=length_m,
                    free_speed_mps=speed_mps,
                    allowed_classes=allowed,
                    storage_capacity_veh=cap,
                )
                self.lane_to_edge[lid] = eid
                lane_ids.append(lid)
                lengths.append(length_m)
                speeds.append(speed_mps)
                total_cap += cap
            edge_len = max(lengths) if lengths else 1.0
            free_speed = max(speeds) if speeds else 13.89
            level = int(coord_edges[eid].get("level", 3)) if eid in coord_edges else 3
            self.edges[eid] = EdgeInfo(
                edge_id=eid,
                from_node=el.get("from", ""),
                to_node=el.get("to", ""),
                lane_ids=tuple(lane_ids),
                length_m=edge_len,
                free_speed_mps=free_speed,
                free_travel_time_s=edge_len / max(0.5, free_speed),
                storage_capacity_veh=max(1.0, total_cap),
                level=level,
            )

        tls_links_raw: dict[str, list[TlsLinkInfo]] = defaultdict(list)
        tls_in: dict[str, set[str]] = defaultdict(set)
        tls_out: dict[str, set[str]] = defaultdict(set)

        for conn_el in net["connections"]:
            fe = conn_el.get("from", "")
            te = conn_el.get("to", "")
            if fe in self.edges and te in self.edges:
                out_map[fe].add(te)
                in_map[te].add(fe)
            tl = conn_el.get("tl")
            if tl:
                fl_idx = conn_el.get("fromLane", "0")
                tl_idx = conn_el.get("toLane", "0")
                link_idx = int(conn_el.get("linkIndex", "0"))
                tls_links_raw[tl].append(
                    TlsLinkInfo(
                        link_index=link_idx,
                        from_edge=fe,
                        to_edge=te,
                        from_lane=f"{fe}_{fl_idx}",
                        to_lane=f"{te}_{tl_idx}",
                        via_lane=conn_el.get("via"),
                    )
                )
                tls_in[tl].add(fe)
                tls_out[tl].add(te)

        for eid in self.edges:
            self.outgoing_edges[eid] = tuple(sorted(out_map.get(eid, ())))
            self.incoming_edges[eid] = tuple(sorted(in_map.get(eid, ())))

        self.tls_links: dict[str, tuple[TlsLinkInfo, ...]] = {
            tl: tuple(sorted(items, key=lambda r: (r.link_index, r.from_lane, r.to_lane)))
            for tl, items in sorted(tls_links_raw.items())
        }
        self.tls_incoming_edges: dict[str, tuple[str, ...]] = {
            tl: tuple(sorted(edges)) for tl, edges in tls_in.items()
        }
        self.tls_outgoing_edges: dict[str, tuple[str, ...]] = {
            tl: tuple(sorted(edges)) for tl, edges in tls_out.items()
        }

        self.corridors, self.edge_to_corridor, self.tls_to_corridor = self._build_corridors()

    def _build_corridors(
        self,
    ) -> tuple[dict[str, CorridorInfo], dict[str, str], dict[str, str]]:
        """Group connected signalized junctions and arterial edges into deterministic corridors."""
        edge_to_corridor: dict[str, str] = {}
        tls_to_corridor: dict[str, str] = {}
        corridor_edges: dict[str, set[str]] = {}
        corridor_tls: dict[str, set[str]] = {}

        # Build TLS adjacency within <= 4 directed edge hops
        tls_ids = sorted(self.tls_links)
        edge_to_tls: dict[str, set[str]] = defaultdict(set)
        for tl in tls_ids:
            for e in self.tls_incoming_edges.get(tl, ()):
                edge_to_tls[e].add(tl)
            for e in self.tls_outgoing_edges.get(tl, ()):
                edge_to_tls[e].add(tl)

        tls_adj: dict[str, set[str]] = {tl: set() for tl in tls_ids}
        for tl in tls_ids:
            seeds = list(self.tls_outgoing_edges.get(tl, ()))
            dist = {e: 1 for e in seeds}
            q = deque(seeds)
            while q:
                cur = q.popleft()
                for other_tl in edge_to_tls.get(cur, ()):
                    if other_tl != tl:
                        tls_adj[tl].add(other_tl)
                        tls_adj[other_tl].add(tl)
                if dist[cur] >= 4:
                    continue
                for nxt in self.outgoing_edges.get(cur, ()):
                    if nxt not in dist:
                        dist[nxt] = dist[cur] + 1
                        q.append(nxt)

        # Connected components of TLS form signalized corridors
        seen_tls: set[str] = set()
        idx = 1
        for tl in tls_ids:
            if tl in seen_tls:
                continue
            comp: list[str] = []
            q = deque([tl])
            seen_tls.add(tl)
            while q:
                cur = q.popleft()
                comp.append(cur)
                for nxt in sorted(tls_adj[cur]):
                    if nxt not in seen_tls:
                        seen_tls.add(nxt)
                        q.append(nxt)
            cid = f"corridor-{idx:03d}"
            idx += 1
            corridor_tls[cid] = set(comp)
            edges_set: set[str] = set()
            for t in comp:
                tls_to_corridor[t] = cid
                edges_set.update(self.tls_incoming_edges.get(t, ()))
                edges_set.update(self.tls_outgoing_edges.get(t, ()))
            # Expand 2 hops upstream and downstream along backbone/arterial edges
            frontier = deque((e, 0) for e in sorted(edges_set))
            while frontier:
                cur, depth = frontier.popleft()
                if depth >= 2:
                    continue
                for nbr in (*self.incoming_edges.get(cur, ()), *self.outgoing_edges.get(cur, ())):
                    if nbr not in edges_set and self.edges[nbr].level <= 3:
                        edges_set.add(nbr)
                        frontier.append((nbr, depth + 1))
            corridor_edges[cid] = edges_set

        # Assign remaining edges to nearest corridor by BFS on undirected adjacency, or backbone corridor
        undirected: dict[str, set[str]] = defaultdict(set)
        for eid, outs in self.outgoing_edges.items():
            for o in outs:
                undirected[eid].add(o)
                undirected[o].add(eid)

        assign_q: deque[str] = deque()
        for cid in sorted(corridor_edges):
            for eid in sorted(corridor_edges[cid]):
                if eid not in edge_to_corridor:
                    edge_to_corridor[eid] = cid
                    assign_q.append(eid)

        while assign_q:
            cur = assign_q.popleft()
            cid = edge_to_corridor[cur]
            for nbr in sorted(undirected.get(cur, ())):
                if nbr not in edge_to_corridor:
                    edge_to_corridor[nbr] = cid
                    corridor_edges[cid].add(nbr)
                    assign_q.append(nbr)

        # Unassigned edges (e.g., highway maps with disconnected/far components or no TLS)
        for eid in sorted(self.edges):
            if eid in edge_to_corridor:
                continue
            cid = f"corridor-{idx:03d}"
            idx += 1
            corridor_tls[cid] = set()
            comp_edges: set[str] = {eid}
            edge_to_corridor[eid] = cid
            q = deque([eid])
            while q:
                cur = q.popleft()
                for nbr in sorted(undirected.get(cur, ())):
                    if nbr not in edge_to_corridor:
                        edge_to_corridor[nbr] = cid
                        comp_edges.add(nbr)
                        q.append(nbr)
            corridor_edges[cid] = comp_edges

        adj_corridors: dict[str, set[str]] = {cid: set() for cid in corridor_edges}
        for eid, outs in self.outgoing_edges.items():
            c1 = edge_to_corridor[eid]
            for o in outs:
                c2 = edge_to_corridor[o]
                if c1 != c2:
                    adj_corridors[c1].add(c2)

        corridors = {
            cid: CorridorInfo(
                corridor_id=cid,
                edge_ids=tuple(sorted(corridor_edges[cid])),
                tls_ids=tuple(sorted(corridor_tls.get(cid, ()))),
                adjacent_corridors=tuple(sorted(adj_corridors[cid])),
            )
            for cid in sorted(corridor_edges)
        }
        return corridors, edge_to_corridor, tls_to_corridor

    @classmethod
    def from_files(
        cls,
        network_path: Path | str,
        route_policy_path: Path | str | None = None,
        coordination_path: Path | str | None = None,
    ) -> OptimizerTopology:
        net = native.read_net(Path(network_path))
        policy = None
        if route_policy_path is not None and Path(route_policy_path).is_file():
            policy = json.loads(Path(route_policy_path).read_text(encoding="utf-8"))
        coord = None
        if coordination_path is not None and Path(coordination_path).is_file():
            coord = json.loads(Path(coordination_path).read_text(encoding="utf-8"))
        return cls(net=net, route_policy=policy, coordination_graph=coord)
