#!/usr/bin/env python3
"""ReFlux S1 local inventory and explicitly scoped safe-cache cleanup.

Read-only by default. NEVER deletes Git-tracked files, Evidence, environments,
node_modules, dist, scenario data, map data, or assets. No dependency inferred
from absence of text references may be automatically deleted.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

SAFE_CACHE_NAMES = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".vite"}
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", ".godot", "artifacts", "outputs"}
CANDIDATES = [
    "apps/command-center/frontend/src/main.tsx",
    "apps/command-center/frontend/src/d2_experiments.ts",
    "apps/command-center/frontend/src/map.tsx",
    "apps/command-center/frontend/src/operations.tsx",
    "apps/command-center/frontend/src/operator.ts",
    "apps/command-center/frontend/src/transport.ts",
    "apps/urban-simulator/frontend/src/viewer.ts",
]

def run(args: list[str], cwd: Path) -> bytes:
    return subprocess.check_output(args, cwd=str(cwd), stderr=subprocess.STDOUT)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def text_refs(repo: Path, tracked: list[str], candidates: list[str]):
    # String-reference heuristic only: false positives/negatives possible.
    needles = {p: (p, Path(p).stem, Path(p).name) for p in candidates}
    refs = {p: [] for p in candidates}
    exts = {".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".html", ".json", ".ps1", ".yml", ".yaml"}
    for i, rp in enumerate(tracked):
        q = repo / rp
        if q.suffix.lower() not in exts or q.stat().st_size > 3000000:
            continue
        try:
            content = q.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for cp, (full, stem, basename) in needles.items():
            if rp == cp:
                continue
            # Prefer exact reference to path or basename; stem is weak and retained as indicator.
            hits = []
            if full in content:
                hits.append("full_path")
            elif basename in content:
                hits.append("basename")
            elif ("/" + stem) in content or ("./" + stem) in content:
                hits.append("module_stem")
            if hits:
                refs[cp].append({"source": rp, "match": hits[0]})
        if i and i % 100 == 0:
            print(f"[REF] scanned {i}/{len(tracked)}", flush=True)
    return refs


def safe_cache_scan(repo: Path, tracked: set[str]):
    found = []
    for base, dirs, files in os.walk(repo, topdown=True):
        parent = Path(base)
        allowed = []
        for name in dirs:
            if name in SKIP_DIRS:
                continue
            p = parent / name
            if name in SAFE_CACHE_NAMES:
                rel = p.relative_to(repo).as_posix()
                tracked_subtree = any(x.startswith(rel + "/") or x == rel for x in tracked)
                if not tracked_subtree:
                    found.append(p)
                continue
            allowed.append(name)
        dirs[:] = allowed
    return found


def main() -> int:
    pa = argparse.ArgumentParser()
    pa.add_argument("--repo", required=True, help="Local checked-out ReFlux repo")
    pa.add_argument("--output", required=True, help="Destination directory outside repository")
    pa.add_argument("--clean-safe-caches", action="store_true", help="Only delete ignored Python/Vite caches; NEVER tracked files")
    args = pa.parse_args()
    repo = Path(args.repo).resolve()
    out = Path(args.output).resolve()
    if not (repo / ".git").exists():
        raise SystemExit(f"Not a Git working tree: {repo}")
    if repo == out or repo in out.parents:
        raise SystemExit("Output must be outside repository (use _setup_ReFlux/Evidence/S1/AUDIT)")
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    print("[INIT]", repo, "=>", out, flush=True)
    branch = run(["git", "branch", "--show-current"], repo).decode().strip()
    commit = run(["git", "rev-parse", "HEAD"], repo).decode().strip()
    tracked = sorted(x.decode("utf-8", errors="surrogateescape") for x in run(["git", "ls-files", "-z"], repo).split(b"\0") if x)
    status = run(["git", "status", "--porcelain=v1", "-z"], repo).decode("utf-8", "replace")
    hash_groups = defaultdict(list)
    sizes = {}
    print(f"[GIT] branch={branch} commit={commit} tracked={len(tracked)} dirty={bool(status)}", flush=True)
    for i, rp in enumerate(tracked, 1):
        p = repo / rp
        if not p.is_file():
            continue
        s = p.stat().st_size
        sizes[rp] = s
        sha = sha256_file(p)
        hash_groups[sha].append(rp)
        if i % 50 == 0 or i == len(tracked):
            print(f"[HASH] {i}/{len(tracked)} elapsed={time.monotonic()-started:.1f}s", flush=True)
    duplicates = [{"sha256": sha, "size_each": sizes[ps[0]], "paths": ps, "potential_redundant_bytes":sizes[ps[0]]*(len(ps)-1)}
                  for sha, ps in hash_groups.items() if len(ps)>1 and sizes[ps[0]]>1000]
    duplicates.sort(key=lambda x: x["potential_redundant_bytes"], reverse=True)
    candidates = [p for p in CANDIDATES if p in sizes]
    references = text_refs(repo, tracked, candidates)
    cache_dirs = safe_cache_scan(repo, set(tracked))
    removed = []
    if args.clean_safe_caches:
        import shutil
        for p in cache_dirs:
            # Double-check that this is NOT a tracked subtree and name is whitelisted.
            rp = p.relative_to(repo).as_posix()
            if p.name not in SAFE_CACHE_NAMES or any(x.startswith(rp + "/") for x in tracked):
                continue
            print("[CLEAN SAFE CACHE]", p, flush=True)
            shutil.rmtree(p)
            removed.append(rp)
    report = {
        "schema_version": 1,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "branch": branch, "commit": commit, "tracked_count": len(tracked), "dirty": bool(status),
        "tracked_bytes": sum(sizes.values()),
        "duplicate_groups": duplicates,
        "candidate_references": {p: {"static_string_references": references[p], "classification": "REVIEW_ONLY_NOT_PROOF_OF_UNUSED"} for p in candidates},
        "safe_cache_dirs": [str(x.relative_to(repo)).replace('\\','/') for x in cache_dirs],
        "removed_safe_cache_dirs": removed,
        "critical_notice": "No Git-tracked or protected scenario files were changed. Static string references cannot establish safe deletion.",
        "elapsed_s": round(time.monotonic()-started, 2),
    }
    (out / "INVENTORY.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    with (out / "DUPLICATES.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sha256", "size_each_bytes", "potential_redundant_bytes", "paths"])
        for d in duplicates: w.writerow([d["sha256"],d["size_each"],d["potential_redundant_bytes"]," | ".join(d["paths"])])
    with (out / "REVIEW_CANDIDATES.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["path", "size_bytes", "reference_count", "referencing_sources", "decision"])
        for p in candidates: w.writerow([p,sizes[p],len(references[p])," | ".join(x["source"] for x in references[p]),"HOLD_REVIEW_ONLY"])
    print(f"[DONE] files={len(tracked)} duplicates={len(duplicates)} candidates={len(candidates)} safe_caches={len(cache_dirs)} removed={len(removed)} elapsed={report['elapsed_s']}s",flush=True)
    print("[OUTPUT]", out / "INVENTORY.json", flush=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
