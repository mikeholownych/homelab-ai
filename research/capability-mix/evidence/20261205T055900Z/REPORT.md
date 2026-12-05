# Engine and model re-evaluation — 2026-12-05

Authorization: operator instruction "complete all tests now, decide engine and model choices based on
performance and quality". This report records the measured results, the per-host decision, and the
integration work each winning engine needs. No inventory, gateway, route or production unit file was
changed by the tests.

## Method

- Same client on every arm: `harness/engine_bench.py` (cold nonce prompt, streaming, greedy,
  thinking off, 64 tokens out). Depth = synthetic filler sized to ~N tokens; the server's own
  `usage`/`timings` is authoritative.
- TTFT = first content token. decode = completion tokens / (wall − TTFT). Prefill = prompt tokens / TTFT.
- One engine resident at a time on the tested GPU. Production workers stopped under the recorded
  window procedure (idle gate, reconcile paused, restore trap) and verified back on their ports.
- Quality: `harness/engine_quality.py`, 11 deterministic tasks (arithmetic, GSM8K-style, JSON shape,
  instruction following, three executable Python functions, one tool call). Not a benchmark; a
  regression gate.
- Windows: 2026-12-05 05:03–06:0x UTC. Evidence in `evidence/20261205T055900Z/`.

## MS-S1 (`ai-ms-s1-max-01`, Strix Halo 395, 122 GiB, GTT 65.9 GB) — Qwen3.8-27B

Thinking off, greedy, cold prompts, 64 tokens out. `prefill / decode / TTFT`.

| depth | llama.cpp HIP (UD-Q4_K_M, production) | Halogen 0.21.0 (ht4) | Gufo 0.40.0 (UD-Q4_K_M + DFlash2) |
|---|---|---|---|
| ~1k | 395 / 12.9 / 2.6 s | **677 / 37.6 / 1.5 s** | 455 / 28.0 / 2.2 s |
| ~16k | 376 / 12.3 / 41.6 s | **706 / 29.5 / 22.2 s** | 627 / 28.9 / 25.0 s |
| ~45k | 307 / 11.2 / 143.3 s | **571 / 22.7 / 77.0 s** | 536 / 25.2 / 82.1 s |
| ~65k | 273 / 10.5 / 232.3 s | **512 / 18.4 / 123.9 s** | 505 / 21.6 / 125.7 s |
| quality | 11/11 | 11/11 | 11/11 |

Ratios against the deployed engine at 65k: Halogen 1.88× prefill, 1.75× decode, TTFT −47%.
Gufo 1.85× / 2.06× / TTFT −46%. At 45k Gufo is the faster decoder (25.2 vs 22.7); Halogen is the
faster reader and much faster on short prompts.

## 5820 GPU 0 (`ai-5820-01`, 2× Arc Pro B65 32 GB, 8 cores, 61 GiB) — Qwen3.8-27B lead

| depth | llama.cpp SYCL (UD-Q4_K_M, production) | vLLM XPU 0.34 (RedHat INT4, no MTP) | vLLM XPU 0.34 (INT4 + MTP-3) |
|---|---|---|---|
| ~1k | 663 / 16.4 / 1.5 s | 1001 / 30.1 / 1.0 s | **1140 / 48.5 / 0.9 s** |
| ~16k | 796 / 13.7 / 19.7 s | **1015 / 29.1 / 15.4 s** | 998 / 41.7 / 15.7 s |
| ~45k | 737 / 10.4 / 59.7 s | **818 / 27.1 / 53.7 s** | 796 / 36.6 / 55.2 s |
| ~65k | not measured | **717 / 25.9 / 88.4 s** | 695 / 32.8 / 91.3 s |
| quality | 11/11 | 11/11 (`qwen3_coder` parser) | same server |

MTP-3 costs a few percent of prefill and buys 20–35% decode. At 45k: 3.5× decode, 1.08× prefill,
TTFT −7%. At 1k: 3.0× decode, 1.7× prefill.

**Tool parser:** `hermes` and `qwen3_xml` returned no tool call (10/11; every other task passed).
`--tool-call-parser qwen3_coder` returned a valid `calculator` call and took the arm to **11/11**.
That parser is required for this checkpoint. (A no-parser probe returned HTTP 400 because vLLM
requires `--enable-auto-tool-choice` plus a parser to accept `tools`; it added no information.)

## 5820 GPU 1 — Qwen3.8-Flash-Next GSQ-RCO IQ1_M (deep pool)

| depth | llama.cpp SYCL (production) | Strata 0.2.27 (pack built from the same files) |
|---|---|---|
| ~1k | 127 / 19.7 / 8.0 s | 50 / 24.0 / 20.3 s *(cold first request; warm-up)* |
| ~16k | 503 / 17.5 / 31.1 s | **1749 / 38.4 / 8.9 s** |
| ~45k | 315 / 14.2 / 139.3 s | **1887 / 37.7 / 23.3 s** |
| quality | not re-run this window | 11/11 |

At agent depth: 6.0× prefill, 2.7× decode, TTFT 23 s vs 139 s. Strata's 1k row is the first request
after engine start and is excluded (the same warm-up appears in the control: 8 s at 1k). The Intel
build ran MTP (draft acceptance 6/10 on the 45k case), contrary to the older vendor note that MTP was
AMD-only.

## Decisions

1. **MS-S1 engine: Gufo** (`ghcr.io/gufo-org/toolboxes/gufo-runtime`, model unchanged: existing
   `Qwen3.8-27B-UD-Q4_K_M`, draft `Qwen3.8-27B-DFlash2-Q4_K_M`). At the depths this host serves
   (45–65k) it is the fastest decoder (2.0–2.1× the deployed engine) with prefill within 1–7% of
   Halogen, and it keeps the qualified GGUF plus an MIT engine. Halogen is the fastest short-context
   engine (37.6 tok/s at 1k vs 28.0) and slightly faster prefill, but it is a closed binary on its own
   checkpoint and is 10–15% slower at agent depth; not worth the ops cost as the default. Keep Halogen
   as an option for a short-turn alias only.
2. **5820 GPU 0 engine: vLLM XPU + RedHat INT4 + MTP-3** (adopt, with `--tool-call-parser
   qwen3_coder`). It is the only configuration that fixes this pool's decode (3.5× at depth) without
   losing prefill, and it passes the same 11/11 quality gate as the deployed engine.
3. **5820 GPU 1 engine: Strata, conditional on integration.** 6× prefill and 2.7× decode at agent
   depth with 11/11 quality on the deployed IQ1_M. Adoption needs a gateway engine adapter and a
   qualification record; if that is not worth the ops cost now, the fallback is to keep llama.cpp and
   revisit when the upstream IQ1_M kernels improve.
4. **Model choices:** no model swap on MS-S1 (Gufo runs the existing UD-Q4_K_M). New artifact on the
   5820 lead only if vLLM is adopted (`RedHatAI/Qwen3.8-27B-INT4`, revision
   `23af0959d2c3a48290e57392f450dfcdce98246f`). Flash-Next IQ1_M stays; Strata builds a pack from the
   same two files.

## Integration gaps (before any cutover)

- **Gufo**: ignores API keys, so it must stay loopback-only with the gateway as the auth boundary.
  It exposes `/props`, `/slots`, `/metrics`; verify `/props` carries `chat_template_caps` for the
  gateway's tool/reasoning declarations, otherwise add verified-capability evidence. Health probe uses
  `/v1/models` (works).
- **vLLM**: `engine: vllm` adapter exists and publishes engine stats; the adapter declares only
  `structured_output`, so `tools` needs a verified capability record (the arm passed, so the evidence
  is available). Prompt counting uses `/tokenize` (vLLM's body differs; may report unknown, which is
  tolerated). Start flags must include `--enable-auto-tool-choice --tool-call-parser qwen3_coder`.
- **Strata**: new engine identity; confirm `/metrics`/`/slots`/`/props` support, the model id, and the
  tool protocol before writing an adapter. Treat as its own qualification task.
- Pin every image/artifact by digest (see report evidence) and record rollback to the current units.

## Limits

- One run per point, cold prompts, 64 tokens out, thinking off, no concurrency. Concurrency and
  long-generation behaviour were not measured; the earlier 8-concurrent B70 result suggests vLLM
  batches well, but that is not tested here.
- `~1k` Strata is warm-up and excluded; the first request after any engine start is slower.
- The 5820 worker1 control has no 65k point (the 64k control request completed but was not logged
  before the file was collected); its 45k point is the comparison used.
- Windows ran with production traffic paused; gateway fallback kept the other pool serving.

## Evidence

`evidence/20261205T055900Z/` — per-arm JSONL, window logs, quality results. Digests:
llama.cpp HIP `sha256:9c44da4d…`, SYCL `sha256:6cd97c37…`, Halogen `sha256:382e8296…` + ht4
`sha256:cd2570dc…`, Gufo `sha256:5879bce8…`, vLLM `sha256:a49fe492…` + INT4 revision above, Strata
0.2.27 / engine 0.1.73.
