# CAIS fleet model survey (November 2026)

**Date:** 2026-11-22  
**Constraint:** No local inference in this pass. Live bake-off only when you open a testing window.  
**Hosts:** `ai-5820-01` 2× Arc Pro B65 32 GB (SYCL llama.cpp); `ai-ms-s1-max-01` Strix Halo ~122 GB unified (HIP llama.cpp).  
**Notes:** `research_notes/CAIS fleet model survey/` (`01-landscape`, `02-hardware-fit`, `03-cais-role-mapping`, `hf_api_sweep.json`).

## Method

1. Wide Hugging Face API sweeps (downloads / likes / family searches: GGUF, coder, DeepSeek, GLM, gpt-oss, Devstral, Gemma, Kimi, Qwen3.8, MiniMax, Step, Llama, Mistral).  
2. Late-2026 board synthesis (Terminal-Bench, FrontierCode-AA, Spec Kitty SWE, Arena) with **vendor scores treated as suspect**.  
3. Hard filter: llama.cpp + GGUF + tools + CAIS engx (`coding.routine` / `coding.complex`).  
4. Fit filter: B65 32 GB per worker; Strix ~70–100 GB comfortable working set.

No shortlist was assumed up front. Giants that win public boards are listed and then rejected for single-host fit.

## What “best” means here

CAIS does not score LMSYS. It needs:

- Reliable **tool schema** under llama.cpp  
- Multi-file edits that pass **hidden pytest**  
- Repair within **≤3** attempts with test feedback  
- Stable **16k–65k** envelopes on the target host  
- Grantable evidence on the **current** `profile_identity` (artifact + runtime image + hardware)

Current baselines (to beat, not to protect):

| Role | Pin today | CAIS status |
| --- | --- | --- |
| lead | Qwen3.6-35B-A3B Q4 | Prior engx **failed** bars (9/12 routine, 6/10 complex) |
| deep | Qwen3.8-Flash-Next IQ1 | Historical routine grant on **stale** runtime digest; **Qwen Community / MaaS clause** |
| rocm | Qwen3-Coder-30B Q8 | Bake-off engine winner; **no CAIS grant** |

## Landscape: two tiers

### A — Board leaders (not fleet-local)

These dominate Nov 2026 agent/coding discourse and HF conversation, but need multi-GPU / ≥200 GB-class memory:

Kimi K3.1 Pro, DeepSeek V4.1 Flash (full / non-extreme quant), GLM-5.3 / 5.2 / full 4.x, Qwen3-Coder-480B, MiMo V2.6, Inkling 2 Small, MiniMax M2.5/M3, Llama 4 Maverick, Nemotron Ultra/Super BF16 paths.

**Do not pin these on B65 or as default Strix tenants** without a separate multi-node campaign.

### B — Deployable mid-size (where CAIS must live)

High HF GGUF traffic + local fit (non-exhaustive; from sweep + cards):

| Candidate | Family | ~Weights | Fit | Signal (skeptical) | License |
| --- | --- | --- | --- | --- | --- |
| Qwen3-Coder-30B-A3B | Qwen MoE | Q4 ~18 GB / Q8 ~32 GB | B65 + Strix | SWE/agent coding specialist; current rocm pin | Apache-intent |
| Qwen3.8-27B | Qwen dense | Q4 ~16–18 GB | B65 + Strix | Arena/WebDev strong; **weak** Terminal-Bench (~5.6% AA) | Apache 2.0 |
| Qwen3.8-Flash-Next | Qwen MoE | IQ1 tiny / Q4 mid | B65 (IQ1 today) | Agent flash; deep pin | **Qwen Community (MaaS)** |
| Qwen3-Coder-Next | Qwen MoE larger | Q4 ~45 GB | **Strix**; not B65 | Newer coder line | Apache-intent (verify LICENSE) |
| GLM-4.7-Flash | Zhipu MoE | Q4 ~18 GB | B65 + Strix | Best small GLM; MIT | MIT |
| GLM-5.3-Flash / Air | Zhipu | 60–180 GB+ | Strix only / multi | Stronger boards; heavier | MIT / check card |
| Devstral Small 2 24B | Mistral | Q4 ~14 GB / Q8 ~21 GB | B65 + Strix | Agentic SWE specialist | Apache 2.0 |
| Devstral 2 123B | Mistral | Q4 ~70 GB | Strix tight | Larger SWE; **modified MIT $20M** | Non-OSI gate |
| gpt-oss-20b | OpenAI | Q4 ~12–16 GB | B65 + Strix | Strong tool/reasoning loops in local MCP tests | Apache + usage policy |
| gpt-oss-120b | OpenAI | Q4 ~65–75 GB | Strix | Higher ceiling; not TB leader | Apache + usage policy |
| Gemma 4 31B / 26B-A4B | Google | Q4 ~16–20 GB | B65 + Strix | General+code; SYCL dense long-prompt risks noted | Apache 2.0 (Gemma 4) |
| DeepSeek V4.1 Flash GSQ IQ1 | DeepSeek | **~121 GB** IQ1 shards | Strix **alone / tight** | Best open FrontierCode / Spec Kitty among opens | MIT |
| Step-3.5-Flash Q4 | StepFun | ~111–120 GB | Strix alone | Vendor SWE/TB claims | Apache-ish — verify |
| Kimi Linear 48B-A3B | Moonshot | Q4 ~28 GB | B65 tight / Strix | Long-ctx efficiency; not TB #1 | MIT |
| Ornith / Tiel-Coder community MoEs | Community | ~Q4 30B class | Maybe | High DL volume; **low provenance** | MIT-ish — defer for CAIS |

Noise filtered out: MiniMax-H3 (video), abliterated/heretic merges, ASR/image GGUFs that polluted “GGUF downloads”.

## Hardware fit (short)

| Class | B65 SYCL (32 GB) | Strix Halo HIP |
| --- | --- | --- |
| ≤14B dense | Comfortable | Comfortable |
| Devstral 24B Q4–Q8 | Comfortable | Comfortable |
| Dense 27–32B Q4 @ 32–65k | Comfortable → tight @ 65k | Comfortable (bandwidth-bound) |
| MoE 30–35B-A3B Q4–Q8 @ 65k | Comfortable (Q8 tight) | Comfortable |
| gpt-oss-120b / Coder-Next Q4 | Does not fit | Comfortable |
| DeepSeek V4.1 Flash IQ1 ~120 GB | Does not fit | Tight sole tenant |
| 235B+ / GLM-5.3 full | No | No |

SYCL caveats: MoE `MUL_MAT_ID` / some Gemma-4 long-prompt issues historically. HIP: some dense Llama / deep tooly Qwen paths flaky — smoke before CAIS.

## Assessment for CAIS roles

### lead (5820) — must pass routine; should chase complex

**Keep as baseline but do not assume it stays:** Qwen3.6-35B already **missed** CAIS bars once.

**Best challengers to schedule (when you open a window):**

1. **Devstral Small 2 24B** (Apache, agentic SWE, fits B65) — strongest *non-Qwen* coding-agent bet.  
2. **Qwen3.8-27B Q4** (already a candidate profile path) — denser quality at similar VRAM.  
3. **GLM-4.7-Flash Q4** (MIT MoE peer) — diversifies family.  
4. **Gemma 4 26B-A4B or 31B Q4** — Apache control; SYCL smoke first.  
5. **gpt-oss-20b** — tool/reasoning control if coding specialists disappoint on complex repair.

### deep (5820) — reasoning + still must earn coding grants

**Pin problem:** Community License + IQ1 + stale runtime digest. Even if it “works,” it is a weak long-term CAIS peer for a productized gateway.

**Best challengers:**

1. **Qwen3.8-27B + reasoning on** (Apache) — primary deep replacement candidate.  
2. **gpt-oss-20b/120b** (120b only if moved to Strix or off B65) — reasoning-native.  
3. Higher-bit **Flash-Next** only if you explicitly accept Community License.  
4. **DeepSeek V4.1 Flash** only after a **Strix** smoke (too big for B65 at IQ1).

### rocm / interactive (MS-S1) — coder peer with headroom

**Pin:** Coder-30B Q8 remains a solid engine×model baseline from your bake-off; it still needs **first CAIS grants**.

**Best challengers:**

1. **Qwen3-Coder-Next Q4/Q5 (~45 GB)** — newest coder line; Halo-sized.  
2. **Devstral Small 2 Q8** — Apache agentic dense on HIP.  
3. **Gemma 4 31B Q8** — family diversity.  
4. **DeepSeek V4.1 Flash IQ1 (~121 GB)** — only if you want a sole-tenant “board-class” experiment on Halo; expect a dedicated testing window and no concurrent workloads.  
5. **gpt-oss-120b Q4** — alternate high-capacity reasoning/coder hybrid on Halo.

## Recommended posture (no inference until you say so)

1. **Paper freeze this survey** as the candidate universe for the fleet-auto + CAIS design.  
2. When you open a window, priority order that closes CAIS honesty first:  
   - Re-qualify **current pins** on **current** runtime digests (lead, deep, rocm).  
   - Then Intel challengers: Devstral Small 2 and/or Qwen3.8-27B (and optionally GLM-4.7-Flash).  
   - Then Halo challengers: Coder-Next and/or Devstral Q8; DeepSeek IQ1 only as an explicit sole-tenant experiment.  
3. Do **not** grant historical lead bundles that assess `qualified: false`.  
4. Prefer **Apache/MIT** for new deep/lead pins unless you deliberately retain Flash-Next’s Community License.

## What this is not

- Not a declaration that Qwen wins. Several non-Qwen options outrank the pins on *agent design intent* (Devstral) or *license* (Apache/MIT vs Community).  
- Not permission to skip engx: board leaders that do not fit still cannot be “CAIS qualified” on this hardware.  
- Not a download/converge action — waiting on your testing window.

## Sources (selected)

- HF API sweep: `research_notes/CAIS fleet model survey/hf_api_sweep.json`  
- [gravity.fast open coding models Nov 2026](https://gravity.fast/blog/best-open-source-llm-for-coding/)  
- [Open-weight LLM leaderboard Nov 2026](https://iotdigitaltwinplm.com/open-weight-llm-benchmark-leaderboard-november-2026-qwen-deepseek-llama-mistral-glm-kimi-and-gpt-oss/)  
- [Spec Kitty open SWE](https://spec-kitty.ai/blog/benchmarking-open-weight-models-swe-bench)  
- [PromptQuorum local tool-calling 2026](https://www.promptquorum.com/power-local-llm/best-local-models-tool-calling-2026)  
- [ROCm Strix Halo optimization](https://rocm.docs.amd.com/en/docs-7.2.0/how-to/system-optimization/strixhalo.html)  
- Internal: `docs/operations/cais.md`, `docs/superpowers/specs/2026-11-22-fleet-auto-cais-routing-design.md`
