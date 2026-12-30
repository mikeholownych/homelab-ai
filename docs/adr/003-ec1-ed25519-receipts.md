# ADR-003: EC-1 Receipt Signing — Ed25519

## Status
ACCEPTED

## Date
2026-12-27

## Decision
EC-1 execution receipts are signed using **Ed25519** digital signatures.

## Scope
Applies to all execution receipts produced by Homelab-AI execution workers and validated by Nexus Code client adapters.

## Alternatives Considered
| Alternative | Reason for Rejection |
|-------------|---------------------|
| Ed25519 (SELECTED) | Modern, fast, secure, small signatures (64 bytes), no implementation pitfalls |
| RSA-2048 | Larger signatures, slower, implementation pitfalls (padding) |
| ECDSA-P256 | Non-deterministic signatures (nonce reuse risk), larger signatures |
| HMAC | Symmetric key; no public verifiability; shared secret management |
| No signing | Receipts cannot be independently verified; no tamper detection |

## Rationale
- Ed25519 is deterministic (no nonce reuse risk)
- Small signatures (64 bytes) minimize receipt overhead
- Fast verification (suitable for high-volume receipt validation)
- Modern, well-studied, widely supported
- No implementation pitfalls (unlike RSA padding or ECDSA nonce reuse)

## Signed Byte Content
Receipts sign the canonical encoding of:
- receipt_id, job_id, protocol_version, operation, profile
- exit_code, started_at, completed_at, output_digest
- candidate_manifest_digest, lease_id, fencing_token
- Effective execution limits, observed_at, issued_at, signature_algorithm and signature_key_id

## Excluded from Signature (Mutable/Unsigned Fields)
- Receipt transmission metadata (transport timestamp, delivery agent)
- Processing timestamps added after signing
- Non-security metadata added by intermediaries

## Public-Key Trust
- Signing keys are per-worker or per-deployment
- Public keys published via controller trust store
- Key rotation supported; old keys retained for historical verification
- Key compromise → immediate revocation; new key issued

## Operational Requirements
- Signing keys stored in Vault/HSM (not on disk in plaintext)
- Signing performed by the authorized scoped signing service
- Verification performed by Nexus Code client using published public keys
- Key rotation schedule: annual or on compromise
- Historical signatures verifiable with archived public keys

## Failure Modes
- Signature verification failure → receipt rejected; no trust placed in tampered receipt
- Key compromise → immediate revocation; new key issued; affected receipts re-evaluated
- Clock skew → receipt timestamps validated with bounded skew
- Key expiry → receipts signed with expired key rejected

## Compatibility Consequences
- Nexus Code client must implement Ed25519 signature verification
- Nexus Code must fetch and cache worker public keys
- Nexus Code must handle key rotation and revocation
- No shared signing keys between repositories

## Acceptance Criteria
- [ ] Ed25519 signing implemented for all receipts
- [ ] Signature verification implemented on client side
- [ ] Public keys published and discoverable
- [ ] Key rotation tested (old signatures still verifiable with archived keys)
- [ ] Key revocation tested (revoked key signatures rejected)
- [ ] Signature covers all security-sensitive receipt fields
- [ ] No mutable fields included in signed content

---

**Related:** EC-1 protocol spec (`docs/specs/ec-1-protocol.md`), ADR-002 (mTLS authentication), ADR-004 (event retention), ADR-005 (lease duration)
