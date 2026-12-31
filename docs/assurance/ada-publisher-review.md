# ADA publisher evidence and acquisition hold

The controller dependency proposal remains on HOLD. The sole exception
to blocked acquisition was the completed quarantine-only retrieval of six
PyPI wheels. It grants no further retrieval, execution, installation, approval
or signing authority. Existing EPQ records and the Galaxy guard remain unchanged.

See the seven-day outage paragraph in [Installation and recovery](ada-1.md#installation-and-recovery),
[Candidate generation](ada-1.md#candidate-generation), the
[one-time owner exception](ada-1.md#one-time-owner-exception-for-six-pypi-wheels)
and [Managed acquisition boundary during the Galaxy incident](ada-1.md#managed-acquisition-boundary-during-the-galaxy-incident).

## Verify one wheel

Use Python 3.12 and packaging. Independently qualify the system-managed
`/usr/bin/gh` binary (tested with 2.108.0) and record its digest before use.
Run in a network-denied environment. The adapter supplies a temporary home,
an empty configuration location and a fixed environment without caller tokens.
Require integer version 1 on both provenance and attestation objects.
Supply the official wheel filename even if the local copy was renamed.
Obtain the exact GitHub workflow URI including its ref from an independent
review of the publisher, repository and release workflow. Pin the root through
a separate trusted channel. A signer learned from the certificate can establish
who signed the bytes but cannot establish authorization.

```python
from tools.ada.publisher import verify_publish

evidence = verify_publish(
    wheel.read_bytes(), official_filename, expected_sha256,
    provenance.read_bytes(), expected_workflow_uri,
    trusted_root.read_bytes(), independently_pinned_root_sha256,
)
```

The adapter accepts one GitHub PyPI Publish attestation with one log entry.
It converts the envelope to a Sigstore bundle and requires the CLI to verify
the artifact, signature, certificate and transparency evidence. It checks the
returned issuer, identity, logged time, predicate and sole named subject.
Unsupported formats, missing evidence and verifier errors block this route.
Record the CLI version, trusted root digest, provenance digest, verified
statement, signing time, repository ID, commit and workflow review together.
Do not feed this output directly to the installation policy.

For missing attestations require a separately authenticated release tag and
source identity, independently corroborated wheel digest or reproducible
build comparison, custody and license review, and explicit owner disposition
bound to the exact digest. A tag alone covers source only. PyPI hashes alone
do not prove publisher custody. Keep the item blocked if the alternate
evidence is incomplete.

## Regression checks

Run each targeted file separately with the existing qualification environment.

```sh
.venv/bin/python -m pytest tests/unit/test_ada_publisher.py -q --tb=short
.venv/bin/python -m pytest tests/unit/test_ada_review_closure.py -q --tb=short
.venv/bin/python -m pytest tests/unit/test_mutation_classifier.py -q --tb=short
```

ADA-M78 through ADA-M91 exercise the adapter boundaries. The mock tests cover
argument construction, subject policy and failure propagation. Independently
run a real signed wheel through the adapter before crediting cryptographic
verification. Check refusal with a damaged signature, missing log proof,
wrong filename, unauthorized identity and a root without the signing log.
Repeat the original positive control after the refusals.
