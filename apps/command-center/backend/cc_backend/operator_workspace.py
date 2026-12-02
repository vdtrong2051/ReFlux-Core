"""Same-origin local operator workspace. Never exposes D1 channel credentials.
Uses the exact D1 dispatcher; the D2 owner remains the final authority.
"""
import asyncio
import json
import os
from pathlib import Path
from fastapi import HTTPException, Request
from shared.contracts.command_v1 import MAX_BYTES, decode, identifier, validate
from shared.contracts.control_v1 import MAP_KEYS, policy_hash, policy_from_registry, validate_policy


def install_workspace(app, settings, channel, service):
    path=os.environ.get('REFLUX_D2_POLICY')
    policy=None
    if path:
        p=Path(path)
        if p.stat().st_size>65536:raise ValueError('policy too large')
        policy=validate_policy(json.loads(p.read_text(encoding='utf-8')))
    def guard(request):
        origin=str(request.base_url).rstrip('/')
        if request.headers.get('x-reflux-workspace')!='1' or request.headers.get('sec-fetch-site') not in (None,'same-origin') or request.headers.get('origin') not in (None,origin):
            raise HTTPException(403,'local same-origin operator only')
        if request.method=='POST' and request.headers.get('origin')!=origin:
            raise HTTPException(403,'same-origin POST required')
    async def body(request,limit=MAX_BYTES):
        guard(request)
        if request.headers.get('content-type','').split(';')[0]!='application/json':raise HTTPException(415,'JSON required')
        size=request.headers.get('content-length','')
        if not size.isdecimal() or int(size)>limit:raise HTTPException(413,'bounded JSON required')
        b=bytearray()
        async for chunk in request.stream():
            b.extend(chunk)
            if len(b)>limit:raise HTTPException(413,'bounded JSON required')
        try:return decode(bytes(b)) if limit==MAX_BYTES else json.loads(b)
        except (ValueError,TypeError,RecursionError) as exc:raise HTTPException(422,'invalid JSON') from exc
    async def context():
        try:return await channel.context()
        except (OSError,TimeoutError,ValueError,KeyError,TypeError):return None
    def records(journal):
        with journal.connect() as db:
            ids=[r[0] for r in db.execute('SELECT id FROM d1_commands ORDER BY rowid DESC LIMIT 20')]
        return [journal.get(id_) for id_ in ids]
    def original(journal,id_):
        with journal.connect() as db:
            row=db.execute('SELECT command_json FROM d1_commands WHERE id=?',(id_,)).fetchone()
        return json.loads(row[0]) if row else None
    @app.get('/api/v1/d3/workspace')
    async def workspace(request:Request):
        guard(request);ctx=await context();d2=(ctx or {}).get('d2') or {};matched=bool(policy and ctx and d2.get('policy_hash')==policy_hash(policy) and all(ctx.get(k)==policy['map'][k] for k in MAP_KEYS))
        return {'policy':policy,'context':ctx,'policy_matched':matched,'enabled':matched and ctx.get('status') in ('RUNNING','PAUSED'),'journal':await asyncio.to_thread(records,service().journal)}
    @app.post('/api/v1/d3/commands')
    async def submit(request:Request):
        raw=await body(request)
        try:cmd=validate(raw)
        except (ValueError,TypeError,RecursionError):raise HTTPException(422,'invalid command')
        try:return await service().submit(cmd)
        except ValueError as exc:raise HTTPException(409 if str(exc)=='ID_CONFLICT' else 422,str(exc))
        except OverflowError:raise HTTPException(429,'dispatcher queue full')
    @app.post('/api/v1/d3/reconcile')
    async def reconcile(request:Request):
        raw=await body(request)
        if not isinstance(raw,dict) or set(raw)!={'command_id'} or not identifier(raw['command_id']):raise HTTPException(422,'invalid command id')
        cmd=await asyncio.to_thread(original,service().journal,raw['command_id'])
        if cmd is None:raise HTTPException(404,'command not found')
        try:return await service().submit(cmd)
        except OverflowError:raise HTTPException(429,'dispatcher queue full')
    @app.post('/api/v1/d3/policy-draft')
    async def draft(request:Request):
        raw=await body(request,65536)
        if not isinstance(raw,dict) or set(raw)!={'actor_ids','targets','constraints'}:raise HTTPException(422,'invalid draft spec')
        ctx=await context();m=app.state.model.map
        if not ctx or not m or any(ctx.get(k)!=m.get(k) for k in MAP_KEYS):raise HTTPException(409,'current map required')
        try:
            targets=raw['targets'];lanes={x['lane_id'] for x in m['canonical']['lanes']};signals={x['tls'] for x in m['signal_heads']}
            if not isinstance(targets,dict) or not all(t in (lanes if v['kind']=='LANE' else signals) for t,v in targets.items()):raise ValueError('target absent from current map')
            p=policy_from_registry(await asyncio.to_thread(app.state.store.list),raw['actor_ids'],targets,m,raw['constraints'])
        except (ValueError,TypeError,KeyError,AttributeError):raise HTTPException(422,'invalid delegation draft')
        return {'status':'DRAFT_ONLY','policy':p,'policy_hash':policy_hash(p)}
