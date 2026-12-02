"""Local foundation audit: full tracked inventory, dependency/asset provenance, negative API tests.
Online vulnerability queries send only public dependency names/versions; never upload repository content.
"""
import argparse,asyncio,hashlib,importlib.metadata as md,json,os,re,subprocess,sys,traceback
from pathlib import Path
from urllib.request import Request,build_opener,ProxyHandler,urlopen
from urllib.error import HTTPError
from c6_checks import ROOT,require,write,sha,audit_tree


def inventory(root):
    root=Path(root);lock=root/'locks/gd0-b';stack=json.loads((lock/'tech_stack_lock.json').read_text(encoding='utf-8'));rows=[];unknown=[];queries=[]
    for line in (lock/'requirements.lock.txt').read_text(encoding='utf-8').splitlines():
        if not line.strip():continue
        name,version=line.split('==');d=md.distribution(name);require(d.version==version,'Python distribution drift '+name)
        meta=d.metadata;expr=meta.get('License-Expression');license_=meta.get('License');classifiers=[c for c in meta.get_all('Classifier',[]) if c.startswith('License ::')];lic_files=[]
        for f in d.files or []:
            if any(x.startswith(('license','copying','notice')) for x in [p.lower() for p in f.parts]) and d.locate_file(f).is_file():lic_files.append({'path':str(f),'sha256':sha(d.locate_file(f))})
        # Keep SPDX/classifier/short metadata; full license text is inventoried by hash.
        evidence=bool(expr or classifiers or (license_ and license_.strip().lower() not in ('unknown','none','n/a')) or lic_files)
        if not evidence:unknown.append('PyPI:'+name)
        rows.append({'ecosystem':'PyPI','name':name,'version':version,'license_expression':expr,'license_metadata':license_[:300] if license_ else None,'classifiers':classifiers,'license_files':lic_files,'license_evidence':evidence})
        queries.append({'package':{'name':name,'ecosystem':'PyPI'},'version':version})
    front=root/'apps/command-center/frontend';pk=json.loads((front/'package-lock.json').read_text(encoding='utf-8'))['packages']
    for name,rec in pk.items():
        if not name:continue
        path=front/name/'package.json'
        if not path.is_file():require(rec.get('optional') is True,'missing nonoptional package '+name);continue
        d=json.loads(path.read_text(encoding='utf-8'));require(d['version']==rec['version'],'Node distribution drift '+name);lic=d.get('license');files=[{'path':f.name,'sha256':sha(f)} for f in path.parent.iterdir() if f.is_file() and f.name.lower().startswith(('license','copying','notice'))]
        evidence=bool(lic or files);rows.append({'ecosystem':'npm','name':d['name'],'version':d['version'],'license_metadata':lic,'license_files':files,'license_evidence':evidence})
        if not evidence:unknown.append('npm:'+d['name'])
        queries.append({'package':{'name':d['name'],'ecosystem':'npm'},'version':d['version']})
    world=json.loads((root/'third_party/urban-world-assets.json').read_text(encoding='utf-8'));car=json.loads((root/'third_party/kenney-car-kit.json').read_text(encoding='utf-8'));assets=[];covered=set()
    for a in [car,*world['assets']]:
        require(a['license']=='CC0-1.0','asset license not established');files=[]
        for f in a['files']:
            rel=(Path(car['destination'])/f['path']).as_posix() if a is car else f['path'];p=root/rel;require(p.resolve().is_relative_to(root.resolve()) and p.is_file() and sha(p)==f['sha256'],'asset provenance mismatch '+rel);files.append({'path':rel,'sha256':f['sha256']});covered.add(rel)
        require(any('license' in Path(f['path']).name.lower() for f in files),'missing license notice for asset pack');assets.append({'source':a.get('source') or a.get('url'),'license':a['license'],'files':files})
    tracked=subprocess.check_output(['git','-C',str(root),'ls-files','-z']).decode().split('\0')
    actual={x for x in tracked if x.startswith('apps/urban-simulator/godot/rendering/assets/') and Path(x).suffix.lower() in ('.glb','.gltf','.obj','.fbx','.png','.jpg','.jpeg','.webp','.ttf','.otf','.wav','.ogg')}
    missing=sorted(actual-covered)
    refs=json.loads((root/'third_party/REFERENCE_MANIFEST.json').read_text(encoding='utf-8'))
    # The reference manifest denies production copy; cannot certify non-copy solely from a manifest.
    return {'status':'PASS' if not missing and not unknown else 'REVIEW_REQUIRED','dependencies':rows,'missing_license_evidence':unknown,'asset_packs':assets,'unmapped_binary_assets':missing,'reference_repositories':[{'repository':r['repository'],'commit':r['commit'],'root_license':r['root_license'],'production_copy_approved':r['production_copy_approved']} for r in refs['repositories']], 'native_tools':{'SUMO':'EPL-2.0 / GPL-2.0-or-later per B09 version output','Godot':'MIT (separately installed, not bundled)','Python':'PSF (separately installed)','Node/npm':'separately installed; consult upstream licenses','Chromium':'installed separately, not bundled'},'project_license_file_present':any((root/n).is_file() for n in ('LICENSE','LICENSE.md','LICENSE.txt','COPYING')),'limitations':'Metadata and hashed notices are evidence inventory, not legal advice or proof of independent authorship. Owner must decide ReFlux source license before distribution.'},queries


def advisories(queries):
    # Query OSV once for exact public versions, no code or environment credentials.
    payload=json.dumps({'queries':queries},separators=(',',':')).encode()
    req=Request('https://api.osv.dev/v1/querybatch',data=payload,headers={'Content-Type':'application/json','User-Agent':'ReFlux-C6-dependency-review'},method='POST')
    with urlopen(req,timeout=60) as r:result=json.load(r)
    require(len(result['results'])==len(queries),'OSV returned incomplete batch')
    matches=[]
    for q,row in zip(queries,result['results']):
        require(isinstance(row,dict) and 'error' not in row,'OSV package query failed')
        for v in row.get('vulns',[]):matches.append({'package':q['package'],'version':q['version'],'id':v['id'],'modified':v.get('modified')})
    return {'status':'PASS' if not matches else 'REVIEW_REQUIRED','source':'https://api.osv.dev/v1/querybatch','queried':len(queries),'matches':matches,'policy':'Any exact-version match requires explicit severity, applicability and mitigation review; never auto-upgrade B09.'}


async def negative(out):
    from verify_c4b_live import Backend,free
    from simulator_ui.observer import Observer
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus,ConnectionClosed
    out.mkdir();free(8766);free(8767);b=Backend(out/'backend.log',out/'cc.sqlite3');opener=build_opener(ProxyHandler({}));checks=[]
    def http(path,status,method='GET',data=None,headers=None):
        req=Request('http://127.0.0.1:8767'+path,data=data,headers=headers or {},method=method)
        try:
            with opener.open(req,timeout=5) as r:actual=r.status;body=r.read()
        except HTTPError as e:actual=e.code;body=e.read()
        require(actual==status,f'{method} {path}: expected {status}, got {actual}');checks.append({'method':method,'path':path,'status':actual});return body
    async def reject_ws(uri,origin=None):
        try:
            async with connect(uri,origin=origin,proxy=None,open_timeout=3,close_timeout=1) as ws:
                await ws.send('{"kind":"control","action":"start"}')
                while True:await asyncio.wait_for(ws.recv(),3)
        except InvalidStatus as e:require(e.response.status_code==403,'unexpected WebSocket rejection status')
        except ConnectionClosed as e:require(e.rcvd is not None and e.rcvd.code==1008,'unexpected WebSocket close')
        else:raise RuntimeError('read-only WebSocket allowed a write')
        checks.append({'websocket':uri,'origin':'untrusted' if origin else 'local','rejected':True})
    try:
        await asyncio.to_thread(b.start)
        await asyncio.to_thread(http,'/health',400,headers={'Host':'untrusted.invalid'})
        hdr={'Content-Type':'application/json','Origin':'http://127.0.0.1:8767'};bad={'Content-Type':'application/json','Origin':'https://untrusted.invalid'}
        for path,status,data,headers in [('/api/v1/registry/c6',403,b'{}',bad),('/api/v1/registry/c6',415,b'{}',{'Content-Type':'text/plain'}),('/api/v1/registry/c6',413,b' '*33000,hdr),('/api/v1/registry/c6',422,b'{"kind":"BAD"}',hdr),('/api/v1/registry/bad%27id',422,b'{"kind":"IOC","name":"bad"}',hdr)]:await asyncio.to_thread(http,path,status,'PUT',data,headers)
        schema=json.loads(await asyncio.to_thread(http,'/openapi.json',200));require(not any(re.search(r'/(command|control|traci|actuate)(/|$)',x,re.I) for x in schema['paths']),'unexpected actuation API');checks.append({'api_no_actuation_routes':True})
        await reject_ws('ws://127.0.0.1:8767/api/v1/telemetry','https://untrusted.invalid');await reject_ws('ws://127.0.0.1:8767/api/v1/telemetry')
        obs=Observer()
        async with obs.listen(8766):
            await reject_ws('ws://127.0.0.1:8766/observe/v1','https://untrusted.invalid');await reject_ws('ws://127.0.0.1:8766/observe/v1')
        require(json.loads(await asyncio.to_thread(http,'/api/v1/registry',200))==[],'negative probes mutated registry')
    finally:await asyncio.to_thread(b.stop)
    return {'status':'PASS','checks':checks,'boundary':'local loopback trusted desktop; not a multi-user auth/remote security certification'}


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--static-only',action='store_true');a=p.parse_args();out=a.output.resolve();require(not out.is_relative_to(ROOT),'external output required');out.mkdir(parents=True,exist_ok=False);results={};errors={}
    for name,fn in [('architecture',lambda:audit_tree(ROOT)),('license',lambda:inventory(ROOT))] if not a.static_only else [('architecture',lambda:audit_tree(ROOT))]:
        try:
            r=fn()
            if name=='license':r,queries=r
            results[name]=r['status'];write(out/(name+'.json'),r)
        except Exception as e:errors[name]=repr(e);results[name]='FAIL'
    if not a.static_only:
        for name,fn in [('security',lambda:asyncio.run(negative(out/'negative'))),('advisories',lambda:advisories(queries))]:
            try:r=fn();results[name]=r['status'];write(out/(name+'.json'),r)
            except Exception as e:errors[name]=repr(e);results[name]='BLOCKED' if name=='advisories' else 'FAIL'
    ok=all(v=='PASS' for v in results.values());write(out/'audit_report.json',{'status':'PASS' if ok else 'FAIL','checks':results,'errors':errors,'scope':'bounded automated and targeted source review; no independent Codex review performed'});print(json.dumps(results),flush=True);return 0 if ok else 1
if __name__=='__main__':sys.exit(main())
