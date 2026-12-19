"""Immutable, content-verified static resource cache for fast map switching (OC-06D / OC-06D.Fix01).

Safety guarantees:
* Only immutable artifacts (parsed XML nets, class graphs, route policies, coordination graphs,
  extracted lane shapes, and read-only OptimizerTopology indices) are cached.
* Mutable runtime objects (TraCI connections, optimizer state, UAV positions, sensor buffers,
  command buses, event managers, live DeviceRecord mutations) are NEVER shared across runs.
* Integrity checks are never bypassed: SHA-256 memoization uses
  `(resolved_path, size, mtime_ns, head_tail_digest)`. Note that this is a fast change detector
  for verified immutable resources, NOT cryptographic proof against arbitrary interior tampering
  that preserves size, mtime, head, and tail; pass `verify_fresh=True` at trust boundaries when
  full cryptographic verification is required.
* Bounded by both `max_entries` and `max_bytes` (approximate retained byte budget).
"""

from __future__ import annotations

from collections import OrderedDict
import ctypes
from ctypes import wintypes
import hashlib
from pathlib import Path
import sys
import threading
from typing import Any, Callable


def _sample_head_tail(path: Path, size: int, window: int = 4096) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        head = f.read(window)
        h.update(head)
        if size > window:
            f.seek(max(0, size - window))
            h.update(f.read(window))
    return h.hexdigest()[:16]


def estimate_object_bytes(obj: Any, *, _depth: int = 0, _seen: set[int] | None = None) -> int:
    """Fast bounded approximation of retained Python object size (no full graph walk)."""
    if _seen is None:
        _seen = set()
    oid = id(obj)
    if oid in _seen or _depth > 3:
        return 0
    _seen.add(oid)
    total = sys.getsizeof(obj)
    if isinstance(obj, (bytes, bytearray, str)):
        return total
    if isinstance(obj, dict):
        # Sample up to 64 entries and scale linearly for speed
        items = list(obj.items())
        n = len(items)
        if n == 0:
            return total
        sample = items[:64]
        sub = sum(estimate_object_bytes(k, _depth=_depth + 1, _seen=_seen) + estimate_object_bytes(v, _depth=_depth + 1, _seen=_seen) for k, v in sample)
        return total + int(sub * (n / len(sample)))
    if isinstance(obj, (list, tuple, set, frozenset)):
        n = len(obj)
        if n == 0:
            return total
        sample = list(obj)[:64]
        sub = sum(estimate_object_bytes(v, _depth=_depth + 1, _seen=_seen) for v in sample)
        return total + int(sub * (n / len(sample)))
    if hasattr(obj, "__dict__"):
        total += estimate_object_bytes(vars(obj), _depth=_depth + 1, _seen=_seen)
    return total


def process_memory_info() -> dict[str, int | float | None]:
    """Read current process RSS (working set) and private bytes without external psutil."""
    if sys.platform == "win32":
        class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS_EX()
        counters.cb = ctypes.sizeof(counters)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        proc = k32.GetCurrentProcess()
        fn = ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        if fn(proc, ctypes.byref(counters), counters.cb):
            return {
                "rss_bytes": int(counters.WorkingSetSize),
                "rss_mb": round(counters.WorkingSetSize / (1024 * 1024), 2),
                "private_bytes": int(counters.PrivateUsage),
                "private_mb": round(counters.PrivateUsage / (1024 * 1024), 2),
                "peak_rss_mb": round(counters.PeakWorkingSetSize / (1024 * 1024), 2),
            }
    return {"rss_bytes": None, "rss_mb": None, "private_bytes": None, "private_mb": None, "peak_rss_mb": None}


class ImmutableStaticCache:
    """Thread-safe LRU cache bounded by entry count and approximate byte budget."""

    def __init__(self, *, max_entries: int = 32, max_bytes: int = 256 * 1024 * 1024) -> None:
        self._lock = threading.RLock()
        self._max_entries = max(4, int(max_entries))
        self._max_bytes = max(1024 * 1024, int(max_bytes))
        self._sha_cache: dict[tuple[str, int, int, str], str] = {}
        self._artifacts: OrderedDict[tuple[Any, ...], tuple[Any, int]] = OrderedDict()
        self._estimated_bytes = 0
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.sha_hits = 0
        self.sha_misses = 0

    def file_sha256(self, path: Path | str, *, verify_fresh: bool = False) -> str:
        p = Path(path).resolve()
        st = p.stat()
        ht = _sample_head_tail(p, st.st_size)
        key = (str(p), st.st_size, st.st_mtime_ns, ht)
        if not verify_fresh:
            with self._lock:
                cached = self._sha_cache.get(key)
                if cached is not None:
                    self.sha_hits += 1
                    return cached
        with self._lock:
            self.sha_misses += 1
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        digest = h.hexdigest()
        with self._lock:
            for k in [x for x in self._sha_cache if x[0] == key[0] and x != key]:
                self._sha_cache.pop(k, None)
            self._sha_cache[key] = digest
            while len(self._sha_cache) > 512:
                self._sha_cache.pop(next(iter(self._sha_cache)), None)
        return digest

    def _evict_locked(self) -> None:
        evicted_any = False
        while self._artifacts and (
            len(self._artifacts) > self._max_entries or self._estimated_bytes > self._max_bytes
        ):
            _, (_, sz) = self._artifacts.popitem(last=False)
            self._estimated_bytes = max(0, self._estimated_bytes - sz)
            self.evictions += 1
            evicted_any = True
        if evicted_any:
            import gc
            gc.collect()

    def get_or_build(self, key: tuple[Any, ...], builder: Callable[[], Any]) -> Any:
        with self._lock:
            entry = self._artifacts.get(key)
            if entry is not None:
                self.hits += 1
                self._artifacts.move_to_end(key)
                return entry[0]
            self.misses += 1
        value = builder()
        sz = estimate_object_bytes(value)
        with self._lock:
            old = self._artifacts.pop(key, None)
            if old is not None:
                self._estimated_bytes = max(0, self._estimated_bytes - old[1])
            self._artifacts[key] = (value, sz)
            self._estimated_bytes += sz
            self._artifacts.move_to_end(key)
            self._evict_locked()
        return value

    def invalidate_map(self, map_revision: str | None = None, *, path_prefix: str | None = None) -> int:
        with self._lock:
            if map_revision is None and path_prefix is None:
                n = len(self._artifacts)
                self._artifacts.clear()
                self._sha_cache.clear()
                self._estimated_bytes = 0
                return n
            removed = 0
            if map_revision is not None:
                keys = [k for k in self._artifacts if any(map_revision in str(part) for part in k)]
                for k in keys:
                    _, sz = self._artifacts.pop(k)
                    self._estimated_bytes = max(0, self._estimated_bytes - sz)
                    removed += 1
                sha_keys = [k for k in self._sha_cache if map_revision in k[0]]
                for k in sha_keys:
                    self._sha_cache.pop(k, None)
            if path_prefix is not None:
                pref = str(Path(path_prefix).resolve())
                sha_keys = [k for k in self._sha_cache if k[0].startswith(pref)]
                for k in sha_keys:
                    self._sha_cache.pop(k, None)
            return removed

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "entries": len(self._artifacts),
                "max_entries": self._max_entries,
                "estimated_bytes": self._estimated_bytes,
                "estimated_mb": round(self._estimated_bytes / (1024 * 1024), 2),
                "max_bytes": self._max_bytes,
                "max_mb": round(self._max_bytes / (1024 * 1024), 2),
                "evictions": self.evictions,
                "sha_entries": len(self._sha_cache),
                "hits": self.hits,
                "misses": self.misses,
                "sha_hits": self.sha_hits,
                "sha_misses": self.sha_misses,
                "sha_trust_note": "memoized by (path, size, mtime_ns, head_tail_16); pass verify_fresh=True for full cryptographic re-hash",
            }


STATIC_CACHE = ImmutableStaticCache(max_entries=36, max_bytes=1024 * 1024 * 1024)
