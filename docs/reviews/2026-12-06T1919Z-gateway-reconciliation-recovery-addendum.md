# Gateway reconciliation readiness incident and recovery addendum

**Evidence cut:** 2026-12-06 19:19 UTC
**Related report:** `2026-12-06T1901Z-gateway-support-gates-followup.md`
**Scope:** Homelab-AI only.

## Incident

The active controller snapshot was `2da83a9f6511b10c52d046f2f6305f2d234fe9cd`. Its scheduled 5820 reconciliation began at 19:03:57 UTC and completed at 19:11 UTC with exit 0 (`178 ok, 6 changed, 48 skipped, 0 failed/unreachable`). During the run, the worker API readiness wait coincided with gateway strict-health HTTP 503 at 19:07:50 UTC. The gateway unit remained active. At the captured point, gateway cgroup memory was about 36 MB of 1 GiB, host `MemAvailable` about 46.9 GiB, and all cgroup/kernel OOM counters were zero. Sanitized evidence is `evidence/gateway-reconcile/20261206T1907Z/ai-5820-01-incident.json`.

The reconciliation’s final authenticated gateway health task passed. A no-load recovery observer then recorded three consecutive samples 10 seconds apart, each strict-ready with release `t5820-gateway-sha256-af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`, 3 workers, zero active work, and zero queued work. Recovery was recorded at 19:12:43 UTC, about 526 seconds after the scheduled run began. Evidence is `evidence/gateway-reconcile/20261206T1907Z/ai-5820-01-recovery.json`. No MS-S1 work followed.

## Root cause and source correction

The complete reconciliation restarted 5820’s active vLLM worker because source configuration both declared `aihost-vllm-worker1.service` as the current worker and included the same service in `inference_origin_retired_services` and `inference_origin_retired_units`. With `inference_origin_retire_onhost_tools: true`, `roles/inference_origin/tasks/main.yml` stopped the retired service and removed its unit before `roles/inference_service` rendered and restarted the desired service. The overlap came from the role defaults in `roles/inference_origin/defaults/main.yml` and was not overridden in the 5820 host variables. This explains the worker-unit changes and transient 503 seen in both full reconciliations.

The source correction in this follow-up overrides the 5820 retirement lists to retain the active worker1 service and retire only obsolete worker2, while preserving benchmark cleanup. `tests/test_inventory.py` now asserts that declared worker unit names cannot overlap the retired-unit or retired-service lists. On mike-dev, `tests/test_inventory.py` passed (11 tests, 2 subtests). A read-only Ansible check with `--check --diff --limit ai-5820-01 --tags inference_origin,engines` completed with 17 ok, 0 changed, 6 skipped. It showed the active worker1 unit is no longer in retirement and no worker service restart is planned.

The correction is present but uncommitted in the working source at this evidence cut. It has not yet been handed to the controller or applied to either host. The controller remains pinned at `2da83a9…`; the new host-variable correction is therefore not active desired state.

## Operational effect and remaining boundary

This event confirms a live readiness interruption during ordinary scheduled reconciliation, despite zero active gateway requests before the run. It recovered without OOM or manual service intervention, but it is not a failure-boundary/load test. HMG-05 remains open. Do not start the breaking-point ramp during reconciliation. Before any future load test, hand off and verify the corrected snapshot, confirm a complete reconcile no longer stops/restarts the active worker, and recheck both release parity and readiness.

The no-dependency-install constraint still conflicts with deploying the new content-addressed artifact to MS-S1: its release role creates a new virtualenv and runs the pinned gateway dependency install. The MS-S1 timer is active and scheduled for 19:33:01 UTC at this cut; it uses snapshot `2da83a9…`. No host rollback, timer pause, or dependency bypass was attempted. Resolve that conflict before the timer’s next MS-S1 reconciliation. The support verdict remains **PARTIALLY SUPPORTED**.
