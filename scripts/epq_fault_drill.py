#!/usr/bin/env python3
"""Bounded EPQ Wave 3b fault drill (<= 8 probe operations per burst).

Exercises, entirely in-process with no host mutation:
  1. sticky/auto failover when the Loom pool circuit breaker is open (EPQ-09),
  2. circuit breaker closed -> open -> half-open -> closed recovery (EPQ-09),
  3. AIOps alert ingestion -> RCA/episodic memory lookup -> VERIFYING -> CLOSED
     lifecycle and the alert-to-runbook coverage matrix (EPQ-11).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from orchestrator_runtime.aiops import CAUSES, Correlator, IncidentMemory  # noqa: E402
from orchestrator_runtime.circuit_breaker import CircuitBreaker, CircuitBreakerRegistry, CircuitState  # noqa: E402
from orchestrator_runtime.routing import Router  # noqa: E402

RULES = ROOT / "observability/prometheus/rules/aihost.rules.yml"
MAX_BURST = 8


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()


def release_digest(spec_path: Path) -> str:
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    return str(spec.get("release_binding", {}).get("release_manifest_digest") or "")


def drill_failover() -> tuple[dict, int]:
    breakers = CircuitBreakerRegistry(pool_failure_threshold=1, recovery_timeout=15.0)
    router = Router.from_config(
        [{"id": "loom-sticky", "match": {}, "pool": "loom", "fallback": ["deep"]}],
        circuit_breakers=breakers,
    )
    # Simulate Loom unavailable: trip the pool breaker after one failure.
    breakers.pool_breaker("loom").record_failure(TimeoutError("simulated loom outage"))
    operations = 1
    decision = router.decide(
        model="engineering/auto", task_class=None, has_tools=False, prompt_tokens=8,
        pool_load={"loom": {"active": 0, "capacity": 64}, "deep": {"active": 0, "capacity": 1}},
    )
    operations += 1
    ok = decision.pool == "deep" and decision.breaker_failover is True
    return {
        "status": "PASS" if ok else "FAIL",
        "simulated_failure": "loom pool circuit breaker open",
        "selected_pool": decision.pool,
        "fallback": list(decision.fallback),
        "breaker_failover": decision.breaker_failover,
        "reason": decision.reason,
        "burst_operations": operations,
    }, operations


def drill_breaker() -> tuple[dict, int]:
    transitions: list[dict] = []

    def on_change(name, old, new, reason):
        transitions.append({"name": name, "from": old.value, "to": new.value, "reason": reason})

    breaker = CircuitBreaker(
        "pool:loom", failure_threshold=3, recovery_timeout=0.05,
        half_open_probes_required=2, on_state_change=on_change,
    )
    operations = 0
    for _ in range(3):
        breaker.record_failure(RuntimeError("simulated worker error"))
        operations += 1
    opened_state = breaker.state.value
    blocked_while_open = not breaker.allow_request()
    operations += 1
    time.sleep(0.08)
    half_open_state = breaker.state.value
    operations += 1
    for _ in range(2):
        breaker.record_success()
        operations += 1
    closed_state = breaker.state.value
    ok = (
        opened_state == CircuitState.OPEN.value
        and blocked_while_open
        and half_open_state == CircuitState.HALF_OPEN.value
        and closed_state == CircuitState.CLOSED.value
        and [t["to"] for t in transitions] == ["open", "half_open", "closed"]
    )
    return {
        "status": "PASS" if ok else "FAIL",
        "saw_open": opened_state == CircuitState.OPEN.value,
        "blocked_while_open": blocked_while_open,
        "saw_half_open": half_open_state == CircuitState.HALF_OPEN.value,
        "recovered_closed": closed_state == CircuitState.CLOSED.value,
        "transitions": transitions,
        "burst_operations": operations,
    }, operations


def drill_aiops() -> tuple[dict, int]:
    with tempfile.TemporaryDirectory(prefix="epq-aiops-") as workspace:
        root = Path(workspace)
        memory_path = root / "aiops/memory.jsonl"
        memory = IncidentMemory(memory_path)
        # Seed bounded episodic memory with one prior verified incident for RCA.
        memory.add({
            "host": "ai-5820-01", "worker": "ms-s1-hrx-loom-qwen4-peer",
            "cause": "worker_unhealthy", "outcome": "verified_closed",
            "action_taken": "restart:aihost-hrx-loom.service", "mttr_seconds": 40.0,
        })
        correlator = Correlator(root / "incidents", root / "traces", memory_path=memory_path)
        alert = {
            "labels": {
                "alertname": "worker_unhealthy", "host": "ai-5820-01",
                "worker_id": "ms-s1-hrx-loom-qwen4-peer",
            },
            "status": "firing", "startsAt": "1970-01-01T00:00:10Z",
        }
        operations = 0
        row, = correlator.update([alert], now=10)
        operations += 1  # ingestion operation
        uid = row["id"]
        host = row["host"]
        worker = row["device"]
        cause = row["root_cause"]
        episodic = memory.query(host, worker, cause, limit=3)
        operations += 1  # memory lookup
        rca_context = memory.summary(host, worker, cause)
        states = [row["state"]]
        remediating = correlator.mark_remediating(uid, "restart:aihost-hrx-loom.service", now=20)
        operations += 1
        states.append(remediating["state"])
        verifying = correlator.mark_verifying(
            uid, "restart:aihost-hrx-loom.service", now=30,
            pre_journal="pre-unit-log", post_journal="post-unit-log", rca_context=rca_context,
        )
        states.append(verifying["state"])
        controls = verifying.get("remediation_frozen")
        closed = correlator.verify(uid, health_ok=True, canary_ok=True, alert_resolved=True, now=50)
        operations += 1
        states.append(closed["state"])
        records = memory.records()
        latest = records[-1]
        mttr_seconds = latest.get("mttr_seconds")
        ok = (
            states == ["open", "remediating", "verifying", "closed"]
            and closed["state"] == "closed"
            and closed["status"] == "resolved"
            and closed["outcome"] == "verified_closed"
            and closed.get("closed_at") == 50
            and mttr_seconds == 40
            and bool(episodic)
            and bool(rca_context)
            and latest.get("outcome") == "verified_closed"
        )
        return {
            "status": "PASS" if ok else "FAIL",
            "lifecycle_states": states,
            "episodic_memory_matches": len(episodic),
            "rca_context": rca_context,
            "outcome": closed.get("outcome"),
            "closed_at": closed.get("closed_at"),
            "mttr_seconds": mttr_seconds,
            "verification": closed.get("verification"),
            "remediation_frozen_snapshot": controls,
            "burst_operations": operations,
            "notification_boundary": {
                "primary": ["controller incident journal", "Alertmanager", "gateway AIOps webhook (authenticated)"],
                "external_paging": "intentionally unconfigured in single-organization scope",
                "out_of_band_delivery_claimed": False,
            },
        }, operations


def alert_runbook_matrix() -> dict:
    data = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    rows = []
    for group in data.get("groups", []):
        for rule in group.get("rules", []):
            if "alert" not in rule:
                continue
            annotations = rule.get("annotations", {}) or {}
            labels = rule.get("labels", {}) or {}
            hint = str(annotations.get("runbook_hint") or labels.get("runbook") or "")
            rows.append({
                "alertname": rule["alert"],
                "group": group.get("name"),
                "severity": labels.get("severity"),
                "summary": annotations.get("summary"),
                "runbook_hint": hint,
                "has_runbook_mapping": bool(hint),
            })
    rows.sort(key=lambda item: item["alertname"])
    mapped = sum(1 for row in rows if row["has_runbook_mapping"])
    # AIOps cause-to-alert coverage derived from the runtime cause table.
    cause_rows = []
    known = set()
    for row in rows:
        low = row["alertname"].lower()
        known.add(low)
        known.add(low.removeprefix("aihost"))
    for cause, names in sorted(CAUSES.items()):
        matched = sorted(name for name in names if name in known)
        cause_rows.append({
            "cause": cause,
            "declared_aliases": list(names),
            "matched_alerts": matched,
            "covered": bool(matched),
        })
    uncovered = [item["cause"] for item in cause_rows if not item["covered"]]
    return {
        "schema_version": "1.0.0",
        "rulings_file": str(RULES.relative_to(ROOT)),
        "alert_count": len(rows),
        "mapped_count": mapped,
        "mapping_coverage": round(mapped / len(rows), 4) if rows else 0.0,
        "alerts": rows,
        "aiops_causes": cause_rows,
        "aiops_cause_coverage": round(
            sum(1 for item in cause_rows if item["covered"]) / len(cause_rows), 4
        ) if cause_rows else 0.0,
        "uncovered_causes": uncovered,
        "all_causes_covered": not uncovered,
        # Every production alert must map to a runbook hint. Cause coverage is
        # reported honestly (including uncovered causes) rather than inflated.
        "ok": bool(rows) and mapped == len(rows),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, default=ROOT / "spec/aihost-system.spec.yml")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "assurance/evidence")
    args = parser.parse_args(argv)
    head = git_head()
    release = release_digest(args.spec)
    now = datetime.now(timezone.utc).isoformat()

    failover, ops1 = drill_failover()
    breaker, ops2 = drill_breaker()
    aiops, ops3 = drill_aiops()
    matrix = alert_runbook_matrix()
    _total_ops = ops1 + ops2 + ops3
    bounded_ok = max(ops1, ops2, ops3) <= MAX_BURST
    epq09_ok = failover["status"] == "PASS" and breaker["status"] == "PASS" and bounded_ok
    epq11_ok = aiops["status"] == "PASS" and matrix["ok"] and bounded_ok

    epq09 = {
        "schema_version": "1.0.0",
        "evidence_id": "EPQ-WAVE3B-FAULT-DRILL",
        "generated_at": now,
        "baseline_head": head,
        "release_manifest_digest": release,
        "bounds": {"max_operations_per_burst": MAX_BURST, "max_observed_burst": max(ops1, ops2),
                   "no_host_mutation": True},
        "scenarios": {
            "sticky_failover_loom_unavailable": failover,
            "circuit_breaker_recovery": breaker,
        },
        "ok": epq09_ok,
    }
    epq11 = {
        "schema_version": "1.0.0",
        "evidence_id": "EPQ-WAVE3B-AIOPS-DRILL",
        "generated_at": now,
        "baseline_head": head,
        "release_manifest_digest": release,
        "bounds": {"max_operations_per_burst": MAX_BURST, "max_observed_burst": max(ops3, 1),
                   "no_host_mutation": True},
        "scenario": aiops,
        "alert_runbook_matrix_file": "assurance/evidence/epq11-alert-runbook-matrix.json",
        "alert_runbook_coverage": matrix["mapping_coverage"],
        "aiops_cause_coverage": matrix["aiops_cause_coverage"],
        "ok": epq11_ok,
    }
    matrix_doc = {
        **matrix,
        "schema_version": "1.0.0",
        "evidence_id": "EPQ-WAVE3B-ALERT-RUNBOOK-MATRIX",
        "generated_at": now,
        "baseline_head": head,
        "release_manifest_digest": release,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "epq09-fault-drill.json").write_text(
        json.dumps(epq09, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (args.output_dir / "epq11-aiops-drill.json").write_text(
        json.dumps(epq11, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (args.output_dir / "epq11-alert-runbook-matrix.json").write_text(
        json.dumps(matrix_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "epq09_ok": epq09_ok, "epq11_ok": epq11_ok,
        "bursts": {"failover": ops1, "breaker": ops2, "aiops": ops3},
        "alert_count": matrix["alert_count"], "mapped": matrix["mapped_count"],
        "cause_coverage": matrix["aiops_cause_coverage"],
    }, sort_keys=True))
    return 0 if epq09_ok and epq11_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
