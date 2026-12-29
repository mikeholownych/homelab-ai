# ADA-1 acceptance status

This is a source-level qualification record. Synthetic fixtures use disposable
keys and artifacts. No production trust initialization or live deployment has
been authorized.

| Gate | Status | Evidence or dependency |
| --- | --- | --- |
| A. Inventory completeness | PARTIALLY VERIFIED | Controller declarations are checked; real platform artifacts and external prerequisites remain unqualified. |
| B. Deterministic resolution | PARTIALLY VERIFIED | Local exact selections and metadata closure are checked; upstream resolution and a production lock remain blocked. |
| C. Manifest integrity | VERIFIED | Synthetic signed policy, schema and semantic tests. |
| D. Artifact integrity | VERIFIED | Synthetic digest, size and content-addressed storage tests. |
| E. Publisher authenticity | PARTIALLY VERIFIED | Synthetic signature and trusted-key tests; real publisher trust is not established. |
| F. Promotion authorization | BLOCKED | Owner must initialize the independently controlled policy pin and approval authority. |
| G. Safe artifact handling | VERIFIED | Synthetic archive, path, link and resource-limit tests. |
| H. Network-denied installation | VERIFIED | Local Bubblewrap/seccomp network denial and synthetic offline installation tests. Hosted execution remains a separate gate. |
| I. Installed state | PARTIALLY VERIFIED | Synthetic wheel and collection verification; real complete platform bundle remains unqualified. |
| J. Revocation and quarantine | PARTIALLY VERIFIED | Synthetic policy revocation and restoration checks; current-pin distribution requires an owner-controlled service or process. |
| K. Backup and restore | PARTIALLY VERIFIED | Synthetic restoration rechecks authorization; production backup custody and recovery drill remain unqualified. |
| L. SBOM and provenance | PARTIALLY VERIFIED | CycloneDX generation records supplied provenance; licenses and advisory intelligence require review. |
| M. Mutation qualification | NOT ESTABLISHED | See the separately attributed composite run. Main lacks the PR #68 mutation harness. |
| N. EPQ integration | BLOCKED | Historical evidence remains unchanged. EPQ-13 detects changed Makefile and quality workflow source evidence. |
| O. Hosted CI | BLOCKED | Legacy Galaxy paths deliberately fail closed during containment; approved production bundle and harness integration are pending. |
| P. Independent review | PARTIALLY VERIFIED | Read-only reviewers identified wheel, namespace, launcher and workflow issues; fixes were made and rechecked on successive revisions. |
| Q. Source merge eligibility | BLOCKED | Required hosted checks and final independent review remain outstanding. |
| R. Installed qualification | NOT ESTABLISHED | No authorized production installation or lab qualification was performed. |
| S. Production readiness | NOT ESTABLISHED | No deployment or production trust initialization was performed. |

The standalone branch deliberately retains the existing release authorization
requirements. The incident guard blocks legacy bootstrap even if network access
returns. A reviewed integration must select a verified approved generation
before replacing the guard. No historical EPQ evidence or signed release was
rewritten.

## Operational failures

Offline lint and syntax checks without approved collection bytes cannot resolve
`ansible.posix` or `community.general`. Record these as dependency
prerequisites, and retain the complete lint scope. A failure to retrieve
Galaxy artifacts is separately recorded in PR #68. Do not retry acquisition
during containment.

## Coordination and recovery

The critical harness lives in PR #68 and is absent from the main baseline.
The ADA adapter extends that registry when it is present and fails closed
otherwise. Integration requires an owner-reviewed landing order. A disposable
composite run can exercise both trees without changing PR #68. Its evidence
must identify both source revisions and the composite commit. It cannot
establish acceptance of either hosted head by itself.
