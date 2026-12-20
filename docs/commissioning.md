# Hardware Commissioning Runbooks

Two commissioned production nodes share the same software stack but are physically distinct. The authoritative machine-readable production truth is `spec/aihost-system.spec.yml` (rendered at `docs/system-spec.md`).

| Host | Role | Platform | GPU | OS | Gateway |
|---|---|---|---|---|---|
| `ai-5820-01` | active production | Dell Precision 5820 Tower, Xeon W-2123, 64 GiB | 2 × Intel Arc Pro B65 32 GiB, PCIe Gen3 x16 | Ubuntu 26.04 LTS (`resolute`), kernel 7.0+ | local `127.0.0.1:8010`, remote `10.0.8.5:8443` |
| `ai-ms-s1-max-01` | active production | MS-S1 MAX, Ryzen AI Max+ 395 / Radeon 8060S, 122 GiB unified memory class / 61 GiB GPU pool | integrated GPU (PCIe not applicable) | Ubuntu 26.04 LTS (`resolute`), kernel 7.0+ | local `127.0.0.1:8010`, remote `10.0.8.6:8443` |
| `ai-p620-01` | uncommissioned future profile | Lenovo ThinkStation P620, Threadripper PRO 3945WX, 48 GiB | 2 × Intel Arc Pro B65 32 GiB, PCIe Gen4 | not deployed | none |

Active serving topology: `ai-5820-01` GPU 0 runs `aihost-llama-gpu0.service` (`b0-live-minicpm5-gpu0`, llama.cpp SYCL, `MiniCPM5-15B-A2.5B-Q8_0`, port `8002`, 65536 total context across 2 slots (32768/slot) / 32768 gateway envelope, concurrency 2); GPU 1 runs `aihost-strata-worker.service` (`b0-live-strata-deep-worker`, Strata, `qwen3.8-flash-next-coder-iq1_m`, port `8001`, 65536 context, concurrency 1). `ai-ms-s1-max-01` runs exclusive `aihost-hrx-loom.service` (`ms-s1-hrx-loom-qwen4`, HRX Loom, `Qwen/Qwen4-35B-A3B`, loopback `127.0.0.1:18080`, 131072 release-bound context / 1048576 advertised, max_concurrency 8). vLLM XPU, Gufo, llama.cpp HIP, and llama.cpp Vulkan are retired rollback records and must remain stopped.

---

## Lenovo ThinkStation P620 (`ai-p620-01`) — Uncommissioned Future Profile

Profile: `profiles/hardware/p620_dual_b65.yml`. When the physical Lenovo ThinkStation P620 workstation arrives, follow this authoritative 18-step commissioning runbook to achieve accepted baseline state:

1. **Capture Factory State**
   - Record factory serial numbers, asset tags, carton seals, and initial hardware inventory before booting.

2. **Verify Model/Serial/PSU**
   - Confirm machine model `30E1S7NJ00`, AMD Threadripper PRO 3945WX CPU, and 1000 W PSU rating.

3. **Verify Memory/Storage**
   - Verify initial 48 GB ECC RAM across channels and 1 TB NVMe storage device.

4. **Update Approved Firmware If Required**
   - Flash vetted Lenovo system BIOS and device firmware if required by security or hardware policy.

5. **Verify BIOS Prerequisites**
   - Ensure Above 4G Decoding is **Enabled**.
   - Ensure Resizable BAR (ReBAR) is **Enabled**.
   - Ensure IOMMU / AMD-Vi is **Enabled**.
   - Ensure PCIe configuration matches Gen4 link negotiation.

6. **Install/Configure First B65**
   - Seat the primary ASRock Intel Arc Pro B65 32 GB card in PCIe Slot 1 (x16 physical and electrical).

7. **Validate First GPU**
   - Run `ansible-playbook playbooks/validate.yml --limit ai-p620-01` to verify device enumeration, Gen4 link, 32 GB VRAM, and Level Zero visibility.

8. **Install/Configure Second B65**
   - Seat the secondary ASRock Intel Arc Pro B65 32 GB card in PCIe Slot 3 (x16 physical).

9. **Validate Both GPUs**
   - Execute discovery to verify both B65 GPUs enumerate with aggregate 64 GB VRAM and verified PCIe slot topology:
     ```bash
     ansible-playbook playbooks/validate.yml --limit ai-p620-01
     ```

10. **Deploy XPU Stack**
    - Apply the pinned Intel OMIX driver/runtime stack for the host's supported Ubuntu release:
      ```bash
      ansible-playbook playbooks/site.yml --limit ai-p620-01 --tags gpu,runtime
      ```

11. **Deploy Inference Runtime**
    - Deploy the active supported inference roles (llama.cpp SYCL, Strata, and HRX Loom where applicable); retired vLLM/Gufo/HIP/Vulkan engines remain disabled:
      ```bash
      ansible-playbook playbooks/site.yml --limit ai-p620-01 --tags inference
      ```

12. **Run Single-GPU Test**
    - Run single-GPU inference benchmark profile:
      ```bash
      ansible-playbook playbooks/benchmark.yml --limit ai-p620-01 -e "benchmark_profile=small"
      ```

13. **Run Dual-GPU Test**
    - Run dual-GPU workload benchmark profile (per-device 32 GB sizing):
      ```bash
      ansible-playbook playbooks/benchmark.yml --limit ai-p620-01 -e "benchmark_profile=large_70b"
      ```

14. **Run Sustained Load Test**
    - Execute the sustained load and thermal stability benchmark:
      ```bash
      ansible-playbook playbooks/benchmark.yml --limit ai-p620-01 -e "benchmark_profile=sustained_load"
      ```

15. **Reboot**
    - Perform controlled system reboot to verify automatic service initialization:
      ```bash
      sudo reboot
      ```

16. **Rerun Convergence**
    - Execute authoritative site convergence:
      ```bash
      ansible-playbook playbooks/site.yml --limit ai-p620-01
      ```

17. **Verify Idempotency**
    - Re-run site convergence and drift check to ensure `changed=0`:
      ```bash
      ansible-playbook playbooks/drift-check.yml --limit ai-p620-01 --check
      ```

18. **Capture Accepted Baseline**
    - Archive the generated evidence directory under `evidence/ai-p620-01/<timestamp>/` as the authoritative commissioning baseline evidence. Update `spec/aihost-system.spec.yml` and add the release binding before production use.

---

## Dell Precision 5820 Tower (`ai-5820-01`) — Dual Arc Pro B65 (Active Production)

Profile: `profiles/hardware/d5820_dual_b65.yml`. This host is commissioned and active in production; the 19-step sequence is the re-acceptance/recommissioning runbook after hardware or baseline changes.

1. **Capture Factory State**
   - Record serial numbers, asset tag, shipping seals, and initial inventory before booting.

2. **Verify Model/CPU/PSU**
   - Confirm Dell Precision 5820 Tower, Intel Xeon W-2123, and a 950 W internal PSU rating (verify physical sticker).

3. **Verify Memory/Storage**
   - Verify 64 GB ECC DDR4 (4 × 16 GiB installed, 61.22 GiB usable; 8 DIMM slots — record which positions are populated); confirm both NVMe M.2 devices present. Capture and record both NVMe UUIDs (`lsblk -f`, `blkid`); they are required before enabling `storage_mounts` in `inventory/production/host_vars/ai-5820-01.yml`.

4. **Update Approved Firmware If Required**
   - Flash vetted Dell system BIOS and device firmware per security/hardware policy.

5. **Verify BIOS Prerequisites**
   - Enable **Above 4G Decoding** and **Resizable BAR (ReBAR)**. These states are reported from Linux sysfs when visible; until then the profile records `undiscoverable_status: not_tested`. Enable **Intel VT-d/IOMMU**.

6. **Verify GPU Power Harness**
   - The Dell 10-pin motherboard power header → dual 8-pin PCIe GPU harness is mandatory for two B65 cards. Each B65 draws via a single 12V-2×6 connector (2×8-pin adapter included); verify the harness/PSU delivers sustained dual-GPU load before ever powering both cards (PSU budget gates: `benchmarking_psu_capacity_watts: 950`, `benchmarking_gpu_tdp_watts: 200`).

7. **Remove Interim GPU**
   - If the machine carries an interim NVIDIA P4000 (or any non-approved GPU), remove it before acceptance. An unexpected device surfaces as a **warning** (`unexpected_gpu_devices`) — never blocking an approved dual-B65 result — but it must be gone for the accepted baseline.

8. **Install/Configure First B65**
   - Seat the primary ASRock Intel Arc Pro B65 Creator 32 GB card in a physical x16 slot (expect Gen3 x16 negotiation; `expected_negotiated_generation: 3`, `allow_slot_limited_width: true`).

9. **Validate First GPU**
   - Run `ansible-playbook playbooks/validate.yml --limit ai-5820-01` to verify device enumeration, Gen3 x16 link, 32 GB VRAM, and Level Zero visibility.

10. **Install/Configure Second B65**
    - Seat the secondary B65 in the second physical x16 slot.

11. **Validate Both GPUs**
    - Re-run discovery; expect both B65 GPUs, 64 GB **aggregate** VRAM (per-device 32 GB), and verified PCIe slot topology:
      ```bash
      ansible-playbook playbooks/validate.yml --limit ai-5820-01
      ```

12. **Deploy XPU Stack**
    - Apply the pinned Ubuntu 26.04 OMIX 0.3.0 stack (exact `intel-omix=0.3.0-9~26.04`, repository key fingerprint `E0258B57D9C442D5DB1855C271740E4DE392BFE3`) and record the sealed hardware acceptance:
      ```bash
      ansible-playbook playbooks/site.yml --limit ai-5820-01 --tags gpu,runtime
      ```
    - **Gate notice**: B65 support was verified in place before acceptance; the historical pre-commission status was `NOT_TESTED` / `pre_verification_fail_closed` (see `docs/intel-gpu.md`). The role still fails closed on any host whose kernel, PCI BDF correlation, or repository preflight does not pass.

13. **Deploy Inference Runtime**
    - Deploy the active inference roles: llama.cpp SYCL on GPU 0 (`aihost-llama-gpu0.service`), Strata on GPU 1 (`aihost-strata-worker.service`), and the orchestrator gateway. Retired vLLM/HIP/Gufo/Vulkan engines stay stopped:
      ```bash
      ansible-playbook playbooks/site.yml --limit ai-5820-01 --tags inference
      ```

14. **Run Single-GPU Test**
    - ```bash
      ansible-playbook playbooks/benchmark.yml --limit ai-5820-01 -e "benchmark_profile=small"
      ```

15. **Run Dual-GPU Test**
    - Two independent GPU-isolated pools; recall per-device 32 GB sizing semantics:
      ```bash
      ansible-playbook playbooks/benchmark.yml --limit ai-5820-01 -e "benchmark_profile=large_70b"
      ```

16. **Run Sustained Load / Thermal Test**
    - The thermal gate reads **both** GPU devices (per-device peak temp; hwmon sampling covers each card):
      ```bash
      ansible-playbook playbooks/benchmark.yml --limit ai-5820-01 -e "benchmark_profile=sustained_load"
      ```

17. **Reboot**
    - `sudo reboot`; verify automatic service initialization.

18. **Rerun Convergence + Idempotency**
    - ```bash
      ansible-playbook playbooks/site.yml --limit ai-5820-01
      ansible-playbook playbooks/drift-check.yml --limit ai-5820-01 --check
      ```
    - Re-run must be byte-stable (`changed=0`).

19. **Capture Accepted Baseline**
    - Archive `evidence/ai-5820-01/<timestamp>/` as the authoritative commissioning baseline evidence. Bind the accepted baseline in `spec/aihost-system.spec.yml` and the signed release manifest.

**Aggregate VRAM caveat**: 64 GB is a multi-device memory pool (2 × 32 GB device-local memory spaces), not a single transparent 64 GB device. The active production design runs independent workers per GPU (llama.cpp SYCL on GPU 0, Strata on GPU 1), so sizing respects per-device 32 GB limits.

---

## Minisforum MS-S1 Max (`ai-ms-s1-max-01`) — Active Production Peer

Profile: `profiles/hardware/ms_s1_max_strix_halo.yml`. The host is in `inventory/production` (`production`, `inference`, `gpu`, `monitoring`, `cluster`) with `inventory/production/host_vars/ai-ms-s1-max-01.yml`; it is no longer an inventory/lab-only host. Ubuntu 26.04 LTS (`resolute`), kernel 7.0+, AMD Ryzen AI Max+ 395 with integrated Radeon 8060S, 122 GiB profile memory class / 61 GiB GPU pool, storage LVM mounted at `/var/lib/local-ai`, node_exporter on `10.0.8.6:9100`, gateway remote TLS `10.0.8.6:8443`.

### MS-S1 Max Phase 2 — historical lab engine selection

This historical lab phase (now superseded) selected a llama.cpp HIP lab worker (`--tags llama_cpp_hip`, image `ghcr.io/ggml-org/llama.cpp@sha256:9c44da4d…9f4184`) and kept it off by default (`llama_cpp_hip_enabled: false`). That engine and the Gufo/Vulkan trials are retired rollback records; they are not active production routes. Harden, monitoring and reconciliation still use the production inventory and controller snapshot (`aihost-reconcile-ai-ms-s1-max-01.timer`).

### MS-S1 Max Phase 3 — current production topology (HRX Loom)

- **Active worker:** `ms-s1-hrx-loom-qwen4` (`aihost-hrx-loom.service`), engine `hrx-loom`, model `Qwen/Qwen4-35B-A3B`, loopback `http://127.0.0.1:18080`, advertised context 1048576, release-bound served context envelope **131072**, max concurrency **8** (measured 2D surface peak), reasoning budget 4096.
- **Gateway:** ASGI + TLS on `10.0.8.6:8443` (SANs `IP:10.0.8.6`, `DNS:ai-ms-s1-max-01`), local management `127.0.0.1:8010`. Pools: `loom` only, default and `engineering/qwen4-loom`. No Intel model is served on MS-S1.
- **TLS/CA:** `evidence/ai-ms-s1-max-01/gateway-ca.crt`; client tokens are root-only files in `/etc/local-ai/orchestrator/clients/`.
- **5820 peer:** the `ai-5820-01` gateway exposes `ms-s1-hrx-loom-qwen4-peer` (`https://10.0.8.6:8443`) in pool `loom`; `engineering/lead`, `engineering/long`, and `engineering/lead-reasoning` map to this Loom pool, while `engineering/minicpm5`/`engineering/fast` map to GPU 0 and `engineering/deep`/`engineering/reason` to GPU 1.
- **Retired engines:** Gufo (`ms-s1-hip-qwen38-27b`), llama.cpp HIP, and llama.cpp Vulkan (`ms-s1-vulkan-qwen36-mtp`) are stopped/retired rollback records; `engineering/interactive-rocm` and `engineering/interactive-moe` are not active production routes.
- **Deploy/verify commands:**
  ```bash
  ansible-playbook -i inventory/production playbooks/inference.yml --limit ai-ms-s1-max-01 --tags orchestrator
  ansible-playbook -i inventory/production playbooks/validate.yml --limit ai-ms-s1-max-01
  ```
  Strict health/gateway checks must report the content-addressed release from `inventory/production/host_vars/ai-ms-s1-max-01.yml` and a healthy `ms-s1-hrx-loom-qwen4` worker at 131072 context / 8 max concurrency.

---

## Phase-Gated Host Commissioning (`playbooks/commission.yml`)

The primary entrypoint for complete host commissioning is `playbooks/commission.yml`. It targets `ai_hosts`, enforces `any_errors_fatal: true`, and progresses through ordered phases with structured evidence checkpoints persisted under `/var/lib/local-ai/evidence/checkpoints/`. On the active production hosts the normal path is controller-snapshot reconciliation; commissioning phases are for initial build or major re-acceptance.

Because the playbook targets `ai_hosts`, the `--limit` flag is mandatory in production:
```bash
--limit ai-5820-01
```

### Commissioning Principles

1. **Evidence-Based Acceptance**:
   Ubuntu Server acceptance is evidence-based and linear LVM is not redundant. Official Intel OMIX documentation qualifies Ubuntu Desktop 24.04.4/26.04 while Ubuntu Server 26.04 operates under qualification caveats; acceptance requires recorded, schema-valid evidence at every stage rather than assumption.
2. **Storage Architecture**:
   The linear LVM configuration concatenates physical partitions (`/dev/nvme0n1p3` and `/dev/nvme1n1p1`) into a single 550 GiB continuous filesystem mounted by UUID at `/var/lib/local-ai`. Linear LVM is not redundant: it maximizes space for model weights and caches without RAID overhead, while disaster recovery is handled via configuration management and model re-download.
3. **Controlled Operator Checkpoints**:
   Reboots are never performed automatically within `playbooks/commission.yml`. If the OMIX driver installation flags a pending reboot (`/var/run/reboot-required`), the `omix` phase records `reboot_required: true` and halts. The operator executes `playbooks/reboot-verify.yml` before proceeding.

### Ordered Phase Commands

Execute the commissioning runbook through the following sequence:

#### 1. Dry Preflight
Assert platform compatibility, kernel version, NVMe PV topology, and target GPU BDFs without mutating host state:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags preflight --diff
```

#### 2. Bootstrap Phase
Install minimal Python prerequisites, configure initial access, and verify raw platform identity:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags bootstrap
```

#### 3. Baseline Idempotency Phase
Apply base OS hardening, time sync, users, SSH configuration, and verify convergence:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags baseline_idempotency
```

#### 4. Storage Management Phase
Verify NVMe physical volume prerequisites, allocate the 550 GiB logical volume on `ubuntu-vg`, format with XFS, and mount by UUID:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags storage
```

#### 5. Pinned OMIX Stack Phase
Install the pinned Intel OMIX repository keyring, deb822 sources, and exact user-space packages:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags omix
```

#### Operator Checkpoint: Reboot Verification (if required)
If OMIX installation requires a kernel driver reload or system reboot:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/reboot-verify.yml --limit ai-5820-01
```

#### 6. GPU Validation Phase
Run hardware inventory collection and strict classification. Requires bijective correlation across both BDFs, both DRM cards, both render nodes, and distinct Level Zero UUIDs:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags gpu_validation
```

#### 7. Driver/Compute Validation Phase
Run isolated per-device validation probes before accepting the compute stack (PyTorch XPU role remains legacy scaffolding; it is not an active production serving engine):
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags pytorch_xpu
```

#### 8. Inference Runtime Qualification Phase
Validate and enable the active inference roles (llama.cpp SYCL on GPU 0, Strata on GPU 1; HRX Loom on MS-S1), keeping retired vLLM/HIP/Gufo/Vulkan engines disabled:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags inference
```

#### Complete Rerun Command
Once all checkpoints pass, full idempotent convergence may be executed end-to-end:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01
```
