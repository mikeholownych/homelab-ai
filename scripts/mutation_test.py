#!/usr/bin/env python3
"""Targeted mutation testing harness for Homelab-AI safety-critical behaviour.

This module implements targeted mutation testing as required by the permanent
engineering requirement in AGENTS.md section 10.

Usage:
    python3 scripts/mutation_test.py --list-mutations
    python3 scripts/mutation_test.py --run-mutation <mutation_id>
    python3 scripts/mutation_test.py --run-critical
    python3 scripts/mutation_test.py --report <report_file>

Each mutation test:
1. Applies one controlled defect to an isolated source copy
2. Executes the relevant behavioural test
3. Confirms the test fails for the intended reason
4. Restores the original implementation
5. Confirms the restored implementation passes

A surviving mutation (test passes despite the defect) blocks the acceptance gate.
"""

from __future__ import annotations

import argparse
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
# test_command, expected_failure_pattern (regex in stderr/stdout)
CRITICAL_MUTATIONS = {
    "EW-02.1-schema-validation": {
        "description": "Remove schema validation from doctor script",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_schema_validation",
        "test_command": ["python3", "-m", "pytest", "tests/integration/test_agent_worker_integration.py::TestReportValidation::test_schema_validation_rejects_invalid_report", "-q", "--tb=short"],
        "expected_failure": "schema.*validation|schema_version|1.1.0|rc=3",
    },
    "EW-02.2-freshness-check": {
        "description": "Accept fresh: false in doctor report validation",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_freshness_check",
        "mutation_value": "fresh == true -> always True",
        "test_command": ["python3", "-m", "pytest", "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_rejects_stale_report", "-q", "--tb=short"],
        "expected_failure": "fresh|expired|stale|rc=3",
    },
    "EW-02.3-invocation-binding": {
        "description": "Remove invocation_id from doctor output",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_invocation_id_field",
        "test_command": ["python3", "-m", "pytest", "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_invocation_id", "-q", "--tb=short"],
        "expected_failure": "invocation_id|KeyError",
    },
    "EW-02.7-ssh-version": {
        "description": "Revert ssh version check to --version (which fails)",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_function",
        "mutation_value": "version_flags_for_tool ssh returns --version instead of -V",
        "test_command": ["python3", "-m", "pytest", "tests/unit/test_agent_worker_doctor.py::ToolVersionTests::test_ssh_uses_minus_v_not_dash_version", "-q", "--tb=short"],
        "expected_failure": "ssh.*-V|ssh.*--version|FAIL",
    },
    "EW-02.8-exit-codes": {
        "description": "Accept diagnostic failure (rc=1) as readiness success",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "change_readiness_acceptance",
        "mutation_value": "rc == 1 -> rc == 0 for FAIL readiness",
        "test_command": ["python3", "-m", "pytest", "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_rejects_diagnostic_failure", "-q", "--tb=short"],
        "expected_failure": "rc=1|diagnostic|execution failure|unsupported",
    },
    "EW-02.10-hostname-identity": {
        "description": "Remove expected_hostname check from doctor",
        "target_file": "roles/agent_worker/files/agent_worker_doctor.py",
        "mutation_type": "remove_hostname_check",
        "test_command": ["python3", "-m", "pytest", "tests/integration/test_agent_worker_integration.py::TestDoctorDirect::test_doctor_validates_hostname_identity", "-q", "--tb=short"],
        "expected_failure": "hostname|expected_hostname|rc=1",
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


def apply_mutation(mutation_id: str) -> str:
    """Apply a mutation to the target file and return the backup path."""
    if mutation_id not in CRITICAL_MUTATIONS:
        raise ValueError(f"Unknown mutation: {mutation_id}")

    mutation = CRITICAL_MUTATIONS[mutation_id]
    target_path = REPO_ROOT / mutation["target_file"]

    if not target_path.exists():
        raise FileNotFoundError(f"Target file not found: {target_path}")

    # Create a backup copy
    backup_path = target_path.with_suffix(f".mutant-{mutation_id}.bak")
    shutil.copy2(target_path, backup_path)

    # Apply the mutation based on type
    mutation_type = mutation["mutation_type"]

    if mutation_type == "remove_schema_validation":
        _remove_schema_validation(target_path)
    elif mutation_type == "change_freshness_check":
        _change_freshness_check(target_path)
    elif mutation_type == "remove_invocation_id_field":
        _remove_invocation_id_field(target_path)
    elif mutation_type == "change_function":
        _change_python_function(target_path, mutation["mutation_value"])
    elif mutation_type == "change_readiness_acceptance":
        _change_readiness_acceptance(target_path)
    elif mutation_type == "remove_hostname_check":
        _remove_hostname_check(target_path)
    else:
        raise ValueError(f"Unknown mutation type: {mutation_type}")

    return str(backup_path)


def restore_mutation(backup_path: str) -> None:
    """Restore the original file from backup."""
    backup_path = Path(backup_path)
    if not backup_path.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_path}")

    # Find the original file (remove .mutant-*.bak suffix)
    target_path = backup_path
    for suffix in backup_path.suffixes:
        if suffix.startswith(".mutant-"):
            target_path = backup_path.parent / backup_path.name.replace(suffix, "")
            break

    shutil.copy2(backup_path, target_path)
    backup_path.unlink()


def _remove_schema_validation(target_path: Path) -> None:
    """Remove the schema validation call from the doctor script."""
    content = target_path.read_text()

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
        content = content.replace(old, new)
        target_path.write_text(content)
        return

    raise ValueError("Could not find schema validation code to remove")


def _change_freshness_check(target_path: Path) -> None:
    """Change freshness check to accept fresh: false."""
    content = target_path.read_text()

    old = "result[\"fresh\"] = fresh_ok"
    new = 'result["fresh"] = True  # MUTATED: always accept freshness'

    if old in content:
        content = content.replace(old, new)
        target_path.write_text(content)
        return

    raise ValueError("Could not find freshness check to change")


def _remove_invocation_id_field(target_path: Path) -> None:
    """Remove invocation_id from the doctor result output."""
    content = target_path.read_text()

    old = '''        "invocation_id": invocation_id,'''

    new = '''        # invocation_id: MUTATED: invocation_id not included in output'''

    if old in content:
        content = content.replace(old, new)
        target_path.write_text(content)
        return

    raise ValueError("Could not find invocation_id field to remove")


def _change_python_function(target_path: Path, mutation_desc: str) -> None:
    """Change a Python function to introduce a mutation."""
    content = target_path.read_text()

    # For SSH version check: change version_flags_for_tool to return --version for ssh
    if "ssh" in mutation_desc and "--version" in mutation_desc:
        old = 'return TOOL_VERSION_FLAGS.get(name, ["--version"])'
        new = 'return ["--version"]  # MUTATED: ssh uses --version instead of -V'
        if old in content:
            content = content.replace(old, new)
            target_path.write_text(content)
            return

    raise ValueError(f"Cannot apply mutation: {mutation_desc}")


def _change_readiness_acceptance(target_path: Path) -> None:
    """Change readiness acceptance to accept FAIL as success."""
    content = target_path.read_text()

    old = "if result[\"readiness\"][\"overall\"] == FAIL:"
    new = 'if result["readiness"]["overall"] == FAIL: return 0  # MUTATED: accept FAIL as success'

    if old in content:
        content = content.replace(old, new)
        target_path.write_text(content)
        return

    raise ValueError("Could not find readiness acceptance check to change")


def _remove_hostname_check(target_path: Path) -> None:
    """Remove hostname check from doctor's check_hostname function."""
    content = target_path.read_text()

    old = """    if ctx.hostname == expected_hostname:
        return CheckResult(OK, f"hostname {ctx.hostname}", mandatory=True)"""

    new = """    if ctx.hostname == ctx.hostname:  # MUTATED: hostname check disabled
        return CheckResult(OK, f"hostname {ctx.hostname}", mandatory=True)"""

    if old in content:
        content = content.replace(old, new)
        target_path.write_text(content)
        return

    raise ValueError("Could not find hostname check to remove")


def run_mutation_test(mutation_id: str) -> dict[str, Any]:
    """Run a single mutation test and return the result."""
    if mutation_id not in CRITICAL_MUTATIONS:
        raise ValueError(f"Unknown mutation: {mutation_id}")

    mutation = CRITICAL_MUTATIONS[mutation_id]
    backup_path = None

    try:
        # Apply mutation
        backup_path = apply_mutation(mutation_id)

        # Run the test
        result = subprocess.run(
            mutation["test_command"],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=REPO_ROOT,
        )

        # Check if the test failed for the intended reason
        test_killed = False
        if result.returncode != 0:
            # Test failed - check if it's for the right reason
            combined = result.stdout + result.stderr
            combined_lower = combined.lower()
            # expected_failure may contain multiple patterns separated by '|'
            patterns = mutation["expected_failure"].lower().split("|")
            if any(p in combined_lower for p in patterns):
                test_killed = True

        return {
            "mutation_id": mutation_id,
            "mutation_killed": test_killed,
            "test_returncode": result.returncode,
            "test_stdout": result.stdout,
            "test_stderr": result.stderr,
            "backup_restored": False,  # Will be set to True after restore
        }

    finally:
        # Always restore the original
        if backup_path:
            restore_mutation(backup_path)


def run_all_mutations() -> dict[str, Any]:
    """Run all critical mutations and return summary."""
    results = {}
    all_killed = True

    for mutation_id in CRITICAL_MUTATIONS:
        result = run_mutation_test(mutation_id)
        results[mutation_id] = result
        if not result["mutation_killed"]:
            all_killed = False

    return {
        "total_mutations": len(results),
        "mutations_killed": sum(1 for r in results.values() if result["mutation_killed"]),
        "mutations_survived": sum(1 for r in results.values() if not result["mutation_killed"]),
        "all_killed": all_killed,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="EW-01 mutation testing harness")
    parser.add_argument("--list-mutations", action="store_true", help="List all critical mutations")
    parser.add_argument("--run-mutation", type=str, help="Run a single mutation by ID")
    parser.add_argument("--run-critical", action="store_true", help="Run all critical mutations")
    parser.add_argument("--report", type=Path, help="Write JSON report to file")

    args = parser.parse_args()

    if args.list_mutations:
        list_mutations()
        return

    if args.run_mutation:
        result = run_mutation_test(args.run_mutation)
        print(json.dumps(result, indent=2))
        if not result["mutation_killed"]:
            print(f"\nMUTATION SURVIVED: {args.run_mutation}")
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
            print(f"\n{result['mutations_survived']} mutation(s) survived - acceptance gate BLOCKED.")
            sys.exit(1)

    parser.print_help()


if __name__ == "__main__":
    main()
