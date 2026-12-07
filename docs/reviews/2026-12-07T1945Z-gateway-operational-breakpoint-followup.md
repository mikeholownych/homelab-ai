# Homelab-AI gateway parity and operational qualification — follow-up

**Evidence cut:** 2026-12-07 20:08 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected or modified.

## Decision

Both serving hosts now match the same committed, controller-pinned gateway artifact and intended production configuration. The 5820 temporary breakpoint profile was restored in committed inventory, the controller snapshot was advanced using the documented handoff, and scheduled reconciliation subsequently preserved the release on MS-S1. Fresh post-reconciliation snapshots and bounded live checks show both endpoints ready and idle.

The evidence goes beyond idle smokes. MS-S1 previously completed a 30-minute, eight-way sustained run (813/813 successful requests). The 5820 sustained run stopped after its first two HTTP 503 responses at 10m05s; it recovered to stable readiness in 331.39 seconds and passed a known-good smoke. A separate 5820 breakpoint ramp passed 16 and 32 requests, then stopped on its first failure at 64 concurrent requests (36 HTTP 200, 28 HTTP 429, harness class `limited`). The same-host incident capture and recovery completed before any further host work; stable recovery was observed 53.952 seconds after the failed batch ended, followed by a passing smoke. Neither 5820 failure produced an OOM, worker loss, or persistent readiness loss. The 429 is an observed admission boundary; because the safe probe did not retain its response body and did not isolate the exact quota bucket, it is not evidence of backend capacity or host breaking point.

The gateway is not **SUPPORTED BY EVIDENCE** for its entire intended surface. HMG-04/HMG-06 remain partial for untested provider/feature/schema combinations, HMG-05 still lacks disruptive worker/host/resource/rollback qualification, upstream 503 and mid-stream error certainty is local-only, and no independent severity-register review established the absence of High/Critical issues in the envelope. The supported envelope below is intentionally narrow.

## Repository and release identity

- Repository: `/home/mike/Projects/aihost`, branch `main`.
- Runtime desired-state commit and controller pin: `6b1303274281ad1780ddb5713b45e9e877b76264` (`ops(qualification): restore 5820 production profile`). Later `main` commits add only this follow-up report and report corrections; the two host variable files are identical between the pin and current `main`. The source worktree was clean before this report was added; the earlier task-owned temporary profile and its restoration were separately committed and pushed. No pre-existing user changes were altered.
- The temporary test-profile commit was `caaad698a5fa6a0526073511b710b68d74ccec88`; it affected only 5820 gateway limits and the qualification quota. The restoration commit above removed the temporary overrides and restored the original 60/minute quota. Both commits are on `origin/main`.
- No dependencies were installed or upgraded. The two profile commits have no dependency-input changes.
- Gateway artifact digest on both hosts: `f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8`.
- Content manifest digest: `a99d61859013bc75c61d23a988cd54964af70511bf551e40caeea1e3d639f8c8`.
- Dependency lock digest: `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa`.

| Host | Full live release ID | Manifest SHA-256 | Dependency lock SHA-256 | Release-ID file SHA-256 | Environment SHA-256 | Unit SHA-256 |
|---|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8` | `a99d61859013bc75c61d23a988cd54964af70511bf551e40caeea1e3d639f8c8` | `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa` | `732824dd31792358236eb2da2b568b1f6af7fa61a8755b5892720438536e013e` | `c21168a82d31f3a7b6f34084bcba72b4cc68b42537be024ca01fa3b183faa36e` | `5e5ba9908c9150a1b831245d248aa76cc1d7910c09d7c920997b6028da3a8ac0` |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8` | `a99d61859013bc75c61d23a988cd54964af70511bf551e40caeea1e3d639f8c8` | `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa` | `cde7413bb9623c3f7a0b2da4bb165b838241d17900fbca8d47e20b62459715bb` | `8115e9ac508ec1b3986ec80ad7c0ff7c7d31368bed13a7ebddd7dc5c07215d37` | `d4ca1c5643fbda3b7e5a4c04b32a724b7547e39a7298edf4fdf9a1fd9ede91ca` |

The host-prefixed release IDs, environments, unit files and release-ID files are intentionally different. Both IDs name the same full artifact digest and both manifest and dependency lock hashes match. The live artifact verifier passed on both hosts.

## Reconciliation authority, drift and handoff

The authoritative unattended desired state is the immutable controller snapshot at `/home/mike/.local/share/aihost/reconcile/snapshot`. The primary `aihost-reconcile.timer`/service owns 5820; `aihost-reconcile-ai-ms-s1-max-01.timer`/service owns MS-S1. At the evidence cut both timers were active, both services inactive, and the snapshot checkout was clean and detached at `6b1303274281ad1780ddb5713b45e9e877b76264`. Both unit descriptions named that exact snapshot. The established shared snapshot/host lock paths were idle before handoff.

The prior rollback was expected behavior: snapshot `c6269c195b40da021a1a945f658420a6bbd96df7` named MS-S1 artifact `7ebc19e`; its reconciliation correctly restored that committed desired state. It was not a host-side identity mismatch. A manually changed host is transient until the pinned snapshot changes.

The exact profile handoff and deployment sequence was:

1. Committed/pushed the bounded 5820-only expanded profile (`caaad698…`) and confirmed no dependency-input diff, controller services inactive, timers active and locks idle.
2. Advanced the controller snapshot with `playbooks/reconcile-controller.yml`, skipping only verified unchanged `controller_tools_bootstrap` and `controller_vllm_top_build` tasks. Existing snapshot Ansible `2.21.3` and `vllm-top 1.1.1` matched their pinned inputs. The scheduled 5820 service ran 19:01:35–19:05:01 UTC under that snapshot and installed the bounded profile.
3. Ran the 5820 breakpoints and captured same-host recovery before any other host testing.
4. Restored 5820 production configuration in commit `6b130327…`: global dispatch `32`, per-client dispatch `8`, qualification quota `60/minute`; the temporary `64/64` overrides and `100/minute` quota are absent from current inventory.
5. Advanced the controller to the full pushed SHA `6b1303274281ad1780ddb5713b45e9e877b76264`. A mistyped full-length SHA was rejected before snapshot checkout; the corrected exact SHA was accepted. No host or snapshot worktree change occurred from the rejected invocation.
6. Ran the controller-owned primary service on 5820 at 19:20:08–19:23:34 UTC: `ok=180 changed=7 unreachable=0 failed=0 skipped=47`; stamp recorded `git_sha=6b130327…`, success. The 5820 production environment hash became `c21168a82d31f3a7b6f34084bcba72b4cc68b42537be024ca01fa3b183faa36e`.
7. The scheduled MS1 service ran at 19:31:50–19:34:21 UTC under the same snapshot: `ok=124 changed=1 unreachable=0 failed=0 skipped=102`; stamp recorded the same full SHA and success. The MS1 production environment remained `8115e9ac…`.

The controller snapshot was not disabled, raced, or bypassed. The prior explanation for rollback remains current: the controller reapplies its committed immutable input.

## Before/after live state and evidence

| Host and time (UTC) | State, worker count, queue, timer, OOM | Release/config identity |
|---|---|---|
| 5820 pre-expanded batch, 19:08:35 | Ready; 3 workers; active=0, queued=0; recovery timer active; zero OOM. | Exact `f414…`; temporary environment `81ba54f4bd35a62d9621fc8cc737585a8d71171c333da17928b52b34523b45ab`. |
| 5820 post-restoration, 19:34:51 | Ready; 3 workers; idle; timer active; zero OOM; host `MemAvailable=44,768,612 KiB`. | Artifact verifier passed; production environment `c21168a82d31f3a7b6f34084bcba72b4cc68b42537be024ca01fa3b183faa36e`; unit `5e5ba990…`. |
| MS-S1 pre-scheduled check, 19:27:35 | Ready; 2 workers; idle; timer active; zero OOM; `MemAvailable=43,996,860 KiB`. | Exact `f414…`; production environment `8115e9ac…`; unit `d4ca1c56…`. |
| Both after their current controller reconciliations, 19:41:13–19:41:16 | 5820 ready/idle, 3 workers; MS1 ready/idle, 2 workers; both timers active, service units active, OOM kill count zero. | Exact artifact and verifier pass on both; full manifest/lock/environment/unit/release-ID hashes in the identity table above. |
| Final post-trace observation, 19:48:20–19:48:24 | 5820 ready/idle, 3 workers; MS1 ready/idle, 2 workers; timers and gateway units active; OOM kill count zero. | Artifact digest, host release IDs, environment hashes and unit hashes unchanged from the identity table. |
| After scheduled 5820 reconciliation, 20:07:59–20:08:02 | 5820 ready/idle, 3 workers; MS1 ready/idle, 2 workers; both timers and gateway units active; OOM kill count zero. | 5820 stamp records `git_sha=6b1303274281ad1780ddb5713b45e9e877b76264`, success at 20:07:29 UTC. Both artifact verifiers pass and all host hashes remain as listed above. |

Fresh plain/stream smoke `20261207T1937RPAR` returned 200/200, finish `stop`, usage and one choice on both hosts: 5820 route `engineering/lead` to `b0-live-vllm-worker1`; MS1 `engineering/interactive-rocm` to `ms-s1-hip-qwen38-27b`. A post-smoke snapshot confirmed both queues drained.

Fresh authentication evidence `20261207T1935AUTH` on both endpoints: missing credentials returned 401 with `WWW-Authenticate: Bearer realm="aihost-gateway"`; the existing under-scoped identity returned 403 without a challenge. No credentials were created or rotated. Fresh `n=2` evidence `20261207T1936N2` returned 422, `unsupported_feature`, `execution_status=not_dispatched`, and no route on both current endpoints. Local contract/schema tests cover these same outcomes.

Post-reconciliation tracing was rechecked with unique trace IDs: 5820 `20261207T1943TR5820` (`a1600b2c3d4e5f60718293a4b5c6d7e8`) and MS1 `20261207T1944TRMS1` (`b27192d6f30e4c5a81726354b0a1c2d3`). Tempo `/api/traces/{id}` returned 200 and eight spans per trace (`request`, `cache`, `admission`, `inference` for each plain/stream request). Observed attributes were route/worker/request/model/usage/status metadata. The trace records contained no synthetic prompt, generated `READY` text, authorization header or tool arguments. This is targeted sink evidence, not a full audit of every log/trace sink.

### Invalid API-key log hypothesis

The supplied MS1 log bursts are plausibly from an observability client. Gateway engine-stat polling defaults to one second (`orchestrator_runtime/health.py:90,587-595`) and its engine collection uses authenticated worker requests; the gateway `/v1/models` health probe is every ten seconds (`orchestrator_gateway/__main__.py:180-181`). The host textfile metrics service ran once per minute and does not match the approximately one-second burst. Current gateway worker credentials match the source configuration. Since the backend log lines lack caller and path, the precise client is unconfirmed; classify “observability client with a stale/wrong key” as the leading hypothesis, not a proven cause. No credential was changed.

## Live load and same-host recovery

All live load was synthetic, cache-bypassed, sequential and bounded; no generated tool was executed. At the first unexpected status, request generation stopped. Evidence retained status/shape/timing/resource metadata only, with no response text, prompts, tool arguments or credentials.

| Host / phase | Result and stop boundary | Incident/recovery result |
|---|---|---|
| 5820 production sustained `20261207T1818S5820` | Concurrency 8, 505 requests over 605.352 seconds; 503 HTTP 200 and two HTTP 503 `blocked`; goodput 0.8293 rps. First failure was sequence 502 at 18:27:17.952 UTC; generation stopped. The concurrent stream with empty completion was also classified as a response-contract failure. | Independent observer: three ready/idle samples by 18:32:47.964; 331.39 seconds from first failure. 3/3 workers, recovery timer active, zero cgroup/kernel OOM. Subsequent known-good smoke passed; final queue drained. The sustained playbook’s own recovery timer started after 211 post-failure snapshots, so its 899.281 seconds is not the recovery time. |
| 5820 breakpoint `20261207T1908BP5820`, level 16 (runner profile defaulted to production; host inventory held the bounded profile) | 16/16 HTTP 200 in 1.592 seconds. | Ready, 3 workers, idle, timer active, no OOM. |
| 5820 expanded breakpoint `20261207T1912BP32T`, level 32 | 32/32 HTTP 200 in 3.125 seconds. | Ready, 3 workers, idle, timer active, no OOM. |
| 5820 expanded breakpoint `20261207T1915BP64T`, level 64 | First failure boundary: 36 HTTP 200 and 28 HTTP 429, harness class `limited`; 3.513 seconds. The harness stores no error body/code, so the exact quota bucket is unproven. This is an admission boundary, not a backend-capacity result. | Incident snapshot persisted before recovery polling; recovery observer returned stable in 53.952 seconds from batch end; 3/3 workers, ready/idle, zero OOM. Two post-recovery smoke requests returned 200. Only after this gate passed was work allowed to move to MS1. |
| MS1 sustained `20261207T1536MS1` (earlier same-artifact evidence) | Concurrency 8 for 1,816.883 seconds (30m17s); 813/813 HTTP 200, 406 streaming and 407 non-streaming; 0.4475 goodput rps. | No failure boundary observed in this finite run. |
| MS1 expanded breakpoint `20261207T1652EXPMS1` (earlier same-artifact evidence) | Levels 16 and 32 passed; at 64, 35 HTTP 200 and 29 HTTP 429 `limited`; generation stopped. | Incident capture, stable recovery, known-good smoke and production-profile restoration passed before 5820 was subsequently tested. |

No OOM, host instability, worker loss or service restart was observed in these runs. The first 429 boundary measures configured gateway admission behavior only; no host resource boundary was reached. Sustained 5820 operation did expose a gateway/upstream failure after approximately ten minutes, and remains a failed sustained gate.

## Provider-by-host/API feature conformance

The API subset is OpenAPI `2026-12-06.v1` in `schemas/gateway-provider.openapi.json`, with contract details in `docs/superpowers/specs/2026-12-06-gateway-provider-contract.md`. The current artifact is `f414…`. “Pass” means bounded synthetic shape/capability evidence, not semantic quality or universal parameter behavior.

| Host / route / provider | Plain + stream, finish, usage, `n=1` | Inert tool / parallel tool | JSON Schema / `json_object` | Other capability evidence | Limitation |
|---|---|---|---|---|---|
| 5820 `engineering/lead` / vLLM | Pass; one choice index 0, `stop`, usage. Fresh 19:37 plain/stream pass. | Structurally valid; no generated tool executed. | Both pass. | `max_completion_tokens`, `top_p`, penalties, `stop`, `seed`, reasoning `none`, default, `interactive`, `auto` probed. | Synthetic requests and representative options only. |
| 5820 `engineering/lead-reasoning` / vLLM | Pass for bounded probes. | Structurally valid, including parallel. | Both pass. | Token cap, `top_p`, penalties and reasoning `none`. | No broad reasoning-length or prompt-family guarantee. |
| 5820 `engineering/deep` / Strata | Pass for bounded probes. | Tool call passes; parallel call passes at 512-token cap after a 128-token attempt ended `length`. | Both pass. | Token cap, `top_p`, penalties. | Higher cap applies only to the tested two-call shape. |
| 5820 `engineering/interactive-rocm` / remote MS1 HIP llama.cpp | Pass for bounded probes. | Structurally valid, including parallel. | Both pass. | Token cap, `top_p`, penalties, image rejection. | Evidence applies to this remote route only. |
| MS1 `engineering/interactive-rocm` / HIP llama.cpp | Pass; fresh 19:37 plain/stream. | Structurally valid, including parallel. | Both pass. | Token cap, `top_p`, penalties, `stop`, `seed`, reasoning `none`, default route and image rejection. | Bounded synthetic cases only. |
| MS1 `engineering/interactive-moe` / Vulkan llama.cpp | Plain and stream pass. The earlier plain miss was the review harness’s exact `READY` assertion; `is_ready_response()` now accepts normal punctuation/case/whitespace. Fresh probe `20261207T1753MOE` passed both modes with status/finish/usage and expected route. | Structurally valid, including parallel. | Both pass. | Token cap, `top_p`, penalties, `stop`, `seed`, reasoning `none`, image rejection. | Fix was to the checker, not a gateway transformation defect. No semantic-quality claim. |

Cross-cutting contract evidence:

| Feature | Live result | Local coverage / limitation |
|---|---|---|
| Ordinary text, stream, finish reason, usage when emitted, one-choice semantics | Pass on the six routes above for bounded probes; fresh plain/stream on both endpoints at 19:37. | Adapter/review tests cover choice cardinality, finish, usage and stream termination. No general semantic quality/SLO claim. |
| `n>1` | Fresh on both: 422 `unsupported_feature`, `not_dispatched`, no route. | Contract and support-probe tests. Multiple choices remain unsupported. |
| Inert tool calls and parallel calls | Positive bounded shape evidence on all six routes; generated calls were never executed. | Fake-provider/schema tests; no real tool side effects tested. |
| Non-strict JSON Schema and `json_object` | Positive bounded shape evidence on all six routes. | Local schema/adapter tests. Strict tool and strict JSON modes reject pre-dispatch with 422. |
| Image/vision | All six paths reject with 422 `capability_unsupported`, `not_dispatched`; live capability is false. | No image sent to a worker. |
| Sampling/stop/seed/reasoning options | Representative bounded probes passed on the routes enumerated above. | Not every option was tested on every provider. `reasoning_effort=none` does not prove low/medium/high. |
| Stream `include_usage` | Explicit `true` returned usage on 5820 lead and MS1 HIP; exact traces are in previous report. | `false` and live usage omission by any provider remain unverified. |
| Default/task-class routes | Default on both and 5820 `interactive`/`auto` passed. | `interactive-fast` and full no-model/default policy matrix remain open. |
| Auth/read-only/admin/error parity | Fresh 401/403 above; selected 422 behavior matches. | Not every OpenAPI operation was live-probed; live 503 body/header parity is not captured. |

## HMG gates and Google hypotheses

| Gate | Status | Evidence and boundary |
|---|---|---|
| HMG-01 — `n=1` contract | **PASS for tested contract** | Fresh plain/stream and one-choice behavior pass on both current endpoints. Fresh `n=2` is rejected before dispatch on both. Other schema parameters remain under HMG-04/06. |
| HMG-02 — authentication | **PASS for tested paths** | Fresh missing-credential 401 with Bearer challenge and under-scoped 403 without challenge on both hosts; no credential changes. |
| HMG-03 — `least_busy` boundary | **PASS for narrow process-local contract** | Deterministic process-local active-slot utilization; one gateway process per host sees local worker state. Production routes do not use this strategy. No fleet-wide or shared-state claim. |
| HMG-04 — real-provider conformance | **PARTIAL** | Six routes have bounded text/stream/finish/usage plus tool/structured-output evidence. Explicit usage omission, some option/route combinations and full schema operation parity remain open. |
| HMG-05 — operations | **PARTIAL / OPEN** | MS1 30m plateau passed; 5820 stopped after two 503 at 10m05. 5820 breakpoint stopped on first 429 at 64 and recovered; MS1 prior 64 boundary also 429. No host/resource failure was induced. Worker loss/restart, actual resource exhaustion, host failure, sustained 5820 target plateau and production rollback exercise remain untested. |
| HMG-06 — schema/runtime parity | **PARTIAL** | OpenAPI and local schema/route tests pass; current 401/403/422 and selected positive paths agree. Not every operation, error body/header or feature/provider combination was live-tested. |
| High/Critical issue disposition | **OPEN** | No independent severity-register review or separate sign-off is available in this evidence cut. |

| # | Google hypothesis | Current disposition |
|---:|---|---|
| 1 | One gateway host and homogeneous worker pool serve every route. | Refuted: two independent front doors, 3/2 workers, vLLM, Strata, HIP and Vulkan paths. |
| 2 | Previously stated model/context identities describe the fleet. | Refuted for observed routes; model/context identities vary by host/engine. |
| 3 | Small output caps explain reasoning truncation. | Partly supported by representative token-cap probes; no general reasoning-length boundary is established. |
| 4 | Gateway/provider transformations corrupt choices, tools, finish, usage or structured output. | Partly refuted on six bounded paths; untested combinations and omitted usage remain. Interactive-MOE checker mismatch was resolved as a harness assertion defect. |
| 5 | Long SSE silence requires heartbeats. | Unknown; only short streams were exercised. |
| 6 | Errors fail to state whether dispatch occurred. | `n>1` live pre-dispatch state is confirmed. 503/429 body and upstream dispatch ambiguity remain unverified live; deterministic local tests cover logic. |
| 7 | Semantic cache can replay stale tool/action results. | Live semantic cache disabled; no live hit/replay claim. Local bypass coverage passes. |
| 8 | Trace correlation/redaction is incomplete. | Fresh unique trace IDs after both current reconciliations return 200 from Tempo, eight spans each; targeted prompt/output/auth/tool-argument searches are absent. This is not a full sink audit. |
| 9 | Heterogeneous workers are interchangeable or fleet-balanced. | Refuted as a supported claim: `least_busy` is local and unused by production routes; no fleet-wide balancing. |

## Error certainty, cache, rollback and operational scope

- Deterministic local fake-provider tests cover queue-full, breaker-open, timeout, ambiguous dispatch, mid-stream drop, cancellation, malformed output, unavailable worker and retry suppression. They establish gateway logic, not live-provider behavior.
- Safe live `n>1` rejection is `not_dispatched`. Upstream 503 and 429 bodies were intentionally not retained, so their dispatch certainty and exact quota source remain unknown.
- Live semantic cache is disabled. No live cache-hit or replay behavior is claimed.
- Current rollback inventory still retains the prior artifact directories recorded in the preceding report; the artifact verifier passed for current releases. Activation recovery journals/timers and controller rollback paths were reviewed, but a production rollback was not exercised. Recovery timer presence alone is not treated as a recovery guarantee.
- The prior verified application rollback target is artifact `af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`, manifest `b0782fe12ce7a5303ba04fedf72144cbbb8d7f3c6141a60b9dabfd842008f624`. Its installed release directories are `/var/lib/aihost/releases/t5820-gateway-sha256-af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8` and `/var/lib/aihost/releases/ms-s1-gateway-sha256-af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`; prior release-ID file hashes are `7fbcef758f3e8c65613e6bc55feca65de02a6ce135b6bf081087f9d74360026f` (5820) and `e3ed259e83c15d8887223fd0e96c052b0d0614d396a7fa981bd6b6aede6d5b6b` (MS1). The verifier passed on those directories in the prior evidence cut. This is a rollback target, not a rollback exercise.
- The evidence-backed envelope is authenticated TLS Chat Completions with `n=1`, synthetic ordinary text, cache bypass, short bounded output, plain/stream modes, tested route aliases and only the provider/features explicitly enumerated above. It excludes HA, fleet load balancing, worker-loss recovery, host-failure tolerance, OOM/resource-exhaustion survival, general capacity/SLO, live ambiguous-upstream error certainty, and untested OpenAPI options/operations. Whether those exclusions satisfy the gateway’s intended project purpose still needs independent review.

## Local, repository, Ansible, schema and live checks

| Command / check | Result |
|---|---|
| `sh scripts/check-gateway-quality` | PASS, 319 tests in 86.16 seconds on the restored source/profile. |
| `.venv/bin/pytest -q tests/test_gateway_review_probe.py tests/test_gateway_breakpoint_probe.py tests/test_gateway_sustained_probe.py` | PASS, 11 tests. |
| `.venv/bin/pytest -q` after duplicate-TTFT and kernel-memory test corrections | PASS, 1,191 passed, 19 skipped, 136 subtests, zero failures, one Starlette/httpx deprecation warning; 879.32 seconds. Subsequent source changes in this report task are inventory restoration and documentation only; gateway/test code did not change. |
| `gateway-artifact.py . gateway-requirements.lock --digest` | PASS, `f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8`. |
| Ansible syntax checks for controller, reconcile, sustained/breakpoint/recovery/review/support/worker-observability playbooks | PASS, all eight. |
| `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile.yml --check --diff --limit ai-5820-01,ai-ms-s1-max-01` | PASS exit 0. 5820 `138 ok/3 predicted changed/89 skipped`; MS1 `93 ok/3 predicted changed/134 skipped`. Diffs were check-mode predictions including the timestamp/unknown-SHA stamp; actual stamps remained `git_sha=6b130327…`, success at 19:23:32 and 19:34:19 UTC. Post-check snapshots at 19:41 confirmed both exact artifact/config hashes and healthy idle state. |
| `git diff --check` | PASS before report authoring; final report patch is to be checked before commit. |
| Live smoke/auth/n=2/trace | PASS as summarized above; private evidence IDs `20261207T1935AUTH`, `20261207T1936N2`, `20261207T1937RPAR`, `20261207T1943TR5820`, `20261207T1944TRMS1`. |

Earlier live provider matrix, usage probes, trace and targeted redaction results are detailed in [`2026-12-07T1715Z-gateway-release-parity-followup.md`](2026-12-07T1715Z-gateway-release-parity-followup.md). Evidence files remain under ignored, mode-0600 private directories in `evidence/`; no raw secret or generated response was added to this report.

### `os_tuning_kernel_memory` full-suite disposition

The prior expectation was stale, not an unrelated failure. `roles/os_tuning/tasks/emit_checks.yml:53` emits the applicable optional warning, `roles/validation/files/aggregate_validation.py:40` includes it, and `tests/test_data_contracts.py:302-303` asserts applicability and severity. The corrected full-suite run passed; no product defect remains evidenced here.

## Supported envelope and exact remaining actions

**PARTIALLY SUPPORTED.** Release parity, controller authority, current authentication, `n=1`/`n>1`, process-local routing boundary, selected provider features, and bounded operations have current evidence. The 5820 sustained failure, the two 64-request 429 admission boundaries, untested fault/capacity guarantees, incomplete schema/provider matrix and absence of independent severity review prevent the broader supported claim.

Remaining actions and dependencies:

1. Resolve HMG-04/HMG-06 by testing each retained OpenAPI feature/operation on every claimed provider route (including `stream_options.include_usage=false`, provider usage omission, remaining option combinations and live 503 response parity), or narrow the contract with regression tests and independent review.
2. Keep HMG-05 open until the intended operating envelope is independently accepted or a safe qualification lane supports worker-loss/restart, resource exhaustion, host failure and rollback exercise. The observed 429 is an admission limit, not a backend breaking point; the 5820 sustained 503 failure still requires diagnosis before claiming a 30-minute plateau.
3. Obtain independent review of the envelope and the severity-tracked issue register; the current evidence does not establish that no High/Critical issue remains.
4. Attribute the MS1 invalid-key burst to a specific observability caller/path using request-correlated evidence. The current observability explanation is plausible but unconfirmed; do not rotate credentials based solely on these logs.
