from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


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


def test_healthy_gateway_accepts_loom_when_engine_stats_are_unavailable_but_slots_are_zero() -> None:
    payload = {
        "ready": True,
        "scheduler": {"active_work": 0, "queued_work": 0},
        "workers": {
            "loom": {
                "engine": "hrx_loom",
                "engine_stats": None,
                "capacity": {"inflight": 0},
                "drain": {"state": "active", "inflight": 0},
            }
        },
    }
    assert preflight._healthy_gateway_is_idle(payload)


def test_healthy_gateway_still_fails_closed_when_loom_slot_counters_are_missing_or_nonzero() -> None:
    payload = {
        "ready": True,
        "scheduler": {"active_work": 0, "queued_work": 0},
        "workers": {
            "loom": {
                "engine": "hrx_loom",
                "engine_stats": None,
                "capacity": {"inflight": 0},
                "drain": {"state": "active", "inflight": 0},
            }
        },
    }
    assert not preflight._healthy_gateway_is_idle({
        **payload, "workers": {"loom": {**payload["workers"]["loom"], "capacity": {}}}
    })
    assert not preflight._healthy_gateway_is_idle({
        **payload, "workers": {"loom": {**payload["workers"]["loom"], "drain": {"state": "active", "inflight": 1}}}
    })


def test_live_loom_status_requires_ready_open_and_zero_work() -> None:
    payload = {
        "data": [{
            "id": "Qwen/Qwen4-35B-A3B",
            "loom": {
                "registration": "ready",
                "parameter_operation": "idle",
                "status": {"phase": "idle", "admission": "open", "active_requests": 0,
                           "queued_requests": 0, "held_requests": 0, "tokenizer_requests": 0},
                "parameters": {"primary": {"admission": {"waiting": False, "count": 0}}},
            },
        }],
        "server": {"held_requests": 0},
    }
    assert preflight._healthy_loom_is_idle(payload, "Qwen/Qwen4-35B-A3B") == (True, [])
    payload["data"][0]["loom"]["parameters"]["primary"]["admission"]["count"] = 15
    assert preflight._healthy_loom_is_idle(payload, "Qwen/Qwen4-35B-A3B") == (True, [])
    payload["data"][0]["loom"]["parameters"]["primary"]["admission"]["waiting"] = True
    ok, failures = preflight._healthy_loom_is_idle(payload, "Qwen/Qwen4-35B-A3B")
    assert not ok and "loom_parameter_admission_waiting" in failures
    payload["data"][0]["loom"]["parameters"]["primary"]["admission"]["waiting"] = False
    payload["data"][0]["loom"]["status"]["active_requests"] = 1
    ok, failures = preflight._healthy_loom_is_idle(payload, "Qwen/Qwen4-35B-A3B")
    assert not ok and "loom_active_requests_nonzero_or_missing" in failures


def test_healthy_gateway_path_also_requires_the_integrated_gpu_to_be_idle(tmp_path, monkeypatch) -> None:
    payload = {
        "ready": True,
        "scheduler": {"active_work": 0, "queued_work": 0},
        "workers": {"loom": {"engine_stats": {"requests_running": 0, "requests_waiting": 0}}},
    }
    loom_status = {
        "data": [{
            "id": "Qwen/Qwen4-35B-A3B",
            "loom": {
                "registration": "ready", "parameter_operation": "idle",
                "status": {"phase": "idle", "admission": "open", "active_requests": 0,
                           "queued_requests": 0, "held_requests": 0, "tokenizer_requests": 0},
                "parameters": {"primary": {"admission": {"waiting": False, "count": 0}}},
            },
        }],
        "server": {"held_requests": 0},
    }
    monkeypatch.setattr(preflight, "_gateway_health", lambda port: (200, payload))
    monkeypatch.setattr(preflight, "_get_json", lambda url: (200, loom_status))
    monkeypatch.setattr(preflight, "_systemd_state", lambda _unit: None)
    monkeypatch.setattr(preflight, "_port_open", lambda _port: False)
    busy = tmp_path / "gpu_busy_percent"
    busy.write_text("37\n", encoding="ascii")

    result = preflight.qualify(8010, "http://127.0.0.1:18080", "Qwen/Qwen4-35B-A3B", [], str(busy))

    assert not result["ok"]
    assert result["failed_checks"] == ["integrated_gpu_not_idle"]


@pytest.mark.parametrize("counter", [
    "valid", "scheduler", "capacity", "drain", "engine", "malformed_stats", "model", "server", "negative_gpu",
])
def test_healthy_gateway_and_loom_and_idle_gpu_pass_the_full_takeover_preflight(tmp_path, monkeypatch, counter) -> None:
    health = {
        "ready": True,
        "scheduler": {"active_work": 0, "queued_work": 0},
        "workers": {"loom": {"engine": "hrx_loom", "engine_stats": None,
                               "capacity": {"inflight": 0}, "drain": {"state": "active", "inflight": 0}}},
    }
    loom_status = {
        "data": [{
            "id": "Qwen/Qwen4-35B-A3B",
            "loom": {
                "registration": "ready", "parameter_operation": "idle",
                "status": {"phase": "idle", "admission": "open", "active_requests": 0,
                           "queued_requests": 0, "held_requests": 0, "tokenizer_requests": 0},
                "parameters": {"primary": {"admission": {"waiting": False, "count": 0}}},
            },
        }],
        "server": {"held_requests": 0},
    }
    worker = health["workers"]["loom"]
    if counter == "scheduler":
        health["scheduler"]["active_work"] = False
    elif counter in ("capacity", "drain"):
        worker[counter]["inflight"] = "0"
    elif counter == "engine":
        worker["engine_stats"] = {"requests_running": False, "requests_waiting": 0}
    elif counter == "malformed_stats":
        worker["engine_stats"] = []
    elif counter == "model":
        loom_status["data"][0]["loom"]["status"]["active_requests"] = False
    elif counter == "server":
        loom_status["server"]["held_requests"] = "0"
    monkeypatch.setattr(preflight, "_gateway_health", lambda port: (200, health))
    monkeypatch.setattr(preflight, "_get_json", lambda url: (200, loom_status))
    busy = tmp_path / "gpu_busy_percent"
    busy.write_text("-1\n" if counter == "negative_gpu" else "0\n", encoding="ascii")

    result = preflight.qualify(8010, "http://127.0.0.1:18080", "Qwen/Qwen4-35B-A3B", [], str(busy))

    if counter == "valid":
        assert result == {"ok": True, "mode": "healthy_gateway_idle"}
    else:
        assert result["ok"] is False and result["mode"] == "healthy_gateway_not_quiescent"


@pytest.mark.parametrize("gpu_busy", [0, -1])
def test_offline_gateway_requires_no_listener_stopped_workers_idle_ready_loom_and_idle_gpu(gpu_busy) -> None:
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
        gpu_busy,
    )
    assert ok == (gpu_busy == 0)
    assert failures == ([] if ok else ["integrated_gpu_not_idle"])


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


def test_gateway_health_uses_host_token_only_on_loopback(tmp_path, monkeypatch):
    import http.client
    import io

    token = tmp_path / "operator.token"
    token.write_text("fixture-only\n")
    calls = []

    class Connection:
        def __init__(self, host, port, timeout):
            assert (host, port, timeout) == ("127.0.0.1", 8010, 3)

        def request(self, method, path, *, headers):
            calls.append((method, path, headers))

        def getresponse(self):
            response = io.BytesIO(b'{"ready":true}')
            response.status = status
            return response

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    status = 200
    assert preflight._gateway_health(8010, token) == (200, {"ready": True})
    status = 302
    assert preflight._gateway_health(8010, token) == (302, None)
    for content in ("", "invalid\nheader"):
        token.write_text(content)
        assert preflight._gateway_health(8010, token) == (None, None)
    token.unlink()
    assert preflight._gateway_health(8010, token) == (None, None)
    assert calls == [("GET", "/health?strict=true", {"Authorization": "Bearer fixture-only"})] * 2


@pytest.mark.parametrize("sample", [
    'other_model="target"} 0',
    'model="other",model="target"} 0',
    'model="target"} 1 0',
    'model="target"} 1e-400',
    'model="target"} 0\nactive{model="target",kind="image"} NaN',
    'model="target"} 0\nactive{model="target",kind="image"} invalid',
])
def test_offline_activity_requires_unambiguous_idle_samples(sample):
    values = preflight._prometheus_values("active{" + sample, "active", "target")
    assert not values or any(value != 0 for value in values)


def test_offline_activity_reads_value_before_timestamp():
    metrics = 'active{kind="text",model="target"} 0 1234\nactive{model="other"} 1'
    assert preflight._prometheus_values(metrics, "active", "target") == [0]
