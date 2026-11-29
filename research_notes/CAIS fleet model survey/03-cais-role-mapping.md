# 03 — CAIS role mapping for coding-agent model options

**Date:** 2026-11-22  
**Status:** Survey / bake-off design (no winner declared)  
**Inputs:** `inventory/production/cais/capabilities.json`, `docs/design/07-capability-aware-scheduling.md`, `docs/operations/cais.md`, live pins in `inventory/production/host_vars/ai-5820-01.yml` / `ai-ms-s1-max-01.yml`, HF API sweep `hf_api_sweep.json`, prior engx/CAIS results under `evaluations/cais/results/`.

**Baselines to beat (not presumed best):**

| Role | Pool / host | Current pin | Quant / notes |
| --- | --- | --- | --- |
| **lead** | `lead` @ ai-5820-01 (Intel Arc Pro B65 32G, SYCL llama.cpp) | Qwen3.6-35B-A3B | UD-Q4_K_M GGUF; reasoning off by default |
| **deep** | `deep` @ ai-5820-01 (same B65) | Qwen3.8-Flash-Next GSQ-RCO | IQ1_M; reasoning on, budget 4096 |
| **rocm** | `rocm` @ ai-ms-s1-max-01 (Strix Halo ~128G, HIP llama.cpp) | Qwen3-Coder-30B-A3B-Instruct | Q8_0 |

Gateway path is llama.cpp with tools; CAIS measures **coding.routine** (engx-base) and **coding.complex** (engx-hard).

---

## 1. What CAIS / engx actually grades

Authoritative criteria (`capabilities.json`):

| Capability | Suite | Gate (Wilson LB @ 0.9) | Practical bar | Envelope / attempts |
| --- | --- | --- | --- | --- |
| `coding.routine` | engx-base, 12 tasks | ≥ 0.60 → need **≥ 10/12** | Small defect/refactor/spec/security/migration/testgen | ≤ 3 attempts + test feedback; suite `…-a3-t8192` |
| `coding.complex` | engx-hard, 10 tasks | ≥ 0.45 → need **≥ 7/10** | Harder root-cause / migration / perf | same attempt & token suite version |

Oracles are **hidden pytest** under bubblewrap. The statistical unit is the **distinct task** (repeats must agree). Infra error rate > 10% voids the run. `tool_use.reliable` is **not** a CAIS class yet (protocol-only elsewhere). Live runs occupy a single-slot production/candidate worker for roughly **30–90 minutes per corpus × reps** ([ops doc](https://github.com/mikeholownych/homelab-ai/blob/main/docs/operations/cais.md) / local `docs/operations/cais.md`).

**Observed baseline gaps (2026-11-05 evidence, still informative):**

- Lead Qwen3.6 Q4: routine **9/12** (miss), complex **6/10** (miss) — `evaluations/cais/results/README.md`.
- Deep Flash-Next IQ1: routine **10/12** (qualified once), slow (p50 ~229 s); complex not granted in that table.
- ROCm Coder-30B Q8: **no** CAIS grant yet (fleet auto+CAIS design gap, 2026-11-22).

Treat those scores as **contamination-aware baselines** (engx is in-repo; memorisation cannot be excluded — design §5.4), not as proof that the pin families are optimal.

---

## 2. Model traits that predict engx / CAIS success

These are hypotheses for ranking candidates **before** a live window — they are not substitutes for `run_qualification.py`.

### 2.1 Tool-schema adherence (hard gate for agent loops)

engx/CAIS drives llama.cpp **tools**: propose tool calls, consume tool results, stop with patchable artifacts. Predictors:

- Native chat-template / jinja tool calling that matches OpenAI-style `tools` (gateway already depends on this for lead/deep/rocm).
- Low rate of malformed JSON / invented tool names / “fake” tool results in controlled probes (`evaluations/engx/controlled_probe.py`).
- Stable behaviour under `tool_choice` auto/none and multi-turn tool history (template token overhead is large — see design `01-gateway-capacity-limits-capabilities.md`).

**Failure mode that looks like “dumb model” but is infra:** template/parser mismatch → infra_error or empty patches → assess fail-closed.

### 2.2 Multi-file edit competence

Hidden tests grade **final files**, not chat prose. Predictors:

- Agentic / SWE-tuned post-training (Devstral, Qwen3-Coder*, Flash-Next Coder variants) over generic chat.
- Ability to keep a consistent edit plan across 2–N files without dropping imports/tests.
- Preference for surgical patches over rewrite-the-repo (engx tasks are scoped).

### 2.3 Repair-from-test-feedback (the 3-attempt loop)

CAIS explicitly allows up to **3** attempts with failing test output fed back. Predictors:

- Strong “read failing assertion → localize → minimal fix” behaviour.
- Resistance to thrashing (same wrong fix twice) and to abandoning the task for a rewrite.
- Reasoning-on can help **complex** localization **if** the budget does not starve the answer (deep uses 4096 reasoning + 8192 answer; suite max_tokens 8192 is part of identity).

**Lead miss pattern historically:** specific tasks fail both repeats (e.g. T10/T11; hard H03/H07/H08) — suggests brittle specialization, not random noise.

### 2.4 Context for 16k–65k envelopes

Inventory advertises **65536** context on current pins; CAIS only requires `min_context_envelope` 2048, but coding-agent traffic (Nexus/OpenCode) routinely needs **16k–65k** for repo slices + tool schemas + history.

Predictors / constraints:

- Weights + KV that leave headroom on **B65 32G** (lead/deep) vs **Strix Halo 128G** (rocm).
- Quant that does not collapse tool JSON at long context (extreme IQ1/IQ2 may win latency/fit but lose schema fidelity — Flash-Next IQ1 already showed quality+latency tradeoff).
- MoE sparse activation helps fit “bigger” total params on 32G (Qwen3.6-35B-A3B, GLM-*-Flash MoE, DeepSeek-V4 Flash MoE) **if** llama.cpp SYCL/HIP kernels for that architecture are stable.

### 2.5 Operational predictors (not quality, but assess blockers)

- Infra error rate (timeouts, OOM, demotion) must stay ≤ 10%.
- TTFT/latency are **reported, not gated**, but a 20–40 min trial that times out still fails the task.
- Profile identity: artifact digest + runtime image + hardware_class + topology + reasoning budget must match for grants to stay live.

---

## 3. Host / engine fit (filter before bake-off)

| Constraint | lead / deep (B65 32G SYCL) | rocm (Strix Halo HIP) |
| --- | --- | --- |
| Comfortable | MoE ~30–40B Q4; dense ~20–27B Q4–Q5; extreme low-bit large MoE (Flash IQ1) | Dense/MoE 30B Q8; denser 24–31B Q8; larger MoE at Q4–Q5 |
| Risky | Dense ≥70B; V4-Flash full footprint; 120B gpt-oss | Still need HIP kernel maturity; unknown arch |
| Out of scope for this survey | Cloud MaaS-only, non–llama.cpp engines unless a separate campaign | Same |

Engine assumption for this matrix: **llama.cpp + tools + GGUF** (fleet standard). vLLM/SGLang ROCm remains a parallel research track, not a CAIS shortcut.

---

## 4. License flags (review before download)

Not legal advice — verify the LICENSE file at the exact revision you pin.

| Family / checkpoint | License signal | Homelab / MaaS note |
| --- | --- | --- |
| **Qwen3.6-35B-A3B** | Apache 2.0 ([HF LICENSE](https://huggingface.co/Qwen/Qwen3.6-35B-A3B/blob/main/LICENSE)) | Clean OSI-class baseline |
| **Qwen3.8-27B** | Apache 2.0 ([openweightlicenses Qwen family](https://openweightlicenses.com/family/qwen)) | Clean; already a candidate profile on 5820 |
| **Qwen3.8-Flash-Next** (**current deep**) | **Qwen Community License 1.0** ([raw LICENSE](https://huggingface.co/Qwen/Qwen3.8-Flash-Next/raw/main/LICENSE)) | **Not Apache.** Condition 2: separate license from Qwen if licensee runs **Model as a Service** or **AI Work Assistant** commercially; internal use carve-out if capabilities are not offered to third parties. Flag for any productized gateway. |
| **Qwen3-Coder-30B / Coder-Next** | Card claims Apache 2.0; Coder-Next LICENSE file historically missing ([discussion](https://huggingface.co/Qwen/Qwen3-Coder-Next/discussions/52)) | Prefer verifying blob at pin digest; treat as Apache-intent pending file |
| **gpt-oss-20b / 120b** | Apache 2.0 + [gpt-oss usage policy](https://github.com/openai/gpt-oss/blob/main/USAGE_POLICY) | Weights permissive; policy is law-compliance overlay |
| **Devstral Small 2 24B** | Apache 2.0 ([model card](https://huggingface.co/mistralai/Devstral-Small-2-24B-Instruct-2512)) | Clean for coding agents |
| **Devstral 2 123B** | **Modified MIT** with **$20M monthly revenue ban** ([LICENSE](https://huggingface.co/mistralai/Devstral-2-123B-Instruct-2512/raw/main/LICENSE)) | Non-OSI; enterprise gate; also too large for B65 |
| **DeepSeek-V4 / V4.1-Flash** | MIT ([HF](https://huggingface.co/deepseek-ai/DeepSeek-V4-Flash)) | Permissive; confirm GGUF redistributor doesn’t relicense |
| **GLM-4.7-Flash** | MIT ([zai-org/GLM-4.7-Flash](https://huggingface.co/zai-org/GLM-4.7-Flash)) | Permissive |
| **Gemma 4** | Apache 2.0 ([Google OSS blog](https://opensource.googleblog.com/2026/03/gemma-4-expanding-the-gemmaverse-with-apache-20.html)) | Gemma 1–3 still under Gemma Terms — **do not** mix generations |
| **Kimi-K2-Instruct** | Modified MIT (UI attribution above MAU/$20M monthly revenue) ([LICENSE](https://huggingface.co/moonshotai/Kimi-K2-Instruct/blob/main/LICENSE)) | Non-OSI modification; usually fine for private fleet |
| **MiniMax-H3** (appears in HF GGUF downloads) | Community license w/ **territorial exclusions** (EU/UK/KR/US open-weight limits) ([LICENSE](https://huggingface.co/MiniMaxAI/MiniMax-H3/raw/main/LICENSE)) | **Video model — not a coding candidate**; listed only to avoid sweep confusion |
| Abliterated / “uncensored” / heretic merges | Often inherit base + unclear author terms | **Defer** for CAIS production (reproducibility + license + safety) |

---

## 5. Alternatives by role (wide families; baselines included for comparison)

Each role lists **3–5 challengers** plus the pin. Pros/cons are relative to **engx/CAIS + llama.cpp tools + host VRAM**, not LMSYS vibes.

### 5.1 lead — general + coding on B65 32G

**Pin:** Qwen3.6-35B-A3B UD-Q4_K_M — strong general MoE; **failed** fresh routine/complex bars (9/12, 6/10). Apache 2.0.

| # | Candidate (model + quant) | Family | Why it might **beat** pin | Why it might **lose** | Test window |
| --- | --- | --- | --- | --- | --- |
| L1 | **Qwen3.8-27B** UD-Q4_K_M | Qwen dense | Already inventoried as `candidate/qwen38-deep`; denser coding/reasoning at similar footprint; Apache | May be slower TTFT than MoE; eng-hard evidence elsewhere is not CAIS grant | **Live soon** (artifact likely on host) |
| L2 | **Devstral Small 2 24B** Q4_K_M or Q5_K_M | Mistral agentic | Built for multi-file SWE agents + tools; Apache; 256k context claim | Untested on SYCL llama.cpp tool path; may underperform general non-code lead traffic | **Live** (download + candidate) |
| L3 | **Gemma 4 31B-it** or **26B-A4B-it** Q4_K_M | Google | Apache 4; strong general + code; MoE-A4B may fit 32G better | New template/tool maturity on llama.cpp; unknown engx transfer | **Live** one size only |
| L4 | **GLM-4.7-Flash** or **GLM-5.3-Flash** Q4_K_M | Zhipu MoE | MIT; MoE efficiency similar class to Qwen3.6; coding reputation in 30B-A3B band | Arch support / jinja tools on SYCL; Flash naming ≠ Flash-Next | **Live** after GGUF smoke |
| L5 | **gpt-oss-20b** Q4_K_M / Q8_0 | OpenAI open-weight | Reasoning-oriented; Apache; may lift complex repair loop | Weaker pure coding vs Devstral/Coder; usage policy overlay | **Defer** if L1–L3 fill the window |

**Explicitly deferred for lead:** DeepSeek-V4.1-Flash full MoE (fit + SYCL risk), Devstral 2 123B (license + size), Flash-Next as lead (license + role confusion), abliterated Qwen merges.

### 5.2 deep — reasoning-heavy peer on B65 32G

**Pin:** Qwen3.8-Flash-Next GSQ-RCO **IQ1_M** — only peer with a historical `coding.routine` grant; **Qwen Community License (MaaS / AI Work Assistant clause)**; very slow trials; complex not established under current runtime digest.

| # | Candidate | Family | Why beat pin | Why lose | Test window |
| --- | --- | --- | --- | --- | --- |
| D1 | **Qwen3.8-27B** Q4_K_M + reasoning on (budget 4096–8192) | Qwen | Higher bit than IQ1; Apache; same host candidate profile; may fix quality/latency without Community License | May lose Flash-Next’s sparse speed tricks; need CAIS complex proof | **Live soon** |
| D2 | **Flash-Next** at **Q3_K_M / Q4_K_M** (unsloth or ISTA GSQ) | Qwen Flash | Same family, less IQ1 damage to tools/JSON; keep deep specialization | **Same Community License**; still need MaaS review if productized | **Live** if staying in Flash line |
| D3 | **ISTA Flash-Next GSQ-RCO-Coder** IQ/Q3 | Flash-Coder | Coding-specialized Flash weights may raise engx pass@3 | License inherits Flash-Next; niche quant risk | **Live** only if D2 scheduled |
| D4 | **DeepSeek-V4.1-Flash** GSQ-RCO (ISTA/unsloth GGUF) | DeepSeek | MIT; agentic V4.x narrative; long context | Footprint/kernels on 32G SYCL; unknown tool template | **Defer** until memory smoke on candidate GPU |
| D5 | **gpt-oss-20b** Q8_0 + reasoning | OpenAI | Purpose-built open reasoning; Apache | Coding.complex may still need coder SFT; 120b out of scope on B65 | **Live** as non-Qwen control |

**Deferred:** Kimi-K2 full (size), Ornith-1.5-35B (community quality unknown), abliterated Flash forks (HF sweep noise).

### 5.3 rocm — coder peer on Strix Halo HIP

**Pin:** Qwen3-Coder-30B-A3B Q8_0 — bake-off winner for engine×model on MS-S1; **no CAIS grant yet**. Apache-intent coder MoE.

| # | Candidate | Family | Why beat pin | Why lose | Test window |
| --- | --- | --- | --- | --- | --- |
| R1 | **Qwen3-Coder-Next** Q4_K_M or Q5_K_M (80B-A3B class MoE) | Qwen Coder | Newer coder-agent weights; Halo RAM can hold mid quants | HIP stability / speed vs 30B Q8; LICENSE file hygiene | **Live** (primary challenger) |
| R2 | **Devstral Small 2 24B** Q8_0 | Mistral | Agentic SWE specialist; Apache; simpler dense HIP path | May lose MoE throughput; general chat secondary | **Live** |
| R3 | **Qwen3.8-27B** Q8_0 | Qwen | Strong general+code; diversifies away from Coder-30B contamination | Not coder-specialized; may lose routine tool edits | **Defer** if R1/R2 scheduled |
| R4 | **Gemma 4 31B-it** Q8_0 | Google | Apache; Halo-friendly dense; good alternative family | Tool/jinja unknown on HIP stack | **Live** one window |
| R5 | **GLM-5.3-Flash** or **GLM-4.7-Flash** Q5/Q8 | Zhipu | MIT MoE peer to Coder-30B class | HIP + arch; less “coder” branding | **Defer** after Intel GLM smoke |

**Deferred:** Devstral 2 123B (modified MIT + size), community “Tiel-Coder” / fusion GGUFs (reproducibility), MiniMax-H3 (wrong modality).

---

## 6. Recommended bake-off matrix

Rows = candidates. Columns = role×host. Cells: **P** = current pin, **L** = live-test in next CAIS window, **D** = defer, **X** = unfit / license block for that cell, **—** = not proposed.

No cell is a declared winner. Promotion requires `run_qualification.py` → `rescore` → `cais_cli assess` → grant on **matching** profile digest ([ops](docs/operations/cais.md)).

| Candidate | lead @ 5820 B65 | deep @ 5820 B65 | rocm @ MS-S1 Halo | License watch | Notes |
| --- | --- | --- | --- | --- | --- |
| Qwen3.6-35B-A3B Q4_K_M | **P** (re-qualify) | — | D | Apache | Re-run routine+complex on **current** runtime digest |
| Qwen3.8-Flash-Next IQ1_M | X | **P** (re-qualify) | X | **Qwen Community / MaaS** | Re-grant routine; attempt complex; legal flag |
| Qwen3-Coder-30B Q8_0 | D | — | **P** (first CAIS) | Apache-intent | Priority: first ever rocm grants |
| Qwen3.8-27B Q4/Q8 | **L** | **L** | D | Apache | Best scheduled non-pin control |
| Devstral Small 2 24B Q4–Q8 | **L** | D | **L** | Apache | Cross-host agentic control |
| Gemma 4 31B or 26B-A4B Q4/Q8 | **L** | D | **L** | Apache | Non-Qwen family |
| GLM-4.7 / 5.3 Flash Q4–Q8 | **L** | D | D | MIT | One Intel smoke before Halo |
| gpt-oss-20b Q4/Q8 | D | **L** | D | Apache + usage policy | Reasoning control |
| Flash-Next Q3/Q4 or Coder-GSQ | X | **L** | X | **Qwen Community / MaaS** | Same license class as pin |
| Qwen3-Coder-Next Q4/Q5 | D | — | **L** | Apache-intent (verify file) | Halo primary upgrade bet |
| DeepSeek-V4.1-Flash GSQ | D | D | D | MIT | After VRAM/kernel smoke |
| Devstral 2 123B | X | X | D | **Modified MIT $20M** | Size + license |
| Abliterated / fusion GGUFs | X | X | X | murky | Sweep noise only |
| MiniMax-H3 | X | X | X | territorial community | Not a coding model |

### Suggested live-window order (minimize production disruption)

1. **Re-qualify pins on current runtime digests** (lead routine+complex, deep routine±complex, rocm routine±complex) — closes fleet CAIS gap without new downloads.  
2. **Intel challenger weekend:** Qwen3.8-27B (lead *or* deep slot via existing candidate profile) + Devstral Small 2 **or** Gemma 4 (one download).  
3. **Halo challenger:** Qwen3-Coder-Next mid-quant **or** Devstral Small 2 Q8 (after pin CAIS).  
4. **Deferred pack:** gpt-oss-20b deep control, GLM Flash, DeepSeek-V4.1-Flash, higher-bit Flash-Next — only if steps 1–3 leave an open quality gap.

Each full CAIS pair (routine+complex, ≥1–2 reps) is a **multi-hour** exclusive window; do not parallelize on the same GPU.

---

## 7. Mapping traits → role expectations

| Trait | lead | deep | rocm |
| --- | --- | --- | --- |
| Tool schema adherence | Must pass (default coding front door) | Must pass with reasoning noise | Must pass (tools/code preferred band) |
| Multi-file edit | High | Medium–high | **Highest** |
| Repair-from-tests | High (failed bar once) | High for complex localization | High |
| Context 16k–65k | Required for agent UX | Required + reasoning budget | Required (Halo can keep Q8) |
| Latency tolerance | Medium | Lower priority (already slow) | Medium |
| License sensitivity | Prefer OSI | **Pin already non-OSI-Community** | Prefer OSI |

---

## 8. Sources (URLs)

- CAIS capabilities / ops: repo `inventory/production/cais/capabilities.json`, `docs/design/07-capability-aware-scheduling.md`, `docs/operations/cais.md`
- Fleet auto + live CAIS design: `docs/superpowers/specs/2026-11-22-fleet-auto-cais-routing-design.md`
- Prior CAIS scores: `evaluations/cais/results/README.md`
- Qwen3.6 Apache LICENSE: https://huggingface.co/Qwen/Qwen3.6-35B-A3B/blob/main/LICENSE
- Qwen3.8-Flash-Next Community LICENSE: https://huggingface.co/Qwen/Qwen3.8-Flash-Next/raw/main/LICENSE
- Qwen license survey (Flash-Next MaaS clause): https://openweightlicenses.com/family/qwen
- Devstral Small 2: https://huggingface.co/mistralai/Devstral-Small-2-24B-Instruct-2512
- Devstral 2 123B modified MIT: https://huggingface.co/mistralai/Devstral-2-123B-Instruct-2512/raw/main/LICENSE
- DeepSeek-V4-Flash MIT: https://huggingface.co/deepseek-ai/DeepSeek-V4-Flash
- GLM-4.7-Flash: https://huggingface.co/zai-org/GLM-4.7-Flash
- Gemma 4 Apache announcement: https://opensource.googleblog.com/2026/03/gemma-4-expanding-the-gemmaverse-with-apache-20.html
- gpt-oss-20b: https://huggingface.co/openai/gpt-oss-20b/blob/main/LICENSE · usage policy https://github.com/openai/gpt-oss/blob/main/USAGE_POLICY
- Kimi-K2 modified MIT: https://huggingface.co/moonshotai/Kimi-K2-Instruct/blob/main/LICENSE
- MiniMax-H3 community LICENSE (non-coding): https://huggingface.co/MiniMaxAI/MiniMax-H3/raw/main/LICENSE
- HF sweep snapshot: `research_notes/CAIS fleet model survey/hf_api_sweep.json`

---

## 9. Explicit non-conclusions

- No challenger is declared better than a pin without a **fresh** CAIS assess on the live profile digest.  
- Historical Flash-Next routine grant does **not** survive runtime-image drift.  
- Popularity in `hf_api_sweep.json` (downloads/likes) is a discovery prior only — abliterated Flash forks dominate GGUF download charts and are excluded from the matrix.  
- Next document in this series should record **download digests + candidate profile stubs** for the **L** cells chosen for the next live window.
