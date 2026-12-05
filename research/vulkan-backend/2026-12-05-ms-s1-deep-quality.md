# MS-S1 deep quality comparison — Qwen3.8-27B (Gufo) vs Qwen3.6-35B-A3B MTP Q4 (Vulkan)

Question: does the ~3x faster MoE candidate give up quality against the deployed dense model?

Answer: **no measurable quality gap on this suite.** Both score 23/24 across code, tools, structured
output, instruction following, reasoning, SQL, and 16k/45k long-context retrieval — with different, stable
single misses. The MoE's throughput advantage now has no measured quality cost.

## Method

- Harness: `research/vulkan-backend/deep_quality.py`, 24 deterministic tasks, stdlib only, thinking off,
  temperature 0. Model-written code runs in a child process with a 10 s timeout.
- Categories: 7 executable code tasks (incl. one bug fix), 3 tool tasks (single call, tool choice,
  multi-turn tool loop), 3 structured-output tasks, 3 instruction-following tasks, 4 multi-step reasoning,
  2 SQL tasks executed against in-memory SQLite, 2 long-context needle retrievals (~16k tokens at 70% depth,
  ~45k at 40% depth).
- Engines: Gufo 0.40 (Qwen3.8-27B UD-Q4_K_M + DFlash2) on `10.0.8.6:8101`; Qwen3.6-35B-A3B-MTP-UD-Q4_K_M
  on the local Vulkan b12464 build (`--spec-type draft-mtp --spec-draft-n-max 2`) on `127.0.0.1:8111`.
  One engine per APU; Gufo restored afterwards.

## Results

| category | Gufo Qwen3.8-27B | Qwen3.6-35B-A3B MTP |
|---|---|---|
| code | 7/7 | 7/7 |
| tools | 3/3 | 3/3 |
| structured | 3/3 | 3/3 |
| instruction | 3/3 | 3/3 |
| reasoning | 3/4 | 3/4 |
| sql | 2/2 | 2/2 |
| long_context | 2/2 | 2/2 |
| **total** | **23/24** | **23/24** |

Stable misses (each reproduced 2/2 in a category re-run):

| engine | task | answer | expected |
|---|---|---|---|
| Gufo | anagram: arrangements of LEVEL | 120 | 30 |
| Qwen3.6 MTP | train: 60 km/h x 2.5 h + 80 km/h x 1.5 h | 210 | 270 |

Both pass both long-context needles (exact access code at ~16k and ~45k tokens), including the multi-turn
tool loop and all executable code tasks.

## Interpretation

- **Quality parity on a suite that is materially harder than the 11-task gate**: real code execution,
  multi-step tool use, SQL, and long-context retrieval. The earlier 11/11 result was not hiding a gap.
- The two misses are different arithmetic slips, not a capability difference; each is deterministic for its
  engine. Neither model is reliably better at word-problem arithmetic.
- Combined with the throughput result, the MoE candidate is 2.1x prefill / 3.0x decode at 65k with no
  measured quality loss.

## Caveats

- This is still a synthetic suite, not the Nexus agent workload. It does not exercise long multi-turn
  planning, large codebase edits, or tool-result edge cases at production volume.
- One full run per engine (the reasoning category was repeated 2x each). Other categories are single-run.
- The suite's difficulty ceiling is modest; a difference could appear on harder tasks.

## Recommendation

Proceed to a **controlled cutover trial** rather than a wholesale switch:

1. Declare the MTP worker as a candidate (as was done for the Vulkan A/B) and route one low-risk alias or a
   mirror of `engineering/interactive-rocm` to it.
2. Collect real agent traffic quality (tool success, retries, human corrections) alongside latency/cost.
3. Keep Gufo as the rollback and the deep-context fallback. If real traffic is neutral or better, promote.

## Raw evidence

`evidence/20261205T174400Z/`: `gufo.out`, `mtp.out` (full-suite summaries and failures), and
`gufo-reason-{1,2}.jsonl`, `mtp-reason-{1,2}.jsonl` (stability re-runs). Harness:
`research/vulkan-backend/deep_quality.py`.
