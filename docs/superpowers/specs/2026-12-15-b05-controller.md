# B05 Controller reconciliation

D096 isolates secondary candidate checks under a target-specific directory. D099 and D401 require distinct targets and prepared lock directories before timers start. D097/D397 require a fresh checkout, private dependencies and locked build before atomic publication. Pin newly rendered services to the physical release path. Keep previous releases for active readers and rollback. D098/D398 and D399 require retry after partial bootstrap or build even if tool binaries exist with matching versions. D400 requires scheduled reconciliation to reject HEAD drift before running Ansible. Exercise local Git fixtures and simulated tool failures without touching timers.

XERJ prefix ahfix6133646recon96 found scripts/run-ansible-snapshot:387 (indexed as runner.sh). Checked the original roles/reconcile_controller/tasks/main.yml:35–98,121–164 and templates/aihost-reconcile.service.j2:10–25. Four new tests initially failed. After implementation and an additional wrong-HEAD test, .venv/bin/pytest tests/test_reconcile_reload_gates.py -q --tb=short passed 20 cases. Local Ansible async publication and service path selection passed with a temporary Git repository and simulated bootstrap and Cargo commands. Shell and playbook syntax passed. D096–D099 and D397–D401 are Green locally pending independent review and installed verification. Legacy directories are exchanged with a symlink using Linux renameat2. The previous tree remains at the sibling .previous path. Subsequent releases retain their physical paths for running services. Roll back by redeploying the previous commit. No automatic removal of prior releases.

## D100–D103 Evidence finalization

D100/D044 require the collection target to appear in the recap. D101 requires an explicit nonnegative JSON integer exit code. D102/D045 require a fresh read of current execution evidence on every finalization. Never treat a previously finalized manifest as execution input for recap selection. Prefer current logged counters and reject contradictory structured evidence. D103 requires the execution limit to equal the declared target. Failures must preserve incomplete evidence and checksums without disclosing untrusted values.

XERJ prefix ahfix6133646final100 located scripts/finalize_evidence.py:367. Checked execution metadata at scripts/run-ansible-snapshot:575–587 and finalization at scripts/finalize_evidence.py:437–466 before changes. Three regression tests failed initially. After changes, .venv/bin/pytest tests/test_finalize_evidence.py -q --tb=short passed 23 tests and four subtests. Coverage includes eight invalid metadata variants, an unrelated host, and repeated finalization with and without supplied counters. Structured execution recaps remain supported when the log has no host counters. D100–D103 and duplicate D044/D045 are Green locally pending review and installed verification.

## D402–D404 Deployment fence

D402/D046 require a maximum-duration lease to survive a backwards wall clock adjustment. Bound new host leases by elapsed boot time, including suspend, and honor legacy expiration timestamps. D403 keeps the old golden state and candidate recoverable under the owner lock until promotion commits. Restore on publication failure and recover interrupted promotion before serving any operation. D404 cancels only the current reservation on controller preflight failure, preserves earlier ownership on failed renewal, and propagates the failure before staging any pins.

XERJ prefix ahfix6133646lease402 resolved roles/reconcile_controller/files/deployment_fence.py:45. Reviewed the original lease expiry and promotion at lines 65–74 and 102–107 and tasks/reliability_fence.yml:47–85. Seven initial failures and one additional post-staging cancellation failure were reproduced. After fixes, .venv/bin/pytest tests/test_reliability_fence.py -q --tb=short passed 29 tests. A temporary localhost Ansible fixture simulated active service output, executed the rescue script on disposable paths and confirmed an unsuccessful play with no remaining reservation. Site syntax and diff checks passed. D402–D404 and duplicate D046 are Green locally pending independent review and installed verification. The initial promotion journal was boot-local in /run. See the cross-boot follow-up below. No reboot or live deployment was tested.

## D100–D103 contradictory execution evidence

Given structured success and a current log with no counters and an explicit
Ansible no-hosts result, reject the run. A callback-only log without such a
contradiction may still use valid structured counters. Reject malformed
structured counters even when Python compares them equal to logged integers.
Keep valid logged counts for diagnosis and preserve incomplete checksums.

XERJ def parse_recap under ahfix6133646final100 located the original parser
at scripts/finalize_evidence.py:196. Both new cases returned success before
the change. Lines 241–242 and 402–406 now reject these contradictions.
The targeted file passed 27 tests and four subtests.

## D402 legacy renewal

Given an active wall-clock-only lease, renewal by its owner must preserve
the longer of the requested duration and the time remaining on the legacy
lease. Convert that remaining interval once to boot time. Subsequent wall
clock jumps must neither shorten nor extend the converted deadline.

XERJ def run under ahfix6133646lease402 identified the original method at
deployment_fence.py:60. A short renewal incorrectly returned allow before
legacy expiry. Lines 117–125 now preserve the remaining interval.
All 30 targeted tests passed. A separate forked child exited immediately
before lease deletion. The parent recovered the prior pins and override on
check, then promoted successfully under the original owner.

## D400 scheduled recovery preflight

The primary service must reject a different clean HEAD before candidate
recovery can invoke Ansible. Render the unit and exercise the first start
precondition on matching and mismatched commits in a disposable repository.
Keep the runner's independent check. XERJ ahfix6133646recon96 identified
runner.sh:402, verified at scripts/run-ansible-snapshot:402–406. Recovery
precedes the runner at roles/reconcile_controller/templates/aihost-reconcile.service.j2:19–25.

## D045/D102 interrupted follow-up play

After a completed recap, a later Ansible play or task banner requires a new
completed recap. Repeated finalization must reject an interrupted follow-up
even when the structured counters still match the earlier run. Preserve
checksums and omit task details from failure reasons. A completed follow-up
must still aggregate both sets of counters. XERJ ahfix6133646final100 found
the original status classifier at finalize_evidence.py:389. The current
parser at scripts/finalize_evidence.py:200–244 stops collecting counters
at a new play banner.

## D404 overlapping preflight renewals

Given an active manual deployment and two subsequent preflight reservations,
cancelling the newest and then the intermediate reservation must restore the
exact original lease and deadline. Preserve staged pins and refuse scheduled
execution until that deadline. A stale cancellation must have no effect.
XERJ ahfix6133646lease402 located the preflight contract at
reliability_fence.yml:9. The current reservation code at
roles/reconcile_controller/files/deployment_fence.py:126–139 drops the prior
rollback record on a second renewal.

D099 local startup replay must execute the rendered secondary lock preflight at timer activation on a clean controller and a second pass. Excluded targets must remain untouched. Replace only the system manager call in the selected tasks.

D099 replay in tests/test_reconcile_reload_gates.py:291 exercised the secondary task loop and rendered service lock argument. The baseline returned 255 (invalid controller lock). Both current passes succeeded, with mode 0700, no excluded target and zero changes on the second pass. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_reconcile_reload_gates.py -q --tb=short` passed all 22 tests. This checks the actual lock condition at the activation step without invoking a system manager.

### D098/D398/D399 same-revision reuse

Given a successful controller publication, replacing a generated executable with a different file that passes the same version check must invalidate reuse before the replacement runs. Rebuild in a fresh checkout. Preserve the prior release on failure and reuse the repaired release on the next pass. Existing revision-only markers require one rebuild to record the validated bytes.

Both fixture variants at tests/test_reconcile_reload_gates.py:247 returned success before correction. roles/reconcile_controller/files/prepare_snapshot.py:16–25,65,84 records SHA-256 for both generated executables and the pinned revision. The existing marker is compared before version probes. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_reconcile_reload_gates.py -q --tb=short` passed 23 tests. The temporary Git fixture confirmed neither replacement executed, failed rebuilds left the prior path selected and a successful rebuild converged. This local receipt checks reuse at preparation time. It does not attest installed dependencies or subsequent timer execution.

### D102 interrupted initial execution

Given structured success and a replacement log containing an Ansible execution banner or fatal task result, finalization must require actual host counters after the execution, even if the log ends at an empty recap header. A structured callback without execution banners remains supported. Multiple plays sharing one completed recap remain valid. Keep private task text out of finalization reasons.

tests/test_finalize_evidence.py:964 initially observed exit 0 for an interrupted initial play. scripts/finalize_evidence.py:200–247 now clears pending execution only when the first parsed host follows the recap header. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_finalize_evidence.py -q --tb=short` passed 29 tests and four subtests, including eight incomplete log variants, the shared recap control and callback-only evidence.

### D403 recovery across boot boundaries

Given promotion interrupted after golden replacement or after override removal, when boot-local state disappears, the first fence operation must restore the previous golden file (including original absence) and provisional override without reviving an owner. A completed promotion must survive the same loss of runtime state. Persist only pin data alongside the configuration. XERJ ahfix6133646lease402 resolved the original run method at deployment_fence.py:65.

Four interrupted promotions lost rollback state on simulated runtime loss before correction. A subsequent failed final directory sync also allowed scheduled execution before recovery. roles/reconcile_controller/files/deployment_fence.py now writes a pin-only journal alongside golden pins, syncs before mutation and after publication, and restores the lease and journal on a failed commit sync. tests/test_reliability_fence.py:356 onward verifies the two interruption boundaries with and without initial golden pins, final sync failure, successful retry and legacy journal recovery. `.venv/bin/pytest tests/test_reliability_fence.py -q --tb=short` passed 37 tests. Temporary directory removal simulated boot-local state loss. No physical reboot or power loss was exercised.

### D101 interrupted execution metadata

A successful recap written before the runner records its exit status cannot establish completion. The initial ansible-run.json must omit the terminal code until the exit handler publishes it. Re-finalizing after an explicit successful exit must then accept the same valid recap.

XERJ ahfix6133646recon96 located the exit handler in runner.sh:200. scripts/run-ansible-snapshot:207 records the result and :583 previously prefilled zero. tests/test_finalize_evidence.py:971 reproduced exit 0 before the handler ran. After removing the premature value, the isolated file passed 30 tests and four subtests.

## Controller release trust material

Before publishing a snapshot, include only the public gateway CA for each
configured controller target, including peers on single-host deployments.
Reject missing, malformed, linked or mixed private material. Reuse requires
matching source and installed CA bytes, recorded alongside tool hashes.
A failed refresh must leave the previous release unchanged.

XERJ ahb07drain82173 returned no publish_snapshot match. The original
publisher omitted the ignored certificate in both isolated build cases
at tests/test_reconcile_reload_gates.py:186 onward. The role supplies the
target list at roles/reconcile_controller/tasks/main.yml:67. Its helper
files/prepare_snapshot.py:17–54,113–124 validates the CA files and binds
their hashes to the release before publication. Both live public files
passed validation. All 23 local cases passed with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_reconcile_reload_gates.py -q --tb=short`.

Controller publication of f2dee8d7c4aafbd241c59c882224e34f4c37413c for
both targets completed with 16 successful tasks, five changed and no
failures, rescues or unreachable hosts. Both user services now use
snapshot.release-qc05t947. Both timers were active and neither service
needed daemon reload. Recomputing the ready receipt from both source
CAs and installed executables matched exactly. Git and executable
validation passed. Both service results were exec-condition, so these
checks do not establish a completed reconciliation.

## MS-S1 reconciliation acceptance

The 16:04 UTC primary and 16:31 UTC MS-S1 skips on December 15 were
lease-skip events on the prior pins. Both manual leases and overrides
were absent before the managed run. No lease or lock was removed.
`systemctl --user start aihost-reconcile-ai-ms-s1-max-01.service`
completed on f2dee8d7c4aafbd241c59c882224e34f4c37413c with exit 0.
Controller evidence ai-ms-s1-max-01/2026-12-15T163851Z passed
`sha256sum -c SHA256SUMS` for the manifest, log and run record.
Ansible recorded 169 successful tasks, four changed, 202 skipped
and zero unreachable, failed, rescued or ignored. Loom remained active
at PID 33717 and the gateway remained active at PID 2050059.

## T5820 reconciliation acceptance

`systemctl --user start aihost-reconcile.service` completed on
f2dee8d7c4aafbd241c59c882224e34f4c37413c. The controller record under
ai-5820-01/2026-12-15T164325Z identified reconcile.yml, ai-5820-01,
simulated=false and exit 0. All three files passed `sha256sum -c SHA256SUMS`.
The raw ansible-run.json recap was null. Finalization must derive host and total counts from the current ansible.log, preserve the raw input, and discard stale counts if the log disappears.
Ansible recorded 241 successful tasks, five changed, 182 skipped and
zero unreachable, failed, rescued or ignored. The gateway (2699269),
GPU 0 service and llama-server (716962, 716986), and GPU 1 service and
Strata (716954, 717199) retained their PIDs. After both runs the release
passed validate and the recomputed receipt matched both source CAs and
installed tools. Both services reported Result=success and ExecMainStatus=0.

## Controller recap verification

XERJ located the baseline parser at finalize_evidence.py:196 under ahfix6133646final100.
At f096ea3 scripts/run-ansible-snapshot:584 initializes raw metadata and
scripts/finalize_evidence.py:492–502 assigns the verified recap.
In an archive of 6133646 with the updated test file,
`python -m pytest tests/test_finalize_evidence.py -q --tb=short -k null_runner_recap_requires_current_log`
failed because the second finalization retained 12 successes after the log changed to 13.
On f096ea3 with the new test, the file passed 31 tests and four subtests,
including missing-log rejection, unchanged raw bytes and checksum verification.

For ai-5820-01/2026-12-15T164325Z and ai-ms-s1-max-01/2026-12-15T163851Z,
`sha256sum --quiet -c SHA256SUMS` and validate_manifest_payload passed.
Both captured manifests matched parse_recap on their entire logs, including
all host and total counters. T5820 recorded 241 ok, 5 changed and 182 skipped.
MS-S1 recorded 169 ok, 4 changed and 202 skipped. All other counters were zero.

### D402/D404 cancellation after legacy renewal

XERJ ahfix6133646lease402 found Deployment.run at the original line 65.
At 380df075 roles/reconcile_controller/files/deployment_fence.py:133–159
converts a legacy expiry only for the new reservation. When preflight
fails, restore the old owner with the remaining duration at renewal,
regardless of subsequent wall-clock jumps. A malformed existing lease
must block scheduled convergence without deleting the receipt.

Both test_cancelled_legacy_renewal_preserves_original_boot_deadline cases
and five test_invalid_lease_blocks_scheduled_writer cases failed at 380df075.
The updated fence passed all 44 tests in tests/test_reliability_fence.py.
The clock controls verify the restored owner at 49 seconds and release at
50 seconds, independently of the 1800-second renewal.

### D100/D044 target work after ignored failures

Ansible includes ignored task failures in the host's ok count. Require
ok to exceed ignored on the collection target for both logged and
structured recaps. Preserve a successful target with one real success
and an ignored failure. Other hosts cannot contribute to this decision.

XERJ ahfix6133646final100 search discover_recap located the historical
finalizer at line 367. On f72df188 a localhost play with a single ignored
fail task produced ok=1 ignored=1 failed=0. The regression at
tests/test_finalize_evidence.py:1021 returned success before the change
to scripts/finalize_evidence.py:500. The logged and structured cases now
reject ignored-only work and accept ok=2 ignored=1.

Duplicate trigger review by Codex against the original register:

- D044/D100 (lines 563 and 179) both substitute an unrelated host for the
  declared target. tests/test_finalize_evidence.py:845 changes both sources.
- D045/D102 (lines 565 and 183) both reuse a stale successful recap after
  a failed execution. tests/test_finalize_evidence.py:856 overwrites the
  log after initial success and checks that the current failed count wins.

Both tests reproduced false success against scripts and schemas archived
from 004a1374, parent of 7857cc09. Both passed on the updated checkout.
The full test file passed 32 tests and four subtests. This confirms the
two duplicate mappings locally. Installed verification remains pending.

### D102 interrupted loop result

A failed loop item in a truncated log must prevent reuse of structured
success or an earlier successful recap. Require a subsequent populated
recap, preserving the normal semantics for a completed, rescued failure.
Never include item data in the finalization reason. XERJ def parse_recap
under ahfix6133646final100 found the original parser at line 196. The
current parser at ad938944 scripts/finalize_evidence.py:200–249 recognizes
fatal results but omits failed loop items. Its caller at lines 400–418
falls back to structured success when no recap was detected.

At ad938944 the new test at tests/test_finalize_evidence.py:1042
observed exit zero for a lone failed item. The parser now treats a
failed item as pending execution until fresh counters arrive. Both a
lone failure and a failure after a completed recap stay incomplete.
A completed rescue with matching counters passes. The focused selection
`-k failed_loop_item` passed, followed by 33 tests and four subtests with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_finalize_evidence.py -q --tb=short`.

### D404 nested legacy renewal across controller upgrades

A 036f8e35 renewal may carry a boot deadline while its previous staged
owner has only wall expiry. When a new controller renews again, convert
every still-live ancestor to the boot clock before saving the rollback
chain. Drop expired ancestry. Cancelling both renewals after a wall step
must restore the original staged deadline, without extending or shortening
it. XERJ def run under ahfix6133646lease402 located deployment_fence.py:60.
At f68df3e7 the conversion at lines 149–165 only covers the immediate owner.

A staged receipt expiring at wall time 160, renewed at wall 110 and
boot 500 by 036f8e35, then renewed by f68df3e7, allowed scheduled work
at boot 501 after cancelling both renewals at wall 99999. The tests at
tests/test_reliability_fence.py:453 onward reproduced early loss, late
release and revival of an expired owner. convert_lease_deadlines in
roles/reconcile_controller/files/deployment_fence.py:74 now handles the
whole chain on renewal. All three nested tests passed and
`.venv/bin/pytest tests/test_reliability_fence.py -q --tb=short`
passed 47 cases after refactoring. No host clocks or live leases changed.
