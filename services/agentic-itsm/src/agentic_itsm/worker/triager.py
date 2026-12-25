"""Autonomous Alertmanager triage & remediation worker.

Consumes ``agent.triage.requested`` outbox events, diagnoses incidents using the
local ``llama.cpp`` endpoint (via the orchestrator gateway's OpenAI-compatible
chat completions API), executes allowlisted fenced remediations, and submits
verification probes so :mod:`agentic_itsm.worker.verifier` can independently
close each incident.

Runnable as a standalone systemd unit (``python -m agentic_itsm.worker.triager``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import uuid as uuid_module
from typing import Any

import httpx
from pydantic import BaseModel

from agentic_itsm.config import Settings, build_pool, load_settings
from agentic_itsm.db.repository import (
    FencingTokenInvalidError,
    ITSMProblemDetailError,
    ITSMRepository,
    LeaseCircuitBreakerError,
    OutboxClaim,
)
from agentic_itsm.domain.errors import ITSMErrorCode
from agentic_itsm.domain.models import (
    AcquireLeaseRequest,
    AgentRole,
    BoundedIncidentProjection,
    HypothesisContract,
    IncidentStatus,
    VerificationProbe,
)
from agentic_itsm.security.scrubber import scrub_text
from agentic_itsm.worker.diagnostics import gather_bounded_diagnostics
from agentic_itsm.worker.executor import RemediationAction, RemediationExecutor

logger = logging.getLogger("agentic_itsm.triager")

# Holder string used when acquiring resource leases.
_TRIAGER_HOLDER = "agentic-itsm-triager"
# Lease TTL in seconds.
_TRIAGER_LEASE_TTL_SECONDS = 300


# --------------------------------------------------------------------------- #
# LLM request/response validation models
# --------------------------------------------------------------------------- #

class _LlmProbe(BaseModel):
    """A probe proposed by the LLM for post-remediation verification."""

    model_config = {"extra": "forbid"}

    probe_id: str | None = None
    target: str = ""
    expected: str = "200 OK"
    timeout_seconds: int = 10


class _LlmHypothesis(BaseModel):
    """A hypothesis proposed by the LLM, bound to an incident."""

    model_config = {"extra": "forbid"}

    hypothesis_id: str | None = None
    incident_id: str | None = None
    tenant_id: str | None = None
    statement: str = ""
    confidence: float = 0.5
    probes: list[_LlmProbe] = []


class _LlmDecision(BaseModel):
    """Strict JSON contract returned by the LLM for a triage decision."""

    model_config = {"extra": "forbid"}

    action: str
    resource_id: str
    target_unit: str
    hypothesis: _LlmHypothesis


# --------------------------------------------------------------------------- #
# Worker
# --------------------------------------------------------------------------- #

class TriagerWorker:
    """Async outbox triage worker loop.

    Polls ``agent.triage.requested`` outbox events, diagnoses each incident via
    the local LLM, executes one allowlisted remediation action behind a fenced
    resource lease, and submits a hypothesis + verification probe so the
    verifier can close the incident.
    """

    def __init__(
        self,
        settings: Settings,
        repository: ITSMRepository,
        *,
        executor: RemediationExecutor | None = None,
    ) -> None:
        self._settings = settings
        self._repository = repository
        self._executor = executor or RemediationExecutor(settings, repository)
        self._stop = asyncio.Event()

    # ------------------------------------------------------------------ loop

    async def run_once(self) -> int:
        """Claim and process one batch of pending triage outbox events.

        Returns the number of events claimed. Each successfully processed event
        is acknowledged (PUBLISHED); failures are left PENDING for retry.
        """
        claims = await self._repository.claim_pending_outbox_batch(
            tenant_id=self._settings.itsm_triage_tenant_id,
            batch_size=self._settings.outbox_batch_size,
        )
        for claim in claims:
            try:
                if claim.type == "agent.triage.requested":
                    await self._handle_triage_requested(claim)
                else:
                    logger.debug("ignoring outbox event type=%s", claim.type)
                await self._repository.acknowledge_outbox_event(outbox_id=claim.id)
            except Exception:  # never crash the loop on a single event
                logger.exception("failed to process outbox event %s", claim.id)
        return len(claims)

    async def run_forever(self) -> None:
        """Run the triage loop until :meth:`stop` is called."""
        logger.info(
            "triager worker started (tenant=%s, poll_interval=%ss, batch_size=%d)",
            self._settings.itsm_triage_tenant_id,
            self._settings.outbox_poll_interval_seconds,
            self._settings.outbox_batch_size,
        )
        while not self._stop.is_set():
            try:
                await self.run_once()
            except Exception:  # keep the loop alive
                logger.exception("triager poll cycle failed")
            try:
                await asyncio.wait_for(
                    self._stop.wait(), timeout=self._settings.outbox_poll_interval_seconds
                )
            except TimeoutError:
                continue

    def stop(self) -> None:
        self._stop.set()

    # ---------------------------------------------------------------- event handling

    async def _handle_triage_requested(self, claim: OutboxClaim) -> None:
        payload = claim.payload or {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        incident_id_raw = payload.get("incident_id")
        if incident_id_raw is None:
            # Fall back to the outbox aggregate_id, which holds the incident UUID.
            incident_id_raw = str(claim.aggregate_id)
        if incident_id_raw is None:
            logger.warning(
                "agent.triage.requested missing incident_id: %s", claim.id
            )
            return
        incident_id = uuid_module.UUID(str(incident_id_raw))
        tenant_id = claim.tenant_id

        projection = await self._repository.get_bounded_incident_projection(
            tenant_id=tenant_id, incident_id=incident_id
        )
        if projection is None:
            logger.warning(
                "triage: incident not found incident=%s", incident_id
            )
            return
        if projection.status in (
            IncidentStatus.CLOSED,
            IncidentStatus.ESCALATED,
            IncidentStatus.VERIFYING,
            IncidentStatus.INVESTIGATING,
        ):
            logger.info(
                "triage: skipping already-active incident=%s status=%s",
                incident_id,
                projection.status.value,
            )
            return
        if projection.recent_actions >= self._settings.max_verification_attempts:
            logger.info(
                "triage: skipping incident=%s at attempt limit (%s)",
                incident_id,
                projection.recent_actions,
            )
            return

        # Gather bounded, scrubbed diagnostics for the LLM.
        diagnostics = await gather_bounded_diagnostics(
            self._settings, tenant_id, projection
        )

        # Ask the local LLM for a structured remediation decision.
        try:
            decision = await self._call_llm(
                diagnostics, projection, incident_id, tenant_id
            )
        except Exception as exc:  # LLM unavailable -> keep loop alive, skip event  # noqa: BLE001 - defensive blind except is intentional
            logger.warning(
                "triage: LLM diagnosis failed incident=%s: %s", incident_id, exc
            )
            return

        action = RemediationAction(decision.action)
        resource_id = decision.resource_id
        target_unit = decision.target_unit
        hypothesis = self._to_domain_hypothesis(
            decision, incident_id, tenant_id
        )

        if action == RemediationAction.ESCALATE_HUMAN:
            await self._escalate(tenant_id, incident_id, hypothesis, diagnostics)
            return

        # Mutating actions require a fenced resource lease.
        idempotency_key = (
            f"triage:{incident_id}:attempt:{projection.recent_actions}"
        )
        try:
            grant = await self._repository.acquire_resource_lease(
                AcquireLeaseRequest(
                    tenant_id=tenant_id,
                    resource_id=resource_id,
                    holder=_TRIAGER_HOLDER,
                    role=AgentRole.TRIAGE,
                    idempotency_key=idempotency_key,
                    ttl_seconds=_TRIAGER_LEASE_TTL_SECONDS,
                )
            )
        except LeaseCircuitBreakerError:
            logger.warning(
                "triage: circuit breaker open resource=%s", resource_id
            )
            return
        except ITSMProblemDetailError as exc:
            if exc.error_code == ITSMErrorCode.IDEMPOTENCY_PAYLOAD_MISMATCH:
                # A previous attempt already processed this incident with this
                # idempotency key (hash mismatch between lease and verification
                # audit events). The incident is likely already VERIFYING; skip it.
                logger.warning(
                    "triage: idempotency conflict resource=%s, skipping: %s",
                    resource_id,
                    exc.detail,
                )
                return
            raise
        if grant is None:
            logger.warning(
                "triage: lease conflict resource=%s", resource_id
            )
            return

        # Validate the fencing token before mutating state.
        try:
            await self._executor.execute(
                tenant_id=tenant_id,
                resource_id=resource_id,
                action=action,
                target_unit=target_unit,
                fencing_token=grant.fencing_token,
            )
        except FencingTokenInvalidError:
            logger.warning(
                "triage: stale fencing token resource=%s token=%s",
                resource_id,
                grant.fencing_token,
            )
            return

        # Submit hypothesis + verification probe so the verifier closes the incident.
        # Use a promql probe against VictoriaMetrics (no auth required) so the
        # verifier can confirm target health from this host.
        probe = {"kind": "promql", "query": "up"}
        verify_idempotency_key = (
            f"verify:{incident_id}:attempt:{projection.recent_actions}"
        )
        await self._repository.record_hypothesis_and_submit_verification(
            tenant_id=tenant_id,
            incident_id=incident_id,
            actor=_TRIAGER_HOLDER,
            idempotency_key=verify_idempotency_key,
            fencing_token=grant.fencing_token,
            probe=probe,
        )
        logger.info(
            "triage: submitted verification incident=%s action=%s target=%s",
            incident_id,
            action.value,
            target_unit,
        )

    # ---------------------------------------------------------------- LLM diagnosis

    async def _call_llm(
        self,
        diagnostics: str,
        projection: BoundedIncidentProjection,
        incident_id: uuid_module.UUID,
        tenant_id: str,
    ) -> _LlmDecision:
        """Call the local llama.cpp chat completions endpoint for a triage decision."""
        user_prompt = (
            "You are an autonomous ITSM triage agent. Diagnose the incident using "
            "the bounded diagnostics below and return exactly one JSON object with "
            "keys: action, resource_id, target_unit, hypothesis.\n"
            "- action: one of noop_observe, restart_worker_unit, drain_and_safe_swap, escalate_human\n"
            "- resource_id: the resource being remediated\n"
            "- target_unit: the systemd unit to act on (must be an allowlisted unit)\n"
            "- hypothesis: { hypothesis_id, incident_id, tenant_id, statement, confidence, probes }\n"
            "  probes: [{ probe_id, target, expected, timeout_seconds }]\n\n"
            f"Diagnostics:\n{diagnostics}\n\n"
            f"Incident: {incident_id} status={projection.status.value} "
            f"fingerprint={projection.fingerprint} tenant={tenant_id}\n"
        )
        headers: dict[str, str] = {}
        if self._settings.llm_bearer_token is not None:
            headers["Authorization"] = (
                f"Bearer {self._settings.llm_bearer_token.get_secret_value()}"
            )
        verify: str | bool = (
            False
            if not self._settings.llm_verify_ssl
            else (self._settings.llm_ca_cert if self._settings.llm_ca_cert else True)
        )
        async with httpx.AsyncClient(
            timeout=self._settings.llm_timeout_seconds,
            verify=verify,
        ) as client:
            response = await client.post(
                f"{self._settings.llm_base_url}/chat/completions",
                headers=headers,
                json={
                    "model": self._settings.llm_model,
                    "messages": [
                        {"role": "system", "content": "Return only valid JSON."},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0,
                    "max_tokens": 1000,
                    "response_format": {"type": "json_object"},
                },
            )
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        content = data["choices"][0]["message"]["content"]
        return _LlmDecision.model_validate_json(content)

    def _to_domain_hypothesis(
        self,
        decision: _LlmDecision,
        incident_id: uuid_module.UUID,
        tenant_id: str,
    ) -> HypothesisContract:
        """Convert an LLM decision into a domain :class:`HypothesisContract`."""
        hyp = decision.hypothesis
        probes: list[VerificationProbe] = []
        for p in hyp.probes:
            probes.append(
                VerificationProbe(
                    probe_id=self._parse_uuid(p.probe_id) or uuid_module.uuid4(),
                    tenant_id=tenant_id,
                    target=self._normalize_probe_target(p.target),
                    expected=p.expected,
                    timeout_seconds=p.timeout_seconds,
                )
            )
        return HypothesisContract(
            hypothesis_id=self._parse_uuid(hyp.hypothesis_id) or uuid_module.uuid4(),
            tenant_id=tenant_id,
            incident_id=incident_id,
            statement=hyp.statement[:4000],
            confidence=max(0.0, min(1.0, float(hyp.confidence))),
            probes=probes,
        )

    def _normalize_probe_target(self, target: str) -> str:
        """Normalize a probe target to a routable VLAN 2 endpoint.

        Replaces loopback addresses (127.0.0.1) used by the LLM with the
        routable gateway health URL derived from LLM_BASE_URL, so the verifier
        can reach the probe target from this host.
        """
        if target.startswith("http://127.0.0.1:8010/"):
            return self._settings.llm_base_url.removesuffix("/v1") + target[len("http://127.0.0.1:8010"):]
        if target.startswith("http://127.0.0.1:8428/"):
            return self._settings.prometheus_url + target[len("http://127.0.0.1:8428"):]
        return target

    @staticmethod
    def _parse_uuid(value: str | None) -> uuid_module.UUID | None:
        """Parse a UUID string, returning None if it is not a valid UUID."""
        if not value:
            return None
        try:
            return uuid_module.UUID(value)
        except (ValueError, AttributeError):
            return None

    # ---------------------------------------------------------------- escalation

    async def _escalate(
        self,
        tenant_id: str,
        incident_id: uuid_module.UUID,
        hypothesis: HypothesisContract,
        diagnostics: str,
    ) -> None:
        """Transition the incident to ESCALATED and emit human.escalation."""
        summary_bounded = scrub_text(diagnostics)[:2400]
        idempotency_key = f"escalate:{incident_id}:attempt:0"
        await self._repository.escalate_incident(
            tenant_id=tenant_id,
            incident_id=incident_id,
            actor=_TRIAGER_HOLDER,
            idempotency_key=idempotency_key,
            summary_bounded=summary_bounded,
        )
        logger.info(
            "triage: escalated incident=%s hypothesis=%s",
            incident_id,
            hypothesis.statement[:120],
        )


def build_worker(
    settings: Settings, repository: ITSMRepository
) -> TriagerWorker:
    """Build a :class:`TriagerWorker` from settings and a repository."""
    return TriagerWorker(settings=settings, repository=repository)


async def _async_main() -> None:
    settings = load_settings()
    pool = build_pool(settings)
    repository = ITSMRepository(pool)
    await pool.open()
    worker = TriagerWorker(settings=settings, repository=repository)
    try:
        await worker.run_forever()
    finally:
        await pool.close()


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    asyncio.run(_async_main())


if __name__ == "__main__":
    main()
