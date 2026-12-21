"""Metadata-only incident history with bounded resolved retention for the gateway.

Also owns the closed-loop incident state machine (OPEN -> REMEDIATING -> VERIFYING -> CLOSED /
manual_review) and the bounded post-mortem incident memory used by aiops-rca.
"""
from datetime import datetime
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
import time
from statistics import median

from .failures import DIRECTORY

_lock = Lock()
PEER_HOST = "ai-ms-s1-max-01"
PEER_WORKER_ALIASES = {"ms-s1-hrx-loom-qwen4-peer": "ms-s1-hrx-loom-qwen4"}

LIFECYCLE_OPEN = "open"
LIFECYCLE_REMEDIATING = "remediating"
LIFECYCLE_VERIFYING = "verifying"
LIFECYCLE_CLOSED = "closed"
LIFECYCLE_MANUAL_REVIEW = "manual_review"
LIFECYCLE_STATES = {
    LIFECYCLE_OPEN, LIFECYCLE_REMEDIATING, LIFECYCLE_VERIFYING,
    LIFECYCLE_CLOSED, LIFECYCLE_MANUAL_REVIEW,
}
VERIFICATION_WINDOW_SECONDS = 120
FLAP_WINDOW_SECONDS = 900
MEMORY_PATH = Path(os.environ.get("AIHOST_AIOPS_MEMORY_PATH", "/var/lib/local-ai/aiops/incident-memory.jsonl"))
MEMORY_MAX_BYTES = 2 * 1024 * 1024
MEMORY_MAX_RECORDS = 1000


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
    "predictive_warning": ("kvcacheexhaustionpredicted", "gpumemoryleakpredicted",
                           "decodethroughputdegradation", "predictive_warning"),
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
        cleaned = re_sub_control(value)
        if cleaned:
            result[key] = cleaned[:ANNOTATION_LIMIT]
    return result


def re_sub_control(value: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", value)
    return " ".join(cleaned.split())


def timestamp(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def field(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", value):
        raise ValueError("invalid incident label")
    return value


def _active(event: dict, now: float) -> bool:
    return not event["resolved"] and (event["expiry"] is None or event["expiry"] > now)


def _row_state(row: dict, now: float) -> str:
    state = row.get("state")
    if state in LIFECYCLE_STATES:
        return str(state)
    return LIFECYCLE_OPEN if any(_active(e, now) for e in row.get("events", {}).values()) else LIFECYCLE_CLOSED


def public_incident(row: dict, now: float) -> dict:
    summary = {key: row[key] for key in ("id", "start", "host", "device", "status", "root_cause")}
    state = _row_state(row, now)
    summary["state"] = state
    for key in ("reason", "action", "outcome", "verification_deadline", "closed_at", "escalated_at",
                "flap_detected", "remediation_frozen", "historical_context", "pre_post_journal",
                "rca_context"):
        if key in row:
            summary[key] = row[key]
    summary["events"] = [
        {"alertname": event.get("alertname", event["cause"]),
         "status": "active" if _active(event, now) else "resolved"}
        for event in row["events"].values()
    ]
    return summary


def _group(cause: str, name: str) -> str:
    if cause == "other":
        return f"other:{name}"
    if cause in {"gateway_down", "host_memory", "predictive_warning"}:
        return cause
    return "correlated"


class IncidentMemory:
    """Bounded, atomic JSONL store of closed/escalated incidents for RCA context."""

    def __init__(self, path: Path | str = MEMORY_PATH, max_bytes: int = MEMORY_MAX_BYTES,
                 max_records: int = MEMORY_MAX_RECORDS) -> None:
        self.path = Path(path)
        self.max_bytes = max(256, int(max_bytes))
        self.max_records = max(1, int(max_records))

    def _lock_path(self) -> Path:
        return self.path.with_suffix(self.path.suffix + ".lock")

    def _read_unlocked(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        records = []
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                records.append(item)
        return records

    def _write_unlocked(self, records: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Prune oldest records by count and serialized byte size.
        records = records[-self.max_records:]
        while records:
            body = "".join(json.dumps(item, sort_keys=True, separators=(",", ":")) + "\n" for item in records)
            if len(body.encode("utf-8")) <= self.max_bytes:
                break
            records = records[1:]
        body = "".join(json.dumps(item, sort_keys=True, separators=(",", ":")) + "\n" for item in records)
        with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, prefix=".incident-memory-",
                                delete=False) as tmp:
            tmp.write(body)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.chmod(tmp.name, 0o600)
        os.replace(tmp.name, self.path)
        try:
            directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError:
            pass

    def add(self, record: dict) -> dict:
        record = dict(record)
        host, worker = canonical_worker_identity(record.get("host"), record.get("worker", record.get("device")))
        record["host"], record["worker"] = host, worker
        record.pop("device", None)
        record["cause"] = record.get("cause") or record.get("root_cause")
        record.pop("root_cause", None)
        record.setdefault("schema_version", 1)
        record.setdefault("timestamp", time.time())
        annotations = record.get("annotations", record.get("alert_annotations", {}))
        record["annotations"] = bounded_annotations(annotations) if isinstance(annotations, dict) else {}
        record.pop("alert_annotations", None)
        if record.get("mttr_seconds") is not None:
            try:
                record["mttr_seconds"] = round(max(0.0, float(record["mttr_seconds"])), 3)
            except (TypeError, ValueError):
                record["mttr_seconds"] = None
        for key in ("rca_signatures", "key_log_signatures"):
            if key in record and not isinstance(record[key], list):
                record[key] = [str(record[key])[:200]]
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._lock_path().open("a+", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            os.chmod(self._lock_path(), 0o600)
            records = self._read_unlocked()
            records.append(record)
            self._write_unlocked(records)
        return record

    def record(self, record: dict | None = None, **fields) -> dict:
        return self.add({**(record or {}), **fields})

    def records(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self._lock_path().open("a+", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            return self._read_unlocked()

    def query(self, host: str, worker: str, cause: str, limit: int = 3) -> list[dict]:
        host, worker = canonical_worker_identity(host, worker)
        matches = [
            item for item in self.records()
            if canonical_worker_identity(item.get("host"), item.get("worker")) == (host, worker)
            and item.get("cause") == cause
        ]
        return matches[-max(0, int(limit)):][::-1]

    def summary(self, host: str, worker: str, cause: str) -> str:
        matches = self.query(host, worker, cause, limit=3)
        if not matches:
            return ""
        verified = sum(1 for item in matches if item.get("outcome") == "verified_closed")
        success_rate = round(100 * verified / len(matches))
        mttrs = [float(item["mttr_seconds"]) for item in matches
                 if isinstance(item.get("mttr_seconds"), (int, float)) and not isinstance(item.get("mttr_seconds"), bool)]
        mttr_text = f"{median(mttrs):.0f}s" if mttrs else "unknown"
        latest = matches[0]
        action = latest.get("action_taken") or "none"
        outcome = latest.get("outcome") or "unknown"
        return (f"{len(matches)} prior matches on {host}/{worker}/{cause}; "
                f"last action {action} ({outcome}); success rate {success_rate}% ({verified}/{len(matches)}); "
                f"median MTTR {mttr_text}")


def _close_flap_match(rows: dict[str, dict], row: dict, cause: str, start: float, now: float) -> dict | None:
    host, device = row.get("host"), row.get("device")
    best = None
    for other in rows.values():
        if other["id"] == row["id"] or (other.get("host"), other.get("device")) != (host, device):
            continue
        if other.get("root_cause") != cause or other.get("outcome") != "verified_closed":
            continue
        closed_at = other.get("closed_at")
        if not isinstance(closed_at, (int, float)):
            continue
        if 0 <= start - closed_at <= FLAP_WINDOW_SECONDS or 0 <= now - closed_at <= FLAP_WINDOW_SECONDS:
            if best is None or closed_at > best["closed_at"]:
                best = other
    return best


class Correlator:
    def __init__(self, directory: Path = Path("/var/lib/local-ai/incidents"),
                 traces: Path = DIRECTORY, host: str = "localhost",
                 memory_store: IncidentMemory | None = None, memory_path: Path | None = None) -> None:
        self.directory, self.traces, self.host = directory, traces, host
        self.memory = memory_store if memory_store is not None else (
            IncidentMemory(memory_path) if memory_path is not None else None)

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

    def _rows_unlocked(self) -> dict[str, dict]:
        rows = {}
        if self.directory.exists():
            for path in self.directory.glob("incident-*.json"):
                try:
                    row = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue
                if isinstance(row, dict) and isinstance(row.get("id"), str):
                    rows[row["id"]] = row
        return rows

    def _load_row(self, incident_id: str) -> tuple[Path, dict]:
        path = self.directory / f"incident-{incident_id}.json"
        return path, json.loads(path.read_text())

    def _persist_row(self, row: dict) -> None:
        path = self.directory / f"incident-{row['id']}.json"
        with NamedTemporaryFile("w", dir=self.directory, delete=False) as tmp:
            json.dump(row, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        Path(tmp.name).replace(path)

    def _mutate(self, incident_id: str, change, now: float | None = None) -> dict | None:
        if not isinstance(incident_id, str) or not re.fullmatch("[0-9a-f]{64}", incident_id):
            return None
        now = time.time() if now is None else now
        with _lock:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o750)
            try:
                _, row = self._load_row(incident_id)
            except (OSError, ValueError):
                return None
            change(row, now)
            self._persist_row(row)
            return row

    def mark_remediating(self, incident_id: str, action: str, now: float | None = None) -> dict | None:
        now = time.time() if now is None else now

        def change(row: dict, ts: float) -> None:
            row["state"] = LIFECYCLE_REMEDIATING
            row["status"] = "active"
            row["action"] = action
            row["remediation_started_at"] = ts
            row.pop("reason", None)

        return self._mutate(incident_id, change, now)

    def mark_verifying(self, incident_id: str, action: str | None = None, now: float | None = None,
                       *, pre_journal: str = "", post_journal: str = "", rca_context: str = "") -> dict | None:
        now = time.time() if now is None else now

        def change(row: dict, ts: float) -> None:
            row["state"] = LIFECYCLE_VERIFYING
            row["status"] = "active"
            row["verification_started_at"] = ts
            row["verification_deadline"] = ts + VERIFICATION_WINDOW_SECONDS
            if action is not None:
                row["action"] = action
            if pre_journal or post_journal:
                row["pre_post_journal"] = {
                    "pre": str(pre_journal)[:4096], "post": str(post_journal)[:4096],
                }
            if rca_context:
                row["rca_context"] = str(rca_context)[:8192]
            row.pop("reason", None)

        return self._mutate(incident_id, change, now)

    def record_remediation_result(self, incident_id: str, outcome: str, action: str | None = None,
                                  now: float | None = None, **context) -> dict | None:
        if outcome in {"executed", "success", "succeeded"}:
            return self.mark_verifying(incident_id, action, now, **context)
        return self.escalate(incident_id, reason=f"remediation_{outcome}", now=now, **context)

    def _memory_record(self, row: dict, outcome: str, now: float) -> None:
        if self.memory is None:
            return
        start = row.get("start")
        mttr = max(0.0, now - float(start)) if isinstance(start, (int, float)) else None
        journal = row.get("pre_post_journal") or {}
        signatures = [line.strip()[:200] for line in
                      (journal.get("post") or journal.get("pre") or "").splitlines()
                      if line.strip()][:5]
        if row.get("rca_context"):
            signatures.append(str(row.get("rca_context"))[:200])
        self.memory.add({
            "incident_id": row.get("id"), "host": row.get("host"), "worker": row.get("device"),
            "cause": row.get("root_cause"), "timestamp": now, "outcome": outcome,
            "action_taken": row.get("action"), "mttr_seconds": mttr,
            "annotations": {k: v for event in row.get("events", {}).values()
                            for k, v in (event.get("annotations") or {}).items()},
            "rca_signatures": signatures,
            "key_log_signatures": signatures,
            "rca_context": row.get("rca_context", ""),
            "pre_post_journal": journal,
        })

    def escalate(self, incident_id: str, reason: str = "manual_review", now: float | None = None,
                 *, pre_journal: str | None = None, post_journal: str | None = None,
                 rca_context: str | None = None, flap_detected: bool = False,
                 outcome: str = "escalated_failed") -> dict | None:
        now = time.time() if now is None else now

        def change(row: dict, ts: float) -> None:
            row["state"] = LIFECYCLE_MANUAL_REVIEW
            row["status"] = "active"
            row["reason"] = reason
            row["remediation_frozen"] = True
            row["escalated_at"] = ts
            row["outcome"] = outcome
            if flap_detected:
                row["flap_detected"] = True
            if pre_journal is not None or post_journal is not None:
                row["pre_post_journal"] = {
                    "pre": str(pre_journal or row.get("pre_post_journal", {}).get("pre", ""))[:4096],
                    "post": str(post_journal or row.get("pre_post_journal", {}).get("post", ""))[:4096],
                }
            if rca_context is not None:
                row["rca_context"] = str(rca_context)[:8192]
            row.setdefault("pre_post_journal", {"pre": "", "post": ""})
            row.setdefault("rca_context", "")

        row = self._mutate(incident_id, change, now)
        if row is not None:
            self._memory_record(row, outcome, now)
        return row

    def verify(self, incident_id: str, *, health_ok: bool = True, canary_ok: bool = True,
               alert_resolved: bool | None = None, now: float | None = None,
               pre_journal: str | None = None, post_journal: str | None = None,
               rca_context: str | None = None) -> dict | None:
        now = time.time() if now is None else now
        escalated_result: dict | None = None

        def change(row: dict, ts: float) -> None:
            nonlocal escalated_result
            if alert_resolved is None:
                active_causes = {event["cause"] for event in row.get("events", {}).values() if _active(event, ts)}
                alert_ok = not active_causes
            else:
                alert_ok = bool(alert_resolved)
            row["verification"] = {"health_ok": bool(health_ok), "canary_ok": bool(canary_ok),
                                   "alert_resolved": alert_ok, "checked_at": ts}
            if pre_journal is not None or post_journal is not None:
                journal = row.setdefault("pre_post_journal", {"pre": "", "post": ""})
                if pre_journal is not None:
                    journal["pre"] = str(pre_journal)[:4096]
                if post_journal is not None:
                    journal["post"] = str(post_journal)[:4096]
            if rca_context is not None:
                row["rca_context"] = str(rca_context)[:8192]
            if not (health_ok and canary_ok):
                row["state"] = LIFECYCLE_MANUAL_REVIEW
                row["status"] = "active"
                row["reason"] = "verification_failed"
                row["remediation_frozen"] = True
                row["escalated_at"] = ts
                row["outcome"] = "escalated_failed"
                row.setdefault("pre_post_journal", {"pre": "", "post": ""})
                row.setdefault("rca_context", "")
                escalated_result = row
                return
            deadline = row.get("verification_deadline")
            if not isinstance(deadline, (int, float)):
                deadline = ts + VERIFICATION_WINDOW_SECONDS
            if not alert_ok:
                if ts >= deadline:
                    row["state"] = LIFECYCLE_MANUAL_REVIEW
                    row["status"] = "active"
                    row["reason"] = "verification_timeout"
                    row["remediation_frozen"] = True
                    row["escalated_at"] = ts
                    row["outcome"] = "escalated_failed"
                    row.setdefault("pre_post_journal", {"pre": "", "post": ""})
                    row.setdefault("rca_context", "")
                    escalated_result = row
                return
            row["state"] = LIFECYCLE_CLOSED
            row["status"] = "resolved"
            row["closed_at"] = ts
            row["outcome"] = "verified_closed"
            row.pop("reason", None)
            row["remediation_frozen"] = False
            row["historical_context"] = row.get("historical_context", "")

        row = self._mutate(incident_id, change, now)
        if row is not None:
            if row.get("state") != LIFECYCLE_VERIFYING:
                self._memory_record(row, row.get("outcome", "verified_closed"), now)
        return row

    def record_verification(self, incident_id: str, **signals) -> dict | None:
        return self.verify(incident_id, **signals)

    def reconcile_workers(self, active_worker_ids: set[str], now: float | None = None) -> list[dict]:
        """Resolve open incidents for workers no longer in the active registry.

        When a worker is retired or replaced (e.g. MiniCPM5 -> Ornith15), its open
        incidents should be resolved rather than left dangling in an active state.
        Incidents for workers still in ``active_worker_ids`` are left untouched.
        """
        now = time.time() if now is None else now
        active_worker_ids = set(active_worker_ids)
        resolved: list[dict] = []

        rows = self._rows_unlocked()
        for row_id, row in rows.items():
            device = row.get("device")
            root_cause = row.get("root_cause")
            # Only resolve worker-health incidents for workers no longer active.
            # Non-worker incidents (GPU temperature, host health, etc.) are left untouched.
            if root_cause != "worker_unhealthy" or device in active_worker_ids:
                continue
            active_events = [e for e in row.get("events", {}).values() if _active(e, now)]
            if not active_events:
                continue  # already closed

            def change(row: dict, ts: float) -> None:
                row["state"] = LIFECYCLE_CLOSED
                row["status"] = "resolved"
                row["reason"] = "worker_retired"
                row["closed_at"] = ts
                row["outcome"] = "worker_retired"
                row["remediation_frozen"] = False
                for event in row.get("events", {}).values():
                    event["resolved"] = True

            row = self._mutate(row_id, change, now)
            if row is not None:
                resolved.append(row)
                if self.memory is not None:
                    self._memory_record(row, "worker_retired", now)
        return resolved

    def set_historical_context(self, incident_id: str, context: str, now: float | None = None) -> dict | None:
        def change(row: dict, _ts: float) -> None:
            row["historical_context"] = str(context)[:2048]

        return self._mutate(incident_id, change, now)

    def update(self, alerts: list[dict], now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        events = [self._event(a, now) for a in alerts]
        with _lock:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o750)
            rows = {}
            for path in self.directory.glob("incident-*.json"):
                try:
                    row = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue
                if isinstance(row, dict) and isinstance(row.get("id"), str):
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
                is_new_row = False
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
                        row = dict(id=uid, start=start, host=host, device=device, events={},
                                   state=LIFECYCLE_OPEN)
                        rows[uid] = row
                        is_new_row = True
                    known[key] = row
                event = dict(alertname=name, cause=cause, resolved=resolved, expiry=expiry, annotations=annotations)
                if row["events"].get(key) != event:
                    row["events"][key] = event
                    dirty.add(row["id"])
                if not resolved and row.get("state") in {None, LIFECYCLE_OPEN, LIFECYCLE_CLOSED}:
                    previous = _close_flap_match(rows, row, cause, start, now)
                    if previous is not None:
                        row.update(state=LIFECYCLE_MANUAL_REVIEW, status="active", reason="flap_detected",
                                   flap_detected=True, remediation_frozen=True, escalated_at=now,
                                   outcome="escalated_failed",
                                   pre_post_journal=previous.get("pre_post_journal", {"pre": "", "post": ""}),
                                   rca_context=previous.get("rca_context", ""))
                        dirty.add(row["id"])
                        if self.memory is not None:
                            self._memory_record(row, "escalated_failed", now)
                elif is_new_row:
                    row.setdefault("state", LIFECYCLE_OPEN)
            # Bounded verification window: an unverified remediation escalates.
            for row in rows.values():
                if row.get("state") != LIFECYCLE_VERIFYING:
                    continue
                deadline = row.get("verification_deadline")
                if isinstance(deadline, (int, float)) and deadline <= now:
                    row.update(state=LIFECYCLE_MANUAL_REVIEW, status="active", reason="verification_timeout",
                               remediation_frozen=True, escalated_at=now, outcome="escalated_failed")
                    row.setdefault("pre_post_journal", {"pre": "", "post": ""})
                    row.setdefault("rca_context", "")
                    dirty.add(row["id"])
                    if self.memory is not None:
                        self._memory_record(row, "escalated_failed", now)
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
                state = _row_state(row, now)
                if state == LIFECYCLE_OPEN and not active:
                    state = LIFECYCLE_CLOSED
                    row.setdefault("closed_at", now)
                    row.setdefault("outcome", "resolved")
                    dirty.add(row["id"])
                if state in {LIFECYCLE_VERIFYING, LIFECYCLE_REMEDIATING, LIFECYCLE_MANUAL_REVIEW}:
                    status = "active"
                else:
                    status = "active" if active else "resolved"
                causes = {e["cause"] for e in active or row["events"].values()}
                root = next((c for c in CAUSES if c in causes), "other")
                previous_state = row.get("state")
                if (row["id"] in dirty or row.get("status") != status or row.get("root_cause") != root
                        or previous_state != state):
                    row.update(status=status, root_cause=root, state=state)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with NamedTemporaryFile("w", dir=self.directory, delete=False) as tmp:
                        json.dump(row, tmp)
                    Path(tmp.name).replace(path)
            return retained
