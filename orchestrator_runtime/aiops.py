"""Metadata-only incident history with bounded resolved retention for the gateway."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
import time

from .failures import DIRECTORY

_lock = Lock()
PEER_HOST = "ai-ms-s1-max-01"
PEER_WORKER_ALIASES = {"ms-s1-hrx-loom-qwen4-peer": "ms-s1-hrx-loom-qwen4"}


def canonical_worker_identity(host: str, device: str) -> tuple[str, str]:
    """Attribute peer-proxied MS-S1 workers to their owning host and local worker id."""
    if not isinstance(device, str):
        return host, device
    local = PEER_WORKER_ALIASES.get(device)
    if local is None and device.startswith("ms-s1-") and device.endswith("-peer"):
        local = device[:-5]
    if local:
        return PEER_HOST, local
    return host, device


CAUSES = {
    "gateway_down": ("orchestratorgatewaydown", "gatewaydown"),
    "host_memory": ("hosthighmemoryusage", "hostmemorypressurehigh", "host_memory"),
    "gpu_driver_fault": ("gpudriverfault", "gpu_driver_fault", "gpureset"),
    "worker_unhealthy": ("workerunhealthy", "worker_unhealthy", "worker", "adapter_unavailable"),
    "circuit_breaker_open": ("circuitbreakeropen", "circuit_breaker_open", "circuitbreakerhalfopen", "circuitbreakerflapping"),
    "latency_anomaly": ("highttftanomaly", "frequentfailover", "latency_anomaly", "timeout"),
    "tls_cert_expiring": ("gatewaycertexpiringsoon", "certexpiringsoon", "tls_cert_expiring"),
    "cert_or_attestation_expiring": ("attestationexpiring", "cert_or_attestation_expiring"),
    "engine_stalled": ("enginestalled", "enginestalledcritical", "engine_stalled"),
    "gpu_memory": ("gpumemorypressurewarning", "gpumemorypressurecritical", "gpumemoryexhaustionpredicted",
                   "gttheadroompredicted", "rapidmemoryclimb", "kvcachepressure", "kvcachenearfull",
                   "gpu_memory"),
    "itl_latency": ("itldegradation", "itljitterhigh", "itl_latency"),
    "canary_stale": ("syntheticcanarystale", "syntheticcanaryfailed", "canary_stale"),
    "gpu_power": ("gpuidlepowerhigh", "gpu_power"),
    "observability_failure": ("observabilitydeadman", "aihosttargetdown", "targetdown", "metricsfilestale",
                              "gatewaymetricsscrapefailed", "observability_failure"),
}
ANNOTATION_KEYS = ("summary", "description", "runbook_hint", "current_value", "threshold")
ANNOTATION_LIMIT = 512


def bounded_annotations(raw: object) -> dict[str, str]:
    """Keep only known triage annotations, control-stripped and bounded for incident persistence."""
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key in ANNOTATION_KEYS:
        value = raw.get(key)
        if not isinstance(value, str):
            continue
        cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", value)
        cleaned = " ".join(cleaned.split())
        if cleaned:
            result[key] = cleaned[:ANNOTATION_LIMIT]
    return result


def timestamp(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def field(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", value):
        raise ValueError("invalid incident label")
    return value


def _active(event: dict, now: float) -> bool:
    return not event["resolved"] and (event["expiry"] is None or event["expiry"] > now)


def public_incident(row: dict, now: float) -> dict:
    summary = {key: row[key] for key in ("id", "start", "host", "device", "status", "root_cause")}
    summary["events"] = [
        {"alertname": event.get("alertname", event["cause"]),
         "status": "active" if _active(event, now) else "resolved"}
        for event in row["events"].values()
    ]
    return summary


def _group(cause: str, name: str) -> str:
    if cause == "other":
        return f"other:{name}"
    if cause in {"gateway_down", "host_memory"}:
        return cause
    return "correlated"


class Correlator:
    def __init__(self, directory: Path = Path("/var/lib/local-ai/incidents"),
                 traces: Path = DIRECTORY, host: str = "localhost") -> None:
        self.directory, self.traces, self.host = directory, traces, host

    def _event(self, alert: dict, now: float, trace: str = "") -> tuple:
        labels = alert["labels"]
        alertname = field(labels["alertname"])
        name = alertname.lower().removeprefix("aihost")
        cause = next((key for key, names in CAUSES.items() if name in names), "other")
        host = field(labels.get("host") or labels.get("instance") or self.host)
        device = field(next((labels[k] for k in ("worker_id", "worker", "device", "gpu", "model")
                             if labels.get(k)), "host"))
        host, device = canonical_worker_identity(host, device)
        start = alert.get("startsAt") or ""
        end = alert.get("endsAt") or ""
        expiry = timestamp(end) if end and not end.startswith("0001-") else None
        if trace:
            expiry = timestamp(start) + 60
        resolved = alert.get("status") == "resolved" or (expiry is not None and expiry <= now)
        key = sha256(json.dumps([trace, labels, start], sort_keys=True).encode()).hexdigest()
        return (timestamp(start) if start else now, host, device, key, cause, resolved, expiry, bool(start),
                alertname, bool(trace), bounded_annotations(alert.get("annotations")))

    def update(self, alerts: list[dict], now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        events = [self._event(a, now) for a in alerts]
        with _lock:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o750)
            rows = {}
            for path in self.directory.glob("incident-*.json"):
                row = json.loads(path.read_text())
                rows[row["id"]] = row
            for path in self.traces.glob("*.json"):
                try:
                    data = json.loads(path.read_text())
                    when = timestamp(data["timestamp"])
                    if when <= now and any(
                            data["error_code"] in names for names in CAUSES.values()):
                        labels = dict(alertname=data["error_code"], host=data.get("host", self.host),
                                      worker_id=data.get("worker_id"), model=data.get("routed_model"))
                        events.append(self._event(dict(labels=labels, startsAt=data["timestamp"]), now, path.name))
                except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
                    continue
            known: dict[str, dict] = {}
            dirty = set()
            for row in sorted(rows.values(), key=lambda r: (r["start"], r["id"])):
                for key in row["events"]:
                    # Older versions copied ongoing alerts into later windows.
                    # Only the latest copy can receive updates for this key.
                    previous = known.get(key)
                    if previous and _active(previous["events"][key], now):
                        previous["events"][key]["resolved"] = True
                        dirty.add(previous["id"])
                    known[key] = row
            for item in sorted(events, key=lambda item: item[:4]):
                start, host, device, key, cause, resolved, expiry, dated, name, trace, annotations = item
                row = known.get(key)
                if (row and not dated and not resolved and start - row["start"] > 60
                        and not _active(row["events"][key], now)):
                    row = None
                if row and row["events"][key]["resolved"] and not resolved:
                    # Only a new start (or a new undated window above) can reopen.
                    continue
                if row is None:
                    if resolved and not trace:
                        continue
                    matches = [r for r in rows.values() if (r["host"], r["device"]) == (host, device)
                               and abs(start - r["start"]) <= 60
                               and any(_group(e["cause"], e.get("alertname", "")) == _group(cause, name)
                                       for e in r["events"].values())]
                    row = min(matches, key=lambda r: abs(start - r["start"]), default=None)
                    if row is None:
                        uid = sha256(f"{key}:{start}".encode()).hexdigest()
                        row = dict(id=uid, start=start, host=host, device=device, events={})
                        rows[uid] = row
                    known[key] = row
                event = dict(alertname=name, cause=cause, resolved=resolved, expiry=expiry, annotations=annotations)
                if row["events"].get(key) != event:
                    row["events"][key] = event
                    dirty.add(row["id"])
            ordered = sorted(rows.values(), key=lambda r: (r["start"], r["id"]), reverse=True)
            active_ids = {r["id"] for r in ordered if any(_active(e, now) for e in r["events"].values())}
            remaining = max(0, 100 - len(active_ids))
            retained = []
            for row in ordered:
                path = self.directory / f"incident-{row['id']}.json"
                if row["id"] not in active_ids and not remaining:
                    path.unlink(missing_ok=True)
                    continue
                retained.append(row)
                if row["id"] not in active_ids:
                    remaining -= 1
                active = [e for e in row["events"].values() if _active(e, now)]
                status = "active" if active else "resolved"
                causes = {e["cause"] for e in active or row["events"].values()}
                root = next((c for c in CAUSES if c in causes), "other")
                if row["id"] in dirty or row.get("status") != status or row.get("root_cause") != root:
                    row.update(status=status, root_cause=root)
                    with NamedTemporaryFile("w", dir=self.directory, delete=False) as tmp:
                        json.dump(row, tmp)
                    Path(tmp.name).replace(path)
            return retained
