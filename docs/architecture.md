# Local AI Configuration-as-Code Architecture

## 1. Principles and Core Operating Model

The repository implements strict configuration-as-code boundaries:
- **Git** is the authoritative desired state. Non-secret configuration, version pins, hardware profiles, and policies are version-controlled.
- **Ansible** orchestrates discovery, convergence, patching, lifecycle upgrades, and independent validation.
- **HashiCorp Vault** is the secret authority. No secrets or administrative tokens are committed to Git or stored in Ansible Vault.
- **Scheduled Runs** perform locked drift detection and convergence reconciliation using systemd timers.
- **Validation & Evidence** produce machine-readable JSON artifacts and human summaries without mutating state.

## 2. Infrastructure and Hardware Topology

The authoritative production truth is machine-readable in [`spec/aihost-system.spec.yml`](../spec/aihost-system.spec.yml) and rendered in [`docs/system-spec.md`](system-spec.md). Active production hosts are the **Dell Precision 5820 Tower** (`ai-5820-01`) and **MS-S1 MAX** (`ai-ms-s1-max-01`). The Lenovo ThinkStation P620 (`ai-p620-01`) remains an uncommissioned future profile in `uncommissioned_hosts`.

**`ai-5820-01`** — Dell Precision 5820 Tower (`profiles/hardware/d5820_dual_b65.yml` — Active Production Appliance):
- **CPU**: Intel Xeon W-2123 (4 cores / 8 threads)
- **Memory**: 64 GB ECC DDR4 (4 × 16 GiB installed, 61.22 GiB usable; 8 DIMM slots; Xeon W RDIMMs support up to 256 GB)
- **GPUs**: 2 × ASRock Intel Arc Pro B65 Creator 32 GB (Xe2 Battlemage architecture, Level Zero backend), PCIe Gen3 x16 link negotiation on Intel C422 platform
- **Storage**: 2 × NVMe M.2 (OS on #1, models/cache on #2 mounted via linear LVM at `/var/lib/local-ai`)
- **PSU**: 950 W internal (Dell 10-pin → dual 8-pin GPU harness; each B65 draws via a single 12V-2×6 connector)
- **Network**: 1 GbE onboard (`10.0.8.5`)
- **OS**: Ubuntu 26.04 LTS (`resolute`), kernel 7.0+

**`ai-ms-s1-max-01`** — MS-S1 MAX (`profiles/hardware/ms_s1_max_strix_halo.yml` — Active Production Appliance):
- **CPU / GPU**: AMD Ryzen AI Max+ 395 with integrated Radeon 8060S (Strix Halo unified memory; 122 GiB profile memory class / 61 GiB GPU pool; NPU required)
- **OS**: Ubuntu 26.04 LTS (`resolute`), kernel 7.0+
- **Network**: `10.0.8.6` (local gateway `127.0.0.1:8010`, remote TLS gateway `10.0.8.6:8443`, Loom worker `127.0.0.1:18080`)

Supporting production hosts from the same authoritative spec are `grafana` (`10.0.8.2`, observability stack) and `vault-vm` (`10.0.8.254`, Vault).

**`ai-p620-01`** — Lenovo ThinkStation P620 (`profiles/hardware/p620_dual_b65.yml` — Uncommissioned Future Profile):
- **Model**: Lenovo ThinkStation P620 `30E1S7NJ00`
- **CPU**: AMD Ryzen Threadripper PRO 3945WX (12 cores / 24 threads)
- **Memory**: 48 GB ECC DDR4-3200 (expandable across 8 memory channels)
- **GPUs**: 2 × ASRock Intel Arc Pro B65 32 GB (Xe2 Battlemage architecture, 64 GB aggregate VRAM, PCIe Gen4 link negotiation)
- **Storage**: 1 TB NVMe SSD
- **PSU**: 1000 W Platinum internal power supply
- **Network**: 10 GbE onboard
- **Status**: Uncommissioned; no active routes, models, or gateway release binding.

> **Aggregate VRAM caveat**: The dual-B65 hosts expose 64 GB aggregate VRAM as a *multi-device memory pool* (2 × 32 GB independent buffers), not a single transparent 64 GB device. Each GPU runs an independent model worker with dedicated VRAM, maximizing concurrent throughput without cross-device synchronization overhead. Default model sizing respects per-device 32 GB limits.

Curated candidate models/quantizations with per-device sizing for this pool
are maintained in the [model catalog](model-catalog.md) (advisory; desired-state
pins live in the model registry role and the authoritative system specification).

## 3. Inference Software Stack

The production fleet is converged to a release-aware pinned serving stack:

- **OS Platforms**:
  - **Ubuntu 26.04 LTS (Resolute Raccoon)**: Current production release with kernel >= 7.0 on both commissioned inference hosts.
  - **Ubuntu 24.04 LTS (Noble Numbat)**: Retained legacy baseline/harness release with kernel >= 6.17 HWE.
- **Compute Driver**:
  - On Ubuntu 26.04: Official upstream Intel OMIX 0.3.0 unified stack (`intel-omix=0.3.0-9~26.04`, `intel-omix-dev=0.3.0-9~26.04`) from `https://repositories.intel.com/gpu/ubuntu` suite `resolute/intel-omix/0.3.0` signed with key `E0258B57D9C442D5DB1855C271740E4DE392BFE3`.
  - On Ubuntu 24.04: Intel Compute Runtime + Level Zero loader/runtime (`libze-intel-gpu1`), fail-closed before mutation.
  - MS-S1 runs the ROCm/Strix Halo stack for HRX Loom; prior Gufo and Vulkan workers are retired.
- **Primary Serving Architecture**:
  - **ai-5820-01 GPU 0 — MiniCPM5 Pool**: containerized `llama.cpp` SYCL worker `b0-live-minicpm5-gpu0` serving `MiniCPM5-15B-A2.5B-Q8_0` on `127.0.0.1:8002` (65536 total `--ctx-size` over 2 slots = 32768/slot; served/gateway context envelope 32768, concurrency 2, reasoning budget 4096).
  - **ai-5820-01 GPU 1 — Deep Pool**: Strata worker `b0-live-strata-deep-worker` serving `qwen3.8-flash-next-coder-iq1_m` on `127.0.0.1:8001` (65536 context, concurrency 1, reasoning budget 4096).
  - **MS-S1 — Loom Pool**: exclusive HRX Loom worker `ms-s1-hrx-loom-qwen4` serving `Qwen/Qwen4-35B-A3B` on the integrated GPU at loopback `127.0.0.1:18080` behind `https://10.0.8.6:8443` (advertised context 1048576; release-bound served context envelope 131072, max concurrency 8 (measured surface peak), reasoning budget 4096). The 5820 gateway exposes this as peer worker `ms-s1-hrx-loom-qwen4-peer`.
  - **Retired engines**: `vLLM` XPU, Gufo, `llama.cpp` HIP, and `llama.cpp` Vulkan workers are stopped/retired rollback-only records and are never active production routes.
- **Orchestration Gateway**:
  - Authenticated reverse proxies (`orchestrator_gateway`) run as `aihost-orchestrator-gateway.service` with local management at `127.0.0.1:8010` and remote TLS at `:8443` (`10.0.8.5` for 5820, `10.0.8.6` for MS-S1).
  - Features include: bearer token client authentication, scoped RBAC/worker pinning, inline guardrails, per-pool routing, finite reasoning/output bounds, circuit breakers, request queueing, caching, and W3C distributed tracing (`traceparent`).
- **Secret Management**: HashiCorp Vault AppRole integration, runtime vaulted/tmpfs credentials, runtime secret retrieval.

## 4. Operational Boundaries and Future Integration

- **Clustering**: Active two-node inference fleet (`ai-5820-01` and `ai-ms-s1-max-01`) with fleet-shaped inventory metadata for future Ray / distributed inference clusters; clustering is currently disabled and vLLM is retired.
- **CMDB Export**: Product-neutral Configuration Item (CI) export adhering to `schemas/cmdb.schema.json`.
- **ITSM Hooks**: Bounded change authorization envelope adhering to `schemas/itsm.schema.json`.
- **Observability**: Continuous ingestion on the `grafana` host (`10.0.8.2`) via the hash-pinned `observability` role (Grafana Alloy -> VictoriaMetrics + vmalert -> Alertmanager/Grafana, plus Loki logs and Tempo traces). Both active inference hosts expose node_exporter/textfile and loopback-bridged gateway metrics; six dashboards and 48 alerts are rendered from code. The inference hosts keep `features.observability: false` because the stack runs on `grafana`. See `docs/observability.md`.
