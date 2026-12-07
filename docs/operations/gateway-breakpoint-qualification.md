# Bounded gateway breakpoint qualification

This procedure measures the first gateway failure boundary with short synthetic requests. It runs on one serving host
at a time. It is a bounded breakpoint test, not a soak test or a performance promise.

## Preconditions

- The reviewed content-addressed release and host-specific configuration are deployed and verified.
- The selected gateway is ready, all declared workers are healthy, and active/queued work is zero.
- Record the recovery timer, gateway cgroup `MemoryCurrent`/`MemoryMax`, host `MemAvailable`/`MemTotal`, service state,
  worker count, and kernel OOM event count before the first batch.
- Use only the existing scoped qualification identity and verified host CA. Never print or store the token.
- For the current run, test MS-S1's `engineering/interactive-rocm` route first because its release has just converged.
  Test 5820's `engineering/lead` route only after MS-S1's batch and recovery checks complete.

## Load phases and stop conditions

### Concurrency ramp

Run one batch at a time at levels `1, 2, 4, 8, 16`. Each batch sends exactly `level` concurrent SSE requests with a
short synthetic prompt and a 16-token output cap. Each request times out after 45 seconds, below the active worker
watchdog's 120-second stuck threshold. Do not use long prompts, tool definitions, replayed conversations, action-bearing
requests, or retries.

### Explicit breaking-point phase

After the ramp batches pass and the host is ready and idle, run one final batch at concurrency `32`. This reaches the
gateway's configured HTTP dispatch ceiling. The qualification identity is limited to 60 requests per minute, so wait
at least 60 seconds after the last ramp request before this final batch. The phase is capped at 32; do not send a larger
batch because it would exceed the configured dispatch ceiling and confound the result with the qualification token's
rate limit. The total planned count is at most 63 requests per host. If the 32-request batch fails, record that result as
the observed boundary and stop. If it passes, report “no failure through the configured concurrency ceiling of 32”;
capacity beyond that ceiling remains unmeasured.

Each batch is submitted once, with no automatic retry. The requests in a concurrent batch are already in flight before
its first response can be judged, so let that batch settle; submit no later batch after the first failure.

After every successful batch, inspect its result and recheck readiness, workers, active/queued work, host memory, and
gateway cgroup memory before starting the next level. Stop after the first non-200 response, stream error, timeout,
unhealthy readiness, worker loss, non-draining queue, kernel OOM indication, gateway cgroup memory above 80% of its
limit, or host `MemAvailable` below 25% of `MemTotal`. Do not start another batch after any stop condition. An OOM or
host-instability event is recorded as the observed boundary; it does not invalidate the run.

## Incident evidence and recovery

The per-level probe file is mode `0600` and stores only request status, timing, token usage, finish metadata, and failure
class. It stores no response text or credentials. On the first failure:

1. Stop generating load. Run `playbooks/gateway_breakpoint_recovery.yml` on that same host before touching the other
   host. It records the failed batch, immediate strict health, systemd/cgroup memory state, host memory, recovery timer,
   and count of kernel OOM messages since the run began.
2. The recovery observer sends no requests. It samples readiness, workers, active/queued work, and gateway service
   state every 10 seconds, up to 10 minutes, and requires three consecutive ready/idle samples.
3. Preserve the incident and recovery JSON evidence. Only proceed to the other host after recovery passes and a fresh
   read-only check confirms readiness, expected workers, zero active/queued work, and active recovery timer.
4. If recovery does not pass within 10 minutes, stop qualification. Do not restart workers or host manually as part of
   this test. Report the exact condition and use the established Ansible release recovery procedure separately.

Example commands, run from mike-dev and one host at a time:

```sh
flock --wait 60 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock \
  .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_breakpoint_probe.yml \
  --limit ai-5820-01 -e breakpoint_run_id=<unique-id> -e breakpoint_level=1
# Inspect evidence and live resource state before selecting the next level.
flock --wait 60 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock \
  .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_breakpoint_recovery.yml \
  --limit ai-5820-01 -e breakpoint_run_id=<unique-id> -e breakpoint_level=<failed-level> \
  -e breakpoint_stop_reason=request_failure
```

The recovery play is required after any stop condition, including a successful HTTP batch followed by unhealthy
readiness, a non-draining queue, or a resource threshold. Set `breakpoint_stop_reason` to the matching value from the
playbook's allowed set. For a completed ramp without failure, run the same play with
`-e breakpoint_stop_reason=successful_ramp` at the last level to save a quiet recovery observation before moving to
the second host.
