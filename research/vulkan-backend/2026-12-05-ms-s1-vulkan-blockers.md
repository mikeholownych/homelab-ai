# MS-S1 Vulkan/RADV backend A/B — blocked on model-architecture support (2026-12-05)

Status: **resolved 2026-12-05** — a local Vulkan build at b12464 was compiled and measured. See
`2026-12-05-ms-s1-vulkan-results.md`. Outcome: Vulkan edges HIP by 2-15% at long context but Gufo stays
~2x faster on decode, so production remains on Gufo. The original blocker note is kept below for the record.

## Why the experiment exists

`BACKEND_CROSSOVER.md` (strix-halo-guide) reports Vulkan/RADV beating ROCm/HIP by 12-28% on decode for
Qwen 30B/35B/80B GGUF rows, while HIP wins long-prompt prefill by 22-33%. `ai-ms-s1-max-01` had only ever
been measured on HIP and then Gufo, never Vulkan, so the bake-off never included the guide's best decode
candidate. The candidate worker is `llama_cpp_vulkan_workers.qwen3_8_27b_vulkan` (port 8111).

## Verified on the host (non-interrupting)

- `ghcr.io/ggml-org/llama.cpp:server-vulkan` bundles Ubuntu 26.04 `mesa-vulkan-drivers` (RADV 26.2.4);
  no host ICD mount is needed.
- With `--device /dev/dri --group-add keep-groups`, the image enumerates:

  ```
  0 = AMD Radeon Graphics (RADV GFX1151) | uma: 1 | fp16: 1 | warp size: 64 | matrix cores: KHR_coopmat
      42219 MiB free (Gufo still running, GTT total 61.3 GiB)
  ```

- **`--group-add keep-groups` is load-bearing.** Without it the container cannot open the render node and
  ggml silently falls back to `llvmpipe` (CPU) while still printing "Found 1 Vulkan devices". A benchmark
  could therefore measure the CPU and look plausible. `llama_cpp_vulkan_require_gpu` now fails closed.

## Blockers found during the cutover attempt

1. **`-fa on` is invalid in current builds.** `-fa/--flash-attn` is a boolean flag; `"on"` becomes a stray
   positional and the server exits with `error: invalid argument: on`. The candidate now uses `-fa`.
   (The deployed HIP image is older and still accepts `-fa on`.)
2. **Stock Vulkan images predate `qwen35`.** Qwen3.8-27B UD-Q4_K_M declares
   `general.architecture = qwen35`. Both published pins tried
   (`server-vulkan-b4731`, `server-vulkan-b5350`, the newest tagged Vulkan build) exit with:

   ```
   llama_model_load: error loading model: error loading model architecture: unknown model architecture: 'qwen35'
   ```

   The working HIP engine on this host is **b12464** (image maintainer `dl.mlsedevops@amd.com`, revision
   `d3c3e242`, digest `sha256:9c44da4d...`), i.e. ~7000 builds newer than the newest stock Vulkan tag.

## Ways forward

1. **Build Vulkan from a supported revision.** Compile llama.cpp >= b12464 with `-DGGML_VULKAN=ON`
   (needs `libvulkan-dev`, `glslc`, `spirv-headers`) and pin the resulting image by digest. This keeps the
   production model (Qwen3.8-27B).
2. **Run the backend A/B on a supported model.** The guide's crossover table used Qwen3.6-35B-A3B and
   Qwen3-Coder-30B, both of which b5350 supports. This answers "does Vulkan beat HIP on this host" but not
   for the production model.
3. **Ask the AMD image maintainer for a Vulkan variant at b12464** (the HIP image already ships that build).

## State restored

- `llama-vulkan-qwen3-8-27b.service` stopped, disabled, unit file removed; failed state reset.
- `aihost-gufo-worker.service` started; `/v1/models` serves `Qwen3.8-27B-UD-Q4_K_M` on 10.0.8.6:8101.
- Gateway `/health`: `status=healthy`, `can_route=true`, 1/1 worker healthy.

## Measured evidence

No performance numbers were produced. The only measured artifacts are the device enumeration, the two
container errors above, and the image labels/digests. Harness for a future run:
`research/capability-mix/harness/engine_bench.py` (thinking off, greedy, cold prompts, 64 tokens out), which
is the same harness behind the recorded HIP/Gufo/Halogen table.
