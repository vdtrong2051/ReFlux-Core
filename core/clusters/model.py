"""Deterministic connected partition of native lane graph; no traffic truth or actuation.
Contract upstream via chains, partition weak native adjacency, retain exact directed cuts.
"""

from collections import defaultdict, deque, Counter
from math import isfinite
from heapq import heappush, heappop
from core.infrastructure.catalog import need, digest
from core.perception.station import length

BUDGETS = {
    "dn-urban-arterial": (6, 8, 10),
    "dn-hoaxuan-construction": (4, 5, 6),
    "dn-hanriver-event": (4, 5, 6),
    "dn-tuyloan-incident": (3, 4, 5),
}
LIVE = {"RUNNING", "PAUSED"}


def components(adj):
    remaining = set(adj)
    result = []
    while remaining:
        seed = min(remaining)
        q = [seed]
        remaining.remove(seed)
        for a in q:
            for b in sorted(adj[a]):
                if b in remaining:
                    remaining.remove(b)
                    q.append(b)
        result.append(tuple(sorted(q)))
    return sorted(result, key=lambda x: (-len(x), x[0]))


def distances(adj, seeds):
    d = {s: 0 for s in seeds}
    q = deque(seeds)
    while q:
        a = q.popleft()
        for b in sorted(adj[a]):
            if b not in d:
                d[b] = d[a] + 1
                q.append(b)
    return d


class ClusterTopology:
    def __init__(self, t, budget=None, method="BALANCED_FRONTIER"):
        need(method in ("BALANCED_FRONTIER", "MULTISOURCE_BFS"), "partition method")
        self.method = method
        self.t = t
        self.identity = dict(t.identity)
        self.topology_hash = t.topology_hash
        self.budget = budget if budget is not None else BUDGETS[t.identity["map_id"]][1]
        need(type(self.budget) is int and 1 <= self.budget <= 64, "cluster budget")
        lids = set(t.lanes)
        need(bool(lids), "empty topology")
        via_parent = {}
        physical = set()
        for c in t.connections:
            a, b, v = c["from_lane"], c["to_lane"], c["via_lane"]
            need(a in lids and b in lids and (v is None or v in lids), "unknown canonical lane")
            physical.add((a, v or b))
            if v is not None:
                need(
                    t.lanes[v]["internal"] and (v not in via_parent or via_parent[v] == a),
                    "ambiguous via ownership",
                )
                via_parent[v] = a
        self.physical = sorted(physical)
        self.root = {}
        for lid in sorted(lids):
            a = lid
            seen = set()
            while a in via_parent:
                need(a not in seen, "cyclic via ownership")
                seen.add(a)
                a = via_parent[a]
            self.root[lid] = a
        groups = defaultdict(list)
        for lid, a in self.root.items():
            groups[a].append(lid)
        self.adj = {a: set() for a in groups}
        for a, b in self.physical:
            x, y = self.root[a], self.root[b]
            if x != y:
                self.adj[x].add(y)
                self.adj[y].add(x)
        comps = components(self.adj)
        self.component_count = len(comps)
        self.membership = {}
        self.clusters = {}
        self.seeds = []
        # Event target lanes (one seed per plan where possible), then farthest hop seeds.
        focus = []
        for case, p in sorted(t.plans.items()):
            roots = sorted(
                {self.root[a["lane_id"]] for a in p["actions"] if a["lane_id"] in self.root}
            )
            if roots:
                focus.append(roots[0])
        # Main component receives target budget; each disconnected component is explicitly separate.
        # Never merge disconnected islands to satisfy an arbitrary requested count.
        for ci, comp in enumerate(comps):
            allowed = set(comp)
            k = min(self.budget if ci == 0 else 1, len(comp))
            seeds = []
            for a in focus:
                if a in allowed and a not in seeds and len(seeds) < k:
                    seeds.append(a)
            if not seeds:
                seeds = [min(comp, key=lambda a: (-len(self.adj[a]), a))]
            while len(seeds) < k:
                d = distances(self.adj, seeds)
                seeds.append(min((a for a in comp if a not in seeds), key=lambda a: (-d[a], a)))
            # Both candidates grow connected territories on real weak transitions only.
            owners = {a: j for j, a in enumerate(seeds)}
            if method == "MULTISOURCE_BFS":
                q = deque(seeds)
                while q:
                    a = q.popleft()
                    for b in sorted(self.adj[a]):
                        if b not in owners:
                            owners[b] = owners[a]
                            q.append(b)
            else:
                # Grow the smallest non-exhausted territory first; nearest frontier
                # by hop depth, deterministic lane tie break. Connected, not optimal.
                heaps = [[] for _ in seeds]
                sizes = [1] * len(seeds)
                queued = [set() for _ in seeds]

                def push(j, a, depth):
                    for b in sorted(self.adj[a]):
                        if b not in owners and b not in queued[j]:
                            heappush(heaps[j], (depth, b))
                            queued[j].add(b)

                for j, a in enumerate(seeds):
                    push(j, a, 1)
                while len(owners) < len(comp):
                    for h in heaps:
                        while h and h[0][1] in owners:
                            heappop(h)
                    valid = [j for j, h in enumerate(heaps) if h]
                    need(valid, "partition frontier exhausted")
                    j = min(valid, key=lambda j: (sizes[j], j))
                    depth, b = heappop(heaps[j])
                    owners[b] = j
                    sizes[j] += 1
                    push(j, b, depth + 1)
            need(set(owners) == allowed, "partition missed component")
            for j, seed in enumerate(seeds):
                cid = f"cluster-{ci + 1:03d}-{j + 1:02d}"
                roots = sorted(a for a, x in owners.items() if x == j)
                members = sorted(l for a in roots for l in groups[a])
                eligible = [l for l in members if t.lanes[l]["eligible"]]
                self.clusters[cid] = dict(
                    cluster_id=cid,
                    component=ci + 1,
                    seed_lane=seed,
                    root_count=len(roots),
                    lane_count=len(members),
                    eligible_lane_count=len(eligible),
                    eligible_m=sum(t.lanes[l]["length_m"] for l in eligible),
                    internal_lane_count=sum(t.lanes[l]["internal"] for l in members),
                    residual_component=ci != 0,
                )
                self.seeds.append(seed)
                for l in members:
                    need(l not in self.membership, "duplicate ownership")
                    self.membership[l] = cid
        need(
            set(self.membership) == lids and len(self.clusters) <= 128,
            "partition inventory or matrix bound",
        )
        self.members = defaultdict(list)
        for lid, cid in sorted(self.membership.items()):
            self.members[cid].append(lid)
        # Independent connectivity proof on physical lane transitions, not a geometric proxy.
        adj = {lid: set() for lid in lids}
        for a, b in self.physical:
            if self.membership[a] == self.membership[b]:
                adj[a].add(b)
                adj[b].add(a)
        for cid, ls in self.members.items():
            need(len(components({l: adj[l] for l in ls})) == 1, "disconnected cluster " + cid)
        self.boundaries = {}
        self.by_cluster = defaultdict(lambda: {"inbound": [], "outbound": []})
        counts = Counter()
        for a, b in self.physical:
            x, y = self.membership[a], self.membership[b]
            if x == y:
                continue
            bid = "boundary-" + digest([a, b])[:24]
            need(bid not in self.boundaries, "duplicate boundary ID")
            r = dict(
                boundary_id=bid,
                from_cluster=x,
                to_cluster=y,
                from_lane=a,
                to_lane=b,
                upstream_observation_lane=self.root[a],
                downstream_observation_lane=self.root[b],
            )
            self.boundaries[bid] = r
            self.by_cluster[x]["outbound"].append(bid)
            self.by_cluster[y]["inbound"].append(bid)
            counts[x, y] += 1
        self.adjacency = [
            dict(from_cluster=a, to_cluster=b, boundary_count=n)
            for (a, b), n in sorted(counts.items())
        ]
        self.logical_movements = [
            dict(
                c,
                from_cluster=self.membership[c["from_lane"]],
                to_cluster=self.membership[c["to_lane"]],
            )
            for c in t.connections
            if self.membership[c["from_lane"]] != self.membership[c["to_lane"]]
        ]
        # Station membership is a service relation, NOT primary lane ownership.
        self.station_lanes = defaultdict(lambda: defaultdict(set))
        self.station_links = defaultdict(Counter)
        for sid, d in t.devices.items():
            if d["subtype"] == "EDGE_STATION":
                self.station_lanes[sid]
                self.station_links[sid]
        for r in t.links:
            sid = t.station_of.get(r["resource_id"])
            lid = r["lane_id"]
            cid = self.membership[lid]
            if sid is not None:
                self.station_lanes[sid][cid].add(lid)
                self.station_links[sid][cid] += 1
        self.station_mapping = [
            dict(
                station_id=s,
                cluster_id=c,
                service_lane_count=len(ls),
                relation_count=self.station_links[s][c],
            )
            for s, cs in sorted(self.station_lanes.items())
            for c, ls in sorted(cs.items())
        ]
        self.cluster_hash = digest(
            dict(
                topology_hash=self.topology_hash,
                budget=self.budget,
                method=self.method,
                membership=sorted(self.membership.items()),
                boundaries=list(self.boundaries.values()),
                station_mapping=self.station_mapping,
            )
        )
        self.nominal_by_cluster = defaultdict(float)
        for lid, spans in t.nominal.items():
            self.nominal_by_cluster[self.membership[lid]] += length(spans)

    def stats(self):
        sizes = [
            x["eligible_lane_count"] for x in self.clusters.values() if not x["residual_component"]
        ]
        n = len(self.physical)
        return dict(
            method=self.method,
            clusters=len(self.clusters),
            primary_clusters=sum(not c["residual_component"] for c in self.clusters.values()),
            residual_clusters=sum(c["residual_component"] for c in self.clusters.values()),
            components=self.component_count,
            lanes=len(self.membership),
            physical_transitions=n,
            boundaries=len(self.boundaries),
            directed_adjacencies=len(self.adjacency),
            logical_crossing_connections=len(self.logical_movements),
            station_cluster_relations=len(self.station_mapping),
            boundary_fraction=len(self.boundaries) / n if n else None,
            primary_eligible_min=min(sizes),
            primary_eligible_max=max(sizes),
            cluster_hash=self.cluster_hash,
            topology_hash=self.topology_hash,
        )

    def project(self, p):
        need(
            p["source"] == "P_SIM"
            and p["topology_hash"] == self.topology_hash
            and all(p["identity"][k] == v for k, v in self.identity.items()),
            "cluster projection identity",
        )
        avail = Counter()
        selected = Counter()
        qualities = defaultdict(Counter)
        notice = Counter()
        observed = Counter()
        for lid, r in p["lanes"].items():
            cid = self.membership[lid]
            if not self.t.lanes[lid]["eligible"]:
                continue
            avail[cid] += r["available_union_m"]
            selected[cid] += r["selected_union_m"]
            qualities[cid][r["quality"]] += 1
            if r["count_visible"] is not None:
                observed[cid] += 1
            if r["road_status"] in ("RESTRICTED_SPEED", "CLOSED_MODELED_CLASSES"):
                notice[cid] += 1
        rows = []
        for cid, c in sorted(self.clusters.items()):
            n = c["eligible_lane_count"]
            qs = dict(qualities[cid])
            qs["UNKNOWN"] = qs.get("UNKNOWN", 0) + n - sum(qs.values())
            a = avail[cid]
            den = c["eligible_m"]
            nom = self.nominal_by_cluster[cid]
            rows.append(
                dict(
                    **c,
                    nominal_m=nom,
                    available_m=a,
                    selected_m=selected[cid],
                    unknown_eligible_m=max(0.0, den - a),
                    missing_nominal_m=max(0.0, nom - a),
                    available_fraction=a / den if den else None,
                    observed_lane_count=observed[cid],
                    quality_counts=qs,
                    restricted_lane_count=notice[cid],
                    inbound_count=len(self.by_cluster[cid]["inbound"]),
                    outbound_count=len(self.by_cluster[cid]["outbound"]),
                    quality=("STALE" if qs.get("STALE", 0) else "UNKNOWN")
                    if not observed[cid]
                    else "PARTIAL"
                    if observed[cid] < n or qs.get("PARTIAL", 0) or a + 1e-6 < den
                    else "ESTIMATED"
                    if qs.get("ESTIMATED", 0)
                    else "OBSERVED",
                )
            )
        need(
            abs(sum(r["available_m"] for r in rows) - p["coverage"]["available_m"]) < 1e-5,
            "cluster coverage conservation",
        )
        # Scoped messages exchange the endpoint lane state, NOT actual movement flow.
        lane_cache = {}

        def endpoint(lid):
            if lid not in lane_cache:
                r = self.t.lane_state(p, lid)
                lane_cache[lid] = dict(
                    lane_id=lid,
                    quality=r["quality"],
                    sample_tick=r["sample_tick"],
                    age_sim_ms=r["age_sim_ms"],
                    count_visible=r["count_visible"],
                    queue_visible_m=r["queue_visible_m"],
                    queue_censored=r["queue_censored"],
                    available_m=r["available_union_m"],
                    selected_m=r["selected_union_m"],
                    remaining_storage_proxy=r["remaining_storage_proxy"],
                    receiving_flow_vph=None,
                    road_status=r["road_status"],
                    line_measurements=[
                        {
                            k: x.get(k)
                            for k in (
                                "start_m",
                                "end_m",
                                "crossing_line_m",
                                "flow_vph",
                                "crossing_count",
                                "window_start_sim_ms",
                                "window_end_sim_ms",
                                "quality",
                            )
                        }
                        for x in r["selected"]
                    ],
                )
            return lane_cache[lid]

        exchange = BoundaryExchange(self, p["identity"], p["tick"])
        for bid, b in self.boundaries.items():
            for direction in ("outbound", "inbound"):
                outgoing = direction == "outbound"
                sender = b["from_cluster"] if outgoing else b["to_cluster"]
                receiver = b["to_cluster"] if outgoing else b["from_cluster"]
                lid = (
                    b["upstream_observation_lane"] if outgoing else b["downstream_observation_lane"]
                )
                exchange.accept(
                    dict(
                        identity=dict(p["identity"]),
                        cluster_hash=self.cluster_hash,
                        tick=p["tick"],
                        boundary_id=bid,
                        direction=direction,
                        sender_cluster=sender,
                        receiver_cluster=receiver,
                        source="P_SIM_BOUNDARY_ENDPOINT",
                        endpoint=endpoint(lid),
                        movement_flow_vph=None,
                    )
                )
        return dict(
            identity=dict(p["identity"]),
            tick=p["tick"],
            status=p["status"],
            source="P_SIM",
            topology_hash=self.topology_hash,
            cluster_hash=self.cluster_hash,
            clusters=rows,
            exchange=exchange,
            coverage=dict(p["coverage"]),
        )

    def station_view(self, projection, local, sid, cid):
        need(sid in self.station_lanes and cid in self.station_lanes[sid], "station cluster scope")
        need(
            local["identity"] == projection["identity"]
            and local["tick"] == projection["tick"]
            and local["status"] == projection["status"],
            "station projection clock",
        )
        need(
            [x["station_id"] for x in local["stations"]] == [sid]
            and all(
                self.t.station_of.get(x["device_id"]) == sid
                for r in local["lanes"].values()
                for x in r["selected"]
            ),
            "foreign station observation",
        )
        # Only own locally fused measurement data; other cluster data solely via declared boundary messages.
        ls = self.station_lanes[sid][cid]
        rows = []
        for lid in sorted(ls):
            r = local["lanes"].get(lid)
            rows.append(
                dict(
                    lane_id=lid,
                    quality=r["quality"] if r else "UNKNOWN",
                    count_visible=r["count_visible"] if r else None,
                    available_m=r["available_union_m"] if r else 0.0,
                    selected_m=r["selected_union_m"] if r else 0.0,
                    sample_tick=r.get("sample_tick") if r else None,
                    mean_speed_mps=r["mean_speed_mps"] if r else None,
                    queue_visible_m=r["queue_visible_m"] if r else None,
                    queue_censored=r["queue_censored"] if r else True,
                )
            )
        return rows


class BoundaryExchange:
    """Bounded single projection mailbox: exactly two endpoint messages per declared directed cut.
    No client writes. Identity/tick/sender/receiver/lane and payload allowlist validated on ingest.
    """

    ENDPOINT = {
        "lane_id",
        "quality",
        "sample_tick",
        "age_sim_ms",
        "count_visible",
        "queue_visible_m",
        "queue_censored",
        "available_m",
        "selected_m",
        "remaining_storage_proxy",
        "receiving_flow_vph",
        "road_status",
        "line_measurements",
    }
    LINE = {
        "start_m",
        "end_m",
        "crossing_line_m",
        "flow_vph",
        "crossing_count",
        "window_start_sim_ms",
        "window_end_sim_ms",
        "quality",
    }
    FIELDS = {
        "identity",
        "cluster_hash",
        "tick",
        "boundary_id",
        "direction",
        "sender_cluster",
        "receiver_cluster",
        "source",
        "endpoint",
        "movement_flow_vph",
    }

    def __init__(self, c, identity, tick):
        self.c = c
        self.identity = dict(identity)
        self.tick = tick
        self.messages = {}

    def accept(self, m):
        need(
            isinstance(m, dict)
            and set(m) == self.FIELDS
            and m["identity"] == self.identity
            and m["cluster_hash"] == self.c.cluster_hash
            and m["tick"] == self.tick
            and m["source"] == "P_SIM_BOUNDARY_ENDPOINT"
            and m["movement_flow_vph"] is None,
            "boundary envelope",
        )
        b = self.c.boundaries.get(m["boundary_id"])
        d = m["direction"]
        need(b is not None and d in ("outbound", "inbound"), "unknown boundary/direction")
        out = d == "outbound"
        need(
            m["sender_cluster"] == b["from_cluster" if out else "to_cluster"]
            and m["receiver_cluster"] == b["to_cluster" if out else "from_cluster"],
            "boundary scope",
        )
        e = m["endpoint"]
        need(
            isinstance(e, dict)
            and set(e) == self.ENDPOINT
            and e["lane_id"]
            == b["upstream_observation_lane" if out else "downstream_observation_lane"],
            "endpoint scope",
        )
        need(self.c.membership[e["lane_id"]] == m["sender_cluster"], "endpoint ownership")
        need(
            e["quality"] in ("OBSERVED", "ESTIMATED", "PARTIAL", "STALE", "UNKNOWN")
            and e["receiving_flow_vph"] is None
            and isinstance(e["line_measurements"], list)
            and all(isinstance(x, dict) and set(x) == self.LINE for x in e["line_measurements"]),
            "endpoint fields",
        )
        nonnegative = lambda v: type(v) in (int, float) and isfinite(v) and v >= 0
        nat = lambda v: type(v) is int and v >= 0
        need(
            all(nonnegative(e[k]) for k in ("available_m", "selected_m"))
            and e["selected_m"] <= e["available_m"] + 1e-6
            and type(e["queue_censored"]) is bool,
            "endpoint coverage",
        )
        need(
            all(
                e[k] is None or nat(e[k])
                for k in ("count_visible", "remaining_storage_proxy", "age_sim_ms")
            )
            and (e["queue_visible_m"] is None or nonnegative(e["queue_visible_m"])),
            "endpoint metric type",
        )
        need(
            e["road_status"]
            in ("UNKNOWN", "RESTRICTED_SPEED", "CLOSED_MODELED_CLASSES", "BASELINE_RESTORED"),
            "endpoint road state",
        )
        for x in e["line_measurements"]:
            need(
                nonnegative(x["start_m"])
                and nonnegative(x["end_m"])
                and x["start_m"] < x["end_m"]
                and (
                    x["crossing_line_m"] is None
                    or nonnegative(x["crossing_line_m"])
                    and x["start_m"] < x["crossing_line_m"] < x["end_m"]
                ),
                "line geometry",
            )
            need(
                x["quality"] in ("OBSERVED", "ESTIMATED", "PARTIAL")
                and nat(x["window_start_sim_ms"])
                and nat(x["window_end_sim_ms"])
                and x["window_start_sim_ms"] < x["window_end_sim_ms"] <= self.tick * 100,
                "line time",
            )
            need(
                (x["flow_vph"] is None and x["crossing_count"] is None)
                or (
                    nonnegative(x["flow_vph"])
                    and nat(x["crossing_count"])
                    and x["crossing_line_m"] is not None
                ),
                "line metric",
            )
        if e["quality"] in ("STALE", "UNKNOWN"):
            need(
                e["count_visible"] is None
                and e["remaining_storage_proxy"] is None
                and not e["line_measurements"],
                "unknown cannot be measured zero",
            )
        need(
            e["sample_tick"] is None
            or type(e["sample_tick"]) is int
            and 0 <= e["sample_tick"] <= self.tick,
            "future sample",
        )
        key = (m["boundary_id"], d)
        need(key not in self.messages, "duplicate boundary message")
        self.messages[key] = dict(
            m,
            identity=dict(m["identity"]),
            endpoint=dict(e, line_measurements=[dict(x) for x in e["line_measurements"]]),
        )

    def received(self, cid):
        need(cid in self.c.clusters, "unknown cluster")
        return [
            self.messages[k]
            for k in sorted(self.messages)
            if self.messages[k]["receiver_cluster"] == cid
        ]
