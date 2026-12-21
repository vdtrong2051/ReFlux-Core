"""Regression tests for GET /api/v1/infrastructure/reconciliation profile handling (OC-06G.0-Fix01 D3).

Calls the FastAPI route handler directly via ASGI scope/Request (no httpx2 dependency required).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]

from fastapi import HTTPException
from starlette.requests import Request

from adapters.websocket.api import create_app

TOKEN = "test-token-1234567890"


class _DummyService:
    error = None

    def latest_view(self, audience: str):
        return {"audience": audience, "session": {"status": "READY"}}

    async def call(self, op: str, *args):
        return None


def _get_route(app, path: str):
    for r in app.routes:
        if getattr(r, "path", None) == path:
            return r.endpoint
    raise AssertionError(f"Route not found: {path}")


def _make_request(path: str, query_string: str = "") -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": query_string.encode("utf-8"),
        "headers": [
            (b"host", b"127.0.0.1:8767"),
            (b"x-reflux-token", TOKEN.encode("utf-8")),
        ],
        "client": ("127.0.0.1", 50000),
    }
    return Request(scope)


class ReconciliationApiTests(unittest.TestCase):
    def _make_endpoint(self, provider):
        tokens = {TOKEN: {"audience": "observation", "actor": "reconcile-tester", "admin": False}}
        app = create_app(_DummyService(), tokens, reconciliation_provider=provider, root=ROOT)
        return _get_route(app, "/api/v1/infrastructure/reconciliation")

    def test_omitted_profile_normal_catalog_returns_available(self):
        fn = self._make_endpoint(lambda: {"schema_version": 1, "status": "AVAILABLE", "profile": "normal", "counts": {"oc05_registry_total": 611}})
        res = asyncio.run(fn(_make_request("/api/v1/infrastructure/reconciliation")))
        self.assertEqual(res["status"], "AVAILABLE")

    def test_probe_mode_missing_catalog_returns_structured_unavailable_no_500(self):
        fn = self._make_endpoint(lambda: {"schema_version": 1, "status": "UNAVAILABLE", "reason": "NO_ACTIVE_INFRASTRUCTURE_CATALOG", "profile": None, "counts": None})
        res = asyncio.run(fn(_make_request("/api/v1/infrastructure/reconciliation")))
        self.assertEqual(res["status"], "UNAVAILABLE")
        self.assertEqual(res["reason"], "NO_ACTIVE_INFRASTRUCTURE_CATALOG")
        self.assertIsNone(res["counts"])

    def test_invalid_profile_param_rejected_400(self):
        fn = self._make_endpoint(lambda: {"schema_version": 1, "status": "AVAILABLE"})
        for bad in ["../etc", "bad profile!", ""]:
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(fn(_make_request("/api/v1/infrastructure/reconciliation"), profile=bad))
            self.assertEqual(ctx.exception.status_code, 400)
            self.assertEqual(ctx.exception.detail, "INVALID_PROFILE")

    def test_valid_profile_param_passes(self):
        fn = self._make_endpoint(lambda: {"schema_version": 1, "status": "AVAILABLE", "profile": "normal"})
        res = asyncio.run(fn(_make_request("/api/v1/infrastructure/reconciliation"), profile="normal"))
        self.assertEqual(res["status"], "AVAILABLE")


if __name__ == "__main__":
    unittest.main()
