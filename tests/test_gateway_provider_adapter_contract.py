from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from orchestrator_runtime.runtime import OpenAIProviderAdapter, ProviderError
from orchestrator_gateway.__main__ import worker_records


def test_nonstream_adapter_rejects_missing_or_multiple_backend_choices(monkeypatch):
    malformed = [
        {},
        {"choices": []},
        {"choices": [{"message": {"content": "missing index"}}]},
        {"choices": [{"index": 0, "message": {"content": "a"}}, {"index": 1, "message": {"content": "b"}}]},
        {"choices": [{"index": 0, "message": {"content": "a"}}, {"index": 0, "message": {"content": "duplicate"}}]},
        {"choices": [{"index": 1, "message": {"content": "out of order"}}]},
        {"choices": [{"index": False, "message": {"content": "boolean"}}]},
        {"choices": [{"index": 0.0, "message": {"content": "float"}}]},
    ]
    for body in malformed:
        adapter = OpenAIProviderAdapter("http://127.0.0.1:9", "test-token")
        monkeypatch.setattr(adapter, "_send", lambda *args, _body=body, **kwargs:
                            (200, json.dumps(_body).encode()))
        with pytest.raises(ProviderError, match="choice"):
            adapter.complete({"messages": [{"role": "user", "content": "hi"}]}, timeout=1)


def test_nonstream_adapter_preserves_single_choice_finish_reason_and_usage(monkeypatch):
    adapter = OpenAIProviderAdapter("http://127.0.0.1:9", "test-token")
    body = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                         "finish_reason": "length"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}}
    monkeypatch.setattr(adapter, "_send", lambda *args, **kwargs: (200, json.dumps(body).encode()))
    output = adapter.complete({"messages": [{"role": "user", "content": "hi"}]}, timeout=1)
    assert output["content"] == "ok"
    assert output["provider_finish_reason"] == "length"
    assert output["usage"] == body["usage"]


def test_nonstream_adapter_normalizes_null_text_without_exposing_reasoning(monkeypatch):
    adapter = OpenAIProviderAdapter("http://127.0.0.1:9", "test-token")
    body = {"choices": [{"index": 0,
                         "message": {"role": "assistant", "content": None,
                                     "reasoning_content": "private reasoning"},
                         "finish_reason": "stop"}]}
    monkeypatch.setattr(adapter, "_send", lambda *args, **kwargs: (200, json.dumps(body).encode()))

    output = adapter.complete({"messages": [{"role": "user", "content": "hi"}]}, timeout=1)

    assert output["content"] == ""
    assert output["reasoning_content"] == "private reasoning"
    assert output["provider_finish_reason"] == "stop"


def test_gateway_cache_extension_is_not_forwarded_to_provider(monkeypatch):
    adapter = OpenAIProviderAdapter("http://127.0.0.1:9", "test-token")
    body = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                         "finish_reason": "stop"}]}
    sent = {}

    def send(_path, payload, *_args, **_kwargs):
        sent.update(json.loads(payload))
        return 200, json.dumps(body).encode()

    monkeypatch.setattr(adapter, "_send", send)
    adapter.complete({"messages": [{"role": "user", "content": "hi"}], "cache": False}, timeout=1)
    assert "cache" not in sent


def test_provider_503_is_not_authoritative_proof_of_pre_dispatch_rejection(monkeypatch):
    adapter = OpenAIProviderAdapter("http://127.0.0.1:9", "test-token")
    monkeypatch.setattr(adapter, "_send", lambda *args, **kwargs:
                        (503, b'{"error":{"message":"busy"}}'))
    with pytest.raises(ProviderError) as raised:
        adapter.complete({"messages": [{"role": "user", "content": "hi"}]}, timeout=1)
    assert raised.value.status == 503
    assert raised.value.pre_generation is False


def _serve_sse(events: list[str], captured_headers: dict[str, str | None] | None = None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            if captured_headers is not None:
                captured_headers["authorization"] = self.headers.get("Authorization")
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in events:
                self.wfile.write((f"data: {event}\n\n").encode())
                self.wfile.flush()

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def test_stream_adapter_preserves_usage_finish_and_done_termination():
    events = [
        json.dumps({"choices": [{"index": 0, "delta": {"content": "ok", "reasoning": "private"}, "finish_reason": None}]}),
        json.dumps({"choices": [], "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}}),
        json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}),
        "[DONE]",
    ]
    server, thread = _serve_sse(events)
    try:
        adapter = OpenAIProviderAdapter(f"http://127.0.0.1:{server.server_address[1]}", "test-token")
        chunks = []
        output = adapter.complete({"messages": [{"role": "user", "content": "hi"}], "stream": True},
                                  timeout=2, on_stream_start=lambda: None, on_stream_chunk=chunks.append)
        assert output["content"] == "ok"
        assert output["provider_finish_reason"] == "stop"
        assert output["usage"]["total_tokens"] == 3
        assert output["reasoning_content"] == "private"
        assert len(chunks) == 2
        assert all(item["choices"][0]["index"] == 0 for item in chunks)
        assert all("reasoning" not in item["choices"][0]["delta"]
                   and "reasoning_content" not in item["choices"][0]["delta"] for item in chunks)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_stream_adapter_rejects_multiple_or_nonzero_choice_indices():
    events = [
        json.dumps({"choices": [{"index": 0, "delta": {"content": "first"}, "finish_reason": None},
                                {"index": 1, "delta": {"content": "second"}, "finish_reason": None}]}),
        "[DONE]",
    ]
    server, thread = _serve_sse(events)
    try:
        adapter = OpenAIProviderAdapter(f"http://127.0.0.1:{server.server_address[1]}", "test-token")
        with pytest.raises(ProviderError, match="multiple choices"):
            adapter.complete({"messages": [{"role": "user", "content": "hi"}], "stream": True},
                             timeout=2, on_stream_start=lambda: None, on_stream_chunk=lambda _chunk: None)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_authless_worker_adapter_omits_authorization_for_nonstream_and_stream():
    body = {"choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                         "finish_reason": "stop"}]}
    seen = {}
    adapter = OpenAIProviderAdapter("http://127.0.0.1:9", "")
    # Non-stream requests expose headers to the transport in one place.
    def fake_send(path, payload, headers, *args, **kwargs):
        seen["nonstream"] = dict(headers)
        return 200, json.dumps(body).encode()
    adapter._send = fake_send
    adapter.complete({"messages": [{"role": "user", "content": "hi"}]}, timeout=1)
    assert "Authorization" not in seen["nonstream"]

    events = [json.dumps({"choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": None}]}),
              json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}), "[DONE]"]
    captured = {}
    server, thread = _serve_sse(events, captured)
    try:
        stream_adapter = OpenAIProviderAdapter(f"http://127.0.0.1:{server.server_address[1]}", "")
        stream_adapter.complete({"messages": [{"role": "user", "content": "hi"}], "stream": True},
                                timeout=2, on_stream_start=lambda: None, on_stream_chunk=lambda _chunk: None)
        assert captured["authorization"] is None
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_worker_records_loads_explicit_authless_loopback_worker_without_token_file(monkeypatch):
    spec = {
        "worker_id": "loom", "auth_mode": "none", "endpoint": "http://127.0.0.1:18080",
        "public_model_id": "engineering/qwen4-loom", "model_id": "Qwen/Qwen4-35B-A3B",
        "revision": "card-a-checkpoint-b-model-c", "artifact_digest": "sha256:" + "a" * 64,
        "runtime_image_digest": "sha256:" + "b" * 64, "topology": "hrx-loom",
        "gpu_assignment": ["integrated-gpu-0"], "capabilities": [], "context_limit": 32768,
        "max_concurrency": 1, "resource_envelope": {"source": "inventory"},
        "evidence_ids": ["direct-smoke"], "registry_version": 1,
        "measured_at": "2026-12-08T00:00:00+00:00", "valid_until": "2026-12-09T00:00:00+00:00",
        "status": "provisional", "pool": "loom", "engine": "hrx_loom",
    }
    monkeypatch.setenv("ORCHESTRATOR_WORKER_SPECS", json.dumps([spec]))
    records = worker_records()
    assert len(records) == 1
    assert records[0].auth_token is None
    assert records[0].engine == "hrx_loom"


def test_worker_records_excludes_stopped_inventory_entries(monkeypatch):
    spec = {
        "worker_id": "stopped", "state": "stopped", "endpoint": "http://127.0.0.1:8112",
    }
    monkeypatch.setenv("ORCHESTRATOR_WORKER_SPECS", json.dumps([spec]))
    assert worker_records() == []


def _read_frames(frames, chunks):
    server, thread = _serve_sse([frame if isinstance(frame, str) else json.dumps(frame) for frame in frames] + ["[DONE]"])
    try:
        adapter = OpenAIProviderAdapter(f"http://127.0.0.1:{server.server_address[1]}", "test-token")
        return adapter.complete({"messages": [{"role": "user", "content": "hi"}], "stream": True},
                                timeout=2, on_stream_start=lambda: None, on_stream_chunk=chunks.append)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _frame(delta, finish=None):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


@pytest.mark.parametrize("late", [
    _frame({"content": "late"}), _frame({}, "stop"), _frame({"content": "late"}, "stop"),
])
def test_terminal_choice_blocks_further_delivery(late):
    chunks = []
    with pytest.raises(ProviderError, match="terminal"):
        _read_frames([_frame(None, "length"), late], chunks)
    assert len(chunks) == 1


@pytest.mark.parametrize("fragment", [{"index": 0, "id": "other"}, {"index": False},
                                       {"index": -1}, {"index": 0, "function": {"arguments": []}}])
def test_invalid_tool_fragment_rejected_before_delivery(fragment):
    chunks = []
    first = {"index": 0, "id": "one", "function": {"name": "get"}}
    with pytest.raises(ProviderError, match="tool"):
        _read_frames([_frame({"tool_calls": [first]}), _frame({"tool_calls": [fragment]})], chunks)
    assert len(chunks) == 1


def test_split_tool_and_usage_after_terminal():
    first = {"index": 0, "id": "one", "function": {"name": "get", "arguments": "{"}}
    second = {"index": 0, "function": {"name": "_time", "arguments": "}"}}
    usage = {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}
    output = _read_frames([_frame({"tool_calls": [first]}), _frame({"tool_calls": [second]}, "tool_calls"),
                           {"choices": [], "usage": usage}, {"usage": {}}], [])
    assert output["usage"] == usage
    assert output["tool_calls"] == [{"id": "one", "type": "function",
                                     "function": {"name": "get_time", "arguments": "{}"}}]


@pytest.mark.parametrize("index", [False, 0.0])
def test_stream_requires_integer_choice_before_callback(index):
    chunks = []
    frame = _frame({"content": "invalid"}, "stop")
    frame["choices"][0]["index"] = index
    with pytest.raises(ProviderError, match="choice"):
        _read_frames([frame], chunks)
    assert not chunks


def test_usage_details_trailer_preserves_exact_counts():
    counts = {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}
    details = {"prompt_tokens_details": {"cached_tokens": 3}}
    output = _read_frames([_frame({"content": "ok"}, "stop"), {"usage": counts}, {"usage": details}], [])
    assert output["usage"] == {**counts, **details}


def test_usage_trailers_preserve_exact_counts_and_merge_details():
    counts = {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9,
              "prompt_tokens_details": {"cached_tokens": 3}, "completion_tokens_details": {"reasoning_tokens": 1}}
    trailer = {"prompt_tokens": None, "completion_tokens": False, "total_tokens": -1,
               "prompt_tokens_details": {"cached_tokens": "3", "audio_tokens": 0},
               "completion_tokens_details": {}}
    output = _read_frames([_frame({"content": "ok"}, "stop"), {"usage": counts}, {"usage": trailer},
                           {"usage": {"completion_tokens_details": {"reasoning_tokens": 0}}}], [])
    assert output["usage"] == {**counts, "prompt_tokens_details": {"cached_tokens": 3, "audio_tokens": 0},
                               "completion_tokens_details": {"reasoning_tokens": 0}}


@pytest.mark.parametrize("second_id", ["one", "other"])
def test_conflicting_tool_ids_with_split_names(second_id):
    first = {"index": 0, "id": "one", "function": {"name": "get", "arguments": "{"}}
    second = {"index": 0, "id": second_id, "function": {"name": "_time", "arguments": "}"}}
    frames = [_frame({"tool_calls": [first]}), _frame({"tool_calls": [second]}, "tool_calls")]
    chunks = []
    if second_id == first["id"]:
        output = _read_frames(frames, chunks)
        assert output["tool_calls"] == [{"id": "one", "type": "function",
                                         "function": {"name": "get_time", "arguments": "{}"}}]
        assert len(chunks) == 2
    else:
        with pytest.raises(ProviderError, match="conflicting provider tool ID"):
            _read_frames(frames, chunks)
        assert [chunk["choices"][0]["delta"]["tool_calls"] for chunk in chunks] == [[first]]


@pytest.mark.parametrize("conflict", [False, True])
def test_interleaved_tool_ids_are_checked_before_frame_delivery(conflict):
    first = [
        {"index": 1, "id": "b", "function": {"name": "get", "arguments": '{"key":'}},
        {"index": 0, "id": "a", "function": {"name": "list", "arguments": "{"}},
    ]
    second = [
        {"index": 0, "id": "a", "function": {"name": "_items", "arguments": "}"}},
        {"index": 1, "id": "a" if conflict else "b", "function": {"name": "_item", "arguments": '"x"}'}},
    ]
    frames = [_frame({"tool_calls": first}), _frame({"tool_calls": second}, "tool_calls")]
    chunks = []
    if conflict:
        with pytest.raises(ProviderError, match="conflicting provider tool ID"):
            _read_frames(frames, chunks)
        assert chunks == [frames[0]]
    else:
        output = _read_frames(frames, chunks)
        assert output["tool_calls"] == [
            {"id": "a", "type": "function", "function": {"name": "list_items", "arguments": "{}"}},
            {"id": "b", "type": "function", "function": {"name": "get_item", "arguments": '{"key":"x"}'}},
        ]
        assert len(chunks) == 2


@pytest.mark.parametrize("late", [False, True])
def test_usage_trailers_cannot_reopen_truncated_stream(late):
    counts = {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}
    frames = [_frame({"content": "partial"}, "length"), {"choices": [], "usage": counts}, {"usage": {}}]
    chunks = []
    if late:
        with pytest.raises(ProviderError, match="terminal"):
            _read_frames([*frames, _frame({"content": "unexpected"}, "stop")], chunks)
    else:
        output = _read_frames(frames, chunks)
        assert output["provider_finish_reason"] == "length"
        assert output["usage"] == counts
    assert chunks == [_frame({"content": "partial"})]


@pytest.mark.parametrize("duplicate", [
    '"finish_reason":"length","finish_reason":"stop"',
    '"tool_calls":[{"index":0,"id":"one","id":"two"}]',
    '"usage":{"prompt_tokens":5,"prompt_tokens":0}',
])
@pytest.mark.parametrize("stream", [False, True])
def test_reject_duplicate_provider_fields(duplicate, stream, monkeypatch):
    choice = {"index": 0, "delta" if stream else "message": {"content": "ok"}}
    raw = json.dumps({"choices": [choice]})
    if duplicate.startswith('"usage"'):
        raw = raw[:-1] + "," + duplicate + "}"
    elif duplicate.startswith('"tool_calls"'):
        raw = raw.replace('"content":', duplicate + ',"content":')
    else:
        raw = raw.replace('"index":', duplicate + ',"index":')
    chunks = []
    with pytest.raises(ProviderError):
        if stream:
            _read_frames([raw], chunks)
        else:
            adapter = OpenAIProviderAdapter("http://127.0.0.1:9", "test-token")
            monkeypatch.setattr(adapter, "_send", lambda *args: (200, raw.encode()))
            adapter.complete({"messages": [{"role": "user", "content": "hi"}]}, timeout=1)
    assert chunks == []
