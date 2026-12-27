# ADR-001: EC-1 Transport Binding — HTTPS with Bounded JSON Messages

## Status
ACCEPTED

## Date
2026-12-27

## Decision
Transport binding for EC-1 interoperability is **HTTPS with bounded JSON messages**.

## Scope
Applies to all EC-1 protocol message transport between Homelab-AI execution workers/controller and Nexus Code client adapters.

## Alternatives Considered
| Alternative | Reason for Rejection |
|-------------|---------------------|
| Plain HTTP + IP allowlist | Removes transport confidentiality for prompts/secrets (rejected per Design 05) |
| mTLS only | Deferred as unnecessary; mTLS IS the selected authentication (see ADR-002) |
| WireGuard to host | Adds network dependency for every client; operator workstation is the only client |
| SSH tunnel + header claiming remote origin | Unverifiable; local process can claim anything |
| gRPC over HTTP/2 | Additional complexity; no operational benefit over HTTPS+JSON for this workload |
| WebSocket | Stateful connection complexity not justified for request/response execution protocol |

## Rationale
- HTTPS provides transport confidentiality for prompts/secrets (Design 05 requirement)
- JSON messages are human-readable, debuggable, and language-agnostic
- Bounded message sizes prevent resource exhaustion
- HTTPS is universally supported with mature tooling and libraries
- HTTPS terminates at the gateway; no arbitrary command runner exposure

## Trust Boundaries
- TLS terminates at the gateway; workers are not directly exposed to clients
- Client certificates (mTLS) authenticate client identity at the transport layer
- Worker certificates authenticate worker identity to the controller
- No plaintext HTTP; no HTTP→HTTPS downgrade

## Operational Requirements
- Certificate renewal automation (existing gateway TLS cert-renewal role)
- Certificate SANs for IP and DNS of each host
- CA trust anchor published in evidence directory
- Client trust paths configured per client

## Failure Modes
- Certificate expiry → monitored via existing cert-expiry alerts
- TLS handshake failure → connection refused, no partial state
- Message size exceeded → 413 Request Entity Too Large, fail closed

## Compatibility Consequences
- Nexus Code client must implement HTTPS client with mTLS
- Nexus Code must validate server identity against pinned CA trust anchor
- No WebSocket or raw TCP fallback

## Acceptance Criteria
- [ ] HTTPS server listens on configured port with valid TLS certificate
- [ ] mTLS client certificate validation enforced
- [ ] Message size limits enforced (configurable, default bounded)
- [ ] All EC-1 operations accessible via HTTPS endpoints
- [ ] No plaintext HTTP fallback

---

**Related:** EC-1 protocol spec (`docs/specs/ec-1-protocol.md`), EC-1 canonical encoding (`docs/specs/ec-1-canonical-encoding.md`), ADR-002 (mTLS authentication), ADR-003 (Ed25519 receipt signing)
