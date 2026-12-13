"""D2 Fix01: native owned child + fault injection for bounded file handoff."""

import errno, json, os, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from reflux_process import (
    Owned,
    handoff_io,
    publish_attestation,
    read_attestation,
    validate_interpreter,
)


class ProcessHandoffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve()

    def tearDown(self):
        self.tmp.cleanup()

    def deadline(self, seconds=3):
        return time.monotonic() + seconds

    def test_read_after_appearance_permission_retry(self):
        p = self.home / "console.log.job.json"
        p.write_text('{"pid":42}')
        original = Path.read_text
        calls = []
        stats = {}

        def read(path, *a, **kw):
            if path == p and len(calls) < 3:
                calls.append(path)
                raise PermissionError(errno.EACCES, "sharing hold")
            return original(path, *a, **kw)

        with patch.object(Path, "read_text", read):
            row = read_attestation(p, self.deadline(), lambda: None, stats)
        self.assertEqual(row, {"pid": 42})
        self.assertEqual(stats["attestation read"], 3)

    def test_missing_marker_then_readable(self):
        p = self.home / "later.json"
        timer = threading.Timer(0.12, lambda: p.write_text('{"pid":1}'))
        timer.start()
        try:
            self.assertEqual(read_attestation(p, self.deadline(), lambda: None), {"pid": 1})
        finally:
            timer.join()

    def test_permanent_permission_fails_with_original_cause(self):
        def bad():
            raise PermissionError(errno.EACCES, "permanent")

        with self.assertRaisesRegex(RuntimeError, "attestation read timed out") as err:
            handoff_io(bad, self.deadline(0.12), "attestation read")
        self.assertIsInstance(err.exception.__cause__, PermissionError)

    def test_other_io_error_is_not_retried(self):
        calls = []

        def bad():
            calls.append(1)
            raise OSError(errno.ENOSPC, "disk full")

        with self.assertRaises(OSError):
            handoff_io(bad, self.deadline(), "publish")
        self.assertEqual(calls, [1])

    def test_invalid_json_and_nonobject_fail_without_retry(self):
        p = self.home / "bad.json"
        p.write_text("{")
        stats = {}
        with self.assertRaises(json.JSONDecodeError):
            read_attestation(p, self.deadline(), lambda: None, stats)
        p.write_text("[]")
        with self.assertRaisesRegex(RuntimeError, "invalid interpreter attestation object"):
            read_attestation(p, self.deadline(), lambda: None, stats)
        self.assertFalse(stats)

    def test_dead_child_interrupts_missing_marker_wait(self):
        calls = []

        def alive():
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("child exited")

        with self.assertRaisesRegex(RuntimeError, "child exited"):
            read_attestation(self.home / "missing", self.deadline(), alive)

    def test_atomic_publish_retries_open_and_rename(self):
        p = self.home / "attestation.json"
        p.write_text('{"old":true}')
        tmp = p.with_name(p.name + ".new.tmp")
        original_open = Path.open
        original_replace = Path.replace
        counts = {"open": 0, "replace": 0}
        stats = {}

        def op(path, *a, **kw):
            if path == tmp and counts["open"] < 2:
                counts["open"] += 1
                raise PermissionError(errno.EACCES, "open hold")
            return original_open(path, *a, **kw)

        def replace(path, target):
            if path == tmp and counts["replace"] < 2:
                counts["replace"] += 1
                self.assertEqual(json.loads(p.read_text()), {"old": True})
                raise PermissionError(errno.EACCES, "rename hold")
            return original_replace(path, target)

        with patch.object(Path, "open", op), patch.object(Path, "replace", replace):
            publish_attestation(
                p, {"pid": 7}, self.deadline(), suffix=".new.tmp", retry_stats=stats
            )
        self.assertEqual(json.loads(p.read_text()), {"pid": 7})
        self.assertFalse(tmp.exists())
        self.assertEqual(list(stats.values()), [2, 2])

    def test_owned_real_child_with_read_and_parent_replace_faults(self):
        # Long nested session path as in the failed Windows test.
        folder = (
            self.home
            / "state"
            / "stages"
            / "live"
            / "20261202T140525689249Z"
            / "live-private"
            / "backend-1"
        )
        folder.mkdir(parents=True)
        log = folder / "console.log"
        marker = folder / "console.log.job.json"
        target = folder / "ran"
        script = folder / "target.py"
        script.write_text(
            'from pathlib import Path\nimport sys\nPath(sys.argv[1]).touch()\nassert sys.stdin.readline().strip()=="stop"\n'
        )
        original_read = Path.read_text
        original_replace = Path.replace
        counts = {"read": 0, "replace": 0}

        def read(path, *a, **kw):
            if path == marker and path.is_file() and counts["read"] < 4:
                counts["read"] += 1
                self.assertFalse(target.exists())
                raise PermissionError(errno.EACCES, "injected read sharing")
            return original_read(path, *a, **kw)

        def replace(path, dest):
            if path.name.endswith(".parent.tmp") and counts["replace"] < 3:
                counts["replace"] += 1
                self.assertFalse(target.exists())
                raise PermissionError(errno.EACCES, "injected rename sharing")
            return original_replace(path, dest)

        with patch.object(Path, "read_text", read), patch.object(Path, "replace", replace):
            owned = Owned(sys.executable, script, [target], log)
        try:
            end = self.deadline()
            while not target.exists() and time.monotonic() < end:
                time.sleep(0.025)
            self.assertTrue(target.exists())
            self.assertEqual(counts, {"read": 4, "replace": 3})
            self.assertEqual(owned.attestation["pid"], owned.proc.pid)
            if os.name == "nt":
                self.assertTrue(owned.job_verified)
                self.assertGreaterEqual(owned.job.count(), 1)
        finally:
            row = owned.stop(timeout=5)
        self.assertTrue(row["clean"])
        self.assertFalse(row["forced"])
        self.assertIn(row["job_active_before_cleanup"], (None, 0))

    def test_owned_bad_attestation_never_grants_run(self):
        log = self.home / "console.log"
        target = self.home / "ran"
        script = self.home / "target.py"
        script.write_text("from pathlib import Path\nPath(" + repr(str(target)) + ").touch()\n")
        # Inject a validated JSON object with a wrong PID after the actual child writes it.
        from reflux_process import read_attestation as real

        def bad(*a, **kw):
            return {**real(*a, **kw), "pid": -1}

        with patch("reflux_process.read_attestation", bad):
            with self.assertRaisesRegex(RuntimeError, "actual interpreter PID differs"):
                Owned(sys.executable, script, [], log)
        self.assertFalse(target.exists())

    def test_owned_repeated_launch_and_shutdown(self):
        script = self.home / "target.py"
        script.write_text('import sys\nassert sys.stdin.readline().strip()=="stop"\n')
        for i in range(5):
            folder = self.home / f"backend-{i}"
            folder.mkdir()
            o = Owned(sys.executable, script, [], folder / "console.log")
            self.assertEqual(o.proc.pid, o.attestation["pid"])
            row = o.stop(timeout=5)
            self.assertTrue(row["clean"])
            if os.name == "nt":
                self.assertTrue(row["job_verified"])
                self.assertEqual(row["job_active_before_cleanup"], 0)

    @unittest.skipUnless(os.name == "nt", "native Win32 file-sharing test")
    def test_native_windows_exclusive_file_lock_then_release(self):
        import ctypes
        from ctypes import wintypes as w

        p = self.home / "locked.json"
        p.write_text('{"pid":42}')
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.argtypes = [
            w.LPCWSTR,
            w.DWORD,
            w.DWORD,
            ctypes.c_void_p,
            w.DWORD,
            w.DWORD,
            w.HANDLE,
        ]
        k.CreateFileW.restype = w.HANDLE
        k.CloseHandle.argtypes = [w.HANDLE]
        k.CloseHandle.restype = w.BOOL
        handle = k.CreateFileW(str(p), 0x80000000, 0, None, 3, 0x80, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        self.assertTrue(handle)
        released = threading.Event()

        def release():
            k.CloseHandle(handle)
            released.set()

        timer = threading.Timer(0.35, release)
        timer.start()
        stats = {}
        try:
            row = read_attestation(p, self.deadline(5), lambda: None, stats)
            self.assertEqual(row, {"pid": 42})
            self.assertGreater(stats.get("attestation read", 0), 0)
        finally:
            timer.join()
            self.assertTrue(released.is_set())
        # Native Windows also denies replacement of a destination held without
        # FILE_SHARE_DELETE; the exact same atomic publication must recover.
        handle = k.CreateFileW(str(p), 0x80000000, 0, None, 3, 0x80, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        self.assertTrue(handle)
        released.clear()
        timer = threading.Timer(0.35, release)
        timer.start()
        stats = {}
        try:
            publish_attestation(
                p, {"pid": 43}, self.deadline(5), suffix=".native.tmp", retry_stats=stats
            )
            self.assertGreater(stats.get("attestation atomic publish", 0), 0)
            self.assertEqual(json.loads(p.read_text()), {"pid": 43})
        finally:
            timer.join()
            self.assertTrue(released.is_set())


if __name__ == "__main__":
    unittest.main()
