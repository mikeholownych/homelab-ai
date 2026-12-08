#!/usr/bin/env python3
"""Prove the gateway and the exclusive Loom GPU are quiescent before takeover."""
from __future__ import annotations

import argparse
import json
import math
import socket
import subprocess
import sys
import urllib.error
import urllib.request


def _get_json(url: str, timeout: float = 3.0) -> tuple[int | None, dict | None]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, None
    except (OSError, ValueError, TimeoutError):
        return None, None


def _get_text(url: str, timeout: float = 3.0) -> str | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.read(2_000_000).decode("utf-8", errors="replace")
    except (OSError, TimeoutError):
        return None


def _systemd_state(unit: str) -> tuple[str, str, int] | None:
    result = subprocess.run(
        ["systemctl", "show", "--no-pager", "--property=ActiveState,SubState,MainPID", "--value", unit],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    lines = result.stdout.splitlines()
    if result.returncode != 0 or len(lines) != 3:
        return None
    try:
        return lines[0], lines[1], int(lines[2])
    except ValueError:
        return None


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0):
            return True
    except OSError:
        return False


def _prometheus_values(text: str, metric: str, model: str) -> list[float]:
    values: list[float] = []
    for line in text.splitlines():
        if not line.startswith(metric + "{") or "model=" + json.dumps(model) not in line:
            continue
        fields = line.rsplit(None, 1)
        if len(fields) != 2:
            continue
        try:
            value = float(fields[1])
        except ValueError:
            continue
        if math.isfinite(value):
            values.append(value)
    return values


def _healthy_gateway_is_idle(health: dict | None) -> bool:
    if not isinstance(health, dict) or health.get("ready") is not True:
        return False
    scheduler = health.get("scheduler")
    workers = health.get("workers")
    if not isinstance(scheduler, dict) or not isinstance(workers, dict) or not workers:
        return False
    try:
        if float(scheduler["active_work"]) != 0 or float(scheduler["queued_work"]) != 0:
            return False
        for worker in workers.values():
            stats = worker["engine_stats"]
            if not isinstance(stats, dict):
                return False
            if float(stats["requests_running"]) != 0 or float(stats["requests_waiting"]) != 0:
                return False
    except (KeyError, TypeError, ValueError):
        return False
    return True


def _offline_gateway_is_quiescent(
    gateway_state: tuple[str, str, int] | None,
    listener_open: bool,
    legacy_states: list[tuple[str, str, int] | None],
    loom_status: int | None,
    loom_ready: dict | None,
    metrics: str | None,
    model: str,
    gpu_busy: int | None,
) -> tuple[bool, list[str]]:
    failures: list[str] = []
    if gateway_state is None or gateway_state[0] not in {"activating", "inactive", "failed"} \
            or gateway_state[1] not in {"start-pre", "dead", "failed"} or gateway_state[2] != 0:
        failures.append("gateway_process_not_proven_stopped")
    if listener_open:
        failures.append("gateway_listener_open")
    if not legacy_states or any(state is None or state[0] != "inactive" or state[1] != "dead" or state[2] != 0
                                for state in legacy_states):
        failures.append("incumbent_gpu_worker_not_stopped")
    if loom_status != 200 or not isinstance(loom_ready, dict) \
            or loom_ready.get("status") != "ready" or loom_ready.get("model") != model:
        failures.append("loom_model_not_ready")
    if metrics is None:
        failures.append("loom_metrics_unavailable")
    else:
        active = _prometheus_values(metrics, "loom_serve_model_active_requests", model)
        queued = _prometheus_values(metrics, "loom_serve_model_queued_requests", model)
        admission = _prometheus_values(metrics, "loom_serve_model_admission_open", model)
        if not active or any(value != 0 for value in active):
            failures.append("loom_active_requests_nonzero_or_missing")
        if not queued or any(value != 0 for value in queued):
            failures.append("loom_queued_requests_nonzero_or_missing")
        if not admission or any(value != 1 for value in admission):
            failures.append("loom_admission_not_open")
    if gpu_busy is None or gpu_busy > 2:
        failures.append("integrated_gpu_not_idle")
    return not failures, failures


def qualify(
    gateway_port: int,
    loom_base: str,
    model: str,
    legacy_units: list[str],
    gpu_busy_path: str,
) -> dict:
    health_status, health = _get_json(f"http://127.0.0.1:{gateway_port}/health?strict=true")
    try:
        with open(gpu_busy_path, encoding="ascii") as source:
            gpu_busy = int(source.read().strip())
    except (OSError, ValueError):
        gpu_busy = None
    if health_status == 200:
        if _healthy_gateway_is_idle(health) and gpu_busy is not None and gpu_busy <= 2:
            return {"ok": True, "mode": "healthy_gateway_idle"}
        failures = []
        if not _healthy_gateway_is_idle(health):
            failures.append("gateway_work_not_idle")
        if gpu_busy is None or gpu_busy > 2:
            failures.append("integrated_gpu_not_idle")
        return {"ok": False, "mode": "healthy_gateway_not_quiescent", "failed_checks": failures}

    gateway_state = _systemd_state("aihost-orchestrator-gateway.service")
    listener_open = _port_open(gateway_port)
    legacy_states = [_systemd_state(unit) for unit in legacy_units]
    loom_status, loom_ready = _get_json(loom_base.rstrip("/") + "/ready")
    metrics = _get_text(loom_base.rstrip("/") + "/metrics")
    ok, failures = _offline_gateway_is_quiescent(
        gateway_state, listener_open, legacy_states, loom_status, loom_ready, metrics, model, gpu_busy
    )
    return {
        "ok": ok,
        "mode": "offline_gateway_proven_quiescent",
        "gateway_http_status": health_status,
        "gateway_state": list(gateway_state) if gateway_state else None,
        "legacy_states": [list(state) if state else None for state in legacy_states],
        "loom_status": loom_status,
        "gpu_busy_percent": gpu_busy,
        "failed_checks": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway-port", type=int, required=True)
    parser.add_argument("--loom-base", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--legacy-unit", action="append", default=[])
    parser.add_argument("--gpu-busy-path", required=True)
    args = parser.parse_args()
    record = qualify(args.gateway_port, args.loom_base, args.model, args.legacy_unit, args.gpu_busy_path)
    print(json.dumps(record, sort_keys=True))
    return 0 if record["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
