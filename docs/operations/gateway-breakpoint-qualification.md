# Live gateway sustained-load and breakpoint qualification

This is a controlled qualification procedure for the two Homelab-AI serving hosts. There is no separate test environment.
The operator has explicitly authorized synthetic sustained-load and breakpoint testing on these hosts, including an
observed OOM or host-instability boundary. That authorization covers only this procedure, one target host at a time,
evidence capture, and recovery before testing the other host. No further approval is needed for those listed actions.

Do not use this procedure for real user data, real tool execution, unbounded traffic, or simultaneous failure testing.
Do not test a second host while the first host has an unresolved incident or has not passed recovery checks.

## Preconditions and authorization record

Before each host run, record the source commit, controller snapshot commit, artifact and manifest digests, release ID,
environment hash, unit hash, UTC time, and operator authorization from this session. The authorization covers the
phases and limits below; it does not authorize unrelated configuration changes.

- Work from `/home/mike/Projects/aihost` on mike-dev. Preserve dirty and untracked work. All host changes use committed
  inventory and the controller-owned Ansible path.
- Confirm the controller snapshot is clean, both scheduled reconciliation timers are active, neither reconciliation
  service is active, the shared snapshot lock is idle, and the next timer will not interrupt the run. Never race a
  running reconciliation.
- Confirm both hosts have the reviewed release and intended configuration. Record exact file hashes and verify the
  release with `/usr/local/libexec/aihost-gateway-artifact` on each target.
- Confirm both endpoints are reachable, ready, and idle; all declared workers are healthy; and the target's recovery
  timer is active. Leave the other host untouched and available, but do not assume it can serve the target host's route.
  Record gateway PID, cgroup memory and OOM counters, host memory, worker counts, and queue state.
- Confirm the existing scoped qualification identity can be read through the Ansible task with `no_log`, the CA is
  present, and the load generator does not retry automatically. Cap baseline, ramp and sustained traffic at 50
  requests/minute. The single admission and breaking-point batches are separately bounded by their declared batch
  sizes and identity quotas; never print or persist the token.
- Confirm SSH/Ansible can reach the target and that systemd automatically restarts its gateway and managed inference
  workers. Do not intentionally reboot a host. If the target becomes unreachable or fails to recover, stop and leave
  the other host untouched until an operator restores access.
- Create a new mode `0700` evidence directory. Evidence files must be mode `0600` and contain no token, prompt text,
  generated content, tool arguments, or private reasoning. Synthetic prompts may be represented by profile IDs and
  request hashes.

If a precondition is false or cannot be verified, do the safe repository and local work, record the exact missing item,
and do not start that host's live load phase.

## Workload and stop rules

Use synthetic prompts only. Disable semantic and response caching. Use the documented aliases, verify the route and
worker, and never execute generated tools. Record status, finish reason, usage when emitted, request/route/worker
identity, latency, and errors. Do not retain response text.

Use a mixed, deterministic request profile: short input (under 256 characters), medium input (about 2 KiB), and longer
input (about 8 KiB); split requests evenly between streaming and non-streaming; request at most 128 output tokens. Do not
use exact response wording as a correctness gate. Verify a non-empty valid completion, one choice at index zero,
permitted finish metadata, usage shape when emitted, and the expected route/worker. Mark truncation as a separate result.

For every phase, stop generating new requests at the first unexpected HTTP status, timeout, malformed response,
stream error, incorrect route/worker, invalid completion, worker loss, gateway unready state, non-draining queue,
resource stop threshold, OOM event, or loss of observability. Let only already-submitted requests settle. Capture
incident evidence and run the recovery observer on that same host immediately. Do not start another host until three
consecutive ready/idle samples, expected worker counts, active recovery timer, and a known-good request all pass.

An explicitly expected 503 in the admission phase is recorded as admission rejection, not successful work. It ends that
phase; do not treat it as a completed request. Any 503 in the sustained phase is a failure. In the breaking-point phase,
the first overload response or provider/worker failure is the measured boundary; stop there and recover. If the configured
admission limit prevents exercising the backend, use only a committed, host-specific, temporary Ansible profile whose
limits are stated in the run record; advance the controller pin and deploy it to one host only. Restore the production
profile through a later committed controller pin before moving to the other host.

## Required phases per host

1. **Baseline:** Send one bounded request per in-scope host/model/provider route, once non-streaming and once streaming.
   Include default/auto paths if retained in the support envelope. Verify the semantic response shape, finish metadata,
   usage when emitted, route/worker identity, and empty queue afterward.
2. **Normal ramp:** Send single batches at concurrency `1`, `2`, `4`, then the next level supported by the target's
   pinned serving profile. Inspect the batch and host state after every level. Do not submit the next level after any
   failure. For MS-S1 HRX Loom, the locked Qwen4 model card declares four text execution rows, so the normal ramp ends
   at `4`.
3. **Sustained plateau:** Hold the target's declared serving concurrency for at least 30 minutes at no more than 50
   requests/minute, with a hard request cap of 1,520. The client starts requests at a fixed 1.2-second interval and
   stops new starts at its 1,810-second deadline; under that schedule, the deadline limits a complete run to about
   1,509 requests. The larger cap is a guard margin, not a target request count. For MS-S1 HRX Loom this is
   concurrency `4`; for the existing 5820 profile it remains `8`. Keep the mixed profile above, cache bypassed, and
   retries disabled. Sample host/gateway resources,
   readiness, workers, queue, routes, and errors at least every 10 seconds. Any phase stop condition ends generation and
   requires immediate incident capture and recovery.
4. **Production admission behavior:** In a separate bounded batch, send 16 requests with the normal per-client limit
   of 8. Verify no more than 8 are admitted, overload responses carry the documented status/body/header, rejected work
   is not counted as completed or safely retryable without dispatch evidence, and the queue drains. This phase ends
   after that single batch whether it passes or fails.
5. **Breaking point:** The normal per-client executor cap is 8 and the global executor cap is 32. Begin with one batch
   above the target's declared serving concurrency, stopping at the first overload response or provider/worker failure.
   For MS-S1 HRX Loom, test concurrency `8` after a passing four-row plateau; this checks admission around the model's
   four execution rows. Do not increase Loom's declared worker concurrency beyond those four rows to force a backend
   failure. If that batch passes but the normal per-client/global limits shield the backend boundary, do not count a
   gateway admission rejection as a backend-capacity result. Commit and pin a temporary test profile for that target
   (including MS-S1 if needed) with per-client and global limits both set to 64 and the existing qualification client's
   request quota set to 100/minute. The current 60/minute quota would reject requests in a 64-request burst before
   dispatch and would confound the backend boundary. Do not rotate or expose the credential. Keep model concurrency,
   worker count, models, and unrelated host settings unchanged. Wait at least 120 seconds after the last qualification
   request before the first expanded batch, then wait 60 seconds between batches so the scoped bucket can refill. Run
   single bounded batches at `16`, `32`, then `64`, advancing only after a fully passing batch. Stop at the first
   non-200 response, provider failure, worker/gateway failure, instability, resource threshold, OOM, or observability
   loss. The first failure is the measured boundary; capture it and recover before any other host. The temporary
   profile is a test input only; restore production values (`32` global, `8` per-client, `60/minute`) by a new
   committed controller pin immediately after recovery. If all 64 pass, report “no failure through 64 concurrent
   requests”; do not extrapolate beyond that cap.
6. **Recovery:** Capture the failed batch and immediate host state before waiting. Observe recovery for at most 10
   minutes, with 10-second samples and three consecutive ready/idle observations. Then verify exact release/configuration
   hashes, route and workers, timer, queue cleanup, resource baseline, and one known-good synthetic request. If automatic
   recovery does not pass, use the committed controller-owned recovery or rollback procedure and keep the other host
   untouched until health is restored.

The plateau may finish without a failure. Report it as a measured profile, not an SLO. The first failure is a valid
characterization result, including an OOM or host-instability event; preserve the event and recovery evidence. Never
continue generating load after that first failure.

## Required measurements and evidence

For each host and phase, record UTC start/end, run ID, source/controller/artifact/config hashes, phase duration,
concurrency, request rate/count, input and output token totals, stream mix, TTFT and total latency distributions,
queue wait, goodput, completion/rejection/error counts, finish reasons, route/worker distribution, CPU, memory, swap,
VRAM, GPU utilization and temperature when available, worker/gateway restarts, cgroup and kernel OOM evidence, drain
time, recovery time, and cleanup status. Mark unavailable measurements explicitly. Do not estimate a measurement from
another host or infer it from a fake-provider test.

Do not invent thresholds. Use existing configured safety limits as stop conditions and report the observed operating
range. If a stop threshold is reached before failure, record it as the safe test boundary and explain why further load
would not meet the agreed preconditions.

## Controller sequence

All deployment and rollback are driven by committed source and the supported controller handoff in
`docs/operations/reconciliation-reloads.md`:

1. Verify the target and snapshot are idle and record the current pin.
2. Commit and push the temporary target-host profile, if required. Advance the full pin under the snapshot lock.
3. Run the controller for only the target host and verify release, hashes, workers, readiness, and idle state.
4. Run that host's baseline, ramp, plateau, admission and breakpoint phases in order. Capture incident and recovery on
   that host before touching another target.
5. Commit and push the production-profile restoration. Advance the pin and reconcile the same host. Verify its exact
   production configuration and health before beginning the other host.
6. After both hosts pass, observe the next scheduled reconciliation and verify it preserves the intended source state.

Never pause or bypass a reconciliation timer, race a separate checkout, hand-edit a host, or repeatedly deploy over a
controller snapshot that names different desired state.
