# Gateway admission and concurrency follow-up

**Evidence cut:** 2026-12-09 12:19 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only.

This follow-up records a live MS-S1 admission-boundary result, its recovery, and a local AIMD correction. It does not supersede the earlier reports' unresolved provider, operational, and schema gates.

## Source and worktree

- Repository: `/home/mike/Projects/aihost`, branch `main`, base HEAD `a436ac83d905876228361e588b77361e301eadd2`, origin matched before these scoped edits.
- Preserved pre-existing untracked file: `docs/reviews/2026-12-09T0915Z-gateway-capacity-sustained-support-followup.md`. It was read but not changed, staged, or overwritten.
- Task-owned source edits are limited to `orchestrator_runtime/admission.py`, `tests/test_gateway_platform.py`, `docs/design/01-gateway-capacity-limits-capabilities.md`, and the two production host-variable release IDs/directories. No host files were hand-edited.
- Reviewed artifact digest after the source change: `44e5658b73b8011ec500cfcfe40624918496410449c6f4a3b62e0068dc3127eb`. Both host variables now name this digest. It is not deployed yet.
- The controller snapshot is still pinned to `a436ac83d905876228361e588b77361e301eadd2`; it remains authoritative. The live hosts still run the prior artifact `541cc905ca292a45b1dc2cc4f48a5abe0c6532f63f3360280da24c583ebe1ba3`.

## MS-S1 live boundary and recovery

At 11:37:16 UTC, one authenticated short streaming request to MS-S1 passed on `ms-s1-hrx-loom-qwen4`. It returned HTTP 200, one choice, 44 completion tokens, `finish_reason=stop`, and the expected route. The host was ready and idle afterward.

At 11:37:44–11:38:24 UTC, one bounded 36-request long-output streaming batch ran on the same host and prior artifact. The sanitized evidence contains 33 HTTP 200 responses and 3 HTTP 429 responses. All 33 successes emitted 128 completion tokens; the three errors were classified `capacity_exhausted`. The gateway evidence chain identifies the client as `qualification` and route pool `loom`; this was not a 60-RPM client-quota rejection. No other gateway admission or worker-selection events appeared in that 41-second evidence window.

The batch was the first failure boundary for that run. No more load was sent to MS-S1 before recovery. Recovery capture and observation passed: three stable ready/idle samples, a low-rate known-good smoke, one expected worker, exact artifact verification, active=0, queued=0, recovery timer active, and zero gateway/kernel OOM events. The host stayed on the prior `541cc905…` artifact. Evidence is under `evidence/gateway-breakpoint/Ms1LongQ4D136/` and `evidence/gateway-breakpoint/Ms1ProbeQ4D134/`.

The live `aihost_worker_slots=4` metric is **inventory-declared** for HRX Loom because the gateway has no HRX Loom capacity adapter. It is not an engine-measured slot count. A post-batch observation showed `aihost_worker_concurrency_limit=3`; no pre-batch sample of that gauge was captured. Therefore the batch proves an admission-queue rejection boundary and does not by itself prove that Loom can execute four concurrent generations or identify the precise pre-batch AIMD limit.

## Gateway change

The existing adaptive limiter treated any successful whole-call duration exceeding three times a rolling median as distress. Request duration changes with prompt/output size, so this rule can reduce gateway concurrency during healthy long generations. The change removes duration-only backoff while preserving halving on provider failure, timeout, or an explicit distress signal. It retains successful-call durations for `Retry-After` estimation and keeps AIMD bounded by the capacity ceiling supplied by the tracker. The documentation now distinguishes engine-observed capacity from inventory-declared capacity and does not claim that an inventory ceiling proves the engine has those slots.

A deterministic regression proves that after short successful calls, one successful 10-second generation does not lower a four-slot ceiling. Existing failure/backoff and recovery coverage remains enabled.

## Validation

- `.venv/bin/pytest -q tests/test_gateway_platform.py tests/test_gateway_fast_admission.py`: 65 passed.
- `sh scripts/check-gateway-quality`: 323 passed after the two host release IDs were updated to the new digest.
- `.venv/bin/pytest -q`: 1,239 passed, 19 skipped, 136 subtests passed, one existing Starlette/httpx deprecation warning, no failures (943.75 seconds).
- `make syntax`: passed for its playbook set; all locked Python requirements were already installed and Galaxy reported nothing to do.
- `.venv/bin/ansible-playbook playbooks/gateway_breakpoint_probe.yml --syntax-check`: passed.
- `.venv/bin/ansible-playbook playbooks/gateway_breakpoint_recovery.yml --syntax-check`: passed.
- `.venv/bin/ansible-playbook playbooks/reconcile.yml --check --diff --limit ai-5820-01,ai-ms-s1-max-01`: exit 0, 5820 `ok=138 changed=12 failed=0`; MS-S1 `ok=90 changed=12 failed=0`. The Strata hash assertion passed. The simulated diffs included the new release and a check-mode reconciliation stamp.
- After check mode, both host stamps remained unchanged (`ai-5820-01`: 12:07:08Z at `a436ac8`; MS-S1: 11:33:37Z at `a436ac8`). Both services remained active. Gateway env and systemd unit hashes were unchanged: 5820 `476abe3dba8de0e09a6746523deb67eea8c37a505d41af31d0115a4b7f7707bd` / `c4154f90a304284f3f337d984ce6c8e0ce9cc700d36e687d392550e43d7df0de`; MS-S1 `c900800360f183f604141ea521b972a0246c226a4f12a6398129ef137cfd4c96` / `2c4efd8d1519783dac57522ce0acad6732dca7bb6035fa78d5a24657a1057f9c`.
- `git diff --check` and artifact digest verification passed.

The prior 09:15 report also records a successful check-mode run with the Strata hash assertion intact. The earlier report's check-mode concern is therefore not reproduced in either current evidence cut; no assertion was weakened.

## Remaining gates and next actions

The verdict remains **PARTIALLY SUPPORTED**. HMG-04/HMG-06 provider and schema parity are incomplete. HMG-05 remains partial: 5820 had a prior Intel `DEVICE_LOST` sustained-load event; worker/host failure and rollback operations are not qualified. Independent review remains pending. No cross-engine or fleet-wide concurrency claim is made.

Before another live load run, commit and push the scoped source/inventory/test/doc changes, advance the controller snapshot through `docs/operations/reconciliation-reloads.md`, and allow controller-owned reconciliation to deploy the new artifact. Then verify exact identity and health on both hosts. Test one host at a time, inspect engine-side running/queued metrics during the bounded batch, and stop at the first failure; capture evidence and recover before touching the other host. The currently running controller snapshot must not be raced.
