"""C6 portable evidence checks. These are explicit checks, not a proof of absence of bugs."""

import ast, hashlib, json, math, re, statistics, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )
    tmp.replace(path)


def signal_digest(signals):
    return hashlib.sha256(
        json.dumps(signals, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def percentile(values, q=0.95):
    require(
        bool(values)
        and all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in values),
        "invalid/empty measurement",
    )
    v = sorted(values)
    return v[max(0, math.ceil(len(v) * q) - 1)]


def memory_gate(rows):
    """Private commit bytes for the whole explicit Job, after 5 min warm-up.
    Compare median minutes 5–10 and 25–30. Limit growth to max(20%, 256 MiB).
    Also cap positive trend across 5–30 min at 16 MiB/min. Not a proof of no leak.
    """
    valid = [
        r
        for r in rows
        if r.get("phase") == "running"
        and type(r.get("private_bytes")) is int
        and r["private_bytes"] > 0
    ]
    first = [r["private_bytes"] for r in valid if 300 <= r["elapsed_s"] < 600]
    last = [r["private_bytes"] for r in valid if 1500 <= r["elapsed_s"] <= 1815]
    steady = [r for r in valid if 300 <= r["elapsed_s"] <= 1815]
    require(
        len(first) >= 24 and len(last) >= 24 and len(steady) >= 120,
        "insufficient whole-job private-memory samples",
    )
    a, b = statistics.median(first), statistics.median(last)
    x = [r["elapsed_s"] / 60 for r in steady]
    y = [r["private_bytes"] / MIB for r in steady]
    xm, ym = statistics.mean(x), statistics.mean(y)
    den = sum((v - xm) ** 2 for v in x)
    require(den > 0, "memory sampling time span missing")
    slope = sum((i - xm) * (j - ym) for i, j in zip(x, y)) / den
    limit = max(0.2 * a, 256 * MIB)
    return {
        "status": "PASS" if b - a <= limit and slope <= 16 else "FAIL",
        "first_median_bytes": a,
        "last_median_bytes": b,
        "growth_bytes": b - a,
        "limit_bytes": limit,
        "slope_mib_min": slope,
        "slope_limit_mib_min": 16,
        "samples": len(steady),
    }


def grow_routes(net, routes, seconds):
    """Extend existing legal route walks; preserve all 1000 initial insertion positions.
    Return actual distance bounds. Never disable car-following safety or teleports.
    """
    from xml.etree import ElementTree as ET
    import random

    n = ET.parse(net).getroot()
    edges = {
        e.get("id"): e
        for e in n.findall("edge")
        if not e.get("id").startswith(":") and e.find("lane") is not None
    }
    lengths = {k: min(float(l.get("length")) for l in e.findall("lane")) for k, e in edges.items()}
    speed = max(float(l.get("speed")) for e in edges.values() for l in e.findall("lane"))
    require(speed > 0 and min(lengths.values()) > 0, "invalid network for soak")
    successor = {k: set() for k in edges}
    for c in n.findall("connection"):
        a, b = c.get("from"), c.get("to")
        if a in edges and b in edges:
            successor[a].add(b)
    alive = set(edges)
    while True:
        nxt = {e for e in alive if successor[e] & alive}
        if nxt == alive:
            break
        alive = nxt
    t = ET.parse(routes)
    root = t.getroot()
    vehicles = root.findall("vehicle")
    require(len(vehicles) == 1000, "soak requires exactly 1000 initial vehicles")
    target = 2 * speed * (seconds + 120) + 1800
    dists = []
    for route in root.findall("route"):
        walk = route.get("edges").split()
        require(
            len(walk) >= 2
            and all(b in successor[a] for a, b in zip(walk, walk[1:]))
            and walk[-1] in alive,
            "invalid existing route",
        )
        rng = random.Random("reflux-c6-" + route.get("id"))
        length = sum(lengths[x] for x in walk[1:])
        while length < target:
            opts = sorted(successor[walk[-1]] & alive)
            require(opts, "dead-end extension")
            nxt = rng.choice(opts)
            walk.append(nxt)
            length += lengths[nxt]
            require(len(walk) <= 50000, "route expansion exceeds bound")
        route.set("edges", " ".join(walk))
        dists.append(length)
    require(bool(dists), "missing route definitions")
    t.write(routes, encoding="utf-8", xml_declaration=True)
    return {
        "vehicles": len(vehicles),
        "routes": len(dists),
        "minimum_route_m": min(dists),
        "target_m": target,
        "max_network_speed_mps": speed,
        "duration_s": seconds,
    }


def validate_soak(owner, chunks, counts, steps, seconds=1800):
    """All 18,000 measured ticks, no silent removal of missing or hidden frames."""
    n = seconds * 10
    require(len(owner) == len(counts) == len(steps) and len(owner) >= n, "incomplete owner trace")
    require(
        [x["tick"] for x in owner] == list(range(1, len(owner) + 1)), "owner ticks not contiguous"
    )
    require(max(counts) <= 1000 and min(counts[9:n]) == 1000, "1000 vehicles not maintained")
    run = owner[0]["run_id"]
    ident = ("map_id", "map_revision", "map_hash", "geometry_hash")
    require(
        all(
            r["run_id"] == run
            and all(r[k] == owner[0][k] for k in ident)
            and r["count"] == counts[i]
            for i, r in enumerate(owner)
        ),
        "owner identity/count drift",
    )
    receipt = {}
    draw = {}
    intervals = []
    hidden = []
    faults = []
    errors = []
    active_seen = False
    for c in chunks:
        errors.extend(c["errors"])
        intervals.extend(c["intervals"])
        hidden.extend(v for v in c["visibility"] if v["state"] == "hidden")
        for r in c["states"]:
            if r["run"] == run and type(r.get("tick")) is int and r["tick"] >= 1:
                active_seen = True
            if (
                r["run"] == run
                and (
                    r["state"] in ("Stale", "Error", "Disconnected", "Paused")
                    or (r["state"] == "Resynchronizing" and r["tick"] != 0)
                )
            ) or (active_seen and (r["run"] != run or r["state"] != "Running")):
                faults.append(r)
        for r in c["receipts"]:
            require(r["run"] == run, "unexpected receipt run during single-run soak")
            if r["run"] == run and 1 <= r["tick"] <= n:
                require(r["session"] == owner[0]["session"], "receipt session mismatch")
                receipt.setdefault(r["tick"], r)
        for r in c["rows"]:
            require(r["run"] == run, "unexpected canvas run during single-run soak")
            if r["run"] == run and 1 <= r["tick"] <= n:
                q = owner[r["tick"] - 1]
                require(
                    r["session"] == q["session"]
                    and all(r[k] == q[k] for k in ident)
                    and r["count"] == q["count"]
                    and signal_digest(r["signals"]) == q["signals_sha256"],
                    "canvas count/map/signal mismatch",
                )
                require(r["state"] == "Running", "invalid measured state")
                draw.setdefault(r["tick"], r)
    require(
        active_seen and not faults and not errors,
        "missing active state trace, soak stale or browser errors",
    )
    per = []
    for lo in range(1, n + 1, 600):
        hi = min(lo + 599, n)
        total = hi - lo + 1
        rr = [receipt[t]["receipt_ms"] for t in range(lo, hi + 1) if t in receipt]
        dd = [draw[t]["draw_ms"] for t in range(lo, hi + 1) if t in draw]
        row = {
            "first_tick": lo,
            "last_tick": hi,
            "receipt": len(rr),
            "draw": len(dd),
            "receipt_drop_pct": 100 * (total - len(rr)) / total,
            "draw_drop_pct": 100 * (total - len(dd)) / total,
            "p95_receipt_ms": percentile(rr),
            "p95_draw_ms": percentile(dd),
            "p95_step_ms": percentile(steps[lo - 1 : hi]),
        }
        row["pass"] = (
            row["receipt_drop_pct"] <= 5
            and row["draw_drop_pct"] <= 5
            and row["p95_receipt_ms"] <= 250
            and row["p95_draw_ms"] <= 250
            and row["p95_step_ms"] <= 100
        )
        per.append(row)
    require(len(intervals) >= seconds * 20 and min(intervals) > 0, "missing browser frame evidence")
    fps = 1000 / statistics.median(intervals)
    frame = percentile(intervals)
    duration = (owner[n - 1]["sent_ms"] - owner[0]["sent_ms"]) / 1000
    owner_receipt_ok = (
        all(
            r["receipt_drop_pct"] <= 5 and r["p95_receipt_ms"] <= 250 and r["p95_step_ms"] <= 100
            for r in per
        )
        and n in receipt
        and seconds - 2 <= duration <= seconds + 10
    )
    if hidden and owner_receipt_ok:
        raise RuntimeError(
            "ENVIRONMENT_INVALID: verified hidden during soak; full run must be repeated"
        )
    passed = (
        not hidden
        and all(r["pass"] for r in per)
        and n in draw
        and owner_receipt_ok
        and fps >= 30
        and frame <= 50
    )
    return {
        "status": "PASS" if passed else "FAIL",
        "ticks": n,
        "seconds_between_first_and_last_tick": duration,
        "run_id": run,
        "received": len(receipt),
        "drawn": len(draw),
        "browser_fps_median": fps,
        "browser_p95_frame_ms": frame,
        "windows": per,
        "hidden_events": len(hidden),
        "state_faults": len(faults),
        "identity_mismatch": 0,
        "signal_mismatch": 0,
    }


def audit_tree(root):
    root = Path(root)
    files = (
        subprocess.check_output(["git", "-C", str(root), "ls-files", "-z"])
        .decode("utf-8")
        .split("\0")
    )
    files = [f for f in files if f]
    findings = []
    inventory = []
    checked = 0
    imports = []
    prohibited = {"node_modules", ".venv", "venv", ".godot", "_reference_ReFlux", "_setup_ReFlux"}
    for name in files:
        p = root / name
        parts = Path(name).parts
        require(
            p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root.resolve()),
            "invalid tracked path " + name,
        )
        if (
            prohibited.intersection(parts)
            or p.suffix.lower() in (".db", ".sqlite", ".sqlite3", ".pem", ".key")
            or p.name == ".env"
        ):
            findings.append({"path": name, "rule": "tracked runtime or secret-like path"})
        if p.suffix == ".py":
            try:
                tree = ast.parse(p.read_text(encoding="utf-8-sig"), filename=name)
            except (SyntaxError, UnicodeError) as exc:
                findings.append({"path": name, "rule": "syntax", "detail": str(exc)})
                continue
            checked += 1
            for node in ast.walk(tree):
                names = (
                    [node.module or ""]
                    if isinstance(node, ast.ImportFrom)
                    else [a.name for a in node.names]
                    if isinstance(node, ast.Import)
                    else []
                )
                for mod in names:
                    if (
                        name.startswith("apps/command-center/")
                        and mod.split(".")[0]
                        in (
                            "traci",
                            "sumolib",
                            "core.traffic",
                            "simulator_ui",
                            "geometry_pipeline",
                            "urban_world",
                            "render_stream",
                        )
                        or name.startswith("apps/urban-simulator/")
                        and mod.split(".")[0] == "cc_backend"
                    ):
                        findings.append(
                            {
                                "path": name,
                                "rule": "cross-app runtime import",
                                "module": mod,
                                "line": node.lineno,
                            }
                        )
                    if names and (
                        name.startswith("apps/command-center/")
                        or name.startswith("apps/urban-simulator/")
                    ):
                        imports.append({"path": name, "module": mod, "line": node.lineno})
        if (
            p.suffix.lower()
            in (".py", ".ts", ".tsx", ".gd", ".ps1", ".yml", ".yaml", ".json", ".md", ".toml")
            and p.stat().st_size < 2 * 1024 * 1024
        ):
            text = p.read_text(encoding="utf-8-sig", errors="replace")
            # Only high-confidence patterns; report path and rule, never matched secret text.
            for rule, pattern in [
                ("private key", r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
                ("GitHub token", r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
                ("AWS key", r"\bAKIA[A-Z0-9]{16}\b"),
            ]:
                if re.search(pattern, text):
                    findings.append({"path": name, "rule": rule})
        inventory.append({"path": name, "sha256": sha(p), "bytes": p.stat().st_size})
    return {
        "status": "FAIL" if findings else "PASS",
        "tracked_files": len(files),
        "python_files_parsed": checked,
        "findings": findings,
        "app_imports": imports,
        "inventory": inventory,
        "scope": "AST direct imports, syntax and high-confidence tracked secret signatures; not a comprehensive security proof",
    }
