from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "roles/hrx_loom/files/loom_takeover_preflight.py"
SPEC = importlib.util.spec_from_file_location("loom_takeover_preflight", SCRIPT)
assert SPEC and SPEC.loader
preflight = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preflight)


def test_healthy_gateway_requires_ready_and_empty_scheduler_and_worker_slots() -> None:
    payload = {
        "ready": True,
        "scheduler": {"active_work": 0, "queued_work": 0},
        "workers": {"loom": {"engine_stats": {"requests_running": 0, "requests_waiting": 0}}},
    }
    assert preflight._healthy_gateway_is_idle(payload)
    payload["scheduler"]["queued_work"] = 1
    assert not preflight._healthy_gateway_is_idle(payload)


def test_healthy_gateway_path_also_requires_the_integrated_gpu_to_be_idle(tmp_path, monkeypatch) -> None:
    payload = {
        "ready": True,
        "scheduler": {"active_work": 0, "queued_work": 0},
        "workers": {"loom": {"engine_stats": {"requests_running": 0, "requests_waiting": 0}}},
    }
    monkeypatch.setattr(preflight, "_get_json", lambda _url: (200, payload))
    monkeypatch.setattr(preflight, "_systemd_state", lambda _unit: None)
    monkeypatch.setattr(preflight, "_port_open", lambda _port: False)
    busy = tmp_path / "gpu_busy_percent"
    busy.write_text("37\n", encoding="ascii")

    result = preflight.qualify(8010, "http://127.0.0.1:18080", "Qwen/Qwen4-35B-A3B", [], str(busy))

    assert not result["ok"]
    assert result["failed_checks"] == ["integrated_gpu_not_idle"]


def test_offline_gateway_requires_no_listener_stopped_workers_idle_ready_loom_and_idle_gpu() -> None:
    metrics = "\n".join(
        [
            'loom_serve_model_active_requests{model="Qwen/Qwen4-35B-A3B",kind="text"} 0',
            'loom_serve_model_queued_requests{model="Qwen/Qwen4-35B-A3B",kind="text"} 0',
            'loom_serve_model_admission_open{model="Qwen/Qwen4-35B-A3B",kind="text"} 1',
        ]
    )
    ok, failures = preflight._offline_gateway_is_quiescent(
        ("activating", "start-pre", 0),
        False,
        [("inactive", "dead", 0), ("inactive", "dead", 0)],
        200,
        {"status": "ready", "model": "Qwen/Qwen4-35B-A3B"},
        metrics,
        "Qwen/Qwen4-35B-A3B",
        0,
    )
    assert ok
    assert failures == []


def test_offline_gateway_fails_closed_when_any_quiescence_signal_is_missing_or_nonzero() -> None:
    ok, failures = preflight._offline_gateway_is_quiescent(
        ("active", "running", 123),
        True,
        [("active", "running", 456)],
        503,
        {"status": "starting", "model": "wrong-model"},
        'loom_serve_model_active_requests{model="Qwen/Qwen4-35B-A3B"} 1\n'
        'loom_serve_model_queued_requests{model="Qwen/Qwen4-35B-A3B"} 0\n'
        'loom_serve_model_admission_open{model="Qwen/Qwen4-35B-A3B"} 1\n',
        "Qwen/Qwen4-35B-A3B",
        50,
    )
    assert not ok
    assert {
        "gateway_process_not_proven_stopped",
        "gateway_listener_open",
        "incumbent_gpu_worker_not_stopped",
        "loom_model_not_ready",
        "loom_active_requests_nonzero_or_missing",
        "integrated_gpu_not_idle",
    } <= set(failures)


def test_lack_of_metrics_series_fails_closed() -> None:
    ok, failures = preflight._offline_gateway_is_quiescent(
        ("activating", "start-pre", 0), False, [("inactive", "dead", 0)], 200,
        {"status": "ready", "model": "Qwen/Qwen4-35B-A3B"}, "", "Qwen/Qwen4-35B-A3B", 0,
    )
    assert not ok
    assert "loom_active_requests_nonzero_or_missing" in failures
    assert "loom_queued_requests_nonzero_or_missing" in failures
