"""Strict Pydantic v2 domain models for the agentic-itsm state engine.

All models are frozen/strick by default and carry no secrets. Passwords and
DSNs are resolved at runtime from environment variables only.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from agentic_itsm.domain.errors import ITSMErrorCode


class IncidentStatus(StrEnum):
    OPEN = "OPEN"
    VERIFYING = "VERIFYING"
    INVESTIGATING = "INVESTIGATING"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"
    ESCALATED = "ESCALATED"
    DETECTED = "DETECTED"
    LEASE_ACQUIRED = "LEASE_ACQUIRED"
    REMEDIATING = "REMEDIATING"


class AgentRole(StrEnum):
    TRIAGE = "triage"
    VERIFIER = "verifier"
    MIGRATOR = "migrator"
    APP = "app"
    OBSERVER = "observer"
    REMEDIATOR = "remediator"


class VerificationProbe(BaseModel):
    """A single verification probe dispatched against an incident hypothesis."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    probe_id: UUID
    tenant_id: str = Field(min_length=1, max_length=128)
    target: str = Field(min_length=1, max_length=256)
    expected: str
    timeout_seconds: int = Field(ge=1, le=300)


class HypothesisContract(BaseModel):
    """A hypothesis submitted for verification, bound to an incident."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True, extra="forbid")

    hypothesis_id: UUID
    tenant_id: str = Field(min_length=1, max_length=128)
    incident_id: UUID
    statement: str = Field(min_length=1, max_length=4000)
    confidence: float = Field(ge=0.0, le=1.0)
    probes: list[VerificationProbe] = Field(default_factory=list)


class AcquireLeaseRequest(BaseModel):
    """Request to acquire an exclusive, fenced resource lease."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True, extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=128)
    resource_id: str = Field(min_length=1, max_length=256)
    holder: str = Field(min_length=1, max_length=256)
    role: AgentRole
    idempotency_key: str = Field(min_length=1, max_length=256)
    ttl_seconds: int = Field(ge=1, le=86400)


class LeaseGrantResponse(BaseModel):
    """Response returned when a resource lease is granted."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    lease_id: UUID
    tenant_id: str
    resource_id: str
    holder: str
    fencing_token: int = Field(ge=1)
    lease_fencing_seq: int = Field(ge=1)
    acquired_at: datetime
    expires_at: datetime
    error_code: ITSMErrorCode | None = None


class BoundedIncidentProjection(BaseModel):
    """Token-capped, read-only projection of an incident plus recent audit events.

    `summary_bounded` is hard-capped at 2400 characters and `recent_actions` at 5
    so downstream consumers never receive an unbounded payload.
    """

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    incident_id: UUID
    tenant_id: str = Field(min_length=1, max_length=128)
    status: IncidentStatus
    fingerprint: str = Field(min_length=1, max_length=256)
    summary_bounded: str = Field(max_length=2400)
    recent_actions: int = Field(ge=0, le=5)
    last_audit_at: datetime | None = None
    contract_version: str = "1.0"

    @field_validator("summary_bounded")
    @classmethod
    def _enforce_bounded(cls, value: str) -> str:
        if len(value) > 2400:
            raise ValueError("summary_bounded must not exceed 2400 characters")
        return value
