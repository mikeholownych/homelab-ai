"""Offline dual and best-of-N acceptance contracts."""
import io
import json
import sys
from types import SimpleNamespace

import pytest

from evaluations.nexus_e2e.drivers import best_of_n as bon, dual
from evaluations.engx import engx


TASK = dict(id="example", instruction="example", visible=False, discipline="python")
BODY = "# TODO " + "x" * 12500 + "\nasync def Fetch(): return 1\n"


def response(text, finish="stop"):
    return dict(choices=[dict(message=dict(content=text), finish_reason=finish)])


def test_exact_submission(tmp_path, monkeypatch):
    monkeypatch.setattr(engx, "fresh_repo", lambda task: tmp_path / "scratch")
    monkeypatch.setattr(engx, "render_repo", lambda task: "")
    monkeypatch.setattr(engx, "attempt_metrics", lambda *a: {})
    data = response(f"### FILE: app.py\n```python\n{BODY}```")
    monkeypatch.setattr(engx.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(data).encode()))
    checked = []
    prompts = []

    def validate(task, root, files):
        checked.append(files)
        return True, "pass", ""

    monkeypatch.setattr(engx, "validate", validate)
    monkeypatch.setattr(dual, "chat_completion", lambda *a: prompts.append(a[3]) or response("[]"))
    rec = dual.run_dual_task(TASK, "http://offline", {}, "i", "r", 3, 100, engx)
    assert rec["accepted"] and checked == [rec["files"]] * 2
    assert BODY.strip() in prompts[0][-1]["content"]


def evaluate(monkeypatch, reply, ok=True):
    fake = SimpleNamespace(
        run_task=lambda *a, **kw: dict(success=True, attempts=3, history=[{}]*3,
                                      validated_files={"app.py": BODY}),
        allowed=engx.allowed, parse_files=lambda text: {"app.py": BODY},
        validate=lambda *a: (ok, "test", ""),
    )

    def review(*args):
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(dual, "chat_completion", review)
    return dual.run_dual_task(TASK, "", {}, "i", "r", 3, 100, fake)


@pytest.mark.parametrize("reply", [TimeoutError(), response("[]", "length"), response("[{}]"),
                                   response('{"bad":[]}'), response("bad")])
def test_incomplete_review(monkeypatch, reply):
    rec = evaluate(monkeypatch, reply)
    assert not rec["accepted"] and rec["review"]["clean"] is None
    assert not rec["review"]["ran"] and rec["calls"][-1]["error"]


def test_recheck(monkeypatch):
    rec = evaluate(monkeypatch, response('[{"file":"app.py","claim":"TODO"}]'), False)
    assert not rec["oracle"]["pass"] and not rec["accepted"]
    assert rec["review"]["findings"][0]["status"] == "supported"


@pytest.mark.parametrize("claim,supported", [("Missing function Fetch", False),
                                              ("Missing function Get", True),
                                              ("Missing important behavior", False)])
def test_symbols(claim, supported):
    finding = dict(file="app.py", claim=claim, severity="high")
    graded, _, _ = dual.investigate_findings(TASK, {"app.py": BODY}, [finding],
                                             SimpleNamespace(validate=lambda *a: (True, "", "")))
    assert (graded[0]["status"] == "supported") == supported


@pytest.mark.parametrize("driver,changed", [(dual, "lead"), (dual, "deep"), (bon, "lead"), (dual, None)])
def test_serving(monkeypatch, tmp_path, driver, changed):
    for key in ("ENGX_CORPUS", "ENGX_MAX_TOKENS", "ENGX_TEMPERATURE", "ENGX_PYTHON"):
        monkeypatch.setenv(key, "offline")
    fake = SimpleNamespace(TASKS=[TASK], CORPORA={"hard": [TASK]}, corpus_digest=lambda tasks: "digest", MAX_TOKENS=100)
    monkeypatch.setitem(sys.modules, "engx", fake)
    seen = set()

    def snapshot(base, headers, alias):
        drift = alias in seen and changed and alias == driver.PIN_ALIASES[changed]
        seen.add(alias)
        return dict(alias=alias, worker_id="changed" if drift else alias, artifact_digest=alias)

    monkeypatch.setattr(driver, "serving_snapshot", snapshot)
    monkeypatch.setattr(driver, "load_token", lambda path: "offline")
    monkeypatch.setattr(driver, "check_lead_rocm_same_artifact", lambda *a: None)
    (tmp_path / "fleet_identity.json").write_text("{}")
    if driver is dual:
        rec = evaluate(monkeypatch, response("[]"))
        monkeypatch.setattr(driver, "run_dual_task", lambda *a: rec)
    else:
        rec = dict(id="example", accepted=True, selection_reason="ok", attempts=1, wall_secs=1,
                   tokens=1, n_run=1, n_requested=1, samples=[], oracle_coverage=True, selected_sample=1)
        monkeypatch.setattr(driver, "run_bon_task", lambda *a: rec)
    driver.run(SimpleNamespace(max_tokens=100, pairing="lead-deep", pin="lead", token_file="",
                               base="", allow_digest_divergence=False, only="", max_attempts=3,
                               stamp="test", out=tmp_path, reps=1, n=1, temperature=0))
    packet = json.loads(next((tmp_path / "packets").glob("*/*.json")).read_text())
    assert packet["serving"]["identity_stable"] == packet["accepted"] == (changed is None)
    summary = json.loads(next(tmp_path.glob("*.summary.json")).read_text())
    assert summary["accepted_rate"] == (100 if changed is None else 0)
    if driver is dual:
        assert packet["metrics"]["worker_calls"] == 4
        assert summary["mean_worker_calls"] == 4


@pytest.mark.parametrize("field", ["alias", "worker_id", "artifact_digest"])
@pytest.mark.parametrize("invalid", ["  ", True, ["worker"]])
def test_invalid_serving_identity_cannot_establish_continuity(field, invalid):
    snapshot = {"alias": "alias", "worker_id": "worker", "artifact_digest": "digest"}
    snapshot[field] = invalid
    assert not dual.stable_serving(snapshot, snapshot.copy())


@pytest.mark.parametrize("problem", ["error", "multiple", "pending_tool", "refusal", "function_call", "role", "tool_calls"])
def test_contradictory_clean_review_is_incomplete(monkeypatch, problem):
    reply = response("[]")
    if problem == "error":
        reply["error"] = {"message": "review failed"}
    elif problem == "multiple":
        reply["choices"].append(response("bad")["choices"][0])
    else:
        message = reply["choices"][0]["message"]
        if problem == "pending_tool":
            message["tool_calls"] = [{"id": "pending"}]
        else:
            message[problem] = {"refusal": "declined", "function_call": {"name": "pending"},
                                "role": "user", "tool_calls": {}}[problem]
    rec = evaluate(monkeypatch, reply)
    assert not rec["accepted"]
    assert not rec["review"]["ran"] and rec["review"]["clean"] is None


@pytest.mark.parametrize("change", [{"worker_id": "other"}, {"artifact_digest": "other"},
                                     {"engine_version": "next"}, {"alias": "other"}, {}])
def test_solo_packet_separates_oracle_from_identity(change):
    from evaluations.nexus_e2e.drivers import solo

    before = dict(alias="example", worker_id="w", artifact_digest="d", engine_version="v")
    packet = solo._packet("solo", "run", dict(id="example", success=True), {}, before, before | change)
    assert packet["oracle"]["pass"] is True
    assert packet["serving"]["identity_stable"] is (not change)
    assert packet["accepted"] is (not change)


@pytest.mark.parametrize("stage", ["initial", "trial", "final", "stable"])
def test_solo_summary_requires_continuous_identity(tmp_path, monkeypatch, stage):
    from evaluations.nexus_e2e.drivers import solo

    for key in ("ENGX_CORPUS", "ENGX_MAX_TOKENS", "ENGX_PYTHON"):
        monkeypatch.setenv(key, "offline")
    dispatched = []

    def run_task(*args):
        dispatched.append(True)
        return dict(id="example", success=True, wall_secs=1, attempts=1, tokens=2)

    monkeypatch.setitem(sys.modules, "engx", SimpleNamespace(
        CORPORA={"hard": [TASK]}, corpus_digest=lambda tasks: "digest", run_task=run_task))
    monkeypatch.setattr(solo, "_load_token", lambda path: "offline")
    snapshots = iter(["initial", "trial", "final"])

    def snapshot(base, headers, alias, ca=None):
        current = next(snapshots)
        worker = "w" if current != stage else (" " if stage == "initial" else "other")
        return dict(alias=alias, worker_id=worker, artifact_digest="unchanged")

    monkeypatch.setattr(solo, "_serving_snapshot", snapshot)
    monkeypatch.setattr(sys, "argv", ["solo", "--pin", "lead", "--token-file", "-", "--skip-fleet-check",
                                      "--out", str(tmp_path), "--reps", "1"])
    path = tmp_path / "solo-lead.summary.json"
    if stage == "stable":
        assert solo.main() == 0
        assert json.loads(path.read_text())["accepted_rate"] == 100
    else:
        with pytest.raises(SystemExit, match="serving identity"):
            solo.main()
        assert not path.exists()
    assert len(dispatched) == (0 if stage == "initial" else 1)


@pytest.mark.parametrize("driver,arm", [(dual, "dual-lead-deep"), (bon, "bon3-lead")])
@pytest.mark.parametrize("existing", [".json", ".partial.json", ".summary.json", "packets"])
def test_archive_collision_stops_before_dispatch(tmp_path, monkeypatch, driver, arm, existing):
    for key in ("ENGX_CORPUS", "ENGX_MAX_TOKENS", "ENGX_TEMPERATURE", "ENGX_PYTHON"):
        monkeypatch.setenv(key, "offline")
    fake = SimpleNamespace(TASKS=[TASK], CORPORA={"hard": [TASK]}, corpus_digest=lambda tasks: "digest",
                           MAX_TOKENS=100)
    monkeypatch.setitem(sys.modules, "engx", fake)
    monkeypatch.setattr(driver, "load_token", lambda path: "offline")
    monkeypatch.setattr(driver, "check_lead_rocm_same_artifact", lambda *args: None)
    monkeypatch.setattr(driver, "serving_snapshot", lambda base, headers, alias: dict(
        alias=alias, worker_id=alias, artifact_digest=alias))
    (tmp_path / "fleet_identity.json").write_text("{}")
    if existing == "packets":
        prior = tmp_path / "packets" / arm / "example-rep1.json"
        prior.parent.mkdir(parents=True)
    else:
        prior = tmp_path / (arm + existing)
    prior.write_bytes(b"prior evidence")
    task = "run_dual_task" if driver is dual else "run_bon_task"
    monkeypatch.setattr(driver, task, lambda *a, **kw: pytest.fail("dispatched despite prior evidence"))
    with pytest.raises(SystemExit, match="already exists"):
        driver.run(SimpleNamespace(max_tokens=100, pairing="lead-deep", pin="lead", token_file="",
                                   base="", allow_digest_divergence=False, only="", max_attempts=3,
                                   stamp="same", out=tmp_path, reps=1, n=3, temperature=0))
    assert prior.read_bytes() == b"prior evidence"
    if existing != "packets":
        assert not (tmp_path / "packets" / arm).exists()


def test_simultaneous_archive_claims_are_exclusive_per_arm(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    start = Barrier(2)

    def claim():
        start.wait(timeout=5)
        try:
            return dual.reserve_packets(tmp_path, "dual-lead-deep")
        except SystemExit as exc:
            assert "already exists" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(claim) for _ in range(2)]
        results = [future.result() for future in futures]
    assert results.count(None) == 1
    assert tmp_path / "packets" / "dual-lead-deep" in results
    assert bon.reserve_packets(tmp_path, "bon3-lead").is_dir()


def test_duplicate_review_claim_cannot_hide_finding(monkeypatch):
    reply = response('[{"file":"app.py","claim":"TODO","claim":"unrelated"}]')
    rec = evaluate(monkeypatch, reply)
    assert not rec["accepted"]
    assert not rec["review"]["ran"] and rec["review"]["clean"] is None


@pytest.mark.parametrize("claim,missing", [
    ("Missing function named Fetch", None),
    ("Missing function named `Get`", "Get"),
    ("Missing class Fetch", "Fetch"),
    ("Function Client is missing", "Client"),
    ("Class Client is missing", None),
])
def test_declaration_kind_and_name(claim, missing):
    assert dual.missing_declaration(claim, BODY + "class Client: pass\n") == missing
