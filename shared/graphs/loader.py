"""Read-only topology bound to the new map package, not old GD1 scripts."""
from pathlib import Path
from shared.infrastructure.catalog import read_json,need,xml
from shared.perception.station import Layout
from shared.perception.engine import SensorEngine
from .model import GraphTopology
from maps.compiler.packages import folder_for
from maps.compiler.infrastructure import load
def load_graph(identity,layout=None):
    if layout is not None and layout.graph_network is not None:
        need(layout.identity==identity and layout.graph_folder is not None,'graph layout identity mismatch')
        l=layout;n=l.graph_network;folder=Path(l.graph_folder)
    else:
        key=folder_for(identity['map_id']).name
        folder,s,n,d,index,cams,cov,focus=load(key)
        need(d['config_hash']==identity['config_hash'],'graph config mismatch')
        e=SensorEngine(index=index,cameras=cams,coverage=cov,identity=identity)
        l=Layout(dict(identity),{r['device_id']:r for r in d['devices']},{c.device_id:c for c in cams},cov,{lid:x.geometry.stations()[-1] for lid,x in index.lanes.items()},e.profile_hash)
    plans={}
    for path in sorted((folder/'events').glob('*/plan.json')):
        p=read_json(path);need(p['map_id']==identity['map_id'],'event identity');plans[p['case']]=p
    permissions={x.get('id'):dict(allow=x.get('allow'),disallow=x.get('disallow')) for edge in xml(folder/'network.net.xml').findall('edge') for x in edge.findall('lane')}
    return GraphTopology(n,l,plans,permissions)
