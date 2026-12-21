import test from 'node:test';
import assert from 'node:assert/strict';
import {
  computeObservationFreshnessS,
  mergeObservationPacket,
  resolveVirtualCameraPose,
} from '../../../../shared/camera/virtual_camera.ts';

test('latest-valid observation selection is order-independent and monotonic', () => {
  const packets = [
    { device_id: 'cam-1', run_id: 'r1', sample_sim_ms: 1000, seq: 1, status: 'AVAILABLE' },
    { device_id: 'cam-1', run_id: 'r1', sample_sim_ms: 3000, seq: 3, status: 'AVAILABLE' },
    { device_id: 'cam-1', run_id: 'r1', sample_sim_ms: 2000, seq: 2, status: 'AVAILABLE' },
    { device_id: 'cam-1', run_id: 'r1', sample_sim_ms: 3000, seq: 3, status: 'AVAILABLE' }, // duplicate
  ];
  const cache = new Map();
  for (const p of packets) mergeObservationPacket(cache, p, 'r1', 'rev1', 100);
  assert.equal(cache.get('cam-1').sample_sim_ms, 3000);
  assert.equal(cache.get('cam-1').seq, 3);
  assert.equal(cache.get('cam-1').status, 'AVAILABLE');

  // Out-of-order older packet must NEVER overwrite newer
  const staleRes = mergeObservationPacket(
    cache,
    { device_id: 'cam-1', run_id: 'r1', sample_sim_ms: 2500, seq: 9, status: 'AVAILABLE' },
    'r1',
    'rev1',
    200,
  );
  assert.equal(staleRes.accepted, false);
  assert.equal(staleRes.reason, 'STALE_SAMPLE_SIM_MS');
  assert.equal(cache.get('cam-1').sample_sim_ms, 3000);
});

test('newer UNAVAILABLE invalidates older AVAILABLE and cross-run packets are rejected', () => {
  const cache = new Map();
  mergeObservationPacket(cache, { device_id: 'cam-1', run_id: 'r1', sample_sim_ms: 5000, seq: 5, status: 'AVAILABLE' }, 'r1', 'rev1');
  assert.equal(cache.get('cam-1').status, 'AVAILABLE');

  // Cross-run leak rejected
  const crossRun = mergeObservationPacket(cache, { device_id: 'cam-1', run_id: 'r2', sample_sim_ms: 9999, seq: 99, status: 'UNAVAILABLE' }, 'r1', 'rev1');
  assert.equal(crossRun.accepted, false);
  assert.equal(crossRun.reason, 'RUN_ID_MISMATCH');
  assert.equal(cache.get('cam-1').status, 'AVAILABLE');

  // Newer UNAVAILABLE on same run invalidates older AVAILABLE
  const unavail = mergeObservationPacket(cache, { device_id: 'cam-1', run_id: 'r1', sample_sim_ms: 6000, seq: 6, status: 'UNAVAILABLE', reason: 'SENSOR_OFFLINE' }, 'r1', 'rev1');
  assert.equal(unavail.accepted, true);
  assert.equal(cache.get('cam-1').status, 'UNAVAILABLE');
  assert.equal(cache.get('cam-1').reason, 'SENSOR_OFFLINE');
});

test('timestamp separation preserves missing null and unclamped negative freshness', () => {
  assert.equal(computeObservationFreshnessS(10000, null), null);
  assert.equal(computeObservationFreshnessS(null, 5000), null);
  assert.equal(computeObservationFreshnessS(10000, 8800), 1.2);
  // Must NOT clamp negative freshness to zero
  assert.equal(computeObservationFreshnessS(10000, 10400), -0.4);
});

test('missing altitude or orientation fails closed without fabricating defaults', () => {
  const noAlt = resolveVirtualCameraPose({
    camera_id: 'c-no-alt',
    device_type: 'FIXED_CAMERA',
    mode: 'FIXED_CCTV',
    run_id: 'r1',
    map_id: 'm01',
    map_revision: 'rev1',
    parent_uav_id: null,
    configured_geo: [108.22, 16.06, NaN],
    configured_orientation_deg: [90, -20, 0],
    connectivity_state: 'ONLINE',
    now_sim_ms: 1000,
    sample_sim_ms: 1000,
  });
  assert.equal(noAlt.availability, 'UNAVAILABLE');
  assert.equal(noAlt.reason, 'INVALID_OR_MISSING_POSE');

  const noOri = resolveVirtualCameraPose({
    camera_id: 'c-no-ori',
    device_type: 'FIXED_CAMERA',
    mode: 'FIXED_CCTV',
    run_id: 'r1',
    map_id: 'm01',
    map_revision: 'rev1',
    parent_uav_id: null,
    configured_geo: [108.22, 16.06, 8],
    configured_orientation_deg: null,
    connectivity_state: 'ONLINE',
    now_sim_ms: 1000,
    sample_sim_ms: 1000,
  });
  assert.equal(noOri.availability, 'UNAVAILABLE');
  assert.equal(noOri.reason, 'INVALID_OR_MISSING_ORIENTATION');
});
