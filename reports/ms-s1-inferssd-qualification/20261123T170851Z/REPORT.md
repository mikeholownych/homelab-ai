# MS-S1 Max InferSSD Qualification Report

**Stamp:** `20261123T170851Z`  
**Host:** `ai-ms-s1-max-01` (10.0.8.6)  
**Controller:** mike-dev via Ansible (`inventory/production/hosts.yml`)  
**Verdict:** **EXPERIMENTAL — do not promote.** HIP/`gfx1151` path works; 177B MoE SSD streaming works for moderate contexts; under `--context 65536` (with `-b/-ub=n_ctx`) stable filled integrity tops out around **~48k tokens** and fails by ~50k with GPU compute-buffer OOM — even with production stopped.

---

## 1. Pin and documentation status

| Item | Value |
|------|-------|
| Upstream | https://github.com/wici-ai/inferssd |
| Release/tag | `261122.341` |
| Commit SHA | `4cb86d291ae7a4ac494489f1b3f071e3bfce9942` |
| Source tarball (mike-dev) | `/home/mike/work/inferssd-eval/inferssd-261122.341-4cb86d2.tar.gz` |
| Tarball SHA256 | `85daa5b4259040ba1aec97e87ea4d4ed076673343c5e7233b648c7813a26a1cd` |
| Host install root | `/var/lib/local-ai/inferssd-eval/` (isolated; production untouched) |

**Docs discrepancy (resolved for this host by runtime test):**

- README status line marks Linux ROCm as *in progress*.
- `docs/quickstart.md` already documents Linux/AMD ROCm (`linux-rocm` preset, `GPU_TARGETS`, `GGML_HIP_NO_VMM=ON`).
- **Until this run, AMD on MS-S1 was unqualified.** This report qualifies build + HIP device selection; it does **not** clear production readiness.

**`gfx1151` buildability (pinned source + host stack):**

- Host: Ubuntu 26.04.1, kernel `7.0.0-44-generic`, ROCm product `gfx1151` (Strix Halo).
- Build: CMake preset `linux-rocm`, `GPU_TARGETS=gfx1151`, `GGML_HIP_NO_VMM=ON` (required; VMM unsupported).
- HIP link workarounds: eval-local `libcompat/libxml2.so.2` → `.so.16` for ROCm `lld` on Ubuntu 26.04.
- `engine-resources.json`: `gpu_backends: ["ROCm"]`.
- `libggml-hip.so` contains `amdgcn-amd-amdhsa--gfx1151`.
- Runtime: `ggml_cuda_init: found 1 ROCm devices` → `Device 0: AMD Radeon Graphics, gfx1151 … VMM: no` → `using device ROCm0`.

No Vulkan backend was selected for this build/run.

---

## 2. Isolated experiment setup

**Ansible / scripts (mike-dev → host):**

- Playbook/helpers under `playbooks/qualification/` (`ms_s1_inferssd_eval.yml`, `files/inferssd_*.sh|py`).
- Typical invoke pattern:
  ```bash
  ANSIBLE_CONFIG=ansible.cfg .venv/bin/ansible -i inventory/production/hosts.yml ai-ms-s1-max-01 -b \
    -m command -a '/var/lib/local-ai/inferssd-eval/bin/inferssd_start_serve.sh <ctx> 8192'
  ```
- Listener: `127.0.0.1:8192` only (unauthenticated API not exposed).
- Production `llama-hip-qwen3-8-27b` on `:8101` left **active** throughout.

**Sanitized launch (effective):**

```text
inferssd serve --resources …/engine-resources.json \
  -m …/Qwen3.8-Flash-Next-UD-IQ1_S-00001-of-00003.gguf \
  --host 127.0.0.1 --port 8192 --context <8192|16384|32768|65536>
```

Native child (representative):

```text
inferssd-server … -ngl 99 -c <N> -b <N> -ub <N> -t 31 -tb 31 \
  --mmap --no-repack --fit off --no-warmup --defer-experts \
  --ctx-checkpoints 1 --host 127.0.0.1 --port 8192 -np 1
```

**Linux cgroup / no-swap (observed):**

- Scope: `inferssd-*.scope` via systemd-run.
- Example: `memory.max≈122.6G`, `memory.swap.max=0`, `memory.swap.current=0`, peak ≈6.3G process RSS accounting.
- Host swap can still fill from *other* processes; InferSSD’s own cgroup swap stayed 0. **Cgroup budget was not the limiter for the 60k failure** (GPU alloc / ubatch was).

---

## 3. Model selection (177B Flash Next)

| Field | Value |
|-------|-------|
| Publisher | Unsloth (`general.quantized_by=Unsloth`) |
| HF repo | `unsloth/Qwen3.8-Flash-Next-GGUF` |
| Revision | `f5d175de2cf7f720d45d6064019a81fcf056e986` |
| Quant | **UD-IQ1_S** (smallest listed band; README ~66.4 GB) |
| Arch | `qwen4exp` (512 experts, 10 used; ~177B total / ~3B active) |
| Trained ctx | 262144 |
| On-disk size | 66 379 180 698 bytes (~61.81 GiB GGUF payload; 3 shards) |
| Shard SHA256 | see `04-model-sha256.txt` |
| License | Qwen Community License 1.0 (`00-model-license-qwen-head.txt`) |
| Free-space rule | `/var/lib/local-ai` had ~666G free after download (~35% used of 1.0T) — **>20% free preserved** |

763B/816B models were not used.

---

## 4. What actually executed (HIP vs CPU vs SSD)

| Component | Where it ran | Evidence |
|-----------|--------------|----------|
| Dense / non-deferred weights | **ROCm0 (HIP)** | `ROCm0 model buffer size = 3655.64 MiB`; `offloaded 49/49 layers to GPU` |
| Deferred MoE experts (weights) | **CPU mmap / SSD** | `CPU_Mapped` ≈35.3 + 27.5 GiB; `defer_experts=1`; dense 30.71 GiB loaded, deferred 31.10 GiB |
| Cold routed-expert prefill | **SSD → CPU sink** (then GPU path when admitted) | `[ssd_cpu_prefill_sources] … ssd_experts=10`; later warm `vram_experts=10` |
| Attention KV + recurrent state | **ROCm0** | KV/RS buffers on `ROCm0` (sizes below) |
| Vulkan | **Not used** | ROCm-only engine resources |
| Drive | CT2000E100SSD8 measured **3.80 GB/s** role reads | `settings.ssd` / strategy notes |

**Important:** A successful build/startup is not proof of Radeon execution — this run *did* bind `ROCm0`/`gfx1151`. Routed experts are intentionally SSD/CPU-backed under `--defer-experts`; GPU does dense + KV + warm expert compute.

---

## 5. Context / KV behavior (8192 increments)

Documented default: largest multiple of **8192** whose full-context KV fits. Observed primary KV (`ROCm0`) scales exactly with `--context`:

| `--context` | `props n_ctx` | Primary KV (`ROCm0`) | Indexer KV |
|-------------|---------------|----------------------|------------|
| 8192 | 8192 | **192.00 MiB** | 48.00 MiB |
| 16384 | 16384 | **384.00 MiB** | 96.00 MiB |
| 32768 | 32768 | **768.00 MiB** | 192.00 MiB |
| 65536 | 65536 | **1536.00 MiB** | 384.00 MiB |

Recurrent state (RS) stayed **112.57 MiB** across these loads (not proportional to ctx cells the same way).

Runtime also logs `[reserve_horizon] n_ctx_reserve=8192 …` while growing toward larger filled prompts — consistent with 8 192-token KV growth steps for working reserve, while the configured slot `n_ctx` remains the launch `--context`.

Weights vs KV (at `--context 65536`):

- Weights: ~3.6 GiB on GPU + ~61 GiB CPU-mapped deferred experts.
- KV/state on GPU: ~1.5 + 0.38 + 0.11 GiB ≈ **2.0 GiB** at 65 536 cells — **SSD-streamed experts do not prove large KV fits**; KV was separately allocated on ROCm0 and accepted at load.

---

## 6. Measurements

### 6.1 Short completion (`--context 65536`)

- Status 200; reply `pong`.
- Cold wall clock ~361 s to first useful response after restart (SSD/expert warm path); timed prompt/decode once running: ~19.6 prompt tok/s, ~27.3 decode tok/s (tiny prompt).

### 6.2 Integrity ~8 031 tokens (`--context 65536`)

- Markers start/mid/end: **all true**.
- Cold server-log prefill (first large prompt in session): **4.79 tok/s** (1677.8 s / 8031).
- Decode: ~9.1–9.7 tok/s.
- Cached re-hit: prompt almost fully cached (`cached_tokens=8027`); wall ~6 s.

### 6.3 Integrity ~30 088 tokens (`--context 32768`)

- File: `measure_30k.json`.
- Status 200; markers **all true**; `truncated=0`.
- Prefill: **27.08 tok/s** (1110.9 s / 30088).
- Decode: **9.45 tok/s** (47 tokens).
- Requested context 32768 accepted; fill used 30088 prompt tokens (not silently reduced).

### 6.4 ~60 k fill under `--context 65536` — **FAILED**

- Tokenize: **59 987** tokens OK.
- Chat: server closed connection after ~68 s.
- Logs: repeated `ggml_cuda_alloc_reclaiming: … allocation 28985.64 MiB OOM`; `graph_reserve: failed to allocate compute buffers` for `ubatch=56064`; CPU sink abort → process death.
- Root cause: InferSSD launch sets **`-b`/`-ub` = context**. Near-full-context prefill tries a ~29 GiB compute reservation on top of dense GPU buffers + prod worker reserve (`vram.reserve_mib=1024` for co-resident `llama-hip-qwen3-8-27b`) → hard failure.
- Earlier session reached `n_tokens=58795` progress ≈0.9999 before a later abort/restart cycle; **stable 65k filled integrity was not achieved**.

### 6.5 Host samples (representative)

- GTT total ~61.3 GiB; during heavy InferSSD work GTT used climbed into the tens of GiB; GPU busy reached 100% during prefill.
- InferSSD cgroup swap.max=0 observed; host SwapFree could still hit ~0 from other mmap/pressure (not InferSSD cgroup swap).

---

## 7. Comparison vs installed backend

| Dimension | Production `llama-hip-qwen3-8-27b` | InferSSD eval |
|-----------|-----------------------------------|---------------|
| Model | Qwen3.8-**27B** UD-Q4_K_M | Qwen3.8-**Flash-Next 177B** UD-IQ1_S (`qwen4exp`) |
| Same-model compare | **Not possible** — prod image/service does not host Flash Next; arch differs | — |
| Bind | `10.0.8.6:8101` (API key) | `127.0.0.1:8192` |
| Short “pong” | ~0.9 s wall; ~12.7 decode tok/s (8 tok) | Cold tens–hundreds of seconds; warm tiny-prompt decode ~15–27 tok/s |
| Stable filled integrity | Prior MS-S1 memory qual: dense models through large ctx on llama.cpp | **Pass at ~8k (65k slot) and ~30k (32k slot)**; **fail ~60k (65k slot)** |
| Peak GPU weight residency | Full 27B quant on GPU path | ~3.6 GiB dense GPU + SSD/CPU experts |
| Failure mode | (not stressed here) | **Hard abort** on large ubatch OOM |

Headline tok/s alone is misleading: InferSSD’s value is **model-size envelope** (177B MoE on SSD), not beating llama.cpp decode on the production 27B.

---

## 8. Conclusion

**Keep InferSSD experimental.**

Qualifies as a promising SSD-MoE research path on MS-S1:

- Pinned `261122.341` / `4cb86d2…` builds for `gfx1151` with `GGML_HIP_NO_VMM`.
- Runtime proves **ROCm0 / gfx1151**, not Vulkan.
- Flash Next UD-IQ1_S loads; integrity holds through **~30k** tokens.
- KV grows in **8192-token** multiples as documented.

Does **not** clear promotion:

- README still frames Linux ROCm as in progress; strategy notes GPU link probe still **partial**.
- Launch policy `-b/-ub = n_ctx` makes near-65k prefill **unstable** (OOM/abort); follow-up shows failure by ~50k **even with production stopped** (`vram.reserve_mib=0`). Stable filled integrity ≈ **48k** on this host.
- Expert path is hybrid SSD/CPU + GPU; cold prefill can be very slow.
- No same-model head-to-head with production llama.cpp.

**Cleanup performed (Ansible):** stopped InferSSD eval listener/scopes; port 8192 free. **Preserved** release tree, models (not disposable), runs/state evidence under `/var/lib/local-ai/inferssd-eval/`. Production llama service remained active.

---

## 8b. Follow-up: large fills without production co-resident (2026-11-23T21:34Z)

**Question:** Was the ~60k OOM caused by sharing the GPU with `llama-hip-qwen3-8-27b`, or by InferSSD’s `-b/-ub = n_ctx` launch policy?

**Method (Ansible):** temporarily stop production llama → start InferSSD `--context 65536` on `127.0.0.1:8192` → integrity fill → stop InferSSD → **restore production** (verified listen on `:8101`).

| Target tokens | Prod | Result | Notes |
|---------------|------|--------|-------|
| ~55057 | stopped | **FAIL** (~56 s) | OOM ~24883 MiB; `ubatch≈48128`; `vram.reserve_mib=0` |
| ~40088 | stopped | **PASS** | integrity all true; prefill ~174 tok/s; decode ~9.1 tok/s |
| ~48088 | stopped | **PASS** | integrity all true; prefill ~155 tok/s; decode ~8.4 tok/s |
| ~50000+ | stopped | **FAIL** | connection closed / graph reserve OOM (same class) |
| ~52000+ | stopped | **FAIL** | same |

**Findings:**

1. Co-resident production is **not** the root cause: with `vram.reserve_mib=0` and prod down, ~55k still OOMs.
2. Under default InferSSD launch (`-c/-b/-ub = 65536`), **stable filled integrity on this host is about 48k tokens**, failing by ~50k.
3. Slot `n_ctx=65536` still loads (KV 1536 MiB accepted); the limiter is **prefill compute-buffer / ubatch reservation**, not the KV allocation itself.
4. Production was restored after each follow-up (`PROD_LISTEN_OK`, service `active`).

Scripts: `playbooks/qualification/files/inferssd_followup_60k_noprod.sh`; remote evidence under `/var/lib/local-ai/inferssd-eval/runs/followup-60k-noprod/`; logs `37-`…`43-followup-*.txt`.

---

## 9. Artifact index (this stamp)

- `00-pin.txt`, `04-model-sha256.txt`, `04-model-download.json`, `03-engine-resources.json`
- `measure_calibrated_8k.json`, `measure_calibrated_60k.json`, `measure_30k.json`
- `kv_8192.txt`, `kv_16384.txt`, `kv_32768.txt`, `prod_llama_short.json`
- Build/serve logs: `03-cmake-build2.log`, `08-serve-start.txt` … `36-final-fetches.txt`
- Remote evidence also under `/var/lib/local-ai/inferssd-eval/runs/` and `…/state/runs/`
