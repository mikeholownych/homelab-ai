# EW-01 offline qualification

## Scope and evidence

The critical registry was executed at
`57bc4a1ffa2c38db6d198b38a1150a204895feb0` in a detached disposable
worktree. All 47 designated mutations were KILLED. None survived or returned
INVALID, ERROR, EQUIVALENT or BLOCKED. Each result required a passing
baseline, verified mutation, the intended structured invariant failure,
healthy test lifecycle, verified restoration and successful snapshot cleanup.
The sanitized per-mutation evidence, including exact test node, invariant,
target and before/after hashes, is in
`assurance/evidence/ew01-critical-57bc4a1f.json`. Its SHA-256 is
`bbf3c8cd18abe4d74f5be9e01067a351cb510ac724c68c3608add959f467d157`.
The original machine report hash is recorded there. The subsequent source
changes were documentation and CODEOWNERS only.

The complete production-role integration file passed 65 tests at the same
source revision. An earlier run exposed root-owned temporary evidence cleanup
and an incorrect localhost hostname assumption. The test harness now confines
managed paths to each temporary directory, removes only its own root-owned
evidence, uses the actual local hostname, and requires successful positive
playbook execution. CTL-06 now executes the actual role with only the doctor
source replaced inside an isolated copy. Exit codes 2, 3 and unexpected codes
are rejected by the production assertion. Code 1 records negative readiness,
and code 0 still requires valid current evidence. Qualification is cleared
before execution, and admission stays disabled.

The enforcement matrix is in `ew01-enforcement-boundaries.md`. The complete
invariant-to-test-to-mutation mapping is in `ew01-mutation-map.md` and the
machine report. Direct validator tests supplement the real orchestration
tests. No live worker or remote execution was qualified.

## Verification commands and outcomes

Commands below use the repository virtual environment. Earlier source
checks and their exact evidence bytes are also recorded in
`assurance/evidence/epq-20261228-offline-source-checks.json`.

| Command | Outcome |
|---|---|
| `.venv/bin/python scripts/mutation_test.py --run-critical --report /tmp/aihost-critical-final.json` | 47/47 KILLED |
| `.venv/bin/python scripts/mutation_test.py --self-test` | Passed, including lifecycle and concurrent cleanup controls |
| `.venv/bin/pytest tests/integration/test_agent_worker_integration.py -q --tb=short` | 65 passed |
| `.venv/bin/pytest tests/unit/test_offline_custody_controls.py -q --tb=short` | 7 passed |
| `.venv/bin/pytest tests/unit/test_mutation_classifier.py -q --tb=short` | 17 passed |
| `.venv/bin/pytest tests/unit/test_agent_worker_doctor.py -q --tb=short` | 63 passed |
| `.venv/bin/pytest tests/unit/test_ec1_contract.py -q --tb=short` | 25 passed |
| `.venv/bin/pytest tests/test_assurance_case.py -q --tb=short` | 8 passed |
| `.venv/bin/pytest tests/test_inventory.py -q --tb=short` | 11 passed, 2 subtests |
| `.venv/bin/pytest tests/test_release_manifest.py -q --tb=short` | 15 passed |
| `.venv/bin/pytest tests/test_model_registry_contract.py -q --tb=short` | 28 passed |
| `.venv/bin/pytest tests/test_observability_as_code.py -q --tb=short` | 30 passed |
| `.venv/bin/pytest tests/test_scheduling_contract.py -q --tb=short` | 10 passed |
| `.venv/bin/python -O tools/ec1/qualify.py` | 17 mapped requests and canonical vectors passed |
| `.venv/bin/python -O tools/ec1/manifest.py --check` | Passed |
| `node --experimental-strip-types tools/ec1/canonical.ts tools/ec1/vectors.json tools/ec1/receipt-vector.json` | 5 vectors and receipt signature passed |
| `timeout 900 .venv/bin/ansible-lint .` | Passed, 969 files |
| `timeout 300 .venv/bin/yamllint .` | Passed |
| `promtool check rules observability/prometheus/rules/aihost.rules.yml` | Passed, 82 rules |
| `promtool test rules observability/prometheus/tests/aihost.rules.test.yml` | Passed |
| `.venv/bin/python scripts/system_spec.py validate` and `diff-inventory` | Passed |
| `ansible-playbook --syntax-check` for the 21 Makefile playbooks | Passed |
| `.venv/bin/python scripts/assurance_case.py validate` and `verify` | Passed consistency checks, 10/16 VERIFIED |
| `.venv/bin/python scripts/verify-release-manifest.py` | Failed, tracker 10/16 |

The signed bundle and release pin verified with the commands in the EPQ
investigation. The release, public anchor and system specification are
byte-for-byte unchanged from the initial checkout. See
`epq-20261228-investigation.md` for release identity, digests, changed
records, preserved history and remaining independent evidence requirements.

## Contract and remaining gates

The EC-1 proposal is `sha256:2d26fa4823eba15daba3852cde0f725f3a7d8ee9414e89872051405074e7aa0a`.
The complete inventory is `tools/ec1/contract-manifest.json`, with schemas
under `schemas/ec1/` and fixtures under `schemas/ec1/fixtures/`.
`ew01-ec1-disposition.md` records the Nexus findings and corrections.
Specification and fixture qualification does not establish provider runtime
behavior. Nexus must independently verify identical bytes and explicitly
agree before interoperability is enabled.

Hosted checks must pass on the final commit. The latest observed fast and
quality jobs failed during pinned Galaxy installation with HTTP 503, after
bounded retries. No dependency verification was bypassed. Full local lint
passed, but hosted lint and the subsequent EPQ gate were not established.
Independent exact-head review is pending. GitHub reported no main branch
protection or rulesets, so exclusive operator control of signing-authority
paths requires external enforcement. CODEOWNERS proposes owner review and
does not itself enforce it. No release, deployment, key rotation or live
qualification was performed.

The proposal digest is the canonical digest of the manifest body with its
`digest` member omitted. The SHA-256 of the complete manifest file bytes is
`8b187f0f7be4e7d84912bd130f2f8fadbbd4f1f10178cfdc0f28974c856d3d51`.
Both values must be checked when comparing the proposed revision.
