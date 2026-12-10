#!/usr/bin/env python3
"""One safe, single-request live support-contract probe. Never executes tool calls."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import ssl
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime, timezone
from pathlib import Path


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def solid_png_data_url(width: int = 64, height: int = 64, rgb: tuple[int, int, int] = (255, 0, 0)) -> str:
    def chunk(name: bytes, data: bytes) -> bytes:
        payload = name + data
        return struct.pack(">I", len(data)) + payload + struct.pack(">I", zlib.crc32(payload) & 0xFFFFFFFF)

    row = b"\x00" + bytes(rgb) * width
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(row * height, 9))
           + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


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
                "route": response.headers.get("X-AIHost-Route"),
                    "seconds": round(time.monotonic() - start, 4)}
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        return {"status": error.code, "www_authenticate": error.headers.get("WWW-Authenticate"),
                "request_id": error.headers.get("X-Request-ID"), "body": data,
                "route": error.headers.get("X-AIHost-Route"),
                "seconds": round(time.monotonic() - start, 4)}
    except (OSError, ValueError, TimeoutError) as error:
        return {"status": None, "error_class": type(error).__name__, "seconds": round(time.monotonic() - start, 4)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--ca", required=True)
    parser.add_argument("--model", default=None)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--feature", choices=("auth", "n-two", "strict-tool", "strict-json", "tool", "structured",
                                               "json-object", "parallel-tools", "options", "reasoning-none",
                                               "image-reject", "vision", "default-route", "max-completion", "top-p",
                                               "penalties", "stop", "seed"), required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.base.startswith("https://") or not re.fullmatch(r"[A-Za-z0-9]{8,64}", args.run_id) \
            or not 16 <= args.max_tokens <= 512:
        raise SystemExit("invalid TLS endpoint or run id")
    if args.feature not in ("auth", "default-route") and not args.model:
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
        body = {"messages": [{"role": "user", "content": "Return the requested synthetic result."}],
                "temperature": 0, "max_tokens": args.max_tokens, "cache": False}
        if args.model:
            body["model"] = args.model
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
        elif args.feature == "json-object":
            body.update({"messages": [{"role": "user", "content":
                            'Return exactly this synthetic JSON object: {"status":"ready","count":3}'}],
                         "response_format": {"type": "json_object"}})
        elif args.feature == "parallel-tools":
            tools = [
                {"type": "function", "function": {"name": "inert_alpha", "description": "Inert synthetic call.",
                 "parameters": {"type": "object", "properties": {"label": {"type": "string", "const": "safe-alpha"}},
                                "required": ["label"], "additionalProperties": False}}},
                {"type": "function", "function": {"name": "inert_beta", "description": "Inert synthetic call.",
                 "parameters": {"type": "object", "properties": {"label": {"type": "string", "const": "safe-beta"}},
                                "required": ["label"], "additionalProperties": False}}},
            ]
            body.update({"messages": [{"role": "user", "content":
                            "Call inert_alpha with safe-alpha and inert_beta with safe-beta in parallel. Return no prose."}],
                         "tools": tools, "tool_choice": "required", "parallel_tool_calls": True})
        elif args.feature == "options":
            body.update({"messages": [{"role": "user", "content":
                            "Return only READY. Do not emit the stop marker __AIHOST_STOP__."}],
                         "max_tokens": None, "max_completion_tokens": min(args.max_tokens, 64),
                         "top_p": 0.9, "presence_penalty": 0, "frequency_penalty": 0,
                         "stop": ["__AIHOST_STOP__"], "seed": 17})
            body.pop("max_tokens")
        elif args.feature == "max-completion":
            body.pop("max_tokens")
            body["max_completion_tokens"] = min(args.max_tokens, 64)
            body["messages"] = [{"role": "user", "content": "Reply with exactly READY."}]
        elif args.feature == "top-p":
            body["top_p"] = 0.9
            body["messages"] = [{"role": "user", "content": "Reply with exactly READY."}]
        elif args.feature == "penalties":
            body.update({"presence_penalty": 0, "frequency_penalty": 0,
                         "messages": [{"role": "user", "content": "Reply with exactly READY."}]})
        elif args.feature == "stop":
            body["stop"] = ["__AIHOST_STOP__"]
            body["messages"] = [{"role": "user", "content": "Reply with exactly READY and do not emit __AIHOST_STOP__."}]
        elif args.feature == "seed":
            body["seed"] = 17
            body["messages"] = [{"role": "user", "content": "Reply with exactly READY."}]
        elif args.feature == "reasoning-none":
            body.update({"messages": [{"role": "user", "content": "Reply with exactly READY."}],
                         "reasoning_effort": "none"})
        elif args.feature == "image-reject":
            body.update({"messages": [{"role": "user", "content": [
                            {"type": "text", "text": "Describe this synthetic one-pixel image."},
                            {"type": "image_url", "image_url": {"url":
                             "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/aN8AAAAASUVORK5CYII="}},
                         ]}]})
        elif args.feature == "vision":
            body.update({"messages": [{"role": "user", "content": [
                            {"type": "text", "text": "This synthetic image is a single solid color. Reply with exactly RED if red, otherwise BLUE."},
                            {"type": "image_url", "image_url": {"url": solid_png_data_url()}},
                         ]}]})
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
        elif args.feature == "json-object":
            parsed = None
            try:
                parsed = json.loads(message.get("content") or "")
            except (TypeError, ValueError):
                pass
            valid = parsed == {"status": "ready", "count": 3}
            passed = response.get("status") == 200 and valid and choice.get("finish_reason") == "stop"
            shape = {"json_shape_valid": valid, "finish_reason": choice.get("finish_reason")}
        elif args.feature == "parallel-tools":
            calls = message.get("tool_calls") or []
            found = {}
            try:
                for call in calls:
                    found[call["function"]["name"]] = json.loads(call["function"]["arguments"])
            except (KeyError, TypeError, ValueError):
                found = {}
            valid = found == {"inert_alpha": {"label": "safe-alpha"},
                              "inert_beta": {"label": "safe-beta"}}
            error = response_body.get("error") or {}
            predispatch = (response.get("status") == 422 and error.get("code") == "capability_unsupported"
                           and error.get("execution_status") == "not_dispatched" and error.get("retryable") is False)
            passed = predispatch or (response.get("status") == 200 and valid and choice.get("finish_reason") == "tool_calls")
            shape = {"support_result": "pre_dispatch_rejection" if predispatch else ("parallel_calls" if valid else "invalid"),
                     "tool_call_count": len(calls), "arguments_valid": valid,
                     "finish_reason": choice.get("finish_reason"), "error_code": error.get("code")}
        elif args.feature in ("options", "max-completion", "top-p", "penalties", "stop", "seed"):
            content = message.get("content") or ""
            valid = re.fullmatch(r"\s*READY[.!]?\s*", content, flags=re.IGNORECASE) is not None
            usage = response_body.get("usage") or {}
            passed = (response.get("status") == 200 and valid and choice.get("finish_reason") == "stop"
                      and isinstance(usage.get("prompt_tokens"), int)
                      and isinstance(usage.get("completion_tokens"), int))
            shape = {"semantic_shape_valid": valid, "finish_reason": choice.get("finish_reason"),
                     "usage_shape_valid": isinstance(usage.get("prompt_tokens"), int)
                     and isinstance(usage.get("completion_tokens"), int)}
            shape.update(content_chars=len(content), content_sha256=hashlib.sha256(content.encode()).hexdigest()
                         if content else None,
                         content_class="ready" if valid else ("empty" if not content else "other"))
        elif args.feature == "reasoning-none":
            content = message.get("content") or ""
            valid = re.fullmatch(r"\s*READY[.!]?\s*", content, flags=re.IGNORECASE) is not None
            passed = response.get("status") == 200 and valid and choice.get("finish_reason") == "stop"
            shape = {"semantic_shape_valid": valid, "finish_reason": choice.get("finish_reason"),
                     "private_reasoning_present": any(k in message for k in ("reasoning", "reasoning_content", "analysis"))}
        elif args.feature == "image-reject":
            error = response_body.get("error") or {}
            passed = (response.get("status") == 422 and error.get("code") in ("capability_unsupported", "unsupported_feature")
                      and error.get("execution_status") == "not_dispatched" and error.get("retryable") is False)
            shape = {"support_result": "pre_dispatch_rejection" if passed else "not_rejected",
                     "error_code": error.get("code"), "execution_status": error.get("execution_status"),
                     "retryable": error.get("retryable")}
        elif args.feature == "vision":
            content = message.get("content") or ""
            valid = re.fullmatch(r"\s*RED[.!]?\s*", content, flags=re.IGNORECASE) is not None
            passed = (response.get("status") == 200 and valid and choice.get("index") == 0
                      and choice.get("finish_reason") == "stop" and response.get("route") is not None)
            shape = {"semantic_image_result": "red" if valid else ("empty" if not content else "other"),
                     "finish_reason": choice.get("finish_reason"), "route": response.get("route"),
                     "content_chars": len(content),
                     "content_sha256": hashlib.sha256(content.encode()).hexdigest() if content else None,
                     "private_reasoning_present": any(k in message for k in ("reasoning", "reasoning_content", "analysis"))}
        elif args.feature == "default-route":
            content = message.get("content") or ""
            valid = bool(content) and choice.get("finish_reason") in ("stop", "length")
            passed = (response.get("status") == 200 and valid and choice.get("index") == 0
                      and response.get("route") is not None)
            shape = {"resolved_model": response_body.get("model"), "route": response.get("route"),
                     "choice_count": len(response_body.get("choices") or []),
                     "choice_index": choice.get("index"), "choice_index_present": "index" in choice,
                     "content_present": bool(content), "content_type": type(message.get("content")).__name__,
                     "content_chars": len(content) if isinstance(content, str) else None,
                     "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest()
                     if isinstance(content, str) and content else None,
                     "finish_reason": choice.get("finish_reason"),
                     "usage_present": isinstance(response_body.get("usage"), dict)}
        row = {k: response.get(k) for k in ("status", "request_id", "seconds", "error_class", "route")}
        row.update(shape)
        error = response_body.get("error") or {}
        row.update({"error_code": error.get("code"),
                    "execution_status": error.get("execution_status"),
                    "retryable": error.get("retryable") if isinstance(error.get("retryable"), bool) else None})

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
