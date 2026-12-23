"""Unit & integration tests for the autonomous triage & remediation worker.

Covers:

* LLM decision -> NOOP_OBSERVE: lease acquired, fencing token validated,
  hypothesis + verification probe submitted, verifier closes incident.
* LLM decision -> ESCALATE_HUMAN: incident transitions to ESCALATED and emits
  ``human.escalation``.
* Executor rejects stale fencing tokens and non-allowlisted target names.
* Diagnostic context is scrubbed and truncated below ``TRIAGE_MAX_CONTEXT_CHARS``.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest

from agentic_itsm.config import Settings
from agentic_itsm.db.repository import (
    FencingTokenInvalidError,
    IncidentNotVerifiableError,
    OutboxClaim,
)
from agentic_itsm.domain.models import (
    AcquireLeaseRequest,
    AgentRole,
    BoundedIncidentProjection,
    IncidentStatus,
    LeaseGrantResponse,
)
from agentic_itsm.security.scrubber import scrub_text
from agentic_itsm.worker.diagnostics import gather_bounded_diagnostics
from agentic_itsm.worker.executor import (
    RemediationAction,
    RemediationExecutor,
)
from agentic_itsm.worker.triager import TriagerWorker, _LlmDecision
from agentic_itsm.worker.verifier import VerifierWorker

# --------------------------------------------------------------------------- #
# Repository double
# --------------------------------------------------------------------------- #

class FakeRepository:
    """In-memory double supporting the triage + verifier closed loop."""

    def __init__(self) -> None:
        self.incidents: dict[str, dict] = {}
        self.leases: dict[str, dict] = {}
        self.outbox: list[dict] = []
        self.audit: list[dict] = []
        self.published: set[UUID] = set()
        self.submitted_verifications: list[dict] = []
        self.escalated: list[dict] = []
        self.validate_calls: list[tuple[str, str, int]] = []

    # -- incident projection ------------------------------------------------

    async def get_bounded_incident_projection(
        self, *, tenant_id: str, incident_id: UUID
    ) -> BoundedIncidentProjection | None:
        for inc in self.incidents.values():
            if inc["id"] == str(incident_id) and inc["tenant_id"] == tenant_id:
                return BoundedIncidentProjection(
                    incident_id=UUID(inc["id"]),
                    tenant_id=inc["tenant_id"],
                    status=IncidentStatus(inc["status"]),
                    fingerprint=inc["fingerprint"],
                    summary_bounded=inc["summary_bounded"],
                    recent_actions=inc.get("recent_actions", 0),
                    last_audit_at=None,
                )
        return None

    # -- outbox polling -----------------------------------------------------

    async def claim_pending_outbox_batch(
        self, *, tenant_id: str, batch_size: int = 50
    ) -> list[OutboxClaim]:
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
            if e["status"] == "PENDING" and e["tenant_id"] == tenant_id
        ][:batch_size]

    async def acknowledge_outbox_event(self, *, outbox_id: UUID) -> None:
        self.published.add(outbox_id)

    # -- leases / fencing ---------------------------------------------------

    async def acquire_resource_lease(
        self, request, *, max_attempts: int = 5
    ) -> LeaseGrantResponse | None:
        if request.role not in {
            AgentRole.TRIAGE,
            AgentRole.MIGRATOR,
            AgentRole.APP,
            AgentRole.REMEDIATOR,
        }:
            from agentic_itsm.db.repository import LeaseRBACError

            raise LeaseRBACError(request.role.value)
        existing = self.leases.get(request.resource_id)
        if existing and existing.get("active") and existing["expires_at"] > datetime.now(UTC):
            return LeaseGrantResponse(
                lease_id=existing["lease_id"],
                tenant_id=existing["tenant_id"],
                resource_id=existing["resource_id"],
                holder=existing["holder"],
                fencing_token=existing["fencing_token"],
                lease_fencing_seq=existing["lease_fencing_seq"],
                acquired_at=existing["acquired_at"],
                expires_at=existing["expires_at"],
            )
        token = len(self.leases) + 1
        lease_id = uuid4()
        now = datetime.now(UTC)
        grant = LeaseGrantResponse(
            lease_id=lease_id,
            tenant_id=request.tenant_id,
            resource_id=request.resource_id,
            holder=request.holder,
            fencing_token=token,
            lease_fencing_seq=token,
            acquired_at=now,
            expires_at=now + timedelta(seconds=request.ttl_seconds),
        )
        self.leases[request.resource_id] = {
            "lease_id": lease_id,
            "tenant_id": request.tenant_id,
            "resource_id": request.resource_id,
            "holder": request.holder,
            "active": True,
            "fencing_token": token,
            "lease_fencing_seq": token,
            "acquired_at": now,
            "expires_at": now + timedelta(seconds=request.ttl_seconds),
        }
        return grant

    async def validate_fencing_token(
        self, *, tenant_id: str, resource_id: str, fencing_token: int
    ) -> bool:
        self.validate_calls.append((tenant_id, resource_id, fencing_token))
        lease = self.leases.get(resource_id)
        return (
            lease is not None
            and lease["active"]
            and lease["fencing_token"] == fencing_token
            and lease["expires_at"] > datetime.now(UTC)
        )

    # -- hypothesis / verification ------------------------------------------

    async def record_hypothesis_and_submit_verification(
        self,
        *,
        tenant_id: str,
        incident_id: UUID,
        actor: str,
        idempotency_key: str,
        fencing_token: int | None = None,
        probe: dict | None = None,
    ) -> None:
        inc = self._find_incident(tenant_id, incident_id)
        if inc is None or inc["status"] != IncidentStatus.OPEN:
            raise IncidentNotVerifiableError(str(incident_id))
        inc["status"] = IncidentStatus.VERIFYING
        self.submitted_verifications.append(
            {
                "tenant_id": tenant_id,
                "incident_id": str(incident_id),
                "actor": actor,
                "idempotency_key": idempotency_key,
                "fencing_token": fencing_token,
                "probe": probe,
            }
        )
        self.outbox.append(
            {
                "id": str(uuid4()),
                "tenant_id": tenant_id,
                "aggregate": "incident",
                "aggregate_id": incident_id,
                "type": "controlplane.verification.requested",
                "payload": {
                    "incident_id": str(incident_id),
                    "fencing_token": fencing_token,
                    "probe": probe,
                },
                "status": "PENDING",
            }
        )

    async def escalate_incident(
        self,
        *,
        tenant_id: str,
        incident_id: UUID,
        actor: str,
        idempotency_key: str,
        summary_bounded: str,
    ) -> None:
        inc = self._find_incident(tenant_id, incident_id)
        if inc is None or inc["status"] != IncidentStatus.OPEN:
            raise IncidentNotVerifiableError(str(incident_id))
        inc["status"] = IncidentStatus.ESCALATED
        self.escalated.append(
            {
                "tenant_id": tenant_id,
                "incident_id": str(incident_id),
                "actor": actor,
                "idempotency_key": idempotency_key,
                "summary_bounded": summary_bounded,
            }
        )
        self.outbox.append(
            {
                "id": str(uuid4()),
                "tenant_id": tenant_id,
                "aggregate": "incident",
                "aggregate_id": incident_id,
                "type": "human.escalation",
                "payload": {
                    "incident_id": str(incident_id),
                    "action": "escalated",
                    "summary_bounded": summary_bounded,
                },
                "status": "PENDING",
            }
        )

    async def complete_verification_result(
        self,
        *,
        tenant_id: str,
        incident_id: UUID,
        fencing_token: int,
        passed: bool,
        probe_output: str,
        idempotency_key: str,
        max_attempts: int = 5,
    ) -> dict:
        inc = self._find_incident(tenant_id, incident_id)
        if inc is None:
            raise IncidentNotVerifiableError(str(incident_id))
        lease = self.leases.get(inc["resource_id"])
        if not lease or not lease["active"] or lease["fencing_token"] != fencing_token:
            raise FencingTokenInvalidError(str(fencing_token))
        lease["active"] = False
        if passed:
            inc["status"] = IncidentStatus.CLOSED
            self.audit.append((tenant_id, idempotency_key, "incident.verification.completed"))
            return {"status": "CLOSED", "lease_released": True}
        inc["attempt_count"] = inc.get("attempt_count", 0) + 1
        if inc["attempt_count"] >= max_attempts:
            inc["status"] = IncidentStatus.ESCALATED
            return {"status": "ESCALATED", "attempts": inc["attempt_count"], "lease_released": True}
        inc["status"] = IncidentStatus.INVESTIGATING
        return {"status": "INVESTIGATING", "attempts": inc["attempt_count"], "lease_released": True}

    def _find_incident(self, tenant_id: str, incident_id: UUID):
        for inc in self.incidents.values():
            if inc["id"] == str(incident_id) and inc["tenant_id"] == tenant_id:
                return inc
        return None


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #

@pytest.fixture
def settings() -> Settings:
    return Settings(
        itsm_pg_dsn="postgres://u:p@h/db",
        itsm_jwt_secret="s",
        itsm_webhook_bearer_token="w",
        prometheus_url="http://127.0.0.1:8428/api/v1/query",
        triage_max_context_chars=4000,
        triage_dry_run=False,
        itsm_triage_tenant_id="tenant-a",
        outbox_batch_size=50,
        max_verification_attempts=5,
    )


@pytest.fixture
def repo() -> FakeRepository:
    return FakeRepository()


@pytest.fixture
def ssh_settings() -> Settings:
    return Settings(
        itsm_pg_dsn="postgres://u:p@h/db",
        itsm_jwt_secret="s",
        itsm_webhook_bearer_token="w",
        prometheus_url="http://127.0.0.1:8428/api/v1/query",
        triage_max_context_chars=4000,
        triage_dry_run=False,
        itsm_triage_tenant_id="tenant-a",
        outbox_batch_size=50,
        max_verification_attempts=5,
        ai_host_ssh_target="itsm-exec@10.0.8.5",
        ai_host_ssh_key_path="/etc/agentic-itsm/itsm-exec_id_ed25519",
        ai_host_ssh_known_hosts="/etc/agentic-itsm/ai_host_known_hosts",
    )


def _make_incident(repo: FakeRepository, status=IncidentStatus.OPEN, recent_actions=0) -> UUID:
    inc_id = str(uuid4())
    repo.incidents[("tenant-a", "fp-cpu")] = {
        "id": inc_id,
        "tenant_id": "tenant-a",
        "status": status,
        "fingerprint": "fp-cpu",
        "summary": "CPU high on ai-5820-01",
        "summary_bounded": "CPU high on ai-5820-01",
        "recent_actions": recent_actions,
        "resource_id": "aihost-llama-gpu0.service",
        "attempt_count": 0,
    }
    return UUID(inc_id)


def _make_claim(incident_id: UUID) -> OutboxClaim:
    return OutboxClaim(
        id=uuid4(),
        tenant_id="tenant-a",
        aggregate="incident",
        aggregate_id=incident_id,
        type="agent.triage.requested",
        payload={"incident_id": str(incident_id), "action": "ingested"},
        status="PENDING",
        created_at=datetime.now(UTC),
    )


def _noop_decision(incident_id: UUID) -> dict:
    return {
        "action": RemediationAction.NOOP_OBSERVE.value,
        "resource_id": "aihost-llama-gpu0.service",
        "target_unit": "aihost-llama-gpu0.service",
        "hypothesis": {
            "hypothesis_id": str(uuid4()),
            "incident_id": str(incident_id),
            "tenant_id": "tenant-a",
            "statement": "CPU spike is transient; no remediation needed.",
            "confidence": 0.9,
            "probes": [
                {"target": "http://127.0.0.1:8010/health", "expected": "200 OK", "timeout_seconds": 10}
            ],
        },
    }


def _restart_decision(incident_id: UUID) -> dict:
    return {
        "action": RemediationAction.RESTART_WORKER_UNIT.value,
        "resource_id": "aihost-llama-gpu0.service",
        "target_unit": "aihost-llama-gpu0.service",
        "hypothesis": {
            "hypothesis_id": str(uuid4()),
            "incident_id": str(incident_id),
            "tenant_id": "tenant-a",
            "statement": "llama.cpp worker is stuck; restarting the unit clears it.",
            "confidence": 0.8,
            "probes": [],
        },
    }


def _escalate_decision(incident_id: UUID) -> dict:
    return {
        "action": RemediationAction.ESCALATE_HUMAN.value,
        "resource_id": "aihost-llama-gpu0.service",
        "target_unit": "aihost-llama-gpu0.service",
        "hypothesis": {
            "hypothesis_id": str(uuid4()),
            "incident_id": str(incident_id),
            "tenant_id": "tenant-a",
            "statement": "Root cause requires a config change; escalating to human.",
            "confidence": 0.7,
            "probes": [],
        },
    }


# --------------------------------------------------------------------------- #
# LLM -> NOOP_OBSERVE closed loop
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_llm_noop_observe_submits_verification(settings, repo, monkeypatch):
    incident_id = _make_incident(repo)
    claim = _make_claim(incident_id)
    repo.outbox.append(
        {
            "id": str(claim.id),
            "tenant_id": "tenant-a",
            "aggregate": "incident",
            "aggregate_id": str(incident_id),
            "type": "agent.triage.requested",
            "payload": claim.payload,
            "status": "PENDING",
        }
    )

    async def fake_call_llm(self, diagnostics, projection, incident_id, tenant_id):
        return _LlmDecision.model_validate(_noop_decision(incident_id))

    monkeypatch.setattr(TriagerWorker, "_call_llm", fake_call_llm)

    worker = TriagerWorker(settings=settings, repository=repo)
    claimed = await worker.run_once()
    assert claimed == 1
    assert claim.id in repo.published  # acknowledged

    # Hypothesis + verification probe submitted.
    assert len(repo.submitted_verifications) == 1
    sub = repo.submitted_verifications[0]
    assert sub["incident_id"] == str(incident_id)
    assert sub["probe"] == {"kind": "promql", "query": "up"}
    assert repo.incidents[("tenant-a", "fp-cpu")]["status"] == IncidentStatus.VERIFYING

    # Verifier closes the incident (passed probe).
    verifier_outbox = [
        e for e in repo.outbox if e["type"] == "controlplane.verification.requested"
    ]
    assert len(verifier_outbox) == 1
    vc = verifier_outbox[0]
    claim2 = OutboxClaim(
        id=UUID(vc["id"]),
        tenant_id="tenant-a",
        aggregate="incident",
        aggregate_id=str(incident_id),
        type="controlplane.verification.requested",
        payload=vc["payload"],
        status="PENDING",
        created_at=datetime.now(UTC),
    )
    async def true_probe(payload):
        return True

    verifier = VerifierWorker(settings=settings, repository=repo, execute_probe=true_probe)
    await verifier._handle_verification_requested(claim2)
    assert repo.incidents[("tenant-a", "fp-cpu")]["status"] == IncidentStatus.CLOSED


# --------------------------------------------------------------------------- #
# LLM -> ESCALATE_HUMAN
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_llm_escalate_human_transitions_and_emits(settings, repo, monkeypatch):
    incident_id = _make_incident(repo)
    claim = _make_claim(incident_id)
    repo.outbox.append(
        {
            "id": str(claim.id),
            "tenant_id": "tenant-a",
            "aggregate": "incident",
            "aggregate_id": str(incident_id),
            "type": "agent.triage.requested",
            "payload": claim.payload,
            "status": "PENDING",
        }
    )

    async def fake_call_llm(self, diagnostics, projection, incident_id, tenant_id):
        return _LlmDecision.model_validate(_escalate_decision(incident_id))

    monkeypatch.setattr(TriagerWorker, "_call_llm", fake_call_llm)

    worker = TriagerWorker(settings=settings, repository=repo)
    claimed = await worker.run_once()
    assert claimed == 1
    assert claim.id in repo.published

    # Incident escalated + human.escalation outbox event emitted.
    assert repo.incidents[("tenant-a", "fp-cpu")]["status"] == IncidentStatus.ESCALATED
    assert len(repo.escalated) == 1
    escalations = [e for e in repo.outbox if e["type"] == "human.escalation"]
    assert len(escalations) == 1


# --------------------------------------------------------------------------- #
# Already-terminal / attempt-limit incidents are skipped
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_triage_skips_closed_and_escalated(settings, repo, monkeypatch):
    for status in (IncidentStatus.CLOSED, IncidentStatus.ESCALATED):
        incident_id = _make_incident(repo, status=status)
        claim = _make_claim(incident_id)
        repo.outbox.append(
            {
                "id": str(claim.id),
                "tenant_id": "tenant-a",
                "aggregate": "incident",
                "aggregate_id": str(incident_id),
                "type": "agent.triage.requested",
                "payload": claim.payload,
                "status": "PENDING",
            }
        )
        called = False

        async def fake_call_llm(self, diagnostics, projection, incident_id, tenant_id):
            nonlocal called
            called = True
            return _LlmDecision.model_validate(_noop_decision(incident_id))

        monkeypatch.setattr(TriagerWorker, "_call_llm", fake_call_llm)

        worker = TriagerWorker(settings=settings, repository=repo)
        await worker.run_once()
        assert called is False  # LLM never invoked for terminal incidents
        assert claim.id in repo.published


@pytest.mark.asyncio
async def test_triage_skips_at_attempt_limit(settings, repo, monkeypatch):
    incident_id = _make_incident(repo, recent_actions=settings.max_verification_attempts)
    claim = _make_claim(incident_id)
    repo.outbox.append(
        {
            "id": str(claim.id),
            "tenant_id": "tenant-a",
            "aggregate": "incident",
            "aggregate_id": str(incident_id),
            "type": "agent.triage.requested",
            "payload": claim.payload,
            "status": "PENDING",
        }
    )
    called = False

    async def fake_call_llm(self, diagnostics, projection, incident_id, tenant_id):
        nonlocal called
        called = True
        return _LlmDecision.model_validate(_noop_decision(incident_id))

    monkeypatch.setattr(TriagerWorker, "_call_llm", fake_call_llm)

    worker = TriagerWorker(settings=settings, repository=repo)
    await worker.run_once()
    assert called is False


# --------------------------------------------------------------------------- #
# Executor: fencing token validation & target allowlisting
# --------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_executor_rejects_stale_fencing_token(settings, repo):
    executor = RemediationExecutor(settings, repo)
    _make_incident(repo)
    repo.leases["aihost-llama-gpu0.service"] = {
        "lease_id": uuid4(),
        "tenant_id": "tenant-a",
        "resource_id": "aihost-llama-gpu0.service",
        "holder": "agentic-itsm-triager",
        "active": True,
        "fencing_token": 42,
        "lease_fencing_seq": 42,
        "acquired_at": datetime.now(UTC),
        "expires_at": datetime.now(UTC) + timedelta(seconds=300),
    }

    with pytest.raises(FencingTokenInvalidError):
        await executor.execute(
            tenant_id="tenant-a",
            resource_id="aihost-llama-gpu0.service",
            action=RemediationAction.RESTART_WORKER_UNIT,
            target_unit="aihost-llama-gpu0.service",
            fencing_token=999,  # stale
        )


@pytest.mark.asyncio
async def test_executor_rejects_non_allowlisted_target(settings, repo):
    executor = RemediationExecutor(settings, repo)
    grant = await repo.acquire_resource_lease(
        AcquireLeaseRequest(
            tenant_id="tenant-a",
            resource_id="res-1",
            holder="agentic-itsm-triager",
            role=AgentRole.TRIAGE,
            idempotency_key="k",
            ttl_seconds=300,
        )
    )
    assert grant is not None

    with pytest.raises(ValueError, match="not allowlisted"):
        await executor.execute(
            tenant_id="tenant-a",
            resource_id="res-1",
            action=RemediationAction.RESTART_WORKER_UNIT,
            target_unit="evil.service",  # not in allowlist
            fencing_token=grant.fencing_token,
        )

    with pytest.raises(ValueError, match="invalid name"):
        await executor.execute(
            tenant_id="tenant-a",
            resource_id="res-1",
            action=RemediationAction.RESTART_WORKER_UNIT,
            target_unit="aihost-llama-gpu0.service; rm -rf /",  # metacharacters
            fencing_token=grant.fencing_token,
        )


@pytest.mark.asyncio
async def test_executor_noop_and_escalate_do_not_require_fencing(settings, repo):
    executor = RemediationExecutor(settings, repo)
    # No active lease; NOOP_OBSERVE and ESCALATE_HUMAN must still succeed.
    await executor.execute(
        tenant_id="tenant-a",
        resource_id="res-1",
        action=RemediationAction.NOOP_OBSERVE,
        target_unit="aihost-llama-gpu0.service",
        fencing_token=1,
    )
    await executor.execute(
        tenant_id="tenant-a",
        resource_id="res-1",
        action=RemediationAction.ESCALATE_HUMAN,
        target_unit="aihost-llama-gpu0.service",
        fencing_token=1,
    )
    assert repo.validate_calls == []  # no fencing validation for non-mutating actions


# --------------------------------------------------------------------------- #
# Executor: remote SSH execution (live remediation)
# --------------------------------------------------------------------------- #

class _CompletedProcessStub:
    """Minimal stand-in for subprocess.CompletedProcess."""

    def __init__(self, cmd: list[str], returncode: int = 0, stderr: str = "") -> None:
        self.cmd = cmd
        self.returncode = returncode
        self.stderr = stderr


@pytest.fixture
def captured_ssh_run(monkeypatch):
    """Capture subprocess.run invocations and return a successful stub."""

    captured: dict[str, object] = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        return _CompletedProcessStub(cmd)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return captured


@pytest.mark.asyncio
async def test_executor_builds_remote_ssh_command(ssh_settings, repo, captured_ssh_run):
    grant = await repo.acquire_resource_lease(
        AcquireLeaseRequest(
            tenant_id="tenant-a",
            resource_id="aihost-strata-worker.service",
            holder="agentic-itsm-triager",
            role=AgentRole.TRIAGE,
            idempotency_key="k",
            ttl_seconds=300,
        )
    )
    assert grant is not None

    executor = RemediationExecutor(ssh_settings, repo)
    await executor.execute(
        tenant_id="tenant-a",
        resource_id="aihost-strata-worker.service",
        action=RemediationAction.RESTART_WORKER_UNIT,
        target_unit="aihost-strata-worker.service",
        fencing_token=grant.fencing_token,
    )

    cmd = captured_ssh_run["cmd"]
    assert cmd[0] == "ssh"
    assert "-o" in cmd and "BatchMode=yes" in cmd
    assert "ConnectTimeout=10" in cmd
    assert "StrictHostKeyChecking=yes" in cmd
    assert "UserKnownHostsFile=/etc/agentic-itsm/ai_host_known_hosts" in cmd
    assert "-i" in cmd and "/etc/agentic-itsm/itsm-exec_id_ed25519" in cmd
    assert "itsm-exec@10.0.8.5" in cmd
    assert "sudo" in cmd
    assert "systemctl" in cmd
    assert "restart" in cmd
    assert "aihost-strata-worker.service" in cmd


@pytest.mark.asyncio
async def test_executor_uses_local_systemctl_when_no_ssh_target(
    settings, repo, captured_ssh_run
):
    grant = await repo.acquire_resource_lease(
        AcquireLeaseRequest(
            tenant_id="tenant-a",
            resource_id="aihost-llama-gpu0.service",
            holder="agentic-itsm-triager",
            role=AgentRole.TRIAGE,
            idempotency_key="k",
            ttl_seconds=300,
        )
    )
    assert grant is not None

    executor = RemediationExecutor(settings, repo)
    await executor.execute(
        tenant_id="tenant-a",
        resource_id="aihost-llama-gpu0.service",
        action=RemediationAction.RESTART_WORKER_UNIT,
        target_unit="aihost-llama-gpu0.service",
        fencing_token=grant.fencing_token,
    )

    # No SSH target configured: falls back to local systemctl, no shell.
    assert captured_ssh_run["cmd"] == [
        "systemctl",
        "restart",
        "aihost-llama-gpu0.service",
    ]


@pytest.mark.asyncio
async def test_executor_validates_fencing_before_ssh(ssh_settings, repo, captured_ssh_run):
    executor = RemediationExecutor(ssh_settings, repo)
    with pytest.raises(FencingTokenInvalidError):
        await executor.execute(
            tenant_id="tenant-a",
            resource_id="aihost-strata-worker.service",
            action=RemediationAction.RESTART_WORKER_UNIT,
            target_unit="aihost-strata-worker.service",
            fencing_token=999,  # stale / not active
        )
    # No SSH call is attempted when the fencing token is invalid.
    assert "cmd" not in captured_ssh_run


@pytest.mark.asyncio
async def test_executor_remote_rejects_non_allowlisted_target(
    ssh_settings, repo, captured_ssh_run
):
    grant = await repo.acquire_resource_lease(
        AcquireLeaseRequest(
            tenant_id="tenant-a",
            resource_id="res-1",
            holder="agentic-itsm-triager",
            role=AgentRole.TRIAGE,
            idempotency_key="k",
            ttl_seconds=300,
        )
    )
    assert grant is not None

    executor = RemediationExecutor(ssh_settings, repo)

    with pytest.raises(ValueError, match="not allowlisted"):
        await executor.execute(
            tenant_id="tenant-a",
            resource_id="res-1",
            action=RemediationAction.RESTART_WORKER_UNIT,
            target_unit="evil.service",  # not in allowlist
            fencing_token=grant.fencing_token,
        )

    with pytest.raises(ValueError, match="invalid name"):
        await executor.execute(
            tenant_id="tenant-a",
            resource_id="res-1",
            action=RemediationAction.RESTART_WORKER_UNIT,
            target_unit="aihost-llama-gpu0.service; rm -rf /",  # metacharacters
            fencing_token=grant.fencing_token,
        )

    # No SSH call is attempted for rejected targets.
    assert "cmd" not in captured_ssh_run


# --------------------------------------------------------------------------- #
# Diagnostics: scrubbing and truncation
# --------------------------------------------------------------------------- #

class _FailingPrometheus:
    """Async client whose get() always raises (Prometheus unreachable)."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, *args, **kwargs):
        raise httpx.ConnectError("prometheus down")


@pytest.mark.asyncio
async def test_diagnostics_scrubbed_and_truncated(settings, monkeypatch):
    import agentic_itsm.worker.diagnostics as diag_module

    tenant_id = "tenant-a"
    projection = BoundedIncidentProjection(
        incident_id=uuid4(),
        tenant_id=tenant_id,
        status=IncidentStatus.OPEN,
        fingerprint="fp",
        summary_bounded="summary Bearer secrettoken123 here",
        recent_actions=0,
    )

    monkeypatch.setattr(diag_module.httpx, "AsyncClient", lambda *a, **k: _FailingPrometheus())
    text = await gather_bounded_diagnostics(settings, tenant_id, projection)

    assert "Bearer" not in text
    assert "secrettoken123" not in text
    assert "[REDACTED]" in text
    assert len(text) <= settings.triage_max_context_chars


@pytest.mark.asyncio
async def test_diagnostics_truncation_enforces_hard_cap(monkeypatch):
    import agentic_itsm.worker.diagnostics as diag_module

    settings = Settings(
        itsm_pg_dsn="postgres://u:p@h/db",
        itsm_jwt_secret="s",
        itsm_webhook_bearer_token="w",
        triage_max_context_chars=50,  # tiny cap
        itsm_triage_tenant_id="tenant-a",
    )
    tenant_id = "tenant-a"
    projection = BoundedIncidentProjection(
        incident_id=uuid4(),
        tenant_id=tenant_id,
        status=IncidentStatus.OPEN,
        fingerprint="fp",
        summary_bounded="a" * 1000,  # already over the cap
        recent_actions=0,
    )

    monkeypatch.setattr(diag_module.httpx, "AsyncClient", lambda *a, **k: _FailingPrometheus())
    text = await gather_bounded_diagnostics(settings, tenant_id, projection)

    assert len(text) <= settings.triage_max_context_chars + len("\n...[truncated]...")


def test_scrubber_removes_secrets():
    text = "token=abc123secret and Bearer ghp_1234567890abcdef"
    scrubbed = scrub_text(text)
    assert "abc123secret" not in scrubbed
    assert "ghp_1234567890abcdef" not in scrubbed
    assert "[REDACTED]" in scrubbed
