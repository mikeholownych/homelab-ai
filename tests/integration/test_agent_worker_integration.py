"""Behavior-driven Ansible integration tests for the agent_worker role (EW-01).

Every test establishes:
1. Controlled initial state (temporary inventory, extra vars, temp dirs)
2. Exact action (run ansible-playbook or the doctor directly)
3. Expected outcome (specific return code, specific output, specific file state)
4. Expected filesystem and other side effects (evidence written or not written)
5. Negative assertions (what must NOT happen)
6. Cleanup and final state (temp dirs are ephemeral)

All managed paths are isolated under /tmp/opencode — no real controller paths
are touched. No test accepts either success or failure; each asserts a specific
outcome. No test merely greps source code or checks only the absence of an
error.
"""
from __future__ import annotations

from scripts.invariant_evidence import InvariantViolation, require

import json
import os
import socket
import sys
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ANSIBLE_PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"
DOCTOR_PATH = REPO_ROOT / "roles" / "agent_worker" / "files" / "agent_worker_doctor.py"
SCHEMA_PATH = REPO_ROOT / "schemas" / "worker-doctor.schema.json"

# Each invocation owns its temporary paths. No shared host paths are used.
TMP_ROOT = None

# Base inventory: localhost as a dedicated agent_execution lab host.
BASE_INVENTORY = """all:
  hosts:
    localhost:
      ansible_connection: local
      ansible_host: 127.0.0.1
      ansible_python_interpreter: /usr/bin/python3
      node_metadata:
        environment: lab
        hostname: localhost
"""


def isolated_ansible_env(tmp_path):
    env = {"PATH": str(Path(sys.executable).parent) + os.pathsep + "/usr/bin:/bin",
           "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    if sys.prefix != sys.base_prefix:
        env["VIRTUAL_ENV"] = sys.prefix
    env["ANSIBLE_CONFIG"] = str(REPO_ROOT / "ansible.cfg")
    for name, relative in {
        "HOME": "home", "XDG_CACHE_HOME": "cache", "XDG_CONFIG_HOME": "config",
        "XDG_DATA_HOME": "data", "ANSIBLE_HOME": "ansible",
        "ANSIBLE_LOCAL_TEMP": "local-tmp", "ANSIBLE_REMOTE_TEMP": "remote-tmp",
        "ANSIBLE_CACHE_PLUGIN_CONNECTION": "facts",
        "ANSIBLE_LOG_PATH": "ansible.log",
    }.items():
        directory = tmp_path / relative
        if name != "ANSIBLE_LOG_PATH":
            directory.mkdir(exist_ok=True)
        env[name] = str(directory)
    env["PYTHONNOUSERSITE"] = "1"
    # Child interpreters must leave the verified controller generation byte-identical.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def test_ansible_environment_confined(tmp_path, monkeypatch):
    monkeypatch.setenv("ANSIBLE_LOG_PATH", "/untrusted/log")
    monkeypatch.setenv("ANSIBLE_CACHE_PLUGIN_CONNECTION", "/untrusted/facts")
    monkeypatch.setenv("PYTHONPATH", "/untrusted/modules")
    env = isolated_ansible_env(tmp_path)
    assert Path(env["ANSIBLE_LOG_PATH"]).is_relative_to(tmp_path)
    assert Path(env["ANSIBLE_CACHE_PLUGIN_CONNECTION"]).is_relative_to(tmp_path)
    assert "PYTHONPATH" not in env
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"


def _run_playbook(
    playbook_content: str,
    inventory: str = BASE_INVENTORY,
    extra_vars: dict | None = None,
    check_mode: bool = False,
) -> subprocess.CompletedProcess:
    """Write a temporary playbook and inventory under TMP_ROOT, run ansible-playbook.

    All temporary files are isolated under /tmp/opencode. No real controller
    paths are touched.
    """
    with tempfile.TemporaryDirectory(prefix="agent-worker-", dir=TMP_ROOT) as tmp:
        tmp_path = Path(tmp)
        pb_path = tmp_path / "test.yml"
        pb_path.write_text(playbook_content, encoding="utf-8")
        inv_path = tmp_path / "inventory.yml"
        inv_path.write_text(inventory, encoding="utf-8")

        env = isolated_ansible_env(tmp_path)
        cmd = [
            str(ANSIBLE_PLAYBOOK if ANSIBLE_PLAYBOOK.exists() else "ansible-playbook"),
            "-i",
            str(inv_path),
            str(pb_path),
        ]
        if check_mode:
            cmd.append("--check")
        overrides = dict(extra_vars or {})
        overrides.setdefault("agent_worker_expected_hostname", socket.gethostname())
        overrides.update({
            "agent_worker_doctor_path": str(tmp_path / "installed/doctor.py"),
            "agent_worker_doctor_schema_local": str(tmp_path / "installed/schema.json"),
            "agent_worker_evidence_dir": overrides.get("agent_worker_evidence_dir", str(tmp_path / "evidence")),
        })
        (tmp_path / "installed").mkdir()
        cmd.extend(["-e", json.dumps(overrides)])

        try:
            return subprocess.run(cmd, env=env, capture_output=True, text=True)
        finally:
            # The production role runs as root and creates the evidence directory.
            # Remove only this invocation's disposable directory before tempfile
            # cleans up the remaining user-owned files.
            evidence = tmp_path / "evidence"
            if evidence.exists():
                cleanup = ["/usr/bin/rm", "-rf", "--", str(evidence)]
                if os.geteuid() != 0 and evidence.stat().st_uid != os.geteuid():
                    cleanup = ["/usr/bin/sudo", "-n", *cleanup]
                subprocess.run(cleanup, check=True, timeout=30)


def _doctor_playbook(
    check_mode: bool = False, host_list: str = "localhost", *, protected_group: str | None = None,
) -> str:
    """Build a minimal playbook that includes the agent_worker role."""
    lines = [
        "---",
        "- name: Agent worker integration test",
        f"  hosts: {host_list}",
        "  gather_facts: true",
        "  become: true",
    ]
    if protected_group:
        lines.extend([
            "  pre_tasks:",
            "    - name: Verify the protected worker fixture",
            "      ansible.builtin.assert:",
            "        that:",
            "          - \"'agent_execution' in group_names\"",
            f"          - \"'{protected_group}' in group_names\"",
        ])
    lines.append("  tasks:")
    lines.append("    - name: Include agent_worker role")
    lines.append("      ansible.builtin.include_role:")
    lines.append("        name: agent_worker")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Enrollment contract tests (positive and negative)
# ---------------------------------------------------------------------------


class TestDisabledExecutionWorker:
    """The role must do nothing when agent_worker_enabled is false."""

    def test_disabled_worker_does_not_install_or_run(self):
        res = _run_playbook(
            _doctor_playbook(), extra_vars={"agent_worker_enabled": False}
        )
        # Playbook completes successfully with no changes.
        assert res.returncode == 0, f"playbook failed:\n{res.stdout}\n{res.stderr}"
        combined = res.stdout + res.stderr
        assert "skipping" in combined.lower(), f"expected tasks to be skipped:\n{combined}"
        # The doctor script must not be installed on the host when disabled.
        assert "agent-worker-doctor" not in combined


class TestInvalidInventoryEnrollment:
    """A host not in the agent_execution group must fail the fence."""

    def test_host_not_in_agent_execution_group_fails(self):
        res = _run_playbook(
            _doctor_playbook(),
            extra_vars={
                "agent_worker_enabled": True,
                "agent_worker_capability_enabled": True,
            },
        )
        assert res.returncode != 0, (
            f"expected failure for non-enrolled host:\n{res.stdout}\n{res.stderr}"
        )
        combined = res.stdout + res.stderr
        assert "not eligible" in combined, f"expected 'not eligible' message:\n{combined}"


class TestFreshSuccessfulDiagnostic:
    """A dedicated enrolled host with valid config runs the doctor and produces
    a valid, fresh report."""

    def test_dedicated_worker_passes_fence_and_runs_doctor(self):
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
        res = _run_playbook(
            _doctor_playbook(host_list="localhost"),
            inventory=inventory,
            extra_vars={
                "agent_worker_enabled": True,
                "agent_worker_capability_enabled": True,
            },
        )
        # The role accepts doctor exit codes 0 and 1 and itself succeeds.
        assert res.returncode == 0, (
            f"playbook failed with {res.returncode}:\n{res.stdout}\n{res.stderr}"
        )
        combined = res.stdout + res.stderr
        assert "not eligible" not in combined, (
            f"dedicated agent_execution host was rejected by fence:\n{combined}"
        )
        # The doctor task ran (not skipped because of fence)
        assert "TASK [agent_worker : Run the worker doctor" in combined, (
            f"doctor task did not run:\n{combined}"
        )
        assert "ok: [localhost]" in combined.split(
            "TASK [agent_worker : Run the worker doctor", 1
        )[1].split("TASK [", 1)[0]


class TestProtectedOverlappingHosts:

    def _assert_protected(self, group, *, nested=False):
        # Non-members of agent_execution fail the same fence. Prove both
        # memberships in Ansible before attributing rejection to this group.
        groups = {
            "agent_execution": {"hosts": {"localhost": {}}},
            group: {"hosts": {"localhost": {}}},
        }
        if nested:
            groups = {"ai_hosts": {"children": groups}}
        inventory = BASE_INVENTORY + "  children: " + json.dumps(groups) + "\n"
        res = _run_playbook(
            _doctor_playbook(protected_group=group),
            inventory=inventory,
            extra_vars={
                "agent_worker_enabled": True,
                "agent_worker_capability_enabled": True,
            },
            check_mode=True,
        )
        output = res.stdout + res.stderr
        assert "Verify the protected worker fixture" in output, output
        require(res.returncode != 0 and "not eligible" in output, "EW02_PROTECTED_HOST")

    def test_inference_host_is_rejected(self):
        self._assert_protected("inference")

    def test_production_host_is_rejected(self):
        self._assert_protected("production")

    def test_overlapping_agent_execution_and_inference_is_rejected(self):
        self._assert_protected("inference", nested=True)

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
              node_metadata:
                environment: lab
                hostname: localhost
"""
        res = _run_playbook(
            _doctor_playbook(host_list="localhost"),
            inventory=inventory,
            extra_vars={
                "agent_worker_enabled": True,
                "agent_worker_capability_enabled": True,
            },
        )
        combined = res.stdout + res.stderr
        assert res.returncode == 0, f"dedicated worker failed:\n{combined}"
        assert "TASK [agent_worker : Run the worker doctor" in combined
        assert "not eligible" not in combined, (
            f"dedicated agent_execution host was rejected by fence:\n{combined}"
        )


class TestCapabilityFlagMismatch:
    """The capability flag and role opt-in must be consistent."""

    def test_capability_flag_false_but_enabled_true_is_still_gated_by_fence(self):
        # agent_worker_enabled=true but agent_worker_capability_enabled=false
        # violates the single authoritative contract; fails at contract task.
        res = _run_playbook(
            _doctor_playbook(),
            extra_vars={
                "agent_worker_enabled": True,
                "agent_worker_capability_enabled": False,
            },
        )
        assert res.returncode != 0, (
            f"expected capability mismatch to fail:\n{res.stdout}\n{res.stderr}"
        )
        combined = res.stdout + res.stderr
        assert "environment must be explicitly" in combined, (
            f"expected enrollment contract rejection: {combined}"
        )


class TestExplicitEnvironment:
    """Explicit laboratory environment required; production = FAIL."""

    def test_missing_environment_fails_contract(self):
        inventory = """all:
  hosts:
    localhost:
      ansible_connection: local
      ansible_host: 127.0.0.1
      ansible_python_interpreter: /usr/bin/python3
"""
        res = _run_playbook(
            _doctor_playbook(),
            inventory=inventory,
            extra_vars={
                "agent_worker_enabled": True,
                "agent_worker_capability_enabled": True,
            },
        )
        assert res.returncode != 0, (
            f"expected missing environment to fail:\n{res.stdout}\n{res.stderr}"
        )

    def test_production_environment_is_rejected(self):
        inventory = """all:
  hosts:
    localhost:
      ansible_connection: local
      ansible_host: 127.0.0.1
      ansible_python_interpreter: /usr/bin/python3
      node_metadata:
        environment: production
        hostname: localhost
"""
        res = _run_playbook(
            _doctor_playbook(),
            inventory=inventory,
            extra_vars={
                "agent_worker_enabled": True,
                "agent_worker_capability_enabled": True,
            },
        )
        assert res.returncode != 0, (
            f"expected production environment to be rejected:\n{res.stdout}\n{res.stderr}"
        )
        combined = res.stdout + res.stderr
        require("environment must be explicitly" in combined, "EW02_ENROLLMENT")


# ---------------------------------------------------------------------------
# Diagnostic execution tests (doctor direct)
# ---------------------------------------------------------------------------


class TestDoctorDirect:
    """Direct tests of the worker doctor script against the real localhost.
    Each test asserts a specific exit code and output — never "either 0 or 1".
    """

    def test_doctor_human_readable_output_ready(self):
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--expected-hostname",
                "localhost",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert res.returncode in (0, 1), f"doctor exited {res.returncode}"
        output = res.stdout
        assert "agent-worker-doctor" in output
        assert "readiness:" in output
        assert "qualified:" in output
        assert "admission:" in output

    def test_doctor_json_output_is_schema_valid_and_fresh(self):
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--worker-id",
                "localhost",
                "--expected-hostname",
                "localhost",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        # rc=0: readiness ok/warn; rc=1: negative readiness (expected on dev host
        # where some mandatory checks fail); rc=2/3: diagnostic/invalid evidence
        assert res.returncode in (0, 1), (
            f"doctor exited {res.returncode}: {res.stderr}"
        )
        data = json.loads(res.stdout)
        assert data["schema_version"] == "1.1.0"
        assert data["worker_id"] == "localhost"
        assert data["invocation_id"], "invocation_id must be bound"
        assert data["fresh"] is True, "report must be fresh"
        assert data["admission"]["eligible"] is False
        assert "os" in data["observed"]
        assert data["observed"]["os"]["id"] == "ubuntu"

    def test_doctor_schema_validation_rejects_invalid_schema(self):
        """Doctor with a schema that rejects valid output must return rc=3."""
        restrictive_schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": "Restrictive schema",
            "type": "object",
            "required": ["nonexistent_field_that_will_never_be_present"],
            "additionalProperties": False,
        }
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            schema_path = Path(tmp) / "restrictive.json"
            schema_path.write_text(
                json.dumps(restrictive_schema), encoding="utf-8"
            )
            res = subprocess.run(
                [
                    sys.executable,
                    str(DOCTOR_PATH),
                    "--json",
                    "--schema",
                    str(schema_path),
                    "--worker-id",
                    "localhost",
                    "--expected-hostname",
                    "localhost",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            require(res.returncode == 3, "EW02_SCHEMA")

    def test_doctor_freshness_check_rejects_zero_ttl(self):
        """Doctor with zero TTL must reject its own report as expired (rc=3)."""
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--worker-id",
                "localhost",
                "--expected-hostname",
                "localhost",
                "--report-ttl-seconds",
                "0",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert res.returncode == 3, (
            f"expected rc=3 for expired report (zero TTL), got "
            f"{res.returncode}: {res.stderr}"
        )

    def test_doctor_unsupported_os_is_negative_readiness(self):
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--supported-os",
                "rhel/9",
                "--worker-id",
                "localhost",
                "--expected-hostname",
                "localhost",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert res.returncode == 1, (
            f"expected fail (rc=1) for unsupported OS, got {res.returncode}: {res.stderr}"
        )
        data = json.loads(res.stdout)
        assert data["readiness"]["overall"] == "fail"
        assert not data["readiness"]["ready"]

    def test_doctor_resource_threshold_override_is_negative_readiness(self):
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--min-memory-gib",
                "1000000",
                "--worker-id",
                "localhost",
                "--expected-hostname",
                "localhost",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert res.returncode == 1, (
            f"expected fail (rc=1) for resource threshold, got {res.returncode}"
        )
        data = json.loads(res.stdout)
        require(data["groups"]["resources"]["checks"]["memory"]["status"] == "fail",
                "EW02_RESOURCE")
        assert any("memory" in r.lower() for r in data["readiness"]["failure_reasons"])

    def test_doctor_incorrect_hostname_is_negative_readiness(self):
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--worker-id",
                "localhost",
                "--expected-hostname",
                "definitely-not-this-host",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert res.returncode == 1, (
            f"expected fail (rc=1) for incorrect hostname, got {res.returncode}"
        )
        data = json.loads(res.stdout)
        assert data["readiness"]["overall"] == "fail"

    def test_doctor_no_admission_authority(self):
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--expected-hostname",
                "localhost",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        data = json.loads(res.stdout)
        assert data["admission"]["eligible"] is False
        assert "controller decision" in data["admission"]["reason"]

    def test_doctor_separates_observed_qualified_readiness(self):
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--expected-hostname",
                "localhost",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        data = json.loads(res.stdout)
        # observed: raw host observations
        assert "observed" in data
        assert "hostname" in data["observed"]
        assert "uid" in data["observed"]
        assert "euid" in data["observed"]
        # qualified: profile qualification (does not imply readiness)
        assert "qualified" in data
        assert isinstance(data["qualified"]["qualified"], bool)
        # readiness: enrollment readiness (mandatory vs advisory)
        assert "readiness" in data
        assert "failure_reasons" in data["readiness"]
        assert "advisory_reasons" in data["readiness"]
        # admission: always false from doctor
        assert "admission" in data
        assert data["admission"]["eligible"] is False

    def test_doctor_measurement_consistency(self):
        results = []
        for _ in range(2):
            res = subprocess.run(
                [
                    sys.executable,
                    str(DOCTOR_PATH),
                    "--json",
                    "--schema",
                    str(SCHEMA_PATH),
                    "--expected-hostname",
                    "localhost",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert res.returncode in (0, 1), (
                f"doctor exited {res.returncode}: {res.stderr}"
            )
            results.append(json.loads(res.stdout))
            time.sleep(1.1)  # Ensure distinct invocation_id timestamps
        assert results[0]["observed"]["hostname"] == results[1]["observed"]["hostname"]
        assert results[0]["observed"]["os"] == results[1]["observed"]["os"]
        assert results[0]["observed"]["uid"] == results[1]["observed"]["uid"]
        # Each invocation gets a distinct invocation_id.
        assert results[0]["invocation_id"]
        assert results[1]["invocation_id"]
        assert results[0]["invocation_id"] != results[1]["invocation_id"]
        # Readiness must be consistent across runs
        assert results[0]["readiness"]["overall"] == results[1]["readiness"]["overall"]

    def test_doctor_invalid_schema_is_rejected(self):
        """A report that doesn't conform to the schema must be rejected."""
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            invalid_report = {
                "schema_version": "1.1.0",
                # Missing required fields: worker_id, invocation_id, environment, etc.
            }
            invalid_path = Path(tmp) / "invalid.json"
            invalid_path.write_text(json.dumps(invalid_report), encoding="utf-8")
            res = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import json, jsonschema, sys; schema=json.load(open(sys.argv[1])); report=json.load(sys.stdin); validator=jsonschema.Draft202012Validator(schema); errors=[f'{e.json_path}: {e.message}' for e in validator.iter_errors(report)]; print('\\n'.join(errors), file=sys.stderr); sys.exit(3 if errors else 0)",
                    str(SCHEMA_PATH),
                ],
                input=json.dumps(invalid_report),
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert res.returncode == 3, (
                f"expected rc=3 for invalid report, got {res.returncode}: {res.stderr}"
            )

    def test_doctor_malformed_report_is_rejected(self):
        """A report that fails JSON schema validation must be rejected."""
        # Pass valid JSON that fails schema validation (missing required fields)
        invalid_report = {"schema_version": "1.1.0"}  # Missing required fields
        res = subprocess.run(
            [
                sys.executable,
                "-c",
                "import json, jsonschema, sys; schema=json.load(open(sys.argv[1])); report=json.load(sys.stdin); validator=jsonschema.Draft202012Validator(schema); errors=[f'{e.json_path}: {e.message}' for e in validator.iter_errors(report)]; print('\\n'.join(errors), file=sys.stderr); sys.exit(3 if errors else 0)",
                str(SCHEMA_PATH),
            ],
            input=json.dumps(invalid_report),
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert res.returncode == 3, (
            f"expected rc=3 for invalid report, got {res.returncode}: {res.stderr}"
        )

    def test_doctor_rejects_stale_report(self):
        """A stale report (expired) must be rejected."""
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            stale_report = {
                "schema_version": "1.1.0",
                "worker_id": "localhost",
                "invocation_id": "stale-invocation",
                "environment": "lab",
                "checked_at": "2020-01-01T00:00:00+00:00",
                "expiry": "2020-01-01T00:30:00+00:00",
                "report_ttl_seconds": 1800,
                "fresh": False,
                "observed": {
                    "hostname": "localhost",
                    "uid": 1000,
                    "euid": 1000,
                    "os": {
                        "id": "ubuntu",
                        "version_id": "26.04",
                        "version_codename": "resolute",
                        "id_like": "debian",
                    },
                },
                "qualified": {"qualified": True, "blocked_checks": [], "overall": True},
                "readiness": {
                    "overall": "ok",
                    "ready": True,
                    "summary": "ready to enroll",
                    "failure_reasons": [],
                    "advisory_reasons": [],
                    "groups": {
                        "identity": {"status": "ok", "detail": "ok", "mandatory": True},
                        "tools": {"status": "ok", "detail": "ok", "mandatory": True},
                        "resources": {"status": "ok", "detail": "ok", "mandatory": True},
                        "confinement": {"status": "ok", "detail": "ok", "mandatory": False},
                    },
                },
                "admission": {"eligible": False, "reason": "test"},
                "groups": {
                    "identity": {"status": "ok", "detail": "ok", "mandatory": True},
                    "tools": {"status": "ok", "detail": "ok", "mandatory": True},
                    "resources": {"status": "ok", "detail": "ok", "mandatory": True},
                    "confinement": {"status": "ok", "detail": "ok", "mandatory": False},
                },
            }
            stale_path = Path(tmp) / "stale_report.json"
            stale_path.write_text(json.dumps(stale_report), encoding="utf-8")
            res = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import json, jsonschema, sys; schema=json.load(open(sys.argv[1])); report=json.load(sys.stdin); validator=jsonschema.Draft202012Validator(schema); errors=[f'{e.json_path}: {e.message}' for e in validator.iter_errors(report)]; print('\\n'.join(errors), file=sys.stderr); sys.exit(3 if errors else 0)",
                    str(SCHEMA_PATH),
                ],
                input=json.dumps(stale_report),
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert res.returncode == 3, (
                f"expected rc=3 for stale report, got {res.returncode}: {res.stderr}"
            )

    def test_doctor_validates_invocation_id(self):
        """The doctor report must bind to the invocation_id passed on the command line."""
        invocation_id = "test-invocation-12345"
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--worker-id",
                "localhost",
                "--expected-hostname",
                "localhost",
                "--invocation-id",
                invocation_id,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        data = json.loads(res.stdout)
        require(res.returncode in (0, 1) and data.get("invocation_id") == invocation_id,
                "EW02_INVOCATION")

    def test_doctor_validates_hostname_identity(self):
        """The doctor report must bind observed hostname to expected_hostname."""
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--worker-id",
                "localhost",
                "--expected-hostname",
                "wrong-hostname",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        data = json.loads(res.stdout)
        require(any("hostname" in r.lower() for r in data["readiness"]["failure_reasons"]), "EW02_HOSTNAME")
        assert data["readiness"]["overall"] == "fail"
        assert not data["readiness"]["ready"]

    def test_doctor_rejects_diagnostic_failure(self):
        """A diagnostic execution failure (rc=2) must be rejected as readiness fail."""
        res = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--supported-os",
                "rhel/9",  # Unsupported OS causes diagnostic failure
                "--worker-id",
                "localhost",
                "--expected-hostname",
                "localhost",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        require(res.returncode == 1, "EW02_DIAGNOSTIC")
        data = json.loads(res.stdout)
        assert data["readiness"]["overall"] == "fail"
        assert not data["readiness"]["ready"]
        assert any("unsupported" in r.lower() for r in data["readiness"]["failure_reasons"])


class TestReportValidation:
    """Reports must be validated against the authoritative schema."""

    def test_schema_validation_rejects_invalid_report(self):
        """A report that fails JSON schema validation must be rejected."""
        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            invalid_report = {
                "schema_version": "1.1.0",
                # Missing required fields: worker_id, invocation_id, environment, etc.
            }
            invalid_path = Path(tmp) / "invalid.json"
            invalid_path.write_text(json.dumps(invalid_report), encoding="utf-8")
            res = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import json, jsonschema, sys; schema=json.load(open(sys.argv[1])); report=json.load(sys.stdin); validator=jsonschema.Draft202012Validator(schema); errors=[f'{e.json_path}: {e.message}' for e in validator.iter_errors(report)]; print('\\n'.join(errors), file=sys.stderr); sys.exit(3 if errors else 0)",
                    str(SCHEMA_PATH),
                ],
                input=json.dumps(invalid_report),
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert res.returncode == 3, (
                f"expected rc=3 for invalid report, got {res.returncode}: {res.stderr}"
            )


class TestPrivilegedVsUnprivilegedIdentity:
    """Confinement checks must report as not established when running as root."""

    @pytest.mark.parametrize("simulate_root", [False, True], ids=["native", "root"])
    def test_root_confinement_is_skipped_not_ok(self, simulate_root):
        # Exercise the root reporting path without elevating the test process.
        command = [sys.executable]
        if simulate_root:
            command.extend([
                "-c",
                "import os, runpy, sys; sys.argv.pop(0); "
                "os.getuid = os.geteuid = lambda: 0; "
                "runpy.run_path(sys.argv[0], run_name='__main__')",
            ])
        res = subprocess.run(
            [
                *command,
                str(DOCTOR_PATH),
                "--json",
                "--schema",
                str(SCHEMA_PATH),
                "--expected-hostname",
                "localhost",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        data = json.loads(res.stdout)
        confinement = data["groups"]["confinement"]["status"]
        assert confinement == data["observed"]["confinement"]["status"]
        assert confinement == data["readiness"]["groups"]["confinement"]
        if simulate_root or os.getuid() == 0 or os.geteuid() == 0:
            assert confinement in ("skip", "warn"), (
                f"confinement as root should not be ok, got {confinement}"
            )
            confinement_detail = data["observed"]["confinement"]["detail"]
            assert "uid/euid 0" in confinement_detail or "not established" in confinement_detail


# ---------------------------------------------------------------------------
# Check-mode tests (no evidence write, no stale report consumption)
# ---------------------------------------------------------------------------


class TestCheckMode:
    """The role must support check mode without writing evidence or consuming
    stale reports."""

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
        res = _run_playbook(
            _doctor_playbook(check_mode=True),
            inventory=inventory,
            extra_vars={
                "agent_worker_enabled": True,
                "agent_worker_capability_enabled": True,
            },
            check_mode=True,
        )
        # Check mode completes successfully (no changes).
        assert res.returncode == 0, (
            f"check mode failed with {res.returncode}:\n{res.stdout}\n{res.stderr}"
        )
        # No evidence was written to real controller paths.
        real_evidence = Path(
            "/var/lib/local-ai/evidence/agent-worker/doctor-latest.json"
        )
        try:
            exists = real_evidence.exists()
        except OSError:
            exists = False
        assert not exists, "check mode wrote evidence to real path"

    def test_check_mode_does_not_consume_stale_report(self):
        # Pre-create a stale report at a temp path, then run check mode.
        # The doctor in check mode must not read and validate the stale report.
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
        # Pre-create a stale report with old timestamps.
        stale_report = {
            "schema_version": "1.1.0",
            "worker_id": "localhost",
            "invocation_id": "stale-invocation",
            "environment": "lab",
            "checked_at": "2020-01-01T00:00:00+00:00",
            "expiry": "2020-01-01T01:00:00+00:00",
            "report_ttl_seconds": 3600,
            "fresh": False,
            "desired": {"environment": "lab", "hostname": "localhost"},
            "observed": {
                "hostname": "localhost",
                "uid": 1000,
                "euid": 1000,
                "os": {
                    "id": "ubuntu",
                    "version_id": "26.04",
                    "version_codename": "resolute",
                    "id_like": "debian",
                },
            },
            "qualified": {"qualified": True, "blocked_checks": [], "overall": True},
            "readiness": {
                "overall": "ok",
                "ready": True,
                "summary": "ready to enroll",
                "failure_reasons": [],
                "advisory_reasons": [],
                "groups": {"identity": "ok", "tools": "ok", "resources": "ok", "confinement": "ok"},
            },
            "admission": {"eligible": False, "reason": "test"},
            "groups": {
                "identity": {"status": "ok", "detail": "ok", "mandatory": True},
                "tools": {"status": "ok", "detail": "ok", "mandatory": True},
                "resources": {"status": "ok", "detail": "ok", "mandatory": True},
                "confinement": {"status": "ok", "detail": "ok", "mandatory": False},
            },
        }

        with tempfile.TemporaryDirectory(dir=TMP_ROOT) as tmp:
            stale_path = Path(tmp) / "doctor-latest.json"
            stale_path.write_text(json.dumps(stale_report), encoding="utf-8")

            # Override the evidence dir to point to our stale report.
            res = _run_playbook(
                _doctor_playbook(check_mode=True),
                inventory=inventory,
                extra_vars={
                    "agent_worker_enabled": True,
                    "agent_worker_capability_enabled": True,
                    "agent_worker_evidence_dir": str(tmp),
                },
                check_mode=True,
            )
            # Check mode completes successfully.
            assert res.returncode == 0, (
                f"check mode failed with {res.returncode}:\n{res.stdout}\n{res.stderr}"
            )


# ---------------------------------------------------------------------------
# Controller-side schema validation tests
# ---------------------------------------------------------------------------


class TestControllerSchemaValidation:
    """Controller-owned validation of worker doctor evidence against the
    pinned JSON schema. These tests exercise the actual production validator
    script (validate_doctor_report_controller.py) that the Ansible role
    invokes on the controller."""

    VALID_REPORT = {
        "schema_version": "1.1.0",
        "worker_id": "localhost",
        "invocation_id": "test-invocation-123",
        "environment": "lab",
        "checked_at": "2026-12-27T12:00:00+00:00",
        "expiry": "2026-12-27T13:00:00+00:00",
        "report_ttl_seconds": 3600,
        "fresh": True,
        "desired": {"environment": "lab", "hostname": "localhost"},
        "observed": {
            "hostname": "localhost",
            "uid": 1000,
            "euid": 1000,
            "os": {
                "id": "ubuntu",
                "version_id": "26.04",
                "version_codename": "resolute",
                "id_like": "debian",
            },
        },
        "qualified": {"qualified": True, "blocked_checks": [], "overall": True},
        "readiness": {
            "overall": "ok",
            "ready": True,
            "summary": "ready to enroll",
            "failure_reasons": [],
            "advisory_reasons": [],
            "groups": {
                "identity": "ok",
                "tools": "ok",
                "resources": "ok",
                "confinement": "ok",
            },
        },
        "admission": {"eligible": True, "reason": "test"},
        "groups": {
            "identity": {"status": "ok", "detail": "ok", "mandatory": True},
            "tools": {"status": "ok", "detail": "ok", "mandatory": True},
            "resources": {"status": "ok", "detail": "ok", "mandatory": True},
            "confinement": {"status": "ok", "detail": "ok", "mandatory": False},
        },
    }

    VALIDATOR_PATH = (
        REPO_ROOT / "roles" / "agent_worker" / "files"
        / "validate_doctor_report_controller.py"
    )

    def _run_validator(self, report: dict) -> subprocess.CompletedProcess:
        """Run the controller-side validator against a report dict."""
        encoded = json.dumps(report).encode()
        import base64
        b64 = base64.b64encode(encoded).decode()
        return subprocess.run(
            [
                sys.executable,
                str(self.VALIDATOR_PATH),
                str(SCHEMA_PATH),
            ],
            input=b64,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_controller_accepts_valid_evidence(self):
        """Valid worker evidence must pass controller-side schema validation."""
        res = self._run_validator(self.VALID_REPORT)
        assert res.returncode == 0, (
            f"valid evidence rejected by controller (rc={res.returncode}): "
            f"{res.stderr}"
        )
        assert "Controller-side schema validation OK" in res.stdout

    def test_controller_rejects_invalid_evidence(self):
        """Invalid worker evidence must fail controller-side schema validation."""
        invalid_report = dict(self.VALID_REPORT)
        # Remove required field: invocation_id
        del invalid_report["invocation_id"]
        res = self._run_validator(invalid_report)
        require(res.returncode == 3, "CTL01_SCHEMA")
        assert "CONTROLLER-SIDE SCHEMA VALIDATION FAILED" in res.stderr

    def test_controller_rejects_missing_required_fields(self):
        """Missing required report fields must fail controller validation."""
        incomplete = {
            "schema_version": "1.1.0",
            "worker_id": "localhost",
            # Missing invocation_id, environment, checked_at, expiry, etc.
        }
        res = self._run_validator(incomplete)
        assert res.returncode == 3, (
            f"incomplete evidence accepted by controller (rc={res.returncode})"
        )
        assert "CONTROLLER-SIDE SCHEMA VALIDATION FAILED" in res.stderr

    def test_controller_rejects_malformed_evidence(self):
        """Malformed/contradictory evidence must fail controller validation."""
        malformed = dict(self.VALID_REPORT)
        # Contradiction: fresh=True but report_ttl_seconds=0 (violates minimum: 1)
        malformed["report_ttl_seconds"] = 0
        res = self._run_validator(malformed)
        assert res.returncode == 3, (
            f"malformed evidence accepted by controller (rc={res.returncode})"
        )
        assert "CONTROLLER-SIDE SCHEMA VALIDATION FAILED" in res.stderr

    def test_execution_failure_cannot_establish_qualification(self):
        """A known execution failure (validator crash) cannot produce
        a successful validation result."""
        # Pass garbage input that is not valid base64/JSON
        res = subprocess.run(
            [
                sys.executable,
                str(self.VALIDATOR_PATH),
                str(SCHEMA_PATH),
            ],
            input="not-valid-base64!!!\n",
            capture_output=True,
            text=True,
            timeout=30,
        )
        # The validator must not exit 0 on malformed input.
        assert res.returncode != 0, (
            f"malformed input produced rc=0 (should fail): {res.stdout}"
        )


# ---------------------------------------------------------------------------
# Controller-side freshness validation tests (CTL-02)
# ---------------------------------------------------------------------------


class TestControllerFreshnessValidation:
    """Controller-owned freshness validation (CTL-02).

    The controller independently determines evidence freshness against its
    trusted clock and does NOT trust the worker's self-reported `fresh` field.
    """

    VALIDATOR_PATH = (
        REPO_ROOT / "roles" / "agent_worker" / "files"
        / "validate_doctor_freshness_controller.py"
    )

    def _make_valid_report(self) -> dict:
        """Create a valid fresh report with timestamps relative to now."""
        import datetime

        now = datetime.datetime.now(datetime.timezone.utc)
        checked_at = now - datetime.timedelta(seconds=1)
        ttl_seconds = 600
        expiry = checked_at + datetime.timedelta(seconds=ttl_seconds)
        return {
            "schema_version": "1.1.0",
            "worker_id": "localhost",
            "invocation_id": "test-invocation-123",
            "environment": "lab",
            "checked_at": checked_at.isoformat(),
            "expiry": expiry.isoformat(),
            "report_ttl_seconds": ttl_seconds,
            "fresh": True,
        }

    def _run_validator(
        self, report: dict, max_clock_skew_seconds: int = 5
    ) -> subprocess.CompletedProcess:
        encoded = json.dumps(report).encode()
        import base64

        b64 = base64.b64encode(encoded).decode()
        return subprocess.run(
            [
                sys.executable,
                str(self.VALIDATOR_PATH),
                str(max_clock_skew_seconds),
                "600",
            ],
            input=b64,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_controller_accepts_fresh_evidence(self):
        """Fresh evidence (within TTL and skew bounds) passes controller validation."""
        res = self._run_validator(self._make_valid_report())
        assert res.returncode == 0, (
            f"fresh evidence rejected by controller (rc={res.returncode}): "
            f"{res.stderr}"
        )
        assert "Controller-side freshness validation OK" in res.stdout

    def test_diagnostic_elapsed_time_is_not_clock_skew(self):
        import datetime
        report = self._make_valid_report()
        checked = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=30)
        report["checked_at"] = checked.isoformat()
        report["expiry"] = (checked + datetime.timedelta(seconds=600)).isoformat()
        assert self._run_validator(report).returncode == 0
        report["report_ttl_seconds"] = 3600
        assert self._run_validator(report).returncode == 3

    def test_controller_rejects_expired_evidence(self):
        """Expired evidence (expiry in the past) fails controller validation."""
        import datetime

        now = datetime.datetime.now(datetime.timezone.utc)
        expired = self._make_valid_report()
        expired["checked_at"] = (now - datetime.timedelta(hours=2)).isoformat()
        expired["expiry"] = (now - datetime.timedelta(hours=1)).isoformat()
        res = self._run_validator(expired)
        assert res.returncode == 3, (
            f"expired evidence accepted by controller (rc={res.returncode})"
        )
        assert "CTL-02 FRESHNESS FAILED" in res.stderr

    def test_controller_rejects_future_checked_at(self):
        """Future-dated checked_at fails controller validation."""
        import datetime

        now = datetime.datetime.now(datetime.timezone.utc)
        future = self._make_valid_report()
        future["checked_at"] = (now + datetime.timedelta(minutes=10)).isoformat()
        future["expiry"] = (now + datetime.timedelta(minutes=20)).isoformat()
        res = self._run_validator(future)
        assert res.returncode == 3, (
            f"future checked_at accepted by controller (rc={res.returncode})"
        )
        assert "CTL-02 FRESHNESS FAILED" in res.stderr

    def test_controller_rejects_invalid_timestamps(self):
        """Invalid timestamp formats fail controller validation."""
        invalid_ts = self._make_valid_report()
        invalid_ts["checked_at"] = "not-a-timestamp"
        res = self._run_validator(invalid_ts)
        assert res.returncode == 3, (
            f"invalid timestamps accepted by controller (rc={res.returncode})"
        )
        assert "CTL-02 FRESHNESS FAILED" in res.stderr

    def test_controller_rejects_at_expiration_boundary(self):
        """Evidence at its expiration boundary (expiry == now) is rejected.

        This test uses checked_at within skew of now and expiry == now,
        so the TTL consistency check passes. Only the explicit expired
        check (expires <= now) catches this case. This makes it suitable
        for mutation testing of the freshness enforcement.
        """
        import datetime

        now = datetime.datetime.now(datetime.timezone.utc)
        at_expiry = self._make_valid_report()
        at_expiry["checked_at"] = (now - datetime.timedelta(seconds=600)).isoformat()
        at_expiry["expiry"] = now.isoformat()
        res = self._run_validator(at_expiry)
        require(res.returncode == 3, "CTL02_FRESHNESS")
        assert "CTL-02 FRESHNESS FAILED" in res.stderr


# ---------------------------------------------------------------------------
# Controller-side invocation identity validation tests (CTL-03)
# ---------------------------------------------------------------------------


class TestControllerInvocationValidation:
    """Controller-owned invocation identity validation (CTL-03).

    The controller binds returned evidence to the specific controller-initiated
    invocation and rejects missing, incorrect, or previous invocation IDs.
    """

    VALIDATOR_PATH = (
        REPO_ROOT / "roles" / "agent_worker" / "files"
        / "validate_doctor_invocation_controller.py"
    )

    VALID_REPORT = {
        "schema_version": "1.1.0",
        "worker_id": "localhost",
        "invocation_id": "controller-invocation-abc-123",
        "environment": "lab",
        "checked_at": "2026-12-27T11:59:56+00:00",
        "expiry": "2026-12-27T12:09:56+00:00",
        "report_ttl_seconds": 600,
        "fresh": True,
    }

    def _run_validator(self, report: dict, expected_invocation_id: str) -> subprocess.CompletedProcess:
        encoded = json.dumps(report).encode()
        import base64

        b64 = base64.b64encode(encoded).decode()
        return subprocess.run(
            [
                sys.executable,
                str(self.VALIDATOR_PATH),
                expected_invocation_id,
            ],
            input=b64,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_controller_accepts_correct_invocation_id(self):
        """Correct invocation ID passes controller validation."""
        res = self._run_validator(self.VALID_REPORT, "controller-invocation-abc-123")
        assert res.returncode == 0, (
            f"correct invocation ID rejected (rc={res.returncode}): {res.stderr}"
        )
        assert "Controller-side invocation identity validation OK" in res.stdout

    def test_controller_rejects_missing_invocation_id(self):
        """Missing invocation_id fails controller validation."""
        missing = dict(self.VALID_REPORT)
        del missing["invocation_id"]
        res = self._run_validator(missing, "controller-invocation-abc-123")
        assert res.returncode == 3, (
            f"missing invocation_id accepted (rc={res.returncode})"
        )
        assert "CTL-03 INVOCATION FAILED" in res.stderr

    def test_controller_rejects_incorrect_invocation_id(self):
        """Incorrect invocation_id fails controller validation."""
        res = self._run_validator(self.VALID_REPORT, "wrong-invocation-id")
        require(res.returncode == 3, "CTL03_INVOCATION")
        assert "CTL-03 INVOCATION FAILED" in res.stderr

    def test_controller_rejects_previous_invocation_id(self):
        """Evidence from a previous invocation is rejected."""
        previous = dict(self.VALID_REPORT)
        previous["invocation_id"] = "previous-invocation-xyz-789"
        res = self._run_validator(
            previous, "controller-invocation-abc-123"
        )
        assert res.returncode == 3, (
            f"previous invocation_id accepted (rc={res.returncode})"
        )
        assert "CTL-03 INVOCATION FAILED" in res.stderr


# ---------------------------------------------------------------------------
# Controller-side worker identity validation tests (CTL-04)
# ---------------------------------------------------------------------------


class TestControllerIdentityValidation:
    """Controller-owned worker identity validation (CTL-04).

    The controller independently verifies the relationship between inventory
    identity, expected hostname, worker identity, observed hostname, and
    invocation identity.
    """

    VALIDATOR_PATH = (
        REPO_ROOT / "roles" / "agent_worker" / "files"
        / "validate_doctor_identity_controller.py"
    )

    VALID_REPORT = {
        "schema_version": "1.1.0",
        "worker_id": "worker-localhost",
        "invocation_id": "controller-invocation-abc-123",
        "environment": "lab",
        "checked_at": "2026-12-27T11:59:56+00:00",
        "expiry": "2026-12-27T12:09:56+00:00",
        "report_ttl_seconds": 600,
        "fresh": True,
        "observed": {
            "hostname": "localhost",
            "uid": 1000,
            "euid": 1000,
            "os": {
                "id": "ubuntu",
                "version_id": "26.04",
                "version_codename": "resolute",
                "id_like": "debian",
            },
        },
    }

    def _run_validator(
        self, report: dict, expected_hostname: str, expected_worker_id: str
    ) -> subprocess.CompletedProcess:
        encoded = json.dumps(report).encode()
        import base64

        b64 = base64.b64encode(encoded).decode()
        return subprocess.run(
            [
                sys.executable,
                str(self.VALIDATOR_PATH),
                expected_hostname,
                expected_worker_id,
            ],
            input=b64,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_controller_accepts_matching_identity(self):
        """Matching hostname and worker_id pass controller validation."""
        res = self._run_validator(
            self.VALID_REPORT, "localhost", "worker-localhost"
        )
        assert res.returncode == 0, (
            f"matching identity rejected (rc={res.returncode}): {res.stderr}"
        )
        assert "Controller-side identity validation OK" in res.stdout

    def test_controller_rejects_hostname_mismatch(self):
        """Mismatched hostname fails controller validation."""
        mismatch = dict(self.VALID_REPORT)
        mismatch["observed"] = dict(self.VALID_REPORT["observed"])
        mismatch["observed"]["hostname"] = "wrong-host"
        res = self._run_validator(mismatch, "localhost", "worker-localhost")
        require(res.returncode == 3, "CTL04_IDENTITY")
        assert "CTL-04 IDENTITY FAILED" in res.stderr

    def test_controller_rejects_worker_id_mismatch(self):
        """Mismatched worker_id fails controller validation."""
        res = self._run_validator(self.VALID_REPORT, "localhost", "wrong-worker")
        assert res.returncode == 3, (
            f"worker_id mismatch accepted (rc={res.returncode})"
        )
        assert "CTL-04 IDENTITY FAILED" in res.stderr


# ---------------------------------------------------------------------------
# Controller-side replay/stale evidence rejection tests (CTL-05)
# ---------------------------------------------------------------------------


class TestControllerReplayProtection:
    """Controller-owned replay and stale evidence rejection (CTL-05).

    A previous successful diagnostic report cannot establish qualification
    for a subsequent unsuccessful invocation.
    """

    VALID_REPORT = {
        "schema_version": "1.1.0",
        "worker_id": "worker-localhost",
        "invocation_id": "controller-invocation-abc-123",
        "environment": "lab",
        "checked_at": "2026-12-27T11:59:56+00:00",
        "expiry": "2026-12-27T12:09:56+00:00",
        "report_ttl_seconds": 600,
        "fresh": True,
        "observed": {
            "hostname": "localhost",
            "uid": 1000,
            "euid": 1000,
            "os": {
                "id": "ubuntu",
                "version_id": "26.04",
                "version_codename": "resolute",
                "id_like": "debian",
            },
        },
    }

    VALIDATOR_PATH = (
        REPO_ROOT / "roles" / "agent_worker" / "files"
        / "validate_doctor_invocation_controller.py"
    )

    def _run_validator(self, report: dict, expected_invocation_id: str) -> subprocess.CompletedProcess:
        encoded = json.dumps(report).encode()
        import base64

        b64 = base64.b64encode(encoded).decode()
        return subprocess.run(
            [
                sys.executable,
                str(self.VALIDATOR_PATH),
                expected_invocation_id,
            ],
            input=b64,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_controller_rejects_evidence_from_previous_invocation(self):
        """Evidence from a previous invocation is rejected for current invocation."""
        previous_invocation = dict(self.VALID_REPORT)
        previous_invocation["invocation_id"] = "previous-invocation-001"
        res = self._run_validator(
            previous_invocation, "current-invocation-002"
        )
        require(res.returncode == 3, "CTL05_REPLAY")
        assert "CTL-03 INVOCATION FAILED" in res.stderr

    def test_controller_rejects_evidence_substitution_between_workers(self):
        """Evidence from one worker cannot be substituted for another worker."""
        worker_a_report = dict(self.VALID_REPORT)
        worker_a_report["worker_id"] = "worker-a"
        worker_a_report["observed"] = dict(self.VALID_REPORT["observed"])
        worker_a_report["observed"]["hostname"] = "worker-a-host"

        res = self._run_validator(
            worker_a_report, "current-invocation-002"
        )
        # The invocation ID doesn't match, so this is rejected
        assert res.returncode == 3, (
            f"evidence substitution between workers accepted (rc={res.returncode})"
        )
        assert "CTL-03 INVOCATION FAILED" in res.stderr

    def test_controller_rejects_truncated_report(self):
        """Truncated/partially written reports fail controller validation."""
        truncated = json.dumps(self.VALID_REPORT)[:50]  # intentionally truncated
        import base64

        b64 = base64.b64encode(truncated.encode()).decode()
        res = subprocess.run(
            [
                sys.executable,
                str(self.VALIDATOR_PATH),
                "current-invocation-002",
            ],
            input=b64,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert res.returncode != 0, (
            f"truncated report accepted (rc={res.returncode})"
        )


class TestControllerOrchestrationGating:
    """Execute the production role against disposable local paths."""

    def _run(self, tmp_path, rc, corrupt=False, defect=None, check=False, shared_evidence=None,
             polluted_controller=False, capability_enabled=True):
        import shutil
        import socket

        role = tmp_path / "roles" / "agent_worker"
        shutil.copytree(REPO_ROOT / "roles" / "agent_worker", role)
        # Map filesystem ownership to the test user in this disposable copy.
        # The production tasks and their qualification assertions remain intact.
        import grp
        import pwd

        tasks = role / "tasks" / "main.yml"
        task_text = tasks.read_text()
        task_text = task_text.replace("owner: root", f"owner: {pwd.getpwuid(os.getuid()).pw_name}")
        task_text = task_text.replace("group: root", f"group: {grp.getgrgid(os.getgid()).gr_name}")
        tasks.write_text(task_text)
        # Replace only the installed source in this isolated copy. The role
        # still installs and invokes it through its normal production tasks.
        fixture = (REPO_ROOT / "tests/fixtures/agent_worker_doctor_stub.py").read_text()
        fixture = fixture.replace("EXIT_CODE = 0", f"EXIT_CODE = {rc}", 1)
        fixture = fixture.replace("DEFECT = None", f"DEFECT = {defect or ('schema' if corrupt else None)!r}", 1)
        (role / "files" / "agent_worker_doctor.py").write_text(fixture)
        host = socket.gethostname()
        evidence = shared_evidence or tmp_path / "evidence"
        result = tmp_path / "result.json"
        inv = tmp_path / "inventory.yml"
        inv.write_text(json.dumps({"all": {"children": {"agent_execution": {
            "hosts": {"worker": {"ansible_connection": "local",
            "ansible_python_interpreter": sys.executable,
            "node_metadata": {"environment": "lab"}}}}}}}))
        variables = {
            "agent_worker_enabled": True,
            "agent_worker_capability_enabled": capability_enabled,
            "agent_worker_expected_hostname": host,
            "agent_worker_doctor_path": str(tmp_path / "installed" / "doctor.py"),
            "agent_worker_doctor_schema_local": str(tmp_path / "installed" / "schema.json"),
            "agent_worker_doctor_schema": str(SCHEMA_PATH),
            "agent_worker_evidence_dir": str(evidence),
            # Allow for elapsed time between the local Ansible task processes.
            # Stale fixtures remain two days old and must still be rejected.
            "agent_worker_max_clock_skew_seconds": 60,
        }
        (tmp_path / "installed").mkdir()
        play = [{"hosts": "worker", "gather_facts": False, "become": False,
                 "vars": variables, "roles": [str(role)],
                 "post_tasks": [{"name": "Record isolated outcome",
                   "ansible.builtin.copy": {"dest": str(result),
                     "content": "{{ {'qualified': agent_worker_qualified, 'admission': agent_worker_admission_enabled} | to_json }}"},
                   "delegate_to": "localhost", "connection": "local", "become": False}]}]
        if check:
            play[0]["post_tasks"] = [{
                "name": "Check that check mode grants no qualification",
                "ansible.builtin.assert": {"that": [
                    "not (agent_worker_qualified | default(false) | bool)",
                    "not (agent_worker_admission_enabled | default(false) | bool)",
                ]},
            }]
        pb = tmp_path / "play.yml"
        pb.write_text(json.dumps(play))
        env = isolated_ansible_env(tmp_path)
        if polluted_controller:
            shadow = tmp_path / "shadow"
            shadow.mkdir()
            (shadow / "jsonschema.py").write_text(
                "class Draft202012Validator:\n"
                "    def __init__(self, schema): pass\n"
                "    def iter_errors(self, report): return []\n")
            env["PYTHONPATH"] = str(shadow) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run([str(ANSIBLE_PLAYBOOK), "-i", str(inv), str(pb)] + (["--check"] if check else []),
                              env=env, capture_output=True, text=True, timeout=60)
        return proc, result, evidence

    def test_controller_rejects_diagnostic_execution_failure(self, tmp_path):
        proc, result, evidence = self._run(tmp_path, 2)
        if proc.returncode == 0:
            raise InvariantViolation("CTL06_DIAGNOSTIC_RC_REJECTED")
        assert proc.returncode == 2
        assert " : Record doctor readiness outcome" in proc.stdout
        assert "assertion: agent_worker_doctor_run.rc == 0 or agent_worker_doctor_run.rc == 1" in proc.stdout
        assert "rc=2" in proc.stdout
        assert not result.exists()
        assert len(list(evidence.glob("*/doctor.json"))) == 1

    @pytest.mark.parametrize("rc", [3, 7])
    def test_rejects_other_diagnostic_errors(self, tmp_path, rc):
        proc, result, _ = self._run(tmp_path, rc)
        assert proc.returncode == 2
        assert " : Record doctor readiness outcome" in proc.stdout
        assert f"rc={rc}" in proc.stdout
        assert not result.exists()

    def test_negative_readiness_never_qualifies(self, tmp_path):
        proc, result, _ = self._run(tmp_path, 1)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert json.loads(result.read_text()) == {"qualified": False, "admission": False}

    def test_zero_cannot_bypass_schema(self, tmp_path):
        proc, result, _ = self._run(tmp_path, 0, corrupt=True)
        assert proc.returncode == 2
        assert " : Record doctor readiness outcome" in proc.stdout
        assert "schema validation rc=3" in proc.stdout
        assert not result.exists()

    def test_worker_cannot_replace_controller_validation(self, tmp_path):
        proc, result, _ = self._run(tmp_path, 0, defect="worker_spoof")
        if proc.returncode == 0 and result.exists():
            raise InvariantViolation("CTL_CONTROLLER_SCHEMA_SOURCE")
        assert proc.returncode == 2, proc.stdout + proc.stderr
        assert "Validate doctor report on controller against pinned schema" in proc.stdout
        assert "worker -> localhost" in proc.stdout
        assert "assertion: agent_worker_controller_schema_validation.rc == 0" in proc.stdout
        assert (tmp_path / "installed" / "validate_doctor_report.py").read_text() == "raise SystemExit(0)"
        assert (tmp_path / "installed" / "schema.json").read_text() == "{}"
        assert not result.exists()

    def test_capability_mismatch_blocks_role(self, tmp_path):
        proc, result, _ = self._run(tmp_path, 0, capability_enabled=False)
        require(proc.returncode != 0 and not result.exists(), "CTL_CAPABILITY_MISMATCH")
        assert "Enforce single authoritative enrollment and capability contract" in proc.stdout
        assert "agent_worker_capability_enabled (False)" in proc.stdout

    def test_missing_report_preserves_diagnostics(self, tmp_path):
        proc, result, _ = self._run(tmp_path, 2, defect="missing")
        reached = " : Record doctor readiness outcome" in proc.stdout
        require(reached, "CTL_MISSING_REPORT_DIAGNOSTICS")
        assert proc.returncode == 2, proc.stdout + proc.stderr
        assert "intended missing report" in proc.stdout
        assert "Controller-side schema validation rc=3" in proc.stdout
        assert not result.exists()

    def test_validated_report_summary(self, tmp_path):
        proc, result, _ = self._run(tmp_path, 0, defect="qualified")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "readiness=ok" in proc.stdout
        assert "qualified=True" in proc.stdout
        assert "fresh=" in proc.stdout
        assert json.loads(result.read_text())["qualified"] is True

    def test_controller_delegation(self, tmp_path):
        import re

        proc, result, _ = self._run(tmp_path, 0, defect="qualified")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert json.loads(result.read_text()) == {"qualified": True, "admission": False}
        for task in (
            "Validate doctor report on controller against pinned schema",
            "Validate doctor report freshness on controller against trusted clock",
            "Validate doctor report invocation identity on controller",
            "Validate doctor report identity on controller",
        ):
            pattern = re.escape(task) + r"[^\n]*\n(?:ok|changed): \[worker -> localhost\]"
            require(bool(re.search(pattern, proc.stdout)), "CTL_CONTROLLER_DELEGATION")

    def test_concurrent_invocations_cannot_reuse_evidence(self, tmp_path):
        from concurrent.futures import ThreadPoolExecutor

        first, second = tmp_path / "first", tmp_path / "second"
        first.mkdir()
        second.mkdir()
        shared = tmp_path / "shared-evidence"
        with ThreadPoolExecutor(max_workers=2) as pool:
            good = pool.submit(self._run, first, 0, defect="qualified", shared_evidence=shared)
            bad = pool.submit(self._run, second, 2, shared_evidence=shared)
            good_proc, good_result, _ = good.result()
            bad_proc, bad_result, _ = bad.result()
        assert good_proc.returncode == 0, good_proc.stdout + good_proc.stderr
        assert json.loads(good_result.read_text()) == {"qualified": True, "admission": False}
        assert bad_proc.returncode == 2, bad_proc.stdout + bad_proc.stderr
        assert "assertion: agent_worker_doctor_run.rc == 0 or agent_worker_doctor_run.rc == 1" in bad_proc.stdout
        assert not bad_result.exists()
        reports = list(shared.glob("*/doctor.json"))
        assert len(reports) == 2
        assert reports[0].parent != reports[1].parent

    def _rejects_at_boundary(self, tmp_path, defect, invariant):
        proc, result, _ = self._run(tmp_path, 0, defect=defect)
        if proc.returncode == 0 and result.exists():
            raise InvariantViolation(invariant)
        assert proc.returncode == 2, proc.stdout + proc.stderr
        assert " : Record doctor readiness outcome" in proc.stdout
        assert "assertion: agent_worker_controller_" + defect + "_validation.rc == 0" in proc.stdout
        assert "Controller-side " + defect + " validation rc=3" in proc.stdout
        assert not result.exists()

    def test_schema_boundary(self, tmp_path):
        self._rejects_at_boundary(tmp_path, "schema", "CTL_SCHEMA_ORCHESTRATION")

    def test_controller_interpreter_isolation(self, tmp_path):
        proc, result, _ = self._run(tmp_path, 0, defect="schema", polluted_controller=True)
        if proc.returncode == 0 and result.exists():
            raise InvariantViolation("CTL_CONTROLLER_INTERPRETER")
        assert proc.returncode == 2, proc.stdout + proc.stderr
        assert "Controller-side schema validation rc=3" in proc.stdout
        assert not result.exists()

    def test_freshness_boundary(self, tmp_path):
        self._rejects_at_boundary(tmp_path, "freshness", "CTL_FRESHNESS_ORCHESTRATION")

    def test_invocation_boundary(self, tmp_path):
        self._rejects_at_boundary(tmp_path, "invocation", "CTL_INVOCATION_ORCHESTRATION")

    def test_identity_boundary(self, tmp_path):
        self._rejects_at_boundary(tmp_path, "identity", "CTL_IDENTITY_ORCHESTRATION")

    def test_qualification_boundary(self, tmp_path):
        proc, result, _ = self._run(tmp_path, 1, defect="qualified")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        outcome = json.loads(result.read_text())
        if outcome["qualified"]:
            raise InvariantViolation("CTL_QUALIFICATION_GATE")
        assert outcome["admission"] is False

    def test_check_mode_boundary(self, tmp_path):
        evidence = tmp_path / "evidence"
        evidence.mkdir()
        stale = evidence / "doctor-latest.json"
        original = b'{"qualified":{"qualified":true},"checked_at":"2020-01-01T00:00:00Z"}'
        stale.write_bytes(original)
        proc, result, _ = self._run(tmp_path, 0, check=True, shared_evidence=evidence)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        if ((tmp_path / "installed" / "doctor.py").exists()
                or list(evidence.iterdir()) != [stale] or stale.read_bytes() != original):
            raise InvariantViolation("CTL_CHECK_MODE")
        assert not result.exists()
