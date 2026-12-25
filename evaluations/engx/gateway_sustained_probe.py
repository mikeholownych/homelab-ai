#!/usr/bin/env python3
"""Thirty-minute bounded synthetic gateway plateau; credentials arrive only on stdin."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import os
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if __package__:
    from .probe_stream import decode_frame
else:
    from probe_stream import decode_frame


# Leave a small margin because the deadline is established before the summary's duration clock starts.
DURATION_SECONDS = 1810
# A closed-loop client keeps the configured number of requests in flight.
# The request cap remains a second bound in addition to the fixed-duration deadline.
MAX_REQUESTS = 7600
MAX_TOKENS = 128
CONCURRENCY = 8


def profiles() -> tuple[dict[str, Any], ...]:
    medium = "Synthetic reference sentence for load characterization. " * 36
    long = "Synthetic reference sentence for load characterization. " * 144
    return (
        {"name": "short", "messages": [{"role": "user", "content": "Summarize this synthetic note in three bullets: blue, green, amber."}]},
        {"name": "medium", "messages": [{"role": "user", "content": medium + "\nSummarize the synthetic note in three bullets."}]},
        {"name": "long", "messages": [{"role": "user", "content": long + "\nSummarize the synthetic note in three bullets."}]},
    )


def percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(quantile * len(ordered)) - 1)]


def route_matches_expected(route: str | None, expected_worker: str) -> bool:
    fields = {}
    for field in (route or "").split(";"):
        key, sep, value = field.strip().partition("=")
        if key in ("worker", "fallback"):
            if not sep or key in fields:
                return False
            fields[key] = value
    return bool(expected_worker and fields.get("worker") == expected_worker and fields.get("fallback") == "false")


def read_stop_reason(stop_file: Path | None) -> str | None:
    if stop_file is None or not stop_file.exists():
        return None
    try:
        return stop_file.read_text(encoding="utf-8")[:256].strip() or "external_stop"
    except OSError:
        return "external_stop"


def control_stop_reason(stop_file: Path | None, heartbeat_file: Path | None,
                        heartbeat_timeout_seconds: int, now: float | None = None) -> str | None:
    stopped = read_stop_reason(stop_file)
    if stopped is not None:
        return stopped
    if heartbeat_file is None:
        return None
    try:
        age = (time.time() if now is None else now) - heartbeat_file.stat().st_mtime
    except OSError:
        return "observer_heartbeat_missing"
    return "observer_heartbeat_timeout" if age > heartbeat_timeout_seconds else None


def validate_envelope(concurrency: int, max_tokens: int) -> None:
    if not 1 <= concurrency <= 64 or not 1 <= max_tokens <= 512:
        raise ValueError("concurrency must be 1-64 and max_tokens must be 1-512")


def request_once(base: str, context: ssl.SSLContext, token: str, model: str, request_id: str,
                 profile: dict[str, Any], stream: bool, expected_worker: str,
                 max_tokens: int = MAX_TOKENS) -> dict[str, Any]:
    messages = profile["messages"]
    encoded = json.dumps({"model": model, "messages": messages, "temperature": 0,
                          "max_tokens": max_tokens, "n": 1, "cache": False, "stream": stream,
                          **({"stream_options": {"include_usage": True}} if stream else {})},
                         separators=(",", ":")).encode()
    content_bytes = messages[-1]["content"].encode()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
               "Cache-Control": "no-store", "X-AIHost-Cache": "bypass", "X-AIHost-Reasoning": "off",
               "X-Request-ID": request_id, "X-AIHost-Deadline-Ms": "150000"}
    req = urllib.request.Request(base.rstrip("/") + "/v1/chat/completions", encoded, headers, method="POST")
    started = time.monotonic()
    row: dict[str, Any] = {"request_id": request_id, "profile": profile["name"],
                           "prompt_chars": len(messages[-1]["content"]),
                           "prompt_sha256": hashlib.sha256(content_bytes).hexdigest(), "stream": stream,
                           "started_at": datetime.now(timezone.utc).isoformat(), "status": None,
                           "route": None, "finish_reason": None, "prompt_tokens": None,
                           "completion_tokens": None, "content_chars": 0, "content_sha256": None,
                           "ttft_seconds": None, "failure_class": None, "valid": False}
    content_hash = hashlib.sha256()
    indices: set[int] = set()
    finish_reasons: list[str] = []
    text_seen = False
    done_count = 0
    last_content = started
    try:
        with urllib.request.urlopen(req, context=context, timeout=155) as response:
            row.update(status=response.status, route=response.headers.get("X-AIHost-Route"),
                       response_request_id=response.headers.get("X-Request-ID"))
            row["route_valid"] = route_matches_expected(row["route"], expected_worker)
            if stream:
                for raw_line in response:
                    line = raw_line.decode("utf-8").rstrip("\r\n")
                    if line.startswith("event:") and line[6:].strip() == "error":
                        row["failure_class"] = "stream_error"
                        continue
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        done_count += 1
                        continue
                    chunk = decode_frame(payload, finished=bool(finish_reasons), done=bool(done_count))
                    if "error" in chunk:
                        row["failure_class"] = "stream_error"
                        continue
                    usage = chunk.get("usage")
                    if isinstance(usage, dict):
                        row["prompt_tokens"] = usage.get("prompt_tokens")
                        row["completion_tokens"] = usage.get("completion_tokens")
                    for choice in chunk.get("choices") or []:
                        index = choice.get("index")
                        if isinstance(index, int):
                            indices.add(index)
                        reason = choice.get("finish_reason")
                        if reason is not None:
                            finish_reasons.append(reason)
                        delta = choice.get("delta") or {}
                        content = delta.get("content") or ""
                        if content:
                            now = time.monotonic()
                            if not text_seen:
                                row["ttft_seconds"] = now - started
                                text_seen = True
                            row["content_chars"] += len(content)
                            content_hash.update(content.encode())
                            last_content = now
                row["done_count"] = done_count
                row["choice_indices"] = sorted(indices)
                row["finish_reason"] = finish_reasons[-1] if finish_reasons else None
                row["truncated"] = row["finish_reason"] == "length"
                row["content_sha256"] = content_hash.hexdigest() if text_seen else None
                row["stream_tail_seconds"] = last_content - started if text_seen else None
                row["valid"] = (row["status"] == 200 and row["route_valid"] and done_count == 1 and indices == {0}
                                and not row["failure_class"]
                                and row["finish_reason"] in {"stop", "length"} and text_seen)
            else:
                data = json.load(response)
                choices = data.get("choices") or []
                choice = choices[0] if choices else {}
                message = choice.get("message") or {}
                content = message.get("content") or ""
                row.update(choice_indices=[item.get("index") for item in choices],
                           finish_reason=choice.get("finish_reason"), usage=data.get("usage"),
                           prompt_tokens=(data.get("usage") or {}).get("prompt_tokens"),
                           completion_tokens=(data.get("usage") or {}).get("completion_tokens"),
                           content_chars=len(content),
                           content_sha256=hashlib.sha256(content.encode()).hexdigest() if content else None,
                           private_reasoning_present=any(k in message for k in ("reasoning", "reasoning_content", "analysis")),
                           tool_call_count=len(message.get("tool_calls") or []))
                row["truncated"] = row["finish_reason"] == "length"
                row["valid"] = (row["route_valid"] and len(choices) == 1 and choice.get("index") == 0
                                and choice.get("finish_reason") in {"stop", "length"}
                                and bool(content) and not message.get("tool_calls"))
    except urllib.error.HTTPError as error:
        row.update(status=error.code,
                   response_request_id=error.headers.get("X-Request-ID") if error.headers else None,
                   route=error.headers.get("X-AIHost-Route") if error.headers else None)
        try:
            payload = json.loads(error.read())
        except (ValueError, OSError):
            payload = None
        details = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(details, dict):
            # Keep safe classification metadata; never persist the provider/gateway error message.
            row["error_type"] = details.get("type")
            row["failure_class"] = details.get("code") or details.get("type") or "http_error"
            row["execution_status"] = details.get("execution_status")
            row["retryable"] = details.get("retryable")
        else:
            row["failure_class"] = "http_error"
    except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
        row["failure_class"] = type(error).__name__
    row["elapsed_seconds"] = time.monotonic() - started
    row["passed"] = bool(row["valid"] and row["status"] == 200 and not row["failure_class"])
    if not row["passed"] and row["failure_class"] is None:
        row["failure_class"] = "response_contract"
    return row


def run(base: str, ca: str, token: str, model: str, expected_worker: str,
        run_id: str, output: Path, stop_file: Path | None = None,
        observer_heartbeat_file: Path | None = None,
        observer_heartbeat_timeout_seconds: int = 35,
        concurrency: int = CONCURRENCY, max_tokens: int = MAX_TOKENS) -> dict[str, Any]:
    validate_envelope(concurrency, max_tokens)
    context = ssl.create_default_context(cafile=ca)
    deadline = time.monotonic() + DURATION_SECONDS
    lock = threading.Lock()
    start_barrier = threading.Barrier(concurrency)
    stop = threading.Event()
    first_stop_reason: str | None = None
    sequence = 0
    in_flight = 0
    peak_in_flight = 0
    records: list[dict[str, Any]] = []
    profileset = profiles()
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    output.parent.chmod(0o700)
    try:
        output_fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise SystemExit("refusing to overwrite existing evidence") from None
    os.close(output_fd)

    def worker(worker_id: int) -> None:
        nonlocal sequence, in_flight, peak_in_flight, first_stop_reason
        try:
            start_barrier.wait(timeout=30)
        except threading.BrokenBarrierError:
            stop.set()
            return
        while not stop.is_set() and time.monotonic() < deadline:
            reason = control_stop_reason(stop_file, observer_heartbeat_file, observer_heartbeat_timeout_seconds)
            if reason is not None:
                with lock:
                    first_stop_reason = first_stop_reason or reason
                    stop.set()
                return
            with lock:
                if stop.is_set() or sequence >= MAX_REQUESTS:
                    stop.set()
                    return
                item = sequence
                sequence += 1
                in_flight += 1
                peak_in_flight = max(peak_in_flight, in_flight)
            profile = profileset[item % len(profileset)]
            stream = item % 2 == 1
            row = request_once(base, context, token, model, f"gw-soak-{run_id}-{item:04d}",
                               profile, stream, expected_worker, max_tokens)
            row["sequence"] = item
            row["worker_thread"] = worker_id
            with lock:
                in_flight -= 1
                records.append(row)
                with output.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(row, sort_keys=True) + "\n")
                    file.flush()
                if not row["passed"]:
                    stop.set()

    started_at = datetime.now(timezone.utc)
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(worker, index) for index in range(concurrency)]
        for future in futures:
            future.result()
    finished_at = datetime.now(timezone.utc)
    output.chmod(0o600)
    passed = len(records) > 0 and all(row["passed"] for row in records)
    external_stop_reason = first_stop_reason or control_stop_reason(
        stop_file, observer_heartbeat_file, observer_heartbeat_timeout_seconds
    )
    if external_stop_reason is not None:
        passed = False
    observed_duration = round((finished_at - started_at).total_seconds(), 3)
    lats = [row["elapsed_seconds"] for row in records if row["passed"]]
    ttft = [row["ttft_seconds"] for row in records if row["passed"] and row.get("ttft_seconds") is not None]
    statuses: dict[str, int] = {}
    for row in records:
        key = str(row.get("status"))
        statuses[key] = statuses.get(key, 0) + 1
    summary = {"environment": "production", "run_id": run_id,
               "host": base.split("//", 1)[1].split(":", 1)[0], "model": model,
               "started_at": started_at.isoformat(), "finished_at": finished_at.isoformat(),
               "planned_duration_seconds": DURATION_SECONDS,
               "observed_duration_seconds": observed_duration,
               "concurrency": concurrency, "peak_in_flight": peak_in_flight,
               "load_model": "closed_loop_fixed_concurrency",
               "request_cap": MAX_REQUESTS, "max_tokens": max_tokens,
               "requests": len(records), "statuses": statuses, "passed": passed,
               "stop_reason": external_stop_reason,
               "failure_class": next((row["failure_class"] for row in records if not row["passed"]), None),
               "total_prompt_tokens": sum(row.get("prompt_tokens") or 0 for row in records),
               "total_completion_tokens": sum(row.get("completion_tokens") or 0 for row in records),
               "truncated_requests": sum(bool(row.get("truncated")) for row in records),
               "goodput_requests_per_second": round(sum(bool(row["passed"]) for row in records) / observed_duration, 4)
                   if observed_duration > 0 else None,
               "offered_requests_per_second": round(len(records) / observed_duration, 4)
                   if observed_duration > 0 else None,
               "completion_tokens_per_second": round(sum(row.get("completion_tokens") or 0 for row in records)
                                                        / observed_duration, 4)
                   if observed_duration > 0 else None,
               "latency_seconds": {"p50": percentile(lats, .50), "p95": percentile(lats, .95),
                                   "p99": percentile(lats, .99), "max": max(lats, default=None)},
               "ttft_seconds": {"p50": percentile(ttft, .50), "p95": percentile(ttft, .95),
                                "p99": percentile(ttft, .99), "max": max(ttft, default=None)},
               "streaming_requests": sum(bool(row["stream"]) for row in records),
               "non_streaming_requests": sum(not row["stream"] for row in records),
               "evidence_jsonl": str(output),
               "limitations": ["response content and credentials are not recorded",
                               "resource samples are captured separately by Ansible"]}
    summary_path = output.with_suffix(".summary.json")
    try:
        summary_fd = os.open(summary_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise SystemExit("refusing to overwrite existing summary evidence") from None
    with os.fdopen(summary_fd, "w", encoding="utf-8") as file:
        json.dump(summary, file, indent=2, sort_keys=True)
        file.write("\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--expected-worker", required=True)
    parser.add_argument("--ca", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--stop-file", type=Path, default=None)
    parser.add_argument("--observer-heartbeat-file", type=Path, default=None)
    parser.add_argument("--observer-heartbeat-timeout-seconds", type=int, default=35)
    parser.add_argument("--concurrency", type=int, default=CONCURRENCY)
    parser.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    args = parser.parse_args()
    if not args.base.startswith("https://") or not re.fullmatch(r"[A-Za-z0-9]{8,64}", args.run_id):
        raise SystemExit("invalid TLS endpoint or run id")
    credential = json.load(sys.stdin).get("qualification")
    if not isinstance(credential, str) or not credential:
        raise SystemExit("missing qualification credential")
    if args.observer_heartbeat_file is not None and not 10 <= args.observer_heartbeat_timeout_seconds <= 120:
        raise SystemExit("observer heartbeat timeout must be 10-120 seconds")
    try:
        validate_envelope(args.concurrency, args.max_tokens)
    except ValueError:
        raise SystemExit("concurrency must be 1-64 and max_tokens must be 1-512")
    summary = run(args.base, args.ca, credential, args.model, args.expected_worker, args.run_id,
                  args.output, args.stop_file, args.observer_heartbeat_file,
                  args.observer_heartbeat_timeout_seconds, args.concurrency, args.max_tokens)
    print(json.dumps({key: summary[key] for key in
                      ("host", "model", "observed_duration_seconds", "concurrency", "requests", "statuses", "passed",
                      "failure_class", "stop_reason", "latency_seconds", "ttft_seconds", "evidence_jsonl")}))
    return 0 if summary["passed"] and summary["observed_duration_seconds"] >= DURATION_SECONDS else 1


if __name__ == "__main__":
    raise SystemExit(main())
