"""Product-only precompiled static R4 cache. No pickle, no native state or credentials.
All inputs remain immutable, validated by the original R4 loader before compilation.
"""
from pathlib import Path
from collections import OrderedDict
from dataclasses import replace
import asyncio, hashlib, json, os, shutil, time, uuid

LIMIT=128*1024*1024
SCHEMA=1

def need(ok,msg):
    if not ok:raise RuntimeError(msg)

def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

def read(p):
    p=Path(p);need(p.is_file() and not p.is_symlink() and p.stat().st_size<=LIMIT,'Missing/oversize static cache file: '+str(p));return json.loads(p.read_bytes())

def write(p,data):
    with Path(p).open('w',encoding='utf-8',newline='\n') as f:json.dump(data,f,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    need(Path(p).stat().st_size<=LIMIT,'Static cache exceeds bound')

def fingerprint(repo):
    """Conservative invalidate on any Python backend/shared/scripts change, plus interpreter."""
    import sys
    h=hashlib.sha256(('product-fix01:'+str(SCHEMA)+':'+sys.version).encode())
    for base in ('shared','scripts','apps/urban-simulator/backend'):
        for p in sorted((repo/base).rglob('*.py')):
            need(not p.is_symlink(),'Linked source file');h.update(p.relative_to(repo).as_posix().encode());h.update(bytes.fromhex(sha(p)))
    return h.hexdigest()

class Cache:
    def __init__(self,root,source_hash,limit=2):
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True);self.source_hash=source_hash;self.rows=OrderedDict();self.limit=limit;self.stats=[]
    def key(self,manifest):return hashlib.sha256(f'{SCHEMA}:{self.source_hash}:{manifest}'.encode()).hexdigest()
    def validate(self,folder,key,manifest):
        p=self.root/key
        try:
            need(p.is_dir() and not p.is_symlink(),'Missing package');r=read(p/'receipt.json')
            need(r['schema']==SCHEMA and r['key']==key and r['manifest']==manifest and r['source']==self.source_hash,'Cache identity')
            need(set(r['files'])=={'network.json','sensor.json','render.json','scene.json','owner.json'},'Cache file inventory')
            for name,expected in r['files'].items():
                f=p/name;need(f.is_file() and not f.is_symlink() and f.stat().st_size<=LIMIT and sha(f)==expected,'Cache digest '+name)
            return r
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):return None
    def compile(self,folder,key,manifest):
        from geometry_pipeline.r4_packages import load
        from simulator_ui.controller import WorkspaceController
        from shared.visualization.scene import load_scene
        from shared.infrastructure.catalog import map_identity
        m,s,n=load(folder);mid=m['key'];ctrl=WorkspaceController({mid:(s,n)},lambda *_:None,mid)
        scene,prepared=load_scene(n,prepare_worker=True);need(prepared is not None and scene.get('identity'),'Missing prepared scene')
        layout=prepared.layout;network={'canonical':n.map.to_dict(),'junction_shapes':n.junction_shapes,'warnings':n.warnings,'raw_sha256':n.raw_sha256}
        sensor={'identity':layout.identity,'devices':layout.devices,'coverage':layout.coverage,'lane_lengths':layout.lane_lengths,'eligible':list(prepared.index.lanes),'profile':prepared.profile.__dict__,'profile_hash':layout.profile_hash}
        render=ctrl.map_message();render.pop('catalog',None)
        # The product owner needs only identity, world metadata and TLS heads; full mesh JSON is read by Godot once.
        owner={'geometry':{k:render['geometry'][k] for k in ('map_hash','geometry_hash')},'urban':render['urban'],'signal_heads':render['signal_heads']}
        p=self.root/key;tmp=self.root/('.tmp-'+uuid.uuid4().hex);tmp.mkdir()
        try:
            for name,data in [('network.json',network),('sensor.json',sensor),('render.json',render),('scene.json',scene),('owner.json',owner)]:write(tmp/name,data)
            receipt={'schema':SCHEMA,'key':key,'manifest':manifest,'source':self.source_hash,'identity':map_identity(n),'files':{x:sha(tmp/x) for x in ('network.json','sensor.json','render.json','scene.json','owner.json')}}
            write(tmp/'receipt.json',receipt)
            if p.exists():need(not p.is_symlink(),'Linked cache package');shutil.rmtree(p)
            tmp.replace(p)
        finally:
            if tmp.exists():shutil.rmtree(tmp)
        return receipt
    def get(self,folder,manifest,*,prepare_only=False):
        from geometry_pipeline.r4_packages import verify
        from geometry_pipeline.network import ImportedNetwork
        from shared.geospatial.map_model import MapDefinition
        from shared.infrastructure.catalog import map_identity
        from shared.perception.coverage import Camera,LaneIndex
        from shared.perception.engine import SensorEngine,Profile
        from shared.perception.station import Layout
        from shared.visualization.scene import PreparedSensorLoader
        t=time.perf_counter();folder=Path(folder);need(sha(folder/'manifest.json')==manifest,'Activation manifest drift')
        meta,scenario=verify(folder);key=self.key(manifest);p=self.root/key;verified=time.perf_counter()-t
        if key in self.rows and not prepare_only:
            self.rows.move_to_end(key);e=self.rows[key];self.stats.append({'map':meta['key'],'hit':'RAM','verify_s':verified,'total_s':time.perf_counter()-t});return e
        receipt=self.validate(folder,key,manifest);hit=receipt is not None
        if not hit:
            print('[PRODUCT] compile static package',meta['key'],flush=True);receipt=self.compile(folder,key,manifest)
        if prepare_only:
            self.stats.append({'map':meta['key'],'hit':'DISK' if hit else 'COMPILED','verify_s':verified,'total_s':time.perf_counter()-t});return receipt
        loaded=time.perf_counter();d=read(p/'network.json');n=ImportedNetwork(MapDefinition(d['canonical']),tuple((a,tuple(tuple(v) for v in b)) for a,b in d['junction_shapes']),d['raw_sha256'],tuple(d['warnings']))
        ident=map_identity(n);need(ident==receipt['identity'] and n.raw_sha256==meta['files']['network.net.xml'],'Cached network identity')
        render=read(p/'owner.json');scene=read(p/'scene.json');sensor=read(p/'sensor.json')
        need(all(render['geometry'][k]==ident[k] for k in ('map_hash','geometry_hash')) and all(scene['identity'][k]==ident[k] for k in ('map_id','map_revision','map_hash','geometry_hash')),'Cached render/scene identity')
        config=read(folder/'infrastructure.json');need(sensor['identity']['config_hash']==config['config_hash'] and sensor['devices']=={r['device_id']:r for r in config['devices']},'Cached sensor config mismatch')
        cams={cid:Camera.from_row(row) for cid,row in sensor['devices'].items() if row['subtype']=='CCTV_CAMERA' and row['config_enabled']}
        index=LaneIndex(n,sensor['eligible']);engine=SensorEngine(index=index,cameras=list(cams.values()),coverage=sensor['coverage'],identity=sensor['identity'],profile=Profile(**sensor['profile']))
        need(engine.profile_hash==sensor['profile_hash'],'Cached coverage/profile drift')
        layout=Layout(sensor['identity'],sensor['devices'],cams,sensor['coverage'],sensor['lane_lengths'],sensor['profile_hash'])
        e={'key':key,'receipt':receipt,'scenario':scenario,'network':n,'render':render,'scene':scene,'prepared':PreparedSensorLoader(layout,engine)}
        self.rows[key]=e;self.rows.move_to_end(key)
        while len(self.rows)>self.limit:self.rows.popitem(last=False)
        self.stats.append({'map':meta['key'],'hit':'DISK' if hit else 'COMPILED','verify_s':verified,'decode_s':time.perf_counter()-loaded,'total_s':time.perf_counter()-t});return e

class Hooks:
    """Product-specific owner integration. Same commands, fresh SimulationRuntime per selection."""
    def __init__(self,cache,rows,choices):
        self.cache=cache;self.rows=rows;self.choices=choices;self.active=None;self.last_sent=None;self.timings=[];self.sequence=0
    def entry(self,key):
        mapkey=self.choices[key]['map'];row=self.rows[mapkey];e=self.cache.get(row['folder'],row['manifest_hash']);return e
    def catalog(self):
        # The original controller/observer uses indexing for only the current scenario.
        hooks=self
        class LazyCatalog(dict):
            def __getitem__(self,k):
                if k not in self:raise KeyError(k)
                e=hooks.active if hooks.active is not None and hooks.active['key']==hooks.cache.key(hooks.rows[hooks.choices[k]['map']]['manifest_hash']) else hooks.entry(k)
                return replace(e['scenario'],demand_profile=hooks.choices[k]['demand']),e['network']
        return LazyCatalog({k:None for k in self.choices})
    def controller(self,catalog,factory,initial):
        from simulator_ui.controller import WorkspaceController
        from traffic_engine.runtime import SimulationRuntime
        from render_stream.frames import FrameEncoder
        hooks=self
        class Controller(WorkspaceController):
            def catalog_message(self):return [{'key':k,'label':v['label']} for k,v in hooks.choices.items()]
            def select(self,key):
                t=time.perf_counter();need(isinstance(key,str) and key in self.catalog,'Unknown product scenario')
                if hasattr(self,'runtime'):need(self.status in ('NEW','STOPPED'),'Stop simulation before selection')
                e=hooks.entry(key);scenario=replace(e['scenario'],demand_profile=hooks.choices[key]['demand']);n=e['network'];data=e['render']
                encoder=FrameEncoder(n)
                def tracked(s):
                    a=self.factory(s,len(self.adapters)+1);self.adapters.append(a);return a
                runtime=SimulationRuntime(scenario,tracked)
                self.key=key;self.geometry=data['geometry'];self.urban=data['urban'];self.heads=data['signal_heads'];self.encoder=encoder;self.runtime=runtime;self.frame=None;hooks.active=e
                hooks.timings.append({'kind':'controller_select','scenario':key,'seconds':time.perf_counter()-t})
        return Controller(catalog,factory,initial)
    def scene(self,controller):return self.active['scene'],self.active['prepared']
    async def send_map(self,ws,controller,data):
        t=time.perf_counter();e=self.active;key=e['key'];same=self.last_sent==key
        msg={'kind':'product_static','file':'render.json','package':key,'sha256':e['receipt']['files']['render.json'],'scenario':controller.key,'reuse':same,'map_hash':controller.geometry['map_hash'],'geometry_hash':controller.geometry['geometry_hash'],'catalog':list(self.choices.values())}
        await asyncio.wait_for(ws.send(json.dumps(msg,ensure_ascii=False,separators=(',',':'))),3);self.timings.append({'kind':'map_dispatch','scenario':controller.key,'reuse':same,'seconds':time.perf_counter()-t})
    async def send_scene(self,ws,controller):
        e=self.active;key=e['key'];same=self.last_sent==key
        msg={'kind':'product_static','file':'scene.json','package':key,'sha256':e['receipt']['files']['scene.json'],'scenario':controller.key,'reuse':same,'map_hash':controller.geometry['map_hash'],'geometry_hash':controller.geometry['geometry_hash']}
        await asyncio.wait_for(ws.send(json.dumps(msg,separators=(',',':'))),3);self.last_sent=key
    def reconnect(self):self.last_sent=None
