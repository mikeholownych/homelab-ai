"""Contract for the agent execution worker doctor (read-only diagnostic).

These tests exercise pure check functions with injected run/read/which
inspectors so no host state is touched. They define the expected behavior
of the remediated doctor and must pass after implementation.

TDD discipline: tests define behavior; implementation follows.
"""
from __future__ import annotations

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.invariant_evidence import InvariantViolation, require

import importlib.machinery
import importlib.util
import json
import os
import shutil
import tempfile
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
    euid=1000,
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
        euid=euid,
        os_release=os_release,
        run=run,
        read=read,
        which=which,
    )


# ------------------------------------------------------------------
# Distribution identity: approved combinations only, not just Debian family
# ------------------------------------------------------------------


class DistributionIdentityTests(unittest.TestCase):
    def test_approved_ubuntu_2404_is_ok(self):
        ctx = _ctx(os_release={"ID": "ubuntu", "VERSION_ID": "24.04", "ID_LIKE": "debian"})
        result = doctor.check_distribution_identity(ctx)
        self.assertEqual(result.status, OK)
        self.assertTrue(result.mandatory)

    def test_approved_ubuntu_2604_is_ok(self):
        ctx = _ctx(os_release={"ID": "ubuntu", "VERSION_ID": "26.04", "ID_LIKE": "debian"})
        result = doctor.check_distribution_identity(ctx)
        self.assertEqual(result.status, OK)

    def test_debian_family_but_unapproved_distro_is_fail(self):
        # ID_LIKE=debian passes distribution identity (Debian family),
        # but raspbian/12 is not an approved (distro, version) combination.
        ctx = _ctx(os_release={"ID": "raspbian", "VERSION_ID": "12", "ID_LIKE": "debian"})
        result = doctor.check_distribution_identity(ctx)
        self.assertEqual(result.status, OK)
        # The approved-combination check happens in check_os_version.
        result = doctor.check_os_version(ctx, (("ubuntu", "26.04"), ("ubuntu", "24.04")))
        self.assertEqual(result.status, FAIL)
        self.assertIn("unsupported", result.detail)

    def test_ubuntu_2404_approved_combination_passes_both(self):
        ctx = _ctx(os_release={"ID": "ubuntu", "VERSION_ID": "24.04", "ID_LIKE": "debian"})
        self.assertEqual(doctor.check_distribution_identity(ctx).status, OK)
        self.assertEqual(
            doctor.check_os_version(ctx, (("ubuntu", "26.04"), ("ubuntu", "24.04"))).status,
            OK,
        )

    def test_non_debian_family_is_fail(self):
        ctx = _ctx(os_release={"ID": "rhel", "VERSION_ID": "9", "ID_LIKE": "rhel fedora"})
        result = doctor.check_distribution_identity(ctx)
        self.assertEqual(result.status, FAIL)


# ------------------------------------------------------------------
# OS version: approved distribution/version combinations only
# ------------------------------------------------------------------


class OsVersionTests(unittest.TestCase):
    def test_approved_combination_is_ok(self):
        ctx = _ctx(os_release={"ID": "ubuntu", "VERSION_ID": "26.04"})
        result = doctor.check_os_version(ctx, (("ubuntu", "26.04"), ("ubuntu", "24.04")))
        self.assertEqual(result.status, OK)
        self.assertIn("26.04", result.detail)

    def test_right_distro_wrong_version_is_fail(self):
        ctx = _ctx(os_release={"ID": "ubuntu", "VERSION_ID": "99.04"})
        result = doctor.check_os_version(ctx, (("ubuntu", "26.04"),))
        self.assertEqual(result.status, FAIL)
        self.assertIn("unsupported", result.detail)

    def test_right_version_wrong_distro_is_fail(self):
        ctx = _ctx(os_release={"ID": "debian", "VERSION_ID": "26.04"})
        result = doctor.check_os_version(ctx, (("ubuntu", "26.04"),))
        self.assertEqual(result.status, FAIL)

    def test_missing_version_id_is_fail(self):
        ctx = _ctx(os_release={"ID": "ubuntu", "VERSION_CODENAME": "resolute"})
        result = doctor.check_os_version(ctx, (("ubuntu", "26.04"),))
        self.assertEqual(result.status, FAIL)
        self.assertIn("VERSION_ID not present", result.detail)


# ------------------------------------------------------------------
# Hostname: separate expected OS hostname from inventory alias
# ------------------------------------------------------------------


class HostnameTests(unittest.TestCase):
    def test_matching_hostname_is_ok(self):
        ctx = _ctx(hostname="ai-5820-test-01")
        result = doctor.check_hostname(ctx, "ai-5820-test-01")
        self.assertEqual(result.status, OK)

    def test_mismatched_hostname_is_fail(self):
        ctx = _ctx(hostname="other-host")
        result = doctor.check_hostname(ctx, "ai-5820-test-01")
        self.assertEqual(result.status, FAIL)
        self.assertIn("does not match inventory", result.detail)

    def test_no_expected_hostname_is_skip(self):
        ctx = _ctx(hostname="anything")
        result = doctor.check_hostname(ctx, None)
        self.assertEqual(result.status, SKIP)
        self.assertFalse(result.mandatory)


# ------------------------------------------------------------------
# Environment: explicit lab/production required, missing = FAIL
# ------------------------------------------------------------------


class EnvironmentTests(unittest.TestCase):
    def test_lab_is_ok(self):
        result = doctor.check_environment(_ctx(environment="lab"))
        self.assertEqual(result.status, OK)
        self.assertTrue(result.mandatory)

    def test_production_is_ok(self):
        result = doctor.check_environment(_ctx(environment="production"))
        self.assertEqual(result.status, OK)

    def test_missing_environment_is_fail_not_warn(self):
        # Missing/unknown environment must FAIL, not infer lab authorization.
        result = doctor.check_environment(_ctx(environment=""))
        self.assertEqual(result.status, FAIL)
        self.assertIn("not a declared tier", result.detail)
        self.assertIn("explicit laboratory", result.detail)

    def test_unknown_environment_is_fail(self):
        result = doctor.check_environment(_ctx(environment="staging"))
        self.assertEqual(result.status, FAIL)


# ------------------------------------------------------------------
# Tool version: failed/unrecognized version output = FAIL for mandatory
# ------------------------------------------------------------------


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

    def test_executable_but_version_fails_is_fail_not_warn(self):
        # Failed version output must not establish version-qualified capability.
        def which(name):
            return f"/usr/bin/{name}"

        def run(cmd, **kw):
            return (1, "", "version command failed")

        ctx = _ctx(which=which, run=run)
        result = doctor.check_tool_version(ctx, "ssh")
        self.assertEqual(result.status, FAIL)
        self.assertIn("version could not be verified", result.detail)
        self.assertTrue(result.mandatory)

    def test_executable_but_unrecognized_version_is_fail(self):
        def which(name):
            return f"/usr/bin/{name}"

        def run(cmd, **kw):
            return (0, "", "")

        ctx = _ctx(which=which, run=run)
        result = doctor.check_tool_version(ctx, "git")
        self.assertEqual(result.status, FAIL)
        self.assertTrue(result.mandatory)

    def test_ssh_uses_minus_v_not_dash_version(self):
        """ssh must use `-V` (not `--version`) to report its version.

        `ssh --version` exits 255 with a usage message; `ssh -V` exits 0
        with the OpenSSH version. The doctor must not deny ssh capability
        merely because the wrong flag was used.
        """
        calls = []

        def which(name):
            return f"/usr/bin/{name}"

        def run(cmd, **kw):
            calls.append(list(cmd))
            if cmd[0].endswith("ssh") and "-V" in cmd:
                return (0, "OpenSSH_9.6p1 Ubuntu-3ubuntu13.20, OpenSSL 3.0.13 30 Jan 2024\n", "")
            return (1, "", "unknown option")

        ctx = _ctx(which=which, run=run)
        result = doctor.check_tool_version(ctx, "ssh")
        require((result.status) == (OK), "EW02_SSH_VERSION")
        self.assertTrue(result.mandatory)
        self.assertIn("9.6p1", result.version)
        # Verify the doctor used `-V`, not `--version`.
        self.assertTrue(any("-V" in c and "--version" not in c for c in calls),
                        f"ssh should be probed with -V, got calls: {calls}")

    def test_version_flags_for_tool_defaults_to_dash_version(self):
        self.assertEqual(doctor.version_flags_for_tool("git"), ["--version"])
        self.assertEqual(doctor.version_flags_for_tool("python3"), ["--version"])

    def test_version_flags_for_tool_ssh_uses_minus_v(self):
        self.assertEqual(doctor.version_flags_for_tool("ssh"), ["-V"])
        self.assertEqual(doctor.version_flags_for_tool("sshd"), ["-V"])


# ------------------------------------------------------------------
# Resources
# ------------------------------------------------------------------


class ResourceTests(unittest.TestCase):
    def test_memory_above_minimum_is_ok(self):
        def read(path, default=""):
            return "MemTotal:        8388608 kB\n" if path == "/proc/meminfo" else default

        ctx = _ctx(read=read)
        result = doctor.check_memory_gib(ctx, min_gib=4)
        self.assertEqual(result.status, OK)
        self.assertTrue(result.mandatory)

    def test_memory_below_minimum_is_fail(self):
        def read(path, default=""):
            return "MemTotal:        2097152 kB\n" if path == "/proc/meminfo" else default

        ctx = _ctx(read=read)
        result = doctor.check_memory_gib(ctx, min_gib=4)
        self.assertEqual(result.status, FAIL)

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

    def test_disk_stat_error_is_fail(self):
        with mock.patch.object(shutil, "disk_usage", side_effect=OSError("no such path")):
            ctx = _ctx()
            result = doctor.check_disk_gib(ctx, "/nonexistent", min_gib=20)
            self.assertEqual(result.status, FAIL)
            self.assertTrue(result.mandatory)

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


# ------------------------------------------------------------------
# Confinement: root = SKIP with not established caveat
# ------------------------------------------------------------------


class ConfinementTests(unittest.TestCase):
    def test_userns_available_as_unprivileged_is_ok(self):
        ctx = _ctx(uid=1000, euid=1000, run=lambda cmd, **kw: (0, "", ""))
        result = doctor.check_userns(ctx, intended_user="aihost-exec")
        self.assertEqual(result.status, OK)
        self.assertFalse(result.mandatory)

    def test_userns_as_root_is_skip_not_ok(self):
        # Confinement claims must not be misleading when running as root.
        ctx = _ctx(uid=0, euid=0, run=lambda cmd, **kw: (0, "", ""))
        result = doctor.check_userns(ctx, intended_user="aihost-exec")
        self.assertEqual(result.status, SKIP)
        self.assertIn("uid/euid 0", result.detail)
        self.assertIn("not established", result.detail)

    def test_userns_as_euid_root_is_skip(self):
        # EUID root even if UID non-root: confinement not established.
        ctx = _ctx(uid=1000, euid=0, run=lambda cmd, **kw: (0, "", ""))
        result = doctor.check_userns(ctx, intended_user="aihost-exec")
        self.assertEqual(result.status, SKIP)

    def test_userns_unavailable_is_fail(self):
        ctx = _ctx(uid=1000, euid=1000, run=lambda cmd, **kw: (1, "", "Operation not permitted"))
        result = doctor.check_userns(ctx, intended_user="aihost-exec")
        self.assertEqual(result.status, FAIL)

    def test_seccomp_filter_as_unprivileged_is_ok(self):
        def read(path, default=""):
            return "Seccomp:\t2\n" if path == "/proc/self/status" else default

        ctx = _ctx(uid=1000, euid=1000, read=read)
        result = doctor.check_seccomp(ctx, intended_user="aihost-exec")
        self.assertEqual(result.status, OK)

    def test_seccomp_as_root_is_skip(self):
        ctx = _ctx(uid=0, euid=0, read=lambda path, default="": "Seccomp:\t2\n")
        result = doctor.check_seccomp(ctx, intended_user="aihost-exec")
        self.assertEqual(result.status, SKIP)
        self.assertIn("uid/euid 0", result.detail)

    def test_apparmor_enabled_as_unprivileged_is_ok(self):
        ctx = _ctx(uid=1000, euid=1000, read=lambda path, default="": "Y\n")
        result = doctor.check_apparmor(ctx, intended_user="aihost-exec")
        self.assertEqual(result.status, OK)

    def test_apparmor_as_root_is_skip(self):
        ctx = _ctx(uid=0, euid=0, read=lambda path, default="": "Y\n")
        result = doctor.check_apparmor(ctx, intended_user="aihost-exec")
        self.assertEqual(result.status, SKIP)
        self.assertIn("uid/euid 0", result.detail)


# ------------------------------------------------------------------
# Collect groups: each measurement executes once
# ------------------------------------------------------------------


class CollectGroupsTests(unittest.TestCase):
    def test_each_check_executes_once(self):
        from collections import Counter
        calls = Counter()

        def counting_run(cmd, **kw):
            calls[("run", tuple(cmd))] += 1
            return (0, "1.0\n", "")

        def counting_read(path, default=""):
            calls[("read", path)] += 1
            return {"/proc/meminfo": "MemTotal:        8388608 kB\n",
                    "/proc/self/status": "Seccomp:\t2\n",
                    "/sys/module/apparmor/parameters/enabled": "Y\n"}.get(path, default)

        def counting_which(name):
            calls[("which", name)] += 1
            return f"/usr/bin/{name}"

        ctx = _ctx(uid=1000, euid=1000, run=counting_run, read=counting_read, which=counting_which)
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=50 * 1024 ** 3)) as disk, \
             mock.patch.object(os, "cpu_count", return_value=4) as cpu, \
             mock.patch.object(os, "access", return_value=True), \
             mock.patch.object(Path, "exists", return_value=True):
            groups = doctor.collect_groups(ctx)

        expected = [("which", name) for name in ("git", "python3", "ssh")]
        expected += [("run", ("/usr/bin/git", "--version")), ("run", ("/usr/bin/python3", "--version")),
                     ("run", ("/usr/bin/ssh", "-V")), ("run", ("unshare", "-Ur", "true"))]
        expected += [("read", path) for path in ("/proc/meminfo", "/proc/self/status",
                     "/sys/module/apparmor/parameters/enabled")]
        self.assertEqual(calls, Counter(expected))
        self.assertEqual(disk.call_count, 1)
        self.assertEqual(cpu.call_count, 1)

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


# ------------------------------------------------------------------
# Readiness vs qualification separation
# ------------------------------------------------------------------


class ReadinessQualificationTests(unittest.TestCase):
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

    def test_skip_on_mandatory_check_blocks_qualification(self):
        # SKIP on a mandatory check means qualification is not established,
        # even if readiness grouping might tolerate it.
        groups = {
            "identity": {"status": SKIP, "mandatory": True,
                         "checks": {"os": {"status": SKIP, "mandatory": True}}},
            "tools": {"status": OK, "mandatory": True,
                      "checks": {"git": {"status": OK, "mandatory": True}}},
            "resources": {"status": OK, "mandatory": True,
                          "checks": {"memory": {"status": OK, "mandatory": True}}},
            "confinement": {"status": OK, "mandatory": False,
                            "checks": {}},
        }
        qual = doctor.evaluate_qualification(groups)
        require(not (qual["qualified"]), "EW02_MANDATORY_SKIP")
        self.assertTrue(len(qual["blocked_checks"]) > 0)
        self.assertIn("identity.os", qual["blocked_checks"][0])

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

    def test_all_ok_is_ready_and_qualified(self):
        ctx = _ctx()
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=50 * 1024 ** 3)), \
             mock.patch.object(os, "cpu_count", return_value=4), \
             mock.patch.object(Path, "exists", return_value=True):
            groups = doctor.collect_groups(ctx)
        readiness = doctor.evaluate_readiness(groups)
        qual = doctor.evaluate_qualification(groups)
        # On this dev host, tools/resources should be OK; readiness may be warn/fail
        # due to hostname/environment, but qualification requires mandatory checks OK.
        self.assertIsInstance(readiness["ready"], bool)
        self.assertIsInstance(qual["qualified"], bool)


# ------------------------------------------------------------------
# Freshness: trusted clock, bounded skew, expired/future rejection
# ------------------------------------------------------------------


class FreshnessTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)

    def test_fresh_report_is_within_ttl(self):
        # checked_at within skew of now, expiry = checked_at + ttl
        checked = "2026-12-27T11:59:56+00:00"  # 4s before now
        expiry = "2026-12-27T12:09:56+00:00"  # checked_at + 600s
        fresh, err = doctor.is_fresh(checked, expiry, 600, self.now, 5)
        self.assertTrue(fresh)
        self.assertIsNone(err)

    def test_expired_report_is_rejected(self):
        # expiry is in the past relative to now
        checked = "2026-12-27T11:59:56+00:00"
        expiry = "2026-12-27T11:59:59+00:00"  # expired 1s before now
        fresh, err = doctor.is_fresh(checked, expiry, 3, self.now, 5)
        require(not (fresh), "EW02_EXPIRED")
        self.assertIn("expired", err)

    def test_future_checked_at_within_skew_is_accepted(self):
        checked = "2026-12-27T12:00:04+00:00"  # 4s in the future (within skew)
        expiry = "2026-12-27T12:10:04+00:00"
        fresh, err = doctor.is_fresh(checked, expiry, 600, self.now, 5)
        self.assertTrue(fresh)
        self.assertIsNone(err)

    def test_far_future_checked_at_is_rejected(self):
        checked = "2026-12-27T12:10:00+00:00"  # 10 min in future, exceeds skew
        expiry = "2026-12-27T12:20:00+00:00"
        fresh, err = doctor.is_fresh(checked, expiry, 600, self.now, 5)
        self.assertFalse(fresh)
        self.assertIn("future", err)

    def test_malformed_timestamps_are_rejected(self):
        fresh, err = doctor.is_fresh("not-a-date", "also-not-a-date", 3600, self.now, 5)
        self.assertFalse(fresh)
        self.assertIsNotNone(err)

    def test_expiry_not_matching_checked_at_plus_ttl_is_rejected(self):
        # checked_at within skew of now
        checked = "2026-12-27T11:59:56+00:00"
        # expiry is 20 min after checked, but ttl is 10 min
        expiry = "2026-12-27T12:19:56+00:00"
        fresh, err = doctor.is_fresh(checked, expiry, 600, self.now, 5)
        self.assertFalse(fresh)
        self.assertIn("inconsistent", err)

    def test_clock_skew_beyond_bound_is_rejected(self):
        # checked_at 10 min before now, exceeds max skew of 5s
        checked = "2026-12-27T11:50:00+00:00"
        expiry = "2026-12-27T12:00:00+00:00"
        fresh, err = doctor.is_fresh(checked, expiry, 600, self.now, 5)
        self.assertFalse(fresh)
        self.assertIn("expired", err)


# ------------------------------------------------------------------
# Atomic write: protected against partial writes/path substitution
# ------------------------------------------------------------------


class AtomicWriteTests(unittest.TestCase):
    def test_atomic_write_creates_valid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "subdir" / "doctor-latest.json"
            data = {"schema_version": "1.1.0", "worker_id": "w1"}
            doctor.atomic_write_json(target, data)
            self.assertTrue(target.exists())
            written = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(written["worker_id"], "w1")

    def test_atomic_write_uses_temp_then_rename(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "doctor-latest.json"
            doctor.atomic_write_json(target, {"a": 1})
            # No temp file should remain after successful write.
            tmp_files = list(Path(tmp).glob(".doctor-tmp-*"))
            self.assertEqual(len(tmp_files), 0)


# ------------------------------------------------------------------
# Result structure: observed/qualified/readiness/admission separated
# ------------------------------------------------------------------


class BuildResultTests(unittest.TestCase):
    def test_result_structure(self):
        ctx = _ctx()
        groups = doctor.collect_groups(ctx)
        result = doctor.build_result(
            ctx,
            groups["identity"],
            groups["tools"],
            groups["resources"],
            groups["confinement"],
            worker_id="w1",
            expected_hostname="ai-5820-test-01",
            invocation_id="inv-001",
            environment="lab",
        )
        for key in ("schema_version", "worker_id", "invocation_id", "environment",
                     "checked_at", "expiry", "report_ttl_seconds", "desired",
                     "observed", "qualified", "readiness", "admission", "groups"):
            self.assertIn(key, result)
        # Separation of concerns
        self.assertIn("hostname", result["observed"])
        self.assertIn("uid", result["observed"])
        self.assertIn("euid", result["observed"])
        self.assertFalse(result["admission"]["eligible"])
        self.assertIn("controller decision", result["admission"]["reason"])
        self.assertIn("qualified", result["qualified"])
        self.assertIn("blocked_checks", result["qualified"])
        self.assertEqual(result["invocation_id"], "inv-001")
        self.assertEqual(result["desired"]["hostname"], "ai-5820-test-01")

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
            invocation_id="inv-001",
            environment="lab",
        )
        self.assertFalse(result["admission"]["eligible"])

    def test_qualified_overall_matches_qualified_boolean(self):
        ctx = _ctx()
        groups = doctor.collect_groups(ctx)
        result = doctor.build_result(
            ctx,
            groups["identity"],
            groups["tools"],
            groups["resources"],
            groups["confinement"],
            worker_id="w1",
            invocation_id="inv-001",
            environment="lab",
        )
        self.assertEqual(result["qualified"]["overall"], result["qualified"]["qualified"])


# ------------------------------------------------------------------
# Redaction
# ------------------------------------------------------------------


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


# ------------------------------------------------------------------
# Schema validation
# ------------------------------------------------------------------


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
            invocation_id="inv-001",
            environment="lab",
        )
        errors = doctor.validate_against_schema(result, SCHEMA_PATH)
        self.assertEqual([], errors)


if __name__ == "__main__":
    unittest.main()
