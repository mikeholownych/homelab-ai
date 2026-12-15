"""Prompt estimates and provider token accounting."""
from __future__ import annotations

import json
import re
from typing import Any

from .session_affinity import _canonical


# Approximate code tokenizer boundaries without a tokenizer RPC to the peer.
_AUTO_PIECES = re.compile(r"[A-Z]?[a-z]+|[A-Z]+|[0-9]+| +|[^\x00-\x7f]+|[^a-zA-Z0-9 \x80-\U0010ffff]+")


def _auto_prompt_estimate(relevant: dict[str, Any]) -> int:
    """Count template inputs once. Keep dense digits and non-ASCII byte-expensive."""
    text = json.dumps(relevant, ensure_ascii=False, separators=(",", ":")).replace("\\n", "\n")
    pieces = 0
    for match in _AUTO_PIECES.finditer(text):
        part = match[0]
        if part[0] == " ":
            # Single spaces typically merge with the following word.
            pieces += (len(part) + 6) // 8
        elif not part.isascii():
            pieces += len(part.encode())
        elif part[0].isdigit():
            pieces += len(part)
        elif part[0].isalpha():
            pieces += (len(part) + 5) // 6
        else:
            pieces += (len(part) + 1) // 2
    # Allow for template framing, subword splits and unfamiliar identifiers.
    return 16 + (6 * max(pieces, (len(text) + 3) // 4) + 4) // 5


def _conservative_prompt_estimate(request: dict[str, Any]) -> int:
    """Size the prompt and tool schema, excluding output reservations and transport fields."""
    relevant = {k: request[k] for k in ("messages", "tools", "tool_choice", "response_format") if k in request}
    if request.get("model") == "engineering/auto":
        return _auto_prompt_estimate(relevant)
    return -(-len(_canonical(relevant)) // 3)


def _token_counts(output: dict[str, Any], context_tokens: int) -> tuple[int, int, tuple[str, str]]:
    """Prompt and completion token counts plus where each came from.

    The engine's own ``usage`` is exact and wins. Only when it is missing do we estimate: the prompt from the
    gateway's pre-flight count, the completion from content, reasoning and tool calls
    (a tool-call-only reply still generated tokens).
    """
    usage = output.get("usage") if isinstance(output.get("usage"), dict) else {}

    def exact(key: str) -> int | None:
        value = usage.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    prompt, completion = exact("prompt_tokens"), exact("completion_tokens")
    if completion is None:
        text = str(output.get("content", "") or "")
        reasoning = output.get("reasoning_content")
        if isinstance(reasoning, str):
            text += reasoning
        for call in output.get("tool_calls") or []:
            function = call.get("function", {}) if isinstance(call, dict) else {}
            text += str(function.get("name", "")) + str(function.get("arguments", ""))
        completion_source, completion = "estimated", (max(1, len(text) // 4) if text else 0)
    else:
        completion_source = "provider"
    if prompt is None:
        return context_tokens, completion, ("estimated", completion_source)
    return prompt, completion, ("provider", completion_source)


def _cached_prompt_tokens(output: dict[str, Any]) -> int | None:
    """Return the provider-reported cached prompt count, when present and valid."""
    usage = output.get("usage")
    details = usage.get("prompt_tokens_details") if isinstance(usage, dict) else None
    value = details.get("cached_tokens") if isinstance(details, dict) else None
    prompt = usage.get("prompt_tokens") if isinstance(usage, dict) else None
    if (not isinstance(value, int) or isinstance(value, bool) or value < 0
            or not isinstance(prompt, int) or isinstance(prompt, bool) or prompt < value):
        return None
    return value
