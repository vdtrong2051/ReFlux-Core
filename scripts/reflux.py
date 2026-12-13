"""ReFlux C5 developer CLI. Runtime state is external to Git; only local loopback."""

import argparse, contextlib, hashlib, json, os, re, secrets, shutil, socket, sqlite3, subprocess, sys, time, zipfile
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
from reflux_process import Owned

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FRONT = ROOT / "apps/command-center/frontend"
LOCK = ROOT / "locks/gd0-b"
DEFAULTS = {
    "observer_port": 8766,
    "center_port": 8767,
    "simulator_size": "1280x720",
    "browser_size": "1150x680",
    "godot": None,
    "sumo_home": None,
    "browser": None,
}
HTTP = build_opener(ProxyHandler({}))


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def stamp():
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + secrets.token_hex(4)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + secrets.token_hex(4) + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def home_path():
    return Path(
        os.environ.get("REFLUX_HOME")
        or (
            Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local/share")))
            / "ReFlux"
            / hashlib.sha256(str(ROOT).lower().encode()).hexdigest()[:12]
        )
    ).resolve()


def external(path):
    path = Path(path).resolve()
    require(not path.is_relative_to(ROOT), "runtime data must be outside repository")
    return path


def config(home):
    path = home / "config.json"
    raw = read(path) if path.exists() else {}
    require(isinstance(raw, dict) and set(raw) <= set(DEFAULTS), "unknown configuration key")
    c = {**DEFAULTS, **raw}
    for k in ("observer_port", "center_port"):
        require(type(c[k]) is int and 1024 <= c[k] <= 65535, "invalid " + k)
    require(c["observer_port"] != c["center_port"], "ports must differ")
    for k in ("simulator_size", "browser_size"):
        require(
            isinstance(c[k], str) and re.fullmatch(r"[0-9]{3,4}x[0-9]{3,4}", c[k]), "invalid " + k
        )
        w, h = map(int, c[k].split("x"))
        require(640 <= w <= 3840 and 480 <= h <= 2160, "invalid dimensions " + k)
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    for k, e in [
        ("godot", "REFLUX_GODOT_CONSOLE"),
        ("sumo_home", "SUMO_HOME"),
        ("browser", "REFLUX_BROWSER"),
    ]:
        require(c[k] is None or isinstance(c[k], str), "invalid " + k)
        if c[k] is not None:
            env[e] = str(Path(c[k]).expanduser().resolve())
    return c, env


def runtime_python(home):
    return home / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def command(args, env=None, timeout=180):
    return subprocess.check_output(
        [str(x) for x in args],
        cwd=ROOT,
        env=env,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    ).strip()


def run(args, env=None, timeout=1800, log=None):
    print("[RUN]", Path(str(args[0])).name, " ".join(str(x) for x in args[1:]), flush=True)
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("w", encoding="utf-8") as f:
            subprocess.run(
                [str(x) for x in args],
                cwd=ROOT,
                env=env,
                stdout=f,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=timeout,
            )
    else:
        subprocess.run([str(x) for x in args], cwd=ROOT, env=env, check=True, timeout=timeout)


def check_locks():
    expected = read(LOCK / "CHECKSUMS.json")
    require(
        set(expected)
        == {"requirements.lock.txt", "package-lock.json", "tech_stack_lock.json", "package.json"},
        "unexpected B09 file inventory",
    )
    for name, h in expected.items():
        require(digest(LOCK / name) == h, "B09 bytes differ: " + name)
    return read(LOCK / "tech_stack_lock.json")


def npm_path():
    p = shutil.which("npm.cmd") or shutil.which("npm")
    require(p, "npm missing")
    return p


def doctor(home, py=None, installed=True):
    c, env = config(home)
    stack = check_locks()
    node = shutil.which("node")
    npm = npm_path()
    git = shutil.which("git")
    require(node and git, "Node/Git missing")
    require(command([sys.executable, "--version"]) == stack["python"], "Python differs from B09")
    require(
        command([node, "--version"]) == stack["node"]
        and command([npm, "--version"]) == stack["npm"],
        "Node/npm differs from B09",
    )
    godot = Path(env.get("REFLUX_GODOT_CONSOLE", ""))
    sumo = Path(env.get("SUMO_HOME", "")) / "bin" / ("sumo.exe" if os.name == "nt" else "sumo")
    require(
        godot.is_file()
        and command([godot, "--version"], env, 15).splitlines()[0] == stack["godot"],
        "Godot differs from B09 or path missing",
    )
    require(
        sumo.is_file()
        and command([sumo, "--version"], env, 15).splitlines()[0] == stack["sumo"].splitlines()[0],
        "SUMO differs from B09 or path missing",
    )
    require((sumo.parent.parent / "tools/traci/__init__.py").is_file(), "SUMO TraCI tools missing")
    py = Path(py or runtime_python(home))
    result = {
        "status": "PASS",
        "versions": {k: stack[k] for k in ("python", "node", "npm", "godot")},
        "sumo": stack["sumo"].splitlines()[0],
        "git": command([git, "--version"]),
        "ports": {k: c[k] for k in ("observer_port", "center_port")},
        "dependencies_checked": installed,
    }
    if installed:
        require(py.is_file(), "runtime missing; run setup")
        require(command([py, "--version"]) == stack["python"], "runtime Python differs")
        check = "import importlib.metadata as m,sys; from pathlib import Path; assert all(m.version(x.split('==')[0])==x.split('==')[1] for x in Path(sys.argv[1]).read_text().splitlines() if x.strip()); print('PASS')"
        require(
            command([py, "-c", check, LOCK / "requirements.lock.txt"], env) == "PASS",
            "Python dependency drift",
        )
        command([py, "-m", "pip", "check"], env)
        command([py, SCRIPTS / "check_c4b_frontend_lock.py", "--installed"], env)
        require((FRONT / "dist/index.html").is_file(), "frontend build missing; run setup")
        code = "import sys; sys.path.insert(0,sys.argv[1]); from verify_c4b_live import browser_exe; browser_exe()"
        command([py, "-c", code, SCRIPTS], env)
    return result


def setup(home):
    require(not (home / "active").exists(), "stop ReFlux before setup")
    doctor(home, installed=False)
    _, env = config(home)
    py = runtime_python(home)
    home.mkdir(parents=True, exist_ok=True)
    if not py.is_file():
        run([sys.executable, "-m", "venv", py.parent.parent], env)
    run([py, "-m", "pip", "install", "--no-deps", "-r", LOCK / "requirements.lock.txt"], env)
    run([py, "-m", "pip", "check"], env)
    run([py, SCRIPTS / "check_c4b_frontend_lock.py"], env)
    npm = npm_path()
    run([npm, "ci", "--prefix", FRONT], env)
    run([npm, "run", "--prefix", FRONT, "build"], env)
    return doctor(home)


def test(home, py, out):
    require(not (home / "active").exists(), "stop managed ReFlux before testing")
    doctor(home, py)
    _, env = config(home)
    out.mkdir(parents=True, exist_ok=False)
    run([py, SCRIPTS / "check_foundation.py"], env, log=out / "foundation.log")
    counts = {}
    for pattern, expected in [
        ("c2", None),
        ("c3a", None),
        ("c3b", None),
        ("c3c1", None),
        ("c3c2", None),
        ("c3d", None),
        ("c3e1", None),
        ("c3e2", None),
        ("c4a", 22),
        ("c4b", 24),
        ("c5", None),
    ]:
        log = out / (pattern + ".log")
        run(
            [
                py,
                "-m",
                "unittest",
                "discover",
                "-s",
                "tests/unit",
                "-p",
                f"test_{pattern}_*.py",
                "-v",
            ],
            env,
            log=log,
        )
        m = re.search(r"Ran (\d+) tests?", log.read_text(encoding="utf-8", errors="replace"))
        require(m and int(m[1]) > 0, "missing suite " + pattern)
        counts[pattern] = int(m[1])
        require(expected is None or counts[pattern] == expected, "regression count " + pattern)
    require(sum(v for k, v in counts.items() if k != "c5") == 264, "baseline Python count differs")
    for script in ("check_render_assets.py", "check_world_assets.py"):
        run([py, SCRIPTS / script], env, log=out / (script + ".log"))
    for name in ("test", "typecheck", "build"):
        run(
            [npm_path(), "run", "--prefix", FRONT, name],
            env,
            log=out / ("frontend-" + name + ".log"),
        )
    text = (out / "frontend-test.log").read_text(encoding="utf-8", errors="replace")
    require(
        re.search(r"^# tests 14$", text, re.M) and re.search(r"^# pass 14$", text, re.M),
        "frontend regression count differs",
    )
    r = {"status": "PASS", "python": counts, "frontend": 14, "total": sum(counts.values()) + 14}
    write(out / "static_report.json", r)
    return r


def port_free(port):
    with socket.socket() as s:
        if os.name == "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind(("127.0.0.1", port))


def get(port, path):
    with HTTP.open(f"http://127.0.0.1:{port}{path}", timeout=2) as r:
        return json.load(r)


def ready(port):
    try:
        return get(port, "/ready").get("database_schema") == 2
    except (OSError, ValueError):
        return False


def recv_line(conn, limit=65536):
    data = bytearray()
    while len(data) < limit:
        b = conn.recv(min(4096, limit - len(data)))
        require(b, "control connection closed")
        data.extend(b)
        if b"\n" in data:
            return json.loads(data.split(b"\n", 1)[0])
    raise RuntimeError("control message too large")


def send_line(conn, row):
    conn.sendall((json.dumps(row, ensure_ascii=True) + "\n").encode())


def request(home, action, timeout=320):
    require(
        (home / "active/control.json").is_file(),
        "supervisor is starting or stale reservation; inspect active/reservation.json and supervisor.log; do not delete while alive",
    )
    meta = read(home / "active/control.json")
    with socket.create_connection(("127.0.0.1", meta["port"]), timeout=3) as s:
        s.settimeout(timeout)
        send_line(s, {"token": meta["token"], "action": action})
        r = recv_line(s)
    require(r.get("ok"), r.get("error", "control failed"))
    return r["data"]


class Supervisor:
    def __init__(self, home, py, session):
        self.home, self.py, self.session = home, py, session
        self.c, self.env = config(home)
        self.services = {}
        self.history = []
        self.reaped_failures = []
        self.db = home / "data/registry.sqlite3"
        self.db.parent.mkdir(parents=True, exist_ok=True)
        self.stop_requested = False

    def log(self, kind, **kw):
        row = {"at": time.time(), "event": kind, **kw}
        self.history.append(row)
        with (self.session / "supervisor.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def launch(self, name, auto_start=False):
        if name in self.services:
            require(self.services[name].proc.poll() is None, name + " exited; stop/restart first")
            return False
        port, obs = self.c["center_port"], self.c["observer_port"]
        folder = self.session / (name + "-" + secrets.token_hex(4))
        folder.mkdir()
        marker = folder / "ready.json"
        if name == "backend":
            port_free(port)
            script = SCRIPTS / "run_command_center.py"
            args = [
                "--database",
                self.db,
                "--port",
                port,
                "--observer-port",
                obs,
                "--frontend",
                FRONT / "dist",
                "--stdin-shutdown",
            ]
        else:
            if name == "simulator":
                port_free(obs)
            script = SCRIPTS / "reflux_managed_gui.py"
            args = [
                name,
                "--output",
                folder / "runtime",
                "--ready",
                marker,
                "--port",
                port,
                "--observer-port",
                obs,
                "--size",
                self.c["browser_size" if name == "browser" else "simulator_size"],
            ]
        if name == "simulator" and auto_start:
            args.append("--auto-start")
        child_env = dict(self.env)
        child_env.pop("REFLUX_D1_ACCESS", None)
        child_env.pop("REFLUX_D2_POLICY", None)
        if name in ("backend", "simulator"):
            access = self.session / "d1-access.json"
            if not access.is_file():
                write(access, {"token": secrets.token_hex(32)})
            child_env["REFLUX_D1_ACCESS"] = str(access)
            # One immutable owner-approved snapshot per supervisor session. No
            # database sharing, no mutable policy reload from the command channel.
            policy = self.session / "d2-policy.json"
            decision = self.session / "d2-policy-decision.json"
            if not decision.exists():
                source = self.home / "d2-policy.json"
                if source.is_file():
                    require(source.stat().st_size <= 65536, "D2 policy exceeds bound")
                    sys.path.insert(0, str(ROOT))
                    from shared.contracts.control_v1 import validate_policy

                    write(policy, validate_policy(read(source)))
                write(
                    decision,
                    {
                        "enabled": policy.is_file(),
                        "sha256": digest(policy) if policy.is_file() else None,
                    },
                )
            if read(decision)["enabled"]:
                require(
                    policy.is_file() and digest(policy) == read(decision)["sha256"],
                    "D2 policy snapshot missing or modified",
                )
                child_env["REFLUX_D2_POLICY"] = str(policy)
        owned = Owned(self.py, script, args, folder / "console.log", child_env)
        self.services[name] = owned
        self.log("launch", service=name, pid=owned.proc.pid)
        try:
            deadline = time.monotonic() + (180 if name == "simulator" else 45)
            while time.monotonic() < deadline:
                require(
                    owned.proc.poll() is None,
                    name + " exited during startup; inspect " + str(folder / "console.log"),
                )
                if ready(port) if name == "backend" else marker.is_file():
                    self.log("ready", service=name)
                    return True
                time.sleep(0.15)
            raise RuntimeError(name + " readiness timeout")
        except BaseException:
            self.stop_one(name)
            raise

    def stop_one(self, name):
        owned = self.services.pop(name, None)
        if owned is None:
            return None
        row = owned.stop(timeout=45)
        self.log("shutdown", service=name, **row)
        return row

    def start(self, mode):
        sequence = {
            "center": ("backend", "browser"),
            "simulator": ("simulator",),
            "start": ("backend", "browser", "simulator"),
            "demo": ("backend", "browser", "simulator"),
        }[mode]
        created = []
        try:
            for name in sequence:
                if self.launch(name, auto_start=mode == "demo"):
                    created.append(name)
            return self.status()
        except BaseException:
            for name in reversed(created):
                self.stop_one(name)
            raise

    def status(self):
        rows = {
            n: {
                "pid": p.proc.pid,
                "interpreter_pid": p.attestation["pid"],
                "job_verified": p.job_verified,
                "alive": p.proc.poll() is None,
                "job_active": p.job.count(),
            }
            for n, p in self.services.items()
        }
        telemetry = None
        if rows.get("backend", {}).get("alive"):
            try:
                telemetry = get(self.c["center_port"], "/api/v1/status")
            except (OSError, ValueError):
                pass
        return {
            "status": "RUNNING" if rows else "IDLE",
            "session": str(self.session),
            "services": rows,
            "telemetry": telemetry,
            "prior_failures": self.reaped_failures,
        }

    def restart_center(self):
        require("backend" in self.services, "backend not running")
        r = self.stop_one("backend")
        require(r["clean"], "backend not clean")
        self.launch("backend")
        return self.status()

    def reap(self):
        for name, p in list(self.services.items()):
            if p.proc.poll() is not None:
                row = self.stop_one(name)
                self.log("unexpected_exit" if not row["clean"] else "window_closed", service=name)
                if not row["clean"]:
                    self.reaped_failures.append({"service": name, **row})
                if name == "browser" and "backend" in self.services:
                    backend = self.stop_one("backend")
                    if not backend["clean"]:
                        self.reaped_failures.append({"service": "backend", **backend})

    def shutdown(self):
        rows = {}
        for name in ("simulator", "browser", "backend"):
            try:
                row = self.stop_one(name)
                if row is not None:
                    rows[name] = row
            except Exception as e:
                rows[name] = {"clean": False, "error": str(e)}
        return {
            "status": "PASS"
            if not self.reaped_failures and all(r["clean"] for r in rows.values())
            else "FAIL",
            "services": rows,
            "prior_failures": self.reaped_failures,
        }


def serve(home, py, session, token, mode):
    active = home / "active"
    s = None
    sup = None
    try:
        sup = Supervisor(home, py, session)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(8)
            s.settimeout(0.3)
            write(
                active / "control.json",
                {"port": s.getsockname()[1], "token": token, "session": str(session)},
            )
            sup.start(mode)
            write(session / "startup.json", {"status": "PASS"})
            while True:
                sup.reap()
                try:
                    conn, _ = s.accept()
                except socket.timeout:
                    continue
                with conn:
                    conn.settimeout(3)
                    try:
                        req = recv_line(conn)
                        require(
                            isinstance(req, dict)
                            and secrets.compare_digest(str(req.get("token", "")), token),
                            "unauthorized control",
                        )
                        action = req.get("action")
                        if action == "stop":
                            result = sup.shutdown()
                            write(session / "shutdown.json", result)
                            send_line(conn, {"ok": True, "data": result})
                            break
                        if action == "status":
                            r = sup.status()
                        elif action in ("start", "center", "simulator", "demo"):
                            r = sup.start(action)
                        elif action == "restart-center":
                            r = sup.restart_center()
                        else:
                            raise RuntimeError("unknown control action")
                        send_line(conn, {"ok": True, "data": r})
                    except Exception as e:
                        with contextlib.suppress(OSError):
                            send_line(conn, {"ok": False, "error": str(e)})
    except BaseException as e:
        write(session / "startup.json", {"status": "FAIL", "error": str(e)})
        raise
    finally:
        if sup and sup.services:
            write(session / "shutdown.json", sup.shutdown())
        # Only our session owns this reservation. No deletion of user data.
        owner = active / "reservation.json"
        if owner.is_file() and read(owner).get("session") == str(session):
            shutil.rmtree(active)


def start(home, py, mode):
    require(os.name == "nt", "managed GUI runtime requires Windows")
    doctor(home, py)
    home.mkdir(parents=True, exist_ok=True)
    active = home / "active"
    if active.exists():
        return request(home, mode)
    c, env = config(home)
    session = home / "runs" / stamp()
    session.mkdir(parents=True)
    token = secrets.token_hex(32)
    # Atomic reservation prevents concurrent supervisors. If startup dies before cleanup,
    # keep reservation for explicit recovery rather than guessing an external PID.
    active.mkdir()
    write(active / "reservation.json", {"session": str(session)})
    try:
        with (session / "supervisor.log").open("wb") as f:
            proc = subprocess.Popen(
                [
                    str(py),
                    str(__file__),
                    "--home",
                    str(home),
                    "--runtime-python",
                    str(py),
                    "_serve",
                    "--session",
                    str(session),
                    "--token",
                    token,
                    "--mode",
                    mode,
                ],
                stdin=subprocess.DEVNULL,
                stdout=f,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
    except BaseException:
        shutil.rmtree(active)
        raise
    deadline = time.monotonic() + 310
    while time.monotonic() < deadline:
        p = session / "startup.json"
        if p.is_file():
            r = read(p)
            require(r["status"] == "PASS", r.get("error", "startup failed"))
            return request(home, "status")
        require(
            proc.poll() is None, "supervisor exited; inspect " + str(session / "supervisor.log")
        )
        time.sleep(0.25)
    raise RuntimeError("supervisor startup timeout; inspect " + str(session))


def backup(home, target=None):
    src = home / "data/registry.sqlite3"
    require(src.is_file(), "registry not created")
    target = external(target or home / "backups" / (stamp() + ".sqlite3"))
    target.parent.mkdir(parents=True, exist_ok=True)
    require(not target.exists() and target != src.resolve(), "backup target exists or is source")
    # Exclusive creation; no overwrite, backup API captures WAL-consistent data.
    with target.open("xb"):
        pass
    try:
        with (
            contextlib.closing(
                sqlite3.connect(src.as_uri() + "?mode=ro", uri=True, timeout=5)
            ) as a,
            contextlib.closing(sqlite3.connect(target)) as b,
        ):
            a.backup(b)
            require(
                b.execute("PRAGMA quick_check").fetchone()[0] == "ok", "backup integrity failed"
            )
            require(
                b.execute("PRAGMA foreign_key_check").fetchall() == [],
                "backup foreign key check failed",
            )
        return {"status": "PASS", "backup": str(target), "sha256": digest(target)}
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def diagnose(home, target=None):
    target = external(target or home / "diagnostics" / (stamp() + ".zip"))
    target.parent.mkdir(parents=True, exist_ok=True)
    require(not target.exists(), "diagnostic target exists")
    # Deliberately no DB, profile, raw config, tokens, environment dump or user registry rows.
    runs = sorted((home / "runs").glob("*"), reverse=True)[:2]
    files = {}
    for d in runs:
        for p in d.rglob("*"):
            rel = p.relative_to(home)
            parts = rel.parts
            if (
                not p.is_file()
                or p.is_symlink()
                or any(x in parts for x in ("profile", "fixtures"))
                or p.suffix not in (".log", ".jsonl")
                or p.stat().st_size > 2_000_000
            ):
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            text = re.sub(
                r"(ws://127\.0\.0\.1:\d+/)(?:devtools/(?:browser|page)/)?[A-Za-z0-9_-]{20,}",
                r"\1[REDACTED]",
                text,
            )
            text = re.sub(r"(?i)(--token\s+)[0-9a-f]{64}", r"\1[REDACTED]", text)
            files[rel.as_posix()] = text.encode()
    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as z:
        for rel, b in files.items():
            z.writestr(rel, b)
        z.writestr(
            "checksums.json",
            json.dumps({k: hashlib.sha256(v).hexdigest() for k, v in files.items()}, indent=2),
        )
    return {
        "status": "PASS",
        "file": str(target),
        "files": len(files),
        "sha256": digest(target),
        "review_before_sharing": True,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--home", type=Path, default=home_path())
    p.add_argument("--runtime-python", type=Path, help=argparse.SUPPRESS)
    p.add_argument(
        "command",
        choices=(
            "doctor",
            "setup",
            "simulator",
            "center",
            "start",
            "stop",
            "status",
            "restart-center",
            "test",
            "benchmark",
            "demo",
            "diagnose",
            "backup",
            "_serve",
        ),
    )
    p.add_argument("--output", type=Path)
    p.add_argument("--session", type=Path, help=argparse.SUPPRESS)
    p.add_argument("--token", help=argparse.SUPPRESS)
    p.add_argument("--mode", help=argparse.SUPPRESS)
    a = p.parse_args()
    home = external(a.home)
    py = (a.runtime_python or runtime_python(home)).resolve()
    cmd = a.command
    try:
        if cmd == "_serve":
            serve(home, py, a.session, a.token, a.mode)
            return 0
        if cmd == "setup":
            r = setup(home)
        elif cmd == "doctor":
            r = doctor(home, py)
        elif cmd in ("start", "simulator", "center", "demo"):
            r = start(home, py, cmd)
        elif cmd in ("status", "stop", "restart-center"):
            if not (home / "active").exists():
                require(cmd != "restart-center", "no active session")
                r = {"status": "STOPPED"}
            else:
                r = request(home, cmd)
                if cmd == "stop":
                    until = time.monotonic() + 10
                    while (home / "active").exists() and time.monotonic() < until:
                        time.sleep(0.1)
                    require(not (home / "active").exists(), "supervisor reservation not released")
        elif cmd == "test":
            r = test(home, py, external(a.output or home / "tests" / stamp()))
        elif cmd == "benchmark":
            require(not (home / "active").exists(), "stop managed ReFlux before benchmark")
            doctor(home, py)
            _, env = config(home)
            out = external(a.output or home / "benchmarks" / stamp())
            out.parent.mkdir(parents=True, exist_ok=True)
            run([py, SCRIPTS / "verify_c4b_live.py", "--output", out], env, timeout=1800)
            r = read(out / "live_report.json")
            require(r["status"] == "PASS", "benchmark failed")
        elif cmd == "backup":
            r = backup(home, a.output)
        else:
            r = diagnose(home, a.output)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return int(r.get("status") == "FAIL")
    except Exception as e:
        print("[FAIL]", e, file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit("Retired entry point; use reflux.ps1 for S1")
