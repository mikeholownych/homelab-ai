"""One local fault check. Limit restart attempts, never healthy timer ticks."""
import http.client
import json
from pathlib import Path
import subprocess
import sys
import time

HISTORY = Path("/run/aihost-loom-watchdog/history")


def reserve(path: Path, now: float) -> bool:
    history = json.loads(path.read_text()) if path.exists() else []
    recent = [t for t in history if now - t < 600]
    if len(recent) >= 3:
        return False
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps([*recent, now]))
    tmp.replace(path)
    return True


def failed(worker: dict) -> bool:
    failures = worker.get("consecutive_failures")
    return (type(failures) is int and failures >= 5
            and (worker.get("healthy") is False or worker.get("circuit_breaker") == "open"))


def unhealthy(worker_id: str) -> bool:
    client = http.client.HTTPConnection("127.0.0.1", 8010, timeout=3)
    try:
        token = Path("/etc/local-ai/orchestrator/clients/operator.token").read_text().strip()
        client.request("GET", "/health", headers={"Authorization": "Bearer " + token})
        response = client.getresponse()
        if response.status not in (200, 503):
            raise RuntimeError("gateway health unavailable")
        worker = json.loads(response.read(1048576))["workers"][worker_id]
        return worker.get("drain", {}).get("state", "active") == "active" and failed(worker)
    finally:
        client.close()


def invocation(unit: str) -> str:
    result = subprocess.check_output(["systemctl", "show", unit, "-p", "ActiveState,InvocationID"],
                                     timeout=3, text=True)
    fields = dict(line.split("=", 1) for line in result.splitlines())
    return fields.get("InvocationID", "") if fields.get("ActiveState") == "active" else ""


def check(unit: str, worker: str) -> None:
    current = invocation(unit)
    if not current:
        return
    # Scope the overlapping journal windows to this process lifetime.
    journal = subprocess.run(["journalctl", "_SYSTEMD_UNIT=" + unit, "_SYSTEMD_INVOCATION_ID=" + current,
                              "--since", "45 seconds ago", "--no-pager", "-o", "cat",
                              "--grep", r"driver_failure|DATA_LOSS\(15\)", "-n", "1"],
                             capture_output=True, timeout=4)
    if journal.returncode not in (0, 1):
        raise RuntimeError("journal query failed")
    driver_fault = journal.returncode == 0 and (b"driver_failure" in journal.stdout or b"DATA_LOSS(15)" in journal.stdout)
    if not driver_fault and not unhealthy(worker):
        return
    if invocation(unit) != current:
        return
    if not reserve(HISTORY, time.monotonic()):
        print("Loom recovery suppressed by restart limit")
        return
    print("Loom recovery requested", "driver fault" if driver_fault else "gateway failures")
    subprocess.run(["systemctl", "--no-block", "try-restart", unit], timeout=3, check=True)


if __name__ == "__main__":
    try:
        check(*sys.argv[1:])
    except Exception as exc:
        sys.exit("Loom watchdog check failed: " + type(exc).__name__)
