"""Publish VMAlert outage transitions locally even when the gateway is unreachable."""
import json
import re
import sys
from http.client import HTTPConnection
from pathlib import Path

OUTAGES = {"OrchestratorGatewayDown", "AihostTargetDown", "AihostGatewayDown"}


def firing(port: int) -> set[str]:
    connection = HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        connection.request("GET", "/api/v1/alerts")
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"VMAlert returned HTTP {response.status}")
        payload = json.load(response)
    finally:
        connection.close()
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


def notify(port: int, directory: Path) -> None:
    state = directory / "outages.json"
    previous = set(json.loads(state.read_text())) if state.exists() else set()
    current = firing(port)
    for event in sorted(current - previous):
        print(f"<2>FIRING {event}", flush=True)
    for event in sorted(previous - current):
        print(f"<5>RESOLVED {event}", flush=True)
    if current != previous:
        temporary = state.with_suffix(".tmp")
        temporary.write_text(json.dumps(sorted(current)))
        temporary.replace(state)


if __name__ == "__main__":
    notify(int(sys.argv[1]), Path(sys.argv[2]))
