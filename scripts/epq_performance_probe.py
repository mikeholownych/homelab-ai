#!/usr/bin/env python3
"""Bounded EPQ-12 current-release performance and capacity envelope qualification.

Runs at most 8 requests per burst through the authenticated TLS gateway for
Ornith 1.5 (ai-5820-01 GPU 0), Strata (ai-5820-01 GPU 1) and HRX Loom
(ai-ms-s1-max-01), records TTFT, decode tok/s, response correctness, VRAM/GTT
headroom, KV/pool utilization, live context/concurrency limits and digests.
Credentials are read over SSH and never printed or written to evidence.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluations/engx"))
from controlled_probe import Gateway  # noqa: E402

SSH_HOSTS = {"ai-5820-01": "mike@10.0.8.5", "ai-ms-s1-max-01": "mike@10.0.8.6"}
GATEWAY_HOSTS = {"ai-5820-01": "10.0.8.5", "ai-ms-s1-max-01": "10.0.8.6"}
MODEL_ALIASES = {
    "Ornith-1.5-35B-Q4_K_M": "engineering/ornith15",
    "qwen3.8-flash-next-coder-iq1_m": "engineering/deep",
    "Qwen/Qwen4-35B-A3B": "engineering/qwen4-loom",
}


def sha256_file(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ssh_token(ssh_host: str) -> str:
    result = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", ssh_host,
         "sudo -n cat /etc/local-ai/orchestrator/clients/qualification.token"],
        capture_output=True, text=True, check=True, timeout=20,
    )
    return result.stdout.strip()


def vm_query(grafana_host: str, query: str) -> list[dict[str, Any]]:
    url = "http://127.0.0.1:8428/api/v1/query?query=" + urllib.parse.quote(query)
    script = (
        "python3 -c 'import json,urllib.request,sys; "
        "d=json.load(urllib.request.urlopen(sys.argv[1], timeout=10)); print(json.dumps(d))' " + url
    )
    result = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", grafana_host, script],
        capture_output=True, text=True, check=True, timeout=25,
    )
    data = json.loads(result.stdout).get("data", {}).get("result", [])
    return [{"metric": row.get("metric", {}), "value": row.get("value", [None, None])[1]}
            for row in data]


def metric_map(rows: list[dict[str, Any]], instance: str, worker_id: str | None = None,
               gpu: str | None = None) -> list[dict[str, Any]]:
    matched = []
    for row in rows:
        metric = row["metric"]
        if metric.get("instance") != instance:
            continue
        if worker_id is not None and metric.get("worker_id") != worker_id:
            continue
        if gpu is not None and metric.get("gpu") != gpu:
            continue
        matched.append(row)
    return matched


def collect_live(grafana_host: str, spec: dict[str, Any], envelopes: dict[str, Any]) -> dict[str, Any]:
    queries = {
        "vram_used": "aihost_gpu_vram_used_bytes",
        "vram_total": "aihost_gpu_vram_total_bytes",
        "kv": "aihost_engine_kv_cache_usage_ratio",
        "pool": "aihost_engine_pool_usage_ratio",
        "context": "aihost_worker_context_limit_tokens",
        "max_concurrency": "aihost_worker_max_concurrency",
        "slots": "aihost_worker_slots",
        "worker_info": "aihost_worker_info",
    }
    raw = {name: vm_query(grafana_host, q) for name, q in queries.items()}
    out: dict[str, Any] = {}
    for model_name, env in envelopes.items():
        gw = env["gateway"]
        worker = env["worker_id"]
        gpu = "0" if model_name.startswith(("Ornith", "MiniCPM5")) else ("1" if model_name.startswith("qwen3.8") else "0")
        # The peer Loom worker is reported under the 5820 gateway; use the MS-S1 worker for metrics.
        def first(name: str) -> float | None:
            rows = metric_map(raw[name], gw, worker_id=worker)
            if not rows and gw == "ai-5820-01" and env["pool"] == "loom":
                rows = metric_map(raw[name], "ai-ms-s1-max-01", worker_id=worker)
            return float(rows[0]["value"]) if rows else None
        used = metric_map(raw["vram_used"], gw, gpu=gpu)
        total = metric_map(raw["vram_total"], gw, gpu=gpu)
        headroom = None
        usage_ratio = None
        if used and total:
            used_v = float(used[0]["value"])
            total_v = float(total[0]["value"])
            usage_ratio = used_v / total_v if total_v else None
            headroom = (1.0 - usage_ratio) * 100.0 if usage_ratio is not None else None
        kv_metric = first("kv")
        pool_metric = first("pool")
        context_metric = first("context")
        max_conc_metric = first("max_concurrency")
        slots_metric = first("slots")
        worker_rows = metric_map(raw["worker_info"], gw, worker_id=worker)
        if not worker_rows and gw == "ai-5820-01" and env["pool"] == "loom":
            worker_rows = metric_map(raw["worker_info"], "ai-ms-s1-max-01", worker_id=worker)
        worker_metric = worker_rows[0]["metric"] if worker_rows else {}
        out[model_name] = {
            "vram_used_bytes": float(used[0]["value"]) if used else None,
            "vram_total_bytes": float(total[0]["value"]) if total else None,
            "memory_headroom_percent": round(headroom, 3) if headroom is not None else None,
            "vram_usage_ratio": round(usage_ratio, 4) if usage_ratio is not None else None,
            "kv_cache_usage_ratio": kv_metric,
            "pool_usage_ratio": pool_metric,
            "live_context_limit_tokens": context_metric,
            "live_max_concurrency": max_conc_metric,
            "live_worker_slots": slots_metric,
            "worker_info": worker_metric,
        }
    return out


def probe_request(base: str, model_alias: str, token: str, ca_path: str, expected: str) -> dict[str, Any]:
    gateway = Gateway(base, model_alias, token, ca_path, timeout=120)
    messages = [
        {"role": "system", "content": f"Reply with exactly {expected}."},
        {"role": "user", "content": f"Synthetic qualification probe. Reply with exactly {expected}."},
    ]
    row, data = gateway.chat(messages, stream=True, max_tokens=32)
    content = ""
    choice = (data.get("choices") or [{}])[0]
    content = ((choice.get("message") or {}).get("content") or "")
    usage = row.get("usage") or {}
    completion_tokens = usage.get("completion_tokens")
    ttft = row.get("ttft_seconds")
    wall = row.get("seconds")
    decode_tps = None
    total_tps = None
    if isinstance(completion_tokens, (int, float)) and wall and wall > 0:
        total_tps = completion_tokens / wall
        if ttft is not None and wall > ttft and completion_tokens > 0:
            decode_tps = max(completion_tokens - 1, 1) / (wall - ttft)
    correctness = (content.strip() == expected and row.get("finish_reason") == "stop")
    return {
        "http_status": row.get("http_status"),
        "failure_class": row.get("failure_class"),
        "response_cache": row.get("response_cache"),
        "ttft_seconds": round(ttft, 4) if ttft is not None else None,
        "wall_seconds": round(wall, 4) if wall is not None else None,
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": completion_tokens,
        "decode_tokens_per_second": round(decode_tps, 3) if decode_tps is not None else None,
        "total_tokens_per_second": round(total_tps, 3) if total_tps is not None else None,
        "finish_reason": row.get("finish_reason"),
        "response_correct": correctness,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "assurance/evidence/epq-12-performance-envelope.json")
    parser.add_argument("--grafana-host", default="mike@10.0.8.2")
    parser.add_argument("--spec", type=Path, default=ROOT / "spec/aihost-system.spec.yml")
    args = parser.parse_args(argv)
    spec = yaml.safe_load(args.spec.read_text(encoding="utf-8"))
    envelopes = spec["performance_envelopes"]["models"]
    max_burst = int(spec["performance_envelopes"]["max_requests_per_burst"])
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()
    release_digest = spec["release_binding"]["release_manifest_digest"]

    before = collect_live(args.grafana_host, spec, envelopes)
    started = datetime.now(timezone.utc)
    measurements: dict[str, Any] = {}
    tokens: dict[str, str] = {}
    all_ok = True
    for model_name, env in envelopes.items():
        if model_name not in MODEL_ALIASES:
            raise SystemExit(f"no gateway alias configured for {model_name}")
        gateway_host = GATEWAY_HOSTS[env["gateway"]]
        ssh_host = SSH_HOSTS[env["gateway"]]
        token = tokens.setdefault(ssh_host, ssh_token(ssh_host))
        base = f"https://{gateway_host}:8443"
        ca = str(ROOT / "evidence" / env["gateway"] / "gateway-ca.crt")
        alias = MODEL_ALIASES[model_name]
        burst = int(env["probe_concurrency"])
        if burst > max_burst:
            raise SystemExit(f"probe concurrency {burst} exceeds bounded budget {max_burst}")
        t0 = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=burst) as pool:
            rows = list(pool.map(
                lambda _: probe_request(base, alias, token, ca, env["expected_response"]),
                range(burst),
            ))
        elapsed = time.monotonic() - t0
        after = collect_live(args.grafana_host, spec, {model_name: env})[model_name]
        pre = before[model_name]
        live_ctx = after.get("live_context_limit_tokens")
        declared_ctx = env["context_length"]
        live_conc = after.get("live_max_concurrency")
        if live_conc is None:
            live_conc = after.get("live_worker_slots")
        # Live metrics can lag one scrape; accept either pre or post observation.
        context_values = {pre.get("live_context_limit_tokens"), live_ctx} - {None}
        conc_values = {pre.get("live_max_concurrency"), pre.get("live_worker_slots"),
                       live_conc} - {None}
        context_match = declared_ctx in context_values
        conc_match = float(env["max_concurrency"]) in {float(v) for v in conc_values}
        ttft_ok = all(r["response_correct"] and r["ttft_seconds"] is not None
                      and r["ttft_seconds"] <= env["max_ttft_seconds"] for r in rows)
        decode_ok = all(r["response_correct"] and r["decode_tokens_per_second"] is not None
                        and r["decode_tokens_per_second"] >= env["min_decode_tokens_per_second"]
                        for r in rows)
        headroom = after.get("memory_headroom_percent")
        headroom_ok = headroom is not None and headroom >= env["min_memory_headroom_percent"]
        util_key = "max_pool_utilization_ratio" if "max_pool_utilization_ratio" in env else "max_kv_cache_utilization_ratio"
        util_val = after.get("pool_usage_ratio") if util_key.startswith("max_pool") else after.get("kv_cache_usage_ratio")
        util_ok = util_val is not None and util_val <= env[util_key]
        model_ok = all([ttft_ok, decode_ok, headroom_ok, util_ok, context_match, conc_match,
                        len(rows) <= max_burst])
        all_ok = all_ok and model_ok
        model_spec = spec["models"][model_name]
        engine_name = next(e for e, v in spec["engines"].items()
                           if v.get("lifecycle") == "active" and v.get("type") == (
                               "llama.cpp-sycl" if ("Ornith" in model_name or "MiniCPM5" in model_name) else
                               ("hrx-loom" if "Qwen4" in model_name else "strata")))
        measurements[model_name] = {
            "gateway": env["gateway"],
            "gateway_alias": alias,
            "worker_id": env["worker_id"],
            "pool": env["pool"],
            "engine": spec["engines"][engine_name]["type"],
            "model_artifact_digest": model_spec["artifact_sha256"][0],
            "engine_runtime_digest": spec["engines"][engine_name]["runtime_digest"],
            "envelope": env,
            "burst_requests": len(rows),
            "burst_seconds": round(elapsed, 3),
            "requests": rows,
            "metrics_before": pre,
            "metrics_after": after,
            "checks": {
                "requests_within_bounded_burst": len(rows) <= max_burst,
                "context_matches_spec": context_match,
                "concurrency_matches_spec": conc_match,
                "ttft_within_envelope_and_correct": ttft_ok,
                "decode_within_envelope_and_correct": decode_ok,
                "memory_headroom_within_envelope": headroom_ok,
                "kv_or_pool_utilization_within_envelope": util_ok,
            },
            "ok": model_ok,
        }
    finished = datetime.now(timezone.utc)
    doc = {
        "schema_version": "1.0.0",
        "evidence_id": "EPQ-WAVE4-PERFORMANCE-ENVELOPE",
        "generated_at": finished.isoformat(),
        "baseline_head": head,
        "release_manifest_digest": release_digest,
        "spec_sha256": sha256_file(args.spec),
        "max_requests_per_burst": max_burst,
        "total_requests": sum(m["burst_requests"] for m in measurements.values()),
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "measurements": measurements,
        "ok": all_ok,
    }
    doc["digest"] = __import__("hashlib").sha256(
        json.dumps({k: v for k, v in doc.items() if k != "digest"},
                   sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "ok": all_ok, "total_requests": doc["total_requests"],
        "bursts": {k: {"requests": v["burst_requests"], "ok": v["ok"],
                       "ttft": [r["ttft_seconds"] for r in v["requests"]],
                       "decode_tps": [r["decode_tokens_per_second"] for r in v["requests"]],
                       "headroom_pct": v["metrics_after"]["memory_headroom_percent"],
                       "util": v["metrics_after"].get("kv_cache_usage_ratio") or v["metrics_after"].get("pool_usage_ratio")}
                   for k, v in measurements.items()},
        "output": str(args.output),
    }, sort_keys=True))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
