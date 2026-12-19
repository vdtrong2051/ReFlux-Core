/**
 * OC-06C.Fix01 live verification & stage-by-stage profiling script.
 * Uses installed Edge + playwright-core, writes FUNCTIONAL_RESULTS.json & MAP_LOADING_PROFILE.json.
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
const SHOT_DIR = args.shots || 'E:\\1_BigProject\\_setup_ReFlux\\Evidence\\S1\\OC-06C-Fix01\\Screenshots\\After';
const OUT_DIR = args.outDir || 'E:\\1_BigProject\\_setup_ReFlux\\Evidence\\S1\\OC-06C-Fix01';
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
  if (!r.ok) throw new Error(`issue-bootstrap HTTP ${r.status}`);
  return (await r.json()).ticket;
}

async function waitFor(page, fn, timeoutMs = 60000, label = 'cond', arg = undefined) {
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
  const t0 = Date.now();
  const active = JSON.parse(fs.readFileSync(ACTIVE_FILE, 'utf-8'));
  const baseUrl = `http://127.0.0.1:${PORT}`;
  const adminToken = active.token;

  const profile = { schema_version: 1, generated_at_utc: new Date().toISOString(), stages: {} };
  const results = {
    schema_version: 1,
    generated_at_utc: new Date().toISOString(),
    browser_executable: EDGE_EXE,
    checks: {},
    screenshots: [],
    console_errors: [],
    page_errors: [],
  };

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
    const cmdTicket = await issueTicket(baseUrl, adminToken, 'command', 'OPERATOR', []);

    const ctxUrban = await browser.newContext({ viewport: { width: 1400, height: 840 } });
    const ctxCmd = await browser.newContext({ viewport: { width: 1200, height: 760 } });
    const page = await ctxUrban.newPage();
    const cmdPage = await ctxCmd.newPage();
    page.on('console', (m) => { if (m.type() === 'error') results.console_errors.push(m.text()); });
    page.on('pageerror', (e) => results.page_errors.push(String(e)));

    const nav0 = Date.now();
    await page.goto(`${baseUrl}/urban#bt=${urbanTicket}`, { waitUntil: 'domcontentloaded' });
    const readySt = await waitFor(
      page,
      () => {
        const s = window.__refluxUrban?.getState?.();
        return s && s.connectionState === 'connected' && s.metrics?.ready ? s : null;
      },
      60000,
      'Urban initial ready',
    );
    const firstFrameMs = Date.now() - nav0;
    results.checks.urban_auto_auth_ok = readySt.role === 'OPERATOR' && readySt.capabilities.includes('session.lifecycle');
    results.checks.hash_ticket_stripped = !page.url().includes('#bt=');
    profile.stages.m01_initial = {
      wall_to_first_usable_frame_ms: firstFrameMs,
      engine_timings: readySt.metrics.loadTimings,
      loaded_tiles: readySt.metrics.loadedTiles,
    };

    // Command Center auto-auth via #bt= fragment (no manual token input!)
    await cmdPage.goto(`${baseUrl}/command#bt=${cmdTicket}`, { waitUntil: 'domcontentloaded' });
    await cmdPage.waitForTimeout(1800);
    const cmdHasPasswordInput = await cmdPage.evaluate(() => Boolean(document.querySelector('input[type="password"]')));
    const cmdText = await cmdPage.evaluate(() => document.body.innerText);
    results.checks.command_no_manual_token_input = !cmdHasPasswordInput;
    results.checks.command_auto_auth_vietnamese = cmdText.includes('Người vận hành') || cmdText.includes('Đã kết nối');
    await cmdPage.bringToFront();
    await cmdPage.screenshot({ path: path.join(SHOT_DIR, '10_command_center_auto_auth.png'), timeout: 15000 });
    results.screenshots.push('10_command_center_auto_auth.png');
    await page.bringToFront();

    // Start M01 simulation
    let st = await page.evaluate(() => window.__refluxUrban.getState());
    if (st.sessionStatus === 'READY') {
      await page.click('button:has-text("Bắt đầu")');
      await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'RUNNING', 35000, 'm01 RUNNING');
    }
    console.log('[Fix01] M01 running; waiting for moving vehicles...');
    await page.waitForTimeout(10000);
    const m01Run = await page.evaluate(() => window.__refluxUrban.getState());
    results.checks.m01_moving_vehicles = m01Run.vehicles > 0;
    results.checks.m01_devices_loaded = m01Run.devices > 0;

    // 03: M01 Operational workspace (layer panel collapsed!)
    await page.screenshot({ path: path.join(SHOT_DIR, '03_urban_workspace_m01.png') });
    results.screenshots.push('03_urban_workspace_m01.png');

    // 03b: Top-down
    await page.evaluate(() => window.__refluxUrban.setTopDown());
    await page.waitForTimeout(1200);
    await page.screenshot({ path: path.join(SHOT_DIR, '03b_urban_workspace_m01_topdown.png') });
    results.screenshots.push('03b_urban_workspace_m01_topdown.png');

    // 03c: Perspective
    await page.evaluate(() => window.__refluxUrban.setPerspective());
    await page.waitForTimeout(1200);
    await page.screenshot({ path: path.join(SHOT_DIR, '03c_urban_workspace_m01_perspective.png') });
    results.screenshots.push('03c_urban_workspace_m01_perspective.png');

    // 03d: Grouped layer panel expanded
    await page.evaluate(() => window.__refluxUrban.setLayerPanelOpen(true));
    await page.waitForTimeout(400);
    await page.screenshot({ path: path.join(SHOT_DIR, '03d_urban_layers_expanded.png') });
    results.screenshots.push('03d_urban_layers_expanded.png');
    await page.evaluate(() => window.__refluxUrban.setLayerPanelOpen(false));

    // 03e: Selected Vehicle Inspector
    const vehOk = await page.evaluate(() => window.__refluxUrban.selectFirstVehicle());
    results.checks.vehicle_inspector_ok = vehOk;
    await page.waitForTimeout(1200);
    await page.screenshot({ path: path.join(SHOT_DIR, '03e_urban_vehicle_inspector.png') });
    results.screenshots.push('03e_urban_vehicle_inspector.png');

    // 03f: Selected UAV Inspector (grounded READY, zero label overlap)
    const uavOk = await page.evaluate(() => window.__refluxUrban.selectFirstUav());
    results.checks.uav_inspector_ok = uavOk;
    await page.waitForTimeout(1200);
    await page.screenshot({ path: path.join(SHOT_DIR, '03f_urban_uav_inspector.png') });
    results.screenshots.push('03f_urban_uav_inspector.png');

    // Capture Pause/Resume/Speed activity then all 5 other screens
    await page.click('button:has-text("Tạm dừng")');
    await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'PAUSED', 10000, 'PAUSED');
    await page.click('button:has-text("Tiếp tục")');
    await waitFor(page, () => window.__refluxUrban.getState().sessionStatus === 'RUNNING', 10000, 'RESUME');

    for (const [sid, fname] of [
      ['maps', '01_urban_maps.png'],
      ['setup', '02_urban_setup.png'],
      ['events', '04_urban_events.png'],
      ['infra', '05_urban_infra.png'],
      ['results', '06_urban_results.png'],
    ]) {
      await page.click(`button[data-nav="${sid}"]`);
      await page.waitForTimeout(1200);
      if (sid === 'maps') {
        await page.evaluate(async () => {
          const imgs = Array.from(document.querySelectorAll('img.rf-map-preview'));
          await Promise.all(
            imgs.map((img) =>
              img.complete
                ? Promise.resolve()
                : new Promise((res) => {
                    img.addEventListener('load', res, { once: true });
                    img.addEventListener('error', res, { once: true });
                    setTimeout(res, 8000);
                  }),
            ),
          );
        });
        await page.waitForTimeout(300);
      }
      await page.screenshot({ path: path.join(SHOT_DIR, fname) });
      results.screenshots.push(fname);
      console.log(`[Fix01] Captured ${sid} -> ${fname}`);
    }

    // Sequential map switches M02 -> M03 -> M04 with stage-by-stage timing!
    for (const [mk, prof, fname] of [
      ['m02', 'construction-event', '07_urban_m02_construction.png'],
      ['m03', 'normal', '08_urban_m03_hanriver.png'],
      ['m04', 'highway-event', '09_urban_m04_tuyloan.png'],
    ]) {
      console.log(`[Fix01] Switching -> ${mk} (${prof})...`);
      const sw0 = Date.now();
      await page.click('button[data-nav="setup"]');
      await page.waitForTimeout(250);
      await page.selectOption('#setup-map', mk);
      await page.waitForTimeout(250);
      await page.selectOption('#setup-profile', prof);
      await page.click('button:has-text("Áp dụng và khởi tạo mô phỏng")');

      const swSt = await waitFor(
        page,
        (target) => {
          const s = window.__refluxUrban?.getState?.();
          return s && s.mapRevision && s.mapRevision.includes(`-${target}-`) && s.metrics?.ready ? s : null;
        },
        150000,
        `switch ${mk}`,
        mk,
      );
      const swWallMs = Date.now() - sw0;
      await page.waitForTimeout(1800);
      await page.screenshot({ path: path.join(SHOT_DIR, fname) });
      results.screenshots.push(fname);
      profile.stages[`switch_${mk}`] = {
        profile: prof,
        wall_total_ms: swWallMs,
        backend_timings_ms: swSt.lastSwitchTimings,
        engine_timings_ms: swSt.metrics.loadTimings,
        loaded_tiles: swSt.metrics.loadedTiles,
        fps: swSt.metrics.fps,
        idle_render: swSt.metrics.idleRender,
      };

      if (mk === 'm02') {
        await page.click('button[data-nav="events"]');
        await page.waitForTimeout(1000);
        const evText = await page.evaluate(() => document.body.innerText);
        results.checks.m02_event_lanes_visible = evText.includes('1175814889_1') && evText.includes('1175814890_0');
        await page.screenshot({ path: path.join(SHOT_DIR, '07b_urban_m02_events.png') });
        results.screenshots.push('07b_urban_m02_events.png');
      }
      console.log(`[Fix01] ${mk} READY in ${(swWallMs / 1000).toFixed(1)}s (tiles=${swSt.metrics.loadedTiles})`);
    }

    profile.total_verification_ms = Date.now() - t0;
    results.all_passed = Object.values(results.checks).every(Boolean);
    fs.writeFileSync(path.join(OUT_DIR, 'MAP_LOADING_PROFILE.json'), JSON.stringify(profile, null, 2), 'utf-8');
    fs.writeFileSync(path.join(OUT_DIR, 'FUNCTIONAL_RESULTS.json'), JSON.stringify(results, null, 2), 'utf-8');
    console.log(`[Fix01] DONE all_passed=${results.all_passed} shots=${results.screenshots.length} checks=${JSON.stringify(results.checks)}`);
  } finally {
    await browser.close();
  }
}

main().catch((err) => {
  console.error('[Fix01] FAILED:', err);
  process.exit(1);
});
