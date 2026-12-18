# EPQ-1.0 Enterprise Production Qualification — Baseline Gap Assessment

- **Assessment date:** 2026-12-18 UTC
- **Repository baseline:** `origin/main` at `ba785876d661f49c1484ef8ecf65df66999969fe` (`aiops-closed-loop-v1.1`; `aiops-closed-loop-v1` is `51d36827`)
- **Target acceptance gate:** L3 Enterprise Production Ready
- **Mode:** Read-only assessment. No source, playbook, inventory, observability, or live-host state was intentionally modified. This ledger is the only new repository artifact.
- **Scope:** All 16 work packages, `EPQ-01` through `EPQ-16`, across the gateway/runtime, Ansible roles and playbooks, observability stack, test/CI gates, and verified Wave 1/Wave 2 evidence.

## 1. Executive Summary

### 1.1 L3 verdict: 0/16

The baseline is a **strong, well-evidenced production system with substantial control coverage**, but **no EPQ work package currently meets the L3 Enterprise Production Ready acceptance gate**. The release gate remains **0/16** because:

1. There is no single machine-readable authoritative system specification binding hardware, engines, models, envelopes, API capabilities, and unsupported configurations to deployment, routing, and documentation (`EPQ-01`).
2. Release identity is content-addressed and hash-pinned, but not **signed**, has no **SBOM**, and has no deployment-time signature verification or complete model/engine attestation chain (`EPQ-02`).
3. There is no machine-verifiable assurance-case record format or release-gate tracker tying each claim to release/config/engine/model digests, evidence digests, and requalification triggers (`EPQ-16`).

Ratings are deliberately conservative: even controls that are live-verified and test-backed cannot close L3 until their evidence is bound to the current release identity and assurance case.

### 1.2 Maturity distribution

| Rating | Count | Work packages |
|---|---:|---|
| `SUBSTANTIALLY_SATISFIED` | 8 | EPQ-03, EPQ-05, EPQ-08, EPQ-09, EPQ-10, EPQ-11, EPQ-13, EPQ-14 |
| `PARTIALLY_SATISFIED` | 6 | EPQ-02, EPQ-04, EPQ-06, EPQ-07, EPQ-12, EPQ-15 |
| `GAP_NOT_ESTABLISHED` | 2 | EPQ-01, EPQ-16 |

### 1.3 Existing verified controls credited (no duplicate work required)

| Verified capability | Evidence / artifacts | Assessment treatment |
|---|---|---|
| **Wave 1 defect baseline** | Tag `wave1-517-verified`; `docs/superpowers/plans/2026-12-15-defect-register.md`, `docs/superpowers/plans/2026-12-15-defect-remediation.md`, `docs/superpowers/specs/2026-12-15-b01..b23-*.md`, `docs/superpowers/specs/2026-12-15-defect-acceptance.md`, `docs/superpowers/specs/2026-12-15-reviewer-dispositions.md`; ledger **500 accepted / 17 duplicate canonical, zero open rows**; 517/517 traceability and independent review reconciled. | Credited as verified implementation/review evidence; do not re-litigate closed rows. Bind summaries/digests into EPQ-16 records rather than duplicating tests. |
| **Wave 2 defect closure** | Tag `wave2-verified`; `docs/superpowers/specs/2026-12-17-wave2-defect-discovery.md`; **9/9 findings VERIFIED & CLOSED** (W2-001..W2-009). | Credited: Vault/tmpfs Grafana secret migration, RBAC/worker-pinning enforcement, guardrails wiring, sticky-session failover, R5 rescue drain release, `snapshot_guard.py`, read-only drift check, TLS-cert AIOps routing, peer-Loom canonicalization. |
| **Observability Wave 1 / Wave 2** | Tags `obs-wave1-verified`, `obs-wave2-dashboards-verified`; `docs/observability-wave2-verification.md`; `observability/prometheus/rules/aihost.rules.yml` (74 rules), `observability/prometheus/tests/aihost.rules.test.yml`, `roles/observability/templates/*.j2`, `observability/tools/build_dashboards.py`. Live verification: 10/10 targets `up=1`, zero duplicate scraped families, canary/dead-man, Alertmanager v0.35.1, dashboards audited/deployed. | Credited for EPQ-10; close remaining observability gaps via release-bound evidence digest and SLO/coverage mapping only. |
| **AIOps closed loop** | Tags `aiops-closed-loop-v1` (`51d36827`) and `aiops-closed-loop-v1.1` (`ba785876`); `orchestrator_runtime/aiops.py`, `orchestrator_runtime/remediation.py`, `scripts/aiops-loop`, `scripts/aiops-rca`, `scripts/aiops-remediate`; `tests/test_aiops.py`, `test_aiops_lifecycle.py`, `test_aiops_safety.py`, `test_aiops_predictive.py`; safety budgets, deploy-lease deferral, `VERIFYING` state, bounded incident memory, predictive warning-only rules/dashboards. | Credited for EPQ-11; do not rebuild the state machine. Remaining gap is operational escalation/runbook coverage and release-bound evidence. |
| **Reconciliation pin guard** | `roles/reconcile_controller/files/snapshot_guard.py`, `roles/reconcile_controller/templates/aihost-reconcile.service.j2`, `tests/test_reconcile_reload_gates.py`; compares approved pin, snapshot `HEAD`, and unit `AIHOST_SNAPSHOT_REF`, emits JSON/Prometheus artifacts, fails closed with exit 78. | Credited for EPQ-03/14. |
| **Vault tmpfs credentials** | `roles/vault_secrets/tasks/main.yml`, `roles/observability/templates/aihost-observability-secrets.service.j2`, `roles/vault_platform_credentials/files/aihost-vault-apply-credentials.py`, `roles/vault_post_init/files/*.py`, `roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py`; W2-001 live evidence. | Credited for EPQ-05; production Vault restore/unseal ceremony remains the EPQ-06 gap. |
| **RBAC / worker pinning / guardrails** | `orchestrator_runtime/clients.py`, `orchestrator_runtime/runtime.py`, `orchestrator_gateway/asgi.py`, `orchestrator_gateway/__main__.py`, `orchestrator_runtime/guardrails.py`; `tests/test_wave2_rbac.py`, `test_wave2_batch2.py`, `test_smart_gateway_security_tracing.py`, `test_gateway_auth_hardening.py`; live W2-002/W2-003 evidence. | Credited for EPQ-05/08/09. |
| **R5 drain-and-safe-swap + rescue** | `tasks/r5_drain.yml`, `tasks/r5_restore.yml`, `tasks/r5_candidate_barrier.yml`, `tasks/r5_candidate_close.yml`, `roles/orchestrator_gateway/files/release_owned_drains.py`, `roles/orchestrator_gateway/tasks/restart.yml`, `roles/orchestrator_gateway/files/gateway-activation.py`; `tests/test_r5_activation.py`, `test_reconcile_reload_gates.py`, `test_gateway_activation_journal.py`, `test_wave2_batch2.py`. | Credited for EPQ-09/14. |
| **Read-only drift check** | `playbooks/drift-check.yml`; `roles/hardware_validation/files/classify_hardware.py` (`--no-write`); all host writers gated on `not ansible_check_mode`; `tests/test_wave2_batch3.py`; live byte/mtime-identical verification on both hosts. | Credited for EPQ-03/04. |
| **Test and CI baseline** | 149 `tests/test_*.py` modules; 3,516+ executed test items in the current suite (2,241 static `def test_*` functions before parametrization); `.github/workflows/quality.yml`, `.github/workflows/fast-gate.yml`, `Makefile`; 517 Wave 1 + 9 Wave 2 verified rows. | Credited for EPQ-13; L3 gap is release-bound assurance evidence and signed release pipeline, not test volume. |

---

## 2. Per-Work-Package Gap Ledger

Work-package scope titles below are normalized for this assessment; explicit scopes given for EPQ-01, EPQ-02, and EPQ-16 are taken directly from the qualification request.

### EPQ-01 — Single machine-readable authoritative system specification

- **Rating:** `GAP_NOT_ESTABLISHED`
- **Existing artifacts that satisfy parts of the gate:**
  - `profiles/hardware/*.yml` (`d5820_dual_b65.yml`, `ms_s1_max_strix_halo.yml`, `p620_dual_b65.yml`, `vm_standard.yml`), `profiles/tuning/*.yml`.
  - `inventory/production/hosts.yml`, `inventory/production/group_vars/*`, `inventory/production/host_vars/ai-5820-01.yml`, `inventory/production/host_vars/ai-ms-s1-max-01.yml` — hardware profiles, routes, aliases, workers, pools, capability evidence, context/concurrency limits, TLS/CIDR boundaries, release IDs.
  - `schemas/gateway-routes.schema.json`, `schemas/gateway-clients.schema.json`, `schemas/gateway-provider.openapi.json`, `schemas/os-tuning.schema.json`, `schemas/validation.schema.json`, `schemas/manifest.schema.json`, `schemas/evidence.schema.json`.
  - `roles/model_registry/tasks/*.yml`, `roles/strata_worker/files/*.json`, `roles/llama_cpp_container/defaults/main.yml`, `docs/model-catalog.md`, `docs/architecture.md`, `README.md`.
  - Contract tests: `tests/test_data_contracts.py`, `tests/test_schema_contracts.py`, `tests/test_repository_contract.py`, `tests/test_inventory.py`, `tests/test_ms_s1_max_*`, `tests/test_gateway_provider_schema.py`, `tests/test_documentation_contract.py`.
- **Missing controls / evidence:**
  - No single canonical document/schema that is authoritative for **all** of: hardware profiles, host roles, engines, engine versions/digests, models/artifacts, context/concurrency envelopes, routes/aliases/pools, API capabilities, security boundaries, and explicitly unsupported configurations.
  - Authority is split across inventory YAML, role defaults, JSON configs, schemas, docs, and comments. There is no cross-reference validator proving every route pool/model/worker/engine/hardware profile resolves and stays within declared envelopes.
  - Existing contradictions demonstrate the gap:
    - `README.md` / `docs/architecture.md` still describe Qwen3.8-Flash on GPU 1 and lead Qwen3.6 on GPU 0, while production inventory serves `MiniCPM5-15B-A2.5B-Q8_0` on GPU 0 port `8002` (`aihost-llama-gpu0.service`) and Strata `qwen3.8-flash-next-coder-iq1_m` on GPU 1 port `8001` (`aihost-strata-worker.service`), with MS-S1 HRX Loom `Qwen/Qwen4-35B-A3B` peer.
    - `profiles/hardware/d5820_dual_b65.yml` declares `memory.installed_gib.expected: 64` (tolerance 4), while `README.md` / `docs/architecture.md` state 32 GB ECC DDR4.
    - `README.md` still states Ubuntu 24.04 baseline wording alongside a 24.04/26.04 split; production inventory is `platform_release: "26.04"`, `platform_codename: resolute` on both hosts.
  - No generated documentation from the specification, so docs can drift silently despite `test_documentation_contract.py` (which checks coverage/indexing, not factual agreement).
  - No unsupported-configuration registry enforced by deployment/routing code (for example: retired vLLM workers, GPU-1 llama worker prohibition, MS-S1 local-origin restriction, no model `main`/`master`/`HEAD` pins, finite output bounds, worker-pinning scope restrictions, non-loopback exceptions).

### EPQ-02 — Signed release manifest, SBOM, model/engine hash attestation, deployment-time signature verification

- **Rating:** `PARTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Gateway content manifest and release identity: `roles/orchestrator_gateway/files/gateway-artifact.py` (SHA-256 manifest over `orchestrator_gateway`, `orchestrator_runtime`, `orchestrator_contract`, `gateway-requirements.lock`; canonical digest; partial-stage/seal checks), `ARTIFACT.json`, `RELEASE_ID`, inventory `orchestrator_gateway_release_id` / `orchestrator_gateway_release_dir`, `tests/test_gateway_release_identity.py` (commit-identity and digest-identity controls, interrupted-stage recovery, dependency lock checks).
  - Hash-pinned dependencies: `requirements.txt`, `requirements-quality.lock`, `requirements-gateway-test.lock`, `roles/orchestrator_gateway/files/gateway-requirements.lock` (RS256 crypto dependency chain verified in CI `quality.yml`).
  - Pinned artifacts/digests in inventory and roles: container image digests (`llama_cpp_container`, `llama_cpp_hip`, `llama_cpp_vulkan`, `inference_service`, `hrx_loom` requirements lock), `strata_worker_cli_sha256`, worker registry fields `artifact_digest`, `runtime_image_digest`, `revision`, `evidence_ids`, `valid_until` in both host vars; model registry validates exact revisions and per-artifact SHA-256 (`roles/model_registry/tasks/main.yml`, `filter_plugins/aihost_validators.py`, `tests/test_model_registry_contract.py`); provenance artifacts (`evidence/w1211-*/provenance.json`, `SHA256SUMS`, `roles/llama_cpp_sycl/files/validate_llama.py`).
  - Existing commit/tag signing practice: release tags are PGP-signed (`wave1-517-verified`, `wave2-verified`, `obs-wave1-verified`, `obs-wave2-dashboards-verified`, `aiops-closed-loop-v1`, `aiops-closed-loop-v1.1`) and `docs/v1.0.0/V1.0.0-RELEASE-GATES.md` records human GPG tag signing as a gate.
  - Vault backup confidentiality: `roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py` (GPG-encrypted Raft snapshot with upload/download verification).
- **Missing controls / evidence:**
  - No signed release manifest envelope. Current `ARTIFACT.json` / digest is unsigned content addressing; it proves integrity only if the expected digest was delivered out-of-band or already trusted, not provenance/authenticity.
  - No SBOM (CycloneDX/SPDX) for gateway Python dependencies, controller/Ansible dependencies, container images/base OS packages, Rust `vllm-top` dependencies, or model/engine artifacts.
  - No complete model/engine hash **attestation** artifact binding claimed digests to independently observed deployed bytes/binaries (e.g., Strata CLI, llama.cpp server binary/image, Loom runtime package, MiniCPM5/Strata/Qwen4 model files) with signer identity and timestamp. Some digests exist in inventory/capability evidence; runtime attestation at deployment is not verified as a release gate.
  - No deployment-time signature verification in Ansible/activation. `roles/orchestrator_gateway/tasks/main.yml` verifies manifest content against the controller/release expected digest (`--verify`, `--verify-stage`) but does not verify a detached signature over a release manifest, SBOM digest, or attestation bundle.
  - Model registry is not enabled in production features (`features.model_registry: false` on both production hosts); deployed model paths are not uniformly verified against `artifact_digest` by the service activation path.
  - No `release-manifest` schema or signing-key trust distribution mechanism in repo (private signing key must be Vault/offline/HSM-held; only public verification key belongs in repo/controller trust).

### EPQ-03 — Infrastructure as Code, configuration management, and drift control

- **Rating:** `SUBSTANTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Full Ansible repository (`playbooks/site.yml`, `inference.yml`, `drift-check.yml`, `reconcile-controller.yml`, `reconcile.yml`, `gateway_telemetry.yml`, role set under `roles/`); `inventory/production/*`; `ansible.cfg`; `Makefile` syntax/lint/check gates; `.github/workflows/quality.yml`.
  - Scheduled reconciliation with single-writer lock, snapshot preparation (`roles/reconcile_controller/files/prepare_snapshot.py`), approved-pin guard (`snapshot_guard.py`), deployment fence/leases (`deployment_fence.py`, `lease_condition.py`, `tasks/reliability_fence.yml`), and finalization validation (`scripts/finalize_evidence.py`).
  - Read-only check-mode integrity: `playbooks/drift-check.yml` and all host writers gated on `not ansible_check_mode` (W2-007 verified live on both hosts, `ok=47/45 changed=0 failed=0`, pre/post trees byte/mtime-identical; `tests/test_wave2_batch3.py`).
  - Check-mode convergence evidence in `docs/observability-wave2-verification.md` and Wave 2 ledger; reconciliation drift evidence in `docs/reviews/*`.
- **Missing controls / evidence (L3):**
  - Bind the reconciliation approved snapshot/ref and rendered convergence state to a **signed release manifest** (EPQ-02) and assurance-case digest (EPQ-16); today pin guard compares git refs, not signed release provenance.
  - Publish a first-class drift/idempotency evidence schema linked to release/config digests, with scheduled evidence retention and alerting coverage explicitly mapped to an SLO/claim (existing drift artifacts are partial/review-document based).
  - Document and test rollback of controller reconciliation snapshot publication itself.

### EPQ-04 — Hardware, platform, and OS tuning qualification

- **Rating:** `PARTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - `profiles/hardware/d5820_dual_b65.yml`, `ms_s1_max_strix_halo.yml`, `p620_dual_b65.yml`; `inventory/production/host_vars/*`; `roles/hardware_inventory/files/collect_hardware.py`, `roles/hardware_validation/files/classify_hardware.py`, `roles/os_tuning/*`, `roles/validation/*`, `playbooks/commission.yml`, `playbooks/validate.yml`, `playbooks/drift-check.yml`.
  - Tests: `tests/test_hardware_validation.py`, `test_hardware_inventory_rocm.py`, `test_tuning_contract.py`, `test_validation_aggregation.py`, `test_drift_classification.py`, `test_wave2_batch3.py`; `schemas/validation.schema.json`, `schemas/xpu-validation.schema.json`, `schemas/os-tuning.schema.json`.
  - Wave 2 MS-S1 stale PCIe evidence drift resolved; fresh `validation.json` and `no_drift` classification verified.
- **Missing controls / evidence:**
  - Hardware profile contradiction for `d5820_dual_b65` memory (expected 64 GiB vs documented/observed 32 GB class) must be resolved in the EPQ-01 spec and profile; profiles also need explicit `qualification_status`/evidence references.
  - No machine-verifiable mapping from profile claims to fresh host-collected evidence digests in the assurance case; validation artifacts are host-local/manual evidence, not bound to release/config digest and EPQ claim ID.
  - Commissioning/validation evidence for all production hosts and GPU/virtualization platforms should be indexed by digest; historical evidence (`evidence/ai-*`, `reports/*`, `research/*`) needs canonical selection.
  - `platform_release`/kernel/driver package pinning and physical acceptance need a single release-bound hardware qualification record (including firmware/ReBAR/above-4G, PCIe negotiation, VRAM headroom, thermal/power limits).

### EPQ-05 — Security, secrets, identity, access control, and data-plane isolation

- **Rating:** `SUBSTANTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Vault/credential lifecycle: `roles/vault_integration/`, `roles/vault_platform_credentials/files/aihost-vault-apply-credentials.py`, `roles/vault_post_init/files/vault-init-handoff.py`, `vault-post-init.py`, `roles/vault_secrets/`, `roles/vault_snapshot_backup/`, `roles/observability/templates/aihost-observability-secrets.service.j2`; Vault tmpfs credential migration live verified W2-001; `.gitleaks.toml`, `tests/test_no_secrets.py`, `quality.yml` secret scan.
  - Network/data-plane isolation: `roles/inference_policy/tasks/main.yml` (nftables uid/port/origin policy), `roles/security/tasks/main.yml` (UFW/auditd/etc.), remote-origin-only docs/design and tests (`tests/test_inference_policy_remote_peers.py`, `test_smart_gateway_security_tracing.py`, `test_gateway_auth_hardening.py`).
  - Gateway auth/RBAC: client registry scopes/quotas/allowlists, JWT RS256 dependency lock verification, `orchestrator_runtime/clients.py`, `orchestrator_gateway/asgi.py`, `orchestrator_runtime/runtime.py`; W2-002 RBAC/pinning bypass closed with `tests/test_wave2_rbac.py` and live probes; W2-003 guardrails wired live with `aihost_guardrail_violations_total` and tests.
  - PKI/TLS: `roles/orchestrator_gateway/tasks/pki.yml`, `roles/orchestrator_gateway/files/generate-gateway-pki.py`, `tests/test_orchestrator_gateway_pki.py`, `docs/operations/gateway-tls-cert-renewal.md`, evidence CA/leaf files, W2-008 cert alert routing.
  - Observability secret hardening: W2-001 renderer token rotation, legacy env retired, renderer probe 401/200 verified.
- **Missing controls / evidence (L3):**
  - Signing/verification trust anchor for release provenance (EPQ-02); key custody and rotation policy for release signing keys.
  - Production Vault recovery/unseal ceremony and independent custody validation (see EPQ-06) should be referenced by the security assurance claim; synthetic QEMU recovery exists but production restore/unseal remains open.
  - Formal access-control matrix/authorization test for admin/monitoring endpoints tied to specification (EPQ-01), plus periodic credential rotation evidence bound to releases.
  - Guardrail/DLP policy coverage should be tied to the authoritative spec and alert/runbook evidence digests.

### EPQ-06 — Data durability, evidence integrity, backup, and restore

- **Rating:** `PARTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Gateway evidence chain: `orchestrator_runtime/evidence.py`, `orchestrator_runtime/state.py`, `tests/test_evidence_continuity.py`, `test_gateway_quality.py`; chain locking, torn-tail recovery, rotation/sync, streamer ordering verified.
  - Gateway backup/restore: `evaluations/backup_gateway_state.py`, `evaluations/qualify_gateway_restore.py`, `tests/test_gateway_backup.py`, `tests/test_gateway_restore_qualification.py`; installed backup/restore verification evidence in `docs/superpowers/specs/2026-12-15-defect-acceptance.md` (restored 101770+ record chain, continuity preserved).
  - Vault snapshot backup: `roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py`, `tasks/main.yml`, `tests/test_vault_snapshot_backup.py`, `tests/test_ops_dr.py`; validation, GPG encryption, UUID same-day names, upload/download verification; live `uploaded_verified` evidence.
  - Synthetic Vault Raft recovery with authorization/audit in disposable QEMU guest recorded in `2026-12-15-defect-acceptance.md`.
- **Missing controls / evidence:**
  - **Production Vault restore/unseal ceremony** remains open: `docs/security/issue-4-vault-gap-and-design.md` production recovery target/checks (approved isolated VM, persistent storage, TLS, custodian ceremony, real backup/application, policy/auth/audit checks) are not completed. Synthetic recovery does not establish production recoverability.
  - No release-bound backup/restore evidence record (manifest, RPO/RTO, restore result digest, retention verification) integrated into EPQ-16 assurance case.
  - Backup encryption trust/custody and offline decryption authority documentation/approval is incomplete for production; NAS immutability is not established.

### EPQ-07 — Model and engine lifecycle, artifact provenance, and registry control

- **Rating:** `PARTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Model registry: `roles/model_registry/tasks/*.yml`, `filter_plugins/aihost_validators.py`, `tests/test_model_registry_contract.py`; exact revision + SHA-256 pin validation, safe path/download URL rendering, atomic staged exchange, disk budget, retention ordering, stamps, provenance evidence.
  - Engine lifecycle: role defaults/inventory pins for llama.cpp SYCL/HIP/Vulkan containers and Strata CLI/config, `roles/llama_cpp_sycl/files/validate_llama.py`, `tests/test_llama_contract.py`, `tests/test_llama_cpp_*_contract.py`, `tests/test_strata_worker_contract.py`, `tests/test_ms_s1_max_engine_wire_contract.py`, `tests/test_rocm_contract.py`, candidate profile/drain/swap controls, `tasks/r5_*`, `roles/qualification_canary/files/canary.py`, `tests/test_ops_guards.py`.
  - Worker registry fields in production inventory already carry `revision`, `artifact_digest`, `runtime_image_digest`, `capabilities`, `evidence_ids`, `valid_until`.
  - Provenance/baseline evidence: `evidence/w1211-*`, `evidence/benchmark-20261212-three-models`, `evaluations/*`, `research/*`, `docs/model-catalog.md`.
- **Missing controls / evidence:**
  - Production hosts have `features.model_registry: false`; the registry is not the enforced deployment path for production models, and the service start/activation path does not verify deployed model file hashes against `artifact_digest`.
  - No signed model/engine attestation records binding deployed binary/image/model bytes to released digests and qualification claims (overlaps EPQ-02).
  - No single lifecycle state model linking model/engine version → qualification scope → capability evidence → valid_until → requalification trigger (overlaps EPQ-01/16).
  - Stale documented model/topology claims (see EPQ-01) undermine lifecycle authority; capability evidence expiry/requalification (`valid_until` values) is not machine-enforced at deploy/routing time.

### EPQ-08 — API and provider contract conformance

- **Rating:** `SUBSTANTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - `schemas/gateway-provider.openapi.json` (documented subset, errors/status codes, `/v1/responses`, `/v1/responses/compact`, chat completions, streaming framing), `docs/superpowers/specs/2026-12-06-gateway-provider-contract.md`, `docs/superpowers/plans/2026-12-06-gateway-provider-contract-plan.md`.
  - Implementation: `orchestrator_contract/core.py`, `orchestrator_contract/http.py`, `orchestrator_gateway/asgi.py`, `orchestrator_gateway/chat_contract.py`, `orchestrator_gateway/responses.py`, `orchestrator_runtime/stream_adapter.py`, `orchestrator_runtime/tool_compression.py`.
  - Tests: `tests/test_gateway_provider_contract.py`, `test_gateway_provider_adapter_contract.py`, `test_gateway_provider_schema.py`, `test_responses_endpoint.py`, `test_orchestrator_gateway.py`, `test_smart_gateway_enterprise.py`, `test_streaming_backpressure.py`, Wave 1 B17/B18 and Wave 2 guardrail/RBAC tests.
  - Live provider qualification docs/evidence: `docs/operations/gateway-provider-qualification.md`, `docs/operations/gateway-qualification-evidence.schema.json`, `docs/operations/gateway-provider-qualification.md`, `evidence/gateway-*`.
- **Missing controls / evidence:**
  - Provider/API capability matrix is not a section of the single authoritative system spec bound to release/model/engine digests; capability claims and supported/unsupported fields need formal binding.
  - No independent external conformance suite result; current evidence is local/contract-tested and live-qualified subset, which is acceptable for the documented subset but must be explicitly declared as the contract boundary in EPQ-01/16.
  - Streaming/tool-call/provider-error behavior should be included in release-bound qualification evidence (current coverage strong but distributed across tests/specs).

### EPQ-09 — Reliability, availability, failover, admission, and lifecycle safety

- **Rating:** `SUBSTANTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Gateway runtime: `orchestrator_runtime/runtime.py`, `admission.py`, `capacity.py`, `circuit_breaker.py`, `failover.py`, `failures.py`, `routing.py`, `smart_router.py`, `session_affinity.py`, `state.py`, `stream_adapter.py`, `watchdog.py`.
  - Explicit bounded admission/queueing/drain contracts: `docs/GATEWAY-BOUNDED-ADMISSION-RECOVERY.md`, `docs/SINGLE-HOST-QUALIFICATION.md`, `tasks/r5_drain.yml`, `tasks/r5_restore.yml`, `roles/orchestrator_gateway/files/release_owned_drains.py`, `gateway-activation.py`; Wave 2 W2-004 sticky fallback and W2-005 R5 rescue closed with live tests (`test_wave2_batch2.py`, `test_r5_activation.py`, `test_gateway_activation_journal.py`, `test_reconcile_reload_gates.py`).
  - Management/recovery: `roles/inference_health/files/watchdog.py`, `scripts/worker_watchdog.py`, `roles/qualification_canary/files/canary.py`, `roles/synthetic_canary/`, AIOps closed-loop safety budgets/deploy-lease deferral/VERIFYING state.
  - Tests: `test_gateway_failover.py`, `test_gateway_fast_admission.py`, `test_gateway_platform.py`, `test_enterprise_phase4.py`, `test_streaming_backpressure.py`, `test_resilience_reload_egress.py`, `test_worker_drain_contract.py`, `test_reliability_*`, `test_candidate_*`, `test_aiops_*`.
- **Missing controls / evidence:**
  - Release-bound reliability qualification evidence (e.g., current-release failover/soak/restore results with digests and SLO thresholds) is not stored in the EPQ-16 assurance case.
  - Failure-injection evidence exists in tests and Wave 2 static/live checks, but sustained multi-hour/multi-failure campaign on the exact current release is not mapped as a release gate artifact.
  - Documented capacity/concurrency envelopes per model/pool must be published by EPQ-01 and checked against runtime admission configuration.

### EPQ-10 — Observability, metrics, logs, traces, dashboards, and alerting

- **Rating:** `SUBSTANTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Stack: `roles/observability/*` (Alloy, VictoriaMetrics, vmalert, Alertmanager v0.35.1 pinned, Grafana, Loki, Tempo, dashboards), `roles/monitoring/*`, `roles/node_exporter/*`, `roles/synthetic_canary/*`, `observability/prometheus/rules/aihost.rules.yml`, `observability/prometheus/tests/aihost.rules.test.yml`, `observability/grafana/dashboards/*`, `observability/tools/build_dashboards.py`, `observability/tools/render_rules.py`.
  - Live verification: `docs/observability-wave2-verification.md`; tags `obs-wave1-verified`, `obs-wave2-dashboards-verified`; 74 rules, promtool check/test, 10/10 targets up, 4 dashboards audited, canary/dead-man, Alertmanager delivery test, GPU memory/textfile collector fixes, fast/slow scrape split, bounded labels.
  - Tests: `tests/test_observability_as_code.py`, `test_observability_contract.py`, `test_monitoring_textfile_metrics.py`, `test_orchestrator_observability.py`, `test_universal_observability.py`, `test_gateway_ops.py`, `test_wave2_batch2/3.py`.
- **Missing controls / evidence:**
  - Formal SLO/error-budget and alert coverage matrix linked to authoritative spec and release; not present as machine-readable assurance claims.
  - Current observability evidence is document/live-command based rather than signed/release-bound evidence digest record in EPQ-16.
  - Dashboard/rule drift checks exist in `fast-gate.yml` (`build_dashboards.py` + `git diff` + promtool), but no single generated evidence artifact recording rule/dashboard hashes, target health, and alert state per release.

### EPQ-11 — Incident response, AIOps, automated remediation, and escalation

- **Rating:** `SUBSTANTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Closed-loop AIOps: `orchestrator_runtime/aiops.py`, `remediation.py`, `scripts/aiops-loop`, `scripts/aiops-rca`, `scripts/aiops-remediate`, `roles/observability/tasks/aiops.yml`, `aiops_status.yml`, `roles/observability/templates/observability-stack-health.json.j2`, `aihost-inference.json.j2`, `vmalert-recording-rules.yml.j2`.
  - Verified capabilities: deploy-lease deferral, per-host/cluster restart budgets, concurrent drain mutex, `VERIFYING` state with dual signal, flap refire freeze/manual review, bounded incident memory, predictive warning-only trends, Alertmanager authenticated webhook, TLS cert runbook routing, peer-Loom canonicalization.
  - Tests: `tests/test_aiops.py`, `test_aiops_lifecycle.py`, `test_aiops_safety.py`, `test_aiops_predictive.py`, `test_wave2_batch3.py`; tags `aiops-closed-loop-v1` / `aiops-closed-loop-v1.1`.
  - Runbooks: `docs/operations/gateway-tls-cert-renewal.md`, `docs/operations/*`, `docs/observability.md`, `docs/GATEWAY-SINGLE-HOST-QUALIFICATION.md`.
- **Missing controls / evidence:**
  - Out-of-band paging/escalation channel configuration and delivery verification are not established in current repository/host evidence (historical note in `2026-12-15-defect-acceptance.md`: `AIOPS_NOTIFY_URL` unconfigured; controller journal delivery exists, external delivery not exercised).
  - Complete runbook-to-alert mapping and incident SLO/MTTR acceptance thresholds bound to release claims are not formalized.
  - Live incident/chaos drill evidence on the current release (with evidence digest) is not part of a release gate; current tests use synthetic incidents and live smoke webhook tests.

### EPQ-12 — Performance, capacity, benchmarking, and model quality evidence

- **Rating:** `PARTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Benchmark contracts/schemas: `schemas/benchmark*.schema.json` (run card, validity, metrics, environment, workload), `roles/benchmarking/files/run_benchmark.py`, `roles/benchmarking/files/b0-matrix.json`, `roles/benchmarking/tasks/*`, `playbooks/benchmark.yml`, `scripts/benchmark_nvme_moe.py`.
  - Evaluation harnesses: `evaluations/engx/`, `evaluations/nexus_e2e/`, `evaluations/cais/`, `evaluations/qualify_single_host.py`, `evaluations/qualify_gateway_faults.py`, `evaluations/qualify_gateway_interruption.py`, `evaluations/qualify_systemd_reload.py`, `evaluations/run_contracts.py`, `playbooks/qualification*`, `roles/qualification_canary/`.
  - Evidence: `evidence/benchmark-20261212-three-models/` (`1-A..3-B`, post, SHA256SUMS), `evidence/w1211-*`, `research/*` benchmark/qualification records; Wave 1 B20 benchmark-integrity and B21 qualification fixes verified.
  - Tests: `tests/test_benchmark_contract.py`, `test_benchmark_remediation.py`, `test_controlled_probe.py`, `test_engx_harness.py`, `test_engx_qualification.py`, `test_nexus_e2e_*`, `test_qualification_correctness.py`, `test_qualification_probe_contract.py`, `test_single_host_qualification.py`, `test_gateway_*probe*`, `test_long_context_probe.py`.
- **Missing controls / evidence:**
  - Current-release performance baseline envelope (latency/throughput/VRAM/context/concurrency acceptance thresholds) is not defined in the authoritative spec or verified as a release gate on every model/engine change; historical benchmark evidence is not uniformly bound to current release/config/engine/model digests.
  - No CI/local reproducible benchmark regression gate (only contract/validity tests); physical runs remain manual/evidence-archive based.
  - Model quality/capability qualification evidence (`capability_evidence`, `valid_until`, `evidence_ids`) needs freshness enforcement and requalification triggers (EPQ-16).

### EPQ-13 — Automated testing, CI/CD, and qualification harness integrity

- **Rating:** `SUBSTANTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - CI: `.github/workflows/quality.yml` (lint/test/syntax/container idempotency, gateway protocol qualification with warnings-as-errors, production RS256 probe, gitleaks secret scan), `.github/workflows/fast-gate.yml` (syntax, lock install, dashboard/rule generation diff, promtool, fast tests).
  - Local gates: `Makefile` (`lint`, `syntax`, `test`, `check`, `tuning-smoke`, `tuning-idempotency`, `idempotency`, `quality`, `verify`), `tests/integration/*` disposable harnesses, `pytest.ini`, `conftest.py`.
  - Test inventory: 149 `tests/test_*.py` modules; 3,516+ executed test items reported baseline; Wave 1 517/517 dispositions/traceability and Wave 2 9/9 closure; reviewer dispositions script/ledger.
  - Concrete regression tests for every closed finding across B01–B23 and W2-001..W2-009.
- **Missing controls / evidence:**
  - No signed release pipeline / SBOM generation / provenance attestation job (EPQ-02), and no automated guarantee that all tests/evidence are bound to a release candidate digest in an assurance tracker (EPQ-16).
  - Full `make quality`/container idempotency runs are long; L3 evidence should record the exact CI run ID, commit, test selection summary, and artifact digests rather than relying on expected suite volume.
  - No mutation/coverage threshold gate for critical safety controls (optional but recommended for L3 confidence); lack of a published coverage matrix per EPQ claim.

### EPQ-14 — Change management, deployment, rollout, rollback, and recovery

- **Rating:** `SUBSTANTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Deployment/rollout control: `roles/orchestrator_gateway/tasks/*` (release staging, `gateway-activation.py`, `gateway-readiness.py`, `candidate_barrier.py`), `tasks/r5_drain.yml`, `r5_candidate_barrier.yml`, `r5_restore.yml`, `release_owned_drains.py`, `roles/orchestrator_gateway/tasks/restart.yml` rescue blocks; R5 drain-and-safe-swap + rescue verified W2-005.
  - Controller/change fencing: `roles/reconcile_controller/files/deployment_fence.py`, `lease_condition.py`, `prepare_snapshot.py`, `snapshot_guard.py`; `scripts/run-ansible-snapshot`, `scripts/finalize_evidence.py`; `tests/test_reconcile_reload_gates.py`, `test_reliability_fence.py`, `test_finalize_evidence.py`.
  - Candidate/rollback: `playbooks/candidate.yml`, `playbooks/controller_candidate_transaction.yml`, `playbooks/verify_candidate_restoration.yml`, `roles/llama_cpp_container/*candidate*`, `roles/orchestrator_gateway/files/candidate_barrier.py`; `tests/test_candidate_*`, `tests/test_gateway_activation_journal.py`, `tests/test_gateway_activation.py`.
  - Rollback/operations docs: `docs/rollback.md`, `docs/upgrades.md`, `docs/operations/reconciliation-reloads.md`, `docs/operations/SLOT-PERSISTENCE.md`, `docs/operations/gateway-tls-cert-renewal.md`.
  - Wave 2 W2-006 stale snapshot rollback closed and live verified (`snapshot_guard`, snapshot republish, fresh reconcile evidence).
- **Missing controls / evidence:**
  - Release promotion is not gated on signed manifest verification + assurance-case completeness; change approval/retention ledger is document/procedure-based rather than machine-verifiable and bound to release digests.
  - No unified change record schema linking requested change, affected CIs, approval, pre/post verification, rollback target, and evidence digest (partial in `schemas/itsm.schema.json` but ITSM/CMDB export features disabled in production).
  - Production rollback/recovery drills for all critical components need release-bound evidence (gateway/worker/candidate paths are strong; Vault restore and host DR remain in EPQ-06).

### EPQ-15 — Documentation, operational runbooks, and onboarding accuracy

- **Rating:** `PARTIALLY_SATISFIED`
- **Existing artifacts that satisfy parts of the gate:**
  - Broad documentation set under `docs/` (architecture, commissioning, operations, observability, vault, rollback, upgrades, security controls, patching, model catalog, design docs, reviews), `docs/README.md` index, `docs/operations/*` runbooks.
  - Doc contract tests: `tests/test_documentation_contract.py`, `tests/test_operations_contract.py`, `tests/test_repository_contract.py`; `docs/v1.0.0/*` requirement/gate ledger; `docs/observability-wave2-verification.md`, `docs/superpowers/specs/*` verified ledgers.
  - Operational runbooks including `docs/operations/gateway-tls-cert-renewal.md`, `docs/operations/gateway-provider-qualification.md`, `docs/GATEWAY-SINGLE-HOST-QUALIFICATION.md`, `docs/GATEWAY-BOUNDED-ADMISSION-RECOVERY.md`.
- **Missing controls / evidence:**
  - Documentation is not generated from or verified against the authoritative system specification; known factual drift remains (model/engine/GPU assignments, ports, hardware memory profile, OS baseline wording).
  - Doc tests check file/topic coverage but not semantic agreement with inventory/spec; no test fails on stale topology/model/engine claims.
  - Runbook coverage map per alert/incident/failure mode and per EPQ claim is absent; operator onboarding/qualification record is not machine-verifiable.
  - Existing `docs/security/issue-4-vault-gap-and-design.md` contains dated/partially superseded status relative to deployed Vault roles; needs reconciliation with current state and production restore status.

### EPQ-16 — Machine-verifiable assurance case and release-gate tracker

- **Rating:** `GAP_NOT_ESTABLISHED`
- **Existing artifacts that satisfy parts of the gate:**
  - Strong raw evidence building blocks: `schemas/manifest.schema.json`, `schemas/evidence.schema.json`, `schemas/validation.schema.json`, `schemas/benchmark*.schema.json`, `schemas/itsm.schema.json`; `orchestrator_runtime/evidence.py` hash chain; `evaluations/backup_gateway_state.py`; `roles/validation/files/aggregate_validation.py`; `scripts/finalize_evidence.py`; `docs/superpowers/specs/2026-12-15-defect-acceptance.md`, `2026-12-17-wave2-defect-discovery.md`, `docs/observability-wave2-verification.md`; tags `wave1-517-verified`, `wave2-verified`, `obs-wave1-verified`, `obs-wave2-dashboards-verified`.
  - Defect/qualification ledgers and traceability review: `docs/superpowers/plans/2026-12-15-defect-register.md`, `2026-12-15-defect-remediation.md`, `docs/superpowers/specs/2026-12-15-reviewer-dispositions.md`, `docs/v1.0.0/V1.0.0-REQUIREMENTS.md`, `V1.0.0-RELEASE-GATES.md`.
- **Missing controls / evidence:**
  - No machine-verifiable assurance-case record format with `claim_id`, release/config/engine/model digests, evidence digest, and requalification triggers.
  - No `0/16` release-gate tracker generated/checked from records; current status is spread across prose ledgers and tags, not a single auditable machine state.
  - No canonical evidence digest / Merkle root binding evidence files to the release manifest, no automatic stale/expired claim detection when config/engine/model/hardware/code changes, and no CI gate refusing release when claims are missing, stale, or failing.
  - No signed assurance-case bundle included in release artifacts.

---

## 3. Prioritized Wave 1 Foundation Plan (EPQ-01, EPQ-02, EPQ-16)

These three are foundational: EPQ-01 defines **what is true**, EPQ-02 defines **which released artifacts and hashes are trusted**, and EPQ-16 defines **what claims are proven about them**. Implement in this order. No live-host mutation is required for Wave 1; all steps are repository/schema/test/CI work plus synthetic fixtures, followed by a separately authorized deployment step.

### 3.1 EPQ-01 — Authoritative machine-readable system specification

**Recommended repository layout**

| Path | Purpose |
|---|---|
| `spec/aihost-system.spec.yml` | Single authoritative specification (machine-readable YAML). |
| `schemas/system-spec.schema.json` | JSON Schema (draft 2020-12) validating the spec and cross-references. |
| `docs/system-spec.md` | Generated human-readable view (never hand-edited). |
| `scripts/system_spec.py` | `validate`, `render`, `extract-from-inventory`, `diff-inventory` commands. |
| `tests/test_system_spec.py` | Schema/cross-reference/parity tests. |

**Exact schema shape (required top-level fields, `additionalProperties: false`)**

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://aihost.local/schemas/system-spec.schema.json",
  "title": "AIHost EPQ-01 Authoritative System Specification",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "spec_id",
    "spec_revision",
    "status",
    "release_binding",
    "hardware_profiles",
    "hosts",
    "engines",
    "models",
    "pools",
    "routes",
    "model_aliases",
    "api_capabilities",
    "security_boundaries",
    "unsupported_configurations",
    "requalification_triggers"
  ],
  "properties": {
    "schema_version": { "const": "1.0.0" },
    "spec_id": { "type": "string", "pattern": "^[a-z0-9][a-z0-9._-]*$" },
    "spec_revision": { "type": "string" },
    "status": { "enum": ["draft", "active", "superseded"] },
    "release_binding": {
      "type": "object",
      "additionalProperties": false,
      "required": ["repo_commit", "release_manifest_digest"],
      "properties": {
        "repo_commit": { "$ref": "#/$defs/git_sha" },
        "release_manifest_digest": { "$ref": "#/$defs/sha256" }
      }
    },
    "hardware_profiles": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": false,
        "required": ["path", "profile_sha256", "platform", "cpu", "gpu", "memory", "storage", "pcie", "firmware"],
        "properties": {
          "path": { "type": "string" },
          "profile_sha256": { "$ref": "#/$defs/sha256" },
          "qualification_status": { "enum": ["commissioned", "qualified", "uncommissioned", "retired"] },
          "platform": { "type": "object" },
          "cpu": { "type": "object" },
          "gpu": { "type": "object" },
          "memory": { "type": "object" },
          "storage": { "type": "object" },
          "pcie": { "type": "object" },
          "firmware": { "type": "object" }
        }
      }
    },
    "hosts": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": false,
        "required": ["hardware_profile", "platform_release", "node_roles", "endpoints", "allowed_client_cidrs", "tls", "reconcile"],
        "properties": {
          "hardware_profile": { "type": "string" },
          "platform_release": { "type": "string" },
          "node_roles": { "type": "object" },
          "endpoints": { "type": "object" },
          "allowed_client_cidrs": { "type": "array", "items": { "type": "string" } },
          "tls": { "type": "object" },
          "reconcile": { "type": "object" }
        }
      }
    },
    "engines": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": false,
        "required": ["type", "version_or_revision", "runtime_digest", "adapter", "supported_features", "unsupported_features"],
        "properties": {
          "type": { "enum": ["llama.cpp-sycl", "llama.cpp-hip", "llama.cpp-vulkan", "strata", "hrx-loom", "vllm-xpu", "gufo"] },
          "version_or_revision": { "type": "string" },
          "runtime_digest": { "type": "string", "pattern": "^(sha256:[a-f0-9]{64}|[a-f0-9]{64})$" },
          "binary_sha256": { "$ref": "#/$defs/sha256" },
          "adapter": { "type": "string" },
          "supported_features": { "type": "array", "items": { "type": "string" } },
          "unsupported_features": { "type": "array", "items": { "type": "string" } },
          "metrics_path": { "type": "string" }
        }
      }
    },
    "models": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": false,
        "required": ["served_name", "artifact_paths", "artifact_sha256", "quantization", "source_repo", "source_revision", "context_length", "max_concurrency", "reasoning_budget", "answer_allowance", "capabilities", "qualification"],
        "properties": {
          "served_name": { "type": "string" },
          "artifact_paths": { "type": "array", "items": { "type": "string" } },
          "artifact_sha256": { "type": "array", "items": { "$ref": "#/$defs/sha256" } },
          "quantization": { "type": "string" },
          "source_repo": { "type": "string" },
          "source_revision": { "type": "string" },
          "context_length": { "type": "integer", "minimum": 1 },
          "max_concurrency": { "type": "integer", "minimum": 1 },
          "reasoning_budget": { "type": ["integer", "null"], "minimum": 0 },
          "answer_allowance": { "type": "integer", "minimum": 1 },
          "capabilities": { "type": "array", "items": { "type": "string" } },
          "qualification": { "type": "object" }
        }
      }
    },
    "pools": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": false,
        "required": ["workers", "context_limit", "max_concurrency", "fallback"],
        "properties": {
          "workers": { "type": "array", "items": { "type": "string" } },
          "context_limit": { "type": "integer", "minimum": 1 },
          "max_concurrency": { "type": "integer", "minimum": 1 },
          "fallback": { "type": "array", "items": { "type": "string" } }
        }
      }
    },
    "routes": { "type": "array", "items": { "type": "object" } },
    "model_aliases": { "type": "object" },
    "api_capabilities": {
      "type": "object",
      "additionalProperties": false,
      "required": ["endpoints", "streaming", "tools", "structured_output", "reasoning", "unsupported"],
      "properties": {
        "endpoints": { "type": "array", "items": { "type": "string" } },
        "streaming": { "type": "object" },
        "tools": { "type": "object" },
        "structured_output": { "type": "object" },
        "reasoning": { "type": "object" },
        "unsupported": { "type": "array", "items": { "type": "string" } }
      }
    },
    "security_boundaries": { "type": "object" },
    "unsupported_configurations": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["id", "rule", "enforced_by", "reason"],
        "properties": {
          "id": { "type": "string" },
          "rule": { "type": "string" },
          "enforced_by": { "type": "array", "items": { "type": "string" } },
          "reason": { "type": "string" }
        }
      }
    },
    "requalification_triggers": { "type": "array", "items": { "type": "object" } }
  },
  "$defs": {
    "sha256": { "type": "string", "pattern": "^[a-f0-9]{64}$" },
    "git_sha": { "type": "string", "pattern": "^[a-f0-9]{40}$" }
  }
}
```

**Implementation steps**

1. **Author the schema and spec** from existing production truth: resolve the current topology into `spec/aihost-system.spec.yml` (5820: GPU0 `MiniCPM5-15B-A2.5B-Q8_0` llama.cpp SYCL, GPU1 Strata `qwen3.8-flash-next-coder-iq1_m`, 2× MiniCPM5 slots/1 Strata slot/64 Loom peer slots; MS-S1: exclusive HRX Loom `Qwen/Qwen4-35B-A3B`; retired vLLM/Gufo/HIP/Vulkan kept only as explicitly retired/rollback entries; models include all artifact hashes, source repo/revision, context, concurrency, reasoning/answer bounds, capability evidence and `valid_until`). Correct the `d5820_dual_b65` memory profile (32 GB class or whatever host evidence proves) within the spec and original profile via a reviewed change.
2. **Add cross-reference validator** `scripts/system_spec.py validate`:
   - Every route pool exists; every pool worker exists; every worker engine/model exists; every host hardware profile exists.
   - `pool.context_limit <= min(model.context_length)`; `pool.max_concurrency <= sum(worker.max_concurrency)`; `reasoning_budget <= engine worker cap`; `answer_allowance > 0`; finite output policy present.
   - Every `artifact_sha256` is 64-hex; every engine runtime digest is pinned (not `latest` floating tag); no model uses `main`/`master`/`HEAD`; route aliases reference valid pools.
   - Required unsupported rules exist at minimum: retired vLLM workers stopped, GPU1 has no llama.cpp worker on 5820, MS-S1 local-origin inference rejected, workload scopes cannot pin workers, no unbounded `max_tokens`, no direct non-gateway worker access.
   - Reject unknown keys (`additionalProperties: false`).
3. **Bind to deployment/routing/docs**:
   - Make spec the authority (or generate inventory role vars from it) and add `scripts/system_spec.py diff-inventory` that asserts parity with `inventory/production/host_vars/ai-5820-01.yml`, `ai-ms-s1-max-01.yml`, `profiles/hardware/*`, gateway routes/workers/aliases, and role defaults. Any mismatch fails CI.
   - Generate `docs/system-spec.md` from the spec and update `README.md`, `docs/architecture.md`, `docs/model-catalog.md` to reference generated tables; add doc contract test that generated output matches committed file and that source docs do not contradict spec model/engine/port fields.
4. **Expose to Ansible/preflight**: add an Ansible assertion/include (e.g., `tasks/system_spec_preflight.yml`) validating the checked-out spec against inventory before deployment; no host mutation required to validate.
5. **CI/test gate**: add `tests/test_system_spec.py` to fast-gate/quality and `Makefile` `spec-check` target; include spec digest in EPQ-02 release manifest and EPQ-16 record digest inputs.
6. **Acceptance for Wave 1 EPQ-01**: schema-valid spec exists; parity + cross-reference tests pass; docs generated; contradictions resolved (README/architecture/model/ports/hardware memory); release manifest records spec digest; EPQ-16 claim `EPQ-01` can cite the spec digest.

### 3.2 EPQ-02 — Signed release manifest, SBOM, attestations, deployment verification

**Recommended repository layout**

| Path | Purpose |
|---|---|
| `schemas/release-manifest.schema.json` | Schema for release manifest envelope + SBOM reference + attestations. |
| `schemas/sbom-reference.schema.json` | Optional SBOM metadata reference schema (or embedded in manifest). |
| `scripts/release-bundle.py` | Build deterministic release manifest, collect file/artifact hashes, invoke SBOM generation, create attestations, sign. |
| `scripts/verify-release-manifest.py` | Verify signature, manifest schema, SBOM digest, subject digests, and optional host-observed hashes; fail closed. |
| `trust/release-signing.pub` | Public verification key fingerprint(s) only (private key never in repo; held offline/HSM/Vault-operated). |
| `evidence/releases/<release_id>/` | `release-manifest.json`, `release-manifest.sig`, `sbom.cdx.json`, `attestations.json`, `SHA256SUMS`. |
| `tests/test_release_manifest.py` | Schema, canonicalization/signature verify/fail-closed, SBOM reference, hash binding, stage/activation gate tests. |

**Exact manifest schema shape**

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://aihost.local/schemas/release-manifest.schema.json",
  "title": "AIHost Signed Release Manifest",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "release_id",
    "created_at",
    "source",
    "system_spec",
    "subjects",
    "sbom",
    "attestations",
    "signature"
  ],
  "properties": {
    "schema_version": { "const": "1.0.0" },
    "release_id": { "type": "string", "pattern": "^[a-z0-9-]+-sha256-[a-f0-9]{64}$" },
    "created_at": { "type": "string", "format": "date-time" },
    "source": {
      "type": "object",
      "additionalProperties": false,
      "required": ["repository", "commit", "tree_sha", "dirty"],
      "properties": {
        "repository": { "type": "string" },
        "commit": { "type": "string", "pattern": "^[a-f0-9]{40}$" },
        "tree_sha": { "type": "string", "pattern": "^[a-f0-9]{40}$" },
        "dirty": { "const": false }
      }
    },
    "system_spec": {
      "type": "object",
      "additionalProperties": false,
      "required": ["path", "sha256"],
      "properties": {
        "path": { "const": "spec/aihost-system.spec.yml" },
        "sha256": { "type": "string", "pattern": "^[a-f0-9]{64}$" }
      }
    },
    "subjects": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["name", "kind", "path_or_ref", "sha256", "size_bytes", "version"],
        "properties": {
          "name": { "type": "string" },
          "kind": { "enum": ["gateway-code", "gateway-lock", "ansible-role", "playbook", "config-template", "container-image", "engine-binary", "model-artifact", "python-wheel-lock", "rust-lock", "host-config"] },
          "path_or_ref": { "type": "string" },
          "sha256": { "type": "string", "pattern": "^[a-f0-9]{64}$" },
          "size_bytes": { "type": "integer", "minimum": 0 },
          "version": { "type": "string" }
        }
      }
    },
    "sbom": {
      "type": "object",
      "additionalProperties": false,
      "required": ["format", "spec_version", "path", "sha256"],
      "properties": {
        "format": { "enum": ["cyclonedx-json", "spdx-json"] },
        "spec_version": { "type": "string" },
        "path": { "type": "string" },
        "sha256": { "type": "string", "pattern": "^[a-f0-9]{64}$" }
      }
    },
    "attestations": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["subject_sha256", "predicate_type", "predicate_path", "predicate_sha256", "observed_at", "observer"],
        "properties": {
          "subject_sha256": { "type": "string", "pattern": "^[a-f0-9]{64}$" },
          "predicate_type": { "enum": ["model-hash", "engine-hash", "container-digest", "dependency-lock", "host-observation"] },
          "predicate_path": { "type": "string" },
          "predicate_sha256": { "type": "string", "pattern": "^[a-f0-9]{64}$" },
          "observed_at": { "type": "string", "format": "date-time" },
          "observer": { "type": "string" }
        }
      }
    },
    "signature": {
      "type": "object",
      "additionalProperties": false,
      "required": ["method", "key_fingerprint", "signed_payload_sha256", "bundle_path"],
      "properties": {
        "method": { "enum": ["sigstore-cosign", "minisign", "gpg-detached"] },
        "key_fingerprint": { "type": "string" },
        "signed_payload_sha256": { "type": "string", "pattern": "^[a-f0-9]{64}$" },
        "bundle_path": { "type": "string" }
      }
    }
  }
}
```

Signing rule: canonicalize the manifest **without** the `signature` block (canonical JSON: UTF-8, sorted keys, no insignificant whitespace; or DSSE in-toto envelope if cosign is chosen), sign bytes with the release key, store detached signature/bundle, and verify `signed_payload_sha256` matches the canonical payload. Prefer Sigstore/cosign with an operator-held key or keyless pinned identity if infrastructure permits; otherwise GPG detached signature/minisign with public key + fingerprint recorded in `trust/release-signing.pub` and documentation. Never store private keys in Git or host images.

**Implementation steps**

1. **Create SBOM generation** in CI/release job (`quality.yml` or new `release.yml`): produce CycloneDX JSON from pinned Python lock files (`requirements.txt`, `requirements-quality.lock`, `requirements-gateway-test.lock`, `roles/orchestrator_gateway/files/gateway-requirements.lock`), container image digests/base metadata (collect from `podman image inspect` on build/host or OCI metadata), Rust `vllm-top/Cargo.lock`, Ansible collections `requirements.yml`, and model/engine artifacts declared in EPQ-01 spec. Hash the SBOM and reference it in manifest.
2. **Create release manifest builder** `scripts/release-bundle.py`:
   - Refuse dirty tree (`git status --porcelain` non-empty) or non-40-hex commit.
   - Reuse `roles/orchestrator_gateway/files/gateway-artifact.py` canonical manifest/digest as one subject; include `gateway-requirements.lock` subject; include all relevant role/playbook/config files, host vars, system spec, engine binaries/images, model artifacts as subjects with exact SHA-256.
   - Generate `attestations.json`: for each engine/model subject record source repo/revision, observed digest, observer command/context, timestamp; for in-repo artifacts record content digest; for remote models record provenance evidence reference (e.g., `evidence/w1211-*/provenance.json` digest) and expected SHA-256; for engine binaries record `sha256sum`/podman image digest check.
   - Sign canonical manifest; write `release-manifest.sig` / `.bundle`; include release manifest digest in `RELEASE_ID` or an additional `release_manifest_digest` field (do not break existing content-addressed gateway identity; keep compatibility mapping in EPQ-01 spec).
3. **Add verifier** `scripts/verify-release-manifest.py` with modes:
   - `verify-bundle`: schema validation, signature verification against trusted public key(s), `source.dirty == false`, every subject file hash matches manifest, SBOM file digest matches, attestation predicates exist and hash-match, system spec digest matches.
   - `verify-target`: on controller/host before activation, verify signature and compare observed deployed file hashes (`gateway-artifact.py` manifest, `strata_worker_cli_sha256`, container/image digest, model file SHA-256) to manifest subjects; fail closed non-zero with structured JSON evidence. Any mismatch or missing attested subject blocks rollout.
   - `verify-release-pin`: ensure inventory `orchestrator_gateway_release_id` / release dir corresponds to signed manifest release ID (bridge current `-sha256-<digest>` identity).
4. **Deployment integration**:
   - `roles/orchestrator_gateway/tasks/main.yml`: require manifest/signature preflight before staging/copying new release; invoke verifier from controller and again against installed release directory in `gateway-readiness`/activation path; record verification receipt/digest in evidence.
   - `roles/model_registry/tasks/download_model.yml` and materialize/read-stamps: verify each downloaded artifact `sha256` matches the EPQ-01 model spec + release manifest attestation; write verification receipt. Even if production model registry remains disabled, the deployment role that installs/validates model files must verify declared hashes against manifest.
   - Worker engine units/activation: verify `strata_worker_cli_sha256`, container image digest (`llama_cpp_container_digest` etc.), and binary hashes before activation; fail closed if missing/mismatch. Add an ExecStartPre/activation check where practical for local binaries.
   - Add `roles/reconcile_controller` preflight check that deployed snapshot/release corresponds to signed manifest (extends `snapshot_guard.py` or separate preflight).
5. **Tests**: `tests/test_release_manifest.py` with temporary keys and synthetic bundles covering valid verify, tampered manifest body, tampered signature, tampered SBOM, modified subject, missing attestation, dirty tree, wrong commit, wrong key fingerprint, missing `trust/release-signing.pub`, and activation refusal on mismatched installed digest. Add schema validation test and CI release-bundle smoke test.
6. **Docs**: `docs/release-integrity.md` (signing ceremony, key custody/rotation, SBOM scope, verification modes, failure response, evidence retention); update `docs/v1.0.0/V1.0.0-RELEASE-GATES.md` to include signed manifest/SBOM/attestation gate and remove signed-tag-only reliance.
7. **Acceptance for Wave 1 EPQ-02**: a release manifest with valid signature, SBOM digest, model/engine attestations, and system-spec digest exists under `evidence/releases/`; CI builds it deterministically; verifier passes in CI and fails closed on tamper; deployment preflight/activation tests prove signature/hash enforcement; `trust/release-signing.pub` fingerprint documented and private key not in repo.

### 3.3 EPQ-16 — Machine-verifiable assurance-case records and 0/16 release-gate tracker

**Recommended repository layout**

| Path | Purpose |
|---|---|
| `schemas/assurance-case-record.schema.json` | Schema for one claim/evidence record. |
| `schemas/assurance-tracker.schema.json` | Schema for the 0/16 tracker. |
| `assurance/records/<claim_id>.json` | One machine-readable claim record per work package/claim. |
| `assurance/EPQ-1.0-tracker.json` | Generated 0/16 tracker (authoritative machine state). |
| `docs/assurance/EPQ-1.0-tracker.md` | Generated human-readable tracker. |
| `scripts/assurance_case.py` | `digest`, `validate`, `verify`, `render-tracker`, `invalidate` commands. |
| `tests/test_assurance_case.py` | Schema/cross-digest/trigger/staleness/tracker tests. |

**Exact assurance-case record schema shape**

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://aihost.local/schemas/assurance-case-record.schema.json",
  "title": "AIHost EPQ-1.0 Assurance Case Record",
  "type": "object",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "claim_id",
    "work_package",
    "claim",
    "acceptance_gate",
    "state",
    "release",
    "config_digest",
    "engine_digests",
    "model_digests",
    "evidence_digest",
    "evidence",
    "verification",
    "requalification_triggers"
  ],
  "properties": {
    "schema_version": { "const": "1.0.0" },
    "claim_id": { "type": "string", "pattern": "^EPQ-[0-9]{2}(-[A-Z0-9._-]+)?$" },
    "work_package": { "enum": ["EPQ-01","EPQ-02","EPQ-03","EPQ-04","EPQ-05","EPQ-06","EPQ-07","EPQ-08","EPQ-09","EPQ-10","EPQ-11","EPQ-12","EPQ-13","EPQ-14","EPQ-15","EPQ-16"] },
    "claim": { "type": "string", "minLength": 10 },
    "acceptance_gate": { "const": "L3-ENTERPRISE-PRODUCTION-READY" },
    "state": { "enum": ["NOT_ESTABLISHED", "EVIDENCE_PENDING", "STALE", "FAILED", "VERIFIED"] },
    "release": {
      "type": "object",
      "additionalProperties": false,
      "required": ["version", "commit", "release_manifest_digest", "system_spec_digest"],
      "properties": {
        "version": { "type": "string" },
        "commit": { "type": "string", "pattern": "^[a-f0-9]{40}$" },
        "release_manifest_digest": { "type": "string", "pattern": "^[a-f0-9]{64}$" },
        "system_spec_digest": { "type": "string", "pattern": "^[a-f0-9]{64}$" }
      }
    },
    "config_digest": { "type": "string", "pattern": "^[a-f0-9]{64}$" },
    "engine_digests": {
      "type": "object",
      "additionalProperties": { "type": "string", "pattern": "^[a-f0-9]{64}$" }
    },
    "model_digests": {
      "type": "object",
      "additionalProperties": { "type": "string", "pattern": "^[a-f0-9]{64}$" }
    },
    "evidence_digest": { "type": "string", "pattern": "^[a-f0-9]{64}$" },
    "evidence": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["evidence_id", "path", "sha256", "collected_at", "collector", "scope"],
        "properties": {
          "evidence_id": { "type": "string" },
          "path": { "type": "string" },
          "sha256": { "type": "string", "pattern": "^[a-f0-9]{64}$" },
          "collected_at": { "type": "string", "format": "date-time" },
          "collector": { "type": "string" },
          "command": { "type": "string" },
          "scope": { "enum": ["source", "local-test", "ci", "rendered-ansible", "installed-host", "live-probe", "independent-review"] }
        }
      }
    },
    "verification": {
      "type": "object",
      "additionalProperties": false,
      "required": ["verifier", "executed_at", "exit_code", "independent"],
      "properties": {
        "verifier": { "type": "string" },
        "executed_at": { "type": "string", "format": "date-time" },
        "exit_code": { "const": 0 },
        "independent": { "type": "boolean" },
        "verification_digest": { "type": "string", "pattern": "^[a-f0-9]{64}$" }
      }
    },
    "requalification_triggers": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["type", "condition"],
        "properties": {
          "type": { "enum": ["release_change", "config_change", "engine_change", "model_change", "hardware_change", "policy_change", "drift_detected", "time_expiry", "incident", "schema_change"] },
          "condition": { "type": "string" },
          "paths": { "type": "array", "items": { "type": "string" } },
          "max_age_days": { "type": "integer", "minimum": 1 },
          "invalidates": { "type": "array", "items": { "type": "string" } }
        }
      }
    },
    "previous_record_digest": { "type": ["string", "null"], "pattern": "^[a-f0-9]{64}$" },
    "notes": { "type": "string" }
  }
}
```

**Digest and tracker rules (machine-verifiable)**

- `evidence_digest`: canonical SHA-256 over the sorted list of `(evidence.path, evidence.sha256, evidence.evidence_id)` entries (define algorithm in one helper; tests pin expected vector). If a single evidence bundle, still include its canonical digest of member files.
- `config_digest`: SHA-256 of rendered/composed config inputs (system spec + inventory/rendered gateway config/rules/dashboards), excluding volatile timestamps; define in `scripts/assurance_case.py`.
- `engine_digests` / `model_digests`: keyed by engine/model ID with exact SHA-256 from EPQ-01/EPQ-02 manifest; validator requires every engine/model in the claim scope exists in the release manifest and digest matches.
- `evidence_digest` must change when any listed evidence file changes; a claim whose `release`/`config`/`engine`/`model` digests differ from current manifest/spec is automatically **STALE** and cannot count toward gate.
- Tracker file shape:

```json
{
  "schema_version": "1.0.0",
  "assessment_id": "EPQ-1.0",
  "release_gate": "L3-ENTERPRISE-PRODUCTION-READY",
  "release_manifest_digest": "<64-hex or null>",
  "system_spec_digest": "<64-hex or null>",
  "satisfied": 0,
  "total": 16,
  "generated_at": "2026-12-18T00:00:00Z",
  "work_packages": [
    {"epq_id": "EPQ-01", "state": "NOT_ESTABLISHED", "claim_ids": [], "blockers": ["no authoritative machine-readable system spec"]},
    {"epq_id": "EPQ-02", "state": "EVIDENCE_PENDING", "claim_ids": [], "blockers": ["no signed manifest/SBOM/attestation/deployment verification"]}
  ]
}
```

**Implementation steps**

1. **Create schemas and canonical digest utility** (`schemas/assurance-case-record.schema.json`, `assurance-tracker.schema.json`, `scripts/assurance_case.py`). Use `jsonschema` draft 2020-12 validation (already available in dependencies/CI; verify pinned) and a deterministic canonical JSON helper.
2. **Seed 16 records** in `assurance/records/EPQ-01.json` … `EPQ-16.json` honestly from this assessment: `EPQ-01`/`EPQ-16` `NOT_ESTABLISHED`, partially satisfied WPs `EVIDENCE_PENDING` with blockers, substantially satisfied WPs `EVIDENCE_PENDING` with the exact existing verification references and missing release-bound digest/assurance linkage. **No claim may be marked `VERIFIED` until its evidence is valid, current, signed/manifest-bound, and its verifier command/test exits 0 with recorded digest.** Initial tracker renders **0/16**.
3. **Make evidence digest-bound**: `scripts/assurance_case.py digest --files ...` computes `evidence_digest`; include `assurance/EPQ-1.0-tracker.json` / records digest in release manifest subjects (EPQ-02); include system spec digest in all records; include `spec/aihost-system.spec.yml` and release manifest digest in `verification` evidence path or record fields.
4. **Requalification automation**: `assurance_case.py invalidate --changed-path <path> --release <manifest>` computes changed paths/digests and marks affected records `STALE` based on `paths`/digest mismatch/`max_age_days`; run in CI on every PR and at release promotion; add tests for release commit change, engine digest change, model digest change, config spec change, evidence tamper, expired evidence, and explicit requalification path.
5. **Tracker generation and CI gate**: `scripts/assurance_case.py render-tracker` produces `assurance/EPQ-1.0-tracker.json` + `docs/assurance/EPQ-1.0-tracker.md` from records; `verify` fails if tracker disagrees with records, any record is invalid/schema-failing, any WP has zero current records, any required digest mismatch, or any `blocked` claim when gating release. Add `tests/test_assurance_case.py`; wire into `fast-gate.yml`/`quality.yml` and release job with rule: release promotion allowed only when `satisfied == 16 && total == 16` and all records `state == VERIFIED`.
6. **Machine-readable 0/16 tracker artifact**: commit initial `assurance/EPQ-1.0-tracker.json` showing 0/16 with blockers; document in `docs/assurance/EPQ-1.0-tracker.md` and cross-link from `docs/README.md`/`docs/v1.0.0/V1.0.0-RELEASE-GATES.md` (update documentation contract index accordingly — do not edit existing docs until implementation wave is authorized; this assessment records the design).
7. **Acceptance for Wave 1 EPQ-16**: schema validates all records; tracker generation reproducible; digest/staleness tests pass; release manifest embeds record/tracker digest; CI release gate refuses incomplete/stale/unsigned records; initial state truthfully **0/16**.

### 3.4 Wave 1 execution sequence

1. EPQ-01 schema + spec + cross-reference/diff tests + doc generation/fix contradictions.
2. EPQ-02 manifest schema + SBOM + attestation bundle + verifier + CI release bundle + Ansible/activation preflight tests (synthetic/temporary only).
3. EPQ-16 schema + digest utility + 16 seeded records + 0/16 tracker + invalidation tests; integrate EPQ-01/02 digests into records and release manifest.
4. Run targeted tests only (per AGENTS.md guardrails): `tests/test_system_spec.py`, `tests/test_release_manifest.py`, `tests/test_assurance_case.py`, plus existing `tests/test_gateway_release_identity.py` and `tests/test_model_registry_contract.py`; do not run full suite unless explicitly authorized.
5. No live-host deployment in this assessment wave; any later deployment must follow `AGENTS.md` host-limited, role-tagged, lease-aware rules.

---

## 4. Quick Check — `test_bounded_operations` from `51d36827`

**Status: NOT open at current origin/main (`ba785876`).** It is green and should not be bundled into Wave 1 as an open defect.

- **Test:** `tests/test_reliability_workers.py::test_bounded_operations`
- **Current evidence:** `.venv/bin/pytest tests/test_reliability_workers.py -q --tb=short -k bounded_operations` → **`1 passed, 20 deselected in 3.18s`**.
- **Commit check:** the same test body exists at `51d36827` and at `HEAD` (`ba785876`); `git diff 51d36827..HEAD` touches only `roles/observability/tasks/alertmanager.yml` and `roles/orchestrator_gateway/tasks/restart.yml` relative to that commit (both changes are unrelated to the test's bounded-uri/wait/pull checks, and the test passes at `HEAD`). The historical note in `docs/superpowers/specs/2026-12-15-b11-managed-services.md:164-165` recorded an earlier baseline failure at `tests/test_reliability_workers.py:117` on a missing explicit retry policy; that failure was resolved by subsequent commits (including the retry contract work) before this baseline.
- **Recommendation:** mark it closed as already green; no Wave 1 work item needed. If desired, carry it only as a regression assertion under EPQ-13/EPQ-15 CI evidence (the test already runs in the suite).

---

## Appendix A — Verified baseline references

- **Wave 1:** tag `wave1-517-verified`; `docs/superpowers/plans/2026-12-15-defect-register.md`, `docs/superpowers/plans/2026-12-15-defect-remediation.md`, `docs/superpowers/specs/2026-12-15-b01..b23-*.md`, `docs/superpowers/specs/2026-12-15-defect-acceptance.md`, `docs/superpowers/specs/2026-12-15-reviewer-dispositions.md` (517/517 traceability, 500 accepted + 17 duplicate canonical, zero open rows).
- **Wave 2:** tag `wave2-verified`; `docs/superpowers/specs/2026-12-17-wave2-defect-discovery.md` (W2-001..W2-009 all VERIFIED & CLOSED; live evidence for Vault/tmpfs secrets, RBAC/pinning, guardrails, sticky fallback, R5 rescue, snapshot guard, read-only drift check, TLS cert AIOps routing, peer-Loom canonicalization).
- **Observability:** tags `obs-wave1-verified`, `obs-wave2-dashboards-verified`; `docs/observability-wave2-verification.md`; 74 promtool rules, 4 dashboards, live 10/10 targets, Alertmanager v0.35.1, canary/dead-man verified.
- **AIOps:** tags `aiops-closed-loop-v1` (`51d36827`), `aiops-closed-loop-v1.1` (`ba785876`); closed-loop safety/verification/memory/predictive trends; `tests/test_aiops*.py`; live post-deploy health and alert state verified in Wave 2 closure records.

## Appendix B — EPQ-01 contradictions to resolve in Wave 1

1. `README.md` / `docs/architecture.md` model/GPU/port mapping vs `inventory/production/host_vars/ai-5820-01.yml` (current production: MiniCPM5 on GPU 0 port `8002`; Strata on GPU 1 port `8001`; MS-S1 Loom peer; retired vLLM/Gufo/HIP/Vulkan retained only as rollback/retired state).
2. `profiles/hardware/d5820_dual_b65.yml` memory expectation (`expected: 64`, tolerance 4) vs `README.md` / architecture 32 GB ECC DDR4 — must be resolved from hardware evidence.
3. OS baseline prose in `README.md` vs production `platform_release: "26.04"` / `resolute` on both `ai-5820-01` and `ai-ms-s1-max-01`.
4. `docs/security/issue-4-vault-gap-and-design.md` dated deployment-gap narrative vs current Vault roles/deployed state and outstanding production restore/unseal ceremony.
5. Existing docs list `ai-p620-01` as uncommissioned future profile while top-level README groups it with baseline/targets — spec must declare its `uncommissioned` status explicitly and keep it out of production deployment/routing bindings.
