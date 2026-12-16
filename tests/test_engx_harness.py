"""Synthetic ENGX harness checks without worker or sandbox execution."""
import io
import json
import subprocess
from types import SimpleNamespace

import pytest

from evaluations.engx import engx


TASK = dict(id="example", discipline="python", instruction="example", files={}, visible={}, hidden={})


@pytest.mark.parametrize("code,output,expected", [
    (124, "1 failed", False), (1, "bwrap: unavailable", False), (2, "1 error", False),
    (1, "1 failed, 1 error in 0.01s", False), (1, "1 failed to start", False),
    (1, "1 failed, 2 skipped in 0.12s", True),
    (1, "1 failed, 4 passed in 0.01s", True), (0, "5 passed", False),
])
def test_mutation_requires_test_failure(monkeypatch, code, output, expected):
    task = dict(TASK, mutation=True, deliverable="tests/test_example.py", mutants=dict.fromkeys("abcde", ""))
    results = iter([(0, "5 passed")] + [(code, output)] * 5)

    def run(*args, **kwargs):
        rc, out = next(results)
        return subprocess.CompletedProcess([], rc, out, "")

    monkeypatch.setattr(engx.subprocess, "run", run)
    assert engx.validate_mutation(task, {task["deliverable"]: "# example"})[0] is expected


@pytest.mark.parametrize("change", [dict(mutants={"a": "v2"}), dict(deliverable="other.py"), dict(mutation=False)])
def test_engx_digest_binds_mutation_configuration(change):
    task = dict(TASK, mutation=True, mutants={"a": "v1"}, deliverable="example.py")
    assert engx.corpus_digest([task]) != engx.corpus_digest([{**task, **change}])


@pytest.mark.parametrize("reply", [TimeoutError(), {"choices": []}, {"choices": [{}]}])
def test_failed_attempt(monkeypatch, reply):
    def request(*a, **kw):
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(engx.urllib.request, "urlopen", request)
    monkeypatch.setattr(engx, "time", SimpleNamespace(monotonic=iter(range(10)).__next__))
    rec = engx.run_task(TASK, "http://offline", {}, "example", 1)
    assert rec["attempts"] == 1 and not rec["success"]
    assert rec["model_secs"] == rec["history"][0]["wall_secs"] == 1
    assert rec["history"][0]["error"]


def configure(monkeypatch, tmp_path):
    monkeypatch.setattr(engx, "TASKS", [TASK])
    monkeypatch.setattr(engx, "OUT_DIR", str(tmp_path))
    monkeypatch.setattr(engx.sys, "stdin", io.StringIO(""))
    monkeypatch.setenv("ENGX_REPS", "1")


def test_empty_selection(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path)
    monkeypatch.setattr(engx.sys, "stdin", SimpleNamespace(read=lambda: pytest.fail("unexpected credential read")))
    with pytest.raises(SystemExit, match="no tasks"):
        engx.run("example", "", "-", "", only=["absent"])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("partial", [True, False])
def test_interrupted_archive(monkeypatch, tmp_path, partial):
    configure(monkeypatch, tmp_path)
    monkeypatch.setattr(engx, "run_task", lambda *a: dict(id="example", success=False, attempts=1,
                                                          wall_secs=1, tokens=0))
    path = tmp_path / f"eng-{engx.CORPUS}-example{'.partial' if partial else ''}.json"
    path.write_text("{}")
    dump = json.dump

    def interrupt(data, stream):
        if ("summary" not in data) == partial:
            stream.write("{")
            raise KeyboardInterrupt
        dump(data, stream)

    monkeypatch.setattr(json, "dump", interrupt)
    with pytest.raises(KeyboardInterrupt):
        engx.run("example", "", "-", "")
    assert path.read_text() == "{}"
    assert all(p.name.startswith("eng-") for p in tmp_path.iterdir())


@pytest.mark.parametrize("bad", [
    {"choices": []},
    {"choices": [{"message": {}}], "timings": {"prompt_ms": 1, "predicted_ms": "bad", "predicted_n": 1}},
    {"choices": [{"message": {"content": []}}]},
    *[{"choices": [{"message": {"content": "no edits"}}], "timings": timings}
      for timings in ({"prompt_ms": -1}, {"predicted_ms": float("nan")}, {"prompt_ms": float("inf")},
                      {"predicted_n": 1.5}, {"predicted_n": -1},
                      {"prompt_ms": 1, "predicted_ms": 10**400, "predicted_n": 1},
                      {"prompt_ms": 1e308, "predicted_ms": 1e308, "predicted_n": 1})],
    *[{"choices": [{"message": {"content": "no edits"}}], "usage": usage}
      for usage in (["bad"], {"prompt_tokens": "1"}, {"completion_tokens": True}, {"prompt_tokens": -1})],
])
def test_malformed_reply_preserves_next_trial(monkeypatch, tmp_path, bad):
    configure(monkeypatch, tmp_path)
    monkeypatch.setenv("ENGX_REPS", "2")
    replies = iter([bad, {"choices": [{"message": {"content": "no edits"}}]}])
    monkeypatch.setattr(engx.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(next(replies)).encode()))
    monkeypatch.setattr(engx, "count_tokens", lambda *a: 0)
    engx.run("example", "http://offline", "-", "example", max_attempts=1)
    archive = json.loads((tmp_path / f"eng-{engx.CORPUS}-example.json").read_text())
    partial = json.loads((tmp_path / f"eng-{engx.CORPUS}-example.partial.json").read_text())
    assert archive["results"] == partial["results"]
    first, second = archive["results"]
    assert first["tokens"] == 0
    assert first["history"][0]["termination"] == "error"
    assert second["rep"] == 2 and second["history"][0]["stage"] == "format"


@pytest.mark.parametrize("timings,expected", [
    ({}, None), ({"prompt_ms": 0, "predicted_ms": 0, "predicted_n": 0}, 0),
    ({"prompt_ms": 2, "predicted_ms": 9, "predicted_n": 2}, 6.5),
])
def test_valid_trial_timings(timings, expected):
    reply = {"choices": [{}], "timings": timings}
    assert engx.attempt_metrics(reply, "", {}, "", "", "", {})["ttft_ms_est"] == expected
