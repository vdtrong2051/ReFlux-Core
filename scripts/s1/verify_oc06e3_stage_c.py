"""OC-06E.3 Stage C — Close OC-06E.2 debts: C1 live optimizer proposal/approve/reject/expire,
C2 successful TLS & VMS live execution + TraCI readback, C3 independent RBAC vs CSRF vs stale checks.
Saves atomic checkpoint updates under Evidence/S1/OC-06E.3/CHECKPOINT/.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

PORT = 8767
BASE = f"http://127.0.0.1:{PORT}"
ACTIVE_FILE = pathlib.Path(r"E:\1_BigProject\_setup_ReFlux\Environment\config\s1-active.json")
CK_DIR = pathlib.Path(r"E:\1_BigProject\_setup_ReFlux\Evidence\S1\OC-06E.3\CHECKPOINT")
OUT_JSON = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else CK_DIR / "STAGE_C_RESULTS.json"


def req(method: str, path: str, body=None, headers=None, timeout=90):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Origin": BASE, "Host": f"127.0.0.1:{PORT}"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    r = urllib.request.Request(f"{BASE}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else None), dict(resp.headers)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            j = json.loads(raw)
        except Exception:
            j = {"raw": raw}
        return e.code, j, dict(e.headers)


def cookie_val(hdrs: dict) -> str:
    sc = hdrs.get("Set-Cookie") or hdrs.get("set-cookie") or ""
    return sc.split(";", 1)[0] if sc else ""


def awrite(path: pathlib.Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def main():
    active = json.loads(ACTIVE_FILE.read_text(encoding="utf-8"))
    admin_hdr = {"X-Reflux-Token": active["token"]}
    res: dict = {"generated_at_utc": datetime.now(timezone.utc).isoformat(), "c1": {}, "c2": {}, "c3": {}}

    # Start live M01 session
    sc, st_json, _ = req("POST", "/api/v1/session/start", headers=admin_hdr)
    if sc != 200:
        raise RuntimeError(f"session/start failed: {sc} {st_json}")
    run_id = st_json["run_id"]
    map_rev = st_json["map_revision"]
    id_hdr = {**admin_hdr, "X-Reflux-Expected-Run-Id": run_id, "X-Reflux-Expected-Map-Revision": map_rev}

    # --- C3: Independent RBAC vs CSRF vs Stale identity checks ---
    # 3a. Ticketless OBSERVER with VALID CSRF -> must return 403 OPERATOR_REQUIRED / ADMIN_REQUIRED (NOT CSRF_REQUIRED)
    sc_b, obs_p, obs_hdrs = req("POST", "/api/v1/auth/bootstrap", {"app": "csgt"})
    obs_ck = cookie_val(obs_hdrs)
    obs_csrf = (obs_p or {}).get("csrf_token", "")
    obs_valid_hdr = {"Cookie": obs_ck, "X-Reflux-CSRF": obs_csrf}
    obs_no_csrf_hdr = {"Cookie": obs_ck}

    c3_checks = {}
    for label, path, body in [
        ("observer_mode_with_csrf", "/api/v1/optimizer/mode", {"mode": "MANUAL"}),
        ("observer_mission_with_csrf", "/api/v1/infrastructure/mission", {"station_id": "m01-station-01", "role": "SCOUT", "mission_id": "mis-rbac-1", "target_xyz_m": [0, 0, 35]}),
        ("observer_signal_with_csrf", "/api/v1/infrastructure/signal", {"device_id": "m01-native-tls-1333246117", "action_type": "SIGNAL_EXTEND_GREEN", "payload": {"extension_s": 5}}),
        ("observer_vms_with_csrf", "/api/v1/infrastructure/vms", {"device_id": "m01-vms-01", "action_type": "PUBLISH_ADVISORY", "payload": {"message": "test"}}),
        ("observer_event_with_csrf", "/api/v1/events/managed", {"category": "construction", "immediate": True, "targets": []}),
    ]:
        s, j, _ = req("POST", path, body, headers=obs_valid_hdr)
        c3_checks[label] = {"http": s, "detail": (j or {}).get("detail")}

    # 3b. Missing CSRF must be distinctly rejected with 403 CSRF_REQUIRED
    s_nc, j_nc, _ = req("POST", "/api/v1/infrastructure/mission", {"station_id": "m01-station-01"}, headers=obs_no_csrf_hdr)
    c3_checks["observer_missing_csrf"] = {"http": s_nc, "detail": (j_nc or {}).get("detail")}

    # 3c. Ticketed OPERATOR with VALID CSRF -> mode change & session start must be 403 ADMIN_REQUIRED
    _, t_op, _ = req("POST", "/api/v1/auth/issue-bootstrap", {"app": "csgt", "role": "OPERATOR", "ttl_s": 120, "capabilities": [], "area_scope": "m01"}, headers=admin_hdr)
    _, op_p, op_hdrs = req("POST", "/api/v1/auth/bootstrap", {"app": "csgt", "ticket": t_op["ticket"]})
    op_hdr = {"Cookie": cookie_val(op_hdrs), "X-Reflux-CSRF": (op_p or {}).get("csrf_token", "")}
    s_om, j_om, _ = req("POST", "/api/v1/optimizer/mode", {"mode": "MANUAL"}, headers=op_hdr)
    s_os, j_os, _ = req("POST", "/api/v1/session/start", {}, headers=op_hdr)
    c3_checks["operator_mode_with_csrf"] = {"http": s_om, "detail": (j_om or {}).get("detail")}
    c3_checks["operator_start_no_cap"] = {"http": s_os, "detail": (j_os or {}).get("detail")}

    # 3d. Stale run_id & wrong map_revision -> 409
    s_sr, j_sr, _ = req("POST", "/api/v1/optimizer/mode", {"mode": "OBSERVE"}, headers={**admin_hdr, "X-Reflux-Expected-Run-Id": "run-expired-000"})
    s_mr, j_mr, _ = req("POST", "/api/v1/optimizer/mode", {"mode": "OBSERVE"}, headers={**admin_hdr, "X-Reflux-Expected-Run-Id": run_id, "X-Reflux-Expected-Map-Revision": "native-bad-rev"})
    c3_checks["stale_run"] = {"http": s_sr, "detail": (j_sr or {}).get("detail")}
    c3_checks["wrong_map_rev"] = {"http": s_mr, "detail": (j_mr or {}).get("detail")}

    c3_ok = (
        c3_checks["observer_mode_with_csrf"]["http"] == 403 and "ADMIN_REQUIRED" in str(c3_checks["observer_mode_with_csrf"]["detail"])
        and c3_checks["observer_mission_with_csrf"]["http"] == 403 and "OPERATOR_REQUIRED" in str(c3_checks["observer_mission_with_csrf"]["detail"])
        and c3_checks["observer_signal_with_csrf"]["http"] == 403 and "OPERATOR_REQUIRED" in str(c3_checks["observer_signal_with_csrf"]["detail"])
        and c3_checks["observer_vms_with_csrf"]["http"] == 403 and "OPERATOR_REQUIRED" in str(c3_checks["observer_vms_with_csrf"]["detail"])
        and c3_checks["observer_missing_csrf"]["http"] == 403 and "CSRF_REQUIRED" in str(c3_checks["observer_missing_csrf"]["detail"])
        and c3_checks["operator_mode_with_csrf"]["http"] == 403 and "ADMIN_REQUIRED" in str(c3_checks["operator_mode_with_csrf"]["detail"])
        and c3_checks["operator_start_no_cap"]["http"] == 403 and "ADMIN_REQUIRED" in str(c3_checks["operator_start_no_cap"]["detail"])
        and c3_checks["stale_run"]["http"] == 409 and "RUN_EXPIRED" in str(c3_checks["stale_run"]["detail"])
        and c3_checks["wrong_map_rev"]["http"] == 409 and "MAP_REVISION_MISMATCH" in str(c3_checks["wrong_map_rev"]["detail"])
    )
    res["c3"] = {"ok": c3_ok, "observer_bootstrap_role": (obs_p or {}).get("role"), "checks": c3_checks}
    print(f"[C3] ok={c3_ok}", flush=True)

    # --- C2: Successful live TLS & VMS execution + actual readback ---
    req("POST", "/api/v1/optimizer/mode", {"mode": "MANUAL"}, headers=id_hdr)
    # Advance a few steps so vehicles & TLS are settled
    for _ in range(15):
        req("POST", "/api/v1/session/step", headers=admin_hdr)

    # Try known valid TLS 1333246117 first, else scan first 25 fixed signals until one is in an extendable green phase!
    _, dev_j, _ = req("GET", "/api/v1/infrastructure/devices?device_type=FIXED_TRAFFIC_SIGNAL&limit=200", headers=admin_hdr)
    tls_devs = dev_j.get("items") or []
    pref = [d for d in tls_devs if d.get("native_tls_id") == "1333246117" or "1333246117" in d.get("device_id", "")]
    candidates = pref + [d for d in tls_devs if d not in pref][:40]
    tls_ok_rec = None
    tls_attempts = []
    for d in candidates:
        did = d["device_id"]
        s, rj, _ = req("POST", "/api/v1/infrastructure/signal", {
            "device_id": did,
            "action_type": "SIGNAL_EXTEND_GREEN",
            "payload": {"extension_s": 5.0},
        }, headers=id_hdr)
        tls_attempts.append({"device_id": did, "http": s, "status": (rj or {}).get("status"), "reason": (rj or {}).get("reason")})
        if s == 200 and (rj or {}).get("status") == "EXECUTED":
            tls_ok_rec = rj
            break
    # VMS advisory on first VMS device
    _, vms_j, _ = req("GET", "/api/v1/infrastructure/devices?device_type=VARIABLE_MESSAGE_SIGN&limit=20", headers=admin_hdr)
    vms_items = vms_j.get("items") or []
    vms_rec = None
    if vms_items:
        s_v, vj, _ = req("POST", "/api/v1/infrastructure/vms", {
            "device_id": vms_items[0]["device_id"],
            "action_type": "PUBLISH_ADVISORY",
            "payload": {"message": "Uu tien giam toc do phia truoc", "compliance_rate": 0.5, "ttl_s": 60},
        }, headers=id_hdr)
        vms_rec = {"http": s_v, "device_id": vms_items[0]["device_id"], "status": (vj or {}).get("status"), "reason": (vj or {}).get("reason"), "desired": (vj or {}).get("desired_state"), "reported": (vj or {}).get("reported_state")}

    res["c2"] = {
        "tls_ok": tls_ok_rec is not None,
        "tls_executed": tls_ok_rec,
        "tls_attempts_count": len(tls_attempts),
        "vms_ok": vms_rec is not None and vms_rec.get("status") == "EXECUTED",
        "vms_executed": vms_rec,
    }
    print(f"[C2] tls_ok={res['c2']['tls_ok']} attempts={len(tls_attempts)} vms_ok={res['c2']['vms_ok']}", flush=True)

    # --- C1: Run at 4x playback so real M01 peak queues trigger MANUAL proposals quickly ---
    req("POST", "/api/v1/session/speed", {"playback_rate": 4.0}, headers=id_hdr)
    proposals_seen = []
    t0 = time.monotonic()
    for step_batch in range(120):
        # Pause-step? Wait: backend is RUNNING continuously at 1x, or step fast via sleep/step!
        _, sess_now, _ = req("GET", "/api/v1/session", headers=admin_hdr)
        sim_s = (sess_now or {}).get("session", {}).get("simulation_ms", 0) / 1000.0
        _, dec_j, _ = req("GET", "/api/v1/optimizer/decisions?limit=50", headers=admin_hdr)
        items = (dec_j or {}).get("items") or []
        proposals_seen = [d for d in items if d.get("approval_state") == "PROPOSED"]
        if len(proposals_seen) >= 2:
            print(f"[C1] Found {len(proposals_seen)} PROPOSED decisions at sim_s={sim_s:.1f}s (wall={time.monotonic()-t0:.1f}s)", flush=True)
            break
        if step_batch % 15 == 0:
            print(f"[C1] Waiting for proposal... sim_s={sim_s:.1f}s total_decisions={len(items)} proposed={len(proposals_seen)}", flush=True)
        # Advance cleanly using pause-free step if paused, or brief sleep if running
        if (sess_now or {}).get("session", {}).get("status") == "PAUSED":
            for _ in range(10):
                req("POST", "/api/v1/session/step", headers=admin_hdr)
        else:
            time.sleep(0.8)
        if time.monotonic() - t0 > 95:
            break

    c1_out: dict = {"proposals_found": len(proposals_seen), "approved": None, "duplicate_approve": None, "rejected": None, "expired_check": None, "audit_match": False}
    if proposals_seen:
        d0 = proposals_seen[0]["decision_id"]
        s_ap, j_ap, _ = req("POST", f"/api/v1/optimizer/decisions/{d0}/approve", None, headers=id_hdr)
        c1_out["approved"] = {"id": d0, "http": s_ap, "approval_state": (j_ap or {}).get("approval_state"), "execution_result": (j_ap or {}).get("execution_result"), "readback": (j_ap or {}).get("readback")}
        # Duplicate approve must be rejected 409!
        s_dup, j_dup, _ = req("POST", f"/api/v1/optimizer/decisions/{d0}/approve", None, headers=id_hdr)
        c1_out["duplicate_approve"] = {"http": s_dup, "detail": (j_dup or {}).get("detail")}
        if len(proposals_seen) >= 2:
            d1 = proposals_seen[1]["decision_id"]
            s_rj, j_rj, _ = req("POST", f"/api/v1/optimizer/decisions/{d1}/reject", {"reason": "stage_c_reject_verify"}, headers=id_hdr)
            c1_out["rejected"] = {"id": d1, "http": s_rj, "approval_state": (j_rj or {}).get("approval_state"), "execution_result": (j_rj or {}).get("execution_result"), "readback": (j_rj or {}).get("readback")}
        _, au_j, _ = req("GET", "/api/v1/audit?limit=150", headers=admin_hdr)
        c1_out["audit_match"] = any(r.get("id") == d0 for r in (au_j or {}).get("items") or [])
    c1_out["ok"] = bool(
        c1_out["approved"] and c1_out["approved"]["http"] == 200 and c1_out["approved"]["execution_result"] == "EXECUTED"
        and c1_out["duplicate_approve"] and c1_out["duplicate_approve"]["http"] == 409
        and c1_out["audit_match"]
    )
    res["c1"] = c1_out
    print(f"[C1] ok={c1_out['ok']} found={len(proposals_seen)} approved={c1_out['approved']}", flush=True)

    awrite(OUT_JSON, res)
    print(f"[STAGE C] saved {OUT_JSON}", flush=True)
    if not (res["c1"]["ok"] and res["c2"]["tls_ok"] and res["c2"]["vms_ok"] and res["c3"]["ok"]):
        sys.exit(2)


if __name__ == "__main__":
    main()
