"""Operator-initiated incident actions. Only policy constants reach the executor."""
from collections.abc import Callable
import fcntl
import json
import os
from pathlib import Path
import re
import time

PRIMARY = "ai-5820-01"
PEER = "ai-ms-s1-max-01"
TLS_CERT_RUNBOOK = "gateway-tls-cert-renewal"
PEER_WORKER_ALIASES = {"ms-s1-hrx-loom-qwen4-peer": "ms-s1-hrx-loom-qwen4"}
WORKERS = {
    (PRIMARY, "b0-live-minicpm5-gpu0"): "aihost-llama-gpu0.service",
    (PRIMARY, "b0-live-strata-deep-worker"): "aihost-strata-worker.service",
    (PEER, "ms-s1-hrx-loom-qwen4"): "aihost-hrx-loom.service",
    (PEER, "ms-s1-hrx-loom-qwen4-peer"): "aihost-hrx-loom.service",
}
GPUS = {(PRIMARY, "0"): "b0-live-minicpm5-gpu0", (PRIMARY, "1"): "b0-live-strata-deep-worker",
        (PEER, "0"): "ms-s1-hrx-loom-qwen4"}
CAUSES = {"gpu_driver_fault", "worker_unhealthy", "cert_or_attestation_expiring", "tls_cert_expiring"}


def canonical_target(host: str | None, device: str | None) -> tuple[str | None, str | None]:
    """Resolve peer-proxied MS-S1 worker aliases to their owning host and local worker id."""
    if not isinstance(device, str):
        return host, device
    local = PEER_WORKER_ALIASES.get(device)
    if local is None and device.startswith("ms-s1-") and device.endswith("-peer"):
        local = device[:-5]
    if local:
        return PEER, local
    return host, device


def plan(row: dict) -> tuple[str, str, str] | None:
    host, device, cause = (row.get(key) for key in ("host", "device", "root_cause"))
    host, device = canonical_target(host, device)
    if row.get("status") != "active" or host not in (PRIMARY, PEER) or cause not in CAUSES:
        return None
    if cause == "tls_cert_expiring":
        return host, "runbook", TLS_CERT_RUNBOOK
    if cause == "cert_or_attestation_expiring":
        return host, "start", "aihost-qualification-canary.service"
    if cause == "gpu_driver_fault":
        device = GPUS.get((host, device), device)
    unit = WORKERS.get((host, device))
    return (host, "restart", unit) if unit else None


def remediate(row: dict, path: Path, execute: Callable, health: Callable, *,
              apply: bool = False, now: float | None = None, available: Callable[[], bool] | None = None) -> dict:
    uid = row.get("id", "")
    valid = isinstance(uid, str) and bool(re.fullmatch("[a-f0-9]{64}", uid))
    choice = plan(row) if valid else None
    cause = row.get("root_cause")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a+", encoding="utf8") as audit:
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.fchmod(fd, 0o600)
        now = time.time() if now is None else now
        entry = dict(incident_id=uid if valid else "invalid", root_cause=cause if cause in CAUSES else "unknown",
                     action=":".join(choice) if choice else "none", post_health_status=None)

        def record(outcome: str) -> dict:
            item = dict(entry, timestamp=now, outcome=outcome)
            audit.write(json.dumps(item) + "\n")
            audit.flush()
            os.fsync(fd)
            return item

        # Repair only an interrupted final append. Never skip corruption inside the audit.
        audit.seek(0)
        while True:
            offset = audit.tell()
            line = audit.readline()
            if not line:
                break
            if not line.endswith("\n"):
                try:
                    json.loads(line)
                except json.JSONDecodeError:
                    audit.seek(offset)
                    audit.truncate()
                    record("truncated_tail")
                else:
                    audit.write("\n")
                    audit.flush()
                break

        if not choice:
            return record("rejected")
        host, verb, unit = choice
        audit.seek(0)
        recent = 0
        for line in audit:
            previous = json.loads(line)
            if previous["outcome"] != "reserved":
                continue
            elapsed = now - previous["timestamp"]
            if elapsed < 600 and previous["action"] == entry["action"]:
                return record("cooldown")
            recent += elapsed < 3600
        if recent >= 2:
            return record("rate_limited")
        if not apply:
            return record("dry_run")
        if verb == "runbook":
            # Explicit operator runbook: never auto-mutate TLS material from the incident loop.
            return record("manual_review")
        if available is not None and not available():
            return record("controller_busy")
        # Charge before dispatch so a timeout or crash cannot bypass either limit.
        record("reserved")
        try:
            execute(host, verb, unit)
        except Exception:
            return record("failed")
        try:
            entry["post_health_status"] = int(health(host))
        except Exception:
            return record("health_unavailable")
        return record("executed" if entry["post_health_status"] == 200 else "unhealthy")
