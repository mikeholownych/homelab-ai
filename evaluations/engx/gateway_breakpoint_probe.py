#!/usr/bin/env python3
"""One bounded, synthetic streamed-request batch for a live gateway breakpoint ramp.

Run one level at a time. The caller inspects this evidence and host health before
starting the next level. Credentials arrive on stdin and response text is never
written to evidence.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from controlled_probe import Gateway  # noqa: E402
from gateway_load import stream_request  # noqa: E402


BREAKPOINT_LEVELS = (1, 2, 4, 8, 16, 32, 36, 37, 64, 96)
WORKLOAD_PROMPTS = {
    "short": "Synthetic neutral request. Reply with exactly READY.",
    "long-output": (
        "Output a long sequence of decimal digits with no spaces or explanation. "
        "Keep generating until the token limit stops you."
    ),
}


def grade_response(row: dict, expected_worker: str, min_completion_tokens: int = 0) -> dict:
    route_fields = {}
    for field in (row.get("route") or "").split(";"):
        key, sep, value = field.strip().partition("=")
        if key in ("worker", "fallback"):
            if not sep or key in route_fields:
                route_fields.clear()
                break
            route_fields[key] = value
    row["worker"] = route_fields.get("worker")
    row["fallback"] = route_fields.get("fallback")
    row["route_valid"] = bool(expected_worker and row["worker"] == expected_worker and row["fallback"] == "false")
    row["response_valid"] = (
        row.get("status") == 200
        and not row.get("failure_class")
        and row.get("choice_indices") == [0]
        and row.get("content_chars", 0) > 0
        and row.get("done_count") == 1
        and row.get("finish_reason") in {"stop", "length"}
    )
    completion_tokens = row.get("completion_tokens")
    row["output_tokens_valid"] = (
        min_completion_tokens == 0
        or isinstance(completion_tokens, int) and completion_tokens >= min_completion_tokens
    )
    row["passed"] = row["route_valid"] and row["response_valid"] and row["output_tokens_valid"]
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--expected-worker", required=True)
    parser.add_argument("--ca", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--level", type=int, choices=BREAKPOINT_LEVELS, required=True)
    parser.add_argument("--workload", choices=tuple(WORKLOAD_PROMPTS), default="short")
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.base.startswith("https://") or not re.fullmatch(r"[A-Za-z0-9]{8,64}", args.run_id):
        raise SystemExit("invalid TLS endpoint or run id")
    min_completion_tokens = 64 if args.workload == "long-output" else 0
    if args.max_tokens is None:
        args.max_tokens = min_completion_tokens or 16
    if args.max_tokens < min_completion_tokens:
        raise SystemExit(f"long-output requires at least {min_completion_tokens} tokens")
    if not 1 <= args.max_tokens <= 512:
        raise SystemExit("max_tokens must be 1-512")
    if args.output.exists():
        raise SystemExit("refusing to overwrite existing evidence")

    credentials = json.load(sys.stdin)
    token = credentials.get("qualification")
    if not isinstance(token, str) or not token:
        raise SystemExit("missing qualification credential")
    gateway = Gateway(args.base, args.model, token, args.ca)
    # Allow the bounded queue to drain while staying below the 120-second watchdog.
    gateway.timeout = 100
    started = datetime.now(timezone.utc)
    prompt = WORKLOAD_PROMPTS[args.workload]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.level) as pool:
        rows = list(pool.map(
            lambda index: stream_request(
                gateway, prompt, max_tokens=args.max_tokens,
                messages=[{"role": "user", "content": prompt}] if args.workload == "long-output" else None,
                request_id=f"gw-breakpoint-{args.run_id}-{args.level}-{index:03d}",
            ),
            range(args.level),
        ))

    for row in rows:
        grade_response(row, args.expected_worker, min_completion_tokens)
        # Retain only bounded timing and response metadata; never store generated text.
        row.pop("chunk_gaps_seconds", None)
    passed = all(row["passed"] for row in rows)
    record = {
        "environment": "production",
        "host": args.base.split("//", 1)[1].split(":", 1)[0],
        "model": args.model,
        "expected_worker": args.expected_worker,
        "run_id": args.run_id,
        "started_at": started.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "concurrency": args.level,
        "workload": args.workload,
        "minimum_completion_tokens": min_completion_tokens,
        "requests": len(rows),
        "max_tokens": args.max_tokens,
        "passed": passed,
        "rows": rows,
        "limitations": [f"one synthetic {args.workload} prompt batch", "no tool calls", "no response text or credentials recorded"],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with args.output.open("x", encoding="utf-8") as output:
        output.write(json.dumps(record, sort_keys=True, indent=2) + "\n")
    args.output.chmod(0o600)
    print(json.dumps({"passed": passed, "host": record["host"], "concurrency": args.level,
                      "workload": args.workload, "max_tokens": args.max_tokens,
                      "requests": len(rows), "statuses": [r.get("status") for r in rows],
                      "failure_classes": [r.get("failure_class") for r in rows if r.get("failure_class")],
                      "evidence": str(args.output)}))
    # A failed batch is evidence, not an Ansible transport failure. The operator
    # captures host state and recovery before deciding whether to test another host.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
