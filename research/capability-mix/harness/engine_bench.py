#!/usr/bin/env python3
"""Cross-engine depth benchmark for one OpenAI-compatible endpoint on loopback.

Runs on the host; stdlib only. One JSON line per measurement on stdout.

  engine_bench.py <port> <model> --depths 1000,16000,45000,65000 [--warm]
                  [--tools] [--coherence] [--max-tokens 16] [--thinking on|off]
                  [--label NAME]

Cold requests use a unique nonce so no prompt cache can serve them. `--warm`
repeats the deepest prompt with a one-line suffix and reports the server's own
prompt/cache counts (llama.cpp `timings`, vLLM `prompt_tokens_details`).
"""
import argparse, json, random, re, sys, time, urllib.error, urllib.request

CALC_TOOLS = [{
    "type": "function",
    "function": {
        "name": "calculator",
        "description": "Evaluate an arithmetic expression.",
        "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]},
    },
}]


API_KEY = None
HOST = "127.0.0.1"


def post(port, path, body, timeout=3600):
    headers = {"content-type": "application/json"}
    if API_KEY:
        headers["authorization"] = f"Bearer {API_KEY}"
    req = urllib.request.Request(f"http://{HOST}:{port}{path}", json.dumps(body).encode(), headers)
    return urllib.request.urlopen(req, timeout=timeout)


def request_body(model, messages, max_tokens, thinking, tools=None):
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0,
            "stream": True, "stream_options": {"include_usage": True}}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    if thinking == "off":
        body["reasoning_effort"] = "none"
        body["chat_template_kwargs"] = {"enable_thinking": False}
    return body


def stream(port, body, timeout=3600):
    """Return (ttft_s, wall_s, usage, timings, text, tool_calls, finish)."""
    t0 = time.monotonic(); first = None; usage = {}; timings = {}; text = []; calls = []; finish = None
    with post(port, "/v1/chat/completions", body, timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                c = json.loads(payload)
            except json.JSONDecodeError:
                continue
            usage = c.get("usage") or usage
            timings = c.get("timings") or timings
            for ch in c.get("choices") or []:
                finish = ch.get("finish_reason") or finish
                d = ch.get("delta") or {}
                piece = d.get("content") or d.get("reasoning_content")
                if piece:
                    if first is None:
                        first = time.monotonic() - t0
                    text.append(piece)
                for tc in d.get("tool_calls") or []:
                    calls.append(tc)
    wall = time.monotonic() - t0
    return first, wall, usage, timings, "".join(text), calls, finish


def attempt(port, body):
    """Retry without optional reasoning fields when a server refuses them."""
    try:
        return stream(port, body)
    except urllib.error.HTTPError as e:
        if e.code != 400 or "reasoning" not in body:
            raise
        body = dict(body); body.pop("chat_template_kwargs", None)
        try:
            return stream(port, body)
        except urllib.error.HTTPError:
            body.pop("reasoning_effort", None)
            return stream(port, body)


def one(port, model, tokens, thinking, max_tokens, label, extra=""):
    nonce = f"[{random.random()}] "
    # ~4.1 chars/token for the neutral filler; the server's usage is authoritative.
    text = nonce + "Synthetic neutral context. " * max(1, int(tokens / 4.1)) + extra + "\nWrite a detailed explanation of how B-trees work."
    ttft, wall, usage, timings, out, calls, finish = attempt(
        port, request_body(model, [{"role": "user", "content": text}], max_tokens, thinking))
    pt = usage.get("prompt_tokens") or (timings.get("prompt_n") and timings.get("prompt_n") + (timings.get("cache_n") or 0))
    ct = usage.get("completion_tokens") or timings.get("predicted_n")
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    if cached is None:
        cached = timings.get("cache_n")
    row = {"label": label, "target_tokens": tokens, "prompt_tokens": pt, "completion_tokens": ct,
           "cached_tokens": cached, "ttft_s": round(ttft, 3) if ttft else None,
           "prefill_tok_s": round((pt or 0) / ttft) if ttft and pt else None,
           "wall_s": round(wall, 2), "decode_tok_s": round((ct or 0) / (wall - ttft), 1) if ttft and ct and wall > ttft else None,
           "finish": finish, "text_chars": len(out)}
    if timings:
        row["timings"] = timings
    print(json.dumps(row), flush=True)
    return row, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("port", type=int)
    ap.add_argument("model")
    ap.add_argument("--depths", default="1000,16000,45000,65000")
    ap.add_argument("--max-tokens", type=int, default=16)
    ap.add_argument("--thinking", choices=["on", "off"], default="off")
    ap.add_argument("--label", default="engine")
    ap.add_argument("--warm", action="store_true")
    ap.add_argument("--tools", action="store_true")
    ap.add_argument("--coherence", type=int, default=0, help="generate N tokens and check for loops")
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    global API_KEY, HOST
    API_KEY = a.api_key
    HOST = a.host
    depths = [int(x) for x in a.depths.split(",") if x]
    for d in depths:
        one(a.port, a.model, d, a.thinking, a.max_tokens, a.label)

    if a.tools:
        msgs = [{"role": "user", "content": "Use the calculator tool to compute 17*19. Call the tool; do not answer directly."}]
        _, wall, usage, timings, out, calls, finish = attempt(
            a.port, request_body(a.model, msgs, 256, a.thinking, CALC_TOOLS))
        names = [((c.get("function") or {}).get("name")) for c in calls]
        args = " ".join(((c.get("function") or {}).get("arguments") or "") for c in calls)
        print(json.dumps({"label": a.label, "test": "tools", "tool_calls": len(calls), "names": names,
                          "has_17x19": "17*19" in args or "17 * 19" in args, "wall_s": round(wall, 2),
                          "finish": finish, "chars": len(out)}), flush=True)

    if a.coherence:
        msgs = [{"role": "user", "content": "Write a Python function that merges two sorted lists. Include a docstring and a short example."}]
        _, wall, usage, timings, out, calls, finish = attempt(
            a.port, request_body(a.model, msgs, a.coherence, a.thinking))
        words = re.findall(r"\S+", out)
        worst = 1
        for n in (4, 8):
            seen = {}
            for i in range(len(words) - n + 1):
                g = " ".join(words[i:i + n])
                seen[g] = seen.get(g, 0) + 1
                worst = max(worst, seen[g])
        print(json.dumps({"label": a.label, "test": "coherence", "completion_tokens": (usage or {}).get("completion_tokens"),
                          "finish": finish, "chars": len(out), "max_repeated_ngram": worst,
                          "ok": len(out) > 40 and worst < 20}), flush=True)


if __name__ == "__main__":
    main()
