"""Offline controls for qualification, custody and disposable test execution."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from scripts import mutation_test as mt
from scripts.invariant_evidence import require

ROOT = Path(__file__).resolve().parents[2]


def test_cleanup_failure_cannot_be_killed(tmp_path, monkeypatch):
    target = tmp_path / "target"
    target.write_text("original")

    class Snapshot:
        path = tmp_path
        attempts = 0

        def __init__(self, root):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.cleanup()

        def cleanup(self):
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("controlled cleanup failure")

        def target_path(self, path):
            return target

    good = mt.PytestOutcome(0, True, True, True)
    monkeypatch.setattr(mt, "MutationSnapshot", Snapshot)
    monkeypatch.setattr(mt, "verify_baseline", lambda *args: good)
    monkeypatch.setattr(mt, "is_healthy", lambda *args: True)
    monkeypatch.setattr(mt, "run_pytest_structured", lambda *args: good)
    monkeypatch.setattr(mt, "apply_mutation_to_content", lambda *args: "mutated")
    monkeypatch.setattr(mt, "classify_result", lambda *args: ("KILLED", "controlled"))
    result = mt.run_mutation_test("CTL-02-freshness-enforcement")
    assert result["classification"] == "ERROR"
    require(result["mutation_killed"] is False, "HARNESS_CLEANUP_FAIL_CLOSED")
    assert target.read_text() == "original"


def test_dirty_source_is_blocked(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "untracked.py").write_text("changed")
    with pytest.raises(RuntimeError, match="clean committed"):
        mt.require_clean_source(tmp_path)


def test_dirty_source_invariant(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "--allow-empty", "-qm", "fixture"], cwd=tmp_path, check=True)
    (tmp_path / "changed.py").write_text("changed")
    try:
        mt.require_clean_source(tmp_path)
    except RuntimeError:
        return
    require(False, "HARNESS_EXACT_SOURCE")


def test_timeout_reaps_descendants(tmp_path):
    pid_file = tmp_path / "child.pid"
    child = "import time; time.sleep(60)"
    parent = ("import subprocess,sys,time; "
              f"p=subprocess.Popen([sys.executable,'-c',{child!r}]); "
              f"open({str(pid_file)!r},'w').write(str(p.pid)); time.sleep(60)")
    with pytest.raises(subprocess.TimeoutExpired):
        mt.run_isolated_process([sys.executable, "-c", parent], tmp_path, 2)
    pid = int(pid_file.read_text())
    # A reparented zombie has exited and cannot modify the snapshot.
    stat = Path(f"/proc/{pid}/stat")
    assert not stat.exists() or stat.read_text().split(") ", 1)[1].startswith("Z ")


def test_optimized_contract_and_manifest_fail_closed(tmp_path):
    for rel in ("tools/ec1", "schemas/ec1", "docs/adr", "docs/specs"):
        shutil.copytree(ROOT / rel, tmp_path / rel)
    fixture = tmp_path / "schemas/ec1/fixtures/same_key_duplicate.json"
    data = json.loads(fixture.read_text())
    data["operation_sequence"][0]["request"]["limits"]["max_pids"] = 0
    fixture.write_text(json.dumps(data))
    for command in (["tools/ec1/qualify.py"], ["tools/ec1/manifest.py", "--check"]):
        proc = subprocess.run([sys.executable, "-O", *command], cwd=tmp_path,
                              capture_output=True, text=True, timeout=30)
        assert proc.returncode != 0, proc.stdout + proc.stderr


def test_duplicate_keys_and_invalid_dates_rejected(tmp_path):
    sys.path.insert(0, str(ROOT / "tools/ec1"))
    from qualify import load, FORMAT
    p = tmp_path / "duplicate.json"
    p.write_text('{"outer":{"a":1,"a":2}}')
    with pytest.raises(ValueError, match="duplicate"):
        load(p)
    assert not FORMAT.conforms("not-a-date", "date-time")
    assert FORMAT.conforms("2026-12-27T12:00:00Z", "date-time")



def test_error_lifecycle_invariant():
    result = dict(baseline_passed=True, source_restored=True,
                  restoration_verified=True, snapshot_cleaned=True,
                  classification="ERROR", mutation_killed=True)
    require(not mt.lifecycle_qualified(result), "HARNESS_LIFECYCLE")
    result.update(classification="KILLED")
    assert mt.lifecycle_qualified(result)
