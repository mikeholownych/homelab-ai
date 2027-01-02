#!/usr/bin/env python3
"""Targeted mutation testing harness for Homelab-AI safety-critical behaviour.

This module implements targeted mutation testing as required by the permanent
engineering requirement in AGENTS.md section 10.

Design principles:
- Each mutation executes in an isolated git worktree snapshot (never modifies
  the active development worktree).
- Each mutation starts from a clean, verified baseline (HEAD + working-tree
  changes).
- Mutations are classified as KILLED/SURVIVED/INVALID/ERROR/EQUIVALENT/BLOCKED.
- A mutation is KILLED ONLY when the baseline passes AND the mutated test
  fails.
- Interrupts, timeouts, and concurrent executions cannot corrupt the primary
  repository.
- Harness self-tests demonstrate isolation, restoration, and classification
  correctness.

Usage:
    python3 scripts/mutation_test.py --list-mutations
    python3 scripts/mutation_test.py --run-mutation <mutation_id>
    python3 scripts/mutation_test.py --run-critical
    python3 scripts/mutation_test.py --report <report_file>
    python3 scripts/mutation_test.py --self-test
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass
class PytestTestResult:
    """Structured result for a single pytest test node."""

    nodeid: str
    outcome: str  # "passed", "failed", "error", "skipped"
    failure_message: str | None = None
    failure_type: str | None = None
    setup_error: str | None = None
    teardown_error: str | None = None
    invariant_id: str | None = None
    failure_phase: str | None = None
    invariant_nodeid: str | None = None
    exception_type: str | None = None


@dataclass
class PytestOutcome:
    """Structured outcome of a pytest run, parsed from --junitxml output.

    Raw stdout/stderr are retained for diagnostics but are never used as
    the sole authority for KILLED classification.
    """

    exit_code: int
    collection_ok: bool
    setup_ok: bool
    teardown_ok: bool
    tests: list[PytestTestResult] = field(default_factory=list)
    intended_test_nodeid: str | None = None
    intended_test_result: PytestTestResult | None = None
    interrupted: bool = False
    usage_error: bool = False
    internal_error: bool = False
    no_tests_collected: bool = False
    raw_stdout: str = ""
    raw_stderr: str = ""

    @property
    def intended_test_executed(self) -> bool:
        """Whether the intended test node appeared in the results."""
        return self.intended_test_result is not None

    @property
    def intended_test_failed_in_execution(self) -> bool:
        """Whether the intended test failed during its behavioural phase.

        Excludes setup and teardown errors, which are infrastructure
        failures, not behavioural failures detected by the mutation.
        """
        result = self.intended_test_result
        if result is None:
            return False
        if result.outcome != "failed":
            return False
        # A failure during setup or teardown is not a behavioural test failure.
        if result.setup_error or result.teardown_error:
            return False
        return True


def extract_test_nodeid(test_command: list[str]) -> str | None:
    """Extract the intended pytest test node ID from a test command.

    The node ID is the argument containing '::' (e.g.
    tests/unit/test_foo.py::TestClass::test_method). Returns None if no
    such argument is found.
    """
    for arg in test_command:
        if "::" in arg:
            return arg
    return None


def normalize_nodeid(nodeid: str) -> str:
    """Normalize a pytest node ID for cross-format comparison.

    Converts command-line format (tests/path/to/file.py::Class::test)
    to junitxml format (tests.path.to.file.Class::test) so that node IDs
    from different sources can be compared.
    """
    parts = nodeid.split("::")
    if len(parts) >= 3:
        # Command-line format: path::ClassName::test_method[::...]
        path_part = parts[0].replace("/", ".").replace(".py", "")
        class_and_test = "::".join(parts[1:])
        return f"{path_part}.{class_and_test}"
    elif len(parts) == 2:
        # Junitxml format: path.to.file.ClassName::test_method
        path_part = parts[0].replace("/", ".").replace(".py", "")
        return f"{path_part}::{parts[1]}"
    else:
        # No :: separator
        return nodeid.replace("/", ".").replace(".py", "")


def nodeids_match(a: str, b: str) -> bool:
    """Compare two node IDs in potentially different formats."""
    return normalize_nodeid(a) == normalize_nodeid(b)


def run_isolated_process(cmd: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess:
    """Run through a dedicated Linux subreaper, including detached descendants."""
    env = os.environ.copy()
    for name in ("PYTHONPATH", "PYTHONHOME", "PYTHONPYCACHEPREFIX", "PYTHONOPTIMIZE",
                 "PYTHONINSPECT", "PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
        env.pop(name, None)
    env["PYTHONNOUSERSITE"] = "1"
    # Restored source may share a timestamp and size with the mutant.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if "scripts.pytest_invariant_plugin" in cmd:
        plugin_root = cwd if (cwd / "scripts/pytest_invariant_plugin.py").is_file() else REPO_ROOT
        env["PYTHONPATH"] = str(plugin_root)
    supervisor = cwd / "scripts/mutation_supervisor.py"
    if not supervisor.is_file():
        supervisor = REPO_ROOT / "scripts/mutation_supervisor.py"
    # Pytest rotates numbered temporary directories under its base root.
    # Give each invocation its own root so concurrent runs cannot remove
    # another invocation's fixtures.
    with tempfile.TemporaryDirectory(prefix="mutation-pytest-") as pytest_root:
        env["PYTEST_DEBUG_TEMPROOT"] = pytest_root
        proc = subprocess.Popen([sys.executable, "-I", "-B", str(supervisor), str(timeout), *cmd],
                                cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, start_new_session=True, env=env)
        try:
            stdout, stderr = proc.communicate(timeout=timeout + 15)
            if proc.returncode == 124:
                raise subprocess.TimeoutExpired(cmd, timeout, stdout, stderr)
            return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=12)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()


def require_clean_status(root: Path) -> None:
    entries = subprocess.check_output(["git", "ls-files", "-v", "-z"], cwd=root, text=True)
    if any(entry[0].islower() or entry[0] == "S" for entry in entries.split("\0") if entry):
        raise RuntimeError("Qualification forbids hidden tracked worktree changes")
    status = subprocess.check_output(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"], cwd=root, text=True
    )
    if status:
        raise RuntimeError("Qualification requires a clean committed source tree")


def require_clean_source(root: Path) -> str:
    """Only qualify the exact committed snapshot used by git worktree."""
    require_clean_status(root)
    revision = subprocess.check_output(
        ["git", "rev-parse", "--verify", "HEAD^{commit}"], cwd=root, text=True
    ).strip()
    require_clean_status(root)
    after = subprocess.check_output(
        ["git", "rev-parse", "--verify", "HEAD^{commit}"], cwd=root, text=True
    ).strip()
    if revision != after:
        raise RuntimeError("Qualification requires a clean committed source tree")
    return revision


def dependency_binding(revision: str) -> dict[str, Any]:
    """Bind the tested tree and the interpreter environment used by all phases."""
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("A full immutable commit ID is required")
    inputs = {}
    for path in ("requirements.txt", "requirements-quality.lock", "requirements.yml", "ansible.cfg"):
        data = subprocess.check_output(["git", "show", f"{revision}:{path}"], cwd=REPO_ROOT)
        inputs[path] = hashlib.sha256(data).hexdigest()
    packages = sorted((d.metadata["Name"].lower(), d.version)
                      for d in importlib.metadata.distributions() if d.metadata["Name"])
    return {
        "tree": subprocess.check_output(
            ["git", "rev-parse", f"{revision}^{{tree}}"], cwd=REPO_ROOT, text=True
        ).strip(),
        "inputs": inputs,
        "python": sys.version,
        "interpreter_sha256": hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest(),
        "packages_sha256": hashlib.sha256(json.dumps(packages).encode()).hexdigest(),
    }


def run_pytest_structured(
    test_command: list[str],
    cwd: Path,
    intended_nodeid: str | None = None,
) -> PytestOutcome:
    """Run pytest with --junitxml and return a structured PytestOutcome.

    The junitxml file provides structured test outcomes (passed/failed/
    error/skipped per test node) so that KILLED classification requires
    evidence that the intended test node executed and failed during its
    behavioural execution phase, not merely a keyword match in raw output.
    """
    junit_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            suffix=".xml", delete=False, mode="w"
        ) as f:
            junit_path = f.name

        cmd = list(test_command) + ["-p", "scripts.pytest_invariant_plugin", "--junitxml", junit_path]

        try:
            proc = run_isolated_process(cmd, cwd, timeout=120)
        except subprocess.TimeoutExpired:
            return PytestOutcome(
                exit_code=-1,
                collection_ok=False,
                setup_ok=False,
                teardown_ok=False,
                interrupted=True,
                raw_stdout="",
                raw_stderr="test timed out",
            )

        # Parse junitxml for structured outcomes.
        tests: list[PytestTestResult] = []
        collection_ok = True
        setup_ok = True
        teardown_ok = True
        intended_result: PytestTestResult | None = None

        try:
            tree = ET.parse(junit_path)
            root = tree.getroot()

            for testsuite in root.findall("testsuite"):
                for testcase in testsuite.findall("testcase"):
                    nodeid = testcase.get("name", "")
                    classname = testcase.get("classname", "")
                    if classname and "::" not in nodeid:
                        nodeid = f"{classname}::{nodeid}"

                    outcome = "passed"
                    failure_message: str | None = None
                    failure_type: str | None = None
                    setup_error: str | None = None
                    teardown_error: str | None = None

                    failure = testcase.find("failure")
                    error = testcase.find("error")
                    skipped = testcase.find("skipped")

                    if error is not None:
                        outcome = "error"
                        setup_ok = False
                        teardown_ok = False
                        failure_message = error.get("message", "")
                    elif failure is not None:
                        outcome = "failed"
                        failure_message = failure.get("message")
                        failure_type = failure.get("type")
                    elif error is not None:
                        outcome = "error"
                        error_message = error.get("message", "")
                        error_text = (error.text or "").lower()
                        combined = (error_message + " " + error_text).lower()
                        if "setup" in combined:
                            setup_error = error_message
                            setup_ok = False
                        elif "teardown" in combined:
                            teardown_error = error_message
                            teardown_ok = False
                        else:
                            failure_message = error_message
                    elif skipped is not None:
                        outcome = "skipped"

                    props = {p.get("name"): p.get("value") for p in testcase.findall("./properties/property")}
                    result = PytestTestResult(
                        nodeid=nodeid,
                        outcome=outcome,
                        failure_message=failure_message,
                        failure_type=failure_type,
                        setup_error=setup_error,
                        teardown_error=teardown_error,
                        invariant_id=props.get("qualification.invariant_id"),
                        failure_phase=props.get("qualification.phase"),
                        invariant_nodeid=props.get("qualification.nodeid"),
                        exception_type=props.get("qualification.exception"),
                    )
                    tests.append(result)

                    if intended_nodeid and nodeids_match(nodeid, intended_nodeid):
                        intended_result = result

        except ET.ParseError:
            collection_ok = False

        # Pytest exit code semantics:
        # 0 = all passed, 1 = test failures, 2 = collection errors,
        # 3 = internal error, 4 = usage error, 5 = no tests collected
        rc = proc.returncode
        usage_error = rc == 4
        internal_error = rc == 3
        no_tests_collected = rc == 5
        if rc == 2:
            collection_ok = False

        return PytestOutcome(
            exit_code=rc,
            collection_ok=collection_ok,
            setup_ok=setup_ok,
            teardown_ok=teardown_ok,
            tests=tests,
            intended_test_nodeid=intended_nodeid,
            intended_test_result=intended_result,
            interrupted=rc < 0 or 128 <= rc <= 192,
            usage_error=usage_error,
            internal_error=internal_error,
            no_tests_collected=no_tests_collected,
            raw_stdout=proc.stdout,
            raw_stderr=proc.stderr,
        )
    finally:
        if junit_path is not None:
            try:
                os.unlink(junit_path)
            except OSError:
                pass

# Critical mutations that must be detected by the test suite.
# Each mutation binds:
#   id             - stable mutation identity
#   description    - human-readable description
#   target_file    - production file under mutation
#   mutation_type  - how the mutation is applied
#   mutation_value - optional value for the mutation
#   test_command   - exact pytest invocation for the targeted test
#   invariant_marker - exact first line of the assertion error message
#                      produced when the mutation is active (unique invariant)
#   expected_failure_type - expected exception type (e.g. "AssertionError")
#   expected_exit_code  - expected process exit code for a killed mutation
CRITICAL_MUTATIONS = {
    # EWR3-07 #1: Remove schema validation from doctor script
    "EW-02.1-schema-validation": {
        "description": "Remove schema validation from doctor script",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_schema_validation",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_schema_validation_rejects_invalid_schema",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_SCHEMA",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #2: Remove freshness check (always return fresh)
    "EW-02.2-freshness-check": {
        "description": "Always accept freshness regardless of timestamps",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_freshness_check",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/unit/test_agent_worker_doctor.py::FreshnessTests::test_expired_report_is_rejected",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_EXPIRED",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #3: Remove invocation ID binding
    "EW-02.3-invocation-binding": {
        "description": "Remove invocation_id from doctor output",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_invocation_id_field",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_invocation_id",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_INVOCATION",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #4: Permit stale evidence reuse
    "EW-02.4-stale-evidence": {
        "description": "Remove staleness check so old reports are accepted",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_staleness_check",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/unit/test_agent_worker_doctor.py::FreshnessTests::test_expired_report_is_rejected",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_EXPIRED",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #5: Bypass diagnostic execution failure handling
    "EW-02.8-exit-codes": {
        "description": "Accept diagnostic failure (rc=1) as readiness success",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_readiness_acceptance",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_rejects_diagnostic_failure",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_DIAGNOSTIC",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #6: Restore incorrect SSH version invocation
    "EW-02.7-ssh-version": {
        "description": "Revert ssh version check to --version (which fails)",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_function",
        "mutation_value": "version_flags_for_tool ssh returns --version instead of -V",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/unit/test_agent_worker_doctor.py::ToolVersionTests::test_ssh_uses_minus_v_not_dash_version",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_SSH_VERSION",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #7: Remove protected-host fencing
    "EW-02.5-protected-host": {
        "description": "Remove inference host fencing from Ansible role tasks",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "remove_fencing",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestProtectedOverlappingHosts::test_inference_host_is_rejected",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_PROTECTED_HOST",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #8: Remove enrollment opt-in
    "EW-02.6-enrollment-optin": {
        "description": "Remove environment=lab requirement from enrollment contract",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "remove_enrollment_optin",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestExplicitEnvironment::test_production_environment_is_rejected",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_ENROLLMENT",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #9: Permit incorrect hostname to pass readiness
    "EW-02.9-hostname-bypass": {
        "description": "Accept any hostname in doctor hostname check",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_hostname_check",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_hostname_identity",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_HOSTNAME",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #10: Permit resource threshold override to pass
    "EW-02.10-resource-threshold": {
        "description": "Accept resources below minimum in doctor resource check",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_resource_check",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_resource_threshold_override_is_negative_readiness",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_RESOURCE",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #11: Permit mandatory skipped checks to establish qualification
    "EW-02.11-mandatory-skip": {
        "description": "Treat mandatory skipped checks as passing in qualification",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "mandatory_skip_pass",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/unit/test_agent_worker_doctor.py::ReadinessQualificationTests::test_skip_on_mandatory_check_blocks_qualification",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_MANDATORY_SKIP",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # EWR3-07 #12: Remove observed identity checks
    "EW-02.10-hostname-identity": {
        "description": "Remove expected_hostname check from doctor",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_hostname_check",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_hostname_identity",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "EW02_HOSTNAME",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # CTL-01: Bypass controller-side report schema validation
    "CTL-01-controller-schema-validation": {
        "description": "Disable controller-side schema validation of worker doctor evidence",
        "target_file": "roles/agent_worker/files/validate_doctor_report_controller.py",
        "mutation_type": "remove_controller_schema_validation",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerSchemaValidation::test_controller_rejects_invalid_evidence",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "CTL01_SCHEMA",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # CTL-02: Bypass controller freshness enforcement (trust worker's fresh field)
    "CTL-02-freshness-enforcement": {
        "description": "Bypass controller freshness enforcement - trust worker's self-declared fresh field",
        "target_file": "roles/agent_worker/files/validate_doctor_freshness_controller.py",
        "mutation_type": "remove_controller_freshness_validation",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerFreshnessValidation::test_controller_rejects_at_expiration_boundary",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "CTL02_FRESHNESS",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # CTL-03: Bypass controller invocation identity comparison
    "CTL-03-invocation-binding": {
        "description": "Disable controller invocation identity comparison - accept any invocation ID",
        "target_file": "roles/agent_worker/files/validate_doctor_invocation_controller.py",
        "mutation_type": "remove_controller_invocation_validation",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerInvocationValidation::test_controller_rejects_incorrect_invocation_id",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "CTL03_INVOCATION",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # CTL-04: Bypass controller worker identity comparison
    "CTL-04-identity-binding": {
        "description": "Disable controller worker identity comparison - accept any hostname",
        "target_file": "roles/agent_worker/files/validate_doctor_identity_controller.py",
        "mutation_type": "remove_controller_identity_validation",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerIdentityValidation::test_controller_rejects_hostname_mismatch",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "CTL04_IDENTITY",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # CTL-05: Reuse evidence from prior invocation (replay protection bypass)
    "CTL-05-replay-protection": {
        "description": "Bypass controller replay protection - accept evidence from prior invocation",
        "target_file": "roles/agent_worker/files/validate_doctor_invocation_controller.py",
        "mutation_type": "remove_controller_replay_protection",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerReplayProtection::test_controller_rejects_evidence_from_previous_invocation",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "CTL05_REPLAY",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    # CTL-06: Suppress diagnostic execution failure (orchestration gating bypass)
    "CTL-06-orchestration-gating": {
        "description": "Bypass controller orchestration gating - suppress diagnostic execution failure",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "remove_orchestration_failure_gating",
        "test_command": [
            sys.executable,
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_controller_rejects_diagnostic_execution_failure",
            "-q",
            "--tb=short",
        ],
        "invariant_marker": "CTL06_DIAGNOSTIC_RC_REJECTED",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    "CTL-schema-orchestration": {
        "description": "Bypass schema result in the production role",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "bypass_schema_orchestration",
        "test_command": [sys.executable, "-m", "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_schema_boundary",
            "-q", "--tb=short"],
        "invariant_marker": "CTL_SCHEMA_ORCHESTRATION",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    "CTL-freshness-orchestration": {
        "description": "Bypass freshness result in the production role",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "bypass_freshness_orchestration",
        "test_command": [sys.executable, "-m", "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_freshness_boundary",
            "-q", "--tb=short"],
        "invariant_marker": "CTL_FRESHNESS_ORCHESTRATION",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    "CTL-invocation-orchestration": {
        "description": "Bypass invocation result in the production role",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "bypass_invocation_orchestration",
        "test_command": [sys.executable, "-m", "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_invocation_boundary",
            "-q", "--tb=short"],
        "invariant_marker": "CTL_INVOCATION_ORCHESTRATION",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
    "CTL-identity-orchestration": {
        "description": "Bypass identity result in the production role",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "bypass_identity_orchestration",
        "test_command": [sys.executable, "-m", "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_identity_boundary",
            "-q", "--tb=short"],
        "invariant_marker": "CTL_IDENTITY_ORCHESTRATION",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    },
}


# Specification-only mutations. Each is bound to a behavioral contract test.
_CONTRACT_MUTATIONS = [
    ("canonical.py", 'sorted(v, key=lambda k: k.encode("utf-16-be", errors="strict"))', 'sorted(v)', "sort", "EC_CANON_SORT"),
    ("canonical.py", 'hashlib.sha256(canonical(value))', 'hashlib.sha256(b"")', "digest", "EC_DIGEST"),
    ("../schemas/ec1/submit-job.schema.json", '"limits",', '', "required_security", "EC_REQUIRED_LIMITS"),
    ("../schemas/ec1/submit-job.schema.json", '\n  "additionalProperties": false\n}', '\n  "additionalProperties": true\n}', "unknown_security", "EC_UNKNOWN_FIELD"),
    ("../schemas/ec1/submit-job.schema.json", '"max_pids": {\n          "type": "integer",\n          "minimum": 1', '"max_pids": {\n          "type": "integer",\n          "minimum": 0', "constraint", "EC_LIMIT_BOUND"),
    ("qualify.py", '"submit_job": "submit-job"', '"submit_job": "query-status"', "mapping", "EC_MAPPING"),
    ("../schemas/ec1/protocol-envelope.schema.json", '"write_artifact", "verify_receipt"',
     '"write_artifact", "fetch_receipt"', "envelope_mapping", "EC_ENVELOPE_MAPPING"),
    ("../schemas/ec1/fixtures/replayed_lease.json", '"category": "replayed_lease"', '"category": "expired_lease"', "scenarios", "EC_REPLAY_SCENARIO"),
    ("rules.py", "if supplied_identity != bound_identity:", "if False:", "cancellation_fence", "EC_CANCEL_FENCE"),
    ("rules.py", 'if event["sequence"] != expected_sequence:', "if False:", "event_chain", "EC_EVENT_CHAIN"),
    ("rules.py", "and len(data) == size", "and True", "artifact_integrity", "EC_ARTIFACT_INTEGRITY"),
    ("rules.py", "and not consumed", "and True", "consumed_lease", "EC_LEASE_CONSUMED"),
    ("rules.py", "supplied_epoch == current_epoch", "True", "stale_epoch", "EC_STALE_EPOCH"),
    ("../schemas/ec1/artifact-receipt.schema.json", '        "artifact_id",\n        "transfer_token"',
     '        "artifact_id"', "artifact_token", "EC_ARTIFACT_TOKEN"),
    ("rules.py", "now < expires_at", "now <= expires_at", "lease", "EC_LEASE_FENCE"),
    ("rules.py", 'else "conflict"', 'else "cached"', "idempotency", "EC_IDEMPOTENCY"),
    ("rules.py", 'def cancellation_result(state, cancel_won):\n    if state in {"completed", "failed", "cancelled"}:',
     'def cancellation_result(state, cancel_won):\n    if False:', "cancel", "EC_CANCEL_ORDER"),
    ("rules.py", 'def retry_after_missing_history():\n    return "effects_unknown"', 'def retry_after_missing_history():\n    return "new"', "unknown_effects", "EC_UNKNOWN_EFFECTS"),
]
for filename, old, new, test, invariant in _CONTRACT_MUTATIONS:
    target = ("schemas/ec1/" + filename.removeprefix("../schemas/ec1/")
              if filename.startswith("../schemas/ec1/") else "tools/ec1/" + filename)
    CRITICAL_MUTATIONS["EC-" + test] = {
        "description": "Contract invariant " + invariant,
        "target_file": target,
        "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/unit/test_ec1_contract.py::test_" + test + "_invariant",
                         "-q", "--tb=short"],
        "invariant_marker": invariant,
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }


# Behavioural provider and workflow boundaries.
for name, target, old, new, test, invariant, test_file in [
    ("provider-identity", "tools/ec1/provider.py",
     'request["worker_id"] != principal.worker', 'False',
     "test_provider_identity_invariant", "EC_PROVIDER_IDENTITY", "test_ec1_provider.py"),
    ("provider-expiry", "tools/ec1/provider.py",
     'if self.clock() >= grant["expires"]:', 'if False:',
     "test_provider_lease_invariant", "EC_PROVIDER_EXPIRY", "test_ec1_provider.py"),
    ("provider-signature", "tools/ec1/provider.py",
     'trust.key.verify(signature, preimage)', 'pass',
     "test_provider_receipt_invariant", "EC_PROVIDER_SIGNATURE", "test_ec1_provider.py"),
    ("provider-session", "tools/ec1/provider.py",
     'row["owner"] != principal.owner() or row["job"] != job', 'False',
     "test_provider_session_invariant", "EC_PROVIDER_SESSION", "test_ec1_provider.py"),
    ("provider-cancel", "tools/ec1/provider.py",
     'or grant["epoch"] != fence["lease_epoch"]\n                    or not hmac.compare_digest(grant["token"], fence["fencing_token"])', 'or False\n                    or not hmac.compare_digest(grant["token"], fence["fencing_token"])',
     "test_provider_cancel_fence_invariant", "EC_PROVIDER_CANCEL_FENCE", "test_ec1_provider.py"),
    ("provider-idempotency", "tools/ec1/provider.py",
     'if previous["digest"] != fingerprint:', 'if False:',
     "test_provider_idempotency_invariant", "EC_PROVIDER_IDEMPOTENCY", "test_ec1_provider.py"),
    ("provider-artifact", "tools/ec1/provider.py",
     'len(data) != size or sha(data) != digest', 'False',
     "test_provider_artifact_integrity_invariant", "EC_PROVIDER_ARTIFACT", "test_ec1_provider.py"),
    ("behavioral-outcome", "tools/ec1/scenarios.py",
     'if observed != expected:', 'if False:',
     "test_fixture_outcome_invariant", "EC_BEHAVIORAL_OUTCOME", "test_ec1_provider.py"),
    ("independent-job", ".github/workflows/fast-gate.yml",
     '  critical-mutations:\n', '  critical-mutations:\n    needs: [fast]\n',
     "test_independent_mutation_job_invariant", "CI_INDEPENDENT_MUTATIONS", "test_offline_custody_controls.py"),
    ("critical-error-mask", ".github/workflows/fast-gate.yml",
     '      - name: Qualify critical mutations independently of release authorization\n',
     '      - name: Qualify critical mutations independently of release authorization\n        continue-on-error: true\n',
     "test_independent_mutation_job_invariant", "CI_INDEPENDENT_MUTATIONS", "test_offline_custody_controls.py"),
    ("epq-error-mask", ".github/workflows/fast-gate.yml",
     '      - name: Verify EPQ-1.0 release integrity and assurance state\n',
     '      - name: Verify EPQ-1.0 release integrity and assurance state\n        continue-on-error: true\n',
     "test_workflow_dependency_states", "CI_EPQ_REQUIRED", "test_offline_custody_controls.py"),
    ("epq-job-skip", ".github/workflows/fast-gate.yml",
     '  fast:\n', '  fast:\n    if: false\n',
     "test_workflow_dependency_states", "CI_EPQ_REQUIRED", "test_offline_custody_controls.py"),
    ("mutation-trigger", ".github/workflows/fast-gate.yml",
     '  pull_request:\n', '  pull_request:\n    branches: [never-qualify]\n',
     "test_independent_mutation_job_invariant", "CI_INDEPENDENT_MUTATIONS", "test_offline_custody_controls.py"),
    ("pinned-revision", "scripts/mutation_test.py",
     'for mutation_id in CRITICAL_MUTATIONS:\n        result = run_mutation_test(mutation_id, revision)', 'for mutation_id in CRITICAL_MUTATIONS:\n        result = run_mutation_test(mutation_id, "b" * 40)',
     "test_pinned_revision_invariant", "HARNESS_PINNED_REVISION", "test_offline_custody_controls.py"),
]:
    CRITICAL_MUTATIONS["CLOSURE-" + name] = {
        "description": "Production boundary " + invariant, "target_file": target,
        "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest", "tests/unit/" + test_file + "::" + test,
                         "-q", "--tb=short"],
        "invariant_marker": invariant, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }


for name, target, old, new, test, marker in [
    ("loader-duplicate", "tools/ec1/qualify.py", "return parse_unique(path.read_text())", "return json.loads(path.read_text())",
     "test_loader_duplicate_invariant", "EC_LOADER_DUPLICATE"),
    ("datetime", "tools/ec1/qualify.py", 'datetime.fromisoformat(value.replace("Z", "+00:00"))',
     "return True", "test_datetime_checker_invariant", "EC_DATETIME_CHECKER"),
    ("optimized", "tools/ec1/contract.py",
     'def require(condition, reason):\n    if not condition:\n        raise ValueError(reason)',
     'def require(condition, reason):\n    assert condition, reason',
     "test_optimized_contract_invariant", "EC_OPTIMIZED_CONTRACT"),
]:
    CRITICAL_MUTATIONS["EC-qualification-" + name] = {
        "description": "Qualification input validation " + name,
        "target_file": target, "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
            "tests/unit/test_offline_custody_controls.py::" + test, "-q", "--tb=short"],
        "invariant_marker": marker, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

for name, old, new, test, marker in [
    ("attempt-recovery", 'return matches[0]["state"]', 'return "admitted"',
     "test_status_by_client_attempt_invariant", "EC_STATUS_CLIENT_ATTEMPT"),
    ("owner", "WHERE jobs.owner=? AND jobs.attempt=?", "WHERE ? IS NOT NULL AND jobs.attempt=?",
     "test_status_lookup_boundary_invariant[owner]", "EC_STATUS_OWNER"),
    ("endpoint", 'if json.loads(row["binding"])["endpoint"] == request["endpoint_id"]',
     "if True", "test_status_lookup_boundary_invariant[endpoint]", "EC_STATUS_ENDPOINT"),
    ("attempt", "WHERE jobs.owner=? AND jobs.attempt=?", "WHERE jobs.owner=? AND ? IS NOT NULL",
     "test_status_lookup_boundary_invariant[attempt]", "EC_STATUS_ATTEMPT"),
    ("job", 'if len(matches) != 1 or ("job_id" in request and request["job_id"] != matches[0]["id"]):',
     "if len(matches) != 1:", "test_status_lookup_boundary_invariant[job]", "EC_STATUS_JOB"),
]:
    CRITICAL_MUTATIONS["EC-status-" + name] = {
        "description": "Client-known status lookup " + name,
        "target_file": "tools/ec1/provider.py", "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
            "tests/unit/test_ec1_provider.py::" + test, "-q", "--tb=short"],
        "invariant_marker": marker, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

CRITICAL_MUTATIONS["CTL-controller-interpreter-isolation"] = {
    "description": "Controller validation must ignore untrusted Python import paths",
    "target_file": "roles/agent_worker/tasks/main.yml",
    "mutation_type": "replace_exact",
    "mutation_value": {
        "old": '      - -I\n      - "{{ role_path }}/files/validate_doctor_report_controller.py"',
        "new": '      - "{{ role_path }}/files/validate_doctor_report_controller.py"',
    },
    "test_command": [sys.executable, "-m", "pytest",
        "tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_controller_interpreter_isolation",
        "-q", "--tb=short"],
    "invariant_marker": "CTL_CONTROLLER_INTERPRETER",
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
    "expected_exit_code": 1,
}

for name, old, new in [
    ("invariant-id", "                or failure.invariant_id != marker\n", "                or False\n"),
    ("invariant-phase", '                or failure.failure_phase != "call"\n', "                or False\n"),
    ("invariant-node", '                or not nodeids_match(failure.invariant_nodeid, intended_nodeid)):\n            return "ERROR", "Structured behavioural invariant attribution does not match."', '                or False):\n            return "ERROR", "Structured behavioural invariant attribution does not match."'),
]:
    CRITICAL_MUTATIONS["HARNESS-" + name] = {
        "description": "Structured behavioural attribution " + name,
        "target_file": "scripts/mutation_test.py", "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
            "tests/unit/test_mutation_classifier.py::test_invariant_attribution_rejects_collisions_and_other_phases",
            "-q", "--tb=short"],
        "invariant_marker": "HARNESS_ATTRIBUTION",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }


for name, old, new, test, invariant in [
    ("lifecycle", 'and result["classification"] == "KILLED"\n        and result["mutation_killed"] is True',
     'and result["classification"] in ("KILLED", "ERROR")\n        and result["mutation_killed"] is True',
     "test_error_lifecycle_invariant", "HARNESS_LIFECYCLE"),
    ("cleanup", '\n    result["mutation_killed"] = result["classification"] == "KILLED" and result.get("snapshot_cleaned", False)\n',
     '\n    result["mutation_killed"] = True\n', "test_cleanup_failure_cannot_be_killed", "HARNESS_CLEANUP_FAIL_CLOSED"),
    ("bytecode", '\n    env["PYTHONDONTWRITEBYTECODE"] = "1"\n', '\n    pass\n',
     "test_restored_source_ignores_mutant_bytecode", "HARNESS_BYTECODE_ISOLATION"),
    ("hidden-source", 'if any(entry[0].islower() or entry[0] == "S" for entry in entries.split("\\0") if entry):',
     'if False:', "test_hidden_source_invariant", "HARNESS_HIDDEN_SOURCE"),
    ("source", '    if status:\n        raise RuntimeError("Qualification requires a clean committed source tree")',
     '    if False:\n        raise RuntimeError("Qualification requires a clean committed source tree")',
     "test_dirty_source_invariant", "HARNESS_EXACT_SOURCE"),
]:
    CRITICAL_MUTATIONS["HARNESS-" + name] = {
        "description": "Harness enforcement " + name,
        "target_file": "scripts/mutation_test.py",
        "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/unit/test_offline_custody_controls.py::" + test, "-q", "--tb=short"],
        "invariant_marker": invariant,
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

for name, old, new, invariant in [
    ("qualification", """    agent_worker_qualified: >-
      {{ agent_worker_doctor_run.rc == 0 and""",
     """    agent_worker_qualified: >-
      {{ true and""", "CTL_QUALIFICATION_GATE"),
    ("check_mode", """    mode: "0755"
  when: agent_worker_enabled | bool and not ansible_check_mode""",
     """    mode: "0755"
  check_mode: false
  when: agent_worker_enabled | bool""", "CTL_CHECK_MODE"),
]:
    # Check-mode mutation is scoped to the first doctor installation task.
    if name == "check_mode":
        old = """    dest: "{{ agent_worker_doctor_path }}"
    owner: root
    group: root
    mode: "0755"
  when: agent_worker_enabled | bool and not ansible_check_mode"""
        new = old.replace("  when:", "  check_mode: false\n  when:").replace(" and not ansible_check_mode", "")
    CRITICAL_MUTATIONS["CTL-" + name + "-orchestration"] = {
        "description": "Bypass " + name + " in production role",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_" + name + "_boundary",
            "-q", "--tb=short"],
        "invariant_marker": invariant,
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

for name, old, new, test, invariant in [
    ("controller-schema-source",
     '      - "{{ agent_worker_doctor_schema }}"',
     '      - "{{ agent_worker_doctor_schema_local }}"',
     "test_worker_cannot_replace_controller_validation", "CTL_CONTROLLER_SCHEMA_SOURCE"),
    ("controller-delegation",
     "- name: Validate doctor report on controller against pinned schema\n  delegate_to: localhost",
     "- name: Validate doctor report on controller against pinned schema",
     "test_controller_delegation", "CTL_CONTROLLER_DELEGATION"),
]:
    CRITICAL_MUTATIONS["CTL-" + name] = {
        "description": "Bypass " + name + " authority in production role",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
            "tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::" + test,
            "-q", "--tb=short"],
        "invariant_marker": invariant,
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }



# Contract identity boundaries. Each mutation names a distinct behavioral invariant.
_MANIFEST_MUTATIONS = [
    ("preimage", "contract.py", 'return {key: value for key, value in manifest.items() if key != "digest"}',
     'return {key: manifest[key] for key in ("format", "files")}', "EC_MANIFEST_PREIMAGE"),
    ("self-reference", "contract.py", 'return {key: value for key, value in manifest.items() if key != "digest"}',
     'return dict(manifest)', "EC_MANIFEST_PREIMAGE"),
    ("file-digest", "contract.py", 'return {key: value for key, value in manifest.items() if key != "digest"}',
     'return {key: ([{k:v for k,v in f.items() if k != "sha256"} for f in value] if key == "files" else value) for key,value in manifest.items() if key != "digest"}', "EC_MANIFEST_FILE_DIGEST"),
    ("file-length", "contract.py", 'return {key: value for key, value in manifest.items() if key != "digest"}',
     'return {key: ([{k:v for k,v in f.items() if k != "bytes"} for f in value] if key == "files" else value) for key,value in manifest.items() if key != "digest"}', "EC_MANIFEST_FILE_LENGTH"),
    ("canonical", "contract.py", 'identity = digest(body)',
     'identity = "sha256:" + __import__("hashlib").sha256(str(body).encode()).hexdigest()', "EC_MANIFEST_CANONICAL"),
    ("duplicate", "contract.py", 'require(key not in result, "duplicate property")',
     'require(True, "duplicate property")', "EC_MANIFEST_DUPLICATE"),
    ("schema", "contract.py", 'body["format"] == "EC-1-byte-inventory-v2" and body["digest_algorithm"] == "sha256"',
     'body["digest_algorithm"] == "sha256"', "EC_MANIFEST_SCHEMA"),
    ("pin", "contract.py", 'require(pin is None or pin == identity, "obsolete contract pin")',
     'require(True, "obsolete contract pin")', "EC_MANIFEST_PIN"),
]
for name, file, old, new, invariant in _MANIFEST_MUTATIONS:
    CRITICAL_MUTATIONS["EC-manifest-" + name] = {
        "description": "EC manifest " + name,
        "target_file": "tools/ec1/" + file,
        "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/unit/test_ec1_manifest_contract.py::test_contract_" +
                         {"file-digest":"file_digest", "file-length":"file_length",
                          "self-reference":"preimage"}.get(name, name) + "_invariant", "-q", "--tb=short"],
        "invariant_marker": invariant,
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }


_GALAXY_MUTATIONS = [
    ("guard", "tools/ada/incident_guard.py", "return 1", "return 0", "guard", "GALAXY_GUARD"),
    ("harness", "tests/integration/baseline_container_harness.py",
     "if guard.returncode:\n        return guard.returncode", "if guard.returncode:\n        return 0", "harness", "GALAXY_HARNESS"),
    ("baseline", "tests/integration/Dockerfile.baseline",
     "RUN --network=none python3 /tmp/incident_guard.py", "RUN true", "images", "GALAXY_IMAGES"),
    ("resolute", "tests/integration/Dockerfile.resolute",
     "RUN --network=none python3 /tmp/incident_guard.py", "RUN true", "images", "GALAXY_IMAGES"),
    ("make", "Makefile", "bootstrap-tools:\n\t$(PYTHON_BIN) -m tools.ada.incident_guard",
     "bootstrap-tools:", "ci_and_make", "GALAXY_CI"),
    ("ci", ".github/workflows/quality.yml", "run: /usr/bin/python3 -B -m tools.ada.incident_guard",
     "run: true", "ci_and_make", "GALAXY_CI"),
]
for name, target, old, new, test, invariant in _GALAXY_MUTATIONS:
    CRITICAL_MUTATIONS["GALAXY-" + name] = {
        "description": "Galaxy containment " + name, "target_file": target,
        "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/unit/test_galaxy_containment.py::test_" + test, "-q", "--tb=short"],
        "invariant_marker": invariant, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }


class MutationSnapshot:
    """An isolated git worktree snapshot for one mutation test.

    The snapshot is created using `git worktree add`, which includes the full
    .git directory so pytest and other git-dependent tools work correctly.
    The active development worktree is never modified. The snapshot is
    cleaned up when the object is closed or garbage collected.
    """

    def __init__(self, repo_root: Path, revision: str | None = None):
        self.root = repo_root
        self.revision = revision or require_clean_source(repo_root)
        if not re.fullmatch(r"[0-9a-f]{40}", self.revision):
            raise ValueError("A full immutable commit ID is required")
        self.tmp_dir: Path | None = None
        self.worktree_dir: Path | None = None
        self.worktree_name: str | None = None
        self._cleaned = False

    def __enter__(self) -> "MutationSnapshot":
        import time

        revision = self.revision
        self.worktree_name = f"mutation-{os.getpid()}-{int(time.time() * 1000)}"
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="mutation-"))
        self.worktree_dir = self.tmp_dir / self.worktree_name

        result = subprocess.run(
            [
                "git",
                "-C",
                str(self.root),
                "worktree",
                "add",
                "--detach",
                str(self.worktree_dir),
                revision,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            shutil.rmtree(self.tmp_dir, ignore_errors=True)
            raise RuntimeError(
                f"Failed to create git worktree: {result.stderr}"
            )

        actual = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=self.worktree_dir, text=True
        ).strip()
        if actual != revision:
            self.cleanup()
            raise RuntimeError("Mutation snapshot revision mismatch")

        # Symlink the configured environment into the snapshot so that tests can
        # find ansible-playbook and other tools installed in the venv.
        venv_src = Path(sys.prefix).resolve() if sys.prefix != sys.base_prefix else Path(
            os.environ.get("AIHOST_VENV_DIR", REPO_ROOT / ".venv")).resolve()
        venv_dst = self.worktree_dir / ".venv"
        if venv_src.exists() and not venv_dst.exists():
            venv_dst.symlink_to(venv_src, target_is_directory=True)

        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.cleanup()

    def cleanup(self) -> None:
        """Remove the worktree and all temp files.

        Cleanup failure cannot corrupt the primary repository because
        git worktree remove only affects the temporary worktree directory.
        """
        if not self._cleaned:
            if self.worktree_dir is not None and self.root is not None:
                removal = subprocess.run(
                    [
                        "git",
                        "-C",
                        str(self.root),
                        "worktree",
                        "remove",
                        "--force",
                        str(self.worktree_dir),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if removal.returncode != 0 or self.worktree_dir.exists():
                    raise RuntimeError("Mutation worktree cleanup failed: " + removal.stderr)
            if self.tmp_dir is not None:
                shutil.rmtree(self.tmp_dir, ignore_errors=True)
            self._cleaned = True

    @property
    def path(self) -> Path:
        """Path to the snapshot directory."""
        if self.worktree_dir is None:
            raise RuntimeError("Snapshot not initialized")
        return self.worktree_dir

    def target_path(self, relative: str) -> Path:
        """Path to a target file within the snapshot."""
        return self.path / relative


for name, old, new, test, invariant in [
    ("receipt-clock", 'if issued > verified_at + timedelta(seconds=skew_seconds):',
     'if False:', "test_receipt_verification_clock_invariant", "EC_RECEIPT_CLOCK"),
    ("receipt-context", 'if set(expected) != required_context or any(receipt[k] != expected[k] for k in required_context):',
     'if False:', "test_receipt_context_invariant", "EC_RECEIPT_CONTEXT"),
    ("grant-replacement", 'if old and old["consumed"]:', 'if False:',
     "test_consumed_grant_replacement_invariant", "EC_GRANT_REPLACEMENT"),
    ("cancel-attempt", 'if matches:\n                    job = matches[0]["id"]',
     'if False:\n                    job = matches[0]["id"]',
     "test_cancel_by_attempt_invariant", "EC_CANCEL_ATTEMPT"),
]:
    CRITICAL_MUTATIONS["CLOSURE-" + name] = {
        "description": "Provider enforcement " + name, "target_file": "tools/ec1/provider.py",
        "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest", "tests/unit/test_ec1_provider.py::" + test, "-q", "--tb=short"],
        "invariant_marker": invariant, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }


for name, target, old, new, test, invariant in [
    ("unique-invocation", "roles/agent_worker/files/agent_worker_doctor.py",
     'args.invocation_id or str(uuid.uuid4())', 'args.invocation_id or "fixed"',
     "test_default_invocations_are_unique", "REVIEW_UNIQUE_INVOCATION"),
    ("disk-failure", "roles/agent_worker/files/agent_worker_doctor.py",
     'FAIL, f"cannot stat {path}: {error}", mandatory=True',
     'SKIP, f"cannot stat {path}: {error}", mandatory=True',
     "test_unreadable_disk_fails", "REVIEW_DISK_FAIL"),
    ("cleanup-exception", "scripts/mutation_supervisor.py",
     'except Exception as exc:\n            print(f"Mutation descendant cleanup error: {exc}", file=sys.stderr)',
     'except Exception as exc:\n            raise',
     "test_supervisor_cleanup_exception", "REVIEW_SUPERVISOR_CLEANUP"),
    ("signal-reason", "scripts/mutation_supervisor.py",
     'print(f"Mutation child terminated by {signal.Signals(-code).name}", file=sys.stderr)',
     'pass', "test_supervisor_signal_reason", "REVIEW_SUPERVISOR_SIGNAL"),
    ("revision-recheck", "scripts/mutation_test.py",
     'binding_verified = dependency_binding(revision) == binding\n    if not binding_verified or not source_unchanged:',
     'binding_verified = dependency_binding(revision) == binding\n    if not binding_verified:',
     "test_mutation_run_rejects_checkout_change", "REVIEW_MUTATION_REVISION"),
]:
    CRITICAL_MUTATIONS["REVIEW-" + name] = {
        "description": "Review enforcement " + name, "target_file": target,
        "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/unit/test_review_worker_closure.py::" + test, "-q", "--tb=short"],
        "invariant_marker": invariant, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }


for name, target, old, new, test, invariant in [
    ("detached-cleanup", "scripts/mutation_supervisor.py", "libc.prctl(36, 1, 0, 0, 0) != 0", "False",
     "tests/unit/test_offline_custody_controls.py::test_detached_descendant_cleanup", "HARNESS_DETACHED_CLEANUP"),
    ("tls-identity", "tools/ec1/transport.py", "identities.get(hashlib.sha256(cert).hexdigest())",
     "next(iter(identities.values()))", "tests/integration/test_ec1_https.py::test_https_identity_invariant", "EC_TLS_IDENTITY"),
    ("tls-duplicates", "tools/ec1/transport.py", "object_pairs_hook=unique_object", "object_pairs_hook=dict",
     "tests/integration/test_ec1_https.py::test_https_identity_invariant", "EC_TLS_DUPLICATE"),
    ("tls-deadline", "tools/ec1/transport.py", "deadline = time.monotonic() + REQUEST_TIMEOUT",
     "deadline = time.monotonic() + 60", "tests/integration/test_ec1_https.py::test_https_identity_invariant", "EC_TLS_TIMEOUT"),
    ("tls-header-deadline", "tools/ec1/transport.py", "self.header_deadline.start()",
     "pass", "tests/integration/test_ec1_https.py::test_https_identity_invariant", "EC_TLS_HEADER_DEADLINE"),
]:
    CRITICAL_MUTATIONS["CLOSURE-" + name] = {
        "description": "Qualification enforcement " + name, "target_file": target,
        "mutation_type": "replace_exact", "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest", test, "-q", "--tb=short"],
        "invariant_marker": invariant, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }


def apply_mutation_to_content(
    content: str,
    mutation_type: str,
    mutation_value: str | dict | None = None,
) -> str:
    """Apply a mutation to file content string.

    Raises ValueError if the mutation pattern is not found (INVALID).
    """
    if mutation_type == "replace_exact":
        if not isinstance(mutation_value, dict):
            raise ValueError("Missing exact replacement")
        old, new = mutation_value["old"], mutation_value["new"]
        if content.count(old) != 1 or old == new:
            raise ValueError("Exact mutation does not uniquely apply")
        return content.replace(old, new, 1)

    if mutation_type == "remove_schema_validation":
        old = '''    schema_errors: list[str] = []
    if args.schema:
        schema_errors = validate_against_schema(result, args.schema)

    # Collect validation errors: schema + freshness.
    validation_errors = list(schema_errors)'''
        new = '''    schema_errors: list[str] = []
    if args.schema:
        schema_errors = []  # MUTATED: schema validation disabled
    validation_errors = list(schema_errors)'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find schema validation code to remove")

    elif mutation_type == "change_freshness_check":
        start = content.index("def is_fresh(")
        end = content.index("\ndef atomic_write_json(", start)
        replacement = """def is_fresh(checked_at, expiry, ttl_seconds, now, max_clock_skew_seconds):
    return True, None  # MUTATED: always fresh
"""
        return content[:start] + replacement + content[end:]

    elif mutation_type == "remove_invocation_id_field":
        old = '''        "invocation_id": invocation_id,'''
        new = '''        # invocation_id: MUTATED: invocation_id not included in output'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find invocation_id field to remove")

    elif mutation_type == "remove_staleness_check":
        old = '''    # Reject expired reports.
    if expires <= now:
        return False, (
            f"report expired at {expires.isoformat()}; trusted time is {now.isoformat()}"
        )'''
        new = '''    # MUTATED: staleness check removed - expired reports accepted'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find staleness check to remove")

    elif mutation_type == "change_readiness_acceptance":
        old = '''    if result["readiness"]["overall"] == FAIL:
        return 1'''
        new = '''    if result["readiness"]["overall"] == FAIL: return 0  # MUTATED: accept FAIL as success'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find readiness acceptance check to change")

    elif mutation_type == "change_function":
        if mutation_value and "ssh" in mutation_value and "--version" in mutation_value:
            old = 'return TOOL_VERSION_FLAGS.get(name, ["--version"])'
            new = 'return ["--version"]  # MUTATED: ssh uses --version instead of -V'
            if old in content:
                return content.replace(old, new)
        raise ValueError(f"Cannot apply change_function mutation: {mutation_value}")

    elif mutation_type == "remove_fencing":
        old = (
            "- name: Reject protected, overlapping, inference, controller and production targets\n"
            "  ansible.builtin.assert:\n"
            "    that:\n"
            "      - inventory_hostname in groups['agent_execution'] | default([])\n"
            "      - inventory_hostname not in groups['inference'] | default([])\n"
            "      - inventory_hostname not in groups['production'] | default([])\n"
            "      - inventory_hostname not in groups['controller'] | default([])\n"
            "      - inventory_hostname not in groups['itsm_controlplane'] | default([])\n"
            "      - inventory_hostname not in groups['itsm_postgres'] | default([])\n"
            "      - inventory_hostname not in groups['vault_servers'] | default([])\n"
            "      - inventory_hostname not in groups['uncommissioned_hosts'] | default([])"
        )
        new = (
            "- name: FENCE DISABLED - MUTATED\n"
            "  ansible.builtin.assert:\n"
            "    that:\n"
            "      - true  # MUTATED: all host fencing removed"
        )
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find fencing code to remove")

    elif mutation_type == "remove_enrollment_optin":
        old = "      - node_metadata.environment | default('') == 'lab'"
        new = "      - true  # MUTATED: enrollment opt-in removed"
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find enrollment opt-in to remove")

    elif mutation_type == "remove_check_mode_guard":
        old = "not ansible_check_mode"
        new = "true  # MUTATED: check mode guard removed"
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find check-mode guard to remove")

    elif mutation_type == "remove_evidence_confinement":
        old = "{{ agent_worker_evidence_dir }}/doctor-latest.json"
        new = "/tmp/doctor-latest.json  # MUTATED: evidence confinement removed"
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find evidence confinement code to remove")

    elif mutation_type == "mandatory_skip_pass":
        old = '            if check.get("mandatory", True) and check.get("status") != OK:'
        new = '            if check.get("mandatory", True) and check.get("status") == FAIL:  # MUTATED: SKIP does not block qualification'
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find mandatory skip check to change")

    elif mutation_type == "remove_hostname_check":
        old = '''    if ctx.hostname == expected_hostname:
        return CheckResult(OK, f"hostname {ctx.hostname}", mandatory=True)'''
        new = '''    if ctx.hostname == ctx.hostname:  # MUTATED: hostname check disabled
        return CheckResult(OK, f"hostname {ctx.hostname}", mandatory=True)'''
        if old in content:
            return content.replace(old, new)
        # Try alternative pattern matching
        old2 = "if ctx.hostname == expected_hostname:"
        new2 = "if ctx.hostname == ctx.hostname:  # MUTATED: hostname check disabled"
        if old2 in content:
            return content.replace(old2, new2)
        raise ValueError("Could not find hostname check to remove")

    elif mutation_type == "remove_resource_check":
        old = '''    return CheckResult(
        FAIL,
        f"{total_gib:.1f} GiB memory below the {min_gib} GiB minimum",
        mandatory=True,
        version=f"{total_gib:.1f} GiB",
    )'''
        new = '''    return CheckResult(
        OK,
        f"{total_gib:.1f} GiB memory below the {min_gib} GiB minimum",
        mandatory=True,
        version=f"{total_gib:.1f} GiB",
    )'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find resource check code to remove")

    elif mutation_type == "remove_controller_schema_validation":
        old = '''    if errors:
        print("CONTROLLER-SIDE SCHEMA VALIDATION FAILED:", file=sys.stderr)
        print("\\n".join(errors), file=sys.stderr)
        return 3'''
        new = '''    if errors:
        print("CONTROLLER-SIDE SCHEMA VALIDATION FAILED:", file=sys.stderr)
        print("\\n".join(errors), file=sys.stderr)
        return 0  # MUTATED: controller-side schema validation bypassed'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find controller-side schema validation to bypass")

    elif mutation_type == "remove_controller_freshness_validation":
        old = '''    # Reject expired reports.
    if expires <= now:
        print(
            f"CTL-02 FRESHNESS FAILED: report expired at "
            f"{expires.isoformat()}; trusted time is {now.isoformat()}",
            file=sys.stderr,
        )
        return 3'''
        new = '''    # MUTATED: controller freshness enforcement bypassed - trust worker's fresh field'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find controller freshness enforcement to bypass")

    elif mutation_type == "remove_controller_invocation_validation":
        old = '''    if invocation_id != expected_invocation_id:
        print(
            "CTL-03 INVOCATION FAILED: invocation_id mismatch: "
            f"expected '{expected_invocation_id}', got '{invocation_id}'",
            file=sys.stderr,
        )
        return 3'''
        new = '''    # MUTATED: controller invocation identity comparison bypassed'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find controller invocation validation to bypass")

    elif mutation_type == "remove_controller_identity_validation":
        old = '''    if observed_hostname != expected_hostname:
        print(
            "CTL-04 IDENTITY FAILED: hostname mismatch: "
            f"expected '{expected_hostname}', got '{observed_hostname}'",
            file=sys.stderr,
        )
        return 3'''
        new = '''    # MUTATED: controller worker identity comparison bypassed'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find controller identity validation to bypass")

    elif mutation_type == "remove_controller_replay_protection":
        old = '''    if invocation_id != expected_invocation_id:
        print(
            "CTL-03 INVOCATION FAILED: invocation_id mismatch: "
            f"expected '{expected_invocation_id}', got '{invocation_id}'",
            file=sys.stderr,
        )
        return 3'''
        new = '''    # MUTATED: controller replay protection bypassed - accept evidence from prior invocation'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find controller replay protection to bypass")

    elif mutation_type in {
        "bypass_schema_orchestration", "bypass_freshness_orchestration",
        "bypass_invocation_orchestration", "bypass_identity_orchestration",
    }:
        field = mutation_type.split("_")[1]
        old = f"      - agent_worker_controller_{field}_validation.rc == 0"
        if content.count(old) != 1:
            raise ValueError(f"Expected exactly one {field} enforcement")
        return content.replace(old, f"      - true  # MUTATED: bypass {field} result")

    elif mutation_type == "remove_orchestration_failure_gating":
        old = '''      - agent_worker_doctor_run.rc == 0 or agent_worker_doctor_run.rc == 1'''
        new = '''      - agent_worker_doctor_run.rc == 0 or agent_worker_doctor_run.rc == 1 or agent_worker_doctor_run.rc == 2  # MUTATED: accept diagnostic execution failure'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find orchestration failure gating to bypass")

    raise ValueError(f"Unknown mutation type: {mutation_type}")


# ---------------------------------------------------------------------------
# Baseline verification
# ---------------------------------------------------------------------------

def verify_baseline(
    snapshot_dir: Path, target_file: str, test_command: list[str]
) -> PytestOutcome:
    """Verify that the targeted test passes against the unmodified snapshot.

    Uses structured pytest outcome reporting. A baseline is considered
    passing only when collection, setup, and teardown all succeed and the
    intended test node passes its behavioural execution phase with no
    other failures (Nexus "healthy" semantics).

    Returns a PytestOutcome.
    """
    target = snapshot_dir / target_file
    if not target.exists():
        return PytestOutcome(
            exit_code=-1,
            collection_ok=False,
            setup_ok=False,
            teardown_ok=False,
            raw_stdout="",
            raw_stderr=f"Target file not found: {target}",
        )

    intended_nodeid = extract_test_nodeid(test_command)
    try:
        return run_pytest_structured(
            test_command, snapshot_dir, intended_nodeid
        )
    except Exception as exc:  # pragma: no cover - defensive
        return PytestOutcome(
            exit_code=-1,
            collection_ok=False,
            setup_ok=False,
            teardown_ok=False,
            raw_stdout="",
            raw_stderr=f"Baseline execution error: {exc}",
        )


# ---------------------------------------------------------------------------
# Mutation execution
# ---------------------------------------------------------------------------

def extract_failure_type(failure_message: str | None) -> str | None:
    """Extract the exception type name from a pytest failure message.

    Pytest junitxml failure messages begin with the exception type,
    e.g. "AssertionError: True is not false". Returns the type portion
    or None if no message is available. For bare assert statements
    (e.g. "assert False" with no type prefix), returns "AssertionError".
    """
    if not failure_message:
        return None
    first_line = failure_message.split("\n", 1)[0]
    parts = first_line.split(":", 1)
    if len(parts) >= 2:
        return parts[0].strip()
    # No type prefix; check for bare assert statements.
    stripped = first_line.strip()
    if stripped.startswith("assert"):
        return "AssertionError"
    return None


def extract_invariant_marker(failure_message: str | None) -> str | None:
    """Extract the invariant marker (first line after the type prefix).

    From "AssertionError: True is not false" returns "True is not false".
    From messages without a type prefix (e.g. "assert False"), returns the
    first line as-is. From multi-line messages, only the first line is
    considered. Trailing colons and whitespace are stripped.
    """
    if not failure_message:
        return None
    first_line = failure_message.split("\n", 1)[0]
    parts = first_line.split(":", 1)
    if len(parts) < 2:
        # No type prefix; use the whole first line.
        return first_line.strip().rstrip(":").strip()
    return parts[1].strip().rstrip(":").strip()


def is_healthy(outcome: PytestOutcome, intended_nodeid: str | None) -> bool:
    """Check whether a pytest run is healthy (Nexus semantics).

    Healthy means: exit code 0, no timeout/interruption, no usage or
    internal error, collection/setup/teardown all OK, no test failures
    at all, and the intended test node passes exactly once.
    """
    if outcome.exit_code != 0:
        return False
    if outcome.interrupted or outcome.usage_error or outcome.internal_error or outcome.no_tests_collected:
        return False
    if not outcome.collection_ok or not outcome.setup_ok or not outcome.teardown_ok:
        return False
    # No failures of any kind.
    for t in outcome.tests:
        if t.outcome in ("failed", "error"):
            return False
    # Intended test must pass exactly once.
    if not intended_nodeid:
        return False
    target = [
        t for t in outcome.tests
        if nodeids_match(t.nodeid, intended_nodeid) and t.outcome == "passed"
    ]
    return len(target) == 1


def classify_result(
    baseline_outcome: PytestOutcome,
    mutant_outcome: PytestOutcome,
    restored_outcome: PytestOutcome,
    mutation: dict[str, Any],
) -> tuple[str, str]:
    """Classify a mutation test result using Nexus classify() semantics.

    Returns (classification, reason).
    Classification is one of: KILLED, SURVIVED, ERROR, BLOCKED.

    Nexus classify() logic:
      - healthy(r) := exit==0 && !timeout && !overflow && events array
                      && no failures && exactly 1 target pass
      - baseline not healthy → BLOCKED
      - mutant timeout/overflow → BLOCKED
      - restored not healthy → ERROR
      - mutant healthy → SURVIVED
      - mutant exit==0 and no target events → BLOCKED
      - KILLED: mutant.exit==expected_exit_code AND exactly 1 failure
                AND exactly 1 target event AND failure.name==test_node
                AND failure.code==expected_failure_type
                AND failure.message first line==invariant_marker
      - otherwise → ERROR

    A KILLED classification requires ALL evidence: passing baseline,
    passing restored, intended test failure with the exact invariant
    marker and exception type, and no unrelated failures.
    """
    intended_nodeid = extract_test_nodeid(mutation["test_command"])
    expected_exit = mutation.get("expected_exit_code", 1)
    expected_type = mutation.get("expected_failure_type")
    marker = mutation.get("invariant_marker")

    # 1. Baseline must be healthy.
    if not is_healthy(baseline_outcome, intended_nodeid):
        return "BLOCKED", (
            "Baseline run is not healthy (exit != 0, failures, or "
            f"intended test '{intended_nodeid}' did not pass)."
        )

    # 2. Mutant timeout or interruption → BLOCKED.
    if mutant_outcome.usage_error or mutant_outcome.internal_error or mutant_outcome.no_tests_collected:
        return "ERROR", "Pytest usage, collection or internal error."
    if mutant_outcome.interrupted:
        return "BLOCKED", (
            f"Mutant run interrupted (rc={mutant_outcome.exit_code}); "
            "incomplete execution evidence."
        )

    # 3. Restored must be healthy.
    if not is_healthy(restored_outcome, intended_nodeid):
        return "ERROR", (
            "Restored baseline run is not healthy; source restoration "
            f"failed for '{intended_nodeid}'."
        )

    # 4. Mutant healthy → mutation survived.
    if is_healthy(mutant_outcome, intended_nodeid):
        return "SURVIVED", (
            f"Intended test '{intended_nodeid}' passed despite mutation."
        )

    # 5. Mutant exit 0 with no target events → BLOCKED (test didn't run).
    target_events = [
        t for t in mutant_outcome.tests
        if nodeids_match(t.nodeid, intended_nodeid)
    ]
    if mutant_outcome.exit_code == 0 and len(target_events) == 0:
        return "BLOCKED", (
            f"Mutant exited 0 but intended test '{intended_nodeid}' "
            "did not execute."
        )

    # 5b. Mutant collection/setup/teardown failures → ERROR (not KILLED).
    if (
        not mutant_outcome.collection_ok
        or not mutant_outcome.setup_ok
        or not mutant_outcome.teardown_ok
    ):
        return "ERROR", (
            f"Mutant run had collection/setup/teardown failure for "
            f"'{intended_nodeid}'; infrastructure failure, not mutation detection."
        )

    # 6. KILLED requires exact failure attribution.
    failures = [t for t in mutant_outcome.tests if t.outcome in ("failed", "error")]
    if (
        mutant_outcome.exit_code == expected_exit
        and len(failures) == 1
        and len(target_events) == 1
    ):
        failure = failures[0]
        target = target_events[0]
        # Failure must be on the intended test node.
        if failure.setup_error or failure.teardown_error or failure.outcome != "failed":
            return "ERROR", "Failure occurred outside the behavioural phase."
        if not nodeids_match(failure.nodeid, intended_nodeid):
            return "ERROR", (
                f"Failure on '{failure.nodeid}' is not the intended "
                f"test '{intended_nodeid}'."
            )
        # Failure type must match expected (mandatory nonempty type).
        expected_type = mutation.get("expected_failure_type")
        if not expected_type:
            return "ERROR", (
                f"Mutation definition missing expected_failure_type for "
                f"'{intended_nodeid}'."
            )
        if (expected_type != "scripts.invariant_evidence.InvariantViolation"
                or failure.exception_type != expected_type
                or failure.invariant_id != marker
                or failure.failure_phase != "call"
                or not failure.invariant_nodeid
                or not nodeids_match(failure.invariant_nodeid, intended_nodeid)):
            return "ERROR", "Structured behavioural invariant attribution does not match."
        return "KILLED", (
            f"Intended test '{intended_nodeid}' failed as expected "
            f"(rc={mutant_outcome.exit_code}): invariant '{marker}'."
        )

    # 7. Otherwise → ERROR.
    return "ERROR", (
        f"Mutant run (rc={mutant_outcome.exit_code}, "
        f"{len(failures)} failure(s), {len(target_events)} target event(s)) "
        f"did not meet KILLED criteria for '{intended_nodeid}'."
    )


def _validate_mutation_definition(mutation_id: str, mutation: dict[str, Any]) -> None:
    """Validate a mutation definition before execution.

    Rejects malformed or incomplete mutation definitions:
    - Missing target_file, mutation_type, test_command
    - Missing or empty expected_failure_type
    - Missing or empty invariant_marker
    - Missing expected_exit_code
    """
    required_fields = [
        "target_file", "mutation_type", "test_command",
        "expected_failure_type", "invariant_marker", "expected_exit_code",
    ]
    for field_name in required_fields:
        if field_name not in mutation:
            raise ValueError(
                f"Mutation '{mutation_id}' missing required field '{field_name}'."
            )
        value = mutation[field_name]
        if value is None or (isinstance(value, str) and not value.strip()):
            raise ValueError(
                f"Mutation '{mutation_id}' has empty required field '{field_name}'."
            )

    # expected_failure_type must be a nonempty string.
    expected_type = mutation["expected_failure_type"]
    if not isinstance(expected_type, str) or not expected_type.strip():
        raise ValueError(
            f"Mutation '{mutation_id}' expected_failure_type must be a "
            f"nonempty string."
        )

    # invariant_marker must be a nonempty string.
    marker = mutation["invariant_marker"]
    if not isinstance(marker, str) or not marker.strip():
        raise ValueError(
            f"Mutation '{mutation_id}' invariant_marker must be a nonempty string."
        )

    # expected_exit_code must be an integer.
    expected_exit = mutation["expected_exit_code"]
    if not isinstance(expected_exit, int):
        raise ValueError(
            f"Mutation '{mutation_id}' expected_exit_code must be an integer."
        )


def run_mutation_test(mutation_id: str, revision: str | None = None) -> dict[str, Any]:
    """Run a single mutation test in an isolated snapshot.

    Follows the Nexus lifecycle: baseline → mutate → run → restore → run.
    The snapshot ensures the active worktree is never modified.

    Returns a dict with:
      - mutation_id: str
      - mutation_killed: bool
      - test_returncode: int
      - test_stdout: str
      - test_stderr: str
      - classification: str (KILLED/SURVIVED/INVALID/ERROR/EQUIVALENT/BLOCKED)
      - classification_reason: str
      - baseline_passed: bool
      - source_restored: bool
      - restoration_verified: bool
    """
    if mutation_id not in CRITICAL_MUTATIONS:
        raise ValueError(f"Unknown mutation: {mutation_id}")

    mutation = CRITICAL_MUTATIONS[mutation_id]

    # Validate mutation definition before execution (reject malformed/incomplete).
    _validate_mutation_definition(mutation_id, mutation)

    result: dict[str, Any] = {
        "mutation_id": mutation_id,
        "mutation_killed": False,
        "test_returncode": -1,
        "test_stdout": "",
        "test_stderr": "",
        "classification": "ERROR",
        "classification_reason": "",
        "baseline_passed": False,
        "source_restored": False,
        "restoration_verified": False,
    }

    snapshot: MutationSnapshot | None = None

    try:
        revision = revision or require_clean_source(REPO_ROOT)
        result["source_revision"] = revision
        with MutationSnapshot(REPO_ROOT, revision) as snap:
            snapshot = snap

            # Step 1: Verify baseline passes (unmodified snapshot)
            baseline_outcome = verify_baseline(
                snap.path, mutation["target_file"], mutation["test_command"]
            )
            result["baseline_passed"] = is_healthy(
                baseline_outcome,
                extract_test_nodeid(mutation["test_command"]),
            )
            if not result["baseline_passed"]:
                result["classification"] = "BLOCKED"
                result["classification_reason"] = (
                    f"Baseline run is not healthy for "
                    f"'{mutation['target_file']}'."
                )
                return result

            # Step 2: Apply mutation to isolated snapshot
            target_in_snapshot = snap.target_path(mutation["target_file"])
            content = target_in_snapshot.read_text()
            mutated_content = apply_mutation_to_content(
                content,
                mutation["mutation_type"],
                mutation.get("mutation_value"),
            )
            if mutated_content == content:
                raise ValueError("Mutation did not change target bytes")
            target_in_snapshot.write_text(mutated_content)
            if target_in_snapshot.read_text() != mutated_content:
                raise ValueError("Mutation write verification failed")
            result["original_sha256"] = hashlib.sha256(content.encode()).hexdigest()
            result["mutated_sha256"] = hashlib.sha256(mutated_content.encode()).hexdigest()

            # Step 3: Run test against mutated snapshot (structured outcome)
            intended_nodeid = extract_test_nodeid(mutation["test_command"])
            mutant_outcome = run_pytest_structured(
                mutation["test_command"], snap.path, intended_nodeid
            )
            result["test_returncode"] = mutant_outcome.exit_code
            result["test_stdout"] = mutant_outcome.raw_stdout
            result["test_stderr"] = mutant_outcome.raw_stderr

            # Step 4: Restore original source
            target_in_snapshot.write_text(content)
            if target_in_snapshot.read_text() != content:
                raise ValueError("Source restoration verification failed")

            # Step 5: Run test against restored snapshot
            restored_outcome = run_pytest_structured(
                mutation["test_command"], snap.path, intended_nodeid
            )
            if not is_healthy(restored_outcome, intended_nodeid):
                result["restored_stdout"] = restored_outcome.raw_stdout
                result["restored_stderr"] = restored_outcome.raw_stderr
                result["restored_exit_code"] = restored_outcome.exit_code

            # Step 6: Classify result using Nexus semantics
            classification, reason = classify_result(
                baseline_outcome, mutant_outcome, restored_outcome, mutation
            )
            result["classification"] = classification
            result["mutation_killed"] = classification == "KILLED"
            result["classification_reason"] = reason

            # Step 7: Verify restoration (restored should be healthy)
            result["source_restored"] = True
            result["restoration_verified"] = is_healthy(
                restored_outcome, intended_nodeid
            )

    except ValueError as exc:
        result["classification"] = "INVALID"
        result["classification_reason"] = f"Mutation could not be applied: {exc}"
    except Exception as exc:
        result["classification"] = "ERROR"
        result["classification_reason"] = f"Harness error: {exc}"
    finally:
        if snapshot is not None:
            try:
                snapshot.cleanup()
                result["snapshot_cleaned"] = True
            except Exception as exc:
                result["snapshot_cleaned"] = False
                result["classification"] = "ERROR"
                result["mutation_killed"] = False
                result["classification_reason"] = f"Snapshot cleanup failed: {exc}"

    result["mutation_killed"] = result["classification"] == "KILLED" and result.get("snapshot_cleaned", False)
    return result


def run_all_mutations() -> dict[str, Any]:
    """Run all critical mutations and return summary."""
    revision = require_clean_source(REPO_ROOT)
    binding = dependency_binding(revision)
    results: dict[str, Any] = {}
    all_killed = True

    for mutation_id in CRITICAL_MUTATIONS:
        result = run_mutation_test(mutation_id, revision)
        results[mutation_id] = result
        if not result["mutation_killed"] or result["classification"] != "KILLED":
            all_killed = False

    try:
        source_unchanged = require_clean_source(REPO_ROOT) == revision
    except RuntimeError:
        source_unchanged = False
    binding_verified = dependency_binding(revision) == binding
    if not binding_verified or not source_unchanged:
        all_killed = False
    return {
        "source_revision": revision,
        "source_unchanged": source_unchanged,
        "dependency_binding": binding,
        "dependency_binding_verified": binding_verified,
        "test_identities": {key: extract_test_nodeid(value["test_command"])
                            for key, value in CRITICAL_MUTATIONS.items()},
        "total_mutations": len(results),
        "mutations_killed": sum(
            1 for r in results.values() if r["mutation_killed"] and r["classification"] == "KILLED"
        ),
        "mutations_survived": sum(
            1 for r in results.values() if not r["mutation_killed"]
        ),
        "all_killed": all_killed,
        "results": results,
    }


# ---------------------------------------------------------------------------
# Self-tests
# ---------------------------------------------------------------------------

def lifecycle_qualified(result: dict[str, Any]) -> bool:
    return (
        result["baseline_passed"]
        and result["source_restored"]
        and result["restoration_verified"]
        and result.get("snapshot_cleaned") is True
        and result["classification"] == "KILLED"
        and result["mutation_killed"] is True
    )


def self_test() -> dict[str, Any]:
    """Run self-tests demonstrating isolation, restoration, and classification correctness.

    Tests classify_result directly with structured PytestOutcome objects
    (covering all failure modes) and run_mutation_test end-to-end through
    disposable git worktrees (covering the baseline → mutate → restore →
    verify lifecycle).

    Returns a dict with overall passed/failed and details.
    """
    results: dict[str, Any] = {
        "classification_direct": {"passed": False, "reason": ""},
        "isolation": {"passed": False, "reason": ""},
        "restoration": {"passed": False, "reason": ""},
        "lifecycle": {"passed": False, "reason": ""},
        "concurrent": {"passed": False, "reason": ""},
    }

    intended = "tests/foo.py::test_bar"

    def _outcome(
        exit_code: int = 0,
        collection_ok: bool = True,
        setup_ok: bool = True,
        teardown_ok: bool = True,
        interrupted: bool = False,
        usage_error: bool = False,
        internal_error: bool = False,
        tests: list[PytestTestResult] | None = None,
        raw_stdout: str = "",
        raw_stderr: str = "",
    ) -> PytestOutcome:
        return PytestOutcome(
            exit_code=exit_code,
            collection_ok=collection_ok,
            setup_ok=setup_ok,
            teardown_ok=teardown_ok,
            tests=tests or [],
            intended_test_nodeid=intended,
            intended_test_result=next(
                (t for t in (tests or []) if nodeids_match(t.nodeid, intended)),
                None,
            ),
            interrupted=interrupted,
            usage_error=usage_error,
            internal_error=internal_error,
            no_tests_collected=not collection_ok and exit_code == 5,
            raw_stdout=raw_stdout,
            raw_stderr=raw_stderr,
        )

    def _passed() -> PytestTestResult:
        return PytestTestResult(nodeid=intended, outcome="passed")

    def _failed(
        message: str = "AssertionError: intended invariant violated",
        ftype: str | None = None,
    ) -> PytestTestResult:
        return PytestTestResult(
            nodeid=intended,
            outcome="failed",
            failure_message=message,
            failure_type=ftype,
            invariant_id="INTENDED_INVARIANT" if message == "InvariantViolation: INTENDED_INVARIANT" else None,
            failure_phase="call" if message == "InvariantViolation: INTENDED_INVARIANT" else None,
            invariant_nodeid=intended if message == "InvariantViolation: INTENDED_INVARIANT" else None,
            exception_type="scripts.invariant_evidence.InvariantViolation" if message == "InvariantViolation: INTENDED_INVARIANT" else None,
        )

    def _errored(
        message: str = "Error: boom",
        setup_error: str | None = None,
        teardown_error: str | None = None,
    ) -> PytestTestResult:
        return PytestTestResult(
            nodeid=intended,
            outcome="error",
            failure_message=message,
            setup_error=setup_error,
            teardown_error=teardown_error,
        )

    mutation = {
        "test_command": [
            sys.executable,
            "-m", "pytest",
            intended,
            "-q", "--tb=short",
        ],
        "invariant_marker": "INTENDED_INVARIANT",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

    # ------------------------------------------------------------------
    # Direct classification tests (synthetic PytestOutcome)
    # ------------------------------------------------------------------
    direct_cases: list[tuple[str, dict, str, str]] = []

    # KILLED: intended assertion failure with correct marker and type
    direct_cases.append((
        "intended assertion failure is KILLED",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=1,
                tests=[_failed("InvariantViolation: INTENDED_INVARIANT")],
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "KILLED",
        mutation,
    ))

    # ERROR: unrelated assertion within the same test (wrong marker)
    direct_cases.append((
        "unrelated assertion within same test is ERROR",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=1,
                tests=[_failed("AssertionError: completely different message")],
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "ERROR",
        mutation,
    ))

    # ERROR: different test failure (intended test not in results)
    direct_cases.append((
        "different test failure is ERROR",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=1,
                tests=[
                    PytestTestResult(
                        nodeid="tests/other.py::test_other",
                        outcome="failed",
                        failure_message="AssertionError: intended invariant violated",
                    )
                ],
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "ERROR",
        mutation,
    ))

    # ERROR: RuntimeError containing the correct marker but wrong type
    direct_cases.append((
        "RuntimeError with correct marker is ERROR",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=1,
                tests=[_failed("RuntimeError: intended invariant violated")],
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "ERROR",
        mutation,
    ))

    # ERROR: generic AssertionError without correct marker
    direct_cases.append((
        "generic AssertionError without marker is ERROR",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=1,
                tests=[_failed("AssertionError: something else")],
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "ERROR",
        mutation,
    ))

    # ERROR: compile/import failure (collection failed)
    direct_cases.append((
        "compile/import failure is ERROR",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=2,
                collection_ok=False,
                raw_stderr="ImportError: no module named 'missing'\n",
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "ERROR",
        mutation,
    ))

    # ERROR: collection failure
    direct_cases.append((
        "collection failure is ERROR",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=2,
                collection_ok=False,
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "ERROR",
        mutation,
    ))

    # ERROR: setup failure
    direct_cases.append((
        "setup failure is ERROR",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=1,
                setup_ok=False,
                tests=[_errored("Error: setup boom", setup_error="setup boom")],
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "ERROR",
        mutation,
    ))

    # ERROR: teardown failure
    direct_cases.append((
        "teardown failure is ERROR",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=1,
                teardown_ok=False,
                tests=[_errored("Error: teardown boom", teardown_error="teardown boom")],
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "ERROR",
        mutation,
    ))

    # ERROR: invalid selector (usage error)
    direct_cases.append((
        "invalid selector is ERROR",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=4,
                usage_error=True,
                collection_ok=False,
                raw_stderr="ERROR: file or directory not found\n",
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "ERROR",
        mutation,
    ))

    # ERROR: unknown positive exit code
    direct_cases.append((
        "unknown positive exit code is ERROR",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(
                exit_code=99,
                tests=[_failed("AssertionError: intended invariant violated")],
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "ERROR",
        mutation,
    ))

    # BLOCKED: interrupted process
    direct_cases.append((
        "interrupted process is BLOCKED",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(exit_code=-1, interrupted=True),
            "restored": _outcome(tests=[_passed()]),
        },
        "BLOCKED",
        mutation,
    ))

    # SURVIVED: passing test
    direct_cases.append((
        "passing test is SURVIVED",
        {
            "baseline": _outcome(tests=[_passed()]),
            "mutant": _outcome(tests=[_passed()]),
            "restored": _outcome(tests=[_passed()]),
        },
        "SURVIVED",
        mutation,
    ))

    # BLOCKED: failed baseline
    direct_cases.append((
        "failed baseline is BLOCKED",
        {
            "baseline": _outcome(
                exit_code=1,
                tests=[_failed("AssertionError: baseline broken")],
            ),
            "mutant": _outcome(
                exit_code=1,
                tests=[_failed("AssertionError: intended invariant violated")],
            ),
            "restored": _outcome(tests=[_passed()]),
        },
        "BLOCKED",
        mutation,
    ))

    # Run direct classification cases
    direct_passed = 0
    direct_total = len(direct_cases)
    for name, inputs, expected, mut in direct_cases:
        classification, _ = classify_result(
            inputs["baseline"], inputs["mutant"], inputs["restored"], mut
        )
        if classification == expected:
            direct_passed += 1
        else:
            print(
                f"DIRECT FAIL: {name}: expected {expected}, got {classification}"
            )

    results["classification_direct"] = {
        "passed": direct_passed == direct_total,
        "reason": f"{direct_passed}/{direct_total} direct classification cases passed",
    }

    # ------------------------------------------------------------------
    # End-to-end lifecycle tests through run_mutation_test
    # ------------------------------------------------------------------
    # Isolation: active worktree unchanged
    try:
        worktree_target = (
            REPO_ROOT / "roles/agent_worker/files/agent_worker_doctor.py"
        )
        before = worktree_target.read_text()
        result = run_mutation_test("EW-02.1-schema-validation")
        after = worktree_target.read_text()
        results["isolation"] = {
            "passed": before == after,
            "reason": (
                "Worktree unchanged after mutation test"
                if before == after else "Worktree was modified"
            ),
        }
    except Exception as exc:
        results["isolation"] = {"passed": False, "reason": f"Exception: {exc}"}

    # Restoration: original source unchanged
    try:
        worktree_target = (
            REPO_ROOT / "roles/agent_worker/files/agent_worker_doctor.py"
        )
        before = worktree_target.read_text()
        result = run_mutation_test("EW-02.1-schema-validation")
        after = worktree_target.read_text()
        results["restoration"] = {
            "passed": before == after,
            "reason": (
                "Source unchanged after mutation run"
                if before == after else "Source was modified"
            ),
        }
    except Exception as exc:
        results["restoration"] = {"passed": False, "reason": f"Exception: {exc}"}

    # Lifecycle: baseline → mutate → kill → restore → verify
    try:
        result = run_mutation_test("EW-02.1-schema-validation")
        lifecycle_ok = lifecycle_qualified(result)
        results["lifecycle"] = {
            "passed": lifecycle_ok,
            "reason": (
                f"Baseline={result['baseline_passed']}, "
                f"restored={result['source_restored']}, "
                f"verified={result['restoration_verified']}, "
                f"classification={result['classification']}"
            ),
        }
    except Exception as exc:
        results["lifecycle"] = {"passed": False, "reason": f"Exception: {exc}"}

    # Concurrent: two executions isolated
    try:
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(run_mutation_test, "EW-02.1-schema-validation"),
                executor.submit(run_mutation_test, "EW-02.2-freshness-check"),
            ]
            concurrent_results = [
                f.result() for f in concurrent.futures.as_completed(futures)
            ]

        all_cleaned = all(r.get("snapshot_cleaned", False) for r in concurrent_results)
        results["concurrent"] = {
            "passed": all_cleaned,
            "reason": (
                f"{len(concurrent_results)} concurrent executions, "
                f"all cleaned={all_cleaned}"
            ),
        }
    except Exception as exc:
        results["concurrent"] = {"passed": False, "reason": f"Exception: {exc}"}

    all_passed = all(r["passed"] for r in results.values())
    results["all_passed"] = all_passed
    return results


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="EPQ-01 mutation testing harness")
    parser.add_argument(
        "--list-mutations", action="store_true", help="List all critical mutations"
    )
    parser.add_argument(
        "--run-mutation", type=str, help="Run a single mutation by ID"
    )
    parser.add_argument(
        "--run-critical", action="store_true", help="Run all critical mutations"
    )
    parser.add_argument(
        "--report", type=Path, help="Write JSON report to file"
    )
    parser.add_argument(
        "--self-test", action="store_true", help="Run harness self-tests"
    )

    args = parser.parse_args()

    if args.list_mutations:
        list_mutations()
        return

    if args.self_test:
        result = self_test()
        print(json.dumps(result, indent=2))
        if result["all_passed"]:
            print("\nAll self-tests passed.")
            sys.exit(0)
        else:
            print("\nSome self-tests FAILED.")
            sys.exit(1)

    if args.run_mutation:
        result = run_mutation_test(args.run_mutation)
        print(json.dumps(result, indent=2))
        if not result["mutation_killed"]:
            print(f"\nMUTATION SURVIVED: {args.run_mutation}")
            print(f"Classification: {result['classification']}")
            print(f"Reason: {result['classification_reason']}")
            sys.exit(1)
        print(f"\nMUTATION KILLED: {args.run_mutation}")
        sys.exit(0)

    if args.run_critical:
        result = run_all_mutations()
        print(json.dumps(result, indent=2))

        if args.report:
            args.report.write_text(json.dumps(result, indent=2))

        if result["all_killed"]:
            print(f"\nAll {result['total_mutations']} critical mutations killed.")
            sys.exit(0)
        else:
            print(
                f"\n{result['mutations_survived']} mutation(s) survived "
                f"- acceptance gate BLOCKED."
            )
            sys.exit(1)

    parser.print_help()


def list_mutations() -> None:
    """List all critical mutations."""
    print("Critical mutation tests:")
    print("=" * 80)
    for mid, info in CRITICAL_MUTATIONS.items():
        print(f"  {mid}")
        print(f"    Description: {info['description']}")
        print(f"    Target: {info['target_file']}")
        print(f"    Test: {' '.join(info['test_command'])}")
        print()


# EC-1 identity bounds are independently enforced by each wire schema.
CRITICAL_MUTATIONS["EC-version-precedence"] = {
    "description": "Reject unsupported protocol versions before schema validation",
    "target_file": "tools/ec1/provider.py", "mutation_type": "replace_exact",
    "mutation_value": {"old": 'raise Denied("incompatible_version", 400)', "new": "pass"},
    "test_command": [sys.executable, "-m", "pytest", "tests/unit/test_ec1_provider.py::test_provider_version_precedence_invariant", "-q", "--tb=short"],
    "invariant_marker": "EC_VERSION_PRECEDENCE", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-protocol-envelope-worker_id'] = {
    "description": 'Bound protocol-envelope worker_id', "target_file": 'schemas/ec1/protocol-envelope.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"worker_id": { "type": "string", "minLength": 1, "maxLength": 256', "new": '"worker_id": { "type": "string", "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[protocol-envelope-worker_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-protocol-envelope-client_id'] = {
    "description": 'Bound protocol-envelope client_id', "target_file": 'schemas/ec1/protocol-envelope.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"client_id": { "type": "string", "minLength": 1, "maxLength": 256', "new": '"client_id": { "type": "string", "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[protocol-envelope-client_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-submit-job-worker_id'] = {
    "description": 'Bound submit-job worker_id', "target_file": 'schemas/ec1/submit-job.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"worker_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256', "new": '"worker_id": {\n      "type": "string",\n      "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[submit-job-worker_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-submit-job-client_id'] = {
    "description": 'Bound submit-job client_id', "target_file": 'schemas/ec1/submit-job.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"client_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256', "new": '"client_id": {\n      "type": "string",\n      "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[submit-job-client_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-query-status-worker_id'] = {
    "description": 'Bound query-status worker_id', "target_file": 'schemas/ec1/query-status.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"worker_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256', "new": '"worker_id": {\n      "type": "string",\n      "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[query-status-worker_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-query-status-client_id'] = {
    "description": 'Bound query-status client_id', "target_file": 'schemas/ec1/query-status.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"client_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256', "new": '"client_id": {\n      "type": "string",\n      "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[query-status-client_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-cancel-job-worker_id'] = {
    "description": 'Bound cancel-job worker_id', "target_file": 'schemas/ec1/cancel-job.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"worker_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256', "new": '"worker_id": {\n      "type": "string",\n      "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[cancel-job-worker_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-cancel-job-client_id'] = {
    "description": 'Bound cancel-job client_id', "target_file": 'schemas/ec1/cancel-job.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"client_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256', "new": '"client_id": {\n      "type": "string",\n      "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[cancel-job-client_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-discover-capabilities-worker_id'] = {
    "description": 'Bound discover-capabilities worker_id', "target_file": 'schemas/ec1/discover-capabilities.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"worker_id": { "type": "string", "minLength": 1, "maxLength": 256', "new": '"worker_id": { "type": "string", "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[discover-capabilities-worker_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-discover-capabilities-client_id'] = {
    "description": 'Bound discover-capabilities client_id', "target_file": 'schemas/ec1/discover-capabilities.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"client_id": { "type": "string", "minLength": 1, "maxLength": 256', "new": '"client_id": { "type": "string", "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[discover-capabilities-client_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-responses-worker_id'] = {
    "description": 'Bound responses worker_id', "target_file": 'schemas/ec1/responses.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"worker_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256', "new": '"worker_id": {\n          "type": "string",\n          "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[responses-worker_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-bound-event-worker_id'] = {
    "description": 'Bound event worker_id', "target_file": 'schemas/ec1/event.schema.json',
    "mutation_type": "replace_exact", "mutation_value": {"old": '"worker_id": { "type": "string", "minLength": 1, "maxLength": 256', "new": '"worker_id": { "type": "string", "minLength": 1'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_identity_bound_invariant[event-worker_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}



# Additional identity bounds in each independently composed wire schema.
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-message_id-0'] = {
    "description": 'EC-additional-bound-artifact-receipt-message_id-0', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"message_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "timestamp": {\n          "type": "string",\n          "format": "date-time"\n        },\n        "worker_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_scope": {\n          "type": "string",\n          "enum": [\n            "workload",\n            "qualification",\n            "admin",\n            "monitoring"\n          ]\n        },\n        "request_digest": {\n          "type": "string",\n          "pattern": "^sha256:[0-9a-f]{64}(?![\\\\s\\\\S])"\n        },\n        "job_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 128\n        },\n        "s', "new": '"message_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257},\n        "timestamp": {\n          "type": "string",\n          "format": "date-time"\n        },\n        "worker_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_scope": {\n          "type": "string",\n          "enum": [\n            "workload",\n            "qualification",\n            "admin",\n            "monitoring"\n          ]\n        },\n        "request_digest": {\n          "type": "string",\n          "pattern": "^sha256:[0-9a-f]{64}(?![\\\\s\\\\S])"\n        },\n        "job_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 128\n        },\n        "s'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-message_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-job_id-0'] = {
    "description": 'EC-additional-bound-artifact-receipt-job_id-0', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"job_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 128\n        },\n        "s', "new": '"job_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 129\n        },\n        "s'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-job_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-invocation_id-0'] = {
    "description": 'EC-additional-bound-artifact-receipt-invocation_id-0', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"invocation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "a', "new": '"invocation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257},\n        "correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "a'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-invocation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-correlation_id-0'] = {
    "description": 'EC-additional-bound-artifact-receipt-correlation_id-0', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "a', "new": '"correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "a'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-correlation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-message_id-1'] = {
    "description": 'EC-additional-bound-artifact-receipt-message_id-1', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"message_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "timestamp": {\n          "type": "string",\n          "format": "date-time"\n        },\n        "worker_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_scope": {\n          "type": "string",\n          "enum": [\n            "workload",\n            "qualification",\n            "admin",\n            "monitoring"\n          ]\n        },\n        "request_digest": {\n          "type": "string",\n          "pattern": "^sha256:[0-9a-f]{64}(?![\\\\s\\\\S])"\n        },\n        "job_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 128\n        },\n        "t', "new": '"message_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257},\n        "timestamp": {\n          "type": "string",\n          "format": "date-time"\n        },\n        "worker_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_scope": {\n          "type": "string",\n          "enum": [\n            "workload",\n            "qualification",\n            "admin",\n            "monitoring"\n          ]\n        },\n        "request_digest": {\n          "type": "string",\n          "pattern": "^sha256:[0-9a-f]{64}(?![\\\\s\\\\S])"\n        },\n        "job_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 128\n        },\n        "t'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-message_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-job_id-1'] = {
    "description": 'EC-additional-bound-artifact-receipt-job_id-1', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"job_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 128\n        },\n        "t', "new": '"job_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 129\n        },\n        "t'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-job_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-invocation_id-1'] = {
    "description": 'EC-additional-bound-artifact-receipt-invocation_id-1', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"invocation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "c', "new": '"invocation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257},\n        "correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "c'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-invocation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-correlation_id-1'] = {
    "description": 'EC-additional-bound-artifact-receipt-correlation_id-1', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "c', "new": '"correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "c'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-correlation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-message_id-2'] = {
    "description": 'EC-additional-bound-artifact-receipt-message_id-2', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"message_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "timestamp": {\n          "type": "string",\n          "format": "date-time"\n        },\n        "worker_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_scope": {\n          "type": "string",\n          "enum": [\n            "workload",\n            "qualification",\n            "admin",\n            "monitoring"\n          ]\n        },\n        "request_digest": {\n          "type": "string",\n          "pattern": "^sha256:[0-9a-f]{64}(?![\\\\s\\\\S])"\n        },\n        "r', "new": '"message_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257},\n        "timestamp": {\n          "type": "string",\n          "format": "date-time"\n        },\n        "worker_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "client_scope": {\n          "type": "string",\n          "enum": [\n            "workload",\n            "qualification",\n            "admin",\n            "monitoring"\n          ]\n        },\n        "request_digest": {\n          "type": "string",\n          "pattern": "^sha256:[0-9a-f]{64}(?![\\\\s\\\\S])"\n        },\n        "r'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-message_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-receipt_id-0'] = {
    "description": 'EC-additional-bound-artifact-receipt-receipt_id-0', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"receipt_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256}', "new": '"receipt_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-receipt_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-invocation_id-2'] = {
    "description": 'EC-additional-bound-artifact-receipt-invocation_id-2', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"invocation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        }\n', "new": '"invocation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257},\n        "correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        }\n'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-invocation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-artifact-receipt-correlation_id-2'] = {
    "description": 'EC-additional-bound-artifact-receipt-correlation_id-2', "target_file": 'schemas/ec1/artifact-receipt.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        }\n', "new": '"correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257},\n        "tenant_id": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        },\n        "trust_domain": {\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256\n        }\n'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[artifact-receipt-correlation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-cancel-job-message_id-0'] = {
    "description": 'EC-additional-bound-cancel-job-message_id-0', "target_file": 'schemas/ec1/cancel-job.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"message_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256}', "new": '"message_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[cancel-job-message_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-cancel-job-invocation_id-0'] = {
    "description": 'EC-additional-bound-cancel-job-invocation_id-0', "target_file": 'schemas/ec1/cancel-job.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"invocation_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256}', "new": '"invocation_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[cancel-job-invocation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-cancel-job-tenant_id-0'] = {
    "description": 'EC-additional-bound-cancel-job-tenant_id-0', "target_file": 'schemas/ec1/cancel-job.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"tenant_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256\n    }', "new": '"tenant_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257\n    }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[cancel-job-tenant_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-cancel-job-trust_domain-0'] = {
    "description": 'EC-additional-bound-cancel-job-trust_domain-0', "target_file": 'schemas/ec1/cancel-job.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"trust_domain": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256\n    }', "new": '"trust_domain": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257\n    }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[cancel-job-trust_domain]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-discover-capabilities-message_id-0'] = {
    "description": 'EC-additional-bound-discover-capabilities-message_id-0', "target_file": 'schemas/ec1/discover-capabilities.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"message_id": { "type": "string", "minLength": 1, "maxLength": 256}', "new": '"message_id": { "type": "string", "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[discover-capabilities-message_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-discover-capabilities-invocation_id-0'] = {
    "description": 'EC-additional-bound-discover-capabilities-invocation_id-0', "target_file": 'schemas/ec1/discover-capabilities.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"invocation_id": { "type": "string", "minLength": 1, "maxLength": 256}', "new": '"invocation_id": { "type": "string", "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[discover-capabilities-invocation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-discover-capabilities-tenant_id-0'] = {
    "description": 'EC-additional-bound-discover-capabilities-tenant_id-0', "target_file": 'schemas/ec1/discover-capabilities.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"tenant_id": { "type": "string", "minLength": 1, "maxLength": 256 }', "new": '"tenant_id": { "type": "string", "minLength": 1, "maxLength": 257 }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[discover-capabilities-tenant_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-discover-capabilities-trust_domain-0'] = {
    "description": 'EC-additional-bound-discover-capabilities-trust_domain-0', "target_file": 'schemas/ec1/discover-capabilities.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"trust_domain": { "type": "string", "minLength": 1, "maxLength": 256 }', "new": '"trust_domain": { "type": "string", "minLength": 1, "maxLength": 257 }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[discover-capabilities-trust_domain]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-event-event_id-0'] = {
    "description": 'EC-additional-bound-event-event_id-0', "target_file": 'schemas/ec1/event.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"event_id": { "type": "string", "minLength": 1, "maxLength": 256}', "new": '"event_id": { "type": "string", "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[event-event_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-event-job_id-0'] = {
    "description": 'EC-additional-bound-event-job_id-0', "target_file": 'schemas/ec1/event.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"job_id": { "type": "string", "minLength": 1, "maxLength": 128 }', "new": '"job_id": { "type": "string", "minLength": 1, "maxLength": 129 }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[event-job_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-event-tenant_id-0'] = {
    "description": 'EC-additional-bound-event-tenant_id-0', "target_file": 'schemas/ec1/event.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"tenant_id": { "type": "string", "minLength": 1, "maxLength": 256 }', "new": '"tenant_id": { "type": "string", "minLength": 1, "maxLength": 257 }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[event-tenant_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-protocol-envelope-message_id-0'] = {
    "description": 'EC-additional-bound-protocol-envelope-message_id-0', "target_file": 'schemas/ec1/protocol-envelope.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"message_id": { "type": "string", "minLength": 1, "pattern": "^[A-Za-z0-9_-]{1,128}(?![\\\\s\\\\S])", "maxLength": 256}', "new": '"message_id": { "type": "string", "minLength": 1, "pattern": "^[A-Za-z0-9_-]{1,128}(?![\\\\s\\\\S])", "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[protocol-envelope-message_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-protocol-envelope-invocation_id-0'] = {
    "description": 'EC-additional-bound-protocol-envelope-invocation_id-0', "target_file": 'schemas/ec1/protocol-envelope.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"invocation_id": { "type": "string", "minLength": 1, "maxLength": 256}', "new": '"invocation_id": { "type": "string", "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[protocol-envelope-invocation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-protocol-envelope-correlation_id-0'] = {
    "description": 'EC-additional-bound-protocol-envelope-correlation_id-0', "target_file": 'schemas/ec1/protocol-envelope.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"correlation_id": { "type": "string", "minLength": 1, "maxLength": 256}', "new": '"correlation_id": { "type": "string", "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[protocol-envelope-correlation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-protocol-envelope-tenant_id-0'] = {
    "description": 'EC-additional-bound-protocol-envelope-tenant_id-0', "target_file": 'schemas/ec1/protocol-envelope.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"tenant_id": { "type": "string", "minLength": 1, "maxLength": 256 }', "new": '"tenant_id": { "type": "string", "minLength": 1, "maxLength": 257 }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[protocol-envelope-tenant_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-protocol-envelope-trust_domain-0'] = {
    "description": 'EC-additional-bound-protocol-envelope-trust_domain-0', "target_file": 'schemas/ec1/protocol-envelope.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"trust_domain": { "type": "string", "minLength": 1, "maxLength": 256 }', "new": '"trust_domain": { "type": "string", "minLength": 1, "maxLength": 257 }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[protocol-envelope-trust_domain]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-query-status-message_id-0'] = {
    "description": 'EC-additional-bound-query-status-message_id-0', "target_file": 'schemas/ec1/query-status.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"message_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256}', "new": '"message_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[query-status-message_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-query-status-invocation_id-0'] = {
    "description": 'EC-additional-bound-query-status-invocation_id-0', "target_file": 'schemas/ec1/query-status.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"invocation_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256}', "new": '"invocation_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[query-status-invocation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-query-status-tenant_id-0'] = {
    "description": 'EC-additional-bound-query-status-tenant_id-0', "target_file": 'schemas/ec1/query-status.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"tenant_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256\n    }', "new": '"tenant_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257\n    }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[query-status-tenant_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-query-status-trust_domain-0'] = {
    "description": 'EC-additional-bound-query-status-trust_domain-0', "target_file": 'schemas/ec1/query-status.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"trust_domain": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256\n    }', "new": '"trust_domain": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257\n    }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[query-status-trust_domain]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-message_id-0'] = {
    "description": 'EC-additional-bound-responses-message_id-0', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"message_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256}', "new": '"message_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-message_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-invocation_id-0'] = {
    "description": 'EC-additional-bound-responses-invocation_id-0', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"invocation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256}', "new": '"invocation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-invocation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-correlation_id-0'] = {
    "description": 'EC-additional-bound-responses-correlation_id-0', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256}', "new": '"correlation_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-correlation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-lease_id-0'] = {
    "description": 'EC-additional-bound-responses-lease_id-0', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"lease_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 128},\n        "l', "new": '"lease_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 129},\n        "l'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-lease_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-fencing_token-0'] = {
    "description": 'EC-additional-bound-responses-fencing_token-0', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"fencing_token": {\n          "type": "string",\n          "minLength": 1, "maxLength": 128},\n        "e', "new": '"fencing_token": {\n          "type": "string",\n          "minLength": 1, "maxLength": 129},\n        "e'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-fencing_token]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-job_id-0'] = {
    "description": 'EC-additional-bound-responses-job_id-0', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"job_id": {\n              "type": "string",\n              "minLength": 1, "maxLength": 128\n            },\n            "r', "new": '"job_id": {\n              "type": "string",\n              "minLength": 1, "maxLength": 129\n            },\n            "r'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-job_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-job_id-1'] = {
    "description": 'EC-additional-bound-responses-job_id-1', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"job_id": {\n              "type": "string",\n              "minLength": 1, "maxLength": 128\n            },\n            "e', "new": '"job_id": {\n              "type": "string",\n              "minLength": 1, "maxLength": 129\n            },\n            "e'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-job_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-job_id-2'] = {
    "description": 'EC-additional-bound-responses-job_id-2', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"job_id": {\n              "type": "string",\n              "minLength": 1, "maxLength": 128\n            },\n            "c', "new": '"job_id": {\n              "type": "string",\n              "minLength": 1, "maxLength": 129\n            },\n            "c'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-job_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-receipt_id-0'] = {
    "description": 'EC-additional-bound-responses-receipt_id-0', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"receipt_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256}', "new": '"receipt_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-receipt_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-lease_id-1'] = {
    "description": 'EC-additional-bound-responses-lease_id-1', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"lease_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 128},\n        "f', "new": '"lease_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 129},\n        "f'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-lease_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-fencing_token-1'] = {
    "description": 'EC-additional-bound-responses-fencing_token-1', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"fencing_token": {\n          "type": "string",\n          "minLength": 1, "maxLength": 128},\n        "l', "new": '"fencing_token": {\n          "type": "string",\n          "minLength": 1, "maxLength": 129},\n        "l'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-fencing_token]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-responses-signature_key_id-0'] = {
    "description": 'EC-additional-bound-responses-signature_key_id-0', "target_file": 'schemas/ec1/responses.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"signature_key_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 256}', "new": '"signature_key_id": {\n          "type": "string",\n          "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[responses-signature_key_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-submit-job-message_id-0'] = {
    "description": 'EC-additional-bound-submit-job-message_id-0', "target_file": 'schemas/ec1/submit-job.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"message_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256}', "new": '"message_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[submit-job-message_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-submit-job-invocation_id-0'] = {
    "description": 'EC-additional-bound-submit-job-invocation_id-0', "target_file": 'schemas/ec1/submit-job.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"invocation_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256}', "new": '"invocation_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[submit-job-invocation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-submit-job-correlation_id-0'] = {
    "description": 'EC-additional-bound-submit-job-correlation_id-0', "target_file": 'schemas/ec1/submit-job.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"correlation_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256}', "new": '"correlation_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257}'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[submit-job-correlation_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-submit-job-tenant_id-0'] = {
    "description": 'EC-additional-bound-submit-job-tenant_id-0', "target_file": 'schemas/ec1/submit-job.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"tenant_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256\n    }', "new": '"tenant_id": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257\n    }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[submit-job-tenant_id]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}
CRITICAL_MUTATIONS['EC-additional-bound-submit-job-trust_domain-0'] = {
    "description": 'EC-additional-bound-submit-job-trust_domain-0', "target_file": 'schemas/ec1/submit-job.schema.json', "mutation_type": "replace_exact",
    "mutation_value": {"old": '"trust_domain": {\n      "type": "string",\n      "minLength": 1, "maxLength": 256\n    }', "new": '"trust_domain": {\n      "type": "string",\n      "minLength": 1, "maxLength": 257\n    }'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_ec1_provider.py::test_additional_identity_bounds_invariant[submit-job-trust_domain]', "-q", "--tb=short"],
    "invariant_marker": "EC_ADDITIONAL_IDENTITY_BOUND", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}

CRITICAL_MUTATIONS["EC-provider-common-header"] = {
    "description": "Validate the common header at provider admission",
    "target_file": "tools/ec1/provider.py", "mutation_type": "replace_exact",
    "mutation_value": {"old": "if validate_request(operation, request) or validate_header(request):",
                       "new": "if validate_request(operation, request):"},
    "test_command": [sys.executable, "-m", "pytest", "tests/unit/test_ec1_provider.py::test_provider_common_header_invariant", "-q", "--tb=short"],
    "invariant_marker": "EC_PROVIDER_HEADER", "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}

# Review findings require independently attributable production-boundary controls.
review_controls = [
    ("EC-response-root", "schemas/ec1/responses.schema.json",
     '  "description": "EC-1 response schemas: submit response, status response, cancel response, artifact, receipt, and error.",\n  "anyOf": [',
     '  "description": "EC-1 response schemas: submit response, status response, cancel response, artifact, receipt, and error.",\n  "ignoredAnyOf": [',
     "tests/unit/test_ec1_review_boundaries.py::test_response_closure_invariant[submit]", "EC_RESPONSE_ROOT"),
    ("EC-response-submit", "schemas/ec1/responses.schema.json",
     '      "unevaluatedProperties": false\n    },\n    "status_response":',
     '      "unevaluatedProperties": true\n    },\n    "status_response":',
     "tests/unit/test_ec1_review_boundaries.py::test_response_closure_invariant[submit]", "EC_RESPONSE_CLOSURE"),
    ("EC-response-status", "schemas/ec1/responses.schema.json",
     '      "unevaluatedProperties": false\n    },\n    "cancel_response":',
     '      "unevaluatedProperties": true\n    },\n    "cancel_response":',
     "tests/unit/test_ec1_review_boundaries.py::test_response_closure_invariant[status]", "EC_RESPONSE_CLOSURE"),
    ("EC-response-cancel", "schemas/ec1/responses.schema.json",
     '      "unevaluatedProperties": false\n    },\n    "artifact":',
     '      "unevaluatedProperties": true\n    },\n    "artifact":',
     "tests/unit/test_ec1_review_boundaries.py::test_response_closure_invariant[cancel]", "EC_RESPONSE_CLOSURE"),
    ("EC-response-error", "schemas/ec1/responses.schema.json",
     '      "unevaluatedProperties": false\n    }\n  }',
     '      "unevaluatedProperties": true\n    }\n  }',
     "tests/unit/test_ec1_review_boundaries.py::test_response_closure_invariant[error]", "EC_RESPONSE_CLOSURE"),
    ("EC-receipt-worker-preimage", "tools/ec1/canonical.py",
     '"receipt_id", "job_id", "worker_id", "protocol_version"',
     '"receipt_id", "job_id", "protocol_version"',
     "tests/unit/test_ec1_review_boundaries.py::test_signed_worker_identity_invariant", "EC_RECEIPT_WORKER"),
    ("EC-receipt-worker-binding", "tools/ec1/provider.py",
     'or receipt["worker_id"] != principal.worker', 'or False',
     "tests/unit/test_ec1_review_boundaries.py::test_signed_worker_identity_invariant", "EC_RECEIPT_WORKER"),
    ("EC-cancel-schema-outcome", "tools/ec1/scenarios.py",
     'return {"status": outcome, "http_status": 200}',
     'return {"status": outcome, "outcome": outcome, "http_status": 200}',
     "tests/unit/test_ec1_review_boundaries.py::test_cancel_fixture_response_invariant", "EC_CANCEL_RESPONSE"),
    ("HARNESS-signal-propagation", "scripts/mutation_test.py",
     'interrupted=' + 'rc < 0 or 128 <= rc <= 192', 'interrupted=rc < 0',
     "tests/unit/test_review_worker_closure.py::test_supervisor_interruption_propagates_invariant", "REVIEW_SIGNAL_PROPAGATION"),
    ("HARNESS-signal-deferral", "scripts/mutation_supervisor.py",
     'signal.signal(sig, defer)', 'signal.signal(sig, interrupt)',
     "tests/unit/test_review_worker_closure.py::test_supervisor_defers_cleanup_signal_invariant", "REVIEW_SIGNAL_DEFERRED"),
    ("EC-retry-metadata", "tools/ec1/canonical.py",
     '"operation", "profile", "attempt_id"', '"message_id", "operation", "profile", "attempt_id"',
     "tests/unit/test_ec1_provider.py::test_retry_new_message_metadata_invariant", "EC_RETRY_METADATA"),
]
for kind, wire in (("submit", "submit_job_response"), ("status", "query_status_response"),
                   ("cancel", "cancel_job_response"), ("error", "error_response")):
    old = '"message_type": {"const": "' + wire + '"}'
    review_controls.append((
        "EC-dispatch-" + kind, "schemas/ec1/responses.schema.json",
        old, old.replace('"const"', '"default"'),
        "tests/unit/test_ec1_review_boundaries.py::test_response_dispatch_invariant[" + kind + "-" + wire + "]",
        "EC_RESPONSE_DISPATCH"))
for kind, wire in (("status", "query_status_response"), ("cancel", "cancel_job_response")):
    old = '"anyOf": [{"required": ["job_id"]}, {"required": ["attempt_id"]}],\n          "properties": {\n            "message_type": {"const": "' + wire + '"}'
    review_controls.append((
        "EC-dispatch-job-" + kind, "schemas/ec1/responses.schema.json",
        old, old.replace('"anyOf"', '"ignoredAnyOf"'),
        "tests/unit/test_ec1_review_boundaries.py::test_response_dispatch_invariant[" + kind + "-" + wire + "]",
        "EC_RESPONSE_DISPATCH"))
for component in ("freshness", "identity", "invocation"):
    review_controls.append((
        "CTL-malformed-" + component, "roles/agent_worker/files/validate_doctor_" + component + "_controller.py",
        "if not isinstance(report, dict):", "if False:",
        "tests/unit/test_review_worker_closure.py::test_controller_malformed_inputs_invariant",
        "REVIEW_CONTROLLER_MALFORMED"))
review_controls.append((
    "CTL-malformed-schema", "roles/agent_worker/files/validate_doctor_report_controller.py",
    "except (ValueError, UnicodeError):", "except UnicodeError:",
    "tests/unit/test_review_worker_closure.py::test_controller_malformed_inputs_invariant",
    "REVIEW_CONTROLLER_MALFORMED"))
for side, target in (("request", "schemas/ec1/artifact-receipt.schema.json"),
                     ("response", "schemas/ec1/responses.schema.json")):
    for field, limit in (("artifact_id", 256), ("transfer_token", 4096)):
        old = f'"{field}": {{\n          "type": "string",\n          "minLength": 1,\n          "maxLength": {limit}\n        }}'
        review_controls.append((
            "EC-artifact-reference-" + side + "-" + field, target, old,
            old.replace(f'"maxLength": {limit}', '"maxLength": 999999'),
            f"tests/unit/test_ec1_review_boundaries.py::test_artifact_reference_bounds_invariant[{field}-{side}]",
            "EC_ARTIFACT_REFERENCE_BOUND"))
for key, target, old, new, node, marker in review_controls:
    CRITICAL_MUTATIONS[key] = {
        "description": key, "target_file": target, "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest", node, "-q", "--tb=short"],
        "invariant_marker": marker, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

for numeric_name, target, old, new in [
    ("python", "tools/ec1/contract.py", "parse_float=number", "parse_float=float"),
    ("typescript", "tools/ec1/contract.ts", "exactNumber(match[0]);", "void match[0];"),
]:
    CRITICAL_MUTATIONS["EC-contract-numeric-" + numeric_name] = {
        "description": "Reject rounded fractional tokens in " + numeric_name,
        "target_file": target, "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/unit/test_ec1_numeric_tokens.py::test_contract_numeric_tokens_invariant", "-q", "--tb=short"],
        "invariant_marker": "EC_NUMERIC_FRACTION" if numeric_name == "python" else "EC_NUMERIC_TYPESCRIPT",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
    }

# The paired artifact-reference constraints must retain all four critical probes.
if (REPO_ROOT / "schemas/ec1/artifact-receipt.schema.json").exists():
    required_artifact_bounds = {
        "EC-artifact-reference-" + side + "-" + field
        for side in ("request", "response")
        for field in ("artifact_id", "transfer_token")
    }
    if not required_artifact_bounds <= set(CRITICAL_MUTATIONS):
        raise RuntimeError("Artifact reference critical mutations missing")

def validate_ada_registry(registry, existing):
    """Reject missing, unexpected, or conflicting ADA controls."""
    required = {f"ADA-M{i:02d}" for i in range(1, 117)}
    if set(registry) != required or set(registry) & set(existing):
        raise RuntimeError("ADA critical mutation registry missing or conflicting")


# Feature registries are mandatory whenever their production implementation exists.
# A missing or truncated registry must fail closed in the shared CI gate.
if (REPO_ROOT / "tools/ada/assurance.py").exists():
    sys.path.insert(0, str(REPO_ROOT))
    from tools.ada.mutations import register as register_ada_mutations

    ada_mutations: dict[str, Any] = {}
    register_ada_mutations(ada_mutations)
    validate_ada_registry(ada_mutations, CRITICAL_MUTATIONS)
    CRITICAL_MUTATIONS.update(ada_mutations)


CRITICAL_MUTATIONS["CTL-missing-report-diagnostics"] = {
    "description": "Preserve controller diagnostics when the worker report is absent",
    "target_file": "roles/agent_worker/tasks/main.yml",
    "mutation_type": "replace_exact",
    "mutation_value": {"old": '    stdin: "{{ agent_worker_doctor_slurp.content | default(\'\') }}"\n  register: agent_worker_controller_schema_validation', "new": '    stdin: "{{ agent_worker_doctor_slurp.content }}"\n  register: agent_worker_controller_schema_validation'},
    "test_command": [sys.executable, "-m", "pytest",
        "tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_missing_report_preserves_diagnostics",
        "-q", "--tb=short"],
    "invariant_marker": "CTL_MISSING_REPORT_DIAGNOSTICS",
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
    "expected_exit_code": 1,
}

CRITICAL_MUTATIONS['REVIEW-capability-mismatch'] = {
    "description": 'capability-mismatch', "target_file": 'roles/agent_worker/tasks/main.yml', "mutation_type": "replace_exact",
    "mutation_value": {"old": '      - agent_worker_enabled | bool == agent_worker_capability_enabled | bool', "new": '      - true # capability comparison disabled'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/integration/test_agent_worker_integration.py::TestControllerOrchestrationGating::test_capability_mismatch_blocks_role', "-q", "--tb=short"],
    "invariant_marker": 'CTL_CAPABILITY_MISMATCH',
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}

CRITICAL_MUTATIONS['REVIEW-advisory-serialization'] = {
    "description": 'advisory-serialization', "target_file": 'roles/agent_worker/files/agent_worker_doctor.py', "mutation_type": "replace_exact",
    "mutation_value": {"old": '        if self.mandatory is not True:', "new": '        if False:'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_review_worker_closure.py::test_advisory_serialization_invariant', "-q", "--tb=short"],
    "invariant_marker": 'REVIEW_ADVISORY_SERIALIZATION',
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}

CRITICAL_MUTATIONS['REVIEW-advisory-readiness'] = {
    "description": 'advisory-readiness', "target_file": 'roles/agent_worker/files/agent_worker_doctor.py', "mutation_type": "replace_exact",
    "mutation_value": {"old": '            elif not check.get("mandatory", True) and check.get("status") == FAIL:', "new": '            elif False:'},
    "test_command": [sys.executable, "-m", "pytest", 'tests/unit/test_review_worker_closure.py::test_advisory_readiness_invariant', "-q", "--tb=short"],
    "invariant_marker": 'REVIEW_ADVISORY_READINESS',
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}

CRITICAL_MUTATIONS["HARNESS-ada-registry"] = {
    "description": "Reject incomplete ADA registry at integration",
    "target_file": "scripts/mutation_test.py", "mutation_type": "replace_exact",
    "mutation_value": {
        "old": 'if set(registry) != required or set(registry) & set(existing):\n        raise RuntimeError("ADA critical mutation registry missing or conflicting")',
        "new": 'if set(registry) - required or set(registry) & set(existing):\n        raise RuntimeError("ADA critical mutation registry missing or conflicting")' },
    "test_command": [sys.executable, "-m", "pytest",
                     "tests/unit/test_mutation_classifier.py::test_required_ada_registry_invariant",
                     "-q", "--tb=short"],
    "invariant_marker": "HARNESS_ADA_REGISTRY",
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
    "expected_exit_code": 1,
}


CRITICAL_MUTATIONS["EC-unreconciled-attempt"] = {
    "description": "Reject a second admission of the same owner attempt",
    "target_file": "tools/ec1/provider.py", "mutation_type": "replace_exact",
    "mutation_value": {"old": '                          (owner, request["attempt_id"])).fetchone():\n                raise Denied("attempt_already_used", 409)',
                       "new": '                          (owner, request["attempt_id"])).fetchone():\n                pass # mutation bypass'},
    "test_command": [sys.executable, "-m", "pytest",
                     "tests/unit/test_ec1_provider.py::test_unknown_attempt_cannot_be_resubmitted_invariant",
                     "-q", "--tb=short"],
    "invariant_marker": "EC_UNRECONCILED_ATTEMPT",
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
    "expected_exit_code": 1,
}




for name, target, old, new, node, marker in [
    ("RELEASE-historical-authority", "scripts/release-bundle.py", "    if not historical:\n        spec_path = root /", "    if False:\n        spec_path = root /",
     "test_historical_release_does_not_authorize_current_source_invariant", "RELEASE_HISTORICAL_AUTHORITY"),
    ("GALAXY-legacy-entry", "tools/ada/incident_guard.py", "    return 1", "    return 0",
     "test_legacy_acquisition_is_blocked_invariant", "GALAXY_LEGACY_ENTRY_BLOCKED"),
]:
    CRITICAL_MUTATIONS[name] = {
        "description": marker, "target_file": target, "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest",
                         "tests/unit/test_release_acquisition_review_invariants.py::" + node, "-q", "--tb=short"],
        "invariant_marker": marker,
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

CRITICAL_MUTATIONS["HARNESS-cli-registry-parity"] = {
    "description": "CLI executes only after the complete registry is populated",
    "target_file": "scripts/mutation_test.py", "mutation_type": "replace_exact",
    "mutation_value": {
        "old": 'for name, target, old, new, node, marker in [\n    ("RELEASE-historical-authority"',
        "new": 'if __name__ == "__main__":\n    main()\n\nfor name, target, old, new, node, marker in [\n    ("RELEASE-historical-authority"'},
    "test_command": [sys.executable, "-m", "pytest",
        "tests/unit/test_release_acquisition_review_invariants.py::test_cli_registry_matches_import_invariant",
        "-q", "--tb=short"],
    "invariant_marker": "HARNESS_CLI_REGISTRY_PARITY",
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
    "expected_exit_code": 1,
}


for name, target, old, new, node, marker in [
    ("EC-transport-numbers", "tools/ec1/transport.py", 'obj = parse_unique(data.decode("utf-8"))',
     'obj = json.loads(data.decode("utf-8"))', "tests/unit/test_ec1_transport_review.py::test_exact_transport_numbers_invariant", "EC_TRANSPORT_NUMBERS"),
    ("EC-transport-error-envelope", "tools/ec1/transport.py", 'return {**envelope, "message_type": "error_response", "status": "rejected", "failure_class": failure}',
     'return {"failure_class": failure}', "tests/unit/test_ec1_transport_review.py::test_post_handler_emits_valid_responses_invariant", "EC_POST_RESPONSE"),
    ("EC-transport-success-envelope", "tools/ec1/transport.py", '"status": "accepted" if state == "admitted" else state, "cached_result": cached',
     '"state": state, "cached": cached', "tests/unit/test_ec1_transport_review.py::test_post_handler_emits_valid_responses_invariant", "EC_POST_RESPONSE"),
    ("EC-discovery-dispatch", "schemas/ec1/responses.schema.json", '    {\n      "$ref": "#/definitions/discovery_response"\n    },\n', '',
     "tests/unit/test_ec1_transport_review.py::test_discovery_response_invariant", "EC_DISCOVERY_RESPONSE"),
]:
    CRITICAL_MUTATIONS[name] = {
        "description": marker, "target_file": target, "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest", node, "-q", "--tb=short"],
        "invariant_marker": marker, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }



for name, target, old, new, node, marker in [
    ("EW-advisory-aggregation", "roles/agent_worker/files/agent_worker_doctor.py",
     '"status": WARN if confinement_status == FAIL else confinement_status,',
     '"status": confinement_status,', "tests/unit/test_review_worker_closure.py::test_advisory_readiness_invariant",
     "REVIEW_ADVISORY_READINESS"),
    ("EC-qualifier-numbers", "tools/ec1/qualify.py", "    return parse_unique(path.read_text())",
     "    return json.loads(path.read_text())", "tests/unit/test_ec1_transport_review.py::test_qualifier_load_preserves_numeric_tokens_invariant",
     "EC_QUALIFIER_NUMBERS"),
    ("EC-vector-generator", "tools/ec1/generate-contract-vectors.py",
     "add('integral exponent', base, raw=raw.replace(", "add('omitted integral exponent', base, False, raw=raw.replace(",
     "tests/unit/test_ec1_manifest_contract.py::test_vector_generator_reproduces_invariant", "EC_VECTOR_GENERATOR"),
    ("GALAXY-guard-failure-masking", ".github/workflows/quality.yml",
     "        run: /usr/bin/python3 -B -m tools.ada.incident_guard", "        continue-on-error: true\n        run: /usr/bin/python3 -B -m tools.ada.incident_guard",
     "tests/unit/test_galaxy_containment.py::test_ci_and_make", "GALAXY_CI"),
]:
    CRITICAL_MUTATIONS[name] = {
        "description": marker, "target_file": target, "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest", node, "-q", "--tb=short"],
        "invariant_marker": marker, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }


for field, node in [
    ("lease_id", "lease_id-lease"),
    ("lease_epoch", "lease_epoch-1"),
    ("fencing_token", "fencing_token-token"),
]:
    CRITICAL_MUTATIONS["EC-discovery-no-" + field] = {
        "description": "Discovery cannot grant " + field,
        "target_file": "schemas/ec1/responses.schema.json", "mutation_type": "replace_exact",
        "mutation_value": {"old": '"' + field + '": false', "new": '"' + field + '": true'},
        "test_command": [sys.executable, "-m", "pytest",
            "tests/unit/test_ec1_transport_review.py::test_discovery_no_grant_invariant[" + node + "]", "-q", "--tb=short"],
        "invariant_marker": "EC_DISCOVERY_NO_GRANT",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
    }

for name, target, old, new, node, marker in [
    ("EC-timeout-partial-digest", "tools/ec1/transport.py",
     'except TimeoutError:\n                data = b"".join(chunks)',
     'except TimeoutError:\n                data = b""',
     "tests/unit/test_ec1_transport_review.py::test_partial_timeout_digest_invariant", "EC_TIMEOUT_PARTIAL_DIGEST"),
    ("RELEASE-epq-bound-selection", "Makefile",
     "@bundle=$$($(VENV_PYTHON) -c 'from scripts.assurance_case import ROOT, latest_manifest; print(latest_manifest(ROOT).parent)')",
     "@bundle=$$(find evidence/releases -mindepth 1 -maxdepth 1 -type d | head -n 1)",
     "tests/unit/test_review_documentation.py::test_bound_release_make_targets_invariant", "RELEASE_BOUND_SELECTION"),
    ("RELEASE-ci-bound-selection", "Makefile",
     "\n\tbundle=$$($(VENV_PYTHON) -c 'from scripts.assurance_case import ROOT, latest_manifest; print(latest_manifest(ROOT).parent)')",
     "\n\tbundle=$$(find evidence/releases -mindepth 1 -maxdepth 1 -type d | head -n 1)",
     "tests/unit/test_review_documentation.py::test_bound_release_make_targets_invariant", "RELEASE_BOUND_SELECTION"),
]:
    CRITICAL_MUTATIONS[name] = {
        "description": marker, "target_file": target, "mutation_type": "replace_exact",
        "mutation_value": {"old": old, "new": new},
        "test_command": [sys.executable, "-m", "pytest", node, "-q", "--tb=short"],
        "invariant_marker": marker, "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }

CRITICAL_MUTATIONS["HARNESS-pytest-temp-isolation"] = {
    "description": "Isolate pytest temporary directories for every subprocess",
    "target_file": "scripts/mutation_test.py", "mutation_type": "replace_exact",
    "mutation_value": {"old": '        env[' + '"PYTEST_DEBUG_TEMPROOT"' + '] = pytest_root',
                       "new": '        env.pop("PYTEST_DEBUG_TEMPROOT", None)'},
    "test_command": [sys.executable, "-m", "pytest",
        "tests/unit/test_mutation_classifier.py::test_subprocess_temporary_roots_are_isolated_invariant", "-q", "--tb=short"],
    "invariant_marker": "HARNESS_TEMP_ROOT_ISOLATION",
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation", "expected_exit_code": 1,
}

# Bind response-schema controls to specific JSON locations. The schema uses
# expanded formatting, so textual fragments cannot identify these boundaries.
def bind_response_schema_controls():
    path = REPO_ROOT / "schemas/ec1/responses.schema.json"
    source = path.read_text()
    schema = json.loads(source)
    if source != json.dumps(schema, indent=2) + "\n":
        raise RuntimeError("Unexpected response schema serialization")
    locations = {
        "EC-bound-responses-worker_id": ("base_response/properties/worker_id/maxLength", None),
    }
    for field in ("message_id", "invocation_id", "correlation_id", "lease_id", "fencing_token"):
        locations["EC-additional-bound-responses-" + field + "-0"] = (
            "base_response/properties/" + field + "/maxLength", 257 if field.endswith("_id") and field not in ("lease_id",) else 129)
    for field in ("lease_id", "fencing_token", "receipt_id", "signature_key_id"):
        locations["EC-additional-bound-responses-" + field + ("-1" if field in ("lease_id", "fencing_token") else "-0")] = (
            "receipt/properties/" + field + "/maxLength", 129 if field in ("lease_id", "fencing_token") else 257)
    for index, kind in enumerate(("submit", "status", "cancel")):
        locations["EC-additional-bound-responses-job_id-" + str(index)] = (
            kind + "_response/allOf/1/properties/job_id/maxLength", 129)
    for kind in ("submit", "status", "cancel", "error"):
        locations["EC-dispatch-" + kind] = (
            kind + "_response/allOf/1/properties/message_type/const", "default")
    for kind in ("status", "cancel"):
        locations["EC-dispatch-job-" + kind] = (kind + "_response/allOf/1/anyOf", None)
    locations["EC-response-error"] = ("error_response/unevaluatedProperties", True)
    locations["EC-response-discovery"] = ("discovery_response/unevaluatedProperties", True)
    CRITICAL_MUTATIONS["EC-response-discovery"] = {
        "description": "Close discovery responses to unauthorized fields",
        "target_file": "schemas/ec1/responses.schema.json",
        "mutation_type": "replace_exact",
        "test_command": [sys.executable, "-m", "pytest",
            "tests/unit/test_ec1_transport_review.py::test_discovery_response_invariant", "-q", "--tb=short"],
        "invariant_marker": "EC_DISCOVERY_RESPONSE",
        "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
        "expected_exit_code": 1,
    }
    import copy
    for name, (location, value) in locations.items():
        changed = copy.deepcopy(schema)
        parts = ["definitions", *location.split("/")]
        parent = changed
        for part in parts[:-1]:
            parent = parent[int(part)] if isinstance(parent, list) else parent[part]
        key = parts[-1]
        if value == "default":
            parent["default"] = parent.pop(key)
        elif value is None:
            del parent[key]
        else:
            parent[key] = value
        replacement = json.dumps(changed, indent=2) + "\n"
        CRITICAL_MUTATIONS[name]["mutation_value"] = {"old": source, "new": replacement}


bind_response_schema_controls()
CRITICAL_MUTATIONS["CLOSURE-tls-duplicates"]["mutation_value"] = {
    "old": 'obj = parse_unique(data.decode("utf-8"))',
    "new": 'obj = json.loads(data.decode("utf-8"))',
}


CRITICAL_MUTATIONS["EC-cancel-terminal-outcome"] = {
    "description": "Preserve the durable terminal outcome on cancellation",
    "target_file": "tools/ec1/provider.py",
    "mutation_type": "replace_exact",
    "mutation_value": {"old": '                    return row["state"]',
                       "new": '                    return "completed"'},
    "test_command": [sys.executable, "-m", "pytest",
        "tests/unit/test_ec1_provider.py::test_cancel_preserves_terminal_outcome_invariant[failed]",
        "-q", "--tb=short"],
    "invariant_marker": "EC_CANCEL_TERMINAL_OUTCOME",
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
    "expected_exit_code": 1,
}

# Each artifact operation repeats its identity fields in its own schema.
# Bind each probe to its own definition, including the receipt verification request.
def bind_artifact_identity_controls():
    path = REPO_ROOT / "schemas/ec1/artifact-receipt.schema.json"
    source = path.read_text()
    for name, definition in (("artifact-fetch", "fetch_artifact"),
                             ("artifact-write", "write_artifact"),
                             ("receipt-verify", "verify_receipt")):
        start = source.index(f'    "{definition}": {{')
        next_definition = source.find('\n    "', start + 5)
        end = len(source) if next_definition < 0 else next_definition
        for field in ("worker_id", "client_id"):
            fragment = f'"{field}": {{\n          "type": "string",\n          "minLength": 1,\n          "maxLength": 256'
            section = source[start:end]
            if section.count(fragment) != 1:
                raise RuntimeError("Unexpected artifact identity schema layout")
            replacement = section.replace(fragment, fragment.replace(',\n          "maxLength": 256', ''))
            key = f"EC-bound-{name}-{field}"
            CRITICAL_MUTATIONS[key] = {
                "description": f"Bound {name} {field}",
                "target_file": "schemas/ec1/artifact-receipt.schema.json",
                "mutation_type": "replace_exact",
                "mutation_value": {"old": source, "new": source[:start] + replacement + source[end:]},
                "test_command": [sys.executable, "-m", "pytest",
                    f"tests/unit/test_ec1_provider.py::test_identity_bound_invariant[{name}-{field}]",
                    "-q", "--tb=short"],
                "invariant_marker": "EC_IDENTITY_BOUND",
                "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
                "expected_exit_code": 1,
            }


bind_artifact_identity_controls()


def bind_epq10_controls() -> None:
    cases = {
        "rule": ("and expected_names == live_names and not not_ok", "and not not_ok"),
        "unknown": ('valid_mapping(mapping.get(a), slos.get("targets", {}))', "mapping.get(a)"),
        "digest": ('and rendered_hashes[name] == live_dashboards.get(name)', 'and name in live_dashboards'),
        "extra": ("set(rendered_hashes) | set(live_dashboards)", "set(rendered_hashes)"),
        "draft": ('and spec.get("status") == "active"', "and True"),
        "unbound": ("and bool(release_digest) and", "and True and"),
    }
    for case, (old, new) in cases.items():
        marker = f"EPQ10_{case.upper()}"
        CRITICAL_MUTATIONS[f"EPQ10-{case}"] = {
            "description": marker,
            "target_file": "scripts/epq_observability_snapshot.py",
            "mutation_type": "replace_exact",
            "mutation_value": {"old": old, "new": new},
            "test_command": [sys.executable, "-m", "pytest",
                             f"tests/test_epq_observability_snapshot.py::test_snapshot_gate[{case}]",
                             "-q", "--tb=short"],
            "invariant_marker": marker,
            "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
            "expected_exit_code": 1,
        }


CRITICAL_MUTATIONS["EPQ05-public-methods"] = {
    "description": "EPQ05_DISCOVERY_POLICY",
    "target_file": "spec/aihost-system.spec.yml",
    "mutation_type": "replace_exact",
    "mutation_value": {"old": "allowed_methods: [GET, HEAD]", "new": "allowed_methods: [GET, HEAD, POST]"},
    "test_command": [sys.executable, "-m", "pytest",
                     "tests/test_discovery_policy.py::test_public_discovery_policy", "-q", "--tb=short"],
    "invariant_marker": "EPQ05_DISCOVERY_POLICY",
    "expected_failure_type": "scripts.invariant_evidence.InvariantViolation",
    "expected_exit_code": 1,
}


bind_epq10_controls()


if __name__ == "__main__":
    main()
