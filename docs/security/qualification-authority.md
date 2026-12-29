# Qualification and signing authority

Routine qualification is read-only with respect to release trust and signed
bundles. Source evidence may be requalified with new records. Release
construction produces an unsigned candidate outside published storage.
Operator authorization, offline signing, publication and deployment pin changes
are separate actions. No engineering agent or ordinary CI job may replace the
trust anchor or access private signing material.

The current verifier accepts one explicitly supplied public anchor. Historical
verification checks the signed payload reconstructed from the manifest. It does
not authenticate the archived payload file or SHA256SUMS as archived bytes.
Historical verification does not grant current deployment eligibility. Current authorization additionally requires the explicit system
specification binding and current artifact integrity. A future rotation needs
an independently reviewed policy with immutable public key fingerprints,
validity intervals, scopes and append-only revocations. Unknown or revoked
keys fail closed. Retired keys may verify historical signatures only under
the applicable authenticated policy. Compromise requires operator review of
affected releases. Operators must maintain and independently test encrypted
backup and recovery. No private material is requested by this procedure.

CODEOWNERS expresses review ownership. Enforce this with externally managed
branch rules requiring pull requests, independent code-owner approval,
dismissal of stale approvals after changes, approval of the latest push,
required EPQ and critical mutation checks, and restricted bypass and direct
push permissions. Protect trust, release artifacts, system pins, assurance
verifiers, workflows and CODEOWNERS itself. The repository's observed main
branch protection endpoint returned 404 and its ruleset listing was empty.
The owner must establish and verify these controls. This change does not
modify repository rules.
