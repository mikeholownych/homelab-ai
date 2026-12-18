# Local AI Documentation Index

The documents in this directory describe the architecture, runbooks, and
reference material for the Local AI homelab (`aihost`). Files are grouped by
purpose; this index is the definitive map, individual files are also linked
from the relevant `README.md` sections, and coverage is contract-tested by
`tests/test_documentation_contract.py`.

## Design and architecture
- [`architecture.md`](architecture.md) — Configuration-as-Code end-to-end flow (Vault → inventory → playbooks → evidence).
- [`system-spec.md`](system-spec.md) — Generated authoritative system specification (hardware, hosts, engines, models, envelopes, routes, API capabilities, unsupported configurations).
- [`release-integrity.md`](release-integrity.md) — EPQ-02 signed release manifest, CycloneDX SBOM, attestations, and fail-closed verification modes.
- [`clustering.md`](clustering.md) — Multi-node fleet model and clustering architecture.
- [`cmdb.md`](cmdb.md) — Future CMDB integration boundary.
- [`itsm.md`](itsm.md) — Future ITSM change integration flow.
- [`observability.md`](observability.md) — Observability architecture: Alloy, VictoriaMetrics, vmalert, Loki, Grafana.
- [`observability-wave2-verification.md`](observability-wave2-verification.md) — Wave 2 observability verification record and closure evidence.

## Platform and hardware
- [`commissioning.md`](commissioning.md) — Hardware commissioning runbooks for the dual-B65 host.
- [`custom-kernel.md`](custom-kernel.md) — Custom kernel policy and workflow.
- [`intel-gpu.md`](intel-gpu.md) — Intel Arc Pro B65 and PyTorch XPU support.
- [`numa.md`](numa.md) — NUMA discovery and tuning.
- [`pcie.md`](pcie.md) — PCIe validation and benchmark evidence.
- [`tuning.md`](tuning.md) — OS tuning framework and idempotency policy.

## Operations
- [`operations.md`](operations.md) — Day-2 operator runbook (bootstrap, convergence, drift, benchmarking, patching).
- [`patching.md`](patching.md) — Host and platform patching guide.
- [`rollback.md`](rollback.md) — Component rollback runbook.
- [`t5820-orchestrator-implementation-2026-09-25.md`](t5820-orchestrator-implementation-2026-09-25.md) — T5820 orchestrator implementation record.
- [`t5820-orchestrator-observability.md`](t5820-orchestrator-observability.md) — T5820 orchestrator observability release and monitoring runbook.
- [`upgrades.md`](upgrades.md) — Runtime and component upgrade workflow.

## Reference and integration
- [`model-catalog.md`](model-catalog.md) — Model catalog for the dual-B65 inference hosts.
- [`security-controls.md`](security-controls.md) — Baseline host security controls.
- [`enhancement-analysis.md`](enhancement-analysis.md) — Enhancement opportunities and roadmap analysis.
- [`enhancement-priorities.md`](enhancement-priorities.md) — Ranked gateway enhancement priorities, architecture gaps and technical debt.
- [`findings-summary.md`](findings-summary.md) — Repository review findings summary and recommended priority order.
- [`vault.md`](vault.md) — HashiCorp Vault runtime integration.
- [`gateway-auth-hardening.md`](gateway-auth-hardening.md) — Gateway admin/monitoring auth rules, JWT constraints, local-origin refusal and the mTLS follow-up.
- [`GATEWAY-SINGLE-HOST-QUALIFICATION.md`](GATEWAY-SINGLE-HOST-QUALIFICATION.md) — Single-host gateway acceptance gates, live probes, failure drills and verified state backups.

- [`GATEWAY-BOUNDED-ADMISSION-RECOVERY.md`](GATEWAY-BOUNDED-ADMISSION-RECOVERY.md) — Opt-in bounded admission and durable activation recovery.

## Assurance
- [`assurance/EPQ-1.0-tracker.md`](assurance/EPQ-1.0-tracker.md) — Generated EPQ-1.0 assurance tracker; authoritative `0/16` release-gate state.
- [`../spec/aihost-system.spec.yml`](../spec/aihost-system.spec.yml) — Authoritative system specification rendered as [`system-spec.md`](system-spec.md).
