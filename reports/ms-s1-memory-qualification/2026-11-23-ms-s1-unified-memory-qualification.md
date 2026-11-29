# MS-S1 Max unified-memory / context qualification

**Stamp:** `20261123T153829Z` (2026-11-23)  
**Controller:** `mike-dev`  
**Inventory host alias:** `ai-ms-s1-max-01` (`ansible_host: 10.0.8.6`, `ansible_user: mike`, become `sudo`)  
**Repository:** `/home/mike/Projects/aihost` (GitHub `mikeholownych/homelab-ai`)  
**Branch at run:** `fix/ms-s1-vllm-top-telemetry` (working tree preserved; no commit/push)

## Method constraints (observed)

- All remote work via Ansible from mike-dev (`.venv/bin/ansible` / `ansible-playbook`).
- No direct SSH interactive sessions; no manual remote file edits.
- Production worker `llama-hip-qwen3-8-27b.service` (:8101) was **not** stopped or reconfigured.
- Tests used isolated rootless podman containers as `aihost-runtime` on loopback `:8190` / `:8191`.
- No BIOS changes. No persistent TTM/modprobe changes. No production inventory context bump applied.

## Playbooks / artifacts

| Artifact | Purpose |
|---|---|
| `playbooks/qualification/ms_s1_memory_baseline.yml` | Host baseline diagnostics |
| `playbooks/qualification/ms_s1_memory_ctx_capacity.yml` | Qwen3-4B context ladder 65k→256k |
| `playbooks/qualification/ms_s1_memory_prod_model_ctx.yml` | Production GGUF dual-load probes |
| `playbooks/qualification/files/gguf_meta.py` | GGUF KV metadata extractor |
| `playbooks/qualification/files/ctx_fill_probe.py` | Tokenize-calibrated fill + integrity probe |
| `01-baseline.txt` … `90-final-health.txt` | Evidence in this directory |

---

## 1. Baseline (measured)

| Item | Value | Class |
|---|---|---|
| Hostname | `ai-ms-s1-max-01` | fact |
| OS | Ubuntu 26.04.1 LTS (resolute) | fact |
| Kernel | `7.0.0-44-generic` | fact |
| BIOS | AMI 1.12 (2026-09-22), SMBIOS 3.7.0 | fact |
| CPU | AMD RYZEN AI MAX+ 395 w/ Radeon 8060S | fact |
| GPU | `gfx1151`, Chip ID `0x1586`, Marketing: AMD Radeon Graphics | fact |
| ROCm | `7.2.0` | fact |
| amdgpu module | `7.0.0-44-generic` path | fact |
| amd-smi | `26.2.1` (ROCm 7.2.0) | fact |
| MemTotal | 128,650,308 kB (~122.7 GiB) | fact |
| MemAvailable (idle w/ prod) | ~86.8 GiB | fact |
| Swap | 8 GiB; used ≈ 0.3 MiB throughout tests | fact |
| SSD | CT2000E100SSD8 1.8T; `/var/lib/local-ai` 1.0T XFS, ~729G free (29% used) | fact |
| TTM `pages_limit` | 16,081,288 pages × 4 KiB = **65,868,955,648 B = 61.345 GiB** | fact |
| GTT total (`mem_info_gtt_total`) | 65,868,955,648 B (matches TTM pages_limit) | fact |
| GTT used (prod only) | 20,313,608,192 B ≈ **18.92 GiB** | fact |
| Dedicated VRAM carveout | 512 MiB total (`mem_info_vram_total`) | fact |
| `/etc/modprobe.d/*ttm*` | **absent** (kernel default ~50% RAM) | fact |

### amd-smi note

Installed CLI supports: `version`, `list`, `static`, `metric`, `monitor`, `node`, `set`, `reset`, …  
`static --mem-carveout` and `node --gtt` are **not** valid on this build. Used `amd-smi static`, `amd-smi metric` (includes `TOTAL_GTT` / `USED_GTT`), and `rocm-smi --showmeminfo`.

### Production inference inventory

| Item | Value |
|---|---|
| Service | `llama-hip-qwen3-8-27b.service` **active** |
| Container | rootless podman `llama-hip-qwen3-8-27b` |
| Image | `ghcr.io/ggml-org/llama.cpp@sha256:9c44da4d33fa3e1250ec910d3af7b7acd1154baef3fe0efda53d91ae4a9f4184` |
| Model | `/models/qwen3.8-27b/Qwen3.8-27B-UD-Q4_K_M.gguf` |
| Launch | `-c 65536 --host 10.0.8.6 --port 8101 -ngl 99 -fa on --jinja -np 1 --metrics` + API key file |
| Gateway | `aihost-orchestrator-gateway.service` active; `context_limit: 65536` |
| `/props` | `n_ctx=65536`, `total_slots=1` |

### What sets the current 65,536 limit? (measured)

**Configuration**, not hardware or model metadata:

1. `inventory/production/host_vars/ai-ms-s1-max-01.yml` → `llama_cpp_hip_workers.qwen3_8_27b_q4km.context: 65536`
2. Systemd unit renders `-c 65536` (`roles/llama_cpp_hip/templates/llama-hip.service.j2`)
3. Gateway `orchestrator_gateway_workers[].context_limit: 65536`

Model metadata for the production GGUF advertises **`qwen35.context_length: 262144`**.

---

## 2. Model / backend limits

### Installed GGUF context metadata (measured via `gguf_meta.py`)

| Model | Arch | Size | Native `context_length` | Role |
|---|---|---|---|---|
| Qwen3-4B-Instruct-2507-Q8_0 | qwen3 | 3.99 GiB | **262144** | Ladder test model |
| Qwen3.8-27B-UD-Q4_K_M | qwen35 | 15.33 GiB | **262144** | Production |
| Qwen3-Coder-30B-A3B-Instruct-Q8_0 | qwen3moe | 30.25 GiB | **262144** | On-disk rollback |
| Qwen3.6-35B-A3B-UD-Q6_K | qwen35moe | 27.3 GiB | **262144** | On disk |
| GLM-OCR-Q8_0 | glm4 | 0.89 GiB | 131072 | Lab bolt-on |

Checksums (sha256):

- Qwen3-4B-Instruct-2507-Q8_0: `391c1e410fd9f4cf2de2b510273b56a84c19ce18f4fa3bfb3774031dac4ef068`
- Qwen3.8-27B-UD-Q4_K_M: `322e194ff79741c7baa497c240f677f54b201b0efab44ca8e50f122b39123482` (matches inventory)

No model download performed (storage rule unused).

### Backend placement (from production flags + help)

- Engine: llama.cpp HIP (`-ngl 99` → essentially full GPU offload into GTT on this APU)
- Flash attention: `-fa on` (accepted)
- Parallel slots: `-np 1` (full window per slot)
- KV cache types: defaults (fp16-class; `-ctk`/`-ctv` available but not changed in these runs)
- mmap: default `auto` (not overridden)
- Weights + KV for GPU layers live in the **GTT / TTM-mapped** pool on Strix Halo (AMD docs: GTT is the user-process GPU-mappable system RAM limit; dedicated VRAM carveout is small and not the AI working set)

---

## 3. Context capacity results

### A. Qwen3-4B ladder (isolated `:8190`, production left running)

Flags: `-ngl 99 -fa on --jinja -np 1 --metrics`. Fill ~90% of `n_ctx` via `/tokenize`-calibrated probe; integrity markers at start/mid/end.

| n_ctx | Startup | Advertised n_ctx | Prompt tokens | Integrity | Prefill tok/s | Decode tok/s | Elapsed s | Result |
|---|---|---|---|---|---|---|---|---|
| 65536 | ok | 65536 | 55665 | pass | 547.3 | 17.7 | 104 | **pass** |
| 98304 | ok | 98304 | 83409 | pass | 394.5 | 13.6 | 215 | **pass** |
| 131072 | ok | 131072 | 111169 | pass | 304.0 | 11.0 | 370 | **pass** |
| 196608 | ok | 196608 | 166689 | pass | 210.5 | 8.0 | 798 | **pass** |
| 262144 | ok | 262144 | 222193 | pass | 162.0 | 6.3 | 1379 | **pass** |

GTT during 4B tests (production still resident at ~18.92 GiB):

| State | GTT used | Δ vs prod-only |
|---|---|---|
| ready 65536 | 32.19 GiB | +13.27 GiB |
| ready 98304 | 36.72 GiB | +17.80 GiB |
| ready 131072 | 41.25 GiB | +22.33 GiB |
| ready 196608 | 50.32 GiB | +31.40 GiB |
| ready 262144 | 59.38 GiB | +40.46 GiB |
| post 262144 | 59.42 GiB | +40.50 GiB |

Swap did not grow meaningfully. After teardown, GTT returned to 18.92 GiB; production `/health` 200.

**Note:** Prefill and decode slow down as context grows (memory-bandwidth bound). Integrity still passed at 262144.

### B. Production Qwen3.8-27B dual-load (isolated `:8191`)

| Test | Result | Notes |
|---|---|---|
| Startup `-c 65536` beside prod | ok | GTT ≈ 40.5 GiB |
| Fill ~52k tokens @65k | accepted (HTTP 200) | First integrity miss: empty `content`, tokens in truncated `reasoning_content` (probe budget) |
| Integrity retry @~31k tokens | **pass** | Probe updated to search `reasoning_content` |
| Startup `-c 98304` beside prod | **ok** | GTT ≈ 42.7 GiB; `n_ctx=98304` |
| Startup `-c 131072` beside prod | **ok** | GTT ≈ 44.9 GiB; `n_ctx=131072` |

Full 96k/128k filled integrity on the production model was **not** completed in this session (runtime); allocation/startup is proven through 128k dual-load.

---

## 4. Unified-memory conclusions

### Pool model (from AMD Strix Halo docs + this host)

- Physical RAM is shared. **GTT/TTM** caps how much system RAM user GPU mappings may occupy.
- Dedicated BIOS/firmware VRAM carveout here is **512 MiB** — not the inference working set.
- Do **not** add carveout + GTT as independent capacity; they are not separate physical pools on this APU.

### Measured ceilings

| Ceiling | Value | Evidence class |
|---|---|---|
| TTM/GTT map limit | 61.345 GiB | sysfs + rocm-smi (fact) |
| Peak GTT observed under test | 59.42 GiB (4B@256k + prod@65k) | fact |
| Host MemAvailable floor during peak | ~41 GiB | fact |
| Swap pressure | none material | fact |

### Is TTM the bottleneck for raising production context?

**No, for a single production worker.**  
Estimate from dual-load deltas: moving one Qwen3.8 instance from 65k→128k adds only a few GiB of KV on top of ~19 GiB resident. Single-worker 128k–256k is expected to fit inside the current 61 GiB GTT with substantial headroom.

TTM **does** become relevant for **co-tenancy** (two large-ctx HIP servers). At 4B@256k + prod@65k we used **97%** of GTT. Raising TTM (e.g. toward 90–100 GiB via `amd-ttm` / `/etc/modprobe.d/ttm.conf` + reboot) would only be justified if concurrent multi-model large-context is a production goal.

**BIOS carveout:** already small (0.5 GiB). No operator BIOS action indicated by these measurements.

---

## 5. Separate conclusions (required)

### 1. Maximum configured context

- **Production today:** 65536 (inventory + unit + gateway).
- **Model native / backend-accepted on this host:** 262144 (GGUF metadata + successful `-c 262144` on Qwen3-4B; production GGUF metadata also 262144; dual-load startup proven to 131072 for Qwen3.8).

### 2. Maximum context actually filled and functionally checked

- **Qwen3-4B:** **262144** configured; **222193** prompt tokens filled; start/mid/end marker integrity **pass**.
- **Qwen3.8-27B:** **65536** fill accepted to 52606 tokens; functional marker integrity **pass** at ~31022 tokens (reasoning_content). Higher filled integrity not completed this run.

### 3. Maximum stable GPU-accessible allocation

- **Observed peak GTT:** ≈ 59.4 GiB under dual load (below 61.3 GiB limit), host stable, production healthy afterward.
- **GTT limit itself:** 61.345 GiB (TTM pages_limit). Not proven that the runtime can use 100% of that for a single allocation; peak successful dual-load used ~97%.

### 4. Model-weight capacity

- Production Qwen3.8 Q4_K_M ≈ 15.3 GiB file; resident GTT with 65k context ≈ 18.9 GiB (weights + KV + runtime).
- Second concurrent Qwen3.8 copy adds ~21–26 GiB depending on `-c` (65k–128k).
- Qwen3-4B Q8 ≈ 4 GiB file; incremental GTT at 65k ≈ +13.3 GiB (weights+KV+overhead).

### 5. KV-cache capacity

- On this APU, KV grows inside the same GTT pool as weights (not a separate device VRAM pool).
- Approximate incremental GTT for Qwen3-4B from 65k→256k: about **+27 GiB** (13.3 → 40.5 GiB above prod baseline).
- Approximate incremental GTT for a second Qwen3.8 from 65k→128k: about **+4.4 GiB**.

### 6. Recommended production settings

**Do not change TTM now** (no measured single-worker need; no persistent change made).

**Recommended production context (maintenance window; requires worker restart):**

| Setting | Current | Recommended | Rationale |
|---|---|---|---|
| `llama_cpp_hip_workers.*.context` / `-c` | 65536 | **131072** (step 1) | Native 262144; dual-load startup OK; KV growth modest; leaves GTT headroom with monitoring |
| Gateway `context_limit` | 65536 | match `-c` | Keep `/props` and gateway envelope aligned |
| `-np` | 1 | keep 1 | Preserve full window for agents |
| `-ngl 99 -fa on --jinja --metrics` | keep | keep | Already qualified |
| Optional later | — | `-c 196608` or `262144` | After soak of 128k under real agent traffic; watch GTT + TTFT |
| TTM `pages_limit` | 61.3 GiB default | unchanged unless co-tenancy needed | Raise toward ~96 GiB only if two large-ctx workers must coexist |
| KV quant (`-ctk`/`-ctv`) | default | evaluate q8_0 in a follow-on A/B | Potential GTT savings; not retained without correctness soak |

**Per-model note:** One global max context wastes GTT on small models’ unused KV and hurts co-tenancy. Prefer per-worker `context` in `llama_cpp_hip_workers`.

**Accuracy / ops over peak tokens:** 4B@256k decode fell to ~6 tok/s and prefill ~162 tok/s — usable for batch/agent overnight, poor for interactive. For interactive Qwen3.8, **128k** is the better quality/latency compromise than 256k.

---

## 6. Changes made / rollback

| Change | Applied? | Rollback |
|---|---|---|
| Temporary test containers `:8190`/`:8191` | yes, removed | already cleaned (`test_cleaned`) |
| Production `-c` / inventory | **no** | n/a |
| TTM / modprobe | **no** | n/a |
| BIOS | **no** | n/a |
| Qualification playbooks under `playbooks/qualification/` | added on controller | delete if unwanted; not required for prod |

## 7. Final system state (measured)

From `90-final-health.txt` (2026-11-23T17:03:25Z):

- `llama-hip-qwen3-8-27b.service`: **active**, `/health` **200**
- `aihost-orchestrator-gateway.service`: **active**, `/health` **200**
- GTT used: 20,313,608,192 B (baseline restored)
- Swap: essentially idle
- Only production HIP container present; memqual containers gone
- No persistent Ansible-managed host kernel/memory changes

## 8. Unresolved / follow-ons

1. Full filled+integrity soak of Qwen3.8 at 128k/256k with adequate `max_tokens` / reasoning handling.
2. Optional A/B: `-ctk q8_0 -ctv q8_0` memory vs quality on Qwen3.8.
3. Operator decision: schedule maintenance to raise production `-c` + gateway `context_limit` to 131072.
4. Only if co-tenancy requires it: stage TTM raise via Ansible (`/etc/modprobe.d/ttm.conf`) with recorded rollback and reboot via existing host-management playbooks.

## Label legend

- **fact:** directly measured on host or from config files this run  
- **estimate:** inferred from deltas / linear KV scaling; not a hard proof  
- **recommendation:** not applied
