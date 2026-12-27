# EW-01 & EC-1 Evidence Ledger

Branch: `feat/ew01-ec1-acceptance-remediation`
Baseline commit: `150d6edf` (PR #68 head)

Format per requirement:
- Req ID | Requirement | Implementation file/symbol | Regression test | Pre-fix evidence | Post-fix evidence | Commit SHA | Scope | Reviewer disposition

## Section A: EW-01 Enforcement Defects (Section 2 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EW-02.1 | Full controller-side JSON Schema validation | OPEN | Role only checks schema_version, worker_id, invocation_id, fresh-defined. No full schema validation. |
| EW-02.2 | Controller freshness accepts `fresh: false` | OPEN | Role checks `fresh is defined` but not `fresh == true`. |
| EW-02.3 | Invocation identity not generated/bound by controller | OPEN | Doctor auto-generates invocation_id; controller does not generate/verify independently. |
| EW-02.4 | Remote diagnostics depend on controller-side repo paths | OPEN | `agent_worker_doctor_schema: "{{ playbook_dir }}/../schemas/worker-doctor.schema.json"`. |
| EW-02.5 | Execution workers beneath `ai_hosts` convergence hierarchy | OPEN | Need to verify site.yml/baseline.yml etc. don't converge agent_execution hosts via inference playbooks. |
| EW-02.6 | Enrollment contract permits production environment | OPEN | `node_metadata.environment | default('') in ['lab', 'production']` allows production. |
| EW-02.7 | SSH version verification uses `ssh --version` | OPEN | Doctor runs `[path, "--version"]` for ssh; `ssh --version` returns rc=255 usage. |
| EW-02.8 | Distinct acceptance outcomes for negative/stale/malformed | PARTIAL | Exit codes 0/1/2/3 exist but role only accepts rc 0 or 1; rc=2/3 treated as failure but not distinguished. |
| EW-02.9 | Check-mode consumes stale report | OPEN | Need to verify check-mode doesn't read stale report. |
| EW-02.10 | Identity/hostname/worker identity separately verified | OPEN | Need separate verification of execution identity vs expected hostname vs authenticated worker identity. |

## Section B: EC-1 Canonical Encoding (Section 4 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EC-04.1 | Canonical digest vectors incorrect | CONFIRMED | `{}` digest claimed `e3b0c442...` (that's empty string SHA-256, not `{}`). `{"a":1,"b":2}` claimed `43258cff...` needs verification. |
| EC-04.2 | RFC 8785 compliance claim | OPEN | Doc claims JCS/RFC 8785 but no implementation or cross-language test vectors. |
| EC-04.3 | Reproducible cross-language test vectors | OPEN | Only 3 vectors, missing Unicode, object ordering, escaping, numbers, invalid input, duplicate keys. |

## Section C: EC-1 Schemas (Section 5 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EC-05.1 | Lost-submit-reply fixture missing required fields | CONFIRMED | Request lacks `message_id`, `timestamp`, `request_digest`. |
| EC-05.2 | Submit response schema rejects valid `job_id` | CONFIRMED | `base_response` has `additionalProperties: false`, `submit_response` allOf adds `job_id` but base doesn't allow it. |
| EC-05.3 | Schema composition issues | OPEN | allOf with base_response that forbids derived properties. |
| EC-05.4 | Missing valid/invalid examples | OPEN | No complete valid/invalid examples per operation. |
| EC-05.5 | Missing wire representations for security fields | OPEN | read-only posture, normalized arguments, policy, candidate, tenancy, resource limits, lease identity. |

## Section D: EC-1 Executable Conformance (Section 6 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EC-06.1 | Deterministic conformance harness | OPEN | No harness exists; fixtures just return expected responses. |
| EC-06.2 | Harness detects intentional defects | OPEN | No defect-injection testing. |
| EC-06.3 | Reproducible contract/fixture manifest digest | OPEN | Contract digest described but not implemented/generated. |

## Section E: Test Audit (Section 3 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| T-01 | Source-string assertions replaced | OPEN | `test_schema_validation_is_part_of_role` asserts strings in source. |
| T-02 | Accept-either-outcome checks replaced | OPEN | Several tests accept `returncode in (0, 1)`. |
| T-03 | Absence-of-error assertions replaced | OPEN | Several tests only check absence of errors. |
| T-04 | Unrelated gate pass assertions replaced | OPEN | Tests pass because fence rejects first, not because doctor works. |
| T-05 | Developer hostname/OS dependency removed | OPEN | Tests use `localhost`, real OS. |
| T-06 | Shared controller filesystem dependency removed | OPEN | Tests use shared paths. |
| T-07 | Check-mode successful completion asserted | OPEN | Test doesn't assert successful check-mode completion. |
| T-08 | Privileged localhost mutations avoided | OPEN | Tests run against localhost with real paths. |

## Section F: Independent Review (Section 7 of task)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| IR-01 | Independent code review | NOT ESTABLISHED | No second reviewer. |
| IR-02 | Independent security review | NOT ESTABLISHED | |
| IR-03 | Independent test-integrity review | NOT ESTABLISHED | |
| IR-04 | Independent protocol semantics review | NOT ESTABLISHED | |

## Completed Work
None yet - starting remediation.
