# Integration and landing sequence

## Shared mutation harness

The existing EW-01 harness contains generic snapshot, attribution, restoration
and self-test machinery alongside EW-specific controls. Its end-to-end
self-test explicitly exercises EW-02.1 and the agent-worker doctor. Extracting
it alone would require replacing these dependencies with independently tested
synthetic controls while retaining all existing controls with their owners.
No independently qualified prerequisite PR is established here.

| Option | Decision |
|---|---|
| A — land #68 first | Preferred once its existing gates and owner review pass. Galaxy containment prevents hosted qualification today. |
| B — separate prerequisite | Possible after isolating generic self-tests and preserving feature registries and CI enforcement. Opening a new PR requires an ITSM resource lease; no agent credential was available. |
| C — stacked PR | A documented stack can represent the dependency, subject to owner and tooling approval. It does not establish standalone qualification or permission to merge. |
| D — disposable composition | Used for offline investigation only. Record both component revisions and the composite revision; it grants neither standalone PR acceptance. |

The shared harness requires all ADA mutation IDs when the ADA implementation
is present and rejects missing or conflicting registries. Feature-specific
definitions remain with ADA. The ADA workflow fails closed until the shared
harness is integrated. No existing control is removed.

## Landing sequence

1. Obtain independently reviewed, exact-head offline evidence for #68 and
   resolve its external hosted prerequisites under the incident policy.
2. Have Nexus independently reproduce the immutable EC-1 artifact and
   behavioral semantics. Record the consumer revision and digest in the
   shared matrix. A copied digest is insufficient.
3. Obtain owner authorization for any merge. After #68 lands, update #69
   without rewriting history and qualify its actual merge candidate with the
   shared harness. Retain the exact component and result identities.
4. Obtain separate owner authorization for #69. Production trust bootstrap,
   installed qualification, live interoperability and release authorization
   remain separate gates.

## Gateway regression

The hosted 401 arose because the test used the workload credential for
monitoring while the runner supplied an independent monitoring token.
The isolated reproduction failed with 401. The fixture now supplies explicit
synthetic monitoring credentials, asserts rejection of the workload token,
and checks the authorized metrics response. Production authentication is
unchanged. The fix is included with #69's failing hosted qualification;
a separately scoped local reproduction exists. No new PR was opened without
the required ITSM lease.

## EPQ and upstream incident

Historical signed material and public trust anchors remain unchanged.
Previous assurance records are retained under assurance/history. New local
source evidence is bound to the recorded source revision. The tracker remains
10/16, and release authorization remains blocked. Source binding verification
succeeding does not authorize deployment.

Galaxy remains BLOCKED_UPSTREAM_SECURITY_INCIDENT. Service availability does
not establish publisher authenticity or production dependency approval.
No new Galaxy artifacts or production trust keys were accepted.
