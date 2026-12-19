/**
 * OC-06D Live End-to-End Verification Script (API + native TraCI + Edge GUI).
 * Writes EVENT_EXECUTION_RESULTS.json, UI_VERIFICATION.json, and Screenshots/*.png.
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
const OUT_DIR = args.outDir || 'E:\\1_BigProject\\_setup_ReFlux\\Evidence\\S1\\OC-06D\\20261219T055948Z';
const SHOT_DIR = path.join(OUT_DIR, 'Screenshots');
const EDGE_EXE = fs.existsSync('C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe')
  ? 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
  : 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';

fs.mkdirSync(SHOT_DIR, { recursive: true });

async function api(baseUrl, adminToken, method, urlPath, body) {
  const res = await fetch(`${baseUrl}${urlPath}`, {
    method,
    headers: {
      'X-Reflux-Token': adminToken,
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(150000),
  });
  const text = await res.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = { raw: text };
  }
  return { status: res.status, ok: res.ok, json };
}

async function issueTicket(baseUrl, adminToken, app, role = 'OPERATOR', capabilities = []) {
  const r = await api(baseUrl, adminToken, 'POST', '/api/v1/auth/issue-bootstrap', {
    app,
    role,
    ttl_s: 120,
    capabilities,
  });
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
    await page.waitForTimeout(300);
  }
  throw new Error(`TIMEOUT waiting for ${label} after ${timeoutMs}ms`);
}

async function main() {
  const active = JSON.parse(fs.readFileSync(ACTIVE_FILE, 'utf-8'));
  const baseUrl = `http://127.0.0.1:${PORT}`;
  const adminToken = active.token;

  const eventExec = {
    schema_version: 1,
    generated_at_utc: new Date().toISOString(),
    base_url: baseUrl,
    scenario_crud: {},
    capabilities: {},
    live_events: [],
    overlap_check: {},
    switch_concurrency: {},
    cache_stats: {},
    checks: {},
    screenshots: [],
    console_errors: [],
    page_errors: [],
  };

  // 1. Verify Event Capabilities (9 categories)
  const capRes = await api(baseUrl, adminToken, 'GET', '/api/v1/events/capabilities');
  const cats = capRes.json?.categories || {};
  eventExec.capabilities = cats;
  const catKeys = Object.keys(cats);
  const supportedCount = catKeys.filter((k) => cats[k].support === 'SUPPORTED').length;
  const partialCount = catKeys.filter((k) => cats[k].support === 'PARTIAL').length;
  eventExec.checks.capabilities_9_categories = catKeys.length === 9 && supportedCount === 7 && partialCount === 2;

  // 2. Verify Scenario Studio CRUD + Validation + Built-in immutability
  const listBefore = await api(baseUrl, adminToken, 'GET', '/api/v1/scenarios');
  eventExec.scenario_crud.builtin_count = (listBefore.json?.builtins || []).length;

  const badScen = await api(baseUrl, adminToken, 'POST', '/api/v1/scenarios/validate', {
    name: 'Invalid Test',
    map_key: 'm01',
    profile: 'normal',
    events: [{ category: 'construction', targets: ['DOES_NOT_EXIST_LANE_999'] }],
  });
  eventExec.scenario_crud.invalid_target_rejected = !badScen.ok;

  const createRes = await api(baseUrl, adminToken, 'POST', '/api/v1/scenarios', {
    name: 'Kich ban thu nghiem M01',
    map_key: 'm01',
    profile: 'normal',
    optimizer_mode: 'OBSERVE',
    coordination_mode: 'ENABLED',
    duration_s: 300,
    events: [],
  });
  const createdId = createRes.json?.scenario_id;
  eventExec.scenario_crud.created = createRes.ok && Boolean(createdId) && Boolean(createRes.json?.config_hash);

  const dupRes = await api(baseUrl, adminToken, 'POST', `/api/v1/scenarios/${createdId}/duplicate`, {});
  const dupId = dupRes.json?.scenario_id;
  eventExec.scenario_crud.duplicated = dupRes.ok && dupId && dupId !== createdId;

  const renRes = await api(baseUrl, adminToken, 'POST', `/api/v1/scenarios/${dupId}/rename`, {
    name: 'Kich ban M01 da doi ten',
  });
  eventExec.scenario_crud.renamed = renRes.ok && renRes.json?.name === 'Kich ban M01 da doi ten';

  const delBuiltin = await api(baseUrl, adminToken, 'DELETE', '/api/v1/scenarios/builtin-m01-normal');
  eventExec.scenario_crud.builtin_delete_blocked = !delBuiltin.ok;

  // Keep createdId momentarily so screenshot shows a saved custom scenario, delete dupId now
  if (dupId) await api(baseUrl, adminToken, 'DELETE', `/api/v1/scenarios/${dupId}`);

  // 3. Launch Edge GUI & connect to Urban Simulator
  const browser = await chromium.launch({
    executablePath: EDGE_EXE,
    headless: false,
    args: [
      '--disable-extensions',
      '--disable-translate',
      '--disable-features=Translate,TranslateUI',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-sync',
      '--lang=vi',
      '--use-gl=angle',
      '--enable-webgl',
      '--ignore-gpu-blocklist',
      '--window-size=1440,900',
    ],
  });

  try {
    const urbanTicket = await issueTicket(baseUrl, adminToken, 'urban', 'OPERATOR', ['session.lifecycle']);
    const ctx = await browser.newContext({ viewport: { width: 1400, height: 840 } });
    const page = await ctx.newPage();
    page.on('console', (m) => { if (m.type() === 'error') eventExec.console_errors.push(m.text()); });
    page.on('pageerror', (e) => eventExec.page_errors.push(String(e)));

    await page.goto(`${baseUrl}/urban#bt=${urbanTicket}`, { waitUntil: 'domcontentloaded' });
    await waitFor(
      page,
      () => {
        const s = window.__refluxUrban?.getState?.();
        return s && s.connectionState === 'connected' && s.metrics?.ready ? s : null;
      },
      90000,
      'Urban initial ready',
    );

    // Ensure M01 is running so TraCI is active
    let st = await page.evaluate(() => window.__refluxUrban.getState());
    if (st.sessionStatus === 'READY') {
      await page.click('button:has-text("Bắt đầu")');
      await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'RUNNING', 45000, 'm01 RUNNING');
    }
    await page.waitForTimeout(3000);

    // 4. Scenario Studio screenshots (saved user scenario + confirm dialog)
    await page.evaluate(() => window.__refluxUrban.setScreen('setup'));
    await page.waitForTimeout(1000);
    await page.screenshot({ path: path.join(SHOT_DIR, '01_scenario_studio.png') });
    eventExec.screenshots.push('01_scenario_studio.png');

    // Trigger ConfirmDialog while RUNNING
    await page.click('button:has-text("Áp dụng và khởi tạo")');
    await page.waitForTimeout(400);
    const hasConfirm = await page.evaluate(() => document.body.innerText.includes('Thay thế phiên mô phỏng đang chạy?'));
    eventExec.checks.confirm_dialog_while_running = hasConfirm;
    await page.screenshot({ path: path.join(SHOT_DIR, '02_scenario_confirm_dialog.png') });
    eventExec.screenshots.push('02_scenario_confirm_dialog.png');
    if (hasConfirm) await page.click('button:has-text("Giữ phiên hiện tại")');
    await page.waitForTimeout(300);

    // Check UI has zero OC-06D / OC-06H strings
    const setupText = await page.evaluate(() => document.body.innerText);
    eventExec.checks.no_dev_stage_in_setup = !/OC-06[DH]/i.test(setupText);

    // Clean up custom scenario now
    if (createdId) {
      const delRes = await api(baseUrl, adminToken, 'DELETE', `/api/v1/scenarios/${createdId}`);
      eventExec.scenario_crud.deleted = delRes.ok;
    }
    eventExec.checks.scenario_studio_crud_ok =
      eventExec.scenario_crud.invalid_target_rejected &&
      eventExec.scenario_crud.created &&
      eventExec.scenario_crud.duplicated &&
      eventExec.scenario_crud.renamed &&
      eventExec.scenario_crud.builtin_delete_blocked &&
      eventExec.scenario_crud.deleted;

    // 5. Spatial Object Search + Live Managed Events on M01
    const laneSearch = await api(baseUrl, adminToken, 'GET', '/api/v1/map/objects?kind=lane&limit=5');
    const laneItems = laneSearch.json?.items || [];
    const targetLane = laneItems[0];
    eventExec.checks.map_object_search_ok = laneSearch.ok && Boolean(targetLane?.id);

    const devSearch = await api(baseUrl, adminToken, 'GET', '/api/v1/map/objects?kind=device&limit=5');
    const camDev = (devSearch.json?.items || []).find((d) => String(d.subtype || '').includes('CAMERA')) || (devSearch.json?.items || [])[0];

    // 5a. Immediate traffic_incident with TraCI readback
    const evA = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Su co giam toc thu nghiem A',
      category: 'traffic_incident',
      targets: [targetLane.id],
      immediate: true,
      speed_mps: 3.5,
      severity: 'MEDIUM',
    });
    eventExec.live_events.push({ test: 'traffic_incident_A', status: evA.status, body: evA.json });

    // 5b. Overlapping construction on same lane (stricter 1.5 m/s)
    const evB = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Cong truong chong lap B',
      category: 'construction',
      targets: [targetLane.id],
      immediate: true,
      speed_mps: 1.5,
      severity: 'HIGH',
    });
    eventExec.live_events.push({ test: 'construction_overlap_B', status: evB.status, body: evB.json });

    // 5c. Restore B -> A MUST still restrict lane to 3.5 m/s
    const restB = await api(baseUrl, adminToken, 'POST', `/api/v1/events/managed/${evB.json.event_id}/restore`);
    eventExec.overlap_check.after_restore_B = restB.json;

    // 5d. Restore A -> lane restored cleanly
    const restA = await api(baseUrl, adminToken, 'POST', `/api/v1/events/managed/${evA.json.event_id}/restore`);
    eventExec.overlap_check.after_restore_A = restA.json;

    // 5e. Scheduled event (should start as SCHEDULED)
    const stNow = await page.evaluate(() => window.__refluxUrban.getState());
    const futureS = Math.round((stNow.simulationMs || 0) / 1000) + 60;
    const evSched = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Ngap nuoc len lich',
      category: 'flooding',
      targets: [targetLane.id],
      immediate: false,
      activate_s: futureS,
      restore_s: futureS + 60,
      speed_mps: 2.0,
      severity: 'HIGH',
    });
    eventExec.live_events.push({ test: 'flooding_scheduled', status: evSched.status, body: evSched.json });

    // 5f. Camera failure + communication failure + signal failure
    const evCam = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Mat tin hieu camera thu nghiem',
      category: 'camera_failure',
      targets: camDev ? [camDev.id] : [],
      immediate: true,
      severity: 'MEDIUM',
    });
    eventExec.live_events.push({ test: 'camera_failure', status: evCam.status, body: evCam.json });

    const evComms = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Gian doan lien lac IOC',
      category: 'communication_failure',
      targets: [],
      immediate: true,
      severity: 'HIGH',
    });
    eventExec.live_events.push({ test: 'communication_failure', status: evComms.status, body: evComms.json });

    const evSig = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Che do du phong tin hieu den',
      category: 'signal_failure',
      targets: [],
      immediate: true,
      severity: 'HIGH',
    });
    eventExec.live_events.push({ test: 'signal_failure', status: evSig.status, body: evSig.json });

    // 5g. Honest PARTIAL events
    const evEmg = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Yeu cau uu tien xe cuu thuong',
      category: 'emergency_vehicle',
      targets: [targetLane.id],
      immediate: true,
      severity: 'CRITICAL',
    });
    const evWeather = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
      name: 'Mua lon anh huong UAV',
      category: 'adverse_weather',
      targets: [],
      immediate: true,
      severity: 'MEDIUM',
    });
    eventExec.live_events.push({ test: 'emergency_vehicle', status: evEmg.status, body: evEmg.json });
    eventExec.live_events.push({ test: 'adverse_weather', status: evWeather.status, body: evWeather.json });

    // 6. Event Manager screenshot while events are active & scheduled
    await page.evaluate(() => window.__refluxUrban.setScreen('events'));
    await page.waitForTimeout(1200);
    await page.fill('input[placeholder="Nhập mã đối tượng..."]', '');
    await page.click('button:has-text("Tìm")');
    await page.waitForTimeout(700);
    const evText = await page.evaluate(() => document.body.innerText);
    eventExec.checks.no_dev_stage_in_events = !/OC-06[DH]/i.test(evText);
    await page.screenshot({ path: path.join(SHOT_DIR, '03_event_manager_studio.png') });
    eventExec.screenshots.push('03_event_manager_studio.png');

    // Click spatial preview on first candidate
    const hasPreviewBtn = await page.locator('button:has-text("Xem trước")').count();
    if (hasPreviewBtn > 0) {
      await page.locator('button:has-text("Xem trước")').first().click();
      await page.waitForTimeout(1200);
      await page.screenshot({ path: path.join(SHOT_DIR, '04_spatial_preview_3d.png') });
      eventExec.screenshots.push('04_spatial_preview_3d.png');
    }

    // Restore remaining active events & cancel scheduled
    for (const eid of [evSched.json?.event_id, evCam.json?.event_id, evComms.json?.event_id, evSig.json?.event_id, evEmg.json?.event_id, evWeather.json?.event_id]) {
      if (eid) await api(baseUrl, adminToken, 'POST', `/api/v1/events/managed/${eid}/restore`);
    }

    // Replay & Results screenshot (verify zero OC-06H text)
    await page.evaluate(() => window.__refluxUrban.setScreen('results'));
    await page.waitForTimeout(800);
    const resText = await page.evaluate(() => document.body.innerText);
    eventExec.checks.no_dev_stage_in_results = !/OC-06[DH]/i.test(resText);
    await page.screenshot({ path: path.join(SHOT_DIR, '05_replay_results_clean.png') });
    eventExec.screenshots.push('05_replay_results_clean.png');

    // Evaluate live event checks
    const laneRbA = evA.json?.readback?.lanes?.[0];
    const laneRbB = evB.json?.readback?.lanes?.[0];
    const restRbB = restB.json?.readback?.restored_lanes?.[0];
    const restRbA = restA.json?.readback?.restored_lanes?.[0];
    eventExec.checks.incident_traci_readback = evA.json?.status === 'ACTIVE' && Number(laneRbA?.max_speed_mps) <= 3.6;
    eventExec.checks.construction_overlap_active = evB.json?.status === 'ACTIVE' && Number(laneRbB?.max_speed_mps) <= 1.6;
    eventExec.checks.overlap_restore_B_retains_A =
      restB.json?.status === 'RESTORED' &&
      Math.abs(Number(restRbB?.max_speed_mps) - 3.5) <= 0.05 &&
      (restRbB?.remaining_active_events || []).includes(evA.json?.event_id);
    eventExec.checks.overlap_restore_A_ok =
      restA.json?.status === 'RESTORED' &&
      (restRbA?.remaining_active_events || []).length === 0;
    eventExec.checks.scheduled_event_created = evSched.json?.status === 'SCHEDULED';
    eventExec.checks.device_and_fallback_events_ok = evCam.json?.status === 'ACTIVE' && evComms.json?.status === 'ACTIVE' && evSig.json?.status === 'ACTIVE';
    eventExec.checks.builtins_nonzero = eventExec.scenario_crud.builtin_count > 0;
    eventExec.checks.partial_events_honest = evEmg.json?.support_level === 'PARTIAL' && evWeather.json?.support_level === 'PARTIAL';

    // 7. Concurrent map-switch rejection & warm cache hit verification
    const sw1 = api(baseUrl, adminToken, 'POST', '/api/v1/session/switch-map', { map_key: 'm02', profile: 'construction-event' });
    await new Promise((r) => setTimeout(r, 400));
    const sw2 = await api(baseUrl, adminToken, 'POST', '/api/v1/session/switch-map', { map_key: 'm03', profile: 'normal' });
    const rSw1 = await sw1;
    eventExec.switch_concurrency = {
      first_status: rSw1.status,
      first_timings: rSw1.json?.timings_ms || null,
      second_status: sw2.status,
      second_body: sw2.json,
    };
    eventExec.checks.concurrent_switch_rejected = !sw2.ok && (sw2.status === 409 || sw2.status === 400 || String(JSON.stringify(sw2.json)).includes('SWITCH_IN_PROGRESS'));

    await waitFor(page, () => window.__refluxUrban?.getState?.().mapRevision?.includes('-m02-'), 60000, 'M02 ready');
    await page.evaluate(() => window.__refluxUrban.setScreen('workspace'));
    await waitFor(page, () => window.__refluxUrban?.getState?.().metrics?.ready, 60000, 'M02 tiles ready');
    await page.waitForTimeout(1000);
    await page.screenshot({ path: path.join(SHOT_DIR, '06_m02_switched.png') });
    eventExec.screenshots.push('06_m02_switched.png');

    // Warm switch back to M01 -> must hit static cache!
    const swWarm = await api(baseUrl, adminToken, 'POST', '/api/v1/session/switch-map', { map_key: 'm01', profile: 'normal' });
    eventExec.switch_concurrency.warm_m01_timings = swWarm.json?.timings_ms || null;
    const cacheRes = await api(baseUrl, adminToken, 'GET', '/api/v1/cache/stats');
    eventExec.cache_stats = cacheRes.json;
    eventExec.checks.warm_cache_hit = (cacheRes.json?.hits || 0) + (cacheRes.json?.sha_hits || 0) > 0;
  } finally {
    await browser.close();
  }

  fs.writeFileSync(path.join(OUT_DIR, 'EVENT_EXECUTION_RESULTS.json'), JSON.stringify(eventExec, null, 2), 'utf-8');
  console.log('[OC-06D LIVE] Checks:', JSON.stringify(eventExec.checks, null, 2));
  const failed = Object.entries(eventExec.checks).filter(([, v]) => !v);
  if (failed.length > 0) {
    console.error('[OC-06D LIVE] FAILED CHECKS:', failed);
    process.exitCode = 1;
  }
}

main().catch((err) => {
  console.error('[OC-06D LIVE] ERROR:', err);
  process.exit(1);
});
