"""Integration tests for the mutation classifier using real pytest subprocesses.

These tests create disposable pytest projects in temporary directories and run
them through the actual mutation execution and classification path
(run_pytest_structured + classify_result), not synthetic fixtures.

This validates that structured pytest outcome reporting correctly distinguishes
KILLED from ERROR across real-world failure modes.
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
    classify_result,
    extract_test_nodeid,
    run_pytest_structured,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
VENV_PYTHON = str(REPO_ROOT / ".venv/bin/python")


def _make_mutation(expected_failure: str = "intended_invariant") -> dict:
    return {"expected_failure": expected_failure}


def _write(path: Path, content: str) -> None:
    path.write_text(content)


# ---------------------------------------------------------------------------
# Disposable pytest project fixtures
# ---------------------------------------------------------------------------

def _create_pytest_project(tmpdir: Path, files: dict[str, str]) -> Path:
    """Create a disposable pytest project with the given files."""
    project_dir = tmpdir / "pytest_project"
    project_dir.mkdir(parents=True, exist_ok=True)
    for rel_path, content in files.items():
        target = project_dir / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        _write(target, content)
    # Add __init__.py to make it a package
    (project_dir / "__init__.py").write_text("")
    # Add conftest.py
    (project_dir / "conftest.py").write_text("")
    return project_dir


def _run_project_test(
    project_dir: Path,
    test_selector: str,
    expected_failure: str = "intended_invariant",
) -> tuple[str, str, PytestOutcome]:
    """Run a test in the project dir and return (classification, reason, outcome)."""
    test_command = [
        VENV_PYTHON,
        "-m",
        "pytest",
        test_selector,
        "-q",
        "--tb=short",
    ]
    nodeid = extract_test_nodeid(test_command)
    outcome = run_pytest_structured(test_command, project_dir, nodeid)
    classification, reason = classify_result(_make_mutation(expected_failure), outcome)
    return classification, reason, outcome


# ---------------------------------------------------------------------------
# 1. Genuine passing baseline → SURVIVED
# ---------------------------------------------------------------------------

def test_genuine_passing_baseline_is_survived():
    """A passing test in a disposable project must be SURVIVED."""
    with tempfile.TemporaryDirectory() as tmp:
        project_dir = _create_pytest_project(
            Path(tmp),
            {
                "test_baseline.py": (
                    "def test_passes():\n"
                    "    assert 1 + 1 == 2\n"
                ),
            },
        )
        classification, reason, _ = _run_project_test(
            project_dir,
            "test_baseline.py::test_passes",
            expected_failure="nothing",
        )
        assert classification == "SURVIVED", (
            f"Expected SURVIVED, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 2. Genuine intended behavioural failure → KILLED
# ---------------------------------------------------------------------------

def test_genuine_intended_failure_is_killed():
    """A test that fails on its intended assertion must be KILLED."""
    with tempfile.TemporaryDirectory() as tmp:
        project_dir = _create_pytest_project(
            Path(tmp),
            {
                "test_failure.py": (
                    "def test_invariant_check():\n"
                    "    assert False, 'intended_invariant violated'\n"
                ),
            },
        )
        classification, reason, _ = _run_project_test(
            project_dir,
            "test_failure.py::test_invariant_check",
            expected_failure="intended_invariant",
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
        project_dir = _create_pytest_project(
            Path(tmp),
            {
                "test_unrelated.py": (
                    "def test_unrelated_check():\n"
                    "    assert False, 'something completely different'\n"
                ),
            },
        )
        classification, reason, _ = _run_project_test(
            project_dir,
            "test_unrelated.py::test_unrelated_check",
            expected_failure="intended_invariant",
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
        project_dir = _create_pytest_project(
            Path(tmp),
            {
                "test_broken_import.py": (
                    "import nonexistent_module_that_does_not_exist_xyz\n"
                    "\n"
                    "def test_thing():\n"
                    "    pass\n"
                ),
            },
        )
        classification, reason, _ = _run_project_test(
            project_dir,
            "test_broken_import.py::test_thing",
            expected_failure="intended_invariant",
        )
        assert classification == "ERROR", (
            f"Expected ERROR, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 5. Syntactically invalid test → ERROR
# ---------------------------------------------------------------------------

def test_syntax_error_test_is_error():
    """A syntactically invalid test file must be ERROR, not KILLED."""
    with tempfile.TemporaryDirectory() as tmp:
        project_dir = _create_pytest_project(
            Path(tmp),
            {
                "test_syntax_error.py": (
                    "def test_broken(:\n"
                    "    pass\n"
                ),
            },
        )
        classification, reason, _ = _run_project_test(
            project_dir,
            "test_syntax_error.py::test_broken",
            expected_failure="intended_invariant",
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
        project_dir = _create_pytest_project(
            Path(tmp),
            {
                "conftest.py": (
                    "import pytest\n"
                    "\n"
                    "@pytest.fixture\n"
                    "def broken_fixture():\n"
                    "    raise RuntimeError('fixture is broken')\n"
                ),
                "test_with_fixture.py": (
                    "def test_uses_broken_fixture(broken_fixture):\n"
                    "    assert broken_fixture is not None\n"
                ),
            },
        )
        classification, reason, _ = _run_project_test(
            project_dir,
            "test_with_fixture.py::test_uses_broken_fixture",
            expected_failure="intended_invariant",
        )
        assert classification == "ERROR", (
            f"Expected ERROR, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 7. Invalid test selector → ERROR
# ---------------------------------------------------------------------------

def test_invalid_test_selector_is_error():
    """An invalid test selector must be ERROR, not KILLED."""
    with tempfile.TemporaryDirectory() as tmp:
        project_dir = _create_pytest_project(
            Path(tmp),
            {
                "test_real.py": (
                    "def test_real():\n"
                    "    pass\n"
                ),
            },
        )
        # Use a selector that doesn't match any test
        test_command = [
            VENV_PYTHON,
            "-m",
            "pytest",
            "test_nonexistent.py::test_does_not_exist",
            "-q",
            "--tb=short",
        ]
        nodeid = extract_test_nodeid(test_command)
        outcome = run_pytest_structured(test_command, project_dir, nodeid)
        classification, reason = classify_result(
            _make_mutation("intended_invariant"), outcome
        )
        assert classification == "ERROR", (
            f"Expected ERROR, got {classification}: {reason}"
        )


# ---------------------------------------------------------------------------
# 8. Mutation that doesn't affect the test → SURVIVED
# ---------------------------------------------------------------------------

def test_mutation_not_affecting_test_is_survived():
    """A mutation that doesn't cause the intended test to fail is SURVIVED."""
    with tempfile.TemporaryDirectory() as tmp:
        project_dir = _create_pytest_project(
            Path(tmp),
            {
                "test_unaffected.py": (
                    "def test_unaffected_by_mutation():\n"
                    "    assert 2 + 2 == 4\n"
                ),
            },
        )
        classification, reason, _ = _run_project_test(
            project_dir,
            "test_unaffected.py::test_unaffected_by_mutation",
            expected_failure="intended_invariant",
        )
        assert classification == "SURVIVED", (
            f"Expected SURVIVED, got {classification}: {reason}"
        )
