"""R4 immutable inventory and runtime inputs; R1/R2 remain replayable.

No acquisition or compiler dependencies are needed by the product loader.
"""
import json
import re
import math
from functools import lru_cache
from pathlib import Path, PurePosixPath
from shared.foundation.validation import require
from shared.geospatial.route_guard import RouteGuard
from traffic_engine.scenario import Scenario
from geometry_pipeline.network import read_network

REQUIRED = {'network.net.xml', 'scenario.json', 'simulation.sumocfg', 'demand.rou.xml',
            'source_graph.json', 'contract.json', 'PROFILES.json', 'event_metadata.json',
            'infrastructure.json', 'devices_registry.json', 'LICENSE.md'}
LIMIT = 128 * 1024 * 1024


def read(path):
    from shared.infrastructure.catalog import read_json
    return read_json(path)


def safe(root, name):
    p = PurePosixPath(name)
    require(isinstance(name, str) and not p.is_absolute() and '..' not in p.parts and '\\' not in name,
            'unsafe R4 inventory path')
    allowed = name in REQUIRED or (len(p.parts) == 2 and p.parts[0] == 'profiles' and
              re.fullmatch(r'[A-Za-z0-9_-]+\.rou\.xml', p.name)) or (
              len(p.parts) == 3 and p.parts[0] == 'events' and
              re.fullmatch(r'[a-z]+', p.parts[1]) and p.name in ('plan.json', 'b0.rou.xml', 'event.rou.xml'))
    require(allowed, 'unexpected R4 inventory file '+name)
    target = Path(root)/name
    require(target.is_file() and not any((Path(root).joinpath(*p.parts[:i])).is_symlink()
            for i in range(1, len(p.parts)+1)) and target.resolve().is_relative_to(Path(root).resolve()),
            'missing/escaped R4 file '+name)
    require(target.stat().st_size <= LIMIT, 'R4 file exceeds bounded size')
    return target


def verify(folder):
    from geometry_pipeline.map_packages import digest, xml
    folder = Path(folder)
    require(folder.is_dir() and not folder.is_symlink(), 'invalid R4 folder')
    p = folder/'manifest.json'
    require(p.is_file() and not p.is_symlink() and p.stat().st_size <= 65536, 'invalid R4 manifest')
    m = read(p)
    require(set(m) == {'schema_version','map_id','revision','key','label','quality','files','source','scope'}, 'R4 manifest fields')
    require(type(m['schema_version']) is int and m['schema_version'] == 2 and m['revision'] == 'r4' and m['quality'] == 'RECONSTRUCTED', 'R4 schema/quality')
    require(isinstance(m['label'],str) and 0<len(m['label'])<=100,'R4 label')
    from scripts.gd2b1_catalog import MAPS
    require(MAPS.get(m['key']) == m['map_id'] and folder.name == 'r4' and folder.parent.name == m['map_id'], 'R4 identity/path')
    require(m['scope'] == 'confidence-aware-reconstruction-local-simulation' and m['source']['license'] == 'ODbL 1.0', 'R4 provenance/scope')
    require(REQUIRED <= set(m['files']) and len(m['files']) <= 128, 'R4 required inventory')
    for name, expected in m['files'].items():
        require(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}',expected) and digest(safe(folder,name)) == expected, 'R4 digest '+name)
    s = Scenario.load(folder/'scenario.json')
    require((s.map_id,s.map_revision,s.step_ms,s.seed) == (m['map_id'],'r4',100,101), 'R4 scenario')
    require(s.config_file == (folder/'simulation.sumocfg').resolve(), 'R4 configuration path')
    cfg = xml(s.config_file,'configuration')
    require(len(cfg)==1 and cfg[0].tag=='input' and [(x.tag,x.attrib) for x in cfg[0]] ==
            [('net-file',{'value':'network.net.xml'}),('route-files',{'value':'demand.rou.xml'})], 'R4 SUMO inputs')
    contract = read(folder/'contract.json')
    require(contract['source_graph_sha256'] == m['files']['source_graph.json'], 'R4 graph digest')
    profiles = read(folder/'PROFILES.json')
    require(profiles and all(m['files'].get('profiles/'+k+'.rou.xml') == v['sha256'] for k,v in profiles.items()), 'R4 profiles inventory')
    event = read(folder/'event_metadata.json')
    require(event['revision']=='r4' and event['network_sha256']==m['files']['network.net.xml'] and event['events'], 'R4 event metadata')
    return m,s


@lru_cache(maxsize=4)
def route_context(folder, graph_hash, network_hash):
    from geometry_pipeline.map_packages import xml
    folder = Path(folder)
    graph = read(folder/'source_graph.json')
    guard = RouteGuard(graph)
    net = xml(folder/'network.net.xml','net')
    edges = {e.get('id'):e for e in net.findall('edge') if not e.get('id','').startswith(':')}
    pairs = {}
    for c in net.findall('connection'):
        a,b = c.get('from'),c.get('to')
        if a in edges and b in edges:
            pairs.setdefault((a,b),[]).append((edges[a].findall('lane')[int(c.get('fromLane'))],
                                               edges[b].findall('lane')[int(c.get('toLane'))],c))
    return graph,guard,edges,pairs


def validate_route_file(folder, path, meta):
    from geometry_pipeline.map_packages import xml
    from scripts.gd1c1_demand import allows
    graph,guard,edges,pairs = route_context(str(Path(folder).resolve()),meta['files']['source_graph.json'],meta['files']['network.net.xml'])
    routes = xml(path,'routes')
    types = {v.get('id'):v.get('vClass') for v in routes.findall('vType')}
    seen = set(); last = -1.; cache = set()
    for vehicle in routes.findall('vehicle'):
        vid = vehicle.get('id'); cls = types.get(vehicle.get('type'))
        depart = float(vehicle.get('depart')); require(vid and vid not in seen and math.isfinite(depart) and depart >= last, 'R4 vehicle/order')
        seen.add(vid);last=depart
        route=vehicle.find('route');require(route is not None,'R4 explicit route required')
        path_edges=route.get('edges','').split(); token=(cls,tuple(path_edges))
        if token in cache:continue
        require(guard.legal(cls,path_edges), 'R4 source restriction or permission '+vid)
        require(all(any(allows(l,cls) for l in edges[k].findall('lane')) for k in path_edges), 'R4 native permission')
        require(all(any(allows(x,cls) and allows(y,cls) and allows(c,cls) for x,y,c in pairs.get((a,b),()))
                    for a,b in zip(path_edges,path_edges[1:])), 'R4 native movement')
        cache.add(token)
    require(seen, 'R4 empty demand')
    return len(seen)


def load(folder):
    m,s=verify(folder)
    validate_route_file(folder,Path(folder)/'demand.rou.xml',m)
    n=read_network(Path(folder)/'network.net.xml',m['map_id'],'r4')
    from shared.infrastructure.catalog import inputs,validate_catalog
    native,tls,*_=inputs(Path(folder),n)
    validate_catalog(read(Path(folder)/'infrastructure.json'),n,native,tls)
    return m,s,n


def resolve(scenario, *, event=False):
    folder=scenario.config_file.parent;m,s=verify(folder)
    from dataclasses import replace
    require(replace(scenario,demand_profile=None)==s,'R4 selected scenario drift')
    profile=scenario.demand_profile
    if event:
        from scripts.gd1c2_events import CASES
        parts=profile.split('-');require(len(parts)==3 and parts[0]=='c2' and parts[1] in CASES and parts[2] in ('b0','event'), 'R4 event profile')
        case,arm=parts[1:];require(CASES[case]==m['key'],'R4 event map')
        plan=read(folder/'events'/case/'plan.json')
        require((plan['map_id'],plan['map_key'],plan['revision'],plan['network_sha256'],plan['step_ms'],plan['seed']) ==
                (s.map_id,m['key'],'r4',m['files']['network.net.xml'],100,101), 'R4 event identity')
        require(0<plan['start_s']<plan['end_s']<plan['horizon_s']<=7200 and plan['actions'], 'R4 event clock/actions')
        _,_,edges,_=route_context(str(folder.resolve()),m['files']['source_graph.json'],m['files']['network.net.xml'])
        lanes={l.get('id'):l for e in edges.values() for l in e.findall('lane')};seen=set()
        for action in plan['actions']:
            lid=action['lane_id'];require(lid in lanes and lid not in seen,'R4 event lane target');seen.add(lid)
            if action['kind']=='speed_cap':require(0<float(action['speed_mps'])<float(lanes[lid].get('speed')),'R4 speed cap')
            else:require(action['kind']=='class_close' and set(action['classes'])=={'passenger','motorcycle','truck','bus'},'R4 closure permission')
        require(plan['teleport_wait_s'] in (-1,300),'R4 teleport policy')
        for a in ('b0','event'):
            name=f'events/{case}/{a}.rou.xml'
            require(m['files'][name]==plan['route_sha256'][a], 'R4 event route binding')
            validate_route_file(folder,folder/name,m)
        path=folder/f'events/{case}/{arm}.rou.xml'
        return path.resolve(),plan,arm
    require(profile in read(folder/'PROFILES.json'), 'R4 unavailable profile')
    path=safe(folder,'profiles/'+profile+'.rou.xml');validate_route_file(folder,path,m)
    return path.resolve()
