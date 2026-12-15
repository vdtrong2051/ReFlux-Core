"""Scoped stage orchestration shared by CLI and existing builder APIs."""
from contextvars import ContextVar
from contextlib import contextmanager
from pathlib import Path
from .artifacts import StageStore,sha,save
from .identity import identity,RECIPES

active=ContextVar('artifact_execution',default=None)

class StageReached(KeyboardInterrupt):pass

class Execution:
    def __init__(self,workspace,store,checkpoint,stop=None):
        self.workspace=Path(workspace);self.store=StageStore(store);self.checkpoint=Path(checkpoint);self.stop=stop;self.completed={}
    def record(self,kind,folder,receipt):
        self.completed[kind]={'path':str(folder),'receipt_sha256':sha(folder/'receipt.json'),'status':'PASS','elapsed_s':receipt.get('timing',{}).get('elapsed_s'),'objects':receipt.get('detail',{})}
        save(self.checkpoint,{'status':'RUNNING','completed':self.completed,'requested_stage':self.stop})
        if kind==self.stop:raise StageReached(kind)
    def stage(self,out,name,inputs,build,fn):
        mapping={'prep_build':'osm_materialization','import_build':'native_import','compile_build':'native_compilation','prepare':'structure_source','compile_candidate':'structure_recovery','export_build':'native_geometry','export':'native_geometry','smoke_build':'native_smoke','smoke':'native_smoke','terrain_fn':'terrain','env_fn':'environment','replay_fn':'scene_replay','roads_fn':'road_details'}
        kind=mapping.get(getattr(fn,'__name__',''),name)
        recipe='structure_recovery' if kind=='structure_source' else kind
        impl=identity(self.workspace,recipe,implementation_override=None)['implementation'] if recipe in RECIPES else {}
        import importlib.metadata as md
        packages={'native_compilation':('numpy','scipy','shapely','pyproj'),'structure_source':('numpy','scipy','shapely','pyproj'),'structure_recovery':('numpy','scipy','shapely','pyproj'),'native_geometry':('numpy','pyproj'),'terrain':('numpy','rasterio','pyproj','shapely'),'environment':('numpy','rasterio','pyproj','shapely'),'scene_replay':('numpy','pyproj')}
        scoped={'legacy_inputs':inputs,'implementation':impl,'part':name,'execution_schema':1,'tools':{n:md.version(n) for n in packages.get(kind,())}}
        # Old published revisions are checked using their original receipts;
        # new stage cache entries use the explicit implementation identity.
        target=Path(out)/name
        if target.exists():
            from .artifacts import verify,read
            original=read(target/'receipt.json')
            receipt=verify(target,kind,scoped) if original.get('stage')==kind and original.get('inputs')==scoped else verify(target,name,inputs)
            self.record(kind,target,receipt);return target,receipt
        folder,receipt=self.store.run(kind,scoped,fn if build else None)
        # Copy the canonical receipt verbatim: alias creation time must not
        # invalidate downstream stages that depend on its content hash.
        bound,bound_receipt=self.store.bind(folder,target)
        self.record(kind,bound,bound_receipt);return bound,bound_receipt

@contextmanager
def using(execution):
    token=active.set(execution)
    try:yield execution
    finally:active.reset(token)
