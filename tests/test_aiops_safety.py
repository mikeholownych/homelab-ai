"""Phase 1 safety foundation: cluster action budget, active mutex and deploy-lease deferral."""
from __future__ import annotations

import json
import threading

from orchestrator_runtime import remediation


def _row(uid: str, host: str = "ai-5820-01", device: str = "b0-live-minicpm5-gpu0",
         cause: str = "worker_unhealthy") -> dict:
    return dict(id=uid, host=host, device=device, root_cause=cause, status="active")


def test_per_host_restart_limit_manual_review_and_metric(tmp_path):
    audit = tmp_path / "audit.jsonl"
    state = tmp_path / "state"
    calls = []
    args = dict(apply=True, state_dir=state)

    first = remediation.remediate(_row("a" * 64), audit, lambda *a: calls.append(a), lambda _: 200, now=10, **args)
    second = remediation.remediate(_row("b" * 64, device="b0-live-strata-deep-worker"),
                                   audit, lambda *a: calls.append(a), lambda _: 200, now=620, **args)
    third = remediation.remediate(_row("c" * 64), audit, lambda *a: calls.append(a), lambda _: 200, now=1230, **args)
    assert [first["outcome"], second["outcome"]] == ["executed", "executed"]
    assert third["outcome"] == "manual_review"
    assert third["reason"].startswith("budget_exhausted:")
    assert "host_restart_limit" in third["reason"]
    assert len(calls) == 2
    status = remediation.budget_status(state, now=31)
    assert status["active_actions"] == 0
    assert status["host_actions_last_hour"]["ai-5820-01"] == 2
    assert status["suppressed_total"] == 1
    text = remediation.prometheus_metrics(state, now=31)
    assert "aihost_aiops_budget_suppressed_total 1" in text
    assert "aihost_aiops_cluster_actions_last_hour 2" in text


def test_cluster_action_limit_across_hosts(tmp_path):
    audit = tmp_path / "audit.jsonl"
    state = tmp_path / "state"
    args = dict(apply=True, state_dir=state)
    rows = [
        _row("a" * 64, host="ai-5820-01", device="b0-live-minicpm5-gpu0"),
        _row("b" * 64, host="ai-5820-01", device="b0-live-strata-deep-worker"),
        _row("c" * 64, host="ai-ms-s1-max-01", device="ms-s1-hrx-loom-qwen4"),
        _row("d" * 64, host="ai-ms-s1-max-01", device="ms-s1-hrx-loom-qwen4", cause="gpu_driver_fault"),
    ]
    outcomes = []
    for i, row in enumerate(rows):
        outcomes.append(remediation.remediate(row, audit, lambda *a: None, lambda _: 200,
                                              now=100 + i * 600, **args))
    assert [item["outcome"] for item in outcomes[:3]] == ["executed"] * 3
    assert outcomes[3]["outcome"] == "manual_review"
    assert "cluster_action_limit" in outcomes[3]["reason"]
    assert remediation.budget_status(state, now=2000)["cluster_actions_last_hour"] == 3


def test_concurrent_drain_mutex_suppresses_second_action(tmp_path):
    state = tmp_path / "state"
    entered = threading.Event()
    release = threading.Event()
    results = {}

    def hold(*_):
        entered.set()
        assert release.wait(5)

    def first():
        results["first"] = remediation.remediate(
            _row("a" * 64, host="ai-5820-01", device="b0-live-minicpm5-gpu0"),
            tmp_path / "audit-a.jsonl", hold, lambda _: 200, apply=True, now=100, state_dir=state)

    thread = threading.Thread(target=first)
    thread.start()
    assert entered.wait(5)
    second = remediation.remediate(
        _row("b" * 64, host="ai-ms-s1-max-01", device="ms-s1-hrx-loom-qwen4"),
        tmp_path / "audit-b.jsonl", lambda *_: None, lambda _: 200, apply=True, now=101, state_dir=state)
    assert second["outcome"] == "manual_review"
    assert "active_action_in_progress" in second["reason"]
    release.set()
    thread.join(5)
    assert results["first"]["outcome"] == "executed"
    assert remediation.budget_status(state, now=102)["active_actions"] == 0


def test_active_deploy_lease_defers_without_consuming_budget(tmp_path):
    audit = tmp_path / "audit.jsonl"
    state = tmp_path / "state"
    lease_dir = tmp_path / "run-aihost"
    lease_dir.mkdir()
    lease = lease_dir / "deploy.lease"
    lease.write_text(json.dumps({"owner": "deploy", "expires": 1000}))
    calls = []
    row = _row("a" * 64)
    lease_checker = lambda: remediation.deploy_lease_active(now=500, lease_dirs=[lease_dir])
    deferred = remediation.remediate(row, audit, lambda *a: calls.append(a), lambda _: 200,
                                     apply=True, now=500, state_dir=state, lease_checker=lease_checker)
    assert deferred["outcome"] == "deferred_deploy_lease"
    assert calls == []
    assert remediation.budget_status(state, now=500)["cluster_actions_last_hour"] == 0
    assert remediation.budget_status(state, now=500)["suppressed_total"] == 0
    lease.unlink()
    executed = remediation.remediate(row, audit, lambda *a: calls.append(a), lambda _: 200,
                                     apply=True, now=501, state_dir=state, lease_checker=lease_checker)
    assert executed["outcome"] == "executed"
    assert len(calls) == 1
    records = [json.loads(line) for line in audit.read_text().splitlines()]
    assert [r["outcome"] for r in records] == ["deferred_deploy_lease", "reserved", "executed"]


def test_expired_deploy_lease_is_ignored(tmp_path):
    lease_dir = tmp_path / "run-aihost"
    lease_dir.mkdir()
    (lease_dir / "manual-deploy.json").write_text(json.dumps({"owner": "deploy", "expires": 100}))
    assert not remediation.deploy_lease_active(now=200, lease_dirs=[lease_dir])
    (lease_dir / "manual-deploy.json").write_text(json.dumps({"owner": "deploy", "expires": 300}))
    assert remediation.deploy_lease_active(now=200, lease_dirs=[lease_dir])
