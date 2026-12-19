"""Loopback session authentication, single-use bootstrap exchange, CSRF & 3-tier RBAC (OC-06B).

Security properties:
* Persistent tokens/secrets are never emitted in URLs, frontend bundles, or responses.
* Bootstrap tickets are CSPRNG, short-lived, app/role-scoped, single-use, and stored hashed.
* Browser sessions use HttpOnly, SameSite=Strict opaque cookies paired with an X-Reflux-CSRF header.
* Roles follow strict order: OBSERVER < OPERATOR < ADMIN.
* Arbitrary localhost clients are never granted ADMIN automatically.
* Extensible `app` scope prepares authentication contracts for future `csgt` Web consumers.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
import hashlib
import hmac
import secrets
import time
from typing import Any

COOKIE_NAME = "reflux_sid"
CSRF_HEADER = "x-reflux-csrf"
TOKEN_HEADER = "x-reflux-token"
ALLOWED_APPS = frozenset({"urban", "command", "csgt", "cli"})
ALLOWED_CAPABILITIES = frozenset({"session.lifecycle", "field.operate", "field.supervise"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})


class Role(IntEnum):
    OBSERVER = 1
    OPERATOR = 2
    ADMIN = 3

    @classmethod
    def parse(cls, value: str) -> "Role":
        up = str(value).strip().upper()
        if up in cls.__members__:
            return cls[up]
        raise ValueError(f"INVALID_ROLE:{value}")


def _sha256(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _now_ms() -> int:
    return int(time.time() * 1000)


def _host_only(host_header: str) -> str:
    raw = (host_header or "").strip().lower()
    if raw.startswith("["):
        end = raw.find("]")
        return raw[: end + 1] if end != -1 else raw
    return raw.split(":", 1)[0]


def is_valid_host_and_origin(headers: Any, *, require_origin_for_mutation: bool = False) -> tuple[bool, str]:
    """Validate Host is loopback (or matches server) and Origin is same-origin when present."""
    host = (headers.get("host") or "").strip().lower()
    if host:
        h_only = _host_only(host)
        if h_only not in LOOPBACK_HOSTS:
            return False, "INVALID_HOST"
    origin = headers.get("origin")
    if origin is not None:
        origin_norm = origin.strip().lower().rstrip("/")
        if origin_norm not in (f"http://{host}", f"https://{host}"):
            return False, "ORIGIN_MISMATCH"
    elif require_origin_for_mutation:
        sfs = (headers.get("sec-fetch-site") or "").strip().lower()
        if sfs and sfs not in ("same-origin", "none"):
            return False, "CROSS_SITE_BLOCKED"
    return True, "OK"


@dataclass(frozen=True)
class Principal:
    role: Role
    audience: str  # "observation" | "truth"
    actor: str
    app: str
    auth_method: str  # "cookie" | "token"
    session_id_hash: str | None = None
    csrf_token: str | None = None
    expires_at_ms: int | None = None
    run_scope: str | None = None
    capabilities: frozenset[str] = frozenset()
    area_scope: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role >= Role.ADMIN

    def has_capability(self, cap: str) -> bool:
        return self.role >= Role.ADMIN or cap in self.capabilities

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "role": self.role.name,
            "audience": self.audience,
            "actor": self.actor,
            "app": self.app,
            "auth_method": self.auth_method,
            "expires_at_ms": self.expires_at_ms,
            "run_scope": self.run_scope,
            "area_scope": self.area_scope,
            "csrf_token": self.csrf_token,
            "capabilities": sorted(self.capabilities),
            "permissions": {
                "read_observation": True,
                "read_truth": self.audience == "truth",
                "operate": self.role >= Role.OPERATOR,
                "session_lifecycle": self.has_capability("session.lifecycle"),
                "field_operate": self.has_capability("field.operate") or self.has_capability("field.supervise"),
                "field_supervise": self.has_capability("field.supervise"),
                "admin": self.role >= Role.ADMIN,
            },
        }


@dataclass
class _BootstrapEntry:
    ticket_hash: str
    role: Role
    audience: str
    actor: str
    app: str
    expires_at_ms: int
    run_scope: str | None = None
    capabilities: frozenset[str] = frozenset()
    area_scope: str | None = None
    consumed: bool = False


@dataclass
class _SessionEntry:
    sid_hash: str
    role: Role
    audience: str
    actor: str
    app: str
    csrf_token: str
    expires_at_ms: int
    run_scope: str | None = None
    capabilities: frozenset[str] = frozenset()
    area_scope: str | None = None
    revoked: bool = False


class SessionAuthStore:
    """In-memory single-server store for legacy tokens, single-use bootstrap tickets, and HttpOnly sessions."""

    def __init__(
        self,
        tokens: dict[str, dict[str, Any]],
        *,
        session_ttl_s: int = 3600,
        bootstrap_ttl_s: int = 60,
        auto_browser_role: str | None = None,
    ) -> None:
        self._tokens: dict[str, dict[str, Any]] = dict(tokens)
        self._session_ttl_ms = int(session_ttl_s * 1000)
        self._bootstrap_ttl_ms = int(bootstrap_ttl_s * 1000)
        self._bootstraps: dict[str, _BootstrapEntry] = {}
        self._sessions: dict[str, _SessionEntry] = {}
        # Never allow arbitrary localhost browser auto-bootstrap to grant ADMIN.
        if auto_browser_role is not None:
            parsed = Role.parse(auto_browser_role)
            if parsed >= Role.ADMIN:
                raise ValueError("AUTO_BOOTSTRAP_ADMIN_FORBIDDEN")
            self.auto_browser_role: Role | None = parsed
        else:
            self.auto_browser_role = None

    def _cleanup(self, now_ms: int | None = None) -> None:
        now = _now_ms() if now_ms is None else now_ms
        expired_b = [k for k, v in self._bootstraps.items() if v.expires_at_ms < now or v.consumed]
        for k in expired_b:
            self._bootstraps.pop(k, None)
        expired_s = [k for k, v in self._sessions.items() if v.expires_at_ms < now or v.revoked]
        for k in expired_s:
            self._sessions.pop(k, None)

    def role_from_token_meta(self, meta: dict[str, Any]) -> Role:
        if "role" in meta:
            return Role.parse(meta["role"])
        return Role.ADMIN if meta.get("admin") else Role.OBSERVER

    def principal_from_token(self, secret: str | None) -> Principal | None:
        if not isinstance(secret, str) or not secret.isascii():
            return None
        for key, meta in self._tokens.items():
            if hmac.compare_digest(secret, key):
                role = self.role_from_token_meta(meta)
                caps = frozenset(str(c) for c in meta.get("capabilities", ())) & ALLOWED_CAPABILITIES
                return Principal(
                    role=role,
                    audience=meta["audience"],
                    actor=meta["actor"],
                    app=str(meta.get("app", "cli")),
                    auth_method="token",
                    capabilities=caps,
                )
        return None

    def issue_bootstrap(
        self,
        *,
        app: str,
        role: str | Role,
        actor: str | None = None,
        audience: str | None = None,
        ttl_s: int | None = None,
        run_scope: str | None = None,
        capabilities: list[str] | tuple[str, ...] | set[str] | frozenset[str] | None = None,
        area_scope: str | None = None,
    ) -> tuple[str, int]:
        if app not in ALLOWED_APPS:
            raise ValueError(f"INVALID_APP:{app}")
        r = role if isinstance(role, Role) else Role.parse(role)
        aud = audience or ("truth" if r >= Role.OPERATOR else "observation")
        if aud not in ("truth", "observation"):
            raise ValueError(f"INVALID_AUDIENCE:{aud}")
        if r == Role.OBSERVER and aud == "truth":
            raise ValueError("OBSERVER_CANNOT_RECEIVE_TRUTH")
        caps = frozenset(str(c) for c in (capabilities or ()))
        if not caps.issubset(ALLOWED_CAPABILITIES):
            raise ValueError(f"INVALID_CAPABILITIES:{sorted(caps - ALLOWED_CAPABILITIES)}")
        if r == Role.OBSERVER and caps:
            raise ValueError("OBSERVER_CANNOT_RECEIVE_CAPABILITIES")
        norm_area = str(area_scope).strip().lower() if area_scope else None
        if norm_area is not None:
            if norm_area == "*":
                if r < Role.ADMIN:
                    raise ValueError("WILDCARD_SCOPE_ADMIN_ONLY")
            else:
                from core.simulation.field_ops import normalize_scope

                norm_area = normalize_scope(norm_area)
        if app == "csgt" and r < Role.ADMIN and not norm_area:
            raise ValueError("CSGT_AREA_SCOPE_REQUIRED")
        ticket = secrets.token_urlsafe(32)
        exp = _now_ms() + int((self._bootstrap_ttl_ms if ttl_s is None else ttl_s * 1000))
        entry = _BootstrapEntry(
            ticket_hash=_sha256(ticket),
            role=r,
            audience=aud,
            actor=actor or f"{app}-{r.name.lower()}",
            app=app,
            expires_at_ms=exp,
            run_scope=run_scope,
            capabilities=caps,
            area_scope=norm_area,
        )
        self._cleanup()
        self._bootstraps[entry.ticket_hash] = entry
        return ticket, exp

    def exchange_bootstrap(
        self,
        ticket: str,
        *,
        app: str,
        current_run_id: str | None = None,
    ) -> tuple[str, Principal]:
        if not isinstance(ticket, str) or len(ticket) < 16 or not ticket.isascii():
            raise PermissionError("INVALID_BOOTSTRAP")
        now = _now_ms()
        h = _sha256(ticket)
        entry = self._bootstraps.get(h)
        if entry is None:
            raise PermissionError("INVALID_OR_REPLAYED_BOOTSTRAP")
        if entry.consumed:
            self._bootstraps.pop(h, None)
            raise PermissionError("BOOTSTRAP_REPLAYED")
        if entry.expires_at_ms < now:
            self._bootstraps.pop(h, None)
            raise PermissionError("BOOTSTRAP_EXPIRED")
        if entry.app != app:
            raise PermissionError("BOOTSTRAP_APP_MISMATCH")
        if entry.run_scope is not None and current_run_id is not None and entry.run_scope != current_run_id:
            raise PermissionError("BOOTSTRAP_RUN_MISMATCH")
        entry.consumed = True
        self._bootstraps.pop(h, None)
        return self._create_session(
            role=entry.role,
            audience=entry.audience,
            actor=entry.actor,
            app=entry.app,
            run_scope=entry.run_scope,
            capabilities=entry.capabilities,
            area_scope=entry.area_scope,
        )

    def auto_bootstrap(self, *, app: str, run_scope: str | None = None) -> tuple[str, Principal]:
        """Issue a scoped non-admin session cookie for local loopback browser UX."""
        if self.auto_browser_role is None:
            raise PermissionError("AUTO_BOOTSTRAP_DISABLED")
        if app not in ALLOWED_APPS:
            raise PermissionError(f"INVALID_APP:{app}")
        r = self.auto_browser_role
        aud = "truth" if (r >= Role.OPERATOR and app == "urban") else "observation"
        return self._create_session(
            role=r,
            audience=aud,
            actor=f"{app}-{r.name.lower()}",
            app=app,
            run_scope=run_scope,
            capabilities=frozenset(),
        )

    def _create_session(
        self,
        *,
        role: Role,
        audience: str,
        actor: str,
        app: str,
        run_scope: str | None = None,
        capabilities: frozenset[str] = frozenset(),
        area_scope: str | None = None,
    ) -> tuple[str, Principal]:
        self._cleanup()
        sid = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        exp = _now_ms() + self._session_ttl_ms
        sh = _sha256(sid)
        self._sessions[sh] = _SessionEntry(
            sid_hash=sh,
            role=role,
            audience=audience,
            actor=actor,
            app=app,
            csrf_token=csrf,
            expires_at_ms=exp,
            run_scope=run_scope,
            capabilities=capabilities,
            area_scope=area_scope,
        )
        return sid, Principal(
            role=role,
            audience=audience,
            actor=actor,
            app=app,
            auth_method="cookie",
            session_id_hash=sh,
            csrf_token=csrf,
            expires_at_ms=exp,
            run_scope=run_scope,
            capabilities=capabilities,
            area_scope=area_scope,
        )

    def elevate_session(self, current: Principal, ticket: str) -> tuple[str, Principal]:
        """Replace an existing session with a higher-privilege session via single-use ticket."""
        new_sid, new_p = self.exchange_bootstrap(ticket, app=current.app)
        if current.session_id_hash:
            self.revoke_hash(current.session_id_hash)
        return new_sid, new_p

    def authenticate_cookie(self, sid: str | None, *, current_run_id: str | None = None) -> Principal | None:
        if not isinstance(sid, str) or len(sid) < 16 or not sid.isascii():
            return None
        sh = _sha256(sid)
        entry = self._sessions.get(sh)
        if entry is None or entry.revoked:
            return None
        if entry.expires_at_ms < _now_ms():
            self._sessions.pop(sh, None)
            return None
        if entry.run_scope is not None and current_run_id is not None and entry.run_scope != current_run_id:
            return None
        return Principal(
            role=entry.role,
            audience=entry.audience,
            actor=entry.actor,
            app=entry.app,
            auth_method="cookie",
            session_id_hash=sh,
            csrf_token=entry.csrf_token,
            expires_at_ms=entry.expires_at_ms,
            run_scope=entry.run_scope,
            capabilities=entry.capabilities,
            area_scope=entry.area_scope,
        )

    def authenticate(
        self,
        *,
        headers: Any,
        cookies: dict[str, str],
        current_run_id: str | None = None,
    ) -> Principal | None:
        p = self.authenticate_cookie(cookies.get(COOKIE_NAME), current_run_id=current_run_id)
        if p is not None:
            return p
        return self.principal_from_token(headers.get(TOKEN_HEADER))

    def verify_csrf(self, principal: Principal, headers: Any) -> bool:
        if principal.auth_method != "cookie":
            return True
        supplied = headers.get(CSRF_HEADER) or ""
        expected = principal.csrf_token or ""
        return bool(supplied and expected and hmac.compare_digest(supplied, expected))

    def revoke_hash(self, sid_hash: str) -> None:
        entry = self._sessions.get(sid_hash)
        if entry is not None:
            entry.revoked = True
            self._sessions.pop(sid_hash, None)

    def revoke_cookie(self, sid: str | None) -> bool:
        if not sid:
            return False
        sh = _sha256(sid)
        existed = sh in self._sessions
        self.revoke_hash(sh)
        return existed

    def active_session_count(self) -> int:
        self._cleanup()
        return len(self._sessions)
