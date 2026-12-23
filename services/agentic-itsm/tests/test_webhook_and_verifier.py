"""Unit tests for the Alertmanager webhook and verification worker."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from agentic_itsm.config import Settings
from agentic_itsm.db.repository import OutboxClaim
from agentic_itsm.domain.models import IncidentStatus
from agentic_itsm.ingress.webhooks import (
    SEVERITY_MAP,
    AlertmanagerPayload,
    handle_alertmanager_webhook,
)
from agentic_itsm.worker.verifier import VerifierWorker


class FakeRepository:
    """In-memory double supporting webhook + verifier flows."""

    def __init__(self) -> None:
        self.incidents: dict[str, dict] = {}
        self.leases: dict[str, dict] = {}
        self.outbox: list[dict] = []
        self.audit: list[dict] = []
        self.published: set[UUID] = set()

    async def ingest_or_deduplicate_incident(
        self, *, tenant_id, fingerprint, summary, summary_bounded, actor, idempotency_key
    ):
        key = (tenant_id, fingerprint)
        if key in self.incidents:
            return self.incidents[key], False
        inc_id = str(uuid4())
        self.incidents[key] = {
            "id": inc_id,
            "tenant_id": tenant_id,
            "status": IncidentStatus.OPEN,
            "fingerprint": fingerprint,
            "summary": summary,
            "summary_bounded": summary_bounded,
            "attempt_count": 0,
        }
        return self.incidents[key], True

    async def claim_pending_outbox_batch_system(self, *, batch_size=50):
        return [
            OutboxClaim(
                id=UUID(e["id"]),
                tenant_id=e["tenant_id"],
                aggregate=e["aggregate"],
                aggregate_id=UUID(e["aggregate_id"]),
                type=e["type"],
                payload=e["payload"],
                status=e["status"],
                created_at=datetime.now(UTC),
            )
            for e in self.outbox
            if e["status"] == "PENDING"
        ][:batch_size]

    async def acknowledge_outbox_event(self, *, outbox_id):
        self.published.add(outbox_id)

    async def complete_verification_result(
        self,
        *,
        tenant_id,
        incident_id,
        fencing_token,
        passed,
        probe_output,
        idempotency_key,
        max_attempts=5,
    ):
        inc = self._find_incident(tenant_id, incident_id)
        if inc is None:
            from agentic_itsm.db.repository import IncidentNotVerifiableError

            raise IncidentNotVerifiableError(str(incident_id))
        # fencing token must be active
        if not self.leases.get(inc["resource_id"], {}).get("active"):
            from agentic_itsm.db.repository import FencingTokenInvalidError

            raise FencingTokenInvalidError(str(fencing_token))
        # release lease
        self.leases[inc["resource_id"]]["active"] = False
        if passed:
            inc["status"] = IncidentStatus.CLOSED
            self.audit.append((tenant_id, idempotency_key, "incident.verification.completed"))
            return {"status": "CLOSED", "lease_released": True}
        inc["attempt_count"] = inc.get("attempt_count", 0) + 1
        if inc["attempt_count"] >= max_attempts:
            inc["status"] = IncidentStatus.ESCALATED
            self.outbox.append(
                {
                    "id": str(uuid4()),
                    "tenant_id": tenant_id,
                    "aggregate": "incident",
                    "aggregate_id": incident_id,
                    "type": "human.escalation",
                    "payload": {},
                    "status": "PENDING",
                }
            )
            return {"status": "ESCALATED", "attempts": inc["attempt_count"], "lease_released": True}
        inc["status"] = IncidentStatus.INVESTIGATING
        self.outbox.append(
            {
                "id": str(uuid4()),
                "tenant_id": tenant_id,
                "aggregate": "incident",
                "aggregate_id": incident_id,
                "type": "agent.triage.requested",
                "payload": {},
                "status": "PENDING",
            }
        )
        return {"status": "INVESTIGATING", "attempts": inc["attempt_count"], "lease_released": True}

    def _find_incident(self, tenant_id, incident_id):
        for inc in self.incidents.values():
            if inc["id"] == str(incident_id) and inc["tenant_id"] == tenant_id:
                return inc
        return None

    def grant_lease(self, tenant_id, resource_id, fencing_token):
        self.leases[resource_id] = {"tenant_id": tenant_id, "active": True, "fencing_token": fencing_token}


@pytest.mark.asyncio
async def test_webhook_creates_and_deduplicates_incident() -> None:
    repo = FakeRepository()
    settings = Settings(
        itsm_pg_dsn="postgres://u:p@h/db",
        itsm_jwt_secret="s",
        itsm_webhook_bearer_token="webhook-token",
    )

    payload = AlertmanagerPayload(
        status="firing",
        receiver="itsm",
        alerts=[
            {
                "status": "firing",
                "labels": {"alertname": "HighCpu", "severity": "critical", "tenant_id": "tenant-a"},
                "annotations": {"summary": "CPU high Bearer token123 here"},
            }
        ],
    )

    class FakeRequest:
        def __init__(self, payload):
            self._payload = payload
            self.headers = {"authorization": "Bearer webhook-token"}

        async def json(self):
            return self._payload.model_dump()

    result1 = await handle_alertmanager_webhook(
        FakeRequest(payload), "Bearer webhook-token", settings, repo
    )
    assert result1["status"] == "accepted"
    assert result1["alerts"][0]["status"] == "ingested"
    assert result1["alerts"][0]["priority"] == "P1"
    assert "token123" not in str(result1)

    # Same fingerprint again -> duplicate, no new incident.
    result2 = await handle_alertmanager_webhook(
        FakeRequest(payload), "Bearer webhook-token", settings, repo
    )
    assert result2["alerts"][0]["status"] == "duplicate"

    # Wrong bearer token rejected.
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as excinfo:
        await handle_alertmanager_webhook(
            FakeRequest(payload), "Bearer wrong-token", settings, repo
        )
    assert excinfo.value.status_code == 401


def test_severity_mapping() -> None:
    assert SEVERITY_MAP["critical"] == "P1"
    assert SEVERITY_MAP["warning"] == "P2"
    assert SEVERITY_MAP["info"] == "P4"
    assert SEVERITY_MAP.get("unknown-severity", "P4") == "P4"


@pytest.mark.asyncio
async def test_complete_verification_passed_closes_and_releases_lease() -> None:
    repo = FakeRepository()
    inc_id = str(uuid4())
    repo.incidents[( "tenant-a", "fp-1")] = {
        "id": inc_id,
        "tenant_id": "tenant-a",
        "status": IncidentStatus.VERIFYING,
        "fingerprint": "fp-1",
        "summary": "s",
        "summary_bounded": "s",
        "attempt_count": 0,
        "resource_id": "res-1",
    }
    repo.grant_lease("tenant-a", "res-1", 7)

    outcome = await repo.complete_verification_result(
        tenant_id="tenant-a",
        incident_id=UUID(inc_id),
        fencing_token=7,
        passed=True,
        probe_output="all good",
        idempotency_key="k1",
    )
    assert outcome["status"] == "CLOSED"
    assert outcome["lease_released"] is True
    assert repo.leases["res-1"]["active"] is False
    inc = repo.incidents[("tenant-a", "fp-1")]
    assert inc["status"] == IncidentStatus.CLOSED


@pytest.mark.asyncio
async def test_complete_verification_failed_escalates_after_max_attempts() -> None:
    repo = FakeRepository()
    inc_id = str(uuid4())
    repo.incidents[("tenant-a", "fp-2")] = {
        "id": inc_id,
        "tenant_id": "tenant-a",
        "status": IncidentStatus.VERIFYING,
        "fingerprint": "fp-2",
        "summary": "s",
        "summary_bounded": "s",
        "attempt_count": 4,
        "resource_id": "res-2",
    }
    repo.grant_lease("tenant-a", "res-2", 9)

    # This is the 5th attempt -> ESCALATED.
    outcome = await repo.complete_verification_result(
        tenant_id="tenant-a",
        incident_id=UUID(inc_id),
        fencing_token=9,
        passed=False,
        probe_output="still failing",
        idempotency_key="k2",
        max_attempts=5,
    )
    assert outcome["status"] == "ESCALATED"
    assert outcome["attempts"] == 5
    escalations = [e for e in repo.outbox if e["type"] == "human.escalation"]
    assert len(escalations) == 1


@pytest.mark.asyncio
async def test_complete_verification_failed_retries_investigating() -> None:
    repo = FakeRepository()
    inc_id = str(uuid4())
    repo.incidents[("tenant-a", "fp-3")] = {
        "id": inc_id,
        "tenant_id": "tenant-a",
        "status": IncidentStatus.VERIFYING,
        "fingerprint": "fp-3",
        "summary": "s",
        "summary_bounded": "s",
        "attempt_count": 0,
        "resource_id": "res-3",
    }
    repo.grant_lease("tenant-a", "res-3", 4)

    outcome = await repo.complete_verification_result(
        tenant_id="tenant-a",
        incident_id=UUID(inc_id),
        fencing_token=4,
        passed=False,
        probe_output="failing",
        idempotency_key="k3",
        max_attempts=5,
    )
    assert outcome["status"] == "INVESTIGATING"
    assert outcome["attempts"] == 1
    triage = [e for e in repo.outbox if e["type"] == "agent.triage.requested"]
    assert len(triage) == 1


@pytest.mark.asyncio
async def test_verifier_worker_passes_and_closes(monkeypatch) -> None:
    repo = FakeRepository()
    inc_id = str(uuid4())
    repo.incidents[("tenant-a", "fp-4")] = {
        "id": inc_id,
        "tenant_id": "tenant-a",
        "status": IncidentStatus.VERIFYING,
        "fingerprint": "fp-4",
        "summary": "s",
        "summary_bounded": "s",
        "attempt_count": 0,
        "resource_id": "res-4",
    }
    repo.grant_lease("tenant-a", "res-4", 5)
    repo.outbox.append(
        {
            "id": str(uuid4()),
            "tenant_id": "tenant-a",
            "aggregate": "incident",
            "aggregate_id": inc_id,
            "type": "controlplane.verification.requested",
            "payload": {"incident_id": inc_id, "fencing_token": 5, "probe": {"kind": "http_health", "url": "http://example.test/up"}},
            "status": "PENDING",
        }
    )

    settings = Settings(
        itsm_pg_dsn="postgres://u:p@h/db",
        itsm_jwt_secret="s",
        itsm_webhook_bearer_token="w",
    )

    async def fake_probe(payload):
        return payload["probe"]["url"].endswith("/up")

    worker = VerifierWorker(
        settings=settings,
        repository=repo,
        execute_probe=fake_probe,
        poll_interval_seconds=0.01,
    )
    claimed = await worker.run_once()
    assert claimed == 1
    assert repo.incidents[("tenant-a", "fp-4")]["status"] == IncidentStatus.CLOSED
    assert repo.leases["res-4"]["active"] is False
    # The event was acknowledged.
    published_id = UUID(repo.outbox[0]["id"])
    assert published_id in repo.published
