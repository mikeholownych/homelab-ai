# Gateway reconciliation and recovery follow-up

**Evidence cut:** 2026-12-06 19:33 UTC  
**Repository:** `/home/mike/Projects/aihost`, `main`, `f81af45007604eb1c75d8073c6183cf32e92f8af`  
**Controller snapshot:** `/home/mike/.local/share/aihost/reconcile/snapshot`, same commit  
**Verdict:** **PARTIALLY SUPPORTED**

## Worktree and release authority

The source worktree was clean at the evidence cut. The committed and pushed `f81af45007604eb1c75d8073c6183cf32e92f8af` is the controller's pinned source for both scheduled reconciliation services. The timers remain enabled. Their services execute the controller snapshot through `scripts/run-ansible-snapshot`, which owns the per-host reconciliation lock and writes evidence under `/home/mike/.local/share/aihost/reconcile/evidence/`.

The user confirmed that manual host changes are overwritten by the committed, pinned desired state. Accordingly, release state is controlled by the controller snapshot and inventory in that snapshot, not by an independent manual rollout. The source handoff updated the snapshot to the pushed commit before its scheduled run. No timer was paused or bypassed.

## Scheduled MS1 reconciliation result

At 19:30:53 UTC, `aihost-reconcile-ai-ms-s1-max-01.timer` started reconciliation. The immutable run record is:

`/home/mike/.local/share/aihost/reconcile/evidence/ai-ms-s1-max-01/2026-12-06T193054Z/`

It records snapshot SHA `f81af45007604eb1c75d8073c6183cf32e92f8af`, lock acquired, and Ansible exit 2. The recap is `ok=3 changed=0 unreachable=0 failed=1`. The failed task was **“Refuse reconciliation that would install gateway dependencies”**: the pinned new MS1 release has no pre-existing `venv/bin/python3`, and provisioning it would install the dependency lock. The task explicitly stopped before host roles with `changed=false`. This is the expected fail-closed behavior under the active no-install constraint; the service status is failed, while the host configuration was not changed.

## Failure evidence and recovery before further host activity

After the failed service, a read-only recovery observer was run on MS1 with failure time `2026-12-06T19:31:03Z`, timeout 90 seconds, 10-second interval, and three required stable samples. It reported recovery/healthy state in 20.033 seconds (88.563 seconds from the service failure timestamp). At 19:32:11, 19:32:21, and 19:32:31 UTC:

- Gateway unit was active/running; health was ready, 2 workers, 0 active, 0 queued.
- Release remained `ms-s1-gateway-7ebc19e`.
- Recovery timer was active.
- Gateway cgroup memory was about 40–41 MB against a 1 GiB limit; all cgroup OOM counters were zero.
- Host memory available was about 56.9 GB; no kernel OOM messages were observed since the failed reconciliation.
- Semantic cache remained disabled and empty.

The failure was a controller preflight rejection, not a gateway outage. The stable idle observations confirm no host recovery action was needed. No test or deployment was started on the other host before these observations completed.

## Host and support status

- **ai-ms-s1-max-01:** Still on old release `ms-s1-gateway-7ebc19e`; healthy 2/2; active/queued 0. The current pinned release cannot be applied without an authorized route to supply its locked dependency environment. Fresh probes against the reviewed artifact are therefore absent.
- **ai-5820-01:** Previously deployed to artifact `af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8` with healthy 3/3 workers. The scheduled MS1 failure did not trigger any action on 5820. See the 19:01 follow-up report for its exact deployment hashes and post-deployment support probes.

HMG-01, HMG-02, HMG-04, and HMG-06 remain incomplete across the claimed two-host envelope because MS1 did not converge to the reviewed release. HMG-03 remains closed only for its documented process-local least-busy behavior; no fleet-wide claim is made. HMG-05 remains open: no live load ramp or breaking-point phase has been run. The existing plan is one host at a time, increasing bounded concurrency, stopping at the first failed request or health/resource threshold, then capturing incident state and at least three stable ready/idle recovery samples before any other host is tested. The newly observed controller preflight failure has now had its evidence and recovery sequence completed; it does not qualify the gateway's load behavior.

The full-suite result recorded in the 19:01 report remains the latest: 1,164 passed, 19 skipped, 136 subtests, 0 failures, with the stale `os_tuning_kernel_memory` expectation corrected. It predates only operational harness/report changes. No suite was rerun in this follow-up.

## Remaining actions and dependencies

1. Provide the reviewed MS1 release's locked virtualenv through the approved source-of-truth release procedure, or explicitly authorize the existing per-release dependency installation. Until then the controller will continue to fail closed before changing MS1.
2. Once that prerequisite is met, update/pin through the controller handoff, reconcile MS1 under its owned lock, and verify exact release/config hashes, readiness, idle state, recovery timer, and current-release live conformance. Confirm the next controller cycle does not revert it.
3. After release parity and fresh smoke gates pass, run the approved one-host-at-a-time bounded load ramp. At the first failure, collect evidence and complete recovery on that same host before considering the other host.
4. Rerun final full-suite and source/configuration checks, then update the support-gate verdict from evidence.

Until these dependencies are resolved, the supported envelope and verdict remain **PARTIALLY SUPPORTED**. No live load test, host deployment, dependency installation, or second-host recovery action was performed in this follow-up.
