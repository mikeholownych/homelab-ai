# CAIS Fleet Model Survey — Open-Weight Coding / Agent Landscape (Nov 2026)

**Survey date:** 2026-11-22  
**Audience:** self-hosted capability-aware inference fleet (single 24–32 GB GPU nodes *and* ~96–128 GB unified-memory hosts such as Strix Halo / high-end Apple Silicon)  
**Method:** Terminal-Bench / SWE-bench / Arena / independent agent runs + Hugging Face cards + GGUF ecosystem downloads. Vendor scores are cited but **not** treated as authoritative alone.

---

## 1. What dominates late-2026 coding-agent discourse?

### Boards that currently matter

| Board | What it measures | Late-Nov 2026 open-weight signal |
| --- | --- | --- |
| **Terminal-Bench 4.1** ([tbench.ai](https://www.tbench.ai/), summaries: [LLMLearner](https://llmlearner.com/rankings/terminal-bench-4-1)) | Containerized terminal agent tasks; **harness differs per row** | Best open weights: **Kimi K3.1 Pro ~59.7%** (Claude Code). Then GLM-5.3 ~41.2%, DeepSeek V4.1 Flash 1017 ~38.5%, Hy4 ~37.9%, GLM-5.3-Flash ~37.0%, MiMo-V2.6-Pro ~27.0% |
| **Artificial Analysis Terminal-Bench 4.0** (same mini-swe-agent for all; summarized 20 Nov in [gravity.fast](https://gravity.fast/blog/best-open-source-llm-for-coding/)) | Like-for-like terminal agent | Open **leads** hosted on this chart: **Kimi K3.1 Pro 67.2%**; GLM-5.3 41.9%; MiMo-V2.6-Pro 34.8%; DeepSeek V4.1 Flash ~33.8% AA vs vendor 42.3% |
| **FrontierCode-AA 2.0** (same source) | Maintainer-would-merge style repo edits | Best open: **DeepSeek V4.1 Flash 1017 28.5%** (still far behind Claude Fable 5.2 ~49%) |
| **Arena Code WebDev (open filter)** | Human preference | Kimi K3.1 Pro, DeepSeek V4.1 Flash, Inkling 2 Small, MiMo Flash, Qwen3.8-27B, Gemma 4 |
| **Independent SWE-bench Full** ([Spec Kitty](https://benchmark.spec-kitty.ai/index.html), [writeup](https://spec-kitty.ai/blog/benchmarking-open-weight-models-swe-bench)) | Same agent/gateway, 2 294 tasks | **deepseek-v4.1-flash-1017 54.97%** > glm-5.3 52.01% > kimi-k3 49.30% (kimi heavily limit-constrained) > nemotron-3-ultra 40.76% > nemotron-3-super 31.52% |
| **SWE-bench Verified (any scaffold)** | Official/lab-best harnesses; **not comparable across rows** | Still cited: MiniMax M2.5 vendor **80.2%**, Step-3.5-Flash vendor **74.4%**, Qwen3-Coder-480B **69.6%**, DeepSeek V3.2 **70%**, Devstral Small 2 **56.4%**, Qwen3-Coder-30B **60.4%**. Public Verified board has aged; treat vendor Verified as marketing until reproduced |

### Takeaways for CAIS (capability-aware routing)

1. **Frontier open agents are trillion- / half-trillion-class MoEs** (Kimi K3.x, DeepSeek V4.x, GLM-5.x, MiMo V2.6, Inkling). They win Terminal-Bench / SWE discussions but **are not single-host deployable** at Q4–Q8 without multi-GPU or extreme RAM offload.
2. **Harness >> model** on Terminal-Bench 4.1: Claude Code + Kimi beats mini-swe-agent + same model class. CAIS should score **(model, engine, tool schema)** triples, not raw HF names.
3. **Permissive mid-size coding specialists still dominate HF download volume**: Qwen3-Coder-30B-A3B, Qwen3.8-27B GGUFs, Gemma 4, gpt-oss-20b, Devstral Small 2, GLM-4.7-Flash (see local `hf_api_sweep.json`).
4. **“Strong on boards” ≠ deployable.** Explicit giants listed in §4.

---

## 2. Candidate family table (wide net)

VRAM columns are **typical resident weight estimates** for GGUF-style Q4 / Q5 / Q8 (weights only, short context).  
Rule of thumb used when community numbers missing: **~0.55 GB/B @ Q4, ~0.70 GB/B @ Q5, ~1.0 GB/B @ Q8** on **total** params (all MoE experts must load unless expert-offloaded). Add KV + runtime (often +2–20 GB depending on context).

**Fit legend for this fleet:**  
`S32` = plausible on **one 32 GB GPU** at Q4/Q5 short–mid context · `U128` = plausible on **~96–128 GB unified** at Q4 (sometimes Q5/Q8) · `MULTI` = needs multi-GPU / ≥200 GB+ aggregate · `HOSTED` = weights exist but practical only as remote/API for this fleet.

| Family / model | Total / active | License | Context | GGUF on HF? | ~VRAM Q4 / Q5 / Q8 | Fit | Coding/agent signal (skeptical) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Kimi K3.1 Pro** | 2.8T / 104B | Custom Kimi K3.1-Pro (MaaS clauses) | 1M | Community (`KarLexAI/…`, experimental) | ~1500+ GB disk (MXFP4 shipping); Q4 impractical single-host | MULTI / HOSTED | **#1 open** AA TB4.0 67.2%; TB4.1 59.7% |
| **Kimi K3 / K2.x** | ~1T / ~32B | Custom / MIT varies by ckpt | ≤1M | Yes (`unsloth/Kimi-K3-GGUF`, K2.5) | Hundreds of GB | MULTI | Strong Arena/agent; TB4.1 K3 ~23% (older) |
| **Kimi Linear 48B-A3B** | 48B / 3B | MIT | 1M | Yes (`bartowski/…`) | ~28 / ~35 / ~48 GB | S32 (Q4) / U128 | Efficiency / long-ctx; **not** TB leader |
| **DeepSeek V4.1 Flash 1017** | ~552B backbone (+~196B Engram) / 16B act | MIT | 1M | Yes (unsloth, ISTA-DASLab — **huge DL volume**) | ~300–510 GB class | MULTI / HOSTED | Best open FrontierCode-AA; Spec Kitty SWE #1; TB mid |
| **DeepSeek V4 Pro** | Larger V4 family | MIT-ish / check card | large | Partial / community | MULTI | MULTI | High HF likes; less local coding traction than Flash |
| **DeepSeek V3.2** | ~685B / ~37B | MIT | 128K+ | Yes | ~400 GB Q4-class | MULTI | SWE Verified ~70% (harness-dependent) |
| **DeepSeek-R1 Distill Qwen 32B/14B** | 32.8B / 14.8B dense | MIT (+ base license notes) | 128K | Yes (unsloth/bartowski) | 32B: ~19 / ~22 / ~33 GB | S32 / U128 | Reasoning/coding assist; **not** SWE frontier |
| **GLM-5.3** | 753B / 40B | **Custom GLM-5.3 License** (not MIT) | 1M text | Yes (`unsloth/GLM-5.3-GGUF`) | ~450–750 GB | MULTI | #2 open TB4.0/4.1 |
| **GLM-5.3-Flash** | 320B / 18B | MIT | large | Yes (very high DL) | ~180–320 GB | MULTI / U128 only at aggressive quant+offload | TB4.1 ~37% |
| **GLM-5.2** | ~744B / ~40–41B | MIT | 1M | Yes | Q4 ~490 GB; IQ2 ~239 GB | MULTI (U128 only extreme offload) | Strong long-horizon vendor claims |
| **GLM-4.7 / 4.6 / 4.5** | ~355B / ~32B | MIT | 128–200K | Yes | ~200+ GB Q4 | MULTI | Prior ARC coding flagships |
| **GLM-4.7-Flash** | ~31B / ~3B | MIT | ~200K | Yes (`unsloth/GLM-4.7-Flash-GGUF`) | ~18 / ~21 / ~32 GB | **S32 / U128** | Best “small GLM”; SWE claims vendor-side |
| **GLM-4.5-Air** | 106B / 12B | MIT | 128K | Yes | ~60 / ~75 / ~106 GB | U128 (Q4–Q5) | Older Air tier; still useful peer |
| **Qwen3-Coder-480B-A35B** | 480B / 35B | Apache-2.0 | 256K (1M YaRN) | Yes (unsloth/bartowski) | ~270 / ~340 / ~475 GB | MULTI | SWE Verified 69.6% (OpenHands); classic coding giant |
| **Qwen3-Coder-30B-A3B** | 30.5B / 3.3B | Apache-2.0 | 256K (1M YaRN) | **Yes — high traffic** | ~18.5 / ~22 / ~32.5 GB | **S32 / U128** | SWE Verified ~60.4% (agent-dep.); **fleet workhorse** |
| **Qwen3.8-27B** | 27B dense | Apache-2.0 | 256K–1M | Yes (massive GGUF DL) | ~16 / ~20 / ~28 GB | **S32 / U128** | Arena WebDev strong; AA TB4.0 only **5.6%** — chat≠agent |
| **Qwen3.8-Flash-Next / Max** | MoE flash / max | Qwen Community / custom | large | Yes | Flash: mid; Max: MULTI | varies | Check licence tags carefully |
| **Qwen2.5-Coder 32B/14B/7B** | dense | Apache-2.0 | 128K | Yes | 32B ~19/22/33 GB | S32 | Still widely used; superseded on agent boards |
| **Devstral Small 2 24B** | 24B dense | Apache-2.0 | 256K | Yes | ~14.5 / ~17 / ~21 GB | **S32 / U128** | SWE Verified ~56.4%; Mistral agentic coding |
| **Devstral 2 123B** | 123B | Apache-2.0 / check | 256K? | Yes | ~70 / ~90 / ~125 GB | U128 (Q4) / MULTI | Larger Devstral; weaker Verified than Small 2 in some tables |
| **Mistral Large 4** | large | **Custom** (not Apache) | large | Partial | MULTI | MULTI / HOSTED | TB4.1 ~27.6%; licence regression vs Large 3 |
| **gpt-oss-20b** | 21B / 3.6B | Apache-2.0 | 131K | Yes | MXFP4 ~16 GB class; GGUF Q4 ~12–16 GB | **S32** | Tool-calling / reasoning; weak SWE Verified (~26% listed) |
| **gpt-oss-120b** | 117B / 5.1B | Apache-2.0 | 131K | Yes | Designed for **1×80 GB**; Q4 ~65–75 GB | U128 (Q4–Q5) / 80GB GPU | Agentic/harmony format; not TB leader |
| **Gemma 4 31B** | 30.7B dense | Apache-2.0 | 256K | Yes | ~19 / ~22 / ~31 GB (QAT smaller) | **S32 / U128** | Google local-coding pitch; **absent** AA TB charts |
| **Gemma 4 26B-A4B** | 25.2B / 3.8B | Apache-2.0 | 256K | Yes | ~16 GB QAT class | **S32** | Efficient MoE sibling |
| **Gemma 4 12B / E4B / E2B** | small | Apache-2.0 | varies | Yes | ≤12 GB | S32 | Edge / interactive tier |
| **Llama 4 Scout** | 109B / 17B | Llama 4 Community | up to 10M (claim) | Yes (unsloth) | Q4_K_XL ~66 GB; IQ2 ~34–39 GB | U128 / S32 only aggressive quant | Multimodal; coding mid (LCB 32.8%) |
| **Llama 4 Maverick** | 400B / 17B | Llama 4 Community | 1M | Yes | Q4 ~240 GB; IQ1 ~122 GB | MULTI | Better code than Scout; still not TB open leader |
| **Llama 3.1/3.3 70B / 8B** | dense | Llama | 128K | Yes | 70B Q4 ~40 GB | U128 (70B) / S32 (8B) | Mature baseline; behind 2026 MoE agents |
| **MiniMax M2.5** | 229B / ~10B (M2-series class) | MiniMax Community | large | Yes (`unsloth/MiniMax-M2.5-GGUF`) | Q4 ~130 GB; Q8 ~261 GB | MULTI / U128 only heavy offload | Vendor SWE Verified **80.2%** — treat as unverified for fleet |
| **MiniMax M3** | ~428B / ~23B | MiniMax Community | 1M | Experimental GGUF | Q2 already ~176 GB | MULTI | Multimodal + coding cowork claims |
| **Step-3.5-Flash** | 196.8B / ~11B | Apache-2.0 | 256K | **Official Q4_K_S** | Weights 111.5 GB; **min ~120 GB** unified | **U128 only** (not S32) | Vendor SWE 74.4% / TB2.0 51% — **interesting U128 peer** |
| **Step-3.7-Flash** | ~198B / ~11B + vision | Apache-2.0? check card | 256K | Emerging | Similar ~120 GB Q4 | U128 / MULTI | Newer Step flash; agent/SWE-PRO claims |
| **Step-3 (VLM)** | 321B / 38B | Apache-2.0 | 65K | Limited GGUF | MULTI | MULTI | Multimodal reasoning |
| **MiMo-V2.6-Pro** | 1.02T / 42B | MIT | 1M | Limited | ~570 GB download | MULTI | AA TB4.0 34.8%; TB4.1 27% |
| **MiMo-V2.6-Flash** | 309B / 15B | MIT | large | Limited | ~170+ GB | MULTI | Arena “daily driver” among open |
| **Inkling 2 Small** | 594B / 17B | Apache-2.0 | 1M | NVFP4 ~393 GB | Card asks **≥500 GB** aggregate VRAM | MULTI | Arena WebDev #4 open; weak TB |
| **Nemotron 3 Super** | 120B / 12B | NVIDIA Nemotron Open | 1M | Emerging | Card: **8×H100** min for BF16 | MULTI | Spec Kitty SWE 31.5%; OpenHands SWE ~60% vendor |
| **Nemotron 3 Ultra** | 550B / 55B | OpenMDW | 1M | Rare local | MULTI | MULTI | Spec Kitty 40.8% Full |
| **Hy4 (Tencent)** | undisclosed | unclear / AA “not open weights” flag | ? | ? | ? | HOSTED? | TB4.1 ~37.9% — verify licence before fleet pin |
| **DeepSWE Preview** | ~32.8B | check | ? | Some | ~20 GB Q4 | S32 | SWE Verified ~58.8% listed — verify provenance |

---

## 3. Models strong on boards but **not** deployable on one 32 GB GPU or ~96–128 GB unified host

These should stay **capability catalog / remote peer / future multi-GPU** — not local pins on current CAIS hosts:

| Model | Why rejected for single 32 GB / ≤128 GB unified |
| --- | --- |
| **Kimi K3.1 Pro** | 2.8T / 104B act; ~1.5 TB weight package |
| **Kimi K3 / K2 / K2.5 full** | ~1T class; GGUF still hundreds of GB |
| **DeepSeek V4.1 Flash 1017** | ~510–760 GB tensors; Spec Kitty winner but cluster-scale |
| **DeepSeek V3.2 / V3** | ~400 GB+ Q4 |
| **GLM-5.3 / GLM-5.2 / GLM-4.6/4.5 full** | 355–750 B; Q4 hundreds of GB |
| **GLM-5.3-Flash** | 320B — beyond comfortable U128 without severe quant+CPU offload |
| **Qwen3-Coder-480B-A35B** | Q4_K_M ~270 GB file / ~287 GiB runtime |
| **MiMo-V2.6-Pro / Flash** | 309B–1T; multi-node serving examples |
| **Inkling 2 Small** | Card: ≥500 GB aggregated VRAM |
| **MiniMax M2.5 / M3** | 229B / 428B; Q4 ≥130 GB (M2.5), M3 larger |
| **Llama 4 Maverick** | 400B total; Q4 ~240 GB |
| **Nemotron 3 Ultra / Super (BF16 path)** | Ultra 550B; Super card lists 8×H100 for BF16 |
| **Mistral Large 4** | Size + custom licence; TB mid-tier only |
| **Devstral 2 123B @ Q8** | Borderline on 128 GB; Q8 ~125 GB leaves no KV headroom |

**Borderline U128 (interesting, not automatic):** Step-3.5-Flash Q4 (~120 GB min), gpt-oss-120b Q4/Q5, Llama 4 Scout Q4, GLM-4.5-Air Q4, Devstral 2 123B Q4, MiniMax M2.5 only with heavy offload.

---

## 4. Top 15 deployability-interesting candidates (for this fleet)

Ordered by **(local fit × coding/agent relevance × licence clarity)**, not by marketing SWE.

| # | Candidate | Why interesting for CAIS | Fit |
| --- | --- | --- | --- |
| 1 | **Qwen3-Coder-30B-A3B-Instruct** | MoE coding specialist; Apache-2.0; native tool/agent formats; Q4~18 GB / Q8~32 GB; already matches existing lab HIP wire pattern | S32 + U128 |
| 2 | **GLM-4.7-Flash (30B-A3B)** | MIT; MLA-friendly KV; strong “small GLM” coding claims; Q4~18 GB | S32 + U128 |
| 3 | **Devstral Small 2 24B** | Apache-2.0; built for SWE agents; fits 24–32 GB / 32 GB Mac | S32 + U128 |
| 4 | **gpt-oss-20b** | Apache-2.0; native tools / structured outs; MXFP4~16 GB; huge HF presence | S32 |
| 5 | **gpt-oss-120b** | Same stack, higher quality; single 80 GB or U128 Q4/Q5 | U128 / 80GB |
| 6 | **Qwen3.8-27B** | Apache-2.0 dense; Arena-strong; **weak** autonomous TB — good interactive/code-chat peer, not agent lead | S32 + U128 |
| 7 | **Gemma 4 31B / 26B-A4B** | Apache-2.0; Google explicitly targets consumer/local coding agents | S32 + U128 |
| 8 | **Step-3.5-Flash** | Apache-2.0; vendor agent scores high; **official** Q4 needs ~120 GB — **Strix Halo / 128 GB peer**, not 32 GB GPU | U128 |
| 9 | **Kimi Linear 48B-A3B** | MIT; 1M ctx efficiency; Q4~30 GB — long-context router peer | S32 (Q4) / U128 |
| 10 | **Llama 4 Scout (quant)** | Huge context story; multimodal; coding mid — useful “repo swallow” capability lane | U128 (Q4) / aggressive S32 |
| 11 | **GLM-4.5-Air** | MIT; 106B/12B; Q4~60 GB sits in U128 | U128 |
| 12 | **DeepSeek-R1 Distill Qwen 32B** | MIT; reasoning traces for hard debug; not SWE-bench king | S32 / U128 |
| 13 | **Qwen2.5-Coder-32B** | Still ubiquitous; fallback when Qwen3-Coder engine quirks hit | S32 / U128 |
| 14 | **Gemma 4 12B / E4B** | Fast interactive / IDE sidecar under same licence family | S32 |
| 15 | **Devstral 2 123B (Q4)** | If U128 headroom after KV; stronger than Small only if measured so | U128 Q4 |

**Honorable mentions (catalog only until measured):** Qwen3-Coder-Next GGUFs, abliterated/community coder finetunes (high DL, unknown eval integrity), Nemotron-3-Super FP8/NVFP4 if single-host recipes mature, Hy4 **only after** open-weight confirmation.

---

## 5. Rejected giants (summary)

Keep in the capability map for **quality-first `engineering/auto` remote peers**, but do **not** plan as local 32 GB or ≤128 GB unified primary engines without a multi-GPU host:

- Kimi **K3.1 Pro** (TB open champion)  
- DeepSeek **V4.1 Flash 1017** (SWE/FrontierCode open champion, MIT)  
- GLM **5.3** / **5.2** / full **4.x**  
- Qwen3-Coder **480B**  
- MiMo **V2.6 Pro/Flash**, Inkling **2 Small**  
- MiniMax **M2.5 / M3** (board-hot, hardware-cold)  
- Llama 4 **Maverick**, Nemotron 3 **Ultra**, Step-3 **full VLM**

---

## 6. Implications for CAIS quality-first routing

1. **Local pool (S32 / U128):** Qwen3-Coder-30B, GLM-4.7-Flash, Devstral Small 2, gpt-oss-20b/120b, Gemma 4, Qwen3.8-27B, Step-3.5-Flash (U128), Kimi Linear 48B.  
2. **Remote / multi-GPU pool:** Kimi K3.1 Pro, DeepSeek V4.1 Flash, GLM-5.3, Qwen3-Coder-480B, MiniMax M2.5 — pin only if a peer host can actually serve them.  
3. **Do not equate Arena WebDev or vendor SWE Verified with Terminal-Bench.** Qwen3.8-27B and Gemma 4 are popular locals with weak autonomous-terminal evidence.  
4. **Licence gate:** Prefer Apache-2.0 / MIT for redistribution; escalate legal review for Kimi Pro, GLM-5.3 custom, Llama 4, MiniMax Community, Nemotron, Qwen Community Max/Flash-Next.  
5. **Next research docs should** score the Top-15 on the fleet’s real harness (gateway tool schema + mini-swe / OpenHands / Claude-compatible) rather than copying board numbers.

---

## 7. Sources (primary)

- Terminal-Bench 4.1: https://www.tbench.ai/  
- Terminal-Bench 4.1 open summary: https://llmlearner.com/rankings/terminal-bench-4-1  
- Independent open coding roundup (AA TB4.0 / FrontierCode / Arena, 20 Nov 2026): https://gravity.fast/blog/best-open-source-llm-for-coding/  
- Spec Kitty SWE-bench (12 open models, same harness): https://benchmark.spec-kitty.ai/index.html  
- Spec Kitty writeup: https://spec-kitty.ai/blog/benchmarking-open-weight-models-swe-bench  
- HF examples:  
  - https://huggingface.co/Qwen/Qwen3-Coder-30B-A3B-Instruct  
  - https://huggingface.co/Qwen/Qwen3-Coder-480B-A35B-Instruct  
  - https://huggingface.co/deepseek-ai (V4.1 Flash 1017)  
  - https://huggingface.co/zai-org/GLM-4.7-Flash · https://huggingface.co/unsloth/GLM-4.7-Flash-GGUF  
  - https://huggingface.co/mistralai/Devstral-Small-2-24B-Instruct-2512  
  - https://huggingface.co/openai/gpt-oss-20b · https://huggingface.co/openai/gpt-oss-120b  
  - https://huggingface.co/stepfun-ai/Step-3.5-Flash · https://huggingface.co/stepfun-ai/Step-3.5-Flash-GGUF-Q4_K_S  
  - https://huggingface.co/MiniMaxAI/MiniMax-M2.5  
  - https://huggingface.co/moonshotai/Kimi-Linear-48B-A3B-Instruct  
  - https://huggingface.co/nvidia/NVIDIA-Nemotron-3-Super-120B-A12B-BF16  
- Local HF API sweep snapshot: `research_notes/CAIS fleet model survey/hf_api_sweep.json`

---

## 8. Confidence / skepticism notes

- **Vendor SWE-bench Verified** (MiniMax 80.2%, Step 74.4%, etc.) uses lab scaffolds, retries, and sometimes modified sandboxes — useful as a **ceiling rumour**, not a fleet acceptance test.  
- **AA TB4.0** is the fairest open comparison found for Nov 2026 terminal agents; **TB4.1** is more “system” than “model.”  
- **GGUF existence ≠ production readiness** (MiniMax-M3 experimental; Kimi K3.1 Pro community quants immature).  
- Disk GB on HF ≠ runtime VRAM; MoE **total** params dominate memory even when active params are small.
