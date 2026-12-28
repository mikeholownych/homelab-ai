# EC-1 independent consumer findings

The historical Nexus inventory at revision `66fe9d18815008521a52d9680a42e1670f7e83a8` was independently checked against Git blobs and SHA-256 values. All eight schemas compile with Draft 2020-12. The original four-operation mapping yields ten mapped requests, nine invalid requests and four unmapped operations. These findings are confirmed. A missing message_id is the first schema error for each invalid request. Negative fixture intent does not excuse an invalid wire request.

| Historical fixture | Finding | Correction and schema | Requirement and regression | Targeted mutation |
|---|---|---|---|---|
| `001-incompatibility.json` | Confirmed, invalid: 'message_id' is a required property | `discover-capabilities.schema.json`: complete request envelope and validate operation | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `002-unauthorized.json` | Confirmed, invalid: 'message_id' is a required property | `submit-job.schema.json`: complete request envelope and validate operation | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `cancel_race.json` | Confirmed, invalid: 'message_id' is a required property | `cancel-job.schema.json`: complete request envelope and validate operation | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `changed_key_payload.json` | Confirmed, invalid: 'message_id' is a required property | `submit-job.schema.json`: complete request envelope and validate operation | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `cross_session_artifact_isolation.json` | Confirmed, unmapped | `artifact-receipt.schema.json`: map operation to artifact-receipt definitions | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `expired_lease.json` | Confirmed, invalid: 'message_id' is a required property | `submit-job.schema.json`: complete request envelope and validate operation | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `output_truncation.json` | Confirmed, unmapped | `artifact-receipt.schema.json`: map operation to artifact-receipt definitions | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `read_only_violation.json` | Confirmed, unmapped | `artifact-receipt.schema.json`: map operation to artifact-receipt definitions | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `receipt_tamper.json` | Confirmed, unmapped | `artifact-receipt.schema.json`: map operation to artifact-receipt definitions | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `same_key_duplicate.json` | Confirmed, invalid: 'message_id' is a required property | `submit-job.schema.json`: complete request envelope and validate operation | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `stale_capability.json` | Confirmed, invalid: 'message_id' is a required property | `submit-job.schema.json`: complete request envelope and validate operation | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `worker_restart_mid_job.json` | Confirmed, invalid: 'message_id' is a required property | `query-status.schema.json`: complete request envelope and validate operation | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |
| `wrong_candidate_or_policy.json` | Confirmed, invalid: 'message_id' is a required property | `submit-job.schema.json`: complete request envelope and validate operation | Message mapping, `test_mapping_invariant` and `test_contract_fixtures` | EC mapping / schema constraint |

The incompatibility fixture intentionally sends an unsupported protocol version. The qualifier requires exactly the protocol-version constraint failure for that fixture. Other negative scenarios use schema-valid wire requests and check their intended semantic outcome. The consumed-lease fixture uses an unexpired lease so expiry cannot mask fence consumption.

| Finding | Disposition | Evidence |
|---|---|---|
| Canonical ordering and encoding | Confirmed, UTF-16 property ordering and safe integer equivalence specified | `tools/ec1/canonical.py`, `tools/ec1/vectors.json`, `test_sort_invariant` |
| Digest substitution and receipt coverage | Confirmed, canonical preimages bind required fields and exclude the digest/signature as specified | `tools/ec1/canonical.py`, `tools/ec1/receipt-vector.json`, `test_digest_invariant` |
| Artifact operation mapping | Confirmed, operation-specific definitions and common header projection | `schemas/ec1/artifact-receipt.schema.json`, `test_mapping_invariant` |
| Lease, cancellation and idempotency | Confirmed, unexpired consumed fence and explicit reconciliation and ordering rules | `tools/ec1/rules.py`, `test_consumed_lease_invariant`, `test_idempotency_invariant`, `test_cancel_invariant` |
| Immutable agreement | Confirmed absent. Manifest is a proposal pending independent verification of identical bytes by Nexus | `tools/ec1/contract-manifest.json`, `tools/ec1/manifest.py --check` |

These checks qualify specifications, schemas and fixtures. Provider runtime behavior, live interoperability and publication remain unqualified.

The subsequent Nexus reconciliation at PR 1681 head
`4bf3fa47fde1c3c605964aca08b1f55bf8af2604` was checked against the provider
proposal. The follow-up adds a distinct stale-epoch fixture, requires issued
artifact IDs and transfer tokens on fetch, binds bounded write content to
its digest and size, and specifies authenticated durable receipt association.
The earlier proposal digest is superseded. Independent re-verification and
joint agreement remain pending.
