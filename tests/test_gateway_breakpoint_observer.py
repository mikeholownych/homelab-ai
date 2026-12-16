from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "evaluations/engx"))

import gateway_breakpoint_observe as observer  # noqa: E402


def test_xpu_metrics_capture_only_memory_utilization_and_temperature() -> None:
    payload = '{"device":0,"serial":"private","metrics":{"memory.used":"12","utilization.gpu":"33","temperature.gpu":"44"}}'
    result = subprocess.CompletedProcess([], 0, payload, "")
    with patch.object(observer.shutil, "which", side_effect=lambda name: "/usr/bin/xpu-smi" if name == "xpu-smi" else None), \
            patch.object(observer, "run", return_value=result):
        captured = observer.gpu_metrics()
    assert captured == {"source": "xpu-smi", "returncode": 0,
                        "metrics": {"memory.used": "12", "utilization.gpu": "33", "temperature.gpu": "44"}}


def test_rocm_metrics_select_only_requested_numeric_fields() -> None:
    payload = ('{"card0":{"Temperature (Sensor edge) (C)":"25.0","GPU use (%)":"0",'
               '"VRAM Total Memory (B)":"536870912","VRAM Total Used Memory (B)":"491773952",'
               '"Serial Number":"private"}}')
    result = subprocess.CompletedProcess([], 0, payload, "")
    with patch.object(observer.shutil, "which", side_effect=lambda name: "/usr/bin/rocm-smi" if name == "rocm-smi" else None), \
            patch.object(observer, "run", return_value=result):
        captured = observer.gpu_metrics()
    assert captured["source"] == "rocm-smi"
    assert captured["metrics"] == {"Temperature (Sensor edge) (C)": "25.0", "GPU use (%)": "0",
                                   "VRAM Total Memory (B)": "536870912",
                                   "VRAM Total Used Memory (B)": "491773952"}
    assert "Serial Number" not in captured["metrics"]


def test_missing_gpu_telemetry_is_explicit() -> None:
    with patch.object(observer.shutil, "which", return_value=None):
        assert observer.gpu_metrics() == {"available": False,
                                          "reason": "no supported GPU telemetry command installed"}


def test_release_directory_is_parsed_from_the_running_systemd_execstart() -> None:
    service = "{ path=/var/lib/aihost/releases/ms-s1-gateway-sha256-abc/venv/bin/python3 ; argv[]=/var/lib/aihost/releases/ms-s1-gateway-sha256-abc/venv/bin/python3 -m orchestrator_gateway ; }"
    assert observer.release_dir_from_exec_start(service) == Path(
        "/var/lib/aihost/releases/ms-s1-gateway-sha256-abc")
    assert observer.release_dir_from_exec_start("/usr/bin/python3 -m orchestrator_gateway") is None


def test_gateway_metric_capture_aggregates_only_latency_histograms() -> None:
    rendered = "\n".join((
        '# HELP aihost_scheduler_queue_wait_seconds queue wait',
        'aihost_scheduler_queue_wait_seconds_bucket{worker_id="w1",le="0.1"} 2',
        'aihost_scheduler_queue_wait_seconds_bucket{worker_id="w2",le="0.1"} 3',
        'aihost_scheduler_queue_wait_seconds_sum{worker_id="w1"} 0.04',
        'aihost_scheduler_queue_wait_seconds_count{worker_id="w1"} 2',
        'private_prompt_text{value="must_not_be_recorded"} 1',
    ))
    metrics = observer.parse_gateway_metrics(rendered)
    assert metrics["aihost_scheduler_queue_wait_seconds"] == {
        "buckets": {"0.1": 5.0}, "sum": 0.04, "count": 2.0}
    assert all("private_prompt_text" not in name for name in metrics)


def test_production_release_requires_exact_directory(capsys):
    import io
    import json
    import pytest
    import verify_production_recovery as verify

    params = {"gateway_port": 8010, "workers": {}, "gateway_release": "/releases/a"}
    health = b'{"scheduler":{"available_workers":0,"configured_workers":0}}'

    def check(suffix="", **evidence):
        inputs = {**params, **evidence}
        responses = ["", f"ActiveState=active\nWorkingDirectory=/releases/a{suffix}\n", "kernel"]
        with patch.object(sys, "stdin", io.StringIO(json.dumps(inputs))), \
                patch.object(Path, "read_text", return_value="fixture"), \
                patch.object(Path, "read_bytes", return_value=b"fixture"), \
                patch.object(verify.urllib.request, "urlopen", return_value=io.BytesIO(health)), \
                patch.object(verify.subprocess, "check_output", side_effect=responses):
            verify.main()
        result = json.loads(capsys.readouterr().out)
        assert result["appliance_verified"] is True
        assert result["gateway_release"] == params["gateway_release"]
        return result

    baseline = check(verification_stage="baseline")
    with pytest.raises(AssertionError, match="gateway release directory mismatch"):
        check("-other", verification_stage="baseline")
    with pytest.raises(AssertionError, match="missing verified production baseline"):
        check()
    baseline.update(tls_verified=True, production_verified=True)
    check(verification_stage="restored", baseline=baseline)
    with pytest.raises(AssertionError, match="gateway release directory mismatch"):
        check("-other", verification_stage="restored", baseline=baseline)


def test_idle_baseline_requires_integer_counters():
    import json
    import yaml
    from jinja2 import Environment

    plays = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_probe.yml").read_text())
    gate = next(t for play in plays for t in play.get("tasks", [])
                if t.get("name", "").startswith("Require exact ready idle"))
    env = Environment()
    env.filters["from_json"] = json.loads
    checks = [env.compile_expression(expr) for expr in gate["ansible.builtin.assert"]["that"]
              if ".health.active" in expr or ".health.queued" in expr]
    assert checks
    for key in ("active", "queued"):
        health = {"active": 0, "queued": 0}
        for value in (0, None, False, "0", 1):
            health = {"active": 0, "queued": 0, key: value}
            data = {"stdout": json.dumps({"health": health})}
            assert all(check(gateway_sustained_baseline_result=data) for check in checks) == (
                type(value) is int and value == 0)

        del health[key]
        missing = {"stdout": json.dumps({"health": health})}
        assert not all(check(gateway_sustained_baseline_result=missing) for check in checks)


def test_late_recovery_is_rejected_and_sleep_is_capped():
    clock = [0]
    sample = {"health": {"ready": True, "active": 0, "queued": 0}, "unit": {"ActiveState": "active"}}

    def observe():
        clock[0] += 625
        return sample

    with patch.object(observer.time, "monotonic", side_effect=lambda: clock[0]), \
            patch.object(observer.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)), \
            patch.object(observer, "snapshot", side_effect=observe) as snapshot:
        assert not observer.recovery("2026-01-01T00:00:00Z", 600, 10, 1)["recovered"]
        clock[0] = 0
        snapshot.side_effect = lambda: sample
        assert observer.recovery("2026-01-01T00:00:00Z", 2, 10, 1)["recovered"]
        assert not observer.recovery("2026-01-01T00:00:00Z", 2, 10, 3)["recovered"]
        assert clock[0] == 2


def test_last_stable_observation_must_finish_by_deadline():
    sample = {"health": {"ready": True, "active": 0, "queued": 0}, "unit": {"ActiveState": "active"}}
    for finish, expected in [(600, True), (600.001, False)]:
        clock = [0]

        def observe():
            if clock[0] > 0:
                clock[0] = finish
            return sample

        with patch.object(observer.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(observer.time, "sleep", side_effect=lambda delay: clock.__setitem__(0, clock[0] + delay)), \
                patch.object(observer, "snapshot", side_effect=observe):
            result = observer.recovery("2026-01-01T00:00:00Z", 600, 10, 2)
        assert result["recovered"] is expected
        assert result["stable_samples_observed"] == (2 if expected else 1)


def test_journal_failure_preserved_in_snapshot():
    with patch.object(observer, "run", return_value=subprocess.CompletedProcess([], 1, "", "")), \
            patch.object(Path, "read_text", return_value=""), \
            patch("urllib.request.urlopen", side_effect=OSError), \
            patch.object(observer, "monitoring_read", create=True, side_effect=OSError), \
            patch.object(observer, "gpu_metrics"), patch.object(observer, "gateway_metrics"), \
            patch.object(observer, "release_metadata"):
        assert observer.snapshot("today")["kernel_oom_message_count_since_test_start"] is None


def test_journal_failure_is_not_zero_oom():
    import yaml

    for code, output, expected in [(1, "", None), (0, "", 0), (0, "Killed process 42", 1)]:
        with patch.object(observer, "run", return_value=subprocess.CompletedProcess([], code, output, "")):
            assert observer.kernel_oom_count("today") == expected
    with patch.object(observer, "run", side_effect=subprocess.TimeoutExpired("journalctl", 20)):
        assert observer.kernel_oom_count("today") is None
    tasks = yaml.safe_load((REPO_ROOT / "playbooks/gateway_sustained_sample.yml").read_text())
    from jinja2 import Environment, StrictUndefined

    key = "gateway_sustained_sample_stop_reason"
    expression = next(task["ansible.builtin.set_fact"][key] for task in tasks
                      if key in task.get("ansible.builtin.set_fact", {}))
    render = Environment(undefined=StrictUndefined).from_string(expression).render
    events = dict(max=0, oom=0, oom_kill=0, oom_group_kill=0)
    sample = dict(health=dict(ready=True, workers=3), recovery_timer="active",
                  host_memory_kib=dict(MemAvailable=10000000), gateway_cgroup_events=events,
                  gateway_metrics=dict(available=True), gpu=dict(metrics={"temperature": 42}),
                  host_cpu_stat="cpu 1 2 3")
    for value, reason in [(None, "resource_observability_lost"), (False, "resource_observability_lost"),
                          ("0", "resource_observability_lost"), (0, "none"), (1, "oom_or_cgroup_limit_event")]:
        sample["kernel_oom_message_count_since_test_start"] = value
        assert render(gateway_sustained_sample_record=sample, gateway_sustained_sample={"rc": 0},
                      gateway_sustained_worker_counts={"fixture": 3}, inventory_hostname="fixture",
                      gateway_sustained_baseline={"gateway_cgroup_events": events},
                      gateway_sustained_gpu_temperature_c=42, gateway_sustained_abort_temperature_c=90) == reason


def test_authenticated_loopback_observations():
    from unittest.mock import Mock
    import pytest

    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = b'{"ready":true,"scheduler":{"active_work":0,"queued_work":0}}'
    with patch.object(Path, "read_text", return_value="fixture\n"),             patch("http.client.HTTPConnection", return_value=connection) as factory:
        for path in ("/health?strict=true", "/metrics"):
            assert observer.monitoring_read(path) == response.read.return_value
            factory.assert_called_with("127.0.0.1", 8010, timeout=3)
            connection.request.assert_called_with("GET", path, headers={"Authorization": "Bearer fixture"})
        response.status = 302
        assert observer.gateway_metrics()["available"] is False
        assert connection.request.call_count == connection.close.call_count == 3
    with patch.object(Path, "read_text", return_value="  "), patch("http.client.HTTPConnection") as factory:
        with pytest.raises(ValueError):
            observer.monitoring_read("/health?strict=true")
        factory.assert_not_called()


def test_idle_gates_reject_coerced_scheduler_values():
    import json
    import yaml
    from jinja2 import Environment

    env = Environment()
    env.filters["from_json"] = json.loads
    for playbook, variable, group in (
        ("sustained_probe", "gateway_sustained_post_smoke_state", "sustained"),
        ("breakpoint_recovery", "gateway_breakpoint_post_smoke_state", "breakpoint"),
        ("sustained_probe", "gateway_sustained_baseline_result", "sustained"),
    ):
        plays = yaml.safe_load((REPO_ROOT / f"playbooks/gateway_{playbook}.yml").read_text())
        checks = [env.compile_expression(expr) for play in plays for task in play.get("tasks", [])
                  for expr in task.get("ansible.builtin.assert", {}).get("that", [])
                  if variable in expr and ".health." in expr and ".release_id" not in expr]
        context = {"inventory_hostname": "fixture", f"gateway_{group}_worker_counts": {"fixture": 1}}

        def passed(**changes):
            health = dict(ready=True, active=0, queued=0, workers=1)
            health.update(changes)
            context[variable] = {"stdout": json.dumps({"health": health})}
            return all(check(**context) for check in checks)

        assert checks and passed()
        for field in ("active", "queued"):
            for value in (False, 0.0, "0", None, 1):
                assert not passed(**{field: value}), (variable, field, value)
        for value in (True, "1", 1.2, 1.0):
            assert not passed(workers=value)
        for value in (1, "false", False, None):
            assert not passed(ready=value)


def test_failed_service_observation_breaks_recovery_streak():
    healthy = subprocess.CompletedProcess([], 0, "ActiveState=active\n", "")
    health = b'{"ready":true,"scheduler":{"active_work":0,"queued_work":0}}'
    for failed in (subprocess.CompletedProcess([], 1, healthy.stdout, "diagnostic"),
                   subprocess.TimeoutExpired("systemctl", 10), OSError("missing")):
        clock = [0]
        with patch.object(observer, "run", side_effect=[healthy, healthy, failed, healthy, healthy, healthy]), \
                patch.object(Path, "read_text", return_value=""), \
                patch.object(observer, "monitoring_read", return_value=health), \
                patch.object(observer, "gpu_metrics"), patch.object(observer, "gateway_metrics"), \
                patch.object(observer, "release_metadata"), \
                patch.object(observer.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(observer.time, "sleep", side_effect=lambda delay: clock.__setitem__(0, clock[0] + delay)):
            result = observer.recovery("2026-01-01T00:00:00Z", 3, 1, 2)
        assert not result["recovered"]
        assert result["stable_samples_observed"] == 1
        assert len(result["samples"]) == 3
        interrupted = result["samples"][1]
        assert interrupted["unit"] == {}
        assert interrupted["release"]["available"] is False
        assert all(value is None for value in interrupted["gateway_cgroup"].values())
        assert interrupted["unit_error"] in {"exit 1", "TimeoutExpired", "OSError"}


def test_failed_timer_inspection_cannot_report_active():
    unit = subprocess.CompletedProcess([], 0, "ActiveState=active\n", "")
    for timer in (subprocess.CompletedProcess([], 1, "active\n", ""), subprocess.TimeoutExpired("systemctl", 10)):
        with patch.object(observer, "run", side_effect=[unit, timer]), \
                patch.object(Path, "read_text", return_value=""), \
                patch.object(observer, "monitoring_read", side_effect=OSError), \
                patch.object(observer, "gpu_metrics"), patch.object(observer, "gateway_metrics"), \
                patch.object(observer, "release_metadata"):
            sample = observer.snapshot()
        assert sample["unit"]["ActiveState"] == "active"
        assert sample["recovery_timer"] is None
