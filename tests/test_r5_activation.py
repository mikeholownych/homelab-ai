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


def test_unverified_gateway_absence_cannot_exempt_a_live_strata_unit():
    text = Path("roles/strata_worker/tasks/instance.yml").read_text()
    assert "strata_worker_instance.service_name in ansible_facts.services" in text
    assert "strata_worker_retiring | length > 0" in text


def test_deployed_release_names_the_runtime_that_preserves_drain_stamps():
    from tests.test_gateway_release_identity import test_release_id_names_a_commit_or_exact_content_addressed_artifact

    for host, prefix in (("ai-5820-01", "t5820-gateway"), ("ai-ms-s1-max-01", "ms-s1-gateway")):
        test_release_id_names_a_commit_or_exact_content_addressed_artifact(host, prefix)
