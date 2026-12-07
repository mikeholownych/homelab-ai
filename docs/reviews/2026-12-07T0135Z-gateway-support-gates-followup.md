# Homelab-AI gateway support-gates follow-up

**Evidence cut:** 2026-12-07 01:40 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected or modified.

## Result

Both serving gateways now run the same reviewed gateway artifact and intended inventory-derived configuration. The immutable reconciliation snapshot is pinned to commit `e79334d3d83d0f55ab5e32fed4dec9ca2a18b165`; the regular MS-S1 timer ran once more after the rollout and left the exact release in place. Both hosts are ready, idle, and have healthy worker pools. The user authorized the dependency preconditions as part of remediation; the controller created the per-release virtual environments and installed the gateway dependency lock on each host. The lock and installed environments were verified, and `pip check` found no broken requirements.

Fresh live evidence now covers text and streaming across the six configured host/provider paths, one-choice behavior, finish metadata and emitted usage, non-strict tools, non-strict JSON Schema, authentication, and pre-dispatch rejection of `n>1` and strict modes. A bounded concurrency ramp on each host passed levels 1, 2, 4, and 8; at 16, each saw 8 HTTP 200 responses and 8 HTTP 503 responses. Load stopped at the first failure on each host. The incident capture and three-sample recovery observation completed on MS-S1 before load began on 5820, then on 5820 before qualification ended. Both services stayed ready and idle, with no OOM events.

The verdict remains partial. The `engineering/interactive-moe` plain-text probe did not meet the harness's exact `READY` content assertion, although it returned HTTP 200, one choice, `finish_reason=stop`, and usage; its paired stream passed. Other schema-claimed request options and modalities are not individually live-qualified across all routes. HMG-05's disruptive worker-loss, host-failure, sustained-load/goodput, resource-exhaustion, and production rollback properties remain untested. Those gaps are not waived by the successful bounded breakpoint run or by local fakes.

## Repository, artifact, and worktree

- Repository: `/home/mike/Projects/aihost`, branch `main`.
- Source release commit: `e79334d3d83d0f55ab5e32fed4dec9ca2a18b165`, present at `origin/main` at the evidence cut. The worktree was clean before this new report was added; earlier local/untracked user work was not reset, cleaned, stashed, overwritten, or reverted.
- Desired gateway artifact digest, recomputed with `roles/orchestrator_gateway/files/gateway-artifact.py`: `f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8`.
- Canonical content-manifest / deployed `ARTIFACT.json` SHA-256: `a99d61859013bc75c61d23a988cd54964af70511bf551e40caeea1e3d639f8c8`.
- Dependency-lock SHA-256: `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa`.
- Both production host variable files name the exact artifact digest. Their host-prefixed release IDs differ by design; their gateway source and lock manifest are identical. Environment and service-unit hashes differ by host as intended.

| Host | Full live release ID | `ARTIFACT.json` SHA-256 | `RELEASE_ID` file SHA-256 | Environment SHA-256 | Unit SHA-256 |
|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8` | `a99d61859013bc75c61d23a988cd54964af70511bf551e40caeea1e3d639f8c8` | `732824dd31792358236eb2da2b568b1f6af7fa61a8755b5892720438536e013e` | `c21168a82d31f3a7b6f34084bcba72b4cc68b42537be024ca01fa3b183faa36e` | `5e5ba9908c9150a1b831245d248aa76cc1d7910c09d7c920997b6028da3a8ac0` |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8` | `a99d61859013bc75c61d23a988cd54964af70511bf551e40caeea1e3d639f8c8` | `cde7413bb9623c3f7a0b2da4bb165b838241d17900fbca8d47e20b62459715bb` | `04a877ced7b06f4da3cc066ba2f81efa78d0f0af900227b6de8a69dc0bdd0418` | `d4ca1c5643fbda3b7e5a4c04b32a724b7547e39a7298edf4fdf9a1fd9ede91ca` |

Final content verification ran on each host with `/usr/local/libexec/aihost-gateway-artifact <release-dir> <release-dir>/gateway-requirements.lock --verify <release-dir>/ARTIFACT.json`; both passed. The release venv `pip check` returned `No broken requirements found` on both hosts. `python3-venv` was already present; its Ansible task reported unchanged. No dependency was installed by hand on a host.

## Reconciliation ownership, drift cause, and handoff

The authoritative unattended desired state is the committed snapshot checked out at `/home/mike/.local/share/aihost/reconcile/snapshot`. The source checkout under `/home/mike/Projects/aihost` is only an input until that snapshot is advanced. `run-ansible-snapshot` checks out the pinned commit and runs `reconcile.yml` under the shared snapshot lock and per-host lock. The primary `aihost-reconcile.timer` targets `ai-5820-01`; `aihost-reconcile-ai-ms-s1-max-01.timer` targets MS-S1. Both timers remain active. Their latest scheduled times at final verification were 02:00:26Z and 02:30:29Z, respectively. Their services were inactive with successful results after completion.

The reported `c6269c195b40da021a1a945f658420a6bbd96df7` snapshot committed `7ebc19e` release IDs for both hosts. Reconciliation from that snapshot restoring MS-S1 to `7ebc19e` was expected behavior, not a host-side identity collision: the controller faithfully reapplied the committed host variables. The later pre-handoff controller snapshot, `4c085e2c27b66c54ad259cced6892372b7ef5ec2`, committed `af703905…` for both hosts and its 00:30 MS-S1 run applied that release. In each case, a manual or source-only release change could not remain authoritative while the snapshot still named an older release.

The controller update followed `docs/operations/reconciliation-reloads.md`:

1. Confirmed the prior snapshot services and locks were idle, the pushed commit existed, dependency inputs were unchanged, and the existing controller tools were valid.
2. Used the documented snapshot handoff under `/home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock`, targeting commit `e79334d3d83d0f55ab5e32fed4dec9ca2a18b165`. The only skipped tags were `controller_tools_bootstrap` and `controller_vllm_top_build`, because their inputs were unchanged and the existing tools were verified.
3. Verified the snapshot checkout was clean at `e79334d3d83d0f55ab5e32fed4dec9ca2a18b165`, both systemd unit descriptions referenced it, and both timers stayed active.
4. Started and completed `systemctl --user start --wait aihost-reconcile.service`; verified 5820's release identity, hashes, and health.
5. Started and completed `systemctl --user start --wait aihost-reconcile-ai-ms-s1-max-01.service`; independently verified MS-S1.
6. The normal MS-S1 timer fired again at 01:30:26Z during final review. It used the same `e79334d3…` snapshot and completed at 01:32:32Z with `124 ok, 2 changed, 102 skipped, 0 failed, 0 unreachable`. The changes were reconciliation bookkeeping; gateway readiness passed. The final post-run hashes and release IDs still match the reviewed artifact.

The controller also has candidate-recovery and worker-watchdog machinery; the candidate-recovery record observed in the prior support report was terminal `restored_verified`, and these are not separate desired-release sources. Host-local gateway activation-recovery timers are active on both servers. The daily gateway backup timer does not deploy releases. A separate `nexus-gateway-conformance.timer` appeared in the mike-dev timer listing; the prior report classified it as probe/consumer-only. This turn did not inspect or invoke its code or repository. The current pinned Ansible entry point and both scheduled reconciliation timers resolve to the same snapshot. No timer was paused or bypassed, and no competing rollout ran.

Controller evidence:

| Target | Evidence directory | Started–finished UTC | Result |
|---|---|---|---|
| 5820 | `/home/mike/.local/share/aihost/reconcile/evidence/ai-5820-01/2026-12-07T010149Z` | 01:01:49–01:05:19 | exit 0; 179 ok, 15 changed, 48 skipped |
| MS-S1 | `/home/mike/.local/share/aihost/reconcile/evidence/ai-ms-s1-max-01/2026-12-07T010625Z` | 01:06:26–01:08:32 | exit 0; 127 ok, 15 changed, 100 skipped |
| MS-S1 scheduled verification | `/home/mike/.local/share/aihost/reconcile/evidence/ai-ms-s1-max-01/2026-12-07T013027Z` | 01:30:28–01:32:31 | exit 0; 124 ok, 2 changed, 102 skipped |

## Before/after host evidence

At the 00:55 UTC pre-deployment baseline, both gateways were running the previous `af703…` artifact, ready and idle, with their expected 3/3 and 2/2 worker pools. Both recovery timers were active. Gateway cgroups were approximately 43 MB of the 1 GiB limit; OOM counters were zero. The source-authored pre-deployment smoke ran one normal and one streamed request on each host. The 5820 32-token smoke passed; MS-S1's 32-token request ended with `length`, so the justified 256-token follow-up was used and passed. These are pre-deployment baselines only.

At 01:40:39Z, after the scheduled controller run and all live probes:

| Host | Service / readiness | Workers | Active / queued | Recovery timer | Cache | Cgroup memory / max | OOM events |
|---|---|---:|---:|---|---|---|---|
| 5820 | active / ready | 3/3 healthy | 0 / 0 | active | semantic disabled | 41.3 MB / 1 GiB | all zero |
| MS-S1 | active / ready | 2/2 healthy | 0 / 0 | active | semantic disabled | 44.5 MB / 1 GiB | all zero |

`MemAvailable` at this final observation was 44.98 GB / 64.20 GB on 5820 and 49.56 GB / 128.65 GB on MS-S1. Both gateways passed strict health, artifact verification, and idle checks after the final probe batch.

Both processes remained ready through the 16-request overload batches. The incident snapshots showed zero active/queued work after the batches, no kernel OOM messages, and no cgroup `max`, `oom`, or `oom_kill` events. Host memory remained above the qualification plan's stop threshold. The single gateway service process on each host had exactly one PID in its systemd cgroup; the configured workers are visible to that local process. There is no shared gateway load state across hosts.

## Live provider and schema conformance matrix

The review harness used one normal request and one SSE request at concurrency one, `temperature=0`, `cache=false`, and a 256-token output cap. Evidence records are mode `0600` and omit response text and credentials. Every row below used the new `f414…` release.

| Gateway / alias | Provider path | Plain + stream | Choice / finish / usage | Inert tool | Non-strict JSON Schema | Qualification limit |
|---|---|---|---|---|---|---|
| 5820 / `engineering/lead` | vLLM `b0-live-vllm-worker1` | PASS, 200/200 | one choice index 0; `stop`; usage emitted | PASS, one valid `inert_probe`, `tool_calls` | PASS, exact shape, `stop` | Only this synthetic request shape/cap |
| 5820 / `engineering/lead-reasoning` | same vLLM worker | PASS, 200/200 | one choice index 0; `stop`; usage emitted | PASS | PASS | Reasoning controls themselves not exercised |
| 5820 / `engineering/deep` | Strata `b0-live-strata-deep-worker` | PASS, 200/200 | one choice index 0; `stop`; usage emitted | PASS | PASS | One bounded synthetic case per feature |
| 5820 / `engineering/interactive-rocm` | remote MS-S1 HIP llama.cpp worker | PASS, 200/200 | one choice index 0; `stop`; usage emitted | PASS | PASS | Remote worker only; no fleet-wide claim |
| MS-S1 / `engineering/interactive-rocm` | local HIP llama.cpp worker | PASS, 200/200 | one choice index 0; `stop`; usage emitted | PASS | PASS | One bounded synthetic case per feature |
| MS-S1 / `engineering/interactive-moe` | local Vulkan llama.cpp worker | Stream PASS; plain HTTP 200 but exact-output assertion did not pass | one choice index 0; `stop`; usage emitted | PASS | PASS | Plain result recorded as unresolved semantic conformance; response text was not retained or retried |

The `interactive-moe` plain request returned a six-character completion with successful HTTP and finish metadata, but the harness's `READY` content hash did not match. The paired stream matched the expected answer and completed with exactly one `stop` and one `[DONE]`. The evidence cannot distinguish model variance from a provider/adapter transformation, so this row is not called a full plain-text semantic pass.

Two additional 5820 route aliases, `engineering/interactive` and `engineering/auto`, each passed the same plain/stream smoke at 256 tokens, one choice, `stop`, and usage. Route evidence selected `interactive-model` and `engineering-auto`, respectively, both to the vLLM lead worker with no fallback. These aliases do not add provider paths and were not repeated for tool/JSON Schema. The task-class `interactive-fast` and the default route with the model field omitted remain unprobed.

Other live contract checks:

| Feature | Result on current release | Evidence boundary |
|---|---|---|
| `n=1` behavior | All six text/stream routes produced one choice at index 0. | `n` is omitted in these probes, exercising its schema default of 1. |
| `n>1` | PASS rejection on both gateways: HTTP 422, `unsupported_feature`, `execution_status=not_dispatched`, `retryable=false`. | One representative alias per gateway; no provider dispatch. |
| Strict function schema | HTTP 422 pre-dispatch on both gateways. | One representative alias per gateway. |
| Strict JSON Schema | HTTP 422 pre-dispatch on both gateways. | One representative alias per gateway. |
| Authentication | Both gateways: missing credential returns 401 with `WWW-Authenticate: Bearer realm="aihost-gateway"`; the existing under-scoped qualification credential returns 403 without a challenge. | Read-only `/v1/models` and `/admin/workers` requests; no credential creation/rotation. |
| OpenAPI-overload 503 | The live breakpoint batches returned 503 at level 16, classified by the probe as `service_unavailable`; the probe intentionally did not record response bodies. | Local regression asserts the response `type`, `code`, Retry-After, status and OpenAPI schema. Live body parity is therefore not directly observed. |
| Cache | `semantic_enabled=false` and empty in live health on both hosts. | All workload probes explicitly bypassed cache. No live cache-hit behavior is claimed. |
| Trace correlation | Current-release request trace IDs from both hosts were retrieved from Tempo at `10.0.8.2:3200` with HTTP 200; each had request/cache/admission/inference spans. | Span attribute keys included route, worker, request ID and token counts; no prompt text or tool arguments were present. Targeted gateway journal searches for the synthetic prompt markers, inert tool argument marker, and bearer material returned 0 matches on each host. This is a bounded targeted check, not a general log-retention audit. |

The OpenAPI 3.1.0 contract is `schemas/gateway-provider.openapi.json`, version `2026-12-06.v1`. Local route/schema consistency tests and the 503 response regression pass. The following schema claims remain unverified live across every relevant provider or need explicit narrowing before HMG-04/HMG-06 can close: `json_object` response format; `parallel_tool_calls`; image/vision requests; `reasoning_effort`; `max_completion_tokens`; `top_p`; presence/frequency penalties; `stop`; `seed`; stream `include_usage` behavior when a provider omits usage; enabled deterministic caching; and the documented `engineering/interactive-fast` task-class, default/no-model, and other route-policy paths. Harmless/unknown semantic-field rejection, all documented read-only APIs, and mutating admin APIs have local/schema evidence but not a complete live endpoint matrix. The currently observed workers all report `vision=false`; no image request was sent. Strict tool/JSON modes are explicitly rejected by the supported contract and were observed pre-dispatch.

### Google hypothesis updates

| # | Hypothesis | Current evidence and disposition |
|---:|---|---|
| 1 | Gateway lives on one host with a homogeneous worker pool. | Refuted for current topology: two independent gateway processes, 3 workers on 5820 and 2 on MS-S1, with vLLM, Strata, HIP, and Vulkan paths. |
| 2 | Previously asserted model/context identities describe the current fleet. | Refuted for the configured paths observed in health: 5820 lead is `Qwen3.8-27B-INT4` (65,536 context, reasoning budget 4,096); deep is `qwen3.8-flash-next-coder-iq1_m` (65,536, 4,096); its remote HIP route is `Qwen3.8-27B-UD-Q4_K_M` (65,536); MS-S1 Vulkan is `Qwen3.6-35B-A3B-MTP-UD-Q4_K_M` (32,768). Runtime capability values remain per-worker evidence; model family alone is not qualification. |
| 3 | Reasoning consumes a small output cap and truncates otherwise valid output. | Partially confirmed by prior bounded 32/64-token evidence. Current 256-token simple probes stop normally on all paths except the noted exact-text mismatch; this does not establish a universal cap for longer/reasoning requests. |
| 4 | Gateway/provider transformations can corrupt choices, tools, finish, usage, or structured output. | Partially refuted for six tested routes: one-choice index 0, `stop`, usage, tool-call shape and JSON Schema shape passed. `interactive-moe` plain exact-output mismatch remains unresolved; other schema fields/features are not tested. |
| 5 | Long SSE silence requires heartbeats. | Not reproduced or disproved. Short streams completed with one finish and `[DONE]`; no deliberate idle stream was held open, and no downstream idle-timeout boundary was measured. |
| 6 | Errors do not communicate whether dispatch occurred. | Known `n>1` rejection is live and explicitly `not_dispatched`; overload returned 503 at 16. Ambiguous upstream failures and mid-stream failures remain local-test-only because they were not induced on serving workers. |
| 7 | Semantic cache can replay stale action/tool responses. | Live semantic cache is disabled. Local cache-bypass tests remain the evidence; no live cache behavior is claimed. |
| 8 | Trace context/correlation and sensitive-data redaction are incomplete. | Current trace IDs from both hosts were retrieved from Tempo; span attributes contained correlation/route/usage metadata, not prompt or tool content. Targeted journal pattern counts were zero. This does not prove every log sink or trace attribute is safe. |
| 9 | Heterogeneous pools are implicitly interchangeable or fleet-balanced. | Refuted as a supported claim. Production route rules select `quality_first`/configured pools; `least_busy` is an implementation option based on process-local active-slot utilization and is not selected by the current production route. Each gateway makes independent decisions. No fleet-wide balancing or cross-engine parity claim is made. |

## HMG gate matrix

| Gate | Status | Evidence and remaining gap |
|---|---|---|
| HMG-01: one-choice contract | **PASS for tested request shapes; partial overall** | Current release on both hosts produced one choice for normal/stream requests; live `n>1` returned the declared 422 pre-dispatch error on both. Broader message/option combinations are not all live-tested. |
| HMG-02: authentication | **PASS for tested public/read-scope paths** | Fresh 401 challenge and 403 without challenge on both hosts. No credential mutation occurred. |
| HMG-03: least_busy boundary | **PASS for narrow process-local contract** | Source ranks active admitted requests over active slot capacity; current configured production routes use `quality_first`/configured routing, not `least_busy`. One gateway process per host; no shared fleet state. |
| HMG-04: provider conformance | **PARTIAL** | Six configured host/provider paths exercised for normal/stream, finish, usage, tool, and non-strict JSON Schema. `interactive-moe` exact plain result did not pass. Additional schema options, request forms, and routes remain unprobed. |
| HMG-05: operational qualification | **PARTIAL / OPEN** | Bounded ramp reached first controlled 503 at concurrency 16 on both hosts and both passed recovery observation. No OOM or service failure boundary was reached. Sustained load/goodput, worker loss/restart, host failure, resource exhaustion and live rollback exercise remain untested. |
| HMG-06: OpenAPI/runtime parity | **PARTIAL** | Local schema/route tests and selected live 401/403/422/503 status behavior agree. Live 503 body was not retained; several schema fields/routes and all endpoint variations lack live evidence. |

## Breakpoint qualification and recovery

Procedure: `docs/operations/gateway-breakpoint-qualification.md`; one host at a time, levels `1, 2, 4, 8, 16`, one bounded synthetic SSE request per concurrency slot, 16 output-token cap, 45-second request deadline. The plan stops at the first non-200 or resource/readiness condition. Both hosts reached the first request-level failure at 16, so level 32 was correctly not run.

| Host / run | Levels 1 / 2 / 4 / 8 | First failure at 16 | Immediate incident/recovery evidence | Recovery observation |
|---|---|---|---|---|
| MS-S1 / `20261207T0111ZMS1` | 1/1, 2/2, 4/4, 8/8 returned 200 | 8 returned 200; 8 returned 503 | `evidence/gateway-breakpoint/20261207T0111ZMS1/ai-ms-s1-max-01-incident.json` | `recovered=true`, 3 stable samples, observed 50.908s after batch completion; service was already ready/idle in incident snapshot; no OOM. |
| 5820 / `20261207T0113Z5820` | 1/1, 2/2, 4/4, 8/8 returned 200 | 8 returned 200; 8 returned 503 | `evidence/gateway-breakpoint/20261207T0113Z5820/ai-5820-01-incident.json` | `recovered=true`, 3 stable samples, observed 41.901s after batch completion; service was already ready/idle in incident snapshot; no OOM. |

Recovery evidence files are mode `0600` under the matching run directories. Recovery measurement here is the time until the required three ready/idle observer samples, not evidence that an unhealthy service restarted: neither service became unready. The source and configuration explain the observed response boundary: the gateway dispatch executor allows 32 total and 8 per client (`orchestrator_gateway/asgi.py:72-75`); `BoundedExecutor.submit_for` raises `ExecutionBusy` at the per-client limit (`orchestrator_gateway/asgi_limits.py:55-60`), mapped to 503 with `Retry-After: 1` (`orchestrator_gateway/asgi.py:86-90`). The new local regression verifies the response against OpenAPI. The live probe did not retain body fields, so the causal mapping is source/config-correlated rather than directly verified from the live 503 body.

The recovered service remained healthy with 2/2 or 3/3 workers, active/queued counts zero, recovery timer active, and cgroup OOM counters zero. This qualifies controlled short-batch admission through eight concurrent requests per qualification client on these paths; it is not a sustained capacity or latency SLO.

## Local, full-suite, Ansible, schema, and live checks

| Command/check | Result |
|---|---|
| `sh scripts/check-gateway-quality` | PASS: 318 passed (89.55s). |
| `.venv-gateway-test/bin/python -m pytest -q -W error tests/test_gateway_quality.py::test_http_dispatch_overload_response_matches_openapi_503 tests/test_gateway_provider_schema.py` | PASS: 3 passed. |
| `.venv/bin/pytest -q` | PASS after the duplicate-TTFT correction: 1,165 passed, 19 skipped, 136 subtests passed, 0 failures; one existing Starlette/httpx deprecation warning; 913.36s. |
| `git diff --cached --check` | PASS for the staged follow-up report; no source changes were staged. |
| `roles/orchestrator_gateway/files/gateway-artifact.py . roles/orchestrator_gateway/files/gateway-requirements.lock --digest` | PASS: exact digest `f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8`. |
| Ansible syntax check: `reconcile.yml`, `reconcile-controller.yml`, gateway breakpoint probe/recovery, gateway review probe, gateway support probe | PASS for all six playbooks. |
| `playbooks/inference.yml --check --diff --tags orchestrator --limit ai-5820-01,ai-ms-s1-max-01` | Exit 0; 44 ok, 3 changed, 33 skipped per host. Check mode predicted changes in source-copy/venv/dependency tasks; it made no host changes. The deployed manifest verification and clean `pip check` pass, so this is not a zero-change check-mode result. |
| Full `playbooks/reconcile.yml --check --diff --limit both hosts` | BLOCKED by an existing check-mode defect in `roles/strata_worker/tasks/main.yml:27-37`: check mode skips the hash command but the next assert indexes the empty stdout. This is an Ansible check-mode failure, not a live reconciliation failure; both controller-owned live runs and the later scheduled run passed. |
| Live review probes | PASS for current-release route/feature outcomes in `evidence/gateway-google-review/20261207T0109Z*`, `0120Z*`, and `0133Z*`, except the single noted `interactive-moe` exact plain-output assertion. |
| Live support probes | Auth, n>1, strict modes, tool, and structured evidence are under `evidence/gateway-support-probe/20261207T0110Z*` through `20261207T0119*`; all declared probes passed. |
| Live trace retrieval and targeted log search | Tempo returned current 5820 and MS-S1 traces; targeted prompt/tool/credential marker counts were zero on each host. |

### `os_tuning_kernel_memory` disposition

The earlier full-suite failure was a stale test expectation, not an unrelated issue. The implementation intentionally emits the optional `os_tuning_kernel_memory` warning check when `when_os_tuning_manages_kernel_memory` applies (`roles/os_tuning/tasks/emit_checks.yml:53`); the aggregator includes it (`roles/validation/files/aggregate_validation.py:40`), and the data-contract test asserts both its applicability and warning severity (`tests/test_data_contracts.py:302-303`). The corrected expectation is covered by the passing final full-suite run. No product defect was found in that check.

## Recovery evidence and untested properties

- Rollback targets: the prior `af703…` release directories and their `ARTIFACT.json` / `RELEASE_ID` files remain present on both hosts. The activation recovery timer is active on both. The deployed release manifests verify successfully.
- The 5820 and MS-S1 controller reconciliations completed with exit 0 and passed the gateway readiness task; the later scheduled MS-S1 run also passed readiness. No activation rollback was triggered and no production rollback was exercised.
- Safe live checks completed: service/readiness and worker health, ordinary and streamed generation, auth, route IDs, trace receipt and targeted redaction check, low-rate feature probes, cgroup/host memory observations, and the bounded breakpoint ramp with immediate evidence and recovery observation.
- Deterministic local fake-provider coverage includes queue-full, breaker-open, provider timeout, ambiguous dispatch, mid-stream drop, cancellation state machine, malformed output, unavailable worker, and retry suppression. This covers gateway logic only.
- Not tested on serving hosts: actual worker loss/restart, OOM/resource exhaustion, sustained load/goodput or latency SLO, host failure, and production rollback. The support envelope therefore excludes high availability, fault recovery guarantees, and sustained capacity/performance claims. HMG-05 stays open pending independent review of that exclusion or a safe isolated qualification environment.

## Supported envelope and verdict

**PARTIALLY SUPPORTED.** The current two-host release is stable, exact, and consistently reconciled. Evidence supports one-choice short text/stream requests with usage/finish metadata, non-strict function tools, and non-strict JSON Schema on the listed provider paths, subject to the `interactive-moe` plain-output limitation. Fresh auth and pre-dispatch rejection behavior are established on both hosts. Bounded synthetic concurrency passed through eight per client; concurrency sixteen produced controlled overload responses with the gateway still ready.

This does not qualify the complete OpenAPI feature surface or intended high-capacity/fault-tolerant operation. Do not claim broad provider parity, multi-choice generation, strict schema enforcement, vision, parallel tool calls, live semantic-cache behavior, fleet-wide least-busy balancing, sustained goodput, worker-loss recovery, host-failure tolerance, or production rollback support from this evidence.

## Exact remaining actions and dependencies

1. Resolve the `engineering/interactive-moe` plain-text semantic mismatch with a reviewed, bounded probe design that can distinguish provider output from gateway transformation without retaining sensitive response content; do not repeat the same probe without that specific question.
2. Close HMG-04/HMG-06 by either live-probing every feature/route retained in the support envelope (including `json_object`, parallel tools, reasoning controls, token/sampling fields, image rejection, auto/default routes, and usage-option variants) or narrowing the OpenAPI claims with regression tests and an independent review. The currently observed workers report `vision=false`.
3. Obtain an independent review of the proposed envelope excluding sustained capacity, HA, worker-loss, host-failure, exhaustion, and production rollback guarantees, or provide a safe isolated lane with enforced network isolation, resource limits, lifecycle, and cleanup to qualify those properties. Do not run beyond the first-failure boundary unless a new plan specifically authorizes it.
4. Fix the `strata_worker` check-mode hash/assert defect before claiming the full reconciliation check-mode gate passes; current live Ansible reconciliation remains successful.
5. Keep the reconciliation snapshot pinned to the reviewed desired commit and verify both host release IDs/hashes after every scheduled run. The active timers remain the release authority.
