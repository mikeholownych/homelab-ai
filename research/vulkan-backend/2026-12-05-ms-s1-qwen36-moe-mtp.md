# MS-S1 large-MoE + MTP — Qwen3.6-35B-A3B MTP Q4 on Vulkan vs Gufo dense (2026-12-05)

Question: does a larger MoE with speculative decoding make sense on `ai-ms-s1-max-01`?

Answer: **yes — this is the configuration that beats Gufo at production depth.** 2.1x prefill and 3.0x
decode at 65k, 11/11 quality, 70 °C peak. Unlike the 30B Q8 MoE, it does not converge with Gufo at long
context.

## Setup

- Local Vulkan build `localhost/llama-vulkan:b12464` (`sha256:9e00b761…`), `-c 65536 -ngl 99 -fa on -np 1`.
  The image is the same llama.cpp revision as the HIP engine.
- Model: `Qwen3.6-35B-A3B-MTP-UD-Q4_K_M` (21.1 GB, MoE 35B total / 3B active, built-in MTP head),
  copied from `ai-5820-01`; sha256 verified on both hosts:
  `0b21525e972670ed59e1812e170b27c26355381f0656ecc4e25617ece7dac58b`.
- Speculative: `--spec-type draft-mtp --spec-draft-n-max 2` (the model's own MTP head; no sidecar).
- Harness: `engine_bench.py`, thinking off, greedy, cold, 64 tokens. Quality: `engine_quality.py` (11 tasks).

## Results (prefill tok/s / decode tok/s / TTFT s)

| depth | Gufo dense 27B + DFlash2 | Qwen3.6-35B-A3B Q4, no spec | **Qwen3.6-35B-A3B Q4, MTP-2** |
|---|---|---|---|
| ~1k | 455 / 28.0 / 2.2 | not measured | **993 / 77.2 / 1.0** |
| ~16k | 627 / 28.9 / 25.0 | 1636 / 57.0 / 9.6 | **1518 / 80.7 / 10.3** |
| ~45k | 536 / 25.2 / 82.1 | not measured | **1255 / 70.0 / 35.0** |
| ~65k | 505 / 21.6 / 125.7 | 1146 / 45.4 / 55.4 | **1076 / 64.7 / 59.0** |

MTP vs matched no-spec, same model/context:

| depth | prefill | decode |
|---|---|---|
| 16k | 1636 → 1518 (-7%, within run variance) | 57.0 → **80.7 (+42%)** |
| 65k | 1146 → 1076 (-6%) | 45.4 → **64.7 (+43%)** |

MTP-on vs Gufo at production depth (65k): **2.13x prefill, 3.0x decode, TTFT −53%**.

Context: the 30B-A3B Q8 MoE (previous test) measured 469 / 22.9 / 135.3 at 65k. The difference is mostly
weight bandwidth (Q4 vs Q8) plus this model's prefill behaviour, not MTP alone — the no-spec row already
beats Gufo.

## Quality and thermal

- Quality gate: **11/11 passed, no failures** with MTP on.
- Peak GPU temp 70 °C (65k run); 1k/16k stayed at 39/46 °C.
- 21 GB weights + 64k KV fit comfortably in the 61 GiB GTT (Gufo co-residency was not tested; all runs
  were one engine per APU).

## Interpretation

- **The earlier "MoE converges at 65k" conclusion was quant- and model-specific.** Qwen3-Coder-30B Q8 is
  bandwidth-heavy; a Q4 35B-A3B keeps the MoE decode advantage all the way to 65k and its prefill does not
  collapse with context.
- MTP adds ~42% decode at both 16k and 65k on Vulkan, consistent with the guide's Qwen3.6 rows (Vulkan MTP
  helped Qwen3.6 while it regressed on Qwen3-Next 80B — this is model-specific and must be measured).
- The measured advantage is large enough to justify a real cutover evaluation, not just a second pool.

## Recommendation

1. **Trial this as the MS-S1 primary.** It is the first configuration that beats Gufo by ~3x decode at the
   depth the agent workload uses, with 11/11 on the deterministic gate.
2. **Deepen quality before cutover.** Done in `2026-12-05-ms-s1-deep-quality.md`: both engines score 23/24 on a
   harder 24-task suite (executable code, tool loops, SQL, 16k/45k long context) with different stable misses,
   so there is no measured quality gap. Remaining step is a controlled trial on real agent traffic.
3. Keep Gufo as the rollback. If the deeper eval is neutral or better, switch; if Qwen3.6 loses on quality,
   keep Gufo and use this MoE as a short/medium-context pool.
4. If adopted, pin the model sha and the Vulkan image digest in inventory, and record `--spec-type draft-mtp`
   plus the MTP acceptance in the gateway capability evidence.

## Raw evidence

`evidence/20261205T172000Z/`: `mtp-on-*.jsonl` (1k/16k/45k/65k), `mtp-off-*.jsonl` (16k/65k control),
`quality-on.out`, `thermal-on.txt`, `thermal-off.txt`, `metadata.txt` (model sha, harness sha, ctx, flags).
Operational note: manual `podman run` needs `--network host`.

## Trial deployment (2026-12-05)

Wired as a declared, coexisting worker rather than a replacement:

- `llama-vulkan-qwen36-mtp.service` on `127.0.0.1:8112`, context **32768** (reduced from the measured 65536
  to leave APU headroom beside Gufo), `--spec-type draft-mtp --spec-draft-n-max 2`, API-key protected.
- `llama_cpp_vulkan_coexist: true` permits this one pairing; every other engine combination is still refused.
- Gateway: pool `moe`, alias `engineering/interactive-moe`, route before `default`, fallback `rocm`; Gufo
  keeps `engineering/interactive-rocm` and `default`. `orchestrator_gateway_production_worker_count: 2`.
- Live state: Gufo + MTP both active, GTT 49.9 of 65.9 GiB (≈16 GiB headroom), 27 °C idle, gateway healthy
  with both workers; `/v1/models` reports `tools` and `structured_output` for both aliases.
- Tool/structured capability evidence is recorded for the model digest
  `sha256:0b21525e…` from the deep-quality run.

### Trial client pass (2026-12-05 18:18Z)

Six representative requests through the TLS gateway to each alias; all passed 6/6 (chat, SSE streaming,
tool call, structured JSON, executable code, 8k-context needle):

| task | interactive-moe | interactive-rocm (Gufo) |
|---|---|---|
| chat | 0.31 s | 0.65 s |
| stream (TTFT) | 0.26 s (0.115 s) | 0.59 s (0.309 s) |
| tool call | 1.12 s | 1.61 s |
| structured JSON | 0.27 s | 0.75 s |
| code | 0.37 s | 0.88 s |
| 8k needle | 3.86 s | 9.80 s |
| **total** | **6.19 s** | **14.28 s** |

Gateway telemetry over the pass (two samples): MoE 1,327 prompt tok/s and 103.8 gen tok/s vs Gufo 546 and
45.0 — ~2.4x and ~2.3x, consistent with the isolated benchmark at short context. Native llama.cpp exposes
no completion counter or latency histograms, so the gateway now fills those from its own per-worker
observations (`e8e4180`): `/health` shows `requests_completed_total` with `source: gateway` and a TTFT
histogram for this worker (verified: 1 request, count 1; the streaming path also observes TTFT).

### Scheduled telemetry

- `MS-S1 MoE trial telemetry sample` (automation `aut_2476e1408001oxW9xEow1IpNSo`): every 15 minutes appends
  both workers' status and engine counters to `evidence/moe-trial/telemetry.jsonl`.
- `MS-S1 MoE trial daily summary` (`aut_2476e14a1001mNNY0nMIK58p7i`): daily 09:00 UTC writes
  `evidence/moe-trial/daily-YYYY-MM-DD.md`.
- Scripts: `scripts/moe_trial_telemetry.py` (sample/summary) and `scripts/moe_trial_client_pass.py`.
  The telemetry token is `operator` (monitoring scope); the client pass uses `nexus` (workload).

