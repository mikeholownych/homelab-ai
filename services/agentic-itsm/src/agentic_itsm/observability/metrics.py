"""Prometheus metrics exposition for the agentic-itsm control plane.

Exposes ``GET /metrics`` with content type
``text/plain; version=0.0.4; charset=utf-8``.

Two metric families live here:

* In-process *counters* incremented by the webhook ingress, the verification
  worker and the console routes (``itsm_webhook_ingested_total``,
  ``itsm_verification_outcomes_total``, ``itsm_console_approvals_total``).
* Live RLS-scoped *gauges* refreshed from
  :meth:`ITSMRepository.get_controlplane_metrics_snapshot` on every scrape
  (``itsm_incidents_by_status``, ``itsm_active_leases``,
  ``itsm_outbox_events_by_status``, ``itsm_fencing_token_latest``).

The module is framework-agnostic so it can be exercised without a running
FastAPI app; :mod:`agentic_itsm.main` wires the ``/metrics`` route.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, generate_latest
from prometheus_client.core import CounterMetricFamily

# One registry shared by counters (persistent across scrapes) and gauges
# (refreshed live from the database on every scrape).
REGISTRY = CollectorRegistry()

# ----------------------------------------------------------- in-process counters

ITSM_WEBHOOK_INGESTED_TOTAL = Counter(
    "itsm_webhook_ingested_total",
    "Alertmanager webhooks ingested by the control plane.",
    registry=REGISTRY,
)

# NOTE: ``itsm_verification_outcomes_total`` is intentionally NOT a module-level
# in-process Counter. Verification outcomes are recorded durably in PostgreSQL
# ``audit_events`` by whichever OS process runs the verifier, so the counter is
# derived from ``get_controlplane_metrics_snapshot()`` on every scrape via
# :class:`_VerificationOutcomesCollector`. This makes the series multi-process
# and restart-safe while remaining a Prometheus counter (so ``rate()`` keeps
# working for the Grafana panel and the ``AgenticITSMVerificationFailureSpike``
# VMAlert rule).
def _as_float(value: object) -> float:
    """Best-effort conversion of a DB/audit count to a float for exposition.

    Audit counts are always integers, but the snapshot type is loosely typed;
    never let a malformed value break a metrics scrape.
    """
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return 0.0


class _VerificationOutcomesCollector:
    """Derive ``itsm_verification_outcomes_total`` from PostgreSQL audit_events.

    The collector is registered on :data:`REGISTRY` so every /metrics scrape
    emits exact, PostgreSQL-backed ``itsm_verification_outcomes_total{outcome=...}``
    series regardless of which OS process wrote the audit event. Values are the
    absolute cumulative counts from the audit log (monotonically non-decreasing),
    so Prometheus ``rate()`` is valid.
    """

    def __init__(self) -> None:
        self._outcomes: dict[str, float] = {
            "passed": 0.0,
            "failed": 0.0,
            "escalated": 0.0,
        }

    def set_outcomes(self, outcomes: Mapping[str, object] | None) -> None:
        values: dict[str, float] = {"passed": 0.0, "failed": 0.0, "escalated": 0.0}
        if outcomes:
            for key, value in outcomes.items():
                if key in values:
                    values[key] = _as_float(value)
        self._outcomes = values

    def collect(self) -> Iterator[Any]:
        metric = CounterMetricFamily(
            "itsm_verification_outcomes_total",
            "Verification probe outcomes dispatched against incident hypotheses.",
            labels=["outcome"],
        )
        for outcome in ("passed", "failed", "escalated"):
            metric.add_metric([outcome], self._outcomes.get(outcome, 0.0))
        yield metric


_VERIFICATION_OUTCOMES_COLLECTOR = _VerificationOutcomesCollector()
REGISTRY.register(_VERIFICATION_OUTCOMES_COLLECTOR)

ITSM_CONSOLE_APPROVALS_TOTAL = Counter(
    "itsm_console_approvals_total",
    "Human operator approval / denial decisions rendered in the /console.",
    ["decision"],
    registry=REGISTRY,
)

# -------------------------------------------------------------- live DB gauges

ITSM_INCIDENTS_BY_STATUS = Gauge(
    "itsm_incidents_by_status",
    "Incidents in the current tenant, grouped by status.",
    ["status"],
    registry=REGISTRY,
)

ITSM_ACTIVE_LEASES = Gauge(
    "itsm_active_leases",
    "Active (unreleased, unexpired) resource leases in the current tenant, "
    "grouped by the action scope they protect.",
    ["action_scope"],
    registry=REGISTRY,
)

ITSM_OUTBOX_EVENTS_BY_STATUS = Gauge(
    "itsm_outbox_events_by_status",
    "Transactional outbox events in the current tenant, grouped by topic and status.",
    ["topic", "status"],
    registry=REGISTRY,
)

ITSM_FENCING_TOKEN_LATEST = Gauge(
    "itsm_fencing_token_latest",
    "Latest value of the resource-lease fencing token sequence.",
    registry=REGISTRY,
)


def record_webhook_ingested() -> None:
    """Increment the webhook-ingested counter (called by the webhook ingress)."""
    ITSM_WEBHOOK_INGESTED_TOTAL.inc()


def record_verification_outcome(outcome: str) -> None:
    """Backward-compatible no-op.

    Verification outcomes are now derived from PostgreSQL ``audit_events`` inside
    :func:`get_controlplane_metrics_snapshot` (see
    :class:`_VerificationOutcomesCollector`) so the series is multi-process and
    restart-safe. This function is kept so existing callers / tests referencing it
    do not break; it intentionally no longer mutates any in-process state.
    """
    return


def record_console_approval(decision: str) -> None:
    """Increment a console decision counter label (approved/denied)."""
    ITSM_CONSOLE_APPROVALS_TOTAL.labels(decision=decision).inc()


def refresh_db_gauges(snapshot: dict[str, Any]) -> None:
    """Refresh the live DB gauges from a control-plane metrics snapshot.

    Gauges are cleared before being rewritten so labels that disappear from the
    database (e.g. a status with zero incidents) do not linger as stale series.
    """
    ITSM_INCIDENTS_BY_STATUS.clear()
    for status, count in snapshot.get("incidents_by_status", {}).items():
        ITSM_INCIDENTS_BY_STATUS.labels(status=str(status)).set(float(count))

    ITSM_ACTIVE_LEASES.clear()
    for scope, count in snapshot.get("active_leases", {}).items():
        ITSM_ACTIVE_LEASES.labels(action_scope=str(scope)).set(float(count))

    ITSM_OUTBOX_EVENTS_BY_STATUS.clear()
    for topic, by_status in snapshot.get("outbox_events", {}).items():
        for status, count in by_status.items():
            ITSM_OUTBOX_EVENTS_BY_STATUS.labels(topic=str(topic), status=str(status)).set(
                float(count)
            )

    ITSM_FENCING_TOKEN_LATEST.set(
        float(snapshot.get("fencing_token_latest", 0) or 0)
    )

    # Verification outcomes from the durable audit log (multi-process safe).
    _VERIFICATION_OUTCOMES_COLLECTOR.set_outcomes(
        snapshot.get("verification_outcomes")
    )


def generate_metrics() -> bytes:
    """Render the full Prometheus exposition text for the current registry."""
    return generate_latest(REGISTRY)


METRICS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
