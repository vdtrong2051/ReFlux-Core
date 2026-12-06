"""Validated single-slot read model and independent reconnecting adapter."""
import asyncio
import collections
import logging
import time
from shared.contracts.observer_v1 import decode, digest, identity, integer, number, require, MAX_BYTES, MAX_VEHICLES, STARTUP_TIMEOUT_S
from shared.contracts.map_transfer import MapAssembler

LOG = logging.getLogger(__name__)


class ReadModel:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.connected = False
        self.ever = False
        self.map = self.pending_map = self.frame = self.message = None
        self.last_heartbeat = self.last_frame = None
        self.startup_since = None
        self.received_ms = None
        self.seq = -1
        self.retired = set()
        self.run = None
        self.gaps = self.rejected = 0
        self.metrics = None
        self.lanes = set()
        self.error = None
        self.changed = asyncio.Event()

    def notify(self):
        self.changed.set()
        self.changed = asyncio.Event()

    def connect(self):
        self.connected = self.ever = True
        self.pending_map = self.map = self.message = self.frame = self.metrics = None
        self.seq = -1
        self.last_heartbeat = self.last_frame = None
        self.startup_since = None
        self.run = None
        self.retired.clear()
        self.error = None
        self.received_ms = None
        self.gaps = 0
        self.lanes = set()
        self.notify()

    def disconnect(self, error=None):
        self.connected = False
        self.error = error
        self.notify()

    def accept(self, m):
        try:
            self._accept(m)
        except (ValueError, KeyError, TypeError, OverflowError, AttributeError):
            self.rejected += 1
            raise ValueError('invalid observation') from None

    def _accept(self, m):
        require(self.connected and type(m['schema_version']) is int and m['schema_version']==1, 'version')
        require(isinstance(m['session_id'], str) and 0<len(m['session_id'])<=128, 'session')
        if m['kind']=='observer_map':
            c=m['canonical']
            require(c['schema_version']==1 and (c['map_id'],c['revision'])==identity(m)[:2], 'map identity')
            require(digest(c)==m['map_hash'], 'map hash')
            require(isinstance(m['geometry_hash'],str) and len(m['geometry_hash'])==64, 'geometry hash')
            lanes=[x['lane_id'] for x in c['lanes']]
            require(len(lanes)==len(set(lanes)) and bool(lanes), 'lanes')
            require(all(isinstance(x,str) for x in lanes), 'lane IDs')
            require(isinstance(m['signal_heads'],list), 'signal heads')
            if self.message:
                require(m['session_id']==self.message['session_id'], 'session changed')
            self.pending_map=m
            return
        require(m['kind']=='observation' and integer(m['seq']) and m['seq']>=self.seq, 'sequence')
        candidate=self.pending_map or self.map
        require(candidate is not None and identity(candidate)==identity(m) and candidate['session_id']==m['session_id'], 'map/session mismatch')
        require(number(m['heartbeat_ms']), 'heartbeat')
        status=m['status']; f=m['frame']; run=m['run_id']; tick=m['tick']
        require(status in ('NEW','STOPPED','RUNNING','PAUSED','FAILED'), 'status')
        initializing=m.get('initializing',False)
        require(type(initializing) is bool and (not initializing or (status=='RUNNING' and type(tick) is int and tick==0)), 'initialization marker')
        # v1 observers without the additive marker retain their original freshness semantics.
        now=self.clock()
        if m['seq']==self.seq:
            require(self.message is not None and all(m[k]==self.message[k] for k in ('status','run_id','tick','session_id')) and f==self.frame and identity(m)==identity(self.message) and initializing==self.message.get('initializing',False), 'conflicting repeat')
            self.last_heartbeat=now
            return
        lanes={x['lane_id'] for x in candidate['canonical']['lanes']} if candidate is not self.map else self.lanes
        fresh=False; metrics=None; gap=0
        if status in ('RUNNING','PAUSED'):
            require(isinstance(f,dict) and f['schema_version']==1 and f['kind']=='render_snapshot' and f['source']=='SUMO', 'frame')
            require(identity(f)==identity(m) and f['run_id']==run and f['tick']==tick and integer(tick), 'frame identity')
            require(isinstance(run,str) and 0<len(run)<=128 and run not in self.retired, 'retired run')
            require(integer(f['step_ms']) and f['step_ms']>0 and f['simulation_ms']==tick*f['step_ms'] and number(f['sent_ms']), 'clock')
            if run==self.run:
                require(self.frame is not None and tick>=self.frame['tick'] and identity(f)==identity(self.frame), 'old tick or changed map')
                if tick==self.frame['tick']:
                    require(f==self.frame, 'conflicting tick')
                    if status==self.message['status']:
                        require(initializing==self.message.get('initializing',False), 'conflicting initialization marker')
                else:
                    gap=tick-self.frame['tick']-1
            else:
                # A full latest snapshot can bootstrap a late observer at a nonzero tick.
                require(len(self.retired)<10000, 'session run budget')
            fresh=run!=self.run or self.frame is None or tick!=self.frame['tick']
            if fresh:
                metrics=self._metrics(f,lanes,candidate['signal_heads'])
            else:
                metrics=self.metrics
        else:
            require(f is None and run is None and tick is None, 'inactive frame')
        # Commit atomically only after all checks. Same-run tick-zero repeats must
        # not extend the startup deadline. A genuine pause/resume or reset starts a new wait.
        if initializing:
            if self.startup_since is None or run!=self.run:self.startup_since=now
        else:self.startup_since=None
        if self.run is not None and self.run!=run:
            self.retired.add(self.run)
        self.map=candidate;self.pending_map=None;self.lanes=lanes;self.run=run
        self.seq=m['seq'];self.message=m;self.frame=f;self.metrics=metrics
        self.last_heartbeat=now;self.gaps+=gap
        if fresh:
            self.last_frame=now;self.received_ms=time.time_ns()/1e6
        elif f is None:
            self.last_frame=self.received_ms=None
        self.notify()

    @staticmethod
    def _metrics(f,lanes,heads):
        if 'c2_event' in f:
            e=f['c2_event'];require(isinstance(e,dict) and set(e)=={'case','arm','phase','start_s','end_s','active_s','restored_s','lanes'},'C2 event fields')
            require(e['case'] in ('urban','construction','diff','flood','highway','demo') and e['arm'] in ('b0','event') and e['phase'] in ('BASELINE','WAITING','DRAINING','ACTIVE','RESTORED'),'C2 event status')
            require((e['arm']=='b0')==(e['phase']=='BASELINE'),'C2 arm/status')
            require(integer(e['start_s']) and integer(e['end_s']) and 0<e['start_s']<e['end_s']<=7200,'C2 event times')
            require(all(e[k] is None or (number(e[k]) and 0<=e[k]<=7200) for k in ('active_s','restored_s')),'C2 readback times')
            require(isinstance(e['lanes'],list) and 0<len(e['lanes'])<=64 and all(isinstance(x,str) and x in lanes and not x.startswith(':') for x in e['lanes']) and len(set(e['lanes']))==len(e['lanes']),'C2 target lanes')
        rows=f['vehicles']; require(isinstance(rows,list) and len(rows)<=MAX_VEHICLES, 'vehicles bound')
        seen=set(); types=collections.Counter(); by_lane=collections.Counter(); speed=0.; stopped=0
        for v in rows:
            require(isinstance(v['id'],str) and v['id'] not in seen and v['lane_id'] in lanes and isinstance(v['type_id'],str), 'vehicle ID/lane')
            require(number(v['speed_mps']) and v['speed_mps']>=0 and number(v['length_m']) and v['length_m']>0 and number(v['yaw']), 'vehicle numbers')
            for k in ('front','centre'):
                xyz=v[k]
                require(isinstance(xyz,list) and len(xyz)==3 and number(xyz[0]) and number(xyz[1]) and number(xyz[2]), 'position')
            seen.add(v['id']);types[v['type_id']]+=1;by_lane[v['lane_id']]+=1;speed+=v['speed_mps'];stopped+=v['speed_mps']<.1
        signals={}
        for s in f['signals']:
            require(isinstance(s['id'],str) and s['id'] not in signals and integer(s['phase']) and isinstance(s['state'],str) and bool(s['state']), 'signal')
            signals[s['id']]=s['state']
        links={}
        for h in heads:
            require(h['tls'] in signals and integer(h['index']) and h['index']<len(signals[h['tls']]), 'signal index')
            links[h['id']]=signals[h['tls']][h['index']]
        return dict(source='SUMO',tick=f['tick'],run_id=f['run_id'],vehicle_count=len(rows),mean_speed_mps=speed/len(rows) if rows else None,
                    stopped_count=stopped,stopped_below_mps=.1,by_type=dict(types),by_lane=dict(by_lane),signal_links=links)

    def status(self):
        now=self.clock(); hb=None if self.last_heartbeat is None else now-self.last_heartbeat
        age=None if self.last_frame is None else now-self.last_frame
        if not self.connected: state='Disconnected' if self.ever else 'Standby'
        elif hb is not None and hb>3: state='Disconnected'
        elif self.message is None: state='Resynchronizing'
        elif self.message['status']=='FAILED': state='Error'
        elif self.startup_since is not None:
            # Tick zero is a validated but not yet advancing clock. Do not claim Running/fresh.
            # A blocked owner may be registering initial TraCI subscriptions; bound the wait
            # independently of heartbeat repeats. Offline detection above remains unchanged.
            state='Resynchronizing' if now-self.startup_since<=STARTUP_TIMEOUT_S else 'Stale'
        elif hb>1 or (self.message['status']=='RUNNING' and (age is None or age>1)): state='Stale'
        else: state={'RUNNING':'Running','PAUSED':'Paused','NEW':'Connected','STOPPED':'Connected'}[self.message['status']]
        return dict(state=state, heartbeat_age_ms=None if hb is None else hb*1000,frame_age_ms=None if age is None else age*1000,
                    fresh=state in ('Running','Paused'),startup_age_ms=None if self.startup_since is None else (now-self.startup_since)*1000,session_id=self.message['session_id'] if self.message else None,
                    map_id=self.map['map_id'] if self.map else None,run_id=self.run,tick=self.frame['tick'] if self.frame else None,
                    gaps=self.gaps,rejected=self.rejected,received_ms=self.received_ms,error=self.error)


async def follow(model, uri):
    from websockets.asyncio.client import connect
    while True:
        try:
            async with connect(uri,open_timeout=1,close_timeout=1,max_size=MAX_BYTES,max_queue=1,compression=None,proxy=None) as ws:
                model.connect()
                assembler=MapAssembler()
                while True:
                    raw=await asyncio.wait_for(ws.recv(),3)
                    message=assembler.accept(raw)
                    if message is not None:model.accept(message)
        except asyncio.CancelledError:
            model.disconnect();raise
        except Exception as exc:
            model.disconnect(type(exc).__name__ if model.ever else None)
            await asyncio.sleep(.5)
