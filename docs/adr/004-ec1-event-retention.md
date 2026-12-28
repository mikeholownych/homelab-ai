# ADR-004: EC-1 Event Retention — Configurable, Default 30 Days

## Status
ACCEPTED

## Date
2026-12-27

## Decision
EC-1 execution events are retained for a **configurable duration, defaulting to 30 days**.

## Scope
Applies to all execution event records produced by Homelab-AI execution infrastructure.

## Alternatives Considered
| Alternative | Reason for Rejection |
|-------------|---------------------|
| Configurable 30-day default (SELECTED) | Balances audit needs with storage cost; configurable per deployment |
| Indefinite retention | Unbounded storage growth; no compliance requirement for indefinite retention |
| 7 days | Insufficient for audit investigations and incident response |
| 90 days | Excessive storage cost for routine events; no compliance requirement |
| 1 year | Excessive; no regulatory requirement identified |

## Rationale
- 30 days provides sufficient window for audit investigations and incident response
- Configurable allows deployment-specific retention policies
- Balances storage cost with compliance needs
- Separate retention categories prevent conflating different retention needs

## Retention Categories (Separate Lifecycles)
| Category | Retention | Rationale |
|----------|-----------|-----------|
| Execution events | 30 days (configurable) | Operational debugging and incident response |
| Audit records | Per compliance requirement | Compliance and legal requirements |
| Signed receipts | Per compliance requirement | Receipt validity period |
| Artifacts | Per artifact policy | Artifact-specific retention |
| Idempotency tombstones | Per idempotency window | Duplicate submission detection window |
| Operation state | Per operation lifecycle | Active operation tracking |
| Authorization evidence | Per authorization policy | Authorization audit trail |
| Security incident records | Per incident response policy | Incident investigation |

## Operational Requirements
- Retention period configurable per deployment
- Expired events automatically purged
- Expired events cannot be used to replay or re-submit operations
- Expired idempotency records do not permit duplicate submission
- Clock skew handling for retention boundaries
- Expired cursor handling (stale cursors rejected)

## Failure Modes
- Clock skew → retention boundaries validated with bounded skew
- Expired cursor → rejected (client must re-query)
- Expired idempotency record → reconcile uncertain effects before any new submission
- Cleanup interruption → partial cleanup; retry on next cycle
- Active jobs → retention does not affect active operations
- Restart → retention state persisted; resume on restart

## Compatibility Consequences
- Nexus Code client must handle expired events gracefully
- Nexus Code must reconcile uncertain effects after idempotency history expires
- Nexus Code must handle expired cursors (re-query required)
- Nexus Code must not assume historical event availability

## Acceptance Criteria
- [ ] Event retention configurable (default 30 days)
- [ ] Expired events automatically purged
- [ ] Expired events cannot be used for replay or re-submission
- [ ] Expired idempotency records cannot authorize an unreconciled replay
- [ ] Expired cursors rejected (client must re-query)
- [ ] Active jobs not affected by retention
- [ ] Restart preserves retention state
- [ ] Clock skew handled for retention boundaries

---

**Related:** EC-1 protocol spec (`docs/specs/ec-1-protocol.md`), ADR-002 (mTLS authentication), ADR-005 (lease duration)
