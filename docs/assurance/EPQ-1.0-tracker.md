# EPQ-1.0 assurance tracker

- Release gate: `L3-ENTERPRISE-PRODUCTION-READY`
- Satisfied: **11/16**
- Release manifest digest: `4e192edfa1a5a200da824709f26de0b4f53f80ae38b33c19a53321f22bbcf82b`
- System spec digest: `51d0999866666da9c42ef96ead3925cb3ff44694c4737967da198e188ce6ca4f`
- Generated at: `2026-12-18T00:00:00Z`

No claim is marked VERIFIED until release-bound, current, independently verified
evidence exists. This tracker is the authoritative machine state; it is regenerated
from `assurance/records/EPQ-*.json` by `scripts/assurance_case.py render-tracker`.

| Work package | State | Blockers |
|---|---|---|
| EPQ-01 | `VERIFIED` | — |
| EPQ-02 | `VERIFIED` | — |
| EPQ-03 | `VERIFIED` | — |
| EPQ-04 | `VERIFIED` | — |
| EPQ-05 | `EVIDENCE_PENDING` | `release signing key custody and rotation are not production-approved`, `production Vault unseal ceremony has no independent custody validation`, `access-control matrix is not bound to the authoritative spec` |
| EPQ-06 | `EVIDENCE_PENDING` | `production Vault restore/unseal ceremony is not completed`, `no release-bound backup/restore evidence record with retention verification` |
| EPQ-07 | `VERIFIED` | — |
| EPQ-08 | `VERIFIED` | — |
| EPQ-09 | `VERIFIED` | — |
| EPQ-10 | `EVIDENCE_PENDING` | `3 of 77 current alert rules lack release-bound promtool verification (74/77 report)`, `AihostGatewayMetricsScrapeFailed is active on ai-ms-s1-max-01 (missing last_success metric)`, `no signed per-release evidence artifact binding rule/dashboard hashes and target health` |
| EPQ-11 | `VERIFIED` | — |
| EPQ-12 | `EVIDENCE_PENDING` | `no current-release latency/throughput/VRAM/context envelope enforced as a gate`, `historical benchmark evidence is not uniformly bound to current digests` |
| EPQ-13 | `EVIDENCE_PENDING` | `no verified current-release-bound 3,518-test baseline artifact (only 3,516+ narrative)`, `no signed release pipeline with SBOM/provenance attestation job`, `test results are not automatically bound to a release candidate digest` |
| EPQ-14 | `VERIFIED` | — |
| EPQ-15 | `VERIFIED` | — |
| EPQ-16 | `VERIFIED` | — |
