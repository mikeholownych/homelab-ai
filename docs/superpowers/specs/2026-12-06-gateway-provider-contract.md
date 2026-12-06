# Gateway provider contract and remediation specification

**Status:** implementation specification for HMG-01 through HMG-06
**Historical review baseline:** `/home/mike/Projects/aihost`, branch `main`, commit `54bcce4ddbe6ccdacc56fd11b9b17dd714c118fe`, checked 2026-12-06.
**Current revalidation:** `/home/mike/Projects/aihost`, branch `main`, HEAD `c6269c195b40da021a1a945f658420a6bbd96df7`, checked 2026-12-06. Current status and live evidence are in `docs/reviews/2026-12-06-google-gateway-claims-ledger.md` and `docs/reviews/2026-12-06-google-gateway-completion.md`. The earlier review reports and pre-existing tracked/untracked changes were preserved. HMG-01 is fail-closed by rejecting `n>1`; HMG-02 has Bearer challenges; HMG-03 ranks `least_busy` by active-slot utilization; HMG-04 is partially addressed but still needs exhaustive provider capability evidence; HMG-05 remains open; HMG-06 has a versioned OpenAPI schema, though runtime compatibility remains bounded to its documented subset.

## 1. Baseline dispositions

| Finding | Current disposition | Current evidence |
|---|---|---|
| HMG-01 | Resolved by explicit rejection | `orchestrator_gateway/chat_contract.py` rejects `n != 1`; both ASGI and sync contract tests assert 422 and zero provider calls. Multiple choices remain unsupported. |
| HMG-02 | Resolved | Both gateway unauthorized helpers include `WWW-Authenticate: Bearer realm="aihost-gateway"`; `tests/test_gateway_auth_hardening.py` checks 401 across API paths and 403 without challenge for valid under-scoped credentials. |
| HMG-03 | Resolved | `orchestrator_runtime/routing.py` ranks configured pools by active admitted requests divided by active slot capacity; unknown measurements sort after known measurements, preserving configured order. It is not queue-depth aware. |
| HMG-04 | Partially resolved | Request contract rejects unknown semantic fields and unsupported content parts before dispatch; feature eligibility tests cover tools/JSON/vision. This revalidation additionally found public private-reasoning exposure and output-completion validation gaps, addressed locally. Exhaustive feature/provider evidence and live conformance remain open. |
| HMG-05 | Open | No separate non-production environment exists. The bounded live normal/stream probe is not a substitute for loss/recovery, saturation, resource, cancellation, performance, degraded-startup, rollback or single-host qualification. |
| HMG-06 | Resolved as a versioned artifact; runtime parity remains partial | `schemas/gateway-provider.openapi.json` is OpenAPI 3.1.0 version `2026-12-06.v1`; schema/route consistency is tested. It defines the gateway subset only and does not establish full vendor API compatibility. |

At current task start, pre-existing tracked modifications included this spec, `orchestrator_gateway/chat_contract.py`, `schemas/gateway-provider.openapi.json`, and `tests/test_gateway_provider_contract.py`; the two original reports were pre-existing untracked files. They were preserved. Changes made for this task are described in the completion report.

## 2. Public contract

### 2.1 Contract identity and standards

The machine-readable contract is OpenAPI 3.1.0 in `schemas/gateway-provider.openapi.json`. It defines **this gateway's subset** only. It does not assert implementation of all fields or endpoints in the OpenAI API.

The chat request/response compatibility target is the OpenAI Chat Completions API reference, accessed 2026-12-06: <https://developers.openai.com/api/reference/resources/chat>. That reference is a vendor contract and de facto compatibility convention; it is not an IETF or ISO standard and does not publish a fixed version identifier. This specification pins its source URL and access date. Compatibility assertions below are limited to the listed endpoint and fields.

Applicable transport requirements are separate: HTTP semantics follow RFC 9110 (June 2022), including `WWW-Authenticate` on 401 and `Allow` on 405; streaming uses WHATWG HTML Living Standard Server-sent events (page updated 2026-12-05) framing with `text/event-stream`. The JSON chunk shape and `data: [DONE]` sentinel are Chat Completions conventions, not requirements of the WHATWG SSE standard.

### 2.2 Endpoints

The public workload and operator endpoint inventory remains exactly the routes implemented in `orchestrator_gateway/asgi.py:839-859`; OpenAPI documents the client-facing stable subset rather than private admin/CAIS mutation endpoints. Gateway route inventory:

| Method/path | Contract |
|---|---|
| `POST /v1/chat/completions` | Supported request subset below; JSON response or SSE response when `stream=true`. |
| `GET /v1/models` | Gateway model/alias list; metadata is project-specific. |
| `POST /v1/tokenize` | Project-specific tokenization contract. |
| `GET /v1/routes` | Authenticated route/pool inspection; diagnostics only, no prompt data. |
| `POST /v1/outcomes`, `GET /v1/outcomes/summary` | Project-specific feedback/summary API. |
| `GET /health`, `GET /metrics` | Operator/monitoring endpoints subject to listener and scope policy. Metrics are Prometheus text exposition. |
| `GET /v1/cais`, `POST /v1/admin/cais/reload`, `POST /v1/admin/cais/rebaseline`, `POST /v1/admin/cais/qualifications/{qualification_id}/{action}` | CAIS inspection and administrative APIs; admin scope required for mutations. |
| `POST /v1/admin/reload`, `GET /v1/admin/status`, `POST /v1/admin/workers/{worker_id}/recover`, `/admin/workers` routes | Administrative operations; admin scope required. |

No embeddings, audio generation/transcription, image generation, Responses API, or FIM route is promised. Engine support for an endpoint does not make that endpoint part of the gateway contract.

### 2.3 Chat Completions subset

- `model`: optional string; omission/blank uses the configured auto route. A supplied identifier is a gateway public alias/model identifier, not a backend model name.
- `messages`: required non-empty array. Roles are `system`, `developer`, `user`, `assistant`, and `tool`. Text and image content are supported; image requests require the `vision` capability. Tool-call history fields are accepted only in their documented shapes.
- `stream`: optional boolean, default `false`.
- `cache`: optional AIHost gateway extension boolean. `false` bypasses the deterministic response cache; `true` requests caching when the request is eligible; omission uses normal gateway policy. It is consumed at ingress and never forwarded to providers. `Cache-Control` and `X-AIHost-Cache` remain supported transport controls.
- `n`: optional positive integer, default `1`; **only `1` is supported in this contract version**. `n>1` returns HTTP 422 `unsupported_feature` before routing or provider invocation. The gateway does not claim all providers support multiple choices. Future expansion requires end-to-end support evidence and a contract version update.
- `max_tokens` / `max_completion_tokens`: optional positive integer; bounded by model context and gateway sizing. Both at once are rejected as ambiguous.
- `temperature`, `top_p`, `presence_penalty`, `frequency_penalty`, `stop`, and `seed`: accepted only as typed in schema and passed through. Range validation follows the contract schema. Provider-specific inability is a provider error; these fields do not imply a routing capability unless a capability rule is added.
- `tools`, `tool_choice`, tool-call history, and `parallel_tool_calls`: supported function-tool subset. Tool definitions or assistant tool-call history require `tools`; `parallel_tool_calls=true` also requires `parallel_tool_calls`. `function.strict=true` is rejected with 422 before dispatch until a provider-specific strict-tool-schema capability has current evidence. Tool outputs and finish reasons are returned in the one supported choice; non-strict generated arguments remain provider output and may require client-side validation.
- `response_format`: supports `text`, `json_object`, and non-strict `json_schema`; JSON formats require `structured_output` evidence. `json_schema.strict=true` is rejected with 422 before dispatch until a provider-specific strict-output capability has current evidence.
- `reasoning_effort`: accepted values are `none`, `low`, `medium`, `high`; translated to the gateway reasoning policy and capability requirement. Vendor-specific reasoning controls not listed here are rejected.
- `stream_options`: supported only for streaming and `include_usage: true`; terminal usage is included when provider reports usage. Other stream options are rejected.
- Unknown top-level or message semantic fields are rejected as `unsupported_feature` (422); malformed known fields are `invalid_request` (400). Harmless extension metadata is not currently part of the contract and is rejected rather than forwarded by default.

Non-stream responses contain exactly one choice with `index: 0`, a stable gateway request ID/model identity, one assistant message, a finish reason, and usage when reported by the provider. The gateway does not invent provider usage when absent. Streaming emits UTF-8 SSE records separated by blank lines, ordered JSON chunks with choice index 0, a final finish-reason chunk, optional usage terminal chunk, then `data: [DONE]`. A provider failure after headers is an SSE `event: error`; the gateway does not retry after output starts. Disconnect cancellation closes the upstream operation where supported. Disconnects before headers return no stream.

### 2.5 Wire examples

One-choice JSON success:

```json
{"id":"chatcmpl-example","object":"chat.completion","created":1796515200,"model":"engineering/lead","choices":[{"index":0,"message":{"role":"assistant","content":"Hello."},"finish_reason":"stop"}],"usage":{"prompt_tokens":4,"completion_tokens":2,"total_tokens":6}}
```

Unsupported multiple-choice request (returned before routing/provider dispatch):

```http
HTTP/1.1 422 Unprocessable Content
Content-Type: application/json

{"error":{"message":"this gateway contract supports n=1 only","type":"unsupported_feature","code":"unsupported_feature"}}
```

Unsupported audio semantic input is rejected with 422 `unsupported_feature`; unknown semantic fields follow the same status/code. Malformed known fields return 400 `invalid_request`.

Successful streaming framing:

```text
Content-Type: text/event-stream

data: {"id":"chatcmpl-example","object":"chat.completion.chunk","created":1796515200,"model":"engineering/lead","choices":[{"index":0,"delta":{"content":"Hello."},"finish_reason":null}]}

data: {"id":"chatcmpl-example","object":"chat.completion.chunk","created":1796515200,"model":"engineering/lead","choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":4,"completion_tokens":2,"total_tokens":6}}

data: [DONE]

```

If the client disconnects, the gateway signals cancellation and closes the upstream request where supported; there is no success response after disconnect. A post-header provider error is delivered as `event: error` and is not retried.

### 2.4 Stable errors and authorization

| Condition | HTTP status | Code | Meaning |
|---|---:|---|---|
| Malformed JSON, invalid field or shape | 400 | `invalid_request` | Request cannot be interpreted under the schema. |
| Unsupported semantic field/feature, including `n>1` | 422 | `unsupported_feature` | Rejected before provider dispatch. |
| No eligible provider for a supported capability | 422 | `capability_unsupported` | Required capability is not proven by any candidate. |
| Missing/malformed/invalid/expired credentials | 401 | `authentication_required` | Includes `WWW-Authenticate: Bearer`; challenge contains no token-validation details. |
| Valid identity with insufficient scope/pool permission | 403 | `forbidden` | Does not include an authentication challenge. |
| Gateway or all eligible providers unavailable | 503 | `unavailable` | Include `Retry-After` only when a meaningful bounded retry interval exists. |
| Admission/concurrency quota exceeded | 429 or 503 per existing boundary | `overloaded` | `Retry-After` required when provided by admission policy. |
| Deadline elapsed | 504 | `deadline_exceeded` | No replay after ambiguous execution. |

Error JSON remains `{"error":{"message":"...","type":"...","code":"..."}}`, with optional bounded `details`/`missing_capabilities`. Messages, headers, and logs must not contain credential material or raw prompt text by default. RFC 9110 status-specific headers apply independently.

## 3. Capability classification and enforcement

Worker capability evidence is keyed to the existing artifact/runtime/model identity and must be current, internally consistent, and evidence-bearing. Missing, stale, invalid, or contradictory evidence means the worker is ineligible for the affected feature. Existing capacity registry rules remain authoritative (`docs/design/01-gateway-capacity-limits-capabilities.md` and `orchestrator_runtime/capabilities.py`).

| Input | Classification/action | Eligibility or backend behavior |
|---|---|---|
| `model` | Validate and normalize | Model alias/pool policy; backend model ID remains adapter-private. |
| `messages` text | Validate/pass | Base chat capability; context fit is checked. |
| Image content (`image_url`, `input_image`) | Validate/normalize/pass | Requires current `vision` capability. Other part types rejected before dispatch. |
| `tools`, `tool_choice`, assistant tool-call history | Validate/pass | Requires `tools`; `parallel_tool_calls=true` also requires `parallel_tool_calls`. `function.strict=true` is rejected pre-dispatch (422) because strict-schema evidence is not declared. |
| `response_format` | Validate/pass | JSON object/schema modes require `structured_output`; text does not. `json_schema.strict=true` is rejected pre-dispatch (422) because strict-output evidence is not declared. |
| `reasoning_effort` and supported gateway reasoning headers | Normalize/policy | Explicit non-`none` requests require a route policy that permits reasoning and current `reasoning` evidence; otherwise rejected before dispatch. |
| `n` | Validate | Only one is supported; `n>1` rejected pre-dispatch. |
| Sampling, stop, seed, token limits | Validate/pass | No unproven fallback or dropping; adapter/provider behavior is part of its contract test. |
| `stream`, supported `stream_options` | Validate/translate | Requires streaming adapter support; usage option is honored when provider supplies usage. |
| `cache` | Validate and consume at gateway | Boolean response-cache policy extension; never forwarded to inference providers. |
| Unknown top-level keys, unsupported content parts, unsupported modalities/audio/logprobs/logit bias | Reject | No pass-through; stable 422 before routing/provider dispatch. |
| Request ID, session/affinity and tracing headers | Gateway metadata | Used only for correlation/routing; never model prompt text or credentials. |

The classifier must not catch malformed semantic content and convert it to an empty requirement set. Validation is shared by the ASGI and sync gateway engines so the configured engine cannot weaken the public contract.

## 4. Routing semantics

1. Validate/authenticate request and derive the complete feature requirement set before route selection.
2. Resolve explicit model alias first; otherwise evaluate configured rules in declared first-match order. Aliases are explicit client choices and bypass general policy where current code already defines that behavior.
3. Apply client scope/pool authorization. Build candidate pools from the configured primary plus fallback order.
4. Remove workers that fail status, evidence freshness, artifact identity, capability, context fit, health, drain, or client authorization. Eligibility is fail-closed.
5. `least_busy` ranks candidate pools by **in-process active admitted requests divided by observed active slot limit** (utilization ratio). This is not queue-depth aware and must never be described as queue-aware. Admission's locked inflight/limit snapshot is the load source; counts are current at snapshot time. No cross-process/distributed load claim is made.
6. Known loads sort ascending by utilization, then pool name for deterministic ties. Unknown load sorts after known loads and preserves configured relative order among unknown pools. Unknown is not zero. If every candidate is unknown, preserve configured order and emit `load_unavailable` in the decision reason.
7. Capability/health/context eligibility remains a hard gate after route ordering. Admission is rechecked atomically at acquire; saturation may advance to the next configured eligible fallback only when `fallback_on_saturation` is true. Fallback never relaxes a capability.
8. Affinity orders workers only within a selected pool; it cannot override policy-selected pool, capability, health, capacity, or authorization. Worker-level deterministic tie-breaking remains worker ID when no session affinity exists.
9. No eligible worker returns stable `capability_unsupported`, `unavailable`, or `context_length_exceeded` as appropriate; no request is dispatched to a noneligible provider.

The successful runtime route record exposes `rule_id`, `strategy`, `pool`, `worker_id`, `fallback_used`, `reason_code`, and a human-readable `reason`; `least_busy` includes its active/slot signal or `load_unavailable`. The compact `X-AIHost-Route` header does not carry the full reason. Per-worker exclusion counts/reason codes are not currently emitted; this remains a diagnostics gap before claiming fully explainable routing. Any future exclusion detail must be bounded and contain no prompt or secret data.

Every configured strategy value must be implemented or rejected during config load. Known strategy names are `first_match`, `least_latency`, `least_busy`, `cost_optimized`, and `quality_first`.

## 5. Operational qualification

Qualification is for an existing, clearly identified non-production environment only. It is not run by ordinary unit tests and is not run against production. The current task has no verified non-production host, so all live operational cases are **NOT_RUN / BLOCKED_ENVIRONMENT**.

| Case | Bounded procedure | Pass threshold |
|---|---|---|
| Mixed-client streaming | Use synthetic prompts and test credentials; 2 clients, 2 concurrent streams each, bounded 10-minute run; test normal completion and slow reader/disconnect. | TBD: establish against exact baseline; report stream completion/error rates, p95/p99 TTFT/ITL and cancellation release time. |
| Worker loss/recovery | On disposable non-production worker only, stop one worker via approved harness, observe routing to eligible fallback, restore worker, verify health and recovery. One worker at a time; cleanup always restarts the original test fixture/service. | No request to ineligible worker; recovery latency threshold TBD from baseline. |
| Resource limits | Run a fixed bounded concurrency ramp up to configured limits for at most 10 minutes; capture cgroup/systemd memory/tasks, queue and executor behavior. | No OOM; process remains within configured limits; acceptable headroom threshold TBD after baseline measurement. |
| Latency/goodput | Fixed synthetic workload and concurrency profile; do not use prompt/output content as evidence. | Existing operations doc proposes health p99 <250 ms under overload and disconnect-to-slot-release <2 s; these are proposed and require owner confirmation before qualification. Other p50/p95/p99 TTFT, queue latency, ITL and goodput thresholds TBD. |
| Degraded startup | In isolated VM, start gateway with a required worker unavailable; observe current all-required startup policy and readiness. Restore worker and check readiness. | Documented policy matches observed behavior; exact readiness timeout threshold TBD. |
| Recovery/rollback | Exercise release activation/rollback using temporary release artifacts and fake service commands, as described by current gateway quality ledger; no production activation. | Prior release identity and readiness restored; no credential rollback assumption. |
| Single-host failure domain | Document host-loss effects and recovery/restore dependencies; do not induce loss on a shared host. | No HA claim; recovery objective TBD by service owner. |

Each run record must include exact source/artifact hash, config hash, environment identity, UTC start/end, runner/owner, command/run ID, workload/concurrency, raw result location, summarized metrics, pass/fail/NOT_RUN, limitations, and cleanup confirmation. Never store credentials, bearer headers, or prompts in evidence. HMG-05 remains open until exact-release non-production evidence is complete and reviewed.

## 6. Implementation plan

The detailed sequenced work packages and acceptance criteria are in `docs/superpowers/plans/2026-12-06-google-gateway-remediation-plan.md`. Deployment is allowed only through the documented Ansible path after safe preflight and exact-diff review.

## 7. 2026-12-06 live-gate continuation

The 16:40–17:00 UTC revalidation found both hosts initially running the older `*-gateway-7ebc19e` release while the checked-in desired release ID named the then-current artifact digest. Both hosts were healthy and idle. Gateway-only Ansible rollouts subsequently activated newer artifacts; later evidence and current deployment state are superseded by Section 8 below.

Live auth checks on both supported endpoints verified unauthenticated `401` plus `WWW-Authenticate: Bearer realm="aihost-gateway"`, and a read-only request using the existing qualification identity verified `403` with no challenge. Live ordinary and short-stream smoke coverage is limited to 5820's `engineering/lead` route and MS-S1's `engineering/interactive-rocm` route. Other workers and semantic features remain capability-gated; a health capability record or historical bake-off is not equivalent to a current gateway/provider conformance probe.

No production route currently selects `least_busy`. Its implemented and tested meaning remains one gateway process's active admitted requests divided by observed slot capacity; it is not fleet-wide. The live topology is independent gateway processes, so no cluster-wide load-balancing claim is made.

The gateway request span now carries `aihost.request_id` as a trace attribute. Request IDs remain excluded from metrics labels. Synthetic trace receipt was verified on both hosts at the earlier evidence cut; see Section 8 for current deployed identities.

The host-local qualification-lane review found unified cgroup v2 and large point-in-time memory headroom, while the production gateway itself has a 1 GiB memory cap and 256 task cap. The production unit does not enable a private network namespace or a CPU quota. No isolated lane was deployed because egress isolation, loopback-only fake-provider execution, exact artifact startup, and bounded cleanup were not verified together by the available Ansible lifecycle. Production worker loss, queue saturation, resource exhaustion, cancellation, and recovery remain unqualified.

## 8. 2026-12-06 final continuation and superseding deployment state

This section supersedes any earlier statement here that the `d34ed49e…` artifact is current on both hosts. At 17:38:08 UTC, read-only live checks found 5820 healthy/ready with 3/3 workers and zero active/queued requests, running `t5820-gateway-sha256-d34ed49e4dcac8523ae83b413816e08f68c43eeff824daa934890f5a87856adf` (manifest SHA-256 `240eafb01a885d732df60bf229455cd3c005445b148764e70555801d729313fc`; env `7d412f81d0fd70f4cf0603543cda54ddfe407fda0e483700083a0fca4ccc140e`; unit `0e1c053a38eb825150204a78cbbafee64b33ae52bdd7f766a754dcb4f605f940`). MS-S1 was healthy/ready with 2/2 workers and zero active/queued requests, but automated reconciliation had restored `ms-s1-gateway-7ebc19e` (manifest `8bcc58cbbd0a0c67ce7a2811b777fe0d52581d6bcb4e0dd03f89ec19a465edff`; env `0002a566e0cb8f215f24caa982f255c794b264236e890fb92bf53cab6e9a34da`; unit `812da89cb39802b5ff3b326968e805b6b9df1136c494d765e85994803ad703a0`). Its active service entered at 17:35:53 UTC. Both activation-recovery timers were active. Thus the earlier both-host d34 trace/auth/normal-stream evidence is historical and does not prove the currently deployed MS-S1 release.

A further local streaming-metric correction removed a duplicate TTFT histogram observation. The exact artifact digest is now `af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`; both mike-dev host_vars name it. The controller snapshot in the separate immutable reconcile checkout was observed running its pinned `c6269c195b40da021a1a945f658420a6bbd96df7` playbook against MS-S1 and restored the previous release. Because automatic reconciliation can overwrite mike-dev desired state, no competing deployment was attempted. The correction is local-tested but not deployed. A snapshot refresh/handoff followed by controlled deployment of the exact digest to both hosts is required before live-matched support can be claimed.

The dated report `docs/reviews/2026-12-06T1738Z-gateway-support-gates-followup.md` records commands, evidence distinctions, the current verdict, and remaining gates. The verdict remains **PARTIALLY SUPPORTED**; provider feature parity and safe operational qualification remain open.
