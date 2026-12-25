#!/usr/bin/env python3
"""Low-risk client pass through the MS-S1 gateway: Gufo vs the MoE trial alias.

  GATEWAY_TOKEN=... moe_trial_client_pass.py [--base URL] [--cacert PATH] [--out FILE]

Runs a small representative set (chat, streaming, tool call, structured output, executable code,
8k-context needle) against two aliases and reports per-task success, latency, TTFT and decode rate.
Nothing is written outside the evidence file.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

DEFAULT_BASE = "https://10.0.8.6:8443"
DEFAULT_CA = "evidence/ai-ms-s1-max-01/gateway-ca.crt"
ALIASES = ("engineering/interactive-moe", "engineering/interactive-rocm")


def _open(base, path, body, token, cafile, stream=False):
    ctx = ssl.create_default_context(cafile=cafile)
    req = urllib.request.Request(f"{base}{path}", data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json",
                                          "authorization": f"Bearer {token}"})
    return urllib.request.urlopen(req, timeout=300, context=ctx)


def chat(base, alias, messages, token, cafile, max_tokens=256, tools=None, stream=False, retry=True):
    body = {"model": alias, "messages": messages, "max_tokens": max_tokens, "temperature": 0,
            "reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    body["stream"] = stream
    if stream:
        body["stream_options"] = {"include_usage": True}
    try:
        with _open(base, "/v1/chat/completions", body, token, cafile, stream) as r:
            if not stream:
                d = json.loads(r.read().decode())
                msg = (d.get("choices") or [{}])[0].get("message") or {}
                return msg, d.get("usage") or {}, d.get("timings") or {}, 0.0
            t0 = time.monotonic()
            ttft = None
            text, usage, timings = [], {}, {}
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                d = json.loads(payload)
                if ttft is None and (d.get("choices") or [{}])[0].get("delta", {}).get("content"):
                    ttft = time.monotonic() - t0
                for ch in d.get("choices") or []:
                    c = (ch.get("delta") or {}).get("content")
                    if c:
                        text.append(c)
                if d.get("usage"):
                    usage = d["usage"]
                if d.get("timings"):
                    timings = d["timings"]
            return {"content": "".join(text)}, usage, timings, (ttft or 0.0)
    except urllib.error.HTTPError as e:
        if retry and e.code == 400:
            return chat(base, alias, messages, token, cafile, max_tokens, tools, stream, retry=False)
        raise


def run_py(src, asserts, timeout=10):
    program = src + "\n\n" + "\n".join(asserts) + "\nprint('__OK__')\n"
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(program)
        path = f.name
    try:
        p = subprocess.run([sys.executable, path], capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0 and "__OK__" in p.stdout
    except subprocess.TimeoutExpired:
        return False
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def code_of(text):
    blocks = re.findall(r"```(?:python)?\s*(.*?)```", text, re.S)
    return (blocks[0] if blocks else text).strip()


def tasks_for(base, alias, token, cafile):
    out = []

    def rec(task, ok, wall, ttft=0.0, usage=None, note=""):
        out.append({"alias": alias, "task": task, "ok": bool(ok), "wall_s": round(wall, 3),
                    "ttft_s": round(ttft, 3), "usage": usage or {}, "note": str(note)[:120]})

    t0 = time.monotonic()
    msg, usage, timings, _ = chat(base, alias, [{"role": "user", "content": "Reply with exactly OK"}], token, cafile, 256)
    text = (msg.get("content") or "").strip()
    rec("chat_ok", "OK" in text, time.monotonic() - t0, usage=usage,
        note=f"content={text[:40]!r} decode={timings.get('predicted_per_second')}")

    t0 = time.monotonic()
    msg, usage, timings, ttft = chat(base, alias, [{"role": "user", "content": "Name three primary colors, comma-separated."}],
                                     token, cafile, 96, stream=True)
    text = (msg.get("content") or "")
    rec("stream", ttft > 0 and len(text) > 5, time.monotonic() - t0, ttft, usage,
        note=f"chars={len(text)} ttft={ttft:.3f}")

    calc = [{"type": "function", "function": {"name": "calculator", "description": "Evaluate an arithmetic expression",
             "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}}}]
    t0 = time.monotonic()
    msg, usage, _, _ = chat(base, alias, [{"role": "user", "content": "Use the calculator tool to compute 17*19. Call the tool."}],
                            token, cafile, 256, tools=calc)
    calls = msg.get("tool_calls") or []
    args = " ".join(json.dumps((c.get("function") or {}).get("arguments", "")) for c in calls)
    rec("tool", any((c.get("function") or {}).get("name") == "calculator" for c in calls) and "17" in args and "19" in args,
        time.monotonic() - t0, usage=usage, note=args[:80])

    t0 = time.monotonic()
    msg, usage, _, _ = chat(base, alias, [{"role": "user", "content": 'Return only JSON: {"city":"Paris","country":"France"}. No prose.'}],
                            token, cafile, 128)
    text = msg.get("content") or ""
    ok = False
    try:
        o = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
        ok = o.get("city") == "Paris" and o.get("country") == "France"
    except Exception:  # noqa: BLE001 - defensive blind except is intentional
        pass
    rec("structured", ok, time.monotonic() - t0, usage=usage, note=text[:80])

    t0 = time.monotonic()
    msg, usage, _, _ = chat(base, alias, [{"role": "user", "content": "Write a Python function add(a,b) returning the sum. Output only the code."}],
                            token, cafile, 700)
    ok = run_py(code_of(msg.get("content") or ""), ["assert add(2,3) == 5", "assert add(-1,1) == 0"])
    rec("code", ok, time.monotonic() - t0, usage=usage)

    code = "ZX-8K-L4"
    unit = "Context filler line: the maintenance window for this rack is recorded in the operations log. "
    n = max(1, (8000 * 4) // len(unit))
    lines = [unit] * n
    lines.insert(int(n * 0.6), f"The access code for Project ARGENT is {code}. ")
    prompt = "".join(lines) + "\n\nWhat is the access code for Project ARGENT? Reply with only the code."
    t0 = time.monotonic()
    msg, usage, _, _ = chat(base, alias, [{"role": "user", "content": prompt}], token, cafile, 40)
    rec("ctx8k", code in (msg.get("content") or ""), time.monotonic() - t0, usage=usage,
        note=f"prompt_tokens={usage.get('prompt_tokens')}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--cacert", default=DEFAULT_CA)
    ap.add_argument("--out", default="")
    ap.add_argument("--aliases", default=",".join(ALIASES))
    a = ap.parse_args()
    token = os.environ.get("GATEWAY_TOKEN", "").strip()
    if not token:
        raise SystemExit("GATEWAY_TOKEN is not set")
    rows = []
    for alias in [x.strip() for x in a.aliases.split(",") if x.strip()]:
        rows.extend(tasks_for(a.base, alias, token, a.cacert))
    for r in rows:
        print(json.dumps(r), flush=True)
    summary = {}
    for r in rows:
        s = summary.setdefault(r["alias"], {"passed": 0, "total": 0, "wall_s": 0.0, "ttft_s": []})
        s["total"] += 1
        s["passed"] += int(r["ok"])
        s["wall_s"] = round(s["wall_s"] + r["wall_s"], 3)
        if r["ttft_s"]:
            s["ttft_s"].append(r["ttft_s"])
    print(json.dumps({"summary": summary}), flush=True)
    if a.out:
        os.makedirs(os.path.dirname(a.out), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
            f.write(json.dumps({"summary": summary}) + "\n")


if __name__ == "__main__":
    main()
