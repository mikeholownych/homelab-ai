"""Exercise two separate controller processes with simulated R5 HTTP replies."""

import base64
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
    for task in tasks:
        for step in task.get("block", []):
            if "ansible.builtin.command" in step:
                # Exercise real state transitions as the local file owner.
                argv = step["ansible.builtin.command"]["argv"][4:]
                argv[2] = argv[2].replace("playbook_dir", "fixture_playbook_dir")
                step["ansible.builtin.command"]["argv"] = argv
    (tmp_path / "r5_drain.yml").write_text(yaml.safe_dump(tasks))
    worker = {"status": "healthy", "last_check_timestamp": "2026-12-15T00:00:00+00:00"}
    variables = {
        "fixture_playbook_dir": str(ROOT / "playbooks"),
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
    baseline = {"drained": {"lead": 42}, "drain_revisions": {"lead": 1}}
    dual = {
        "drained": {"lead": 42, "test": 42},
        "drain_revisions": {"lead": 1, "test": 1},
    }
    state = tmp_path / "gateway-state.json"
    variables["orchestrator_gateway_state_dir"] = str(tmp_path)
    variables["orchestrator_gateway_r5_state"] = {
        "content": base64.b64encode(json.dumps(baseline).encode()).decode()
    }
    variables["orchestrator_gateway_workers"] = [{"worker_id": "test"}]
    for phase in ("prepare", "commit"):
        play["tasks"].append(
            {
                "ansible.builtin.include_tasks": "barrier.yml",
                "vars": {"candidate_barrier_phase": phase},
                "when": f"candidate_state == 'present' and ('{phase}' == 'prepare' or not stop_early | default(false))",
            }
        )
    path.write_text(yaml.safe_dump([play]))
    code, log = run("present", candidate_destination="test", stop_early=True)
    assert code == 0, log
    prepared = receipt.read_bytes()
    state.write_text(json.dumps(baseline))
    code, log = run("absent")
    assert code == 0, log
    assert state.read_text() == json.dumps(baseline)
    receipt.write_bytes(prepared)
    state.write_text(json.dumps(dual))
    code, log = run("absent")
    assert code == 0, log
    assert json.loads(state.read_text())["drained"] == {"lead": 42}
    receipt.write_bytes(prepared)
    changed = {**dual, "drain_revisions": {"lead": 1, "test": 3}}
    state.write_text(json.dumps(changed))
    assert run("absent")[0] != 0
    assert json.loads(state.read_text()) == changed
    state.write_text(json.dumps(dual))
    code, log = run("present", candidate_destination="test")
    assert code == 0, log
    workers = variables["proof"]["workers"]
    workers["test"] = workers.pop("lead")
    workers["test"]["last_check_timestamp"] = "2026-12-15T00:01:00+00:00"
    committed = receipt.read_bytes()
    receipt.write_bytes(prepared)
    path.write_text(yaml.safe_dump([play]))
    code, log = run("absent", expected_worker="test")
    assert code == 0, log
    assert json.loads(state.read_text())["drained"] == {"test": 42}
    receipt.write_bytes(committed)
    code, log = run("absent", expected_worker="test")
    assert code == 0, log
    assert run("absent", expected_worker="test", live_release="wrong")[0] != 0
