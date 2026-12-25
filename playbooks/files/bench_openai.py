#!/usr/bin/env python3
"""One workload for any OpenAI-compatible server: agent-style turns, tool calls, concurrency."""
import argparse, hashlib, json, random, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

WORDS = ("queue retry lease worker shard token cache index batch route audit policy digest ledger "
         "cursor frame socket quota probe drain node pool slot epoch fence vault grant span").split()


def source(seed, tokens):
    """Deterministic, non-repeating code-like text of about `tokens` tokens."""
    r, out, size, n = random.Random(seed), [], 0, 0
    while size < tokens * 3.6:
        a, b, c = r.sample(WORDS, 3)
        n += 1
        block = (f"# module {a}_{n}.py\ndef {a}_{b}_{n}({c}, limit={r.randint(2, 9999)}):\n"
                 f"    \"\"\"Apply the {b} rule to each {c} before the {a} closes.\"\"\"\n"
                 f"    return [x * {r.randint(2, 97)} for x in {c}[:limit] if x % {r.randint(2, 31)}]\n\n")
        out.append(block)
        size += len(block)
    return "".join(out)


def stream(url, model, messages, max_tokens, tools=None, timeout=1800):
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0,
            "stream": True, "stream_options": {"include_usage": True}}
    if tools:
        body["tools"] = tools
    req = urllib.request.Request(url + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    start = time.perf_counter()
    first = last = None
    content, reasoning, calls, usage = [], [], {}, {}
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for line in resp:
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                break
            event = json.loads(data)
            if event.get("error"):
                raise RuntimeError(json.dumps(event["error"])[:500])
            usage = event.get("usage") or usage
            for choice in event.get("choices") or []:
                delta = choice.get("delta") or {}
                think = delta.get("reasoning_content") or delta.get("reasoning")
                if think:
                    reasoning.append(think)
                if delta.get("content"):
                    content.append(delta["content"])
                for call in delta.get("tool_calls") or []:
                    slot = calls.setdefault(call.get("index", 0), {"name": "", "arguments": ""})
                    fn = call.get("function") or {}
                    slot["name"] += fn.get("name") or ""
                    slot["arguments"] += fn.get("arguments") or ""
                if think or delta.get("content") or delta.get("tool_calls"):
                    last = time.perf_counter()
                    first = first or last
    total = time.perf_counter() - start
    if first is None:
        raise RuntimeError("no output tokens")
    completion = usage.get("completion_tokens")
    if not completion or not usage.get("prompt_tokens"):
        raise RuntimeError("no usage in stream")
    per_token = (last - first) / (completion - 1) if completion > 1 else None
    text = "".join(content)
    return {"ttft_s": first - start, "total_s": total, "s_per_token": per_token,
            "latency_256_s": None if per_token is None else first - start + 255 * per_token,
            "prompt_tokens": usage["prompt_tokens"], "completion_tokens": completion,
            "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
            "reasoning_separated": bool(reasoning) and "<think>" not in text,
            "content": text, "reasoning": "".join(reasoning), "tool_calls": list(calls.values())}


def tool(name, description, **props):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": {k: {"type": v} for k, v in props.items()}, "required": list(props)}}}


TOOLS = [tool("get_weather", "Current weather for a city.", city="string"),
         tool("read_file", "Read a file from the repository.", path="string"),
         tool("run_tests", "Run the test suite for one directory.", directory="string", verbose="boolean"),
         tool("search_code", "Search the repository for text.", query="string", max_results="integer"),
         tool("create_ticket", "Open a ticket.", title="string", severity="integer")]

CASES = [
    ("weather", "What is the weather in Oslo right now?", "get_weather", {"city": "Oslo"}),
    ("read", "Open the file src/gateway/server.py and show me.", "read_file", {"path": "src/gateway/server.py"}),
    ("read2", "I need the contents of README.md.", "read_file", {"path": "README.md"}),
    ("tests", "Run the tests in tests/unit with verbose output.", "run_tests", {"directory": "tests/unit", "verbose": True}),
    ("tests2", "Run the test suite for services/api, not verbose.", "run_tests", {"directory": "services/api", "verbose": False}),
    ("search", "Search the code for 'lease_ttl' and return at most 5 results.", "search_code", {"query": "lease_ttl", "max_results": 5}),
    ("search2", "Find up to 20 places in the repository that mention TODO.", "search_code", {"query": "TODO", "max_results": 20}),
    ("ticket", "Open a severity 2 ticket titled 'GPU worker restart loop'.", "create_ticket", {"title": "GPU worker restart loop", "severity": 2}),
    ("ticket2", "File a ticket, severity 4, with the title 'Docs typo'.", "create_ticket", {"title": "Docs typo", "severity": 4}),
    ("weather2", "Do I need an umbrella in Lisbon today? Check the weather.", "get_weather", {"city": "Lisbon"}),
    ("none", "What is 2 + 3? Answer directly without any tool.", None, None),
    ("nested", "Read the file at inventory/production/host_vars/ai.yml.", "read_file", {"path": "inventory/production/host_vars/ai.yml"}),
]


def judge(result, name, args):
    calls = result["tool_calls"]
    if name is None:
        return not calls and "5" in result["content"]
    if len(calls) != 1 or calls[0]["name"] != name:
        return False
    try:
        return json.loads(calls[0]["arguments"]) == args
    except ValueError:
        return False


def wait_ready(url, model, seconds):
    deadline = time.time() + seconds
    while True:
        try:
            return stream(url, model, [{"role": "user", "content": "Reply with the word ready."}], 16, timeout=600)
        except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
            if time.time() > deadline:
                raise RuntimeError(f"server not ready: {error}")
            time.sleep(5)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--sizes", default="4000,16000,48000")
    p.add_argument("--reps", type=int, default=2)
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--max-tokens", type=int, default=256)
    p.add_argument("--ready-timeout", type=int, default=1200)
    a = p.parse_args()
    report = {"model": a.model, "cells": [], "tools": [], "concurrent": [], "errors": []}

    def save():
        with open(a.out, "w") as f:
            json.dump(report, f, indent=1)

    begun = time.time()
    wait_ready(a.url, a.model, a.ready_timeout)
    report["ready_s"] = time.time() - begun
    sizes = [int(s) for s in a.sizes.split(",")]
    system = {"role": "system", "content": "You are a coding agent. Be concise."}

    for name, ask, expected, args in CASES:
        try:
            r = stream(a.url, a.model, [system, {"role": "user", "content": ask}], 1024, tools=TOOLS)
            report["tools"].append({"name": name, "passed": judge(r, expected, args), "calls": r["tool_calls"],
                                    "content": r["content"][:200]})
        except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
            report["tools"].append({"name": name, "passed": False, "error": str(error)[:400]})
        save()

    for size in sizes:
        for rep in range(a.reps):
            first = [system, {"role": "user", "content": source(size * 100 + rep, size)
                              + "\nSummarise what these modules do and name one risk."}]
            messages = first
            for turn in (1, 2):
                cell = {"size": size, "rep": rep, "turn": turn,
                        "prompt_sha": hashlib.sha256(json.dumps(messages).encode()).hexdigest()[:12]}
                try:
                    r = stream(a.url, a.model, messages, a.max_tokens)
                except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
                    report["errors"].append(f"size {size} rep {rep} turn {turn}: {error}"[:600])
                    save()
                    break
                cell.update({k: v for k, v in r.items() if k not in ("content", "reasoning", "tool_calls")})
                cell["reply_head"] = (r["content"] or r["reasoning"])[:200]
                report["cells"].append(cell)
                save()
                reply = {"role": "assistant", "content": r["content"]}
                if r["reasoning"]:
                    reply["reasoning_content"] = r["reasoning"]
                messages = messages + [reply, {"role": "user", "content": "Now write a unit test for the first function."}]

    for size in sizes[:2]:
        def one(i, size=size):
            return stream(a.url, a.model, [system, {"role": "user", "content": source(7_000_000 + size + i, size)
                                                    + "\nSummarise these modules."}], a.max_tokens)
        begun, done, errors = time.time(), [], []
        with ThreadPoolExecutor(a.concurrency) as pool:
            for future in [pool.submit(one, i) for i in range(a.concurrency)]:
                try:
                    done.append(future.result())
                except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
                    errors.append(str(error)[:300])
        report["concurrent"].append({"size": size, "n": a.concurrency, "errors": len(errors), "messages": errors,
                                     "wall_s": time.time() - begun,
                                     "completion_tokens": sum(r["completion_tokens"] for r in done),
                                     "max_ttft_s": max((r["ttft_s"] for r in done), default=None)})
        save()
    save()


if __name__ == "__main__":
    main()
