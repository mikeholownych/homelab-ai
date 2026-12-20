# CAIS failure RCA and recommendation-only IOQ candidates (2026-12-20)

Scope: three CAIS failure modes observed during the 2026-12-19/20 requalification batch.
This pass is **diagnosis only**: no production worker flags, routing rules, timeouts, or hosts were modified.
Recommendations are schema-valid `recommendation_only` candidates under this directory and require operator review,
CAIS grant, and offline release signature before any promotion.

## Inputs

- CAIS bundles:
  - `evaluations/cais/results/batch-20261220T001718Z/coding.complex-ae49af3be398-20261220T012628Z.json` (MiniCPM5 complex)
  - `evaluations/cais/results/batch-20261220T001718Z/coding.routine-ed973b193da4-20261220T022451Z.json` (direct Loom routine)
  - `evaluations/cais/results/batch-20261220T001718Z/coding.complex-ed973b193da4-20261220T023713Z.json` (direct Loom complex)
  - `evaluations/cais/results/batch-20261220T034741Z/coding.routine-ed973b193da4-20261220T034752Z.json` (peer Loom routine)
  - `evaluations/cais/results/batch-20261220T034741Z/coding.complex-ed973b193da4-20261220T035423Z.json` (peer Loom complex)
  - `evaluations/cais/results/batch-20261219T211746Z/coding.routine-935587187e4b-20261219T211750Z.json` and
    `evaluations/cais/results/batch-20261219T221343Z/coding.routine-935587187e4b-20261219T221347Z.json` (deep routine)
- Live gateway evidence chains fetched under leases:
  - `/tmp/opencode/ioq-live/evidence-ai-5820-01.jsonl` (28,192 records)
  - `/tmp/opencode/ioq-live/evidence-ai-ms-s1-max-01.jsonl` (53,387 records)
  - combined snapshot `/tmp/opencode/ioq-live/combined-evidence.jsonl` (81,579 lines) used for `scripts/ioq-extract-corpus`
- Live IOQ artifacts:
  - corpus `evaluations/ioq/results/corpus-live-20261220T054659Z.json` (500 records, sanitized)
  - diagnosis `evaluations/ioq/results/diagnosis-20261220T054717Z/diagnosis-report.json`
  - metrics query through tunnel to VictoriaMetrics: max power 45.34 W, max temperature 48 C, energy ratio 0.697553,
    thermal delta -17.0 C; automatic IOQ rules A/B/C did not trigger, so the three RCA candidates below are explicit
    operator-review recommendations bound to the same spec/release baseline.

## RCA-1: MiniCPM5 SYCL worker crash and SYCL JIT flash-attention failure

**Evidence**

- `aihost-llama-gpu0.service` ran `-ngl 99 --jinja -fa on -b 4096 -ub 2048 --metrics --lazy-mode on --cache-ram 8192
  --device SYCL0 --parallel 2` with `-c 131072` and no `--cache-type-k/v`.
- Gateway evidence chain: at `2026-12-20T01:57:17.252793+00:00`, request `9e06466e-f47b-4bf2-84f1-86c74156ad6c`
  on `b0-live-minicpm5-gpu0` recorded `execution_failed` with `failure_class=provider`, `error=ProviderError`.
- Immediately after, `aihost-dual-gpu-watchdog` requested recovery on repeated gateway failures
  (`01:58:04`, `01:58:34`, `01:59:05`), and each worker start aborted in the SYCL stack:
  `IGC: Internal Compiler Error: Termination request sent to the program`,
  `Exception caught ... ggml-sycl.cpp line 6717`, `Error OP FLASH_ATTN_EXT`.
- systemd reached `start-limit-hit` at `01:59:05`; the service restarted at `03:12:14`, loaded the model by `03:16:21`,
  and returned active with `NRestarts=0`.
- The complex bundle shows `H09-ledger-root-cause` and `H10-perf-report` rep0 plus all rep1 tasks ending in
  `transport failure` retries and `infra_error` after the crash; the bundle was correctly not granted.

**Root cause**

The active SYCL worker could not restart because the Intel graphics compiler failed while JIT-compiling the
`FLASH_ATTN_EXT` kernel under `-fa on` at the 131072-token / 2-slot configuration. The initial provider failure
triggered watchdog restarts, and the repeated IGC compile abort exhausted systemd's start limit, removing the
minicpm5 pool until the later manual/reconciled restart.

**Candidate**

`candidate-ioq-rca-minicpm5-sycl-flash-attn-ea03dca3a1fc.json` (`engine_flags`, target
`ai-5820-01/minicpm5/b0-live-minicpm5-gpu0`): evaluate `-fa off` with rollback to `-fa on`, preserving context and
slot flags. Requires operator review and paired CAIS validation; not applied.

## RCA-2: Loom gateway peer forces reasoning off across the child gateway boundary

**Evidence**

- `ai-5820-01` alias `engineering/qwen4-loom` is configured as
  `{pool: loom, reasoning: {mode: "off", answer_allowance: 8192}}` in `inventory/production/host_vars/ai-5820-01.yml`.
- The remote child `ai-ms-s1-max-01` alias `engineering/qwen4-loom` is
  `{pool: loom, reasoning: {mode: "on", budget: 4096, answer_allowance: 8192}}`; the direct worker profile records
  `reasoning_budget: 4096`.
- `OpenAIProviderAdapter.complete()` translates the outer gateway's effective `enable_thinking` boolean into
  `reasoning_effort` (`none` when disabled) before calling the child gateway. The outer alias therefore forces the
  child to disable its otherwise-on 4096 reasoning policy.
- Peer bundles record `reasoning_budget: null`, and compared with direct:
  - routine direct 23/24 trial passes vs peer 19/24 (`T08`, `T10`, `T11` failures, all `stop`);
  - complex direct 17/20 vs peer 11/20 (nine failed trials, all `stop`);
  - peer runs were much faster/lower latency with zero infra errors, consistent with thinking being suppressed.
- Bundle identity mismatch was already fixed (profile uses outer alias `model_id=engineering/qwen4-loom` and
  `hardware_class=amd-ryzen-ai-max-plus-395-radeon-8060s`); the remaining failure is policy parity, not transport.

**Root cause**

The peer route's outer reasoning policy (mode off) overrides the child gateway's reasoning-on/4096 policy via
`reasoning_effort=none`. CAIS peer trials therefore do not exercise the same reasoning behavior as the direct
MS-S1 worker and underperform statistically.

**Candidate**

`candidate-ioq-rca-peer-reasoning-policy-05c1ba12f248.json` (`routing_policy`, target
`ai-5820-01/loom/ms-s1-hrx-loom-qwen4-peer`): align the outer `engineering/qwen4-loom` alias to
`{mode: "on", budget: 4096, answer_allowance: 8192}` with rollback to `{mode: "off", answer_allowance: 8192}`.
Not applied.

## RCA-3: Deep routine output-limit truncation and genuine logic failures

**Evidence**

- Deep routine bundles (`Strata 0.1.73`, `qwen3.8-flash-next-coder-iq1_m`, `reasoning_budget: 4096`) failed:
  - `T11-test-generation` both reps: all three attempts `output_limit` (finish_reason `length`), final test file
    truncated (~11.8 KB), `max_context_tokens ≈ 17,050`;
  - `T07-parse-duration`: rep0 two `output_limit` then `stop`, rep1 passed;
  - `T02-money`: both reps failed with three `stop` each and near-identical final files (~2.0 KB `money.py`),
    a genuine logic failure rather than transport;
  - all other tasks passed; deep complex passed 18/20 with only `H07-sqlite-rebuild` failing both reps with `stop`.
- The engine request path caps completion at the client's explicit `max_tokens=8192`; gateway evidence records
  `termination=output_limit`, `finish_reason=length`, and `reasoning_budget_exhausted=false` for these generations.
- The installed Strata launch profile (`roles/strata_worker/files/ai-5820-01-iq1_m-64k.json`) has no reasoning-budget
  CLI flag; the gateway reasoning budget is the only configured limit, so reasoning and final answer share the
  8192-token completion cap requested by the qualification suite.

**Root cause**

`T11-test-generation` (and intermittently `T07-parse-duration`) hit the 8192-token per-response completion cap while
producing reasoning plus a long file payload, so the final file is truncated and fails validation. `T02-money` is a
separate model logic-quality failure, not an infrastructure defect.

**Candidate**

`candidate-ioq-rca-deep-output-limit-fc13e07d6482.json` (`reasoning_budget`, target
`ai-5820-01/deep/b0-live-strata-deep-worker`): evaluate lowering the `engineering/deep` reasoning budget from 4096 to
2048 to leave more of the 8192-token completion cap for the answer, with rollback to 4096 and CAIS revalidation.
Not applied.

## IOQ corpus summary

From `evaluations/ioq/results/corpus-live-20261220T054659Z.json` (500 sanitized records; no prompt/response text):
overall accept rate 0.86, accepted task efficiency 0.07718, first-pass accept rate 0.86, retry penalty 0.036.
By pool: deep accept 0.99115/efficiency 0.056408; lead 0.964912/0.052725; loom 0.890909/0.104634; minicpm5
0.884298/0.095635; rocm 0.9/0.47476. The automatic rule thresholds produced no IOQ candidates, so the three
candidates here are the explicit surgical RCA outputs.
