from __future__ import annotations

from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_strata_cli_integrity_check_runs_read_only_in_check_mode() -> None:
    tasks = yaml.safe_load(
        (REPO_ROOT / "roles/strata_worker/tasks/instance.yml").read_text(encoding="utf-8")
    )
    checksum = next(task for task in tasks if task.get("name") == "Verify the pinned Strata CLI hash")
    assertion = next(task for task in tasks if task.get("name") == "Assert the CLI hash")

    assert checksum["ansible.builtin.command"]["argv"] == [
        "sha256sum",
        "{{ strata_worker_instance.cli }}",
    ]
    assert checksum["changed_when"] is False
    assert checksum["check_mode"] is False
    assert assertion["ansible.builtin.assert"]["that"] == (
        "strata_worker_cli_hash.stdout.split()[0] == strata_worker_instance.cli_sha256"
    )


def test_strata_worker_supports_instances_and_keeps_legacy_dispatch() -> None:
    defaults = yaml.safe_load(
        (REPO_ROOT / "roles/strata_worker/defaults/main.yml").read_text(encoding="utf-8")
    )
    tasks = yaml.safe_load(
        (REPO_ROOT / "roles/strata_worker/tasks/main.yml").read_text(encoding="utf-8")
    )

    assert defaults["strata_worker_instances"] == "{{ strata_workers | default([]) }}"
    dispatch = {task["name"]: task for task in tasks}
    assert dispatch["Configure each Strata worker instance"]["ansible.builtin.include_tasks"] == {
        "file": "instance.yml",
        "apply": {"tags": ["converge", "inference", "strata", "runtime", "site", "strata_worker"]},
    }
    assert dispatch["Configure each Strata worker instance"]["loop"] == "{{ strata_worker_instances }}"
    assert dispatch["Configure each Strata worker instance"]["when"] == "strata_worker_instances | length > 0"
    assert dispatch["Configure the legacy Strata worker"]["ansible.builtin.include_tasks"]["file"] == "instance.yml"
    assert dispatch["Configure the legacy Strata worker"]["vars"]["strata_worker_instance"]["service_name"] == "{{ strata_worker_service_name }}"
    assert dispatch["Configure the legacy Strata worker"]["when"] == "strata_worker_instances | length == 0 and strata_worker_enabled | bool"


def test_strata_worker_instance_isolates_unit_paths_ports_and_engine_args() -> None:
    task_text = (REPO_ROOT / "roles/strata_worker/tasks/instance.yml").read_text(encoding="utf-8")
    template = (REPO_ROOT / "roles/strata_worker/templates/strata-worker.service.j2").read_text(
        encoding="utf-8"
    )

    assert 'strata_worker_instance.service_name' in task_text
    assert 'strata_worker_instance.config' in task_text
    assert 'strata_worker_instance.data_dir' in task_text
    assert 'strata_worker_instance.log_dir' in task_text
    assert 'strata_worker_instance.port' in task_text
    assert '{{ strata_worker_instance.cli }} serve --profile {{ strata_worker_instance.config }} --host {{ strata_worker_instance.host }} --port {{ strata_worker_instance.port }}' in template

    tasks = yaml.safe_load(task_text)
    api_check = next(task for task in tasks if task.get("name") == "Check the Strata API after bounded startup")
    assert api_check["until"] == "strata_worker_ready.rc == 0"
    assert api_check["retries"] == 7 and api_check["delay"] == 10
    assert api_check["ansible.builtin.shell"].count("curl -sf -m 5") == 1
