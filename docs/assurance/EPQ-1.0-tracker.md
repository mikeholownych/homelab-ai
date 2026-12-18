# EPQ-1.0 assurance tracker

- Release gate: `L3-ENTERPRISE-PRODUCTION-READY`
- Satisfied: **5/16**
- Release manifest digest: `4ec1a57ce6e8222d47d5e55d16553828fea634db6fea97283c1ffb5502a9d7b0`
- System spec digest: `805c54021f15a2bdd71d4636fad1ea0098ca12f9170d96f5403347e76694a8dd`
- Generated at: `2026-12-18T00:00:00Z`

No claim is marked VERIFIED until release-bound, current, independently verified
evidence exists. This tracker is the authoritative machine state; it is regenerated
from `assurance/records/EPQ-*.json` by `scripts/assurance_case.py render-tracker`.

| Work package | State | Blockers |
|---|---|---|
| EPQ-01 | `VERIFIED` | — |
| EPQ-02 | `VERIFIED` | — |
| EPQ-03 | `EVIDENCE_PENDING` | `reconciliation approved snapshot is not bound to signed release provenance`, `no release-bound drift/idempotency evidence schema with SLO mapping` |
| EPQ-04 | `EVIDENCE_PENDING` | `hardware profile memory contradiction not reconciled with release-bound host evidence`, `firmware/ReBAR/PCIe/thermal acceptance is not indexed by evidence digest` |
| EPQ-05 | `EVIDENCE_PENDING` | `release signing key custody and rotation are not production-approved`, `production Vault unseal ceremony has no independent custody validation`, `access-control matrix is not bound to the authoritative spec` |
| EPQ-06 | `EVIDENCE_PENDING` | `production Vault restore/unseal ceremony is not completed`, `no release-bound backup/restore evidence record with retention verification` |
| EPQ-07 | `EVIDENCE_PENDING` | `features.model_registry is false on production hosts`, `deployed model bytes are not verified against artifact_digest at activation`, `capability evidence valid_until is not machine-enforced` |
| EPQ-08 | `EVIDENCE_PENDING` | `recovery and startup-recovery thresholds remain TBD in gateway-provider-qualification.md`, `no completed non-production qualification record for the exact release artifact`, `no independent external conformance suite result` |
| EPQ-09 | `EVIDENCE_PENDING` | `no release-bound failover/soak/restore evidence with SLO thresholds`, `sustained multi-failure campaign on the exact current release is not recorded` |
| EPQ-10 | `EVIDENCE_PENDING` | `3 of 77 current alert rules lack release-bound promtool verification (74/77 report)`, `AihostGatewayMetricsScrapeFailed is active on ai-ms-s1-max-01 (missing last_success metric)`, `no signed per-release evidence artifact binding rule/dashboard hashes and target health` |
| EPQ-11 | `EVIDENCE_PENDING` | `external paging channels are intentionally unconfigured in the declared single-org scope`, `no out-of-band delivery proof`, `runbook-to-alert mapping and incident MTTR thresholds are not release-bound`, `no current-release incident/chaos drill evidence` |
| EPQ-12 | `EVIDENCE_PENDING` | `no current-release latency/throughput/VRAM/context envelope enforced as a gate`, `historical benchmark evidence is not uniformly bound to current digests` |
| EPQ-13 | `EVIDENCE_PENDING` | `no verified current-release-bound 3,518-test baseline artifact (only 3,516+ narrative)`, `no signed release pipeline with SBOM/provenance attestation job`, `test results are not automatically bound to a release candidate digest` |
| EPQ-14 | `VERIFIED` | — |
| EPQ-15 | `VERIFIED` | — |
| EPQ-16 | `VERIFIED` | — |
