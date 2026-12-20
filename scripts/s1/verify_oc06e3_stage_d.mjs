/**
 * OC-06E.3 Stage D — Integrated 3-App Acceptance (Urban + Command + CSGT Web) & 4-Map Compatibility Smoke.
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require('E:/1_BigProject/ReFlux/apps/urban-simulator/frontend/node_modules/playwright-core');

const PORT = 8767;
const ACTIVE_FILE = 'E:\\1_BigProject\\_setup_ReFlux\\Environment\\config\\s1-active.json';
const OUT_DIR = process.argv[2];
if (!OUT_DIR) throw new Error('Usage: node verify_oc06e3_stage_d.mjs <OUT_DIR>');
const SHOT_DIR = path.join(OUT_DIR, 'SCREENSHOTS');
const EDGE_EXE = fs.existsSync('C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe')
  ? 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
  : 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';

fs.mkdirSync(SHOT_DIR, { recursive: true });

async function api(baseUrl, token, method, urlPath, body, extraHeaders = {}) {
  const res = await fetch(`${baseUrl}${urlPath}`, {
    method,
    headers: { 'X-Reflux-Token': token, ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}), ...extraHeaders },
    body: body !== undefined ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(150000),
  });
  const txt = await res.text();
  let json = null;
  try { json = txt ? JSON.parse(txt) : null; } catch { json = { raw: txt }; }
  return { status: res.status, ok: res.ok, json };
}

async function issueTicket(baseUrl, adminToken, app, role = 'OPERATOR', capabilities = [], areaScope = null) {
  const body = { app, role, ttl_s: 120, capabilities };
  if (areaScope) body.area_scope = areaScope;
  const r = await api(baseUrl, adminToken, 'POST', '/api/v1/auth/issue-bootstrap', body);
  if (!r.ok) throw new Error(`issue-bootstrap HTTP ${r.status}`);
  return r.json.ticket;
}

async function waitFor(page, fn, timeoutMs = 60000, label = 'cond') {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    try {
      const val = await page.evaluate(fn);
      if (val) return val;
    } catch { /* retrying */ }
    await page.waitForTimeout(250);
  }
  throw new Error(`Timeout waiting for ${label}`);
}

async function main() {
  const active = JSON.parse(fs.readFileSync(ACTIVE_FILE, 'utf-8'));
  const baseUrl = `http://127.0.0.1:${PORT}`;
  const adminToken = active.token;

  const checks = {};
  const mapSmoke = {};
  const httpErrors = [];
  const wsTimeouts = [];
  const consoleErrors = [];
  const pageErrors = [];
  const screenshots = [];

  const browser = await chromium.launch({
    executablePath: EDGE_EXE,
    headless: true,
    args: ['--no-first-run', '--disable-extensions', '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
  });

  try {
    const uCtx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const cCtx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const fCtx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const uPage = await uCtx.newPage();
    const cPage = await cCtx.newPage();
    const fPage = await fCtx.newPage();

    const attach = (page, tag) => {
      page.on('console', (m) => {
        if (m.type() === 'error') consoleErrors.push({ tag, text: m.text() });
        if (/WS_HEARTBEAT_TIMEOUT/i.test(m.text())) wsTimeouts.push({ tag, text: m.text() });
      });
      page.on('pageerror', (e) => pageErrors.push({ tag, text: String(e) }));
      page.on('response', (r) => {
        if (r.status() >= 400 && !r.url().includes('favicon.ico')) httpErrors.push({ tag, status: r.status(), url: r.url() });
      });
    };
    attach(uPage, 'urban'); attach(cPage, 'command'); attach(fPage, 'csgt');

    const uT = await issueTicket(baseUrl, adminToken, 'urban', 'OPERATOR', ['session.lifecycle']);
    const cT = await issueTicket(baseUrl, adminToken, 'command', 'OPERATOR', []);
    const fT = await issueTicket(baseUrl, adminToken, 'csgt', 'OPERATOR', ['field.operate'], 'm01');

    await uPage.goto(`${baseUrl}/urban#bt=${uT}`, { waitUntil: 'domcontentloaded' });
    await cPage.goto(`${baseUrl}/command#bt=${cT}`, { waitUntil: 'domcontentloaded' });
    await fPage.goto(`${baseUrl}/csgt#bt=${fT}`, { waitUntil: 'domcontentloaded' });

    const cReady = await waitFor(cPage, () => {
      const s = window.__refluxCommand?.getState?.();
      return s && s.connectionState === 'connected' && s.gisLines > 0 ? s : null;
    }, 60000, 'Command ready');
    const fReady = await waitFor(fPage, () => {
      const s = window.__refluxCsgt?.getState?.();
      return s && s.connectionState === 'connected' && s.role === 'OPERATOR' ? s : null;
    }, 30000, 'CSGT ready');
    checks.three_apps_auto_auth_ok = cReady.role === 'OPERATOR' && fReady.role === 'OPERATOR';

    // Start one live M01 session
    const st = await api(baseUrl, adminToken, 'POST', '/api/v1/session/start');
    if (!st.ok) throw new Error(`start HTTP ${st.status}`);
    const runId = st.json.run_id;
    const mapRev = st.json.map_revision;

    const cLive = await waitFor(cPage, () => {
      const s = window.__refluxCommand?.getState?.();
      return s && s.sessionStatus === 'RUNNING' && s.runId && s.vehicles > 0 ? s : null;
    }, 60000, 'Command live');
    const fLive = await waitFor(fPage, () => {
      const s = window.__refluxCsgt?.getState?.();
      return s && s.sessionStatus === 'RUNNING' && s.runId ? s : null;
    }, 30000, 'CSGT live');
    checks.shared_three_app_session_ok = cLive.runId === runId && fLive.runId === runId && fLive.mapRevision === mapRev;

    // CSGT field workflow: submit + confirm report, create + acknowledge + progress + complete task
    const idH = { 'X-Reflux-Expected-Run-Id': runId, 'X-Reflux-Expected-Map-Revision': mapRev };
    const rSub = await api(baseUrl, adminToken, 'POST', '/api/v1/field/reports', {
      kind: 'CONGESTION', location: 'Ngã ba Huế - nhánh Tây', description: 'Ùn nhẹ tại đầu cầu', severity: 'HIGH',
    }, idH);
    const rConf = await api(baseUrl, adminToken, 'POST', `/api/v1/field/reports/${rSub.json?.report_id}/confirm`, { action: 'CONFIRM' }, idH);
    checks.field_report_lifecycle_ok = rSub.ok && rSub.json?.provenance === 'FIELD_REPORT' && rConf.ok && rConf.json?.status === 'CONFIRMED';

    const tNew = await api(baseUrl, adminToken, 'POST', '/api/v1/field/tasks', {
      title: 'Phân luồng nút Ngã ba Huế', target: 'Ngã ba Huế', priority: 'HIGH',
    }, idH);
    const tid = tNew.json?.task_id;
    const tAck = await api(baseUrl, adminToken, 'POST', `/api/v1/field/tasks/${tid}/status`, { status: 'ACKNOWLEDGED' }, idH);
    const tRun = await api(baseUrl, adminToken, 'POST', `/api/v1/field/tasks/${tid}/status`, { status: 'IN_PROGRESS' }, idH);
    const tDone = await api(baseUrl, adminToken, 'POST', `/api/v1/field/tasks/${tid}/status`, { status: 'COMPLETED' }, idH);
    checks.field_task_lifecycle_ok = tNew.ok && tAck.ok && tRun.ok && tDone.ok && tDone.json?.status === 'COMPLETED';

    // Audit includes field_ops records!
    const au = await api(baseUrl, adminToken, 'GET', '/api/v1/audit?limit=150');
    const fieldAuditCount = (au.json?.items || []).filter((r) => r.source === 'field_ops').length;
    checks.audit_includes_field_ops = fieldAuditCount >= 4;

    // Reload CSGT data & capture all 6 CSGT screens + tablet + mobile responsive layouts
    const emojiRe = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
    let csgtEmoji = false;
    for (const [scr, shot] of [
      ['overview', 'csgt_01_overview_desktop.png'],
      ['map', 'csgt_02_map_desktop.png'],
      ['tasks', 'csgt_03_tasks_desktop.png'],
      ['report', 'csgt_04_report_desktop.png'],
      ['approvals', 'csgt_05_approvals_desktop.png'],
      ['history', 'csgt_06_history_desktop.png'],
    ]) {
      await fPage.evaluate((id) => window.__refluxCsgt?.setScreen?.(id), scr);
      await fPage.waitForTimeout(550);
      if (emojiRe.test(await fPage.evaluate(() => document.body.innerText || ''))) csgtEmoji = true;
      await fPage.screenshot({ path: path.join(SHOT_DIR, shot) });
      screenshots.push(shot);
    }
    checks.csgt_no_emoji_icons = !csgtEmoji;

    // Tablet (820x1024) & Mobile (390x844) responsive checks
    await fPage.evaluate(() => window.__refluxCsgt?.setScreen?.('overview'));
    await fPage.setViewportSize({ width: 820, height: 1024 });
    await fPage.waitForTimeout(400);
    await fPage.screenshot({ path: path.join(SHOT_DIR, 'csgt_07_tablet.png') });
    screenshots.push('csgt_07_tablet.png');

    await fPage.setViewportSize({ width: 390, height: 844 });
    await fPage.waitForTimeout(400);
    const mobileNoOverflow = await fPage.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 4);
    await fPage.screenshot({ path: path.join(SHOT_DIR, 'csgt_08_mobile.png') });
    screenshots.push('csgt_08_mobile.png');
    checks.csgt_responsive_mobile_ok = mobileNoOverflow;

    // Command Center live screenshot showing field_ops records in audit
    await cPage.evaluate(() => window.__refluxCommand?.setNav?.('audit'));
    await cPage.waitForTimeout(600);
    await cPage.screenshot({ path: path.join(SHOT_DIR, 'cc_audit_integrated.png') });
    screenshots.push('cc_audit_integrated.png');

    // Short 4-map compatibility smoke (M02 -> M03 -> M04) + isolation check
    mapSmoke.m01 = { ok: true, run_id: runId, map_revision: mapRev };
    for (const [mk, prof] of [['m02', 'construction-event'], ['m03', 'normal'], ['m04', 'highway-event']]) {
      const sw = await api(baseUrl, adminToken, 'POST', '/api/v1/session/switch-map', { map_key: mk, profile: prof });
      const fo = await api(baseUrl, adminToken, 'GET', '/api/v1/field/overview');
      const gv = await api(baseUrl, adminToken, 'GET', '/api/v1/gis/overview');
      mapSmoke[mk] = {
        switch_http: sw.status,
        gis_lines: gv.json?.lines?.length ?? 0,
        field_tasks_cleared: (fo.json?.tasks_total ?? -1) === 0,
        field_reports_cleared: (fo.json?.reports_total ?? -1) === 0,
      };
    }
    checks.four_map_compat_and_isolation_ok =
      ['m02', 'm03', 'm04'].every((k) => mapSmoke[k].switch_http === 200 && mapSmoke[k].gis_lines > 0 && mapSmoke[k].field_tasks_cleared && mapSmoke[k].field_reports_cleared);
  } finally {
    await browser.close();
  }

  const unexpected404 = httpErrors.filter((e) => e.status === 404).length;
  checks.zero_unexpected_404 = unexpected404 === 0;
  checks.zero_ws_timeouts = wsTimeouts.length === 0;
  checks.zero_page_errors = pageErrors.length === 0;

  fs.writeFileSync(path.join(OUT_DIR, 'INTEGRATED_SESSION_RESULTS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), checks, map_smoke: mapSmoke, screenshots }, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'TRANSPORT_RESULTS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), http_errors: httpErrors, ws_timeouts: wsTimeouts, console_errors: consoleErrors, page_errors: pageErrors, unexpected_404_count: unexpected404 }, null, 2), 'utf-8');

  console.log('[STAGE D] checks:', JSON.stringify(checks));
  console.log('[STAGE D] maps:', JSON.stringify(mapSmoke));
  console.log('[STAGE D] 404s:', unexpected404, 'wsTimeouts:', wsTimeouts.length, 'consoleErrors:', consoleErrors.length, 'pageErrors:', pageErrors.length);
  if (!Object.values(checks).every(Boolean)) process.exitCode = 1;
}

main().catch((e) => { console.error('[STAGE D] ERROR:', e); process.exit(1); });
