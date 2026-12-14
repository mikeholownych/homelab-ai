"""Bounded, metadata-only incident history for the gateway."""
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
CAUSES = {
    "gpu_driver_fault": ("gpudriverfault", "gpu_driver_fault", "gpureset"),
    "worker_unhealthy": ("workerunhealthy", "worker_unhealthy", "worker", "adapter_unavailable"),
    "circuit_breaker_open": ("circuitbreakeropen", "circuit_breaker_open"),
    "latency_anomaly": ("highttftanomaly", "frequentfailover", "latency_anomaly", "timeout"),
    "cert_or_attestation_expiring": ("certexpiringsoon", "attestationexpiring", "cert_or_attestation_expiring"),
}


def timestamp(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def field(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", value):
        raise ValueError("invalid incident label")
    return value


class Correlator:
    def __init__(self, directory: Path = Path("/var/lib/local-ai/incidents"),
                 traces: Path = DIRECTORY, host: str = "localhost") -> None:
        self.directory, self.traces, self.host = directory, traces, host

    def _event(self, alert: dict, now: float, trace: str = "") -> tuple:
        labels = alert["labels"]
        name = field(labels["alertname"]).lower().removeprefix("aihost")
        cause = next((key for key, names in CAUSES.items() if name in names), "other")
        host = field(labels.get("host") or labels.get("instance") or self.host)
        device = field(next((labels[k] for k in ("worker_id", "worker", "device", "gpu", "model")
                             if labels.get(k)), "host"))
        start = alert.get("startsAt") or ""
        end = alert.get("endsAt") or ""
        expiry = timestamp(end) if end and not end.startswith("0001-") else None
        if trace:
            expiry = timestamp(start) + 60
        resolved = alert.get("status") == "resolved" or (expiry is not None and expiry <= now)
        key = sha256(json.dumps([trace, labels, start], sort_keys=True).encode()).hexdigest()
        return (timestamp(start) if start else now, host, device, key, cause, resolved, expiry, bool(start))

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
                    if 0 <= now - when <= 60 and any(
                            data["error_code"] in names for names in CAUSES.values()):
                        labels = dict(alertname=data["error_code"], host=data.get("host", self.host),
                                      worker_id=data.get("worker_id"), model=data.get("routed_model"))
                        events.append(self._event(dict(labels=labels, startsAt=data["timestamp"]), now, path.name))
                except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
                    continue
            known = {key: row for row in sorted(rows.values(), key=lambda r: r["start"]) for key in row["events"]}
            dirty = set()
            for start, host, device, key, cause, resolved, expiry, dated in sorted(events, key=lambda item: item[:4]):
                row = known.get(key)
                if row and not dated and not resolved and start - row["start"] > 60:
                    row = None
                if row is None:
                    if resolved:
                        continue
                    matches = [r for r in rows.values() if (r["host"], r["device"]) == (host, device)
                               and abs(start - r["start"]) <= 60]
                    row = min(matches, key=lambda r: abs(start - r["start"]), default=None)
                    if row is None:
                        uid = sha256(f"{key}:{start}".encode()).hexdigest()
                        row = dict(id=uid, start=start, host=host, device=device, events={})
                        rows[uid] = row
                    known[key] = row
                event = dict(cause=cause, resolved=resolved, expiry=expiry)
                if row["events"].get(key) != event:
                    row["events"][key] = event
                    dirty.add(row["id"])
            ordered = sorted(rows.values(), key=lambda r: (r["start"], r["id"]), reverse=True)
            for i, row in enumerate(ordered):
                path = self.directory / f"incident-{row['id']}.json"
                if i >= 100:
                    path.unlink(missing_ok=True)
                    continue
                active = [e for e in row["events"].values() if not e["resolved"]
                          and (e["expiry"] is None or e["expiry"] > now)]
                status = "active" if active else "resolved"
                causes = {e["cause"] for e in active or row["events"].values()}
                root = next((c for c in CAUSES if c in causes), "other")
                if row["id"] in dirty or row.get("status") != status or row.get("root_cause") != root:
                    row.update(status=status, root_cause=root)
                    with NamedTemporaryFile("w", dir=self.directory, delete=False) as tmp:
                        json.dump(row, tmp)
                    Path(tmp.name).replace(path)
            return ordered[:100]
