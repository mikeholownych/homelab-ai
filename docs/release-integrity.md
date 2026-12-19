# Release integrity (EPQ-02)

This document defines the repository-side release integrity controls introduced by
EPQ-1.0 Wave 1. The signed, deterministic bundle and fail-closed verifiers are in
production use; the EPQ-16 assurance tracker is `16/16 VERIFIED` and binds every claim
to the current release manifest digest (see `assurance/EPQ-1.0-tracker.json` and
`docs/assurance/EPQ-1.0-tracker.md`).

## Trust anchor and key custody

- `trust/release-signing.pub` contains **only** a public Ed25519 key and its
  `sha256:<hex>` fingerprint (SHA-256 of the DER SubjectPublicKeyInfo). No private
  key, seed, passphrase, or secret is stored in Git, Ansible inventory, or host images.
- The committed trust key is the operator-held offline Ed25519 signing key's public
  half; custody and rotation are recorded in `docs/security/key-custody-and-rotation.md`.
  The private key is never present in Git, Ansible inventory, or host images, and
  production operation requires an operator-held key (Vault-operated, HSM, or offline
  air-gapped) with documented rotation.
- Rotation procedure: generate a new Ed25519 keypair offline, add the new public key
  and fingerprint to `trust/release-signing.pub` with a dated comment, re-sign the
  release payload, verify with `verify-bundle`, then remove the superseded key only
  after every deployed release has been re-verified. Never delete a trust key still
  referenced by a live release.

## What is signed

`scripts/release-bundle.py build` emits a deterministic bundle under
`evidence/releases/<release_id>/`:

| File | Purpose |
|---|---|
| `release-manifest.json` | Signed envelope binding source identity, spec digests, subjects, SBOM, attestations, and signature metadata. |
| `release-manifest.payload.json` | Exact canonical JSON bytes covered by the detached signature (UTF-8, sorted keys, compact separators, no `signature` block). |
| `release-manifest.sig` | Detached Ed25519 signature plus key fingerprint. |
| `sbom.cdx.json` | Deterministic CycloneDX 1.5 JSON generated from pinned Python locks, `vllm-top/Cargo.lock`, Ansible requirements, and model/engine artifacts from EPQ-01. |
| `attestations.json` | Index of model/engine/dependency attestations; individual predicates live in `attestations/`. |
| `SHA256SUMS` | SHA-256 of every generated bundle artefact except itself and the detached signature (verified separately). |

Subjects include the authoritative system spec, pinned dependency locks, gateway
source modules, inventory host vars, hardware profiles, the read-only spec preflight,
and every active model artifact and engine digest from EPQ-01. `created_at` and
`observed_at` are explicit builder arguments so identical inputs produce identical
payloads; no wall-clock time or unordered filesystem iteration enters the digest.

Because the system spec binds back to the manifest digest, both
`system_spec.sha256` and `system_spec.normalized_sha256` are computed from the spec
with `release_binding.release_manifest_digest` normalized to `null`; the raw-file
hash is intentionally not the trust comparison. The manifest digest used for the
binding is `signature.signed_payload_sha256`. Both rules are implemented in the tool
and are fail-closed; they are not conventions left to operators.

## Signing ceremony

1. Commit tooling and documentation on a clean tree.
2. Run `scripts/release-bundle.py build --output <tempdir> --release-id <id>
   --created-at <ISO8601> --public-key trust/release-signing.pub`.
3. Copy the payload to an offline signer and run
   `scripts/release-bundle.py sign --bundle <tempdir> --private-key <offline-path>`.
   The private key path must be outside the repository.
4. Run `scripts/release-bundle.py verify-bundle --bundle <tempdir>` before publishing.
5. Move the verified bundle into `evidence/releases/<release_id>/`, update
   `spec/aihost-system.spec.yml:release_binding.release_manifest_digest`, regenerate
   `docs/system-spec.md`, and commit. Re-run verification after the commit. Building
   directly into `evidence/releases/<release_id>/` automatically removes superseded
   sibling bundles so the repository retains exactly one active signed bundle.

## Verification modes (fail closed)

All modes print structured JSON with `--json` and return non-zero on any error.

- `verify-bundle`: schema validation, canonical payload digest, detached Ed25519
  signature against the trusted public key, fingerprint match, spec digests and
  release binding, SBOM digest, subject file digests, and attestation predicate
  coverage.
- `verify-target`: `verify-bundle` plus comparison of observed deployed digests
  (`--observed <mapping.json>`) for every model/engine/container subject. Missing or
  mismatched observed digests block rollout.
- `verify-release-pin`: `verify-bundle` plus comparison of the spec release binding
  and inventory `orchestrator_gateway_release_id` values against the manifest.

Deployment preflight is `tasks/release_manifest_preflight.yml` and
`playbooks/release-preflight.yml`; they run on the controller, are read-only, and
invoke the verifier before any staging or activation. A mismatch, missing signature,
wrong key fingerprint, missing SBOM, or missing attestation is a hard failure — never
a warning. `roles/orchestrator_gateway` continues to enforce its existing content
manifest; the signed manifest is an additional provenance gate, not a replacement.

## Failure response

On verification failure: stop the rollout, retain the bundle and verifier JSON as
evidence, compare fingerprints against `trust/release-signing.pub`, and treat any
signature failure as a suspected provenance compromise until the signing ceremony is
re-run from a clean commit. Do not pass `--json` output as authorization; the exit
status is the gate.

## Evidence retention

Release bundles under `evidence/releases/` are immutable once published. Do not edit
a signed bundle in place; publish a new release ID and bind the new digest in the
system spec. Publishing a new bundle prunes the superseded bundle automatically so
repository quality and bundle-contract checks never encounter stale manifests. `SHA256SUMS` and verifier JSON output are retained with the release
record and referenced from the EPQ-16 assurance case.

## Residual gaps

- Release signing uses the active operator-held offline Ed25519 ceremony with the
  public trust anchor in `trust/release-signing.pub`; the private key remains outside
  the repository, Ansible inventory, and host images. Key custody and rotation are
  documented in `docs/security/key-custody-and-rotation.md`. HSM/Vault-backed online
  signing is not deployed, so the final signing step remains an explicit operator
  ceremony performed against a clean committed tree.
- Release verification is enforced in CI by `.github/workflows/fast-gate.yml` and
  locally by `make epq` (`verify-bundle`, `verify-release-pin`, and assurance-case
  validation/verification). The deployment preflight
  (`tasks/release_manifest_preflight.yml` / `playbooks/release-preflight.yml`)
  enforces the signed manifest before activation. The repository retains the currently
  bound signed bundle under `evidence/releases/`; publication of future bundles follows
  the ceremony above.
- `features.model_registry` remains `false` on production hosts (`ai-5820-01` and
  `ai-ms-s1-max-01`), so model materialization/download is not enabled. As the
  pre-start enforcement layer, the active worker roles (`llama_cpp_container` /
  `llama_cpp_sycl`, `strata_worker`, and `hrx_loom`) verify the SHA-256 of every
  on-disk model file/shard against the pinned inventory/spec
  `artifact_file_sha256` / `artifact_sha256` values before activation and fail closed
  on missing or mismatched artifacts. `scripts/system_spec.py validate` also warns on
  active worker qualification dates that are expired or within 14 days of
  expiration, and `scripts/verify-installed-artifacts.py` fails closed on expired
  capability `valid_until` dates at deployment preflight.
