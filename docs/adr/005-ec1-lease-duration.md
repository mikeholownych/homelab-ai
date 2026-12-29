# ADR-005: EC-1 Lease Duration — Configurable, Default 1 Hour, Renewable

## Status
ACCEPTED

## Date
2026-12-27

## Decision
EC-1 execution leases have a **configurable maximum duration, defaulting to 1 hour, with renewal allowed**.

## Scope
Applies to all execution lease issuance, renewal, expiry, and fencing in Homelab-AI execution infrastructure.

## Alternatives Considered
| Alternative | Reason for Rejection |
|-------------|---------------------|
| Configurable 1-hour default, renewable (SELECTED) | Balances operational needs with security; prevents indefinite resource holds |
| Fixed 1 hour, non-renewable | Too restrictive for long-running executions; no renewal mechanism |
| Indefinite leases | Unbounded resource holds; no automatic cleanup |
| 10 minutes | Too short for many engineering tasks; excessive renewal overhead |
| 24 hours | Excessive resource hold window; increases risk window |
| Per-job configurable duration | Adds complexity; default covers most cases; override via lease request |

## Rationale
- 1 hour provides sufficient time for most engineering tasks
- Configurable allows deployment-specific lease durations
- Renewal allows long-running executions without excessive lease duration
- Lease fencing prevents stale workers from committing results
- Bounded duration prevents unbounded resource holds

## Lease Lifecycle States
| State | Description | Transition |
|-------|-------------|------------|
| issued | Lease granted to worker | Lease issued on admission |
| active | Lease holder actively executing | Job execution in progress |
| renewed | Lease extended via renewal | Renewal request approved |
| expired | Lease duration elapsed | Worker fenced; no new authority |
| revoked | Lease explicitly revoked | Administrative revocation |
| completed | Job completed normally | Lease released |
| failed | Job failed | Lease released |

## Lease Fencing
- Each admitted job receives lease_id, lease_epoch, fencing_token
- Fencing token bound to lease_epoch
- Fenced old workers cannot commit authority-bearing results
- Receipt must include lease_id and fencing_token
- Expired leases reject new submissions
- Stale lease epochs rejected

## Renewal
- Renewal allowed for long-running executions
- Renewal requires re-validation of authorization and capacity
- Renewal extends lease duration from renewal time
- Renewal denied if worker unhealthy or capacity unavailable
- Renewal denied if maximum cumulative execution time exceeded

## Maximum Cumulative Execution Limits
- Maximum total execution time per job (configurable, separate from lease duration)
- Prevents indefinite execution through repeated renewal
- Configurable per deployment and per job class

## Operational Requirements
- Lease duration configurable per deployment (default 1 hour)
- Maximum cumulative execution time configurable per job class
- Lease renewal configurable (enabled/disabled, max renewals)
- Lease expiry tested (expired leases reject new submissions)
- Stale lease epoch rejected
- Provider restart handled (lease state recovered)

## Failure Modes
- Expired lease → new submissions rejected; worker fenced
- Stale lease epoch → rejected
- Renewal denial → worker must complete or fail within remaining lease
- Provider restart → lease state recovered; in-flight jobs handled
- Clock skew → lease boundaries validated with bounded skew
- Cleanup uncertainty → cleanup status tracked; unresolved effects reported

## Compatibility Consequences
- Nexus Code client must handle lease expiry (reconcile unknown effects before submitting with a new lease)
- Nexus Code must handle renewal denial (fail or reconcile before any resubmission)
- Nexus Code must handle fenced workers (do not submit with stale lease)
- Nexus Code must handle provider restart (re-establish lease)

## Acceptance Criteria
- [ ] Lease duration configurable (default 1 hour)
- [ ] Lease renewal supported (with authorization re-validation)
- [ ] Lease expiry rejects new submissions
- [ ] Stale lease epoch rejected
- [ ] Maximum cumulative execution time configurable
- [ ] Provider restart handled (lease state recovered)
- [ ] Clock skew handled for lease boundaries
- [ ] Cleanup uncertainty tracked; unresolved effects reported

---

**Related:** EC-1 protocol spec (`docs/specs/ec-1-protocol.md`), ADR-002 (mTLS authentication), ADR-004 (event retention)
