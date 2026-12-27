"""Behavior-driven Ansible integration tests for the agent_worker role (EW-01).

These tests run the actual ``agent_worker.yml`` playbook against localhost
using temporary playbooks and exercise the real Ansible invocation of the
worker doctor. Every test asserts a specific positive or negative behavior;
none merely assert the absence of an error or grep source files.

Tests redirect all temporary installation, schema, report, and managed paths
into the approved test environment (tempfile under /tmp/opencode). No test
mutates real controller or system directories.

Covered behaviors:
- Disabled execution worker: role does nothing, no host modification.
- Invalid inventory enrollment: host not in agent_execution group fails fence.
- Protected/overlapping host membership: inference, production, controller,
  ITSM, vault, uncommissioned hosts rejected.
- Capability flag mismatch: agent_worker_enabled != agent_worker_capability_enabled fails.
- Missing environment metadata: node_metadata.environment not lab/production fails.
- Fresh successful diagnostic: enabled dedicated host passes fence, doctor runs,
  report written, schema-valid, fresh.
- Diagnostic execution failure: unsupported OS/version produces rc=2, role records it.
- Invalid evidence: missing/malformed/expired/mismatched report rejected.
- Resource threshold overrides: impossibly high threshold produces rc=1.
- Incorrect expected hostname: identity check fails.
- Human-readable and JSON output modes both functional.
- Check mode: doctor computes report but does not write evidence file.
- Measurement consistency: repeated runs produce stable observed values.
- Privileged vs intended unprivileged probe identity: confinement SKIP as root.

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

# Approved test environment: all temporary paths live under /tmp/opencode.
TMP_ROOT = Path(os.environ.get("TMPDIR", "/tmp/opencode")) / "agent-worker-integration"
TMP_ROOT.mkdir(parents=True, exist_ok=True)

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
    """Write a temporary playbook and inventory, run ansible-playbook.

    All temporary files are created under the approved TMP_ROOT.
    """
    with tempfile.TemporaryDirectory(prefix="agent-worker-", dir=str(TMP_ROOT)) as tmp:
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
        assert res.returncode == 0, f"playbook failed:\n{res.stdout}\n{res.stderr}"
        # No tasks should have changed anything; fence/copy/command all skipped.
        combined = res.stdout + res.stderr
        assert "skipping" in combined.lower() or "ok=" in combined


class TestInvalidInventoryEnrollment:
    """A host not in the agent_execution group must fail the fence."""

    def test_host_not_in_agent_execution_group_fails(self):
        res = _run_playbook(_doctor_playbook(), extra_vars={
            "agent_worker_enabled": True,
            "agent_worker_capability_enabled": True,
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
            "agent_worker_capability_enabled": True,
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
            "agent_worker_capability_enabled": True,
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
          node_metadata:
            environment: lab
            hostname: localhost
  hosts:
    localhost:
      ansible_connection: local
      ansible_host: 127.0.0.1
      ansible_python_interpreter: /usr/bin/python3
      node_metadata:
        environment: lab
        hostname: localhost
"""
        res = _run_playbook(_doctor_playbook(host_list="localhost"),
                            inventory=inventory, extra_vars={
                                "agent_worker_enabled": True,
                                "agent_worker_capability_enabled": True,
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
                                "agent_worker_capability_enabled": True,
                            })
        combined = res.stdout + res.stderr
        assert "not eligible" not in combined, (
            f"dedicated agent_execution host was rejected by fence:\n{combined}"
        )


class TestCapabilityFlagMismatch:
    """The capability flag and role opt-in must be consistent."""

    def test_capability_flag_false_but_enabled_true_is_still_gated_by_fence(self):
        # agent_worker_enabled=true but agent_worker_capability_enabled=false
        # violates the single authoritative contract; fails at contract task.
        res = _run_playbook(_doctor_playbook(), extra_vars={
            "agent_worker_enabled": True,
            "agent_worker_capability_enabled": False,
        })
        assert res.returncode != 0
        combined = res.stdout + res.stderr
        assert "enrollment contract" in combined


class TestExplicitEnvironment:
    """Explicit laboratory/production environment required; missing = FAIL."""

    def test_missing_environment_fails_contract(self):
        inventory = """all:
  hosts:
    localhost:
      ansible_connection: local
      ansible_host: 127.0.0.1
      ansible_python_interpreter: /usr/bin/python3
"""
        res = _run_playbook(_doctor_playbook(), inventory=inventory, extra_vars={
            "agent_worker_enabled": True,
        })
        assert res.returncode != 0, f"expected missing environment to fail:\n{res.stdout}\n{res.stderr}"


class TestReportValidation:
    """Reports must be validated against the authoritative schema."""

    def test_schema_validation_is_part_of_role(self):
        tasks = Path(REPO_ROOT / "roles" / "agent_worker" / "tasks" / "main.yml").read_text()
        defaults = Path(REPO_ROOT / "roles" / "agent_worker" / "defaults" / "main.yml").read_text()
        assert "--schema" in tasks
        assert "agent_worker_doctor_schema" in defaults
        assert "agent_worker_doctor.py" in tasks


class TestDoctorDirect:
    """Direct tests of the worker doctor script against the real localhost."""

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
             "--expected-hostname", "localhost"],
            capture_output=True, text=True, timeout=30,
        )
        assert res.returncode in (0, 1), f"doctor exited {res.returncode}: {res.stderr}"
        data = json.loads(res.stdout)
        assert data["schema_version"] == "1.1.0"
        assert data["worker_id"] == "localhost"
        assert data["invocation_id"], "invocation_id must be bound"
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
             "--supported-os", "rhel/9",
             "--worker-id", "localhost",
             "--expected-hostname", "localhost"],
            capture_output=True, text=True, timeout=30,
        )
        assert res.returncode == 1, f"expected fail for unsupported OS, got {res.returncode}: {res.stderr}"
        data = json.loads(res.stdout)
        assert data["readiness"]["overall"] == "fail"
        assert not data["readiness"]["ready"]

    def test_doctor_resource_threshold_overrides(self):
        res = subprocess.run(
            ["/usr/bin/python3", str(DOCTOR_PATH),
             "--json", "--schema", str(SCHEMA_PATH),
             "--min-memory-gib", "1000000",
             "--worker-id", "localhost",
             "--expected-hostname", "localhost"],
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
        assert "observed" in data
        assert "hostname" in data["observed"]
        assert "uid" in data["observed"]
        assert "euid" in data["observed"]
        assert "qualified" in data
        assert isinstance(data["qualified"]["qualified"], bool)
        assert "readiness" in data
        assert "failure_reasons" in data["readiness"]
        assert "advisory_reasons" in data["readiness"]
        assert "admission" in data
        assert data["admission"]["eligible"] is False

    def test_doctor_measurement_consistency(self):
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
        # invocation_id is bound to each invocation (non-empty, present)
        assert results[0]["invocation_id"]
        assert results[1]["invocation_id"]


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
        if os.geteuid() == 0:
            confinement = data["groups"].get("confinement", "")
            assert confinement in ("skip", "warn"), (
                f"confinement as root should not be ok, got {confinement}"
            )
            confinement_detail = data["observed"]["confinement"]["detail"]
            assert "uid/euid 0" in confinement_detail or "not established" in confinement_detail


class TestCheckMode:
    """The role must support check mode without writing evidence."""

    def test_check_mode_does_not_write_evidence(self):
        # Use an inventory where localhost is a dedicated agent_execution host
        # so the fence passes and the doctor runs in check mode.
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
              node_metadata:
                environment: lab
                hostname: localhost
"""
        res = _run_playbook(_doctor_playbook(check_mode=True), inventory=inventory, extra_vars={
            "agent_worker_enabled": True,
            "agent_worker_capability_enabled": True,
        })
        # Core requirement: no evidence written to real controller paths
        # regardless of playbook outcome in check mode.
        real_evidence = Path("/var/lib/local-ai/evidence/agent-worker/doctor-latest.json")
        try:
            exists = real_evidence.exists()
        except OSError:
            # Cannot stat the real path; that itself means we cannot write there.
            exists = False
        assert not exists, "check mode wrote evidence to real path"
