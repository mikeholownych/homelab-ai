"""Responses API translation at the ASGI chat boundary."""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Callable, Iterator
from uuid import uuid4

from orchestrator_runtime.state import StateCache

from .chat_contract import ChatContractError, validate_chat_request

Object = dict[str, Any]


def valid_stream_delta(delta: Any) -> bool:
    """Validate a whole fragment before publishing any of its output items."""
    if not isinstance(delta, dict):
        return False
    for key in ("content", "reasoning_content"):
        if delta.get(key) is not None and not isinstance(delta[key], str):
            return False
    calls = delta.get("tool_calls")
    if calls is None:
        return True
    if not isinstance(calls, list):
        return False
    for pos, call in enumerate(calls):
        if not isinstance(call, dict):
            return False
        index = call.get("index", pos)
        if type(index) is not int or index < 0:
            return False
        if call.get("id") is not None and not isinstance(call["id"], str):
            return False
        fn = call.get("function")
        if fn is not None and (not isinstance(fn, dict) or any(
                fn.get(key) is not None and not isinstance(fn[key], str) for key in ("name", "arguments"))):
            return False
    return True


def _invalid(message: str) -> ChatContractError:
    return ChatContractError(400, "invalid_request", message)


def _unsupported(message: str) -> ChatContractError:
    return ChatContractError(422, "unsupported_feature", message)


def _text(item: Object, key: str) -> str:
    value = item.get(key)
    if not isinstance(value, str):
        raise _invalid(f"{key} must be a string")
    return value


def _content(value: Any) -> str | list[Object]:
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        raise _invalid("expected text or a content array")
    parts = []
    for part in value:
        if not isinstance(part, dict):
            raise _invalid("invalid content part")
        if part.get("type") in ("input_text", "output_text"):
            parts.append({"type": "text", "text": _text(part, "text")})
        elif part.get("type") == "input_image":
            parts.append(part)
        else:
            raise _unsupported("unsupported Responses content part")
    return parts


def _messages(body: Object) -> list[Object]:
    messages: list[Object] = []
    if body.get("instructions") is not None:
        messages.append({"role": "system", "content": _text(body, "instructions")})
    items = body.get("input")
    if isinstance(items, str):
        items = [{"role": "user", "content": items}]
    if not isinstance(items, list) or not items:
        raise _invalid("input must be text or a non-empty array")
    start = len(messages)
    for item in items:
        if not isinstance(item, dict):
            raise _invalid("input items must be objects")
        kind = item.get("type", "message")
        if kind == "message":
            role = _text(item, "role")
            if role not in ("user", "assistant", "developer", "system"):
                raise _invalid("unsupported message role")
            messages.append({"role": role, "content": _content(item.get("content"))})
        elif kind == "function_call":
            if not messages or messages[-1]["role"] != "assistant":
                messages.append({"role": "assistant", "content": None})
            messages[-1].setdefault("tool_calls", []).append({
                "id": _text(item, "call_id"), "type": "function",
                "function": {"name": _text(item, "name"), "arguments": _text(item, "arguments")},
            })
        elif kind == "function_call_output":
            messages.append({"role": "tool", "tool_call_id": _text(item, "call_id"),
                             "content": _content(item.get("output"))})
        elif kind == "reasoning":
            # Only replay public summaries as assistant history, never as call arguments.
            summary = item.get("summary", [])
            if not isinstance(summary, list) or any(not isinstance(p, dict) or
                                                    p.get("type") != "summary_text" for p in summary):
                raise _invalid("invalid reasoning summary")
            if summary:
                messages.append({"role": "assistant", "content": "\n".join(_text(p, "text") for p in summary)})
        else:
            raise _unsupported("unsupported Responses input item")
    if len(messages) == start:
        raise _invalid("input contains no usable messages")
    return messages


class HistoryUnavailable(RuntimeError):
    """The requested conversation could not be safely replayed."""


class ResponseStore:
    """Gateway-local LRU with fixed expiry from completion and client-scoped keys."""

    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        self.cache = StateCache("responses", 256)

    def get(self, client: str, response_id: str) -> list[Object] | None:
        try:
            history = self.cache.access(json.dumps([client, response_id]), self.clock())
        except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError):
            raise HistoryUnavailable from None
        return history

    def put(self, client: str, response_id: str, history: list[Object]) -> None:
        self.cache.access(json.dumps([client, response_id]), self.clock(), history)

    def prepare(self, body: Object, client: str) -> tuple[Object, Response]:
        fields = body.copy()
        store = fields.pop("store", True)
        if not isinstance(store, bool):
            raise _invalid("store must be a boolean")
        previous = fields.pop("previous_response_id", None)
        chat = to_chat(fields)
        offset = 1 if fields.get("instructions") is not None else 0
        if previous is not None:
            if not store or not isinstance(previous, str):
                raise _invalid("previous_response_id requires a string ID and store enabled")
            history = self.get(client, previous)
            if history is None:
                raise _invalid("previous_response_id not found or expired")
            try:
                validate_chat_request({"messages": history})
            except ChatContractError:
                raise HistoryUnavailable from None
            for message in history:
                calls = message.get("tool_calls")
                if message.get("content") is None and not calls:
                    raise HistoryUnavailable
                if calls and (message["role"] != "assistant" or any("id" not in call for call in calls)):
                    raise HistoryUnavailable
                if message["role"] == "tool" and "tool_call_id" not in message:
                    raise HistoryUnavailable
            # Request instructions must precede replay, including pending tool calls.
            chat["messages"][offset:offset] = history

        def save(response: Object) -> None:
            output = response["output"]
            prior = _messages({"input": output}) if output else []
            self.put(client, response["id"], chat["messages"][offset:] + prior)

        return chat, Response(chat["model"], save if store else None)


def to_chat(body: Object) -> Object:
    """Translate before normal chat validation, policy evaluation and dispatch."""
    direct = {"model", "temperature", "top_p", "top_k", "stream", "parallel_tool_calls"}
    allowed = direct | {"instructions", "input", "tools", "tool_choice", "max_output_tokens",
                        "reasoning", "include", "metadata", "prompt_cache_key", "text",
                        "client_metadata", "service_tier", "safety_identifier", "stream_options"}
    if set(body) - allowed:
        raise _unsupported("unsupported Responses request fields")
    if not _text(body, "model").strip():
        raise _invalid("model is required")
    chat = {k: body[k] for k in direct if k in body}
    chat["messages"] = _messages(body)
    if "max_output_tokens" in body:
        chat["max_tokens"] = body["max_output_tokens"]
    if body.get("reasoning") is not None:
        reasoning = body["reasoning"]
        if not isinstance(reasoning, dict):
            raise _invalid("reasoning must be an object")
        if reasoning.get("effort") is not None:
            chat["reasoning_effort"] = reasoning["effort"]
    if "tools" in body:
        if not isinstance(body["tools"], list):
            raise _invalid("tools must be an array")
        chat["tools"] = []
        for tool in body["tools"]:
            if not isinstance(tool, dict) or tool.get("type") != "function":
                raise _unsupported("only function tools are supported")
            chat["tools"].append({"type": "function", "function": {k: v for k, v in tool.items() if k != "type"}})
    choice = body.get("tool_choice")
    if isinstance(choice, dict):
        if choice.get("type") != "function":
            raise _unsupported("unsupported tool choice")
        choice = {"type": "function", "function": {"name": _text(choice, "name")}}
    if choice is not None and (chat.get("tools") or choice != "auto"):
        chat["tool_choice"] = choice
    if not chat.get("tools"):
        chat.pop("parallel_tool_calls", None)
    text = body.get("text", {})
    if not isinstance(text, dict):
        raise _invalid("text must be an object")
    fmt = text.get("format")
    if isinstance(fmt, dict) and fmt.get("type") == "json_schema":
        fmt = {"type": "json_schema", "json_schema": {k: v for k, v in fmt.items() if k != "type"}}
    if fmt is not None:
        chat["response_format"] = fmt
    if chat.get("stream"):
        chat["stream_options"] = {"include_usage": True}
    return chat


def _response_usage(usage: Any) -> Object | None:
    """Only report a breakdown when both nonnegative counts are known or derivable."""
    if not isinstance(usage, dict):
        return None

    def count(key: str) -> int | None:
        value = usage.get(key)
        return value if type(value) is int and value >= 0 else None

    prompt = count("prompt_tokens")
    generated = count("completion_tokens")
    total = count("total_tokens")
    if total is not None:
        if prompt is None and generated is not None:
            prompt = total - generated
        elif generated is None and prompt is not None:
            generated = total - prompt
    if prompt is None or generated is None or min(prompt, generated) < 0:
        return None
    return {"input_tokens": prompt, "output_tokens": generated, "total_tokens": prompt + generated}


class Response:
    """Own one response ID and stable output indices across interleaved deltas."""

    def __init__(self, model: str, save: Callable[[Object], None] | None = None):
        self.save = save
        self.items: list[Object] = []
        self.indices: dict[str | int, int] = {}
        self.sequence = 0
        self.data: Object = {"id": "resp_" + uuid4().hex, "object": "response",
                             "created_at": int(time.time()), "status": "in_progress",
                             "error": None, "incomplete_details": None, "model": model,
                             "output": self.items, "usage": None}

    def event(self, kind: str, **fields: Any) -> bytes:
        name = "response." + kind
        payload = {"type": name, "sequence_number": self.sequence, **fields}
        self.sequence += 1
        return f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n".encode()

    def _add(self, key: str | int, prefix: str, **fields: Any) -> bytes:
        index = len(self.items)
        self.indices[key] = index
        item = {"id": prefix + uuid4().hex, "status": "in_progress", **fields}
        self.items.append(item)
        return self.event("output_item.added", output_index=index, item=item)

    def delta(self, delta: Object) -> Iterator[bytes]:
        for key in ("reasoning_content", "content"):
            fragment = delta.get(key)
            if not fragment:
                continue
            reasoning = key == "reasoning_content"
            if key not in self.indices:
                if reasoning:
                    yield self._add(key, "rs_", type="reasoning", summary=[])
                else:
                    yield self._add(key, "msg_", type="message", role="assistant", content=[])
            index = self.indices[key]
            item = self.items[index]
            parts = item["summary" if reasoning else "content"]
            ref = {"item_id": item["id"], "output_index": index,
                   "summary_index" if reasoning else "content_index": 0}
            if not parts:
                parts.append({"type": "summary_text", "text": ""} if reasoning else
                             {"type": "output_text", "text": "", "annotations": []})
                yield self.event("reasoning_summary_part.added" if reasoning else "content_part.added",
                                 **ref, part=parts[0])
            parts[0]["text"] += fragment
            yield self.event("reasoning_summary_text.delta" if reasoning else "output_text.delta",
                             **ref, delta=fragment)
        for pos, call in enumerate(delta.get("tool_calls") or []):
            key = call.get("index", pos)
            fn = call.get("function") or {}
            if key not in self.indices:
                yield self._add(key, "fc_", type="function_call", call_id=call.get("id") or "call_" + uuid4().hex,
                                name=fn.get("name") or "", arguments="")
            elif fn.get("name"):
                self.items[self.indices[key]]["name"] += fn["name"]
            index = self.indices[key]
            item = self.items[index]
            if call.get("id"):
                item["call_id"] = call["id"]
            if fn.get("arguments"):
                item["arguments"] += fn["arguments"]
                yield self.event("function_call_arguments.delta", item_id=item["id"], output_index=index,
                                 delta=fn["arguments"])

    def finish(self, chat: Object) -> Iterator[bytes]:
        choice = chat["choices"][0]
        reason = choice.get("finish_reason")
        status = "incomplete" if reason in ("length", "content_filter") else "completed"
        if status == "incomplete":
            self.data["incomplete_details"] = {"reason": "max_output_tokens" if reason == "length" else reason}
        for index, item in enumerate(self.items):
            item["status"] = status
            ref = {"item_id": item["id"], "output_index": index}
            if item["type"] == "function_call":
                yield self.event("function_call_arguments.done", **ref, arguments=item["arguments"], name=item["name"])
            else:
                reasoning = item["type"] == "reasoning"
                part = item["summary" if reasoning else "content"][0]
                ref["summary_index" if reasoning else "content_index"] = 0
                yield self.event("reasoning_summary_text.done" if reasoning else "output_text.done",
                                 **ref, text=part["text"])
                yield self.event("reasoning_summary_part.done" if reasoning else "content_part.done", **ref, part=part)
            yield self.event("output_item.done", output_index=index, item=item)
        self.data["usage"] = _response_usage(chat.get("usage"))
        self.data["status"] = status
        if self.save is not None:
            try:
                self.save(self.data)
            except (sqlite3.Error, OSError):
                # The provider already completed. Do not promise replay after a failed write.
                self.data["store"] = False
        yield self.event(status, response=self.data)

    def failed(self, error: Object) -> bytes:
        for item in self.items:
            if item.get("status") == "in_progress":
                item["status"] = "incomplete"
        self.data.update(status="failed", error=error)
        return self.event("failed", response=self.data)

    def render(self, chat: Object, summary: str) -> Object:
        # Use the same item assembly for a single complete assistant message.
        message = dict(chat["choices"][0]["message"])
        if summary:
            message["reasoning_content"] = summary
        for _ in self.delta(message):
            pass
        for _ in self.finish(chat):
            pass
        return self.data


class InvalidCompactionSummary(ValueError):
    """The provider did not produce a replayable summary."""


class Compaction(Response):
    """Return replayable items without storing the summarizer's private prompt."""

    def __init__(self, recent: list[Object]):
        super().__init__("engineering/fast")
        self.recent = recent

    def render(self, chat: Object, summary: str) -> Object:
        choices = chat.get("choices")
        if (chat.get("error") is not None or not isinstance(choices, list)
                or len(choices) != 1 or not isinstance(choices[0], dict)):
            raise InvalidCompactionSummary
        choice = choices[0]
        message = choice.get("message")
        if (choice.get("finish_reason") != "stop" or not isinstance(message, dict)
                or choice.get("error") is not None or message.get("error") is not None
                or message.get("role", "assistant") != "assistant" or message.get("refusal") is not None
                or message.get("tool_calls") not in (None, []) or message.get("function_call") is not None
                or not isinstance(message.get("content"), str) or not message["content"].strip()):
            raise InvalidCompactionSummary
        data = super().render(chat, "")
        output = [item for item in data["output"] if item["type"] == "message"]
        return {"id": "cmp_" + uuid4().hex, "object": "response.compaction",
                "created_at": data["created_at"], "usage": data["usage"],
                "output": output + self.recent}


def compact(body: Object) -> tuple[Object, Compaction]:
    if set(body) - {"model", "instructions", "input", "prompt_cache_key"}:
        raise _unsupported("unsupported compaction fields")
    if not _text(body, "model").strip():
        raise _invalid("model is required")
    _messages(body)
    items = body["input"]
    if not isinstance(items, list):
        raise _invalid("compaction requires an input array")
    # Keep the last turn together, including any tool calls and results.
    turn = 0
    calls: dict[str, int] = {}
    pairs: list[tuple[int, int]] = []
    for index, item in enumerate(items):
        kind = item.get("type", "message")
        if kind == "message" and item.get("role") == "user":
            turn = index
        elif kind == "function_call":
            if item["call_id"] in calls:
                raise _invalid("duplicate pending function call")
            calls[item["call_id"]] = turn
        elif kind == "function_call_output":
            if item["call_id"] not in calls:
                raise _invalid("unmatched function call output")
            pairs.append((calls.pop(item["call_id"]), index))
    # Pending calls need their originating turn. Walk results backwards so moving
    # the boundary also retains any other calls whose results are now in scope.
    split = min(turn, min(calls.values(), default=turn))
    for origin, result in reversed(pairs):
        if result < split:
            break
        split = min(split, origin)
    if not any(item.get("type", "message") == "message" and item.get("role") == "user" for item in items[:split]):
        raise _invalid("no complete history to compact")
    instruction = "Summarize the conversation as concise context. Preserve decisions, constraints and open tasks."
    if body.get("instructions"):
        instruction += "\n" + body["instructions"]
    return {"model": "engineering/fast", "messages": [
        {"role": "system", "content": instruction},
        {"role": "user", "content": json.dumps(items[:split], ensure_ascii=False, separators=(",", ":"))},
    ], "max_tokens": 512}, Compaction(items[split:])
