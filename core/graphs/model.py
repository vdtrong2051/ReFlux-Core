"""Map-bound traffic/infrastructure topology and operational projection.
Never accepts native vehicle frames. Static canonical geometry is not traffic truth.
"""

from collections import defaultdict
from itertools import combinations
from math import floor, isfinite
from core.infrastructure.catalog import CAPS, UAV, digest, need, map_identity
from core.perception.station import length, union_by_lane, IDENTITY_KEYS
from core.perception.coverage import EPS

LIVE = {"RUNNING", "PAUSED"}


def notice_shape(v):
    need(
        isinstance(v, dict)
        and set(v) == {"source", "case", "phase"}
        and v["source"] == "MODELED_SCENARIO_NOTICE"
        and v["case"] in ("urban", "construction", "diff", "flood", "highway", "demo")
        and v["phase"] in ("ACTIVE", "RESTORED"),
        "invalid scenario notice",
    )
    return v


class GraphTopology:
    """Construct once per map/config, retain exact IDs and explicit native connection triples."""

    def __init__(self, n, layout, plans=None, permissions=None):
        self.identity = {
            k: layout.identity[k] for k in IDENTITY_KEYS if k not in ("session_id", "run_id")
        }
        mi = map_identity(n)
        need(
            all(
                mi[k] == self.identity[k]
                for k in ("map_id", "map_revision", "map_hash", "geometry_hash")
            ),
            "graph map identity",
        )
        m = n.map
        self.network_sha256 = mi["network_sha256"]
        self.lanes = {}
        self.junctions = []
        self.roads = []
        self.connections = []
        for j in m.junctions:
            self.junctions.append(dict(junction_id=j.junction_id, position_xyz_m=list(j.position)))
        for r in m.roads:
            self.roads.append(
                dict(
                    road_id=r.road_id,
                    from_junction=r.from_junction,
                    to_junction=r.to_junction,
                    internal=r.internal,
                )
            )
        for l in m.lanes:
            self.lanes[l.lane_id] = dict(
                lane_id=l.lane_id,
                road_id=l.road_id,
                internal=m.road_index[l.road_id].internal,
                length_m=l.geometry.stations()[-1],
                sumo_length_m=l.sumo_length_m,
                width_m=l.width_m,
                speed_limit_mps=l.speed_limit_mps,
                eligible=l.lane_id in layout.lane_lengths,
            )
        if permissions is not None:
            need(set(permissions) == set(self.lanes), "native permission inventory")
        for lid, l in self.lanes.items():
            l["native_permissions"] = (permissions or {}).get(lid)
        self.successors = defaultdict(set)
        for c in m.connections:
            need(
                c.from_lane in self.lanes
                and c.to_lane in self.lanes
                and (c.via_lane is None or c.via_lane in self.lanes),
                "invalid canonical connection",
            )
            self.connections.append(
                dict(from_lane=c.from_lane, to_lane=c.to_lane, via_lane=c.via_lane)
            )
            self.successors[c.from_lane].add(c.via_lane or c.to_lane)
        self.devices = {k: dict(v) for k, v in sorted(layout.devices.items())}
        self.coverage = layout.coverage
        self.lane_lengths = layout.lane_lengths
        self.cameras = layout.cameras
        self.infrastructure_edges = []
        self.children = defaultdict(set)
        self.links = []
        for did, d in self.devices.items():
            p = d["parent_id"]
            k = d["subtype"]
            need(k in CAPS, "unknown subtype")
            if p is not None:
                need(p in self.devices and p != did, "invalid parent")
                self.children[p].add(did)
                self.infrastructure_edges.extend(
                    [
                        dict(source_id=p, target_id=did, relation="MANAGES"),
                        dict(source_id=did, target_id=p, relation="REPORTS_TO"),
                        dict(source_id=did, target_id=p, relation="DEPENDS_ON"),
                    ]
                )
                if k in UAV:
                    self.infrastructure_edges.append(
                        dict(source_id=p, target_id=did, relation="HOSTS_OR_COMMANDS")
                    )
            if not d["config_enabled"]:
                continue
            if did in self.coverage:
                for lid, spans in sorted(self.coverage[did].items()):
                    for a, b in spans:
                        self.add_link(did, "OBSERVE", lid, a, b, "B2_GEOMETRIC_FOV")
            elif k not in UAV:
                for cap in CAPS[k]:
                    for r in d.get("lane_segment_refs", []):
                        self.add_link(
                            did, cap, r["lane_id"], r["start_m"], r["end_m"], "B1_DECLARED_SERVICE"
                        )
        self.station_of = {}
        for did in self.devices:
            seen = set()
            p = did
            while p is not None:
                need(p not in seen, "infrastructure dependency cycle")
                seen.add(p)
                if self.devices[p]["subtype"] == "EDGE_STATION":
                    self.station_of[did] = p
                    break
                p = self.devices[p]["parent_id"]
        # Overlap is an observation relation, never inferred traffic connectivity.
        for a, b in combinations(sorted(self.cameras), 2):
            shared = set(self.coverage[a]) & set(self.coverage[b])
            overlap = sum(
                max(0.0, min(y, v) - max(x, u))
                for lid in shared
                for x, y in self.coverage[a][lid]
                for u, v in self.coverage[b][lid]
            )
            if overlap > EPS:
                self.infrastructure_edges.append(
                    dict(source_id=a, target_id=b, relation="OVERLAPS", overlap_m=overlap)
                )
        self.links.sort(
            key=lambda x: (
                x["resource_id"],
                x["lane_id"],
                x["capability"],
                x["start_m"],
                x["end_m"],
            )
        )
        self.by_lane = defaultdict(list)
        for r in self.links:
            self.by_lane[r["lane_id"]].append(r)
        self.plans = {}
        for case, p in (plans or {}).items():
            need(
                p["map_id"] == self.identity["map_id"]
                and p["network_sha256"] == self.network_sha256
                and p["case"] == case,
                "scenario plan map binding",
            )
            need(
                all(
                    a["lane_id"] in self.lanes
                    and not self.lanes[a["lane_id"]]["internal"]
                    and a["kind"] in ("class_close", "speed_cap")
                    for a in p["actions"]
                ),
                "scenario plan actions",
            )
            self.plans[case] = p
        self.nominal = union_by_lane(self.coverage)
        self.nominal_m = sum(length(v) for v in self.nominal.values())
        self.eligible_m = sum(self.lane_lengths.values())
        self.topology_hash = digest(
            dict(
                identity=self.identity,
                junctions=self.junctions,
                roads=self.roads,
                lanes=list(self.lanes.values()),
                connections=self.connections,
                devices=list(self.devices.values()),
                infrastructure_edges=self.infrastructure_edges,
                links=self.links,
            )
        )

    def add_link(self, did, cap, lid, a, b, source):
        need(
            lid in self.lanes and 0 <= a < b <= self.lanes[lid]["length_m"] + 1e-6,
            "invalid graph service span",
        )
        self.links.append(
            dict(resource_id=did, capability=cap, lane_id=lid, start_m=a, end_m=b, source=source)
        )

    def road_notice(self, p):
        v = p.get("road_notice")
        if v is None or p["status"] not in LIVE:
            return {}
        notice_shape(v)
        plan = self.plans.get(v["case"])
        need(plan is not None, "notice not in local plan allowlist")
        tick = p["tick"]
        need(type(tick) is int and tick >= 0, "notice tick")
        ms = tick * 100
        # Native event scheduler checks readback before announcing. Plan defines the scope,
        # not a hidden SUMO lane/vehicle read. Active may arrive slightly after start.
        need(
            ms >= plan["start_s"] * 1000
            and (
                ms >= plan["end_s"] * 1000
                if v["phase"] == "RESTORED"
                else ms <= plan["end_s"] * 1000 + 100
            ),
            "notice outside planned time",
        )
        out = {}
        for a in plan["actions"]:
            state = (
                "BASELINE_RESTORED"
                if v["phase"] == "RESTORED"
                else "CLOSED_MODELED_CLASSES"
                if a["kind"] == "class_close"
                else "RESTRICTED_SPEED"
            )
            out[a["lane_id"]] = dict(
                road_status=state,
                notice_source=v["source"],
                notice_case=v["case"],
                restricted_classes=a.get("classes", []) if v["phase"] == "ACTIVE" else [],
                declared_speed_cap_mps=a.get("speed_mps") if v["phase"] == "ACTIVE" else None,
            )
        return out

    def criticality(self, active, pairs=False):
        """Sweep atomic intervals once. Exclusive camera/station losses and optional camera pairs.
        No vehicle data, no repeated simulations, no independence assumption."""
        active = set(active)
        need(active <= set(self.cameras), "unknown active camera")
        by = defaultdict(list)
        for cid in active:
            for lid, spans in self.coverage[cid].items():
                for a, b in spans:
                    by[lid].append((a, b, cid))
        single = defaultdict(float)
        station = defaultdict(float)
        pair = defaultdict(float)
        base = 0.0
        overlap = 0.0
        for spans in by.values():
            events = sorted({x for a, b, c in spans for x in (a, b)})
            for a, b in zip(events, events[1:]):
                owners = {c for x, y, c in spans if x <= a and b <= y}
                if not owners:
                    continue
                w = b - a
                base += w
                if len(owners) > 1:
                    overlap += w
                if len(owners) == 1:
                    single[next(iter(owners))] += w
                stations = {self.station_of[c] for c in owners}
                if len(stations) == 1:
                    station[next(iter(stations))] += w
                if pairs and len(owners) == 2:
                    pair[tuple(sorted(owners))] += w
        rows = []

        def add(ids, loss, kind):
            rows.append(
                dict(
                    resource_ids=list(ids),
                    kind=kind,
                    baseline_m=base,
                    lost_m=loss,
                    remaining_m=max(0.0, base - loss),
                    criticality=loss / base if base else None,
                )
            )

        for c in sorted(self.cameras):
            add([c], single[c], "CAMERA")
        for s in sorted(k for k, d in self.devices.items() if d["subtype"] == "EDGE_STATION"):
            add([s], station[s], "STATION")
        if pairs:
            for a, b in combinations(sorted(self.cameras), 2):
                add([a, b], single[a] + single[b] + pair[a, b], "CAMERA_PAIR")
        return dict(baseline_m=base, overlap_m=overlap, rows=rows)

    def project(self, p):
        need(
            p["source"] == "P_SIM"
            and p["identity"] is not None
            and set(p["identity"]) == set(IDENTITY_KEYS)
            and all(p["identity"][k] == v for k, v in self.identity.items()),
            "projection identity/source",
        )
        live = p["status"] in LIVE
        state = {r["device_id"]: r for r in p["devices"]}
        need(
            len(state) == len(p["devices"]) and set(state) == set(self.devices),
            "device projection scope",
        )
        active = {
            cid for cid in self.cameras if live and "OBSERVE" in state[cid]["active_capabilities"]
        }
        avail = union_by_lane({k: self.coverage[k] for k in active})
        n = sum(length(v) for v in avail.values())
        need(abs(n - p["coverage"]["available_union_m"]) < 1e-5, "C / graph coverage disagreement")
        notices = self.road_notice(p)
        sparse = {}
        for lid in sorted(set(self.nominal) | set(notices)):
            r = p["lanes"].get(lid)
            a = length(avail.get(lid, ()))
            nom = length(self.nominal.get(lid, ()))
            q = "UNKNOWN" if not r else r["quality"]
            if a <= EPS:
                q = (
                    "STALE"
                    if p["status"] == "STALE"
                    or any(
                        state[x["resource_id"]].get("observation_state") == "STALE"
                        for x in self.by_lane[lid]
                        if x["capability"] == "OBSERVE"
                    )
                    else "UNKNOWN"
                )
            observed = q in ("OBSERVED", "PARTIAL", "ESTIMATED") and r is not None and a > EPS
            selected = r["selected_union_m"] if observed else 0.0
            cnt = r["count_visible"] if observed else None
            full = (
                observed
                and q == "OBSERVED"
                and selected + EPS >= self.lanes[lid]["length_m"]
                and cnt is not None
            )
            slots = (
                floor(self.lanes[lid]["length_m"] / 7.0) if self.lanes[lid]["eligible"] else None
            )
            sparse[lid] = dict(
                quality=q,
                count_visible=cnt,
                density_visible_veh_per_km=1000 * cnt / selected
                if cnt is not None and selected > EPS
                else None,
                mean_speed_mps=r["mean_speed_mps"] if observed else None,
                queue_visible_m=r["queue_visible_m"] if observed else None,
                queue_censored=r["queue_censored"] if observed else True,
                nominal_union_m=nom,
                available_union_m=a,
                selected_union_m=selected,
                observation_fraction=a / self.lanes[lid]["length_m"]
                if self.lanes[lid]["length_m"]
                else None,
                sample_tick=r.get("sample_tick") if observed else None,
                age_sim_ms=(p["tick"] - r["sample_tick"]) * 100
                if observed and r.get("sample_tick") is not None
                else None,
                selected=r["selected"] if observed else [],
                storage_slots_proxy=slots,
                remaining_storage_proxy=max(0, slots - cnt) if full and slots is not None else None,
                receiving_flow_vph=None,
                **notices.get(
                    lid,
                    dict(
                        road_status="UNKNOWN",
                        notice_source=None,
                        notice_case=None,
                        restricted_classes=[],
                        declared_speed_cap_mps=None,
                    ),
                ),
            )
        devices = []
        for did, d in self.devices.items():
            st = state[did]
            readback = st.get("readback") if live else None
            devices.append(
                dict(
                    device_id=did,
                    subtype=d["subtype"],
                    parent_id=d["parent_id"],
                    station_id=self.station_of.get(did),
                    configured_capabilities=list(CAPS[d["subtype"]]),
                    active_capabilities=["OBSERVE"] if did in active else [],
                    deployment_state=d["deployment_state"],
                    position_xyz_m=d.get("position_xyz_m"),
                    native_tls_id=d.get("native_tls_id"),
                    config_enabled=d["config_enabled"],
                    link_state=st["link_state"],
                    hardware_state=st["hardware_state"],
                    observation_state=st["observation_state"],
                    readback=readback,
                    reason=st["reason"],
                    control_authority="NOT_EVALUATED_NO_GRANT",
                )
            )
        crit = self.criticality(active)
        return dict(
            schema_version=1,
            source="P_SIM",
            identity=dict(p["identity"]),
            status=p["status"],
            tick=p["tick"],
            topology_hash=self.topology_hash,
            coverage=dict(
                eligible_m=self.eligible_m,
                nominal_m=self.nominal_m,
                available_m=n,
                missing_nominal_m=max(0, self.nominal_m - n),
                unknown_eligible_m=max(0, self.eligible_m - n),
                available_fraction=n / self.eligible_m if self.eligible_m else None,
            ),
            lanes=sparse,
            devices=devices,
            criticality=crit,
            road_notice=p.get("road_notice") if live else None,
            scope="OBSERVED_INTERVALS_ONLY_NO_CONTROL_AUTHORITY",
        )

    def lane_state(self, projection, lid):
        need(lid in self.lanes, "unknown lane")
        l = self.lanes[lid]
        state = projection["lanes"].get(lid) or dict(
            quality="UNKNOWN",
            count_visible=None,
            density_visible_veh_per_km=None,
            mean_speed_mps=None,
            queue_visible_m=None,
            queue_censored=True,
            nominal_union_m=0.0,
            available_union_m=0.0,
            selected_union_m=0.0,
            observation_fraction=0.0 if l["eligible"] else None,
            sample_tick=None,
            age_sim_ms=None,
            selected=[],
            storage_slots_proxy=floor(l["length_m"] / 7.0) if l["eligible"] else None,
            remaining_storage_proxy=None,
            receiving_flow_vph=None,
            road_status="UNKNOWN",
            notice_source=None,
            notice_case=None,
            restricted_classes=[],
            declared_speed_cap_mps=None,
        )
        return dict(**l, **state, successors=sorted(self.successors.get(lid, ())))

    def relation_rows(self, projection, lid=None):
        states = {d["device_id"]: d for d in projection["devices"]}
        for r in self.links if lid is None else self.by_lane.get(lid, ()):
            d = states[r["resource_id"]]
            yield dict(
                **r,
                nominal=True,
                available=r["capability"] in d["active_capabilities"],
                readback_known=d["readback"] is not None,
                observation_state=d["observation_state"],
                control_authority=d["control_authority"],
            )
