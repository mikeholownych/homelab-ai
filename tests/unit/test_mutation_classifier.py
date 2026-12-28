"""Mutation classifier qualification tests.

TDD discipline: these tests define the correct classification behaviour.
They must pass against the corrected classifier.

The bug that motivated these tests: classify_result treated arbitrary
keyword matches in raw stdout/stderr as sufficient for KILLED, even when
the failure was a collection error, usage error, unrelated assertion, or
interrupted execution. A KILLED classification requires structured pytest
outcome evidence that the intended test node executed and failed during
its behavioural execution phase due to the designated mutation.

Synthetic subprocess fixtures are used here for unit-level classification
tests. Real pytest subprocess integration lives in
tests/unit/test_mutation_classifier_integration.py.
"""

from __future__ import annotations

import os
import sys

# Make scripts/ importable for mutation_test
SCRIPTS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "scripts")
SCRIPTS_DIR = os.path.abspath(SCRIPTS_DIR)
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from mutation_test import (  # noqa: E402
    PytestOutcome,
    PytestTestResult,
    classify_result,
)


def _mutation(expected_failure: str = "intended_assertion") -> dict:
    return {"expected_failure": expected_failure}


def _outcome(
    exit_code: int = 1,
    collection_ok: bool = True,
    setup_ok: bool = True,
    teardown_ok: bool = True,
    interrupted: bool = False,
    usage_error: bool = False,
    internal_error: bool = False,
    no_tests_collected: bool = False,
    tests: list[PytestTestResult] | None = None,
    intended_nodeid: str | None = None,
    intended_result: PytestTestResult | None = None,
    raw_stdout: str = "",
    raw_stderr: str = "",
) -> PytestOutcome:
    return PytestOutcome(
        exit_code=exit_code,
        collection_ok=collection_ok,
        setup_ok=setup_ok,
        teardown_ok=teardown_ok,
        tests=tests or [],
        intended_test_nodeid=intended_nodeid,
        intended_test_result=intended_result,
        interrupted=interrupted,
        usage_error=usage_error,
        internal_error=internal_error,
        no_tests_collected=no_tests_collected,
        raw_stdout=raw_stdout,
        raw_stderr=raw_stderr,
    )


def _failed_test(
    nodeid: str = "tests/foo.py::test_bar",
    failure_message: str = "AssertionError: intended invariant failed",
    failure_type: str = "AssertionError",
) -> PytestTestResult:
    return PytestTestResult(
        nodeid=nodeid,
        outcome="failed",
        failure_message=failure_message,
        failure_type=failure_type,
    )


def _passed_test(nodeid: str = "tests/foo.py::test_bar") -> PytestTestResult:
    return PytestTestResult(nodeid=nodeid, outcome="passed")


def _skipped_test(nodeid: str = "tests/foo.py::test_bar") -> PytestTestResult:
    return PytestTestResult(nodeid=nodeid, outcome="skipped")


def _error_test(
    nodeid: str = "tests/foo.py::test_bar",
    setup_error: str | None = None,
    teardown_error: str | None = None,
) -> PytestTestResult:
    return PytestTestResult(
        nodeid=nodeid,
        outcome="error",
        setup_error=setup_error,
        teardown_error=teardown_error,
    )


# ---------------------------------------------------------------------------
# Five reproduced false-positive cases (must NOT be KILLED)
# ---------------------------------------------------------------------------

def test_collection_failure_mentioning_schema_is_error():
    """Collection failure mentioning 'schema' must be ERROR, not KILLED."""
    outcome = _outcome(
        exit_code=2,
        collection_ok=False,
        raw_stderr="ERROR: No module named 'schema'\n",
    )
    classification, reason = classify_result(_mutation("schema"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_invalid_test_selector_containing_hostname_is_error():
    """Invalid selector containing 'hostname' must be ERROR, not KILLED."""
    outcome = _outcome(
        exit_code=4,
        usage_error=True,
        collection_ok=False,
        raw_stderr="ERROR: file or directory not found: tests/hostname_test.py\n",
    )
    classification, reason = classify_result(_mutation("hostname"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_unrelated_assertion_failure_with_hostname_test_name_is_error():
    """Unrelated assertion failure mentioning hostname must be ERROR when
    the expected invariant identifier is specific ('expected_hostname')
    and does not match the generic word 'hostname' in an unrelated
    assertion message."""
    outcome = _outcome(
        exit_code=1,
        tests=[
            PytestTestResult(
                nodeid="tests/...::test_doctor_validates_hostname_identity",
                outcome="failed",
                failure_message=(
                    "AssertionError: unrelated assertion about hostname"
                ),
                failure_type="AssertionError",
            )
        ],
        intended_nodeid="tests/...::test_doctor_validates_hostname_identity",
        intended_result=PytestTestResult(
            nodeid="tests/...::test_doctor_validates_hostname_identity",
            outcome="failed",
            failure_message=(
                "AssertionError: unrelated assertion about hostname"
            ),
            failure_type="AssertionError",
        ),
    )
    # "expected_hostname" is NOT in "unrelated assertion about hostname"
    classification, reason = classify_result(_mutation("expected_hostname"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_unrelated_assertion_exception_is_error():
    """Unrelated AssertionError must be ERROR when the expected invariant
    identifier is specific ('report expired') and does not match the
    generic word 'fresh' in an unrelated assertion message."""
    outcome = _outcome(
        exit_code=1,
        tests=[
            PytestTestResult(
                nodeid="tests/...::test_unrelated",
                outcome="failed",
                failure_message=(
                    "AssertionError: fresh check failed for unrelated reason"
                ),
                failure_type="AssertionError",
            )
        ],
        intended_nodeid="tests/...::test_unrelated",
        intended_result=PytestTestResult(
            nodeid="tests/...::test_unrelated",
            outcome="failed",
            failure_message=(
                "AssertionError: fresh check failed for unrelated reason"
            ),
            failure_type="AssertionError",
        ),
    )
    # "report expired" is NOT in "fresh check failed for unrelated reason"
    classification, reason = classify_result(
        _mutation("report expired"), outcome
    )
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_interrupted_subprocess_mentioning_freshness_is_error():
    """Interrupted subprocess mentioning freshness must be ERROR."""
    outcome = _outcome(
        exit_code=-9,
        interrupted=True,
        raw_stdout="...freshness check interrupted...\n",
    )
    classification, reason = classify_result(_mutation("fresh"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


# ---------------------------------------------------------------------------
# Additional negative controls
# ---------------------------------------------------------------------------

def test_pytest_usage_error_containing_keyword_is_error():
    """Pytest usage error containing an expected keyword is ERROR."""
    outcome = _outcome(
        exit_code=4,
        usage_error=True,
        collection_ok=False,
        raw_stderr="ERROR: unknown option: --freshness\n",
    )
    classification, reason = classify_result(_mutation("freshness"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_pytest_internal_error_containing_keyword_is_error():
    """Pytest internal error containing an expected keyword is ERROR."""
    outcome = _outcome(
        exit_code=3,
        internal_error=True,
        raw_stderr="InternalError: something went wrong with freshness\n",
    )
    classification, reason = classify_result(_mutation("freshness"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_no_tests_collected_is_error():
    """No tests collected must be ERROR, not KILLED."""
    outcome = _outcome(
        exit_code=5,
        no_tests_collected=True,
        collection_ok=False,
    )
    classification, reason = classify_result(_mutation("anything"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_collection_failure_containing_intended_test_name_is_error():
    """Collection failure mentioning the intended test name is ERROR."""
    outcome = _outcome(
        exit_code=2,
        collection_ok=False,
        raw_stderr=(
            "ERROR: tests/unit/test_agent_worker_doctor.py::"
            "FreshnessTests::test_expired_report_is_rejected - "
            "ImportError: cannot import name\n"
        ),
    )
    classification, reason = classify_result(_mutation("expired_report"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_setup_failure_containing_assertion_id_is_error():
    """Setup failure containing the intended assertion identifier is ERROR."""
    outcome = _outcome(
        exit_code=1,
        setup_ok=False,
        tests=[
            _error_test(
                nodeid="tests/...::test_expired_report_is_rejected",
                setup_error="AssertionError: fresh",
            )
        ],
        intended_nodeid="tests/...::test_expired_report_is_rejected",
        intended_result=_error_test(
            nodeid="tests/...::test_expired_report_is_rejected",
            setup_error="AssertionError: fresh",
        ),
    )
    classification, reason = classify_result(_mutation("fresh"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_teardown_failure_containing_assertion_id_is_error():
    """Teardown failure containing the intended assertion identifier is ERROR."""
    outcome = _outcome(
        exit_code=1,
        teardown_ok=False,
        tests=[
            _error_test(
                nodeid="tests/...::test_expired_report_is_rejected",
                teardown_error="AssertionError: expired",
            )
        ],
        intended_nodeid="tests/...::test_expired_report_is_rejected",
        intended_result=_error_test(
            nodeid="tests/...::test_expired_report_is_rejected",
            teardown_error="AssertionError: expired",
        ),
    )
    classification, reason = classify_result(_mutation("expired"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_skipped_target_test_is_not_killed():
    """A skipped target test must not be KILLED."""
    outcome = _outcome(
        exit_code=0,
        tests=[_skipped_test()],
        intended_nodeid="tests/...::test_expired_report_is_rejected",
        intended_result=_skipped_test(),
    )
    classification, reason = classify_result(_mutation("fresh"), outcome)
    assert classification != "KILLED", f"Expected not-KILLED, got {classification}: {reason}"


def test_unexpected_exception_during_intended_test_is_error():
    """Unexpected exception during the intended test is ERROR, not KILLED."""
    outcome = _outcome(
        exit_code=1,
        tests=[
            PytestTestResult(
                nodeid="tests/...::test_expired_report_is_rejected",
                outcome="failed",
                failure_message="RuntimeError: unexpected crash",
                failure_type="RuntimeError",
            )
        ],
        intended_nodeid="tests/...::test_expired_report_is_rejected",
        intended_result=PytestTestResult(
            nodeid="tests/...::test_expired_report_is_rejected",
            outcome="failed",
            failure_message="RuntimeError: unexpected crash",
            failure_type="RuntimeError",
        ),
    )
    classification, reason = classify_result(_mutation("fresh"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_failure_in_different_test_is_error():
    """Failure in a different test must be ERROR, not KILLED."""
    outcome = _outcome(
        exit_code=1,
        tests=[
            PytestTestResult(
                nodeid="tests/...::test_unrelated_test",
                outcome="failed",
                failure_message="AssertionError: fresh",
                failure_type="AssertionError",
            )
        ],
        intended_nodeid="tests/...::test_expired_report_is_rejected",
        intended_result=None,
    )
    classification, reason = classify_result(_mutation("fresh"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_unrelated_assertion_in_intended_test_is_error():
    """Failure at an unrelated assertion in the intended test is ERROR."""
    outcome = _outcome(
        exit_code=1,
        tests=[
            PytestTestResult(
                nodeid="tests/...::test_expired_report_is_rejected",
                outcome="failed",
                failure_message="AssertionError: something else entirely",
                failure_type="AssertionError",
            )
        ],
        intended_nodeid="tests/...::test_expired_report_is_rejected",
        intended_result=PytestTestResult(
            nodeid="tests/...::test_expired_report_is_rejected",
            outcome="failed",
            failure_message="AssertionError: something else entirely",
            failure_type="AssertionError",
        ),
    )
    classification, reason = classify_result(_mutation("fresh"), outcome)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


# ---------------------------------------------------------------------------
# Positive controls: genuine intended behavioural failure is KILLED
# ---------------------------------------------------------------------------

def test_intended_assertion_failure_is_killed():
    """A genuine intended assertion failure must be KILLED."""
    outcome = _outcome(
        exit_code=1,
        tests=[
            PytestTestResult(
                nodeid=(
                    "tests/integration/test_agent_worker_integration.py::"
                    "TestDoctorDirect::test_doctor_validates_invocation_id"
                ),
                outcome="failed",
                failure_message="AssertionError: invocation_id not bound",
                failure_type="AssertionError",
            )
        ],
        intended_nodeid=(
            "tests/integration/test_agent_worker_integration.py::"
            "TestDoctorDirect::test_doctor_validates_invocation_id"
        ),
        intended_result=PytestTestResult(
            nodeid=(
                "tests/integration/test_agent_worker_integration.py::"
                "TestDoctorDirect::test_doctor_validates_invocation_id"
            ),
            outcome="failed",
            failure_message="AssertionError: invocation_id not bound",
            failure_type="AssertionError",
        ),
    )
    classification, reason = classify_result(_mutation("invocation_id"), outcome)
    assert classification == "KILLED", f"Expected KILLED, got {classification}: {reason}"


def test_intended_assertion_failure_in_stderr_is_killed():
    """A genuine intended assertion failure in stderr is KILLED."""
    # When using structured outcomes, stderr content doesn't matter;
    # the junitxml failure message is the authority.
    outcome = _outcome(
        exit_code=1,
        tests=[
            PytestTestResult(
                nodeid="tests/foo.py::test_schema",
                outcome="failed",
                failure_message="AssertionError: expected rc=3 for schema rejection, got 1",
                failure_type="AssertionError",
            )
        ],
        intended_nodeid="tests/foo.py::test_schema",
        intended_result=PytestTestResult(
            nodeid="tests/foo.py::test_schema",
            outcome="failed",
            failure_message="AssertionError: expected rc=3 for schema rejection, got 1",
            failure_type="AssertionError",
        ),
        raw_stderr=(
            "AssertionError: expected rc=3 for schema rejection, got 1\n"
        ),
    )
    classification, reason = classify_result(_mutation("schema"), outcome)
    assert classification == "KILLED", f"Expected KILLED, got {classification}: {reason}"


# ---------------------------------------------------------------------------
# Negative control: passing test is SURVIVED
# ---------------------------------------------------------------------------

def test_passing_test_is_survived():
    """A surviving mutation (test passes) must be SURVIVED."""
    outcome = _outcome(
        exit_code=0,
        tests=[_passed_test()],
        intended_nodeid="tests/foo.py::test_bar",
        intended_result=_passed_test(),
    )
    classification, reason = classify_result(_mutation("anything"), outcome)
    assert classification == "SURVIVED", f"Expected SURVIVED, got {classification}: {reason}"


# ---------------------------------------------------------------------------
# Baseline failure must never produce KILLED (through orchestration path)
# ---------------------------------------------------------------------------

def test_failing_baseline_prevents_mutation_qualification():
    """A failing unmodified baseline must prevent mutation qualification.

    Tests through run_mutation_test so baseline enforcement is verified
    at the orchestration level, not merely in the standalone classifier.
    """
    from mutation_test import (  # noqa: F811
        CRITICAL_MUTATIONS,
        REPO_ROOT,
        run_mutation_test,
    )

    # Create a mutation entry whose baseline test will fail
    bad_mutation = {
        "mutation_id": "EW-99.9-failing-baseline",
        "description": "Baseline failure test",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_schema_validation",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m", "pytest",
            "tests/nonexistent/test_does_not_exist.py",
            "-q", "--tb=short",
        ],
        "expected_failure": "anything",
    }

    # Temporarily register it
    CRITICAL_MUTATIONS["EW-99.9-failing-baseline"] = bad_mutation
    try:
        result = run_mutation_test("EW-99.9-failing-baseline")
        assert result["classification"] == "INVALID", (
            f"Expected INVALID for failing baseline, got "
            f"{result['classification']}: {result['classification_reason']}"
        )
        assert not result["mutation_killed"], (
            "Failing baseline must not produce mutation_killed=True"
        )
    finally:
        del CRITICAL_MUTATIONS["EW-99.9-failing-baseline"]
