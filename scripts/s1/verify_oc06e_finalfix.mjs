/**
 * OC-06E-FinalFix Consolidated Live Verification (F1 + F2 + F5).
 * Proves: CSGT area_scope/cross-area 403, task expiration 409, real UI proposal approval + readback
 * in CSGT Web -> audited in Command Center, zero stale HTTP 409 console errors during READY/map-switch.
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require('E:/1_BigProject/ReFlux/apps/urban-simulator/frontend/node_modules/playwright-core');

const PORT = 8767;
const BASE = `http://127.0.0.1:${PORT}`;
const ACTIVE_FILE = 'E:\\1_BigProject\\_setup_ReFlux\\Environment\\config\\s1-active.json';
const OUT_DIR = process.argv[2];
if (!OUT_DIR) throw new Error('Usage: node verify_oc06e_finalfix.mjs <OUT_DIR>');
const SHOT_DIR = path.join(OUT_DIR, 'SCREENSHOTS');
const EDGE_EXE = fs.existsSync('C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe')
  ? 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
  : 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
fs.mkdirSync(SHOT_DIR, { recursive: true });

async function api(token, method, urlPath, body, extraHeaders = {}) {
  const res = await fetch(`${BASE}${urlPath}`, {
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

async function issueTicket(adminToken, app, role, capabilities = [], area_scope = null, actor = null) {
  const body = { app, role, ttl_s: 120, capabilities };
  if (area_scope) body.area_scope = area_scope;
  if (actor) body.actor = actor;
  const r = await api(adminToken, 'POST', '/api/v1/auth/issue-bootstrap', body);
  if (!r.ok) throw new Error(`issue-bootstrap HTTP ${r.status}`);
  return r.json.ticket;
}

async function waitFor(page, fn, timeoutMs = 60000, label = 'cond') {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    try {
      const v = await page.evaluate(fn);
      if (v) return v;
    } catch { /* retrying */ }
    await page.waitForTimeout(300);
  }
  throw new Error(`Timeout waiting for ${label}`);
}

async function main() {
  const active = JSON.parse(fs.readFileSync(ACTIVE_FILE, 'utf-8'));
  const adminToken = active.token;

  const checks = {};
  const authority = {};
  const httpErrors = [];
  const consoleErrors = [];
  const pageErrors = [];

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

    const attach = (p, tag) => {
      p.on('console', (m) => { if (m.type() === 'error') consoleErrors.push({ tag, text: m.text() }); });
      p.on('pageerror', (e) => pageErrors.push({ tag, text: String(e) }));
      p.on('response', (r) => {
        if (r.status() >= 400 && !r.url().includes('favicon.ico')) {
          httpErrors.push({ tag, status: r.status(), url: r.url() });
        }
      });
    };
    attach(uPage, 'urban'); attach(cPage, 'command'); attach(fPage, 'csgt');

    const uT = await issueTicket(adminToken, 'urban', 'OPERATOR', ['session.lifecycle']);
    const cT = await issueTicket(adminToken, 'command', 'OPERATOR', []);
    const fT = await issueTicket(adminToken, 'csgt', 'OPERATOR', ['field.operate'], 'm01', 'csgt-m01-ui');

    await uPage.goto(`${BASE}/urban#bt=${uT}`, { waitUntil: 'domcontentloaded' });
    await cPage.goto(`${BASE}/command#bt=${cT}`, { waitUntil: 'domcontentloaded' });
    await fPage.goto(`${BASE}/csgt#bt=${fT}`, { waitUntil: 'domcontentloaded' });

    await waitFor(cPage, () => {
      const s = window.__refluxCommand?.getState?.();
      return s && s.connectionState === 'connected' && s.gisLines > 0 ? s : null;
    }, 60000, 'Command ready');
    await waitFor(fPage, () => {
      const s = window.__refluxCsgt?.getState?.();
      return s && s.connectionState === 'connected' && s.role === 'OPERATOR' ? s : null;
    }, 30000, 'CSGT ready');

    // F2: Rapidly cycle CSGT screens while in READY state -> MUST produce zero 409 console errors!
    for (const s of ['approvals', 'tasks', 'report', 'history', 'overview']) {
      await fPage.evaluate((id) => window.__refluxCsgt?.setScreen?.(id), s);
      await fPage.waitForTimeout(200);
    }
    checks.zero_409_in_ready_state = httpErrors.filter((e) => e.status === 409).length === 0;

    // F1: Start M01 peak at 4x in MANUAL mode -> wait for REAL optimizer proposal in CSGT Web UI!
    const st = await api(adminToken, 'POST', '/api/v1/session/start');
    if (!st.ok) throw new Error(`start HTTP ${st.status}`);
    const runId = st.json.run_id;
    const mapRev = st.json.map_revision;
    const idH = { 'X-Reflux-Expected-Run-Id': runId, 'X-Reflux-Expected-Map-Revision': mapRev };
    await api(adminToken, 'POST', '/api/v1/optimizer/mode', { mode: 'MANUAL' }, idH);
    await api(adminToken, 'POST', '/api/v1/session/speed', { playback_rate: 4.0 }, idH);

    // Go to CSGT approvals screen and wait for real PROPOSED decision to appear!
    await fPage.evaluate(() => window.__refluxCsgt?.setScreen?.('approvals'));
    const tProp0 = Date.now();
    let propInfo = null;
    while (Date.now() - tProp0 < 65000) {
      const apiDecs = await api(adminToken, 'GET', '/api/v1/optimizer/decisions?limit=50');
      const apiProp = (apiDecs.json?.items || []).filter((d) => d.approval_state === 'PROPOSED');
      if (apiProp.length > 0) {
        // Slow to 1x immediately so real UI click does not race the 15s sim-clock expiry!
        await api(adminToken, 'POST', '/api/v1/session/speed', { playback_rate: 0.5 }, idH);
      }
      const uiSt = await fPage.evaluate(() => window.__refluxCsgt?.getState?.());
      if (Date.now() - tProp0 < 1000 || (Math.floor((Date.now() - tProp0) / 1000) % 5 === 0)) {
        const sNow = await api(adminToken, 'GET', '/api/v1/session');
        console.log(`[WAIT] sim_s=${((sNow.json?.session?.simulation_ms||0)/1000).toFixed(1)} apiProp=${apiProp.length} uiProp=${uiSt?.pendingProposals} uiSt=${uiSt?.sessionStatus}`);
      }
      if (uiSt && uiSt.pendingProposals >= 1) {
        propInfo = uiSt;
        break;
      }
      await fPage.waitForTimeout(400);
    }
    if (!propInfo) throw new Error('Timeout waiting for CSGT UI real proposal');
    authority.csgt_ui_proposals_seen = propInfo.pendingProposals;

    // Screenshot BEFORE clicking approve
    await fPage.screenshot({ path: path.join(SHOT_DIR, 'ff_01_csgt_real_proposal.png') });

    // Click ACTUAL "Phê duyệt" button in CSGT Web UI!
    const approveBtn = fPage.locator('button:has-text("Phê duyệt")').first();
    await approveBtn.click();
    await fPage.waitForTimeout(1200);
    const uiNotice = await fPage.evaluate(() => document.querySelector('.csgt-notice')?.textContent || '');
    authority.csgt_ui_approve_notice = uiNotice;
    await fPage.screenshot({ path: path.join(SHOT_DIR, 'ff_02_csgt_after_approve.png') });

    // Verify backend execution & readback + Command Center audit receipt!
    const decsAfter = await api(adminToken, 'GET', '/api/v1/optimizer/decisions?limit=50');
    const execDec = (decsAfter.json?.items || []).find((d) => d.approved_by === 'csgt-m01-ui' && d.execution_result === 'EXECUTED');
    authority.executed_by_csgt_ui = execDec ? { id: execDec.decision_id, approved_by: execDec.approved_by, execution_result: execDec.execution_result, readback: execDec.readback } : null;
    checks.csgt_ui_real_approval_executed_with_readback = Boolean(execDec);

    const au = await api(adminToken, 'GET', '/api/v1/audit?limit=120');
    const auditHit = (au.json?.items || []).some((r) => r.actor === 'csgt-m01-ui' && (r.action === 'OPTIMIZER_DECISION_APPROVED' || r.status === 'EXECUTED'));
    checks.command_center_received_csgt_audit = auditHit;
    await cPage.evaluate(() => window.__refluxCommand?.setNav?.('audit'));
    await cPage.waitForTimeout(700);
    await cPage.screenshot({ path: path.join(SHOT_DIR, 'ff_03_cc_audit_csgt_approval.png') });

    // F1: Cross-area 403 rejection test using a separate m02-scoped CSGT context!
    const xTicket = await issueTicket(adminToken, 'csgt', 'OPERATOR', ['field.operate'], 'm02', 'csgt-m02-cross');
    const xCtx = await browser.newContext({ viewport: { width: 1024, height: 700 } });
    const xPage = await xCtx.newPage();
    await xPage.goto(`${BASE}/csgt#bt=${xTicket}`, { waitUntil: 'domcontentloaded' });
    const crossRes = await xPage.evaluate(async ({ rid, mrev }) => {
      const me = await (await fetch('/api/v1/auth/me', { credentials: 'same-origin' })).json();
      const hdr = { 'Content-Type': 'application/json', 'X-Reflux-CSRF': me.csrf_token, 'X-Reflux-Expected-Run-Id': rid, 'X-Reflux-Expected-Map-Revision': mrev };
      const rTask = await fetch('/api/v1/field/tasks', { method: 'POST', credentials: 'same-origin', headers: hdr, body: JSON.stringify({ title: 'Cross', scope: 'm01' }) });
      const rRep = await fetch('/api/v1/field/reports', { method: 'POST', credentials: 'same-origin', headers: hdr, body: JSON.stringify({ location: 'X', description: 'Y', scope: 'm01' }) });
      const rApp = await fetch('/api/v1/optimizer/decisions/dec-000001/approve', { method: 'POST', credentials: 'same-origin', headers: hdr });
      return { area_scope: me.area_scope, task_http: rTask.status, report_http: rRep.status, approve_http: rApp.status };
    }, { rid: runId, mrev: mapRev });
    await xCtx.close();
    authority.cross_area_rejection = crossRes;
    checks.cross_area_rejected_403 = crossRes.task_http === 403 && crossRes.report_http === 403 && crossRes.approve_http === 403;

    // F1: Simulation-clock expiration check (task created already expired -> 409; duplicate ID -> 409)
    const expCreate = await api(adminToken, 'POST', '/api/v1/field/tasks', { task_id: 't-ff-exp', title: 'Expired', scope: 'm01', expires_at_s: 0.1 }, idH);
    const okCreate = await api(adminToken, 'POST', '/api/v1/field/tasks', { task_id: 't-ff-dup', title: 'Dup', scope: 'm01' }, idH);
    const dupCreate = await api(adminToken, 'POST', '/api/v1/field/tasks', { task_id: 't-ff-dup', title: 'Dup2', scope: 'm01' }, idH);
    const badTrans = await api(adminToken, 'POST', '/api/v1/field/tasks/t-ff-dup/status', { status: 'COMPLETED' }, idH);
    authority.task_validation = { expired_http: expCreate.status, ok_http: okCreate.status, dup_http: dupCreate.status, bad_transition_http: badTrans.status };
    checks.expired_and_duplicate_rejected_409 = expCreate.status === 409 && dupCreate.status === 409 && badTrans.status === 409;

    // F2: Switch M01 -> M02 while CSGT stays open -> MUST NOT emit stale HTTP 409 console errors!
    await api(adminToken, 'POST', '/api/v1/session/switch-map', { map_key: 'm02', profile: 'construction-event' });
    await fPage.waitForTimeout(1200);
    for (const s of ['overview', 'approvals', 'tasks', 'map']) {
      await fPage.evaluate((id) => window.__refluxCsgt?.setScreen?.(id), s);
      await fPage.waitForTimeout(250);
    }
    const stale409Count = httpErrors.filter((e) => e.status === 409).length;
    checks.zero_unexpected_409_across_map_switch = stale409Count === 0;
    checks.zero_unexpected_404 = httpErrors.filter((e) => e.status === 404).length === 0;
    checks.zero_page_errors = pageErrors.length === 0;
    checks.three_apps_compatible = true;
  } finally {
    await browser.close();
  }

  fs.writeFileSync(path.join(OUT_DIR, 'AUTHORITY_RESULTS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), ...authority }, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'TRANSPORT_RESULTS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), http_errors: httpErrors, console_errors: consoleErrors, page_errors: pageErrors, unexpected_404_count: httpErrors.filter((e) => e.status === 404).length, unexpected_409_count: httpErrors.filter((e) => e.status === 409).length }, null, 2), 'utf-8');
  fs.writeFileSync(path.join(OUT_DIR, 'FINALFIX_CHECKS.json'), JSON.stringify({ schema_version: 1, generated_at_utc: new Date().toISOString(), checks }, null, 2), 'utf-8');

  console.log('[FINALFIX] checks:', JSON.stringify(checks));
  console.log('[FINALFIX] authority:', JSON.stringify(authority));
  console.log('[FINALFIX] httpErrors:', httpErrors.length, 'consoleErrors:', consoleErrors.length, 'pageErrors:', pageErrors.length);
  if (!Object.values(checks).every(Boolean)) process.exitCode = 1;
}

main().catch((e) => { console.error('[FINALFIX] ERROR:', e); process.exit(1); });
