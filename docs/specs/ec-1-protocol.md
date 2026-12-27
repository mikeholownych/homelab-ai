# EC-1: Shared Agent Execution Interoperability Contract

- **Version:** 1.0.0 (executable contract proposal)
- **Status:** PROPOSED (executable specification + machine-readable conformance schemas + deterministic conformance fixtures)
- **Date:** 2026-12-27
- **Owner:** Homelab-AI (protocol spec, schemas, conformance fixtures)
- **Consumer:** Nexus Code (client adapter, policy decisions, user interaction, acceptance verification)
- **Repository:** https://github.com/mikeholownych/homelab-ai (branch `feat/agent-execution-ew01-remediation`)
- **Related:** Homelab-AI Design 08 (docs/design/08-agent-execution-plane.md), EW-01 through EW-08.
- **Schemas:** `schemas/ec1/protocol-envelope.schema.json`, `schemas/ec1/discover-capabilities.schema.json`, `schemas/ec1/submit-job.schema.json`, `schemas/ec1/query-status.schema.json`, `schemas/ec1/cancel-job.schema.json`, `schemas/ec1/responses.schema.json`, `schemas/ec1/event.schema.json`
- **Canonical encoding:** `docs/specs/ec-1-canonical-encoding.md`

## 1. Purpose and scope

EC-1 is the **executable interoperability contract** for a provider-neutral worker protocol between Homelab-AI's execution plane (controller + workers) and Nexus Code's client adapter. It defines versioned request/response/event/receipt schemas, canonical encoding and digest rules, authentication and authorization, resource admission, lease fencing, idempotency, cancellation, unknown-effect reconciliation, artifact integrity, and a stable error taxonomy.

EC-1 is **not** a claim that an API or wire format is implemented. It is a specification that both repositories implement independently against shared fixtures. Homelab-AI owns the implementation and publication of the protocol and its conformance fixtures. Nexus Code owns the client adapter, its policy decisions, user interaction, and acceptance verification.

**Agreement requirement:** The exact wire schema, canonicalization, transport, cryptographic format, versioning, and threat model MUST be agreed before coupling either implementation. Do not duplicate the same authority or share mutable internal modules across repositories. If agreement is pending, build against a deterministic mock and mark live interoperability BLOCKED.

## 2. Architectural layering

The protocol separates four concerns. A healthy worker or advertised tool never grants authority:

| Layer | Responsibility | Authority source |
|-------|---------------|-----------------|
| Capability discovery | Observed, fresh, profile-bound worker capabilities | Worker doctor result (observed only) |
| Admission | Authorized, resource-reserved execution slot | Controller (not worker) |
| Execution | Lease-fenced job execution | Controller-issued lease |
| Verification | Independent assessment of receipts and candidate | Verifier (independent of worker) |

## 3. Transport and Security

### 3.1 Transport Binding — HTTPS with Bounded JSON Messages
- All EC-1 protocol messages transported over HTTPS.
- Bounded message sizes prevent resource exhaustion.
- No plaintext HTTP; no HTTP→HTTPS downgrade.
- No arbitrary unauthenticated SSH or MCP command API.

### 3.2 Authentication — Mutual TLS (mTLS)
- Controller/client/worker identities authenticated with scoped credentials via mTLS.
- Each identity has its own certificate; no shared fleet identity.
- Client certificates authenticated against controller trust anchor.
- Worker certificates authenticated against controller trust anchor.
- Host management credentials never available to jobs.
- Certificate revocation via CRL/OCSP; revoked certificates rejected immediately.
- Certificate expiry monitored and alerted.

### 3.3 Authorization
- Explicitly authorize: caller, operation, target, arguments, repository/workspace, network, artifacts.
- A client's approval is a required bound input where policy requires it; not a transfer of unrestricted authority.
- The runner validates the effective execution authorization independently.
- Administration endpoints are separate from ordinary job access.

### 3.4 Secrecy
- Bounded, redacted logs and metrics.
- Secret redaction in all protocol messages.
- Never export source, screenshots, environment, or command transcripts by default to unauthorized surfaces.

## 4. Canonical encoding and digests

All request/response/event/receipt digests are computed over the **canonical encoding** defined in `docs/specs/ec-1-canonical-encoding.md`. All digests are SHA-256 expressed as `sha256:<64 hex lowercase>`.

- **Request digest** covers all semantically significant request fields (not invocation/correlation IDs).
- **Response digest** covers status, job_id, lease_id, fencing_token, expires_at.
- **Event digest** chains via `previous_digest` for tamper evidence.
- **Receipt digest** binds the job to its output, candidate manifest, and lease.
- **Idempotency key digest** binds a key to its content; same key + different content is rejected.

## 5. Machine-readable schemas

The following JSON Schema documents (Draft 2020-12) define the exact wire format. Both repositories validate against these pinned schemas:

| Schema | File | Purpose |
|--------|------|---------|
| Protocol envelope | `schemas/ec1/protocol-envelope.schema.json` | Base envelope: version, message_type, ids, timestamps, digests |
| Discover capabilities | `schemas/ec1/discover-capabilities.schema.json` | Capability discovery request |
| Submit job | `schemas/ec1/submit-job.schema.json` | Job submission with admission, limits, candidate manifest |
| Query status | `schemas/ec1/query-status.schema.json` | Job status query |
| Cancel job | `schemas/ec1/cancel-job.schema.json` | Job cancellation |
| Responses | `schemas/ec1/responses.schema.json` | Submit/status/cancel responses, artifact, receipt, error |
| Event | `schemas/ec1/event.schema.json` | Bounded, cursor-semantic event stream |

All message payloads MUST validate against the corresponding schema. Invalid messages fail closed (400 `invalid_message`).

## 6. Contract digest

The **contract digest** is computed over the canonical encoding of the concatenation of all schema files (sorted by path) plus this specification document. It is published as `sha256:<64 hex>`. Both repositories pin and validate against this digest. The contract digest is regenerated only when a schema or specification changes, and the change is recorded with the commit that made it.

**Contract digest generation (reproducible, no circular self-reference):**
1. Collect all `schemas/ec1/*.schema.json` files, sorted by path.
2. For each, compute `sha256(canonical_encoding(file_contents))`.
3. Compute `sha256(canonical_encoding({schema_digests: [...], spec_digest: sha256(canonical_encoding(spec_file_contents))}))`.
4. The result is the contract digest.

## 7. Conformance fixtures

Both repositories MUST pass the same pinned conformance fixtures. Integration can be reported **only** for the exact client/server commits, worker profile, and wire-contract digest that were tested.

### 7.1 Executable fixture format

Each conformance fixture is a deterministic, machine-readable JSON document with:

- `fixture_id`: unique identifier
- `name`: human-readable name
- `category`: conformance category
- `contract_digest`: the contract digest this fixture targets
- `initial_state`: the state before the operation sequence
- `operation_sequence`: ordered list of operations with requests and expected responses
- `fault_injection`: optional faults injected at specific steps
- `expected_final_state`: assertions about durable state after the sequence
- `side_effect_assertions`: assertions that specific side effects did/did not occur
- `assertions`: pass/fail criteria

### 7.2 Minimum conformance fixtures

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

## 8. Contract acceptance criteria

- Both repositories pass the same pinned fixtures.
- Contract digest is frozen and published independently of Nexus internals.
- No tokens, private paths, or real inventory in the published contract.
- A generic conformance client/test harness works without Nexus or a live inference service.
- The execution endpoint is not an arbitrary unauthenticated SSH or MCP command API.
- No fallback to unconfined/local/alternate backend unless separately authorized policy allows it and the original operation has been safely reconciled.
- All-zero placeholder digests are NOT accepted in any artifact claiming final contract identity.
- Contract and fixture digest generation is reproducible without circular self-reference.
- Actual request and response payloads are validated, not merely the enclosing fixture document.

## 9. Approved Protocol Decisions

The following architectural decisions have been approved by the repository owner and are implemented:

| Decision | Approved Standard | Reference |
|----------|-------------------|-----------|
| Transport binding | HTTPS with bounded JSON messages | ADR-001 |
| Cryptographic signature algorithm for receipts | Ed25519 | ADR-003 |
| Authentication | Mutual TLS (mTLS) | ADR-002 |
| Event retention period | Configurable, default 30 days | ADR-004 |
| Maximum lease duration | Configurable, default 1 hour, renewable | ADR-005 |

Live interoperability with Nexus Code remains BLOCKED until both implementations pass the same pinned executable conformance fixtures and the approved architectural decisions are implemented in both repositories.
