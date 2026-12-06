from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from orchestrator_runtime.runtime import OpenAIProviderAdapter, ProviderError


def test_nonstream_adapter_rejects_missing_or_multiple_backend_choices(monkeypatch):
    malformed = [
        {},
        {"choices": []},
        {"choices": [{"message": {"content": "missing index"}}]},
        {"choices": [{"index": 0, "message": {"content": "a"}}, {"index": 1, "message": {"content": "b"}}]},
        {"choices": [{"index": 0, "message": {"content": "a"}}, {"index": 0, "message": {"content": "duplicate"}}]},
        {"choices": [{"index": 1, "message": {"content": "out of order"}}]},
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


def _serve_sse(events: list[str]):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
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
