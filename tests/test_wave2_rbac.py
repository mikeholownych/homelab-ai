"""W2-002: model-default normalization and explicit worker-pinning authorization."""
from __future__ import annotations

from dataclasses import replace
import json
import threading
from http.client import HTTPConnection

import pytest
from starlette.testclient import TestClient

from orchestrator_gateway import GatewayServer, create_asgi_gateway, create_gateway
from orchestrator_runtime import CapabilityRegistry, EvidenceStore, InMemoryAdapter, OrchestratorRuntime, Router
from orchestrator_runtime.clients import Client, ClientRegistry, token_digest
from tests.test_orchestrator_runtime import worker

AUTO_RULES = [
    {"id": "engineering-auto", "match": {"model": ["engineering/auto"]}, "pool": "lead"},
    {"id": "default", "match": {}, "pool": "lead"},
]
TOKENS = {
    "workload": "workload-token-not-a-secret",
    "monitor": "monitoring-token-not-a-secret",
    "admin": "admin-token-not-a-secret",
    "qualification": "qualification-token-not-a-secret",
}


def client(scope: str, allowed_models: frozenset[str] | None = None) -> Client:
    scopes = {
        "workload": frozenset({"workload"}),
        "monitor": frozenset({"workload", "monitoring"}),
        "admin": frozenset({"admin", "workload"}),
        "qualification": frozenset({"qualification"}),
    }[scope]
    return Client(
        client_id=f"{scope}-client",
        token_sha256=token_digest(TOKENS[scope]),
        scopes=scopes,
        allowed_models=allowed_models,
    )


def registry() -> ClientRegistry:
    return ClientRegistry([client(name) for name in TOKENS])


def runtime_with(tmp_path, records=None):
    records = records or [worker("w1")]
    adapters = {record.worker_id: InMemoryAdapter(f"from-{record.worker_id}") for record in records}
    runtime = OrchestratorRuntime(
        CapabilityRegistry(records), adapters, EvidenceStore(tmp_path / "evidence.jsonl"),
        router=Router.from_config(AUTO_RULES, {}),
    )
    return runtime, adapters


def http_gateway(engine: str, runtime: OrchestratorRuntime, tmp_path):
    common = dict(clients=registry(), allow_worker_pinning=True)
    if engine == "asgi":
        return TestClient(create_asgi_gateway(runtime, **common)), None
    server = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, **common))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return None, server


def close_gateway(client_obj, server):
    if server is not None:
        server.shutdown()
        server.server_close()


def post(engine: str, client_obj, server, token: str, body: dict, headers: dict | None = None):
    auth = {"Authorization": f"Bearer {token}", **({"X-AIHost-Worker": headers["worker"]} if headers and "worker" in headers else {})}
    if engine == "asgi":
        return client_obj.post("/v1/chat/completions", json=body, headers=auth)
    host, port = server.server_address
    conn = HTTPConnection(host, port)
    try:
        conn.request("POST", "/v1/chat/completions", body=json.dumps(body), headers={**auth, "Content-Type": "application/json"})
        response = conn.getresponse()
        data = json.loads(response.read())
        return response.status, data, response.getheaders()
    finally:
        conn.close()


@pytest.mark.parametrize("model", [None, "", "   ", "engineering/forbidden"])
def test_restricted_client_cannot_use_omitted_null_or_blank_model(tmp_path, model):
    runtime, adapters = runtime_with(tmp_path)
    restricted = client("workload", frozenset({"engineering/allowed"}))
    request = {"messages": [{"role": "user", "content": "hi"}]}
    if model is not None:
        request["model"] = model
    elif model is None:
        request["model"] = None
    result = runtime.complete(request, client=restricted)
    assert result["status"] == "forbidden"
    assert result["failure_class"] == "model_forbidden"
    assert result["http_status"] == 403
    assert adapters["w1"].calls == 0
    expected_model = "engineering/auto" if model in (None, "", "   ") else model
    assert any(row.get("event") == "authorization_rejected" and row.get("model") == expected_model
               for row in runtime.evidence.records())


def test_restricted_client_allowed_default_model_can_use_omitted_model(tmp_path):
    runtime, adapters = runtime_with(tmp_path)
    allowed = client("workload", frozenset({"engineering/auto"}))
    result = runtime.complete({"messages": [{"role": "user", "content": "hi"}]}, client=allowed)
    assert result["status"] == "ok"
    assert adapters["w1"].calls == 1
    assert result["headers"]["X-AIHost-Routed-Model"] == "engineering/w1"


@pytest.mark.parametrize("engine", ["asgi", "sync"])
def test_http_workload_and_monitoring_clients_cannot_pin_worker(engine, tmp_path):
    runtime, adapters = runtime_with(tmp_path)
    app, server = http_gateway(engine, runtime, tmp_path)
    body = {"model": "engineering/auto", "messages": [{"role": "user", "content": "hi"}]}
    try:
        for scope in ("workload", "monitor"):
            result = post(engine, app, server, TOKENS[scope], body, {"worker": "w1"})
            if engine == "asgi":
                assert result.status_code == 403
                assert result.json()["error"]["code"] == "worker_pin_forbidden"
            else:
                status, payload, _ = result
                assert status == 403 and payload["error"]["code"] == "worker_pin_forbidden"
            assert adapters["w1"].calls == 0
    finally:
        close_gateway(app, server)


@pytest.mark.parametrize("engine", ["asgi", "sync"])
@pytest.mark.parametrize("scope", ["admin", "qualification"])
def test_http_authorized_scope_can_pin_worker(engine, scope, tmp_path):
    runtime, adapters = runtime_with(tmp_path)
    app, server = http_gateway(engine, runtime, tmp_path)
    body = {"model": "engineering/auto", "messages": [{"role": "user", "content": "hi"}]}
    try:
        result = post(engine, app, server, TOKENS[scope], body, {"worker": "w1"})
        if engine == "asgi":
            assert result.status_code == 200
            assert result.headers["X-AIHost-Route"].startswith("rule=pinned;pool=lead;worker=w1")
        else:
            status, _, headers = result
            assert status == 200 and dict(headers)["X-AIHost-Route"].startswith("rule=pinned;pool=lead;worker=w1")
        assert adapters["w1"].calls == 1
    finally:
        close_gateway(app, server)


def test_pinned_worker_model_must_match_client_allowlist(tmp_path):
    allowed = replace(worker("allowed"), public_model_id="engineering/allowed", pool="lead")
    other = replace(worker("other"), public_model_id="engineering/other", pool="lead")
    runtime, adapters = runtime_with(tmp_path, [allowed, other])
    restricted = client("qualification", frozenset({"engineering/allowed"}))
    denied = runtime.complete({"model": "engineering/allowed", "messages": [{"role": "user", "content": "hi"}]},
                              worker_id="other", client=restricted)
    assert denied["status"] == "forbidden" and denied["failure_class"] == "model_forbidden"
    assert adapters["other"].calls == 0
    allowed_result = runtime.complete({"model": "engineering/allowed", "messages": [{"role": "user", "content": "hi"}]},
                                      worker_id="allowed", client=restricted)
    assert allowed_result["status"] == "ok" and adapters["allowed"].calls == 1


def test_pinned_candidate_worker_requires_qualification_scope(tmp_path):
    production = replace(worker("prod"), public_model_id="engineering/prod", pool="lead")
    candidate = replace(worker("cand"), public_model_id="engineering/cand", pool="candidate", role="candidate")
    runtime, adapters = runtime_with(tmp_path, [production, candidate])
    workload = client("workload")
    admin = client("admin")
    qualification = client("qualification")
    body = {"model": "engineering/cand", "messages": [{"role": "user", "content": "hi"}]}
    for denied_client in (workload, admin):
        denied = runtime.complete(body, worker_id="cand", client=denied_client)
        assert denied["status"] == "forbidden"
        assert denied["failure_class"] == "worker_pin_forbidden"
        assert denied["http_status"] == 403
    assert adapters["cand"].calls == 0
    accepted = runtime.complete(body, worker_id="cand", client=qualification)
    assert accepted["status"] == "ok"
    assert accepted["route"]["rule_id"] == "pinned" and accepted["route"]["worker_id"] == "cand"
    assert adapters["cand"].calls == 1


@pytest.mark.parametrize("engine", ["asgi", "sync"])
def test_pinned_open_circuit_breaker_is_rejected(engine, tmp_path):
    runtime, adapters = runtime_with(tmp_path)
    breaker = runtime.circuit_breakers.worker_breaker("w1")
    for _ in range(breaker.failure_threshold):
        breaker.record_failure("fixture")
    assert breaker.state.value == "open"
    app, server = http_gateway(engine, runtime, tmp_path)
    body = {"model": "engineering/auto", "messages": [{"role": "user", "content": "hi"}]}
    try:
        result = post(engine, app, server, TOKENS["admin"], body, {"worker": "w1"})
        if engine == "asgi":
            assert result.status_code == 503
            assert result.json()["error"]["code"] == "worker_unavailable"
        else:
            status, payload, _ = result
            assert status == 503 and payload["error"]["code"] == "worker_unavailable"
        assert adapters["w1"].calls == 0
    finally:
        close_gateway(app, server)
