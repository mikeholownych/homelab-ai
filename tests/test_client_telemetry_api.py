from __future__ import annotations

import json
import threading
import time
from http.client import HTTPConnection

import pytest

from orchestrator_gateway import GatewayServer, create_gateway
from orchestrator_runtime import (
    CapabilityRegistry,
    EvidenceStore,
    InMemoryAdapter,
    OrchestratorRuntime,
)
from orchestrator_runtime.clients import Client, ClientRegistry, token_digest
from orchestrator_runtime.telemetry import (
    API_VERSION,
    METRICS_CATALOGUE,
    UNAVAILABLE_CAPABILITIES,
    RequestTelemetryBuffer,
    RequestTelemetryRecord,
)
from tests.test_orchestrator_runtime import worker


class StreamingTelemetryAdapter:
    supports_streaming = True

    def __init__(self, *, tokens=("Hello", " ", "world", "!"), chunk_delay=0.01):
        self.tokens = tokens
        self.chunk_delay = chunk_delay

    def complete(self, request, timeout, cancel=None, on_stream_start=None, on_stream_chunk=None):
        if on_stream_start:
            on_stream_start()
        time.sleep(self.chunk_delay)
        for i, tok in enumerate(self.tokens):
            time.sleep(self.chunk_delay)
            if on_stream_chunk:
                on_stream_chunk({"choices": [{"index": 0, "delta": {"content": tok}, "finish_reason": None}]})
        return {
            "content": "".join(self.tokens),
            "tool_calls": [],
            "provider_finish_reason": "stop",
            "usage": {"prompt_tokens": 12, "completion_tokens": len(self.tokens)},
        }


def _make_record(req_id: str, client_id: str, worker_id: str = "worker1", model: str = "engineering/lead") -> RequestTelemetryRecord:
    return RequestTelemetryRecord(
        request_id=req_id,
        client_id=client_id,
        worker_id=worker_id,
        pool="lead",
        model=model,
        model_id="m1",
        artifact_digest="sha256:1234567890abcdef",
        stream=False,
        priority="interactive",
        status="completed",
        termination="complete",
        finish_reason="stop",
        prompt_tokens=10,
        completion_tokens=5,
        cached_prompt_tokens=None,
        queue_duration_seconds=0.001,
        ttft_seconds=0.015,
        ttft_provenance="engine_reported_timings",
        inter_token_latency_seconds=0.005,
        itl_provenance="engine_reported_timings",
        duration_seconds=0.040,
        timestamp="2026-10-09T12:00:00Z",
    )


def _setup_test_gateway(tmp_path):
    """Sets up a GatewayServer with multiple clients of different scopes."""
    clients = ClientRegistry([
        Client("workload-only", token_digest("workload-token"), frozenset(["workload"])),
        Client("telemetry-client", token_digest("telemetry-token"), frozenset(["workload", "telemetry"])),
        Client("monitoring-client", token_digest("monitoring-token"), frozenset(["monitoring"])),
        Client("client-b", token_digest("client-b-token"), frozenset(["workload", "telemetry"])),
    ])

    registry = CapabilityRegistry([worker("worker1")])
    streaming_adapter = StreamingTelemetryAdapter()
    runtime = OrchestratorRuntime(
        registry,
        {"worker1": streaming_adapter},
        EvidenceStore(tmp_path / "evidence.jsonl"),
    )
    # create_gateway will attach clients to runtime
    server = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, clients=clients))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, runtime


def test_buffer_capacity_and_client_isolation():
    buffer = RequestTelemetryBuffer(max_size=3)
    r1 = _make_record("req-1", "client-a")
    r2 = _make_record("req-2", "client-b")
    r3 = _make_record("req-3", "client-a", worker_id="worker2")
    r4 = _make_record("req-4", "client-a")

    buffer.record(r1)
    buffer.record(r2)
    buffer.record(r3)
    assert buffer.count() == 3

    # Add r4, r1 should be evicted (FIFO)
    buffer.record(r4)
    assert buffer.count() == 3
    assert buffer.get_by_id("req-1") is None
    assert buffer.get_by_id("req-4") is not None

    # Isolation check: client-a cannot see req-2
    assert buffer.get_by_id("req-2", client_id="client-a") is None
    assert buffer.get_by_id("req-2", client_id="client-b") is not None

    # Listing for client-a returns only client-a records (req-3, req-4)
    records_a = buffer.query(client_id="client-a")
    assert len(records_a) == 2
    assert {r.request_id for r in records_a} == {"req-3", "req-4"}


def test_unauthenticated_capabilities_rejected(tmp_path):
    server, thread, _ = _setup_test_gateway(tmp_path)
    try:
        host, port = server.server_address
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/capabilities")
        res = conn.getresponse()
        assert res.status == 401
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_authenticated_capabilities_discovery(tmp_path):
    server, thread, _ = _setup_test_gateway(tmp_path)
    try:
        host, port = server.server_address
        conn = HTTPConnection(host, port)
        # Any authenticated client can discover capabilities
        conn.request("GET", "/v1/telemetry/capabilities", headers={"Authorization": "Bearer workload-token"})
        res = conn.getresponse()
        assert res.status == 200
        data = json.loads(res.read().decode())
        assert data["api_version"] == API_VERSION
        assert data["version"] == API_VERSION
        assert "supported_metrics" in data
        assert len(data["supported_metrics"]) == len(METRICS_CATALOGUE)

        metric_names = [m["metric"] for m in data["supported_metrics"]]
        assert "ttft_seconds" in metric_names
        assert "inter_token_latency_seconds" in metric_names
        assert "queue_wait_seconds" in metric_names
        assert "duration_seconds" in metric_names
        assert "prompt_tokens" in metric_names
        assert "completion_tokens" in metric_names
        assert "kv_cache_usage_ratio" in metric_names
        assert "prefix_cache_hit_ratio" in metric_names
        assert "requests_running" in metric_names

        assert "scopes" in data
        assert "appliance" in data["scopes"]
        assert "worker" in data["scopes"]
        assert "request" in data["scopes"]

        assert "retrieval_limits" in data
        assert data["retrieval_limits"]["max_limit"] == 100
        assert data["retrieval_limits"]["default_limit"] == 10

        assert "request_correlation" in data
        assert data["request_correlation"]["available"] is True

        assert "unavailable_capabilities" in data
        assert len(data["unavailable_capabilities"]) == len(UNAVAILABLE_CAPABILITIES)
        unavailable_caps = [c["capability"] for c in data["unavailable_capabilities"]]
        assert "gpu_hardware_sensors_via_api" in unavailable_caps
        assert "raw_prompt_payload_storage" in unavailable_caps
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_scope_authorization_enforcement(tmp_path):
    server, thread, _ = _setup_test_gateway(tmp_path)
    try:
        host, port = server.server_address

        # 1. Workload-only client cannot access aggregate appliance or worker scope
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=appliance", headers={"Authorization": "Bearer workload-token"})
        res = conn.getresponse()
        assert res.status == 403
        conn.close()

        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=worker", headers={"Authorization": "Bearer workload-token"})
        res = conn.getresponse()
        assert res.status == 403
        conn.close()

        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=request", headers={"Authorization": "Bearer workload-token"})
        res = conn.getresponse()
        # Request scope without request_id is denied for workload-only without telemetry scope
        assert res.status == 403
        conn.close()

        # 2. Telemetry client can access appliance, worker, and request scopes
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=appliance", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 200
        appliance_data = json.loads(res.read().decode())
        assert appliance_data["scope"] == "appliance"
        assert "appliance" in appliance_data
        conn.close()

        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=worker", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 200
        worker_data = json.loads(res.read().decode())
        assert worker_data["scope"] == "worker"
        assert "workers" in worker_data
        conn.close()

        # 3. Monitoring client can access appliance and worker scopes
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=appliance", headers={"Authorization": "Bearer monitoring-token"})
        res = conn.getresponse()
        assert res.status == 200
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_request_correlation_and_isolation(tmp_path):
    server, thread, _ = _setup_test_gateway(tmp_path)
    try:
        host, port = server.server_address

        # Perform streaming request as telemetry-client (client A)
        chat_body = json.dumps({
            "model": "engineering/worker1",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": True,
        })
        conn = HTTPConnection(host, port)
        conn.request("POST", "/v1/chat/completions", body=chat_body, headers={
            "Authorization": "Bearer telemetry-token",
            "Content-Type": "application/json",
        })
        res = conn.getresponse()
        assert res.status == 200
        req_id_a = res.getheader("X-Request-ID")
        assert req_id_a is not None
        # Drain response
        res.read()
        conn.close()

        # Perform request as client-b
        conn = HTTPConnection(host, port)
        conn.request("POST", "/v1/chat/completions", body=chat_body, headers={
            "Authorization": "Bearer client-b-token",
            "Content-Type": "application/json",
        })
        res = conn.getresponse()
        assert res.status == 200
        req_id_b = res.getheader("X-Request-ID")
        assert req_id_b is not None
        res.read()
        conn.close()

        # Client A queries its own request -> 200
        conn = HTTPConnection(host, port)
        conn.request("GET", f"/v1/telemetry/inference?request_id={req_id_a}", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 200
        data_a = json.loads(res.read().decode())
        assert "requests" in data_a
        assert len(data_a["requests"]) == 1
        rec_a = data_a["requests"][0]
        assert rec_a["request_id"] == req_id_a
        assert rec_a["client_id"] == "telemetry-client"
        assert rec_a["stream"] is True
        assert rec_a["ttft_provenance"] == "streaming_first_chunk"
        assert rec_a["itl_provenance"] == "streaming_delta_intervals"
        assert rec_a["ttft_seconds"] is not None and rec_a["ttft_seconds"] > 0
        assert rec_a["inter_token_latency_seconds"] is not None and rec_a["inter_token_latency_seconds"] > 0
        assert rec_a["prompt_tokens"] == 12
        assert rec_a["completion_tokens"] == 4
        # Verify no raw prompt or completion is in the record
        assert "content" not in rec_a
        assert "messages" not in rec_a
        assert "prompt" not in rec_a
        conn.close()

        # Workload-only client querying its own request by request_id should succeed if it made the request
        # But if client-b attempts to query Client A's request -> 404 (isolation prevents cross-client lookup)
        conn = HTTPConnection(host, port)
        conn.request("GET", f"/v1/telemetry/inference?request_id={req_id_a}", headers={"Authorization": "Bearer client-b-token"})
        res = conn.getresponse()
        assert res.status == 404
        conn.close()

        # Client B queries its own request -> 200
        conn = HTTPConnection(host, port)
        conn.request("GET", f"/v1/telemetry/inference?request_id={req_id_b}", headers={"Authorization": "Bearer client-b-token"})
        res = conn.getresponse()
        assert res.status == 200
        data_b = json.loads(res.read().decode())
        rec_b = data_b["requests"][0]
        assert rec_b["request_id"] == req_id_b
        assert rec_b["client_id"] == "client-b"
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_parameter_validation_and_error_handling(tmp_path):
    server, thread, _ = _setup_test_gateway(tmp_path)
    try:
        host, port = server.server_address

        # 1. Invalid limit (0)
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=appliance&limit=0", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 400
        assert "limit" in json.loads(res.read().decode())["error"]["message"].lower()
        conn.close()

        # 2. Invalid limit (> 100)
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=appliance&limit=105", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 400
        conn.close()

        # 3. Invalid limit (non-integer)
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=appliance&limit=abc", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 400
        conn.close()

        # 4. Invalid scope
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=galaxy", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 400
        assert "scope" in json.loads(res.read().decode())["error"]["message"].lower()
        conn.close()

        # 5. Unsupported metric
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=appliance&metric=nonexistent_latency", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 400
        assert "metric" in json.loads(res.read().decode())["error"]["message"].lower()
        conn.close()

        # 6. Unknown worker_id
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=worker&worker_id=worker99", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 404
        conn.close()

        # 7. Non-existent request_id
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?request_id=does-not-exist", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 404
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class NonStreamingTelemetryAdapter:
    supports_streaming = False

    def complete(self, request, timeout, cancel=None, on_stream_start=None, on_stream_chunk=None):
        return {
            "content": "Non-streaming answer",
            "tool_calls": [],
            "provider_finish_reason": "stop",
            "usage": {"prompt_tokens": 15, "completion_tokens": 8, "prompt_tokens_details": {"cached_tokens": 5}},
            "timings": {
                "prompt_ms": 25.5,
                "predicted_ms": 160.0,
                "predicted_n": 8,
                "predicted_per_token_ms": 20.0,
            },
        }


def test_non_streaming_telemetry_provenance_and_filtering(tmp_path):
    clients = ClientRegistry([
        Client("telemetry-client", token_digest("telemetry-token"), frozenset(["workload", "telemetry"])),
    ])
    registry = CapabilityRegistry([worker("worker1")])
    adapter = NonStreamingTelemetryAdapter()
    runtime = OrchestratorRuntime(
        registry,
        {"worker1": adapter},
        EvidenceStore(tmp_path / "evidence.jsonl"),
    )
    server = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, clients=clients))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        chat_body = json.dumps({
            "model": "engineering/worker1",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": False,
        })
        conn = HTTPConnection(host, port)
        conn.request("POST", "/v1/chat/completions", body=chat_body, headers={
            "Authorization": "Bearer telemetry-token",
            "Content-Type": "application/json",
        })
        res = conn.getresponse()
        assert res.status == 200
        req_id = res.getheader("X-Request-ID")
        res.read()
        conn.close()

        # Query all metrics for this request
        conn = HTTPConnection(host, port)
        conn.request("GET", f"/v1/telemetry/inference?request_id={req_id}", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 200
        data = json.loads(res.read().decode())
        rec = data["requests"][0]
        assert rec["stream"] is False
        assert rec["ttft_seconds"] == pytest.approx(0.0255, rel=1e-3)
        assert rec["ttft_provenance"] == "engine_reported_timings"
        assert rec["inter_token_latency_seconds"] == pytest.approx(0.02, rel=1e-3)
        assert rec["itl_provenance"] == "engine_reported_timings"
        assert rec["cached_prompt_tokens"] == 5
        assert rec["finish_reason"] == "stop"
        assert runtime.metrics.inference_prompt_tokens_cached_total.get(
            worker_id="worker1", model="engineering/worker1") == 5
        conn.close()

        # Query with metric filter: metric=ttft_seconds
        conn = HTTPConnection(host, port)
        conn.request("GET", f"/v1/telemetry/inference?request_id={req_id}&metric=ttft_seconds", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 200
        filtered_data = json.loads(res.read().decode())
        filtered_rec = filtered_data["requests"][0]
        assert "ttft_seconds" in filtered_rec
        assert "ttft_provenance" in filtered_rec
        assert "inter_token_latency_seconds" not in filtered_rec
        assert "completion_tokens" not in filtered_rec
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_worker_and_appliance_telemetry(tmp_path):
    server, thread, runtime = _setup_test_gateway(tmp_path)
    try:
        host, port = server.server_address

        # 1. Worker scope telemetry
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=worker&worker_id=worker1", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 200
        worker_data = json.loads(res.read().decode())
        assert worker_data["scope"] == "worker"
        assert len(worker_data["workers"]) == 1
        w_obs = worker_data["workers"][0]
        assert w_obs["worker_id"] == "worker1"
        assert "healthy" in w_obs
        assert "available" in w_obs
        assert "inflight_requests" in w_obs
        assert "latency_distributions" in w_obs
        assert "ttft_seconds" in w_obs["latency_distributions"]
        assert "inter_token_latency_seconds" in w_obs["latency_distributions"]
        assert "queue_wait_seconds" in w_obs["latency_distributions"]
        conn.close()

        # 2. Appliance scope telemetry
        conn = HTTPConnection(host, port)
        conn.request("GET", "/v1/telemetry/inference?scope=appliance", headers={"Authorization": "Bearer telemetry-token"})
        res = conn.getresponse()
        assert res.status == 200
        appliance_data = json.loads(res.read().decode())
        assert appliance_data["scope"] == "appliance"
        app_obs = appliance_data["appliance"]
        assert "admission" in app_obs
        assert "queue_depth_by_pool" in app_obs["admission"]
        assert "workers_summary" in app_obs
        assert app_obs["workers_summary"]["total"] >= 1
        assert "gateway" in app_obs
        assert app_obs["gateway"]["status"] == "healthy"
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)



def test_shared_request_id_is_scoped_to_client():
    buffer = RequestTelemetryBuffer(max_size=2)
    first = _make_record("shared", "alice")
    second = _make_record("shared", "bob")
    buffer.record(first)
    buffer.record(second)
    assert buffer.get_by_id("shared", "alice") is first
    assert buffer.get_by_id("shared", "bob") is second
    assert buffer.get_by_id("shared", "other") is None
    assert buffer.get_by_id("shared") is second
    assert buffer.query() == [second, first]
    assert buffer.count() == 2


def test_update_refreshes_telemetry_eviction_order():
    buffer = RequestTelemetryBuffer(max_size=2)
    buffer.record(_make_record("first", "alice"))
    older = _make_record("second", "bob")
    updated = _make_record("first", "alice", worker_id="new")
    buffer.record(older)
    buffer.record(updated)
    assert buffer.query() == [updated, older]
    newest = _make_record("third", "bob")
    buffer.record(newest)
    assert buffer.query() == [newest, updated]
    assert buffer.get_by_id("second", "bob") is None


@pytest.fixture
def rotated_registry(tmp_path, monkeypatch):
    from orchestrator_runtime.clients import QuotaExceeded

    path = tmp_path / "clients.json"
    state = tmp_path / "client-usage.json"
    monkeypatch.setenv("ORCHESTRATOR_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("ORCHESTRATOR_CLIENTS_FILE", str(path))
    monkeypatch.delenv("ORCHESTRATOR_ROUTES", raising=False)
    monkeypatch.delenv("ORCHESTRATOR_POOL_QUALITY_WEIGHTS", raising=False)
    config = {"client_id": "alice", "scopes": ["workload"], "quota": {"requests_per_minute": 1}}
    path.write_text(json.dumps({"clients": [dict(config, token_sha256=token_digest("old"))]}))
    runtime = OrchestratorRuntime(CapabilityRegistry([worker("w")]), {"w": InMemoryAdapter("ok")},
                                  EvidenceStore(tmp_path / "events.jsonl"))
    runtime.clients = registry = ClientRegistry.from_file(path, state_path=state)
    registry.flush_interval_seconds = 3600
    client = registry.authenticate("Bearer old")
    registry.admit(client)
    registry.charge_tokens(client, 11, sync=True)
    registry.charge_tokens(client, 12)
    assert ClientRegistry.from_file(path, state_path=state).usage("alice")["tokens_today"] == 11
    path.write_text(json.dumps({"clients": [dict(config, token_sha256="short")]}))
    with pytest.raises(ValueError, match="token_sha256"):
        runtime.reload_config()
    assert registry.authenticate("Bearer old") == client
    assert registry.usage("alice")["tokens_today"] == 23
    with pytest.raises(QuotaExceeded, match="rate"):
        registry.admit(client)
    path.write_text(json.dumps({"clients": [dict(config, token_sha256=token_digest("new"))]}))
    runtime.reload_config()
    return runtime.clients, registry, path, state


def test_reload_preserves_pending_tokens(rotated_registry):
    active, _, path, state = rotated_registry
    assert active.usage("alice")["tokens_today"] == 23
    active.save_state()
    assert ClientRegistry.from_file(path, state_path=state).usage("alice")["tokens_today"] == 23


def test_reload_keeps_exhausted_rate_limit(rotated_registry):
    from orchestrator_runtime.clients import QuotaExceeded

    active, _, _, _ = rotated_registry
    current = active.authenticate("Bearer new")
    assert current.client_id == "alice"
    with pytest.raises(QuotaExceeded, match="rate"):
        active.admit(current)


def test_reload_rotates_credentials_in_place(rotated_registry):
    active, original, _, _ = rotated_registry
    assert active is original
    assert original.authenticate("Bearer old") is None
    assert original.authenticate("Bearer new").client_id == "alice"


@pytest.mark.parametrize("invalid", ["digest", "registry", "identity", "quota"])
def test_invalid_clients_leave_cached_and_uncached_route_unchanged(tmp_path, monkeypatch, invalid):
    from dataclasses import replace
    from orchestrator_runtime.routing import RouteRule, Router

    path = tmp_path / "clients.json"
    digest = token_digest("fixture")
    entry = '{"client_id":"alice","token_sha256":"' + digest + '"}'
    if invalid == "digest":
        entry = entry.replace(digest, "short")
    elif invalid == "identity":
        entry = '{"client_id":"other",' + entry[1:]
    elif invalid == "quota":
        entry = '{"quota":{"requests_per_minute":1,"requests_per_minute":2},' + entry[1:]
    prefix = '{"clients":[],' if invalid == "registry" else "{"
    path.write_text(prefix + '"clients":[' + entry + "]}")
    monkeypatch.setenv("ORCHESTRATOR_CLIENTS_FILE", str(path))
    monkeypatch.setenv("ORCHESTRATOR_ROUTES", json.dumps([{"id": "next", "pool": "deep"}]))
    monkeypatch.setenv("ORCHESTRATOR_MODEL_ALIASES", "{}")
    monkeypatch.delenv("ORCHESTRATOR_POOL_QUALITY_WEIGHTS", raising=False)
    runtime = OrchestratorRuntime(
        CapabilityRegistry([worker("w1"), replace(worker("w2"), pool="deep")]),
        {"w1": InMemoryAdapter("first"), "w2": InMemoryAdapter("second")},
        EvidenceStore(tmp_path / "events.jsonl"), router=Router([RouteRule("original", "lead")]))
    body = {"messages": [{"role": "user", "content": "hello"}], "temperature": 0}
    assert runtime.complete(body)["headers"]["X-AIHost-Cache"] == "MISS"
    original_clients = runtime.clients = ClientRegistry([Client("old", token_digest("old"), frozenset({"workload"}))])
    with pytest.raises(ValueError, match="token_sha256" if invalid == "digest" else "duplicate"):
        runtime.reload_config()
    assert original_clients.authenticate("Bearer old").client_id == "old"
    assert runtime.clients is original_clients
    cached = runtime.complete(body)
    bypass = runtime.complete(dict(body, cache=False))
    assert cached["headers"]["X-AIHost-Cache"] == "HIT"
    assert bypass["headers"]["X-AIHost-Cache"] == "BYPASS"
    assert cached["response"]["model"] == bypass["response"]["model"] == "engineering/w1"


@pytest.fixture
def telemetry_runtime(tmp_path):
    return OrchestratorRuntime(CapabilityRegistry([worker("worker1"), worker("worker2")]),
                               {wid: StreamingTelemetryAdapter() for wid in ("worker1", "worker2")},
                               EvidenceStore(tmp_path / "observations.jsonl"))


def aggregate_observation(runtime):
    client = Client("observer", token_digest("fixture"), frozenset(["telemetry"]))
    return runtime.telemetry_service.inference_telemetry(client, scope="all")


@pytest.mark.parametrize("state", ["fresh", "stale", "drained"])
def test_telemetry_matches_strict_health(telemetry_runtime, state):
    runtime = telemetry_runtime
    if state == "stale":
        for observation in runtime.health._states.values():
            observation.last_observed_timestamp -= runtime.health.max_freshness_seconds + 1
    elif state == "drained":
        runtime.drain("worker1")
    _, health = runtime.health.check(strict=True)
    data = aggregate_observation(runtime)
    workers = data["workers"]
    summary = data["appliance"]["workers_summary"]
    assert summary["healthy"] == sum(w["healthy"] for w in health["workers"].values())
    assert summary["available"] == health["scheduler"]["available_workers"] == sum(w["available"] for w in workers)
    assert summary["available"] == {"fresh": 2, "stale": 0, "drained": 1}[state]
    for row in workers:
        assert row["healthy"] == health["workers"][row["worker_id"]]["healthy"]
        assert row["available"] == (row["healthy"] and not (state == "drained" and row["worker_id"] == "worker1"))


def test_admission_total_uses_displayed_queue_depths(telemetry_runtime):
    telemetry_runtime.metrics.scheduler_queue_depth.set(1, pool="lead")
    admission = aggregate_observation(telemetry_runtime)["appliance"]["admission"]
    assert admission["queued_work"] == sum(admission["queue_depth_by_pool"].values()) == 1


@pytest.mark.parametrize("age,stale", [(-0.001, True), (0, False), (15, False), (15.001, True), (20, True)])
def test_engine_freshness_matches_health(telemetry_runtime, monkeypatch, age, stale):
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    telemetry_runtime.health._engine_stats["worker1"] = {"observed_at": now - age, "kv_cache_usage": 0.5}
    _, health = telemetry_runtime.health.check(strict=True)
    row = next(w for w in aggregate_observation(telemetry_runtime)["workers"] if w["worker_id"] == "worker1")
    assert (health["workers"]["worker1"]["engine_stats"] is None) == stale
    assert row["freshness"]["stale"] == stale
    assert row["cache"]["kv_cache_usage_ratio"] == (None if stale else 0.5)


def test_shared_request_update_refreshes_only_its_owner():
    buffer = RequestTelemetryBuffer(max_size=2)
    buffer.record(_make_record("shared", "alice"))
    bob = _make_record("shared", "bob")
    buffer.record(bob)
    updated = _make_record("shared", "alice", worker_id="new")
    buffer.record(updated)
    assert buffer.get_by_id("shared") is updated
    assert buffer.get_by_id("shared", "bob") is bob
    buffer.record(_make_record("next", "bob"))
    assert buffer.get_by_id("shared", "bob") is None
    assert buffer.get_by_id("shared", "alice") is updated


def test_queue_totals_with_stale_and_drained_workers(tmp_path):
    from dataclasses import replace

    runtime = OrchestratorRuntime(
        CapabilityRegistry([worker("first"), replace(worker("second"), pool="deep")]),
        {wid: StreamingTelemetryAdapter() for wid in ("first", "second")},
        EvidenceStore(tmp_path / "observations.jsonl"),
    )
    runtime.drain("first")
    runtime.health._states["second"].last_observed_timestamp -= runtime.health.max_freshness_seconds + 1
    depths = {"lead": 2, "deep": 3}
    for pool, depth in depths.items():
        runtime.metrics.scheduler_queue_depth.set(depth, pool=pool)
    appliance = aggregate_observation(runtime)["appliance"]
    assert appliance["workers_summary"] == {"total": 2, "healthy": 1, "available": 0}
    assert appliance["admission"]["queue_depth_by_pool"] == depths
    assert appliance["admission"]["queued_work"] == 5


@pytest.mark.parametrize("field,value", [("client_id", "bob"), ("request_id", "other")])
def test_record_identity_cannot_diverge_from_buffer_key(field, value):
    from dataclasses import FrozenInstanceError

    buffer = RequestTelemetryBuffer()
    entry = _make_record("shared", "alice")
    buffer.record(entry)
    with pytest.raises(FrozenInstanceError):
        setattr(entry, field, value)
    assert buffer.get_by_id("shared", "alice") is entry
    assert buffer.query("alice") == [entry]
    assert buffer.query("bob") == []
    assert buffer.get_by_id("shared") is entry


def test_stopped_worker_withholds_recent_engine_stats(tmp_path):
    runtime = OrchestratorRuntime(CapabilityRegistry([worker("paused", status="stopped")]),
                                  {"paused": StreamingTelemetryAdapter()},
                                  EvidenceStore(tmp_path / "observations.jsonl"))
    runtime.health._engine_stats["paused"] = {"observed_at": time.time(), "kv_cache_usage": 0.5}
    _, health = runtime.health.check(strict=True)
    assert health["workers"]["paused"]["engine_stats"] is None
    data = aggregate_observation(runtime)
    row, = data["workers"]
    assert not row["healthy"] and not row["available"]
    assert row["cache"]["kv_cache_usage_ratio"] is None
    assert row["freshness"]["stale"] and row["freshness"]["observed_at"]
    assert data["appliance"]["workers_summary"] == {"total": 1, "healthy": 0, "available": 0}


def test_admin_reload_preserves_usage_and_rotates_http_access(tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from orchestrator_gateway.asgi import create_asgi_gateway

    path = tmp_path / "clients.json"
    state = tmp_path / "client-usage.json"
    monkeypatch.setenv("ORCHESTRATOR_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("ORCHESTRATOR_CLIENTS_FILE", str(path))
    monkeypatch.delenv("ORCHESTRATOR_ROUTES", raising=False)
    monkeypatch.delenv("ORCHESTRATOR_POOL_QUALITY_WEIGHTS", raising=False)

    def configure(digest: str) -> None:
        path.write_text(json.dumps({"clients": [
            {"client_id": "admin", "scopes": ["admin"], "token_sha256": token_digest("admin")},
            {"client_id": "alice", "scopes": ["workload"], "token_sha256": digest,
             "quota": {"requests_per_minute": 1}},
        ]}))

    configure(token_digest("old"))
    adapter = InMemoryAdapter("ok")
    runtime = OrchestratorRuntime(CapabilityRegistry([worker("w")]), {"w": adapter},
                                  EvidenceStore(tmp_path / "events.jsonl"))
    runtime.clients = registry = ClientRegistry.from_file(path, state_path=state)
    registry.flush_interval_seconds = 3600
    alice = registry.authenticate("Bearer old")
    registry.admit(alice)
    registry.charge_tokens(alice, 11, sync=True)
    registry.charge_tokens(alice, 12)
    admin = {"Authorization": "Bearer admin"}
    old = {"Authorization": "Bearer old"}
    new = {"Authorization": "Bearer new"}
    with TestClient(create_asgi_gateway(runtime, clients=registry)) as http:
        configure("short")
        rejected = http.post("/v1/admin/reload", headers=admin)
        assert rejected.status_code == 400
        assert "token_sha256" in rejected.json()["message"]
        assert http.get("/v1/models", headers=old).status_code == 200
        assert http.get("/v1/models", headers=new).status_code == 401
        configure(token_digest("new"))
        assert http.post("/v1/admin/reload", headers=admin).status_code == 200
        assert http.get("/v1/models", headers=old).status_code == 401
        assert http.get("/v1/models", headers=new).status_code == 200
        response = http.post("/v1/chat/completions", headers=new, json={
            "model": "engineering/w", "messages": [{"role": "user", "content": "hello"}],
        })
        assert response.status_code == 429
        assert adapter.calls == 0
        assert runtime.clients.usage("alice")["tokens_today"] == 23
        runtime.clients.save_state()
        assert ClientRegistry.from_file(path, state_path=state).usage("alice")["tokens_today"] == 23


def test_engine_freshness_before_first_sample(telemetry_runtime):
    _, health = telemetry_runtime.health.check(strict=True)
    rows = aggregate_observation(telemetry_runtime)["workers"]
    assert len(rows) == 2
    for row in rows:
        assert row["healthy"] and row["available"]
        assert health["workers"][row["worker_id"]]["engine_stats"] is None
        assert row["freshness"] == {"observed_at": None, "age_seconds": None, "stale": True}
        assert all(value is None for value in row["cache"].values())
