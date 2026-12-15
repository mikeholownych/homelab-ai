import hashlib
import json
import tempfile
import time
from pathlib import Path
from dataclasses import replace

import pytest

from orchestrator_runtime.clients import Client, ClientRegistry, token_digest
from orchestrator_runtime.guardrails import GuardrailScanner
from orchestrator_runtime.metrics import MetricsRegistry
from orchestrator_runtime.routing import RouteRule, Router
from orchestrator_runtime import CapabilityRegistry, EvidenceStore, InMemoryAdapter
from tests.test_orchestrator_runtime import worker
from orchestrator_runtime.runtime import OrchestratorRuntime


def test_batched_client_state_persistence(tmp_path: Path):
    state_file = tmp_path / "client-usage.json"
    client = Client(
        client_id="corp-client",
        token_sha256=token_digest("test-secret-token"),
        scopes=frozenset({"workload"}),
        tokens_per_day=50_000,
    )
    registry = ClientRegistry([client], state_path=state_file)
    registry.flush_interval_seconds = 60.0  # long flush interval

    # Charge tokens without sync
    registry.charge_tokens(client, 1500)
    assert not state_file.exists()  # Batched in-memory, disk write postponed!

    # Force save state (e.g. on shutdown)
    registry.save_state(force=True)
    assert state_file.exists()
    data = json.loads(state_file.read_text(encoding="utf-8"))
    assert data["usage"]["corp-client"]["tokens_today"] == 1500


def test_client_reload_from_file_preserves_usage(tmp_path: Path):
    state_file = tmp_path / "client-usage.json"
    clients_file = tmp_path / "clients.json"

    token_a = "secret-token-a"
    token_b = "secret-token-b"

    initial_config = {
        "clients": [
            {
                "client_id": "client-a",
                "token_sha256": token_digest(token_a),
                "scopes": ["workload"],
                "quota": {"tokens_per_day": 10_000},
            }
        ]
    }
    clients_file.write_text(json.dumps(initial_config), encoding="utf-8")

    registry = ClientRegistry.from_file(clients_file, state_path=state_file)
    authenticated = registry.authenticate(f"Bearer {token_a}")
    assert authenticated is not None
    assert authenticated.client_id == "client-a"

    # Accrue usage
    registry.charge_tokens(authenticated, 2500, sync=True)
    assert registry.usage("client-a")["tokens_today"] == 2500

    # Hot reload with client-b added
    updated_config = {
        "clients": [
            {
                "client_id": "client-a",
                "token_sha256": token_digest(token_a),
                "scopes": ["workload"],
                "quota": {"tokens_per_day": 20_000},
            },
            {
                "client_id": "client-b",
                "token_sha256": token_digest(token_b),
                "scopes": ["workload"],
                "quota": {"tokens_per_day": 5_000},
            },
        ]
    }
    clients_file.write_text(json.dumps(updated_config), encoding="utf-8")
    registry.reload_from_file(clients_file)

    # Verify client-b is now recognized and client-a preserved its usage
    assert registry.authenticate(f"Bearer {token_b}") is not None
    assert registry.usage("client-a")["tokens_today"] == 2500


def test_router_update_rules_preserves_latency_tracker():
    rule1 = RouteRule("default", "lead")
    router = Router([rule1])
    router.latency_tracker.record("worker-1", "lead", 0.045)
    assert router.latency_tracker.worker_duration("worker-1") == pytest.approx(0.045)

    # Hot-update rules
    rule2 = RouteRule("fallback-rule", "deep")
    router.update_rules([rule2])
    assert len(router.rules) == 1
    assert router.rules[0].pool == "deep"
    # Latency history is preserved
    assert router.latency_tracker.worker_duration("worker-1") == pytest.approx(0.045)


def test_egress_output_dlp_reject():
    scanner = GuardrailScanner(action="reject", detect_secrets=True)
    res = scanner.inspect_output({
        "choices": [{
            "message": {
                "role": "assistant",
                "content": "Here is the key you requested: AKIAIOSFODNN7EXAMPLE",
            }
        }]
    })
    assert res.rejected is True
    assert res.violation_type == "output_secret_detected"
    assert "aws_access_key" in res.detected_patterns


def test_egress_output_dlp_redact():
    scanner = GuardrailScanner(action="redact", detect_secrets=True)
    raw = {
        "choices": [{
            "message": {
                "role": "assistant",
                "content": "Use secret ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 in header",
            }
        }]
    }
    res = scanner.inspect_output(raw)
    assert res.redacted is True
    assert "github_pat" in res.detected_patterns
    redacted_content = res.sanitized_request["choices"][0]["message"]["content"]
    assert "[REDACTED_SECRET]" in redacted_content
    assert "ghp_" not in redacted_content


def test_egress_output_dlp_flag():
    scanner = GuardrailScanner(action="flag", detect_secrets=True)
    raw = {
        "choices": [{
            "message": {
                "role": "assistant",
                "content": "Secret is AKIAIOSFODNN7EXAMPLE",
            }
        }]
    }
    res = scanner.inspect_output(raw)
    assert res.flagged is True
    assert res.rejected is False
    assert res.redacted is False
    assert "aws_access_key" in res.detected_patterns


@pytest.fixture
def reload_runtime(tmp_path, monkeypatch):
    return _make_reload_runtime(tmp_path, monkeypatch)


def _make_reload_runtime(tmp_path, monkeypatch):
    clients_file = tmp_path / "clients.json"
    token_a = "token-a"
    clients_file.write_text(json.dumps({
        "clients": [{
            "client_id": "c-a",
            "token_sha256": token_digest(token_a),
            "scopes": ["workload"],
        }]
    }), encoding="utf-8")

    monkeypatch.setenv("ORCHESTRATOR_CLIENTS_FILE", str(clients_file))
    monkeypatch.setenv("ORCHESTRATOR_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("ORCHESTRATOR_ROUTES", json.dumps([{"id": "r2", "pool": "deep"}]))
    monkeypatch.setenv("ORCHESTRATOR_MODEL_ALIASES", "{}")
    monkeypatch.delenv("ORCHESTRATOR_POOL_QUALITY_WEIGHTS", raising=False)
    runtime = OrchestratorRuntime(
        CapabilityRegistry([worker("w1"), replace(worker("w2"), pool="deep")]),
        {"w1": InMemoryAdapter("first"), "w2": InMemoryAdapter("second")},
        EvidenceStore(tmp_path / "events.jsonl"), router=Router([RouteRule("default", "lead")]))
    runtime.clients = ClientRegistry.from_file(clients_file, state_path=tmp_path / "client-usage.json")
    runtime.clients.flush_interval_seconds = 3600
    return runtime, clients_file


def test_runtime_reload_configuration(reload_runtime):
    runtime, clients_file = reload_runtime
    runtime.reload_configuration(clients_file=clients_file, routes=[{"id": "r2", "pool": "deep"}])
    assert len(runtime.router.rules) == 1
    assert runtime.router.rules[0].pool == "deep"
    events = [r for r in runtime.evidence.records() if r["event"] == "configuration_reloaded"]
    assert len(events) == 1
    assert events[0]["clients_count"] == events[0]["rules_count"] == 1


def test_admin_reload_pending_balance(reload_runtime):
    runtime, path = reload_runtime
    registry = runtime.clients
    client = registry.clients()[0]
    registry.admit(client)
    registry.charge_tokens(client, 11, sync=True)
    registry.charge_tokens(client, 17)
    assert ClientRegistry.from_file(path, state_path=registry.state_path).usage("c-a")["tokens_today"] == 11
    runtime.reload_config()
    assert runtime.clients.usage("c-a")["tokens_today"] == 28
    runtime.clients.save_state()
    assert ClientRegistry.from_file(path, state_path=registry.state_path).usage("c-a")["tokens_today"] == 28


def test_admin_reload_during_provider_call(reload_runtime, monkeypatch):
    runtime, _ = reload_runtime
    client = runtime.clients.clients()[0]

    def complete(request, timeout, **kwargs):
        runtime.reload_config()
        return {"content": "ok", "usage": {"prompt_tokens": 12, "completion_tokens": 5}}

    monkeypatch.setattr(runtime.adapters["w1"], "complete", complete)
    body = {"model": "engineering/w1", "messages": [{"role": "user", "content": "hello"}]}
    assert runtime.complete(body, client=client)["status"] == "ok"
    assert runtime.router.rules[0].pool == "deep"
    runtime.clients.admit(runtime.clients.clients()[0])
    usage = runtime.clients.usage("c-a")
    assert usage["tokens_today"] == 17
    assert usage["models"] == {"engineering/w1": 17}
    assert usage["pools"] == {"lead": 17}


@pytest.mark.parametrize("missing", [True, False])
def test_admin_reload_invalid_file(reload_runtime, missing):
    runtime, path = reload_runtime
    registry, generation = runtime.clients, runtime._cache_namespace
    if missing:
        path.unlink()
    else:
        path.write_text("{")
    with pytest.raises(FileNotFoundError if missing else json.JSONDecodeError):
        runtime.reload_config()
    assert runtime.router.rules[0].pool == "lead"
    assert runtime.clients is registry
    assert runtime._cache_namespace == generation


def test_admin_reload_learned_state(reload_runtime):
    runtime, _ = reload_runtime
    runtime.router.quality_model.weights["lead"] = 9
    runtime.router.latency_tracker.record("w1", "lead", 0.045)
    runtime.reload_config()
    assert runtime.router.quality_model.quality_weight("lead") == 9
    assert runtime.router.latency_tracker.pool_duration("lead") == pytest.approx(0.045)


def test_runtime_streaming_egress_dlp_redaction(tmp_path: Path):
    w1 = worker("w1")

    class LeakyStreamingAdapter:
        supports_cancel = False
        supports_streaming = True

        def complete(self, request, timeout, on_stream_start=None, on_stream_chunk=None, **kwargs):
            if on_stream_start:
                on_stream_start({})
            if on_stream_chunk:
                on_stream_chunk({"choices": [{"delta": {"content": "Your token is "}}]})
                on_stream_chunk({"choices": [{"delta": {"content": "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"}}]})
            return {"content": "Your token is ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", "tool_calls": [],
                    "provider_finish_reason": "stop", "usage": {}}

    scanner = GuardrailScanner(action="redact", detect_secrets=True)
    runtime = OrchestratorRuntime(
        CapabilityRegistry([w1]),
        {"w1": LeakyStreamingAdapter()},
        EvidenceStore(tmp_path / "evidence.jsonl"),
        guardrails=scanner,
    )

    received_chunks = []
    def record_chunk(c):
        received_chunks.append(c["choices"][0]["delta"]["content"])

    res = runtime.complete(
        {"model": "engineering/w1", "messages": [{"role": "user", "content": "give key"}], "stream": True},
        on_stream_start=lambda m: None,
        on_stream_chunk=record_chunk,
    )
    assert res["status"] == "ok"
    assert "Your token is " in received_chunks
    assert "[REDACTED_SECRET]" in received_chunks
    assert "ghp_" not in "".join(received_chunks)



def _run_signal_reload(directory: Path) -> None:
    import os
    import signal
    import threading

    from orchestrator_gateway.__main__ import serve_until_stopped

    runtime, path = _make_reload_runtime(directory, pytest.MonkeyPatch())
    registry = runtime.clients
    client = registry.clients()[0]
    registry.charge_tokens(client, 11, sync=True)
    registry.charge_tokens(client, 17)
    runtime.router.quality_model.weights["lead"] = 9
    runtime.router.latency_tracker.record("w2", "deep", 0.045)
    reloaded = threading.Event()
    stopped = threading.Event()
    results = []

    def complete(request, timeout, **kwargs):
        os.kill(os.getpid(), signal.SIGHUP)
        assert reloaded.wait(3)
        return {"content": "ok", "usage": {"prompt_tokens": 12, "completion_tokens": 5}}

    runtime.adapters["w1"].complete = complete

    class Listener:
        def serve_forever(self):
            body = {"model": "engineering/w1", "messages": [{"role": "user", "content": "hi"}]}
            results.append(runtime.complete(body, client=client))
            os.kill(os.getpid(), signal.SIGTERM)
            stopped.wait(3)

    def reload_on_main():
        assert threading.current_thread() is threading.main_thread()
        runtime.reload_config()
        reloaded.set()

    serve_until_stopped([Listener()], stopped.set, reload_sequence=reload_on_main, poll_seconds=0.01)
    assert reloaded.is_set() and results[0]["status"] == "ok"
    assert runtime.router.rules[0].pool == "deep"
    assert runtime.router.quality_model.quality_weight("lead") == 9
    assert runtime.router.latency_tracker.pool_duration("deep") == pytest.approx(0.045)
    runtime.clients.admit(runtime.clients.clients()[0])
    runtime.clients.save_state()
    usage = ClientRegistry.from_file(path, state_path=registry.state_path).usage("c-a")
    assert usage["tokens_today"] == 45
    assert usage["models"] == {"engineering/w1": 17}
    assert usage["pools"] == {"lead": 17}


def test_sighup_during_provider_call(tmp_path):
    import subprocess
    import sys

    script = (
        "from pathlib import Path; import sys; "
        "from tests.test_resilience_reload_egress import _run_signal_reload; "
        "_run_signal_reload(Path(sys.argv[1]))"
    )
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=True, timeout=10)
