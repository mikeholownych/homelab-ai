"""Integration tests for the mutation classifier using real pytest subprocesses.

These tests create disposable pytest projects in temporary directories and run
them through the actual mutation execution and classification path
(run_pytest_structured + classify_result), not synthetic fixtures.

Each test creates three versions of the test file (baseline, mutant, restored)
to exercise the complete baseline → mutate → restore → verify lifecycle.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# Make scripts/ importable for mutation_test
SCRIPTS_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "scripts")
SCRIPTS_DIR = os.path.abspath(SCRIPTS_DIR)
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from mutation_test import (  # noqa: E402
    PytestOutcome,
    PytestTestResult,
    classify_result,
    extract_test_nodeid,
    run_pytest_structured,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
VENV_PYTHON = str(REPO_ROOT / ".venv/bin/python")


def _make_mutation(
    invariant_marker: str = "intended invariant",
    expected_failure_type: str = "AssertionError",
    expected_exit_code: int = 1,
    test_selector: str = "test_project.py::test_thing",
    target_file: str = "test_project.py",
    mutation_type: str = "change_assertion",
) -> dict:
    return {
        "target_file": target_file,
        "mutation_type": mutation_type,
        "test_command": [
            VENV_PYTHON,
            "-m", "pytest",
            test_selector,
            "-q", "--tb=short",
        ],
        "invariant_marker": invariant_marker,
        "expected_failure_type": expected_failure_type,
        "expected_exit_code": expected_exit_code,
    }


def _write(path: Path, content: str) -> None:
    path.write_text(content)


def _create_project(tmpdir: Path, test_content: str) -> Path:
    """Create a disposable pytest project with the given test content."""
    project_dir = tmpdir / "pytest_project"
    project_dir.mkdir(parents=True, exist_ok=True)
    test_file = project_dir / "test_project.py"
    test_file.write_text(test_content)
    (project_dir / "__init__.py").write_text("")
    (project_dir / "conftest.py").write_text("")
    return project_dir, test_file


def _run_pytest_on_project(
    project_dir: Path, test_selector: str
) -> PytestOutcome:
    """Run pytest on the project and return a structured outcome."""
    test_command = [
        VENV_PYTHON,
        "-m", "pytest",
        test_selector,
        "-q", "--tb=short",
    ]
    nodeid = extract_test_nodeid(test_command)
    return run_pytest_structured(test_command, project_dir, nodeid)


def _classify_three_way(
    baseline_content: str,
    mutant_content: str,
    restored_content: str,
    mut: dict,
    tmpdir: Path,
) -> tuple[str, str]:
    """Run baseline → mutant → restored and classify.

    Each content variant is written to the same test file path in sequence.
    """
    project_dir, test_file = _create_project(tmpdir, baseline_content)

    # Extract the test selector from the mutation's test command
    test_selector = None
    for arg in mut["test_command"]:
        if "::" in arg:
            test_selector = arg
            break
    assert test_selector is not None, "No test selector in mutation command"

    # Run baseline
    baseline = _run_pytest_on_project(project_dir, test_selector)

    # Apply mutant content
    test_file.write_text(mutant_content)
    mutant = _run_pytest_on_project(project_dir, test_selector)

    # Restore
    test_file.write_text(restored_content)
    restored = _run_pytest_on_project(project_dir, test_selector)

    classification, reason = classify_result(
        baseline, mutant, restored, mut
    )
    return classification, reason


# ---------------------------------------------------------------------------
# 1. Genuine passing baseline → SURVIVED (mutation doesn't change behaviour)
# ---------------------------------------------------------------------------

def test_genuine_passing_baseline_is_survived():
    """A passing test with a non-affecting mutation must be SURVIVED."""
    with tempfile.TemporaryDirectory() as tmp:
        passing = "def test_passes():\n    assert 1 + 1 == 2\n"
        mut = _make_mutation(
            test_selector="test_project.py::test_passes",
            invariant_marker="nothing",
        )
        classification, reason = _classify_three_way(
            passing, passing, passing, mut, Path(tmp)
        )
        assert classification == "SURVIVED", (
            f"Expected SURVIVED, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 2. Genuine intended behavioural failure → KILLED
# ---------------------------------------------------------------------------

def test_genuine_intended_failure_is_killed():
    """A test that passes in baseline but fails with intended invariant when mutated → KILLED."""
    with tempfile.TemporaryDirectory() as tmp:
        baseline_content = (
            "def test_invariant_check():\n"
            "    assert 1 + 1 == 2\n"
        )
        mutant_content = (
            f"import sys\nsys.path.insert(0, {str(REPO_ROOT)!r})\n"
            "from scripts.invariant_evidence import InvariantViolation\n"
            "def test_invariant_check():\n"
            "    raise InvariantViolation('INTENDED_INVARIANT')\n"
        )
        restored_content = baseline_content
        mut = _make_mutation(
            test_selector="test_project.py::test_invariant_check",
            invariant_marker="INTENDED_INVARIANT",
            expected_failure_type="scripts.invariant_evidence.InvariantViolation",
        )
        classification, reason = _classify_three_way(
            baseline_content, mutant_content, restored_content, mut, Path(tmp)
        )
        assert classification == "KILLED", (
            f"Expected KILLED, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 3. Unrelated assertion failure → ERROR
# ---------------------------------------------------------------------------

def test_unrelated_assertion_failure_is_error():
    """A test failing on an unrelated assertion must be ERROR, not KILLED."""
    with tempfile.TemporaryDirectory() as tmp:
        baseline_content = (
            "def test_unrelated_check():\n"
            "    assert 1 + 1 == 2\n"
        )
        mutant_content = (
            "def test_unrelated_check():\n"
            "    assert False, 'something completely different'\n"
        )
        restored_content = baseline_content
        mut = _make_mutation(
            test_selector="test_project.py::test_unrelated_check",
            invariant_marker="intended invariant",
        )
        classification, reason = _classify_three_way(
            baseline_content, mutant_content, restored_content, mut, Path(tmp)
        )
        assert classification == "ERROR", (
            f"Expected ERROR, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 4. Collecting test module with import error → ERROR
# ---------------------------------------------------------------------------

def test_import_error_collection_is_error():
    """A test module that fails to import must be ERROR, not KILLED."""
    with tempfile.TemporaryDirectory() as tmp:
        baseline_content = (
            "def test_thing():\n    pass\n"
        )
        mutant_content = (
            "import nonexistent_module_that_does_not_exist_xyz\n"
            "\n"
            "def test_thing():\n"
            "    pass\n"
        )
        restored_content = baseline_content
        mut = _make_mutation(
            test_selector="test_project.py::test_thing",
            invariant_marker="intended invariant",
        )
        classification, reason = _classify_three_way(
            baseline_content, mutant_content, restored_content, mut, Path(tmp)
        )
        assert classification == "ERROR", (
            f"Expected ERROR, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 5. Syntactically invalid test → ERROR
# ---------------------------------------------------------------------------

def test_syntax_error_test_is_error():
    """A syntactically invalid test file must be ERROR, not KILLED.

    Baseline has a valid test with the same name. Mutant introduces
    a syntax error. Restored reverts to valid.
    """
    with tempfile.TemporaryDirectory() as tmp:
        baseline_content = (
            "def test_broken():\n"
            "    pass\n"
        )
        mutant_content = (
            "def test_broken(:\n"
            "    pass\n"
        )
        restored_content = baseline_content
        mut = _make_mutation(
            test_selector="test_project.py::test_broken",
            invariant_marker="intended invariant",
        )
        classification, reason = _classify_three_way(
            baseline_content, mutant_content, restored_content, mut, Path(tmp)
        )
        assert classification == "ERROR", (
            f"Expected ERROR, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 6. Broken fixture → ERROR
# ---------------------------------------------------------------------------

def test_broken_fixture_is_error():
    """A test with a broken fixture must be ERROR, not KILLED."""
    with tempfile.TemporaryDirectory() as tmp:
        baseline_content = (
            "def test_uses_fixture():\n    assert True\n"
        )
        project_dir = Path(tmp) / "pytest_project"
        project_dir.mkdir(parents=True, exist_ok=True)
        test_file = project_dir / "test_project.py"
        test_file.write_text(baseline_content)
        (project_dir / "__init__.py").write_text("")
        (project_dir / "conftest.py").write_text("")

        # Run baseline
        test_selector = "test_project.py::test_uses_fixture"
        test_command = [
            VENV_PYTHON, "-m", "pytest",
            test_selector,
            "-q", "--tb=short",
        ]
        nodeid = extract_test_nodeid(test_command)
        baseline = run_pytest_structured(test_command, project_dir, nodeid)

        # Mutant: broken conftest
        (project_dir / "conftest.py").write_text(
            "import pytest\n"
            "\n"
            "@pytest.fixture\n"
            "def broken_fixture():\n"
            "    raise RuntimeError('fixture is broken')\n"
        )
        # Update test to use the fixture
        test_file.write_text(
            "def test_uses_fixture(broken_fixture):\n"
            "    assert broken_fixture is not None\n"
        )
        mutant = run_pytest_structured(test_command, project_dir, nodeid)

        # Restored
        test_file.write_text(baseline_content)
        (project_dir / "conftest.py").write_text("")
        restored = run_pytest_structured(test_command, project_dir, nodeid)

        mut = _make_mutation(
            test_selector=test_selector,
            invariant_marker="intended invariant",
        )
        classification, reason = classify_result(
            baseline, mutant, restored, mut
        )
        assert classification == "ERROR", (
            f"Expected ERROR, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 7. Invalid test selector → ERROR
# ---------------------------------------------------------------------------

def test_invalid_test_selector_is_error():
    """An invalid test selector cannot establish KILLED.

    With an invalid selector, the baseline itself cannot run, so the
    result is BLOCKED (not KILLED). This is correct Nexus semantics:
    a mutation cannot be qualified if the baseline cannot execute.
    """
    with tempfile.TemporaryDirectory() as tmp:
        baseline_content = (
            "def test_real():\n    assert True\n"
        )
        mut = _make_mutation(
            test_selector="test_nonexistent.py::test_does_not_exist",
            invariant_marker="intended invariant",
        )
        classification, reason = _classify_three_way(
            baseline_content, baseline_content, baseline_content, mut, Path(tmp)
        )
        assert classification == "BLOCKED", (
            f"Expected BLOCKED for invalid selector, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 8. Mutation that doesn't affect the test → SURVIVED
# ---------------------------------------------------------------------------

def test_mutation_not_affecting_test_is_survived():
    """A mutation that doesn't cause the intended test to fail is SURVIVED."""
    with tempfile.TemporaryDirectory() as tmp:
        baseline_content = (
            "def test_unaffected_by_mutation():\n"
            "    assert 2 + 2 == 4\n"
        )
        mut = _make_mutation(
            test_selector="test_project.py::test_unaffected_by_mutation",
            invariant_marker="intended invariant",
        )
        classification, reason = _classify_three_way(
            baseline_content, baseline_content, baseline_content, mut, Path(tmp)
        )
        assert classification == "SURVIVED", (
            f"Expected SURVIVED, got {classification}: {reason}"
        )
