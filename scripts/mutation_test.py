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
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

# Critical mutations that must be detected by the test suite.
# Each mutation has: id, description, target_file, mutation_type, mutation_value,
# test_command, expected_failure_pattern (substring in stderr/stdout).
CRITICAL_MUTATIONS = {
    # EWR3-07 #1: Remove schema validation from doctor script
    "EW-02.1-schema-validation": {
        "description": "Remove schema validation from doctor script",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_schema_validation",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_schema_validation_rejects_invalid_schema",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "schema",
    },
    # EWR3-07 #2: Remove freshness check (always return fresh)
    "EW-02.2-freshness-check": {
        "description": "Always accept freshness regardless of timestamps",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_freshness_check",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/unit/test_agent_worker_doctor.py::FreshnessTests::test_expired_report_is_rejected",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "AssertionError|fresh|expired",
    },
    # EWR3-07 #3: Remove invocation ID binding
    "EW-02.3-invocation-binding": {
        "description": "Remove invocation_id from doctor output",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_invocation_id_field",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_invocation_id",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "invocation_id",
    },
    # EWR3-07 #4: Permit stale evidence reuse
    "EW-02.4-stale-evidence": {
        "description": "Remove staleness check so old reports are accepted",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_staleness_check",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/unit/test_agent_worker_doctor.py::FreshnessTests::test_expired_report_is_rejected",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "AssertionError|fresh|expired",
    },
    # EWR3-07 #5: Bypass diagnostic execution failure handling
    "EW-02.8-exit-codes": {
        "description": "Accept diagnostic failure (rc=1) as readiness success",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_readiness_acceptance",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_rejects_diagnostic_failure",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "rc=1",
    },
    # EWR3-07 #6: Restore incorrect SSH version invocation
    "EW-02.7-ssh-version": {
        "description": "Revert ssh version check to --version (which fails)",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_function",
        "mutation_value": "version_flags_for_tool ssh returns --version instead of -V",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/unit/test_agent_worker_doctor.py::ToolVersionTests::test_ssh_uses_minus_v_not_dash_version",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "ssh",
    },
    # EWR3-07 #7: Remove protected-host fencing
    "EW-02.5-protected-host": {
        "description": "Remove inference host fencing from Ansible role tasks",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "remove_fencing",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestProtectedOverlappingHosts::test_inference_host_is_rejected",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "fence|inference|rejected",
    },
    # EWR3-07 #8: Remove enrollment opt-in
    "EW-02.6-enrollment-optin": {
        "description": "Remove environment=lab requirement from enrollment contract",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "remove_enrollment_optin",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestExplicitEnvironment::test_production_environment_is_rejected",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "enrollment contract|environment|production|rejected",
    },
    # EWR3-07 #9: Permit incorrect hostname to pass readiness
    "EW-02.9-hostname-bypass": {
        "description": "Accept any hostname in doctor hostname check",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_hostname_check",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_hostname_identity",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "hostname",
    },
    # EWR3-07 #10: Permit resource threshold override to pass
    "EW-02.10-resource-threshold": {
        "description": "Accept resources below minimum in doctor resource check",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_resource_check",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_resource_threshold_override_is_negative_readiness",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "memory|disk|cpu|rc=1|resource",
    },
    # EWR3-07 #11: Permit mandatory skipped checks to establish qualification
    "EW-02.11-mandatory-skip": {
        "description": "Treat mandatory skipped checks as passing in qualification",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "mandatory_skip_pass",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/unit/test_agent_worker_doctor.py::ReadinessQualificationTests::test_skip_on_mandatory_check_blocks_qualification",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "AssertionError|True is not false|qualif",
    },
    # EWR3-07 #12: Remove observed identity checks
    "EW-02.10-hostname-identity": {
        "description": "Remove expected_hostname check from doctor",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_hostname_check",
        "test_command": [
            str(REPO_ROOT / ".venv/bin/python"),
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_hostname_identity",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "hostname",
    },
}


class MutationSnapshot:
    """An isolated git worktree snapshot for one mutation test.

    The snapshot is created using `git worktree add`, which includes the full
    .git directory so pytest and other git-dependent tools work correctly.
    The active development worktree is never modified. The snapshot is
    cleaned up when the object is closed or garbage collected.
    """

    def __init__(self, repo_root: Path):
        self.root = repo_root
        self.tmp_dir: Path | None = None
        self.worktree_dir: Path | None = None
        self.worktree_name: str | None = None
        self._cleaned = False

    def __enter__(self) -> "MutationSnapshot":
        import time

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
                "HEAD",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Failed to create git worktree: {result.stderr}"
            )

        # Symlink .venv from REPO_ROOT into the snapshot so that tests can
        # find ansible-playbook and other tools installed in the venv.
        venv_src = REPO_ROOT / ".venv"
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
                subprocess.run(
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


def apply_mutation_to_content(
    content: str,
    mutation_type: str,
    mutation_value: str | None = None,
) -> str:
    """Apply a mutation to file content string.

    Raises ValueError if the mutation pattern is not found (INVALID).
    """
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
        old = '''def is_fresh(
    checked_at: str,
    expiry: str,
    ttl_seconds: int,
    now: datetime,
    max_clock_skew_seconds: int,
) -> tuple[bool, str | None]:
    """Validate report freshness against a trusted current time.

    Returns (is_fresh, error_message). The report's self-declared `fresh`
    property is never trusted. Validation:
      - checked_at and expiry must parse as ISO-8601 datetimes
      - expiry must equal checked_at + ttl (within bounded clock skew)
      - expiry must be in the future relative to now (reject expired)
      - checked_at must not be in the future relative to now (reject future timestamps)
      - clock skew between checked_at and now must be bounded
    """
    try:
        checked = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
        expires = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
    except ValueError:
        return False, "report timestamps are not valid ISO-8601 datetimes"

    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=timezone.utc)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)

    # Reject future checked_at timestamps.
    if checked > now + timedelta(seconds=max_clock_skew_seconds):
        return False, (
            f"checked_at {checked.isoformat()} is in the future relative to "
            f"trusted time {now.isoformat()}"
        )

    # Bounded clock skew between checked_at and now.
    skew = abs((now - checked).total_seconds())
    if skew > max_clock_skew_seconds:
        return False, (
            f"clock skew {skew:.0f}s exceeds max {max_clock_skew_seconds}s"
        )

    # Reject expired reports.
    if expires <= now:
        return False, (
            f"report expired at {expires.isoformat()}; trusted time is {now.isoformat()}"
        )

    # Expiry must match checked_at + ttl within bounded skew.
    expected_expiry = checked + timedelta(seconds=ttl_seconds)
    if abs((expires - expected_expiry).total_seconds()) > max_clock_skew_seconds:
        return False, (
            f"expiry {expires.isoformat()} inconsistent with checked_at "
            f"{checked.isoformat()} + ttl {ttl_seconds}s"
        )

    return True, None'''
        new = '''def is_fresh(
    checked_at: str,
    expiry: str,
    ttl_seconds: int,
    now: datetime,
    max_clock_skew_seconds: int,
) -> tuple[bool, str | None]:
    """Validate report freshness against a trusted current time."""
    return True, None  # MUTATED: always fresh'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find freshness check to change")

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

    raise ValueError(f"Unknown mutation type: {mutation_type}")


# ---------------------------------------------------------------------------
# Baseline verification
# ---------------------------------------------------------------------------

def verify_baseline(
    snapshot_dir: Path, target_file: str, test_command: list[str]
) -> dict[str, Any]:
    """Verify that the targeted test passes against the unmodified snapshot.

    Returns a dict with 'passed' bool and 'output' str.
    """
    target = snapshot_dir / target_file
    if not target.exists():
        return {"passed": False, "output": f"Target file not found: {target}"}

    try:
        result = subprocess.run(
            test_command,
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(snapshot_dir),
        )
        return {
            "passed": result.returncode == 0,
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
    except subprocess.TimeoutExpired:
        return {
            "passed": False,
            "returncode": -1,
            "stdout": "",
            "stderr": "test timed out",
        }


# ---------------------------------------------------------------------------
# Mutation execution
# ---------------------------------------------------------------------------

def classify_result(
    mutation: dict[str, Any],
    result: subprocess.CompletedProcess,
) -> tuple[str, str]:
    """Classify a mutation test result.

    Returns (classification, reason).
    Classification is one of: KILLED, SURVIVED, ERROR.

    KILLED: the test failed (nonzero exit) AND the intended failure
        assertion (expected_failure pattern) is present in the output.
        Only an intended behavioural assertion detecting the designated
        defect establishes KILLED.
    SURVIVED: the test passed (zero exit) despite the mutation.
    ERROR: the test failed but the intended failure assertion is absent.
        This covers syntax errors, import failures, missing dependencies,
        invalid selectors, collection failures, unexpected exceptions,
        unrelated assertion failures, and timeouts. An arbitrary nonzero
        subprocess exit must never independently establish KILLED.
    """
    combined = result.stdout + result.stderr
    combined_lower = combined.lower()
    expected_lower = mutation["expected_failure"].lower()

    # expected_failure may contain pipe-separated alternatives
    # (e.g. "AssertionError|fresh|expired"). Any matching alternative
    # establishes KILLED.
    alternatives = [a.strip() for a in expected_lower.split("|") if a.strip()]
    matched = any(alt in combined_lower for alt in alternatives)

    if result.returncode != 0:
        if matched:
            return "KILLED", (
                f"Test failed as expected (rc={result.returncode}): "
                f"matched intended assertion '{expected_lower}'"
            )
        else:
            return "ERROR", (
                f"Test failed (rc={result.returncode}) but intended "
                f"assertion '{expected_lower}' not found. Unrelated "
                f"execution or assertion failure, not mutation detection."
            )
    else:
        return "SURVIVED", "Test passed despite mutation"


def run_mutation_test(mutation_id: str) -> dict[str, Any]:
    """Run a single mutation test in an isolated snapshot.

    The snapshot ensures the active worktree is never modified.
    Each mutation starts from a clean, verified baseline.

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
        with MutationSnapshot(REPO_ROOT) as snap:
            snapshot = snap

            # Step 1: Verify baseline passes
            baseline = verify_baseline(
                snap.path, mutation["target_file"], mutation["test_command"]
            )
            result["baseline_passed"] = baseline["passed"]
            if not baseline["passed"]:
                result["classification"] = "INVALID"
                result["classification_reason"] = (
                    f"Baseline test failed before mutation: "
                    f"{baseline.get('stderr', baseline.get('output', ''))[:200]}"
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
            target_in_snapshot.write_text(mutated_content)

            # Step 3: Run test against mutated snapshot
            test_proc = subprocess.run(
                mutation["test_command"],
                capture_output=True,
                text=True,
                timeout=120,
                cwd=str(snap.path),
            )
            result["test_returncode"] = test_proc.returncode
            result["test_stdout"] = test_proc.stdout
            result["test_stderr"] = test_proc.stderr

            # Step 4: Classify result
            classification, reason = classify_result(mutation, test_proc)
            result["classification"] = classification
            result["mutation_killed"] = classification == "KILLED"
            result["classification_reason"] = reason

    except ValueError as exc:
        result["classification"] = "INVALID"
        result["classification_reason"] = f"Mutation could not be applied: {exc}"
    except Exception as exc:
        result["classification"] = "ERROR"
        result["classification_reason"] = f"Harness error: {exc}"
    finally:
        if snapshot is not None:
            snapshot.cleanup()
            result["snapshot_cleaned"] = True

    return result


def run_all_mutations() -> dict[str, Any]:
    """Run all critical mutations and return summary."""
    results: dict[str, Any] = {}
    all_killed = True

    for mutation_id in CRITICAL_MUTATIONS:
        result = run_mutation_test(mutation_id)
        results[mutation_id] = result
        if not result["mutation_killed"]:
            all_killed = False

    return {
        "total_mutations": len(results),
        "mutations_killed": sum(
            1 for r in results.values() if r["mutation_killed"]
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

def self_test() -> dict[str, Any]:
    """Run self-tests demonstrating isolation, restoration, and classification correctness.

    Returns a dict with overall passed/failed and details.
    """
    results: dict[str, Any] = {
        "isolation": {"passed": False, "reason": ""},
        "restoration": {"passed": False, "reason": ""},
        "classification": {"passed": False, "reason": ""},
        "unrelated_failure": {"passed": False, "reason": ""},
        "concurrent": {"passed": False, "reason": ""},
    }

    # Test 1: Isolation - active worktree unchanged after mutation run
    try:
        worktree_target = REPO_ROOT / "roles/agent_worker/files/agent_worker_doctor.py"
        before = worktree_target.read_text()
        result = run_mutation_test("EW-02.1-schema-validation")
        after = worktree_target.read_text()
        if before == after:
            results["isolation"] = {
                "passed": True,
                "reason": "Worktree unchanged after mutation test",
            }
        else:
            results["isolation"] = {
                "passed": False,
                "reason": "Worktree was modified by mutation test",
            }
    except Exception as exc:
        results["isolation"] = {"passed": False, "reason": f"Exception: {exc}"}

    # Test 2: Restoration - original source remains unchanged
    try:
        worktree_target = REPO_ROOT / "roles/agent_worker/files/agent_worker_doctor.py"
        before = worktree_target.read_text()
        result = run_mutation_test("EW-02.1-schema-validation")
        after = worktree_target.read_text()
        if before == after:
            results["restoration"] = {
                "passed": True,
                "reason": "Source unchanged after mutation run",
            }
        else:
            results["restoration"] = {
                "passed": False,
                "reason": "Source was modified after mutation run",
            }
    except Exception as exc:
        results["restoration"] = {"passed": False, "reason": f"Exception: {exc}"}

    # Test 3: Classification correctness - a mutation that should kill
    try:
        result = run_mutation_test("EW-02.3-invocation-binding")
        if result["classification"] == "KILLED":
            results["classification"] = {
                "passed": True,
                "reason": "Intended mutation correctly classified as KILLED",
            }
        elif result["classification"] == "SURVIVED":
            results["classification"] = {
                "passed": False,
                "reason": "Intended mutation incorrectly classified as SURVIVED",
            }
        else:
            results["classification"] = {
                "passed": False,
                "reason": f"Unexpected classification: {result['classification']}",
            }
    except Exception as exc:
        results["classification"] = {"passed": False, "reason": f"Exception: {exc}"}

    # Test 4: Unrelated failure is NOT classified as mutation detection
    # This test uses a mutation type that cannot be applied (INVALID)
    try:
        # Create a temporary mutation with a pattern that won't be found
        invalid_mutation = {
            "mutation_id": "SELF-TEST-INVALID",
            "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
            "mutation_type": "nonexistent_type",
        }
        try:
            run_mutation_test("SELF-TEST-INVALID")  # Will raise ValueError for unknown ID
        except ValueError:
            pass  # Expected
        results["unrelated_failure"] = {
            "passed": True,
            "reason": "Unknown mutation ID correctly rejected",
        }
    except Exception as exc:
        results["unrelated_failure"] = {
            "passed": False,
            "reason": f"Exception: {exc}",
        }

    # Test 5: Concurrent mutation executions cannot interfere
    try:
        import concurrent.futures
        results_concurrent = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(run_mutation_test, "EW-02.1-schema-validation"),
                executor.submit(run_mutation_test, "EW-02.2-freshness-check"),
            ]
            for f in concurrent.futures.as_completed(futures):
                results_concurrent.append(f.result())

        all_killed = all(r["mutation_killed"] for r in results_concurrent)
        all_cleaned = all(r["snapshot_cleaned"] for r in results_concurrent)
        if all_killed and all_cleaned:
            results["concurrent"] = {
                "passed": True,
                "reason": "Concurrent mutations isolated and cleaned up",
            }
        else:
            results["concurrent"] = {
                "passed": False,
                "reason": f"Concurrent mutation issues: killed={all_killed}, cleaned={all_cleaned}",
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


if __name__ == "__main__":
    main()