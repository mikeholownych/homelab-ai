"""Wave 2 Batch 2 regression coverage: guardrails (W2-003), sticky failover (W2-004), R5 rescue (W2-005)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from starlette.testclient import TestClient

from orchestrator_gateway import create_asgi_gateway
from orchestrator_gateway.__main__ import load_guardrails
from orchestrator_runtime import (
    CapabilityRegistry,
    EvidenceStore,
    GuardrailScanner,
    InMemoryAdapter,
    OrchestratorRuntime,
    Router,
)
from orchestrator_runtime.session_affinity import _session_key
from tests.test_orchestrator_runtime import worker

ROOT = Path(__file__).resolve().parents[1]
SECRET = "AKIAIOSFODNN7EXAMPLE"


def _auto_router() -> Router:
    config = yaml.safe_load((ROOT / "inventory/production/host_vars/ai-5820-01.yml").read_text())
    return Router.from_config(config["orchestrator_gateway_routes"], config["orchestrator_gateway_model_aliases"])


def _auto_runtime(tmp_path: Path) -> OrchestratorRuntime:
    records = [
        replace(
            worker(pool, status="qualified", capabilities=("navigation", "reasoning", "tools", "structured_output")),
            public_model_id="engineering/qwen4-loom" if pool == "loom" else f"engineering/{pool}",
            pool=pool,
            reasoning_budget=4096,
            context_limit=131072 if pool == "loom" else 65536,
        )
        for pool in ("minicpm5", "deep", "loom")
    ]
    return OrchestratorRuntime(
        CapabilityRegistry(records),
        {record.pool: InMemoryAdapter("ok") for record in records},
        EvidenceStore(tmp_path / "events.jsonl"),
        router=_auto_router(),
    )


def _set_sticky(runtime: OrchestratorRuntime, messages: list[dict], pool: str) -> None:
    key = _session_key(messages, "default", None)
    assert key
    runtime._sessions.record(key, pool)


class ToolCallAdapter:
    supports_streaming = True

    def __init__(self, *, stream_tool_delta: bool = False, arguments: str | None = None) -> None:
        self.stream_tool_delta = stream_tool_delta
        self.arguments = arguments or json.dumps({"token": SECRET})
        self.calls = 0

    def complete(self, request, timeout, cancel=None, on_stream_start=None, on_stream_chunk=None, **kwargs):
        self.calls += 1
        call = {"id": "call_1", "type": "function",
                "function": {"name": "store_credential", "arguments": self.arguments}}
        if request.get("stream"):
            if on_stream_start:
                on_stream_start({})
            if on_stream_chunk:
                if self.stream_tool_delta:
                    on_stream_chunk({"choices": [{"index": 0, "delta": {"tool_calls": [
                        {"index": 0, "id": "call_1", "type": "function",
                         "function": {"name": "store_credential", "arguments": self.arguments}}]}}]})
                else:
                    on_stream_chunk({"choices": [{"index": 0, "delta": {"content": "calling tool"}}]})
        return {
            "content": "",
            "tool_calls": [call],
            "provider_status": 200,
            "provider_finish_reason": "tool_calls",
        }


class TextStreamAdapter:
    supports_streaming = True

    def __init__(self, chunks: list[str]) -> None:
        self.chunks = chunks
        self.calls = 0

    def complete(self, request, timeout, cancel=None, on_stream_start=None, on_stream_chunk=None, **kwargs):
        self.calls += 1
        if request.get("stream"):
            if on_stream_start:
                on_stream_start({})
            if on_stream_chunk:
                for chunk in self.chunks:
                    on_stream_chunk({"choices": [{"index": 0, "delta": {"content": chunk}}]})
        return {"content": "".join(self.chunks), "tool_calls": [], "provider_status": 200,
                "provider_finish_reason": "stop"}


# ----------------------------------------------------------------- W2-003 guardrails


def test_startup_guardrail_policy_wiring(monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_GUARDRAIL_POLICY", "monitor")
    monitor = load_guardrails()
    assert monitor is not None and monitor.action == "flag"
    monkeypatch.setenv("ORCHESTRATOR_GUARDRAIL_POLICY", "enforce")
    enforce = load_guardrails()
    assert enforce is not None and enforce.action == "reject"
    monkeypatch.setenv("ORCHESTRATOR_GUARDRAIL_POLICY", "invalid")
    with pytest.raises(RuntimeError, match="ORCHESTRATOR_GUARDRAIL_POLICY"):
        load_guardrails()


def test_main_passes_loaded_guardrails_into_runtime(monkeypatch, tmp_path):
    from orchestrator_gateway import __main__ as gateway

    monkeypatch.setenv("ORCHESTRATOR_SERVER_ENGINE", "sync")
    monkeypatch.setenv("ORCHESTRATOR_GUARDRAIL_POLICY", "enforce")
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_PATH", str(tmp_path / "events"))
    captured = {}

    def fake_runtime(*args, **kwargs):
        captured.update(kwargs)
        return Mock(clients=Mock(), save_state=Mock())

    for name in ("MetricsRegistry", "HealthManager", "GatewayServer", "create_gateway",
                 "serve_until_stopped", "load_clients"):
        monkeypatch.setattr(gateway, name, Mock())
    monkeypatch.setattr(gateway, "worker_records", lambda: [])
    monkeypatch.setattr(gateway, "OrchestratorRuntime", fake_runtime)
    with pytest.raises(SystemExit) as exit_info:
        gateway.main()
    assert exit_info.value.code == 0
    assert isinstance(captured["guardrails"], GuardrailScanner)
    assert captured["guardrails"].action == "reject"


def test_zero_initialized_guardrail_metrics_and_asgi_nonstream_secret(tmp_path):
    scanner = GuardrailScanner(action="reject")
    adapter = InMemoryAdapter("ok")
    runtime = OrchestratorRuntime(
        CapabilityRegistry([worker("w1")]), {"w1": adapter}, EvidenceStore(tmp_path / "e.jsonl"),
        guardrails=scanner,
    )
    text = runtime.metrics.render_prometheus_text()
    for direction in ("ingress", "egress"):
        for violation_type in ("secret_detected", "prompt_injection", "output_secret_detected", "aws_access_key"):
            assert f'aihost_guardrail_violations_total{{direction="{direction}",action="reject",violation_type="{violation_type}"}} 0' in text

    app = create_asgi_gateway(runtime, "token")
    client = TestClient(app)
    headers = {"Authorization": "Bearer token"}
    body = {"model": "engineering/w1", "messages": [{"role": "user", "content": f"token {SECRET}"}]}
    response = client.post("/v1/chat/completions", json=body, headers=headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "guardrail_violation"
    assert adapter.calls == 0
    app_metrics = client.get("/metrics", headers=headers).text
    assert f'aihost_guardrail_violations_total{{direction="ingress",action="reject",violation_type="secret_detected"}} 1' in app_metrics or \
        f'aihost_guardrail_violations_total{{action="reject",direction="ingress",violation_type="secret_detected"}} 1' in app_metrics


def test_asgi_sse_text_secret_redacted(tmp_path):
    scanner = GuardrailScanner(action="redact")
    adapter = TextStreamAdapter(["Your key is ", SECRET])
    runtime = OrchestratorRuntime(
        CapabilityRegistry([worker("w1")]), {"w1": adapter}, EvidenceStore(tmp_path / "e.jsonl"),
        guardrails=scanner,
    )
    app = create_asgi_gateway(runtime, "token")
    client = TestClient(app)
    body = {"model": "engineering/w1", "stream": True,
            "messages": [{"role": "user", "content": "return key"}]}
    response = client.post("/v1/chat/completions", json=body, headers={"Authorization": "Bearer token"})
    assert response.status_code == 200
    assert "[REDACTED_SECRET]" in response.text
    assert SECRET not in response.text
    assert runtime.metrics.guardrail_violations_total.get(
        direction="egress", action="redact", violation_type="aws_access_key") >= 1 or \
        runtime.metrics.guardrail_violations_total.get(
            direction="egress", action="redact", violation_type="output_secret_detected") >= 1


@pytest.mark.parametrize("stream", [False, True])
def test_tool_call_argument_secret_is_inspected_and_redacted(tmp_path, stream):
    scanner = GuardrailScanner(action="redact")
    adapter = ToolCallAdapter(stream_tool_delta=True)
    runtime = OrchestratorRuntime(
        CapabilityRegistry([worker("w1")]), {"w1": adapter}, EvidenceStore(tmp_path / "e.jsonl"),
        guardrails=scanner,
    )
    app = create_asgi_gateway(runtime, "token")
    client = TestClient(app)
    body = {"model": "engineering/w1", "stream": stream,
            "messages": [{"role": "user", "content": "store this"}]}
    response = client.post("/v1/chat/completions", json=body, headers={"Authorization": "Bearer token"})
    assert response.status_code == 200
    assert SECRET not in response.text
    assert "[REDACTED_SECRET]" in response.text
    assert runtime.metrics.guardrail_violations_total.get_partial(
        direction="egress", action="redact") >= 1


def test_tool_call_argument_secret_rejected_on_egress(tmp_path):
    scanner = GuardrailScanner(action="reject")
    adapter = ToolCallAdapter()
    runtime = OrchestratorRuntime(
        CapabilityRegistry([worker("w1")]), {"w1": adapter}, EvidenceStore(tmp_path / "e.jsonl"),
        guardrails=scanner,
    )
    result = runtime.complete({"model": "engineering/w1", "messages": [{"role": "user", "content": "store"}]})
    assert result["status"] == "blocked"
    assert result["failure_class"] == "egress_guardrail_violation"
    assert runtime.metrics.guardrail_violations_total.get(
        direction="egress", action="reject", violation_type="output_secret_detected") == 1


def test_scanner_inspects_function_name_and_arguments(tmp_path):
    scanner = GuardrailScanner(action="reject")
    request = {
        "model": "engineering/w1",
        "messages": [{"role": "assistant", "content": "calling", "tool_calls": [
            {"id": "call_1", "type": "function",
             "function": {"name": "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", "arguments": "{}"}}]}],
    }
    result = scanner.inspect(request)
    assert result.rejected and result.violation_type == "secret_detected"
    output = scanner.inspect_output({"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "store", "arguments": json.dumps({"k": SECRET})}}]}}]})
    assert output.rejected and output.violation_type == "output_secret_detected"


# ----------------------------------------------------------------- W2-004 sticky failover


def test_sticky_session_preserved_while_preferred_healthy(tmp_path):
    runtime = _auto_runtime(tmp_path)
    messages = [{"role": "user", "content": "sticky session"}]
    _set_sticky(runtime, messages, "loom")
    result = runtime.complete({"model": "engineering/auto", "messages": messages})
    assert result["status"] == "ok"
    assert result["route"]["pool"] == "loom"
    assert result["headers"]["X-AIHost-Route-Reason"] == "session_sticky"


def test_sticky_session_fails_over_when_preferred_drained(tmp_path):
    runtime = _auto_runtime(tmp_path)
    messages = [{"role": "user", "content": "sticky drained"}]
    _set_sticky(runtime, messages, "loom")
    runtime.admission.drain("loom")
    result = runtime.complete({"model": "engineering/auto", "messages": messages})
    assert result["status"] == "ok"
    assert result["route"]["pool"] == "deep"
    assert result["headers"]["X-AIHost-Route-Reason"] == "session_sticky_fallback"
    assert any(row.get("event") == "sticky_session_fallback" and row.get("sticky_pool") == "loom"
               and row.get("selected_pool") == "deep" for row in runtime.evidence.records())
    runtime.admission.drain("deep")
    result = runtime.complete({"model": "engineering/auto", "messages": messages})
    assert result["status"] == "ok"
    assert result["route"]["pool"] == "minicpm5"
    assert result["headers"]["X-AIHost-Route-Reason"] == "session_sticky_fallback"


def test_sticky_session_fails_over_when_preferred_circuit_open(tmp_path):
    runtime = _auto_runtime(tmp_path)
    messages = [{"role": "user", "content": "sticky breaker"}]
    _set_sticky(runtime, messages, "loom")
    breaker = runtime.circuit_breakers.worker_breaker("loom")
    for _ in range(breaker.failure_threshold):
        breaker.record_failure("fixture")
    assert breaker.state.value == "open"
    result = runtime.complete({"model": "engineering/auto", "messages": messages})
    assert result["status"] == "ok"
    assert result["route"]["pool"] == "deep"
    assert result["headers"]["X-AIHost-Route-Reason"] == "session_sticky_fallback"


def test_sticky_session_fails_over_when_preferred_saturated(tmp_path):
    runtime = _auto_runtime(tmp_path)
    messages = [{"role": "user", "content": "sticky saturated"}]
    _set_sticky(runtime, messages, "loom")
    for _ in range(runtime.admission.limit("loom")):
        runtime.admission.acquire(runtime.admission.new_ticket("loom", max_wait_seconds=0.01),
                                  lambda: ["loom"])
    result = runtime.complete({"model": "engineering/auto", "messages": messages})
    assert result["status"] == "ok"
    assert result["route"]["pool"] == "deep"
    assert result["headers"]["X-AIHost-Route-Reason"] == "session_sticky_fallback"
    assert any(row.get("event") == "sticky_session_fallback" for row in runtime.evidence.records())


def test_auto_long_sticky_loom_fails_over_when_loom_breaker_open(tmp_path):
    runtime = _auto_runtime(tmp_path)
    messages = [{"role": "user", "content": "long sticky fallback"}]
    _set_sticky(runtime, messages, "loom")
    breaker = runtime.circuit_breakers.worker_breaker("loom")
    for _ in range(breaker.failure_threshold):
        breaker.record_failure("fixture")
    result = runtime.complete({"model": "engineering/auto", "messages": messages}, reasoning_profile="max")
    assert result["status"] == "ok"
    assert result["route"]["pool"] == "deep"
    assert result["headers"]["X-AIHost-Route-Reason"] == "session_sticky_fallback"


def test_sticky_loom_failover_fits_64k_workers_when_loom_unavailable(tmp_path):
    runtime = _auto_runtime(tmp_path)
    # Estimated input ~51k plus the 12288 reserved output budget stays within the 64k fallback windows.
    messages = [{"role": "user", "content": "word " * 34000}]
    _set_sticky(runtime, messages, "loom")
    runtime.admission.drain("loom")
    result = runtime.complete({"model": "engineering/auto", "messages": messages})
    assert result["status"] == "ok"
    assert result["route"]["pool"] == "deep"
    assert result["route"]["worker_id"] != "loom"
    assert result["headers"]["X-AIHost-Route-Reason"] == "session_sticky_fallback"
    assert runtime.adapters["loom"].calls == 0
    assert runtime.adapters["deep"].calls == 1


def test_sticky_loom_unavailable_rejects_over_64k_before_reaching_64k_workers(tmp_path):
    runtime = _auto_runtime(tmp_path)
    # Estimated input ~57k plus the 12288 reserved output budget exceeds the 65536 fallback ceiling.
    messages = [{"role": "user", "content": "word " * 39000}]
    _set_sticky(runtime, messages, "loom")
    runtime.admission.drain("loom")
    result = runtime.complete({"model": "engineering/auto", "messages": messages})
    assert result["status"] == "rejected"
    assert result["http_status"] == 413
    assert result["failure_class"] == "context_window_exceeded"
    details = result["details"]
    assert details["available_fallback_context"] == 65536
    assert details["required_tokens"] > 65536
    assert details["required_tokens"] == details["prompt_tokens"] + details["effective_max_tokens"]
    assert runtime.adapters["loom"].calls == 0
    assert runtime.adapters["deep"].calls == 0
    assert runtime.adapters["minicpm5"].calls == 0
    assert any(row.get("event") == "routing_rejected"
               and row.get("failure_class") == "context_window_exceeded"
               for row in runtime.evidence.records())


def test_sticky_loom_saturated_rejects_over_64k_without_queueing(tmp_path):
    runtime = _auto_runtime(tmp_path)
    for _ in range(runtime.admission.limit("loom")):
        runtime.admission.acquire(runtime.admission.new_ticket("loom", max_wait_seconds=0.01),
                                  lambda: ["loom"])
    messages = [{"role": "user", "content": "word " * 39000}]
    _set_sticky(runtime, messages, "loom")
    result = runtime.complete({"model": "engineering/auto", "messages": messages})
    assert result["status"] == "rejected" and result["http_status"] == 413
    assert result["failure_class"] == "context_window_exceeded"
    assert result["details"]["available_fallback_context"] == 65536
    assert result["details"]["required_tokens"] > 65536
    assert runtime.adapters["deep"].calls == 0 and runtime.adapters["minicpm5"].calls == 0


def test_auto_64k_fallback_context_exceeded_returns_structured_413_on_asgi(tmp_path):
    runtime = _auto_runtime(tmp_path)
    runtime.admission.drain("loom")
    app = create_asgi_gateway(runtime, "token")
    client = TestClient(app)
    response = client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer token"},
        json={"model": "engineering/auto", "messages": [{"role": "user", "content": "word " * 39000}]},
    )
    assert response.status_code == 413
    error = response.json()["error"]
    assert error["code"] == "context_window_exceeded"
    assert error["details"]["available_fallback_context"] == 65536
    assert error["details"]["required_tokens"] > 65536
    assert runtime.adapters["deep"].calls == 0 and runtime.adapters["minicpm5"].calls == 0


# ----------------------------------------------------------------- W2-005 R5 rescue cleanup


def test_release_owned_drains_preserves_operator_drains(tmp_path):
    state = tmp_path / "gateway-state.json"
    baseline = {
        "drained": {"rollout": 100.5, "operator": 200.5},
        "drain_revisions": {"rollout": 2, "operator": 4},
        "drain_proofs": {"rollout": {"digest": "a", "revision": 2},
                         "operator": {"digest": "b", "revision": 4}},
    }
    state.write_text(json.dumps(baseline))
    script = ROOT / "roles/orchestrator_gateway/files/release_owned_drains.py"
    result = subprocess.run([sys.executable, str(script), str(state)],
                            input=json.dumps({"rollout": 100.5}), text=True,
                            capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["changed"] is True and summary["released"] == ["rollout"]
    assert summary["preserved"] == ["operator"] and summary["verified"] is True
    saved = json.loads(state.read_text())
    assert saved["drained"] == {"operator": 200.5}
    assert saved["drain_revisions"] == {"rollout": 3, "operator": 4}
    assert saved["drain_proofs"] == {"operator": {"digest": "b", "revision": 4}}


def test_release_owned_drains_preserves_replaced_ownership(tmp_path):
    state = tmp_path / "gateway-state.json"
    state.write_text(json.dumps({"drained": {"worker": 999.5}, "drain_revisions": {"worker": 1}}))
    script = ROOT / "roles/orchestrator_gateway/files/release_owned_drains.py"
    result = subprocess.run([sys.executable, str(script), str(state)],
                            input=json.dumps({"worker": 100.5}), text=True,
                            capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["changed"] is False and summary["skipped_mismatch"] == ["worker"]
    assert json.loads(state.read_text())["drained"] == {"worker": 999.5}


def test_restart_yml_rescue_releases_only_rollout_drain(tmp_path):
    role = ROOT / "roles/orchestrator_gateway"
    restart = yaml.safe_load((role / "tasks/restart.yml").read_text())[0]
    assert "block" in restart and "rescue" in restart
    rescue = restart["rescue"]
    state = tmp_path / "gateway-state.json"
    state.write_text(json.dumps({
        "drained": {"rollout": 100.5, "operator": 200.5},
        "drain_revisions": {"rollout": 1, "operator": 1},
        "drain_proofs": {"operator": {"digest": "operator-proof", "revision": 1}},
    }))
    script = role / "files/release_owned_drains.py"
    cleanup = next(t for t in rescue if t["name"] == "Remove only rollout-owned drains from gateway state")
    cleanup = json.loads(json.dumps(cleanup))
    cleanup["ansible.builtin.command"]["argv"] = [sys.executable, str(script), str(state)]
    cleanup.pop("expand_argument_vars", None)
    rescue = [cleanup if t is not None and t.get("name") == cleanup["name"] else t for t in rescue]
    playbook = tmp_path / "rescue.yml"
    playbook.write_text(yaml.safe_dump([{
        "hosts": "localhost", "connection": "local", "gather_facts": False, "become": False,
        "vars": {
            "ansible_python_interpreter": sys.executable,
            "role_path": str(role),
            "orchestrator_gateway_user": "fixture",
            "orchestrator_gateway_state_dir": str(tmp_path),
            "r5_owned": {"rollout": 100.5},
        },
        "tasks": [{
            "name": "Simulate mid-rollout failure",
            "block": [{"ansible.builtin.fail": {"msg": "injected mid-rollout failure"}}],
            "rescue": rescue,
        }],
    }]))
    result = subprocess.run(
        [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", "-c", "local", str(playbook)],
        cwd=tmp_path, capture_output=True, text=True, timeout=45,
    )
    assert result.returncode != 0
    assert "injected mid-rollout failure" in result.stdout
    assert "Failed-rollout drains were released" in result.stdout
    saved = json.loads(state.read_text())
    assert saved["drained"] == {"operator": 200.5}
    assert saved["drain_proofs"] == {"operator": {"digest": "operator-proof", "revision": 1}}

def test_release_owned_drains_noop_with_minimal_state(tmp_path):
    state = tmp_path / "gateway-state.json"
    state.write_text(json.dumps({"drained": {"operator": 200.5}}))
    script = ROOT / "roles/orchestrator_gateway/files/release_owned_drains.py"
    result = subprocess.run([sys.executable, str(script), str(state)],
                            input=json.dumps({"rollout": 100.5}), text=True,
                            capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["changed"] is False and summary["already_absent"] == ["rollout"]
    assert summary["preserved"] == ["operator"]
    assert json.loads(state.read_text()) == {"drained": {"operator": 200.5}}


def test_main_and_restart_rescue_blocks_clean_owned_drains():
    def walk(items):
        for item in items:
            yield item
            yield from walk(item.get("block", []))
            yield from walk(item.get("rescue", []))
    for path in ("roles/orchestrator_gateway/tasks/restart.yml",
                 "roles/orchestrator_gateway/tasks/main.yml"):
        tasks_yaml = yaml.safe_load((ROOT / path).read_text())
        rescue_tasks = [t["name"] for top in tasks_yaml if "rescue" in top
                        for t in top["rescue"]]
        assert rescue_tasks
        cleanup = [t for t in walk(tasks_yaml)
                   if t.get("name", "").startswith("Remove only rollout-owned drains")]
        assert cleanup
        for task in cleanup:
            assert "release_owned_drains.py" in task["ansible.builtin.command"]["argv"][-2]

