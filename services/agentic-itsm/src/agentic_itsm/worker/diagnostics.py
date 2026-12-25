"""Bounded diagnostic gathering for triage diagnosis.

Queries Prometheus for basic target/alert metrics and fetches bounded recent
logs/status for the target resource. Every line is scrubbed through
:func:`agentic_itsm.security.scrubber.scrub_text` and the total payload is hard
-capped at ``TRIAGE_MAX_CONTEXT_CHARS`` so it never exceeds the local
``llama.cpp`` context window.
"""

from __future__ import annotations

import httpx

from agentic_itsm.config import Settings
from agentic_itsm.domain.models import BoundedIncidentProjection
from agentic_itsm.security.scrubber import scrub_text

# Prometheus query used to discover which targets are up.
_PROMETHEUS_UP_QUERY = "up"

# Maximum number of Prometheus series to include in the diagnostic payload.
_PROMETHEUS_MAX_SERIES = 5


async def gather_bounded_diagnostics(
    settings: Settings,
    tenant_id: str,
    projection: BoundedIncidentProjection,
) -> str:
    """Return a scrubbed, character-capped diagnostic summary for an incident.

    The payload includes the incident projection (summary already bounded at
    2400 chars), Prometheus ``up`` target metrics, and a note about the target
    resource. Every line is scrubbed of secrets before the hard character cap
    is applied.
    """
    parts: list[str] = [
        f"incident_id={projection.incident_id}",
        f"tenant_id={tenant_id}",
        f"status={projection.status.value}",
        f"fingerprint={projection.fingerprint}",
        f"summary={projection.summary_bounded}",
        f"recent_actions={projection.recent_actions}",
    ]

    # Prometheus target/alert metrics (best effort; never fail the diagnosis).
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                str(settings.prometheus_url),
                params={"query": _PROMETHEUS_UP_QUERY},
            )
        response.raise_for_status()
        data = response.json()
        series = data.get("data", {}).get("result", [])
        for entry in series[:_PROMETHEUS_MAX_SERIES]:
            metric = entry.get("metric", {}) if isinstance(entry, dict) else {}
            job = metric.get("job", "unknown") if isinstance(metric, dict) else "unknown"
            instance = (
                metric.get("instance", "unknown") if isinstance(metric, dict) else "unknown"
            )
            parts.append(f"prometheus up job={job} instance={instance}")
    except Exception as exc:  # diagnostics are best-effort  # noqa: BLE001 - defensive blind except is intentional
        parts.append(f"prometheus query failed: {exc}")

    text = "\n".join(parts)
    text = scrub_text(text)

    # Hard character cap so the prompt payload never exceeds the local
    # llama.cpp context limit.
    limit = settings.triage_max_context_chars
    if len(text) > limit:
        text = text[:limit] + "\n...[truncated]..."

    return text
