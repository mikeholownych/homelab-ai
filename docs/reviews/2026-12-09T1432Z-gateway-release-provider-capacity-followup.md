# Gateway release, provider, and capacity qualification follow-up

**Evidence cut:** 2026-12-09 14:41 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected or changed.

This report updates [the 12:19 admission and concurrency report](2026-12-09T1219Z-gateway-admission-concurrency-followup.md). It records a completed full-repository suite, a fresh locked Ansible check, current-release authentication and `n=2` results on both hosts, provider tool/structured-output checks on both 5820 engines, Qwen4 pre-dispatch rejection evidence, and a successful post-schedule host verification.

## Repository, preserved work, and authority

- Development checkout: `/home/mike/Projects/aihost`, branch `main`, `HEAD = origin/main = 9e48c2060b10c646609915ec39759040181715a7`.
- The pre-existing worktree entry is the untracked user report `docs/reviews/2026-12-09T0915Z-gateway-capacity-sustained-support-followup.md`. It has not been edited, staged, or removed. This new follow-up is the only task-owned change. No reset, clean, stash, overwrite, or revert was used.
- The immutable reconciliation snapshot at `/home/mike/.local/share/aihost/reconcile/snapshot` is clean and pinned to the same full SHA. It remains the authoritative desired-state source; manual host changes would be reconciled back to it. The host variables and controller input identify artifact `44e5658b73b8011ec500cfcfe40624918496410449c6f4a3b62e0068dc3127eb`.
- The managed timer-owned MS-S1 reconcile ran at 14:34:18–14:37:22 UTC from the pinned snapshot and completed successfully. No manual deployment, timer pause, or controller bypass was used. Its manifest and post-run host verification are recorded below.
- The source commit `9e48c2060b10c646609915ec39759040181715a7` includes the gateway admission correction from the prior report. The code and intended configuration have not changed since that push; the work in this report is evidence/documentation only.

## Release identity and current host evidence

The local artifact digest and both host release verifiers agree on `44e5658b73b8011ec500cfcfe40624918496410449c6f4a3b62e0068dc3127eb`. The local artifact command was:

```text
python3 roles/orchestrator_gateway/files/gateway-artifact.py . roles/orchestrator_gateway/files/gateway-requirements.lock --digest
```

It returned exit 0 and the digest above. Read-only observer snapshots at 14:26:58 UTC (5820) and 14:27:02 UTC (MS-S1), after Ansible check mode, verified the same artifact. Follow-up provider probes on 5820 also remained on this identity.

| Host | Release ID | Artifact | Manifest SHA-256 | Dependency lock SHA-256 | RELEASE_ID file SHA-256 | Environment SHA-256 | Unit SHA-256 | Last observed readiness |
|---|---|---|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-44e5658b73b8011ec500cfcfe40624918496410449c6f4a3b62e0068dc3127eb` | `44e5658b73b8011ec500cfcfe40624918496410449c6f4a3b62e0068dc3127eb` | `8c9c9fc76089d4f37a2b213a45e261f3fe159afb38cb5fc56f2114e6dc86f545` | `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa` | `c0d1aba923b60a6f8e19d8586b21c294e4efbf9326c9f457bd41fdc6c791de22` | `a1e5bd44ca4b079771d167332798a91576d661c54cd4a486b678ab2a332b72b5` | `8e3d0033f34b5a855cf8835ecb0833e08d57535952a585b407fa457d6bc10e6e` | 14:41:52 UTC, after both provider probes; ready, 2 workers, active=0, queued=0; service PID unchanged at `3667351`; recovery timer active; OOM counters zero |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-44e5658b73b8011ec500cfcfe40624918496410449c6f4a3b62e0068dc3127eb` | `44e5658b73b8011ec500cfcfe40624918496410449c6f4a3b62e0068dc3127eb` | `8c9c9fc76089d4f37a2b213a45e261f3fe159afb38cb5fc56f2114e6dc86f545` | `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa` | `e9d3282c4789ff6599229ebe438578da1512f0d4ad28f91faf695a894887714d` | `b9eaa303b0448bbc08eb4942d710b4fdf768b1f188ba59010decbc05c1849df5` | `f0a5d044950ab07a4d92e241957cf46db2b750d0104cb9e5fc196edc299b122f` | 14:40:29 UTC, after scheduled reconcile and Loom feature checks; ready, 1 worker, active=0, queued=0; service PID unchanged at `3127597`; recovery timer active; OOM counters zero |

The hosts share reviewed source, manifest, dependency lock, and artifact. Environment, unit, release-ID-file hashes, and release IDs differ by host as expected. Semantic cache is disabled on both; no live cache-hit claim is made. The 14:34 timer run is the final scheduled reconciliation check on the current source snapshot before the report-only handoff.

## Current-release contract and provider evidence

Private evidence files are under ignored `evidence/gateway-support-probe/`; they store result metadata only, not credentials, response bodies, tool arguments, or prompts.

| Host / provider / route | Feature | Live evidence on artifact `44e5658b…` | Result and boundary |
|---|---|---|---|
| 5820 / vLLM / `engineering/lead` | Inert tool call | `ToolLead44e14` | HTTP 200; one `inert_probe` call, valid argument shape and ID, `finish_reason=tool_calls`; routed to `b0-live-vllm-worker1`, no fallback. Generated call was inspected only. |
| 5820 / vLLM / `engineering/lead` | Strict JSON Schema | `JsonLead44e14` | HTTP 200; exact synthetic object shape valid, `finish_reason=stop`; routed to `b0-live-vllm-worker1`, no fallback. |
| 5820 / Strata / `engineering/deep` | Inert tool call | `ToolDeep44e14` | HTTP 200; one `inert_probe` call, valid argument shape and ID, `finish_reason=tool_calls`; routed to `b0-live-strata-deep-worker`, no fallback. Generated call was inspected only. |
| 5820 / Strata / `engineering/deep` | Strict JSON Schema | `JsonDeep44e14` | HTTP 200; exact synthetic object shape valid, `finish_reason=stop`; routed to `b0-live-strata-deep-worker`, no fallback. |
| 5820 / Strata / `engineering/deep` | Plain and streaming text, `n=1`, choice, finish, usage | `ReviewDeep44e14` | Both HTTP 200; one choice at index 0; plain finish `stop`; stream finish `stop` and one `[DONE]`; usage present; routed to Strata with no fallback; synthetic READY shape valid. |
| Both hosts / current configured chat route | `n=2` | `N2Q44e14` and `N2Q44e14MS1` | HTTP 422 `unsupported_feature`, `execution_status=not_dispatched`, `retryable=false`, no route on each host. The first attempted alias for 5820 was refused by playbook preflight before any request; the retry used its declared `engineering/lead` alias. |
| Both hosts | Missing and restricted credentials | `Auth44e14` | Missing credential: HTTP 401 with `WWW-Authenticate: Bearer realm="aihost-gateway"`; existing qualification identity on `/admin/workers`: HTTP 403 without challenge. No credentials created or rotated. |
| MS-S1 / HRX Loom / `engineering/qwen4-loom` | Text and streaming | Current sustained and ramp evidence listed below | Both modalities pass for the measured synthetic profiles. This does not establish provider parity for all request options. |
| MS-S1 / HRX Loom / `engineering/qwen4-loom` | Inert tool call | `ToolQwen44e14` after the 14:34 scheduled reconcile | HTTP 422 `capability_unsupported`, `execution_status=not_dispatched`, `retryable=false`, no route. The tool request did not reach Loom. |
| MS-S1 / HRX Loom / `engineering/qwen4-loom` | Structured output | `JsonQwen44e14` after the 14:34 scheduled reconcile | HTTP 422 `capability_unsupported`, `execution_status=not_dispatched`, `retryable=false`, no route. The JSON Schema request did not reach Loom. |

The 5820 provider checks close live text, stream, tool-call, and structured-output evidence for the two currently claimed provider routes. They do not close every option or OpenAPI operation. The current release has not yet been probed for all vLLM and Loom request options, long silent streams, or all management endpoints. No cross-engine equivalence is inferred from these results.

The current OpenAPI 3.1 contract describes 19 paths. Besides chat, models, routes, tokenize, outcomes, health and metrics, it includes CAIS, reload/rebaseline/qualification, admin status, worker recovery/slot/actions, worker listing, and the admin UI. Local schema consistency is included in the passing full suite; field-by-field live parity for those operations is incomplete. HMG-06 therefore remains partial.

### Gateway scheduling, engine queues, and capacity boundary

The shared executor ceiling was removed in commit `1fc3d7563d0d8317a978a1ba947639af0fdd6e3b`, which sizes dispatch across the active engine pools and their bounded queues. The current artifact includes that correction. The later current-source change in `9e48c2060b10c646609915ec39759040181715a7` removes duration-only AIMD backoff while preserving failure/distress backoff. The gateway dispatches a request to one selected route/engine; it does not duplicate one generation across queues. `least_busy` remains process-local active-slot utilization, is unused by current production route selection, and is not a fleet-wide queue view.

On final artifact `44e5658b…`, the MS-S1 ramp completed 36/36 requests; the next 37-request level returned 36 successes and one HTTP 503 `overloaded` response. On 5820, 36/36 completed; at 37, the 37th was HTTP 429 `capacity_exhausted`, `execution_status=not_dispatched`. Both endpoints remained healthy and idle after their one-at-a-time breakpoint runs; OOM counters remained zero. Recovery was completed before proceeding to the other host: 43.297 seconds on MS-S1 and 75.847 seconds on 5820, followed by two successful smoke requests on each and exact release verification. These data show a bounded gateway admission boundary. They do not yet prove the maximum generation concurrency of Loom or Strata: the 4-slot Loom value is inventory-declared, and the captured gateway snapshots do not provide a synchronized per-engine queue/active trace at every rejection.

The current-artifact 30-minute mixed workload results were:

| Host / run | Offered workload | Result | Resource and recovery observations |
|---|---|---|---|
| MS-S1 / `Ms1SustainNewQ4D138` | 1,509 requests over 1,813.205 seconds; concurrency 4; 50 requests/minute; 128-token cap; alternating stream/non-stream | 1,509/1,509 HTTP 200; 754 streaming and 755 non-streaming; 136,832 completion tokens; 75.4642 tokens/s and 0.8322 requests/s; latency p50/p95/p99 1.2691/2.0309/2.0826 s; stream TTFT p50/p95/p99 0.2923/0.6930/0.6983 s | 121/121 samples ready; max active 2, queue 0; max GPU 99%, 79 C; no OOM. Recovery observed, two smokes 200/200, exact release, final ready/idle. |
| 5820 / `5820SustainNewQ4D138` | 1,509 requests over 1,816.805 seconds; concurrency 8; 50 requests/minute; 128-token cap; alternating stream/non-stream | 1,509/1,509 HTTP 200; 754 streaming and 755 non-streaming; 114,173 completion tokens; 62.8427 tokens/s and 0.8306 requests/s; latency p50/p95/p99 3.017/3.3053/3.3186 s; stream TTFT p50/p95/p99 0.3989/1.0646/1.0720 s | 116/116 samples ready; max active 3, queue 0; GPU compute 100%, max GPU 70 C, memory 84 C; no OOM. Recovery observed, two smokes 200/200, exact release, final ready/idle. |

These bounded sustained runs passed after an earlier 5820 `DEVICE_LOST` event recorded in prior reports. The earlier event still needs a causal disposition; a later passing run does not erase it. Neither run tested host loss, engine process loss, deliberate OOM, or production rollback.

## Test, configuration, and evidence results

| Check | Command / result |
|---|---|
| Canonical gateway quality | `sh scripts/check-gateway-quality`: 323 passed in 96.24 seconds on this source state. |
| Full repository suite | `.venv/bin/pytest -q`: **1,239 passed, 19 skipped, 136 subtests passed, 0 failures**, one existing `StarletteDeprecationWarning` recommending `httpx2`, in 916.40 seconds. This ran after the duplicate-TTFT correction. |
| Ansible syntax | `playbooks/site.yml`, `reconcile.yml`, `reconcile-controller.yml`, `gateway_sustained_probe.yml`, `gateway_breakpoint_probe.yml`, and `gateway_breakpoint_recovery.yml` each passed `--syntax-check`. |
| Ansible two-host read-only check | `flock --wait 30 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile.yml --check --diff --limit ai-5820-01,ai-ms-s1-max-01`: exit 0; 5820 `ok=138 changed=3 failed=0`, MS-S1 `ok=90 changed=3 failed=0`. Strata CLI hash assertion passed. Reported changes were check-mode predictions, including the synthetic stamp. Post-check snapshots retained exact release hashes and the same service PIDs as the 14:06 baseline. |
| Current authentication | `gateway_support_probe.yml` with `support_feature=auth`, run `Auth44e14`, both hosts, serial 1: exit 0; both records passed 401/challenge and restricted 403 checks. |
| Current `n=2` | `gateway_support_probe.yml` with `support_feature=n-two`, run `N2Q44e14` / `N2Q44e14MS1`: both records passed expected pre-dispatch 422; no provider route. |
| Current tool/JSON checks | `gateway_support_probe.yml`, one request at a time to `engineering/lead` and `engineering/deep`: all four tool/structured probes passed. |
| Current Strata text/stream | `gateway_review_probe.yml` with the 32-token synthetic READY request on `engineering/deep`: plain and stream both passed. |
| Current Loom feature checks | `gateway_support_probe.yml` on `engineering/qwen4-loom`: tool and strict JSON Schema each returned HTTP 422 `capability_unsupported`, `not_dispatched`, no route. |
| Invalid-key log check | Read-only journal count on MS-S1 for `unauthorized: Invalid API Key` from 14:34 to 14:41 UTC returned 0; older caller attribution remains unconfirmed. |
| Artifact identity | `gateway-artifact.py ... --digest`: exit 0, `44e5658b73b8011ec500cfcfe40624918496410449c6f4a3b62e0068dc3127eb`; both on-host artifact verifiers passed. |
| `os_tuning_kernel_memory` disposition | The earlier stale expectation was corrected: `roles/os_tuning/tasks/emit_checks.yml:53` emits an optional tuning warning; `roles/validation/files/aggregate_validation.py:40` includes it in aggregation; `tests/test_data_contracts.py:302-303` checks applicability/severity. The corrected full suite now passes; the failure was a test-contract issue, not an unrelated product failure. |

## HMG gates, operational boundary, and Google hypotheses

| Gate | Status | Current evidence and remaining limit |
|---|---|---|
| HMG-01 `n=1` contract | Pass for tested paths | Current-release `n=2` on each host rejected before dispatch; sustained text/stream requests and local one-choice tests pass. Other provider request options are not all covered. |
| HMG-02 authentication | Pass for tested identities | Fresh 401 plus Bearer challenge and 403 without challenge on both endpoints. No credential change. |
| HMG-03 `least_busy` | Closed only for process-local contract | Deterministic active-slot ratio; current production routing does not use it. No fleet-wide balancing claim. |
| HMG-04 provider conformance | Partial | Live text, stream, inert tool, and strict JSON Schema pass on 5820 vLLM lead and Strata deep. HRX Loom text/stream passes at measured profiles; tool and structured requests are explicitly rejected pre-dispatch on the current release. Other retained options/provider combinations remain open. |
| HMG-05 operational qualification | Partial | Current-release 30-minute sustained runs, 36/37 boundary tests and recovery completed. Prior 5820 `DEVICE_LOST`, worker/host loss, production rollback, and failure under deliberate OOM remain untested or unresolved. No workload continued after a breakpoint before recovery. |
| HMG-06 schema/runtime parity | Partial | Local OpenAPI consistency passes; selected live paths and chat behavior agree. The 19-path contract includes operations without current live parity evidence. |

Google hypotheses carried forward:

1. A homogeneous provider pool serves both hosts: refuted; host/model/provider paths differ.
2. Model and context identity is uniform across the fleet: refuted; the declared model and engine paths differ.
3. Output cap alone explains the Qwen4 `READY` mismatch: unresolved; the earlier short completion and later `reasoning_effort=none` success changed more than one request condition.
4. Gateway transformation corrupts tested text/tool/structured responses: no defect found on tested vLLM and Strata paths; other provider/options remain open.
5. Long SSE silence needs heartbeat handling: unknown; no long silent-stream probe.
6. All upstream error responses identify dispatch certainty: incomplete. Local fault-state tests pass and observed admission rejections are pre-dispatch, but the MS-S1 37th-request 503 lacks a recorded public dispatch state, and ambiguous upstream/mid-stream failures were not induced live.
7. Semantic cache can replay stale results: not assessed live; semantic cache is disabled.
8. Trace correlation and redaction are complete: unproven; live end-to-end Tempo receipt and a complete sink audit are still missing.
9. Workers are interchangeable or fleet balanced: not a supported claim; `least_busy` is process-local and unused by production routing.

`os_tuning_kernel_memory` no longer fails in the corrected complete run; the failure was corrected at its test contract. No claim of general compatibility with every kernel or tuning profile follows from that correction.

## Retained support envelope

The measured envelope is artifact `44e5658b…` on the two named hosts; authenticated `n=1` chat requests for `engineering/lead` (vLLM), `engineering/deep` (Strata), and `engineering/qwen4-loom` (HRX Loom); plain/stream output with valid single-choice, finish, and usage behavior on the measured synthetic profiles; tool-call and strict JSON Schema generation on the two 5820 routes; explicit pre-dispatch rejection for tool and structured requests on Qwen4; missing-key 401/challenge and restricted-identity 403; and the measured 30-minute loads and 36/37 breakpoint/recovery runs. Requests above the admission boundary may be rejected; the 5820 rejection is explicitly `not_dispatched`, while the MS-S1 503 does not expose dispatch state in the captured response.

The envelope does not include provider parity for all OpenAPI request fields or management operations, `n>1`, Qwen4 tools/structured output, fleet-wide balancing, live semantic-cache behavior, central Tempo/Grafana/alert receipt, long silent streams, survival of worker/host loss or deliberate OOM, high availability, or production rollback. This boundary is not yet independently reviewed against the gateway's stated purpose, so it does not close HMG-05.

## Scheduled reconciliation completion and post-run validation

The normal per-host MS-S1 timer ran `playbooks/reconcile.yml` from the immutable snapshot at SHA `9e48c2060b10c646609915ec39759040181715a7`. The run started at 14:34:19 UTC and finished at 14:37:21 UTC with exit 0: `134 ok, 2 changed, 0 failed, 0 unreachable, 160 skipped`. Evidence is in `/home/mike/.local/share/aihost/reconcile/evidence/ai-ms-s1-max-01/2026-12-09T143419Z/`; the manifest status is `captured`, finalization is `complete`, and the controller snapshot was clean and lock-acquired. The scheduled job did not restore an older release.

The post-run observer at 14:40:29 UTC verified MS-S1 still serves artifact `44e5658b73b8011ec500cfcfe40624918496410449c6f4a3b62e0068dc3127eb`, manifest `8c9c9fc76089d4f37a2b213a45e261f3fe159afb38cb5fc56f2114e6dc86f545`, dependency lock `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa`, environment `b9eaa303b0448bbc08eb4942d710b4fdf768b1f188ba59010decbc05c1849df5`, RELEASE_ID file `e9d3282c4789ff6599229ebe438578da1512f0d4ad28f91faf695a894887714d`, and unit `f0a5d044950ab07a4d92e241957cf46db2b750d0104cb9e5fc196edc299b122f`. The gateway is ready with 1/1 worker, active=0, queued=0; service PID remains `3127597`; recovery timer is active; cgroup and kernel OOM counters are zero. It remains on the expected release after the scheduled reconcile and after the two pre-dispatch feature checks.

A metadata-only journal count for `unauthorized: Invalid API Key` on MS-S1 from 14:34:00 through 14:41 UTC returned zero. This only says the message did not recur in that interval; it does not identify the earlier caller or establish why older entries occurred.

## Verdict and remaining actions

**PARTIALLY SUPPORTED.** The pushed desired release is the same content-addressed artifact on both hosts and is stable through the currently verified operations. Current auth and `n=2` behavior agree with the local contract; tested tool and structured-output paths work on both 5820 engines. Sustained and bounded-breakpoint evidence is materially stronger than idle-only smoke. HMG-04 still has untested provider/options combinations, HMG-06 has incomplete live schema parity, HMG-05 has an unresolved earlier 5820 device-loss event and untested disruptive operations, and no independent reviewer has approved excluding those guarantees from the support purpose.

Exact remaining actions and dependencies:

1. Diagnose and disposition the earlier 5820 Intel `DEVICE_LOST` event using the existing safe logs/metrics. Do not attribute it to engine or gateway without correlated evidence.
2. Complete HMG-04/HMG-06 for every retained schema feature/provider/host combination, or make a reviewed schema/runtime narrowing with regression tests. Admin mutations and disruptive engine faults remain outside the live probes performed here.
3. Independently review whether the proposed support envelope may exclude worker/host loss, OOM survival, sustained capacity outside the measured profiles, and production rollback. Until reviewed, HMG-05 remains partial.
4. Commit and push this new report without staging the pre-existing untracked 09:15 report. Since the report-only commit advances `main`, use the documented `docs/operations/reconciliation-reloads.md` controller snapshot handoff for that exact pushed SHA, then verify controller-owned reconciliation preserves both deployed release IDs. Do not bypass the snapshot or compete with a running job.

Do not mark the gateway `SUPPORTED BY EVIDENCE` while any of these items remains open.
