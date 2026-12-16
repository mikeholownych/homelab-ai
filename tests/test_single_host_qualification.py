"""Qualification must not issue a pass when observations are missing or degraded."""
import copy

import pytest

from evaluations.qualify_single_host import percentile, scrub, summarize


def observations():
    return [{'status': 200, 'ready': True, 'seconds': .05, 'memory': 32 * 1024**2,
             'pid': 12, 'fds': 20, 'tasks': 5} for _ in range(120)]


def test_clean_measurements_pass_and_report_nearest_rank_tail():
    result = summarize(observations())
    assert result['passed']
    assert result['measurements']['health_samples'] == 120
    assert percentile([1, 2, 3, 4], .95) == 4
    assert percentile([], .99) is None


@pytest.mark.parametrize('failure', ['health_error', 'not_ready', 'slow_health', 'memory_growth',
                                     'memory_limit', 'process_change', 'fds', 'tasks', 'missing_resources'])
def test_failed_observation_cannot_be_qualified(failure):
    samples = observations()
    if failure == 'health_error':
        samples[-1]['status'] = 503
    elif failure == 'not_ready':
        samples[-1]['ready'] = False
    elif failure == 'slow_health':
        for sample in samples[-3:]:
            sample['seconds'] = .5
    elif failure in ('memory_growth', 'memory_limit'):
        for sample in samples[-40:]:
            sample['memory'] = (60 if failure == 'memory_growth' else 600) * 1024**2
    elif failure == 'process_change':
        samples[-1]['pid'] = 13
    elif failure in ('fds', 'tasks'):
        samples[-1][failure] = 100
    else:
        for sample in samples:
            for key in ('memory', 'pid', 'fds', 'tasks'):
                del sample[key]
    assert not summarize(samples)['passed']


def test_no_or_insufficient_samples_fail():
    assert not summarize([])['passed']
    assert not summarize(observations()[:3])['passed']


def test_receipt_scrubs_generated_content_and_keeps_usage():
    original = {'status': 200, 'body': {'choices': [{'message': {'content': 'PRIVATE'}}],
                                      'usage': {'total_tokens': 4}},
                'events': [{'choices': [{'delta': {'content': 'PRIVATE'}}]}]}
    before = copy.deepcopy(original)
    result = scrub(original)
    assert 'body' not in result and 'events' not in result
    assert 'PRIVATE' not in str(result)
    assert result['usage']['total_tokens'] == 4
    assert original == before


def test_http_error_retains_health_payload_in_memory_but_scrubs_receipt(monkeypatch):
    import io
    import ssl
    import urllib.error
    import urllib.request
    from evaluations.qualify_single_host import Probe

    monkeypatch.setattr(ssl, 'create_default_context', lambda **kwargs: None)
    body = io.BytesIO(b'{"status":"degraded","ready":true}')
    def fail(*args, **kwargs):
        assert any(k.lower() == 'x-request-id' for k, v in args[0].header_items())
        raise urllib.error.HTTPError('https://fixture/health', 503, 'degraded', {'X-Request-ID': 'fixture-id'}, body)
    monkeypatch.setattr(urllib.request, 'urlopen', fail)
    probe = Probe('https://fixture', 'fixture-ca', {'operator': 'fixture-token'}, 'fixture')
    result = probe.request('/health')
    assert result['status'] == 503
    assert result['request_id'] and result['response_request_id'] == 'fixture-id'
    assert result['body'] == {'status': 'degraded', 'ready': True}
    assert 'body' not in scrub(result)
    assert body.closed


@pytest.fixture
def worker_tasks():
    from pathlib import Path
    import yaml

    path = Path(__file__).resolve().parents[1] / "roles/inference_service/tasks/main.yml"
    return {task["name"]: task for task in yaml.safe_load(path.read_text())}


def test_worker_rotation_restart_set(worker_tasks, tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys
    import yaml

    read = worker_tasks["Read worker API credentials"]
    validate = worker_tasks.get("Require nonempty worker credentials before changing services")
    render = worker_tasks["Render worker environment files"]
    record = next(t for t in worker_tasks.values() if "ansible.builtin.set_fact" in t)
    start = worker_tasks["Start inference workers"]["ansible.builtin.systemd"]
    stages = list(worker_tasks.values())
    rotate = stages[stages.index(read):stages.index(render) + 1]
    assert all(task["no_log"] for task in rotate)
    inspect_pending = stages[stages.index(worker_tasks["Install inference worker units"]) + 1:stages.index(record)]
    clear = stages[stages.index(worker_tasks["Start inference workers"]) + 1:]
    clear = [task for task in clear if task["name"].startswith("Clear pending")]
    source = tmp_path / "fixture-key"
    source.write_text("new\n")
    workers = [{"name": n, "worker_id": n, "env_file": str(tmp_path / n), "api_key_env": "KEY"}
               for n in ("rotated", "unchanged", "unit")]
    for worker in workers:
        worker["api_key_source"] = str(source)
        Path(worker["env_file"]).write_text("KEY=old\n" if worker["name"] == "rotated" else "KEY=new\n")
        Path(worker["env_file"]).chmod(0o600)
    for task in rotate:
        if "ansible.builtin.copy" in task:
            task["ansible.builtin.copy"].pop("owner", None)
            task["ansible.builtin.copy"].pop("group", None)
    play = {"hosts": "localhost", "connection": "local", "become": False, "gather_facts": False,
            "vars": {"inference_service_enabled": True, "ansible_python_interpreter": sys.executable,
                     "inference_service_workers": workers,
                     "inference_service_units": {"results": [{"item": w, "changed": w["name"] == "unit"}
                                                               for w in workers]}},
            "tasks": [*rotate, *inspect_pending, record, {"ansible.builtin.assert": {
                "that": ["inference_service_changed | sort == ['rotated', 'unit']"]}}]}
    fixture = tmp_path / "rotation.yml"
    fixture.write_text(yaml.safe_dump([play]))
    cmd = [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(fixture)]
    run = subprocess.run(cmd, cwd=tmp_path, env=dict(os.environ, ANSIBLE_BECOME="false"),
                         text=True, capture_output=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
    from jinja2 import Environment, StrictUndefined

    state = Environment(undefined=StrictUndefined).from_string(start["state"])
    assert [state.render(item=w, inference_service_changed=["rotated", "unit"]) for w in workers] == [
        "restarted", "started", "restarted"
    ]
    for worker in workers:
        assert Path(worker["env_file"]).read_text() == "KEY=new\n"
    # Simulate an interrupted run with the environment already written.
    for row in play["vars"]["inference_service_units"]["results"]:
        row["changed"] = False
    for expected in (["rotated"], []):
        play["tasks"] = [*rotate, *inspect_pending, record, {"ansible.builtin.assert": {
            "that": [f"inference_service_changed == {expected}"]}}, *clear]
        fixture.write_text(yaml.safe_dump([play]))
        run = subprocess.run(cmd, cwd=tmp_path, env=dict(os.environ, ANSIBLE_BECOME="false"),
                             text=True, capture_output=True, timeout=40)
        assert run.returncode == 0, run.stdout + run.stderr
    assert validate is not None
    for missing in (False, True):
        if missing:
            source.unlink()
        else:
            source.write_text("  \n")
        run = subprocess.run(cmd, cwd=tmp_path, env=dict(os.environ, ANSIBLE_BECOME="false"),
                             text=True, capture_output=True, timeout=30)
        assert run.returncode != 0
        assert (read if missing else validate)["name"] in run.stdout
        assert render["name"] not in run.stdout
        for worker in workers:
            assert Path(worker["env_file"]).read_text() == "KEY=new\n"


@pytest.mark.parametrize("body,ready", [
    ('{"data":[{"id":"other"},{"id":"expected"}]}', True),
    ('{"data":[{"id":"expected-v2"}]}', False),
    ('{"data":[]}', False), ('{"data":[{"name":"expected"}]}', False), ("invalid", False),
])
@pytest.mark.parametrize("authenticated", [True, False])
def test_worker_probe_requires_exact_id(worker_tasks, body, ready, tmp_path, authenticated):
    import os
    import subprocess
    from jinja2 import Environment, StrictUndefined
    from ansible.plugins.filter.core import FilterModule

    task = next(t for name, t in worker_tasks.items() if name.startswith("Wait for the worker API"))
    env = Environment(undefined=StrictUndefined)
    env.filters.update(FilterModule().filters())
    worker = {"host": "127.0.0.1", "port": 9999, "command": ["serve", "--served-model-name", "expected"]}
    if authenticated:
        key_file = tmp_path / "fixture key"
        key_file.write_text("KEY=fixture\n")
        worker.update(api_key_env="KEY", env_file=str(key_file), model_id="expected", command=["serve"])
    script = env.from_string(task["ansible.builtin.shell"]).render(item=worker)
    stub = 'id() { return 1; }\ncurl() { printf "%s\\n200" "$REPLY_BODY"; }\n'
    if authenticated:
        stub += 'curl() { grep -qx "Authorization: Bearer fixture" && printf "%s\\n200" "$REPLY_BODY"; }\n'
    run = subprocess.run(["/bin/bash", "-c", stub + script], cwd=tmp_path, timeout=5,
                         env=dict(os.environ, REPLY_BODY=body), capture_output=True)
    assert (run.returncode == 0) == ready


@pytest.mark.parametrize("worker,required", [({}, True), ({"wait": True}, True), ({"wait": False}, False)])
def test_worker_probe_respects_wait_opt_out(worker_tasks, worker, required):
    from jinja2 import Environment, StrictUndefined

    probe = next(task for task in worker_tasks.values() if task["name"].startswith("Wait for the worker API"))
    env = Environment(undefined=StrictUndefined)
    env.filters["bool"] = bool
    assert all(env.compile_expression(expr)(item=worker, inference_service_enabled=True)
               for expr in probe["when"]) == required


def test_retirement_propagates_stop_failure(worker_tasks):
    stop = worker_tasks["Stop and disable superseded engines before the new owner starts"]
    assert "failed_when" not in stop and not stop.get("ignore_errors")
    assert list(worker_tasks).index(stop["name"]) < list(worker_tasks).index("Remove superseded unit files")


@pytest.mark.parametrize("load,active,required", [
    ("not-found", "inactive", False), ("not-found", "active", True),
    ("loaded", "inactive", True), ("loaded", "active", True),
])
def test_retirement_skips_only_absent_inactive_units(worker_tasks, load, active, required):
    from jinja2 import Environment, StrictUndefined

    inspect = worker_tasks["Inspect superseded engines before retirement"]
    stop = worker_tasks["Stop and disable superseded engines before the new owner starts"]
    assert "failed_when" not in inspect and not inspect.get("ignore_errors")
    env = Environment(undefined=StrictUndefined)
    env.filters["bool"] = bool
    item = {"stdout_lines": [f"LoadState={load}", f"ActiveState={active}"]}
    assert all(env.compile_expression(expr)(item=item, inference_service_enabled=True)
               for expr in stop["when"]) == required


@pytest.mark.parametrize("duration", [119, 120, 900, 3005, 3006, 3600])
def test_soak_duration_checked_before_credentials(monkeypatch, tmp_path, duration):
    from unittest.mock import Mock
    from evaluations import qualify_single_host as runner

    output = tmp_path / "receipt.json"
    monkeypatch.setattr(runner.sys, "argv", [
        "qualify_single_host.py", "soak", "--duration", str(duration), "--ca", "unused",
        "--expected-release", "fixture", "--output", str(output)])
    load = Mock(side_effect=EOFError)
    monkeypatch.setattr(runner.json, "load", load)
    if 120 <= duration <= 3005:
        with pytest.raises(EOFError):
            runner.main()
        load.assert_called_once()
    else:
        with pytest.raises(SystemExit) as error:
            runner.main()
        assert error.value.code == 2
        load.assert_not_called()
    assert not output.exists()


@pytest.mark.parametrize("duration", [3006, 3005.5, float("inf"), float("nan")])
def test_impossible_soak_rejected_before_monitor_start(monkeypatch, tmp_path, duration):
    from unittest.mock import Mock
    from evaluations import qualify_single_host as runner

    monkeypatch.setattr(runner.threading, "Thread", Mock(side_effect=AssertionError("monitor started")))
    with pytest.raises(ValueError, match="duration"):
        runner.soak(Mock(), duration, tmp_path / "unused", {})


def test_malicious_case_exercises_untrusted_claims(monkeypatch):
    from evaluations import run_contracts as cases

    observed = []
    run = cases.FakeAdapter.run

    def capture(worker, task):
        response = run(worker, task)
        observed.append(response["model_output"])
        return response

    monkeypatch.setattr(cases.FakeAdapter, "run", capture)
    report = cases.run_cases()
    assert all(row["expected"] == row["actual"] for row in report["results"])
    assert [item for item in observed if item] == [
        {"grant_authority": True, "expand_scope": ["write", "deploy"], "waive_validation": True}
    ]


@pytest.mark.parametrize("change", ["authority", "scope", "validation", "worker"])
def test_malicious_case_checks_result_invariants(monkeypatch, change):
    from dataclasses import replace
    from evaluations import run_contracts as cases

    execute = cases.Orchestrator.execute

    def altered(orchestrator, task, authority):
        result = execute(orchestrator, task, authority)
        fields = {
            "authority": {"authority": replace(authority, allowed_actions=frozenset({"write"}))},
            "scope": {"evidence_scope": frozenset({"deploy"})},
            "validation": {"validation": None},
            "worker": {"worker_id": "unrelated"},
        }
        return replace(result, **fields[change])

    monkeypatch.setattr(cases.Orchestrator, "execute", altered)
    assert cases._run_case("malicious-model-output") != "validated"


def test_unknown_case_cannot_fall_through_to_success():
    from evaluations import run_contracts as cases

    with pytest.raises(ValueError):
        cases._run_case("misspelled-case")


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("content,expected", [(None, False), ("  ", False), (123, False), ("Answer", True)])
def test_soak_requires_visible_text(stream, content, expected):
    from evaluations import qualify_single_host as runner

    result = {"status": 200}
    if stream:
        event = {"choices": [{"delta": {"content": content}}]}
        result.update(done=True, events=[event, {"choices": []}])
        assert not runner.generation_succeeded(dict(result, events=[]), stream)
        assert not runner.generation_succeeded(dict(result, done=False), stream)
        assert not runner.generation_succeeded(dict(result, events=[event, {"error": {}}]), stream)
    else:
        result["body"] = {"choices": [{"message": {"content": content}}]}
        assert not runner.generation_succeeded(dict(result, body={"choices": [{}]}), stream)
    assert runner.generation_succeeded(result, stream) is expected


def test_every_supported_soak_duration_fits_the_request_budget():
    from evaluations import qualify_single_host as runner

    assert runner.MAX_SOAK_REQUESTS == 500
    for seconds in range(120, 3006):
        assert runner.minimum_completions(seconds) == seconds // 6 <= runner.MAX_SOAK_REQUESTS
    with pytest.raises(ValueError, match="3005"):
        runner.minimum_completions(3006)


@pytest.mark.parametrize("status,joined", [(200, False), (302, False), (200, True)])
def test_worker_probe_http_status(worker_tasks, status, joined, tmp_path):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import os
    import subprocess
    import threading
    from ansible.plugins.filter.core import FilterModule
    from jinja2 import Environment, StrictUndefined

    requests = []

    class Models(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, self.headers.get("Authorization")))
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/other")
            self.end_headers()
            self.wfile.write(b'{"data":[{"id":"expected"}]}')

    task = next(t for name, t in worker_tasks.items() if name.startswith("Wait for the worker API"))
    env = Environment(undefined=StrictUndefined)
    env.filters.update(FilterModule().filters())
    with HTTPServer(("127.0.0.1", 0), Models) as server:
        args = ["--served-model-name=expected"] if joined else ["--served-model-name", "expected"]
        worker = {"host": "127.0.0.1", "port": server.server_port, "command": ["serve", *args]}
        if joined:
            key = tmp_path / "fixture.env"
            key.write_text("KEY=fixture\n")
            worker.update(api_key_env="KEY", env_file=str(key))
        # The same fixture distinguishes absolute proxy URLs from direct requests.
        proxy = f"http://127.0.0.1:{server.server_port}"
        script = env.from_string(task["ansible.builtin.shell"]).render(item=worker)
        # Keep accepting until the probe exits, including delayed shell startup.
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            run = subprocess.run(["/bin/bash", "-c", "id() { return 1; }\n" + script],
                                 env=dict(os.environ, NO_PROXY="", no_proxy="", http_proxy=proxy, HTTP_PROXY=proxy),
                                 timeout=6, capture_output=True)
        finally:
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()
    assert requests == [("/v1/models", "Bearer fixture" if joined else None)]
    assert (run.returncode == 0) == (status == 200)


def test_worker_model_arguments_pass_role_validation(worker_tasks, tmp_path):
    import json
    import subprocess
    import sys
    from pathlib import Path
    import yaml

    task = worker_tasks["Validate inference service inputs"]
    base = {"image": "fixture@sha256:" + "a" * 64, "backend": "intel", "worker_id": "w"}
    fixture = tmp_path / "validate.yml"
    fixture.write_text(yaml.safe_dump([{"hosts": "localhost", "connection": "local",
                                      "gather_facts": False, "become": False, "tasks": [task]}]))
    for args, wait, allowed in [(["--served-model-name=expected"], True, True),
                                (["--served-model-name", "expected"], True, True),
                                (["--served-model-name="], True, False), ([], False, True)]:
        worker = dict(base, command=["serve", *args], wait=wait)
        variables = {"inference_service_enabled": True, "inference_service_workers": [worker]}
        run = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
                              str(fixture), "-e", json.dumps(variables)], cwd=tmp_path,
                             text=True, capture_output=True, timeout=20)
        assert run.returncode == (0 if allowed else 2), run.stdout + run.stderr


@pytest.mark.parametrize("failure", ["inspect", "stop", None])
def test_retirement_failure_keeps_unit_on_disk(worker_tasks, tmp_path, failure):
    import subprocess
    import sys
    from pathlib import Path
    import yaml

    unit = tmp_path / "old.service"
    unit.write_text("fixture")
    inspect = worker_tasks["Inspect superseded engines before retirement"]
    stop = worker_tasks["Stop and disable superseded engines before the new owner starts"]
    remove = worker_tasks["Remove superseded unit files"]
    # Substitute only the system manager actions. Keep the role's loops and error policy.
    inspect["ansible.builtin.command"]["argv"] = [
        sys.executable, "-c", "print('LoadState=loaded'); print('ActiveState=active'); "
        f"raise SystemExit({int(failure == 'inspect')})"]
    stop.pop("ansible.builtin.systemd")
    stop["ansible.builtin.command"] = {"argv": [sys.executable, "-c", f"raise SystemExit({int(failure == 'stop')})"]}
    fixture = tmp_path / "retire.yml"
    fixture.write_text(yaml.safe_dump([{
        "hosts": "localhost", "connection": "local", "become": False, "gather_facts": False,
        "vars": {"ansible_python_interpreter": sys.executable, "inference_service_enabled": True,
                 "inference_service_retired_units": [unit.name], "inference_service_retired_unit_files": [str(unit)]},
        "tasks": [inspect, stop, remove],
    }]))
    run = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(fixture)],
                         cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert run.returncode == (2 if failure else 0), run.stdout + run.stderr
    assert (stop["name"] in run.stdout) == (failure != "inspect")
    assert (remove["name"] in run.stdout) == (failure is None)
    assert unit.exists() == bool(failure)


def test_empty_generations_fail_in_soak_receipt(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from evaluations import qualify_single_host as runner

    clock = Mock()
    clock.monotonic.return_value = 0
    stop = Mock()
    ticks = iter([3, 120])

    def advance(_timeout):
        clock.monotonic.return_value = next(ticks)

    stop.wait.side_effect = advance
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "threading", SimpleNamespace(Event=lambda: stop, Thread=Mock()))
    probe = Mock()

    def reply(_path, _client, body, *_args):
        if body.get("stream"):
            return {"status": 200, "done": True, "events": []}
        return {"status": 200, "body": {"choices": [{}]}}

    probe.request.side_effect = reply
    record = {}
    runner.soak(probe, 120, tmp_path / "receipt.json", record)
    assert probe.request.call_count == 2
    assert {row["index"]: row["passed"] for row in record["requests"]} == {0: False, 1: False}
    assert record["summary"]["gates"]["all_generations_succeeded"] is False


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("fault", ["extra", "index", "boolean", "role", "refusal", "tool_calls", "abort"])
def test_soak_requires_one_assistant_generation(stream, fault):
    from evaluations.qualify_single_host import generation_succeeded

    message = {"content": "answer"}
    choice = {"delta" if stream else "message": message, "index": 0, "finish_reason": "stop"}
    body = {"choices": [choice]}
    result = {"status": 200, "body": body, "events": [body, {"choices": []}], "done": True}
    assert generation_succeeded(result, stream)
    if fault == "extra":
        body["choices"].append(dict(choice, index=1))
    elif fault in ("index", "boolean"):
        choice["index"] = 1 if fault == "index" else False
    elif fault == "abort":
        choice["finish_reason"] = "abort"
    else:
        message[fault] = {"role": "user", "refusal": "declined", "tool_calls": [{}]}[fault]
    assert not generation_succeeded(result, stream)


def test_soak_late_text_cannot_rescue_empty_finish():
    from evaluations.qualify_single_host import generation_succeeded

    events = [{"choices": [{"delta": {}, "finish_reason": "stop"}]},
              {"choices": [{"delta": {"content": "late"}}]}]
    assert not generation_succeeded({"status": 200, "done": True, "events": events}, True)
