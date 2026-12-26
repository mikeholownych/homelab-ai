"""Idempotency across JSON, SSE, failures and concurrent requests."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse
from starlette.testclient import TestClient

from orchestrator_gateway import create_asgi_gateway
from orchestrator_gateway.idempotency import (
    CachedResponse,
    InMemoryIdempotencyStore,
    ReservedResponse,
)
from orchestrator_runtime import CapabilityRegistry, EvidenceStore, OrchestratorRuntime
from tests.test_orchestrator_runtime import worker

PATH = "/v1/chat/completions"
HEADERS = {"Authorization": "Bearer test-token", "Idempotency-Key": "key-1"}
BODY = {"model": "engineering/w1", "messages": [{"role": "user", "content": "hello"}]}


class Adapter:
    supports_streaming = True

    def __init__(self):
        self.calls = 0
        self.started = threading.Event()
        self.resume = threading.Event()
        self.block = False
        self.fail_stream = False

    def complete(
        self, request, timeout, *, on_stream_start=None, on_stream_chunk=None, **kwargs
    ):
        self.calls += 1
        if self.block:
            self.started.set()
            assert self.resume.wait(5)
        if request.get("stream"):
            on_stream_start()
            on_stream_chunk(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "hello"},
                            "finish_reason": None,
                        }
                    ]
                }
            )
            if self.fail_stream:
                raise RuntimeError("upstream failed")
        return {"content": "hello", "tool_calls": []}


@pytest.fixture
def gateway(tmp_path):
    adapter = Adapter()
    runtime = OrchestratorRuntime(
        CapabilityRegistry([worker("w1")]),
        {"w1": adapter},
        EvidenceStore(tmp_path / "evidence.jsonl"),
    )
    return create_asgi_gateway(runtime, "test-token"), runtime, adapter


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("path", [PATH, "/v1/responses"])
def test_replay(gateway, stream, path):
    app, _, adapter = gateway
    body = (
        dict(BODY, stream=stream)
        if path == PATH
        else {
            "model": "engineering/w1",
            "input": "hello",
            "stream": stream,
        }
    )
    with TestClient(app) as client:
        first = client.post(path, json=body, headers=HEADERS)
        second = client.post(path, json=body, headers=HEADERS)
    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert second.headers["X-Idempotency-Replayed"] == "true"
    assert first.headers["Content-Type"] == second.headers["Content-Type"]
    assert adapter.calls == 1
    if stream:
        assert b"hello" in second.content
        assert (
            b"[DONE]" in second.content
            if path == PATH
            else b"response.completed" in second.content
        )


def test_mismatch_auth_and_key_length(gateway):
    app, _, adapter = gateway
    with TestClient(app) as client:
        assert client.post(PATH, json=BODY, headers=HEADERS).status_code == 200
        changed = dict(BODY, messages=[{"role": "user", "content": "changed"}])
        assert client.post(PATH, json=changed, headers=HEADERS).status_code == 422
        assert (
            client.post(
                PATH, json=BODY, headers={"Idempotency-Key": "key-1"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                PATH, json=BODY, headers=dict(HEADERS, **{"Idempotency-Key": "x" * 257})
            ).status_code
            == 400
        )
    assert adapter.calls == 1


def test_inflight_conflict_and_coalesced_replay(gateway):
    app, _, adapter = gateway
    adapter.block = True
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.post, PATH, json=BODY, headers=HEADERS)
        try:
            assert adapter.started.wait(3)
            second = client.post(PATH, json=BODY, headers=HEADERS)
            assert second.status_code == 409
            assert second.headers["Retry-After"] == "2"
        finally:
            adapter.resume.set()
        assert first.result(timeout=5).status_code == 200
        assert (
            client.post(PATH, json=BODY, headers=HEADERS).headers[
                "X-Idempotency-Replayed"
            ]
            == "true"
        )
    assert adapter.calls == 1


@pytest.mark.parametrize("status", [400, 500, 503])
def test_failed_response_releases_key(gateway, monkeypatch, status):
    app, runtime, adapter = gateway
    complete = runtime.complete
    attempts = 0

    def fail_once(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return {
                "status": "blocked",
                "http_status": status,
                "failure_class": "upstream_error",
            }
        return complete(*args, **kwargs)

    monkeypatch.setattr(runtime, "complete", fail_once)
    with TestClient(app) as client:
        assert client.post(PATH, json=BODY, headers=HEADERS).status_code == status
        assert client.post(PATH, json=BODY, headers=HEADERS).status_code == 200
    assert attempts == 2
    assert adapter.calls == 1


def test_stream_error_releases_key(gateway):
    app, runtime, adapter = gateway
    adapter.fail_stream = True
    body = dict(BODY, stream=True)
    with TestClient(app) as client:
        first = client.post(PATH, json=body, headers=HEADERS)
        assert b"event: error" in first.content
        adapter.fail_stream = False
        runtime.health.record_worker_observation("w1", healthy=True)
        runtime.circuit_breakers.worker_breaker("w1").reset()
        runtime.circuit_breakers.pool_breaker("lead").reset()
        second = client.post(PATH, json=body, headers=HEADERS)
        assert "X-Idempotency-Replayed" not in second.headers
        assert b"[DONE]" in second.content
    assert adapter.calls == 2


def test_lru_expiration_and_active_capacity():
    now = [0.0]
    store = InMemoryIdempotencyStore(
        max_entries=2, ttl_seconds=10, clock=lambda: now[0]
    )
    keys = [("caller", "POST", PATH, str(i)) for i in range(3)]
    response = CachedResponse(
        200, ((b"content-type", b"application/json"),), b"{}", False
    )
    for key in keys[:2]:
        state, entry = store.acquire(key, b"hash")
        assert state == "acquired"
        store.finish(key, entry, response)
    assert store.acquire(keys[0], b"hash")[0] == "replay"
    state, entry = store.acquire(keys[2], b"hash")
    assert state == "acquired"
    assert store.acquire(keys[0], b"hash")[0] == "replay"
    assert store.acquire(keys[1], b"hash")[0] == "acquired"
    assert store.acquire(("caller", "POST", PATH, "other"), b"hash")[0] == "full"
    store.finish(keys[2], entry, response)
    now[0] = 11
    assert store.acquire(keys[2], b"hash")[0] == "acquired"


def test_aborted_stream_and_oversize_never_commit():
    async def exercise(abort, limit):
        store = InMemoryIdempotencyStore(max_payload_bytes=limit)
        key = ("caller", "POST", PATH, "key")
        _, entry = store.acquire(key, b"hash")

        async def chunks():
            yield b"first"
            yield b"second"

        stream = StreamingResponse(chunks(), media_type="text/event-stream")
        stream.cache_success = True
        response = ReservedResponse(stream, store, key, entry)

        async def send(message):
            if abort and message["type"] == "http.response.body":
                raise OSError("client disconnected")

        async def receive():
            await asyncio.sleep(10)

        if abort:
            with pytest.raises((OSError, ClientDisconnect)):
                await response(
                    {"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send
                )
        else:
            await response(
                {"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send
            )
        assert store.acquire(key, b"hash")[0] == "acquired"

    asyncio.run(exercise(True, 1024))
    asyncio.run(exercise(False, 4))


def test_discovery_reflects_store_state(gateway):
    app, _, _ = gateway
    with TestClient(app) as client:
        app.state.idempotency_store = None
        manifest = client.get("/.well-known/nexus-provider.json").json()
        assert manifest["durability_hints"]["supports_idempotency_key"] is False


def test_coalesces_when_first_finishes(gateway):
    app, _, adapter = gateway
    adapter.block = True
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.post, PATH, json=BODY, headers=HEADERS)
        try:
            assert adapter.started.wait(3)
            second = pool.submit(client.post, PATH, json=BODY, headers=HEADERS)
        finally:
            adapter.resume.set()
        assert first.result(timeout=5).status_code == 200
        assert second.result(timeout=5).headers["X-Idempotency-Replayed"] == "true"
    assert adapter.calls == 1


def test_keys_are_scoped_to_authenticated_caller(gateway):
    from orchestrator_runtime.clients import ClientRegistry

    app, runtime, adapter = gateway
    runtime.clients = ClientRegistry.from_tokens([("a", "token-a"), ("b", "token-b")])
    with TestClient(app) as client:
        for token in ("token-a", "token-b"):
            headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "shared"}
            assert client.post(PATH, json=BODY, headers=headers).status_code == 200
            assert (
                client.post(PATH, json=BODY, headers=headers).headers[
                    "X-Idempotency-Replayed"
                ]
                == "true"
            )
    assert adapter.calls == 2


def test_unhandled_exception_releases_key(gateway, monkeypatch):
    app, runtime, adapter = gateway
    complete = runtime.complete

    def fail(*args, **kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(runtime, "complete", fail)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.post(PATH, json=BODY, headers=HEADERS).status_code == 500
        monkeypatch.setattr(runtime, "complete", complete)
        assert client.post(PATH, json=BODY, headers=HEADERS).status_code == 200
    assert adapter.calls == 1
