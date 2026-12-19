/**
 * OC-06D.Fix01 Live End-to-End Verification Script (Edge GUI + TraCI + Scheduled Events + Isolation).
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require('E:/1_BigProject/ReFlux/apps/urban-simulator/frontend/node_modules/playwright-core');

const args = Object.fromEntries(
  process.argv.slice(2).map((a) => {
    const i = a.indexOf('=');
    return i === -1 ? [a.replace(/^--/, ''), 'true'] : [a.slice(2, i), a.slice(i + 1)];
  }),
);

const PORT = Number(args.port || 8767);
const ACTIVE_FILE = args.active || 'E:\\1_BigProject\\_setup_ReFlux\\Environment\\config\\s1-active.json';
const OUT_DIR = args.outDir || 'E:\\1_BigProject\\_setup_ReFlux\\Evidence\\S1\\OC-06D-Fix01\\20261219T062608Z';
const SHOT_DIR = path.join(OUT_DIR, 'Screenshots');
const EDGE_EXE = fs.existsSync('C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe')
  ? 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
  : 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';

fs.mkdirSync(SHOT_DIR, { recursive: true });

async function api(baseUrl, adminToken, method, urlPath, body, extraHeaders = {}) {
  const res = await fetch(`${baseUrl}${urlPath}`, {
    method,
    headers: {
      'X-Reflux-Token': adminToken,
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...extraHeaders,
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(150000),
  });
  const text = await res.text();
  let json = null;
  try { json = text ? JSON.parse(text) : null; } catch { json = { raw: text }; }
  return { status: res.status, ok: res.ok, json };
}

async function issueTicket(baseUrl, adminToken, app, role = 'OPERATOR', capabilities = []) {
  const r = await api(baseUrl, adminToken, 'POST', '/api/v1/auth/issue-bootstrap', { app, role, ttl_s: 120, capabilities });
  if (!r.ok) throw new Error(`issue-bootstrap HTTP ${r.status}`);
  return r.json.ticket;
}

async function waitFor(page, fn, timeoutMs = 90000, label = 'cond', arg = undefined) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await page.evaluate(fn, arg);
      if (res) return res;
    } catch {}
    await page.waitForTimeout(250);
  }
  throw new Error(`TIMEOUT waiting for ${label} after ${timeoutMs}ms`);
}

async function main() {
  const active = JSON.parse(fs.readFileSync(ACTIVE_FILE, 'utf-8'));
  const baseUrl = `http://127.0.0.1:${PORT}`;
  const adminToken = active.token;

  const schedRes = { schema_version: 1, generated_at_utc: new Date().toISOString(), checks: {}, timeline: [] };
  const scenRes = { schema_version: 1, generated_at_utc: new Date().toISOString(), checks: {}, invalid_cases: [] };
  const mapStudioRes = { schema_version: 1, generated_at_utc: new Date().toISOString(), checks: {} };
  const locAudit = { schema_version: 1, generated_at_utc: new Date().toISOString(), screens: {}, violations: [] };
  const screenshots = [];
  const consoleErrors = [];
  const pageErrors = [];

  // 1. Validate invalid scenario combinations via REST
  const invalidCases = [
    ['unknown_map', { name: 'Bad', map_key: 'm99' }],
    ['incompatible_profile', { name: 'Bad', map_key: 'm01', profile: 'highway-event' }],
    ['unknown_lane', { name: 'Bad', map_key: 'm01', events: [{ category: 'construction', targets: ['NO_SUCH_LANE_99'] }] }],
    ['unknown_device', { name: 'Bad', map_key: 'm01', events: [{ category: 'camera_failure', targets: ['NO_SUCH_CAM_99'] }] }],
    ['invalid_duration', { name: 'Bad', map_key: 'm01', duration_s: 2 }],
    ['invalid_priority_mode', { name: 'Bad', map_key: 'm01', events: [{ category: 'emergency_vehicle', targets: ['x'], priority_mode: 'FORCE' }] }],
    ['invalid_wind_limit', { name: 'Bad', map_key: 'm01', events: [{ category: 'adverse_weather', wind_limit_mps: 999 }] }],
  ];
  for (const [label, payload] of invalidCases) {
    const r = await api(baseUrl, adminToken, 'POST', '/api/v1/scenarios/validate', payload);
    scenRes.invalid_cases.push({ label, status: r.status, rejected: !r.ok, detail: r.json });
  }
  scenRes.checks.all_invalid_rejected = scenRes.invalid_cases.every((c) => c.rejected);

  const delBuiltin = await api(baseUrl, adminToken, 'DELETE', '/api/v1/scenarios/builtin:m01:normal');
  const renBuiltin = await api(baseUrl, adminToken, 'POST', '/api/v1/scenarios/builtin:m01:normal/rename', { name: 'X' });
  scenRes.checks.builtin_guards_ok = !delBuiltin.ok && !renBuiltin.ok;

  // Save a custom scenario to verify UI & runtime apply
  const savedScen = await api(baseUrl, adminToken, 'POST', '/api/v1/scenarios', {
    name: 'M01 Fix01 Kịch bản kiểm chứng',
    map_key: 'm01',
    profile: 'normal',
    optimizer_mode: 'OBSERVE',
    coordination_mode: 'ENABLED',
    duration_s: 240,
    events: [],
  });
  scenRes.checks.custom_saved = savedScen.ok && Boolean(savedScen.json?.scenario_id);

  // 2. Verify continuous SVG previews for all 4 maps
  const svgStats = {};
  for (const mk of ['m01', 'm02', 'm03', 'm04']) {
    const r = await fetch(`${baseUrl}/api/v1/catalog/preview/${mk}.svg`);
    const txt = await r.text();
    const segCount = (txt.match(/M/g) || []).length;
    svgStats[mk] = { ok: r.ok, bytes: txt.length, segments: segCount };
  }
  mapStudioRes.svg_thumbnails = svgStats;
  mapStudioRes.checks.all_4_thumbnails_continuous = Object.values(svgStats).every((s) => s.ok && s.segments > 100);

  // 3. Verify spatial object search (lane, edge, junction, device)
  for (const k of ['lane', 'edge', 'junction', 'device']) {
    const r = await api(baseUrl, adminToken, 'GET', `/api/v1/map/objects?kind=${k}&limit=5`);
    mapStudioRes[`search_${k}_count`] = (r.json?.items || []).length;
  }
  mapStudioRes.checks.spatial_search_multi_kind = mapStudioRes.search_lane_count > 0 && mapStudioRes.search_edge_count > 0 && mapStudioRes.search_device_count > 0;

  // 4. Expired run header rejection
  const expRunRes = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
    name: 'Expired', category: 'adverse_weather', immediate: true,
  }, { 'X-Reflux-Expected-Run-Id': 'expired-run-999' });
  schedRes.checks.expired_run_header_rejected = expRunRes.status === 409 && String(JSON.stringify(expRunRes.json)).includes('RUN_EXPIRED');

  // 5. Launch Edge GUI
  const browser = await chromium.launch({
    executablePath: EDGE_EXE,
    headless: false,
    args: [
      '--disable-extensions', '--disable-translate', '--disable-features=Translate,TranslateUI',
      '--no-first-run', '--no-default-browser-check', '--disable-sync', '--lang=vi',
      '--use-gl=angle', '--enable-webgl', '--ignore-gpu-blocklist', '--window-size=1440,900',
    ],
  });

  try {
    const urbanTicket = await issueTicket(baseUrl, adminToken, 'urban', 'OPERATOR', ['session.lifecycle']);
    const ctx = await browser.newContext({ viewport: { width: 1400, height: 840 } });
    const page = await ctx.newPage();
    page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()); });
    page.on('pageerror', (e) => pageErrors.push(String(e)));

    await page.goto(`${baseUrl}/urban#bt=${urbanTicket}`, { waitUntil: 'domcontentloaded' });
    await waitFor(page, () => {
      const s = window.__refluxUrban?.getState?.();
      return s && s.connectionState === 'connected' && s.metrics?.ready ? s : null;
    }, 90000, 'Urban initial ready');

    // Screenshot 01: All 4 continuous map thumbnails
    await page.evaluate(() => window.__refluxUrban.setScreen('maps'));
    await page.waitForTimeout(1000);
    await waitFor(page, () => {
      const imgs = Array.from(document.querySelectorAll('img.rf-map-preview'));
      return imgs.length === 4 && imgs.every((i) => i.complete && i.naturalWidth > 0);
    }, 20000, '4 map thumbnails loaded');
    await page.screenshot({ path: path.join(SHOT_DIR, '01_map_thumbnails_4maps.png') });
    screenshots.push('01_map_thumbnails_4maps.png');

    // Start M01 simulation
    await page.click('button:has-text("Bắt đầu")');
    await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'RUNNING', 45000, 'M01 RUNNING');
    await page.waitForTimeout(2000);

    // Screenshot 02: Scenario Studio with saved custom scenario
    await page.evaluate(() => window.__refluxUrban.setScreen('setup'));
    await page.waitForTimeout(800);
    await page.screenshot({ path: path.join(SHOT_DIR, '02_scenario_studio_saved.png') });
    screenshots.push('02_scenario_studio_saved.png');

    // Screenshot 03: Invalid scenario validation feedback in UI
    await page.fill('#setup-dur', '2');
    await page.click('button:has-text("Kiểm tra cấu hình")');
    await page.waitForTimeout(600);
    await page.screenshot({ path: path.join(SHOT_DIR, '03_scenario_invalid_validation.png') });
    screenshots.push('03_scenario_invalid_validation.png');
    await page.fill('#setup-dur', '240');

    // Localization check on Setup
    const setupTxt = await page.evaluate(() => document.body.innerText);
    locAudit.screens.setup_has_dev_stage = /OC-06[DGH]/i.test(setupTxt);

    // 6. FULL SCHEDULED EVENT LIFECYCLE + PAUSE FREEZE ON M01
    const lanePick = await api(baseUrl, adminToken, 'GET', '/api/v1/map/objects?kind=lane&limit=2');
    const targetLane = lanePick.json.items[0];
    const st0 = await page.evaluate(() => window.__refluxUrban.getState());
    const startSimS = Math.round((st0.simulationMs || 0) / 1000);
    const actS = startSimS + 4;
    const restS = startSimS + 9;

    const schedEv = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Ngap nuoc tu dong kich hoat & khoi phuc',
      category: 'flooding',
      targets: [targetLane.id],
      immediate: false,
      activate_s: actS,
      restore_s: restS,
      speed_mps: 2.2,
      severity: 'HIGH',
    });
    const eid = schedEv.json.event_id;
    schedRes.checks.created_scheduled = schedEv.json.status === 'SCHEDULED';
    schedRes.timeline.push({ step: 'created', status: schedEv.json.status, activate_s: actS, restore_s: restS });

    // Pause simulation for 2.5s wall clock -> MUST stay SCHEDULED (authoritative clock frozen!)
    await page.click('button:has-text("Tạm dừng")');
    await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'PAUSED', 15000, 'PAUSED');
    await page.waitForTimeout(2500);
    const whilePaused = await api(baseUrl, adminToken, 'GET', '/api/v1/events/managed');
    const evPaused = (whilePaused.json.events || []).find((e) => e.event_id === eid);
    schedRes.checks.paused_does_not_advance = evPaused?.status === 'SCHEDULED';
    schedRes.timeline.push({ step: 'after_pause_wall_wait', status: evPaused?.status });

    // Resume and wait for automatic ACTIVATION
    await page.click('button:has-text("Tiếp tục")');
    await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'RUNNING', 15000, 'RESUMED');

    let activeEv = null;
    for (let i = 0; i < 40; i++) {
      await page.waitForTimeout(500);
      const m = await api(baseUrl, adminToken, 'GET', '/api/v1/events/managed');
      const cur = (m.json.events || []).find((e) => e.event_id === eid);
      if (cur?.status === 'ACTIVE') { activeEv = cur; break; }
    }
    schedRes.checks.auto_activated = Boolean(activeEv) && Number(activeEv.readback?.lanes?.[0]?.max_speed_mps) <= 2.3;
    schedRes.timeline.push({ step: 'auto_activated', status: activeEv?.status, sim_s: activeEv?.activated_sim_s, readback: activeEv?.readback?.lanes?.[0] });

    // Open Event Manager screen & capture 2D Map Studio + Overlays + Active Scheduled Event
    await page.evaluate(() => window.__refluxUrban.setScreen('events'));
    await page.waitForTimeout(900);
    await page.click('button:has-text("Tìm")');
    await page.waitForTimeout(700);
    // Add simulated overlay device (config-only, never mutates protected maps!)
    const hasOvlBtn = await page.locator('button:has-text("Đặt lớp phủ")').count();
    if (hasOvlBtn > 0) {
      await page.locator('button:has-text("Đặt lớp phủ")').first().click();
      await page.waitForTimeout(600);
    }
    const ovlAfter = await api(baseUrl, adminToken, 'GET', '/api/v1/map/overlays?map_key=m01');
    mapStudioRes.checks.overlay_created_and_non_destructive = (ovlAfter.json?.devices || []).length > 0 && ovlAfter.json.devices[0].runtime_instantiated === false;
    const studioImgOk = await page.evaluate(() => {
      const img = document.querySelector('[data-panel="map-studio-2d"] img');
      return Boolean(img && img.complete && img.naturalWidth > 0);
    });
    mapStudioRes.checks.map_studio_2d_svg_rendered = studioImgOk;
    mapStudioRes.map_studio_2d_mode = 'continuous_catalog_preview_svg';

    await page.screenshot({ path: path.join(SHOT_DIR, '04_map_studio_2d_and_active_scheduled.png') });
    screenshots.push('04_map_studio_2d_and_active_scheduled.png');
    await page.evaluate(() => document.querySelector('[data-panel="map-studio-2d"]')?.scrollIntoView({ behavior: 'instant', block: 'center' }));
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(SHOT_DIR, '08_map_studio_2d_full.png') });
    screenshots.push('08_map_studio_2d_full.png');
    await page.evaluate(() => document.querySelector('.rf-page')?.scrollTo(0, 0));

    // Also test honest emergency_vehicle & adverse_weather
    const emg = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Ưu tiên xe cứu thương', category: 'emergency_vehicle', targets: [targetLane.id],
      immediate: true, priority_mode: 'GREEN_EXTENSION', severity: 'CRITICAL',
    });
    const wx = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Mưa lớn giả định', category: 'adverse_weather', targets: [],
      immediate: true, wind_limit_mps: 14, visibility_m: 350, uav_grounded: true, severity: 'HIGH',
    });
    schedRes.checks.emergency_and_weather_partial_ok =
      emg.json?.support_level === 'PARTIAL' && emg.json?.readback?.priority_mode === 'GREEN_EXTENSION' &&
      wx.json?.support_level === 'PARTIAL' && wx.json?.readback?.weather_constraint?.uav_grounded === true;

    // Wait for automatic RESTORATION of scheduled flooding event
    let restEv = null;
    for (let i = 0; i < 40; i++) {
      await page.waitForTimeout(500);
      const m = await api(baseUrl, adminToken, 'GET', '/api/v1/events/managed');
      const cur = (m.json.events || []).find((e) => e.event_id === eid);
      if (cur?.status === 'RESTORED') { restEv = cur; break; }
    }
    schedRes.checks.auto_restored = Boolean(restEv) && (restEv.readback?.restored_lanes?.[0]?.remaining_active_events || []).length === 0;
    schedRes.timeline.push({ step: 'auto_restored', status: restEv?.status, sim_s: restEv?.restored_sim_s, readback: restEv?.readback?.restored_lanes?.[0] });

    await page.waitForTimeout(600);
    await page.screenshot({ path: path.join(SHOT_DIR, '05_scheduled_event_restored.png') });
    screenshots.push('05_scheduled_event_restored.png');

    // Localization audit on Events screen
    const evTxt = await page.evaluate(() => document.body.innerText);
    locAudit.screens.events_has_dev_stage = /OC-06[DGH]/i.test(evTxt);
    locAudit.screens.events_has_raw_english_mechanism = evTxt.includes('TraCI speed cap / temporary capacity reduction');

    // Select a vehicle in 3D workspace so we can verify Inspector clears when switching to M02 (UI-02!)
    await page.evaluate(() => window.__refluxUrban.setScreen('workspace'));
    await page.waitForTimeout(500);
    await page.evaluate(() => window.__refluxUrban.selectFirstVehicle());
    await page.waitForTimeout(400);
    const inspBeforeSwitch = await page.evaluate(() => Boolean(document.querySelector('.rf-inspector')));

    // 7. Live M01 -> M02 switch: verify Inspector cleared & Event timeline isolated!
    const swPromise = api(baseUrl, adminToken, 'POST', '/api/v1/session/switch-map', { map_key: 'm02', profile: 'construction-event' });
    await page.waitForTimeout(1200);
    await swPromise;
    await waitFor(page, () => window.__refluxUrban?.getState?.().mapRevision?.includes('-m02-'), 60000, 'M02 ready');
    await waitFor(page, () => window.__refluxUrban?.getState?.().metrics?.ready, 60000, 'M02 tiles ready');
    await page.waitForTimeout(800);

    const inspAfterSwitch = await page.evaluate(() => Boolean(document.querySelector('.rf-inspector')));
    schedRes.checks.inspector_cleared_on_switch = !inspAfterSwitch;
    schedRes.inspector_before_switch = inspBeforeSwitch;
    await page.screenshot({ path: path.join(SHOT_DIR, '06_m02_clean_inspector.png') });
    screenshots.push('06_m02_clean_inspector.png');

    // Check M02 active events do NOT contain M01's flooding event
    const m02Ev = await api(baseUrl, adminToken, 'GET', '/api/v1/events/managed');
    schedRes.checks.no_m01_event_leak_into_m02 = (m02Ev.json.events || []).length === 0;
    await page.evaluate(() => window.__refluxUrban.setScreen('events'));
    await page.waitForTimeout(800);
    await page.screenshot({ path: path.join(SHOT_DIR, '07_m02_event_timeline_isolated.png') });
    screenshots.push('07_m02_event_timeline_isolated.png');

    // Clean up custom test scenario & overlay
    if (savedScen.json?.scenario_id) {
      await api(baseUrl, adminToken, 'DELETE', `/api/v1/scenarios/${savedScen.json.scenario_id}`);
    }
    for (const ov of ovlAfter.json?.devices || []) {
      await api(baseUrl, adminToken, 'DELETE', `/api/v1/map/overlays/${ov.overlay_id}?map_key=m01`);
    }
  } finally {
    await browser.close();
  }

  locAudit.passed = !Object.values(locAudit.screens).some(Boolean);
  fs.writeFileSync(path.join(OUT_DIR, 'SCHEDULED_EVENT_RESULTS.json'), JSON.stringify(schedRes, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'SCENARIO_VALIDATION_RESULTS.json'), JSON.stringify(scenRes, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'MAP_STUDIO_VERIFICATION.json'), JSON.stringify(mapStudioRes, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'LOCALIZATION_AUDIT.json'), JSON.stringify(locAudit, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'LIVE_META.json'), JSON.stringify({ screenshots, consoleErrors, pageErrors }, null, 2), 'utf-8');

  console.log('[FIX01 LIVE] sched:', JSON.stringify(schedRes.checks));
  console.log('[FIX01 LIVE] scen:', JSON.stringify(scenRes.checks));
  console.log('[FIX01 LIVE] studio:', JSON.stringify(mapStudioRes.checks));
  console.log('[FIX01 LIVE] locAudit passed:', locAudit.passed, 'consoleErrors:', consoleErrors.length, 'pageErrors:', pageErrors.length);

  const allOk =
    Object.values(schedRes.checks).every(Boolean) &&
    Object.values(scenRes.checks).every(Boolean) &&
    Object.values(mapStudioRes.checks).every(Boolean) &&
    locAudit.passed;
  if (!allOk) process.exitCode = 1;
}

main().catch((err) => { console.error('[FIX01 LIVE] ERROR:', err); process.exit(1); });
