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
