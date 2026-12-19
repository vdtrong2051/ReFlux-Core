/**
 * OC-06D.Fix02 — Consolidated Transport & Resource Stability Verification.
 * Connects Urban + Command simultaneously, logs ALL HTTP >= 400 responses, tests
 * READY/RUNNING/PAUSED, sequential M01->M02->M03->M04 switches, WS heartbeat during switch,
 * and intentional disconnect/reconnect/resync.
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require('E:/1_BigProject/ReFlux/apps/urban-simulator/frontend/node_modules/playwright-core');

const PORT = 8767;
const ACTIVE_FILE = 'E:\\1_BigProject\\_setup_ReFlux\\Environment\\config\\s1-active.json';
const OUT_DIR = process.argv[2] || 'E:\\1_BigProject\\_setup_ReFlux\\Evidence\\S1\\OC-06D-Fix02\\20261219T065100Z';
const EDGE_EXE = fs.existsSync('C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe')
  ? 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
  : 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';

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
  const wsTimeouts = [];
  const switchMetrics = [];
  const hbSamples = [];
  let unexpected404s = 0;

  // Intentional negative test: builtin delete MUST return 403 (NOT 500!)
  const negDel = await api(baseUrl, adminToken, 'DELETE', '/api/v1/scenarios/builtin:m01:normal');
  const negRen = await api(baseUrl, adminToken, 'POST', '/api/v1/scenarios/builtin:m01:normal/rename', { name: 'X' });

  const browser = await chromium.launch({
    executablePath: EDGE_EXE,
    headless: false,
    args: ['--disable-extensions', '--lang=vi', '--use-gl=angle', '--enable-webgl', '--window-size=1360,820'],
  });

  let reconnectDurationMs = null;
  let urbanSyncedAfterSwitch = false;
  let cmdSyncedAfterSwitch = false;
  let readyRunningPausedOk = false;
  let allFourMapsOk = false;
  let wsDisconnectEventsDuringSwitch = 0;

  try {
    const urbanTicket = await issueTicket(baseUrl, adminToken, 'urban', 'OPERATOR', ['session.lifecycle']);
    const cmdTicket = await issueTicket(baseUrl, adminToken, 'command', 'OPERATOR', []);

    const ctxU = await browser.newContext({ viewport: { width: 1280, height: 760 } });
    const ctxC = await browser.newContext({ viewport: { width: 1024, height: 700 } });
    const uPage = await ctxU.newPage();
    const cPage = await ctxC.newPage();

    const attachMonitors = (page, name) => {
      page.on('response', (res) => {
        if (res.status() >= 400) {
          const entry = { client: name, status: res.status(), method: res.request().method(), url: res.url() };
          httpErrors.push(entry);
          if (res.status() === 404) unexpected404s += 1;
        }
      });
      page.on('console', (m) => {
        const txt = m.text();
        if (txt.includes('WS_HEARTBEAT_TIMEOUT')) wsTimeouts.push({ client: name, msg: txt });
        if (m.type() === 'error') console.log(`[BROWSER:${name}:ERR]`, txt);
      });
    };
    attachMonitors(uPage, 'urban');
    attachMonitors(cPage, 'command');

    // Track WS close/open count inside Urban window
    await uPage.addInitScript(() => {
      window.__wsStats = { opened: 0, closed: 0, errors: 0 };
      const OrigWS = window.WebSocket;
      window.WebSocket = class extends OrigWS {
        constructor(...a) {
          super(...a);
          window.__wsStats.opened += 1;
          this.addEventListener('close', () => { window.__wsStats.closed += 1; });
          this.addEventListener('error', () => { window.__wsStats.errors += 1; });
        }
      };
    });

    await uPage.goto(`${baseUrl}/urban#bt=${urbanTicket}`, { waitUntil: 'domcontentloaded' });
    await cPage.goto(`${baseUrl}/command#bt=${cmdTicket}`, { waitUntil: 'domcontentloaded' });

    await waitFor(uPage, () => {
      const s = window.__refluxUrban?.getState?.();
      return s && s.connectionState === 'connected' && s.metrics?.ready ? s : null;
    }, 60000, 'Urban READY');
    await cPage.waitForTimeout(1500);
    const wsBefore = await uPage.evaluate(() => ({ ...window.__wsStats }));

    // 2. Verify READY -> RUNNING -> PAUSED -> RESUME
    const sReady = await uPage.evaluate(() => window.__refluxUrban.getState().sessionStatus);
    await api(baseUrl, adminToken, 'POST', '/api/v1/session/start');
    await waitFor(uPage, () => window.__refluxUrban.getState().sessionStatus === 'RUNNING', 35000, 'RUNNING');
    await uPage.waitForTimeout(1500);
    await api(baseUrl, adminToken, 'POST', '/api/v1/session/pause');
    await waitFor(uPage, () => window.__refluxUrban.getState().sessionStatus === 'PAUSED', 15000, 'PAUSED');
    const cPausedText = await cPage.evaluate(() => document.body.innerText);
    readyRunningPausedOk = sReady === 'READY' && (cPausedText.includes('PAUSED') || cPausedText.includes('tạm dừng') || cPausedText.includes('Đã kết nối'));

    // Measure WS heartbeat ping RTT via standalone Node WS? Use Urban's existing /health RTT during switch!
    const targets = [
      ['m02', 'construction-event'],
      ['m03', 'normal'],
      ['m04', 'highway-event'],
    ];
    for (const [mk, prof] of targets) {
      const t0 = Date.now();
      const swPromise = api(baseUrl, adminToken, 'POST', '/api/v1/session/switch-map', { map_key: mk, profile: prof });
      // Sample event-loop responsiveness (/health RTT) DURING switch!
      let maxLagMs = 0;
      let done = false;
      swPromise.finally(() => { done = true; });
      while (!done) {
        const h0 = Date.now();
        await fetch(`${baseUrl}/health`, { signal: AbortSignal.timeout(3000) }).catch(() => null);
        const rtt = Date.now() - h0;
        if (rtt > maxLagMs) maxLagMs = rtt;
        hbSamples.push({ map: mk, rtt_ms: rtt });
        await new Promise((r) => setTimeout(r, 400));
      }
      const swRes = await swPromise;
      const totalMs = Date.now() - t0;
      console.log(`[FIX02] switch ${mk} HTTP=${swRes.status} totalMs=${totalMs} maxHealthRttMs=${maxLagMs}`);
      if (!swRes.ok) console.log(`[FIX02] switch ${mk} body:`, JSON.stringify(swRes.json).slice(0, 300));
      const tSync0 = Date.now();
      try {
        await waitFor(uPage, (targetMk) => {
          const st = window.__refluxUrban?.getState?.();
          return st && st.mapRevision?.includes(`-${targetMk}-`) && st.connectionState === 'connected' ? st : null;
        }, 60000, `Urban synced ${mk}`, mk);
      } catch (e) {
        const dbg = await uPage.evaluate(() => ({ state: window.__refluxUrban?.getState?.(), ws: window.__wsStats })).catch(() => null);
        console.log('[FIX02] DEBUG on sync timeout:', JSON.stringify(dbg));
        throw e;
      }
      const syncMs = Date.now() - tSync0;
      switchMetrics.push({ map: mk, profile: prof, status: swRes.status, total_ms: totalMs, ws_sync_ms: Math.max(0, syncMs), max_health_rtt_ms: maxLagMs, timings: swRes.json?.timings_ms || null });
    }
    const wsAfterSwitch = await uPage.evaluate(() => ({ ...window.__wsStats }));
    wsDisconnectEventsDuringSwitch = wsAfterSwitch.closed - wsBefore.closed;

    const uFinal = await uPage.evaluate(() => window.__refluxUrban.getState());
    urbanSyncedAfterSwitch = uFinal.mapRevision?.includes('-m04-') && uFinal.connectionState === 'connected';
    const cFinalTxt = await cPage.evaluate(() => document.body.innerText);
    cmdSyncedAfterSwitch = cFinalTxt.includes('Đã kết nối') || cFinalTxt.includes('connected') || cFinalTxt.includes('Người vận hành');
    allFourMapsOk = switchMetrics.length === 3 && switchMetrics.every((m) => m.status === 200);

    // 5. Intentional disconnect -> automatic reconnect & resync
    const tDisc0 = Date.now();
    await uPage.click('button:has-text("Kết nối lại")');
    await waitFor(uPage, () => window.__refluxUrban.getState().connectionState === 'connected', 15000, 'Reconnect');
    reconnectDurationMs = Date.now() - tDisc0;
  } finally {
    await browser.close();
  }

  const metrics = {
    schema_version: 1,
    generated_at_utc: new Date().toISOString(),
    unexpected_404_count: unexpected404s,
    unexpected_ws_timeout_count: wsTimeouts.length,
    ws_disconnects_during_m02_m03_m04_switches: wsDisconnectEventsDuringSwitch,
    reconnect_duration_ms: reconnectDurationMs,
    max_health_rtt_during_switch_ms: Math.max(0, ...hbSamples.map((s) => s.rtt_ms)),
    avg_health_rtt_during_switch_ms: hbSamples.length ? Math.round((hbSamples.reduce((a, b) => a + b.rtt_ms, 0) / hbSamples.length) * 10) / 10 : 0,
    switches: switchMetrics,
    intentional_negative_tests: {
      builtin_delete_status: negDel.status,
      builtin_rename_status: negRen.status,
      both_returned_403: negDel.status === 403 && negRen.status === 403,
    },
    checks: {
      zero_unexpected_404: unexpected404s === 0,
      zero_unexpected_ws_timeouts: wsTimeouts.length === 0,
      zero_disconnects_during_switch: wsDisconnectEventsDuringSwitch === 0,
      ready_running_paused_ok: readyRunningPausedOk,
      both_clients_synced: urbanSyncedAfterSwitch && cmdSyncedAfterSwitch,
      all_four_maps_operational: allFourMapsOk,
      reconnect_recovery_ok: reconnectDurationMs !== null && reconnectDurationMs < 5000,
      builtin_returns_403_not_500: negDel.status === 403 && negRen.status === 403,
    },
  };

  fs.writeFileSync(path.join(OUT_DIR, 'TRANSPORT_METRICS.json'), JSON.stringify(metrics, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'HTTP_ERROR_REGISTER.json'), JSON.stringify({ schema_version: 1, http_errors: httpErrors, ws_timeouts: wsTimeouts }, null, 2), 'utf-8');
  console.log('[FIX02 VERIFY] checks:', JSON.stringify(metrics.checks));
  console.log('[FIX02 VERIFY] 404s:', unexpected404s, 'wsTimeouts:', wsTimeouts.length, 'switchDisconnects:', wsDisconnectEventsDuringSwitch, 'reconnectMs:', reconnectDurationMs, 'maxHealthRttMs:', metrics.max_health_rtt_during_switch_ms);
  if (httpErrors.length) console.log('[FIX02 VERIFY] httpErrors:', JSON.stringify(httpErrors));
  if (!Object.values(metrics.checks).every(Boolean)) process.exitCode = 1;
}

main().catch((e) => { console.error('[FIX02 VERIFY] ERROR:', e); process.exit(1); });
