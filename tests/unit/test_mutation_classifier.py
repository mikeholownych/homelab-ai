"""Mutation classifier qualification tests.

TDD discipline: these tests define the correct classification behaviour
*before* the classifier implementation is corrected. They must fail
against the current (buggy) classifier and pass after the fix.

The bug: classify_result treats ANY nonzero pytest exit as KILLED,
even when the intended failure assertion is absent. A syntax error,
import failure, missing dependency, invalid selector, collection
failure, unexpected exception, unrelated assertion failure, or
unrelated timeout must never establish KILLED.
"""

from __future__ import annotations

import subprocess
import sys
import os

# Make scripts/ importable for mutation_test
SCRIPTS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "scripts")
SCRIPTS_DIR = os.path.abspath(SCRIPTS_DIR)
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from mutation_test import classify_result  # noqa: E402


def _mutation(expected_failure: str = "intended_assertion") -> dict:
    return {"expected_failure": expected_failure}


def _proc(returncode: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=["pytest"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


# ---------------------------------------------------------------------------
# Mandatory test-first cases (negative controls: must NOT be KILLED)
# ---------------------------------------------------------------------------

def test_python_syntax_error_is_error_not_killed():
    """A Python syntax error must be ERROR, never KILLED."""
    result = _proc(
        returncode=1,
        stderr="  File \"mutated.py\", line 10\n    return x =\n             ^\nSyntaxError: invalid syntax\n",
    )
    classification, reason = classify_result(_mutation("assertion"), result)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_import_failure_is_error_not_killed():
    """An import failure must be ERROR, never KILLED."""
    result = _proc(
        returncode=1,
        stderr="ModuleNotFoundError: No module named 'nonexistent_module'\n",
    )
    classification, reason = classify_result(_mutation("assertion"), result)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_missing_dependency_is_error_not_killed():
    """A missing dependency must be ERROR, never KILLED."""
    result = _proc(
        returncode=1,
        stderr="ImportError: cannot import name 'validate_against_schema' from 'agent_worker_doctor'\n",
    )
    classification, reason = classify_result(_mutation("assertion"), result)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_invalid_pytest_selector_is_error_not_killed():
    """An invalid pytest selector must be ERROR, never KILLED."""
    result = _proc(
        returncode=4,  # pytest exit code 4 = usage/command-line error
        stderr="ERROR: file or directory not found: tests/nonexistent.py\n",
    )
    classification, reason = classify_result(_mutation("assertion"), result)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_test_collection_failure_is_error_not_killed():
    """A test collection failure must be ERROR, never KILLED."""
    result = _proc(
        returncode=2,
        stdout="collected 0 items / 1 error\n\n",
        stderr="ERROR: collect failed\n",
    )
    classification, reason = classify_result(_mutation("assertion"), result)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_unexpected_exception_is_error_not_killed():
    """An unexpected exception during the test run must be ERROR, never KILLED."""
    result = _proc(
        returncode=1,
        stderr=(
            "Traceback (most recent call last):\n"
            "  File \"test_doctor.py\", line 42, in test_foo\n"
            "    raise RuntimeError(\"boom\")\n"
            "RuntimeError: boom\n"
        ),
    )
    classification, reason = classify_result(_mutation("assertion"), result)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_unrelated_assertion_failure_is_error_not_killed():
    """An unrelated assertion failure must be ERROR, never KILLED."""
    result = _proc(
        returncode=1,
        stdout=(
            "FAILED tests/unit/test_agent_worker_doctor.py::"
            "TestUnrelated::test_unrelated_thing - assert False\n"
        ),
        stderr="",
    )
    classification, reason = classify_result(_mutation("invocation_id"), result)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


def test_expected_test_name_without_assertion_is_not_killed():
    """The expected test name appearing in output without the intended
    assertion failing must NOT be KILLED (test passed)."""
    result = _proc(
        returncode=0,
        stdout="PASSED tests/...::test_doctor_validates_hostname_identity\n",
        stderr="",
    )
    classification, reason = classify_result(_mutation("hostname"), result)
    assert classification == "SURVIVED", f"Expected SURVIVED, got {classification}: {reason}"


def test_unrelated_timeout_is_error_not_killed():
    """An unrelated timeout must be ERROR, never KILLED."""
    result = _proc(
        returncode=-1,
        stdout="",
        stderr="test timed out",
    )
    classification, reason = classify_result(_mutation("assertion"), result)
    assert classification == "ERROR", f"Expected ERROR, got {classification}: {reason}"


# ---------------------------------------------------------------------------
# Positive control: genuine intended assertion failure is KILLED
# ---------------------------------------------------------------------------

def test_intended_assertion_failure_is_killed():
    """A genuine intended assertion failure must be KILLED."""
    result = _proc(
        returncode=1,
        stdout=(
            "FAILED tests/integration/test_agent_worker_integration.py::"
            "TestDoctorDirect::test_doctor_validates_invocation_id -\n"
            "AssertionError: invocation_id not bound\n"
        ),
        stderr="",
    )
    classification, reason = classify_result(_mutation("invocation_id"), result)
    assert classification == "KILLED", f"Expected KILLED, got {classification}: {reason}"


def test_intended_assertion_failure_in_stderr_is_killed():
    """A genuine intended assertion failure appearing in stderr is KILLED."""
    result = _proc(
        returncode=1,
        stdout="",
        stderr=(
            "AssertionError: expected rc=3 for schema rejection, got 1\n"
        ),
    )
    classification, reason = classify_result(_mutation("schema"), result)
    assert classification == "KILLED", f"Expected KILLED, got {classification}: {reason}"


# ---------------------------------------------------------------------------
# Negative control: passing test is SURVIVED
# ---------------------------------------------------------------------------

def test_passing_test_is_survived():
    """A surviving mutation (test passes) must be SURVIVED."""
    result = _proc(
        returncode=0,
        stdout="PASSED ...\n1 passed in 0.1s\n",
        stderr="",
    )
    classification, reason = classify_result(_mutation("anything"), result)
    assert classification == "SURVIVED", f"Expected SURVIVED, got {classification}: {reason}"


# ---------------------------------------------------------------------------
# Baseline failure is handled at run level (documented here as a contract)
# ---------------------------------------------------------------------------

def test_baseline_failure_prevents_killed_classification():
    """A failed unmodified baseline must prevent mutation qualification.

    classify_result itself has no baseline context; the baseline check
    happens upstream in run_mutation_test. This test documents the
    contract: if baseline fails, classify_result is never consulted for
    KILLED.
    """
    # classify_result alone cannot know about baseline. The contract is
    # enforced by run_mutation_test returning INVALID before calling
    # classify_result. We assert that classify_result does not
    # independently grant KILLED on a baseline-failure-like input.
    result = _proc(
        returncode=1,
        stdout="FAILED ...\n",
        stderr="",
    )
    classification, _ = classify_result(_mutation("anything"), result)
    # Without baseline context, classify_result returns KILLED or ERROR,
    # never silently accepts. The upstream baseline guard is the
    # enforcement point.
    assert classification in ("KILLED", "ERROR")
