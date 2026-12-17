"""Publish VMAlert outage transitions locally even when the gateway is unreachable.

Also acts as an independent dead-man's switch for the observability stack: VictoriaMetrics
health, vmalert rule health, Alloy component health, and synthetic-canary freshness are
probed directly from this timer rather than relying on vmalert to evaluate its own outage.
"""
import argparse
import json
import re
import sys
import time
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlencode

OUTAGES = {"OrchestratorGatewayDown", "AihostTargetDown", "AihostGatewayDown"}
DEADMAN_INSTANCE = "grafana"
CANARY_STALE_SECONDS = 1200


def _request(port: int, path: str, timeout: int = 4) -> tuple[int, bytes]:
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read(1024 * 1024)
        return response.status, body
    finally:
        connection.close()


def firing(port: int) -> set[str]:
    status, body = _request(port, "/api/v1/alerts")
    if status != 200:
        raise RuntimeError(f"VMAlert returned HTTP {status}")
    payload = json.loads(body)
    if payload["status"] != "success" or not isinstance(payload["data"]["alerts"], list):
        raise ValueError("VMAlert alert list unavailable")
    current = set()
    for alert in payload["data"]["alerts"]:
        labels = alert["labels"]
        name = labels["alertname"]
        if name not in OUTAGES:
            continue
        if alert["state"] not in {"firing", "inactive", "pending"}:
            raise ValueError("Unknown outage state")
        if alert["state"] == "firing":
            instance = labels["instance"]
            if not re.fullmatch(r"[a-zA-Z0-9_.:\[\]-]+", instance):
                raise ValueError("Invalid outage instance")
            current.add(f"{name} instance={instance}")
    return current


def vm_health(port: int) -> None:
    status, body = _request(port, "/health")
    if status != 200 or body.strip().upper() != b"OK":
        raise ValueError("VictoriaMetrics health check failed")


def vmalert_health(port: int) -> None:
    status, body = _request(port, "/api/v1/rules")
    if status != 200:
        raise RuntimeError(f"VMAlert rules returned HTTP {status}")
    payload = json.loads(body)
    data = payload.get("data")
    if payload.get("status") != "success" or not isinstance(data, dict):
        raise ValueError("VMAlert rules unavailable")
    groups = data.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("VMAlert rule groups missing")
    for group in groups:
        if group.get("health") not in (None, "", "ok"):
            raise ValueError("VMAlert group health is not ok")
        rules = group.get("rules")
        if not isinstance(rules, list):
            raise ValueError("VMAlert rule list malformed")
        for rule in rules:
            if rule.get("health") not in (None, "", "ok") or rule.get("lastError"):
                raise ValueError("VMAlert rule evaluation error")


def alloy_health(port: int) -> None:
    status, body = _request(port, "/api/v0/web/components")
    if status != 200:
        raise RuntimeError(f"Alloy components returned HTTP {status}")
    components = json.loads(body)
    if not isinstance(components, list) or not components:
        raise ValueError("Alloy component list unavailable")
    names = {component.get("name") for component in components if isinstance(component, dict)}
    if "prometheus.scrape" not in names or "prometheus.remote_write" not in names:
        raise ValueError("Alloy scrape/remote-write components missing")
    healthy = False
    for component in components:
        if not isinstance(component, dict):
            raise ValueError("Alloy component malformed")
        health = component.get("health")
        if isinstance(health, dict) and health.get("state"):
            healthy = True
            if health["state"] != "healthy":
                raise ValueError("Alloy component unhealthy")
    if not healthy:
        raise ValueError("Alloy component health unavailable")


def canary_stale(port: int, now: float | None = None) -> bool:
    query = urlencode({"query": "max_over_time(aihost_synthetic_canary_last_success_timestamp_seconds[30m])"})
    status, body = _request(port, f"/api/v1/query?{query}")
    if status != 200:
        raise RuntimeError(f"VictoriaMetrics query returned HTTP {status}")
    payload = json.loads(body)
    if payload.get("status") != "success":
        raise ValueError("VictoriaMetrics query unavailable")
    result = payload.get("data", {}).get("result")
    if not isinstance(result, list) or not result:
        return True
    value = result[0].get("value")
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("VictoriaMetrics sample malformed")
    last_success = float(value[1])
    return last_success <= 0 or (time.time() if now is None else now) - last_success > CANARY_STALE_SECONDS


def deadman_problems(vmalert_port: int, vm_port: int = 8428, alloy_port: int = 12345) -> set[str]:
    problems: set[str] = set()
    try:
        vm_health(vm_port)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        problems.add("victoriametrics")
    else:
        try:
            if canary_stale(vm_port):
                problems.add("canary")
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            problems.add("canary")
    try:
        vmalert_health(vmalert_port)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        problems.add("vmalert")
    try:
        alloy_health(alloy_port)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        problems.add("alloy")
    return problems


def publish_deadman_metrics(vm_port: int, problems: set[str], now: float | None = None, timeout: int = 4) -> None:
    """Emit dead-man health to VictoriaMetrics so dashboards and alerts can detect timer stalls."""
    stamp = time.time() if now is None else now
    stamp_ms = int(stamp * 1000)
    healthy = 0 if problems else 1
    body = (
        f'aihost_deadman_healthy{{instance="{DEADMAN_INSTANCE}"}} {healthy} {stamp_ms}\n'
        f'aihost_deadman_last_check_timestamp_seconds{{instance="{DEADMAN_INSTANCE}"}} {stamp:.6f} {stamp_ms}\n'
    ).encode()
    connection = HTTPConnection("127.0.0.1", vm_port, timeout=timeout)
    try:
        connection.request("POST", "/api/v1/import/prometheus", body=body,
                           headers={"Content-Type": "text/plain; charset=utf-8"})
        response = connection.getresponse()
        response.read()
        if response.status not in (200, 204):
            raise RuntimeError(f"VictoriaMetrics import returned HTTP {response.status}")
    finally:
        connection.close()


def _publish_events(previous: set[str], current: set[str]) -> None:
    for event in sorted(current - previous):
        print(f"<2>FIRING {event}", flush=True)
    for event in sorted(previous - current):
        print(f"<5>RESOLVED {event}", flush=True)


def _write_state(path: Path, values: set[str]) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(sorted(values)))
    temporary.replace(path)


def notify(port: int, directory: Path, vm_port: int = 8428, alloy_port: int = 12345) -> bool:
    ok = True

    state = directory / "outages.json"
    previous = set(json.loads(state.read_text())) if state.exists() else set()
    try:
        current = firing(port)
        _publish_events(previous, current)
        if current != previous:
            _write_state(state, current)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, json.JSONDecodeError):
        # Keep the last known outage state when VMAlert cannot answer; dead-man below reports it.
        ok = False
        deadman_extra = {"vmalert-alerts"}
    else:
        deadman_extra = set()

    deadman_state = directory / "deadman.json"
    previous_deadman = set(json.loads(deadman_state.read_text())) if deadman_state.exists() else set()
    problems = deadman_problems(port, vm_port, alloy_port) | deadman_extra
    try:
        publish_deadman_metrics(vm_port, problems)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        ok = False
        print(f"dead-man metric publish failed: {error}", file=sys.stderr)
    current_deadman = {
        f"ObservabilityDeadman instance={DEADMAN_INSTANCE} component={component}"
        for component in problems
    }
    _publish_events(previous_deadman, current_deadman)
    if current_deadman != previous_deadman:
        _write_state(deadman_state, current_deadman)
    if problems:
        ok = False
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("port", type=int)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--vm-port", type=int, default=8428)
    parser.add_argument("--alloy-port", type=int, default=12345)
    args = parser.parse_args()
    sys.exit(0 if notify(args.port, args.directory, args.vm_port, args.alloy_port) else 1)
