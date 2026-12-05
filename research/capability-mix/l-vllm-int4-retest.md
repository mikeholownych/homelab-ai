# L-vLLM-INT4 re-test (5820, GPU 0, dense 27B)

**Status: PROPOSED — not authorized.** No host, inventory, gateway or routing change until the operator
authorizes a bounded window. This document is the task proposal; it records what would be run and what
would have to be true to adopt.

Trigger: Capitella, "Intel Arc Pro B70: Qwen3.8 on One and Two GPUs with vLLM, llama.cpp and Strata"
(2026-11-02), reviewed 2026-12-05 against `inventory/production/host_vars/ai-5820-01.yml`.

## Question

On the B65, is upstream vLLM XPU with an INT4 checkpoint and MTP-3 faster than the deployed llama.cpp
SYCL for the dense Qwen3.8-27B at agent depths — without losing coherence, prefix reuse or tool calls?

## Why now

The deployed "vLLM retired" decision was taken against a different configuration than the video's:

| | retirement evidence (host comment, `ai-5820-01.yml:173-174`) | video's winning config |
|---|---|---|
| engine | vLLM 0.9.x | upstream vLLM XPU (0.29.x class) |
| model | Coder-30B-A3B, **AWQ-4bit MoE** | Qwen3.8-27B, **dense**, Red Hat INT4 |
| speculation | none | MTP-3 |
| result | ~18 tok/s decode | 64 tok/s (1 card), 105 (2 cards) |

The repo's own B65 test of vLLM XPU 0.29.0 failed in the **fused-MoE kernel** for that AWQ MoE
checkpoint (`research/sycl-optimization/evidence/window3/README.md:225`) and SGLang XPU refused
MoE-on-XPU. The dense 27B does not exercise that path, so the earlier failure does not settle the
dense question.

Video numbers, for orientation only (B70 = same BMG-G31 die, **more EUs than the B65**; different
quantization; one host, Gen5 x8 per card):

| 1×B70, 27B | prefill fresh / 64k | decode fresh / 64k |
|---|---|---|
| vLLM XPU + INT4 + MTP3 | 1,723 / 276 | **64 / 55** |
| llama.cpp SYCL | 1,171 / **597** | 19 / 19 |
| llama.cpp Vulkan | 656 / 83 | 36 / 30 |

Read this as a hypothesis, not a projection: at 64k the video's vLLM already loses prefill to SYCL
(276 vs 597). The B65 also has fewer EUs and no Gen5.

## Hypotheses

- **H1** upstream vLLM XPU serves the dense 27B on one B65 with the INT4 checkpoint and MTP-3.
- **H2** decode at 16k/48k is at least 1.5× the same-window llama.cpp control.
- **H3** prefill at 48k is not worse than 0.9× the control (the video suggests this may fail).
- **H4** prefix reuse is correct: a repeated turn is byte-identical (greedy) and does not re-read the history.
- **H5** tool-call round-trip works (`calculator{"expression":"17*19"}` → 323).
- **H6** a 4k-token reply stays coherent (the Scaler+MTP+prefix-cache corruption is the failure to rule out).

## Gates (stop at the first failure)

**G0 — artifact and engine support.** Pin the HF repo, revision and sha256 for the INT4 checkpoint the
video names (Red Hat quantized Qwen3.8-27B); license check; confirm MTP tensors exist in that
checkpoint (without them H2/MTP-3 is untestable — do not copy a draft head from another quant);
confirm the pinned vLLM XPU image digest and that its quantization path supports that INT4 format on
Xe2/B65 (dense only; no MoE kernels). Record sizes against the 404 GB free on `/var/lib/local-ai`.

**G0b — starts twice.** Temp container on `127.0.0.1:18120` (research port range, never a policed
worker port), `/v1/models` 200, then stop and start again. A one-shot start is not enough for a
worker candidate.

**G1 — correctness before any speed number.** Three 512-token greedy prompts coherent; the tools
round-trip; one 4k-token reply with no repetition/corruption; prefix-cache repeat turn matches the
first turn token-for-token. Any failure kills the candidate regardless of tok/s.

**G2 — performance, same window, both arms.** Growing-conversation workload (chat/coding-agent shape,
nonce prefix so no cache helps) at 0 / 16k / 45k / 65k depths. Three runs, median, record prefill,
TTFT and decode; MTP3 on and off; the control is the **deployed image + deployed GGUF** served on the
research port with production flags, not a number from an earlier report. Randomize arm order.

**G3 — stability.** 30 min soak at 48k, then check: no Xe resets, no garbage output, `dmesg |
grep -ci "timedout job"` unchanged from before the window, worker restored and healthy.

**G4 — operations.** Capture the exact image digest, container args, env and checkpoint hash; measure
VRAM and host RAM headroom at 65k; document restart, and rollback (production unit untouched).

Kill: any G1 failure; G0b failure; a crash or reset; or the control itself failing (then the window is
invalid, not the candidate).

## Window procedure (proposal)

Reuse the existing research harness, which already encodes the safety rules
(`research/sycl-optimization/harness/`, README "incident/operations notes"):

1. Idle gate: no `print_timing|launch_slot|slot update` in the worker journals for 6 minutes.
2. `pause_reconcile.sh` (hourly reconcile restarts stopped workers).
3. Stop **only** `aihost-llama-worker1`; worker2 keeps serving the deep pool, and the gateway's lead
   routes fall back to `deep` (`orchestrator_gateway_routes`), so clients degrade rather than fail.
4. `research_run.sh`-style transient systemd unit under `aihost-runtime`, GPU 0 via
   `ZE_AFFINITY_MASK=0`, port `18120`, with a vLLM entrypoint variant of the wrapper (the current
   wrapper hardcodes `/app/llama-server`; add an `ENTRY`/command override rather than a second script).
5. Restore trap on EXIT: stop the research unit, `systemctl start aihost-llama-worker1.service`,
   re-enable reconcile, verify 2/2 workers + gateway ready. Do not leave the window until this passes.

Constraints that do not change: 2×32 GB B65, PCIe Gen3 x16, 8 cores, 61 GiB RAM, 950 W PSU. No
inventory edit, no gateway worker record, no alias, no route change in this task.

## Decision

Adopt only if G1–G4 pass **and** the measured gain survives the same-window control. If H2 passes but
H3 fails (likely, per the video), the candidate is a decode-only trade and should be judged against
the agent workload's actual prefill share before proposing a cutover. If G0 fails because no
MTP-bearing INT4 checkpoint exists, close the task with that finding — the deployed llama.cpp+GGUF
remains and the next lever is prefill, not decode.

Evidence: `evidence/<UTC>/l-vllm-int4-*/` (logs, JSON, `REPORT.md`).
