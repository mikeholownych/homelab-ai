#!/usr/bin/env python3
"""Bounded, low-rate live gateway probe; records metadata and hashes, never content or credentials."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def is_ready_response(content: str) -> bool:
    """Allow normal terminal punctuation for the synthetic READY semantic check."""
    return re.fullmatch(r"\s*READY[.!]?\s*", content, flags=re.IGNORECASE) is not None


def request(base: str, ca: str, token: str, model: str, run_id: str, stream: bool,
            max_tokens: int = 32, traceparent: str | None = None) -> dict[str, Any]:
    request_id = f"gw-review-{run_id}-{model.rsplit('/', 1)[-1]}-{'stream' if stream else 'plain'}"
    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Reply with exactly READY."},
            {"role": "user", "content": f"Synthetic gateway review {run_id}. Reply with exactly READY."},
        ],
        "temperature": 0,
        "max_tokens": max_tokens,
        "n": 1,
        "cache": False,
        "stream": stream,
    }
    if stream:
        body["stream_options"] = {"include_usage": True}
    encoded = json.dumps(body, separators=(",", ":")).encode()
    context = ssl.create_default_context(cafile=ca)
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
        "X-AIHost-Cache": "bypass",
        "X-AIHost-Reasoning": "off",
        "X-Request-ID": request_id,
        "X-AIHost-Deadline-Ms": "90000",
    }
    if traceparent is not None:
        headers["traceparent"] = traceparent
    req = urllib.request.Request(base.rstrip("/") + "/v1/chat/completions", encoded, headers, method="POST")
    started = time.monotonic()
    result: dict[str, Any] = {
        "request_id": request_id,
        "request_sha256": hashlib.sha256(encoded).hexdigest(),
        "stream_requested": stream,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "passed": False,
    }
    try:
        with urllib.request.urlopen(req, context=context, timeout=100) as response:
            result.update(
                http_status=response.status,
                response_request_id=response.headers.get("X-Request-ID"),
                response_traceparent=response.headers.get("traceparent"),
                route=response.headers.get("X-AIHost-Route"),
                cache=response.headers.get("X-AIHost-Cache"),
                content_type=response.headers.get("Content-Type"),
            )
            if not stream:
                data = json.load(response)
                choices = data.get("choices") or []
                choice = choices[0] if choices else {}
                message = choice.get("message") or {}
                content = message.get("content") or ""
                result.update(
                    model=data.get("model"),
                    choice_count=len(choices),
                    choice_indices=[item.get("index") for item in choices],
                    finish_reason=choice.get("finish_reason"),
                    usage=data.get("usage"),
                    content_chars=len(content),
                    content_sha256=hashlib.sha256(content.encode()).hexdigest(),
                    private_reasoning_present=any(k in message for k in ("reasoning_content", "reasoning", "analysis")),
                    tool_call_count=len(message.get("tool_calls") or []),
                )
                result["passed"] = (len(choices) == 1 and choice.get("index") == 0
                                     and choice.get("finish_reason") == "stop" and is_ready_response(content))
            else:
                chunk_count = 0
                comment_count = 0
                done = False
                done_count = 0
                finish_reasons: list[str] = []
                indices: list[int] = []
                content_chars = 0
                content_hash = hashlib.sha256()
                content_sample = ""
                private_reasoning_present = False
                usage = None
                errors: list[str] = []
                for raw_line in response:
                    line = raw_line.decode("utf-8").rstrip("\r\n")
                    if line.startswith(":"):
                        comment_count += 1
                        continue
                    if not line.startswith("data:"):
                        if line.startswith("event: error"):
                            errors.append("upstream_error_event")
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        done = True
                        done_count += 1
                        continue
                    try:
                        chunk = json.loads(payload)
                    except ValueError:
                        errors.append("invalid_json_event")
                        continue
                    chunk_count += 1
                    if chunk.get("usage") is not None:
                        usage = chunk["usage"]
                    for choice in chunk.get("choices") or []:
                        index = choice.get("index")
                        if index not in indices:
                            indices.append(index)
                        reason = choice.get("finish_reason")
                        if reason is not None:
                            finish_reasons.append(reason)
                        delta = choice.get("delta") or {}
                        content = delta.get("content") or ""
                        if content:
                            content_chars += len(content)
                            content_hash.update(content.encode())
                            if len(content_sample) < 64:
                                content_sample += content[:64 - len(content_sample)]
                        private_reasoning_present |= any(k in delta for k in ("reasoning_content", "reasoning", "analysis"))
                result.update(
                    chunk_count=chunk_count,
                    comment_count=comment_count,
                    done_marker=done,
                    done_count=done_count,
                    choice_indices=indices,
                    finish_reasons=finish_reasons,
                    usage=usage,
                    content_chars=content_chars,
                    content_sha256=content_hash.hexdigest(),
                    private_reasoning_present=private_reasoning_present,
                    stream_errors=errors,
                )
                result["content_matches_expected"] = is_ready_response(content_sample)
                result["content_sha256"] = content_hash.hexdigest()
                result["content_chars"] = content_chars
                result["passed"] = (done_count == 1 and not errors and len(indices) == 1 and indices[0] == 0
                                     and finish_reasons == ["stop"] and result["content_matches_expected"])
    except urllib.error.HTTPError as error:
        # Do not save or print provider error bodies; they can contain request details.
        result.update(http_status=error.code, error_class="http_error")
    except (OSError, ValueError, TimeoutError) as error:
        result.update(error_class=type(error).__name__)
    result["duration_seconds"] = round(time.monotonic() - started, 6)
    result["finished_at"] = datetime.now(timezone.utc).isoformat()
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--ca", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--max-tokens", type=int, default=32)
    parser.add_argument("--traceparent", default=None)
    args = parser.parse_args()
    if (not args.base.startswith("https://") or not args.run_id.isalnum()
            or not 1 <= args.max_tokens <= 512
            or (args.traceparent is not None and not re.fullmatch(
                r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}", args.traceparent))):
        raise SystemExit("invalid secure endpoint or run id")
    credentials = json.load(sys.stdin)
    token = credentials.get("token")
    if not isinstance(token, str) or not token:
        raise SystemExit("missing token")
    results = [request(args.base, args.ca, token, args.model, args.run_id, stream=False,
                       max_tokens=args.max_tokens, traceparent=args.traceparent),
               request(args.base, args.ca, token, args.model, args.run_id, stream=True,
                       max_tokens=args.max_tokens, traceparent=args.traceparent)]
    record = {
        "environment": "production",
        "host": args.base.split("//", 1)[1].split(":", 1)[0],
        "model": args.model,
        "max_tokens": args.max_tokens,
        "traceparent": args.traceparent,
        "started_at": results[0]["started_at"],
        "finished_at": results[-1]["finished_at"],
        "results": results,
        "passed": all(row.get("passed") for row in results),
        "limitations": ["two low-rate synthetic requests only", "not a load or failure qualification",
                        "output text and credentials are not recorded"],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    args.output.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    args.output.chmod(0o600)
    print(json.dumps({"passed": record["passed"], "requests": len(results), "max_tokens": args.max_tokens,
                      "statuses": [row.get("http_status") for row in results],
                      "finish_reasons": [row.get("finish_reason", row.get("finish_reasons")) for row in results],
                      "evidence": str(args.output)}))
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
