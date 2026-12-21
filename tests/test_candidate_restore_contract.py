"""R4 candidate swaps restore production capacity when they fail part-way (2026-10-10: the lead pool stayed down)."""
import json
from pathlib import Path

import pytest
import yaml

PLAY = yaml.safe_load((Path(__file__).resolve().parents[1] / "playbooks/candidate.yml").read_text())[0]


def test_production_configuration_is_remembered_before_the_merge_and_restored_on_failure():
    names = [t["name"] for t in PLAY["pre_tasks"]]
    assert names.index("Remember the production configuration (restored if the swap fails part-way)") < names.index(
        "Merge the candidate into the worker and gateway configuration")
    remembered = set(PLAY["pre_tasks"][names.index("Remember the production configuration (restored if the swap fails "
                                                   "part-way)")]["ansible.builtin.set_fact"]["_candidate_production"])
    merged = set(PLAY["pre_tasks"][names.index("Merge the candidate into the worker and gateway configuration")]
                 ["ansible.builtin.set_fact"])
    merged |= set(PLAY["pre_tasks"][names.index("Prune routes and aliases for pools unavailable during the swap")]
                  ["ansible.builtin.set_fact"])
    assert remembered == merged  # everything the merge changes is restorable

    swap = PLAY["tasks"][0]
    assert "roles" not in PLAY and [t["ansible.builtin.include_role"]["name"] for t in swap["block"]
                                    if "ansible.builtin.include_role" in t] == [
        "inference_policy", "llama_cpp_container", "orchestrator_gateway"]
    rescue = swap["rescue"]
    restored = set(rescue[0]["ansible.builtin.set_fact"]) - {"_candidate_failed_task"}
    assert restored == merged
    assert [t["ansible.builtin.include_role"]["name"] for t in rescue if "ansible.builtin.include_role" in t] == [
        "llama_cpp_container", "orchestrator_gateway"]
    assert "ansible.builtin.fail" in rescue[-1]  # the run still fails: a restored abort is not a success


def restoration_inputs(**overrides):
    from jinja2 import Environment

    inventory = yaml.safe_load(Path("inventory/production/host_vars/ai-5820-01.yml").read_text())
    tasks = yaml.safe_load(Path("playbooks/verify_candidate_restoration.yml").read_text())[0]["tasks"]
    env = Environment()
    env.filters.update(to_json=json.dumps, from_json=json.loads, b64decode=str, bool=bool)
    inventory.update(candidate=next(iter(inventory["llama_cpp_container_candidate_profiles"])),
                     verification_stage="baseline", production_verification={"stdout": '{"appliance_verified":true}'},
                     verification_credentials={"results": [{"content": key} for key in ("qualification", "admin", "operator")]},
                     orchestrator_gateway_port=8010, orchestrator_gateway_release_dir="/release")
    inventory.update(overrides)
    return [json.loads(env.from_string(task["ansible.builtin.command"]["stdin"]).render(inventory))
            for task in tasks if "ansible.builtin.command" in task]


def test_restoration_counts():
    import runpy

    params, _ = restoration_inputs()
    check = runpy.run_path("evaluations/engx/verify_production_recovery.py")["check_scheduler"]
    check({"available_workers": 3, "configured_workers": 3}, params)
    for available, configured in [(2, 3), (3, 5), (3, 3.0)]:
        with pytest.raises(AssertionError):
            check({"available_workers": available, "configured_workers": configured}, params)


@pytest.fixture
def gateway_fixture(monkeypatch):
    import io
    import runpy

    _, params = restoration_inputs()
    main = runpy.run_path("evaluations/engx/verify_production_gateway.py")["main"]
    monkeypatch.setattr("ssl.create_default_context", lambda **kwargs: None)
    expected = {"engineering/lead": "engineering/qwen4-loom", "engineering/deep": "engineering/deep",
                "engineering/ornith15": "engineering/ornith15"}
    inventory = yaml.safe_load(Path("inventory/production/host_vars/ai-5820-01.yml").read_text())
    workers = {w["worker_id"]: {"registered": True, "expected_state": w.get("state"),
                                "drain": {"state": "active", "since": None, "inflight": 0}}
               for w in inventory["orchestrator_gateway_workers"] if w.get("state") != "stopped"}
    for detail in workers.values():
        detail["blocked_reason"] = "operator_stopped" if detail["expected_state"] == "stopped" else None
    observed = expected.copy()
    extra_choices = []

    def respond(req, **kwargs):
        if req.data:
            from orchestrator_gateway.chat_contract import validate_chat_request

            body = json.loads(req.data)
            validate_chat_request(body)
            assert body["reasoning_effort"] == "none" and body["cache"] is False
            assert body["messages"][0]["content"] == (
                "This is an automated service health check. Respond with only the single word READY.")
            assert body["messages"][1]["content"] == (
                "Health check request " + params["probe_id"] + ". Respond with only READY.")
            assert req.get_header("Authorization") == "Bearer qualification"
            response = {"model": observed[body["model"]],
                        "choices": [{"message": {"content": "READY"}, "finish_reason": "stop"}] + extra_choices}
        elif req.full_url.endswith("/workers"):
            assert req.get_header("Authorization") == "Bearer admin"
            response = {"workers": workers}
        else:
            assert req.get_header("Authorization") == "Bearer operator"
            response = {"data": [{"id": model} for model in expected]}
        return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr("urllib.request.urlopen", respond)

    def verify():
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(params)))
        main()

    return verify, params, expected, observed, extra_choices, workers


def test_replaced_model_is_probed(gateway_fixture, capsys):
    verify, _, expected, *_ = gateway_fixture
    verify()
    results = json.loads(capsys.readouterr().out)["completions"]
    assert {row["model"] for row in results} == set(expected)
    assert {row["model"]: row["observed_model"] for row in results} == expected


def test_wrong_identity_is_rejected(gateway_fixture):
    verify, _, expected, observed, *_ = gateway_fixture
    for model in expected:
        observed[model] = "wrong"
        with pytest.raises(RuntimeError):
            verify()
        observed[model] = expected[model]


def test_restoration_gateway(gateway_fixture):
    verify, params, _, _, extra_choices, _ = gateway_fixture
    for alias in ("engineering/lead", "engineering/deep"):
        pool = params["probe_pools"].pop(alias)
        with pytest.raises(AssertionError, match="missing production alias"):
            verify()
        params["probe_pools"][alias] = pool
    extra_choices.append({"message": {"content": "wrong"}, "finish_reason": "stop"})
    with pytest.raises(RuntimeError, match="single choice"):
        verify()


def test_incomplete_drain_is_rejected(gateway_fixture):
    verify, *_, workers = gateway_fixture
    for detail in [{}, {"registered": True, "drain": {"state": "active"}}]:
        workers["b0-live-ornith15-gpu0"] = detail
        with pytest.raises(AssertionError):
            verify()


@pytest.mark.parametrize("worker,reason", [
    ("b0-live-ornith15-gpu0", "capacity_unknown"),
    ("b0-live-ornith15-gpu0", "model_identity_mismatch"),

])
def test_worker_admission_matches_inventory(gateway_fixture, worker, reason):
    verify, *_, workers = gateway_fixture
    workers[worker]["blocked_reason"] = reason
    with pytest.raises(AssertionError, match="admission"):
        verify()
    del workers[worker]["blocked_reason"]
    with pytest.raises(AssertionError, match="admission"):
        verify()


def test_restoration_matches_boot_registration(gateway_fixture, monkeypatch, tmp_path):
    from orchestrator_gateway.__main__ import worker_records

    verify, params, *_, workers = gateway_fixture
    specs = yaml.safe_load(Path("inventory/production/host_vars/ai-5820-01.yml").read_text())["orchestrator_gateway_workers"]
    credential = tmp_path / "fixture"
    credential.write_text("fixture")
    for spec in specs:
        spec["token_file"] = str(credential)
    monkeypatch.setenv("ORCHESTRATOR_WORKER_SPECS", json.dumps(specs))
    registered = {record.worker_id for record in worker_records()}
    assert len(specs) == 5 and len(registered) == 3
    assert set(params["workers"]) == registered == set(workers)
    removed = workers.pop("b0-live-ornith15-gpu0")
    with pytest.raises(AssertionError, match="worker set"):
        verify()
    workers["b0-live-ornith15-gpu0"] = removed
    workers["b0-live-vllm-worker1"] = dict(removed, expected_state="stopped", blocked_reason="operator_stopped")
    with pytest.raises(AssertionError, match="worker set"):
        verify()


def test_gateway_requires_appliance_verdict(gateway_fixture):
    verify, params, *_ = gateway_fixture
    for verdict in ({}, {"appliance_verified": False}, {"appliance_verified": 1}):
        params["appliance"] = verdict
        with pytest.raises(AssertionError, match="appliance"):
            verify()


def test_production_topology_in_appliance_verifier(monkeypatch, capsys):
    import io
    import runpy
    import subprocess
    import sys
    import urllib.request

    params, _ = restoration_inputs()
    main = runpy.run_path("evaluations/engx/verify_production_recovery.py")["main"]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(params)))
    monkeypatch.setattr(Path, "read_text", lambda self: "fixture")
    monkeypatch.setattr(Path, "read_bytes", lambda self: b"fixture")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: io.StringIO(
        '{"scheduler":{"available_workers":3,"configured_workers":3}}'))

    pids = {}

    def output(cmd, **kwargs):
        if cmd[0] == "uname":
            return "kernel"
        if cmd[1] == "list-units":
            return ""
        return f"ActiveState=active\nMainPID={pids.get(cmd[2], 42)}\nWorkingDirectory=/release"

    monkeypatch.setattr(subprocess, "check_output", output)
    main()
    baseline = json.loads(capsys.readouterr().out)
    assert baseline["appliance_verified"] is True
    baseline.update(production_verified=True, tls_verified=True)
    params.update(verification_stage="restored", baseline=baseline)
    pids[params["replaced_service"]] = 43
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(params)))
    main()
    assert json.loads(capsys.readouterr().out)["appliance_verified"] is True
    pids["aihost-strata-worker.service"] = 44
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(params)))
    with pytest.raises(AssertionError, match="unaffected worker changed"):
        main()


def test_protected_strata_instances():
    instances = [{"service_name": "live.service"}, {"service_name": "off.service", "enabled": False},
                 {"service_name": "old.service", "state": "stopped"}]
    for enabled in (True, False):
        params, _ = restoration_inputs(strata_worker_instances=instances, strata_worker_enabled=enabled)
        names = {worker["service_name"] for worker in params["workers"].values()}
        assert names == {params["replaced_service"]} | ({"live.service"} if enabled else set())


def test_optimized_appliance_verification(monkeypatch, capsys):
    import hashlib
    import io
    import subprocess
    import sys
    import urllib.request


    source = Path("evaluations/engx/verify_production_recovery.py")
    namespace = {"__name__": "fixture"}
    exec(compile(source.read_text(), str(source), "exec", optimize=1), namespace)
    monkeypatch.setattr(Path, "read_text", lambda self: "fixture")
    monkeypatch.setattr(Path, "read_bytes", lambda self: b"fixture")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *args, **kwargs: io.StringIO(
        '{"scheduler":{"available_workers":1,"configured_workers":1}}'))
    baseline = dict(appliance_verified=True, tls_verified=True, production_verified=True,
                    gateway_release="/release", registry_sha256=hashlib.sha256(b"fixture").hexdigest(), kernel="fixture",
                    services={"worker": {"ActiveState": "active", "MainPID": "42"}})
    params = dict(gateway_port=8010, workers={"a": {"service_name": "worker"}},
                  replaced_service="other", gateway_release="/release", baseline=baseline)
    damaged = {"empty": {}, "null": None, "wrong_release": dict(baseline, gateway_release="/other"),
               "unverified": dict(baseline, production_verified=1),
               "missing_worker": dict(baseline, services={})}
    damaged["bad_pid"] = dict(baseline, services={"worker": {"ActiveState": "active", "MainPID": "0"}})
    for case in ("inactive", "running", "registry", "worker", "kernel", "valid", "replaced", *damaged):
        def output(cmd, **kwargs):
            if cmd[0] == "uname":
                return "changed" if case == "kernel" else "fixture"
            if cmd[1] == "list-units":
                return "candidate loaded active running fixture" if case == "running" else ""
            if cmd[2] == "worker":
                state = "inactive" if case == "inactive" else "active"
                return f"ActiveState={state}\nMainPID={43 if case in ('worker', 'replaced') else 42}"
            return "ActiveState=active\nWorkingDirectory=/release"

        monkeypatch.setattr(subprocess, "check_output", output)
        params["replaced_service"] = "worker" if case in ("inactive", "missing_worker", "bad_pid", "replaced") else "other"
        params["baseline"] = dict(baseline, registry_sha256="changed") if case == "registry" else damaged.get(case, baseline)
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(params)))
        if case in ("valid", "replaced"):
            namespace["main"]()
            assert json.loads(capsys.readouterr().out)["appliance_verified"] is True
        else:
            with pytest.raises(AssertionError):
                namespace["main"]()
            assert not capsys.readouterr().out


def test_candidate_replacement_starts_behind_barrier(tmp_path):
    from orchestrator_runtime import CapabilityRegistry, EvidenceStore, InMemoryAdapter, OrchestratorRuntime
    from tests.test_orchestrator_runtime import worker

    path = tmp_path / "gateway-state.json"

    def boot(names):
        return OrchestratorRuntime(CapabilityRegistry([worker(name) for name in names]),
                                   {name: InMemoryAdapter("ok") for name in names},
                                   EvidenceStore(tmp_path / "events.jsonl"), state_path=path)

    original = boot(["lead", "deep"])
    owned = {name: original.drain(name)["since"] for name in ("lead", "deep")}
    baseline = json.loads(path.read_text())
    assert "candidate" not in boot(["candidate", "deep"]).admission.drained()
    from roles.orchestrator_gateway.files.candidate_barrier import transfer

    transfer(path, baseline, "lead", "candidate", "prepare")
    dual = json.loads(path.read_text())
    assert dual["drained"] == {**owned, "candidate": owned["lead"]}
    transfer(path, baseline, "lead", "candidate", "prepare")
    assert json.loads(path.read_text()) == dual
    replacement = boot(["candidate", "deep"])
    assert replacement.admission.drained() == {"candidate": owned["lead"], "deep": owned["deep"]}
    transfer(path, baseline, "lead", "candidate", "commit")
    transfer(path, baseline, "lead", "candidate", "commit")
    assert json.loads(path.read_text())["drained"] == replacement.admission.drained()
    reverse = json.loads(path.read_text())
    transfer(path, reverse, "candidate", "lead", "prepare")
    transfer(path, reverse, "candidate", "lead", "abort")
    assert json.loads(path.read_text())["drained"] == reverse["drained"]
    reverse = json.loads(path.read_text())
    transfer(path, reverse, "candidate", "lead", "prepare")
    transfer(path, reverse, "candidate", "lead", "commit")
    assert boot(["lead", "deep"]).admission.drained() == owned


@pytest.mark.parametrize("change", ["stamp", "revision", "peer", "boolean"])
def test_candidate_barrier_refuses_changed_state(tmp_path, change):
    from roles.orchestrator_gateway.files.candidate_barrier import transfer

    path = tmp_path / "gateway-state.json"
    baseline = {"drained": {"lead": 1.0, "deep": 2.0}, "drain_revisions": {"lead": 1, "deep": 1}}
    path.write_text(json.dumps(baseline))
    transfer(path, baseline, "lead", "candidate", "prepare")
    state = json.loads(path.read_text())
    if change == "revision":
        state["drain_revisions"]["candidate"] += 2
    elif change == "peer":
        state["drained"].pop("deep")
    else:
        state["drained"]["lead"] = True if change == "boolean" else 3.0
    path.write_text(json.dumps(state))
    before = path.read_bytes()
    for phase in ("prepare", "commit", "abort"):
        with pytest.raises(ValueError):
            transfer(path, baseline, "lead", "candidate", phase)
        assert path.read_bytes() == before


def test_candidate_barrier_respects_live_writer_lock(tmp_path):
    import fcntl
    from roles.orchestrator_gateway.files.candidate_barrier import transfer

    path = tmp_path / "gateway-state.json"
    baseline = {"drained": {"lead": 12.5}, "drain_revisions": {"lead": 1}}
    path.write_text(json.dumps(baseline))
    with path.with_suffix(".lock").open("a") as writer:
        fcntl.flock(writer, fcntl.LOCK_EX)
        with pytest.raises(BlockingIOError):
            transfer(path, baseline, "lead", "candidate", "prepare")
        assert json.loads(path.read_text()) == baseline
    assert transfer(path, baseline, "lead", "candidate", "prepare")
    assert not transfer(path, baseline, "lead", "candidate", "prepare")


@pytest.mark.parametrize("field,wrong", [("model", "wrong"), ("state", "draining")])
def test_conflicting_gateway_evidence(gateway_fixture, monkeypatch, capsys, field, wrong):
    import io
    import urllib.request

    verify = gateway_fixture[0]
    respond = urllib.request.urlopen

    def conflicting(req, **kwargs):
        with respond(req, **kwargs) as response:
            raw = response.read().decode()
        key = f'"{field}":'
        return io.BytesIO(raw.replace(key, f'{key}"{wrong}",{key}', 1).encode())

    monkeypatch.setattr(urllib.request, "urlopen", conflicting)
    with pytest.raises(ValueError, match="duplicate"):
        verify()
    assert not capsys.readouterr().out


@pytest.mark.parametrize("state", ["failed", False, {}])
def test_active_worker_rejects_contradictory_state(gateway_fixture, state):
    verify, *_, workers = gateway_fixture
    workers["b0-live-ornith15-gpu0"]["expected_state"] = state
    with pytest.raises(AssertionError, match="unexpected worker state"):
        verify()
