"""Scoped JWT/HMAC authentication for MCP and admin endpoints.

Short-lived HS256 JWTs are verified against ``ITSM_JWT_SECRET``. A valid token
yields an immutable :class:`AgentIdentity`; missing, expired or malformed tokens
are rejected with HTTP ``401``/``403`` before any state engine operation runs.
"""

from __future__ import annotations

from typing import Annotated

import jwt
from fastapi import Header, HTTPException, status
from pydantic import BaseModel, ConfigDict

from agentic_itsm.domain.models import AgentRole


class AgentIdentity(BaseModel):
    """Immutable identity of the caller, bound to a single tenant and role."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str
    agent_id: str
    role: AgentRole


class AuthenticationError(HTTPException):
    """Raised when a bearer token is missing, expired or malformed."""

    def __init__(self, detail: str = "authentication required") -> None:
        super().__init__(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


class AuthorizationError(HTTPException):
    """Raised when an authenticated caller lacks the required role."""

    def __init__(self, detail: str = "insufficient role") -> None:
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def decode_jwt(token: str, secret: str, algorithm: str = "HS256") -> AgentIdentity:
    """Verify and decode a JWT into an :class:`AgentIdentity`.

    Raises :class:`AuthenticationError` on any failure.
    """
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[algorithm],
            options={"require": ["exp", "sub", "tenant_id", "role"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("invalid token") from exc

    try:
        return AgentIdentity(
            tenant_id=str(payload["tenant_id"]),
            agent_id=str(payload["sub"]),
            role=AgentRole(payload["role"]),
        )
    except (KeyError, ValueError) as exc:
        raise AuthenticationError("token missing required claims") from exc


def extract_bearer_token(authorization: str | None) -> str:
    """Extract the token from an ``Authorization: Bearer <token>`` header."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthenticationError("missing bearer token")
    return authorization.split(" ", 1)[1].strip()


def require_identity(
    authorization: Annotated[str | None, Header()] = None,
    jwt_secret: str = "",
    jwt_algorithm: str = "HS256",
) -> AgentIdentity:
    """FastAPI dependency: authenticate the caller and return their identity."""
    token = extract_bearer_token(authorization)
    return decode_jwt(token, jwt_secret, jwt_algorithm)


def require_role(identity: AgentIdentity, allowed: frozenset[AgentRole]) -> AgentIdentity:
    """Return ``identity`` if its role is in ``allowed``, else raise 403."""
    if identity.role not in allowed:
        raise AuthorizationError(
            f"role {identity.role.value} is not permitted for this operation"
        )
    return identity
