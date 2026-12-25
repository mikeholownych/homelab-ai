#!/usr/bin/env python3
"""Worker busy-watchdog executor (controller side). See docs/design/WORKER-BUSY-WATCHDOG.md.

Reads `aihost_engine_stalled_seconds` from the gateway, runs the pure ladder in orchestrator_runtime/watchdog.py, and performs the rungs:
drain (gateway admin API), graceful stop, forced kill, restart (systemd over SSH), readiness check (gateway's own view), undrain.
It never sends workload requests to a worker. DRY-RUN by default: it logs what it would do; pass --apply to act.
The gateway admin token is read from --token-file and is never printed. Every rung is appended to --evidence as one JSON line.

  worker_watchdog.py --base https://10.0.8.5:8443 --ca ~/.config/nexus/t5820-gateway-ca.crt --token-file ~/.config/aihost/watchdog.token \\
      --host 10.0.8.5 --unit b0-live-ornith15-gpu0=aihost-llama-gpu0.service --unit b0-live-strata-deep-worker=aihost-strata-worker.service [--apply] [--once]
"""
from __future__ import annotations

import argparse
import http.client
import json
import math
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from orchestrator_runtime.watchdog import Action, Ladder, Policy  # noqa: E402

_RUNNING = re.compile(r'^aihost_engine_requests_running\{[^}]*worker_id="([^"]+)"[^}]*\}\s+([-+0-9.eE]+)', re.M)
_TOKENS = re.compile(r'^aihost_engine_(?:prompt|generation)_tokens_total\{[^}]*worker_id="([^"]+)"[^}]*\}\s+([-+0-9.eE]+)', re.M)
_STALLED = re.compile(r'^aihost_engine_stalled_seconds\{([^}\n]*)\}([^\n]*)$', re.M)
_WORKER_LABEL = re.compile(r'(?:^|,)\s*worker_id="([^"]+)"(?=\s*(?:,|$))')
_STALL_VALUE = re.compile(r'[ \t]+([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)\s*')
READY_WAIT_S = 300.0


def parse_stalled(text: str) -> dict[str, float]:
    """Omit ambiguous readings so only an explicit idle gauge can authorize recovery."""
    readings: dict[str, float] = {}
    seen: set[str] = set()
    for labels, sample in _STALLED.findall(text):
        workers = _WORKER_LABEL.findall(labels)
        for worker in workers:
            if worker in seen or len(workers) != 1:
                readings.pop(worker, None)
                seen.add(worker)
                continue
            seen.add(worker)
            match = _STALL_VALUE.fullmatch(sample)
            if match:
                value = float(match[1])
                # Float underflow must never turn a positive stall into an idle signal.
                if value == 0 and re.search(r"[1-9]", match[1].lower().split("e", 1)[0]):
                    continue
                if math.isfinite(value) and value >= 0:
                    readings[worker] = value
    return readings


def parse_progress(text: str) -> dict[str, float]:
    """Per worker: prompt plus generation tokens the engine has completed (grows only when a request finished work)."""
    totals: dict[str, float] = {}
    for m in _TOKENS.finditer(text):
        totals[m.group(1)] = totals.get(m.group(1), 0.0) + float(m.group(2))
    return totals


def parse_running(text: str) -> dict[str, float]:
    return {m.group(1): float(m.group(2)) for m in _RUNNING.finditer(text)}


class Gateway:
    def __init__(self, base: str, ca: str, token: str, timeout: float = 10.0) -> None:
        if not base.startswith("https://"):
            raise ValueError("an authenticated TLS gateway is required")
        self.base, self.timeout = base.rstrip("/"), timeout
        self.context = ssl.create_default_context(cafile=ca)
        self.headers = {"Authorization": "Bearer " + token}

    def _call(self, path: str, method: str = "GET") -> bytes:
        req = urllib.request.Request(self.base + path, headers=self.headers, method=method, data=b"" if method == "POST" else None)
        with urllib.request.urlopen(req, context=self.context, timeout=self.timeout) as r:
            return r.read()

    running: dict[str, float] = {}
    progress: dict[str, float] = {}

    def stalled(self) -> dict[str, float]:
        text = self._call("/metrics").decode("utf-8", "replace")
        self.running = parse_running(text)
        self.progress = parse_progress(text)
        return parse_stalled(text)

    def slot(self, worker: str, action: str) -> dict:
        """Save or restore a worker's conversation state through the gateway (admin scope). Never raises on an HTTP status."""
        try:
            return json.loads(self._call(f"/admin/workers/{worker}/slot/{action}", "POST"))
        except urllib.error.HTTPError as error:
            return {"status": "unavailable", "http_status": error.code}

    def drain(self, worker: str) -> bool:
        reply = json.loads(self._call(f"/admin/workers/{worker}/drain", "POST"))
        if not isinstance(reply, dict):
            raise ValueError("invalid drain response")
        return reply.get("status") == "drained"

    def undrain(self, worker: str) -> bool:
        return json.loads(self._call(f"/admin/workers/{worker}/undrain", "POST")).get("status") == "active"

    def ready(self, worker: str) -> bool:
        payload = json.loads(self._call("/admin/workers"))
        workers = payload.get("workers") if isinstance(payload, dict) else None
        detail = workers.get(worker) if isinstance(workers, dict) else None
        if not isinstance(detail, dict) or detail.get("registered") is not True:
            return False
        capacity = detail.get("capacity")
        limit = capacity.get("concurrency_limit") if isinstance(capacity, dict) else None
        return (type(limit) is int and limit > 0
                and "blocked_reason" in detail and detail["blocked_reason"] is None)


class Systemd:
    """systemctl on the inference host over SSH (key auth, passwordless sudo for systemctl on the worker units)."""

    def __init__(self, host: str, timeout: float = 90.0, stop_timeout: float | None = None) -> None:
        self.host, self.timeout = host, timeout
        self.stop_timeout = timeout if stop_timeout is None else stop_timeout   # short only to rehearse the forced-kill rung

    def _run(self, *args: str, timeout: float | None = None) -> bool:
        try:
            r = subprocess.run(["ssh", "-o", "BatchMode=yes", self.host, "sudo", "-n", "systemctl", *args],
                               capture_output=True, timeout=timeout or self.timeout)
            return r.returncode == 0
        except subprocess.TimeoutExpired:
            return False

    def stop(self, unit: str) -> bool:
        return self._run("stop", unit, timeout=self.stop_timeout)

    def kill(self, unit: str) -> bool:
        return self._run("kill", "-s", "SIGKILL", unit)

    def restart(self, unit: str) -> bool:
        return self._run("restart", unit)


def run_once(gw, sd, ladder: Ladder, units: dict[str, str], now: float, *, apply: bool, evidence, verify_started: dict[str, float],
             slot_saved: dict[str, float] | None = None, slot_interval: float = 0.0,
             slot_progress: dict[str, float] | None = None) -> list[dict]:
    """One pass over every worker: ask the ladder, perform (or just log) the action, report back. Returns the evidence records."""
    stalled = gw.stalled()
    drain_error: Exception | None = None
    records = []
    slot_progress = slot_progress if slot_progress is not None else {}
    for worker, unit in units.items():
        value = stalled.get(worker)
        for _ in range(6):  # the rungs after a drain follow each other without waiting for the next poll
            action = ladder.decide(worker, value, now)
            if action is None:
                break
            if action is Action.UNDRAIN:
                verifying = ladder.phase(worker) == "verifying"
                if verifying:
                    verify_started.setdefault(worker, now)
                # Ready only when the gateway shows a FRESH reading of exactly 0 stalled seconds (a restarted engine answering /metrics
                # again, idle) and its own readiness view agrees. Found in the live rehearsal: right after the restart the gateway still
                # showed the old worker as ready, so readiness alone readmitted it before it was back.
                if apply and not (value == 0.0 and gw.ready(worker)):
                    if verifying and now - verify_started[worker] > READY_WAIT_S:
                        ladder.abandon(worker, now)
                        records.append({"worker": worker, "action": "abandon", "reason": "never became ready", "ts": now})
                    break
            if action is Action.UNDRAIN and ladder.phase(worker) == "verifying" and apply and slot_interval > 0:
                # The restarted worker is back and still drained: put its saved conversation state back before readmitting it
                # (best effort; a different model or image has a different file name and simply finds nothing).
                restored = gw.slot(worker, "restore")
                records.append({"worker": worker, "action": "slot_restore", "applied": True, "ts": now,
                                "outcome": restored.get("status"), "tokens": restored.get("tokens"), "seconds": restored.get("seconds")})
                if slot_saved is not None:
                    slot_saved[worker] = now
            record = {"worker": worker, "action": action.value, "stalled_s": value, "unit": unit, "applied": apply, "ts": now}
            if not apply:
                records.append(record)
                break  # a dry run reports the next rung only: later rungs depend on this one's outcome
            ok = True
            if action is Action.DRAIN:
                try:
                    ok = gw.drain(worker)
                except (OSError, http.client.HTTPException, ValueError) as error:
                    # Finish the other workers and persist evidence before failing the cycle.
                    ok = False
                    record["error"] = type(error).__name__
                    if drain_error is None:
                        drain_error = error
            elif action is Action.STOP:
                ok = sd.stop(unit)
            elif action is Action.KILL:
                ok = sd.kill(unit)
            elif action is Action.RESTART:
                ok = sd.restart(unit)
                verify_started[worker] = now
            elif action is Action.UNDRAIN:
                ok = gw.undrain(worker)
                value = 0.0
            record["ok"] = ok
            records.append(record)
            ladder.performed(worker, action, now, ok)
            if action in (Action.UNDRAIN, Action.ALERT) or (action is Action.DRAIN and not ok):
                break
        # Periodic save while the worker is healthy and idle, so a crash or a watchdog restart can still restore a recent state.
        # Only when the worker has completed work since the last save: a state file is hundreds of MB (the hybrid models' recurrent state),
        # so rewriting an unchanged one every interval would be pure disk wear.
        progress = getattr(gw, "progress", {}).get(worker)
        if (apply and slot_interval > 0 and slot_saved is not None and ladder.phase(worker) == "healthy" and value == 0.0
                and getattr(gw, "running", {}).get(worker) == 0.0 and now - slot_saved.get(worker, -slot_interval) >= slot_interval
                and progress and progress != slot_progress.get(worker)):   # 0/None: nothing completed since (re)start, nothing to save
            saved = gw.slot(worker, "save")
            slot_saved[worker] = now
            if saved.get("status") == "saved":
                slot_progress[worker] = progress
            records.append({"worker": worker, "action": "slot_save", "applied": True, "ts": now, "outcome": saved.get("status"),
                            "tokens": saved.get("tokens"), "bytes": saved.get("bytes"), "seconds": saved.get("seconds")})
    for r in records:
        evidence(r)
    if drain_error is not None:
        raise drain_error
    return records


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True)
    ap.add_argument("--ca", required=True)
    ap.add_argument("--token-file", required=True, type=Path)
    ap.add_argument("--host", required=True, help="inference host for systemctl over SSH")
    ap.add_argument("--unit", action="append", required=True, metavar="WORKER_ID=UNIT")
    ap.add_argument("--stuck-after", type=float, default=120.0)
    ap.add_argument("--drain-wait", type=float, default=30.0)
    ap.add_argument("--max-restarts-per-hour", type=int, default=3)
    ap.add_argument("--interval", type=float, default=15.0)
    ap.add_argument("--systemctl-timeout", type=float, default=90.0,
                    help="seconds to wait for a systemctl kill/restart over SSH before treating it as failed")
    ap.add_argument("--stop-timeout", type=float, default=None,
                    help="seconds to wait for the graceful stop before the ladder escalates to a forced kill (default: --systemctl-timeout, above TimeoutStopSec)")
    ap.add_argument("--slot-save-interval", type=float, default=0.0,
                    help="seconds between idle slot-state saves per worker, and restore after a restart (0 = off; needs --slot-save-path on the workers)")
    ap.add_argument("--evidence", type=Path, default=Path("worker-watchdog-evidence.jsonl"))
    ap.add_argument("--apply", action="store_true", help="act; without it the watchdog only logs the next rung")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--show", action="store_true", help="print the stalled-seconds reading per worker and exit (read-only)")
    args = ap.parse_args()
    units = dict(u.split("=", 1) for u in args.unit)
    gw = Gateway(args.base, args.ca, args.token_file.read_text().strip())
    if args.show:
        print(json.dumps({"stalled_seconds": gw.stalled()}))
        return 0
    sd, verify, saved, progress = Systemd(args.host, args.systemctl_timeout, args.stop_timeout), {}, {}, {}
    ladder = Ladder(Policy(args.stuck_after, args.drain_wait, args.max_restarts_per_hour))

    def evidence(record: dict) -> None:
        with args.evidence.open("a") as f:
            f.write(json.dumps(record) + "\n")
        print(json.dumps(record), flush=True)

    while True:
        try:
            run_once(gw, sd, ladder, units, time.monotonic(), apply=args.apply, evidence=evidence, verify_started=verify,
                     slot_saved=saved, slot_interval=args.slot_save_interval, slot_progress=progress)
        except Exception as error:  # the watchdog must not die on a transient gateway error  # noqa: BLE001 - defensive blind except is intentional
            print(json.dumps({"error": type(error).__name__}), flush=True)
            if args.once:
                return 1
        if args.once:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
