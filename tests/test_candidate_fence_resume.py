"""Exercise two separate controller processes with simulated R5 HTTP replies."""

import json
import shutil
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_resume_completed_fence(tmp_path):
    shutil.copy(ROOT / "tasks/candidate_fence.yml", tmp_path)
    (tmp_path / "ansible-admin.token").write_text("synthetic-secret")
    tasks = yaml.safe_load((ROOT / "tasks/r5_drain.yml").read_text())
    for task in tasks:
        if "ansible.builtin.uri" not in task:
            continue
        key = task["register"]
        when = task.get("when", True)
        if key == "r5_closed":
            value = {"results": [{"json": {"since": 42}}]}
            when = f"({when}) and candidate_state == 'present'"
        else:
            value = {
                "status": 200,
                "json": "{{ initial if candidate_state == 'present' else proof }}"
                if key == "r5_initial"
                else "{{ proof }}",
            }
        task.clear()
        task.update({"ansible.builtin.set_fact": {key: value}, "when": when})
    (tmp_path / "r5_drain.yml").write_text(yaml.safe_dump(tasks))
    worker = {"status": "healthy", "last_check_timestamp": "2026-12-15T00:00:00+00:00"}
    variables = {
        "candidate": "fixture",
        "candidate_run_id": "a" * 32,
        "candidate_evidence_root": str(tmp_path),
        "orchestrator_gateway_clients_dir": str(tmp_path),
        "orchestrator_gateway_remote_host": "localhost",
        "orchestrator_gateway_release_id": "fixture-release",
        "candidate_destination": "lead",
        "_candidate_profile": {
            "replaces_gateway_worker_id": "lead",
            "gateway_worker": {"worker_id": "test"},
        },
        "_candidate_production": {
            "orchestrator_gateway_workers": [{"worker_id": "lead"}]
        },
        "initial": {"workers": {"lead": {**worker, "drain": {"state": "active"}}}},
        "proof": {
            "release_id": "{{ live_release | default('fixture-release') }}",
            "scheduler": {"active_work": 0, "queued_work": 0},
            "workers": {
                "lead": {
                    **worker,
                    "drain": {
                        "state": "drained",
                        "since": "{{ stamp | int }}",
                        "inflight": 0,
                    },
                }
            },
        },
    }
    play = {
        "hosts": "localhost",
        "gather_facts": False,
        "become": False,
        "vars": variables,
        "tasks": [
            {"ansible.builtin.include_tasks": "candidate_fence.yml"},
            {
                "ansible.builtin.assert": {
                    "that": [
                        "r5_owned == {expected_worker | default('lead'): 42}",
                        "r5_before[expected_worker | default('lead')] == initial.workers.lead.last_check_timestamp",
                    ]
                }
            },
        ],
    }
    path = tmp_path / "play.yml"
    path.write_text(yaml.safe_dump([play]))

    def run(state, stamp=42, **extra):
        result = subprocess.run(
            [
                "ansible-playbook",
                "-i",
                "localhost,",
                "-c",
                "local",
                str(path),
                "-e",
                json.dumps(dict(candidate_state=state, stamp=stamp, **extra)),
            ],
            check=False,
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return result.returncode, result.stdout + result.stderr

    code, log = run("present")
    assert code == 0, log
    code, log = run("absent")
    assert code == 0, log
    receipt = tmp_path / "fence-localhost.json"
    assert receipt.stat().st_mode & 0o777 == 0o600
    assert "synthetic-secret" not in receipt.read_text()
    assert run("absent", 43)[0] != 0
    assert run("absent", candidate_run_id="b" * 32)[0] != 0

    # Replace only remote HTTP and state mutation. Inspect the actual controller
    # receipt at the point the gateway would retire the outgoing drain.
    barrier = yaml.safe_load((ROOT / "tasks/r5_candidate_barrier.yml").read_text())
    for task in barrier:
        if "ansible.builtin.uri" in task:
            task.clear()
            task.update(
                {
                    "ansible.builtin.assert": {
                        "that": ["candidate_next_owned == {'test': 42}"]
                    }
                }
            )
        elif "ansible.builtin.command" in task:
            task.clear()
            task.update(
                {
                    "ansible.builtin.assert": {
                        "that": [
                            (
                                "(lookup('file', candidate_fence_file) | from_json).owned == "
                                "({'lead': 42} if candidate_barrier_phase == 'prepare' else {'test': 42})"
                            )
                        ]
                    }
                }
            )
    (tmp_path / "barrier.yml").write_text(yaml.safe_dump(barrier))
    variables["orchestrator_gateway_workers"] = [{"worker_id": "test"}]
    for phase in ("prepare", "commit"):
        play["tasks"].append(
            {
                "ansible.builtin.include_tasks": "barrier.yml",
                "vars": {"candidate_barrier_phase": phase},
                "when": "candidate_state == 'present'",
            }
        )
    path.write_text(yaml.safe_dump([play]))
    code, log = run("present", candidate_destination="test")
    assert code == 0, log
    workers = variables["proof"]["workers"]
    workers["test"] = workers.pop("lead")
    path.write_text(yaml.safe_dump([play]))
    code, log = run("absent", expected_worker="test")
    assert code == 0, log
    assert run("absent", expected_worker="test", live_release="wrong")[0] != 0
