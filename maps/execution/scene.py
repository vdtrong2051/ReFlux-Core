"""Lossless scene execution snapshots; geometry stays in its existing modules."""
from collections import Counter,defaultdict
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from shapely import from_wkb
from scipy.spatial import Delaunay
from .artifacts import save,read,sha,digest
from .identity import identity,DEPENDENCIES

def physical_state(obj):
    return {'stats':dict(obj.stats),'domains':[(n,z,p.wkb_hex) for n,z,p in obj.domains],'graded':[(e,[l['id'] for l in ls]) for e,ls in obj.graded],'normal_domains':{n:p.wkb_hex for n,p in getattr(obj,'normal_domains',{}).items()},'errors':obj.errors,'rings':obj.rings,'junctions':obj.junctions,'patches':[{'domain':p.domain.wkb_hex,'flat':p.flat,'ports':p.ports.tolist(),'maximum_gradient':p.max_gradient,**({'level':p.level} if p.flat else {'vertices':p.vertices.tolist(),'z':p.z.tolist(),'origin':p.origin.tolist(),'planes':p.planes.tolist(),'simplices':p.mesh.simplices.tolist()})} for p in obj.patches]}

def restore_physical(obj,row):
    from maps.road_model.junction_patch import JunctionPatch
    obj.stats=Counter(row['stats']);obj.domains=[(n,z,from_wkb(bytes.fromhex(w))) for n,z,w in row['domains']];obj.normal_domains={n:from_wkb(bytes.fromhex(w)) for n,w in row['normal_domains'].items()};obj.graded=[(e,[obj.lanes[lid] for lid in ids]) for e,ids in row['graded']];obj.errors=row['errors'];obj.rings=row['rings'];obj.junctions=row['junctions'];obj.patches=[]
    for row in row['patches']:
        p=JunctionPatch.__new__(JunctionPatch);p.domain=from_wkb(bytes.fromhex(row['domain']));p.flat=row['flat'];p.ports=np.array(row['ports']);p.max_gradient=row['maximum_gradient']
        if p.flat:p.level=row['level']
        else:
            p.vertices=np.array(row['vertices']);p.z=np.array(row['z']);p.origin=np.array(row['origin']);p.planes=np.array(row['planes']);p.mesh=Delaunay(p.vertices-p.origin)
            if not np.array_equal(p.mesh.simplices,row['simplices']):raise ValueError('incompatible cached triangulation implementation')
        obj.patches.append(p)

def save_context(state,folder):
    from maps.urban_scene import mesh
    row={}
    for name in ('count','junction_skipped','lane_issues','degenerate_internal','reg','tunnel_walls','mark_candidates','merge_skips','roof_portals','outer','support_candidates','boundary_candidates'):
        row[name]=dict(state[name]) if name=='count' else state[name]
    for name in ('merges','roof_lane_ids','elevated_edges'):row[name]=sorted(state[name])
    row['physical']=physical_state(state['physical'])
    for name in ('writer','overview'):
        writer=state[name];groups=[]
        for i,(key,points) in enumerate(writer.groups.items()):
            path=f'{name}_{i}.npy';np.save(folder/path,np.asarray(points,dtype='<f8'),allow_pickle=False);groups.append([list(key),path])
        row[name]={'groups':groups,'total':dict(writer.total),'cell':writer.cell}
    for name in ('road_index','roof_index'):np.save(folder/(name+'.npy'),np.asarray(state[name].triangles,dtype='<f8').reshape(-1,3,3),allow_pickle=False)
    row['assembly']={'stats':dict(state['assembly'].stats),'bounds':state['assembly'].bounds,'zbounds':state['assembly'].zbounds,'examples':state['assembly'].examples}
    save(folder/'context.json',row)

def load_context(folder,data,ref,plan):
    from maps.urban_scene import build,mesh,surface,structure_scene as st
    from maps.road_model.network_surface import NetworkSurface
    row=read(folder/'context.json');state=dict(row);state['count']=Counter(row['count']);state['lanes']=data['lanes'];state['by_edge']=defaultdict(list)
    for l in data['lanes']:
        if not l['internal']:state['by_edge'][l['edge']].append(l)
    state['outer']={e:tuple(ids) for e,ids in row['outer'].items()}
    for name in ('merges','roof_lane_ids','elevated_edges'):state[name]=set(row[name])
    state['islands']=st.Islands(row['reg'])
    for name in ('assembly','roof_assembly'):
        state[name]=surface.Surface();key='road_index' if name=='assembly' else 'roof_index'
        for t in np.load(folder/(key+'.npy'),allow_pickle=False):state[name].index.add(tuple(tuple(float(v) for v in p) for p in t))
        state[key]=state[name].index
    state['assembly'].stats=Counter(row['assembly']['stats']);state['assembly'].bounds=row['assembly']['bounds'];state['assembly'].zbounds=row['assembly']['zbounds'];state['assembly'].examples=row['assembly']['examples']
    for name in ('writer','overview'):
        spec=row[name];writer=mesh.Tiles(ref,folder/'tiles',cell=spec['cell']);writer.total=defaultdict(int,spec['total'])
        for key,path in spec['groups']:writer.groups[tuple(key)]=[tuple(float(v) for v in p) for p in np.load(folder/path,allow_pickle=False)]
        state[name]=writer
    obj=NetworkSurface.__new__(NetworkSurface);obj.geo=data;obj.plan=plan;obj.ref=ref;obj.lanes={l['id']:l for l in data['lanes']};obj.by_edge=defaultdict(list)
    for l in data['lanes']:obj.by_edge[l['edge']].append(l)
    obj.normal=[l for l in data['lanes'] if not l['internal']];obj.roles=data.get('structure_registry',{}).get('edge_roles',{});restore_physical(obj,row['physical']);state['physical']=obj
    return state

class SceneExecution:
    def __init__(self,execution,data,ref,plan):
        self.execution=execution;self.data=data;self.ref=ref;self.plan=plan;self.receipts={}
        self.base={'native_geometry':digest(data),'road_model':digest(plan),'projection':ref.location}
        import importlib.metadata as md
        self.tools={n:md.version(n) for n in ('numpy','scipy','shapely','pyproj')}
    def state(self,name,obj,fn):
        inputs=identity(self.execution.workspace,name,{**self.base,**{k:v for k,v in self.receipts.items() if k in DEPENDENCIES[name]}},self.tools)
        def build(folder):
            fn();save(folder/'state.json',physical_state(obj));return {'domains':len(obj.domains),'graded':len(obj.graded),'junctions':len(obj.junctions),'rings':len(obj.rings)}
        folder,receipt=self.execution.store.run(name,inputs,build);restore_physical(obj,read(folder/'state.json'));self.receipts[name]=sha(folder/'receipt.json');self.execution.record(name,folder,receipt)
    def roads(self,tmp):
        from maps.urban_scene import build
        def surface(folder):
            state=build.build_model_road_surface(self.data,self.ref,folder,self.plan,self);save_context(state,folder)
            return {'triangles':len(state['road_index'].triangles),'objects':len(self.data['lanes'])}
        # Resolve prerequisite domain checkpoints before computing the surface
        # key. This also permits direct resume at the domain boundaries.
        from maps.road_model.network_surface import NetworkSurface
        NetworkSurface(self.data,self.plan,self.ref,self)
        inputs=identity(self.execution.workspace,'road_surface',{**self.base,**self.receipts},self.tools)
        folder,receipt=self.execution.store.run('road_surface',inputs,surface);self.execution.record('road_surface',folder,receipt)
        details_inputs=identity(self.execution.workspace,'road_details',{'road_surface':sha(folder/'receipt.json')},self.tools)
        def details(destination):
            state=load_context(folder,self.data,self.ref,self.plan)
            return build.build_model_road_details(self.data,self.ref,destination,self.plan,state)
        details_folder,detail=self.execution.store.run('road_details',details_inputs,details)
        import shutil
        if any(Path(tmp).iterdir()):raise ValueError('road work directory is not empty')
        for child in details_folder.iterdir():
            if child.name=='receipt.json':continue
            if child.is_dir():shutil.copytree(child,Path(tmp)/child.name)
            else:shutil.copyfile(child,Path(tmp)/child.name)
        self.execution.record('road_details',details_folder,detail);return detail['detail']
