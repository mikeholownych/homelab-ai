"""R5 drain-and-swap: a worker change waits for a successful drain, except for a worker the gateway does not route to.

2026-10-10: the drain-safety check treated the gateway's 404 not_found for a candidate that did not exist yet as a
failed drain, after the lead worker had already been stopped, leaving the lead pool down until fixed."""
from pathlib import Path

import pytest
import yaml

TASKS = yaml.safe_load((Path(__file__).resolve().parents[1] / "roles/llama_cpp_container/tasks/start_worker.yml").read_text())


def task(name_prefix: str) -> dict:
    return next(t for t in TASKS if t["name"].startswith(name_prefix))


def test_not_found_means_not_routed_and_is_the_only_drain_exemption():
    record = task("Record the drain result")["ansible.builtin.set_fact"]
    assert "== 200" in record["llama_cpp_container_drained"]
    not_routed = record["llama_cpp_container_not_routed"]
    assert "== 404" in not_routed and "'not_found'" in not_routed  # a bare 404 (e.g. wrong URL) does not qualify
    condition = " ".join(task("Assert drain succeeded")["ansible.builtin.assert"]["that"])
    assert "llama_cpp_container_drained" in condition and "llama_cpp_container_not_routed" in condition
    assert "llama_cpp_container_force_restart" in condition


def test_drain_reads_the_response_body_and_waits_only_after_a_real_drain():
    assert task("Drain through the gateway")["ansible.builtin.uri"]["return_content"] is True
    assert task("Wait for in-flight work to finish")["when"] == [
        "llama_cpp_container_drained | bool",
        "llama_item.value.drain_via_gateway | default(true) | bool",
    ]


def applies(prefix, **values):
    from ansible.plugins.filter.core import b64decode, to_bool
    from jinja2 import ChainableUndefined, Environment

    env = Environment(undefined=ChainableUndefined)
    env.filters.update(bool=to_bool, b64decode=b64decode)
    context = dict(llama_item={"value": {"worker_id": "w"}},
                   llama_cpp_container_drain_via_gateway=True,
                   orchestrator_gateway_remote_host="gateway",
                   llama_cpp_container_unit_changed=True,
                   llama_cpp_container_target_state="started",
                   llama_cpp_container_admin_token={},
                   llama_cpp_container_drained=False,
                   llama_cpp_container_not_routed=False)
    context.update(values)
    return all(env.compile_expression(expr)(**context) for expr in task(prefix)["when"])


def test_missing_token_cannot_skip_required_assertion():
    from ansible.plugins.filter.core import to_bool
    from jinja2 import Environment

    for changed, state in [(True, "started"), (False, "stopped")]:
        params = dict(llama_cpp_container_unit_changed=changed, llama_cpp_container_target_state=state)
        assert applies("Assert drain succeeded", **params)
        assert not applies("Drain through", **params)
    assert not applies("Drain through", llama_cpp_container_admin_token={"content": "IA=="})
    assert applies("Drain through", llama_cpp_container_admin_token={"content": "eA=="})
    assert not applies("Assert drain succeeded", llama_cpp_container_unit_changed=False)
    assert not applies("Assert drain succeeded", llama_cpp_container_drain_via_gateway=False)
    assert not applies("Assert drain succeeded", llama_item={"value": {"drain_via_gateway": False}})
    env = Environment()
    env.filters["bool"] = to_bool
    allowed = env.compile_expression(task("Assert drain succeeded")["ansible.builtin.assert"]["that"][0])
    for force in (True, False):
        assert allowed(llama_cpp_container_drained=False, llama_cpp_container_not_routed=False,
                       llama_cpp_container_force_restart=force) is force


def test_readmission_requires_ownership_of_current_drain():
    view = {"json": {"workers": {"w": {"drain": {"state": "drained", "since": 123}}}}}
    for drained, reply, expected in [
        (False, {}, False), (True, {"created": False, "since": 123}, False),
        (True, {"since": 123}, False), (True, {"created": True, "since": 122}, False),
        (True, {"created": True, "since": 123}, True),
    ]:
        params = dict(llama_cpp_container_drain_view=view, llama_cpp_container_drained=drained,
                      llama_cpp_container_drain={"json": reply})
        assert applies("Return to service", **params) is expected
        assert not applies("Return to service", llama_cpp_container_target_state="stopped", **params)


def test_worker_restart_includes_only_its_own_key_and_unit_changes():
    from jinja2.nativetypes import NativeEnvironment

    env = NativeEnvironment()
    env.filters["bool"] = bool
    decide = env.from_string(task("Decide the start")["ansible.builtin.set_fact"]["llama_cpp_container_unit_changed"])
    start = env.from_string(task("Ensure the worker")["ansible.builtin.systemd_service"]["state"])

    def results(changed):
        return {"results": [{"item": {"key": key}, "changed": key == changed} for key in ("a", "b")]}

    for unit, key, expected in [("b", "a", True), ("b", "b", False), ("a", "b", True), ("a", "a", True)]:
        changed = decide.render(llama_item={"key": "a"}, llama_cpp_container_units=results(unit),
                                llama_cpp_container_key_files=results(key))
        assert changed is expected
        assert applies("Assert drain succeeded", llama_cpp_container_unit_changed=changed) is expected
        assert start.render(llama_cpp_container_unit_changed=changed) == ("restarted" if expected else "started")


def test_candidate_retirement_blocks_removal_and_start_on_failure():
    from jinja2 import Environment

    main = yaml.safe_load((Path(__file__).resolve().parents[1] / "roles/llama_cpp_container/tasks/main.yml").read_text())
    stop = next(t for t in main if t["name"].startswith("Stop retired candidate"))
    remove = next(t for t in main if t["name"].startswith("Remove retired candidate"))
    start = next(t for t in main if t.get("ansible.builtin.include_tasks") == "start_worker.yml")
    assert "failed_when" not in stop and not stop.get("ignore_errors")
    inspect = next(t for t in main if t["name"].startswith("Inspect retired candidate"))
    assert "failed_when" not in inspect and not inspect.get("ignore_errors")
    assert main.index(inspect) < main.index(stop) < main.index(remove) < main.index(start)
    assert inspect["register"] in stop["loop"]
    env = Environment()
    env.filters["bool"] = bool
    for load, active, required in [("not-found", "inactive", False), ("not-found", "active", True),
                                   ("loaded", "inactive", True), ("loaded", "active", True)]:
        lines = [f"LoadState={load}", f"ActiveState={active}"]
        assert all(env.compile_expression(condition)(item={"stdout_lines": lines},
                   llama_cpp_container_enabled=True, ansible_check_mode=False) for condition in stop["when"]) is required


def test_gpu_lender_stays_disabled_until_return():
    stop = task("Stop the worker whose GPU")["ansible.builtin.systemd_service"]
    assert stop["state"] == "stopped" and stop["enabled"] is False
    assert task("Ensure the worker")["ansible.builtin.systemd_service"]["enabled"] is True


@pytest.mark.parametrize("prefix,register", [("Wait for in-flight", "llama_cpp_container_admin_view"),
                             ("Read the gateway's drain", "llama_cpp_container_drain_view")])
def test_idle_drain_required_before_and_after_restart(prefix, register):
    from jinja2 import ChainableUndefined, Environment

    env = Environment(undefined=ChainableUndefined)
    step = task(prefix)
    assert "failed_when" not in step
    check = env.compile_expression(step["until"])
    for status, state, count, since, expected in [
        (200, "active", 0, 10, False), (200, "drained", 1, 10, False),
        (200, "drained", False, 10, False), (200, "drained", 0.0, 10, False),
        (200, "drained", 0, 11, False), (503, "drained", 0, 10, False),
        (200, "drained", 0, 10, True),
    ]:
        drain = dict(state=state, inflight=count, since=since)
        view = {"status": status, "json": {"workers": {"w": {"drain": drain}}}}
        assert check(llama_item={"value": {"worker_id": "w"}},
                     llama_cpp_container_drain={"json": {"since": 10}}, **{register: view}) is expected
    for receipt, current in [(True, 1), (1, True), (True, True)]:
        drain = dict(state="drained", inflight=0, since=current)
        view = {"status": 200, "json": {"workers": {"w": {"drain": drain}}}}
        assert not check(llama_item={"value": {"worker_id": "w"}},
                         llama_cpp_container_drain={"json": {"since": receipt}}, **{register: view})


def test_restore_requires_saved_result_for_same_worker():
    for outcome, worker, expected in [("saved", "w", True), ("failed", "w", False),
                                      ("unavailable", "w", False), ("saved", "other", False)]:
        save = {"status": 200, "json": {"status": outcome, "worker_id": worker}}
        view = {"json": {"workers": {"w": {"drain": {"state": "drained"}}}}}
        assert applies("Restore slot state", llama_cpp_container_slot_persistence=True,
                       llama_cpp_container_slot_save=save, llama_cpp_container_drain_view=view) is expected


def test_slot_route_propagates_failure(tmp_path):
    import asyncio
    import runpy

    fixture = runpy.run_path(str(Path(__file__).with_name("test_asgi_worker_slot_route.py")))
    clients = fixture["ClientRegistry"]([fixture["Client"](
        client_id="admin", token_sha256=fixture["token_digest"]("fixture"), scopes=frozenset({"admin"}))])
    runtime = fixture["OrchestratorRuntime"](fixture["CapabilityRegistry"]([]), {},
                                             fixture["EvidenceStore"](tmp_path / "events"))
    runtime.clients = clients
    app = fixture["create_asgi_gateway"](runtime, clients=clients, listener="remote", local_addresses=lambda: set())
    for outcome, expected in [("failed", 502), ("unavailable", 503), ("saved", 200)]:
        runtime.worker_slot = lambda *args, **kwargs: {"status": outcome}
        code, body = asyncio.run(fixture["request"](app, "/admin/workers/w/slot/save", token="fixture"))
        assert (code, body["status"]) == (expected, outcome)


def test_conditional_readmission_rechecks_stamp_at_mutation(tmp_path, monkeypatch):
    import asyncio
    import runpy

    fixture = runpy.run_path(str(Path(__file__).with_name("test_asgi_worker_slot_route.py")))
    clients = fixture["ClientRegistry"]([fixture["Client"](
        client_id="admin", token_sha256=fixture["token_digest"]("fixture"), scopes=frozenset({"admin"}))])
    runtime = fixture["OrchestratorRuntime"](fixture["CapabilityRegistry"]([]), {},
                                             fixture["EvidenceStore"](tmp_path / "events"))
    monkeypatch.setattr(runtime.registry, "record", lambda worker_id: object())
    runtime.clients = clients
    app = fixture["create_asgi_gateway"](runtime, clients=clients, listener="remote", local_addresses=lambda: set())
    runtime.admission.drain("w", since=12.5)

    async def post(stamp):
        async def with_stamp(scope, receive, send):
            scope["headers"].append((b"x-aihost-drain-since", stamp.encode()))
            await app(scope, receive, send)

        return await fixture["request"](with_stamp, "/admin/workers/w/undrain", token="fixture")

    for stamp in ("11.5", "", "invalid"):
        assert asyncio.run(post(stamp))[0] == 409
        assert runtime.admission.drained() == {"w": 12.5}
    assert asyncio.run(post("12.5"))[0] == 200
    assert runtime.admission.drained() == {}
    assert asyncio.run(post("12.5"))[0] == 409
    headers = task("Return to service")["ansible.builtin.uri"]["headers"]
    assert "llama_cpp_container_drain.json.since" in headers["X-AIHost-Drain-Since"]

    from http.client import HTTPConnection
    from threading import Thread
    from orchestrator_gateway.server import GatewayServer, create_gateway

    runtime.admission.drain("w", since=14.5)
    with GatewayServer(("127.0.0.1", 0), create_gateway(runtime, clients=clients)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for stamp, expected in [("12.5", 409), ("14.5", 200)]:
                conn = HTTPConnection(*server.server_address, timeout=3)
                try:
                    conn.request("POST", "/admin/workers/w/undrain", headers={
                        "Authorization": "Bearer fixture", "X-AIHost-Drain-Since": stamp})
                    response = conn.getresponse()
                    response.read()
                    assert response.status == expected
                finally:
                    conn.close()
        finally:
            server.shutdown()
            thread.join(2)
    assert runtime.admission.drained() == {}


def test_worker_blank_key_is_regenerated():
    from base64 import b64encode
    from ansible.plugins.filter.core import b64decode, combine
    from jinja2.nativetypes import NativeEnvironment

    main = yaml.safe_load((Path(__file__).resolve().parents[1] / "roles/llama_cpp_container/tasks/main.yml").read_text())
    step = next(t for t in main if t["name"].startswith("Set per-worker API credentials"))
    env = NativeEnvironment()
    env.filters.update(b64decode=b64decode, combine=combine)
    template = env.from_string(step["ansible.builtin.set_fact"]["llama_cpp_container_keys"])
    for raw, expected in [(b" \n", "replacement"), (b"", "replacement"), (b"existing\n", "existing")]:
        result = template.render(item={"item": {"key": "a"}, "content": b64encode(raw).decode()},
                                 lookup=lambda *args: "replacement")
        assert result == {"a": expected}


def test_conditional_readmission_checks_shared_drain(tmp_path):
    from tests.test_tiered_quotas import drain_runtime

    old = drain_runtime(tmp_path)
    stamp = str(old.drain("one")["since"])
    current = drain_runtime(tmp_path)
    assert current.undrain("one", expected_since=stamp)["status"] == "active"
    path = tmp_path / "gateway-state.json"
    before = path.read_bytes()
    assert old.undrain("one", expected_since=stamp).get("http_status") == 409
    assert path.read_bytes() == before
    assert "one" in old.admission.drained()


def test_replacement_drain_survives_stale_gateway(tmp_path):
    from tests.test_tiered_quotas import drain_runtime

    old = drain_runtime(tmp_path)
    stamp = str(old.drain("one")["since"])
    current = drain_runtime(tmp_path)
    current.undrain("one")
    current.admission.drain("one", since=123.5)
    assert current.save_state()
    path = tmp_path / "gateway-state.json"
    before = path.read_bytes()
    assert old.drain("one").get("http_status") == 409
    assert old.undrain("one", expected_since=stamp).get("http_status") == 409
    assert path.read_bytes() == before
    assert drain_runtime(tmp_path).admission.drained() == {"one": 123.5}
    assert current.undrain("one", expected_since="123.5")["status"] == "active"


def test_key_restart_survives_interruption(tmp_path):
    import subprocess
    import sys

    main = yaml.safe_load(Path("roles/llama_cpp_container/tasks/main.yml").read_text())
    read, install = [next(i for i, t in enumerate(main) if t["name"].startswith(name))
                     for name in ("Read existing per-worker", "Install per-worker")]
    credential = main[read:install + 1]
    for field in ("owner", "group"):
        credential[-1]["ansible.builtin.copy"].pop(field)
    decide = TASKS[:TASKS.index(task("Decide the start")) + 1]
    clear = [t for t in TASKS if t["name"].startswith("Clear pending")]
    if clear:
        assert TASKS.index(clear[0]) > TASKS.index(task("Wait for a healthy"))
    worker = {"config_dir": str(tmp_path)}
    steps = []
    for iteration in range(3):
        steps.extend(credential + decide)
        steps.append({"name": f"Check restart on pass {iteration + 1}", "ansible.builtin.assert": {
            "that": [("not " if iteration == 2 else "") + "llama_cpp_container_unit_changed"]}})
        if iteration == 1:
            steps.extend(clear)
    play = tmp_path / "play.yml"
    play.write_text(yaml.safe_dump([dict(hosts="localhost", gather_facts=False, tasks=steps, vars=dict(
        llama_cpp_container_workers={"a": worker}, llama_cpp_container_enabled=True,
        llama_cpp_container_units={"results": []}, llama_cpp_container_restart_dir=str(tmp_path),
        llama_item={"key": "a", "value": worker}))]))
    result = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
                             "-c", "local", str(play)], capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr


def test_unit_restart_survives_interrupted_install(tmp_path):
    """Replay the role across an interruption before daemon reload."""
    import subprocess
    import sys

    main = yaml.safe_load(Path("roles/llama_cpp_container/tasks/main.yml").read_text())
    first = next(i for i, step in enumerate(main) if step["name"].startswith("Install per-worker"))
    last = next(i for i, step in enumerate(main) if step["name"].startswith("Install llama.cpp worker service"))
    install = main[first + 1:last + 1]
    template = tmp_path / "worker.j2"
    template.write_text("new unit for {{ llama_worker.service_name }}\n")
    for step in install:
        if "ansible.builtin.template" in step:
            args = step["ansible.builtin.template"]
            args.update(src=str(template), dest=str(tmp_path / "{{ item.value.service_name }}"))
            args.pop("owner")
            args.pop("group")
    workers = {key: {"service_name": f"{key}.service"} for key in ("a", "b")}
    (tmp_path / "a.service").write_text("old unit\n")
    (tmp_path / "b.service").write_text("new unit for b.service\n")
    (tmp_path / "b.service").chmod(0o644)
    decide = TASKS[:TASKS.index(task("Decide the start")) + 1]
    action = task("Ensure the worker")["ansible.builtin.systemd_service"]
    removed = next(i for i, step in enumerate(main) if step["name"].startswith("Remove retired candidate"))
    reload_index = next(i for i, step in enumerate(main) if step["name"].startswith("Reload systemd"))
    shared = main[reload_index]
    assert shared["ansible.builtin.systemd_service"] == {"daemon_reload": True}
    assert reload_index < main.index(next(t for t in main if t.get("ansible.builtin.include_tasks") == "start_worker.yml"))
    tasks = []
    for attempt in range(3):
        tasks.extend(install)
        if attempt:
            tasks.extend(main[removed + 1:reload_index])
            tasks.append({"ansible.builtin.set_fact": {"reloads": "{{ reloads | default(0) | int + 1 }}"},
                          "when": shared["when"]})
            tasks.append({"name": f"Shared reload count on retry {attempt}",
                          "ansible.builtin.assert": {"that": ["reloads | default(0) | int == 1"]}})
        for key, worker in workers.items():
            restart = key == "a" and attempt < 2
            tasks.append({"ansible.builtin.set_fact": {"llama_item": {"key": key, "value": worker}}})
            tasks.extend(decide)
            tasks.append({"name": f"Restart decision {attempt} for {key}", "ansible.builtin.assert": {
                "that": ["llama_cpp_container_unit_changed" if restart else "not llama_cpp_container_unit_changed"]}})
            if attempt == 1 and restart:
                tasks.append({"ansible.builtin.set_fact": {"service_action": action}})
                tasks.append({"ansible.builtin.assert": {"that": [
                    "service_action.state == 'restarted'", "service_action.daemon_reload is undefined"]}})
                tasks.append(task("Clear pending"))
    play = tmp_path / "play.yml"
    play.write_text(yaml.safe_dump([dict(hosts="localhost", gather_facts=False, tasks=tasks, vars=dict(
        llama_cpp_container_workers=workers, llama_cpp_container_enabled=True,
        llama_cpp_container_removed_units={"changed": False},
        llama_cpp_container_key_files={"results": []}, llama_cpp_container_restart_dir=str(tmp_path)))]))
    result = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,",
                             "-c", "local", str(play)], capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("code,status,worker_id,created,expected", [
    (404, "not_found", "other", None, "blocked"),
    (404, "not_found", None, None, "blocked"),
    (404, "not_found", "w", None, "exempt"),
    (200, "drained", "other", True, "blocked"),
    (200, "active", "w", True, "blocked"),
    (200, "drained", "w", "false", "blocked"),
    (200, "drained", "w", False, "preserved"),
    (200, "drained", "w", True, "owned"),
])
def test_drain_receipt_identity_on_restart_retry(code, status, worker_id, created, expected):
    from ansible.plugins.filter.core import to_bool
    from jinja2 import ChainableUndefined
    from jinja2.nativetypes import NativeEnvironment

    env = NativeEnvironment(undefined=ChainableUndefined)
    env.filters["bool"] = to_bool
    reply = dict(status=status, since=12)
    if worker_id is not None:
        reply["worker_id"] = worker_id
    if created is not None:
        reply["created"] = created
    context = dict(llama_item={"value": {"worker_id": "w"}},
                   llama_cpp_container_drain={"status": code, "json": reply})
    fields = task("Record the drain result")["ansible.builtin.set_fact"]
    facts = {k: env.from_string(v).render(**context) for k, v in fields.items()}
    allowed = env.compile_expression(task("Assert drain succeeded")["ansible.builtin.assert"]["that"][0])
    assert allowed(**facts) is (expected != "blocked")
    assert facts["llama_cpp_container_not_routed"] is (expected == "exempt")
    view = {"json": {"workers": {"w": {"drain": {"state": "drained", "since": 12}}}}}
    assert applies("Return to service", llama_cpp_container_drain_view=view, **context, **facts) is (
        expected == "owned"
    )


@pytest.mark.parametrize("transport", ["asgi", "sync"])
def test_lost_candidate_acknowledgement(tmp_path, transport):
    import asyncio
    import json
    import runpy
    from http.client import HTTPConnection
    from threading import Thread

    from orchestrator_gateway.server import GatewayServer, create_gateway
    from tests.test_tiered_quotas import drain_runtime

    fixture = runpy.run_path(str(Path(__file__).with_name("test_asgi_worker_slot_route.py")))
    clients = fixture["ClientRegistry"]([fixture["Client"](
        client_id="admin", token_sha256=fixture["token_digest"]("fixture"), scopes=frozenset({"admin"}))])
    runtime = drain_runtime(tmp_path)
    runtime.clients = clients
    nonce = "ab" * 16
    endpoint = "/admin/workers/one/drain"
    if transport == "asgi":
        app = fixture["create_asgi_gateway"](runtime, clients=clients, listener="remote", local_addresses=lambda: set())

        async def marked(scope, receive, send):
            scope["headers"].append((b"x-aihost-drain-id", nonce.encode()))
            await app(scope, receive, send)

        assert asyncio.run(fixture["request"](marked, endpoint, token="fixture"))[0] == 200
    else:
        with GatewayServer(("127.0.0.1", 0), create_gateway(runtime, clients=clients)) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            conn = HTTPConnection(*server.server_address, timeout=3)
            try:
                conn.request("POST", endpoint, headers={"Authorization": "Bearer fixture", "X-AIHost-Drain-ID": nonce})
                assert conn.getresponse().status == 200
            finally:
                conn.close()
                server.shutdown()
                thread.join(2)

    path = tmp_path / "gateway-state.json"
    assert nonce not in path.read_text()
    assert "one" in json.loads(path.read_text()).get("drain_proofs", {})
    from filter_plugins.r5 import r5_recover_ack

    restarted = drain_runtime(tmp_path)
    stamp = restarted.admission.drained()["one"]
    restarted.drain("two")
    saved = {"acquisition": nonce, "targets": ["one", "two"], "owned": {}}
    view = {"workers": {"one": {"drain": {"state": "drained", "since": stamp}},
                        "two": {"drain": {"state": "active"}}}}
    state = json.loads(path.read_text())
    assert r5_recover_ack(saved, view, state)["owned"] == {"one": stamp}
    assert not saved["owned"]
    for bad in (dict(state, drain_revisions={"one": 3}), dict(state, drained={"one": stamp + 1})):
        with pytest.raises(ValueError):
            r5_recover_ack(saved, view, bad)
    with pytest.raises(ValueError):
        r5_recover_ack({**saved, "acquisition": "cd" * 16}, view, state)
    assert restarted.undrain("one")["status"] == "active"
    restarted.drain("one")
    assert "one" not in json.loads(path.read_text()).get("drain_proofs", {})
    assert not restarted.drain("one", acquisition=nonce)["created"]
    assert "one" not in json.loads(path.read_text()).get("drain_proofs", {})


def test_lost_ack_controller_recovery(tmp_path):
    import json
    import subprocess
    import sys

    from tests.test_tiered_quotas import drain_runtime

    root = Path(__file__).resolve().parents[1]
    steps = yaml.safe_load((root / "tasks/r5_drain.yml").read_text())
    block = next(step["block"] for step in steps if step["name"].startswith("Initialize or resume"))
    close = yaml.safe_load((root / "tasks/r5_candidate_close.yml").read_text())[0]
    identity = {"run": "a" * 32, "release": "fixture"}
    view = {"release_id": "fixture", "workers": {"one": {"status": "healthy", "drain": {"state": "active"}}}}
    receipt = tmp_path / "receipt.json"
    variables = {"candidate_fence_identity": identity, "candidate_fence_file": str(receipt),
                 "r5_targets": ["one"], "r5_initial": {"status": 200, "json": view},
                 "orchestrator_gateway_state_dir": str(tmp_path)}
    path = tmp_path / "play.yml"

    def run(partial):
        tasks = block[:next(i for i, step in enumerate(block) if "ansible.builtin.include_tasks" in step)]
        tasks = [*tasks, {"ansible.builtin.assert": {"that": [
            "r5_pending == ([] if r5_partial else ['one'])",
            "request_id is match('^[0-9a-f]{32}$')"]}}]
        play = {"hosts": "localhost", "gather_facts": False, "become": False,
                "vars": {**variables, "r5_partial": partial,
                         "request_id": close["ansible.builtin.uri"]["headers"]["X-AIHost-Drain-ID"]},
                "tasks": tasks}
        path.write_text(yaml.safe_dump([play]))
        result = subprocess.run([Path(sys.executable).with_name("ansible-playbook"), "-i", "localhost,", "-c", "local", path],
                                cwd=root, capture_output=True, text=True, check=False, timeout=30)
        assert result.returncode == 0, result.stdout
        return json.loads(receipt.read_text())

    saved = run(False)
    runtime = drain_runtime(tmp_path)
    runtime.drain("one", acquisition=saved["acquisition"])
    stamp = runtime.admission.drained()["one"]
    variables["r5_saved"] = saved
    view["workers"]["one"]["drain"] = {"state": "drained", "since": stamp}
    assert run(True)["owned"] == {"one": stamp}


@pytest.mark.parametrize("status", [200, 204, 302, 503])
def test_worker_health_requires_direct_http_200(status, tmp_path):
    import os
    import subprocess
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from ansible.plugins.filter.core import FilterModule
    from jinja2 import Environment, StrictUndefined

    paths = []

    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            self.send_response(status if self.path == "/health" else 200)
            self.end_headers()

    probe = task("Wait for a healthy report")
    assert TASKS.index(probe) < TASKS.index(task("Clear pending worker restart"))
    script = probe["ansible.builtin.command"]["argv"][-1]
    with HTTPServer(("127.0.0.1", 0), Health) as server:
        worker = {"service_name": "fixture.service", "port": server.server_port}
        templates = Environment(undefined=StrictUndefined)
        templates.filters["quote"] = FilterModule().filters()["quote"]
        rendered = templates.from_string(script).render(
            llama_item={"value": worker}, inventory_hostname="fixture", hostvars={"fixture": {}})
        # Simulate the service manager and user switch. Execute real curl on loopback.
        for name, action in [("systemctl", 'exit "$ACTIVE_RC"'), ("runuser", 'shift 3; exec "$@"')]:
            stub = tmp_path / name
            stub.write_text("#!/bin/sh\n" + action + "\n")
            stub.chmod(0o700)
        proxy = f"http://127.0.0.1:{server.server_port}" if status == 503 else ""
        env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", HOME=str(tmp_path),
                   NO_PROXY="", no_proxy="", http_proxy=proxy, HTTP_PROXY=proxy, ALL_PROXY="", all_proxy="")
        # Keep the listener alive through shell startup and observe both service states.
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            for active_rc in ("1", "0"):
                result = subprocess.run(["/bin/bash", "-c", rendered], env=dict(env, ACTIVE_RC=active_rc),
                                        timeout=6, capture_output=True)
                if active_rc == "1":
                    assert result.returncode == 42
                    assert paths == []
                else:
                    assert paths == ["/health"]
                    assert (result.returncode == 0) == (status == 200)
        finally:
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()
