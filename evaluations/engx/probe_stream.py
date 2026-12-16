"""Decode single-choice gateway probe frames without crediting ambiguous evidence."""
from __future__ import annotations

import json
from typing import Any


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate frame field")
    return fields


def decode_frame(payload: str, *, finished: bool, done: bool) -> dict[str, Any]:
    if done:
        raise ValueError("data after DONE")
    chunk = json.loads(payload, object_pairs_hook=_unique_fields)
    if not isinstance(chunk, dict):
        raise ValueError("expected frame object")
    if "error" in chunk:
        return chunk
    choices = chunk.get("choices", [])
    if not isinstance(choices, list) or len(choices) > 1 or (finished and choices):
        raise ValueError("unexpected choice sequence")
    for choice in choices:
        if not isinstance(choice, dict) or type(choice.get("index")) is not int or choice["index"] != 0:
            raise ValueError("expected choice zero")
        if choice.get("delta") is not None and not isinstance(choice["delta"], dict):
            raise ValueError("invalid delta")
        delta = choice.get("delta") or {}
        if "error" in choice or "error" in delta:
            return {"error": {}}
        if (delta.get("role", "assistant") != "assistant"
                or delta.get("refusal") is not None or delta.get("function_call") is not None
                or delta.get("tool_calls") not in (None, [])):
            raise ValueError("expected assistant text")
        if delta.get("content") is not None and not isinstance(delta["content"], str):
            raise ValueError("invalid stream content")
        reason = choice.get("finish_reason")
        if reason is not None and (not isinstance(reason, str) or not reason):
            raise ValueError("invalid finish reason")
    usage = chunk.get("usage")
    if usage is not None and not isinstance(usage, dict):
        raise ValueError("invalid usage")
    if usage is not None:
        for key in ("completion_tokens", "prompt_tokens"):
            count = usage.get(key)
            if count is not None and (type(count) is not int or count < 0):
                raise ValueError("invalid token count")
        details = usage.get("prompt_tokens_details")
        if details is not None and not isinstance(details, dict):
            raise ValueError("invalid prompt token details")
    return chunk
