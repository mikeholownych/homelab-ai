"""Validation for the intentionally narrow public chat-completions contract."""
from __future__ import annotations

import json
from typing import Any

# JSON Schema keywords that may contain nested schemas to recurse into.
_SCHEMA_KEYWORDS = (
    "properties", "additionalProperties", "items", "prefixItems", "contains",
    "allOf", "anyOf", "oneOf", "if", "then", "else",
    "definitions", "$defs",
)


def _is_anchored_pattern(pattern: str) -> bool:
    """Return True if a regex pattern is already anchored with ^...$."""
    return pattern.startswith("^") and pattern.endswith("$")


def _anchor_pattern(pattern: str) -> str:
    """Wrap an unanchored regex pattern in ``^...$`` without duplicating anchors."""
    start = "^" if not pattern.startswith("^") else ""
    end = "$" if not pattern.endswith("$") else ""
    return f"{start}{pattern}{end}"


def anchor_schema_patterns(schema: Any) -> None:
    """Recursively anchor unanchored ``pattern`` fields in a JSON Schema.

    llama.cpp's grammar engine requires patterns to be anchored (``^...$``).
    Unanchored patterns such as ``\\S`` are silently ignored, causing the
    worker to accept any string instead of enforcing the constraint. This
    walks the schema in place and wraps unanchored patterns in ``^...$`` so
    the constraint is actually enforced and no warning is emitted.
    """
    if isinstance(schema, dict):
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and pattern and not _is_anchored_pattern(pattern):
            schema["pattern"] = _anchor_pattern(pattern)
        for key in _SCHEMA_KEYWORDS:
            if key in schema:
                value = schema[key]
                if key in ("properties", "definitions", "$defs") and isinstance(value, dict):
                    # Named-schema maps: recurse into each value.
                    for named_schema in value.values():
                        anchor_schema_patterns(named_schema)
                elif isinstance(value, list):
                    for item in value:
                        anchor_schema_patterns(item)
                elif isinstance(value, dict):
                    anchor_schema_patterns(value)
    elif isinstance(schema, list):
        for item in schema:
            anchor_schema_patterns(item)


def _has_tool_output(calls: Any) -> bool:
    if not isinstance(calls, list):
        return False
    for call in calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function")
        if call.get("id") or (isinstance(function, dict) and (function.get("name") or function.get("arguments"))):
            return True
    return False


def observe_stream_delta(choices: list[dict[str, Any]], state: dict[str, Any], timing: dict[str, float],
                         metrics: Any, worker_id: str | None, started: float, now: float) -> None:
    """Measure intervals between output deltas, skipping protocol-only frames."""
    deltas = [choice.get("delta") or {} for choice in choices]
    if any(delta.get("content") or _has_tool_output(delta.get("tool_calls")) for delta in deltas):
        state["output_started"] = True
    elif not any(delta.get("reasoning_content") for delta in deltas):
        return

    previous = state.get("last_chunk_time")
    state["last_chunk_time"] = now
    if previous is None:
        state["first_token_observed"] = True
        timing["ttft"] = max(0.0, now - started)
        if worker_id:
            metrics.inference_ttft_seconds.observe(timing["ttft"], worker_id=worker_id)
        return

    interval = max(0.0, now - previous)
    state["itl_sum"] = state.get("itl_sum", 0.0) + interval
    state["itl_count"] = state.get("itl_count", 0) + 1
    timing["avg_itl"] = state["itl_sum"] / state["itl_count"]
    if worker_id:
        metrics.inference_inter_token_latency_seconds.observe(interval, worker_id=worker_id)


def repair_tool_call_arguments(raw_args: str) -> str:
    """Repair only unambiguous formatting mistakes and require a successful reparse."""
    try:
        json.loads(raw_args)
        return raw_args
    except json.JSONDecodeError:
        pass
    text = raw_args.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[3:-3].strip()
        if text[:4].lower() == "json":
            text = text[4:].lstrip()
    result: list[str] = []
    quoted = escaped = False
    for i, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == '"':
            quoted = not quoted
        elif quoted:
            if char == "\\":
                escaped = True
            elif ord(char) < 32:
                char = json.dumps(char)[1:-1]
        elif char == ",":
            j = i + 1
            while j < len(text) and text[j].isspace():
                j += 1
            if j < len(text) and text[j] in "]}":
                continue
        result.append(char)
    repaired = "".join(result)
    try:
        json.loads(repaired)
    except json.JSONDecodeError:
        return raw_args
    return repaired


class ChatContractError(ValueError):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def execution_status_for(status: str, failure_class: str | None = None, *, output_started: bool = False) -> str:
    """Classify execution certainty without guessing from an HTTP/provider error code."""
    if output_started:
        return "generation_started"
    if status == "ok" or failure_class in {"invalid_provider_response", "external_validation"}:
        return "completed"
    if (
        status in {"rejected", "unsupported", "forbidden", "limited", "unavailable"}
        or failure_class in {"pool_unavailable", "adapter_unavailable"}
    ):
        return "not_dispatched"
    return "dispatch_unknown"


def retryable_for(status: str, result: dict[str, Any]) -> bool:
    """Only retry bounded admission or maintenance refusals with a server-provided delay."""
    maintenance = status == "unavailable" and result.get("failure_class") == "pool_maintenance"
    return (status == "limited" or maintenance) and result.get("retry_after") is not None


_TOP_LEVEL = {
    "model", "messages", "stream", "n", "max_tokens", "max_completion_tokens", "temperature", "top_p", "top_k",
    "presence_penalty", "frequency_penalty", "stop", "seed", "tools", "tool_choice", "parallel_tool_calls",
    "response_format", "reasoning_effort", "stream_options", "cache",
}
_MESSAGE_KEYS = {"role", "content", "name", "tool_calls", "tool_call_id"}
_ROLES = {"system", "developer", "user", "assistant", "tool"}
_UNSUPPORTED_PARTS = {"input_audio", "audio", "video", "file", "refusal"}


def _invalid(message: str) -> ChatContractError:
    return ChatContractError(400, "invalid_request", message)


def _unsupported(message: str) -> ChatContractError:
    return ChatContractError(422, "unsupported_feature", message)


def resolve_reasoning_profile(body_effort: Any = None, effort_header: str | None = None,
                              profile_header: str | None = None) -> str | None:
    aliases = {"none": "off", "minimal": "off", "medium": "standard", "high": "max", "xhigh": "max"}

    def normalize(value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise _invalid("reasoning profile must be a string")
        result = aliases.get(value.strip().lower(), value.strip().lower())
        if result not in {"off", "low", "standard", "max"}:
            raise _invalid("reasoning profile must be off, low, standard, or max")
        return result

    body_profile = normalize(body_effort)
    effort_profile = normalize(effort_header)
    explicit_profile = normalize(profile_header)
    supplied = [value for value in (body_profile, effort_profile, explicit_profile) if value is not None]
    if len(set(supplied)) > 1:
        raise _invalid("conflicting reasoning controls were supplied")
    return explicit_profile or effort_profile or body_profile


def validate_chat_request(body: dict[str, Any]) -> None:
    """Validate every public semantic field before route selection or provider invocation.

    Unknown semantic fields deliberately fail closed. The accepted fields are also listed in the OpenAPI contract.
    """
    unknown = set(body) - _TOP_LEVEL
    if unknown:
        raise _unsupported(f"unsupported chat request field(s): {', '.join(sorted(map(str, unknown)))}")
    if not isinstance(body.get("messages"), list) or not body["messages"]:
        raise _invalid("messages must be a non-empty array")
    if "model" in body and body["model"] is not None and not isinstance(body["model"], str):
        raise _invalid("model must be a string")
    if "stream" in body and not isinstance(body["stream"], bool):
        raise _invalid("stream must be a boolean")
    if "cache" in body and not isinstance(body["cache"], bool):
        raise _invalid("cache must be a boolean")
    if "n" in body:
        value = body["n"]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise _invalid("n must be a positive integer")
        if value != 1:
            raise _unsupported("this gateway contract supports n=1 only")
    if "max_tokens" in body and "max_completion_tokens" in body:
        raise _invalid("max_tokens and max_completion_tokens cannot both be supplied")
    for key in ("max_tokens", "max_completion_tokens", "seed", "top_k"):
        if key in body and (isinstance(body[key], bool) or not isinstance(body[key], int) or body[key] < (1 if key != "seed" else 0)):
            raise _invalid(f"{key} must be an integer in the supported range")
    for key in ("temperature", "top_p", "presence_penalty", "frequency_penalty"):
        if key in body and (isinstance(body[key], bool) or not isinstance(body[key], (int, float))):
            raise _invalid(f"{key} must be numeric")
    for key in ("temperature", "top_p"):
        upper = 2 if key == "temperature" else 1
        if key in body and not 0 <= body[key] <= upper:
            raise _invalid(f"{key} must be between 0 and {upper}")
    for key in ("presence_penalty", "frequency_penalty"):
        if key in body and not -2 <= body[key] <= 2:
            raise _invalid(f"{key} must be between -2 and 2")
    if "stop" in body and not (isinstance(body["stop"], str) or
                               isinstance(body["stop"], list) and len(body["stop"]) <= 4
                               and all(isinstance(value, str) for value in body["stop"])):
        raise _invalid("stop must be a string or an array of at most four strings")
    if "reasoning_effort" in body:
        if not isinstance(body["reasoning_effort"], str) or body["reasoning_effort"] not in {"none", "minimal", "low", "medium", "high", "xhigh"}:
            raise _invalid("reasoning_effort must be none, minimal, low, medium, high, or xhigh")
    if "parallel_tool_calls" in body and not isinstance(body["parallel_tool_calls"], bool):
        raise _invalid("parallel_tool_calls must be a boolean")
    if body.get("parallel_tool_calls") and not body.get("tools"):
        raise _invalid("parallel_tool_calls requires at least one tool")
    if "stream_options" in body:
        options = body["stream_options"]
        if not body.get("stream") or not isinstance(options, dict) or set(options) - {"include_usage"}:
            raise _unsupported("stream_options supports only include_usage on streaming requests")
        if "include_usage" in options and not isinstance(options["include_usage"], bool):
            raise _invalid("stream_options.include_usage must be a boolean")
        if options.get("include_usage") is False:
            raise _unsupported("stream_options.include_usage=false is unsupported; omit stream_options or set include_usage=true")
    for message in body["messages"]:
        if not isinstance(message, dict):
            raise _invalid("each message must be an object")
        extra = set(message) - _MESSAGE_KEYS
        if extra:
            raise _unsupported(f"unsupported message field(s): {', '.join(sorted(map(str, extra)))}")
        role = message.get("role")
        if not isinstance(role, str) or role not in _ROLES:
            raise _invalid("message role must be system, developer, user, assistant, or tool")
        content = message.get("content")
        if content is not None and not isinstance(content, (str, list)):
            raise _invalid("message content must be a string, content-part array, or null")
        if isinstance(content, list):
            for part in content:
                if not isinstance(part, dict) or not isinstance(part.get("type"), str):
                    raise _invalid("content parts must be typed objects")
                part_type = part["type"]
                if part_type in _UNSUPPORTED_PARTS:
                    raise _unsupported(f"content part type {part_type!r} is not supported")
                if part_type == "text":
                    if set(part) != {"type", "text"} or not isinstance(part.get("text"), str):
                        raise _invalid("text content parts require only a string text field")
                elif part_type == "image_url":
                    image = part.get("image_url")
                    if set(part) != {"type", "image_url"} or not isinstance(image, (str, dict)):
                        raise _invalid("image_url parts require a URL string or image_url object")
                    if isinstance(image, dict) and not isinstance(image.get("url"), str):
                        raise _invalid("image_url.url must be a string")
                elif part_type == "input_image":
                    if set(part) - {"type", "image_url", "url", "detail"} or not (
                        isinstance(part.get("image_url"), str) or isinstance(part.get("url"), str)
                    ):
                        raise _invalid("input_image parts require image_url or url")
                else:
                    raise _unsupported(f"content part type {part_type!r} is not supported")
    if "tools" in body:
        tools = body["tools"]
        if not isinstance(tools, list):
            raise _invalid("tools must be an array")
        for tool in tools:
            if not isinstance(tool, dict) or tool.get("type") != "function" or not isinstance(tool.get("function"), dict):
                raise _unsupported("only function tools are supported")
            function = tool["function"]
            extra = set(function) - {"name", "description", "parameters", "strict"}
            if extra:
                raise _unsupported(f"unsupported function tool field(s): {', '.join(sorted(map(str, extra)))}")
            if not isinstance(function.get("name"), str) or not function["name"]:
                raise _invalid("function tool name is required")
            if "description" in function and not isinstance(function["description"], str):
                raise _invalid("function tool description must be a string")
            if "parameters" in function and not isinstance(function["parameters"], dict):
                raise _invalid("function tool parameters must be a JSON schema object")
            anchor_schema_patterns(function.get("parameters", {}))
            if "strict" in function and not isinstance(function["strict"], bool):
                raise _invalid("function tool strict must be a boolean")
            if function.get("strict") is True:
                raise _unsupported("strict function-tool schema enforcement is not supported by this gateway contract")
    if "tool_choice" in body:
        choice = body["tool_choice"]
        if not (choice in {"none", "auto", "required"} if isinstance(choice, str) else
                isinstance(choice, dict) and set(choice) == {"type", "function"} and choice.get("type") == "function"
                and isinstance(choice.get("function"), dict) and isinstance(choice["function"].get("name"), str)):
            raise _invalid("tool_choice must be none, auto, required, or a function choice object")
        if choice != "none" and not body.get("tools"):
            raise _invalid("tool_choice requires at least one tool")
    if "response_format" in body:
        response_format = body["response_format"]
        if not isinstance(response_format, dict) or not isinstance(response_format.get("type"), str) or response_format.get("type") not in {"text", "json_object", "json_schema"}:
            raise _unsupported("response_format supports text, json_object, and json_schema")
        allowed_format_fields = {"type", "json_schema"} if response_format["type"] == "json_schema" else {"type"}
        extra = set(response_format) - allowed_format_fields
        if extra:
            raise _unsupported(f"unsupported response_format field(s): {', '.join(sorted(map(str, extra)))}")
        if response_format["type"] == "json_schema" and not isinstance(response_format.get("json_schema"), dict):
            raise _invalid("json_schema response_format requires a json_schema object")
        if response_format["type"] == "json_schema":
            schema_fields = set(response_format["json_schema"]) - {"name", "description", "schema", "strict"}
            if schema_fields or not isinstance(response_format["json_schema"].get("name"), str) \
                    or "schema" not in response_format["json_schema"]:
                raise _invalid("json_schema requires name and schema and supports only description/strict options")
            if not isinstance(response_format["json_schema"]["schema"], dict):
                raise _invalid("json_schema schema must be an object")
            anchor_schema_patterns(response_format["json_schema"]["schema"])
    for message in body["messages"]:
        if "name" in message and not isinstance(message["name"], str):
            raise _invalid("message name must be a string")
        if "tool_call_id" in message and not isinstance(message["tool_call_id"], str):
            raise _invalid("message tool_call_id must be a string")
        if "tool_calls" in message:
            calls = message["tool_calls"]
            if not isinstance(calls, list):
                raise _invalid("message tool_calls must be an array")
            for call in calls:
                if not isinstance(call, dict) or set(call) - {"id", "type", "function"}:
                    raise _unsupported("unsupported tool call history fields")
                function = call.get("function")
                if call.get("type") != "function" or not isinstance(function, dict) \
                        or set(function) - {"name", "arguments"}:
                    raise _invalid("tool call history must use function name and arguments")
                if not isinstance(function.get("name"), str) or not isinstance(function.get("arguments"), str):
                    raise _invalid("tool call history function name and arguments must be strings")
                function["arguments"] = repair_tool_call_arguments(function["arguments"])
                if "id" in call and not isinstance(call["id"], str):
                    raise _invalid("tool call history id must be a string")
