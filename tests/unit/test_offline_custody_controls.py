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

        def __init__(self, root, revision=None):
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


def test_hidden_source_invariant(tmp_path):
    for flag in ("--assume-unchanged", "--skip-worktree"):
        repo = tmp_path / flag.removeprefix("--")
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        source = repo / "source.py"
        source.write_text("original")
        subprocess.run(["git", "add", "source.py"], cwd=repo, check=True)
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "commit", "-qm", "fixture"], cwd=repo, check=True)
        subprocess.run(["git", "update-index", flag, "source.py"], cwd=repo, check=True)
        source.write_text("changed")
        try:
            mt.require_clean_source(repo)
        except RuntimeError:
            continue
        require(False, "HARNESS_HIDDEN_SOURCE")


def test_restored_source_ignores_mutant_bytecode(tmp_path, monkeypatch):
    import os
    import sys
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    source = tmp_path / "probe.py"
    timestamp = 1700000000000000000
    values = []
    for value in (1, 2):
        source.write_text(f"VALUE = {value}")
        os.utime(source, ns=(timestamp, timestamp))
        result = mt.run_isolated_process(
            [sys.executable, "-c", "import probe; print(probe.VALUE)"], tmp_path, 10
        )
        values.append(result.stdout.strip())
    require(values == ["1", "2"] and not (tmp_path / "__pycache__").exists(),
            "HARNESS_BYTECODE_ISOLATION")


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
    clone = tmp_path / "source"
    subprocess.run(["git", "clone", "--shared", "--no-checkout", "-q", str(ROOT), str(clone)], check=True)
    subprocess.run(["git", "checkout", "-q", "HEAD", "--", "tools/ec1", "schemas/ec1",
                    "docs/adr", "docs/specs"], cwd=clone, check=True)
    commands = (["tools/ec1/qualify.py"], ["tools/ec1/manifest.py", "--check"])
    for command in commands:
        baseline = subprocess.run([sys.executable, "-O", *command], cwd=clone,
                                  capture_output=True, text=True, timeout=30)
        assert baseline.returncode == 0, baseline.stdout + baseline.stderr
    fixture = clone / "schemas/ec1/fixtures/same_key_duplicate.json"
    data = json.loads(fixture.read_text())
    data["operation_sequence"][0]["request"]["limits"]["max_pids"] = 0
    fixture.write_text(json.dumps(data))
    for command, expected in zip(commands, ("EC-1 qualification failed", "contract inventory mismatch")):
        proc = subprocess.run([sys.executable, "-O", *command], cwd=clone,
                              capture_output=True, text=True, timeout=30)
        assert proc.returncode != 0 and expected in proc.stderr, proc.stdout + proc.stderr


def test_duplicate_keys_and_invalid_dates_rejected(tmp_path):
    sys.path.insert(0, str(ROOT / "tools/ec1"))
    from qualify import load, FORMAT
    p = tmp_path / "duplicate.json"
    p.write_text('{"outer":{"a":1,"a":2}}')
    with pytest.raises(ValueError, match="duplicate"):
        load(p)
    assert not FORMAT.conforms("not-a-date", "date-time")
    assert FORMAT.conforms("2026-12-27T12:00:00Z", "date-time")


def test_loader_duplicate_invariant(tmp_path):
    sys.path.insert(0, str(ROOT / "tools/ec1"))
    from qualify import load
    path = tmp_path / "duplicate.json"
    path.write_text('{"a":{"b":1,"b":2}}')
    try:
        load(path)
    except ValueError as exc:
        require("duplicate JSON key" in str(exc), "EC_LOADER_DUPLICATE")
    else:
        require(False, "EC_LOADER_DUPLICATE")


def test_datetime_checker_invariant():
    sys.path.insert(0, str(ROOT / "tools/ec1"))
    from qualify import FORMAT
    require(FORMAT.conforms("2026-12-27T12:00:00Z", "date-time")
            and not FORMAT.conforms("2026-02-30T12:00:00Z", "date-time")
            and not FORMAT.conforms("not-a-date", "date-time"), "EC_DATETIME_CHECKER")


def test_optimized_contract_invariant():
    code = """
import json, sys
sys.path.insert(0, sys.argv[1])
from contract import verify_contract
with open(sys.argv[2]) as stream:
    manifest = json.load(stream)
manifest["digest"] = "sha256:" + "0" * 64
try:
    verify_contract(manifest)
except ValueError as exc:
    if str(exc) != "manifest digest":
        raise
    print("rejected")
else:
    sys.exit(2)
"""
    result = subprocess.run([sys.executable, "-O", "-c", code, str(ROOT / "tools/ec1"),
                             str(ROOT / "tools/ec1/contract-manifest.json")],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode in (0, 2), result.stdout + result.stderr
    require(result.returncode == 0 and result.stdout.strip() == "rejected", "EC_OPTIMIZED_CONTRACT")



def test_error_lifecycle_invariant():
    result = dict(baseline_passed=True, source_restored=True,
                  restoration_verified=True, snapshot_cleaned=True,
                  classification="ERROR", mutation_killed=True)
    require(not mt.lifecycle_qualified(result), "HARNESS_LIFECYCLE")
    result.update(classification="KILLED")
    assert mt.lifecycle_qualified(result)


def test_independent_mutation_job_invariant():
    import yaml
    workflow = yaml.load((ROOT / ".github/workflows/fast-gate.yml").read_text(), Loader=yaml.BaseLoader)
    jobs = workflow["jobs"]
    critical = jobs["critical-mutations"]
    # A dependency on the EPQ-containing fast job would skip critical testing
    # after its failure. Both EPQ and mutation jobs remain required separately.
    steps = [s for s in critical["steps"] if "--run-critical" in s.get("run", "")]
    expected = (
        ".venv/bin/python scripts/mutation_test.py --self-test\n"
        '.venv/bin/python scripts/mutation_test.py --run-critical --report "$RUNNER_TEMP/critical.json"'
    )
    require("pull_request" in workflow.get("on", {})
            and workflow["on"]["pull_request"] in ("", {})
            and not critical.get("needs") and not critical.get("if")
            and not critical.get("continue-on-error")
            and len(steps) == 1 and not steps[0].get("if")
            and not steps[0].get("continue-on-error") and not steps[0].get("shell")
            and steps[0]["run"].strip() == expected
            and not workflow.get("defaults") and not workflow.get("env")
            and not critical.get("defaults") and not critical.get("env"),
            "CI_INDEPENDENT_MUTATIONS")
    require(any("assurance_case.py verify" in s.get("run", "") for s in jobs["fast"]["steps"]),
            "CI_EPQ_REQUIRED")


def test_workflow_dependency_states():
    import yaml
    workflow = yaml.load((ROOT / ".github/workflows/fast-gate.yml").read_text(), Loader=yaml.BaseLoader)
    jobs = workflow["jobs"]
    epq_steps = [s for s in jobs["fast"]["steps"] if "assurance_case.py verify" in s.get("run", "")]
    expected = ("python scripts/verify-release-manifest.py\n"
                "python scripts/assurance_case.py validate\n"
                "python scripts/assurance_case.py verify\n"
                "python scripts/assurance_case.py render-tracker\n"
                "git diff --exit-code -- assurance docs/assurance")
    require(len(epq_steps) == 1 and not epq_steps[0].get("if")
            and not epq_steps[0].get("continue-on-error")
            and not epq_steps[0].get("shell") and epq_steps[0]["run"].strip() == expected
            and not jobs["fast"].get("if") and not jobs["fast"].get("needs")
            and not jobs["fast"].get("defaults") and not jobs["fast"].get("env")
            and not workflow.get("defaults") and not workflow.get("env")
            and not jobs["fast"].get("continue-on-error"), "CI_EPQ_REQUIRED")
    for epq_passes in (False, True):
        outcomes = {"fast": epq_passes}
        for job in ("critical-mutations", "release-candidate"):
            needs = jobs[job].get("needs", [])
            needs = [needs] if isinstance(needs, str) else needs
            outcomes[job] = not jobs[job].get("if") and all(outcomes.get(dependency, False) for dependency in needs)
        require(outcomes["critical-mutations"], "CI_INDEPENDENT_MUTATIONS")
        # A candidate is unsigned and cannot be promoted when the fast gate fails.
        acceptance = outcomes["fast"] and outcomes["critical-mutations"]
        require(acceptance == epq_passes, "CI_EPQ_REQUIRED")


def test_detached_descendant_cleanup(tmp_path):
    import ctypes
    import os
    import signal
    import sys
    # Adopt an escaped child if the supervisor is deliberately weakened.
    libc = ctypes.CDLL(None, use_errno=True)
    previous = ctypes.c_int()
    assert libc.prctl(37, ctypes.byref(previous), 0, 0, 0) == 0
    assert libc.prctl(36, 1, 0, 0, 0) == 0
    pidfile = tmp_path / "child.pid"
    child = "import time; time.sleep(30)  # " + str(pidfile)
    parent = ("import subprocess,sys; from pathlib import Path; "
              "p=subprocess.Popen([sys.executable,'-c',sys.argv[2]],start_new_session=True,"
              "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); "
              "Path(sys.argv[1]).write_text(str(p.pid))")
    try:
        result = mt.run_isolated_process([sys.executable, "-c", parent, str(pidfile), child], tmp_path, 10)
        assert result.returncode == 0
        pid = int(pidfile.read_text())
        require(not Path(f"/proc/{pid}").exists(), "HARNESS_DETACHED_CLEANUP")
    finally:
        try:
            if pidfile.exists():
                pid = int(pidfile.read_text())
                if str(pidfile).encode() in Path(f"/proc/{pid}/cmdline").read_bytes():
                    os.kill(pid, signal.SIGKILL)
                    try:
                        os.waitpid(pid, 0)
                    except ChildProcessError:
                        pass
        except (ProcessLookupError, FileNotFoundError):
            pass
        finally:
            libc.prctl(36, previous.value, 0, 0, 0)


def test_pinned_revision_invariant(monkeypatch):
    calls = []
    revision = "a" * 40
    monkeypatch.setattr(mt, "require_clean_source", lambda root: revision)
    monkeypatch.setattr(mt, "dependency_binding", lambda rev: {"revision": rev})
    def run(mid, rev):
        calls.append(rev)
        return {"mutation_killed": True, "classification": "KILLED"}
    monkeypatch.setattr(mt, "run_mutation_test", run)
    result = mt.run_all_mutations()
    require(calls == [revision] * len(mt.CRITICAL_MUTATIONS)
            and result["source_revision"] == revision, "HARNESS_PINNED_REVISION")


def test_virtual_environment_galaxy(tmp_path):
    env = tmp_path / "alternative-venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env)], check=True)
    executable = env / "bin/ansible-galaxy"
    marker = tmp_path / "arguments"
    executable.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{marker}"\nexit 0\n')
    executable.chmod(0o755)
    command = [str(env / "bin/python"), str(ROOT / "scripts/install-ansible-collections.py")]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    assert result.returncode != 0
    assert "BLOCKED_UPSTREAM_SECURITY_INCIDENT" in result.stderr
    assert not marker.exists()

def test_manifest_check_rejects_corrupted_git_backed_inventory(tmp_path):
    clone = tmp_path / "source"
    subprocess.run(["git", "clone", "--shared", "--no-checkout", "-q", str(ROOT), str(clone)], check=True)
    subprocess.run(["git", "checkout", "-q", "HEAD", "--", "tools/ec1", "schemas/ec1",
                    "docs/adr", "docs/specs"], cwd=clone, check=True)
    command = [sys.executable, "tools/ec1/manifest.py", "--check"]
    baseline = subprocess.run(command, cwd=clone, capture_output=True, text=True, timeout=30)
    assert baseline.returncode == 0, baseline.stdout + baseline.stderr
    fixture = clone / "schemas/ec1/fixtures/same_key_duplicate.json"
    fixture.write_bytes(fixture.read_bytes() + b" ")
    corrupted = subprocess.run(command, cwd=clone, capture_output=True, text=True, timeout=30)
    assert corrupted.returncode != 0 and "contract inventory mismatch" in corrupted.stderr
