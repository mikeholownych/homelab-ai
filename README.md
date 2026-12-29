# homelab-ai — Local AI Platform Configuration-as-Code

`homelab-ai` is a production-oriented Configuration-as-Code (CaC) platform for deploying and operating heterogeneous local AI inference fleets with Ansible. It is designed for engineers and homelab operators who want a reproducible, patched, observable and auditable inference platform on their own hardware rather than a collection of hand-maintained host scripts.

The platform combines a unified OpenAI-compatible inference gateway, idempotent host/GPU/APU configuration roles, rolling deployment and drift control, a full observability and closed-loop AIOps stack, and machine-verifiable release assurance.

---

## Core Platform Capabilities

### Heterogeneous Multi-Node Orchestration (`orchestrator_gateway`)

`orchestrator_gateway` is a unified OpenAI-compatible API gateway routing across mixed GPU/APU backends — for example `llama.cpp` SYCL/ROCm workers, Strata, HRX Loom, or custom OpenAI-compatible workers. Capabilities include:

- Pool- and worker-aware routing across hosts with different accelerators, models and serving engines.
- Sticky-session affinity with automatic failover when the preferred pool or worker becomes unavailable, saturated or circuit-broken.
- Token-fit candidate filtering across mixed context windows, including structured `413 context_window_exceeded` / `400 context_length_exceeded` responses when no candidate pool can fit a request.
- RBAC and principal scoping: workload, telemetry, monitoring, qualification and admin scopes, plus scoped worker pinning for admin/qualification principals.
- Runtime input/output guardrails, bounded reasoning/output limits, request quotas, response caching, circuit breakers and W3C trace context propagation.
- Single remote TLS front door with an in-host loopback monitoring listener; local-origin workload requests are refused.

### Zero-Downtime Rolling Deployments & Drift Control

- Idempotent Ansible deployment roles for OS baseline, storage, GPU/APU drivers, inference runtimes, gateways, observability and security policy.
- R5 drain-and-safe-swap rollouts with automatic drain rollback on failure and strict post-activation health/identity verification.
- Content-addressed gateway release identities and durable activation recovery for interrupted deployments.
- Vault-backed secret injection into root-only tmpfs runtime files; no plaintext secrets in Git or Ansible Vault.
- Read-only configuration drift verification via `playbooks/drift-check.yml`, fail-closed validation aggregation, and controller-side scheduled reconciliation from a pinned repository snapshot.

### Full-Stack Observability & Closed-Loop AIOps

- Metrics, logs and traces built from code: Grafana Alloy, VictoriaMetrics, vmalert, Alertmanager, Loki, Tempo and Grafana.
- A six-dashboard Grafana IT Operations & SecOps suite covering appliance/GPU telemetry, inference performance, host and GPU health, observability stack health, SLO/executive posture and security/compliance.
- `vllm-top` v1.4.0 terminal console for dynamic gateway-discovered fleet/worker metrics and GPU/APU telemetry, configured via endpoint-only `fleet.toml`.
- Closed-loop AIOps triage engine with bounded automated remediation, global action budgets, deploy-lease awareness, post-remediation health verification, episodic incident memory and predictive trend alerts.
- Alert-to-runbook coverage with sanitized incident annotations and an explicit single-organization notification boundary.

### Machine-Verifiable Release & Assurance Qualification (EPQ-1.0)

- Declarative system specification in [`spec/aihost-system.spec.yml`](spec/aihost-system.spec.yml) with schema validation and inventory/hardware parity checks.
- Offline-signed release manifests with deterministic CycloneDX SBOMs, subject digests and model/engine attestations under `evidence/releases/`.
- Automated assurance-case records, tracker rendering and release gates via `make epq`, requiring all EPQ-01..EPQ-16 claims to be `VERIFIED` with release-bound, current evidence.

> **Reference Production Profile:** The repository ships one concrete worked deployment profile captured in [`spec/aihost-system.spec.yml`](spec/aihost-system.spec.yml) and rendered at [`docs/system-spec.md`](docs/system-spec.md). Use it as a reference for inventory shape, hardware/model/engine pins, route tables, access-control matrices and observability SLOs, then adapt every value to your own environment.

---

## Getting Started / Adapting to Your Environment

Follow this sequence to adopt the platform on your own hardware. Substitute your own paths and hostnames (`<your-env>`, `<inference-host>`, `<observability-host>`, `<gateway-host>`, `<vault-host>`).

### 1. Copy and customize inventory and hardware profiles

1. Create an environment inventory under `inventory/<your-env>/` (start from `inventory/production/hosts.yml` and `inventory/production/group_vars/`).
2. Copy `inventory/production/host_vars/TEMPLATE.yml` to `inventory/<your-env>/host_vars/<inference-host>.yml` and replace every `REPLACE_ME` value (`ansible_host`, `node_metadata.environment`, `hardware_profile`, capabilities/features, storage/GPU/worker/gateway settings).
3. Copy `profiles/hardware/template.yml` to `profiles/hardware/<your-profile>.yml` and populate it from actual `dmidecode`, `lspci`, GPU/APU and sysfs evidence. Reference it via `hardware_profile` in host vars.
4. Keep `os_tuning_profile: baseline` until measured tuning evidence justifies a candidate (profiles live under `profiles/tuning/` and validate against `schemas/os-tuning.schema.json`).
5. Declare one or more inference workers in the host vars (`orchestrator_gateway_workers`, routes, model aliases, context/concurrency envelopes). Add an observability host inventory entry for Grafana/VictoriaMetrics/Alertmanager/Loki/Tempo and a Vault host entry if Vault is managed by this repository or externally.

See [`inventory/README.md`](inventory/README.md), [`docs/architecture.md`](docs/architecture.md), [`docs/commissioning.md`](docs/commissioning.md) and [`docs/tuning.md`](docs/tuning.md).

### 2. Configure Vault and TLS secrets

HashiCorp Vault is the secret authority. No credential is committed to Git, and Ansible Vault is not used.

1. Provision AppRole credentials to the controller-protected path (or host `/etc/vault/role-id` and `/etc/vault/secret-id` when the host self-runs) following [`docs/vault.md`](docs/vault.md).
2. Create the required KV paths under the prefix declared by your inventory (for example shared secrets, host-specific secrets, service keys and observability credentials). Runtime copies are written only to root-only mode-0600 tmpfs files.
3. Configure gateway TLS: the Ansible controller generates and retains the private CA key outside the repository and installs the server leaf; clients trust the published CA anchor. Keep private keys offline and never place them in inventory or logs. See [`docs/gateway-auth-hardening.md`](docs/gateway-auth-hardening.md), [`docs/security/key-custody-and-rotation.md`](docs/security/key-custody-and-rotation.md) and the renewal runbook [`docs/operations/gateway-tls-cert-renewal.md`](docs/operations/gateway-tls-cert-renewal.md).
4. Store only public fingerprints/trust anchors in the repository. For release signing, keep the Ed25519 private key outside the repository.

### 3. Run bootstrap, preflight and drift checks

```bash
# Install controller tooling (Python 3.12+, Ansible, pinned collections)
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.txt
# Galaxy acquisition is suspended during the upstream security incident.
# This command fails closed during the incident.
.venv/bin/python -m tools.ada.incident_guard
```

Stop here while acquisition is blocked. Before continuing, obtain an independently
approved complete offline bundle and policy pin and follow the
[approved offline installation procedure](docs/assurance/ada-1.md#installation-and-recovery).
The following commands require the launcher and collection path selected through
the separately authorized procedure. They do not initialize production dependency trust.

```bash
# Select these paths through the authorized offline installation procedure.
# Define this function in the shell used for every subsequent example.
qualified_playbook() {
  if [ -z "${ADA_QUALIFIED_VENV:-}" ] || [ -z "${ANSIBLE_COLLECTIONS_PATH:-}" ]; then
    printf '%s\n' 'Select the qualified environment and collection path first.' >&2
    return 1
  fi
  ANSIBLE_COLLECTIONS_PATH="$ANSIBLE_COLLECTIONS_PATH" ANSIBLE_COLLECTIONS_SCAN_SYS_PATH=false \
    "$ADA_QUALIFIED_VENV/bin/ansible-playbook" "$@"
}
# Bootstrap access, baseline packages, operator keys and Vault preflight
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/bootstrap.yml \
  --limit <inference-host> --ask-become-pass --tags bootstrap,vault

# Read-only preflight and configuration drift check
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/validate.yml --limit <inference-host>
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/drift-check.yml --limit <inference-host> --check
```

### 4. Deploy with Ansible

```bash
# Full desired-state convergence for an inference host
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/site.yml --limit <inference-host>

# Converge the observability host (Alloy, VictoriaMetrics, vmalert, Alertmanager, Grafana, Loki, Tempo)
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/site.yml --limit <observability-host>
```

Gateway releases use content-addressed identities and R5 drain/safe-swap rollouts. Validate the release manifest before activation (`playbooks/release-preflight.yml` / `tasks/release_manifest_preflight.yml`) and use the candidate transaction playbooks for controlled upgrades.

### 5. Verify health and telemetry

```bash
# Strict gateway health and model discovery (bearer token from your protected client path)
curl --cacert <gateway-ca.crt> -H "Authorization: Bearer <token>" \
  "https://<gateway-host>:8443/health?strict=true"
curl --cacert <gateway-ca.crt> -H "Authorization: Bearer <token>" \
  "https://<gateway-host>:8443/v1/models"

# Terminal console: live fleet view or one-shot snapshot
vllm-top
vllm-top --once --json

# Independent validation and benchmark
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/validate.yml --limit <inference-host>
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/benchmark.yml \
  --limit <inference-host> -e "benchmark_profile=small"
```

Open Grafana on `<observability-host>` and verify the six IT Operations/SecOps dashboards, target freshness, canary heartbeat and Alertmanager health. See [`docs/observability.md`](docs/observability.md).

---

## Reference Configuration and Operations Guide

### 1. Prerequisites

- Operator/controller machine with Python 3.12+ and `venv`.
- SSH connectivity and sudo access to target hosts.
- HashiCorp Vault accessible over HTTPS with AppRole credentials (or an out-of-band machine secret).
- Pinned Python packages and independently approved offline Ansible collections. See [ADA-1](docs/assurance/ada-1.md).
- An inventory under `inventory/<your-env>/` (see `inventory/README.md`) and hardware/tuning profiles under `profiles/`.

### 2. Supported Host Profile

Supported hosts include bare-metal GPU servers (discrete accelerator profiles) and unified-memory APU systems, with per-host hardware profiles under `profiles/hardware/`. A hardware profile declares expected platform identity, CPU, GPU/APU count, memory, PCIe/link expectations and firmware prerequisites; validation fails closed on mismatches. Shipped profiles are worked examples — create a profile for your hardware from observed evidence.

### 3. Ubuntu Install Assumptions

- **Ubuntu 26.04 LTS** is the primary production baseline for supported inference/observability hosts; **Ubuntu 24.04 LTS** is retained for the legacy baseline/container harness.
- Standard ext4/XFS root filesystem on NVMe and a dedicated data volume mounted at `/var/lib/local-ai` for models, caches and local evidence.
- Initial administrative user with sudo and active SSH server.
- BIOS/firmware settings: Above 4G Decoding enabled, Resizable BAR enabled where applicable, IOMMU (AMD-Vi / Intel VT-d) enabled, and approved firmware applied.
- GPU/APU vendor stack choices are release-specific and fail closed before mutation until the pinned repository/key/compute checks pass.

### 4. Inventory

Inventory lives under `inventory/<your-env>/`:
- `hosts.yml`: host list and group hierarchy (`production`, `inference`, `gpu`, `monitoring`, `cluster`, `observability`, `vault_servers`, `uncommissioned_hosts`).
- `group_vars/`: environment-wide baseline policies, inference/gateway model selection, GPU runtime, monitoring, observability and cluster metadata.
- `host_vars/TEMPLATE.yml`: annotated template for host-specific overrides (`ansible_host`, hardware profile, tuning profile, feature toggles, storage, workers, routes, release bindings).
- `host_vars/<host>.yml`: concrete host overrides. Keep model/engine pins exact and immutable.

### 5. Vault

HashiCorp Vault is the sole secret authority. `roles/vault_integration` authenticates with AppRole on the controller (or host-protected credential files for snapshot self-runs), resolves short-lived tokens and minimizes secret exposure. Runtime secrets are staged to root-only `0600` files on tmpfs. See [`docs/vault.md`](docs/vault.md), [`docs/security/key-custody-and-rotation.md`](docs/security/key-custody-and-rotation.md) and the encrypted backup/restore runbook.

### 6. Bootstrap

```bash
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/bootstrap.yml \
  --limit <host> --ask-become-pass --tags bootstrap,vault
```

Installs minimal Python/system prerequisites, operator SSH keys, sudo rules and Vault preflight checks. Use `playbooks/commission.yml` for phased initial hardware/storage/driver commissioning.

### 7. Convergence

```bash
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/site.yml --limit <host>
```

`site.yml` is the authoritative desired-state convergence entrypoint. It applies the host's declared roles idempotently; a second run must report no material changes. For deployments to production, prefer tag-scoped or candidate-scoped rollouts over host-wide changes.

### 8. Scheduled Reconciliation

Controller-side systemd user timers (`aihost-reconcile*.timer` / `.service`) reconcile each host from a pinned repository snapshot using `scripts/run-ansible-snapshot`; unattended runs never pull `main`. Each target has `flock` single-instance protection, independent lock directories and evidence logs under `~/.local/share/aihost/reconcile/evidence/`. Scope and move the snapshot explicitly:

```bash
qualified_playbook playbooks/reconcile-controller.yml \
  -e reconcile_controller_snapshot_ref=<reviewed-commit>
```

See [`docs/operations.md`](docs/operations.md) and [`docs/operations/reconciliation-reloads.md`](docs/operations/reconciliation-reloads.md).

### 9. Patching

Patching is strictly Ansible-managed; indiscriminate `apt upgrade`/`dist-upgrade` is prohibited so pinned GPU/runtime stacks are not silently mutated. Routine OS/security allowlists are separated from high-risk components (kernel, vendor GPU/APU driver, Level Zero, inference runtimes, firmware/BIOS).

```bash
# Assessment (dry run)
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/patch.yml --limit <host>
# Apply permitted routine patches (reboot handled/verified by the workflow)
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/patch.yml --limit <host> -e "patch_apply=true"
```

See [`docs/patching.md`](docs/patching.md) and `policies/patching.yml`.

### 10. Upgrades

High-risk runtime upgrades are explicit Git desired-state changes with lifecycle pins (`current`, `candidate`, `previous_known_good`). Gateway upgrades use content-addressed releases and R5 drain/activation recovery.

```bash
# Candidate component upgrade (example lifecycle component; use your pinned component/version)
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/upgrade.yml \
  --limit <host> -e "upgrade_component=llama_cpp upgrade_version=<committed-candidate-version>"
```

Run validation and benchmark gates before promotion. See [`docs/upgrades.md`](docs/upgrades.md) and [`docs/operations/LLAMA-IMAGE-BUMP.md`](docs/operations/LLAMA-IMAGE-BUMP.md).

### 11. Validation

```bash
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/validate.yml --limit <host>
```

Independent read-only probes check hardware, drivers, runtimes, services, security and reconciliation posture and emit `validation.json` conforming to `schemas/validation.schema.json`. Drift checks run in read-only mode:

```bash
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/drift-check.yml --limit <host> --check
```

### 12. Benchmarks

Reproducible benchmark profiles exercise throughput, latency, memory, thermal/power behavior and sustained load (profiles include `small`, `medium_32b`, `large_70b`, `low_precision_moe`, `sustained_load`, configurable in `roles/benchmarking/`):

```bash
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/benchmark.yml \
  --limit <host> -e "benchmark_profile=sustained_load"
```

OS tuning is evidence-driven: baseline -> benchmark -> one controlled candidate -> benchmark -> compare -> promote or reject (`docs/tuning.md`, `policies/tuning.yml`).

### 13. Evidence

Lifecycle runs write evidence bundles under `evidence/<hostname>/<timestamp>/` (and `/var/lib/aihost/evidence/` on target):
- `manifest.json`: run metadata, Git SHA and recap counts.
- `hardware.json`, `pci.json`, `numa.json`, `kernel.json`, `io.json`: discovered topology and tuning provenance.
- `validation.json`: independent validation results.
- `benchmark.json` and telemetry samples: performance, thermal and power data.
- `SHA256SUMS`: cryptographic digests of run artifacts.

Reconciliation, release manifests, assurance records and drill receipts are retained separately under `evidence/releases/`, `assurance/` and controller evidence directories.

### 14. Observability

The observability stack is deployed on `<observability-host>` and scrapes inference hosts and their loopback gateway bridges. It provides:
- Grafana Alloy -> VictoriaMetrics (metrics) and Loki (logs), with Tempo for traces and service graphs.
- vmalert alerting/recording rules rendered from a single source template, Alertmanager routing to the authenticated gateway AIOps webhook, and synthetic canary/dead-man checks.
- Six Grafana dashboards (IT Operations and SecOps): appliance/GPU overview, inference performance, host/GPU health, stack health, SLO executive and security compliance.
- `vllm-top` v1.4.0 terminal console for dynamic fleet and per-worker telemetry.
- Closed-loop AIOps incident triage with bounded remediation actions, deploy-lease awareness, health verification and episodic memory.

See [`docs/observability.md`](docs/observability.md), [`docs/operations/epq11-single-org-notification-boundary.md`](docs/operations/epq11-single-org-notification-boundary.md) and [`docs/operations/gateway-tls-cert-renewal.md`](docs/operations/gateway-tls-cert-renewal.md).

### 15. Adding a Future Host

1. Add the host to `inventory/<your-env>/hosts.yml` and create `inventory/<your-env>/host_vars/<new-host>.yml` from `TEMPLATE.yml`, replacing all `REPLACE_ME` fields.
2. Create or reuse a matching hardware profile under `profiles/hardware/` and select it with `hardware_profile`; keep `os_tuning_profile: baseline` initially.
3. Add the host to `spec/aihost-system.spec.yml` (and regenerate `docs/system-spec.md`) if it becomes part of the authoritative production system.
4. Provision SSH access, Vault AppRole credentials and firewall/TLS policy; run `bootstrap.yml`, `commission.yml` (phased preflight/storage/driver/GPU validation), `validate.yml`, `benchmark.yml`, then `site.yml` and `drift-check.yml`.

### 16. Clustering

The inventory and roles carry fleet/cluster metadata for future multi-node clustering (for example Ray or distributed inference):

```yaml
cluster:
  name: "<cluster-name>"
  enabled: true
features:
  clustering: true
```

Clustering stays disabled until explicitly qualified for your environment. See [`docs/clustering.md`](docs/clustering.md).

### 17. CMDB Integration Boundary

`playbooks/facts-export.yml` and `roles/cmdb_export` export product-neutral Configuration Item JSON conforming to `schemas/cmdb.schema.json` for integration with ServiceNow, Jira Assets, Device42, NetBox or similar systems. See [`docs/cmdb.md`](docs/cmdb.md).

### 18. ITSM Change Boundary

`roles/itsm_hooks` validates change tickets against `schemas/itsm.schema.json`, enforcing risk/approval/maintenance-window/allowlisted-action checks without ever executing free-form ticket text. See [`docs/itsm.md`](docs/itsm.md).

### 19. Rollback

```bash
# Roll back a lifecycle component to its previous_known_good pin
qualified_playbook -i inventory/<your-env>/hosts.yml playbooks/upgrade.yml \
  --limit <host> -e "upgrade_component=llama_cpp upgrade_mode=rollback"
```

Or revert the Git change, redeploy the reviewed controller snapshot and re-converge. For gateway activation failures, the durable activation-recovery timer restores the prior unit/environment and strict health; follow [`docs/GATEWAY-BOUNDED-ADMISSION-RECOVERY.md`](docs/GATEWAY-BOUNDED-ADMISSION-RECOVERY.md) and [`docs/rollback.md`](docs/rollback.md). Sealed evidence is never silently deleted.

### 20. Release Integrity and Assurance

- Release bundles live under `evidence/releases/<release-id>/` and contain a signed manifest, canonical payload, detached Ed25519 signature, CycloneDX SBOM, attestations and `SHA256SUMS`.
- `spec/aihost-system.spec.yml` is the declarative source of truth for hosts, hardware profiles, engines, models, workers/pools, routes, capabilities, access control, security boundaries and unsupported configurations.
- Run the assurance gate locally with `make epq` (verifies the signed bundle and release pin, validates/verifies the assurance case, and runs the targeted contract tests). EPQ records must be `16/16 VERIFIED` and evidence digests current before promotion.

See [`docs/release-integrity.md`](docs/release-integrity.md) and [`docs/assurance/EPQ-1.0-tracker.md`](docs/assurance/EPQ-1.0-tracker.md).

---

## Documentation and Runbooks

- [`docs/README.md`](docs/README.md) — complete documentation index.
- [`docs/system-spec.md`](docs/system-spec.md) — generated human view of the authoritative system specification.
- [`docs/architecture.md`](docs/architecture.md) — end-to-end architecture and software stack.
- [`docs/commissioning.md`](docs/commissioning.md) — hardware commissioning and re-acceptance runbooks.
- [`docs/operations.md`](docs/operations.md) — day-2 operations, reconciliation, patching, upgrades and evidence.
- [`docs/observability.md`](docs/observability.md) — observability architecture, dashboards, alerts and thresholds.
- [`docs/operations/cais.md`](docs/operations/cais.md) — capability-aware inference scheduling operations.
- [`docs/operations/gateway-quality.md`](docs/operations/gateway-quality.md) — gateway hardening and acceptance ledger.
- [`docs/GATEWAY-SINGLE-HOST-QUALIFICATION.md`](docs/GATEWAY-SINGLE-HOST-QUALIFICATION.md) — single-host acceptance gates and live probes.
- [`docs/GATEWAY-BOUNDED-ADMISSION-RECOVERY.md`](docs/GATEWAY-BOUNDED-ADMISSION-RECOVERY.md) — bounded admission and durable gateway activation recovery.
- [`docs/vault.md`](docs/vault.md) — Vault runtime integration, backup and disaster recovery.
- [`docs/security/key-custody-and-rotation.md`](docs/security/key-custody-and-rotation.md) — signing key custody, secret isolation and rotation.
