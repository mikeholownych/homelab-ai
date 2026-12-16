# B20 Benchmark integrity

## D042 single-host duration

docs/GATEWAY-SINGLE-HOST-QUALIFICATION.md:20 caps the mixed workload at 500 requests. evaluations/qualify_single_host.py:266,284,313–314 previously accepted durations whose minimum completion count exceeded this budget. The XERJ query for benchmark abort latency returned unrelated runtime code. Local source governs the boundary. Preserve the existing duration // 6 gate and 900-second default. Reject impossible soak durations before stdin, probe startup or output creation. Keep 3,005 seconds admissible and reject 3,006. Check direct soak entry independently. Use offline doubles only.

Three checks failed before the change. tests/test_single_host_qualification.py:183–211 exercises both entry points. evaluations/qualify_single_host.py:27–36,241,277,295,330 shares the budget and minimum count. All 36 targeted tests passed offline.

## D049–054 capability and validity checks

scripts/validate_contract.py:335–396 must reject interrupted successes and VALID runs with failure reasons, matching roles/benchmarking/files/run_benchmark.py:922–941. Apply the same invariant to standalone validity documents. evaluations/capability_mix/orchestration_probe.py:36–67,129–145 must validate the calculator call and requested expression before providing the fixture result, require the exact integer answer and a nonblank text stopping rule per research/capability-mix/orchestration-probe.md:6–13 and prompts/orch_tools.json. XERJ ahb07drain82173 located _describe_alias, checked at orchestrator_runtime/runtime.py:988–999. Compare effective alias budget and mode to the declared policy before and after evaluations/cais/run_qualification.py:96–148. No live calls or held-out tasks.

Six new cases failed before their corresponding changes. All 11 cases in tests/test_capability_mix_research_contract.py passed offline. scripts/validate_contract.py:335–354,504 rejects contradictory classification. evaluations/capability_mix/orchestration_probe.py:46–90,152 checks argument tokens, integer-only answers and stopping rules. The mock dispatch test verifies that splitting a number cannot trigger fixture delivery. evaluations/cais/run_qualification.py:87–100,112,160 compares the gateway's effective budget (worker cap limited by positive policy budget) and mode at both observations. Changes entirely between observations remain unobservable.

### Physical sampling and dispatch

D055–059, D108, D111, D180, D182–183 cover
`roles/benchmarking/files/run_benchmark.py:324–377,1230–1242,1646–1767,1934–1955`.
Require all expected cards before dispatch and latch loss or overheating.
Keep the peak and preserve timestamped samples and attempted requests in JSONL.
Only observed GPU and RAM values may qualify under
`schemas/benchmark.schema.json:838–866`. Leave unknown prompt throughput unavailable.
Stop issuing requests on abort, retain in-flight results and exception identities,
and invalidate mixed outcomes.

Local verification in `tests/test_benchmark_remediation.py` initially reproduced six
failures. All 40 tests passed after implementation and the mid-run abort check.
RAM uses peak MemTotal minus MemAvailable in GiB. Tests use mocked devices.

For scoped reference misses use the [bounded XERJ procedure](../../operations/xerj-reference-search.md).

### Completion evidence

D060–062, D109–110, D113–115 and D186–191 cover
`roles/benchmarking/files/run_benchmark.py:480–640,1060–1096,1345–1371,1666–1669,1796–1801`.
Require terminal stream evidence, preserve attempt metadata and count direct
and wrapped timeouts. Measure llama.cpp TTFT at first content arrival.
Use response_received for transport-only passes per
`schemas/benchmark.schema.json:374–401,821–831`. With sentinel enabled,
tokenize and hash the exact submitted prompt and require a matching prefix
on every measured response. XERJ validation index abstained on correctness
sentinel, so the current source and schema govern these checks.

Eight checks failed before implementation. All 48 targeted tests in
`tests/test_benchmark_remediation.py` passed after the changes, including
a simulated llama.cpp stream through the real runner and measured counts.
No live provider was exercised. llama.cpp now requires streaming completion
events with a terminal stop and server token timings.

### Execution boundaries

D112 and D181 apply to `roles/benchmarking/files/run_benchmark.py:812–850,1677–1685,1731–1771`.
Compare service invocation, restart counter, boot, container, active state,
served models and GPU topology at both ends of execution. Reject missing
service observations and changed bindings. Cap each request at the remaining
monotonic execution budget. On expiry retain completed work, count started
unfinished attempts as timed out and prevent late writes or dispatch.
Setup and final evidence collection are outside the request window.
XERJ returned no match for systemd_invocation_id deadline in the validation index.

Nine regression cases failed before their respective changes. All 58
targeted cases passed offline. The 150 ms window test holds a worker until
after the report returns and confirms that late completion cannot modify
the evidence. Expiry bounds client dispatch and waiting. An already-issued
remote operation may continue until the provider closes it. Snapshot
comparisons cannot identify transient changes reverted between observations
without a persistent counter or invocation change.

### D063 watchdog exit status

In `scripts/worker_watchdog.py:221–228`, a completed single cycle must exit
zero and an exception must exit one after emitting only the exception type.
Continuous operation must still wait the configured interval and retry.
Exercise main with a temporary token and mocked gateway, cycle and sleep.
The scoped XERJ validation index returned no watchdog match.

The exception case returned zero before the fix. All 27 watchdog tests
passed after the change at `scripts/worker_watchdog.py:225–230`.
`tests/test_worker_watchdog.py:431–469` covers one-shot and retry behavior.

### D104–107 contract validation

Preserve the conflict checks at `scripts/validate_contract.py:335–374`.
Physical PASS must bind the expected model to the served list and the
declared model and workload, consistent with
`roles/benchmarking/files/run_benchmark.py:837–859`. Failed runs may
report mismatches. Durable evidence must use the same per-host recap
summation as manifests at `scripts/validate_contract.py:205–275`.
The validation XERJ index abstained on validate_benchmark_payload.
Isolate test writes from existing files under evidence/.

D104 and D105 passed before changes. Four model conflicts and seven recap
discrepancies reproduced D106 and D107. All 20 tests and 13 subtests in
`tests/test_contract_validation.py` passed with the shared recap check and
physical PASS binding. The tests write temporary payloads in isolated directories.

### D184–185 scheduled indexes and catalog sizing

At `roles/benchmarking/tasks/main.yml:125–130,145–162` bind each scheduled
index entry to that profile's actual --output path, preserving order and
discarding previous schedules. Exercise both modes with rendered arguments.
At `filter_plugins/aihost_validators.py:207–249,280–296` require finite positive
device capacity and variant size, finite non-negative reserve, and integer
TP 1 or 2 or a null exclusion. Invalid inputs must never enter sizing math.
The XERJ validation index returned no catalog match.

All 12 new checks failed before implementation. All 26 tests in
`tests/test_benchmark_contract.py` passed after the changes. A localhost
Ansible fixture ran the final two role tasks with two simulated command
results. Default privilege escalation prevented the test user from reading
the first temporary file. With ANSIBLE_BECOME=false the emitted JSON matched
the ordered paths. No managed hosts were contacted.

### D054 profile parsing

An omitted alias policy defaults to an empty object. Reject an explicit non-object or unsupported mode before contacting the gateway, including falsy values. Match orchestrator_runtime/reasoning.py:38–40 and orchestrator_runtime/runtime.py:1009–1018 for mode and effective budget. XERJ ahb07drain82173 located the earlier _describe_alias definition at runtime.py:844.

### Concurrent physical abort evidence

For two active workers, an over-temperature sample or disappearance of one expected card must prevent either worker from starting a third request. Both started attempts must retain their IDs and results. Exercise the worker loop at roles/benchmarking/files/run_benchmark.py:1747–1806 with synchronized offline doubles. The scoped XERJ thermal search returned no matching passage.

### Terminal stream validation

D062, D110 and D187 require vLLM text to end with stop, length or a standalone DONE marker. Reject error events, invalid finish reasons, malformed frames and choices following a terminal choice even when DONE follows. Retain usage-only trailers. For llama.cpp reject explicit errors even alongside stop and timings. XERJ ahb07drain82173 found runtime telemetry at runtime.py:2346. Local orchestrator_runtime/stream_adapter.py:365–391 defines the terminal choice boundary.

### Physical success classification

D106 requires a physical benchmark to reject SIMULATED_PASS even if its model bindings match. Otherwise a physical card can avoid the PASS identity checks at scripts/validate_contract.py:396–414. The producer assigns this status to simulation at roles/benchmarking/files/run_benchmark.py:1359. Exercise the public validator with matching and mismatched models. The scoped XERJ lookup for validate_benchmark_payload returned no match.

### D106 physical evidence consistency

XERJ aihost-hrx-20261212 located scripts/validate_contract.py:335. The physical PASS checks at lines 398–417 must reject simulated correctness status, missing correctness checks (mode none), and simulated safety mode or runtime. Match roles/benchmarking/files/run_benchmark.py:1420–1440,1669–1670. Preserve physical sentinel and response_received checks.

tests/test_contract_validation.py:58–76 reproduced four false passes through the CLI. After scripts/validate_contract.py:405–413 enforced physical component values, both supported correctness modes passed and all four contradictions failed validation. The offline file passed 22 tests and 19 subtests.

On 6133646 the selection `-k 'empty_generations or soak_duration_checked or impossible_soak or malicious_case_exercises'` produced five failures and four passes.
D042 allowed 3006 and 3600 seconds through to credential loading and attempted monitor creation for 3006.
The current checkout passed all 59 tests with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_single_host_qualification.py -q --tb=short`.
The receipt replay used a simulated clock and two local responses. No live soak ran.

## D049–D054 contract replay

Check interruption and explicit failures independently on complete benchmark
cards and standalone validity records. Reject malformed reasoning limits and
worker budgets before reading credentials or observing serving state. Check
the effective budget and mode both before and after qualification.

Against 6133646, `-k 'benchmark or calculator or stopping_rule or reasoning_drift'`
failed 12 tests and passed the consistent control. Six contradictory reports
were accepted, three scoring cases received full marks and three drift cases
reached bundle construction. The added malformed budget test separately failed
on the working tree when the runner tried to read the absent credential file.
After moving budget validation before token loading, all 20 tests passed with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_capability_mix_research_contract.py -q --tb=short`.
Serving observations were mocked.

## Benchmark runner evidence replay

The real-mode CLI must write readable raw telemetry containing the sampled
temperature and memory alongside its report. Verify measurement provenance,
transport-only correctness, partial failure classification, exception metadata,
sensor loss, peak retention and marker placement independently.

The 6133646 runner failed all 29 selected cases in tests/test_benchmark_remediation.py
(`-k 'cli_persists or real_benchmark_report or peak_and_sensor or mixed_failures or abort_during or stream_needs or marker_must or transport_timeout or llama_time or mixed_sentinel or llama_only or identity_drift or execution_deadline or concurrent_abort'`).
The CLI wrote zero telemetry rows. It reported 62°C for a 77°C fixture.
The buffered llama.cpp path returned 400 ms instead of 50 ms and omitted
sample_class. The submitted marker instruction was absent from tokenization.
The current checkout passed all 84 tests with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_benchmark_remediation.py -q --tb=short`.
These are local fixture checks, including the real-mode CLI with mocked devices
and request execution. No physical benchmark was performed.

## D104–D107 CLI acceptance

Start with accepted physical benchmark and durable evidence documents. A single
contradictory field must cause exit 1 and identify the violated invariant.
Exercise the failed host counter with zero reported aggregate failures.

On 6133646, all four cases selected by `-k cli_rejects` failed because the CLI
returned 0 for both the control and the contradictory document. In the current
checkout `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_contract_validation.py -q --tb=short`
passed 26 tests and 17 subtests. The CLI accepted all controls, rejected all four
mutations with exit 1 and reported the expected field or invariant.

## D184 and D185 isolation

A fresh scheduled run must index the exact profile outputs in order. A repeat
must discard stale output paths. In a mixed catalog, an invalid variant must
neither participate in sizing nor hide a valid oversized sibling. An exact fit
including the reserve must remain eligible without an excess warning.

On 6133646, `-k 'scheduled_index or invalid_catalog or catalog_sizing'` failed
16 cases and passed four. The fresh simulated index omitted benchmarks/simulated,
repeat runs retained stale paths and a false tensor-parallel value caused division
by zero. The current checkout passed all 34 cases with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_benchmark_contract.py -q --tb=short`.
The schedule tests rendered both modes and executed only simulated schedules
in temporary directories. No installed scheduler was verified.

## D184 Ansible execution

Run the actual split tasks twice on localhost with simulated inputs and
temporary evidence. Reverse the profile order on repeat and check both
published indexes against the files and profile names on disk.

XERJ ahb07drain82173 had no scheduled profile match. The regression at
tests/test_benchmark_contract.py:333 runs roles/benchmarking/tasks/main.yml:58–169
through ansible-playbook. Extra variables pin simulated mode, the checkout
harness and temporary evidence above vars_files precedence. Both indexes
matched. All 35 tests passed with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_benchmark_contract.py -q --tb=short`.
On both T5820 and MS-S1, systemctl show reported LoadState=not-found and
ActiveState=inactive for aihost-benchmark.timer and aihost-benchmark.service,
consistent with roles/scheduled_ansible/defaults/main.yml:5 and
roles/scheduled_ansible/tasks/main.yml:24–45. No physical run or timer activation.

## Installed benchmark runner

The 40 B20 entries comprise D042, D049–063, D104–115 and D180–191.
The runner subset is D055–062, D108–115, D180–183 and D186–191.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_benchmark_remediation.py -q --tb=short`
passed all 84 local tests. Source last changed at 09a4c50.
On MS-S1 the installed runner had SHA-256 prefix cda3dad977ad.
A scoped Ansible copy with backup and Python --help validation applied
the installation and checksum requirements of roles/benchmarking/tasks/main.yml:2–27.
Five tasks succeeded, one changed. Installed mode was 0755 and SHA-256 was
d3366e7c59f176eddfecb4a49d9f8c841b943877b974d1c654c57b06f11d028d.
The backup suffix was .2773592.2026-12-15@16:24:35~.
T5820 correctly lacked the runner per inventory/production/host_vars/ai-5820-01.yml:359
and roles/inference_origin/defaults/main.yml:15. The development workstation
has a different copy (0f68c647d653) outside the production host group.
No physical workload was started.

### D042 direct duration validation

Direct calls must enforce the CLI integer contract before division and monitor creation. Reject infinity, NaN and fractional values above 3005 even when floor division would leave the apparent count within budget. XERJ ahb07drain82173 had no minimum_completions hit. See evaluations/qualify_single_host.py:31–36,270–271,351 and docs/GATEWAY-SINGLE-HOST-QUALIFICATION.md:20.

### D051–053 unambiguous completion evidence

At evaluations/capability_mix/orchestration_probe.py:37–90,150–168 require one
assistant choice without error, refusal or truncation. A final answer cannot
also request another tool. Duplicate JSON fields invalidate calculator arguments
before fixture delivery and invalidate routing decisions before scoring.
Retain omitted finish metadata for existing fixtures. For D054 the XERJ
_describe_alias lookup resolves locally at orchestrator_runtime/runtime.py:1043.

### D062, D110, D187 and D191 stream evidence

XERJ scoped lookup for stream_vllm_completion returned no hits. Local
roles/benchmarking/files/run_benchmark.py:484–514,675–706 must reject duplicate
stream fields and malformed llama timing metadata as INVALID_RESPONSE with
attempt identity intact. Require positive integer counts and finite positive
timings. An explicit invalid count cannot fall back to a second count.

### Runner replay and T5820 installation on 16 December

For D055–D062, D108–D115, D180–D183 and D186–D191, isolated archives ran
`python -m pytest tests/test_benchmark_remediation.py -q --tb=short -W error -vv`.
Controller 13a4a7a7 passed 84 and failed eight at lines 901 and 944
(one ambiguous vLLM event and seven llama terminal metric cases).
Proposed 70dbba2d passed all 92. The two runner blobs match the parent
and result of 54bf82b5 respectively.

Reconciliation was inactive. The T5820 benchmark capability was enabled
but /usr/local/libexec/local-ai-run-benchmark was absent. A temporary
Ansible play limited to ai-5820-01 with tag benchmark applied the install
and verification settings from roles/benchmarking/tasks/main.yml:1–28
with overwrite disabled and Python syntax validation. Four tasks passed,
one changed. The regular root:root 0755 file matched the tested runner
SHA-256 52ddac162bf5c068b296b98171feb7d897741d893c29909b90426634b09f3d8b.
No benchmark was launched. MS-S1 installation, deployed execution and
independent review remain open. The scheduled controller still uses the
earlier source. P620 is uncommissioned (inventory/production/hosts.yml:40–42).

### D049–D054 capability mix replay on 16 December

Ran `python -m pytest tests/test_capability_mix_research_contract.py -q --tb=short -W error -vv`
with current tests in isolated archives including scripts and runtime
dependencies. Both revisions passed the contradictory benchmark and valid
control cases at lines 62–80 and reasoning policy checks at lines 116–139
and 158–176. Controller 13a4a7a7 passed 20 of 28. Duplicate calculator
expressions received a fixture result, six ambiguous final answers earned
too much credit and a duplicate stop rule was accepted (lines 143–155,
180–200). Applying only 55737d12's evaluations/capability_mix/orchestration_probe.py
change to that archive passed all 28. Proposed 03ebf9a5 also passed all 28.
These checks used mocked responses. No live gateway, controller deployment
or independent review was involved.

### D104–D107 installed controller validator on 16 December

Both loaded reconciliation units reported the same working directory,
canary-13a4a7a7.release-o5tdqyfj. The 23 installed files comprising
scripts/__init__.py, scripts/validate_contract.py, schemas, schema fixtures
and tests/test_contract_validation.py matched SHA-256 values from 37f37e5c.
Git showed no changes to these inputs between 13a4a7a7 and 37f37e5c.

In that directory, with temporary HOME, bytecode writes disabled and
PYTHONPATH set to the release directory, ran
`.venv/bin/python -m pytest tests/test_contract_validation.py -q --tb=short -W error -p no:cacheprovider`.
All 26 tests and 17 subtests passed. Lines 39–82 invoke the CLI with
correctness failures, interruptions, model mismatch and hidden host failure.
Lines 83–149 verify physical versus simulated evidence and per-host counters.
No controller repin was needed for these files. This verifies the installed
validator on fixtures. Physical benchmark acceptance and review remain open.

### D184–D185 installed scheduling and catalog checks on 16 December

Both controller units selected canary-13a4a7a7.release-o5tdqyfj. Its
benchmark tasks, defaults, playbook, benchmark schema, catalog filter and
test file matched c29eeb9c byte for byte. Using the controller environment,
temporary HOME and each tree on its own PYTHONPATH, ran
`python -m pytest tests/test_benchmark_contract.py -q --tb=short -W error -p no:cacheprovider -vv`.
All 35 tests passed in each tree with no skips.

D184 covered fresh and repeated real and simulated output paths
(tests/test_benchmark_contract.py:235–286). Local Ansible ran the simulated
schedule twice in reverse profile order and checked both indexes and cards
(lines 333–371). D185 rejected invalid sizing inputs and preserved the
oversized valid sibling alongside invalid and exact-fit variants (lines
290–330). No production schedule ran. The controller runner still hashes
to d3366e7c59f1 versus 52ddac162bf5 in the proposed tree. These results
do not close the runner rollout or independent review.

### D042 isolated duration replay on 16 December

Both loaded controller units used the same release. Its qualify_single_host.py
matched 13a4a7a7 byte for byte. In an archive of that revision, current
tests/test_single_host_qualification.py with `-k soak` passed 17 and failed
18. At lines 258–264, 3005.5, infinity and NaN reached the mocked monitor
constructor. Applying only 78d6c059 to the evaluator passed all 11 duration
checks, including CLI rejection before credential loading and the completion
budget for every integer from 120 to 3005 seconds (lines 234–264,332–339).

The 15 remaining failures were generation checks at lines 479–509 (B21
D041). Applying 3308f81a as well reproduced the proposed evaluator exactly.
In the 85ad6a3f archive, `python -m pytest tests/test_single_host_qualification.py -q --tb=short -W error -vv`
passed all 80 cases. No live soak ran. Controller promotion and independent
review remain open.

### D063 worker watchdog exit behavior on 16 December

The loaded aihost-worker-watchdog.service points to snapshot.release-hglk042q
and is inactive and disabled as configured by playbooks/reconcile-controller.yml:14.
It is separate from aihost-watchdog.service. No service state changed.
A copy of its installed code passed the four current tests selected by
`-k 'once_exit or once_fails or continuous_watchdog'` at
tests/test_worker_watchdog.py:476–515,610–616. In a 52f30619 archive,
`python -m pytest tests/test_worker_watchdog.py -q --tb=short -W error -vv`
passed all 64 cases.

Separate Python subprocesses invoked scripts.worker_watchdog as __main__
with --once, a temporary token and mocked HTTP, without --apply. Both the
installed and proposed modules returned 0 with a dry-run record matching
the evidence file and 1 for either a cycle error or evidence append failure.
Only the exception type appeared on failure. Empty metrics produced no
record, so the append check used a synthetic 500-second stall and a directory
as the output path. The continuous retry check used a mocked clock.

All 40 B20 reports now have replay evidence. Controller promotion, remaining
runner rollout and independent review are separate outstanding checks.

### B20 and B21 controller backport checks on 16 December

Backport 1ee55e46 carries the benchmark runner and evaluation changes
from 3e286f55. Inventory and gateway packages matched 13a4a7a7. From
the backport worktree, using the primary checkout interpreter and the
backport on PYTHONPATH, separate targeted runs passed:

- `python -m pytest tests/test_benchmark_remediation.py -q --tb=short` (92)
- `python -m pytest tests/test_single_host_qualification.py -q --tb=short` (80)
- `python -m pytest tests/test_capability_mix_research_contract.py -q --tb=short` (28)

The last run covers the eight cases that failed against 13a4a7a7 in
D049–D054. Both proposed unit files passed systemd-analyze --user verify.
These are source and unit checks. Release receipt verification and
controller promotion remain separate.

### B20 installed runner and retirement correction on 16 December

The prior T5820 installation overlooked the explicit retirement setting at
inventory/production/host_vars/ai-5820-01.yml:359. The runner is listed in
roles/inference_origin/defaults/main.yml:14–15 and removed by
roles/inference_origin/tasks/main.yml:67–72. The scheduled T5820 run
2026-12-16T100349Z recorded 1ee55e46 in both non-simulated receipts,
Ansible exit 0, null recap and complete finalization at 10:10:14 UTC.
Afterward the first installed execution check failed on the missing file.
A separate stat confirmed the intended absence. No reinstall was attempted.

With reconciliation idle, a benchmark-only Ansible copy on MS-S1 replaced
the previous d3366e7c runner with backup enabled. Verification confirmed
root:root 0755 and SHA-256
52ddac162bf5c068b296b98171feb7d897741d893c29909b90426634b09f3d8b.
Unprivileged isolated Python loaded that file with real execution replaced
by a failing sentinel. Three invalid durations, infinite request timeout
and duplicate choices were rejected. The policy-aware check passed on
both hosts. No workload ran. Check the role entry points for potential
reinstallation on retired hosts before closing this finding.

### Additional B20 finding — retired benchmark role entry

Both site convergence and explicit benchmark execution must skip the
benchmarking role when inference_origin_retire_onhost_tools is true,
even if the host advertises benchmarking capability. An eligible host
with the retirement flag omitted must still enter both roles. Exercise
the actual include conditions with a local marker role and no workloads.

Both isolated entry cases failed before the guards at playbooks/site.yml:181–183
and playbooks/benchmark.yml:15. Afterward both passed, including the
MS-S1 positive controls. With the virtual environment on PATH,
`TMPDIR=/dev/shm .venv/bin/pytest tests/test_benchmark_contract.py -q --tb=short`
passed all 37 tests. Both playbooks passed yamllint. Controller promotion
and scheduled verification are separate.

### Retirement guard controller deployment on 16 December

Controller fc53f99e differs from 1ee55e46 only in both playbooks and
tests/test_benchmark_contract.py. The same 37 tests passed on this revision.
The pending gateway branch includes the guards at a166ba08. Snapshot
validation, public CA receipt comparison, binary comparison and systemd
verification passed. Ansible restored both previous units in a temporary
directory before rollout. With reconciliation and watchdog services idle
and both reconciliation locks held, Ansible installed both controller units.
Both loaded retirement-fc53f99e.release-bukx2l_4 and both timers remained
enabled and active. All seven backup and watchdog unit checksums matched.
No gateway or worker restart occurred. Scheduled execution of fc53f99e
and subsequent runner presence checks remain outstanding.

### MS-S1 scheduled receipt and runner verification on 16 December

Run 2026-12-16T103345Z used fc53f99e in both non-simulated receipts,
limited reconcile.yml to ai-ms-s1-max-01 and exited zero. Finalization
was complete with a null recap. Systemd reported success at 10:38:38 UTC.
`sha256sum --check SHA256SUMS` verified ansible-run.json, ansible.log and
manifest.json in the run directory. The log contained no benchmarking
role tasks. This run predates the a9144051 controller deployment.

The separate read-only Ansible check after the run confirmed the T5820
runner was absent. MS-S1 retained the root-owned 0755 runner with digest
52ddac162bf5c068b296b98171feb7d897741d893c29909b90426634b09f3d8b.
The five offline input checks above passed again on MS-S1. Neither host
changed. The scheduled receipt establishes controller execution only.

### Installed stream parser after a9144051 reconciliation on 16 December

After runs 2026-12-16T160510Z on T5820 and 2026-12-16T153506Z on MS-S1,
Ansible stat confirmed the runner remained absent on T5820 and root-owned
0755 with the same 52ddac16 digest on MS-S1. All five offline checks above
passed again. Ansible fetch copied the MS-S1 executable to a disposable
directory. It matched roles/benchmarking/files/run_benchmark.py at 470bc2ec
byte for byte. With isolated HOME and PYTHONPATH, the fetched executable
passed six synthetic stream cases from tests/test_benchmark_remediation.py:687,911–932.

`python -m pytest tests/test_benchmark_remediation.py -q --tb=short -k 'vllm_terminal_accepts_usage_trailer or vllm_choice_after_finish_is_invalid or llama_error_at_stop_is_invalid or stream_needs_terminal_event'`

The replay covered missing termination, usage trailers, late choices and
errors accompanying stop. No live workload or inference was requested.
