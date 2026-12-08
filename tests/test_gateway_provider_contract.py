from __future__ import annotations

import json
import threading
from http.client import HTTPConnection

import pytest
from starlette.testclient import TestClient

from orchestrator_gateway import GatewayServer, create_asgi_gateway, create_gateway
from orchestrator_gateway.chat_contract import ChatContractError, execution_status_for, validate_chat_request
from orchestrator_runtime import CapabilityRegistry, EvidenceStore, OrchestratorRuntime
from tests.test_orchestrator_runtime import worker


class CountingAdapter:
    supports_streaming = True

    def __init__(self):
        self.calls = 0
        self.error = None

    def complete(self, request, timeout, *, on_stream_start=None, on_stream_chunk=None, **_kwargs):
        self.calls += 1
        if request.get("stream"):
            on_stream_start()
            on_stream_chunk({"choices": [{"index": 0, "delta": {"content": "partial"}, "finish_reason": None}]})
        if self.error is not None:
            raise self.error
        return {"content": "one", "tool_calls": []}


class GatewayHarness:
    def __init__(self, engine: str, tmp_path, *, capabilities=("navigation",)):
        self.adapter = CountingAdapter()
        runtime = OrchestratorRuntime(CapabilityRegistry([worker("w1", capabilities=capabilities)]), {"w1": self.adapter},
                                      EvidenceStore(tmp_path / f"{engine}.jsonl"))
        if engine == "asgi":
            self.client = TestClient(create_asgi_gateway(runtime, "contract-test"))
        else:
            self.server = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, "contract-test"))
            self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
            self.thread.start()

    def post(self, body: dict):
        if hasattr(self, "client"):
            return self.client.post("/v1/chat/completions", json=body,
                                    headers={"Authorization": "Bearer contract-test"})
        host, port = self.server.server_address
        conn = HTTPConnection(host, port)
        conn.request("POST", "/v1/chat/completions", body=json.dumps(body), headers={
            "Authorization": "Bearer contract-test", "Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read()
        result = (response.status, raw.decode() if response.getheader("Content-Type", "").startswith("text/event-stream")
                  else json.loads(raw))
        conn.close()
        return result

    def close(self):
        if hasattr(self, "server"):
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=2)


@pytest.mark.parametrize("engine", ["asgi", "sync"])
@pytest.mark.parametrize("stream", [False, True])
def test_n_greater_than_one_is_rejected_before_any_provider_dispatch(engine, stream, tmp_path):
    gateway = GatewayHarness(engine, tmp_path)
    try:
        result = gateway.post({"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}],
                               "n": 2, "stream": stream})
        status, body = (result.status_code, result.json()) if engine == "asgi" else result
        assert status == 422
        assert body["error"]["code"] == "unsupported_feature"
        assert body["error"]["execution_status"] == "not_dispatched"
        assert body["error"]["retryable"] is False
        assert gateway.adapter.calls == 0
    finally:
        gateway.close()


@pytest.mark.parametrize("engine", ["asgi", "sync"])
def test_n_one_retains_single_choice_contract(engine, tmp_path):
    gateway = GatewayHarness(engine, tmp_path)
    try:
        result = gateway.post({"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}], "n": 1})
        status, body = (result.status_code, result.json()) if engine == "asgi" else result
        assert status == 200
        assert len(body["choices"]) == 1 and body["choices"][0]["index"] == 0
        assert gateway.adapter.calls == 1
    finally:
        gateway.close()


@pytest.mark.parametrize("engine", ["asgi", "sync"])
def test_stream_usage_false_is_rejected_before_provider_dispatch(engine, tmp_path):
    gateway = GatewayHarness(engine, tmp_path)
    try:
        result = gateway.post({"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}],
                               "stream": True, "stream_options": {"include_usage": False}})
        status, body = (result.status_code, result.json()) if engine == "asgi" else result
        assert status == 422
        assert body["error"]["code"] == "unsupported_feature"
        assert body["error"]["execution_status"] == "not_dispatched"
        assert body["error"]["retryable"] is False
        assert gateway.adapter.calls == 0
    finally:
        gateway.close()


@pytest.mark.parametrize("engine", ["asgi", "sync"])
def test_provider_503_is_reported_as_ambiguous_and_not_retryable(engine, tmp_path):
    from orchestrator_runtime import ProviderError

    gateway = GatewayHarness(engine, tmp_path)
    gateway.adapter.error = ProviderError("provider HTTP 503", status=503, body="busy")
    try:
        result = gateway.post({"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}]})
        status, body = (result.status_code, result.json()) if engine == "asgi" else result
        assert status == 503
        assert body["error"]["execution_status"] == "dispatch_unknown"
        assert body["error"]["retryable"] is False
    finally:
        gateway.close()


@pytest.mark.parametrize("failure_class", ["pool_unavailable", "adapter_unavailable"])
def test_known_pre_dispatch_routing_failures_are_not_dispatched(failure_class):
    assert execution_status_for("blocked", failure_class) == "not_dispatched"


@pytest.mark.parametrize("engine", ["asgi", "sync"])
def test_midstream_provider_failure_is_generation_started_without_done(engine, tmp_path):
    from orchestrator_runtime import ProviderError

    gateway = GatewayHarness(engine, tmp_path)
    gateway.adapter.error = ProviderError("provider stream failed")
    try:
        result = gateway.post({"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}],
                               "stream": True})
        status, body = (result.status_code, result.text) if engine == "asgi" else result
        assert status == 200
        assert '"execution_status":"generation_started"' in body
        assert "event: error" in body
        assert "data: [DONE]" not in body
    finally:
        gateway.close()


@pytest.mark.parametrize("value", [True, False])
def test_gateway_cache_extension_is_a_validated_boolean(value):
    validate_chat_request({"messages": [{"role": "user", "content": "hi"}], "cache": value})


def test_gateway_cache_extension_rejects_non_boolean():
    with pytest.raises(ChatContractError) as error:
        validate_chat_request({"messages": [{"role": "user", "content": "hi"}], "cache": "off"})
    assert error.value.status == 400


@pytest.mark.parametrize("body", [
    {"messages": [{"role": "user", "content": "hi"}],
     "tools": [{"type": "function", "function": {"name": "read", "parameters": {"type": "object"}, "strict": False}}]},
    {"messages": [{"role": "user", "content": "hi"}],
     "response_format": {"type": "json_schema", "json_schema": {
         "name": "result", "schema": {"type": "object"}, "strict": False}}},
])
def test_non_strict_schema_modes_remain_accepted_by_public_validator(body):
    validate_chat_request(body)


@pytest.mark.parametrize("body", [
    {"messages": [{"role": "user", "content": "hi"}], "logprobs": True},
    {"messages": [{"role": "user", "content": [{"type": "input_audio", "input_audio": {"data": "x"}}]}]},
    {"messages": [{"role": "user", "content": [{"type": "video", "url": "x"}]}]},
    {"messages": [{"role": "user", "content": "hi"}], "service_tier": "priority"},
])
def test_unrecognized_semantic_fields_fail_closed(body):
    with pytest.raises(ChatContractError) as error:
        validate_chat_request(body)
    assert error.value.status == 422
    assert error.value.code == "unsupported_feature"


@pytest.mark.parametrize("feature", ["tool", "json", "vision"])
def test_feature_request_does_not_reach_worker_without_capability(feature, tmp_path):
    gateway = GatewayHarness("asgi", tmp_path)
    requests = {
        "tool": {"messages": [{"role": "user", "content": "hi"}],
                 "tools": [{"type": "function", "function": {"name": "read", "parameters": {"type": "object"}}}]},
        "json": {"messages": [{"role": "user", "content": "hi"}],
                 "response_format": {"type": "json_object"}},
        "vision": {"messages": [{"role": "user", "content": [
            {"type": "text", "text": "describe"}, {"type": "image_url", "image_url": "https://example.test/x.png"}]}]},
    }
    try:
        response = gateway.post(requests[feature])
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "capability_unsupported"
        assert gateway.adapter.calls == 0
    finally:
        gateway.close()


def test_parallel_tools_require_parallel_tool_capability(tmp_path):
    gateway = GatewayHarness("asgi", tmp_path, capabilities=("navigation", "tools"))
    try:
        response = gateway.post({"messages": [{"role": "user", "content": "hi"}],
                                 "tools": [{"type": "function", "function": {"name": "read"}}],
                                 "parallel_tool_calls": True})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "capability_unsupported"
        assert gateway.adapter.calls == 0
    finally:
        gateway.close()


@pytest.mark.parametrize("engine", ["asgi", "sync"])
@pytest.mark.parametrize("body", [
    {"messages": [{"role": "user", "content": "hi"}],
     "tools": [{"type": "function", "function": {"name": "read", "parameters": {"type": "object"}, "strict": True}}]},
    {"messages": [{"role": "user", "content": "hi"}],
     "response_format": {"type": "json_schema", "json_schema": {
         "name": "result", "schema": {"type": "object"}, "strict": True}}},
])
def test_strict_schema_requests_are_rejected_before_provider_dispatch(engine, body, tmp_path):
    gateway = GatewayHarness(engine, tmp_path, capabilities=("navigation", "tools", "structured_output"))
    try:
        result = gateway.post(body)
        status, response = (result.status_code, result.json()) if engine == "asgi" else result
        assert status == 422
        assert response["error"]["code"] == "unsupported_feature"
        assert gateway.adapter.calls == 0
    finally:
        gateway.close()


def test_tool_call_history_requires_tool_capability(tmp_path):
    gateway = GatewayHarness("asgi", tmp_path)
    try:
        response = gateway.post({"messages": [{"role": "assistant", "content": None, "tool_calls": [
            {"id": "call-1", "type": "function", "function": {"name": "read", "arguments": "{}"}}]}]})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "capability_unsupported"
        assert gateway.adapter.calls == 0
    finally:
        gateway.close()


@pytest.mark.parametrize("body", [
    {"messages": [{"role": "user", "content": "hi"}], "tool_choice": "auto"},
    {"messages": [{"role": "user", "content": "hi"}], "tool_choice": {"type": "function", "function": {"name": "x", "extra": 1}}},
    {"messages": [{"role": "assistant", "tool_calls": [{"id": "x", "type": "function", "function": {"name": "f", "arguments": "{}", "extra": 1}}]}]},
])
def test_malformed_tool_semantics_fail_before_dispatch(body, tmp_path):
    gateway = GatewayHarness("asgi", tmp_path, capabilities=("navigation", "tools"))
    try:
        response = gateway.post(body)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_request"
        assert gateway.adapter.calls == 0
    finally:
        gateway.close()


def test_reasoning_controls_must_agree():
    from orchestrator_gateway.chat_contract import resolve_reasoning_profile

    assert resolve_reasoning_profile("high", "max", None) == "max"
    with pytest.raises(ChatContractError, match="conflicting reasoning"):
        resolve_reasoning_profile("low", "high", None)
