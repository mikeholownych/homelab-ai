from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_gateway_role_repairs_existing_http_error_database_ownership():
    tasks = yaml.safe_load((ROOT / "roles/orchestrator_gateway/tasks/main.yml").read_text())
    stat_index = next(
        index for index, task in enumerate(tasks)
        if task.get("name") == "Check for an existing HTTP error counter database"
    )
    repair_index = next(
        index for index, task in enumerate(tasks)
        if task.get("name") == "Set ownership on the existing HTTP error counter database"
    )

    assert stat_index < repair_index
    assert tasks[stat_index]["ansible.builtin.stat"]["path"] == "/var/log/local-ai/failures/http-errors.sqlite"
    repair = tasks[repair_index]
    assert repair["ansible.builtin.file"] == {
        "path": "/var/log/local-ai/failures/http-errors.sqlite",
        "state": "file",
        "owner": "{{ orchestrator_gateway_user }}",
        "group": "{{ orchestrator_gateway_group }}",
        "mode": "0640",
    }
    assert "orchestrator_gateway_error_database.stat.exists" in repair["when"]


def test_gateway_role_allows_service_to_traverse_shared_log_root():
    tasks = yaml.safe_load((ROOT / "roles/orchestrator_gateway/tasks/main.yml").read_text())
    task = next(
        task for task in tasks
        if task.get("name") == "Allow gateway traversal of the shared local-ai log root"
    )

    assert task["ansible.builtin.file"] == {
        "path": "/var/log/local-ai",
        "state": "directory",
        "mode": "0751",
    }
