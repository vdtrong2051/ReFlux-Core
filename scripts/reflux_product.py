"""ReFlux product launcher. Real-map-only sessions; original developer CLI unchanged."""
from __future__ import annotations
import argparse, asyncio, collections, contextlib, hashlib, json, os, pathlib, queue, shutil, subprocess, sys, threading, time, traceback, uuid
from dataclasses import replace
from pathlib import Path

MAPS={'m01':('dn-urban-arterial','Giao thông đô thị — Ngã ba Huế'), 'm02':('dn-hoaxuan-construction','Hòa Xuân — Công trình'), 'm03':('dn-hanriver-event','Sông Hàn — Sự kiện'), 'm04':('dn-tuyloan-incident','Cao tốc — Túy Loan')}
PROFILES={'normal':'Bình thường','low':'Thấp điểm','peak':'Cao điểm','saturated':'Lưu lượng lớn'}
EVENTS={'urban':('m01','Ùn tắc Điện Biên Phủ'),'construction':('m02','Thi công cầu Hòa Xuân'),'diff':('m03','DIFF — Phân luồng cầu Sông Hàn'),'flood':('m03','Ngập giả định ven sông Hàn'),'highway':('m04','Sự cố hành lang Túy Loan')}

def need(ok, message):
    if not ok: raise RuntimeError(message)
def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()
def read(path): return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def write(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    t=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp');t.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');t.replace(path)
def safe(base, rel):
    base=Path(base).resolve();p=base/rel
    need(not Path(rel).is_absolute() and '..' not in Path(rel).parts and p.resolve().is_relative_to(base) and not p.is_symlink(),f'Unsafe path: {rel}')
    return p

def inventory(repo):
    """Metadata only. No SUMO, geometry, network or graph parsing at picker startup."""
    act=read(repo/'scenarios/r4_activation.json');need(act.get('revision')=='r4' and set(act.get('maps',{}))==set(MAPS),'R4 activation differs')
    result={}
    for key,(mid,label) in MAPS.items():
        folder=repo/'scenarios'/mid/'r4';manifest=folder/'manifest.json';m=read(manifest)
        need(digest(manifest)==act['maps'][key] and m['key']==key and m['map_id']==mid and m['revision']=='r4','R4 manifest drift: '+key)
        p=folder/'PROFILES.json';need(digest(p)==m['files']['PROFILES.json'],'Profile inventory drift: '+key)
        profiles=read(p)
        ps=[x for x in PROFILES if x in profiles and m['files'].get('profiles/'+x+'.rou.xml')==profiles[x]['sha256']]
        es=[]
        for x,(k,_) in EVENTS.items():
            if k!=key:continue
            names=[f'events/{x}/{a}' for a in ('plan.json','b0.rou.xml','event.rou.xml')]
            if all(n in m['files'] and safe(folder,n).is_file() for n in names): es.append(x)
        need('normal' in ps,'Normal profile missing: '+key)
        result[key]={'folder':folder,'label':label,'profiles':ps,'events':es,'manifest_hash':act['maps'][key]}
    return result

def selection(rows,key,profile,event):
    need(key in rows,'Unknown product map');row=rows[key]
    if event!='none':
        need(event in row['events'] and profile=='event','Event uses its own verified demand; choose event profile')
        return f'{key}-c2-{event}-event',f'c2-{event}-event',f"{row['label']} · {EVENTS[event][1]}"
    need(profile in row['profiles'],'Profile unavailable for this map')
    return f'{key}-{profile}',profile,f"{row['label']} · {PROFILES[profile]}"

def patch_workspace(raw):
    from reflux_product_patches import workspace_patch
    fragment=Path(__file__).with_name('product_workspace.gdfrag').read_text(encoding='utf-8')
    return workspace_patch(raw,fragment)

def source_inventory(source):
    result={}
    for root,dirs,files in os.walk(source):
        dirs[:]=sorted(d for d in dirs if d not in {'.godot','.git','__pycache__'})
        for d in dirs:need(not (Path(root)/d).is_symlink(),'Linked Godot directory')
        for name in sorted(files):
            p=Path(root)/name;need(not p.is_symlink(),'Linked Godot file');rel=p.relative_to(source).as_posix()
            result[rel]=digest(p)
    return result

def prepare_project(source,cache,godot,version,out,progress):
    """Source-addressed persistent Godot import. No pickle or executable cache from the internet."""
    progress('Đang kiểm tra tài nguyên Godot…');files=source_inventory(source)
    rel='ui/workspace.gd';patched=patch_workspace((source/rel).read_bytes());patched_hash=hashlib.sha256(patched).hexdigest()
    key=hashlib.sha256(json.dumps([files,patched_hash,version,digest(godot)],sort_keys=True).encode()).hexdigest()
    project=cache/'projects'/key;receipt=project/'.godot/reflux-product-receipt.json'
    expected={**files,rel:patched_hash}
    def valid():
        if not receipt.is_file() or not (project/'.godot/imported').is_dir():return False
        try:
            r=read(receipt)
            return r.get('key')==key and r.get('source')==expected and r.get('godot_version')==version and set(r.get('cached',{}))==set(expected) and all(safe(project,p).is_file() and digest(safe(project,p))==h for p,h in r['cached'].items()) and r.get('imported')==source_inventory(project/'.godot/imported') and bool(r.get('imported'))
        except (OSError,ValueError,RuntimeError):return False
    if valid():
        progress('Tái sử dụng Godot cache — không import lại');return project,True,key
    progress('Import Godot lần đầu hoặc tài nguyên đã thay đổi…')
    if project.exists():
        need(not project.is_symlink(),'Linked cache project');shutil.rmtree(project)
    project.parent.mkdir(parents=True,exist_ok=True)
    try:
        shutil.copytree(source,project,ignore=shutil.ignore_patterns('.godot','.git','__pycache__'))
        (project/rel).write_bytes(patched)
        with (out/'godot-import.log').open('w',encoding='utf-8') as log:
            subprocess.run([str(godot),'--headless','--editor','--path',str(project),'--import'],stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
        log=(out/'godot-import.log').read_text(encoding='utf-8',errors='replace')
        need(not any(t in log for t in ('SCRIPT ERROR','Parse Error','Failed to load resource')),'Godot import failed')
        need((project/'.godot/imported').is_dir(),'Missing Godot imported resource cache')
        # Godot may generate new sidecar files, but the copied originals must remain unchanged.
        cached={p:digest(safe(project,p)) for p in expected}
        need(all(cached[p]==h or p.endswith(('.import','.uid')) for p,h in expected.items()),'Godot changed source code/assets during import')
        imported=source_inventory(project/'.godot/imported');need(bool(imported),'Empty imported asset cache')
        write(receipt,{'key':key,'source':expected,'godot_version':version,'cached':cached,'imported':imported})
    except BaseException:
        if project.exists():shutil.rmtree(project)
        raise
    # Keep the two most recent successful source versions, never delete arbitrary external folders.
    old=[p for p in project.parent.iterdir() if p!=project and p.is_dir() and not p.is_symlink() and len(p.name)==64 and all(c in '0123456789abcdef' for c in p.name) and (p/'.godot/reflux-product-receipt.json').is_file()]
    for p in sorted(old,key=lambda p:p.stat().st_mtime,reverse=True)[1:]:shutil.rmtree(p)
    return project,False,key

@contextlib.contextmanager
def exclusive(cache):
    cache.mkdir(parents=True,exist_ok=True);f=(cache/'product.lock').open('a+b');f.seek(0,2)
    if f.tell()==0:f.write(b'0');f.flush()
    f.seek(0)
    try:
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError as e:
        f.close();raise RuntimeError('ReFlux Product đang mở ở phiên khác.') from e
    try:yield
    finally:f.close()

def choices_for(rows):
    result={}
    for key,row in rows.items():
        for event,profile in [('none',p) for p in row['profiles']]+[(e,'event') for e in row['events']]:
            ident,demand,label=selection(rows,key,profile,event)
            result[ident]={'key':ident,'map':key,'map_label':row['label'],'profile':profile,'profile_label':PROFILES.get(profile,'Lưu lượng cố định của sự kiện'),'event':event,'event_label':EVENTS[event][1] if event!='none' else 'Không có sự kiện','demand':demand,'label':label}
    return result

class Product:
    def __init__(self,repo,phase,args):
        self.repo=repo;self.phase=phase;self.args=args;self.cache=phase/'Visual/Cache/Product';self.rows=inventory(repo);self.report=None
    def setup(self,out,progress):
        import run_simulator_ui as ui
        from traffic_engine.sumo_adapter import SumoInstallation
        from reflux_product_cache import Cache,fingerprint
        import websockets
        need(websockets.__version__=='16.1.1','WebSocket lock mismatch')
        install=SumoInstallation.from_environment();ui.asset_check()
        godot=Path(os.environ['REFLUX_GODOT_CONSOLE']).resolve();version=subprocess.check_output([str(godot),'--version'],text=True,timeout=15).splitlines()[0].strip();need(version=='4.7.2.stable.official.ed1daf0bf','Godot lock mismatch')
        t=time.perf_counter();cache=Cache(self.cache/'packages',fingerprint(self.repo));cache_fingerprint_s=time.perf_counter()-t
        return ui,install,godot,version,cache,cache_fingerprint_s
    def configure(self,label):
        os.environ['REFLUX_PRODUCT_LABEL']=label
        os.environ['REFLUX_VISUAL_BASELINE']='0';os.environ['REFLUX_VISUAL_V3']='1';os.environ['REFLUX_VISUAL_INFILL']='1' if self.args.presentation else '0';os.environ['REFLUX_E1_CLOSURE']='0'
        os.environ.pop('REFLUX_PRODUCT_TEST_PLAN',None)
    def prepare(self):
        out=self.phase/'Visual/Product'/('PREPARE_'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+uuid.uuid4().hex[:8]);out.mkdir(parents=True);self.configure('')
        progress=lambda x:print('[PRODUCT]',x,flush=True);start=time.perf_counter();r={'status':'FAIL'}
        try:
            _,_,godot,version,cache,fs=self.setup(out,progress);project,hit,key=prepare_project(self.repo/'apps/urban-simulator/godot/rendering',self.cache,godot,version,out,progress)
            for mid,row in self.rows.items():
                progress('Chuẩn bị package '+mid.upper());cache.get(row['folder'],row['manifest_hash'],prepare_only=True)
            r={'status':'PASS','scope':'one-time four static packages, no SUMO session','packages':cache.stats,'godot_cache_hit':hit,'godot_cache_key':key,'source_fingerprint_s':fs}
        except BaseException as e:r['error']=str(e);raise
        finally:r['elapsed_s']=time.perf_counter()-start;write(out/'PREPARE.json',r)
        print('[PRODUCT] prepare evidence',out,flush=True)
    def run(self,key,profile,event,progress,*,benchmark=False,plan=None):
        from reflux_product_cache import Hooks
        start=time.perf_counter();out=self.phase/'Visual/Product'/(time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+uuid.uuid4().hex[:8]);out.mkdir(parents=True)
        r={'status':'FAIL','map':key,'profile':profile,'event':event,'scope':'product-only persistent workspace, selected static packages','timings_s':{}};self.report=out;cache=None;hooks=None
        try:
            self.rows=inventory(self.repo);scenario_key,demand,label=selection(self.rows,key,profile,event);self.configure(label)
            progress('Đang kiểm tra runtime…');ui,install,godot,version,cache,fs=self.setup(out,progress);r['timings_s']['runtime_preflight']=time.perf_counter()-start;r['timings_s']['source_fingerprint']=fs
            t=time.perf_counter();project,hit,cache_key=prepare_project(self.repo/'apps/urban-simulator/godot/rendering',self.cache,godot,version,out,progress);r.update(godot_cache_hit=hit,godot_cache_key=cache_key);r['timings_s']['godot_cache']=time.perf_counter()-t
            os.environ['REFLUX_PRODUCT_PACKAGE_ROOT']=str(cache.root)
            if plan:os.environ['REFLUX_PRODUCT_TEST_PLAN']=json.dumps(plan)
            hooks=Hooks(cache,self.rows,choices_for(self.rows));catalog=hooks.catalog();need(all(x in catalog for x in (plan or [])),'Invalid benchmark plan')
            stop=threading.Event() if benchmark else None
            def ready():
                r['timings_s']['selection_to_owner_ready']=time.perf_counter()-start
                r['timings_s']['process_to_owner_ready']=time.perf_counter()-self.args.process_start
                r['status']='OWNER_READY';r['cache']=list(cache.stats);r['owner_phases']=list(hooks.timings);write(out/'PRODUCT_RUN.json',r);progress('Map đã kết nối. Dùng Godot để mô phỏng.')
                if stop is not None and not plan:stop.set()
            timer=threading.Timer(300,stop.set) if stop is not None else None
            if timer is not None:timer.daemon=True;timer.start()
            try:
                progress('Đang mở package '+key.upper()+'…')
                server=asyncio.run(ui.serve_session(out/'session',project,godot,install,catalog,'manual',scenario_key,self.args.size,self.args.observer_port,on_ready=ready,shutdown_event=stop,product=hooks))
            finally:
                if timer is not None:timer.cancel()
                os.environ.pop('REFLUX_PRODUCT_TEST_PLAN',None)
            need(r.get('status')=='OWNER_READY','Missing actual map/scene/GIS readiness')
            r['native_adapters']=server['adapters'];r['clients']=server['clients'];r['failures']=server['failures'];r['events']=server['events']
            r['godot_ready']=read(out/'session/product-ready.json')
            if plan:
                sw=read(out/'session/product-switch.json');r['switch']=sw;need(sw['status']=='PASS' and [x['to'] for x in sw['runs']]==plan and all(x['ok'] and x['pid']==sw['pid'] for x in sw['runs']),'Persistent workspace switch failed')
                need(len(server['adapters'])>=2 and all(a['exit']==0 and not a['forced'] and a['process_closed'] for a in server['adapters']),'Native smoke lifecycle failed')
                need(all(any(e.get('action')==x and e.get('ok') for e in server['events']) for x in ('start','stop','select')),'Native smoke controls missing')
            r['status']='MANUAL_COMPLETE'
        except BaseException as e:
            r['status']='FAIL';r['error']=str(e);(out/'error.log').write_text(traceback.format_exc(),encoding='utf-8');raise
        finally:
            if cache is not None:r['cache']=cache.stats
            if hooks is not None:r['owner_phases']=hooks.timings
            r['timings_s']['total_including_manual_session']=time.perf_counter()-start;write(out/'PRODUCT_RUN.json',r)
            if self.args.bench_report:write(self.args.bench_report,{**r,'evidence':str(out)})
        return out

def picker(product,probe=None):
    import tkinter as tk
    from tkinter import ttk,messagebox
    created=time.perf_counter();root=tk.Tk();root.title('ReFlux | Chọn môi trường mô phỏng');root.geometry('650x340');root.resizable(False,False)
    body=ttk.Frame(root,padding=24);body.pack(fill='both',expand=True)
    ttk.Label(body,text='ReFlux — Urban Simulator',font=('Segoe UI',20,'bold')).pack(anchor='w')
    ttk.Label(body,text='Chọn một bản đồ và kịch bản. Chỉ dữ liệu cần dùng được nạp.').pack(anchor='w',pady=(4,16))
    grid=ttk.Frame(body);grid.pack(fill='x');grid.columnconfigure(1,weight=1)
    boxes=[]
    for i,title in enumerate(('Bản đồ','Lưu lượng','Sự kiện')):
        ttk.Label(grid,text=title).grid(row=i,column=0,sticky='w',padx=(0,12),pady=5);b=ttk.Combobox(grid,state='readonly',width=48);b.grid(row=i,column=1,sticky='ew',pady=5);boxes.append(b)
    maps,profiles,events=boxes;keys=list(MAPS);maps['values']=[MAPS[k][1] for k in keys];maps.current(0)
    def update_map(*_):
        row=product.rows[keys[maps.current()]];events['values']=['Không có sự kiện']+[EVENTS[x][1] for x in row['events']];events.current(0);update_event()
    def update_event(*_):
        row=product.rows[keys[maps.current()]]
        if events.current()>0:profiles['values']=['Lưu lượng cố định của sự kiện'];profiles.current(0);profiles.configure(state='disabled')
        else:profiles.configure(state='readonly');profiles['values']=[PROFILES[x] for x in row['profiles']];profiles.current(0)
    maps.bind('<<ComboboxSelected>>',update_map);events.bind('<<ComboboxSelected>>',update_event);update_map()
    status=tk.StringVar(value='Sẵn sàng');ttk.Label(body,textvariable=status,wraplength=590).pack(anchor='w',pady=(16,8));bar=ttk.Progressbar(body,mode='indeterminate');bar.pack(fill='x')
    q=queue.Queue();busy=False
    def launch():
        nonlocal busy
        if busy:return
        key=keys[maps.current()];row=product.rows[key];event='none' if events.current()==0 else row['events'][events.current()-1];profile='event' if event!='none' else row['profiles'][profiles.current()]
        busy=True;go.configure(state='disabled');[b.configure(state='disabled') for b in boxes];bar.start(12)
        def worker():
            try:q.put(('done',str(product.run(key,profile,event,lambda s:q.put(('status',s))))))
            except BaseException as e:q.put(('error',str(e)))
        threading.Thread(target=worker,daemon=False).start()
    def poll():
        nonlocal busy
        try:
            while True:
                kind,msg=q.get_nowait()
                if kind=='status':
                    status.set(msg)
                    if msg.startswith('Map đã kết nối'):bar.stop();root.iconify()
                else:
                    busy=False;bar.stop();root.deiconify();go.configure(state='normal');maps.configure(state='readonly');events.configure(state='readonly');update_event();status.set('Sẵn sàng chọn phiên mới' if kind=='done' else 'Phiên chưa hoàn tất: '+msg)
                    if kind=='error':messagebox.showerror('ReFlux',msg+'\nLog: '+str(product.report))
        except queue.Empty:pass
        root.after(100,poll)
    def close():
        if busy:messagebox.showinfo('ReFlux','Hãy đóng Urban Simulator trước để kết thúc SUMO an toàn.')
        else:root.destroy()
    go=ttk.Button(body,text='Mở bản đồ',command=launch);go.pack(anchor='e',pady=12);root.protocol('WM_DELETE_WINDOW',close);root.after(100,poll)
    def shown():
        elapsed=time.perf_counter()-product.args.process_start
        print('[PRODUCT] picker ready seconds',round(elapsed,3),flush=True)
        if probe is not None:
            write(probe,{'status':'PASS','process_to_picker_ready':elapsed});root.after(100,root.destroy)
    root.update_idletasks();root.after_idle(shown);root.mainloop()

def benchmark(prod,a):
    """Three fresh interpreter/Godot launches; last run tests hot selection and short native lifecycle."""
    out=prod.phase/'Visual/Product'/('FIX01_BENCHMARK_'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+uuid.uuid4().hex[:8]);out.mkdir(parents=True)
    samples=[];gates=[]
    picker_report=out/'picker.json';picker_cmd=[sys.executable,str(Path(__file__).resolve()),'--repo',str(prod.repo),'--phase',str(prod.phase),'--picker-probe',str(picker_report)]
    with (out/'picker.log').open('w',encoding='utf-8') as log:picker_rc=subprocess.run(picker_cmd,stdout=log,stderr=subprocess.STDOUT).returncode
    pick=read(picker_report) if picker_report.is_file() else {};elapsed=pick.get('process_to_picker_ready');gates.append({'gate':'picker_ready','seconds':elapsed,'target_s':3,'pass':picker_rc==0 and elapsed is not None and elapsed<=3})
    for i,(key,plan) in enumerate([('m01',[]),('m01',[]),('m02',['m02-low','m01-normal','m02-normal'])]):
        report=out/f'run-{i+1}.json';cmd=[sys.executable,str(Path(__file__).resolve()),'--repo',str(prod.repo),'--phase',str(prod.phase),'--size',a.size,'--observer-port',str(a.observer_port),'--map',key,'--bench-child','--bench-report',str(report)]
        if a.presentation:cmd.append('--presentation')
        if plan:cmd+=['--bench-plan',json.dumps(plan)]
        with (out/f'run-{i+1}.log').open('w',encoding='utf-8') as log:rc=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT).returncode
        r=read(report) if report.is_file() else {'status':'FAIL','error':'No child report'};r['exit_code']=rc;samples.append(r)
        elapsed=r.get('timings_s',{}).get('process_to_owner_ready');target=3 if i==1 else 5
        gates.append({'gate':'fresh_process_'+str(i+1),'seconds':elapsed,'target_s':target,'pass':rc==0 and elapsed is not None and elapsed<=target})
        gates.append({'gate':'disk_cache_'+str(i+1),'pass':bool(r.get('cache')) and r['cache'][0]['hit']=='DISK'})
        if plan:
            sw=r.get('switch',{});gates.append({'gate':'persistent_native_smoke','pass':rc==0 and sw.get('status')=='PASS' and len(sw.get('runs',[]))==len(plan)})
            for row in sw.get('runs',[]):
                target=2 if row['from'][:3]==row['to'][:3] else 5
                gates.append({'gate':'switch_'+row['from']+'_to_'+row['to'],'seconds':row['seconds'],'target_s':target,'pass':row['ok'] and row['seconds']<=target})
        print('[PRODUCT] benchmark run',i+1,'ready_s',elapsed,'exit',rc,flush=True)
    status='PASS' if all(g['pass'] for g in gates) else 'FAIL';summary={'status':status,'scope':'strict ready includes GD2 + GIS tiles; fresh processes and same-process native smoke, no full acceptance','runs':samples,'gates':gates};write(out/'BENCHMARK.json',summary);print('[PRODUCT] benchmark',status,out/'BENCHMARK.json',flush=True);return 0 if status=='PASS' else 4

def main():
    process_start=time.perf_counter()
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--phase',type=Path,required=True);p.add_argument('--size',default='1280x720');p.add_argument('--observer-port',type=int,default=8766);p.add_argument('--presentation',action='store_true');p.add_argument('--map',choices=MAPS);p.add_argument('--profile',choices=tuple(PROFILES)+('event',),default=None);p.add_argument('--event',choices=('none',)+tuple(EVENTS),default='none');p.add_argument('--list',action='store_true');p.add_argument('--prepare',action='store_true');p.add_argument('--benchmark',action='store_true');p.add_argument('--picker-probe',type=Path,help=argparse.SUPPRESS);p.add_argument('--bench-child',action='store_true',help=argparse.SUPPRESS);p.add_argument('--bench-report',type=Path,help=argparse.SUPPRESS);p.add_argument('--bench-plan',default='[]',help=argparse.SUPPRESS);a=p.parse_args();a.process_start=process_start
    repo=a.repo.resolve();phase=a.phase.resolve();need(not phase.is_relative_to(repo),'Phase must be outside repo');need(1<=a.observer_port<=65535,'Invalid observer port')
    sys.path[:0]=[str(repo/'scripts'),str(repo),str(repo/'apps/urban-simulator/backend')]
    prod=Product(repo,phase,a)
    if a.picker_probe:picker(prod,a.picker_probe);return 0
    if a.list:print(json.dumps(list(choices_for(prod.rows).values()),ensure_ascii=False,indent=2));return 0
    if a.prepare:
        with exclusive(prod.cache):prod.prepare()
        if not a.benchmark:return 0
    if a.benchmark:return benchmark(prod,a)
    with exclusive(prod.cache):
        if a.map:prod.run(a.map,a.profile or ('event' if a.event!='none' else 'normal'),a.event,lambda s:print('[PRODUCT]',s,flush=True),benchmark=a.bench_child,plan=json.loads(a.bench_plan))
        else:picker(prod)
    return 0
if __name__=='__main__':sys.exit(main())
