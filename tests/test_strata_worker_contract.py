from __future__ import annotations

from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_strata_cli_integrity_check_runs_read_only_in_check_mode() -> None:
    tasks = yaml.safe_load(
        (REPO_ROOT / "roles/strata_worker/tasks/main.yml").read_text(encoding="utf-8")
    )
    checksum = next(task for task in tasks if task.get("name") == "Verify the pinned Strata CLI hash")
    assertion = next(task for task in tasks if task.get("name") == "Assert the CLI hash")

    assert checksum["ansible.builtin.command"]["argv"] == ["sha256sum", "{{ strata_worker_cli }}"]
    assert checksum["changed_when"] is False
    assert checksum["check_mode"] is False
    assert assertion["ansible.builtin.assert"]["that"] == (
        "strata_worker_cli_hash.stdout.split()[0] == strata_worker_cli_sha256"
    )
