# L-Flash-Next engine gap (5820, GPU 1)

**Status: PROPOSED — not authorized.** No host, inventory, gateway or routing change until the operator
authorizes a bounded window. This is the task proposal, including the cheap first arm and the gate that
can close it without touching the host.

Trigger: Capitella, "Intel Arc Pro B70: Qwen3.8 on One and Two GPUs with vLLM, llama.cpp and Strata"
(2026-11-02), reviewed 2026-12-05 against the deployed worker2 configuration.

## Question

Worker2 serves `Qwen3.8-Flash-Next-GSQ-RCO-IQ1_M` on llama.cpp SYCL at 65k with `--lazy-mode` and an
8 GiB prompt cache. At 64k the video measured 170 tok/s prefill and 21 tok/s decode for llama.cpp+SYCL,
versus 843 tok/s and 69 tok/s for Strata (2×B70). Is that gap engine/kernel, as our own audit predicted,
or is it the IQ1_M file?

## What is already known here

- `research/sycl-optimization/evidence/audit-strata-void.md` predicted the gap is (a) IQ1_M lacking a
  reordered MMVQ kernel in ggml-sycl and (b) MTP acceptance, **not** raw kernel bandwidth, and said
  Strata itself is not needed to test that.
- The same audit records Strata's declared B65 support (`8086:e222`, `bmg-g31`, 32 GB), so the card is
  in scope even though the vendor tests on AMD and the Intel port is community-reported.
- The B65 MTP A/B (`window3/README.md`) found **no** gain from MTP on llama.cpp (68.7 vs 71.7 tok/s), so
  MTP is not the expected fix here; prefill is.
- Worker2's file is a pruned 256-expert GSQ-RCO IQ1_M (29.6 GB resident + 28.8 GB n-gram table mmap'd).
  Strata uses its own pack format; a pack for this exact pruned model may not exist.

## Hypotheses

- **H1** a newer llama.cpp HEAD with the IQ1_M reorder/MMVQ kernels closes part of the 5× prefill gap.
- **H2** residual gap is speculation acceptance, not kernels (test with and without a drafter).
- **H3** Strata's 843 tok/s is partly its native, non-HTTP client and partly a different quant; an HTTP
  measurement on our file would be lower.
- **H4** no Strata pack exists for GSQ-RCO-256, making the Strata arm untestable on this host today.

## Gates (stop at the first failure)

**G0 — feasibility, no host change.** Answer from artifacts alone:
1. Does a Strata-compatible pack of Qwen3.8-Flash-Next exist (any quant, ≤32 GB resident), what license
   and revision, and does Strata's current build declare B65/`bmg-g31` support? If no pack: record H4 and
   close the Strata arm.
2. Does the pinned llama.cpp image (or a newer HEAD build) contain the IQ1_M reorder/MMVQ path? Check the
   build log line the audit names (`fg_pick_combo` and the reorder selection), or the upstream commits.
   If not, the HEAD arm is also moot — document and close.
3. Record the exact artifact hashes against the 404 GB free on `/var/lib/local-ai`.

**G1 — load and correctness (only if G0 passes).** Load worker2's current IQ1_M on GPU 1 at production
flags on research port `18121`; KL divergence vs the deployed build (n_seq=1, 3×2048 chunks) within the
build's noise; one coherent 4k reply (IQ1_M has a history of repetition/truncation on SYCL); tool call
round-trip; no OOM at 65k with `--lazy-mode --cache-ram 8192`.

**G2 — performance, same window.** Growing-conversation workload at 0 / 16k / 45k / 65k: prefill, TTFT,
decode; the control is the **deployed image + IQ1_M** on the research port with production flags. Three
runs, median, randomized order, both engines one at a time with GPU memory confirmed released.

**G3 — measurement honesty for Strata.** If it runs, measure through HTTP if the build exposes a
completion endpoint; if only its native client exists, report both and label the native number as an
upper bound (the video had to do the same). Do not compare a native Strata number to an HTTP llama.cpp
number without saying so.

**G4 — stability and restore.** 30 min soak, no resets, `dmesg | grep -ci "timedout job"` unchanged,
worker2 restored and both pools healthy, reconcile re-enabled.

Kill: any correctness regression; OOM at 65k; no licensed/pinned pack; or the control failing (window
invalid). A finding of "no pack exists" is a **legitimate close**, not a failure.

## Window procedure (proposal)

Same pattern as the SYCL windows: idle gate (6 minutes with no worker journal activity),
`pause_reconcile.sh`, stop **only** `aihost-llama-worker2.service` (deep routes fall back to `lead`;
worker1 keeps serving), transient unit under `aihost-runtime` on GPU 1 via `ZE_AFFINITY_MASK=1`, port
`18121`, restore trap on EXIT that starts worker2 and verifies 2/2 workers + gateway ready.

Note the host is Gen3 x16 with 8 cores and 61 GiB RAM; the video's host is Gen5 x8 with 64 GB. Any
absolute number is host-specific; only the within-window ratio counts.

## Decision

- If the HEAD arm closes most of the gap: propose a worker2 image bump (pinned digest) through the
  normal qualification path; Strata is not needed.
- If only Strata closes it **and** a licensed, pinned pack exists for a model we can serve at 65k: write
  a separate adoption task (inventory worker record + engine identity; the gateway's `llama.cpp`
  adapter/`/metrics` contract would need checking, since Strata is not llama-server-shaped).
- If no pack exists: close the Strata arm with H4 recorded, keep llama.cpp, and revisit when a pack or
  the upstream IQ1_M kernels land.

Evidence: `evidence/<UTC>/l-flashnext-*/` (logs, KL JSON, `REPORT.md`).
