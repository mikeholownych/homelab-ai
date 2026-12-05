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

## Results (2026-12-05, authorized test window)
Full report: `evidence/20261205T055900Z/REPORT.md`.
- **MS-S1:** Gufo (MIT) with the existing UD-Q4_K_M + DFlash2 is the pick: 1.85× prefill / 2.0–2.1×
  decode at 45–65k, 11/11 quality. Halogen is fastest at short context and slightly faster prefill,
  but slower at agent depth and closed-source.
- **5820 GPU 0:** vLLM XPU 0.34 + RedHat INT4 + MTP-3 (`--tool-call-parser qwen3_coder`): 3.5× decode
  and 1.08× prefill at 45k, 11/11.
- **5820 GPU 1:** Strata 0.2.27 from the deployed IQ1_M files: 6.0× prefill / 2.7× decode at 45k,
  11/11; adoption needs a gateway engine adapter.

## Kill criteria
- Lead candidate: SYCL OOM / tools broken / orchestration probe clear loss vs baseline / engx not grantable
- R-text: HIP/Vulkan load failure or tools unusable at 32k+
- R-ocr / R-img: fixture failure after two stack attempts → document and defer that bolt-on only

## Evidence
Write under `research/capability-mix/evidence/<UTC>/`.