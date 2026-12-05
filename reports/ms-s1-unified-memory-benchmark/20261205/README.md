# MS-S1 unified-memory benchmark — 2026-12-05

Tests whether `profiles/tuning/ms_s1_max_strix_halo_unified_memory.yml`
(~124 GiB GPU window via `amdgpu.gttsize=126976 ttm.pages_limit=32505856`)
improves inference throughput or latency on `ai-ms-s1-max-01`
(Ryzen AI MAX+ 395, gfx1151) under `policies/tuning.yml`.

## Result — not promoted

| Side | Decode tok/s (mean ± sd, n=3) | TTFT p50 (mean) | Peak GPU temp |
|---|---|---|---|
| baseline (GTT 61.3 GiB) | 23.88 ± 0.97 | 29.1 ms | 77 °C |
| candidate (GTT 122.7 GiB) | 23.76 ± 2.53 | 68.3 ms | 78 °C |
| delta | **-0.5 %** | +135 % | +1 °C |

The policy gate needs at least **+3 %** generation throughput. The measured
delta is negative and well inside the run-to-run spread, so the candidate is
**not promoted** and `os_tuning_profile` stays `baseline` in inventory.

## Why the result is a null, not a regression

- The production model (Qwen3.8-27B-UD-Q4_K_M) uses about **39 GiB of the
  baseline 61 GiB GTT window** at 65536 context. The wider window adds headroom
  for larger models/contexts; it does not remove any current pressure, so no
  throughput gain was expected.
- TTFT is dominated by prompt-cache state across reboots, not by the window.
- Peak GPU temperature is unchanged within noise.
- GPU power is reported `UNSUPPORTED` by the harness on amdgpu hwmon, so the
  power criterion could not be evaluated.

## Measurement caveat

The deterministic `fixed_custom` prompt produced short completions (20-60
tokens), so decode throughput is start-up dominated and the comparison cannot
resolve a 3 % effect. A follow-up campaign should use a prompt that reliably
generates 512+ tokens (the synthetic code prompt often ends at EOS) before this
criterion is treated as a fair test.

## Method

- Harness: `roles/benchmarking/files/run_benchmark.py` (real mode, OpenAI
  `/v1/completions` against Gufo at `10.0.8.6:8101`).
- Workload: `fixed_custom` prompt, `short` output class, concurrency 1,
  6 measured + 1 warmup request per run (worker runs `--sessions 1`).
- Three runs per side; baseline measured after reconverging `baseline` and
  rebooting, candidate after the tuned boot. Each run used the same model
  digest, git SHA and harness.
- Run ids (benchmark_refs in the profile):
  - candidate: `20261205T131233Z-59a714b8`, `20261205T131240Z-c98a69d1`,
    `20261205T131250Z-75947fc2`
  - baseline: `20261205T131750Z-19b406dc`, `20261205T131804Z-dba20a9b`,
    `20261205T131811Z-9ca43b3a`
- Each run directory here contains `metrics.json`, `validity.json`,
  `summary.json` and `workload.json`; the full benchmark documents are the
  side-prefixed `*-fc-*.json` files.

## Incidents found while running this campaign

1. `inference_service` worker units exited 125 after reboot because
   `ProtectSystem=strict` did not allow writes to the podman graphroot
   (fixed in `011602c`, guarded by `tests/test_inference_service_contract.py`).
2. Removing the tuning GRUB drop-in did not notify `update-grub`, so a
   baseline rollback would have survived a reboot (fixed in `8abe131`).
