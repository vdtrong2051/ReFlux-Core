"""Local simulation session REST/WS (V1 compatibility + OC-06B Auth/RBAC/WS V2)."""

from contextlib import asynccontextmanager
import asyncio
import json
from pathlib import Path
import time
from typing import Any, Callable
import uuid

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from shared.contracts.session_v1 import identifier

from .auth import (
    COOKIE_NAME,
    Role,
    SessionAuthStore,
    is_valid_host_and_origin,
)
from .transport_v2 import TransportV2Hub, build_state_payload
from core.infrastructure.assets import AssetRegistry


def create_app(
    service,
    tokens,
    *,
    root: Path | None = None,
    shutdown=None,
    auth_store: SessionAuthStore | None = None,
    auto_browser_role: str | None = None,
    catalog_provider: Callable[[], dict[str, Any]] | None = None,
    catalog_profiles_provider: Callable[[], dict[str, Any]] | None = None,
    map_summary_provider: Callable[[], dict[str, Any] | None] | None = None,
    geo_fn_provider: Callable[[], Callable[[Any], Any] | None] | None = None,
    switch_map_provider: Callable[[str, str | None, str | None], Any] | None = None,
    reconciliation_provider: Callable[[], dict[str, Any]] | None = None,
):
    # tokens: {secret: {'audience': ..., 'actor': ..., 'admin': bool, 'role'?: ...}}
    if not tokens or any(not isinstance(t, str) or len(t) < 16 for t in tokens):
        raise ValueError("LOCAL_TOKEN_REQUIRED")
    if any(
        v["audience"] not in ("truth", "observation")
        or not identifier(v["actor"])
        or type(v["admin"]) is not bool
        for v in tokens.values()
    ):
        raise ValueError("TOKEN_ROLE")

    store = auth_store or SessionAuthStore(tokens, auto_browser_role=auto_browser_role)
    hub = TransportV2Hub()

    @asynccontextmanager
    async def lifespan(_):
        try:
            await service.start()
            yield
        finally:
            await service.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.auth_store = store
    app.state.transport_hub = hub
    clients = set()

    @app.get("/api/v1/assets")
    async def assets_contract(request: Request):
        registry = AssetRegistry.load()
        public_assets = []
        for row in registry.audit_all():
            public_row = dict(row)
            public_row.pop("resolved_path", None)
            public_row.pop("workspace", None)
            public_assets.append(public_row)
        return {
            "session_id": getattr(getattr(service, "session", None), "session_id", None),
            "assets": public_assets,
            "summary": registry.summary(),
        }

    def _set_session_cookie(response: Response, sid: str) -> None:
        response.set_cookie(
            key=COOKIE_NAME,
            value=sid,
            httponly=True,
            samesite="strict",
            secure=False,  # Loopback HTTP only (127.0.0.1)
            path="/",
            max_age=3600,
        )

    def _auth(request: Request, min_role: Role = Role.OBSERVER, *, mutate: bool = False):
        ok_ho, ho_err = is_valid_host_and_origin(request.headers, require_origin_for_mutation=mutate)
        if not ok_ho:
            if mutate:
                _emit_reliable("AUTH_REJECTED", {"reason": ho_err, "path": request.url.path, "method": request.method})
            raise HTTPException(403, ho_err)
        p = store.authenticate(headers=request.headers, cookies=request.cookies)
        if p is None:
            if mutate:
                _emit_reliable("AUTH_REJECTED", {"reason": "TOKEN_REQUIRED", "path": request.url.path, "method": request.method})
            raise HTTPException(401, "TOKEN_REQUIRED")
        if mutate and not store.verify_csrf(p, request.headers):
            _emit_reliable("AUTH_REJECTED", {"reason": "CSRF_REQUIRED", "actor": p.actor, "role": p.role.name, "path": request.url.path})
            raise HTTPException(403, "CSRF_REQUIRED")
        if p.role < min_role:
            code = "ADMIN_REQUIRED" if min_role == Role.ADMIN else "OPERATOR_REQUIRED"
            if mutate:
                _emit_reliable("AUTH_REJECTED", {"reason": code, "actor": p.actor, "role": p.role.name, "path": request.url.path})
            raise HTTPException(403, code)
        return p

    async def _check_expected_identity(request: Request, actor: str) -> None:
        exp_run = request.headers.get("X-Reflux-Expected-Run-Id")
        exp_rev = request.headers.get("X-Reflux-Expected-Map-Revision")
        if not exp_run and not exp_rev:
            return
        cur = await invoke("session")
        cur_run = cur.get("run_id")
        cur_rev = cur.get("map_revision")
        if exp_run and exp_run != cur_run:
            _emit_reliable("COMMAND_REJECTED", {"reason": "RUN_EXPIRED", "actor": actor, "path": request.url.path, "expected_run_id": exp_run, "actual_run_id": cur_run})
            raise HTTPException(409, f"RUN_EXPIRED:{exp_run}!={cur_run}")
        if exp_rev and exp_rev != cur_rev:
            _emit_reliable("COMMAND_REJECTED", {"reason": "MAP_REVISION_MISMATCH", "actor": actor, "path": request.url.path, "expected_map_revision": exp_rev, "actual_map_revision": cur_rev})
            raise HTTPException(409, f"MAP_REVISION_MISMATCH:{exp_rev}!={cur_rev}")

    async def invoke(method, *args):
        try:
            return await service.call(method, *args)
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

    async def _collect_v2_state(audience: str, channels: frozenset[str]) -> dict[str, Any]:
        view = await service.call("view", audience)
        opt = None
        uavs = None
        obs = None
        coord = None
        if "optimizer" in channels:
            try:
                opt = await service.call("optimizer_status")
            except Exception:
                opt = None
        if "uavs" in channels:
            try:
                uavs = await service.call("infrastructure_uavs")
            except Exception:
                uavs = None
        if "sensors" in channels:
            try:
                obs = await service.call("infrastructure_observations", None, None, 0, 100)
            except Exception:
                obs = None
        if "coordination" in channels:
            try:
                coord = await service.call("infrastructure_coordination")
            except Exception:
                coord = None
        geo_fn = geo_fn_provider() if geo_fn_provider is not None else None
        return build_state_payload(
            view=view,
            audience=audience,
            optimizer=opt,
            uavs=uavs,
            observations=obs,
            coordination=coord,
            geo_fn=geo_fn,
        )

    def _emit_reliable(kind: str, payload: dict[str, Any]) -> None:
        hub.publish_reliable_event(kind, payload)

    # ------------------------------------------------------------------ health & auth (OC-06B)
    @app.get("/health")
    async def health():
        return {"status": "READY" if service.error is None else "ERROR"}

    @app.post("/api/v1/auth/bootstrap")
    async def auth_bootstrap(request: Request, response: Response):
        ok_ho, ho_err = is_valid_host_and_origin(request.headers, require_origin_for_mutation=True)
        if not ok_ho:
            raise HTTPException(403, ho_err)
        try:
            raw = await request.body()
            body = json.loads(raw) if raw else {}
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict):
            raise HTTPException(400, "INVALID_JSON")
        app_name = str(body.get("app", "urban"))
        ticket = body.get("ticket")
        try:
            run_id = None
            try:
                cur = await service.call("view", "observation")
                run_id = cur["session"]["run_id"]
            except Exception:
                pass
            if ticket is not None:
                sid, principal = store.exchange_bootstrap(str(ticket), app=app_name, current_run_id=run_id)
            else:
                sid, principal = store.auto_bootstrap(app=app_name)
        except PermissionError as exc:
            raise HTTPException(401, str(exc)) from exc
        _set_session_cookie(response, sid)
        return principal.to_public_dict()

    @app.post("/api/v1/auth/issue-bootstrap")
    async def auth_issue_bootstrap(request: Request):
        _auth(request, Role.ADMIN, mutate=True)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict):
            raise HTTPException(400, "INVALID_JSON")
        app_name = str(body.get("app", "urban"))
        role_name = str(body.get("role", "OPERATOR"))
        ttl_s = int(body.get("ttl_s", 60))
        ttl_s = max(5, min(300, ttl_s))
        caps = body.get("capabilities")
        run_scope = body.get("run_scope")
        area_scope = body.get("area_scope")
        actor_override = body.get("actor")
        try:
            ticket, exp = store.issue_bootstrap(
                app=app_name,
                role=role_name,
                actor=str(actor_override) if actor_override else None,
                ttl_s=ttl_s,
                run_scope=run_scope,
                capabilities=caps,
                area_scope=str(area_scope) if area_scope else None,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {
            "ticket": ticket,
            "app": app_name,
            "role": role_name.upper(),
            "area_scope": str(area_scope).strip().lower() if area_scope else None,
            "capabilities": sorted(caps or []),
            "expires_at_ms": exp,
        }

    @app.post("/api/v1/auth/elevate")
    async def auth_elevate(request: Request, response: Response):
        p = _auth(request, Role.OBSERVER, mutate=True)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        ticket = body.get("ticket") if isinstance(body, dict) else None
        if not isinstance(ticket, str):
            raise HTTPException(400, "TICKET_REQUIRED")
        try:
            new_sid, new_p = store.elevate_session(p, ticket)
        except PermissionError as exc:
            raise HTTPException(401, str(exc)) from exc
        _set_session_cookie(response, new_sid)
        return new_p.to_public_dict()

    @app.post("/api/v1/auth/logout")
    async def auth_logout(request: Request, response: Response):
        p = _auth(request, Role.OBSERVER, mutate=True)
        if p.auth_method == "cookie":
            store.revoke_cookie(request.cookies.get(COOKIE_NAME))
        response.delete_cookie(COOKIE_NAME, path="/")
        return {"status": "LOGGED_OUT"}

    @app.get("/api/v1/auth/me")
    async def auth_me(request: Request):
        p = _auth(request, Role.OBSERVER)
        return p.to_public_dict()

    # ------------------------------------------------------------------ unified catalog, map, events, audit (B5)
    @app.get("/api/v1/catalog/maps")
    async def catalog_maps(request: Request):
        _auth(request, Role.OBSERVER)
        if catalog_provider is not None:
            return catalog_provider()
        if root is None or not (root / "config/maps/catalog.json").is_file():
            raise HTTPException(501, "UNAVAILABLE:MAP_CATALOG")
        return json.loads((root / "config/maps/catalog.json").read_text(encoding="utf-8"))

    @app.get("/api/v1/catalog/profiles")
    async def catalog_profiles(request: Request):
        _auth(request, Role.OBSERVER)
        if catalog_profiles_provider is None:
            raise HTTPException(501, "UNAVAILABLE:CATALOG_PROFILES")
        return catalog_profiles_provider()

    @app.post("/api/v1/session/switch-map")
    async def session_switch_map(request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        if not (p.is_admin or (p.app == "urban" and p.has_capability("session.lifecycle"))):
            raise HTTPException(403, "LIFECYCLE_CAPABILITY_REQUIRED")
        if switch_map_provider is None:
            raise HTTPException(501, "UNSUPPORTED:MAP_SWITCH_UNAVAILABLE")
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict) or not isinstance(body.get("map_key"), str):
            raise HTTPException(400, "MAP_KEY_REQUIRED")
        map_key = body["map_key"].strip().lower()
        profile = body.get("profile")
        if profile is not None and (not isinstance(profile, str) or not profile.strip()):
            profile = None
        opt_mode = body.get("optimizer_mode")
        try:
            res = await switch_map_provider(map_key, profile, opt_mode)
        except (ValueError, KeyError, FileNotFoundError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        _emit_reliable("SESSION_MAP_SWITCHED", {"actor": p.actor, "role": p.role.name, **res})
        return res

    @app.post("/api/v1/session/speed")
    async def session_speed(request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        if not (p.is_admin or (p.app == "urban" and p.has_capability("session.lifecycle"))):
            raise HTTPException(403, "LIFECYCLE_CAPABILITY_REQUIRED")
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        rate = body.get("playback_rate") if isinstance(body, dict) else None
        if not isinstance(rate, (int, float)):
            raise HTTPException(400, "PLAYBACK_RATE_REQUIRED")
        res = await invoke("set_playback_rate", float(rate))
        _emit_reliable("SESSION_SPEED_CHANGED", {"actor": p.actor, "playback_rate": res["playback_rate"]})
        return res

    @app.get("/api/v1/session/map-summary")
    async def session_map_summary(request: Request):
        _auth(request, Role.OBSERVER)
        if map_summary_provider is None:
            return {"status": "UNAVAILABLE", "reason": "NO_MAP_SUMMARY_PROVIDER"}
        data = map_summary_provider()
        if data is None:
            return {"status": "UNAVAILABLE", "reason": "MAP_SUMMARY_NOT_BOUND"}
        return {"status": "AVAILABLE", **data}

    @app.get("/api/v1/events")
    async def events_list(request: Request, after_seq: int = 0, limit: int = 100):
        p = _auth(request, Role.OBSERVER)
        v = await invoke("view", p.audience)
        evs = [e for e in (v.get("events") or []) if int(e.get("seq", 0)) > after_seq]
        return {
            "schema_version": 1,
            "run_id": v["session"]["run_id"],
            "total": len(evs),
            "items": evs[-max(1, min(500, limit)) :],
        }

    @app.get("/api/v1/audit")
    async def audit_list(request: Request, limit: int = 120):
        p = _auth(request, Role.OBSERVER)
        lim = max(1, min(500, limit))
        cur_sess = None
        try:
            cur_sess = await service.call("session")
        except Exception:
            cur_sess = None
        cur_run_id = cur_sess.get("run_id") if isinstance(cur_sess, dict) else None
        rows: list[dict[str, Any]] = []
        seen_keys: set[str] = set()

        def _push(row: dict[str, Any]) -> None:
            dedup = f"{row.get('source')}|{row.get('id')}|{row.get('action')}|{row.get('status')}|{row.get('at_s')}"
            if dedup in seen_keys:
                return
            seen_keys.add(dedup)
            rows.append(row)

        try:
            for d in (await service.call("optimizer_decisions", None, 0, lim)).get("items", []):
                exec_res = str(d.get("execution_result") or "")
                sev = "ERROR" if exec_res == "FAILED" else ("WARN" if exec_res == "REJECTED" or d.get("approval_state") == "EXPIRED" else "INFO")
                _push({
                    "source": "optimizer",
                    "category": "optimizer",
                    "severity": sev,
                    "id": d.get("decision_id"),
                    "run_id": cur_run_id,
                    "at_s": d.get("simulation_s"),
                    "wall_ms": None,
                    "actor": d.get("approved_by") or "optimizer",
                    "action": d.get("action_type"),
                    "target": d.get("target"),
                    "status": exec_res or d.get("approval_state"),
                    "approval": d.get("approval_state"),
                    "detail": d,
                })
        except Exception:
            pass
        try:
            for c in (await service.call("infrastructure_commands", lim)).get("items", []):
                st = str(c.get("status") or "")
                sev = "ERROR" if st == "FAILED" else ("WARN" if st in ("REJECTED", "EXPIRED", "FALLBACK", "UNSUPPORTED_LOCATION") else "INFO")
                _push({
                    "source": "infrastructure",
                    "category": "actuator",
                    "severity": sev,
                    "id": c.get("command_id"),
                    "run_id": cur_run_id,
                    "at_s": (c.get("issued_sim_ms") or 0) / 1000.0,
                    "wall_ms": None,
                    "actor": c.get("actor"),
                    "action": c.get("action_type"),
                    "target": c.get("device_id"),
                    "status": st,
                    "approval": c.get("actor_type"),
                    "detail": c,
                })
        except Exception:
            pass
        try:
            coord = await service.call("infrastructure_coordination")
            for ev in coord.get("recent_events") or []:
                ev_type = str(ev.get("event") or ev.get("kind") or "COORD_EVENT")
                sev = "WARN" if "UNAVAILABLE" in ev_type or "FAIL" in ev_type else "INFO"
                _push({
                    "source": "coordination",
                    "category": "coordination",
                    "severity": sev,
                    "id": f"coord-{ev.get('request_id') or ev.get('mission_id') or ev.get('sim_ms')}",
                    "run_id": coord.get("run_id") or cur_run_id,
                    "at_s": (ev.get("sim_ms") or 0) / 1000.0,
                    "wall_ms": None,
                    "actor": "coordinator",
                    "action": ev_type,
                    "target": ev.get("uav_id") or ev.get("cluster_id") or ev.get("station_id") or "—",
                    "status": ev.get("reason") or "OK",
                    "approval": ev.get("station_id"),
                    "detail": ev,
                })
        except Exception:
            pass
        try:
            mev = await service.call("managed_events_snapshot")
            for a in mev.get("audit") or []:
                _push({
                    "source": "events",
                    "category": "event",
                    "severity": "WARN" if a.get("status") in ("FAILED", "REJECTED") else "INFO",
                    "id": f"ev-{a.get('event_id')}-{a.get('at_s')}",
                    "run_id": mev.get("run_id") or cur_run_id,
                    "at_s": a.get("at_s"),
                    "wall_ms": None,
                    "actor": a.get("actor") or "event_manager",
                    "action": a.get("action") or a.get("event_type"),
                    "target": a.get("event_id"),
                    "status": a.get("status"),
                    "approval": None,
                    "detail": a,
                })
        except Exception:
            pass
        try:
            for fa in (await service.call("field_audit", lim, p.actor, p.area_scope, p.is_admin, p.has_capability("field.supervise"))).get("items", []):
                _push(fa)
        except Exception:
            pass
        for rev_ev in hub.recent_reliable(lim):
            kind = str(rev_ev.get("event_kind") or "SYSTEM")
            pl = rev_ev.get("payload") or {}
            sev = "ERROR" if kind == "AUTH_REJECTED" else ("WARN" if "REJECT" in kind or "FALLBACK" in kind else "INFO")
            cat = "auth" if "AUTH" in kind or "REJECT" in kind else ("optimizer" if "OPTIMIZER" in kind else ("uav" if "UAV" in kind else "session"))
            res_obj = pl.get("result") if isinstance(pl.get("result"), dict) else {}
            st_val = pl.get("reason") or res_obj.get("status") or res_obj.get("execution_result") or ("OK" if sev == "INFO" else "REJECTED")
            _push({
                "source": "transport",
                "category": cat,
                "severity": sev,
                "id": f"ws-{rev_ev.get('at_ms')}-{kind}",
                "run_id": pl.get("run_id") or ((pl.get("session") or {}).get("run_id") if isinstance(pl.get("session"), dict) else None) or cur_run_id,
                "at_s": ((pl.get("session") or {}).get("simulation_ms", 0) / 1000.0) if isinstance(pl.get("session"), dict) else None,
                "wall_ms": rev_ev.get("at_ms"),
                "actor": pl.get("actor") or "system",
                "action": kind,
                "target": pl.get("decision_id") or pl.get("mission_id") or res_obj.get("device_id") or pl.get("path") or pl.get("mode") or "—",
                "status": st_val,
                "approval": pl.get("role"),
                "detail": pl,
            })

        rows.sort(key=lambda r: (float(r.get("wall_ms") or 0.0) / 1000.0, float(r.get("at_s") or 0.0)), reverse=True)
        return {"schema_version": 1, "run_id": cur_run_id, "total": len(rows), "items": rows[:lim]}

    @app.get("/api/v1/traffic/analytics")
    async def traffic_analytics(request: Request):
        _auth(request, Role.OBSERVER)
        return await invoke("traffic_analytics")

    @app.get("/api/v1/clusters/summary")
    async def clusters_summary(request: Request):
        _auth(request, Role.OBSERVER)
        return await invoke("clusters_summary")

    @app.get("/api/v1/infrastructure/reconciliation")
    async def infrastructure_reconciliation(request: Request, profile: str | None = None):
        _auth(request, Role.OBSERVER)
        if profile is not None:
            norm_p = profile.strip()
            if not norm_p or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in norm_p):
                raise HTTPException(400, "INVALID_PROFILE")
        if reconciliation_provider is not None:
            return reconciliation_provider()
        try:
            summ = await service.call("infrastructure_summary")
            return {"schema_version": 1, "status": "PARTIAL", "runtime_registry": summ.get("registry")}
        except Exception:
            return {"schema_version": 1, "status": "UNAVAILABLE", "reason": "NO_PROVIDER"}

    # ------------------------------------------------------------------ CSGT Field Operations (OC-06E.3 / OC-AUD-A)
    async def _require_field_access(p, request: Request, *, require_supervisor: bool = False) -> None:
        if p.is_admin:
            return
        if require_supervisor:
            if not p.has_capability("field.supervise"):
                _emit_reliable("AUTH_REJECTED", {"reason": "SUPERVISOR_REQUIRED", "actor": p.actor, "path": request.url.path})
                raise HTTPException(403, "SUPERVISOR_REQUIRED")
        elif not (p.has_capability("field.operate") or p.has_capability("field.supervise")):
            _emit_reliable("AUTH_REJECTED", {"reason": "FIELD_CAPABILITY_REQUIRED", "actor": p.actor, "path": request.url.path})
            raise HTTPException(403, "FIELD_CAPABILITY_REQUIRED")
        if not p.area_scope or p.area_scope == "*":
            _emit_reliable("AUTH_REJECTED", {"reason": "MISSING_AREA_SCOPE", "actor": p.actor, "path": request.url.path})
            raise HTTPException(403, "MISSING_AREA_SCOPE")
        from core.simulation.field_ops import normalize_scope, scope_map_key

        try:
            norm_area = normalize_scope(p.area_scope)
        except ValueError as exc:
            _emit_reliable("AUTH_REJECTED", {"reason": "INVALID_AREA_SCOPE", "actor": p.actor, "area_scope": p.area_scope, "path": request.url.path})
            raise HTTPException(403, f"INVALID_AREA_SCOPE:{p.area_scope}") from exc
        cur = await invoke("session")
        cur_map = str(cur.get("scenario_id") or "").strip().lower()
        if cur_map and scope_map_key(norm_area) != cur_map:
            _emit_reliable("AUTH_REJECTED", {"reason": "CROSS_AREA_FORBIDDEN", "actor": p.actor, "area_scope": norm_area, "map_key": cur_map, "path": request.url.path})
            raise HTTPException(403, f"CROSS_AREA_FORBIDDEN:{norm_area}!={cur_map}")

    @app.get("/api/v1/field/overview")
    async def field_overview(request: Request):
        p = _auth(request, Role.OBSERVER)
        await _require_field_access(p, request)
        return await _invoke_field("field_overview", request, p.actor, p.actor, p.area_scope, p.is_admin, p.has_capability("field.supervise"))

    @app.get("/api/v1/field/tasks")
    async def field_tasks(request: Request):
        p = _auth(request, Role.OBSERVER)
        await _require_field_access(p, request)
        return await _invoke_field("field_tasks", request, p.actor, p.actor, p.area_scope, p.is_admin, p.has_capability("field.supervise"))

    @app.get("/api/v1/field/tasks/{task_id}")
    async def field_task_detail(task_id: str, request: Request):
        p = _auth(request, Role.OBSERVER)
        await _require_field_access(p, request)
        return await _invoke_field("field_task_get", request, p.actor, task_id, p.actor, p.area_scope, p.is_admin, p.has_capability("field.supervise"))

    async def _invoke_field(method, request: Request, actor: str, *args):
        try:
            return await service.call(method, *args)
        except PermissionError as exc:
            _emit_reliable("AUTH_REJECTED", {"reason": str(exc), "actor": actor, "path": request.url.path})
            raise HTTPException(403, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.post("/api/v1/field/tasks")
    async def field_task_create(request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        await _check_expected_identity(request, p.actor)
        await _require_field_access(p, request)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict):
            raise HTTPException(400, "INVALID_JSON")
        res = await _invoke_field("field_task_create", request, p.actor, body, p.actor, p.area_scope, p.is_admin, p.has_capability("field.supervise"))
        _emit_reliable("FIELD_TASK_CREATED", {"actor": p.actor, "run_id": res.get("run_id"), "task_id": res.get("task_id"), "title": res.get("title"), "scope": res.get("scope")})
        return res

    @app.post("/api/v1/field/tasks/{task_id}/status")
    async def field_task_status(task_id: str, request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        await _check_expected_identity(request, p.actor)
        await _require_field_access(p, request)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict) or not body.get("status"):
            raise HTTPException(400, "STATUS_REQUIRED")
        res = await _invoke_field("field_task_status", request, p.actor, task_id, str(body["status"]), p.actor, str(body.get("note", "")), p.area_scope, p.is_admin, p.has_capability("field.supervise"))
        _emit_reliable("FIELD_TASK_STATUS", {"actor": p.actor, "run_id": res.get("run_id"), "task_id": task_id, "status": res.get("status"), "scope": res.get("scope")})
        return res

    @app.get("/api/v1/field/reports")
    async def field_reports(request: Request):
        p = _auth(request, Role.OBSERVER)
        await _require_field_access(p, request)
        return await _invoke_field("field_reports", request, p.actor, p.actor, p.area_scope, p.is_admin, p.has_capability("field.supervise"))

    @app.get("/api/v1/field/reports/{report_id}")
    async def field_report_detail(report_id: str, request: Request):
        p = _auth(request, Role.OBSERVER)
        await _require_field_access(p, request)
        return await _invoke_field("field_report_get", request, p.actor, report_id, p.actor, p.area_scope, p.is_admin, p.has_capability("field.supervise"))

    @app.post("/api/v1/field/reports")
    async def field_report_submit(request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        await _check_expected_identity(request, p.actor)
        await _require_field_access(p, request)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict):
            raise HTTPException(400, "INVALID_JSON")
        res = await _invoke_field("field_report_submit", request, p.actor, body, p.actor, p.area_scope, p.is_admin)
        _emit_reliable("FIELD_REPORT_SUBMITTED", {"actor": p.actor, "run_id": res.get("run_id"), "report_id": res.get("report_id"), "location": res.get("location"), "scope": res.get("scope")})
        return res

    @app.post("/api/v1/field/reports/{report_id}/confirm")
    async def field_report_confirm(report_id: str, request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        await _check_expected_identity(request, p.actor)
        await _require_field_access(p, request, require_supervisor=True)
        body = {}
        raw = await request.body()
        if raw:
            try:
                body = json.loads(raw)
            except Exception as exc:
                raise HTTPException(400, "INVALID_JSON") from exc
            if not isinstance(body, dict):
                raise HTTPException(400, "INVALID_JSON")
        res = await _invoke_field("field_report_confirm", request, p.actor, report_id, str(body.get("action", "CONFIRM")), p.actor, p.area_scope, p.is_admin, p.has_capability("field.supervise"))
        _emit_reliable("FIELD_REPORT_CONFIRMED", {"actor": p.actor, "run_id": res.get("run_id"), "report_id": report_id, "status": res.get("status"), "scope": res.get("scope")})
        return res

    @app.get("/api/v1/config/overlays")
    async def config_overlays_unsupported(request: Request):
        _auth(request, Role.OBSERVER)
        raise HTTPException(501, "UNSUPPORTED:OVERLAY_MUTATION_NOT_IMPLEMENTED_IN_OC06B")

    @app.get("/api/v1/transport/stats")
    async def transport_stats(request: Request):
        _auth(request, Role.OBSERVER)
        return {"sessions_active": store.active_session_count(), "ws_v2": hub.stats()}

    # ------------------------------------------------------------------ core session & optimizer & infrastructure
    @app.get("/api/v1/session")
    async def session(request: Request):
        p = _auth(request, Role.OBSERVER)
        return await invoke("view", p.audience)

    @app.get("/api/v1/observation/{kind}")
    async def observations(kind: str, request: Request, offset: int = 0, limit: int = 100):
        _auth(request, Role.OBSERVER)
        return await invoke("observation_page", kind, offset, limit)

    @app.post("/api/v1/session/{action}")
    async def action(action: str, request: Request):
        if action not in {"start", "pause", "resume", "reset", "step", "stop"}:
            raise HTTPException(404, "UNKNOWN_ACTION")
        p = _auth(request, Role.OPERATOR, mutate=True)
        if action not in {"pause", "resume", "step"}:
            if not (p.is_admin or (p.app == "urban" and p.has_capability("session.lifecycle"))):
                raise HTTPException(403, "ADMIN_REQUIRED")
        res = await invoke("action", action)
        _emit_reliable("SESSION_ACTION", {"action": action, "actor": p.actor, "role": p.role.name, "session": res})
        return res

    @app.post("/api/v1/command")
    async def command(request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        raw = await request.body()
        from shared.contracts.command_v1 import decode

        try:
            cmd = decode(raw)
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "INVALID_COMMAND") from exc
        res = await invoke("command", cmd, p.actor)
        _emit_reliable("COMMAND_SUBMITTED", {"actor": p.actor, "result": res})
        return res

    @app.post("/api/v1/approval")
    async def approval(request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        from shared.contracts.command_v1 import decode

        try:
            cmd = decode(await request.body())
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "INVALID_COMMAND") from exc
        res = await invoke("approve", cmd, p.actor)
        _emit_reliable("COMMAND_APPROVED", {"actor": p.actor, "result": res})
        return res

    @app.post("/api/v1/heartbeat")
    async def heartbeat(request: Request):
        _auth(request, Role.ADMIN, mutate=True)
        await invoke("heartbeat")
        return {"status": "OK"}

    @app.get("/api/v1/optimizer")
    async def optimizer_status(request: Request):
        _auth(request, Role.OBSERVER)
        return await invoke("optimizer_status")

    @app.get("/api/v1/optimizer/decisions")
    async def optimizer_decisions(
        request: Request, status: str | None = None, offset: int = 0, limit: int = 100
    ):
        _auth(request, Role.OBSERVER)
        return await invoke("optimizer_decisions", status, offset, limit)

    @app.post("/api/v1/optimizer/mode")
    async def optimizer_mode(request: Request):
        p = _auth(request, Role.ADMIN, mutate=True)
        await _check_expected_identity(request, p.actor)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict) or not isinstance(body.get("mode"), str):
            raise HTTPException(400, "MODE_REQUIRED")
        res = await invoke("optimizer_set_mode", body["mode"], p.actor)
        _emit_reliable("OPTIMIZER_MODE_CHANGED", {"actor": p.actor, "mode": body["mode"]})
        return res

    async def _check_csgt_area_scope(p, request: Request) -> None:
        if p.is_admin:
            return
        if p.app == "csgt":
            await _require_field_access(p, request)
            return
        if not p.area_scope:
            return
        from core.simulation.field_ops import normalize_scope, scope_map_key

        try:
            norm_area = normalize_scope(p.area_scope)
        except ValueError as exc:
            _emit_reliable("AUTH_REJECTED", {"reason": "INVALID_AREA_SCOPE", "actor": p.actor, "area_scope": p.area_scope, "path": request.url.path})
            raise HTTPException(403, f"INVALID_AREA_SCOPE:{p.area_scope}") from exc
        cur = await invoke("session")
        cur_map = str(cur.get("scenario_id") or "").strip().lower()
        if cur_map and scope_map_key(norm_area) != cur_map:
            _emit_reliable("AUTH_REJECTED", {"reason": "CROSS_AREA_FORBIDDEN", "actor": p.actor, "area_scope": norm_area, "map_key": cur_map, "path": request.url.path})
            raise HTTPException(403, f"CROSS_AREA_FORBIDDEN:{norm_area}!={cur_map}")

    @app.post("/api/v1/optimizer/decisions/{decision_id}/approve")
    async def optimizer_approve(decision_id: str, request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        await _check_expected_identity(request, p.actor)
        await _check_csgt_area_scope(p, request)
        res = await invoke("optimizer_approve", decision_id, p.actor)
        _emit_reliable("OPTIMIZER_DECISION_APPROVED", {"decision_id": decision_id, "actor": p.actor, "result": res})
        return res

    @app.post("/api/v1/optimizer/decisions/{decision_id}/reject")
    async def optimizer_reject(decision_id: str, request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        await _check_expected_identity(request, p.actor)
        await _check_csgt_area_scope(p, request)
        reason = "operator_rejected"
        raw = await request.body()
        if raw:
            try:
                body = json.loads(raw)
                if isinstance(body, dict) and isinstance(body.get("reason"), str):
                    reason = body["reason"]
            except Exception as exc:
                raise HTTPException(400, "INVALID_JSON") from exc
        res = await invoke("optimizer_reject", decision_id, p.actor, reason)
        _emit_reliable("OPTIMIZER_DECISION_REJECTED", {"decision_id": decision_id, "actor": p.actor, "reason": reason})
        return res

    @app.get("/api/v1/infrastructure/summary")
    async def infrastructure_summary(request: Request):
        _auth(request, Role.OBSERVER)
        return await invoke("infrastructure_summary")

    @app.get("/api/v1/infrastructure/devices")
    async def infrastructure_devices(
        request: Request,
        device_type: str | None = None,
        station_id: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ):
        _auth(request, Role.OBSERVER)
        return await invoke("infrastructure_devices", device_type, station_id, offset, limit)

    @app.get("/api/v1/infrastructure/uavs")
    async def infrastructure_uavs(request: Request):
        _auth(request, Role.OBSERVER)
        return await invoke("infrastructure_uavs")

    @app.get("/api/v1/infrastructure/stations")
    async def infrastructure_stations(request: Request):
        _auth(request, Role.OBSERVER)
        return await invoke("infrastructure_stations")

    @app.get("/api/v1/infrastructure/observations")
    async def infrastructure_observations(
        request: Request,
        device_id: str | None = None,
        kind: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ):
        _auth(request, Role.OBSERVER)
        return await invoke("infrastructure_observations", device_id, kind, offset, limit)

    @app.get("/api/v1/infrastructure/telemetry")
    async def infrastructure_telemetry(request: Request):
        _auth(request, Role.OBSERVER)
        return await invoke("infrastructure_telemetry")

    @app.get("/api/v1/infrastructure/commands")
    async def infrastructure_commands(request: Request, limit: int = 100):
        _auth(request, Role.OBSERVER)
        return await invoke("infrastructure_commands", limit)

    @app.get("/api/v1/infrastructure/coordination")
    async def infrastructure_coordination(request: Request):
        _auth(request, Role.OBSERVER)
        return await invoke("infrastructure_coordination")

    @app.get("/api/v1/infrastructure/coordination/request/{request_id}")
    async def infrastructure_coordination_request(request: Request, request_id: str):
        _auth(request, Role.OBSERVER)
        return await invoke("infrastructure_coordination_request", request_id)

    @app.get("/api/v1/infrastructure/coordination/mission/{mission_id}")
    async def infrastructure_coordination_mission(request: Request, mission_id: str):
        _auth(request, Role.OBSERVER)
        return await invoke("infrastructure_coordination_request_by_mission", mission_id)

    @app.post("/api/v1/infrastructure/mission")
    async def infrastructure_mission(request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        await _check_expected_identity(request, p.actor)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict) or not body.get("station_id") or not body.get("mission_id") or not body.get("target_xyz_m"):
            raise HTTPException(400, "MISSION_FIELDS_REQUIRED")
        res = await invoke(
            "infrastructure_dispatch_mission",
            body["station_id"],
            body.get("role", "SCOUT"),
            body["mission_id"],
            body["target_xyz_m"],
            body.get("waypoints", []),
            body.get("loiter_s"),
            body.get("auto_start", True),
        )
        _emit_reliable("UAV_MISSION_DISPATCHED", {"actor": p.actor, "mission_id": body["mission_id"], "uav": res})
        return res

    @app.post("/api/v1/infrastructure/signal")
    async def infrastructure_signal(request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        await _check_expected_identity(request, p.actor)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict) or not body.get("device_id") or not body.get("action_type"):
            raise HTTPException(400, "SIGNAL_COMMAND_FIELDS_REQUIRED")
        res = await invoke(
            "infrastructure_submit_command",
            body["device_id"],
            body.get("actor", p.actor),
            body.get("actor_type", "IOC" if p.is_admin else "GUARD_STATION"),
            body["action_type"],
            body.get("payload", {}),
            body.get("ttl_ms", 15000),
        )
        _emit_reliable("SIGNAL_COMMAND_RESULT", {"actor": p.actor, "result": res})
        return res

    @app.post("/api/v1/infrastructure/vms")
    async def infrastructure_vms(request: Request):
        p = _auth(request, Role.OPERATOR, mutate=True)
        await _check_expected_identity(request, p.actor)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict) or not body.get("device_id"):
            raise HTTPException(400, "VMS_DEVICE_REQUIRED")
        res = await invoke(
            "infrastructure_submit_command",
            body["device_id"],
            body.get("actor", p.actor),
            body.get("actor_type", "IOC" if p.is_admin else "GUARD_STATION"),
            body.get("action_type", "PUBLISH_ADVISORY"),
            body.get("payload", {}),
            body.get("ttl_ms", 15000),
        )
        _emit_reliable("VMS_COMMAND_RESULT", {"actor": p.actor, "result": res})
        return res

    @app.post("/api/v1/shutdown")
    async def stop_server(request: Request):
        _auth(request, Role.ADMIN, mutate=True)
        if shutdown is None:
            raise HTTPException(404, "SHUTDOWN_UNAVAILABLE")
        await invoke("action", "stop")
        shutdown()
        return {"status": "STOPPING"}

    # ------------------------------------------------------------------ WebSocket /ws/session (V1 + V2)
    @app.websocket("/ws/session")
    async def stream(ws: WebSocket):
        ok_ho, _ = is_valid_host_and_origin(ws.headers)
        if not ok_ho:
            await ws.close(1008)
            return
        if len(clients) >= 16:
            await ws.close(1013)
            return
        await ws.accept()
        clients.add(ws)
        v2_cid: str | None = None
        try:
            is_v2 = ws.query_params.get("v") == "2"
            cookie_p = store.authenticate_cookie(ws.cookies.get(COOKIE_NAME))

            if is_v2:
                # V2 accepts HttpOnly cookie directly, OR optional initial auth message ({token} or {ticket, app})
                principal = cookie_p
                initial_sub: dict[str, Any] = {}
                if principal is None:
                    raw = await asyncio.wait_for(ws.receive_json(), 3)
                    if not isinstance(raw, dict):
                        await ws.close(1008)
                        return
                    if "token" in raw:
                        principal = store.principal_from_token(raw.get("token"))
                    elif "ticket" in raw and "app" in raw:
                        try:
                            _, principal = store.exchange_bootstrap(str(raw["ticket"]), app=str(raw["app"]))
                        except PermissionError:
                            principal = None
                    if raw.get("type") == "subscribe":
                        initial_sub = raw
                if principal is None:
                    await ws.close(1008)
                    return

                v2_cid = uuid.uuid4().hex
                client_state = hub.register(
                    v2_cid,
                    principal.audience,
                    initial_sub.get("channels"),
                    float(initial_sub.get("max_hz", 5.0)),
                )
                while True:
                    # Drain non-blocking client control messages (subscribe / resync / ping)
                    try:
                        ctl = await asyncio.wait_for(ws.receive_json(), 0.02)
                        if isinstance(ctl, dict):
                            ctype = ctl.get("type")
                            if ctype == "subscribe":
                                hub.update_subscription(v2_cid, ctl.get("channels"), ctl.get("max_hz"))
                            elif ctype == "resync":
                                hub.request_resync(v2_cid)
                            elif ctype == "ping":
                                await ws.send_json({
                                    "protocol": 2,
                                    "kind": "heartbeat",
                                    "seq": hub._seq,
                                    "base_seq": client_state.last_sent_seq,
                                    "run_id": client_state.last_sent_run_id,
                                    "map_revision": None,
                                    "sent_ms": int(time.time() * 1000),
                                    "payload": {"pong": True},
                                })
                    except asyncio.TimeoutError:
                        pass

                    # Keep heartbeat responsive without blocking on service.lock during swap_kernel / SUMO startup
                    if service.lock.locked() or service.kernel is None:
                        now_hb = time.monotonic()
                        if (now_hb - getattr(client_state, "_last_swap_hb", 0.0)) >= 0.5:
                            client_state._last_swap_hb = now_hb  # type: ignore[attr-defined]
                            hb = {
                                "protocol": 2,
                                "kind": "heartbeat",
                                "seq": hub._seq,
                                "base_seq": client_state.last_sent_seq,
                                "run_id": client_state.last_sent_run_id,
                                "map_revision": None,
                                "sent_ms": int(time.time() * 1000),
                                "payload": {"status": "SWITCHING", "swapping": True},
                            }
                            await asyncio.wait_for(ws.send_json(hb), 2)
                        await asyncio.sleep(0.1)
                        continue

                    curr = await _collect_v2_state(principal.audience, client_state.channels)
                    msgs = hub.build_messages_for_client(v2_cid, curr)
                    for encoded in msgs:
                        await asyncio.wait_for(ws.send_text(encoded), 2)
                    await asyncio.sleep(0.08)
            else:
                # Backward-compatible V1 mode (raw projection frames every 200ms)
                raw = await asyncio.wait_for(ws.receive_json(), 3)
                principal = (
                    store.principal_from_token(raw.get("token"))
                    if isinstance(raw, dict) and set(raw) == {"token"}
                    else None
                )
                if principal is None:
                    await ws.close(1008)
                    return
                while True:
                    view = await service.call("view", principal.audience)
                    await asyncio.wait_for(ws.send_json(view), 2)
                    try:
                        await asyncio.wait_for(ws.receive_text(), 0.2)
                        await ws.close(1008)
                        return
                    except asyncio.TimeoutError:
                        pass
        except (WebSocketDisconnect, TimeoutError, ValueError, RuntimeError):
            pass
        finally:
            if v2_cid is not None:
                hub.unregister(v2_cid)
            clients.discard(ws)

    if root is not None:
        for prefix, name in [("urban", "urban-simulator"), ("command", "command-center"), ("csgt", "csgt-web")]:
            dist = root / "apps" / name / "frontend" / "dist"
            if dist.is_dir():
                app.mount("/" + prefix, StaticFiles(directory=dist, html=True), name=prefix)
    return app
