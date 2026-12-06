# Google gateway claims remediation plan

**Spec:** `docs/superpowers/specs/2026-12-06-google-gateway-claims-spec.md`\
**Ledger:** `docs/reviews/2026-12-06-google-gateway-claims-ledger.md`\
**Scope:** Homelab-AI source, tests, API docs and Ansible deployment only. No commit/push, no client repository, no credential/TLS/firewall/model changes.

## Baseline and claim disposition

Checkout: `/home/mike/Projects/aihost`, `main`, `c6269c195b40da021a1a945f658420a6bbd96df7`. Pre-existing modified files and all original review reports are preserved. See the claim ledger for all nine Google claims. HMG-01 is explicitly fail-closed at `n=1`; HMG-02 and HMG-03 are implemented; HMG-04 remains partial; HMG-05 remains open; HMG-06 has a versioned OpenAPI contract. This task adds private-reasoning filtering, action-cache bypass, output validation, dispatch certainty, trace-state validation, and content-addressed release identity. Heartbeats are deferred until an idle timeout is reproduced or measured. The changed source was deployed to `ai-5820-01` only and passed bounded normal/stream smoke. `ai-ms-s1-max-01` rollout is blocked by its failed pre-deployment response baseline.

## Ordered work packages

| Order | Package | Findings | Likely files | Acceptance / local validation | Live validation / rollback |
|---:|---|---|---|---|---|
| 0 | Revalidate, record claim ledger and protect user files | All Google claims; HMG-01–06 | New dated spec, plan, ledger, completion report | Checkout identity and untracked files recorded; docs distinguish desired/live; `git status` unchanged except task additions | Read-only health baseline on both gateways; no host mutation |
| 1 | Public payload privacy and completion integrity | Google 3, 4; HMG-04 | `orchestrator_runtime/runtime.py`, `orchestrator_gateway/asgi.py`, `orchestrator_gateway/server.py`, gateway/runtime tests | Unknown provider finish reasons do not become `stop`; preserve `length`; remove private reasoning fields in both stream/non-stream; malformed tool JSON cannot produce a successful terminal; tests cover `stop`, `length`, malformed args, tool finish and truncated stream | Normal synthetic completion and stream only; rollback to exact prior artifact through activation role if readiness/response checks fail |
| 2 | Action-bearing cache bypass | Google 7 | `orchestrator_runtime/cache.py`, `tests/test_response_cache.py`, runtime gateway tests | `is_cacheable` false before lookup and write for tool definitions/choice/parallel mode/tool-role/assistant tool-call history and action-bearing features; eligible deterministic plain chat still hits; alias and normalization tests prove bypass | Live health confirms semantic-cache state; no tool/action request live; deploy only if package 7 is admissible |
| 3 | Dispatch certainty and retry contract | Google 6; HMG-04 | `orchestrator_runtime/runtime.py`, both gateway handlers, OpenAPI schema, tests | Pre-dispatch rejects report `not_dispatched`; authoritative `pre_generation` is the only retry-safe provider failure; unknown provider failure reports `dispatch_unknown`; post-chunk failure reports `generation_started`; no replay after output begins; stable error code/status/retry fields tested | Do not inject faults live. Verify ordinary response headers/errors without producing provider failure; rollback on normal-path regression |
| 4 | Trace Context validation and operation correlation | Google 8 | `orchestrator_runtime/tracing.py`, adapters, tracing tests, docs | Missing header makes root; valid parent creates child; valid bounded tracestate propagates; malformed/all-zero parent is not trusted; invalid tracestate is dropped while valid parent survives. Existing correlation ID remains stable across retry. Redaction tests contain no prompt/tool args/token | Live only with a synthetic traceparent and inspect redacted gateway/collector evidence if collector is reachable; no collector claim from code alone |
| 5 | Establish idle timeout need, then add heartbeat only if justified | Google 5 | `orchestrator_gateway/asgi.py`, `orchestrator_gateway/server.py`, runtime timeout configuration, tests, operations timeout inventory | First prove a post-header idle failure with deterministic local fakes and identify relevant client/proxy timeout. If justified, emit bounded SSE comments from the existing generator; no token metrics, no deadline extension, disconnect cancellation, and exactly one terminal success/error. Otherwise document no heartbeat as current contract. | Live normal stream only; no deliberate prefill wait or client interruption on serving hosts |
| 6 | Contract, support matrix and operations docs | Google 1–9; HMG-01–06 | OpenAPI/support matrix, docs, tests | Claims use exact vendor/API/spec revision; schema rejects unsupported fields; examples/error/SSE/dispatch contract agree; `jsonschema` and route consistency checks pass with pinned tools | Review deployed model list and exact worker IDs; no new provider/host provisioning |
| 7 | Exact-artifact release identity and controlled rollout | HMG-05, all live changes | `tests/test_gateway_release_identity.py`, release identity helper/docs, host inventory release IDs | **5820 complete; MS-S1 blocked.** Content-addressed artifact ID is verified against gateway modules and pinned dependency lock; no bypass; rollback artifact and config hash recorded. | 5820 canary used the Ansible gateway-only path and passed low-rate normal + stream smoke. MS-S1 remains on its previous release because preflight failed. Stop on degraded health, response corruption, unexpected route or restart loop; use documented Ansible activation rollback. |
| 8 | Local validation and completion report | All | Focused gateway/cache/stream/trace/routing/security/schema tests, report | Focused tests plus `sh scripts/check-gateway-quality`, Ansible syntax/role checks where tooling exists; exact exit codes; no warning suppression | HMG-05 remains open without representative fault/soak qualification; live smoke is `PASS_LIVE` only for the exercised requests |

## Deployment blockers and safeguards

- Release identity now uses a content-addressed digest; 5820 live identity is `t5820-gateway-sha256-cf87467ed4cb7deb2e1201fcd90ab544581e463d8f3a507412b060662fc7254c`. MS-S1's inventory identity describes desired state only; its running release is still `ms-s1-gateway-7ebc19e`.
- The gateway role installs its hash-locked runtime dependency set into a per-release environment. Deployment was limited to the existing role and pinned lock; no package was installed merely to pass local checks. Do not use a different dependency source or loosen hashes.
- Ansible convergence can change PKI files, credentials, model services or unrelated services when role inputs drift. Limit execution to a reviewed gateway-only play and diff. Do not run full `site.yml` for this task.
- Never deliberately cause worker loss, open breakers, saturate queues, consume memory, or run load tests on production. Fault paths use local fakes.

## Owner actions and closure evidence

Gateway maintainer closes packages 1–6 with focused tests and aligned support docs. The 5820 part of package 7 has exact hashes and successful Ansible activation/smoke evidence; no rollback was triggered. Release/operator owner must diagnose the MS-S1 failed baseline before considering its rollout. Operations owner closes HMG-05 only with non-production failure, resource, cancellation, mixed-stream and single-host evidence; absent that environment, it remains open. No task completion report may claim broad compatibility, provider neutrality, or production readiness from one live smoke.

### Live follow-up (2026-12-06 12:49–12:57 UTC)

The original MS-S1 release gate was resolved without excluding the host. The 11:50 failure was traced to a 32-token cap consumed by 32 reasoning tokens. The content-addressed release was then deployed to MS-S1 through the existing Ansible gateway role; its bounded smoke passed at 256 tokens. The probe script/runbook now allow a documented 1–512 token cap (default 32), and the stream checker requires exactly one `[DONE]` and the expected synthetic content hash. A second 12:57 smoke passed these stronger checks. This closes only the MS-S1 normal/stream smoke item; HMG-04 provider feature conformance and HMG-05 operational qualification remain open. See `docs/reviews/2026-12-06-google-gateway-supported-evidence-followup-1258Z.md`.

### Live revalidation and trace correlation (2026-12-06 16:39–17:00 UTC)

The 12:58 evidence cut did not describe the active services at 16:39:37 UTC: both gateways reported release `*-gateway-7ebc19e`, and their environment/unit hashes did not match the 12:58 report. Both were healthy and idle with their configured workers healthy. The recovery timer was active; its periodic service skipped because no activation was pending. This revalidation therefore repeated the check-mode diff and gateway-only rollout rather than relying on the old release claim. MS-S1 and then 5820 were activated through Ansible; both passed strict readiness and bounded normal/stream smoke. The exact process release, config, unit and manifest hashes are in the follow-up report.

Live auth checks now pass on both HTTPS endpoints for 401 challenge and 403 under-scope behavior using the pre-existing qualification identity on a read-only route. The four ordinary/stream requests per host across pre/post deployment were metadata-only; only the tested aliases are evidence. No live least-busy route is configured, so `least_busy` remains a per-process strategy proven locally, not fleet balancing. The traceparent probe reached Tempo on 5820; MS-S1 currently has no OTLP endpoint. A confirmed observability gap led to adding `aihost.request_id` to the request span (never metric labels), with privacy regression coverage. That changed the artifact digest; deploy the new digest only after the active reconcile lock is released, then repeat readiness, safe smoke and correlation checks.

### Current open gates and owner actions

| Gate | Current status | Next evidence/action |
|---|---|---|
| HMG-01 | Closed for `n=1`; `n>1` is rejected locally before dispatch. | Continue to report multi-choice unsupported. |
| HMG-02 | Closed for live 401/403 on both deployed endpoints, plus code tests. | None for the documented Bearer contract. |
| HMG-03 | Closed only for process-local semantics and deterministic fake tests; no production route uses `least_busy`. | Keep fleet-wide ranking excluded; add no concurrent load probe. |
| HMG-04 | Open. Live standard text/stream coverage is only 5820 lead and MS-S1 ROCm; not every worker, JSON or tool output. | Add bounded synthetic non-executed tool/schema probes for each capability-claimed provider path, or keep those features outside live evidence. |
| HMG-05 | Open. The host-local lane was assessed but not deployed: cgroup v2 exists, while egress isolation and bounded temporary-unit lifecycle were not proven. Worker loss, saturation, cancellation, resource failure, load/goodput and actual rollback remain untested. | Keep PASS_LOCAL_ONLY/NOT_RUN_RISK; do not disturb serving workers. |
| HMG-06 | Partial. Versioned OpenAPI and local consistency tests pass; live schema/provider feature parity is incomplete. | Finish the provider/feature probes and maintain exact client-visible exclusions. |
| Google trace/request correlation | Code and live Tempo receipt exist on 5820; request-ID span attribute added locally. | Deploy the new content digest and verify a post-deploy synthetic trace includes the matching trace and request IDs; MS-S1 collector receipt remains unverified. |

No claim of high availability, cluster-wide least-busy, tool execution, broad model compatibility, worker-loss recovery, load capacity or performance levels is added by this continuation.

### Final correction and deployment drift (2026-12-06 17:38 UTC)

| Work package | Files / owner | Acceptance | Result and action |
|---|---|---|---|
| Streaming metric single-observation fix | `orchestrator_runtime/runtime.py`, universal observability tests / gateway owner | One streaming request records one TTFT observation; canonical gateway gate passes. | Implemented; focused test and canonical gateway suite pass. Digest `af703905…` updated in both mike-dev host_vars. |
| Deploy exact reviewed artifact | `inventory/production/host_vars/*`, `playbooks/inference.yml` / operator | Ansible check/diff clean, controlled one-host rollout, exact identity and health on each supported host. | **Blocked.** The separate pinned reconciliation snapshot (`c6269c…`) was observed reconciling MS-S1 and restoring `7ebc19e`; a competing rollout would be overwritten. Refresh/handoff that snapshot before rollout. No direct host changes. |
| Reconfirm both live endpoints | Existing safe probe / operator | Both endpoints run identical reviewed digest; readiness, auth, text stream and trace receipt match. | 5820 remains on `d34ed49e…`; MS-S1 runs `7ebc19e`. Earlier both-host d34 probes are historical. Re-run bounded probes only after deployment stability. |
| Complete support closure | Evidence report / independent reviewer | HMG-01..06 and Google claims have current evidence; no high/critical issue or unqualified operational promise. | Not met. Keep PARTIALLY SUPPORTED. HMG-04, HMG-05, HMG-06 and exact-release deployment parity remain open/partial. |
