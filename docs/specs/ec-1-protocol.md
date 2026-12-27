# EC-1: Shared Agent Execution Interoperability Contract

- **Version:** 1.0.0 (initial)
- **Status:** PROPOSED (specification + conformance fixtures only; no implementation coupling)
- **Date:** 2026-12-27
- **Owner:** Homelab-AI (protocol spec, schemas, conformance fixtures)
- **Consumer:** Nexus Code (client adapter, policy decisions, user interaction, acceptance verification)
- **Repository:** https://github.com/mikeholownych/homelab-ai (branch `feat/agent-execution-ew01-remediation`)
- **Related:** Homelab-AI Design 08 (docs/design/08-agent-execution-plane.md), EW-01 through EW-08.

## 1. Purpose and scope

EC-1 is the **semantic baseline** for a provider-neutral worker protocol between Homelab-AI's execution plane (controller + workers) and Nexus Code's client adapter. It is **not** a claim that an API or wire format already exists. Homelab-AI owns the implementation and publication of the protocol and its conformance fixtures. Nexus Code owns the client adapter, its policy decisions, user interaction, and acceptance verification.

**Agreement requirement:** The exact wire schema, canonicalization, transport, cryptographic format, versioning, and threat model MUST be agreed before coupling either implementation. Do not duplicate the same authority or share mutable internal modules across repositories. If agreement is pending, build against a deterministic mock and mark live interoperability BLOCKED.

## 2. Architectural layering

The protocol separates four concerns. A healthy worker or advertised tool never grants authority:

| Layer | Responsibility | Authority source |
|-------|---------------|-----------------|
| Capability discovery | Observed, fresh, profile-bound worker capabilities | Worker doctor result (observed only) |
| Admission | Authorized, resource-reserved execution slot | Controller (not worker) |
| Execution | Lease-fenced job execution | Controller-issued lease |
| Verification | Independent assessment of receipts and candidate | Verifier (independent of worker) |

## 3. Transport and security

### 3.1 Authentication
- Controller/client/worker identities authenticated with scoped credentials.
- Verified TLS/mTLS or a justified equivalent.
- No shared administrative credentials.
- Host management credentials are never available to jobs.

### 3.2 Authorization
- Explicitly authorize: caller, operation, target, arguments, repository/workspace, network, artifacts.
- A client's approval is a required bound input where policy requires it; not a transfer of unrestricted authority.
- The runner validates the effective execution authorization independently.
- Administration endpoints are separate from ordinary job access.

### 3.3 Secrecy
- Bounded, redacted logs and metrics.
- Secret redaction in all protocol messages.
- Never export source, screenshots, environment, or command transcripts by default to unauthorized surfaces.

## 4. Worker identity and capability discovery

### 4.1 Worker identity
Each worker is bound to a stable identity comprising:
- Worker ID (stable, not derived from process name or hostname alone)
- Host identity (inventory hostname, environment tier)
- Protocol version supported
- Execution profile(s) advertised
- Lease epoch / fencing token (current)

### 4.2 Capability discovery
Capabilities are **observed, fresh, and profile-bound**:
- Advertised via a discovery endpoint returning the worker's doctor result (observed state).
- Each capability carries: name, status (ok/warn/fail/skip), mandatory flag, version, observed_at.
- Capability discovery does not grant authority; it reports what the worker observed.
- Capabilities must be refreshed before use; stale capabilities are rejected.

### 4.3 Freshness
- Every discovery result carries `checked_at` and `expiry` (`checked_at + report_ttl_seconds`).
- A `fresh` boolean validates that `expiry` is consistent with `checked_at + ttl`.
- Consumers must reject non-fresh discovery results.

## 5. Readiness and capability expiry

### 5.1 Readiness model
Readiness is computed from check groups with mandatory/advisory distinction:

- **Mandatory groups** (identity, tools, resources): any FAIL prevents readiness.
- **Advisory groups** (confinement): FAIL produces warnings only.
- SKIP never prevents readiness.

Readiness fields:
- `overall`: ok/warn/fail/skip
- `ready`: boolean (true only when no mandatory failures)
- `summary`: human-readable
- `failure_reasons`: mandatory failures
- `advisory_reasons`: advisory warnings

### 5.2 Qualification vs readiness vs admission
These are **distinct and must not be conflated**:

| Concept | Meaning | Who decides |
|---------|---------|-------------|
| Observed | Raw host measurements | Worker doctor |
| Qualified | Profile meets requirements (OS, tools, resources adequate) | Controller evaluates doctor output |
| Ready | Readiness to enroll (mandatory checks pass) | Worker doctor computes; controller trusts |
| Admitted | Authorized to run jobs | Controller only; doctor always reports `eligible: false` |

A doctor result never grants execution authority. Admission is exclusively a controller decision.

### 5.3 Expiry
- Readiness and capability results expire after `report_ttl_seconds` (default 3600s).
- Expired results must be re-validated before use.
- Re-verification uses the same doctor invocation with configured thresholds.

## 6. Execution profile and policy binding

### 6.1 Profiles
Profiles are composable and explicitly declared:
- `base`: shell, Git, Python, search (only always-required profile)
- `engineering`: language tools, build tools
- `browser`: headless Playwright/Chromium with sandbox
- `desktop`: optional native desktop
- `verification`: independent verification tools
- `research`: research tools

Each profile is opt-in except `base`. Profile artifacts are pinned with SHA-256 digests and SBOM/provenance. No floating latest.

### 6.2 Policy binding
- Each job binds to exactly one execution profile.
- Policy specifies: profile, isolation mode, resource limits, network egress, artifact bounds.
- The controller validates that the worker supports the requested profile before admission.

## 7. Admission and resource reservations

### 7.1 Admission
Admission belongs to the execution plane, **not** the inference routing gateway. The controller:
- Verifies worker identity, profile support, readiness
- Validates caller authorization (operation, target, args, workspace, network, artifacts)
- Reserves capacity atomically
- Issues a lease with fencing token

### 7.2 Resource reservations
Capacity is reserved atomically, including:
- Host aggregate CPU
- Memory
- Storage
- PIDs
- Time (deadline)
- Concurrency

Saturation is reported as a structured refusal (not silent rejection).

### 7.3 Default constraints
- Default: no GPU passthrough.
- No privileged jobs by default.
- Restrict writable paths; explicit network egress.
- Artifact ingress/egress is bounded and authenticated.

## 8. Job identity, durable state and lease fencing

### 8.1 Job identity
Each job and receipt is bound to:
- Protocol version
- Operation ID
- Task/run/attempt ID
- Tenant or trust domain
- Worker identity
- Lease epoch / fencing token
- Candidate/base/workspace identity and content digest
- Normalized capability/arguments digest
- Approved policy/profile/artifact digests
- Limits, expiry
- Idempotency key (as applicable)

### 8.2 Durable state
- Terminal state is durable; never fabricate completion.
- Never infer that a cancelled process had no external effect.
- Statuses: rejected / not-started / accepted / running / completed / failed / cancelled / deadline / lost-unreachable / effects-unknown.

### 8.3 Lease fencing
- Fenced old workers cannot commit authority-bearing results.
- Lease expiry and crash recovery must be tested.
- Cancellation stops the intended process tree, bounds shutdown, reports verified cleanup or unresolved effects.

## 9. Idempotency and cancellation

### 9.1 Idempotency
- Store and compare canonical request hashes.
- Reuse of an idempotency key with different content is rejected.
- Deterministic encoding and domain-separated digest/signature rules backed by shared fixtures.
- A timeout, disconnect, response loss, or restart does **not** establish that an operation did not execute.
- Use durable idempotency and fencing plus status reconciliation before retry.
- No automatic replay of uncertain mutations, Git pushes, browser actions, or other external side effects.
- Retry only where the contract and recorded state establish safety.

### 9.2 Cancellation
- Cancellation must stop the intended process tree.
- Bound shutdown; report verified cleanup or unresolved effects.
- Effects-unknown semantics without promising exactly-once external actions.

## 10. Unknown external effects

- A response loss or restart does not establish non-execution.
- Reconcile status before retry; do not assume effects did not occur.
- Do not claim exactly-once effects for arbitrary external systems.
- Record effects-unknown status when the outcome cannot be determined.

## 11. Immutable candidate manifest and artifact integrity

### 11.1 Candidate manifest
Immutable manifest with explicit:
- Base commit
- Source/patch digest (including untracked or binary content)
- Authenticated artifact transfer

Reject: omissions, path traversal, symlink escapes, unsafe archives, oversized input/output.

### 11.2 Receipts
- Return candidate-bound output hashes, exit status, truncation marker, start/end timestamps, diagnostics.
- Evidence distinguishes executed-and-observed from authenticated and independently verified.
- A receipt authenticates what was reported; it does not prove code correctness or eliminate a compromised-worker threat.
- No secrets in the receipt.

## 12. Version negotiation and structured failure responses

### 12.1 Versioning
- Protocol version is negotiated; incompatible versions fail closed.
- Unknown required features fail closed.
- Optional fields are explicitly negotiated; never silently downgrade.
- Consumer pins and validates the contract using content digest + immutable source reference.

### 12.2 Failure responses
Structured error taxonomy with:
- Failure class (machine-readable code)
- HTTP status code
- Human-readable message
- Structured details (no secrets, no private paths)

Minimum failure classes:
| Failure class | HTTP | Meaning |
|--------------|------|---------|
| `incompatible_version` | 400 | Protocol version mismatch |
| `unauthorized_request` | 403 | Caller not authorized for operation/target |
| `stale_capability` | 409 | Worker capability discovery is stale/expired |
| `expired_lease` | 410 | Lease has expired |
| `replayed_lease` | 409 | Lease fencing token already used |
| `same_key_duplicate` | 409 | Idempotency key reused with same content |
| `changed_key_payload` | 409 | Idempotency key reused with different content |
| `lost_submit_reply` | 504 | Submit response was lost; status unknown |
| `worker_restart_mid_job` | 503 | Worker restarted during job execution |
| `cancel_race` | 409 | Cancel raced with terminal state |
| `output_truncation` | 200 | Output was truncated (with marker) |
| `receipt_tamper` | 409 | Receipt integrity check failed |
| `wrong_candidate_or_policy` | 400 | Candidate or policy digest mismatch |
| `read_only_violation` | 403 | Operation attempted on read-only resource |
| `cross_session_artifact_isolation` | 403 | Artifact access across sessions denied |
| `effects_unknown` | 503 | Outcome cannot be determined |

## 13. Event sequencing and backpressure

- Specify sequence ordering for operations.
- Cursor semantics for paginated event/artifact fetches.
- Duplicate events handled idempotently.
- Event retention bounded.
- Backpressure: bounded queues, 429 on saturation with `Retry-After`.

## 14. Conformance fixtures

Both repositories MUST pass the same pinned conformance fixtures. Integration can be reported **only** for the exact client/server commits, worker profile, and wire-contract digest that were tested.

Minimum fixtures:

| # | Fixture | Description |
|---|---------|-------------|
| 1 | Incompatibility | Client and worker report incompatible protocol versions; must fail closed |
| 2 | Unauthorized request | Caller without required scope attempts operation; must be rejected |
| 3 | Stale capability | Worker capability discovery is past expiry; must be rejected |
| 4 | Expired/replayed lease | Lease fencing token is expired or already used; must be rejected |
| 5 | Same-key duplicate | Idempotency key reused with identical content; must return cached result |
| 6 | Changed-key payload | Idempotency key reused with different content; must be rejected |
| 7 | Lost submit reply | Submit response lost; client queries status; must not replay |
| 8 | Worker restart mid-job | Worker restarts during execution; status must reflect effects-unknown |
| 9 | Cancel race | Cancel issued as job reaches terminal state; must report resolved outcome |
| 10 | Output truncation | Output exceeds bound; must include truncation marker |
| 11 | Receipt tamper | Receipt modified after issuance; integrity check must fail |
| 12 | Wrong candidate or policy | Candidate/policy digest mismatch; must be rejected |
| 13 | Read-only violation | Write attempted on read-only path; must be denied |
| 14 | Cross-session artifact isolation | Session A cannot access Session B's artifacts; must be denied |

## 15. Contract acceptance criteria

- Both repositories pass the same pinned fixtures.
- Contract digest is frozen and published independently of Nexus internals.
- No tokens, private paths, or real inventory in the published contract.
- A generic conformance client/test harness works without Nexus or a live inference service.
- The execution endpoint is not an arbitrary unauthenticated SSH or MCP command API.
- No fallback to unconfined/local/alternate backend unless separately authorized policy allows it and the original operation has been safely reconciled.

## 16. Provenance

This specification is adapted from Homelab-AI's execution plane design (Design 08, EW-01 through EW-08) and informed by the t3os reference (commit d40d76f0d684dceb67251a382da00bfffab57d78). t3os patterns adopted: read-only doctor structure, OK/WARN/FAIL/SKIP statuses, JSON output, secret masking. t3os patterns explicitly rejected: passwordless sudo, automatic latest updates, blanket AppArmor relaxation, reused host identity, broad private-network trust. The t3os installer was not executed and no t3os scripts were blindly copied.
