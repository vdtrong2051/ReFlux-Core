"""Directed coordination network with reversible native edge and OD mapping."""
from collections import defaultdict, deque


PRIMARY = {'motorway', 'trunk', 'primary'}
COLLECTOR = {'secondary', 'tertiary', 'unclassified', 'motorway_link',
             'trunk_link', 'primary_link', 'secondary_link', 'tertiary_link'}
LOCAL = {'residential', 'living_street', 'service', 'track', 'road'}


def road_level(tags):
    highway = tags.get('highway')
    if highway in PRIMARY:
        return 1
    if highway in COLLECTOR:
        return 2
    return 4 if highway in LOCAL else 3


def terminal_components(endpoints, candidates):
    """Group local branches through their interior nodes, stopping at the backbone."""
    anchors = {node for edge, nodes in endpoints.items() if edge not in candidates for node in nodes}
    incident = defaultdict(set)
    for edge in candidates:
        for node in endpoints[edge]:
            if node not in anchors:
                incident[node].add(edge)
    remaining = set(candidates)
    for seed in sorted(candidates):
        if seed not in remaining:
            continue
        remaining.remove(seed)
        component = {seed}
        queue = [seed]
        interior = set()
        while queue:
            for node in endpoints[queue.pop()]:
                if node in anchors or node in interior:
                    continue
                interior.add(node)
                new = incident[node] & remaining
                remaining.difference_update(new)
                component.update(new)
                queue.extend(new)
        boundary = {n for e in component for n in endpoints[e] if n in anchors}
        if len(boundary) == 1:
            yield component, next(iter(boundary))


def return_moves_preserved(component, graph, reverse, policy_edges):
    """Prove every through trip can bypass this branch using an existing turn.

    Routes that use a boundary edge in a history restriction require the
    original history, so retain the branch whenever it could serve as a return.
    """
    entry = defaultdict(set)
    for edge in component:
        for previous in reverse.get(edge, ()):
            if previous not in component:
                entry[previous].add(edge)
    for previous, first in entry.items():
        visited = set(first)
        queue = list(first)
        while queue:
            for following in graph[queue.pop()]:
                if following not in component:
                    if following not in graph[previous] or {previous, following} & policy_edges:
                        return False
                elif following not in visited:
                    visited.add(following)
                    queue.append(following)
    return True


def reduce_network(endpoints, levels, graphs, protected, policy):
    """Prune proven terminal branches and keep original IDs and movements."""
    candidates = {edge for edge in endpoints if levels[edge] == 4 and edge not in protected}
    policy_edges = {e for r in policy['rules']
                    for group in (r['from_edges'], *r['via_edge_groups'], r['to_edges']) for e in group}
    candidates.difference_update(policy_edges)
    reverse = {cls: defaultdict(set) for cls in graphs}
    for cls, graph in graphs.items():
        for edge, outgoing in graph.items():
            for following in outgoing:
                reverse[cls][following].add(edge)
    removed = {}
    for component, anchor in terminal_components(endpoints, candidates):
        if all(return_moves_preserved(component, graph, reverse[cls], policy_edges)
               for cls, graph in graphs.items()):
            removed.update(dict.fromkeys(component, anchor))
    reduced = {cls: {e: sorted(set(outgoing)-removed.keys()) for e, outgoing in graph.items() if e not in removed}
               for cls, graph in graphs.items()}
    final_levels = {e: (3 if level == 4 and e not in removed else level) for e, level in levels.items()}
    return final_levels, reduced, removed


def route(graph, policy, vehicle_class, origin, destination, forbidden=()):
    """Find a minimum-edge route including via-way restriction history."""
    closed = set(forbidden)
    if origin not in graph or destination not in graph or {origin,destination} & closed:
        return None
    rules = [(set(r['from_edges']), tuple(map(set,r['via_edge_groups'])), set(r['to_edges']))
             for r in policy['rules'] if vehicle_class in r['classes']]
    initial = defaultdict(set)
    for i, (starts, _, _) in enumerate(rules):
        for edge in starts:
            initial[edge].add((i, 0))

    start = (origin, frozenset(initial.get(origin, ())))
    queue = deque([start])
    previous = {start: None}
    while queue:
        current = queue.popleft()
        edge, history = current
        if edge == destination:
            path = []
            while current is not None:
                path.append(current[0])
                current = previous[current]
            return path[::-1]
        for following in sorted(graph[edge]):
            if following in closed:
                continue
            active = set(initial.get(following, ()))
            for i, progress in history:
                _, via, ends = rules[i]
                if progress == len(via) and following in ends:
                    break
                if progress and following in via[progress-1]:
                    active.add((i, progress))
                if progress < len(via) and following in via[progress]:
                    active.add((i, progress+1))
            else:
                state = (following, frozenset(active))
                if state not in previous:
                    previous[state] = current
                    queue.append(state)
    return None


def project_route(path, retained):
    """Split an admitted native route into ordered backbone and local spans.

    Replaying the concatenated spans preserves exact OD, edge order and demand.
    Local spans are routed using native access, not a nearest-node substitute.
    """
    spans = []
    for edge in path:
        scope = 'coordination' if edge in retained else 'local'
        if not spans or spans[-1]['scope'] != scope:
            spans.append({'scope': scope, 'edges': []})
        spans[-1]['edges'].append(edge)
    return spans
