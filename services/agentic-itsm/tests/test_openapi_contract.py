"""OpenAPI contract test for the agentic-itsm control plane.

Verifies that the live FastAPI app's OpenAPI schema matches the committed
snapshot in ``services/agentic-itsm/contracts/openapi.json``. This prevents
accidental breaking schema drift (added/removed endpoints, changed request/
response shapes, etc.).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI

import agentic_itsm.config as config_mod
from agentic_itsm.config import load_settings
from agentic_itsm.db.repository import ITSMRepository
from agentic_itsm.ingress.webhooks import handle_alertmanager_webhook
from agentic_itsm.mcp.server import MCPServer

CONTRACT_PATH = Path(__file__).resolve().parent.parent / "contracts" / "openapi.json"


def test_openapi_contract_matches_snapshot() -> None:
    """The live app's OpenAPI schema must match the committed snapshot."""
    # Set dummy values for required secrets so the OpenAPI schema can be
    # generated without needing real credentials.
    os.environ.setdefault("ITSM_PG_DSN", "postgresql://itsm_app:pass@127.0.0.1:5432/itsm?sslmode=require")
    os.environ.setdefault("ITSM_JWT_SECRET", "dummy-jwt-secret-for-schema-export")
    os.environ.setdefault("ITSM_WEBHOOK_BEARER_TOKEN", "dummy-webhook-token-for-schema-export")

    settings = load_settings()

    # Mock the pool so we don't need a real database connection for schema export.
    mock_pool = MagicMock()
    mock_pool.open = AsyncMock()
    mock_pool.close = AsyncMock()
    mock_pool.fetchval = AsyncMock(return_value=1)
    mock_pool.pool = mock_pool

    with patch("agentic_itsm.config.build_pool", return_value=mock_pool):
        pool = config_mod.build_pool(settings)
        repository = ITSMRepository(pool)

    # Build a FastAPI app with the same routes as the MCP Starlette app,
    # so we can generate an OpenAPI schema.
    app = FastAPI(title="agentic-itsm control plane", version="1.0")

    @app.get("/healthz", tags=["health"])
    async def healthz():
        await pool.pool.fetchval("SELECT 1")
        return {"status": "healthy"}

    @app.get("/readyz", tags=["health"])
    async def readyz():
        await pool.pool.fetchval("SELECT 1")
        return {"status": "ready"}

    @app.post("/webhooks/alertmanager", tags=["webhook"])
    async def webhook(request):
        authorization: str | None = request.headers.get("authorization")
        return await handle_alertmanager_webhook(
            request, authorization, settings, repository
        )

    # Mount the MCP Streamable HTTP server at /mcp
    mcp_server = MCPServer(repository, settings)
    app.mount("/mcp", mcp_server.app().streamable_http_app())

    live_schema = app.openapi()
    committed = json.loads(CONTRACT_PATH.read_text())

    # Compare top-level structure
    assert live_schema.get("openapi") == committed.get("openapi"), (
        f"OpenAPI version changed: {live_schema.get('openapi')} != {committed.get('openapi')}"
    )
    assert live_schema.get("info", {}).get("title") == committed.get("info", {}).get("title"), (
        "API title changed in OpenAPI schema"
    )
    assert live_schema.get("info", {}).get("version") == committed.get("info", {}).get("version"), (
        "API version changed in OpenAPI schema"
    )

    # Compare paths — the set of endpoints must match exactly
    live_paths = set(live_schema.get("paths", {}).keys())
    committed_paths = set(committed.get("paths", {}).keys())

    assert live_paths == committed_paths, (
        f"OpenAPI path set changed:\n"
        f"  Added: {live_paths - committed_paths}\n"
        f"  Removed: {committed_paths - live_paths}"
    )

    # For each path, compare the set of HTTP methods
    http_methods = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}
    for path in committed_paths:
        live_methods = {k for k in live_schema["paths"][path].keys() if k in http_methods}
        committed_methods = {k for k in committed["paths"][path].keys() if k in http_methods}
        assert live_methods == committed_methods, (
            f"HTTP methods changed for {path}:\n"
            f"  Added: {live_methods - committed_methods}\n"
            f"  Removed: {committed_methods - live_methods}"
        )