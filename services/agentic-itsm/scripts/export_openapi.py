"""Export the FastAPI OpenAPI schema to services/agentic-itsm/contracts/openapi.json.

This script builds the same FastAPI app as ``src/agentic_itsm.main.build_app``
and serializes its OpenAPI schema to ``contracts/openapi.json`` for contract
testing. Run from the services/agentic-itsm directory:

    python scripts/export_openapi.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fastapi import FastAPI

from agentic_itsm.config import build_pool, load_settings
from agentic_itsm.db.repository import ITSMRepository
from agentic_itsm.ingress.webhooks import handle_alertmanager_webhook
from agentic_itsm.mcp.server import MCPServer


def build_export_app() -> FastAPI:
    """Build a FastAPI app with the same routes as the MCP Starlette app.

    The MCP SDK's ``streamable_http_app()`` returns a Starlette app (not FastAPI),
    so we rebuild here to get OpenAPI schema generation.
    """
    # Set dummy values for required secrets so the OpenAPI schema can be
    # generated without needing real credentials. Only the schema structure
    # matters here, not the actual values.
    os.environ.setdefault("ITSM_PG_DSN", "postgresql://itsm_app:pass@127.0.0.1:5432/itsm?sslmode=require")
    os.environ.setdefault("ITSM_JWT_SECRET", "dummy-jwt-secret-for-schema-export")
    os.environ.setdefault("ITSM_WEBHOOK_BEARER_TOKEN", "dummy-webhook-token-for-schema-export")

    settings = load_settings()
    pool = build_pool(settings)
    repository = ITSMRepository(pool)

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

    return app


def main() -> None:
    app = build_export_app()
    schema = app.openapi()
    output = Path(__file__).resolve().parent.parent / "contracts" / "openapi.json"
    output.write_text(json.dumps(schema, indent=2) + "\n")
    print(f"Wrote OpenAPI schema to {output}")


if __name__ == "__main__":
    main()
