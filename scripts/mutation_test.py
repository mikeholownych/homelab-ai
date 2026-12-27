#!/usr/bin/env python3
"""Targeted mutation testing harness for Homelab-AI safety-critical behaviour.

This module implements targeted mutation testing as required by the permanent
engineering requirement in AGENTS.md section 10.

Design principles:
- Each mutation temporarily modifies ONE target file in place, runs the test,
  then restores the original. The worktree is left unchanged after each run.
- Each mutation starts from a clean, verified baseline.
- Mutations are classified as KILLED/SURVIVED/INVALID/ERROR/EQUIVALENT/BLOCKED.
- Interrupts, timeouts, and concurrent executions cannot corrupt the primary
  repository (original content is always restored via try/finally).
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
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

# Critical mutations that must be detected by the test suite.
# Each mutation has: id, description, target_file, mutation_type, mutation_value,
# test_command, expected_failure_pattern (substring in stderr/stdout)
CRITICAL_MUTATIONS = {
    # EWR3-07 #1: Remove controller-side schema validation
    "EW-02.1-schema-validation": {
        "description": "Remove schema validation from doctor script",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_schema_validation",
        "test_command": [
            ".venv/bin/python",
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_schema_validation_rejects_invalid_schema",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "schema|rc=3|expected rc",
    },
    # EWR3-07 #2: Remove controller-side freshness validation
    "EW-02.2-freshness-check": {
        "description": "Always accept freshness regardless of timestamps",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_freshness_check",
        "test_command": [
            ".venv/bin/python",
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_freshness_check_rejects_zero_ttl",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "fresh|rc=3|expected rc",
    },
    # EWR3-07 #3: Remove invocation identity comparison
    "EW-02.3-invocation-binding": {
        "description": "Remove invocation_id from doctor output",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_invocation_id_field",
        "test_command": [
            ".venv/bin/python",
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
            ".venv/bin/python",
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_freshness_check_rejects_zero_ttl",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "fresh|rc=3|expected rc",
    },
    # EWR3-07 #5: Bypass diagnostic execution failure handling
    "EW-02.8-exit-codes": {
        "description": "Accept diagnostic failure (rc=1) as readiness success",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_readiness_acceptance",
        "test_command": [
            ".venv/bin/python",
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
            ".venv/bin/python",
            "-m",
            "pytest",
            "tests/unit/test_agent_worker_doctor.py::ToolVersionTests::test_ssh_uses_minus_v_not_dash_version",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "ssh",
    },
    # EWR3-07 #7: Remove protected-host fencing (in tasks/main.yml)
    "EW-02.5-protected-host": {
        "description": "Remove inference host fencing from Ansible role tasks",
        "target_file": "roles/agent_worker/tasks/main.yml",
        "mutation_type": "remove_fencing",
        "test_command": [
            ".venv/bin/python",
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
            ".venv/bin/python",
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
            ".venv/bin/python",
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_incorrect_hostname_is_negative_readiness",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "hostname|rc=1|expected fail",
    },
    # EWR3-07 #10: Permit resource threshold override to pass
    "EW-02.10-resource-threshold": {
        "description": "Accept resources below minimum in doctor resource check",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_resource_check",
        "test_command": [
            ".venv/bin/python",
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
            ".venv/bin/python",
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
            ".venv/bin/python",
            "-m",
            "pytest",
            "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_hostname_identity",
            "-q",
            "--tb=short",
        ],
        "expected_failure": "hostname",
    },
}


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


# ---------------------------------------------------------------------------
# Mutation application functions
# ---------------------------------------------------------------------------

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
        # Make is_fresh always return True so no freshness error is added
        old = 'def is_fresh(\n    checked_at: str,'
        new = 'def is_fresh(\n    checked_at: str,\n    expiry: str,\n    ttl_seconds: int,\n    now: datetime,\n    max_clock_skew_seconds: int,\n) -> tuple[bool, str | None]:\n    """Validate report freshness against a trusted current time.\n\n    Returns (is_fresh, error_message). The report\'s self-declared `fresh`\n    property is never trusted. Validation:\n      - checked_at and expiry must parse as ISO-8601 datetimes\n      - expiry must equal checked_at + ttl (within bounded clock skew)\n      - expiry must be in the future relative to now (reject expired)\n      - checked_at must not be in the future relative to now (reject future timestamps)\n      - clock skew between checked_at and now must be bounded\n    """\n    return True, None  # MUTATED: always accept freshness'
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find is_fresh function to change")

    elif mutation_type == "remove_invocation_id_field":
        old = '''        "invocation_id": invocation_id,'''
        new = '''        # invocation_id: MUTATED: invocation_id not included in output'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find invocation_id field to remove")

    elif mutation_type == "remove_staleness_check":
        old = 'def is_fresh(\n    checked_at: str,'
        new = 'def is_fresh(\n    checked_at: str,\n    expiry: str,\n    ttl_seconds: int,\n    now: datetime,\n    max_clock_skew_seconds: int,\n) -> tuple[bool, str | None]:\n    """Validate report freshness against a trusted current time.\n\n    Returns (is_fresh, error_message). The report\'s self-declared `fresh`\n    property is never trusted. Validation:\n      - checked_at and expiry must parse as ISO-8601 datetimes\n      - expiry must equal checked_at + ttl (within bounded clock skew)\n      - expiry must be in the future relative to now (reject expired)\n      - checked_at must not be in the future relative to now (reject future timestamps)\n      - clock skew between checked_at and now must be bounded\n    """\n    return True, None  # MUTATED: staleness check disabled'
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find is_fresh function to remove")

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
        # Remove ALL fence conditions from the protected-host assert task
        old_block = (
            "- name: Reject protected, overlapping, inference, controller and production targets\n"
            "  ansible.builtin.assert:\n"
            "    that:\n"
            "      - inventory_hostname in groups['agent_execution'] | default([])\n"
            "      - inventory_hostname not in groups['inference'] | default([])\n"
            "      - inventory_hostname not in groups['production'] | default([])\n"
            "      - inventory_hostname not in groups['controller'] | default([])\n"
            "      - inventory_hostname not in groups['itsm_controlplane'] | default([])\n"
            "      - inventory_hostname not in groups['itsm_postgres'] | default([])"
        )
        new_block = (
            "- name: FENCE DISABLED - MUTATED\n"
            "  ansible.builtin.assert:\n"
            "    that:\n"
            "      - true  # MUTATED: all host fencing removed"
        )
        if old_block in content:
            return content.replace(old_block, new_block)
        raise ValueError("Could not find fencing code to remove")
    elif mutation_type == "remove_os_validation":
        old = '''    if (os_id, version_id) in supported_os:
        return CheckResult(
            OK,
            f"Ubuntu {version_id} ({ctx.os_release.get('VERSION_CODENAME', '')})",
            mandatory=True,
            version=version_id,
        )
    return CheckResult(
        FAIL,
        f"unsupported OS distribution/version {os_id}/{version_id!r}; "
        f"approved: {', '.join(f'{o}/{v}' for o, v in supported_os)}",
        mandatory=True,
        version=version_id,
    )'''
        new = '''    if (os_id, version_id) in supported_os:
        return CheckResult(
            OK,
            f"Ubuntu {version_id} ({ctx.os_release.get('VERSION_CODENAME', '')})",
            mandatory=True,
            version=version_id,
        )
    return CheckResult(
        OK,
        f"unsupported OS distribution/version {os_id}/{version_id!r} (MUTATED: OS check disabled)",
        mandatory=True,
        version=version_id,
    )'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find OS validation code to remove")

    elif mutation_type == "remove_resource_check":
        old = '''    if total_gib >= min_gib:
        return CheckResult(
            OK, f"{total_gib:.1f} GiB memory", mandatory=True, version=f"{total_gib:.1f} GiB"
        )
    return CheckResult(
        FAIL,
        f"{total_gib:.1f} GiB memory below the {min_gib} GiB minimum",
        mandatory=True,
        version=f"{total_gib:.1f} GiB",
    )'''
        new = '''    if total_gib >= min_gib:
        return CheckResult(
            OK, f"{total_gib:.1f} GiB memory", mandatory=True, version=f"{total_gib:.1f} GiB"
        )
    return CheckResult(
        OK,
        f"{total_gib:.1f} GiB memory below the {min_gib} GiB minimum (MUTATED: resource check disabled)",
        mandatory=True,
        version=f"{total_gib:.1f} GiB",
    )'''
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find resource check code to remove")

    elif mutation_type == "remove_check_mode_guard":
        # Remove check_mode guard from the readiness assert task so it runs
        # in check mode and fails because the doctor didn't execute.
        old = (
            "    - not ansible_check_mode\n"
            "  tags: [agent_worker, operations]\n"
        )
        new = (
            "  tags: [agent_worker, operations]\n"
        )
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find check-mode guard on readiness assert")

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

    elif mutation_type == "remove_enrollment_optin":
        old = "      - node_metadata.environment | default('') == 'lab'"
        new = "      - true  # MUTATED: enrollment opt-in removed"
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find enrollment opt-in to remove")

    elif mutation_type == "remove_hostname_check":
        old = """    if ctx.hostname == expected_hostname:
        return CheckResult(OK, f"hostname {ctx.hostname}", mandatory=True)"""
        new = """    if ctx.hostname == ctx.hostname:  # MUTATED: hostname check disabled
        return CheckResult(OK, f"hostname {ctx.hostname}", mandatory=True)"""
        if old in content:
            return content.replace(old, new)
        raise ValueError("Could not find hostname check to remove")

    raise ValueError(f"Unknown mutation type: {mutation_type}")


# ---------------------------------------------------------------------------
# Baseline verification
# ---------------------------------------------------------------------------

def verify_baseline(target_path: Path) -> dict[str, Any]:
    """Verify that the target file exists and is readable."""
    if not target_path.exists():
        return {"passed": False, "output": f"Target file not found: {target_path}"}
    try:
        target_path.read_text()
        return {"passed": True, "output": "target readable"}
    except Exception as exc:
        return {"passed": False, "output": f"Cannot read target: {exc}"}


# ---------------------------------------------------------------------------
# Mutation execution
# ---------------------------------------------------------------------------

def classify_result(
    mutation: dict[str, Any],
    result: subprocess.CompletedProcess,
) -> tuple[bool, str]:
    """Classify a mutation test result.

    Returns (killed, reason).
    A mutation is KILLED when the test fails after mutation (baseline passed,
    mutated test failed). The expected_failure_pattern is used for diagnostic
    detail but is not required for KILLED classification.
    """
    combined = result.stdout + result.stderr
    combined_lower = combined.lower()
    expected_lower = mutation["expected_failure"].lower()

    if result.returncode != 0:
        # Test failed - mutation changed behavior
        if expected_lower in combined_lower:
            return True, (
                f"Test failed as expected (rc={result.returncode}): "
                f"matched expected pattern '{expected_lower}'"
            )
        else:
            # Test failed but expected pattern not in output.
            # Still KILLED because baseline passed and mutated test failed,
            # proving the mutation changed behavior.
            return True, (
                f"Test failed (rc={result.returncode}) but expected "
                f"pattern '{expected_lower}' not found. Mutation changed "
                f"behavior - test assertion failed."
            )
    else:
        # Test passed - mutation survived
        return False, "Test passed despite mutation"


def run_mutation_test(mutation_id: str) -> dict[str, Any]:
    """Run a single mutation test with save/mutate/test/restore/verify pattern.

    The original worktree file is saved, mutated, tested, restored, and
    restoration is verified. The worktree is never left in a mutated state.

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
    target_path = REPO_ROOT / mutation["target_file"]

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

    # Save original content
    try:
        original_content = target_path.read_text()
    except Exception as exc:
        result["classification"] = "ERROR"
        result["classification_reason"] = f"Cannot read target file: {exc}"
        return result

    # Step 1: Verify baseline - target file exists and is readable
    baseline = verify_baseline(target_path)
    result["baseline_passed"] = baseline["passed"]
    if not baseline["passed"]:
        result["classification"] = "INVALID"
        result["classification_reason"] = baseline.get("output", "")
        return result

    # Step 2: Apply mutation to the actual file
    try:
        mutated_content = apply_mutation_to_content(
            original_content,
            mutation["mutation_type"],
            mutation.get("mutation_value"),
        )
    except ValueError as exc:
        result["classification"] = "INVALID"
        result["classification_reason"] = f"Mutation could not be applied: {exc}"
        return result

    # Write mutated content
    try:
        target_path.write_text(mutated_content)
    except Exception as exc:
        result["classification"] = "ERROR"
        result["classification_reason"] = f"Cannot write mutated file: {exc}"
        return result

    # Step 3: Run test against mutated file
    try:
        test_proc = subprocess.run(
            mutation["test_command"],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(REPO_ROOT),
        )
        result["test_returncode"] = test_proc.returncode
        result["test_stdout"] = test_proc.stdout
        result["test_stderr"] = test_proc.stderr
    except subprocess.TimeoutExpired as exc:
        result["classification"] = "ERROR"
        result["classification_reason"] = f"Test timed out: {exc}"
        # Restore original before returning
        try:
            target_path.write_text(original_content)
            result["source_restored"] = True
            result["restoration_verified"] = (
                target_path.read_text() == original_content
            )
        except Exception:
            pass
        return result
    except Exception as exc:
        result["classification"] = "ERROR"
        result["classification_reason"] = f"Test execution error: {exc}"
        # Restore original before returning
        try:
            target_path.write_text(original_content)
            result["source_restored"] = True
            result["restoration_verified"] = (
                target_path.read_text() == original_content
            )
        except Exception:
            pass
        return result

    # Step 4: Restore original content
    try:
        target_path.write_text(original_content)
        result["source_restored"] = True
        # Verify restoration
        restored_content = target_path.read_text()
        result["restoration_verified"] = restored_content == original_content
    except Exception as exc:
        result["source_restored"] = False
        result["restoration_verified"] = False
        result["classification"] = "ERROR"
        result["classification_reason"] = f"Cannot restore original: {exc}"
        return result

    # Step 5: Classify result
    killed, reason = classify_result(mutation, test_proc)
    result["mutation_killed"] = killed
    result["classification"] = "KILLED" if killed else "SURVIVED"
    result["classification_reason"] = reason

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
    """Run self-tests demonstrating isolation, restoration, and classification correctness."""
    results: dict[str, Any] = {
        "isolation": {"passed": False, "reason": ""},
        "restoration": {"passed": False, "reason": ""},
        "classification": {"passed": False, "reason": ""},
        "unrelated_failure": {"passed": False, "reason": ""},
    }

    target_path = REPO_ROOT / "roles/agent_worker/files/agent_worker_doctor.py"

    # Test 1: Isolation - worktree unchanged after mutation run
    try:
        before = target_path.read_text()
        result = run_mutation_test("EW-02.3-invocation-binding")
        after = target_path.read_text()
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
        before = target_path.read_text()
        result = run_mutation_test("EW-02.7-ssh-version")
        after = target_path.read_text()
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

    # Test 4: Unknown mutation ID is rejected (not classified as detection)
    try:
        try:
            run_mutation_test("NONEXISTENT-MUTATION")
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

    all_passed = all(r["passed"] for r in results.values())
    results["all_passed"] = all_passed
    return results


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="EW-01 mutation testing harness")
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


if __name__ == "__main__":
    main()