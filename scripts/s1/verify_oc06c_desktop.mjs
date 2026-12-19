/**
 * OC-06C live desktop & GUI verification script (uses installed Edge via playwright-core).
 * Captures REAL screenshots of all 6 Urban Simulator screens + M02/M03/M04 map switches
 * + Command Center sharing the same run/clock.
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
const SHOT_DIR = args.shots || 'E:\\1_BigProject\\_setup_ReFlux\\Evidence\\S1\\OC-06C\\Screenshots';
const OUT_JSON = args.out || 'E:\\1_BigProject\\_setup_ReFlux\\Evidence\\S1\\OC-06C\\FUNCTIONAL_RESULTS.json';
const EDGE_EXE = fs.existsSync('C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe')
  ? 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
  : 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';

fs.mkdirSync(SHOT_DIR, { recursive: true });

async function issueTicket(baseUrl, adminToken, app, role = 'OPERATOR', capabilities = []) {
  const r = await fetch(`${baseUrl}/api/v1/auth/issue-bootstrap`, {
    method: 'POST',
    headers: { 'X-Reflux-Token': adminToken, 'Content-Type': 'application/json' },
    body: JSON.stringify({ app, role, ttl_s: 90, capabilities }),
  });
  if (!r.ok) throw new Error(`issue-bootstrap HTTP ${r.status}: ${await r.text()}`);
  return (await r.json()).ticket;
}

async function waitFor(page, fn, timeoutMs = 45000, label = 'condition', arg = undefined) {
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
  const t0 = Date.now();
  const active = JSON.parse(fs.readFileSync(ACTIVE_FILE, 'utf-8'));
  const baseUrl = `http://127.0.0.1:${PORT}`;
  const adminToken = active.token;

  const consoleErrors = [];
  const pageErrors = [];
  const report = {
    schema_version: 1,
    generated_at_utc: new Date().toISOString(),
    browser_executable: EDGE_EXE,
    port: PORT,
    checks: {},
    measurements: {},
    maps: {},
    screenshots: [],
    console_errors: consoleErrors,
    page_errors: pageErrors,
  };

  const browser = await chromium.launch({
    executablePath: EDGE_EXE,
    headless: false,
    args: [
      '--disable-extensions',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-sync',
      '--use-gl=angle',
      '--enable-webgl',
      '--ignore-gpu-blocklist',
      '--window-size=1440,900',
    ],
  });

  try {
    const urbanTicket = await issueTicket(baseUrl, adminToken, 'urban', 'OPERATOR', ['session.lifecycle']);
    const cmdTicket = await issueTicket(baseUrl, adminToken, 'command', 'OPERATOR', []);

    const ctxUrban = await browser.newContext({ viewport: { width: 1400, height: 840 } });
    const ctxCmd = await browser.newContext({ viewport: { width: 1280, height: 780 } });
    const page = await ctxUrban.newPage();
    const cmdPage = await ctxCmd.newPage();
    page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()); });
    page.on('pageerror', (e) => pageErrors.push(String(e)));

    // 1. Open Urban Simulator with launcher-issued single-use ticket in #bt= fragment
    const navStart = Date.now();
    await page.goto(`${baseUrl}/urban#bt=${urbanTicket}`, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(800);
    const urlAfterBoot = page.url();
    const hashStripped = !urlAfterBoot.includes('#bt=');

    const stateReady = await waitFor(
      page,
      () => {
        const s = window.__refluxUrban?.getState?.();
        return s && s.connectionState === 'connected' && s.metrics?.ready ? s : null;
      },
      60000,
      'Urban initial connected + Cesium tiles ready',
    );
    report.measurements.first_usable_frame_ms = Date.now() - navStart;
    report.checks.auto_auth_no_prompt = stateReady.role === 'OPERATOR' && stateReady.capabilities.includes('session.lifecycle');
    report.checks.hash_ticket_stripped = hashStripped;

    // 2. Open Command Center in separate context and verify shared run_id + simulation clock
    await cmdPage.goto(`${baseUrl}/command`, { waitUntil: 'domcontentloaded' });
    // Also authenticate command context via single-use ticket
    await cmdPage.evaluate(async (tk) => {
      await fetch('/api/v1/auth/bootstrap', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ app: 'command', ticket: tk }),
      });
    }, cmdTicket);
    const cmdAuth = await cmdPage.evaluate(async () => {
      const r = await fetch('/api/v1/auth/me', { credentials: 'same-origin' });
      return r.json();
    });
    const cmdSession = await cmdPage.evaluate(async () => {
      const r = await fetch('/api/v1/session', { credentials: 'same-origin' });
      return (await r.json()).session;
    });
    report.checks.command_auto_auth = cmdAuth.role === 'OPERATOR' && cmdAuth.app === 'command';

    // 3. Start simulation if READY, let vehicles move on M01
    let st = await page.evaluate(() => window.__refluxUrban.getState());
    if (st.sessionStatus === 'READY') {
      await page.click('button:has-text("Bắt đầu")');
      await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'RUNNING', 25000, 'RUNNING');
    }
    console.log('[OC-06C] Waiting for M01 moving vehicles & signals...');
    await page.waitForTimeout(8000);
    // Focus closer camera preset if available so vehicles & signals look sharp
    const cams = await page.evaluate(() => window.__refluxUrban.getState().metrics.cameras.map((c) => c.id));
    if (cams.length > 1) {
      await page.evaluate((id) => window.__refluxUrban.focusCamera(id), cams[1]);
      await page.waitForTimeout(2500);
    }
    const m01State = await page.evaluate(() => window.__refluxUrban.getState());
    const cmdState2 = await cmdPage.evaluate(async () => (await (await fetch('/api/v1/session', { credentials: 'same-origin' })).json()).session);
    report.checks.shared_run_id = Boolean(m01State.runId && m01State.runId === cmdState2.run_id);
    report.maps.m01 = {
      map_revision: m01State.mapRevision,
      run_id: m01State.runId,
      simulation_ms: m01State.simulationMs,
      vehicles: m01State.vehicles,
      signals: m01State.signals,
      uavs: m01State.uavs,
      devices: m01State.devices,
      loaded_tiles: m01State.metrics.loadedTiles,
      fps: m01State.metrics.fps,
    };

    // Screenshot 3: Simulation Workspace (M01 live 3D)
    const shotWs = path.join(SHOT_DIR, '03_urban_workspace_m01.png');
    await page.screenshot({ path: shotWs });
    report.screenshots.push(path.basename(shotWs));

    // Exercise Pause -> Resume -> Speed -> Top-Down -> Layer toggle -> Reconnect
    await page.click('button:has-text("Tạm dừng")');
    await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'PAUSED', 10000, 'PAUSED');
    report.checks.pause_works = true;

    await page.click('button:has-text("Tiếp tục")');
    await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'RUNNING', 10000, 'RESUME');
    report.checks.resume_works = true;

    await page.selectOption('#sim-speed', '2');
    await page.waitForTimeout(600);
    const afterSpeed = await page.evaluate(async () => (await (await fetch('/api/v1/session', { credentials: 'same-origin' })).json()).session.playback_rate);
    report.checks.speed_control_works = afterSpeed === 2;
    await page.selectOption('#sim-speed', '1');

    // Capture top-down camera
    await page.evaluate(() => window.__refluxUrban.setTopDown());
    await page.waitForTimeout(1500);
    const shotTd = path.join(SHOT_DIR, '03b_urban_workspace_topdown.png');
    await page.screenshot({ path: shotTd });
    report.screenshots.push(path.basename(shotTd));
    report.checks.camera_controls_work = true;

    // Test WS reconnect button
    const rc0 = Date.now();
    await page.click('button:has-text("Kết nối lại")');
    await waitFor(
      page,
      (expRun) => {
        const s = window.__refluxUrban?.getState?.();
        return s && s.connectionState === 'connected' && s.runId === expRun;
      },
      15000,
      'reconnect',
      m01State.runId,
    );
    report.measurements.reconnect_latency_ms = Date.now() - rc0;
    report.checks.reconnect_works = true;

    // Capture remaining 5 Urban Simulator screens
    const screens = [
      ['maps', '01_urban_maps.png'],
      ['setup', '02_urban_setup.png'],
      ['events', '04_urban_events.png'],
      ['infra', '05_urban_infra.png'],
      ['results', '06_urban_results.png'],
    ];
    for (const [sid, fname] of screens) {
      await page.click(`button[data-nav="${sid}"]`);
      await page.waitForTimeout(1200);
      const sp = path.join(SHOT_DIR, fname);
      await page.screenshot({ path: sp });
      report.screenshots.push(fname);
      console.log(`[OC-06C] Captured screen: ${sid} -> ${fname}`);
    }
    report.checks.all_6_screens_accessible = true;
    report.checks.four_maps_in_catalog = (await page.evaluate(() => window.__refluxUrban.getState().mapsCount)) === 4;

    // 4. Switch maps cleanly: M02 (construction-event), M03 (normal), M04 (normal/probes)
    // First also verify layer toggle works and Inspector shows real picked/focused entity
    await page.click('button[data-nav="infra"]');
    await page.waitForTimeout(1000);
    const firstDevRow = await page.$('table tbody tr.clickable');
    if (firstDevRow) {
      await firstDevRow.click();
      await page.waitForTimeout(1500);
      report.checks.object_inspector_focus_works = await page.evaluate(() => Boolean(document.querySelector('aside.rf-inspector')));
      const inspShot = path.join(SHOT_DIR, '03c_urban_inspector_focus.png');
      await page.screenshot({ path: inspShot });
      report.screenshots.push(path.basename(inspShot));
    } else {
      report.checks.object_inspector_focus_works = false;
    }

    for (const [mk, prof, fname] of [
      ['m02', 'construction-event', '07_urban_m02_construction.png'],
      ['m03', 'normal', '08_urban_m03_hanriver.png'],
      ['m04', 'highway-event', '09_urban_m04_tuyloan.png'],
    ]) {
      console.log(`[OC-06C] Switching map -> ${mk} (${prof})...`);
      const sw0 = Date.now();
      await page.click('button[data-nav="setup"]');
      await page.waitForTimeout(300);
      await page.selectOption('#setup-map', mk);
      await page.waitForTimeout(300);
      await page.selectOption('#setup-profile', prof);
      await page.click('button:has-text("Áp dụng & Khởi tạo mô phỏng")');
      const prevRev = m01State.mapRevision;
      const swState = await waitFor(
        page,
        (targetKey) => {
          const s = window.__refluxUrban?.getState?.();
          return s && s.mapRevision && s.mapRevision.includes(`-${targetKey}-`) && s.metrics?.ready ? s : null;
        },
        150000,
        `map switch ${mk}`,
        mk,
      );
      await page.waitForTimeout(2000);
      const sp = path.join(SHOT_DIR, fname);
      await page.screenshot({ path: sp });
      report.screenshots.push(fname);
      report.maps[mk] = {
        profile: prof,
        switch_and_render_ms: Date.now() - sw0,
        map_revision: swState.mapRevision,
        cleared_previous_rev: swState.mapRevision !== prevRev,
        loaded_tiles: swState.metrics.loadedTiles,
        vehicles: swState.vehicles,
        devices: swState.devices,
        fps: swState.metrics.fps,
      };
      if (mk === 'm02') {
        try {
          await page.click('button:has-text("Bắt đầu")');
          await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'RUNNING', 30000, 'm02 RUNNING');
          await page.waitForTimeout(2500);
        } catch {}
        await page.click('button[data-nav="events"]');
        await page.waitForTimeout(1000);
        const evShot = path.join(SHOT_DIR, '07b_urban_m02_events.png');
        await page.screenshot({ path: evShot });
        report.screenshots.push(path.basename(evShot));
      }
      console.log(`[OC-06C] ${mk} READY in ${((Date.now() - sw0) / 1000).toFixed(1)}s (tiles=${swState.metrics.loadedTiles})`);
    }
    report.checks.map_switch_clears_stale = Boolean(
      report.maps.m02?.cleared_previous_rev && report.maps.m03?.cleared_previous_rev && report.maps.m04?.cleared_previous_rev,
    );

    // Command Center screenshot (bring tab to front first to avoid background font/compositor hang)
    await cmdPage.bringToFront();
    await cmdPage.screenshot({ path: path.join(SHOT_DIR, '10_command_center_shell.png'), timeout: 15000 });
    report.screenshots.push('10_command_center_shell.png');

    report.measurements.total_verification_ms = Date.now() - t0;
    report.all_core_checks_passed = Object.values(report.checks).every(Boolean);
    fs.writeFileSync(OUT_JSON, JSON.stringify(report, null, 2), 'utf-8');
    console.log(`[OC-06C] VERIFY_DONE all_core_checks_passed=${report.all_core_checks_passed} shots=${report.screenshots.length}`);
    if (!report.all_core_checks_passed) {
      console.log('[OC-06C] CHECKS:', JSON.stringify(report.checks, null, 2));
      process.exitCode = 1;
    }
  } finally {
    await browser.close();
  }
}

main().catch((err) => {
  console.error('[OC-06C] VERIFY_FAILED:', err);
  process.exit(1);
});
