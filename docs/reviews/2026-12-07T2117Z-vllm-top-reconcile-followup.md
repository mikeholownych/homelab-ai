# MS-S1 reconciliation pin and invalid API-key log follow-up

**Evidence cut:** 2026-12-07 21:17 UTC  
**Verdict:** **PARTIALLY SUPPORTED** (the broader gateway qualification gates remain as documented in the linked report)  
**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected or modified.

## Committed release and reconciliation authority

The source change that disables direct worker discovery when explicit gateway workers are configured is committed and pushed. Runtime commit:

`4a06c00165c5f146afde640336c320ca30f8cd85`

At this evidence cut, local `main` and `origin/main` both resolved to that full SHA. The immutable reconciliation checkout at `/home/mike/.local/share/aihost/reconcile/snapshot` was clean, detached, and at the same SHA. The systemd reconciliation unit descriptions name snapshot prefix `4a06c00165c5`. The controller snapshot was advanced with the documented `playbooks/reconcile-controller.yml` handoff after the commit was pushed; the controller services were not raced or disabled.

The managed config change is in `roles/vllm_top_console/templates/vllm-top-config.toml.j2`: explicit configured gateway worker entries set `auto_discover = false`. The regression test is in `tests/test_ms_s1_max_promotion_contract.py`. The runtime release artifact remains `f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8`; this source change does not alter the gateway artifact digest.

The controller-owned primary reconciliation completed successfully at 21:07:06 UTC. The MS-S1 controller-owned run completed successfully at 21:03:49 UTC. Both timers are active; at 21:07 UTC, the next MS-S1 scheduled run was 21:30:05 UTC. That next scheduled run is pending and is required to prove the committed pin continues to preserve the setting.

The prior report, [2026-12-07T1945Z gateway operational breakpoint follow-up](2026-12-07T1945Z-gateway-operational-breakpoint-followup.md), records the broader release hashes, load and recovery evidence, feature matrix, and open HMG-04/HMG-05/HMG-06 gates. Its controller SHA and status predate this follow-up and are superseded here by the exact pin above.

## Invalid API-key log investigation

The managed MS-S1 `vllm-top-console.service` is active with `auto_discover = false`. A separate stale `vllm-top` process, PID 291806 in the active remote `session-243.scope`, had been launched before that config change. Process-level connect tracing showed it making requests directly to worker port 8112 as well as the gateway listener. It was a non-serving console process, not a gateway or inference worker. It was stopped with SIGTERM; the managed TTY1 console and gateway/worker services were left running.

The process trace also showed the gateway process making its expected periodic connections to workers 8101 and 8112. The gateway's loaded worker credential file and the worker's source key file both had SHA-256 `b9f1392a5770e6ff1294876d39a61be0f445885b81874ee6c2bb58dd1265abe5`. A read-only GET to `http://127.0.0.1:8112/metrics` using the loaded gateway credential returned HTTP 200. No credential was changed.

Invalid-key entries still appeared at 21:11:42 and 21:12:43 UTC after PID 291806 was stopped. No new matching entries were found from 21:12:44 through 21:17:29 UTC, while the managed console remained active and the gateway stayed running. The stale console is confirmed to have made direct worker requests, but it is not established as the sole source of the later entries. The lack of new entries is a short observation window, not final proof of resolution. Keep the precise source of the later bursts open unless the scheduled run and a longer observation show the behavior remains absent.

No prompts, response bodies, authorization headers, or secret values were captured. The only credential evidence retained is the SHA-256 digest above.

## Checks and remaining actions

- `.venv/bin/pytest -q tests/test_ms_s1_max_promotion_contract.py`: 13 passed.
- `.venv/bin/pytest -q`: 1,192 passed, 19 skipped, 136 subtests passed, 1 warning, 0 failures.
- `make syntax`: passed.
- Two-host Ansible reconciliation check mode, `--check --diff --limit ai-5820-01,ai-ms-s1-max-01`: passed; the MS-S1 expected config diff was `auto_discover = true` to `false`.
- `git diff --check`: passed before authoring this report; rerun after authoring.
- Runtime commit `4a06c001…` was verified at `origin/main` and the immutable controller snapshot. This report-only commit will not advance the controller snapshot because it does not change runtime desired state.

The exact remaining actions are:

1. Observe the scheduled MS-S1 reconciliation at 21:30:05 UTC finish successfully; confirm its stamp names runtime SHA `4a06c00165c5f146afde640336c320ca30f8cd85`, `auto_discover = false`, gateway readiness, expected workers, and idle queues.
2. Recheck the invalid-key journal after that run. If entries return, capture their timestamp and caller path before changing credentials or polling behavior.
3. Continue the broader qualification: HMG-04 provider feature coverage, HMG-05 disruptive operational properties, HMG-06 complete live schema parity, and independent review remain open as detailed in the linked operational follow-up. Current verdict remains PARTIALLY SUPPORTED.
