"""Offline reporting contracts for ENGX archives and evidence packets."""
import json
import runpy
import sys
from pathlib import Path

import pytest

from evaluations.engx import report
from evaluations.nexus_e2e.scripts import analyze_complementarity as analysis


def test_summary_excludes_partial_archives(tmp_path, monkeypatch, capsys):
    summary = dict(validated_rate=100, first_attempt_rate=100, median_secs_to_validated=1,
                   mean_secs_per_task=1, mean_tokens_per_task=10, validated_per_rep=[1],
                   always_fail=[], flaky=[], per_task_pass={"example": "1/1"})
    (tmp_path / "eng-a.json").write_text(json.dumps(dict(label="complete", summary=summary)))
    (tmp_path / "eng-a.partial.json").write_text("{")
    (tmp_path / "eng-b.json").write_text(json.dumps(dict(label="pending", meta={"partial": True})))
    monkeypatch.setattr(sys, "argv", ["engsum", str(tmp_path)])
    runpy.run_path(str(Path(report.__file__).with_name("engsum.py")))
    output = capsys.readouterr().out
    assert "complete" in output and "1/1" in output and "pending" not in output


def load(tmp_path, packets):
    path = tmp_path / "arm.json"
    path.write_text(json.dumps({"packets": packets}))
    return analysis.load_arm_packets(str(path))


@pytest.mark.parametrize("second", [False, True])
def test_duplicate_trial(tmp_path, second):
    with pytest.raises(SystemExit, match="duplicate"):
        load(tmp_path, [dict(task_id="x", accepted=True), dict(task_id="x", rep=1, accepted=second)])


@pytest.mark.parametrize("fields", [{"accepted": "false"}, {"accepted": 1}, {"accepted": None}, {}])
def test_boolean_required(tmp_path, fields):
    with pytest.raises(SystemExit, match="accepted"):
        load(tmp_path, [dict(task_id="x", **fields)])


def test_distinct_repetitions(tmp_path):
    arm = load(tmp_path, [dict(task_id="x", accepted=False), dict(task_id="x", rep=2, accepted=True)])
    row = analysis.compute_report([arm])["arms"][0]
    assert row["accepted_rate"] == 50 and row["per_task"] == {"x": "1/2"}


@pytest.mark.parametrize("values,expected", [
    ([True, None], "yes"), ([None, True], "yes"), ([False, None], "n/r"),
    ([False, False], "no"), ([None], "n/r"), ([False, "absent"], "n/r"),
])
def test_budget_evidence(values, expected):
    history = [{} if value == "absent" else {"budget_reached": value} for value in values]
    result = dict(id="example", success=False, attempts=len(history), history=history)
    lines, summary = report.run_section(dict(label="sample", results=[result]), "THINKING_ON_BOUNDED")
    row = next(line for line in lines if line.startswith("| example |"))
    assert row.split("|")[9].strip() == expected
    assert summary["budget_hits"] == values.count(True)


@pytest.mark.parametrize("hit,expected", [(False, "n/r"), (True, "yes")])
def test_truncated_budget_history(hit, expected):
    result = dict(id="example", success=False, attempts=2, history=[{"budget_reached": hit}])
    lines, summary = report.run_section(dict(label="sample", results=[result]), "THINKING_ON_BOUNDED")
    row = next(line for line in lines if line.startswith("| example |"))
    assert row.split("|")[9].strip() == expected
    assert summary["attempts"] == 2


@pytest.mark.parametrize("value", ["false", 1, True])
def test_engx_budget_class_requires_confirmation(value):
    attempt = {"stage": "format", "budget_reached": value}
    expected = report.RBE if value is True else report.MC
    assert report.attempt_class(attempt, bounded=True) == expected


@pytest.mark.parametrize("ordinal", [None, 1, 2])
def test_terminal_class_requires_final_attempt(tmp_path, capsys, ordinal):
    attempt = dict(stage="format", finish="stop", budget_reached=True)
    if ordinal is not None:
        attempt["attempt"] = ordinal
    result = dict(id="sample", success=False, attempts=2, history=[attempt])
    archive = dict(label="fixture", results=[result], meta={"condition": "THINKING_ON_BOUNDED"})
    path = tmp_path / "run.json"
    path.write_text(json.dumps(archive))
    report.main([str(path)])
    lines = capsys.readouterr().out.splitlines()
    row = next(line for line in lines if line.startswith("| sample |")).split("|")
    assert row[9].strip() == "yes"
    assert row[11].strip() == ("format" if ordinal == 2 else "n/r")
    assert row[13].strip() == (report.RBE if ordinal == 2 else "n/r")
    totals = next(line for line in lines if line.startswith("| fixture |"))
    assert "| 2 | 1 |" in totals
    assert ("0 / 1 / 0 / 0" if ordinal == 2 else "0 / 0 / 0 / 1") in totals


@pytest.mark.parametrize("numbers", [[1, 1], [0], [True], [3], [1, None], [None, None, None]])
def test_invalid_attempt_history_cannot_inflate_counts(numbers):
    history = [{"budget_reached": True, **({"attempt": n} if n is not None else {})} for n in numbers]
    result = dict(id="sample", success=False, attempts=2, history=history)
    with pytest.raises(ValueError, match="attempt"):
        report.run_section(dict(label="fixture", results=[result]), "THINKING_ON_BOUNDED")


@pytest.mark.parametrize("fields", [
    {"task_id": None}, {"task_id": 1}, {"task_id": "  "}, {"task_id": []},
    {"task_id": "x", "rep": True}, {"task_id": "x", "rep": "1"},
    {"task_id": "x", "rep": 1.5}, {"task_id": "x", "rep": 0},
    {"task_id": "x", "rep": -1}, {"task_id": "x", "rep": None}, {},
])
def test_trial_identity_is_not_coerced(tmp_path, fields):
    with pytest.raises(SystemExit, match="task_id|rep"):
        load(tmp_path, [dict(accepted=True, **fields)])


@pytest.mark.parametrize("extra", ['"accepted":false', '"rep":2', '"task_id":"y"'])
def test_conflicting_packet_fields(tmp_path, extra):
    path = tmp_path / "arm.json"
    path.write_text('{"packets":[{' + extra + ',"task_id":"x","rep":1,"accepted":true}]}')
    with pytest.raises(SystemExit, match="duplicate"):
        analysis.load_arm_packets(str(path))
