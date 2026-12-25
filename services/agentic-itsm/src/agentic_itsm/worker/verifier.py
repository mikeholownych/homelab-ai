"""Transactional outbox verification worker.

Polls ``controlplane.verification.requested`` outbox events with
``FOR UPDATE SKIP LOCKED`` (so multiple workers are naturally leaderless and
skip-locked safe), executes deterministic probes, and calls
:meth:`ITSMRepository.complete_verification_result` to close, re-investigate, or
escalate each incident.

Runnable as a standalone systemd unit (``python -m agentic_itsm.worker.verifier``)
or in-process through :func:`build_worker` inside the FastAPI lifespan.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from agentic_itsm.config import Settings, build_pool, load_settings
from agentic_itsm.db.repository import (
    FencingTokenInvalidError,
    IncidentNotVerifiableError,
    ITSMRepository,
    OutboxClaim,
)

logger = logging.getLogger("agentic_itsm.verifier")

# Systemd units the worker is allowed to probe. Anything else is rejected.
SYSTEMD_ALLOWLIST: frozenset[str] = frozenset(
    {
        "aihost-orchestrator-gateway.service",
        "aihost-strata-worker.service",
        "aihost-llama-gpu0.service",
        "postgresql@17-main.service",
    }
)

ProbeExecutor = Callable[[dict[str, Any]], Awaitable[bool]]


class VerifierWorker:
    """Async outbox verification worker loop.

    By default polls across all tenants (``system_outbox_tx``) — intended for a
    trusted verifier role with ``BYPASSRLS``. When ``tenant_id`` is set, polls
    only that tenant's slice (``tenant_tx``), which works for roles subject to
    FORCE ROW LEVEL SECURITY such as ``itsm_app``.
    """

    def __init__(
        self,
        settings: Settings,
        repository: ITSMRepository,
        *,
        execute_probe: ProbeExecutor | None = None,
        poll_interval_seconds: float | None = None,
        batch_size: int = 50,
        httpx_timeout: float = 10.0,
        tenant_id: str | None = None,
    ) -> None:
        self._settings = settings
        self._repository = repository
        self._execute_probe = execute_probe or self._default_execute_probe
        self._poll_interval = (
            poll_interval_seconds if poll_interval_seconds is not None
            else settings.outbox_poll_interval_seconds
        )
        self._batch_size = batch_size
        self._httpx_timeout = httpx_timeout
        self._tenant_id = tenant_id
        self._stop = asyncio.Event()

    # ---------------------------------------------------------------- probes

    async def _default_execute_probe(self, payload: dict[str, Any]) -> bool:
        """Execute a deterministic probe described by the outbox payload.

        Supported probe kinds (from ``payload["probe"]``):
          * ``{"kind": "promql", "query": "..."}`` — query Prometheus, pass if
            any series is returned.
          * ``{"kind": "http_health", "url": "..."}`` — GET the URL, pass if 2xx.
          * ``{"kind": "systemd_active", "unit": "..."}`` — allowlisted
            ``systemctl is-active`` check.
        """
        # asyncpg returns jsonb columns as strings on some drivers; normalize to a dict.
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        probe = payload.get("probe") if isinstance(payload, dict) and "probe" in payload else payload
        if isinstance(probe, str):
            try:
                probe = json.loads(probe)
            except json.JSONDecodeError:
                probe = {}
        if not isinstance(probe, dict):
            probe = {}
        kind = probe.get("kind")
        url = probe.get("url")
        logger.warning(
            "verifier probe: payload=%r probe=%r kind=%r url=%r",
            payload.get("probe"), probe, kind, url,
        )

        if kind == "promql":
            return await self._probe_promql(probe.get("query", "") if isinstance(probe, dict) else "")
        if kind == "http_health":
            return await self._probe_http_health(url or "")
        if kind == "systemd_active":
            return self._probe_systemd_active(probe.get("unit", "") if isinstance(probe, dict) else "")

        logger.warning("unknown or missing probe kind: %r", probe)
        return False

    async def _probe_promql(self, query: str) -> bool:
        try:
            async with httpx.AsyncClient(timeout=self._httpx_timeout) as client:
                response = await client.get(
                    str(self._settings.prometheus_url),
                    params={"query": query},
                )
            response.raise_for_status()
        except Exception as exc:  # pragma: no cover - defensive  # noqa: BLE001 - defensive blind except is intentional
            logger.warning("promql probe failed: %s", exc)
            return False
        try:
            data = response.json()
        except Exception as exc:  # pragma: no cover - defensive  # noqa: BLE001 - defensive blind except is intentional
            logger.warning("promql probe failed to parse response: %s", exc)
            return False
        result = data.get("data", {}).get("result", [])
        return bool(result)

    async def _probe_http_health(self, url: str) -> bool:
        try:
            verify: str | bool = (
                self._settings.llm_ca_cert if self._settings.llm_ca_cert else True
            )
            async with httpx.AsyncClient(
                timeout=self._httpx_timeout, verify=verify
            ) as client:
                response = await client.get(url)
        except Exception as exc:  # pragma: no cover - defensive  # noqa: BLE001 - defensive blind except is intentional
            logger.warning("http_health probe failed for %s: %s", url, exc)
            return False
        return response.is_success

    def _probe_systemd_active(self, unit: str) -> bool:
        if unit not in SYSTEMD_ALLOWLIST:
            logger.warning("systemd unit not in allowlist: %s", unit)
            return False
        try:
            completed = subprocess.run(
                ["systemctl", "is-active", unit],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except Exception as exc:  # pragma: no cover - defensive  # noqa: BLE001 - defensive blind except is intentional
            logger.warning("systemd_active probe failed for %s: %s", unit, exc)
            return False
        return completed.returncode == 0

    # ---------------------------------------------------------------- event handling

    async def _handle_verification_requested(self, claim: OutboxClaim) -> None:
        payload = claim.payload or {}
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        incident_id = payload.get("incident_id")
        fencing_token = payload.get("fencing_token")
        if incident_id is None or fencing_token is None:
            logger.warning(
                "verification.requested missing incident_id/fencing_token: %s",
                claim.id,
            )
            return

        tenant_id = claim.tenant_id
        probe_output: str | None = None
        passed = False

        try:
            passed = await self._execute_probe(payload)
            probe_output = "probe passed" if passed else "probe failed"
            # Verification outcome is counted via the audit_events-backed
            # itsm_verification_outcomes_total series (see
            # observability/metrics.py); no in-process increment here so the
            # series is multi-process and restart-safe.
        except Exception as exc:  # never crash the loop on a probe error  # noqa: BLE001 - defensive blind except is intentional
            probe_output = f"probe error: {exc}"
            passed = False

        from uuid import UUID

        try:
            outcome = await self._repository.complete_verification_result(
                tenant_id=tenant_id,
                incident_id=UUID(str(incident_id)),
                fencing_token=int(fencing_token),
                passed=passed,
                probe_output=probe_output,
                idempotency_key=str(claim.id),
            )
            logger.info(
                "verification complete incident=%s status=%s passed=%s",
                incident_id,
                outcome["status"],
                passed,
            )
        except (FencingTokenInvalidError, IncidentNotVerifiableError) as exc:
            logger.warning(
                "verification skipped incident=%s: %s", incident_id, exc
            )
        except Exception:  # pragma: no cover - defensive
            logger.exception("verification failed incident=%s", incident_id)

    async def run_once(self) -> int:
        """Claim and process one batch of pending outbox events.

        Returns the number of events claimed. Each successfully processed event
        is acknowledged (PUBLISHED); failures are left PENDING for retry.
        """
        claims = (
            await self._repository.claim_pending_outbox_batch(
                tenant_id=self._tenant_id, batch_size=self._batch_size
            )
            if self._tenant_id is not None
            else await self._repository.claim_pending_outbox_batch_system(
                batch_size=self._batch_size
            )
        )
        for claim in claims:
            try:
                if claim.type == "controlplane.verification.requested":
                    await self._handle_verification_requested(claim)
                else:
                    logger.debug("ignoring outbox event type=%s", claim.type)
                await self._repository.acknowledge_outbox_event(outbox_id=claim.id)
            except Exception:  # pragma: no cover - defensive
                logger.exception("failed to process outbox event %s", claim.id)
        return len(claims)

    async def run_forever(self) -> None:
        """Run the verification loop until :meth:`stop` is called."""
        logger.info(
            "verifier worker started (poll_interval=%ss, batch_size=%d)",
            self._poll_interval,
            self._batch_size,
        )
        while not self._stop.is_set():
            try:
                await self.run_once()
            except Exception:  # keep the loop alive
                logger.exception("verifier poll cycle failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._poll_interval)
            except TimeoutError:
                continue

    def stop(self) -> None:
        self._stop.set()


def build_worker(settings: Settings, repository: ITSMRepository) -> VerifierWorker:
    """Build a :class:`VerifierWorker` from settings and a repository."""
    return VerifierWorker(
        settings=settings,
        repository=repository,
        tenant_id=settings.itsm_controlplane_verifier_tenant_id,
    )


async def _async_main() -> None:
    settings = load_settings()
    pool = build_pool(settings)
    repository = ITSMRepository(pool)
    await pool.open()
    worker = build_worker(settings, repository)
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
