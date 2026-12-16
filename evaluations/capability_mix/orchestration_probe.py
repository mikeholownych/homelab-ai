#!/usr/bin/env python3
"""Thin orchestration probe for capability-mix Track L (not a CAIS grant).

  orchestration_probe.py --base URL --token-file F --ca FILE --model ALIAS \
      --prompts-dir research/capability-mix/prompts --out DIR
"""
from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def _require_https_base(base: str) -> None:
    if not base.startswith("https://"):
        raise ValueError("An authenticated TLS gateway is required")


def _post(base: str, headers: dict, ca: str, body: dict, timeout: int = 120) -> dict:
    req = urllib.request.Request(
        base.rstrip("/") + "/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers=headers,
        method="POST",
    )
    ctx = ssl.create_default_context(cafile=ca)
    with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
        return json.load(resp, object_pairs_hook=_unique_fields)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON field")
    return fields


def _message(response: dict, *, tool_turn: bool = False) -> dict:
    if not isinstance(response, dict) or response.get("error") is not None:
        return {}
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        return {}
    choice = choices[0]
    expected = "tool_calls" if tool_turn else "stop"
    if choice.get("finish_reason", expected) != expected:
        return {}
    message = choice.get("message")
    if not isinstance(message, dict) or message.get("role", "assistant") != "assistant":
        return {}
    if message.get("refusal") or message.get("function_call") or (not tool_turn and message.get("tool_calls")):
        return {}
    return message


def score_tools(scenario: dict, first: dict, second: dict | None) -> tuple[int, str]:
    calls = _message(first, tool_turn=True).get("tool_calls")
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
        return 0, "no_single_tool_call"
    call = calls[0]
    if call.get("type") != "function" or not isinstance(call.get("id"), str) or not call["id"].strip():
        return 0, "invalid_tool_call"
    function = call.get("function")
    if not isinstance(function, dict) or function.get("name") != "calculator":
        return 0, "wrong_tool"
    try:
        arguments = json.loads(function.get("arguments"), object_pairs_hook=_unique_fields)
    except (TypeError, ValueError, RecursionError):
        return 0, "invalid_arguments"
    expression = arguments.get("expression") if isinstance(arguments, dict) else None
    expected = scenario.get("tool_result", {}).get("expression")
    if not isinstance(expression, str) or not expression.strip() or not isinstance(expected, str) or (
            re.findall(r"[0-9]+|\S", expression) != re.findall(r"[0-9]+|\S", expected)):
        return 0, "wrong_expression"
    if second is None:
        return 1, "tool_called_no_final"
    final = _message(second).get("content")
    expect = scenario.get("expect_final_contains") or ""
    if expect and isinstance(final, str) and final.strip() == expect:
        return 2, "pass"
    return 1, "final_missing_expect"


def score_route(scenario: dict, resp: dict) -> tuple[int, str]:
    content = _message(resp).get("content")
    if not isinstance(content, str):
        return 0, "non_json"
    try:
        start = content.find("{")
        end = content.rfind("}")
        data = json.loads(content[start : end + 1], object_pairs_hook=_unique_fields) if start >= 0 and end > start else {}
    except (ValueError, RecursionError):
        return 0, "non_json"
    hop = str(data.get("hop") or "").strip().lower()
    expect = str(scenario.get("expect_hop") or "").lower()
    if hop != expect:
        return 0, f"hop:{hop}"
    if not isinstance(data.get("stop_when"), str) or not data["stop_when"].strip():
        return 1, "missing_stop_when"
    return 2, "pass"


def _write_evidence(out_dir: Path, model: str, base: str, results: list) -> Path:
    total = sum(r.get("score", 0) for r in results)
    finished_at = datetime.now(timezone.utc).isoformat()
    out = {
        "schema": "capability-mix-orchestration-probe/v1",
        "model": model,
        "gateway": base,
        "finished_at": finished_at,
        "total": total,
        "max_total": 4,
        "scenarios": results,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"orch-{model.replace('/', '_')}-{finished_at[:19].replace(':', '')}.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    return path


def _scenario_request_error(exc: BaseException) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}: {exc.reason}"
    return str(exc)


def main() -> int:
    p = argparse.ArgumentParser(description="capability-mix orchestration probe")
    p.add_argument("--base", required=True)
    p.add_argument("--token-file", required=True)
    p.add_argument("--ca", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--prompts-dir", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args()
    try:
        _require_https_base(args.base)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    token = Path(args.token_file).read_text().strip()
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "X-AIHost-Cache": "bypass",
        "Cache-Control": "no-store",
    }
    prompts = Path(args.prompts_dir)
    results = []
    # orch_tools: first turn with tools, second turn with tool result
    tools_sc = json.loads((prompts / "orch_tools.json").read_text())
    try:
        first = _post(args.base, headers, args.ca, {
            "model": args.model,
            "messages": tools_sc["messages"],
            "tools": tools_sc["tools"],
            "temperature": 0,
            "max_tokens": 512,
        })
        choice = _message(first, tool_turn=True)
        second = None
        if score_tools(tools_sc, first, None)[0] == 1:
            tc = choice["tool_calls"][0]
            messages = list(tools_sc["messages"]) + [
                choice,
                {
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": json.dumps(tools_sc["tool_result"]),
                },
            ]
            second = _post(args.base, headers, args.ca, {
                "model": args.model,
                "messages": messages,
                "temperature": 0,
                "max_tokens": 128,
            })
        s_tools, note_tools = score_tools(tools_sc, first, second)
        results.append({"id": "orch_tools", "score": s_tools, "note": note_tools})
    except (urllib.error.URLError, TimeoutError, ValueError, RecursionError) as exc:
        err = _scenario_request_error(exc)
        print(f"error: orch_tools request failed: {err}", file=sys.stderr)
        results.append({"id": "orch_tools", "score": 0, "note": "request_failed", "error": err})

    route_sc = json.loads((prompts / "orch_route.json").read_text())
    try:
        route_resp = _post(args.base, headers, args.ca, {
            "model": args.model,
            "messages": route_sc["messages"],
            "temperature": 0,
            "max_tokens": 256,
        })
        s_route, note_route = score_route(route_sc, route_resp)
        results.append({"id": "orch_route", "score": s_route, "note": note_route})
    except (urllib.error.URLError, TimeoutError, ValueError, RecursionError) as exc:
        err = _scenario_request_error(exc)
        print(f"error: orch_route request failed: {err}", file=sys.stderr)
        results.append({"id": "orch_route", "score": 0, "note": "request_failed", "error": err})

    path = _write_evidence(Path(args.out), args.model, args.base, results)
    total = sum(r.get("score", 0) for r in results)
    print(json.dumps({"path": str(path), "total": total, "scenarios": results}, indent=2))
    if any("error" in r for r in results):
        return 2
    return 0 if all(r["score"] > 0 for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())