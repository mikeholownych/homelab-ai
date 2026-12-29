# EW-01 & EC-1 Evidence Ledger

Branch: `feat/ew01-ec1-acceptance-remediation`
Baseline commit: `0cfdbb67`
PR: https://github.com/mikeholownych/homelab-ai/pull/68

## Current qualification status

The historical matrix below records the initial assessment and is retained for
traceability. Controller-side validation, manifest generation and the independent
critical mutation CI job are implemented. Current qualification is bound to the
exact tested revision and its structured reports. Provider/consumer agreement,
independent approval and release authorization remain separate gates. EPQ
authorization remains at 10/16.

## Historical conformance assessment: NOT ESTABLISHED

**CRITICAL: The permanent mutation testing requirement in AGENTS.md section 10 requires 100% detection of designated safety-critical mutations. The current implementation has SURVIVING mutations and NO permanent mutation testing CI gate.**

## Findings Matrix

### Section A: EW-01 Enforcement Defects

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EW-02.1 | Full controller-side JSON Schema validation | NOT VERIFIED | Schema validation script exists on worker but controller-side execution not integrated into role tasks |
| EW-02.2 | Controller freshness accepts `fresh == true` | VERIFIED | `roles/agent_worker/tasks/main.yml` checks `fresh == true` |
| EW-02.3 | Invocation identity generated/bound by controller | VERIFIED | `agent_worker_invocation_id` generated on controller via `lookup('pipe', 'date +%s')` |
| EW-02.4 | Remote diagnostics use role-relative schema path | VERIFIED | `agent_worker_doctor_schema: "{{ role_path }}/../../schemas/worker-doctor.schema.json"` |
| EW-02.5 | Execution workers separated from ai_hosts | VERIFIED | `agent_execution` is top-level child, not under `ai_hosts` |
| EW-02.6 | Enrollment contract requires lab environment | VERIFIED | `node_metadata.environment == 'lab'` required |
| EW-02.7 | SSH version verification uses `ssh -V` | VERIFIED | `TOOL_VERSION_FLAGS` maps ssh to `-V` |
| EW-02.8 | Distinct acceptance outcomes | VERIFIED | Exit codes 0/1/2/3 properly distinguished |
| EW-02.9 | Check-mode skips doctor execution | VERIFIED | `not ansible_check_mode` guards doctor tasks |
| EW-02.10 | Identity/hostname/worker separately verified | VERIFIED | `observed.hostname == agent_worker_expected_hostname` checked |

### Section B: EC-1 Canonical Encoding (Section 4)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EC-04.1 | Canonical digest vectors | NEEDS FIX | Previous digests for `{"a":1,"b":2}` and `{"b":2,"a":1}` were IDENTICAL - equivalent objects must produce IDENTICAL digests under canonical ordering |
| EC-04.2 | RFC 8785 compliance claim | OPEN | Doc claims RFC 8785 but no executable canonical encoding implementation exists |
| EC-04.3 | Reproducible cross-language test vectors | OPEN | Only 3 vectors, missing Unicode, object ordering, escaping, numbers, invalid input, duplicate keys |

### Section C: EC-1 Schemas (Section 5)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EC-05.1 | Lost-submit-reply fixture missing fields | VERIFIED | Added `message_id`, `timestamp`, `request_digest` |
| EC-05.2 | Submit response schema rejects valid `job_id` | VERIFIED | Changed `base_response` `additionalProperties` to `true` |
| EC-05.3 | Schema composition issues | VERIFIED | Same fix as EC-05.2 |
| EC-05.4 | Missing valid/invalid examples | VERIFIED | 14 fixtures exist |
| EC-05.5 | Missing wire representations for security fields | VERIFIED | `read_only`, `candidate_manifest`, `limits` present |

### Section D: EC-1 Executable Conformance (Section 6)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| EC-06.1 | Deterministic conformance harness | NOT VERIFIED | `scripts/mutation_test.py` exists but is NOT an EC-1 conformance harness - it's an EW-01 mutation harness |
| EC-06.2 | Harness detects intentional defects | PARTIAL | 4/6 critical mutations killed, 2 survived (EW-02.1, EW-02.2) |
| EC-06.3 | Reproducible contract/fixture manifest digest | OPEN | Contract digest described but not implemented/generated |

### Section E: Test Audit (Section 3)

| Req ID | Requirement | Status | Details |
|--------|-------------|--------|---------|
| T-01 | Source-string assertions replaced | VERIFIED | No source-string greps in integration tests |
| T-02 | Accept-either-outcome checks replaced | VERIFIED | Specific return codes asserted |
| T-03 | Absence-of-error assertions replaced | VERIFIED | Positive assertions used |
| T-04 | Unrelated gate pass assertions replaced | VERIFIED | Dedicated tests for each scenario |
| T-05 | Developer hostname/OS dependency removed | VERIFIED | Tests use inventory hostname |
| T-06 | Shared controller filesystem dependency removed | VERIFIED | All paths under /tmp/opencode |
| T-07 | Check-mode successful completion asserted | VERIFIED | Asserts returncode == 0 |
| T-08 | Privileged localhost mutations avoided | VERIFIED | Isolated temp paths |

### Section F: Independent Review (Section 7)

| Req ID | Requirement | Status |
|--------|-------------|--------|
| IR-01 | Independent code review | NOT ESTABLISHED |
| IR-02 | Independent security review | NOT ESTABLISHED |
| IR-03 | Independent test-integrity review | NOT ESTABLISHED |
| IR-04 | Independent protocol semantics review | NOT ESTABLISHED |

---

## Work Package Status

| Work Package | Title | Status |
|--------------|-------|--------|
| EWR3-01 | Mutation harness isolation | NOT STARTED |
| EWR3-02 | Restoration and baseline verification | NOT STARTED |
| EWR3-03 | Mutation detection classification | NOT STARTED |
| EWR3-04 | Controller-side validation | NOT STARTED |
| EWR3-05 | Replace disconnected tests | NOT STARTED |
| EWR3-06 | EC-1 correction | NOT STARTED |
| EWR3-08 | CI mutation enforcement | NOT STARTED |
| EWR3-09 | Git/PR reconciliation | NOT STARTED |
| EWR3-09 | Independent acceptance | NOT ESTABLISHED |
