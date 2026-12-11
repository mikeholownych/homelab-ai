#!/usr/bin/env python3
"""Restart the Loom service after consecutive local HTTP liveness failures."""

from __future__ import annotations

import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path


SERVICE = os.environ.get("AIHOST_HRX_LOOM_SERVICE", "aihost-hrx-loom.service")
HEALTH_URL = os.environ.get("AIHOST_HRX_LOOM_HEALTH_URL", "http://127.0.0.1:18080/health")
FAILURE_FILE = Path("/run/aihost-hrx-loom-watchdog.failures")
FAILURES_REQUIRED = int(os.environ.get("AIHOST_HRX_LOOM_FAILURES", "5"))
GRACE_SECONDS = int(os.environ.get("AIHOST_HRX_LOOM_GRACE_SECONDS", "1200"))


def systemctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["systemctl", *args], check=False, capture_output=True, text=True)


def main() -> int:
    active = systemctl("is-active", "--quiet", SERVICE)
    if active.returncode != 0:
        FAILURE_FILE.unlink(missing_ok=True)
        return 0

    entered = systemctl("show", "--property=ActiveEnterTimestampMonotonic", "--value", SERVICE)
    try:
        active_since = int(entered.stdout.strip()) / 1_000_000
        uptime = float(Path("/proc/uptime").read_text().split()[0])
    except (ValueError, OSError, IndexError):
        return 0
    if uptime - active_since < GRACE_SECONDS:
        FAILURE_FILE.unlink(missing_ok=True)
        return 0

    try:
        request = urllib.request.Request(HEALTH_URL, headers={"User-Agent": "aihost-hrx-loom-watchdog/1"})
        with urllib.request.urlopen(request, timeout=8) as response:
            if response.status == 200:
                FAILURE_FILE.unlink(missing_ok=True)
                return 0
    except (urllib.error.URLError, TimeoutError, OSError):
        pass

    try:
        failures = int(FAILURE_FILE.read_text().strip())
    except (FileNotFoundError, ValueError):
        failures = 0
    failures += 1
    FAILURE_FILE.write_text(f"{failures}\n")
    if failures >= FAILURES_REQUIRED:
        # Kill all processes in the service cgroup, including a live but wedged parent.
        systemctl("kill", "--kill-who=all", "--signal=SIGKILL", SERVICE)
        FAILURE_FILE.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
