from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from orchestrator_contract import Authority, Task

from orchestrator_runtime import (
    CapabilityRegistry,
    EvidenceStore,
    GraphScheduler,
    InMemoryAdapter,
    OpenAIProviderAdapter,
    OrchestratorRuntime,
    TaskGraph,
    WorkerRecord,
)


def worker(worker_id: str, *, capabilities=("navigation",), status="measured"):
    return WorkerRecord(
        worker_id=worker_id,
        public_model_id=f"engineering/{worker_id}",
        model_id=f"model/{worker_id}",
        revision="a" * 40,
        artifact_digest="sha256:" + "b" * 64,
        runtime_image_digest="sha256:" + "c" * 64,
        topology="tp1",
        gpu_assignment=(worker_id,),
        capabilities=frozenset(capabilities),
        context_limit=16_384,
        max_concurrency=2,
        resource_envelope={"memory_reserve_gib": 32},
        evidence_ids=(f"evidence-{worker_id}",),
        registry_version=1,
        measured_at="2026-09-25T00:00:00Z",
        valid_until=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        status=status,
    )


def test_qualified_loom_peer_survives_one_day_but_respects_expiry(monkeypatch):
    from dataclasses import replace
    from orchestrator_runtime.engines import GatewayPeerAdapter

    now = datetime.now(timezone.utc)
    record = replace(
        worker("loom", status="qualified"),
        measured_at=(now - timedelta(days=2)).isoformat(),
        valid_until=(now + timedelta(days=7)).isoformat(),
    )
    child = {
        "status": "healthy", "healthy": True, "engine": "hrx_loom",
        "qualification_status": record.status, "valid_until": record.valid_until,
        "model_id": record.model_id, "artifact_digest": record.artifact_digest,
        "capacity": {"ctx_per_slot": 65536, "slots_total": 4},
    }
    peer = GatewayPeerAdapter("https://example.invalid", "", "loom",
                              expected_model_id=record.model_id, expected_artifact_digest=record.artifact_digest)
    monkeypatch.setattr(peer, "_get", lambda path: {
        "ready": True, "status": "healthy", "workers": {"loom": child},
    })
    assert record.eligible(frozenset({"navigation"}), 100, 1)
    assert peer.observe() is not None
    child["valid_until"] = (now - timedelta(hours=1)).isoformat()
    assert not replace(record, valid_until=child["valid_until"]).eligible(frozenset(), 100, 1)
    assert peer.inspect() == (None, "remote_gateway_qualification_expired")


def test_registry_routes_only_current_validated_workers():
    registry = CapabilityRegistry()
    registry.register(worker("stale", status="expired"))
    registry.register(worker("ready"))

    selected = registry.select(frozenset({"navigation"}), context_tokens=100)

    assert selected.worker_id == "ready"
    assert registry.public_models() == ["engineering/ready"]


def test_stopped_worker_is_not_eligible():
    registry = CapabilityRegistry([worker("lent-gpu", status="stopped")])

    assert registry.candidates(frozenset({"navigation"})) == []


def test_graph_blocks_dependents_until_artifact_is_accepted():
    graph = TaskGraph("task-1")
    graph.add("inspect", capabilities={"navigation"})
    graph.add("patch", dependencies={"inspect"}, capabilities={"coding"})

    assert [node.node_id for node in graph.ready()] == ["inspect"]
    graph.start("inspect")
    graph.complete("inspect", artifact_content="proposal", accepted=False)
    assert graph.ready() == []
    graph.accept("inspect")
    assert [node.node_id for node in graph.ready()] == ["patch"]


def test_runtime_records_provenance_and_rejects_unavailable_capability(tmp_path):
    registry = CapabilityRegistry([worker("ready")])
    evidence = EvidenceStore(tmp_path / "evidence.jsonl")
    runtime = OrchestratorRuntime(registry, {"ready": InMemoryAdapter("answer")}, evidence)

    result = runtime.complete(
        {"messages": [{"role": "user", "content": "hello"}]},
        capabilities=frozenset({"vision"}),
    )

    assert result["status"] == "unsupported"
    assert result["failure_class"] == "capability"
    assert evidence.records()[0]["event"] == "routing_rejected"


def test_runtime_returns_openai_shape_for_one_worker(tmp_path):
    registry = CapabilityRegistry([worker("ready")])
    runtime = OrchestratorRuntime(
        registry,
        {"ready": InMemoryAdapter("hello")},
        EvidenceStore(tmp_path / "evidence.jsonl"),
    )

    result = runtime.complete(
        {"model": "engineering/ready", "messages": [{"role": "user", "content": "hi"}]}
    )

    assert result["status"] == "ok"
    choice = result["response"]["choices"][0]
    assert choice["message"]["content"] == "hello"
    assert choice["finish_reason"] == "stop"
    assert result["response"]["model"] == "engineering/ready"


def test_request_span_correlates_request_id_without_recording_prompt(tmp_path):
    class RecordingTracer:
        def __init__(self):
            self.spans = []

        def record_span(self, span):
            self.spans.append(span)

    tracer = RecordingTracer()
    runtime = OrchestratorRuntime(
        CapabilityRegistry([worker("ready")]),
        {"ready": InMemoryAdapter("answer")},
        EvidenceStore(tmp_path / "evidence.jsonl"),
        tracer=tracer,
    )
    runtime.complete({"request_id": "synthetic-correlation-1", "model": "engineering/ready",
                      "messages": [{"role": "user", "content": "private synthetic prompt"}]})

    request_span = next(span for span in tracer.spans if span.name == "request")
    assert request_span.attributes["aihost.request_id"] == "synthetic-correlation-1"
    assert "private synthetic prompt" not in json.dumps(request_span.attributes)


def test_runtime_reports_tool_call_finish_reason(tmp_path):
    class ToolCallAdapter:
        def complete(self, request, timeout):
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "read", "arguments": "{}"},
                    }
                ],
            }

    registry = CapabilityRegistry([worker("ready")])
    runtime = OrchestratorRuntime(
        registry,
        {"ready": ToolCallAdapter()},
        EvidenceStore(tmp_path / "evidence.jsonl"),
    )

    result = runtime.complete(
        {"model": "engineering/ready", "messages": [{"role": "user", "content": "hi"}]}
    )

    choice = result["response"]["choices"][0]
    assert choice["message"]["tool_calls"] == [
        {
            "id": "call-1",
            "type": "function",
            "function": {"name": "read", "arguments": "{}"},
        }
    ]
    assert choice["finish_reason"] == "tool_calls"


@pytest.mark.parametrize("output", [
    {"content": "ok", "tool_calls": [], "provider_finish_reason": "provider_private_reason"},
    {"content": "", "tool_calls": [], "provider_finish_reason": "stop",
     "reasoning_content": "private reasoning"},
    {"content": "", "provider_finish_reason": "tool_calls", "tool_calls": [
        {"id": "call-1", "type": "function", "function": {"name": "act", "arguments": "{bad"}},
    ]},
])
def test_runtime_rejects_unrepresentable_finish_empty_completion_and_malformed_tool_calls(output, tmp_path):
    class Adapter:
        def complete(self, request, timeout):
            return output

    runtime = OrchestratorRuntime(CapabilityRegistry([worker("ready")]),
                                  {"ready": Adapter()}, EvidenceStore(tmp_path / "evidence.jsonl"))
    result = runtime.complete({"model": "engineering/ready", "messages": [{"role": "user", "content": "hi"}]})

    assert result["status"] == "blocked"
    assert result["failure_class"] == "invalid_provider_response"
    assert result["http_status"] == 502
    assert "response" not in result


def test_thinking_stream_forwards_reasoning_before_tool_arguments(monkeypatch):
    import threading
    from unittest.mock import Mock

    first = threading.Event()
    chunks = []
    history = [{"role": "assistant", "content": "previous", "reasoning_content": "old"}]

    def events():
        for delta in [
            {"reasoning_content": "planning", "reasoning": "private"},
            {"tool_calls": [{"index": 0, "id": "a", "function": {"name": "read", "arguments": '{"id":'}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": "1}"}}]},
        ]:
            yield b"data: " + json.dumps({"choices": [{"index": 0, "delta": delta}]}).encode() + b"\n"
            yield b"\n"
            assert first.wait(1)
        yield b"data: [DONE]\n"
        yield b"\n"
        yield b""

    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    response.readline.side_effect = events()
    monkeypatch.setattr("http.client.HTTPConnection", lambda *args, **kwargs: connection)

    def receive(chunk):
        chunks.append(chunk["choices"][0]["delta"])
        first.set()

    result = OpenAIProviderAdapter("http://localhost", "fake").complete(
        {"messages": history, "stream": True, "chat_template_kwargs": {"enable_thinking": True}},
        timeout=3, on_stream_start=lambda: None, on_stream_chunk=receive,
    )
    assert chunks[0] == {"reasoning_content": "planning"}
    assert "".join(c["tool_calls"][0]["function"]["arguments"] for c in chunks[1:]) == '{"id":1}'
    assert result["tool_calls"][0]["function"] == {"name": "read", "arguments": '{"id":1}'}
    assert result["content"] == "" and history[0]["reasoning_content"] == "old"


def test_runtime_does_not_expose_provider_private_reasoning(tmp_path):
    class Adapter:
        def complete(self, request, timeout):
            return {"content": "answer", "reasoning_content": "private internal reasoning", "tool_calls": []}

    runtime = OrchestratorRuntime(CapabilityRegistry([worker("ready")]),
                                  {"ready": Adapter()}, EvidenceStore(tmp_path / "evidence.jsonl"))
    result = runtime.complete({"model": "engineering/ready", "messages": [{"role": "user", "content": "hi"}]})

    message = result["response"]["choices"][0]["message"]
    assert message["content"] == "answer"
    assert "reasoning_content" not in message and "reasoning" not in message


def test_runtime_records_opt_in_response_lineage_without_arguments(tmp_path):
    class ToolCallAdapter:
        def complete(self, request, timeout):
            return {
                "content": "",
                "provider_status": 200,
                "provider_finish_reason": "tool_calls",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "read", "arguments": '{"path":"private"}'},
                    }
                ],
            }

    evidence = EvidenceStore(tmp_path / "evidence.jsonl")
    runtime = OrchestratorRuntime(
        CapabilityRegistry([worker("ready")]),
        {"ready": ToolCallAdapter()},
        evidence,
        diagnostic_lineage=True,
    )

    runtime.complete(
        {
            "request_id": "request-1",
            "model": "engineering/ready",
            "messages": [{"role": "user", "content": "hi"}],
        }
    )

    lineage = next(record for record in evidence.records() if record["event"] == "response_lineage")
    assert lineage == {
        **{key: lineage[key] for key in ("evidence_id", "recorded_at", "previous_hash", "record_hash")},
        "event": "response_lineage",
        "request_id": "request-1",
        "worker_id": "ready",
        "model_id": "model/ready",
        "provider_status": 200,
        "provider_finish_reason": "tool_calls",
        "tool_call_count": 1,
        "tool_calls": [{"id": "call-1", "name": "read"}],
        "normalized_finish_reason": "tool_calls",
    }
    assert "private" not in json.dumps(lineage)


def test_provider_adapter_captures_safe_response_metadata(monkeypatch):
    tool_call = {
        "id": "provider-call-1",
        "type": "function",
        "function": {"name": "read", "arguments": "{}"},
    }

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(
                {
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "tool_calls",
                            "message": {"content": "", "tool_calls": [tool_call]},
                        }
                    ]
                }
            ).encode()

    # The adapter's transport seam (http.client, so the gateway can close the connection to cancel generation).
    monkeypatch.setattr(OpenAIProviderAdapter, "_send", lambda self, *args, **kwargs: (200, Response().read()))

    output = OpenAIProviderAdapter("http://provider", "token").complete(
        {"messages": [{"role": "user", "content": "hi"}]},
        timeout=1,
    )

    assert output == {
        "content": "",
        "tool_calls": [tool_call],
        "provider_status": 200,
        "provider_finish_reason": "tool_calls",
    }


@pytest.mark.parametrize(("enabled", "effort", "expected_effort"), [
    (False, None, "none"), (True, None, "high"), (True, "low", "low"), (True, "medium", "medium"),
])
def test_gateway_peer_provider_translates_reasoning_and_removes_internal_fields(monkeypatch, enabled, effort, expected_effort):
    captured = {}

    def send(self, path, payload, headers, timeout, cancel):
        captured["path"] = path
        captured["body"] = json.loads(payload)
        return 200, json.dumps({"choices": [{"index": 0, "finish_reason": "stop",
                                              "message": {"content": "READY"}}]}).encode()

    monkeypatch.setattr(OpenAIProviderAdapter, "_send", send)
    adapter = OpenAIProviderAdapter("https://peer", "peer-token", "engineering/qwen4-loom", gateway_peer=True)
    adapter.complete({
        "messages": [{"role": "user", "content": "Return READY."}],
        **({"reasoning_effort": effort} if effort else {}),
        "chat_template_kwargs": {"enable_thinking": enabled},
        "thinking_budget_tokens": 512,
        "reasoning_budget_tokens": 512,
        "max_tokens": 64,
        "max_completion_tokens": 64,
    }, timeout=1)

    assert captured["path"] == "/v1/chat/completions"
    assert captured["body"]["reasoning_effort"] == expected_effort
    assert captured["body"]["model"] == "engineering/qwen4-loom"
    assert captured["body"]["max_tokens"] == 64
    assert "max_completion_tokens" not in captured["body"]
    assert not {"chat_template_kwargs", "thinking_budget_tokens", "reasoning_budget_tokens"} & captured["body"].keys()


def test_gateway_peer_preserves_reasoning_separately_from_multiturn_tool_arguments(monkeypatch):
    captured = {}
    tool_arguments = '{"path":"README.md"}'
    reasoning = "I should inspect the requested file before summarizing it."
    messages = [
        {"role": "user", "content": "Read README.md and summarize it."},
        {
            "role": "assistant",
            "reasoning_content": reasoning,
            "content": "",
            "tool_calls": [{
                "id": "call-read-1",
                "type": "function",
                "function": {"name": "read_file", "arguments": tool_arguments},
            }],
        },
        {"role": "tool", "tool_call_id": "call-read-1", "content": "Project overview."},
        {"role": "user", "content": "Give me the summary."},
    ]

    def send(self, path, payload, headers, timeout, cancel):
        captured["path"] = path
        captured["body"] = json.loads(payload)
        return 200, json.dumps({"choices": [{"index": 0, "finish_reason": "stop",
                                              "message": {"content": "The README describes the project."}}]}).encode()

    monkeypatch.setattr(OpenAIProviderAdapter, "_send", send)
    adapter = OpenAIProviderAdapter("https://peer", "peer-token", "engineering/minicpm5", gateway_peer=True)
    adapter.complete({
        "messages": messages,
        "chat_template_kwargs": {"enable_thinking": True},
        "thinking_budget_tokens": 512,
        "reasoning_budget_tokens": 512,
    }, timeout=1)

    forwarded = captured["body"]["messages"]
    assert captured["path"] == "/v1/chat/completions"
    assert forwarded == messages
    forwarded_call = forwarded[1]["tool_calls"][0]["function"]
    assert forwarded[1]["reasoning_content"] == reasoning
    assert forwarded_call["arguments"] == tool_arguments
    assert reasoning not in forwarded_call["arguments"]
    assert captured["body"]["reasoning_effort"] == "high"


def test_scheduler_runs_dependency_gated_graph_in_order():
    graph = TaskGraph("task-2")
    graph.add("inspect", capabilities={"navigation"})
    graph.add("review", dependencies={"inspect"}, capabilities={"navigation"})
    seen = []

    GraphScheduler().run(
        graph,
        {"inspect": lambda: seen.append("inspect"), "review": lambda: seen.append("review")},
    )

    assert seen == ["inspect", "review"]
    assert all(node.state == "accepted" for node in graph.nodes())


def test_gateway_peer_drops_unsupported_chat_template_kwargs(monkeypatch):
    captured = {}

    def send(self, path, payload, headers, timeout, cancel):
        captured["body"] = json.loads(payload)
        return 200, json.dumps({"choices": [{"index": 0, "finish_reason": "stop",
                                              "message": {"content": "READY"}}]}).encode()

    monkeypatch.setattr(OpenAIProviderAdapter, "_send", send)
    adapter = OpenAIProviderAdapter("https://peer", "peer-token", "engineering/qwen4-loom", gateway_peer=True)
    adapter.complete({
        "messages": [{"role": "user", "content": "Return READY."}],
        "chat_template_kwargs": {"enable_thinking": True, "custom_chat_template": "unsupported"},
    }, timeout=1)

    assert captured["body"]["reasoning_effort"] == "high"
    assert "chat_template_kwargs" not in captured["body"]


def test_local_provider_preserves_chat_template_kwargs(monkeypatch):
    captured = {}

    def send(self, path, payload, headers, timeout, cancel):
        captured["body"] = json.loads(payload)
        return 200, json.dumps({"choices": [{"index": 0, "finish_reason": "stop",
                                              "message": {"content": "READY"}}]}).encode()

    monkeypatch.setattr(OpenAIProviderAdapter, "_send", send)
    adapter = OpenAIProviderAdapter("http://worker", "worker-token")
    kwargs = {"custom_chat_template": "local-control"}
    adapter.complete({"messages": [{"role": "user", "content": "Return READY."}],
                      "chat_template_kwargs": kwargs}, timeout=1)

    assert captured["body"]["chat_template_kwargs"] == kwargs


def test_external_validation_and_tool_authority_are_separate(tmp_path):
    registry = CapabilityRegistry([worker("ready")])
    evidence = EvidenceStore(tmp_path / "evidence.jsonl")
    runtime = OrchestratorRuntime(
        registry,
        {"ready": InMemoryAdapter("proposal")},
        evidence,
        validator=lambda response: response["content"] == "accepted",
    )
    result = runtime.complete({"messages": [{"role": "user", "content": "hi"}]})
    assert result["status"] == "blocked"
    assert result["failure_class"] == "external_validation"
    assert runtime.metrics.authority_validations_total.get(outcome="rejected") == 1.0

    task = Task("task-1", "repo", "a" * 40, frozenset(), frozenset({"read"}), 1)
    authority = Authority(task.task_id, task.state_hash, frozenset({"read"}), datetime.now(timezone.utc) + timedelta(minutes=1))
    denied = runtime.execute_tool(task, authority, "read_file", {"path": "README.md"}, lambda name, args: "ok")
    assert denied["status"] == "blocked"
    assert denied["failure_class"] == "authority"
    assert runtime.metrics.authority_rejections_total.get(reason="unauthorized_action") == 1.0


class _CapturingAdapter:
    def __init__(self, error=None):
        self.error = error
        self.seen = []

    def complete(self, request, timeout):
        self.seen.append((dict(request), timeout))
        if self.error:
            raise self.error
        return {"content": "ok", "tool_calls": []}


def _runtime_with(adapter, tmp_path):
    from orchestrator_runtime import ProviderError  # noqa: F401  (exported for callers)

    registry = CapabilityRegistry([worker("w1")])
    return OrchestratorRuntime(registry, {"w1": adapter}, EvidenceStore(tmp_path / "e.jsonl"))


def test_max_tokens_is_clamped_to_remaining_context(tmp_path):
    adapter = _CapturingAdapter()
    runtime = _runtime_with(adapter, tmp_path)
    prompt = "x" * 4 * 10_000  # about 10k tokens by the gateway's estimate; limit is 16384
    result = runtime.complete({"model": "engineering/w1", "max_tokens": 20_000, "messages": [{"role": "user", "content": prompt}]})

    assert result["status"] == "ok"
    sent, timeout = adapter.seen[0]
    # No engine tokenizer here, so the prompt is a conservative over-estimate; the completion gets exactly what is
    # left of the window after it and the safety margin (and never more than the client asked for).
    prompt = int(result["headers"]["X-AIHost-Prompt-Tokens"].lstrip("~"))
    assert result["headers"]["X-AIHost-Prompt-Tokens-Source"] == "estimated_conservative"
    assert prompt >= 10_000
    assert sent["max_tokens"] == 16_384 - prompt - 16 == int(result["headers"]["X-AIHost-Max-Completion"])
    assert timeout == runtime.upstream_timeout >= 600


def test_provider_context_overflow_is_a_client_error_and_keeps_worker_healthy(tmp_path):
    from orchestrator_runtime import ProviderError

    body = json.dumps({"error": {"message": "This model's maximum context length is 16384 tokens. However, you requested 20000 tokens"}})
    adapter = _CapturingAdapter(ProviderError("provider HTTP 400: " + body, status=400, body=body))
    runtime = _runtime_with(adapter, tmp_path)
    result = runtime.complete({"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}]})

    assert result["status"] == "rejected"
    assert result["failure_class"] == "context_length_exceeded"
    assert "maximum context length" in result["message"]
    assert runtime.registry.snapshot()[0]["healthy"] is True


def test_malformed_tool_call_history_is_a_client_error_and_keeps_worker_healthy(tmp_path):
    from orchestrator_runtime import ProviderError

    body = json.dumps({"error": {"code": 500, "message": "Failed to parse tool call arguments as JSON: [json.exception.parse_error.101] parse error at line 1, column 16", "type": "server_error"}})
    adapter = _CapturingAdapter(ProviderError("provider HTTP 500: " + body, status=500, body=body))
    runtime = _runtime_with(adapter, tmp_path)
    result = runtime.complete({"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}]})

    assert result["status"] == "rejected"
    assert result["failure_class"] == "invalid_request"
    assert "Failed to parse tool call arguments" in result["message"]
    assert runtime.registry.snapshot()[0]["healthy"] is True


def test_provider_server_error_still_marks_worker_unhealthy(tmp_path):
    from orchestrator_runtime import ProviderError

    adapter = _CapturingAdapter(ProviderError("provider HTTP 500: boom", status=500, body="boom"))
    runtime = _runtime_with(adapter, tmp_path)
    result = runtime.complete({"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}]})

    assert result["status"] == "blocked"
    assert runtime.registry.snapshot()[0]["healthy"] is False


def test_prompt_larger_than_any_worker_window_is_rejected_as_context_overflow(tmp_path):
    runtime = _runtime_with(_CapturingAdapter(), tmp_path)
    prompt = "x" * 4 * 20_000  # about 20k tokens; the test worker's window is 16384
    result = runtime.complete({"model": "engineering/w1", "messages": [{"role": "user", "content": prompt}]})

    assert result["status"] == "rejected"
    assert result["failure_class"] == "context_length_exceeded"
    assert "context limit is 16384" in result["message"]


def test_provider_usage_is_passed_through_to_the_response(tmp_path):
    class WithUsage:
        def complete(self, request, timeout):
            return {"content": "ok", "tool_calls": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}

    runtime = _runtime_with(WithUsage(), tmp_path)
    result = runtime.complete({"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}]})

    assert result["response"]["usage"] == {"prompt_tokens": 5, "completion_tokens": 2}


def test_conversations_stick_to_one_worker_and_spread_across_workers():
    registry = CapabilityRegistry([worker("a"), worker("b")])
    for w in registry._workers.values():
        object.__setattr__(w, "public_model_id", "engineering/shared")

    picks = {
        c: {
            registry.select(frozenset({"navigation"}), public_model_id="engineering/shared", affinity_key=f"session:{c}").worker_id
            for _ in range(5)
        }
        for c in range(40)
    }
    assert all(len(p) == 1 for p in picks.values())
    assert {next(iter(p)) for p in picks.values()} == {"a", "b"}


def test_affinity_follows_the_conversation_prefix_not_the_latest_turn(tmp_path):
    from orchestrator_runtime.runtime import _affinity_key

    first = {"model": "m", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "task"}]}
    later = {"model": "m", "messages": first["messages"] + [{"role": "assistant", "content": "x"}, {"role": "user", "content": "more"}]}
    other = {"model": "m", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "different task"}]}

    assert _affinity_key(first, None) == _affinity_key(later, None)
    assert _affinity_key(first, None) != _affinity_key(other, None)
    assert _affinity_key(first, "abc") == "session:abc"


@pytest.fixture
def auto_router():
    from pathlib import Path
    import yaml
    from orchestrator_runtime.routing import Router

    inventory = Path(__file__).resolve().parents[1] / "inventory/production/host_vars/ai-5820-01.yml"
    config = yaml.safe_load(inventory.read_text())
    return Router.from_config(config["orchestrator_gateway_routes"], config["orchestrator_gateway_model_aliases"])


@pytest.mark.parametrize("tokens,effort,pools", [
    (16001, "medium", ("loom", "minicpm5", "deep")),
    (32768, "medium", ("loom", "minicpm5", "deep")),
    (32769, "medium", ("loom", "deep")),
    (48000, "high", ("deep", "loom")),
    (32769, "high", ("deep", "loom")),
    (16000, "medium", ("minicpm5", "loom", "deep")),
    (100, "low", ("minicpm5", "loom", "deep")),
    (48001, "high", ("loom", "deep")),
    (51000, "low", ("loom", "deep")),
    (100, "high", ("deep", "loom")),
    (100, "xhigh", ("deep", "loom")),
])
def test_auto_routing(auto_router, tokens, effort, pools):
    decision = auto_router.decide(model="engineering/auto", task_class=None, has_tools=True,
                                  prompt_tokens=tokens, request={"reasoning_effort": effort})
    assert decision.policy.mode == "on" and decision.policy.budget == 4096
    assert tuple(decision.pools) == pools
    if tokens <= 48000:
        assert decision.fallback_on_saturation


@pytest.fixture
def auto_runtime(auto_router, tmp_path):
    return _make_auto_runtime(auto_router, tmp_path)


def _make_auto_runtime(auto_router, tmp_path):
    from dataclasses import replace

    records = [replace(worker(pool, status="qualified", capabilities=("navigation", "reasoning", "tools", "structured_output")),
                       public_model_id="engineering/qwen4-loom" if pool == "loom" else f"engineering/{pool}",
                       pool=pool, reasoning_budget=4096, context_limit=131072 if pool == "loom" else 65536)
               for pool in ("minicpm5", "deep", "loom")]
    runtime = OrchestratorRuntime(CapabilityRegistry(records),
                                  {w.pool: InMemoryAdapter("ok") for w in records},
                                  EvidenceStore(tmp_path / "events.jsonl"), router=auto_router)
    return runtime


def test_auto_dispatch_and_limits(auto_runtime):
    runtime = auto_runtime
    views = {item["id"]: item for item in runtime.alias_view()}
    assert views["engineering/auto"]["context_length"] == 131072
    assert views["engineering/auto"]["max_model_len"] == 131072
    assert views["engineering/qwen4-loom"]["context_length"] == 131072
    assert views["engineering/minicpm5"]["context_length"] == 65536
    assert len(views["engineering/auto"]["serving"]) == 3
    request = {"model": "engineering/auto", "messages": [{"role": "user", "content": "code"}]}
    assert runtime.complete(request, reasoning_profile="max")["route"]["worker_id"] == "deep"
    assert runtime.complete(request, reasoning_profile="low")["route"]["worker_id"] == "deep"
    request["messages"][0]["content"] = "separate low-effort session"
    assert runtime.complete(request, reasoning_profile="low")["route"]["worker_id"] == "minicpm5"
    runtime.admission.drain("minicpm5")
    assert runtime.complete(request, reasoning_profile="low")["route"]["worker_id"] == "loom"
    runtime.admission.undrain("minicpm5")
    request["messages"][0]["content"] = "another session"
    for _ in range(2):
        ticket = runtime.admission.new_ticket("minicpm5", max_wait_seconds=0.1)
        runtime.admission.acquire(ticket, lambda: ["minicpm5"])
    assert runtime.complete(request, reasoning_profile="low")["route"]["worker_id"] == "loom"
    for _ in range(2):
        runtime.admission.release("minicpm5", ok=True)
    from unittest.mock import Mock
    runtime.capacity.engines["loom"] = Mock(count_prompt=Mock(return_value=51000))
    request["messages"][0]["content"] = "abcd " * 51000
    assert runtime.complete(request, reasoning_profile="low")["route"]["worker_id"] == "loom"
    # Compact text can exceed the token threshold even when the character estimate is small.
    runtime.capacity.engines["minicpm5"] = Mock(count_prompt=Mock(return_value=51000))
    request["messages"][0]["content"] = " a" * 51000
    assert runtime.complete(request, reasoning_profile="low")["route"]["worker_id"] == "loom"


def test_auto_spillover_sticks_without_queueing(auto_runtime, monkeypatch):
    runtime = auto_runtime
    req = {"model": "engineering/auto", "messages": [{"role": "user", "content": "code"}],
           "tools": [{"type": "function", "function": {"name": "lookup"}}]}
    assert runtime.complete(req, reasoning_profile="low")["headers"]["X-AIHost-Routed-Model"] == "engineering/minicpm5"
    for _ in range(2):
        runtime.admission.acquire(runtime.admission.new_ticket("minicpm5", max_wait_seconds=.1), lambda: ["minicpm5"])
    original = runtime.admission.new_ticket
    def ticket(pool, **kwargs):
        assert pool != "minicpm5"
        return original(pool, **kwargs)
    monkeypatch.setattr(runtime.admission, "new_ticket", ticket)
    result = runtime.complete(req, reasoning_profile="low")
    assert result["headers"]["X-AIHost-Route-Reason"] == "slot_spillover"
    for _ in range(2):
        runtime.admission.release("minicpm5", ok=True)
    req["messages"].append({"role": "tool", "content": "ok", "tool_call_id": "call1"})
    result = runtime.complete(req, reasoning_profile="low")
    assert result["route"]["pool"] == "loom"
    assert result["headers"]["X-AIHost-Route-Reason"] == "session_sticky"


def test_auto_buffer_and_deep_fallback(auto_runtime):
    req = {"model": "engineering/auto", "messages": [{"role": "user", "content": "code"}],
           "max_completion_tokens": 60000}
    # An oversized reservation alone should neither force a spill nor reject a short turn.
    assert auto_runtime.complete(req)["route"]["pool"] == "minicpm5"
    req["max_completion_tokens"] = 960000
    assert auto_runtime.complete(req)["route"]["pool"] == "minicpm5"
    auto_runtime.admission.drain("deep")
    req["max_completion_tokens"] = 256
    assert auto_runtime.complete(req, reasoning_profile="max")["route"]["pool"] == "loom"


def test_auto_inventory_passes_deployment_schema():
    from pathlib import Path
    import jsonschema
    import yaml

    root = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((root / "inventory/production/host_vars/ai-5820-01.yml").read_text())
    schema = json.loads((root / "schemas/gateway-routes.schema.json").read_text())
    jsonschema.Draft202012Validator(schema).validate({
        "routes": config["orchestrator_gateway_routes"],
        "model_aliases": config["orchestrator_gateway_model_aliases"],
    })


def test_auto_provider_rejection_reports_selected_worker(auto_runtime):
    from orchestrator_runtime import ProviderError

    auto_runtime.adapters["minicpm5"] = _CapturingAdapter(ProviderError("bad input", status=400, body="bad input"))
    result = auto_runtime.complete({"model": "engineering/auto", "messages": [{"role": "user", "content": "code"}]})
    assert result["status"] == "rejected"
    assert result["headers"]["X-AIHost-Routed-Model"] == "engineering/minicpm5"
    assert result["headers"]["X-AIHost-Route-Reason"] == "interactive"


def test_auto_qualified_minicpm_and_reasoning_peer():
    from pathlib import Path
    import yaml
    from orchestrator_runtime.routing import Router

    hosts = Path(__file__).resolve().parents[1] / "inventory/production/host_vars"
    parent = yaml.safe_load((hosts / "ai-5820-01.yml").read_text())
    child = yaml.safe_load((hosts / "ai-ms-s1-max-01.yml").read_text())
    mini = next(w for w in parent["orchestrator_gateway_workers"] if w["pool"] == "minicpm5")
    assert mini["status"] == "qualified" and mini["valid_until"] == "2026-12-31T00:00:00+00:00"
    router = Router.from_config(child["orchestrator_gateway_routes"], child["orchestrator_gateway_model_aliases"])
    policy = router.decide(model="engineering/qwen4-loom", task_class=None, has_tools=False, prompt_tokens=52000).policy
    assert policy.mode == "on" and policy.budget == 4096


def test_auto_rejects_dense_uncounted_prefill(auto_runtime):
    req = {"model": "engineering/auto", "messages": [{"role": "user", "content": "123 " * 52000}]}
    assert auto_runtime.complete(req)["failure_class"] == "context_length_exceeded"
    req["model"] = "engineering/qwen4-loom"
    assert auto_runtime.complete(req)["route"]["pool"] == "loom"


def test_auto_caps_exact_prompt_plus_output(auto_runtime):
    from unittest.mock import Mock
    auto_runtime.capacity.engines["loom"] = Mock(count_prompt=Mock(return_value=130000))
    req = {"model": "engineering/auto", "messages": [{"role": "user", "content": "a " * 80000}],
           "max_tokens": 2048}
    assert auto_runtime.complete(req)["failure_class"] == "context_length_exceeded"


@pytest.mark.parametrize("field", ["max_tokens", "max_completion_tokens"])
@pytest.mark.parametrize("prompt", [45445, 115000, 115001])
def test_auto_clamps_reservation_before_dispatch(auto_runtime, field, prompt):
    from unittest.mock import Mock

    runtime = auto_runtime
    runtime.capacity.engines["loom"] = Mock(count_prompt=Mock(return_value=prompt))
    adapter = runtime.adapters["loom"]
    adapter.complete = Mock(return_value={"content": "ok", "tool_calls": []})
    request = {"model": "engineering/auto", field: 81920,
               "messages": [{"role": "user", "content": " a" * prompt}]}
    result = runtime.complete(request, reasoning_profile="off")
    room = 115000 + 1024 - prompt
    if room < 1024:
        assert result["failure_class"] == "context_length_exceeded"
        assert result["details"]["min_completion"] == 1024
        adapter.complete.assert_not_called()
        return
    assert result["headers"]["X-AIHost-Routed-Model"] == "engineering/qwen4-loom"
    effective = int(result["headers"]["X-AIHost-Max-Completion"])
    assert effective == min(room, 8192)
    forwarded = adapter.complete.call_args.args[0]
    assert forwarded[field] == forwarded["max_tokens"] == effective
    assert request[field] == 81920


def _auto_tool_conversation(repeats):
    # Three six-token source lines per record, plus chat framing and the schema.
    source = "total = price + tax\ncount = start + size\nresult = left + right\n" * repeats
    tool = {"name": "read_file", "description": "Read a source file",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}
    return {"model": "engineering/auto", "max_completion_tokens": 81920,
            "tools": [{"type": "function", "function": tool}],
            "messages": [
                {"role": "user", "content": "Review the generated module."},
                {"role": "assistant", "content": "", "tool_calls": [
                    {"id": "call_1", "type": "function", "function": {
                        "name": "read_file", "arguments": '{"path":"generated.py"}'}}]},
                {"role": "tool", "tool_call_id": "call_1", "content": source},
                {"role": "user", "content": "Reply only OK. Do not call tools."}]}


def test_auto_tool_prefill_estimate_and_admission(auto_runtime):
    request = _auto_tool_conversation(2770)
    result = auto_runtime.complete(request)
    assert result["headers"]["X-AIHost-Routed-Model"] == "engineering/qwen4-loom"
    estimate = int(result["headers"]["X-AIHost-Prompt-Tokens"].removeprefix("~"))
    assert 57500 <= estimate <= 62500
    assert auto_runtime.count_tokens(request)["prompt_tokens"] == estimate
    assert auto_runtime.complete(_auto_tool_conversation(6940))["failure_class"] == "context_length_exceeded"
    assert auto_runtime.adapters["loom"].calls == 1


def test_auto_calibration_against_observed_short_tokens(auto_runtime):
    request = {"model": "engineering/auto", "messages": [{"role": "user", "content": " a" * 45950}]}
    assert 1.15 <= auto_runtime.count_tokens(request)["prompt_tokens"] / 45992 <= 1.25


@pytest.mark.parametrize("effort", [None, "none", "minimal", "low"])
def test_minicpm_dispatch(auto_runtime, effort):
    adapter = auto_runtime.adapters["minicpm5"] = _CapturingAdapter()
    request = {"model": "engineering/auto", "messages": [{"role": "user", "content": "hi"}]}
    if effort:
        request["reasoning_effort"] = effort
    if effort == "minimal":
        request.update(temperature=0, top_p=0.5, top_k=8)
    auto_runtime.complete(request, reasoning_profile="low" if effort == "low" else None)
    sent = adapter.seen[0][0]
    assert sent["chat_template_kwargs"]["enable_thinking"] is (effort == "low")
    if effort != "low":
        assert "thinking_budget_tokens" not in sent
        expected = (0, 0.5, 8) if effort == "minimal" else (0.7, 0.8, 20)
        assert (sent["temperature"], sent["top_p"], sent["top_k"]) == expected


def test_minicpm_dispatch_schema(auto_runtime):
    adapter = auto_runtime.adapters["minicpm5"] = _CapturingAdapter()
    schema = {"type": "object", "required": ["city"]}
    fmt = {"type": "json_schema", "json_schema": {"name": "place", "strict": True, "schema": schema}}
    messages = [{"role": "system", "content": "Extract"}, {"role": "user", "content": "Paris"}]
    auto_runtime.complete({"model": "engineering/auto", "messages": messages, "response_format": fmt})
    sent = adapter.seen[0][0]
    assert sent["response_format"] == {"type": "json_object"}
    assert sent["messages"][0]["role"] == "system"
    assert '"required":["city"]' in sent["messages"][0]["content"]
    assert sent["messages"][0]["content"].startswith("Extract")
    assert messages[0]["content"] == "Extract" and fmt["type"] == "json_schema"


def test_native_schema_and_json_object_pass_through(auto_runtime):
    messages = [{"role": "user", "content": "Paris"}]
    schema = {"type": "json_schema", "json_schema": {"name": "city", "schema": {"type": "object"}}}
    for pool, fmt in (("deep", schema), ("minicpm5", {"type": "json_object"})):
        adapter = auto_runtime.adapters[pool] = _CapturingAdapter()
        auto_runtime.complete({"model": f"engineering/{pool}", "messages": messages, "response_format": fmt})
        sent = adapter.seen[0][0]
        assert sent["response_format"] == fmt
        assert sent["messages"] == messages


class _FailoverAdapter:
    supports_streaming = True

    def __init__(self, error=None, partial=False):
        self.error = error
        self.partial = partial
        self.calls = 0

    def complete(self, request, timeout, **kwargs):
        self.calls += 1
        if request.get("stream"):
            kwargs["on_stream_start"]()
            chunk = kwargs["on_stream_chunk"]
            chunk({"choices": [{"delta": {"role": "assistant"}}]})
            if self.partial or not self.error:
                chunk({"choices": [{"delta": {"reasoning_content" if self.partial else "content": "ok"}}]})
        if self.error:
            raise self.error
        return {"content": "ok", "tool_calls": []}


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("failure", [502, 503, 504, "pool_unavailable", "reset"])
def test_inflight_failover(auto_runtime, stream, failure):
    from orchestrator_runtime import ProviderError
    from unittest.mock import Mock
    warm = failure == "pool_unavailable"
    if warm:
        for pool in auto_runtime.adapters:
            auto_runtime.capacity.engines[pool] = Mock(count_prompt=Mock(return_value=51000))
    first, second = ("loom", "minicpm5") if warm else ("minicpm5", "loom")
    error = ConnectionResetError() if failure == "reset" else ProviderError(
        "unavailable", status=503 if warm else failure, body='{"error":{"code":"pool_unavailable"}}' if warm else "")
    auto_runtime.adapters[first] = _FailoverAdapter(error)
    auto_runtime.adapters[second] = _FailoverAdapter()
    starts, chunks = [], []
    req = {"model": "engineering/auto", "messages": [{"role": "user", "content": "abcd " * (51000 if warm else 1)}],
           "stream": stream}
    result = auto_runtime.complete(req, on_stream_start=starts.append, on_stream_chunk=chunks.append)
    assert result["status"] == "ok" and result["route"]["worker_id"] == second
    assert result["headers"]["X-AIHost-Route-Reason"] == "inflight_failover"
    if stream:
        assert len(starts) == 1 and starts[0]["worker_id"] == second
        assert starts[0]["headers"]["X-AIHost-Route-Reason"] == "inflight_failover"
        assert len(chunks) == 2
    breaker = auto_runtime.circuit_breakers.worker_breaker(first)
    assert breaker.describe()["consecutive_failures"] == (0 if warm else 1)


@pytest.mark.parametrize("partial", [True, False])
def test_inflight_failover_stops_after_reasoning_or_second_attempt(auto_runtime, partial):
    from orchestrator_runtime import ProviderError
    for pool in auto_runtime.adapters:
        auto_runtime.adapters[pool] = _FailoverAdapter(ProviderError("down", status=503), partial=True)
    req = {"model": "engineering/auto", "messages": [{"role": "user", "content": "hi"}]}
    chunks = []
    if partial:
        auto_runtime.complete(dict(req, stream=True), on_stream_start=lambda meta: None, on_stream_chunk=chunks.append)
        assert len(chunks) == 2 and not auto_runtime.adapters["loom"].calls
        return
    assert auto_runtime.complete(req)["status"] == "blocked"
    assert auto_runtime.adapters["loom"].calls == 1 and not auto_runtime.adapters["deep"].calls


def test_loom_warmup_expires(auto_runtime):
    from orchestrator_runtime import ProviderError
    auto_runtime.adapters["loom"] = _FailoverAdapter(ProviderError("pool_unavailable", status=503, body="pool_unavailable"))
    req = {"model": "engineering/qwen4-loom", "messages": [{"role": "user", "content": "hi"}]}
    breaker = auto_runtime.circuit_breakers.worker_breaker("loom")
    for _ in range(5):
        assert auto_runtime.complete(req)["failure_class"] == "warming"
    assert breaker.describe()["consecutive_failures"] == 0
    auto_runtime._warming_since["loom"] -= 61
    auto_runtime.complete(req)
    assert breaker.describe()["consecutive_failures"] == 1


def test_inflight_failover_respects_remote_prompt_size(auto_runtime):
    from unittest.mock import Mock
    from orchestrator_runtime import ProviderError
    auto_runtime.capacity.engines["loom"] = Mock(count_prompt=Mock(return_value=65537))
    auto_runtime.adapters["loom"] = _FailoverAdapter(ProviderError("down", status=503))
    result = auto_runtime.complete({"model": "engineering/auto", "messages": [
        {"role": "user", "content": "abcd " * 14000}]})
    assert result["status"] == "blocked" and auto_runtime.adapters["loom"].calls == 1
    assert not auto_runtime.adapters["minicpm5"].calls and not auto_runtime.adapters["deep"].calls


@pytest.mark.parametrize("text", ["Traceback (most recent call last): KeyError", "review git diff", "panic: crash"])
def test_auto_intent_session(auto_runtime, text):
    req = {"model": "engineering/auto", "messages": [{"role": "system", "content": "Help"},
                                                       {"role": "user", "content": text}]}
    first = auto_runtime.complete(req)["headers"]
    assert first["X-AIHost-Routed-Model"] == "engineering/deep"
    assert first["X-AIHost-Route-Reason"] == "intent_debug_review"
    req["messages"].extend([{"role": "assistant", "content": "ok"}, {"role": "user", "content": "why?"}])
    second = auto_runtime.complete(req)["headers"]
    assert second["X-AIHost-Routed-Model"] == "engineering/deep"
    assert second["X-AIHost-Route-Reason"] == "session_sticky"
    req["messages"][0]["content"] = "Separate thread"
    assert auto_runtime.complete(req)["route"]["pool"] == "minicpm5"


def test_auto_intent_upgrade(auto_runtime):
    from unittest.mock import Mock
    req = {"model": "engineering/auto", "messages": [{"role": "user", "content": "git diff"}]}
    assert auto_runtime.complete(req)["route"]["pool"] == "deep"
    req["messages"].append({"role": "user", "content": "continue"})
    auto_runtime.capacity.engines["deep"] = Mock(count_prompt=Mock(return_value=48001))
    assert auto_runtime.complete(req)["route"]["pool"] == "loom"
    req["messages"].append({"role": "user", "content": "ok?"})
    last = auto_runtime.complete(req)
    assert last["route"]["pool"] == "loom"
    assert last["headers"]["X-AIHost-Route-Reason"] == "session_sticky"


def test_auto_intent_fast(auto_runtime):
    req = {"model": "engineering/auto", "messages": [{"role": "user", "content": "extract city"}],
           "response_format": {"type": "json_object"}}
    assert auto_runtime.complete(req)["route"]["pool"] == "minicpm5"
    req["messages"].append({"role": "tool", "tool_call_id": "t1", "content": "Paris"})
    assert auto_runtime.complete(req)["route"]["pool"] == "minicpm5"
    explicit = {"model": "engineering/auto", "reasoning_effort": "none",
                "messages": [{"role": "user", "content": "Traceback"}]}
    assert auto_runtime.complete(explicit)["route"]["pool"] == "minicpm5"


def test_auto_intent_cache_bounds():
    from orchestrator_runtime.runtime import _SessionTiers
    cache = _SessionTiers()
    for i in range(513):
        cache.record(str(i), "deep", now=1)
    assert cache.get("0", now=2) is None
    cache.record("512", "loom", now=2)
    cache.record("512", "deep", now=3)
    assert cache.get("512", now=1802) == "loom"
    assert cache.get("512", now=1803) is None


@pytest.mark.parametrize("tokens,expected", [(48000, "deep"), (48001, "loom")])
def test_auto_intent_boundary(auto_router, tokens, expected):
    result = auto_router.decide(model="engineering/auto", task_class=None, has_tools=False, prompt_tokens=tokens,
                                request={"messages": [{"role": "user", "content": "Traceback"}]})
    assert result.pool == expected and result.intent == "intent_debug_review"


def test_auto_context_tracks_eligibility(auto_runtime):
    def ceiling():
        view = next(v for v in auto_runtime.alias_view() if v["id"] == "engineering/auto")
        assert view["max_model_len"] == view["context_length"]
        return view["context_length"]

    assert ceiling() == 131072
    auto_runtime.registry.update_health("loom", False)
    assert ceiling() == 65536
    auto_runtime.registry.update_health("loom", True)
    assert ceiling() == 131072
    auto_runtime.admission.drain("loom")
    assert ceiling() == 65536


def test_slot_pinning_only_on_local_minicpm5(auto_runtime):
    from dataclasses import replace

    registry = auto_runtime.registry
    registry.register(replace(registry.record("minicpm5"), engine="llama.cpp"))
    prefix = [{"role": "system", "content": "help"}, {"role": "user", "content": "start"}]
    for pool, model in (("minicpm5", "minicpm5"), ("deep", "deep"), ("loom", "qwen4-loom")):
        adapter = auto_runtime.adapters[pool] = _CapturingAdapter()
        for suffix in ([], [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "next"}]):
            auto_runtime.complete({"model": f"engineering/{model}", "messages": prefix + suffix})
        first, second = [entry[0] for entry in adapter.seen]
        if pool == "minicpm5":
            assert first["id_slot"] == second["id_slot"] in (0, 1)
            assert first["cache_prompt"] is True
        else:
            assert "id_slot" not in first and "cache_prompt" not in first


def test_exact_llama_lru_and_timeout(auto_runtime, monkeypatch):
    import asyncio
    import httpx
    from orchestrator_runtime.engines import LlamaCppAdapter
    from orchestrator_runtime.runtime import _conservative_prompt_estimate

    paths = []

    async def post(self, url, **kwargs):
        paths.append(url.split("/")[-1])
        if url.endswith("/apply-template"):
            data = {"prompt": str(kwargs["json"]["messages"])}
        elif "slow" in kwargs["json"]["content"]:
            await asyncio.sleep(0.4)
            raise AssertionError("deadline missing")
        else:
            data = {"tokens": [1, 2, 3]}
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    engine = LlamaCppAdapter("http://127.0.0.1:8002")
    auto_runtime.capacity.engines["minicpm5"] = engine
    request = {"model": "engineering/minicpm5", "messages": [{"role": "user", "content": "foo()"}]}
    assert asyncio.run(engine.count_prompt_async(request)) == 3
    assert auto_runtime.count_tokens(request)["prompt_tokens"] == 3
    assert paths == ["apply-template", "tokenize"]
    request["messages"][0]["content"] = "slow"
    result = auto_runtime.count_tokens(request)
    assert result["source"] == "estimated_conservative"
    assert result["prompt_tokens"] == _conservative_prompt_estimate(request)


@pytest.mark.parametrize("stream", [True, False])
def test_final_tool_arguments_repaired(auto_runtime, stream):
    import json

    class Broken:
        supports_streaming = True

        def complete(self, request, timeout, **kwargs):
            fn = {"name": "read", "arguments": '{"x":[1,],}'}
            call = {"id": "call_1", "type": "function", "function": fn}
            if stream:
                kwargs["on_stream_start"]()
                for part in ('{"x":', '[1,],}'):
                    delta = dict(call, index=0, function={"arguments": part})
                    kwargs["on_stream_chunk"]({"choices": [{"delta": {"tool_calls": [delta]}}]})
            return {"content": "", "tool_calls": [call], "provider_finish_reason": "tool_calls"}

    auto_runtime.adapters["minicpm5"] = Broken()
    chunks = []
    request = {"model": "engineering/minicpm5", "messages": [{"role": "user", "content": "read"}], "stream": stream}
    result = auto_runtime.complete(request, on_stream_start=lambda meta: None, on_stream_chunk=chunks.append)
    call = result["response"]["choices"][0]["message"]["tool_calls"][0]
    assert json.loads(call["function"]["arguments"]) == {"x": [1]}
    if stream:
        args = "".join(c["function"].get("arguments", "") for chunk in chunks
                       for c in chunk["choices"][0]["delta"].get("tool_calls", []))
        assert json.loads(args) == {"x": [1]}


def test_auto_uses_llama_count_before_routing(auto_runtime):
    from unittest.mock import Mock
    from orchestrator_runtime.engines import LlamaCppAdapter

    engine = LlamaCppAdapter("http://unused")
    engine.count_prompt = Mock(return_value=3)
    auto_runtime.capacity.engines["minicpm5"] = engine
    request = {"model": "engineering/auto", "messages": [{"role": "user", "content": "123456" * 10000}]}
    assert auto_runtime.complete(request)["route"]["worker_id"] == "minicpm5"
    engine.count_prompt.assert_called_once()
    assert engine.count_prompt.call_args.args[0]["chat_template_kwargs"]["enable_thinking"] is False


def test_stream_cancellation_interrupts_blocked_headers(monkeypatch):
    import http.client
    from unittest.mock import Mock
    from orchestrator_runtime.runtime import OpenAIProviderAdapter, RequestCancelled, StreamCancellation

    connection = Mock()
    cancel = StreamCancellation()

    def blocked():
        cancel.set()
        connection.sock.shutdown.assert_called_once_with(2)
        raise http.client.RemoteDisconnected()

    connection.getresponse.side_effect = blocked
    monkeypatch.setattr(http.client, "HTTPConnection", lambda *a, **kw: connection)
    adapter = OpenAIProviderAdapter("http://unused", "")
    with pytest.raises(RequestCancelled):
        adapter._complete_stream({}, 1, cancel, lambda: None, lambda chunk: None)
    connection.close.assert_called_once()


def test_dispatch_telemetry(auto_runtime):
    from unittest.mock import Mock
    auto_runtime.adapters["minicpm5"] = Mock(complete=Mock(return_value={
        "content": "ok", "tool_calls": [], "timings": {"prompt_ms": 125}}))
    result = auto_runtime.complete({"model": "engineering/auto", "max_tokens": 99999,
                                    "messages": [{"role": "user", "content": "hi"}]})
    text = auto_runtime.metrics.render_prometheus_text()
    reason = result["headers"]["X-AIHost-Route-Reason"]
    assert f'aihost_auto_route_selections_total{{model="engineering/minicpm5",reason="{reason}"}} 1' in text
    assert 'aihost_ttft_seconds_sum{model="engineering/minicpm5"} 0.125' in text
    assert 'aihost_max_tokens_clamped_total 1' in text


@pytest.mark.parametrize("role,task,header,want", [
    ("tool", None, None, "batch"), ("user", "subagent", None, "batch"),
    ("tool", None, "interactive", "interactive"), ("user", None, None, "interactive")])
def test_turn_priority(auto_runtime, role, task, header, want):
    from unittest.mock import Mock
    admission = auto_runtime.admission
    admission.new_ticket = Mock(wraps=admission.new_ticket)
    auto_runtime.complete({"model": "engineering/auto", "messages": [{"role": role, "content": "ok"}]},
                          priority=header, task_class=task)
    assert admission.new_ticket.call_args.kwargs["priority"] == want


def test_recovered_upstream_trace(auto_runtime, monkeypatch, tmp_path):
    import json
    from orchestrator_runtime import ProviderError, failures

    monkeypatch.setattr(failures, "DIRECTORY", tmp_path)
    auto_runtime.adapters["minicpm5"] = _FailoverAdapter(ProviderError("private", status=503))
    token = failures.current.set(failures.FailureContext("v1_chat_completions"))
    try:
        result = auto_runtime.complete({"model": "engineering/auto",
                                        "messages": [{"role": "user", "content": "private"}]})
    finally:
        failures.current.reset(token)
    assert result["status"] == "ok"
    trace, = tmp_path.glob("failure-*.json")
    assert "private" not in trace.read_text()
    data = json.loads(trace.read_text())
    assert data["status_code"] == 503 and data["estimated_tokens"] > 0
    assert data["routed_model"] == "engineering/minicpm5"


@pytest.mark.parametrize("header,size,expected", [("TRUE", 2000, True), (None, 26000, True), (None, 2000, False)])
def test_compress_stale_tools(auto_runtime, header, size, expected):
    from unittest.mock import Mock
    from copy import deepcopy
    calls = []
    def complete(request, timeout, **kwargs):
        calls.append((request, timeout))
        return {"content": '{"0":"found 3 files"}', "tool_calls": [], "finish_reason": "stop"}

    for worker in auto_runtime.adapters:
        auto_runtime.adapters[worker] = Mock(complete=complete)
    messages = [{"role": "user", "content": "check files"},
                {"role": "tool", "tool_call_id": "a", "content": "1" * size},
                {"role": "tool", "tool_call_id": "b", "content": "recent A"},
                {"role": "tool", "tool_call_id": "c", "content": "recent B"}]
    original = deepcopy(messages)
    result = auto_runtime.complete({"model": "engineering/auto", "messages": messages},
                                   cache_headers={"x-aihost-compress-tool-outputs": header} if header else {})
    assert result["status"] == "ok"
    assert messages == original and len(calls) == 1 + int(expected)
    final = calls[-1][0]["messages"]
    assert final[-2:] == original[-2:] and final[1]["tool_call_id"] == "a"
    if expected:
        helper, timeout = calls[0]
        assert timeout <= 5 and helper["max_tokens"] <= 512
        assert helper["chat_template_kwargs"]["enable_thinking"] is False
        assert "recent A" not in str(helper)
        assert "found 3 files" in final[1]["content"] and len(final[1]["content"]) < size
    else:
        assert final == original


@pytest.mark.parametrize("profile", [None, "max"])
def test_compression_fallback(auto_runtime, profile):
    from orchestrator_runtime import ProviderError
    from unittest.mock import Mock
    from copy import deepcopy
    from functools import partial

    calls = []

    def complete(worker, request, timeout, **kwargs):
        calls.append((worker, deepcopy(request["messages"])))
        if len(calls) == 1:
            raise ProviderError("down", status=400)
        return {"content": "ok", "tool_calls": []}

    for worker in auto_runtime.adapters:
        auto_runtime.adapters[worker] = Mock(complete=partial(complete, worker))
    messages = [{"role": "tool", "content": "abc" * 500} for _ in range(3)]
    original = deepcopy(messages)
    result = auto_runtime.complete(
        {"model": "engineering/auto", "messages": messages},
        reasoning_profile=profile,
        cache_headers={"X-AIHost-Compress-Tool-Outputs": "true"},
    )
    assert result["status"] == "ok"
    helper, parent = calls
    assert helper[0] == "minicpm5" and helper[1][0]["role"] == "system"
    assert parent == (result["route"]["worker_id"], original)
    assert messages == original
    if profile == "max":
        assert parent[0] == "deep"


def test_helper_pool_rejection_releases_slot(auto_runtime):
    from orchestrator_runtime.clients import Client, QuotaExceeded
    from unittest.mock import Mock
    client = Client("bounded", "", frozenset({"workload"}), pool_quotas={"minicpm5": {}})
    auto_runtime.registry_clients_admit = Mock(side_effect=[None, QuotaExceeded("limited", 1)])
    result = auto_runtime.complete({"model": "engineering/fast", "messages": [{"role": "user", "content": "hi"}]},
                                   client=client, reasoning_profile="off")
    assert result["status"] == "limited"
    assert auto_runtime.admission.inflight("minicpm5") == 0
    assert auto_runtime.inflight_count() == 0


def test_native_minicpm_schema(auto_runtime):
    from dataclasses import replace
    from orchestrator_runtime.reasoning import RoutePolicy
    target = replace(worker("b0-live-minicpm5-gpu0"), pool="minicpm5", engine="llama.cpp")
    fmt = {"type": "json_schema", "json_schema": {"name": "place", "strict": True, "schema": {"type": "object"}}}
    messages = [{"role": "user", "content": "Paris"}]
    request = {"messages": messages, "response_format": fmt}
    sent = auto_runtime._prepare_prompt(request, target, RoutePolicy(), None).request
    assert sent["response_format"] == fmt and sent["messages"] == messages


@pytest.mark.parametrize("locked", [False, True], ids=["unlocked", "writer-held"])
def test_explicit_session_tiers_across_gateways(monkeypatch, tmp_path, auto_router, locked):
    import sqlite3
    from contextlib import closing

    path = tmp_path / "tiers.db"
    monkeypatch.setenv("AIHOST_GATEWAY_STATE_DB", str(path))
    first = _make_auto_runtime(auto_router, tmp_path)
    request = {"model": "engineering/auto", "messages": [{"role": "user", "content": "code"}]}
    assert first.complete(request, affinity="a", reasoning_profile="max")["route"]["pool"] == "deep"
    second = _make_auto_runtime(auto_router, tmp_path)
    with closing(sqlite3.connect(path)) as writer:
        if locked:
            writer.execute("BEGIN IMMEDIATE")
        independent = second.complete(request, affinity="b", reasoning_profile="low")
        assert independent["status"] == "ok"
        assert independent["route"]["pool"] == "minicpm5"
        request["messages"][0]["content"] = "follow up"
        sticky = second.complete(request, affinity="a", reasoning_profile="low")
        assert sticky["status"] == "ok"
        assert sticky["route"]["pool"] == "deep"
        assert sticky["headers"]["X-AIHost-Route-Reason"] == "session_sticky"


def test_auto_tier_write_failure_preserves_answer(auto_runtime, monkeypatch):
    import sqlite3

    cache = auto_runtime._sessions.cache
    access = cache.access
    writes = []

    def fail_write(key, now, value=None, ranks=None):
        if value is not None:
            writes.append(value)
            raise sqlite3.OperationalError("tier write failed")
        return access(key, now, ranks=ranks)

    monkeypatch.setattr(cache, "access", fail_write)
    request = {"model": "engineering/auto", "messages": [{"role": "user", "content": "hello"}]}
    result = auto_runtime.complete(request, affinity="a", reasoning_profile="low")
    assert writes == ["minicpm5"]
    assert auto_runtime.adapters["minicpm5"].calls == 1
    assert result["status"] == "ok"
    assert result["response"]["choices"][0]["message"]["content"] == "ok"


def test_auto_unavailable_tier_storage(auto_runtime):
    auto_runtime._sessions.cache.db.close()
    request = {"model": "engineering/auto", "messages": [{"role": "user", "content": "hello"}]}
    result = auto_runtime.complete(request, affinity="a", reasoning_profile="low")
    assert result["status"] == "ok"
    assert result["route"]["pool"] == "minicpm5"


@pytest.mark.parametrize("phase", ["prepare", "read", "decode", "close", "stream_close", "chunk", "done"])
@pytest.mark.parametrize("cancelled", [False, True])
def test_provider_completion_budget(monkeypatch, phase, cancelled):
    import threading
    from types import SimpleNamespace
    from unittest.mock import Mock
    from orchestrator_runtime import stream_adapter

    clock = [0.0]
    cancel = threading.Event()
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(stream_adapter.http.client, "HTTPConnection", lambda *args, **kwargs: connection)

    def expire():
        if cancelled:
            cancel.set()
        else:
            clock[0] = .040

    def headers():
        if phase == "prepare":
            expire()
        return {}

    def read():
        if phase == "read":
            expire()
        return b'{"choices":[{"index":0,"message":{"content":"late"}}]}'

    def lines():
        if phase in ("chunk", "done"):
            expire()
        if phase == "chunk":
            yield b'data: {"choices":[{"index":0,"delta":{"content":"late"}}]}'
            yield b"\n"
        yield b"data: [DONE]"
        yield b"\n"
        yield b""

    response.read.side_effect = read
    response.readline.side_effect = lines()
    if phase in ("close", "stream_close"):
        connection.close.side_effect = expire
    if phase == "decode":
        def decode(data, **kwargs):
            expire()
            return json.loads(data, **kwargs)
        monkeypatch.setattr(stream_adapter, "json", SimpleNamespace(loads=decode, dumps=json.dumps))

    chunks = []
    streaming = phase in ("chunk", "done", "stream_close")
    adapter = OpenAIProviderAdapter("http://unused", "")
    with pytest.raises(stream_adapter.RequestCancelled if cancelled else TimeoutError):
        adapter.complete({"stream": streaming}, .015, cancel, lambda: None, chunks.append,
                         trace_context=SimpleNamespace(to_headers=headers))
    assert not chunks
    if phase == "prepare":
        connection.request.assert_not_called()
    else:
        connection.close.assert_called_once()


def _stream_tools(runtime, finish, calls, *, interrupt=False, callback=None):
    class Provider:
        supports_streaming = True

        def complete(self, request, timeout, **kwargs):
            kwargs["on_stream_start"]()
            kwargs["on_stream_chunk"]({"choices": [{"delta": {"tool_calls": [{"index": 0}]}}]})
            if interrupt:
                raise ConnectionResetError()
            return {"content": "", "provider_finish_reason": finish, "tool_calls": calls}

    runtime.adapters["minicpm5"] = Provider()
    runtime.adapters["loom"] = _FailoverAdapter()
    chunks = []
    result = runtime.complete({"model": "engineering/auto", "stream": True,
                               "messages": [{"role": "user", "content": "read"}]},
                              on_stream_start=lambda meta: None, on_stream_chunk=callback or chunks.append)
    assert not runtime.adapters["loom"].calls
    assert not any(chunk["choices"][0]["delta"].get("tool_calls") for chunk in chunks)
    return result


def _provider_call(arguments="{}"):
    return {"id": "one", "type": "function", "function": {"name": "read", "arguments": arguments}}


@pytest.mark.parametrize("finish", ["stop", "tool_calls", "content_filter", "length", None, []])
def test_malformed_calls_never_published(auto_runtime, finish):
    result = _stream_tools(auto_runtime, finish, [_provider_call("{bad")])
    assert result["failure_class"] == "invalid_provider_response" and result["http_status"] == 502


@pytest.mark.parametrize("depth", [128, 129])
def test_provider_argument_nesting_limit(auto_runtime, depth):
    value = json.dumps('quoted " [ { ] } ' * 150 + chr(92))
    arguments = '{"x":' + "[" * (depth - 1) + value + "]" * (depth - 1) + "}"
    chunks = []
    result = _stream_tools(auto_runtime, "tool_calls", [_provider_call(arguments)], callback=chunks.append)
    assert auto_runtime.admission.inflight("minicpm5") == 0
    if depth == 128:
        assert result["status"] == "ok"
        assert chunks
    else:
        assert result["status"] == "blocked"
        assert result["http_status"] == 502
        assert not chunks


@pytest.mark.parametrize("calls", [
    [{"function": {"arguments": "{}"}}], [dict(_provider_call(), id="")],
    [dict(_provider_call(), id=" ")], [dict(_provider_call(), type=None)],
    [dict(_provider_call(), function={"arguments": "{}"})],
    [dict(_provider_call(), function={"arguments": "{}", "name": " "})],
    [_provider_call(), _provider_call()], [_provider_call("[]")], [_provider_call('{"x":NaN}')],
    [_provider_call('{"nested":{"x":1,"x":2}}')], [_provider_call('{"x":1e999}')],
    [_provider_call('{"x":' + "1" * 5000 + "}")],
    [_provider_call('{"x":' + "[" * 10000 + "]" * 10000 + "}")],
])
def test_unusable_call_identity_or_arguments(auto_runtime, calls):
    chunks = []
    result = _stream_tools(auto_runtime, "tool_calls", calls, callback=chunks.append)
    assert auto_runtime.admission.inflight("minicpm5") == 0
    assert result["status"] == "blocked"
    assert result["http_status"] == 502
    assert not chunks


@pytest.mark.parametrize("finish", ["content_filter", "length"])
def test_incomplete_tool_generation(auto_runtime, finish):
    chunks = []
    result = _stream_tools(auto_runtime, finish, [_provider_call()], callback=chunks.append)
    choice = result["response"]["choices"][0]
    assert choice["finish_reason"] == finish and not choice["message"]["tool_calls"]
    assert result["headers"]["X-AIHost-Termination"] == ("output_limit" if finish == "length" else finish)
    assert not chunks


def test_tool_fragment_prevents_failover(auto_runtime):
    assert _stream_tools(auto_runtime, None, [], interrupt=True)["status"] == "blocked"


def test_authority_rejection_prevents_tool_delivery(auto_runtime):
    auto_runtime.validator = lambda output: False
    assert _stream_tools(auto_runtime, "tool_calls", [_provider_call()])["failure_class"] == "external_validation"


def test_tool_delivery_disconnect_is_not_success(auto_runtime):
    def disconnect(chunk):
        raise BrokenPipeError()

    result = _stream_tools(auto_runtime, "tool_calls", [_provider_call()], callback=disconnect)
    assert result["status"] == "cancelled"
    assert not auto_runtime.metrics.inference_completions_total.get(
        worker_id="minicpm5", outcome="completed", failure_class="none")


@pytest.mark.parametrize("value", ["{", '"retired"', "[]", "null", b"\xff"])
def test_auto_repairs_invalid_session_tier(auto_runtime, value):
    request = {"model": "engineering/auto", "messages": [{"role": "user", "content": "code"}]}
    assert auto_runtime.complete(request, affinity="a", reasoning_profile="max")["route"]["pool"] == "deep"
    db = auto_runtime._sessions.cache.db
    with db:
        db.execute("UPDATE cache SET value=CAST(? AS TEXT) WHERE namespace='tiers'", (value,))
    result = auto_runtime.complete(request, affinity="a", reasoning_profile="low")
    assert result["status"] == "ok"
    assert result["route"]["pool"] == "minicpm5"
    assert db.execute("SELECT value FROM cache WHERE namespace='tiers'").fetchall() == [('"minicpm5"',)]


def test_auto_explicit_session_is_client_scoped(auto_runtime):
    from orchestrator_runtime.clients import Client

    first, second = [Client(name, "", frozenset({"workload"})) for name in ("first", "second")]
    request = {"model": "engineering/auto", "messages": [{"role": "user", "content": "code"}]}
    assert auto_runtime.complete(request, client=first, affinity="a", reasoning_profile="max")["route"]["pool"] == "deep"
    other = auto_runtime.complete(request, client=second, affinity="a", reasoning_profile="low")
    assert other["route"]["pool"] == "minicpm5"


@pytest.mark.parametrize("arrival,cancelled", [
    pytest.param(.014, False, id="before"),
    pytest.param(.015, False, id="exact"),
    pytest.param(.040, False, id="late"),
    pytest.param(.014, True, id="cancelled"),
    pytest.param(.015, True, id="cancelled-at-deadline"),
])
def test_nonstream_worker_finishes_during_poll(monkeypatch, arrival: float, cancelled: bool) -> None:
    from threading import Event
    from types import SimpleNamespace
    from unittest.mock import Mock
    from orchestrator_runtime import stream_adapter

    cancel = Event()
    clock = [0.0]
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200

    def read():
        clock[0] = arrival
        if cancelled:
            cancel.set()
        return b"ok"

    polls = []

    def worker(*, target, **kwargs):
        thread = Mock()

        def join(timeout):
            if thread.is_alive.return_value:
                polls.append(timeout)
                target()
                thread.is_alive.return_value = False

        thread.is_alive.return_value = True
        thread.join.side_effect = join
        return thread

    response.read.side_effect = read
    monkeypatch.setattr(stream_adapter, "threading", SimpleNamespace(Thread=worker))
    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(stream_adapter.http.client, "HTTPConnection", Mock(return_value=connection))
    adapter = OpenAIProviderAdapter("http://unused", "")
    if cancelled or arrival >= .015:
        with pytest.raises(stream_adapter.RequestCancelled if cancelled else TimeoutError):
            adapter._send("/v1/chat/completions", b"{}", {}, .015, cancel)
        connection.sock.shutdown.assert_called_once_with(2)
    else:
        assert adapter._send("/v1/chat/completions", b"{}", {}, .015, cancel) == (200, b"ok")
        connection.sock.shutdown.assert_not_called()
    response.read.assert_called_once()
    assert len(polls) == 1 and 0 < polls[0] <= .015
    connection.close.assert_called_once()


@pytest.mark.parametrize("finish", [[], {"reason": "stop"}])
def test_nonscalar_finish_blocks_otherwise_valid_tools(auto_runtime, finish):
    chunks = []
    result = _stream_tools(auto_runtime, finish, [_provider_call()], callback=chunks.append)
    assert result["failure_class"] == "invalid_provider_response"
    assert result["http_status"] == 502
    assert not chunks


@pytest.mark.parametrize("finish", ["stop", "content_filter"])
def test_malformed_calls_rejected_despite_finish(auto_runtime, finish):
    chunks = []
    result = _stream_tools(auto_runtime, finish, [_provider_call("{bad")], callback=chunks.append)
    assert result["status"] == "blocked"
    assert result["http_status"] == 502
    assert result["failure_class"] == "invalid_provider_response"
    assert not chunks


@pytest.mark.parametrize("finish", ["stop", "tool_calls"])
@pytest.mark.parametrize("valid", [False, True])
def test_parallel_tool_delivery_requires_every_call(auto_runtime, finish, valid):
    chunks = []
    calls = [_provider_call('{"x":[1,],}'), dict(_provider_call('{"y":2}' if valid else "{bad"), id="two")]
    result = _stream_tools(auto_runtime, finish, calls, callback=chunks.append)
    assert auto_runtime.admission.inflight("minicpm5") == 0
    if not valid:
        assert chunks == []
        assert result["http_status"] == 502
        assert result["failure_class"] == "invalid_provider_response"
        assert not auto_runtime.metrics.inference_completions_total.get(
            worker_id="minicpm5", outcome="completed", failure_class="none")
        return

    choice, = result["response"]["choices"]
    assert choice["finish_reason"] == "tool_calls"
    delivered = choice["message"]["tool_calls"]
    assert [call["id"] for call in delivered] == ["one", "two"]
    assert [json.loads(call["function"]["arguments"]) for call in delivered] == [{"x": [1]}, {"y": 2}]
    chunk, = chunks
    assert chunk["choices"][0]["delta"]["tool_calls"] == [
        dict(call, index=index) for index, call in enumerate(delivered)
    ]


def test_session_tier_writer_across_processes(tmp_path, monkeypatch):
    import subprocess
    import sys
    from contextlib import closing
    from orchestrator_runtime.runtime import _SessionTiers

    monkeypatch.setenv("AIHOST_GATEWAY_STATE_DB", str(tmp_path / "tiers.db"))
    first = _SessionTiers()
    first.record("session", "deep", now=100)
    child = """
from orchestrator_runtime.runtime import _SessionTiers
tiers = _SessionTiers()
print(tiers.get("session", now=101))
tiers.record("session", "loom", now=102)
print(tiers.get("session", now=103))
"""

    def read_and_upgrade():
        result = subprocess.run([sys.executable, "-c", child], stdout=subprocess.PIPE,
                                text=True, timeout=8, check=True)
        return result.stdout.splitlines()

    with closing(first.cache.db) as writer:
        writer.execute("UPDATE cache SET value=? WHERE namespace='tiers'", ('"minicpm5"',))
        try:
            assert read_and_upgrade() == ["deep", "deep"]
        finally:
            writer.rollback()
        assert first.get("session", now=101) == "deep"
        assert read_and_upgrade() == ["deep", "loom"]
    reopened = _SessionTiers()
    with closing(reopened.cache.db):
        reopened.record("session", "minicpm5", now=104)
        assert reopened.get("session", now=1903) == "loom"
        assert reopened.get("session", now=1904) is None


@pytest.mark.parametrize("phase", ["post", "headers"])
@pytest.mark.parametrize("cancelled", [False, True])
def test_nonstream_stops_before_next_read(monkeypatch, phase, cancelled):
    from threading import Event
    from types import SimpleNamespace
    from unittest.mock import Mock
    from orchestrator_runtime import stream_adapter

    clock = [0.0]
    cancel = Event()
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(stream_adapter.http.client, "HTTPConnection", Mock(return_value=connection))

    def finish(*args, **kwargs):
        if cancelled:
            cancel.set()
        else:
            clock[0] = .015
        return response

    boundary = connection.request if phase == "post" else connection.getresponse
    boundary.side_effect = finish
    adapter = OpenAIProviderAdapter("http://unused", "")
    with pytest.raises(stream_adapter.RequestCancelled if cancelled else TimeoutError):
        adapter._send("/v1/chat/completions", b"{}", {}, .015, cancel)
    boundary.assert_called_once()
    if phase == "post":
        connection.getresponse.assert_not_called()
    else:
        response.close.assert_called_once()
    response.read.assert_not_called()
    connection.close.assert_called_once()
