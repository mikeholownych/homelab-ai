from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from jinja2 import Environment
from ansible.plugins.filter.core import to_bool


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
    env = Environment()
    env.filters["bool"] = to_bool
    active = env.compile_expression(dispatch["Configure each Strata worker instance"]["when"])
    for enabled, instance, expected in [
        (True, {}, True), (True, {"enabled": False}, False), (False, {}, False),
        (True, {"state": "absent"}, False), (True, {"state": "stopped"}, False),
    ]:
        assert active(strata_worker_instances=[instance], strata_worker_instance=instance,
                      strata_worker_enabled=enabled) is expected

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
    delay = Environment().from_string(str(api_check["delay"]))
    for seconds in (900, 905, 60):
        span = api_check["retries"] * int(delay.render(strata_worker_instance={"start_timeout": seconds}))
        assert seconds <= span < seconds + 8
        assert api_check["retries"] <= 7
    assert api_check["ansible.builtin.shell"].count("curl -q -sf -m 5") == 1


def test_strata_artifacts_are_only_previewed_before_drain() -> None:
    tasks = yaml.safe_load((REPO_ROOT / "roles/strata_worker/tasks/instance.yml").read_text())
    fence = next(i for i, task in enumerate(tasks) if task["name"].startswith("Fence Strata"))
    decision = next(t["ansible.builtin.set_fact"]["strata_worker_changed"] for t in tasks
                    if "strata_worker_changed" in t.get("ansible.builtin.set_fact", {}))
    previews = []
    installs = []
    for i, task in enumerate(tasks):
        for module in ("ansible.builtin.copy", "ansible.builtin.template"):
            if module in task:
                if i < fence:
                    assert task.get("check_mode") is True
                    assert task["register"] + ".changed" in decision
                    previews.append(task[module])
                else:
                    assert "check_mode" not in task
                    installs.append(task[module])
    assert len(previews) == 3
    assert previews == installs


@pytest.mark.parametrize("interrupt", [False, True], ids=["failed-drain", "interrupted-after-install"])
def test_strata_transition_recovery(tmp_path, interrupt):
    import os
    import subprocess
    import sys

    role = REPO_ROOT / "roles/strata_worker"
    tasks = yaml.safe_load((role / "tasks/instance.yml").read_text())
    first = next(i for i, task in enumerate(tasks) if task.get("ansible.builtin.copy", {}).get("src") == "{{ strata_worker_instance.config_source }}")
    end = next(i for i, task in enumerate(tasks) if task["name"] == "Stop and disable the superseded engine")
    steps = tasks[first:end]
    instance = dict(config_source=str(tmp_path / "new-config"), config=str(tmp_path / "config"),
                    data_dir=str(tmp_path), log_dir=str(tmp_path), service_name="fixture.service", cli="/fixture",
                    host="127.0.0.1", port=8001)
    installed = [tmp_path / name for name in ("config", "expert-profile-coder.bin", "fixture.service")]
    for path in installed:
        path.write_text("original")
    (tmp_path / "new-config").write_text("updated")
    (tmp_path / "new-profile").write_text("updated")
    for task in steps:
        if "ansible.builtin.service_facts" in task:
            del task["ansible.builtin.service_facts"]
            task["ansible.builtin.set_fact"] = {
                "ansible_facts": {"services": {"fixture.service": {"state": "running"}}}}
        elif "ansible.builtin.include_tasks" in task:
            del task["ansible.builtin.include_tasks"]
            if interrupt:
                task["ansible.builtin.set_fact"] = {"fixture_fenced": True}
            else:
                task["ansible.builtin.fail"] = {"msg": "fixture drain failed"}
        elif "ansible.builtin.template" in task:
            task["ansible.builtin.template"].update(
                src=str(role / "templates/strata-worker.service.j2"), dest=str(installed[2]))
        elif "ansible.builtin.copy" in task:
            args = task["ansible.builtin.copy"]
            if args["src"] == "expert-profile-coder.bin":
                args["src"] = str(tmp_path / "new-profile")
        for module in ("ansible.builtin.copy", "ansible.builtin.template"):
            if module in task:
                task[module].pop("owner", None)
                task[module].pop("group", None)

    if interrupt:
        start = next(t for t in tasks if t["name"] == "Start the Strata worker")
        state = start["ansible.builtin.systemd"]["state"]
        clear = [t for t in tasks if t["name"].startswith("Clear pending")]
        ready = next(i for i, t in enumerate(tasks) if t.get("register") == "strata_worker_ready")
        assert all(tasks.index(t) > ready for t in clear)
        steps = steps + [{"ansible.builtin.set_fact": {"fixture_fenced": False}}] + steps + [
            {"ansible.builtin.set_fact": {"fixture_state": state}},
            {"ansible.builtin.assert": {"that": [
                "not strata_worker_config_preview.changed", "not strata_worker_profile_preview.changed",
                "not strata_worker_unit_preview.changed", "fixture_fenced", "fixture_state == 'restarted'"]}},
        ] + clear

    play = tmp_path / "play.yml"
    play.write_text(yaml.safe_dump([{
        "hosts": "ai-5820-01", "connection": "local", "become": False, "gather_facts": False,
        "vars": {"ansible_python_interpreter": sys.executable, "strata_worker_instance": instance},
        "tasks": steps,
    }]))
    run = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "ai-5820-01,", str(play)],
                         cwd=tmp_path, env=dict(os.environ, ANSIBLE_BECOME="false", ANSIBLE_CACHE_PLUGIN="memory"),
                         text=True, capture_output=True, timeout=60)
    if interrupt:
        assert run.returncode == 0, run.stdout + run.stderr
        assert not (tmp_path / "config.restart-pending").exists()
        return
    assert run.returncode != 0 and "fixture drain failed" in run.stdout, run.stdout + run.stderr
    assert all(path.read_text() == "original" for path in installed)


def test_strata_readiness_matches_installed_profile():
    import json
    import os
    import subprocess
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from ansible.plugins.filter.core import FilterModule

    role = REPO_ROOT / "roles/strata_worker"
    tasks = yaml.safe_load((role / "tasks/instance.yml").read_text())
    probe = next(t for t in tasks if t["name"].startswith("Check the Strata API"))
    profile = role / "files/ai-5820-01-iq1_m-64k.json"
    model = json.loads(profile.read_text())["model_name"]
    valid = json.dumps({"data": [{"id": model}]}).encode()
    env = Environment()
    env.filters.update(FilterModule().filters())

    paths: list[str] = []

    class Models(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            if self.path != "/v1/models":
                # An inherited proxy can serve a cached match for a stale worker.
                self.send_response(200)
                self.end_headers()
                self.wfile.write(valid)
                return
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/other")
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Models) as server:
        instance = dict(host="127.0.0.1", port=server.server_port, config=str(profile))
        script = env.from_string(probe["ansible.builtin.shell"]).render(strata_worker_instance=instance)
        proxy = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            for status, body, ready in [(200, valid, True), (302, valid, False), (200, b"invalid", False),
                                        (200, b'{"data":[]}', False), (200, b'{"data":[{"id":"stale"}]}', False)]:
                paths.clear()
                run = subprocess.run(["bash", "-c", "id() { return 1; }\n" + script],
                                     env=dict(os.environ, NO_PROXY="", no_proxy="",
                                              http_proxy=proxy, HTTP_PROXY=proxy),
                                     timeout=7, capture_output=True)
                assert paths == ["/v1/models"], (status, body, run.stderr)
                assert (run.returncode == 0) == ready, (status, body, run.stderr)
        finally:
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


def test_strata_model_digest_verification_fails_closed(tmp_path) -> None:
    import hashlib
    import json
    import os
    import subprocess
    import sys

    role = REPO_ROOT / "roles/strata_worker"
    tasks = yaml.safe_load((role / "tasks/instance.yml").read_text())
    start = next(
        i for i, task in enumerate(tasks)
        if task.get("name", "").startswith("Load the Strata profile for model artifact digest")
    )
    end = next(i for i, task in enumerate(tasks) if task.get("name") == "Create Strata directories")
    checks = tasks[start:end]
    assert any(task.get("name", "").startswith("Require every Strata model shard") for task in checks)

    fake_role = tmp_path / "role"
    (fake_role / "files").mkdir(parents=True)
    shards = [tmp_path / "shard-1.gguf", tmp_path / "shard-2.gguf"]
    for index, shard in enumerate(shards):
        shard.write_bytes(f"strata-shard-{index}".encode())
    digests = [hashlib.sha256(shard.read_bytes()).hexdigest() for shard in shards]
    config = {"artifact_paths": [str(shard) for shard in shards], "artifact_file_sha256": digests}
    config_path = fake_role / "files" / "profile.json"
    config_path.write_text(json.dumps(config))

    def run() -> subprocess.CompletedProcess[str]:
        play = dict(
            hosts="localhost",
            connection="local",
            gather_facts=False,
            tasks=checks,
            vars=dict(
                ansible_python_interpreter=sys.executable,
                role_path=str(fake_role),
                strata_worker_instance={"config_source": "profile.json"},
            ),
        )
        playbook = tmp_path / "digest.yml"
        playbook.write_text(yaml.safe_dump([play]))
        return subprocess.run(
            [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(playbook)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"},
        )

    assert run().returncode == 0
    config["artifact_file_sha256"] = [digests[0], "0" * 64]
    config_path.write_text(json.dumps(config))
    mismatch = run()
    assert mismatch.returncode != 0 and "Fail-closed model artifact digest check for Strata" in mismatch.stdout
    config_path.unlink()
    shards[1].unlink()
    config_path.write_text(json.dumps({"artifact_paths": [str(shards[0]), str(shards[1])],
                                       "artifact_file_sha256": digests}))
    missing = run()
    assert missing.returncode != 0 and "Fail-closed model artifact digest check for Strata" in missing.stdout


def test_strata_route_matches_profile_before_transition():
    import json

    role = REPO_ROOT / "roles/strata_worker"
    tasks = yaml.safe_load((role / "tasks/instance.yml").read_text())
    checks = tasks[1]["ansible.builtin.assert"]["that"]
    expression = Environment().compile_expression(next(c for c in checks if "model_id" in c))
    inventory = yaml.safe_load((REPO_ROOT / "inventory/production/host_vars/ai-5820-01.yml").read_text())
    profile = json.loads((role / "files" / inventory["strata_worker_config_source"]).read_text())
    routes = [w for w in inventory["orchestrator_gateway_workers"] if w["worker_id"] == "b0-live-strata-deep-worker"]
    assert expression(strata_worker_routes=routes, strata_worker_profile=profile)
    assert not expression(strata_worker_routes=routes, strata_worker_profile=dict(profile, model_name="stale"))
