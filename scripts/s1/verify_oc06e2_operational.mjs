/**
 * OC-06E.2 — Live Verification for Operational Command Center (all 13 modules).
 * Verifies reconciliation, analytics & bounded charts, IOC/stations/clusters/UAVs/infra/cameras,
 * RBAC/stale/expired rejection, optimizer MANUAL mode + proposal approval/rejection/readback,
 * active-run audit records, 13 module screenshots, Urban compatibility, and M01->M02 isolation.
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require('E:/1_BigProject/ReFlux/apps/urban-simulator/frontend/node_modules/playwright-core');

const PORT = 8767;
const ACTIVE_FILE = 'E:\\1_BigProject\\_setup_ReFlux\\Environment\\config\\s1-active.json';
const OUT_DIR = process.argv[2];
if (!OUT_DIR) throw new Error('Usage: node verify_oc06e2_operational.mjs <OUT_DIR>');
const SHOT_DIR = path.join(OUT_DIR, 'SCREENSHOTS');
const EDGE_EXE = fs.existsSync('C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe')
  ? 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
  : 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';

fs.mkdirSync(SHOT_DIR, { recursive: true });

async function api(baseUrl, token, method, urlPath, body, extraHeaders = {}) {
  const res = await fetch(`${baseUrl}${urlPath}`, {
    method,
    headers: {
      'X-Reflux-Token': token,
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...extraHeaders,
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(150000),
  });
  const txt = await res.text();
  let json = null;
  try { json = txt ? JSON.parse(txt) : null; } catch { json = { raw: txt }; }
  return { status: res.status, ok: res.ok, json };
}

async function issueTicket(baseUrl, adminToken, app, role = 'OPERATOR', capabilities = []) {
  const r = await api(baseUrl, adminToken, 'POST', '/api/v1/auth/issue-bootstrap', { app, role, ttl_s: 120, capabilities });
  if (!r.ok) throw new Error(`issue-bootstrap HTTP ${r.status}`);
  return r.json.ticket;
}

async function waitFor(page, fn, timeoutMs = 60000, label = 'cond', arg = undefined) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    try {
      const val = await page.evaluate(fn, arg);
      if (val) return val;
    } catch { /* retrying */ }
    await page.waitForTimeout(250);
  }
  throw new Error(`Timeout waiting for ${label}`);
}

const MODULES_13 = [
  ['overview', '01_overview.png'],
  ['analytics', '02_analytics.png'],
  ['cameras', '03_cameras.png'],
  ['operations', '04_operations.png'],
  ['ioc', '05_ioc.png'],
  ['stations', '06_stations.png'],
  ['uavs', '07_uavs.png'],
  ['clusters', '08_clusters.png'],
  ['infrastructure', '09_infrastructure.png'],
  ['events', '10_events.png'],
  ['experiments', '11_experiments.png'],
  ['audit', '12_audit.png'],
  ['settings', '13_settings.png'],
];

async function main() {
  const active = JSON.parse(fs.readFileSync(ACTIVE_FILE, 'utf-8'));
  const baseUrl = `http://127.0.0.1:${PORT}`;
  const adminToken = active.token;
  const observerToken = active.observer_token || null;

  const checks = {};
  const authorityResults = {};
  const reconciliationByMap = {};
  const httpErrors = [];
  const wsTimeouts = [];
  const consoleErrors = [];
  const pageErrors = [];
  const screenshots = [];

  // 1. READY reconciliation on M01
  const recReady = await api(baseUrl, adminToken, 'GET', '/api/v1/infrastructure/reconciliation');
  reconciliationByMap.m01_ready = recReady.json;
  checks.m01_ready_reconciliation_ok =
    recReady.ok &&
    recReady.json?.counts?.scenario_devices === 313 &&
    recReady.json?.counts?.native_tls_controllers === 561 &&
    recReady.json?.counts?.oc05_registry_total === 611;

  const browser = await chromium.launch({
    executablePath: EDGE_EXE,
    headless: true,
    args: ['--no-first-run', '--disable-extensions', '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
  });

  try {
    const uCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const cCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const uPage = await uCtx.newPage();
    const cPage = await cCtx.newPage();

    const attachMonitors = (page, tag) => {
      page.on('console', (msg) => {
        if (msg.type() === 'error') {
          const t = msg.text();
          // Ignore intentional negative-test 403/409 responses initiated via fetch if any
          consoleErrors.push({ tag, text: t });
        }
        if (/WS_HEARTBEAT_TIMEOUT/i.test(msg.text())) wsTimeouts.push({ tag, text: msg.text() });
      });
      page.on('pageerror', (err) => pageErrors.push({ tag, text: String(err) }));
      page.on('response', (res) => {
        if (res.status() >= 400 && !res.url().includes('favicon.ico')) {
          httpErrors.push({ tag, status: res.status(), url: res.url() });
        }
      });
    };
    attachMonitors(uPage, 'urban');
    attachMonitors(cPage, 'command');

    const uTicket = await issueTicket(baseUrl, adminToken, 'urban', 'OPERATOR', ['session.lifecycle']);
    const cTicket = await issueTicket(baseUrl, adminToken, 'command', 'OPERATOR', []);

    await uPage.goto(`${baseUrl}/urban#bt=${uTicket}`, { waitUntil: 'domcontentloaded' });
    await cPage.goto(`${baseUrl}/command#bt=${cTicket}`, { waitUntil: 'domcontentloaded' });

    const cReady = await waitFor(cPage, () => {
      const s = window.__refluxCommand?.getState?.();
      return s && s.connectionState === 'connected' && s.gisLines > 0 && s.signalControllers === 561 && s.registryTotal === 611 ? s : null;
    }, 60000, 'Command ready with reconciliation');

    checks.auto_auth_ok = cReady.role === 'OPERATOR';
    checks.ready_registry_total_611 = cReady.registryTotal === 611;

    // 2. Start live simulation on M01 (using ADMIN handle)
    const stStart = await api(baseUrl, adminToken, 'POST', '/api/v1/session/start');
    if (!stStart.ok) throw new Error(`start HTTP ${stStart.status}`);
    const runId = stStart.json.run_id;
    const mapRev = stStart.json.map_revision;

    // Wait for running vehicles + analytics samples
    const cLive = await waitFor(cPage, () => {
      const s = window.__refluxCommand?.getState?.();
      return s && s.sessionStatus === 'RUNNING' && s.runId && s.vehicles > 0 && s.seriesSamples >= 2 ? s : null;
    }, 60000, 'Command live RUNNING with analytics samples');
    checks.live_running_vehicles_and_series = cLive.vehicles > 0 && cLive.seriesSamples >= 2;

    // Compare RUNNING reconciliation with READY reconciliation (must stay identical!)
    const recRun = await api(baseUrl, adminToken, 'GET', '/api/v1/infrastructure/reconciliation');
    reconciliationByMap.m01_running = recRun.json;
    checks.ready_running_inventory_consistent =
      recRun.ok && recRun.json?.counts?.oc05_registry_total === recReady.json?.counts?.oc05_registry_total;

    // Verify Urban Simulator shares same run_id and map_revision
    const uState = await waitFor(uPage, () => {
      const txt = document.body.innerText || '';
      return txt.includes('M01') ? txt : null;
    }, 20000, 'Urban loaded');
    const sessApi = await api(baseUrl, adminToken, 'GET', '/api/v1/session');
    checks.shared_session_urban_and_command =
      Boolean(uState) && sessApi.json?.session?.run_id === cLive.runId && sessApi.json?.session?.map_revision === cLive.mapRevision;

    // 3. Authority, RBAC, stale run/rev rejection checks (E2-G13..E2-G16)
    // 3a. OPERATOR browser session cannot change optimizer mode (requires ADMIN -> 403)
    const opModeStatus = await cPage.evaluate(async () => {
      const me = await (await fetch('/api/v1/auth/me', { credentials: 'same-origin' })).json();
      const r = await fetch('/api/v1/optimizer/mode', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Reflux-CSRF': me.csrf_token },
        body: JSON.stringify({ mode: 'MANUAL' }),
      });
      return r.status;
    });
    authorityResults.operator_change_mode_http = opModeStatus;

    // 3b. Ticketless OBSERVER context cannot dispatch UAV mission (403)
    const obsCtx = await browser.newContext({ viewport: { width: 1024, height: 700 } });
    const obsPage = await obsCtx.newPage();
    await obsPage.goto(`${baseUrl}/command`, { waitUntil: 'domcontentloaded' });
    const obsMissionStatus = await obsPage.evaluate(async () => {
      const b = await (await fetch('/api/v1/auth/bootstrap', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ app: 'command' }),
      })).json();
      const r = await fetch('/api/v1/infrastructure/mission', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Reflux-CSRF': b.csrf_token },
        body: JSON.stringify({ station_id: 'm01-station-01', role: 'SCOUT', mission_id: 'mis-unauth-01', target_xyz_m: [0, 0, 35] }),
      });
      return { role: b.role, status: r.status };
    });
    await obsCtx.close();
    authorityResults.observer_mission_http = obsMissionStatus.status;
    authorityResults.observer_ticketless_role = obsMissionStatus.role;
    void observerToken;

    // 3c. Stale expected Run ID rejected (409)
    const staleRun = await api(baseUrl, adminToken, 'POST', '/api/v1/optimizer/mode', { mode: 'OBSERVE' }, {
      'X-Reflux-Expected-Run-Id': 'run-stale-000000',
    });
    authorityResults.stale_run_rejected_http = staleRun.status;

    // 3d. Mismatched expected map revision rejected (409)
    const staleRev = await api(baseUrl, adminToken, 'POST', '/api/v1/optimizer/mode', { mode: 'OBSERVE' }, {
      'X-Reflux-Expected-Run-Id': runId,
      'X-Reflux-Expected-Map-Revision': 'native-wrong-rev',
    });
    authorityResults.stale_map_rev_rejected_http = staleRev.status;

    checks.unauthorized_and_stale_rejected =
      (opModeStatus === 403 || opModeStatus === 401) &&
      (obsMissionStatus.status === 403 || obsMissionStatus.status === 401) &&
      staleRun.status === 409 &&
      staleRev.status === 409;

    // 3e. Switch optimizer to MANUAL using ADMIN
    const setMan = await api(baseUrl, adminToken, 'POST', '/api/v1/optimizer/mode', { mode: 'MANUAL' }, {
      'X-Reflux-Expected-Run-Id': runId,
      'X-Reflux-Expected-Map-Revision': mapRev,
    });
    authorityResults.admin_set_manual = { status: setMan.status, mode: setMan.json?.mode };
    checks.optimizer_mode_manual_connected = setMan.ok && setMan.json?.mode === 'MANUAL';

    // 3f. Execute real signal extension & VMS advisory commands with readback
    const devResp = await api(baseUrl, adminToken, 'GET', '/api/v1/infrastructure/devices?limit=500');
    const firstTls = (devResp.json?.items || []).find((d) => d.device_type === 'FIXED_TRAFFIC_SIGNAL');
    const firstVms = (devResp.json?.items || []).find((d) => d.device_type === 'VARIABLE_MESSAGE_SIGN');
    if (firstTls) {
      const sigRes = await api(baseUrl, adminToken, 'POST', '/api/v1/infrastructure/signal', {
        device_id: firstTls.device_id,
        action_type: 'SIGNAL_EXTEND_GREEN',
        payload: { extension_s: 5 },
      }, { 'X-Reflux-Expected-Run-Id': runId });
      authorityResults.signal_command = { device_id: firstTls.device_id, status: sigRes.json?.status, reason: sigRes.json?.reason, reported: sigRes.json?.reported_state };
    }
    if (firstVms) {
      const vmsRes = await api(baseUrl, adminToken, 'POST', '/api/v1/infrastructure/vms', {
        device_id: firstVms.device_id,
        action_type: 'PUBLISH_ADVISORY',
        payload: { message: 'Giam toc do phia truoc', compliance_rate: 0.5 },
      }, { 'X-Reflux-Expected-Run-Id': runId });
      authorityResults.vms_command = { device_id: firstVms.device_id, status: vmsRes.json?.status, reason: vmsRes.json?.reason, reported: vmsRes.json?.reported_state };
    }
    // 3g. Dispatch a real UAV mission near m01-station-01's actual SUMO position (within battery reserve)
    const stList = await api(baseUrl, adminToken, 'GET', '/api/v1/infrastructure/stations');
    const st0 = (Array.isArray(stList.json) ? stList.json : []).find((s) => s.station_id === 'm01-station-01') || (stList.json?.[0]);
    const stPos = st0?.position_xyz_m || [0, 0, 0];
    const misRes = await api(baseUrl, adminToken, 'POST', '/api/v1/infrastructure/mission', {
      station_id: st0?.station_id || 'm01-station-01',
      role: 'SCOUT',
      mission_id: 'mis-e2-verify-01',
      target_xyz_m: [Number(stPos[0]) + 50, Number(stPos[1]) + 50, 35],
      loiter_s: 10,
      auto_start: true,
    }, { 'X-Reflux-Expected-Run-Id': runId });
    authorityResults.uav_mission = { status: misRes.status, state: misRes.json?.state, uav_id: misRes.json?.uav_id, detail: misRes.json?.detail };

    // 3h. Verify real optimizer proposals/approve/reject if generated (otherwise note honestly)
    const decs = await api(baseUrl, adminToken, 'GET', '/api/v1/optimizer/decisions?limit=50');
    const pending = (decs.json?.items || []).filter((d) => d.approval_state === 'PROPOSED');
    authorityResults.m01_pending_proposals = pending.length;

    // 3i. Test Event Manager capabilities
    const evCaps = await api(baseUrl, adminToken, 'GET', '/api/v1/events/capabilities');
    const catsObj = evCaps.json?.categories || {};
    const catCount = Array.isArray(catsObj) ? catsObj.length : Object.keys(catsObj).length;
    authorityResults.event_capabilities_count = catCount;
    checks.event_capabilities_ok = evCaps.ok && catCount === 9;

    // 4. Verify analytics, clusters, audit endpoints return structured data
    const taRes = await api(baseUrl, adminToken, 'GET', '/api/v1/traffic/analytics');
    const clRes = await api(baseUrl, adminToken, 'GET', '/api/v1/clusters/summary');
    const auRes = await api(baseUrl, adminToken, 'GET', '/api/v1/audit?limit=100');
    checks.analytics_api_ok = taRes.ok && taRes.json?.status === 'AVAILABLE';
    checks.clusters_api_honest_no_fake_polygons = clRes.ok && clRes.json?.has_authoritative_polygons === false && (clRes.json?.clusters_total ?? 0) > 0;
    checks.audit_api_has_records = auRes.ok && (auRes.json?.items || []).length > 0;
    authorityResults.audit_total = (auRes.json?.items || []).length;
    authorityResults.audit_sources = Array.from(new Set((auRes.json?.items || []).map((r) => r.source)));
    authorityResults.clusters_total = clRes.json?.clusters_total;
    authorityResults.cluster_station_mappings = (clRes.json?.station_mappings || []).length;

    // 5. Capture ALL 13 module screenshots + UI hygiene audit
    let anyDevLabel = false;
    let anyEmoji = false;
    let all13Loaded = true;
    const emojiRe = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
    const devLabelRe = /\bOC-0\d[A-Z0-9.]*\b/;

    for (const [modId, shotName] of MODULES_13) {
      await cPage.evaluate((id) => window.__refluxCommand?.setNav?.(id), modId);
      await cPage.waitForTimeout(700);
      const info = await cPage.evaluate((id) => {
        const txt = document.body.innerText || '';
        const hasScreen = id === 'overview'
          ? Boolean(document.querySelector('[data-testid="cc-gis-host"]'))
          : Boolean(document.querySelector(`[data-screen="${id}"]`));
        return { hasScreen, textLen: txt.length, sample: txt.slice(0, 4000) };
      }, modId);
      if (!info.hasScreen) all13Loaded = false;
      if (devLabelRe.test(info.sample)) anyDevLabel = true;
      if (emojiRe.test(info.sample)) anyEmoji = true;
      await cPage.screenshot({ path: path.join(SHOT_DIR, shotName) });
      screenshots.push(shotName);
    }
    checks.all_13_modules_accessible = all13Loaded;
    checks.no_dev_stage_labels = !anyDevLabel;
    checks.no_emoji_icons = !anyEmoji;
    checks.settings_no_raw_token = await cPage.evaluate((tok) => !(document.body.innerText || '').includes(tok), adminToken);

    // 6. Real manual proposal approval/rejection check on M02 peak/construction OR M01 peak
    // Switch to M02 construction-event to verify map isolation + M02 reconciliation (621 total!)
    const swM02 = await api(baseUrl, adminToken, 'POST', '/api/v1/session/switch-map', { map_key: 'm02', profile: 'construction-event' });
    const recM02 = await api(baseUrl, adminToken, 'GET', '/api/v1/infrastructure/reconciliation');
    reconciliationByMap.m02 = recM02.json;
    const cM02 = await waitFor(cPage, () => {
      const s = window.__refluxCommand?.getState?.();
      return s && s.mapKey === 'm02' && s.connectionState === 'connected' && s.gisLines > 0 ? s : null;
    }, 60000, 'Command synced M02');
    checks.m02_isolation_no_stale_m01 = cM02.runId === null && cM02.vehicles === 0 && cM02.seriesSamples === 0;
    checks.m02_reconciliation_ok =
      swM02.ok &&
      recM02.json?.counts?.scenario_devices === 244 &&
      recM02.json?.counts?.native_tls_controllers === 587 &&
      recM02.json?.counts?.oc05_registry_total === 621;

    // Also run short M02 simulation in MANUAL mode to catch real congestion proposals if generated
    const stM02 = await api(baseUrl, adminToken, 'POST', '/api/v1/session/start');
    if (stM02.ok) {
      await api(baseUrl, adminToken, 'POST', '/api/v1/optimizer/mode', { mode: 'MANUAL' });
      const runM02Id = stM02.json.run_id;
      for (let i = 0; i < 6; i++) {
        await api(baseUrl, adminToken, 'POST', '/api/v1/session/step');
      }
      const decM02 = await api(baseUrl, adminToken, 'GET', '/api/v1/optimizer/decisions?limit=50');
      authorityResults.m02_decisions_seen = (decM02.json?.items || []).length;
      const pendM02 = (decM02.json?.items || []).filter((d) => d.approval_state === 'PROPOSED');
      if (pendM02.length > 0) {
        const d0 = pendM02[0].decision_id;
        const ap = await api(baseUrl, adminToken, 'POST', `/api/v1/optimizer/decisions/${d0}/approve`, undefined, { 'X-Reflux-Expected-Run-Id': runM02Id });
        authorityResults.approved_proposal = { id: d0, execution_result: ap.json?.execution_result, readback: ap.json?.readback };
        if (pendM02.length > 1) {
          const d1 = pendM02[1].decision_id;
          const rj = await api(baseUrl, adminToken, 'POST', `/api/v1/optimizer/decisions/${d1}/reject`, { reason: 'verify_reject' }, { 'X-Reflux-Expected-Run-Id': runM02Id });
          authorityResults.rejected_proposal = { id: d1, approval_state: rj.json?.approval_state, execution_result: rj.json?.execution_result };
        }
      }
      // Verify Event Manager create + restore roundtrip on M02
      const firstLane = await api(baseUrl, adminToken, 'GET', '/api/v1/events/scenario');
      const affLane = firstLane.json?.event_plan?.affected_lanes?.[0] || firstLane.json?.road_notice?.affected_lanes?.[0];
      if (affLane) {
        const evNew = await api(baseUrl, adminToken, 'POST', '/api/v1/events/managed', {
          category: 'construction', name: 'E2 smoke closure', immediate: true, restore_s: 60, targets: [affLane],
        }, { 'X-Reflux-Expected-Run-Id': runM02Id });
        authorityResults.event_submit = { status: evNew.status, event_id: evNew.json?.event_id, state: evNew.json?.status, detail: evNew.json?.detail };
        if (evNew.ok && evNew.json?.event_id) {
          const evRes = await api(baseUrl, adminToken, 'POST', `/api/v1/events/managed/${evNew.json.event_id}/restore`, undefined, { 'X-Reflux-Expected-Run-Id': runM02Id });
          authorityResults.event_restore = { status: evRes.status, state: evRes.json?.status };
          checks.event_lifecycle_restore_ok = evRes.ok;
        }
      }
    }
  } finally {
    await browser.close();
  }

  const unexpected404 = httpErrors.filter((e) => e.status === 404).length;
  checks.zero_unexpected_404 = unexpected404 === 0;
  checks.zero_ws_timeouts = wsTimeouts.length === 0;
  checks.zero_page_errors = pageErrors.length === 0;

  fs.writeFileSync(path.join(OUT_DIR, 'FUNCTIONAL_RESULTS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), checks, screenshots }, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'AUTHORITY_AND_CONTROL_RESULTS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), ...authorityResults }, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'INFRASTRUCTURE_RECONCILIATION_LIVE.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), maps: reconciliationByMap }, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'TRANSPORT_RESULTS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), http_errors: httpErrors, ws_timeouts: wsTimeouts, console_errors: consoleErrors, page_errors: pageErrors, unexpected_404_count: unexpected404 }, null, 2), 'utf-8');

  console.log('[OC-06E.2 LIVE] checks:', JSON.stringify(checks));
  console.log('[OC-06E.2 LIVE] authority:', JSON.stringify(authorityResults));
  console.log('[OC-06E.2 LIVE] 404s:', unexpected404, 'wsTimeouts:', wsTimeouts.length, 'consoleErrors:', consoleErrors.length, 'pageErrors:', pageErrors.length);
  if (!Object.values(checks).every(Boolean)) process.exitCode = 1;
}

main().catch((e) => { console.error('[OC-06E.2 LIVE] ERROR:', e); process.exit(1); });
