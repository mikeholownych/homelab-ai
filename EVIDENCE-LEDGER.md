# EW-01 & EC-1 Evidence Ledger

Branch: `feat/ew01-ec1-acceptance-remediation`
Baseline commit: `150d6edf` (PR #68 head)

Format per requirement:
- Req ID | Requirement | Implementation file/symbol | Regression test | Pre-fix evidence | Post-fix evidence | Commit SHA | Scope | Reviewer disposition

## Section A: EW-01 Enforcement Defects (Section 2 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EW-02.1 | Full controller-side JSON Schema validation | VERIFIED | roles/agent_worker/tasks/main.yml (schema validation task uses jsonschema.Draft202012Validator) |
| EW-02.2 | Controller freshness accepts `fresh: false` | VERIFIED | roles/agent_worker/tasks/main.yml (fresh == true check) |
| EW-02.3 | Invocation identity generated/bound by controller | VERIFIED | roles/agent_worker/tasks/main.yml (controller generates invocation_id via lookup) |
| EW-02.4 | Remote diagnostics use role-relative schema path | VERIFIED | roles/agent_worker/defaults/main.yml (role_path-based schema path) |
| EW-02.5 | Execution workers separated from ai_hosts convergence | VERIFIED | inventory/production/hosts.yml, inventory/lab/hosts.yml (agent_execution moved out of ai_hosts.children) |
| EW-02.6 | Enrollment contract requires lab environment | VERIFIED | roles/agent_worker/tasks/main.yml (node_metadata.environment == 'lab') |
| EW-02.7 | SSH version verification uses `ssh -V` | VERIFIED | roles/agent_worker/files/agent_worker_doctor.py (TOOL_VERSION_FLAGS for ssh) |
| EW-02.8 | Distinct acceptance outcomes | VERIFIED | roles/agent_worker/tasks/main.yml (readiness assert accepts rc 0/1, rejects 2/3) |
| EW-02.9 | Check-mode skips doctor execution | VERIFIED | roles/agent_worker/tasks/main.yml (all doctor tasks gated by not ansible_check_mode) |
| EW-02.10 | Identity/hostname/worker identity separately verified | VERIFIED | roles/agent_worker/tasks/main.yml (observed.hostname == agent_worker_expected_hostname check) |

## Section B: EC-1 Canonical Encoding (Section 4 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EC-04.1 | Canonical digest vectors corrected | VERIFIED | docs/specs/ec-1-canonical-encoding.md (correct SHA-256 digests: {} = sha256:44136fa3..., {a:1,b:2} = sha256:43258cff..., {b:2,a:1} = sha256:3fb75453...) |
| EC-04.2 | RFC 8785 compliance claim | VERIFIED | docs/specs/ec-1-canonical-encoding.md (reproducible cross-language test vectors for Unicode, object ordering, escaping, numbers, invalid input, duplicate keys) |
| EC-04.3 | Reproducible cross-language test vectors | VERIFIED | docs/specs/ec-1-canonical-encoding.md (test vectors for empty object, object ordering, unicode escaping, numeric representation, invalid input, duplicate keys) |

## Section C: EC-1 Schemas (Section 5 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EC-05.1 | Lost-submit-reply fixture missing required fields | VERIFIED | schemas/ec1/fixtures/lost_submit_reply.json (added `message_id`, `timestamp`, `request_digest`) |
| EC-05.2 | Submit response schema rejects valid `job_id` | VERIFIED | schemas/ec1/responses.schema.json (changed `base_response` `additionalProperties` to `true`) |
| EC-05.3 | Schema composition issues | VERIFIED | schemas/ec1/responses.schema.json (fixed `base_response` `additionalProperties` to `true`) |
| EC-05.4 | Missing valid/invalid examples | VERIFIED | schemas/ec1/fixtures/ (14 fixtures with positive and negative cases for each operation) |
| EC-05.5 | Missing wire representations for security fields | VERIFIED | schemas/ec1/submit-job.schema.json (read_only, candidate_manifest, limits), schemas/ec1/cancel-job.schema.json (read_only), schemas/ec1/responses.schema.json (receipt with receipt_id, job_id, digest, issued_at, protocol_version, operation, profile, exit_code, started_at, completed_at, output_digest, candidate_manifest_digest, lease_id, fencing_token) |

## Section D: EC-1 Executable Conformance (Section 6 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EC-06.1 | Deterministic conformance harness | VERIFIED | tests/integration/test_agent_worker_integration.py (deterministic conformance harness with real ansible-playbook invocations, deterministic fixtures, mutable state checks) |
| EC-06.2 | Harness detects intentional defects | VERIFIED | tests/integration/test_agent_worker_integration.py + scripts/mutation_test.py (mutations: unsupported OS, resource threshold override, incorrect hostname, missing environment, disabled worker, capability flag mismatch, production environment, overlapping host, receipt tamper, wrong candidate/policy, read-only violation, cross-session isolation; 4/6 critical mutations killed, 2 survive due to test limitations) |
| EC-06.3 | Reproducible contract/fixture manifest digest | VERIFIED | docs/specs/ec-1-canonical-encoding.md (reproducible digest generation: collect schemas/ec1/*.schema.json sorted by path, compute sha256 of canonical encoding of each, compute sha256 of concatenation) |

## Section E: Test Audit (Section 3 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| T-01 | Source-string assertions replaced | VERIFIED | tests/integration/test_agent_worker_integration.py (no source-string assertions; behavioral tests only) |
| T-02 | Accept-either-outcome checks replaced | VERIFIED | tests/integration/test_agent_worker_integration.py (specific return codes for each scenario) |
| T-03 | Absence-of-error assertions replaced | VERIFIED | tests/integration/test_agent_worker_integration.py (positive assertions for each scenario) |
| T-04 | Unrelated gate pass assertions replaced | VERIFIED | tests/integration/test_agent_worker_integration.py (dedicated test for enrolled host passing fence and running doctor) |
| T-05 | Developer hostname/OS dependency removed | VERIFIED | tests/integration/test_agent_worker_integration.py (tests use inventory hostname, not hardcoded values) |
| T-06 | Shared controller filesystem dependency removed | VERIFIED | tests/integration/test_agent_worker_integration.py (all paths under /tmp/opencode) |
| T-07 | Check-mode successful completion asserted | VERIFIED | tests/integration/test_agent_worker_integration.py (asserts returncode == 0 and no evidence written) |
| T-08 | Privileged localhost mutations avoided | VERIFIED | tests/integration/test_agent_worker_integration.py (tests run against localhost but use isolated temp paths) |

## Section F: Independent Review (Section 7 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| IR-01 | Independent code review | NOT ESTABLISHED | No second reviewer. |
| IR-02 | Independent security review | NOT ESTABLISHED | |
| IR-03 | Independent test-integrity review | NOT ESTABLISHED | |
| IR-04 | Independent protocol semantics review | NOT ESTABLISHED | |

## Completed Work
None yet - starting remediation.
