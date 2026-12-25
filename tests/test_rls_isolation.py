"""Row-Level Security isolation integration tests.

Connect to the live PostgreSQL 17 on 10.0.8.60 as ``itsm_app`` and prove that a
runtime role bound to Tenant A cannot read or mutate Tenant B rows. Skips unless
``ITSM_PG_APP_PASSWORD`` is set (credentials are injected via the Vault/tmpfs
mechanism, never committed).
"""

from __future__ import annotations

import os
import uuid

import asyncpg
import pytest

HOST = os.environ.get("ITSM_PG_HOST", "10.0.8.60")
PORT = int(os.environ.get("ITSM_PG_PORT", "5432"))
USER = os.environ.get("ITSM_PG_APP_USER", "itsm_app")
PASSWORD = os.environ.get("ITSM_PG_APP_PASSWORD")
DATABASE = os.environ.get("ITSM_PG_DATABASE", "itsm")

pytestmark = pytest.mark.skipif(
    PASSWORD is None,
    reason="ITSM_PG_APP_PASSWORD is not set; needs live PG 17 on 10.0.8.60",
)


def _ssl_context() -> asyncpg.SSLContext:
    import ssl

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


async def _connect() -> asyncpg.Connection:
    return await asyncpg.connect(
        host=HOST,
        port=PORT,
        user=USER,
        password=PASSWORD,
        database=DATABASE,
        ssl=_ssl_context(),
    )


async def _set_tenant(conn: asyncpg.Connection, tenant_id: str) -> None:
    # Session-level binding is fine here because each test opens its own
    # connections and closes them at the end; there is no cross-test leak.
    await conn.execute(
        "SELECT set_config('app.current_tenant', $1, false)", tenant_id
    )


@pytest.mark.asyncio
async def test_tls_is_enforced() -> None:
    conn = await _connect()
    try:
        ssl_state = await conn.fetchval("SHOW ssl")
        assert ssl_state == "on", f"expected ssl=on, got {ssl_state!r}"
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_rls_tenant_cannot_read_other_tenant_rows() -> None:
    tenant_a = f"rls-tenant-a-{uuid.uuid4().hex[:8]}"
    tenant_b = f"rls-tenant-b-{uuid.uuid4().hex[:8]}"
    fingerprint_a = f"fp-{uuid.uuid4().hex[:8]}"

    conn_a = await _connect()
    conn_b = await _connect()
    try:
        await _set_tenant(conn_a, tenant_a)
        await _set_tenant(conn_b, tenant_b)

        # Tenant A inserts an incident.
        await conn_a.execute(
            """
            INSERT INTO incidents
                (tenant_id, fingerprint, summary, summary_bounded, recent_actions)
            VALUES ($1, $2, $3, $3, 0)
            """,
            tenant_a,
            fingerprint_a,
            "summary for tenant a",
        )

        # Tenant B must not see Tenant A's row under RLS.
        visible = await conn_b.fetchval(
            "SELECT count(*) FROM incidents WHERE fingerprint = $1", fingerprint_a
        )
        assert visible == 0, "tenant_b must not read tenant_a rows under RLS"

        # Tenant A can see its own row.
        visible_a = await conn_a.fetchval(
            "SELECT count(*) FROM incidents WHERE fingerprint = $1", fingerprint_a
        )
        assert visible_a == 1
    finally:
        await conn_a.close()
        await conn_b.close()


@pytest.mark.asyncio
async def test_rls_tenant_cannot_mutate_other_tenant_rows() -> None:
    tenant_a = f"rls-tenant-c-{uuid.uuid4().hex[:8]}"
    tenant_b = f"rls-tenant-d-{uuid.uuid4().hex[:8]}"
    fingerprint_a = f"fp-{uuid.uuid4().hex[:8]}"

    conn_a = await _connect()
    conn_b = await _connect()
    try:
        await _set_tenant(conn_a, tenant_a)
        await _set_tenant(conn_b, tenant_b)

        await conn_a.execute(
            """
            INSERT INTO incidents
                (tenant_id, fingerprint, summary, summary_bounded, recent_actions)
            VALUES ($1, $2, $3, $3, 0)
            """,
            tenant_a,
            fingerprint_a,
            "summary for tenant c",
        )

        # Tenant B must not mutate or delete Tenant A's row. RLS either filters
        # the row out (UPDATE 0 / DELETE 0) or blocks the statement outright;
        # either way the row must remain intact.
        try:
            await conn_b.execute(
                "UPDATE incidents SET summary = $1 WHERE fingerprint = $2",
                "tampered by tenant b",
                fingerprint_a,
            )
        except asyncpg.InsufficientPrivilegeError:
            pass
        try:
            await conn_b.execute(
                "DELETE FROM incidents WHERE fingerprint = $1", fingerprint_a
            )
        except asyncpg.InsufficientPrivilegeError:
            pass

        # Tenant A's row is still intact.
        remaining = await conn_a.fetchval(
            "SELECT count(*) FROM incidents WHERE fingerprint = $1 AND summary = $2",
            fingerprint_a,
            "summary for tenant c",
        )
        assert remaining == 1
    finally:
        await conn_a.close()
        await conn_b.close()


@pytest.mark.asyncio
async def test_rls_no_tenant_sees_nothing() -> None:
    conn = await _connect()
    try:
        # With no tenant bound, current_setting returns NULL and RLS matches nothing.
        count = await conn.fetchval("SELECT count(*) FROM incidents")
        assert count == 0
    finally:
        await conn.close()
