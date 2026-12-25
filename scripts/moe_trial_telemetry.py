#!/usr/bin/env python3
"""Sample and summarize gateway telemetry for the MS-S1 Gufo vs MoE trial.

  moe_trial_telemetry.py sample [--out FILE]
  moe_trial_telemetry.py summary [--since HOURS] [--out FILE]

`sample` appends one JSON line with each worker's status and engine_stats counters.
`summary` aggregates the most recent window into a small markdown report.

Runs on the controller: it reads a client token from the gateway host over ssh and calls the
TLS remote listener. Token: $GATEWAY_TOKEN, or --token-command (default: ssh sudo cat).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import ssl
import subprocess
import sys
import urllib.request

DEFAULT_BASE = "https://10.0.8.6:8443"
DEFAULT_CA = "evidence/ai-ms-s1-max-01/gateway-ca.crt"
DEFAULT_OUT = "evidence/moe-trial/telemetry.jsonl"
TOKEN_CMD = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "mike@10.0.8.6",
             "sudo cat /etc/local-ai/orchestrator/clients/operator.token"]
WORKERS = ("ms-s1-hip-qwen38-27b", "ms-s1-vulkan-qwen36-mtp")


def token(args) -> str:
    if os.environ.get("GATEWAY_TOKEN"):
        return os.environ["GATEWAY_TOKEN"].strip()
    cmd = args.token_command.split() if args.token_command else TOKEN_CMD
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


def health(args) -> dict:
    ctx = ssl.create_default_context(cafile=args.cacert)
    req = urllib.request.Request(f"{args.base}/health", headers={"Authorization": f"Bearer {token(args)}"})
    with urllib.request.urlopen(req, timeout=15, context=ctx) as r:
        return json.loads(r.read().decode())


def cmd_sample(args) -> int:
    try:
        d = health(args)
    except Exception as e:  # noqa: BLE001 - defensive blind except is intentional
        print(json.dumps({"ts": dt.datetime.now(dt.timezone.utc).isoformat(), "error": repr(e)}), flush=True)
        return 1
    sample = {
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        "gateway_status": d.get("status"),
        "can_route": d.get("can_route"),
        "workers": {
            wid: {
                "status": (d.get("workers", {}).get(wid) or {}).get("status"),
                "engine_stats": (d.get("workers", {}).get(wid) or {}).get("engine_stats"),
            }
            for wid in WORKERS
        },
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "a", encoding="utf-8") as f:
        f.write(json.dumps(sample) + "\n")
    compact = {w: (v["status"], (v["engine_stats"] or {}).get("requests_completed_total"))
               for w, v in sample["workers"].items()}
    print(json.dumps({"ts": sample["ts"], "gateway_status": sample["gateway_status"],
                      "can_route": sample["can_route"], "workers": compact}), flush=True)
    return 0


def _stats(worker: dict) -> dict:
    return (worker or {}).get("engine_stats") or {}


def cmd_summary(args) -> int:
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=args.since)
    rows = []
    with open(args.out, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = r.get("ts")
            if not ts:
                continue
            try:
                when = dt.datetime.fromisoformat(ts)
            except ValueError:
                continue
            if when >= cutoff:
                rows.append(r)

    lines = [f"# MS-S1 trial telemetry — last {args.since}h", "",
             f"Samples: {len(rows)}  (window ends {dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ})", "",
             "| worker | samples | healthy | prompt Δtok | gen Δtok | prompt tok/s | gen tok/s | avg kv | TTFT p-mean |",
             "|---|---|---|---|---|---|---|---|---|"]
    for wid in WORKERS:
        samples = [r for r in rows if wid in (r.get("workers") or {})]
        healthy = sum(1 for r in samples if r["workers"][wid].get("status") == "healthy")
        first = _stats(samples[0]["workers"][wid]) if samples else {}
        last = _stats(samples[-1]["workers"][wid]) if samples else {}
        prompt_t = float(last.get("prompt_tokens_total") or 0) - float(first.get("prompt_tokens_total") or 0)
        prompt_s = float(last.get("prompt_seconds_total") or 0) - float(first.get("prompt_seconds_total") or 0)
        gen_t = float(last.get("generation_tokens_total") or 0) - float(first.get("generation_tokens_total") or 0)
        gen_s = float(last.get("generation_seconds_total") or 0) - float(first.get("generation_seconds_total") or 0)
        kv = [float(_stats(r["workers"][wid]).get("kv_cache_usage") or 0) for r in samples]
        ttft = (last.get("latency") or {}).get("ttft") or {}
        ttft_sum = float(ttft.get("sum") or 0) - float((first.get("latency") or {}).get("ttft", {}).get("sum") or 0)
        ttft_n = float(ttft.get("count") or 0) - float((first.get("latency") or {}).get("ttft", {}).get("count") or 0)
        lines.append("| {} | {} | {} | {:+.0f} | {:+.0f} | {:.0f} | {:.1f} | {:.2f} | {:.3f}s |".format(
            wid, len(samples), healthy, prompt_t, gen_t,
            (prompt_t / prompt_s) if prompt_s > 0 else 0.0,
            (gen_t / gen_s) if gen_s > 0 else 0.0,
            (sum(kv) / len(kv)) if kv else 0.0,
            (ttft_sum / ttft_n) if ttft_n > 0 else 0.0))
    report = "\n".join(lines) + "\n"
    print(report, flush=True)
    if args.report_out:
        os.makedirs(os.path.dirname(args.report_out), exist_ok=True)
        with open(args.report_out, "w", encoding="utf-8") as f:
            f.write(report)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["sample", "summary"])
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--cacert", default=DEFAULT_CA)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--since", type=float, default=24.0, help="summary window in hours")
    ap.add_argument("--report-out", default="", help="optional markdown output path for summary")
    ap.add_argument("--token-command", default="", help="shell command that prints the bearer token")
    a = ap.parse_args()
    return cmd_sample(a) if a.command == "sample" else cmd_summary(a)


if __name__ == "__main__":
    sys.exit(main())
