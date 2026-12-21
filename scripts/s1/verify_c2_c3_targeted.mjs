/**
 * Targeted C2 (M02 real UAV FPV/Nadir >=3 airborne samples) + C3 (M01 positive live detection
 * -> authorized backend camera_failure -> cleared -> restore) verifier.
 * Zero production code modified; reuses canonical authorized API & Command Center UI.
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../..');
const setupRoot = process.env.REFLUX_SETUP_ROOT || path.resolve(repoRoot, '..', '_setup_ReFlux');
const require = createRequire(import.meta.url);
const { chromium } = require(path.join(repoRoot, 'apps/urban-simulator/frontend/node_modules/playwright-core'));

const OUT_DIR = path.join(setupRoot, 'Evidence', 'Active', 'OC-06G.0-Fix01');
const RAW_DIR = path.join(OUT_DIR, 'RAW_RESULTS');
const SHOT_DIR = path.join(OUT_DIR, 'SCREENSHOTS');
const BASE_URL = 'http://127.0.0.1:8767';
const EDGE_PATH = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const ACTIVE_MARKER = path.join(setupRoot, 'Environment', 'config', 's1-active.json');
const t0 = Date.now();
const log = (m) => console.log(`[+${((Date.now() - t0) / 1000).toFixed(1)}s] ${m}`);

async function issueTicket(token, app, role = 'ADMIN') {
  const r = await fetch(`${BASE_URL}/api/v1/auth/issue-bootstrap`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Reflux-Token': token },
    body: JSON.stringify({ app, role, ttl_s: 180 }),
  });
  if (!r.ok) throw new Error(`ISSUE_BOOTSTRAP_${r.status}:${await r.text()}`);
  return (await r.json()).ticket;
}

async function waitForRunning(authHdr, timeoutMs = 45000) {
  const dl = Date.now() + timeoutMs;
  while (Date.now() < dl) {
    const body = await fetch(`${BASE_URL}/api/v1/session`, { headers: authHdr }).then((r) => r.json()).catch(() => ({}));
    const st = body.session || body;
    if (st.status === 'RUNNING') {
      const obs = await fetch(`${BASE_URL}/api/v1/infrastructure/observations?kind=FIXED_CAMERA&limit=1`, { headers: authHdr }).catch(() => null);
      if (obs && obs.ok) return st;
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error('WAIT_RUNNING_TIMEOUT');
}

async function run() {
  const marker = JSON.parse(fs.readFileSync(ACTIVE_MARKER, 'utf-8'));
  const adminToken = marker.token;
  const authHdr = { 'Content-Type': 'application/json', 'X-Reflux-Token': adminToken };

  const edgeDir = path.join(setupRoot, 'Cache', `reflux_c2c3_${Date.now()}`);
  fs.mkdirSync(edgeDir, { recursive: true });
  const context = await chromium.launchPersistentContext(edgeDir, {
    executablePath: EDGE_PATH,
    headless: false,
    viewport: { width: 1400, height: 880 },
    args: ['--disable-extensions', '--enable-webgl', '--ignore-gpu-blocklist', '--use-gl=angle', '--use-angle=d3d11'],
  });
  const page = context.pages()[0] || await context.newPage();

  // ---- PART 1: C3 on M01 (profile=normal) with authorized ADMIN (truth audience) ----
  log('C3: Switching to M01 (profile=normal)...');
  await fetch(`${BASE_URL}/api/v1/session/switch-map`, { method: 'POST', headers: authHdr, body: JSON.stringify({ map_key: 'm01', profile: 'normal' }) });
  await fetch(`${BASE_URL}/api/v1/session/start`, { method: 'POST', headers: authHdr });
  await waitForRunning(authHdr);
  // Set 4x temporarily? Keep 1x for natural traffic; wait for vehicles to enter camera frustums
  const cmdTicket1 = await issueTicket(adminToken, 'command', 'ADMIN');
  await page.goto(`${BASE_URL}/command/#bt=${encodeURIComponent(cmdTicket1)}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(() => Boolean(window.__refluxCommand?.getClient?.()?.getSnapshot?.()?.auth?.role === 'ADMIN'), { timeout: 25000 });
  const authInfo = await page.evaluate(() => window.__refluxCommand.getClient().getSnapshot().auth);
  log(`C3 Command auth: role=${authInfo.role} audience=${authInfo.audience}`);

  // If audience isn't truth for command app, log it clearly; still check live vehicles on camera_wall
  await page.evaluate(() => window.__refluxCommand.setNav('cameras'));
  await page.waitForFunction(() => Boolean(window.__refluxCameraWall?.getState?.()?.streams?.[0]?.renderCount > 5), { timeout: 30000 });

  let posCam = null;
  const searchDl = Date.now() + 45000;
  while (Date.now() < searchDl && !posCam) {
    const probe = await page.evaluate(() => {
      const cw = window.__refluxCameraWall;
      const allV = cw.getAllLiveVehicles();
      const cams = cw.getAllConfiguredCameras().filter((c) => c.device_type === 'FIXED_CAMERA' && c.geo && c.orientation_deg);
      for (const c of cams) {
        const res = cw.evaluateSynthetic(
          {
            camera_id: c.device_id, device_type: c.device_type, mode: 'FIXED_CCTV',
            run_id: 'probe', map_id: 'm01', map_revision: 'probe', parent_uav_id: null,
            position_wgs84: c.geo, orientation_deg: [c.orientation_deg[0], c.orientation_deg[1] > 0 ? -c.orientation_deg[1] : c.orientation_deg[1], c.orientation_deg[2] || 0],
            fov_h_deg: c.fov_h_deg || 72, fov_v_deg: 44, aspect: 16 / 9, near_m: 0.5, far_m: c.range_m || 110,
            timestamp_sim_ms: 1000, freshness_s: 0, availability: 'AVAILABLE', reason: 'OK',
            local_transform: { offset_body_m: [0, 0, 0], offset_enu_m: [0, 0, 0], pitch_deg: -25, roll_deg: 0, heading_offset_deg: 0 },
          },
          allV.vehicles, [], true, 960, 540,
        );
        if (res.detections.length > 0) return { veh_count: allV.vehicles.length, camera_id: c.device_id, dets: res.detections.length, veh_id: res.detections[0].id };
      }
      return { veh_count: allV.vehicles.length, camera_id: null, dets: 0 };
    });
    if (probe.camera_id) posCam = probe;
    else {
      if (probe.veh_count === 0) log(`Waiting for truth vehicles (sim live veh_count=${probe.veh_count})...`);
      await new Promise((r) => setTimeout(r, 1500));
    }
  }
  log(`C3 probe: ${JSON.stringify(posCam)}`);

  const faultTarget = posCam?.camera_id || 'm01-cam-006';
  await page.evaluate((cid) => window.__refluxCameraWall.setSlotCamera(0, cid, 'FIXED_CCTV'), faultTarget);
  // Wait for CameraWall live detection > 0 (when truth vehicles available)
  let beforeCw = null;
  const bDl = Date.now() + 12000;
  while (Date.now() < bDl) {
    beforeCw = await page.evaluate(() => {
      const s0 = window.__refluxCameraWall.getState().streams[0];
      return { cameraId: s0.cameraId, availability: s0.availability, obsStatus: s0.observationStatus, detCount: s0.detections.length, detIds: s0.detections.map((d) => d.id), renderCount: s0.renderCount, freshnessS: s0.freshnessS, svgBoxes: window.__refluxCameraWall.getStreamOverlaySvgBoxes(0).length };
    });
    if (beforeCw.detCount > 0) break;
    await new Promise((r) => setTimeout(r, 500));
  }
  const getBe = async (did) => {
    const obs = await fetch(`${BASE_URL}/api/v1/infrastructure/observations?device_id=${encodeURIComponent(did)}`, { headers: authHdr }).then((r) => r.json());
    const devs = await fetch(`${BASE_URL}/api/v1/infrastructure/devices?limit=500`, { headers: authHdr }).then((r) => r.json());
    const dev = (devs.items || []).find((d) => d.device_id === did);
    return { sim_ms: obs.simulation_ms, obs_status: obs.items?.[0]?.status, obs_reason: obs.items?.[0]?.reason, sample_sim_ms: obs.items?.[0]?.sample_sim_ms, dev_conn: dev?.connectivity_state };
  };
  const beforeBe = await getBe(faultTarget);
  await page.screenshot({ path: path.join(SHOT_DIR, 'fix01_c3_before_fault_pos.png') });
  log(`C3 BEFORE: be=${JSON.stringify(beforeBe)} cw=${JSON.stringify(beforeCw)}`);

  const actS = Math.round(((beforeBe.sim_ms ?? 5000) / 1000) * 10) / 10 + 0.2;
  const sub = await fetch(`${BASE_URL}/api/v1/events/managed`, {
    method: 'POST', headers: authHdr,
    body: JSON.stringify({ category: 'camera_failure', title: `Fix01 C3 fault ${faultTarget}`, targets: [faultTarget], activate_s: actS, restore_s: actS + 120 }),
  }).then((r) => r.json());
  const eventId = sub.event_id ?? sub.event?.event_id;
  let duringBe = null, duringCw = null;
  const dlF = Date.now() + 12000;
  while (Date.now() < dlF) {
    duringBe = await getBe(faultTarget);
    duringCw = await page.evaluate(() => {
      const s0 = window.__refluxCameraWall.getState().streams[0];
      return { availability: s0.availability, obsStatus: s0.observationStatus, detCount: s0.detections.length, svgBoxes: window.__refluxCameraWall.getStreamOverlaySvgBoxes(0).length, renderCount: s0.renderCount };
    });
    if (duringBe.obs_status === 'UNAVAILABLE' && duringBe.dev_conn === 'OFFLINE' && duringCw.availability === 'OFFLINE' && duringCw.detCount === 0 && duringCw.svgBoxes === 0) break;
    await new Promise((r) => setTimeout(r, 350));
  }
  await page.screenshot({ path: path.join(SHOT_DIR, 'fix01_c3_during_fault_pos.png') });
  const rcDuring = duringCw?.renderCount ?? 0;

  await fetch(`${BASE_URL}/api/v1/events/managed/${encodeURIComponent(eventId)}/restore`, { method: 'POST', headers: authHdr });
  let afterBe = null, afterCw = null;
  const dlR = Date.now() + 12000;
  while (Date.now() < dlR) {
    afterBe = await getBe(faultTarget);
    afterCw = await page.evaluate(() => {
      const s0 = window.__refluxCameraWall.getState().streams[0];
      return { availability: s0.availability, obsStatus: s0.observationStatus, detCount: s0.detections.length, renderCount: s0.renderCount, freshnessS: s0.freshnessS };
    });
    if (afterBe.obs_status === 'AVAILABLE' && afterBe.dev_conn === 'ONLINE' && afterCw.availability === 'AVAILABLE' && afterCw.renderCount > rcDuring + 5) break;
    await new Promise((r) => setTimeout(r, 350));
  }
  await page.screenshot({ path: path.join(SHOT_DIR, 'fix01_c3_after_restore_pos.png') });
  const c3Result = {
    schema_version: 1, task: 'OC-06G.0-Fix01',
    target_camera: faultTarget, event_id: eventId,
    command_auth: { role: authInfo.role, audience: authInfo.audience },
    positive_probe: posCam,
    before: { backend: beforeBe, cw: beforeCw },
    during: { backend: duringBe, cw: duringCw },
    after: { backend: afterBe, cw: afterCw },
    passed: beforeBe.obs_status === 'AVAILABLE'
      && duringBe?.obs_status === 'UNAVAILABLE'
      && duringBe?.dev_conn === 'OFFLINE'
      && duringCw?.availability === 'OFFLINE'
      && duringCw?.detCount === 0
      && duringCw?.svgBoxes === 0
      && afterBe?.obs_status === 'AVAILABLE'
      && afterBe?.dev_conn === 'ONLINE'
      && afterCw?.availability === 'AVAILABLE'
      && afterCw?.renderCount > rcDuring + 5,
    positive_detection_verified: beforeCw.detCount > 0,
  };
  fs.writeFileSync(path.join(RAW_DIR, 'c3_fault_recovery_pos.json'), JSON.stringify(c3Result, null, 2));
  log(`C3 DONE: passed=${c3Result.passed} positive_det=${c3Result.positive_detection_verified} (before_dets=${beforeCw.detCount})`);

  // ---- PART 2: C2 on M02 (profile=normal) real UAV mission dispatch ----
  log('C2: Switching to M02 (profile=normal)...');
  await fetch(`${BASE_URL}/api/v1/session/switch-map`, { method: 'POST', headers: authHdr, body: JSON.stringify({ map_key: 'm02', profile: 'normal' }) });
  await fetch(`${BASE_URL}/api/v1/session/start`, { method: 'POST', headers: authHdr });
  await waitForRunning(authHdr);
  // Speed 4x? Keep 1x so timestamps are exact real simulation seconds
  const uavsRaw = await fetch(`${BASE_URL}/api/v1/infrastructure/uavs`, { headers: authHdr }).then((r) => r.json());
  const uavList = Array.isArray(uavsRaw) ? uavsRaw : (uavsRaw.items || []);
  const uav0 = uavList.find((u) => u.state === 'READY' || u.state === 'IDLE') || uavList[0];
  const uid = uav0.uav_id;
  const stationId = uav0.station_id;
  const role = uav0.role || 'SCOUT';
  const targetPos = [uav0.position_xyz_m[0] + 180, uav0.position_xyz_m[1] + 120, 45];
  const misId = `mis-fix01-${Date.now()}`;
  const misRes = await fetch(`${BASE_URL}/api/v1/infrastructure/mission`, {
    method: 'POST', headers: authHdr,
    body: JSON.stringify({ station_id: stationId, mission_id: misId, role, target_xyz_m: targetPos, auto_start: true }),
  });
  const misBody = await misRes.json();
  log(`C2 mission dispatch [${uid} @ ${stationId}]: status=${misRes.status} body=${JSON.stringify(misBody).slice(0, 240)}`);

  // Navigate Command Center to Wall 2x2 showing FPV (slot 0) and Nadir (slot 1) of this UAV's camera
  const cmdTicket2 = await issueTicket(adminToken, 'command', 'ADMIN');
  await page.goto(`${BASE_URL}/command/#bt=${encodeURIComponent(cmdTicket2)}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(() => Boolean(window.__refluxCommand?.getClient?.()?.getSnapshot?.()?.auth), { timeout: 25000 });
  await page.evaluate(() => window.__refluxCommand.setNav('cameras'));
  await page.waitForFunction(() => Boolean(window.__refluxCameraWall?.getState?.()), { timeout: 25000 });
  await page.click('button:has-text("Wall 2×2")');
  await page.waitForTimeout(1500);
  const uavCamId = await page.evaluate((parentUid) => {
    const devs = window.__refluxCameraWall.getAllConfiguredCameras();
    const m = devs.find((d) => d.device_type === 'UAV_CAMERA' && d.device_id.includes(parentUid));
    return m?.device_id || devs.find((d) => d.device_type === 'UAV_CAMERA')?.device_id || null;
  }, uid);
  log(`C2 uavCamId=${uavCamId}`);
  if (uavCamId) {
    await page.evaluate((cid) => {
      window.__refluxCameraWall.setSlotCamera(0, cid, 'UAV_FPV');
      window.__refluxCameraWall.setSlotCamera(1, cid, 'UAV_NADIR');
    }, uavCamId);
  }

  const samples = [];
  for (let i = 0; i < 20 && samples.length < 4; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    const uLive = await fetch(`${BASE_URL}/api/v1/infrastructure/uavs`, { headers: authHdr }).then((r) => r.json()).catch(() => []);
    const uRow = (Array.isArray(uLive) ? uLive : (uLive.items || [])).find((u) => u.uav_id === uid);
    const cw = await page.evaluate(() => {
      const s = window.__refluxCameraWall.getState().streams;
      return { s0: s[0], s1: s[1] };
    });
    if (uRow && ['TAKEOFF', 'TRANSIT', 'LOITER', 'ON_MISSION', 'HOVER', 'EN_ROUTE'].includes(String(uRow.state))) {
      samples.push({
        sample_idx: samples.length + 1,
        uav_id: uid, uav_state: uRow.state,
        uav_pos_xyz: uRow.position_xyz_m, uav_heading: uRow.heading_deg, uav_last_sim_ms: uRow.last_sim_ms,
        fpv_avail: cw.s0?.availability, fpv_pos: cw.s0?.pose?.position_wgs84, fpv_ori: cw.s0?.pose?.orientation_deg,
        fpv_obs_ts: cw.s0?.observationSampleSimMs, fpv_uav_ts: cw.s0?.uavPoseSimMs,
        nadir_avail: cw.s1?.availability, nadir_pos: cw.s1?.pose?.position_wgs84, nadir_ori: cw.s1?.pose?.orientation_deg,
        nadir_obs_ts: cw.s1?.observationSampleSimMs, nadir_uav_ts: cw.s1?.uavPoseSimMs,
      });
      log(`C2 sample #${samples.length}: state=${uRow.state} z=${uRow.position_xyz_m[2]?.toFixed(1)}m hdg=${uRow.heading_deg?.toFixed(1)}° fpv_ori=${JSON.stringify(cw.s0?.pose?.orientation_deg)} nadir_ori=${JSON.stringify(cw.s1?.pose?.orientation_deg)}`);
    }
  }
  await page.screenshot({ path: path.join(SHOT_DIR, 'fix01_c2_m02_uav_fpv_nadir.png') });
  const distinctPos = new Set(samples.map((s) => JSON.stringify(s.uav_pos_xyz?.map((v) => Math.round(v * 10))))).size;
  const nadirOk = samples.length > 0 && samples.every((s) => s.nadir_ori && s.nadir_ori[1] <= -85);
  const c2Result = {
    schema_version: 1, task: 'OC-06G.0-Fix01',
    mission_id: misId, station_id: stationId, uav_id: uid, uav_camera_id: uavCamId,
    dispatch_status: misRes.status,
    samples, distinct_positions: distinctPos, nadir_pitch_ok: nadirOk,
    passed: misRes.ok && samples.length >= 3 && distinctPos >= 2 && nadirOk,
  };
  fs.writeFileSync(path.join(RAW_DIR, 'c2_uav_fpv_nadir.json'), JSON.stringify(c2Result, null, 2));
  log(`C2 DONE: passed=${c2Result.passed} samples=${samples.length} distinctPos=${distinctPos} nadirOk=${nadirOk}`);

  await context.close();
  try { fs.rmSync(edgeDir, { recursive: true, force: true }); } catch {}
}

run().catch((err) => { console.error('C2C3_FATAL:', err); process.exit(1); });
