# MS-S1 Vulkan/RADV vs HIP vs Gufo — Qwen3.8-27B (2026-12-05)

Status: **measured; Gufo stays the production engine.** The local Vulkan build works, but the guide's
"Vulkan wins decode 12-28%" does not reproduce on this dense 27B model. Vulkan only edges HIP; Gufo is
about 2x decode at production depth.

## Setup

- Host: `ai-ms-s1-max-01`, Ryzen AI MAX+ 395 (gfx1151), 128 GB, GTT 61.3 GiB (baseline; no amdgpu params).
- Model: `Qwen3.8-27B-UD-Q4_K_M` (qwen35 architecture), same GGUF for all three engines.
- Harness: `research/capability-mix/harness/engine_bench.py`, thinking off, greedy, cold prompts, 64 tokens out.
- Vulkan: locally built `localhost/llama-vulkan:b12464` (digest `sha256:9e00b761…`) from revision
  `d3c3e242` with `-DGGML_VULKAN=ON`, i.e. the **same llama.cpp build as the HIP engine**, so the
  Vulkan-vs-HIP rows differ only in the backend. RADV GFX1151, `-ngl 99 -fa on -np 1`.
- HIP and Gufo rows are the recorded 2026-12-05 bake-off (`research/capability-mix/evidence/20261205T055900Z/REPORT.md`),
  same harness, same model. Gufo 1k/16k were re-run today to confirm conditions (483/30.0 and 608/28.4).

## Results (prefill tok/s / decode tok/s / TTFT s)

| depth | HIP | Vulkan | Gufo + DFlash2 |
|---|---|---|---|
| ~1k | **395 / 12.9 / 2.6** | 334 / 12.9 / 3.0 | 455 / 28.0 / 2.2 |
| ~16k | 376 / 12.3 / 41.6 | **396 / 12.6 / 39.5** | 627 / 28.9 / 25.0 |
| ~45k | 307 / 11.2 / 143.3 | **340 / 11.3 / 129.4** | 536 / 25.2 / 82.1 |
| ~65k | 273 / 10.5 / 232.3 | **314 / 10.7 / 202.1** | 505 / 21.6 / 125.7 |

Vulkan vs HIP:

| depth | prefill | decode | TTFT |
|---|---|---|---|
| 1k | -15% | 0% | +15% (worse) |
| 16k | +5% | +2.4% | -5% |
| 45k | +11% | +1% | -10% |
| 65k | +15% | +1.9% | -13% |

Gufo vs Vulkan at 65k: **+61% prefill, +102% decode, -38% TTFT**. Gufo wins at every measured depth.

## Interpretation

- **The guide's decode claim is model-shape dependent.** Its 12-28% decode advantage was measured on
  MoE rows (Qwen3.6 35B-A3B, Qwen3-Coder 30B-A3B, Qwen3-Next 80B-A3B). This host serves a **dense 27B**,
  where Vulkan and HIP decode are within 2%. Do not carry the MoE rule over to dense models.
- Vulkan's prefill advantage **grows with context** (up to +15% at 65k) and its TTFT tracks it. It is the
  better backend if this host ever moves off Gufo to llama.cpp at long context.
- The production decision is unchanged: Gufo's DFlash2 speculative path is ~2x Vulkan/HIP decode at
  45-65k, which is the depth the agent workload uses.

## Build notes (for reproducibility)

- The stock `ghcr.io/ggml-org/llama.cpp:server-vulkan` tags stop at b5350 and cannot load `qwen35`;
  the local build at b12464 is required. See `Dockerfile.vulkan` and `build.sh`.
- `-fa` takes a value (`-fa on`) in b12464. The stock b5350 build treated `-fa` as a boolean; do not
  copy flags across those builds.
- `--group-add keep-groups` is load-bearing: without it ggml silently falls back to llvmpipe (CPU).

## Raw evidence

`evidence/20261205T164309Z/` holds the raw JSONL for each depth (`raw-1000`, `raw-16000`, `raw-45000`,
`raw-65000`), the empty stderr files, `thermal.txt` (GPU temp before/after each run; peak 68 °C) and
`metadata.txt` (kernel, cmdline, GTT total, harness sha256, image digest and the exact systemd ExecStart).
A second full pass reproduced the first within noise (1k 332→334, 16k 395→396, 45k 340/11.4→340/11.3,
65k 314/10.7→314/10.7).

See also: `2026-12-05-ms-s1-coder30b-moe.md` — the same harness on Qwen3-Coder-30B-A3B Q8 shows the MoE
is 2-3x faster at 1k-16k but converges with Gufo by 65k.
