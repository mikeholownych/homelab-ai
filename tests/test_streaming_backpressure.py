"""Tests for streaming backpressure and slow consumer disconnection."""
from __future__ import annotations

import json
import socket
import threading
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")
from starlette.testclient import TestClient

from orchestrator_gateway import AsgiServerWrapper, create_asgi_gateway
from orchestrator_runtime import CapabilityRegistry, EvidenceStore, OrchestratorRuntime
from tests.test_orchestrator_runtime import worker


class InfiniteStreamAdapter:
    supports_streaming = True
    supports_cancel = True

    def __init__(self):
        self.cancelled = False
        self.chunks_sent = 0

    def complete(self, request, timeout, cancel=None, on_stream_start=None, on_stream_chunk=None, **kwargs):
        if on_stream_start:
            on_stream_start()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if cancel and cancel.is_set():
                self.cancelled = True
                break
            try:
                on_stream_chunk({"choices": [{"index": 0, "delta": {"content": "token "}, "finish_reason": None}]})
                self.chunks_sent += 1
            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                break
            time.sleep(0.01)
        return {"content": "done", "tool_calls": []}


@pytest.mark.parametrize(("endpoint", "payload"), [
    ("/v1/chat/completions", {"messages": [{"role": "user", "content": "hi"}]}),
    ("/v1/responses", {"input": "hi"}),
])
def test_asgi_streaming_client_disconnect_cancels_worker(tmp_path, endpoint, payload):
    """Verify that when a client abruptly closes its TCP socket mid-stream, the upstream worker is canceled immediately."""
    w1 = worker("w1")
    adapter = InfiniteStreamAdapter()
    runtime = OrchestratorRuntime(
        CapabilityRegistry([w1]),
        {"w1": adapter},
        EvidenceStore(tmp_path / "evidence.jsonl"),
    )
    app = create_asgi_gateway(runtime, "test-secret-token", max_stream_queue_size=4, stream_queue_timeout=0.1)
    wrapper = AsgiServerWrapper(app, "127.0.0.1", 0, log_level="error")
    thread = threading.Thread(target=wrapper.serve_forever, daemon=True)
    thread.start()

    deadline = time.monotonic() + 5.0
    while not wrapper.server.started and time.monotonic() < deadline:
        time.sleep(0.01)

    try:
        assert wrapper.server.started
        port = wrapper.server.servers[0].sockets[0].getsockname()[1]
        body = json.dumps({"model": "engineering/w1", **payload, "stream": True})
        req = (
            f"POST {endpoint} HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Authorization: Bearer test-secret-token\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n\r\n{body}"
        )
        with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
            client.sendall(req.encode())
            data = bytearray()
            deadline = time.monotonic() + 3
            while b"token " not in data:
                remaining = deadline - time.monotonic()
                assert remaining > 0 and len(data) < 65536
                client.settimeout(remaining)
                chunk = client.recv(4096)
                assert chunk, "stream closed before first content token"
                data.extend(chunk)
            assert b"200 OK" in data and b"data:" in data
            assert runtime.admission.inflight("w1") == 1

        assert runtime.wait_idle(3)
        assert adapter.cancelled
        assert runtime.admission.inflight("w1") == runtime.inflight_count() == 0
        assert runtime.admission.queue_depth() == 0
    finally:
        wrapper.shutdown()
        thread.join(timeout=3.0)
        assert not thread.is_alive()


def test_asgi_streaming_normal_consumption(tmp_path):
    """Verify standard TestClient streaming completes cleanly."""
    w1 = worker("w1")

    class SimpleAdapter:
        supports_streaming = True
        supports_cancel = True

        def complete(self, request, timeout, cancel=None, on_stream_start=None, on_stream_chunk=None, **kwargs):
            if on_stream_start:
                on_stream_start()
            for i in range(5):
                on_stream_chunk({"choices": [{"index": 0, "delta": {"content": f"tok_{i} "}, "finish_reason": None}]})
            return {"content": "completed", "tool_calls": []}

    adapter = SimpleAdapter()
    runtime = OrchestratorRuntime(
        CapabilityRegistry([w1]),
        {"w1": adapter},
        EvidenceStore(tmp_path / "evidence.jsonl"),
    )
    app = create_asgi_gateway(runtime, "test-secret-token")
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-secret-token"}
    payload = {
        "model": "engineering/w1",
        "messages": [{"role": "user", "content": "stream tokens"}],
        "stream": True,
    }

    with client.stream("POST", "/v1/chat/completions", headers=headers, json=payload) as response:
        assert response.status_code == 200
        lines = list(response.iter_lines())
        assert len(lines) >= 5


def streaming_runtime(tmp_path, adapter, slots=8):
    from dataclasses import replace
    from unittest.mock import Mock

    runtime = OrchestratorRuntime(
        CapabilityRegistry([replace(worker("w"), max_concurrency=slots)]),
        {"w": adapter}, EvidenceStore(tmp_path / "stream.jsonl"))
    runtime.telemetry = Mock()
    return runtime


def run_stream(runtime, chunks):
    return runtime.complete(
        {"model": "engineering/w", "messages": [{"role": "user", "content": "hello"}], "stream": True},
        on_stream_start=lambda meta: None, on_stream_chunk=chunks.append)


def test_stream_selection_failure_returns_only_slot(tmp_path, monkeypatch):
    runtime = streaming_runtime(tmp_path, InfiniteStreamAdapter(), slots=1)
    append = runtime.evidence.append

    def fail(event, **fields):
        if event == "worker_selected":
            raise OSError("unavailable evidence")
        return append(event, **fields)

    monkeypatch.setattr(runtime.evidence, "append", fail)
    with pytest.raises(OSError, match="unavailable evidence"):
        run_stream(runtime, [])
    assert runtime.admission.inflight("w") == runtime.inflight_count() == 0
    assert runtime.adapters["w"].chunks_sent == 0


def test_unsupported_stream_keeps_capacity(tmp_path):
    adapter = InfiniteStreamAdapter()
    adapter.supports_streaming = False
    runtime = streaming_runtime(tmp_path, adapter)
    assert run_stream(runtime, [])["http_status"] == 422
    assert runtime.admission.limit("w") == 8
    assert runtime.admission.inflight("w") == 0


@pytest.mark.parametrize("mode", ["raise", "partial", "late_chunk", "timeout", "disconnect", "provider"])
def test_stream_cancellation_is_terminal_and_attributed(tmp_path, mode):
    from orchestrator_runtime.stream_adapter import RequestCancelled

    class CancelAdapter(InfiniteStreamAdapter):
        def complete(self, request, timeout, cancel, on_stream_start, on_stream_chunk, **kwargs):
            on_stream_start()
            on_stream_chunk({"choices": [{"delta": {"content": "partial"}}]})
            cancel.set()
            if mode == "raise":
                raise RequestCancelled()
            if mode == "timeout":
                raise TimeoutError()
            if mode == "disconnect":
                raise ConnectionResetError()
            if mode == "provider":
                from orchestrator_runtime import ProviderError
                raise ProviderError("stream closed")
            if mode == "late_chunk":
                on_stream_chunk({"choices": [{"delta": {"content": "late"}}]})
            return {"content": "partial", "tool_calls": []}

    runtime = streaming_runtime(tmp_path, CancelAdapter())
    admission = runtime.admission
    admission.acquire(admission.new_ticket("lead"), lambda: ["w"])
    admission.release("w", ok=False)
    assert admission.limit("w") == 4
    cancelled_ids = []
    for _ in range(admission.aimd_increase_after):
        chunks = []
        result = run_stream(runtime, chunks)
        assert result["status"] == "cancelled"
        assert chunks == [{"choices": [{"delta": {"content": "partial"}}]}]
        assert admission.inflight("w") == runtime.inflight_count() == 0
        cancelled_ids.append(result["request_id"])
        runtime.telemetry.record.assert_called_once()
        record = runtime.telemetry.record.call_args.args[0]
        assert record.request_id == result["request_id"]
        assert record.status == "cancelled" and record.stream
        assert (record.worker_id, record.model, record.model_id) == ("w", "engineering/w", "model/w")
        assert record.pool == "lead" and record.duration_seconds > 0
        assert record.queue_duration_seconds >= 0 and record.prompt_tokens > 0
        runtime.telemetry.record.reset_mock()
    assert admission.limit("w") == 4
    assert admission.inflight("w") == runtime.inflight_count() == 0
    events = list(runtime.evidence.records())
    cancelled = [row for row in events if row["event"] == "request_cancelled"]
    assert [row["request_id"] for row in cancelled] == cancelled_ids
    assert all(row["stage"] == "in_flight" and row["route_pool"] == "lead" for row in cancelled)
    assert not any(row["event"] == "response_validated" for row in events)


@pytest.fixture
def upstream(monkeypatch):
    from unittest.mock import Mock
    from orchestrator_runtime import stream_adapter

    connection = Mock()
    connection.getresponse.return_value.status = 200
    monkeypatch.setattr(stream_adapter.http.client, "HTTPConnection", Mock(return_value=connection))
    return stream_adapter.OpenAIProviderAdapter("http://worker", ""), connection


def test_cancelled_stream_never_sends(upstream):
    from orchestrator_runtime.stream_adapter import RequestCancelled

    adapter, connection = upstream
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(RequestCancelled):
        adapter.complete({"stream": True}, 1, cancel, lambda: None, pytest.fail)
    connection.request.assert_not_called()


@pytest.mark.parametrize("frame", [b"[DONE]", b'{"choices":[{"index":0,"delta":{"content":"late"}}]}'])
@pytest.mark.parametrize("arrival", [.01, .048], ids=["at-deadline", "after-deadline"])
def test_expiry_during_queue_read(upstream, monkeypatch, frame, arrival):
    from types import SimpleNamespace
    from orchestrator_runtime import stream_adapter

    adapter, connection = upstream
    connection.getresponse.return_value.readline.side_effect = [b"data: " + frame, b"\n", b""]
    clock = [0.0]
    waits, chunks = [], []
    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    get = stream_adapter.queue.Queue.get

    def delayed_get(self, timeout):
        waits.append(timeout)
        item = get(self, timeout=1)
        clock[0] = arrival
        return item

    monkeypatch.setattr(stream_adapter.queue.Queue, "get", delayed_get)
    with pytest.raises(TimeoutError):
        adapter.complete({"stream": True}, .01, None, lambda: None, chunks.append)
    assert not chunks
    assert 0 < waits[0] <= .01
    connection.getresponse.return_value.close.assert_called_once()
    connection.close.assert_called_once()


@pytest.mark.parametrize("outcome", ["callback", "cancel", "deadline"])
def test_full_queue_releases_reader_on_callback_failure(upstream, monkeypatch, outcome: str) -> None:
    from types import SimpleNamespace
    from orchestrator_runtime import stream_adapter

    adapter, connection = upstream
    frame = b'data: {"choices":[{"index":0,"delta":{"content":"a"}}]}'
    connection.getresponse.return_value.readline.side_effect = [frame, b"\n"] * 256 + [b""]
    blocked = threading.Event()
    cancel = threading.Event()
    clock = [0.0]
    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    delivered = []
    readers = set()
    put = stream_adapter.queue.Queue.put

    def observe(self, item, *args, **kwargs):
        readers.add(threading.current_thread())
        if self.full() or self.qsize() >= 32:
            blocked.set()
        return put(self, item, *args, **kwargs)

    monkeypatch.setattr(stream_adapter.queue.Queue, "put", observe)

    def stop(chunk):
        delivered.append(chunk)
        assert blocked.wait(1)
        assert connection.getresponse.return_value.readline.call_count <= 36
        if outcome == "cancel":
            cancel.set()
        elif outcome == "deadline":
            clock[0] = 2.0
        else:
            raise RuntimeError("consumer stopped")

    expected = {"callback": RuntimeError, "cancel": stream_adapter.RequestCancelled, "deadline": TimeoutError}
    with pytest.raises(expected[outcome]) as caught:
        adapter.complete({"stream": True}, 2, cancel, lambda: None, stop)
    assert type(caught.value) is expected[outcome]
    if outcome == "callback":
        assert str(caught.value) == "consumer stopped"
    assert len(delivered) == 1
    connection.getresponse.return_value.close.assert_called_once()
    assert readers and all(not thread.is_alive() for thread in readers)
    connection.close.assert_called_once()


def test_bounded_reader_preserves_order_across_queue_limit(upstream):
    adapter, connection = upstream
    lines = []
    expected = [str(i) for i in range(64)]
    for token in expected:
        frame = {"choices": [{"index": 0, "delta": {"content": token}}]}
        lines.extend([b"data: " + json.dumps(frame).encode(), b"\n"])
    connection.getresponse.return_value.readline.side_effect = [*lines, b"data: [DONE]", b"\n", b""]
    chunks = []
    result = adapter.complete({"stream": True}, 2, None, lambda: None, chunks.append)
    assert [chunk["choices"][0]["delta"]["content"] for chunk in chunks] == expected
    assert result["content"] == "".join(expected)


@pytest.mark.parametrize("signal", [False, True])
def test_connected_responses_stream_ends_after_cancellation(tmp_path, signal):
    from orchestrator_runtime.stream_adapter import RequestCancelled

    class Cancel(InfiniteStreamAdapter):
        def complete(self, request, timeout, cancel, on_stream_start, on_stream_chunk, **kwargs):
            on_stream_start()
            on_stream_chunk({"choices": [{"index": 0, "delta": {"content": "partial"}}]})
            if signal:
                cancel.set()
            raise RequestCancelled()

    runtime = streaming_runtime(tmp_path, Cancel())
    with TestClient(create_asgi_gateway(runtime, "test-secret-token")) as client:
        result = client.post("/v1/responses", headers={"Authorization": "Bearer test-secret-token"},
                             json={"model": "engineering/w", "input": "hello", "stream": True, "store": False})
    assert result.status_code == 200
    events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")]
    terminals = {"response.completed", "response.incomplete", "response.failed"}
    assert [event["type"] for event in events if event["type"] in terminals] == ["response.failed"]
    assert runtime.admission.inflight("w") == 0
    assert events[-1]["type"] == "response.failed"
    response = events[-1]["response"]
    assert response["status"] == "failed"
    assert response["error"]["execution_status"] == "generation_started"
    item, = response["output"]
    assert item["status"] == "incomplete" and item["content"][0]["text"] == "partial"


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("field", ["reasoning_content", "reasoning"])
def test_peer_preserves_effective_thinking_policy(upstream, enabled, field):
    adapter, connection = upstream
    adapter.gateway_peer = True
    connection.getresponse.return_value.readline.side_effect = [
        b"data: " + json.dumps({"choices": [{"index": 0, "delta": {field: "thoughts"}}]}).encode(), b"\n",
        b"data: [DONE]", b"\n", b""]
    chunks = []
    output = adapter.complete(
        {"stream": True, "chat_template_kwargs": {"enable_thinking": enabled}},
        1, None, lambda: None, chunks.append)
    assert output["reasoning_content"] == "thoughts"
    delta = chunks[0]["choices"][0]["delta"]
    visible = enabled and field == "reasoning_content"
    assert delta == ({"reasoning_content": "thoughts"} if visible else {})
    assert "chat_template_kwargs" not in str(connection.request.call_args)


@pytest.mark.parametrize("usage,expected", [({}, 3), ({"completion_tokens": 7}, 7)])
def test_reasoning_only_completion_accounting(tmp_path, usage, expected):
    class Reasoning(InfiniteStreamAdapter):
        def complete(self, request, timeout, on_stream_start, **kwargs):
            on_stream_start()
            return {"reasoning_content": "abcdefghijkl", "provider_finish_reason": "length", "usage": usage}

    from orchestrator_runtime.clients import Client, ClientRegistry

    runtime = streaming_runtime(tmp_path, Reasoning())
    client = Client("reader", "0" * 64, frozenset({"workload"}))
    runtime.clients = ClientRegistry([client])
    result = runtime.complete(
        {"model": "engineering/w", "messages": [{"role": "user", "content": "hello"}], "stream": True},
        client=client, on_stream_start=lambda meta: None, on_stream_chunk=pytest.fail)
    charged = runtime.clients.usage(client.client_id)
    total = runtime.telemetry.record.call_args.args[0].prompt_tokens + expected
    assert charged["tokens_today"] == total
    assert charged["models"] == {"engineering/w": total}
    assert charged["pools"] == {"lead": total}
    assert result["status"] == "ok"
    assert runtime.telemetry.record.call_args.args[0].completion_tokens == expected
    assert runtime.metrics.inference_completion_tokens_total.get(
        worker_id="w", model="engineering/w", source="provider" if usage else "estimated") == expected


def test_filtered_tool_output_counts_without_publication(tmp_path):
    class Filtered(InfiniteStreamAdapter):
        def complete(self, request, timeout, on_stream_start, **kwargs):
            on_stream_start()
            call = {"id": "one", "type": "function", "function": {"name": "lookup", "arguments": "{}"}}
            return {"provider_finish_reason": "content_filter", "tool_calls": [call]}

    runtime = streaming_runtime(tmp_path, Filtered())
    chunks = []
    choice = run_stream(runtime, chunks)["response"]["choices"][0]
    assert not chunks and not choice["message"]["tool_calls"]
    assert choice["finish_reason"] == "content_filter"
    assert runtime.telemetry.record.call_args.args[0].completion_tokens == 2


def test_stream_start_cancellation_suppresses_first_chunk(tmp_path):
    class FirstChunkAdapter(InfiniteStreamAdapter):
        def complete(self, request, timeout, on_stream_chunk, **kwargs):
            on_stream_chunk({"choices": [{"delta": {"content": "late"}}]})
            return {"content": "late"}

    runtime = streaming_runtime(tmp_path, FirstChunkAdapter())
    cancel = threading.Event()
    chunks = []
    result = runtime.complete(
        {"model": "engineering/w", "messages": [{"role": "user", "content": "hello"}], "stream": True},
        cancel=cancel, on_stream_start=lambda meta: cancel.set(), on_stream_chunk=chunks.append)
    assert result["status"] == "cancelled"
    assert chunks == []
    assert runtime.admission.inflight("w") == runtime.inflight_count() == 0


@pytest.mark.parametrize("outcome", ["deadline", "cancel"])
def test_stream_stops_if_budget_ends_during_normalization(upstream, monkeypatch, outcome):
    from types import SimpleNamespace
    from orchestrator_runtime import stream_adapter

    adapter, connection = upstream
    connection.getresponse.return_value.readline.side_effect = [
        b'data: {"choices":[{"index":0,"delta":{"content":"late"}}]}', b"\n", b"data: [DONE]", b"\n", b"",
    ]
    clock = [0.0]
    cancel = threading.Event()
    chunks = []
    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    normalize = stream_adapter.normalize_reasoning_delta

    def finish_normalizing(delta, *, thinking):
        result = normalize(delta, thinking=thinking)
        if outcome == "deadline":
            clock[0] = 1.0
        else:
            cancel.set()
        return result

    monkeypatch.setattr(stream_adapter, "normalize_reasoning_delta", finish_normalizing)
    with pytest.raises(TimeoutError if outcome == "deadline" else stream_adapter.RequestCancelled):
        adapter.complete({"stream": True}, 1, cancel, lambda: None, chunks.append)
    assert not chunks


@pytest.mark.parametrize("source", ["response", "connection"])
@pytest.mark.parametrize("outcome", ["cancel", "deadline", "close_error"])
def test_stream_close_error_preserves_terminal_outcome(upstream, monkeypatch, source, outcome):
    from types import SimpleNamespace
    from orchestrator_runtime import stream_adapter

    adapter, connection = upstream
    response = connection.getresponse.return_value
    response.readline.side_effect = [b"data: [DONE]", b"\n", b""]
    cancel = threading.Event()
    clock = [0.0]
    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    readers = []

    class Reader(threading.Thread):
        def join(self, timeout=None):
            super().join(timeout)
            readers.append(self)

    monkeypatch.setattr(stream_adapter, "threading", SimpleNamespace(Thread=Reader, Event=threading.Event))

    def fail_close():
        if outcome == "cancel":
            cancel.set()
        elif outcome == "deadline":
            clock[0] = 1.0
        raise OSError("stream close failed")

    target = response if source == "response" else connection
    target.close.side_effect = fail_close
    expected = {"cancel": stream_adapter.RequestCancelled, "deadline": TimeoutError, "close_error": OSError}
    with pytest.raises(expected[outcome]) as caught:
        adapter.complete({"stream": True}, 1, cancel, lambda: None, pytest.fail)
    if outcome == "close_error":
        assert str(caught.value) == "stream close failed"
    response.close.assert_called_once()
    connection.close.assert_called_once()
    assert len(readers) == 1 and not readers[0].is_alive()


def test_failed_stream_marks_all_partial_items_incomplete():
    from orchestrator_gateway.responses import Response

    response = Response("model")
    events = response.delta({
        "reasoning_content": "thinking",
        "content": "partial",
        "tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "lookup", "arguments": "{"}}],
    })
    added = [json.loads(event.split(b"data: ", 1)[1])["item"] for event in events
             if event.startswith(b"event: response.output_item.added\n")]
    assert [item["type"] for item in added] == ["reasoning", "message", "function_call"]
    failure = json.loads(response.failed({"message": "interrupted"}).split(b"data: ", 1)[1])
    assert failure["type"] == "response.failed"
    items = failure["response"]["output"]
    assert [item["id"] for item in items] == [item["id"] for item in added]
    assert [item["status"] for item in items] == ["incomplete"] * 3


@pytest.mark.parametrize("finish,arguments,status", [
    ("tool_calls", "{bad", "failed"),
    ("stop", "{bad", "failed"),
    ("content_filter", "{}", "incomplete"),
    ("tool_calls", "{}", "completed"),
])
def test_responses_tool_terminal(tmp_path, finish, arguments, status):
    class Provider:
        supports_streaming = True

        def complete(self, request, timeout, on_stream_start, on_stream_chunk, **kwargs):
            call = {"id": "call_1", "type": "function",
                    "function": {"name": "lookup", "arguments": arguments}}
            on_stream_start()
            on_stream_chunk({"choices": [{"index": 0, "delta": {"tool_calls": [dict(call, index=0)]}}]})
            return {"content": "", "provider_finish_reason": finish, "tool_calls": [call]}

    runtime = OrchestratorRuntime(CapabilityRegistry([worker("w", capabilities=("navigation", "tools"))]),
                                  {"w": Provider()}, EvidenceStore(tmp_path / "events.jsonl"))
    with TestClient(create_asgi_gateway(runtime, "test-secret-token")) as client:
        result = client.post("/v1/responses", headers={"Authorization": "Bearer test-secret-token"},
                             json={"model": "engineering/w", "input": "go", "stream": True, "store": False,
                                   "tools": [{"type": "function", "name": "lookup", "parameters": {"type": "object"}}]})
    assert result.status_code == 200, result.text
    events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")]
    types = [event["type"] for event in events]
    terminal = {"response.failed", "response.completed", "response.incomplete"}
    assert [kind for kind in types if kind in terminal] == [f"response.{status}"]
    assert types[-1] == f"response.{status}"
    response = events[-1]["response"]
    assert response["status"] == status
    if status == "completed":
        call, = response["output"]
        assert call["call_id"] == "call_1" and call["arguments"] == arguments
        assert types.count("response.function_call_arguments.done") == 1
        return
    assert not any(kind.startswith(("response.function_call", "response.output_item")) for kind in types)
    assert response["output"] == []
    if status == "failed":
        assert response["error"]["code"] == "invalid_provider_response"
    else:
        assert response["incomplete_details"] == {"reason": "content_filter"}


@pytest.mark.parametrize("outcome", ["ready", "deadline", "cancel"])
def test_stream_response_headers_before_start(upstream, monkeypatch, outcome):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from orchestrator_runtime import stream_adapter

    adapter, connection = upstream
    response = connection.getresponse.return_value
    response.readline.side_effect = [b"data: [DONE]", b"\n", b""]
    clock = [0.0]
    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    cancel = threading.Event()
    start = Mock()

    def headers():
        clock[0] = 1.0 if outcome == "deadline" else 0.5
        if outcome == "cancel":
            cancel.set()
        return response

    connection.getresponse.side_effect = headers
    if outcome == "ready":
        adapter.complete({"stream": True}, 1, cancel, start, pytest.fail)
        start.assert_called_once_with()
    else:
        with pytest.raises(TimeoutError if outcome == "deadline" else stream_adapter.RequestCancelled):
            adapter.complete({"stream": True}, 1, cancel, start, pytest.fail)
        start.assert_not_called()
        response.readline.assert_not_called()
    response.close.assert_called_once_with()
    connection.close.assert_called_once_with()


def test_cancelled_streams_do_not_earn_capacity(tmp_path):
    from orchestrator_runtime.stream_adapter import RequestCancelled

    class RecoveringAdapter(InfiniteStreamAdapter):
        cancelling = True

        def complete(self, request, timeout, cancel, on_stream_start, on_stream_chunk, **kwargs):
            on_stream_start()
            if self.cancelling:
                cancel.set()
                raise RequestCancelled()
            on_stream_chunk({"choices": [{"delta": {"content": "ok"}}]})
            return {"content": "ok", "tool_calls": []}

    adapter = RecoveringAdapter()
    runtime = streaming_runtime(tmp_path, adapter, slots=4)
    admission = runtime.admission
    admission.acquire(admission.new_ticket("lead"), lambda: ["w"])
    admission.release("w", ok=False)
    assert admission.limit("w") == 2
    for _ in range(admission.aimd_increase_after):
        assert run_stream(runtime, [])["status"] == "cancelled"
    assert admission.limit("w") == 2
    assert admission.inflight("w") == runtime.inflight_count() == 0

    adapter.cancelling = False
    for _ in range(admission.aimd_increase_after):
        assert run_stream(runtime, [])["status"] == "ok"
    assert admission.limit("w") == 3


@pytest.mark.parametrize("outcome", ["cancel", "deadline"])
def test_stream_start_stops_before_reader_launch(upstream, monkeypatch, outcome):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from orchestrator_runtime import stream_adapter

    adapter, connection = upstream
    response = connection.getresponse.return_value
    response.readline.return_value = b""
    clock = [0.0]
    cancel = threading.Event()
    reader = Mock(wraps=threading.Thread)
    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(stream_adapter, "threading", SimpleNamespace(Thread=reader, Event=threading.Event))

    def start():
        if outcome == "cancel":
            cancel.set()
        else:
            clock[0] = 1.0

    with pytest.raises(stream_adapter.RequestCancelled if outcome == "cancel" else TimeoutError):
        adapter.complete({"stream": True}, 1, cancel, start, pytest.fail)
    reader.assert_not_called()
    response.readline.assert_not_called()
    response.close.assert_called_once_with()
    connection.close.assert_called_once_with()
