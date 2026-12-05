# MS-S1 MoE A/B — Qwen3-Coder-30B-A3B Q8 on Vulkan vs dense Qwen3.8-27B (2026-12-05)

Question: does an MoE model make sense on `ai-ms-s1-max-01`?

Answer: **yes for short/medium context, not at the 65k production depth.** The MoE is 2-3x faster at
1k-16k, but at 65k it converges with Gufo's dense 27B + DFlash2. Best use is a short-context pool, not a
wholesale replacement.

## Setup

- Same host, 61.3 GiB GTT, local Vulkan build `localhost/llama-vulkan:b12464`
  (digest `sha256:9e00b761…`), `-c 65536 -ngl 99 -fa on -np 1`.
- Model: `Qwen3-Coder-30B-A3B-Instruct-Q8_0` (31 GB, MoE 30B total / 3B active), already on disk.
- Harness: `research/capability-mix/harness/engine_bench.py`, thinking off, greedy, cold, 64 tokens.
- Quality: `engine_quality.py`, the same 11-task deterministic gate (including the tool call).

## Results (prefill tok/s / decode tok/s / TTFT s)

| depth | dense HIP | dense Vulkan | **MoE Coder Vulkan** | Gufo dense + DFlash2 |
|---|---|---|---|---|
| ~1k | 395 / 12.9 / 2.6 | 334 / 12.9 / 3.0 | **1373 / 59.6 / 0.74** | 455 / 28.0 / 2.2 |
| ~16k | 376 / 12.3 / 41.6 | 396 / 12.6 / 39.5 | **1162 / 43.2 / 13.5** | 627 / 28.9 / 25.0 |
| ~45k | 307 / 11.2 / 143.3 | 340 / 11.3 / 129.4 | **612 / 28.3 / 71.8** | 536 / 25.2 / 82.1 |
| ~65k | 273 / 10.5 / 232.3 | 314 / 10.7 / 202.1 | 469 / 22.9 / 135.3 | **505 / 21.6 / 125.7** |

MoE vs Gufo (production engine):

| depth | prefill | decode | TTFT |
|---|---|---|---|
| 1k | **3.0x** | **2.1x** | **-66%** |
| 16k | **1.9x** | **1.5x** | **-46%** |
| 45k | **1.14x** | **1.12x** | **-13%** |
| 65k | 0.93x | 1.06x | +8% (worse) |

MoE vs dense Vulkan (same backend/build): decode 4.6x / 3.4x / 2.5x / 2.1x; prefill 4.1x / 2.9x / 1.8x / 1.5x.

## Quality and thermal

- Quality gate: **11/11 passed, no failures** (`quality.out`).
- Peak GPU temp 67 °C; temperatures lower than the dense runs at 1k-16k (38/45 °C vs 41/58 °C).
- 31 GB weights + 64k KV fit in the 61 GiB GTT with headroom.

## Interpretation

- **Short/medium context is a different regime.** With ~3B active parameters the MoE decodes 2x faster and
  prefills 2-3x faster, with two-thirds less TTFT at 1k. That is the interactive/agent-turn regime.
- **At 65k the advantage disappears.** Long-context prefill is compute-bound and MoE expert routing costs
  more there, while Gufo's DFlash2 speculative decoding recovers ~2x decode for the dense model. The MoE
  still decodes +6%, but at -7% prefill and +8% TTFT. Not a win.
- The MoE ran **without speculative decoding**. A matched MTP/drafter could extend its lead at every depth
  (the guide's Qwen3-Next 80B MTP reached 83.6 t/s on HIP vs ~50 direct), so this is a lower bound on MoE
  throughput, not a ceiling.

## Recommendation

1. **Add, don't replace.** Keep Gufo for long-context agent sessions and add a short/medium-context MoE
   pool (Coder 30B is already on disk and 11/11). Route by context/request shape.
2. If a single engine is preferred, Gufo is still the better 45-65k choice; the MoE wins below ~32k.
3. Next experiment with real upside: a **larger MoE with speculative decoding** (e.g. Qwen3.8-Flash-Next at
   a Q4-class quant, which already passed 11/11 on the 5820 deep pool) or an MTP-enabled Coder build.
4. Caveat: Coder is code-specialized. The 11-task gate passes, but a general-purpose MoE of the same family
   is the safer quality match for mixed agent work.

## Raw evidence

`evidence/20261205T165514Z/`: `raw-{1000,16000,45000,65000}.jsonl`, `quality.out`, `thermal.txt` (peak 67 °C),
`metadata.txt` (harness/quality sha256, model, ctx, command). Note one operational detail: a manual
`podman run` needs `--network host`, or the server binds inside the container namespace and is unreachable.

See also: `2026-12-05-ms-s1-qwen36-moe-mtp.md` — a Q4 35B-A3B MoE with MTP does **not** converge at 65k
and beats Gufo by ~3x decode. The "converges at 65k" result here is specific to this Q8 30B model.
