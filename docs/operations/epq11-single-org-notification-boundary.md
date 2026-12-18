# Single-organization AIOps notification boundary (EPQ-11)

**Scope:** This document declares the notification and incident-response boundary for the
single-organization deployment profile. It does not claim out-of-band paging or multi-tenant
incident routing.

## Primary notification boundary

1. **Prometheus/vmalert alert evaluation** (`observability/prometheus/rules/aihost.rules.yml`).
2. **Alertmanager** routing every alert to the authenticated gateway AIOps webhook
   (`roles/observability/templates/alertmanager.yml.j2` → `/aiops/webhook/api/v2/alerts`).
3. **Gateway AIOps webhook ingestion** and **controller incident journal**
   (`/var/lib/local-ai/incidents`, bounded episodic memory at `/var/lib/local-ai/aiops/memory.jsonl`).

The controller incident journal, Alertmanager and the authenticated gateway AIOps webhook are the
entire notification and escalation boundary. Alertmanager sends resolved notifications back through
the same authenticated webhook so incidents can reach `closed`.

## Explicitly not claimed

- External paging channels (PagerDuty, Slack, email, SMS) are intentionally unconfigured in the
  declared single-organization profile. No out-of-band delivery proof is claimed.
- Multi-organization or multi-tenant escalation policies are out of scope.
- No host-level high-availability or single-host failover claim is made.

## Alert-to-runbook and AIOps cause coverage

The machine-readable matrix is `assurance/evidence/epq11-alert-runbook-matrix.json`, generated from
the live rule set and `orchestrator_runtime/aiops.py` cause table by `scripts/epq_fault_drill.py`.
Every alert carries a `runbook_hint`; any AIOps cause without a matching production alert is
reported explicitly in the matrix rather than hidden.

## Drill evidence

`assurance/evidence/epq11-aiops-drill.json` records a bounded (<= 8 operations) in-process drill:
webhook-style alert ingestion → RCA episodic-memory lookup → `remediating` → `verifying` → `closed`
with dual health/canary/alert-resolution verification, bound to the signed release digest.
