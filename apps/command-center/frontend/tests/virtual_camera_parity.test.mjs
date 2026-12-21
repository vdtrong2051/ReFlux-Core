import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  computeFovVDeg,
  evaluateVirtualCamera,
  offsetGeoByEnu,
  projectClippedBboxEnu,
  resolveVirtualCameraPose,
} from '../../../../shared/camera/virtual_camera.ts';

const here = path.dirname(fileURLToPath(import.meta.url));
const vectorsPath = path.resolve(here, '../../../../shared/camera/test_vectors.json');
const vectors = JSON.parse(fs.readFileSync(vectorsPath, 'utf-8'));

test('all 17 shared convex projection/clipping vectors match independent analytical/containment oracle', () => {
  for (const c of vectors.cases) {
    const camCfg = c.camera;
    const boxCfg = c.box;
    const aspect = camCfg.width / camCfg.height;
    const pose = {
      camera_id: 'vec-cam',
      device_type: 'FIXED_CAMERA',
      mode: 'FIXED_CCTV',
      run_id: 'r1',
      map_id: 'm01',
      map_revision: 'rev1',
      parent_uav_id: null,
      position_wgs84: [108.22, 16.06, 8],
      orientation_deg: camCfg.ori,
      fov_h_deg: camCfg.fov_h,
      fov_v_deg: computeFovVDeg(camCfg.fov_h, aspect),
      aspect,
      near_m: camCfg.near,
      far_m: camCfg.far,
      timestamp_sim_ms: 1000,
      freshness_s: 0,
      availability: 'AVAILABLE',
      reason: 'OK',
      local_transform: { offset_body_m: [0, 0, 0], offset_enu_m: [0, 0, 0], pitch_deg: camCfg.ori[1], roll_deg: camCfg.ori[2], heading_offset_deg: 0 },
    };
    const relEnu = [
      boxCfg.base[0] - camCfg.pos[0],
      boxCfg.base[1] - camCfg.pos[1],
      boxCfg.base[2] - camCfg.pos[2],
    ];
    const res = projectClippedBboxEnu(pose, relEnu, boxCfg.heading_deg, boxCfg.dims, camCfg.width, camCfg.height);
    if (!c.expect_visible) {
      assert.equal(res, null, `${c.id}: expected hidden`);
      continue;
    }
    assert.ok(res !== null, `${c.id}: expected visible`);
    if (c.expect_near_clipped !== null) {
      assert.equal(res.near_clipped, c.expect_near_clipped, `${c.id}: near_clipped mismatch`);
    }
    if (c.expect_viewport_clipped !== null) {
      assert.equal(res.viewport_clipped, c.expect_viewport_clipped, `${c.id}: viewport_clipped mismatch`);
    }
    const [u0, v0, u1, v1] = res.bbox_uv;
    assert.ok(u0 >= 0 && u0 <= u1 && u1 <= 1, `${c.id}: invalid u range`);
    assert.ok(v0 >= 0 && v0 <= v1 && v1 <= 1, `${c.id}: invalid v range`);
    assert.ok(res.bbox_px.every(Number.isFinite), `${c.id}: non-finite bbox_px`);
    if (c.oracle_bbox_px) {
      const err = Math.max(...res.bbox_px.map((v, i) => Math.abs(v - c.oracle_bbox_px[i])));
      assert.ok(err <= 3.0, `${c.id}: actual=${JSON.stringify(res.bbox_px)} oracle=${JSON.stringify(c.oracle_bbox_px)} err=${err.toFixed(3)}px`);
    }
  }
});

test('evaluateVirtualCamera detects vehicles whose center is outside viewport or behind near plane', () => {
  const camGeo = [108.22, 16.06, 2];
  const pose = resolveVirtualCameraPose({
    camera_id: 'cam-nc',
    device_type: 'FIXED_CAMERA',
    mode: 'FIXED_CCTV',
    run_id: 'r1',
    map_id: 'm01',
    map_revision: 'rev1',
    parent_uav_id: null,
    configured_geo: camGeo,
    configured_orientation_deg: [0, 0, 0],
    fov_h_deg: 60,
    near_m: 0.5,
    range_m: 120,
    connectivity_state: 'ONLINE',
    now_sim_ms: 1000,
    sample_sim_ms: 1000,
  });
  const ev = evaluateVirtualCamera(
    pose,
    [
      { id: 'v-center-out', type_id: 'bus', geo: offsetGeoByEnu(camGeo, [14.5, 20.0, -1.5]), heading_deg: 90 },
      { id: 'v-center-behind', type_id: 'bus', geo: offsetGeoByEnu(camGeo, [0.0, -2.0, -1.5]), heading_deg: 0 },
    ],
    [],
    { geometryAvailable: true, width: 1280, height: 720 },
  );
  const ids = new Set(ev.detections.map((d) => d.id));
  assert.ok(ids.has('v-center-out'), 'center-outside bus with visible front half must be detected');
  assert.ok(ids.has('v-center-behind'), 'center-behind near-plane bus with visible front half must be detected');
});

test('unknown connectivity, missing pose, and delayed freshness integrity', () => {
  const unk = resolveVirtualCameraPose({
    camera_id: 'c-unk',
    device_type: 'FIXED_CAMERA',
    mode: 'FIXED_CCTV',
    run_id: 'r1',
    map_id: 'm01',
    map_revision: 'rev1',
    parent_uav_id: null,
    configured_geo: [108.22, 16.06, 8],
    configured_orientation_deg: [0, -15, 0],
    now_sim_ms: 5000,
    sample_sim_ms: 5000,
  });
  assert.equal(unk.availability, 'UNAVAILABLE');
  assert.equal(unk.reason, 'CONNECTIVITY_UNKNOWN');

  const noGeo = resolveVirtualCameraPose({
    camera_id: 'c-nogeo',
    device_type: 'FIXED_CAMERA',
    mode: 'FIXED_CCTV',
    run_id: 'r1',
    map_id: 'm01',
    map_revision: 'rev1',
    parent_uav_id: null,
    configured_geo: null,
    configured_orientation_deg: [0, -15, 0],
    connectivity_state: 'ONLINE',
    now_sim_ms: 5000,
    sample_sim_ms: 5000,
  });
  assert.equal(noGeo.availability, 'UNAVAILABLE');
  assert.equal(noGeo.reason, 'INVALID_OR_MISSING_POSE');

  const delayed = resolveVirtualCameraPose({
    camera_id: 'c-delay',
    device_type: 'FIXED_CAMERA',
    mode: 'FIXED_CCTV',
    run_id: 'r1',
    map_id: 'm01',
    map_revision: 'rev1',
    parent_uav_id: null,
    configured_geo: [108.22, 16.06, 8],
    configured_orientation_deg: [0, -15, 0],
    connectivity_state: 'ONLINE',
    now_sim_ms: 12500,
    sample_sim_ms: 11200,
    max_age_s: 5,
  });
  assert.equal(delayed.availability, 'AVAILABLE');
  assert.equal(delayed.freshness_s, 1.3);

  const stale = resolveVirtualCameraPose({
    camera_id: 'c-stale',
    device_type: 'FIXED_CAMERA',
    mode: 'FIXED_CCTV',
    run_id: 'r1',
    map_id: 'm01',
    map_revision: 'rev1',
    parent_uav_id: null,
    configured_geo: [108.22, 16.06, 8],
    configured_orientation_deg: [0, -15, 0],
    connectivity_state: 'ONLINE',
    now_sim_ms: 20000,
    sample_sim_ms: 12000,
    max_age_s: 5,
  });
  assert.equal(stale.availability, 'STALE');
  assert.equal(stale.freshness_s, 8);
});
