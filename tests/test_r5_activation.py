"""Planned restarts must preserve the R5 admission barrier."""
from pathlib import Path

import pytest
import yaml

from orchestrator_runtime import CapabilityRegistry, EvidenceStore, InMemoryAdapter, OrchestratorRuntime
from tests.test_orchestrator_runtime import worker


def tasks(path):
    return yaml.safe_load(Path(path).read_text())


def test_gateway_handler_brackets_restart():
    handler = next(t for t in tasks("roles/orchestrator_gateway/handlers/main.yml")
                   if t["name"] == "Restart gateway service")
    assert "restart.yml" in handler["ansible.builtin.include_tasks"]
    body = Path("roles/orchestrator_gateway/tasks/restart.yml").read_text()
    assert body.index("r5_drain.yml") < body.index("state: restarted") < body.index("r5_restore.yml")
    assert "gateway-state.json" in body


def test_strata_gates_retirement_and_changed_worker():
    body = Path("roles/strata_worker/tasks/instance.yml").read_text()
    assert body.index("r5_drain.yml") < body.index("state: stopped") < body.index("'restarted'")
    assert body.index("strata_worker_ready.rc == 0") < body.index("r5_restore.yml")
    assert "b0-live-strata-deep-worker" in body


def test_bounded_admin_calls_and_order():
    for action in ("drain", "restore"):
        items = tasks(f"tasks/r5_{action}.yml")
        calls = [t for t in items if "ansible.builtin.uri" in t]
        assert len(calls) >= 2
        for task in calls:
            uri = task["ansible.builtin.uri"]
            assert uri["ca_path"] and uri["timeout"] <= 15 and uri["follow_redirects"] == "none"
            assert task["no_log"] and task["delegate_to"] == "localhost" and not task["become"]
            assert 0 <= task["retries"] <= 60 and task["delay"] > 0
        urls = [t["ansible.builtin.uri"]["url"] for t in calls]
        if action == "drain":
            assert urls[-2].endswith("/drain") and "r5_idle" in calls[-1]["until"]
        else:
            assert "r5_ready" in calls[0]["until"] and urls[1].endswith("/undrain")


def test_restart_preserves_drain_ownership(tmp_path):
    def gateway():
        return OrchestratorRuntime(CapabilityRegistry([worker("w")]), {"w": InMemoryAdapter("ok")},
                                   EvidenceStore(tmp_path / "e.jsonl"), state_path=tmp_path / "state")
    original = gateway()
    original.drain("w")
    assert gateway().admission.drained() == original.admission.drained()


@pytest.mark.parametrize("inflight", [1, None, False, "0", -1])
def test_idle_rejects_unknown_or_busy(inflight):
    from filter_plugins.r5 import r5_idle

    view = {"workers": {"w": {"drain": {"state": "drained", "since": 123, "inflight": inflight}}}}
    assert not r5_idle(view, ["w"], False)


def test_gateway_requires_global_idle_and_unchanged_ownership():
    from filter_plugins.r5 import r5_idle, r5_ready

    w = {"status": "healthy", "last_check_timestamp": "2026-12-13T00:00:02Z",
         "drain": {"state": "drained", "since": 123, "inflight": 0}}
    view = {"workers": {"w": w}, "scheduler": {"active_work": 0, "queued_work": 1}}
    assert not r5_idle(view, ["w"], True)
    before = {"w": "2026-12-13T00:00:01Z"}
    assert not r5_ready(view, {"w": 123}, before, gateway=True)
    assert r5_ready(view, {"w": 123}, before, gateway=False)
    view["scheduler"]["queued_work"] = 0
    assert r5_idle(view, ["w"], True)
    assert r5_ready(view, {"w": 123}, {"w": "2026-12-13T00:00:01Z"})
    assert not r5_ready(view, {"w": 124}, {"w": "2026-12-13T00:00:01Z"})
    assert not r5_ready(view, {"w": 123}, {"w": w["last_check_timestamp"]})
    w["status"] = "unhealthy"
    assert not r5_ready(view, {"w": 123}, {"w": "2026-12-13T00:00:01Z"})


def test_prepared_drain_precedes_the_journal_deadline():
    body = Path("roles/orchestrator_gateway/tasks/main.yml").read_text()
    assert body.index("r5_drain.yml") < body.index("Journal the previous gateway")
    restart = Path("roles/orchestrator_gateway/tasks/restart.yml").read_text()
    assert restart.index("r5_idle") < restart.index("state: restarted")
    assert restart.count("r5_owned") >= 2


def test_failed_gateway_activation_readmits_verified_drain_before_rollback_readiness():
    main = tasks("roles/orchestrator_gateway/tasks/main.yml")
    transaction = next(t for t in main if t["name"] == "Activate and verify the staged gateway with rollback")
    rescue = transaction["rescue"]
    start = next(i for i, t in enumerate(rescue) if t["name"] == "Start durable recovery of the interrupted activation")
    wait = next(i for i, t in enumerate(rescue) if t["name"] == "Wait for durable recovery to finish")
    restore = next((i for i, t in enumerate(rescue)
                   if t.get("ansible.builtin.include_tasks") == "../../../tasks/r5_restore.yml"), None)
    assert start < restore < wait
    assert rescue[restore]["vars"]["r5_gateway"] is True
    conditions = " ".join(rescue[restore]["when"])
    assert "orchestrator_gateway_r5_prepared | default(false) | bool" in conditions
    assert "orchestrator_gateway_forced_recovery.stdout" in conditions
    assert rescue[start]["register"] == "orchestrator_gateway_forced_recovery"
    assert rescue[restore]["vars"]["r5_expected_release"] == "{{ r5_initial.json.release_id }}"

    fresh = next(t for t in tasks("tasks/r5_restore.yml") if t.get("register") == "r5_fresh")
    assert "r5_expected_release | default(orchestrator_gateway_release_id)" in fresh["until"]


def test_unverified_gateway_absence_cannot_exempt_a_live_strata_unit():
    text = Path("roles/strata_worker/tasks/instance.yml").read_text()
    assert "strata_worker_instance.service_name in ansible_facts.services" in text
    assert "strata_worker_retiring | length > 0" in text


def test_deployed_release_names_the_runtime_that_preserves_drain_stamps():
    from tests.test_gateway_release_identity import test_release_id_names_a_commit_or_exact_content_addressed_artifact

    for host, prefix in (("ai-5820-01", "t5820-gateway"), ("ai-ms-s1-max-01", "ms-s1-gateway")):
        test_release_id_names_a_commit_or_exact_content_addressed_artifact(host, prefix)


def test_gateway_restart_handler_replay(tmp_path):
    import json
    import os
    import subprocess
    import sys

    role = tmp_path / "roles/gateway"
    for folder in (role / "handlers", role / "tasks", tmp_path / "tasks"):
        folder.mkdir(parents=True)
    source = Path("roles/orchestrator_gateway")
    handler = next(t for t in tasks(source / "handlers/main.yml") if t["name"] == "Restart gateway service")
    (role / "handlers/main.yml").write_text(yaml.safe_dump([handler]))
    restart = tasks(source / "tasks/restart.yml")
    restore = tasks("tasks/r5_restore.yml")
    events = tmp_path / "events"

    def event(name):
        return {"ansible.builtin.shell": f"echo {name} >> {{{{ events | quote }}}}"}

    # Keep the role's predicates and include paths. Substitute only local effects and responses.
    for step in restart + restore:
        if "ansible.builtin.systemd_service" in step:
            assert step["ansible.builtin.systemd_service"]["state"] == "restarted"
            step.clear()
            step.update(event("restart"))
        elif "ansible.builtin.uri" in step:
            if step["ansible.builtin.uri"].get("method") == "POST":
                assert step["ansible.builtin.uri"]["url"].endswith("/undrain")
                step.clear()
                step.update(event("readmit"))
            else:
                predicate = step["until"]
                step.clear()
                step["ansible.builtin.assert"] = {"that": [predicate]}
    (role / "tasks/restart.yml").write_text(yaml.safe_dump(restart))
    (tmp_path / "tasks/r5_restore.yml").write_text(yaml.safe_dump(restore))
    flush = next(t for group in tasks(source / "tasks/main.yml") for t in group.get("block", [])
                 if t["name"] == "Activate pending gateway changes before acceptance")
    change = {"ansible.builtin.copy": {"content": "release", "dest": "{{ stage }}/{{ item }}"},
              "loop": ["source", "unit"], "notify": handler["name"]}
    (role / "tasks/main.yml").write_text(yaml.safe_dump([change, flush]))
    worker_view = {"status": "healthy", "last_check_timestamp": "2026-12-15T00:00:01Z",
                   "drain": {"state": "drained", "since": 123, "inflight": 0}}
    view = {"workers": {"w": worker_view}, "release_id": "test",
            "scheduler": {"active_work": 0, "queued_work": 0}}
    drained = {**view, "status": "unavailable", "ready": False, "can_route": False,
               "gateway": {"status": "alive"}, "scheduler": {**view["scheduler"], "available_workers": 0}}
    play = tmp_path / "play.yml"
    for case in ("valid", "unchanged", "mismatch", "extra"):
        if case != "unchanged":
            (tmp_path / "unit").unlink(missing_ok=True)
        events.write_text("")
        (tmp_path / "gateway-state.json").write_text(json.dumps({"drained": {"w": 124 if case == "mismatch" else 123}}))
        fresh = {**drained, "workers": {**view["workers"]}}
        if case == "extra":
            fresh["workers"]["other"] = {"status": "healthy"}
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "roles": ["gateway"], "vars": {
                "ansible_python_interpreter": sys.executable, "events": str(events), "stage": str(tmp_path),
                "orchestrator_gateway_previous_activation": {"results": [{"content": "old"}]},
                "orchestrator_gateway_r5_prepared": True, "orchestrator_gateway_state_dir": str(tmp_path),
                "orchestrator_gateway_release_id": "test", "r5_targets": ["w"], "r5_owned": {"w": 123},
                "r5_before": {"w": "2026-12-15T00:00:00Z"},
                "orchestrator_gateway_r5_final": {"status": 503, "json": drained},
                "r5_fresh": {"status": 503, "json": fresh},
            },
        }]))
        run = subprocess.run(
            [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(play)],
            cwd=tmp_path, capture_output=True, text=True, timeout=40,
            env=dict(os.environ, ANSIBLE_BECOME="false", ANSIBLE_FILTER_PLUGINS=str(Path("filter_plugins").resolve())),
        )
        expected = {"valid": ["restart", "readmit"], "unchanged": [], "mismatch": [], "extra": ["restart"]}
        assert events.read_text().splitlines() == expected[case], run.stdout + run.stderr
        assert run.returncode == (2 if case in ("mismatch", "extra") else 0), run.stdout + run.stderr


def test_fully_drained_health_allows_owned_handoff(tmp_path):
    from filter_plugins.r5 import FilterModule, r5_ready

    runtime = OrchestratorRuntime(CapabilityRegistry([worker("w")]), {"w": InMemoryAdapter("ok")},
                                  EvidenceStore(tmp_path / "e.jsonl"), state_path=tmp_path / "state")
    runtime.health.probe_all()
    assert runtime.health.check()[0] == 200
    runtime.drain("w")
    runtime.health.probe_all()
    status, view = runtime.health.check()
    assert status == 503 and view["workers"]["w"]["healthy"]
    owned = runtime.admission.drained()
    assert r5_ready(view, owned, {"w": "2000-01-01T00:00:00Z"}, True)
    for path in ("roles/orchestrator_gateway/tasks/restart.yml", "tasks/r5_restore.yml"):
        task = next(t for t in tasks(path) if "ansible.builtin.uri" in t)
        assert 503 in task["ansible.builtin.uri"].get("status_code", [200])
        assert "r5_health_response" in task["until"]
    accepts = FilterModule().filters()["r5_health_response"]
    assert accepts({"status": 503, "json": view}, owned)
    assert not accepts({"status": 503, "json": {**view, "status": "draining"}}, owned)
    assert not accepts({"status": 503, "json": view}, {"other": 1})
    assert not accepts({"status": 503}, owned)
    assert not accepts({"status": 500, "json": view}, owned)
    runtime.undrain("w")
    assert runtime.health.check()[0] == 200


@pytest.mark.parametrize("created", [False, None, "true", True])
def test_r5_requires_own_receipt(created):
    from jinja2 import Environment

    step = next(t for t in tasks("tasks/r5_drain.yml") if t.get("register") == "r5_closed")
    failed = Environment().compile_expression(step["failed_when"])
    reply = dict(status="drained", worker_id="w", since=123)
    if created is not None:
        reply["created"] = created
    assert failed(item="w", r5_closed={"status": 200, "json": reply}) is (created is not True)


@pytest.mark.parametrize("observed", [123, 124])
def test_r5_idle_cannot_adopt_replacement(observed):
    from jinja2 import Environment
    from filter_plugins.r5 import r5_idle

    step = next(t for t in tasks("tasks/r5_drain.yml") if t.get("register") == "r5_proof")
    env = Environment()
    env.filters.update(r5_idle=r5_idle, extract=lambda key, data: data[key])
    view = {"workers": {"w": {"drain": {"state": "drained", "inflight": 0, "since": observed}}}}
    receipts = {"results": [{"item": "w", "json": {"since": 123}}]}
    assert env.compile_expression(step["until"])(r5_proof={"json": view}, r5_targets=["w"],
                                                  r5_gateway=False, r5_closed=receipts) is (observed == 123)


def test_r5_readmission_after_operator_replacement(tmp_path):
    from jinja2 import Environment

    gateway = OrchestratorRuntime(CapabilityRegistry([worker("w")]), {"w": InMemoryAdapter("ok")},
                                  EvidenceStore(tmp_path / "e.jsonl"), state_path=tmp_path / "state")
    owned = gateway.drain("w")["since"]
    step = next(t for t in tasks("tasks/r5_restore.yml") if t.get("register") == "r5_open")
    header = step["ansible.builtin.uri"]["headers"].get("X-AIHost-Drain-Since")

    def readmit(stamp):
        value = Environment().from_string(header).render(r5_owned={"w": stamp}, item="w") if header else None
        return gateway.undrain("w", expected_since=value)

    gateway.undrain("w")
    gateway.admission.drain("w", since=123.5)
    assert gateway.save_state()
    assert readmit(owned).get("http_status") == 409
    assert gateway.admission.drained() == {"w": 123.5}
    assert readmit(123.5)["status"] == "active"
