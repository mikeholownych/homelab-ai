"""Tests for tiered per-model and per-pool client rate quotas."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestrator_runtime import CapabilityRegistry, EvidenceStore, InMemoryAdapter, OrchestratorRuntime
from orchestrator_runtime.clients import Client, ClientRegistry, QuotaExceeded
from tests.test_orchestrator_runtime import worker


def test_tiered_quota_parsing_from_file(tmp_path):
    registry_file = tmp_path / "clients.json"
    dummy_digest = "a" * 64
    config = {
        "clients": [
            {
                "client_id": "tiered-client",
                "token_sha256": dummy_digest,
                "scopes": ["workload"],
                "quota": {
                    "requests_per_minute": 100,
                    "tokens_per_day": 1000000,
                    "models": {
                        "qwen-coder": {"requests_per_minute": 10, "tokens_per_day": 50000},
                    },
                    "pools": {
                        "lead": {"requests_per_minute": 20, "tokens_per_day": 200000},
                    },
                },
            }
        ]
    }
    registry_file.write_text(json.dumps(config), encoding="utf-8")
    reg = ClientRegistry.from_file(registry_file)
    clients = reg.clients()
    assert len(clients) == 1
    c = clients[0]
    assert c.client_id == "tiered-client"
    assert c.requests_per_minute == 100
    assert c.tokens_per_day == 1000000
    assert "qwen-coder" in c.model_quotas
    assert c.model_quotas["qwen-coder"]["requests_per_minute"] == 10
    assert c.model_quotas["qwen-coder"]["tokens_per_day"] == 50000
    assert "lead" in c.pool_quotas
    assert c.pool_quotas["lead"]["requests_per_minute"] == 20


def test_tiered_model_rate_limiting():
    c = Client(
        client_id="c1",
        token_sha256="b" * 64,
        scopes=frozenset({"workload"}),
        requests_per_minute=100,
        model_quotas={
            "expensive-model": {"requests_per_minute": 2},
        },
    )
    reg = ClientRegistry([c])

    # Model admission: first 2 requests succeed
    reg.admit(c, model="expensive-model")
    reg.admit(c, model="expensive-model")

    # 3rd request for expensive-model is rejected
    with pytest.raises(QuotaExceeded) as exc:
        reg.admit(c, model="expensive-model")
    assert "expensive-model" in str(exc.value)

    # But request for another model still passes under global limit
    reg.admit(c, model="cheap-model")


def test_tiered_pool_token_budget_and_persistence(tmp_path):
    state_file = tmp_path / "client-state.json"
    c = Client(
        client_id="c2",
        token_sha256="c" * 64,
        scopes=frozenset({"workload"}),
        pool_quotas={
            "lead": {"tokens_per_day": 1000},
        },
    )
    reg = ClientRegistry([c], state_path=state_file, flush_interval_seconds=0.01)

    reg.admit(c, pool="lead")
    reg.charge_tokens(c, 800, pool="lead", sync=True)

    usage = reg.usage("c2")
    assert usage["tokens_today"] == 800
    assert usage["pools"]["lead"] == 800

    # Charge remaining 300 (exceeds 1000 limit)
    reg.charge_tokens(c, 300, pool="lead", sync=True)
    assert reg.usage("c2")["pools"]["lead"] == 1100

    with pytest.raises(QuotaExceeded) as exc:
        reg.admit(c, pool="lead")
    assert "pool 'lead'" in str(exc.value)

    # Test persistence and restore
    new_reg = ClientRegistry([c], state_path=state_file)
    assert new_reg.usage("c2")["pools"]["lead"] == 1100
    with pytest.raises(QuotaExceeded):
        new_reg.admit(c, pool="lead")


def test_runtime_complete_enforces_model_and_pool_quotas(tmp_path):
    w1 = worker("w1")
    c = Client(
        client_id="app-user",
        token_sha256="d" * 64,
        scopes=frozenset({"workload"}),
        model_quotas={
            "engineering/w1": {"requests_per_minute": 1},
        },
    )
    runtime = OrchestratorRuntime(
        CapabilityRegistry([w1]),
        {"w1": InMemoryAdapter("reply")},
        EvidenceStore(tmp_path / "evidence.jsonl"),
    )
    runtime.clients = ClientRegistry([c])

    req = {"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}]}

    # First completion succeeds
    res1 = runtime.complete(req, client=c)
    assert res1["status"] == "ok"

    # Second completion hits 429 quota_exceeded for model
    res2 = runtime.complete(req, client=c)
    assert res2["status"] == "limited"
    assert res2["http_status"] == 429
    assert "engineering/w1" in res2["message"]


def quota_client(**limits):
    return Client("app", "e" * 64, frozenset({"workload"}), **limits)


@pytest.mark.parametrize("global_limit", [1, None])
def test_alias_and_pool_charge_once(tmp_path, global_limit):
    from dataclasses import replace
    from orchestrator_runtime.routing import Router

    client = quota_client(requests_per_minute=global_limit, model_quotas={"alias": {"tokens_per_day": 1}},
                          pool_quotas={"lead": {"requests_per_minute": 2}})
    runtime = OrchestratorRuntime(
        CapabilityRegistry([replace(worker("w"), pool="lead")]), {"w": InMemoryAdapter("reply")},
        EvidenceStore(tmp_path / "log"), router=Router.from_config(
            [{"id": "default", "match": {}, "pool": "lead"}], {"alias": {"pool": "lead"}}))
    runtime.clients = ClientRegistry([client])
    request = {"model": "alias", "messages": [{"role": "user", "content": "hi"}]}
    assert runtime.complete(request, client=client)["status"] == "ok"
    usage = runtime.clients.usage("app")
    assert usage["models"] == {"alias": usage["tokens_today"]}
    assert usage["pools"] == {"lead": usage["tokens_today"]}
    assert runtime.complete(request, client=client)["http_status"] == 429


@pytest.mark.parametrize("tier", ["model", "pool"])
@pytest.mark.parametrize("restore", [False, True])
def test_tier_refill_and_restore(tmp_path, monkeypatch, tier, restore):
    from orchestrator_runtime import clients

    client = quota_client(**{tier + "_quotas": {"x": {"requests_per_minute": 2}}})
    path = tmp_path / "state.json"
    reg = ClientRegistry([client], state_path=path)
    if restore:
        reg.charge_tokens(client, 1, sync=True)
        reg = ClientRegistry([client], state_path=path)
    now = 100
    monkeypatch.setattr(clients.time, "monotonic", lambda: now)
    for _ in range(2):
        reg.admit(client, **{tier: "x"})
    now += 15
    with pytest.raises(QuotaExceeded):
        reg.admit(client, **{tier: "x"})
    now += 15
    reg.admit(client, **{tier: "x"})
    with pytest.raises(QuotaExceeded):
        reg.admit(client, **{tier: "x"})


def test_completion_utc_rollover(monkeypatch):
    from datetime import datetime
    from orchestrator_runtime import clients

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, day, tzinfo=tz)

    monkeypatch.setattr(clients, "datetime", Clock)
    client = quota_client()
    reg = ClientRegistry([client])
    day = 14
    reg.admit(client)
    reg.charge_tokens(client, 5, model="m", pool="p")
    day = 15
    reg.charge_tokens(client, 7, model="m", pool="p")
    reg.admit(client)
    assert reg.usage("app") == {"day": "2026-12-15", "tokens_today": 7, "models": {"m": 7}, "pools": {"p": 7}}


def test_save_retries_after_failure(tmp_path):
    path = tmp_path / "missing" / "state.json"
    client = quota_client()
    reg = ClientRegistry([client], state_path=path)
    reg.charge_tokens(client, 5, sync=True)
    path.parent.mkdir()
    reg.save_state()
    assert ClientRegistry([client], state_path=path).usage("app")["tokens_today"] == 5


def test_quota_saves_publish_coherent_totals(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    path = tmp_path / "usage.json"
    client = quota_client()
    reg = ClientRegistry([client], state_path=path, flush_interval_seconds=3600)
    reg.charge_tokens(client, 5, model="m", pool="p")
    captured, resume = threading.Event(), threading.Event()
    dumps = json.dumps

    def delayed(payload):
        if not captured.is_set():
            captured.set()
            assert resume.wait(3)
        return dumps(payload)

    monkeypatch.setattr(json, "dumps", delayed)
    with ThreadPoolExecutor(2) as executor:
        old = executor.submit(reg.save_state)
        assert captured.wait(2)
        reg.charge_tokens(client, 7, model="m", pool="p")
        newer = executor.submit(reg.save_state)
        try:
            newer.result(timeout=0.3)
        except TimeoutError:
            pass
        finally:
            resume.set()
        old.result()
        newer.result()
    assert ClientRegistry([client], state_path=path).usage("app") == reg.usage("app")


def test_same_pool_retry_consumes_one_admission(tmp_path):
    from dataclasses import replace
    from unittest.mock import Mock
    from orchestrator_runtime import ProviderError

    limit = {"requests_per_minute": 1}
    client = quota_client(requests_per_minute=1, model_quotas={"engineering/lead": limit},
                          pool_quotas={"lead": limit})
    workers = [replace(worker(name), pool="lead", public_model_id="engineering/lead") for name in ("a", "b")]
    adapter = InMemoryAdapter("reply")
    adapter.complete = Mock(side_effect=[
        ProviderError("offline", pre_generation=True),
        {"content": "reply", "usage": {"prompt_tokens": 11, "completion_tokens": 6}},
    ])
    runtime = OrchestratorRuntime(CapabilityRegistry(workers), {"a": adapter, "b": adapter},
                                  EvidenceStore(tmp_path / "log"))
    runtime.clients = ClientRegistry([client])
    request = {"model": "engineering/lead", "messages": [{"role": "user", "content": "hi"}]}
    assert runtime.complete(request, client=client)["status"] == "ok"
    assert adapter.complete.call_count == 2
    usage = runtime.clients.usage("app")
    assert usage["tokens_today"] == 17
    assert usage["models"] == {"engineering/lead": 17}
    assert usage["pools"] == {"lead": 17}
    assert runtime.complete(request, client=client)["http_status"] == 429
    assert runtime.clients.usage("app") == usage
    assert adapter.complete.call_count == 2


def drain_runtime(tmp_path):
    return OrchestratorRuntime(
        CapabilityRegistry([worker("one"), worker("two")]),
        {"one": InMemoryAdapter("ok"), "two": InMemoryAdapter("ok")},
        EvidenceStore(tmp_path / "events.jsonl"), state_path=tmp_path / "gateway-state.json")


@pytest.mark.parametrize("transport", ["asgi", "sync"])
@pytest.mark.parametrize("action", ["drain", "undrain"])
def test_failed_drain_publication(tmp_path, monkeypatch, transport, action):
    import threading
    from http.client import HTTPConnection
    from orchestrator_gateway import GatewayServer, create_asgi_gateway, create_gateway

    runtime = drain_runtime(tmp_path)
    if action == "undrain":
        assert runtime.drain("one")["status"] == "drained"
    else:
        runtime.save_state()
    previous = runtime.state_path.read_bytes()
    clients = ClientRegistry.from_tokens([("admin", "fixture")], scopes=["admin"])
    headers = {"Authorization": "Bearer fixture"}
    url = "/admin/workers/one/" + action
    replace = Path.replace

    def fail_state(self, target):
        if target == runtime.state_path:
            raise OSError("injected state failure")
        return replace(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_state)
        if transport == "asgi":
            from starlette.testclient import TestClient
            with TestClient(create_asgi_gateway(runtime, clients=clients)) as client:
                response = client.post(url, headers=headers)
                status, body = response.status_code, response.json()
        else:
            server = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, clients=clients))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            connection = HTTPConnection(*server.server_address, timeout=3)
            try:
                connection.request("POST", url, headers=headers)
                response = connection.getresponse()
                status, body = response.status, json.loads(response.read())
            finally:
                connection.close()
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)
    assert status == 503
    assert body["status"] == "persistence_failed"
    assert "one" in runtime.admission.drained()
    assert runtime.state_path.read_bytes() == previous
    assert getattr(runtime, action)("one")["status"] == ("drained" if action == "drain" else "active")
    assert ("one" in drain_runtime(tmp_path).admission.drained()) == (action == "drain")


def _cycle_drain(directory: Path) -> None:
    current = drain_runtime(directory)
    assert current.drain("one")["status"] == "drained"
    assert current.undrain("one")["status"] == "active"


def test_stale_shutdown_after_other_process_drain_cycle(tmp_path: Path) -> None:
    import multiprocessing

    old = drain_runtime(tmp_path)
    old.admission.drain("one")
    old.admission.drain("two")
    # The new generation returns one to its original state before the old
    # generation publishes. Only the unrelated pending drain should survive.
    child = multiprocessing.get_context("spawn").Process(target=_cycle_drain, args=(tmp_path,))
    child.start()
    try:
        child.join(10)
        assert child.exitcode == 0
    finally:
        if child.is_alive():
            child.kill()
            child.join(2)
        child.close()
    old.save_state()
    assert set(drain_runtime(tmp_path).admission.drained()) == {"two"}


def test_overlapping_gateway_generations_preserve_drain_decisions(tmp_path):
    old, new = drain_runtime(tmp_path), drain_runtime(tmp_path)
    new.drain("one")
    old.save_state()
    assert "one" in drain_runtime(tmp_path).admission.drained()
    old.drain("two")
    assert set(drain_runtime(tmp_path).admission.drained()) == {"one", "two"}
    new.undrain("two")
    old.save_state()
    assert set(drain_runtime(tmp_path).admission.drained()) == {"one"}


@pytest.mark.parametrize("payload", ["{", '{"drained":[]}', '{"drained":{"one":"bad"}}', None])
def test_invalid_drain_state_stops_startup(tmp_path, payload):
    path = tmp_path / "gateway-state.json"
    if payload is None:
        path.mkdir()
    else:
        path.write_text(payload)
    with pytest.raises((ValueError, OSError)):
        drain_runtime(tmp_path)


def test_other_drain_does_not_hide_pending_change(tmp_path):
    runtime = drain_runtime(tmp_path)
    runtime.admission.drain("one")
    runtime.drain("two")
    runtime.save_state()
    assert drain_runtime(tmp_path).admission.drained() == runtime.admission.drained()


def test_concurrent_drain_writers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    start = Barrier(2)

    def drain(runtime, name):
        start.wait(timeout=3)
        return runtime.drain(name)["status"]

    first, second = drain_runtime(tmp_path), drain_runtime(tmp_path)
    with ThreadPoolExecutor(2) as executor:
        futures = [executor.submit(drain, first, "one"), executor.submit(drain, second, "two")]
        assert [f.result(timeout=5) for f in futures] == ["drained", "drained"]
    assert set(drain_runtime(tmp_path).admission.drained()) == {"one", "two"}


@pytest.mark.parametrize("transport", ["asgi", "sync"])
@pytest.mark.parametrize("outputs", [None, 0, 1, 2, 3], ids=["reset", "empty", "single", "tool", "multiple"])
def test_stream_timing_ignores_empty_and_terminal_frames(tmp_path, monkeypatch, transport, outputs):
    import threading
    import time
    from http.client import HTTPConnection
    from unittest.mock import Mock
    from orchestrator_gateway import GatewayServer, asgi, create_asgi_gateway, create_gateway, server

    clock = Mock(wraps=time)
    clock.monotonic.return_value = 100.0
    monkeypatch.setattr(asgi if transport == "asgi" else server, "time", clock)

    class Frames:
        supports_streaming = True
        supports_cancel = True

        def complete(self, request, timeout, on_stream_start, on_stream_chunk, **kwargs):
            on_stream_start()
            finish = "stop" if outputs else "length"
            frames = [(1, {"role": "assistant"}), (2, {"content": ""})]
            if outputs:
                frames.append((3, {"content": "hello"} if outputs == 1 else {"reasoning_content": "thinking"}))
            frames.append((4, {}))
            if outputs == 2:
                finish = "tool_calls"
                call = {"id": "call_1", "type": "function", "function": {"name": "read", "arguments": "{}"}}
                frames.extend([
                    (5, {"tool_calls": [dict(call, index=0, function={"name": "read", "arguments": "{"})]}),
                    (9, {"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]}),
                ])
            if outputs == 3:
                frames.extend([(5, {"content": "hello"}), (6, {"content": ""}), (9, {"content": "!"})])
            for offset, delta in frames:
                clock.monotonic.return_value = 100.0 + offset
                on_stream_chunk({"choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
            if outputs is None:
                raise ConnectionResetError("provider disconnected before output")
            clock.monotonic.return_value = 110.0
            on_stream_chunk({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
            clock.monotonic.return_value = 111.0
            on_stream_chunk({"choices": [], "usage": {"completion_tokens": outputs}})
            if outputs == 2:
                return {"content": "", "tool_calls": [call], "provider_finish_reason": finish}
            return {"content": {0: "", 1: "hello", 3: "hello!"}[outputs], "tool_calls": [],
                    "provider_finish_reason": finish}

    runtime = OrchestratorRuntime(CapabilityRegistry([worker("one")]), {"one": Frames()},
                                  EvidenceStore(tmp_path / "evidence.jsonl"))
    headers = {"Authorization": "Bearer fixture", "Content-Type": "application/json"}
    payload = {"model": "engineering/one", "stream": True, "messages": [{"role": "user", "content": "hi"}]}
    url = "/v1/chat/completions"
    if transport == "asgi":
        from starlette.testclient import TestClient
        with TestClient(create_asgi_gateway(runtime, "fixture")) as client:
            response = client.post(url, headers=headers, json=payload)
            status, data = response.status_code, response.content
    else:
        gateway = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, "fixture"))
        thread = threading.Thread(target=gateway.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection(*gateway.server_address, timeout=3)
        try:
            connection.request("POST", url, body=json.dumps(payload), headers=headers)
            response = connection.getresponse()
            status, data = response.status, response.read()
        finally:
            connection.close()
            gateway.shutdown()
            gateway.server_close()
            thread.join(timeout=2)
    assert status == 200
    assert (b"event: error" if outputs is None else b"[DONE]") in data
    assert (b"hello" in data) == (outputs in (1, 3))
    if outputs == 2:
        chunks = [json.loads(line[6:]) for line in data.splitlines()
                  if line.startswith(b"data: {")]
        calls = [call for chunk in chunks for choice in chunk.get("choices", [])
                 for call in choice.get("delta", {}).get("tool_calls", [])]
        assert calls == [{"index": 0, "id": "call_1", "type": "function",
                          "function": {"name": "read", "arguments": "{}"}}]
    intervals = runtime.metrics.inference_inter_token_latency_seconds.get_distribution(worker_id="one")
    expected = {2: (1, 8.0), 3: (2, 6.0)}.get(outputs, (0, 0.0))
    assert (intervals["count"], intervals["sum"]) == expected
    first = runtime.metrics.inference_ttft_seconds.get_distribution(worker_id="one")
    assert (first["count"], first["sum"]) == ((1, 3.0) if outputs else (0, 0.0))
    record, = runtime.telemetry.query(worker_id="one")
    if outputs is None:
        assert record.status == "failed" and record.stream
        assert record.error_message == "ConnectionResetError"
    assert record.ttft_seconds == (3.0 if outputs else None)
    assert record.inter_token_latency_seconds == intervals["avg"]


@pytest.mark.parametrize("tier", ["global", "model", "pool"])
def test_full_minute_after_fractional_refills(monkeypatch, tier):
    from orchestrator_runtime import clients

    now = clients.time.monotonic()
    monkeypatch.setattr(clients.time, "monotonic", lambda: now)
    limit = {"requests_per_minute": 1}
    client = quota_client(**(limit if tier == "global" else {tier + "_quotas": {"x": limit}}))
    registry = ClientRegistry([client])
    args = {} if tier == "global" else {tier: "x"}
    registry.admit(client, **args)
    for _ in range(5):
        now += 10
        with pytest.raises(QuotaExceeded):
            registry.admit(client, **args)
    now += 10
    registry.admit(client, **args)
    with pytest.raises(QuotaExceeded):
        registry.admit(client, **args)


@pytest.mark.parametrize("payload", [
    pytest.param('{"drained":{"one":' + '9' * 400 + '}}', id="oversized-stamp"),
    pytest.param('[' * 20000, id="nested-state"),
    pytest.param('{"drained":{"two":1},"drained":{}}', id="duplicate-drained"),
    pytest.param('{"drained":{"two":1,"two":2}}', id="duplicate-worker"),
])
def test_invalid_state_during_drain(tmp_path, payload):
    runtime = drain_runtime(tmp_path)
    runtime.state_path.write_text(payload)
    result = runtime.drain("one")
    assert result["status"] == "persistence_failed"
    assert result["http_status"] == 503
    assert "one" in runtime.admission.drained()
    assert runtime.state_path.read_text() == payload
    with pytest.raises(ValueError):
        drain_runtime(tmp_path)


def test_empty_tool_fragments_preserve_stream_timing():
    from unittest.mock import Mock
    from orchestrator_gateway.chat_contract import observe_stream_delta

    state, timing, metrics = {}, {}, Mock()

    def fragment(now, **fields):
        delta = {"tool_calls": [{"index": 0, "type": "function", **fields}]}
        observe_stream_delta([{"delta": delta}], state, timing, metrics, "one", 0, now)

    fragment(1)
    fragment(2, id="", function={"name": "", "arguments": ""})
    assert state == timing == {}
    fragment(3, id="call_1")
    fragment(4, function={"arguments": ""})
    fragment(5, function={"name": "read"})
    fragment(9, function={"arguments": "{}"})
    assert timing == {"ttft": 3, "avg_itl": 3}
    assert state["itl_count"] == 2 and state["itl_sum"] == 6
    assert metrics.inference_inter_token_latency_seconds.observe.call_count == 2


@pytest.mark.parametrize("rollover", [False, True])
def test_overlapping_quota_generations(tmp_path, monkeypatch, rollover):
    from datetime import datetime
    from orchestrator_runtime import clients

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, day, tzinfo=tz)

    monkeypatch.setattr(clients, "datetime", Clock)
    day = 14
    client = quota_client()

    def registry():
        return ClientRegistry([client], state_path=tmp_path / "usage.json", flush_interval_seconds=3600)

    old = registry()
    old.charge_tokens(client, 11, model="m", pool="p", sync=True)
    new = registry()
    old.charge_tokens(client, 17, model="m", pool="p")
    if rollover:
        day = 15
    new.charge_tokens(client, 7, model="m", pool="p", sync=True)
    old.save_state()
    old.save_state(force=True)
    total = 7 if rollover else 35
    assert registry().usage("app") == old.usage("app") == {
        "day": f"2026-12-{day}", "tokens_today": total, "models": {"m": total}, "pools": {"p": total}}


def test_concurrent_quota_publishers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    client = quota_client()
    path = tmp_path / "usage.json"
    ready = Barrier(2)

    def publish(amount):
        registry = ClientRegistry([client], state_path=path, flush_interval_seconds=3600)
        registry.charge_tokens(client, amount, model="alias", pool="lead")
        ready.wait(timeout=3)
        registry.save_state()

    with ThreadPoolExecutor(2) as executor:
        list(executor.map(publish, [11, 17]))
    usage = ClientRegistry([client], state_path=path).usage("app")
    assert usage["tokens_today"] == usage["models"]["alias"] == usage["pools"]["lead"] == 28


@pytest.mark.parametrize("tier", ["global", "models", "pools"])
def test_rotation_preserves_each_daily_balance(tmp_path, monkeypatch, tier):
    from orchestrator_runtime.clients import token_digest

    path = tmp_path / "clients.json"
    state = tmp_path / "client-usage.json"
    monkeypatch.setenv("ORCHESTRATOR_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("ORCHESTRATOR_CLIENTS_FILE", str(path))
    monkeypatch.delenv("ORCHESTRATOR_ROUTES", raising=False)
    monkeypatch.delenv("ORCHESTRATOR_POOL_QUALITY_WEIGHTS", raising=False)
    limit = {"tokens_per_day": 35}
    key = "alias" if tier == "models" else "lead"
    quota = limit if tier == "global" else {tier: {key: limit}}

    def rotate(token: str) -> None:
        path.write_text(json.dumps({"clients": [{
            "client_id": "app", "scopes": ["workload"],
            "token_sha256": token_digest(token), "quota": quota,
        }]}))

    rotate("old")
    runtime = OrchestratorRuntime(CapabilityRegistry([worker("w")]), {"w": InMemoryAdapter("ok")},
                                  EvidenceStore(tmp_path / "events"))
    runtime.clients = registry = ClientRegistry.from_file(path, state_path=state)
    registry.flush_interval_seconds = 3600
    old = registry.authenticate("Bearer old")
    registry.charge_tokens(old, 11, model="alias", pool="lead", sync=True)
    registry.charge_tokens(old, 17, model="alias", pool="lead")
    assert ClientRegistry.from_file(path, state_path=state).usage("app")["tokens_today"] == 11
    rotate("new")
    runtime.reload_config()
    registry.charge_tokens(old, 7, model="alias", pool="lead")
    expected = {"day": registry.usage("app")["day"], "tokens_today": 35,
                "models": {"alias": 35}, "pools": {"lead": 35}}

    def check(active: ClientRegistry) -> None:
        current = active.authenticate("Bearer new")
        assert current is not None
        assert active.usage("app") == expected
        with pytest.raises(QuotaExceeded, match="daily token"):
            active.admit(current, model="alias", pool="lead")
        assert active.usage("app") == expected

    check(runtime.clients)
    runtime.clients.save_state()
    check(ClientRegistry.from_file(path, state_path=state))


def test_quota_retry_after_other_process_publishes(tmp_path, monkeypatch):
    import subprocess
    import sys

    client = quota_client(tokens_per_day=35)
    path = tmp_path / "usage.json"

    def reopen():
        return ClientRegistry([client], state_path=path, flush_interval_seconds=3600)

    old = reopen()
    old.charge_tokens(client, 11, model="alias", pool="lead", sync=True)
    before = path.read_bytes()
    replace = Path.replace

    def fail_usage(source, target):
        if target == path:
            raise OSError("injected usage publication failure")
        return replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_usage)
        old.charge_tokens(client, 17, model="alias", pool="lead", sync=True)
    assert path.read_bytes() == before
    child = """
import sys
from pathlib import Path
from orchestrator_runtime.clients import Client, ClientRegistry
client = Client("app", "e" * 64, frozenset({"workload"}), tokens_per_day=35)
registry = ClientRegistry([client], state_path=Path(sys.argv[1]))
registry.charge_tokens(client, 7, model="alias", pool="lead", sync=True)
"""
    subprocess.run([sys.executable, "-c", child, str(path)], timeout=8, check=True)
    assert reopen().usage("app")["tokens_today"] == 18
    old.save_state()
    assert reopen().usage("app")["tokens_today"] == 35
    old.save_state(force=True)
    current = reopen()
    usage = current.usage("app")
    assert usage["tokens_today"] == usage["models"]["alias"] == usage["pools"]["lead"] == 35
    with pytest.raises(QuotaExceeded, match="daily token"):
        current.admit(client, model="alias", pool="lead")


@pytest.mark.parametrize("boundary,total", [("before", 18), ("after", 35)])
def test_quota_process_death_at_publication(tmp_path, boundary, total, monkeypatch):
    import signal
    import subprocess
    import sys

    from datetime import datetime, timezone
    from unittest.mock import Mock
    from orchestrator_runtime import clients

    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(clients, "datetime", clock)
    path = tmp_path / "usage.json"
    client = quota_client(tokens_per_day=total)

    def reopen():
        return ClientRegistry([client], state_path=path, flush_interval_seconds=3600)

    survivor = reopen()
    survivor.charge_tokens(client, 11, model="alias", pool="lead", sync=True)
    child = """
import os, signal, sys
from pathlib import Path
from orchestrator_runtime.clients import Client, ClientRegistry

from datetime import datetime, timezone
from unittest.mock import Mock
from orchestrator_runtime import clients

clients.datetime = Mock()
clients.datetime.now.return_value = datetime(2026, 12, 15, tzinfo=timezone.utc)
path = Path(sys.argv[1])
client = Client("app", "e" * 64, frozenset({"workload"}))
registry = ClientRegistry([client], state_path=path)
replace = Path.replace

def interrupt(source, target):
    if target != path:
        return replace(source, target)
    if sys.argv[2] == "after":
        replace(source, target)
    os.kill(os.getpid(), signal.SIGKILL)

Path.replace = interrupt
registry.charge_tokens(client, 17, model="alias", pool="lead", sync=True)
"""
    result = subprocess.run([sys.executable, "-c", child, str(path), boundary], timeout=8)
    assert result.returncode == -signal.SIGKILL
    assert reopen().usage("app")["tokens_today"] == total - 7
    survivor.charge_tokens(client, 7, model="alias", pool="lead", sync=True)
    survivor.save_state(force=True)
    current = reopen()
    usage = current.usage("app")
    assert usage["tokens_today"] == usage["models"]["alias"] == usage["pools"]["lead"] == total
    with pytest.raises(QuotaExceeded, match="daily token"):
        current.admit(client, model="alias", pool="lead")
