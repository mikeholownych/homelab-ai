# Key custody, rotation and secret-isolation policy

**Profile:** Single-Organization Enterprise Standard deployment.
**Approval reference:** Operator instruction for EPQ Wave 4 (2026-12-18) directing key-custody/rotation policy
compliance to be recorded for EPQ-05. Production Vault is not modified by this policy or its evidence.

## Release signing key custody

- **Trust anchor:** `trust/release-signing.pub` (Ed25519 public key, fingerprint
  `sha256:e8f58a3b91e676081ea981d49ab23874553bbfa99cf7f3168ec62d81ff0403f8`) is committed and is the only
  signing trust material in Git.
- **Private key custody:** the Ed25519 private signing key is held offline in the operator-controlled
  custody directory outside the repository at
  `/home/mike/.local/share/aihost/pki/release-signing/ed25519-release-20261222.key` (directory mode `0700`,
  key file mode `0600`). It is never staged, committed, printed or placed in release evidence. The
  repository secret scan (`gitleaks dir .`) must remain clean.
- **Rotation event (2026-12-19):** superseded trust anchor
  `sha256:a0405c302592cd484a4d5541751d1d603fbd2cb5ccc03cfd2f917c486705cd9b` was rotated to
  `sha256:3b2eae8255338e53314fc214bfab0ca41f2486d528c55a66e789079f284c64c1`, with the new private key held
  in custody at `/home/mike/.local/share/aihost/pki/release-signing/`. The superseded public key was removed
  from `trust/release-signing.pub` after re-signing and publishing the replacement release bundle.
- **Rotation event (2026-12-22):** post-disaster-recovery rotation of the lost offline release-signing key.
  Superseded trust anchor `sha256:3b2eae8255338e53314fc214bfab0ca41f2486d528c55a66e789079f284c64c1` was rotated to
  `sha256:e8f58a3b91e676081ea981d49ab23874553bbfa99cf7f3168ec62d81ff0403f8`, with the new private key held
  in custody at `/home/mike/.local/share/aihost/pki/release-signing/ed25519-release-20261222.key`. The new
  key was generated offline, its public half committed to `trust/release-signing.pub`, and a new EPQ-1.0
  release bundle was signed, verified and published. The superseded public key was removed from
  `trust/release-signing.pub` after re-signing and publishing the replacement release bundle.
- **Rotation procedure:** generate a new Ed25519 key pair outside the repository; update
  `trust/release-signing.pub` through a reviewed change; build a new deterministic bundle with
  `scripts/release-bundle.py build`; sign the payload offline with `scripts/release-bundle.py sign`; update
  `release_binding.release_manifest_digest` in `spec/aihost-system.spec.yml`; run
  `scripts/verify-release-manifest.py`; and record the rotation in this document and the assurance evidence.
  The previous trust anchor remains revoked by replacement and is not kept as a second trusted key.
- **Verification:** every release verification (`verify-bundle`, `verify-release-pin`) uses
  `trust/release-signing.pub`; a missing, malformed or mismatched key fails closed.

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
