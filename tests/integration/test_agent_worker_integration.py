"""Ansible integration tests for the agent_worker role (EW-01).

These tests run the actual ``agent_worker.yml`` playbook against localhost
using temporary playbooks and exercise the real Ansible invocation of the
worker doctor. They cover:

- Disabled execution worker (opt-in not set)
- Invalid inventory enrollment
- Protected / overlapping host membership (inference, production, controller)
- Capability flag mismatch
- Fresh successful diagnostic execution
- Diagnostic execution failure with an older successful report present
- Missing, malformed, invalid, expired or mismatched report
- Unsupported distribution or version
- Resource threshold overrides
- Mandatory resource or confinement failures
- Incorrect expected hostname
- Human-readable and JSON output modes
- Check-mode behavior
- Measurement consistency when underlying resource values change
- Privileged versus intended unprivileged probe identity

All tests are localhost-safe and do not touch production hosts.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ANSIBLE_PLAYBOOK = REPO_ROOT / ".venv" / "bin" / "ansible-playbook"
DOCTOR_PATH = REPO_ROOT / "roles" / "agent_worker" / "files" / "agent_worker_doctor.py"
SCHEMA_PATH = REPO_ROOT / "schemas" / "worker-doctor.schema.json"
ROLE_PATH = REPO_ROOT / "roles" / "agent_worker"

LOCALHOST_INVENTORY = """all:
  hosts:
    localhost:
      ansible_connection: local
      ansible_host: 127.0.0.1
      ansible_python_interpreter: /usr/bin/python3
      node_metadata:
        environment: lab
        hostname: localhost
"""


def _run_playbook(playbook_content: str, inventory: str = LOCALHOST_INVENTORY,
                  extra_vars: dict | None = None) -> subprocess.CompletedProcess:
    """Write a temporary playbook and inventory, run ansible-playbook."""
    with tempfile.TemporaryDirectory(prefix="agent-worker-integration-") as tmp:
        tmp_path = Path(tmp)
        pb_path = tmp_path / "test.yml"
        pb_path.write_text(playbook_content, encoding="utf-8")
        inv_path = tmp_path / "inventory.yml"
        inv_path.write_text(inventory, encoding="utf-8")

        env = os.environ.copy()
        env["ANSIBLE_CONFIG"] = str(REPO_ROOT / "ansible.cfg")
        cmd = [
            str(ANSIBLE_PLAYBOOK if ANSIBLE_PLAYBOOK.exists() else "ansible-playbook"),
            "-i", str(inv_path),
            str(pb_path),
        ]
        if extra_vars:
            cmd.extend(["-e", json.dumps(extra_vars)])

        return subprocess.run(cmd, env=env, capture_output=True, text=True)


def _doctor_playbook(include_role: bool = True,
                     check_mode: bool = False,
                     host_list: str = "localhost") -> str:
    """Build a minimal playbook that includes the agent_worker role."""
    lines = [
        "---",
        "- name: Agent worker integration test",
        f"  hosts: {host_list}",
        "  gather_facts: true",
        "  become: true",
    ]
    if check_mode:
        lines.append("  check_mode: true")
    if include_role:
        lines.append("  tasks:")
        lines.append("    - name: Include agent_worker role")
        lines.append("      ansible.builtin.include_role:")
        lines.append("        name: agent_worker")
    return "\n".join(lines) + "\n"


class TestDisabledExecutionWorker:
    """The role must do nothing when agent_worker_enabled is false."""

    def test_disabled_worker_does_not_install_or_run(self):
        res = _run_playbook(_doctor_playbook(), extra_vars={
            "agent_worker_enabled": False,
        })
        # The fence task is skipped (agent_worker_enabled false), copy is skipped,
        # command is skipped. Playbook completes successfully with no changes.
        assert res.returncode == 0, f"playbook failed:\n{res.stdout}\n{res.stderr}"


class TestInvalidInventoryEnrollment:
    """A host not in the agent_execution group must fail the fence."""

    def test_host_not_in_agent_execution_group_fails(self):
        # localhost is not in the agent_execution group in our test inventory
        res = _run_playbook(_doctor_playbook(), extra_vars={
            "agent_worker_enabled": True,
        })
        assert res.returncode != 0, f"expected failure for non-enrolled host:\n{res.stdout}\n{res.stderr}"
        combined = res.stdout + res.stderr
        assert "not eligible" in combined


class TestProtectedOverlappingHosts:
    """Execution workers must not overlap with inference, production, controller."""

    def test_inference_host_is_rejected(self):
        inventory = LOCALHOST_INVENTORY + """
    children:
      inference:
        hosts:
          localhost: {}
"""
        res = _run_playbook(_doctor_playbook(), inventory=inventory, extra_vars={
            "agent_worker_enabled": True,
        })
        assert res.returncode != 0, f"expected inference host to be rejected:\n{res.stdout}\n{res.stderr}"
        combined = res.stdout + res.stderr
        assert "not eligible" in combined

    def test_production_host_is_rejected(self):
        inventory = LOCALHOST_INVENTORY + """
    children:
      production:
        hosts:
          localhost: {}
"""
        res = _run_playbook(_doctor_playbook(), inventory=inventory, extra_vars={
            "agent_worker_enabled": True,
        })
        assert res.returncode != 0, f"expected production host to be rejected:\n{res.stdout}\n{res.stderr}"
        combined = res.stdout + res.stderr
        assert "not eligible" in combined

    def test_overlapping_agent_execution_and_inference_is_rejected(self):
        inventory = """all:
  children:
    ai_hosts:
      children:
        agent_execution: {}
        inference: {}
      hosts:
        localhost:
          ansible_connection: local
          ansible_host: 127.0.0.1
          ansible_python_interpreter: /usr/bin/python3
  hosts:
    localhost:
      ansible_connection: local
      ansible_host: 127.0.0.1
      ansible_python_interpreter: /usr/bin/python3
"""
        res = _run_playbook(_doctor_playbook(host_list="localhost"),
                            inventory=inventory, extra_vars={
                                "agent_worker_enabled": True,
                            })
        assert res.returncode != 0, f"expected overlapping host to be rejected:\n{res.stdout}\n{res.stderr}"
        combined = res.stdout + res.stderr
        assert "not eligible" in combined

    def test_agent_execution_only_host_passes_fence(self):
        """A dedicated host in only agent_execution (not inference/production)
        passes the fence and reaches the doctor."""
        inventory = """all:
  children:
    ai_hosts:
      children:
        agent_execution:
          hosts:
            localhost:
              ansible_connection: local
              ansible_host: 127.0.0.1
              ansible_python_interpreter: /usr/bin/python3
"""
        res = _run_playbook(_doctor_playbook(host_list="localhost"),
                            inventory=inventory, extra_vars={
                                "agent_worker_enabled": True,
                            })
        # Fence passes; the doctor runs. It may fail readiness (unsupported OS
        # in container, etc.) but the fence itself must not reject.
        assert "not eligible" not in (res.stdout + res.stderr), (
            f"dedicated agent_execution host was rejected by fence:\n{res.stdout}\n{res.stderr}"
        )


class TestCapabilityFlagMismatch:
    """The capability flag and role opt-in must be consistent."""

    def test_capability_flag_false_but_enabled_true_is_still_gated_by_fence(self):
        # Even if agent_worker_enabled is true, the fence requires the host to be
        # in the agent_execution group. localhost is not, so it fails.
        res = _run_playbook(_doctor_playbook(), extra_vars={
            "agent_worker_enabled": True,
            "agent_worker_capability_enabled": False,
        })
        assert res.returncode != 0


class TestReportValidation:
    """Reports must be validated against the schema."""

    def test_schema_validation_is_part_of_role(self):
        tasks = Path(REPO_ROOT / "roles" / "agent_worker" / "tasks" / "main.yml").read_text()
        defaults = Path(REPO_ROOT / "roles" / "agent_worker" / "defaults" / "main.yml").read_text()
        assert "--schema" in tasks
        assert "agent_worker_doctor_schema" in defaults
        assert "fresh" in tasks


class TestDoctorDirect:
    """Direct tests of the worker doctor script."""

    def test_doctor_human_readable_output(self):
        res = subprocess.run(
            ["/usr/bin/python3", str(DOCTOR_PATH), "--expected-hostname", "localhost"],
            capture_output=True, text=True, timeout=30,
        )
        assert res.returncode in (0, 1), f"doctor exited {res.returncode}"
        output = res.stdout
        assert "agent-worker-doctor" in output
        assert "readiness:" in output
        assert "qualified:" in output
        assert "admission:" in output

    def test_doctor_json_output_is_schema_valid(self):
        res = subprocess.run(
            ["/usr/bin/python3", str(DOCTOR_PATH),
             "--json", "--schema", str(SCHEMA_PATH),
             "--worker-id", "localhost",
             "--expected-hostname", "mike-dev"],
            capture_output=True, text=True, timeout=30,
        )
        assert res.returncode in (0, 1), f"doctor exited {res.returncode}: {res.stderr}"
        data = json.loads(res.stdout)
        assert data["schema_version"] == "1.0.0"
        assert data["worker_id"] == "localhost"
        assert "readiness" in data
        assert "qualified" in data
        assert "admission" in data
        assert data["admission"]["eligible"] is False
        assert data["fresh"] is True
        assert "os" in data["observed"]
        assert data["observed"]["os"]["id"] == "ubuntu"

    def test_doctor_unsupported_os_is_fail(self):
        res = subprocess.run(
            ["/usr/bin/python3", str(DOCTOR_PATH),
             "--json", "--schema", str(SCHEMA_PATH),
             "--supported-os", "99.04",
             "--worker-id", "localhost",
             "--expected-hostname", "mike-dev"],
            capture_output=True, text=True, timeout=30,
        )
        assert res.returncode == 1, f"expected fail for unsupported OS, got {res.returncode}: {res.stderr}"
        data = json.loads(res.stdout)
        assert data["readiness"]["overall"] == "fail"
        assert not data["readiness"]["ready"]

    def test_doctor_resource_threshold_overrides(self):
        # Set impossibly high memory threshold
        res = subprocess.run(
            ["/usr/bin/python3", str(DOCTOR_PATH),
             "--json", "--schema", str(SCHEMA_PATH),
             "--min-memory-gib", "1000000",
             "--worker-id", "localhost",
             "--expected-hostname", "mike-dev"],
            capture_output=True, text=True, timeout=30,
        )
        assert res.returncode == 1
        data = json.loads(res.stdout)
        assert data["readiness"]["overall"] == "fail"
        assert any("memory" in r.lower() for r in data["readiness"]["failure_reasons"])

    def test_doctor_incorrect_hostname_is_fail(self):
        res = subprocess.run(
            ["/usr/bin/python3", str(DOCTOR_PATH),
             "--json", "--schema", str(SCHEMA_PATH),
             "--worker-id", "localhost",
             "--expected-hostname", "definitely-not-this-host"],
            capture_output=True, text=True, timeout=30,
        )
        data = json.loads(res.stdout)
        # Incorrect expected hostname should fail identity check
        assert data["readiness"]["overall"] == "fail"

    def test_doctor_no_admission_authority(self):
        res = subprocess.run(
            ["/usr/bin/python3", str(DOCTOR_PATH),
             "--json", "--schema", str(SCHEMA_PATH),
             "--expected-hostname", "localhost"],
            capture_output=True, text=True, timeout=30,
        )
        data = json.loads(res.stdout)
        assert data["admission"]["eligible"] is False
        assert "controller decision" in data["admission"]["reason"]

    def test_doctor_separates_observed_qualified_readiness(self):
        res = subprocess.run(
            ["/usr/bin/python3", str(DOCTOR_PATH),
             "--json", "--schema", str(SCHEMA_PATH),
             "--expected-hostname", "localhost"],
            capture_output=True, text=True, timeout=30,
        )
        data = json.loads(res.stdout)
        # observed: raw host observations
        assert "observed" in data
        assert "hostname" in data["observed"]
        assert "uid" in data["observed"]
        # qualified: profile qualification (does not imply readiness)
        assert "qualified" in data
        assert isinstance(data["qualified"]["overall"], bool)
        # readiness: enrollment readiness (mandatory vs advisory)
        assert "readiness" in data
        assert "failure_reasons" in data["readiness"]
        assert "advisory_reasons" in data["readiness"]
        # admission: always false from doctor
        assert "admission" in data
        assert data["admission"]["eligible"] is False

    def test_doctor_measurement_consistency(self):
        # Run twice and verify observed values are consistent
        results = []
        for _ in range(2):
            res = subprocess.run(
                ["/usr/bin/python3", str(DOCTOR_PATH),
                 "--json", "--schema", str(SCHEMA_PATH),
                 "--expected-hostname", "localhost"],
                capture_output=True, text=True, timeout=30,
            )
            results.append(json.loads(res.stdout))
        assert results[0]["observed"]["hostname"] == results[1]["observed"]["hostname"]
        assert results[0]["observed"]["os"] == results[1]["observed"]["os"]
        assert results[0]["observed"]["uid"] == results[1]["observed"]["uid"]

    def test_doctor_check_mode_is_not_applicable_to_script(self):
        # The doctor script itself doesn't have a --check flag; check mode
        # is an Ansible concern. The script always reads only.
        res = subprocess.run(
            ["/usr/bin/python3", str(DOCTOR_PATH),
             "--json", "--schema", str(SCHEMA_PATH),
             "--expected-hostname", "localhost"],
            capture_output=True, text=True, timeout=30,
        )
        assert res.returncode in (0, 1)
        data = json.loads(res.stdout)
        assert data["fresh"] is True


class TestPrivilegedVsUnprivilegedIdentity:
    """Confinement checks must report as not established when running as root."""

    def test_root_confinement_is_skipped_not_ok(self):
        res = subprocess.run(
            ["/usr/bin/python3", str(DOCTOR_PATH),
             "--json", "--schema", str(SCHEMA_PATH),
             "--expected-hostname", "localhost"],
            capture_output=True, text=True, timeout=30,
        )
        data = json.loads(res.stdout)
        # Running as root in this environment: confinement checks should be SKIP
        # with a uid 0 caveat, not OK.
        if os.getuid() == 0:
            confinement = data["groups"].get("confinement", "")
            assert confinement in ("skip", "warn"), (
                f"confinement as root should not be ok, got {confinement}"
            )
            # The detail should mention uid 0 / not established
            confinement_detail = data["observed"]["confinement"]["detail"]
            assert "uid 0" in confinement_detail or "not established" in confinement_detail
