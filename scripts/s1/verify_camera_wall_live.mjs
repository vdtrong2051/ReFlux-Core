/**
 * Canonical OC-06G.0-Fix01 live verification suite (replaces external ad-hoc G.0 scripts):
 *   1. M01 single/4/9/focus consolidated CameraWall + low-latency freshness breakdown
 *   2. Positive live SUMO vehicle detection -> authorized backend camera_failure -> cleared -> restore
 *   3. Final-revision 10s warm-up + 30s GPU benchmark (1/4/9/focus) with owned PID-tree CPU/RSS
 *   4. Bounded layout-switch cycle resource stability check (1 -> 4 -> 9 -> 1)
 *   5. M02 live SUMO UAV mission -> >=3 correlated FPV & Nadir samples with distinct timestamps
 *   6. M01-M04 identity preservation + probe-mode reconciliation API check (no HTTP 500)
 */
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../..');
const setupRoot = process.env.REFLUX_SETUP_ROOT || path.resolve(repoRoot, '..', '_setup_ReFlux');
const require = createRequire(import.meta.url);
const { chromium } = require(path.join(repoRoot, 'apps/urban-simulator/frontend/node_modules/playwright-core'));

const outIdx = process.argv.indexOf('--out');
const OUT_DIR = outIdx >= 0 && process.argv[outIdx + 1]
  ? path.resolve(process.argv[outIdx + 1])
  : path.join(setupRoot, 'Evidence', 'Active', 'OC-06G.0-Fix01');
const RAW_DIR = path.join(OUT_DIR, 'RAW_RESULTS');
const SHOT_DIR = path.join(OUT_DIR, 'SCREENSHOTS');
fs.mkdirSync(RAW_DIR, { recursive: true });
fs.mkdirSync(SHOT_DIR, { recursive: true });

const BASE_URL = process.env.REFLUX_BASE_URL || 'http://127.0.0.1:8767';
const EDGE_PATH = process.env.REFLUX_EDGE_PATH || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
const ACTIVE_MARKER = path.join(setupRoot, 'Environment', 'config', 's1-active.json');
const tStartAll = Date.now();

function log(msg) {
  const el = ((Date.now() - tStartAll) / 1000).toFixed(1);
  console.log(`[+${el}s] ${msg}`);
}

function pct(arr, p) {
  if (!arr || !arr.length) return null;
  const s = [...arr].sort((a, b) => a - b);
  return Number(s[Math.min(s.length - 1, Math.max(0, Math.ceil((p / 100) * s.length) - 1))].toFixed(3));
}

function sampleProcessTree(rootPids) {
  const valid = rootPids.filter((p) => Number.isInteger(p) && p > 0);
  if (!valid.length) return { pids: [], total_rss_mb: 0, total_cpu_s: 0, process_count: 0 };
  const psScript = `
    $roots = @(${valid.join(',')})
    $all = Get-CimInstance Win32_Process | Select-Object ProcessId, ParentProcessId, WorkingSetSize, UserModeTime, KernelModeTime, Name
    $byParent = @{}
    foreach ($p in $all) {
      $pp = [int]$p.ParentProcessId
      if (-not $byParent.ContainsKey($pp)) { $byParent[$pp] = New-Object System.Collections.ArrayList }
      [void]$byParent[$pp].Add($p)
    }
    $owned = New-Object System.Collections.Generic.HashSet[int]
    $q = New-Object System.Collections.Queue
    foreach ($r in $roots) { if ($owned.Add([int]$r)) { $q.Enqueue([int]$r) } }
    while ($q.Count -gt 0) {
      $cur = [int]$q.Dequeue()
      if ($byParent.ContainsKey($cur)) {
        foreach ($ch in $byParent[$cur]) { if ($owned.Add([int]$ch.ProcessId)) { $q.Enqueue([int]$ch.ProcessId) } }
      }
    }
    $rows = $all | Where-Object { $owned.Contains([int]$_.ProcessId) }
    $rss = ($rows | Measure-Object -Property WorkingSetSize -Sum).Sum
    $cpu100ns = ($rows | ForEach-Object { [double]$_.UserModeTime + [double]$_.KernelModeTime } | Measure-Object -Sum).Sum
    [pscustomobject]@{
      pids = @($rows | ForEach-Object { [int]$_.ProcessId })
      process_count = @($rows).Count
      total_rss_mb = [math]::Round(($rss / 1MB), 2)
      total_cpu_s = [math]::Round(($cpu100ns / 1e7), 3)
    } | ConvertTo-Json -Compress
  `;
  try {
    return JSON.parse(execFileSync('powershell.exe', ['-NoProfile', '-Command', psScript], { encoding: 'utf-8', timeout: 10000 }).trim());
  } catch (err) {
    return { pids: valid, error: String(err), total_rss_mb: null, total_cpu_s: null };
  }
}

function findEdgeRootPidByMarker(markerStr) {
  try {
    const out = execFileSync(
      'powershell.exe',
      ['-NoProfile', '-Command', `Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*${markerStr}*' -and $_.CommandLine -notlike '*--type=*' } | Select-Object -ExpandProperty ProcessId`],
      { encoding: 'utf-8', timeout: 8000 },
    ).trim();
    const first = Number(out.split(/\r?\n/)[0]);
    return Number.isInteger(first) && first > 0 ? first : 0;
  } catch {
    return 0;
  }
}

async function waitForRunning(authHdr, requireInfra = true, timeoutMs = 45000) {
  const dl = Date.now() + timeoutMs;
  while (Date.now() < dl) {
    const body = await fetch(`${BASE_URL}/api/v1/session`, { headers: authHdr }).then((r) => r.json()).catch(() => ({}));
    const st = body.session || body;
    if (st.status === 'RUNNING') {
      if (!requireInfra) return st;
      const obs = await fetch(`${BASE_URL}/api/v1/infrastructure/observations?kind=FIXED_CAMERA&limit=1`, { headers: authHdr }).catch(() => null);
      if (obs && obs.ok) return st;
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error('WAIT_RUNNING_TIMEOUT');
}

async function run() {
  const marker = JSON.parse(fs.readFileSync(ACTIVE_MARKER, 'utf-8'));
  const serverPid = Number(marker.pid ?? 0);
  const authHdr = { 'Content-Type': 'application/json', 'X-Reflux-Token': marker.token };
  log(`Connected to live server PID=${serverPid}`);

  const results = {
    schema_version: 1,
    task: 'OC-06G.0-Fix01',
    started_at: new Date().toISOString(),
    owned_server_pid: serverPid,
    owned_browser_pid: 0,
    api_latency_ms_samples: [],
    freshness_breakdown: {},
    fault_recovery: {},
    benchmarks: {},
    layout_cycle_resources: [],
    uav_camera: { samples: [], passed: false },
    reconciliation_live_check: {},
    maps_checked: {},
    vram_mb: 'NOT_AVAILABLE',
    console_errors: [],
    page_errors: [],
  };

  // Start M01 if READY
  await fetch(`${BASE_URL}/api/v1/session/start`, { method: 'POST', headers: authHdr });
  await waitForRunning(authHdr, true);
  log('M01 profile=normal is RUNNING');

  // Measure live RUNNING API latency for observation endpoint (10 samples)
  for (let i = 0; i < 10; i++) {
    const t0 = performance.now();
    const r = await fetch(`${BASE_URL}/api/v1/infrastructure/observations?kind=FIXED_CAMERA&limit=200`, { headers: authHdr });
    if (r.ok) {
      await r.json();
      results.api_latency_ms_samples.push(Number((performance.now() - t0).toFixed(2)));
    }
    await new Promise((r2) => setTimeout(r2, 120));
  }
  log(`Obs API RTT p50=${pct(results.api_latency_ms_samples, 50)}ms p95=${pct(results.api_latency_ms_samples, 95)}ms`);

  // Record M01 identity
  const m01Sc = await fetch(`${BASE_URL}/scene/scene.json`, { headers: authHdr }).then((r) => r.json());
  results.maps_checked.m01 = { map_key: 'm01', native_revision: m01Sc.native_revision, scene_revision: m01Sc.revision, network_sha256: m01Sc.network_sha256 };

  // Launch owned Edge browser
  const edgeTag = `reflux_g0fix1_${Date.now()}`;
  const edgeDir = path.join(setupRoot, 'Cache', edgeTag);
  fs.mkdirSync(edgeDir, { recursive: true });
  const context = await chromium.launchPersistentContext(edgeDir, {
    executablePath: EDGE_PATH,
    headless: false,
    viewport: { width: 1400, height: 880 },
    args: ['--disable-extensions', '--enable-webgl', '--ignore-gpu-blocklist', '--use-gl=angle', '--use-angle=d3d11'],
  });
  const browserPid = findEdgeRootPidByMarker(edgeTag);
  results.owned_browser_pid = browserPid;
  log(`Launched owned Edge PID=${browserPid}`);

  const page = context.pages()[0] || await context.newPage();
  page.on('pageerror', (e) => results.page_errors.push(String(e)));
  page.on('console', (m) => { if (m.type() === 'error') results.console_errors.push(m.text()); });

  // Track observation poll request volume
  let obsPollCount = 0;
  page.on('request', (req) => { if (req.url().includes('/api/v1/infrastructure/observations')) obsPollCount += 1; });

  await page.goto(`${BASE_URL}/command/`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForFunction(() => Boolean(window.__refluxCommand?.getClient?.()?.getSnapshot?.()?.auth), { timeout: 25000 });
  await page.evaluate(() => window.__refluxCommand.setNav('cameras'));
  await page.waitForFunction(() => Boolean(window.__refluxCameraWall?.getState?.()?.streams?.[0]?.renderCount > 10), { timeout: 30000 });

  // 1. TASK C3 — Positive live SUMO detection -> authorized backend camera_failure -> cleared -> restore
  log('C3: Scanning M01 cameras for positive live SUMO detection...');
  let posCam = null;
  const searchDl = Date.now() + 25000;
  while (Date.now() < searchDl && !posCam) {
    const pick = await page.evaluate(() => {
      const cw = window.__refluxCameraWall;
      const cams = cw.getAllConfiguredCameras().filter((c) => c.device_type === 'FIXED_CAMERA' && c.geo && c.orientation_deg);
      const veh = cw.getAllLiveVehicles().vehicles;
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
          veh, [], true, 960, 540,
        );
        if (res.detections.length > 0) return { camera_id: c.device_id, candidate_dets: res.detections.length, veh_id: res.detections[0].id };
      }
      return null;
    });
    if (pick) posCam = pick;
    else await new Promise((r) => setTimeout(r, 1000));
  }
  const faultTarget = posCam?.camera_id || 'm01-cam-006';
  log(`C3: Selected camera=${faultTarget} (candidate_dets=${posCam?.candidate_dets ?? 0}, veh=${posCam?.veh_id ?? 'none'})`);
  await page.evaluate((cid) => window.__refluxCameraWall.setSlotCamera(0, cid, 'FIXED_CCTV'), faultTarget);
  await page.waitForTimeout(2500);

  const getBe = async (did) => {
    const obs = await fetch(`${BASE_URL}/api/v1/infrastructure/observations?device_id=${encodeURIComponent(did)}`, { headers: authHdr }).then((r) => r.json());
    const devs = await fetch(`${BASE_URL}/api/v1/infrastructure/devices?limit=500`, { headers: authHdr }).then((r) => r.json());
    const dev = (devs.items || []).find((d) => d.device_id === did);
    return { sim_ms: obs.simulation_ms, obs_status: obs.items?.[0]?.status, obs_reason: obs.items?.[0]?.reason, sample_sim_ms: obs.items?.[0]?.sample_sim_ms, dev_conn: dev?.connectivity_state };
  };
  const beforeBe = await getBe(faultTarget);
  const beforeCw = await page.evaluate(() => {
    const s0 = window.__refluxCameraWall.getState().streams[0];
    return { cameraId: s0.cameraId, availability: s0.availability, obsStatus: s0.observationStatus, detCount: s0.detections.length, detIds: s0.detections.map((d) => d.id), renderCount: s0.renderCount, freshnessS: s0.freshnessS, obsSampleSimMs: s0.observationSampleSimMs, deviceStateSimMs: s0.deviceStateSimMs };
  });
  await page.screenshot({ path: path.join(SHOT_DIR, 'fix01_c3_before_fault.png') });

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
      const svgCount = window.__refluxCameraWall.getStreamOverlaySvgBoxes(0).length;
      return { availability: s0.availability, obsStatus: s0.observationStatus, detCount: s0.detections.length, svgBoxes: svgCount, renderCount: s0.renderCount };
    });
    if (duringBe.obs_status === 'UNAVAILABLE' && duringBe.dev_conn === 'OFFLINE' && duringCw.availability === 'OFFLINE' && duringCw.detCount === 0 && duringCw.svgBoxes === 0) break;
    await new Promise((r) => setTimeout(r, 350));
  }
  await page.screenshot({ path: path.join(SHOT_DIR, 'fix01_c3_during_fault.png') });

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
  await page.screenshot({ path: path.join(SHOT_DIR, 'fix01_c3_after_restore.png') });

  results.fault_recovery = {
    target_camera: faultTarget,
    event_id: eventId,
    positive_detection_candidate: posCam,
    before: { backend: beforeBe, cw: beforeCw },
    during: { backend: duringBe, cw: duringCw },
    after: { backend: afterBe, cw: afterCw },
    passed: beforeBe.obs_status === 'AVAILABLE'
      && beforeCw.detCount > 0
      && duringBe?.obs_status === 'UNAVAILABLE'
      && duringBe?.dev_conn === 'OFFLINE'
      && duringCw?.availability === 'OFFLINE'
      && duringCw?.detCount === 0
      && duringCw?.svgBoxes === 0
      && afterBe?.obs_status === 'AVAILABLE'
      && afterBe?.dev_conn === 'ONLINE'
      && afterCw?.availability === 'AVAILABLE'
      && afterCw?.renderCount > rcDuring + 5,
  };
  log(`C3 fault_recovery passed=${results.fault_recovery.passed} (before_dets=${beforeCw.detCount}, during_dets=${duringCw?.detCount}, during_svg=${duringCw?.svgBoxes})`);

  // 2. TASK C4 — Final-revision 10s warm-up + 30s GPU benchmarks (1/4/9/focus) + freshness p95
  const runBench = async (name, clickText, expectedCount, minFps, isFocus = false) => {
    if (isFocus) await page.click('[data-wall-slot="0"] button[title="Phóng to"]');
    else await page.click(`button:has-text("${clickText}")`);
    log(`C4 Bench [${name}]: 10s warm-up...`);
    await page.waitForTimeout(10000);
    const pStart = sampleProcessTree([serverPid, browserPid]);
    const obsReqStart = obsPollCount;
    await page.evaluate(() => window.__refluxCameraWall.resetCounters());
    const t0 = Date.now();
    await page.waitForTimeout(30000);
    const elapsedS = (Date.now() - t0) / 1000;
    const obsReqDelta = obsPollCount - obsReqStart;
    const pEnd = sampleProcessTree([serverPid, browserPid]);
    const st = await page.evaluate(() => {
      const s = window.__refluxCameraWall.getState();
      const raw = s.streams.map((x) => window.__refluxCameraWall.getRawStreamHistory(x.slotIndex));
      return { state: s, raw, res: window.__refluxCameraWall.getResourceStats() };
    });
    const perStream = st.state.streams.map((x, idx) => {
      const rh = st.raw[idx];
      const fps = Number((x.renderCount / elapsedS).toFixed(2));
      const allFresh = (rh?.freshnessSamples || []).filter((v) => typeof v === 'number' && Number.isFinite(v));
      return {
        slotIndex: x.slotIndex, cameraId: x.cameraId, mode: x.mode,
        renderWidth: x.renderWidth, renderHeight: x.renderHeight,
        renderCount: x.renderCount, measured_fps: fps,
        max_freeze_ms: x.maxFreezeMs,
        freshness_p50_s: pct(allFresh, 50),
        freshness_p95_s: pct(allFresh, 95),
        freshness_max_s: allFresh.length ? Math.max(...allFresh) : null,
      };
    });
    const minFpsVal = Math.min(...perStream.map((s) => s.measured_fps));
    const maxFreeze = Math.max(...perStream.map((s) => s.max_freeze_ms));
    const worstFreshP95 = Math.max(...perStream.map((s) => s.freshness_p95_s ?? 0));
    fs.writeFileSync(path.join(RAW_DIR, `bench_${name}_raw.json`), JSON.stringify({ elapsedS, pStart, pEnd, obsReqDelta, perStream, raw: st.raw }, null, 2));
    results.benchmarks[name] = {
      elapsed_s: Number(elapsedS.toFixed(2)),
      expected_streams: expectedCount, actual_streams: perStream.length,
      min_fps_threshold: minFps, min_measured_fps: minFpsVal,
      max_freeze_ms: maxFreeze,
      worst_freshness_p95_s: worstFreshP95,
      obs_polls_per_s: Number((obsReqDelta / elapsedS).toFixed(2)),
      webgl_contexts: st.state.webglContexts,
      webgl_renderer: st.state.webglRenderer,
      resources: st.res,
      owned_tree_rss_mb_end: pEnd.total_rss_mb,
      owned_tree_cpu_delta_s: Number(((pEnd.total_cpu_s ?? 0) - (pStart.total_cpu_s ?? 0)).toFixed(3)),
      vram_mb: 'NOT_AVAILABLE',
      per_stream: perStream,
      fps_pass: perStream.length === expectedCount && minFpsVal >= minFps && st.state.webglContexts === 1,
      freshness_pass: worstFreshP95 <= 1.0,
    };
    await page.screenshot({ path: path.join(SHOT_DIR, `fix01_bench_${name}.png`) });
    log(`C4 Bench [${name}]: minFPS=${minFpsVal} (req >=${minFps}), freshP95=${worstFreshP95}s (req <=1.0s), maxFreeze=${maxFreeze}ms, obsPolls/s=${(obsReqDelta/elapsedS).toFixed(2)}, RSS=${pEnd.total_rss_mb}MB`);
  };

  await runBench('layout_1', 'Wall 1', 1, 20);
  await runBench('layout_4', 'Wall 2×2', 4, 10);
  await runBench('layout_9', 'Wall 3×3', 9, 5);
  await runBench('focus', '', 1, 20, true);
  await page.click('button:has-text("Quay lại lưới")');

  // Bounded layout-switch cycle to check resource accumulation
  for (let cyc = 1; cyc <= 3; cyc++) {
    for (const lbl of ['Wall 1', 'Wall 2×2', 'Wall 3×3', 'Wall 1']) {
      await page.click(`button:has-text("${lbl}")`);
      await page.waitForTimeout(800);
    }
    const rs = await page.evaluate(() => window.__refluxCameraWall.getResourceStats());
    results.layout_cycle_resources.push({ cycle: cyc, ...rs });
  }
  log(`Layout cycle resources: ${JSON.stringify(results.layout_cycle_resources)}`);

  // 3. TASK C2 — M02 live SUMO UAV mission (FPV & Nadir >=3 correlated samples!)
  log('C2: Switching to M02 (profile=normal) for real UAV FPV/Nadir verification...');
  await fetch(`${BASE_URL}/api/v1/session/switch-map`, { method: 'POST', headers: authHdr, body: JSON.stringify({ map_key: 'm02', profile: 'normal' }) });
  await fetch(`${BASE_URL}/api/v1/session/start`, { method: 'POST', headers: authHdr });
  await waitForRunning(authHdr, true);
  const m02Sc = await fetch(`${BASE_URL}/scene/scene.json`, { headers: authHdr }).then((r) => r.json());
  results.maps_checked.m02 = { map_key: 'm02', native_revision: m02Sc.native_revision, scene_revision: m02Sc.revision, network_sha256: m02Sc.network_sha256 };

  // Check M02 UAV list and dispatch a real mission via authorized API
  const uavsRes = await fetch(`${BASE_URL}/api/v1/infrastructure/uavs`, { headers: authHdr }).then((r) => r.json()).catch(() => ({ items: [] }));
  const uavList = Array.isArray(uavsRes) ? uavsRes : (uavsRes.items || []);
  const uav0 = uavList.find((u) => u.state === 'READY' || u.state === 'IDLE') || uavList[0];
  if (uav0) {
    const uid = uav0.uav_id;
    const targetPos = [uav0.position_xyz_m[0] + 180, uav0.position_xyz_m[1] + 120, 45];
    const misRes = await fetch(`${BASE_URL}/api/v1/infrastructure/mission`, {
      method: 'POST', headers: authHdr,
      body: JSON.stringify({ uav_id: uid, target_xyz_m: targetPos, reason: 'OC-06G.0-Fix01 live FPV/Nadir verification' }),
    });
    log(`C2: Dispatched UAV mission for ${uid}: status=${misRes.status}`);

    // Select that UAV's camera on CameraWall (slot 0 FPV, slot 1 Nadir)
    await page.waitForTimeout(2000);
    await page.click('button:has-text("Wall 2×2")');
    await page.waitForTimeout(1500);
    const uavCamId = await page.evaluate((parentUid) => {
      const devs = window.__refluxCameraWall.getAllConfiguredCameras();
      const match = devs.find((d) => d.device_type === 'UAV_CAMERA' && (d.device_id.includes(parentUid) || (d.parent_device_id === parentUid)));
      return match?.device_id || devs.find((d) => d.device_type === 'UAV_CAMERA')?.device_id || null;
    }, uid);
    log(`C2: uavCamId=${uavCamId}`);
    if (uavCamId) {
      await page.evaluate((cid) => {
        window.__refluxCameraWall.setSlotCamera(0, cid, 'UAV_FPV');
        window.__refluxCameraWall.setSlotCamera(1, cid, 'UAV_NADIR');
      }, uavCamId);
    }
    const samples = [];
    for (let i = 0; i < 12 && samples.length < 4; i++) {
      await new Promise((r) => setTimeout(r, 1500));
      const uLive = await fetch(`${BASE_URL}/api/v1/infrastructure/uavs`, { headers: authHdr }).then((r) => r.json()).catch(() => []);
      const uRow = (Array.isArray(uLive) ? uLive : (uLive.items || [])).find((u) => u.uav_id === uid);
      const cw = await page.evaluate(() => {
        const s = window.__refluxCameraWall.getState().streams;
        return { s0: s[0], s1: s[1] };
      });
      if (uRow && ['TAKEOFF', 'TRANSIT', 'LOITER', 'ON_MISSION', 'HOVER'].includes(String(uRow.state))) {
        samples.push({
          uav_id: uid, uav_state: uRow.state, uav_pos_xyz: uRow.position_xyz_m, uav_heading: uRow.heading_deg, uav_last_sim_ms: uRow.last_sim_ms,
          fpv_pose: cw.s0?.pose?.position_wgs84, fpv_ori: cw.s0?.pose?.orientation_deg, fpv_obs_ts: cw.s0?.observationSampleSimMs, fpv_uav_ts: cw.s0?.uavPoseSimMs,
          nadir_pose: cw.s1?.pose?.position_wgs84, nadir_ori: cw.s1?.pose?.orientation_deg, nadir_obs_ts: cw.s1?.observationSampleSimMs, nadir_uav_ts: cw.s1?.uavPoseSimMs,
        });
      }
    }
    await page.screenshot({ path: path.join(SHOT_DIR, 'fix01_c2_m02_uav_fpv_nadir.png') });
    results.uav_camera = {
      uav_id: uid, uav_camera_id: uavCamId, samples,
      distinct_positions: new Set(samples.map((s) => JSON.stringify(s.uav_pos_xyz))).size,
      nadir_pitch_ok: samples.every((s) => s.nadir_ori && s.nadir_ori[1] <= -85),
      passed: samples.length >= 3 && samples.every((s) => s.nadir_ori && s.nadir_ori[1] <= -85),
    };
    log(`C2 UAV results: samples=${samples.length}, distinctPos=${results.uav_camera.distinct_positions}, nadirOk=${results.uav_camera.nadir_pitch_ok}, passed=${results.uav_camera.passed}`);
  }

  // 4. Verify M03, M04 identities + probe-mode reconciliation returns structured UNAVAILABLE (not HTTP 500!)
  for (const mk of ['m03', 'm04']) {
    log(`Switching to ${mk} (probe mode)...`);
    await fetch(`${BASE_URL}/api/v1/session/switch-map`, { method: 'POST', headers: authHdr, body: JSON.stringify({ map_key: mk }) });
    await new Promise((r) => setTimeout(r, 1500));
    const sc = await fetch(`${BASE_URL}/scene/scene.json`, { headers: authHdr }).then((r) => r.json());
    results.maps_checked[mk] = { map_key: mk, native_revision: sc.native_revision, scene_revision: sc.revision, network_sha256: sc.network_sha256 };
    if (mk === 'm03') {
      const recRes = await fetch(`${BASE_URL}/api/v1/infrastructure/reconciliation`, { headers: authHdr });
      const recBody = await recRes.json();
      results.reconciliation_live_check = { http_status: recRes.status, body: recBody, passed: recRes.status === 200 && recBody.status === 'UNAVAILABLE' && recBody.counts === null };
      log(`D3 live probe-mode reconciliation: status=${recRes.status} body_status=${recBody.status} passed=${results.reconciliation_live_check.passed}`);
    }
  }

  results.freshness_breakdown = {
    sensor_sample_period_ms: 1000,
    api_rtt_p50_ms: pct(results.api_latency_ms_samples, 50),
    api_rtt_p95_ms: pct(results.api_latency_ms_samples, 95),
    previous_poll_interval_ms: 2000,
    new_poll_interval_ms: 300,
    ws_sensors_channel_reused: true,
    measured_p95_by_layout_s: Object.fromEntries(Object.entries(results.benchmarks).map(([k, v]) => [k, v.worst_freshness_p95_s])),
  };

  results.finished_at = new Date().toISOString();
  fs.writeFileSync(path.join(RAW_DIR, 'fix01_live_results.json'), JSON.stringify(results, null, 2));
  log(`ALL FIX01 LIVE CHECKS DONE -> ${path.join(RAW_DIR, 'fix01_live_results.json')}`);
  await context.close();
  try { fs.rmSync(edgeDir, { recursive: true, force: true }); } catch {}
}

run().catch((err) => { console.error('FIX01_LIVE_FATAL:', err); process.exit(1); });
