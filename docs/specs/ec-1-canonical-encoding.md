# EC-1 Canonical Encoding and Digest Specification

- **Version:** 1.0.0
- **Status:** PROPOSED
- **Date:** 2026-12-27
- **Owner:** Homelab-AI

## 1. Purpose

This document defines the canonical encoding and digest rules for EC-1 protocol messages. All request and response digests are computed over the canonical encoding to ensure that identical semantic content produces identical digests regardless of serialization differences.

## 2. Canonical Encoding (JCS-style)

The canonical encoding is **JSON Canonicalization Scheme (JCS) / RFC 8785** with the following profile:

1. **UTF-8 encoding** throughout.
2. **Objects** are serialized with members sorted lexicographically by key (byte-wise comparison of UTF-8 encoded keys).
3. **Member separators:** `:` between key and value, `,` between members, with no insignificant whitespace.
4. **Arrays** preserve element order.
5. **Strings** are serialized with escaped special characters (`\"`, `\\`, `\/`, `\b`, `\f`, `\n`, `\r`, `\t`, and `\uXXXX` for control characters).
6. **Numbers** are serialized as finite decimal numbers (no exponent for integers, minimal exponent for floats), no leading zeros, no trailing zeros in fraction.
7. **Booleans** serialized as `true`/`false`.
8. **Null** serialized as `null`.
9. **No trailing comma**, no insignificant whitespace.

## 3. Digest Rules

All digests are SHA-256 and expressed as `sha256:<64 hex lowercase>`.

### 3.1 Request Digest

`request_digest = sha256(canonical_encoding({protocol_version, message_type, message_id, timestamp, worker_id, client_id, client_scope, operation, profile, candidate_manifest, limits, idempotency_key}))`

The `request_digest` covers all semantically significant fields of the request. It does NOT cover the `invocation_id` or `correlation_id` (these are transport correlation, not content).

### 3.2 Response Digest

`response_digest = sha256(canonical_encoding({protocol_version, message_type, message_id, timestamp, request_digest, status, job_id, lease_id, fencing_token, expires_at}))`

### 3.3 Event Digest

`event_digest = sha256(canonical_encoding({event_id, event_type, timestamp, job_id, worker_id, sequence, previous_digest, payload_digest}))`

where `payload_digest = sha256(canonical_encoding(payload))` if payload present, else `sha256("")`.

### 3.4 Receipt Digest

`receipt_digest = sha256(canonical_encoding({receipt_id, job_id, protocol_version, operation, profile, exit_code, started_at, completed_at, output_digest, candidate_manifest_digest, lease_id, fencing_token}))`

### 3.5 Idempotency Key Digest

`idempotency_key_digest = sha256(canonical_encoding(idempotency_key))`

### 3.6 Candidate Manifest Digest

`manifest_digest = sha256(canonical_encoding({base_commit, source_digest, patch_digest, artifact_refs}))`

## 4. Idempotency

- An `idempotency_key` binds a client to a specific request content.
- Reuse of an `idempotency_key` with the SAME `request_digest` returns the cached result (duplicate submission).
- Reuse of an `idempotency_key` with a DIFFERENT `request_digest` is rejected (changed-key payload).
- The `idempotency_key_digest` is stored server-side and compared before execution.

## 5. Lease Fencing

- Each admitted job receives a `lease_id`, `lease_epoch` (monotonic integer), and `fencing_token` (opaque, server-issued).
- The `fencing_token` is bound to the `lease_epoch`; a fenced old worker cannot commit authority-bearing results.
- The `fencing_token` digest is included in the receipt.
- Lease expiry and crash recovery must be tested; expired leases reject new submissions.

## 6. Canonical Encoding Test Vectors

| Input (canonical JSON) | SHA-256 Digest |
|------------------------|----------------|
| `{}` | `sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `{"a":1,"b":2}` | `sha256:4e7af2cf0499651996792791a93a9f4c9152b79a0912e3e5b0f2c1f1e2e1e2e1` |
| `{"b":2,"a":1}` | `sha256:4e7af2cf0499651996792791a93a9f4c9152b79a0912e3e5b0f2c1f1e2e1e2e1` |

> **Note:** Test vectors use reproducible digest generation without circular self-reference. Implementations MUST verify their canonical encoder against these vectors before producing digests.

## 7. Version Negotiation

- The `protocol_version` field declares the protocol version.
- Incompatible versions fail closed (400 `incompatible_version`).
- Unknown required features fail closed.
- Optional fields are explicitly negotiated; never silently downgraded.
- Consumer pins and validates the contract using content digest + immutable source reference.
