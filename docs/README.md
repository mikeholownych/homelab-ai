# Local AI Documentation Index

The documents in this directory describe the architecture, runbooks, and
reference material for the Local AI homelab (`aihost`). The authoritative
machine-readable production truth is [`spec/aihost-system.spec.yml`](../spec/aihost-system.spec.yml),
rendered at [`system-spec.md`](system-spec.md). Coverage is contract-tested by
`tests/test_documentation_contract.py`.

## Design and architecture
- [`architecture.md`](architecture.md) — Configuration-as-Code end-to-end flow (Vault → inventory → playbooks → evidence).
- [`system-spec.md`](system-spec.md) — Generated authoritative system specification (hardware, hosts, engines, models, envelopes, routes, API capabilities, unsupported configurations).
- [`release-integrity.md`](release-integrity.md) — EPQ-02 signed release manifest, CycloneDX SBOM, attestations, and fail-closed verification modes.
- [`IOQ-1.0-SPEC.md`](IOQ-1.0-SPEC.md) — IOQ-1.0 optimization qualification specification, IOQ-01..IOQ-16 work packages and hard promotion gates.
- [`clustering.md`](clustering.md) — Multi-node fleet model and clustering architecture.
- [`cmdb.md`](cmdb.md) — Future CMDB integration boundary.
- [`itsm.md`](itsm.md) — Future ITSM change integration flow.
- [`observability.md`](observability.md) — Observability architecture: Alloy, VictoriaMetrics, vmalert, Alertmanager, Loki, Tempo, and six Grafana dashboards.
- [`observability-wave2-verification.md`](observability-wave2-verification.md) — Historical Wave 2 observability verification record (EPQ-10 evidence).
- [`architecture/nvme-moe-streaming-spec.md`](architecture/nvme-moe-streaming-spec.md) — NVMe-backed MoE expert streaming design specification.

## Platform and hardware
- [`commissioning.md`](commissioning.md) — Hardware commissioning and re-acceptance runbooks for the active hosts and future P620 profile.
- [`custom-kernel.md`](custom-kernel.md) — Custom kernel policy and workflow.
- [`intel-gpu.md`](intel-gpu.md) — Intel Arc Pro B65 and OMIX stack qualification record.
- [`numa.md`](numa.md) — NUMA discovery and tuning.
- [`pcie.md`](pcie.md) — PCIe validation and benchmark evidence.
- [`tuning.md`](tuning.md) — OS tuning framework and idempotency policy.

## Operations
- [`operations.md`](operations.md) — Day-2 operator runbook (bootstrap, convergence, drift, benchmarking, patching, reconciliation).
- [`patching.md`](patching.md) — Host and platform patching guide.
- [`rollback.md`](rollback.md) — Component rollback runbook.
- [`upgrades.md`](upgrades.md) — Runtime and component upgrade workflow.
- [`operations/LLAMA-IMAGE-BUMP.md`](operations/LLAMA-IMAGE-BUMP.md) — llama.cpp image bump checklist and patch policy.
- [`operations/SLOT-PERSISTENCE.md`](operations/SLOT-PERSISTENCE.md) — llama.cpp slot-state persistence across worker restarts.
- [`operations/cais.md`](operations/cais.md) — Capability-aware inference scheduling operations.
- [`operations/gateway-quality.md`](operations/gateway-quality.md) — Gateway hardening and acceptance ledger.
- [`operations/gateway-tls-cert-renewal.md`](operations/gateway-tls-cert-renewal.md) — Gateway TLS certificate renewal runbook (EPQ-11).
- [`operations/gateway-provider-qualification.md`](operations/gateway-provider-qualification.md) — Gateway provider qualification runbook and conformance boundary (EPQ-08).
- [`operations/epq11-single-org-notification-boundary.md`](operations/epq11-single-org-notification-boundary.md) — Single-organization alert and AIOps notification boundary (EPQ-11).
- [`operations/reconciliation-reloads.md`](operations/reconciliation-reloads.md) — Controller reconciliation reloads and snapshot handoff.
- [`operations/xerj-reference-search.md`](operations/xerj-reference-search.md) — Bounded XERJ reference search operation.
- [`GATEWAY-SINGLE-HOST-QUALIFICATION.md`](GATEWAY-SINGLE-HOST-QUALIFICATION.md) — Single-host gateway acceptance gates, live probes, failure drills and verified state backups.
- [`GATEWAY-BOUNDED-ADMISSION-RECOVERY.md`](GATEWAY-BOUNDED-ADMISSION-RECOVERY.md) — Bounded admission, durable gateway activation recovery and systemd compatibility (EPQ-09).

## Reference and integration
- [`model-catalog.md`](model-catalog.md) — Active production models and advisory model catalog.
- [`security-controls.md`](security-controls.md) — Baseline host security controls.
- [`gateway-auth-hardening.md`](gateway-auth-hardening.md) — Gateway admin/monitoring auth rules, JWT constraints, local-origin refusal and the mTLS follow-up.
- [`vault.md`](vault.md) — HashiCorp Vault runtime integration, backup and recovery.
- [`security/key-custody-and-rotation.md`](security/key-custody-and-rotation.md) — Release signing key custody, secret isolation and rotation policy.
- [`security/issue-4-vault-gap-and-design.md`](security/issue-4-vault-gap-and-design.md) — Historical Vault gap analysis and design record.
- [`security/issue-4-infrastructure-preflight-20260930.md`](security/issue-4-infrastructure-preflight-20260930.md) — Historical infrastructure preflight record.
- [`telemetry/client-consumption-api.md`](telemetry/client-consumption-api.md) — Client telemetry API contract.
- [`telemetry/client-consumption-operations.md`](telemetry/client-consumption-operations.md) — Client telemetry operations and deployment guide.
- [`telemetry/measurement-inventory.md`](telemetry/measurement-inventory.md) — Measurement source inventory.

## Design and assurance records
- [`design/01-gateway-capacity-limits-capabilities.md`](design/01-gateway-capacity-limits-capabilities.md) — Gateway capacity, sizing, admission and capabilities design.
- [`design/02-reasoning-bounds.md`](design/02-reasoning-bounds.md) — Bounded reasoning and generation limits design.
- [`design/03-smart-routing-r1-r12.md`](design/03-smart-routing-r1-r12.md) — Smart-routing capabilities R1–R12.
- [`design/04-gateway-only-worker-access.md`](design/04-gateway-only-worker-access.md) — Gateway-only worker access design.
- [`design/05-remote-origin-only.md`](design/05-remote-origin-only.md) — Remote-origin-only inference design.
- [`design/06-vllm-top-engine-agnostic.md`](design/06-vllm-top-engine-agnostic.md) — vllm-top engine-agnostic discovery design.
- [`design/07-capability-aware-scheduling.md`](design/07-capability-aware-scheduling.md) — Capability-aware inference scheduling (CAIS) design.
- [`design/WORKER-BUSY-WATCHDOG.md`](design/WORKER-BUSY-WATCHDOG.md) — Worker busy-watchdog design and operation.
- [`defects/2026-10-07-unbounded-reasoning-deep-route.md`](defects/2026-10-07-unbounded-reasoning-deep-route.md) — Defect record for unbounded deep-route reasoning.
- [`specs/reliability-hardening-spec.md`](specs/reliability-hardening-spec.md) — Reliability hardening specification.
- [`superpowers/specs/2026-12-15-defect-acceptance.md`](superpowers/specs/2026-12-15-defect-acceptance.md) — Defect acceptance ledger (EPQ-13 evidence).
- [`superpowers/specs/2026-12-17-wave2-defect-discovery.md`](superpowers/specs/2026-12-17-wave2-defect-discovery.md) — Wave 2 defect discovery record (EPQ-13/14 evidence).
- [`superpowers/specs/2026-12-18-epq-gap-assessment.md`](superpowers/specs/2026-12-18-epq-gap-assessment.md) — EPQ-1.0 gap assessment record.
- [`superpowers/specs/2026-12-15-b01-release-identity.md`](superpowers/specs/2026-12-15-b01-release-identity.md) — Defect acceptance specs B01–B23 (see `superpowers/specs/`).

## Assurance
- [`assurance/EPQ-1.0-tracker.md`](assurance/EPQ-1.0-tracker.md) — Generated EPQ-1.0 assurance tracker; authoritative `16/16` release-gate state.
- [`assurance/SIGNOFF-2026-12-20.md`](assurance/SIGNOFF-2026-12-20.md) — Definitive 2026-12-20 live validation, autonomous recovery, IOQ-1.0 loop and release signoff.
- [`../spec/aihost-system.spec.yml`](../spec/aihost-system.spec.yml) — Authoritative system specification rendered as [`system-spec.md`](system-spec.md).
