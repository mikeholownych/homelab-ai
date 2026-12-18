# Hardware Commissioning Runbooks

Two production nodes share the same software stack but are physically distinct.
The sections below are the authoritative acceptance sequences for each host.

## Lenovo ThinkStation P620 (`ai-p620-01`) — Dual Arc Pro B65

## Acceptance Sequence

When the physical Lenovo ThinkStation P620 workstation arrives, follow this authoritative 18-step commissioning runbook to achieve accepted baseline state:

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
    - Apply Intel GPU compute driver and PyTorch XPU environment:
      ```bash
      ansible-playbook playbooks/site.yml --limit ai-p620-01 --tags gpu,runtime
      ```

11. **Deploy Inference Runtime**
    - Deploy vLLM XPU and llama.cpp SYCL services:
      ```bash
      ansible-playbook playbooks/site.yml --limit ai-p620-01 --tags inference
      ```

12. **Run Single-GPU Test**
    - Run single-GPU inference benchmark profile:
      ```bash
      ansible-playbook playbooks/benchmark.yml --limit ai-p620-01 -e "benchmark_profile=small"
      ```

13. **Run Dual-GPU Test**
    - Run dual-GPU tensor-parallel inference benchmark profile:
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
    - Archive the generated evidence directory under `evidence/ai-p620-01/<timestamp>/` as the authoritative commissioning baseline evidence.

---

## Dell Precision 5820 Tower (`ai-5820-01`) — Dual Arc Pro B65

Profile: `profiles/hardware/d5820_dual_b65.yml`. When the physical Precision 5820 arrives, follow this 19-step runbook:

1. **Capture Factory State**
   - Record serial numbers, asset tag, shipping seals, and initial inventory before booting.

2. **Verify Model/CPU/PSU**
   - Confirm Dell Precision 5820 Tower, Intel Xeon W-2123, and a 950 W internal PSU rating (verify physical sticker).

3. **Verify Memory/Storage**
   - Verify 64 GB ECC DDR4 (4 × 16 GiB installed, 61.22 GiB usable; 8 DIMM slots — record which positions are populated); confirm both NVMe M.2 devices present. **Capture and record both NVMe UUIDs** (`lsblk -f`, `blkid`); they are required before enabling `storage_mounts` in `inventory/production/host_vars/ai-5820-01.yml` (kept commented until then).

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
    - Apply Intel GPU compute driver and PyTorch XPU environment:
      ```bash
      ansible-playbook playbooks/site.yml --limit ai-5820-01 --tags gpu,runtime
      ```
    - **Gate notice**: the Intel Arc Pro B65 stack is researched and documented (state `pre_verification_fail_closed`; see `docs/intel-gpu.md`). Installation is blocked until the in-place verifiable checklist passes: Ubuntu 24.04.4+ `base-files`, kernel >= 6.17 HWE (`linux-generic-hwe-24.04`), both `8086:e222` devices correlated by PCI BDF, and a non-simulated BDF-correlated classification PASS. The role fails closed *before mutation*; this runbook cannot bypass it. Commissioning can proceed through the storage/baseline portions, but `gpu,runtime` completion requires the checklist to pass in place.

13. **Deploy Inference Runtime**
    - Deploy vLLM XPU and llama.cpp SYCL services:
      ```bash
      ansible-playbook playbooks/site.yml --limit ai-5820-01 --tags inference
      ```

14. **Run Single-GPU Test**
    - ```bash
      ansible-playbook playbooks/benchmark.yml --limit ai-5820-01 -e "benchmark_profile=small"
      ```

15. **Run Dual-GPU Test**
    - TP=2 profile; recall per-device 32 GB / aggregate-pool semantics when sizing:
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
    - Archive `evidence/ai-5820-01/<timestamp>/` as the authoritative commissioning baseline evidence.

**Aggregate VRAM caveat**: 64 GB is a multi-device memory pool (2 × 32 GB device-local memory spaces), not a single transparent 64 GB device. TP=2 spans a model across both GPUs; whether a single request can address memory on both devices depends on the runtime's model-parallel implementation, so sizing defaults to per-device 32 GB.

---

## Minisforum MS-S1 Max (`ai-ms-s1-max-01`) — ROCm lab Phase 1

**Inventory:** `inventory/lab` only (`ansible_host: 10.0.8.6`). This host is **not** in the production pool. **Engines deferred** — Phase 1 accepts the OS, storage, pinned ROCm 7.2.0, and Strix Halo + NPU hardware gates only; inference runtimes stay disabled.

**Design / plan:** `docs/superpowers/specs/2026-11-21-ms-s1-max-rocm-commissioning-design.md`, `docs/superpowers/plans/2026-11-21-ms-s1-max-rocm-commissioning.md`.

### Scope

Run **only** these commission tags in order. Do **not** run `--tags pytorch_xpu` or `--tags inference` in Phase 1 (those phases are for the Intel OMIX / XPU path and production inference qualification).

| Step | Tag | Purpose |
| --- | --- | --- |
| 1 | `preflight` | Read-only platform, PCI, LVM, ROCm/APT survey |
| 2 | `bootstrap` | Access, Python, initial identity |
| 3 | `baseline_idempotency` | Base OS convergence; rerun to `changed=0` |
| 4 | `storage` | `local-ai-lv` **1024g** on `ubuntu-vg`, XFS mount at `/var/lib/local-ai` |
| 5 | `rocm` | Pinned ROCm 7.2.0 repos, packages, compute gates |
| 6 | `gpu_validation` | Hardware profile + AMD classifier (`gfx1151` + NPU `aie2p`) |

All commands use `-i inventory/lab` and `--limit ai-ms-s1-max-01`.

### Storage pre-mount

Host vars set `storage_lvm.size: 1024g` and `reserve_gib: 100`. Before the storage phase mounts the LV at `/var/lib/local-ai`, check whether the path already exists on the **root** filesystem with content (e.g. `metrics/`, observability trees, or other dirs created before the data volume exists). Mounting the LV **on top of** that path shadows those directories.

If root-fs content is present, archive it aside **before** running `--tags storage`, for example:

```bash
ssh mike@10.0.8.6 'sudo mkdir -p /root/local-ai-pre-mount-$(date -u +%Y%m%dT%H%M%SZ) && \
  sudo rsync -a /var/lib/local-ai/ /root/local-ai-pre-mount-*/ 2>/dev/null || true'
```

Then run the storage phase so evidence and checkpoints land on the dedicated volume.

### Ordered phase commands

```bash
ansible-playbook -i inventory/lab playbooks/commission.yml --limit ai-ms-s1-max-01 --tags preflight --diff
ansible-playbook -i inventory/lab playbooks/commission.yml --limit ai-ms-s1-max-01 --tags bootstrap
ansible-playbook -i inventory/lab playbooks/commission.yml --limit ai-ms-s1-max-01 --tags baseline_idempotency
ansible-playbook -i inventory/lab playbooks/commission.yml --limit ai-ms-s1-max-01 --tags storage
ansible-playbook -i inventory/lab playbooks/commission.yml --limit ai-ms-s1-max-01 --tags rocm
ansible-playbook -i inventory/lab playbooks/commission.yml --limit ai-ms-s1-max-01 --tags gpu_validation
```

If ROCm or kernel activation sets `reboot_required`, run `playbooks/reboot-verify.yml` with the same inventory and limit, then re-run `--tags rocm,gpu_validation`.

### Idempotency and evidence

1. Run the full Phase 1 tag set a **second** time in one invocation; the run must be idle (no material `changed`).

```bash
ansible-playbook -i inventory/lab playbooks/commission.yml --limit ai-ms-s1-max-01 \
  --tags preflight,bootstrap,baseline_idempotency,storage,rocm,gpu_validation
```

2. Fetch on-host evidence to the repo archive:

```bash
TS=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p evidence/ai-ms-s1-max-01/$TS
scp -r mike@10.0.8.6:/var/lib/local-ai/evidence/ evidence/ai-ms-s1-max-01/$TS/
```

**Acceptance:** three HSA agents (CPU, `gfx1151`, `aie2p`), NPU device node present, storage mounted, pinned ROCm 7.2.0, idempotent second run — status **platform accepted; engines deferred**.

### MS-S1 Max Phase 2 — engine selection and lab wire

**Scope:** `inventory/lab` only; production inventory, the gateway pool and the ROCm APT pins are untouched. Production promotion is **deferred**.

**Flow:** model shortlist → smoke → deep bake-off → scorecard recommendation → lab wire of the winner only. Artifacts live under `research/rocm-strix-halo/` (`model-shortlist.md`, `harness/`, `evidence/<ts>/{smoke,deep,recommendation.md,wire}`).

**Winner (operator-accepted):** llama.cpp HIP, `Qwen3-Coder-30B-A3B-Instruct` GGUF Q8_0, image `ghcr.io/ggml-org/llama.cpp@sha256:9c44da4d…9f4184`, `-ngl 99 -fa on --jinja -c 65536 -np 4`, loopback `127.0.0.1:8101`.

**Wire:** new role `roles/llama_cpp_hip/` (parallel to `llama_cpp_container`, which is SYCL-only). It is off by default and enabled per host with `llama_cpp_hip_enabled`; exactly one engine flag (`llama_cpp_container_enabled`, `llama_cpp_hip_enabled`, `vllm_rocm_enabled`, `sglang_rocm_enabled`) may be true on this host (`tests/test_ms_s1_max_engine_wire_contract.py`). The role asserts the digest pin, a loopback bind and the absence of the other engine flags.

- The worker runs as rootless podman under `aihost-runtime` (devices `/dev/kfd` + `/dev/dri`, `--group-add keep-groups`, host network; no `HSA_OVERRIDE_GFX_VERSION`, no Intel/oneAPI env). The account needs `/etc/subuid`/`/etc/subgid` ranges disjoint from `mike`'s: host vars set `users_runtime_rootless_enabled: true` and `users_runtime_subuid_first: 165536`, applied by `--tags users`.
- Its container store is kept on the data volume (`/var/lib/local-ai/podman-aihost-runtime`); the ~23 GB image is pulled by digest on the first converge.
- The already-downloaded model is hard-linked into the managed `/var/lib/local-ai/models/gguf` (same filesystem, no extra space).
- No gateway on this host: `llama_cpp_hip_drain_via_gateway: false`, and the API is unauthenticated on loopback only.

```bash
ansible-playbook -i inventory/lab playbooks/site.yml --limit ai-ms-s1-max-01 --tags users
ansible-playbook -i inventory/lab playbooks/site.yml --limit ai-ms-s1-max-01 --tags llama_cpp_hip
ssh mike@10.0.8.6 'curl -fsS http://127.0.0.1:8101/v1/models'
# second converge must be idle (changed=0)
ansible-playbook -i inventory/lab playbooks/site.yml --limit ai-ms-s1-max-01 --tags llama_cpp_hip
```

On-host health evidence is written to `/var/lib/local-ai/evidence/llama-hip/<worker>-health.json`; unit status, journal and `/v1/models` output are archived in `research/rocm-strix-halo/evidence/<ts>/wire/`.

### MS-S1 Max Phase 3 — production promotion (dual front door)

**Scope:** `ai-ms-s1-max-01` is a **production peer** of `ai-5820-01`, adding parallel ROCm capacity. The Intel SYCL aliases (`engineering/lead`, `engineering/deep`) stay exclusively on `ai-5820-01`. The parallel alias is `engineering/interactive-rocm` (pool `rocm`, worker `ms-s1-hip-coder30b`, llama.cpp HIP, Qwen3-Coder-30B-A3B Q8_0).

**Design / plan:** `docs/superpowers/specs/2026-11-21-ms-s1-max-production-promotion-design.md`, `docs/superpowers/plans/2026-11-21-ms-s1-max-production-promotion.md`.

```
Clients ─► MS-S1 gateway   https://10.0.8.6:8443 ─► HIP worker 127.0.0.1/10.0.8.6:8101 (rocm)
Clients ─► 5820 gateway    https://10.0.8.5:8443 ─┬► SYCL lead/deep workers (unchanged)
                                                  └► remote HIP worker http://10.0.8.6:8101 (rocm)
```

#### Inventory cutover (3a)

- The host lives in `inventory/production` (`production`, `inference`, `gpu`, `monitoring`, `cluster`) with `inventory/production/host_vars/ai-ms-s1-max-01.yml`. It is **not** in `inventory/lab` any more; there must never be host_vars for it in both inventories.
- All commands use `-i inventory/production --limit ai-ms-s1-max-01`. Phase 1/2 lab commands above are historical.

#### Harden (3b)

- The HIP worker binds `10.0.8.6:8101` and requires an API key (`/etc/local-ai/llama-hip/qwen3_coder_30b_q8/worker-api-key`, generated on first converge).
- ufw (`security_inference_api_*`): 8101 from `10.0.8.5` only; 8443 from the controller `10.0.8.95` only; 9100 from the grafana host `10.0.8.2` only. The controller cannot reach 8101 directly (by design).

#### Dual gateway (3c, 3d)

- **MS-S1 gateway:** ASGI + TLS on `10.0.8.6:8443` (SANs `IP:10.0.8.6`, `DNS:ai-ms-s1-max-01`). Pools:
  `rocm` (Gufo, `engineering/interactive-rocm` and the default) and `moe` (Qwen3.6-35B-A3B MTP trial,
  `engineering/interactive-moe`). No Intel model is served. CA: `evidence/ai-ms-s1-max-01/gateway-ca.crt` (the controller OS trust store only holds the 5820 CA). Client tokens are root-only files in `/etc/local-ai/orchestrator/clients/`.
- **5820 gateway:** remote worker `ms-s1-hip-coder30b` (`http://10.0.8.6:8101`) plus route/alias `engineering/interactive-rocm`, placed before `default`. The key is installed at `/etc/local-ai/orchestrator/remote-ms-s1-hip-api-key` and reaches the gateway only through systemd `LoadCredential`.
- Both gateways ship the same artifact; any gateway code change needs both `orchestrator_gateway_release_id` values bumped (`tests/test_gateway_release_identity.py`).
- Any change to the 5820 gateway needs pre/post checks that `engineering/lead` and `engineering/deep` still route to SYCL workers.

```bash
ansible-playbook -i inventory/production playbooks/inference.yml --limit ai-ms-s1-max-01 --tags orchestrator
ansible-playbook -i inventory/production playbooks/inference.yml --limit ai-5820-01 --tags orchestrator
```

#### Monitoring and reconcile (3e)

- `node_exporter` on `10.0.8.6:9100` is scraped by the grafana host's Alloy (`job=aihost`, `instance=ai-ms-s1-max-01`); GPU telemetry rides the textfile collector.
- Reconcile runs from the controller (`aihost-reconcile-ai-ms-s1-max-01.timer`), as for 5820; on-host scheduled lifecycle timers stay off.

#### Qualify (3f)

Run each probe with the operator token against both front doors (token read over ssh; never written to the repo). Archive under `evidence/ai-ms-s1-max-01/<UTC>/promotion/qualify/`.

```bash
TOK=$(ssh mike@10.0.8.6 'sudo cat /etc/local-ai/orchestrator/clients/operator.token')
# MS-S1 local gateway (use the 5820 host/CA and token for https://10.0.8.5:8443)
curl --cacert evidence/ai-ms-s1-max-01/gateway-ca.crt -H "Authorization: Bearer $TOK" https://10.0.8.6:8443/v1/models
curl --cacert evidence/ai-ms-s1-max-01/gateway-ca.crt -H "Authorization: Bearer $TOK" -H 'Content-Type: application/json' \
  https://10.0.8.6:8443/v1/chat/completions \
  -d '{"model":"engineering/interactive-rocm","messages":[{"role":"user","content":"ready?"}],"max_tokens":64}'
# expect x-aihost-route: rule=alias:engineering/interactive-rocm;pool=rocm;worker=ms-s1-hip-coder30b
```

Accepted evidence: `evidence/ai-ms-s1-max-01/20261121T145142Z/promotion/qualify/SUMMARY.md`. Earlier stage evidence: `20261121T140334Z/promotion/gateway-local`, `20261121T142058Z/promotion/gateway-5820`.

### Client routing (engineering/auto)

- Front door: `ai-5820-01` gateway only.
- `model: "engineering/auto"` (or omit model) → quality-first among lead / deep / rocm.
- Pins: `engineering/lead`, `engineering/deep`, `engineering/lead-reasoning`, `engineering/interactive-rocm`.
- Auto ranking: request shape picks a fit band (complex → deep; code/tools → rocm+lead, then deep; otherwise lead, rocm, deep). `orchestrator_gateway_pool_quality_weights` reorders peers only within a band (higher weight first, then lower latency); it never moves a pool across bands. Selecting `deep` applies the deep reasoning policy (on, budget 4096); `lead`/`rocm` keep reasoning off.
- Expected: Grafana inventory targets MS-S1 `:9100`; vllm-top enabled on both hosts; route decisions show rule `engineering-auto`.
- Note: Alloy scrape deployment may still await Vault-backed grafana reconcile (see Known gaps).

#### Known gaps

- **Alloy scrape for MS-S1 is live.** Inventory `observability_scrape_aihost_extra_targets` includes `10.0.8.6:9100` / `ai-ms-s1-max-01`; the grafana Alloy config scrapes it under `job="aihost"`. Re-converge with Vault when rewriting Alloy from templates.
- **Host Resources dashboard is still hard-coded to 5820.** Fleet panels do not yet select `ai-ms-s1-max-01`.
- **5820 gateway start couples to remote MS-S1 readiness.** `aihost-gateway-readiness` (ExecStartPre) requires every non-stopped worker, including the remote `ms-s1-hip-coder30b`, to answer `/v1/models`; it waits up to `ORCHESTRATOR_GATEWAY_DEPENDENCY_TIMEOUT_SECONDS` (default 1200 s) and then fails the start. An MS-S1 outage or HIP worker restart can therefore delay or block a 5820 gateway (re)start, and the Intel aliases are not served during that window. Plan MS-S1 maintenance around 5820 gateway restarts.

---

## Phase-Gated Host Commissioning (`playbooks/commission.yml`)

The primary entrypoint for complete host commissioning is `playbooks/commission.yml`. It targets `ai_hosts`, enforces `any_errors_fatal: true`, and progresses through eight ordered phases with structured evidence checkpoints persisted under `/var/lib/local-ai/evidence/checkpoints/`.

Because the playbook targets `ai_hosts`, the `--limit` flag is mandatory in production:
```bash
--limit ai-5820-01
```

### Commissioning Principles

1. **Evidence-Based Acceptance**:
   Ubuntu Server acceptance is evidence-based and linear LVM is not redundant. Official Intel OMIX documentation qualifies Ubuntu Desktop 24.04.4 while Ubuntu Server 26.04 operates under qualification caveats; acceptance requires recorded, schema-valid evidence at every stage rather than assumption.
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

#### 7. PyTorch XPU Validation Phase
Run isolated per-device probes on `xpu:0` and `xpu:1`, followed by dual-visible verification (`torch.xpu.device_count() == 2`), before promoting the virtual environment:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags pytorch_xpu
```

#### 8. Inference Runtime Qualification Phase
Validate and enable inference profiles (vLLM XPU tensor-parallel and llama.cpp SYCL) according to host capabilities:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01 --tags inference
```

#### Complete Rerun Command
Once all checkpoints pass, full idempotent convergence may be executed end-to-end:
```bash
ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml --limit ai-5820-01
```

