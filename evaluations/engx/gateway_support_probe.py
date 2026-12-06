#!/usr/bin/env python3
"""One safe, single-request live support-contract probe. Never executes tool calls."""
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


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def send(base: str, ca: str, token: str | None, body: dict | None, path: str, traceparent: str | None = None):
    headers = {"Accept": "application/json", "Cache-Control": "no-store"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        headers["Content-Type"] = "application/json"
    if traceparent:
        headers["traceparent"] = traceparent
    request = urllib.request.Request(base.rstrip("/") + path,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers=headers, method="POST" if body is not None else "GET")
    context = ssl.create_default_context(cafile=ca)
    start = time.monotonic()
    try:
        with urllib.request.urlopen(request, context=context, timeout=60) as response:
            raw = response.read()
            data = json.loads(raw) if raw else {}
            return {"status": response.status, "www_authenticate": response.headers.get("WWW-Authenticate"),
                    "request_id": response.headers.get("X-Request-ID"), "body": data,
                    "seconds": round(time.monotonic() - start, 4)}
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        return {"status": error.code, "www_authenticate": error.headers.get("WWW-Authenticate"),
                "request_id": error.headers.get("X-Request-ID"), "body": data,
                "seconds": round(time.monotonic() - start, 4)}
    except (OSError, ValueError, TimeoutError) as error:
        return {"status": None, "error_class": type(error).__name__, "seconds": round(time.monotonic() - start, 4)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--ca", required=True)
    parser.add_argument("--model", default=None)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--feature", choices=("auth", "n-two", "strict-tool", "strict-json", "tool", "structured"), required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.base.startswith("https://") or not re.fullmatch(r"[A-Za-z0-9]{8,64}", args.run_id) \
            or not 16 <= args.max_tokens <= 512:
        raise SystemExit("invalid TLS endpoint or run id")
    if args.feature != "auth" and not args.model:
        raise SystemExit("a declared model alias is required for this feature")
    if args.output.exists():
        raise SystemExit("refusing to overwrite existing evidence")
    credentials = json.load(sys.stdin)
    token = credentials.get("qualification")
    if not isinstance(token, str) or not token:
        raise SystemExit("missing scoped qualification credential")

    trace_id = hashlib.sha256((args.run_id + args.feature).encode()).hexdigest()[:32]
    parent_id = hashlib.sha256((args.run_id + args.feature + "parent").encode()).hexdigest()[:16]
    traceparent = f"00-{trace_id}-{parent_id}-01"
    row: dict
    if args.feature == "auth":
        missing = send(args.base, args.ca, None, None, "/v1/models")
        underscoped = send(args.base, args.ca, token, None, "/admin/workers")
        passed = (missing.get("status") == 401 and bool(missing.get("www_authenticate"))
                  and underscoped.get("status") == 403 and not underscoped.get("www_authenticate"))
        row = {"missing_credential": {k: missing.get(k) for k in ("status", "www_authenticate", "request_id", "seconds", "error_class")},
               "underscoped_credential": {k: underscoped.get(k) for k in ("status", "www_authenticate", "request_id", "seconds", "error_class")}}
    else:
        body = {"model": args.model, "messages": [{"role": "user", "content": "Return the requested synthetic result."}],
                "temperature": 0, "max_tokens": args.max_tokens, "cache": False}
        if args.feature == "n-two":
            body["n"] = 2
        elif args.feature == "strict-tool":
            body["tools"] = [{"type": "function", "function": {"name": "inert_probe", "strict": True,
                           "parameters": {"type": "object", "properties": {"label": {"type": "string"}}}}}]
        elif args.feature == "strict-json":
            body["response_format"] = {"type": "json_schema", "json_schema":
                {"name": "synthetic_probe", "strict": True, "schema": {"type": "object"}}}
        elif args.feature == "tool":
            body.update({"messages": [{"role": "user", "content":
                            "Call the inert function inert_probe with label safe-probe. Do not describe the call."}],
                         "tools": [{"type": "function", "function": {"name": "inert_probe",
                                    "description": "An inert synthetic schema used only to inspect a proposed call.",
                                    "parameters": {"type": "object", "properties": {"label": {"type": "string", "enum": ["safe-probe"]}},
                                                   "required": ["label"], "additionalProperties": False}}}],
                         "tool_choice": {"type": "function", "function": {"name": "inert_probe"}},
                         "parallel_tool_calls": False})
        elif args.feature == "structured":
            schema = {"type": "object", "properties": {"status": {"const": "ready"}, "count": {"const": 3, "type": "integer"}},
                      "required": ["status", "count"], "additionalProperties": False}
            body.update({"messages": [{"role": "user", "content":
                            'Return exactly this synthetic JSON object: {"status":"ready","count":3}'}],
                         "response_format": {"type": "json_schema", "json_schema":
                             {"name": "synthetic_probe", "strict": False, "schema": schema}}})
        response = send(args.base, args.ca, token, body, "/v1/chat/completions", traceparent)
        response_body = response.pop("body", {})
        passed = False
        shape: dict = {}
        choice = ((response_body.get("choices") or [{}])[0] if isinstance(response_body, dict) else {})
        message = choice.get("message") or {}
        if args.feature in ("n-two", "strict-tool", "strict-json"):
            error = response_body.get("error") or {}
            passed = (response.get("status") == 422 and error.get("code") == "unsupported_feature"
                      and error.get("execution_status") == "not_dispatched" and error.get("retryable") is False)
            shape = {k: error.get(k) for k in ("code", "execution_status", "retryable")}
        elif args.feature == "tool":
            calls = message.get("tool_calls") or []
            valid = False
            if len(calls) == 1:
                try:
                    arguments = json.loads(calls[0]["function"]["arguments"])
                    valid = (calls[0]["function"]["name"] == "inert_probe"
                             and arguments == {"label": "safe-probe"} and bool(calls[0].get("id")))
                except (KeyError, TypeError, ValueError):
                    valid = False
            passed = (response.get("status") == 200 and valid and choice.get("finish_reason") == "tool_calls")
            shape = {"tool_call_count": len(calls), "tool_name": calls[0].get("function", {}).get("name") if calls else None,
                     "arguments_valid": valid, "finish_reason": choice.get("finish_reason"),
                     "tool_id_present": bool(calls and calls[0].get("id"))}
        elif args.feature == "structured":
            parsed = None
            try:
                parsed = json.loads(message.get("content") or "")
            except (TypeError, ValueError):
                pass
            valid = parsed == {"status": "ready", "count": 3}
            passed = response.get("status") == 200 and valid and choice.get("finish_reason") == "stop"
            shape = {"json_shape_valid": valid, "finish_reason": choice.get("finish_reason")}
        row = {k: response.get(k) for k in ("status", "request_id", "seconds", "error_class")}
        row.update(shape)

    record = {"environment": "production", "host": args.base.split("//", 1)[1].split(":", 1)[0],
              "model": args.model, "feature": args.feature, "max_tokens": args.max_tokens, "run_id": args.run_id,
              "trace_id": trace_id if args.feature != "auth" else None,
              "request_sha256": digest(body) if args.feature != "auth" else None,
              "started_at": datetime.now(timezone.utc).isoformat(), "passed": passed, "result": row,
              "limitations": ["one bounded synthetic probe", "generated tool call is inspected and never executed",
                              "response text, tool arguments, and credentials are not recorded"]}
    args.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with args.output.open("x", encoding="utf-8") as output:
        output.write(json.dumps(record, sort_keys=True, indent=2) + "\n")
    args.output.chmod(0o600)
    print(json.dumps({"passed": passed, "host": record["host"], "model": args.model,
                      "feature": args.feature, "status": row.get("status"),
                      "finish_reason": row.get("finish_reason"), "evidence": str(args.output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
