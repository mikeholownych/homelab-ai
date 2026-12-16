import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "research" / "capability-mix"


def test_capability_mix_tree_exists():
    assert (RES / "README.md").is_file()
    assert (RES / "orchestration-probe.md").is_file()
    assert (RES / "prompts" / "orch_tools.json").is_file()
    assert (RES / "prompts" / "orch_route.json").is_file()


def test_readme_names_tracks_and_bars():
    text = (RES / "README.md").read_text()
    for needle in ("Track L", "Track R", "coding.routine", "R-text", "R-ocr", "R-img"):
        assert needle in text


def test_orch_prompts_are_objects_with_id():
    for name in ("orch_tools.json", "orch_route.json"):
        data = json.loads((RES / "prompts" / name).read_text())
        assert "id" in data and "messages" in data


def test_orchestration_probe_module_help():
    script = ROOT / "evaluations" / "capability_mix" / "orchestration_probe.py"
    assert script.is_file()
    proc = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True)
    assert proc.returncode == 0
    assert "orchestration" in (proc.stdout + proc.stderr).lower() or "--base" in proc.stdout


def _orchestration_probe_module():
    path = ROOT / "evaluations" / "capability_mix" / "orchestration_probe.py"
    spec = importlib.util.spec_from_file_location("orchestration_probe", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_orchestration_probe_rejects_non_https_base():
    probe = _orchestration_probe_module()
    try:
        probe._require_https_base("http://gateway.example")
        raise AssertionError("expected ValueError")
    except ValueError as exc:
        assert "TLS" in str(exc)


@pytest.mark.parametrize("kind", ["PASS", "SIMULATED_PASS", "benchmark_validity"])
@pytest.mark.parametrize("override", [
    pytest.param({"interrupted": True}, id="interrupted"),
    pytest.param({"reasons": [{"code": "WORKLOAD_MISMATCH", "detail": "wrong"}]}, id="failure"),
])
def test_contradictory_benchmark_rejected(kind, override):
    from scripts.validate_contract import SEMANTIC_VALIDATORS as validators

    validity = {"state": "VALID", "interrupted": False, "reasons": [], **override}
    if kind == "benchmark_validity":
        assert validators[kind](dict(validity, benchmark_run_id="fixture", schema_version="1.0.0"))
    else:
        assert validators["benchmark"]({"status": kind, "simulated": True, "validity": validity,
                                        "failure_criteria": []})


def test_consistent_benchmark_accepted():
    from scripts.validate_contract import SEMANTIC_VALIDATORS as validators

    card = {"simulated": True, "failure_criteria": []}
    card.update(status="INCOMPLETE", validity={"state": "INCOMPLETE", "interrupted": True, "reasons": []})
    assert not validators["benchmark"](card)
    card.update(status="PASS", validity={"state": "VALID", "interrupted": False, "reasons": []})
    assert not validators["benchmark"](card)


def _reply(**message):
    return {"choices": [{"message": message}]}


def _calculator(arguments):
    return _reply(tool_calls=[{"id": "c", "type": "function",
                               "function": {"name": "calculator", "arguments": arguments}}])


def test_calculator_call_requires_requested_expression():
    probe = _orchestration_probe_module()
    scenario = json.loads((RES / "prompts/orch_tools.json").read_text())
    for args in (None, "{bad", "{}", "[]", '{"expression":123}', '{"expression":"19*19"}'):
        assert probe.score_tools(scenario, _calculator(args), _reply(content="323"))[0] == 0


def test_calculator_integer_answer():
    probe = _orchestration_probe_module()
    scenario = json.loads((RES / "prompts/orch_tools.json").read_text())
    first = _calculator('{"expression":"17 * 19"}')
    for answer in ("1323", "3230", "-323", "323.1", "323 or 324"):
        assert probe.score_tools(scenario, first, _reply(content=answer))[0] == 1
    assert probe.score_tools(scenario, first, _reply(content=" 323\n")) == (2, "pass")


def test_route_requires_explicit_stopping_rule():
    probe = _orchestration_probe_module()
    for stop in ("  ", True, ["done"], "finished"):
        reply = _reply(content=json.dumps({"hop": "lead", "stop_when": stop}))
        assert probe.score_route({"expect_hop": "lead"}, reply)[0] == (2 if stop == "finished" else 1)


@pytest.mark.parametrize("mode,budget,before", [("on", 4096, True), ("off", 2048, False), ("on", 1024, False)])
def test_cais_rejects_reasoning_drift_before_bundle(tmp_path, monkeypatch, mode, budget, before):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from evaluations.cais import run_qualification as runner

    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"model_id": "m", "artifact_digest": "sha256:" + "a" * 64,
                                   "reasoning_budget": 4096, "reasoning": {"mode": "on", "budget": 2048}}))
    token = tmp_path / "fixture"
    token.write_text("fixture")
    args = SimpleNamespace(profile=profile, token_file=token, base="unused", model="alias",
                           max_tokens=128, corpus="unused", reps=1, out=tmp_path / "out",
                           capability="coding.routine", capability_version="1", max_attempts=1)
    monkeypatch.setattr(runner, "_engx", lambda *_: SimpleNamespace(TASKS=[], validate=Mock()))
    serving = [{"model_id": "m", "artifact_digest": "sha256:" + "a" * 64}]
    good = {"serving": serving, "reasoning": {"mode": "on", "budget": 2048}}
    bad = {"serving": serving, "reasoning": {"mode": mode, "budget": budget}}
    monkeypatch.setattr(runner, "suite_identity", Mock(side_effect=AssertionError("bundle construction started")))
    observe = Mock(side_effect=[bad, bad] if before else [good, bad])
    monkeypatch.setattr(runner, "serving_entry", observe)
    with pytest.raises(SystemExit, match="reasoning"):
        runner.run(args)
    assert observe.call_count == (1 if before else 2)
    assert not args.out.exists()


@pytest.mark.parametrize("arguments", ['{"expression":"1 7*19"}', '{"expression":"19*19","expression":"17*19"}'])
def test_invalid_expression_never_receives_fixture_result(tmp_path, monkeypatch, arguments):
    from unittest.mock import Mock
    probe = _orchestration_probe_module()
    token = tmp_path / "fixture"
    token.write_text("fixture")
    monkeypatch.setattr(sys, "argv", ["probe", "--base", "https://unused", "--ca", "unused",
                                    "--model", "alias", "--prompts-dir", str(RES / "prompts"),
                                    "--token-file", str(token), "--out", str(tmp_path)])
    post = Mock(side_effect=[_calculator(arguments), _reply(content="{}")])
    monkeypatch.setattr(probe, "_post", post)
    assert probe.main() == 1
    assert post.call_count == 2
    assert all(message["role"] != "tool" for message in post.call_args.args[3]["messages"])


def test_cais_malformed_reasoning_never_reaches_gateway(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from evaluations.cais import run_qualification as runner

    profile = tmp_path / "profile.json"
    args = SimpleNamespace(profile=profile, max_tokens=128, corpus="unused",
                           token_file=tmp_path / "absent", base="unused", model="alias")
    observe = Mock()
    monkeypatch.setattr(runner, "serving_entry", observe)
    monkeypatch.setattr(runner, "_engx", Mock())
    profiles = [{"reasoning": policy} for policy in (False, 0, "", [], None, ["on"], {"mode": "unknown"}, {"mode": None})]
    for value in (True, -1, 1.5, "128"):
        profiles.extend([{"reasoning_budget": value}, {"reasoning": {"budget": value}}])
    for spec in profiles:
        profile.write_text(json.dumps(spec))
        with pytest.raises(SystemExit, match="reasoning"):
            runner.run(args)
    observe.assert_not_called()


@pytest.mark.parametrize("kind", ["multiple", "error", "refusal", "length", "tool_calls", "role"])
def test_ambiguous_final_answer(kind):
    probe = _orchestration_probe_module()
    scenario = json.loads((RES / "prompts/orch_tools.json").read_text())
    first = _calculator('{"expression":"17*19"}')
    final = _reply(content="323")
    choice = final["choices"][0]
    if kind == "multiple":
        final["choices"].append({"message": {"content": "324"}})
    elif kind == "error":
        final["error"] = {"message": "failed"}
    elif kind == "length":
        choice["finish_reason"] = "length"
    else:
        choice["message"][kind] = {"role": "user", "refusal": "no", "tool_calls": [{}]}[kind]
    assert probe.score_tools(scenario, first, final)[0] == 1


def test_duplicate_stop_rule():
    probe = _orchestration_probe_module()
    reply = _reply(content='{"hop":"lead","stop_when":"","stop_when":"done"}')
    assert probe.score_route({"expect_hop": "lead"}, reply)[0] == 0
