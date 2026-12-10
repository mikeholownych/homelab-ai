"""The deployed gateway release id must name the code it ships.

2026-10-10/11: gateway code changed in 6a3a52e while inventory still pinned t5820-gateway-b41eaa1, so a deploy put
newer code into the directory named for older code. The release id must name a commit whose gateway code is identical
to the working tree's (git history is required; CI checks out full history for this)."""
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)


@pytest.mark.parametrize("host,prefix", [("ai-5820-01", "t5820-gateway"), ("ai-ms-s1-max-01", "ms-s1-gateway")])
def test_release_id_names_a_commit_or_exact_content_addressed_artifact(host, prefix):
    if git("rev-parse", "--is-inside-work-tree").returncode != 0:
        pytest.skip("not a git checkout")
    host_vars = yaml.safe_load((ROOT / f"inventory/production/host_vars/{host}.yml").read_text())
    release_id = host_vars["orchestrator_gateway_release_id"]
    match = re.fullmatch(prefix + r"-(?:sha256-([0-9a-f]{64})|([0-9a-f]{7,40}))", release_id)
    assert match, f"release id {release_id!r} is neither commit- nor manifest-addressed"
    assert host_vars["orchestrator_gateway_release_dir"].endswith("/" + release_id)
    if match.group(1):
        digest = subprocess.run([
            sys.executable, str(ROOT / "roles/orchestrator_gateway/files/gateway-artifact.py"),
            str(ROOT), str(ROOT / "roles/orchestrator_gateway/files/gateway-requirements.lock"), "--digest",
        ], capture_output=True, text=True, check=True).stdout.strip()
        assert match.group(1) == digest, "release ID does not match exact gateway modules and dependency lock"
    else:
        sha = match.group(2)
        assert git("cat-file", "-e", sha + "^{commit}").returncode == 0, f"{sha} is not in this checkout's history"
        diff = git("diff", "--quiet", sha, "--", *GATEWAY_CODE)
        assert diff.returncode == 0, (
            f"gateway code differs from {release_id}; use a commit or content-addressed identity for the exact artifact")


def test_gateway_source_install_copies_only_files_in_the_hashed_manifest():
    tasks = yaml.safe_load((ROOT / "roles/orchestrator_gateway/tasks/main.yml").read_text(encoding="utf-8"))
    directory_task = next(task for task in tasks if task["name"] == "Create gateway source directories from the artifact manifest")
    source_task = next(task for task in tasks if task["name"] == "Install only gateway source files declared by the artifact manifest")

    assert "orchestrator_gateway_expected_manifest.stdout | from_json" in directory_task["loop"]
    assert "map('dirname')" in directory_task["loop"]
    assert source_task["ansible.builtin.copy"]["src"] == "{{ playbook_dir }}/../{{ item }}"
    assert source_task["ansible.builtin.copy"]["dest"] == "{{ orchestrator_gateway_release_dir }}/{{ item }}"
    assert "orchestrator_gateway_expected_manifest.stdout | from_json" in source_task["loop"]
    assert "__pycache__" not in source_task["loop"]
    assert "*.pyc" not in source_task["loop"]
