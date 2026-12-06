#!/usr/bin/env python3
"""Read-only gateway/host snapshot or quiet recovery observer for breakpoint tests."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import time
import urllib.request
from datetime import datetime, timezone


def run(argv: list[str], timeout: int = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, text=True, capture_output=True, timeout=timeout, check=False)


def snapshot(since: str | None = None) -> dict:
    result = run(["systemctl", "show", "aihost-orchestrator-gateway.service",
                  "-p", "ActiveState", "-p", "SubState", "-p", "MainPID",
                  "-p", "MemoryCurrent", "-p", "MemoryMax", "-p", "TasksCurrent", "-p", "ControlGroup"])
    unit = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    health, health_error = None, None
    try:
        with urllib.request.urlopen("http://127.0.0.1:8010/health?strict=true", timeout=3) as response:
            raw = json.load(response)
        scheduler = raw.get("scheduler", {})
        health = {"ready": raw.get("ready"), "release_id": raw.get("release_id"),
                  "workers": scheduler.get("total_workers"), "active": scheduler.get("active_work"),
                  "queued": scheduler.get("queued_work"), "cache": raw.get("cache")}
    except Exception as error:
        health_error = type(error).__name__

    memory = {}
    for line in pathlib.Path("/proc/meminfo").read_text().splitlines():
        if line.startswith(("MemTotal:", "MemAvailable:")):
            key, value = line.split(":", 1)
            memory[key] = int(value.strip().split()[0])
    cgroup = pathlib.Path("/sys/fs/cgroup") / unit.get("ControlGroup", "").lstrip("/")
    cgroup_stats = {}
    for name in ("memory.current", "memory.max", "memory.events"):
        try:
            cgroup_stats[name] = (cgroup / name).read_text().strip()
        except OSError:
            cgroup_stats[name] = None
    timer = run(["systemctl", "is-active", "aihost-gateway-activation-recovery.timer"])
    oom_matches = 0
    if since:
        logs = run(["journalctl", "-k", "--since", since, "--no-pager"], timeout=20).stdout
        oom_matches = sum(any(term in line.lower() for term in ("out of memory", "oom-kill", "killed process"))
                          for line in logs.splitlines())
    return {"captured_utc": datetime.now(timezone.utc).isoformat(), "host": os.uname().nodename,
            "unit": unit, "health": health, "health_error": health_error,
            "host_memory_kib": memory, "gateway_cgroup": cgroup_stats,
            "recovery_timer": timer.stdout.strip(), "kernel_oom_message_count_since_test_start": oom_matches}


def recovery(failure_time: str, timeout_seconds: int, interval_seconds: int, stable_samples: int) -> dict:
    started = time.monotonic()
    try:
        failure_epoch = datetime.fromisoformat(failure_time.replace("Z", "+00:00")).timestamp()
    except ValueError:
        failure_epoch = time.time()
    samples: list[dict] = []
    consecutive = 0
    while time.monotonic() - started <= timeout_seconds:
        sample = snapshot()
        samples.append(sample)
        health = sample.get("health") or {}
        unit = sample.get("unit") or {}
        ok = (health.get("ready") is True and health.get("active") == 0 and health.get("queued") == 0
              and unit.get("ActiveState") == "active")
        consecutive = consecutive + 1 if ok else 0
        if consecutive >= stable_samples:
            return {"host": os.uname().nodename, "recovered": True, "stable_samples_required": stable_samples,
                    "stable_samples_observed": consecutive, "recovery_seconds": round(time.time() - failure_epoch, 3),
                    "observation_seconds": round(time.monotonic() - started, 3), "samples": samples}
        time.sleep(interval_seconds)
    return {"host": os.uname().nodename, "recovered": False, "stable_samples_required": stable_samples,
            "stable_samples_observed": consecutive, "recovery_seconds": None,
            "observation_seconds": round(time.monotonic() - started, 3), "samples": samples}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("snapshot", "recover"))
    parser.add_argument("--since", default=None)
    parser.add_argument("--failure-time", default=None)
    parser.add_argument("--timeout-seconds", type=int, default=600)
    parser.add_argument("--interval-seconds", type=int, default=10)
    parser.add_argument("--stable-samples", type=int, default=3)
    args = parser.parse_args()
    if args.mode == "snapshot":
        record = snapshot(args.since)
        ok = True
    else:
        if not args.failure_time or not 1 <= args.timeout_seconds <= 900 or not 1 <= args.interval_seconds <= 60 \
                or not 1 <= args.stable_samples <= 10:
            raise SystemExit("invalid recovery observation bounds")
        record = recovery(args.failure_time, args.timeout_seconds, args.interval_seconds, args.stable_samples)
        ok = record["recovered"]
    print(json.dumps(record, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
