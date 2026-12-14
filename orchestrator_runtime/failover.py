"""Provider failure classification and pre-output retry eligibility."""
from __future__ import annotations

import http.client
import json


class ProviderError(RuntimeError):
    """A worker call failed. ``pre_generation`` is True only when the worker provably produced nothing (the connection
    was refused). Auto routing separately tracks whether any client output has been committed."""

    def __init__(self, message: str, *, status: int | None = None, body: str = "", pre_generation: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.body = body
        self.pre_generation = pre_generation

    def pool_unavailable(self) -> bool:
        """Recognize Loom and child gateway error envelopes without matching arbitrary text."""
        raw = self.body.strip() or str(self)
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = raw
        if isinstance(payload, dict):
            payload = payload.get("error", payload)
        if isinstance(payload, dict):
            payload = payload.get("code") or payload.get("type") or payload.get("message")
        return payload in ("pool_unavailable", "warming")


def can_failover(error: Exception, *, auto: bool, committed: bool) -> bool:
    if not auto or committed:
        return False
    if isinstance(error, ProviderError):
        return (error.pool_unavailable() or error.status in (502, 503, 504) or error.pre_generation
                or isinstance(error.__cause__, (OSError, http.client.HTTPException)))
    return isinstance(error, (OSError, http.client.HTTPException))
