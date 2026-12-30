# EC-1 identity reconciliation

The v2 inventory digest covers canonical UTF-8 bytes of every manifest field
except `digest`. The normative fields are format, protocol_version,
digest_algorithm, provider_source_commit, files, schemas, operations, fixtures,
canonical_vectors, receipt_vector and adrs. The prior format-and-files-only
formula is obsolete. File entries bind path, byte length and SHA-256. Ordered
inventories use repository-relative path order by UTF-16 code units. Publication timestamps and
transport annotations are external metadata and are rejected inside the
manifest. The provider source commit identifies a prior implementation revision.
The commit publishing the manifest is recorded separately to avoid a cycle.

The provider validates exact fields, ordering, inventory membership and the
digest. The generator additionally compares source bytes and reconstructs the
inventory from the repository. The schema is
`tools/ec1/contract-manifest.schema.json`. Independent Python and TypeScript
checks use the shared synthetic vectors and verify the actual manifest.

Run `python tools/ec1/manifest.py --check`,
`node tools/ec1/contract.ts tools/ec1/contract-vectors.json tools/ec1/contract-manifest.json`
and `pytest tests/unit/test_ec1_manifest_contract.py -q --tb=short`.

The consumer at 9a011573927d3afa397b388a28e120350be4a2b0 has not yet
verified this corrected artifact. The following matrix records the shared
requirements pending that verification. The provider implementation revision is
e0229dd8508dda0b7b0dc2d4e72b0c9357cc214a. The publication revision and
digest are recorded in the PR discussion after publication.

| Requirement | Provider enforcement | Consumer enforcement to verify | Scenario and evidence | Status |
|---|---|---|---|---|
| Format and protocol | contract.py | cli/test/helpers/ec1_proposal_inventory.ts | unsupported schema and version vectors | NOT ESTABLISHED |
| Canonical encoding | canonical.py, contract.ts | cli/test/helpers/ec1_jcs_candidate.ts | Unicode, safe numbers and ordering vectors | NOT ESTABLISHED |
| File inventory | manifest.py | cli/test/helpers/ec1_proposal_inventory.ts | changed digest, length and ordering | NOT ESTABLISHED |
| Operations and schemas | manifest.py, qualify.py | cli/test/helpers/ec1_schema_dialect.ts | altered mapping and schema inventory | NOT ESTABLISHED |
| Fixtures and receipts | scenarios.py, qualify.py | cli/test/helpers/ec1_observed_scenario.ts | behavioral scenarios and receipt-vector.json | NOT ESTABLISHED |
| Request and candidate binding | canonical.py, provider.py | cli/test/helpers/ec1_consumer_conformance.ts | wrong candidate and policy, stale pin | NOT ESTABLISHED |
| Admission and fencing | provider.py, rules.py | cli/test/ec1_async_scenario.test.ts | duplicate, cancellation and expiry | NOT ESTABLISHED |
| Transport and identity | transport.py | cli/test/ec1_nexus_consumer.test.ts | synthetic loopback mTLS only | NOT ESTABLISHED |

Both repositories must independently reproduce the same bytes and behavioral
semantics. Live interoperability and installed qualification remain separate.
