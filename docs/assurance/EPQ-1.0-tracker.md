# EPQ-1.0 assurance tracker

- Release gate: `L3-ENTERPRISE-PRODUCTION-READY`
- Satisfied: **0/16**
- Release manifest digest: `4ec1a57ce6e8222d47d5e55d16553828fea634db6fea97283c1ffb5502a9d7b0`
- System spec digest: `805c54021f15a2bdd71d4636fad1ea0098ca12f9170d96f5403347e76694a8dd`
- Generated at: `2026-12-18T00:00:00Z`

No claim is marked VERIFIED until release-bound, current, independently verified
evidence exists. This tracker is the authoritative machine state; it is regenerated
from `assurance/records/EPQ-*.json` by `scripts/assurance_case.py render-tracker`.

| Work package | State | Blockers |
|---|---|---|
| EPQ-01 | `NOT_ESTABLISHED` | `no release-bound parity attestation covering every spec cross-reference`, `unsupported-configuration registry not enforced by deployment or routing code` |
| EPQ-02 | `EVIDENCE_PENDING` | `production signing key custody and rotation authority are not established`, `features.model_registry is false on both production hosts`, `deployment-time signature verification is not activated on hosts` |
| EPQ-03 | `EVIDENCE_PENDING` | `reconciliation approved snapshot is not bound to signed release provenance`, `no release-bound drift/idempotency evidence schema with SLO mapping` |
| EPQ-04 | `EVIDENCE_PENDING` | `hardware profile memory contradiction not reconciled with release-bound host evidence`, `firmware/ReBAR/PCIe/thermal acceptance is not indexed by evidence digest` |
| EPQ-05 | `EVIDENCE_PENDING` | `release signing key custody and rotation are not production-approved`, `production Vault unseal ceremony has no independent custody validation`, `access-control matrix is not bound to the authoritative spec` |
| EPQ-06 | `EVIDENCE_PENDING` | `production Vault restore/unseal ceremony is not completed`, `no release-bound backup/restore evidence record with retention verification` |
| EPQ-07 | `EVIDENCE_PENDING` | `features.model_registry is false on production hosts`, `deployed model bytes are not verified against artifact_digest at activation`, `capability evidence valid_until is not machine-enforced` |
| EPQ-08 | `EVIDENCE_PENDING` | `capability matrix is not a release-bound section of the authoritative spec`, `no independent external conformance suite result` |
| EPQ-09 | `EVIDENCE_PENDING` | `no release-bound failover/soak/restore evidence with SLO thresholds`, `sustained multi-failure campaign on the exact current release is not recorded` |
| EPQ-10 | `EVIDENCE_PENDING` | `no formal SLO/error-budget and alert coverage matrix bound to the release`, `no generated per-release evidence artifact of rule/dashboard hashes and target health` |
| EPQ-11 | `EVIDENCE_PENDING` | `out-of-band paging/escalation delivery is not verified`, `runbook-to-alert mapping and incident MTTR thresholds are not release-bound`, `no live incident/chaos drill evidence on the current release` |
| EPQ-12 | `EVIDENCE_PENDING` | `no current-release latency/throughput/VRAM/context envelope enforced as a gate`, `historical benchmark evidence is not uniformly bound to current digests` |
| EPQ-13 | `EVIDENCE_PENDING` | `no signed release pipeline with SBOM/provenance attestation job`, `test/evidence results are not automatically bound to a release candidate digest` |
| EPQ-14 | `EVIDENCE_PENDING` | `release promotion is not gated on signed manifest verification plus 16/16 assurance`, `no unified machine-readable change record linked to evidence digest` |
| EPQ-15 | `EVIDENCE_PENDING` | `documentation is not semantically verified against inventory/spec`, `runbook coverage map per alert/incident and EPQ claim is absent` |
| EPQ-16 | `NOT_ESTABLISHED` | `0/16 claims are VERIFIED`, `tracker is a truthful seed state`, `no signed assurance-case bundle in release artifacts`, `CI release gate refuses promotion until all claims are independently verified` |
