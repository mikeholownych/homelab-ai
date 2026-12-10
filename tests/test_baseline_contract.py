from __future__ import annotations

from collections.abc import Callable
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import getpass
from pathlib import Path
from unittest import mock

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]

PLAYBOOKS = {
    "bootstrap": REPO_ROOT / "playbooks" / "bootstrap.yml",
    "baseline": REPO_ROOT / "playbooks" / "baseline.yml",
    "site": REPO_ROOT / "playbooks" / "site.yml",
}

ROLE_ROOT = REPO_ROOT / "roles"
ROLE_NAMES = ("base_os", "time_sync", "storage", "networking", "users", "ssh", "security")

CONTROL_KEYS = {
    "name",
    "when",
    "tags",
    "vars",
    "register",
    "notify",
    "become",
    "changed_when",
    "failed_when",
    "check_mode",
    "delegate_to",
    "run_once",
    "loop",
    "loop_control",
    "with_items",
    "with_dict",
    "with_list",
    "args",
    "environment",
    "block",
    "rescue",
    "always",
}


def load_yaml(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def task_module_name(task: dict[str, object]) -> str | None:
    for key in task:
        if key not in CONTROL_KEYS:
            return key
    return None


def load_role_yaml(role: str, relpath: str) -> object:
    return load_yaml(ROLE_ROOT / role / relpath)


def ansible_playbook_bin() -> str:
    candidate = REPO_ROOT / ".venv" / "bin" / "ansible-playbook"
    if candidate.exists():
        return str(candidate)
    discovered = shutil.which("ansible-playbook")
    if discovered:
        return discovered
    raise AssertionError("ansible-playbook is required for localhost role probes")


def repo_test_sandbox_root() -> Path:
    try:
        resolved_repo_root = REPO_ROOT.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise RuntimeError("Repository test root must be a real directory, not a symlink") from exc
    if resolved_repo_root != REPO_ROOT:
        raise RuntimeError("Repository test root must be a real directory, not a symlink")

    sandbox_root = REPO_ROOT / ".ansible"
    if sandbox_root.is_symlink():
        raise RuntimeError("Repository .ansible test sandbox must be a real directory, not a symlink")
    sandbox_root.mkdir(parents=True, exist_ok=True)
    if not sandbox_root.is_dir() or sandbox_root.resolve(strict=True) != sandbox_root:
        raise RuntimeError("Repository .ansible test sandbox must be a real directory, not a symlink")
    return sandbox_root


def make_probe_workspace() -> Path:
    return Path(tempfile.mkdtemp(prefix="baseline-probe-", dir=repo_test_sandbox_root()))


def load_filter_module():
    module_path = REPO_ROOT / "filter_plugins" / "aihost_validators.py"
    spec = importlib.util.spec_from_file_location("aihost_validators", module_path)
    if spec is None or spec.loader is None:
        raise AssertionError("Unable to load aihost_validators filter plugin")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_baseline_harness_module():
    module_path = REPO_ROOT / "tests" / "integration" / "baseline_container_harness.py"
    spec = importlib.util.spec_from_file_location("baseline_container_harness", module_path)
    if spec is None or spec.loader is None:
        raise AssertionError("Unable to load baseline container harness")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_base_os_validation_probe(role_vars: dict[str, object]) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(
        prefix="base-os-validation-",
        dir=repo_test_sandbox_root(),
    ) as tmpdir:
        workspace = Path(tmpdir)
        common_vars: dict[str, object] = {
            "base_os_root_dir": str(workspace / "root"),
            "base_os_logrotate_validate_command": "/usr/bin/env true %s",
            "base_os_manage_ubuntu_sources": False,
            "base_os_proxy_enabled": False,
            "base_os_manage_admin_packages": False,
            "base_os_manage_journald_service": False,
            "base_os_manage_locale_generation": False,
            "base_os_manage_timezone": False,
            "base_os_manage_package_policy": False,
            "base_os_manage_unattended_upgrades_service": False,
            "base_os_manage_boot_parameters": False,
            "base_os_update_grub_manage_runtime": False,
        }
        common_vars.update(role_vars)
        playbook = [
            {
                "name": "Base OS platform validation probe",
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "become": False,
                "vars": common_vars,
                "tasks": [
                    {
                        "name": "Include base OS role",
                        "ansible.builtin.include_role": {"name": "base_os"},
                    }
                ],
            }
        ]
        return run_local_role_probe(yaml.safe_dump(playbook, sort_keys=False), workspace=workspace)


def run_base_os_guard_probe(role_vars: dict[str, object]) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(
        prefix="base-os-guard-",
        dir=repo_test_sandbox_root(),
    ) as tmpdir:
        workspace = Path(tmpdir)
        common_vars: dict[str, object] = {
            "baseline_skip_platform_guard": True,
            "baseline_localhost_safe_mode": True,
            "base_os_root_dir": str(workspace / "root"),
            "base_os_mutating_operations_enabled": False,
            "base_os_manage_ubuntu_sources": False,
            "base_os_proxy_enabled": False,
            "base_os_manage_admin_packages": False,
            "base_os_manage_journald_service": False,
            "base_os_manage_locale_generation": False,
            "base_os_manage_timezone": False,
            "base_os_manage_package_policy": False,
            "base_os_manage_unattended_upgrades_service": False,
            "base_os_manage_boot_parameters": False,
            "base_os_update_grub_manage_runtime": False,
        }
        common_vars.update(role_vars)
        playbook = [
            {
                "name": "Base OS guard validation probe",
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "become": False,
                "vars": common_vars,
                "tasks": [
                    {
                        "name": "Include base OS role guard",
                        "ansible.builtin.include_role": {"name": "base_os"},
                        "tags": ["base_os_platform_guard"],
                    }
                ],
            }
        ]
        return run_local_role_probe(
            yaml.safe_dump(playbook, sort_keys=False),
            workspace=workspace,
            extra_args=["--tags", "base_os_platform_guard"],
        )


def run_base_os_path_guard_probe(
    role_vars: dict[str, object],
    *,
    setup: Callable[[Path], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(
        prefix="base-os-path-guard-",
        dir=repo_test_sandbox_root(),
    ) as tmpdir:
        workspace = Path(tmpdir)
        (workspace / "root").mkdir()
        if setup is not None:
            setup(workspace)
        common_vars: dict[str, object] = {
            "baseline_skip_platform_guard": True,
            "baseline_localhost_safe_mode": True,
            "base_os_root_dir": str(workspace / "root"),
            "base_os_mutating_operations_enabled": False,
            "base_os_manage_ubuntu_sources": False,
            "base_os_proxy_enabled": False,
            "base_os_manage_admin_packages": False,
            "base_os_manage_journald_service": False,
            "base_os_manage_locale_generation": False,
            "base_os_manage_timezone": False,
            "base_os_manage_package_policy": False,
            "base_os_manage_unattended_upgrades_service": False,
            "base_os_manage_boot_parameters": False,
            "base_os_update_grub_manage_runtime": False,
        }
        common_vars.update(role_vars)
        playbook = [
            {
                "name": "Base OS managed path validation probe",
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "become": False,
                "vars": common_vars,
                "tasks": [
                    {
                        "name": "Include base OS managed path guard",
                        "ansible.builtin.include_role": {"name": "base_os"},
                        "tags": ["base_os_path_guard"],
                    }
                ],
            }
        ]
        return run_local_role_probe(
            yaml.safe_dump(playbook, sort_keys=False),
            workspace=workspace,
            extra_args=["--tags", "base_os_path_guard"],
        )


def ssh_keygen_bin() -> str:
    discovered = shutil.which("ssh-keygen")
    if discovered:
        return discovered
    raise AssertionError("ssh-keygen is required for SSH proof probes")


def generate_ed25519_public_key(workspace: Path, *, stem: str = "id_ed25519") -> str:
    private_key = workspace / stem
    result = subprocess.run(
        [ssh_keygen_bin(), "-q", "-t", "ed25519", "-N", "", "-f", str(private_key)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AssertionError(result.stdout + result.stderr)
    return private_key.with_suffix(".pub").read_text(encoding="utf-8").strip()


def run_local_role_probe(
    playbook_text: str,
    *,
    workspace: Path | None = None,
    check: bool = False,
    extra_env: dict[str, str] | None = None,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    if workspace is None:
        with tempfile.TemporaryDirectory(prefix="role-probe-", dir=repo_test_sandbox_root()) as tmpdir:
            temp_root = Path(tmpdir)
            return run_local_role_probe(
                playbook_text,
                workspace=temp_root,
                check=check,
                extra_env=extra_env,
                extra_args=extra_args,
            )

    playbook_path = workspace / "probe.yml"
    playbook_path.write_text(playbook_text, encoding="utf-8")
    env = os.environ.copy()
    env["ANSIBLE_CONFIG"] = str(REPO_ROOT / "ansible.cfg")
    env["ANSIBLE_ROLES_PATH"] = str(REPO_ROOT / "roles")
    if extra_env:
        env.update(extra_env)
    command = [
        ansible_playbook_bin(),
        "-i",
        str(REPO_ROOT / "tests" / "fixtures" / "inventory" / "healthy.yml"),
    ]
    if check:
        command.append("--check")
    if extra_args:
        command.extend(extra_args)
    command.append(str(playbook_path))
    return subprocess.run(
        command,
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=600,
    )


class BaselineContractTests(unittest.TestCase):
    maxDiff = None

    def test_probe_workspace_creates_missing_repo_sandbox_parent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="clean-checkout-") as tmpdir:
            clean_checkout = Path(tmpdir) / "repo"
            clean_checkout.mkdir()
            self.assertFalse((clean_checkout / ".ansible").exists())

            with mock.patch(f"{__name__}.REPO_ROOT", clean_checkout):
                workspace = make_probe_workspace()

            self.assertTrue((clean_checkout / ".ansible").is_dir())
            self.assertEqual(clean_checkout / ".ansible", workspace.parent)

    def test_probe_workspace_rejects_symlinked_repo_sandbox_parent(self) -> None:
        with tempfile.TemporaryDirectory(prefix="symlinked-checkout-") as tmpdir:
            clean_checkout = Path(tmpdir) / "repo"
            external_root = Path(tmpdir) / "external"
            clean_checkout.mkdir()
            external_root.mkdir()
            (clean_checkout / ".ansible").symlink_to(external_root, target_is_directory=True)

            with mock.patch(f"{__name__}.REPO_ROOT", clean_checkout):
                with self.assertRaisesRegex(RuntimeError, "must be a real directory, not a symlink"):
                    repo_test_sandbox_root()

    def test_path_validator_rejects_symlinked_allowed_root_components(self) -> None:
        module = load_filter_module()
        with tempfile.TemporaryDirectory(prefix="symlinked-sandbox-") as tmpdir:
            temp_root = Path(tmpdir)
            external_root = temp_root / "external"
            external_root.mkdir()

            repo_with_linked_sandbox = temp_root / "linked-sandbox-repo"
            repo_with_linked_sandbox.mkdir()
            linked_sandbox = repo_with_linked_sandbox / ".ansible"
            linked_sandbox.symlink_to(external_root, target_is_directory=True)
            self.assertFalse(
                module.path_is_strictly_within(
                    str(linked_sandbox / "probe"),
                    str(linked_sandbox),
                )
            )

            real_repo = temp_root / "real-repo"
            real_sandbox = real_repo / ".ansible"
            real_sandbox.mkdir(parents=True)
            linked_repo = temp_root / "linked-repo"
            linked_repo.symlink_to(real_repo, target_is_directory=True)
            self.assertFalse(
                module.path_is_strictly_within(
                    str(linked_repo / ".ansible" / "probe"),
                    str(linked_repo / ".ansible"),
                )
            )
            self.assertTrue(
                module.path_is_strictly_within(
                    str(real_sandbox / "probe"),
                    str(real_sandbox),
                )
            )

    def test_managed_path_validator_rejects_parent_and_target_symlinks(self) -> None:
        module = load_filter_module()
        with tempfile.TemporaryDirectory(prefix="managed-path-symlink-") as tmpdir:
            temp_root = Path(tmpdir)
            sandbox_root = temp_root / "sandbox"
            outside_root = temp_root / "outside"
            sandbox_root.mkdir()
            outside_root.mkdir()

            (sandbox_root / "etc").symlink_to(outside_root, target_is_directory=True)
            self.assertFalse(
                module.path_is_safe_descendant(
                    str(sandbox_root / "etc" / "apt" / "20auto-upgrades"),
                    str(sandbox_root),
                )
            )

            second_root = temp_root / "second-sandbox"
            target_parent = second_root / "etc" / "apt" / "apt.conf.d"
            target_parent.mkdir(parents=True)
            outside_target = outside_root / "proxy.conf"
            outside_target.write_text("sentinel\n", encoding="utf-8")
            target_path = target_parent / "90-aihost-proxy"
            target_path.symlink_to(outside_target)
            self.assertFalse(
                module.path_is_safe_descendant(
                    str(target_path),
                    str(second_root),
                )
            )
            self.assertTrue(
                module.path_is_safe_descendant(
                    str(second_root / "etc" / "default" / "locale"),
                    str(second_root),
                )
            )
            self.assertTrue(
                module.path_is_safe_descendant(
                    "/etc/default/locale",
                    "/",
                )
            )
            self.assertFalse(
                module.path_is_safe_descendant(
                    "/etc/../etc/default/locale",
                    "/",
                )
            )
            self.assertFalse(
                module.path_is_safe_descendant(
                    "/",
                    "/",
                )
            )

    def test_base_os_selects_suites_from_validated_release(self) -> None:
        defaults = load_role_yaml("base_os", "defaults/main.yml")
        tasks = read_text(ROLE_ROOT / "base_os" / "tasks" / "main.yml")

        self.assertEqual(["24.04", "26.04"], defaults.get("base_os_supported_releases"))
        self.assertEqual("{{ supported_platforms }}", defaults.get("base_os_platforms"))
        self.assertIn("base_os_resolved_platform", tasks)
        self.assertIn("ansible_facts.distribution_release", tasks)

    def test_sources_template_uses_resolved_security_suite(self) -> None:
        text = read_text(ROLE_ROOT / "base_os" / "templates" / "aihost-baseline.sources.j2")

        self.assertNotIn("noble-security", text)
        self.assertIn("base_os_security_suite", text)

    def test_base_os_rejects_platform_guard_bypass_for_mutating_run(self) -> None:
        result = run_base_os_validation_probe(
            {
                "baseline_skip_platform_guard": True,
                "baseline_localhost_safe_mode": True,
                "base_os_mutating_operations_enabled": True,
                "ansible_facts": {},
            }
        )

        self.assertNotEqual(0, result.returncode)
        self.assertIn("platform guard bypass requires non-mutating localhost-safe mode", result.stdout + result.stderr)

    def test_base_os_guard_bypass_rejects_unsafe_sandbox_roots(self) -> None:
        unsafe_roots = {
            "empty": "",
            "filesystem root": "/",
            "outside repository test root": "/tmp/aihost-base-os-outside",
            "relative": ".ansible/base-os-relative",
            "parent traversal": str(REPO_ROOT / ".ansible" / "sandbox" / ".." / "escaped"),
        }

        for label, root_dir in unsafe_roots.items():
            with self.subTest(root=label):
                result = run_base_os_guard_probe({"base_os_root_dir": root_dir})

                self.assertNotEqual(0, result.returncode)
                self.assertIn("repository .ansible test root", result.stdout + result.stderr)

    def test_base_os_guard_bypass_accepts_valid_fixture_root(self) -> None:
        result = run_base_os_guard_probe({})

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_base_os_guard_bypass_rejects_each_mutation_switch(self) -> None:
        mutation_switches = (
            "base_os_mutating_operations_enabled",
            "base_os_manage_ubuntu_sources",
            "base_os_proxy_enabled",
            "base_os_manage_admin_packages",
            "base_os_manage_journald_service",
            "base_os_manage_locale_generation",
            "base_os_manage_timezone",
            "base_os_manage_package_policy",
            "base_os_manage_unattended_upgrades_service",
            "base_os_manage_boot_parameters",
            "base_os_update_grub_manage_runtime",
        )

        for variable in mutation_switches:
            with self.subTest(variable=variable):
                result = run_base_os_guard_probe({variable: True})

                self.assertNotEqual(0, result.returncode)
                self.assertIn("all base_os mutation switches disabled", result.stdout + result.stderr)

    def test_base_os_path_guard_rejects_outside_proxy_override(self) -> None:
        result = run_base_os_path_guard_probe(
            {"base_os_proxy_path": "/tmp/aihost-outside-proxy"}
        )

        self.assertNotEqual(0, result.returncode)
        self.assertIn("managed paths must stay canonically beneath", result.stdout + result.stderr)

    def test_base_os_path_guard_rejects_root_parent_symlink_escape(self) -> None:
        def setup(workspace: Path) -> None:
            outside_root = workspace / "outside"
            outside_root.mkdir()
            (workspace / "root" / "etc").symlink_to(outside_root, target_is_directory=True)

        result = run_base_os_path_guard_probe({}, setup=setup)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("managed paths must stay canonically beneath", result.stdout + result.stderr)

    def test_base_os_path_guard_rejects_target_symlink(self) -> None:
        def setup(workspace: Path) -> None:
            proxy_parent = workspace / "root" / "etc" / "apt" / "apt.conf.d"
            proxy_parent.mkdir(parents=True)
            outside_target = workspace / "outside-proxy"
            outside_target.write_text("sentinel\n", encoding="utf-8")
            (proxy_parent / "90-aihost-proxy").symlink_to(outside_target)

        result = run_base_os_path_guard_probe({}, setup=setup)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("managed paths must stay canonically beneath", result.stdout + result.stderr)

    def test_base_os_path_guard_accepts_valid_sandbox_paths(self) -> None:
        result = run_base_os_path_guard_probe({})

        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_base_os_rejects_malicious_newline_codename_in_safe_mode(self) -> None:
        result = run_base_os_validation_probe(
            {
                "baseline_skip_platform_guard": True,
                "baseline_localhost_safe_mode": True,
                "base_os_mutating_operations_enabled": False,
                "ansible_facts": {
                    "distribution": "Ubuntu",
                    "distribution_version": "24.04",
                    "distribution_release": "noble\nmalicious",
                },
            }
        )

        self.assertNotEqual(0, result.returncode)
        self.assertIn("lowercase Ubuntu codename", result.stdout + result.stderr)

    def test_base_os_rejects_incomplete_platform_suite_record(self) -> None:
        result = run_base_os_validation_probe(
            {
                "baseline_skip_platform_guard": False,
                "baseline_localhost_safe_mode": False,
                "base_os_mutating_operations_enabled": False,
                "ansible_facts": {
                    "distribution": "Ubuntu",
                    "distribution_version": "26.04",
                    "distribution_release": "resolute",
                },
                "supported_platforms": {
                    "26.04": {
                        "codename": "resolute",
                        "apt_suites": ["resolute", "resolute-updates", "resolute-security"],
                    }
                },
            }
        )

        self.assertNotEqual(0, result.returncode)
        self.assertIn("exact canonical suite order", result.stdout + result.stderr)

    def test_bootstrap_platform_gate_precedes_apt_mutation(self) -> None:
        text = read_text(PLAYBOOKS["bootstrap"])

        self.assertLess(
            text.index("Validate raw Ubuntu release before mutation"),
            text.index("apt-get update"),
        )
        self.assertIn("ubuntu:24.04:noble", text)
        self.assertIn("ubuntu:26.04:resolute", text)

    def test_production_bootstrap_does_not_bypass_platform_guard(self) -> None:
        text = read_text(PLAYBOOKS["bootstrap"])
        raw_gate = text[: text.index("Install minimal Python serialization prerequisites")]

        self.assertNotIn("baseline_skip_platform_guard", raw_gate)
        self.assertIn("/etc/os-release", raw_gate)

    def test_bootstrap_fact_gate_uses_explicit_ansible_facts_namespace(self) -> None:
        play = load_yaml(PLAYBOOKS["bootstrap"])[0]
        platform_task = next(
            task
            for task in play["pre_tasks"]
            if task["name"] == "Validate supported Ubuntu bootstrap target"
        )
        checks = "\n".join(platform_task["ansible.builtin.assert"]["that"])

        for required in (
            "ansible_facts.distribution",
            "ansible_facts.distribution_version",
            "ansible_facts.distribution_release",
        ):
            self.assertIn(required, checks)
        for prohibited in (
            "ansible_distribution",
            "ansible_distribution_version",
            "ansible_distribution_release",
        ):
            self.assertNotIn(prohibited, checks)

    def test_bootstrap_baseline_and_site_playbooks_compose_expected_roles(self) -> None:
        bootstrap_text = read_text(PLAYBOOKS["bootstrap"])
        baseline_text = read_text(PLAYBOOKS["baseline"])
        site_text = read_text(PLAYBOOKS["site"])

        for playbook_name, text in (
            ("bootstrap", bootstrap_text),
            ("baseline", baseline_text),
            ("site", site_text),
        ):
            self.assertNotIn("scaffold", text, f"{playbook_name} playbook still contains scaffold placeholder text")

        for required in ("base_os", "time_sync", "users", "ssh"):
            self.assertIn(required, bootstrap_text)
        self.assertNotIn("security", bootstrap_text)
        self.assertIn("bootstrap", bootstrap_text)
        self.assertIn("users", bootstrap_text)
        self.assertIn("ssh", bootstrap_text)

        for required in ROLE_NAMES:
            self.assertIn(required, baseline_text)
        self.assertIn("baseline", baseline_text)
        self.assertIn("security", baseline_text)
        self.assertIn("storage_mounts", baseline_text)
        self.assertIn("networking_manage_netplan", baseline_text)

        self.assertIn("import_playbook: baseline.yml", site_text)
        self.assertIn("features.", site_text)
        self.assertIn("capabilities.", site_text)
        self.assertNotIn("tags_identity", site_text)

    def test_users_ssh_and_security_defaults_are_safe_and_explicit(self) -> None:
        users_defaults = load_role_yaml("users", "defaults/main.yml")
        users_tasks = read_text(ROLE_ROOT / "users" / "tasks" / "main.yml")
        ssh_defaults = load_role_yaml("ssh", "defaults/main.yml")
        ssh_tasks = read_text(ROLE_ROOT / "ssh" / "tasks" / "main.yml")
        ssh_template = read_text(ROLE_ROOT / "ssh" / "templates" / "60-aihost-hardening.conf.j2")
        ssh_handlers = read_text(ROLE_ROOT / "ssh" / "handlers" / "main.yml")
        security_defaults = load_role_yaml("security", "defaults/main.yml")
        security_tasks = read_text(ROLE_ROOT / "security" / "tasks" / "main.yml")
        security_handlers = read_text(ROLE_ROOT / "security" / "handlers" / "main.yml")
        sudoers_template = read_text(ROLE_ROOT / "security" / "templates" / "90-aihost-operators.sudoers.j2")
        auditd_template = read_text(ROLE_ROOT / "security" / "templates" / "60-aihost-baseline.rules.j2")
        controls_doc = read_text(REPO_ROOT / "docs" / "security-controls.md")

        self.assertEqual([], users_defaults.get("operator_users"))
        self.assertEqual("lock", users_defaults.get("users_disabled_operator_state"))
        self.assertEqual(False, users_defaults.get("users_local_ai_manage_device_groups"))
        self.assertEqual(
            "{{ host_runtime_account.name }}",
            users_defaults.get("users_local_ai_service_account", {}).get("name"),
        )
        self.assertEqual("/usr/sbin/nologin", users_defaults.get("users_local_ai_service_account", {}).get("shell"))
        self.assertIn("ssh_authorized_keys", users_tasks)
        self.assertIn("exclusive: true", users_tasks)
        self.assertIn("append: false", users_tasks)
        self.assertIn(
            'groups: "{{ (users_local_ai_effective_groups | default([])) | join(\',\') }}"',
            users_tasks,
        )
        self.assertIn(
            'groups: "{{ ((item.groups | default([])) + (item.preserved_groups | default([]))) | unique | join(\',\') }}"',
            users_tasks,
        )
        self.assertIn("preserved_groups", users_tasks)
        self.assertIn("sudo_passwordless_all", users_tasks)
        self.assertIn("sudo_commands", users_tasks)
        self.assertNotIn("password:", users_tasks)

        self.assertEqual(False, ssh_defaults.get("ssh_disable_password_auth"))
        self.assertIn("/00-aihost-hardening.conf", str(ssh_defaults.get("ssh_dropin_path")))
        self.assertEqual("no", ssh_defaults.get("ssh_permit_root_login"))
        self.assertEqual(False, ssh_defaults.get("ssh_kbd_interactive_authentication"))
        self.assertEqual(False, ssh_defaults.get("ssh_x11_forwarding"))
        self.assertIn("operator_users", ssh_tasks)
        self.assertIn("authorized_keys", ssh_tasks)
        self.assertIn("slurp", ssh_tasks)
        self.assertIn("ssh-keygen", ssh_tasks)
        self.assertIn("sshd -t", str(ssh_defaults.get("ssh_validate_command")))
        self.assertIn("sshd -T", str(ssh_defaults.get("ssh_effective_config_command")))
        self.assertNotIn("Include=", str(ssh_defaults.get("ssh_validate_command")))
        self.assertNotIn('validate: "{{ ssh_validate_command }}"', ssh_tasks)
        self.assertIn("Validate installed SSH daemon syntax after rendering hardening", ssh_tasks)
        self.assertIn("Validate installed SSH daemon effective configuration after rendering hardening", ssh_tasks)
        self.assertIn("PasswordAuthentication", ssh_template)
        self.assertIn("PermitEmptyPasswords no", ssh_template)
        self.assertIn("ChallengeResponseAuthentication no", ssh_template)
        self.assertIn("state: reloaded", ssh_handlers)
        self.assertNotIn("state: restarted", ssh_handlers)

        self.assertEqual(False, security_defaults.get("security_firewall_enabled"))
        self.assertEqual([], security_defaults.get("security_management_cidrs"))
        self.assertEqual(False, security_defaults.get("security_inference_api_firewall_enabled"))
        self.assertEqual([], security_defaults.get("security_inference_api_ports"))
        self.assertIn("security_ufw_state_path", security_defaults)
        self.assertIn("community.general.ufw", security_tasks)
        self.assertIn("Delete obsolete managed UFW rules", security_tasks)
        self.assertIn("security_ufw_state_previous", security_tasks)
        self.assertIn("visudo -cf %s", str(security_defaults.get("security_sudoers_validate_command")))
        self.assertIn("operator_users", sudoers_template)
        self.assertIn("NOPASSWD:ALL", sudoers_template)
        self.assertIn("/etc/ssh/sshd_config.d", auditd_template)
        self.assertIn("auditd", security_handlers)
        self.assertNotIn("CIS", controls_doc)
        for token in (
            "render",
            "video",
            "DeviceAllow",
            "mlock",
            "OpenAI API",
            "audit overhead",
            "SSH forwarding",
            "unattended upgrades",
        ):
            self.assertIn(token, controls_doc)

    def test_networking_base_os_and_security_validation_contracts_fail_before_mutation(self) -> None:
        networking_defaults = load_role_yaml("networking", "defaults/main.yml")
        networking_tasks = read_text(ROLE_ROOT / "networking" / "tasks" / "main.yml")
        networking_handlers = read_text(ROLE_ROOT / "networking" / "handlers" / "main.yml")
        base_os_defaults = load_role_yaml("base_os", "defaults/main.yml")
        base_os_tasks = read_text(ROLE_ROOT / "base_os" / "tasks" / "main.yml")
        base_os_handlers = read_text(ROLE_ROOT / "base_os" / "handlers" / "main.yml")
        base_os_logrotate_template = read_text(ROLE_ROOT / "base_os" / "templates" / "aihost-logrotate.j2")
        security_tasks = read_text(ROLE_ROOT / "security" / "tasks" / "main.yml")
        security_handlers = read_text(ROLE_ROOT / "security" / "handlers" / "main.yml")
        time_sync_tasks = read_text(ROLE_ROOT / "time_sync" / "tasks" / "main.yml")

        self.assertEqual("networkd", networking_defaults.get("networking_renderer"))
        self.assertIn("networking_staging_root", networking_tasks)
        self.assertIn("--root-dir", networking_tasks)
        self.assertIn("check_mode: false", networking_tasks)
        self.assertIn("always:", networking_tasks)
        self.assertIn("Remove staged netplan configuration workspace", networking_tasks)
        self.assertLess(networking_tasks.index("networking_staging_root"), networking_tasks.index("networking_netplan_file"))
        self.assertLess(networking_tasks.index("Validate staged netplan configuration"), networking_tasks.index("Install validated netplan configuration"))
        self.assertNotIn("notify:", networking_tasks.split("Validate staged netplan configuration", 1)[0])
        self.assertIn("networking_apply | bool", networking_handlers)

        self.assertEqual(False, base_os_defaults.get("base_os_manage_boot_parameters"))
        self.assertEqual([], base_os_defaults.get("base_os_boot_parameters"))
        self.assertIn("base_os_grub_dropin_path", base_os_tasks)
        self.assertIn("update-grub", base_os_handlers)
        self.assertIn("logrotate --debug", str(base_os_defaults.get("base_os_logrotate_validate_command")))
        self.assertEqual(["/var/log/local-ai/*.log"], base_os_defaults.get("base_os_logrotate_paths"))
        self.assertNotIn("/var/log/*.log", base_os_logrotate_template)
        self.assertNotIn("sysctl --system", base_os_handlers)
        self.assertIn("base_os_update_grub_command", base_os_handlers)
        self.assertIn("base_os_package_holds_state_path", base_os_defaults)
        self.assertIn("base_os_package_preferences_path", base_os_defaults)
        self.assertIn("selection: install", base_os_tasks)
        self.assertIn("Remove managed apt pin preferences when no pins remain", base_os_tasks)
        self.assertIn("base_os_package_holds_previous", base_os_tasks)

        self.assertLess(
            security_tasks.index("Allow SSH only from configured management CIDRs"),
            security_tasks.index("Allow inference API only from configured CIDRs"),
        )
        self.assertLess(
            security_tasks.index("Allow inference API only from configured CIDRs"),
            security_tasks.index("Set UFW default deny incoming policy"),
        )
        self.assertLess(
            security_tasks.index("Set UFW default allow outgoing policy"),
            security_tasks.index("Enable managed UFW policy"),
        )
        self.assertIn("security_management_cidrs_invalid", security_tasks)
        self.assertIn("security_inference_api_ports_invalid", security_tasks)
        self.assertNotIn("sysctl --system", security_handlers)
        self.assertIn("aihost_invalid_logrotate_paths", read_text(REPO_ROOT / "filter_plugins" / "aihost_validators.py"))
        self.assertNotIn("not ansible_check_mode", time_sync_tasks)

    def test_baseline_roles_avoid_shell_and_keep_command_usage_narrow(self) -> None:
        for role in ROLE_NAMES:
            tasks = load_role_yaml(role, "tasks/main.yml")
            handlers = load_role_yaml(role, "handlers/main.yml")
            for section_name, items in (("tasks", tasks), ("handlers", handlers)):
                self.assertIsInstance(items, list, f"{role} {section_name} must be a YAML list")
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    module_name = task_module_name(item)
                    self.assertNotEqual("ansible.builtin.shell", module_name, f"{role} must not use shell")
                    self.assertNotIn("ignore_errors", item, f"{role} must not use ignore_errors")
                    if module_name == "ansible.builtin.command":
                        self.assertIn(
                            "changed_when",
                            item,
                            f"{role} command tasks must declare changed_when",
                        )
                        self.assertEqual(
                            False,
                            item["changed_when"],
                            f"{role} command tasks must be probes or validators only",
                        )
                        self.assertRegex(
                            str(item.get("name", "")),
                            r"(Validate|Check|Inspect|Probe|Generate|Apply)",
                            f"{role} command task names must explain their reason",
                        )

    def test_local_check_fixture_is_repo_local_and_honest(self) -> None:
        makefile = read_text(REPO_ROOT / "Makefile")
        scenario_path = REPO_ROOT / "tests" / "integration" / "baseline_os.yml"
        idempotency_path = REPO_ROOT / "tests" / "integration" / "baseline_idempotency.yml"
        scenario_text = read_text(scenario_path)
        self.assertTrue(scenario_path.exists(), "Expected tests/integration/baseline_os.yml to exist")
        self.assertTrue(idempotency_path.exists(), "Expected tests/integration/baseline_idempotency.yml to exist")
        self.assertIn("tests/integration/baseline_os.yml", makefile)
        self.assertIn("localhost-safe", makefile)
        self.assertIn("idempotency:", makefile)
        self.assertIn("baseline_container_harness.py", makefile)
        self.assertIn("--mode idempotency", makefile)
        self.assertIn("Ubuntu 24.04", scenario_text)
        self.assertIn("check_mode: true", scenario_text)
        for required in ("base_os", "time_sync", "storage", "networking"):
            self.assertIn(required, scenario_text)
        self.assertIn("does not assert host convergence", makefile)
        self.assertIn("quality: lint test syntax check idempotency tuning-idempotency", makefile)

    def test_staged_netplan_validation_fails_before_destination_mutation_even_in_check_mode(self) -> None:
        workspace = make_probe_workspace()
        try:
            destination_path = workspace / "root" / "etc" / "netplan" / "60-aihost.yaml"
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            destination_path.write_text("sentinel: keep\n", encoding="utf-8")
            playbook_text = textwrap.dedent(
                """
                ---
                - name: Networking staged validation negative probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    networking_root_dir: "{{ playbook_dir }}/root"
                    networking_staging_root: "{{ playbook_dir }}/staging"
                    networking_manage_runtime: true
                    networking_manage_netplan: true
                    networking_apply: false
                    networking_renderer: networkd
                    networking_netplan_binary: "{{ playbook_dir }}/bin/netplan"
                    networking_ethernets:
                      eno1:
                        dhcp4: true
                        gateway4: 300.0.0.1
                  pre_tasks:
                    - name: Create staged netplan probe directories
                      ansible.builtin.file:
                        path: "{{ item }}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{ playbook_dir }}/bin"
                        - "{{ playbook_dir }}/root/etc/netplan"
                        - "{{ playbook_dir }}/staging"
                      check_mode: false
                    - name: Install fake netplan validator
                      ansible.builtin.copy:
                        dest: "{{ playbook_dir }}/bin/netplan"
                        mode: "0755"
                        content: |
                          #!/bin/sh
                          root_dir=""
                          prev=""
                          for arg in "$@"; do
                            if [ "$prev" = "--root-dir" ]; then
                              root_dir="$arg"
                            fi
                            prev="$arg"
                          done
                          probe_file="$root_dir/etc/netplan/60-aihost.yaml"
                          if grep -q "gateway4: 300.0.0.1" "$probe_file"; then
                            echo "semantic netplan failure" >&2
                            exit 12
                          fi
                          exit 0
                      check_mode: false
                  tasks:
                    - name: Include networking role
                      ansible.builtin.include_role:
                        name: networking
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace, check=True)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("semantic netplan failure", result.stdout + result.stderr)
            self.assertEqual("sentinel: keep\n", destination_path.read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_invalid_firewall_cidr_fails_with_specific_message_before_ufw(self) -> None:
        playbook_text = textwrap.dedent(
            """
            ---
            - name: Security invalid CIDR probe
              hosts: localhost
              connection: local
              gather_facts: false
              become: false
              vars:
                security_root_dir: "{{ playbook_dir }}/root"
                security_manage_runtime: false
                security_firewall_enabled: true
                security_management_cidrs:
                  - 10.0.0.999/24
                security_auditd_enabled: false
                security_sudoers_validate_command: "/usr/bin/env true %s"
              pre_tasks:
                - name: Create security probe directories
                  ansible.builtin.file:
                    path: "{{ item }}"
                    state: directory
                    mode: "0755"
                  loop:
                    - "{{ playbook_dir }}/root/etc"
                    - "{{ playbook_dir }}/root/etc/sudoers.d"
                    - "{{ playbook_dir }}/root/etc/audit/rules.d"
              tasks:
                - name: Include security role
                  ansible.builtin.include_role:
                    name: security
            """
        )

        result = run_local_role_probe(playbook_text)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("security_management_cidrs must contain valid CIDR networks", result.stdout + result.stderr)

    def test_invalid_firewall_port_fails_with_specific_message_before_ufw(self) -> None:
        playbook_text = textwrap.dedent(
            """
            ---
            - name: Security invalid port probe
              hosts: localhost
              connection: local
              gather_facts: false
              become: false
              vars:
                security_root_dir: "{{ playbook_dir }}/root"
                security_manage_runtime: false
                security_firewall_enabled: true
                security_management_cidrs:
                  - 10.0.0.0/24
                security_inference_api_firewall_enabled: true
                security_inference_api_cidrs:
                  - 10.1.0.0/24
                security_inference_api_ports:
                  - "22"
                security_auditd_enabled: false
                security_sudoers_validate_command: "/usr/bin/env true %s"
              pre_tasks:
                - name: Create security probe directories
                  ansible.builtin.file:
                    path: "{{ item }}"
                    state: directory
                    mode: "0755"
                  loop:
                    - "{{ playbook_dir }}/root/etc"
                    - "{{ playbook_dir }}/root/etc/sudoers.d"
                    - "{{ playbook_dir }}/root/etc/audit/rules.d"
              tasks:
                - name: Include security role
                  ansible.builtin.include_role:
                    name: security
            """
        )

        result = run_local_role_probe(playbook_text)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("security_inference_api_ports must be YAML integers between 1 and 65535", result.stdout + result.stderr)

    def test_port_and_logrotate_filters_reject_invalid_values(self) -> None:
        validators = load_filter_module()
        self.assertEqual(
            ["True", "1.5", "22", "0", "65536"],
            validators.invalid_ports([True, 1.5, "22", 0, 65536, 22]),
        )
        self.assertEqual(
            ["/var/log/local-ai/../auth.log", "relative.log", "/var/log/*.log"],
            validators.invalid_logrotate_paths(
                [
                    "/var/log/local-ai/app.log",
                    "/var/log/local-ai/*.log",
                    "/var/log/local-ai/../auth.log",
                    "relative.log",
                    "/var/log/*.log",
                ]
            ),
        )

    def test_invalid_logrotate_escape_path_fails_with_specific_message(self) -> None:
        playbook_text = textwrap.dedent(
            """
            ---
            - name: Base OS invalid logrotate path probe
              hosts: localhost
              connection: local
              gather_facts: true
              become: false
              vars:
                baseline_localhost_safe_mode: true
                baseline_skip_platform_guard: true
                base_os_root_dir: "{{ playbook_dir }}/root"
                base_os_mutating_operations_enabled: false
                base_os_logrotate_validate_command: "/usr/bin/env true %s"
                base_os_logrotate_paths:
                  - /var/log/local-ai/../auth.log
              pre_tasks:
                - name: Create base OS probe directories
                  ansible.builtin.file:
                    path: "{{ item }}"
                    state: directory
                    mode: "0755"
                  loop:
                    - "{{ playbook_dir }}/root/etc"
                    - "{{ playbook_dir }}/root/etc/apt"
                    - "{{ playbook_dir }}/root/etc/apt/apt.conf.d"
                    - "{{ playbook_dir }}/root/etc/apt/preferences.d"
                    - "{{ playbook_dir }}/root/etc/apt/sources.list.d"
                    - "{{ playbook_dir }}/root/etc/default"
                    - "{{ playbook_dir }}/root/etc/logrotate.d"
                    - "{{ playbook_dir }}/root/etc/systemd"
                    - "{{ playbook_dir }}/root/etc/systemd/journald.conf.d"
              tasks:
                - name: Include base OS role
                  ansible.builtin.include_role:
                    name: base_os
            """
        )

        result = run_local_role_probe(playbook_text)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("base_os_logrotate_paths must stay within /var/log/local-ai", result.stdout + result.stderr)

    def test_boot_parameter_probe_writes_validated_dropin_only_when_enabled(self) -> None:
        workspace = make_probe_workspace()
        try:
            playbook_text = textwrap.dedent(
                """
                ---
                - name: Base OS boot parameter probe
                  hosts: localhost
                  connection: local
                  gather_facts: true
                  become: false
                  vars:
                    baseline_localhost_safe_mode: true
                    baseline_skip_platform_guard: false
                    base_os_root_dir: "{{ playbook_dir }}/root"
                    base_os_mutating_operations_enabled: false
                    base_os_manage_boot_parameters: true
                    base_os_boot_parameters:
                      - intel_iommu=on
                      - iommu=pt
                    base_os_logrotate_validate_command: "/usr/bin/env true %s"
                    base_os_grub_shell_validate_command: "/usr/bin/env true %s"
                  pre_tasks:
                    - name: Create base OS probe directories
                      ansible.builtin.file:
                        path: "{{ item }}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{ playbook_dir }}/root/etc"
                        - "{{ playbook_dir }}/root/etc/apt"
                        - "{{ playbook_dir }}/root/etc/apt/apt.conf.d"
                        - "{{ playbook_dir }}/root/etc/apt/preferences.d"
                        - "{{ playbook_dir }}/root/etc/apt/sources.list.d"
                        - "{{ playbook_dir }}/root/etc/default"
                        - "{{ playbook_dir }}/root/etc/default/grub.d"
                        - "{{ playbook_dir }}/root/etc/logrotate.d"
                        - "{{ playbook_dir }}/root/etc/systemd"
                        - "{{ playbook_dir }}/root/etc/systemd/journald.conf.d"
                  tasks:
                    - name: Include base OS role
                      ansible.builtin.include_role:
                        name: base_os
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            dropin_path = workspace / "root" / "etc" / "default" / "grub.d" / "90-aihost.cfg"
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
            self.assertTrue(dropin_path.exists(), "Expected boot-parameter drop-in to be rendered when enabled")
            dropin_text = dropin_path.read_text(encoding="utf-8")
            self.assertIn("intel_iommu=on", dropin_text)
            self.assertIn("iommu=pt", dropin_text)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_boot_parameter_disable_removes_dropin_and_invokes_update_grub(self) -> None:
        workspace = make_probe_workspace()
        try:
            dropin_path = workspace / "root" / "etc" / "default" / "grub.d" / "90-aihost.cfg"
            grub_marker = workspace / "update-grub.called"
            dropin_path.parent.mkdir(parents=True, exist_ok=True)
            dropin_path.write_text("legacy dropin\n", encoding="utf-8")
            playbook_text = textwrap.dedent(
                """
                ---
                - name: Base OS boot parameter removal probe
                  hosts: localhost
                  connection: local
                  gather_facts: true
                  become: false
                  vars:
                    baseline_localhost_safe_mode: true
                    baseline_skip_platform_guard: false
                    base_os_root_dir: "{{ playbook_dir }}/root"
                    base_os_mutating_operations_enabled: false
                    base_os_manage_boot_parameters: false
                    base_os_logrotate_validate_command: "/usr/bin/env true %s"
                    base_os_update_grub_manage_runtime: true
                    base_os_update_grub_command:
                      - /usr/bin/touch
                      - "{{ playbook_dir }}/update-grub.called"
                  pre_tasks:
                    - name: Create base OS probe directories
                      ansible.builtin.file:
                        path: "{{ item }}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{ playbook_dir }}/root/etc"
                        - "{{ playbook_dir }}/root/etc/apt"
                        - "{{ playbook_dir }}/root/etc/apt/apt.conf.d"
                        - "{{ playbook_dir }}/root/etc/apt/preferences.d"
                        - "{{ playbook_dir }}/root/etc/apt/sources.list.d"
                        - "{{ playbook_dir }}/root/etc/default"
                        - "{{ playbook_dir }}/root/etc/default/grub.d"
                        - "{{ playbook_dir }}/root/etc/logrotate.d"
                        - "{{ playbook_dir }}/root/etc/systemd"
                        - "{{ playbook_dir }}/root/etc/systemd/journald.conf.d"
                  tasks:
                    - name: Include base OS role
                      ansible.builtin.include_role:
                        name: base_os
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
            self.assertFalse(dropin_path.exists(), "Expected disabled boot-parameter path to remove prior drop-in")
            self.assertTrue(grub_marker.exists(), "Expected disabled transition to invoke update-grub handler")
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_bootstrap_probe_succeeds_locally_with_password_auth_enabled(self) -> None:
        playbook_text = textwrap.dedent(
            """
            ---
            - name: Bootstrap localhost-safe access probe
              hosts: localhost
              connection: local
              gather_facts: true
              become: false
              vars:
                baseline_localhost_safe_mode: true
                baseline_skip_platform_guard: true
                base_os_root_dir: "{{ playbook_dir }}/root"
                base_os_mutating_operations_enabled: false
                base_os_logrotate_validate_command: "/usr/bin/env true %s"
                time_sync_root_dir: "{{ playbook_dir }}/root"
                time_sync_manage_runtime: false
                users_root_dir: "{{ playbook_dir }}/root"
                users_manage_runtime: false
                ssh_root_dir: "{{ playbook_dir }}/root"
                ssh_manage_runtime: false
                ssh_validate_command: "/usr/bin/env true %s"
                operator_users:
                  - name: ops
                    enabled: true
                    ssh_authorized_keys:
                      - ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAbootstrap bootstrap@example
                    sudo: false
                security_root_dir: "{{ playbook_dir }}/root"
                security_manage_runtime: false
                security_firewall_enabled: false
                security_auditd_enabled: false
                security_sudoers_validate_command: "/usr/bin/env true %s"
              pre_tasks:
                - name: Create localhost-safe probe root
                  ansible.builtin.file:
                    path: "{{ item }}"
                    state: directory
                    mode: "0755"
                  loop:
                    - "{{ playbook_dir }}/root"
                    - "{{ playbook_dir }}/root/etc"
                    - "{{ playbook_dir }}/root/etc/apt"
                    - "{{ playbook_dir }}/root/etc/apt/apt.conf.d"
                    - "{{ playbook_dir }}/root/etc/apt/preferences.d"
                    - "{{ playbook_dir }}/root/etc/apt/sources.list.d"
                    - "{{ playbook_dir }}/root/etc/default"
                    - "{{ playbook_dir }}/root/etc/systemd"
                    - "{{ playbook_dir }}/root/etc/systemd/journald.conf.d"
                    - "{{ playbook_dir }}/root/etc/systemd/timesyncd.conf.d"
                    - "{{ playbook_dir }}/root/etc/chrony"
                    - "{{ playbook_dir }}/root/etc/chrony/sources.d"
                    - "{{ playbook_dir }}/root/etc/ssh"
                    - "{{ playbook_dir }}/root/etc/ssh/sshd_config.d"
                    - "{{ playbook_dir }}/root/etc/sudoers.d"
              tasks:
                - name: Include base OS role
                  ansible.builtin.include_role:
                    name: base_os
                - name: Include time sync role
                  ansible.builtin.include_role:
                    name: time_sync
                - name: Include users role
                  ansible.builtin.include_role:
                    name: users
                - name: Include SSH role
                  ansible.builtin.include_role:
                    name: ssh
                - name: Include security role
                  ansible.builtin.include_role:
                    name: security
            """
        )

        result = run_local_role_probe(playbook_text)
        self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)

    def test_disabling_password_auth_without_managed_key_fails_with_lockout_message(self) -> None:
        workspace = make_probe_workspace()
        try:
            public_key = generate_ed25519_public_key(workspace)
            playbook_text = textwrap.dedent(
                f"""
                ---
                - name: SSH lockout guard negative probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    ssh_root_dir: "{{{{ playbook_dir }}}}/root"
                    ssh_manage_runtime: false
                    ssh_disable_password_auth: true
                    ssh_validate_command: "/usr/bin/env true %s"
                    operator_users:
                      - name: ops
                        enabled: true
                        ssh_authorized_keys:
                          - "{public_key}"
                        sudo: false
                  pre_tasks:
                    - name: Create empty localhost-safe SSH directories
                      ansible.builtin.file:
                        path: "{{{{ playbook_dir }}}}/root/etc/ssh/sshd_config.d"
                        state: directory
                        mode: "0755"
                  tasks:
                    - name: Include SSH role
                      ansible.builtin.include_role:
                        name: ssh
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("ssh_disable_password_auth=true requires at least one managed operator", result.stdout + result.stderr)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_invalid_managed_ssh_key_fails_even_if_file_contains_same_malformed_line(self) -> None:
        workspace = make_probe_workspace()
        try:
            malformed_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAbroken broken@example"
            playbook_text = textwrap.dedent(
                f"""
                ---
                - name: SSH malformed key proof probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    ssh_root_dir: "{{{{ playbook_dir }}}}/root"
                    ssh_manage_runtime: false
                    ssh_disable_password_auth: true
                    ssh_validate_command: "/usr/bin/env true %s"
                    ssh_effective_config_command: "/usr/bin/env printf 'passwordauthentication no\\npermitrootlogin no\\nkbdinteractiveauthentication no\\nallowtcpforwarding yes\\nallowagentforwarding no\\nx11forwarding no\\n'"
                    operator_users:
                      - name: ops
                        enabled: true
                        home: "{{{{ playbook_dir }}}}/root/home/ops"
                        ssh_authorized_keys:
                          - "{malformed_key}"
                        sudo: false
                  pre_tasks:
                    - name: Create localhost-safe SSH tree
                      ansible.builtin.file:
                        path: "{{{{ item }}}}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{{{ playbook_dir }}}}/root/etc/ssh"
                        - "{{{{ playbook_dir }}}}/root/etc/ssh/sshd_config.d"
                        - "{{{{ playbook_dir }}}}/root/home/ops/.ssh"
                    - name: Write SSH main config
                      ansible.builtin.copy:
                        dest: "{{{{ playbook_dir }}}}/root/etc/ssh/sshd_config"
                        mode: "0644"
                        content: |
                          Include {{{{ playbook_dir }}}}/root/etc/ssh/sshd_config.d/*.conf
                    - name: Write malformed authorized_keys proof
                      ansible.builtin.copy:
                        dest: "{{{{ playbook_dir }}}}/root/home/ops/.ssh/authorized_keys"
                        mode: "0600"
                        content: |
                          {malformed_key}
                  tasks:
                    - name: Include SSH role
                      ansible.builtin.include_role:
                        name: ssh
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("managed SSH proof keys must parse with ssh-keygen", result.stdout + result.stderr)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_disabling_password_auth_with_generated_ed25519_key_proof_succeeds_without_touching_etc(self) -> None:
        workspace = make_probe_workspace()
        try:
            public_key = generate_ed25519_public_key(workspace)
            playbook_text = textwrap.dedent(
                f"""
                ---
                - name: SSH lockout guard positive probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    ssh_root_dir: "{{{{ playbook_dir }}}}/root"
                    ssh_manage_runtime: false
                    ssh_disable_password_auth: true
                    ssh_validate_command: "/usr/bin/env true %s"
                    ssh_effective_config_command: "/usr/bin/env printf 'passwordauthentication no\\npermitrootlogin no\\nkbdinteractiveauthentication no\\nallowtcpforwarding yes\\nallowagentforwarding no\\nx11forwarding no\\n'"
                    operator_users:
                      - name: ops
                        enabled: true
                        home: "{{{{ playbook_dir }}}}/root/home/ops"
                        ssh_authorized_keys:
                          - "{public_key}"
                        sudo: false
                  pre_tasks:
                    - name: Create localhost-safe SSH tree
                      ansible.builtin.file:
                        path: "{{{{ item }}}}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{{{ playbook_dir }}}}/root/etc/ssh"
                        - "{{{{ playbook_dir }}}}/root/etc/ssh/sshd_config.d"
                        - "{{{{ playbook_dir }}}}/root/home/ops/.ssh"
                    - name: Write SSH main config
                      ansible.builtin.copy:
                        dest: "{{{{ playbook_dir }}}}/root/etc/ssh/sshd_config"
                        mode: "0644"
                        content: |
                          Include {{{{ playbook_dir }}}}/root/etc/ssh/sshd_config.d/*.conf
                    - name: Write managed authorized_keys proof
                      ansible.builtin.copy:
                        dest: "{{{{ playbook_dir }}}}/root/home/ops/.ssh/authorized_keys"
                        mode: "0600"
                        content: |
                          {public_key}
                  tasks:
                    - name: Include SSH role
                      ansible.builtin.include_role:
                        name: ssh
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_runtime_ssh_render_succeeds_with_real_sshd_and_main_config_include(self) -> None:
        workspace = make_probe_workspace()
        try:
            public_key = generate_ed25519_public_key(workspace)
            host_key = workspace / "root" / "etc" / "ssh" / "ssh_host_ed25519_key"
            host_key.parent.mkdir(parents=True, exist_ok=True)
            keygen_result = subprocess.run(
                [ssh_keygen_bin(), "-q", "-t", "ed25519", "-N", "", "-f", str(host_key)],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, keygen_result.returncode, msg=keygen_result.stdout + keygen_result.stderr)
            playbook_text = textwrap.dedent(
                f"""
                ---
                - name: SSH runtime render probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    ssh_root_dir: "{{{{ playbook_dir }}}}/root"
                    ssh_manage_runtime: false
                    ssh_disable_password_auth: true
                    ssh_operator_users:
                      - name: ops
                        enabled: true
                        home: "{{{{ playbook_dir }}}}/root/home/ops"
                        ssh_authorized_keys:
                          - "{public_key}"
                        sudo: false
                  pre_tasks:
                    - name: Create localhost-safe SSH tree
                      ansible.builtin.file:
                        path: "{{{{ item }}}}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{{{ playbook_dir }}}}/root/etc/ssh"
                        - "{{{{ playbook_dir }}}}/root/etc/ssh/sshd_config.d"
                        - "{{{{ playbook_dir }}}}/root/home/ops/.ssh"
                    - name: Write SSH main config
                      ansible.builtin.copy:
                        dest: "{{{{ playbook_dir }}}}/root/etc/ssh/sshd_config"
                        mode: "0644"
                        content: |
                          HostKey {{{{ playbook_dir }}}}/root/etc/ssh/ssh_host_ed25519_key
                          Include {{{{ playbook_dir }}}}/root/etc/ssh/sshd_config.d/*.conf
                          UsePAM yes
                    - name: Write managed authorized_keys proof
                      ansible.builtin.copy:
                        dest: "{{{{ playbook_dir }}}}/root/home/ops/.ssh/authorized_keys"
                        mode: "0600"
                        content: |
                          {public_key}
                  tasks:
                    - name: Include SSH role
                      ansible.builtin.include_role:
                        name: ssh
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
            self.assertTrue(
                (workspace / "root" / "etc" / "ssh" / "sshd_config.d" / "00-aihost-hardening.conf").exists(),
                "Expected runtime probe to render the managed SSH drop-in",
            )
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_conflicting_effective_ssh_config_fails_before_reload(self) -> None:
        workspace = make_probe_workspace()
        try:
            public_key = generate_ed25519_public_key(workspace)
            host_key = workspace / "root" / "etc" / "ssh" / "ssh_host_ed25519_key"
            host_key.parent.mkdir(parents=True, exist_ok=True)
            keygen_result = subprocess.run(
                [ssh_keygen_bin(), "-q", "-t", "ed25519", "-N", "", "-f", str(host_key)],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, keygen_result.returncode, msg=keygen_result.stdout + keygen_result.stderr)
            ssh_main_config = workspace / "root" / "etc" / "ssh" / "sshd_config"
            ssh_dropin_dir = workspace / "root" / "etc" / "ssh" / "sshd_config.d"
            ssh_dropin_dir.mkdir(parents=True, exist_ok=True)
            ssh_main_config.write_text(
                textwrap.dedent(
                    f"""\
                    HostKey {host_key}
                    PasswordAuthentication yes
                    PermitRootLogin yes
                    KbdInteractiveAuthentication yes
                    Include {ssh_dropin_dir}/*.conf
                    UsePAM yes
                    """
                ),
                encoding="utf-8",
            )
            (ssh_dropin_dir / "00-aihost-hardening.conf").write_text(
                textwrap.dedent(
                    """\
                    PubkeyAuthentication yes
                    PasswordAuthentication no
                    PermitRootLogin no
                    KbdInteractiveAuthentication no
                    AllowTcpForwarding yes
                    AllowAgentForwarding no
                    X11Forwarding no
                    """
                ),
                encoding="utf-8",
            )
            effective_config_result = subprocess.run(
                ["/usr/sbin/sshd", "-T", "-f", str(ssh_main_config)],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                0,
                effective_config_result.returncode,
                msg=effective_config_result.stdout + effective_config_result.stderr,
            )
            self.assertIn("passwordauthentication yes", effective_config_result.stdout.lower())
            self.assertIn("permitrootlogin yes", effective_config_result.stdout.lower())
            self.assertIn("kbdinteractiveauthentication yes", effective_config_result.stdout.lower())
            playbook_text = textwrap.dedent(
                f"""
                ---
                - name: SSH effective config conflict probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    ssh_root_dir: "{{{{ playbook_dir }}}}/root"
                    ssh_manage_runtime: false
                    ssh_disable_password_auth: true
                    operator_users:
                      - name: ops
                        enabled: true
                        home: "{{{{ playbook_dir }}}}/root/home/ops"
                        ssh_authorized_keys:
                          - "{public_key}"
                        sudo: false
                  pre_tasks:
                    - name: Create localhost-safe SSH tree
                      ansible.builtin.file:
                        path: "{{{{ item }}}}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{{{ playbook_dir }}}}/root/etc/ssh"
                        - "{{{{ playbook_dir }}}}/root/etc/ssh/sshd_config.d"
                        - "{{{{ playbook_dir }}}}/root/home/ops/.ssh"
                    - name: Write conflicting SSH main config
                      ansible.builtin.copy:
                        dest: "{{{{ playbook_dir }}}}/root/etc/ssh/sshd_config"
                        mode: "0644"
                        content: |
                          HostKey {{{{ playbook_dir }}}}/root/etc/ssh/ssh_host_ed25519_key
                          PasswordAuthentication yes
                          PermitRootLogin yes
                          KbdInteractiveAuthentication yes
                          Include {{{{ playbook_dir }}}}/root/etc/ssh/sshd_config.d/*.conf
                          UsePAM yes
                    - name: Write managed authorized_keys proof
                      ansible.builtin.copy:
                        dest: "{{{{ playbook_dir }}}}/root/home/ops/.ssh/authorized_keys"
                        mode: "0600"
                        content: |
                          {public_key}
                  tasks:
                    - name: Include SSH role
                      ansible.builtin.include_role:
                        name: ssh
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("Effective SSH daemon configuration does not match managed hardening intent", result.stdout + result.stderr)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_check_mode_ssh_candidate_validation_uses_workspace_not_installed_dropin(self) -> None:
        workspace = make_probe_workspace()
        try:
            subprocess.run(
                [
                    ssh_keygen_bin(),
                    "-q",
                    "-t",
                    "ed25519",
                    "-N",
                    "",
                    "-f",
                    str(workspace / "root" / "etc" / "ssh" / "ssh_host_ed25519_key"),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            playbook_text = textwrap.dedent(
                """
                ---
                - name: SSH check-mode candidate validation positive probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    ssh_root_dir: "{{ playbook_dir }}/root"
                    ssh_manage_runtime: false
                    ssh_disable_password_auth: true
                    ssh_operator_users:
                      - name: ops
                        enabled: true
                        home: "{{ playbook_dir }}/root/home/ops"
                        ssh_authorized_keys:
                          - ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFiDLmPBUEMperCkBsXkwpK6gBLzg4RJLBzrkAQpQ58D probe@example
                        sudo: false
                  pre_tasks:
                    - name: Create SSH probe directories
                      ansible.builtin.file:
                        path: "{{ item }}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{ playbook_dir }}/root/etc/ssh"
                        - "{{ playbook_dir }}/root/etc/ssh/sshd_config.d"
                        - "{{ playbook_dir }}/root/home/ops/.ssh"
                      check_mode: false
                    - name: Write conflicting installed SSH main config
                      ansible.builtin.copy:
                        dest: "{{ playbook_dir }}/root/etc/ssh/sshd_config"
                        mode: "0644"
                        content: |
                          HostKey {{ playbook_dir }}/root/etc/ssh/ssh_host_ed25519_key
                          PasswordAuthentication yes
                          PermitRootLogin yes
                          KbdInteractiveAuthentication yes
                          AllowAgentForwarding yes
                          X11Forwarding yes
                          Include {{ playbook_dir }}/root/etc/ssh/sshd_config.d/*.conf
                      check_mode: false
                    - name: Seed managed key proof
                      ansible.builtin.copy:
                        dest: "{{ playbook_dir }}/root/home/ops/.ssh/authorized_keys"
                        mode: "0600"
                        content: |
                          ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFiDLmPBUEMperCkBsXkwpK6gBLzg4RJLBzrkAQpQ58D probe@example
                      check_mode: false
                  tasks:
                    - name: Include SSH role
                      ansible.builtin.include_role:
                        name: ssh
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace, check=True)
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
            dropin_path = workspace / "root" / "etc" / "ssh" / "sshd_config.d" / "00-aihost-hardening.conf"
            self.assertFalse(
                dropin_path.exists(),
                "Expected check mode to validate a candidate workspace without mutating installed drop-ins",
            )
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_check_mode_ssh_candidate_validation_fails_when_earlier_include_preempts_managed_dropin(self) -> None:
        workspace = make_probe_workspace()
        try:
            initial_candidate_dirs = {
                path.name for path in Path(tempfile.gettempdir()).glob("aihost-ssh-candidate-*")
            }
            host_key = workspace / "root" / "etc" / "ssh" / "ssh_host_ed25519_key"
            host_key.parent.mkdir(parents=True, exist_ok=True)
            keygen_result = subprocess.run(
                [ssh_keygen_bin(), "-q", "-t", "ed25519", "-N", "", "-f", str(host_key)],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, keygen_result.returncode, msg=keygen_result.stdout + keygen_result.stderr)
            playbook_text = textwrap.dedent(
                """
                ---
                - name: SSH check-mode candidate validation negative probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    ssh_root_dir: "{{ playbook_dir }}/root"
                    ssh_manage_runtime: false
                    ssh_disable_password_auth: true
                    ssh_operator_users:
                      - name: ops
                        enabled: true
                        home: "{{ playbook_dir }}/root/home/ops"
                        ssh_authorized_keys:
                          - ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFiDLmPBUEMperCkBsXkwpK6gBLzg4RJLBzrkAQpQ58D probe@example
                        sudo: false
                  pre_tasks:
                    - name: Create SSH probe directories
                      ansible.builtin.file:
                        path: "{{ item }}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{ playbook_dir }}/root/etc/ssh"
                        - "{{ playbook_dir }}/root/etc/ssh/sshd_config.d"
                        - "{{ playbook_dir }}/root/home/ops/.ssh"
                      check_mode: false
                    - name: Write SSH main config with wildcard include
                      ansible.builtin.copy:
                        dest: "{{ playbook_dir }}/root/etc/ssh/sshd_config"
                        mode: "0644"
                        content: |
                          HostKey {{ playbook_dir }}/root/etc/ssh/ssh_host_ed25519_key
                          Include {{ playbook_dir }}/root/etc/ssh/sshd_config.d/*.conf
                      check_mode: false
                    - name: Seed earlier conflicting drop-in
                      ansible.builtin.copy:
                        dest: "{{ playbook_dir }}/root/etc/ssh/sshd_config.d/00-aaa-legacy.conf"
                        mode: "0644"
                        content: |
                          PasswordAuthentication yes
                      check_mode: false
                    - name: Seed managed key proof
                      ansible.builtin.copy:
                        dest: "{{ playbook_dir }}/root/home/ops/.ssh/authorized_keys"
                        mode: "0600"
                        content: |
                          ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFiDLmPBUEMperCkBsXkwpK6gBLzg4RJLBzrkAQpQ58D probe@example
                      check_mode: false
                  tasks:
                    - name: Include SSH role
                      ansible.builtin.include_role:
                        name: ssh
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace, check=True)
            self.assertNotEqual(0, result.returncode)
            self.assertIn(
                "Effective SSH daemon configuration does not match managed hardening intent",
                result.stdout + result.stderr,
            )
            self.assertEqual(
                initial_candidate_dirs,
                {path.name for path in Path(tempfile.gettempdir()).glob("aihost-ssh-candidate-*")},
                "Expected failed candidate validation to clean its temporary workspace",
            )
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_networking_staging_workspace_is_cleaned_after_validation(self) -> None:
        workspace = make_probe_workspace()
        try:
            staging_root = workspace / "staging"
            fake_netplan = workspace / "netplan"
            fake_netplan.write_text(
                "#!/bin/sh\nexit 0\n",
                encoding="utf-8",
            )
            fake_netplan.chmod(0o755)
            playbook_text = textwrap.dedent(
                f"""
                ---
                - name: Networking staging cleanup probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    networking_root_dir: "{{{{ playbook_dir }}}}/root"
                    networking_staging_root: "{{{{ playbook_dir }}}}/staging"
                    networking_manage_runtime: true
                    networking_manage_netplan: true
                    networking_apply: false
                    networking_renderer: networkd
                    networking_netplan_binary: "{fake_netplan}"
                    networking_ethernets:
                      eno1:
                        dhcp4: true
                  pre_tasks:
                    - name: Create netplan destination directories
                      ansible.builtin.file:
                        path: "{{{{ playbook_dir }}}}/root/etc/netplan"
                        state: directory
                        mode: "0755"
                  tasks:
                    - name: Include networking role
                      ansible.builtin.include_role:
                        name: networking
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
            self.assertFalse(staging_root.exists(), "Expected staged netplan workspace to be removed after validation")
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_networking_disruption_guard_fails_before_mutation_or_reconnect(self) -> None:
        workspace = make_probe_workspace()
        try:
            destination_path = workspace / "root" / "etc" / "netplan" / "60-aihost.yaml"
            staging_root = workspace / "staging"
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            destination_path.write_text("sentinel: keep\n", encoding="utf-8")
            playbook_text = textwrap.dedent(
                """
                ---
                - name: Networking disruption guard probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    networking_root_dir: "{{ playbook_dir }}/root"
                    networking_staging_root: "{{ playbook_dir }}/staging"
                    networking_manage_runtime: true
                    networking_manage_netplan: true
                    networking_apply: true
                    networking_allow_ssh_disruption: false
                    networking_renderer: networkd
                    networking_netplan_binary: /usr/bin/env
                    networking_ethernets:
                      eno1:
                        dhcp4: true
                  pre_tasks:
                    - name: Ensure netplan destination tree exists
                      ansible.builtin.file:
                        path: "{{ playbook_dir }}/root/etc/netplan"
                        state: directory
                        mode: "0755"
                      check_mode: false
                    - name: Force SSH connection guard value without changing local execution transport
                      ansible.builtin.set_fact:
                        ansible_connection: ssh
                  tasks:
                    - name: Include networking role
                      ansible.builtin.include_role:
                        name: networking
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertNotEqual(0, result.returncode)
            self.assertIn(
                "Refusing to apply netplan changes over SSH without networking_allow_ssh_disruption=true",
                result.stdout + result.stderr,
            )
            self.assertNotIn("Failed to connect to the host via ssh", result.stdout + result.stderr)
            self.assertEqual("sentinel: keep\n", destination_path.read_text(encoding="utf-8"))
            self.assertFalse(staging_root.exists(), "Expected disruption guard to fail before staging any candidate netplan workspace")
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_authorized_key_module_probe_removes_undeclared_keys_exclusively(self) -> None:
        workspace = make_probe_workspace()
        try:
            operator_name = getpass.getuser()
            retained_key = generate_ed25519_public_key(workspace, stem="retained")
            removed_key = generate_ed25519_public_key(workspace, stem="removed")
            authorized_keys_path = workspace / "authorized_keys"
            playbook_text = textwrap.dedent(
                f"""
                ---
                - name: Authorized key exclusive transition probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  tasks:
                    - name: Seed temporary authorized_keys file
                      ansible.builtin.copy:
                        dest: "{{{{ playbook_dir }}}}/authorized_keys"
                        mode: "0600"
                        content: |
                          {retained_key}
                          {removed_key}
                      check_mode: false
                    - name: Apply authoritative authorized_key state
                      ansible.posix.authorized_key:
                        user: "{operator_name}"
                        path: "{{{{ playbook_dir }}}}/authorized_keys"
                        key: "{retained_key}"
                        state: present
                        exclusive: true
                        manage_dir: false
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
            final_keys = authorized_keys_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual([retained_key], final_keys)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_base_os_pin_transition_removes_legacy_preferences_and_persists_empty_state(self) -> None:
        workspace = make_probe_workspace()
        try:
            preferences_dir = workspace / "root" / "etc" / "apt" / "preferences.d"
            state_path = workspace / "root" / "var" / "lib" / "aihost" / "base-os-package-policy-state.json"
            legacy_pin = preferences_dir / "intel-compute-runtime.pref"
            managed_pin = preferences_dir / "90-aihost-managed.pref"
            preferences_dir.mkdir(parents=True, exist_ok=True)
            state_path.parent.mkdir(parents=True, exist_ok=True)
            legacy_pin.write_text("Package: intel-compute-runtime\n", encoding="utf-8")
            managed_pin.write_text("legacy managed pins\n", encoding="utf-8")
            state_path.write_text(
                json.dumps({"holds": ["intel-compute-runtime"], "pin_packages": ["intel-compute-runtime"]}),
                encoding="utf-8",
            )
            playbook_text = textwrap.dedent(
                """
                ---
                - name: Base OS package-policy transition probe
                  hosts: localhost
                  connection: local
                  gather_facts: true
                  become: false
                  vars:
                    baseline_localhost_safe_mode: true
                    baseline_skip_platform_guard: true
                    base_os_root_dir: "{{ playbook_dir }}/root"
                    base_os_mutating_operations_enabled: false
                    base_os_package_holds: []
                    base_os_package_pins: []
                    base_os_logrotate_validate_command: "/usr/bin/env true %s"
                  pre_tasks:
                    - name: Create base OS probe directories
                      ansible.builtin.file:
                        path: "{{ item }}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{ playbook_dir }}/root/etc"
                        - "{{ playbook_dir }}/root/etc/apt"
                        - "{{ playbook_dir }}/root/etc/apt/apt.conf.d"
                        - "{{ playbook_dir }}/root/etc/apt/preferences.d"
                        - "{{ playbook_dir }}/root/etc/apt/sources.list.d"
                        - "{{ playbook_dir }}/root/etc/default"
                        - "{{ playbook_dir }}/root/etc/logrotate.d"
                        - "{{ playbook_dir }}/root/etc/systemd"
                        - "{{ playbook_dir }}/root/etc/systemd/journald.conf.d"
                        - "{{ playbook_dir }}/root/var/lib/aihost"
                  tasks:
                    - name: Include base OS role
                      ansible.builtin.include_role:
                        name: base_os
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
            self.assertFalse(legacy_pin.exists(), "Expected prior per-package pin file to be removed")
            self.assertFalse(managed_pin.exists(), "Expected managed aggregate pin file to be removed when pins are empty")
            self.assertEqual(
                {"holds": [], "pin_packages": []},
                json.loads(state_path.read_text(encoding="utf-8")),
            )
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_security_ufw_reconciliation_records_obsolete_and_desired_rule_plans(self) -> None:
        workspace = make_probe_workspace()
        try:
            state_path = workspace / "root" / "var" / "lib" / "aihost" / "security-ufw-state.json"
            plan_path = workspace / "plan.json"
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(
                json.dumps(
                    {
                        "enabled": True,
                        "rules": [
                            {
                                "scope": "management",
                                "src": "10.0.0.0/24",
                                "port": "22",
                                "proto": "tcp",
                                "comment": "Managed SSH access",
                            },
                            {
                                "scope": "inference",
                                "src": "10.2.0.0/24",
                                "port": "8000",
                                "proto": "tcp",
                                "comment": "Managed inference API access",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            playbook_text = textwrap.dedent(
                """
                ---
                - name: Security UFW reconciliation probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    security_root_dir: "{{ playbook_dir }}/root"
                    security_manage_runtime: false
                    security_firewall_enabled: true
                    security_management_cidrs:
                      - 10.1.0.0/24
                    security_inference_api_firewall_enabled: true
                    security_inference_api_cidrs:
                      - 10.3.0.0/24
                    security_inference_api_ports:
                      - 8001
                    security_auditd_enabled: false
                    security_sudoers_validate_command: "/usr/bin/env true %s"
                  pre_tasks:
                    - name: Create security probe directories
                      ansible.builtin.file:
                        path: "{{ item }}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{ playbook_dir }}/root/etc"
                        - "{{ playbook_dir }}/root/etc/sudoers.d"
                        - "{{ playbook_dir }}/root/etc/audit/rules.d"
                        - "{{ playbook_dir }}/root/var/lib/aihost"
                  tasks:
                    - name: Include security role
                      ansible.builtin.include_role:
                        name: security
                    - name: Persist computed UFW action plan
                      ansible.builtin.copy:
                        dest: "{{ playbook_dir }}/plan.json"
                        mode: "0600"
                        content: >-
                          {{
                            {
                              'desired': security_ufw_desired_rules,
                              'obsolete': security_ufw_obsolete_rules,
                              'previous': security_ufw_previous_rules
                            } | to_nice_json
                          }}
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            self.assertEqual(
                [
                    {
                        "scope": "management",
                        "src": "10.1.0.0/24",
                        "port": "22",
                        "proto": "tcp",
                        "comment": "Managed SSH access",
                    },
                    {
                        "scope": "inference",
                        "src": "10.3.0.0/24",
                        "port": "8001",
                        "proto": "tcp",
                        "comment": "Managed inference API access",
                    },
                ],
                plan["desired"],
            )
            self.assertEqual(
                [
                    {
                        "scope": "management",
                        "src": "10.0.0.0/24",
                        "port": "22",
                        "proto": "tcp",
                        "comment": "Managed SSH access",
                    },
                    {
                        "scope": "inference",
                        "src": "10.2.0.0/24",
                        "port": "8000",
                        "proto": "tcp",
                        "comment": "Managed inference API access",
                    },
                ],
                plan["obsolete"],
            )
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_security_ufw_disable_transition_persists_disabled_empty_state(self) -> None:
        workspace = make_probe_workspace()
        try:
            state_path = workspace / "root" / "var" / "lib" / "aihost" / "security-ufw-state.json"
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(
                json.dumps(
                    {
                        "enabled": True,
                        "rules": [
                            {
                                "scope": "management",
                                "src": "10.0.0.0/24",
                                "port": "22",
                                "proto": "tcp",
                                "comment": "Managed SSH access",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            playbook_text = textwrap.dedent(
                """
                ---
                - name: Security UFW disable transition probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    security_root_dir: "{{ playbook_dir }}/root"
                    security_manage_runtime: false
                    security_firewall_enabled: false
                    security_management_cidrs: []
                    security_inference_api_firewall_enabled: false
                    security_inference_api_cidrs: []
                    security_inference_api_ports: []
                    security_auditd_enabled: false
                    security_sudoers_validate_command: "/usr/bin/env true %s"
                  pre_tasks:
                    - name: Create security probe directories
                      ansible.builtin.file:
                        path: "{{ item }}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{ playbook_dir }}/root/etc"
                        - "{{ playbook_dir }}/root/etc/sudoers.d"
                        - "{{ playbook_dir }}/root/etc/audit/rules.d"
                        - "{{ playbook_dir }}/root/var/lib/aihost"
                  tasks:
                    - name: Include security role
                      ansible.builtin.include_role:
                        name: security
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
            self.assertEqual({"enabled": False, "rules": []}, json.loads(state_path.read_text(encoding="utf-8")))
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_time_sync_provider_transition_replaces_chrony_config_with_timesyncd(self) -> None:
        workspace = make_probe_workspace()
        try:
            timesyncd_path = workspace / "root" / "etc" / "systemd" / "timesyncd.conf.d" / "60-aihost.conf"
            chrony_path = workspace / "root" / "etc" / "chrony" / "sources.d" / "60-aihost.sources"
            timesyncd_path.parent.mkdir(parents=True, exist_ok=True)
            chrony_path.parent.mkdir(parents=True, exist_ok=True)
            chrony_path.write_text("server old-chrony.example iburst\n", encoding="utf-8")
            playbook_text = textwrap.dedent(
                """
                ---
                - name: Time sync provider transition probe
                  hosts: localhost
                  connection: local
                  gather_facts: false
                  become: false
                  vars:
                    time_sync_root_dir: "{{ playbook_dir }}/root"
                    time_sync_manage_runtime: false
                    time_sync_provider: systemd-timesyncd
                    time_sync_servers:
                      - time.example.com
                    time_sync_fallback_servers:
                      - backup.example.com
                  pre_tasks:
                    - name: Create time-sync probe directories
                      ansible.builtin.file:
                        path: "{{ item }}"
                        state: directory
                        mode: "0755"
                      loop:
                        - "{{ playbook_dir }}/root/etc/systemd/timesyncd.conf.d"
                        - "{{ playbook_dir }}/root/etc/chrony/sources.d"
                  tasks:
                    - name: Include time sync role
                      ansible.builtin.include_role:
                        name: time_sync
                """
            )

            result = run_local_role_probe(playbook_text, workspace=workspace)
            self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)
            self.assertTrue(timesyncd_path.exists(), "Expected systemd-timesyncd config to be rendered")
            self.assertIn("time.example.com", timesyncd_path.read_text(encoding="utf-8"))
            self.assertFalse(chrony_path.exists(), "Expected prior chrony config to be removed")
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    def test_docker_users_group_transition_probe_passes(self) -> None:
        script_path = REPO_ROOT / "tests" / "integration" / "baseline_container_harness.py"
        self.assertTrue(script_path.exists(), "Expected Docker baseline harness script to exist")
        self.assertIsNotNone(shutil.which("docker"), "Docker is required for container-backed baseline transition probes")
        result = subprocess.run(
            [sys.executable, str(script_path), "--mode", "users-groups-transition", "--timeout", "590"],
            cwd=REPO_ROOT,
            check=False,
            capture_output=True,
            text=True,
            # Above the harness's own budget plus its two cleanup calls, so the harness's deadline and container
            # cleanup always run before this outer kill (a SIGKILL here skips cleanup and leaks the container).
            timeout=590 + 2 * 120 + 30,
        )
        self.assertEqual(0, result.returncode, msg=result.stdout + result.stderr)

    def test_make_idempotency_target_uses_pinned_ubuntu_container_harness(self) -> None:
        makefile = read_text(REPO_ROOT / "Makefile")
        harness_path = REPO_ROOT / "tests" / "integration" / "baseline_container_harness.py"
        dockerfile_path = REPO_ROOT / "tests" / "integration" / "Dockerfile.baseline"
        resolute_dockerfile_path = REPO_ROOT / "tests" / "integration" / "Dockerfile.resolute"
        resolute_inventory_path = REPO_ROOT / "tests" / "fixtures" / "inventory" / "resolute.yml"
        harness_text = read_text(harness_path)
        self.assertIn(str(harness_path.relative_to(REPO_ROOT)), makefile)
        self.assertIn("--exclude=/vllm-top/target/", harness_text)
        self.assertIn("--exclude=/evidence/", harness_text)
        self.assertIn("--exclude .worktrees", harness_text)
        self.assertIn("--exclude .venv-gateway-test", harness_text)
        self.assertNotIn("baseline_idempotency.yml", makefile)
        self.assertIn("timeout -k 10s 1170s", makefile)
        self.assertTrue(dockerfile_path.exists(), "Expected pinned Ubuntu Dockerfile for baseline harness to exist")
        dockerfile_text = read_text(dockerfile_path)
        self.assertIn("FROM ubuntu@sha256:019e8eb29a85e74d64925745884f2ec79aa27e3feab36353d24656f4d6b89467", dockerfile_text)
        self.assertNotIn("FROM ubuntu:24.04", dockerfile_text)
        self.assertNotIn("curl", dockerfile_text)
        self.assertRegex(dockerfile_text, r"ansible-core=\S+")
        self.assertRegex(dockerfile_text, r"openssh-server=\S+")
        self.assertIn("uuid.uuid4()", harness_text)
        self.assertIn("atexit.register(self.cleanup)", harness_text)
        self.assertIn('"docker", "rm", "-f", self.container_name', harness_text)
        self.assertIn('"docker", "inspect", self.container_name', harness_text)
        self.assertIn('"--network"', harness_text)
        self.assertIn('"none"', harness_text)
        self.assertIn("BUILD_TIMEOUT_SECONDS = 600", harness_text)
        self.assertIn("RUN_TIMEOUT_SECONDS = 600", harness_text)
        self.assertIn('choices=("noble", "resolute")', harness_text)
        self.assertIn("assert_apt_sources", harness_text)
        self.assertIn("Pin: release a=", harness_text)
        self.assertIn("--release noble", makefile)
        self.assertIn("--release resolute", makefile)
        self.assertTrue(resolute_dockerfile_path.exists(), "Expected pinned Ubuntu Resolute Dockerfile to exist")
        resolute_dockerfile_text = read_text(resolute_dockerfile_path)
        self.assertIn(
            "FROM ubuntu@sha256:889d056d5c6c0bfb55789ff3710681d68e50713cb562d2196dc07110599c7a6f",
            resolute_dockerfile_text,
        )
        self.assertNotIn("FROM ubuntu:26.04", resolute_dockerfile_text)
        self.assertRegex(resolute_dockerfile_text, r"ansible-core=\S+")
        self.assertRegex(resolute_dockerfile_text, r"openssh-server=\S+")
        resolute_inventory = load_yaml(resolute_inventory_path)
        self.assertEqual(
            {
                "24.04": {
                    "codename": "noble",
                    "apt_suites": ["noble", "noble-updates", "noble-backports", "noble-security"],
                },
                "26.04": {
                    "codename": "resolute",
                    "apt_suites": [
                        "resolute",
                        "resolute-updates",
                        "resolute-backports",
                        "resolute-security",
                    ],
                },
            },
            resolute_inventory["all"]["vars"]["supported_platforms"],
        )

        harness_module = load_baseline_harness_module()
        expected_digests = {
            "noble": "ubuntu@sha256:019e8eb29a85e74d64925745884f2ec79aa27e3feab36353d24656f4d6b89467",
            "resolute": "ubuntu@sha256:889d056d5c6c0bfb55789ff3710681d68e50713cb562d2196dc07110599c7a6f",
        }
        expected_suites = {
            "noble": ["noble", "noble-updates", "noble-backports", "noble-security"],
            "resolute": ["resolute", "resolute-updates", "resolute-backports", "resolute-security"],
        }
        required_pins = (
            "ansible-core",
            "auditd",
            "ca-certificates",
            "chrony",
            "iproute2",
            "iptables",
            "jq",
            "locales",
            "logrotate",
            "netplan.io",
            "openssh-server",
            "python3",
            "python3-apt",
            "rsync",
            "sudo",
            "ufw",
        )
        for release, config in harness_module.RELEASE_CONFIGS.items():
            release_dockerfile = Path(config["dockerfile"])
            release_dockerfile_text = read_text(release_dockerfile)
            self.assertEqual(expected_digests[release], config["pinned_base_image"])
            self.assertEqual(f"FROM {config['pinned_base_image']}", release_dockerfile_text.splitlines()[0])
            self.assertEqual(expected_suites[release][:-1], config["archive_suites"])
            self.assertEqual(expected_suites[release][-1], config["security_suite"])
            for package in required_pins:
                self.assertRegex(release_dockerfile_text, rf"(?m)^\s+{re.escape(package)}=\S+")

        container_playbook = read_text(REPO_ROOT / "tests" / "integration" / "baseline_container.yml")
        self.assertIn("base_os_manage_ubuntu_sources: true", container_playbook)
        self.assertIn("baseline_harness_release", container_playbook)
        self.assertNotIn("pin': 'release a=noble", container_playbook)


if __name__ == "__main__":
    unittest.main()
