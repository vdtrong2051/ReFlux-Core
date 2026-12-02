"""D1 durable intent journal and bounded loopback dispatcher. No direct TraCI access."""
import asyncio
import contextlib
import hmac
import json
import os
import sqlite3
import time
from pathlib import Path
from shared.contracts.command_v1 import MAX_BYTES, decode, digest, encode, identifier, validate, validate_result

TERMINAL = ('APPLIED', 'REJECTED')


class Journal:
    def __init__(self, db):
        self.db = Path(db)
        # Separate schema owned by Command Center; no registry user_version change.
        with self.connect() as conn:
            conn.executescript('''CREATE TABLE IF NOT EXISTS d1_commands (
                id TEXT PRIMARY KEY, digest TEXT NOT NULL, command_json TEXT NOT NULL,
                state TEXT NOT NULL, result_json TEXT, attempts INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS d1_command_events (
                seq INTEGER PRIMARY KEY, command_id TEXT NOT NULL REFERENCES d1_commands(id),
                at_ms INTEGER NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS d1_events_command ON d1_command_events(command_id,seq);''')

    @contextlib.contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db, timeout=3)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        try:
            with conn: yield conn
        finally: conn.close()

    @staticmethod
    def event(conn, id_, state, detail):
        conn.execute('INSERT INTO d1_command_events(command_id,at_ms,state,detail) VALUES (?,?,?,?)', (id_, time.time_ns()//1000000, state, detail))

    def register(self, cmd):
        validate(cmd)
        id_, fingerprint = cmd['command_id'], digest(cmd)
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT digest FROM d1_commands WHERE id=?', (id_,)).fetchone()
            if row:
                if row['digest'] != fingerprint: raise ValueError('ID_CONFLICT')
            else:
                if conn.execute('SELECT COUNT(*) FROM d1_commands').fetchone()[0]>=10000: raise OverflowError('JOURNAL_FULL')
                conn.execute('INSERT INTO d1_commands(id,digest,command_json,state) VALUES (?,?,?,?)', (id_, fingerprint, encode(cmd).decode(), 'QUEUED'))
                self.event(conn, id_, 'QUEUED', 'intent persisted')
        return self.get(id_)

    def transition(self, id_, state, detail='', row=None):
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            previous = conn.execute('SELECT state FROM d1_commands WHERE id=?', (id_,)).fetchone()
            if not previous: raise KeyError(id_)
            if previous['state'] not in TERMINAL:
                conn.execute('UPDATE d1_commands SET state=?,result_json=?,attempts=attempts+? WHERE id=?', (state, encode(row).decode() if row is not None else None, int(state=='SENT'), id_))
                self.event(conn, id_, state, detail)
        return self.get(id_)

    def get(self, id_):
        with self.connect() as conn:
            row = conn.execute('SELECT * FROM d1_commands WHERE id=?', (id_,)).fetchone()
            if not row: return None
            events = [dict(r) for r in conn.execute('SELECT at_ms,state,detail FROM d1_command_events WHERE command_id=? ORDER BY seq DESC LIMIT 64', (id_,))]
            return {'command_id':id_, 'digest':row['digest'], 'state':row['state'], 'attempts':row['attempts'], 'result':json.loads(row['result_json']) if row['result_json'] else None, 'events':list(reversed(events))}


class Channel:
    def __init__(self, access):
        self.access = Path(access)

    def settings(self):
        token = json.loads(self.access.read_text(encoding='utf-8'))['token']
        port = json.loads(self.access.with_name('d1-endpoint.json').read_text(encoding='utf-8'))['port']
        if type(port) is not int or not 1024 <= port <= 65535: raise ValueError('INVALID_PORT')
        return token, port

    async def read(self, reader):
        raw = await asyncio.wait_for(reader.readline(), 2)
        if not raw.endswith(b'\n'): raise OSError('INCOMPLETE_RESPONSE')
        return decode(raw)

    @contextlib.asynccontextmanager
    async def exchange(self, msg):
        token, port = self.settings()
        reader, writer = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', port, limit=MAX_BYTES), 1)
        try:
            writer.write(encode({**msg,'token':token})+b'\n')
            await asyncio.wait_for(writer.drain(),1)
            yield reader
        finally:
            writer.close()
            with contextlib.suppress(OSError,TimeoutError): await asyncio.wait_for(writer.wait_closed(),1)

    async def context(self):
        async with self.exchange({'op':'context'}) as reader:
            row=await self.read(reader)
            if not isinstance(row,dict) or row.get('kind')!='context' or not isinstance(row.get('context'),dict): raise ValueError('INVALID_CONTEXT')
            return row['context']

    async def submit(self, cmd, acknowledged):
        async with self.exchange({'op':'submit','command':cmd}) as reader:
            row=await self.read(reader)
            if not isinstance(row,dict): raise ValueError('INVALID_RESPONSE')
            if row.get('kind')=='ack':
                if row != {'kind':'ack','status':'RECEIVED','command_id':cmd['command_id'],'digest':digest(cmd)}: raise ValueError('ACK_IDENTITY_MISMATCH')
                await acknowledged()
                row=await self.read(reader)
            elif row.get('status')!='BUSY':
                raise ValueError('MISSING_ACK')
            return validate_result(cmd,row)


class Dispatcher:
    def __init__(self, journal, channel, max_pending=8):
        self.journal, self.channel = journal, channel
        self.max_pending = max_pending
        self.pending = 0
        self.lock = asyncio.Lock()

    async def submit(self, cmd):
        validate(cmd)
        if self.pending >= self.max_pending: raise OverflowError('DISPATCH_QUEUE_FULL')
        self.pending+=1
        try:
            async with self.lock:
                row=await asyncio.to_thread(self.journal.register,cmd)
                if row['state'] in TERMINAL: return row
                id_=cmd['command_id']
                if row['attempts']>=12:
                    if row['state']=='UNKNOWN': return row
                    return await asyncio.to_thread(self.journal.transition,id_,'UNKNOWN','manual review required; attempt budget exhausted')
                previous_attempts=row['attempts']
                async def acknowledged(): await asyncio.to_thread(self.journal.transition,id_,'ACKNOWLEDGED','received, not applied')
                # No fresh ID or fresh TTL on retries. A lost ACK/result is ambiguous.
                for attempt in range(min(3,12-previous_attempts)):
                    await asyncio.to_thread(self.journal.transition,id_,'SENT',f'attempt {attempt+1}')
                    try:
                        result=await self.channel.submit(cmd,acknowledged)
                        if result['status'] in TERMINAL:
                            # A replacement simulator cannot adjudicate a prior lost result.
                            if result['code']=='CONTEXT_MISMATCH' and result['detail'].get('current_session_id')!=cmd['session_id'] and (previous_attempts or attempt):
                                return await asyncio.to_thread(self.journal.transition,id_,'UNKNOWN','original simulator session no longer available')
                            return await asyncio.to_thread(self.journal.transition,id_,result['status'],result['code'],result)
                        await asyncio.to_thread(self.journal.transition,id_,'RETRY',result['code'])
                    except (OSError,TimeoutError,ValueError,KeyError,TypeError,AttributeError):
                        await asyncio.to_thread(self.journal.transition,id_,'RETRY','transport or response uncertain')
                    if attempt<2: await asyncio.sleep(.1*(attempt+1))
                return await asyncio.to_thread(self.journal.transition,id_,'UNKNOWN','retry exhausted; submit identical envelope to reconcile')
        finally: self.pending-=1


def install_routes(app, settings):
    access = os.environ.get('REFLUX_D1_ACCESS')
    if not access: return
    from fastapi import Request, HTTPException
    # FastAPI resolves the Request type at definition time; no postponed annotations.
    channel=Channel(access)
    dispatcher=None
    def authorized(request):
        try: secret=json.loads(Path(access).read_text(encoding='utf-8'))['token']
        except (OSError,ValueError,KeyError): raise HTTPException(503,'command channel unavailable')
        credential=request.headers.get('x-reflux-d1-token','')
        if not credential.isascii() or not hmac.compare_digest(credential,secret): raise HTTPException(403,'local command credential required')
        if request.headers.get('origin') not in (None,*settings.origins): raise HTTPException(403,'origin not allowed')
    def service():
        nonlocal dispatcher
        # Existing lifespan has initialized registry schema before serving requests.
        if dispatcher is None: dispatcher=Dispatcher(Journal(settings.db),channel)
        return dispatcher
    @app.get('/api/v1/d1/context')
    async def context(request: Request):
        authorized(request)
        try: return await channel.context()
        except (OSError,TimeoutError,ValueError,KeyError,TypeError): raise HTTPException(503,'simulator command channel unavailable')
    @app.post('/api/v1/d1/commands')
    async def submit(request: Request):
        authorized(request)
        if request.headers.get('content-type','').split(';')[0]!='application/json': raise HTTPException(415,'JSON required')
        size=request.headers.get('content-length','')
        if not size.isdecimal() or int(size)>MAX_BYTES: raise HTTPException(413,'bounded JSON required')
        try:
            body=bytearray()
            async for part in request.stream():
                body.extend(part)
                if len(body)>MAX_BYTES: raise HTTPException(413,'bounded JSON required')
            cmd=validate(decode(bytes(body)))
            return await service().submit(cmd)
        except (ValueError,TypeError,RecursionError) as exc: raise HTTPException(409 if str(exc)=='ID_CONFLICT' else 422,'ID_CONFLICT' if str(exc)=='ID_CONFLICT' else 'invalid command')
        except OverflowError: raise HTTPException(429,'dispatcher queue full')
    @app.get('/api/v1/d1/commands/{command_id}')
    async def status(command_id: str,request: Request):
        authorized(request)
        if not identifier(command_id): raise HTTPException(422,'invalid command id')
        row=await asyncio.to_thread(service().journal.get,command_id)
        if row is None: raise HTTPException(404,'command not found')
        return row
    from .operator_workspace import install_workspace
    install_workspace(app,settings,channel,service)


async def heartbeat_loop():
    """Independent trusted local backend liveness; does not extend individual leases."""
    access=os.environ.get('REFLUX_D1_ACCESS')
    if not access or not os.environ.get('REFLUX_D2_POLICY'):return
    channel=Channel(access)
    while True:
        try:
            async with channel.exchange({'op':'heartbeat'}) as reader:
                row=await channel.read(reader)
                if row!={'kind':'heartbeat','status':'OK'}:raise ValueError('invalid heartbeat')
        except (OSError,TimeoutError,ValueError,KeyError,TypeError):pass
        await asyncio.sleep(.4)
