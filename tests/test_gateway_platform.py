"""Platform behaviour of the gateway (docs/design/01-03): live capacity, exact sizing, bounded reasoning, admission,
cancellation, escalation, qualification routing, clients, retries, capabilities, outcomes, evidence and graceful stop.

Most tests run the real runtime against tests/fake_llama.py, an HTTP stand-in for llama.cpp.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
import json
import signal
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection

import pytest

from orchestrator_gateway import GatewayServer, create_gateway
from orchestrator_runtime import (
    AdmissionController, CapabilityRegistry, Client, ClientRegistry, EvidenceStore, LlamaCppAdapter,
    OpenAIProviderAdapter, OrchestratorRuntime, Router,
)
from orchestrator_runtime import reasoning as rp
from orchestrator_runtime.clients import token_digest
from orchestrator_runtime.evidence import scrub, verify_lines
from tests.fake_llama import FakeLlama
from tests.test_orchestrator_runtime import worker


@pytest.fixture
def fakes():
    created: list[FakeLlama] = []

    def make(**kw) -> FakeLlama:
        fake = FakeLlama(**kw)
        created.append(fake)
        return fake

    yield make
    for fake in created:
        fake.close()


def llama_worker(worker_id, fake, *, pool="lead", reasoning_budget=None, role="production", model_id=None,
                 inventory_ctx=None, capabilities=("navigation", "tool_call_proposal")):
    return dataclasses.replace(
        worker(worker_id, capabilities=capabilities), endpoint=fake.endpoint, engine="llama.cpp", pool=pool,
        context_limit=inventory_ctx or fake.n_ctx, max_concurrency=fake.slots, model_id=model_id or fake.alias,
        public_model_id=f"engineering/{pool}", reasoning_budget=reasoning_budget, role=role,
    )


def build(tmp_path, workers_and_fakes, *, routes=None, aliases=None, queue_max=8, max_wait=5.0, evidence=None, **kw):
    workers = [w for w, _ in workers_and_fakes]
    adapters = {w.worker_id: OpenAIProviderAdapter(f.endpoint, "", f.alias) for w, f in workers_and_fakes}
    router = Router.from_config(routes, aliases or {}) if routes else None
    return OrchestratorRuntime(
        CapabilityRegistry(workers), adapters, evidence or EvidenceStore(tmp_path / "e.jsonl"), router=router,
        admission=AdmissionController(queue_max=queue_max, max_wait_seconds=max_wait), **kw)


def chat(content="hello world", **extra):
    return {"model": "engineering/lead", "messages": [{"role": "user", "content": content}], **extra}


# ============================================================ engines / capacity (Design 01 sections 1-2)
def test_llama_props_fixture_parses_identity_limits_and_declared_capabilities():
    props = json.loads(Path("vllm-top/tests/fixtures/llamacpp/props.json").read_text())
    obs = LlamaCppAdapter.parse_props(props)
    assert (obs.engine, obs.ctx_per_slot, obs.slots_total) == ("llama.cpp", 65536, 1)
    assert obs.engine_version == "b11347-5fc4f3c8c" and obs.quantization.startswith("IQ1_M")
    assert obs.declared["tools"] and obs.declared["parallel_tool_calls"] and not obs.declared["vision"]


def test_observed_limits_govern_and_inventory_mismatch_is_evidenced(fakes, tmp_path):
    fake = fakes(n_ctx=2048)
    runtime = build(tmp_path, [(llama_worker("w1", fake, inventory_ctx=65536), fake)])
    state = runtime.capacity.state("w1")
    assert (state.source, state.ctx_per_slot) == ("observed", 2048)
    assert runtime.capacity.mismatch("w1")["context_limit"] == {"inventory": 65536, "observed": 2048}
    assert any(r["event"] == "worker_inventory_mismatch" for r in runtime.evidence.records())
    assert runtime.worker_detail("w1")["capacity"]["ctx_per_slot"] == 2048


def test_model_swap_is_picked_up_without_config_and_wrong_model_is_blocked(fakes, tmp_path):
    fake = fakes(n_ctx=4096, alias="model-a")
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    before = runtime.capacity.state("w1").limits_version
    fake.n_ctx, fake.slots = 8192, 2  # restart with new flags, same model
    runtime.refresh_capacity()
    after = runtime.capacity.state("w1")
    assert (after.ctx_per_slot, after.slots_total) == (8192, 2) and after.limits_version != before
    assert runtime.admission.limit("w1") == 2
    assert any(r["event"] == "worker_capacity_changed" for r in runtime.evidence.records())
    fake.alias = "some-other-model"  # the pool's worker now serves a different model: fail closed
    runtime.refresh_capacity()
    assert runtime.capacity.blocked_reason("w1") == "model_identity_mismatch"
    assert runtime.complete(chat())["failure_class"] in ("capability", "pool_unavailable")


def test_unreachable_engine_capacity_is_unknown_and_not_eligible(tmp_path):
    rec = dataclasses.replace(worker("w1"), endpoint="http://127.0.0.1:9", engine="llama.cpp")
    runtime = OrchestratorRuntime(CapabilityRegistry([rec]), {"w1": OpenAIProviderAdapter("http://127.0.0.1:9", "")},
                                  EvidenceStore(tmp_path / "e.jsonl"))
    assert runtime.capacity.blocked_reason("w1") == "capacity_unknown"
    assert runtime.complete(chat(model="engineering/w1"))["status"] != "ok"


# ============================================================ exact sizing (Design 01 section 3)
def test_prompt_is_counted_exactly_including_tools_and_completion_fits_the_rest(fakes, tmp_path):
    fake = fakes(n_ctx=1000)
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    tools = [{"type": "function", "function": {"name": "ls", "parameters": {"type": "object"}}}]
    result = runtime.complete(chat("a b c", tools=tools))
    assert result["status"] == "ok"
    headers = result["headers"]
    prompt = int(headers["X-AIHost-Prompt-Tokens"])
    assert headers["X-AIHost-Prompt-Tokens-Source"] == "exact"
    with_tools_rendering = runtime.capacity.engines["w1"].count_prompt(fake.requests[-1])
    assert prompt == with_tools_rendering
    sent = fake.requests[-1]
    assert sent["max_tokens"] == min(8192, 1000 - prompt - 16) == int(headers["X-AIHost-Max-Completion"])


def test_omitted_max_tokens_is_bounded_and_client_cannot_raise_it(fakes, tmp_path):
    fake = fakes(n_ctx=65536)
    routes = [{"id": "d", "match": {}, "pool": "lead", "reasoning": {"mode": "off", "answer_allowance": 2000}}]
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)], routes=routes)
    assert runtime.complete(chat())["status"] == "ok"
    assert fake.requests[-1]["max_tokens"] == 2000  # no max_tokens from the client: route cap, never unlimited
    result = runtime.complete(chat(max_tokens=50_000))
    assert fake.requests[-1]["max_tokens"] == 2000 and "max_tokens" in result["headers"]["X-AIHost-Clamped"]
    runtime.complete(chat(max_tokens=10))
    assert fake.requests[-1]["max_tokens"] == 10  # asking for less is honoured


def test_context_rejection_is_exact_and_machine_readable(fakes, tmp_path):
    fake = fakes(n_ctx=60)
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    result = runtime.complete(chat("word " * 40))
    assert result["failure_class"] == "context_length_exceeded" and result["http_status"] == 400
    details = result["details"]
    assert details["prompt_tokens_source"] == "exact" and details["context_length"] == 60
    assert details["available_completion"] < 64 and details["min_completion"] == 64


def test_fit_checked_fallback_uses_a_larger_window(fakes, tmp_path):
    small, large = fakes(n_ctx=80, alias="m"), fakes(n_ctx=4096, alias="m")
    routes = [{"id": "d", "match": {}, "pool": "lead", "fallback": ["deep"]}]
    runtime = build(tmp_path, [(llama_worker("a", small, pool="lead"), small), (llama_worker("b", large, pool="deep"), large)], routes=routes)
    result = runtime.complete(chat("word " * 50))
    assert result["status"] == "ok" and result["route"]["worker_id"] == "b"


def test_least_busy_route_decision_is_returned_with_stable_reason_code(fakes, tmp_path):
    fake = fakes()
    routes = [{"id": "busy", "match": {}, "pool": "lead", "strategy": "least_busy"}]
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)], routes=routes)
    result = runtime.complete(chat())
    assert result["status"] == "ok"
    assert result["route"]["strategy"] == "least_busy"
    assert result["route"]["reason_code"] == "least_busy_selected"
    assert "active-slot utilization" in result["route"]["reason"]


def test_strata_adapter_observes_the_llama_shaped_api(fakes):
    from orchestrator_runtime.engines import adapter_for
    fake = fakes()
    adapter = adapter_for("strata", fake.endpoint, None)
    observation = adapter.observe()
    assert observation is not None and observation.engine == "strata"
    assert observation.ctx_per_slot == 4096
    assert observation.declared["tools"] is True and observation.declared["reasoning"] is True
    assert adapter.count_prompt({"messages": []}) is None  # no /apply-template on Strata


def test_health_collects_strata_stats_from_the_configured_metrics_path(fakes):
    from orchestrator_runtime.health import HealthManager
    from orchestrator_runtime.metrics import MetricsRegistry
    fake = fakes()
    record = {"worker_id": "deep", "engine": "strata", "endpoint": fake.endpoint,
              "pool": "deep", "public_model_id": "engineering/deep", "model_id": "m"}
    health = HealthManager(CapabilityRegistry([]), {}, MetricsRegistry())
    health._collect_engine_stats(record, fake.endpoint, {})
    stats = health._engine_stats.get("deep")
    assert stats is not None
    assert stats["requests_running"] == 1.0
    assert stats["requests_waiting"] == 2.0
    assert stats["kv_cache_usage"] == 0.5


# ============================================================ bounded reasoning (Design 02 / R8)
def test_reasoning_policy_is_monotonic():
    policy = rp.RoutePolicy(mode="on", budget=4096, answer_allowance=8192)
    a = rp.apply({"messages": []}, policy, worker_cap=2048, worker_reasons=True, profile=None)
    assert (a.thinking, a.budget, a.output_cap) == (True, 2048, 2048 + 8192)  # worker cap wins
    b = rp.apply({"messages": [], "thinking_budget_tokens": 99999, "chat_template_kwargs": {"enable_thinking": True}},
                 policy, worker_cap=4096, worker_reasons=True, profile="low")
    assert b.budget == 1024 and "reasoning_budget" in b.clamped  # profile lowers; raise attempt is overwritten
    c = rp.apply({"messages": [], "thinking_budget_tokens": 100}, policy, worker_cap=4096, worker_reasons=True, profile=None)
    assert c.budget == 100  # asking for less is honoured
    d = rp.apply({"messages": [], "chat_template_kwargs": {"enable_thinking": True}}, rp.RoutePolicy(mode="off"),
                 worker_cap=4096, worker_reasons=True, profile=None)
    assert d.thinking is False and d.request["chat_template_kwargs"]["enable_thinking"] is False and "enable_thinking" in d.clamped
    with pytest.raises(rp.ProfileError):
        rp.apply({"messages": []}, policy, worker_cap=None, worker_reasons=True, profile="infinite")


def test_reasoning_budget_exhaustion_and_truncation_are_reported_not_hidden(fakes, tmp_path):
    fake = fakes()
    routes = [{"id": "d", "match": {}, "pool": "lead", "reasoning": {"mode": "on", "budget": 512, "answer_allowance": 1024}}]
    runtime = build(tmp_path, [(llama_worker("w1", fake, reasoning_budget=512), fake)], routes=routes)
    fake.reasoning_content = "thinking... " + rp.DEFAULT_BUDGET_MESSAGE
    fake.finish_reason = "length"
    result = runtime.complete(chat())
    assert fake.requests[-1]["thinking_budget_tokens"] == 512 and fake.requests[-1]["chat_template_kwargs"]["enable_thinking"] is True
    assert result["response"]["choices"][0]["finish_reason"] == "length"  # N1: never rewritten to "stop"
    assert result["headers"]["X-AIHost-Termination"] == "output_limit;reasoning_budget_exhausted"
    assert runtime.metrics.reasoning_budget_exhausted_total.get(worker_id="w1", pool="lead") == 1.0
    record = [r for r in runtime.evidence.records() if r["event"] == "response_validated"][-1]
    assert record["termination"] == "output_limit" and record["reasoning_budget_exhausted"] is True


def test_private_reasoning_is_not_exposed_in_gateway_response(fakes, tmp_path):
    fake = fakes()
    fake.reasoning_key = "reasoning"
    fake.reasoning_content = "thought... "
    fake.content = "answer"
    routes = [{"id": "d", "match": {}, "pool": "lead", "reasoning": {"mode": "on", "budget": 512, "answer_allowance": 1024}}]
    runtime = build(tmp_path, [(llama_worker("w1", fake, reasoning_budget=512), fake)], routes=routes)
    result = runtime.complete(chat())
    message = result["response"]["choices"][0]["message"]
    assert message["content"] == "answer"
    assert "reasoning_content" not in message
    assert "reasoning" not in message


def test_private_reasoning_is_removed_from_public_stream_delta():
    from orchestrator_runtime.runtime import normalize_reasoning_delta, reasoning_of
    assert normalize_reasoning_delta({"reasoning": "x", "content": "answer"}) == {"content": "answer"}
    assert normalize_reasoning_delta({"reasoning_content": "keep", "reasoning": "drop", "content": "answer"}) == {"content": "answer"}
    assert reasoning_of({"reasoning": "x"}) == "x"
    assert reasoning_of({"reasoning_content": "y"}) == "y"


# ============================================================ admission, priority, fairness, deadlines (R2/R7)
def test_queue_full_and_max_wait_return_429_with_retry_after(fakes, tmp_path):
    fake = fakes()
    fake.delay = 1.5
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)], queue_max=1, max_wait=0.5)
    first = threading.Thread(target=runtime.complete, args=(chat(),))
    first.start()
    time.sleep(0.3)
    waited = runtime.complete(chat())
    assert waited["http_status"] == 429 and waited["failure_class"] == "capacity_exhausted" and waited["retry_after"] >= 1
    first.join()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and fake.busy != 0:
        time.sleep(0.01)
    assert fake.busy == 0


def test_priority_then_fair_share_then_arrival_order():
    from concurrent.futures import ThreadPoolExecutor

    controller = AdmissionController(queue_max=10, max_wait_seconds=5)
    controller.set_slots("w", 1)
    assert controller.acquire(controller.new_ticket("p"), lambda: ["w"]) == "w"  # occupy the only slot
    order: list[int] = []
    tickets = [controller.new_ticket("p", priority="background", client_id="a"),
               controller.new_ticket("p", priority="interactive", client_id="a"),
               controller.new_ticket("p", priority="interactive", client_id="a"),
               controller.new_ticket("p", priority="interactive", client_id="b")]

    def wait(ticket, ready):
        def eligible():
            ready.set()
            return ["w"]

        controller.acquire(ticket, eligible)
        order.append(ticket.seq)
        controller.release("w", ok=True)

    with ThreadPoolExecutor(len(tickets)) as executor:
        ready = [threading.Event() for _ in tickets]
        futures = [executor.submit(wait, ticket, event) for ticket, event in zip(tickets, ready)]
        try:
            assert all(event.wait(2) for event in ready)
        finally:
            controller.release("w", ok=True)
        for future in futures:
            future.result(timeout=5)
    # Interactive before background, with b served between a's two FIFO requests.
    assert order == [tickets[i].seq for i in (1, 3, 2, 0)]


def test_deadline_expires_while_queued_with_504(fakes, tmp_path):
    fake = fakes()
    fake.delay = 1.0
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    t = threading.Thread(target=runtime.complete, args=(chat(),))
    t.start()
    time.sleep(0.2)
    result = runtime.complete(chat(), deadline_ms=200)
    assert result["http_status"] == 504 and result["failure_class"] == "deadline_exceeded"
    t.join()


def test_adaptive_concurrency_halves_under_distress_and_recovers():
    controller = AdmissionController(aimd_increase_after=2)
    controller.set_slots("w", 4)
    assert controller.limit("w") == 4
    controller.acquire(controller.new_ticket("p"), lambda: ["w"])
    controller.release("w", ok=False, distress=True)
    assert controller.limit("w") == 2
    for _ in range(4):
        controller.acquire(controller.new_ticket("p"), lambda: ["w"])
        controller.release("w", ok=True, duration=1.0)
    assert controller.limit("w") == 4  # recovered, never above the observed slots


def test_adaptive_concurrency_does_not_penalize_long_successful_generation():
    controller = AdmissionController()
    controller.set_slots("w", 4)
    for _ in range(5):
        controller.acquire(controller.new_ticket("p"), lambda: ["w"])
        controller.release("w", ok=True, duration=0.1)
    controller.acquire(controller.new_ticket("p"), lambda: ["w"])
    controller.release("w", ok=True, duration=10.0)
    assert controller.limit("w") == 4


# ============================================================ R1 cancellation
def test_streaming_forwards_upstream_deltas_and_disconnect_aborts_generation(fakes, tmp_path):
    fake = fakes()
    fake.content = "first second third"
    fake.stream_delay = 2.0
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    server = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, "tok"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = HTTPConnection(*server.server_address, timeout=10)
        conn.request("POST", "/v1/chat/completions", body=json.dumps(chat(stream=True)),
                     headers={"Authorization": "Bearer tok", "Content-Type": "application/json"})
        response = conn.getresponse()
        assert response.status == 200 and response.getheader("Content-Type") == "text/event-stream"
        first = response.readline()
        assert first.startswith(b"data: ")
        first_event = json.loads(first[len(b"data: "):])
        assert first_event["choices"][0]["delta"]["content"] == "first "
        response.close()
        conn.close()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (fake.aborted and runtime.admission.inflight("w1") == 0):
            time.sleep(0.05)
        assert fake.aborted == 1 and fake.completed == 0, f"aborted={fake.aborted}, completed={fake.completed}"
        assert runtime.admission.inflight("w1") == 0
        assert any(r["event"] == "request_cancelled" and r["reason"] == "client_disconnect"
                   for r in runtime.evidence.records())
        # A client hanging up mid-stream is a cancellation, never evidence against the worker.
        assert runtime.registry.record("w1").healthy is True
        assert not any(r["event"] == "execution_failed" for r in runtime.evidence.records())
    finally:
        server.shutdown()
        server.server_close()


def test_streaming_completes_with_real_upstream_frames_and_terminal_chunk(fakes, tmp_path):
    fake = fakes()
    fake.content = "first second"
    fake.stream_delay = 0.01
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    server = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, "tok"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = HTTPConnection(*server.server_address, timeout=10)
        conn.request("POST", "/v1/chat/completions", body=json.dumps(chat(stream=True)),
                     headers={"Authorization": "Bearer tok", "Content-Type": "application/json"})
        response = conn.getresponse()
        body = response.read().decode()
        events = [json.loads(line.removeprefix("data: ")) for line in body.splitlines() if line.startswith("data: {")]
        assert response.status == 200 and body.endswith("data: [DONE]\n\n")
        streamed_content = [event["choices"][0]["delta"]["content"] for event in events
                            if event.get("choices") and "content" in event["choices"][0].get("delta", {})]
        assert streamed_content == ["first ", "second "]
        assert events[-1]["choices"][0]["finish_reason"] == "stop"
        assert fake.completed == 1 and fake.aborted == 0
    finally:
        server.shutdown()
        server.server_close()


def test_client_disconnect_aborts_generation_and_frees_the_slot(fakes, tmp_path):
    fake = fakes()
    fake.delay = 5.0
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    server = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, "tok"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = HTTPConnection(*server.server_address, timeout=10)
        conn.request("POST", "/v1/chat/completions", body=json.dumps(chat()),
                     headers={"Authorization": "Bearer tok", "Content-Type": "application/json"})
        time.sleep(0.6)
        conn.sock.close()  # client goes away mid-generation
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (fake.aborted and runtime.admission.inflight("w1") == 0):
            time.sleep(0.05)
        assert fake.aborted == 1 and fake.completed == 0  # the worker stopped instead of finishing for nobody
        assert runtime.admission.inflight("w1") == 0
        assert any(r["event"] == "request_cancelled" and r["reason"] == "client_disconnect" for r in runtime.evidence.records())
    finally:
        server.shutdown()
        server.server_close()


# ============================================================ R3 escalation, R10 outcomes
def test_retry_attempt_and_reported_failure_escalate_deterministically(fakes, tmp_path):
    lead, deep = fakes(alias="L"), fakes(alias="D")
    routes = [{"id": "escalate", "match": {"attempt_gte": 2}, "pool": "deep"},
              {"id": "after-fail", "match": {"previous_outcome": ["fail"]}, "pool": "deep"},
              {"id": "default", "match": {}, "pool": "lead"}]
    runtime = build(tmp_path, [(llama_worker("l", lead, pool="lead"), lead), (llama_worker("d", deep, pool="deep"), deep)], routes=routes)
    client = Client("c1", token_digest("x"), frozenset({"workload"}))
    first = runtime.complete(chat(), client=client)
    assert first["route"]["rule_id"] == "default"
    assert runtime.complete(chat(), client=client, attempt=2)["route"]["rule_id"] == "escalate"
    assert runtime.report_outcome(client, first["request_id"], "fail")["status"] == "recorded"
    escalated = runtime.complete(chat(), client=client, previous_request=first["request_id"])
    assert escalated["route"]["rule_id"] == "after-fail" and escalated["route"]["worker_id"] == "d"
    other = Client("c2", token_digest("y"), frozenset({"workload"}))
    assert runtime.report_outcome(other, first["request_id"], "pass")["status"] == "not_found"  # own requests only
    summary = runtime.outcome_summary()
    assert summary[0]["fail"] == 1 and summary[0]["source"] == "client_reported"


# ============================================================ R4 candidates, canary, shadow
def test_candidate_alias_requires_qualification_scope_and_never_serves_ordinary_routes(fakes, tmp_path):
    prod, cand = fakes(alias="P"), fakes(alias="C")
    routes = [{"id": "default", "match": {}, "pool": "lead"}]
    aliases = {"candidate/c": {"pool": "cand", "scope": "qualification"}}
    runtime = build(tmp_path, [(llama_worker("p", prod), prod), (llama_worker("c", cand, pool="cand", role="candidate"), cand)],
                    routes=routes, aliases=aliases)
    workload = Client("w", token_digest("w"), frozenset({"workload"}))
    qualifier = Client("q", token_digest("q"), frozenset({"qualification"}))
    assert runtime.complete(chat(model="candidate/c"), client=workload)["http_status"] == 403
    assert runtime.complete(chat(model="candidate/c"), client=qualifier)["route"]["worker_id"] == "c"
    assert runtime.complete(chat(), client=workload)["route"]["worker_id"] == "p"
    assert "candidate/c" not in {m["id"] for m in runtime.alias_view(workload)}
    assert "candidate/c" in {m["id"] for m in runtime.alias_view(qualifier)}


def test_canary_split_is_deterministic_and_shadow_is_compared_never_returned(fakes, tmp_path):
    prod, cand = fakes(alias="P"), fakes(alias="C")
    prod.content, cand.content = "primary", "shadow-answer"
    routes = [{"id": "default", "match": {}, "pool": "lead", "shadow": {"pool": "cand", "percent": 100}}]
    runtime = build(tmp_path, [(llama_worker("p", prod), prod), (llama_worker("c", cand, pool="cand", role="candidate"), cand)],
                    routes=routes)
    result = runtime.complete(chat())
    assert result["response"]["choices"][0]["message"]["content"] == "primary"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not any(r["event"] == "shadow_compared" for r in runtime.evidence.records()):
        time.sleep(0.05)
    compared = [r for r in runtime.evidence.records() if r["event"] == "shadow_compared"]
    assert compared and compared[0]["content_equal"] is False
    from orchestrator_runtime.runtime import _split_hit
    assert all(_split_hit(f"k{i}", 30) == _split_hit(f"k{i}", 30) for i in range(50))
    assert 20 <= sum(_split_hit(f"k{i}", 30) for i in range(200)) <= 90


def test_ordinary_rules_cannot_reach_candidate_pools(monkeypatch):
    from orchestrator_gateway.__main__ import load_router
    workers = [dataclasses.replace(worker("p"), pool="lead"), dataclasses.replace(worker("c"), pool="cand", role="candidate")]
    monkeypatch.setenv("ORCHESTRATOR_ROUTES", json.dumps([{"id": "d", "match": {}, "pool": "lead", "fallback": ["cand"]}]))
    with pytest.raises(RuntimeError, match="candidate"):
        load_router(workers)


# ============================================================ R6 clients, R7 safe retries
def test_client_registry_scopes_and_quotas(tmp_path):
    path = tmp_path / "clients.json"
    path.write_text(json.dumps({"clients": [
        {"client_id": "nexus", "token_sha256": token_digest("t1"), "scopes": ["workload"], "quota": {"requests_per_minute": 2}},
        {"client_id": "ops", "token_sha256": token_digest("t2"), "scopes": ["admin", "monitoring"]},
    ]}))
    registry = ClientRegistry.from_file(path, state_path=tmp_path / "usage.json")
    nexus = registry.authenticate("Bearer t1")
    assert nexus.client_id == "nexus" and registry.authenticate("Bearer nope") is None
    registry.admit(nexus)
    registry.admit(nexus)
    from orchestrator_runtime import QuotaExceeded
    with pytest.raises(QuotaExceeded) as raised:
        registry.admit(nexus)
    assert raised.value.retry_after >= 1
    path.write_text(json.dumps({"clients": [{"client_id": "x", "token_sha256": "abc", "scopes": ["workload"]}]}))
    with pytest.raises(ValueError):
        ClientRegistry.from_file(path)


def test_pre_generation_failure_is_retried_once_elsewhere(fakes, tmp_path):
    good = fakes(alias="m")
    dead = dataclasses.replace(llama_worker("dead", good), endpoint="http://127.0.0.1:9", worker_id="dead")
    runtime = OrchestratorRuntime(
        CapabilityRegistry([dead, llama_worker("good", good)]),
        {"dead": OpenAIProviderAdapter("http://127.0.0.1:9", "", "m"), "good": OpenAIProviderAdapter(good.endpoint, "", "m")},
        EvidenceStore(tmp_path / "e.jsonl"), engines={"dead": LlamaCppAdapter(good.endpoint), "good": LlamaCppAdapter(good.endpoint)},
    )
    results = [runtime.complete(chat(model="engineering/lead"), affinity=f"s{i}") for i in range(6)]
    assert all(r["status"] == "ok" and r["route"]["worker_id"] == "good" for r in results)
    assert runtime.metrics.retries_total.get(reason="pre_generation") >= 1


def test_timeout_is_never_retried(fakes, tmp_path):
    slow = fakes(alias="m")
    slow.delay = 3
    runtime = build(tmp_path, [(llama_worker("w1", slow), slow)])
    result = runtime.complete(chat(), timeout=0.5)
    assert result["failure_class"] == "timeout" and runtime.metrics.retries_total.get(reason="pre_generation") == 0


# ============================================================ R9 capabilities and /v1/models
def test_capability_routing_rejects_with_missing_names_and_alias_view_reports_provenance(fakes, tmp_path):
    no_tools = fakes(tools=False)
    runtime = build(tmp_path, [(llama_worker("w1", no_tools, capabilities=("navigation",)), no_tools)],
                    capability_evidence={"sha256:" + "b" * 64: {"reasoning_controllable": {"result": "pass", "evidence_id": "Q-1", "date": "2026-10-07"}}})
    result = runtime.complete(chat(tools=[{"type": "function", "function": {"name": "x"}}]))
    assert result["http_status"] == 422 and result["missing_capabilities"] == ["tools"]
    view = {m["id"]: m for m in runtime.alias_view()}["engineering/lead"]
    assert view["context_length"] == no_tools.n_ctx and view["max_model_len"] == no_tools.n_ctx and view["limits_version"]
    caps = view["capabilities"]
    assert caps["tools"] == {"available": False, "provenance": "unavailable"}
    assert caps["reasoning_controllable"]["provenance"] == "verified" and caps["reasoning_controllable"]["evidence"] == ["Q-1"]
    assert caps["fim"]["available"] is False and caps["streaming"]["available"] is True
    assert view["serving"][0]["engine_version"] == "b1-test" and view["serving"][0]["quantization"]


def test_reasoning_the_template_does_not_declare_is_routable_only_with_verified_evidence(fakes, tmp_path):
    # Rollback case (Q-FINAL 2026-10-09): Qwen3.5's chat template sets neither reasoning flag, so llama.cpp cannot
    # declare reasoning, although the model reasons. A server-side budget is configuration, not proof: the gate refuses
    # until qualification evidence for the artifact says it reasons, and the bound still applies either way.
    undeclared = fakes(reasoning=False)
    routes = [{"id": "d", "match": {}, "pool": "lead", "reasoning": {"mode": "on", "budget": 512, "answer_allowance": 1024}}]
    pair = [(llama_worker("w1", undeclared, reasoning_budget=512), undeclared)]
    refused = build(tmp_path / "a", pair, routes=routes).complete(chat())
    assert refused["http_status"] == 422 and refused["missing_capabilities"] == ["reasoning"]

    evidence = {"sha256:" + "b" * 64: {"reasoning": {"result": "pass", "evidence_id": "eng-hard-b-q35", "date": "2026-10-07"}}}
    runtime = build(tmp_path / "b", pair, routes=routes, capability_evidence=evidence)
    served = runtime.complete(chat())
    assert served["status"] == "ok"
    assert undeclared.requests[-1]["thinking_budget_tokens"] == 512
    assert undeclared.requests[-1]["chat_template_kwargs"]["enable_thinking"] is True
    caps = {m["id"]: m for m in runtime.alias_view()}["engineering/lead"]["capabilities"]
    assert caps["reasoning"] == {"available": True, "provenance": "verified", "evidence": ["eng-hard-b-q35"], "verified_at": "2026-10-07"}


def test_verified_reasoning_control_enforces_route_default_off(fakes, tmp_path):
    # A verified model capability lets the route policy actively turn reasoning off even when the engine did not
    # declare reasoning itself. This prevents an engine default from consuming the completion budget invisibly.
    fake = fakes(reasoning=False)
    routes = [{"id": "default", "match": {}, "pool": "lead",
               "reasoning": {"mode": "off", "answer_allowance": 1024}}]
    evidence = {"sha256:" + "b" * 64: {
        "reasoning": {"result": "pass", "evidence_id": "reasoning-supported", "date": "2026-12-07"},
        "reasoning_controllable": {"result": "pass", "evidence_id": "reasoning-switch-supported", "date": "2026-12-07"},
    }}
    runtime = build(tmp_path, [(llama_worker("w1", fake, capabilities=("navigation",)), fake)],
                    routes=routes, capability_evidence=evidence)
    result = runtime.complete(chat())
    assert result["status"] == "ok"
    assert fake.requests[-1]["chat_template_kwargs"]["enable_thinking"] is False


def test_models_view_reports_the_policy_a_plain_request_actually_gets(fakes, tmp_path):
    # A worker's own model id is not an alias, so requests for it go through the rule table; /v1/models must report
    # that rule's policy, not a blank default (engineering/b0 was advertised as reasoning while served with it off).
    fake = fakes()
    routes = [{"id": "hard", "match": {"task_class": ["review"]}, "pool": "lead", "reasoning": {"mode": "on", "budget": 512}},
              {"id": "default", "match": {}, "pool": "lead", "reasoning": {"mode": "off", "answer_allowance": 1024}}]
    aliases = {"engineering/think": {"pool": "lead", "reasoning": {"mode": "on", "budget": 256, "answer_allowance": 1024}}}
    runtime = build(tmp_path, [(llama_worker("w1", fake, reasoning_budget=512), fake)], routes=routes, aliases=aliases)
    view = {m["id"]: m for m in runtime.alias_view()}
    assert view["engineering/lead"]["reasoning"] == {"budget": 512, "mode": "off"}
    assert view["engineering/lead"]["max_completion_tokens"] == 1024
    assert view["engineering/think"]["reasoning"] == {"budget": 256, "mode": "on"}
    served = runtime.complete(chat())
    assert served["status"] == "ok" and fake.requests[-1]["chat_template_kwargs"]["enable_thinking"] is False


def test_tokenize_endpoint_counts_exactly(fakes, tmp_path):
    fake = fakes()
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    counted = runtime.count_tokens(chat("a b c"))
    assert counted["source"] == "exact" and counted["prompt_tokens"] > 0 and counted["context_length"] == fake.n_ctx


# ============================================================ R5 drain, R11 evidence, R12 graceful stop
def test_drain_admits_nothing_new_and_survives_restart(fakes, tmp_path):
    fake = fakes()
    state = tmp_path / "state.json"
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)], state_path=state)
    assert runtime.drain("w1")["status"] == "drained"
    assert runtime.complete(chat())["status"] != "ok"
    assert runtime.worker_detail("w1")["drain"]["state"] == "drained"
    restarted = build(tmp_path, [(llama_worker("w1", fake), fake)], state_path=state)
    assert "w1" in restarted.admission.drained()
    restarted.undrain("w1")
    assert restarted.complete(chat())["status"] == "ok"


def test_evidence_chain_continues_across_restarts_and_breaks_are_detected(tmp_path):
    path = tmp_path / "chain.jsonl"
    first = EvidenceStore(path)
    first.genesis(release="r1")
    first.append("a", x=1)
    second = EvidenceStore(path)  # restart: continues from the persisted head
    assert second.chain_valid and second.head == first.head
    second.append("b", x=2)
    assert verify_lines(path.read_text().splitlines())[0]
    lines = path.read_text().splitlines()
    tampered = json.loads(lines[1]); tampered["x"] = 99
    path.write_text("\n".join([lines[0], json.dumps(tampered), *lines[2:]]) + "\n")
    third = EvidenceStore(path)
    assert not third.chain_valid and third.records()[-1]["event"] == "chain_break_detected"
    cli = subprocess.run([sys.executable, "-m", "orchestrator_runtime.evidence_cli", "verify", str(path)], capture_output=True, text=True)
    assert cli.returncode == 1 and '"intact": false' in cli.stdout


def test_prompt_data_policy_defaults_to_hash_only():
    secret = "my api key is sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    assert "sk-" not in scrub(secret, "hash") and scrub(secret, "hash").startswith("[sha256:")
    assert "<redacted>" in scrub(secret, "redact") and scrub(secret, "store") == secret


def test_graceful_shutdown_refuses_new_work_and_finishes_or_cancels_inflight(fakes, tmp_path):
    fake = fakes()
    fake.delay = 0.5
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    results = []
    t = threading.Thread(target=lambda: results.append(runtime.complete(chat())))
    t.start()
    time.sleep(0.2)
    runtime.begin_shutdown()
    assert runtime.complete(chat())["failure_class"] == "gateway_restarting"
    assert runtime.wait_idle(5.0) is True
    t.join()
    assert results[0]["status"] == "ok"  # in-flight work completed within the grace period


# ============================================================ remote-origin policy (Design 05)
def test_local_listener_serves_monitoring_only_and_remote_listener_refuses_host_origin(fakes, tmp_path):
    fake = fakes()
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    for mode in ("local", "remote"):
        server = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, "tok", listener=mode))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            conn = HTTPConnection(*server.server_address, timeout=5)
            conn.request("POST", "/v1/chat/completions", body=json.dumps(chat()),
                         headers={"Authorization": "Bearer tok", "Content-Type": "application/json"})
            response = conn.getresponse()
            body = json.loads(response.read())
            assert response.status == 403 and body["error"]["code"] == "local_origin_forbidden"
            conn = HTTPConnection(*server.server_address, timeout=5)
            conn.request("GET", "/health")
            health = conn.getresponse()
            assert health.status in (200, 503) if mode == "local" else health.status == 403
            health.read()
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
    assert runtime.metrics.local_origin_refused_total.get(listener="local") >= 1


def test_origin_classification():
    from orchestrator_gateway.server import _is_local
    local = {"10.0.8.5", "127.0.0.1", "::1"}
    assert _is_local("127.0.0.1", local) and _is_local("::1", local) and _is_local("10.0.8.5", local)
    assert _is_local("::ffff:10.0.8.5", local)
    assert not _is_local("10.0.8.95", local)


# ============================================================ process signals (R12 graceful stop)
_SERVE_SCRIPT = """
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from orchestrator_gateway.__main__ import serve_until_stopped

class Ok(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
    def log_message(self, *args):
        pass

servers = [ThreadingHTTPServer(("127.0.0.1", 0), Ok) for _ in range(2)]
print(servers[0].server_address[1], servers[1].server_address[1], flush=True)
def stop():
    for server in servers:
        server.shutdown()
        server.server_close()
    print("stop-sequence-ran", flush=True)

serve_until_stopped(servers, stop, poll_seconds=0.1)
print("exited", flush=True)
"""


def _serving_process():
    proc = subprocess.Popen([sys.executable, "-c", _SERVE_SCRIPT], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    ports = [int(p) for p in proc.stdout.readline().split()]
    deadline = time.monotonic() + 10
    for port in ports:  # both listeners answer, so the handlers are installed and the threads are serving
        while True:
            try:
                conn = HTTPConnection("127.0.0.1", port, timeout=1)
                conn.request("GET", "/")
                response = conn.getresponse()
                assert response.status == 200
                response.read()
                conn.close()
                break
            except OSError:
                assert time.monotonic() < deadline, "listener never came up"
                time.sleep(0.05)
    return proc


def test_sigterm_runs_the_stop_sequence_and_exits_promptly_every_time():
    # 2026-10-09: a production stop hung until systemd's SIGKILL (10.5 min) with the listeners still serving; the old
    # handler started a thread inside the signal handler. The handler now only records the signal.
    for _ in range(5):
        proc = _serving_process()
        proc.send_signal(signal.SIGTERM)
        out, _err = proc.communicate(timeout=10)
        assert proc.returncode == 0
        assert out.splitlines()[-2:] == ["stop-sequence-ran", "exited"]


def test_sigusr1_dumps_every_thread_stack_without_stopping():
    proc = _serving_process()
    try:
        proc.send_signal(signal.SIGUSR1)
        time.sleep(0.5)
        assert proc.poll() is None
    finally:
        proc.send_signal(signal.SIGTERM)
        _out, err = proc.communicate(timeout=10)
    assert "serve_forever" in err and proc.returncode == 0


def test_worker_408_is_a_worker_failure_not_a_caller_fault_and_never_a_408_to_the_client(fakes, tmp_path):
    """Gateway semantics for 408 (backlog 629): an upstream 408 is not blamed on the caller (no `rejected`/400); it is a blocked
    worker failure. Client-side cancellation is 499 and queue deadline expiry is 504 (tests above); the gateway never emits 408."""
    fake = fakes()
    fake.fail_status = 408
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    result = runtime.complete(chat())
    assert result["status"] == "blocked" and result["failure_class"] in ("worker", "provider")
    assert result.get("http_status") != 408 and result["status"] != "rejected"


def test_a_worker_killed_mid_stream_is_an_error_event_never_a_clean_stop(fakes, tmp_path):
    """Found in the live watchdog rehearsal: the worker was killed mid-generation and the gateway ended the stream with
    finish_reason "stop" and no usage, so a truncated answer looked complete. A stream with neither a finish chunk nor [DONE] is a failure."""
    fake = fakes()
    fake.content = "one two three four five six"
    fake.stream_delay = 0.01
    fake.truncate_after = 3
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    server = GatewayServer(("127.0.0.1", 0), create_gateway(runtime, "tok"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = HTTPConnection(*server.server_address, timeout=10)
        conn.request("POST", "/v1/chat/completions", body=json.dumps(chat(stream=True)),
                     headers={"Authorization": "Bearer tok", "Content-Type": "application/json"})
        response = conn.getresponse()
        body = response.read().decode()
        assert "event: error" in body, body
        assert "[DONE]" not in body
        assert '"finish_reason":"stop"' not in body.replace(" ", "")
    finally:
        server.shutdown()
        server.server_close()


def test_worker_slot_save_and_restore_use_a_fingerprinted_file_and_never_a_caller_name(fakes, tmp_path):
    fake = fakes()
    fake.slot_files = {}
    worker = llama_worker("w1", fake)
    runtime = build(tmp_path, [(worker, fake)])
    saved = runtime.worker_slot("w1", "save")
    assert saved["status"] == "saved" and saved["tokens"] == 1234
    (name,) = fake.slot_files
    assert name.startswith("w1-") and name.endswith(".bin") and name == runtime.slot_state_name(runtime.registry.record("w1"))
    restored = runtime.worker_slot("w1", "restore")
    assert restored["status"] == "restored" and restored["tokens"] == 1234
    kinds = [r["event"] for r in runtime.evidence.records()]
    assert "worker_slot_save" in kinds and "worker_slot_restore" in kinds
    assert all("filename" not in r and "content" not in r for r in runtime.evidence.records() if r["event"].startswith("worker_slot"))


def test_worker_slot_restore_never_loads_state_saved_for_a_different_model_or_image(fakes, tmp_path):
    fake = fakes()
    fake.slot_files = {}
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    runtime.worker_slot("w1", "save")
    record = runtime.registry.record("w1")
    object.__setattr__(record, "runtime_image_digest", "sha256:" + "9" * 64)     # the restart changed the image
    assert runtime.worker_slot("w1", "restore")["status"] == "unavailable"       # different fingerprint: not found, starts cold


def test_worker_slot_degrades_quietly_when_persistence_is_off_or_the_worker_is_unknown(fakes, tmp_path):
    fake = fakes()                                                                # slot_files None: --slot-save-path not set
    runtime = build(tmp_path, [(llama_worker("w1", fake), fake)])
    assert runtime.worker_slot("w1", "save")["status"] == "unavailable"
    assert runtime.worker_slot("nope", "save")["status"] == "not_found"
    assert runtime.worker_slot("w1", "../../etc/passwd")["status"] == "unsupported"


def test_overlapping_drain_saves(fakes, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    fake = fakes()
    workers = [(llama_worker("w", fake), fake)]
    state = tmp_path / "state.json"
    runtime = build(tmp_path, workers, state_path=state)
    captured, resume = threading.Event(), threading.Event()
    drained = runtime.admission.drained

    def delayed_snapshot():
        snapshot = drained()
        if not captured.is_set():
            captured.set()
            assert resume.wait(3)
        return snapshot

    monkeypatch.setattr(runtime.admission, "drained", delayed_snapshot)
    with ThreadPoolExecutor(2) as executor:
        old = executor.submit(runtime.save_state)
        assert captured.wait(2)
        runtime.admission.drain("w")
        newer = executor.submit(runtime.save_state)
        try:
            newer.result(timeout=0.3)
        except TimeoutError:
            pass
        finally:
            resume.set()
        old.result()
        newer.result()
    assert build(tmp_path, workers, state_path=state).admission.drained() == drained()


@pytest.mark.parametrize("timeout", [False, True])
def test_shadow_granted_worker_accounting(fakes, tmp_path, timeout):
    from unittest.mock import Mock

    prod, large, small = fakes(), fakes(slots=1), fakes(slots=2, n_ctx=512)
    routes = [{"id": "default", "match": {}, "pool": "lead", "shadow": {"pool": "cand", "percent": 100}}]
    runtime = build(tmp_path, [(llama_worker("p", prod), prod),
                               (llama_worker("a", large, pool="cand", role="candidate"), large),
                               (llama_worker("b", small, pool="cand", role="candidate"), small)], routes=routes)
    admission = runtime.admission
    admission.set_slots("a", 1)
    admission.set_slots("b", 2)
    admission.acquire(admission.new_ticket("cand"), lambda: ["a"])
    adapter = Mock(return_value={"content": "ok"}, side_effect=TimeoutError if timeout else None)
    runtime.adapters["b"].complete = adapter
    try:
        assert runtime.complete(chat(max_tokens=8192))["status"] == "ok"
        runtime._shadow_executor.shutdown(wait=True)
        adapter.assert_called_once()
        assert admission.inflight("b") == 0
        assert admission.limit("b") == (1 if timeout else 2)
        assert 0 < adapter.call_args.args[0]["max_tokens"] < small.n_ctx
    finally:
        admission.release("a", ok=True)


def test_drain_restart_failure_boundaries(fakes, tmp_path):
    fake = fakes()
    workers = [(llama_worker("w", fake), fake)]
    state = tmp_path / "missing" / "gateway-state.json"
    runtime = build(tmp_path, workers, state_path=state)
    assert runtime.drain("w")["status"] == "persistence_failed"
    assert runtime.complete(chat())["status"] != "ok"
    state.parent.mkdir()
    assert runtime.drain("w")["status"] == "drained"
    assert build(tmp_path, workers, state_path=state).complete(chat())["status"] != "ok"
    state.write_text('{"drained":{"w":')
    with pytest.raises(ValueError):
        build(tmp_path, workers, state_path=state)
    assert not fake.requests


def test_truncated_drain_state_prevents_dispatch_on_restart(fakes, tmp_path):
    fake = fakes()
    workers = [(llama_worker("w", fake), fake)]
    state = tmp_path / "gateway-state.json"
    state.write_text('{"drained":{"w":')
    try:
        runtime = build(tmp_path, workers, state_path=state)
    except ValueError:
        assert not fake.requests
    else:
        result = runtime.complete(chat())
        pytest.fail(f"accepted truncated state, status={result['status']}, calls={len(fake.requests)}")

    state.write_text("{}")
    assert build(tmp_path, workers, state_path=state).complete(chat())["status"] == "ok"
    assert len(fake.requests) == 1


def test_two_concurrent_worker_drains_survive_restart(fakes, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    workers = [(llama_worker(name, fake), fake) for name, fake in zip(("a", "b"), (fakes(), fakes()))]
    state = tmp_path / "state.json"
    runtime = build(tmp_path, workers, state_path=state)
    barrier = threading.Barrier(2)

    def drain(name):
        barrier.wait(timeout=2)
        return runtime.drain(name)["status"]

    with ThreadPoolExecutor(2) as executor:
        assert list(executor.map(drain, ["a", "b"])) == ["drained", "drained"]
    assert set(build(tmp_path, workers, state_path=state).admission.drained()) == {"a", "b"}


def test_shutdown_while_counting_prompt(fakes, tmp_path, monkeypatch):
    fake = fakes()
    runtime = build(tmp_path, [(llama_worker("w", fake), fake)])

    def count(request):
        runtime.begin_shutdown()
        assert not runtime.wait_idle(0)
        return 10

    monkeypatch.setattr(runtime.capacity.engines["w"], "count_prompt", count)
    assert runtime.complete(chat())["http_status"] == 503
    assert not fake.requests and runtime.inflight_count() == 0


def test_waiting_request_rechecks_health(fakes, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    fake = fakes(slots=1)
    runtime = build(tmp_path, [(llama_worker("w", fake), fake)])
    admission = runtime.admission
    admission.acquire(admission.new_ticket("default"), lambda: ["w"])
    waiting = threading.Event()
    wait = admission._cond.wait

    def signal_wait(timeout):
        waiting.set()
        return wait(timeout)

    monkeypatch.setattr(admission._cond, "wait", signal_wait)
    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(runtime.complete, chat())
        try:
            assert waiting.wait(2)
            runtime.registry.update_health("w", False)
        finally:
            admission.release("w", ok=None)
        assert future.result(timeout=2)["status"] != "ok"
    assert not fake.requests


def test_disjoint_waiter_can_use_idle_worker():
    from concurrent.futures import ThreadPoolExecutor

    admission = AdmissionController(max_wait_seconds=3)
    admission.acquire(admission.new_ticket("p"), lambda: ["busy"])
    waiting = threading.Event()

    def eligible():
        waiting.set()
        return ["busy"]

    with ThreadPoolExecutor(1) as executor:
        first = executor.submit(admission.acquire, admission.new_ticket("p"), eligible)
        try:
            assert waiting.wait(1)
            ticket = admission.new_ticket("p", priority="background", max_wait_seconds=0.3)
            assert admission.acquire(ticket, lambda: ["busy", "idle"]) == "idle"
            admission.release("idle", ok=None)
        finally:
            admission.release("busy", ok=None)
        assert first.result(timeout=1) == "busy"
        admission.release("busy", ok=None)


@pytest.mark.parametrize("cancelled", [True, False])
def test_provider_send_enforces_budget(monkeypatch, cancelled):
    from unittest.mock import Mock
    from orchestrator_runtime.stream_adapter import RequestCancelled

    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    response.read.side_effect = lambda: time.sleep(0.06) or b"ok"
    monkeypatch.setattr("http.client.HTTPConnection", lambda *args, **kwargs: connection)
    cancel = threading.Event()
    if cancelled:
        cancel.set()
    adapter = OpenAIProviderAdapter("http://localhost", "")
    with pytest.raises(RequestCancelled if cancelled else TimeoutError):
        adapter._send("/chat", b"{}", {}, 0.02, cancel)
    if cancelled:
        connection.request.assert_not_called()


@pytest.mark.parametrize("outcome", ["cancel", "deadline", "active"])
def test_provider_rechecks_budget_after_connection_setup(monkeypatch, outcome: str) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock
    from orchestrator_runtime import stream_adapter

    cancel = threading.Event()
    connection = Mock()
    connection.getresponse.return_value.status = 200
    connection.getresponse.return_value.read.return_value = b"ok"
    clock = [0.0]

    def connect(*args, **kwargs):
        if outcome == "cancel":
            cancel.set()
        elif outcome == "deadline":
            clock[0] = 1.0
        return connection

    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr("http.client.HTTPConnection", connect)
    adapter = OpenAIProviderAdapter("http://localhost", "")
    if outcome == "active":
        assert adapter._send("/chat", b"{}", {}, 1.0, cancel) == (200, b"ok")
        connection.request.assert_called_once()
    else:
        with pytest.raises(stream_adapter.RequestCancelled if outcome == "cancel" else TimeoutError):
            adapter._send("/chat", b"{}", {}, 1.0, cancel)
        connection.request.assert_not_called()
    connection.close.assert_called_once()


@pytest.mark.parametrize("failed_index", [0, 1])
def test_unexpected_listener_exit_runs_cleanup_and_fails(failed_index: int) -> None:
    script = """
import sys
from threading import Event
from orchestrator_gateway.__main__ import serve_until_stopped
from types import SimpleNamespace

started, stopped = Event(), Event()

def survivor():
    started.set()
    assert stopped.wait(3)
    print("peer stopped")

def cleanup():
    print("cleanup")
    stopped.set()

listeners = [SimpleNamespace(serve_forever=survivor)]
listeners.insert(int(sys.argv[1]), SimpleNamespace(serve_forever=lambda: started.wait(2)))
serve_until_stopped(listeners, cleanup, poll_seconds=.01)
"""
    result = subprocess.run([sys.executable, "-c", script, str(failed_index)],
                            capture_output=True, text=True, timeout=6)
    assert result.stdout.splitlines() == ["cleanup", "peer stopped"]
    assert "terminated unexpectedly" in result.stderr
    assert result.returncode == 1


def test_sync_listener_limits_match(monkeypatch, tmp_path):
    from unittest.mock import Mock
    from orchestrator_gateway import __main__ as gateway

    monkeypatch.setenv("ORCHESTRATOR_SERVER_ENGINE", "sync")
    monkeypatch.setenv("ORCHESTRATOR_REMOTE_HOST", "192.0.2.1")
    monkeypatch.setenv("ORCHESTRATOR_TLS_CERT", "fixture")
    monkeypatch.setenv("ORCHESTRATOR_TLS_KEY", "fixture")
    monkeypatch.setenv("ORCHESTRATOR_MAX_BODY_BYTES", "2500000")
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_PATH", str(tmp_path / "events"))
    monkeypatch.setattr(gateway, "worker_records", lambda: [])
    for name in ("MetricsRegistry", "HealthManager", "OrchestratorRuntime", "GatewayServer", "create_gateway",
                 "serve_until_stopped", "load_clients"):
        monkeypatch.setattr(gateway, name, Mock())
    monkeypatch.setattr(gateway.ssl, "SSLContext", Mock())
    with pytest.raises(SystemExit) as exit_info:
        gateway.main()
    assert exit_info.value.code == 0
    assert [(call.kwargs["listener"], call.kwargs.get("max_body_bytes"))
            for call in gateway.create_gateway.call_args_list] == [("local", 2500000), ("remote", 2500000)]


def test_shutdown_during_planning_prevents_dispatch_without_forced_cancel(fakes, tmp_path, monkeypatch):
    fake = fakes()
    runtime = build(tmp_path, [(llama_worker("w", fake), fake)])
    counts = []

    def count(request):
        counts.append(runtime.inflight_count())
        runtime.begin_shutdown()
        return 10

    monkeypatch.setattr(runtime.capacity.engines["w"], "count_prompt", count)
    result = runtime.complete(chat())
    assert not fake.requests
    assert result.get("failure_class") == "gateway_restarting"
    assert counts == [1]
    assert runtime.inflight_count() == runtime.admission.inflight("w") == 0


def test_shutdown_tracks_validation_and_charging(fakes, tmp_path, monkeypatch):
    fake = fakes()
    runtime = build(tmp_path, [(llama_worker("w", fake), fake)])
    client = Client("c", token_digest("fixture"), frozenset({"workload"}))
    runtime.clients = ClientRegistry([client])
    charge = runtime.clients.charge_tokens
    seen = []

    def validate(output):
        runtime.begin_shutdown()
        seen.append(("validation", runtime.inflight_count()))
        return True

    def record(*args, **kwargs):
        seen.append(("charge", runtime.inflight_count()))
        return charge(*args, **kwargs)

    runtime.validator = validate
    monkeypatch.setattr(runtime.clients, "charge_tokens", record)
    assert runtime.complete(chat(), client=client)["status"] == "ok"
    assert seen == [("validation", 1), ("charge", 1)]
    assert runtime.inflight_count() == 0


@pytest.fixture
def shadow_gateway(fakes, tmp_path):
    prod, cand = fakes(alias="P"), fakes(alias="C")
    routes = [{"id": "default", "match": {}, "pool": "lead", "shadow": {"pool": "cand", "percent": 100}}]
    runtime = build(tmp_path, [(llama_worker("p", prod), prod),
                               (llama_worker("c", cand, pool="cand", role="candidate"), cand)], routes=routes)
    try:
        yield runtime, cand
    finally:
        runtime._shadow_executor.shutdown(wait=True)


def test_shadow_shutdown_race_preserves_primary(shadow_gateway, monkeypatch):
    runtime, cand = shadow_gateway
    submit = runtime._shadow_executor.submit

    def racing_submit(task):
        runtime.begin_shutdown()
        return submit(task)

    monkeypatch.setattr(runtime._shadow_executor, "submit", racing_submit)
    assert runtime.complete(chat())["status"] == "ok"
    assert not cand.requests
    assert runtime.inflight_count() == 0
    assert runtime.metrics.shadow_comparisons_total.get(pool="cand", result="error") == 1
    for _ in range(2):
        assert runtime._shadow_slots.acquire(blocking=False)
    runtime._shadow_slots.release(2)


def test_shadow_stream_replays_without_callbacks(shadow_gateway):
    runtime, cand = shadow_gateway
    chunks = []
    result = runtime.complete(chat(stream=True, stream_options={"include_usage": True}),
                              on_stream_start=lambda meta: None, on_stream_chunk=chunks.append)
    runtime._shadow_executor.shutdown(wait=True)
    assert result["status"] == "ok" and chunks
    replay, = cand.requests
    assert not replay["stream"] and "stream_options" not in replay
    assert any(row["event"] == "shadow_compared" for row in runtime.evidence.records())


@pytest.mark.parametrize("change", ["none", "arguments", "finish"])
def test_shadow_comparison_identity(shadow_gateway, change):
    from unittest.mock import Mock

    runtime, _ = shadow_gateway

    def output(call_id, arg, finish):
        return {"content": "same", "provider_finish_reason": finish, "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": "read", "arguments": json.dumps({"x": arg})}}]}

    runtime.adapters["p"].complete = Mock(return_value=output("one", 1, "tool_calls"))
    finish = "length" if change == "finish" else "tool_calls"
    runtime.adapters["c"].complete = Mock(return_value=output("two", 2 if change == "arguments" else 1, finish))
    assert runtime.complete(chat())["status"] == "ok"
    runtime._shadow_executor.shutdown(wait=True)
    row, = [r for r in runtime.evidence.records() if r["event"] == "shadow_compared"]
    assert runtime.metrics.shadow_comparisons_total.get(pool="cand", result="identical") == int(change == "none")
    assert (row["primary_hash"] == row["shadow_hash"]) == (change == "none")
    assert row["primary_finish"] == "tool_calls" and row["shadow_finish"] == finish
    assert row["tool_call_names_equal"]


def test_shadow_busy_worker_never_queues(shadow_gateway, monkeypatch):
    runtime, cand = shadow_gateway
    admission = runtime.admission
    admission.set_slots("c", 1)
    admission.acquire(admission.new_ticket("cand"), lambda: ["c"])
    waits = []
    original = admission._cond.wait

    def observe(timeout):
        waits.append(timeout)
        return original(timeout)

    monkeypatch.setattr(admission._cond, "wait", observe)
    admission.max_wait_seconds = .1
    try:
        assert runtime.complete(chat())["status"] == "ok"
        runtime._shadow_executor.shutdown(wait=True)
        assert not waits and not cand.requests
        assert runtime.metrics.shadow_comparisons_total.get(pool="cand", result="no_capacity") == 1
    finally:
        admission.release("c", ok=None)


def test_shadow_executor_saturation_and_shutdown(shadow_gateway, monkeypatch):
    from unittest.mock import Mock

    runtime, _ = shadow_gateway
    runtime.admission.set_slots("c", 4)
    ready = threading.Barrier(3, timeout=3)
    release = threading.Event()
    cancellations = []

    def block(*args, cancel=None):
        cancellations.append(cancel)
        ready.wait()
        release.wait(4)
        return {"content": "ok"}

    monkeypatch.setattr(runtime.adapters["c"], "complete", block)
    submit = Mock(wraps=runtime._shadow_executor.submit)
    monkeypatch.setattr(runtime._shadow_executor, "submit", submit)
    try:
        for _ in range(2):
            assert runtime.complete(chat())["status"] == "ok"
        ready.wait()
        assert runtime.complete(chat())["status"] == "ok"
        assert submit.call_count == 2
        assert runtime.inflight_count() == 2
        runtime.begin_shutdown()
        assert not runtime.wait_idle(0)
        assert all(event.is_set() for event in cancellations)
    finally:
        release.set()
        runtime._shadow_executor.shutdown(wait=True)
    assert runtime.inflight_count() == runtime.admission.inflight("c") == 0


def test_repeated_shadow_timeouts_cannot_restore_capacity(shadow_gateway, monkeypatch):
    from unittest.mock import Mock

    runtime, _ = shadow_gateway
    admission = runtime.admission
    admission.set_slots("c", 4)
    admission.acquire(admission.new_ticket("cand"), lambda: ["c"])
    admission.release("c", ok=False)
    adapter = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(runtime.adapters["c"], "complete", adapter)
    submit = runtime._shadow_executor.submit

    def synchronous(task):
        future = submit(task)
        future.result(timeout=2)
        return future

    monkeypatch.setattr(runtime._shadow_executor, "submit", synchronous)
    for _ in range(admission.aimd_increase_after):
        assert runtime.complete(chat())["status"] == "ok"
    assert adapter.call_count == admission.aimd_increase_after
    assert admission.limit("c") == 1 and admission.inflight("c") == 0


def test_zero_grace_reports_idle_after_last_completion(fakes, tmp_path):
    fake = fakes()
    runtime = build(tmp_path, [(llama_worker("w", fake), fake)])
    assert runtime.complete(chat())["status"] == "ok"
    runtime.begin_shutdown()
    assert runtime.wait_idle(0)


@pytest.mark.parametrize("action", ["drain", "undrain"])
def test_failed_publication_and_newer_reactivation(fakes, tmp_path, monkeypatch, action):
    workers = []
    for name in ("w", "other"):
        fake = fakes()
        workers.append((llama_worker(name, fake), fake))
    state = tmp_path / "gateway-state.json"
    state.write_text('{"drained": {}}')
    old = build(tmp_path, workers, state_path=state)
    if action == "undrain":
        assert old.drain("w")["status"] == "drained"
    before = state.read_bytes()
    replace = Path.replace

    def fail(path, target):
        if target == state:
            raise OSError("publication failed")
        return replace(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail)
        assert getattr(old, action)("w")["http_status"] == 503
    assert state.read_bytes() == before
    assert "w" in old.admission.drained()
    old.admission.drain("other")
    newer = build(tmp_path, workers, state_path=state)
    assert newer.drain("w")["status"] == "drained"
    assert newer.undrain("w")["status"] == "active"
    old.begin_shutdown()
    assert old.save_state()
    assert old.save_state()
    restored = build(tmp_path, workers, state_path=state)
    assert restored.admission.drained() == {"other": old.admission.drained()["other"]}


@pytest.mark.parametrize("output", [
    {"content": "text", "provider_finish_reason": "unknown"},
    {"content": "  \n", "provider_finish_reason": "stop"},
    {"content": "text", "provider_finish_reason": "tool_calls"},
    {"tool_calls": [{}]},
    {"content": {"invalid": True}},
])
def test_malformed_shadow_fails_before_release(shadow_gateway, output):
    from unittest.mock import Mock

    runtime, _ = shadow_gateway
    runtime.admission.set_slots("c", 2)
    runtime.adapters["c"].complete = Mock(return_value=output)
    assert runtime.complete(chat())["status"] == "ok"
    runtime._shadow_executor.shutdown(wait=True)
    assert runtime.admission.inflight("c") == 0
    assert runtime.admission.limit("c") == 1
    assert runtime.metrics.shadow_comparisons_total.get(pool="cand", result="error") == 1
    assert not any(row["event"] == "shadow_compared" for row in runtime.evidence.records())


@pytest.mark.parametrize("outcome", ["cancel", "deadline", "close_error"])
def test_provider_close_error_preserves_terminal_outcome(monkeypatch, outcome):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from orchestrator_runtime import stream_adapter

    clock = [0.0]
    cancel = threading.Event()
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = b"ok"

    def close():
        if outcome == "cancel":
            cancel.set()
        elif outcome == "deadline":
            clock[0] = 2.0
        raise OSError("connection cleanup failed")

    connection.close.side_effect = close
    monkeypatch.setattr(stream_adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr("http.client.HTTPConnection", lambda *args, **kwargs: connection)
    expected = {"cancel": stream_adapter.RequestCancelled, "deadline": TimeoutError, "close_error": OSError}
    with pytest.raises(expected[outcome]) as exc:
        OpenAIProviderAdapter("http://localhost", "")._send("/chat", b"{}", {}, 1.0, cancel)
    assert type(exc.value) is expected[outcome]
    connection.close.assert_called_once()


@pytest.mark.parametrize("during_count", ["drain", "shutdown", "stable"])
def test_shadow_replan_dispatch_boundary(shadow_gateway, monkeypatch, during_count):
    from dataclasses import replace
    from unittest.mock import Mock

    runtime, _ = shadow_gateway
    admission = runtime.admission
    acquire = admission.acquire
    state = runtime.capacity.state
    adapter = Mock(return_value={"content": "ok"})
    monkeypatch.setattr(runtime.adapters["c"], "complete", adapter)

    def grant(*args, **kwargs):
        worker = acquire(*args, **kwargs)
        if worker == "c":
            reduced = replace(state("c"), ctx_per_slot=512, limits_version="reduced")
            monkeypatch.setattr(runtime.capacity, "state", lambda key: reduced if key == "c" else state(key))

            def count(request):
                if during_count == "drain":
                    admission.drain("c")
                elif during_count == "shutdown":
                    runtime.begin_shutdown()
                return 32

            monkeypatch.setattr(runtime.capacity.engines["c"], "count_prompt", count)
        return worker

    monkeypatch.setattr(admission, "acquire", grant)
    assert runtime.complete(chat(max_tokens=8192))["status"] == "ok"
    runtime._shadow_executor.shutdown(wait=True)
    assert admission.inflight("c") == 0
    if during_count == "stable":
        adapter.assert_called_once()
        assert 0 < adapter.call_args.args[0]["max_tokens"] <= 480
    else:
        adapter.assert_not_called()
