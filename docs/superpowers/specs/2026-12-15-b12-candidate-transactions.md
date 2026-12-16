# B12 candidate transactions

D043 requires positive executed-host recap evidence from every successful play. Empty and skipped-only plays fail closed. D047 requires a baseline on the controller run path and a baseline artifact before production deployment. D048 permits recovery from prepared or baseline phases to close as not started without invoking restoration. Once deployment begins, independent restoration and verification remain mandatory.

XERJ prefix b12candidate043819 located execute at candidate_recovery.py:71 before edits. evaluations/engx/candidate_recovery.py:71 and :215 check the final recap. Lines 220–232 reject predeployment recovery and missing baseline artifacts. playbooks/controller_candidate_transaction.yml:21–23 requires the baseline argument for new transactions. The empty-host, interrupted baseline and controller guard tests failed before implementation. Seven selected tests in tests/test_candidate_recovery_transaction.py passed, including real Ansible against isolated file-backed fixtures. The default callback is forced and stdout is replayed after each play to inspect its recap without retaining logs.

D044–045 extend the B05 recap checks. The declared target must have successful work of its own. A subsequent empty recap in a log with earlier counters must invalidate earlier success. Preserve structured-only callback support when there are no text counters.

XERJ prefix final044951613 located the original classification function at finalize_evidence.py:398. scripts/finalize_evidence.py:240 rejects mixed empty and populated blocks, :379 reads current execution evidence and :485 checks target work. Both additional regressions failed initially. All 25 tests and four subtests in tests/test_finalize_evidence.py passed afterward. D046 duplicates the B05 lease issue D402, with elapsed time checked at roles/reconcile_controller/files/deployment_fence.py:83–84.

D150–153 require exact systemd release and active state, integer zero active and queued counters, and completion of the last stable observation within the monotonic timeout. A failed or timed-out kernel journal read must report unavailable OOM evidence and stop sustained sampling.

XERJ prefix b12obs15088423 located recovery at gateway_breakpoint_observe.py:192 before edits. evaluations/engx/verify_production_recovery.py:46 compares the observed directory exactly. playbooks/gateway_sustained_probe.yml:97–100 rejects missing or coerced idle counters. evaluations/engx/gateway_breakpoint_observe.py:136 and :207–212 distinguish unavailable journal evidence and reject observations completed after the deadline. playbooks/gateway_sustained_sample.yml:40 treats unavailable counts as lost observability. Four new tests failed initially. All nine tests in tests/test_gateway_breakpoint_observer.py passed with simulated observations. A snapshot already running at the deadline can finish late, but cannot count toward recovery.

D192–196 require nonempty registry authorization for rollback and upgrade, component role defaults and handlers without running install tasks, and independent validation for tagged runs. Completion must require a successful validation result and preserve the original mode and evidence destination across plays.

XERJ prefix b12up192491 located the authorization expression in upgrade.yml. playbooks/upgrade.yml:172–174 requires a nonblank string. Lines 189–204 propagate selection tags, share defaults and check validation before completion. playbooks/upgrades/transition_pytorch_xpu.yml:3 and transition_vllm.yml:3 load only their role transition tasks. Four regressions failed before changes and all 11 lifecycle tests passed afterward. An isolated localhost fixture ran tagged vLLM upgrade and PyTorch rollback with real defaults and temporary commissioning paths, user ownership, simulated validation, restart and promoter. Both wrote the correct completion mode. No production pins changed.

D408–412 require separate active and configured counts, exact release equality, explicit registered and undrained worker records, and READY responses with canonical model identities for lead, deep and the replaced worker. A missing identity or incomplete drain record must fail verification.

XERJ prefix cand408944521 located production_verified in evaluations/engx/verify_production_gateway.py:47 before edits. orchestrator_runtime/health.py:362–365 distinguishes availability from configured capacity. orchestrator_runtime/runtime.py:719–752 defines drain details and :2483 emits the public model. inventory/production/host_vars/ai-5820-01.yml:559–563 maps aliases to pools. playbooks/verify_candidate_restoration.yml:29 and :65–68 supply inventory expectations to verify_production_recovery.py:12–17 and verify_production_gateway.py:24–65. D409 shares the exact directory check at verify_production_recovery.py:52–54. Both new tests initially failed. All three restoration contract tests passed locally using rendered inputs and simulated responses. No live swap or TLS request was made.

D413–415 require a swap to subtract exactly one active production worker and rescue to restore the original count. Only profiles replacing the live GPU 0 worker may be offered. Preserve cleanup of historical GPU 1 services and stop on service retirement failure before production startup.

XERJ prefix candswap413885 returned candidate.yml:7 for "replaces gateway worker". An identifier-only retry exceeded 10 seconds. playbooks/candidate.yml:29–32, :50–51, :65–66 and :118–119 check target uniqueness and adjust and restore the role count required by roles/orchestrator_gateway/tasks/main.yml:2–16. inventory/production/host_vars/ai-5820-01.yml:755–757 preserves retired GPU 1 unit names for roles/llama_cpp_container/tasks/main.yml:203–231. D415 shares the stop failure handling checked in tests/test_worker_drain_contract.py:109–123. Two new tests failed before changes. Localhost tests/test_candidate_failure_execution.py passed 10 tests and two subtests using role doubles and the real gateway count assertion. No live swap.

## [B12 register](../plans/2026-12-15-defect-register.md#b12) recovery overlap

D405 shares D043's zero-host trigger. Require executed work before restoration success (evaluations/engx/candidate_recovery.py:71–84,215). D406 shares D048's interrupted baseline trigger. Recovery before deployment must record not_started without restoration (lines 220–225). tests/test_candidate_recovery_transaction.py:89–118 checks skipped work, empty state and terminal phases. D407 extends D047 to direct runner invocation. The production verifier requires a baseline playbook at lines 124–127 and a nonempty artifact at lines 229–232. tests/test_candidate_recovery_transaction.py:78–87 covers an absent artifact and lines 120–133 cover controller arguments. Direct invocation with an omitted argument still needs explicit regression evidence.

## D405 and D407 direct runner acceptance
Use the resolved production verifier path as well as the supplied name. Omitted baseline arguments must fail before a transaction record or subprocess is created. A successful Ansible recap alone cannot authorize deployment or restoration success. Require a regular evidence file with the verifier's positive appliance, TLS and production decisions, successful probes and usable comparison inputs (evaluations/engx/verify_production_recovery.py:54–65, evaluations/engx/verify_production_gateway.py final JSON output, playbooks/verify_candidate_restoration.yml:35–36 and final copy). Missing or malformed baseline evidence leaves deployment untouched. Missing restored evidence leaves verification recoverable.

At 6133646 plus working changes, XERJ batch query execute under b12candidate043819 located candidate_recovery.py. Direct omission already failed closed, but the alias subtest bypassed the guard and malformed JSON reached restored_verified. tests/test_candidate_recovery_transaction.py:103–142 now exercises both invocation paths, incomplete evidence, stale receipt archival and successful retry. evaluations/engx/candidate_recovery.py:71–98,152,257–260,294–301 validates both stages. The isolated command `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_candidate_recovery_transaction.py -q --tb=short` passed 18 tests and four subtests. The new cases use a simulated command and file-backed receipts. No installed production acceptance is implied.

### D047 and D407 service evidence

Production evidence must contain positive decimal process IDs. Accept integer values and systemctl decimal strings. Reject booleans, fractional numbers, zero and signed text before deployment and after restoration.

The previous conversion accepted true, 1.5 and "+1" as live process IDs. evaluations/engx/candidate_recovery.py:92 now checks decimal format before accepting the receipt at lines 260 and 301. tests/test_candidate_recovery_transaction.py:113–123 covers those cases, zero and both valid representations.

### D151–153 local monitoring

The observer must use the operator monitoring credential on the fixed loopback endpoint for both health and metrics. Missing or blank credentials must prevent dispatch. Never follow redirects with the token or include credentials in observations. Both inventories grant monitoring to operator at ai-5820-01.yml:591–592 and ai-ms-s1-max-01.yml:268–269.

### D193 and D196 completion gate

Exercise both tagged paths with a temporary evidence directory. Only an executed, successful validation with an integer zero exit status permits completion. Failed, skipped and malformed results must leave no completion artifact.

Both boolean false as rc and a failed result with rc zero wrote completion artifacts before the change. playbooks/upgrade.yml:201–205 now checks type, status and execution. tests/test_lifecycle_workflows.py:125–161 verifies both tagged success cases and four rejection cases using local Ansible.

### D410–411 probe completeness

Both production aliases must be probed along with the replaced model. Missing alias configuration must fail before inference. A reply with multiple choices cannot establish the gateway's single-choice READY contract, even when the first choice matches.

tests/test_candidate_restore_contract.py:101–109 reproduced success with the lead alias omitted and with contradictory choices. evaluations/engx/verify_production_gateway.py:42–43,62–65 rejects both. The advertised-model checks at lines 22–23 and 54–55 now also run under optimized Python. All three local restoration tests passed.

### D413–414 active replacement preflight

Before any role runs on a present transaction, require the named lender to be active and its gateway identity to match the selected active production record. Reject stopped records, candidate records and mismatched configured worker IDs. Keep the absent recovery path available.

All four invalid lender cases previously returned success. playbooks/candidate.yml:39–54 now rejects them before role dispatch. tests/test_candidate_failure_execution.py:119–152 also verifies recovery with a matching production identity and the gateway count assertion.

### Optimized appliance verification

The production receipt consumed at evaluations/engx/candidate_recovery.py:75–95 must fail closed under Python optimization. Preserve worker state, candidate shutdown, registry, unaffected worker and kernel checks in evaluations/engx/verify_production_recovery.py:38–60. XERJ b12candidate043819 located execute at candidate_recovery.py:71 in the reference snapshot. The registry_digest search missed, so the appliance checks were verified from disk.

tests/test_candidate_restore_contract.py:114–158 reproduced appliance_verified=true for an inactive worker before the change. Explicit checks now reject all five simulated failure cases and emit a receipt for the valid case. All four tests passed locally.

D043 and D405 require a complete default recap with positive successful work. A truncated row, failed or unreachable host, or only ignored work cannot authorize a successful transaction even if the wrapper exits zero.

D043, D047, D048 and D405–407 replay on 6133646 reproduced success with no matching hosts, missing baseline enforcement and restoration attempted during interrupted baseline collection. Four more assertions failed against the earlier parser for incomplete rows, failed or unreachable hosts and ignored-only work. The updated parser passed the focused selection (10 tests and 11 subtests). A separate local Ansible run of test_failed_experiment_stays_failed_after_verified_restoration passed. Production restoration remains unverified.

D151 applies to the sustained baseline and both post-smoke gates. Ready must be boolean true, the worker count must be an exact integer and active and queued must be integer zeros. D153 requires the snapshot itself to distinguish journal failure from a clean kernel log.

D150–153 and D409 replay on 6133646 accepted a release prefix collision, accepted a null idle count, reported recovery at 625 seconds against a 600-second deadline and returned zero for failed journal collection. Before the additional playbook changes, a false active count passed the sustained post-smoke check. All 12 observer tests now pass locally with simulated inputs.

D192–196 require transition tags to select validation and evidence together, including lifecycle and operations. A rollback target must equal the registered previous version. Single-service transitions require an enabled installation and service. Dual vLLM transitions must notify the worker handler only for a populated, started pool. Disabled deployments must leave pins untouched.

D192–196 baseline 6133646 failed the rollback, validation tag, completion defaults and both role inclusion checks. Local PyTorch promotion failed with an undefined Python version. Before the follow-up fixes a mismatched rollback passed, lifecycle omitted validation, dual mode missed the worker restart, and disabled deployments accepted pins. All 25 lifecycle cases now pass. Local tests use the real promotion script with temporary links and the real vLLM role defaults with simulated systemd handlers. No managed service was changed.

D412 admission requires active workers to report an explicit null blocked_reason and stopped workers to report operator_stopped. A worker that cannot accept requests must not pass as an active replacement. The controller must require a positive appliance verdict before issuing a production verdict.

D408 and D410–412 replay against 6133646 using the current host inventory rejected the healthy 3/5 topology, accepted wrong model and empty worker records, and omitted MiniCPM5. Before the additional checks, blocked workers and missing appliance success passed. The admin endpoint at orchestrator_gateway/asgi.py:700–701 returns orchestrator_runtime/runtime.py:775–810 worker details. Admission reasons follow orchestrator_runtime/capacity.py:150–157. All 12 local contract tests passed with simulated HTTP and systemd responses.

D415 requires an explicit inactive state after stopping retired candidates. A failed stop, still-running service or missing state must prevent unit deletion and production startup.

D413–415 replay on 6133646 failed the real gateway count assertion, referenced missing worker2 and deleted the fixture unit after a failed stop. Before the new check at roles/llama_cpp_container/tasks/main.yml:244–255, successful stops with active or empty state also allowed removal. Four focused tests and eight subtests passed with file-backed roles and simulated systemd commands. No managed units changed.

### D408 and D412 registered worker correction

The 3/5 fixture above counted inventory rows as registrations. The running T5820 returned three available and three configured workers. orchestrator_gateway/__main__.py:48–56 excludes stopped entries before registration. Derive configured count and exact admin membership from the same non-stopped inventory subset. Keep availability independently pinned. Reject an absent live worker or a registered stopped worker.

### D410 and D411 gateway request compatibility

The production verifier must send a request accepted by orchestrator_gateway/chat_contract.py:113–161. Disable reasoning and caching for the short READY probe. Retain exact model, single choice, READY and stop checks. Use the operator credential for health and model discovery, the admin credential for admission and qualification for inference.

### D413–414 candidate runtime identity

Each offered candidate must run the exact container digest reported by its gateway route. Reject a mismatch before lending a GPU. Changing the production default must leave the qualified candidate image unchanged. Returning a GPU must remain possible after a profile mismatch.

### D413 effective swap configuration

Ansible extra variables can override individual set_fact results. If a
production worker map, routing table, alias map or capacity remains pinned
to its pre-swap value, fail before any role runs. A normal swap and an
explicit return must still succeed.

XERJ candswap413885 located candidate.yml:7. On 27e432b the four overrides
at tests/test_candidate_failure_execution.py:189 each returned success
with the original configuration pinned for one setting. Replay with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_candidate_failure_execution.py -q --tb=short -k pinned_production --maxfail=1`.
At playbooks/candidate.yml:119 the effective variables must now match the
merge result. All four cases failed safely before file-backed role writes.
The whole file passed 14 tests and 14 subtests, including controller loss,
explicit return and post-swap rescue. Production inventory syntax passed.
This operator-run playbook requires no host installation. No live swap was performed.

### D192 registry provenance

The effective lifecycle entry and policy must match the repository files
before commissioning or dispatch. An overridden registry entry, raw registry
or alternate lifecycle file cannot authorize an uncommitted rollback or
upgrade. Preserve normal selection of either committed target.

XERJ b12up192491 located the registry loader at indexed upgrade.yml:5.
On 24bd0fa, `.venv/bin/pytest tests/test_lifecycle_workflows.py -q --tb=short -k registry_provenance`
accepted three uncommitted targets through entry, raw and file overrides.
Both normal controls passed. The comparison at playbooks/upgrade.yml:61
rejects all three and a changed policy in tests/test_lifecycle_workflows.py:294.
The file passed 33 tests. The first five tasks also ran on localhost against
the repository policy and real vLLM entry without dispatch. This assumes a
trusted checkout. No live transition or pin change occurred.

### D193 and D196 reused evidence directories

After authorization and before dispatch, retire an earlier completion receipt
without losing its bytes. A failed validation leaves no current success.
A subsequent successful rollback must publish its own receipt and preserve
earlier history. A check run or rejected request must leave evidence intact.

XERJ b12up192491 located the indexed completion tasks at upgrade.yml:19.
On 6f8baf5, `.venv/bin/pytest tests/test_lifecycle_workflows.py -q --tb=short -k 'tagged_completion and rollback and result5'`
found the stale upgrade receipt after rollback validation failed. With
playbooks/upgrade.yml:199 onward, the same case passed and the file passed
33 tests. The localhost fixture at tests/test_lifecycle_workflows.py:163
ran real archive and completion tasks with simulated validation results.
The retry was explicit. No runtime promotion or live rollback was attempted.

### XPU transition input isolation

XERJ xputransac5f19fc found upgrade_vllm_digest at
roles/vllm_xpu/tasks/transition.yml:25 and upgrade_pytorch_target_env
at roles/pytorch_xpu/tasks/transition.yml:9. At ac5f19fc a conflicting
extra variable could substitute an unrelated, well-formed digest for the
selected tag. Require the image reference to match the selected map entry
in both deployment modes. Reject symlinked version directories before
changing either PyTorch link. Preserve the previous environment on success.

tests/test_lifecycle_workflows.py reproduced three failures across
test_vllm_transition_dispatch and test_lifecycle_tag_promotes_pytorch_with_role_defaults.
After the change all 33 tests passed. The Ansible fixtures write temporary
image references and promote local links with simulated vLLM restarts.
Both roles passed lint and playbooks/upgrade.yml passed syntax checking.
No live component switch was performed.

### D047/D409 baseline integrity during restore

XERJ cand408944521 production_verified located verify_production_gateway.py:47.
At 3bcc0dd3 evaluations/engx/verify_production_recovery.py:57–66 skips
comparison for falsey inputs and omits the recorded release. Only explicit
baseline capture may proceed without prior evidence. On restoration require
all three positive verdicts, the original release and the same service set,
including the replaced worker. Allow its process identity to change. Reject
missing or damaged evidence before claiming appliance verification.

At 3bcc0dd3 the optimized verifier emitted appliance_verified=true for
an empty baseline at tests/test_candidate_restore_contract.py:256.
`.venv/bin/pytest tests/test_candidate_restore_contract.py -q --tb=short`
passed 12 tests after the fix, including six damaged baselines and
a legitimate PID change on the replaced service. Syntax and YAML checks
passed for playbooks/verify_candidate_restoration.yml.

An Ansible copy with retries removed and worker PID guards passed 12 tasks
on ai-5820-01. Seven requests covered baseline health, TLS discovery,
worker admission, three READY probes and a second appliance-only comparison
against that baseline. GPU 0 and GPU 1 service PIDs remained 716962 and
716954. This check involved no candidate swap and wrote no restoration receipt.

### D047/D407 baseline continuity across recovery attempts

XERJ b12candidate043819 execute located candidate_recovery.py:71.
At 7b50d058 evaluations/engx/candidate_recovery.py:261–276,292–313
validates evidence separately. Persist the digest of the accepted baseline
before deployment. If a different valid receipt replaces it, still run
restoration but refuse verification. Require the same bytes after the
verification play. An unpinned production transaction cannot certify
restoration. Returning the original bytes permits an explicit retry.

At 7b50d058 tests/test_candidate_recovery_transaction.py:157 observed
exit 0 instead of 3 after replacing baseline.json with another valid
receipt. The focused case passed after the fix, including substitution
during verification and recovery after restoring the original bytes.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_candidate_recovery_transaction.py -q --tb=short`
passed 20 tests and 15 subtests, including SIGINT and wrapper death
against isolated file-backed Ansible roles. Production receipt substitution
used a simulated runner. No production candidate was installed.

### Exact directory during capture and restoration

At 1ef5d4a0, XERJ prefix ahdirectory1ef5d4a0 located
`test_production_release_requires_exact_directory` in an isolated excerpt
starting at tests/test_gateway_breakpoint_observer.py:67. The test failed
at line 86 because evaluations/engx/verify_production_recovery.py:58–66
defaults to restored verification. Capture appliance evidence explicitly,
supply simulated TLS and production confirmations for restoration and
require both stages to reject a suffixed directory at lines 54–56.
Restoration without prior evidence must still fail.

### R5 prerequisite for candidate restoration, D164/D420 follow-up

At fb2645d7 XERJ search for r5_owned under r5stampfb2645 located
tasks/r5_restore.yml:14. tasks/r5_drain.yml:55–76 accepts an existing
drain and derives ownership from a later health response. A restart may
only retain a drain it created. The idle observation must match its POST
receipt. If ownership changes after verification, the readmission POST
must carry the original stamp for orchestrator_runtime/runtime.py:838–847
to reject stale ownership. Matching receipts must still allow readmission.

At fb2645d7 five of seven controls failed with
`-k 'own_receipt or adopt_replacement or operator_replacement'`.
Missing, false and string creation flags were accepted, a changed idle
stamp passed and stale readmission cleared the replacement. After binding
the idle proof and conditional POST to the original receipt, all seven
passed. `.venv/bin/pytest tests/test_r5_activation.py -q --tb=short`
passed 22 tests. yamllint and ansible-lint passed for both R5 tasks.
The candidate lender's pre-existing drain and changed membership across
activation remain separate handoff issues. Do not infer a verified live
swap from these fixed-membership tests.

### Installed R5 HTTP receipt replay

Controller release 1ba3fca6 deployed with 19 successful tasks, six changes
and zero failures. Both reconciliation services and the watchdog referenced
the pinned revision. Both installed R5 files matched the commit byte for
byte and all three timers were active.

With dir set to the controller working directory, the temporary command
`"$dir/.venv/bin/python" /tmp/b12r5.hWap6LO9/replay.py "$dir"` passed.
The fixture ran installed Ansible from the drain POST through readmission
with retries disabled, synthetic health data, disposable runtime state
and a loopback HTTP listener calling the installed drain and undrain methods.
Each case used one drain POST, two health reads and one readmission POST.
Both X-AIHost-Drain-Since headers exactly matched the original receipt.
The unchanged case returned active and Ansible exited 0. Replacing the
drain immediately before applying the POST returned HTTP 409 drain_changed,
left the replacement intact and caused the expected Ansible exit 2.
No production worker or live gateway was mutated by the replay.

### D409/D413 candidate gateway membership transfer

At d1cea17a orchestrator_runtime/runtime.py:651–657 loads persisted drains
only for registered workers. Adding a new ID therefore admits it unless
the barrier is staged before activation. Keep both IDs drained through
the process change. After verification retire only the outgoing stamp.
Rollback instead retires only the staged stamp. Both paths preserve peers.
Use the writer lock and revision convention at runtime.py:659–699 and
the durable replacement pattern returned by XERJ def atomic_json under
ahfix6133646act514 at roles/orchestrator_gateway/files/gateway-activation.py:49.
Require the exact preflight state for the transaction and reject stale or
foreign receipts, including an intervening cycle with the same timestamp.

The isolated pre-transfer control at d1cea17a in /tmp/b12red.7HqC1aTp/red.py
booted a replacement runtime with only deep drained. The expected candidate
stamp was missing. An initial missing-helper import was excluded from the
behavioral evidence. With candidate_barrier.py, the replacement loaded both
required stamps. The reverse transition, abort, retries, writer contention
and stale snapshots passed. `.venv/bin/pytest tests/test_candidate_restore_contract.py -q --tb=short`
passed 18 tests. This helper is staged for orchestration. It does not
authorize a transfer by itself. The caller must first prove owned idle
receipts, retain the original snapshot for recovery and verify the new
membership before commit. Candidate play integration remains open.

### Candidate membership at the gateway restart boundary

At d592633b, XERJ r5stampfb2645 query r5_owned located
tasks/r5_restore.yml:14 and candswap413885 located playbooks/candidate.yml:7.
roles/orchestrator_gateway/tasks/restart.yml:21–53 verifies the old workers
before restart but passes unchanged identities to admission restoration.
For an explicit one-for-one transfer, prepare after the last idle proof.
Require exact intended membership, release, fresh healthy observations,
zero work and matching stamps before retiring the old barrier. Remap the
timestamp checks as well as the worker IDs. On mismatch retain both
barriers and skip readmission. Ordinary restarts retain their existing flow.

At d592633b both cases in test_candidate_restart_transfers_before_readmission
captured the old worker set at restart without a candidate stamp. The
updated handler invokes tasks/r5_candidate_barrier.yml before and after
restart for an explicit candidate_r5_transfer. Local Ansible used real
dynamic includes and the role helper with temporary state, simulated
health and a snapshot in place of systemd restart. A changed incoming
stamp left both barriers in place. The matching control remapped the
verified ownership and freshness checks before readmission.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_reconcile_reload_gates.py -q --tb=short`
passed 25 tests. Both task files passed yamllint and ansible-lint.
The play still needs to acquire and pass the transaction's owned
receipts and transfer identities before changing workers.

### Candidate play acquisition and recovery

At 85f06865 XERJ candswap413885 query replaces gateway worker locates
playbooks/candidate.yml:7. Lines 134–169 start worker changes before
gateway convergence. The preflight must own an idle drain for the exact
production or selected candidate membership before touching the GPU.
Pass the single change of ID to the handler in both directions. On a
failed worker swap, recheck the live idle stamps before reusing the fence.
After successful activation, reacquire the reverse fence during rescue.
Unchanged membership needs no transfer but still requires verified
readmission if the gateway handler did not run.

At 85f06865 the worker fixture rejected both initial and rescue entry
without an acquired fence. After integration, the post-swap drill passed
lead to candidate-fixture and then candidate-fixture to lead. Failure
before gateway activation reused the original fence without transferring
membership. The fixture substituted acquisition, live telemetry and role
effects. It did not exercise recovery of a durable fence after process loss.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_candidate_failure_execution.py -q --tb=short`
passed 15 tests and 14 subtests. The candidate syntax check, yamllint and
ansible-lint passed. A live membership change remains unverified.

### Completed drain recovery across controller loss

Given a completed candidate drain, before mutating workers the controller
must save membership, creation stamps and health timestamps privately under
the transaction evidence directory. Never persist credentials. When a fresh
absent play sees a drained gateway, require the original run, candidate,
host, listener, release, exact live membership, idle proof and creation
stamps before reusing ownership without POST. Changed ownership or partial
drains must stop before mutation. A fully active gateway requires new drains.
The historical receipt alone never authorizes readmission.

XERJ b12candidate043819 query execute located candidate_recovery.py:71.
At d3f9ca89 tasks/r5_drain.yml:33 rejected the second process at the
active-only assertion. The new tasks/candidate_fence.yml:25 binds the
transaction before acquisition. PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest
tests/test_candidate_fence_resume.py -q --tb=short passed one test with
simulated HTTP and separate Ansible processes including changed run and
stamp controls. Partial drain and membership transfer recovery remain open.

### Recovery after verified membership replacement

Given a verified replacement behind the dual barrier, persist the new
membership and its original ownership and freshness bounds before retiring
the outgoing drain. On a controller restart after retirement require the
live release to match the saved release as well as the inventory. Never
publish a replacement receipt on prepare alone or failed health proof.

XERJ r5stampfb2645 query r5_owned found r5_restore.yml:14, where
readmission requires matching receipts. At afbb20f9 the commit assertion
in tests/test_candidate_fence_resume.py failed with the old worker still
recorded. tasks/r5_candidate_barrier.yml:46 saves replacement stamps after
health proof and filter_plugins/r5.py:82 rejects changed live releases.
PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_candidate_fence_resume.py -q --tb=short
passed one test with remote health and gateway state changes simulated.
Recovery while both barriers remain on disk still needs separate proof.

### Bounded rescue ownership check

Given a retained drain, run exactly one five-second health request before
rescue touches workers. On timeout or ownership mismatch stop immediately.
Explicit zero retries and zero delay prevent a second observation from
masking a changed receipt. XERJ r5stampfb2645 query retries located
r5_restore.yml:16. Rescue checks ownership once rather than waiting for
a restarted gateway to become ready.

Hosted quality run 49642040912 failed tests/test_reliability_workers.py:117.
At b98f10c7 the same assertion failed locally and the new single-request
control raised KeyError for retries. With tasks/candidate_fence.yml:59-60
explicitly setting both fields to zero, .venv/bin/pytest
tests/test_reliability_workers.py -q --tb=short passed 21 tests.

### Interrupted dual barrier

Before prepare, record original drain revisions, timestamps and the exact
replacement pair in the private receipt. Retain these through commit. On
absent recovery with original membership idle, abort only the staged copy.
With fresh healthy replacement membership, commit only the outgoing copy.
Both paths compare the complete saved state under the writer lock. Refuse
changed revisions even if the timestamps match. A crash before staging or
after the selected transition must allow a retry without another write.

XERJ r5stampfb2645 query r5_owned found r5_restore.yml:14. At 01915303
roles/orchestrator_gateway/tasks/restart.yml:18 expects only live drains,
but the fresh absent play succeeded with both still present. The regression
failed on that extra drain. With tasks/r5_drain.yml:56 and the lock at
roles/orchestrator_gateway/files/candidate_barrier.py:68, the command
PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_candidate_fence_resume.py -q --tb=short
passed in 72.55s. Separate Ansible invocations used simulated HTTP and
staged state, then real recovery file operations as the local owner.
Controls cover unchanged baseline, both directions, stale revision and
committed retry. This does not establish production swap acceptance.

### Interrupted acquisition of multiple drains

Before the first POST and after every accepted worker response, save the
full target list and only confirmed creation timestamps in the private
transaction receipt. If the controller exits between workers, an absent
play must check the run, release, membership and every observed stamp,
then drain only the still-active remainder. An unacknowledged drain, changed
stamp or missing owned drain stops recovery before further mutation.
Never start a worker change until the aggregate idle proof succeeds.

XERJ r5stampfb2645 query r5_closed located the all-active precondition
at r5_drain.yml:17. At 71a5b52d the second simulated POST failed and
test_checkpoint_survives_second_worker_failure observed no receipt.
tasks/r5_candidate_close.yml:30 now persists each successful response.
PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_candidate_fence_resume.py -q --tb=short
passed three tests. The two-worker control fails on any repeated first
POST. Loss between server commit and controller acknowledgement still
requires server evidence and is intentionally rejected here.

### Lost drain response

Generate a private random acquisition ID before the first candidate POST.
Persist its digest with the worker and revision in the same gateway state
replacement that creates the drain. Both admin transports accept the ID.
Never claim an existing drain. A new acquisition, undrain or transfer
invalidates the old proof. A fresh absent controller may fill a missing
acknowledgement only when the acquisition digest and revision on disk
match the intended worker and its live stamp. Continue requiring the
full membership, run, release and idle checks. Legacy state has no such
proof and existing callers need no new header. Roll back on failed
activation and leave unproven drains closed.

XERJ drainproofdc5d492c def _persist_drains located the shared writer
lock at orchestrator_runtime/runtime.py:659. At dc5d492c both admin
transports returned 200 with no proof in the state file. The new
tests/test_worker_drain_contract.py:413 cases reject a different nonce,
revision and timestamp, exercise gateway replacement, and check that an
operator drain cannot be adopted. Separate Ansible invocations recovered
a missing response from disposable gateway state. PATH="$PWD/.venv/bin:$PATH"
.venv/bin/pytest tests/test_worker_drain_contract.py -q --tb=short
passed 28 tests. Desired release digest
442f1a78d1bf59a1226e777d6022dd7e8adde73ef7b4d218826a7799fc0efbb4.

### Installed acceptance and isolated CI on 16 December

At 32882bb3 MS-S1 and T5820 accepted the 442f1a78 release above.
The orchestrator plays reported 106 and 111 successful tasks respectively.
Both passed the protected PID, accepted journal, running directory and
recomputed digest checks. The last 50 gateway journal entries on each
host contained zero priority 3 or higher severity errors. Controller
deployment reported 19 successful tasks. The three controller working
directories matched 32882bb3 and all timers were active. The installed
worker drain contract passed 28 tests. No production candidate swap occurred.

Given only the locked gateway test environment, recovery must use the
Ansible executable alongside the interpreter, as at
tests/test_worker_drain_contract.py:373. Job 153057963152 failed at
line 506 on a missing controller .venv. A clean export reproduced the
same error. With the sibling executable, PYTHONPATH=. and the gateway
interpreter running -m pytest -W error tests/test_worker_drain_contract.py
-q --tb=short, all 28 passed. Job 153057963090 exhausted the 15-minute
Fast gate limit after setup consumed 164 seconds. Allow 25 minutes for
the job with identical selection, preserving individual test timeouts.
Hosted confirmation remains required.

### Interrupted readmission

After fresh release and membership proof and before the first conditional
undrain, replace the transfer receipt with a private readmission intent.
An absent retry observing mixed admission must retain unchanged closed
workers, reacquire only active workers under a new acquisition ID and
prove aggregate idle before worker mutation. Reject changed stamps or
membership before another POST. Never replay a completed transfer.

XERJ r5stampfb2645 query r5_open located r5_restore.yml:33. At fa0aaca0
test_interrupted_candidate_readmission failed because the pre-POST
receipt was absent. tasks/r5_restore.yml:21 now records readmission
after the freshness check. .venv/bin/pytest tests/test_reconcile_reload_gates.py
-q --tb=short passed 26 tests, including real Ansible receipt creation
and simulated mixed membership with a changed ownership control.

### Recovery regression check after the readmission change

At 619e97b2, `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_candidate_fence_resume.py -q --tb=short`
passed all three cases in 113.84 seconds. The prepared and committed
receipts recovered with the expected worker, while a changed drain
revision or wrong release failed (tests/test_candidate_fence_resume.py:182–214).
After the second POST failed, the receipt retained only the first worker
and retry completed without repeating that POST (lines 254–361).

Byte comparison against the installed reconciliation controller at
98639b5f matched the test file, filter_plugins/r5.py and the candidate_fence,
r5_drain, r5_candidate_barrier, r5_candidate_close and r5_restore task files.
The tests ran in the checkout with temporary receipts and simulated gateway
responses. Live candidate replacement and restoration remain unverified.

### In-process rescue during readmission

When a present run enters production rescue with a retained fence and
a private receipt, recover from the receipt even though candidate_state
is still present. After one worker reopens, verify the retained stamp,
close only the reopened worker and require aggregate idle before rollback.
A changed stamp must stop rescue without overwriting the receipt.

XERJ r5stampfb2645 search r5_open identified r5_restore.yml:33.
At 63bef296 tasks/r5_restore.yml:22–35 saves the receipt before opening
workers, while playbooks/candidate.yml:174 re-enters the fence in rescue.
The extended test_checkpoint_survives_second_worker_failure failed on the
stale fence path before tasks/candidate_fence.yml:44–71 changed. The same
test then passed with a simulated reopened worker and a changed-stamp
negative control. Running tests/test_candidate_fence_resume.py with
pytest -q --tb=short passed all three cases in 114.20 seconds.

### Live candidate prerequisites at 594d2866

A read-only Ansible check limited to ai-5820-01 found the model path
readable as root and the configured Podman image present in the runtime
store for qwen36-lead, qwen36-stackb, qwen38-lead, devstral-small2 and
glm47-flash. Both production service PIDs and worker process names matched
the protected baseline. No image was pulled or worker stopped.

For qwen38-lead only, run sha256sum as the runtime account on the GGUF
at inventory/production/host_vars/ai-5820-01.yml:872 under the model
directory at roles/llama_cpp_container/defaults/main.yml:13. The first
90-second check exited 124 without output. With a 240-second deadline
the digest matched the gateway artifact at inventory line 891
(322e194ff79741c7baa497c240f677f54b201b0efab44ca8e50f122b39123482).
Both successful playbooks reported three tasks OK and zero changes.
This establishes local availability and one model hash only. Candidate
startup, routing and restoration still require a live transaction.

### Protect the unaffected Strata service during candidate recovery

The baseline and restored appliance receipts must include every enabled,
running Strata unit alongside the llama.cpp workers. A changed GPU 0
lender PID is expected after restoration. A changed GPU 1 Strata PID
must reject restoration even if the scheduler and inference probes pass.
Use the same legacy and instance selection as roles/strata_worker/tasks/main.yml:8–41.

XERJ strataguardc7eee601 search replaced_service located the identity
comparison at verify_production_recovery.py:80. At c7eee601 the rendered
appliance inputs accepted a changed Strata PID and omitted an enabled
instance. After extending playbooks/verify_candidate_restoration.yml:29–39,
both cases and the entire tests/test_candidate_restore_contract.py file
passed (19 tests). A single appliance baseline request with retries off
and candidate=qwen38-lead on ai-5820-01 confirmed both service PIDs against
the protected baseline. No TLS inference or swap occurred in this check.
Existing single-service baseline receipts cannot establish Strata continuity.

### D410–411 controller receipt validation

Before accepting baseline or restored evidence, require the two production
aliases and the replaced public model recorded by the gateway verifier.
Allow a shared probe when that model is itself an alias. Each requested
model must occur once with observed identity, stop termination, nonempty
content and distinct request hashes. Reject a missing probe, duplicate
or bare pass flag even when the Ansible recap succeeded.

XERJ b12candidate043819 search execute located candidate_recovery.py:71
in the reference snapshot. At 21a50940 the controller accepted seven
malformed receipts and proceeded beyond an incomplete baseline. The
producer now records replaced_model at verify_production_gateway.py:82.
The controller checks the probe set at candidate_recovery.py:75–120.
Earlier receipts without that field fail closed. Use the original pinned
source for any already running transaction.

PATH prepended with .venv/bin, pytest tests/test_candidate_recovery_transaction.py
-q --tb=short passed 20 tests and 22 subtests. A simulated gateway
round trip passed, as did checking the three historical completion fields
with the MiniCPM5 model supplied separately. Neither establishes current
live availability. The 21a50940 pre-swap baseline failed with HTTP 503
during lead inference. No candidate was deployed.

### Reject replay across verification attempts

Generate a fresh probe ID for each baseline and restored invocation,
including every retry of the same transaction. Include it in the actual
inference prompt and verifier output. A copied baseline or prior restored
receipt must fail even if written after the archive step and accompanied
by a successful Ansible recap. Keep the original baseline digest pinned.

XERJ b12candidate043819 search execute located candidate_recovery.py:71
in the reference snapshot. At d60332e0 replaying baseline bytes as a new
restored receipt returned 0 instead of 3. The controller now compares
the per-invocation ID at evaluations/engx/candidate_recovery.py:110,
passed through playbooks/verify_candidate_restoration.yml:85 into the
prompt and result at evaluations/engx/verify_production_gateway.py:65,83.
The transaction test rejects both a baseline copy and a previous retry's
receipt before accepting a fresh one. With .venv/bin first on PATH,
pytest tests/test_candidate_recovery_transaction.py -q --tb=short passed
20 tests and 22 subtests. Two offline renders with simulated HTTP produced
six distinct request hashes. This covers replay of unchanged evidence
under the trusted verifier assumption. No live probes were sent.

### D043 and D405 production host continuity

Production verification writes one baseline and one restoration receipt
per run. Require exactly one appliance before writing either receipt.
Persist its baseline recap hostname before deployment. Deployment, return
and restoration verification must report successful work on that same
host, including controller recovery after an interrupted run. An optional
experiment may run on a separate client.

XERJ b12candidate043819 search execute located candidate_recovery.py:71.
At 16d59fde a two-host baseline followed by single-host recaps returned
success. The first assertions in playbooks/candidate.yml:24 and
playbooks/verify_candidate_restoration.yml:12 now check the target set.
evaluations/engx/candidate_recovery.py:294–308 checks successful recaps
against the recorded hostname. Hostnames refer to inventory aliases.

The transaction file passed 21 tests and 25 subtests during development.
After adding the playbook expression test and placing interrupted baseline
handling before verifier lookup, pytest tests/test_candidate_recovery_transaction.py
-q --tb=short -k 'appliance_guard or predeployment or pins_one_appliance'
passed three tests and nine subtests. Both playbooks passed yamllint and
Ansible syntax checks. These were isolated checks with no live swap.

### D043 and D405 recap consistency

XERJ b12candidate043819 located execute at candidate_recovery.py:71 in
the reference. The final recap parser at evaluations/engx/candidate_recovery.py:132–151
must reject duplicate host rows, including skipped duplicates, and changed
or ignored counts exceeding ok. Unparseable counts must fail verification
without aborting recovery. Reset duplicate tracking at each recap header.
A repeated production baseline hostname must stop before deployment.

### D152 recovery requires successful service observation

XERJ b12obs15088423 located recovery at gateway_breakpoint_observe.py:192.
In evaluations/engx/gateway_breakpoint_observe.py:161–165 and 224–235,
an unsuccessful systemctl show must not contribute a stable sample even
when partial stdout says ActiveState=active. Treat errors and timeouts
as missing unit evidence, record the failure without stderr and allow
the next observation to begin a fresh stability sequence.

### D193/D196 validation result provenance

XERJ b12up192491 located upgrade_target_version in upgrade.yml.
The completion assertion at playbooks/upgrade.yml:249–253 relies on the
result registered at roles/validation/tasks/main.yml:73. An inherited
validation_run can shadow the current result. Reject pre-existing results
before archiving prior evidence or dispatching a transition. Exercise both
upgrade and rollback with a supplied success and failing validation.

### D410 and D412 conflicting response fields

XERJ cand408944521 search production_verified located the gateway verifier at
verify_production_gateway.py:47 in the original snapshot. At 33af38bd line 22
decodes all three HTTP response types. Given conflicting model or drain state
keys, even when the final value matches inventory, reject the response before
printing a success receipt. A single matching value must still pass.

### D413–D414 physical lender identity

XERJ candswap413885 search "replaces gateway worker" located candidate.yml:7.
Given a matching production ID at playbooks/candidate.yml:39–54, require
the proposed worker to use the lender's GPU before any role executes.
A different ordinal must leave both configurations untouched. Matching
ordinals permit the swap. Explicit return must remain available.

### Candidate controller publication at 3331e91a

With the same transaction fixtures from 251288d5 and isolated Ansible,
`python -m pytest tests/test_candidate_recovery_transaction.py -q --tb=short -W error -k 'appliance or production_evidence or recap or direct_runner'`
reported 18 failures including subtests on 1524157d. Both 251288d5 and
the four-file backport passed seven tests and 34 subtests. Fifteen tests
were deselected. The replay covers appliance selection, production evidence
and recap validation in tests/test_candidate_recovery_transaction.py:130–305.

The snapshot receipt matched 3331e91a and both public CAs. The console
binary was unchanged. Both staged units passed systemd verification.
Under both snapshot locks, neither state root had an unresolved transaction
(evaluations/engx/candidate_recovery.py:23,171–188). Ansible updated both
reconciliation units. After daemon-reload both loaded working directories
matched candidate-fix-3331e91a.release-38iu51na, both timers remained
enabled and active and seven backup and watchdog checksums matched.
No candidate swap occurred. Fresh live baseline and restoration evidence
remain outstanding.

### Installed candidate failure and restoration replay

The loaded T5820 controller at 3331e91a supplied the Ansible environment
and archive. The archived playbooks/candidate.yml matched the installed
file byte for byte. With temporary HOME and the test file from bbab0f15,
`timeout 360 "$s/.venv/bin/python" -m pytest tests/test_candidate_failure_execution.py -q --tb=short -W error`
passed 15 tests and 15 subtests in 212.28 seconds.

The localhost fixture checked inventory cleanup, inactivity before removal,
lender GPU and digest mismatches, admission fencing, explicit restoration,
and preservation of failure status after worker, gateway and post-swap
faults. Controller interruption required explicit recovery. Lock contention
and holder death were exercised locally (tests/test_candidate_failure_execution.py:110–389).
File-backed roles replaced live services. This supplies no live baseline
or appliance restoration receipt.

### Durable recovery on installed controller revision 3331e91a

The archive matched the loaded controller's playbooks/candidate.yml and
evaluations/engx/candidate_recovery.py byte for byte. With disposable HOME,
the installed environment and transaction and role fixtures from 57f02fe9,
`timeout 480 "$s/.venv/bin/python" -m pytest tests/test_candidate_recovery_transaction.py -v --tb=short -W error`
passed all 22 tests and 36 subtests in 168.85 seconds.

The tests rejected changed source, incomplete recaps and absent hosts.
Failed verification blocked a new transaction until recovery. SIGINT
restored the fixture with the experiment marked incomplete. After SIGKILL
the surviving Ansible child retained the lock, competing recovery exited
73 and recovery succeeded after release (tests/test_candidate_recovery_transaction.py:378–531).
These transactions used file-backed local roles and temporary journals.
Production baseline and restoration remain unverified.

### D408 and D410–D412 installed restoration contracts

The archive of loaded revision 3331e91a matched both installed
evaluations/engx/verify_production_{gateway,recovery}.py files and
playbooks/verify_candidate_restoration.yml byte for byte. These three
files also matched 99ca596e. With its test file, isolated HOME and the
snapshot's interpreter, `timeout 100 "$s/.venv/bin/python" -m pytest tests/test_candidate_restore_contract.py -q --tb=short -W error`
passed 21 cases in 5.60 seconds.

The fixtures checked appliance topology, admission and registration,
replaced-model routing, drain completeness and barrier ownership.
Conflicting model or state keys raised a duplicate-field error without
printing a success receipt (tests/test_candidate_restore_contract.py:361–378).
HTTP responses and service observations were simulated. The run provides
no new production inference or restoration evidence.

### D150–D153 and D192–D196 controller publication

On 3331e91a, failed service and timer inspections could appear healthy
(tests/test_gateway_breakpoint_observer.py:259–290). Two tests failed and
13 passed. With f16e8625, `python -m pytest tests/test_gateway_breakpoint_observer.py -q --tb=short -W error`
passed all 15. Both upgrade and rollback accepted inherited success over
failed validation (tests/test_lifecycle_workflows.py:168–210). After the
guard at playbooks/upgrade.yml:199–205, `python -m pytest tests/test_lifecycle_workflows.py -v --tb=short -W error`
passed all 35 in the isolated backport tree.

Both controller services loaded qualification-770514a1.release-h6zvm01x.
The build receipt matched the revision and both CAs. The console binary
was unchanged. Both staged units passed systemd verification and differed
only by revision and path. Ansible installed them under both locks after
checking candidate state. Both timers stayed enabled and active. All seven
backup and watchdog checksums matched. No live qualification ramp,
upgrade, rollback or candidate transition was triggered.

### B12 acceptance cross-check at d2048c23

The register and acceptance table have identical sets of 26 B12 IDs.
Both loaded controllers reported 770514a1. Independent acceptance remains
open for every entry.

| IDs | Evidence and remaining work |
| --- | --- |
| D043, D047–D048, D405–D407 | Durable recovery replay above. Fresh live baseline and restoration receipts remain open. |
| D044–D045 | Shared with D100 and D102. Installed scripts/finalize_evidence.py differs in execution markers and target counts. Replay before promotion. |
| D046 | Shared with D402. Lease correction 83020033 awaits deployment. |
| D150–D153, D409 | Observer replay above includes exact release identity, idle counters, deadlines and journal failure. |
| D192–D196 | Isolated lifecycle replay above. No production version transition executed. |
| D408, D410–D412 | Restoration contracts above. Live MS-S1 identity and gateway inference remain unresolved. |
| D413–D415 | Local candidate failure replay above covers lender identity, cleanup and retirement. No appliance swap executed. |

For D046, the installed deployment_fence.py matched its 770514a1 archive.
With isolated HOME and the current test file,
`timeout 60 "$s/.venv/bin/python" -m pytest tests/test_reliability_fence.py -q --tb=short -W error`
passed 44 tests and failed three nested renewal cases
(tests/test_reliability_fence.py:456–490). Replacing only the fence module
with the version backported in 83020033 passed all 47. No live lease changed.

### D044–D046 shared controller deployment

The finalizer on 770514a1 accepted ignored-only target work and a failed
loop item without a subsequent recap. In isolation,
`timeout 120 "$s/.venv/bin/python" -m pytest tests/test_finalize_evidence.py -q --tb=short -W error`
initially failed two cases and passed 31. With the corrections at
scripts/finalize_evidence.py:220,500 all 33 tests and four subtests passed.

Both reconciliation services now load evidence-617d1814.release-k9oogovs.
The installed finalizer and deployment fence matched the tested files
byte for byte. Ansible installed the units under both locks after the
candidate state checks passed. Only snapshot paths and revisions changed.
Both timers remained enabled and active and all seven backup and watchdog
checksums matched. This resolves the three deployment items in the
cross-check above. No production transaction or reconciliation was forced.

### MS-S1 controller evidence around the 16 December PID discrepancy

The user journal for aihost-reconcile-ai-ms-s1-max-01.service recorded
UNIT_RESULT=exec-condition at 01:32:03 UTC. There is no corresponding
01:xx Ansible receipt. The eight available non-simulated runs starting
00:35:05, 02:34:06, 03:35:07, 04:32:06, 05:32:40, 06:30:20, 07:33:30
and 09:32:51 UTC exited zero. Each ansible.log showed successful local
model discovery and direct health checks and no HRX Loom handler execution.

All five revisions shared roles/hrx_loom/tasks/main.yml blob a69025bf.
The only changed Loom task in each log was the fetch, which reports
change on every zero exit (lines 206–228). That result alone cannot
establish a model change. Lines 349–373 test local endpoints. The seven
runs after the 01:55 peer failure do not establish authenticated remote
completion, the cause of the PID change or a replacement worker baseline.

### MS-S1 watchdog coverage on 16 December

The local user journal for aihost-watchdog.service from 01:00 to 02:15 UTC
contained 14 MS-S1 recaps, each reporting zero changes, zero unreachable
hosts and zero failures. The 01:54:22 and 01:56:44 recaps bracket the
01:55:04 peer failure. The restart task heading alone does not indicate
a restart. The operation at roles/inference_health/tasks/recover.yml:42–47
depends on the inspection result selecting a unit.

Between the 01:11:08 and 01:47:26 recaps, systemd recorded 16
UNIT_RESULT=exec-condition events. There is no continuous watchdog
coverage for this interval. These controller records cannot identify
the host process that replaced the protected PID. Retain the original
baseline pending host lifecycle evidence.

### Lease attribution for the 16 December coverage gap

Filtering the controller user journal between 01:10 and 01:50 UTC for
`lease-skip` and extracting only the host argument from each condition
process identified all 16 skipped watchdog invocations. MS-S1 accounted
for 01:13:19 and 01:15:24. T5820 accounted for the remaining 14 from
01:17:27 through 01:45:14. The separate MS-S1 reconciliation condition
also reported a lease skip at 01:32:03.

The shared unit checks each host before launching the play
(roles/inference_health/templates/aihost-watchdog.service.j2:16).
The installed watchdog revision cee03b93 returns skip on an existing
lease at roles/reconcile_controller/files/deployment_fence.py:127–128.
The T5820 skips provide no evidence about concurrent MS-S1 lease state.
These events explain why the watchdog did not run. They identify
neither the holder's operation nor the reason for a worker PID change.

### Shared watchdog lease disposition

The deferral is required by docs/specs/reliability-hardening-spec.md:31.
The installed service matched the entire two-host template rendered from
the watchdog working directory, including both conditions and both locks
(roles/inference_health/templates/aihost-watchdog.service.j2:15–21).
The installed and repository templates matched byte for byte.
`.venv/bin/pytest tests/test_reliability_health.py -q --tb=short -k 'units_and_roles_are_fenced or controller_locks_end_with_tick or ms_s1_canary_isolates'`
passed all three selected tests. Retain shared deferral. A one-host canary
uses a different target list and cannot establish coverage during a skipped
shared tick. This resolves the lease policy question only.

### MS-S1 lifecycle evidence on 16 December 2026

A read-only Ansible check of PID 1 journal fields for
`UNIT=aihost-hrx-loom.service` from 01:10 through 02:00 UTC found a
stop at 01:55:07.143155, a completed restart job at 01:55:07.478428
and a successful start at 01:55:07.479734. This sequence follows the
01:55:04 gateway observation by about three seconds. It establishes an
invocation change but cannot identify the caller or explain the earlier 503.

The subsequent systemctl observation reported active/running with
MainPID 2496064, start time 10:18:12 UTC and NRestarts 0. Its invocation
differs from the 01:55 start. The current restart counter cannot establish
continuity across those invocations. The check changed zero tasks.
Peer inference and approval of a replacement PID baseline remain open.

### Host-local recovery attribution on 16 December 2026

The MS-S1 journal for aihost-hrx-loom-watchdog.service from 01:54
through 10:19 UTC returned four recovery requests and no restart-limit
suppression messages. Driver fault requests at 01:55:07 and 10:18:12
match the manager restart and later process start above to the second.
The intervening requests were gateway failures at 05:18:28 and a driver
fault at 05:38:15. The controller watchdog recaps exclude neither source
of local recovery.

In roles/hrx_loom/files/loom_watchdog.py:56–77 the driver fault label
covers either driver_failure or DATA_LOSS(15) within the invocation's
last 45 seconds. The log precedes try-restart. It establishes the local
watchdog's decision, without identifying which marker occurred or proving
the cause of the 503. Recheck the live invocation before peer acceptance.

### MS-S1 fault markers and invocation continuity

On 16 December the Loom unit journal contained both `driver_failure`
and `DATA_LOSS(15)` at 01:55:03.844799, 05:37:46.157576 and
10:18:08.385250 UTC. The first event precedes the 01:55:04 gateway
failure. Each falls inside the corresponding watchdog's 45-second
window. The 05:18:28 gateway recovery has no matching driver marker.
The timing does not establish the underlying driver cause.

The 15:27 UTC observation still showed active PID 2496064 and invocation
`d11b128e77a4416e9a3c4e698ac878a3` from 10:18:12. No later fault markers
appeared in the six matching journal entries since 01:54 (limit 60).
The installed watchdog and roles/hrx_loom/files/loom_watchdog.py both
hashed to SHA-256
`262feec50ccb49da62b9fb873cdf9afcdfcbda12b97a5e7c2b8c5e4be8162b06`.
This verifies the recovery logic examined above. It leaves authenticated
peer completion untested.

### GPU page faults before all three driver recoveries

MS-S1 kernel 7.0.0-48-generic attributed AMDGPU gfxhub page faults on
0000:bd:00.0 to loom-serve thread amd-numa-0 in three distinct processes.
Each group included SQC (data), PERMISSION_FAULTS 0x3 and ring 24.

| UTC on 16 December | Loom PID | PASID | Page fault records | Loom driver failure UTC |
| --- | ---: | ---: | ---: | --- |
| 01:54:59 | 33717 | 78 | 1 | 01:55:03.844799 |
| 05:37:41 | 1408964 | 152 | 10 | 05:37:46.157576 |
| 10:18:04 | 1485850 | 156 | 2 | 10:18:08.385250 |

Read-only kernel query via Ansible (40 matching lines returned, limit 60)

```sh
journalctl --utc --no-pager -o short-iso -k --since='2026-12-16 01:54 UTC' --until='2026-12-16 10:19 UTC' --grep='Process loom-serve|Faulty UTCL2|PERMISSION_FAULTS|gfxhub.*page fault' -n 60 | sort | uniq -c
```

The first fault affected the protected PID before the 503. Recurrence
across invocations rules out restart alone as a durable fix. The journal
does not distinguish an invalid application access from a driver defect.

### Request size and overlap at the three GPU failures

Read-only analysis of the MS-S1 gateway evidence chain paired every
worker_selected event with its request ID's response_validated or
execution_failed event within 180 seconds either side of each fault.
Field definitions are in orchestrator_runtime/runtime.py:2219–2228.
None of the failed selections reported exact prompt counts.

| Fault UTC | Estimated prompt | Completion cap | Messages | Selected to failure | Overlapping gateway requests observed |
| --- | ---: | ---: | ---: | ---: | ---: |
| 01:54:59 | 59 | 128 | 2 | 4.306 s | 0 |
| 05:37:41 | 73637 | 8192 | 51 | 22.278 s | 0 |
| 10:18:04 | 80586 | 8192 | 87 | 23.639 s | 0 |

The first selection at 01:54:59.542 preceded the PID 33717 kernel event
at 01:54:59.558549 by about 17 ms. The later windows included successful
requests estimated at 73353 and 80352 tokens. All nine observed pairs
were sequential within their windows. Neither a large prompt nor gateway
overlap was common to the failures. These records cannot exclude direct
traffic or retained runtime state. They do not justify lowering gateway
concurrency or context limits as a remedy.

### Loom attention program acceptance

[HRX issue 3624](https://github.com/ROCm/hrx-system/issues/3624) identifies
a stale tile index read repaired in [package b3db17de](https://huggingface.co/loom-fun/Qwen-Qwen4-35B-A3B-loom/commit/b3db17de10560f6b5001dbe9f8297e15a4773de3).
MS-S1 program/llm.loom matched the pre-repair 807a999f file by SHA-256.
Both package revisions have identical asset locks. Verify the chat program
digest before scheduling restart. A revision change alone must change
the unit and trigger the existing guarded handler. A repeat deployment
of the same verified revision must leave the unit unchanged. Retain 64
gateway admissions and the separate wait queue. Verify the installed
program and authenticated remote completion before accepting recovery.

### Authenticated Loom takeover preflight

The health gate at playbooks/inference.yml:142–151 must authenticate
strict loopback health using the host operator credential. Gateway
authentication can be required (orchestrator_gateway/asgi.py:232–235).
Keep the credential off the command line and out of Loom probes. Never
forward it through proxies or redirects. Missing or unusable credentials
cannot establish gateway readiness. Preserve the stopped gateway checks.

### Loom package replacement when weights are unchanged

Loom 0.3.0 model/fetch.py:711–755 checks existing installation documents
and accepts editable programs without a locked source identity. The old
and corrected model cards differ despite identical asset locks. Give each
card revision a sibling installation directory. Fetch, program verification
and the serving unit must agree on that directory. Preserve the unversioned
installation for rollback. Reapplying one revision must reuse its path.

### D408–D412 contradictory worker state

XERJ ahb07drain82173 located worker_detail at runtime.py:649 in the
index. At 168f69c1 orchestrator_runtime/runtime.py:838–859 emits
expected_state only for stopped records. An active worker may omit
that field or return null. An explicit failed or malformed state must
reject restoration even with active drain status and no blocked reason.
Stopped records still require the exact stopped marker.

All three contradictory states produced production_verified=true with
synthetic responses before the change. With the exact comparison at
evaluations/engx/verify_production_gateway.py:46–48,
`.venv/bin/pytest tests/test_candidate_restore_contract.py -q --tb=short`
passed 24 tests. The controller reads this script at playbook invocation
(playbooks/verify_candidate_restoration.yml:71). Existing pinned snapshots
are unchanged. Live READY verification remains open.

### Installed controller verification on 16 December 2026

Both reconciliation units loaded the same 4ee8fde7 snapshot. Its
evaluations/engx/verify_production_gateway.py matched 35071d8b byte
for byte. With temporary HOME and TMPDIR and plugin autoload disabled,
the installed interpreter ran
`.venv/bin/python -m pytest tests/test_candidate_restore_contract.py -q --tb=short -W error -p no:cacheprovider`.
All 22 cases passed, including the three contradictory states. The
backport has two fewer cases than main. The verifier directory, playbook
and test file matched the pinned commit before and after this replay.

The 19:33 UTC MS-S1 invocation selected 4ee8fde7 but skipped on the
controller lock while the watchdog ran. Neither this skip nor the
fixture replay proves live restoration. The staged 1f45d530 Loom
snapshot retains the verifier and passed isolated controller unit
rollback to 4ee8fde7. It has not been promoted.

### Loom takeover requires numeric activity counters

The runtime-only XERJ index ahb07drain82173 lacked the role. At 1b3e26b7
roles/hrx_loom/files/loom_takeover_preflight.py:103–122,159–163,180
coerces JSON false and strings to zero. Given otherwise healthy services,
only numeric zero may establish idle scheduler, engine, slot, model and
server counters. A malformed engine_stats object must not select the
slot fallback. Absent or null engine_stats remains supported.

Seven malformed fixtures previously returned healthy_gateway_idle.
After the change, `.venv/bin/pytest tests/test_hrx_loom_takeover_preflight.py -q --tb=short`
passed 17 cases. Ansible ran the edited script once against MS-S1 with
the 1f45d530 inventory. It returned healthy_gateway_idle for the live
numeric counters. No worker was restarted.

### Offline Loom metrics must prove model-specific inactivity

XERJ ahb07drain82173 did not include the standalone role. At a23f1eda
roles/hrx_loom/files/loom_takeover_preflight.py:78–92 matches model
substrings and reads the last token. Require a distinct model label,
read the sample before any timestamp and reject ambiguous or invalid
samples even alongside an idle series. Preserve exact numeric comparisons
for zero activity and open admission. Negative GPU utilization cannot
establish idle hardware in either path.

Eight added cases failed before the correction. With an additional
offline negative GPU case, `.venv/bin/pytest tests/test_hrx_loom_takeover_preflight.py -q --tb=short -W error`
passed 26 cases. One read-only MS-S1 /metrics request parsed one series
each for active requests, queued requests and admission. This validates
the live format only. The gateway remained online.
