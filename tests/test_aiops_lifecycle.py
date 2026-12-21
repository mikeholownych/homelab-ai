"""Closed-loop incident lifecycle and bounded incident memory tests."""
from __future__ import annotations

import json
import runpy
import subprocess

import pytest

from orchestrator_runtime.aiops import Correlator, IncidentMemory, public_incident
from orchestrator_runtime import remediation


def _alert(uid_host="h", worker="w", name="worker_unhealthy", starts="1970-01-01T00:00:10Z"):
    return {"labels": {"alertname": name, "host": uid_host, "worker_id": worker},
            "status": "firing", "startsAt": starts}


def _open(tmp_path, *, alert=None, now=10):
    c = Correlator(tmp_path / "incidents", tmp_path / "none", memory_path=tmp_path / "aiops/memory.jsonl")
    row, = c.update([alert or _alert()], now)
    assert row["state"] == "open" and row["status"] == "active"
    return c, row


def test_closed_loop_state_machine_requires_dual_signal(tmp_path):
    c, row = _open(tmp_path)
    uid = row["id"]
    remediating = c.mark_remediating(uid, "restart:aihost-llama-gpu0.service", now=20)
    assert remediating["state"] == "remediating" and remediating["status"] == "active"
    verifying = c.mark_verifying(
        uid, "restart:aihost-llama-gpu0.service", now=30,
        pre_journal="pre-unit-log", post_journal="post-unit-log", rca_context="rca-summary")
    assert verifying["state"] == "verifying"
    assert verifying["verification_deadline"] == 150
    assert verifying["pre_post_journal"] == {"pre": "pre-unit-log", "post": "post-unit-log"}
    # Probes healthy but the triggering alert is still firing: not closed yet.
    c.verify(uid, health_ok=True, canary_ok=True, alert_resolved=False, now=40)
    still = json.loads((tmp_path / "incidents" / f"incident-{uid}.json").read_text())
    assert still["state"] == "verifying" and still["status"] == "active"
    # Both probes and alert-resolution confirm: CLOSED.
    closed = c.verify(uid, health_ok=True, canary_ok=True, alert_resolved=True, now=50)
    assert closed["state"] == "closed" and closed["status"] == "resolved"
    assert closed["outcome"] == "verified_closed" and closed["closed_at"] == 50
    public = public_incident(closed, 51)
    assert public["state"] == "closed"
    memory = IncidentMemory(tmp_path / "aiops/memory.jsonl")
    records = memory.records()
    assert records[-1]["outcome"] == "verified_closed"
    assert records[-1]["worker"] == "w" and records[-1]["cause"] == "worker_unhealthy"
    assert records[-1]["mttr_seconds"] == 40
    assert records[-1]["pre_post_journal"]["post"] == "post-unit-log"


def test_failed_post_action_probe_escalates_manual_review_with_context(tmp_path):
    c, row = _open(tmp_path, alert=_alert(worker="w2"))
    uid = row["id"]
    c.mark_remediating(uid, "restart:aihost-llama-gpu0.service", now=20)
    c.mark_verifying(uid, "restart:aihost-llama-gpu0.service", now=30,
                     pre_journal="before", post_journal="after", rca_context="rca evidence")
    failed = c.verify(uid, health_ok=False, canary_ok=True, alert_resolved=True, now=40)
    assert failed["state"] == "manual_review" and failed["status"] == "active"
    assert failed["reason"] == "verification_failed"
    assert failed["remediation_frozen"] is True
    assert failed["outcome"] == "escalated_failed"
    assert failed["pre_post_journal"] == {"pre": "before", "post": "after"}
    assert failed["rca_context"] == "rca evidence"
    assert remediation.plan(public_incident(failed, 41)) is None
    records = IncidentMemory(tmp_path / "aiops/memory.jsonl").records()
    assert records[-1]["outcome"] == "escalated_failed"


def test_flap_refire_within_15_minutes_escalates_and_freezes_target(tmp_path):
    c, row = _open(tmp_path, alert=_alert(starts="1970-01-01T00:00:10Z"))
    uid = row["id"]
    c.mark_remediating(uid, "restart:aihost-llama-gpu0.service", now=20)
    c.mark_verifying(uid, "restart:aihost-llama-gpu0.service", now=30,
                     pre_journal="pre", post_journal="post", rca_context="prior rca")
    closed = c.verify(uid, health_ok=True, canary_ok=True, alert_resolved=True, now=100)
    assert closed["state"] == "closed" and closed["closed_at"] == 100
    # Re-fire 100s later, within the 15-minute flap window.
    refire = _alert(starts="1970-01-01T00:03:20Z")
    rows = c.update([refire], 200)
    active = next(r for r in rows if r["status"] == "active")
    assert active["state"] == "manual_review"
    assert active["flap_detected"] is True and active["reason"] == "flap_detected"
    assert active["remediation_frozen"] is True
    assert active["pre_post_journal"] == {"pre": "pre", "post": "post"}
    assert active["rca_context"] == "prior rca"
    assert remediation.plan(public_incident(active, 201)) is None


def test_verification_window_expiry_escalates(tmp_path):
    c, row = _open(tmp_path, alert=_alert(worker="w3"))
    uid = row["id"]
    c.mark_verifying(uid, "restart:aihost-llama-gpu0.service", now=30)
    rows = c.update([_alert(worker="w3")], 151)
    escalated = next(r for r in rows if r["id"] == uid)
    assert escalated["state"] == "manual_review"
    assert escalated["reason"] == "verification_timeout"
    assert escalated["remediation_frozen"] is True


def test_incident_memory_bounded_retention_and_retrieval(tmp_path):
    path = tmp_path / "aiops/incident-memory.jsonl"
    memory = IncidentMemory(path, max_records=3)
    for index in range(5):
        memory.add({
            "incident_id": f"{index:064x}", "host": "ai-5820-01", "worker": "b0-live-minicpm5-gpu0",
            "cause": "worker_unhealthy", "timestamp": 100 + index, "outcome": "verified_closed",
            "action_taken": f"restart:unit-{index}", "mttr_seconds": 10 + index,
            "annotations": {"summary": f"incident {index}", "private": "drop"},
            "rca_signatures": [f"sig-{index}"],
        })
    records = memory.records()
    assert [r["incident_id"] for r in records] == [f"{i:064x}" for i in range(2, 5)]
    assert records[0]["annotations"] == {"summary": "incident 2"}
    top = memory.query("ai-5820-01", "b0-live-minicpm5-gpu0", "worker_unhealthy", limit=3)
    assert len(top) == 3 and top[0]["action_taken"] == "restart:unit-4"
    summary = memory.summary("ai-5820-01", "b0-live-minicpm5-gpu0", "worker_unhealthy")
    assert "3 prior matches" in summary
    assert "last action restart:unit-4" in summary
    assert "success rate 100% (3/3)" in summary
    assert "median MTTR 13s" in summary
    # Byte bound is enforced by pruning oldest records atomically.
    small = IncidentMemory(tmp_path / "small.jsonl", max_bytes=600, max_records=100)
    for index in range(8):
        small.add({"incident_id": f"{index:064x}", "host": "h", "worker": "w", "cause": "c",
                   "timestamp": 100 + index, "outcome": "verified_closed",
                   "action_taken": "restart:unit", "mttr_seconds": 5, "rca_signatures": ["x" * 60]})
    assert (tmp_path / "small.jsonl").stat().st_size <= 600
    kept = small.records()
    assert kept and kept[-1]["incident_id"] == f"{7:064x}"


def test_rca_injects_historical_context_into_evidence_and_payload(tmp_path, monkeypatch):
    memory = IncidentMemory(tmp_path / "memory.jsonl")
    for index, outcome in enumerate(("verified_closed", "verified_closed", "escalated_failed")):
        memory.add({
            "incident_id": f"{index:064x}", "host": "ai-5820-01",
            "worker": "b0-live-minicpm5-gpu0", "cause": "worker_unhealthy",
            "timestamp": 100 + index, "outcome": outcome,
            "action_taken": "restart:aihost-llama-gpu0.service",
            "mttr_seconds": 20 + index,
        })
    rca = runpy.run_path("scripts/aiops-rca")
    monkeypatch.setitem(rca["context"].__globals__, "MEMORY", memory)
    row = dict(id="a" * 64, host="ai-5820-01", start=1, status="active",
               root_cause="worker_unhealthy", device="b0-live-minicpm5-gpu0")
    calls = []

    def lookup(host, path, payload=None):
        calls.append((host, path, payload))
        if payload is None:
            return {"incidents": [row]}
        return {**row, "historical_context": payload["historical_context"]}

    monkeypatch.setitem(rca["context"].__globals__, "request", lookup)
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: "{}")
    evidence = rca["context"]("ai-5820-01", row["id"])
    assert "3 prior matches" in evidence["historical_context"]
    assert "success rate 67% (2/3)" in evidence["historical_context"]
    assert evidence["incident"]["historical_context"] == evidence["historical_context"]
    rca["inject_historical_context"]("ai-5820-01", row["id"], evidence["historical_context"])
    assert calls[-1][1] == f"/aiops/incidents/{row['id']}/state"
    assert "3 prior matches" in calls[-1][2]["historical_context"]


def test_reconcile_workers_resolves_retired_worker_incidents(tmp_path):
    c = Correlator(tmp_path / "incidents", tmp_path / "none",
                   memory_path=tmp_path / "aiops/memory.jsonl")

    # Open incidents: one for a retired worker, one for an active worker
    retired = c.update([_alert(worker="b0-live-minicpm5-gpu0")], now=100)[0]["id"]
    active = c.update([_alert(worker="b0-live-ornith15-gpu0")], now=100)[0]["id"]

    resolved = c.reconcile_workers({"b0-live-ornith15-gpu0"}, now=200)

    assert len(resolved) == 1
    assert resolved[0]["id"] == retired
    assert resolved[0]["state"] == "closed"
    assert resolved[0]["status"] == "resolved"
    assert resolved[0]["reason"] == "worker_retired"
    assert resolved[0]["outcome"] == "worker_retired"

    # Active worker incident remains open
    row = json.loads((tmp_path / "incidents" / f"incident-{active}.json").read_text())
    assert row["state"] == "open" and row["status"] == "active"


def test_reconcile_workers_no_op_when_all_active(tmp_path):
    c = Correlator(tmp_path / "incidents", tmp_path / "none")
    row = c.update([_alert(worker="b0-live-ornith15-gpu0")], now=100)[0]
    resolved = c.reconcile_workers({"b0-live-ornith15-gpu0"}, now=200)
    assert resolved == []
    row = json.loads((tmp_path / "incidents" / f"incident-{row['id']}.json").read_text())
    assert row["state"] == "open" and row["status"] == "active"


def test_reconcile_workers_empty_active_set_resolves_all(tmp_path):
    c = Correlator(tmp_path / "incidents", tmp_path / "none")
    rows = c.update([
        _alert(worker="w1", name="worker_unhealthy"),
        _alert(worker="w2", name="worker_unhealthy"),
    ], now=100)
    ids = {r["id"] for r in rows}
    resolved = c.reconcile_workers(set(), now=200)
    assert len(resolved) == 2
    assert {r["id"] for r in resolved} == ids
