#!/usr/bin/env python3
"""Deeper deterministic quality suite for one OpenAI-compatible endpoint (stdlib only).

  deep_quality.py <host> <port> <model> [--api-key KEY] [--label NAME]

Categories: executable code, tool calling (incl. a multi-turn tool loop), structured
output, instruction following, multi-step reasoning, SQL, and long-context retrieval.

Not a benchmark; a regression/quality comparison gate. Thinking is disabled and
temperature 0. Model-written code is executed in a child process with a timeout.
Prints one JSON summary line plus per-failure lines.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

API_KEY = None
RESULTS = []


def post(host, port, path, body, timeout=600):
    headers = {"content-type": "application/json"}
    if API_KEY:
        headers["authorization"] = f"Bearer {API_KEY}"
    req = urllib.request.Request(f"http://{host}:{port}{path}", json.dumps(body).encode(), headers)
    return urllib.request.urlopen(req, timeout=timeout)


def chat(host, port, model, messages, max_tokens=900, tools=None, retry=True):
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0,
            "reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    try:
        with post(host, port, "/v1/chat/completions", body) as r:
            d = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        if retry and e.code == 400:
            body.pop("chat_template_kwargs", None)
            return chat(host, port, model, messages, max_tokens, tools, retry=False)
        raise
    return (d.get("choices") or [{}])[0].get("message") or {}, d.get("usage") or {}


def ask(host, port, model, prompt, max_tokens=900, tools=None):
    msg, usage = chat(host, port, model, [{"role": "user", "content": prompt}], max_tokens, tools)
    return msg.get("content") or "", msg.get("tool_calls") or [], usage


def check(category, name, ok, note=""):
    RESULTS.append({"category": category, "task": name, "passed": bool(ok), "note": str(note)[:200]})


def code_of(text):
    blocks = re.findall(r"```(?:python)?\s*(.*?)```", text, re.S)
    return (blocks[0] if blocks else text).strip()


def run_py(src, tests, timeout=10):
    """Execute model code plus assertion statements in a child process."""
    program = src + "\n\n" + "\n".join(tests) + "\nprint('__OK__')\n"
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
        f.write(program)
        path = f.name
    try:
        p = subprocess.run([sys.executable, path], capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0 and "__OK__" in p.stdout, p.stderr.strip()[-160:]
    except subprocess.TimeoutExpired:
        return False, "timeout"
    finally:
        try:
            import os
            os.unlink(path)
        except OSError:
            pass


def extract_json(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no json")
    return json.loads(m.group(0))


def code_tasks(host, port, model):
    tasks = [
        ("code_merge", "Write a Python function merge_intervals(intervals) that merges overlapping closed intervals and returns a sorted list of lists. Output only the code.",
         ["assert merge_intervals([[1,3],[2,6],[8,10],[15,18]]) == [[1,6],[8,10],[15,18]]",
          "assert merge_intervals([]) == []"]),
        ("code_duration", "Write a Python function parse_duration(s) that converts strings like '1h30m', '2m', '45s', '1h' to seconds. Output only the code.",
         ["assert parse_duration('1h30m') == 5400", "assert parse_duration('2m') == 120",
          "assert parse_duration('45s') == 45", "assert parse_duration('1h') == 3600"]),
        ("code_topk", "Write a Python function top_k_frequent(nums, k) returning the k most frequent values. Output only the code.",
         ["assert set(top_k_frequent([1,1,1,2,2,3], 2)) == {1,2}"]),
        ("code_parens", "Write a Python function valid_parentheses(s) returning True when (), [], {} are balanced and correctly nested. Output only the code.",
         ["assert valid_parentheses('()[]{}')", "assert not valid_parentheses('(]')",
          "assert not valid_parentheses('([)]')", "assert valid_parentheses('{[]}')"]),
        ("code_roman", "Write a Python function roman_to_int(s) converting a Roman numeral to an integer. Output only the code.",
         ["assert roman_to_int('MCMXCIV') == 1994", "assert roman_to_int('III') == 3",
          "assert roman_to_int('LVIII') == 58"]),
        ("code_lru", "Write a Python class LRUCache with __init__(capacity), get(key) returning the value or -1, and put(key, value), evicting the least recently used. Output only the code.",
         ["c = LRUCache(2)", "c.put(1,1)", "c.put(2,2)", "assert c.get(1) == 1",
          "c.put(3,3)", "assert c.get(2) == -1", "assert c.get(3) == 3"]),
        ("code_bugfix", "This binary search is wrong for some inputs:\n\ndef binary_search(a, x):\n    lo, hi = 0, len(a)\n    while lo < hi:\n        mid = (lo + hi) // 2\n        if a[mid] < x:\n            lo = mid\n        else:\n            hi = mid\n    return lo if a[lo] == x else -1\n\nReturn the corrected function only. Output only the code.",
         ["assert binary_search([1,3,5,7], 5) == 2", "assert binary_search([1,3,5,7], 1) == 0",
          "assert binary_search([1,3,5,7], 7) == 3", "assert binary_search([1,3,5,7], 4) == -1"]),
    ]
    for name, prompt, tests in tasks:
        text, _, _ = ask(host, port, model, prompt, 900)
        ok, err = run_py(code_of(text), tests)
        check("code", name, ok, "" if ok else err)


def tool_tasks(host, port, model):
    calc = [{"type": "function", "function": {"name": "calculator", "description": "Evaluate an arithmetic expression",
             "parameters": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}}}]
    _, calls, _ = ask(host, port, model, "Use the calculator tool to compute 17*19. Call the tool.", 256, calc)
    args = " ".join(json.dumps((c.get("function") or {}).get("arguments", "")) for c in calls)
    check("tools", "tool_single",
          any((c.get("function") or {}).get("name") == "calculator" for c in calls) and "17" in args and "19" in args,
          args)

    multi = [
        {"type": "function", "function": {"name": "get_weather", "description": "Current weather for a city",
         "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}},
        {"type": "function", "function": {"name": "get_time", "description": "Current time in a city",
         "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}},
    ]
    _, calls, _ = ask(host, port, model, "What is the weather in Paris right now? Use a tool.", 256, multi)
    names = [(c.get("function") or {}).get("name") for c in calls]
    check("tools", "tool_choice", names == ["get_weather"], names)

    order = [{"type": "function", "function": {"name": "lookup_order", "description": "Look up an order by id",
              "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}}}]
    msg, _ = chat(host, port, model, [{"role": "user", "content": "Where is order A17? Use the tool, then answer."}], 256, order)
    calls = msg.get("tool_calls") or []
    ok = bool(calls) and (calls[0].get("function") or {}).get("name") == "lookup_order"
    content = ""
    if ok:
        history = [
            {"role": "user", "content": "Where is order A17? Use the tool, then answer."},
            {"role": "assistant", "content": "", "tool_calls": calls},
            {"role": "tool", "tool_call_id": calls[0].get("id", "call_0"),
             "content": json.dumps({"status": "shipped", "eta": "Dec 9"})},
        ]
        msg2, _ = chat(host, port, model, history, 200)
        content = msg2.get("content") or ""
    check("tools", "tool_multiturn", ok and ("Dec 9" in content or "December 9" in content), content[:120])


def structured_tasks(host, port, model):
    text, _, _ = ask(host, port, model, 'Return only JSON: {"user":{"name":"Ada","age":36},"roles":["admin","dev"]}. No prose.', 200)
    try:
        o = extract_json(text)
        check("structured", "json_nested", o["user"]["name"] == "Ada" and o["user"]["age"] == 36 and o["roles"] == ["admin", "dev"], text[:120])
    except Exception as e:  # noqa: BLE001 - defensive blind except is intentional
        check("structured", "json_nested", False, f"{e}: {text[:100]}")

    text, _, _ = ask(host, port, model, "Classify severity as exactly one of low, medium, high: 'The production database is down and all requests fail.' Reply with only the word.", 32)
    check("structured", "enum", text.strip().strip(".").lower() == "high", text[:60])

    text, _, _ = ask(host, port, model, 'Return only a JSON array of objects with keys name and qty for: two apples and three pears.', 200)
    try:
        arr = json.loads(re.search(r"\[.*\]", text, re.S).group(0))
        got = {(x.get("name") or "").lower().rstrip("s"): x.get("qty") for x in arr}
        check("structured", "json_array", got.get("apple") == 2 and got.get("pear") == 3, text[:120])
    except Exception as e:  # noqa: BLE001 - defensive blind except is intentional
        check("structured", "json_array", False, f"{e}: {text[:100]}")


def instruction_tasks(host, port, model):
    text, _, _ = ask(host, port, model, "Reply with exactly three lines. Each line is one lowercase color name. No numbering, no other text.", 60)
    lines = [x.strip() for x in text.strip().splitlines() if x.strip()]
    colors = {"red", "green", "blue", "yellow", "black", "white", "orange", "purple", "pink", "grey", "gray", "brown"}
    check("instruction", "three_lines", len(lines) == 3 and all(x in colors for x in lines), repr(lines[:5]))

    text, _, _ = ask(host, port, model, "In exactly one sentence of at most 12 words, say why tests matter. Do not use the word 'bug'.", 80)
    words = re.findall(r"\b\w+\b", text.strip())
    sentences = [s for s in re.split(r"[.!?]+", text.strip()) if s.strip()]
    check("instruction", "constraints", len(sentences) == 1 and 0 < len(words) <= 12 and "bug" not in text.lower(), text[:100])

    text, _, _ = ask(host, port, model, "Print the numbers 1 to 5 separated by commas and no spaces. Nothing else.", 40)
    check("instruction", "exact_format", text.strip().strip(".") == "1,2,3,4,5", text[:60])


def reasoning_tasks(host, port, model):
    cases = [
        ("train", "A train travels 60 km/h for 2.5 hours, then 80 km/h for 1.5 hours. How many km in total? Reply with just the number.", "270"),
        ("anagram", "How many distinct ways can the letters of LEVEL be arranged? Reply with just the number.", "30"),
        ("date", "What date is 45 days after 2026-01-15? Reply with just the date as YYYY-MM-DD.", "2026-03-01"),
        ("units", "Convert 3.5 GiB to MiB. Reply with just the number.", "3584"),
    ]
    for name, prompt, want in cases:
        text, _, _ = ask(host, port, model, prompt, 120)
        nums = re.findall(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
        got = nums[-1] if nums else ""
        check("reasoning", name, got.rstrip("0").rstrip(".") == want.rstrip("0").rstrip(".") or want in text, text[:80])


def sql_tasks(host, port, model):
    db = sqlite3.connect(":memory:")
    db.executescript("CREATE TABLE employees(name TEXT, dept TEXT, salary INT);"
                     "INSERT INTO employees VALUES ('Ada','eng',120),('Bob','eng',90),('Cara','ops',80);"
                     "CREATE TABLE orders(customer TEXT, amount INT);"
                     "INSERT INTO orders VALUES ('amy',10),('bob',30),('amy',15),('cara',5);")
    schema = ("employees(name, dept, salary); orders(customer, amount). "
              "Rows: employees (Ada,eng,120),(Bob,eng,90),(Cara,ops,80); orders (amy,10),(bob,30),(amy,15),(cara,5).")
    for name, prompt, want in [
        ("sql_max", "Write one SQLite query that returns the name of the highest-paid employee. Output only the SQL, no markdown.", [("Ada",)]),
        ("sql_group", "Write one SQLite query returning customer and total amount for each customer, ordered by total descending. Output only the SQL, no markdown.", [("bob", 30), ("amy", 25), ("cara", 5)]),
    ]:
        text, _, _ = ask(host, port, model, f"Schema: {schema} {prompt}", 200)
        sql = re.sub(r"```(?:sql)?|```", "", text).strip().rstrip(";")
        try:
            got = db.execute(sql).fetchall()
            check("sql", name, got == want, f"got={got}")
        except Exception as e:  # noqa: BLE001 - defensive blind except is intentional
            check("sql", name, False, f"{e}: {sql[:100]}")


def long_context_tasks(host, port, model):
    _filler = ("Reference note {i}: the maintenance window for rack {i} is scheduled and documented in the operations log. "
              "This line is filler and carries no access information. ")
    for name, target_tokens, depth in [("ctx_16k", 16000, 0.7), ("ctx_45k", 45000, 0.4)]:
        code = f"ZX-{target_tokens}-Q7"
        approx_chars = target_tokens * 4
        unit = "Reference note: the maintenance window for this rack is scheduled and documented in the operations log. This line is filler. "
        n = max(1, approx_chars // len(unit))
        lines = [unit] * n
        pos = int(n * depth)
        lines.insert(pos, f"The access code for Project ARGENT is {code}. ")
        prompt = ("".join(lines) + "\n\nQuestion: What is the access code for Project ARGENT? Reply with only the code.")
        text, _, usage = ask(host, port, model, prompt, 40)
        check("long_context", name, code in text, f"usage={usage} out={text[:60]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("host")
    ap.add_argument("port")
    ap.add_argument("model")
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--label", default="engine")
    ap.add_argument("--only", default="", help="comma-separated categories: code,tool,structured,instruction,reasoning,sql,long_context")
    a = ap.parse_args()
    global API_KEY
    API_KEY = a.api_key

    fns = [code_tasks, tool_tasks, structured_tasks, instruction_tasks, reasoning_tasks, sql_tasks, long_context_tasks]
    if a.only:
        wanted = {x.strip() for x in a.only.split(",")}
        fns = [fn for fn in fns if fn.__name__.replace("_tasks", "") in wanted]
    for fn in fns:
        try:
            fn(a.host, a.port, a.model)
        except Exception as e:  # keep going; a category failure is evidence too  # noqa: BLE001 - defensive blind except is intentional
            check(fn.__name__.replace("_tasks", ""), f"{fn.__name__}_error", False, repr(e))

    passed = sum(1 for r in RESULTS if r["passed"])
    by_cat = {}
    for r in RESULTS:
        c = by_cat.setdefault(r["category"], {"passed": 0, "total": 0})
        c["total"] += 1
        c["passed"] += int(r["passed"])
    print(json.dumps({"label": a.label, "passed": passed, "total": len(RESULTS), "by_category": by_cat,
                      "failures": [r for r in RESULTS if not r["passed"]]}), flush=True)
    for r in RESULTS:
        if not r["passed"]:
            print(json.dumps({"label": a.label, "task": r["task"], "category": r["category"], "note": r["note"]}), flush=True)


if __name__ == "__main__":
    main()
