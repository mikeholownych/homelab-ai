"""Mutation classifier qualification tests.

TDD discipline: these tests define the correct classification behaviour
against the Nexus-inspired classify_result signature:

    classify_result(baseline_outcome, mutant_outcome, restored_outcome, mutation)

All tests use structured PytestOutcome objects (no synthetic subprocess
fixtures). Real subprocess integration lives in
tests/unit/test_mutation_classifier_integration.py.
"""

from __future__ import annotations

import os
import sys
from scripts.invariant_evidence import require

# Make scripts/ importable for mutation_test
SCRIPTS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "scripts")
SCRIPTS_DIR = os.path.abspath(SCRIPTS_DIR)
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from mutation_test import (  # noqa: E402
    PytestOutcome,
    PytestTestResult,
    classify_result,
    is_healthy,
    extract_test_nodeid,
    run_pytest_structured,
    CRITICAL_MUTATIONS,
    run_mutation_test,
    REPO_ROOT,
)


def _mutation(
    invariant_marker: str = "intended invariant violated",
    expected_failure_type: str = "AssertionError",
    expected_exit_code: int = 1,
    test_selector: str = "tests/foo.py::test_bar",
) -> dict:
    return {
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m", "pytest",
            test_selector,
            "-q", "--tb=short",
        ],
        "invariant_marker": invariant_marker,
        "expected_failure_type": expected_failure_type,
        "expected_exit_code": expected_exit_code,
    }


def _outcome(
    exit_code: int = 0,
    collection_ok: bool = True,
    setup_ok: bool = True,
    teardown_ok: bool = True,
    interrupted: bool = False,
    usage_error: bool = False,
    internal_error: bool = False,
    tests: list[PytestTestResult] | None = None,
    intended_nodeid: str = "tests/foo.py::test_bar",
    raw_stdout: str = "",
    raw_stderr: str = "",
    no_tests_collected: bool = False,
) -> PytestOutcome:
    intended = next(
        (t for t in (tests or []) if t.nodeid == intended_nodeid),
        None,
    )
    return PytestOutcome(
        exit_code=exit_code,
        collection_ok=collection_ok,
        setup_ok=setup_ok,
        teardown_ok=teardown_ok,
        tests=tests or [],
        intended_test_nodeid=intended_nodeid,
        intended_test_result=intended,
        interrupted=interrupted,
        usage_error=usage_error,
        internal_error=internal_error,
        no_tests_collected=no_tests_collected,
        raw_stdout=raw_stdout,
        raw_stderr=raw_stderr,
    )


def _passed(nodeid: str = "tests/foo.py::test_bar") -> PytestTestResult:
    return PytestTestResult(nodeid=nodeid, outcome="passed")


def _failed(
    nodeid: str = "tests/foo.py::test_bar",
    message: str = "AssertionError: intended invariant violated",
) -> PytestTestResult:
    return PytestTestResult(
        nodeid=nodeid,
        outcome="failed",
        failure_message=message,
    )


def _errored(
    nodeid: str = "tests/foo.py::test_bar",
    message: str = "Error: boom",
    setup_error: str | None = None,
    teardown_error: str | None = None,
) -> PytestTestResult:
    return PytestTestResult(
        nodeid=nodeid,
        outcome="error",
        failure_message=message,
        setup_error=setup_error,
        teardown_error=teardown_error,
    )


def _classify(
    baseline: PytestOutcome,
    mutant: PytestOutcome,
    restored: PytestOutcome,
    mut: dict,
) -> tuple[str, str]:
    return classify_result(baseline, mutant, restored, mut)


# ---------------------------------------------------------------------------
# Five reproduced false-positive cases (must NOT be KILLED)
# ---------------------------------------------------------------------------

def test_runtime_error_mentioning_schema_is_error():
    """RuntimeError mentioning 'schema' must be ERROR, not KILLED."""
    mut = _mutation(invariant_marker="schema")
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(
        exit_code=1,
        tests=[_failed(message="RuntimeError: schema validation failed")],
    )
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_unrelated_assertion_error_is_error():
    """Unrelated AssertionError must be ERROR, not KILLED."""
    mut = _mutation(invariant_marker="intended invariant violated")
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(
        exit_code=1,
        tests=[_failed(message="AssertionError: completely different message")],
    )
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_unrelated_assertion_mentioning_version_is_error():
    """Unrelated assertion mentioning 'version' must be ERROR, not KILLED."""
    mut = _mutation(invariant_marker="version check failed")
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(
        exit_code=1,
        tests=[_failed(message="AssertionError: version is 2.0")],
    )
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_unknown_positive_exit_code_is_error():
    """Unknown positive exit code must be ERROR, not KILLED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(
        exit_code=99,
        tests=[_failed(message="AssertionError: intended invariant violated")],
    )
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


# ---------------------------------------------------------------------------
# Additional negative controls
# ---------------------------------------------------------------------------

def test_collection_failure_is_error():
    """Collection failure must be ERROR, not KILLED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(
        exit_code=2,
        collection_ok=False,
        raw_stderr="ImportError: no module named 'missing'\n",
    )
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_setup_failure_is_error():
    """Setup failure must be ERROR, not KILLED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(
        exit_code=1,
        setup_ok=False,
        tests=[_errored(message="Error: setup boom", setup_error="setup boom")],
    )
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_teardown_failure_is_error():
    """Teardown failure must be ERROR, not KILLED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(
        exit_code=1,
        teardown_ok=False,
        tests=[
            _errored(message="Error: teardown boom", teardown_error="teardown boom")
        ],
    )
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_interrupted_process_is_blocked():
    """Interrupted process must be BLOCKED, not KILLED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(exit_code=-1, interrupted=True)
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "BLOCKED", f"Expected BLOCKED, got {classification}: {reason}"


def test_invalid_selector_is_error():
    """Invalid selector (usage error) must be ERROR, not KILLED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(
        exit_code=4,
        usage_error=True,
        collection_ok=False,
        raw_stderr="ERROR: file or directory not found\n",
    )
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_no_tests_collected_is_error():
    """No tests collected must be ERROR, not KILLED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(exit_code=5, collection_ok=False, no_tests_collected=True)
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_failure_in_different_test_is_error():
    """Failure in a different test must be ERROR, not KILLED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(
        exit_code=1,
        tests=[
            PytestTestResult(
                nodeid="tests/other.py::test_other",
                outcome="failed",
                failure_message="AssertionError: intended invariant violated",
            )
        ],
    )
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_skipped_target_test_is_not_killed():
    """Skipped target test must not be KILLED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    skipped = PytestTestResult(
        nodeid="tests/foo.py::test_bar", outcome="skipped"
    )
    mutant = _outcome(exit_code=0, tests=[skipped])
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification != "KILLED", f"Expected not-KILLED, got {classification}: {reason}"


def test_unexpected_exception_during_intended_test_is_error():
    """Unexpected exception during intended test must be ERROR, not KILLED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(
        exit_code=1,
        tests=[_failed(message="RuntimeError: unexpected crash")],
    )
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


# ---------------------------------------------------------------------------
# Positive controls: genuine intended assertion failure is KILLED
# ---------------------------------------------------------------------------

def test_intended_assertion_failure_is_killed():
    mut = _mutation("CTL_EXAMPLE", "scripts.invariant_evidence.InvariantViolation")
    baseline = _outcome(tests=[_passed()])
    failure = PytestTestResult(nodeid="tests/foo.py::test_bar", outcome="failed",
        failure_message="human diagnostic", invariant_id="CTL_EXAMPLE", failure_phase="call",
        invariant_nodeid="tests/foo.py::test_bar",
        exception_type="scripts.invariant_evidence.InvariantViolation")
    mutant = _outcome(exit_code=1, tests=[failure])
    assert classify_result(baseline, mutant, baseline, mut)[0] == "KILLED"


# ---------------------------------------------------------------------------
# Negative control: passing test is SURVIVED
# ---------------------------------------------------------------------------

def test_passing_test_is_survived():
    """A surviving mutation (test passes) must be SURVIVED."""
    mut = _mutation()
    baseline = _outcome(tests=[_passed()])
    mutant = _outcome(tests=[_passed()])
    restored = _outcome(tests=[_passed()])
    classification, reason = _classify(baseline, mutant, restored, mut)
    assert classification == "SURVIVED", f"Expected SURVIVED, got {classification}: {reason}"


# ---------------------------------------------------------------------------
# Baseline enforcement through the orchestration path
# ---------------------------------------------------------------------------

def test_failing_baseline_prevents_mutation_qualification(monkeypatch):
    """A failing unmodified baseline must prevent mutation qualification.

    Tests through run_mutation_test so baseline enforcement is verified
    at the orchestration level. With Nexus semantics, a failed baseline
    produces BLOCKED (not INVALID).
    """
    bad_mutation = {
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_schema_validation",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m", "pytest",
            "tests/nonexistent/test_does_not_exist.py",
            "-q", "--tb=short",
        ],
        "invariant_marker": "anything",
        "expected_failure_type": "AssertionError",
        "expected_exit_code": 1,
    }

    # This test intentionally exercises a committed worktree while the test
    # runner itself may be editing sources. Source cleanliness is tested separately.
    import mutation_test
    monkeypatch.setattr(mutation_test, "require_clean_source",
                        lambda root: __import__("subprocess").check_output(
                            ["git", "rev-parse", "HEAD"], cwd=root, text=True).strip())
    CRITICAL_MUTATIONS["EW-99.9-failing-baseline"] = bad_mutation
    try:
        result = run_mutation_test("EW-99.9-failing-baseline")
        assert result["classification"] == "BLOCKED", (
            f"Expected BLOCKED for failing baseline, got "
            f"{result['classification']}: {result['classification_reason']}"
        )
        assert not result["mutation_killed"], (
            "Failing baseline must not produce mutation_killed=True"
        )
    finally:
        del CRITICAL_MUTATIONS["EW-99.9-failing-baseline"]


def test_invariant_attribution_rejects_collisions_and_other_phases():
    from dataclasses import replace
    kind = "scripts.invariant_evidence.InvariantViolation"
    marker = "CTL06_DIAGNOSTIC_RC_REJECTED"
    mut = _mutation(marker, kind)
    baseline = _outcome(tests=[_passed()])
    good = PytestTestResult(nodeid="tests/foo.py::test_bar", outcome="failed",
        failure_message="diagnostic", invariant_id=marker, failure_phase="call",
        invariant_nodeid="tests/foo.py::test_bar", exception_type=kind)
    for failure in (
        replace(good, invariant_id="PREFIX_" + marker),
        replace(good, invariant_id=marker + "_SUFFIX"),
        replace(good, invariant_id="LONG_" + marker),
        replace(good, invariant_id=None, failure_message=kind + ": " + marker),
        replace(good, exception_type="builtins.RuntimeError"),
        replace(good, invariant_nodeid="tests/other.py::test_other"),
        replace(good, failure_phase="setup"),
        replace(good, failure_phase="teardown"),
        replace(good, teardown_error="failed"),
    ):
        mutant = _outcome(exit_code=1, tests=[failure])
        require(classify_result(baseline, mutant, baseline, mut)[0] == "ERROR", "HARNESS_ATTRIBUTION")
    mutant = _outcome(exit_code=1, tests=[good])
    assert classify_result(baseline, mutant, baseline, mut)[0] == "KILLED"


def test_required_ada_registry_invariant():
    from scripts.mutation_test import validate_ada_registry
    registry = {f"ADA-M{i:02d}": {} for i in range(1, 117)}
    validate_ada_registry(registry, {})
    for missing, existing in (("ADA-M61", {}), ("ADA-M62", {}), ("ADA-M63", {}), ("ADA-M64", {}),
                              ("ADA-M65", {}), ("ADA-M66", {}), ("ADA-M67", {}), ("ADA-M68", {}), ("ADA-M69", {}), ("ADA-M70", {}), ("ADA-M71", {}), ("ADA-M72", {}), ("ADA-M73", {}), ("ADA-M74", {}), ("ADA-M75", {}), ("ADA-M76", {}), ("ADA-M77", {}), ("ADA-M86", {}), ("ADA-M91", {}), ("ADA-M96", {}), ("ADA-M97", {}), ("ADA-M98", {}), ("ADA-M99", {}), ("ADA-M100", {}), ("ADA-M107", {}), ("ADA-M108", {}), ("ADA-M111", {}), ("ADA-M112", {}), ("ADA-M113", {}), ("ADA-M114", {}), ("ADA-M115", {}), ("ADA-M116", {}), (None, {"ADA-M01": {}})):
        candidate = dict(registry)
        if missing:
            del candidate[missing]
        try:
            validate_ada_registry(candidate, existing)
        except RuntimeError:
            continue
        require(False, "HARNESS_ADA_REGISTRY")


def test_subprocess_temporary_roots_are_isolated_invariant():
    import json
    from pathlib import Path
    from scripts.mutation_test import run_isolated_process
    code = ("import os, json; "
            "print(json.dumps([os.environ.get('PYTEST_DEBUG_TEMPROOT'), "
            "os.path.isdir(os.environ.get('PYTEST_DEBUG_TEMPROOT', ''))]))")
    results = [run_isolated_process([sys.executable, "-c", code], Path.cwd(), 10) for _ in range(2)]
    values = [json.loads(r.stdout) for r in results]
    require(all(r.returncode == 0 for r in results) and all(v[1] for v in values)
            and values[0][0] != values[1][0] and all(not Path(v[0]).exists() for v in values),
            "HARNESS_TEMP_ROOT_ISOLATION")
