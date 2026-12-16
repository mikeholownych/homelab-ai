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
    (tmp_path / "r5_candidate_close.yml").write_text(
        yaml.safe_dump(
            [{"ansible.builtin.set_fact": {"r5_checkpoint": {"owned": {"lead": 42}}}}]
        )
    )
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
        "initial": {
            "release_id": "fixture-release",
            "workers": {"lead": {**worker, "drain": {"state": "active"}}},
        },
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


def test_partial_drain_only_resumes_confirmed_workers(tmp_path):
    import pytest

    from filter_plugins import r5

    identity = {"run": "a" * 32, "release": "fixture"}
    saved = {"identity": identity, "targets": ["lead", "deep"], "owned": {"lead": 42}}
    workers = {
        "lead": {"status": "healthy", "drain": {"state": "drained", "since": 42}},
        "deep": {"status": "healthy", "drain": {"state": "active"}},
    }
    view = {"status": 200, "json": {"workers": workers, "release_id": "fixture"}}
    assert r5.r5_pending_drains(saved, identity, view) == ["deep"]
    for bad in ({"run": "wrong"}, {"release": "wrong"}):
        with pytest.raises(ValueError):
            r5.r5_pending_drains(saved, {**identity, **bad}, view)
    for bad in ({"state": "active"}, {"state": "drained", "since": 43}):
        with pytest.raises(ValueError):
            r5.r5_pending_drains(
                saved,
                identity,
                {
                    **view,
                    "json": {
                        **view["json"],
                        "workers": {
                            **workers,
                            "lead": {"status": "healthy", "drain": bad},
                        },
                    },
                },
            )
    workers["deep"]["drain"] = {"state": "drained", "since": 45}
    with pytest.raises(ValueError):
        r5.r5_pending_drains(saved, identity, view)


def test_checkpoint_survives_second_worker_failure(tmp_path):
    (tmp_path / "ansible-admin.token").write_text("fixture")
    receipt = tmp_path / "receipt.json"
    stamp = "2026-12-15T00:00:00+00:00"
    active = {
        "status": "healthy",
        "last_check_timestamp": stamp,
        "drain": {"state": "active"},
    }
    drained = {**active, "drain": {"state": "drained", "since": 42, "inflight": 0}}
    initial = {"release_id": "fixture", "workers": {"lead": active, "deep": active}}
    proof = {
        "release_id": "fixture",
        "workers": {"lead": drained, "deep": drained},
        "scheduler": {"active_work": 0, "queued_work": 0},
    }
    variables = {
        "candidate_fence_file": str(receipt),
        "candidate_fence_identity": {"run": "a" * 32, "release": "fixture"},
        "orchestrator_gateway_clients_dir": str(tmp_path),
        "orchestrator_gateway_remote_host": "localhost",
        "r5_gateway": True,
        "r5_allowed_memberships": [["deep", "lead"]],
        "r5_candidate_recovery": "{{ resume }}",
        "initial": initial,
        "proof": proof,
    }
    for name in ("r5_drain.yml", "r5_candidate_close.yml"):
        source = ROOT / "tasks" / name
        if not source.exists():
            continue
        tasks = yaml.safe_load(source.read_text())
        for task in tasks:
            if "ansible.builtin.uri" not in task:
                continue
            key = task["register"]
            if key in {"r5_initial", "r5_proof"}:
                task.pop("ansible.builtin.uri")
                task["ansible.builtin.set_fact"] = {
                    key: {
                        "status": 200,
                        "json": "{{ initial }}"
                        if key == "r5_initial"
                        else "{{ proof }}",
                    }
                }
                for field in (
                    "until",
                    "register",
                    "delegate_to",
                    "retries",
                    "delay",
                    "no_log",
                ):
                    task.pop(field, None)
            else:
                # Fail on the second POST. Any repeated lead POST also fails.
                task.pop("ansible.builtin.uri")
                task.pop("register")
                for field in ("delegate_to", "retries", "delay", "no_log"):
                    task.pop(field, None)
                task["ansible.builtin.set_fact"] = {
                    key: {
                        "status": 200,
                        "json": {
                            "worker_id": "{{ item }}",
                            "created": True,
                            "since": 42,
                            "status": "drained",
                        },
                    }
                }
                task["failed_when"] = "(item == 'deep') != resume"
        (tmp_path / name).write_text(yaml.safe_dump(tasks, sort_keys=False))
    path = tmp_path / "play.yml"

    def run(resume, include="r5_drain.yml"):
        play = {
            "hosts": "localhost",
            "gather_facts": False,
            "become": False,
            "vars": {**variables, "resume": resume},
            "tasks": [
                {"ansible.builtin.include_tasks": include},
                {
                    "ansible.builtin.assert": {
                        "that": ["r5_owned == {'lead': 42, 'deep': 42}"]
                    }
                },
            ],
        }
        path.write_text(yaml.safe_dump([play], sort_keys=False))
        return subprocess.run(
            ["ansible-playbook", "-i", "localhost,", "-c", "local", str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=40,
        )

    result = run(False)
    assert result.returncode and "deep" in result.stdout, result.stdout
    assert receipt.exists(), result.stdout
    assert json.loads(receipt.read_text())["owned"] == {"lead": 42}
    initial["workers"]["lead"] = drained
    result = run(True)
    assert result.returncode == 0, result.stdout

    # Rescue in the same present play retains the previous barrier facts.
    fence = yaml.safe_load((ROOT / "tasks/candidate_fence.yml").read_text())
    for task in fence:
        if "ansible.builtin.uri" in task:
            del task["ansible.builtin.uri"]
            when = task["when"]
            task.clear()
            task.update({"when": when, "ansible.builtin.fail": {"msg": "stale fence path"}})
    (tmp_path / "candidate_fence.yml").write_text(yaml.safe_dump(fence))
    del variables["r5_candidate_recovery"]
    variables.update(
        candidate_state="present",
        candidate_destination="lead",
        orchestrator_gateway_candidate_fenced=True,
        _candidate_profile={
            "replaces_gateway_worker_id": "lead",
            "gateway_worker": {"worker_id": "test"},
        },
        _candidate_production={
            "orchestrator_gateway_workers": [{"worker_id": "lead"}, {"worker_id": "deep"}]
        },
    )
    saved = {
        "identity": variables["candidate_fence_identity"],
        "targets": ["lead", "deep"],
        "owned": {"lead": 42, "deep": 41},
        "readmitting": True,
    }
    receipt.write_text(json.dumps(saved))
    result = run(True, "candidate_fence.yml")
    assert result.returncode == 0, result.stdout
    assert json.loads(receipt.read_text())["owned"] == {"lead": 42, "deep": 42}
    saved["owned"]["lead"] = 43
    receipt.write_text(json.dumps(saved))
    result = run(True, "candidate_fence.yml")
    assert result.returncode != 0 and "changed drain ownership" in result.stdout
    assert json.loads(receipt.read_text()) == saved
