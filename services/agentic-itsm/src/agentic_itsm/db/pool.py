"""Tenant-scoped asyncpg connection pool with mandatory TLS.

`TenantScopedPool` wraps `asyncpg.Pool` and guarantees that every connection uses
TLS (`ssl_verify` plus an optional `ca_file`) and that every `tenant_tx` transaction
binds `app.current_tenant` before yielding, so Row-Level Security policies never
leak across tenants.
"""

from __future__ import annotations

import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg  # type: ignore[import-untyped]


class TenantScopedPool:
    """asyncpg pool wrapper enforcing TLS and tenant-scoped transactions."""

    def __init__(
        self,
        *,
        host: str,
        port: int = 5432,
        user: str,
        password: str,
        database: str,
        ssl_verify: bool = True,
        ca_file: str | Path | None = None,
        min_size: int = 1,
        max_size: int = 10,
    ) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._database = database
        self._ssl_verify = ssl_verify
        self._ca_file = Path(ca_file) if ca_file is not None else None
        self._min_size = min_size
        self._max_size = max_size
        self._pool: asyncpg.Pool | None = None

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("TenantScopedPool is not open; call await open() first")
        return self._pool

    async def open(self) -> None:
        """Create the pool with a TLS context. Never connects without TLS."""
        self._pool = await asyncpg.create_pool(
            host=self._host,
            port=self._port,
            user=self._user,
            password=self._password,
            database=self._database,
            ssl=self._build_ssl_context(),
            min_size=self._min_size,
            max_size=self._max_size,
        )

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    def _build_ssl_context(self) -> ssl.SSLContext:
        if not self._ssl_verify:
            # pg_hba.conf requires hostssl, so TLS is always on; verification is the
            # only thing relaxed here. Prefer explicit CA verification in production.
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
        ctx = ssl.create_default_context(
            cafile=str(self._ca_file) if self._ca_file is not None else None
        )
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        return ctx

    @asynccontextmanager
    async def tenant_tx(self, tenant_id: str) -> AsyncIterator[asyncpg.Connection]:
        """Yield a connection inside a transaction scoped to ``tenant_id``.

        Executes ``SELECT set_config('app.current_tenant', $1, true)`` inside every
        transaction before yielding so Row-Level Security policies see exactly the
        caller's tenant slice. The transaction commits on success and rolls back on
        error.
        """
        if self._pool is None:
            raise RuntimeError("TenantScopedPool is not open")
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute(
                    "SELECT set_config('app.current_tenant', $1, true)", tenant_id
                )
                yield connection

    @asynccontextmanager
    async def system_outbox_tx(self) -> AsyncIterator[asyncpg.Connection]:
        """Yield a connection for cross-tenant outbox polling.

        Clears the tenant binding so the holder can poll pending outbox events with
        `FOR UPDATE SKIP LOCKED` without being scoped to a single tenant. A real
        system poller should run as a role with BYPASSRLS/superuser privileges; the
        pool itself enforces TLS but cannot bypass Row-Level Security.
        """
        if self._pool is None:
            raise RuntimeError("TenantScopedPool is not open")
        async with self._pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute(
                    "SELECT set_config('app.current_tenant', NULL, true)"
                )
                yield connection

    async def __aenter__(self) -> TenantScopedPool:
        await self.open()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object | None,
    ) -> None:
        await self.close()
