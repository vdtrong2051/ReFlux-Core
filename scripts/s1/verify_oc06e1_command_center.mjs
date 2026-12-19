/**
 * OC-06E.1 — Live Verification for Restored Command Center Foundation & 2D Operational GIS.
 * Tests auto-auth, READY infrastructure, live RUNNING telemetry, object search/inspector,
 * 13-module navigation, intentional reconnect, simultaneous Urban + Command, and M01-M04 GIS smoke.
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require('E:/1_BigProject/ReFlux/apps/urban-simulator/frontend/node_modules/playwright-core');

const PORT = 8767;
const ACTIVE_FILE = 'E:\\1_BigProject\\_setup_ReFlux\\Environment\\config\\s1-active.json';
const OUT_DIR = process.argv[2] || 'E:\\1_BigProject\\_setup_ReFlux\\Evidence\\S1\\OC-06E.1\\20261219T160901Z';
const SHOT_DIR = path.join(OUT_DIR, 'SCREENSHOTS');
const EDGE_EXE = fs.existsSync('C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe')
  ? 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
  : 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';

fs.mkdirSync(SHOT_DIR, { recursive: true });

async function api(baseUrl, adminToken, method, urlPath, body) {
  const res = await fetch(`${baseUrl}${urlPath}`, {
    method,
    headers: { 'X-Reflux-Token': adminToken, ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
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

async function waitFor(page, fn, timeoutMs = 90000, label = 'cond', arg = undefined) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    try {
      const v = await page.evaluate(fn, arg);
      if (v) return v;
    } catch {}
    await page.waitForTimeout(250);
  }
  throw new Error(`TIMEOUT waiting for ${label} after ${timeoutMs}ms`);
}

async function main() {
  const active = JSON.parse(fs.readFileSync(ACTIVE_FILE, 'utf-8'));
  const baseUrl = `http://127.0.0.1:${PORT}`;
  const adminToken = active.token;

  const httpErrors = [];
  const consoleErrors = [];
  const pageErrors = [];
  const wsTimeouts = [];
  const screenshots = [];
  const gisSmoke = {};
  const checks = {};
  const perf = {};

  const browser = await chromium.launch({
    executablePath: EDGE_EXE,
    headless: false,
    args: ['--disable-extensions', '--lang=vi', '--use-gl=angle', '--enable-webgl', '--ignore-gpu-blocklist', '--window-size=1440,900'],
  });

  try {
    const cmdTicket = await issueTicket(baseUrl, adminToken, 'command', 'OPERATOR', []);
    const urbanTicket = await issueTicket(baseUrl, adminToken, 'urban', 'OPERATOR', ['session.lifecycle']);

    const ctxC = await browser.newContext({ viewport: { width: 1440, height: 860 } });
    const ctxU = await browser.newContext({ viewport: { width: 1280, height: 760 } });
    const cPage = await ctxC.newPage();
    const uPage = await ctxU.newPage();

    const attachMon = (page, who) => {
      page.on('response', (res) => {
        if (res.status() >= 400) {
          httpErrors.push({ client: who, status: res.status(), method: res.request().method(), url: res.url() });
        }
      });
      page.on('console', (m) => {
        const t = m.text();
        if (t.includes('WS_HEARTBEAT_TIMEOUT')) wsTimeouts.push({ client: who, msg: t });
        if (m.type() === 'error') consoleErrors.push({ client: who, msg: t });
      });
      page.on('pageerror', (e) => pageErrors.push({ client: who, msg: String(e) }));
    };
    attachMon(cPage, 'command');
    attachMon(uPage, 'urban');

    // 1. Auto-auth both apps simultaneously
    const tNav0 = Date.now();
    await cPage.goto(`${baseUrl}/command#bt=${cmdTicket}`, { waitUntil: 'domcontentloaded' });
    await uPage.goto(`${baseUrl}/urban#bt=${urbanTicket}`, { waitUntil: 'domcontentloaded' });

    const cReady = await waitFor(cPage, () => {
      const s = window.__refluxCommand?.getState?.();
      return s && s.connectionState === 'connected' && s.gisLines > 0 ? s : null;
    }, 60000, 'Command Center M01 GIS ready');
    perf.command_initial_ready_ms = Date.now() - tNav0;

    await waitFor(uPage, () => {
      const s = window.__refluxUrban?.getState?.();
      return s && s.connectionState === 'connected' ? s : null;
    }, 60000, 'Urban connected');

    const hasPwdInput = await cPage.evaluate(() => Boolean(document.querySelector('input[type="password"]')));
    checks.auto_auth_no_manual_token = !hasPwdInput && cReady.role === 'OPERATOR' && !cPage.url().includes('#bt=');
    checks.ready_infrastructure_visible = cReady.gisDevices > 0 && cReady.signalControllers > 0 && cReady.gisLines > 0;
    const readyVehText = await cPage.locator('[data-testid="vehicle-count"]').innerText();
    checks.ready_kpi_not_fake_zero = readyVehText.trim() === '—';

    const uState0 = await uPage.evaluate(() => window.__refluxUrban.getState());
    checks.shared_session_same_map_rev = uState0.mapRevision === cReady.mapRevision;

    // Verify 13 nav items & no OC-06 dev-stage strings in visible UI
    const navCount = await cPage.locator('[data-cc-nav]').count();
    const visibleText = await cPage.evaluate(() => document.body.innerText);
    checks.nav_13_modules = navCount === 13;
    checks.no_dev_stage_labels = !/OC-06[A-Z]/i.test(visibleText);
    checks.no_emoji_icons = !/[\u2600-\u27BF\u{1F300}-\u{1FAFF}]/u.test(visibleText);

    await cPage.bringToFront();
    await cPage.waitForTimeout(800);
    await cPage.screenshot({ path: path.join(SHOT_DIR, '01_cc_m01_ready_overview.png') });
    screenshots.push('01_cc_m01_ready_overview.png');
    gisSmoke.m01 = { lines: cReady.gisLines, junctions: cReady.gisJunctions, signal_controllers: cReady.signalControllers, devices: cReady.gisDevices, map_revision: cReady.mapRevision };

    // 2. Start M01 -> live RUNNING vehicles & signals
    await api(baseUrl, adminToken, 'POST', '/api/v1/session/start');
    await waitFor(cPage, () => {
      const s = window.__refluxCommand?.getState?.();
      return s && s.sessionStatus === 'RUNNING' && s.vehicles > 0 ? s : null;
    }, 45000, 'Command M01 RUNNING with vehicles');
    await cPage.waitForTimeout(4000);
    const cLive = await cPage.evaluate(() => window.__refluxCommand.getState());
    const uLive = await uPage.evaluate(() => window.__refluxUrban.getState());
    checks.live_vehicles_and_signals = cLive.vehicles > 0 && cLive.signalsLive > 0;
    checks.shared_run_id_live = Boolean(cLive.runId) && cLive.runId === uLive.runId;

    await cPage.screenshot({ path: path.join(SHOT_DIR, '02_cc_m01_running_live.png') });
    screenshots.push('02_cc_m01_running_live.png');

    // Select a device & verify Inspector
    const pickedDev = await cPage.evaluate(() => window.__refluxCommand.selectFirstDevice());
    await cPage.waitForTimeout(400);
    const inspTxt = await cPage.evaluate(() => document.querySelector('.inspector')?.innerText || '');
    checks.inspector_and_search_work = pickedDev && inspTxt.includes('Mã thiết bị');
    await cPage.screenshot({ path: path.join(SHOT_DIR, '03_cc_m01_inspector.png') });
    screenshots.push('03_cc_m01_inspector.png');

    // Verify search box works
    await cPage.fill('input[placeholder*="Tìm thiết bị"]', 'm01-cam');
    await cPage.waitForTimeout(300);
    const searchHits = await cPage.locator('.search-results button').count();
    checks.search_returns_matches = searchHits > 0;
    await cPage.fill('input[placeholder*="Tìm thiết bị"]', '');

    // Navigate to Hạ tầng & verify inspector is hidden (no stale unrelated inspector!)
    await cPage.evaluate(() => window.__refluxCommand.setNav('infrastructure'));
    await cPage.waitForTimeout(500);
    checks.inspector_hidden_on_other_nav = !(await cPage.evaluate(() => Boolean(document.querySelector('.inspector'))));
    await cPage.screenshot({ path: path.join(SHOT_DIR, '04_cc_infrastructure_module.png') });
    screenshots.push('04_cc_infrastructure_module.png');

    // Navigate to Cài đặt & capture
    await cPage.evaluate(() => window.__refluxCommand.setNav('settings'));
    await cPage.waitForTimeout(400);
    const settingsTxt = await cPage.evaluate(() => document.body.innerText);
    checks.settings_no_raw_token = !settingsTxt.includes(adminToken);
    await cPage.screenshot({ path: path.join(SHOT_DIR, '05_cc_settings_module.png') });
    screenshots.push('05_cc_settings_module.png');

    // Back to Overview & intentional reconnect
    await cPage.evaluate(() => window.__refluxCommand.setNav('overview'));
    const tRec0 = Date.now();
    await cPage.click('button:has-text("Kết nối lại")');
    await waitFor(cPage, () => window.__refluxCommand.getState().connectionState === 'connected', 15000, 'Reconnect');
    perf.reconnect_ms = Date.now() - tRec0;
    checks.reconnect_resync_ok = perf.reconnect_ms < 5000;

    // 3. Four-map GIS smoke test: M02 -> M03 -> M04
    for (const [mk, prof, shot] of [
      ['m02', 'construction-event', '06_cc_m02_gis.png'],
      ['m03', 'normal', '07_cc_m03_gis.png'],
      ['m04', 'highway-event', '08_cc_m04_gis.png'],
    ]) {
      const tSw0 = Date.now();
      const sw = await api(baseUrl, adminToken, 'POST', '/api/v1/session/switch-map', { map_key: mk, profile: prof });
      const synced = await waitFor(cPage, (targetMk) => {
        const s = window.__refluxCommand?.getState?.();
        return s && s.mapKey === targetMk && s.mapRevision?.includes(`-${targetMk}-`) && s.gisLines > 0 && s.connectionState === 'connected' ? s : null;
      }, 60000, `Command synced ${mk}`, mk);
      const swTotal = Date.now() - tSw0;
      await cPage.waitForTimeout(700);
      await cPage.screenshot({ path: path.join(SHOT_DIR, shot) });
      screenshots.push(shot);
      gisSmoke[mk] = {
        switch_http: sw.status,
        switch_and_gis_ready_ms: swTotal,
        lines: synced.gisLines,
        junctions: synced.gisJunctions,
        signal_controllers: synced.signalControllers,
        devices: synced.gisDevices,
        map_revision: synced.mapRevision,
      };
      if (mk === 'm02') {
        checks.no_stale_m01_leak_into_m02 = synced.vehicles === 0 && synced.runId === null;
      }
    }
    checks.all_four_maps_gis_ok = ['m01', 'm02', 'm03', 'm04'].every((k) => (gisSmoke[k]?.lines || 0) > 0 && (gisSmoke[k]?.devices || 0) > 0);
  } finally {
    await browser.close();
  }

  const unexpected404 = httpErrors.filter((e) => e.status === 404).length;
  checks.zero_unexpected_404 = unexpected404 === 0;
  checks.zero_ws_timeouts = wsTimeouts.length === 0;
  checks.zero_page_errors = pageErrors.length === 0;

  fs.writeFileSync(path.join(OUT_DIR, 'FUNCTIONAL_RESULTS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), checks, screenshots }, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'GIS_SMOKE_RESULTS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), maps: gisSmoke }, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'TRANSPORT_RESULTS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), http_errors: httpErrors, ws_timeouts: wsTimeouts, console_errors: consoleErrors, page_errors: pageErrors, unexpected_404_count: unexpected404 }, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'PERFORMANCE_OBSERVATIONS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), ...perf, gis_smoke_ms: Object.fromEntries(Object.entries(gisSmoke).map(([k, v]) => [k, v.switch_and_gis_ready_ms ?? null])) }, null, 2), 'utf-8');

  console.log('[OC-06E.1 LIVE] checks:', JSON.stringify(checks));
  console.log('[OC-06E.1 LIVE] 404s:', unexpected404, 'wsTimeouts:', wsTimeouts.length, 'consoleErrors:', consoleErrors.length, 'pageErrors:', pageErrors.length, 'reconnectMs:', perf.reconnect_ms);
  if (httpErrors.length) console.log('[OC-06E.1 LIVE] httpErrors:', JSON.stringify(httpErrors));
  if (!Object.values(checks).every(Boolean)) process.exitCode = 1;
}

main().catch((e) => { console.error('[OC-06E.1 LIVE] ERROR:', e); process.exit(1); });
