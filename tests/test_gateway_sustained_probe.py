from __future__ import annotations

import sys
from pathlib import Path

from jinja2 import Environment, StrictUndefined
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "evaluations/engx"))

import gateway_sustained_probe as probe  # noqa: E402


def test_sustained_probe_envelope_is_bounded_and_meets_qualification_duration() -> None:
    assert probe.DURATION_SECONDS == 30 * 60 + 10
    assert probe.CONCURRENCY == 8
    assert probe.MAX_REQUESTS == 7600
    assert probe.MAX_TOKENS == 128
    probe.validate_envelope(4, 128)
    import pytest
    with pytest.raises(ValueError, match="concurrency"):
        probe.validate_envelope(0, 128)
    with pytest.raises(ValueError, match="max_tokens"):
        probe.validate_envelope(4, 513)


def test_sustained_probe_uses_closed_loop_target_concurrency_and_reports_peak(tmp_path, monkeypatch) -> None:
    import time

    monkeypatch.setattr(probe, "DURATION_SECONDS", 2)
    monkeypatch.setattr(probe, "MAX_REQUESTS", 32)
    monkeypatch.setattr(probe.ssl, "create_default_context", lambda **_kwargs: object())

    def fake_request_once(_base, _context, _token, _model, _request_id, _profile, stream,
                          _expected_worker, _max_tokens):
        time.sleep(0.02)
        return {
            "status": 200,
            "route_valid": True,
            "finish_reason": "stop",
            "elapsed_seconds": 0.02,
            "ttft_seconds": 0.01,
            "stream": stream,
            "prompt_tokens": 1,
            "completion_tokens": 2,
            "truncated": False,
            "valid": True,
            "passed": True,
            "failure_class": None,
        }

    monkeypatch.setattr(probe, "request_once", fake_request_once)
    summary = probe.run(
        "https://127.0.0.1:8443", "unused-ca", "unused-token", "engineering/test",
        "worker-test", "ConcurrencyTest123", tmp_path / "requests.jsonl",
        concurrency=4, max_tokens=128,
    )

    assert summary["load_model"] == "closed_loop_fixed_concurrency"
    assert summary["concurrency"] == 4
    assert summary["peak_in_flight"] == 4
    assert summary["requests"] == 32
    assert summary["request_cap"] == 32


def test_sustained_sampler_covers_client_deadline_and_observer_timeout() -> None:
    play = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_probe.yml").read_text(encoding="utf-8"))[0]
    variables = play["vars"]
    sample_iterations = variables["gateway_sustained_sample_iterations"]
    heartbeat_timeout = variables["gateway_sustained_heartbeat_timeout_seconds"]
    assert not any(task.get("loop") is not None for task in play["tasks"]), (
        "the sample include must not expand the full iteration limit after early completion"
    )
    initialize = next(task for task in play["tasks"] if task["name"] == "Initialize the bounded resource sampler")
    assert initialize["ansible.builtin.set_fact"] == {
        "gateway_sustained_sample_index": 0,
        "gateway_sustained_probe_done": False,
    }
    assert sample_iterations >= 360
    assert sample_iterations * 10 >= probe.DURATION_SECONDS + heartbeat_timeout


def test_loom_sustained_profile_matches_pinned_model_rows_and_gateway_worker():
    play = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_probe.yml").read_text(encoding="utf-8"))[0]
    vars = play["vars"]
    host = yaml.safe_load((REPO_ROOT / "inventory/production/host_vars/ai-ms-s1-max-01.yml").read_text())
    worker = next(item for item in host["orchestrator_gateway_workers"]
                  if item["worker_id"] == "ms-s1-hrx-loom-qwen4")
    assert vars["gateway_sustained_concurrency"]["ai-ms-s1-max-01"] == 4
    assert vars["gateway_sustained_models"]["ai-ms-s1-max-01"] == "engineering/qwen4-loom"
    assert vars["gateway_sustained_expected_workers"]["ai-ms-s1-max-01"] == worker["worker_id"]
    assert vars["gateway_sustained_worker_counts"]["ai-ms-s1-max-01"] == 1
    assert worker["max_concurrency"] == worker["resource_envelope"]["text_rows"] == 4


def test_sustained_expected_worker_counts_match_active_inventory_workers():
    import yaml

    play = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_probe.yml").read_text(encoding="utf-8"))[0]
    counts = play["vars"]["gateway_sustained_worker_counts"]
    for host in ("ai-5820-01", "ai-ms-s1-max-01"):
        inventory = yaml.safe_load((REPO_ROOT / f"inventory/production/host_vars/{host}.yml").read_text())
        active_workers = [w for w in inventory["orchestrator_gateway_workers"]
                          if w.get("state", "active") != "stopped" and w.get("enabled", True)]
        assert counts[host] == len(active_workers)


def test_sustained_probe_uses_three_synthetic_input_sizes() -> None:
    profiles = probe.profiles()
    assert [item["name"] for item in profiles] == ["short", "medium", "long"]
    lengths = [len(item["messages"][-1]["content"]) for item in profiles]
    assert lengths[0] < 256
    assert 1800 <= lengths[1] <= 2400
    assert 8000 <= lengths[2] <= 9000


def test_percentile_uses_nearest_rank_and_handles_empty_samples() -> None:
    assert probe.percentile([], .95) is None
    assert probe.percentile([4.0, 1.0, 3.0, 2.0], .50) == 2.0
    assert probe.percentile([4.0, 1.0, 3.0, 2.0], .95) == 4.0


def test_sustained_probe_requires_expected_worker_without_fallback() -> None:
    route = "rule=alias:engineering/lead;pool=lead;worker=worker-a;fallback=false"
    assert probe.route_matches_expected(route, "worker-a")
    assert not probe.route_matches_expected(route, "worker-b")
    assert not probe.route_matches_expected(route.replace("fallback=false", "fallback=true"), "worker-a")
    assert not probe.route_matches_expected(None, "worker-a")


def test_sustained_probe_records_safe_http_error_certainty_without_error_message(monkeypatch) -> None:
    import io
    import json
    from email.message import Message
    from urllib.error import HTTPError

    headers = Message()
    headers["X-Request-ID"] = "gw-response-123"
    body = json.dumps({"error": {
        "message": "private upstream detail",
        "type": "blocked",
        "code": "provider_timeout",
        "execution_status": "unknown",
        "retryable": True,
    }}).encode()
    error = HTTPError("https://127.0.0.1:8443/v1/chat/completions", 503, "Unavailable", headers, io.BytesIO(body))

    def fail_request(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(probe.urllib.request, "urlopen", fail_request)
    row = probe.request_once(
        "https://127.0.0.1:8443", None, "unused-test-token", "engineering/lead",
        "gw-request-123", probe.profiles()[0], False, "worker-a",
    )

    assert row["status"] == 503
    assert row["error_type"] == "blocked"
    assert row["failure_class"] == "provider_timeout"
    assert row["execution_status"] == "unknown"
    assert row["retryable"] is True
    assert row["response_request_id"] == "gw-response-123"
    assert "private upstream detail" not in json.dumps(row)


def test_observer_stop_reason_is_read_without_losing_the_first_failure_reason(tmp_path) -> None:
    stop_file = tmp_path / "stop-requested"
    assert probe.read_stop_reason(stop_file) is None
    stop_file.write_text("host_memory_floor\n", encoding="utf-8")
    assert probe.read_stop_reason(stop_file) == "host_memory_floor"


def test_observer_heartbeat_stops_load_when_samples_disappear(tmp_path) -> None:
    heartbeat = tmp_path / "observer-heartbeat"
    assert probe.control_stop_reason(None, heartbeat, 35, now=100) == "observer_heartbeat_missing"
    heartbeat.touch()
    import os
    os.utime(heartbeat, (60, 60))
    assert probe.control_stop_reason(None, heartbeat, 35, now=100) == "observer_heartbeat_timeout"
    os.utime(heartbeat, (90, 90))
    assert probe.control_stop_reason(None, heartbeat, 35, now=100) is None


def test_sustained_sampling_captures_observer_result_before_normalizing_it() -> None:
    tasks = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_sample.yml").read_text(encoding="utf-8"))
    observe, normalize = tasks[:2]

    assert observe["ansible.builtin.script"]["cmd"].endswith("--since {{ gateway_sustained_started.stdout | quote }}")
    assert observe["register"] == "gateway_sustained_sample"
    assert observe["no_log"] is True
    assert normalize["ansible.builtin.set_fact"]["gateway_sustained_sample_record"].startswith(
        "{{ gateway_sustained_sample.stdout"
    )


def test_sustained_sampling_fails_closed_when_health_is_missing_or_null() -> None:
    tasks = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_sample.yml").read_text(encoding="utf-8"))
    stop_task = next(task for task in tasks if task["name"] == "Evaluate the normalized sample for the first unsafe condition")
    expression = stop_task["ansible.builtin.set_fact"]["gateway_sustained_sample_stop_reason"]
    template = Environment(undefined=StrictUndefined).from_string(expression)

    for record in ({}, {"health": None}):
        result = template.render(
            gateway_sustained_sample={"rc": 0},
            gateway_sustained_sample_record=record,
            gateway_sustained_gpu_temperature_c=None,
            gateway_sustained_abort_temperature_c=90,
            gateway_sustained_worker_counts={"ai-ms-s1-max-01": 2},
            inventory_hostname="ai-ms-s1-max-01",
        )
        assert result.strip() == "observability_lost"

    result = template.render(
        gateway_sustained_sample={"rc": 1},
        gateway_sustained_sample_record={},
        gateway_sustained_gpu_temperature_c=None,
        gateway_sustained_abort_temperature_c=90,
        gateway_sustained_worker_counts={"ai-ms-s1-max-01": 2},
        inventory_hostname="ai-ms-s1-max-01",
    )
    assert result.strip() == "observability_lost"

    signal_task = next(task for task in tasks if task["name"] == "Signal the client to stop at the first unsafe host sample")
    assert signal_task["ansible.builtin.copy"]["content"] == "{{ gateway_sustained_sample_stop_reason }}\n"
    assert signal_task["when"] == "gateway_sustained_sample_stop_reason != 'none'"


def test_sustained_sampling_normalizes_rocm_temperature_and_aborts_at_limit() -> None:
    tasks = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_sample.yml").read_text(encoding="utf-8"))
    normalize = next(task for task in tasks if task["name"] == "Normalize the GPU temperature field across supported host telemetry")
    expression = normalize["ansible.builtin.set_fact"]["gateway_sustained_gpu_temperature_c"]
    template = Environment(undefined=StrictUndefined).from_string(expression)
    assert template.render(gateway_sustained_sample_record={"gpu": {"metrics": {"Temperature (Sensor edge) (C)": 90}}}).strip() == "90"

    stop_task = next(task for task in tasks if task["name"] == "Evaluate the normalized sample for the first unsafe condition")
    expression = stop_task["ansible.builtin.set_fact"]["gateway_sustained_sample_stop_reason"]
    template = Environment(undefined=StrictUndefined).from_string(expression)
    record = {
        "health": {"ready": True, "workers": 2},
        "recovery_timer": "active",
        "host_memory_kib": {"MemAvailable": 16777216},
        "kernel_oom_message_count_since_test_start": 0,
        "gateway_cgroup_events": {"max": 0, "oom": 0, "oom_kill": 0, "oom_group_kill": 0},
        "gateway_metrics": {"available": True},
        "gpu": {"metrics": {"Temperature (Sensor edge) (C)": 90}},
        "host_cpu_stat": "cpu 1 2",
    }
    common = {
        "gateway_sustained_sample": {"rc": 0},
        "gateway_sustained_sample_record": record,
        "gateway_sustained_baseline": {"gateway_cgroup_events": {"max": 0, "oom": 0, "oom_kill": 0, "oom_group_kill": 0}},
        "gateway_sustained_abort_temperature_c": 90,
        "gateway_sustained_worker_counts": {"ai-ms-s1-max-01": 2},
        "inventory_hostname": "ai-ms-s1-max-01",
    }
    assert template.render(**common, gateway_sustained_gpu_temperature_c=90).strip() == "gpu_temperature_abort"
    assert template.render(**common, gateway_sustained_gpu_temperature_c=89).strip() == "none"


def test_sustained_sampling_loop_stops_when_terminal_summary_exists() -> None:
    tasks = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_sample.yml").read_text(encoding="utf-8"))
    completion = next(task for task in tasks if task["name"] == "Stop the sampling loop when the probe has completed")
    expression = completion["ansible.builtin.set_fact"]["gateway_sustained_probe_done"]
    assert "gateway_sustained_live_summary_stat.stat.exists" in expression
    assert "gateway_sustained_poll.finished" in expression


def test_sustained_sample_recursively_rechecks_completion_and_iteration_bound() -> None:
    play = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_probe.yml").read_text(encoding="utf-8"))[0]
    include = next(task for task in play["tasks"] if task.get("name") == "Sample target resources until load exits or the iteration limit is reached")
    assert include["ansible.builtin.include_tasks"] == "gateway_sustained_sample.yml"
    assert "when" not in include

    sample = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_sample.yml").read_text(encoding="utf-8"))
    advance = next(task for task in sample if task.get("name") == "Advance the bounded sample index while the probe is active")
    assert advance["when"] == "not (gateway_sustained_probe_done | bool)"
    recurse = next(task for task in sample if task.get("name") == "Continue sampling only while the probe and iteration bound allow it")
    assert recurse["ansible.builtin.include_tasks"] == "gateway_sustained_sample.yml"
    assert recurse["when"] == [
        "not (gateway_sustained_probe_done | bool)",
        "gateway_sustained_sample_index | int < gateway_sustained_sample_iterations | int",
    ]


def test_sustained_observer_pause_leaves_room_for_sample_collection_under_ten_seconds() -> None:
    tasks = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_sample.yml").read_text(encoding="utf-8"))
    pause = next(task for task in tasks if task.get("name") == "Wait briefly between samples while the probe is active")
    assert pause["ansible.builtin.pause"]["seconds"] == 0


def test_sustained_temperature_abort_matches_benchmark_default() -> None:
    play = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_probe.yml").read_text(encoding="utf-8"))[0]
    benchmark_defaults = yaml.safe_load((REPO_ROOT / "roles/benchmarking/defaults/main.yml").read_text(encoding="utf-8"))
    assert play["vars"]["gateway_sustained_abort_temperature_c"] == benchmark_defaults["benchmarking_abort_temperature_c"]


def test_sustained_summary_uses_the_exact_summary_artifact_path() -> None:
    play = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_probe.yml").read_text(encoding="utf-8"))[0]
    variables = play["vars"]
    summary_path = Environment(undefined=StrictUndefined).from_string(
        variables["gateway_sustained_summary_output"]
    ).render(gateway_sustained_output_dir="/evidence/run", inventory_hostname="ai-ms-s1-max-01")
    assert summary_path == "/evidence/run/ai-ms-s1-max-01-sustain.summary.json"

    tasks = play["tasks"]
    summary_stat = next(task for task in tasks if task["name"] == "Check for the sanitized sustained summary")
    assert summary_stat["ansible.builtin.stat"]["path"] == "{{ gateway_sustained_summary_output }}"
    summary_load = next(task for task in tasks if task["name"] == "Load summary metadata or record an interrupted probe")
    assert "lookup('ansible.builtin.file', gateway_sustained_summary_output)" in (
        summary_load["ansible.builtin.set_fact"]["gateway_sustained_summary"]
    )
