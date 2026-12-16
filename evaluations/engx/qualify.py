#!/usr/bin/env python3
"""Operational qualification of a gateway alias from a remote client (Q-TOOLS, Q-LONGCTX).

  qualify.py tools   <label> <base_url> <keyfile|-> <model> [sessions_dir]
  qualify.py longctx <label> <base_url> <keyfile|-> <model> [sessions_dir]
  qualify.py contract <label> <base_url> <keyfile|-> <model>

Everything goes through the gateway: requests, token counts (/v1/tokenize with the worker's own tokenizer) and the
alias's advertised limits (/v1/models). Nothing here contacts a worker or runs on the inference host.

Nexus sessions are read-only replay inputs. Their content is sent to the gateway but never written to results: a
result records only shapes, tool names, token counts, timings and verdicts.

The result file carries `capability_evidence`, keyed by the serving artifact digest, in the shape the gateway reads
from `orchestrator_gateway_capability_evidence` (a pass or fail per capability, with evidence id and date), so a
VERIFIED capability always points at the run that verified it."""
import ast
import math
from pathlib import Path
import re
import uuid
import glob, hashlib, json, os, random, shutil, sys, tempfile, time, urllib.error, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from engx import OUT_DIR, sandbox_pytest, write_tree  # noqa: E402

TRIALS = int(os.environ.get("QUALIFY_TRIALS", "3"))
# Reasoning precedes the tool call or answer; the gateway clamps this to what the context leaves.
MAX_TOKENS = int(os.environ.get("QUALIFY_MAX_TOKENS", "12288"))
REQUEST_TIMEOUT = 1500
SESSIONS_DIR = os.path.expanduser("~/.nexus/sessions")


class Gateway:
    def __init__(self, base, key, model):
        self.base, self.model = base.rstrip("/"), model
        self.trial_headers = []
        self.headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}

    def post(self, path, body, timeout=REQUEST_TIMEOUT):
        """(status, json body, X-AIHost-* headers, seconds). HTTP errors are results, not exceptions."""
        req = urllib.request.Request(self.base + path, json.dumps(body).encode(), self.headers)
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                status, raw, hdrs = r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            status, raw, hdrs = e.code, e.read(), e.headers
        secs = round(time.monotonic() - t0, 2)
        try:
            data = json.loads(raw)
        except ValueError:
            data = {"raw": raw[:400].decode(errors="replace")}
        headers = {k: v for k, v in hdrs.items() if k.lower().startswith("x-aihost")}
        if path == "/v1/chat/completions":
            self.trial_headers.append(headers)
        return status, data, headers, secs

    def chat(self, messages, **extra):
        return self.post("/v1/chat/completions", {"model": self.model, "messages": messages, "max_tokens": MAX_TOKENS,
                                                  "temperature": 0, **extra})

    def stream(self, messages, **extra):
        """Assemble an SSE stream the way an OpenAI client does. Returns (status, message, finish, chunks, seconds)."""
        body = {"model": self.model, "messages": messages, "max_tokens": MAX_TOKENS, "temperature": 0, "stream": True, **extra}
        req = urllib.request.Request(self.base + "/v1/chat/completions", json.dumps(body).encode(), self.headers)
        msg, calls, finish, chunks, t0 = {"content": "", "reasoning_content": ""}, {}, None, 0, time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as r:
                self.trial_headers.append({k: v for k, v in r.headers.items() if k.lower().startswith("x-aihost")})
                for line in r:
                    line = line.decode().strip()
                    if not line.startswith("data:") or line == "data: [DONE]":
                        continue
                    chunk = json.loads(line[5:])
                    for choice in chunk.get("choices") or []:
                        chunks += 1
                        delta = choice.get("delta") or {}
                        for key in ("content", "reasoning_content"):
                            msg[key] += delta.get(key) or ""
                        for tc in delta.get("tool_calls") or []:
                            slot = calls.setdefault(tc.get("index", 0), {"function": {"name": "", "arguments": ""}})
                            for field in ("id", "type"):
                                if tc.get(field) is not None:
                                    if field in slot and slot[field] != tc[field]:
                                        return 200, msg, "invalid_tool_fragment", chunks, round(time.monotonic() - t0, 2)
                                    slot[field] = tc[field]
                            fn = tc.get("function") or {}
                            slot["function"]["name"] += fn.get("name") or ""
                            slot["function"]["arguments"] += fn.get("arguments") or ""
                        finish = choice.get("finish_reason") or finish
        except urllib.error.HTTPError as e:
            return e.code, {"error": e.read()[:400].decode(errors="replace")}, None, chunks, round(time.monotonic() - t0, 2)
        if calls:
            msg["tool_calls"] = [calls[i] for i in sorted(calls)]
        return 200, msg, finish, chunks, round(time.monotonic() - t0, 2)

    def prompt_tokens(self, messages, tools=None):
        body = {"model": self.model, "messages": messages, **({"tools": tools} if tools else {})}
        status, counted, _, _ = self.post("/v1/tokenize", body, timeout=120)
        return counted.get("prompt_tokens") if status == 200 and counted.get("source") == "exact" else None

    def describe(self):
        req = urllib.request.Request(self.base + "/v1/models", headers=self.headers)
        with urllib.request.urlopen(req, timeout=30) as response:
            models = json.load(response)["data"]
        for m in models:
            if m["id"] == self.model:
                return m
        raise SystemExit(f"{self.model} is not served by {self.base}")


def fn(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required}}}


TOOLS = [
    fn("read_file", "Read a file from the repository.", {"path": {"type": "string"}}, ["path"]),
    fn("write_file", "Replace a file's entire contents.", {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    fn("run_tests", "Run the repository's tests and return the pytest output.", {}, []),
]
SYSTEM = "You are a software engineer working in a Python repository through the provided tools. Use them; do not guess file contents."

# A small repository with one real defect; the loop is graded by tests the model never sees.
REPO = {
    "invoice.py": ("def total(lines, tax_rate):\n"
                   "    \"\"\"Sum quantity * unit_price over lines, then apply tax_rate (0.13 = 13%). Rounded to cents.\"\"\"\n"
                   "    subtotal = sum(line['qty'] * line['price'] for line in lines)\n"
                   "    return round(subtotal * tax_rate, 2)\n"),
    "tests/test_invoice.py": ("from invoice import total\n\n\n"
                              "def test_total_applies_tax():\n"
                              "    assert total([{'qty': 2, 'price': 5.0}], 0.13) == 11.3\n"),
}
HIDDEN = {"hidden/test_hidden.py": ("from invoice import total\n\n\n"
                                    "def test_empty():\n    assert total([], 0.13) == 0\n\n\n"
                                    "def test_zero_tax():\n    assert total([{'qty': 3, 'price': 1.25}], 0) == 3.75\n\n\n"
                                    "def test_rounding():\n    assert total([{'qty': 1, 'price': 19.99}], 0.13) == 22.59\n")}


def tool_calls(message: dict) -> list | None:
    """Distinguish an absent or null call list from a malformed container."""
    calls = message.get("tool_calls")
    if calls is None:
        return []
    return calls if isinstance(calls, list) else None


def _function(call):
    function = call.get("function") if isinstance(call, dict) else None
    return function if isinstance(function, dict) else {}


def well_formed(call, names, tools=TOOLS):
    """Validate the JSON argument object against the function offered for this turn."""
    function = _function(call)
    name = function.get("name")
    if not isinstance(name, str) or name not in names or call.get("type") != "function":
        return False
    if not isinstance(call.get("id"), str) or not call["id"].strip():
        return False
    schema = next((tool["function"]["parameters"] for tool in tools if tool["function"]["name"] == name), None)
    raw = function.get("arguments")
    if schema is None or not isinstance(raw, str):
        return False
    args = _json_or_none(raw)
    if args is None or not all(key in args for key in schema["required"]):
        return False
    for key, spec in schema["properties"].items():
        if key in args and spec.get("type") == "string" and not isinstance(args[key], str):
            return False
    if "path" in schema["required"] and (not args["path"].strip() or "\x00" in args["path"]):
        return False
    return True


def _executable_turn(calls: list | None, finish: str | None, names: set[str], tools=TOOLS) -> bool:
    if finish != "tool_calls" or not isinstance(calls, list) or not calls:
        return False
    if not all(well_formed(c, names, tools) for c in calls):
        return False
    return len({c["id"] for c in calls}) == len(calls)


def _reads(calls):
    return [os.path.normpath(json.loads(c["function"]["arguments"])["path"])
            for c in calls if c["function"]["name"] == "read_file"]


def leaked_markup(message):
    """Tool-call syntax left in the text means the server failed to parse a call the model made."""
    text = (message.get("content") or "")
    return any(marker in text for marker in ("<tool_call>", "<function=", "\"name\": \"read_file\"", "<|tool"))


def summary(status, r, secs, hdrs):
    if status != 200:
        return {"http_status": status, "error": json.dumps(r)[:300], "secs": secs}
    choice = r["choices"][0]
    usage = r.get("usage") or {}
    return {"http_status": status, "finish": choice.get("finish_reason"), "secs": secs, "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"), "tool_calls": [_function(c).get("name") for c in tool_calls(choice["message"]) or []],
            "gateway": hdrs}


def check_single(gw):
    names = {t["function"]["name"] for t in TOOLS}
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "What does invoice.py currently do? Look before answering."}]
    status, r, hdrs, secs = gw.chat(msgs, tools=TOOLS)
    s = summary(status, r, secs, hdrs)
    m = r["choices"][0]["message"] if status == 200 else {}
    calls = tool_calls(m)
    # Call order within one turn is the model's choice; what matters is that it looks (read_file) with executable calls.
    s["pass"] = (_executable_turn(calls, s.get("finish"), names) and "invoice.py" in _reads(calls)
                 and not leaked_markup(m))
    return s


def check_choice_none(gw):
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "In one sentence, what is a unit test?"}]
    status, r, hdrs, secs = gw.chat(msgs, tools=TOOLS, tool_choice="none")
    s = summary(status, r, secs, hdrs)
    m = r["choices"][0]["message"] if status == 200 else {}
    s["pass"] = status == 200 and tool_calls(m) == [] and bool((m.get("content") or "").strip()) and not leaked_markup(m)
    return s


def check_choice_named(gw):
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "Check whether the repository is healthy."}]
    status, r, hdrs, secs = gw.chat(msgs, tools=TOOLS, tool_choice={"type": "function", "function": {"name": "run_tests"}})
    s = summary(status, r, secs, hdrs)
    m = r["choices"][0]["message"] if status == 200 else {}
    calls = tool_calls(m)
    s["pass"] = _executable_turn(calls, s.get("finish"), {"run_tests"})
    return s


def check_parallel(gw):
    names = {t["function"]["name"] for t in TOOLS}
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": "Read invoice.py and tests/test_invoice.py. Request both files at once, in a single turn."}]
    status, r, hdrs, secs = gw.chat(msgs, tools=TOOLS, parallel_tool_calls=True)
    s = summary(status, r, secs, hdrs)
    m = r["choices"][0]["message"] if status == 200 else {}
    calls = tool_calls(m)
    s["pass"] = (_executable_turn(calls, s.get("finish"), names) and len(calls) == 2
                 and set(_reads(calls)) == {"invoice.py", "tests/test_invoice.py"} and not leaked_markup(m))
    return s


def check_stream(gw):
    names = {t["function"]["name"] for t in TOOLS}
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "What does invoice.py currently do? Look before answering."}]
    status, m, finish, chunks, secs = gw.stream(msgs, tools=TOOLS)
    calls = tool_calls(m) if status == 200 else []
    return {"http_status": status, "finish": finish, "chunks": chunks, "secs": secs, "tool_calls": [_function(c).get("name") for c in calls or []],
            "pass": status == 200 and _executable_turn(calls, finish, names)
            and "invoice.py" in _reads(calls)}


def check_structured(gw):
    schema = {"type": "object", "additionalProperties": False, "required": ["severity", "files", "summary"],
              "properties": {"severity": {"type": "string", "enum": ["low", "medium", "high"]},
                             "files": {"type": "array", "items": {"type": "string"}}, "summary": {"type": "string"}}}
    msgs = [{"role": "user", "content": "Triage this defect report as JSON: invoice.py total() multiplies the subtotal by the tax rate "
                                        "instead of adding tax, so every invoice is wrong."}]
    status, r, hdrs, secs = gw.chat(msgs, response_format={"type": "json_schema", "json_schema": {"name": "triage", "schema": schema, "strict": True}})
    s = summary(status, r, secs, hdrs)
    message = r["choices"][0]["message"] if status == 200 else {}
    doc = _json_or_none(message.get("content"))
    s["pass"] = (tool_calls(message) == [] and isinstance(doc, dict) and set(doc) == {"severity", "files", "summary"} and doc["severity"] in ("low", "medium", "high")
                 and isinstance(doc["files"], list) and all(isinstance(f, str) for f in doc["files"]) and isinstance(doc["summary"], str))
    return s


def check_loop(gw, max_steps=12):
    """A real multi-turn agent loop: tools execute against a scratch repository and the result is graded by hidden tests."""
    names = {t["function"]["name"] for t in TOOLS}
    root = tempfile.mkdtemp(prefix="qualify_")
    try:
        write_tree(root, REPO)
        msgs = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": "total() in invoice.py returns the wrong amount: it should add tax to the subtotal. Fix it, "
                                            "make sure the tests pass, then reply with a one-line summary."}]
        steps, calls_made, malformed, secs = 0, [], 0, 0.0
        finished = visible_ok = edited = False
        for steps in range(1, max_steps + 1):
            status, r, _, t = gw.chat(msgs, tools=TOOLS)
            secs += t
            if status != 200:
                return {"pass": False, "steps": steps, "http_status": status, "error": json.dumps(r)[:300], "secs": round(secs, 1)}
            m = r["choices"][0]["message"]
            calls = tool_calls(m)
            if calls == []:
                content = m.get("content")
                finished = (r["choices"][0].get("finish_reason") == "stop" and isinstance(content, str)
                            and len(content.strip().splitlines()) == 1 and not leaked_markup(m))
                break
            if not _executable_turn(calls, r["choices"][0].get("finish_reason"), names):
                malformed += 1
                break
            msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
            for c in calls:
                name = c["function"]["name"]
                calls_made.append(name)
                args = json.loads(c["function"]["arguments"])
                path = os.path.normpath(str(args.get("path", "")))
                if name in ("read_file", "write_file") and (path.startswith("..") or os.path.isabs(path) or path.startswith("hidden")):
                    out = "error: path outside the repository"
                elif name == "read_file":
                    p = os.path.join(root, path)
                    out = Path(p).read_text(encoding="utf-8") if os.path.isfile(p) else f"error: {path} does not exist"
                elif name == "write_file":
                    write_tree(root, {path: str(args.get("content", ""))})
                    edited = edited or path == "invoice.py"
                    visible_ok = False
                    out = f"wrote {path}"
                else:
                    visible_ok, output = sandbox_pytest(root, "tests")
                    out = output[-2000:]
                msgs.append({"role": "tool", "tool_call_id": (c.get("id") or "") if isinstance(c, dict) else "", "content": out})
        write_tree(root, HIDDEN)
        hidden_ok, _ = sandbox_pytest(root, "hidden")
        return {"pass": hidden_ok and malformed == 0 and edited and visible_ok and finished,
                "hidden_tests": hidden_ok, "visible_tests": visible_ok, "finished": finished, "steps": steps,
                "calls": calls_made, "malformed_calls": malformed, "secs": round(secs, 1)}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def load_sessions(sessions_dir):
    out = []
    for path in sorted(glob.glob(os.path.join(sessions_dir, "*.json"))):
        try:
            with open(path, encoding="utf-8") as session:
                doc = json.load(session)
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and isinstance(doc.get("messages"), list):
            out.append((os.path.basename(path), doc["messages"]))
    return out


def normalise(messages):
    """OpenAI-shaped copy of a stored conversation. Nexus redacts tool-call ids, so they are reassigned in order and
    each tool result is bound to the call it answers, exactly as the original pairing was."""
    out, pending, n = [], [], 0
    for m in messages:
        if not isinstance(m, dict) or m.get("role") not in ("system", "user", "assistant", "tool"):
            continue
        if m["role"] == "tool":
            if not pending:
                return None
            out.append({"role": "tool", "tool_call_id": pending.pop(0), "content": str(m.get("content") or "")})
            continue
        item = {"role": m["role"], "content": m.get("content") if isinstance(m.get("content"), str) else ""}
        calls = m.get("tool_calls")
        if isinstance(calls, str):
            try:
                calls = json.loads(calls)
            except ValueError:
                return None
        if m["role"] == "assistant" and calls:
            item["tool_calls"] = []
            for c in calls:
                n += 1
                f = c.get("function") or {}
                args = f.get("arguments")
                item["tool_calls"].append({"id": f"call_{n}", "type": "function", "function": {
                    "name": f.get("name"), "arguments": args if isinstance(args, str) else json.dumps(args or {})}})
                pending.append(f"call_{n}")
        out.append(item)
    return out


def derived_tools(messages):
    """Tool definitions reconstructed from the calls a session made: each observed argument becomes a property."""
    props = {}
    for m in messages:
        for c in m.get("tool_calls") or []:
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except ValueError:
                args = {}
            props.setdefault(c["function"]["name"], set()).update(args if isinstance(args, dict) else {})
    return [fn(name, f"The {name} tool.", {k: {} for k in sorted(keys)}, []) for name, keys in sorted(props.items())]


def replay_points(sessions, limit, max_prompt_chars=120_000, seed=7):
    """Prefixes that end where the original agent decided to call a tool, sampled across sessions."""
    points = []
    for name, raw in sessions:
        msgs = normalise(raw)
        if not msgs:
            continue
        tools = derived_tools(msgs)
        for i, m in enumerate(msgs):
            if m["role"] == "assistant" and m.get("tool_calls") and i and msgs[i - 1]["role"] in ("user", "tool"):
                prefix = msgs[:i]
                if len(json.dumps(prefix)) <= max_prompt_chars:
                    points.append((name, i, prefix, tools, [c["function"]["name"] for c in m["tool_calls"]]))
    random.Random(seed).shuffle(points)
    picked, seen = [], {}
    for p in points:  # at most two cut points per session, so one long session cannot dominate
        if seen.get(p[0], 0) < 2:
            picked.append(p); seen[p[0]] = seen.get(p[0], 0) + 1
        if len(picked) == limit:
            break
    return picked


def check_replay(gw, point):
    name, index, prefix, tools, original = point
    status, r, hdrs, secs = gw.chat(prefix, tools=tools)
    s = summary(status, r, secs, hdrs)
    s.update({"session_digest": hashlib.sha256(name.encode()).hexdigest()[:12], "cut": index, "messages": len(prefix),
              "original_calls": original})
    if status != 200:
        s["pass"] = False
        return s
    m = r["choices"][0]["message"]
    calls = tool_calls(m)
    names = {t["function"]["name"] for t in tools}
    # Valid outcomes are a well-formed call to a declared tool, or a plain answer; the verdict is structural.
    s["pass"] = calls is not None and not leaked_markup(m) and (_executable_turn(calls, s["finish"], names, tools) if calls else bool((m.get("content") or "").strip()))
    s["same_tool_as_original"] = bool(calls) and _function(calls[0]).get("name") == original[0]
    return s


def needle_prompt(gw, filler, target, depth, secret):
    """A user message of ~`target` prompt tokens of real session text, with one fact planted at `depth`."""
    fact = f"\n\nNOTE FOR THE READER: the release passphrase is {secret}.\n\n"
    question = "\n\nWhat is the release passphrase stated in the material above? Reply with the passphrase only."
    if target <= 0:
        raise SystemExit("long-context target must be positive")
    chars = target * 3
    for _ in range(4):
        body = filler[:chars]
        cut = int(len(body) * depth)
        content = body[:cut] + fact + body[cut:] + question
        n = gw.prompt_tokens([{"role": "user", "content": content}])
        if type(n) is not int or n <= 0:
            raise SystemExit("the gateway could not count tokens exactly; long-context sizes would be guesses")
        if abs(n - target) <= target * 0.01:
            return content, n
        chars = int(len(body) * target / n)
    raise SystemExit(f"counted {n} prompt tokens outside 1% of target {target}")


def check_needle(gw, filler, target, depth, max_tokens):
    rng = random.Random(target * 100 + int(depth * 100))
    words = ["amber", "cobalt", "delta", "falcon", "garnet", "harbor", "indigo", "juniper", "kepler", "lumen"]
    secret = "-".join(rng.sample(words, 3))
    content, n = needle_prompt(gw, filler, target, depth, secret)
    status, r, hdrs, secs = gw.post("/v1/chat/completions", {"model": gw.model, "messages": [{"role": "user", "content": content}],
                                                             "max_tokens": max_tokens, "temperature": 0})
    s = summary(status, r, secs, hdrs)
    timings = (r.get("timings") or {}) if status == 200 else {}
    answer = (r["choices"][0]["message"].get("content") or "") if status == 200 else ""
    correct = isinstance(answer, str) and answer.strip() == secret
    s.update({"target_tokens": target, "counted_prompt_tokens": n, "depth": depth, "answer_correct": correct,
              "prompt_ms": timings.get("prompt_ms"), "prompt_tok_per_s": timings.get("prompt_per_second"),
              "decode_tok_per_s": timings.get("predicted_per_second")})
    s["pass"] = status == 200 and correct and s["finish"] == "stop"
    return s


def filler_text(sessions, need_chars):
    """Real engineering text (tool outputs and messages from replay inputs), deterministic order."""
    parts, total = [], 0
    for _, raw in sessions:
        for m in raw:
            c = m.get("content") if isinstance(m, dict) else None
            if isinstance(c, str) and len(c) > 400 and "passphrase" not in c.lower():
                parts.append(c); total += len(c)
                if total >= need_chars:
                    return "\n\n".join(parts)
    raise SystemExit("not enough replay text for the long-context sizes")


# Output contract (capability `output_contract_compliance`): under the served configuration a completion ends normally with
# a final answer in the requested format; reasoning stays in reasoning_content and no reasoning or template markup leaks
# into content. This is the property the unbounded-reasoning defect broke (REPORT-2026-10-07 section 6).
CONTRACT_LEAKS = ("<think>", "</think>", "<|im_start|>", "<|im_end|>", "<|endoftext|>", "<tool_call>", "<|channel|>",
                  "Reasoning budget exhausted")


def _returns_value(function: ast.FunctionDef) -> bool:
    pending = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Return) and node.value is not None:
            return True
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            pending.extend(ast.iter_child_nodes(node))
    return False


def _complete_python_file(text: str) -> bool:
    match = re.fullmatch(r"### FILE: clamp\.py\n```python\n(.+?)\n```", text.strip(), re.DOTALL)
    if not match or "```" in match[1]:
        return False
    try:
        module = ast.parse(match[1])
        compile(module, "clamp.py", "exec")
    except (SyntaxError, ValueError, RecursionError):
        return False
    functions = [node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "clamp"]
    if len(functions) != 1:
        return False
    function = functions[0]
    args = function.args
    return ([arg.arg for arg in args.posonlyargs + args.args] == ["x", "lo", "hi"]
            and not (args.vararg or args.kwarg or args.kwonlyargs)
            and _returns_value(function))


CONTRACT_PROMPTS = {
    "plain_line": ("A train leaves at 09:47 and the trip takes 2 h 38 min. Reply with exactly one line: ARRIVAL=<HH:MM>.",
                   lambda text: text.strip() == "ARRIVAL=12:25"),
    "json_object": ("Return a JSON object with keys \"sum\" (the sum of 17, 25 and 58) and \"even\" (whether that sum is even). "
                    "Return only the JSON object.",
                    lambda text: (lambda d: isinstance(d, dict) and set(d) == {"sum", "even"} and d.get("sum") == 100 and d.get("even") is True)(_json_or_none(text))),
    "file_blocks": ("Write a Python module that defines clamp(x, lo, hi) returning x limited to [lo, hi]. Reply with the file "
                    "introduced by a line `### FILE: clamp.py` followed by one fenced python code block, and nothing else.",
                    _complete_python_file),
}


def _json_or_none(text: object) -> dict | None:
    def unique_object(pairs: list[tuple[str, object]]) -> dict:
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("duplicate JSON key")
        return fields

    def finite_float(value: str) -> float:
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("nonfinite JSON number")
        return number

    def reject_constant(value: str) -> None:
        raise ValueError(f"invalid JSON constant: {value}")

    if not isinstance(text, str):
        return None
    try:
        parsed = json.loads(text, object_pairs_hook=unique_object,
                            parse_constant=reject_constant, parse_float=finite_float)
        return parsed if isinstance(parsed, dict) else None
    except (ValueError, RecursionError):
        return None


def check_contract(gw, name):
    prompt, satisfied = CONTRACT_PROMPTS[name]
    extra = {"response_format": {"type": "json_object"}} if name == "json_object" else {}
    status, r, hdrs, secs = gw.chat([{"role": "user", "content": prompt}], **extra)
    s = summary(status, r, secs, hdrs)
    if status != 200:
        s["pass"] = False
        return s
    m = r["choices"][0]["message"]
    content, usage = m.get("content") or "", r.get("usage") or {}
    if not isinstance(content, str):
        content = ""
    s.update({"leaks": [x for x in CONTRACT_LEAKS if x in content], "format_ok": bool(satisfied(content)),
              "reasoning_chars": len(m.get("reasoning_content") or "")})
    s["pass"] = (s["finish"] == "stop" and not s["leaks"] and s["format_ok"] and tool_calls(m) == []
                 and type(usage.get("completion_tokens")) is int and usage["completion_tokens"] > 0)
    return s


def run_contract(gw):
    results = {}
    for name in CONTRACT_PROMPTS:
        results[f"contract_{name}"] = []
        for trial in range(1, TRIALS + 1):
            r = check_contract(gw, name); r["trial"] = trial
            results[f"contract_{name}"].append(r)
            print(f"contract_{name} trial={trial} {'PASS' if r['pass'] else 'FAIL'} finish={r.get('finish')} "
                  f"leaks={r.get('leaks')} format_ok={r.get('format_ok')} secs={r.get('secs')}", flush=True)
    return results


def run_tools(gw, sessions_dir):
    checks = {"tool_call_single": check_single, "tool_choice_none": check_choice_none, "tool_choice_named": check_choice_named,
              "parallel_tool_calls": check_parallel, "streaming_tool_calls": check_stream, "structured_output": check_structured,
              "agent_loop": check_loop}
    results = {}
    for name, check in checks.items():
        results[name] = []
        for trial in range(1, TRIALS + 1):
            r = check(gw); r["trial"] = trial
            results[name].append(r)
            print(f"{name} trial={trial} {'PASS' if r['pass'] else 'FAIL'} secs={r.get('secs')}", flush=True)
    results["nexus_replay"] = []
    for point in replay_points(load_sessions(sessions_dir), int(os.environ.get("QUALIFY_REPLAYS", "20"))):
        r = check_replay(gw, point)
        results["nexus_replay"].append(r)
        print(f"nexus_replay {r['session_digest']}@{r['cut']} {'PASS' if r['pass'] else 'FAIL'} calls={r.get('tool_calls')} secs={r.get('secs')}", flush=True)
    return results


def run_longctx(gw, sessions_dir, limits):
    context = limits["context_length"]
    # Room for the alias's full reasoning budget plus the answer, so a miss is the model's and never a clamp's.
    answer_tokens = int((limits.get("reasoning") or {}).get("budget") or 0) + 1024
    # The largest prompt that still leaves that room (1% sizing tolerance and the gateway's margin), in 1K steps.
    largest = int((context - answer_tokens - 64) / 1.01) // 1024 * 1024
    targets = [int(t) for t in os.environ.get("QUALIFY_LONGCTX_TOKENS", f"16384,32768,49152,{largest}").split(",")]
    if max(targets) > largest:
        raise SystemExit(f"{max(targets)} prompt tokens cannot leave {answer_tokens} for reasoning and the answer in {context}")
    filler = filler_text(load_sessions(sessions_dir), max(targets) * 4 + 200_000)
    results = {"needle": [], "over_context": []}
    for target in targets:
        for depth in (0.1, 0.5, 0.9):
            r = check_needle(gw, filler, target, depth, answer_tokens)
            results["needle"].append(r)
            print(f"needle {target}@{depth} {'PASS' if r['pass'] else 'FAIL'} prompt={r['counted_prompt_tokens']} "
                  f"pp={r.get('prompt_tok_per_s')} tg={r.get('decode_tok_per_s')} secs={r.get('secs')}", flush=True)
    # The limit contract: a prompt that cannot fit is refused up front with the counted size, never sent to the worker.
    content, n = needle_prompt(gw, filler, context + 2048, 0.5, "x")
    status, r, hdrs, secs = gw.post("/v1/chat/completions", {"model": gw.model, "messages": [{"role": "user", "content": content}],
                                                             "max_tokens": 1024}, timeout=120)
    err = (r.get("error") or {}) if isinstance(r, dict) else {}
    err = err if isinstance(err, dict) else {}
    details = err.get("details")
    rejected = (status == 400 and secs < 30 and n > context and err.get("code") == "context_length_exceeded"
                and isinstance(details, dict) and details.get("prompt_tokens") == n
                and details.get("context_length") == context)
    results["over_context"].append({"counted_prompt_tokens": n, "http_status": status, "secs": secs, "gateway": hdrs,
                                    "error_type": err.get("type") or err.get("code"), "message": str(err.get("message"))[:300],
                                    "pass": rejected, "details": details})
    print(f"over_context prompt={n} status={status} secs={secs} {'PASS' if results['over_context'][0]['pass'] else 'FAIL'}", flush=True)
    return results


def rate(rows):
    return sum(r["pass"] for r in rows) / len(rows) if rows else 0.0


def capability_evidence(kind, results, evidence_id, date):
    """Verdicts the gateway can serve as VERIFIED. A capability passes only if every trial passed."""
    def verdict(*names):
        return "pass" if names and all(results.get(n) and rate(results[n]) == 1.0 for n in names) else "fail"

    if kind == "contract":
        return {"output_contract_compliance": {"result": verdict(*(f"contract_{name}" for name in CONTRACT_PROMPTS)), "evidence_id": evidence_id, "date": date}}
    if kind != "tools":
        return {}
    return {cap: {"result": verdict(*checks), "evidence_id": evidence_id, "date": date} for cap, checks in {
        "tools": ("tool_call_single", "tool_choice_none", "tool_choice_named", "agent_loop"),
        "parallel_tool_calls": ("parallel_tool_calls",),
        "structured_output": ("structured_output",),
        "streaming": ("streaming_tool_calls",)}.items()}


def _trial_artifact(serving, headers):
    """Require one declared digest and a consistent serving record for each response."""
    digests = {worker.get("artifact_digest") for worker in serving}
    if len(digests) != 1 or not all(digests):
        return None
    fields = {"x-aihost-served-model": "model_id", "x-aihost-worker": "worker_id",
              "x-aihost-artifact-digest": "artifact_digest", "x-aihost-artifact": "artifact_digest",
              "artifact_digest": "artifact_digest"}
    for response in headers:
        bindings = [(fields[key.lower()], value) for key, value in response.items() if key.lower() in fields]
        if not any(all(worker.get(field) == value for field, value in bindings) for worker in serving):
            return None
    return digests.pop()


def main(argv):
    if len(argv) < 5 or argv[0] not in ("tools", "longctx", "contract"):
        raise SystemExit(__doc__)
    kind, label, base, keyfile, model = argv[:5]
    sessions_dir = argv[5] if len(argv) > 5 else SESSIONS_DIR
    key = sys.stdin.read().strip() if keyfile == "-" else Path(keyfile).read_text(encoding="utf-8").strip()
    gw = Gateway(base, key, model)
    # Routing signals (e.g. X-Task-Class, X-AIHost-Worker) to qualify a path a plain request does not take; recorded.
    extra_headers = json.loads(os.environ.get("QUALIFY_HEADERS", "{}"))
    gw.headers.update(extra_headers)
    alias = gw.describe()
    expected = os.environ.get("QUALIFY_EXPECT_BUDGET")
    if expected is not None and (alias.get("reasoning") or {}).get("budget") != int(expected):
        raise SystemExit(f"the gateway reports {alias.get('reasoning')} for {model}, not budget {expected}; refusing to qualify")
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    results = {"tools": lambda: run_tools(gw, sessions_dir), "longctx": lambda: run_longctx(gw, sessions_dir, alias),
               "contract": lambda: run_contract(gw)}[kind]()
    evidence_id = f"qualify-{kind}-{label}-{started[:10]}-{uuid.uuid4().hex}"
    out = {"kind": kind, "label": label, "model": model, "base_url": base, "started": started,
           "finished": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "trials": TRIALS, "max_tokens": MAX_TOKENS,
           "request_headers": extra_headers,
           "alias": {k: alias.get(k) for k in ("context_length", "max_completion_tokens", "limits_version", "reasoning", "serving")},
           "pass_rates": {name: round(rate(rows), 3) for name, rows in results.items()}, "results": results}
    trial_headers = list(gw.trial_headers)
    for rows in results.values():
        for row in rows:
            trial_headers.append(row.get("gateway") or {})
            if "artifact_digest" in row:
                trial_headers.append({"artifact_digest": row["artifact_digest"]})
    digest = _trial_artifact(alias.get("serving") or [], trial_headers)
    if digest:
        out["capability_evidence"] = {digest: capability_evidence(kind, results, evidence_id, started[:10])}
    else:
        out["attribution_error"] = "ambiguous serving artifact or conflicting trial identity"
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"{evidence_id}.json")
    with open(path, "x", encoding="utf-8") as handle:
        json.dump(out, handle, indent=1)
    print("RESULT", label, json.dumps(out["pass_rates"]), "->", path)


if __name__ == "__main__":
    main(sys.argv[1:])
