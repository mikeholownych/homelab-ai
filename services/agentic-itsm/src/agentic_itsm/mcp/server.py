"""Stateless Streamable HTTP MCP server for the agentic-itsm control plane.

Tools resolve ``AgentIdentity`` from the request's bearer-token auth context ---
callers cannot supply an arbitrary ``tenant_id`` or ``agent_id``. Mutating
operations additionally require a role in the caller's role allowlist.
"""

from __future__ import annotations

import json
from typing import Any, ParamSpec, TypeVar

from fastapi import HTTPException, status
from mcp.server.lowlevel import Server
from mcp.types import (
    CallToolResult,
    ListToolsResult,
    TextContent,
    Tool,
)
from pydantic import BaseModel, TypeAdapter

from agentic_itsm.config import Settings
from agentic_itsm.db.repository import (
    FencingTokenInvalidError,
    IncidentNotVerifiableError,
    ITSMProblemDetailError,
    ITSMRepository,
    LeaseRBACError,
)
from agentic_itsm.domain.errors import ITSMErrorCode
from agentic_itsm.domain.models import (
    AcquireLeaseRequest,
    AgentRole,
    HypothesisContract,
)
from agentic_itsm.security.auth import (
    AgentIdentity,
    AuthorizationError,
    decode_jwt,
    extract_bearer_token,
)

P = ParamSpec("P")
T = TypeVar("T")

# Roles permitted to perform mutating control-plane operations via MCP.
MCP_MUTATING_ROLES = frozenset(
    {AgentRole.TRIAGE, AgentRole.MIGRATOR, AgentRole.APP, AgentRole.REMEDIATOR}
)


class MCPServer:
    """Wraps an :class:`ITSMRepository` as an MCP Streamable HTTP server."""

    def __init__(
        self,
        repository: ITSMRepository,
        settings: Settings,
        *,
        lifespan: Any = None,
    ) -> None:
        self._repository = repository
        self._settings = settings
        self._server = Server(
            "agentic-itsm",
            instructions="Agentic ITSM control plane. Resolve tenant/agent from "
            "the bearer token; do not pass tenant_id or agent_id in arguments.",
            on_list_tools=self._list_tools,
            on_call_tool=self._call_tool,
            lifespan=lifespan,
        )

    # ------------------------------------------------------------------ tools

    def _tool_schema(self, model: type[BaseModel]) -> dict[str, Any]:
        return TypeAdapter(model).json_schema()

    async def _list_tools(
        self,
        context: Any,
        params: Any,
    ) -> ListToolsResult:
        tools = [
            Tool(
                name="get_incident_projection",
                description="Return the tenant-scoped bounded projection of an incident.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "incident_id": {
                            "type": "string",
                            "format": "uuid",
                            "description": "UUID of the incident.",
                        }
                    },
                    "required": ["incident_id"],
                },
            ),
            Tool(
                name="acquire_resource_lease",
                description="Acquire an exclusive, fenced resource lease.",
                input_schema=self._tool_schema(AcquireLeaseRequest),
            ),
            Tool(
                name="validate_fencing_token",
                description="Verify an active, unexpired fencing token.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "resource_id": {"type": "string"},
                        "fencing_token": {"type": "integer"},
                    },
                    "required": ["resource_id", "fencing_token"],
                },
            ),
            Tool(
                name="submit_hypothesis_for_verification",
                description="Guard an incident into VERIFYING and request verification.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "incident_id": {"type": "string", "format": "uuid"},
                        "fencing_token": {"type": "integer"},
                        "hypothesis": {"type": "object"},
                        "idempotency_key": {"type": "string"},
                    },
                    "required": [
                        "incident_id",
                        "fencing_token",
                        "hypothesis",
                        "idempotency_key",
                    ],
                },
            ),
        ]
        return ListToolsResult(tools=tools)

    # ---------------------------------------------------------------- auth

    async def _authenticate(self, context: Any) -> AgentIdentity:
        """Resolve ``AgentIdentity`` from the MCP request's bearer token."""
        headers = getattr(getattr(context, "request", None), "headers", None) or {}
        authorization = headers.get("authorization") or headers.get("Authorization")
        token = extract_bearer_token(authorization)
        return decode_jwt(
            token,
            self._settings.itsm_jwt_secret.get_secret_value(),
            self._settings.itsm_jwt_algorithm,
        )

    def _require_mutating_role(self, identity: AgentIdentity) -> AgentIdentity:
        if identity.role not in MCP_MUTATING_ROLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"role {identity.role.value} cannot perform mutating operations",
            )
        return identity

    # ---------------------------------------------------------------- dispatch

    async def _call_tool(
        self,
        context: Any,
        params: Any,
    ) -> CallToolResult:
        name = params.name
        arguments = dict(params.arguments or {})

        if name not in {
            "get_incident_projection",
            "acquire_resource_lease",
            "validate_fencing_token",
            "submit_hypothesis_for_verification",
        }:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown tool: {name}"
            )

        try:
            if name == "get_incident_projection":
                result = await self._get_incident_projection(context, arguments)
            elif name == "acquire_resource_lease":
                result = await self._acquire_resource_lease(context, arguments)
            elif name == "validate_fencing_token":
                result = await self._validate_fencing_token(context, arguments)
            elif name == "submit_hypothesis_for_verification":
                result = await self._submit_hypothesis_for_verification(
                    context, arguments
                )
        except HTTPException:
            raise
        except ITSMProblemDetailError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={
                    "title": exc.title,
                    "detail": exc.detail,
                    "error_code": exc.error_code.value if exc.error_code else None,
                    "problem_type": exc.problem_type,
                },
            ) from exc
        except (LeaseRBACError, AuthorizationError) as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
            ) from exc
        except (FencingTokenInvalidError, IncidentNotVerifiableError) as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        except Exception as exc:  # pragma: no cover - defensive
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"tool {name} failed: {exc}",
            ) from exc

        return CallToolResult(
            content=[
                TextContent(type="text", text=json.dumps(result, default=str))
            ]
        )

    # ---------------------------------------------------------------- tools

    async def _get_incident_projection(
        self, context: Any, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        from uuid import UUID

        identity = await self._authenticate(context)
        incident_id = UUID(arguments["incident_id"])
        projection = await self._repository.get_bounded_incident_projection(
            tenant_id=identity.tenant_id, incident_id=incident_id
        )
        if projection is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="incident not found"
            )
        return projection.model_dump()

    async def _acquire_resource_lease(
        self, context: Any, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        identity = self._require_mutating_role(await self._authenticate(context))
        request = AcquireLeaseRequest(
            tenant_id=identity.tenant_id,
            resource_id=arguments["resource_id"],
            holder=identity.agent_id,
            role=identity.role,
            idempotency_key=arguments["idempotency_key"],
            ttl_seconds=int(arguments.get("ttl_seconds", 300)),
        )
        grant = await self._repository.acquire_resource_lease(request)
        if grant is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "title": "Lease conflict",
                    "detail": "lease already held by another caller",
                    "error_code": ITSMErrorCode.LEASE_CONFLICT.value,
                },
            ) from None
        return grant.model_dump()

    async def _validate_fencing_token(
        self, context: Any, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        identity = await self._authenticate(context)
        valid = await self._repository.validate_fencing_token(
            tenant_id=identity.tenant_id,
            resource_id=arguments["resource_id"],
            fencing_token=int(arguments["fencing_token"]),
        )
        return {"valid": valid}

    async def _submit_hypothesis_for_verification(
        self, context: Any, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        from uuid import UUID

        identity = self._require_mutating_role(await self._authenticate(context))
        hypothesis = HypothesisContract(
            hypothesis_id=UUID(arguments["hypothesis"]["hypothesis_id"]),
            tenant_id=identity.tenant_id,
            incident_id=UUID(arguments["hypothesis"]["incident_id"]),
            statement=arguments["hypothesis"]["statement"],
            confidence=float(arguments["hypothesis"]["confidence"]),
            probes=arguments["hypothesis"].get("probes", []),
        )
        probe = None
        if hypothesis.probes:
            probe = {"kind": "http_health", "url": hypothesis.probes[0].target}
        await self._repository.record_hypothesis_and_submit_verification(
            tenant_id=identity.tenant_id,
            incident_id=UUID(arguments["incident_id"]),
            actor=identity.agent_id,
            idempotency_key=arguments["idempotency_key"],
            fencing_token=int(arguments["fencing_token"]),
            probe=probe,
        )
        return {
            "status": "VERIFYING",
            "incident_id": str(hypothesis.incident_id),
            "hypothesis_id": str(hypothesis.hypothesis_id),
        }

    # ---------------------------------------------------------------- app

    def app(self) -> Server:
        """Return the low-level MCP server (its Streamable HTTP app is built in
        :func:`agentic_itsm.main.build_app`)."""
        return self._server
