#!/usr/bin/env python3
"""Small deterministic quality gate for one OpenAI-compatible endpoint (stdlib only).

  engine_quality.py <host> <port> <model> [--api-key KEY] [--label NAME]

Twelve tasks: arithmetic, GSM8K-style, JSON shape, instruction following, three
executable Python functions, and one tool call. Thinking is disabled. Prints one
JSON summary line and per-task failures. Not a benchmark; a regression gate.
"""
import argparse, json, re, urllib.request

API_KEY = None


def ask(host, port, model, prompt, max_tokens=600, tools=None):
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens, "temperature": 0,
            "reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    headers = {"content-type": "application/json"}
    if API_KEY:
        headers["authorization"] = f"Bearer {API_KEY}"
    req = urllib.request.Request(f"http://{host}:{port}/v1/chat/completions", json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            d = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 400 and "chat_template_kwargs" in body:
            body.pop("chat_template_kwargs", None)
            return ask(host, port, model, prompt, max_tokens, tools)
        raise
    m = (d.get("choices") or [{}])[0].get("message") or {}
    return m.get("content") or "", m.get("tool_calls") or [], d.get("usage") or {}


def code_of(text):
    blocks = re.findall(r"```(?:python)?\s*(.*?)```", text, re.S)
    return (blocks[0] if blocks else text).strip()


def run_py(src, checks):
    try:
        ns = {}
        exec(src, ns)
        return all(fn(ns) for fn in checks)
    except Exception:  # noqa: BLE001 - defensive blind except is intentional
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("host"); ap.add_argument("port"); ap.add_argument("model")
    ap.add_argument("--api-key", default=None); ap.add_argument("--label", default="engine")
    a = ap.parse_args()
    global API_KEY
    API_KEY = a.api_key
    H, P, M = a.host, a.port, a.model
    results = []

    def check(name, ok, note=""):
        results.append((name, bool(ok), note))

    for name, prompt, want in [
        ("mul", "What is 37*89? Reply with just the number.", "3293"),
        ("add", "What is 1234+5678? Reply with just the number.", "6912"),
        ("sub", "What is 1000-378? Reply with just the number.", "622"),
        ("div", "What is 144/12? Reply with just the number.", "12"),
        ("gsm", "A shop sells 3 apples for $2. How much for 12 apples? Reply with just the dollar amount.", "8"),
    ]:
        text, _, _ = ask(H, P, M, prompt, 64)
        nums = re.findall(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
        check(name, bool(nums) and nums[-1].rstrip("0").rstrip(".") == str(want).rstrip("0").rstrip("."),
              text.strip()[:80])

    text, _, _ = ask(H, P, M, 'Return only JSON with keys city and country for Paris, France. No prose.', 120)
    try:
        obj = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
        check("json", obj.get("city", "").lower() == "paris" and obj.get("country", "").lower() == "france", text[:80])
    except Exception:  # noqa: BLE001 - defensive blind except is intentional
        check("json", False, text[:80])

    text, _, _ = ask(H, P, M, "Reply with exactly the word BANANA and nothing else.", 24)
    check("instruction", text.strip().strip(".").upper() == "BANANA", text.strip()[:40])

    def code_task(name, prompt, checks):
        text, _, _ = ask(H, P, M, prompt, 700)
        ok = run_py(code_of(text), checks)
        check(name, ok, "" if ok else code_of(text)[:120])

    code_task("code_add", "Write a Python function add(a, b) that returns the sum. Output only the code.",
              [lambda ns: ns["add"](2, 3) == 5 and ns["add"](-1, 1) == 0])
    code_task("code_pal", "Write a Python function is_palindrome(s) returning True when s reads the same forwards and backwards, ignoring case. Output only the code.",
              [lambda ns: ns["is_palindrome"]("Racecar") and not ns["is_palindrome"]("abc")])
    code_task("code_fizz", "Write a Python function fizzbuzz(n) returning a list of strings for 1..n with Fizz/Buzz/FizzBuzz rules. Output only the code.",
              [lambda ns: ns["fizzbuzz"](5) == ["1", "2", "Fizz", "4", "Buzz"]])

    tools = [{"type": "function", "function": {"name": "calculator", "description": "Evaluate an expression",
              "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}}}]
    _, calls, _ = ask(H, P, M, "Use the calculator tool to compute 17*19. Call the tool.", 256, tools)
    args = " ".join((c.get("function") or {}).get("arguments", "") for c in calls)
    check("tool", any((c.get("function") or {}).get("name") == "calculator" for c in calls) and ("17*19" in args or "17 * 19" in args),
          str(args)[:80])

    passed = sum(1 for _, ok, _ in results if ok)
    print(json.dumps({"label": a.label, "passed": passed, "total": len(results),
                      "failures": [{"task": n, "note": note} for n, ok, note in results if not ok]}), flush=True)
    for n, ok, note in results:
        if not ok:
            print(json.dumps({"label": a.label, "task": n, "note": note}), flush=True)


if __name__ == "__main__":
    main()
