"""ASGI application for the agentic-itsm stateless control plane.

Serves:

* ``GET /healthz`` / ``GET /readyz`` — verify Postgres pool connectivity.
* ``POST /webhooks/alertmanager`` — authenticated Alertmanager webhook ingress.
* ``/mcp`` — Streamable HTTP MCP server (``agentic_itsm.mcp.server``).

The app is the MCP Starlette application produced by the official ``mcp`` SDK,
which also carries the health/webhook routes via ``custom_starlette_routes``.
All database credentials come from ``Settings`` (environment / tmpfs secret
files); nothing is hardcoded.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Request
from mcp.server.lowlevel import Server
from mcp.server.streamable_http import TransportSecuritySettings
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route

from agentic_itsm.config import Settings, load_settings
import agentic_itsm.config as _config
from agentic_itsm.console.routes import bind as bind_console
from agentic_itsm.console.routes import console_app
from agentic_itsm.db.repository import ITSMRepository
from agentic_itsm.domain.errors import ITSMProblemDetailError, problem_detail_response
from agentic_itsm.ingress.webhooks import handle_alertmanager_webhook
from agentic_itsm.mcp.server import MCPServer
from agentic_itsm.observability import metrics


def build_app(settings: Settings | None = None) -> Any:
    """Build the control-plane ASGI application."""
    settings = settings or load_settings()
    pool = _config.build_pool(settings)
    repository = ITSMRepository(pool)

    @asynccontextmanager
    async def _pool_lifespan(_server: Server) -> AsyncIterator[None]:
        """Open the asyncpg pool on startup and close it on shutdown."""
        await pool.open()
        try:
            yield
        finally:
            await pool.close()

    # ------------------------------------------------------------------ health

    async def _healthz(_request: Request) -> JSONResponse:
        await pool.pool.fetchval("SELECT 1")
        return JSONResponse({"status": "healthy"})

    async def _readyz(_request: Request) -> JSONResponse:
        await pool.pool.fetchval("SELECT 1")
        return JSONResponse({"status": "ready"})

    # ---------------------------------------------------------- alertmanager

    async def _webhook(request: Request) -> JSONResponse:
        authorization: str | None = request.headers.get("authorization")
        body = await handle_alertmanager_webhook(
            request, authorization, settings, repository
        )
        return JSONResponse(body)

    # ---------------------------------------------------------------------- mcp

    # Bind the operator console (+ /metrics) to the live settings/repository.
    bind_console(settings, repository)

    # ------------------------------------------------------------------ metrics

    async def _metrics(_request: Request) -> PlainTextResponse:
        """Prometheus exposition: live DB gauges + in-process counters."""
        snapshot = await repository.get_controlplane_metrics_snapshot(
            tenant_id=settings.console_default_tenant
        )
        metrics.refresh_db_gauges(snapshot)
        return PlainTextResponse(
            metrics.generate_metrics(), media_type=metrics.METRICS_CONTENT_TYPE
        )

    mcp_server = MCPServer(repository, settings, lifespan=_pool_lifespan)
    app = mcp_server.app().streamable_http_app(
        stateless_http=True,
        host="10.0.8.60",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["10.0.8.60:*", "127.0.0.1:*", "localhost:*"],
            allowed_origins=[
                "http://10.0.8.60:*",
                "http://127.0.0.1:*",
                "http://localhost:*",
            ],
        ),
        custom_starlette_routes=[
            Route("/healthz", endpoint=_healthz, methods=["GET"]),
            Route("/readyz", endpoint=_readyz, methods=["GET"]),
            Route("/metrics", endpoint=_metrics, methods=["GET"]),
            Route(
                "/webhooks/alertmanager",
                endpoint=_webhook,
                methods=["POST"],
            ),
            Mount("/console", console_app),  # type: ignore[list-item]
        ],
    )

    # Register RFC 9457 Problem Details exception handler for typed, machine-
    # readable error responses on HTTP endpoints (healthz, readyz, webhook).
    async def _problem_detail_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        pd = problem_detail_response(
            status_code=exc.status_code,  # type: ignore[attr-defined]
            title=exc.title,  # type: ignore[attr-defined]
            detail=exc.detail,  # type: ignore[attr-defined]
            error_code=exc.error_code,  # type: ignore[attr-defined]
            problem_type=exc.problem_type,  # type: ignore[attr-defined]
        )
        return JSONResponse(
            status_code=exc.status_code,  # type: ignore[attr-defined]
            content=pd.model_dump(mode="json"),
            media_type="application/problem+json",
        )

    app.add_exception_handler(ITSMProblemDetailError, _problem_detail_handler)

    return app


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    settings = load_settings()
    uvicorn.run(build_app(settings), host=settings.bind_host, port=settings.bind_port)
