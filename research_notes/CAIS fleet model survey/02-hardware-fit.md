# Hardware fit — llama.cpp on Arc Pro B65 (SYCL) vs Strix Halo gfx1151 (HIP/ROCm)

**Date:** 2026-11-22  
**Scope:** Practical GGUF / quant / context ceilings for CAIS fleet model selection.  
**Hosts:**

| Host | GPU / APU | Memory model | llama.cpp backend | Topology |
|------|-----------|--------------|-------------------|----------|
| `ai-5820-01` (and dual-B65 peers) | 2× Intel Arc Pro B65 32 GB GDDR6 | Discrete VRAM per card (~32 GiB usable each) | SYCL (Level Zero) | Historically / currently **two independent workers, one GPU each** (no TP across cards) |
| `ai-ms-s1-max-01` | AMD Ryzen AI MAX+ 395 / Radeon 8060S (`gfx1151`, RDNA 3.5) | Unified LPDDR5X ~122 GiB installed; GPU sees **GTT-mapped** system RAM (default ~50%; raiseable) | HIP/ROCm (Vulkan often used as correctness/perf fallback) | Single APU pool; production HIP worker: Coder-30B Q8_0, `-c 65536 -np 1` |

Fleet anchors (already running):

- 5820 worker1: `Qwen3.6-35B-A3B` UD-Q4_K_M, `-c 65536` SYCL  
- 5820 worker2: `Qwen3.8-Flash-Next` IQ1_M multi-part, `-c 65536` SYCL + lazy/cache-ram  
- MS-S1: `Qwen3-Coder-30B-A3B` Q8_0 HIP, `-c 65536 -np 1`

---

## 1. Memory rules of thumb (weights + KV, single slot)

### Weight footprint (order of magnitude)

| Class | Typical Q4_K_M file | Typical Q8_0 file | Notes |
|-------|--------------------|-------------------|-------|
| Dense ~8–14B | ~5–9 GB | ~9–15 GB | Easy on both hosts |
| Dense ~24–32B | ~14–20 GB | ~25–32 GB | B65: Q4 + long ctx OK; Q8 + 65k often tight |
| MoE ~30B total / ~3B active | ~16–19 GB | ~30–35 GB | Decode cost tracks **active** params; weights still occupy VRAM/GTT |
| MoE ~120B / ~5B active (gpt-oss) | MXFP4 ~63 GB | — | Strix only at comfortable headroom |
| Dense 70B | ~40–43 GB | ~70+ GB | Strix Q4 possible but bandwidth-bound; B65 no |
| Flash / giant MoE (DeepSeek-V4-Flash, GLM-5.3-Flash) | IQ1–IQ2 ~60–101 GB | — | Strix alone, often “runs alone” |

### KV cache (full-attention GQA layers)

Closed form used by llama.cpp discussions ([#10068](https://github.com/ggml-org/llama.cpp/discussions/10068)):

```text
KV_bytes ≈ n_ctx × n_layer × n_kv_head × (key_len + value_len) × bytes_per_elem
```

Element sizes: `f16` = 2.0, `q8_0` = 1.0625, `q4_0` = 0.5625 bytes/value.

Published worked examples ([llmhardware.io KV guide](https://llmhardware.io/guides/kv-cache-quantization-ollama-llama-cpp)):

| Model (GQA) | 32k f16 | 32k q8_0 | 128k f16 | 128k q8_0 |
|-------------|---------|----------|----------|-----------|
| Qwen3-30B-A3B (48L, 4 KV heads) | ~3.2 GB | ~1.6 GB | ~12.9 GB | ~6.4 GB |
| Qwen3-32B dense (64L, 8 KV heads) | ~8.6 GB | ~4.3 GB | ~34.4 GB | ~17.2 GB |

**65k single-slot rule of thumb** (≈ 2× the 32k column; ignore SWA/MLA compression):

| Architecture | 65k f16 KV | 65k q8_0 KV | 65k q4_0 KV |
|--------------|------------|-------------|-------------|
| MoE ~30B-A3B class | ~6–7 GB | ~3–3.5 GB | ~1.5–2 GB |
| Dense ~27–32B GQA | ~16–18 GB | ~8–9 GB | ~4–5 GB |
| Dense ~70B GQA | often 20+ GB f16 | ~10–12 GB | ~5–6 GB |

**Bends the formula:**

- **SWA / hybrid** (Gemma 2/3/4 windows, gpt-oss sliding layers): full `n_ctx` is not allocated on every layer unless `--swa-full`.
- **MLA** (DeepSeek family): latent cache ≪ GQA; do not use the GQA table.
- **Compute buffers** scale with `-ub` / `-b`, not with KV. On B65, raising `-ub` 512→2048 added ~0.5–0.7 GiB server VRAM in published runs.
- **Agent / tool overhead:** tool JSON + system scaffolding burns context tokens (effective fill rate), not a separate VRAM line — but multi-turn agents + reasoning budgets push toward the advertised `-c` ceiling fast. Checkpoint pools (`--ctx-checkpoints`) add RAM. Parallel slots (`-np N`) split `n_ctx` per slot.

### Practical “fits” budget

```text
need ≈ weights + KV(n_ctx, cache_type) + compute(~0.5–3 GB) + backend scratch
       + OS/driver margin
```

| Host | Comfortable working set | Tight | Hard stop |
|------|-------------------------|-------|-----------|
| B65 32 GB (one worker) | ≤ ~22–24 GB total @ 32–65k | 24–30 GB | > ~30–31 GB device alloc |
| Strix Halo ~122 GB (GTT raised ~90–100 GB) | ≤ ~70–80 GB with OS headroom | 85–105 GB “runs alone” | > usable GTT / total RAM (mmap + GTT double-count risk) |

AMD guidance: keep BIOS VRAM carve-out small (~0.5 GB) and raise TTM/GTT (`amd-ttm`); default GTT ≈ 50% of system RAM ([ROCm Strix Halo optimization](https://rocm.docs.amd.com/en/docs-7.2.0/how-to/system-optimization/strixhalo.html), [Automater Strix llama.cpp setup](https://automater.ai/intel/strix-halo-llama-cpp-rocm-vulkan-setup/)). Large GGUFs often need `--no-mmap` so weight pages do not compete with GTT mappings in the same 128 GB pool ([halo-box/strix-llama.cpp](https://github.com/halo-box/strix-llama.cpp), fleet bake-off notes).

---

## 2. Arc Pro B65 32 GB (SYCL) — ceilings

### Measured / fleet evidence

- Community B65 article (Oct 2026): three ~Q4 27–31B denselike GGUFs at **32k**, SYCL FA on, `-ub 2048`: server VRAM **~16.8–21 GB** (Qwen3.8-27B ~18.1 GB, Muse ~16.8 GB, Gemma-4-31B ~20.9 GB @ ub512). Prefill strongly favors SYCL+FA over Vulkan on this card. Source: [HF blog — Arc Pro B65 settings](https://huggingface.co/blog/snowopsdev/intel-arc-pro-b65-the-settings-that-matter).
- Fleet: **35B-A3B MoE Q4** and **Flash-Next IQ1_M** both advertised at **65k** on separate GPUs — proves MoE + aggressive quant can take the full context envelope when KV is cheap and/or layers are lazy.
- Dual-GPU = **two replicas / two models**, not one 64 GB model. Inventory comment: “no tensor parallelism: two independent TP=1 workers, one per GPU.”

### Practical GGUF size / quant ceilings (single GPU, agent-ish KV)

Assume 1 slot, flash-attn on, quantized KV (`q8_0` preferred for SYCL XMX FA path on Xe2 — see [llama.cpp SYCL.md](https://github.com/ggml-org/llama.cpp/blob/HEAD/docs/backend/SYCL.md) `GGML_SYCL_FA_DPAS`).

| Context | Dense GQA | MoE (~3B active) | Notes |
|---------|-----------|------------------|-------|
| 32k | Q4 ≤ ~27–31B **comfort**; Q5/Q6 24B OK; Q8 ~24B **tight** | Q4–Q8 30–35B-A3B **comfort** | Matches B65 blog + Devstral-24B Q8@~56k community VRAM tables |
| 65k | Q4 ≤ ~22–27B **tight**; 31B dense Q4 often **tight/no** with f16 KV | Q4 30–35B-A3B **fits** (fleet); Q8 30B-A3B **tight** (~30 GB weights alone) | Prefer `q8_0`/`q4_0` KV; keep `-np 1` |
| Tool/agent | Budget **extra 10–20%** context fill + avoid `-np>1` | Same; MoE still wins on decode bandwidth | Reasoning budgets eat generation tokens, not weights |

**Two-worker pattern:** size each card independently. Do not assume peer GPU VRAM is available to a single process.

---

## 3. Strix Halo gfx1151 — MoE vs dense (community evidence)

Generation on this APU is **memory-bandwidth bound**: tok/s tracks bytes touched per token (active params × element size), not the marketing parameter count ([huppiflupp/strix-halo-llm-speeds](https://github.com/huppiflupp/strix-halo-llm-speeds)).

### Strong evidence (MoE)

| Model class | Quant / size | Backend | Observed | Source |
|-------------|--------------|---------|----------|--------|
| Qwen3-30B-A3B / Coder-30B | Q4 ~17 GB; Q8 ~32 GB | HIP + hipBLASLt; Vulkan | ~58–94 tg; fleet HIP Q8 @ 65k | [bkpaine1/halo-llamacpp](https://github.com/bkpaine1/halo-llamacpp), [lhl/strix-halo-testing](https://github.com/lhl/strix-halo-testing/blob/main/llm-bench/README.md), fleet inventory |
| gpt-oss-20B | MXFP4 ~11 GB | HIP/Vulkan | ~73 tg | halo-llamacpp |
| gpt-oss-120B | MXFP4 ~63 GB | Vulkan (often) | ~34–54 tg; ~64 GB mem | strix-halo-testing, speeds corpus |
| Gemma-4-26B-A4B (MoE) | QAT Q4 ~14 GB | Vulkan | ~66 tg; strong tool scores in one lab | speeds corpus |
| DeepSeek-V4-Flash | IQ1–IQ2 ~62–87 GB | Vulkan / Gufo ROCm | ~12–35 tg depending on quant+draft; fused HC ops help Vulkan | speeds corpus, [llama.cpp #26578](https://github.com/ggml-org/llama.cpp/pull/26578) |
| GLM-5.3-Flash | ~101 GB IQ2-class | Vulkan + patches | ~20–31 tg; needs FA off / MLA care; “runs alone” | speeds corpus |

### Dense (fits, but slow)

| Model class | Notes |
|-------------|-------|
| Gemma-3/4 dense 12–31B | Fits easily; ~8–26 tg without draft; MTP can roughly double | speeds / lhl bench (~11 tg Gemma-3-27B HIP) |
| Devstral Small 24B | Comfortable Q4–Q8; community Strix configs use Q8_K_XL @ 32k | [carlosroman gist](https://gist.github.com/carlosroman/4943cd2ab4a9e81fe7f40905e4290521), VRAM calculators |
| Devstral-2 123B | Q4/IQ4 fits unified memory (~70–90 GB class); dense decode slow; used with draft models in Reddit reports | r/LocalLLaMA Strix impressions |
| Llama-3.3-70B Q4 (~42 GB) | Fits idle box with GTT headroom; concurrent services can thrash (documented kill after swap thrash) | halo-llamacpp bench note |

**Takeaway:** Prefer **sparse / MoE** for interactive agents on Strix; reserve dense mid-size for quality niches (writing, Devstral coding) where 8–15 tg is acceptable.

---

## 4. Known broken or weak families

### Intel SYCL (Arc B-series / Xe2)

| Issue | Family / symptom | Severity | Mitigation / status |
|-------|------------------|----------|---------------------|
| MoE `MUL_MAT_ID` prefill numerical fail → garbage | MoE on B70 (also seen in local B65 `test-backend-ops` abort on q4_K) | High when present | Prefer current SYCL builds; Vulkan cross-check; fleet pinned research image with `GGML_SYCL_ENABLE_XMX_ESIMD=0` | [#25455](https://github.com/ggml-org/llama.cpp/issues/25455), local sycl-optimization evidence |
| Gemma-4 **dense** large-prompt garble (persists after request) | Gemma-4 12B/31B dense on B70 SYCL | High for long agent prompts | MoE Gemma-4-26B-A4B reported healthier in same thread; validate before promoting dense Gemma | [#26206](https://github.com/ggml-org/llama.cpp/issues/26206) |
| Q5_K **MoE** multi-turn gibberish | Gemma-4 MoE Q5_K | Medium | Prefer Q4_K / Q6_K MoE quants on SYCL | comment on #25455 |
| GLM-5.x expert GPU offload | `UR_RESULT_ERROR_OUT_OF_HOST_MEMORY` staging experts | High for giant GLM | Keep experts CPU or don’t target B65 | [#25812](https://github.com/ggml-org/llama.cpp/issues/25812) |
| `SYCL_CACHE_PERSISTENT=1` | Xe2 JIT SIGSEGV | Ops | Force `=0` on Battlemage | fleet B70 knowledge / snailium notes |
| Long-ctx FA watchdog | DEVICE_LOST on deep KV | Medium | `GGML_SYCL_FA_ONEDNN_MAX_KV` near failure depth | SYCL.md |

**Not “broken” on fleet SYCL:** Qwen3 MoE (3.6 35B-A3B) and Flash-Next-class IQ quants are production-serving — still re-validate after driver/IGC bumps (e.g. [#32399](https://github.com/ggml-org/llama.cpp/issues/32399) MoE PP regression after Dockerfile pin bump).

### AMD HIP / ROCm on gfx1151

| Issue | Family / symptom | Severity | Mitigation |
|-------|------------------|----------|------------|
| Dense **Llama** word-salad on HIP; Vulkan OK | `llama` arch, all depths tested | Critical for Llama-on-HIP | Serve Llama on **Vulkan** (or CPU) until fixed | [#27579](https://github.com/ggml-org/llama.cpp/issues/27579) |
| Dense **Qwen3.8 / qwen35** OK shallow; fails ~29k+ with large tool arrays on HIP | Confident wrong tool lists / empty finish | High for agent+HIP | Vulkan for deep tooly dense Qwen; or keep MoE | same issue |
| MoE example in #27579 (Ling flash) | Passed HIP where dense failed | — | MoE path (`mul_mat_id`) may be safer on current HIP — **one datapoint** |
| Batched / async corruption | Wrong output vs Vulkan | High | `HIP_LAUNCH_BLOCKING=1` (perf cost); `--no-mmap` | [halo-box README](https://github.com/halo-box/strix-llama.cpp) |
| rocWMMA FA | Guidance flipped: once “use it”; later “slower at depth on upstream” | Perf | Follow current [strixhalo.wiki ROCm page](https://strixhalo.wiki/AI/llamacpp-with-ROCm/); always set `ROCBLAS_USE_HIPBLASLT=1` for PP | wiki + halo-llamacpp |
| DeepSeek-V4 on ROCm llama.cpp | Vulkan sometimes **faster** than HIP | Perf | Prefer Vulkan or specialized engines (Gufo / Lucebox) for Flash | fleet bake-off memory, speeds corpus |
| GPU hangs | Occasional ROCm hangs | Ops | Track [ROCm#5151](https://github.com/ROCm/ROCm/issues/5151) | wiki |

Vulkan is not universally “correct forever” (community “GGGG” reports exist), but for **dense Llama / deep tooly Qwen35** it is currently the safer gfx1151 backend.

---

## 5. Fit tiers by candidate class × host

Legend: **fits_comfortably** / **fits_tight** / **does_not_fit**  
Assumptions: single slot; B65 = one 32 GB card; Strix = ~122 GB box with GTT raised (~90–100 GB usable); agent workloads want **32k–65k** usable context unless noted.

| Candidate class (examples) | Arc Pro B65 32 GB SYCL | Strix Halo gfx1151 HIP/Vulkan |
|----------------------------|------------------------|-------------------------------|
| Small dense ≤14B (Llama-3.1-8B, Qwen3-8B, DeepSeek-Qwen distill 8B) | **fits_comfortably** @ 65k Q4–Q8 | **fits_comfortably** @ 65k+ (HIP: avoid Llama until #27579 cleared — use Vulkan) |
| Devstral Small ~24B dense | **fits_comfortably** Q4 @ 65k; **fits_tight** Q8 @ 32–56k | **fits_comfortably** Q4–Q8 @ 65k (decode ~8–15 tg) |
| Dense coding/chat ~27–32B (Qwen3.8-27B, Gemma-4-31B dense) | **fits_comfortably** Q4 @ 32k; **fits_tight** Q4 @ 65k; Q8 **does_not_fit** with long ctx | **fits_comfortably** Q4–Q8 weights; quality OK; speed **dense-slow**; HIP deep+tools **risky** for Qwen35 |
| MoE ~30–35B / ~3B active (Qwen3-Coder-30B, Qwen3.6-35B-A3B, Gemma-4-26B-A4B) | **fits_comfortably** Q4 @ 65k (fleet); Q8 **fits_tight** @ 32–65k | **fits_comfortably** Q4–Q8 @ 65k (fleet Q8); best interactive class |
| gpt-oss-20B MXFP4 | **fits_comfortably** @ 65k | **fits_comfortably** @ 65k |
| gpt-oss-120B MXFP4 (~63 GB) | **does_not_fit** | **fits_comfortably** alone; **fits_tight** with other heavy services |
| Llama-3.3-70B dense Q4 (~42 GB) | **does_not_fit** | **fits_tight** idle + `--no-mmap`; concurrent services → thrash |
| Devstral-2 ~123B dense Q4/IQ4 | **does_not_fit** | **fits_tight** (~70–90 GB); expect low tg without draft |
| DeepSeek-V4-Flash / distill flash quants (~60–90 GB) | **does_not_fit** | **fits_tight** (often sole tenant); MLA/FA quirks; Vulkan often preferred |
| GLM “small/flash” ~100 GB IQ2 (GLM-5.3-Flash) | **does_not_fit** | **fits_tight** sole tenant + patches; FA-off / MLA care |
| GLM-5.2-class 400 GB+ / Kimi-K2 / 235B Q4 | **does_not_fit** | **does_not_fit** (or NVMe offload novelty only, ≪ usable tg) |

### Dual-B65 note

Two workers ⇒ you can run **two** `fits_comfortably`/`fits_tight` models concurrently (e.g. MoE lead + Flash-Next deep), not one model that needs 48–64 GB contiguous.

---

## 6. Selection implications (non-prescriptive)

1. **B65 envelope is “Q4 mid-30s MoE @ 65k” or “Q4 ~27B dense @ 32k”**, not “anything ≤32 GB file.” Dense KV at 65k is the usual surprise.
2. **Strix envelope is “MoE and MXFP4 giants”**; dense quality models fit but are second-class for interactive latency unless drafted.
3. **Backend correctness ≠ memory fit:** Llama can *fit* Strix HIP memory and still be unusable on HIP; Gemma dense can *fit* B65 and still garble on long SYCL prompts.
4. Re-bench after ROCm/IGC bumps; several regressions above are driver/compiler coupled.

---

## Sources

### Fleet / local
- `inventory/production/host_vars/ai-5820-01.yml` — dual SYCL workers, models, `-c 65536`
- `inventory/production/host_vars/ai-ms-s1-max-01.yml` — HIP Coder-30B Q8_0, `-c 65536 -np 1`
- `profiles/hardware/d5820_dual_b65.yml`, `profiles/hardware/ms_s1_max_strix_halo.yml`
- `docs/commissioning.md` — dual-B65 aggregate vs per-device memory; MS-S1 Phase 3 HIP winner
- `research/sycl-optimization/` — B65 `MUL_MAT_ID` / FA evidence

### Strix Halo / ROCm
- [AMD ROCm — Strix Halo system optimization (GART/GTT, amd-ttm)](https://rocm.docs.amd.com/en/docs-7.2.0/how-to/system-optimization/strixhalo.html)
- [strixhalo.wiki — llama.cpp with ROCm](https://strixhalo.wiki/AI/llamacpp-with-ROCm/)
- [Automater — Strix Halo llama.cpp GTT / ROCm / Vulkan](https://automater.ai/intel/strix-halo-llama-cpp-rocm-vulkan-setup/)
- [halo-box/strix-llama.cpp](https://github.com/halo-box/strix-llama.cpp) — GTT, `HIP_LAUNCH_BLOCKING`, `--no-mmap`
- [lhl/strix-halo-testing llm-bench](https://github.com/lhl/strix-halo-testing/blob/main/llm-bench/README.md)
- [bkpaine1/halo-llamacpp](https://github.com/bkpaine1/halo-llamacpp) — HIP benches incl. gpt-oss-20B, 30B-A3B, 70B thrash note
- [huppiflupp/strix-halo-llm-speeds](https://github.com/huppiflupp/strix-halo-llm-speeds) — broad model corpus (gpt-oss-120B, Gemma MoE/dense, DeepSeek-V4-Flash, GLM-5.3-Flash)
- [llama.cpp #27579](https://github.com/ggml-org/llama.cpp/issues/27579) — HIP dense Llama / deep Qwen35 corruption vs Vulkan
- [llama.cpp #26578](https://github.com/ggml-org/llama.cpp/pull/26578) — DeepSeek-V4 HC fused ops on Vulkan/gfx1151

### Intel SYCL / B65
- [HF — Arc Pro B65 SYCL vs Vulkan, 30B-class @ 32k VRAM](https://huggingface.co/blog/snowopsdev/intel-arc-pro-b65-the-settings-that-matter)
- [llama.cpp docs/backend/SYCL.md](https://github.com/ggml-org/llama.cpp/blob/HEAD/docs/backend/SYCL.md)
- [llama.cpp #25455](https://github.com/ggml-org/llama.cpp/issues/25455) — SYCL MoE MUL_MAT_ID wrong results
- [llama.cpp #26206](https://github.com/ggml-org/llama.cpp/issues/26206) — Gemma-4 dense long-prompt garble on B70 SYCL
- [llama.cpp #25812](https://github.com/ggml-org/llama.cpp/issues/25812) — GLM MoE expert offload host alloc failure
- [Intel Arc Pro B-Series memory table](https://dgpu-docs.intel.com/overview/architecture/gpu-architecture.html) — B65 = 32 GB

### KV math
- [llama.cpp discussion #10068](https://github.com/ggml-org/llama.cpp/discussions/10068) — KV closed form
- [KV cache quantization guide (worked Qwen3 tables)](https://llmhardware.io/guides/kv-cache-quantization-ollama-llama-cpp)
- [Discussion #28434](https://github.com/ggml-org/llama.cpp/discussions/28434) — SWA / MLA / hybrid caveats (`fitllm`)
