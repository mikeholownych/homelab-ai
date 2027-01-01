#!/usr/bin/env python3
from __future__ import annotations

import argparse
import atexit
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
HARNESS_INVENTORY = "tests/fixtures/inventory/resolute.yml"
RELEASE_CONFIGS = {
    "noble": {
        "dockerfile": REPO_ROOT / "tests" / "integration" / "Dockerfile.baseline",
        "pinned_base_image": "ubuntu@sha256:019e8eb29a85e74d64925745884f2ec79aa27e3feab36353d24656f4d6b89467",
        "harness_image": "aihost-baseline-harness:noble-sha019e8eb2",
        "archive_suites": ["noble", "noble-updates", "noble-backports"],
        "security_suite": "noble-security",
    },
    "resolute": {
        "dockerfile": REPO_ROOT / "tests" / "integration" / "Dockerfile.resolute",
        "pinned_base_image": "ubuntu@sha256:889d056d5c6c0bfb55789ff3710681d68e50713cb562d2196dc07110599c7a6f",
        "harness_image": "aihost-baseline-harness:resolute-sha889d056d",
        "archive_suites": ["resolute", "resolute-updates", "resolute-backports"],
        "security_suite": "resolute-security",
    },
}
# One image build. Its time is dominated by package downloads from the pinned Ubuntu snapshot archive: a green CI
# run built resolute in 176 s, and on 2026-10-10 two runs exceeded 300 s (resolute, then noble). The harness
# --timeout still bounds the whole invocation; this only stops a slow archive from failing an otherwise valid run.
BUILD_TIMEOUT_SECONDS = 600
# One playbook run. A cold resolute initial convergence exceeded 300 s under load (a single useradd took ~50 s).
RUN_TIMEOUT_SECONDS = 600
# Removing a privileged container can outlast dockerd's 10 s kill grace (it then escalates to SIGKILL and tears
# down the overlay); 30 s was observed to be too short under load and left containers behind.
CLEANUP_TIMEOUT_SECONDS = 120


class HarnessError(RuntimeError):
    pass


class DockerBaselineHarness:
    def __init__(self, timeout_seconds: int, release: str) -> None:
        self.release = release
        self.release_config = RELEASE_CONFIGS[release]
        self.deadline = time.monotonic() + timeout_seconds
        self.container_name = f"aihost-baseline-{release}-{uuid.uuid4().hex[:12]}"
        self.cleaned = False
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, self._handle_signal)
        atexit.register(self.cleanup)

    def _handle_signal(self, signum: int, _frame: object) -> None:
        self.cleanup()
        raise SystemExit(128 + signum)

    def cleanup(self) -> None:
        if self.cleaned:
            return
        subprocess.run(
            ["docker", "rm", "-f", self.container_name],
            check=False,
            capture_output=True,
            text=True,
            timeout=CLEANUP_TIMEOUT_SECONDS,
        )
        inspect_result = subprocess.run(
            ["docker", "inspect", self.container_name],
            check=False,
            capture_output=True,
            text=True,
            timeout=CLEANUP_TIMEOUT_SECONDS,
        )
        if inspect_result.returncode == 0:
            raise HarnessError(f"Expected harness container {self.container_name} to be deleted during cleanup.")
        # A failed inspect can also mean that the daemon is unreachable.
        missing = re.fullmatch(
            rf"(?i:Error(?: response from daemon)?: No such (?:object|container): ){re.escape(self.container_name)}",
            inspect_result.stderr.strip(),
        )
        if inspect_result.returncode != 1 or not missing:
            raise HarnessError(
                f"Could not verify removal of {self.container_name}: "
                f"docker inspect exited {inspect_result.returncode}: {inspect_result.stderr.strip()}"
            )
        self.cleaned = True

    def remaining_seconds(self) -> int:
        remaining = int(self.deadline - time.monotonic())
        if remaining <= 0:
            raise HarnessError("Harness timeout exceeded before completion.")
        return remaining

    def run(
        self,
        argv: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        check: bool = True,
        timeout_override: int | None = None,
    ) -> subprocess.CompletedProcess[str]:
        timeout = timeout_override if timeout_override is not None else self.remaining_seconds()
        completed = subprocess.run(
            argv,
            cwd=str(cwd) if cwd else None,
            env=env,
            check=False,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        if check and completed.returncode != 0:
            raise HarnessError(
                f"Command failed ({completed.returncode}): {format_argv(argv)}\n"
                f"{completed.stdout}{completed.stderr}"
            )
        return completed

    def require_docker(self) -> None:
        docker_path = shutil.which("docker")
        if docker_path is None:
            raise HarnessError("Docker is required for baseline container idempotency tests but was not found in PATH.")
        version = self.run(["docker", "version", "--format", "{{.Server.Version}}"]).stdout.strip()
        print(f"Using Docker server {version}")
        print(f"Using pinned {self.release} base image {self.release_config['pinned_base_image']}")

    def build_image(self) -> None:
        # CI prebuilds both harness images with a layer cache (the snapshot archive can take >10 min per cold build)
        # and sets AIHOST_HARNESS_PREBUILT=1; the image must then already exist under the exact harness tag.
        if os.environ.get("AIHOST_HARNESS_PREBUILT") == "1":
            self.run(["docker", "image", "inspect", str(self.release_config["harness_image"])])
            print(f"Using prebuilt {self.release_config['harness_image']}")
            return
        print(f"Building pinned Ubuntu {self.release} baseline harness image...")
        completed = self.run(
            [
                "docker",
                "build",
                "--build-arg",
                "ADA_POLICY_PIN",
                "--file",
                str(self.release_config["dockerfile"]),
                "--tag",
                str(self.release_config["harness_image"]),
                str(REPO_ROOT),
            ],
            timeout_override=min(BUILD_TIMEOUT_SECONDS, self.remaining_seconds()),
        )
        sys.stdout.write(completed.stdout)
        sys.stderr.write(completed.stderr)

    def start_container(self) -> None:
        controller_mount = []
        if self.release == "noble":
            # The incident guard verified this exact generation before Docker access.
            venv = Path(os.environ["ANSIBLE_COLLECTIONS_PATH"]).parent / "venv"
            controller_mount = ["--mount", f"type=bind,src={venv},dst=/ada-controller,readonly"]
        print(f"Starting privileged harness container {self.container_name}...")
        print("Running privileged because UFW, mount, and related kernel-facing probes require container capabilities.")
        completed = self.run(
            [
                "docker",
                "run",
                "--detach",
                "--privileged",
                "--network",
                "none",
                "--name",
                self.container_name,
                "--hostname",
                "aihost-baseline",
                "--volume",
                f"{REPO_ROOT}:/src:ro",
                "--mount",
                f"type=bind,src={os.environ['ANSIBLE_COLLECTIONS_PATH']},dst=/ada-collections,readonly",
                *controller_mount,
                str(self.release_config["harness_image"]),
                "sleep",
                "infinity",
            ]
        )
        print(completed.stdout.strip())

    def exec(self, argv: list[str], *, workdir: str | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        docker_argv = ["docker", "exec"]
        if workdir:
            docker_argv.extend(["--workdir", workdir])
        docker_argv.append(self.container_name)
        docker_argv.extend(argv)
        return self.run(docker_argv, check=check)

    def exec_bash(self, script: str, *, workdir: str | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        return self.exec(["bash", "-lc", script], workdir=workdir, check=check)

    def prepare_workspace(self) -> None:
        print("Copying repository into container workspace...")
        # The baseline probes do not use local Rust build artifacts; copying vllm-top/target can add multiple GB.
        # Local worktrees, Python environments, generated evidence, and assistant caches are not test inputs; excluding
        # them keeps the privileged test container limited to this checkout's test source.
        completed = self.exec_bash(
            "mkdir -p /workspace/repo && rsync -a --delete --exclude .git --exclude .ada-ci-proof --exclude .venv --exclude .ansible "
            "--exclude .worktrees --exclude .venv-gateway-test --exclude .pytest_cache --exclude __pycache__ "
            "--exclude=.nexus --exclude=.claude --exclude=/evaluations/ --exclude=/evidence/ "
            "--exclude=/vllm-top/target/ /src/ /workspace/repo/",
            check=True,
        )
        sys.stdout.write(completed.stdout)
        sys.stderr.write(completed.stderr)

    def run_playbook(self, playbook: str, extra_vars: dict[str, object]) -> tuple[str, int]:
        effective_extra_vars = {"baseline_harness_release": self.release, **extra_vars}
        completed = self.run(
            [
                "docker",
                "exec",
                "--workdir",
                "/workspace/repo",
                self.container_name,
                "env",
                "ANSIBLE_CONFIG=ansible.cfg",
                "ANSIBLE_COLLECTIONS_PATH=/ada-collections",
                "ANSIBLE_COLLECTIONS_PATHS=/ada-collections",
                "ANSIBLE_COLLECTIONS_SCAN_SYS_PATH=false",
                "PYTHONDONTWRITEBYTECODE=1",
                *(["/ada-controller/bin/python", "-IB", "/ada-controller/bin/ansible-playbook"]
                  if self.release == "noble" else ["/usr/bin/ansible-playbook"]),
                "-i",
                HARNESS_INVENTORY,
                playbook,
                "-e",
                json.dumps(effective_extra_vars),
            ],
            timeout_override=min(RUN_TIMEOUT_SECONDS, self.remaining_seconds()),
        )
        output = completed.stdout + completed.stderr
        changed = parse_changed_count(output)
        return output, changed

    def read_text(self, path: str) -> str:
        return self.exec(["cat", path]).stdout

    def path_exists(self, path: str) -> bool:
        return self.exec(["test", "-e", path], check=False).returncode == 0

    def command_stdout(self, argv: list[str]) -> str:
        return self.exec(argv).stdout.strip()

    def command_stdout_bash(self, script: str) -> str:
        return self.exec_bash(script).stdout.strip()


def format_argv(argv: list[str]) -> str:
    return " ".join(shlex.quote(part) for part in argv)


def parse_changed_count(output: str) -> int:
    matches = re.findall(r"localhost\s*:.*changed=(\d+)", output)
    if not matches:
        raise HarnessError(f"Unable to parse Ansible recap from output:\n{output}")
    return int(matches[-1])


def require(condition: bool, message: str) -> None:
    if not condition:
        raise HarnessError(message)


def assert_playbook_change(label: str, changed: int, *, expected_zero: bool) -> None:
    if expected_zero:
        require(changed == 0, f"{label} expected changed=0 but observed changed={changed}.")
    else:
        require(changed > 0, f"{label} expected changes but observed changed={changed}.")


def assert_group_membership(harness: DockerBaselineHarness, user: str, expected_groups: set[str]) -> None:
    actual_groups = set(harness.command_stdout(["id", "-nG", user]).split())
    require(
        actual_groups == expected_groups,
        f"{user} groups mismatch: expected {sorted(expected_groups)}, observed {sorted(actual_groups)}.",
    )


def assert_file_contains_exact_key(harness: DockerBaselineHarness, path: str, expected_key: str) -> None:
    content = harness.read_text(path).strip()
    require(content == expected_key, f"{path} did not contain the expected authoritative key set.\nObserved:\n{content}")


def assert_json_state(harness: DockerBaselineHarness, path: str, expected: dict[str, object]) -> None:
    observed = json.loads(harness.read_text(path))
    require(observed == expected, f"{path} mismatch.\nExpected: {expected}\nObserved: {observed}")


def assert_apt_sources(harness: DockerBaselineHarness) -> None:
    content = harness.read_text("/etc/apt/sources.list.d/ubuntu.sources")
    observed_suites = re.findall(r"^Suites: (.+)$", content, flags=re.MULTILINE)
    expected_suites = [
        " ".join(harness.release_config["archive_suites"]),
        str(harness.release_config["security_suite"]),
    ]
    require(
        observed_suites == expected_suites,
        f"Rendered apt suites mismatch: expected {expected_suites}, observed {observed_suites}.",
    )


def assert_initial_full_state(harness: DockerBaselineHarness) -> None:
    assert_group_membership(harness, "ops", {"ops", "sudo"})
    assert_group_membership(harness, "local-ai", {"local-ai", "render", "video"})
    assert_file_contains_exact_key(
        harness,
        "/home/ops/.ssh/authorized_keys",
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJXH3onYv0WQGFFS0XUQ0K3Mx3P4W+H6Ww2x8a6l0g2m baseline-initial@example",
    )
    ssh_effective = harness.command_stdout(["/usr/sbin/sshd", "-T", "-f", "/etc/ssh/sshd_config"])
    for expected_line in (
        "passwordauthentication no",
        "permitrootlogin no",
        "kbdinteractiveauthentication no",
        "allowtcpforwarding yes",
        "allowagentforwarding no",
        "x11forwarding no",
    ):
        require(expected_line in ssh_effective.lower(), f"Missing SSH effective setting: {expected_line}")
    ufw_status = harness.command_stdout(["ufw", "status", "numbered"])
    require("10.10.0.0/24" in ufw_status, f"Expected management CIDR in UFW status.\n{ufw_status}")
    require("192.0.2.0/24" in ufw_status, f"Expected inference CIDR in UFW status.\n{ufw_status}")
    require("8080/tcp" in ufw_status or "8080" in ufw_status, f"Expected inference port in UFW status.\n{ufw_status}")
    require(
        "hold" in harness.command_stdout(["dpkg", "--get-selections", "sudo"]),
        "Expected sudo to be held after initial package-policy convergence.",
    )
    require(
        harness.path_exists("/etc/apt/preferences.d/90-aihost-managed.pref"),
        "Expected managed apt preferences file to exist after initial convergence.",
    )
    preferences = harness.read_text("/etc/apt/preferences.d/90-aihost-managed.pref")
    require(
        f"Pin: release a={harness.release}" in preferences,
        f"Expected package-policy pin to use release a={harness.release}.\n{preferences}",
    )
    assert_apt_sources(harness)
    assert_json_state(
        harness,
        "/var/lib/aihost/base-os-package-policy-state.json",
        {"holds": ["sudo"], "pin_packages": ["sudo"]},
    )
    assert_json_state(
        harness,
        "/var/lib/aihost/security-ufw-state.json",
        {
            "enabled": True,
            "rules": [
                {
                    "scope": "management",
                    "src": "10.10.0.0/24",
                    "port": "22",
                    "proto": "tcp",
                    "comment": "Managed SSH access",
                },
                {
                    "scope": "inference",
                    "src": "192.0.2.0/24",
                    "port": "8080",
                    "proto": "tcp",
                    "comment": "Managed inference API access",
                },
            ],
        },
    )
    require(
        harness.path_exists("/etc/netplan/60-aihost.yaml"),
        "Expected managed netplan file to exist after convergence.",
    )
    require(
        " /mnt/aihost-cache " in harness.command_stdout_bash("mount | grep ' /mnt/aihost-cache '"),
        "Expected tmpfs storage mount to be active.",
    )
    require(
        harness.path_exists("/etc/chrony/sources.d/60-aihost.sources"),
        "Expected chrony source configuration to exist in the initial phase.",
    )
    require(
        not harness.path_exists("/etc/systemd/timesyncd.conf.d/60-aihost.conf"),
        "Expected timesyncd configuration to be absent in the initial chrony phase.",
    )


def assert_transition_full_state(harness: DockerBaselineHarness) -> None:
    assert_group_membership(harness, "ops", {"ops"})
    assert_group_membership(harness, "local-ai", {"local-ai"})
    assert_file_contains_exact_key(
        harness,
        "/home/ops/.ssh/authorized_keys",
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILW2Wl9JY+v7k2Qw4VgU4t4M1Lh8mK5A2n5s7a1Qd1Yw baseline-transition@example",
    )
    ufw_status = harness.command_stdout(["ufw", "status"])
    require("inactive" in ufw_status.lower(), f"Expected UFW to be inactive after transition.\n{ufw_status}")
    require(
        "hold" not in harness.command_stdout(["dpkg", "--get-selections", "sudo"]),
        "Expected sudo hold to be removed after transition.",
    )
    require(
        not harness.path_exists("/etc/apt/preferences.d/90-aihost-managed.pref"),
        "Expected managed apt preferences file to be removed after transition.",
    )
    assert_apt_sources(harness)
    assert_json_state(
        harness,
        "/var/lib/aihost/base-os-package-policy-state.json",
        {"holds": [], "pin_packages": []},
    )
    assert_json_state(
        harness,
        "/var/lib/aihost/security-ufw-state.json",
        {"enabled": False, "rules": []},
    )
    require(
        harness.path_exists("/etc/systemd/timesyncd.conf.d/60-aihost.conf"),
        "Expected timesyncd configuration to exist after transition.",
    )
    require(
        not harness.path_exists("/etc/chrony/sources.d/60-aihost.sources"),
        "Expected chrony configuration to be removed after transition.",
    )


def run_users_groups_transition(harness: DockerBaselineHarness) -> None:
    output, changed = harness.run_playbook(
        "tests/integration/baseline_container_users_transition.yml",
        {"users_transition_phase": False},
    )
    print("=== users transition initial convergence ===")
    print(output)
    assert_playbook_change("users transition initial convergence", changed, expected_zero=False)
    assert_group_membership(harness, "ops", {"ops", "sudo"})
    assert_group_membership(harness, "local-ai", {"local-ai", "render", "video"})

    output, changed = harness.run_playbook(
        "tests/integration/baseline_container_users_transition.yml",
        {"users_transition_phase": True},
    )
    print("=== users transition removal convergence ===")
    print(output)
    assert_playbook_change("users transition removal convergence", changed, expected_zero=False)
    assert_group_membership(harness, "ops", {"ops"})
    assert_group_membership(harness, "local-ai", {"local-ai"})

    output, changed = harness.run_playbook(
        "tests/integration/baseline_container_users_transition.yml",
        {"users_transition_phase": True},
    )
    print("=== users transition idempotency rerun ===")
    print(output)
    assert_playbook_change("users transition idempotency rerun", changed, expected_zero=True)


def run_full_idempotency(harness: DockerBaselineHarness) -> None:
    output, changed = harness.run_playbook(
        "tests/integration/baseline_container.yml",
        {"baseline_transition_phase": False},
    )
    print("=== initial convergence ===")
    print(output)
    assert_playbook_change("initial convergence", changed, expected_zero=False)

    output, changed = harness.run_playbook(
        "tests/integration/baseline_container.yml",
        {"baseline_transition_phase": False},
    )
    print("=== initial idempotency rerun ===")
    print(output)
    assert_playbook_change("initial idempotency rerun", changed, expected_zero=True)
    assert_initial_full_state(harness)

    output, changed = harness.run_playbook(
        "tests/integration/baseline_container.yml",
        {"baseline_transition_phase": True},
    )
    print("=== transition convergence ===")
    print(output)
    assert_playbook_change("transition convergence", changed, expected_zero=False)

    output, changed = harness.run_playbook(
        "tests/integration/baseline_container.yml",
        {"baseline_transition_phase": True},
    )
    print("=== transition idempotency rerun ===")
    print(output)
    assert_playbook_change("transition idempotency rerun", changed, expected_zero=True)
    assert_transition_full_state(harness)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run baseline convergence probes inside a pinned Ubuntu Docker container.")
    parser.add_argument(
        "--release",
        choices=("noble", "resolute"),
        default="noble",
        help="Pinned Ubuntu release used for this isolated harness run.",
    )
    parser.add_argument(
        "--mode",
        choices=("idempotency", "users-groups-transition"),
        default="idempotency",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Overall timeout budget in seconds for build, execution, and cleanup.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    # The Dockerfiles also guard direct builds. Check before contacting Docker.
    guard = subprocess.run(
        ["/usr/bin/python3", "-m", "tools.ada.incident_guard"], cwd=REPO_ROOT,
        env={**os.environ, "ADA_CI_CHECK": "1"}, check=False)
    if guard.returncode:
        return guard.returncode
    harness = DockerBaselineHarness(timeout_seconds=args.timeout, release=args.release)
    try:
        harness.require_docker()
        harness.build_image()
        harness.start_container()
        harness.prepare_workspace()
        if args.mode == "users-groups-transition":
            run_users_groups_transition(harness)
        else:
            run_full_idempotency(harness)
    except subprocess.TimeoutExpired as exc:
        raise HarnessError(f"Command timed out after {exc.timeout} seconds: {format_argv(exc.cmd)}") from exc
    except HarnessError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        harness.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
