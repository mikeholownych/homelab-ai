"""Offline capability scoring with scripted responses and stubbed test outcomes."""
import json
from types import SimpleNamespace

import pytest

from evaluations.engx import qualify as q


def call(name, **args):
    return {"id": "id-" + args.get("path", "tool"), "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def reply(*calls, text="", finish=None):
    message = {"tool_calls": list(calls), "content": text}
    choice = {"message": message, "finish_reason": finish or ("tool_calls" if calls else "stop")}
    return 200, {"choices": [choice], "usage": {"completion_tokens": 10}}, {}, 0.1


def gateway(*responses):
    responses = iter(responses)
    return SimpleNamespace(chat=lambda *a, **kw: next(responses))


READ = call("read_file", path="invoice.py")
TEST_READ = call("read_file", path="tests/test_invoice.py")
RUN = call("run_tests")
WRITE = call("write_file", path="invoice.py", content="fixture")


@pytest.mark.parametrize("bad", [
    call("read_file"), call("read_file", path=" "), TEST_READ,
    call("write_file", path="invoice.py"), call("write_file", path="invoice.py", content=42),
    {"function": {"name": "read_file", "arguments": []}}, {"function": None},
])
def test_single_requires_executable_calls_and_requested_path(bad):
    assert q.check_single(gateway(reply(READ)))["pass"]
    calls = [READ, bad] if bad["function"] and bad["function"]["name"] == "write_file" else [bad]
    assert not q.check_single(gateway(reply(*calls)))["pass"]


@pytest.mark.parametrize("calls", [(RUN, RUN), (READ, READ), (READ, RUN), (READ, TEST_READ, RUN)])
def test_parallel_requires_both_files(calls):
    assert q.check_parallel(gateway(reply(TEST_READ, READ)))["pass"]
    assert not q.check_parallel(gateway(reply(*calls)))["pass"]


VALID = "### FILE: clamp.py\n```python\ndef clamp(x, lo, hi):\n    return min(hi, max(lo, x))\n```"


@pytest.mark.parametrize("text", [VALID[:-3], VALID + "\nextra", VALID + "\n" + VALID,
                                  VALID.replace("return min", "return (min"),
                                  VALID.replace("x, lo, hi", "a, b, c"),
                                  VALID.replace("return min(hi, max(lo, x))", "pass")])
def test_complete_python_contract(text):
    assert q.check_contract(gateway(reply(text=VALID)), "file_blocks")["pass"]
    assert not q.check_contract(gateway(reply(text=text)), "file_blocks")["pass"]


def test_bare_json_contract():
    text = '{"sum":100,"even":true}'
    assert q.check_contract(gateway(reply(text=text)), "json_object")["pass"]
    assert not q.check_contract(gateway(reply(text=f"```json\n{text}\n```")), "json_object")["pass"]


@pytest.mark.parametrize("turns,visible,expected", [
    ([reply(WRITE), reply(RUN), reply(text="Fixed.")], True, True),
    ([reply(WRITE), reply(RUN)], True, False),
    ([reply(WRITE), reply(text="Fixed.")], True, False),
    ([reply(RUN), reply(WRITE), reply(text="Fixed.")], True, False),
    ([reply(WRITE), reply(RUN), reply(text="Fixed.")], False, False),
    ([reply(WRITE), reply(RUN), reply(text="Partial", finish="length")], True, False),
    ([reply(WRITE), reply(RUN), reply(text="")], True, False),
])
def test_loop_requires_final_answer_and_visible_tests(monkeypatch, turns, visible, expected):
    monkeypatch.setattr(q, "write_tree", lambda *args: None)
    monkeypatch.setattr(q, "sandbox_pytest", lambda root, suite: (suite == "hidden" or visible, "fixture"))
    assert q.check_loop(gateway(*turns), max_steps=len(turns))["pass"] is expected


@pytest.mark.parametrize("text", [VALID.replace("return min", "def inner(): return min"), {"content": VALID}])
def test_contract_rejects_nested_only_return_and_wrong_content_type(text):
    assert not q.check_contract(gateway(reply(text=text)), "file_blocks")["pass"]


def test_replay_uses_its_own_declared_schema():
    tools = [q.fn("lookup", "fixture", {"key": {}}, [])]
    point = ("fixture", 1, [], tools, ["lookup"])
    result = q.check_replay(gateway(reply(call("lookup", key=2))), point)
    assert result["pass"] and result["same_tool_as_original"]


def test_needle_rejects_unattainable_target():
    gw = SimpleNamespace(prompt_tokens=lambda messages: 10)
    with pytest.raises(SystemExit):
        q.needle_prompt(gw, "short", 1000, 0.5, "fixture")


@pytest.mark.parametrize("extra", ["", " or another answer"])
def test_needle_requires_exact_distinct_words(extra):
    def post(path, body):
        secret = body["messages"][0]["content"].split("passphrase is ")[1].split(".")[0]
        if not extra:
            assert len(set(secret.split("-"))) == 3
        return reply(text=secret + extra)

    gw = SimpleNamespace(model="fixture", prompt_tokens=lambda messages: 1000, post=post)
    assert q.check_needle(gw, "x" * 4000, 1000, 0.5, 128)["pass"] is (not extra)


@pytest.mark.parametrize("count,code,reported,expected", [
    (10240, "context_length_exceeded", 10240, True),
    (10240, "invalid_request", 10240, False),
    (1000, "context_length_exceeded", 1000, False),
    (10240, "context_length_exceeded", 9000, False),
])
def test_over_context_needs_matching_rejection(monkeypatch, count, code, reported, expected):
    monkeypatch.setenv("QUALIFY_LONGCTX_TOKENS", "1024")
    monkeypatch.setattr(q, "load_sessions", lambda _: [])
    monkeypatch.setattr(q, "filler_text", lambda *_: "fixture")
    monkeypatch.setattr(q, "check_needle", lambda *_: {"pass": True, "counted_prompt_tokens": 1024, "secs": 1})
    monkeypatch.setattr(q, "needle_prompt", lambda *_: ("fixture", count))
    error = {"code": code, "message": "context", "details": {"prompt_tokens": reported, "context_length": 8192}}
    gw = SimpleNamespace(model="fixture", post=lambda *a, **kw: (400, {"error": error}, {}, 1))
    assert q.run_longctx(gw, "", {"context_length": 8192})["over_context"][0]["pass"] is expected


@pytest.mark.parametrize("headers,allowed", [
    ({"X-AIHost-Served-Model": "model"}, True),
    ({"x-aihost-served-model": "wrong"}, False),
    ({"X-AIHost-Artifact-Digest": "other"}, False),
    ({"X-AIHost-Worker": "wrong"}, False),
])
def test_artifact_attribution_and_repeat_runs(tmp_path, monkeypatch, headers, allowed):
    monkeypatch.setattr(q, "OUT_DIR", tmp_path)
    monkeypatch.setattr(q, "TRIALS", 1)
    monkeypatch.setattr(q.Gateway, "describe", lambda self: {"serving": [
        {"model_id": "model", "worker_id": "worker", "artifact_digest": "declared"}]})
    monkeypatch.setattr(q.Gateway, "chat", lambda *a, **kw: (*reply(text="ARRIVAL=12:25")[:2], headers, 1))
    monkeypatch.setattr(q, "CONTRACT_PROMPTS", {"plain_line": q.CONTRACT_PROMPTS["plain_line"]})
    monkeypatch.delenv("QUALIFY_EXPECT_BUDGET", raising=False)
    monkeypatch.delenv("QUALIFY_HEADERS", raising=False)
    key = tmp_path / "fixture"
    key.write_text("fixture")
    args = ["contract", "same", "http://example.invalid", str(key), "alias"]
    q.main(args)
    first, = tmp_path.glob("*.json")
    if not allowed:
        doc = json.loads(first.read_text())
        assert "capability_evidence" not in doc
        assert doc["attribution_error"]
        return
    q.main(args)
    paths = list(tmp_path.glob("*.json"))
    assert len(paths) == 2
    original = paths[0].read_bytes()
    monkeypatch.setattr(q.uuid, "uuid4", lambda: SimpleNamespace(hex=paths[0].stem.split("-")[-1]))
    with pytest.raises(FileExistsError):
        q.main(["contract", "same", "http://example.invalid", str(key), "alias"])
    assert paths[0].read_bytes() == original
    for path in paths:
        doc = json.loads(path.read_text())
        verdict = doc.get("capability_evidence", {}).get("declared", {}).get("output_contract_compliance", {})
        assert verdict["result"] == "pass"
        assert verdict["evidence_id"] == path.stem


def test_artifact_requires_consistent_worker_model_pairs_across_turns():
    serving = [{"worker_id": "w1", "model_id": "m1", "artifact_digest": "same"},
               {"worker_id": "w2", "model_id": "m2", "artifact_digest": "same"}]
    headers = [{"X-AIHost-Worker": "w1", "X-AIHost-Served-Model": "m1"}]
    assert q._trial_artifact(serving, headers) == "same"
    headers.append({"X-AIHost-Worker": "w2", "X-AIHost-Served-Model": "m1"})
    assert q._trial_artifact(serving, headers) is None


def test_contract_never_passes_an_empty_selection():
    evidence = q.capability_evidence("contract", {}, "fixture", "2026-12-15")
    assert evidence["output_contract_compliance"]["result"] == "fail"


@pytest.mark.parametrize("change", [{"id": None}, {"id": " "}, {"id": 1}, {"type": None}])
def test_tool_identity_required(change):
    bad = dict(READ, **change)
    assert not q.check_single(gateway(reply(bad)))["pass"]
    stream = SimpleNamespace(stream=lambda *a, **kw: (200, {"tool_calls": [bad]}, "tool_calls", 1, 0.1))
    assert not q.check_stream(stream)["pass"]


def test_implicit_function_type_is_not_executable():
    bad = dict(READ)
    del bad["type"]
    assert not q.check_single(gateway(reply(bad)))["pass"]


def test_parallel_calls_require_distinct_ids():
    assert not q.check_parallel(gateway(reply(READ, dict(TEST_READ, id=READ["id"]))))["pass"]


@pytest.mark.parametrize("reason", ["length", "content_filter"])
def test_incomplete_calls_do_not_qualify(reason):
    assert not q.check_single(gateway(reply(READ, finish=reason)))["pass"]
    assert not q.check_choice_named(gateway(reply(RUN, finish=reason)))["pass"]


def test_loop_rejects_duplicate_ids_before_edit(monkeypatch):
    writes = []
    monkeypatch.setattr(q, "write_tree", lambda root, files: writes.append(files))
    monkeypatch.setattr(q, "sandbox_pytest", lambda *args: (True, "fixture"))
    turns = [reply(WRITE, dict(RUN, id=WRITE["id"])), reply(text="Fixed.")]
    result = q.check_loop(gateway(*turns), max_steps=2)
    assert not result["pass"]
    assert {"invoice.py": "fixture"} not in writes


@pytest.mark.parametrize("kind,expected", [("function", True), ("other", False), (None, False)])
def test_stream_uses_provider_call_type(monkeypatch, kind, expected):
    from io import BytesIO

    initial = {"index": 0, "id": "read", "function": {"name": "read_file"}}
    if kind:
        initial["type"] = kind
    rest = {"index": 0, "function": {"arguments": READ["function"]["arguments"]}}
    events = [{"choices": [{"delta": {"tool_calls": [part]}, "finish_reason": finish}]}
              for part, finish in [(initial, None), (rest, "tool_calls")]]
    response = BytesIO(b"".join(b"data: " + json.dumps(event).encode() + b"\n" for event in events))
    response.headers = {}
    monkeypatch.setattr(q.urllib.request, "urlopen", lambda *a, **kw: response)
    assert q.check_stream(q.Gateway("https://example.invalid", "fixture", "alias"))["pass"] is expected


@pytest.mark.parametrize("bad", [1, False, {}, "invalid"])
def test_malformed_call_container_fails_closed(bad):
    response = reply(text="ARRIVAL=12:25")
    response[1]["choices"][0]["message"]["tool_calls"] = bad
    assert not q.check_contract(gateway(response), "plain_line")["pass"]
    assert not q.check_single(gateway(response))["pass"]


def test_conflicting_json_keys_cannot_qualify():
    text = '{"sum":99,"sum":100,"even":true}'
    assert not q.check_contract(gateway(reply(text=text)), "json_object")["pass"]


@pytest.mark.parametrize("calls,expected", [(None, True), ([], True), (False, False), ([READ], False)])
def test_structured_output_requires_no_tool_calls(calls, expected):
    response = reply(text='{"severity":"high","files":[],"summary":"wrong total"}')
    response[1]["choices"][0]["message"]["tool_calls"] = calls
    assert q.check_structured(gateway(response))["pass"] is expected


@pytest.mark.parametrize("raw", [
    '{"path":"other.py","path":"invoice.py"}',
    '{"path":"invoice.py","meta":{"n":1,"n":2}}',
    '{"path":"invoice.py","meta":NaN}',
    '{"path":"invoice.py","meta":Infinity}',
    '{"path":"invoice.py","meta":-Infinity}',
    '{"path":"invoice.py","meta":[1e999]}',
    '{"path":"invoice.py","meta":-1e999}',
])
def test_ambiguous_arguments_reject_entire_turn(raw, monkeypatch):
    bad = call("read_file", path="invoice.py")
    bad["id"] = "second"
    bad["function"]["arguments"] = raw
    writes = []
    monkeypatch.setattr(q, "write_tree", lambda root, files: writes.append(files))
    monkeypatch.setattr(q, "sandbox_pytest", lambda *args: (True, "fixture"))
    result = q.check_loop(gateway(reply(WRITE, bad), reply(text="Fixed.")), max_steps=2)
    assert {"invoice.py": "fixture"} not in writes
    assert not result["pass"]
    assert not q.check_single(gateway(reply(bad)))["pass"]
    assert not q.check_parallel(gateway(reply(TEST_READ, bad)))["pass"]


def test_finite_argument_exponent():
    assert q._json_or_none('{"meta":[1e100]}') == {"meta": [1e100]}
