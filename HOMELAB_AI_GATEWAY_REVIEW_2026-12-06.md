# Homelab-AI gateway review — 2026-12-06

Assessment of the checkout at `/home/mike/Projects/aihost` against the target: a first-class, standards-compliant, provider-neutral local inference gateway that routes on declared capabilities and fails predictably when nothing eligible can serve the request.

This review did not change product source, configuration, Git state, or live services. The only added file is this report.

## 1. Executive assessment

**Verdict: PARTIALLY SUPPORTED**

The checkout contains a real inference gateway (`orchestrator_gateway` + `orchestrator_runtime`) that authenticates clients, admits work per worker, and exposes a chat-completions-shaped HTTP API in front of heterogeneous local workers. Routing is an explicit, inspectable rule table. Capability requirements derived from the request (tools, structured output, vision, reasoning) are checked against observed or verified worker capabilities, and a total miss returns HTTP 422 `capability_unsupported`. Pre-generation failures may be retried once; timeouts and output that has already started are not replayed. Those behaviors are implemented and covered by fake-provider unit tests that passed in this review.

That is not enough to treat the gateway as a standards-compliant, provider-neutral smart-routing provider.

- “OpenAI-compatible” is a vendor API convention, not a formal standard. Against the Chat Completions reference fetched for this review, several client-visible behaviors diverge: an unknown `model` still succeeds, the response `model` is not the requested id, `n` > 1 is silently collapsed, and a mid-stream worker death is HTTP 200 plus a non-default SSE event.
- The advertised smart path (`engineering/auto`, and an omitted model, which is rewritten to that name) is a deterministic heuristic: regex/token complexity bands, static pool quality weights, then EWMA latency. It is not capability-equivalent selection. Fallback and band selection change the checkpoint and the reasoning policy (thinking on for `deep`, off for `lead` and `rocm`) without putting that change in the JSON body.
- The lead worker’s public id is `engineering/b0`, which is not an alias. A client that continues a conversation with the `model` from the previous response leaves the alias and its reasoning policy and hits the catch-all rule.
- Top-level README and architecture docs still describe a retired llama.cpp pair. Inventory for `ai-5820-01` serves vLLM (lead), Strata (deep), and a remote llama.cpp HIP worker (rocm).

Limits of the verdict: no request was sent to a live worker or the production listener. Interoperability with real llama.cpp, Strata, or vLLM is not re-proven here. Tests that passed use in-process fakes. External conformance is judged against the vendor page and RFCs cited below, not against a captured production transcript.

## 2. Scope and evidence basis

### Checkout

| Item | Value |
| --- | --- |
| Path | `/home/mike/Projects/aihost` |
| Branch | `main` (tracks `origin/main`, clean `git status --short`) |
| HEAD | `54bcce4ddbe6ccdacc56fd11b9b17dd714c118fe` |
| HEAD subject | `docs(inference): note the gateway-observed TTFT/completions fix` (2026-12-05) |
| Gateway release pin | `t5820-gateway-e8e41807b4dfe57766f29037c789efea4c342684` (`inventory/production/host_vars/ai-5820-01.yml`) |
| Pin vs gateway tree | `tests/test_gateway_release_identity.py` passed: `orchestrator_gateway`, `orchestrator_runtime`, and `orchestrator_contract` match that commit. HEAD is documentation ahead of the pin. |

### Areas read

- `AGENTS.md`, `README.md`, `docs/architecture.md`, `docs/design/03-smart-routing-r1-r12.md` (through the R11 data-policy section)
- `orchestrator_gateway/__main__.py`, `server.py`, `asgi.py` (routes, chat, streaming)
- `orchestrator_runtime/routing.py`, `smart_router.py`, `capabilities.py`, `capacity.py`, `engines.py`, `reasoning.py`, `runtime.py` (worker eligibility, `complete`, provider adapter, `_dispatch`)
- `inventory/production/host_vars/ai-5820-01.yml` (engine, routes, aliases, workers, capability evidence)
- `roles/orchestrator_gateway/defaults/main.yml`, `templates/gateway.env.j2`, `.github/workflows/quality.yml`, `scripts/check-gateway-quality`, `pytest.ini`
- Test modules named in the command section

Not reviewed in depth: Ansible roles other than the gateway unit/env, phase0–phase14 research trees, kernel/ROCm qualification evidence bodies, Grafana dashboards, Vault playbooks, or any host’s running process. `docs/reviews/` does not exist, so this file is at the repository root.

### Commands run

All of these are local and read-only (pytest writes nothing outside its process; `--cacheprovider` was disabled).

```text
git rev-parse / git status / git log -1
git rev-parse e8e41807b4dfe57766f29037c789efea4c342684
git merge-base --is-ancestor e8e41807… HEAD   # ancestor: yes

PYTHONHASHSEED=0 PY_COLORS=0 PYTHONPATH=. .venv/bin/pytest -q -p no:cacheprovider --tb=line \
  tests/test_smart_gateway_enterprise.py tests/test_orchestrator_gateway.py \
  tests/test_gateway_release_identity.py tests/test_gateway_fast_admission.py
# exit 0 — 46 passed, 1 StarletteDeprecationWarning, 5.31s

PYTHONHASHSEED=0 PY_COLORS=0 PYTHONPATH=. .venv/bin/pytest -q -p no:cacheprovider --tb=line \
  tests/test_gateway_platform.py tests/test_gateway_auth_hardening.py \
  tests/test_orchestrator_runtime.py tests/test_gateway_quality.py
# exit 0 — 80 passed, 1 skipped, 1 StarletteDeprecationWarning, 36.59s
```

The skipped item is `tests/test_gateway_quality.py`: module-level `pytest.importorskip("httpx2")` and `httpx2` is not installed in `.venv`. That file is on the CI gateway list. `.venv-gateway-test` (the lockfile environment `scripts/check-gateway-quality` expects) is not present. `make quality`, `make test`, ansible-lint, and anything that builds container harnesses were not run.

### Specifications consulted

| Source | Kind | What was checked |
| --- | --- | --- |
| OpenAI API reference, Create chat completion, `https://platform.openai.com/docs/api-reference/chat/create`, fetched 2026-12-06 | Vendor API specification, not a formal standard. The page is undated; it is the live reference, and it currently recommends the Responses API for new projects. | `POST /chat/completions`; required `model` and `messages`; `n` producing multiple `choices`; response `model` = “The model used for the chat completion”; `finish_reason` in `stop`, `length`, `tool_calls`, `content_filter`, `function_call`; `tool_calls` optional; stream objects are `chat.completion.chunk` data frames ending in `data: [DONE]`. |
| RFC 9110, HTTP Semantics, June 2022, `https://www.rfc-editor.org/rfc/rfc9110` | Formal standard | Registered status codes. 499 is not an RFC 9110 status. The gateway uses 499 for client cancel before/without a body. |
| W3C Trace Context, `traceparent` | Formal standard (propagation only) | Gateway parses and returns `traceparent` (`orchestrator_runtime` tracing, ASGI/sync handlers). The W3C document was not re-fetched this session; header presence is from code, not from a conformance suite. |
| WHATWG HTML, Server-Sent Events | Living standard | Named events (`event: error`) are not delivered to the default `message` listener. Not re-fetched this session; the framing difference is from the gateway source. |

No claim below treats “OpenAI-compatible” as an ISO/IETF standard.

## 3. System map

### Components

| Piece | Role |
| --- | --- |
| `python -m orchestrator_gateway` | Process entry. `ORCHESTRATOR_SERVER_ENGINE` selects the listener. Inventory sets `asgi` on `ai-5820-01` and `ai-ms-s1-max-01`. Default in code and the env template is `sync` (`ThreadingHTTPServer` in `server.py`). |
| `orchestrator_gateway/asgi.py` | Starlette/uvicorn app. Production engine when inventory is applied. |
| `orchestrator_gateway/server.py` | Synchronous HTTP server. Same runtime, parallel HTTP code. |
| `orchestrator_runtime/runtime.py` | Admission, routing application, provider call, response assembly, evidence, telemetry. |
| `orchestrator_runtime/routing.py` | First-match rule table, aliases, strategy reorder. |
| `orchestrator_runtime/smart_router.py` | Complexity score, EWMA latency, static cost/quality weights, escalation backoff helper. |
| `orchestrator_runtime/capabilities.py` + `capacity.py` + `engines.py` | Capability model and read-only engine observation (`/props` for llama.cpp and Strata, `/v1/models` for vLLM). |
| `OpenAIProviderAdapter` | The only production backend protocol: HTTP `POST {worker}/v1/chat/completions` with the worker token. Upstream `model` is rewritten to `worker.model_id`. |
| Inventory `orchestrator_gateway_*` | Desired routes, aliases, workers, client scopes, capability evidence. Rendered into `gateway.env`. |
| CAIS (`orchestrator_gateway_cais_mode: enforce` on `ai-5820-01`) | Separate gate when the client sends a CAIS capability header. Off unless that header is present. Mode `enforce` does not replace the rule table for ordinary chat. |

### Trust boundary (from inventory, not from a live probe)

Single-operator LAN. Loopback `:8010` is monitoring-only (`listener=local`). Workload is TLS `:8443` on `10.0.8.5`, bearer tokens, remote-client CIDRs `10.0.8.95/32` and `10.0.8.6/32`. Requests sourced from the host’s own addresses are refused on the remote listener. mTLS is implemented and **off** (`orchestrator_gateway_tls_require_client_cert` defaults false; production host vars do not turn it on). Workers are reached by the gateway with bearer tokens; clients are not supposed to call worker ports. This is an inference front door with authn/z and admission, not a security product. The code does not assume multi-tenant isolation beyond per-client scopes, quotas, and pool allow-lists.

### One chat request (ASGI production path)

1. `POST /v1/chat/completions` on the remote listener. Origin check, bearer client, workload or qualification scope. Body size cap `ORCHESTRATOR_MAX_BODY_BYTES` (template passes the role default; ASGI default in code is 1_000_000).
2. Shape check in `asgi.py`: `messages` must be a non-empty list of objects; `stream` if present must be bool; `max_tokens` / `max_completion_tokens` if present must be positive ints. **`model` is not required. `n` is not checked.**
3. `OrchestratorRuntime.complete`: guardrails (if configured), client model/pool RBAC, RPM/token quota, optional response cache (non-stream only; bypassed for CAIS).
4. Route: omitted/blank model becomes `engineering/auto`. Alias hits return that pool and skip the table. Otherwise first matching rule. `quality_first` reorders the rule’s pool plus fallbacks. Circuit-open pools are moved behind healthy ones.
5. Eligibility: inventory capability set must include the default required set `{"navigation"}`, worker healthy, `valid_until` in the future, not drained, capacity known, circuit closed, and Design-01 capabilities (`tools`, `structured_output`, `vision`, `reasoning`, …) available. Context fit uses engine token count when the engine can count, else a conservative character estimate. `max_tokens` is clamped to the route answer allowance and the remaining window.
6. Queue by priority class, then fair share. Deadline or queue budget can return 429/504 before dispatch.
7. Adapter posts to the worker. Streaming: gateway owns SSE framing and strips upstream `finish_reason` until a synthetic terminal chunk. Non-stream: one JSON `chat.completion`.
8. Evidence records a hash of messages/tools by default (`ORCHESTRATOR_PROMPT_POLICY=hash`), plus route rule, pool, worker id. Metrics include route, TTFT, tokens. `X-AIHost-Route` names rule, pool, worker, fallback.

Unverified on a live process: TLS handshake, CIDR firewall (`inference_policy`), systemd readiness, and that the deployed unit’s env matches this inventory. Those are desired state in Git, not an observation of the host.

### Advertised provider model

Clients are expected to send AIHost model names (`engineering/auto`, `engineering/lead`, `engineering/deep`, `engineering/interactive`, `engineering/interactive-rocm`, `engineering/lead-reasoning`) plus AIHost headers (`X-AIHost-Priority`, `X-AIHost-Deadline-Ms`, `X-AIHost-Attempt`, `X-AIHost-Reasoning`, `X-Task-Class`, `X-Session-ID`). `/v1/models` returns those names with `owned_by: aihost-orchestrator`, context limits, a capability map with provenance, and the workers that can serve them. That is a private provider contract that happens to use the `/v1/chat/completions` path, not a neutral pass-through of an upstream provider.

### Workers in desired state (`ai-5820-01`)

| Pool | Engine | Public id | Checkpoint `model_id` | Notes |
| --- | --- | --- | --- | --- |
| lead | vLLM XPU | `engineering/b0` | `Qwen3.8-27B-INT4` | `reasoning_budget: 4096`, concurrency 4, context 65536 |
| deep | Strata (llama-shaped) | `engineering/deep` | `qwen3.8-flash-next-coder-iq1_m` | concurrency 1 |
| rocm | llama.cpp HIP on `10.0.8.6:8101` | `engineering/interactive-rocm` | `Qwen3.8-27B-UD-Q4_K_M` | explicit opt-in; auto may also select it |

`valid_until` on these records is `2026-12-31T00:00:00+00:00`. `WorkerRecord.eligible` rejects a worker at that instant. After that timestamp the route table still matches, and every pool can become `pool_unavailable` until inventory is edited. That is a scheduled fail-closed, not a crash.

Capability evidence for the three live artifact digests records `tools` (and more) as `pass`. vLLM’s live observation declares only `structured_output` (`VllmAdapter.parse`). Verified evidence overrides that declaration, so tools stay available **while the digest in evidence matches the worker record**. A digest skew fails closed (capability missing), which is the safe direction.

## 4. Protocol and compatibility matrix

| Claim / contract | Protocol | Behavior reviewed | Evidence level | Gap |
| --- | --- | --- | --- | --- |
| `POST /v1/chat/completions` JSON in, `chat.completion` out | OpenAI vendor convention | Non-stream happy path builds id, object, created, model, one choice, finish_reason, optional usage | Partial (unit tests with fakes) | `model` is the worker public id. `tool_calls` is always an array, including `[]`. `timings` (llama.cpp) is copied through when present. |
| Streaming SSE | OpenAI chunks + WHATWG SSE | Deltas forwarded with `finish_reason: null`; gateway appends a terminal chunk, optional usage, `x_aihost.termination`, then `data: [DONE]` | Partial | Upstream finish chunk is also forwarded as an empty delta. Mid-failure sends `event: error` and no `[DONE]`, status already 200. |
| `GET /v1/models` | Loosely the OpenAI list shape (`object`, `data`, `id`) | Alias view with extra AIHost fields (capabilities, serving, reasoning) | Proven for the builder (`alias_view`); not against a published schema | Extra fields are fine for an extension. Missing aliases are not an error on chat (see findings). |
| Unknown model | OpenAI deployments commonly return an error for an id the account cannot use. The fetched reference defines `model` as the id used to generate the response; it does not paste the error catalog. | Unmatched names hit the unconditional `default` rule and can return 200 from lead | Proven by `test_unknown_model_does_not_use_engineering_auto_rule` plus `Router.decide` | No `model_not_found`. |
| `n` > 1 | Vendor reference: choices can be more than one if `n` > 1 | Adapter keeps `choices[0]` only; stream forwards `choices[0]` only | Proven by inspection of `OpenAIProviderAdapter.complete` / `_complete_stream`. No test asserts rejection. | Silent truncation. |
| Tools / `response_format` / images | Vendor fields, plus project R9 | Missing capability → 422 `capability_unsupported` with names | Proven in `test_capability_routing_rejects_with_missing_names_and_alias_view_reports_provenance` | Gateway does not execute tools. It returns tool-call JSON. |
| Errors | Vendor `error.{message,type,code}` loosely | Project statuses mapped to 400/403/422/429/503/504. `type` is `invalid_request_error` only when status string is `rejected`; otherwise `type` is the internal status (`blocked`, `limited`, …). | Partial | Not the vendor type enum. 499 is non-standard. |
| Cancel | Project R1, not a vendor status | Client disconnect sets a cancel event and closes the upstream socket. Before headers, ASGI returns 499. | Partial (unit tests) | 499 will not be understood by generic HTTP clients as a standard outcome. |
| Retry | Project R7 | One retry, only `pre_generation` (connection refused/reset or HTTP 503 before body). Timeout never retried. | Proven in `test_pre_generation_failure_is_retried_once_elsewhere`, `test_timeout_is_never_retried` | Safe for the stated rule. Not safe if a worker generated tokens and then returned 503 without the gateway having seen them; that case is classified non-retry only when status ≠ 503. |
| `/v1/embeddings`, `/v1/completions`, Responses API | Not claimed as served | `fim` and `embeddings` forced unavailable. Unknown paths 404. | Proven by route tables in `asgi.py` / `server.py` and `capabilities.py` | Correctly absent. Do not advertise them. |
| Auth | Project, not OAuth-as-standard (JWT optional) | Bearer client registry; monitoring token constant-time compare; query-string token rejected | Proven in `test_gateway_auth_hardening.py` (passed) | mTLS off in desired state. |
| Trace | W3C Trace Context | `traceparent` parsed and echoed | Partial (`test_asgi_trace_context_end_to_end` in the first pytest run, which passed) | Export to OTLP is configured in inventory (`http://10.0.8.2:4318/v1/traces`); this review did not confirm the collector. |
| OpenAPI | None found for the gateway | — | Not applicable | No schema artifact to diff against the handlers. |

Unsupported and explicit: embeddings, FIM/infill, Anthropic/native protocols, audio modalities. Unsupported and **not** explicit on the chat route: unknown `model`, `n` ≠ 1, multiple choices.

## 5. Routing behavior assessment

**Class:** static first-match policy table, with one heuristic reorder (`quality_first`) and health skips (circuit breaker, drain, capacity-unknown, saturation fallback when the rule sets `fallback_on_saturation`). Not load-adaptive beyond EWMA latency as a tie-break inside a fit band, and not a learned router. `least_busy` is a named strategy with no branch in `Router.decide`.

### Decision inputs and precedence

1. CAIS header: if present, the rule table is replaced by the qualification decision (`complete`, cais branch).
2. `X-AIHost-Worker` pin, if pinning is enabled. Otherwise 403.
3. Alias (`engineering/lead`, `engineering/deep`, `engineering/lead-reasoning`, `engineering/interactive-rocm`): exact pool, no fallback, alias reasoning policy. Bypasses `quality_first`.
4. First rule whose match keys fit: model, task class, tools, prompt-token bounds, `X-AIHost-Attempt`, previous client-reported outcome, complexity score/tier.
5. Inside the matched rule, strategy may reorder `pool` + `fallback`. Open circuit breakers are skipped when a healthy sibling exists.
6. Last rule must be an unconditional default or the process refuses the table.

Production order (`ai-5820-01`): `interactive-model`, `interactive-fast`, `escalate-retry` (any model, attempt ≥ 2 → deep, reasoning on), `escalate-after-failure`, `deep-tasks`, `interactive-rocm`, `engineering-auto` (`quality_first` over lead, deep, rocm), `default` (lead then deep, reasoning off, **rocm excluded**).

Omitted model is rewritten to `engineering/auto` **before** matching, so it does not use `default`. Any other unknown string uses `default`.

`quality_first` bands (`preferred_pool_bands`): complex or reasoning-phrase score ≥ 0.3 → `deep` alone, then `{lead, rocm}`; tools or code-phrase score ≥ 0.2 → `{rocm, lead}` then `deep`; else `lead`, then `rocm`, then `deep`. Inside a band, higher static quality weight wins (`deep` 3.0, `rocm` 2.5, `lead` 2.0), then lower EWMA pool latency. Weights cannot cross bands (tested).

Complexity is a fixed weighted sum of token count, tool count, turn count, and regex hits on the prompt (`PromptComplexityAnalyzer`). It is deterministic given the text. It is not a model capability, and it reads user content to choose a pool.

### Explanation

`RouteDecision.reason` is a string (`matched rule '…'; optimized for quality_first (fit order …)`). `X-AIHost-Route` carries rule, pool, worker, fallback, optional canary. `/v1/routes` dumps the table, pools, circuit snapshot, and latency EWMA. Evidence event `worker_selected` stores rule, pool, token counts, and a content hash. There is no stable reason code enum for “excluded because circuit open” versus “excluded because context” on the success header; exclusions show up as separate evidence events (`routing_rejected`, `saturation_fallback`) or as a 422 body.

### Fallback semantics

Fallback does **not** preserve checkpoint or reasoning mode.

- `QUALITY_FIRST_POOL_POLICIES`: `deep` → reasoning on, budget 4096; `lead` and `rocm` → reasoning off. The rule’s own reasoning block is replaced when the strategy runs (`routing.py` quality_first branch). Tests assert the drop: `test_quality_first_failover_off_deep_drops_deep_reasoning_policy`.
- Lead, deep, and rocm are different artifacts (INT4 vLLM, IQ1 Strata, UD-Q4 llama.cpp). Auto-routing presents them as one client model name.
- Retry after the first byte, or after a timeout, does not fail over (R7). That part holds.
- Client-supplied `X-AIHost-Attempt >= 2` matches `escalate-retry` **before** `engineering-auto`, for every model that did not already hit an alias. A retried pinned alias stays on the alias (alias short-circuit). A retried `engineering/auto` is escalated to deep with reasoning forced on. That is client-visible only via `X-AIHost-Route`.

### Stress / failure

Coded and unit-tested: queue full and max wait → 429; deadline while queued → 504; drain survives restart; pre-generation failover once; timeout not retried; worker HTTP 408 is not echoed as 408; stream abort frees the slot; open circuit prefers another pool in the candidate list. Not tested here against a saturated GPU, a half-open TCP worker, or concurrent SIGHUP. `Router.update_rules` assigns `self.rules` and `self.alias_specs` in two statements with no lock. A request in `decide` during SIGHUP can observe a mixed table. Window is small; impact is a mis-route during reload.

Oscillation: EWMA updates after each call, so `quality_first` ties inside a band can flip as latency estimates move. Fit band still dominates. No hysteresis. Concentration: a single worker per pool on this host, so “least latency” cannot spread load inside a pool. Affinity (`X-Session-ID` or a hash of the first messages) pins to a warm worker when several exist. Starvation of rocm is by policy on the default rule (rocm is not a fallback). Auto can prefer rocm for code/tools because its quality weight is above lead inside that band.

## 6. QA assessment

### What the tests prove

Fake workers and in-process runtimes. They prove the gateway’s own branching: route match, quality bands, capability 422, context 400, quota 429, one safe retry, no retry on timeout, stream delta forwarding, disconnect cancel, auth hardening, release-id equality with gateway sources, fast-admission fallback. They do not prove byte-level compatibility with a particular engine build, GPU OOM behavior, or that a stock OpenAI SDK accepts the stream.

### This session

| Command | Result |
| --- | --- |
| Four modules including smart-router and release identity | exit 0, 46 passed |
| Platform, auth, runtime, quality | exit 0, 80 passed, 1 skipped |
| `tests/test_gateway_quality.py` | Not executed (`httpx2` missing). CI runs it under `requirements-gateway-test.lock` with `PYTHONWARNINGS=error`. This `.venv` also emits `StarletteDeprecationWarning` for `starlette.testclient` + `httpx`, so the CI warning-as-error gate was **not** reproduced. |
| Live workers, TLS listener, promtool, ansible syntax, container harness | Not run |

Confidence: high for the unit-tested control paths; low for production interoperability; none for “the host currently matches this inventory.”

### Coverage gaps (specify tests; do not add them in this review)

- Unknown `model` returns a documented error and does not call a worker.
- Response `model` equals the requested id (or a documented resolved id) for alias, auto, and default.
- Echoing the previous response `model` (`engineering/b0`) does not change reasoning policy relative to `engineering/lead`.
- `n` other than 1 is rejected, not truncated.
- `quality_first` selection of `deep` versus `lead` is visible on the JSON body, and a fallback that cannot honor the already-applied reasoning mode fails instead of rewriting it.
- `least_busy` is either removed from `ROUTING_STRATEGIES` or tested for a real ordering.
- Stream: worker TCP reset after the first delta yields a client-visible failure without a `finish_reason: stop` and without a lone `[DONE]`.
- Concurrent `decide` during `update_rules` does not pair new rules with old aliases.
- Fake OpenAI server (scripted SSE, 503 before headers, 500 after tokens, usage chunk) independent of llama.cpp/vLLM/Strata.
- Prompt/evidence redaction: a fixture prompt containing a secret does not appear in evidence under `hash` policy (a unit test exists for the default policy mode; keep it on the CI list that actually runs).

## 7. Findings

### F1 — Unknown model names are served by the default pool

- **Severity:** High
- **Confidence:** High
- **Category:** protocol conformance
- **Status:** confirmed defect relative to a provider model catalog; the unconditional default is an intentional project rule
- **Evidence:** `orchestrator_runtime/routing.py` `decide` (alias check, then first match; omitted model rewritten to `engineering/auto` only). `inventory/production/host_vars/ai-5820-01.yml` rule `default` with `match: {}`, pool `lead`, fallback `[deep]`. `tests/test_smart_gateway_enterprise.py` `test_unknown_model_does_not_use_engineering_auto_rule` expects `engineering/other` → rule `default`, pool `lead`. OpenAI reference (fetched 2026-12-06): `model` is the id used to generate the response.
- **Observed behavior:** A `model` string that is not an alias and not an earlier match key is completed by the lead pool (deep on fallback). HTTP 200 is possible. The response `model` becomes the worker public id, not the string the client sent.
- **Expected behavior:** Recommendation against the vendor convention and against the review target (“fail predictably when no eligible backend can serve”). The project’s own contract currently says the last rule is an unconditional default, so a strict reading of *this repo* allows the behavior. It should not be described as a catalog of models.
- **Impact:** A typo or a client default (`gpt-4`, a stale name) returns another checkpoint’s text as success. Callers that only check HTTP status will treat it as the model they named.
- **Reproduction:** Unit test above. Not reproduced against the live listener.
- **Recommended correction:** If `model` is present and is not an alias, not a rule `match.model`, and not `engineering/auto`, return 404 with `code: model_not_found` and do not dispatch. Keep a single explicit name (for example `engineering/auto`) for the heuristic path.
- **Acceptance criteria:** Request `model: "gpt-4"` performs zero provider calls and returns 404 `model_not_found`. `engineering/auto` and an omitted model still route. The existing unknown-model test is updated to expect the error, not `default`.
- **Trade-off:** Operators lose the catch-all for ad-hoc model strings. That is the point.

### F2 — Response model id is the worker public id, so multi-turn clients leave the alias

- **Severity:** High
- **Confidence:** High
- **Category:** protocol conformance
- **Status:** confirmed defect
- **Evidence:** `runtime.py` response assembly sets `"model": worker.public_model_id` (non-stream) and stream meta uses the same field (`_dispatch` `start_stream`). `OpenAIProviderAdapter.complete` overwrites the upstream payload `model` with `self.model_id`. Inventory: lead `public_model_id: engineering/b0`, `model_id: Qwen3.8-27B-INT4`; aliases do not include `engineering/b0`. OpenAI reference: response `model` is “The model used for the chat completion.” Vendor stream examples repeat one model id on every chunk.
- **Observed behavior:** `engineering/lead` (alias, reasoning on, budget 4096) is served by the lead worker and returned as `engineering/b0`. `engineering/auto` routed to lead is also returned as `engineering/b0`. The checkpoint name goes upstream and is also placed in `X-AIHost-Served-Model`. A follow-up that copies `response.model` does not match an alias or `engineering/auto`, so F1’s default rule applies: reasoning **off**, fallback deep, rocm excluded.
- **Expected behavior:** The client-facing `model` should be the requested alias (or `engineering/auto` when the client omitted it). The checkpoint belongs in `X-AIHost-Served-Model` / `serving[]`, which already exists. Recommendation relative to multi-turn vendor clients; the repo never states that `model` echoes the request.
- **Impact:** Session continuation silently changes reasoning policy and route class. Caches and traces key off a different id than the client asked for.
- **Reproduction:** Not executed live. Trace: alias table → `decide` alias branch → `_dispatch` response `model`. Deep and rocm are less affected because their public ids (`engineering/deep`, `engineering/interactive-rocm`) are aliases.
- **Recommended correction:** Set response and stream-chunk `model` to the client model after the omitted→`engineering/auto` normalization. Do not invent `engineering/b0` on the wire unless it is a documented alias with the same policy as `engineering/lead`.
- **Acceptance criteria:** `engineering/lead` and `engineering/auto` responses use those strings in `model` on the JSON body and on every SSE chunk. A second request using that string takes the same rule and reasoning mode as the first. Upstream worker payload still receives `worker.model_id`. `X-AIHost-Served-Model` still shows the checkpoint.

### F3 — `quality_first` changes reasoning mode and checkpoint across pools

- **Severity:** High
- **Confidence:** High
- **Category:** routing
- **Status:** material risk (implemented as designed; fails the review target that fallback must not silently change capability)
- **Evidence:** `routing.py` `QUALITY_FIRST_POOL_POLICIES` and the `quality_first` branch that replaces `policy` with the selected pool’s policy. `reasoning.py` `apply` sets `chat_template_kwargs.enable_thinking` and budget fields from that policy. `tests/test_smart_gateway_enterprise.py`: `test_quality_first_deep_selection_uses_deep_reasoning_policy`, `test_quality_first_lead_and_rocm_selection_keep_reasoning_off`, `test_quality_first_failover_off_deep_drops_deep_reasoning_policy`. Inventory rule `engineering-auto` itself says `reasoning: {mode: "off", …}` and strategy `quality_first`, but the strategy overwrites that when the chosen pool is `deep`.
- **Observed behavior:** The same client model (`engineering/auto`) enables a 4096-token thinking budget on `deep` and disables thinking on `lead` and `rocm`. Failover off an open `deep` circuit drops thinking. The JSON completion does not include the reasoning mode. `X-AIHost-Route` shows the pool, not the mode. `X-AIHost-Clamped` is only set when a client field was overwritten.
- **Expected behavior:** Recommendation: a fallback or band change that cannot apply the same reasoning mode the first eligible pool would have applied must either keep that mode or fail with an explicit code (`capability_unsupported` / `reasoning_mode_unavailable`). If the product wants pool-dependent thinking, the response must say so (`reasoning_mode`, pool, checkpoint) on every success, including the stream terminal object.
- **Impact:** Answer shape, latency, and tool-call behavior change under one model name. A circuit trip during a retry storm moves traffic onto a non-reasoning pool and still returns 200.
- **Reproduction:** The three unit tests. Not reproduced on GPU.
- **Recommended correction:** Smallest contract change: freeze the reasoning policy from the matched rule (the inventory block) for the whole candidate list, and do not substitute `QUALITY_FIRST_POOL_POLICIES`. Pools that cannot honor it are ineligible for that request. Document `engineering/auto` as a router, not a model, in `/v1/models` (`object` or a `router: true` field).
- **Acceptance criteria:** For a fixed `engineering/auto` request, every pool that is allowed to serve it receives the same `enable_thinking` and budget. A test that opens the deep circuit asserts the fallback request does not set thinking unless the rule asked for it. A success payload field names pool, checkpoint, and reasoning mode.
- **Trade-off:** Deep will no longer “turn on” reasoning just because the prompt matched a reasoning regex, unless the rule or the client asks. That removes a hidden quality boost the current tests call correct.

### F4 — Operator docs describe a retired serving stack

- **Severity:** High
- **Confidence:** High
- **Category:** documentation
- **Status:** confirmed defect
- **Evidence:** `README.md` section 2: two llama.cpp SYCL workers, `Qwen3.6-35B-A3B-UD-Q4_K_M` on port 8000 and `Qwen3.8-Flash-Next-GSQ-RCO-IQ1_M` on 8001; “vLLM was retired.” `docs/architecture.md` section 3 repeats llama.cpp SYCL for both GPUs and the same model names. `inventory/production/host_vars/ai-5820-01.yml` workers: lead `engine: vllm`, model `Qwen3.8-27B-INT4`, port 8000; deep `engine: strata`, Flash-Next IQ1, port 8001; rocm `engine: llama.cpp` at `http://10.0.8.6:8101`. Inventory comments above the route table say lead was cut over from Qwen3.6 to Qwen3.8-27B.
- **Observed behavior:** The front-door documents contradict the desired state that Ansible would converge.
- **Expected behavior:** README and architecture match `orchestrator_gateway_workers` or point at that block as the only topology statement.
- **Impact:** An operator debugging “llama.cpp on GPU0” will look at the wrong process, port semantics, and capability probe (`/props` vs vLLM `/v1/models`).
- **Reproduction:** Read the three files. Live processes were not inspected.
- **Recommended correction:** Replace the serving paragraphs with the three-worker table. Keep the historical vLLM-vs-llama bakeoff in a research note, not in the current-state sections.
- **Acceptance criteria:** A grep of README “Serving Architecture” and architecture.md “Primary Serving Architecture” names vLLM, Strata, and the remote HIP worker, and does not claim both local GPUs run llama.cpp SYCL as the production path.

### F5 — `n` and extra choices are dropped

- **Severity:** Medium
- **Confidence:** High
- **Category:** protocol conformance
- **Status:** confirmed defect
- **Evidence:** ASGI chat validation (`asgi.py` `handle_chat_completions`) does not read `n`. `OpenAIProviderAdapter.complete` uses `(body.get("choices") or [{}])[0]`. `_complete_stream` forwards `choices[0]` only. Vendor reference: “Can be more than one if `n` is greater than 1.”
- **Observed behavior:** `n: 2` is forwarded to the worker if the client sent it, then the gateway returns or streams only the first choice and still 200.
- **Expected behavior:** Recommendation (vendor convention): reject `n` other than 1 with 400 until the gateway aggregates every choice. Do not advertise multi-choice.
- **Impact:** Clients asking for alternates receive one completion and no error.
- **Reproduction:** Inspection only.
- **Recommended correction:** If `n` is present and not `1`, return 400 `unsupported_parameter` before dispatch.
- **Acceptance criteria:** A unit test posts `n: 2`, asserts 400, and asserts the fake worker recorded zero calls.

### F6 — Mid-stream worker failure is HTTP 200 and a named SSE error event

- **Severity:** Medium
- **Confidence:** High
- **Category:** protocol conformance
- **Status:** confirmed defect against the vendor stream; consistent with an internal extension
- **Evidence:** `server.py` `_completion` and `asgi.py` `sse_generator`: on `status == ok`, write a finish chunk and `data: [DONE]`; otherwise `event: error` and no `[DONE]`. Headers have already been sent (`on_stream_start` before token copy). `OpenAIProviderAdapter._complete_stream` raises `ProviderError("provider stream ended before completion")` when the socket ends without `finish_reason` and without `[DONE]`. Vendor stream examples are `data:` frames plus `data: [DONE]`. WHATWG SSE: a line `event: error` selects a listener other than the default `message` event.
- **Observed behavior:** After the first token, a killed worker does not look like `finish_reason: stop` (tested: `test_a_worker_killed_mid_stream_is_an_error_event_never_a_clean_stop`). The HTTP status stays 200. Clients that concatenate `data:` payloads and stop at `[DONE]` either hang until TCP close or, if they ignore unknown events, keep a partial answer with no terminal finish reason.
- **Expected behavior:** Project R7 already forbids retry after the first byte. The terminal signal should be a `data:` JSON object those clients already parse (an error object on the default event, or a chunk with a non-success finish reason) and then `data: [DONE]`, without labeling the generation `stop`.
- **Impact:** Partial answers can be stored as complete when the consumer does not understand `event: error`.
- **Reproduction:** Existing unit test shows the error event. Not re-run against a socket kill in this review (`test_gateway_quality.py` skipped).
- **Recommended correction:** Emit `data: {"error": {...}}\n\n` then `data: [DONE]\n\n`. Do not set `finish_reason` to `stop` on that path.
- **Acceptance criteria:** A fake that dies after one delta yields HTTP 200, a `data:` error object, `[DONE]`, zero additional provider attempts, and no `finish_reason: stop`.

### F7 — `least_busy` is accepted and ignored

- **Severity:** Medium
- **Confidence:** High
- **Category:** routing
- **Status:** confirmed defect
- **Evidence:** `ROUTING_STRATEGIES` includes `least_busy` (`routing.py`). `decide` implements `least_latency`, `cost_optimized`, and `quality_first` only. No other reference assigns a busy score.
- **Observed behavior:** A rule with `strategy: least_busy` passes config validation and then behaves as `first_match` (plus circuit-open reorder).
- **Expected behavior:** Recommendation: reject the strategy at config load until it has an ordering key and a test.
- **Impact:** An operator who sets it believes saturation is an input. It is not.
- **Reproduction:** Inspection. No inventory rule uses it today, so production is unaffected until someone selects it.
- **Recommended correction:** Remove `least_busy` from `ROUTING_STRATEGIES`.
- **Acceptance criteria:** `Router.from_config` raises `RouteConfigError` on `least_busy`. A test locks that.

### F8 — Backend fields and finish-reason coercion leak into the client body

- **Severity:** Medium
- **Confidence:** High
- **Category:** protocol conformance
- **Status:** confirmed defect for `timings` and empty `tool_calls`; finish-reason folding is a smaller compatibility choice
- **Evidence:** `_dispatch` copies `output["timings"]` onto the response when it is a dict. The adapter copies worker `timings` from the llama-shaped JSON. The assistant message is always `{"role","content","tool_calls"}` even when `tool_calls` is empty. Finish reasons outside `stop|length|tool_calls|content_filter` become `stop` (`runtime.py` immediately after the “N1” comment). Vendor reference: `tool_calls` is optional; `function_call` is a distinct finish reason.
- **Observed behavior:** Strata/llama responses gain a `timings` object stock SDKs do not define. Every assistant message includes `"tool_calls": []`. A worker `finish_reason` of `function_call` or an engine-specific token is reported as `stop`.
- **Expected behavior:** Recommendation: omit `timings` from the client JSON (keep it on telemetry). Omit `tool_calls` when there are none. Pass through `function_call` or map it to `tool_calls` only when tool-call objects exist; do not map unknown reasons to `stop` without an evidence flag.
- **Impact:** Strict schema checks fail. Clients cannot tell truncation-by-unknown-reason from a natural stop. `timings` can include engine-internal counters in a client-visible body (not prompt text).
- **Reproduction:** Inspection of `_dispatch`. Not live.
- **Recommended correction:** As in expected behavior. One unit test with a fake `timings` object and empty tool calls.
- **Acceptance criteria:** Client JSON has no `timings`. `tool_calls` absent when empty. A fake finish reason `function_call` is not rewritten to `stop`.

### F9 — Worker records expire on a fixed date and then the fleet fails closed

- **Severity:** Medium
- **Confidence:** High
- **Category:** operations
- **Status:** material risk
- **Evidence:** `WorkerRecord.eligible` compares `valid_until` to `datetime.now(timezone.utc)`. Inventory workers `valid_until: "2026-12-31T00:00:00+00:00"` (lead, deep, and rocm on `ai-5820-01`). Review date is 2026-12-06.
- **Observed behavior:** On 2026-12-31 UTC, those workers stop being candidates. Routes still match. Clients receive `pool_unavailable` / capability rejection rather than a completion. Nothing in README states this clock.
- **Expected behavior:** Recommendation: `valid_until` is either absent for production pins or alerted well before expiry. Qualification evidence can expire without a hard cut of the only serving workers.
- **Impact:** A calendar date becomes an outage that looks like “no healthy worker” with no deploy.
- **Reproduction:** Not executed (would require freezing time or waiting). The comparison is unconditional in `eligible`.
- **Recommended correction:** Alert on `valid_until - now < 14d` in the existing health/metrics path, and document the field next to the worker table. Do not silently extend it in code.
- **Acceptance criteria:** A test with `valid_until` in the past asserts the worker is not selected and the error names expiry, not a generic capability miss. A metric or health field is 1 when expiry is inside 14 days.

### F10 — Route reload is not a single atomic publication

- **Severity:** Low
- **Confidence:** Medium
- **Category:** reliability
- **Status:** material risk
- **Evidence:** `Router.update_rules` writes `self.rules`, then `self.alias_specs`, then `self.aliases`, with no lock. `decide` reads `alias_specs` and then iterates `self.rules`. SIGHUP calls `load_router` and `update_rules` from the main thread (`__main__.py` `reload_sequence`) while request threads call `decide`.
- **Observed behavior:** The in-code comment says “Atomically update.” The assignments are not atomic with respect to other threads.
- **Expected behavior:** Recommendation: publish one immutable `(rules, alias_specs, aliases)` object under the lock `decide` already needs, or document that reload is not concurrent-safe.
- **Impact:** One request during reload can apply a new alias table to old rules or the reverse. No production evidence this has happened.
- **Reproduction:** Not exercised under threads in this review.
- **Recommended correction:** Swap a single frozen table reference.
- **Acceptance criteria:** A test starts `decide` in a loop, calls `update_rules` with a table whose alias and last rule disagree with the previous table, and asserts no decision pairs the new alias pool with the old rule id.

### F11 — Client cancel uses status 499

- **Severity:** Low
- **Confidence:** High
- **Category:** protocol conformance
- **Status:** improvement
- **Evidence:** `asgi.py` returns `Response(status_code=499)` when the client is gone before stream start. `server.py` returns `499` when `result["status"] == "cancelled"` and headers were not sent. RFC 9110 does not define 499.
- **Observed behavior:** Cancel before the response is a non-standard status. Mid-stream cancel often surfaces as a dropped connection instead, which is fine.
- **Expected behavior:** Recommendation: if a status is still required, use 408 or 499 only behind a documented AIHost code, and prefer closing the connection without a body when the client is already gone.
- **Impact:** Middleboxes and SDKs log an unknown status. Limited, because the client has already left.
- **Recommended correction:** Document 499 as an AIHost extension in the gateway contract. No pretence it is HTTP-standard.
- **Acceptance criteria:** The operator doc that lists status codes includes 499 `client_closed` and states it is not RFC 9110.

### F12 — Two HTTP stacks must stay in lockstep

- **Severity:** Low
- **Confidence:** High
- **Category:** maintainability
- **Status:** improvement
- **Evidence:** `server.py` and `asgi.py` each implement chat validation, streaming, admin, and error JSON. Production inventory sets `orchestrator_gateway_engine: asgi`. The code default is `sync`. ASGI validates message shape before `complete`; the sync handler passes the body through and lets `complete` reject an empty `messages` list with `request_shape` (no `http_status` in that particular return, so the sync mapper falls through to 503 via `_STATUS` default — the `request_shape` return does not set `http_status`). That is a real sync/ASGI difference for a bad body: ASGI 400 vs sync likely 503.
- **Observed behavior:** Desired production uses ASGI. A host that omits `orchestrator_gateway_engine` runs the other server.
- **Expected behavior:** Recommendation: one HTTP front, or a shared validation function covered by both.
- **Impact:** Bug fixes land in one stack. The bad-body status split will confuse tests that use `GatewayServer` versus Starlette.
- **Recommended correction:** Make `complete`’s `request_shape` path return `http_status: 400`, and have both servers call one validator.
- **Acceptance criteria:** The same invalid body fixture returns 400 on both engines. A comment in `__main__.py` states which engine production inventory sets.

### F13 — Complexity routing is a heuristic over prompt text

- **Severity:** Informational
- **Confidence:** High
- **Category:** routing
- **Status:** evidence gap if anyone calls this adaptive intelligence
- **Evidence:** `PromptComplexityAnalyzer.analyze` (token ratio, tool count, regexes for code and “step by step”). Bands in `preferred_pool_bands`. No on-line learning. Design 03 forbids an LLM router; the implementation follows that.
- **Observed behavior:** Routing is reproducible for a frozen request and frozen EWMA snapshot. It is not reproducible across time once latency samples move, and it does not use the capability registry to decide *which* pool is smarter. Capability checks run later and can still 422.
- **Expected behavior:** Call this policy routing with a complexity heuristic. Do not call it smart in the sense of capability planning.
- **Impact:** None beyond mis-set expectations. Prompt text does influence pool choice, so logs of the decision leak a classification of the prompt even when the prompt body is hashed.
- **Recommended correction:** None required for correctness. Keep the score’s factor map in `/v1/routes` or the route header if operators need to explain a hop.

### F14 — Security boundary is LAN bearer auth, not a hardened edge

- **Severity:** Informational
- **Confidence:** High
- **Category:** security boundary
- **Status:** evidence note, not a defect against a claimed security product
- **Evidence:** Remote TLS, mTLS flag default false, bearer clients, scopes, quotas, origin refusal, prompt policy default `hash` (`roles/orchestrator_gateway/defaults/main.yml`, host vars, `docs/design/03` R11). Guardrails exist in `runtime.py` but only when `self.guardrails` is set; this review did not find them enabled in `ai-5820-01` host vars.
- **Observed behavior:** Anyone who can present a workload token on the allowed CIDR can submit prompts to the GPUs. Tokens live in root-only files and as sha256 in the client registry (design R6). Worker tokens are loaded into the gateway environment from files (`__main__.py` `worker_records`).
- **Expected behavior:** Adequate for a single-operator homelab if the LAN and token files stay private. Insufficient if the listener is exposed beyond those CIDRs. The repo does not claim a multi-tenant security gateway.
- **Impact:** Token theft equals full inference access. Prompt text is not stored in evidence under the default policy; provider error bodies are scrubbed to a short masked prefix (`scrub` on the provider error path).
- **Recommended correction:** No code change required for this review. If the CIDR list grows, turn on the existing mTLS flag only after clients have certificates (the role comment already says that).

## 8. Prioritized remediation plan

### Release blockers

**RB1 — Model catalog and echoed model id.** Findings F1, F2.

- Scope: `Router.decide` or `complete` before dispatch; response/stream `model`; tests that currently expect unknown names to hit `default`.
- Dependencies: none. Do not change worker `model_id` on the upstream request.
- Acceptance: unknown model → 404 and zero adapter calls; `engineering/auto`, omitted model, and aliases echo a stable client id; a second turn that reuses the response `model` keeps the same rule and reasoning mode; `X-AIHost-Served-Model` still shows the checkpoint.
- Validation: extend `tests/test_smart_gateway_enterprise.py` and `tests/test_orchestrator_gateway.py`. Run them with the existing venv command from section 2. No live GPU required.

**RB2 — Stop changing reasoning mode inside `quality_first`.** Finding F3.

- Scope: `QUALITY_FIRST_POOL_POLICIES` override in `decide`; eligibility filter; a response field for pool and reasoning mode.
- Dependencies: RB1 so the client id stays stable while the pool still varies.
- Acceptance: one reasoning policy per request across failover; ineligible pools skipped; success JSON names pool, checkpoint, and mode; the three quality-first reasoning tests updated to the new contract rather than deleted without a replacement.
- Validation: those unit tests plus one circuit-open failover test.

**RB3 — Make the current topology the documented one.** Finding F4.

- Scope: `README.md` serving section and `docs/architecture.md` section 3 only.
- Dependencies: none.
- Acceptance: criteria in F4. No behavior change.
- Validation: diff review against `orchestrator_gateway_workers`.

### Follow-on

**FO1 — Reject `n` ≠ 1.** F5. Unit test, no engine.

**FO2 — Stream failure framing.** F6. Fake provider in the gateway-quality suite (needs `httpx2` / the lockfile venv).

**FO3 — Delete `least_busy` until implemented.** F7.

**FO4 — Strip `timings`, omit empty `tool_calls`, stop coercing unknown finish reasons to `stop`.** F8.

**FO5 — Expiry warning and a test that a past `valid_until` is visible as expiry.** F9. Before 2026-12-31.

**FO6 — Single publication for route reload; align bad-body HTTP status.** F10, F12.

**FO7 — Document 499 and the routing class (heuristic, not a planner).** F11, F13. Docs only.

## 9. Release / readiness gates

Do not claim the following until the evidence exists:

| Claim | Evidence still required |
| --- | --- |
| Protocol compliance with Chat Completions | A written subset (methods, fields, statuses, SSE) checked by tests that do not import llama.cpp or vLLM. Must include unknown model, echoed `model`, `n`, stream death, and empty `tool_calls`. “OpenAI-compatible” stays a subset statement, not a standard. |
| Smart routing | A one-page contract: inputs, precedence, what is heuristic, what is health, and which fields the client can rely on. `least_busy` absent or tested. Reasoning mode constant across fallback, or an explicit error. |
| Provider neutrality | Clients depend only on documented AIHost model names and the Chat subset. Checkpoint names and `timings` stay off the client JSON. A second engine can be added without client changes beyond inventory. |
| Reliability | Fake-provider tests for timeout, 503-before-headers, reset-after-delta, drain, expiry, and reload atomicity, run in CI with warnings as errors (`scripts/check-gateway-quality` on a lockfile env). |
| Production readiness | Inventory `valid_until` not inside the warning window; README matches workers; release id still matches gateway trees (existing test); a recorded smoke against the TLS listener from an allowed CIDR that checks auth failure, unknown model, `engineering/auto` route header, and a stream `[DONE]`. This review did not collect that smoke. |

## 10. Open questions and assumptions

These do not block the verdict. The code and inventory were sufficient.

- Whether the host’s running unit is actually `ORCHESTRATOR_SERVER_ENGINE=asgi` with this commit’s tree. Inventory says so; the process was not inspected.
- Whether guardrails are enabled in the deployed environment by a path this review did not open. They are not set in the `ai-5820-01` host-var block that was read.
- The OpenAI error catalog for a bad model id was not a separate page in the fetch. F1 treats “do not succeed on an unknown id” as a recommendation plus the review target, and treats the repo’s unconditional default as the current project rule.
- W3C Trace Context and WHATWG SSE were not re-downloaded. Header and `event:` behavior cited from those standards should be re-checked if a conformance argument depends on a specific clause number.

## Review method note

Recorded intent from prior sessions was not used as evidence of current behavior. The Entire review skill is a branch-diff workflow; this report is a full-checkout assessment against the prompt’s format, not that skill’s finding layout.
