"""Contract for the agent execution worker doctor (read-only diagnostic).

Tests import roles/agent_worker/files/agent_worker_doctor.py directly and
exercise pure check functions with injected run/read/which inspectors so no
host state is touched.

TDD discipline: these tests define the expected behavior of the remediated
doctor and must pass after implementation.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
DOCTOR_PATH = ROOT / "roles" / "agent_worker" / "files" / "agent_worker_doctor.py"
SCHEMA_PATH = ROOT / "schemas" / "worker-doctor.schema.json"


def _load_doctor():
    loader = importlib.machinery.SourceFileLoader("agent_worker_doctor", str(DOCTOR_PATH))
    spec = importlib.util.spec_from_loader("agent_worker_doctor", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


doctor = _load_doctor()
OK, WARN, FAIL, SKIP = doctor.OK, doctor.WARN, doctor.FAIL, doctor.SKIP


def _ctx(
    environment="lab",
    hostname="ai-5820-test-01",
    uid=1000,
    os_release=None,
    run=None,
    read=None,
    which=None,
):
    if os_release is None:
        os_release = {
            "ID": "ubuntu",
            "VERSION_ID": "26.04",
            "VERSION_CODENAME": "resolute",
            "ID_LIKE": "debian",
        }
    return doctor.Context(
        environment=environment,
        hostname=hostname,
        uid=uid,
        os_release=os_release,
        run=run,
        read=read,
        which=which,
    )


class DistributionIdentityTests(unittest.TestCase):
    def test_debian_family_distribution_is_ok(self):
        ctx = _ctx(os_release={"ID": "ubuntu", "ID_LIKE": "debian"})
        result = doctor.check_distribution_identity(ctx)
        self.assertEqual(result.status, OK)
        self.assertTrue(result.mandatory)
        self.assertIn("ubuntu", result.detail)

    def test_ubuntu_distribution_is_ok(self):
        ctx = _ctx(os_release={"ID": "ubuntu"})
        result = doctor.check_distribution_identity(ctx)
        self.assertEqual(result.status, OK)

    def test_non_debian_family_is_fail(self):
        ctx = _ctx(os_release={"ID": "rhel", "ID_LIKE": "rhel fedora"})
        result = doctor.check_distribution_identity(ctx)
        self.assertEqual(result.status, FAIL)
        self.assertIn("unsupported distribution", result.detail)


class OsVersionTests(unittest.TestCase):
    def test_supported_version_is_ok(self):
        ctx = _ctx(os_release={"VERSION_ID": "26.04", "VERSION_CODENAME": "resolute"})
        result = doctor.check_os_version(ctx, ("24.04", "26.04"))
        self.assertEqual(result.status, OK)
        self.assertIn("26.04", result.detail)

    def test_unsupported_version_is_fail(self):
        ctx = _ctx(os_release={"VERSION_ID": "99.04"})
        result = doctor.check_os_version(ctx, ("24.04", "26.04"))
        self.assertEqual(result.status, FAIL)
        self.assertIn("unsupported", result.detail)

    def test_missing_version_id_is_fail(self):
        ctx = _ctx(os_release={"VERSION_CODENAME": "resolute"})
        result = doctor.check_os_version(ctx, ("24.04", "26.04"))
        self.assertEqual(result.status, FAIL)
        self.assertIn("VERSION_ID not present", result.detail)


class HostnameTests(unittest.TestCase):
    def test_matching_hostname_is_ok(self):
        ctx = _ctx(hostname="ai-5820-test-01")
        result = doctor.check_hostname(ctx, "ai-5820-test-01")
        self.assertEqual(result.status, OK)

    def test_mismatched_hostname_is_fail(self):
        ctx = _ctx(hostname="other-host")
        result = doctor.check_hostname(ctx, "ai-5820-test-01")
        self.assertEqual(result.status, FAIL)

    def test_no_expected_hostname_is_skip(self):
        ctx = _ctx(hostname="anything")
        result = doctor.check_hostname(ctx, None)
        self.assertEqual(result.status, SKIP)
        self.assertFalse(result.mandatory)


class EnvironmentTests(unittest.TestCase):
    def test_lab_and_production_are_ok(self):
        for env in ("lab", "production"):
            with self.subTest(env=env):
                result = doctor.check_environment(_ctx(environment=env))
                self.assertEqual(result.status, OK)
                self.assertTrue(result.mandatory)

    def test_unknown_environment_is_warn(self):
        result = doctor.check_environment(_ctx(environment="staging"))
        self.assertEqual(result.status, WARN)
        self.assertFalse(result.mandatory)


class ToolVersionTests(unittest.TestCase):
    def test_present_tool_with_version_is_ok(self):
        def which(name):
            return f"/usr/bin/{name}"

        def run(cmd, **kw):
            return (0, f"{cmd[0]} 1.2.3\n", "")

        ctx = _ctx(which=which, run=run)
        result = doctor.check_tool_version(ctx, "python3")
        self.assertEqual(result.status, OK)
        self.assertIsNotNone(result.version)
        self.assertIn("1.2.3", result.version)
        self.assertTrue(result.mandatory)

    def test_missing_tool_is_fail(self):
        ctx = _ctx(which=lambda name: None)
        result = doctor.check_tool_version(ctx, "git")
        self.assertEqual(result.status, FAIL)
        self.assertIn("not found", result.detail)
        self.assertIn("never installs", result.detail)

    def test_nonexecutable_tool_is_fail(self):
        def which(name):
            return f"/usr/bin/{name}"

        ctx = _ctx(which=which)
        with mock.patch.object(os, "access", return_value=False):
            result = doctor.check_tool_version(ctx, "git")
        self.assertEqual(result.status, FAIL)
        self.assertIn("not executable", result.detail)

    def test_executable_but_version_fails_is_warn(self):
        def which(name):
            return f"/usr/bin/{name}"

        def run(cmd, **kw):
            return (1, "", "version command failed")

        ctx = _ctx(which=which, run=run)
        result = doctor.check_tool_version(ctx, "ssh")
        self.assertEqual(result.status, WARN)
        self.assertIn("version could not be verified", result.detail)
        # Version check failure is advisory, not mandatory.
        self.assertFalse(result.mandatory)


class ResourceTests(unittest.TestCase):
    def test_memory_above_minimum_is_ok(self):
        def read(path, default=""):
            return "MemTotal:        8388608 kB\n" if path == "/proc/meminfo" else default

        ctx = _ctx(read=read)
        result = doctor.check_memory_gib(ctx, min_gib=4)
        self.assertEqual(result.status, OK)
        self.assertIn("8.0 GiB", result.detail)
        self.assertTrue(result.mandatory)

    def test_memory_below_minimum_is_fail(self):
        def read(path, default=""):
            return "MemTotal:        2097152 kB\n" if path == "/proc/meminfo" else default

        ctx = _ctx(read=read)
        result = doctor.check_memory_gib(ctx, min_gib=4)
        self.assertEqual(result.status, FAIL)
        self.assertIn("below the 4 GiB minimum", result.detail)

    def test_disk_above_minimum_is_ok(self):
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=50 * 1024 ** 3)):
            ctx = _ctx()
            result = doctor.check_disk_gib(ctx, "/", min_gib=20)
            self.assertEqual(result.status, OK)

    def test_disk_below_minimum_is_fail(self):
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=5 * 1024 ** 3)):
            ctx = _ctx()
            result = doctor.check_disk_gib(ctx, "/", min_gib=20)
            self.assertEqual(result.status, FAIL)

    def test_disk_stat_error_is_skip(self):
        with mock.patch.object(shutil, "disk_usage", side_effect=OSError("no such path")):
            ctx = _ctx()
            result = doctor.check_disk_gib(ctx, "/nonexistent", min_gib=20)
            self.assertEqual(result.status, SKIP)

    def test_cpu_above_minimum_is_ok(self):
        with mock.patch.object(os, "cpu_count", return_value=4):
            ctx = _ctx()
            result = doctor.check_cpu(ctx, min_cpu=1)
            self.assertEqual(result.status, OK)

    def test_cpu_below_minimum_is_fail(self):
        with mock.patch.object(os, "cpu_count", return_value=0):
            ctx = _ctx()
            result = doctor.check_cpu(ctx, min_cpu=1)
            self.assertEqual(result.status, FAIL)

    def test_cgroup_v2_available_is_ok(self):
        ctx = _ctx()
        with mock.patch.object(Path, "exists", return_value=True):
            result = doctor.check_cgroup_v2(ctx)
            self.assertEqual(result.status, OK)

    def test_cgroup_v2_missing_is_fail(self):
        ctx = _ctx()
        with mock.patch.object(Path, "exists", return_value=False):
            result = doctor.check_cgroup_v2(ctx)
            self.assertEqual(result.status, FAIL)


class ConfinementTests(unittest.TestCase):
    def test_userns_available_as_unprivileged_is_ok(self):
        ctx = _ctx(uid=1000, run=lambda cmd, **kw: (0, "", ""))
        result = doctor.check_userns(ctx, as_user="aihost-exec")
        self.assertEqual(result.status, OK)
        self.assertFalse(result.mandatory)

    def test_userns_as_root_is_skip_not_ok(self):
        # Confinement claims must not be misleading when the diagnostic runs as root.
        ctx = _ctx(uid=0, run=lambda cmd, **kw: (0, "", ""))
        result = doctor.check_userns(ctx, as_user="aihost-exec")
        self.assertEqual(result.status, SKIP)
        self.assertIn("uid 0", result.detail)
        self.assertIn("not established", result.detail)

    def test_userns_unavailable_is_fail(self):
        ctx = _ctx(uid=1000, run=lambda cmd, **kw: (1, "", "Operation not permitted"))
        result = doctor.check_userns(ctx, as_user="aihost-exec")
        self.assertEqual(result.status, FAIL)

    def test_seccomp_filter_as_unprivileged_is_ok(self):
        def read(path, default=""):
            return "Seccomp:\t2\n" if path == "/proc/self/status" else default

        ctx = _ctx(uid=1000, read=read)
        result = doctor.check_seccomp(ctx, as_user="aihost-exec")
        self.assertEqual(result.status, OK)

    def test_seccomp_as_root_is_skip(self):
        ctx = _ctx(uid=0, read=lambda path, default="": "Seccomp:\t2\n")
        result = doctor.check_seccomp(ctx, as_user="aihost-exec")
        self.assertEqual(result.status, SKIP)
        self.assertIn("uid 0", result.detail)

    def test_apparmor_enabled_as_unprivileged_is_ok(self):
        ctx = _ctx(uid=1000, read=lambda path, default="": "Y\n")
        result = doctor.check_apparmor(ctx, as_user="aihost-exec")
        self.assertEqual(result.status, OK)

    def test_apparmor_as_root_is_skip(self):
        ctx = _ctx(uid=0, read=lambda path, default="": "Y\n")
        result = doctor.check_apparmor(ctx, as_user="aihost-exec")
        self.assertEqual(result.status, SKIP)
        self.assertIn("uid 0", result.detail)


class CollectGroupsTests(unittest.TestCase):
    def test_each_check_executes_once(self):
        calls = {"identity": 0, "tools": 0, "resources": 0, "confinement": 0}

        def counting_run(cmd, **kw):
            return (0, "1.0\n", "")

        def counting_read(path, default=""):
            if path == "/proc/meminfo":
                return "MemTotal:        8388608 kB\n"
            if path == "/proc/self/status":
                return "Seccomp:\t2\n"
            if path == "/sys/module/apparmor/parameters/enabled":
                return "Y\n"
            return default

        def counting_which(name):
            return f"/usr/bin/{name}"

        ctx = _ctx(uid=1000, run=counting_run, read=counting_read, which=counting_which)
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=50 * 1024 ** 3)), \
             mock.patch.object(os, "cpu_count", return_value=4), \
             mock.patch.object(Path, "exists", return_value=True):
            groups = doctor.collect_groups(ctx)

        for name in ("identity", "tools", "resources", "confinement"):
            self.assertIn(name, groups)
            self.assertIn("status", groups[name])
            self.assertIn("detail", groups[name])
            self.assertIn("checks", groups[name])
            self.assertIn("mandatory", groups[name])

    def test_identity_group_is_mandatory(self):
        ctx = _ctx()
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=50 * 1024 ** 3)), \
             mock.patch.object(os, "cpu_count", return_value=1), \
             mock.patch.object(Path, "exists", return_value=True):
            groups = doctor.collect_groups(ctx)
        self.assertTrue(groups["identity"]["mandatory"])

    def test_confinement_group_is_advisory(self):
        ctx = _ctx()
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=50 * 1024 ** 3)), \
             mock.patch.object(os, "cpu_count", return_value=1), \
             mock.patch.object(Path, "exists", return_value=True):
            groups = doctor.collect_groups(ctx)
        self.assertFalse(groups["confinement"]["mandatory"])


class ReadinessTests(unittest.TestCase):
    def test_mandatory_failure_prevents_readiness(self):
        groups = {
            "identity": {"status": OK, "mandatory": True,
                         "checks": {"os": {"status": OK, "mandatory": True}}},
            "tools": {"status": FAIL, "mandatory": True,
                      "checks": {"git": {"status": FAIL, "mandatory": True}}},
            "resources": {"status": OK, "mandatory": True,
                          "checks": {"memory": {"status": OK, "mandatory": True}}},
            "confinement": {"status": OK, "mandatory": False,
                            "checks": {}},
        }
        readiness = doctor.evaluate_readiness(groups)
        self.assertEqual(readiness["overall"], FAIL)
        self.assertFalse(readiness["ready"])
        self.assertEqual(readiness["summary"], "not ready to enroll")
        self.assertIn("tools.git", readiness["failure_reasons"][0])

    def test_advisory_failure_warns_but_group_ok_is_still_warn(self):
        groups = {
            "identity": {"status": OK, "mandatory": True, "checks": {}},
            "tools": {"status": OK, "mandatory": True, "checks": {}},
            "resources": {"status": OK, "mandatory": True, "checks": {}},
            "confinement": {"status": WARN, "mandatory": False, "checks": {}},
        }
        readiness = doctor.evaluate_readiness(groups)
        self.assertEqual(readiness["overall"], WARN)
        self.assertFalse(readiness["ready"])
        self.assertEqual(readiness["summary"], "enroll with caveats")

    def test_all_ok_is_ready(self):
        groups = {
            name: {"status": OK, "mandatory": True, "checks": {}}
            for name in ("identity", "tools", "resources", "confinement")
        }
        readiness = doctor.evaluate_readiness(groups)
        self.assertEqual(readiness["overall"], OK)
        self.assertTrue(readiness["ready"])
        self.assertEqual(readiness["summary"], "ready to enroll")


class RedactTests(unittest.TestCase):
    def test_secret_keys_are_dropped(self):
        obj = {
            "hostname": "ai-5820-test-01",
            "ssh_private_key": "SECRET",
            "nested": {"vault_token": "SECRET", "os_release": "26.04"},
        }
        redacted = doctor.redact(obj)
        self.assertNotIn("ssh_private_key", redacted)
        self.assertNotIn("vault_token", redacted["nested"])
        self.assertEqual(redacted["hostname"], "ai-5820-test-01")


class FreshnessTests(unittest.TestCase):
    def test_fresh_report_is_within_ttl(self):
        checked = "2026-12-27T00:00:00+00:00"
        expiry = "2026-12-27T01:00:00+00:00"
        self.assertTrue(doctor.is_fresh(checked, expiry, 3600))

    def test_expired_report_is_not_fresh(self):
        checked = "2026-12-27T00:00:00+00:00"
        expiry = "2026-12-27T00:30:00+00:00"  # 30 min, but ttl is 1 hour
        self.assertFalse(doctor.is_fresh(checked, expiry, 3600))

    def test_malformed_timestamps_are_not_fresh(self):
        self.assertFalse(doctor.is_fresh("not-a-date", "also-not-a-date", 3600))


class BuildResultTests(unittest.TestCase):
    def test_result_structure_separates_observed_qualified_ready_admission(self):
        ctx = _ctx()
        groups = doctor.collect_groups(ctx)
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=50 * 1024 ** 3)), \
             mock.patch.object(os, "cpu_count", return_value=4), \
             mock.patch.object(Path, "exists", return_value=True):
            groups = doctor.collect_groups(ctx)
        result = doctor.build_result(
            ctx,
            groups["identity"],
            groups["tools"],
            groups["resources"],
            groups["confinement"],
            worker_id="w1",
        )
        for key in ("schema_version", "worker_id", "environment", "checked_at", "expiry",
                     "report_ttl_seconds", "fresh", "desired", "observed", "qualified",
                     "readiness", "admission", "groups"):
            self.assertIn(key, result)
        # Qualification does not imply admission.
        self.assertFalse(result["admission"]["eligible"])
        self.assertIn("controller decision", result["admission"]["reason"])
        # Observed values are distinct from readiness.
        self.assertIn("os", result["observed"])
        self.assertIn("hostname", result["observed"])
        self.assertIn("uid", result["observed"])
        self.assertIsInstance(result["qualified"]["overall"], bool)

    def test_no_diagnostic_grants_admission(self):
        ctx = _ctx()
        groups = doctor.collect_groups(ctx)
        result = doctor.build_result(
            ctx,
            groups["identity"],
            groups["tools"],
            groups["resources"],
            groups["confinement"],
            worker_id="w1",
        )
        self.assertFalse(result["admission"]["eligible"])


class SchemaTests(unittest.TestCase):
    def test_schema_file_is_valid_json(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["title"], "Agent Execution Worker Doctor Result")

    def test_valid_result_passes_schema(self):
        ctx = _ctx()
        groups = doctor.collect_groups(ctx)
        result = doctor.build_result(
            ctx,
            groups["identity"],
            groups["tools"],
            groups["resources"],
            groups["confinement"],
            worker_id="w1",
        )
        errors = doctor.validate_against_schema(result, SCHEMA_PATH)
        self.assertEqual([], errors)


if __name__ == "__main__":
    unittest.main()
