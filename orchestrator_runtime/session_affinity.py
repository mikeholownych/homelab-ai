"""Client session tiers and deterministic prefix affinity."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from typing import Any


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


class _SessionTiers:
    """Track the highest successful auto tier per client and conversation prefix."""

    ranks = {"minicpm5": 0, "deep": 1, "loom": 2}

    def __init__(self) -> None:
        self._entries: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str, *, now: float | None = None) -> str | None:
        with self._lock:
            now = time.monotonic() if now is None else now
            item = self._entries.get(key)
            if item and item[1] > now:
                return item[0]
            self._entries.pop(key, None)
            return None

    def record(self, key: str, pool: str, *, now: float | None = None) -> None:
        if pool not in self.ranks:
            return
        with self._lock:
            now = time.monotonic() if now is None else now
            prior = self._entries.pop(key, None)
            if prior and prior[1] > now and self.ranks[prior[0]] > self.ranks[pool]:
                pool = prior[0]
            self._entries[key] = (pool, now + 1800)
            if len(self._entries) > 512:
                self._entries.popitem(last=False)


def _session_key(messages: list[dict[str, Any]], client_id: str | None = None) -> str | None:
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
