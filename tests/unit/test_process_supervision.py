import contextlib, hashlib, json, os, socket, sqlite3, subprocess, sys, tempfile, threading, unittest, zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import reflux as r
from reflux_process import Owned, ManagedGuiControl, validate_interpreter, interpreter_launch


class C5Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults(self):
        self.assertEqual(r.config(self.home)[0]["observer_port"], 8766)

    def test_bad_config(self):
        for value in (
            {"bad": 1},
            {"observer_port": True},
            {"observer_port": 8767},
            {"center_port": 0},
            {"browser_size": "1x2"},
            {"godot": 42},
        ):
            r.write(self.home / "config.json", value)
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                r.config(self.home)

    def test_external(self):
        with self.assertRaises(RuntimeError):
            r.external(r.ROOT / "data")
        self.assertEqual(r.external(self.home), self.home.resolve())

    def test_occupied_port(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            with self.assertRaises(OSError):
                r.port_free(s.getsockname()[1])

    def test_control_roundtrip(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port = s.getsockname()[1]
            r.write(self.home / "active/control.json", {"port": port, "token": "abc"})

            def server():
                with s.accept()[0] as conn:
                    data = r.recv_line(conn)
                    r.send_line(
                        conn,
                        {
                            "ok": data == {"token": "abc", "action": "status"},
                            "data": {"status": "RUNNING"},
                        },
                    )

            t = threading.Thread(target=server)
            t.start()
            self.assertEqual(r.request(self.home, "status"), {"status": "RUNNING"})
            t.join(5)

    def test_invalid_control_message(self):
        a, b = socket.socketpair()
        with a, b:
            a.sendall(b"bad\n")
            with self.assertRaises(ValueError):
                r.recv_line(b)

    def test_missing_control(self):
        with self.assertRaises(RuntimeError):
            r.request(self.home, "status")

    def test_backup_roundtrip(self):
        source = self.home / "data/registry.sqlite3"
        source.parent.mkdir()
        with contextlib.closing(sqlite3.connect(source)) as db:
            db.execute("create table t (a text)")
            db.execute("insert into t values ('ok')")
            db.commit()
        b = r.backup(self.home)
        dest = Path(b["backup"])
        self.assertEqual(r.digest(dest), b["sha256"])
        with contextlib.closing(sqlite3.connect(dest)) as db:
            self.assertEqual(db.execute("select a from t").fetchall(), [("ok",)])
        with self.assertRaises(RuntimeError):
            r.backup(self.home, dest)

    def test_missing_backup_source(self):
        with self.assertRaises(RuntimeError):
            r.backup(self.home)

    def test_diagnostics(self):
        base = self.home / "runs/a"
        base.mkdir(parents=True)
        (base / "test.log").write_text("ws://127.0.0.1:99/" + "a" * 32)
        (base / "private.db").write_text("secret")
        (base / "profile").mkdir()
        (base / "profile/x.log").write_text("secret")
        (base / "control.json").write_text("secret")
        result = r.diagnose(self.home)
        with zipfile.ZipFile(result["file"]) as z:
            self.assertEqual(set(z.namelist()), {"runs/a/test.log", "checksums.json"})
            self.assertIn(b"[REDACTED]", z.read("runs/a/test.log"))
            self.assertEqual(
                json.loads(z.read("checksums.json"))["runs/a/test.log"],
                hashlib.sha256(z.read("runs/a/test.log")).hexdigest(),
            )

    def test_owned_clean(self):
        p = self.home / "child.py"
        p.write_text('import sys\nassert sys.stdin.readline().strip()=="stop"\n')
        o = Owned(sys.executable, p, [], self.home / "child.log")
        result = o.stop(timeout=5)
        self.assertTrue(result["clean"])

    def test_owned_forced(self):
        p = self.home / "child.py"
        p.write_text("import time\ntime.sleep(100)\n")
        o = Owned(sys.executable, p, [], self.home / "child.log")
        result = o.stop(timeout=0.3)
        self.assertTrue(result["forced"])
        self.assertFalse(result["clean"])

    def test_child_handshake(self):
        marker = self.home / "marker"
        p = self.home / "child.py"
        p.write_text("from pathlib import Path\nPath(" + repr(str(marker)) + ").touch()\n")
        res = subprocess.run(
            [sys.executable, str(r.SCRIPTS / "reflux_child.py"), str(p)],
            input=b"NO\n",
            capture_output=True,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse(marker.exists())

    def test_partial_start_rollback(self):
        sup = r.Supervisor(self.home, Path(sys.executable), self.home)
        created = []
        stopped = []

        def launch(name, auto_start=False):
            if name == "browser":
                raise RuntimeError("fault")
            created.append(name)
            return True

        with (
            patch.object(sup, "launch", side_effect=launch),
            patch.object(sup, "stop_one", side_effect=lambda n: stopped.append(n)),
        ):
            with self.assertRaises(RuntimeError):
                sup.start("start")
        self.assertEqual(created, ["backend"])
        self.assertEqual(stopped, ["backend"])

    def test_demo_local_start(self):
        sup = r.Supervisor(self.home, Path(sys.executable), self.home)
        with (
            patch.object(sup, "launch", return_value=True) as launch,
            patch.object(sup, "status", return_value={"status": "RUNNING"}),
        ):
            sup.start("demo")
        self.assertEqual(
            [x.args[0] for x in launch.call_args_list], ["backend", "browser", "simulator"]
        )
        self.assertTrue(all(x.kwargs["auto_start"] for x in launch.call_args_list))

    def test_shutdown_reports_failure(self):
        sup = r.Supervisor(self.home, Path(sys.executable), self.home)
        with patch.object(sup, "stop_one", side_effect=[{"clean": False}, None, {"clean": True}]):
            self.assertEqual(sup.shutdown()["status"], "FAIL")

    def test_managed_ready_only_after_owner(self):
        c = ManagedGuiControl(self.home / "session")
        calls = []
        self.assertFalse(c.poll(False, lambda: calls.append("ready")))
        self.assertFalse(calls)
        c.ready_path.write_text("ready")
        c.poll(False, lambda: calls.append("ready"))
        c.poll(False, lambda: calls.append("ready"))
        self.assertEqual(calls, ["ready"])

    def test_managed_stop_idempotent_and_no_late_ready(self):
        c = ManagedGuiControl(self.home / "session")
        calls = []
        c.ready_path.touch()
        self.assertTrue(c.poll(True, lambda: calls.append("ready")))
        self.assertFalse(c.poll(True, lambda: calls.append("ready")))
        self.assertTrue(c.stop_path.is_file())
        self.assertFalse(calls)

    def test_managed_reject_stale_session(self):
        c = ManagedGuiControl(self.home / "session")
        c.stop_path.touch()
        with self.assertRaises(FileExistsError):
            c.poll(True)
        with self.assertRaises(FileExistsError):
            ManagedGuiControl(c.directory)

    def test_managed_stop_scope(self):
        one = ManagedGuiControl(self.home / "one")
        two = ManagedGuiControl(self.home / "two")
        one.poll(True)
        self.assertTrue(one.stop_path.exists())
        self.assertFalse(two.stop_path.exists())

    def test_managed_real_child_cooperative_shutdown(self):
        c = ManagedGuiControl(self.home / "session")
        p = self.home / "gui.py"
        p.write_text(
            "import sys,time\nfrom pathlib import Path\nd=Path(sys.argv[1]); (d/'owner-ready').touch()\nwhile not (d/'stop-request').is_file(): time.sleep(.02)\n(d/'closed').touch()\n"
        )
        child = subprocess.Popen([sys.executable, str(p), str(c.directory)])
        try:
            end = __import__("time").monotonic() + 5
            while not c.ready_path.exists() and __import__("time").monotonic() < end:
                __import__("time").sleep(0.02)
            self.assertTrue(c.ready_path.exists())
            c.poll(True)
            self.assertEqual(child.wait(5), 0)
            self.assertTrue((c.directory / "closed").exists())
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(5)

    def test_reaped_failure_is_not_pass(self):
        sup = r.Supervisor(self.home, Path(sys.executable), self.home)
        sup.reaped_failures = [{"service": "simulator", "clean": False, "exit": 1}]
        result = sup.shutdown()
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(len(result["prior_failures"]), 1)

    def test_interpreter_attestation_mismatch(self):
        row = {
            "pid": 42,
            "executable": sys.executable,
            "prefix": sys.prefix,
            "version": list(sys.version_info[:3]),
        }
        validate_interpreter(row, 42, sys.executable, sys.prefix, sys.version_info[:3])
        for corrupt in (
            {"pid": 43},
            {"prefix": str(self.home)},
            {"version": [0, 0, 0]},
            {"executable": str(self.home / "bad.exe")},
        ):
            with self.subTest(corrupt=corrupt), self.assertRaises(RuntimeError):
                validate_interpreter(
                    {**row, **corrupt}, 42, sys.executable, sys.prefix, sys.version_info[:3]
                )

    def test_interpreter_never_runs_before_second_grant(self):
        marker = self.home / "attestation.json"
        target_marker = self.home / "target"
        p = self.home / "target.py"
        p.write_text("from pathlib import Path\nPath(" + repr(str(target_marker)) + ").touch()\n")
        child = subprocess.Popen(
            [sys.executable, str(r.SCRIPTS / "reflux_child.py"), str(p)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "REFLUX_CHILD_ATTESTATION": str(marker)},
        )
        try:
            child.stdin.write(b"GO\n")
            child.stdin.flush()
            import time

            end = time.monotonic() + 8
            while not marker.is_file() and time.monotonic() < end:
                time.sleep(0.025)
            self.assertTrue(marker.is_file())
            self.assertFalse(target_marker.exists())
            child.stdin.write(b"NO\n")
            child.stdin.flush()
            child.communicate(timeout=8)
            self.assertNotEqual(child.returncode, 0)
            self.assertFalse(target_marker.exists())
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=5)

    def test_owned_interpreter_identity(self):
        p = self.home / "child.py"
        p.write_text('import sys\nassert sys.stdin.readline().strip()=="stop"\n')
        o = Owned(sys.executable, p, [], self.home / "child.log")
        try:
            self.assertEqual(o.attestation["pid"], o.proc.pid)
            self.assertEqual(Path(o.attestation["prefix"]).resolve(), Path(sys.prefix).resolve())
            if os.name == "nt":
                self.assertTrue(o.job_verified)
                self.assertGreaterEqual(o.job.count(), 1)
        finally:
            row = o.stop(timeout=5)
        self.assertTrue(row["clean"])

    def test_interpreter_launch_rejects_other_runtime(self):
        with self.assertRaises(RuntimeError):
            interpreter_launch(self.home / "different.exe")

    def test_owned_descendant_cooperative_shutdown(self):
        marker = self.home / "descendant.json"
        target = self.home / "parent.py"
        target.write_text(
            "import json,subprocess,sys\nfrom pathlib import Path\np=subprocess.Popen([sys._base_executable,'-c','import sys; sys.stdin.readline()'],stdin=subprocess.PIPE)\ntry:\n Path(sys.argv[1]).write_text(json.dumps({'pid':p.pid}))\n assert sys.stdin.readline().strip()=='stop'\n p.communicate(input=b'quit\\n',timeout=5)\n assert p.returncode==0\nfinally:\n if p.poll() is None: p.kill(); p.wait(5)\n"
        )
        o = Owned(sys.executable, target, [marker], self.home / "parent.log")
        try:
            import time

            end = time.monotonic() + 8
            while not marker.is_file() and time.monotonic() < end:
                time.sleep(0.025)
            self.assertTrue(marker.is_file())
            if os.name == "nt":
                self.assertGreaterEqual(o.job.count(), 2)
        finally:
            row = o.stop(timeout=10)
        self.assertTrue(row["clean"])
