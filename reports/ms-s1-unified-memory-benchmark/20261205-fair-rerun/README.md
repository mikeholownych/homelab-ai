# MS-S1 unified-memory fair throughput rerun — 2026-12-05

Second, better-controlled test of
`profiles/tuning/ms_s1_max_strix_halo_unified_memory.yml` after the first
campaign (`../20261205/`) produced only 20-60 completion tokens per request,
making decode throughput start-up dominated.

## Result — still not promoted

| Side | Decode tok/s (mean ± sd, n=3) | TTFT p50 (mean) | Peak GPU temp |
|---|---|---|---|
| baseline (GTT 61.3 GiB) | 27.95 ± 1.07 | 36.3 ms | 84 °C |
| candidate (GTT 122.7 GiB) | 28.38 ± 2.21 | 33.8 ms | 80 °C |
| delta | **+1.55 %** | −6.9 % (improved) | −4 °C |

The policy gate needs **≥ +3 %** generation throughput and the improvement must
exceed the combined run-to-run spread. +1.55 % is below the gate and inside the
spread, so the candidate is **not promoted**; inventory stays `baseline`.

## Method

- Harness: `roles/benchmarking/files/run_benchmark.py` at commit `02ea4b7`
  (real mode, OpenAI `/v1/completions` against Gufo on `10.0.8.6:8101`).
- Workload: 4096-token deterministic code filler plus a fixed instruction
  suffix, `short` output class capped at **128 new tokens**, concurrency 1,
  **5 measured + 1 warmup** request per run. Three runs per side.
- Baseline measured on the baseline boot, then the candidate profile was
  converged, GRUB regenerated, and the host rebooted before its runs. Same
  model digest, git SHA and harness on both sides.
- Thermal protocol: the APU's edge sensor spikes to ~88-91 °C during a single
  decode burst and falls back to ~36 °C immediately, tripping the default
  90 °C abort. Runs therefore used `--abort-temperature-c 95`, started only
  below 45 °C, and had 120 s between runs. Peaks were 79-84 °C (baseline) and
  79-80 °C (candidate), so the 95 °C ceiling was never reached.
- GPU power remains `UNSUPPORTED` on this amdgpu platform, so the power
  criterion could not be evaluated. A 30-minute soak was not run because the
  throughput gate had already failed; sustained load at this cooling envelope
  also needs duty cycling to stay under the thermal guardrail.

Run ids are recorded in the profile's `benchmark_refs`. Each run directory
contains `metrics.json`, `validity.json`, `summary.json` and `workload.json`;
the full benchmark documents are the side-prefixed `*-l128d-*.json` files.
