# EC-1 shared contract proposal

Version 1.0.0. Status PROPOSED. Provider runtime and joint agreement remain
unestablished. ADRs 001–005 govern transport, identity, receipts, retention
and leases. This proposal grants no execution authority.

## Transport and identity

Use bounded HTTPS JSON over mutual TLS. Reject untrusted, expired or revoked
certificates. Map certificate identities to scoped clients and workers from
controller-owned policy. Bind tenant, trust domain, worker and operation to
that identity. Reject unknown security fields, unknown required features and
incompatible versions. A supplied unsupported version is rejected before operation
schema validation. Discovery is observational and cannot grant authority.
Negotiate optional features explicitly and bind the negotiated set to the
session. Do not silently downgrade. Enforce message size and deadline bounds
before parsing or execution. Never expose management credentials to jobs.

## Wire schemas

The operation mapping in tools/ec1/qualify.py is authoritative for requests.
Each request is validated with JSON Schema 2020-12 and date-time format checks.
Select only properties declared by protocol-envelope.schema.json from the flat
request to validate the common header. Validate the full
request against its closed operation schema. The header operation enum must
equal the request mapping. Responses and events have separate schemas. The artifact and
receipt schemas describe bounded references and verification requests.
A write to a read-only target is denied. An artifact reference is scoped to
the authenticated session and job. Verify its size and SHA-256 before use.
A fetch request presents the issued artifact_id and opaque transfer_token
in the JSON body over mutually authenticated HTTPS. Never place tokens in URLs
or logs. The controller resolves the token to its issued artifact, authenticated
client, tenant, trust domain, session, worker, job, size and expiry. Reject
mismatches and expired tokens before returning bytes. A caller-supplied
session_id cannot establish ownership. Writes carry bounded unpadded base64url
content, its byte count and SHA-256 digest. Verify all three before any write
and enforce the effective read-only policy. No filesystem path may escape the
authorized artifact root.
For fetch_artifact, write_artifact and verify_receipt select
artifact-receipt.schema.json#/$defs/<operation> for full validation.
Response definitions are in responses.schema.json. Wire message_type values are
discover_capabilities_response, submit_job_response, query_status_response,
cancel_job_response and error_response. Discovery reports the observed worker,
profiles and expiry with status completed. It carries no admission grant.
For malformed requests without a syntactically valid request digest, the
response binds the SHA-256 of the received body bytes, or empty bytes when
rejected before reading the body.
Submit responses require job_id. Status and cancellation responses require
job_id or attempt_id, including before admission. Unknown response types and
extra fields are rejected. Event records are in
event.schema.json. Fixture expected_response objects describe outcomes and
are not complete wire responses.

## Admission and durable ordering

Validate identity, authorization, candidate and policy digests, resource
limits and scope before reserving capacity. Submission reserves capacity
without starting execution. Before submission, issue a scoped admission lease and fence for the
operation, attempt ID and endpoint. Bind the authenticated client, worker,
tenant, trust domain, candidate snapshot and input and policy digests to
that attempt. Persist the idempotency binding and lease atomically with
admission. A duplicate with identical content returns the
stored result, and a changed payload is rejected. Never execute a duplicate.
An attempt may be admitted only once per owner, even with a different
idempotency key. A new attempt requires an independently established safe
retry decision when the previous effect is uncertain.

Each individual lease has a configurable renewable duration, default one hour.
Use controller time. At now >= expires_at the lease is expired. Renewal
requires the current unexpired fence and atomically advances the lease epoch.
Persist the monotonic fence across restart. A stale or consumed fence cannot
commit effects or authorize new work. Release reservations only after verified
cleanup or explicit reconciliation.

Cancellation and admission serialize against the same durable operation,
attempt, endpoint and lease fence, including before a job ID exists. Persist
a cancellation tombstone for that binding. Reject stale or mismatched
cancellation without affecting another attempt. Duplicate cancellation
returns the durable outcome. A status query may use the bound attempt ID
when a submit acknowledgement was lost.
Persist cancellation before acknowledging it. A cancellation that wins
prevents subsequent admission or start using the old fence. If completion wins,
return the durable terminal outcome. Lost acknowledgements require status
reconciliation before retry. After restart, an uncertain effect remains
effects_unknown until independently reconciled. Missing retained history never
proves that an operation did not execute.

Events have monotonic per-job sequence numbers and chained previous digests.
The event digest covers the canonical event object excluding digest and cursor.
Sequence zero omits previous_digest; subsequent events include the preceding
event digest in previous_digest. The digest uses the standard sha256 prefix.
Reject gaps, duplicate sequence conflicts and invalid chains. Retain events
for a configurable period, default 30 days. Expired cursors return an
explicit expiry outcome and preserve uncertainty. Durable idempotency and
fence records must outlive the period in which replay is possible.

## Receipt trust

Use the exact preimage in ec-1-canonical-encoding.md. Resolve key IDs only
through authenticated controller trust policy scoped to the worker, tenant
and trust domain. Reject unknown, revoked, expired or out-of-scope keys.
Validate observation and execution timestamps with bounded clock skew.
Retain historical public keys with their validity intervals for historical
verification. Verify signature, digest, signed worker identity, limits, candidate and fence binding
before trusting a receipt. Resolve job_id through the authenticated durable job
record and verify worker, tenant, trust domain, attempt, policy and fence
association against the approved admission. Reject an absent or ambiguous
association. Key revocation invalidates affected receipts.

The verifier requires independently supplied admission expectations for
operation, profile, candidate digest, lease ID, fencing token and limits.
Validate the receipt schema and ordered timestamps before signature acceptance.
Reusing a consumed grant ID is prohibited. Cancellation by attempt resolves an
existing job under the same transaction and fence, including when no job ID
was supplied.

## Inventory and publication

The inventory is tools/ec1/contract-manifest.json. Its files list contains
repository-relative paths and SHA-256 hashes of raw file bytes, sorted by path.
The contract digest is SHA-256 of the EC-1 canonical encoding of the
manifest with only `digest` removed. The normative fields are `format`,
`protocol_version`, `digest_algorithm`, `provider_source_commit`, `files`,
`schemas`, `operations`, `fixtures`, `canonical_vectors`, `receipt_vector`
and `adrs`. Each file entry binds its path, byte length and SHA-256.
Files, schemas, ADRs and fixtures are ordered by repository-relative path
using UTF-16 code units, as in canonical property ordering.
Duplicate properties, unknown fields and unsupported formats are rejected.
The provider source commit identifies the prior implementation revision.
Publication timestamps and transport annotations belong outside the manifest
and do not affect identity. The manifest and its digest are excluded from
the file list.
The inventory includes both specifications, ADRs, schemas, fixtures, vector
files and qualification tools. Regenerate with tools/ec1/manifest.py and verify
with its --check option. The Git commit containing these bytes is published
separately. No fixture embeds the enclosing contract digest or commit.

Run tools/ec1/qualify.py and the TypeScript canonical vector program for
offline schema and vector evidence. These checks do not establish provider
runtime enforcement. Both repositories must independently verify identical
bytes and explicitly record agreement before coupling or live interoperability.

## Offline reference qualification

The synthetic state machine in tools/ec1/provider.py serializes admission,
idempotency, lease changes, cancellation and event writes in SQLite. It launches
no processes and exposes no listener. Principals, candidate expectations,
capability expiry and grant issuance are trusted controller inputs. A future
transport must establish these from authenticated policy and trusted clocks.
The reference implementation does not qualify operating-system confinement,
real execution, mTLS identity mapping, transport security or live interoperability.

Artifact content uses unpadded base64url. A partial fetch includes the digest
and byte length of the returned bytes, the total byte length and the original
artifact digest. The truncation flag is true exactly when the returned byte
length is smaller than the total. Clients must verify both the returned content
and, when complete, the original artifact digest. Tokens are random opaque
values, stored hashed, bound to the authenticated session and job, and expire
at the exclusive deadline. Worker, client, tenant, trust-domain, session, receipt, signing-key, event,
message, invocation and correlation identifiers are bounded to 256 characters
where present. Job and lease identifiers and fencing tokens are bounded to
128 characters. Message IDs also follow the envelope character and length
pattern. Transfer tokens are bounded to 4096 characters. The maximum artifact is 1 MiB. Path writes require
a trusted root and read-only policy enforcement in any filesystem adapter.
The reference store uses opaque identifiers and has no filesystem path adapter.

The fixture runner executes synthetic state transitions and compares observed
responses to declared outcomes. It does not establish live transport behavior.
The manifest v2 digest covers the canonical object excluding its digest field.
Its provider source commit identifies the prior committed provider and scenario
implementation, whose bytes are checked against Git. The publication commit
is recorded outside the manifest to avoid a circular dependency. Agreement
requires an explicit two-repository record.
