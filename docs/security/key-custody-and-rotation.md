# Key custody, rotation and secret-isolation policy

**Profile:** Single-Organization Enterprise Standard deployment.
**Approval reference:** Operator instruction for EPQ Wave 4 (2026-12-18) directing key-custody/rotation policy
compliance to be recorded for EPQ-05. Production Vault is not modified by this policy or its evidence.

## Release signing key custody

The committed public anchor is `trust/release-signing.pub`. Its fingerprint
is `sha256:c4c01de9920b2a02870be93b8eab46f75d907d1190a605195531aa2018f9b003`.
The operator alone controls the private key. Engineering agents and routine CI
must never access, generate, replace, or rotate it. Qualification is read-only
with respect to published bundles, public trust, and production pins.

### Separation of duties

1. Assurance verification reads existing evidence and checks signatures.
2. Source requalification records new test results and invalidates stale claims.
3. Release construction emits an unsigned candidate outside published storage.
4. An operator explicitly authorizes a particular immutable payload and release ID.
5. An offline signing system signs that exact payload. The repository verifier
   has no private-key interface. No private material enters the repository or CI.
6. Publication and production pin changes require separate operator approval.

Retain an encrypted operator-controlled backup and independently tested recovery
procedure for the signing authority. Operators own access, recovery exercises,
and audit records. Never request private key material in an engineering task.

### Rotation and historical verification

The current verifier trusts one public anchor. It cannot independently validate
historical releases under retired keys. Rotation therefore requires a separately
reviewed verifier and trust-policy migration before changing the anchor.

The proposed policy uses immutable public-key fingerprints, validity intervals,
authorized release scopes, and an operator-approved append-only trust history.
Retired keys remain available for historical verification. A distinct revocation
record identifies the key, reason, effective time, affected release scope, and
whether historical signatures are invalidated. Compromise requires explicit
assessment of all affected releases. Historical verification reports signature
validity and policy status separately. Unknown policy, absent key history, or
revocation ambiguity fails closed for deployment. An independently authenticated
operator policy update is required to change trust. Ordinary CI cannot author
or approve that policy. No rotation or historical re-signing is performed here.

## Vault runtime secret isolation

- Vault remains the sole secret authority (`secret/local-ai/...` logical paths, KVv2, AppRole only).
- Runtime secret copies are written only to tmpfs directories (`/run/aihost-observability` on the
  observability host and the Vault secret runtime paths) with files mode `0600`, owned by `root:root`.
  Plaintext secrets are never committed, never placed in Ansible facts/logs and never emitted in evidence.
- `roles/vault_secrets/tasks/main.yml` verifies the target mount is `tmpfs` before staging and writes files
  mode `0600`. `roles/observability/templates/aihost-observability-secrets.service.j2` enforces a tmpfs
  precondition, and the production observability host was verified read-only to hold `admin.env` and
  `renderer.env` as `600 root:root` on a `tmpfs` mount.
- Recovery material (`vault-unseal.key`, `vault-backup-passphrase`, snapshot AppRole credentials) lives in
  the protected operator handoff directory (`~/.local/share/vault-issue4`, mode `0700`, files `0400`/`0600`)
  and is never printed or copied into Git.

## Recovery validation

The isolated Vault Raft restore/unseal drill (`assurance/evidence/epq-06-vault-restore-drill.json`) restores
the latest encrypted production snapshot into a disposable container on a loopback ephemeral port with tmpfs
storage, unseals with the protected recovery share, verifies policies, auth mounts, AppRole roles, audit
device and required secret-path readability without recording values, and removes the container and
temporary data. This validates recovery custody without contacting the production Vault endpoint or storage.

## Access control

The authoritative access-control matrix is declared under `access_control_matrix` in
`spec/aihost-system.spec.yml` and is enforced by `orchestrator_runtime/clients.py`,
`orchestrator_gateway/asgi.py` and `orchestrator_runtime/runtime.py`, covered by
`tests/test_wave2_rbac.py` and `tests/test_gateway_auth_hardening.py`. Denied by default: unauthenticated
requests, local-origin inference, non-gateway worker access, and worker pinning by workload or monitoring
scopes.
