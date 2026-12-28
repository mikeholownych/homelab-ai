# EC-1 finding disposition

The baseline for this audit is 66fe9d18815008521a52d9680a42e1670f7e83a8.
The eight original schemas pass Draft 2020-12 schema checks. Compiling a
schema does not validate messages. Independent validation of each mapped
request with format checking reproduced nine invalid requests and four
unmapped occurrences.

| Finding | Disposition | Source and regression |
| --- | --- | --- |
| Eight schemas compile | Confirmed | Original schemas/ec1/*.schema.json |
| Missing envelope fields | Confirmed | All nine mapped invalid requests; populated message IDs, timestamps and calculated digests. tools/ec1/qualify.py |
| Incompatible version | Intentional negative | 001-incompatibility.json retains 2.0.0 and must fail the version const specifically |
| Malformed candidate | Confirmed | wrong_candidate_or_policy.json now uses well-formed unequal digests and an expected policy binding |
| Artifact and receipt mapping | Confirmed | Two fetch_artifact occurrences, one write_artifact and one verify_receipt. artifact-receipt.schema.json and test_mapping_invariant |
| Canonical sorting and escaping | Confirmed | UTF-16 code units and unescaped slash, with safe-integer profile and independent vectors |
| Receipt coverage | Confirmed | Limits and observation and issuance timestamps in signed preimage, receipt-vector.json |
| Immutable agreement | Confirmed absent | Byte inventory and digest in tools/ec1/contract-manifest.json are proposed. Nexus agreement remains pending |

The nine original invalid mapped fixtures were 001-incompatibility,
002-unauthorized, cancel_race, changed_key_payload, expired_lease,
same_key_duplicate, stale_capability, worker_restart_mid_job and
wrong_candidate_or_policy. The lost_submit_reply request and follow-up
already satisfied the original mapped schemas. The original expired lease
and stale capability fields described state rather than submission inputs;
these are represented in the fixture state and outcomes.

The protocol, canonical encoding specification and ADRs define the security
semantics. The tests in tests/unit/test_ec1_contract.py cover schemas, mappings,
canonicalization, receipt coverage, lease boundaries, idempotency,
cancellation and uncertainty. The EC entries in scripts/mutation_test.py
bind these tests to individual mutations. These are specification checks.
No provider implementation or live interoperability has been qualified.
