"""OpenAI-compatible completion transport, SSE framing and cancellation."""
from __future__ import annotations

import http.client
import json
import queue
import threading
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable

from .failover import ProviderError


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate provider field")
    return fields


def _merge_usage(usage: dict[str, Any], update: dict[str, Any]) -> None:
    """Merge partial usage frames without erasing earlier exact token counts."""
    for key, value in update.items():
        if key.endswith("_tokens_details"):
            if isinstance(value, dict):
                details = usage.setdefault(key, {})
                for field, count in value.items():
                    if not field.endswith("_tokens") or (type(count) is int and count >= 0):
                        details[field] = count
        elif not key.endswith("_tokens") or (type(value) is int and value >= 0):
            usage[key] = value


def _merge_tool_fragment(calls: dict[int, dict[str, Any]], fragment: Any) -> None:
    if not isinstance(fragment, dict) or fragment.get("type") not in (None, "function"):
        raise ProviderError("invalid provider tool fragment")
    index = fragment.get("index")
    if type(index) is not int or index < 0:
        raise ProviderError("invalid provider tool index")
    current = calls.setdefault(index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
    identifier = fragment.get("id")
    if identifier is not None:
        if not isinstance(identifier, str) or (identifier and current["id"] and identifier != current["id"]):
            raise ProviderError("invalid or conflicting provider tool ID")
        if identifier:
            current["id"] = identifier
    function = fragment.get("function")
    if function is None:
        return
    if not isinstance(function, dict):
        raise ProviderError("invalid provider tool function")
    for key in ("name", "arguments"):
        part = function.get(key)
        if part is not None:
            if not isinstance(part, str):
                raise ProviderError("invalid provider tool function field")
            current["function"][key] += part


def reasoning_of(value: dict[str, Any]) -> str:
    """The reasoning text from a worker message or delta.

    llama.cpp uses ``reasoning_content``; vLLM 0.34 renamed the field to
    ``reasoning`` (entrypoints/openai/chat_completion/protocol.py deliberately maps the
    deprecated name). Accept both so a vLLM worker reaches the same downstream contract.
    """
    text = value.get("reasoning_content")
    if not isinstance(text, str):
        text = value.get("reasoning")
    return text if isinstance(text, str) else ""


def normalize_reasoning_delta(delta: dict[str, Any], *, thinking: bool = False) -> dict[str, Any]:
    """Stream explicit reasoning_content only under the effective thinking policy."""
    public = {key: value for key, value in delta.items() if key not in {"reasoning", "reasoning_content"}}
    if thinking and isinstance(delta.get("reasoning_content"), str):
        public["reasoning_content"] = delta["reasoning_content"]
    return public


class StreamCancellation(threading.Event):
    """Interrupt a blocking header or SSE read as soon as the downstream disconnects."""

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._socket = None

    def bind(self, sock: Any) -> None:
        with self._lock:
            self._socket = sock
            if self.is_set():
                self._interrupt()

    def _interrupt(self) -> None:
        if self._socket is not None:
            try:
                self._socket.shutdown(2)
            except OSError:
                pass

    def set(self) -> None:
        super().set()
        with self._lock:
            self._interrupt()


class RequestCancelled(RuntimeError):
    """The gateway closed the worker connection because the client left or the deadline passed (R1/R7)."""


def _remaining(deadline: float, cancel: threading.Event | None) -> float:
    if cancel is not None and cancel.is_set():
        raise RequestCancelled()
    budget = deadline - time.monotonic()
    if budget <= 0:
        raise TimeoutError("worker call exceeded its deadline")
    return budget


@dataclass
class InMemoryAdapter:
    content: str
    calls: int = 0

    def complete(self, request: dict[str, Any], timeout: float) -> dict[str, Any]:
        self.calls += 1
        return {"content": self.content, "tool_calls": []}


@dataclass
class OpenAIProviderAdapter:
    endpoint: str
    auth_token: str
    model_id: str | None = None
    gateway_peer: bool = False
    # The gateway can abort a call mid-generation by closing the worker connection (R1); engines stop generating
    # when the client connection closes.
    supports_cancel = True
    supports_streaming = True

    def _send(self, path: str, payload: bytes, headers: dict[str, str], timeout: float,
              cancel: threading.Event | None) -> tuple[int, bytes]:
        deadline = time.monotonic() + timeout

        _remaining(deadline, cancel)
        parts = urllib.parse.urlsplit(self.endpoint.rstrip("/") + path)
        connection_cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        connection = connection_cls(parts.hostname, parts.port, timeout=timeout)
        outcome: dict[str, Any] = {}

        def call() -> None:
            try:
                connection.timeout = _remaining(deadline, cancel)
                connection.request("POST", parts.path, body=payload, headers=headers)
                _remaining(deadline, cancel)
                response = connection.getresponse()
                try:
                    _remaining(deadline, cancel)
                except (RequestCancelled, TimeoutError):
                    # A connection-close response can already own the socket.
                    response.close()
                    raise
                outcome["status"] = response.status
                outcome["body"] = response.read()
            except BaseException as error:  # noqa: BLE001 - re-raised in the caller thread below
                outcome["error"] = error

        worker = threading.Thread(target=call, daemon=True, name="worker-call")
        worker.start()
        try:
            while worker.is_alive():
                worker.join(min(0.2, _remaining(deadline, cancel)))
            _remaining(deadline, cancel)
        except (RequestCancelled, TimeoutError):
            # Closing the socket is what makes the engine stop generating and free its slot.
            try:
                if connection.sock is not None:
                    connection.sock.shutdown(2)
            except OSError:
                pass
            try:
                connection.close()
            except OSError:
                # Keep the original cancellation or deadline and still join the worker.
                pass
            worker.join(2.0)
            raise
        try:
            connection.close()
        finally:
            _remaining(deadline, cancel)
        error = outcome.get("error")
        if isinstance(error, ConnectionRefusedError) and "status" not in outcome:
            raise ProviderError(f"provider connection failed: {error}", pre_generation=True) from error
        if isinstance(error, TimeoutError):
            raise error
        if error is not None:
            raise ProviderError(f"provider request failed: {error}") from error
        return outcome["status"], outcome["body"]

    def complete(self, request: dict[str, Any], timeout: float, cancel: threading.Event | None = None,
                 on_stream_start: Callable[[], None] | None = None,
                 on_stream_chunk: Callable[[dict[str, Any]], None] | None = None,
                 trace_context: Any = None) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        template = request.get("chat_template_kwargs")
        thinking = isinstance(template, dict) and template.get("enable_thinking") is True
        provider_request = dict(request)
        # `cache` is a gateway extension that controls response-cache eligibility; providers must never receive it.
        provider_request.pop("cache", None)
        if self.gateway_peer:
            # The child gateway accepts public contract fields, not the provider-specific reasoning controls
            # produced by this gateway's planning step. Translate the effective toggle back to the shared API.
            # Planning may add max_tokens while retaining the public max_completion_tokens alias. The child
            # validates the public contract and rejects requests containing both names, so send one canonical limit.
            provider_request.pop("max_completion_tokens", None)
            template_kwargs = provider_request.pop("chat_template_kwargs", None)
            provider_request.pop("thinking_budget_tokens", None)
            provider_request.pop("reasoning_budget_tokens", None)
            if isinstance(template_kwargs, dict):
                if "enable_thinking" in template_kwargs:
                    enabled = template_kwargs["enable_thinking"]
                    if not isinstance(enabled, bool):
                        raise ProviderError("gateway peer reasoning control must be boolean")
                    effort = provider_request.get("reasoning_effort")
                    provider_request["reasoning_effort"] = (effort if effort in ("low", "medium") else "high") if enabled else "none"
        if self.model_id is not None:
            provider_request["model"] = self.model_id
        streaming = bool(request.get("stream"))
        provider_request["stream"] = streaming
        if streaming:
            if on_stream_start is None or on_stream_chunk is None:
                raise ProviderError("streaming requires gateway stream callbacks")
            output = self._complete_stream(provider_request, _remaining(deadline, cancel), cancel,
                                           on_stream_start, on_stream_chunk, trace_context=trace_context, thinking=thinking)
            _remaining(deadline, cancel)
            return output
        provider_request.pop("stream_options", None)
        payload = json.dumps(provider_request).encode()
        headers = {"Content-Type": "application/json"}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        if trace_context is not None and hasattr(trace_context, "to_headers"):
            headers.update(trace_context.to_headers())
        status, raw = self._send("/v1/chat/completions", payload, headers, _remaining(deadline, cancel), cancel)
        _remaining(deadline, cancel)
        if status >= 400:
            body = raw.decode(errors="replace")[:512]
            # An HTTP response proves the provider received the request; 503 does not prove it
            # rejected the request before generation or side effects began.
            raise ProviderError(f"provider HTTP {status}: {body}", status=status, body=body)
        try:
            body = json.loads(raw.decode(), object_pairs_hook=_unique_fields)
        except (ValueError, UnicodeDecodeError) as error:
            raise ProviderError(f"provider request failed: {error}") from error
        if not isinstance(body, dict) or body.get("error") is not None:
            raise ProviderError("invalid provider completion envelope")
        choices = body.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ProviderError("provider returned a choice count outside the gateway n=1 contract")
        choice = choices[0]
        if type(choice.get("index")) is not int or choice["index"] != 0:
            raise ProviderError("provider returned a missing or non-zero choice index for the gateway n=1 contract")
        message = choice.get("message") or {}
        if choice.get("error") is not None or not isinstance(message, dict) or message.get("error") is not None:
            raise ProviderError("invalid provider completion message")
        content = message.get("content")
        output = {
            "content": content if isinstance(content, str) else "",
            "tool_calls": message.get("tool_calls", []),
            "provider_status": status,
            "provider_finish_reason": choice.get("finish_reason"),
        }
        reasoning_text = reasoning_of(message)
        if reasoning_text:
            output["reasoning_content"] = reasoning_text
        if isinstance(body.get("usage"), dict):
            output["usage"] = body["usage"]
        if isinstance(body.get("timings"), dict):
            output["timings"] = body["timings"]
        _remaining(deadline, cancel)
        return output

    def _complete_stream(self, provider_request: dict[str, Any], timeout: float,
                         cancel: threading.Event | None, on_start: Callable[[], None],
                         on_chunk: Callable[[dict[str, Any]], None],
                         trace_context: Any = None, *, thinking: bool = False) -> dict[str, Any]:
        """Read real OpenAI-compatible SSE while forwarding deltas and retaining the full response for validation."""
        deadline = time.monotonic() + timeout

        def remaining() -> float:
            return _remaining(deadline, cancel)

        parts = urllib.parse.urlsplit(self.endpoint.rstrip("/") + "/v1/chat/completions")
        connection_cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        connection = connection_cls(parts.hostname, parts.port, timeout=timeout)
        headers = {"Content-Type": "application/json"}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        if trace_context is not None and hasattr(trace_context, "to_headers"):
            headers.update(trace_context.to_headers())
        payload = json.dumps(provider_request).encode()
        reader: threading.Thread | None = None
        messages: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=16)
        stopped = threading.Event()

        def publish(item: tuple[str, Any]) -> None:
            # A callback can fail while the reader is waiting for queue space.
            while not stopped.is_set():
                try:
                    messages.put(item, timeout=0.05)
                    return
                except queue.Full:
                    continue

        upstream_socket = None
        response = None
        try:
            try:
                connection.timeout = remaining()
                connection.request("POST", parts.path, body=payload, headers=headers)
                upstream_socket = connection.sock
                if isinstance(cancel, StreamCancellation):
                    cancel.bind(upstream_socket)
                remaining()
                response = connection.getresponse()
                remaining()
            except ConnectionRefusedError as error:
                # A refused connection is authoritative evidence no HTTP request was dispatched.
                raise ProviderError(f"provider connection failed: {error}", pre_generation=True) from error
            except ConnectionResetError as error:
                # A reset can occur after request bytes reached the provider, so execution is unknown.
                raise ProviderError(f"provider connection failed: {error}") from error
            if response.status >= 400:
                body = response.read(512).decode(errors="replace")
                raise ProviderError(f"provider HTTP {response.status}: {body}", status=response.status,
                                    body=body)
            on_start()
            remaining()

            def read_events() -> None:
                data_lines: list[bytes] = []
                try:
                    while not stopped.is_set():
                        line = response.readline()
                        if not line:
                            if data_lines:
                                publish(("data", b"\n".join(data_lines)))
                            publish(("eof", None))
                            return
                        if line in (b"\n", b"\r\n"):
                            if data_lines:
                                publish(("data", b"\n".join(data_lines)))
                                data_lines.clear()
                        elif line.startswith(b"data:"):
                            data_lines.append(line[5:].strip())
                except BaseException as error:  # forwarded to the consumer thread  # noqa: BLE001 - defensive blind except is intentional
                    publish(("error", error))

            reader = threading.Thread(target=read_events, daemon=True, name="provider-sse-reader")
            reader.start()
            content: list[str] = []
            reasoning: list[str] = []
            tool_calls: dict[int, dict[str, Any]] = {}
            finish_reason: str | None = None
            usage: dict[str, Any] | None = None
            saw_done = False
            while True:
                try:
                    kind, value = messages.get(timeout=min(0.1, remaining()))
                except queue.Empty:
                    continue
                remaining()
                if kind == "error":
                    raise ProviderError(f"provider stream failed: {type(value).__name__}") from value
                if kind == "eof":
                    break
                raw = value.decode(errors="replace")
                if raw == "[DONE]":
                    saw_done = True
                    break
                try:
                    event = json.loads(raw, object_pairs_hook=_unique_fields)
                except ValueError as error:
                    raise ProviderError("provider returned malformed SSE data") from error
                if not isinstance(event, dict):
                    raise ProviderError("invalid provider SSE event")
                if event.get("error"):
                    raise ProviderError("provider SSE error", body=raw)
                choices = event.get("choices", [])
                if not isinstance(choices, list):
                    raise ProviderError("invalid provider stream choices")
                if choices:
                    if finish_reason is not None:
                        raise ProviderError("provider sent a choice after terminal finish")
                    if len(choices) != 1 or not isinstance(choices[0], dict):
                        raise ProviderError("provider stream returned multiple choices for the gateway n=1 contract")
                    choice = choices[0]
                    if type(choice.get("index")) is not int or choice["index"] != 0:
                        raise ProviderError("provider stream returned a missing or non-zero choice index for the gateway n=1 contract")
                    delta = choice.get("delta")
                    if delta is None:
                        delta = {}
                    if not isinstance(delta, dict):
                        raise ProviderError("invalid provider stream delta")
                    if isinstance(delta.get("content"), str):
                        content.append(delta["content"])
                    reasoning_text = reasoning_of(delta)
                    if reasoning_text:
                        reasoning.append(reasoning_text)
                    fragments = delta.get("tool_calls")
                    if fragments is not None:
                        if not isinstance(fragments, list):
                            raise ProviderError("invalid provider tool fragments")
                        for fragment in fragments:
                            _merge_tool_fragment(tool_calls, fragment)
                    if choice.get("finish_reason") is not None:
                        if not isinstance(choice["finish_reason"], str) or not choice["finish_reason"].strip():
                            raise ProviderError("invalid provider stream finish reason")
                        finish_reason = choice["finish_reason"]
                if isinstance(event.get("usage"), dict) and event["usage"]:
                    if usage is None:
                        usage = {}
                    _merge_usage(usage, event["usage"])
                # A normalized frame: the gateway owns its response id/model and sends its own final frame.
                if choices:
                    chunk = {"choices": [{"index": choices[0].get("index", 0),
                                          "delta": normalize_reasoning_delta(delta, thinking=thinking),
                                          "finish_reason": None}]}
                    remaining()
                    on_chunk(chunk)
            remaining()
            if not saw_done and finish_reason is None:
                # The connection ended with neither a finish chunk nor [DONE]: the worker died or was killed mid-generation.
                # Reporting that as a normal "stop" would hand the client a truncated answer as if it were complete.
                raise ProviderError("provider stream ended before completion") from http.client.IncompleteRead(b"")
            return {"content": "".join(content), "reasoning_content": "".join(reasoning),
                    "tool_calls": [tool_calls[i] for i in sorted(tool_calls)], "provider_status": response.status,
                    "provider_finish_reason": finish_reason, "usage": usage}
        except (OSError, http.client.HTTPException, ProviderError) as error:
            if cancel is not None and cancel.is_set():
                raise RequestCancelled() from error
            raise
        finally:
            stopped.set()
            if isinstance(cancel, StreamCancellation):
                cancel.bind(None)
            # Wake the reader before closing its buffered file, even on a callback exception.
            if upstream_socket is not None and reader is not None and reader.is_alive():
                try:
                    upstream_socket.shutdown(2)
                except OSError:
                    pass
            try:
                try:
                    if response is not None:
                        response.close()
                finally:
                    connection.close()
            finally:
                if reader is not None and reader.ident is not None:
                    reader.join(1.0)
                # Closing the transport can itself trigger cancellation or exhaust the budget.
                remaining()
