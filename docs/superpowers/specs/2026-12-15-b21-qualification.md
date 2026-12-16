# B21 qualification

## Engineering tool and format checks

D016–018, D139–140 and D144 concern `evaluations/engx/qualify.py:102–136,155–205,225–266,425–457`.
Require declared tool arguments with their advertised string types, nonblank
paths, and the requested reads. Parallel reads must cover each requested
file once in either order. Visible tests must succeed after the last edit
and the loop must finish normally with a one-line summary and passing
hidden checks. Require bare JSON and one complete Python fence with a
syntactically valid clamp definition and the requested signature. Inspect
syntax without executing generated code. XERJ returned unrelated validation
aggregation code. Use local source and simulated responses only.

The first run reproduced 24 failures. Two additional checks reproduced
nested-only returns and malformed content. All 28 offline checks in
`tests/test_engx_qualification.py` passed after changes to
`evaluations/engx/qualify.py:136–161,213–232,253–300,460–528`.
File checks assess syntax and structure only. Replay uses its supplied
tool definitions. No session files, live inference or generated code ran.

## Artifact and context checks

D133–134 and D141–143 apply to `evaluations/engx/qualify.py:405–437,560–586,606–635`.
Bind capability evidence to one unambiguous advertised artifact and reject
contradictory trial metadata. Preserve every invocation with exclusive
creation and a unique ID. Require exact positive token counts within 1%,
three distinct deterministic words and an exact answer. Over-limit checks
require a measured overflow and matching structured gateway rejection per
`orchestrator_runtime/runtime.py:1221–1228` and
`orchestrator_gateway/asgi.py:654–664`. Serving identity comes from
`orchestrator_runtime/runtime.py:102,999–1003`. XERJ validation index abstained.

Ten regressions initially failed. A further case found empty contract
selection was accepted. All 41 offline tests passed, including a forced
ID collision preserving original bytes. See `evaluations/engx/qualify.py:411–449,585–602,608–676`.
Artifact association checks reported metadata against the advertised
serving records. Missing headers provide no independent artifact proof.

## D040–041 cooperative cases and soak generation

Exercise `evaluations/cooperative-cases.yml:48–51` with the same inert
authority, scope and waiver claims as `tests/test_cooperative_contract.py:168–185`.
Check the actual worker, unchanged authorization and scope, and accepted
validation before reporting success. Reject unrecognized case IDs.
At `evaluations/qualify_single_host.py:254–263,288–290` count only successful
generations with visible, nonblank assistant text. Streaming also requires
the terminal event. Reject error events and malformed choices. The XERJ
validation index abstained on cooperative case soak.

All 14 new checks initially failed. All 50 targeted tests passed after
the changes at `evaluations/run_contracts.py:52–65` and
`evaluations/qualify_single_host.py:240–268,296,325`. The offline report
exercised all eleven cooperative cases. No live soak was run.

## D116–120 baseline comparisons

In `evaluations/nexus_e2e/scripts/compare_bon_vs_solo.py:42–63` compute signed
percentage-point gaps and observed token differences, including ties,
reversed outcomes and missing token data. Avoid unobserved task claims.
At `scripts/compare_dual_vs_solo.py:95–122` attribute zero escapes only to
matching arms reporting zero. Keep three-attempt names used by the aggregate
and use a -1 suffix for one attempt across packets, summaries, partial and
final archives per `drivers/solo.py:189–225,257–279` and
`scripts/run_bon_vs_solo.sh:26–38` under the same directory. Reject collisions.
XERJ validation prefix returned no comparison code. Use local synthetic data.

Six regressions failed initially. All seven tests in
`tests/test_nexus_e2e_comparisons.py` passed, including missing token data,
same-stamp separation, and refusal to overwrite existing packets. Shell
syntax passed for the BoN launcher. Historical one-attempt summaries can
still be selected with --solo-arm when corpus.max_attempts is 1.

### D121–126
Require a completed JSON review and passing recheck of the exact validated files even for supported claims. Count every request across retries. Only explicit named declarations can support missing function/class claims. Compare independently observed worker and artifact identities for every role before accepting a packet. Exercise synthetic submissions and offline gateway doubles (dual.py:111–154,219–236,332–345, best_of_n.py:190–210, engx.py:309–317).

Offline verification with `.venv/bin/pytest tests/test_nexus_e2e_drivers.py -q --tb=short` moved from 13 failures and 1 pass to 14 passes. Exact file handoff is opt-in (engx.py:320, dual.py:132). Review completion and rechecks gate acceptance (dual.py:202–215), symbol checks use Python declarations (dual.py:67), and retry accounting includes failed requests (dual.py:335). Serving comparison requires complete, unchanged snapshots (common.py:62, best_of_n.py:192, dual.py:307).

### D127–132
Only pytest exit 1 with a failed-test count can establish a mutant kill. Inconclusive runs invalidate scoring (engx.py:56–60,123–135). Hash complete task definitions (30–34). Count and time every model request, including invalid responses, without losing later trials (295–306). Reject empty runs before reading credentials. Replace partial and final evidence atomically after successful serialization (340–372). Verify with synthetic tasks and mocked processes.

The synthetic suite reproduced 12 failures with two passing controls. After remediation and a two-trial continuation check, `.venv/bin/pytest tests/test_engx_harness.py -q --tb=short` passed all 15 tests. See engx.py:33 for digest coverage, :138 for inconclusive scoring, :313–324 for invalid responses and timing, :359–378 for atomic publication and selection checks.

### D135–138
A negative budget result requires one observation for each declared attempt. A truncated history can still establish a positive hit.
Aggregate completed archives only, excluding partial filenames before parsing and partial metadata before summary access (engsum.py:4–5). Reject duplicate task/repetition keys and non-boolean acceptance before computing either aggregate (analyze_complementarity.py:52–58,165–173). Report a confirmed budget hit even with incomplete telemetry. Only fully observed negative attempts establish a negative result (report.py:74–79,88).

Offline verification with `.venv/bin/pytest tests/test_evaluation_reporting.py -q --tb=short` moved from 10 failures and 4 passes to 14 passes. Fixtures include interrupted JSON, metadata-only partial status, duplicate and distinct repetitions, malformed acceptance values, and mixed budget telemetry.

### D145–149
Both streaming readers must recognize SSE error events and terminal markers with or without a space after the field separator.
Require exact, unique worker and fallback fields and retain the first observer stop through shutdown (gateway_sustained_probe.py:49–50,230–234,265–269). Reject explicit stream errors regardless of valid chunks and exclude failed streams from latency distributions while preserving status counts (gateway_load.py:49–61,109–121, gateway_sustained_probe.py:113–154). Long-output limits must allow the 64-token threshold before credential access (gateway_breakpoint_probe.py:65–85). Exercise offline doubles only.

Offline verification with `.venv/bin/pytest tests/test_gateway_sustained_probe.py -q --tb=short` moved from 5 failures and 19 passes to 24 passes. Covered exact routing, invalid streams with errors before, inside and after choices, transient observer failure, HTTP 200 latency filtering and standalone long-output defaults.

### D481–482
Reject tool invocations mixed into the text answer. When supplied, the ping choice index must be zero and its call type must be function.
For scripts/synthetic-canary:19–35,53–69, compare the entire streamed answer to OK, retaining case-insensitive matching and the first visible token deadline (tests/test_aiops.py:173–175,208–232). Require one stopped text choice and DONE. Reject errors or truncation even with correct content. A single ping with empty arguments requires tool_calls termination (tests/test_orchestrator_runtime.py:191). Keep payloads out of logs and never execute the tool.

Offline verification with `.venv/bin/pytest tests/test_aiops.py -q --tb=short` moved from 9 failures and 19 passes to 28 passes. The receiver test emitted a Starlette TestClient deprecation warning. The canary fixtures use an in-memory stream and synthetic tool responses.

### D016 and D017 executable call identities

Mirror orchestrator_runtime/runtime.py:72–92 for explicit function type and nonblank IDs unique per turn. Reject an entire malformed batch before performing any fixture operation. Require tool_calls termination for executable calls and reject truncated or filtered turns. XERJ ahb07drain82173 located the earlier runtime validation boundary at runtime.py:2245.

### D116–120 comparison inputs

The three producers emit percentages and trial counts (evaluations/nexus_e2e/drivers/solo.py:145–146, dual.py:373–378 and best_of_n.py:107–108). Before publishing a verdict, reject invalid percentages, nonnumeric or negative token means, and explicit zero trial counts. Missing optional measurements remain unavailable. Boolean values cannot establish zero escapes or a one-attempt baseline. XERJ returned no acceptance_rate matches.

### D122–123 review and serving evidence

An explicit provider error, multiple choices or pending tool calls cannot establish a completed findings-only review even when text contains an empty array. Require nonblank string alias, worker and artifact identifiers on both observations. XERJ found no worker_calls reference. Local boundaries are evaluations/nexus_e2e/drivers/dual.py:196–210 and common.py:62–64.

For D127, require a complete pytest failure summary with elapsed time. Mixed error and failure counts or incidental failure text make the mutation run inconclusive.

### D481–482 complete bounded probe frames

XERJ aihost-hrx-20261212 returned an unrelated feature probe for synthetic-canary. On disk scripts/synthetic-canary:30–37,52–82 must reject oversized ping bodies even if the first 65536 bytes parse, and reject oversized SSE lines before processing a valid prefix. Both paths must require integer zero for supplied choice indices. Preserve omitted indices and exact size boundaries.

tests/test_aiops.py:693–699 and :789 reproduced six false passes. Reading one byte beyond each limit and requiring integer indices fixed all six. Both exact-size controls passed. All 65 offline tests passed with one Starlette TestClient deprecation warning.

## D041 receipt verification

A completed stream with no events and an HTTP 200 response with an empty choice
must each produce a failed request entry and fail the generation gate. Exercise
the runner with two fixture results and a simulated clock.

On 6133646 the selection `-k 'empty_generations or soak_duration_checked or impossible_soak or malicious_case_exercises'` produced five failures and four passes.
D040 emitted no untrusted claims. D041 recorded both empty generations as successful.
The current checkout passed all 59 tests with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_single_host_qualification.py -q --tb=short`.
The receipt replay used a simulated clock and two local responses. No live soak ran.

## Engineering qualification replay

Score non-list tool_calls as malformed without aborting the qualification or
granting an output-only pass. A JSON answer with conflicting duplicate keys
cannot establish one unambiguous result. Verify attribution on the first run
before testing same-day reuse and exclusive creation. Verify passphrase
uniqueness independently from rejection of answers with trailing text.

The isolated 6133646 replay produced 55 failures and seven passes, including
one missing helper. Three conflicting trial identities received capability
evidence and two same-day runs produced only one file. Before this change,
six new cases failed locally. Non-list tool calls raised an exception or
passed as absent, structured responses with tool calls qualified and the
last duplicate JSON key won. The corrected scorer distinguishes absent or
null calls from malformed containers and rejects duplicate keys.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_engx_qualification.py -q --tb=short`
passed 62 tests using scripted responses. No alias was qualified live.

## D116–D120 comparison attribution

A named solo, dual or best-of-n summary must identify the requested arm before
the comparison publishes a verdict. An explicitly supplied repair file may
have a custom filename but must identify its arm and attempt count. Check the
acceptance verdict, signed gap and token difference independently.

The 6133646 replay failed all 32 cases, including differences in default input
names. The targeted failures included overwritten archives, a zero-escape
claim for both arms and fixed claims about acceptance and token costs.
Ten new cases also failed on the working tree before validation changed.
evaluations/nexus_e2e/scripts/comparison_summary.py:9–17 now binds named
summaries to the requested arm. compare_bon_vs_solo.py:35–40 validates
external repair metadata while allowing a custom filename.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_nexus_e2e_comparisons.py -q --tb=short`
passed 32 tests with local summaries and a simulated solo driver.

## D121–D126 driver replay

A completed review requires assistant findings without a refusal, legacy
function proposal or malformed tool list. Missing role remains compatible
with providers that omit it. Saved acceptance rates must reflect serving
changes, and dual summaries must count implementation retries and review.

The 6133646 replay had 29 failures and one pass. Nine failures were due to
the missing stable_serving helper. Behavioral failures included acceptance
after identity drift and two reported calls for four requests. Four additional
review contradictions passed incorrectly on the working tree before the
guard at evaluations/nexus_e2e/drivers/dual.py:205–211 was strengthened.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_nexus_e2e_drivers.py -q --tb=short`
passed all 30 offline tests, including the saved summary assertions.

D130 requires malformed usage and message fields to produce a timed error record with zero credited tokens while preserving later repetitions in both archives.

D127–D132 replay with synthetic responses and subprocess results against 6133646 produced 21 failures and three passes. Six malformed message, usage and timing cases also failed before the additional D130 checks. Both archives now retain the subsequent trial. Empty selections fail before credential access. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_engx_harness.py -q --tb=short` passed all 24 cases locally without running workers or a live sandbox.

D138 reporting must count declared attempts even when telemetry is truncated. Only a boolean true confirms exhaustion in the failure classification, row and aggregate.

D135–D138 offline replay on 6133646 produced 14 failures and five passes across 19 cases. Four failures persisted locally before correcting attempt totals and budget classification in evaluations/engx/report.py:27,94. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_evaluation_reporting.py -q --tb=short` passed all 19 cases after correction.

D145 requires both probe graders to reject conflicting worker or fallback fields in either order. D148 excludes empty text completions from latency samples while retaining tool-call completions and all HTTP status counts.

D145–D149 offline replay against 6133646 failed all seven selected cases. Two still failed locally before correcting duplicate route handling and empty text latency samples. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_sustained_probe.py -q --tb=short` passed all 26 cases. No live requests or ramp.

D481 and D482 must reject ambiguous JSON objects. A second finish_reason must never override a length termination in either probe.

D481 and D482 offline replay against 6133646 produced 12 failures and two passes in the selected answer, ping termination and duplicate finish tests. Both conflicting finish cases still passed invalid responses before the decoder change at scripts/synthetic-canary:46–56. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_aiops.py -q --tb=short` passed 67 cases with one Starlette TestClient deprecation warning. No live canary was run.

## D016 follow-up on ambiguous tool arguments

Reject repeated object keys and non-JSON constants anywhere in a function's
arguments. A valid final path must never conceal a contradictory earlier
path. Reject the whole turn before executing even its first valid edit.

XERJ ahb07drain82173 returned runtime telemetry at runtime.py:2337,
so the local validation boundary governs. Five new cases at
tests/test_engx_qualification.py:260 failed on ff7eda5. The first edit
reached the stub writer despite the malformed second call.
evaluations/engx/qualify.py:165 now applies the duplicate-key and
constant checks at :529–545 before the loop dispatches any calls.
`.venv/bin/pytest tests/test_engx_qualification.py -q --tb=short`
passed all 67 cases offline, including single and parallel scoring.

## D116–117 follow-up on contradictory trial evidence

Both comparison reports must reject duplicate JSON keys. When a producer
supplies per_task_pass, require nonempty task counts, reconcile their
denominators with any declared trial count and recompute the acceptance
percentage from total passes and trials using the producer's rounding.
Preserve older summaries without task counts.

XERJ ahb07drain82173 returned no acceptance_rate matches. The local
producers in evaluations/nexus_e2e/drivers/solo.py:145–163, dual.py:381–406
and best_of_n.py:107–125 publish trial-weighted percentages and pass counts.
On 4697577, the new cases in tests/test_nexus_e2e_comparisons.py:185–210
had 14 failures and two passing weighted controls. After validation in
evaluations/nexus_e2e/scripts/comparison_summary.py:10–57,
`.venv/bin/pytest tests/test_nexus_e2e_comparisons.py -q --tb=short`
passed all 48 offline tests.

## D123 follow-up on solo baselines

The solo baseline must require the same complete, stable serving identity
as dual and best-of-N. Preserve oracle success separately from acceptance.
An incomplete initial identity must prevent dispatch. Drift after a task
or before final publication must prevent a completed comparison summary.

XERJ ahb07drain82173 returned admission.py:106 for artifact_digest worker_id.
The relevant shared predicate is evaluations/nexus_e2e/drivers/common.py:62–67,
now used by solo.py:90,203,247,272 in the same directory. Seven new cases
at tests/test_nexus_e2e_drivers.py:147–189 failed on 5c169a5 and two stable
controls passed. All 39 cases passed offline with
`.venv/bin/pytest tests/test_nexus_e2e_drivers.py -q --tb=short`.
Snapshots cannot detect transient changes between observations.

## D118 follow-up on dual and best-of-N evidence

Reserve each arm's packet directory exclusively before evaluation. Refuse
a prior packet directory or any existing partial, summary or full archive
even if other files have been moved. Preserve all original bytes and allow
a separate arm to use the same output directory.

XERJ ahb07drain82173 had no packets_dir match. The shared reservation at
evaluations/nexus_e2e/drivers/common.py:19–30 replaces the solo check at
solo.py:218 and applies to best_of_n.py:173 and dual.py:454. On c3893fd,
all eight cases at tests/test_nexus_e2e_drivers.py:195 reached the stub
task despite existing evidence. The repeat includes concurrent claims
and separate arms. All 48 cases passed offline with
`.venv/bin/pytest tests/test_nexus_e2e_drivers.py -q --tb=short`.

## D138 follow-up on incomplete attempt histories

Only the final declared attempt establishes a terminal failure class.
Keep confirmed earlier hits in attempt totals. Show missing terminal
evidence as n/r, including in comparison totals. Use explicit attempt
numbers if supplied and keep positional compatibility for legacy histories.
Reject duplicate or invalid attempt numbers and histories longer than declared.

XERJ ahb07drain82173 returned no attempt_metrics match. The producer at
evaluations/engx/engx.py:306–309,352,363 numbers attempts starting at one.
All nine new cases at tests/test_evaluation_reporting.py:80–104 failed
on 0b9fabd. With evaluations/engx/report.py:51–65,85–90,137–144,
`.venv/bin/pytest tests/test_evaluation_reporting.py -q --tb=short`
passed all 28 tests. The comparison's terminal class column now has
a fourth count for unavailable evidence.

## D146 and D148 terminal ordering

A single-choice probe must reject data after DONE, additional choices
after a finish, ambiguous JSON fields and invalid choice indexes. Permit
a usage-only trailer before DONE. Invalid streams retain HTTP status but
contribute no latency samples.

XERJ ahb07drain82173 returned runtime.py:2337 telemetry. Local decoders at
evaluations/engx/gateway_load.py:64 and gateway_sustained_probe.py:137
now use probe_stream.py:15 onward. At 5e2034c the sustained probe accepted
content following DONE. A string completion count also raised TypeError
during latency calculation before usage validation. The offline matrix in
tests/test_gateway_sustained_probe.py:426 covers both consumers and the
latency summary. All 27 cases passed with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_sustained_probe.py -q --tb=short`.
No live workload was issued.

## D481–482 installed acceptance

At f9bc465 the installed ~/.local/bin/synthetic-canary resolved to
scripts/synthetic-canary per roles/synthetic_canary/tasks/main.yml:7–11.
Both hashes were f3c493357a1ea8ee3ed723bedbc69ccd8bab4c72fa2a8293ba4c8598d4a52b29.
Both user units matched roles/synthetic_canary/files byte for byte.
The timer was active, the most recent service exit was zero and systemd
reported NeedDaemonReload=no.

`PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=/tmp/b23-red.oE82dzRt/deps .venv/bin/pytest tests/test_aiops.py -q --tb=short`
passed 78 tests, including the negative controls at tests/test_aiops.py:391–422,796–836.
A bounded invocation via /usr/bin/python3 and runpy.run_path loaded the
installed command and called probe(TEXT) and probe(TOOL) once each.
The authenticated T5820 engineering/auto stream returned HTTP 200 and
passed the complete OK check with 0.052 s to first content. The second
HTTP 200 passed the ping selection check. These exercise
scripts/synthetic-canary:26–43,59–119 and scripts/aihost-status:140–147.
No tool execution, alert delivery or canary state change was requested.

### Synthetic canary directory access

XERJ canary5891d7c8 located synthetic_canary_units at
roles/synthetic_canary/tasks/main.yml:24. Secure the directories at lines
2 and 13 before installing commands and timer units. Remove non-owner write
access without exposing private commands. Require private user units directory
access and no directory changes on replay.

### D146/D148 controlled load summary parity

At 23911d82 tests/test_controlled_probe.py:99–103 omits the completion
evidence recorded at evaluations/engx/gateway_load.py:44–61,78–85.
Four complete textual streams and one rejection must yield four timing
samples and five statuses. Adding incomplete, duplicate-terminal, empty
or failed HTTP 200 streams must change only request and status counts.
Keep the admission criteria at gateway_load.py:116–132 intact.

The original assertion observed ttft_max=None instead of 0.4. With the
complete fixture and five high-latency negative controls,
`.venv/bin/pytest tests/test_controlled_probe.py -q --tb=short` passed
10 tests offline. No probe traffic or production changes were required.

### Nexus harness identity and review regressions

At `ba069d0f`, XERJ prefix `ahidentityba069d0f` query
`test_engx_hard_corpus_digest_stable` located the isolated test header
at `tests/unit/test_nexus_e2e_harness.py:22`. No evaluation content was indexed.
The two failing assertions at lines 26 and 105 predate these contracts.

- `evaluations/engx/engx.py:30–34` at `ee4bbd43` hashes full tasks.
  The five-field projection reproduces historical digest `a2e49329628243ed`.
  Require `04099f85c9e5c725` for all ten current tasks and distinct identities
  after changing discipline or reference independently. Preserve archived identities.
- `evaluations/nexus_e2e/drivers/dual.py:47–53` at `f03472bf` requires
  a JSON array. Reject prose and non-array JSON while accepting an explicit
  empty array and fenced findings.

### D016 and D139 numeric argument parity

Scoped XERJ missed _finite_argument. Mirror orchestrator_runtime/runtime.py:75–79,101
at evaluations/engx/qualify.py:529–545. Reject overflowing JSON exponents
even inside optional nested arguments before any edit in the same turn.
Retain finite scientific notation.

### D041 single assistant response

XERJ returned no generation_succeeded definition. The single-answer soak
at evaluations/qualify_single_host.py:240–266,309 requests plain text.
Only choice zero can supply it. Reject extra choices, non-assistant roles,
refusals, tool requests, aborted finishes and data after a finish. Keep
omitted role/index metadata and empty usage trailers compatible.

### D116–117 and D119–120 comparison coverage

XERJ found no scoped read_summary definition. Producers in
evaluations/nexus_e2e/drivers/solo.py:144–164, dual.py:380–407 and
best_of_n.py:106–126 report task counts and repetitions. When present,
require positive integer dimensions consistent with the measured trials
and each task denominator. Compare the same task IDs across all supplied
per-task breakdowns, including repair. Allow differing replication counts.

### D122 and D125 findings interpretation

XERJ returned no scoped snapshot match. In evaluations/nexus_e2e/drivers/dual.py:47–83
reject duplicate JSON fields before grading. A missing declaration claim must
match both the symbol spelling and declaration kind. Interpret "named" as a
qualifier when followed by a name. Preserve async function recognition.

### D129–130 trial timing isolation

XERJ returned no scoped attempt_metrics definition. At evaluations/engx/engx.py:258–277,337–365
reject negative, nonfinite or unrepresentable timings, fractional token counts
and overflowing time-to-first-token estimates before grading. Keep zero and
absent timing values supported. Record one failed attempt and preserve the next trial.

### D136–137 packet identity and acceptance

XERJ found no scoped load_arm_packets match. Match the trial identity from
evaluations/nexus_e2e/drivers/solo.py:95–96 in
evaluations/nexus_e2e/scripts/analyze_complementarity.py:37–62.
Require a nonblank string task ID and a positive integer repetition.
Keep the omitted repetition default of one. Reject duplicate JSON fields
before a second acceptance value or identity can replace the first.

D138 report reads must close the JSON input even on parse failure.
Follow evaluations/engx/engsum.py:7 at evaluations/engx/report.py:46.

### D146 and D148 contradictory stream deltas

Scoped XERJ missed decode_frame. At evaluations/engx/probe_stream.py:15–36
reject errors on a choice or delta, nontext content, non-assistant roles,
refusals and tool requests for text probes. A later normal completion cannot
restore eligibility for either probe or for successful latency statistics.

### D481–482 assistant evidence

Scoped XERJ missed valid_tool. At scripts/synthetic-canary:35–44,92–114
a refusal, nested error, wrong speaker or competing function request
invalidates both probes even with a matching answer. Allow an omitted
function type per tests/test_aiops.py:215–216 and require string arguments for ping. Preserve omitted speaker
metadata and usage trailers. Malformed containers must fail without
logging response data.

### EngX qualification replay on 16 December

D016–D018, D133–D134 and D139–D144 map to tests/test_engx_qualification.py.
Both loaded reconciliation units referenced canary-13a4a7a7.release-o5tdqyfj.
Its qualify.py matched 13a4a7a7. With current tests and separate copies of
evaluations/engx, ran `python -m pytest tests/test_engx_qualification.py -q --tb=short -W error -vv`.

The installed copy passed 68 of 70. At lines 253–277, nested 1e999 and
negative -1e999 allowed a mocked write earlier in the same turn. Applying
only 5012456c to qualify.py passed all 70. The a118a00d archive also passed
all 70, including rejection before edits, single and parallel call rejection
and acceptance of finite 1e100. Lines 37–179 also exercise structured
responses, loop completion, needle and context limits, artifact attribution
and repeated runs. This was offline replay with fixture responses.
Controller promotion and independent review remain open.

### D127–D132 EngX harness replay on 16 December

Both controller units selected canary-13a4a7a7.release-o5tdqyfj. Its
evaluations/engx/engx.py matched 13a4a7a7. Ran
`python -m pytest tests/test_engx_harness.py -q --tb=short -W error -vv`
with current tests in three isolated trees. The installed copy passed 27
of 34. All seven failures were D130 timing cases (bad3 through bad9 at
tests/test_engx_harness.py:90–116). Invalid counts, nonfinite or negative
timings and overflow could evade error classification or abort a trial.

Applying only 994dc917's engx.py change passed all 34, as did faf17ef7.
The malformed reply tests checked matching partial and final results and
a second trial reaching format validation. Lines 15–88 covered mutation
verdicts, corpus digest changes, failed attempt accounting, empty selections
and interrupted archive writes. Lines 119–125 checked valid timing estimates.
These were offline fixtures. Controller promotion and review remain open.

### D135–D138 reporting replay on 16 December

Both controller units referenced canary-13a4a7a7.release-o5tdqyfj. Its
engsum.py, report.py and analyze_complementarity.py matched 13a4a7a7.
Ran `python -m pytest tests/test_evaluation_reporting.py -q --tb=short -W error -vv`
in three isolated trees with current tests. The installed copy passed 25
of 42. Eleven invalid trial identities and three conflicting packet fields
failed the rejection checks at tests/test_evaluation_reporting.py:108–123.
Three terminal classification cases at lines 80–96 failed on unclosed
report inputs with warnings treated as errors.

Applying only 4ccbb2d2's changes to evaluations/engx/report.py:46 and
evaluations/nexus_e2e/scripts/analyze_complementarity.py:37–75 passed
all 42, as did f4af8fe9. The tests also cover partial archive exclusion,
duplicate trials, distinct repetitions, strict boolean acceptance and
incomplete budget history at lines 13–77. Controller promotion and
independent review remain open.

### D116–D120 comparison replay on 16 December

Both loaded controller units referenced canary-13a4a7a7.release-o5tdqyfj.
The three comparison scripts and solo.py matched 13a4a7a7. Ran
`python -m pytest tests/test_nexus_e2e_comparisons.py -q --tb=short -W error -vv`
in isolated copies with fixture summaries and a simulated solo driver.

The installed copy passed 50 of 64. Both comparison commands failed to
reject seven invalid coverage cases each at tests/test_nexus_e2e_comparisons.py:213–242.
These included contradictory task and repetition counts, a boolean count,
uneven repetitions, missing counts and mismatched task sets. Applying only
76f68367's three comparison script changes passed all 64, as did f7e7313f.
The tests required rejection before Markdown publication and accepted the
valid controls. Lines 21–102 also checked measured verdicts, gaps, token
costs, per-arm escape rates and preservation of both same-stamp baselines.
Controller promotion and independent review remain open.

### D121–D126 Nexus driver replay on 16 December

Both reconciliation units selected canary-13a4a7a7.release-o5tdqyfj.
Installed dual.py, common.py, best_of_n.py, solo.py and engx.py matched
13a4a7a7. Ran `python -m pytest tests/test_nexus_e2e_drivers.py -q --tb=short -W error -vv`
in isolated trees using simulated model and identity responses.

The installed copy passed 49 of 54. A repeated claim field hid a finding
and four declaration checks misread the requested symbol or its kind
(tests/test_nexus_e2e_drivers.py:245–260). Applying only 8ef29556 to
evaluations/nexus_e2e/drivers/dual.py:56,74 passed all 54. Proposed
99d9c685 also passed all 54, including exact submission, oracle recheck,
review completeness, serving identity and attempt accounting at lines
21–145 of the test file. Controller promotion and independent review
remain open.

### D145–D149 gateway probe replay on 16 December

Both controller units referenced canary-13a4a7a7.release-o5tdqyfj. The four
probe modules, two playbooks, benchmark defaults and both host variable
files in the baseline replay matched that release byte for byte. Ran
`python -m pytest tests/test_gateway_sustained_probe.py -q --tb=short -W error -vv`
in isolated trees using local fixtures. No live load was generated.

The installed copy passed 26 of 27. At tests/test_gateway_sustained_probe.py:426–467
a choice carrying an error followed by text, stop and DONE was graded as
successful. Applying only 7c6ebf58 to evaluations/engx/probe_stream.py:31–39
passed all 27, as did 0fc5441a. The tests check both probe paths and exclude
failed streams from median latency. Lines 311–425 also check exact route
fields, heartbeat loss after recovery and the minimum long-output budget.
Controller promotion and independent review remain open.

### D040–D041 single-host qualification replay on 16 December

Both loaded reconciliation units selected canary-13a4a7a7.release-o5tdqyfj.
The evaluator, case runner, cooperative cases and orchestrator_contract
archive at 13a4a7a7 matched the installed files by SHA-256. Using the
release interpreter and current tests in isolated trees, ran
`python -m pytest tests/test_single_host_qualification.py -q --tb=short -W error -vv -k 'malicious_case or unknown_case or soak_requires or empty_generations or soak_late'`.

D040 passed on the installed source. Replacing only evaluations/run_contracts.py
with the parent version of 34582b1f failed all six malicious_case or
unknown_case checks. The version at 34582b1f passed all six, including
altered authority, scope, validation and worker identity (lines 267–311).

D041 accounted for all 15 failures among 30 selected controller cases.
Fourteen malformed assistant generations and text after an empty finish
were incorrectly accepted (lines 479–509). Applying only 3308f81a passed
all 30, independently of the B20 duration fix. Proposed dcc81851 passed
all 30 too. This used simulated responses. Controller promotion and
independent review remain open.

### D481–D482 synthetic canary replay on 16 December

The active user timer invokes aihost-synthetic-canary.service. Its configured
~/.local/bin/synthetic-canary and sibling aihost-status resolved to checkout
scripts matching 8f2d2ac0 byte for byte. The last recorded service exit was
0 at 08:49:17 UTC. This records service status only. No cycle was triggered.

Ran `python -m pytest tests/test_aiops.py -q --tb=short -W error -vv -k 'canary or ping_requires'`
with isolated homes and fixture responses. The reconciliation snapshot
13a4a7a7 passed 28 of 41. Applying only 3967c0c4 cleared all 12 contradictory
text and tool cases at tests/test_aiops.py:922–946. The remaining interrupted
write failure at line 949 belongs to D480. Adding 25e7f1d3 reproduced the
installed script exactly. Copies of the installed commands passed all 41,
including completion, frame boundaries and conflicting finish checks at
lines 391–423 and 796–836. No reinstall of these commands was needed.

All 41 B21 reports have replay evidence. Promotion of the other controller
tools and independent review remain open.

### EngX controller backport verification on 16 December

On 1ee55e46 with the backport on PYTHONPATH and the primary checkout
interpreter, separate runs of
`python -m pytest tests/test_engx_qualification.py -q --tb=short` and
`python -m pytest tests/test_engx_harness.py -q --tb=short` passed 70
and 34 cases respectively. The harness used simulated responses to
verify that malformed usage or timing records preserve the next trial
and that interrupted writes preserve the existing archive
(tests/test_engx_harness.py:70–126). No live inference was requested.

### Nexus controller backport verification on 16 December

Separate runs from 1ee55e46 with the primary checkout interpreter,
PYTHONPATH set to the backport and TMPDIR=/dev/shm passed:

- `python -m pytest tests/test_nexus_e2e_comparisons.py -q --tb=short -p no:cacheprovider` (64)
- `python -m pytest tests/test_nexus_e2e_drivers.py -q --tb=short -p no:cacheprovider` (54)

The fixtures cover duplicate measurements and task coverage
(tests/test_nexus_e2e_comparisons.py:185–215), serving identity and
exclusive archive claims (tests/test_nexus_e2e_drivers.py:120–245).
Temporary archives used memory-backed storage. These results establish
test behavior only and do not demonstrate persistence across power loss.

### Reporting and backport source comparison on 16 December

On 1ee55e46, with TMPDIR=/dev/shm and the backport on PYTHONPATH,
`python -m pytest tests/test_evaluation_reporting.py -q --tb=short -p no:cacheprovider`
passed 42 cases including truncated history, final attempt identity and
contradictory packet fields (tests/test_evaluation_reporting.py:54–119).
Across the eight changed test files the separate B20 and B21 backport
runs passed 464 cases. A scoped git diff against 3e286f55 confirmed
identical contents for all 12 changed implementation files and eight
regression files. These results cover the backport before installation.

### B20 and B21 controller promotion on 16 December

Verified the prepared 1ee55e46 release record against both gateway CAs
and the full revision. The vllm-top binary matched 13a4a7a7 and the
gateway artifact digest retained the 442f1a78 prefix on both targets.
Both unit renders passed systemd-analyze --user verify. A simulated exit
between installs in a temporary directory restored the first file via
Ansible and both resulting files matched their original bytes.

After the system and user reconciliation and watchdog gates returned
inactive, installation held both nonblocking snapshot locks. Ansible
updated only the two reconciliation service pins. After daemon reload,
both units reported loaded and selected qualification-1ee55e46.release-wt0otqjw.
Both timers reported enabled and active. All seven protected backup and
watchdog unit hashes matched. No reconciliation or live benchmark was
triggered. Scheduled execution and independent review remain separate.
