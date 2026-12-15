"""Reconstruct same-height junctions from native carriageway mouths and movements."""
from collections import Counter, defaultdict, deque

import numpy as np
from shapely import union_all
from shapely.geometry import LineString, Point, Polygon


def flat_components(clusters, by_edge, normal_domains, lane_points, is_flat):
    """Join source junctions across short physical links, within one level."""
    levels = {}
    owners = defaultdict(dict)
    for ident, cluster in clusters.items():
        z = np.asarray(list(cluster['ports'].values()))[:, 2]
        if np.ptp(z) >= 1e-7:
            continue
        levels[ident] = float(z[0])
        for lane_end in cluster['ports']:
            lane_id, incoming = lane_end
            edge = lane_id.rsplit('_', 1)[0]
            if edge in normal_domains:
                owners[edge][incoming] = ident

    neighbors = defaultdict(list)
    short_edges = set()
    for edge, ends in owners.items():
        if len(ends) != 2:
            continue
        a, b = ends[False], ends[True]
        lanes = by_edge[edge]
        if levels[a] != levels[b] or not is_flat(lanes):
            continue
        if abs(lanes[0]['shape_xyz_m'][0][2] - levels[a]) > 1e-7:
            continue
        length = max(np.linalg.norm(np.diff(lane_points(lane)[:, :2], axis=0), axis=1).sum() for lane in lanes)
        lane_width = max(float(lane['width_m']) for lane in lanes)
        if length <= lane_width:
            neighbors[a].append(b)
            neighbors[b].append(a)
            short_edges.add(edge)

    visited = set()
    for ident, level in levels.items():
        if ident in visited:
            continue
        visited.add(ident)
        pending = [ident]
        component = []
        while pending:
            node = pending.pop()
            component.append(node)
            for neighbor in neighbors[node]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    pending.append(neighbor)
        edges = set().union(*(clusters[node]['edges'] for node in component))
        yield component, level, edges & short_edges, edges - short_edges


def mouth(lanes, incoming, lane_points):
    """Measure both road boundaries and heading over a lane-width approach."""
    samples = []
    tangents = []
    for lane in lanes:
        xy = lane_points(lane)[:, :2]
        if incoming:
            xy = xy[::-1]
        if len(xy) < 2:
            return None
        line = LineString(xy)
        sample = np.asarray(line.interpolate(float(lane['width_m'])).coords[0])
        tangent = sample - xy[0]
        length = np.linalg.norm(tangent)
        if length < 1e-8:
            return None
        tangents.append(tangent / length)
        samples.append((xy[0], float(lane['width_m']) / 2))

    direction = np.mean(tangents, axis=0)
    length = np.linalg.norm(direction)
    if length < 1e-8:
        return None
    direction /= -length if incoming else length
    lateral = np.array([-direction[1], direction[0]])
    origin = np.mean([xy for xy, _ in samples], axis=0)
    right = min((xy-origin) @ lateral - half for xy, half in samples)
    left = max((xy-origin) @ lateral + half for xy, half in samples)
    return origin + (left+right)/2 * lateral, direction, (left-right)/2


def through_ribbon(start, end, single_continuation=False):
    """Hermite alignment with width easing and tangency at both mouths."""
    a, ta, wa = start
    b, tb, wb = end
    delta = b - a
    length = np.linalg.norm(delta)
    if length <= 1e-8 or ta @ tb < .70:
        return None
    if min(ta @ delta, tb @ delta) < .65 * length:
        return None
    # Strong lateral shifts belong to the movement envelope, such as ramps
    # between separate carriageways, rather than a full-width through road.
    lateral_shift = max(abs(ta[0]*delta[1] - ta[1]*delta[0]), abs(tb[0]*delta[1] - tb[1]*delta[0]))
    lateral_room = min(wa, wb) + .30*length
    if single_continuation:
        # A tapered shoulder can follow a single curved continuation. The
        # wider mouth shifts the cross-section center away from the path of
        # the surviving lane, so its chord has extra lateral displacement.
        lateral_room += abs(wa-wb)
    if lateral_shift > lateral_room:
        return None
    t = np.linspace(0., 1., max(3, int(np.ceil(length)) + 1))[:, None]
    blend = t*t*(3-2*t)
    axis = a + blend*delta + length*t*(1-t)*((1-t)*ta-t*tb)
    tangents = 6*t*(1-t)*delta + length*((1-4*t+3*t*t)*ta+(3*t*t-2*t)*tb)
    normals = np.column_stack((-tangents[:, 1], tangents[:, 0]))
    speed = np.linalg.norm(normals, axis=1)
    if np.any(speed < 1e-8):
        return None
    offset = normals / speed[:, None] * (wa + blend*(wb-wa))
    # Extend by a few mm at the mouths to overlap the approach partition.
    axis[0] -= .004*ta
    axis[-1] += .004*tb
    ribbon = Polygon(np.r_[axis+offset, (axis-offset)[::-1]])
    if ribbon.is_valid and ribbon.area > 0:
        return ribbon
    return None


def through_routes(incoming, outgoing, short, links):
    """Walk only declared lane movements across the links within this component."""
    for start, lanes in incoming.items():
        visited = set(lanes)
        pending = deque(lanes)
        reached = set()
        while pending:
            for nxt in links.get(pending.popleft(), ()):
                if nxt in visited:
                    continue
                visited.add(nxt)
                edge = nxt[0]
                if edge in short:
                    pending.append(nxt)
                elif edge != start and edge in outgoing:
                    reached.add(edge)
        for end in sorted(reached):
            yield start, end


def reconstruct_junctions(geo, clusters, by_edge, normal_domains, lane_points, is_flat, envelope):
    links = defaultdict(list)
    for connection in geo['connections']:
        if not connection['from'].startswith(':'):
            links[(connection['from'], str(connection['fromLane']))].append(
                (connection['to'], str(connection['toLane'])))

    for nodes, level, short, approaches in flat_components(clusters, by_edge, normal_domains, lane_points, is_flat):
        movements = {lid: lane for ident in nodes for lid, lane in clusters[ident]['lanes'].items()}
        if not movements and not short:
            continue
        links_lanes = [lane for edge in sorted(short) for lane in by_edge[edge]]
        constrained_lanes = list(movements.values()) + links_lanes
        core = union_all([envelope(lane) for lane in constrained_lanes])
        if core.is_empty:
            continue
        width = float(np.median([lane['width_m'] for lane in constrained_lanes]))
        ends = {False: defaultdict(set), True: defaultdict(set)}
        for ident in nodes:
            for lid, incoming in clusters[ident]['ports']:
                edge, index = lid.rsplit('_', 1)
                if edge in approaches and is_flat(by_edge[edge]) and abs(by_edge[edge][0]['shape_xyz_m'][0][2] - level) < 1e-7:
                    ends[incoming][edge].add((edge, index))

        mouths = {flag: {edge: mouth(by_edge[edge], flag, lane_points) for edge in rows} for flag, rows in ends.items()}
        ribbons = []
        routes = list(through_routes(ends[True], ends[False], short, links))
        departures = Counter(a for a, _ in routes)
        arrivals = Counter(b for _, b in routes)
        for a, b in routes:
            start, end = mouths[True][a], mouths[False][b]
            if start is not None and end is not None:
                unique = departures[a] == 1 if start[2] > end[2] else arrivals[b] == 1
                ribbon = through_ribbon(start, end, unique)
                if ribbon is not None:
                    ribbons.append(ribbon)

        # Fair the boundary of the combined movement domain and both approach
        # shoulders. Local corner fills cannot extend down neighboring roads.
        influence = core.buffer(width, quad_segs=4)
        shoulders = [normal_domains[edge].intersection(influence) for edge in sorted(set(ends[True]) | set(ends[False]))]
        combined = union_all([core, *ribbons, *shoulders])
        radius = width * .48
        closed = combined.buffer(radius, quad_segs=6).buffer(-radius, quad_segs=6)
        domain = union_all([core, *ribbons, closed.intersection(influence)])
        yield nodes, level, short, domain, set(movements)
