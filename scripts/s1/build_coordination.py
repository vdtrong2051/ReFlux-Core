"""Derive the coordination view and audit it against a verified SUMO revision."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import json
import sys
from time import perf_counter

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core.graphs.coordination import project_route, reduce_network, road_level, route
from core.simulation.native_scenario import legal_path
from maps.execution.artifacts import read, sha
from maps.execution.driver import manifest
from maps.native_compiler import native, pipeline
from maps.urban_scene.build import Reference


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


def components(graph, connection):
    ids = list(graph)
    index = {edge: i for i, edge in enumerate(ids)}
    rows, cols = [], []
    for a, targets in graph.items():
        for b in targets:
            rows.append(index[a]); cols.append(index[b])
    matrix = csr_matrix((np.ones(len(rows), dtype=bool), (rows, cols)), shape=(len(ids), len(ids)))
    count, labels = connected_components(matrix, connection=connection)
    return count, dict(zip(ids, map(int, labels)))


def audit_components(full, reduced):
    report = {}
    for cls in full:
        report[cls] = {}
        for connection in ('weak','strong'):
            before, original = components(full[cls], connection)
            after, retained = components(reduced[cls], connection)
            pairs = {(original[edge], label) for edge, label in retained.items()}
            same = len(pairs) == len({p[0] for p in pairs}) == len({p[1] for p in pairs})
            if not same:
                raise ValueError(f'{cls} {connection} component partition changed on retained edges')
            report[cls][connection] = {'full': before, 'coordination':after,
                                       'full_restricted_to_retained':len(pairs), 'same_partition':same}
    return report


def route_example(full, reduced, policy, cls, origin, destination, kind, closed=()):
    start = perf_counter()
    before = route(full[cls],policy,cls,origin,destination,closed)
    full_ms = (perf_counter()-start)*1000
    start = perf_counter()
    after = route(reduced[cls],policy,cls,origin,destination,closed)
    reduced_ms = (perf_counter()-start)*1000
    for graph,path in ((full[cls],before),(reduced[cls],after)):
        if path and (not legal_path(graph,policy,cls,path) or set(path)&set(closed)):
            raise ValueError('route audit produced an illegal movement')
    if origin in reduced[cls] and destination in reduced[cls] and bool(before)!=bool(after):
        raise ValueError(f'coordination route reachability changed: {cls} {origin} {destination}')
    return {'kind':kind,'class':cls,'origin':origin,'destination':destination,'excluded':list(closed),
            'full':before,'coordination':after,'full_ms':full_ms,'coordination_ms':reduced_ms}


def examples(full, reduced, policy, endpoints, removed, probes):
    rows = []
    for key, item in probes.items():
        cls, path = item['class'],item['edges']
        if not legal_path(full[cls],policy,cls,path):
            raise ValueError('invalid admitted demand '+key)
        row = route_example(full,reduced,policy,cls,path[0],path[-1],item.get('role','probe'))
        row.update(probe=key,native_demand=path,projection=project_route(path,reduced[cls]))
        rows.append(row)
    chosen = set()
    car = full['passenger']
    starts = defaultdict(list)
    for edge in reduced['passenger']:
        starts[endpoints[edge][0]].append(edge)
    reverse_pairs = set(endpoints.values())
    reverse = defaultdict(list)
    for a,targets in car.items():
        for b in targets:
            reverse[b].append(a)
    for edge in sorted(car):
        if edge in removed:
            for direction, others in (('local_origin',car[edge]),('local_destination',reverse[edge])):
                retained = next((b for b in sorted(others) if b in reduced['passenger']),None)
                if retained and direction not in chosen:
                    a,b = (edge,retained) if direction=='local_origin' else (retained,edge)
                    row = route_example(full,reduced,policy,'passenger',a,b,direction)
                    row['projection'] = project_route(row['full'],reduced['passenger'])
                    rows.append(row);chosen.add(direction)
            continue
        a,b = endpoints[edge]
        if 'one_way' not in chosen and (b,a) not in reverse_pairs:
            following = next((e for e in sorted(car[edge]) if e in reduced['passenger']),None)
            if following:
                rows.append(route_example(full,reduced,policy,'passenger',edge,following,'one_way'))
                chosen.add('one_way')
        if 'forbidden_turn' not in chosen:
            blocked = next((e for e in sorted(starts[b]) if e!=edge and e not in car[edge]
                            and endpoints[e][1]!=a),None)
            if blocked:
                row = route_example(full,reduced,policy,'passenger',edge,blocked,'forbidden_turn')
                row['direct_turn_allowed'] = False
                rows.append(row);chosen.add('forbidden_turn')
        if len(chosen)==4:
            break
    for row in rows[:len(probes)]:
        path = row['coordination']
        if path and len(path)>3:
            alternate = route_example(full,reduced,policy,row['class'],path[0],path[-1],'alternative',(path[len(path)//2],))
            if alternate['coordination']:
                rows.append(alternate)
                break
    return rows


def viewer_lines(n, retained, levels, geo, ref, movements):
    def geographic(points):
        return [[round(x,7),round(y,7),round(z+.10,3)] for x,y,z in map(ref.geographic,points)]

    lanes = {l['id']:l for l in geo['lanes']}
    representative = {l['edge']:l for l in lanes.values() if l['edge'] in retained and l['index']==0}
    if set(representative)!=retained:
        raise ValueError('incomplete viewer edge geometry')
    roads = [[levels[e],geographic(representative[e]['shape_xyz_m'])] for e in sorted(retained)]
    pairs = {}
    for row in sorted(movements,key=lambda c:(int(c['fromLane'])+int(c['toLane']),int(c['fromLane']))):
        if row['classes']:
            pairs.setdefault((row['from'],row['to']),row)
    turns = []
    for (a,b), row in sorted(pairs.items()):
        before = n['byindex'][a,row['fromLane']].get('id')
        after = n['byindex'][b,row['toLane']].get('id')
        points = [lanes[before]['shape_xyz_m'][-1]]
        via = row.get('via')
        while via:
            points.extend(lanes[via]['shape_xyz_m'])
            eid,index = n['lane_edge'][via]
            link = n['internal_connections'].get((eid,index,b,row['toLane']))
            via = link.get('via') if link is not None else None
        points.append(lanes[after]['shape_xyz_m'][0])
        line = geographic([p for i,p in enumerate(points) if not i or p!=points[i-1]])
        if len(line)>1:
            turns.append([max(levels[a],levels[b]),line])
    return roads,turns


def build(setup, pin_path, out):
    started = perf_counter()
    pin = read(pin_path)
    folder, meta = manifest(setup,pin)
    canonical_root, _, _ = pipeline.b1_inputs(setup,ROOT)
    canonical_file = canonical_root/meta['map_key']/'canonical.json'
    if sha(canonical_file) != meta['identity']['canonical_sha256']:
        raise ValueError('native/canonical identity mismatch')
    network_file = folder/'compile/network.net.xml'
    n = native.read_net(network_file)
    geo = read(folder/'geometry/native_geometry.json')
    policy = read(folder/'geometry/route_policy.json')
    if len({sha(network_file),geo['network_sha256'],policy['network_sha256'],meta['network_sha256']}) != 1:
        raise ValueError('native network, geometry and restrictions differ')
    probes = read(folder/'smoke/route_inventory.json')
    tags = {w['id']:w['tags'] for w in read(canonical_file)['ways']}
    normal = n['normal']
    endpoints = {e:(node.get('from'),node.get('to')) for e,node in normal.items()}
    levels = {e:min((road_level(tags[w]) for w in n['ids'][e] if w in tags), default=3) for e in normal}
    registry = geo['structure_registry']
    rings = {w for ring in registry['rings'] for w in ring['ways']}
    tls = {j['id'] for j in geo['junctions'] if j['type'].startswith('traffic_light')}
    protected = {e for item in probes.values() for e in item['edges']}
    protected.update(e for e in normal if set(n['ids'][e]) & rings or set(endpoints[e]) & tls
                     or registry['edge_roles'].get(e,'road')!='road')
    full = native.graphs(n)
    levels, reduced, removed = reduce_network(endpoints,levels,full,protected,policy)
    retained = set(normal)-removed.keys()
    build_s = perf_counter()-started
    counts = {}
    for level in range(1,5):
        edges = {e for e,v in levels.items() if v==level}
        counts[f'L{level}'] = {'full_edges':len(edges),'full_nodes':len({j for e in edges for j in endpoints[e]}),
                             'coordination_edges':len(edges & retained),
                             'coordination_nodes':len({j for e in edges & retained for j in endpoints[e]})}
    total_nodes = {j for pair in endpoints.values() for j in pair}
    kept_nodes = {j for e in retained for j in endpoints[e]}
    totals = {'full_edges':len(normal),'coordination_edges':len(retained),'reduced_edges':len(removed),
              'full_nodes':len(total_nodes),'coordination_nodes':len(kept_nodes),'reduced_nodes':len(total_nodes-kept_nodes)}
    for kind in ('edges','nodes'):
        totals['reduction_pct_'+kind] = 100*totals['reduced_'+kind]/totals['full_'+kind]
    samples = examples(full,reduced,policy,endpoints,removed,probes)
    connectivity = audit_components(full,reduced)
    movement = [dict(c.attrib, classes=sorted(native.classes_for_connection(n,c))) for c in n['connections']
                if c.get('from') in retained and c.get('to') in retained]
    ref = Reference(geo['native_location'])
    lines,turns = viewer_lines(n,retained,levels,geo,ref,movement)
    identity = {'schema_version':1,'map_key':meta['map_key'],'native_revision':meta['revision'],
                'network_sha256':meta['network_sha256'],'native_manifest_sha256':pin['manifest_sha256']}
    out.mkdir(parents=True,exist_ok=False)
    write(out/'network.json',dict(identity,edges={e:{'from':endpoints[e][0],'to':endpoints[e][1],
          'level':levels[e],'source_ways':n['ids'][e]} for e in sorted(retained)},nodes=sorted(kept_nodes),
          movements=movement,successors=reduced,route_policy=policy,
          local_edges={e:{'anchor':anchor,'from':endpoints[e][0],'to':endpoints[e][1]} for e,anchor in sorted(removed.items())}))
    write(out/'road-lines.json',dict(identity,lines=lines,turns=turns))
    report = dict(identity,classes=sorted(full),levels=counts,totals=totals,components=connectivity,
                  samples=samples,build_seconds=build_s,export_seconds=perf_counter()-started)
    write(out/'report.json',report)
    return totals


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--setup',type=Path,required=True)
    p.add_argument('--native-input',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True)
    args = p.parse_args()
    print(json.dumps(build(args.setup,args.native_input,args.out),indent=2))
