"""Operator-initiated incident actions. Only policy constants reach the executor."""
from collections.abc import Callable
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time

PRIMARY = "ai-5820-01"
PEER = "ai-ms-s1-max-01"
TLS_CERT_RUNBOOK = "gateway-tls-cert-renewal"
PEER_WORKER_ALIASES = {"ms-s1-hrx-loom-qwen4-peer": "ms-s1-hrx-loom-qwen4"}
WORKERS = {
    (PRIMARY, "b0-live-ornith15-gpu0"): "aihost-llama-gpu0.service",
    (PRIMARY, "b0-live-minicpm5-gpu0"): "aihost-llama-gpu0.service",
    (PRIMARY, "b0-live-strata-deep-worker"): "aihost-strata-worker.service",
    (PEER, "ms-s1-hrx-loom-qwen4"): "aihost-hrx-loom.service",
    (PEER, "ms-s1-hrx-loom-qwen4-peer"): "aihost-hrx-loom.service",
}
GPUS = {(PRIMARY, "0"): "b0-live-ornith15-gpu0", (PRIMARY, "1"): "b0-live-strata-deep-worker",
        (PEER, "0"): "ms-s1-hrx-loom-qwen4"}
CAUSES = {"gpu_driver_fault", "worker_unhealthy", "cert_or_attestation_expiring", "tls_cert_expiring"}

# Cluster-wide blast-radius budget. Production state lives under /var/lib/local-ai/aiops;
# tests and alternate installations may override with AIHOST_AIOPS_STATE_DIR or state_dir=.
AIOPS_STATE_DIR = Path(os.environ.get("AIHOST_AIOPS_STATE_DIR", "/var/lib/local-ai/aiops"))
STATE_DIR = AIOPS_STATE_DIR
DEFAULT_AUDIT_PATH = Path("/var/log/local-ai/remediation/audit.jsonl")
HOST_RESTART_LIMIT = 2
CLUSTER_ACTION_LIMIT = 3
BUDGET_WINDOW_SECONDS = 3600
ACTIVE_ACTION_TTL_SECONDS = 600
DEPLOY_LEASE_DIRS = [Path("/run/aihost")]
RECONCILE_LOCK_DIR = Path.home() / ".local/share/aihost/reconcile/lock"
AIOPS_BUDGET_SUPPRESSED_METRIC = "aihost_aiops_budget_suppressed_total"

_budget_lock = threading.RLock()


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
    if row.get("remediation_frozen") or row.get("flap_detected"):
        return None
    if row.get("state") in {"manual_review", "verifying", "remediating", "closed"}:
        return None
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


def _state_dir(path: Path, state_dir: Path | None) -> Path:
    if state_dir is not None:
        return Path(state_dir)
    env = os.environ.get("AIHOST_AIOPS_STATE_DIR")
    if env:
        return Path(env)
    try:
        probe = Path(path).resolve()
    except OSError:
        probe = Path(path)
    if probe == DEFAULT_AUDIT_PATH or str(probe).startswith(str(DEFAULT_AUDIT_PATH.parent) + os.sep):
        return AIOPS_STATE_DIR
    # Isolate tests and dry-run fixtures that use a temporary audit path.
    return probe.parent / "aiops-state"


def _ensure_state_dir(state_dir: Path) -> None:
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        state_dir.chmod(0o700)
    except OSError:
        pass


@contextmanager
def _locked_budget(state_dir: Path):
    _ensure_state_dir(state_dir)
    lock_path = state_dir / "action-budget.lock"
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with _budget_lock:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield state_dir / "action-budget.json"
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _empty_budget() -> dict:
    return {"schema_version": 1, "active": {}, "history": [], "suppressed_total": 0,
            "suppressed": {}}


def _read_budget(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty_budget()
    if not isinstance(data, dict):
        return _empty_budget()
    data.setdefault("schema_version", 1)
    data.setdefault("active", {})
    data.setdefault("history", [])
    data.setdefault("suppressed_total", 0)
    data.setdefault("suppressed", {})
    if not isinstance(data["active"], dict) or not isinstance(data["history"], list):
        return _empty_budget()
    return data


def _write_budget(path: Path, data: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".action-budget-", delete=False) as tmp:
        json.dump(data, tmp, sort_keys=True)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
    os.chmod(tmp.name, 0o600)
    os.replace(tmp.name, path)
    try:
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError:
        pass


def _prune_budget(state: dict, now: float) -> None:
    state["active"] = {
        uid: item for uid, item in state["active"].items()
        if isinstance(item, dict) and float(item.get("expires_at", 0)) > now
    }
    cutoff = now - BUDGET_WINDOW_SECONDS
    state["history"] = [
        item for item in state["history"]
        if isinstance(item, dict) and float(item.get("timestamp", 0)) > cutoff
    ]


def _lease_file_active(path: Path, now: float) -> bool:
    if not path.exists() or path.is_dir():
        return False
    if path.name.endswith(".lock"):
        try:
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        except PermissionError:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except OSError:
                return True
        except OSError:
            return False
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            os.close(fd)
        return False
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        # A lease marker we cannot read is treated conservatively as active.
        return True
    if not raw:
        return True
    try:
        lease = json.loads(raw)
    except ValueError:
        return True
    if isinstance(lease, dict):
        expires = lease.get("expires")
        if isinstance(expires, (int, float)) and not isinstance(expires, bool) and expires <= now:
            return False
    return True


def deploy_lease_active(now: float | None = None, *, lease_dirs: list[Path] | None = None,
                        lock_files: list[Path] | None = None) -> bool:
    """Return True while a deployment/reconcile lease or lock is active.

    Checks /run/aihost/*lease*, the deployment fence's manual-deploy.json lease,
    held /run/aihost/*.lock files, and actively flocked reconciliation lockfiles.
    """
    now = time.time() if now is None else now
    dirs = list(lease_dirs) if lease_dirs is not None else [
        Path(value) for value in os.environ.get("AIHOST_DEPLOY_LEASE_DIRS", "").split(os.pathsep) if value
    ] + DEPLOY_LEASE_DIRS
    for directory in dirs:
        if not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if "lease" in path.name.lower() or path.name in {"manual-deploy.json", "manual-deploy.lock"}:
                if _lease_file_active(path, now):
                    return True
    locks = list(lock_files or [])
    if lock_files is None and lease_dirs is None:
        lock_dir = RECONCILE_LOCK_DIR
        if lock_dir.is_dir():
            locks.extend(sorted(lock_dir.glob("**/ansible-snapshot.lock")))
    if lock_files is None:
        env_locks = os.environ.get("AIHOST_RECONCILE_LOCK_FILES", "")
        locks.extend(Path(value) for value in env_locks.split(os.pathsep) if value)
    for path in locks:
        if path.exists() and _lease_file_active(path, now):
            return True
    return False


def budget_status(state_dir: Path | None = None, now: float | None = None,
                  audit_path: Path | None = None) -> dict:
    """Return the current cluster budget usage for diagnostics and metrics."""
    now = time.time() if now is None else now
    directory = Path(state_dir) if state_dir is not None else _state_dir(
        audit_path or DEFAULT_AUDIT_PATH, None)
    with _locked_budget(directory) as budget_path:
        state = _read_budget(budget_path)
        _prune_budget(state, now)
        return {
            "active_actions": len(state["active"]),
            "cluster_actions_last_hour": len(state["history"]),
            "host_actions_last_hour": {
                host: sum(1 for item in state["history"] if item.get("host") == host)
                for host in sorted({str(item.get("host")) for item in state["history"]})
            },
            "suppressed_total": int(state.get("suppressed_total", 0)),
            "suppressed": dict(state.get("suppressed", {})),
            "limits": {"active": 1, "host_restarts_per_hour": HOST_RESTART_LIMIT,
                       "cluster_actions_per_hour": CLUSTER_ACTION_LIMIT},
        }


def prometheus_metrics(state_dir: Path | None = None, now: float | None = None,
                       audit_path: Path | None = None, *, labels: dict[str, str] | None = None) -> str:
    """Prometheus exposition for AIOps action budget usage and suppressions."""
    status = budget_status(state_dir=state_dir, now=now, audit_path=audit_path)

    def suffix(extra: dict[str, str] | None = None) -> str:
        merged = {**(labels or {}), **(extra or {})}
        if not merged:
            return ""
        items = []
        for key in sorted(merged):
            value = str(merged[key]).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            items.append(f'{key}="{value}"')
        return "{" + ",".join(items) + "}"

    lines = [
        "# HELP aihost_aiops_budget_suppressed_total Automated remediations suppressed by the cluster safety budget.",
        "# TYPE aihost_aiops_budget_suppressed_total counter",
        f'aihost_aiops_budget_suppressed_total{suffix()} {status["suppressed_total"]}',
        "# HELP aihost_aiops_active_actions Currently executing cluster-wide automated remediation actions.",
        "# TYPE aihost_aiops_active_actions gauge",
        f'aihost_aiops_active_actions{suffix()} {status["active_actions"]}',
        "# HELP aihost_aiops_cluster_actions_last_hour Automated actions in the rolling 60-minute window.",
        "# TYPE aihost_aiops_cluster_actions_last_hour gauge",
        f'aihost_aiops_cluster_actions_last_hour{suffix()} {status["cluster_actions_last_hour"]}',
        "# HELP aihost_aiops_host_actions_last_hour Automated actions per host in the rolling 60-minute window.",
        "# TYPE aihost_aiops_host_actions_last_hour gauge",
    ]
    for host in sorted(status["host_actions_last_hour"]):
        safe_host = re.sub(r"[^A-Za-z0-9_.:-]", "_", str(host))
        metric_labels = suffix({"host": safe_host})
        lines.append(f'aihost_aiops_host_actions_last_hour{metric_labels} '
                     f'{status["host_actions_last_hour"][host]}')
    return "\n".join(lines) + "\n"


def _audit_repair_and_read(path: Path) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a+", encoding="utf8") as audit:
        fcntl.flock(audit.fileno(), fcntl.LOCK_EX)
        os.fchmod(audit.fileno(), 0o600)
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
                    item = {"incident_id": "invalid", "root_cause": "unknown", "action": "none",
                            "post_health_status": None, "timestamp": time.time(),
                            "outcome": "truncated_tail"}
                    audit.write(json.dumps(item) + "\n")
                    audit.flush()
                    os.fsync(audit.fileno())
                else:
                    audit.write("\n")
                    audit.flush()
                break


def _audit_append(path: Path, entry: dict, now: float, outcome: str, **extra) -> dict:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a+", encoding="utf8") as audit:
        fcntl.flock(audit.fileno(), fcntl.LOCK_EX)
        os.fchmod(audit.fileno(), 0o600)
        item = dict(entry, timestamp=now, outcome=outcome, **extra)
        audit.write(json.dumps(item) + "\n")
        audit.flush()
        os.fsync(audit.fileno())
        return item


def _audit_cooldown(path: Path, action: str, now: float) -> bool:
    if not path.exists():
        return False
    try:
        with path.open(encoding="utf-8") as audit:
            for line in audit:
                try:
                    previous = json.loads(line)
                except ValueError:
                    continue
                if previous.get("outcome") != "reserved":
                    continue
                elapsed = now - float(previous.get("timestamp", 0))
                if elapsed < 600 and previous.get("action") == action:
                    return True
    except OSError:
        return False
    return False


def _suppress_budget(state_dir: Path, reason: str, entry: dict, path: Path, now: float) -> dict:
    with _locked_budget(state_dir) as budget_path:
        state = _read_budget(budget_path)
        _prune_budget(state, now)
        state["suppressed_total"] = int(state.get("suppressed_total", 0)) + 1
        suppressed = state.setdefault("suppressed", {})
        suppressed[reason] = int(suppressed.get(reason, 0)) + 1
        _write_budget(budget_path, state)
        suppressed_total = state["suppressed_total"]
    return _audit_append(path, entry, now, "manual_review",
                         reason=f"budget_exhausted: {reason}",
                         budget_suppressed_total=suppressed_total)


def remediate(row: dict, path: Path, execute: Callable, health: Callable, *,
              apply: bool = False, now: float | None = None, available: Callable[[], bool] | None = None,
              state_dir: Path | None = None, lease_checker: Callable[[], bool] | None = None) -> dict:
    uid = row.get("id", "")
    valid = isinstance(uid, str) and bool(re.fullmatch("[a-f0-9]{64}", uid))
    choice = plan(row) if valid else None
    cause = row.get("root_cause")
    now = time.time() if now is None else now
    state = _state_dir(path, state_dir)
    entry = dict(incident_id=uid if valid else "invalid", root_cause=cause if cause in CAUSES else "unknown",
                 action=":".join(choice) if choice else "none", post_health_status=None)
    _audit_repair_and_read(path)

    def record(outcome: str, **extra) -> dict:
        return _audit_append(path, entry, now, outcome, **extra)

    if not choice:
        return record("rejected")
    host, verb, unit = choice
    entry.update(host=host, verb=verb, unit=unit)

    if not apply:
        return record("dry_run")
    if _audit_cooldown(path, entry["action"], now):
        return record("cooldown")
    if available is not None and not available():
        return record("controller_busy")
    if lease_checker is not None:
        leased = lease_checker()
    elif str(path.resolve()).startswith(str(DEFAULT_AUDIT_PATH.parent) + os.sep):
        leased = deploy_lease_active(now)
    else:
        # Isolated audit fixtures must not depend on the controller's live locks.
        leased = deploy_lease_active(now, lease_dirs=DEPLOY_LEASE_DIRS, lock_files=[])
    if leased:
        # Deployment/reconcile ownership wins. Do not reserve budget, increment
        # failure counters, or write the audit as an automated action.
        return record("deferred_deploy_lease")
    if verb == "runbook":
        # Explicit operator runbook: never auto-mutate TLS material from the incident loop.
        return record("manual_review", reason="operator_runbook_required")

    with _locked_budget(state) as budget_path:
        budget = _read_budget(budget_path)
        _prune_budget(budget, now)
        if budget["active"]:
            active_id = sorted(budget["active"])[0]
            reason = "active_action_in_progress"
        elif sum(1 for item in budget["history"] if item.get("host") == host) >= HOST_RESTART_LIMIT:
            reason = "host_restart_limit"
        elif len(budget["history"]) >= CLUSTER_ACTION_LIMIT:
            reason = "cluster_action_limit"
        else:
            reason = None
        if reason is None:
            # Charge before dispatch so a timeout or crash cannot bypass either limit.
            budget["active"][uid] = {
                "incident_id": uid, "host": host, "action": entry["action"], "verb": verb,
                "unit": unit, "started_at": now, "expires_at": now + ACTIVE_ACTION_TTL_SECONDS,
            }
            budget["history"].append({
                "timestamp": now, "incident_id": uid, "host": host, "verb": verb,
                "unit": unit, "action": entry["action"],
            })
            _write_budget(budget_path, budget)
            reserved = True
            active_id = None
        else:
            budget["suppressed_total"] = int(budget.get("suppressed_total", 0)) + 1
            suppressed = budget.setdefault("suppressed", {})
            suppressed[reason] = int(suppressed.get(reason, 0)) + 1
            _write_budget(budget_path, budget)
            reserved = False
            suppressed_total = budget["suppressed_total"]

    if not reserved:
        return _audit_append(path, entry, now, "manual_review",
                             reason=f"budget_exhausted: {reason}",
                             budget_suppressed_total=suppressed_total,
                             active_action=active_id if reason == "active_action_in_progress" else None)

    record("reserved")
    try:
        execute(host, verb, unit)
    except Exception:  # noqa: BLE001 - defensive blind except is intentional
        _clear_active(state, uid)
        return record("failed")
    try:
        entry["post_health_status"] = int(health(host))
    except Exception:  # noqa: BLE001 - defensive blind except is intentional
        _clear_active(state, uid)
        return record("health_unavailable")
    finally:
        _clear_active(state, uid)
    if entry["post_health_status"] == 200:
        return record("executed")
    return record("unhealthy")


def _clear_active(state_dir: Path, incident_id: str) -> None:
    with _locked_budget(state_dir) as budget_path:
        budget = _read_budget(budget_path)
        if budget["active"].pop(incident_id, None) is not None:
            _write_budget(budget_path, budget)
