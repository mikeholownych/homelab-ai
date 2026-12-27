"""Contract for the agent execution worker doctor (read-only, no host mutation).

Tests import roles/agent_worker/files/agent_worker_doctor.py directly and
exercise pure check functions with injected run/read/which inspectors so no
host state is touched.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import unittest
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
    platform_release="26.04",
    platform_codename="resolute",
    run=None,
    read=None,
    which=None,
):
    return doctor.Context(
        environment=environment,
        hostname=hostname,
        platform_release=platform_release,
        platform_codename=platform_codename,
        run=run,
        read=read,
        which=which,
    )


class IdentityTests(unittest.TestCase):
    def test_supported_os_is_ok(self):
        ctx = _ctx(platform_release="26.04")
        status, detail = doctor.check_identity(ctx)
        self.assertEqual(status, OK)
        self.assertIn("26.04", detail)

    def test_unsupported_os_is_fail(self):
        ctx = _ctx(platform_release="99.04")
        status, detail = doctor.check_identity(ctx)
        self.assertEqual(status, FAIL)
        self.assertIn("unsupported", detail)

    def test_hostname_matches_inventory(self):
        ctx = _ctx(hostname="ai-5820-test-01")
        status, detail = doctor.check_hostname(ctx, "ai-5820-test-01")
        self.assertEqual(status, OK)

    def test_hostname_mismatch_is_fail(self):
        ctx = _ctx(hostname="other-host")
        status, detail = doctor.check_hostname(ctx, "ai-5820-test-01")
        self.assertEqual(status, FAIL)

    def test_known_environment_is_ok(self):
        for env in ("lab", "production"):
            with self.subTest(env=env):
                self.assertEqual(doctor.check_environment(_ctx(environment=env))[0], OK)

    def test_unknown_environment_is_warn(self):
        self.assertEqual(doctor.check_environment(_ctx(environment="staging"))[0], WARN)


class ToolsTests(unittest.TestCase):
    def test_present_tool_is_ok(self):
        ctx = _ctx(which=lambda name: "/usr/bin/" + name)
        self.assertEqual(doctor.check_tool(ctx, "git")[0], OK)

    def test_missing_tool_is_fail(self):
        ctx = _ctx(which=lambda name: None)
        self.assertEqual(doctor.check_tool(ctx, "git")[0], FAIL)
        self.assertIn("never installs", doctor.check_tool(ctx, "git")[1])


class ResourceTests(unittest.TestCase):
    def test_memory_above_minimum_is_ok(self):
        def read(path, default=""):
            return "MemTotal:        8388608 kB\n" if path == "/proc/meminfo" else default

        ctx = _ctx(read=read)
        status, detail = doctor.check_memory_gib(ctx, min_gib=4)
        self.assertEqual(status, OK)
        self.assertIn("8.0 GiB", detail)

    def test_memory_below_minimum_is_warn(self):
        def read(path, default=""):
            return "MemTotal:        2097152 kB\n" if path == "/proc/meminfo" else default

        ctx = _ctx(read=read)
        status, detail = doctor.check_memory_gib(ctx, min_gib=4)
        self.assertEqual(status, WARN)

    def test_disk_above_minimum_is_ok(self):
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=50 * 1024 ** 3)):
            ctx = _ctx()
            self.assertEqual(doctor.check_disk_gib(ctx, min_gib=20)[0], OK)

    def test_disk_below_minimum_is_warn(self):
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=5 * 1024 ** 3)):
            ctx = _ctx()
            self.assertEqual(doctor.check_disk_gib(ctx, min_gib=20)[0], WARN)

    def test_cpu_count_is_ok(self):
        with mock.patch.object(os, "cpu_count", return_value=4):
            ctx = _ctx()
            self.assertEqual(doctor.check_cpu(ctx)[0], OK)

    def test_cgroup_v2_available_is_ok(self):
        ctx = _ctx()
        with mock.patch.object(Path, "exists", return_value=True):
            self.assertEqual(doctor.check_cgroup_v2(ctx)[0], OK)

    def test_cgroup_v2_missing_is_warn(self):
        ctx = _ctx()
        with mock.patch.object(Path, "exists", return_value=False):
            self.assertEqual(doctor.check_cgroup_v2(ctx)[0], WARN)


class ConfinementTests(unittest.TestCase):
    def test_userns_available_is_ok(self):
        ctx = _ctx(run=lambda cmd, **kw: (0, "", ""))
        self.assertEqual(doctor.check_userns(ctx)[0], OK)

    def test_userns_unavailable_is_warn(self):
        ctx = _ctx(run=lambda cmd, **kw: (1, "", "Operation not permitted"))
        self.assertEqual(doctor.check_userns(ctx)[0], WARN)

    def test_seccomp_filter_is_ok(self):
        def read(path, default=""):
            return "Seccomp:\t2\n" if path == "/proc/self/status" else default

        ctx = _ctx(read=read)
        self.assertEqual(doctor.check_seccomp(ctx)[0], OK)

    def test_seccomp_not_filter_is_warn(self):
        def read(path, default=""):
            return "Seccomp:\t1\n" if path == "/proc/self/status" else default

        ctx = _ctx(read=read)
        self.assertEqual(doctor.check_seccomp(ctx)[0], WARN)

    def test_apparmor_enabled_is_ok(self):
        ctx = _ctx(read=lambda path, default="": "Y\n")
        self.assertEqual(doctor.check_apparmor(ctx)[0], OK)

    def test_apparmor_disabled_is_warn(self):
        ctx = _ctx(read=lambda path, default="": "N\n")
        self.assertEqual(doctor.check_apparmor(ctx)[0], WARN)


class BuildResultTests(unittest.TestCase):
    def test_result_has_required_fields(self):
        ctx = _ctx()
        groups = doctor.collect_groups(ctx)
        result = doctor.build_result(ctx, groups, worker_id="w1")
        for key in ("schema_version", "worker_id", "environment", "checked_at", "expiry", "groups", "readiness"):
            self.assertIn(key, result)
        self.assertEqual(result["worker_id"], "w1")
        self.assertEqual(result["schema_version"], "1.0.0")

    def test_readiness_fail_when_any_group_fails(self):
        groups = {
            "identity": {"status": OK},
            "tools": {"status": FAIL},
            "resources": {"status": OK},
            "confinement": {"status": OK},
        }
        readiness = doctor.readiness_from_groups(groups)
        self.assertEqual(readiness["overall"], FAIL)
        self.assertFalse(readiness["ready"])
        self.assertIn("tools", readiness["failure_reasons"][0])

    def test_readiness_ok_when_all_ok(self):
        groups = {name: {"status": OK} for name in ("identity", "tools", "resources", "confinement")}
        readiness = doctor.readiness_from_groups(groups)
        self.assertEqual(readiness["overall"], OK)
        self.assertTrue(readiness["ready"])

    def test_worst_uses_fail_rank(self):
        self.assertEqual(doctor.worst([SKIP, OK, WARN]), WARN)
        self.assertEqual(doctor.worst([SKIP]), SKIP)
        self.assertEqual(doctor.worst([]), SKIP)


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
        self.assertEqual(redacted["nested"]["os_release"], "26.04")


class SchemaTests(unittest.TestCase):
    def test_schema_file_is_valid_json(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["title"], "Agent Execution Worker Doctor Result")

    def test_valid_result_passes_schema(self):
        ctx = _ctx()
        groups = doctor.collect_groups(ctx)
        result = doctor.build_result(ctx, groups, worker_id="w1")
        errors = doctor.validate_against_schema(result, SCHEMA_PATH)
        self.assertEqual([], errors)


if __name__ == "__main__":
    unittest.main()
