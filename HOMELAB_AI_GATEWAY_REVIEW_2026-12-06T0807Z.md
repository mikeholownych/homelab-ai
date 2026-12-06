# Homelab-AI Gateway Review

**Review date:** 2026-12-06\
**Checkout:** `/home/mike/Projects/aihost`, branch `main`, commit `54bcce4ddbe6ccdacc56fd11b9b17dd714c118fe`\
**Review mode:** Repository and safe local test review. No source, configuration, Git state, services, or infrastructure were changed. This report is the only file created by this review.

## 1. Executive assessment

**Verdict: PARTIALLY SUPPORTED.** The repository contains a substantial local gateway implementation with a provider adapter, declared and verified worker capability records, eligibility checks, bounded admission, authentication, streaming, route evidence, and targeted tests. The design is materially more advanced than a static reverse proxy: routing combines configured policy with capability, health, capacity, fit, and worker selection controls.

The checkout does not support describing the service as a generally standards-compliant inference provider. Its public chat interface is a subset of the de facto OpenAI Chat Completions API convention, not a formal standard; no published OpenAPI contract or broad compatibility suite was found. One confirmed request/response mismatch silently collapses multiple choices to one. There are also a missing HTTP authentication challenge and an accepted-but-unimplemented `least_busy` routing strategy. Documentation itself says important production qualification evidence remains outstanding.

The assessment is limited to the current source checkout and selected local tests. No running gateway, worker, deployed host, production network, or real provider was queried. Passing tests establish only the behaviors exercised by those tests and fakes; they do not prove interoperability with a live inference backend or production readiness.

## 2. Scope and evidence basis

### Checkout and areas reviewed

- Git identity and status: branch `main`, HEAD `54bcce4ddbe6ccdacc56fd11b9b17dd714c118fe`; worktree has one pre-existing untracked file, `HOMELAB_AI_GATEWAY_REVIEW_2026-12-06.md`. It was not overwritten.
- Repository guidance, README, architecture and gateway design documents, operations and authentication documentation, Python package/runtime code, deployment role defaults, production inventory, systemd service configuration, CI workflow, test names/fixtures, and gateway quality script.
- Key implementation areas: `orchestrator_gateway/asgi.py`, `orchestrator_gateway/__main__.py`, `orchestrator_runtime/runtime.py`, `orchestrator_runtime/routing.py`, `orchestrator_runtime/capabilities.py`, `orchestrator_runtime/capacity.py`, `orchestrator_runtime/asgi_limits.py`.
- Deployment and operational areas: `roles/orchestrator_gateway/defaults/main.yml`, production host variables, systemd unit template, `docs/operations/gateway-quality.md`, `docs/gateway-auth-hardening.md`, and gateway design documents.

### Commands and test evidence

Repository inspection included `git status --short --branch`, `git rev-parse HEAD`, `nl -ba`/`sed` line inspection, `rg` searches for routes, strategies, claims, and tests, and direct source inspection. The targeted test command was:

```text
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. .venv/bin/python -m pytest -p no:cacheprovider -q tests/test_orchestrator_gateway.py tests/test_orchestrator_routing.py tests/test_gateway_platform.py tests/test_smart_gateway_enterprise.py tests/test_smart_gateway_security_tracing.py tests/test_gateway_auth_hardening.py tests/test_streaming_backpressure.py tests/test_gateway_fast_admission.py
```

**Result:** exit code 0; `135 passed, 1 warning in 42.26s`. The warning is a `StarletteDeprecationWarning` at `tests/test_smart_gateway_enterprise.py:16`, advising use of `httpx2`.

The canonical `scripts/check-gateway-quality` was inspected but not run because its dedicated `.venv-gateway-test` environment is absent. That script expects Python 3.12 and the locked `httpx2` setup, and runs a broader gateway suite with warnings treated as errors. No dependencies were installed. General bootstrap/quality commands were not run because repository guidance says bootstrap can install or mutate tools. No live service probes were made.

### External specifications consulted

- **RFC 9110, HTTP Semantics**, June 2022, [RFC Editor](https://www.rfc-editor.org/rfc/rfc9110.html). Checked §15.5.2: a 401 response **MUST** include at least one `WWW-Authenticate` challenge; §15.5.7: a 405 response **MUST** include `Allow`. This review confirmed the 401 mismatch described in finding HMG-02. No 405 defect is asserted here.
- **OpenAI Chat Completions API reference**, current online reference accessed 2026-12-06, [OpenAI API reference](https://developers.openai.com/api/reference/resources/chat). This is a vendor API contract/de facto compatibility convention, not an ISO/IETF formal standard. Checked the Chat Completions endpoint and the documented behavior that `n` may request multiple choices and the response then contains multiple choices; also checked streaming chunk/usage descriptions. The reference is a continuously updated page rather than a version-pinned protocol specification.
- **WHATWG HTML Living Standard**, Server-sent events section, page updated 2026-12-05, [WHATWG HTML](https://html.spec.whatwg.org/multipage/server-sent-events.html). Checked event-stream framing and media type. The OpenAI-style `data: [DONE]` sentinel and JSON event payload convention are API-specific conventions, not requirements imposed by WHATWG SSE.

### Not reviewed or verified

No deployment was inspected on-host, no service health or firewall state was queried, no production request was sent, and no real inference engine was exercised. No complete repository test suite, linter, type checker, Ansible syntax check, install/bootstrap, performance test, release pipeline, or CI run was performed. No client SDK compatibility matrix or formal OpenAPI document was found in reviewed repository areas. External claims are limited to the specifications above.

## 3. System map

### Components and boundaries

| Component | Role in the system | Evidence |
|---|---|---|
| `orchestrator_gateway` ASGI app | HTTP API, auth, request checks, JSON/SSE response handling, management/health routes | `orchestrator_gateway/asgi.py:130-170, 298-330, 839-859` |
| Gateway process entry point | Reads configuration, builds worker/provider adapters and runtime, exposes local and remote listeners | `orchestrator_gateway/__main__.py:48-80, 171-243` |
| `orchestrator_runtime` | Model/worker records, capability matching, routing, admission, backend invocation, retry boundaries, evidence and metrics | `orchestrator_runtime/runtime.py:117-179, 1520-1627, 1682-1687, 1967-1981` |
| Routing policy | Configured route matching, alias/pool resolution and strategy scoring | `orchestrator_runtime/routing.py:24-35, 336-398, 439-489` |
| Capability and capacity registry | Declared/verified capabilities and worker capacity/freshness inputs | `orchestrator_runtime/capabilities.py:12-20, 42-64, 86-103`; `orchestrator_runtime/capacity.py:77-105, 150-168` |
| OpenAI provider adapter | Sends chat requests to configured worker endpoints and translates backend responses/events | `orchestrator_runtime/runtime.py:381-430, 455-543` |
| Ansible role, inventory, systemd, firewall and credentials | Deployment, TLS, client CIDR, service confinement, and backend credentials | `roles/orchestrator_gateway/defaults/main.yml:14-16`; `inventory/production/host_vars/ai-5820-01.yml:287-316, 506-560`; systemd unit template `:13-65` |
| `vllm-top` monitoring interface | Separate operator-facing monitoring TUI; not the client inference API | README and deployment documentation; no role in the ASGI request path |

The trust boundary is intended to be a local host plus selected remote clients. Production configuration binds a remote TLS listener at `10.0.8.5:8443`, restricts client CIDRs, and configures client identity/scopes and secrets. Client-certificate enforcement is disabled by default; bearer credentials over TLS are the configured application authentication mechanism. There is also a loopback monitoring listener on `127.0.0.1:8010`. If network policy or host boundaries change, this gateway should be treated as a network-facing application boundary; this source review does not establish that the deployed firewall or host matches inventory.

Deployment hardening includes a dedicated service user, `ProtectSystem=strict`, `PrivateTmp`, `NoNewPrivileges`, `MemoryMax=1G`, and `TasksMax=256` in the systemd template. These are configuration evidence, not runtime verification.

### Representative request flow

1. A client sends `POST /v1/chat/completions` to the ASGI app. Authentication and client scope checks occur before request handling (`asgi.py:130-170`); body limits and request validation are enforced in the ASGI path (`asgi.py:298-330`, with configured limits in `asgi_limits.py:17-34`).
2. Request fields are converted to capability requirements. The classifier covers tools, parallel tool calls, JSON modes, image inputs, and reasoning (`capabilities.py:86-103`). Unsupported or unrecognized input features are not necessarily rejected at this boundary; see HMG-04.
3. The runtime resolves model/pool/alias and configured routing policy, then checks worker eligibility, capability, fit, health, freshness, and admission/capacity. Worker selection can use affinity/rendezvous or round robin (`runtime.py:1520-1627, 169-247`).
4. The selected `OpenAIProviderAdapter` forwards the request to the backend with the backend model identifier (`runtime.py:389-407`). Backend-specific behavior can therefore affect unsupported fields and error details.
5. Non-stream responses are parsed and rebuilt into a reduced chat response; streaming reads backend SSE `data:` lines and emits gateway SSE chunks and a terminal `[DONE]` event (`runtime.py:412-430, 464-543`; `asgi.py:372-378, 427-498`). Both paths currently retain only the first choice, as documented in HMG-01.
6. The runtime records request/route evidence and exposes route/health/metrics-related endpoints. The recorded selection includes route/pool/worker and request hash (`runtime.py:1967-1981`). Prompt content is not the default telemetry representation according to design documentation; runtime behavior was not measured against a live deployment.

Transitions that remain unverified include actual production listener/firewall state, deployed credentials, worker health and model identity, live backend protocol interoperability, and systemd resource behavior under load.

## 4. Protocol and compatibility matrix

“Proven” here means supported by inspected implementation and relevant local tests, not independently certified against a live provider. The API surface is the repository surface; it is not a claim of full OpenAI API coverage.

| Claim/contract | Protocol or convention | Behavior reviewed | Evidence level | Gap / limit | Sources |
|---|---|---|---|---|---|
| Chat generation | OpenAI Chat Completions-like de facto convention | `POST /v1/chat/completions`; request validation, backend forwarding, normalized non-stream response | Partial | Only chat generation is exposed in this family; request fields can pass through without complete gateway-level semantic validation. Multiple `n` choices are collapsed to one. | `asgi.py:298-330, 839-859`; `runtime.py:389-430`; OpenAI API reference |
| Streaming chat | SSE transport plus API-specific JSON chunks and `[DONE]` convention | Gateway emits `text/event-stream`, JSON `data:` records, terminal chunk and `[DONE]`; parser checks upstream completion | Partial | One choice is forwarded; error/event/cancel behavior has local coverage but no independent client interoperability run. `[DONE]` is a convention, not a WHATWG requirement. | `asgi.py:372-378, 427-498`; `runtime.py:455-543`; WHATWG HTML SSE |
| Authentication errors | HTTP semantics, RFC 9110 | Missing/invalid credentials return 401 JSON | Contradicted | Required `WWW-Authenticate` challenge is absent. | `asgi.py:155-161`; RFC 9110 §15.5.2 |
| HTTP error handling | HTTP Semantics RFC 9110 plus project error conventions | Gateway has JSON errors, status handling, rate/concurrency rejection and backend failure mapping | Partial | No complete status/header contract was found; verify all status-specific requirements and consistency across endpoints. | `asgi.py`; `tests/test_gateway_auth_hardening.py`; RFC 9110 |
| Model listing | Project endpoint and OpenAI-like model-list convention | `GET /v1/models` exposes gateway model identifiers | Partial | Model metadata/capability claims are project-specific and not proven to match all invocation semantics. | `asgi.py:839-859`; capability registry |
| Tokenization | Project-specific API | `POST /v1/tokenize` exists | Partial | Custom contract; no formal standard or independent schema contract identified. | `asgi.py:839-859`; operations gateway quality doc |
| Route inspection/outcomes | Project-specific operator and observability APIs | `/v1/routes`, `/v1/outcomes` and management/health routes | Partial | Route reasons are not demonstrated as a stable exhaustive decision/exclusion taxonomy. | `asgi.py:227-253, 839-859`; `runtime.py:1967-1981` |
| OpenAPI/schema | OpenAPI is a formal API description specification if published | No maintained OpenAPI document or generated schema was found in the reviewed repository | Unverified / absent | Clients lack a versioned machine-readable contract in the reviewed checkout. | Repository file/search inspection; routes in `asgi.py` |
| Other OpenAI APIs | Vendor API contract | No evidence of embeddings, audio, image generation, responses API or other unrelated endpoints being claimed by this gateway | Not applicable | Do not infer support from the OpenAI-like chat route or adapter name. Capability registry explicitly states embeddings unavailable. | `capabilities.py:12-20`; `asgi.py:839-859` |

The OpenAI API reference is not a formal standards body specification and changes over time. The project’s de facto compatibility promise should therefore name the exact endpoint and supported field/behavior subset, pin the tested API contract snapshot or compatibility suite, and define unsupported behavior explicitly.

## 5. Routing behavior assessment

### Classification and inputs

The implementation is best classified as **policy-driven routing with capability and health/capacity eligibility, plus limited policy scoring**. It is not established as a general adaptive load balancer. Route configuration includes strategies such as `first_match`, `least_latency`, `cost_optimized`, `quality_first`, and `least_busy` (`routing.py:24-35`). `least_latency`, `cost_optimized`, and `quality_first` have scoring branches (`routing.py:439-489`); `least_busy` is accepted but has no corresponding implementation branch (HMG-03).

The control path can select by explicit model, aliases, configured pools/routes, and policy. It applies worker matching against capability and fit requirements, freshness, health and capacity. Worker records can be affinity-selected or round-robin-selected. Admission is bounded and saturation fallback is opt-in (`runtime.py:1520-1627, 169-247`). This is meaningful smart-routing behavior, but current evidence does not show queue-depth ranking or a working least-busy policy. Health/capacity eligibility and policy scoring should not be described as universal load-aware optimization.

### Capability authority and model identity

The runtime distinguishes declared and verified capabilities. Worker registration includes revision/evidence/validity details, and stale or mismatched identity is intended to fail closed (`runtime.py:117-179`; `capacity.py:77-105, 150-168`). This is a strong control design. Actual model artifact identity and evidence freshness were not checked against running processes. Capability recognition is a finite classifier and does not establish support for every field accepted by upstream API clients.

### Explainability, fallback, and failure behavior

Route evidence records selected route, pool, worker and request hash (`runtime.py:1967-1981`). `/v1/routes` provides inspection (`asgi.py:227-253`). The reviewed evidence does not establish a complete stable reason code for each excluded worker or an exhaustive explanation for every fallback. Alias resolution may directly pick a pool (`routing.py:390-398`), so route precedence needs explicit documentation and deterministic contract tests.

The runtime permits at most one retry for failures classified as pre-generation. The adapter identifies a narrow set of refusal/reset/503 failures as pre-generation; the runtime does not replay after output begins or after ambiguous timeouts (`runtime.py:1682-1687` and adapter paths at `:381-410, 455-462`). This is a sound duplicate-execution boundary. Streaming has tests for backpressure and cancellation, but no live provider tests prove that disconnects propagate through each backend client.

Fallback can select an alternate eligible worker under configured conditions. Documentation and tests should make clear when it preserves required capability and when it refuses service. A fallback must not silently relax tools, structured output, reasoning, or other requested semantics.

## 6. QA assessment

### Existing evidence

The focused local run passed 135 tests covering gateway request handling, routing, platform behavior, enterprise routing/capabilities, security/tracing, auth hardening, streaming backpressure, and fast admission. It had one deprecation warning. Tests provide useful implementation-level evidence for those paths; they do not establish broad provider compatibility or production behavior.

CI configuration includes repository quality and gateway quality jobs plus secret scanning. Configuration proves that jobs are defined in this checkout, not that they passed for this commit. The canonical gateway quality script has a broader 24-module scope and warnings-as-errors, but could not be run because its dedicated environment is missing.

### Coverage gaps

- No live or engine-independent contract run was performed against a real provider; current targeted tests use local application fixtures/fakes for many paths.
- No independently maintained OpenAI Chat Completions compatibility suite or published OpenAPI schema was identified.
- The `n > 1` semantic mismatch was not caught by the selected tests.
- No test evidence was identified for the accepted `least_busy` strategy performing load ranking.
- Production qualification documentation still lists sustained mixed-client streaming, worker loss, resource-limit, latency/TTFT/goodput, degraded-start, and single-host failure-domain evidence as outstanding.
- This review did not run load/stress tests, full test suite, lint/type checks, Ansible syntax checks, secret scans, deployment tests, or upgrade/rollback tests.

Recommended provider-independent suite: fake/local provider contract tests for request preservation, all supported response fields, n-choice semantics, structured output/tools, streaming order/termination/errors/cancellation, worker health transitions, saturation, malformed/slow responses, no-eligible-worker behavior, configuration and registry churn, idempotency/retry suppression, fallback semantic equivalence, and prompt/secret redaction. Add at least one separately managed real-provider smoke test in a non-production environment before asserting backend interoperability.

## 7. Findings

### HMG-01 — Multiple completion choices are silently collapsed

- **Severity:** High
- **Confidence:** High
- **Category:** protocol conformance
- **Status:** confirmed defect
- **Evidence:** `orchestrator_runtime/runtime.py:389-407` forwards the client request; `:412-430` reads only `(body.get("choices") or [{}])[0]` and constructs one choice; `:2233-2252` constructs a single choice; streaming reads only the first choice at `:510-539` and ASGI emits choice index 0 at `orchestrator_gateway/asgi.py:372-378, 436-451`. The request validator at `asgi.py:298-303` does not reject `n > 1`. The OpenAI Chat Completions API reference documents multiple response choices when `n` requests more than one.
- **Observed behavior:** A client can request multiple completions, the gateway forwards that request, but the response transformation retains only the first choice without an explicit rejection.
- **Expected behavior:** For the claimed Chat Completions compatibility subset, preserve the requested choice cardinality and indexes, or reject unsupported `n` before backend execution. The external API reference is a de facto vendor contract, not a formal standard.
- **Impact and failure mode:** Applications that request alternatives, rank choices, or rely on all requested completions receive fewer results while the request appears successful; usage and finish metadata may no longer correspond to the client’s request.
- **Reproduction or verification:** Inspect the cited transformation and send a fake backend response with two choices to the runtime adapter; current code selects the first. This safe source-level verification was performed; no live request was sent.
- **Recommended correction:** Preserve all choices in non-stream and streaming translations, including indices and per-choice finish reasons, or validate and return a clear client error for `n != 1` until multi-choice support is implemented.
- **Acceptance criteria:** Contract tests cover `n=1` and `n=2` for non-stream and stream responses. A two-choice backend fixture yields two ordered client choices with usage/finish semantics preserved, or `n=2` is rejected before dispatch with documented error behavior. No successful response silently truncates choices.
- **Dependencies and trade-offs:** Preserving all choices may require stream aggregation/state changes; explicit rejection is the smaller interim compatibility boundary.

### HMG-02 — 401 responses omit the required authentication challenge

- **Severity:** Medium
- **Confidence:** High
- **Category:** protocol conformance
- **Status:** confirmed defect
- **Evidence:** `orchestrator_gateway/asgi.py:155-161` constructs a 401 JSON response without `WWW-Authenticate`. RFC 9110 §15.5.2 says a server generating 401 **MUST** send at least one applicable `WWW-Authenticate` challenge. Existing auth tests exercise 401 behavior (`tests/test_gateway_auth_hardening.py`) but do not assert the challenge header.
- **Observed behavior:** The client receives an unauthorized status and JSON body without a challenge describing the authentication scheme.
- **Expected behavior:** Include an appropriate challenge, such as the configured Bearer scheme, on every 401 response, consistent with RFC 9110.
- **Impact and failure mode:** Generic HTTP clients and authentication tooling may not know how to respond or refresh credentials; protocol conformance is incomplete.
- **Reproduction or verification:** Source inspection confirms the response lacks the header. A local test should assert the header for missing and invalid credentials; no live service was contacted.
- **Recommended correction:** Add a scheme-appropriate `WWW-Authenticate` response header and ensure all unauthorized paths use the same response helper.
- **Acceptance criteria:** Missing, invalid, expired, and insufficiently scoped credentials are tested; every 401 has a valid challenge, while authorization denials that use 403 retain their intended semantics.
- **Dependencies and trade-offs:** Ensure challenge text does not disclose secret or token-validation details.

### HMG-03 — `least_busy` is accepted as a strategy but does not rank by load

- **Severity:** Medium
- **Confidence:** High
- **Category:** routing
- **Status:** confirmed defect
- **Evidence:** `orchestrator_runtime/routing.py:24-35` lists `least_busy` among accepted strategies, and configuration parsing accepts strategy strings at `:336-338`. The strategy selection implementation at `:439-489` has branches for least latency, cost optimized, and quality first, but no `least_busy` branch. Runtime worker selection is affinity/rendezvous or round robin (`runtime.py:217-247`).
- **Observed behavior:** Configuration can name `least_busy`, but the policy scoring path does not implement least-busy ordering; selection falls through to the default ordering behavior.
- **Expected behavior:** A named strategy must either implement its advertised selection rule using an explicit load signal or be rejected as unsupported. This is a project contract implied by the accepted strategy name, not a formal standard.
- **Impact and failure mode:** Operators can reasonably expect traffic to spread away from busy workers, while the configured route may continue selecting according to another order, increasing queueing or saturation.
- **Reproduction or verification:** Static inspection of accepted values and strategy branches; no live worker load test was performed.
- **Recommended correction:** Implement deterministic least-busy ranking from a defined metric such as active requests or queue depth, with a stable tie-breaker, or remove/reject the option until that metric exists.
- **Acceptance criteria:** Configuration validation rejects unknown/unimplemented strategies; tests with controlled busy counts prove selection order and tie-breaking, and verify behavior when load is unknown or stale.
- **Dependencies and trade-offs:** A true load-ranked strategy requires trustworthy, fresh per-worker load observations and a policy for missing telemetry.

### HMG-04 — Unrecognized request features can reach providers without gateway eligibility checks

- **Severity:** Medium
- **Confidence:** Medium
- **Category:** protocol conformance
- **Status:** material risk
- **Evidence:** `orchestrator_runtime/capabilities.py:86-103` derives a finite requirement set including tools, parallel tool calls, JSON schema/object, recognized image parts, and reasoning. The adapter forwards the request body to the backend (`runtime.py:389-407`). The model capability registry explicitly excludes embeddings/FIM (`capabilities.py:12-20`), while chat request validation/feature classification is at `asgi.py:298-330`.
- **Observed behavior:** Features not recognized by the gateway classifier may not affect backend eligibility and may be passed through to whichever otherwise-eligible provider is selected. Their success or failure can therefore depend on backend-specific behavior.
- **Expected behavior:** Every field within the documented supported subset should be classified and enforced; unsupported or unrecognized semantic requirements should be rejected explicitly rather than treated as eligible by default. This is a recommendation unless the project chooses to claim a broader API subset.
- **Impact and failure mode:** A request requiring an unmodeled capability can route to a worker that cannot serve it, resulting in a provider-specific error or inconsistent behavior across workers.
- **Reproduction or verification:** Compare the capability classifier with the forwarded request path. No claim is made that a specific unrecognized modality succeeds or is silently ignored on a particular backend.
- **Recommended correction:** Publish an explicit field/feature support matrix; classify every claimed feature and fail closed for unsupported semantic fields before dispatch.
- **Acceptance criteria:** A table-driven suite covers every documented request field and content-part type. Each is either represented in eligibility and verified against providers or rejected with a stable client error before backend invocation.
- **Dependencies and trade-offs:** Expanding support requires worker capability evidence and cross-provider behavior tests; a narrow explicit subset is simpler and safer.

### HMG-05 — Production readiness evidence remains incomplete

- **Severity:** Medium
- **Confidence:** High
- **Category:** operations
- **Status:** evidence gap
- **Evidence:** `docs/operations/gateway-quality.md:60-79` says not to label the release frontier-qualified yet and lists pending non-production systemd confinement/failure recovery, sustained mixed-client streaming and worker-loss evidence, `MemoryMax` evidence, p99/TTFT/queue/cancellation latency and goodput, degraded-start decision, workload evaluation on the exact gateway, and single-host failure-domain qualification. This review did not query the deployed service.
- **Observed behavior:** The project’s own operations document identifies release qualification items without completed evidence in the reviewed source materials.
- **Expected behavior:** A production-readiness claim should have recorded, reproducible acceptance evidence for the listed service-boundary and workload conditions. This is an operational gate recommendation, not a protocol standard.
- **Impact and failure mode:** Operators may deploy without knowing failure recovery, saturation behavior, memory containment, latency under mixed traffic, or the effect of losing the single host.
- **Reproduction or verification:** Read the qualification status and outstanding items at the cited lines. No deployment test was run because live infrastructure access/actions are outside this review.
- **Recommended correction:** Treat the listed qualification work as a release gate and attach exact run records to the release evidence; document the accepted single-host failure mode and recovery procedure.
- **Acceptance criteria:** Non-production qualification records cover worker loss/recovery, concurrent mixed-client streaming, memory and task limits, p99/TTFT/queue/cancel latency and goodput, startup/readiness with dependencies unavailable, and restore/rollback. Each result is tied to exact artifact/configuration hashes and an owner-reviewed pass threshold.
- **Dependencies and trade-offs:** Requires a representative non-production host and worker fleet; source tests alone cannot satisfy this finding.

### HMG-06 — Provider support boundary lacks a machine-readable, versioned contract

- **Severity:** Low
- **Confidence:** Medium
- **Category:** documentation
- **Status:** evidence gap
- **Evidence:** The exposed routes are enumerated in `orchestrator_gateway/asgi.py:839-859`; documentation describes chat, tokenization, model, route, outcome, and management surfaces in `docs/operations/gateway-quality.md:10-11`. Repository inspection did not identify a maintained OpenAPI contract or a version-pinned compatibility suite. The OpenAI Chat Completions reference is a changing vendor convention rather than a formal standard.
- **Observed behavior:** The checkout documents a set of APIs but does not provide a machine-readable contract that fixes supported fields, error/status behavior, streaming semantics, and exclusions for client implementers.
- **Expected behavior:** As a recommendation for a first-class provider interface, publish a versioned contract and state the exact compatibility boundary. No project claim or formal standard currently requires OpenAPI specifically.
- **Impact and failure mode:** Client authors and operators must infer behavior from implementation and can diverge on optional fields, errors, and streaming details.
- **Reproduction or verification:** Search of repository docs/schemas and route declaration review; no schema file was found in the reviewed checkout.
- **Recommended correction:** Publish OpenAPI (or an equivalent maintained schema) plus a protocol support table and examples for success, errors, streaming, cancellation, and unsupported requests.
- **Acceptance criteria:** The checked-in schema matches route methods, request/response fields and status codes; CI validates the schema against implementation tests and verifies examples.
- **Dependencies and trade-offs:** Schema generation should not imply support for fields the implementation does not preserve.

## 8. Prioritized remediation plan

### Release blockers for a first-class compatibility claim

1. **Close HMG-01: choice semantics.** Preserve all requested choices or reject unsupported `n` up front. Add request/response contract tests for non-stream and streaming paths. Evidence: deterministic fake-provider tests plus a compatibility run against the documented API snapshot.
2. **Close HMG-02: HTTP authentication semantics.** Add `WWW-Authenticate` on every 401 and test it for all credential failure paths. Evidence: targeted HTTP response tests.
3. **Close HMG-03: strategy correctness.** Implement `least_busy` with a defined observed metric or reject it during configuration validation. Evidence: controlled load and tie-break tests, including stale/unknown load.
4. **Close HMG-04: explicit feature boundary.** Define supported fields and content parts, classify each for routing, reject unsupported semantics early, and ensure provider error mapping is stable. Evidence: table-driven input contract tests and fake providers with different capability sets.
5. **Address HMG-06: published API contract.** Add versioned schema and compatibility documentation that explicitly labels OpenAI Chat Completions as a de facto compatibility target, not a formal standard. Evidence: schema validation in CI and generated request/response fixtures.

### Production readiness gate

6. **Close HMG-05: operational qualification.** Run the documented non-production qualification against the exact release artifact/configuration. Include worker outage and restart, mixed streaming, memory/resource limits, latency/goodput, degraded startup and recovery. Evidence: immutable test records tied to the artifact, configuration, environment, and pass thresholds.

### Follow-on improvements

- Expand reason codes to include stable eligibility and exclusion causes; test decision reproducibility across route/capability changes.
- Add a separately managed provider conformance target and at least one real local backend smoke test; retain engine-independent fakes for deterministic failure coverage.
- Measure whether route evidence, metrics and logs meet the stated privacy goal under errors and streaming; test redaction of prompts, credentials and backend payloads.
- Document upgrade, rollback, config reload, model-registry update, and single-host recovery procedures alongside exact compatibility/version policy.

## 9. Release/readiness gates

Do not claim the associated property until the following evidence exists:

| Claim | Required evidence |
|---|---|
| Protocol compatibility | Versioned support matrix; schema/contract checks; tests for request validation, multiple choices, errors, usage, tools/structured output, stream framing/termination, cancellation, and unsupported fields; independently run client compatibility suite. |
| Smart routing | Deterministic tests proving route precedence, eligibility, strategy behavior, worker health/capacity transitions, tie-breaking, no-eligible-worker error, and semantic fallback. Emit stable route and exclusion reasons. |
| Provider neutrality | At least two materially different providers exercised through the same public contract; identical client behavior for shared capabilities; explicit backend-specific exceptions isolated to adapter configuration and documented. |
| Reliability | Non-production fault tests for restart, timeouts, malformed output, saturation, worker churn, disconnects and partial streams; no unsafe replay after output begins; bounded resource measurements. |
| Security boundary | Verified deployed listener/firewall/client policy, credential permissions and rotation, TLS behavior, redaction tests, and evidence that direct backend access follows the declared trust boundary. |
| Production readiness | Outstanding items in `docs/operations/gateway-quality.md:60-79` closed with exact artifact/config evidence, thresholds, recovery/rollback procedure, and acknowledged single-host failure domain. |

## 10. Open questions and assumptions

- Is the public compatibility target intentionally limited to a documented subset of OpenAI Chat Completions, or is broader provider compatibility intended? This affects the support matrix and field rejection policy, but does not change the identified `n` truncation defect for a client that sends it.
- Are production worker health/capacity records and listener/firewall settings currently matching the checked-in inventory? They were not queried; conclusions about deployed state are therefore out of scope.
- Does the organization require multiple completion choices? If not, the API must explicitly reject `n > 1` and document that restriction rather than silently dropping output.
- The review assumes configured production inventory represents intended deployment state, not proof of actual deployed state.

## Source line reference index

All paths below are relative to the reviewed repository root.

- Gateway API/auth/streaming/routes: `orchestrator_gateway/asgi.py:130-170, 227-253, 298-330, 372-378, 427-498, 839-859`.
- Process wiring/listeners: `orchestrator_gateway/__main__.py:48-80, 171-243`.
- Capability model: `orchestrator_runtime/capabilities.py:12-20, 42-64, 86-103`.
- Runtime worker eligibility, dispatch, transformations, streaming, retries and evidence: `orchestrator_runtime/runtime.py:117-179, 217-247, 381-430, 455-543, 1520-1627, 1682-1687, 1967-1981, 2233-2252`.
- Strategy configuration and scoring: `orchestrator_runtime/routing.py:24-35, 336-398, 439-489`.
- Capacity: `orchestrator_runtime/capacity.py:77-105, 150-168`.
- Request/executor bounds: `orchestrator_runtime/asgi_limits.py:17-75`.
- Production listener/client policy: `inventory/production/host_vars/ai-5820-01.yml:287-316, 506-560`.
- Deployment defaults: `roles/orchestrator_gateway/defaults/main.yml:14-16`.
- Systemd confinement: gateway service unit template `:13-65`.
- Qualification outstanding work: `docs/operations/gateway-quality.md:60-79`.
- Focused tests: `tests/test_orchestrator_gateway.py`, `tests/test_orchestrator_routing.py`, `tests/test_gateway_platform.py`, `tests/test_smart_gateway_enterprise.py`, `tests/test_smart_gateway_security_tracing.py`, `tests/test_gateway_auth_hardening.py`, `tests/test_streaming_backpressure.py`, `tests/test_gateway_fast_admission.py`.
