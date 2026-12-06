# Gateway provider contract implementation plan

**Spec:** `docs/superpowers/specs/2026-12-06-gateway-provider-contract.md`
**Findings:** HMG-01 through HMG-06
**Checkout baseline:** `main` at `54bcce4ddbe6ccdacc56fd11b9b17dd714c118fe` (revalidated 2026-12-06).
**Scope boundary:** repository work and safe local validation only. No service restart, deployment, production test, credential change, commit, or push.

## Work packages

| Order | Package / findings | Likely files | Dependencies | Acceptance criteria | Validation |
|---|---|---|---|---|---|
| 0 | Revalidate and protect user state | `AGENTS.md`, status, review reports | None | Branch/HEAD and existing untracked files recorded; both reports preserved; no conflicting source edits | `git status --short --branch`, `git rev-parse HEAD`, inspect untracked list |
| 1 | Contract boundary and capability enforcement / HMG-01, HMG-04 | `orchestrator_gateway/chat_contract.py` (or shared validator), `asgi.py`, `server.py`, `capabilities.py`, contract tests | Package 0; spec | Shared validation runs before runtime/provider dispatch for both gateway engines; `n>1`, unknown keys, unsupported modalities/content parts fail with stable 422; malformed shape is 400; feature requests cannot reach ineligible fake workers. `n=1` remains supported and no backend multi-choice response can be silently represented as a successful two-choice request. | Focused contract tests, fake adapter dispatch counters, gateway tests |
| 2 | Authentication challenge / HMG-02 | `asgi.py`, `server.py`, auth tests | Package 0 | Every 401 includes `WWW-Authenticate: Bearer`; 403 remains challenge-free; test invalid/missing and under-scoped access on relevant routes. | Existing dual-engine auth suite plus header assertions |
| 3 | Least-busy routing / HMG-03 | `admission.py`, `runtime.py`, `routing.py`, routing tests, route schema | Package 0 | Uses a locked active/slot snapshot; known utilization sorts ascending; deterministic pool-name tie; unknown load follows configured order and never means zero; unsupported strategies rejected; no new shared mutable selector counters. Return stable `strategy` and `reason_code` in the route record and explicitly state it is not queue-depth aware. | Strategy unit tests, admission snapshots, deterministic and concurrency tests, runtime route-record assertion |
| 4 | Versioned API contract/schema / HMG-06 | `schemas/gateway-provider.openapi.json`, `docs/superpowers/specs/2026-12-06-gateway-provider-contract.md`, schema tests | Packages 1-2 | OpenAPI 3.1 document accurately lists the stable client API subset, supported fields/errors/SSE/auth; tests validate JSON/schema key route contracts using already installed tooling; no full OpenAI compatibility implication. | Standard-library JSON load; existing installed `jsonschema` if present; contract consistency test |
| 5 | Qualification runbook and evidence template / HMG-05 | `docs/operations/gateway-provider-qualification.md`, evidence template under `docs/operations/templates/` | Package 0; spec | Bounded non-production-only cases, stop/cleanup conditions, exact evidence fields and TBD thresholds documented. No production commands or fabricated results. | Review docs; validate example/template structure locally |
| 6 | Layered validation and completion report / all | Tests touched above; unique dated completion report | Packages 1-5 | Targeted and gateway tests pass where environment allows; exact commands/output and blocked checks recorded; HMG-05 remains open absent non-production run evidence. | Focused pytest then `scripts/check-gateway-quality` only if existing environment is present; safe static/schema checks; final worktree inspection |

## Release blockers

- HMG-01: no successful request may silently hide requested choices. Interim API version explicitly supports `n=1` and returns 422 for `n>1` before dispatch.
- HMG-02: RFC 9110 compliant challenge on every 401.
- HMG-03: no accepted strategy may silently fall through; least-busy load semantics and unknown data handling are test-proven.
- HMG-04: semantic features are classified or explicitly rejected before dispatch; no exception-to-empty-requirements downgrade.
- HMG-06: versioned support contract and machine-readable schema exist and match tested routes/fields.
- HMG-05: production readiness remains blocked until exact-release non-production qualification evidence is recorded. A runbook or unit suite alone does not close it.

## Plan execution notes

- Multi-choice preservation is deferred by contract choice, not left ambiguous: the runtime and both gateway engines normalize to one choice. Supporting multiple choices later requires coordinated changes across the backend adapter, runtime response/cache/validation paths, stream terminal events, and both gateway engines, plus provider capability evidence.
- `least_busy` uses current in-process admitted active requests divided by each worker's current slot limit. Queue depth is not included. No external metric store, dependency, or network source is introduced.
- Operational qualification remains `NOT_RUN / BLOCKED_ENVIRONMENT` if a documented, safe non-production target cannot be established from repository/local environment evidence.
