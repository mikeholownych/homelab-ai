"""FastAPI Alertmanager webhook ingress.

Authenticated via ``ITSM_WEBHOOK_BEARER_TOKEN``. Alert annotations and labels are
scrubbed through :mod:`agentic_itsm.security.scrubber` before any field is
written to PostgreSQL. Alertmanager severity labels are mapped to ``P1-P4``.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request, status
from pydantic import BaseModel

from agentic_itsm.config import Settings
from agentic_itsm.db.repository import ITSMRepository
from agentic_itsm.domain.models import AgentRole
from agentic_itsm.security.auth import AgentIdentity, extract_bearer_token
from agentic_itsm.security.scrubber import scrub_dict

# Alertmanager severity -> ITSM priority.
SEVERITY_MAP: dict[str, str] = {
    "critical": "P1",
    "page": "P1",
    "sev1": "P1",
    "high": "P2",
    "warning": "P2",
    "sev2": "P2",
    "medium": "P3",
    "info": "P4",
    "low": "P4",
    "sev3": "P3",
    "sev4": "P4",
}


class Alert(BaseModel):
    status: str
    labels: dict[str, str] = {}
    annotations: dict[str, str] = {}


class AlertmanagerPayload(BaseModel):
    status: str | None = None
    receiver: str | None = None
    alerts: list[Alert] = []


def _map_priority(labels: dict[str, str]) -> str:
    for key in ("severity", "priority", "alertname"):
        value = labels.get(key)
        if not value:
            continue
        mapped = SEVERITY_MAP.get(value.lower())
        if mapped:
            return mapped
    return "P4"


async def verify_webhook_bearer(
    authorization: str | None, settings: Settings
) -> AgentIdentity:
    """Authenticate the Alertmanager webhook caller against the bearer token."""
    token = extract_bearer_token(authorization)
    expected = settings.itsm_webhook_bearer_token.get_secret_value()
    if token != expected:
        from agentic_itsm.security.auth import AuthenticationError

        raise AuthenticationError("invalid webhook bearer token")
    return AgentIdentity(
        tenant_id="alertmanager",
        agent_id="alertmanager",
        role=AgentRole.APP,
    )


async def handle_alertmanager_webhook(
    request: Request,
    authorization: str | None,
    settings: Settings,
    repository: ITSMRepository,
) -> dict[str, Any]:
    """Ingest an Alertmanager webhook as deduplicated incidents."""
    await verify_webhook_bearer(authorization, settings)

    try:
        payload = AlertmanagerPayload.model_validate(await request.json())
    except Exception as exc:  # pragma: no cover - defensive
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"invalid Alertmanager payload: {exc}",
        ) from exc

    incidents: list[dict[str, Any]] = []
    for alert in payload.alerts:
        safe_labels = scrub_dict(dict(alert.labels))
        safe_annotations = scrub_dict(dict(alert.annotations))
        priority = _map_priority(dict(alert.labels))

        summary = safe_annotations.get(
            "summary", safe_labels.get("alertname", "unnamed alert")
        )
        summary_bounded = summary[:2400]

        fingerprint = (
            f"{payload.receiver}:{safe_labels.get('alertname', 'unknown')}:"
            f"{safe_labels.get('instance', 'unknown')}"
        )

        incident, created = await repository.ingest_or_deduplicate_incident(
            tenant_id=alert.labels.get("tenant_id", "default"),
            fingerprint=fingerprint,
            summary=summary,
            summary_bounded=summary_bounded,
            actor="alertmanager",
            idempotency_key=str(uuid4()),
        )
        incidents.append(
            {
                "status": "ingested" if created else "duplicate",
                "fingerprint": fingerprint,
                "priority": priority,
                "alertname": safe_labels.get("alertname"),
                "incident_id": str(incident.get("id")) if created else None,
            }
        )

    return {
        "status": "accepted",
        "receiver": payload.receiver,
        "alerts": incidents,
    }
