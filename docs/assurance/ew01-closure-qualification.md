# EW-01, EPQ and EC-1 offline qualification

## Scope and authority

The PR head branch is `feat/agent-execution-ew01-remediation`. The local
review branch was `ew01-remediation-review`. The starting PR revision was
`49dfec6ba4cdb94760020d1d9845c4c67ea3f884`. The source qualification
revision for the complete critical catalogue is
`2c0a7b603a6f01ce65d5a56710ee42d2a519ce00`. Subsequent evidence and
documentation commits do not change the tested implementation. The source
checks and EPQ requalification below identify their earlier exact revision.
The hosted PR merge candidate must be qualified separately.

No infrastructure, execution admission, routing, certificate, signing
authority, release, tag or protection setting was changed. The proposed lab
procedure is in [the qualification plan](ew01-lab-qualification-plan.md).
Installed qualification, live interoperability and production readiness remain
unestablished.

## Enforcement and review

The [enforcement matrix](ew01-enforcement-boundaries.md) distinguishes direct
validators, controller orchestration and worker evidence. The
[mutation map](ew01-mutation-map.md) identifies each invariant, production
target and test. The [review register](ew01-review-register.md) retains
historical threads and the [closure dispositions](ew01-closure-dispositions.md)
cover the latest findings. The [EC-1 disposition](ew01-ec1-disposition.md)
records the earlier Nexus findings.

CTL-06 previously exercised a duplicated assertion. The integration fixture
now runs the actual role from a disposable source tree with a controlled doctor
source. It checks diagnostic return codes, negative readiness and invalid
successful evidence against production orchestration. Controller validation
runs with a local connection, controller interpreter, schema and clock.
Worker-side validation is supplementary. A hostile root-controlled worker
can still fabricate its own report. Offline tests cannot attest that host.

The CI review found that step-level checks alone permitted a skipped fast job
or filtered pull-request trigger. The final source rejects job conditions,
dependencies, filtered triggers and failure-masking at the critical steps.
The catalogue includes mutations for these cases. Repository protections and
independent approval must be enforced outside the editable source tree.

## EC-1 proposal

The proposed manifest is `tools/ec1/contract-manifest.json` and its digest is
`sha256:11089ec73c333d59fdde450b2de9e4f4c0d57671ca16a79ddae80a4ad96e790f`.
It covers 42 files, nine schemas, seven operations and sixteen fixtures.
The provider source binding is
`e0229dd8508dda0b7b0dc2d4e72b0c9357cc214a`. An independent Git-blob
inventory check is recorded in
`assurance/evidence/ec1-independent-inventory-71e9.json`.

The five approved ADRs retain bounded HTTPS/JSON, mTLS, Ed25519 receipts,
configurable 30-day default event retention and configurable renewable
one-hour default leases. The provider is an offline synthetic state machine.
The disposable loopback adapter covers authenticated submission, not every
transport operation. No real execution, deployed fencing, certificate
lifecycle or live interoperability is established. Nexus agreement requires
independent verification and an explicit agreement binding both repositories.

## EPQ and signing custody

The signed historical release is
`aihost-release-sha256-dfef999bfbcb6c58072cf887cd5a766936d120df259266193e7f7e91e8fca428`.
Its signed source is `2cfb9270bdffa8fe096142b9ba64316c0579b1c6`.
The signed payload digest is
`3996c3209253d52a72a384411728cc0fce80331846fdbb2ed6e89fa6495cde98`.
The configuration digest is
`fa2111a29d4d100f20886449fbcee6130d036f304077ccde5656e65d07644aa0`
and normalized system-spec digest is
`22b85af95f5359be3ab316aadebc99555b60c582973cdc9f7a212a1cca2a5dfd`.
The public SPKI fingerprint is
`c4c01de9920b2a02870be93b8eab46f75d907d1190a605195531aa2018f9b003`.
The public PEM SHA-256 is
`0eb24a8bed9d710b1d52bbeaef6f0e483de36e749c166945c20a692349fab1e9`.

Historical verification returned authentic=true and deployment_eligible=false.
The release pin check passed. The release artifacts, public trust anchor and
system specification are unchanged from the starting PR head. No private
signing key was accessed and no release was signed. The current source
evidence and assurance implementation changed. These changes do not change
the historical signed subject or establish current release authorization.

The actual commands, output bytes, output digests, timestamps and source
revision are in `assurance/evidence/epq-20261228-offline-requalification-71e9.json`.
The pre-refresh assurance verification and release gate failed as expected.
The regenerated records retain STALE for the six affected claims. Historical
records are preserved under
`assurance/history/20261228-closure-before-requalification/`.

| Claim | Cause and offline activity | Remaining gate |
|---|---|---|
| EPQ-02 | Changed release verification source and tests; historical signature, release pin and release manifest tests passed. | Independent current release-bound review and authorization |
| EPQ-05 | Earlier stale record retained; RBAC and gateway authentication tests passed. | Installed identity and isolation evidence |
| EPQ-07 | Changed release manifest test evidence; release manifest tests passed. | Installed artifact lifecycle qualification |
| EPQ-10 | Changed fast-gate workflow evidence; dashboard, scheduling and Prometheus checks passed. | Independent live telemetry evidence |
| EPQ-13 | Changed fast-gate workflow, Makefile and release verifier evidence; system and release checks repeated. | Hosted exact-revision CI and independent release-bound review |
| EPQ-16 | Changed assurance implementation and regenerated tracker evidence; tracker validation and verification repeated. | Independent assurance review and complete release-bound evidence |

The tracker remains 10/16. Digest consistency passes after requalification.
The release gate refuses 10/16. Record independence flags are editable data
and cannot independently authorize release. Protected external approvals,
required checks and authenticated review attestations are necessary. CODEOWNERS
alone cannot enforce them. Historical verification and current deployment
eligibility are separate decisions.

### Record digest transitions

| Claim | Evidence digest before | Evidence digest after | Verification digest before | Verification digest after |
|---|---|---|---|---|
| EPQ-02 | `84ccfb34aab09323756a3574bc1bf2ed53a69b8e22d57a4108cad93b89295995` | `23fd05e1dae6c32ead400114e438e47e1cb6d00107c64db65c9c1d2671796266` | `2204c2b755d6db142d2e5a40c299302b4eb1cb4f78cef2b6a1c6707ff1c91484` | `9ab74d6f40c61152325241a128ec300a60a37a82d1f590044f861bbb61e838ff` |
| EPQ-05 | `3e80b36d11ef3ddb74ae1ef83e34e36ff052c3b753c68ff0d4114d9eb1f02a28` | `28f227db515b79b93395f65eb701309c3ab0065febd94807884fe897949a53b2` | `73cfe2dd6ae67810f47e40d7b33916be7727818b173de96f6dcca24828bae2ca` | `7208b6101288494fa4e77e0602f53ddc8035f096afc2a3a6311ebfb572670453` |
| EPQ-07 | `25112ec1e4ff0c71aa79af5fbde021d83ee9cf947de8d1f3c76fc9d0df5c4729` | `b7541e9278e54c1f7e7672b92f0ec5b5c73c37fceaf2d8066120bdbdf76cb29b` | `9c3a4ac18ce56d1f98317e75604b6dfa8e0ed4d4290b46891739a4aada3e21e9` | `c2a40a318e8a0d60a8e9636aa51d0756ca04e85f5135a2522f838e1b0a460ded` |
| EPQ-10 | `c0a0dc5ddc041abef925e0da1a0e25d4c1162571e4a2e3a17d0bf45cb923f0ce` | `b4f5ba89b2619930703a3e832a48155e22ce6c877715a15fbf72cc9d6f80447e` | `ed344e806e5be890cfe07467ee9223beed7dca9c5dc6f2eed0b0de9dccac87df` | `a91cbe1bb4988d6bec363f7ea08cfec64d184c536a85f7d94d0e834da19a06e6` |
| EPQ-13 | `64694a95c2da230e141a312f11c26649e0486ae2cb0e756341aff917e23adfc7` | `eea0e6679b22d3aea2e655e622a487b4b2df2e3be84f39141735444de9437902` | `5e1eee600c0446e14dc19d051ba0df0f0caa0212b915e7ec6bdca92f826c6138` | `232f6cc8286365ef68d45f30bd740936c57d2c89d02ce5f37b94553985da64d5` |
| EPQ-16 | `cd686ab99db27bf4df467e84345ae69f95adc45ffd2c68bbc069f3abbfd846ff` | `17734acca1fdd8f190ca5bb92b07d6eab44d377c21147116bc4db76868b130af` | `f19adeca67b3f18beb5cfde3d232ab29f282964d38e6b48fd9987546f284ea15` | `e83908f05cba5de728ae40d826bc8989010783b3b17d7381e1c7947fef0269c4` |

## Critical catalogue and verification results

The full catalogue at 2c0a7b60 killed 75/75 mutations. Every result had a
passing baseline, the intended structured behavioural failure, verified
restoration and snapshot cleanup. The dependency binding was verified.
The full classifications and exact test identities are in
`assurance/evidence/ew01-critical-2c0a.json`. Its original report digest and
per-stream digests identify the unabridged output. The harness self-test
passed and is recorded in `assurance/evidence/ew01-harness-self-test-2c0a.json`.
The failed 71e98a66 run remains recorded for comparison.

| Command | Result |
|---|---|
| `.venv/bin/python scripts/mutation_test.py --self-test` | PASS |
| `.venv/bin/python scripts/mutation_test.py --run-critical --report <report>` | PASS, 75 KILLED |
| `.venv/bin/python -m pytest tests/integration/test_agent_worker_integration.py -q --tb=short` | PASS, 67 tests |
| `.venv/bin/ansible-lint .` | PASS, 976 files processed |
| `.venv/bin/yamllint .` | PASS |
| `ansible-playbook --syntax-check` for each Makefile playbook | PASS, 23 playbooks |
| `.venv/bin/python -O tools/ec1/qualify.py` | PASS |
| `.venv/bin/python -O tools/ec1/manifest.py --check` | PASS |
| `node --experimental-strip-types tools/ec1/canonical.ts tools/ec1/vectors.json tools/ec1/receipt-vector.json` | PASS |
| `.venv/bin/python scripts/assurance_case.py verify` | PASS after evidence refresh, 10/16 |
| `.venv/bin/python scripts/assurance_case.py gate` | FAIL, 10/16 |
| `.venv/bin/python scripts/verify-release-manifest.py` | FAIL, 10/16 |

Exact individual source commands and outputs at 71e98a66 are in
`assurance/evidence/ew01-source-checks-71e9.json`. The pre-refresh EPQ
verification and assurance test failures are preserved there. The post-refresh
assurance test passed 8/8. Integration, lint and syntax results and their tested
revisions are in `assurance/evidence/ew01-integration-lint-results.json`.
The later changes to the mutation harness do not alter the role, contract,
release artifacts or linted YAML.

The earlier hosted merge candidate adf96cc6 produced 73 KILLED and one ERROR.
Its report is preserved in `assurance/evidence/ew01-hosted-critical-adf96-incomplete.json`.
The new run disables Python bytecode writes in supervised test processes and
includes the bytecode isolation mutation. The 74/74 result at 44aa2f03 remains
recorded as an earlier result. Hosted qualification of the pushed revision is
separate from this local result.
