"""Read SUMO net.xml into C2 MapDefinition + junction surface sidecar.
Never infer connectivity from spatial intersection. Width default is explicit 3.2 m.
"""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET
from shared.geospatial.map_model import MapDefinition
from shared.foundation.validation import require, number, encode


def points(shape, z_default=0.):
    result=[]
    for token in shape.split():
        p=tuple(number(float(v),'shape coordinate') for v in token.split(','))
        require(len(p) in (2,3),'Invalid shape dimension')
        result.append(p if len(p)==3 else (*p,z_default))
    return result

@dataclass(frozen=True)
class ImportedNetwork:
    map: MapDefinition
    junction_shapes: tuple
    raw_sha256: str
    warnings: tuple
    def geometry_hash(self):
        return sha256(encode({'map':self.map.to_dict(),'junction_shapes':self.junction_shapes}).encode()).hexdigest()


def read_network(path, map_id, revision, *, default_width_m=3.2, render_origin=(0.,0.,0.)):
    raw=Path(path).read_bytes();root=ET.fromstring(raw)
    require(root.tag=='net','Expected SUMO net.xml')
    loc=root.find('location');require(loc is not None,'Missing SUMO location')
    projection=loc.attrib['projParameter'];offset=[float(x) for x in loc.attrib['netOffset'].split(',')]
    crs='LOCAL_METRIC' if projection=='!' else projection
    data=dict(schema_version=1,map_id=map_id,revision=revision,georeference=dict(crs=crs,net_offset=offset,render_origin_sumo=list(render_origin)),roads=[],lanes=[],junctions=[],connections=[],buildings=[],devices=[])
    shapes=[]; warnings=[]; lane_by_index={}; seen_edges=set()
    for j in root.findall('junction'):
        a=j.attrib;z=float(a.get('z','0')); jid=a['id'];data['junctions'].append(dict(junction_id=jid,position=[float(a['x']),float(a['y']),z]))
        if a.get('type')!='internal' and a.get('shape'):
            shapes.append((jid,tuple(points(a['shape'],z))))
    for e in root.findall('edge'):
        a=e.attrib; eid=a['id'];require(eid not in seen_edges,'Duplicate edge');seen_edges.add(eid)
        # Other SUMO functions (walkingarea/crossing etc.) are not silently discarded.
        internal=a.get('function','normal')!='normal' or eid.startswith(':')
        data['roads'].append(dict(road_id=eid,from_junction=a.get('from'),to_junction=a.get('to'),internal=internal))
        if a.get('function','normal') not in ('normal','internal'): warnings.append('Special edge function retained as internal: '+eid)
        for l in e.findall('lane'):
            b=l.attrib; key=(eid,int(b['index']));require(key not in lane_by_index,'Duplicate lane index');lane_by_index[key]=b['id']
            if 'width' not in b: warnings.append('Default lane width: '+b['id'])
            data['lanes'].append(dict(lane_id=b['id'],road_id=eid,width_m=float(b.get('width',default_width_m)),speed_limit_mps=float(b['speed']),sumo_length_m=float(b['length']),geometry=points(b['shape'])))
    for c in root.findall('connection'):
        a=c.attrib;data['connections'].append(dict(from_lane=lane_by_index[(a['from'],int(a['fromLane']))],to_lane=lane_by_index[(a['to'],int(a['toLane']))],via_lane=a.get('via')))
    # Same physical lane connection can be repeated for distinct signal metadata; C2 is topology only.
    data['connections']=list({(c['from_lane'],c['to_lane'],c['via_lane']):c for c in data['connections']}.values())
    return ImportedNetwork(MapDefinition(data),tuple(sorted(shapes)),sha256(raw).hexdigest(),tuple(warnings))
