"""Unit tests for JWT authentication and the MCP tool server."""

from __future__ import annotations

import time
from uuid import uuid4

import jwt
import pytest
from pydantic import TypeAdapter

from agentic_itsm.config import Settings
from agentic_itsm.domain.models import (
    AcquireLeaseRequest,
    AgentRole,
    BoundedIncidentProjection,
)
from agentic_itsm.mcp.server import MCPServer
from agentic_itsm.security.auth import AgentIdentity, AuthenticationError, decode_jwt

JWT_SECRET = "test-secret-do-not-use-in-production"


def make_token(
    *,
    tenant_id: str = "tenant-a",
    agent_id: str = "agent-1",
    role: str = "remediator",
    expired: bool = False,
) -> str:
    now = int(time.time())
    payload = {
        "sub": agent_id,
        "tenant_id": tenant_id,
        "role": role,
        "exp": now - 3600 if expired else now + 3600,
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


class FakeRepository:
    """In-memory double of ITSMRepository for MCP unit tests."""

    def __init__(self) -> None:
        self.leases: dict[str, dict] = {}
        self.incidents: dict[str, dict] = {}
        self.acquire_calls: list[AcquireLeaseRequest] = []

    async def get_bounded_incident_projection(
        self, *, tenant_id: str, incident_id
    ):
        inc = self.incidents.get(str(incident_id))
        if inc is None or inc["tenant_id"] != tenant_id:
            return None
        return TypeAdapter(BoundedIncidentProjection).validate_python(
            {
                "incident_id": inc["id"],
                "tenant_id": inc["tenant_id"],
                "status": inc["status"],
                "fingerprint": inc["fingerprint"],
                "summary_bounded": inc["summary"],
                "recent_actions": 0,
            }
        )

    async def acquire_resource_lease(self, request: AcquireLeaseRequest):
        self.acquire_calls.append(request)
        if request.resource_id in self.leases:
            return None  # race lost
        token = len(self.leases) + 1
        self.leases[request.resource_id] = {
            "fencing_token": token,
            "holder": request.holder,
        }
        from datetime import UTC, datetime

        from agentic_itsm.domain.models import LeaseGrantResponse

        return LeaseGrantResponse(
            lease_id=uuid4(),
            tenant_id=request.tenant_id,
            resource_id=request.resource_id,
            holder=request.holder,
            fencing_token=token,
            lease_fencing_seq=token,
            acquired_at=datetime.now(UTC),
            expires_at=datetime.now(UTC),
        )

    async def validate_fencing_token(self, *, tenant_id, resource_id, fencing_token):
        lease = self.leases.get(resource_id)
        return lease is not None and lease["fencing_token"] == fencing_token

    async def record_hypothesis_and_submit_verification(
        self, *, tenant_id, incident_id, actor, idempotency_key
    ) -> None:
        self.incidents[str(incident_id)] = {
            "id": str(incident_id),
            "tenant_id": tenant_id,
            "status": "VERIFYING",
            "fingerprint": "fp",
            "summary": "s",
        }


@pytest.mark.asyncio
async def test_decode_jwt_valid() -> None:
    token = make_token(role="remediator")
    identity = decode_jwt(token, JWT_SECRET)
    assert identity.tenant_id == "tenant-a"
    assert identity.agent_id == "agent-1"
    assert identity.role == AgentRole.REMEDIATOR


@pytest.mark.asyncio
async def test_decode_jwt_expired() -> None:
    token = make_token(expired=True)
    with pytest.raises(AuthenticationError):
        decode_jwt(token, JWT_SECRET)


@pytest.mark.asyncio
async def test_decode_jwt_malformed() -> None:
    with pytest.raises(AuthenticationError):
        decode_jwt("not.a.token", JWT_SECRET)


@pytest.mark.asyncio
async def test_mcp_observer_cannot_acquire_lease() -> None:
    repo = FakeRepository()
    server = MCPServer(repo, Settings(itsm_pg_dsn="postgres://u:p@h/db", itsm_jwt_secret=JWT_SECRET, itsm_webhook_bearer_token="tok"))

    ctx = type("Ctx", (), {"request": type("Req", (), {"headers": {}})})()
    # Build an authorization header with a valid observer token.
    token = make_token(agent_id="agent-obs", role="observer")
    ctx.request.headers = {"authorization": f"Bearer {token}"}

    params = type(
        "Params",
        (),
        {
            "name": "acquire_resource_lease",
            "arguments": {
                "resource_id": "res-1",
                "idempotency_key": "key-1",
                "ttl_seconds": 300,
            },
        },
    )()
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as excinfo:
        await server._call_tool(context=ctx, params=params)
    assert excinfo.value.status_code == 403


@pytest.mark.asyncio
async def test_mcp_remediator_acquires_monotonic_fencing_token() -> None:
    repo = FakeRepository()
    server = MCPServer(repo, Settings(itsm_pg_dsn="postgres://u:p@h/db", itsm_jwt_secret=JWT_SECRET, itsm_webhook_bearer_token="tok"))

    tokens = []
    for i in range(3):
        identity = AgentIdentity(
            tenant_id="tenant-a", agent_id=f"agent-rem-{i}", role=AgentRole.REMEDIATOR
        )
        token = make_token(agent_id=identity.agent_id, role="remediator")
        ctx = type("Ctx", (), {"request": type("Req", (), {"headers": {"authorization": f"Bearer {token}"}})})()
        params = type(
            "Params",
            (),
            {
                "name": "acquire_resource_lease",
                "arguments": {
                    "resource_id": f"res-{i}",
                    "idempotency_key": f"key-{i}",
                    "ttl_seconds": 300,
                },
            },
        )()
        result = await server._call_tool(context=ctx, params=params)
        import json

        grant = json.loads(result.content[0].text)
        tokens.append(grant["fencing_token"])

    # Each grant carries a distinct, monotonic fencing token.
    assert tokens == sorted(tokens)
    assert len(set(tokens)) == len(tokens)


@pytest.mark.asyncio
async def test_mcp_validate_fencing_token() -> None:
    repo = FakeRepository()
    server = MCPServer(repo, Settings(itsm_pg_dsn="postgres://u:p@h/db", itsm_jwt_secret=JWT_SECRET, itsm_webhook_bearer_token="tok"))

    # Grant a lease first.
    token = make_token(agent_id="agent-rem", role="remediator")
    ctx = type("Ctx", (), {"request": type("Req", (), {"headers": {"authorization": f"Bearer {token}"}})})()
    params = type(
        "Params",
        (),
        {
            "name": "acquire_resource_lease",
            "arguments": {
                "resource_id": "res-1",
                "idempotency_key": "key-1",
                "ttl_seconds": 300,
            },
        },
    )()
    grant = await server._call_tool(context=ctx, params=params)
    import json

    granted = json.loads(grant.content[0].text)
    fencing_token = granted["fencing_token"]

    # Validate the token.
    params = type(
        "Params",
        (),
        {
            "name": "validate_fencing_token",
            "arguments": {"resource_id": "res-1", "fencing_token": fencing_token},
        },
    )()
    result = await server._call_tool(context=ctx, params=params)
    assert json.loads(result.content[0].text) == {"valid": True}

    # A wrong token is invalid.
    params = type(
        "Params",
        (),
        {
            "name": "validate_fencing_token",
            "arguments": {"resource_id": "res-1", "fencing_token": fencing_token + 999},
        },
    )()
    result = await server._call_tool(context=ctx, params=params)
    assert json.loads(result.content[0].text) == {"valid": False}
