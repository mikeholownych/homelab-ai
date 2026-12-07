# Homelab-AI gateway release parity and support gates — follow-up

**Evidence cut:** 2026-12-07 17:36 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected or modified.

## Decision

The gateway release is now consistent with the controller’s committed desired state on both serving hosts. Both hosts run artifact `f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8`; their host-specific environment and unit hashes match the production inventory. The restored MS-S1 production limits survived a controller reconciliation, and the 5820 scheduled reconciliation at 17:03 UTC preserved its intended state. Both hosts were ready and idle after verification.

Live evidence goes beyond idle smokes: MS-S1 sustained eight-way traffic for 30 minutes with 813/813 successful requests; 5820 sustained eight-way traffic until two 503 responses stopped the phase after 17 minutes 54 seconds; and the MS-S1 controlled breakpoint run passed batches of 16 and 32 before the first 429 at 64. That 429 ended load generation. Immediate incident capture, three stable recovery samples, and a known-good plain/stream smoke followed on MS-S1. No OOM or loss of readiness occurred. The 64-request result is a measured API admission/rate-limit boundary; it does not establish a backend breaking point.

The verdict remains partial because provider and schema conformance is not exhaustive for every claimed parameter and route, the `interactive-moe` exact plain-text semantic mismatch remains unresolved, explicit `stream_options.include_usage=false` and provider usage omission remain unverified, and the 5820 sustained run ended before the planned 30-minute plateau. Worker loss, host failure, resource exhaustion and production rollback have not been induced on serving hosts. These gaps prevent an evidence-based claim for the full intended operating surface.

## Repository, preserved work, and release identity

- Repository: `/home/mike/Projects/aihost`; branch `main`.
- Source head at the evidence cut: `764ed232796e9e602a6e7f3a348c49413c676af2`, also `origin/main` at that cut.
- The worktree was clean before the temporary test profile was added. No existing dirty or untracked user work was reset, cleaned, stashed, overwritten or reverted. The test-profile change and restoration were deliberate, separately committed changes. Local evidence files are mode `0600` under private evidence directories.
- The temporary test-profile commit `fc5016f42caf8e7b850563507f9e376cd61997ad` and restoration commit `764ed232796e9e602a6e7f3a348c49413c676af2` were pushed to `origin/main`. The final production inventory contains no temporary MS-S1 limits.
- Gateway artifact digest, recomputed from the final source: `f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8`.
- Content manifest digest: `a99d61859013bc75c61d23a988cd54964af70511bf551e40caeea1e3d639f8c8`.
- Dependency lock digest: `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa`.
- No dependencies were installed or upgraded by hand. The temporary and restored profile commits had no dependency-input diff.

| Host | Full live release ID | Manifest SHA-256 | Release-ID file SHA-256 | Environment SHA-256 | Unit SHA-256 |
|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8` | `a99d61859013bc75c61d23a988cd54964af70511bf551e40caeea1e3d639f8c8` | `732824dd31792358236eb2da2b568b1f6af7fa61a8755b5892720438536e013e` | `c21168a82d31f3a7b6f34084bcba72b4cc68b42537be024ca01fa3b183faa36e` | `5e5ba9908c9150a1b831245d248aa76cc1d7910c09d7c920997b6028da3a8ac0` |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8` | `a99d61859013bc75c61d23a988cd54964af70511bf551e40caeea1e3d639f8c8` | `cde7413bb9623c3f7a0b2da4bb165b838241d17900fbca8d47e20b62459715bb` | `8115e9ac508ec1b3986ec80ad7c0ff7c7d31368bed13a7ebddd7dc5c07215d37` | `d4ca1c5643fbda3b7e5a4c04b32a724b7547e39a7298edf4fdf9a1fd9ede91ca` |

The artifact digest is shared by both hosts; host-prefixed release IDs, environments and service units intentionally differ. The deployed dependency-lock and content-manifest hashes are identical. Host variables name the same full artifact digest.

## Reconciliation ownership, drift cause, and handoff

The authoritative unattended desired state is the immutable snapshot at `/home/mike/.local/share/aihost/reconcile/snapshot`, not a manually changed host or the source checkout by itself. `aihost-reconcile.timer` owns 5820; `aihost-reconcile-ai-ms-s1-max-01.timer` owns MS-S1. Both timers are active, with separate target services and the established shared snapshot/host locks. Both systemd unit descriptions identify snapshot `764ed232796e9e602a6e7f3a348c49413c676af2`.

The earlier `c6269c195b40da021a1a945f658420a6bbd96df7` snapshot recorded the `7ebc19e` MS-S1 release. Its reconciliation restored that release because committed desired state named it. This was expected reconciliation behavior, not a mismatch between a host label and artifact contents. The separate older checkout was only a cached source snapshot; it could not safely be raced by a rollout. The prior support report, `docs/reviews/2026-12-07T0135Z-gateway-support-gates-followup.md`, records that root cause and the later `f414…` release.

The test-profile and restoration sequence followed `docs/operations/reconciliation-reloads.md` and `docs/operations/gateway-breakpoint-qualification.md`:

1. Verified the active snapshot, target services, locks, timers, dependency inputs and existing controller tools before each handoff.
2. Committed and pushed the MS-S1-only test profile as `fc5016f42caf8e7b850563507f9e376cd61997ad`. It changed only gateway admission limits and the qualification client quota on MS-S1: global/per-client limits `64/64`, quota `100/minute`.
3. Advanced the snapshot through `playbooks/reconcile-controller.yml`, skipping only verified unchanged controller tool bootstrap/build tasks. Reconciled MS-S1 alone. The temporary environment hash was `fbc8d78e197e2ba6402dba63acdc554883cdd48f20c037c4beaa3c81ba48f979`; temporary clients registry hash was `8ff0d81431136062dbc1d82ae98d3b459ea4e94e39ee6ca98aa332b67cc420ce`.
4. After MS-S1 recovered from the first 64-request failure, committed and pushed restoration as `764ed232796e9e602a6e7f3a348c49413c676af2`. Re-advanced the snapshot and reconciled MS-S1 through its established controller service. Production settings returned to global/per-client `32/8` and qualification quota `60/minute`.
5. MS-S1 post-restoration observation at 17:02 UTC confirmed ready, two workers, no active/queued requests, the exact `f414…` release, production environment/unit hashes, active recovery timer and zero gateway/kernel OOM events. Plain and streaming smoke at 17:03 UTC returned 200/200 with `stop` finish metadata.
6. The scheduled 5820 controller run began 17:03:43 and completed 17:07:02 UTC under snapshot `764ed232…`: 176 ok, one changed reconciliation stamp, 50 skipped, zero failed/unreachable. Its post-run snapshot at 17:07:18 confirmed ready, three workers, no active/queued work, exact artifact and intended 5820 hashes, active recovery timer, and zero OOM events. This run did not touch MS-S1.
7. The scheduled MS-S1 controller run began 17:33:27 and completed 17:35:27 UTC under snapshot `764ed232…`: 124 ok, one changed reconciliation stamp, 102 skipped, zero failed/unreachable. Post-run checks confirmed production limits `32/8`, qualification quota `60/minute`, unchanged production environment and clients hashes, exact `f414…` artifact/unit, ready two-worker pool, no active/queued work, active recovery timer and zero OOM events. This is fresh evidence that reconciliation did not restore the temporary test profile or an older release.

A final full `reconcile.yml --check --diff --limit ai-5820-01,ai-ms-s1-max-01` returned exit 0 (5820: 138 ok/3 predicted changed/89 skipped; MS-S1: 93 ok/3 predicted changed/134 skipped). Check-mode diff showed expected source/dependency task predictions and a predicted reconciliation-stamp timestamp change. The `changed` marker was a check-mode prediction, not evidence of a host write. After the check, MS-S1's stamp still read `git_sha=764ed232…`, `result=success`, `completed_at=17:01:04Z`. I then ran the established primary controller service on 5820 (17:12:03–17:15:22 UTC) for a fresh pinned reconciliation; it completed 176 ok, one changed stamp, 50 skipped, zero failed/unreachable and recorded `git_sha=764ed232…`. That controller run changed only the reconciliation stamp. The immediate post-run host snapshots retained the exact gateway hashes and healthy idle state. No gateway source, environment, dependency, service-unit, worker or host configuration change resulted from check mode. The remote post-check snapshot files are retained under `evidence/gateway-breakpoint/20261207T1701MS1RESTORE/`.

The current production configuration is re-read from both hosts after the scheduled runs. Both gateways remained healthy and idle, with their expected worker counts. MS-S1's production `gateway.env` hash and clients registry hash are respectively `8115e9ac508ec1b3986ec80ad7c0ff7c7d31368bed13a7ebddd7dc5c07215d37` and `d5e596bccd2949a88a1c498aee3b1e253db260c5811d16f62be3ab07389f1f8b`. The qualification quota is 60 requests/minute. At the evidence cut, both timers were active; 5820's next run was scheduled for 18:04:49 UTC and MS-S1's for 18:31:45 UTC.

| Host | Pre-test baseline (15:09:57 UTC) | Final post-check observation | Exact release/config hashes |
|---|---|---|---|
| 5820 | Ready, idle, 3 workers; `f414…` verified; timer active; OOM counters zero. | 17:27–17:29 UTC after fresh smoke/auth/trace checks: ready, idle, 3 workers; 44,803,868 KiB host memory available; timer active; zero OOM. Scheduled reconcile at 17:03 and controlled primary reconcile at 17:12 both passed. | Artifact `f414…`; environment `c21168a8…`; unit `5e5ba990…`. |
| MS-S1 | Ready, idle, 2 workers; `f414…` verified; timer active; OOM counters zero. | 17:36 UTC after the 17:33 scheduled reconcile: ready, idle, 2 workers; 43,982,844 KiB host memory available; timer active; zero OOM. | Artifact `f414…`; environment `8115e9ac…`; unit `d4ca1c56…`; clients registry `d5e596bc…`. |

## Live load, incident capture, and recovery

All load was synthetic, sequential and cache-bypassed. No generated tool was executed. The first failure in each phase stopped new request generation. The test profile was restored through committed desired state before the next host’s scheduled reconciliation. Evidence contains status/shape/timing/resource metadata only, not prompts, generated text, credentials or tool arguments.

| Host / phase | Observed work | First failure / stop | Incident and recovery evidence |
|---|---|---|---|
| 5820 production ramp (`20261207T0113Z5820`) | Batches 1, 2, 4 and 8 passed. | At 16: 8 HTTP 200 and 8 HTTP 503 `service_unavailable`; phase stopped. | Immediate state was ready/idle, 3/3 workers, OOM counters zero. Three stable samples and known-good smoke passed before MS-S1 work. The service had not gone unready; observed sample interval is not a restart recovery time. |
| 5820 production sustained (`20261207T1108S5820`) | Concurrency 8, 895 requests, 893 HTTP 200, 2 HTTP 503 `blocked`, 1,073.895 seconds (~17m54s), 0.832 goodput rps. | First 503 stopped the phase before the 30-minute target. | Service later observed ready/idle with 3 workers, zero OOM, and a passing smoke. The harness did not persist a more specific failure subtype, and the recovery observation was delayed; no precise recovery duration is claimed. Evidence: `evidence/gateway-breakpoint/20261207T1108S5820/`. |
| MS-S1 production sustained (`20261207T1536MS1`) | Concurrency 8 for 1,816.883 seconds (~30m17s); 813/813 HTTP 200; 406 streamed, 407 non-stream; 0.4475 goodput rps. p50/p95/p99/max latency 17.759/18.896/19.052/19.077 seconds; TTFT 15.520/16.540/16.554/16.563 seconds. | Plateau completed without request failure. | 211 samples; available memory stayed about 43.9 GB; gateway/kernel OOM counters zero; two workers stayed ready; queue drained. Sensor edge peaked at 91°C, Tctl was about 89.6°C, with no thermal stop event. Official AMD specification lists 100°C Tjmax for the Ryzen AI Max+ 395; the observed peak remained below it. [AMD Ryzen AI Max+ 395 specifications](https://www.amd.com/en/support/downloads/drivers.html/processors/ryzen/ryzen-ai-max-series/amd-ryzen-ai-max-plus-395.html). |
| MS-S1 production admission (`20261207T1618ADMMS1`) | One 16-request batch: 9 HTTP 200 and 7 HTTP 503; after the batch, ready/idle, 2 workers, no OOM. | The batch had non-200s and ended; no repeat. The probe does not identify an exact concurrent admission count from these totals. | Three stable ready/idle samples and a known-good plain/stream smoke passed. No per-request response body was persisted, so the 503 subtype is not inferred. |
| MS-S1 temporary-profile ramp (`20261207T1652EXPMS1`) | With global/per-client 64/64 and quota 100/min: 16/16 and 32/32 batches returned HTTP 200. | The 64 batch returned 35 HTTP 200 and 29 HTTP 429, classified by the harness as `limited`. This was the first failure; load stopped. | Immediate incident snapshot: ready, idle queue, 2 workers, exact artifact, timer active, zero cgroup/kernel OOM; host memory available 43,954,928 KiB, GPU use 19%, sensor edge 30°C. Recovery observer passed 3/3 stable samples in 20.306 seconds; known-good plain/stream smoke passed. The service never became unready, so `recovery_seconds=59.953` is the interval to the stable observer capture, not service restart time. Evidence: `evidence/gateway-breakpoint/20261207T1652EXPMS1/`. |

The MS-S1 64-batch records HTTP status and `failure_class=limited`, but not a safe response code/body that distinguishes a gateway client quota from an upstream limiter. It therefore establishes the first observed 429 boundary under the temporary profile, not its precise enforcing component and not backend capacity. No further load was generated after this failure. The temporary values were then restored and controller-reconciled.

## Provider and API conformance matrix

The OpenAPI contract is version `2026-12-06.v1`, `schemas/gateway-provider.openapi.json`. “Local” means contract/schema and deterministic fake-provider coverage; it does not establish a live backend property. Live request bodies and generated outputs are not retained. The current artifact is `f414…` throughout these probes.

| Host / model path | Provider / capability evidence | Text + stream, finish and emitted usage | Inert tool + parallel calls | JSON Schema + `json_object` | Other live feature probes | Limitation |
|---|---|---|---|---|---|---|
| 5820 `engineering/lead` | vLLM `b0-live-vllm-worker1`; live route and worker identity observed. | Plain/stream pass on bounded probes; one choice at index 0, `stop`, usage emitted. | Valid inert tool call and parallel call returned structurally valid tool metadata; generated tool not executed. | Both modes returned the requested bounded shape and `stop`. | `max_completion_tokens`, `top_p`, penalties, `stop`, `seed`, `reasoning_effort=none`, default route, `interactive` and `auto` aliases probed. | Synthetic shapes only; not all parameter combinations or routes repeated. |
| 5820 `engineering/lead-reasoning` | Same vLLM worker; model route and reasoning budget visible in live health. | Plain/stream and metadata pass. | Inert and parallel tool calls pass. | Both structured modes pass. | Token cap, `top_p`, penalties, `reasoning_effort=none` probed. | No general reasoning-length or prompt-family qualification. |
| 5820 `engineering/deep` | Strata `b0-live-strata-deep-worker`; live worker identity observed. | Plain/stream and metadata pass. | Tool call passes. Parallel call passed at 512-token cap after a 128-token attempt ended at `length` before all calls completed. | Both structured modes pass. | Token cap, `top_p`, penalties probed. | Higher cap is required for the tested two-call shape; this is not a quality or long-context claim. |
| 5820 `engineering/interactive-rocm` | Remote MS-S1 HIP llama.cpp worker; route and worker identity observed. | Plain/stream and metadata pass. | Inert and parallel tool calls pass. | Both structured modes pass. | Token cap, `top_p`, penalties, image rejection probed. | Remote-worker result applies to this route only. |
| MS-S1 `engineering/interactive-rocm` | Local HIP llama.cpp worker; route and worker identity observed. | Plain/stream and metadata pass on current artifact; one choice, finish and emitted usage observed. | Inert and parallel tool calls pass. | Both structured modes pass. | Token cap, `top_p`, penalties, `stop`, `seed`, reasoning `none`, default route and image rejection probed. | Bounded synthetic cases only. |
| MS-S1 `engineering/interactive-moe` | Local Vulkan llama.cpp worker; route and worker identity observed. | Stream passes. A prior plain probe returned HTTP 200, one choice, `stop` and usage, but failed the harness’s exact expected-text assertion. New bounded option probes returned valid completion metadata; the semantic mismatch remains unresolved. | Inert and parallel tool calls pass. | Both structured modes pass. | Token cap, `top_p`, penalties, `stop`, `seed`, reasoning `none`, image rejection probed. | Do not claim full plain-text semantic conformance until the mismatch is explained. |

Cross-cutting feature results and limits:

| Feature claimed or implied by contract | Live capability evidence and result | Local test evidence | Limitation |
|---|---|---|---|
| Ordinary text, streaming, finish reason, usage when emitted, and `n=1` | Pass on six configured provider paths, with the `interactive-moe` exact-text exception above. Fresh MS-S1 plain/stream smoke on the restored release passed 200/200. | `test_gateway_provider_adapter_contract.py`, `test_gateway_review_probe.py`, streaming cases in `test_gateway_quality.py`. | No universal semantic-quality or latency claim. |
| `n>1` | Both hosts: HTTP 422 `unsupported_feature`, `execution_status=not_dispatched`, no route. | `test_gateway_provider_contract.py`, `test_gateway_support_probe.py`. | Live requests used safe bounded input and stopped before dispatch. |
| Inert tools, parallel tool calls, non-strict JSON Schema, `json_object` | Positive bounded response-shape evidence on the six listed provider paths. No generated call was executed. Strict tool and strict JSON modes were rejected with 422 pre-dispatch on both hosts. | `test_gateway_support_probe.py`, `test_gateway_provider_schema.py`, `test_gateway_provider_adapter_contract.py`. | Synthetic schemas and prompts only; no tool execution. |
| Image/vision input | All six listed paths returned 422 `capability_unsupported`, `not_dispatched`; live worker health reports `vision=false`. | `test_gateway_support_probe.py::test_image_feature_is_passed_only_for_explicit_pre_dispatch_rejection`, OpenAPI schema validation in `test_gateway_provider_schema.py`. | No image was sent to a worker; rejection depends on live route capability. |
| `max_completion_tokens`, `top_p`, presence/frequency penalties, `stop`, `seed`, reasoning control | Bounded representative-path probes passed on vLLM, Strata, HIP and Vulkan as enumerated above. | `test_gateway_support_probe.py::test_sampling_option_probe_records_only_shape_hash_route_and_usage`, request validation in `test_gateway_provider_contract.py`. | Not every field was tested on every provider/model/route. `reasoning_effort=none` does not establish low/medium/high behavior. |
| Stream `include_usage` | Explicit `stream_options.include_usage=true` returned usage in fresh 5820 `engineering/lead` and MS-S1 `engineering/interactive-rocm` traces (`20261207T1725TRACE5820`, `20261207T1726TRACEMS1`). | `test_gateway_provider_adapter_contract.py::test_stream_adapter_preserves_usage_finish_and_done_termination`. | `include_usage=false` and live behavior on every other provider, including a provider that omits usage, remain unqualified. |
| Deterministic semantic cache | Live health reports `semantic_enabled=false`; tested probes bypassed cache. | `test_gateway_provider_adapter_contract.py::test_gateway_cache_extension_is_not_forwarded_to_provider`, cache cases in `test_gateway_quality.py`. | Local bypass coverage exists; no live cache-hit/replay behavior is claimed. |
| Default/auto/task-class routing | Default route passed on both hosts; 5820 `interactive` and `auto` aliases passed. | `test_gateway_support_probe.py::test_default_route_probe_omits_model_and_records_route_identity`, `test_orchestrator_routing.py`. | `interactive-fast` task-class route and full default/no-model policy matrix remain open. |
| Read-only/admin APIs and all error body parity | Authentication and selected health/model/admin access were tested; 401/403 behavior matched the declared scheme. | `test_gateway_auth_hardening.py`, `test_gateway_provider_schema.py`, 503 regression in `test_gateway_quality.py`. | Not every OpenAPI operation was live-probed. Live 503 response body/header parity was not captured in the safe load records. |

The complete finite evidence files are under `evidence/gateway-support-probe/`, `evidence/gateway-google-review/`, and `evidence/gateway-breakpoint/`; prior cross-route evidence is summarized in the preceding follow-up report named above. These files contain no bearer tokens or generated response text.

## HMG gates and Google hypotheses

| Gate | Status | Basis and remaining limit |
|---|---|---|
| HMG-01 — one-choice contract | **PASS for tested contract** | `n=1` plain/stream shapes pass on both hosts; `n>1` is rejected before dispatch on both current endpoints. The unresolved Vulkan exact-text behavior remains under HMG-04. |
| HMG-02 — authentication | **PASS for tested paths** | Fresh post-restoration probes `20261207T1727AUTH5820` and `20261207T1728AUTHMS1`: 401 with `WWW-Authenticate: Bearer realm="aihost-gateway"` and 403 without challenge on both hosts, using missing and existing restricted test credentials. No credentials were created or rotated. |
| HMG-03 — `least_busy` claim boundary | **PASS for narrow process-local contract** | Selection metric is deterministic process-local active-slot utilization. One gateway process per host sees its own local worker/slot state. Production routes do not select this strategy; no fleet-wide balancing is claimed. |
| HMG-04 — real-provider conformance | **PARTIAL** | Six provider paths have text/stream/finish/usage and bounded tool/structured evidence. Vulkan exact plain-text semantics remain unresolved; several feature/route combinations and explicit stream usage options are untested. |
| HMG-05 — operational qualification | **PARTIAL / OPEN** | MS-S1 completed a 30-minute plateau; 5820 stopped on 503 before 30 minutes. MS-S1 stopped at the first 429 in the 64-request breakpoint phase. Both recovered to healthy, idle states without OOM. Worker loss, host failure, exhaustion, sustained 5820 goodput and production rollback remain untested. |
| HMG-06 — schema/runtime parity | **PARTIAL** | Local schema/route tests pass; live 401/403/422 and selected positive feature behavior agree. The full operation, option, usage-omission and live 503 body/header matrices remain incomplete. |
| High/Critical issue disposition | **OPEN** | This evidence review did not independently inspect a severity-tracked issue register or obtain a separate reviewer’s sign-off. It cannot assert that no High/Critical issue remains in the proposed envelope. |

| # | Google hypothesis | Current disposition |
|---:|---|---|
| 1 | One gateway host and a homogeneous pool serve all routes. | Refuted: two independent gateway processes, three workers on 5820 and two on MS-S1, with vLLM, Strata, HIP and Vulkan paths. |
| 2 | Previously stated model/context identities describe the current fleet. | Refuted for observed routes. Current worker/model/context identities are available in live health and the prior report’s model inventory; they vary by host and engine. |
| 3 | Small output caps explain reasoning truncation. | Partly supported by earlier 32/64-token probes. Current bounded simple requests stop normally on most routes; this does not establish a general reasoning or long-output boundary. |
| 4 | Gateway/provider transformations can corrupt choices, tools, finish, usage or structured output. | Partly refuted on six bounded routes. Tools, JSON schema and `json_object` pass; the Vulkan plain-text exact-output mismatch and other untested combinations remain. |
| 5 | Long SSE silence requires heartbeats. | Unknown. Short streams pass; no idle stream or downstream idle-timeout boundary was measured. |
| 6 | Error responses fail to say whether dispatch happened. | `n>1` has live `not_dispatched` evidence; 503 and 429 bodies were not retained, so upstream ambiguity and mid-stream failure remain local-only. |
| 7 | Semantic caching can replay stale tool/action results. | Live semantic cache is disabled. No live cache behavior is claimed. |
| 8 | Trace correlation/redaction is incomplete. | Fresh unique trace IDs from both hosts returned HTTP 200 from Tempo. Each contained request, cache, admission and inference spans; observed attribute keys were limited to route/worker/request/model/usage/status metadata. Targeted gateway-journal counts for the synthetic prompt marker, run IDs and `Authorization: Bearer ` were zero. This is bounded evidence, not a full sink audit. |
| 9 | Heterogeneous workers are interchangeable or fleet-balanced. | Refuted as a support claim. `least_busy` is process-local and not used by production routes; no cross-engine or fleet-wide balancing claim is made. |

### Authentication log observation

The supplied MS-S1 `Invalid API Key` entries are consistent with periodic unauthenticated `/v1/models` polling. A previously running bare `vllm-top` process (PID 1168282) had active local connections to worker port 8010 and no configured gateway credential; a separately managed instance uses its configured file. This makes the old bare TUI the leading explanation, but no per-request ID ties that PID conclusively to each backend log line. No process was stopped and no credential was changed.

## Error certainty, observability, cache, and operational claims

- Local deterministic fake-provider coverage exercises queue-full, breaker-open, provider timeout, ambiguous dispatch, mid-stream drop, cancellation, malformed output, unavailable worker and retry suppression. These establish gateway logic only.
- A safe live pre-dispatch path exists for `n>1`; live evidence reports `not_dispatched`. Provider 503 and 429 bodies were not retained. Do not claim live certainty about upstream dispatch state from those codes alone.
- Semantic caching is disabled in live health on both hosts. Tracing/log-redaction evidence is bounded to the existing Tempo and targeted journal checks recorded in the preceding report; it is not a complete audit of every configured sink.
- Safe live operational checks completed: readiness, worker count, plain/stream smoke, post-restoration authentication, route evidence, low-rate features, fresh trace correlation and targeted log-marker search, ordinary-load resource observations, recovery timer and rollback/recovery mechanism review.
- Disruptive properties not tested on serving hosts: actual worker loss/restart, resource exhaustion/OOM, sustained 5820 goodput to a 30-minute target, host failure and production rollback exercise. A fake provider or active timer does not prove those properties.
- The immediate prior release, artifact `af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`, remains present in `/var/lib/aihost/releases/t5820-gateway-sha256-af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8` and `/var/lib/aihost/releases/ms-s1-gateway-sha256-af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`. Its content manifest is `b0782fe12ce7a5303ba04fedf72144cbbb8d7f3c6141a60b9dabfd842008f624`; release-ID file hashes are `7fbcef758f3e8c65613e6bc55feca65de02a6ce135b6bf081087f9d74360026f` on 5820 and `e3ed259e83c15d8887223fd0e96c052b0d0614d396a7fa981bd6b6aede6d5b6b` on MS-S1. The installed artifact-verification helper passed on both rollback directories. Controller-driven release reconciliation and the activation recovery timer were observed; no production rollback was triggered. Recovery timer presence is not called a qualified failure-recovery guarantee.
- The stated envelope excludes HA, host-failure tolerance, worker-loss recovery, OOM survival, production rollback guarantees and an SLO beyond the measured host-specific runs. Independent review of this exclusion is still needed before using the envelope as the final project support claim.

## Local, full-suite, Ansible, schema and live checks

| Check | Result |
|---|---|
| `.venv/bin/python roles/orchestrator_gateway/files/gateway-artifact.py . roles/orchestrator_gateway/files/gateway-requirements.lock --digest` | PASS: `f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8`. |
| `sh scripts/check-gateway-quality` | PASS: 319 tests. |
| `.venv/bin/pytest -q` | PASS: 1,191 passed, 19 skipped, 136 subtests passed, zero failures in 903.91 seconds (15m03s); one Starlette/httpx deprecation warning from `tests/test_enterprise_phase4.py:17`. The run was against source `764ed232…` with the production inventory restored and includes the duplicate-TTFT and kernel-memory expectation corrections. |
| Ansible syntax: `reconcile-controller.yml`, `reconcile.yml`, sustained probe, breakpoint probe/recovery, review probe and support probe | PASS for all seven playbooks. |
| `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile.yml --check --diff --limit ai-5820-01,ai-ms-s1-max-01` | PASS exit 0; 5820 `138 ok/3 changed-predicted/89 skipped`, MS-S1 `93 ok/3 changed-predicted/134 skipped`. The `changed` entries are check-mode predictions, not proof of host writes. Post-check hashes/state were read from both hosts. |
| `git diff --cached --check` | PASS for the new follow-up report; no trailing whitespace or patch errors. |
| Current-release live probes | PASS for the outcomes stated in the matrices; exact release and post-reconcile host hashes verified. Fresh 401/403 probes: `20261207T1727AUTH5820`, `20261207T1728AUTHMS1`. Fresh traced plain/stream probes: `20261207T1725TRACE5820`, `20261207T1726TRACEMS1`; both returned 200/200 and usage on the explicit streamed `include_usage=true` request. Tempo returned 200 with eight spans per unique trace. Targeted prompt/run-ID/authorization-header marker counts were zero in each gateway journal. |

The syntax command form was `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/<playbook>.yml --syntax-check` for each of `reconcile-controller`, `reconcile`, `gateway_sustained_probe`, `gateway_breakpoint_probe`, `gateway_breakpoint_recovery`, `gateway_review_probe` and `gateway_support_probe`; all seven returned success. The local OpenAPI method/path and embedded-schema checks ran in `test_gateway_provider_schema.py` as part of the two passing quality suites.

Representative live command forms and evidence IDs:

```sh
.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_sustained_probe.yml \
  --limit ai-ms-s1-max-01 -e sustained_run_id=20261207T1536MS1
.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_breakpoint_probe.yml \
  --limit ai-ms-s1-max-01 -e breakpoint_run_id=20261207T1652EXPMS1 \
  -e breakpoint_level=64 -e qualification_breakpoint_profile=expanded
.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_breakpoint_recovery.yml \
  --limit ai-ms-s1-max-01 -e breakpoint_run_id=20261207T1652EXPMS1 \
  -e breakpoint_level=64 -e breakpoint_stop_reason=request_failure
.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_support_probe.yml \
  --limit ai-ms-s1-max-01 -e support_feature=auth -e 'support_model=' \
  -e support_run_id=20261207T1728AUTHMS1
.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_review_probe.yml \
  --limit ai-ms-s1-max-01 -e review_probe_run_id=20261207T1726TRACEMS1 \
  -e review_probe_traceparent=00-c7a2f169e58f4a3f8c630b2ca0b8f194-82b73b6cb177405a-01
```

The same probe playbooks were invoked with `--limit ai-5820-01` for the 5820 evidence IDs in the preceding tables. The sustained and breakpoint playbooks were run from mike-dev using only the existing qualification identity and recorded the run IDs shown above; no token was printed or stored in evidence.

### `os_tuning_kernel_memory` full-suite disposition

The earlier failing expectation was stale; the implementation is intentional and the test was corrected. `roles/os_tuning/tasks/emit_checks.yml:53` emits the optional warning when `when_os_tuning_manages_kernel_memory` applies; `roles/validation/files/aggregate_validation.py:40` includes it; `tests/test_data_contracts.py:302-303` asserts its applicability and warning severity. The final full-suite run passed this corrected expectation. This issue is not labeled unrelated.

## Supported envelope and exact remaining actions

**PARTIALLY SUPPORTED.** The exact release is stable and controller-reconciled on both hosts. Evidence supports bounded one-choice text/stream requests and the listed tools/structured-output features on the enumerated paths, with the documented Vulkan plain-text semantic exception. Both hosts enforce the documented `n>1` pre-dispatch rejection and tested authentication behavior. MS-S1 completed one 30-minute concurrency-eight run; 5820 did not complete the plateau, and the 64-request breakpoint on MS-S1 was stopped by the first `limited` 429. No OOM or service failure occurred. This evidence does not establish general provider parity, sustained capacity across both hosts, or high availability.

Remaining actions and dependencies:

1. Diagnose the source of the 64-batch `limited` 429 using safe status/error metadata before designing any later breakpoint run. Do not resume the stopped batch or claim a backend breaking point from it.
2. Resolve the `engineering/interactive-moe` plain semantic mismatch with a specific bounded experiment that can distinguish model variation from gateway transformation without retaining output text.
3. Close HMG-04/HMG-06 by either collecting live evidence for every feature/route retained in the support envelope (including `include_usage=false`, usage omission and remaining task-class routes) or narrowing the published schema/support claims with regression coverage and independent review.
4. Obtain independent review of the envelope and severity-tracked issues, including explicit acceptance or remediation of any High/Critical item. Keep HMG-05 open until that review accepts the boundary or the missing properties are qualified under the existing one-host-at-a-time, stop-at-first-failure procedure.
