"""Client session tiers and deterministic prefix affinity."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from typing import Any

from .state import StateCache


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


class _SessionTiers:
    """Track the highest successful auto tier per client and conversation."""

    ranks = {"ornith15": 0, "minicpm5": 0, "deep": 1, "loom": 2}

    def __init__(self) -> None:
        self.cache = StateCache("tiers", 512)

    def get(self, key: str, *, now: float | None = None) -> str | None:
        try:
            return self.cache.access(key, time.time() if now is None else now, ranks=self.ranks)
        except (sqlite3.Error, OSError):
            return None

    def record(self, key: str, pool: str, *, now: float | None = None) -> None:
        if pool in self.ranks:
            try:
                self.cache.access(key, time.time() if now is None else now, pool, self.ranks)
            except (sqlite3.Error, OSError):
                # Sticky routing is advisory and must not discard a validated answer.
                return


def _session_key(
    messages: list[dict[str, Any]], client_id: str | None = None, explicit: str | None = None,
) -> str | None:
    if explicit:
        return _hash({"client": client_id, "session": explicit})
    system = []
    for message in messages:
        if message.get("role") in ("system", "developer"):
            system.append(message.get("content"))
        elif message.get("role") == "user":
            prefix = (system, message.get("content"))
            return _hash(prefix if client_id is None else (client_id, *prefix))
    return None


def _affinity_key(request: dict[str, Any], explicit: str | None) -> str | None:
    """Stable per-conversation key: an explicit session id, else the leading system/user messages."""
    if explicit:
        return "session:" + explicit
    messages = request.get("messages")
    if not isinstance(messages, list) or not messages:
        return None
    head = []
    for message in messages:
        if isinstance(message, dict) and message.get("role") in ("system", "user"):
            head.append((message["role"], message.get("content")))
            if message["role"] == "user":
                break
    return "prefix:" + _hash([request.get("model"), head])
