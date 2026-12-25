#!/usr/bin/env python3
"""Read-only gateway/host snapshot or quiet recovery observer for breakpoint tests."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import pathlib
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone


def run(argv: list[str], timeout: int = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, text=True, capture_output=True, timeout=timeout, check=False)


def gpu_metrics() -> dict:
    xpu = shutil.which("xpu-smi")
    if xpu:
        try:
            result = run([xpu, "dump", "--device", "0", "--metrics", "MEMORY,UTILIZATION,TEMPERATURE",
                          "--number", "1", "--json"], timeout=8)
        except (OSError, subprocess.TimeoutExpired) as error:
            return {"source": "xpu-smi", "available": False, "error": type(error).__name__}
        try:
            payload = json.loads(result.stdout)
            return {"source": "xpu-smi", "returncode": result.returncode,
                    "metrics": payload.get("metrics", {})}
        except (ValueError, AttributeError):
            return {"source": "xpu-smi", "returncode": result.returncode, "available": False}
    rocm = shutil.which("rocm-smi")
    if rocm:
        try:
            result = run([rocm, "--showuse", "--showtemp", "--showmeminfo", "vram", "--json"], timeout=8)
        except (OSError, subprocess.TimeoutExpired) as error:
            return {"source": "rocm-smi", "available": False, "error": type(error).__name__}
        try:
            payload = json.loads(result.stdout)
            fields = next(iter(payload.values()))
            selected = ("Temperature (Sensor edge) (C)", "GPU use (%)", "VRAM Total Memory (B)",
                        "VRAM Total Used Memory (B)")
            return {"source": "rocm-smi", "returncode": result.returncode,
                    "metrics": {key: fields[key] for key in selected if key in fields}}
        except (ValueError, AttributeError, StopIteration):
            return {"source": "rocm-smi", "returncode": result.returncode, "available": False}
    return {"available": False, "reason": "no supported GPU telemetry command installed"}


def release_dir_from_exec_start(exec_start: str) -> pathlib.Path | None:
    match = re.search(r"path=(.+?)/venv/bin/python3(?:\s|$)", exec_start)
    return pathlib.Path(match.group(1)) if match else None


def release_metadata() -> dict:
    service = run(["systemctl", "show", "aihost-orchestrator-gateway.service", "-p", "ExecStart", "--value"])
    release_dir = release_dir_from_exec_start(service.stdout)
    if service.returncode != 0 or release_dir is None:
        return {"available": False, "reason": "gateway release path unavailable"}
    release_id_path = release_dir / "RELEASE_ID"
    artifact_path = release_dir / "ARTIFACT.json"
    lock_path = release_dir / "gateway-requirements.lock"
    env_path = pathlib.Path("/etc/local-ai/orchestrator/gateway.env")
    unit_path = pathlib.Path("/etc/systemd/system/aihost-orchestrator-gateway.service")
    paths = {"release_id_file": release_id_path, "manifest": artifact_path,
             "dependency_lock": lock_path, "environment": env_path, "systemd_unit": unit_path}
    hashes = {}
    for label, path in paths.items():
        try:
            hashes[label] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            hashes[label] = None
    try:
        release_id = release_id_path.read_text(encoding="utf-8").strip()
    except OSError:
        release_id = None
    release_digest = None
    if release_id:
        match = re.search(r"sha256-([0-9a-f]{64})$", release_id)
        release_digest = match.group(1) if match else None
    verifier = run(["/usr/local/libexec/aihost-gateway-artifact", str(release_dir), str(lock_path),
                    "--verify", str(artifact_path)])
    return {"available": True, "release_directory": str(release_dir), "release_id": release_id,
            "artifact_digest": release_digest,
            "hashes_sha256": hashes, "artifact_verification_returncode": verifier.returncode,
            "artifact_verification_passed": verifier.returncode == 0}


def parse_gateway_metrics(text: str) -> dict:
    """Return aggregate latency histogram counters without retaining labels or other series."""
    families = ("aihost_scheduler_queue_wait_seconds", "aihost_inference_duration_seconds",
                "aihost_inference_ttft_seconds")
    selected = {name: {"buckets": {}, "sum": 0.0, "count": 0.0} for name in families}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        if len(fields) != 2:
            continue
        metric, raw_value = fields
        series_name = metric.split("{", 1)[0]
        try:
            value = float(raw_value)
        except ValueError:
            continue
        for family in families:
            if series_name == f"{family}_sum":
                selected[family]["sum"] += value
            elif series_name == f"{family}_count":
                selected[family]["count"] += value
            elif series_name == f"{family}_bucket":
                match = re.search(r'(?:\{|,)le="([^"]+)"', fields[0])
                if match:
                    bucket = match.group(1)
                    selected[family]["buckets"][bucket] = selected[family]["buckets"].get(bucket, 0.0) + value
            if series_name in (f"{family}_sum", f"{family}_count", f"{family}_bucket"):
                break
    return selected


def monitoring_read(path: str) -> bytes:
    """Keep the monitoring credential on the loopback connection, including on redirects."""
    token = pathlib.Path("/etc/local-ai/orchestrator/clients/operator.token").read_text().strip()
    if not token:
        raise ValueError("missing monitoring credential")
    connection = http.client.HTTPConnection("127.0.0.1", 8010, timeout=3)
    try:
        connection.request("GET", path, headers={"Authorization": "Bearer " + token})
        response = connection.getresponse()
        if response.status != 200:
            raise OSError("gateway observation unavailable")
        return response.read(2_000_000) if path == "/metrics" else response.read()
    finally:
        connection.close()


def gateway_metrics() -> dict:
    """Read only bounded gateway histograms from its local management listener."""
    try:
        text = monitoring_read("/metrics").decode("utf-8", errors="replace")
        return {"available": True, "status": 200, "histograms": parse_gateway_metrics(text)}
    except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
        return {"available": False, "error": type(error).__name__, "histograms": {}}


def kernel_oom_count(since: str) -> int | None:
    try:
        logs = run(["journalctl", "-k", "--since", since, "--no-pager"], timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if logs.returncode != 0:
        return None
    return sum(any(term in line.lower() for term in ("out of memory", "oom-kill", "killed process"))
               for line in logs.stdout.splitlines())


def snapshot(since: str | None = None) -> dict:
    unit = {}
    unit_error = None
    try:
        result = run(["systemctl", "show", "aihost-orchestrator-gateway.service",
                      "-p", "ActiveState", "-p", "SubState", "-p", "MainPID",
                      "-p", "MemoryCurrent", "-p", "MemoryMax", "-p", "TasksCurrent", "-p", "ControlGroup"])
        if result.returncode:
            unit_error = f"exit {result.returncode}"
        else:
            unit = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    except (OSError, subprocess.TimeoutExpired) as error:
        unit_error = type(error).__name__
    health, health_error = None, None
    try:
        raw = json.loads(monitoring_read("/health?strict=true"))
        scheduler = raw.get("scheduler", {})
        health = {"ready": raw.get("ready"), "release_id": raw.get("release_id"),
                  "workers": scheduler.get("total_workers"), "active": scheduler.get("active_work"),
                  "queued": scheduler.get("queued_work"), "cache": raw.get("cache")}
    except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
        health_error = type(error).__name__

    memory = {}
    for line in pathlib.Path("/proc/meminfo").read_text().splitlines():
        if line.startswith(("MemTotal:", "MemAvailable:", "SwapTotal:", "SwapFree:")):
            key, value = line.split(":", 1)
            memory[key] = int(value.strip().split()[0])
    try:
        cpu_stat = next(line for line in pathlib.Path("/proc/stat").read_text().splitlines()
                        if line.startswith("cpu "))
    except (OSError, StopIteration):
        cpu_stat = None
    cgroup = pathlib.Path("/sys/fs/cgroup") / unit.get("ControlGroup", "").lstrip("/")
    cgroup_stats = {}
    cgroup_events = {}
    for name in ("memory.current", "memory.max", "memory.events"):
        try:
            cgroup_stats[name] = (cgroup / name).read_text().strip() if unit.get("ControlGroup") else None
        except OSError:
            cgroup_stats[name] = None
    for line in (cgroup_stats.get("memory.events") or "").splitlines():
        fields = line.split()
        if len(fields) == 2:
            try:
                cgroup_events[fields[0]] = int(fields[1])
            except ValueError:
                continue
    try:
        timer = run(["systemctl", "is-active", "aihost-gateway-activation-recovery.timer"])
        timer_state = timer.stdout.strip() if not timer.returncode else None
    except (OSError, subprocess.TimeoutExpired):
        timer_state = None
    oom_matches = kernel_oom_count(since) if since else None
    return {"captured_utc": datetime.now(timezone.utc).isoformat(), "host": os.uname().nodename,
            "unit": unit, "unit_error": unit_error, "health": health, "health_error": health_error,
            "release": release_metadata() if not unit_error else {"available": False, "reason": unit_error},
            "host_memory_kib": memory, "host_cpu_stat": cpu_stat, "gpu": gpu_metrics(),
            "gateway_cgroup": cgroup_stats, "gateway_cgroup_events": cgroup_events,
            "gateway_metrics": gateway_metrics(),
            "recovery_timer": timer_state, "kernel_oom_message_count_since_test_start": oom_matches}


def recovery(failure_time: str, timeout_seconds: int, interval_seconds: int, stable_samples: int) -> dict:
    started = time.monotonic()
    try:
        failure_epoch = datetime.fromisoformat(failure_time.replace("Z", "+00:00")).timestamp()
    except ValueError:
        failure_epoch = time.time()
    samples: list[dict] = []
    consecutive = 0
    deadline = started + timeout_seconds
    while time.monotonic() < deadline:
        sample = snapshot()
        samples.append(sample)
        observed = time.monotonic()
        if observed > deadline:
            break
        health = sample.get("health") or {}
        unit = sample.get("unit") or {}
        ok = (health.get("ready") is True
              and all(type(health.get(key)) is int and health[key] == 0 for key in ("active", "queued"))
              and unit.get("ActiveState") == "active")
        consecutive = consecutive + 1 if ok else 0
        if consecutive >= stable_samples:
            return {"host": os.uname().nodename, "recovered": True, "stable_samples_required": stable_samples,
                    "stable_samples_observed": consecutive, "recovery_seconds": round(time.time() - failure_epoch, 3),
                    "observation_seconds": round(observed - started, 3), "samples": samples}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(interval_seconds, remaining))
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
