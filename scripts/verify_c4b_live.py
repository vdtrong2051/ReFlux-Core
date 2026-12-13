"""Windows C4-B acceptance: actual C3 Godot+SUMO, independent FastAPI and Chromium UI.
No fixture substitute for live gates. CDP uses installed Edge/Chrome, no new npm packages.
"""

import argparse
import asyncio
import base64
import contextlib
import ctypes
import hashlib
import json
import os
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "apps/command-center/frontend"
DIST = FRONT / "dist"
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend"), str(ROOT / "scripts")]
from verify_c4a_live import api, check, write
from run_simulator_ui import serve_session, fixture_catalog
from core.traffic.sumo_adapter import SumoInstallation
from urban_world.live import make_urban_load
from urban_world.world import asset_check
from benchmark_c3c2 import preflight_load, percentile, ProcessSampler
from c4b_benchmark_guard import hidden_overlaps, classify, retry_allowed, exact_page, MAX_ATTEMPTS
from shared.contracts.observer_v1 import STARTUP_TIMEOUT_S


def free(port):
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))


def browser_exe():
    if os.environ.get("REFLUX_BROWSER"):
        p = Path(os.environ["REFLUX_BROWSER"])
        check(p.is_file(), "REFLUX_BROWSER is invalid")
        return p
    roots = [
        Path(os.environ[k])
        for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
        if k in os.environ
    ]
    for root in roots:
        for rel in (
            "Microsoft/Edge/Application/msedge.exe",
            "Google/Chrome/Application/chrome.exe",
        ):
            p = root / rel
            if p.is_file():
                return p
    for n in ("msedge", "chrome", "chromium"):
        p = shutil.which(n)
        if p:
            return Path(p)
    raise RuntimeError(
        "Install Edge/Chrome or set REFLUX_BROWSER to its executable; no browser substitute"
    )


def alive(pid):
    if os.name != "nt":
        return False
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k.OpenProcess.restype = ctypes.c_void_p
    k.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return ctypes.get_last_error() == 5
    try:
        code = ctypes.c_uint32()
        return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259
    finally:
        k.CloseHandle(h)


class Backend:
    def __init__(self, out, db, port=8767, obs=8766):
        self.out, self.db, self.port, self.obs = out, db, port, obs
        self.proc = None
        self.log = None

    def start(self):
        free(self.port)
        self.log = self.out.open("w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "scripts/run_command_center.py"),
                "--database",
                str(self.db),
                "--port",
                str(self.port),
                "--observer-port",
                str(self.obs),
                "--frontend",
                str(DIST),
                "--stdin-shutdown",
            ],
            stdin=subprocess.PIPE,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 20
        try:
            while time.monotonic() < deadline:
                check(self.proc.poll() is None, "CC backend exited")
                try:
                    if api(self.port, "/ready")["database_schema"] == 2:
                        with urlopen(f"http://127.0.0.1:{self.port}/", timeout=2) as r:
                            check(
                                r.status == 200 and b"ReFlux" in r.read(),
                                "production frontend not served",
                            )
                        return self
                except OSError:
                    pass
                time.sleep(0.1)
            raise TimeoutError("backend readiness")
        except BaseException:
            self.stop()
            raise

    def stop(self):
        if not self.proc:
            return
        proc = self.proc
        try:
            if proc.poll() is None:
                try:
                    proc.stdin.write(b"stop\n")
                    proc.stdin.flush()
                    proc.stdin.close()
                except OSError:
                    pass
            try:
                code = proc.wait(12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)
                raise RuntimeError("backend forced shutdown")
            check(code == 0, "backend shutdown failed")
        finally:
            self.log.close()
            self.proc = None


class Browser:
    def __init__(self, out, port=8767, size=(1280, 720)):
        self.out, self.port, self.size = out, port, size
        self.proc = None
        self.log = None
        self.ws = None
        self.browser_ws = None
        self.serial = 0
        self.errors = []
        self.lock = asyncio.Lock()
        self.browser_pid = None
        self.target_id = None
        self.url = f"http://127.0.0.1:{port}/?acceptance=1"

    async def start(self, *, require_probe=True):
        from websockets.asyncio.client import connect

        self.out.mkdir(parents=True, exist_ok=False)
        self.profile = self.out / "profile"
        self.profile.mkdir()
        self.log = (self.out / "browser.log").open("w", encoding="utf-8")
        args = [
            str(browser_exe()),
            "--user-data-dir=" + str(self.profile),
            "--remote-debugging-port=0",
            "--remote-debugging-address=127.0.0.1",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-sync",
            "--disable-background-networking",
            "--disable-default-apps",
            "--disable-component-update",
            "--disable-background-mode",
            "--no-proxy-server",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--disable-features=CalculateNativeWinOcclusion",
            "--window-position=0,0",
            f"--window-size={self.size[0]},{self.size[1]}",
            "--app=" + self.url,
        ]
        # No headless substitute for Windows acceptance. Only this owned profile is affected.
        write(
            self.out / "browser-launch.json",
            {
                "mode": "app",
                "isolated_profile": True,
                "flags": [a for a in args[1:] if not a.startswith("--user-data-dir=")],
                "requested_window": list(self.size),
            },
        )
        self.proc = subprocess.Popen(args, stdout=self.log, stderr=subprocess.STDOUT)
        self.browser_pid = self.proc.pid
        try:
            active = self.profile / "DevToolsActivePort"
            deadline = time.monotonic() + 25
            while not active.exists():
                check(self.proc.poll() is None, "browser exited before CDP startup")
                if time.monotonic() > deadline:
                    raise TimeoutError("browser CDP startup")
                await asyncio.sleep(0.1)
            lines = active.read_text().splitlines()
            self.debug_port = int(lines[0])
            browser_uri = f"ws://127.0.0.1:{self.debug_port}" + lines[1]
            self.browser_ws = await connect(
                browser_uri, max_size=32 * 1024 * 1024, close_timeout=1, proxy=None
            )

            def targets():
                with urlopen(f"http://127.0.0.1:{self.debug_port}/json/list", timeout=3) as r:
                    return json.load(r)

            target = None
            for _ in range(100):
                target = exact_page(await asyncio.to_thread(targets), self.url)
                if target:
                    break
                await asyncio.sleep(0.15)
            check(
                target is not None,
                "exact Command Center browser target missing; no fallback to arbitrary tab",
            )
            self.target_id = target["id"]
            self.ws = await connect(
                target["webSocketDebuggerUrl"],
                max_size=32 * 1024 * 1024,
                close_timeout=1,
                proxy=None,
            )
            await self.call("Runtime.enable")
            await self.call("Page.enable")
            # Chromium may advertise the intended App URL before its first navigation commits.
            nav = await self.call("Page.navigate", {"url": self.url})
            check(not nav.get("errorText"), "app navigation failed: " + str(nav.get("errorText")))
            ready_expr = (
                "!!window.__refluxProbe"
                if require_probe
                else "!!document.querySelector('[data-testid=map-host] canvas')"
            )
            await self.wait(ready_expr + " && location.href===" + json.dumps(self.url), timeout=20)
            await self.prepare()
            return self
        except BaseException:
            await self.stop()
            raise

    async def prepare(self):
        # Close only extra page targets in the newly created, owned browser instance.
        # Do not touch personal Chrome/Edge processes or profiles.
        closed = []
        for _ in range(5):
            targets = (await self.call("Target.getTargets", browser=True))["targetInfos"]
            target = next(
                (
                    t
                    for t in targets
                    if t["targetId"] == self.target_id
                    and t["type"] == "page"
                    and t["url"] == self.url
                ),
                None,
            )
            check(target is not None, "owned Command Center target changed")
            extras = [t for t in targets if t["type"] == "page" and t["targetId"] != self.target_id]
            for t in extras:
                result = await self.call(
                    "Target.closeTarget", {"targetId": t["targetId"]}, browser=True
                )
                check(result.get("success") is True, "cannot close extra isolated page")
                closed.append(t["targetId"])
            # Preserve requested window sizes. Opposite-corner placement is best-effort;
            # at 1000/full HD, a single screen cannot guarantee non-overlap.
            screen = await self.js(
                "({left:screen.availLeft||0,top:screen.availTop||0,width:screen.availWidth,height:screen.availHeight})"
            )
            win = await self.call(
                "Browser.getWindowForTarget", {"targetId": self.target_id}, browser=True
            )
            bounds = {
                "left": int(screen["left"] + max(0, screen["width"] - self.size[0])),
                "top": int(screen["top"] + max(0, screen["height"] - self.size[1])),
                "width": self.size[0],
                "height": self.size[1],
            }
            if win.get("bounds", {}).get("windowState") != "normal":
                await self.call(
                    "Browser.setWindowBounds",
                    {"windowId": win["windowId"], "bounds": {"windowState": "normal"}},
                    browser=True,
                )
            await self.call(
                "Browser.setWindowBounds",
                {"windowId": win["windowId"], "bounds": bounds},
                browser=True,
            )
            await self.call("Target.activateTarget", {"targetId": self.target_id}, browser=True)
            await self.call("Page.bringToFront")
            # Consecutive samples, including genuine rAF progress, not merely CDP success.
            stable = True
            for _ in range(8):
                sample = await self.js(
                    "new Promise(resolve=>{if(document.visibilityState!=='visible'){resolve(false);return}const t=setTimeout(()=>resolve(false),500);requestAnimationFrame(()=>{clearTimeout(t);resolve(document.visibilityState==='visible' && location.href==="
                    + json.dumps(self.url)
                    + ")})})"
                )
                if not sample:
                    stable = False
                    break
                await asyncio.sleep(0.25)
            targets = (await self.call("Target.getTargets", browser=True))["targetInfos"]
            pages = [t for t in targets if t["type"] == "page"]
            if stable and len(pages) == 1 and pages[0]["targetId"] == self.target_id:
                actual = await self.call(
                    "Browser.getWindowBounds", {"windowId": win["windowId"]}, browser=True
                )
                write(
                    self.out / "environment-preflight.json",
                    {
                        "status": "PASS",
                        "closed_extra_pages": len(closed),
                        "target_id": self.target_id,
                        "requested_bounds": bounds,
                        "actual_bounds": actual["bounds"],
                        "screen": screen,
                        "visible_samples": 8,
                    },
                )
                return
        write(
            self.out / "environment-preflight.json",
            {
                "status": "INVALID",
                "closed_extra_pages": len(closed),
                "reason": "no stable single visible owned page",
            },
        )
        raise RuntimeError(
            "browser environment not stable before measured run; inspect environment-preflight.json"
        )

    async def call(self, method, params=None, *, browser=False):
        ws = self.browser_ws if browser else self.ws
        async with self.lock:
            self.serial += 1
            n = self.serial
            await ws.send(json.dumps({"id": n, "method": method, "params": params or {}}))
            while True:
                p = json.loads(await asyncio.wait_for(ws.recv(), 20))
                if p.get("method") == "Runtime.exceptionThrown":
                    self.errors.append(p.get("params", {}).get("exceptionDetails", {}))
                if p.get("id") == n:
                    if "error" in p:
                        raise RuntimeError(f"CDP {method}: {p['error']}")
                    return p.get("result", {})

    async def js(self, expression):
        p = await self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if "exceptionDetails" in p:
            raise RuntimeError("browser JS: " + str(p["exceptionDetails"]))
        return p.get("result", {}).get("value")

    async def wait(self, expression, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if await self.js(expression):
                    return
            except (RuntimeError, TimeoutError):
                pass
            await asyncio.sleep(0.15)
        raise AssertionError("browser state timeout: " + expression)

    async def snapshot(self):
        return await self.js("window.__refluxProbe.snapshot()")

    async def click(self, selector):
        found = await self.js(
            f"(()=>{{const e=document.querySelector({json.dumps(selector)});if(!e||e.disabled)return false;e.click();return true}})()"
        )
        check(found, "UI element missing/disabled " + selector)

    async def text(self, selector, value):
        expression = """(()=>{const e=document.querySelector(SEL);if(!e)return false;const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;set.call(e,VAL);e.dispatchEvent(new Event('input',{bubbles:true}));return true})()""".replace(
            "SEL", json.dumps(selector)
        ).replace("VAL", json.dumps(value))
        check(await self.js(expression), "input not found")

    async def screenshot(self, path):
        data = await self.call(
            "Page.captureScreenshot",
            {"format": "png", "captureBeyondViewport": False, "fromSurface": True},
        )
        path.write_bytes(base64.b64decode(data["data"]))

    async def stop(self):
        if not self.proc:
            return
        proc = self.proc
        ids = []
        forced = False
        try:
            if self.browser_ws:
                try:
                    result = await self.call("SystemInfo.getProcessInfo", browser=True)
                    ids = [int(x["id"]) for x in result.get("processInfo", []) if int(x["id"]) > 0]
                except Exception:
                    pass
                with contextlib.suppress(Exception):
                    await self.call("Browser.close", browser=True)
            for ws in (self.ws, self.browser_ws):
                if ws:
                    with contextlib.suppress(Exception):
                        await ws.close()
            try:
                await asyncio.to_thread(proc.wait, 12)
            except subprocess.TimeoutExpired:
                proc.terminate()
                await asyncio.to_thread(proc.wait, 5)
                forced = True
            if os.name == "nt":
                deadline = time.monotonic() + 6
                while time.monotonic() < deadline and any(alive(i) for i in ids):
                    await asyncio.sleep(0.2)
                check(not any(alive(i) for i in ids), "owned browser process still active")
            check(
                not forced and proc.returncode == 0, "browser shutdown failed or forced termination"
            )
            write(
                self.out / "browser_shutdown.json",
                {
                    "status": "PASS",
                    "root_pid": proc.pid,
                    "known_cdp_pids": ids,
                    "exit": proc.returncode,
                    "forced": forced,
                },
            )
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(5)
            if self.log:
                self.log.close()
            self.proc = None


async def browser_crud(b):
    # UI events through the actual DOM/React form, then verify authoritative REST/SQLite.
    await b.js(
        "[...document.querySelectorAll('nav button')].find(e=>e.textContent==='IOC').click()"
    )
    await b.click('[data-testid="new-entity"]')
    await b.text('[data-testid="entity-id"]', "c4b-ui-ioc")
    await b.text('[data-testid="entity-name"]', "IOC nghiệm thu")
    await b.click('[data-testid="save-entity"]')
    await b.wait(
        "!document.querySelector('[data-testid=save-entity]') && document.body.textContent.includes('IOC nghiệm thu')"
    )
    row = next(x for x in api(8767, "/api/v1/registry") if x["id"] == "c4b-ui-ioc")
    check(row["name"] == "IOC nghiệm thu" and row["observed_status"] is None, "UI registry create")
    await b.click('[aria-label="Sửa IOC nghiệm thu"]')
    await b.text('[data-testid="entity-name"]', "IOC nghiệm thu 2")
    await b.click('[data-testid="save-entity"]')
    await b.wait(
        "!document.querySelector('[data-testid=save-entity]') && document.body.textContent.includes('IOC nghiệm thu 2')"
    )
    await b.click('[aria-label="Sửa IOC nghiệm thu 2"]')
    check(
        await b.js(
            "(()=>{const e=[...document.querySelectorAll('.editor button')].find(e=>e.textContent==='Xóa');if(!e)return false;e.click();return true})()"
        ),
        "delete dialog missing",
    )
    await b.wait("!!document.querySelector('dialog[open]')")
    await b.screenshot(b.out / "confirmation.png")
    await b.js("document.querySelector('dialog button').click()")
    await b.wait("!document.querySelector('dialog[open]')")
    check(
        any(x["id"] == "c4b-ui-ioc" for x in api(8767, "/api/v1/registry")), "cancel deleted entity"
    )
    await b.js(
        "[...document.querySelectorAll('.editor button')].find(e=>e.textContent==='Xóa').click()"
    )
    await b.click('[data-testid="confirm-delete"]')
    await b.wait("!document.querySelector('[data-testid=save-entity]')")
    check(
        not any(x["id"] == "c4b-ui-ioc" for x in api(8767, "/api/v1/registry")),
        "delete not persisted",
    )
    check(
        {x["action"] for x in api(8767, "/api/v1/audit") if x["entity_id"] == "c4b-ui-ioc"}
        == {"create", "update", "delete"},
        "CRUD audit",
    )
    await b.js(
        "[...document.querySelectorAll('nav button')].find(e=>e.textContent==='Tổng quan').click()"
    )


async def spatial_ui(b, out):
    await b.js(
        "[...document.querySelectorAll('nav button')].find(e=>e.textContent==='Phân vùng').click()"
    )
    await b.click('[data-testid="new-entity"]')
    await b.text('[data-testid="entity-id"]', "c4b-zone")
    await b.text('[data-testid="entity-name"]', "Vùng nghiệm thu")
    await b.js(
        "[...document.querySelectorAll('.spatial button')].find(e=>e.textContent.includes('Chọn 2 góc')).click()"
    )
    rect = await b.js(
        "(()=>{const r=document.querySelector('.map-dynamic').getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height}})()"
    )

    async def point(x, y):
        await b.call(
            "Input.dispatchMouseEvent",
            {
                "type": "mousePressed",
                "x": x,
                "y": y,
                "button": "left",
                "buttons": 1,
                "clickCount": 1,
            },
        )
        await b.call(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseReleased",
                "x": x,
                "y": y,
                "button": "left",
                "buttons": 0,
                "clickCount": 1,
            },
        )

    await point(rect["x"] + rect["w"] * 0.28, rect["y"] + rect["h"] * 0.33)
    await point(rect["x"] + rect["w"] * 0.65, rect["y"] + rect["h"] * 0.70)
    await b.wait("!document.querySelector('[data-testid=save-entity]').disabled")
    await b.click('[data-testid="save-entity"]')
    await b.wait("!document.querySelector('[data-testid=save-entity]')")
    row = next(x for x in api(8767, "/api/v1/registry") if x["id"] == "c4b-zone")
    m = api(8767, "/api/v1/map")["map"]
    check(
        row["spatial"]["shape"] == "rectangle" and row["spatial"]["map_hash"] == m["map_hash"],
        "actual map-scoped zone CRUD",
    )
    await b.js(
        "[...document.querySelectorAll('nav button')].find(e=>e.textContent==='Trạm gác').click()"
    )
    await b.click('[data-testid="new-entity"]')
    await b.text('[data-testid="entity-id"]', "c4b-edge")
    await b.text('[data-testid="entity-name"]', "Trạm nghiệm thu")
    await b.js(
        "(()=>{const e=[...document.querySelectorAll('.editor select')].find(s=>[...s.options].some(o=>o.value==='c4b-zone'));e.value='c4b-zone';e.dispatchEvent(new Event('change',{bubbles:true}));})()"
    )
    await b.js(
        "[...document.querySelectorAll('.spatial button')].find(e=>e.textContent.includes('Chọn điểm')).click()"
    )
    await point(rect["x"] + rect["w"] * 0.48, rect["y"] + rect["h"] * 0.52)
    await b.wait("!document.querySelector('[data-testid=save-entity]').disabled")
    await b.click('[data-testid="save-entity"]')
    await b.wait("!document.querySelector('[data-testid=save-entity]')")
    edge = next(x for x in api(8767, "/api/v1/registry") if x["id"] == "c4b-edge")
    check(
        edge["zone_id"] == "c4b-zone"
        and edge["spatial"]["shape"] == "point"
        and edge["spatial"]["map_hash"] == m["map_hash"],
        "map-scoped edge placement",
    )
    await b.screenshot(out / "spatial-registry.png")
    write(out / "spatial-registry.json", {"zone": row, "edge": edge})
    await b.js(
        "[...document.querySelectorAll('nav button')].find(e=>e.textContent==='Tổng quan').click()"
    )


def evidence_files(out, paths):
    result = {}
    for p in paths:
        p = out / p
        check(p.is_file(), "missing evidence " + str(p))
        result[str(p.relative_to(out)).replace("\\", "/")] = hashlib.sha256(
            p.read_bytes()
        ).hexdigest()
    return result


async def layouts(b, out):
    result = []
    for w, h in ((1150, 680), (1280, 720), (1366, 768), (1920, 1080)):
        await b.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False},
        )
        await asyncio.sleep(0.35)
        row = await b.js(
            """(()=>{const map=document.querySelector('.map-host').getBoundingClientRect();const top=document.querySelector('.top').getBoundingClientRect();const footer=document.querySelector('footer').getBoundingClientRect();const kpi=[...document.querySelectorAll('.kpis strong')].map(x=>x.getBoundingClientRect().width);return {width:innerWidth,height:innerHeight,scrollWidth:document.documentElement.scrollWidth,scrollHeight:document.documentElement.scrollHeight,mapWidth:map.width,mapHeight:map.height,topHeight:top.height,footerBottom:footer.bottom,minimumKpiWidth:Math.min(...kpi)}})()"""
        )
        result.append(row)
        await b.screenshot(out / f"layout-{w}x{h}.png")
        check(
            row["width"] == w
            and row["height"] == h
            and row["scrollWidth"] <= w + 1
            and row["scrollHeight"] <= h + 1
            and row["mapWidth"] >= w * 0.5
            and row["mapHeight"] >= h * 0.42
            and 42 <= row["topHeight"] <= 80
            and row["footerBottom"] <= h + 1
            and row["minimumKpiWidth"] >= 55,
            "responsive layout gate " + str(row),
        )
    # Presentation is a real layout state, not a separate fake page.
    await b.js(
        "[...document.querySelectorAll('.top-actions button')].find(e=>e.textContent==='Trình diễn').click()"
    )
    await b.wait("document.querySelector('main').classList.contains('presentation')")
    await b.screenshot(out / "presentation.png")
    await b.js(
        "[...document.querySelectorAll('.top-actions button')].find(e=>e.textContent==='Thoát trình diễn').click()"
    )
    await b.call("Emulation.clearDeviceMetricsOverride")
    write(out / "layout.json", result)


async def setup_world(out):
    install = SumoInstallation.from_environment()
    asset_check()
    godot = Path(os.environ["REFLUX_GODOT_CONSOLE"]).resolve()
    check(
        subprocess.check_output([str(godot), "--version"], text=True, timeout=15).startswith(
            "4.7.2"
        ),
        "Godot lock",
    )
    catalog = await asyncio.to_thread(fixture_catalog, out / "fixtures", install)
    # Only main/event-loop thread owns TraCI in serve_session.
    temp = tempfile.TemporaryDirectory(prefix="reflux-c4b-")
    try:
        project = Path(temp.name) / "project"
        shutil.copytree(
            ROOT / "apps/urban-simulator/godot/rendering",
            project,
            ignore=shutil.ignore_patterns(".godot"),
        )
        with (out / "godot-import.log").open("w", encoding="utf-8") as log:
            await asyncio.to_thread(
                subprocess.run,
                [str(godot), "--headless", "--editor", "--path", str(project), "--import"],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=120,
            )
        check(
            not any(
                x in (out / "godot-import.log").read_text(encoding="utf-8", errors="replace")
                for x in ("SCRIPT ERROR", "Parse Error", "Failed to load resource")
            ),
            "Godot import failed",
        )
        return temp, project, godot, install, catalog
    except BaseException:
        temp.cleanup()
        raise


async def manual(out):
    """Automatic functional acceptance, with real SUMO and real browser DOM.
    Prior operator visual evidence is separately verified/attached by Apply Kit.
    Godot is exercised in the simultaneous 600-tick benchmarks, not simulated here.
    """
    from core.traffic.sumo_adapter import SumoAdapter
    from simulator_ui.controller import WorkspaceController
    from simulator_ui.observer import Observer

    out.mkdir(parents=True, exist_ok=False)
    free(8766)
    free(8767)
    backend = Backend(out / "backend.log", out / "cc.sqlite3")
    browser = Browser(out / "browser")
    temp = None
    ctrl = None
    trace = []
    try:
        await asyncio.to_thread(backend.start)
        await browser.start()
        await browser.wait("window.__refluxProbe.view().state==='Standby'")
        await browser.screenshot(out / "standby.png")
        await browser_crud(browser)
        temp, project, godot, install, catalog = await setup_world(out)
        ctrl = WorkspaceController(
            catalog, lambda s, n: SumoAdapter(s, install, out / f"sumo-auto-{n}.log"), "sandbox"
        )
        obs = Observer()
        obs.publish(ctrl)
        seq = 0

        def action(name):
            nonlocal seq
            seq += 1
            ctrl.command(dict(kind="control", action=name, request_id=str(seq)))
            obs.publish(ctrl)
            trace.append(dict(action=name, **ctrl.state()))

        async def step_many(count):
            for _ in range(count):
                ctrl.step()
                obs.publish(ctrl)
                await asyncio.sleep(0.1)

        async def state(name, tick=None, run=None):
            expr = "(()=>{const v=window.__refluxProbe.view();return v.state===" + json.dumps(name)
            if tick is not None:
                expr += " && v.tick===" + str(tick)
            if run is not None:
                expr += " && v.run===" + json.dumps(run)
            await browser.wait(expr + "})()", timeout=20)

        async with obs.listen(8766):
            await state("Connected")
            action("start")
            run = ctrl.frame["run_id"]
            await step_many(25)
            await state("Running", 25, run)
            action("pause")
            await state("Paused", 25, run)
            await browser.screenshot(out / "paused-live.png")
            # Repeated observation spans >3s; the clock remains fixed while heartbeat stays healthy.
            for _ in range(16):
                await asyncio.sleep(0.25)
                v = await browser.js("window.__refluxProbe.view()")
                a = await asyncio.to_thread(api, 8767, "/api/v1/status")
                check(
                    v["state"] == "Paused"
                    and v["tick"] == 25
                    and v["run"] == run
                    and a["state"] == "Paused"
                    and a["heartbeat_age_ms"] <= 1000,
                    "paused heartbeat or clock invalid",
                )
                trace.append(
                    dict(
                        action="paused-heartbeat",
                        tick=v["tick"],
                        heartbeat_age_ms=a["heartbeat_age_ms"],
                    )
                )
            await layouts(browser, out)
            await spatial_ui(browser, out)
            await state("Paused", 25, run)
            action("resume")
            await step_many(5)
            await state("Running", 30, run)
            # Stop/restart CC while retaining actual owner, not a mock.
            await asyncio.to_thread(backend.stop)
            await state("Disconnected")
            await browser.screenshot(out / "disconnected.png")
            await step_many(10)
            check(
                ctrl.frame["tick"] == 40 and ctrl.status == "RUNNING",
                "CC shutdown affected SUMO owner",
            )
            backend = Backend(out / "backend-restart.log", out / "cc.sqlite3")
            await asyncio.to_thread(backend.start)
            # Continue stepping while backend/browser reconnect; do not freeze a RUNNING clock.
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                await step_many(1)
                view = await browser.js("window.__refluxProbe.view()")
                if view["state"] == "Running" and view["run"] == run and view["tick"] >= 40:
                    break
            else:
                raise AssertionError("backend reconnect did not resync running owner")
            action("pause")
            await state("Paused", ctrl.frame["tick"], run)
            await browser.screenshot(out / "reconnected.png")
            check(
                {r["id"] for r in api(8767, "/api/v1/registry")} >= {"c4b-zone", "c4b-edge"},
                "registry persistence across restart",
            )
            action("reset")
            new = ctrl.frame["run_id"]
            check(new != run, "reset did not rotate run")
            await state("Resynchronizing", 0, new)
            # Deliberate startup hang: heartbeat repeats cannot extend the 3s deadline.
            await state("Stale", 0, new)
            s = await asyncio.to_thread(api, 8767, "/api/v1/status")
            check(
                s["heartbeat_age_ms"] <= 1000 and s["startup_age_ms"] >= STARTUP_TIMEOUT_S * 1000,
                "startup timeout with healthy heartbeat",
            )
            trace.append(dict(action="startup-timeout", **s))
            await step_many(5)
            await state("Running", 5, new)
            # Deliberate running stall: original 1s threshold, not the startup budget.
            await asyncio.sleep(1.15)
            await state("Stale", 5, new)
            s = await asyncio.to_thread(api, 8767, "/api/v1/status")
            check(
                s["heartbeat_age_ms"] <= 1000
                and s["frame_age_ms"] >= 1000
                and s["startup_age_ms"] is None,
                "active stale threshold",
            )
            trace.append(dict(action="active-stale", **s))
            await step_many(1)
            await state("Running", 6, new)
            action("pause")
            await state("Paused", 6, new)
            action("stop")
            await state("Connected")
        await state("Disconnected")
        obs2 = Observer()
        obs2.publish(ctrl)
        obs = obs2
        # Reopen a fresh observation session with the same actual simulator controller.
        async with obs2.listen(8766):
            await state("Connected")
            action("start")
            run2 = ctrl.frame["run_id"]
            await step_many(5)
            await state("Running", 5, run2)
            action("stop")
            await state("Connected")
        await state("Disconnected")
        ctrl.close()
        check(
            all(
                a.exit_code == 0 and not a.forced_shutdown and a.proc is None for a in ctrl.adapters
            ),
            "automatic SUMO shutdown",
        )
        snap = await browser.snapshot()
        check(not snap["errors"] and not browser.errors, "browser errors")
        check(
            not any(
                x["state"] == "Stale" and x["run"] == run and x["tick"] == 25
                for x in snap["states"]
            ),
            "false stale during healthy pause",
        )
        write(out / "auto-lifecycle.json", trace)
        await browser.stop()
        await asyncio.to_thread(backend.stop)
        paths = [
            "standby.png",
            "paused-live.png",
            "disconnected.png",
            "reconnected.png",
            "spatial-registry.png",
            "spatial-registry.json",
            "browser/confirmation.png",
            "presentation.png",
            "layout.json",
            "auto-lifecycle.json",
            "browser/browser_shutdown.json",
            "browser/environment-preflight.json",
            *[
                f"layout-{w}x{h}.png"
                for w, h in ((1150, 680), (1280, 720), (1366, 768), (1920, 1080))
            ],
        ]
        write(
            out / "manual_report.json",
            {
                "status": "PASS",
                "mode": "AUTOMATED_FUNCTIONAL",
                "operator": "REUSED_FIX01_SEPARATE_EVIDENCE",
                "states": snap["states"],
                "backend_restart_same_run": True,
                "ui_crud": True,
                "pause_heartbeat": True,
                "startup_timeout_and_recovery": True,
                "active_stale_and_recovery": True,
                "layout": json.loads((out / "layout.json").read_text()),
                "evidence_files": evidence_files(out, paths),
            },
        )
    finally:
        try:
            if ctrl:
                ctrl.close()
        finally:
            try:
                await browser.stop()
            finally:
                try:
                    await asyncio.to_thread(backend.stop)
                finally:
                    if temp:
                        temp.cleanup()


async def benchmark(out):
    out.mkdir(parents=True, exist_ok=False)
    free(8766)
    free(8767)
    temp, project, godot, install, catalog = await setup_world(out)
    backend = Backend(out / "backend.log", out / "cc.sqlite3")
    browser = None
    results = []
    attempts = []
    all_paths = []
    try:
        scenarios = {}
        for n in (200, 500, 1000):
            scenario = make_urban_load(out / "fixtures" / f"urban-{n}", catalog["sandbox"][0], n)
            scenarios[n] = scenario
            await asyncio.to_thread(preflight_load, out / f"preflight-{n}", install, scenario, n)
        await asyncio.to_thread(backend.start)
        for n in (200, 500, 1000):
            for attempt in range(1, MAX_ATTEMPTS + 1):
                print(
                    f"[RUN] Integrated C4-B {n} / 600 ticks — attempt {attempt}/{MAX_ATTEMPTS}",
                    flush=True,
                )
                suffix = f"{n}-attempt-{attempt}"
                bdir = out / f"browser-{suffix}"
                runpath = out / f"integrated-{suffix}"
                browser = Browser(bdir, size=(1920, 1080) if n == 1000 else (1280, 720))
                await browser.start()
                await browser.wait(
                    "window.__refluxProbe.view().state==='Standby' || window.__refluxProbe.view().state==='Disconnected'"
                )
                sample = ProcessSampler()
                stop = asyncio.Event()

                async def sample_resources():
                    while not stop.is_set():
                        sample.sample(
                            len(sample.rows),
                            {
                                "command_center": backend.proc.pid,
                                "browser_root": browser.browser_pid,
                            },
                        )
                        await asyncio.sleep(1)

                async def prepare_owner():
                    # Owner handshake is gated until isolated browser is visible and stable.
                    await browser.prepare()
                    await browser.js("window.__refluxProbe.reset()")

                sampling = asyncio.create_task(sample_resources())
                try:
                    report = await serve_session(
                        runpath,
                        project,
                        godot,
                        install,
                        {**catalog, str(n): (scenarios[n], catalog["sandbox"][1])},
                        "bench",
                        str(n),
                        "1920x1080" if n == 1000 else "1280x720",
                        8766,
                        before_owner=prepare_owner,
                        window_position="0,0",
                    )
                    snap = await browser.snapshot()
                except BaseException:
                    with contextlib.suppress(Exception):
                        write(bdir / "browser-trace.json", await browser.snapshot())
                    raise
                finally:
                    stop.set()
                    sampling.cancel()
                    await asyncio.gather(sampling, return_exceptions=True)
                    write(bdir / "process-resources.json", sample.report())
                write(bdir / "browser-trace.json", snap)
                rows = snap["rows"]
                intervals = snap["intervals"]
                owner = json.loads((runpath / "observer-identity.json").read_text())
                signal_trace = json.loads((runpath / "signal-trace.json").read_text())
                counts = report["counts"]
                ticks = [r["tick"] for r in rows]
                check(
                    ticks == sorted(set(ticks)) and all(1 <= t <= 600 for t in ticks),
                    "browser tick order",
                )
                check(
                    all(
                        r["session"] == owner["session_id"]
                        and r["run"] == owner["run_id"]
                        and all(
                            r[k] == owner[k]
                            for k in ("map_id", "map_revision", "map_hash", "geometry_hash")
                        )
                        for r in rows
                    ),
                    "browser map/run identity",
                )
                check(
                    all(
                        r["count"] == counts[r["tick"] - 1]
                        and r["signals"] == signal_trace[str(r["tick"])]
                        for r in rows
                    ),
                    "browser displayed count or signal mismatch",
                )
                check(
                    all(
                        r["state"] == "Running" or r["tick"] == 600 and r["state"] == "Paused"
                        for r in rows
                    ),
                    "false stale/paused during active browser run",
                )
                check(not snap["errors"] and not browser.errors, "browser runtime errors")
                # All state faults remain hard FAIL, even at tick zero. Only explicit bounded
                # initialization is allowed there; never exclude or filter Stale/Error rows.
                state_faults = [
                    r
                    for r in snap["states"]
                    if r["run"] == owner["run_id"]
                    and (
                        r["state"] in ("Stale", "Error", "Disconnected")
                        or r["state"] == "Resynchronizing"
                        and r["tick"] != 0
                        or r["state"] == "Running"
                        and r["tick"] == 0
                    )
                ]
                startup_ms = owner["timed_start_ms"] - owner["startup_tick0_ms"]
                startup_ok = 0 <= startup_ms <= STARTUP_TIMEOUT_S * 1000
                write(
                    bdir / "startup-diagnostics.json",
                    {
                        "tick0_sent_ms": owner["startup_tick0_ms"],
                        "tick1_sent_ms": owner["timed_start_ms"],
                        "startup_to_first_snapshot_ms": startup_ms,
                        "first_step_ms": report["steps_ms"][0],
                        "startup_budget_ms": STARTUP_TIMEOUT_S * 1000,
                        "startup_gate": startup_ok,
                        "state_faults": state_faults,
                        "states": snap["states"],
                    },
                )
                # Compute and persist performance metrics even if a state gate fails.
                state_ok = not state_faults and startup_ok
                receipts = snap["receipts"]
                received_ticks = [r["tick"] for r in receipts]
                check(
                    received_ticks == sorted(set(received_ticks))
                    and all(1 <= t <= 600 for t in received_ticks),
                    "browser receipt tick order",
                )
                check(
                    all(
                        r["session"] == owner["session_id"] and r["run"] == owner["run_id"]
                        for r in receipts
                    ),
                    "browser receipt identity",
                )
                check(set(ticks) <= set(received_ticks), "draw without validated receipt")
                hidden = hidden_overlaps(
                    snap["visibility"], owner["timed_start_ms"], owner["timed_end_ms"]
                )
                diagnostics = {
                    "received": len(received_ticks),
                    "drawn": len(ticks),
                    "missing_before_validated_receipt": sorted(
                        set(range(1, 601)) - set(received_ticks)
                    ),
                    "received_not_drawn": sorted(set(received_ticks) - set(ticks)),
                    "max_raf_interval_ms": max(intervals, default=None),
                    "interruptions": snap["interruptions"],
                    "visibility": snap["visibility"],
                    "hidden_overlaps": hidden,
                    "owner_window_ms": [owner["timed_start_ms"], owner["timed_end_ms"]],
                    "cdp_operations_during_timed_run": 0,
                }
                write(bdir / "delivery-diagnostics.json", diagnostics)

                def p95(values):
                    return percentile(values, 0.95) if values else None

                metrics = {
                    "load": n,
                    "attempt": attempt,
                    "ticks": 600,
                    "received_drawn": len(rows),
                    "drop_pct": 100 * (600 - len(rows)) / 600,
                    "p95_browser_receipt_ms": p95([r["receipt_ms"] for r in receipts]),
                    "p95_drawn_receipt_ms": p95([r["receipt_ms"] for r in rows]),
                    "p95_browser_draw_ms": p95([r["draw_ms"] for r in rows]),
                    "browser_fps_median": 1000 / statistics.median(intervals)
                    if intervals and min(intervals) > 0
                    else None,
                    "browser_p95_frame_ms": p95(intervals),
                    "godot": report["metrics"],
                    "map_run_mismatch": 0,
                    "signal_mismatch": 0,
                    "browser_viewport": await browser.js(
                        "({width:innerWidth,height:innerHeight,dpr:devicePixelRatio})"
                    ),
                    "validated_receipts": len(received_ticks),
                    "max_raf_interval_ms": max(intervals, default=None),
                    "startup_to_first_snapshot_ms": startup_ms,
                    "first_step_ms": report["steps_ms"][0],
                    "startup_gate": startup_ok,
                    "state_faults": state_faults,
                }

                def le(key, limit):
                    return metrics[key] is not None and metrics[key] <= limit

                receipt_gates = {
                    "startup_and_state": state_ok,
                    "terminal_receipt": 600 in received_ticks,
                    "receipt_drop": len(received_ticks) >= 570,
                    "receipt_p95": le("p95_browser_receipt_ms", 250),
                }
                draw_gates = {
                    "terminal_draw": 600 in ticks,
                    "drop": metrics["drop_pct"] <= 5,
                    "drawn_receipt_p95": le("p95_drawn_receipt_ms", 250),
                    "draw_p95": le("p95_browser_draw_ms", 250),
                    "fps": metrics["browser_fps_median"] is not None
                    and metrics["browser_fps_median"] >= 30,
                    "frame_p95": le("browser_p95_frame_ms", 50),
                    "interval_evidence": len(intervals) >= 600 and min(intervals, default=0) > 0,
                }
                status = classify(receipt_gates, draw_gates, hidden)
                metrics.update(status=status, receipt_gates=receipt_gates, draw_gates=draw_gates)
                write(bdir / "benchmark.json", metrics)
                print(json.dumps(metrics, ensure_ascii=False), flush=True)
                attempts.append(
                    {
                        "load": n,
                        "attempt": attempt,
                        "status": status,
                        "path": bdir.name,
                        "hidden_overlaps": hidden,
                    }
                )
                write(out / "attempts.json", attempts)
                if status == "PASS":
                    await browser.screenshot(bdir / "post-run.png")
                # Clean shutdown mandatory for every attempt including INVALID; no retry on shutdown error.
                await browser.stop()
                browser = None
                all_paths.extend(
                    [
                        f"{bdir.name}/{f}"
                        for f in (
                            "benchmark.json",
                            "browser-trace.json",
                            "browser_shutdown.json",
                            "delivery-diagnostics.json",
                            "startup-diagnostics.json",
                            "process-resources.json",
                            "environment-preflight.json",
                            "browser-launch.json",
                        )
                    ]
                )
                all_paths.extend(
                    [
                        f"{runpath.name}/{f}"
                        for f in ("server.json", "signal-trace.json", "observer-identity.json")
                    ]
                )
                if status == "PASS":
                    all_paths.append(f"{bdir.name}/post-run.png")
                    results.append(metrics)
                    break
                if retry_allowed(status, attempt):
                    print(
                        f"[INVALID] verified hidden interval; fresh isolated browser and full {n} / 600 ticks retry",
                        flush=True,
                    )
                    continue
                if status == "INVALID":
                    raise RuntimeError(
                        "ENVIRONMENT_INVALID: hidden during all allowed attempts; no PASS"
                    )
                raise AssertionError(
                    "C4-B end-to-end performance gate: "
                    + str([k for k, v in {**receipt_gates, **draw_gates}.items() if not v])
                )
        await asyncio.to_thread(backend.stop)
        write(
            out / "live_report.json",
            {
                "status": "PASS",
                "benchmarks": results,
                "attempts": attempts,
                "scope": "actual C3-E2 synthetic 200/500/1000, simultaneous Godot and isolated Chromium App Mode; all 600 ticks per accepted attempt; no CDP during measurement; invalid attempts retained",
                "evidence_files": evidence_files(out, [*all_paths, "attempts.json"]),
            },
        )
    finally:
        try:
            if browser:
                await browser.stop()
        finally:
            try:
                await asyncio.to_thread(backend.stop)
            finally:
                temp.cleanup()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--auto-ui", "--manual", dest="manual", action="store_true")
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    out = a.output.resolve()
    check(not out.is_relative_to(ROOT), "evidence outside repository")
    check((DIST / "index.html").is_file(), "production build missing")
    try:
        asyncio.run(manual(out) if a.manual else benchmark(out))
        return 0
    except Exception as e:
        traceback.print_exc()
        out.mkdir(parents=True, exist_ok=True)
        write(out / "failure.json", {"status": "FAIL", "error": repr(e)})
        return 1


if __name__ == "__main__":
    sys.exit(main())
