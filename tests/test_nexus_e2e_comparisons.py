"""Offline comparison and archive tests without model calls."""
import json
import sys
from types import SimpleNamespace

import pytest

from evaluations.nexus_e2e.drivers import solo
from evaluations.nexus_e2e.scripts import compare_bon_vs_solo as bon
from evaluations.nexus_e2e.scripts import compare_dual_vs_solo as dual


def summary(root, name, rate, **fields):
    path = root / f"{name}.summary.json"
    path.write_text(json.dumps(dict(arm=name, accepted_rate=rate, **fields)))
    return path


@pytest.mark.parametrize("rate,expected", [(87, "BoN leads"), (72, "Tie"), (56, "Sequential repair leads")])
@pytest.mark.parametrize("metric", ["verdict", "gap", "tokens"])
def test_measured_verdict(tmp_path, monkeypatch, rate, expected, metric):
    summary(tmp_path, "solo-lead-1", 61, corpus={"max_attempts": 1})
    summary(tmp_path, "bon3-lead", rate, n=3, mean_tokens_per_task=2500)
    repair = summary(tmp_path, "solo-lead", 72, corpus={"max_attempts": 3}, mean_tokens_per_task=800)
    monkeypatch.setattr(sys, "argv", ["compare", "--evidence-dir", str(tmp_path),
                                    "--solo-arm", "solo-lead-1", "--repair-summary", str(repair)])
    assert bon.main() == 0
    report = (tmp_path / "bon_vs_solo.md").read_text()
    if metric == "verdict":
        assert expected in report
    elif metric == "gap":
        assert f"BoN minus single-attempt solo = {rate - 61:+.1f} percentage points." in report
        assert "H03-json-patch" not in report
    else:
        assert "+1700 mean tokens per task" in report
        assert "nearly identical" not in report


def test_comparison_rejects_repair_as_single_attempt(tmp_path, monkeypatch):
    summary(tmp_path, "solo-lead", 50, corpus={"max_attempts": 3})
    summary(tmp_path, "bon3-lead", 50, n=3)
    monkeypatch.setattr(sys, "argv", ["compare", "--evidence-dir", str(tmp_path), "--solo-arm", "solo-lead"])
    with pytest.raises(SystemExit, match="max_attempts"):
        bon.main()


def test_zero_escape_verdict_is_per_arm(tmp_path, monkeypatch):
    for pin in solo.ARM.values():
        summary(tmp_path, pin, 80)
    summary(tmp_path, "dual-deep-lead", 80, escape_rate=5)
    summary(tmp_path, "dual-lead-deep", 80, escape_rate=0)
    monkeypatch.setattr(sys, "argv", ["compare", "--evidence-dir", str(tmp_path)])
    assert dual.main() == 0
    verdict = (tmp_path / "dual_vs_solo.md").read_text().split("**Verdict")[-1]
    assert "zero escapes" in verdict and "dual-lead-deep" in verdict
    assert "dual-deep-lead" not in verdict


def test_same_stamp_preserves_both_baselines(tmp_path, monkeypatch):
    fake = SimpleNamespace(CORPORA={"hard": [{"id": "fixture"}]}, corpus_digest=lambda _: "digest",
                           run_task=lambda *a: dict(id="fixture", success=True, attempts=1, wall_secs=1, tokens=10))
    monkeypatch.setitem(sys.modules, "engx", fake)
    monkeypatch.setattr(solo, "_load_token", lambda _: "fixture")
    monkeypatch.setattr(solo, "_serving_snapshot", lambda *a, **kw: dict(alias="fixture", artifact_digest="a", worker_id="w"))
    for name in ("ENGX_CORPUS", "ENGX_MAX_TOKENS", "ENGX_PYTHON"):
        monkeypatch.setenv(name, "fixture")

    def run(attempts):
        monkeypatch.setattr(sys, "argv", ["solo", "--pin", "lead", "--token-file", "-", "--skip-fleet-check",
                                         "--out", str(tmp_path), "--stamp", "same", "--reps", "1",
                                         "--max-attempts", str(attempts)])
        return solo.main()

    assert run(3) == 0
    original = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    assert run(1) == 0
    assert all(p.read_bytes() == data for p, data in original.items())
    for arm, attempts in [("solo-lead", 3), ("solo-lead-1", 1)]:
        for suffix in (".json", ".summary.json", ".partial.json"):
            assert (tmp_path / (arm + suffix)).is_file()
        packet = json.loads((tmp_path / "packets" / arm / "fixture-rep1.json").read_text())
        assert packet["run_id"] == arm + "-same"
        assert packet["corpus"]["max_attempts"] == attempts
    with pytest.raises(SystemExit, match="already exists"):
        run(1)


def test_default_single_attempt_and_missing_token_data(tmp_path, monkeypatch):
    summary(tmp_path, "solo-lead-1", 80, corpus={"max_attempts": 1})
    summary(tmp_path, "bon3-lead", 80, n=3, max_attempts=1)
    repair = summary(tmp_path, "solo-lead", 80, corpus={"max_attempts": 3}, mean_tokens_per_task=1234)
    monkeypatch.setattr(sys, "argv", ["compare", "--evidence-dir", str(tmp_path), "--repair-summary", str(repair)])
    assert bon.main() == 0
    report = (tmp_path / "bon_vs_solo.md").read_text()
    assert "Mean token difference unavailable" in report
    assert "Tie on acceptance" in report


@pytest.mark.parametrize("rate,fields", [
    (float("nan"), {}), (101, {}), (False, {}), (80, {"n_trials": 0}),
    (80, {"mean_tokens_per_task": -1}), (80, {"mean_tokens_per_task": float("inf")}),
])
def test_invalid_bon_measurements_cannot_publish_verdict(tmp_path, monkeypatch, rate, fields):
    summary(tmp_path, "solo-lead-1", 80, corpus={"max_attempts": 1})
    summary(tmp_path, "bon3-lead", rate, **fields)
    repair = summary(tmp_path, "solo-lead", 80, corpus={"max_attempts": 3}, mean_tokens_per_task=100)
    monkeypatch.setattr(sys, "argv", ["compare", "--evidence-dir", str(tmp_path), "--repair-summary", str(repair)])
    with pytest.raises(SystemExit):
        bon.main()
    assert not (tmp_path / "bon_vs_solo.md").exists()


def test_boolean_escape_rate_cannot_establish_zero(tmp_path, monkeypatch):
    for pin in solo.ARM.values():
        summary(tmp_path, pin, 80)
    summary(tmp_path, "dual-deep-lead", 80, escape_rate=False)
    monkeypatch.setattr(sys, "argv", ["compare", "--evidence-dir", str(tmp_path)])
    with pytest.raises(SystemExit):
        dual.main()
    assert not (tmp_path / "dual_vs_solo.md").exists()


def test_boolean_attempt_count_is_not_a_single_attempt(tmp_path, monkeypatch):
    summary(tmp_path, "solo-lead-1", 80, corpus={"max_attempts": True})
    summary(tmp_path, "bon3-lead", 80)
    monkeypatch.setattr(sys, "argv", ["compare", "--evidence-dir", str(tmp_path)])
    with pytest.raises(SystemExit, match="max_attempts"):
        bon.main()


@pytest.mark.parametrize("arm", ["solo-lead-1", "bon3-lead", "dual-deep-lead", "solo-deep"])
@pytest.mark.parametrize("declared", [None, "unrelated"])
def test_comparison_rejects_misattributed_arm(tmp_path, monkeypatch, arm, declared):
    for pin in solo.ARM.values():
        summary(tmp_path, pin, 80)
    summary(tmp_path, "dual-deep-lead", 80, escape_rate=0)
    summary(tmp_path, "solo-lead-1", 70, corpus={"max_attempts": 1})
    summary(tmp_path, "bon3-lead", 90, n=3)
    path = tmp_path / f"{arm}.summary.json"
    data = json.loads(path.read_text())
    data["arm"] = declared
    path.write_text(json.dumps(data))
    is_bon = arm in ("solo-lead-1", "bon3-lead")
    argv = ["compare", "--evidence-dir", str(tmp_path)]
    if is_bon:
        argv.extend(["--solo-arm", "solo-lead-1"])
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit, match="arm"):
        (bon if is_bon else dual).main()
    assert not list(tmp_path.glob("*.md"))


@pytest.mark.parametrize("arm,corpus,error", [
    ("", {"max_attempts": 3}, "arm"),
    ("custom", ["invalid"], "max_attempts"),
    ("custom", {"max_attempts": 3}, None),
])
def test_repair_summary_identity(tmp_path, monkeypatch, arm, corpus, error):
    summary(tmp_path, "solo-lead-1", 70, corpus={"max_attempts": 1})
    summary(tmp_path, "bon3-lead", 90, n=3)
    repair = tmp_path / "external.json"
    repair.write_text(json.dumps(dict(arm=arm, corpus=corpus, accepted_rate=80)))
    monkeypatch.setattr(sys, "argv", ["compare", "--evidence-dir", str(tmp_path),
                                      "--repair-summary", str(repair)])
    report = tmp_path / "bon_vs_solo.md"
    if error:
        with pytest.raises(SystemExit, match=error):
            bon.main()
        assert not report.exists()
    else:
        assert bon.main() == 0
        assert "custom (max_attempts=3" in report.read_text()


@pytest.mark.parametrize("comparison,arm", [(bon, "bon3-lead"), (dual, "dual-deep-lead")])
@pytest.mark.parametrize("counts,trials,rate", [
    ({"a": "1/1", "b": "1/2"}, 3, 66.7),
    ({"a": "1/1", "b": "1/2"}, 3, 75),
    ({"a": "1/1", "b": "1/2"}, 4, 66.7),
    ({"a": "2/1", "b": "0/1"}, 2, 100),
    ({"a": "0/0"}, 1, 0),
    ({"a": True}, 1, 100),
    ({}, 1, 100),
])
def test_comparison_reconciles_task_counts(tmp_path, monkeypatch, comparison, arm, counts, trials, rate):
    for pin in solo.ARM.values():
        summary(tmp_path, pin, 50)
    summary(tmp_path, "solo-lead-1", 50, corpus={"max_attempts": 1})
    summary(tmp_path, arm, rate, n=3, n_trials=trials, per_task_pass=counts)
    monkeypatch.setattr(sys, "argv", ["compare", "--evidence-dir", str(tmp_path)])
    if trials == 3 and rate == 66.7:
        assert comparison.main() == 0
    else:
        with pytest.raises(SystemExit, match="per_task_pass"):
            comparison.main()
        assert not list(tmp_path.glob("*.md"))


@pytest.mark.parametrize("fields", [
    '"accepted_rate":0,"accepted_rate":100',
    '"accepted_rate":100,"per_task_pass":{"a":"0/1","a":"1/1"}',
])
def test_comparison_rejects_duplicate_measurements(tmp_path, monkeypatch, fields):
    summary(tmp_path, "solo-lead-1", 50, corpus={"max_attempts": 1})
    path = tmp_path / "bon3-lead.summary.json"
    path.write_text('{"arm":"bon3-lead","n":3,' + fields + '}')
    monkeypatch.setattr(sys, "argv", ["compare", "--evidence-dir", str(tmp_path)])
    with pytest.raises(SystemExit, match="duplicate"):
        bon.main()
    assert not (tmp_path / "bon_vs_solo.md").exists()


@pytest.mark.parametrize("comparison,arm", [(bon, "bon3-lead"), (dual, "dual-deep-lead")])
@pytest.mark.parametrize("fault", ["tasks", "reps", "boolean", "different", "repair", "uneven", "missing", "valid"])
def test_comparison_task_coverage(tmp_path, monkeypatch, comparison, arm, fault):
    if fault == "repair" and comparison is dual:
        arm = "dual-lead-deep"
    for pin in [*solo.ARM.values(), "solo-lead-1"]:
        summary(tmp_path, pin, 100, corpus={"max_attempts": 1}, tasks=1, reps=1, per_task_pass={"a": "1/1"})
    fields = dict(tasks=1, reps=2, n_trials=2, per_task_pass={"a": "2/2"})
    if fault in ("tasks", "reps"):
        fields[fault] = 3
    elif fault == "uneven":
        fields.update(tasks=2, n_trials=4, per_task_pass={"a": "1/1", "b": "3/3"})
    elif fault == "missing":
        del fields["per_task_pass"]
        fields["n_trials"] = 1
    elif fault == "boolean":
        fields["tasks"] = True
    elif fault == "different" or (fault == "repair" and comparison is dual):
        fields["per_task_pass"] = {"b": "2/2"}
    summary(tmp_path, arm, 100, n=3, **fields)
    argv = ["compare", "--evidence-dir", str(tmp_path)]
    if fault == "repair" and comparison is bon:
        repair = summary(tmp_path, "repair", 100, corpus={"max_attempts": 3}, per_task_pass={"b": "1/1"})
        argv.extend(["--repair-summary", str(repair)])
    monkeypatch.setattr(sys, "argv", argv)
    if fault == "valid":
        assert comparison.main() == 0
    else:
        with pytest.raises(SystemExit, match="tasks|reps|per_task_pass"):
            comparison.main()
        assert not list(tmp_path.glob("*.md"))
