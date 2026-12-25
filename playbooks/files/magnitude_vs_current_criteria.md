# magnitude vs current homelab-ai engines: criteria (fixed 2026-12-24, before any comparison run)

Lanes are decided separately.

| Lane | Current engine | Weights (same file for both engines) | GPU |
|---|---|---|---|
| Ornith | llama.cpp SYCL, `--parallel 1`, ctx 65536 | Ornith-1.5-35B-Q4_K_M.gguf | 0 |
| Flash-Next | Strata 0.2.27 SYCL, ctx 65536 | Qwen3.8-Flash-Next-GSQ-RCO-IQ1_M (2 shards) | 1 |

## Hard gates (any failure = keep the current engine)
1. Loads the exact production GGUF on one B65 and serves a 64k context.
2. OpenAI chat completions with streaming, tool calls and separated reasoning; reasoning can be bounded.
3. Tool-call cases passed: no fewer than the current engine, same cases, same sampling (temperature 0).
4. No crash, hang or non-finite output during the runs.

## Performance (only if the gates pass)
Workload: multi-turn agent conversations at about 4k, 16k and 48k prompt tokens; first turn (cold) and a follow-up turn (prefix reuse); 1 and 4 concurrent requests.

Adopt if end-to-end latency (geometric mean over shapes) is at least 20% lower AND no single shape is more than 10% slower.
Keep the current engine otherwise.

Latency per cell = time to first token + 255 x seconds per output token, so unequal output lengths do not skew it.
Client: bench_openai.py, temperature 0, 2 repetitions, engine defaults otherwise.

## Also recorded, not part of the threshold
Load time, VRAM held, operational cost of adoption (a new service role, gateway contract, qualification, rollback).
magnitude is measured at commit cdae2e08 (upstream 0db32981 plus the unpushed 8x16x16 patch).
