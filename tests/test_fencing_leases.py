"""Resource-lease fencing integration tests.

Connect to the live PostgreSQL 17 on 10.0.8.60 as ``itsm_app`` and prove that
concurrent ``acquire_resource_lease`` calls on the same ``resource_id`` grant
exactly one lease and reject the rest, and that fencing tokens validate only for
the active holder. Skips unless ``ITSM_PG_APP_PASSWORD`` is set.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest
from agentic_itsm.db.pool import TenantScopedPool
from agentic_itsm.db.repository import (
    IncidentNotVerifiableError,
    ITSMRepository,
    LeaseCircuitBreakerError,
    LeaseRBACError,
)
from agentic_itsm.domain.models import AcquireLeaseRequest, AgentRole

HOST = os.environ.get("ITSM_PG_HOST", "10.0.8.60")
PORT = int(os.environ.get("ITSM_PG_PORT", "5432"))
USER = os.environ.get("ITSM_PG_APP_USER", "itsm_app")
PASSWORD = os.environ.get("ITSM_PG_APP_PASSWORD")
DATABASE = os.environ.get("ITSM_PG_DATABASE", "itsm")

pytestmark = pytest.mark.skipif(
    PASSWORD is None,
    reason="ITSM_PG_APP_PASSWORD is not set; needs live PG 17 on 10.0.8.60",
)


def _ssl_context():
    import ssl

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


async def _open_pool() -> TenantScopedPool:
    pool = TenantScopedPool(
        host=HOST,
        port=PORT,
        user=USER,
        password=PASSWORD,
        database=DATABASE,
        ssl_verify=False,
    )
    await pool.open()
    return pool


@pytest.mark.asyncio
async def test_concurrent_acquire_grants_exactly_one_lease() -> None:
    tenant = f"fence-tenant-{uuid.uuid4().hex[:8]}"
    resource_id = f"fence-res-{uuid.uuid4().hex[:8]}"

    pool = await _open_pool()
    try:
        repo = ITSMRepository(pool)

        requests = [
            AcquireLeaseRequest(
                tenant_id=tenant,
                resource_id=resource_id,
                holder=f"holder-{i}",
                role=AgentRole.APP,
                idempotency_key=f"fence-key-{i}",
                ttl_seconds=300,
            )
            for i in range(6)
        ]

        results = await asyncio.gather(
            *[repo.acquire_resource_lease(req) for req in requests]
        )

        granted = [result for result in results if result is not None]
        assert len(granted) == 1, (
            f"expected exactly one lease, got {len(granted)}: {granted}"
        )

        grant = granted[0]
        assert grant.tenant_id == tenant
        assert grant.resource_id == resource_id
        assert grant.fencing_token >= 1
        assert grant.lease_fencing_seq >= 1

        # The winner's fencing token validates as active and unexpired.
        assert await repo.validate_fencing_token(
            tenant_id=tenant,
            resource_id=resource_id,
            fencing_token=grant.fencing_token,
        )

        # A token that was never granted does not validate.
        assert not await repo.validate_fencing_token(
            tenant_id=tenant,
            resource_id=resource_id,
            fencing_token=grant.fencing_token + 999,
        )

        # A bogus resource does not validate.
        assert not await repo.validate_fencing_token(
            tenant_id=tenant,
            resource_id="does-not-exist",
            fencing_token=grant.fencing_token,
        )
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_reacquire_returns_existing_active_lease() -> None:
    tenant = f"fence-tenant-{uuid.uuid4().hex[:8]}"
    resource_id = f"fence-res-{uuid.uuid4().hex[:8]}"

    pool = await _open_pool()
    try:
        repo = ITSMRepository(pool)

        first = await repo.acquire_resource_lease(
            AcquireLeaseRequest(
                tenant_id=tenant,
                resource_id=resource_id,
                holder="holder-one",
                role=AgentRole.APP,
                idempotency_key="fence-key-first",
                ttl_seconds=300,
            )
        )
        assert first is not None

        # A second acquisition for the same active resource returns the existing
        # grant rather than creating a second lease.
        second = await repo.acquire_resource_lease(
            AcquireLeaseRequest(
                tenant_id=tenant,
                resource_id=resource_id,
                holder="holder-two",
                role=AgentRole.APP,
                idempotency_key="fence-key-second",
                ttl_seconds=300,
            )
        )
        assert second is not None
        assert second.fencing_token == first.fencing_token
        assert second.lease_id == first.lease_id
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_lease_rbac_rejects_verifier() -> None:
    tenant = f"fence-tenant-{uuid.uuid4().hex[:8]}"
    resource_id = f"fence-res-{uuid.uuid4().hex[:8]}"

    pool = await _open_pool()
    try:
        repo = ITSMRepository(pool)

        with pytest.raises(LeaseRBACError):
            await repo.acquire_resource_lease(
                AcquireLeaseRequest(
                    tenant_id=tenant,
                    resource_id=resource_id,
                    holder="holder-verifier",
                    role=AgentRole.VERIFIER,
                    idempotency_key="fence-key-rbac",
                    ttl_seconds=300,
                )
            )
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_circuit_breaker_opens_after_max_attempts() -> None:
    from agentic_itsm.db.repository import MAX_LEASE_ATTEMPTS

    tenant = f"fence-tenant-{uuid.uuid4().hex[:8]}"
    resource_id = f"fence-res-{uuid.uuid4().hex[:8]}"

    pool = await _open_pool()
    try:
        repo = ITSMRepository(pool)

        # Consume the attempt budget with max_attempts released (historical) leases
        # for the same resource, none of which is active.
        async with pool.tenant_tx(tenant) as conn:
            for i in range(MAX_LEASE_ATTEMPTS):
                await conn.execute(
                    """
                    INSERT INTO resource_leases
                        (tenant_id, resource_id, holder, fencing_token,
                         lease_fencing_seq, expires_at, released_at)
                    VALUES ($1, $2, $3, $4, $4, now() + interval '1 hour',
                            now() - interval '1 hour')
                    """,
                    tenant,
                    resource_id,
                    f"historical-holder-{i}",
                    1000 + i,
                )

        # The next acquisition attempt reaches the circuit and is refused.
        with pytest.raises(LeaseCircuitBreakerError):
            await repo.acquire_resource_lease(
                AcquireLeaseRequest(
                    tenant_id=tenant,
                    resource_id=resource_id,
                    holder="holder-final",
                    role=AgentRole.APP,
                    idempotency_key=f"fence-key-cb-final-{uuid.uuid4().hex[:8]}",
                    ttl_seconds=300,
                )
            )
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_verify_requires_open_incident() -> None:
    tenant = f"fence-tenant-{uuid.uuid4().hex[:8]}"
    incident_id = uuid.uuid4()

    pool = await _open_pool()
    try:
        repo = ITSMRepository(pool)

        # No incident row exists, so there is nothing OPEN to transition.
        with pytest.raises(IncidentNotVerifiableError):
            await repo.record_hypothesis_and_submit_verification(
                tenant_id=tenant,
                incident_id=incident_id,
                actor="verifier-one",
                idempotency_key=f"fence-key-hyp-{uuid.uuid4().hex[:8]}",
            )
    finally:
        await pool.close()
