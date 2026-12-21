/**
 * OC-06D.Fix01 F2 — Deterministic SessionClient isolation & stale telemetry rejection test.
 * Tests delayed old-session snapshot, delta, event, expired REST command, and outdated response.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import { execSync } from 'node:child_process';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../..');
const setupRoot = process.env.REFLUX_SETUP_ROOT || path.resolve(repoRoot, '..', '_setup_ReFlux');
const cacheDir = path.join(setupRoot, 'Cache', 'test_sc');
fs.mkdirSync(cacheDir, { recursive: true });
const outFlagIdx = process.argv.indexOf('--out');
const outFile = outFlagIdx >= 0 && process.argv[outFlagIdx + 1]
  ? path.resolve(process.argv[outFlagIdx + 1])
  : (process.env.REFLUX_SESSION_ISOLATION_OUT || path.join(cacheDir, 'SESSION_ISOLATION_RESULTS.json'));

execSync(
  `npx tsc "${path.join(repoRoot, 'shared/ui/sessionClient.ts')}" --target ES2022 --module CommonJS --moduleResolution node --outDir "${cacheDir}" --skipLibCheck`,
  { cwd: path.join(repoRoot, 'apps/urban-simulator/frontend'), stdio: 'pipe' },
);

const require = createRequire(import.meta.url);
const { SessionClient } = require(path.join(cacheDir, 'ui/sessionClient.js'));

// Stub minimal browser globals
globalThis.window = {
  location: { hash: '', pathname: '/urban', search: '' },
  history: { replaceState() {} },
  setInterval: () => 0,
  clearInterval() {},
  setTimeout: () => 0,
  clearTimeout() {},
};
globalThis.location = { protocol: 'http:', host: '127.0.0.1:8767' };
globalThis.performance = { now: () => 100 };

async function run() {
  const c = new SessionClient({ app: 'urban', channels: ['session', 'traffic', 'events'] });
  const sent = [];
  c.socket = { readyState: 1, send: (d) => sent.push(JSON.parse(d)), close() {} };

  // 1. Initial M01 snapshot (run-m01, sent_ms=1000)
  c.applyEnvelope({
    protocol: 2, kind: 'snapshot', seq: 1, base_seq: 0,
    run_id: 'run-m01', map_revision: 'rev-m01', sent_ms: 1000,
    payload: {
      session: { status: 'RUNNING', run_id: 'run-m01', tick: 10, simulation_ms: 5000 },
      traffic: [{ vehicle_id: 'm01_v1', type_id: 'car', lane_id: 'l1', speed_mps: 5, position: [108, 16, 0] }],
      signals: [], uavs: [], events: [{ id: 'ev-m01' }],
    },
  });
  assert.equal(c.getSnapshot().runId, 'run-m01');
  assert.equal(c.getSnapshot().vehicles.size, 1);

  // 2. Switch to M02 snapshot (run-m02, sent_ms=2000) — must clear M01 entities & expire run-m01
  c.applyEnvelope({
    protocol: 2, kind: 'snapshot', seq: 1, base_seq: 0,
    run_id: 'run-m02', map_revision: 'rev-m02', sent_ms: 2000,
    payload: {
      session: { status: 'RUNNING', run_id: 'run-m02', tick: 1, simulation_ms: 500 },
      traffic: [{ vehicle_id: 'm02_v1', type_id: 'car', lane_id: 'l2', speed_mps: 6, position: [108.2, 16.0, 0] }],
      signals: [], uavs: [], events: [],
    },
  });
  assert.equal(c.getSnapshot().runId, 'run-m02');
  assert.equal(c.getSnapshot().vehicles.has('m01_v1'), false);
  assert.equal(c.getSnapshot().vehicles.has('m02_v1'), true);
  assert.equal(c.getSnapshot().events.length, 0);
  const genAfterSwitch = c.getSnapshot().runGeneration;

  // 3. Delayed old-session snapshot (run-m01, sent_ms=1500) -> MUST be rejected!
  const disc0 = c.getSnapshot().discardedStale;
  c.applyEnvelope({
    protocol: 2, kind: 'snapshot', seq: 9, base_seq: 0,
    run_id: 'run-m01', map_revision: 'rev-m01', sent_ms: 1500,
    payload: { traffic: [{ vehicle_id: 'm01_ghost', type_id: 'car', lane_id: 'l1', speed_mps: 5, position: [0, 0, 0] }] },
  });
  assert.equal(c.getSnapshot().runId, 'run-m02');
  assert.equal(c.getSnapshot().vehicles.has('m01_ghost'), false);
  assert.ok(c.getSnapshot().discardedStale > disc0);

  // 4. Delayed old-session delta -> MUST be rejected!
  const disc1 = c.getSnapshot().discardedStale;
  c.applyEnvelope({
    protocol: 2, kind: 'delta', seq: 2, base_seq: 1,
    run_id: 'run-m01', map_revision: 'rev-m01', sent_ms: 2100,
    payload: { traffic: { upsert: [{ vehicle_id: 'm01_delta_ghost', type_id: 'car', lane_id: 'l1', speed_mps: 5, position: [0, 0, 0] }] } },
  });
  assert.equal(c.getSnapshot().vehicles.has('m01_delta_ghost'), false);
  assert.ok(c.getSnapshot().discardedStale > disc1);

  // 5. Delayed old-session reliable event -> MUST be rejected!
  const rel0 = c.getSnapshot().reliableEvents.length;
  c.applyEnvelope({
    protocol: 2, kind: 'event', seq: 3, base_seq: 2,
    run_id: 'run-m01', map_revision: 'rev-m01', sent_ms: 2200,
    payload: { event_kind: 'OLD_RUN_EVENT', run_id: 'run-m01', at_ms: 2200 },
  });
  assert.equal(c.getSnapshot().reliableEvents.length, rel0);

  // 6. Command targeting expired run-m01 -> MUST be rejected locally!
  await assert.rejects(
    () => c.requestJson('/api/v1/events/managed', { method: 'POST', body: '{}', expectedRunId: 'run-m01' }),
    /RUN_EXPIRED_LOCAL/,
  );

  // 7. Outdated async REST response when run switches mid-flight -> MUST be discarded!
  globalThis.fetch = async () => {
    // Simulate run switch occurring while REST request was in flight
    c.applyEnvelope({
      protocol: 2, kind: 'snapshot', seq: 1, base_seq: 0,
      run_id: 'run-m03', map_revision: 'rev-m03', sent_ms: 3000,
      payload: { session: { status: 'READY', run_id: 'run-m03', tick: 0, simulation_ms: 0 }, traffic: [], signals: [], uavs: [], events: [] },
    });
    return { ok: true, json: async () => ({ stale: true }) };
  };
  await assert.rejects(
    () => c.requestJson('/api/v1/events/managed', { method: 'GET', expectedRunId: 'run-m02' }),
    /STALE_RESPONSE_DISCARDED/,
  );

  const summary = {
    schema_version: 1,
    generated_at_utc: new Date().toISOString(),
    checks: {
      switch_clears_old_entities: true,
      delayed_snapshot_rejected: true,
      delayed_delta_rejected: true,
      delayed_event_rejected: true,
      expired_run_command_rejected: true,
      outdated_async_response_discarded: true,
    },
    discarded_stale_count: c.getSnapshot().discardedStale,
    run_generation_final: c.getSnapshot().runGeneration,
    run_generation_after_m02: genAfterSwitch,
  };
  fs.mkdirSync(path.dirname(outFile), { recursive: true });
  fs.writeFileSync(outFile, JSON.stringify(summary, null, 2), 'utf-8');
  console.log('[SESSION ISOLATION] PASS:', JSON.stringify(summary.checks), 'out=', outFile);
}

run().catch((e) => { console.error(e); process.exit(1); });
