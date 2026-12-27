# ADR-002: EC-1 Authentication — Mutual TLS (mTLS)

## Status
ACCEPTED

## Date
2026-12-27

## Decision
EC-1 authentication uses **mutual TLS (mTLS)** with scoped client certificates for all controller/client/worker identities.

## Scope
Applies to all EC-1 protocol communication between Homelab-AI execution infrastructure and Nexus Code client adapters.

## Alternatives Considered
| Alternative | Reason for Rejection |
|-------------|---------------------|
| Bearer tokens over TLS | Tokens can be stolen/replayed; no cryptographic binding to client identity |
| API keys | Same limitations as bearer tokens; no cryptographic proof |
| JWT only | JWTs are bearer tokens; no proof of possession |
| SSH keys | Couples transport to SSH protocol; not suitable for HTTPS |
| mTLS (SELECTED) | Cryptographic proof of possession; certificates bind identity to key; revocable via CRL/OCSP |

## Rationale
- mTLS provides cryptographic proof of possession of client identity
- Certificates bind identity to public key; signed by trusted CA
- Certificate revocation provides immediate trust revocation
- No shared administrative credentials; each identity has its own certificate
- Client certificates are scoped to specific operations/targets/artifacts

## Identity Separation
Distinct identities for:
- **Execution provider** (Homelab-AI gateway/worker)
- **Nexus Code client** (client adapter)
- **Execution worker** (worker identity)
- **Infrastructure controller** (controller operations)
- **Independent verifier** (verification-only identity)
- **Administrative operations** (admin operations)

## Certificate Lifecycle
- **Issuance**: Via existing Vault/PKI infrastructure; certificate signing requests (CSR) from each identity
- **Subject**: CN=<identity>, O=aihost, OU=execution-plane, with SANs for DNS/IP
- **Expiry**: Short-lived certificates (configurable, default 90 days)
- **Rotation**: Automated renewal before expiry; manual rotation on compromise
- **Revocation**: CRL/OCSP; compromised certificates revoked immediately
- **Trust store**: Controller trust anchor published in evidence directory; client trust paths configured per client

## Operational Requirements
- Controller trusts its own CA; workers trust controller CA; clients trust controller CA
- Worker identity verified via mTLS before any execution admission
- Client identity verified via mTLS before any job submission
- No host management credentials available to jobs (separate identity)
- Certificate expiry monitored via existing alerting

## Failure Modes
- Certificate expiry → monitored via existing cert-expiry alerts
- Certificate revocation → immediate connection rejection
- CA compromise → full certificate re-issuance required
- Revocation check failure → fail closed (deny connection)

## Compatibility Consequences
- Nexus Code client must implement mTLS client with client certificate
- Nexus Code must validate server identity against pinned CA trust anchor
- Nexus Code must handle certificate renewal/revocation
- No shared tokens or passwords between repositories

## Acceptance Criteria
- [ ] mTLS server configured with valid TLS certificate
- [ ] mTLS client certificate validation enforced
- [ ] Each identity has unique certificate (no shared fleet identity)
- [ ] Certificate revocation tested (revoked cert cannot connect)
- [ ] No host management credentials available to jobs via TLS
- [ ] Certificate expiry monitored and alerted

---

**Related:** EC-1 protocol spec (`docs/specs/ec-1-protocol.md`), ADR-001 (EC-1 transport HTTPS), ADR-003 (Ed25519 receipt signing), ADR-004 (event retention), ADR-005 (lease duration)
