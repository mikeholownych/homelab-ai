# EC-1 canonical encoding

EC-1/1.0.0 uses the RFC 8785 JSON Canonicalization Scheme restricted to
Unicode scalar strings, booleans, null, arrays, objects with unique string keys,
and integers in [-9007199254740991, 9007199254740991]. Reject duplicate keys,
unpaired surrogates, nonfinite values and all fractional numbers at ingress.
Encode as UTF-8 without whitespace. Sort object keys by UTF-16 code units.
Use ECMAScript JSON string escaping, including an unescaped slash. Preserve
array order and Unicode code points without normalization.

A digest is `sha256:` followed by lowercase SHA-256 hex of canonical bytes.
Request digests cover every request property except request_digest,
invocation_id and correlation_id. The latter two are transport correlation
only. Idempotency compares a separate content digest covering worker_id,
client_id, client_scope, tenant_id and trust_domain when present, operation,
profile, attempt_id, endpoint_id, admission_fence, candidate_manifest, limits, read_only when present, and
lease_duration_seconds when present. Scope keys by authenticated client,
tenant and trust domain. Transport message identifiers and timestamps do not
participate in this comparison.

The candidate manifest digest covers every manifest property except
manifest_digest itself. The input digest binds the immutable input snapshot.
The policy digest binds the effective approved policy. The provider must
verify these bindings before admission.

Receipt digest and Ed25519 signature both cover the canonical object consisting
exactly of receipt_id, job_id, worker_id, protocol_version, operation, profile, exit_code,
started_at, completed_at, observed_at, issued_at, output_digest, candidate_manifest_digest,
lease_id, fencing_token, limits, signature_algorithm and signature_key_id.
Sign the canonical bytes directly. Encode the 64-byte signature as unpadded
base64url. The digest and signature fields themselves are excluded.

Independent implementations and exact byte vectors are in tools/ec1.
The receipt vector uses a publicly known test key and must never be trusted
for production. Contract inventory hashing is defined in ec-1-protocol.md.

The contract inventory digest covers every field of the validated v2 inventory except `digest`. Publication metadata is external to the inventory. Array order is significant and inventory paths must be sorted by UTF-16 code units.

JSON input parsers validate numeric tokens exactly before conversion. Tokens must represent safe integers, contain at most 256 characters, and have an exponent between -256 and 256. Integral forms such as `1e1` are accepted.
