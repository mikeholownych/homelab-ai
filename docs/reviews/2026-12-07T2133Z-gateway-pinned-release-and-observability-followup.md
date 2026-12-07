# Gateway pinned-release and MS-S1 invalid-key follow-up

**Evidence cut:** 2026-12-07 21:33 UTC
**Verdict:** **PARTIALLY SUPPORTED**; unresolved provider and operational gates remain.
**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected or modified.

## Repository, commit, and controller pin

The runtime/configuration change is commit `4a06c00165c5f146afde640336c320ca30f8cd85`, pushed to `origin/main` before the controller handoff. At this report's evidence cut, local `main` and `origin/main` were both at `fe4f539bba44f926229d74f100f711b4cd49152f`; the additional commit contains only the preceding qualification follow-up report. The clean detached controller snapshot at `/home/mike/.local/share/aihost/reconcile/snapshot` remains pinned to the exact committed and pushed runtime release `4a06c001…`. This report commit does not change runtime desired state, so it does not require a controller snapshot update.

The scheduled services own disjoint hosts: `aihost-reconcile.timer` owns `ai-5820-01`; `aihost-reconcile-ai-ms-s1-max-01.timer` owns `ai-ms-s1-max-01`. Both timers remain active. The 5820 service last completed successfully at 21:07:04 UTC with `git_sha=4a06c001…`. MS-S1's scheduled run started at 21:30:05 UTC and completed at 21:32:11 UTC with exit status 0; its host stamp records `git_sha=4a06c001…`, `result=success`, and source `controller`. At 21:33 UTC, the next scheduled runs were 22:04:58 UTC for 5820 and 22:31:13 UTC for MS-S1.

## Both-host release identity after reconciliation

Gateway artifact digest on both hosts: `f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8`. Both deployed artifact verifiers returned success. The full common manifest and dependency-lock hashes match:

- Manifest: `a99d61859013bc75c61d23a988cd54964af70511bf551e40caeea1e3d639f8c8`
- Dependency lock: `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa`

| Host | Full release ID | Release-ID file SHA-256 | Environment SHA-256 | Unit SHA-256 | Post-reconcile state |
|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8` | `732824dd31792358236eb2da2b568b1f6af7fa61a8755b5892720438536e013e` | `c21168a82d31f3a7b6f34084bcba72b4cc68b42537be024ca01fa3b183faa36e` | `5e5ba9908c9150a1b831245d248aa76cc1d7910c09d7c920997b6028da3a8ac0` | Ready; 3 workers; active=0; queued=0; recovery timer active. Stamp names full runtime commit `4a06c001…`. |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8` | `cde7413bb9623c3f7a0b2da4bb165b838241d17900fbca8d47e20b62459715bb` | `8115e9ac508ec1b3986ec80ad7c0ff7c7d31368bed13a7ebddd7dc5c07215d37` | `d4ca1c5643fbda3b7e5a4c04b32a724b7547e39a7298edf4fdf9a1fd9ede91ca` | Ready; 2 workers; active=0; queued=0; recovery timer active. Stamp names full runtime commit `4a06c001…`; managed vllm-top active with `auto_discover = false`. |

Host-specific release IDs, environment hashes, unit hashes and release-ID file hashes are expected differences. Both IDs contain the same full artifact digest, and manifest/lock hashes match. These are live post-run observations; no host files were hand-edited.

## MS-S1 invalid API-key log investigation

An older interactive `vllm-top` PID 291806 in remote session 243 remained running after the managed console was restarted. Read-only process tracing showed this stale process connecting directly to worker port 8112 as well as the gateway. The managed config now explicitly sets `auto_discover = false`; the old process had been started before that config change. The stale non-serving console was stopped with SIGTERM. The managed TTY1 console, gateway, inference workers, and active requests were not stopped.

The gateway itself made its expected periodic connections to worker ports 8101 and 8112. Its loaded `worker-moe-token` credential and the worker key source both hashed to `b9f1392a5770e6ff1294876d39a61be0f445885b81874ee6c2bb58dd1265abe5`; a read-only GET to worker `/metrics` using that loaded credential returned HTTP 200. No credential was rotated.

Invalid-key messages still occurred at 21:11:42 and 21:12:43 UTC after PID 291806 was stopped. No matching journal entries were present from 21:12:44 through the 21:33:09 UTC post-reconciliation check. The stale interactive console is confirmed to have made direct worker requests and is a plausible source of the earlier bursts, but it is not proven to be the only source of later entries. The recent quiet interval is evidence of improvement, not proof that the underlying cause is fully closed. If the messages recur, capture a synchronized process/path trace before changing credentials or polling behavior.

## Fresh live authentication evidence

The existing TLS support-probe playbook was run serially through each public TLS endpoint, without changing credentials:

| Host | Run | Missing credential | Existing qualification identity on admin-only path |
|---|---|---|---|
| MS-S1 (`10.0.8.6`) | `20261207T2123AUTHMS1` | HTTP 401 with `WWW-Authenticate: Bearer realm="aihost-gateway"` | HTTP 403, no challenge |
| 5820 (`10.0.8.5`) | `20261207T2124AUTH5820` | HTTP 401 with the same Bearer challenge | HTTP 403, no challenge |

Both evidence records are private mode-0600 files under ignored `evidence/gateway-support-probe/` paths. Response bodies and credentials were not retained. A separate exploratory check against loopback port 8010 returned the expected local-origin refusals for workload paths; it is not used as public API parity evidence.

## Validation and support gates

Previously completed for the final runtime source at commit `4a06c001…`:

- `.venv/bin/pytest -q tests/test_ms_s1_max_promotion_contract.py`: 13 passed.
- `.venv/bin/pytest -q`: 1,192 passed, 19 skipped, 136 subtests passed, 1 warning, zero failures.
- `make syntax`: passed.
- Two-host Ansible `--check --diff` reconciliation: exit 0; MS-S1 predicted change was `auto_discover = true` to `false`, and the controller stamp remained unchanged during check mode.
- `git diff --check`: passed before this report was added.
- Post-schedule artifact verification and full manifest/lock/environment/unit/release-ID hashes were rechecked on both hosts as listed above.

| Gate | Status | Evidence boundary |
|---|---|---|
| HMG-01 | PASS for tested `n=1` contract | Current release plain/stream and `n>1` pre-dispatch evidence is recorded in the 19:45 follow-up; no gateway artifact change since. |
| HMG-02 | PASS for tested auth paths | Fresh TLS 401/challenge and 403 evidence above on both hosts. |
| HMG-03 | PASS for process-local contract only | `least_busy` is local and unused by production routes; no fleet-wide balancing claim. |
| HMG-04 | PARTIAL | Prior six-route feature evidence remains bounded; untested provider/option combinations and complete operation parity remain. |
| HMG-05 | PARTIAL / OPEN | Bounded sustained and breakpoint tests are documented, including same-host recovery. Worker-loss, actual resource exhaustion, host-failure, rollback exercise, and a passing 5820 sustained plateau are not established. |
| HMG-06 | PARTIAL | OpenAPI/local tests and selected live outcomes agree; not every operation/error/feature combination has current live evidence. |
| High/Critical disposition | OPEN | Independent review of the tracked severity register and support envelope remains outstanding. |

See [the 19:45 operational breakpoint follow-up](2026-12-07T1945Z-gateway-operational-breakpoint-followup.md) for detailed provider/feature matrices, load runs, recovery measurements, Google hypotheses, full-suite disposition of `os_tuning_kernel_memory`, rollback evidence, and the complete remaining support actions. This follow-up does not promote the overall verdict: it remains **PARTIALLY SUPPORTED**.

## Exact remaining actions

1. Continue HMG-04/HMG-06: close each retained schema/provider/host combination with bounded live evidence or narrow the claimed schema and add local regression coverage; include remaining stream usage behavior, route/option combinations, and live error parity.
2. Keep HMG-05 open for untested worker loss/restart, resource exhaustion, host failure, rollback exercise, and the failed 5820 sustained plateau unless an independent review accepts a support envelope that explicitly excludes those guarantees.
3. Obtain independent review of the final envelope and severity-tracked issue register; no current evidence establishes that all High/Critical items are resolved or outside the claimed surface.
4. Continue observing the active committed/pushed controller pin on later scheduled runs and confirm the invalid-key messages remain absent. If they recur, capture request path and caller process before remediation.
