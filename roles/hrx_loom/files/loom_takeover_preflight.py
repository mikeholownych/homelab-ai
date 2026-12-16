#!/usr/bin/env python3
"""Prove the gateway and the exclusive Loom GPU are quiescent before takeover."""
from __future__ import annotations

import argparse
import http.client
import json
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path


def _gateway_health(
    port: int, token_path: Path = Path("/etc/local-ai/orchestrator/clients/operator.token")
) -> tuple[int | None, dict | None]:
    # Direct loopback connection keeps the bearer out of proxies and redirects.
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        token = token_path.read_text(encoding="ascii").strip()
        if not token or not token.isprintable() or " " in token:
            return None, None
        connection.request("GET", "/health?strict=true", headers={"Authorization": f"Bearer {token}"})
        response = connection.getresponse()
        return response.status, json.load(response) if response.status == 200 else None
    except (OSError, ValueError, http.client.HTTPException):
        return None, None
    finally:
        connection.close()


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


_LABEL = re.compile(r'\s*([a-zA-Z_][a-zA-Z_0-9]*)\s*=\s*("(?:[^"\\]|\\["\\n])*")\s*([,}])')
_SAMPLE = re.compile(r'\s+([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)(?:\s+-?[0-9]+)?\s*')


def _prometheus_values(text: str, metric: str, model: str) -> list[Decimal]:
    """Read Loom gauges without treating a timestamp or a different label as evidence."""
    values: list[Decimal] = []
    for line in text.splitlines():
        line = line.lstrip()
        if not line.startswith(metric + "{"):
            continue
        labels: dict[str, str] = {}
        pos = len(metric) + 1
        while True:
            match = _LABEL.match(line, pos)
            if not match or match[1] in labels:
                return []
            labels[match[1]] = match[2]
            pos = match.end()
            if match[3] == "}":
                break
        if "model" not in labels:
            return []
        if labels["model"] != json.dumps(model, ensure_ascii=False):
            continue
        sample = _SAMPLE.fullmatch(line, pos)
        if not sample:
            return []
        try:
            values.append(Decimal(sample[1]))
        except InvalidOperation:
            return []
    return values


def _zero_counter(value: object) -> bool:
    """Only a JSON number can establish inactivity. A boolean is not a count."""
    return type(value) in (int, float) and value == 0


def _healthy_gateway_is_idle(health: dict | None) -> bool:
    if not isinstance(health, dict) or health.get("ready") is not True:
        return False
    scheduler = health.get("scheduler")
    workers = health.get("workers")
    if not isinstance(scheduler, dict) or not isinstance(workers, dict) or not workers:
        return False
    try:
        if not _zero_counter(scheduler["active_work"]) or not _zero_counter(scheduler["queued_work"]):
            return False
        for worker in workers.values():
            if not isinstance(worker, dict):
                return False
            stats = worker.get("engine_stats")
            if stats is not None:
                if not isinstance(stats, dict):
                    return False
                if not _zero_counter(stats["requests_running"]) or not _zero_counter(stats["requests_waiting"]):
                    return False
                continue

            # Some adapters, including HRX Loom, do not expose engine_stats through the
            # gateway. In that case require both gateway-owned slot counters explicitly.
            capacity = worker.get("capacity")
            drain = worker.get("drain")
            if not isinstance(capacity, dict) or not isinstance(drain, dict):
                return False
            if not _zero_counter(capacity["inflight"]) or not _zero_counter(drain["inflight"]):
                return False
            if drain.get("state") != "active":
                return False
    except (KeyError, TypeError, ValueError):
        return False
    return True


def _healthy_loom_is_idle(status: dict | None, model: str) -> tuple[bool, list[str]]:
    """Require Loom's own registration and request counters to prove quiescence."""
    failures: list[str] = []
    if not isinstance(status, dict):
        return False, ["loom_status_unavailable"]
    entries = status.get("data")
    if not isinstance(entries, list):
        return False, ["loom_status_models_unavailable"]
    matches = [entry for entry in entries if isinstance(entry, dict) and entry.get("id") == model]
    if len(matches) != 1:
        return False, ["loom_model_not_registered_exactly_once"]
    loom = matches[0].get("loom")
    if not isinstance(loom, dict):
        return False, ["loom_model_status_unavailable"]
    if loom.get("registration") != "ready":
        failures.append("loom_model_not_ready")
    if loom.get("parameter_operation") != "idle":
        failures.append("loom_parameter_operation_not_idle")
    model_status = loom.get("status")
    if not isinstance(model_status, dict):
        failures.append("loom_model_admission_status_unavailable")
    else:
        if model_status.get("phase") != "idle" or model_status.get("admission") != "open":
            failures.append("loom_model_admission_not_idle_and_open")
        for field, failure in (
            ("active_requests", "loom_active_requests_nonzero_or_missing"),
            ("queued_requests", "loom_queued_requests_nonzero_or_missing"),
            ("held_requests", "loom_held_requests_nonzero_or_missing"),
            ("tokenizer_requests", "loom_tokenizer_requests_nonzero_or_missing"),
        ):
            if not _zero_counter(model_status.get(field)):
                failures.append(failure)
    parameters = loom.get("parameters")
    primary = parameters.get("primary") if isinstance(parameters, dict) else None
    primary_admission = primary.get("admission") if isinstance(primary, dict) else None
    if not isinstance(primary_admission, dict):
        failures.append("loom_parameter_admission_status_unavailable")
    else:
        # `count` is cumulative (it can remain nonzero after a completed wait).
        # Only the live boolean answers whether parameter admission is waiting now.
        waiting = primary_admission.get("waiting")
        if not isinstance(waiting, bool):
            waiting = True
        if waiting:
            failures.append("loom_parameter_admission_waiting")
    server = status.get("server")
    if not isinstance(server, dict) or not _zero_counter(server.get("held_requests")):
        failures.append("loom_server_held_requests_nonzero_or_missing")
    return not failures, failures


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
    if gpu_busy is None or not 0 <= gpu_busy <= 2:
        failures.append("integrated_gpu_not_idle")
    return not failures, failures


def qualify(
    gateway_port: int,
    loom_base: str,
    model: str,
    legacy_units: list[str],
    gpu_busy_path: str,
) -> dict:
    health_status, health = _gateway_health(gateway_port)
    try:
        with open(gpu_busy_path, encoding="ascii") as source:
            gpu_busy = int(source.read().strip())
    except (OSError, ValueError):
        gpu_busy = None
    if health_status == 200:
        loom_status_code, loom_status = _get_json(loom_base.rstrip("/") + "/v1/status")
        loom_idle, loom_failures = _healthy_loom_is_idle(loom_status if loom_status_code == 200 else None, model)
        if _healthy_gateway_is_idle(health) and loom_idle and gpu_busy is not None and 0 <= gpu_busy <= 2:
            return {"ok": True, "mode": "healthy_gateway_idle"}
        failures = []
        if not _healthy_gateway_is_idle(health):
            failures.append("gateway_work_not_idle")
        if not loom_idle:
            failures.extend(loom_failures)
        if gpu_busy is None or not 0 <= gpu_busy <= 2:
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
