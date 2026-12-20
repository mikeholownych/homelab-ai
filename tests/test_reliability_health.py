"""Offline gateway and service contracts for the controller watchdog."""
from pathlib import Path

import jinja2
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/inference_health"


@pytest.fixture
def watchdog():
    from roles.inference_health.files import watchdog
    return watchdog


def test_units_and_roles_are_fenced():
    service = render_watchdog(["ai-5820-01", "ai-ms-s1-max-01"])
    assert "playbooks/recover.yml" in service and service.count("flock -n") == 2
    assert "lease_condition.py" in service and "TimeoutStartSec=" in service
    assert "OnUnitInactiveSec=" in (ROLE / "templates/aihost-watchdog.timer.j2").read_text()
    assert "reliability_fence.yml" in (ROOT / "playbooks/recover.yml").read_text()
    assert "reliability_validation_passed" in (ROOT / "tasks/reliability_validate.yml").read_text()
    for path in (ROLE / "tasks").glob("*.yml"):
        for task in yaml.safe_load(path.read_text()):
            if "ansible.builtin.slurp" in task or "ansible.builtin.command" in task:
                assert task.get("no_log") is True


def test_generation_without_content_or_evidence_is_not_success(watchdog):
    payload = {"choices": [{"finish_reason": "stop", "message": {"content": "OK"}}]}
    assert not watchdog.generated(payload)
    payload["usage"] = {"completion_tokens": 2}
    assert watchdog.generated(payload)
    choice = payload["choices"][0]
    choice["finish_reason"] = "length"
    assert not watchdog.generated(payload)
    choice.update(finish_reason="tool_calls", message={"tool_calls": [
        {"type": "function", "id": "test", "function": {"name": "check", "arguments": "bad"}}
    ]})
    assert not watchdog.generated(payload)
    choice["message"]["tool_calls"][0]["function"]["arguments"] = "{}"
    assert watchdog.generated(payload)


def test_watchdog_requires_attribution_and_idle(watchdog):
    worker = {"status": "healthy", "drain": {"state": "active", "inflight": 0}}
    assert not watchdog.fault(worker, 0, False, True)
    assert not watchdog.fault(worker, 0, True, False)
    assert watchdog.fault(worker, 0, True, True)
    assert watchdog.fault(worker, 121, False, False)
    worker.update(status="unhealthy", consecutive_failures=watchdog.UNHEALTHY_RECOVERY_FAILURES - 1)
    assert not watchdog.fault(worker, 0, False, False)
    worker.update(consecutive_failures=watchdog.UNHEALTHY_RECOVERY_FAILURES)
    assert watchdog.fault(worker, 0, False, False)
    for drain in ({}, {"state": "drained", "inflight": 0}, {"state": "active", "inflight": 1}):
        assert not watchdog.fault(dict(worker, drain=drain), 150, True, True)


def test_prometheus_labels_and_staleness(watchdog):
    gpu = 'aihost_gpu_vram_used_bytes{gpu="0",bdf="a"} 995\naihost_gpu_vram_total_bytes{gpu="0",bdf="a"} 1000'
    assert watchdog.pressure(gpu, 0)
    assert not watchdog.pressure(gpu, 1)
    assert not watchdog.pressure("", 0)


def test_drain_busy_or_unknown_prevents_restart(watchdog):
    for response in ({"status": "drained"}, {"status": "drained", "inflight": 1}, {"status": "active"}):
        with pytest.raises(ValueError):
            watchdog.require_idle(response)
    watchdog.require_idle({"status": "drained", "inflight": 0})


def test_persistent_fault_and_cooldown(watchdog):
    state = {}
    assert not watchdog.confirm(state, True, 5000)
    assert not watchdog.confirm(state, False, 5100)
    assert not watchdog.confirm(state, True, 5200)
    assert watchdog.confirm(state, True, 5300)
    assert not watchdog.confirm(state, True, 5400)
    assert not watchdog.confirm(state, True, 5500)


def test_health_tick_and_readmission_are_bound_to_drain(watchdog, tmp_path, monkeypatch):
    from unittest.mock import Mock

    tick = watchdog.Gateway.__new__(watchdog.Gateway)
    tick.workers = {"gpu": ("worker.service", 0, "model")}
    tick.config = {"gpu": ""}
    view = {"status": "unhealthy", "consecutive_failures": 36, "last_check_timestamp": "2026-12-15T10:00:00+00:00",
            "drain": {"state": "active", "inflight": 0}}
    health = (200, {"workers": {"gpu": view}})
    tick.request = Mock(return_value=health)
    clock = iter((5000, 5100))
    monkeypatch.setattr(watchdog.time, "time", lambda: next(clock))
    path = tmp_path / "state.json"
    tick.request.side_effect = [health, (200, "")]
    assert tick.inspect(path) == {}
    drained = {"state": "drained", "inflight": 0, "since": 5100}
    proof = (200, {"workers": {"gpu": dict(view, drain=drained)}})
    tick.request.side_effect = [health, (200, ""), (200, {"status": "drained", "inflight": 0}), proof]
    selected = tick.inspect(path)
    assert selected["since"] == 5100
    assert selected["unit"] == "worker.service"
    view.update(status="healthy", last_check_timestamp="2026-12-15T10:01:00+00:00", drain=dict(drained, since=5101))
    tick.request.side_effect = [health]
    with pytest.raises(ValueError):
        tick.readmit(selected)
    view.update(drain=drained)
    tick.request.side_effect = [health, (200, {"status": "active"})]
    tick.readmit(selected)
    tick.request.assert_called_with("/admin/workers/gpu/undrain", {}, expected_since=str(view["drain"]["since"]))


def test_validation_requires_success_for_every_local_pool(watchdog):
    from unittest.mock import Mock

    tick = watchdog.Gateway.__new__(watchdog.Gateway)
    tick.workers = watchdog.HOSTS["ai-5820-01"][1]
    valid = {"model": "engineering/minicpm5", "usage": {"completion_tokens": 2}, "choices": [{"finish_reason": "stop", "message": {"content": "OK"}}]}
    tick.probe = Mock(side_effect=[(200, valid), (503, valid)])
    with pytest.raises(ValueError):
        tick.validate()
    assert tick.probe.call_count == 2


def test_stale_pressure_is_ignored():
    tasks = (ROLE / "tasks/recover.yml").read_text()
    assert "mtime" in tasks and "inference_health_snapshot" in tasks


def test_completion_cannot_validate_a_different_model(watchdog):
    tick = watchdog.Gateway.__new__(watchdog.Gateway)
    tick.workers = {"local": ("unit.service", 0, "expected")}
    payload = {"model": "different", "usage": {"completion_tokens": 2},
               "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}]}
    tick.probe = lambda worker: (200, payload)
    with pytest.raises(ValueError):
        tick.validate()
    payload["model"] = "expected"
    tick.validate()


def test_late_readiness_recovers_only_our_drain(watchdog, tmp_path):
    import json
    from unittest.mock import Mock

    tick = watchdog.Gateway.__new__(watchdog.Gateway)
    tick.workers = {"gpu": ("unit.service", 0, "model")}
    tick.config = {"gpu": ""}
    view = {"status": "healthy", "last_check_timestamp": "2026-12-15T10:01:00+00:00",
            "drain": {"state": "drained", "inflight": 0, "since": 5000}}
    health = (200, {"workers": {"gpu": view}})
    path = tmp_path / "state.json"
    tick.request = Mock(side_effect=[health, (200, "")])
    assert tick.inspect(path) == {}
    assert tick.request.call_count == 2
    path.write_text(json.dumps({"gpu": {"pending": {"worker": "gpu", "since": 5000, "before": "2026-12-15T10:00:00+00:00"}}}))
    tick.request = Mock(side_effect=[health, (200, ""), health, (200, {"status": "active"})])
    assert tick.inspect(path) == {}
    tick.request.assert_called_with("/admin/workers/gpu/undrain", {}, expected_since=str(view["drain"]["since"]))


def test_loom_authentication_and_readiness_are_mandatory():
    play = yaml.safe_load((ROOT / "playbooks/inference.yml").read_text())[0]
    post = play["post_tasks"]
    for endpoint in ("/health?strict=true", "/v1/models"):
        task, = [task for task in post if task.get("ansible.builtin.uri", {}).get("url", "").endswith(endpoint)]
        uri = task["ansible.builtin.uri"]
        assert uri["url"].startswith("https://") and "ca_path" in uri
        assert task["delegate_to"] == "localhost" and task["no_log"]
        assert "Authorization" in uri["headers"]
        assert uri["timeout"] and task["retries"] and task["delay"]
    assert all(term in str(post) for term in ("circuit_breaker", "available_workers", "engineering/qwen4-loom"))
    assert not any(task.get("failed_when") is False for task in post if "ansible.builtin.slurp" in task)


def test_loom_does_not_query_gateway_before_activation():
    assert "/health?strict=true" not in (ROOT / "roles/hrx_loom/tasks/main.yml").read_text()


def test_controller_locks_end_with_tick_and_reconciliation_has_outer_deadline():
    service = render_watchdog(["ai-5820-01", "ai-ms-s1-max-01"])
    assert service.count("flock -n --close") == 2
    reconcile = (ROLE.parent / "reconcile_controller/templates/aihost-reconcile.service.j2").read_text()
    assert "TimeoutStartSec=2400" in reconcile
    assert "TimeoutStopSec=15" in reconcile


def render_watchdog(hosts):
    template = (ROLE / "templates/aihost-watchdog.service.j2").read_text()
    return jinja2.Template(template, undefined=jinja2.StrictUndefined, trim_blocks=True).render(
        aihost_watchdog_hosts=hosts, reconcile_controller_target="ai-5820-01",
        reconcile_controller_snapshot_dir="/snapshot", reconcile_controller_lock_dir="/locks",
    )


def test_ms_s1_canary_isolates_conditions_locks_ordering_and_recovery():
    host = "ai-ms-s1-max-01"
    service = render_watchdog([host])
    assert "ai-5820-01" not in service
    assert "After=aihost-reconcile-ai-ms-s1-max-01.service\n" in service
    assert service.count("ExecCondition=") == service.count("flock -n") == 1
    assert f"lease_condition.py {host}\n" in service
    assert f"/locks/{host}/ansible-snapshot.lock" in service
    assert f"--limit {host}" in service
    assert "--limit ai-5820-01,ai-ms-s1-max-01" in render_watchdog(["ai-5820-01", host])


def test_canary_skips_primary_units_and_uses_an_independent_checkout():
    tasks = yaml.safe_load((ROLE.parent / "reconcile_controller/tasks/main.yml").read_text())
    for task in tasks:
        if task["name"] in ("Install the reconciliation units", "Establish the reconciliation timer state") or (
            "gateway_backup" in task.get("tags", []) or "worker_watchdog" in task.get("tags", [])
        ):
            assert "reconcile_controller_target in aihost_watchdog_hosts" in task["when"]
    defaults = yaml.safe_load((ROLE.parent / "reconcile_controller/defaults/main.yml").read_text())
    path = jinja2.Template(defaults["reconcile_controller_snapshot_dir"]).render(
        reconcile_controller_root="/controller", aihost_watchdog_hosts=["ai-ms-s1-max-01"],
        reconcile_controller_target="ai-5820-01", reconcile_controller_extra_targets=["ai-ms-s1-max-01"],
    )
    assert path == "/controller/snapshot-ai-ms-s1-max-01"


@pytest.fixture
def recovery_tick(watchdog, tmp_path):
    from unittest.mock import Mock

    tick = watchdog.Gateway.__new__(watchdog.Gateway)
    tick.workers = {"gpu": ("unit.service", 0, "model")}
    tick.config = {"gpu": ""}
    tick.request = Mock()
    view = {"status": "unhealthy", "consecutive_failures": 36,
            "last_check_timestamp": "2026-12-15T10:00:00+00:00",
            "drain": {"state": "drained", "inflight": 0, "since": 5100}}
    return tick, tmp_path / "state.json", view


@pytest.mark.parametrize("busy_stage", ["response", "proof"])
def test_watchdog_defers_busy_drain_until_idle(recovery_tick, watchdog, monkeypatch, busy_stage):
    import json

    tick, path, view = recovery_tick
    monkeypatch.setattr(watchdog.time, "time", lambda: 5100)
    path.write_text(json.dumps({"gpu": {"sample": 5000}}))
    active = dict(view, drain={"state": "active", "inflight": 0})
    busy = dict(view, drain=dict(view["drain"], inflight=1))
    tick.request.side_effect = [
        (200, {"workers": {"gpu": active}}), (200, ""),
        (200, {"status": "drained", "inflight": int(busy_stage == "response"), "since": 5100}),
        (200, {"workers": {"gpu": busy if busy_stage == "proof" else view}}),
    ]
    assert tick.inspect(path) == {}
    tick.request.side_effect = [(200, {"workers": {"gpu": busy}}), (200, "")]
    assert tick.inspect(path) == {}
    tick.request.side_effect = [(200, {"workers": {"gpu": view}}), (200, "")]
    selected = tick.inspect(path)
    assert selected["since"] == 5100 and selected["unit"] == "unit.service"
    assert "pending" not in json.loads(path.read_text())["gpu"]


@pytest.mark.parametrize("timestamp", ["2026-12-15T09:59:00Z", "2026-12-15T11:00:00+01:00",
                                       "2026-12-15T12:00:00", "invalid", None])
def test_readmit_rejects_unproven_freshness(recovery_tick, timestamp):
    tick, _, view = recovery_tick
    selected = {"worker": "gpu", "since": 5100, "before": view["last_check_timestamp"]}
    view.update(status="healthy", last_check_timestamp=timestamp)
    tick.request.side_effect = [(200, {"workers": {"gpu": view}}), (200, {"status": "active"})]
    with pytest.raises(ValueError):
        tick.readmit(selected)
    assert tick.request.call_count == 1


@pytest.mark.parametrize("workers", [{}, {"gpu": {}}, {"gpu": {"drain": {"state": "drained"}}}])
def test_missing_observation_preserves_recovery(recovery_tick, workers):
    import json

    tick, path, view = recovery_tick
    pending = {"worker": "gpu", "since": 5100, "before": view["last_check_timestamp"]}
    path.write_text(json.dumps({"gpu": {"pending": pending}}))
    tick.request.side_effect = [(503, {"workers": workers}), (200, "")]
    assert tick.inspect(path) == {}
    assert json.loads(path.read_text())["gpu"]["pending"] == pending
    view.update(status="healthy", last_check_timestamp="2026-12-15T09:01:00-01:00")
    health = (200, {"workers": {"gpu": view}})
    tick.request.side_effect = [health, (200, ""), health, (200, {"status": "active"})]
    assert tick.inspect(path) == {}
    tick.request.assert_called_with("/admin/workers/gpu/undrain", {}, expected_since=str(view["drain"]["since"]))


def test_watchdog_drain_receipt_survives_missing_proof(recovery_tick, watchdog, monkeypatch, tmp_path):
    import json
    from orchestrator_runtime import CapabilityRegistry, EvidenceStore, InMemoryAdapter, OrchestratorRuntime
    from tests.test_orchestrator_runtime import worker

    tick, path, view = recovery_tick
    runtime = OrchestratorRuntime(CapabilityRegistry([worker("gpu")]), {"gpu": InMemoryAdapter("ok")},
                                  EvidenceStore(tmp_path / "events.jsonl"), state_path=tmp_path / "gateway.json")
    receipt = runtime.drain("gpu")
    assert receipt["created"] is True
    assert receipt["since"] == runtime.admission.drained()["gpu"]
    repeated = runtime.drain("gpu")
    assert repeated["created"] is False and repeated["since"] == receipt["since"]
    monkeypatch.setattr(watchdog.time, "time", lambda: 5100)
    active = dict(view, drain={"state": "active", "inflight": 0})
    health = (200, {"workers": {"gpu": active}})
    path.write_text(json.dumps({"gpu": {"sample": 5000}}))
    tick.request.side_effect = [health, (200, ""), (200, repeated)]
    assert tick.inspect(path) == {}
    assert "pending" not in json.loads(path.read_text())["gpu"]
    path.write_text(json.dumps({"gpu": {"sample": 5000}}))
    tick.request.side_effect = [health, (200, ""), (200, receipt), (503, {"workers": {}})]
    assert tick.inspect(path) == {}
    assert json.loads(path.read_text())["gpu"]["pending"]["since"] == receipt["since"]
    view["drain"]["since"] = receipt["since"] + 1
    tick.request.side_effect = [(200, {"workers": {"gpu": view}}), (200, "")]
    assert tick.inspect(path) == {}
    assert "pending" not in json.loads(path.read_text())["gpu"]


@pytest.mark.parametrize("change", [
    {"since": "5100"}, {"since": True}, {"since": -1}, {"since": float("inf")},
    {"inflight": False}, {"inflight": 0.0},
])
def test_incomplete_drain_proof_preserves_waiter(recovery_tick, change):
    import json

    tick, path, view = recovery_tick
    pending = {"worker": "gpu", "since": 5100, "before": view["last_check_timestamp"], "waiting_for_idle": True}
    path.write_text(json.dumps({"gpu": {"pending": pending}}))
    observed = dict(view, drain={**view["drain"], **change})
    tick.request.side_effect = [(200, {"workers": {"gpu": observed}}), (200, "")]
    assert tick.inspect(path) == {}
    assert json.loads(path.read_text())["gpu"]["pending"] == pending
    tick.request.side_effect = [(200, {"workers": {"gpu": view}}), (200, "")]
    assert tick.inspect(path)["since"] == 5100


@pytest.mark.parametrize("inflight", [False, 0.0])
def test_readmit_requires_integer_idle_count(recovery_tick, inflight):
    tick, _, view = recovery_tick
    selected = {"worker": "gpu", "since": 5100, "before": view["last_check_timestamp"]}
    view.update(status="healthy", last_check_timestamp="2026-12-15T10:01:00Z")
    view["drain"]["inflight"] = inflight
    tick.request.side_effect = [(200, {"workers": {"gpu": view}}), (200, {"status": "active"})]
    with pytest.raises(ValueError):
        tick.readmit(selected)
    assert tick.request.call_count == 1


@pytest.mark.parametrize("invalid", [{"since": "5100"}, {"since": None}, {"created": 0}])
def test_invalid_drain_receipt_cannot_claim_ownership(recovery_tick, watchdog, monkeypatch, invalid):
    import json

    tick, path, view = recovery_tick
    monkeypatch.setattr(watchdog.time, "time", lambda: 5100)
    path.write_text(json.dumps({"gpu": {"sample": 5000}}))
    active = dict(view, drain={"state": "active", "inflight": 0})
    receipt = {"status": "drained", "created": True, "since": 5100, "inflight": 0, **invalid}
    tick.request.side_effect = [(200, {"workers": {"gpu": active}}), (200, ""),
                                (200, receipt), (200, {"workers": {"gpu": view}})]
    assert tick.inspect(path) == {}
    assert "pending" not in json.loads(path.read_text())["gpu"]


@pytest.mark.parametrize("host", ["ai-ms-s1-max-01", "ai-5820-01"])
def test_bounded_generation_probe_disables_loom_reasoning_only(watchdog, host: str) -> None:
    from unittest.mock import Mock

    gateway = watchdog.Gateway.__new__(watchdog.Gateway)
    gateway.workers = watchdog.HOSTS[host][1]
    gateway.request = Mock(return_value=(200, {}))
    for worker, (_, _, model) in gateway.workers.items():
        gateway.probe(worker)
        path, body = gateway.request.call_args.args
        assert path == "/v1/chat/completions"
        assert body["model"] == model
        assert body["cache"] is False and body["max_tokens"] == 256
        if host == "ai-ms-s1-max-01":
            assert body["reasoning_effort"] == "none"
            assert body["temperature"] == 0
        else:
            assert "reasoning_effort" not in body and "temperature" not in body


def test_stale_readmission_survives_until_fresh_tick(recovery_tick, watchdog, monkeypatch, tmp_path):
    import io
    import json

    tick, _, view = recovery_tick
    host = "ai-ms-s1-max-01"
    path = tmp_path / ".local/state/aihost-watchdog" / f"{host}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"gpu": {"restart": 5100}}))
    selected = dict(worker="gpu", unit="unit.service", since=5100, before=view["last_check_timestamp"])
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(watchdog, "Gateway", lambda config: tick)
    monkeypatch.setattr(watchdog.sys, "argv", ["watchdog.py", "readmit"])
    monkeypatch.setattr(watchdog.sys, "stdin", io.StringIO(json.dumps(dict(host=host, selected=selected))))
    stale = dict(view, status="healthy")
    tick.request.side_effect = [(200, {"workers": {"gpu": stale}})]
    with pytest.raises(ValueError, match="await fresh health"):
        watchdog.main()
    assert json.loads(path.read_text())["gpu"]["pending"] == selected

    fresh = dict(stale, last_check_timestamp="2026-12-15T10:00:01Z")
    health = (200, {"workers": {"gpu": fresh}})
    tick.request.side_effect = [health, (200, ""), health, (200, {"status": "active"})]
    assert tick.inspect(path) == {}
    assert json.loads(path.read_text()) == {"gpu": {"restart": 5100}}
    assert tick.request.call_args.kwargs == {"expected_since": "5100"}
    assert [call.args for call in tick.request.call_args_list if call.args[0].endswith("/undrain")] == [
        ("/admin/workers/gpu/undrain", {})]


@pytest.mark.parametrize("sample", [
    '{worker_id="w"} 1e999',
    '{worker_id="w"} 1..2',
    '{worker_id="w"} -1',
    '{worker_id="w"}\n120',
    '{worker_id="other",worker_id="w"} 120',
    '{worker_id="w"} 120\nmetric{worker_id="w"} NaN',
    '{worker_id="w"} 120\nmetric{worker_id="w"} 120',
    '{note="worker_id="w""} 120',
])
def test_invalid_watchdog_gauge_cannot_authorize_recovery(watchdog, sample):
    assert watchdog.gauge("metric" + sample, "metric", 'worker_id="w"') == 0


def test_watchdog_gauge_uses_exact_labels_and_finite_values(watchdog):
    metrics = ('metric{worker_id="w2"} 180\n'
               'metric{pool="a,b",worker_id="w",engine="x"} 1.21e+2\n')
    assert watchdog.gauge(metrics, "metric", 'worker_id="w"') == 121
    assert not watchdog.pressure('aihost_gpu_vram_used_bytes{gpu="0"} 1e999\n'
                                 'aihost_gpu_vram_total_bytes{gpu="0"} 1e999', 0)


def test_watchdog_readmission_cannot_release_replacement_drain(watchdog, tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock
    from orchestrator_runtime import CapabilityRegistry, EvidenceStore, InMemoryAdapter, OrchestratorRuntime
    from tests.test_orchestrator_runtime import worker

    runtime = OrchestratorRuntime(CapabilityRegistry([worker("gpu")]), {"gpu": InMemoryAdapter("ok")},
                                  EvidenceStore(tmp_path / "events.jsonl"), state_path=tmp_path / "gateway.json")
    tick = watchdog.Gateway.__new__(watchdog.Gateway)
    tick.host, tick.context = "fixture", None
    tick.config = {"admin": "fixture"}
    tick.workers = {"gpu": ("unit.service", 0, "model")}
    path = tmp_path / "state.json"
    original = runtime.drain("gpu")["since"]
    pending = {"worker": "gpu", "since": original, "before": "2026-12-15T10:00:00Z"}
    path.write_text(json.dumps({"gpu": {"pending": pending}}))
    conn = Mock()
    monkeypatch.setattr(watchdog.http.client, "HTTPSConnection", Mock(return_value=conn))
    attempts = []

    def respond():
        _, url, _, headers = conn.request.call_args.args
        status = 200
        if url == "/metrics":
            body = ""
        elif url == "/health":
            drain = {"state": "drained", "since": runtime.admission.drained()["gpu"], "inflight": 0}
            body = {"workers": {"gpu": {"status": "healthy", "drain": drain,
                                        "last_check_timestamp": "2026-12-15T10:01:00Z"}}}
        else:
            assert url == "/admin/workers/gpu/undrain"
            attempts.append(headers.get("X-AIHost-Drain-Since"))
            runtime.undrain("gpu")
            runtime.admission.drain("gpu", since=original + 1)
            runtime.save_state()
            body = runtime.undrain("gpu", expected_since=attempts[-1])
            status = body.get("http_status", 200)
        response = Mock(status=status)
        response.read.return_value = json.dumps(body).encode()
        return response

    conn.getresponse.side_effect = respond
    with pytest.raises(ValueError, match="gateway request failed"):
        tick.inspect(path)
    assert json.loads(path.read_text())["gpu"]["pending"] == pending
    assert tick.inspect(path) == {}
    assert "pending" not in json.loads(path.read_text())["gpu"]
    assert attempts == [str(original)]
    assert runtime.admission.drained()["gpu"] == original + 1
