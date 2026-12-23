"""Transactional repository for the agentic-itsm state engine.

Every public method runs inside :meth:`TenantScopedPool.tenant_tx`, so
`app.current_tenant` is bound before any statement executes and Row-Level Security
policies keep each caller inside its own tenant slice.
"""

from __future__ import annotations

import hashlib
import json
import uuid as uuid_module
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import asyncpg  # type: ignore[import-untyped]

from agentic_itsm.db.pool import TenantScopedPool
from agentic_itsm.domain.errors import ITSMErrorCode, ITSMProblemDetailError
from agentic_itsm.domain.models import (
    AcquireLeaseRequest,
    AgentRole,
    BoundedIncidentProjection,
    IncidentStatus,
    LeaseGrantResponse,
)
from agentic_itsm.security.scrubber import scrub_dict, scrub_text

# Roles permitted to acquire resource leases. MIGRATOR is the schema owner; APP,
# TRIAGE and REMEDIATOR are runtime roles. Verifier and Observer are deliberately
# excluded from lease acquisition.
LEASE_ACQUIRABLE_ROLES = frozenset(
    {AgentRole.TRIAGE, AgentRole.MIGRATOR, AgentRole.APP, AgentRole.REMEDIATOR}
)
MAX_LEASE_ATTEMPTS = 5


def _compute_request_sha256(request_data: dict[str, object]) -> str:
    """Compute canonical SHA-256 over a normalized request payload.

    Used for idempotency request-hash protection: if the same idempotency key
    is ever presented with a different request payload, the second request is
    rejected with ``IDEMPOTENCY_PAYLOAD_MISMATCH`` instead of silently
    replaying a stale response.
    """
    canonical = json.dumps(request_data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class LeaseRBACError(RuntimeError):
    """The caller role is not permitted to acquire resource leases."""


class LeaseCircuitBreakerError(RuntimeError):
    """Too many acquisition attempts for the resource; the circuit is open."""


class IncidentNotVerifiableError(RuntimeError):
    """An incident cannot transition to VERIFYING because it is not OPEN."""


class FencingTokenInvalidError(RuntimeError):
    """The presented fencing token is not active or does not exist."""


@dataclass(frozen=True)
class OutboxClaim:
    """A claimed pending outbox event, held under FOR UPDATE SKIP LOCKED."""

    id: uuid_module.UUID
    tenant_id: str
    aggregate: str
    aggregate_id: uuid_module.UUID
    type: str
    payload: dict
    status: str
    created_at: datetime


class ITSMRepository:
    """Tenant-scoped repository over the agentic-itsm schema."""

    def __init__(self, pool: TenantScopedPool) -> None:
        self._pool = pool

    # ------------------------------------------------------------------ ingest

    async def ingest_or_deduplicate_incident(
        self,
        *,
        tenant_id: str,
        fingerprint: str,
        summary: str,
        summary_bounded: str,
        actor: str,
        idempotency_key: str,
    ) -> tuple[dict, bool]:
        """Insert an incident unless an active fingerprint already exists for the tenant.

        Returns ``(incident, created)``. When ``created`` is ``False`` the incident
        already existed and no audit or outbox events are emitted, making re-ingest
        idempotent on the ``(tenant_id, fingerprint)`` key.
        """
        async with self._pool.tenant_tx(tenant_id) as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO incidents
                    (tenant_id, fingerprint, status, summary, summary_bounded, recent_actions)
                VALUES ($1, $2, 'OPEN', $3, $4, 0)
                ON CONFLICT (tenant_id, fingerprint) DO NOTHING
                RETURNING id, tenant_id, fingerprint, status, summary, summary_bounded,
                          recent_actions, created_at, updated_at
                """,
                tenant_id,
                fingerprint,
                summary,
                summary_bounded,
            )
            if row is None:
                return {"duplicate": True}, False

            incident = dict(row)

            # Idempotency request-hash protection for the ingest request.
            request_sha256 = _compute_request_sha256(
                {
                    "tenant_id": tenant_id,
                    "fingerprint": fingerprint,
                    "summary": summary,
                    "summary_bounded": summary_bounded,
                    "actor": actor,
                    "idempotency_key": idempotency_key,
                }
            )

            existing_hash = await conn.fetchval(
                """
                SELECT request_sha256 FROM audit_events
                WHERE tenant_id = $1 AND idempotency_key = $2
                """,
                tenant_id,
                idempotency_key,
            )
            if (
                existing_hash is not None
                and existing_hash != request_sha256
            ):
                raise ITSMProblemDetailError(
                    status_code=422,
                    title="Idempotency payload mismatch",
                    detail=(
                        f"idempotency_key {idempotency_key} was previously used "
                        "with a different request payload"
                    ),
                    error_code=ITSMErrorCode.IDEMPOTENCY_PAYLOAD_MISMATCH,
                )

            await conn.execute(
                """
                INSERT INTO audit_events
                    (tenant_id, idempotency_key, actor, action, payload, request_sha256)
                VALUES ($1, $2, $3, 'incident.ingested', $4::jsonb, $5)
                ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                """,
                tenant_id,
                idempotency_key,
                actor,
                json.dumps({"fingerprint": fingerprint, "incident_id": str(incident["id"])}),
                request_sha256,
            )
            await conn.execute(
                """
                INSERT INTO outbox_events
                    (tenant_id, aggregate, aggregate_id, type, payload, status)
                VALUES ($1, 'incident', $2, 'agent.triage.requested', $3::jsonb, 'PENDING')
                """,
                tenant_id,
                incident["id"],
                json.dumps(
                    {
                        "incident_id": str(incident["id"]),
                        "fingerprint": fingerprint,
                        "action": "ingested",
                    }
                ),
            )
        return incident, True

    # ------------------------------------------------------------ leases

    async def acquire_resource_lease(
        self,
        request: AcquireLeaseRequest,
        *,
        max_attempts: int = MAX_LEASE_ATTEMPTS,
    ) -> LeaseGrantResponse | None:
        """Acquire an exclusive, fenced resource lease.

        Returns the grant on success, or ``None`` when another transaction won the
        active-lease race (``UniqueViolationError`` on the partial unique index).
        Raises :class:`LeaseRBACError` or :class:`LeaseCircuitBreakerError` when the
        caller is not permitted or the circuit is open.
        """
        async with self._pool.tenant_tx(request.tenant_id) as conn:
            if request.role not in LEASE_ACQUIRABLE_ROLES:
                raise LeaseRBACError(
                    f"role {request.role!r} is not permitted to acquire resource leases"
                )

            # Idempotency request-hash protection: compute the SHA-256 of the
            # normalized request payload and reject if the same idempotency_key
            # was previously used with a different payload.
            request_sha256 = _compute_request_sha256(
                {
                    "tenant_id": request.tenant_id,
                    "resource_id": request.resource_id,
                    "holder": request.holder,
                    "role": request.role.value,
                    "idempotency_key": request.idempotency_key,
                    "ttl_seconds": request.ttl_seconds,
                }
            )

            existing_hash = await conn.fetchval(
                """
                SELECT request_sha256 FROM audit_events
                WHERE tenant_id = $1 AND idempotency_key = $2
                """,
                request.tenant_id,
                request.idempotency_key,
            )
            if (
                existing_hash is not None
                and existing_hash != request_sha256
            ):
                raise ITSMProblemDetailError(
                    status_code=422,
                    title="Idempotency payload mismatch",
                    detail=(
                        f"idempotency_key {request.idempotency_key} was "
                        "previously used with a different request payload"
                    ),
                    error_code=ITSMErrorCode.IDEMPOTENCY_PAYLOAD_MISMATCH,
                )

            # Idempotency: return the existing active, unexpired grant for this
            # resource. An expired-but-not-yet-released lease is not returned here;
            # it is cleaned up below so a fresh grant can be issued.
            existing = await conn.fetchrow(
                """
                SELECT id, tenant_id, resource_id, holder, fencing_token,
                       lease_fencing_seq, acquired_at, expires_at
                FROM resource_leases
                WHERE tenant_id = $1 AND resource_id = $2 AND released_at IS NULL
                  AND expires_at > now()
                """,
                request.tenant_id,
                request.resource_id,
            )
            if existing is not None:
                return self._to_grant(existing)

            # Circuit breaker: refuse once attempts reach the limit.
            attempts = await conn.fetchval(
                "SELECT count(*) FROM resource_leases WHERE resource_id = $1",
                request.resource_id,
            )
            if attempts is not None and attempts >= max_attempts:
                raise LeaseCircuitBreakerError(
                    f"resource {request.resource_id!r} has {attempts} attempts "
                    f">= {max_attempts}; circuit open"
                )

            # Expired lease cleanup: mark expired active leases as released so they
            # no longer block the active-lease partial index. Uses UPDATE (the DML
            # privilege granted to itsm_app) rather than DELETE so the grant stays
            # least-privilege (SELECT, INSERT, UPDATE) per the deployment spec.
            await conn.execute(
                """
                UPDATE resource_leases
                SET released_at = now()
                WHERE expires_at < now() AND released_at IS NULL
                """
            )

            # Monotonic fencing token from the dedicated sequence.
            fencing_token = await conn.fetchval(
                "SELECT nextval('resource_leases_lease_fencing_seq')"
            )
            expires_at = datetime.now(UTC) + timedelta(
                seconds=request.ttl_seconds
            )

            try:
                row = await conn.fetchrow(
                    """
                    INSERT INTO resource_leases
                        (tenant_id, resource_id, holder, fencing_token,
                         lease_fencing_seq, expires_at)
                    VALUES ($1, $2, $3, $4, $4, $5)
                    RETURNING id, tenant_id, resource_id, holder, fencing_token,
                              lease_fencing_seq, acquired_at, expires_at
                    """,
                    request.tenant_id,
                    request.resource_id,
                    request.holder,
                    fencing_token,
                    expires_at,
                )
            except asyncpg.UniqueViolationError:
                # Another transaction inserted the active lease first.
                return None

            await conn.execute(
                """
                INSERT INTO audit_events
                    (tenant_id, idempotency_key, actor, action, payload, request_sha256)
                VALUES ($1, $2, $3, 'resource.lease.acquired', $4::jsonb, $5)
                ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                """,
                request.tenant_id,
                request.idempotency_key,
                request.holder,
                json.dumps({
                    "resource_id": request.resource_id,
                    "fencing_token": fencing_token,
                    "holder": request.holder,
                }),
                request_sha256,
            )
        return self._to_grant(row)

    async def validate_fencing_token(
        self,
        *,
        tenant_id: str,
        resource_id: str,
        fencing_token: int,
    ) -> bool:
        """Return True iff an active, unexpired lease holds ``fencing_token``."""
        async with self._pool.tenant_tx(tenant_id) as conn:
            row = await conn.fetchrow(
                """
                SELECT 1 FROM resource_leases
                WHERE tenant_id = $1 AND resource_id = $2 AND fencing_token = $3
                  AND released_at IS NULL AND expires_at > now()
                """,
                tenant_id,
                resource_id,
                fencing_token,
            )
        return row is not None

    # ------------------------------------------------------- hypothesis / verify

    async def record_hypothesis_and_submit_verification(
        self,
        *,
        tenant_id: str,
        incident_id: uuid_module.UUID,
        actor: str,
        idempotency_key: str,
        fencing_token: int | None = None,
        probe: dict | None = None,
    ) -> None:
        """Guard an OPEN incident into VERIFYING and request control-plane verification.

        Raises :class:`IncidentNotVerifiableError` when the incident is not OPEN
        (idempotent re-submission is rejected rather than silently duplicated).
        """
        async with self._pool.tenant_tx(tenant_id) as conn:
            updated = await conn.fetchval(
                """
                UPDATE incidents
                SET status = 'VERIFYING', updated_at = now()
                WHERE id = $1 AND tenant_id = $2 AND status = 'OPEN'
                RETURNING id
                """,
                incident_id,
                tenant_id,
            )
            if updated is None:
                raise IncidentNotVerifiableError(
                    f"incident {incident_id} is not OPEN and cannot be verified"
                )

            # Idempotency request-hash protection for the hypothesis submission.
            request_sha256 = _compute_request_sha256(
                {
                    "tenant_id": tenant_id,
                    "incident_id": str(incident_id),
                    "actor": actor,
                    "idempotency_key": idempotency_key,
                    "fencing_token": fencing_token,
                }
            )

            existing_hash = await conn.fetchval(
                """
                SELECT request_sha256 FROM audit_events
                WHERE tenant_id = $1 AND idempotency_key = $2
                """,
                tenant_id,
                idempotency_key,
            )
            if (
                existing_hash is not None
                and existing_hash != request_sha256
            ):
                raise ITSMProblemDetailError(
                    status_code=422,
                    title="Idempotency payload mismatch",
                    detail=(
                        f"idempotency_key {idempotency_key} was previously used "
                        "with a different request payload"
                    ),
                    error_code=ITSMErrorCode.IDEMPOTENCY_PAYLOAD_MISMATCH,
                )

            await conn.execute(
                """
                INSERT INTO audit_events
                    (tenant_id, idempotency_key, actor, action, payload, request_sha256)
                VALUES ($1, $2, $3, 'incident.hypothesis.recorded', $4::jsonb, $5)
                ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                """,
                tenant_id,
                idempotency_key,
                actor,
                json.dumps({"incident_id": str(incident_id), "status": "VERIFYING"}),
                request_sha256,
            )
            await conn.execute(
                """
                INSERT INTO outbox_events
                    (tenant_id, aggregate, aggregate_id, type, payload, status)
                VALUES ($1, 'incident', $2, 'controlplane.verification.requested',
                        $3::jsonb, 'PENDING')
                """,
                tenant_id,
                incident_id,
                json.dumps(
                    {
                        "incident_id": str(incident_id),
                        "action": "verification.requested",
                        "fencing_token": fencing_token,
                        "probe": probe,
                    }
                ),
            )

    # --------------------------------------------------- verification outcome

    async def complete_verification_result(
        self,
        *,
        tenant_id: str,
        incident_id: uuid_module.UUID,
        fencing_token: int,
        passed: bool,
        probe_output: str,
        idempotency_key: str,
        max_attempts: int = MAX_LEASE_ATTEMPTS,
    ) -> dict:
        """Atomically finalize a verification and release the fenced lease.

        Releases the active lease identified by ``fencing_token``, then:

        * ``passed=True``: transitions ``VERIFYING`` -> ``CLOSED`` and records an
          audit event.
        * ``passed=False``: increments ``attempt_count``; if it reaches
          ``max_attempts`` transitions to ``ESCALATED`` and emits a
          ``human.escalation`` outbox event, otherwise transitions back to
          ``INVESTIGATING`` and emits ``agent.triage.requested``.

        Returns a dict describing the outcome. Raises
        :class:`FencingTokenInvalidError` when the token is not active and
        :class:`IncidentNotVerifiableError` when the incident is not in
        ``VERIFYING``.
        """
        async with self._pool.tenant_tx(tenant_id) as conn:
            # 1. The fencing token must be active and unexpired.
            valid = await conn.fetchval(
                """
                SELECT 1 FROM resource_leases
                WHERE tenant_id = $1 AND fencing_token = $2
                  AND released_at IS NULL AND expires_at > now()
                """,
                tenant_id,
                fencing_token,
            )
            if not valid:
                raise FencingTokenInvalidError(
                    f"fencing token {fencing_token} is not active for tenant {tenant_id}"
                )

            # 2. Release the active lease identified by the fencing token.
            await conn.execute(
                """
                UPDATE resource_leases
                SET released_at = now()
                WHERE tenant_id = $1 AND fencing_token = $2 AND released_at IS NULL
                """,
                tenant_id,
                fencing_token,
            )

            if passed:
                updated = await conn.fetchval(
                    """
                    UPDATE incidents
                    SET status = 'CLOSED', updated_at = now()
                    WHERE id = $1 AND tenant_id = $2 AND status = 'VERIFYING'
                    RETURNING id
                    """,
                    incident_id,
                    tenant_id,
                )
                if updated is None:
                    raise IncidentNotVerifiableError(
                        f"incident {incident_id} is not VERIFYING and cannot be closed"
                    )
                await conn.execute(
                    """
                    INSERT INTO audit_events
                        (tenant_id, idempotency_key, actor, action, payload)
                    VALUES ($1, $2, $3, 'incident.verification.completed', $4::jsonb)
                    ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                    """,
                    tenant_id,
                    idempotency_key,
                    "controlplane.verifier",
                    json.dumps(
                        {
                            "incident_id": str(incident_id),
                            "fencing_token": fencing_token,
                            "probe_output": probe_output,
                            "result": "passed",
                        }
                    ),
                )
                return {"status": "CLOSED", "lease_released": True}

            # 3. Failed probe: count the attempt and branch on the circuit.
            row = await conn.fetchrow(
                """
                UPDATE incidents
                SET attempt_count = attempt_count + 1, updated_at = now()
                WHERE id = $1 AND tenant_id = $2
                RETURNING attempt_count
                """,
                incident_id,
                tenant_id,
            )
            if row is None:
                raise IncidentNotVerifiableError(
                    f"incident {incident_id} does not exist and cannot be verified"
                )
            attempts = int(row["attempt_count"])

            if attempts >= max_attempts:
                await conn.fetchval(
                    """
                    UPDATE incidents
                    SET status = 'ESCALATED', updated_at = now()
                    WHERE id = $1 AND tenant_id = $2 AND status != 'ESCALATED'
                    RETURNING id
                    """,
                    incident_id,
                    tenant_id,
                )
                await conn.execute(
                    """
                    INSERT INTO audit_events
                        (tenant_id, idempotency_key, actor, action, payload)
                    VALUES ($1, $2, $3, 'incident.verification.escalated', $4::jsonb)
                    ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                    """,
                    tenant_id,
                    idempotency_key,
                    "controlplane.verifier",
                    json.dumps(
                        {
                            "incident_id": str(incident_id),
                            "attempts": attempts,
                            "probe_output": probe_output,
                            "result": "escalated",
                        }
                    ),
                )
                await conn.execute(
                    """
                    INSERT INTO outbox_events
                        (tenant_id, aggregate, aggregate_id, type, payload, status)
                    VALUES ($1, 'incident', $2, 'human.escalation',
                            $3::jsonb, 'PENDING')
                    """,
                    tenant_id,
                    incident_id,
                    json.dumps(
                        {
                            "incident_id": str(incident_id),
                            "attempts": attempts,
                            "probe_output": probe_output,
                            "result": "escalated",
                        }
                    ),
                )
                return {"status": "ESCALATED", "attempts": attempts, "lease_released": True}

            await conn.fetchval(
                """
                UPDATE incidents
                SET status = 'INVESTIGATING', updated_at = now()
                WHERE id = $1 AND tenant_id = $2
                RETURNING id
                """,
                incident_id,
                tenant_id,
            )
            await conn.execute(
                """
                INSERT INTO audit_events
                    (tenant_id, idempotency_key, actor, action, payload)
                VALUES ($1, $2, $3, 'incident.verification.failed', $4::jsonb)
                ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                """,
                tenant_id,
                idempotency_key,
                "controlplane.verifier",
                json.dumps(
                    {
                        "incident_id": str(incident_id),
                        "attempts": attempts,
                        "probe_output": probe_output,
                        "result": "failed",
                    }
                ),
            )
            await conn.execute(
                """
                INSERT INTO outbox_events
                    (tenant_id, aggregate, aggregate_id, type, payload, status)
                VALUES ($1, 'incident', $2, 'agent.triage.requested',
                        $3::jsonb, 'PENDING')
                """,
                tenant_id,
                incident_id,
                json.dumps(
                    {
                        "incident_id": str(incident_id),
                        "attempts": attempts,
                        "probe_output": probe_output,
                        "result": "failed",
                    }
                ),
            )
            return {"status": "INVESTIGATING", "attempts": attempts, "lease_released": True}

    # -------------------------------------------------------- projections

    async def get_bounded_incident_projection(
        self,
        *,
        tenant_id: str,
        incident_id: uuid_module.UUID,
    ) -> BoundedIncidentProjection | None:
        """Return a token-capped projection plus the last 5 audit events."""
        async with self._pool.tenant_tx(tenant_id) as conn:
            row = await conn.fetchrow(
                """
                SELECT id, tenant_id, status, fingerprint, summary_bounded,
                       recent_actions
                FROM incidents
                WHERE id = $1 AND tenant_id = $2
                """,
                incident_id,
                tenant_id,
            )
            if row is None:
                return None

            audits = await conn.fetch(
                """
                SELECT created_at FROM audit_events
                WHERE tenant_id = $1
                ORDER BY created_at DESC
                LIMIT 5
                """,
                tenant_id,
            )
            last_audit_at = audits[0]["created_at"] if audits else None

        return BoundedIncidentProjection(
            incident_id=row["id"],
            tenant_id=row["tenant_id"],
            status=IncidentStatus(row["status"]),
            fingerprint=row["fingerprint"],
            summary_bounded=row["summary_bounded"],
            recent_actions=min(int(row["recent_actions"]), 5),
            last_audit_at=last_audit_at,
        )

    async def list_incidents_by_statuses(
        self,
        *,
        tenant_id: str,
        statuses: list[IncidentStatus],
        limit: int = 25,
    ) -> list[BoundedIncidentProjection]:
        """Return bounded projections for incidents in the allowlisted statuses.

        Backed by ``idx_incidents_tenant_status`` (tenant_id, status). RLS-scoped
        so only the caller's tenant slice is visible. `last_audit_at` is left
        unset because audit_events carries no incident foreign key; the detail
        projection (:meth:`get_bounded_incident_projection`) carries audit trails.
        """
        if not statuses:
            return []
        async with self._pool.tenant_tx(tenant_id) as conn:
            rows = await conn.fetch(
                """
                SELECT id, tenant_id, status, fingerprint, summary_bounded,
                       recent_actions
                FROM incidents
                WHERE tenant_id = $1 AND status = ANY($2::text[])
                ORDER BY updated_at DESC
                LIMIT $3
                """,
                tenant_id,
                [s.value for s in statuses],
                limit,
            )
        return [
            BoundedIncidentProjection(
                incident_id=row["id"],
                tenant_id=row["tenant_id"],
                status=IncidentStatus(row["status"]),
                fingerprint=row["fingerprint"],
                summary_bounded=row["summary_bounded"],
                recent_actions=min(int(row["recent_actions"]), 5),
                last_audit_at=None,
            )
            for row in rows
        ]

    # ----------------------------------------------------------- escalation

    async def escalate_incident(
        self,
        *,
        tenant_id: str,
        incident_id: uuid_module.UUID,
        actor: str,
        idempotency_key: str,
        summary_bounded: str,
    ) -> None:
        """Transition an OPEN incident to ESCALATED and emit ``human.escalation``.

        Idempotent: re-submission with the same ``idempotency_key`` is a no-op
        once the audit event exists. Raises :class:`IncidentNotVerifiableError`
        when the incident is not OPEN.
        """
        async with self._pool.tenant_tx(tenant_id) as conn:
            updated = await conn.fetchval(
                """
                UPDATE incidents
                SET status = 'ESCALATED', updated_at = now()
                WHERE id = $1 AND tenant_id = $2 AND status = 'OPEN'
                RETURNING id
                """,
                incident_id,
                tenant_id,
            )
            if updated is None:
                raise IncidentNotVerifiableError(
                    f"incident {incident_id} is not OPEN and cannot be escalated"
                )

            request_sha256 = _compute_request_sha256(
                {
                    "tenant_id": tenant_id,
                    "incident_id": str(incident_id),
                    "actor": actor,
                    "idempotency_key": idempotency_key,
                }
            )

            existing_hash = await conn.fetchval(
                """
                SELECT request_sha256 FROM audit_events
                WHERE tenant_id = $1 AND idempotency_key = $2
                """,
                tenant_id,
                idempotency_key,
            )
            if (
                existing_hash is not None
                and existing_hash != request_sha256
            ):
                raise ITSMProblemDetailError(
                    status_code=422,
                    title="Idempotency payload mismatch",
                    detail=(
                        f"idempotency_key {idempotency_key} was previously used "
                        "with a different request payload"
                    ),
                    error_code=ITSMErrorCode.IDEMPOTENCY_PAYLOAD_MISMATCH,
                )

            await conn.execute(
                """
                INSERT INTO audit_events
                    (tenant_id, idempotency_key, actor, action, payload, request_sha256)
                VALUES ($1, $2, $3, 'incident.escalated', $4::jsonb, $5)
                ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                """,
                tenant_id,
                idempotency_key,
                actor,
                json.dumps(
                    {
                        "incident_id": str(incident_id),
                        "status": "ESCALATED",
                        "summary_bounded": summary_bounded,
                    }
                ),
                request_sha256,
            )
            await conn.execute(
                """
                INSERT INTO outbox_events
                    (tenant_id, aggregate, aggregate_id, type, payload, status)
                VALUES ($1, 'incident', $2, 'human.escalation',
                        $3::jsonb, 'PENDING')
                """,
                tenant_id,
                incident_id,
                json.dumps(
                    {
                        "incident_id": str(incident_id),
                        "action": "escalated",
                        "summary_bounded": summary_bounded,
                    }
                ),
            )

    async def approve_escalated_incident(
        self,
        *,
        tenant_id: str,
        incident_id: uuid_module.UUID,
        operator_id: str,
        operator_note: str,
        extra_attempts: int,
        idempotency_key: str,
    ) -> None:
        """Approve an ESCALATED incident: resume triage and request agent triage.

        Guarded transition: requires current status ``== 'ESCALATED'``. Increments
        ``attempt_count`` by ``extra_attempts``, appends scrubbed operator guidance
        to ``summary_bounded`` (capped at 2400 chars), transitions status to
        ``DETECTED``, writes an audit event
        (``actor_agent_id=f"human:{operator_id}"``, ``actor_role="approver"``) and
        inserts an ``agent.triage.requested`` outbox event -- all in one transaction.
        """
        actor = f"human:{operator_id}"
        scrubbed_note = scrub_text(operator_note)
        request_sha256 = _compute_request_sha256(
            {
                "tenant_id": tenant_id,
                "incident_id": str(incident_id),
                "operator_id": operator_id,
                "operator_note": scrubbed_note,
                "extra_attempts": extra_attempts,
                "idempotency_key": idempotency_key,
                "action": "human.approve",
            }
        )
        async with self._pool.tenant_tx(tenant_id) as conn:
            # Guarded transition: only an ESCALATED incident can be approved.
            updated = await conn.fetchrow(
                """
                UPDATE incidents
                SET attempt_count = attempt_count + $3,
                    status = 'DETECTED',
                    summary_bounded = CASE
                        WHEN char_length($4) > 0 THEN
                            left(coalesce(summary_bounded, '') || ' ' || $4, 2400)
                        ELSE summary_bounded
                    END,
                    updated_at = now()
                WHERE id = $1 AND tenant_id = $2 AND status = 'ESCALATED'
                RETURNING id
                """,
                incident_id,
                tenant_id,
                extra_attempts,
                scrubbed_note,
            )
            if updated is None:
                raise ITSMProblemDetailError(
                    status_code=409,
                    title="Invalid state transition",
                    detail=f"incident {incident_id} is not ESCALATED and cannot be approved",
                    error_code=ITSMErrorCode.INVALID_STATE_TRANSITION,
                )

            # Idempotency request-hash protection.
            existing_hash = await conn.fetchval(
                """
                SELECT request_sha256 FROM audit_events
                WHERE tenant_id = $1 AND idempotency_key = $2
                """,
                tenant_id,
                idempotency_key,
            )
            if (
                existing_hash is not None
                and existing_hash != request_sha256
            ):
                raise ITSMProblemDetailError(
                    status_code=422,
                    title="Idempotency payload mismatch",
                    detail=(
                        f"idempotency_key {idempotency_key} was previously used "
                        "with a different request payload"
                    ),
                    error_code=ITSMErrorCode.IDEMPOTENCY_PAYLOAD_MISMATCH,
                )

            await conn.execute(
                """
                INSERT INTO audit_events
                    (tenant_id, idempotency_key, actor, action, payload,
                     request_sha256, actor_agent_id, actor_role)
                VALUES ($1, $2, $3, 'incident.human.approved', $4::jsonb, $5,
                        $6, $7)
                ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                """,
                tenant_id,
                idempotency_key,
                actor,
                json.dumps(
                    scrub_dict(
                        {
                            "incident_id": str(incident_id),
                            "action": "human.approved",
                            "operator_note": scrubbed_note,
                            "extra_attempts": extra_attempts,
                            "status": "DETECTED",
                        }
                    )
                ),
                request_sha256,
                actor,
                "approver",
            )
            await conn.execute(
                """
                INSERT INTO outbox_events
                    (tenant_id, aggregate, aggregate_id, type, payload, status)
                VALUES ($1, 'incident', $2, 'agent.triage.requested',
                        $3::jsonb, 'PENDING')
                """,
                tenant_id,
                incident_id,
                json.dumps(
                    {
                        "incident_id": str(incident_id),
                        "action": "human.approved",
                        "status": "DETECTED",
                    }
                ),
            )

    async def deny_and_close_incident(
        self,
        *,
        tenant_id: str,
        incident_id: uuid_module.UUID,
        operator_id: str,
        denial_reason: str,
        idempotency_key: str,
    ) -> None:
        """Deny and close an incident.

        Guarded transition: requires current status in
        ``('ESCALATED', 'DETECTED', 'INVESTIGATING')``. Releases any active lease
        (``released_at = now()``), transitions status to ``CLOSED``, and writes an
        audit event (``actor_agent_id=f"human:{operator_id}"``,
        ``actor_role="approver"``) -- all in one transaction.
        """
        actor = f"human:{operator_id}"
        scrubbed_reason = scrub_text(denial_reason)
        request_sha256 = _compute_request_sha256(
            {
                "tenant_id": tenant_id,
                "incident_id": str(incident_id),
                "operator_id": operator_id,
                "denial_reason": scrubbed_reason,
                "idempotency_key": idempotency_key,
                "action": "human.deny",
            }
        )
        async with self._pool.tenant_tx(tenant_id) as conn:
            # Guarded transition: only an open-and-being-worked incident can be denied.
            updated = await conn.fetchval(
                """
                UPDATE incidents
                SET status = 'CLOSED', updated_at = now()
                WHERE id = $1 AND tenant_id = $2
                  AND status IN ('ESCALATED', 'DETECTED', 'INVESTIGATING')
                RETURNING id
                """,
                incident_id,
                tenant_id,
            )
            if updated is None:
                raise ITSMProblemDetailError(
                    status_code=409,
                    title="Invalid state transition",
                    detail=(
                        f"incident {incident_id} is not in a deniable state "
                        "and cannot be closed"
                    ),
                    error_code=ITSMErrorCode.INVALID_STATE_TRANSITION,
                )

            # Release any active lease held for this tenant.
            await conn.execute(
                """
                UPDATE resource_leases
                SET released_at = now()
                WHERE tenant_id = $1 AND released_at IS NULL
                  AND expires_at > now()
                """,
                tenant_id,
            )

            # Idempotency request-hash protection.
            existing_hash = await conn.fetchval(
                """
                SELECT request_sha256 FROM audit_events
                WHERE tenant_id = $1 AND idempotency_key = $2
                """,
                tenant_id,
                idempotency_key,
            )
            if (
                existing_hash is not None
                and existing_hash != request_sha256
            ):
                raise ITSMProblemDetailError(
                    status_code=422,
                    title="Idempotency payload mismatch",
                    detail=(
                        f"idempotency_key {idempotency_key} was previously used "
                        "with a different request payload"
                    ),
                    error_code=ITSMErrorCode.IDEMPOTENCY_PAYLOAD_MISMATCH,
                )

            await conn.execute(
                """
                INSERT INTO audit_events
                    (tenant_id, idempotency_key, actor, action, payload,
                     request_sha256, actor_agent_id, actor_role)
                VALUES ($1, $2, $3, 'incident.human.denied', $4::jsonb, $5,
                        $6, $7)
                ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                """,
                tenant_id,
                idempotency_key,
                actor,
                json.dumps(
                    scrub_dict(
                        {
                            "incident_id": str(incident_id),
                            "action": "human.denied",
                            "denial_reason": scrubbed_reason,
                            "status": "CLOSED",
                        }
                    )
                ),
                request_sha256,
                actor,
                "approver",
            )

    # ------------------------------------------------------ outbox polling

    async def claim_pending_outbox_batch(
        self,
        *,
        tenant_id: str,
        batch_size: int = 50,
    ) -> list[OutboxClaim]:
        """Claim a batch of pending outbox events with FOR UPDATE SKIP LOCKED.

        Rows are ordered by creation time and locked until the transaction commits,
        so concurrent pollers never claim the same event.
        """
        async with self._pool.tenant_tx(tenant_id) as conn:
            rows = await conn.fetch(
                """
                SELECT id, tenant_id, aggregate, aggregate_id, type, payload,
                       status, created_at
                FROM outbox_events
                WHERE tenant_id = $1 AND status = 'PENDING'
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED
                LIMIT $2
                """,
                tenant_id,
                batch_size,
            )
        return [self._to_outbox_claim(row) for row in rows]

    async def claim_pending_outbox_batch_system(
        self,
        *,
        batch_size: int = 50,
    ) -> list[OutboxClaim]:
        """Claim pending outbox events across all tenants (system worker).

        Uses :meth:`TenantScopedPool.system_outbox_tx` so the claim is not scoped
        to a single tenant. Intended for the trusted verification worker role
        (``itsm_verifier`` with ``BYPASSRLS``), which is the only caller that
        may read outbox events outside its own tenant slice.
        """
        async with self._pool.system_outbox_tx() as conn:
            rows = await conn.fetch(
                """
                SELECT id, tenant_id, aggregate, aggregate_id, type, payload,
                       status, created_at
                FROM outbox_events
                WHERE status = 'PENDING'
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED
                LIMIT $1
                """,
                batch_size,
            )
        return [self._to_outbox_claim(row) for row in rows]

    async def acknowledge_outbox_event(self, *, outbox_id: uuid_module.UUID) -> None:
        """Mark an outbox event as published so it is not re-claimed."""
        async with self._pool.system_outbox_tx() as conn:
            await conn.execute(
                """
                UPDATE outbox_events
                SET status = 'PUBLISHED', published_at = now()
                WHERE id = $1 AND status = 'PENDING'
                """,
                outbox_id,
            )

    async def get_controlplane_metrics_snapshot(self, *, tenant_id: str) -> dict[str, object]:
        """RLS-scoped aggregate metrics snapshot for the operator console.

        Returns incident counts by status, active lease counts by action_scope,
        outbox counts by (topic, status), and the latest fencing token sequence
        value. All queries are bounded by the caller's tenant slice via RLS.
        """
        async with self._pool.tenant_tx(tenant_id) as conn:
            incident_rows = await conn.fetch(
                """
                SELECT status, count(*) AS count
                FROM incidents
                WHERE tenant_id = $1
                GROUP BY status
                """,
                tenant_id,
            )
            lease_rows = await conn.fetch(
                """
                SELECT action_scope, count(*) AS count
                FROM resource_leases
                WHERE tenant_id = $1 AND released_at IS NULL AND expires_at > now()
                GROUP BY action_scope
                """,
                tenant_id,
            )
            outbox_rows = await conn.fetch(
                """
                SELECT type, status, count(*) AS count
                FROM outbox_events
                WHERE tenant_id = $1
                GROUP BY type, status
                """,
                tenant_id,
            )
            # Verification outcomes are recorded durably in audit_events by the
            # verifier (actor="controlplane.verifier") with actions
            # incident.verification.completed / .failed / .escalated and
            # payload {"result": "passed|failed|escalated"}. Idempotency keys make
            # re-submission a no-op, so grouping here counts each outcome exactly
            # once regardless of which OS process wrote it or how often /metrics
            # is scraped. Human console denials (action incident.human.denied) are
            # excluded by the action filter so they never inflate the counter.
            verification_rows = await conn.fetch(
                """
                SELECT (payload->>'result') AS result, count(*) AS count
                FROM audit_events
                WHERE tenant_id = $1
                  AND action IN (
                      'incident.verification.completed',
                      'incident.verification.failed',
                      'incident.verification.escalated'
                  )
                GROUP BY payload->>'result'
                """,
                tenant_id,
            )
            fencing_latest = await conn.fetchval(
                "SELECT last_value FROM resource_leases_lease_fencing_seq"
            )
        return {
            "incidents_by_status": {
                row["status"]: int(row["count"]) for row in incident_rows
            },
            "active_leases": {
                (row["action_scope"] or "unset"): int(row["count"]) for row in lease_rows
            },
            "outbox_events": {
                row["type"]: {row["status"]: int(row["count"])}
                for row in outbox_rows
            },
            "fencing_token_latest": int(fencing_latest) if fencing_latest is not None else 0,
            "verification_outcomes": {
                row["result"]: int(row["count"]) for row in verification_rows
            },
        }

    # ------------------------------------------------------------------- helpers

    @staticmethod
    def _to_grant(row: asyncpg.Record) -> LeaseGrantResponse:
        return LeaseGrantResponse(
            lease_id=row["id"],
            tenant_id=row["tenant_id"],
            resource_id=row["resource_id"],
            holder=row["holder"],
            fencing_token=int(row["fencing_token"]),
            lease_fencing_seq=int(row["lease_fencing_seq"]),
            acquired_at=row["acquired_at"],
            expires_at=row["expires_at"],
        )

    @staticmethod
    def _to_outbox_claim(row: asyncpg.Record) -> OutboxClaim:
        return OutboxClaim(
            id=row["id"],
            tenant_id=row["tenant_id"],
            aggregate=row["aggregate"],
            aggregate_id=row["aggregate_id"],
            type=row["type"],
            payload=row["payload"],
            status=row["status"],
            created_at=row["created_at"],
        )
