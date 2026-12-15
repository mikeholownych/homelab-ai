"""Appliance-local verifier, executed only through Ansible; emit no credentials."""
import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.request
import uuid


def check_scheduler(scheduler: dict, inputs: dict) -> None:
    active = int(inputs.get("expected_gateway_workers", len(inputs["workers"])))
    configured = int(inputs.get("configured_gateway_workers", active))
    for field, expected in (("available_workers", active), ("configured_workers", configured)):
        if type(scheduler.get(field)) is not int or scheduler[field] != expected:
            raise AssertionError(f"unexpected {field}, expected {expected}")


def main():
    inputs = json.load(sys.stdin)
    base = "http://127.0.0.1:" + str(inputs["gateway_port"])
    operator = Path("/etc/local-ai/orchestrator/clients/operator.token").read_text().strip()

    def request(path, key=operator, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, headers={
            "Authorization": "Bearer " + key, "Content-Type": "application/json",
            "Cache-Control": "no-store", "X-AIHost-Cache": "bypass", "X-AIHost-Reasoning": "off"})
        with urllib.request.urlopen(req, timeout=120) as response:
            return json.load(response)

    services = {}
    for worker in inputs["workers"].values():
        output = subprocess.check_output(["systemctl", "show", worker["service_name"],
            "--property=ActiveState,SubState,MainPID,NRestarts,ActiveEnterTimestamp,ExecMainStartTimestamp"], text=True)
        state = dict(line.split("=", 1) for line in output.splitlines())
        if state["ActiveState"] != "active" or int(state["MainPID"]) <= 0:
            raise AssertionError(worker["service_name"])
        services[worker["service_name"]] = state
    candidates = subprocess.check_output(["systemctl", "list-units", "--all", "--plain", "--no-legend",
                                          "aihost-llama-candidate*.service"], text=True)
    if any(" running " in line or " activating " in line for line in candidates.splitlines()):
        raise AssertionError(candidates)
    health = request("/health?strict=true")
    check_scheduler(health["scheduler"], inputs)
    registry_digest = hashlib.sha256(Path("/etc/local-ai/orchestrator/clients.json").read_bytes()).hexdigest()
    gateway = subprocess.check_output(["systemctl", "show", "aihost-orchestrator-gateway.service",
                                       "--property=ActiveState,WorkingDirectory"], text=True)
    properties = dict(line.split("=", 1) for line in gateway.splitlines() if "=" in line)
    if properties.get("ActiveState") != "active":
        raise AssertionError("gateway is not active")
    release = properties.get("WorkingDirectory")
    if not release or release != inputs["gateway_release"]:
        raise AssertionError("gateway release directory mismatch")
    kernel = subprocess.check_output(["uname", "-r"], text=True).strip()
    before = inputs.get("baseline")
    stage = inputs.get("verification_stage", "restored")
    if stage == "baseline":
        if before is not None:
            raise AssertionError("unexpected prior evidence during baseline capture")
    elif stage == "restored":
        if not isinstance(before, dict) or not all(before.get(key) is True for key in (
                "appliance_verified", "tls_verified", "production_verified")):
            raise AssertionError("missing verified production baseline")
        if before.get("gateway_release") != release:
            raise AssertionError("gateway release changed since baseline")
        prior = before.get("services")
        if not isinstance(prior, dict) or prior.keys() != services.keys():
            raise AssertionError("production service set changed")
        for service in prior.values():
            if (not isinstance(service, dict) or service.get("ActiveState") != "active"
                    or not isinstance(service.get("MainPID"), str)
                    or not re.fullmatch(r"[1-9][0-9]*", service["MainPID"])):
                raise AssertionError("invalid baseline service identity")
        if before.get("registry_sha256") != registry_digest:
            raise AssertionError("client registry changed")
        for name, state in services.items():
            if name != inputs["replaced_service"] and state != before["services"][name]:
                raise AssertionError("unaffected worker changed")
        if before.get("kernel") != kernel:
            raise AssertionError("kernel changed")
    else:
        raise AssertionError("invalid verification stage")
    print(json.dumps({"checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "services": services, "gateway_release": release,
        "registry_sha256": registry_digest, "scheduler": health["scheduler"],
        "kernel": kernel,
        "appliance_verified": True}, sort_keys=True))


if __name__ == "__main__":
    main()
