# Local AI Workstation Configuration-as-Code

Production-quality Configuration-as-Code (CaC) repository using Ansible for managing a local AI workstation fleet, targeting the commissioned **Dell Precision 5820 Tower** (`ai-5820-01`, dual Intel Arc Pro B65 32 GB GPUs) and **MS-S1 MAX** (`ai-ms-s1-max-01`, AMD Ryzen AI Max+ 395 / Radeon 8060S) running **Ubuntu 26.04 LTS (Resolute Raccoon)**. The Lenovo ThinkStation P620 (`ai-p620-01`) remains an uncommissioned future profile.

Authoritative machine-readable specification: [`spec/aihost-system.spec.yml`](spec/aihost-system.spec.yml); generated human view: [`docs/system-spec.md`](docs/system-spec.md).

---

## 1. Prerequisites

- Operator machine with Python 3.12+ and `venv`
- Target host network connectivity via SSH
- HashiCorp Vault server accessible via HTTPS
- Valid Vault AppRole credentials (or machine secret provisioned out-of-band)
- Base Python packages and Ansible collections installed:
  ```bash
  python3 -m venv .venv
  .venv/bin/pip install --require-hashes -r requirements.txt
  .venv/bin/ansible-galaxy collection install -r requirements.yml
  ```

---

## 2. Supported Host Profile

The v1.0.0 release qualifies the **Dell Precision 5820 Tower** (`ai-5820-01`) as the primary commissioned dual-B65 inference appliance. The Lenovo ThinkStation P620 (`ai-p620-01`) profile is retained as an uncommissioned future node under `uncommissioned_hosts`.

**Dell Precision 5820 Tower** (`ai-5820-01` — Active Production Appliance):
- **Model**: Dell Precision 5820 Tower
- **CPU**: Intel Xeon W-2123 (4C / 8T)
- **RAM**: 64 GB ECC DDR4 (4 × 16 GiB installed, 61.22 GiB usable; 8 DIMM slots; Xeon W RDIMMs support up to 256 GB)
- **Storage**: 2 × NVMe M.2 (OS on #1, models/cache on #2 mounted via linear LVM at `/var/lib/local-ai`)
- **PSU**: 950 W internal (Dell 10-pin → dual 8-pin GPU harness)
- **Network**: 1 GbE onboard (`10.0.8.5`)
- **GPUs**: 2 × ASRock Intel Arc Pro B65 Creator (32 GB VRAM each, Xe2 Battlemage architecture, Level Zero backend), PCIe Gen3 x16 link negotiation on Intel C422 platform
- **Hardware Profile**: `profiles/hardware/d5820_dual_b65.yml`
- **OS**: Ubuntu 26.04 LTS (`resolute`), kernel 7.0+
- **Serving Architecture**: two GPU-isolated production workers coordinated by `orchestrator_gateway` (local `127.0.0.1:8010`, remote TLS `10.0.8.5:8443`):
  - **MiniCPM5 Pool (GPU 0)**: `llama.cpp` SYCL container worker `b0-live-minicpm5-gpu0` serving `MiniCPM5-15B-A2.5B-Q8_0` on port `8002` (131072 total `--ctx-size` across 2 slots, 65536 per-slot/gateway envelope, concurrency 2, reasoning budget 4096).
  - **Deep Pool (GPU 1)**: Strata worker `b0-live-strata-deep-worker` serving `qwen3.8-flash-next-coder-iq1_m` on port `8001` (65536 context, concurrency 1, reasoning budget 4096).
  - **Loom Peer Pool**: remote MS-S1 HRX Loom worker `ms-s1-hrx-loom-qwen4-peer` (`Qwen/Qwen4-35B-A3B`, `https://10.0.8.6:8443`, advertised context 1048576, concurrency 64).
  - **Gateway**: Authenticated reverse proxy on port 8443 providing bearer token authentication, RBAC/scoped worker pinning, guardrails, circuit breaking, request queueing, caching, and W3C distributed tracing.
  - **Engine Selection**: `llama.cpp` SYCL and Strata are active on GPU 0/1 respectively; `vLLM` XPU, Gufo, `llama.cpp` HIP, and `llama.cpp` Vulkan are retired rollback-only entries.

**MS-S1 MAX** (`ai-ms-s1-max-01` — Active Production Appliance):
- **Hardware Profile**: `profiles/hardware/ms_s1_max_strix_halo.yml`
- **CPU / GPU**: AMD Ryzen AI Max+ 395 with integrated Radeon 8060S (Strix Halo unified memory, 122 GiB profile memory class / 61 GiB GPU pool; NPU required)
- **OS**: Ubuntu 26.04 LTS (`resolute`), kernel 7.0+
- **Serving Architecture**: exclusive **HRX Loom** worker `ms-s1-hrx-loom-qwen4` serving `Qwen/Qwen4-35B-A3B` on the integrated GPU through local gateway `127.0.0.1:8010` / remote TLS `10.0.8.6:8443` (advertised context 1048576, concurrency 64, reasoning budget 4096). Prior Gufo and `llama.cpp` Vulkan workers are stopped/retired rollback records.

**Lenovo ThinkStation P620** (`ai-p620-01` — Uncommissioned Future Profile):
- **Model**: Lenovo ThinkStation P620 `30E1S7NJ00`
- **CPU**: AMD Ryzen Threadripper PRO 3945WX (12C / 24T)
- **RAM**: 48 GB ECC DDR4-3200
- **Storage**: 1 TB NVMe SSD
- **PSU**: 1000 W internal power supply
- **Network**: 10 GbE onboard NIC
- **GPUs**: 2 × ASRock Intel Arc Pro B65 (32 GB VRAM each, 64 GB aggregate VRAM, PCIe Gen4 link negotiation on P620 WRX80 platform)
- **Hardware Profile**: `profiles/hardware/p620_dual_b65.yml`
- **Inventory Group**: `uncommissioned_hosts` (pending physical hardware delivery and commissioning)

> **Aggregate VRAM caveat**: 64 GB is a *multi-device memory pool* (two independent 32 GB device-local memory spaces), not a single transparent 64 GB device. In our dual-worker architecture, each GPU runs an independent model worker with dedicated VRAM, maximizing concurrent throughput without cross-device synchronization overhead. Default model sizing respects per-device 32 GB limits.

---

## 3. Initial Ubuntu Install Assumptions

- Supported Base OS releases:
  - **Ubuntu 26.04 LTS (Resolute Raccoon)**: Current production release for both commissioned hosts (`ai-5820-01`, `ai-ms-s1-max-01`), kernel >= 7.0.
  - **Ubuntu 24.04 LTS (Noble Numbat)**: Retained legacy baseline/harness release, kernel >= 6.17 HWE.
- Standard partition layout with ext4/XFS on root NVMe; dedicated linear LVM volume on secondary storage.
- Initial administrative user with `sudo` permissions
- Basic network connectivity and SSH server active
- BIOS settings configured:
  - Above 4G Decoding: **Enabled**
  - Resizable BAR (ReBAR): **Enabled**
  - IOMMU (AMD-Vi / Intel VT-d): **Enabled**

> **OMIX Server qualification caveat and package boundary**: Official upstream Intel OMIX 0.3.0 documentation explicitly qualifies Ubuntu Desktop 24.04.4. Ubuntu Server deployments (both 24.04 and 26.04) operate under qualification caveats; acceptance requires recorded, schema-valid evidence at every stage rather than assumptions. The package boundary is strictly isolated by release: Ubuntu 24.04 remains fail-closed before mutation (`ppa:kobuk-team/intel-graphics` forbidden), while Ubuntu 26.04 installs exact pinned packages (`intel-omix=0.3.0-9~26.04`, `intel-omix-dev=0.3.0-9~26.04`) from Intel's official repository suite `resolute/intel-omix/0.3.0` verified with signing key `E0258B57D9C442D5DB1855C271740E4DE392BFE3`.

---

## 4. How to Configure Inventory

Inventory files reside under `inventory/production/` and `inventory/lab/`:
- `inventory/production/hosts.yml`: Node list and cluster group hierarchy.
- `inventory/production/group_vars/`:
  - `all.yml`: Environment-wide baseline policies and directories.
  - `inference.yml`: Inference model selection and secret paths.
  - `gpu.yml`: GPU driver and runtime configuration.
  - `cluster.yml`: Fleet clustering metadata.
  - `monitoring.yml`: Telemetry and logging configuration.
- `inventory/production/host_vars/ai-5820-01.yml` and `ai-ms-s1-max-01.yml`: Host-specific overrides and release bindings.
- `grafana` (10.0.8.2) is the observability host and `vault-vm` (10.0.8.254) is the supporting Vault host in the production inventory.

---

## 5. How to Authenticate to HashiCorp Vault

HashiCorp Vault is the system of record for secrets: no credential is committed to this repository (a test and a CI secret scan enforce it), Ansible Vault is not used, and secrets are read from Vault at convergence. See the secret-at-rest note below for the runtime copies that exist between reconciliations.

**Credential placement depends on the execution model:**

- **Initial operator workflow (remote controller):** `roles/vault_integration` reads AppRole credentials on the *Ansible controller* from protected local paths (see `docs/vault.md`); lookups are delegated to localhost and never logged.
- **Scheduled self-runs (post-commissioning):** the deployed snapshot executes on the host itself, and credentials are provisioned at `/etc/vault/role-id` and `/etc/vault/secret-id` (`0600`, root-owned), ideally delivered via systemd `LoadCredential=`.

1. Provision AppRole credentials to whichever location matches your execution model.
2. During playbook execution, `roles/vault_integration` authenticates via AppRole to obtain a short-lived token.
3. Vault path structure:
   - `secret/local-ai/shared/`: Shared fleet secrets
   - `secret/local-ai/hosts/<hostname>/`: Host-specific secrets
   - `secret/local-ai/services/`: Service API keys and certificates
   - `secret/local-ai/observability/`: Grafana admin password, secret key and image renderer token (see `docs/observability.md`)

**Secret-at-rest note:** service API keys retrieved at convergence are rendered into root-readable runtime env files (`0600`). This means Vault is not the only live copy between reconciliations; revocation takes effect at next convergence or service restart. Moving key delivery fully to systemd credentials refreshed at unit start is the planned refinement.

See `docs/vault.md` for full credential lifecycle instructions.

---

## 6. How to Bootstrap the Host

To perform initial bootstrapping from a clean supported Ubuntu install (26.04 LTS production; 24.04 LTS remains a legacy baseline/harness target):
```bash
ansible-playbook playbooks/bootstrap.yml --limit ai-5820-01 --ask-become-pass --tags bootstrap,vault
```
This installs core Python packages, operator SSH public keys, sudo rules, and sets up Vault preflight checks.

---

## 7. How to Run Full Convergence

Execute the authoritative site playbook to converge the host to the complete desired state:
```bash
ansible-playbook playbooks/site.yml --limit ai-5820-01
```

---

## 8. How Scheduled Reconciliation Works

- Reconciliation runs from the controller (`mike-dev`) as user systemd units: `aihost-reconcile.timer`/`.service` for `ai-5820-01` and `aihost-reconcile-ai-ms-s1-max-01.timer`/`.service` half an hour later for `ai-ms-s1-max-01`.
- Scheduled runs invoke `scripts/run-ansible-snapshot` against a pinned controller snapshot; they never pull `main`.
- Execution uses `flock` to guarantee single-instance execution per host and a separate lock directory for each target.
- On-host lifecycle timers are disabled on both inference hosts because the controller holds the private CA key and Vault AppRole credentials.
- Logs and evidence are preserved under `~/.local/share/aihost/reconcile/evidence/` and `/var/log/local-ai/reconciliation/`; see `docs/operations.md`.

---

## 9. How Patching Works

- Routine patches are separated from high-risk GPU/runtime components.
- Run patch assessment (dry run):
  ```bash
  ansible-playbook playbooks/patch.yml --limit ai-5820-01
  ```
- Apply routine patches and reboot if required:
  ```bash
  ansible-playbook playbooks/patch.yml --limit ai-5820-01 -e "patch_apply=true"
  ```
- See `docs/patching.md` for complete patching policy details.

---

## 10. How Upgrades Work

- High-risk components (the llama.cpp SYCL runtime, Strata, HRX Loom, Level Zero, Intel/ROCm drivers, and kernel/firmware) use explicit Git version pins. vLLM XPU, Gufo, llama.cpp HIP, llama.cpp Vulkan, and PyTorch XPU are retired on this platform and must remain stopped.
- Tracked lifecycle versions: `current`, `candidate`, and `previous_known_good`.
- Execute candidate upgrade:
  ```bash
  ansible-playbook playbooks/upgrade.yml --limit ai-5820-01 -e "upgrade_component=llama_cpp upgrade_version=<committed-candidate-version>"
  ```
- See `docs/upgrades.md`.

---

## 11. How Validation Works

Independent validation probes execute read-only checks across hardware, drivers, runtimes, and services:
```bash
ansible-playbook playbooks/validate.yml --limit ai-5820-01
```
Results are aggregated into `validation.json` validating against `schemas/validation.schema.json`.

---

## 12. How Benchmarks Work

Run reproducible performance benchmarks across 5 predefined profiles:
```bash
ansible-playbook playbooks/benchmark.yml --limit ai-5820-01 -e "benchmark_profile=small"
ansible-playbook playbooks/benchmark.yml --limit ai-5820-01 -e "benchmark_profile=large_70b"
```
Profiles include: `small`, `medium_32b`, `large_70b`, `low_precision_moe`, and `sustained_load`.

---

## 13. How to Interpret Evidence

Every major lifecycle run writes an evidence bundle under `evidence/<hostname>/<timestamp>/` (or `/var/lib/aihost/evidence/` on target):
- `manifest.json`: Run metadata, Git SHA, and recap counts
- `hardware.json` & `pci.json`: Discovered topology and link status
- `validation.json`: Independent validation results
- `benchmark.json`: Performance and telemetry data
- `SHA256SUMS`: Cryptographic checksums of all run artifacts

---

## 14. How to Add Further Hosts

The current active two-node fleet is `ai-5820-01` and `ai-ms-s1-max-01`; `ai-p620-01` remains an uncommissioned future profile. Repeat this workflow for any future host and update `spec/aihost-system.spec.yml`:
1. Add node definition in `inventory/production/hosts.yml`.
2. Copy `inventory/production/host_vars/TEMPLATE.yml` to `inventory/production/host_vars/<hostname>.yml` and replace every `REPLACE_ME` value. Every field is annotated inline; keep `os_tuning_profile: baseline` until benchmark evidence justifies a change.
3. If the new platform is not already covered, copy `profiles/hardware/template.yml` to `profiles/hardware/<profile>.yml` and complete it from `dmidecode`, `lspci`, and sysfs evidence (the shipped profiles are worked examples). Reference it via `hardware_profile` in the host vars.
4. For OS tuning changes, copy `profiles/tuning/_template/template.yml` to `profiles/tuning/<profile>.yml`; it must validate against `schemas/os-tuning.schema.json` (see `docs/tuning.md` and `policies/tuning.yml`).
5. Provision SSH keys and Vault AppRole credentials.
6. Execute bootstrap and site convergence.

---

## 15. How Clustering is Enabled

- Future multi-node clustering (Ray / distributed inference; vLLM is retired on this platform) is configured via inventory variables:
  ```yaml
  features:
    clustering: true
  cluster:
    name: "ai-cluster-01"
    enabled: true
  ```
- See `docs/clustering.md`.

---

## 16. Future CMDB Integration Boundary

- `playbooks/facts-export.yml` and `roles/cmdb_export` emit standardized Configuration Item JSON conforming to `schemas/cmdb.schema.json`.
- Neutral export adapter supports integration with ServiceNow, Jira Assets, Device42, or NetBox.
- See `docs/cmdb.md`.

---

## 17. Future ITSM Integration Boundary

- `roles/itsm_hooks` validates change tickets conforming to `schemas/itsm.schema.json`.
- Strict type-safe authorization checks ensure execution only within approved maintenance windows for permitted actions.
- No free-form ticket text is executed.
- See `docs/itsm.md`.

---

## 18. Rollback Procedure

To roll back a component following a failed upgrade or regression:
```bash
ansible-playbook playbooks/upgrade.yml --limit ai-5820-01 -e "upgrade_component=llama_cpp upgrade_mode=rollback"
```
Or revert the Git commit and re-converge:
```bash
git revert <commit-sha>
ansible-playbook playbooks/site.yml --limit ai-5820-01
```
See `docs/rollback.md` for full rollback runbook.

---

## 19. OS Tuning Framework

OS tuning is evidence-driven and versioned. The authoritative profile is
`os_tuning_profile: baseline`, which manages nothing until benchmark evidence
justifies a change:

- Profiles live in `profiles/tuning/` and validate against
  `schemas/os-tuning.schema.json`.
- Workflow: baseline -> benchmark -> one controlled candidate -> benchmark ->
  compare -> retain or reject (`docs/tuning.md`).
- Promotion criteria and thresholds: `policies/tuning.yml`.
- NUMA, PCIe, IRQ, CPU-power, memory, hugepages, I/O, and kernel telemetry are
  collected into every evidence run (`numa.json`, `cpu-power.json`,
  `interrupts.json`, `memory-policy.json`, `hugepages.json`, `io.json`,
  `kernel.json`, `tuning-profile.json`).
- Custom kernels remain disabled scaffolding (`kernel/`, `docs/custom-kernel.md`);
  supported Ubuntu kernels are always tried first.

---

## 20. Observability Stack

A continuous telemetry ingestion layer ships as the `observability` role
(Grafana Alloy -> VictoriaMetrics + vmalert recording rules -> Grafana, and
logs to Loki), hash-pinned to exact upstream artifact SHA-256s and installed
only via `get_url` with `checksum` verification. It is **fail-closed**:
`observability_install_enabled` defaults to `false` and
`observability_stack_status` to `pre_verification_fail_closed`. Nothing
downloads or starts until the commissioning checklist in
`docs/observability.md` passes on physical hardware, when the Grafana admin
password is read from Vault
(`secret/local-ai/observability/grafana-admin`) into a mode-0600 file. Enable
per host with `features.observability: true`.

A complete index of the design, runbook, and reference documents (hardware
commissioning, GPU/XPU, NUMA/PCIe, tuning, security, model catalog, Vault,
observability, and more) lives in [`docs/README.md`](docs/README.md).
