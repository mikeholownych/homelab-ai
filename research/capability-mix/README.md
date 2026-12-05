# Capability mix campaign (lead + rocm)

Spec: `docs/superpowers/specs/2026-11-22-lead-rocm-capability-mix-design.md`

## Tracks
- **Track L (5820):** lead bake-off — smoke → orchestration probe → `coding.routine` → grant → cut over
- **Track R (MS-S1):** R-text primary + R-ocr + R-img bolt-ons (parallel; coding CAIS not required for R-text)

## Engine re-evaluation (proposed 2026-12-05)
- `l-vllm-int4-retest.md` — Track L, GPU 0: upstream vLLM XPU + INT4 + MTP-3 vs the deployed llama.cpp SYCL
  on the dense 27B. The retirement evidence was vLLM 0.9.x + AWQ-4bit **MoE**, a different path.
- `l-flashnext-engine-gap.md` — Track L, GPU 1: is the IQ1_M prefill gap a missing reorder kernel, and is a
  Strata pack even available? G0 can close it without touching the host.

Both are proposals: no host, inventory or gateway change until the operator authorizes a window.

## Kill criteria
- Lead candidate: SYCL OOM / tools broken / orchestration probe clear loss vs baseline / engx not grantable
- R-text: HIP/Vulkan load failure or tools unusable at 32k+
- R-ocr / R-img: fixture failure after two stack attempts → document and defer that bolt-on only

## Evidence
Write under `research/capability-mix/evidence/<UTC>/`.