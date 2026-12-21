#!/usr/bin/env python3
"""Reusable workspace registry tool for ReFlux setup workspace (OC-SETUP-01).

Stdlib-only CLI to query/filter, show, summarize, validate and audited-update
WORKSPACE_REGISTRY.json. It never scans or mutates runtime artifacts; hash
validation reads canonical files only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DEFAULT_REGISTRY = Path(os.environ.get("REFLUX_SETUP_ROOT", str(Path(__file__).resolve().parents[4] / "_setup_ReFlux"))) / "WORKSPACE_REGISTRY.json"
REQUIRED_FIELDS = [
    "id", "classification", "canonical_path", "resource_type", "source_phase",
    "dependent_scripts_components", "capabilities", "future_phases",
    "historical_logical_paths", "retention_policy", "validation_status",
]
UPDATABLE_FIELDS = {
    "classification", "source_phase", "provenance", "dependent_scripts_components",
    "capabilities", "future_phases", "retention_policy", "historical_logical_paths",
    "notes", "tags", "validation_status",
}


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_state(path: Path) -> tuple[str, int, int]:
    """Return (tree_manifest_sha256, member_count, logical_bytes)."""
    lines = []
    total = 0
    count = 0
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if p.is_symlink():
                continue
            rel = p.relative_to(path).as_posix()
            digest = sha256_file(p)
            size = p.stat().st_size
            lines.append(f"{digest}  {rel}\n")
            total += size
            count += 1
    lines.sort()
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest(), count, total


def load_registry(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def atomic_save(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    tmp.replace(path)


def resolve_resource_path(root: Path, resource: dict) -> Path:
    raw = str(resource["canonical_path"]).replace("\\", "/")
    p = (root / raw).resolve()
    if not p.is_relative_to(root.resolve()):
        raise ValueError("canonical path escapes workspace root")
    return p


def brief(r: dict) -> dict:
    return {
        "id": r.get("id"),
        "classification": r.get("classification"),
        "canonical_path": r.get("canonical_path"),
        "resource_type": r.get("resource_type"),
        "source_phase": r.get("source_phase"),
        "member_count": r.get("member_count"),
        "logical_bytes": r.get("logical_bytes"),
        "capabilities": r.get("capabilities", []),
        "retention_policy": r.get("retention_policy"),
        "validation_status": r.get("validation_status"),
    }


def cmd_query(args) -> int:
    reg = load_registry(Path(args.registry))
    rows = []
    text = (args.text or "").lower()
    for r in reg.get("resources", []):
        if args.id and r.get("id") != args.id:
            continue
        if args.classification and r.get("classification") != args.classification.upper():
            continue
        if args.phase:
            ph = args.phase.lower()
            hay = " ".join([str(r.get("source_phase", "")), " ".join(map(str, r.get("future_phases", [])))]).lower()
            if ph not in hay:
                continue
        if args.capability:
            cap = args.capability.lower()
            if not any(cap in str(c).lower() for c in r.get("capabilities", [])):
                continue
        if args.path_prefix and not str(r.get("canonical_path", "")).replace("\\", "/").lower().startswith(args.path_prefix.replace("\\", "/").lower()):
            continue
        if args.tag and args.tag.lower() not in [str(t).lower() for t in r.get("tags", [])]:
            continue
        if text:
            hay = " ".join([
                str(r.get("id", "")), str(r.get("canonical_path", "")), str(r.get("purpose", "")),
                " ".join(map(str, r.get("capabilities", []))),
                " ".join(map(str, r.get("dependent_scripts_components", []))),
                " ".join(map(str, r.get("historical_logical_paths", []))),
                " ".join(map(str, r.get("tags", []))),
            ]).lower()
            if text not in hay:
                continue
        rows.append(r)
    if args.json:
        print(json.dumps([brief(r) for r in rows], ensure_ascii=False, indent=1))
    else:
        print(f"{len(rows)} resource(s) matched")
        for r in rows:
            b = brief(r)
            print(f"{b['id']:<42} {b['classification']:<20} {b['validation_status']:<6} members={b['member_count']} bytes={b['logical_bytes']} path={b['canonical_path']}")
    return 0


def cmd_show(args) -> int:
    reg = load_registry(Path(args.registry))
    for r in reg.get("resources", []):
        if r.get("id") == args.id:
            print(json.dumps(r, ensure_ascii=False, indent=1))
            return 0
    print(f"ERROR: resource not found: {args.id}", file=sys.stderr)
    return 2


def cmd_stats(args) -> int:
    reg = load_registry(Path(args.registry))
    resources = reg.get("resources", [])
    by_class: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_retention: dict[str, int] = {}
    caps: set[str] = set()
    for r in resources:
        by_class[r.get("classification", "UNKNOWN")] = by_class.get(r.get("classification", "UNKNOWN"), 0) + 1
        by_status[r.get("validation_status", "UNKNOWN")] = by_status.get(r.get("validation_status", "UNKNOWN"), 0) + 1
        by_retention[r.get("retention_policy", "unknown")] = by_retention.get(r.get("retention_policy", "unknown"), 0) + 1
        caps.update(map(str, r.get("capabilities", [])))
    stats = {
        "registry": str(Path(args.registry).resolve()),
        "schema_version": reg.get("schema_version"),
        "updated_at_utc": reg.get("updated_at_utc"),
        "resource_count": len(resources),
        "canonical_member_files": sum(int(r.get("member_count") or 0) for r in resources),
        "canonical_logical_bytes": sum(int(r.get("logical_bytes") or 0) for r in resources),
        "by_classification": dict(sorted(by_class.items())),
        "by_validation_status": dict(sorted(by_status.items())),
        "by_retention_policy": dict(sorted(by_retention.items())),
        "capability_count": len(caps),
        "capabilities": sorted(caps),
        "change_history_entries": len(reg.get("change_history", [])),
    }
    if args.json:
        print(json.dumps(stats, ensure_ascii=False, indent=1))
    else:
        for k, v in stats.items():
            if isinstance(v, list):
                print(f"{k}: {', '.join(v)}")
            else:
                print(f"{k}: {v}")
    return 0


def cmd_validate(args) -> int:
    reg_path = Path(args.registry)
    reg = load_registry(reg_path)
    root = Path(reg.get("workspace_root") or reg_path.resolve().parent)
    errors: list[str] = []
    warnings: list[str] = []
    checked_hashes = 0
    seen_ids = set()
    resources = reg.get("resources", [])
    if not isinstance(resources, list) or not resources:
        errors.append("resources list missing or empty")
    for r in resources:
        rid = r.get("id", "<missing-id>")
        if rid in seen_ids:
            errors.append(f"{rid}: duplicate id")
        seen_ids.add(rid)
        for field in REQUIRED_FIELDS:
            if field not in r:
                errors.append(f"{rid}: missing required field {field}")
        if r.get("classification") not in (reg.get("classification_taxonomy") or []):
            errors.append(f"{rid}: classification not in taxonomy: {r.get('classification')}")
        try:
            p = resolve_resource_path(root, r)
        except Exception as exc:
            errors.append(f"{rid}: {exc}")
            continue
        if not p.exists():
            errors.append(f"{rid}: canonical path missing: {r.get('canonical_path')}")
            continue
        if r.get("resource_type") == "file":
            if not p.is_file():
                errors.append(f"{rid}: expected file but path is not a file")
                continue
            expected = r.get("sha256")
            if expected:
                actual = sha256_file(p)
                checked_hashes += 1
                if actual != expected:
                    errors.append(f"{rid}: file SHA-256 mismatch expected={expected} actual={actual}")
            if not r.get("mutable") and p.stat().st_size != r.get("logical_bytes"):
                errors.append(f"{rid}: file size mismatch expected={r.get('logical_bytes')} actual={p.stat().st_size}")
        elif r.get("resource_type") == "directory":
            if not p.is_dir():
                errors.append(f"{rid}: expected directory but path is not a directory")
                continue
            member_count = 0
            for dp, dn, fn in os.walk(p, followlinks=False):
                member_count += len(fn)
            if r.get("mutable") or r.get("retention_policy") == "mutable_runtime":
                if r.get("member_count") != member_count:
                    warnings.append(f"{rid}: mutable directory live_member_count={member_count} (snapshot={r.get('member_count')})")
            elif r.get("member_count") != member_count:
                errors.append(f"{rid}: directory member_count mismatch expected={r.get('member_count')} actual={member_count}")
            if args.verify_hashes and r.get("sha256") and not r.get("mutable"):
                actual, count, total = tree_state(p)
                checked_hashes += 1
                if actual != r.get("sha256"):
                    errors.append(f"{rid}: tree digest mismatch expected={r.get('sha256')} actual={actual}")
                if total != r.get("logical_bytes"):
                    errors.append(f"{rid}: tree logical bytes mismatch expected={r.get('logical_bytes')} actual={total}")
        else:
            errors.append(f"{rid}: unknown resource_type {r.get('resource_type')}")
        # Validate optional external reference files (manifest refs).
        for ref_field in ("historical_logical_paths_ref", "cleanup_manifest_ref"):
            val = r.get(ref_field)
            if val:
                ref_path = str(val).split("#", 1)[0]
                rp = (root / ref_path).resolve()
                if not rp.is_file():
                    errors.append(f"{rid}: referenced file missing: {ref_path}")
    result = {
        "registry": str(reg_path.resolve()),
        "checked_at_utc": now_utc(),
        "verify_hashes": bool(args.verify_hashes),
        "checked_hashes": checked_hashes,
        "resource_count": len(resources),
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(f"validate: {'PASS' if result['ok'] else 'FAIL'} resources={len(resources)} checked_hashes={checked_hashes} errors={len(errors)}")
        for e in errors[:50]:
            print("  ERROR:", e)
    return 0 if result["ok"] else 1


def parse_set_value(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def cmd_update(args) -> int:
    reg_path = Path(args.registry)
    reg = load_registry(reg_path)
    root = Path(reg.get("workspace_root") or reg_path.resolve().parent)
    target = None
    for r in reg.get("resources", []):
        if r.get("id") == args.id:
            target = r
            break
    if target is None:
        print(f"ERROR: resource not found: {args.id}", file=sys.stderr)
        return 2
    if not args.reason or not args.reason.strip():
        print("ERROR: --reason is required for audited updates", file=sys.stderr)
        return 2
    changed = {}
    for pair in args.set or []:
        if "=" not in pair:
            print(f"ERROR: --set expects field=value, got: {pair}", file=sys.stderr)
            return 2
        key, value = pair.split("=", 1)
        if key not in UPDATABLE_FIELDS:
            print(f"ERROR: field not updatable via tool: {key}; allowed={sorted(UPDATABLE_FIELDS)}", file=sys.stderr)
            return 2
        new_val = parse_set_value(value)
        old_val = target.get(key)
        target[key] = new_val
        changed[key] = {"old": old_val, "new": new_val}
    if args.refresh_hash:
        try:
            p = resolve_resource_path(root, target)
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        if target.get("resource_type") == "file" and p.is_file() and not target.get("mutable"):
            digest = sha256_file(p)
            target["sha256"] = digest
            target["sha256_kind"] = "file"
            target["logical_bytes"] = p.stat().st_size
            target["member_count"] = 1
            changed["sha256"] = digest
        elif target.get("resource_type") == "directory" and p.is_dir():
            digest, count, total = tree_state(p)
            target["sha256"] = digest
            target["sha256_kind"] = "tree_manifest_sha256"
            target["logical_bytes"] = total
            target["member_count"] = count
            changed["sha256"] = digest
        else:
            print("ERROR: cannot refresh hash for mutable/missing resource type", file=sys.stderr)
            return 2
    if not changed:
        print("ERROR: no --set field or --refresh-hash requested", file=sys.stderr)
        return 2
    stamp = now_utc()
    reg.setdefault("change_history", []).append({
        "at_utc": stamp,
        "resource_id": args.id,
        "reason": args.reason.strip(),
        "changed_fields": sorted(changed.keys()),
    })
    reg["updated_at_utc"] = stamp
    atomic_save(reg_path, reg)
    print(json.dumps({"updated": args.id, "changed_fields": sorted(changed.keys()), "at_utc": stamp, "resource": brief(target)}, ensure_ascii=False, indent=1))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Query, show, stat, validate and audited-update WORKSPACE_REGISTRY.json")
    p.add_argument("--registry", default=str(DEFAULT_REGISTRY), help="Path to WORKSPACE_REGISTRY.json")
    sub = p.add_subparsers(dest="command", required=True)

    q = sub.add_parser("query", help="Filter resources")
    q.add_argument("--id")
    q.add_argument("--classification")
    q.add_argument("--phase")
    q.add_argument("--capability")
    q.add_argument("--path-prefix")
    q.add_argument("--tag")
    q.add_argument("--text")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_query)

    s = sub.add_parser("show", help="Show one resource")
    s.add_argument("id")
    s.set_defaults(func=cmd_show)

    st = sub.add_parser("stats", help="Registry statistics")
    st.add_argument("--json", action="store_true")
    st.set_defaults(func=cmd_stats)

    v = sub.add_parser("validate", help="Validate structure, paths, counts and hashes")
    v.add_argument("--verify-hashes", action="store_true", help="Recompute directory tree SHA-256 digests from disk")
    v.add_argument("--json", action="store_true")
    v.set_defaults(func=cmd_validate)

    u = sub.add_parser("update", help="Audited metadata update")
    u.add_argument("id")
    u.add_argument("--set", action="append", metavar="FIELD=VALUE")
    u.add_argument("--refresh-hash", action="store_true")
    u.add_argument("--reason", required=True)
    u.set_defaults(func=cmd_update)
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
