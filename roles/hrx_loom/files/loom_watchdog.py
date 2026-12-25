"""One local fault check. Limit restart attempts, never healthy timer ticks."""
import http.client
import json
import re
from pathlib import Path
import subprocess
import sys
import time

DUAL_GPU = {
    "aihost-llama-gpu0.service": "b0-live-ornith15-gpu0",  # 127.0.0.1:8002
    "aihost-strata-worker.service": "b0-live-strata-deep-worker",  # 127.0.0.1:8001
}
SYCL_FAULTS = ("CL_OUT_OF_RESOURCES", "ZE_RESULT_ERROR_DEVICE_LOST")
HISTORY = Path("/run/aihost-loom-watchdog/history")
# A SIGKILL recovery reloads the model; SYCL worker startup has been observed to take several minutes.
# Do not treat gateway health failures during that startup window as a reason to restart the loading process.
STARTUP_GRACE_SECONDS = 420.0


def startup_grace_active(unit: str) -> bool:
    """True while the unit became active less than STARTUP_GRACE_SECONDS ago."""
    try:
        result = subprocess.check_output(
            ["systemctl", "show", unit, "-p", "ActiveEnterTimestampMonotonic"],
            timeout=3, text=True,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    for line in result.splitlines():
        if not line.startswith("ActiveEnterTimestampMonotonic="):
            continue
        try:
            started_us = int(line.split("=", 1)[1])
        except ValueError:
            return False
        if started_us <= 0:
            return False
        age = (time.monotonic_ns() // 1000 - started_us) / 1_000_000.0
        return 0.0 <= age < STARTUP_GRACE_SECONDS
    return False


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


def check(unit: str, worker: str, *, history: Path | None = None,
          faults: tuple[str, ...] = ("driver_failure", "DATA_LOSS(15)")) -> None:
    current = invocation(unit)
    if not current:
        return
    # Scope the overlapping journal windows to this process lifetime.
    journal = subprocess.run(["journalctl", "_SYSTEMD_UNIT=" + unit, "_SYSTEMD_INVOCATION_ID=" + current,
                              "--since", "45 seconds ago", "--no-pager", "-o", "cat",
                              "--grep", "|".join(map(re.escape, faults)), "-n", "1"],
                             capture_output=True, timeout=4)
    if journal.returncode not in (0, 1):
        raise RuntimeError("journal query failed")
    driver_fault = journal.returncode == 0 and any(f.encode() in journal.stdout for f in faults)
    if not driver_fault:
        if not unhealthy(worker):
            return
        if startup_grace_active(unit):
            return
    if invocation(unit) != current:
        return
    if not reserve(history or HISTORY, time.monotonic()):
        print(unit, "recovery suppressed by restart limit")
        return
    print(unit, "recovery requested", "driver fault" if driver_fault else "gateway failures")
    subprocess.run(["systemctl", "--no-block", "try-restart", unit], timeout=3, check=True)


def main(args: list[str]) -> int:
    dual = args == ["--dual-gpu"]
    targets = DUAL_GPU.items() if dual else [(args[0], args[1])]
    result = 0
    for unit, worker in targets:
        try:
            if dual:
                check(unit, worker, history=Path("/run/aihost-dual-gpu-watchdog") / unit, faults=SYCL_FAULTS)
            else:
                check(unit, worker)
        except Exception as exc:  # noqa: BLE001 - defensive blind except is intentional
            print(unit, "watchdog check failed", type(exc).__name__, file=sys.stderr)
            result = 1
    return result


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
