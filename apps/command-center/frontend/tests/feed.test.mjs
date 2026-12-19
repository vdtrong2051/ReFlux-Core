
import test from 'node:test';
import assert from 'node:assert/strict';

globalThis.location = {
  search: '?acceptance=1',
  protocol: 'http:',
  host: '127.0.0.1:8767'
};

const { Feed, probe } = await import('../src/transport.ts');

const { SessionClient } = await import(
  '../../../../shared/ui/sessionClient.ts'
);

function client() {
  return new SessionClient({
    app: 'command',
    channels: ['session', 'traffic', 'events']
  });
}

function snapshot(
  seq,
  run = 'r',
  rev = 'm1',
  status = 'RUNNING'
) {
  return {
    protocol: 2,
    kind: 'snapshot',
    seq,
    base_seq: 0,
    run_id: run,
    map_revision: rev,
    sent_ms: Date.now(),
    payload: {
      session: {
        run_id: run,
        map_id: rev,
        tick: seq,
        status
      },
      traffic: [{ vehicle_id: run }],
      events: [{ id: run }]
    }
  };
}

test('heartbeat preserves paused session', () => {
  const c = client();

  c.applyEnvelope(snapshot(1, 'r', 'm1', 'PAUSED'));
  const before = c.getSnapshot();

  c.applyEnvelope({
    ...snapshot(2),
    kind: 'heartbeat',
    payload: {}
  });

  const after = c.getSnapshot();

  assert.equal(after.session, before.session);
  assert.equal(after.vehicles, before.vehicles);
  assert.equal(after.stateSeq, before.stateSeq);
  assert.equal(after.session.status, 'PAUSED');
  assert.equal(after.stale, false);
  assert.ok(Number.isFinite(after.latencyMs));
});

test('run reset rejects expired telemetry', () => {
  const c = client();

  c.applyEnvelope(snapshot(3));
  c.applyEnvelope(snapshot(1, 'new', 'm2'));

  for (const kind of ['snapshot', 'delta', 'event']) {
    c.applyEnvelope({
      ...snapshot(4),
      kind
    });
  }

  const s = c.getSnapshot();

  assert.equal(s.runId, 'new');
  assert.equal(s.vehicles.has('r'), false);
  assert.equal(s.vehicles.has('new'), true);
  assert.deepEqual(s.events, [{ id: 'new' }]);
  assert.equal(s.reliableEvents.length, 0);
  assert.equal(s.discardedStale, 3);
});

test('sequence gap requests resync', () => {
  const c = client();

  let requests = 0;
  c.requestResync = () => { requests++; };

  c.applyEnvelope(snapshot(1));

  c.applyEnvelope({
    ...snapshot(4),
    kind: 'delta',
    base_seq: 3,
    payload: {}
  });

  assert.equal(c.getSnapshot().gaps, 1);
  assert.equal(c.getSnapshot().stateSeq, 1);
  assert.equal(requests, 1);

  c.applyEnvelope({
    ...snapshot(4),
    kind: 'resync_required'
  });

  assert.equal(c.getSnapshot().stateSeq, 4);
});

test('mismatched map delta is rejected', () => {
  const c = client();

  c.applyEnvelope(snapshot(1));

  c.applyEnvelope({
    ...snapshot(2, 'r', 'm2'),
    kind: 'delta',
    base_seq: 1,
    payload: {}
  });

  const s = c.getSnapshot();

  assert.equal(s.mapRevision, 'm1');
  assert.equal(s.vehicles.size, 0);
  assert.equal(s.discardedStale, 1);
});

test('expired REST command is rejected', async () => {
  const c = client();

  c.applyEnvelope(snapshot(1, 'new'));

  await assert.rejects(
    c.requestJson('/api/v1/events/managed', {
      method: 'POST',
      expectedRunId: 'old'
    }),
    /RUN_EXPIRED_LOCAL/
  );
});

test('Feed initial state and probe reset', () => {
  const f = new Feed();

  assert.equal(f.get().frame, null);
  assert.equal(f.get().metrics, null);
  assert.equal(f.get().status.fresh, false);

  probe.reset();

  probe.receipts.push({
    session: 's',
    run: 'r',
    tick: 1,
    receipt_ms: 1
  });

  assert.equal(probe.receipts.length, 1);
  assert.equal(probe.rows.length, 0);

  probe.reset();

  assert.equal(probe.receipts.length, 0);
  assert.equal(probe.interruptions.length, 0);
});
