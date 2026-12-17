# Defect acceptance ledger

The local register and remediation plan dated 2026-12-15 define the scope. Batch links open the committed specifications. The baseline is `6133646`. The original source inventory covered `5a57894`. The latest test reference audit covers `2264caf3`.

Each row identifies the implementation revision and, where different, the commit touching the regression file. D154 uses the existing provider tests. Changes to test infrastructure can themselves be the implementation. Historical working-tree observations below describe the original reproductions. Green records local behavior. Independent review, per-case replay evidence and installed acceptance remain open wherever unconfirmed.

## Deployment evidence on 15 December 2026

Controller runs from `8bb5db8` completed with 9 successful tasks for MS-S1 and 10 for T5820. The gateway activations completed with 105 and 110 successful tasks respectively, with no failed, unreachable or rescued tasks. The local play recaps are in `aihost-controller-8bb5db8/{ai-ms-s1-max-01,ai-5820-01,activate-ms,activate-t5820}.log` under temporary storage. Both gateways accepted the 48-file digest below. Authenticated health returned HTTP 200 after activation. The T5820 check showed all three workers active and healthy. This establishes startup and admission health only. Later monitoring, watchdog and canary changes require separate rollout evidence.

### B22 installed evidence on 15 December 2026

Grafana inventory revisions `c58a978` and `14995f0` restrict management access to private networks and OTLP to the two gateways. The production VM reported default deny inbound. Both peers reached TCP 4318. The provisioned inference dashboard stored the Workers healthy zero fallback. The live evaluator reported all 55 rules healthy after reload.

The first three tasks of `roles/observability/tasks/aiops.yml` at `14995f0` installed the independent journal notifier on Grafana. The timer was active and the 13:44:02 UTC service invocation exited successfully with no current outage. Installed SHA-256 values matched the source and port-8880 render.

| Artifact | SHA-256 |
| --- | --- |
| aihost-notify-outages.py | `3a56a593cdb260ac820fb37efeb5e9bc041f93e3b39308610afca29129ff0d51` |
| aihost-outages.service | `d1a93217c6b406a28d67f4d6b9151f7cfa4e371fca3dc45bd6df5c6408f70848` |
| aihost-outages.timer | `8b987365d7bb5df8a83cb1f915cb653b9bb262001174b9fb26d91b7a3695fd78` |

`.venv/bin/pytest tests/test_observability_as_code.py -q --tb=short` passed 18 tests. Replaying `test_gateway_outage_notifications_without_gateway` against the installed script with an isolated directory and four synthetic loopback replies verified firing, duplicate suppression, preservation on evaluator error and resolution. A real outage, external delivery and automated recovery were outside this replay.

### D295 controller watchdog replay on 15 December 2026

The scheduled controller invokes `playbooks/recover.yml` and the inference health role. The 13:44:57 UTC journal recorded `lease-skip` before execution. No production restart or readmission was exercised.

Using the same test file from `0d4bb52` in an isolated directory, run `python -m pytest tests/test_reliability_health.py -q --tb=short -k 'defers_busy or invalid_drain_receipt'`. With `roles/inference_health/files/watchdog.py` from `34582b1`, both busy stages raised an idle-proof error and three invalid receipts returned a restart candidate. All five passed after substituting the deployed code containing `07d33ae`. The installed watchdog SHA-256 was `a5871e2e6a620377319b003b5d59059780f1edaff003bf0ba1a554b9750e6258`.

In the T5820 controller snapshot, `PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest tests/test_reliability_health.py -q --tb=short -p no:cacheprovider` passed 38 tests with simulated gateway replies. Independent review and live recovery acceptance remain open.

### B23 incident replay on 15 December 2026

At `a3ebd07` all five installed commands resolved to the checkout and matched the T5820 controller snapshot. The two user services and two timers matched the role files. The loop exited 0 at 13:44:55 UTC and the synthetic canary at 13:45:23 UTC. These exits establish execution only. No live incident was initiated.

Use `python -m pytest tests/test_aiops.py -q --tb=short` with the current tests in isolated source trees. Exclude missing modules, missing fixture helpers and unsupported CLI flags from behavioral failure counts.

- D220 and D224 at `d644d6b`, select `-k 'delayed_firing or truncated_reservation_tail'`. The correlator reopened a resolved event and the audit reader raised JSONDecodeError. Both tests passed with the runtime changes in `345bf96`.
- D221, D222, D225, D473, D474 and D476 at `09503df`, substitute only the newer `scripts/aiops-rca` to supply report headers for the fixture. Select `-k 'changed_cause or triage_failures or retry_dispatch'`. Three changed-cause cases skipped fresh analysis, four failures returned success, one RCA timeout escaped and four subsequent retries skipped dispatch. All 12 passed with the updated loop.
- D226 at `09503df` already included the runtime policy. The busy CLI still recorded reserved then failed. The CLI in `8dfe383` passes availability before reservation, yielding only controller_busy. D475 is covered by the legacy report replay below.

The checkout lacked httpx2. Install the two hash-pinned httpx2 and httpcore2 lines from `requirements-quality.lock` into an isolated directory with pip --require-hashes --no-deps. With that directory on PYTHONPATH, `.venv/bin/pytest tests/test_aiops.py -q --tb=short -W error` passed 76 tests. Independent review and end-to-end incident delivery remain open.

### D475 and local notification follow-up

At `6133646`, `tests/test_aiops.py::test_changed_cause_rechecks_legacy_approval_before_dispatch` observed a direct remediation attempt using a worker approval after reclassification to a GPU driver fault. The same test at `eaaabc1` regenerated the RCA and honored its veto. The command stub captured all dispatch attempts. No worker was restarted.

A separate delivery gap remained at `eaaabc1`. Without AIOPS_NOTIFY_URL the controller removed the retry message silently. Require the loop to write the summary to stderr before removing it. The controller routes stderr to its journal. A transient user unit invoking the installed notify function emitted a synthetic message at 13:49:39 UTC on 15 December. The 78 tests in tests/test_aiops.py passed with warnings treated as errors and the pinned HTTP dependencies. External delivery was unconfigured and was not exercised.

### B23 worker watchdog replay on 15 December 2026

In an isolated export of `6133646` containing scripts, orchestrator_runtime, orchestrator_gateway and orchestrator_contract, use `tests/test_worker_watchdog.py` from `e993a85`. The command below produced 21 failures, two passing controls and 28 deselections.

```sh
python -m pytest tests/test_worker_watchdog.py -q --tb=short -k 'restart_limit_retries or draining_requires or partial_engine or invalid_stall or failed_drain_waits or once_exit or once_fails or continuous_watchdog'
```

| ID | Baseline evidence | Acceptance in the installed snapshot |
| --- | --- | --- |
| D007 | One alert without isolation | Failed drain, successful retry on the next pass, then one alert |
| D008 | Four readiness cases, four incomplete engine readings and nine invalid sample cases failed. The malformed exponent raised ValueError. | Preserve drain on incomplete evidence and retain valid independent worker readings |
| D010 | Twelve drain calls for two workers in one pass | One attempt per worker in each of two passes |
| D011 | Both a cycle exception and an evidence append failure returned zero | Exit 1 on either error, retain success and continuous retry controls |

The T5820 snapshot matched the checkout byte for byte for the test file, `scripts/worker_watchdog.py`, `orchestrator_runtime/watchdog.py` and `orchestrator_runtime/health.py`. In that snapshot, `TMPDIR=/dev/shm PYTHONDONTWRITEBYTECODE=1 PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_worker_watchdog.py -q --tb=short -p no:cacheprovider` passed all 51 tests. The tests use simulated worker operations. The installed `aihost-worker-watchdog.service` was disabled and inactive as specified by `playbooks/reconcile-controller.yml:14–16`. Scheduled production recovery uses the separate inference_health role. Its live acceptance and independent review remain open.

### D296 and D297 recovery evidence on 15 December 2026

Using `tests/test_reliability_health.py` from `ca1158f` and the isolated `roles/inference_health/files/watchdog.py` from `6133646`, run `python -m pytest tests/test_reliability_health.py -q --tb=short -k 'readmit_rejects_unproven or missing_observation'`. All eight cases failed.

- D296 at tests/test_reliability_health.py:261–270. The baseline accepted older, equivalent-offset, timezone-free, malformed and null timestamps. The installed code rejects each before a second gateway request.
- D297 at tests/test_reliability_health.py:273–287. The baseline discarded pending ownership on three incomplete observations. The installed code preserved the receipt and readmitted on subsequent fresh evidence.

The installed T5820 snapshot passed all 38 tests with `PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest tests/test_reliability_health.py -q --tb=short -p no:cacheprovider`. The 13:51:06 UTC scheduled invocation skipped under lease. Two separate authenticated read-only health requests using the installed Gateway client returned HTTP 200. MiniCPM, Strata and Loom were active and healthy with observations aged 4.1, 4.3 and 2.4 seconds respectively. None had a pending recovery record. No live drain or readmission was attempted.

### B06 activation helper acceptance on 15 December 2026

Both hosts reported an accepted receipt for their respective gateway release with digest `02dccd55956bacfb86e9eaeb857c5df825a741f2158522a7a1747d807f8852da` and no pending journal. Ansible fetched `/usr/local/libexec/aihost-gateway-activation` from each. Both files matched each other and the checkout at `2a3f331`, SHA-256 `207d204f67ee2cd9bb5c37f309f74f160c78316018b5122a76f1442cde2019b2`.

Use the tests from `2a3f331` with a temporary `roles/orchestrator_gateway/files/gateway-activation.py`. Run once with the helper from `6133646` and again with the fetched bytes.

```sh
python -m pytest tests/test_gateway_activation_journal.py -q --tb=short -k 'first_install or async_same or delayed_restore or malformed_history or partial_receipt or nonfinite_receipt or impossible_receipt or restored_receipt or rechecks_after_health'
```

| ID | Baseline failures | Verified behavior with installed bytes |
| --- | ---: | --- |
| D514 | 2 | Retain first-install files until inactive and preserve the journal on timeout Installed T5820 activation-helper temporary-unit check passed 17 Dec 2026 (first-install stop timeout preserved pending journal and files after 30s). |
| D515 | 2 | Wait for a replacement invocation and recheck service state after health Installed T5820 activation-helper temporary-unit check passed 17 Dec 2026 (rollback replaced invocation and restored baseline). |
| D516 | 6 | Reject changed baseline content or mode and recheck target identity after health Installed T5820 activation-helper temporary-unit check passed 17 Dec 2026 (restored bytes/modes verified; tampered baseline rejected manual_attention). |
| D517 | 11 | Recover despite malformed history and reject partial, nonfinite or phase-incompatible receipts Installed T5820 activation-helper temporary-unit check passed 17 Dec 2026 (malformed last.json recovered to restored). |

The interrupted restored-receipt cleanup control passed on both revisions. All 22 selected cases passed with the installed bytes. In the checkout, `TMPDIR=/dev/shm PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_activation_journal.py -q --tb=short` passed 38 tests. Service operations were simulated. Production journals were read only. Independent review remains open.

### B05 fencing replay on 15 December 2026

Both installed controller snapshots matched `ba546b5` for deployment_fence.py, lease_condition.py, tasks/reliability_fence.yml and tests/test_reliability_fence.py. In an isolated export of the first three files from `6133646` with the current test file, run:

```sh
python -m pytest tests/test_reliability_fence.py -q --tb=short -k 'maximum_lease or promotion_failure or failed_preflight or interrupted_promotion'
```

- D402 and D046 describe the identical 7200-second lease with a one-second backward clock step. The baseline returned allow at 99 after reservation at 100. The current test at tests/test_reliability_fence.py:251–256 verifies skip, rejects scheduled access and allows expiry at 7300. The additional live-clock fixture requires a newer API and contributes no baseline failure.
- D403 reproduced four failed promotion attempts that changed golden pins and four interrupted promotions that lost the old state when the simulated runtime directory disappeared. The current tests check restoration, including original absence, and successful retry.
- D404 reproduced incorrect ownership after cancelling a renewal. A separate local Ansible replay used a temporary inventory alias, local connection, disposable runtime and configuration paths, and a systemctl stub reporting active. Both plays exited 2 without staging pins. The baseline left its reservation. The installed version ran the rescue once and removed its reservation before failing.

The T5820 snapshot passed 37 cases with `PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest tests/test_reliability_fence.py -q --tb=short -p no:cacheprovider`. The tests used temporary state. No production lease, clock or pin was changed. Physical reboot and independent review remain unverified.

### B05 controller pins and R5 readmission on 15 December 2026

The installed snapshot test run had 21 passes and two stale checks. The restart
test assumed HTTP 200 only and the readmission fixture omitted the health
filter. The predicates at roles/orchestrator_gateway/tasks/restart.yml:30–36
and tasks/r5_restore.yml:11–15 use filter_plugins/r5.py:37–74. The updated
fixture exercises both caller scopes, including rejection of an unexplained
503, stale health, lost drain ownership, queued work and a failed gateway.
The gateway also rejects a previous release. The historical XERJ lookup
for r5_ready under ahfix6133646recon96 missed, so these references were
checked directly at 1b6b8b1.

On 6133646 with schemas present, the isolated test_runner_rejects_clean_wrong_commit_before_playbook
(-k runner_rejects) logged one fake playbook invocation despite the mismatched
pin and then exited 66 during recap parsing. The corrected runner rejects it
before invocation with 65. The current checkout passed all 23 cases with
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_reconcile_reload_gates.py -q --tb=short`.

Both inactive user units supplied revision 1027fd7d0b7eddf174fe49cc10ec3c1b818e38ec
and distinct working directories. For each, validate and readiness_record
(roles/reconcile_controller/files/prepare_snapshot.py:16–37) confirmed a clean
pinned checkout, executable version checks and both recorded hashes. The
secondary lock directory had mode 0700. Concurrent live publication remains
unverified.

### B05 and B12 finalization replay on 15 December 2026

For D100–D103 and duplicates D044/D045, run `python -m pytest tests/test_finalize_evidence.py -q --tb=short`
with scripts, schemas and tests/fixtures/schemas from 6133646 and the test
file from d73e587 in a temporary tree. The baseline passed 20 tests and four
subtests. All ten functions at tests/test_finalize_evidence.py:826–990 failed.
Nine returned success for at least one invalid execution. The remaining case
at line 917 rejected a boolean counter but discarded the logged recap.
The unrelated host and replaced log cases at lines 845 and 856 reproduced
both duplicate triggers. The runner initializer at line 972 certified success
before receiving an exit status. The fix is 7857cc0.

Both systemd working directories at 1027fd7 matched d73e587 byte for byte
for the finalizer, CLI, runner, contract validator, schemas and test file.
In each directory `PYTHONDONTWRITEBYTECODE=1 PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_finalize_evidence.py -q --tb=short -p no:cacheprovider`
passed 30 tests and four subtests. This exercised installed code with temporary
execution records. No scheduled deployment was triggered.

### B03 installed gateway restore on 15 December 2026

The gateway backup service working directory matched e53e3df for the backup
and restore helpers, runtime evidence module and restore test file. In that
directory `PYTHONDONTWRITEBYTECODE=1 PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_restore_qualification.py -q --tb=short -p no:cacheprovider`
passed all 32 cases. XERJ legacy_attachments under ahfix6133646restore03
located the historical attachment test at tests/test_gateway_restore_qualification.py:76.

With the installed interpreter and warnings as errors, verify_snapshot
(evaluations/backup_gateway_state.py:31) passed before and after restoring
20261214T000352Z-4cf25343f3c7 into a new temporary directory.
The two verified manifests matched. The probe at
evaluations/qualify_gateway_restore.py:232–265 extended 101770 records to
101771 with continuity preserved and valid state JSON. Two legacy attachments
were present, one attested by genesis. The temporary copy was removed.
This covers non-secret gateway state only. Vault recovery is separate.

The 00:01 UTC scheduled backup failed importing httpx. The currently installed
helper passed `PYTHONPATH="$PWD" .venv/bin/python -W error evaluations/backup_gateway_state.py --help`.
At 14:02 UTC `systemctl --user start aihost-gateway-backup.service` ran the
installed unit on demand. It exited 0 at 14:03:39 UTC. The last 50 journal
entries and directory listing confirmed seven snapshots retained, with only
20261208T000436Z-88ff1bf383c4 pruned. The timer remained active.

For 20261215T140212Z-096329fbcdb5 the receipt matched the T5820 host, the
installed runner SHA-256 and the full 48-file gateway release digest below.
The installed verify_snapshot checked inventory, hashes, state, attachments
and chain. Count and head matched the receipt. A temporary restore appended
one probe to 103617 records, preserving continuity and valid state JSON.
Two legacy attachments were present, one attested by genesis. This verifies
the managed backup and restore path on demand. The next timer run was not
observed.

### B03 Vault exporter deployment on 15 December 2026

D036/D218/D281 and D217/D282 use d644d6b. The installed controller still had
609e7387abcd17493d30490fb8c76faca4b7087eb82415ccccbf8ac7c7b15fec.
The default environment rendered byte-identically to the installed file
(D283). `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_vault_snapshot_backup.py -q --tb=short`
passed 15 tests. With reconciliation inactive, the localhost backup-tagged
Ansible task from roles/vault_snapshot_backup/tasks/main.yml:27–34 ran
in check mode, applied once and reported zero changes on repeat. The task
added syntax validation and backup for this deployment. The sibling rollback
copy ending in 14:04:40~ matched the old hash. The installed script matched
d3d4d8839edd91836a17986c0cf829229b20c0881d432ac6221e83f375759890.
No credentials, units or Vault server configuration changed.

`sudo -n systemctl start vault-encrypted-raft-backup.service` exited 0.
Status and the last 50 journal entries showed uploaded_verified at 14:04 UTC
for vault-raft-20261215-c1b1bd8ec2e24f459855833b1571c44c.snap.gpg
(44499 bytes), distinct from the earlier daily object. The timer was active.
The exporter validated the Raft archive, encrypted it, downloaded the NAS
copy, decrypted it and compared its digest. Isolated Vault restoration and
sealed checksum verification remain open.

### B03/B04 independent NAS retrieval on 15 December 2026

For D036/D218/D281, a separate read-only SMB3 retrieval found both the
daily object (44501 bytes) and the new UUID object (44499 bytes). Each size
matched its own service journal entry. The check used a private temporary
directory on /run tmpfs, GPG with the existing controller passphrase file
and plaintext in memory. Cleanup was confirmed. This establishes retrievability
of both objects. No pre-rollout ciphertext digest was available for the daily
object.

For D217/D282 the installed validate_snapshot at
roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py:77–126
accepted both decrypted archives and rejected both copies truncated by
eight gzip trailer bytes. Both had nonempty SHA256SUMS.sealed members.
Only the ordinary checksums were verified. The controller credential path
does not exercise offline custody. The only Vault server in
inventory/production/hosts.yml:14–19 is production. The isolated target
and unseal procedure for docs/security/issue-4-vault-gap-and-design.md:111–123
remain outstanding. No restore or unseal request was sent to production.

### B04 credential recovery on 15 December 2026

D292/D293 baseline 6133646 lacks main, so three entry-point errors were
excluded. XERJ def rotate under ahfix6133646rotate292 found the shared
function at line 53. In temporary directories with synthetic monitoring
and workload tokens, rotate staged both at A, accepted monitoring alone
at B despite pending A, then after staging both at B allowed A to change
the workload token. At c5c2b88 both invalid calls raised ValueError and
the replay preserved the token (playbooks/files/rotate_clients.py:91–115).
No live client rotation was performed.

The T5820 controller working directory matched the checkout for the helper,
rotation play, backup tasks and test file. There
`PYTHONDONTWRITEBYTECODE=1 PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_ops_dr.py -q --tb=short -p no:cacheprovider`
passed 14 cases.

For D294 the existing installed AppRole files lacked a verification marker.
A temporary localhost Ansible play supplied the existing SHA-1 checksums
from stat with no_log and unchanged flags to the three tasks at
roles/vault_snapshot_backup/tasks/main.yml:118–152 with run_now false.
The service exited 0 and the journal confirmed uploaded_verified for
vault-raft-20261215-4d26258a33b247db91f80a57c9ad06e4.snap.gpg.
The role recorded the marker. Repeating the play changed nothing and skipped
both export and publication. Both credential files and the marker were
root:root 0400. No AppRole issuance or production interruption was performed.

### B04 worker migration and rollback on 15 December 2026

D289–D291 were replayed with tests/test_vault_platform_credentials.py from
f84e300 against the 6133646 role and T5820 inventory. The filter
`-k 'production_worker or rollback_uses or rollback_replace or migration_ or rollback_detects or metadata_failure or gateway_restart_uses'`
selected 14 failures. Thirteen reproduced the retired slot, ownership,
metadata, cleanup and undetected drift failures. The remaining TypeError
was excluded. A separate stub of http_status recorded no key through the old
wait_until_healthy interface and the supplied synthetic key after 6b2a724.
The restart caller reads the active operator file at
roles/vault_platform_credentials/files/aihost-vault-apply-credentials.py:390–393.
XERJ rollback under ahfix6133646platform289 located the related failure case
at indexed tests/test_vault_platform_credentials.py:220.

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_vault_platform_credentials.py -q --tb=short`
passed 31 cases. Ansible check mode on ai-5820-01 with the credentials tag
and only roles/vault_platform_credentials/tasks/main.yml:166–183 reported
ok=2 changed=0. The installed helper SHA-256 was
7f7a47d2451cc79ee001b22555b96f5224ccf940f2198bac7db4d1e8ffcbe327.
The root-owned helper and rendered config had modes 0750 and 0600.
GPU0 and Strata main PIDs matched 716962 and 716954. Rollback was exercised
with disposable files only. No live credential change or restart was needed.

### B04 initialization and recovery replay on 15 December 2026

For D284–D288, `python -m pytest tests/test_vault_post_init.py -q --tb=short`
with the 434d3bf test file and 6133646 role returned 12 failures and 15 passes.
Two missing helper attributes were excluded as baseline evidence. The old
implementation called the mocked initializer on ambiguous health, accepted
blank material, missed parent syncs, allowed concurrent publication to be
overwritten, required bootstrap files for existing records and reported no
change after unseal. XERJ def initialize under ahfix6133646init284 located
the old entry point at vault-init-handoff.py:131. See the corrected checks
at roles/vault_post_init/files/vault-init-handoff.py:73–91,145–153 and
vault-post-init.py:253–268.

Both controller working directories matched 434d3bf for the two helpers,
post-init playbook and tests. In each directory
`PYTHONDONTWRITEBYTECODE=1 PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_vault_post_init.py -q --tb=short -p no:cacheprovider`
passed 27 cases. Each installed vault-init-handoff.py was also run twice with
`--resume-record --vault-addr unused --vault-bin /nonexistent --ca-cert unused`
and a private temporary handoff containing only a synthetic record. Both
reconstructed the expected files with mode 0400, preserved the record inode,
returned only the two status fields and reported no change on retry.
These checks exercised offline recovery only. No Vault initialization or
unseal was attempted.

### B07 history and compaction replay on 15 December 2026

D248–D251, D316–D318 and D371 were exercised with the 76e6de7 test file
and 6133646 contract, gateway and runtime packages. The baseline command
`python -m pytest tests/test_responses_endpoint.py -q --tb=short -k 'history or compact or chained_instructions or single_turn or session_tier'`
reported 44 failures, four passes and two teardown errors. The errors from
closed TestClient portals are excluded. Both off-loop assertions failed
before teardown. The baseline also raised database lock errors, retained
expired history across namespaces, placed instructions after prior messages
and allowed compaction without an older turn. These are case counts across
overlapping defects, including later replay and summary controls.

Ansible checked the running gateway WorkingDirectory against the production
release directory on both hosts. The fetched orchestrator_gateway/asgi.py,
orchestrator_gateway/responses.py, orchestrator_runtime/state.py and
orchestrator_runtime/session_affinity.py matched 76e6de7 byte for byte.
With each host's four files in its own copy of the remaining source and
the controller virtual environment on PATH,
`PYTHONPATH=/tmp/b23-red.oE82dzRt/deps python -m pytest tests/test_responses_endpoint.py -q --tb=short`
passed 102 cases per host. The additional path provided httpx2 and httpcore2.
The tests used synthetic inference and temporary SQLite storage. They did
not exercise live inference or the hosts' installed Python dependencies.

### B07 session tier replay on 15 December 2026

Against 6133646 the writer-held case in test_explicit_session_tiers_across_gateways
raised database is locked before the independent route assertion (D252/D369).
The new unlocked case exposed D254 separately. An independent session with
the same prompt got deep instead of minicpm5. The existing different-client
control already passed on the baseline. The new
test_auto_tier_write_failure_preserves_answer allowed reads and failed only
the write at the baseline runtime.py:1661 (D253/D370). After 345bf96 the
response retained the expected content with exactly one worker invocation.
XERJ session_key under ahb07drain82173 located the old runtime path near
1292. Current reads and writes are at orchestrator_runtime/runtime.py:1496,1891
and the client/session key is in orchestrator_runtime/session_affinity.py:44–48.

Ansible verified both running gateway directories against inventory and
fetched runtime.py, session_affinity.py, state.py and routing.py. Each matched
a3d26b6. In separate temporary source trees with those installed modules,
the updated tests, inventory and schema, `python -m pytest tests/test_orchestrator_runtime.py -q --tb=short`
passed 153 tests per host using the controller virtual environment. No live
routing change or production inference was exercised.

### B07 drain and shadow replay on 15 December 2026

The 2bae804 gateway platform tests against the 6133646 contract, gateway
and runtime packages used `python -m pytest tests/test_gateway_platform.py -q --tb=short -k 'overlapping_drain or two_concurrent_worker or shadow_granted or repeated_shadow or malformed_shadow or shadow_replan'`.
Twelve failed. The two-worker barrier control passed on that run. For D298
the forced ordering at tests/test_gateway_platform.py:816–847 restored an
empty drain map after a newer save. For D299 the granted worker received
4072 tokens with a 512-token context. A reduced capacity after admission
still got 4072 instead of at most 480, and drain and shutdown during
replanning each allowed dispatch. For D300 the repeated timeout limit
reached three instead of one. All five malformed outputs left the limit
at two instead of one.

Ansible confirmed that both gateway service working directories matched
inventory. The fetch checksum checks for runtime.py, admission.py, state.py
and routing.py matched the staged 2bae804 files for each host. In both
temporary trees `python -m pytest tests/test_gateway_platform.py -q --tb=short`
passed 84 cases with the controller interpreter and local fake workers.
This exercised restart and dispatch boundaries without draining production
workers or generating live shadow traffic.

### B08 tiered quota replay on 15 December 2026

D019–D022, D341–D345, D441–D446 and D500–D504 share the quota cases in
tests/test_tiered_quotas.py. With the 5db1254 tests and 6133646 gateway,
contract and runtime packages, `python -m pytest tests/test_tiered_quotas.py -q --tb=short -k 'alias_and_pool or tier_refill or completion_utc or save_retries or quota_saves or same_pool or fractional_refills or quota_generations or quota_publishers'`
failed all 16 selected cases. The baseline rejected an eligible first call
and a same-pool retry, charged 16 tokens to the worker model instead of the
alias, lost credits on refill and restore, and lost charges on rollover and
failed publication. Concurrent publishers retained 17 of 28 tokens in this
run. The corrected cases check all 28 across global, alias and pool totals.

Both active gateway directories matched inventory. Ansible reported an
SFTP warning on MS-S1 but completed the fetch checks on both hosts with no
failures. The runtime.py, admission.py, clients.py and routing.py checksums
matched the staged source. The initial replay passed with a Starlette
deprecation warning on each copy. With the controller virtual environment on
PATH, `PYTHONPATH=/tmp/b23-red.oE82dzRt/deps python -m pytest tests/test_tiered_quotas.py -q --tb=short -W error`
passed 42 cases per copy using httpx2 and httpcore2. This used disposable
accounting state and synthetic clients. No live quotas were consumed.

### B08 independent qualification after B19 on 15 December 2026

Using 72c179f tests with the 6133646 gateway, runtime and contract packages,
`python -m pytest tests/test_qualification_correctness.py -q --tb=short -k 'pool_admission or alias_budget or full_minute or ordinary_quota'`
failed all five selected cases. D260 rejected the first eligible call.
D261 charged 17 tokens to engineering/w1 instead of engineering/shared.
D262 rejected both model and pool refills. D263 recovered zero of 17 tokens.

Ansible confirmed both active release paths and matched runtime.py, clients.py,
admission.py and routing.py to the staged copies. With the controller virtual
environment on PATH and the StreamingAdapter fixture included,
`PYTHONPATH=/tmp/b23-red.oE82dzRt/deps python -m pytest tests/test_qualification_correctness.py -q --tb=short -W error`
passed 28 tests per copy. The post-restart rejection dispatched no request
and preserved 17 tokens globally, on the alias and in the serving pool.
Each tier dispatched exactly three times across 120 simulated seconds.
An ordinary save recovered the 17 pending tokens after a failed replacement
left the previous file unchanged. All balances were disposable fixtures.

### B08 administrative reload on 15 December 2026

Against 6133646, the 3006848 tests/test_enterprise_phase4.py selection
`-k 'reload or invalid_registry or route_failure or bad_client'` had 28 failures
and three passes. Invalid client data changed routes before rejection (D346),
73 tokens became zero (D347), quality weight 9 became 1 (D348), a missing
file was accepted (D349) and a cached lead answer survived rerouting (D350).
The additional test_inflight_answer_cannot_repopulate_reloaded_route_cache
changed routes inside the original adapter before it returned. The baseline
served lead again on the next request. The corrected runtime returned lead,
aux, aux with MISS, MISS, HIT and one call per adapter. XERJ def
reload_configuration under ahb07drain82173 located the earlier method at
runtime.py:615. The current route and cache publication is at
orchestrator_runtime/runtime.py:715–771.

Ansible confirmed both active gateway directories and matched runtime,
clients, admission, routing, cache and ASGI modules to the staged trees.
With the controller virtual environment on PATH,
`PYTHONPATH=/tmp/b23-red.oE82dzRt/deps python -m pytest tests/test_enterprise_phase4.py -q --tb=short -W error`
passed 39 cases per tree. These isolated adapter calls did not signal or
reload either live service.

### B08 in-flight reload after B19 on 15 December 2026

With 96cfa25 tests against the 6133646 runtime, contract and gateway packages,
`python -m pytest tests/test_resilience_reload_egress.py -q --tb=short -k admin_reload`
failed all five cases. The pending balance fell from 28 to 11 (D505).
A subsequent admission erased 17 tokens (D506). Malformed JSON changed
the route from lead to deep (D507), weight 9 became 2 (D508), and a missing
registry was silently accepted (D509).

Both active gateway directories matched inventory. Ansible fetch checksum
checks matched runtime, clients, admission, routing, cache, ASGI and the
gateway entry point to the staged trees. With the controller environment
on PATH, `PYTHONPATH=/tmp/b23-red.oE82dzRt/deps python -m pytest tests/test_resilience_reload_egress.py -q --tb=short -W error`
passed 14 cases per copy. The child process in
tests/test_resilience_reload_egress.py:296–355 sent itself SIGHUP while
the adapter was running. The gateway signal loop ran the test reload
callback on the main thread. After the next admission and save, a new
registry recovered 45 tokens (11 persisted, 17 pending and 17 in flight).
The last 17 remained assigned to engineering/w1 and lead. The new route
was deep and retained a 45 ms latency measurement and lead weight 9.
Only test processes received signals. This did not exercise production
listeners or the separate CAIS reload callback.

### B09 dispatch replay on 15 December 2026

The first baseline run stalled after three failures and was stopped. Checking each release immediately using orchestrator_runtime/admission.py:116 exposed the first leaked slot at tests/test_worker_watchdog.py:376. At 6133646 both duplicate-ID cases lost the surviving request (D009, D338, D426), both shutdown cases lacked the required 503 (D302), and selection failure left one reservation (D336, D425).

Both systemd working directories matched inventory. Ansible verified runtime.py, clients.py, admission.py, routing.py and cache.py against the checkout on each gateway with zero changes. In isolated copies using those modules and checkout dependencies, `timeout 15 python -m pytest tests/test_worker_watchdog.py -q --tb=short -W error -k 'duplicate_ids or shutdown_during_planning or selection_evidence or shutdown_after_selection'` failed five cases on the baseline and passed five on each gateway copy. Providers were simulated. Live races and independent review remain open.

### B09 and B10 drain persistence replay on 15 December 2026

At tests/test_tiered_quotas.py:347–366 a separate process drains and reactivates one worker before the stale generation saves two pending drains. At 6133646 both drains returned. With the revision checks at orchestrator_runtime/runtime.py:659–706 only the unrelated drain survived restart (D513). The baseline also lost a concurrent update (D265), mishandled malformed state (D422) and returned HTTP 200 for failed writes on both actions and transports (D023, D264, D421, D512). The unrelated pending-change control passed on both revisions.

`python -m pytest tests/test_tiered_quotas.py -q --tb=short -W error -k drain` yielded 13 failures and one pass on the baseline and 14 passes per isolated gateway copy. Both systemd working directories matched inventory. Ansible verified runtime, admission, clients, routing, cache, ASGI and sync server modules byte for byte with zero changes. Tests used temporary files and local transports. Live drain transitions and independent review remain open.

### B09 drain ordering and queue limits on 15 December 2026

At tests/test_gateway_fast_admission.py:207–247 the test now compares restart state before checking serialization. At 6133646 the restarted runtime still drained lead while the original had reactivated it (D423). Lines 254–288 exercise both an independent worker and a fallback behind a saturated first choice (D424). Both routes hit queue-full at depth one and timed out at depth two. Three expired or cancelled waiter cases failed too. The live waiter control passed.

Baseline `timeout 30 python -m pytest tests/test_gateway_fast_admission.py -q --tb=short -W error -k 'fast_drain_and_undrain or fast_idle_worker or full_queue'` produced eight failures and one pass. Both systemd working directories matched inventory. Ansible compared runtime, admission, clients, routing, cache, ASGI and sync server with zero changes. In isolated copies with checkout fixtures, `python -m pytest tests/test_gateway_fast_admission.py -q --tb=short -W error` passed 46 cases per host. Production concurrency and independent review remain open.

### B09 streaming cancellation on 15 December 2026

At 6133646, `python -m pytest tests/test_streaming_backpressure.py -q --tb=short -W error -k 'stream_selection or unsupported_stream or stream_cancellation or stream_start_cancellation'` failed all nine selected cases. Selection leaked a slot (D236), unsupported streaming halved capacity (D238), and cancellation could return success or blocked, or lose stream attribution (D237, D239, D339). Tests at tests/test_streaming_backpressure.py:172–220 now compare exact output, check each release and match request IDs to telemetry and persisted cancellation events across six provider outcomes.

Both systemd working directories matched inventory. Ansible verified ten modules including stream_adapter, evidence and telemetry against the checkout with zero changes. In isolated copies with checkout dependencies, `python -m pytest tests/test_streaming_backpressure.py -q --tb=short -W error` passed 38 cases per host. Providers were simulated and HTTP disconnects used loopback. Live provider cancellation and independent review remain open.

### B09 platform and provider replay on 15 December 2026

At 6133646, `timeout 40 python -m pytest tests/test_gateway_platform.py -q --tb=short -W error -k 'provider or drain_restart or shutdown_while_counting or shutdown_during_planning or waiting_request or disjoint_waiter or priority_then'` produced 11 failures and three passes. A failed drain was acknowledged (D266), shutdown missed work during planning (D267), a queued request reached an unhealthy worker (D337) and an unrelated waiter timed out (D340). Provider checks exposed missed cancellation and expiry before send, during setup or read, and masked outcomes during cleanup (D303, D304). The new setup controls at tests/test_gateway_platform.py:994–1021 require zero requests after cancellation or expiry, one for a valid budget and one close in each case.

Both systemd working directories matched inventory and Ansible verified 11 gateway and runtime modules with zero changes. With checkout fixtures, `python -m pytest tests/test_gateway_platform.py -q --tb=short -W error` passed 87 cases on each isolated copy. The tests used fake workers and simulated connections. Live provider behavior and independent review remain open. The separate D337 replan check follows.

### B09 primary replan and selection evidence on 15 December 2026

At 6133646 selection failure leaked capacity (D301). All three replan cases stopped before the injected change because this version skipped replanning. To isolate D337, a disposable copy of 78aac1c omitted only the eligibility check at orchestrator_runtime/runtime.py:1809 while retaining the limits check. Both drain and health loss then produced one incorrect adapter call at tests/test_worker_watchdog.py:635. Stable dispatch and selection cleanup still passed.

`timeout 15 python -m pytest tests/test_worker_watchdog.py -q --tb=short -W error -k 'primary_replan or selection_evidence'` passed all four cases per isolated copy after comparing runtime, admission, clients, cache and routing byte for byte with the preceding platform snapshots. Both unavailable cases released the slot and registry entry, recorded zero dispatches and matched an already unavailable worker. The stable control dispatched once. No production workers were drained or marked unhealthy.

### B10 Responses lifecycle replay on 15 December 2026

At 6133646 all 12 selected cases failed with `python -m pytest tests/test_responses_endpoint.py -q --tb=short -W error -k 'runtime_shutdown or partial_generation_failure or compaction_rejects_unusable'`. Both shutdown cases lost the terminal event (D244). Eight unusable summaries returned HTTP 200 (D245), reasoning was classified as dispatch_unknown (D246) and partial items remained in_progress (D247).

The new test at tests/test_responses_endpoint.py:703 drives begin_shutdown and wait_idle(0) at orchestrator_runtime/runtime.py:901–925 after a simulated provider emits reasoning. The ASGI client received exactly one terminal failure with gateway_restarting and generation_started, retained the partial summary as incomplete and observed zero remaining reservations and tracked requests. Both systemd working directories matched inventory. Ansible verified runtime, clients, admission, routing, cache, ASGI and Responses modules with zero changes. In isolated copies with checkout dependencies `python -m pytest tests/test_responses_endpoint.py -q --tb=short -W error` passed 103 tests per host. Live shutdown and independent review remain open.

### B10 listeners and shadow requests on 15 December 2026

At tests/test_gateway_platform.py:1025–1050 two subprocess cases independently terminate either listener while its peer is serving. Both baseline processes exited zero. Both current cases run cleanup once, stop the surviving listener and exit one (D351, D510). Five SIGTERM stops succeeded. Ansible confirmed both running gateway units were active with Restart=on-failure and inventory working directories. Eleven modules matched the checkout. No systemd restart was induced.

`python -m pytest tests/test_gateway_platform.py -q --tb=short -W error -k 'unexpected_listener or sync_listener or shutdown_ or shadow_ or sigterm or shutdown'` produced 24 failures and three passes at 6133646. All 27 passed per isolated gateway copy. The baseline omitted the remote body limit, dispatched after shutdown and lost track of validation and charging (D352–354, D511). Shadow replay failures included rejected executor submission escaping to the primary, missing stream replay, inconsistent comparisons, capacity inflation and excess submissions (D377–382). Workers were simulated. Live restart behavior and independent review remain open.

### B10 streaming backpressure on 15 December 2026

At 6133646, `timeout 20 python -m pytest tests/test_streaming_backpressure.py -q --tb=short -W error -k 'cancelled_stream_never or expiry_during or full_queue or bounded_reader or during_normalization or stream_close_error'` yielded 16 failures and one ordered-delivery pass. The three blocked cases reached 76–128 line reads before the test stopped them (D355). The baseline also posted after cancellation (D357), accepted expired terminal markers (D356, D431) and forwarded late content (D430).

At tests/test_streaming_backpressure.py:271–315 a full queue precedes callback failure, cancellation or simulated deadline expiry. Each case delivered only the first chunk, stayed within 36 reads, preserved the exception type, closed the response and connection once and left no reader running. Ten modules matched both B10 listener snapshots. In each isolated copy `python -m pytest tests/test_streaming_backpressure.py -q --tb=short -W error` passed 40 tests. These queue checks used simulated transports. Live backpressure and independent review remain open.

### B10 non-streaming completion on 15 December 2026

D428 and D429 at tests/test_orchestrator_runtime.py:1513–1567. At 6133646, `python -m pytest tests/test_orchestrator_runtime.py -q --tb=short -W error -k 'nonstream_worker_finishes or provider_completion_budget'` gave 15 failures and four passes. The five final-poll cases all failed. A valid early response used a 200 ms poll against a 15 ms budget. Expired and cancelled responses returned without the required exceptions.

With a simulated clock, 14 ms succeeded, 15 and 40 ms timed out and cancellation won at both 14 and 15 ms. Each case closed the connection once. Only interrupted calls shut down the socket. Eight runtime modules matched both B10 listener snapshots. In each isolated copy `python -m pytest tests/test_orchestrator_runtime.py -q --tb=short -W error` passed 156 cases. Live provider timing and independent review remain open.

### B11 console cleanup on 15 December 2026

D001 follow-up outside the original baseline. A checkout with literal brackets and $USER failed to archive at 5f0df47. The command module treated the manifest as a glob. roles/vllm_top_console/tasks/main.yml:100–140 now checks literal paths and prevents overwriting or nesting into an existing archive. The initial no-clobber move alone returned an error on the second pass with GNU coreutils 9.4. Explicit destination checks resolved this.

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short -k console_cleanup` passed all three scenarios with two Ansible runs each. A new checkout survived the second enabled pass beside the original archive. Both managed consoles were active with managed binaries present and no shadow copies or source checkout. A serial role-only play limited to ai-5820-01 and ai-ms-s1-max-01 with --tags console_cleanup ran the checks on each host with zero changes or failures. Actual relocation was exercised only in temporary directories.

### B11 publisher installation on 15 December 2026

D012 at playbooks/vllm-top-fleet.yml:13–58. With the 6133646 playbook and current harness the service copy failed because the temporary user unit directory was absent. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_worker_watchdog.py -q --tb=short -k fleet_publisher` passed the current two-pass installation. The test at tests/test_worker_watchdog.py:409–465 now uses distinct CA fixtures and verifies both pins, the executable and private modes on each pass. The second pass reported zero changes and preserved the unrelated unit and directory mode.

The enabled active controller publisher (PID 957311) needed no daemon reload. Its running image, installed executable and local release binary shared SHA-256 7f0a979ac3333950c19e9a04d2be7fa091fed56e96a9b18eb0be73417b70374a. The installed unit matched the rendered playbook and both mode-0600 pins matched their respective evidence files. A read-only Ansible check on each console found a report under 15 seconds old with three workers, at least three GPUs and no reported errors. No service restart was needed.

### B11 inference service replay on 15 December 2026

D037–D039 used the environment loop located with XERJ d037workers20165 at main.yml:42. Replaying the worker and retirement subset of tests/test_single_host_qualification.py against roles/inference_service from 6133646 produced 16 failures and 11 passes. Failures include missing inspection tasks, an incorrect restart set and accepted HTTP redirects. With 34582b1 applied, all 62 tests in the file passed. The rotation test renders the systemd state for changed credentials, unchanged credentials and changed units. The readiness conditions at roles/inference_service/tasks/main.yml:245–246 also ran with wait omitted, true and false. Retirement uses simulated system manager actions. The role is disabled in inventory/production/host_vars/ai-5820-01.yml:205 and ai-ms-s1-max-01.yml:86. No live restart was exercised.

### B11 Strata installed verification on 15 December 2026

D160–D162. XERJ stratab11d16084512 located instance.yml:36. Running tests/test_strata_worker_contract.py against 6133646 produced seven failures and one pass, including disabled dispatch, 70 seconds of retry delays, failed drain preservation and acceptance of HTTP 302. All eight passed at 8b1c3d4. The interruption and drain tests simulate service actions in isolation.

On ai-5820-01, a read-only Ansible play used the legacy mapping in roles/strata_worker/tasks/main.yml:22–41 and inventory/production/host_vars/ai-5820-01.yml:287–297. The service was active with MainPID 716954, process 717199 was strata, the CLI SHA-256 matched and no pending restart marker existed. The three check-mode previews from roles/strata_worker/tasks/instance.yml:68–96 reported no change. One execution of the readiness shell at lines 182–199 returned success, requiring HTTP 200 and the installed profile's exact model ID. Five tasks passed with zero changes. Cold startup timing and live drain recovery were not exercised.

### B11 llama.cpp worker verification on 15 December 2026

D163–D167 and D416–D420. XERJ llmadrain163522 located start_worker.yml:3. With current fixtures and the role, gateway, runtime and contract from 6133646, tests/test_worker_drain_contract.py produced 14 failures and two passes. The baseline returned 200 for a failed slot save and a stale readmission, omitted the drain timestamp and accepted an empty replacement credential. All 16 passed at dd67f0a.

The read-only ai-5820-01 play checked inventory/production/host_vars/ai-5820-01.yml:183–201. MainPID 716962 and llama-server 716986 matched. The enabled service used port 8002, context 131072 and parallelism 2. The credential was nonempty with mode 0400 and the runtime owner. The pending marker was absent. The unit preview from roles/llama_cpp_container/tasks/main.yml:175–188 matched in check mode. One invocation of tasks/start_worker.yml:152–175 as the gateway user passed. Five tasks passed with zero changes. Drain, retirement, key rotation and GPU lending were tested in isolation only.

### B11 Loom dependency verification on 15 December 2026

D030. XERJ loomfixd03082147 located the installation block at main.yml:37. Against the role from 6133646, tests/test_response_cache.py:152 observed no restart for a dependency-only change. At a4ebaf6 all 29 tests in the file passed. The local Ansible fixture simulates pip and service actions while exercising restart persistence, validation and handler ordering in roles/hrx_loom/tasks/main.yml:191–204,252–299 and roles/hrx_loom/handlers/main.yml:2–9.

A read-only ai-ms-s1-max-01 play verified active Loom PID 33717 and absence of the pending marker. Check-mode comparisons matched the lockfile and rendered unit at roles/hrx_loom/tasks/main.yml:160–167,259–269. The cached wheel matched its pinned SHA-256 and the virtual environment matched all 16 versions in roles/hrx_loom/files/requirements.lock. Four checks passed with zero changes. This did not exercise a live upgrade or establish scheduled reconciliation success.

### B12 transaction recovery on 15 December 2026

D043, D047, D048 and D405–D407. XERJ b12candidate043819 located execute at candidate_recovery.py:71 in the reference. The baseline, production evidence, predeployment and recap subset against the runner and controller play from 6133646 with the current candidate play yielded 14 pytest failures including subtests and missing helper functions. The baseline accepted missing production evidence and tried to access the candidate play during predeployment recovery. tests/test_candidate_recovery_transaction.py:165 now establishes a complete successful recap before testing empty and skipped-only final recaps independently. All 20 tests and 15 subtests passed with isolated Ansible role doubles, including interrupted deployment, verification failure and recovery.

Both installed controller snapshots matched the checkout SHA-256 for evaluations/engx/candidate_recovery.py and playbooks/controller_candidate_transaction.yml. The T5820 reconciliation unit invokes recover-if-present before reconciliation and the active journal phase was restored_verified. No production candidate was deployed or interrupted during this replay.

### B12 production topology on 15 December 2026

D408 and D410–412. XERJ cand408944521 located verify_production_gateway.py:47. The previous 3/5 simulation was inconsistent with orchestrator_gateway/__main__.py:55–56. Strict health on T5820 returned 3/3. Eight tests failed with the corrected fixture before playbooks/verify_candidate_restoration.yml:21–31,58–62 excluded stopped entries. All 12 tests in tests/test_candidate_restore_contract.py passed afterward. The new test uses worker_records and rejects both missing registrations and unexpected stopped entries. The bounded live baseline used an operator health credential and TLS admin request to verify the release, scheduler, exact membership, drain and admission. Five tasks passed. Model listing and READY completions were checked separately below.

### B12 observation replay on 15 December 2026

D150–153 and D409. XERJ b12obs15088423 located recovery at gateway_breakpoint_observe.py:192 in the reference. The current tests against 6133646 produced eight failures and five passes, including acceptance of a release prefix collision, null idle count, late stable sample and a failed journal read recorded as zero. All 13 tests in tests/test_gateway_breakpoint_observer.py passed locally. The second stable observation at exactly 600 seconds passed and at 600.001 seconds failed. Rendering playbooks/gateway_sustained_sample.yml:26–63 distinguished unavailable, boolean and string counts from integer zero and a positive OOM count.

Both controller snapshots (8f2c872 and 7deb67f) matched the checkout byte for byte for evaluations/engx/gateway_breakpoint_observe.py, evaluations/engx/verify_production_recovery.py and the sustained probe, sustained sample and breakpoint recovery playbooks. No live load or recovery ramp was run.

### B12 READY probe compatibility on 15 December 2026

D410–411. XERJ cand408944521 located the reference gateway verifier at line 47. After health, model discovery and worker admission succeeded, the first chat request failed with HTTP 422. Three fixture cases reproduced rejection of grammar by orchestrator_gateway/chat_contract.py:113–161. evaluations/engx/verify_production_gateway.py:59–80 now disables reasoning without sending grammar. Health and model discovery use the operator credential. All 12 tests in tests/test_candidate_restore_contract.py passed, including request validation and credential separation.

Within eight total live requests, the corrected TLS model listing and three cache-bypassed probes passed in a separate Ansible slice. Lead returned engineering/qwen4-loom, deep returned engineering/deep and the replaced model returned engineering/minicpm5. Each produced one READY choice with stop. No candidate swap or combined restoration receipt was attempted.

### B12 candidate image identity and retirement on 15 December 2026

D413–415. XERJ candswap413885 located candidate.yml:7. The qwen36-lead worker inherited d96128bc while its gateway route recorded 2f494061. The prior image and digest came from roles/llama_cpp_container/defaults/main.yml and inventory/production/host_vars/ai-5820-01.yml at 6fc5eb6^, and a read-only Podman check confirmed that exact image in the runtime store on T5820. The GPU service PIDs remained 716962 and 716954.

Two regression cases failed before the explicit pin and preflight guard. tests/test_candidate_failure_execution.py passed 13 tests and 10 subtests including test_wrong_candidate_digest_blocks_swap_but_not_return and retirement failure cases. Local Ansible replay of the production pre_tasks, worker limits, gateway count and rescue facts across five inventory profiles passed 60 tasks with zero changes. No live GPU swap occurred.

### B12 upgrade and rollback verification on 15 December 2026

D192–196. XERJ b12up192491 located the registry lookup in upgrade.yml:5 of the reference. Eight targeted cases failed on 6133646, including both target override cases. All 27 tests in tests/test_lifecycle_workflows.py passed at the current revision. The completion fixture now exercises the validation role inclusion from playbooks/validate.yml:35–38 and the aggregator tags from roles/validation/tasks/main.yml:73–78 with synthetic results. It checks evidence creation under upgrade, rollback, lifecycle and operations selection. PyTorch used temporary promotion links and vLLM used simulated service handlers.

The upgrade play passed Ansible syntax checking. Both controller snapshots (5439074 and 7deb67f) matched 11 files covering the registry, upgrade and validation plays, component transitions, defaults and vLLM handlers. All five components in inventory/production/group_vars/gpu.yml have null candidate and previous_known_good values. No live transition was authorized by the registry or executed.

### B13 storage verification on 15 December 2026

D032–034 and D213–216. XERJ search storage_lvm under storb133298 located lvm.yml:5. With the 0a7d960 test file against 6133646, `python -m pytest tests/test_storage_contract.py -q --tb=short -k 'mount_requires or lvm_units or storage_tag or oversized_lv'` failed all four cases. The guard accepted a different device, parsed 512M as zero bytes and was bypassed by the storage tag. The LV task allowed shrinking by default. The implementation in d299acb passed all 13 cases at 0a7d960 with `.venv/bin/pytest tests/test_storage_contract.py -q --tb=short`.

A temporary check-mode play used roles/storage/tasks/lvm.yml:2–146 up to the first mutation. Both ai-5820-01 and ai-ms-s1-max-01 reported 14 successful tasks, zero changes and zero failures. Both volumes existed, so the creation reserve check was skipped. Reserve boundaries and D216 evidence generation were tested locally. No volumes were created, resized or remounted.

B13 follow-up for D033 and D214–216. XERJ search vg_free under storb133298 located the LVM reports at lvm.yml:24. At 5c530b1 test_exact_lvm_capacity demonstrated that 9007199254740995.00 passed a 9007199254740996-byte minimum. roles/storage/tasks/lvm.yml:95–119 and :252–269 now validate whole bytes and compare integer parts directly. All 14 tests in tests/test_storage_contract.py and eight local Ansible boundary checks passed. The updated preflight passed on both hosts with 14 tasks successful, one skipped and zero changes each. Storage runs via playbooks/baseline.yml:46 and playbooks/commission.yml:218. No persistent host component changed.

D035 follow-up. XERJ search netplan under storb133298 located the SSH safety check (roles/networking/tasks/main.yml:38–49). At e6ff671 test_staged_netplan_applies_once left an old checksum after simulated apply failure. roles/networking/handlers/main.yml:2–32 now invalidate it before authorized application. The focused replay and all 14 tests in tests/test_storage_contract.py passed. The temporary executable recorded one failed attempt and one successful retry. The persisted checksum matched the file and the unchanged run made no further attempt. All five production inventory hosts have management and apply disabled (roles/networking/defaults/main.yml:2–3). No live network changes.

### B13 compute evidence on 15 December 2026

D077–078. XERJ search pytorch_xpu under ahb13agg77413 located aggregate_validation.py:417. The six cases selected by `-k "rocm_classifier or rocm_ambiguous or independent_validation"` failed against 6133646. ROCm consumed Intel evidence, the collector was absent and ambiguous reports produced missing checks or exceptions. At cd16b44 all 49 tests in tests/test_validation_aggregation.py passed, including synthetic missing NPU, stale XPU and malformed evidence cases.

Both hosts had the 6133646 aggregator (d48e417e). The scoped copy from roles/validation/tasks/main.yml:26–33 installed 4e74ca94 on both. On ai-5820-01 the installed XPU validator (960903ee) differed only by missing roles/pytorch_xpu/files/validate_xpu.py:52, leaving physical_acceptance false on success. Applied only the Install XPU validator task with the commissioning flag on that host (017f2b5e). Ansible backed up each previous file and verified full SHA-256 and CLI startup. No runtime installation, worker changes or physical accelerator execution.

### B13 hardware classification on 15 December 2026

D079–085. XERJ search parse_lspci under b13hw0796721 found the old signature at collect_hardware.py:50. Against 6133646, `-k "incomplete_or_conflicting or rebar_uses or integrated_gpu_link or driver_provenance"` produced 15 behavioral failures plus two API mismatches. The old collector accepted no profile at line 50 and hard-coded xe at lines 280 and 344. At 7d1d793 all 55 tests in tests/test_hardware_validation.py passed.

Backed up the installed collector (3801c45a) and classifier (3dbda1fa) on the controller. Deployed playbooks/validate.yml with hardware_install to both inference hosts. Full SHA-256 checks matched 2bbc1a07 and f8514dbd respectively. Fresh nonsimulated collection and classification in temporary directories passed on MS-S1. T5820 passed accelerator checks but returned warning. Firmware provided no type 39 PSU records and memory capacity disagrees with profiles/hardware/d5820_dual_b65.yml:69–72. Follow-up outside the register: four 16 GiB DIMMs and MemTotal 64198436 kB versus 32 GiB expected. No physical acceptance claimed for T5820.

### B13 T5820 memory correction on 15 December 2026

607dbab updates profiles/hardware/d5820_dual_b65.yml:69–72 to 64 GiB with the original 4 GiB tolerance. XERJ memory_capacity under b13hw0796721 located the earlier comparison at classify_hardware.py:204. The current comparison and PSU policy are at roles/hardware_validation/files/classify_hardware.py:235–247. Four of six new test_d5820_installed_memory cases failed on 8171c20. All 61 cases in tests/test_hardware_validation.py passed after correction. A fresh ai-5820-01 Ansible run supplied the updated profile to the checksum-verified installed collector and classifier. It returned 61.22 GiB usable, status pass, simulated false and physical_acceptance true. Only informational psu_inventory remained not_tested. This verifies hardware classification only.

### B13 installed tuning checks on 15 December 2026

D086–095. XERJ search os_tuning_checks under b13tun0869231 located emit_checks.yml:8. All 45 tests in tests/test_tuning_contract.py passed at 7a4397f. Both hosts had older collector and CPU helper hashes (74397b52 and 384914a2). Applied only the two backed-up copies from roles/os_tuning/tasks/discovery.yml:29–45 and verified the full SHA-256 of each installed file (acb4d238 and 66cf7f73). The second run changed zero files on both hosts.

Used refresh.yml:2–16, main.yml:46–65 and :160–191 and the first task of emit_checks.yml in memory. T5820 passed governor, ASPM, sysctl, THP and NUMA checks. MS-S1 passed NUMA stability on baseline. Both reported profile PASS. The remaining checks were not applicable, including HugeTLB reservation and kernel pinning. No CPU helper execution, kernel changes, NUMA baseline updates or persistent validation report writes. Enforcement and drift scenarios were tested in isolation.

### B13 commissioning replay on 15 December 2026

D197–203. XERJ completion under ahb13agg77413 located the old inference check at aggregate_validation.py:359. At 6133646, 13 selected tests failed across two runs. Baseline convergence lacked a second pass and accepted drift. The reboot notice returned success. The inference receipt retained stale success for either skipped runtime and even after both ran. Four unknown statuses passed, two future timestamps counted and a naive timestamp raised TypeError.

At 0761cee with the new test_inference_checkpoint_requires_both_enabled_runtimes, tests/test_validation_aggregation.py passed 52 cases. The local replay used the inference play and begin.yml with temporary checkpoints and /bin/true in place of validation commands registered at roles/vllm_xpu/tasks/main.yml:291 and roles/llama_cpp_sycl/tasks/main.yml:365. Skipping either enabled command left not_tested and completing both replaced the stale receipt with pass. playbooks/commission.yml passed syntax checking. No production commissioning or reboot was performed.

### B13 D204–212 physical classification on 15 December 2026

XERJ _classify_rocm under b13hw0796721 found the earlier definition at classify_hardware.py:229. The current NPU guard at roles/hardware_validation/files/classify_hardware.py:308–314 requires all matching agents to report DSP. Three regressions failed on 65c210f including physical acceptance with a conflicting CPU agent whose Name field had a space before the colon. f5d5567 limits field parsing to the current line and preserves that agent at roles/hardware_inventory/files/collect_hardware.py:225–232. All 22 tests in tests/test_hardware_inventory_rocm.py passed.

Applied playbooks/validate.yml with hardware_install to both hosts, changing only the collector. Both installed hashes matched the collector (bd0555c9) and classifier (f8514dbd). Fresh temporary reports from both returned pass, simulated false and physical_acceptance true. T5820 PSU information remains unavailable. No commissioning checkpoints were written.

### B14 SYCL readiness and fresh installation on 15 December 2026

D168–169. XERJ validate_llama under sycl16893317 located validate_llama.py:16. At 91ca572 three malformed completions containing NaN or signed infinities passed readiness. roles/llama_cpp_sycl/files/validate_llama.py:16–17,72 now rejects those constants. The temporary installation in test_sycl_install_and_identical_rebuild failed on 6133646 because install/bin was absent. With roles/llama_cpp_sycl/tasks/main.yml:247–272 it installed the fixture at mode 0755 and notified a substitute handler on both builds including identical bytes. All 13 readiness cases and all 27 tests in tests/test_llama_contract.py passed. Inventory and role defaults disable SYCL fallback installation and service on all five hosts. No live service was enabled or restarted.

### B14 SYCL rebuild and activation on 15 December 2026

D170–172. XERJ llama_cpp_sycl_configure under sycl170834917 returned the old checkout-only guard at main.yml:1. Against e79a911, test_sycl_rebuild_requires_fresh_output_and_activation reproduced a successful installation and stamp after simulated CMake produced no executable. roles/llama_cpp_sycl/tasks/main.yml:201–210 now removes the previous server output on rebuild. The isolated Ansible replay rejected missing output, withheld both receipts when the substitute restart handler failed and published a matching digest after retry with identical bytes. All 28 tests in tests/test_llama_contract.py passed, including changed CMake arguments and null model alias rendering. No actual compilation or systemd restart was attempted. The fallback remains disabled on all five inventory hosts (defaults/main.yml:8–9).

### B14 model directory safeguards on 15 December 2026

D173–179. XERJ model_stamp under reg173849621 located the earlier filter at aihost_validators.py:185. The managed stamp reader rejects linked artifact paths, but at 1fe0d91 a linked model parent redirected directory mode changes and retention deleted an unrelated fixture revision. roles/model_registry/tasks/check_model_root.yml:2–15 now checks the model parent without following links before staging or retention. The isolated test_model_parent_must_not_redirect_writes_or_retention also verified creation and subsequent retention on a real directory. All 27 tests in tests/test_model_registry_contract.py passed. All five inventory hosts have registry management disabled and zero declared registry models. No production model download or pruning was performed.

### B15 grant verification on 15 December 2026

D013–014 and D233–235 share the checks in orchestrator_runtime/runtime.py:1794–1813 and :2858–2886. XERJ ahb07drain82173 returned an older runtime.py:651. Verified the grant checks on disk at 08d4a79. tests/test_gateway_fast_admission.py:308, :349 and :429 now assert exact release outcomes for unused and served slots. The hook at :499 changes health, expiry or capacity after sizing and records the worker so an early rejection cannot pass the late-change cases.

Replayed the updated file against 6133646 with python -m pytest tests/test_gateway_fast_admission.py -q --tb=short -k 'grant_rechecks or changed_grant'. Fourteen failures included stale dispatch, missing replanning and forwarding 512 tokens after a reduction to 256. The unchanged shadow control passed. The current file passed all 50 tests with .venv/bin/pytest tests/test_gateway_fast_admission.py -q --tb=short. Local verification only. No production artifact changed.

### B15 breaker verification on 15 December 2026

D026, D031 and D326–332. XERJ ahb07drain82173 found runtime references but no record_success definition. Verified routing.py:496–507,570–595, runtime.py:1836–1837,2457,2476,2722 and circuit_breaker.py:91–94,113–140,172–179 under orchestrator_runtime at 88d266b.

tests/test_smart_gateway_enterprise.py:580 verifies actual adapter counts and fallback reporting with a closed worker in an open pool, then primary dispatch after reset for both strategies. The primary is cheaper and less busy to avoid a lexical tie. At :641 and :678 the tests share the observed registry explicitly so the original constructor cannot mask invalid or stale recovery credit. The dispatch tests retain native constructor wiring.

With PYTHONPATH=/tmp/b23-red.oE82dzRt/deps, python -m pytest tests/test_smart_gateway_enterprise.py -q --tb=short -k 'open_pool or pool_breaker or reset or recovery_credit or invalid_explicit or fast_failover' against 6133646 reproduced 15 failures with the valid recovery control passing. The current file passed all 46 tests including late pre-trip failures (the baseline lacks the started_at keyword for those direct calls). Local evidence only. No production changes.

## Acceptance audit

All 517 unique IDs from D001 through D517 matched their register batches and linked to 23 existing specifications. D268 carries the D264a alias (register line 39). This checks coverage only. Individual red and green evidence, implementation attribution, independent review and installed verification still require reconciliation under delivery rule 6.

### Acceptance gaps through 98639b5f

Across 23 batches, 500 entries record local results and 17 claim duplicate
coverage. All 517 still lack a recorded per-ID reviewer disposition under
delivery rule 6. This prevents a verified closure count above zero. The
number of defects still reproducible in production is unknown. Review must
also confirm trigger equivalence for the 17 duplicates and identify which
production claims still need installed evidence.

The repeat reference audit found 13 rows with changed test definitions.
After adding snapshot citations, all 775 row and function pairs matched
across 533 functions and 105 revisions. This comparison did not execute
the tests or verify fixture behavior.

### Reference audit through 29dbf28

All 517 rows resolve to their register batch and specification. The 17
duplicate dispositions share a test with each of 18 canonical references.
Eight rows originally named tests absent from the cited revisions. D038,
D152, D192, D303, D304, D350, D427 and D513 now cite their introduction.
D154 also identifies its pre-existing provider test revision.

For each of 775 distinct row and function pairs, resolve the name uniquely
in the current Python test tree. For each cited short commit after the
implementation label (both policy and CLI references for D226), check Git
ancestry, list changed paths with `git diff-tree --no-commit-id --name-only -r`
and parse the matching test path with `git show REV:PATH` and Python ast.
Require the current function including decorators to match by ast.dump in
at least one cited revision touching that file. The first comparison found
65 rows with changed definitions. Current test file snapshots identify
the latest commit touching each relevant file at the audit head. Rechecking
found zero mismatches across 533 unique functions and 98 cited revisions.
Snapshot commits identify file contents only. Fixtures, implementation
attribution, test behavior and independent review require separate checks.

### Delivery rule 6 evidence inventory

All 517 rows match the register once and link to existing batch files. Each named test function resolves to exactly one Python definition. The 17 explicit duplicate dispositions contain 18 references to nonduplicate rows. Each pair shares a named test. D384 cites two rows. D384, D391–393 and D398 now name the shared tests directly. D099 now includes an isolated startup replay. D294 now includes a local interrupted workload and backup retry replay with synthetic roles.

The named column counts rows naming at least one test function unique across the parsed Python test files. The file column counts remaining rows with an existing test path. These are reference counts only. Neither a function name nor a line number proves coverage, a baseline failure, or a passing control. All revision assignments still require independent review. Installed acceptance remains open for production changes.

| Batch | Rows | Named | File | Explicit duplicates |
| --- | ---: | ---: | ---: | ---: |
| B01 | 7 | 7 | 0 | 1 |
| B02 | 9 | 9 | 0 | 4 |
| B03 | 23 | 23 | 0 | 5 |
| B04 | 15 | 15 | 0 | 3 |
| B05 | 16 | 16 | 0 | 1 |
| B06 | 4 | 4 | 0 | 0 |
| B07 | 16 | 16 | 0 | 0 |
| B08 | 34 | 34 | 0 | 0 |
| B09 | 29 | 29 | 0 | 0 |
| B10 | 25 | 25 | 0 | 0 |
| B11 | 19 | 19 | 0 | 0 |
| B12 | 26 | 26 | 0 | 3 |
| B13 | 43 | 43 | 0 | 0 |
| B14 | 12 | 12 | 0 | 0 |
| B15 | 26 | 26 | 0 | 0 |
| B16 | 23 | 23 | 0 | 0 |
| B17 | 33 | 33 | 0 | 0 |
| B18 | 20 | 20 | 0 | 0 |
| B19 | 6 | 6 | 0 | 0 |
| B20 | 40 | 40 | 0 | 0 |
| B21 | 41 | 41 | 0 | 0 |
| B22 | 34 | 34 | 0 | 0 |
| B23 | 16 | 16 | 0 | 0 |
| **Total** | **517** | **517** | **0** | **17** |

### Staged gateway evidence

The current 48-file manifest including the dependency lock has SHA-256 `02dccd55956bacfb86e9eaeb857c5df825a741f2158522a7a1747d807f8852da`. Earlier hashes in the batch notes describe earlier working trees. The B07 working tree passed independent enumeration and hashing of all 48 files and both inventory IDs and directories. The staged replay in tests/test_gateway_release_identity.py passed all 47 tests in 103.04 seconds. For the earlier digest 4520ee17fa63ab7b51492fcbe71143f8120627be42d697329d4eed310eb23c03 independent enumeration and hashing matched all 48 manifest entries, both release IDs and both release directories after the B02 rotation correction. The B22 replay in tests/test_gateway_release_identity.py `test_current_gateway_artifact_replay` matched the staged digest to each release ID. Each staged copy passed two sealed verification cycles per case. Changes to the lock, evidence.py, runtime.py, state.py, clients.py, admission.py, circuit_breaker.py, health.py, stream_adapter.py, cache.py, telemetry.py, asgi.py or responses.py each changed the digest and failed both preflight and sealed verification. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short` passed 47 tests in 101.46 seconds, including 26 staged drift cases and an isolated interrupted installation. These temporary copies exclude installed dependencies, Ansible handlers and live processes.

D270/D383 writer handoff failed both new cases before the fix. All nine tests in tests/test_evidence_continuity.py passed after the fix.

D015/D278/D392 receipt path follow-up at evaluations/backup_gateway_state.py:36–38. Six cases in test_receipt_path_cannot_hide_unverified_payload failed before the change. All 27 tests in tests/test_gateway_backup.py passed afterward using temporary snapshots.

D015/D279/D393 restore inventory follow-up at evaluations/qualify_gateway_restore.py:197–227. Four regressions at tests/test_gateway_restore_qualification.py:231 onward failed before the change. All 28 restore tests passed after shared inventory and copied payload checks. Controller import passed. The 27 controller tests passed after extraction. Two orphan evidence regressions then reproduced incorrect pruning. After checking chain reachability, all 31 controller tests passed including two valid rotations. All 28 restore tests passed with chain reachability enabled. Two new D388 rotated-chain cases accepted numeric attestations before the type check. All 30 tests in tests/test_gateway_restore_qualification.py passed after the change. Both valid controls restored without the original legacy file.

D217/D282 Vault archive termination at roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py:102–110. Four malformed archives reached simulated upload before the fix. All 15 exporter tests passed afterward, with no GPG or SMB calls on rejection. Live restore remains unverified.

D316/D371 replay failure handling at orchestrator_gateway/asgi.py:374 and responses.py:105–132. Eight cases failed before the fix. All 86 tests in tests/test_responses_endpoint.py passed after the change with one Starlette deprecation warning.

## Gateway release identity

Codex source review of `tests/test_gateway_release_identity.py:25–57,73–108,120–183`
and `roles/orchestrator_gateway/files/gateway-artifact.py:40–55`.
`.venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short`
passed 13 tests, including both inventory digests. Node names below refer to this file.

## B02 evidence continuity

All seven cases in `tests/test_evidence_continuity.py` failed against an isolated
copy of `git show 6133646:orchestrator_runtime/evidence.py`. On the working tree,
`.venv/bin/pytest tests/test_evidence_continuity.py -q --tb=short` passed all seven.
The nodes below use that file. Source references are in orchestrator_runtime/evidence.py.
Two processes synchronized at a barrier each appended four 600-character samples
with a 1024-byte rotation threshold. The eight returned IDs matched the records
on disk exactly and verification after reopening covered all 14 records.
Installed gateway restart, rotation and concurrency checks remain pending for B02.

## B03 backup controller

`.venv/bin/pytest tests/test_gateway_backup.py -q --tb=short` passed 21 tests.
Nodes below refer to that file. Source lines refer to evaluations/backup_gateway_state.py.
An isolated fake SSH executable served a real local tar stream to copies of the
6133646 and working controllers with 180-second deadlines scaled to 0.25 seconds.
Baseline reported seven retained on first backup, rejected MS-S1 and accepted
a 0.6-second delayed archive. Current code reported one for each host prefix,
raised TimeoutExpired on delay and left no pending directory.
Installed backup and remote cleanup remain unverified.

## B03 restore qualification

`.venv/bin/pytest tests/test_gateway_restore_qualification.py -q --tb=short`
passed 24 cases using disposable directories. Test names below refer to that file.
Line references are in evaluations/qualify_gateway_restore.py unless specified.
Installed restoration remains pending. Controller validation now calls the same state and attachment checks as restore
(evaluations/backup_gateway_state.py:50–56). Five regressions failed before
this change. The 21 passing backup cases include
`test_unrestorable_state_blocks_retention_until_corrected` (D274/D278/D392)
and `test_controller_rejects_inconsistent_legacy_attestation` (D388).
A separate local round trip restored one attested attachment after original removal.

## B03 and B04 Vault snapshot exports

`.venv/bin/pytest tests/test_vault_snapshot_backup.py -q --tb=short` passed
11 cases. Test names below refer to this file. A separate local check froze
UTC time to the same second for both exports. Real GPG encrypted and decrypted
the first synthetic archive locally and after simulated download. The simulated
SMB destination retained the first ciphertext byte-for-byte after an interrupted
second upload wrote just ten bytes to a different object. Live NAS, Vault
restore and sealed checksum authentication remain unverified.

## B04 controller retention and rotation

`.venv/bin/pytest tests/test_ops_dr.py -q --tb=short` passed eight tests.
An isolated publication collision raised FileExistsError and left all eight
prior archives unchanged. Credential tests used temporary files and simulated
ownership. Installed controller retention, gateway reload and AppRole delivery
remain pending. Historical generation IDs absent from legacy receipts cannot
be reconstructed.

## B04 initialization and recovery

`.venv/bin/pytest tests/test_vault_post_init.py -q --tb=short` passed 23 cases.
The tests use simulated Vault responses and temporary files. Helper paths are
relative to roles/vault_post_init/files. Installed acceptance remains pending.

## B04 worker migration

`.venv/bin/pytest tests/test_vault_platform_credentials.py -q --tb=short`
passed 22 cases. A local Ansible render with production variables and an
additional stopped llama.cpp worker2 passed both tasks with zero changes.
Helper references are in roles/vault_platform_credentials/files/aihost-vault-apply-credentials.py.
Ownership calls were simulated. Installed migration and rollback remain pending.

## B05 controller publication and scheduling

`.venv/bin/pytest tests/test_reconcile_reload_gates.py -q --tb=short` passed
20 cases. Names below refer to that file. Temporary Git repositories exercised
real checkout and publication with simulated bootstrap and Cargo commands.
An additional three-run check used scripts/run-ansible-snapshot:387–400 with
temporary journals and fake Ansible. A pending primary transaction blocked
ai-5820-01 (75) while ai-ms-s1-max-01 ran (0). Adding a pending secondary
transaction blocked ai-ms-s1-max-01 (75). Neither blocked case ran Ansible.
The publication helper is roles/reconcile_controller/files/prepare_snapshot.py.
Installed timer behavior and concurrent live publication remain unverified.

## B05 and B12 execution evidence

`.venv/bin/pytest tests/test_finalize_evidence.py -q --tb=short` passed
27 tests and four subtests. Names below refer to this file and line numbers
refer to scripts/finalize_evidence.py. Local fixtures covered finalization
and checksum output. Scheduled controller acceptance remains pending.

## B05 deployment leases

`.venv/bin/pytest tests/test_reliability_fence.py -q --tb=short` passed 30 tests.
References below are in roles/reconcile_controller/files/deployment_fence.py.
An isolated forked process exited with code 77 after override removal and
before lease removal. The next check recovered the old golden pins and the
candidate, denied scheduled work and allowed the owner to retry successfully.
The journal is boot-local. Reboot recovery and installed behavior remain unverified.

## B06 activation recovery

`.venv/bin/pytest tests/test_gateway_activation_journal.py -q --tb=short` passed 27 cases with temporary files and simulated service control. References below use roles/orchestrator_gateway/files/gateway-activation.py and the named tests in that file's test module. Installed recovery and independent review remain pending.

## B07 response history and compaction

`.venv/bin/pytest tests/test_responses_endpoint.py -q --tb=short` passed 75 tests with one Starlette deprecation warning. The tests use a simulated provider and local SQLite. Installed behavior and independent review remain pending.

## B07 session tiers

`.venv/bin/pytest tests/test_orchestrator_runtime.py -q --tb=short` passed 142 cases. Two runtime instances shared local SQLite under an immediate writer transaction. Inference used in-memory adapters. Installed testing and independent review remain pending.

## B07 drain and shadow dispatch

`.venv/bin/pytest tests/test_gateway_platform.py -q --tb=short` passed 77 cases using local fake workers and temporary state. Installed testing and independent review remain pending.

## B08 tiered quotas

`.venv/bin/pytest tests/test_tiered_quotas.py -q --tb=short` passed 30 cases with one Starlette deprecation warning. Local coverage uses simulated providers, controlled clocks and temporary files. Installed verification and independent review remain pending.

## B08 qualification repeat after B19

`.venv/bin/pytest tests/test_qualification_correctness.py -q --tb=short` passed 28 tests with one Starlette deprecation warning. A process-local substitution of the old refill arithmetic caused both dispatch refill tests to fail. Tests used local adapters and fresh registry instances. Installed verification and independent review remain pending.

## B08 administrative reload

`.venv/bin/pytest tests/test_enterprise_phase4.py -q --tb=short` passed 25 cases with one Starlette deprecation warning. Tests exercised local reload methods. Signal delivery, installed verification and independent review remain pending.

## B08 reload during inference

`.venv/bin/pytest tests/test_resilience_reload_egress.py -q --tb=short` passed 14 tests. A child process ran orchestrator_gateway/__main__.py:324–357 with a simulated listener and runtime.reload_config as the reload callback. Real SIGHUP delivery and main-thread reload were exercised locally. The production startup wrapper, installed gateway and independent review remain unverified.

## B09 in-flight requests and dispatch

`.venv/bin/pytest tests/test_worker_watchdog.py -q --tb=short` passed 38 tests. Local threads exercised duplicate IDs, queue timeout and shutdown with simulated providers. Installed verification and independent review remain pending.

## B09 and B10 drain persistence

`.venv/bin/pytest tests/test_tiered_quotas.py -q --tb=short` passed 32 tests with one Starlette deprecation warning. The HTTP tests exercise both orchestrator_gateway/asgi.py:701–704 and orchestrator_gateway/server.py:424–428. Concurrency checks use separate runtime instances sharing temporary storage. Installed verification and independent review remain pending.

## B09 drain ordering and queue limits

`.venv/bin/pytest tests/test_gateway_fast_admission.py -q --tb=short` passed 32 tests. Thread coordination forced overlap during file replacement and between slot release and waiter wakeup. Production concurrency and independent review remain unverified.

## B09 streaming cancellation

`.venv/bin/pytest tests/test_streaming_backpressure.py -q --tb=short` passed 23 tests with one Starlette deprecation warning. Local coverage includes a loopback HTTP disconnect and simulated provider returns and exceptions. Installed verification and independent review remain pending.

## B09 platform and provider checks

`.venv/bin/pytest tests/test_gateway_platform.py -q --tb=short` passed 80 tests. Local checks used simulated provider connections, fake workers and temporary gateway state. Installed verification and independent review remain pending.

## B09 watchdog recovery

`.venv/bin/pytest tests/test_reliability_health.py -q --tb=short` passed 38 cases with simulated health observations and a local runtime. No installed workers were restarted. Independent review and installed verification remain pending.

## B10 Responses lifecycle

`.venv/bin/pytest tests/test_responses_endpoint.py -q --tb=short` passed 75 tests with one Starlette TestClient deprecation warning. D244–247 use a simulated provider. Live shutdown and independent review remain unverified.

## B10 listener and shadow lifecycle

`.venv/bin/pytest tests/test_gateway_platform.py -q --tb=short` passed 81 tests. The listener exit test runs a subprocess. Remote configuration uses mocked sockets and TLS. Installed restart behavior and independent review remain unverified.

## B10 streaming backpressure

`.venv/bin/pytest tests/test_streaming_backpressure.py -q --tb=short` passed 25 tests with one Starlette TestClient deprecation warning. Controlled clocks and simulated upstream responses cover the delivery boundary. Installed verification remains pending.

## B10 non-streaming completion

`.venv/bin/pytest tests/test_orchestrator_runtime.py -q --tb=short` passed 144 tests. Controlled scheduling verifies the final poll independently of the outer checks after transport and decoding. Installed verification remains pending.

## B11 console cleanup

`.venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short` passed 13 tests. Six local Ansible runs used temporary files. Disabled runs preserved the binary and checkout. Enabled tagged cleanup archived the source tree intact and preserved unrelated files. No managed host was changed.

## B11 publisher installation

`.venv/bin/pytest tests/test_worker_watchdog.py -q --tb=short` passed 38 tests. Two local Ansible runs used a temporary HOME and fixture binary and certificates. The second run reported zero changes. The test stops before service activation.

## B11 inference service

`.venv/bin/pytest tests/test_single_host_qualification.py -q --tb=short` passed 50 tests. Credential reads and environment writes ran in a temporary directory. No live workers or systemd units were exercised.

## B11 Strata transitions

`.venv/bin/pytest tests/test_strata_worker_contract.py -q --tb=short` passed five tests. The local Ansible fixture uses temporary destinations, simulated service facts and a failing drain. Instance selection and startup timing were checked by rendering expressions. No live restart or readiness probe was performed.

## B11 worker lifecycle

`.venv/bin/pytest tests/test_worker_drain_contract.py -q --tb=short` passed 12 tests. Checks include rendered Ansible expressions, task ordering, simulated slot outcomes and conditional readmission on local listeners. Systemd and live GPU transitions remain unverified.

## B12 candidate recovery

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_candidate_recovery_transaction.py -q --tb=short -k 'baseline or evidence or recap or matching_hosts or predeployment'` passed nine tests and eight subtests with ten deselected. Ansible used isolated fixtures. Production deployment and restoration remain unverified.

## B12 recovery observation

`.venv/bin/pytest tests/test_gateway_breakpoint_observer.py -q --tb=short` passed ten tests with simulated systemd, journal, clock and HTTP observations. The operator credential test uses a fixture. No live probes ran.

## B12 lifecycle transitions

`.venv/bin/pytest tests/test_lifecycle_workflows.py -q --tb=short` passed 17 tests. Six local Ansible runs exercised the tagged validation import and completion play with simulated validation results and temporary evidence paths. Role inclusion and notification checks are structural. Live promotion and service restarts remain unverified.

## B12 production restoration

`.venv/bin/pytest tests/test_candidate_restore_contract.py -q --tb=short` passed three tests using rendered inventory and simulated gateway responses. No live TLS or inference request ran.

## B12 candidate swap

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_candidate_failure_execution.py -q --tb=short -k 'invalid_lender or production_profiles or gateway_count or successful_swap'` passed four tests and four subtests with seven deselected. Local roles recorded the configurations. D415 shares B11 static retirement checks. No live GPU or systemd transition ran.

## B13 storage and networking

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_storage_contract.py -q --tb=short` passed 11 tests after the trailing newline regression failed on reserve input. Coverage uses local fixtures. Physical storage and installed networking remain unverified.

## B13 compute evidence

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_validation_aggregation.py -q --tb=short` passed 36 tests. A no-output probe previously succeeded with stale evidence. The local Ansible regression now rejects it. Physical GPU validation remains outstanding.

## B13 hardware classification

`.venv/bin/pytest tests/test_hardware_validation.py -q --tb=short` passed 52 tests. Three UUID alias cases and partial driver provenance failed before the fixes. Fixture and local CLI evidence only. Physical commissioning remains unverified.

## B13 OS tuning

Paths below for D086–094 are relative to roles/os_tuning. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_tuning_contract.py -q --tb=short` passed 43 tests after the online CPU regression initially reported a false match. `python3 kernel/checksums/validate_checksums.py` verified three files. No host enforcement was performed.

## B13 commissioning

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_validation_aggregation.py -q --tb=short` passed 38 tests. The skipped-role regression initially accepted stale return codes. Local Ansible cases now reject them and accept fresh successful commands. Both reboot marker states passed with a temporary file. Commission syntax passed. Physical commissioning remains unverified.

## B13 physical acceptance

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_hardware_validation.py -q --tb=short` passed 54 tests. Compact duplicate UUIDs previously passed and missing provenance produced a passing hardware.json. Both regressions now pass. No physical host was commissioned.

## B13 ROCm inventory

`.venv/bin/pytest tests/test_hardware_inventory_rocm.py -q --tb=short` passed 13 tests. Two raw rocminfo regressions initially allowed physical acceptance with a second ambiguous NPU agent. Fixture coverage only. No live inventory was collected.

## B13 storage capacity evidence

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_storage_contract.py -q --tb=short` passed 11 tests. Missing VG data initially produced a successful write. Local Ansible now rejects missing or duplicate groups and missing free capacity while accepting measured zero free bytes. No live storage operations.

## B14 SYCL service

`.venv/bin/pytest tests/test_llama_contract.py -q --tb=short` passed 19 tests. An oversized response previously passed when the bounded read stopped before invalid trailing data. Coverage uses HTTP doubles, temporary build evidence, task ordering and template rendering. Compilation, restart and physical GPU operation remain unverified.

## B14 registry

`.venv/bin/pytest tests/test_model_registry_contract.py -q --tb=short` passed 23 tests. Both the case-sensitive directory and symlink regressions initially failed. Ansible Templar also rendered both case variants. Verification used temporary local files without production downloads or pruning.

## B15 post-grant checks

`.venv/bin/pytest tests/test_gateway_fast_admission.py -q --tb=short` passed 36 tests. All three stale background replay cases initially reached the adapter. The corrected runtime rejects them, releases the slot and still sends the valid control. Both inventory release references were refreshed. No deployment.

## B15 breaker recovery

`.venv/bin/pytest tests/test_smart_gateway_enterprise.py -q --tb=short` passed 42 tests with one Starlette deprecation warning. Both late success and late failure changed the post-reset failure count before the fix. Local worker and pool checks now preserve it. Both inventory digests verified. No deployment.

## B15 qualification canary

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_ops_guards.py -q --tb=short` passed 23 tests. Five cases initially renewed despite contradictory response fields or incomplete peer identity. Verification used HTTP doubles, temporary attestations and local Ansible selection. No live renewal or timer change.

## B15 health and eligibility

`.venv/bin/pytest tests/test_orchestrator_observability.py -q --tb=short` passed 23 tests. Future wall timestamps and elapsed monotonic TTL previously produced HTTP 200. Both now produce 503 and prevent dispatch until refreshed. Inventory digests verified locally. No deployment.

## B16 cache and outcomes

`.venv/bin/pytest tests/test_response_cache.py -q --tb=short` passed 22 tests. A cache hit reusing the same client and request ID initially erased a failure. The regression now covers cached and uncached replay within the retention window. Both inventory digests verified. No deployment.

## B17 stream timing

`.venv/bin/pytest tests/test_tiered_quotas.py -q --tb=short` passed 33 tests with one Starlette deprecation warning. Empty tool fragments initially advanced the timing baseline. Controlled time checks cover both HTTP transports and direct tool deltas. Both inventory digests verified locally. No deployment.

## B17 provider stream assembly

`.venv/bin/pytest tests/test_gateway_provider_adapter_contract.py -q --tb=short` passed 20 tests. Four cases reproduced noninteger index acceptance and loss of token counts in usage trailers. Both inventory digests verified locally. No live provider qualification or deployment.

## B17 runtime tools

`.venv/bin/pytest tests/test_orchestrator_runtime.py -q --tb=short` passed 146 tests including valid calls paired with malformed terminal reasons. Installed gateway behavior remains unverified.

## B17 cancellation and reasoning

`.venv/bin/pytest tests/test_streaming_backpressure.py -q --tb=short` passed 27 tests with one Starlette TestClient deprecation warning. Controlled queue reads covered both content and DONE at 10 ms and 48 ms against a 10 ms deadline. Installed gateway behavior remains unverified.

## B18 Responses endpoint

`.venv/bin/pytest tests/test_responses_endpoint.py -q --tb=short` passed 78 tests with one Starlette TestClient deprecation warning. The ASGI endpoint returns 502 for unusable summaries (orchestrator_gateway/asgi.py:671) and rejects single turns before dispatch. Tests used a mocked provider. Pre-existing stored instructions remain until history expiry.

## B18 local forwarder

`.venv/bin/pytest tests/test_gateway_failover.py -q --tb=short` passed 27 tests. Mocked upstream resets on each host after POST submission produced one dispatch, connection cleanup and HTTP 502. No live failover was exercised.

## B19 registry and telemetry

`.venv/bin/pytest tests/test_client_telemetry_api.py -q --tb=short` passed 20 tests. A rejected rotation followed by a successful one preserved 23 tokens through flush and kept the one-request bucket exhausted. Tests used local runtime instances.

## B20 and B21 single-host qualification

`.venv/bin/pytest tests/test_single_host_qualification.py -q --tb=short` passed 51 tests. The arithmetic check covers every integer duration from 120 through 3,005 seconds. The phase limits in docs/GATEWAY-SINGLE-HOST-QUALIFICATION.md:52 now agree with evaluations/qualify_single_host.py:356–362. No live soak was run.

## B20 capability checks

`.venv/bin/pytest tests/test_capability_mix_research_contract.py -q --tb=short` passed 12 tests after malformed policy rejection was moved ahead of credential loading. Serving observations were mocked and do not cover drift between the two samples.

## B20 physical sampling and execution

`.venv/bin/pytest tests/test_benchmark_remediation.py -q --tb=short` passed 60 cases. Two synchronized workers retained both started results and dispatched no further work after simulated overheating or card disappearance. Device and transport checks used offline doubles. The deadline test bounds local waiting only.

## B20 stream completion

`.venv/bin/pytest tests/test_benchmark_remediation.py -q --tb=short` initially failed 13 cases. All 76 passed after rejecting malformed events and error-bearing terminals. Tests used simulated HTTP streams.

## B20, B22 and B23 watchdog

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_worker_watchdog.py -q --tb=short` passed 39 tests. A dry run with a directory as its evidence target exercised the real append failure and returned 1 with only the exception class. The gateway was simulated and no managed worker was changed.

## B20 contract validation

The CLI accepted two physical cards labeled SIMULATED_PASS before the new check, including one with a different observed model. After the fix, `.venv/bin/pytest tests/test_contract_validation.py -q --tb=short` passed 21 tests and 15 subtests using temporary fixture copies.

## B20 scheduled evidence and catalog sizing

`.venv/bin/pytest tests/test_benchmark_contract.py -q --tb=short` passed 29 tests. Both profiles in the rendered simulated index resolved to distinct files with matching profile names after the local CLI wrote both outputs (roles/benchmarking/files/run_benchmark.py:2137–2140). Real-mode arguments were rendered only. Sizing checks also cover Boolean, oversized integer and string sizes.

## B21 engineering qualification

`.venv/bin/pytest tests/test_engx_qualification.py -q --tb=short` reproduced ten failures before the turn validation changes. All 53 tests passed afterward with simulated responses. No live model or user session was used.

## B21 baseline comparisons

`.venv/bin/pytest tests/test_nexus_e2e_comparisons.py -q --tb=short` passed 15 tests following eight failures with invalid measurements. Both standalone comparison commands also loaded with --help. Synthetic summaries exercised evaluations/nexus_e2e/scripts/comparison_summary.py:9–22 without live inference.

## B21 evaluation drivers

`.venv/bin/pytest tests/test_nexus_e2e_drivers.py -q --tb=short` reproduced 12 failures and then passed all 26 tests with synthetic tasks and mocked serving observations. Endpoint comparisons cannot detect transient changes between observations.

## B21 engineering harness

`.venv/bin/pytest tests/test_engx_harness.py -q --tb=short` passed 18 synthetic cases. Mixed errors and incidental failure text previously inflated mutation scores. Both regressions failed before the correction. Sandbox and live worker qualification remain unverified.

## B21 evaluation reporting

`.venv/bin/pytest tests/test_evaluation_reporting.py -q --tb=short` passed 16 offline cases. The truncated history regression at tests/test_evaluation_reporting.py:64 failed before the D138 correction. No live evaluation was run.

## B21 gateway probes

`.venv/bin/pytest tests/test_gateway_sustained_probe.py -q --tb=short` passed 24 offline tests. Compact SSE terminal markers failed before the load reader correction. Compact error events then produced a false pass until both readers were corrected. No live load was generated.

## B21 synthetic canary

`.venv/bin/pytest tests/test_aiops.py -q --tb=short` passed 53 tests with a Starlette deprecation warning. Three regressions reproduced mixed text and tool output, the wrong choice index and the wrong call type before correction. Canary verification used offline doubles only.

## B22 production validation

`.venv/bin/pytest tests/test_validation_aggregation.py -q --tb=short` passed 43 tests. Production inventory inputs from roles/validation/tasks/main.yml:64–68 were exercised with simulated services and completion records. The five additional scenarios cover Strata failure, missing Strata evidence and timestamp boundaries. No installed service check was performed.

## B22 textfile monitoring

`.venv/bin/pytest tests/test_monitoring_textfile_metrics.py -q --tb=short` passed 19 offline tests. Both muted measurement cases failed before the collector began storing measured severity separately from notification state. Synthetic sensors and stubbed gateway responses were used.

## B22 client telemetry

`.venv/bin/pytest tests/test_client_telemetry_api.py -q --tb=short` passed 23 tests. A future observation passed health before correction. Tests cover both age boundaries and a combined stale and drained two-pool fixture. Both gateway inventory digests were recomputed locally. Installed behavior and metric retirement remain unverified.

## B22 dashboards, host rules and outage reporting

`.venv/bin/pytest tests/test_observability_as_code.py -q --tb=short` passed 17 tests including promtool rule and example configuration checks, multi-host alert evaluations, the rendered worker-down rule at 30 and 60 seconds, and loopback outage notification tests. Installed Grafana, VMAlert and journal delivery to Loki remain unverified.

## B22 incident lifecycle and RCA

`.venv/bin/pytest tests/test_aiops.py -q --tb=short` passed 55 tests with one Starlette deprecation warning. Verified independent resolution, retention across reload, late trace status, both inventory destinations with simulated SSH and terminal response counts at 3599 and 3600 seconds. No installed gateway or remote service check was performed.

## B22 gateway digest

`.venv/bin/pytest tests/test_gateway_ops.py -q --tb=short` passed 14 tests. An HTTP 200 non-metrics payload and a truncated historical sample failed before correction. The actual idle registry renderer supplied the positive control (orchestrator_runtime/metrics.py:803–812). No live gateway or history query was used.

## B23 incident automation

`.venv/bin/pytest tests/test_aiops.py -q --tb=short` passed 57 tests with a Starlette deprecation warning. A pending failure notification suppressed recovery and a changed device with the same action reached the mock executor before correction. Successful actions still suppress redispatch during notification retries. No service operation or external notification was sent.

## B02 installed evidence continuity replay on 17 December 2026

The installed `orchestrator_runtime` and `orchestrator_contract` packages
were read from the running gateway release directories on both hosts.
Local and installed `orchestrator_runtime/evidence.py` SHA-256 values all
matched `7152992c2b1cea0b6e224877795427d05d069b5d8efa0d2e6686195bbbf7a4c0`.
With `PYTHONPATH` pointing at each temporary copy, the import origin was
the temporary installed `orchestrator_runtime/evidence.py` and
`tests/test_evidence_continuity.py` passed all 13 cases on each host:
t5820 19.55s and ms-s1 13.24s. No production files were written. Gateway
PIDs stayed 3428765 on T5820 and 2525414 on MS-S1. This covers D027,
D268, D269, D270, D271, D383, D384, D385 and D386. Independent review
remains open.

## D274 and D290 installed verification replay on 17 December 2026

The installed controller snapshot `snapshot.release-rlwl2w4c` at
`393ca0b49028d6ccdb715e810b0f49985427c6c9` passed 15 selected cases in
`tests/test_gateway_restore_qualification.py` for D274
(`reject_bad_drain_state`, `valid_drain_state_round_trip`,
`unloadable_gateway_state`), with 28 deselected. The run used
`PYTHONDONTWRITEBYTECODE=1 ... -p no:cacheprovider` and temporary state.

The installed `/usr/local/sbin/aihost-vault-apply-credentials.py` on T5820
matched the local helper SHA-256
`5ec17e8e9a93085ba21fab70ba0b01d098f82fafd7e7ad3948b49b333019d337`.
Replaying the D290 cases (`rollback_uses_original_owner_and_mode`,
`migration_rechecks_promoted_files_after_healthy_restart`,
`mixed_migration_detects_unchanged_credential_drift`) against a temporary
copy passed 8 cases with 27 deselected. No production state was modified.
Independent review remains open.

## Per-ID reviewer dispositions on 17 December 2026

A per-ID evidence review at `6b9d58a1` recorded dispositions for all 517
register entries in [2026-12-15-reviewer-dispositions.md](2026-12-15-reviewer-dispositions.md).
The review resolved all batch-spec links, cited test functions, short
implementation commit references and 17 duplicate-canonical test overlaps
with zero failures. It records accepted/remediated or duplicate verdicts
for every ID based on the ledger evidence. No case required a new code
fix or deployment during this review; independent human sign-off is not
claimed by the ledger.

## B03 and D219 installed backup and retention replay on 17 December 2026

Installed controller snapshot `snapshot.release-rlwl2w4c` at
`393ca0b49028d6ccdb715e810b0f49985427c6c9` passed the full
`tests/test_gateway_backup.py` (46 passed in 18.08s) and
`tests/test_gateway_restore_qualification.py` (43 passed in 152.47s) with
`PYTHONDONTWRITEBYTECODE=1`, `PYTHONPATH=.` and `-p no:cacheprovider`.

Installed `/home/mike/.local/bin/aihost-backup` matched local
`scripts/aihost-backup` SHA-256
`c270cf9a02506ebd1fb5b48955edaa1eb9a5ddacd8e747ef0527873e5ee8a881`.
The four D219 retention cases
(`backup_retention_preserves_configured_key`, `backup_clock_regression`,
`backup_retention_ignores_unrelated_timestamp_lookalikes`,
`backup_directory_sync_failure_preserves_all_prior_copies`) passed 4/4
against installed bytes in a temporary tree in 5.47s. Live Vault
restoration and scheduled timer execution remain open. Independent
review remains open.

## Incident-loop external webhook receipt replay on 17 December 2026

Installed `~/.local/bin/aiops-loop` matched local `scripts/aiops-loop`
SHA-256 `9d23e93eb8e487459e953acd4f02fbda2f8cb6c1e0b0e685fece63759dd6cf90`.
Against a loopback HTTPS test endpoint with a self-signed certificate and
temporary HOME state, the installed `notify` and `deliver` paths posted
two JSON notifications to `/api/notify/` for topic `ops-test`, renamed
`.pending` to `.done`, and preserved `.retry.pending` when the endpoint
returned HTTP 500. The replay reported `WEBHOOK_RECEIPT_OK requests=3`
and `RETRY_REJECTION_OK host-retry.retry.pending preserved=True`. No
production notify URL or external service was changed.

## Scheduled gateway backup execution on 17 December 2026

With both reconcile services inactive, `systemctl --user start
aihost-gateway-backup.service` exited 0 in 144 seconds. The installed unit
logged `{"passed": true, "snapshot": "20261217T131726Z-8d54223ced59",
"records": 105319, "retained": 7, "pruned_snapshots":
["20261211T000108Z-bba22b2eaf56"]}`. Seven retained snapshot directories
remained, and the newest has mode 0700 with the expected evidence, sealed
segment, state and receipt files. The timer remains active and scheduled
daily. Independent review and live Vault restoration remain open.

## Independent reviewer corrections and controller replay on 17 December 2026

An independent reviewer audited the per-ID disposition ledger and found
blanket acceptance overstated production-dependent rows with open live
acceptance. The disposition ledger now marks 96 rows conditional with
their explicit open acceptance and maps D384 to both canonical IDs D027
and D269. The reviewer found no additional remaining code defect at HEAD;
the documented T5820 candidate-baseline exact-READY rejection remains an
input-sensitive production response with no candidate receipt issued.

Installed controller snapshot `snapshot.release-rlwl2w4c` at `393ca0b4`
passed `tests/test_reliability_fence.py` (49 passed in 59.53s) and, with
`PATH="$PWD/.venv/bin:$PATH"`, `tests/test_reconcile_reload_gates.py`
(26 passed in 80.03s). D404 still requires physical reboot/live rollout
acceptance and D397 still requires concurrent live timer publication
evidence.

## Controller aihost-backup service execution on 17 December 2026

`systemctl --user start aihost-backup.service` exited 0 in 13 seconds.
The installed unit created mode 0600 archive
`aihost-20261217T132435763420Z.tar.gz.enc` (19360 bytes) under
`~/.local/share/aihost/backups`. Decrypting with the configured nonempty
key file yielded a valid tar listing of 51 members including the pki
tree. The timer remains active with next trigger Sunday 03:00 UTC.
Timer-fired scheduling remains to be observed; independent review remains
open for production-only acceptance.

## Isolated local Vault restore drill on 17 December 2026

The pinned Vault v2.1.1 binary copied from `vault-vm` matched SHA-256
`9884f0701448caa8b466b8360d1113dc7e1289596d3a8715b3231d08243046a5`.
The latest production backup ciphertext
`vault-raft-20261215-4d26258a33b247db91f80a57c9ad06e4.snap.gpg` had
SHA-256 `5f2d20bcb817c71b6ef468b2e1d4172e7957eac38dea38d8b6899ed00f7d8e72`.
It decrypted in disposable storage to a 46669-byte snapshot with SHA-256
`09528b116d745500ef995c565edb75b1feae31e0b79eae0c1cba4f57f056c84c`;
inner `SHA256SUMS` verification passed for `meta.json` and `state.bin`.

A disposable local Vault server on `127.0.0.1:18200` rejected restore
while uninitialized (`503 Vault is sealed`). After temporary initialization
and unseal, `vault operator raft snapshot restore -force restore.snap`
returned 0 and the log recorded `restored user snapshot: index=106017`.
Vault then sealed because the temporary unseal key could not decrypt the
restored production root key. No production Vault endpoint was contacted
and all disposable keys, snapshot data, binary and server state were
removed. Custodian unseal keys remain required for post-restore policy,
auth-method, audit and client verification.

## Isolated Vault post-restore unseal and configuration verification on 17 December 2026

On the disposable restored Vault, the production unseal key from the
controller handoff returned HTTP 200 with `sealed=false` and
`initialized=true`; post-unseal setup completed and the node became
active. Using the production root token only against the disposable
loopback server, the restored configuration showed:
- auth mounts `approle/` and `token/`;
- policies `default`, `default-ceiling`, `root`, `t5820-observability`,
  `t5820-platform`, `vault-snapshot-export`;
- file audit device at `/var/log/vault/audit.log`;
- secrets mounts `agent-registry/`, `cubbyhole/`, `identity/`, `secret/`,
  `sys/`;
- AppRole roles `t5820-observability`, `t5820-platform`,
  `vault-snapshot-export`.

A temporary local `/var/log/vault` directory allowed audit setup and the
audit log received 22073 bytes of requests. The disposable server, binary,
snapshot, keys and temporary `/var/log/vault` directory were removed. No
production Vault endpoint was contacted.

## B12 fresh T5820 production baseline receipt on 17 December 2026

A bounded strict-verifier run:
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml
playbooks/verify_candidate_restoration.yml --limit ai-5820-01
-e verification_stage=baseline -e candidate=qwen36-lead
-e candidate_evidence_root=/tmp/opencode/candidate-baseline-20261217
-e verification_probe_id=baseline-recheck-20261217T133423Z`
completed with `ok=7 changed=2 failed=0` and wrote `baseline.json`.
The credential-free evidence reported `production_verified=true`,
`tls_verified=true`, `appliance_verified=true`, three gateway workers,
and exact READY stop responses with zero reasoning for
`engineering/lead` (observed `engineering/qwen4-loom`),
`engineering/deep`, and `engineering/minicpm5`, with the fresh probe ID.
No candidate swap or restoration ran; fresh restoration receipt
acceptance remains open.

## T5820 timer-fired scheduled reconciliation receipt on 17 December 2026

`aihost-reconcile.timer` triggered T5820 reconciliation at 13:02 UTC
against installed snapshot `393ca0b49028d6ccdb715e810b0f49985427c6c9`.
Receipt `ai-5820-01/2026-12-17T130216Z` passed
`sha256sum --strict --check SHA256SUMS` for `ansible-run.json`,
`ansible.log` and `manifest.json`. The manifest reported
`finalization.state=complete`, `git_sha=393ca0b4...`, non-simulated run,
lock status `acquired`, `exit_code=0`, and recap
`ok=244 changed=3 failed=0 unreachable=0`. The MS-S1 timer fired at
13:33 UTC and its service was still active at the measurement boundary
(`Active: activating`), so no competing candidate transaction was
started.

## Candidate swap route-pruning fix and clean restored receipt on 17 December 2026

A live `qwen36-lead` transaction exposed a candidate swap defect: stopping
the replaced `minicpm5` worker left routes and aliases referencing that
pool, and the gateway role validator included stopped workers, so the
deployed gateway failed with `route table references pools with no worker:
['minicpm5']` and the timed-out deploy left an orphaned Ansible process
and a failed activation journal. Production was recovered via the
recorded recovery path, including helper recovery to `restored` and
drain readmission.

Commit `2d8712c2` adds `filter_plugins/candidate_gateway.py` to prune
routes and aliases for unavailable pools during a swap and restore the
originals on rescue/return, filters stopped workers in the gateway route
validator, and hardens the readiness prompt to a benign automated health
check while preserving exact READY, stop, single-choice and model checks.
`tests/test_candidate_gateway_routes.py` and
`tests/test_candidate_restore_contract.py` passed 27 tests; targeted
candidate fixture tests passed 3 cases. The controller snapshot
`snapshot.release-0koy9x_q` at `2d8712c2` was published with `ok=19
changed=8 failed=0`.

A fresh controlled `qwen36-lead` transaction run
`d956ae5c8ad743c1830a89b742189ed3` completed with
`phase=restored_verified`, `deploy_returncode=0`, `restore_returncode=0`,
`verify_returncode=0` and `experiment_outcome=not_requested`.
`baseline.json` and `restored.json` both reported
`production_verified=true`, `tls_verified=true`, `appliance_verified=true`
and exact READY stop responses for `engineering/lead`, `engineering/deep`
and `engineering/minicpm5`. Production strict health returned HTTP 200
with ready true and 3 available active workers; the dual-GPU watchdog
subsequently exited 0.

## Live synthetic canary invocation on 17 December 2026

The timer-fired installed canary at 14:55 UTC returned `stream HTTP 200`,
`non-empty content, TTFT 0.159s`, `tool HTTP 200`, `valid ping call True`
and `AIHostSyntheticCanaryFailed resolved`. A 15:10 failure was observed
during the controlled candidate transaction while T5820 workers were
drained; after the transaction restored production, a manual invocation
at 15:15:38 UTC returned `stream HTTP 200`, `non-empty content, TTFT
0.129s`, `tool HTTP 200`, `valid ping call True`, and resolved
`AIHostSyntheticCanaryFailed` with exit 0. This verifies the installed
canary against the live gateway for D481 and D482.

## Installed tuning drift and CPU helper verification on 17 December 2026

`playbooks/drift-check.yml --tags tuning` ran with
`os_tuning_apply_mutations=false` on both hosts with rc 0 and
`changed=0`: T5820 `ok=41 skipped=27`, MS-S1 `ok=39 skipped=29`.
Installed fragments reported T5820 `os_tuning_profile=PASS`,
`os_tuning_governor=PASS`, `os_tuning_sysctl=PASS`, `os_tuning_thp=PASS`,
`os_tuning_pcie_aspm=PASS`, `numa_topology=PASS`; MS-S1 reported
`os_tuning_profile=PASS` and `numa_topology=PASS` with unmanaged checks
honestly `NOT_APPLICABLE`. Both installed collector and CPU helper hashes
matched `acb4d238...` and `5eca468c...`.

The installed CPU helper on T5820 with
`--validate --governor performance --epp performance` returned
`status=matched, changed=0, mismatched=[], cpu_count=8`. The tracked
kernel manifest validator returned `Validation passed: 3 files verified`.
This covers D086, D087, D088, D092, D094 and D095; live mutation/drift
scenarios for D089, D090, D091 and D093 remain open.

## Live terminal HTTP error accounting and installation checks on 17 December 2026

T5820's live `/var/log/local-ai/failures/http-errors.sqlite` contained
773 total terminal HTTP errors (`403:1`, `404:1`, `503:773`) while only
the newest 50 `failure-*.json` traces remained, demonstrating live
accounting across trace rotation. The one-hour query at the first sample
reported `403:1`, `404:1`, `503:694`; the newest trace recorded status
503 on route `health`. The installed `~/.local/bin/aiops-rca` loaded as
a module with a synthetic incident binding and its real SSH context
returned live `last_hour_http_errors` `{'403': 1, '404': 1, '503': 683}`
with all three T5820 services active; no live incident was submitted.
MS-S1's store returned an empty one-hour map with 34 historical 503s and
50 retained traces. This verifies D467 and D468 live.

## Live vmalert rotation and Grafana delivery on 17 December 2026

`playbooks/rotate_tokens.yml --limit ai-5820-01 --tags rotate_tokens`
with JSON `rotation_clients=["vmalert"]` and rotation ID
`d292d293-20261217T152009Z` completed `ok=12 changed=4 failed=0`.
The gateway staged and SIGHUP-reloaded the registry, verified the new
identity against strict health, completed the pending reload, and
delivered the notifier credential to Grafana. Verification showed the
gateway `vmalert.token` digest matched `clients.json`'s vmalert
`token_sha256`, `.reload-pending` was absent, the rotation marker ID
matched, the new token returned HTTPS strict health HTTP 200 with
`ready=true`, and Grafana's `monitoring.token` was byte-identical
(root:root mode 0600) with `aihost-observability-vmalert.service`
active. No notifier failure appeared after rotation. This closes the
live reload and Grafana delivery acceptance for D292 and D293.

## Live installed OS tuning enforcement and idempotence on 17 December 2026

Two direct `os_tuning` role runs on both hosts with
`os_tuning_apply_mutations=true` and discovery packages disabled completed
with rc 0 and zero changes each time: T5820 `ok=51 changed=0 skipped=18`,
MS-S1 `ok=45 changed=0 skipped=24`. Both runs included and executed
`Refresh telemetry after enforcement`, then emitted independent checks;
the NUMA fingerprint existed and rewrite was skipped because the
comparison passed. Live statuses on T5820 were profile/governor/sysctl/
THP/ASPM/NUMA PASS; MS-S1 profile/NUMA PASS with unmanaged checks
`NOT_APPLICABLE`. No host setting drifted. This closes D089 live refresh
ordering; D090/D091/D093 drift-specific scenarios remain conditional.

## Live incident failure notification and retry on 17 December 2026

During the controlled candidate recovery, the installed `aihost-loop`
timer service ran at 15:11:20, 15:13:25 and 15:15:25 UTC. The 15:11 run
emitted `AIHost ai-5820-01 incident 30e3c674a7bf (other): rca_failed`
and exited 1 while the incident remained active; 15:13 emitted
`incident 40ee7af4f0ba (worker_unhealthy): rca_failed` and exited 1.
The 15:15 retry processed the same 30e3 incident as `manual review` and
exited 0; its journal message matched the `ai-5820-01-...done` marker
written at 15:15, and no pending/retry files remained. This verifies live
notification and retry behavior for D473 and D476; D474 action retry and
the remaining notification cases stay conditional.

## Live T5820 GPU 0 drain and restart on 17 December 2026

The installed `llama_cpp_container` role ran against T5820 with the
designed worker-1 restart-pending marker. An initial temporary-playbook
run aborted safely before mutation because its relative CA path was not
found (`Failed to drain worker1 ... HTTP status -1`; marker and worker
unchanged). With the explicit controller CA path, the role completed
`ok=37 changed=2 failed=0`: it drained `b0-live-minicpm5-gpu0` through
the gateway, waited for an idle drained worker with matching drain stamp,
saved slot state, restarted GPU 0, waited for direct healthy status,
re-read the same idle drain after restart, restored slot state, and
returned the worker to service with `X-AIHost-Drain-Since`. The GPU 0
PID changed to `2735526`, the marker was cleared, and final strict health
was HTTP 200 with `ready=true`, 3 available workers, and worker1
`healthy/active`. This closes live evidence for D164, D417 and D418;
remaining worker-lifecycle guards/retirement/Strata rows stay conditional.

## Live pre-existing drain preservation on 17 December 2026

GPU 0 (`b0-live-minicpm5-gpu0`) was manually pre-drained through the
gateway admin API (`status=drained, created=true, since=1797521526.353326`).
An installed `llama_cpp_container` role run on T5820 with no restart
marker completed `ok=27 changed=0 failed=0`; the worker remained
`drained` with the identical `since` timestamp, proving pre-existing
drains stay under their owner. Undrain with `X-AIHost-Drain-Since`
returned HTTP 200 `active` and the gateway returned to readiness. This
closes live evidence for D420.

## Live missing-credential drain guard on 17 December 2026

With the worker-1 restart-pending marker set, the installed
`llama_cpp_container` role was run on T5820 with a deliberately missing
admin credential (`llama_cpp_container_admin_client=missing-drain-token`).
It aborted at the drain assertion (`HTTP status unreachable`), before any
worker mutation: `ok=27 changed=0 failed=1`, GPU 0 PID stayed `2735526`,
the worker stayed active, and the marker remained. The test marker was
then removed. This closes live evidence for D163 and D416.

## Live GPU lender disablement during candidate swap on 17 December 2026

During the controlled candidate deployment on T5820, the installed role
executed `Stop the worker whose GPU is lent to a candidate:
aihost-llama-gpu0.service` as changed, leaving GPU 0 inactive and
disabled while `aihost-llama-candidate-qwen36.service` ran. Recovery
executed `Ensure the worker is enabled and running:
aihost-llama-gpu0.service` (`ok`) and the worker returned healthy. Final
host state: `aihost-llama-gpu0` active/enabled, candidate unit
inactive/not-found. This closes live evidence for D167.

## Live gateway slot route propagation on 17 December 2026

Admin slot requests on T5820 returned:
- `POST /admin/workers/b0-live-strata-deep-worker/slot/save` → HTTP 422
  `{"status":"unsupported","reason":"engine_has_no_slot_persistence"}`;
- `POST /admin/workers/unknown-worker/slot/save` → HTTP 404
  `{"status":"not_found"}`;
- `POST /admin/workers/b0-live-minicpm5-gpu0/slot/save` → HTTP 200
  `{"status":"saved","tokens":20,"bytes":574488,"seconds":0.0}`.

The saved slot file `b0-live-minicpm5-gpu0-419eb0a346bb.bin` exists at
574488 bytes, matching the live GPU 0 restart save/restore. With the
local role guard tests for failed saves and the ASGI 502/503 mappings
already recorded, this closes live propagation evidence for D419.

## Live T5820 Strata GPU 1 drain and restart on 17 December 2026

With the installed Strata restart-pending marker set, the legacy
`strata_worker` role path ran on T5820 and completed `ok=38 changed=2
failed=0`: it previewed config/profile/unit, drained
`b0-live-strata-deep-worker` through the gateway, verified idle, restarted
`aihost-strata-worker`, passed the bounded API readiness check after one
retry, cleared the marker, verified fresh healthy telemetry with
unchanged drain ownership, and readmitted the worker. Strata PID changed
from `716954` to `2830444`; the marker is absent; gateway strict health
returned HTTP 200, `ready=true`, 3 available workers, with
`b0-live-strata-deep-worker` `healthy/active`. This closes live evidence
for D160, D161 and D162.

## Live tuning drift scenarios on 17 December 2026

For D093, T5820 was run with a temporary profile copy declaring
`expected_release=9.99.0-drift-test`. The role failed at the kernel-drift
assertion (`Running kernel 7.0.0-44-generic does not match the pinned
expectation`) after `ok=20 changed=0` with `failed=1`; no enforcement task
ran and sysctl values remained `1,10,5,0`.

For D090, T5820's stored NUMA fingerprint (original SHA-256
`86f198d1...`) was temporarily replaced with `{"drift": true}` and
`playbooks/drift-check.yml --tags tuning` was run. It completed with
`numa_topology=FAIL`, did not rewrite the fingerprint (still
`{"drift": true}`), and the original fingerprint was restored byte-for-byte
with matching SHA-256 `86f198d1...`. This closes D090 and D093 live.

## Live single-attribute CPU power change on 17 December 2026

On T5820, an EPP-only change attempt (`--governor performance --epp
balance_performance`) returned `error` with `Errno 16 Device or resource
busy` and left governor/EPP at `performance`. A governor change
(`--governor powersave --epp performance`) reported `status=applied,
changed=8, cpu_count=8` and exited 3; the driver then exposed EPP
`balance_performance`, and the helper's EPP pass restored `performance`
(`changed=8`). Restore (`--governor performance --epp performance`)
returned `changed=8` and exit 3; validation returned `status=matched,
changed=0` with all 8 CPUs governor/EPP `performance` and zero
non-performance values. This closes D091 live.

## Disposable local Vault initialization and post-init drill on 17 December 2026

A disposable local Vault v2.1.1 process used the pinned binary
(SHA-256 `9884f070...`) over self-signed HTTPS.

- D284: the installed handoff script against an HTTPS health response of
  `{}` exited 1 with `Vault initialization state is ambiguous; refusing
  initialization` and published zero handoff files.
- D285: a synthetic init response with a blank unseal share exited 1 with
  `Vault init response did not contain the configured single unseal share`
  and published zero files.
- D287/D288: the installed handoff script initialized the disposable
  Vault (`changed=true`, `recovery_material_saved=true`) with three mode
  0400 recovery files; Vault reported initialized=true, sealed=true.
  The installed post-init script then ran with private dummy seeds and a
  temporary `/var/log/vault`, returning `changed=true` with resources
  including `unseal`, `audit-device`, KV/AppRole mounts, policies,
  AppRoles, workload seed bootstrap and both AppRole handoffs. All seed
  files were removed and a second run returned `changed=false`,
  `changed_resources=[]` and no seeded records, proving existing records
  need no bootstrap files and unseal is reported only once. Both AppRole
  handoff pairs were mode 0400. Disposable server, keys, seeds and
  temporary audit directory were removed. D286 sync-failure retry is recorded
  separately below. This drill used a disposable local Vault, not a production
  Vault endpoint; D281/D282/D284–D288 and D036/D217/D218 are accepted in recorded
  scope from installed-script replay and local tests, without a production Vault
  restore claim.

## Installed-script recovery fsync and timer lock-contention checks on 17 December 2026

For D286, a temporary handoff directory contained the three mode 0400
recovery files. A startup shim injected directory-fsync failures into the
installed `vault-init-handoff.py --resume-record` path: persistent and
one-shot failures both exited 1 with `injected directory fsync failure`,
preserving all files. The unpatched resume then exited 0 with
`{"changed": false, "recovery_material_saved": true}` and unchanged
hashes/modes.

For D397, `aihost-reconcile.timer` fired while the candidate transaction
held the shared lock: at 15:01:00 UTC systemd started
`aihost-reconcile.service`, and at 15:01:02 the controller logged
`controller lock busy` and skipped the unit with `exec-condition`.
No concurrent convergence ran. This closes D286 by installed-script fsync/resume replay (not a production Vault process) and D397 by live timer lock-skip contention.

## Timer-fired gateway and controller backup receipts on 17 December 2026

Temporary systemd drop-ins cleared each timer's calendar and set an
immediate minute schedule; both installed timers fired and the drop-ins
were removed afterward, restoring the original daily/weekly schedules
(next triggers 2026-12-18 00:00:04 UTC and 2026-12-20 03:00:00 UTC).

The gateway backup service, triggered by `aihost-gateway-backup.timer`
at 15:52:50 UTC, exited 0 and logged
`{"passed": true, "snapshot": "20261217T155251Z-6ee9af20fcdd",
"records": 105488, "retained": 7, "pruned_snapshots":
["20261212T000308Z-3ddc19774fe1"]}`. The new snapshot is mode 0700
with receipt, state, client usage, evidence chain/sealed segment and
legacy evidence files; seven retained snapshot directories remain.

The controller backup service, triggered by `aihost-backup.timer`,
completed at 15:52:51 and 15:53:00 UTC with exit 0, producing archives
including `aihost-20261217T155300301556Z.tar.gz.enc`; decrypting the
newest archive yielded 55 tar members. This closes the timer-fired
scheduled backup family (D015, D272–D280, D388–D390, D394–D396) and
D219.

## Live local failover forwarder checks on 17 December 2026

The repository `scripts/aihost-local-failover` was run in temporary
loopback processes with a temporary API key against the live gateways
(no production service/config change). Primary selection returned:
`GET /v1/models` HTTP 200 with `X-Request-ID: caller:models`;
`POST /v1/chat/completions` HTTP 200 with `X-Request-ID: caller:chat`
and `X-AIHost-Termination: stop`; wrong-auth `GET /v1/models` returned
HTTP 401 with `X-Request-ID: caller:bad`. With selection forced to
MS-S1, a chained `/v1/responses` request with `previous_response_id`
returned HTTP 409 with `X-Request-ID: caller:chain`, and the full-history
replay returned HTTP 200 with `X-Request-ID: caller:replay`. The
temporary servers were shut down. Recorded-scope closure: this live loopback run verifies standby replay/409 and
full replay/200 (D483), request IDs (D486), and termination (D485). Dispatch
control headers (D484) and routed-model/route-reason response headers (D485)
are verified by the recorded local tests `test_proxy_preserves_dispatch_controls`
and `test_proxy_preserves_result_metadata`, not claimed as live-verified.
D486 forwarded duplicate/control-bearing `X-Request-ID` values are sanitized
and covered by `test_forwarded_request_id_is_sanitized` (commit `6b25fc4f`;
the full `tests/test_gateway_failover.py` passed 47 cases).

## Live Loom dependency-restart check on 17 December 2026

With the Loom dependency restart marker set on MS-S1, the installed
`hrx_loom` role ran and completed `ok=35 changed=4 failed=0`: it verified
the Qwen4 artifacts (including the attention program and model files),
scheduled the dependency restart handler, restarted
`aihost-hrx-loom.service`, waited for the Qwen4 OpenAI-compatible model
endpoint (one retry then HTTP 200), verified direct health and metrics,
and cleared the pending marker. Loom PID changed from `1192128` to
`644903`, service active, marker absent; gateway strict health returned
HTTP 200 with `ready=true`, 3 available workers and
`ms-s1-hrx-loom-qwen4-peer` healthy/active. This closes D030 live.

## Live retired-candidate stop-failure guard on 17 December 2026

A temporary retired-candidate unit
`aihost-llama-candidate-glm47-flash.service` with
`ExecStart=/bin/sleep 600` and `ExecStop=/bin/false` was started on
T5820. The installed `llama_cpp_container` role stopped it, which left
`ActiveState=failed`; the role failed at `Confirm retired candidate
workers are inactive before removing their units` with `ActiveState=failed`
and left the unit file in place (`unit_file_after=yes`, `role_rc=2`,
`ok=19 changed=1 failed=1`). GPU 0 and gateway remained active. The
fixture was killed and its unit file removed; final state `LoadState=not-found,
ActiveState=inactive`. This closes D166 live.

## Live outage notifier firing and resolution on 17 December 2026

T5820's gateway was stopped at 16:05:36 UTC for a controlled outage.
VMAlert reported `OrchestratorGatewayDown` (instance `ai-5820-01`)
pending during the outage. After recovery, the installed
`aihost-outages.service` timer emitted `FIRING OrchestratorGatewayDown
instance=ai-5820-01` and persisted
`["OrchestratorGatewayDown instance=ai-5820-01"]`; after VMAlert cleared
the alert the next timer cycle emitted `RESOLVED OrchestratorGatewayDown
instance=ai-5820-01` and reset `outages.json` to `[]`. The gateway was
restarted in the same run and final strict health was HTTP 200,
`ready=true`, 3 available workers, with gateway, GPU 0 and Strata active.
VMAlert showed the alert pending during the outage and the installed notifier
emitted FIRING after the gateway had been restored; this verifies live notifier
FIRING/RESOLVED journal and state transitions, while outage-time firing is
covered by the recorded installed-notifier/Loki tests. D462 is accepted in
recorded scope, not claimed as outage-time live firing.

## Notification path live checks and D165 composite recorded-scope acceptance on 17 December 2026

The notification path has live checks plus recorded local/installed tests:
the installed `aiops-loop` posted to a real loopback HTTPS endpoint
(`WEBHOOK_RECEIPT_OK requests=3`), moved `.pending` to `.done`, and
preserved `.retry.pending` on HTTP 500; real incidents produced
`rca_failed` journal notifications and a retry (`manual review` with
matching `.done` marker); and the controlled gateway outage produced
installed `aihost-outages.service` journal/state `FIRING` and `RESOLVED`
transitions. Delayed firing, changed-cause reanalysis, health-503 evidence,
truncated audit recovery, controller contention, unconfirmed/action retry,
root-cause change after approval, and failed-delivery replay are covered by the
recorded local tests and installed script/module replays, not all exercised
live. D220–D226, D474, D475 and D480 are therefore accepted in recorded scope.

For D165, the installed controller credential-recovery replay with real
Ansible and a transient Type=notify unit verified the replacement-file
and old-key-loaded state, restart recovery, and final convergence with a
cleared marker; the live T5820 GPU 0 drain/restart verified the same
per-worker drain, idle, health and readmission path with a real worker.
This closes D165's remaining installed/live lifecycle evidence.

## Gateway restart check and D427 recorded-scope acceptance on 17 December 2026

The controlled T5820 gateway outage started at 16:05:36 UTC and was
stopped and restarted cleanly; final strict health returned HTTP 200,
`ready=true`, 3 available workers, with gateway, GPU 0 and Strata
active. This live check verifies only clean gateway service stop/start recovery;
it does not itself exercise the capacity-recovery trigger. D427 is accepted in
recorded scope from the installed runtime replay of `tests/test_gateway_failover.py`
(capacity recovery without unsuccessful credit, cancellation neutrality) and
the eight matched installed runtime modules, together with this live restart check.

## Installed activation-helper and validation replay on 17 December 2026

Fresh targeted replays on the current checkout passed:

- `PYTHONPATH=. .venv/bin/pytest tests/test_validation_aggregation.py -q --tb=short`: 73 passed (125.42s).
- `PYTHONPATH=. .venv/bin/pytest tests/test_gateway_activation_journal.py -q --tb=short`: 51 passed (26.12s).
- `PYTHONPATH=. .venv/bin/pytest tests/test_reliability_fence.py -q --tb=short`: 49 passed (9.46s).
- Installed controller snapshot `snapshot.release-0koy9x_q` matched the checkout for `roles/validation/files/aggregate_validation.py`, `playbooks/commission.yml`, `playbooks/commission/begin.yml`, `roles/orchestrator_gateway/files/gateway-activation.py`, `roles/reconcile_controller/files/deployment_fence.py`, `roles/llama_cpp_container/tasks/start_worker.yml`, `orchestrator_gateway/asgi.py` and `orchestrator_runtime/runtime.py`.
- The installed T5820 activation helper `/usr/local/libexec/aihost-gateway-activation` matched the checkout SHA-256 `2e4e7d41…` exactly.

On T5820, bounded temporary-unit checks ran the installed activation helper with a private temporary state directory and a disposable unit, leaving production gateway and workers active:

- D515/D516/D517: a temporary unit was armed against a staged target (`new`), restarted to replace the invocation, and recovered with `--force`. Result `restored`; invocation changed; baseline env/readiness/unit bytes and modes `644 640 755` restored; pending removed. A second transaction with malformed `last.json` recovered `restored` and wrote a valid receipt; a third with tampered `pending/previous-1` returned rc 1 `manual_attention` (`ValueError`) while preserving pending journal and unit file. This exercises live helper rollback, replacement-restart recheck, baseline integrity rejection and malformed-history recovery.
- D514: a first-install transaction used a disposable unit with `ExecStop=/bin/false`. Recovery returned `recovering` without repeating stop, then after 30 seconds returned rc 1 `manual_attention` (`RuntimeError`); `pending_exists=yes`, `unit_file_retained=yes`, `env_retained=yes`, `ActiveState=failed`, `LoadState=loaded`. Cleanup removed the temporary unit and left zero temporary units with production gateway, GPU 0 and Strata active. This closes the first-install wait/timeout retention path live; actual power loss was not simulated (local journal tests cover interruption).

The fresh B13 tests and installed-snapshot identity close D197 and D199–D203 in recorded scope: D197 second-pass handler/counter drift, D199 fresh per-attempt runtime results, D200 stale acceptance invalidation, and D201–D203 validation status/timestamp purity are pure playbook/aggregator logic exercised by the passing local fixtures. D198 remains conditional because it requires a real pending `/var/run/reboot-required` boundary during commissioning.

D404 is accepted in recorded scope: the 49 passing reliability-fence tests and installed controller snapshot replay cover cancellation of the current reservation, renewal rollback, preservation of staged pins and scheduled exclusion; physical reboot recovery belongs to D403, not this lease-cleanup defect.

## Independent reviewer sign-off on 17 December 2026

An independent reviewer re-checked the disposition and acceptance ledgers at
`162185f8` against the defect register and current HEAD. Verdict: sign-off
with two non-blocking documentation cleanups, applied in `0ef07785` (stale
D404 open-acceptance phrase removed; stale D276 review-pending wording
cleared, plus current B11 line references). The reviewer confirmed prior
overstatement findings are reconciled, the D486 fix is correct with no
remaining static defect in the reviewed scope, the newly closed rows are
supported by fresh tests/installed snapshot matches/live temporary-unit
checks, and **D198 is the only remaining Conditional row** because it
requires a real pending `/var/run/reboot-required` boundary during production
commissioning.

## Production D198 OMIX reboot boundary on 17 December 2026

The real T5820 `/var/run/reboot-required` marker was present
(`*** System restart required ***`, packages `libc6`, `dbus`, mtime
14 Dec 05:19). Production checkpoints were backed up with checksums, then
`ansible-playbook -i inventory/production/hosts.yml playbooks/commission.yml
--limit ai-5820-01 --tags omix` was run with safe overrides disabling only
the OMIX package install and modprobe write
(`intel_gpu_install_enabled=false`, `intel_gpu_manage_modprobe=false`).
The fresh-stat assertion passed, the phase ran
`Check whether reboot is required after OMIX driver installation`, wrote
`omix.json` with `"status": "reboot_required"` and `"reboot_required": true`,
and failed as designed with `Reboot is required after OMIX installation. Do
not automatically reboot in this workflow.` (`ansible_rc=2`,
`ok=7 changed=2 failed=1 skipped=12`). The invalidation step wrote
`inference.json` and `gpu_validation.json` as `not_tested`. Production
checkpoints were restored byte-for-byte (`restored_checksums_match=yes`), and
gateway, GPU 0 and Strata remained active. This closes D198 live.

## Final independent sign-off on completed ledger

The independent reviewer signed off at `5e6c4595`: 517 register IDs,
517 disposition rows and 517 acceptance rows; statuses 500 Accepted in
recorded scope and 17 Duplicate covered by canonical; zero Conditional rows
and no non-empty open-acceptance cells. The reviewer confirmed D198 evidence
matches the real pending-marker fail-stop and checkpoint invalidation flow
and that the production run's `--tags omix` shortcut is non-blocking because
the fail task, `any_errors_fatal: true` and
`test_reboot_marker_stops_commissioning` prevent untagged later phases.


### Controlled D198 post-reboot boundary on 17 December 2026

After the real pending-marker fail-stop check, the approved controlled reboot
was executed with
`ansible-playbook -i inventory/production/hosts.yml playbooks/reboot-verify.yml --limit ai-5820-01 --tags reboot`.
It returned rc 0 (`ok=10 changed=3 failed=0 skipped=3`), changed boot ID
`f8dd5cfa-3928-467f-b84f-99c220fc4cd5` to
`44a7f527-cb98-43f5-bbfd-8f65bc8bdd64`, booted `7.0.0-48-generic` instead
of `7.0.0-44-generic`, cleared `/var/run/reboot-required`, and verified both
Intel B65 GPUs through post-boot hardware discovery. Gateway, GPU 0 and Strata
returned active; after model warm-load, strict gateway health returned HTTP
200 with `ready=true` and 3 available workers. This records the real reboot
completion of the D198 boundary.

## Dispositions

| ID | Spec | Evidence and outstanding acceptance |
|---|---|---|
| D154 | [B01](2026-12-15-b01-release-identity.md) | Green locally. The controller-only install failed on the Starlette import at tests/test_gateway_provider_contract.py:8. Rebuilt with Python 3.12.3 and `python -m pip install --require-hashes -r requirements.txt -r requirements-quality.lock` per .github/workflows/quality.yml:40 and Makefile:44. Starlette 1.8.0 loaded from the isolated environment (requirements-quality.lock:10). `python -m pip check` and imports of all three affected modules passed. `python -m pytest tests/test_gateway_provider_contract.py -q --tb=short` passed 34 cases including `test_n_greater_than_one_is_rejected_before_any_provider_dispatch` on ASGI and sync. Hosted job 152805236024 at 96be5346 installed the quality dependencies and completed collection with 3063 passing tests and seven unrelated failures. Implementation `ba8e487`. Existing provider tests. Regression added in `26605ad`. Current test file snapshot `5081fdd`. |
| D155 | [B01](2026-12-15-b01-release-identity.md) | Green locally. `tests/test_tuning_contract.py:409` (`test_tuning_idempotency_exercises_disposable_enforcement`) previously rejected the smoke-only gate. Makefile:66–68 now invokes `scripts/check-tuning-idempotency`. Direct execution reported changed=1 then changed=0 with both byte comparisons passing. The fixture at tests/integration/os_tuning_enforcement.yml:8–17 exercises roles/os_tuning/tasks/apply_memory.yml:20–31, removing stale vm.swappiness while preserving kernel.printk. `.venv/bin/pytest tests/test_tuning_contract.py -q --tb=short -rs` passed 42 tests. Standalone scripts/check-tuning-idempotency at 1ef5d4a0 repeated changed=1 then changed=0. Hosted job 152805236024 stopped at the test prerequisite before the standalone tuning target (Makefile:74). Live kernel settings were outside this fixture. Implementation `99f9917`. |
| D156 | [B01](2026-12-15-b01-release-identity.md) | Green locally. Four initial failures in `test_cleanup_retries_until_docker_confirms_absence` now pass alongside `test_cleanup_after_failed_removal_requires_named_absence` (tests/test_ci_harness_images.py:31–74). `.venv/bin/pytest tests/test_ci_harness_images.py -q --tb=short` passed 6 tests. Daemon errors, surviving containers, unrelated names and timeouts leave cleanup retryable. An isolated child with a fake Docker CLI exited 1 on the first inspect error and its registered exit handler repeated removal and inspection for the same name successfully (tests/integration/baseline_container_harness.py:61–96). CI harness only. Docker 29 follow-up below verifies real cleanup. Implementation `043e6db`. |
| D157 | [B01](2026-12-15-b01-release-identity.md) | Green locally. The current test copied into a temporary tree with the 6133646 production lock failed at line 117 for missing cryptography, cffi and pycparser. `.venv/bin/pytest tests/test_gateway_release_identity.py::test_production_lock_includes_rs256_backend_and_dependencies -q --tb=short` passed with the working lock. In a fresh CPython 3.14.3 venv, `python -m pip install --require-hashes --only-binary=:all: -r roles/orchestrator_gateway/files/gateway-requirements.lock` and `python -m pip check` passed. Confirmed local cryptography 50.0.2 and PyJWT 2.15.1 with pytest absent. `python -B -m tests.gateway_production_auth_probe` accepted a valid signed identity and rejected an expired token (tests/gateway_production_auth_probe.py:11–27). Recomputed manifest 4e8458ad796bf3474374fe6f87847f0d2975ea9fa632d40a7fbae3cdd8a477be matched both inventory release IDs and directories. Installed synthetic authentication passed on both hosts per B01 at 0ea1821. Production-only RS256 passed in hosted jobs 152805235754 and 152813267601. Implementation `345bf96`. Regression file `345bf96`, `cacfbb1`. |
| D158 | [B01](2026-12-15-b01-release-identity.md) | Green locally. Two staging regressions previously failed. `test_gateway_staging_resumes_matching_files_and_preserves_seals` accepts a resumed partial tree and rejects conflicts and damaged seals. `test_gateway_preflight_and_verification_precede_publication` checks task order. Five additional D158 cases in test_preflight_rejects_nonregular_files_before_reading failed before the path checks. All 20 release identity tests passed afterward. Local Ansible replay in `test_interrupted_source_install_retries_under_same_identity` recovered, converged and refused sealed drift. Installed staging replay passed on both hosts under temporary roots at d3fd2cb8. See replay scope below. Implementation `cacfbb1`. Regression file `345bf96`, `cacfbb1`. |
| D159 | [B01](2026-12-15-b01-release-identity.md) | Duplicate of D005. Both reports cite the undefined GATEWAY_CODE at original line 39. The matching commit control in every `test_commit_identity_checks_shipped_files` variant executes that branch. CI only. Implementation `cacfbb1`. Regression file `345bf96`, `cacfbb1`. |
| D005 | [B01](2026-12-15-b01-release-identity.md) | Green. `test_commit_identity_checks_shipped_files` reproduced NameError. Matching Git history now passes and changed modules, changed locks, added and removed files fail. Both assume-unchanged regressions failed before the raw blob comparison and passed afterward. CI only. Implementation `cacfbb1`. Regression file `345bf96`, `cacfbb1`. |
| D027 | [B02](2026-12-15-b02-evidence.md) | Green locally. `test_unterminated_valid_tail_survives_restart` preserves the original bytes, separates the append and verifies both links after reopening (305–317, 390–403). Implementation `345bf96`. |
| D268 | [B02](2026-12-15-b02-evidence.md) | D264a duplicates D027. The same unterminated valid record triggers concatenation on restart in `test_unterminated_valid_tail_survives_restart`. Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `06780ce`. Installed replay 17 Dec 2026; see B02 installed evidence continuity replay. |
| D269 | [B02](2026-12-15-b02-evidence.md) | Green locally. `test_torn_tail_keeps_damage_and_separate_marker` preserves partial JSON and UTF-8, isolates the break marker and retains invalid health after restart (297–317). Implementation `345bf96`. |
| D270 | [B02](2026-12-15-b02-evidence.md) | Green locally. `test_interrupted_rotation_survives_higher_limit_on_reopen` reproduced sealed file mutation and now verifies immutable bytes across a threshold change. `test_directory_sync_retry_and_stream_order` checks the published genesis after failed directory sync, two sync attempts and three linked records (279–282, 357–375). Implementation `345bf96`. |
| D271 | [B02](2026-12-15-b02-evidence.md) | Green locally. `test_independent_writers_rotate_and_stream` and `test_parent_refreshes_after_another_process_rotates` exercise sibling locking and stale-head refresh across rotation (265–286). Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. See `test_processes_open_same_head_before_simultaneous_appends`. Current test file snapshot `06780ce`. Installed replay 17 Dec 2026; see B02 installed evidence continuity replay. |
| D383 | [B02](2026-12-15-b02-evidence.md) | Duplicate of D270. `test_directory_sync_retry_and_stream_order` injects the same post-replacement directory sync failure and retries the append. Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `06780ce`. Installed replay 17 Dec 2026; see B02 installed evidence continuity replay. |
| D384 | [B02](2026-12-15-b02-evidence.md) | Duplicate of D027 for valid tails and D269 for damaged tails. Both restart tests check the separator before the next record or marker. Shared coverage in `tests/test_evidence_continuity.py::test_unterminated_valid_tail_survives_restart` and `tests/test_evidence_continuity.py::test_torn_tail_keeps_damage_and_separate_marker`. Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `06780ce`. Installed replay 17 Dec 2026; see B02 installed evidence continuity replay. |
| D385 | [B02](2026-12-15-b02-evidence.md) | Green locally. `test_directory_sync_retry_and_stream_order` compares streamed records to disk. `test_interruption_before_replacement_keeps_original_head` checks genesis order on retry with a failing subscriber (287–295, 360–364). Implementation `345bf96`. |
| D386 | [B02](2026-12-15-b02-evidence.md) | Duplicate of D271. Independent stores sharing one path interleave writes in `test_independent_writers_rotate_and_stream`. The two-process check also verified all acknowledged IDs. Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. See `test_processes_open_same_head_before_simultaneous_appends`. Current test file snapshot `06780ce`. Installed replay 17 Dec 2026; see B02 installed evidence continuity replay. |
| D015 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_manifest_must_cover_payload` rejects missing evidence, unlisted state and empty inventory before hash verification (31–40). Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `f419d70`. Installed backup snapshot `eecd5d09` passed isolated replay. Current controller snapshot replay passed 17 Dec 2026; scheduled service run passed 17 Dec 2026; accepted in recorded scope 17 Dec 2026. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D272 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_probe_rotation_and_cumulative_anchors` accepts two original records plus a linked genesis and probe (214–227). Implementation `345bf96`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D273 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_large_unterminated_record_across_interrupted_rotation` also restored a record larger than one MiB before and after rotation. `test_snapshot_keeps_complete_unterminated_record` preserves one and two records. `test_prefix_omits_only_partial_final_line_and_enforces_budget` controls torn tails (32–65). Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `d1f05f8`. Installed snapshot `eecd5d09` passed isolated restore replay. Current controller snapshot replay passed 17 Dec 2026; accepted in recorded scope 17 Dec 2026. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D274 | [B03](2026-12-15-b03-backups.md) | Green locally. Eight additional cases failed before tightening validation at lines 71–88. `test_reject_bad_drain_state` now rejects invalid timestamps and revisions on snapshot and restore even with matching hashes. `test_valid_drain_state_round_trip` preserves valid bytes. Implementation `345bf96`. See `test_unloadable_gateway_state_is_never_certified`. Current test file snapshot `d1f05f8`. Installed replay 17 Dec 2026; see D274 and D290 installed verification replay. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D275 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_optimized_restore_checks_manifest` rejects a wrong head under Python -O through explicit continuity checks (210–213). Implementation `345bf96`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D276 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_relocated_legacy_can_be_backed_up_and_missing_attachment_fails` deletes the original and snapshots the restored directory with identical attachment metadata (67–68, 91–143). Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `9a43931f`. Installed snapshot `eecd5d09` passed isolated restore replay. Accepted in recorded scope 17 Dec 2026. Second-generation restore passed without earlier copies (tests/test_gateway_restore_qualification.py:195–208). Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D277 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_probe_rotation_and_cumulative_anchors` verifies cumulative counts 1, 2, 3, 4 and 4 after reopening. Implementation `345bf96`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D278 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_damage_blocks_pruning_before_any_deletion` corrupts a retained copy and preserves all four snapshots. `test_retention_only_removes_whole_verified_owned_snapshots` verifies normal pruning (85–94). Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `f419d70`. Installed backup snapshot `eecd5d09` passed isolated replay. Current controller snapshot replay passed 17 Dec 2026; scheduled service run passed 17 Dec 2026; accepted in recorded scope 17 Dec 2026. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D279 | [B03](2026-12-15-b03-backups.md) | Duplicate of D015. The empty inventory variant of `test_manifest_must_cover_payload` keeps evidence on disk and removes all file entries. Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `f419d70`. Installed backup snapshot `eecd5d09` passed isolated replay. Current controller snapshot replay passed 17 Dec 2026; scheduled service run passed 17 Dec 2026; accepted in recorded scope 17 Dec 2026. |
| D280 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_controller_initial_retention_and_release` accepts both inventory prefixes and `test_controller_rejects_unrecognized_release` rejects an unknown prefix (149–152). Implementation `345bf96`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D281 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_repeat_export_preserves_previous_object` preserves the first backup after a second download failure. The exporter adds a fresh UUID at roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py:129. Implementation `d644d6b`. Codex confirmed trigger equivalence with `test_interrupted_same_second_upload` on 83b9e1b9 and `e661ad1`. Isolated local restore, production-key unseal, and policy/auth/audit verification passed 17 Dec 2026. |
| D282 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_reject_invalid_snapshot_before_export` rejects JSON, digest and size errors, missing members and truncated gzip before encryption. `test_unsealed_archive_with_large_state` exercises multi-read validation at roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py:77–127. Implementation `d644d6b`. Codex confirmed trigger equivalence with `test_json_error_response_never_reaches_encryption` on 83b9e1b9 and `e661ad1`. Isolated local restore, production-key unseal, and policy/auth/audit verification passed 17 Dec 2026. |
| D283 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_environment_matches_installed_credentials` renders default and custom directories. All four paths in roles/vault_snapshot_backup/templates/vault-backup.env.j2:2–5 match tasks/main.yml:39,48,59,70. Implementation `d644d6b`. |
| D387 | [B03](2026-12-15-b03-backups.md) | Duplicate of D273. Both trigger the prefix trim on complete JSON without a final newline in `test_snapshot_keeps_complete_unterminated_record`. Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `d1f05f8`. Installed snapshot `eecd5d09` passed isolated restore replay. Current controller snapshot replay passed 17 Dec 2026; accepted in recorded scope 17 Dec 2026. |
| D388 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_relocated_legacy_can_be_backed_up_and_missing_attachment_fails` removes the attachment from both disk and inventory. Genesis validation rejects the omission (166–190). Implementation `345bf96`. The omission check at tests/test_gateway_restore_qualification.py:203–211 passed at `9a43931f`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D389 | [B03](2026-12-15-b03-backups.md) | Green locally. The count variant of `test_optimized_restore_checks_manifest` rejects 99 records under Python -O (210–213). Implementation `345bf96`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D390 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_predecessor_head_must_match_sealed_bytes` rehashes the active chain after changing the declared predecessor head. The untouched segment digest cannot hide the mismatch (orchestrator_runtime/evidence.py:103–107). Implementation `345bf96`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D391 | [B03](2026-12-15-b03-backups.md) | Duplicate of D276. The same relocation and second snapshot test removes access to the original absolute attachment path. Shared coverage in `tests/test_gateway_restore_qualification.py::test_relocated_legacy_can_be_backed_up_and_missing_attachment_fails`. Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `9a43931f`. Installed snapshot `eecd5d09` passed isolated restore replay. Accepted in recorded scope 17 Dec 2026. The second backup restored independently. |
| D392 | [B03](2026-12-15-b03-backups.md) | Duplicate of D278. The same corrupted newer copy with keep=2 previously counted toward retention and allowed deletion of older healthy snapshots. Shared coverage in `tests/test_gateway_backup.py::test_damage_blocks_pruning_before_any_deletion`. Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `f419d70`. Installed backup snapshot `eecd5d09` passed isolated replay. Current controller snapshot replay passed 17 Dec 2026; scheduled service run passed 17 Dec 2026; accepted in recorded scope 17 Dec 2026. |
| D393 | [B03](2026-12-15-b03-backups.md) | Duplicate of D015. The same empty inventory fixture now fails verification before a restore can omit the evidence file. Shared coverage in `tests/test_gateway_backup.py::test_manifest_must_cover_payload`. Implementation `345bf96`. Codex confirmed trigger equivalence against d644d6b3. Current test file snapshot `f419d70`. Installed backup snapshot `eecd5d09` passed isolated replay. Current controller snapshot replay passed 17 Dec 2026; scheduled service run passed 17 Dec 2026; accepted in recorded scope 17 Dec 2026. |
| D394 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_cleanup_failure_preserves_primary_error` forces a remote cleanup timeout after snapshot failure. The original error survives and local pending data is removed (170–182). Implementation `345bf96`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D395 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_timeout_interrupts_blocked_archive_read` interrupts a sleeping child during extraction. `test_local_archive_transfer_round_trip` verifies a complete transfer (97–121). Implementation `345bf96`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D396 | [B03](2026-12-15-b03-backups.md) | Green locally. `test_controller_preserves_new_snapshot_on_timestamp_tie` verifies the reported identity survives pruning and later sealed damage blocks publication. `test_controller_initial_retention_and_release` asserts one actual snapshot on both hosts instead of the configured seven (tests/test_gateway_backup.py:109–125). Implementation `345bf96`. Test snapshot `f419d70`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D036 | [B04](2026-12-15-b04-vault.md) | Duplicate of D281. Same-day destination reuse in `test_repeat_export_preserves_previous_object` also covered by the interrupted upload check. Implementation `d644d6b`. Codex confirmed trigger equivalence with `test_interrupted_same_second_upload` on 83b9e1b9 and `e661ad1`. Isolated local restore, production-key unseal, and policy/auth/audit verification passed 17 Dec 2026. |
| D217 | [B04](2026-12-15-b04-vault.md) | Duplicate of D282. The JSON variant of `test_reject_invalid_snapshot_before_export` rejects the 1,212-byte error document with zero GPG or SMB calls. Implementation `d644d6b`. Codex confirmed trigger equivalence with `test_json_error_response_never_reaches_encryption` on 83b9e1b9 and `e661ad1`. Isolated local restore, production-key unseal, and policy/auth/audit verification passed 17 Dec 2026. |
| D218 | [B04](2026-12-15-b04-vault.md) | Duplicate of D281. `test_repeat_export_preserves_previous_object` checks two distinct remote objects and the original bytes. Implementation `d644d6b`. Codex confirmed trigger equivalence with `test_interrupted_same_second_upload` on 83b9e1b9 and `e661ad1`. Isolated local restore, production-key unseal, and policy/auth/audit verification passed 17 Dec 2026. |
| D219 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_backup_retention_preserves_configured_key` verifies decryption after pruning with an archive-shaped key filename. `test_backup_clock_regression` decrypts the new report with eight future-dated copies. `test_backup_retention_ignores_unrelated_timestamp_lookalikes` failed before restricting pruning to regular files with valid timestamps (scripts/aihost-backup:18–30,59–63). Directory sync failure at publication now preserves all eight prior archives and the new link. tests/test_ops_dr.py:190–222 reproduced missing sync before the fix. The four retention cases passed at 0c56fd75. Installed `~/.local/bin/aihost-backup` matched local SHA-256 `c270cf9a02506ebd1fb5b48955edaa1eb9a5ddacd8e747ef0527873e5ee8a881` and passed those four cases on 17 Dec 2026. The installed `aihost-backup.service` also ran successfully on 17 Dec 2026, producing a decryptable archive with 51 members. Implementation `a07afe2`. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D284 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_ambiguous_health_never_invokes_init` confirms missing, non-boolean and absent health responses leave the CLI untouched (vault-init-handoff.py:143–151). Implementation `5ed07ca`. Disposable local Vault initialization/post-init drill passed 17 Dec 2026. |
| D285 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_blank_recovery_values_are_never_published` rejects blank shares and tokens before writing any file (vault-init-handoff.py:73–84). Implementation `5ed07ca`. Disposable local Vault initialization/post-init drill passed 17 Dec 2026. |
| D286 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_preflight_collision_preserves_other_writers_file` and `test_failed_publication_sync_preserves_reused_temporary_name` verify cleanup ownership. `test_recovery_publication_syncs_directory_after_each_rename` checks three ordered file and directory sync pairs. `test_resume_retries_failed_final_directory_sync` initially missed the second error. The retry now fails until sync succeeds and preserves all three inodes (vault-init-handoff.py:21–46,85–91). Concurrent publication and preflight capability checks are covered at tests/test_vault_post_init.py:460,526. Implementation `5ed07ca`. At `3915c32f`, `test_resume_rejects_foreign_handoff_before_publication` and `test_resume_record_validates_before_read_and_completes_once` cover interrupted recovery. Installed-script fsync/resume replay passed 17 Dec 2026 (no production Vault process involved); D397 live timer lock-skip contention passed separately. |
| D287 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_existing_records_need_no_bootstrap_files` makes no writes with an empty seed directory. `test_missing_seed_required_for_absent_record` fails before writing (vault-post-init.py:253–268 and playbooks/vault-post-init.yml:34–62). Implementation `5ed07ca`. At `ef5be68e`, `test_converge_unseals_realistic_http_503_then_continues` restores one absent record from its sole seed. Disposable local Vault initialization/post-init drill passed 17 Dec 2026. |
| D288 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_converge_unseals_realistic_http_503_then_continues` reports unseal as the only change and then reports no changes on repeat (vault-post-init.py:337–340,388–389). Implementation `5ed07ca`. At `ef5be68e`, the same test removes staged sources before unseal and the key before unchanged replay. Disposable local Vault initialization/post-init drill passed 17 Dec 2026. |
| D289 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_production_worker_roster` exposed duplicate worker2 when retired llama.cpp inventory remained. roles/vault_platform_credentials/templates/platform-credentials.json.j2:16–22 now filters stopped workers of both engines, retaining llama.cpp on 8002 and Strata on 8001. Implementation `6b2a724`. |
| D290 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_migration_rechecks_promoted_files_after_healthy_restart` verifies rollback on byte, mode or link drift. `test_rollback_uses_original_owner_and_mode` checks the original UID and GID requested on rollback, restored mode and prior bytes (156–157,182–191). Four simulated restart drift cases initially reported false recovery. After adding post-restart file checks at aihost-vault-apply-credentials.py:143–154, all 26 tests in tests/test_vault_platform_credentials.py passed. Implementation `6b2a724`. Mixed migration follow-up `886b2d8` adds `test_mixed_migration_detects_unchanged_credential_drift`. Installed replay 17 Dec 2026; see D274 and D290 installed verification replay. |
| D291 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_migration_cleanup_preserves_reused_stage_names` and `test_migration_interruption_removes_unpublished_stage` cover name reuse and interrupted sync. `test_rollback_replace_failure_cleans_private_stage` checks cleanup after failed rollback publication. `test_metadata_failure_closes_private_file_descriptors` exposed an open descriptor on ownership failure. Both paths now share staging and close the descriptor (96–100,124–140,187–191). Implementation `6b2a724`. |
| D292 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_rotation_cannot_acknowledge_unverified_clients` covers partial selections across current and legacy receipts including interrupted marker updates. `test_rotation_interleaving_and_replay` checks lock contention, stale completion and retry of the newer pending reload. See playbooks/files/rotate_clients.py:120–164 and playbooks/rotate_tokens.yml:103–111. `test_rotation_completion_rechecks_partial_successor` checks interrupted staging and `test_rotation_reserves_scope_before_first_token` checks partial selection after interruption. `test_rotation_retries_registry_sync_before_reload_completion` verifies retry after a failed sync. Implementation `a07afe2`, `380df07`, `78a4c9d`. Live vmalert rotation, gateway reload and Grafana delivery passed 17 Dec 2026. |
| D293 | [B04](2026-12-15-b04-vault.md) | Green locally. `test_rotation_interleaving_and_replay` rejects A after B both before and after completion, preserving token bytes (playbooks/files/rotate_clients.py:101–110). Implementation `a07afe2`. Live vmalert rotation, gateway reload and Grafana delivery passed 17 Dec 2026. |
| D294 | [B04](2026-12-15-b04-vault.md) | Local pass. `test_post_init_retries_backup_install_without_reissuing_credentials` checks unconditional handoff after workload delivery and the change-based export condition (playbooks/vault-post-init.yml:120–135 and roles/vault_snapshot_backup/tasks/main.yml:44–65,118–155). tests/test_ops_dr.py test_post_init_workload_interruption_replays_backup_role reproduced the skipped backup on 6133646 and verified the corrected retry with unchanged handoff and one simulated export. Local Ansible replay in test_backup_approle_partial_install_resumes_locally installed RoleID alone, then SecretID on retry. Both mode 0400 files matched their sources and the unchanged pass skipped the export condition. The B04 installed check verified export and file ownership with existing credentials. Implementation `a07afe2` removed the issuance condition. `ac5f19f` isolated the verification result on retry. Test snapshot through 98639b5f `39cab3f`. |
| D096 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_extra_unit_uses_fleet_snapshot_and_host_specific_fence` verifies the secondary journal directory in roles/reconcile_controller/templates/aihost-reconcile.service.j2:14. The three-run check exercised both gates. Implementation `004a137`. |
| D097 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_failed_snapshot_never_publishes_and_retry_rebuilds` preserves a legacy checkout and then a previous release on bootstrap and build failure. Helper lines 27–42 and 59–75 publish only after validation. Implementation `004a137`. Current test file snapshot `f2dee8d`. |
| D098 | [B05](2026-12-15-b05-controller.md) | Green locally. A replaced launcher now forces a fresh build before execution. The bootstrap variant of `test_failed_snapshot_never_publishes_and_retry_rebuilds` leaves an executable before failing. Retry rebuilds the same commit and subsequent deployment is unchanged. Implementation `004a137`. Current test file snapshot `f2dee8d`. |
| D099 | [B05](2026-12-15-b05-controller.md) | Local pass. `test_controller_target_validation_and_lock_order` verifies identical target loops and directory creation before timer activation in roles/reconcile_controller/tasks/main.yml:49–55,126–139. In tests/test_reconcile_reload_gates.py, test_secondary_timer_lock_ready_at_activation reproduced exit 255 on 6133646 and passed two local Ansible runs with the rendered lock preflight replacing systemd activation. Implementation `004a137`. |
| D100 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_successful_recap_for_another_host_is_incomplete` and `test_skipped_target_cannot_inherit_other_host_work` exercise the positive target count requirement (500–501). `test_no_hosts_log_cannot_fall_back_to_structured_success` exposed a false success now rejected at 241–242. Implementation `7857cc0`. |
| D101 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_execution_metadata_must_prove_success` rejects omitted, boolean, fractional, string and negative exit codes (482–486). `test_logged_integers_do_not_mask_invalid_structured_counters` checks that rejecting a boolean counter preserves the logged integer recap at 410–414. Implementation `7857cc0`. |
| D102 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_interrupted_initial_execution_cannot_reuse_structured_success` rejects a replacement log with execution markers but no host counters. `test_refinalization_uses_current_log` replaces successful counters with failed ones with and without supplied metadata. `test_empty_followup_recap_cannot_reuse_previous_success` rejects an empty subsequent recap (239–244,381–410). An interrupted follow-up originally passed finalization. tests/test_finalize_evidence.py:929 onward now checks play, task and handler interruptions plus completed aggregation. Implementation `7857cc0`. Earlier installed manifests matched their logs. Interrupted loop item coverage in `test_failed_loop_item_requires_subsequent_recap` at `29b46ef` awaits rollout. See `test_null_runner_recap_requires_current_log` in `510eb3e`. |
| D103 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_execution_metadata_must_prove_success` rejects absent and unrelated limits while preserving checksums (476–479). Implementation `7857cc0`. |
| D397 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_failed_snapshot_never_publishes_and_retry_rebuilds` confirms a prior physical checkout remains readable after publication. roles/reconcile_controller/tasks/main.yml:73–78 pins service templates to the prepared path. Installed controller snapshot replay passed 17 Dec 2026; timer-fired T5820 receipt passed 17 Dec 2026 with lock acquired; live timer lock-skip contention passed at 15:01 UTC 17 Dec 2026. Implementation `004a137`. Current test file snapshot `f2dee8d`. |
| D398 | [B05](2026-12-15-b05-controller.md) | Duplicate of D098. The same failed bootstrap fixture creates an executable at the requested revision and verifies bootstrap runs again on retry. Shared coverage in `tests/test_reconcile_reload_gates.py::test_failed_snapshot_never_publishes_and_retry_rebuilds`. Implementation `004a137`. Current test file snapshot `f2dee8d`. |
| D399 | [B05](2026-12-15-b05-controller.md) | Green locally. Same-version binary drift invalidates the build receipt before execution. The build variant of `test_failed_snapshot_never_publishes_and_retry_rebuilds` writes a matching version before failure. Retry succeeds on two different commits sharing version 1.2.3. Helper lines 59–74 require a successful locked build. Implementation `004a137`. Current test file snapshot `f2dee8d`. |
| D400 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_runner_rejects_clean_wrong_commit_before_playbook` returns 65 before Ansible when HEAD differs from the service pin (scripts/run-ansible-snapshot:402–406). The primary service also checks HEAD before candidate recovery. The template at roles/reconcile_controller/templates/aihost-reconcile.service.j2:19 rejects drift before recovery. See `test_primary_rejects_wrong_head_before_candidate_recovery`. Implementation `004a137`. |
| D401 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_controller_target_validation_and_lock_order` evaluates the uniqueness assertion against duplicate peer names before lock creation (roles/reconcile_controller/tasks/main.yml:40–49). Implementation `004a137`. |
| D402 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_maximum_lease_survives_backward_clock` and `test_live_clock_uses_elapsed_time` exercise wall and boot clocks. `test_renewal_preserves_remaining_legacy_lease_on_boot_clock` exposed premature expiry during conversion and now verifies the precise deadline (83–95,117–125). Implementation `036f8e3`. |
| D403 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_interrupted_promotion_recovers_after_runtime_loss`, `test_final_promotion_sync_failure_preserves_retry` and `test_legacy_promotion_journal_still_recovers` cover durable recovery. `test_promotion_failure_preserves_retry` injects errors and interruptions at both unlink operations, checks restoration and retries promotion (64–82,154–165). Implementation `036f8e3`. |
| D404 | [B05](2026-12-15-b05-controller.md) | Green locally. `test_failed_preflight_releases_only_current_reservation` verifies cancellation, renewal rollback and rescue ordering. `test_preflight_cancellation_cannot_release_staged_candidate` keeps staged pins protected (132–142 and roles/reconcile_controller/files/deployment_fence.py:126–139). Two cancelled renewals previously erased a staged lease. test_overlapping_preflight_cancellations_restore_staged_owner now confirms exact owner and deadline restoration, pin continuity and scheduled exclusion. Implementation `036f8e3`. Legacy renewal conversion at `63a62a4` covers `test_cancelled_legacy_renewal_preserves_original_boot_deadline`. Nested renewal handling at `614a3c4` covers `test_nested_legacy_renewal_restores_staged_deadline` and `test_nested_expired_legacy_owner_is_not_revived`. Installed controller snapshot replay passed 17 Dec 2026; fresh tests/test_reliability_fence.py 49 passed; installed snapshot matched; physical reboot belongs to D403, not D404 lease cleanup. |
| D514 | [B06](2026-12-15-b06-activation.md) | Local pass at lines 330–343, 364–368, test_first_install_waits_for_observed_stop and test_first_install_stop_timeout_retains_journal Implementation `e196fbe`. Fresh helper replay and installed digest verification in `27e432b`. Interruption simulated. Installed T5820 activation-helper temporary-unit check passed 17 Dec 2026 (first-install stop timeout preserved pending journal and files after 30s). |
| D515 | [B06](2026-12-15-b06-activation.md) | Local pass at lines 228–239, 381–393, test_restore_rechecks_after_health, test_async_same_release_restart_requires_replacement_even_after_timeout Implementation `e196fbe`. Fresh helper replay and installed digest verification in `27e432b`. Interruption simulated. Installed T5820 activation-helper temporary-unit check passed 17 Dec 2026 (rollback replaced invocation and restored baseline). |
| D516 | [B06](2026-12-15-b06-activation.md) | Local pass at lines 196–227, 241–245, test_target_rechecks_after_health, test_delayed_restore_rechecks_baseline Implementation `e196fbe`. Fresh helper replay and installed digest verification in `27e432b`. Interruption simulated. Installed T5820 activation-helper temporary-unit check passed 17 Dec 2026 (restored bytes/modes verified; tampered baseline rejected manual_attention). |
| D517 | [B06](2026-12-15-b06-activation.md) | Local pass at lines 271–286, test_malformed_history_does_not_block_valid_pending_recovery, test_partial_receipt_cannot_discard_matching_pending_activation and test_nonfinite_receipt_cannot_discard_pending_activation Five impossible phase and receipt combinations discarded the pending baseline before the fix. All 33 activation journal tests passed after phase checks, including interrupted cleanup of both accepted and restored transactions. Implementation `e196fbe`. Fresh helper replay and installed digest verification in `27e432b`. Interruption simulated. Installed T5820 activation-helper temporary-unit check passed 17 Dec 2026 (malformed last.json recovered to restored). |
| D248 | [B07](2026-12-15-b07-state.md) | Local pass responses.py:292–298 test_locked_history_still_delivers_completion Implementation `345bf96`. Regression file `a7c1fd6`. Test snapshot through 98639b5f `9d63eea`. |
| D249 | [B07](2026-12-15-b07-state.md) | Local pass responses.py:114–127 test_chained_instructions_do_not_split_call_and_output Implementation `345bf96`. Regression file `a7c1fd6`. |
| D250 | [B07](2026-12-15-b07-state.md) | Local pass responses.py:373–386 test_compaction_requires_older_turn_and_matching_result and test_compact_retains_tool_turn Implementation `345bf96`. Regression file `a7c1fd6`. |
| D251 | [B07](2026-12-15-b07-state.md) | Local pass responses.py:367–370 test_single_turn_cannot_be_summarized_away and test_compaction_requires_older_turn_and_matching_result Implementation `345bf96`. Regression file `a7c1fd6`. |
| D252 | [B07](2026-12-15-b07-state.md) | Local pass runtime.py:1453–1454 test_explicit_session_tiers_across_gateways and test_auto_repairs_invalid_session_tier Implementation `345bf96`. Regression file `478f228`. Current test file snapshot `3429271`. |
| D253 | [B07](2026-12-15-b07-state.md) | Local pass runtime.py:1848–1849 test_auto_unavailable_tier_storage, test_explicit_session_tiers_across_gateways and test_auto_repairs_invalid_session_tier Implementation `345bf96`. Regression file `478f228`. Current test file snapshot `3429271`. |
| D254 | [B07](2026-12-15-b07-state.md) | Local pass session_affinity.py:44–48 test_auto_explicit_session_is_client_scoped and test_explicit_session_tiers_across_gateways Implementation `345bf96`. Regression file `478f228`. Current test file snapshot `3429271`. |
| D298 | [B07](2026-12-15-b07-state.md) | Local pass runtime.py:708–718 test_overlapping_drain_saves and test_two_concurrent_worker_drains_survive_restart Implementation `345bf96`. Regression file `dccd70b`. |
| D299 | [B07](2026-12-15-b07-state.md) | Local pass runtime.py:2819–2885 test_shadow_granted_worker_accounting and test_shadow_replan_dispatch_boundary Implementation `345bf96`. Regression file `dccd70b`. |
| D300 | [B07](2026-12-15-b07-state.md) | Local pass runtime.py:95–107, 2880–2885 test_repeated_shadow_timeouts_cannot_restore_capacity and test_malformed_shadow_fails_before_release Implementation `345bf96`. Regression file `dccd70b`. |
| D316 | [B07](2026-12-15-b07-state.md) | Local pass state.py:54–69 test_locked_history_still_delivers_completion Implementation `345bf96`. Regression file `a7c1fd6`. Test snapshot through 98639b5f `9d63eea`. |
| D317 | [B07](2026-12-15-b07-state.md) | Local pass responses.py:292–298 test_history_io_off_event_loop_and_save_error and test_locked_history_still_delivers_completion Implementation `345bf96`. Regression file `a7c1fd6`. Test snapshot through 98639b5f `9d63eea`. |
| D318 | [B07](2026-12-15-b07-state.md) | Local pass state.py:63–73 test_tier_activity_removes_expired_history_under_other_namespace Implementation `345bf96`. Regression file `a7c1fd6`. |
| D369 | [B07](2026-12-15-b07-state.md) | Local pass runtime.py:1453–1454 test_explicit_session_tiers_across_gateways and test_auto_repairs_invalid_session_tier Implementation `345bf96`. Regression file `478f228`. Current test file snapshot `3429271`. |
| D370 | [B07](2026-12-15-b07-state.md) | Local pass runtime.py:1848–1849 test_auto_unavailable_tier_storage, test_explicit_session_tiers_across_gateways and test_auto_repairs_invalid_session_tier Implementation `345bf96`. Regression file `478f228`. Current test file snapshot `3429271`. |
| D371 | [B07](2026-12-15-b07-state.md) | Local pass asgi.py:370,520,670 test_history_io_off_event_loop_and_save_error Implementation `345bf96`. Regression file `a7c1fd6`. |
| D019 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:1449,1817–1821 test_alias_and_pool_charge_once and test_same_pool_retry_consumes_one_admission Implementation `345bf96`. Regression file `cc8348a`. |
| D020 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:2577 test_alias_and_pool_charge_once with global_limit=None Implementation `345bf96`. Regression file `cc8348a`. |
| D021 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:62–65,326–389 test_tier_refill_and_restore and test_full_minute_after_fractional_refills Implementation `345bf96`. Regression file `cc8348a`. |
| D022 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:455–492 test_save_retries_after_failure Implementation `345bf96`. Regression file `cc8348a`. |
| D260 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:1449,1820,2092–2095 test_pool_admission_consumes_one_global_request Implementation `345bf96`. Regression file `ec64e42`. |
| D261 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:2577 test_alias_budget_survives_restart (17 tokens, zero additional dispatches) Implementation `345bf96`. Regression file `ec64e42`. Updated test snapshot `47e6a8f2`. |
| D262 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:62–65,359,377 test_full_minute_refills_through_dispatch (model and pool) Implementation `345bf96`. Regression file `ec64e42`. Updated test snapshot `47e6a8f2`. |
| D263 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:455–492 test_ordinary_quota_save_recovers_failed_replace (17 tokens) Implementation `345bf96`. Regression file `ec64e42`. |
| D341 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:1449,1817–1821 test_alias_and_pool_charge_once and test_same_pool_retry_consumes_one_admission Implementation `345bf96`. Regression file `cc8348a`. |
| D342 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:2577 test_alias_and_pool_charge_once with global_limit=None Implementation `345bf96`. Regression file `cc8348a`. |
| D343 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:62–65,326–389 test_tier_refill_and_restore and test_full_minute_after_fractional_refills Implementation `345bf96`. Regression file `cc8348a`. |
| D344 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:351–383,438–454 test_tier_refill_and_restore with restore=True Implementation `345bf96`. Regression file `cc8348a`. |
| D345 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:455–492 test_save_retries_after_failure Implementation `345bf96`. Regression file `cc8348a`. |
| D346 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:181–225 test_bad_client_record_preserves_live_configuration and test_reload_requires_explicit_client_list Implementation `345bf96`. Regression file `d40f0fe`. |
| D347 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:427–437 test_admin_reload_retains_usage_and_updates_handler_registry Implementation `345bf96`. Regression file `d40f0fe`. |
| D348 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:720–728 test_admin_reload_preserves_route_measurements and test_reload_explicit_quality_change_keeps_history Implementation `345bf96`. Regression file `d40f0fe`. |
| D349 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:739–755 test_invalid_registry_keeps_routes_and_cache Implementation `345bf96`. Regression file `d40f0fe`. |
| D350 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:753–771 test_in_place_reload_changes_cached_answer and test_inflight_answer_cannot_repopulate_reloaded_route_cache Implementation `345bf96`. Regression file `d40f0fe`. Regression added in `96cfa25`. |
| D441 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:1449,1817–1821 test_alias_and_pool_charge_once and test_same_pool_retry_consumes_one_admission Implementation `345bf96`. Regression file `cc8348a`. |
| D442 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:2577 test_alias_and_pool_charge_once with global_limit=None Implementation `345bf96`. Regression file `cc8348a`. |
| D443 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:62–65,326–389 test_tier_refill_and_restore and test_full_minute_after_fractional_refills Implementation `345bf96`. Regression file `cc8348a`. |
| D444 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:351–383,438–454 test_tier_refill_and_restore with restore=True Implementation `345bf96`. Regression file `cc8348a`. |
| D445 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:317–325,391–405 test_completion_utc_rollover Implementation `345bf96`. Regression file `cc8348a`. |
| D446 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:455–492 test_save_retries_after_failure Implementation `345bf96`. Regression file `cc8348a`. |
| D500 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:1449,1817–1821 test_alias_and_pool_charge_once and test_same_pool_retry_consumes_one_admission Implementation `345bf96`. Regression file `cc8348a`. |
| D501 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:62–65,326–389 test_tier_refill_and_restore and test_full_minute_after_fractional_refills Implementation `345bf96`. Regression file `cc8348a`. |
| D502 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:455–492 test_quota_saves_publish_coherent_totals Implementation `345bf96`. Regression file `cc8348a`. |
| D503 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:455–492 test_save_retries_after_failure Implementation `345bf96`. Regression file `cc8348a`. |
| D504 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:317–325,391–405 test_completion_utc_rollover Implementation `345bf96`. Regression file `cc8348a`. |
| D505 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:427–437,455–492 test_admin_reload_pending_balance and test_sighup_during_provider_call Implementation `345bf96`. Regression file `e953e11`. |
| D506 | [B08](2026-12-15-b08-quota.md) | Local pass clients.py:317–325,391–405 test_admin_reload_during_provider_call and test_sighup_during_provider_call Implementation `345bf96`. Regression file `e953e11`. |
| D507 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:739–755 test_admin_reload_invalid_file (malformed JSON) Implementation `345bf96`. Regression file `e953e11`. |
| D508 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:720–728 test_admin_reload_learned_state and test_sighup_during_provider_call Implementation `345bf96`. Regression file `e953e11`. |
| D509 | [B08](2026-12-15-b08-quota.md) | Local pass runtime.py:739–755 test_admin_reload_invalid_file (missing path) Implementation `345bf96`. Regression file `e953e11`. |
| D009 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:908–920,1299–1312 test_duplicate_ids_remain_independently_cancellable (queued and concurrent) Implementation `345bf96`. Regression file `519cd33`. |
| D023 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:819–858 test_failed_drain_publication (both actions and transports, retry and restart) Implementation `345bf96`. Regression file `cc8348a`. |
| D236 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:2184–2200 test_stream_selection_failure_returns_only_slot Implementation `345bf96`. Regression file `45dfcf9`. |
| D237 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:2304–2334,2344–2352 test_stream_start_cancellation_suppresses_first_chunk and test_stream_cancellation_is_terminal_and_attributed Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D238 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:2256–2260 test_unsupported_stream_keeps_capacity Implementation `345bf96`. Regression file `45dfcf9`. |
| D239 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:2103–2138,2369–2377 test_stream_cancellation_is_terminal_and_attributed (worker, model, stream and timing) Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D264 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:819–858 test_failed_drain_publication (both actions and transports, retry and restart) Implementation `345bf96`. Regression file `cc8348a`. |
| D265 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:659–699 test_concurrent_drain_writers and test_other_drain_does_not_hide_pending_change Implementation `345bf96`. Regression file `cc8348a`. |
| D266 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:629–657 test_drain_restart_failure_boundaries Implementation `345bf96`. Regression file `dccd70b`. |
| D267 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:1299–1312,1745–1746 test_shutdown_while_counting_prompt and test_shutdown_during_planning_prevents_dispatch_without_forced_cancel Implementation `345bf96`. Regression file `dccd70b`. |
| D295 | [B09](2026-12-15-b09-admission.md) | Local pass watchdog.py:146–164,185–211 test_watchdog_defers_busy_drain_until_idle and test_invalid_drain_receipt_cannot_claim_ownership Implementation `07d33ae`. See B23 evidence `29dbf28` and `test_stale_readmission_survives_until_fresh_tick`. Real isolated restart, synthetic gateway. Updated test snapshot `9c768d0c`. |
| D296 | [B09](2026-12-15-b09-admission.md) | Local pass watchdog.py:90–96,213–223 test_readmit_rejects_unproven_freshness and test_readmit_requires_integer_idle_count Implementation `07d33ae`. |
| D297 | [B09](2026-12-15-b09-admission.md) | Local pass watchdog.py:144–170 test_missing_observation_preserves_recovery and test_incomplete_drain_proof_preserves_waiter Implementation `07d33ae`. Updated test snapshot `9c768d0c`. |
| D301 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:2184–2200,2338–2343 test_selection_evidence_failure_releases_capacity Implementation `345bf96`. Regression file `519cd33`. Current test file snapshot `7b9a167`. Updated test snapshot `2e84eca0`. |
| D302 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:1299–1312,2338–2343 test_shutdown_during_planning_prevents_dispatch and test_shutdown_after_selection_does_not_count_dispatch Implementation `345bf96`. Regression file `519cd33`. Updated test snapshot `2e84eca0`. |
| D303 | [B09](2026-12-15-b09-admission.md) | Local pass stream_adapter.py:137–180 test_provider_rechecks_budget_after_connection_setup and test_provider_send_enforces_budget (pre-cancelled) and test_provider_close_error_preserves_terminal_outcome (cancel) Implementation `345bf96`. Regression file `dccd70b`. Regression added in `78aac1c`. |
| D304 | [B09](2026-12-15-b09-admission.md) | Local pass stream_adapter.py:137–180 test_provider_rechecks_budget_after_connection_setup and test_provider_send_enforces_budget (60 ms against 20 ms) and test_provider_close_error_preserves_terminal_outcome (deadline) Implementation `345bf96`. Regression file `dccd70b`. Regression added in `78aac1c`. |
| D336 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:2184–2200,2338–2343 test_selection_evidence_failure_releases_capacity Implementation `345bf96`. Regression file `519cd33`. Current test file snapshot `7b9a167`. Updated test snapshot `2e84eca0`. |
| D337 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:1750–1756 test_waiting_request_rechecks_health and runtime.py:1808–1812 test_primary_replan_rechecks_drain Implementation `345bf96`. Regression file `519cd33`, `dccd70b`. Current test file snapshot `4606258`, `7b9a167`. |
| D338 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:908–920,1299–1312 test_duplicate_ids_remain_independently_cancellable (queued and concurrent) Implementation `345bf96`. Regression file `519cd33`. |
| D339 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:2369–2377 test_stream_cancellation_is_terminal_and_attributed (six modes repeated to adaptive threshold) Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D340 | [B09](2026-12-15-b09-admission.md) | Local pass admission.py:181–204 test_disjoint_waiter_can_use_idle_worker and test_priority_then_fair_share_then_arrival_order Implementation `345bf96`. Regression file `dccd70b`. Updated test snapshot `b83f1c46`. |
| D421 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:819–858 test_failed_drain_publication (both actions and transports, retry and restart) Implementation `345bf96`. Regression file `cc8348a`. |
| D422 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:629–657 test_invalid_drain_state_stops_startup and test_invalid_state_during_drain Implementation `345bf96`. Regression file `cc8348a`. Updated test snapshot `42f676a2`. |
| D423 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:819–856 test_fast_drain_and_undrain_are_serialized (fresh runtime and original both active) Implementation `345bf96`. Regression file `b76e390`. Current test file snapshot `88d266b`. |
| D424 | [B09](2026-12-15-b09-admission.md) | Local pass admission.py:145–155,171–230 test_fast_idle_worker_bypasses_unrelated_queue and test_full_queue_reserves_capacity_only_for_live_waiters Implementation `345bf96`. Regression file `b76e390`. Current test file snapshot `88d266b`. |
| D425 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:2184–2200,2338–2343 test_selection_evidence_failure_releases_capacity Implementation `345bf96`. Regression file `519cd33`. Current test file snapshot `7b9a167`. Updated test snapshot `2e84eca0`. |
| D426 | [B09](2026-12-15-b09-admission.md) | Local pass runtime.py:908–920,1299–1312 test_duplicate_ids_remain_independently_cancellable (queued and concurrent) Implementation `345bf96`. Regression file `519cd33`. |
| D427 | [B09](2026-12-15-b09-admission.md) | At 6133646 all seven cases failed with `python -m pytest tests/test_gateway_failover.py -q --tb=short -W error -k capacity_recovery`. Six unsuccessful outcomes raised the limit from one to two. After four successes a cancellation alone raised it from two to three. In tests/test_gateway_failover.py:164–227 test_no_capacity_recovery_without_success checks each step and test_cancellation_preserves_partial_capacity_recovery requires the fifth success before increasing capacity. Cancellation releases the slot neutrally (orchestrator_runtime/runtime.py:2369–2370, orchestrator_runtime/admission.py:249–256). Eight runtime modules matched both B09 platform snapshots byte for byte. With checkout fixtures and simulated workers, `python -m pytest tests/test_gateway_failover.py -q --tb=short -W error` passed all 32 cases per isolated copy. Recorded-scope acceptance rests on the capacity-recovery tests and matched installed modules; independent review completed 17 Dec 2026 and the separate live gateway stop/start check reached strict ready with 3 workers. Implementation `345bf96`. Regression file `3a816b6`. Regression added in `b6f296a`. |
| D244 | [B10](2026-12-15-b10-lifecycle.md) | Local pass in tests/test_responses_endpoint.py. `test_partial_generation_failure[shutdown]` received zero terminal failures after a reasoning delta on 6133646. Now exactly one gateway_restarting failure ends the connected stream (orchestrator_gateway/asgi.py:550–564). Implementation `345bf96`. Regression file `a7c1fd6`. |
| D245 | [B10](2026-12-15-b10-lifecycle.md) | Local pass in tests/test_responses_endpoint.py. `test_compaction_rejects_unusable_summary[content_filter-]` received HTTP 200 on 6133646. All eight variants now return 502 without replay output (orchestrator_gateway/responses.py:376–389 and asgi.py:687). Implementation `345bf96`. Regression file `a7c1fd6`. |
| D246 | [B10](2026-12-15-b10-lifecycle.md) | Local pass in tests/test_responses_endpoint.py. `test_partial_generation_failure[reasoning]` reported dispatch_unknown on 6133646. Reasoning alone now produces generation_started (orchestrator_gateway/asgi.py:557–561). Implementation `345bf96`. Regression file `a7c1fd6`. |
| D247 | [B10](2026-12-15-b10-lifecycle.md) | Local pass in tests/test_responses_endpoint.py. `test_partial_generation_failure[mixed]` left output in_progress on 6133646. All three partial items now end incomplete (orchestrator_gateway/responses.py:347–352). Implementation `345bf96`. Regression file `a7c1fd6`. |
| D351 | [B10](2026-12-15-b10-lifecycle.md) | Local pass __main__.py:351–358 cleans up once and exits 1. Baseline 6133646 exited 0 after cleanup. See tests/test_gateway_platform.py `test_unexpected_listener_exit_runs_cleanup_and_fails`. Implementation `345bf96`. Regression file `dccd70b`. Current test file snapshot `4606258`. |
| D352 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:1745,2338 prevents dispatch after shutdown during planning. Baseline 6133646 dispatched to the worker after shutdown began. See tests/test_gateway_platform.py `test_shutdown_during_planning_prevents_dispatch_without_forced_cancel`. Implementation `345bf96`. Regression file `dccd70b`. |
| D353 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:1299–1312 tracks validation and charging through return. Baseline 6133646 reported zero inflight during both validation and charging. See tests/test_gateway_platform.py `test_shutdown_tracks_validation_and_charging`. Implementation `345bf96`. Regression file `dccd70b`. |
| D354 | [B10](2026-12-15-b10-lifecycle.md) | Local pass __main__.py:263–269 passes 2500000 bytes to both sync listeners. Baseline 6133646 omitted the remote body limit. See tests/test_gateway_platform.py `test_sync_listener_limits_match`. Implementation `345bf96`. Regression file `dccd70b`. |
| D355 | [B10](2026-12-15-b10-lifecycle.md) | Local pass stream_adapter.py:289–299,429–449. Baseline exceeded 36 reads. Queue now holds 16 events and releases the reader on callback failure, cancellation or deadline expiry. All 64 ordered chunks survive. See tests/test_streaming_backpressure.py `test_full_queue_releases_reader_on_callback_failure` and `test_bounded_reader_preserves_order_across_queue_limit`. Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D356 | [B10](2026-12-15-b10-lifecycle.md) | Local pass stream_adapter.py:354–357. Baseline accepted DONE at 10 and 48 ms. Polling now respects the 10 ms budget and checks expiry after dequeue. See tests/test_streaming_backpressure.py `test_expiry_during_queue_read`. Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D357 | [B10](2026-12-15-b10-lifecycle.md) | Local pass stream_adapter.py:223,305–306. Baseline sent one POST. Pre-cancellation now prevents dispatch. See tests/test_streaming_backpressure.py `test_cancelled_stream_never_sends`. Implementation `345bf96`. Regression file `45dfcf9`. |
| D377 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:2913–2932. Rejected submission raised RuntimeError on baseline. Primary now succeeds and both executor slots are available. See tests/test_gateway_platform.py `test_shadow_shutdown_race_preserves_primary`. Implementation `345bf96`. Regression file `dccd70b`. |
| D378 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:2828–2829. Baseline sent no replay. Candidate now receives one nonstreaming request without stream options. See tests/test_gateway_platform.py `test_shadow_stream_replays_without_callbacks`. Implementation `345bf96`. Regression file `dccd70b`. |
| D379 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:2893–2905. Baseline marked changed arguments and finish reasons identical. Both variants now differ. See tests/test_gateway_platform.py `test_shadow_comparison_identity`. Implementation `345bf96`. Regression file `dccd70b`. |
| D380 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:2901–2910. Equivalent outputs had unequal hashes on baseline. Hashes now match and evidence includes both finish reasons. See tests/test_gateway_platform.py `test_shadow_comparison_identity`. Implementation `345bf96`. Regression file `dccd70b`. |
| D381 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:95,2871–2882. Repeated timeouts raised the baseline limit to three. It now falls to one. Five invalid outputs also reduce capacity. See tests/test_gateway_platform.py `test_repeated_shadow_timeouts_cannot_restore_capacity` and `test_malformed_shadow_fails_before_release`. Implementation `345bf96`. Regression file `dccd70b`. |
| D382 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:2837,2904–2906. Baseline waited on admission and submitted a third job. Neither occurs locally. See tests/test_gateway_platform.py `test_shadow_busy_worker_never_queues` and `test_shadow_executor_saturation_and_shutdown`. Implementation `345bf96`. Regression file `dccd70b`. |
| D428 | [B10](2026-12-15-b10-lifecycle.md) | Local runtime pass stream_adapter.py:160–180. Baseline accepted HTTP 200 during the final poll. A 40 ms read against 15 ms now raises TimeoutError and cancellation with time remaining raises RequestCancelled. See tests/test_orchestrator_runtime.py `test_nonstream_worker_finishes_during_poll` and `test_provider_completion_budget`. Implementation `345bf96`. Regression file `478f228`. Current test file snapshot `3429271`. Updated test snapshot `2021db5b`. |
| D429 | [B10](2026-12-15-b10-lifecycle.md) | Local runtime pass stream_adapter.py:160–180. Baseline accepted HTTP 200 during the final poll. A 40 ms read against 15 ms now raises TimeoutError and cancellation with time remaining raises RequestCancelled. See tests/test_orchestrator_runtime.py `test_nonstream_worker_finishes_during_poll` and `test_provider_completion_budget`. Implementation `345bf96`. Regression file `478f228`. Current test file snapshot `3429271`. Updated test snapshot `2021db5b`. |
| D430 | [B10](2026-12-15-b10-lifecycle.md) | Local pass stream_adapter.py:357,412–415. Baseline forwarded expired content. Deadline and cancellation now prevent delivery even during normalization. See tests/test_streaming_backpressure.py `test_expiry_during_queue_read` and `test_stream_stops_if_budget_ends_during_normalization`. Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D431 | [B10](2026-12-15-b10-lifecycle.md) | Local pass stream_adapter.py:354–365,429–449. Baseline accepted a late DONE. Deadline now wins even on cleanup errors. See tests/test_streaming_backpressure.py `test_expiry_during_queue_read` and `test_stream_close_error_preserves_terminal_outcome`. Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D510 | [B10](2026-12-15-b10-lifecycle.md) | Local pass __main__.py:351–358. Baseline exited zero. Exit one now matches Restart=on-failure in orchestrator-gateway.service.j2:32. Service restart untested. See tests/test_gateway_platform.py `test_unexpected_listener_exit_runs_cleanup_and_fails`. Implementation `345bf96`. Regression file `dccd70b`. Current test file snapshot `4606258`. |
| D511 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:912–925,1299–1312. Both baseline shutdown checks failed. Zero grace now reports busy during planning and idle after completion. See tests/test_gateway_platform.py `test_shutdown_while_counting_prompt` and `test_zero_grace_reports_idle_after_last_completion`. Implementation `345bf96`. Regression file `dccd70b`. |
| D512 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:819–858 test_failed_drain_publication (both actions and transports, retry and restart) Implementation `345bf96`. Regression file `cc8348a`. |
| D513 | [B10](2026-12-15-b10-lifecycle.md) | Local pass runtime.py:659–706 test_overlapping_gateway_generations_preserve_drain_decisions and test_stale_shutdown_after_other_process_drain_cycle Implementation `345bf96`. Regression file `cc8348a`. Regression added in `715fea9`. |
| D001 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/vllm_top_console/tasks/main.yml:75–140 guards cleanup and preserves directories and symlink targets. Baseline 6133646 removed the binary and archived the checkout even when disabled. tests/test_gateway_release_identity.py `test_console_cleanup_respects_enablement` verifies disabled ordinary and tagged runs, enabled tagged cleanup and repeat convergence. Implementation `cacfbb1`. Regression file `345bf96`, `cacfbb1`. Current test file snapshot `e413127`. Updated test snapshot `252b0c65`. |
| D012 | [B11](2026-12-15-b11-managed-services.md) | Local pass playbooks/vllm-top-fleet.yml:31–44. Baseline copy failed on a missing user unit directory. First install creates mode 0700. Repeat preserves mode 0750 and an unrelated unit with zero changes. See tests/test_worker_watchdog.py `test_fleet_publisher_installs_on_fresh_controller`. Implementation `519cd33`. Current test file snapshot `7b9a167`. Updated test snapshot `2e84eca0`. |
| D030 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/hrx_loom/tasks/main.yml:195–204,272–299. Baseline missed the dependency-only restart. A pending marker now survives validation and restart failures until successful handler execution. See tests/test_response_cache.py `test_loom_dependency_restart_notifications`. Implementation `7a63701`. Test snapshot through 98639b5f `3bcc0dd`. Updated test snapshot `678d0829`. Live Loom dependency-marker restart, health and metrics verification passed 17 Dec 2026. |
| D037 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/inference_service/tasks/main.yml:39–103,145–201. Baseline omitted credential-only changes. A pending file now keeps the rotated worker in the restart set across an interruption. Successful starts clear it. See tests/test_single_host_qualification.py `test_worker_rotation_restart_set`. Implementation `34582b1`. Current test file snapshot `8b1c3d4`. |
| D038 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/inference_service/tasks/main.yml:2–24,202–246. Baseline accepted four invalid model responses. Both served-model-name forms now pass role validation. Probes require HTTP 200 and an exact ID. See tests/test_single_host_qualification.py `test_worker_model_arguments_pass_role_validation`, `test_worker_probe_requires_exact_id`, `test_worker_probe_http_status`, `test_worker_probe_respects_wait_opt_out`. Implementation `34582b1`. Regression added in `8b1c3d4`. Updated test snapshot `6777a8bb`. |
| D039 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/inference_service/tasks/main.yml:104–129. Baseline suppressed stop errors. Simulated inspection and stop failures now preserve the temporary unit. Successful retirement removes it. See tests/test_single_host_qualification.py `test_retirement_propagates_stop_failure`, `test_retirement_skips_only_absent_inactive_units`, `test_retirement_failure_keeps_unit_on_disk`. Implementation `34582b1`. |
| D160 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/strata_worker/tasks/main.yml:25–28 excludes disabled, stopped and absent instances. See tests/test_strata_worker_contract.py test_strata_worker_supports_instances_and_keeps_legacy_dispatch. Implementation `d59de5f`. Live T5820 Strata drain, restart, readiness and readmission passed 17 Dec 2026. |
| D161 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/strata_worker/tasks/instance.yml:67–151,175–180,209–214 preserves all originals on failed drain and retries interrupted restarts. See tests/test_strata_worker_contract.py test_strata_artifacts_are_only_previewed_before_drain and test_strata_transition_recovery. Implementation `d59de5f`. Live T5820 Strata drain, restart, readiness and readmission passed 17 Dec 2026. |
| D162 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/strata_worker/tasks/instance.yml:182–215 schedules eight attempts spanning 903 seconds for a 900-second allowance. See tests/test_strata_worker_contract.py test_strata_worker_instance_isolates_unit_paths_ports_and_engine_args, test_strata_readiness_matches_installed_profile and test_strata_route_matches_profile_before_transition. Implementation `d59de5f`. Updated test snapshot `f41dd920`. Live T5820 Strata drain, restart, readiness and readmission passed 17 Dec 2026. |
| D163 | [B11](2026-12-15-b11-managed-services.md) | Local pass start_worker.yml:70 requires drain despite missing token. See tests/test_worker_drain_contract.py test_missing_token_cannot_skip_required_assertion. Implementation `9f59471`. Live missing-token drain assertion aborted before mutation with unchanged GPU0 PID 17 Dec 2026. |
| D164 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/llama_cpp_container/tasks/start_worker.yml:252–278 binds readmission to original drain stamp. See tests/test_worker_drain_contract.py test_conditional_readmission_rechecks_stamp_at_mutation, test_conditional_readmission_checks_shared_drain, test_replacement_drain_survives_stale_gateway. Implementation `9f59471`. Live drained GPU 0 restart with drain stamp ownership and idle checks passed 17 Dec 2026. |
| D165 | [B11](2026-12-15-b11-managed-services.md) | Local pass start_worker.yml:5,177 retries key restart after interruption (main.yml:148). See tests/test_worker_drain_contract.py test_worker_restart_includes_only_its_own_key_and_unit_changes, test_worker_blank_key_is_regenerated, test_key_restart_survives_interruption. Implementation `9f59471`. Composite live notification/worker evidence closed 17 Dec 2026. |
| D166 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/llama_cpp_container/tasks/main.yml:274–296 blocks retirement on stop failure. See tests/test_worker_drain_contract.py test_candidate_retirement_blocks_removal_and_start_on_failure. Implementation `9f59471`. Live stop-failure fixture blocked retired unit removal and was cleaned up 17 Dec 2026. |
| D167 | [B11](2026-12-15-b11-managed-services.md) | Local pass start_worker.yml:138 disables GPU lender. See tests/test_worker_drain_contract.py test_gpu_lender_stays_disabled_until_return. Implementation `9f59471`. Live GPU lender was stopped/disabled for candidate and re-enabled on return 17 Dec 2026. |
| D416 | [B11](2026-12-15-b11-managed-services.md) | Local pass start_worker.yml:70 blocks credential bypass. See tests/test_worker_drain_contract.py test_missing_token_cannot_skip_required_assertion. Implementation `9f59471`. Live missing-token drain assertion aborted before mutation with unchanged GPU0 PID 17 Dec 2026. |
| D417 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/llama_cpp_container/tasks/start_worker.yml:88–117 verifies idle drain before restart. See tests/test_worker_drain_contract.py test_idle_drain_required_before_and_after_restart. Implementation `9f59471`. Live drained GPU 0 restart with drain stamp ownership and idle checks passed 17 Dec 2026. |
| D418 | [B11](2026-12-15-b11-managed-services.md) | Local pass roles/llama_cpp_container/tasks/start_worker.yml:192–221 verifies idle drain after restart. See tests/test_worker_drain_contract.py test_idle_drain_required_before_and_after_restart. Implementation `9f59471`. Live drained GPU 0 restart with drain stamp ownership and idle checks passed 17 Dec 2026. |
| D419 | [B11](2026-12-15-b11-managed-services.md) | Local/recorded-scope pass: roles/llama_cpp_container/tasks/start_worker.yml:241–250 rejects failed saves and orchestrator_gateway/asgi.py:726–737 / orchestrator_runtime/runtime.py:931–960 propagates failure. See tests/test_worker_drain_contract.py test_restore_requires_saved_result_for_same_worker, test_slot_route_propagates_failure. Implementation `9f59471`. Live ASGI slot route returned 422 unsupported, 404 not_found and 200 saved with matching 574488-byte slot file 17 Dec 2026; failed-save 502/503 path is covered by recorded tests, not claimed live-triggered. |
| D420 | [B11](2026-12-15-b11-managed-services.md) | Local pass start_worker.yml:244 preserves existing drains. See tests/test_worker_drain_contract.py test_readmission_requires_ownership_of_current_drain, test_conditional_readmission_rechecks_stamp_at_mutation. Implementation `9f59471`. Live pre-existing drain preservation and owned undrain passed 17 Dec 2026. |
| D043 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass candidate_recovery.py:100–119,250 rejects empty, skipped, incomplete and failed recaps. See tests/test_candidate_recovery_transaction.py test_skipped_only_recap_is_not_execution test_recap_requires_complete_successful_counters test_no_matching_hosts_cannot_verify_restoration. Implementation `c033b9d`. Current test file snapshot `889c2b1`. Updated test snapshot `d794abca`. |
| D044 | [B12](2026-12-15-b12-candidate-transactions.md) | Duplicate of D100. `test_successful_recap_for_another_host_is_incomplete` puts an unrelated host in both the structured recap and the log and verifies incomplete output. Implementation `7857cc0`. |
| D045 | [B12](2026-12-15-b12-candidate-transactions.md) | Duplicate of D102. `test_refinalization_uses_current_log` finalizes successfully, changes only the logged failure count and verifies incomplete output on retry. Implementation `7857cc0`. |
| D046 | [B12](2026-12-15-b12-candidate-transactions.md) | Duplicate of D402. `test_maximum_lease_survives_backward_clock` checks the identical one-second rollback on a 7200-second lease and rejects scheduled execution. Implementation `036f8e3`. |
| D047 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass candidate_recovery.py:75–97,160,266,307 requires production evidence and controller_candidate_transaction.yml:21–23 requires a baseline. See tests/test_candidate_recovery_transaction.py test_direct_runner_requires_production_baseline_before_start test_controller_requires_baseline_for_run test_production_evidence_required_before_swap_and_after_restore. Implementation `c033b9d`. Test snapshot through 98639b5f `09dc078`. Baseline host checks at lines 120, 141 and 320 in `f72df18`. |
| D048 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass candidate_recovery.py:255–258 closes interrupted predeployment without restoring. See tests/test_candidate_recovery_transaction.py test_predeployment_recovery_never_runs_restoration test_rejected_baseline_never_swaps_or_restores_and_survives_snapshot_upgrade. Implementation `c033b9d`. |
| D150 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass verify_production_recovery.py:48–67 rejects release prefix matches and records the observed directory. See tests/test_gateway_breakpoint_observer.py test_production_release_requires_exact_directory. Implementation `f0faec5`. Test snapshot through 98639b5f `79d9345`. |
| D151 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass gateway_sustained_probe.yml:93–101,287–296 and gateway_breakpoint_recovery.yml:150–159 require typed idle evidence. See tests/test_gateway_breakpoint_observer.py test_idle_baseline_requires_integer_counters test_idle_gates_reject_coerced_scheduler_values. Implementation `f0faec5`. |
| D152 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass gateway_breakpoint_observe.py:225–240 rejects late observations and caps sleep. See tests/test_gateway_breakpoint_observer.py test_late_recovery_is_rejected_and_sleep_is_capped and test_last_stable_observation_must_finish_by_deadline. Implementation `f0faec5`. Regression added in `bc99fd3`. |
| D153 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass gateway_breakpoint_observe.py:150–158,202 and gateway_sustained_sample.yml:40 distinguish unavailable journal evidence from zero OOM events. See tests/test_gateway_breakpoint_observer.py test_journal_failure_preserved_in_snapshot test_journal_failure_is_not_zero_oom. Implementation `f0faec5`. Current test file snapshot `bc99fd3`. |
| D192 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass upgrade.yml:169–181 requires a nonempty target matching the selected registry version. See tests/test_lifecycle_workflows.py test_rollback_requires_committed_nonempty_target and test_registry_authorization_rejects_overridden_targets. Implementation `17a1e5f`. Regression added in `0a7d960`. Repository authorization checked in `6f8baf5`, `test_transition_registry_provenance`. Current test file snapshot `1aec362`. |
| D193 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass upgrade.yml:192–212 selects independent validation and gates completion across all four transition tags. See tests/test_lifecycle_workflows.py test_tagged_transition_requires_validation_before_completion test_tagged_completion_evidence. Implementation `17a1e5f`. Stale receipt and explicit retry covered in `1aec362`, `test_tagged_completion_evidence`. Updated test snapshot `3ac68649`. |
| D194 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass transition_pytorch_xpu.yml:3–8 loads the role defaults and promotes a temporary environment with rollback preservation. See tests/test_lifecycle_workflows.py test_lifecycle_tag_promotes_pytorch_with_role_defaults. Implementation `17a1e5f`. Test snapshot through 98639b5f `8e4bc70`. |
| D195 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass transition_vllm.yml:3–8 and roles/vllm_xpu/tasks/transition.yml:5–47 require active deployment settings and notify the corresponding service handler. See tests/test_lifecycle_workflows.py test_component_transition_runs_inside_role test_vllm_transition_dispatch. Implementation `17a1e5f`. Test snapshot through 98639b5f `8e4bc70`. |
| D196 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass upgrade.yml:201,223–235 shares defaults and writes the selected mode in the run directory. See tests/test_lifecycle_workflows.py test_completion_defaults test_tagged_completion_evidence. Implementation `17a1e5f`. Stale receipt and explicit retry covered in `1aec362`, `test_tagged_completion_evidence`. Updated test snapshot `3ac68649`. |
| D405 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass candidate_recovery.py:100–119,250 rejects empty, skipped, incomplete and failed recaps. See tests/test_candidate_recovery_transaction.py test_skipped_only_recap_is_not_execution test_recap_requires_complete_successful_counters test_no_matching_hosts_cannot_verify_restoration. Implementation `c033b9d`. Current test file snapshot `889c2b1`. Updated test snapshot `d794abca`. |
| D406 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass candidate_recovery.py:255–258 closes interrupted predeployment without restoring. See tests/test_candidate_recovery_transaction.py test_predeployment_recovery_never_runs_restoration test_rejected_baseline_never_swaps_or_restores_and_survives_snapshot_upgrade. Implementation `c033b9d`. |
| D407 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass candidate_recovery.py:75–97,160,266,307 requires production evidence and controller_candidate_transaction.yml:21–23 requires a baseline. See tests/test_candidate_recovery_transaction.py test_direct_runner_requires_production_baseline_before_start test_controller_requires_baseline_for_run test_production_evidence_required_before_swap_and_after_restore. Implementation `c033b9d`. Test snapshot through 98639b5f `09dc078`. Baseline host checks at lines 120, 141 and 320 in `f72df18`. |
| D408 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass verify_production_recovery.py:12–17 checks three available workers and the registered subset of five inventory entries separately. See tests/test_candidate_restore_contract.py test_restoration_counts test_production_topology_in_appliance_verifier. Implementation `c76eef7`. Test snapshots `7dff6e9` and `21a5094` (lines 49 and 188 in the latter). |
| D409 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass verify_production_recovery.py:48–67 rejects release prefix matches and records the observed directory. See tests/test_gateway_breakpoint_observer.py test_production_release_requires_exact_directory. Implementation `f0faec5`. Test snapshot through 98639b5f `79d9345`. |
| D410 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass verify_production_gateway.py:11–13,68–80 requires appliance success and one READY choice from the expected model. See tests/test_candidate_restore_contract.py test_wrong_identity_is_rejected test_restoration_gateway test_gateway_requires_appliance_verdict. Implementation `c76eef7`. |
| D411 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass verify_production_gateway.py:47–56 probes the replaced model and both aliases. See tests/test_candidate_restore_contract.py test_replaced_model_is_probed test_restoration_gateway. Implementation `c76eef7`. |
| D412 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass verify_production_gateway.py:33–43 checks worker registration, drain and admission against inventory. See tests/test_candidate_restore_contract.py test_incomplete_drain_is_rejected test_worker_admission_matches_inventory. Implementation `c76eef7`. Current test file snapshot `7dff6e9`. |
| D413 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass candidate.yml:39–65,93–94,146–147 checks the lender and adjusts and restores the production count. See tests/test_candidate_failure_execution.py test_invalid_lender_fails_before_any_role test_gateway_count_during_swap_and_rescue. Implementation `002334a`. Pinned configuration rejection in `24bd0fa`, `test_pinned_production_settings_cannot_split_the_swap`. Updated test snapshot `8fb9d475`. |
| D414 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass inventory/production/host_vars/ai-5820-01.yml:755–962 retains cleanup names and offers five GPU 0 profiles. See tests/test_candidate_failure_execution.py test_production_profiles_and_cleanup. Implementation `002334a`. Current test file snapshot `24bd0fa`. |
| D415 | [B12](2026-12-15-b12-candidate-transactions.md) | Local pass roles/llama_cpp_container/tasks/main.yml:223–276 requires successful stop and explicit inactivity before removal and production startup. See tests/test_candidate_failure_execution.py test_candidate_retirement_requires_inactive_service. Implementation `9f59471`. Regression file `002334a`. |
| D032 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/storage/tasks/lvm.yml:68–77,114–145 checks target identity, filesystem and device before mutation. See tests/test_storage_contract.py test_mount_requires_exact_device_target_and_type test_existing_lv_requires_reliable_filesystem_probe test_storage_preflight_rejects_ambiguous_targets. Implementation `d299acb`. Updated test snapshot `36ff9936`. |
| D033 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/storage/tasks/lvm.yml:7–8,89–103 validates integral binary units and required reserve. See tests/test_storage_contract.py test_lvm_units_and_reserve test_ansible_lvm_report_and_size. Implementation `d299acb`. Updated test snapshot `36ff9936`. |
| D034 | [B13](2026-12-15-b13-host-validation.md) | Local pass playbooks/baseline.yml:47 and roles/storage/tasks/main.yml:18 reach the guard with storage tags. See tests/test_storage_contract.py test_storage_tag_reaches_guard. Implementation `d299acb`. |
| D035 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/networking/tasks/main.yml:117 and roles/networking/handlers/main.yml:2–32 retry application and record success. See tests/test_storage_contract.py test_staged_netplan_applies_once. Implementation `d299acb`. Current test file snapshot `cd16b44`. |
| D077 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/validation/files/aggregate_validation.py:113–118 and 288–322 select ROCm evidence and exclude Intel checks. See tests/test_validation_aggregation.py test_rocm_classifier_to_aggregate and test_rocm_ambiguous_hardware_evidence. Implementation `283de21`. |
| D078 | [B13](2026-12-15-b13-host-validation.md) | Local pass playbooks/validate.yml:27–38 runs the current Intel probe before aggregation. roles/pytorch_xpu/tasks/collect_validation.yml:2–37 requires fresh evidence matching the exit code. See tests/test_validation_aggregation.py test_independent_validation_collects_only_intel_current_runtime. Implementation `283de21`. Both physical XPU ordinals passed on T5820 in `13931d1`. |
| D079 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_validation/files/classify_hardware.py:251–254 requires explicit Boolean provenance. See tests/test_hardware_validation.py test_incomplete_or_conflicting_observations_cannot_commission. Implementation `283de21`. Regression file `5901beb`. Updated test snapshot `e40ed490`. |
| D080 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_validation/files/classify_hardware.py:26–38, 109–113 and 136–139 checks UUID aliases against raw devices by BDF. See tests/test_hardware_validation.py test_incomplete_or_conflicting_observations_cannot_commission. Implementation `283de21`. Regression file `5901beb`. Updated test snapshot `e40ed490`. |
| D081 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_validation/files/classify_hardware.py:140–142 and 166 requires complete consistent ordinals. See tests/test_hardware_validation.py test_incomplete_or_conflicting_observations_cannot_commission. Implementation `283de21`. Regression file `5901beb`. Updated test snapshot `e40ed490`. |
| D082 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_validation/files/classify_hardware.py:188–200 checks firmware source and confidence. See tests/test_hardware_validation.py test_incomplete_or_conflicting_observations_cannot_commission. Implementation `283de21`. Regression file `5901beb`. Updated test snapshot `e40ed490`. |
| D083 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_inventory/files/collect_hardware.py:81–82 evaluates every current BAR size. See tests/test_hardware_validation.py test_rebar_uses_all_current_sizes. Implementation `18c29c7`. Regression file `5901beb`. |
| D084 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_inventory/files/collect_hardware.py:52–70 limits link exemptions to approved integrated devices. See tests/test_hardware_validation.py test_integrated_gpu_link_exemption. Implementation `18c29c7`. Regression file `5901beb`. |
| D085 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_inventory/files/collect_hardware.py:266–270 and 371 requires complete and consistent bound driver observations. See tests/test_hardware_validation.py test_driver_provenance_uses_bound_module. Implementation `18c29c7`. Regression file `5901beb`. |
| D086 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/os_tuning/tasks/emit_checks.yml:48–64 evaluates live sysctl values. See tests/test_tuning_contract.py test_tuning_checks_from_live_values. Implementation `99f9917`. Installed live read-only tuning drift and helper validation passed 17 Dec 2026. |
| D087 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/os_tuning/files/set_cpu_power.py:109 prioritizes governor errors and drift over unsupported EPP. See tests/test_tuning_contract.py test_cpu_power_exit_priority. Implementation `99f9917`. Installed live read-only tuning drift and helper validation passed 17 Dec 2026. |
| D088 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/os_tuning/files/set_cpu_power.py:21–37 and roles/os_tuning/files/collect_telemetry.py:50–63 use online CPUs and reject reversed ranges. See tests/test_tuning_contract.py test_all_online_governors, test_power_helper_uses_kernel_online_set and test_tuning_checks_from_live_values. Implementation `99f9917`. Installed live read-only tuning drift and helper validation passed 17 Dec 2026. |
| D089 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/os_tuning/tasks/main.yml:152 refreshes before reporting. See tests/test_tuning_contract.py test_tuning_order_and_stable_numa. Implementation `99f9917`. Live installed tuning enforcement and refresh passed twice with zero changes 17 Dec 2026. |
| D090 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/os_tuning/tasks/main.yml:193–201 preserves the original NUMA fingerprint. See tests/test_tuning_contract.py test_persistent_numa_drift_never_promotes_itself. Implementation `99f9917`. Live drift scenario passed 17 Dec 2026. |
| D091 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/os_tuning/files/set_cpu_power.py:83–109 retains changes across attributes. See tests/test_tuning_contract.py test_single_power_change_survives_matching_attribute. Implementation `99f9917`. Live single-governor change reported changed=8 and restored/validated performance 17 Dec 2026. |
| D092 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/os_tuning/tasks/safety_gates.yml:8–13 requires sufficient observed memory. roles/os_tuning/files/collect_telemetry.py:204–222 validates MemTotal before conversion without rounding. See tests/test_tuning_contract.py test_hugepage_capacity_requires_observations and test_capacity_uses_exact_kernel_memory. Implementation `99f9917`. Installed live read-only tuning drift and helper validation passed 17 Dec 2026. |
| D093 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/os_tuning/tasks/main.yml:25 checks kernel drift before enforcement. See tests/test_tuning_contract.py test_tuning_order_and_stable_numa. Implementation `99f9917`. Live drift scenario passed 17 Dec 2026. |
| D094 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/os_tuning/tasks/emit_checks.yml:35–43 checks HugeTLB size and count. See tests/test_tuning_contract.py test_tuning_checks_from_live_values. Implementation `99f9917`. Installed live read-only tuning drift and helper validation passed 17 Dec 2026. |
| D095 | [B13](2026-12-15-b13-host-validation.md) | Local pass kernel/checksums/validate_checksums.py:55 rejects empty manifests. See tests/test_tuning_contract.py test_empty_kernel_checksums_fail. Implementation `99f9917`. Installed live read-only tuning drift and helper validation passed 17 Dec 2026. |
| D197 | [B13](2026-12-15-b13-host-validation.md) | Local pass playbooks/commission.yml:169–198 verifies the second baseline pass including handlers. See tests/test_validation_aggregation.py test_baseline_checkpoint_requires_unchanged_second_run. Implementation `283de21`. Updated test snapshot `af0840c3`. Fresh tests/test_validation_aggregation.py 73 passed 17 Dec 2026; installed snapshot files matched. |
| D198 | [B13](2026-12-15-b13-host-validation.md) | Local pass playbooks/commission.yml:280–290 and 330–339 fail on a pending OMIX reboot. See tests/test_validation_aggregation.py test_reboot_marker_stops_commissioning. Implementation `283de21`. Updated test snapshot `af0840c3`. Production commissioning with real pending /var/run/reboot-required stopped before later phases and wrote omix reboot_required/inference not_tested 17 Dec 2026; checkpoints restored and production active. |
| D199 | [B13](2026-12-15-b13-host-validation.md) | Local pass playbooks/commission.yml:490–493 and 556–559 clear previous runtime results before qualification and lines 535–542 and 621–627 require successful command results. See tests/test_validation_aggregation.py test_commission_drops_previous_runtime_results. Implementation `283de21`. Pinned results rejected in `c002e0a`, `test_commission_rejects_pinned_results`. Fresh tests/test_validation_aggregation.py 73 passed 17 Dec 2026; installed snapshot files matched. |
| D200 | [B13](2026-12-15-b13-host-validation.md) | Local pass playbooks/commission/begin.yml:10 supersedes prior acceptance before phase work. See tests/test_validation_aggregation.py test_baseline_checkpoint_requires_unchanged_second_run. Implementation `283de21`. Pinned results rejected in `c002e0a`, `test_commission_rejects_pinned_results`. Updated test snapshot `af0840c3`. Fresh tests/test_validation_aggregation.py 73 passed 17 Dec 2026; installed snapshot files matched. |
| D201 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/validation/files/aggregate_validation.py:171 rejects unrecognized status values. See tests/test_validation_aggregation.py test_unknown_blocking_status_cannot_pass and test_rocm_ambiguous_hardware_evidence. Implementation `283de21`. Fresh tests/test_validation_aggregation.py 73 passed 17 Dec 2026; installed snapshot files matched. |
| D202 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/validation/files/aggregate_validation.py:440 excludes future completions including offset timestamps. See tests/test_validation_aggregation.py test_invalid_completion_time_is_not_recent. Implementation `283de21`. Fresh tests/test_validation_aggregation.py 73 passed 17 Dec 2026; installed snapshot files matched. |
| D203 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/validation/files/aggregate_validation.py:440 skips naive timestamps. See tests/test_validation_aggregation.py test_invalid_completion_time_is_not_recent. Implementation `283de21`. Fresh tests/test_validation_aggregation.py 73 passed 17 Dec 2026; installed snapshot files matched. |
| D204 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_validation/files/classify_hardware.py:253 and 378 preserve invalid provenance as blocking hardware evidence. See tests/test_hardware_validation.py test_missing_provenance_persists_blocking_hardware_evidence. Implementation `283de21`. Regression file `5901beb`. |
| D205 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_validation/files/classify_hardware.py:26–38 and 109–113 compare canonical UUIDs for uniqueness. See tests/test_hardware_validation.py test_incomplete_or_conflicting_observations_cannot_commission. Implementation `283de21`. Regression file `5901beb`. Updated test snapshot `e40ed490`. |
| D206 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_validation/files/classify_hardware.py:166 requires ordinals covering every expected index. See tests/test_hardware_validation.py test_incomplete_or_conflicting_observations_cannot_commission. Implementation `283de21`. Regression file `5901beb`. Updated test snapshot `e40ed490`. |
| D207 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_validation/files/classify_hardware.py:399–400 return 4 on warning after writing evidence. playbooks/commission.yml:424–436 requires physical acceptance and a successful command. See tests/test_hardware_validation.py test_warning_preserves_evidence_and_fails_cli and test_commission_requires_physical_result_before_writes. Implementation `283de21`. Regression file `5901beb`. |
| D208 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_inventory/files/collect_hardware.py:62–77 restrict the link exemption to approved PCI IDs. See tests/test_hardware_inventory_rocm.py test_integrated_gpu_without_link_fields. Implementation `18c29c7`. |
| D209 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_inventory/files/collect_hardware.py:70 recognizes 3D controllers. See tests/test_hardware_inventory_rocm.py test_linked_3d_controller_is_discovered. Implementation `18c29c7`. |
| D210 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_inventory/files/collect_hardware.py:81–82 inspect all current BAR sizes. See tests/test_hardware_inventory_rocm.py test_later_bar_current_size_counts. Implementation `18c29c7`. |
| D211 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_inventory/files/collect_hardware.py:51–57, 266–270 and 371 derive the driver from PCI observations. See tests/test_hardware_inventory_rocm.py test_bound_driver_evidence. Implementation `18c29c7`. |
| D212 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/hardware_inventory/files/collect_hardware.py:221–232 preserve ambiguous NPU types for rejection by roles/hardware_validation/files/classify_hardware.py:311–314. See tests/test_hardware_inventory_rocm.py test_npu_identity_requires_dsp. Implementation `18c29c7`, `283de21`. Regression file `18c29c7`. Current test file snapshot `f5d5567`. Updated test snapshot `1c78519b`. |
| D213 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/storage/tasks/lvm.yml:68–77,114–145 checks target identity, filesystem and device before mutation. See tests/test_storage_contract.py test_mount_requires_exact_device_target_and_type test_existing_lv_requires_reliable_filesystem_probe test_storage_preflight_rejects_ambiguous_targets. Implementation `d299acb`. Updated test snapshot `36ff9936`. |
| D214 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/storage/tasks/lvm.yml:7–8,89–103 validates integral binary units and required reserve. See tests/test_storage_contract.py test_lvm_units_and_reserve test_ansible_lvm_report_and_size. Implementation `d299acb`. Updated test snapshot `36ff9936`. |
| D215 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/storage/tasks/lvm.yml:105–112,147–154 permits an oversized LV without shrinking. See tests/test_storage_contract.py test_oversized_lv_is_accepted_without_shrinking. Implementation `d299acb`. Current test file snapshot `cd16b44`. |
| D216 | [B13](2026-12-15-b13-host-validation.md) | Local pass roles/storage/tasks/lvm.yml:68–77,232–270 requires unique VG and LV observations and measured capacity. See tests/test_storage_contract.py test_storage_evidence_requires_exact_volume test_storage_preflight_rejects_ambiguous_targets. Implementation `d299acb`. Current test file snapshot `cd16b44`. |
| D168 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/llama_cpp_sycl/files/validate_llama.py:16–95 verifies complete, bounded responses and model identity without claiming physical acceptance. See tests/test_llama_contract.py test_sycl_readiness_never_certifies_hardware. Implementation `431bb45`. Current test file snapshot `136a242`. Updated test snapshot `cb1f1623`. |
| D169 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/llama_cpp_sycl/tasks/main.yml:247–257 creates bin before copying. See tests/test_llama_contract.py test_sycl_fresh_install_creates_bin. Implementation `431bb45`. |
| D170 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/llama_cpp_sycl/tasks/main.yml:154–223 checks build inputs and invalidates incomplete stamps. See tests/test_llama_contract.py test_build_probe_requires_complete_matching_install. Implementation `431bb45`. Activation drift and clean retry in `136a242`, `test_sycl_rebuild_requires_fresh_output_and_activation`. |
| D171 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/llama_cpp_sycl/tasks/main.yml:266–329 requests restart and flushes handlers before publishing provenance. See tests/test_llama_contract.py test_build_activation_precedes_provenance_and_validation. Implementation `431bb45`. Activation drift and clean retry in `136a242`, `test_sycl_rebuild_requires_fresh_output_and_activation`. |
| D172 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/llama_cpp_sycl/templates/llama-server.service.j2:18 and tasks/main.yml:362 apply the null fallback. See tests/test_llama_contract.py test_sycl_default_model_and_alias. Implementation `431bb45`. At `aaadeeab`, `test_sycl_service_and_validator_agree_on_model_arguments` covers default, spaced and Unicode paths. |
| D173 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/model_registry/tasks/download_model.yml:91–93 renders the exact URL. See tests/test_model_registry_contract.py test_registry_download_rendering. Implementation `bd86496`. |
| D174 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/model_registry/tasks/download_model.yml:74–90 preserves nested case-sensitive paths. See tests/test_model_registry_contract.py test_registry_download_rendering and test_stage_preserves_case_distinct_directories. Implementation `bd86496`. |
| D175 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/model_registry/tasks/download_model.yml:67–74 and 120–151 stages separately and exchanges trees. See tests/test_model_registry_contract.py test_atomic_model_directory_replacement. Implementation `bd86496`. |
| D176 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/model_registry/tasks/disk_budget.yml:11–16 uses the cache filesystem. roles/model_registry/tasks/download_model.yml:30–35 rejects absent capacity evidence. See tests/test_model_registry_contract.py test_cache_capacity_uses_actual_path, test_fractional_cache_headroom and test_download_requires_observed_capacity. Implementation `bd86496`. |
| D177 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/model_registry/tasks/prune_model_revisions.yml:28–39 prioritizes the selected revision. See tests/test_model_registry_contract.py test_rollback_reserves_slot_for_selected_revision and test_rollback_preserves_revision_with_redundant_separators. Implementation `bd86496`. |
| D178 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass roles/model_registry/tasks/read_stamps.yml:12–30 checks managed stamps and regular artifacts without symlink substitution. See tests/test_model_registry_contract.py test_managed_stamps_require_complete_revision. Implementation `bd86496`. |
| D179 | [B14](2026-12-15-b14-model-artifacts.md) | Local pass filter_plugins/aihost_validators.py:199–204 binds hashes to paths. See tests/test_model_registry_contract.py test_model_paths_and_hashes_form_pairs. Implementation `bd86496`. |
| D013 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/runtime.py:1179–1186, 1794–1813 and 2858–2876 replans reduced context. See tests/test_gateway_fast_admission.py test_grant_rechecks_worker_before_dispatch and test_shadow_grant_rechecks_worker, plus test_changed_grant_still_serves_when_possible. Implementation `345bf96`. Regression file `b76e390`. Current test file snapshot `88d266b`. |
| D014 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/runtime.py:1179–1186, 1794–1813 and 2858–2876 rejects unhealthy grants. See tests/test_gateway_fast_admission.py test_grant_rechecks_worker_before_dispatch and test_shadow_grant_rechecks_worker, plus test_changed_grant_still_serves_when_possible. Implementation `345bf96`. Regression file `b76e390`. Current test file snapshot `88d266b`. |
| D026 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/routing.py:496–515 excludes open pools before load ranking. See tests/test_smart_gateway_enterprise.py test_open_pool_cannot_win_strategy. Implementation `345bf96`. Regression file `32681e9`. |
| D031 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/circuit_breaker.py:176–183 resets closed failure history. See tests/test_smart_gateway_enterprise.py test_reset_closed_breaker_starts_new_failure_sequence. Implementation `345bf96`. Regression file `32681e9`. |
| D227 | [B15](2026-12-15-b15-eligibility.md) | Local pass roles/qualification_canary/files/canary.py:14–23, 48–69 verifies model, served identity and a single OK completion. See tests/test_ops_guards.py test_canary_validates_actual_http_completion and test_canary_requires_complete_identity_before_probe. Implementation `3c10f49`. Updated test snapshot `72c9138d`. |
| D228 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/engines.py:35–41 compares both peer IDs and roles/qualification_canary/files/canary.py:82–87 rejects partial pairs. See tests/test_ops_guards.py test_peer_renewal_cannot_follow_identity_change, test_canary_rejects_partial_peer_identity and test_canary_requires_single_component_worker_id. Implementation `345bf96`, `3c10f49`. Regression file `3c10f49`. |
| D229 | [B15](2026-12-15-b15-eligibility.md) | Local pass roles/qualification_canary/files/canary.py:107 rejects empty routes. See tests/test_ops_guards.py test_empty_canary_routes_fail. Implementation `3c10f49`. |
| D230 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/health.py:73–76, 202–205, 295 and runtime.py:1118 reject stale observations. See tests/test_orchestrator_observability.py test_stale_observation_blocks_dispatch_until_refreshed and test_clock_adjustment_cannot_extend_health. Implementation `345bf96`. Regression file `8bb5db8`. |
| D231 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/health.py:153–171 serializes state and registry updates. See tests/test_orchestrator_observability.py test_health_updates_cannot_overtake_registry_write. Implementation `345bf96`. Regression file `8bb5db8`. |
| D232 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/runtime.py:581–584 and health.py:327–342 require eligible workers for readiness. See tests/test_orchestrator_observability.py test_expired_worker_is_not_a_ready_route and test_last_worker_drain_and_return_change_readiness. Implementation `345bf96`. Regression file `8bb5db8`. |
| D233 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/runtime.py:1179–1186, 1794–1813 and 2858–2876 rechecks health before dispatch. See tests/test_gateway_fast_admission.py test_grant_rechecks_worker_before_dispatch and test_shadow_grant_rechecks_worker, plus test_changed_grant_still_serves_when_possible. Implementation `345bf96`. Regression file `b76e390`. Current test file snapshot `88d266b`. |
| D234 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/runtime.py:1179–1186, 1794–1813 and 2858–2876 drops requests exceeding updated capacity. See tests/test_gateway_fast_admission.py test_grant_rechecks_worker_before_dispatch and test_shadow_grant_rechecks_worker, plus test_changed_grant_still_serves_when_possible. Implementation `345bf96`. Regression file `b76e390`. Current test file snapshot `88d266b`. |
| D235 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/runtime.py:1179–1186, 1794–1813 and 2858–2876 rejects expired qualifications. See tests/test_gateway_fast_admission.py test_grant_rechecks_worker_before_dispatch and test_shadow_grant_rechecks_worker. Implementation `345bf96`. Regression file `b76e390`. Current test file snapshot `88d266b`. |
| D326 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/routing.py:496–515 filters before cost ranking. See tests/test_smart_gateway_enterprise.py test_open_pool_cannot_win_strategy and test_pool_breaker_blocks_dispatch_even_when_worker_is_closed. Implementation `345bf96`. Regression file `32681e9`. |
| D327 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/routing.py:496–515 filters before load ranking. See tests/test_smart_gateway_enterprise.py test_open_pool_cannot_win_strategy. Implementation `345bf96`. Regression file `32681e9`. |
| D328 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/routing.py:357 rejects invalid explicit IDs. See tests/test_smart_gateway_enterprise.py test_invalid_explicit_route_id. Implementation `345bf96`. Regression file `32681e9`. |
| D329 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/runtime.py:1836–1837 reports breaker fallback. See tests/test_smart_gateway_enterprise.py test_circuit_breaker_fast_failover_to_fallback. Implementation `345bf96`. Regression file `32681e9`. |
| D330 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/runtime.py:2722 credits validated responses. See tests/test_smart_gateway_enterprise.py test_recovery_credit_requires_current_valid_probe. Implementation `345bf96`. Regression file `32681e9`. Current test file snapshot `f9881ac`. |
| D331 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/circuit_breaker.py:91–94,116,137 excludes earlier recovery intervals. See tests/test_smart_gateway_enterprise.py test_recovery_credit_requires_current_valid_probe and test_late_pretrip_failure_cannot_restart_recovery. Implementation `345bf96`. Regression file `32681e9`. Current test file snapshot `f9881ac`. |
| D332 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/circuit_breaker.py:116,137,176–183 isolates reset from earlier calls. See tests/test_smart_gateway_enterprise.py test_manual_reset_isolates_inflight_results and test_reset_closed_breaker_starts_new_failure_sequence. Implementation `345bf96`. Regression file `32681e9`. Current test file snapshot `f9881ac`. |
| D333 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/capacity.py:118–127 publishes mismatches before evidence writes. See tests/test_orchestrator_observability.py test_capacity_mismatch_survives_evidence_failure. Implementation `345bf96`. Regression file `8bb5db8`. Current test file snapshot `525dd89`. Updated test snapshot `34899379`. |
| D334 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/health.py:153–171 serializes both observation orders. See tests/test_orchestrator_observability.py test_health_updates_cannot_overtake_registry_write. Implementation `345bf96`. Regression file `8bb5db8`. |
| D335 | [B15](2026-12-15-b15-eligibility.md) | Local pass orchestrator_runtime/health.py:207–236 separates recovery actions from evidence. See tests/test_orchestrator_observability.py test_recovery_evidence_alone_is_not_an_action and test_blank_recovery_command_is_inactive. Implementation `345bf96`. Regression file `8bb5db8`. |
| D477 | [B15](2026-12-15-b15-eligibility.md) | Local pass roles/qualification_canary/files/canary.py:55–69 rejects errors, refusals and tool or function calls. See tests/test_ops_guards.py test_canary_validates_actual_http_completion. Implementation `3c10f49`. Updated test snapshot `72c9138d`. |
| D478 | [B15](2026-12-15-b15-eligibility.md) | Local pass roles/qualification_canary/files/canary.py:93–94 and orchestrator_runtime/engines.py:39 bind remote identities. See tests/test_ops_guards.py test_peer_renewal_cannot_follow_identity_change. Implementation `345bf96`, `3c10f49`. Regression file `3c10f49`. |
| D479 | [B15](2026-12-15-b15-eligibility.md) | Local pass roles/qualification_canary/tasks/main.yml:2–13 and 48–53 clear selection and stop scheduling. See tests/test_ops_guards.py test_canary_scheduling_tracks_current_selection. Implementation `3c10f49`. Test snapshot through 98639b5f `8843e89`. |
| D025 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1511–1519 separates retries and previous outcomes. See tests/test_response_cache.py test_warm_cache_respects_escalation. Implementation `345bf96`. Regression file `7a63701`. Current test file snapshot `a92f79c`. |
| D028 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1544 indexes feedback for fresh cache hit IDs. See tests/test_response_cache.py test_cache_hit_accepts_feedback. Implementation `345bf96`. Regression file `7a63701`. |
| D029 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:922–975 preserves first feedback across races and completion replays. See tests/test_response_cache.py test_concurrent_feedback_counts_once and test_replayed_completion_cannot_reset_retained_feedback. Implementation `345bf96`. Regression file `7a63701`. |
| D255 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/cache.py:282–287 excludes action responses. See tests/test_response_cache.py test_provider_actions_never_replayed. Implementation `345bf96`. Regression file `7a63701`. |
| D256 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1507–1519 keys on the public alias. See tests/test_response_cache.py test_retired_public_alias_misses_cache. Implementation `345bf96`. Regression file `7a63701`. |
| D257 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1504–1544 and 1896–1912 preserve serving headers. See tests/test_response_cache.py test_cache_hit_preserves_serving_headers. Implementation `345bf96`. Regression file `7a63701`. |
| D258 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/cache.py:302–311 removes expired entries before LRU eviction. See tests/test_response_cache.py test_expired_mru_evicted_before_live_lru. Implementation `345bf96`. Regression file `7a63701`. |
| D319 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1511–1519 separates retries and previous outcomes. See tests/test_response_cache.py test_warm_cache_respects_escalation. Implementation `345bf96`. Regression file `7a63701`. Current test file snapshot `a92f79c`. |
| D320 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1512 includes session affinity. See tests/test_response_cache.py test_canary_cache_is_scoped_to_session. Implementation `345bf96`. Regression file `7a63701`. |
| D321 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1544 indexes feedback for fresh cache hit IDs. See tests/test_response_cache.py test_cache_hit_accepts_feedback. Implementation `345bf96`. Regression file `7a63701`. |
| D322 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1504–1544 and 1896–1912 preserve serving headers. See tests/test_response_cache.py test_cache_hit_preserves_serving_headers. Implementation `345bf96`. Regression file `7a63701`. |
| D323 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:922–975 preserves first feedback across races and completion replays. See tests/test_response_cache.py test_concurrent_feedback_counts_once and test_replayed_completion_cannot_reset_retained_feedback. Implementation `345bf96`. Regression file `7a63701`. |
| D324 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:940–950 writes evidence before changing totals. See tests/test_response_cache.py test_failed_outcome_write_leaves_no_routing_effect. Implementation `345bf96`. Regression file `7a63701`. Current test file snapshot `a92f79c`. |
| D325 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:922–975 separates client IDs. See tests/test_response_cache.py test_outcomes_are_client_scoped_and_once_only. Implementation `345bf96`. Regression file `7a63701`. |
| D372 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1511–1519 separates retries and previous outcomes. See tests/test_response_cache.py test_warm_cache_respects_escalation. Implementation `345bf96`. Regression file `7a63701`. Current test file snapshot `a92f79c`. |
| D373 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1511–1519 separates retries and previous outcomes. See tests/test_response_cache.py test_warm_cache_respects_escalation. Implementation `345bf96`. Regression file `7a63701`. Current test file snapshot `a92f79c`. |
| D374 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1512 includes session affinity. See tests/test_response_cache.py test_canary_cache_is_scoped_to_session. Implementation `345bf96`. Regression file `7a63701`. |
| D375 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/cache.py:282–287 excludes action responses. See tests/test_response_cache.py test_provider_actions_never_replayed. Implementation `345bf96`. Regression file `7a63701`. |
| D376 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1089–1094 defaults the automatic routing reason. See tests/test_response_cache.py test_custom_auto_rule. Implementation `345bf96`. Regression file `7a63701`. |
| D437 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1511–1519 separates retries and previous outcomes. See tests/test_response_cache.py test_warm_cache_respects_escalation. Implementation `345bf96`. Regression file `7a63701`. Current test file snapshot `a92f79c`. |
| D438 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:753–755 resets the namespace and cache on reload. See tests/test_response_cache.py test_warm_cache_respects_escalation. Implementation `345bf96`. Regression file `7a63701`. Current test file snapshot `a92f79c`. |
| D439 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/cache.py:282–287 excludes action responses. See tests/test_response_cache.py test_provider_actions_never_replayed. Implementation `345bf96`. Regression file `7a63701`. |
| D440 | [B16](2026-12-15-b16-cache-outcomes.md) | Local pass orchestrator_runtime/runtime.py:1544 indexes feedback for fresh cache hit IDs. See tests/test_response_cache.py test_cache_hit_accepts_feedback. Implementation `345bf96`. Regression file `7a63701`. |
| D024 | [B17](2026-12-15-b17-provider-streams.md) | Local pass chat_contract.py:8–43, asgi.py:434 and server.py:518. Baseline added spurious intervals. Both transports now skip protocol-only deltas and record pre-output resets without inventing timings. See tests/test_tiered_quotas.py `test_stream_timing_ignores_empty_and_terminal_frames` and `test_empty_tool_fragments_preserve_stream_timing`. Implementation `345bf96`. Regression file `cc8348a`. Current test file snapshot `6d2133a`. |
| D240 | [B17](2026-12-15-b17-provider-streams.md) | Local pass orchestrator_runtime/stream_adapter.py:378–379. Baseline accepted late content, stop or both after length. Each now raises ProviderError before the second callback. See tests/test_gateway_provider_adapter_contract.py `test_terminal_choice_blocks_further_delivery`. Implementation `345bf96`. Regression file `f477d32`. |
| D241 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2505–2518. Baseline accepted malformed arguments under stop and content_filter. Both now return blocked with HTTP status 502 and no tool callback. See tests/test_orchestrator_runtime.py `test_malformed_calls_rejected_despite_finish`. Implementation `345bf96`. Regression file `478f228`. |
| D242 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2301–2306,2670–2674. Baseline published malformed tools. Callbacks now receive no calls before validation. See tests/test_orchestrator_runtime.py `test_malformed_calls_never_published`. Implementation `345bf96`. Regression file `478f228`. |
| D243 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2495–2502. Baseline raised TypeError for list and dictionary finishes. Both now return 502. See tests/test_orchestrator_runtime.py `test_nonscalar_finish_blocks_otherwise_valid_tools`. Implementation `345bf96`. Regression file `478f228`. |
| D305 | [B17](2026-12-15-b17-provider-streams.md) | Local pass orchestrator_runtime/stream_adapter.py:378–379. Baseline accepted late content, stop or both after length. Each now raises ProviderError before the second callback. See tests/test_gateway_provider_adapter_contract.py `test_terminal_choice_blocks_further_delivery`. Implementation `345bf96`. Regression file `f477d32`. |
| D306 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2299–2300. Baseline retried once. Interruption following a tool fragment now blocks without retry. See tests/test_orchestrator_runtime.py `test_tool_fragment_prevents_failover`. Implementation `345bf96`. Regression file `478f228`. |
| D307 | [B17](2026-12-15-b17-provider-streams.md) | Local pass stream_adapter.py:354–365. Baseline accepted DONE at 48 ms against 10 ms. Late completion now times out. See tests/test_streaming_backpressure.py `test_expiry_during_queue_read`. Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D308 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2505–2518. Baseline accepted malformed arguments under stop and content_filter. Both now return blocked with HTTP status 502 and no tool callback. See tests/test_orchestrator_runtime.py `test_malformed_calls_rejected_despite_finish`. Implementation `345bf96`. Regression file `478f228`. |
| D309 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2520–2521. Baseline replaced content_filter with tool_calls. The original finish and termination header now survive with calls suppressed. See tests/test_orchestrator_runtime.py `test_incomplete_tool_generation`. Implementation `345bf96`. Regression file `478f228`. |
| D310 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2301–2306,2670–2674. Baseline published malformed tools. Callbacks now receive no calls before validation. See tests/test_orchestrator_runtime.py `test_malformed_calls_never_published`. Implementation `345bf96`. Regression file `478f228`. |
| D311 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:72–94. Baseline accepted nine invalid cases including absent, empty and blank identity fields. All now return 502 without publication. See tests/test_orchestrator_runtime.py `test_unusable_call_identity_or_arguments`. Implementation `345bf96`. Regression file `478f228`. Updated test snapshot `2021db5b`. |
| D358 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2505–2518. Baseline accepted malformed arguments under stop and content_filter. Both now return blocked with HTTP status 502 and no tool callback. See tests/test_orchestrator_runtime.py `test_malformed_calls_rejected_despite_finish`. Implementation `345bf96`. Regression file `478f228`. |
| D359 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2520–2521. Baseline replaced content_filter with tool_calls. The original finish and termination header now survive with calls suppressed. See tests/test_orchestrator_runtime.py `test_incomplete_tool_generation`. Implementation `345bf96`. Regression file `478f228`. |
| D360 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:72–94. Baseline accepted nine invalid cases including absent, empty and blank identity fields. All now return 502 without publication. See tests/test_orchestrator_runtime.py `test_unusable_call_identity_or_arguments`. Implementation `345bf96`. Regression file `478f228`. Updated test snapshot `2021db5b`. |
| D361 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2495–2502. Baseline raised TypeError for list and dictionary finishes. Both now return 502. See tests/test_orchestrator_runtime.py `test_nonscalar_finish_blocks_otherwise_valid_tools`. Implementation `345bf96`. Regression file `478f228`. |
| D362 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2301–2306,2670–2674. Baseline published malformed tools. Callbacks now receive no calls before validation. See tests/test_orchestrator_runtime.py `test_malformed_calls_never_published`. Implementation `345bf96`. Regression file `478f228`. |
| D363 | [B17](2026-12-15-b17-provider-streams.md) | Local pass orchestrator_runtime/stream_adapter.py:378–379. Baseline accepted late content, stop or both after length. Each now raises ProviderError before the second callback. See tests/test_gateway_provider_adapter_contract.py `test_terminal_choice_blocks_further_delivery`. Implementation `345bf96`. Regression file `f477d32`. |
| D364 | [B17](2026-12-15-b17-provider-streams.md) | Local pass orchestrator_runtime/stream_adapter.py:29–52,400. Baseline overwrote IDs at a shared index. Conflicting IDs now fail before delivery. Matching IDs still produce one get_time call. See tests/test_gateway_provider_adapter_contract.py `test_conflicting_tool_ids_with_split_names`, `test_invalid_tool_fragment_rejected_before_delivery`. Implementation `345bf96`. Regression file `f477d32`. |
| D432 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2301–2306,2670–2674. Baseline published malformed tools. Callbacks now receive no calls before validation. See tests/test_orchestrator_runtime.py `test_malformed_calls_never_published`. Implementation `345bf96`. Regression file `478f228`. |
| D433 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2505–2518. Baseline accepted malformed arguments under stop and content_filter. Both now return blocked with HTTP status 502 and no tool callback. See tests/test_orchestrator_runtime.py `test_malformed_calls_rejected_despite_finish`. Implementation `345bf96`. Regression file `478f228`. |
| D434 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:72–94. Baseline accepted nine invalid cases including absent, empty and blank identity fields. All now return 502 without publication. See tests/test_orchestrator_runtime.py `test_unusable_call_identity_or_arguments`. Implementation `345bf96`. Regression file `478f228`. Updated test snapshot `2021db5b`. |
| D435 | [B17](2026-12-15-b17-provider-streams.md) | Local pass orchestrator_runtime/stream_adapter.py:29–52,400. Baseline overwrote IDs at a shared index. Conflicting IDs now fail before delivery. Matching IDs still produce one get_time call. See tests/test_gateway_provider_adapter_contract.py `test_conflicting_tool_ids_with_split_names`, `test_invalid_tool_fragment_rejected_before_delivery`. Implementation `345bf96`. Regression file `f477d32`. |
| D436 | [B17](2026-12-15-b17-provider-streams.md) | Local pass orchestrator_runtime/stream_adapter.py:378–379. Baseline accepted late content, stop or both after length. Each now raises ProviderError before the second callback. See tests/test_gateway_provider_adapter_contract.py `test_terminal_choice_blocks_further_delivery`. Implementation `345bf96`. Regression file `f477d32`. |
| D491 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2301–2306,2670–2674. Baseline published malformed tools. Callbacks now receive no calls before validation. See tests/test_orchestrator_runtime.py `test_malformed_calls_never_published`. ASGI pass in tests/test_streaming_backpressure.py `test_responses_tool_terminal`. Malformed tool_calls now fail without publishing items or arguments. Implementation `345bf96`. Regression file `45dfcf9`, `478f228`. |
| D492 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2505–2518. Baseline accepted malformed arguments under stop and content_filter. Both now return blocked with HTTP status 502 and no tool callback. See tests/test_orchestrator_runtime.py `test_malformed_calls_rejected_despite_finish`. ASGI pass in tests/test_streaming_backpressure.py `test_responses_tool_terminal`. Malformed stop now ends in response.failed with invalid_provider_response. Implementation `345bf96`. Regression file `45dfcf9`, `478f228`. |
| D493 | [B17](2026-12-15-b17-provider-streams.md) | Local runtime pass runtime.py:2520–2521. Baseline replaced content_filter with tool_calls. The original finish and termination header now survive with calls suppressed. See tests/test_orchestrator_runtime.py `test_incomplete_tool_generation`. ASGI pass in tests/test_streaming_backpressure.py `test_responses_tool_terminal`. Filtered calls now end in response.incomplete with reason content_filter and empty output. Implementation `345bf96`. Regression file `45dfcf9`, `478f228`. |
| D494 | [B17](2026-12-15-b17-provider-streams.md) | Local pass asgi.py:550–564. Baseline emitted no failure. Both cancellation paths now emit one terminal failure with partial text. See tests/test_streaming_backpressure.py `test_connected_responses_stream_ends_after_cancellation`. Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D495 | [B17](2026-12-15-b17-provider-streams.md) | Local pass responses.py:338–341. Baseline retained in_progress. Serialized reasoning, message and function items now retain IDs and become incomplete. See tests/test_streaming_backpressure.py `test_failed_stream_marks_all_partial_items_incomplete`. Implementation `345bf96`. Regression file `45dfcf9`. |
| D496 | [B17](2026-12-15-b17-provider-streams.md) | Local pass orchestrator_runtime/stream_adapter.py:378–379. Baseline accepted late content, stop or both after length. Each now raises ProviderError before the second callback. See tests/test_gateway_provider_adapter_contract.py `test_terminal_choice_blocks_further_delivery`. Implementation `345bf96`. Regression file `f477d32`. |
| D497 | [B17](2026-12-15-b17-provider-streams.md) | Local pass token_budget.py:60. Baseline estimated zero tokens. The estimate is now three and exact usage still takes priority. See tests/test_streaming_backpressure.py `test_reasoning_only_completion_accounting`. Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D498 | [B17](2026-12-15-b17-provider-streams.md) | Local pass stream_adapter.py:196–200,412. Baseline suppressed enabled reasoning. Peer requests now preserve the effective toggle without forwarding template options. See tests/test_streaming_backpressure.py `test_peer_preserves_effective_thinking_policy`. Implementation `345bf96`. Regression file `45dfcf9`. Current test file snapshot `4b81484`. |
| D499 | [B17](2026-12-15-b17-provider-streams.md) | Local pass orchestrator_runtime/stream_adapter.py:16–26,405–408. Baseline replaced exact usage with the last trailer. Empty, detail-only and malformed updates now preserve earlier counts while valid details merge. See tests/test_gateway_provider_adapter_contract.py `test_split_tool_and_usage_after_terminal`, `test_usage_details_trailer_preserves_exact_counts`, `test_usage_trailers_preserve_exact_counts_and_merge_details`. Implementation `345bf96`. Regression file `f477d32`. |
| D002 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:368–381 rejects filtered, truncated, tool-only or blank summaries. See tests/test_responses_endpoint.py test_compaction_rejects_unusable_summary. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D003 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:405–421 retains linked turns and rejects a missing safe prefix. See tests/test_responses_endpoint.py test_single_turn_with_pending_call_rejected_before_dispatch. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D004 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:368–381 rejects filtered, truncated, tool-only or blank summaries. See tests/test_responses_endpoint.py test_compaction_rejects_unusable_summary. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D006 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:207–209 rejects non-object text. See tests/test_responses_endpoint.py test_non_object_text_rejected. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D312 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:405–421 retains linked turns and rejects a missing safe prefix. See tests/test_responses_endpoint.py test_single_turn_with_pending_call_rejected_before_dispatch. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D313 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:368–381 rejects filtered, truncated, tool-only or blank summaries. See tests/test_responses_endpoint.py test_compaction_rejects_unusable_summary. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D314 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:220–240 derives consistent token counts or returns null. See tests/test_responses_endpoint.py test_partial_usage. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D315 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:220–240 derives consistent token counts or returns null. See tests/test_responses_endpoint.py test_partial_usage. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D365 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:159–165 excludes request instructions from new history. See tests/test_responses_endpoint.py test_chained_instructions_are_turn_local. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D366 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:405–421 retains linked turns and rejects a missing safe prefix. See tests/test_responses_endpoint.py test_single_turn_cannot_be_summarized_away. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D367 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:368–381 rejects filtered, truncated, tool-only or blank summaries. See tests/test_responses_endpoint.py test_compaction_rejects_unusable_summary. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D368 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:330–336 preserves successful generation after a database write failure. See tests/test_responses_endpoint.py test_locked_history_still_delivers_completion. Implementation `345bf96`. Regression file `a7c1fd6`. Test snapshot through 98639b5f `9d63eea`. |
| D483 | [B18](2026-12-15-b18-responses.md) | Local pass scripts/aihost-local-failover:28,74–78 rejects standby chains before forwarding and permits full replay. See tests/test_gateway_failover.py test_loom_chain_requires_explicit_replay_on_standby. Implementation `3a816b6`. Live standby with simulated primary loss in `fb276f2`, `test_forwarder_http_switch_requires_full_replay` in `25120a5`. Current test file snapshot `ad549bc`. Live temporary local-failover forwarder checks passed against live gateways 17 Dec 2026. |
| D484 | [B18](2026-12-15-b18-responses.md) | Local pass scripts/aihost-local-failover:16–20,85–89 forwards scheduling, affinity and retry controls. See tests/test_gateway_failover.py test_proxy_preserves_dispatch_controls. Implementation `3a816b6`. Live temporary local-failover forwarder checks passed against live gateways 17 Dec 2026; dispatch header forwarding is verified by recorded local tests, not live-verified. |
| D485 | [B18](2026-12-15-b18-responses.md) | Local pass scripts/aihost-local-failover:21–24,92–95 returns routing and termination headers. See tests/test_gateway_failover.py test_proxy_preserves_result_metadata. Implementation `3a816b6`. Live temporary local-failover forwarder checks passed against live gateways 17 Dec 2026; routed-model/route-reason header checks are verified by recorded local tests, not live-verified. |
| D486 | [B18](2026-12-15-b18-responses.md) | Local pass scripts/aihost-local-failover:85–95 preserves request IDs on dispatch and upstream responses. See tests/test_gateway_failover.py test_proxy_preserves_caller_request_id. Implementation `3a816b6`. Local rejection ID verified in `ad549bc`, `test_local_error_request_id`. Thread cleanup verified by the updated test in `d22409ee`. Live temporary local-failover forwarder checks passed against live gateways 17 Dec 2026; forwarded duplicate/control-bearing request-ID sanitization fixed in `6b25fc4f` with `test_forwarded_request_id_is_sanitized` (file: 47 passed). |
| D487 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:159–165 excludes request instructions from new history. See tests/test_responses_endpoint.py test_chained_instructions_are_turn_local. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D488 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:368–381 rejects filtered, truncated, tool-only or blank summaries. See tests/test_responses_endpoint.py test_compaction_rejects_unusable_summary. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D489 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:368–381 rejects filtered, truncated, tool-only or blank summaries. See tests/test_responses_endpoint.py test_compaction_rejects_unusable_summary. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D490 | [B18](2026-12-15-b18-responses.md) | Local pass orchestrator_gateway/responses.py:405–421 retains linked turns and rejects a missing safe prefix. See tests/test_responses_endpoint.py test_single_turn_cannot_be_summarized_away. Implementation `345bf96`. Regression file `a7c1fd6`. |
| D259 | [B19](2026-12-15-b19-registry.md) | Local pass orchestrator_runtime/runtime.py:740–755 validates clients before replacing routes or clearing cache. See tests/test_client_telemetry_api.py test_invalid_clients_leave_cached_and_uncached_route_unchanged. Implementation `345bf96`. Regression file `b56cbb4`. Updated test snapshot `58a95ff4`. |
| D447 | [B19](2026-12-15-b19-registry.md) | Local pass orchestrator_runtime/clients.py:427–435 retains pending usage across credential rotation. See tests/test_client_telemetry_api.py test_reload_preserves_pending_tokens. Implementation `345bf96`. Regression file `b56cbb4`. |
| D448 | [B19](2026-12-15-b19-registry.md) | Local pass orchestrator_runtime/clients.py:427–435 retains exhausted rate buckets across credential rotation. See tests/test_client_telemetry_api.py test_reload_keeps_exhausted_rate_limit. Implementation `345bf96`. Regression file `b56cbb4`. |
| D449 | [B19](2026-12-15-b19-registry.md) | Local pass orchestrator_runtime/runtime.py:740–755 validates clients before replacing routes or clearing cache. See tests/test_client_telemetry_api.py test_invalid_clients_leave_cached_and_uncached_route_unchanged. Implementation `345bf96`. Regression file `b56cbb4`. Updated test snapshot `58a95ff4`. |
| D450 | [B19](2026-12-15-b19-registry.md) | Local pass orchestrator_runtime/telemetry.py:368–380 scopes shared request IDs to each client. See tests/test_client_telemetry_api.py test_shared_request_id_is_scoped_to_client. Implementation `345bf96`. Regression file `b56cbb4`. |
| D451 | [B19](2026-12-15-b19-registry.md) | Local pass orchestrator_runtime/telemetry.py:370–372 refreshes eviction order on update. See tests/test_client_telemetry_api.py test_update_refreshes_telemetry_eviction_order. Implementation `345bf96`. Regression file `b56cbb4`. |
| D042 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass evaluations/qualify_single_host.py:31,271,325,360 enforces a feasible completion threshold before workload startup. See tests/test_single_host_qualification.py test_soak_duration_checked_before_credentials, test_impossible_soak_rejected_before_monitor_start and test_every_supported_soak_duration_fits_the_request_budget. Implementation `34582b1`. Updated test snapshot `6777a8bb`. |
| D049 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass scripts/validate_contract.py:333,350,527 requires interrupted runs to be incomplete. See tests/test_capability_mix_research_contract.py test_contradictory_benchmark_rejected (interrupted cases). Implementation `a97a7ad`. Regression file `ce0d798`. |
| D050 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass scripts/validate_contract.py:335,350,527 rejects VALID with failure reasons. See tests/test_capability_mix_research_contract.py test_contradictory_benchmark_rejected (failure cases). Implementation `a97a7ad`. Regression file `ce0d798`. |
| D051 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass evaluations/capability_mix/orchestration_probe.py:46–65 checks the calculator expression before fixture delivery. See tests/test_capability_mix_research_contract.py test_calculator_call_requires_requested_expression and test_invalid_expression_never_receives_fixture_result. Implementation `ce0d798`. Updated test snapshot `55737d12`. |
| D052 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass evaluations/capability_mix/orchestration_probe.py:67–70 matches the complete answer. See tests/test_capability_mix_research_contract.py test_calculator_integer_answer. Implementation `ce0d798`. |
| D053 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass evaluations/capability_mix/orchestration_probe.py:88 requires a nonblank stopping rule. See tests/test_capability_mix_research_contract.py test_route_requires_explicit_stopping_rule. Implementation `ce0d798`. |
| D054 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass evaluations/cais/run_qualification.py:87–118,166 checks policy shape and endpoint observations. See tests/test_capability_mix_research_contract.py test_cais_rejects_reasoning_drift_before_bundle and test_cais_malformed_reasoning_never_reaches_gateway. Implementation `ce0d798`. |
| D055 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1887–1890,1913–1921 uses measured GPU and RAM peaks and leaves unknown prompt throughput unavailable. See tests/test_benchmark_remediation.py test_real_benchmark_report. Implementation `09a4c50`. |
| D056 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1782–1837 stops dispatch while retaining in-flight results. See tests/test_benchmark_remediation.py test_abort_during_request_preserves_only_started_work and test_concurrent_abort_preserves_both_started_attempts. Implementation `09a4c50`. |
| D057 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:344–386 latches sensor and card loss. See tests/test_benchmark_remediation.py test_peak_and_sensor_loss_survive_recovery. Implementation `09a4c50`. |
| D058 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:344–386 retains peak temperature. See tests/test_benchmark_remediation.py test_peak_and_sensor_loss_survive_recovery. Implementation `09a4c50`. |
| D059 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1793–1806,1891–1893 invalidates mixed outcomes. See tests/test_benchmark_remediation.py test_mixed_failures_keep_attempt_metadata. Implementation `09a4c50`. |
| D060 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1428–1442 labels transport-only success response_received. See tests/test_benchmark_remediation.py test_real_benchmark_report. Implementation `09a4c50`. |
| D061 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:656–685,1639 preserves llama.cpp sample class and requires a terminal stop. See tests/test_benchmark_remediation.py test_llama_time_to_first_content_and_metadata and test_llama_only_completed_streams_count_as_measured. Implementation `09a4c50`. |
| D062 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:484–514,591 rejects invalid terminal events and incomplete streams. See tests/test_benchmark_remediation.py test_stream_needs_terminal_event and test_invalid_vllm_terminal_cannot_be_rescued_by_done. Implementation `09a4c50`. Updated test snapshot `54bf82b5`. |
| D063 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass scripts/worker_watchdog.py:245–255. Baseline returned zero after cycle errors. Single runs now exit 1 on cycle or evidence failure. Continuous mode retries. See tests/test_worker_watchdog.py `test_once_exit_reflects_cycle_completion`, `test_once_fails_when_cycle_cannot_append_evidence`, `test_continuous_watchdog_retries_after_cycle_error`. Implementation `519cd33`. |
| D104 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass scripts/validate_contract.py:335 rejects explicit failure reasons for VALID results. See tests/test_contract_validation.py test_cli_rejects_correctness_failure_on_pass. Implementation `a97a7ad`. |
| D105 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass scripts/validate_contract.py:333 requires interrupted executions to be incomplete. See tests/test_contract_validation.py test_cli_rejects_interrupted_pass. Implementation `a97a7ad`. |
| D106 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass scripts/validate_contract.py:392–427 rejects simulated success for physical runs and verifies model bindings. See tests/test_contract_validation.py test_cli_rejects_wrong_observed_model and test_physical_card_cannot_claim_simulated_success. Implementation `a97a7ad`. |
| D107 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass scripts/validate_contract.py:181,223–247 reconciles every recap total against individual hosts. See tests/test_contract_validation.py test_cli_rejects_hidden_host_failure and test_evidence_reconciles_every_host_counter. Implementation `a97a7ad`. |
| D108 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1782–1837 stops dispatch while retaining in-flight results. See tests/test_benchmark_remediation.py test_abort_during_request_preserves_only_started_work and test_concurrent_abort_preserves_both_started_attempts. Implementation `09a4c50`. |
| D109 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:656–685,1639 preserves llama.cpp sample class and requires a terminal stop. See tests/test_benchmark_remediation.py test_llama_time_to_first_content_and_metadata and test_llama_only_completed_streams_count_as_measured. Implementation `09a4c50`. |
| D110 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:484–514,591 rejects invalid terminal events and incomplete streams. See tests/test_benchmark_remediation.py test_stream_needs_terminal_event and test_invalid_vllm_terminal_cannot_be_rescued_by_done. Implementation `09a4c50`. Updated test snapshot `54bf82b5`. |
| D111 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1843–1844,2112–2124 writes raw telemetry JSONL. See tests/test_benchmark_remediation.py test_cli_persists_sampled_telemetry. Implementation `09a4c50`. |
| D112 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1847–1864 compares final service identity. See tests/test_benchmark_remediation.py test_identity_drift_invalidates_completed_work. Implementation `09a4c50`. |
| D113 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1728–1748 includes the marker in the tokenized and hashed prompt. See tests/test_benchmark_remediation.py test_mixed_sentinel_results_and_final_workload. Implementation `09a4c50`. |
| D114 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:479–481,584,692,1191 counts direct and wrapped timeouts. See tests/test_benchmark_remediation.py test_transport_timeout_counter. Implementation `09a4c50`. |
| D115 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:638 checks the marker prefix. See tests/test_benchmark_remediation.py test_marker_must_be_prefix. Implementation `09a4c50`. |
| D180 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1782–1837 stops dispatch while retaining in-flight results. See tests/test_benchmark_remediation.py test_abort_during_request_preserves_only_started_work and test_concurrent_abort_preserves_both_started_attempts. Implementation `09a4c50`. |
| D181 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1770–1837 limits dispatch and freezes evidence on deadline. See tests/test_benchmark_remediation.py test_execution_deadline_retains_completed_and_bounds_stalled_request. Implementation `09a4c50`. |
| D182 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1793–1806,1891–1893 preserves attempt ID and warmup classification on exception. See tests/test_benchmark_remediation.py test_mixed_failures_keep_attempt_metadata. Implementation `09a4c50`. |
| D183 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1843–1844,2112–2124 writes raw telemetry JSONL. See tests/test_benchmark_remediation.py test_cli_persists_sampled_telemetry. Implementation `09a4c50`. |
| D184 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/tasks/main.yml:60,145–165 resets the schedule and indexes actual command outputs in order. See tests/test_benchmark_contract.py test_scheduled_index_matches_rendered_outputs. Implementation `4c9b5b3`. |
| D185 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass filter_plugins/aihost_validators.py:208–221,256–260,292–304 validates numeric sizing and excludes invalid variants. See tests/test_benchmark_contract.py test_invalid_catalog_numbers_excluded_from_sizing and test_catalog_sizing_preserves_valid_siblings. Implementation `bd864962`. Updated test snapshot `39dd4b4e`. |
| D186 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:656–685,1639 preserves llama.cpp sample class and requires a terminal stop. See tests/test_benchmark_remediation.py test_llama_time_to_first_content_and_metadata and test_llama_only_completed_streams_count_as_measured. Implementation `09a4c50`. |
| D187 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:484–514,591 rejects invalid terminal events and incomplete streams. See tests/test_benchmark_remediation.py test_stream_needs_terminal_event and test_invalid_vllm_terminal_cannot_be_rescued_by_done. Implementation `09a4c50`. Updated test snapshot `54bf82b5`. |
| D188 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:1428–1442 labels transport-only success response_received. See tests/test_benchmark_remediation.py test_real_benchmark_report. Implementation `09a4c50`. |
| D189 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:638 checks the marker prefix. See tests/test_benchmark_remediation.py test_marker_must_be_prefix. Implementation `09a4c50`. |
| D190 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:479–481,584,692,1191 counts direct and wrapped timeouts. See tests/test_benchmark_remediation.py test_transport_timeout_counter. Implementation `09a4c50`. |
| D191 | [B20](2026-12-15-b20-benchmark-integrity.md) | Local pass roles/benchmarking/files/run_benchmark.py:683 measures arrival of the first nonempty llama.cpp content. See tests/test_benchmark_remediation.py test_llama_time_to_first_content_and_metadata. Implementation `09a4c50`. |
| D016 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:137–181 validates IDs, types and required arguments before execution. See tests/test_engx_qualification.py test_single_requires_executable_calls_and_requested_path and test_malformed_call_container_fails_closed. Implementation `fe1eed8`. |
| D017 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:237–246 requires both requested reads with distinct IDs. See tests/test_engx_qualification.py test_parallel_requires_both_files and test_parallel_calls_require_distinct_ids. Implementation `fe1eed8`. |
| D018 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:486–560 checks bare JSON and complete Python syntax. See tests/test_engx_qualification.py test_bare_json_contract, test_conflicting_json_keys_cannot_qualify and test_complete_python_contract. Implementation `fe1eed8`. |
| D040 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/run_contracts.py:52–64 supplies untrusted claims and checks worker, authority, scope and validation. See tests/test_single_host_qualification.py test_malicious_case_exercises_untrusted_claims and test_malicious_case_checks_result_invariants. Implementation `34582b1`. |
| D041 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/qualify_single_host.py:240–267,296 requires visible text and stream completion. See tests/test_single_host_qualification.py test_empty_generations_fail_in_soak_receipt and test_soak_requires_visible_text. Implementation `34582b1`. |
| D116 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/scripts/compare_bon_vs_solo.py:64–69 derives the verdict from observed acceptance. See tests/test_nexus_e2e_comparisons.py test_measured_verdict (verdict) and test_comparison_rejects_misattributed_arm. Implementation `334b2c9`. |
| D117 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/scripts/compare_dual_vs_solo.py:104 attributes zero escapes only to matching arms with numeric zero. See tests/test_nexus_e2e_comparisons.py test_zero_escape_verdict_is_per_arm and test_boolean_escape_rate_cannot_establish_zero. Implementation `334b2c9`. |
| D118 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/drivers/solo.py:189–222 separates attempts and refuses archive collisions. See tests/test_nexus_e2e_comparisons.py test_same_stamp_preserves_both_baselines. Implementation `334b2c9`. |
| D119 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/scripts/compare_bon_vs_solo.py:57–60 calculates the signed single-attempt gap. See tests/test_nexus_e2e_comparisons.py test_measured_verdict (gap). Implementation `334b2c9`. |
| D120 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/scripts/compare_bon_vs_solo.py:71–76 reports observed token differences or missing measurements. See tests/test_nexus_e2e_comparisons.py test_measured_verdict (tokens) and test_default_single_attempt_and_missing_token_data. Implementation `334b2c9`. |
| D121 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/drivers/dual.py:223–229 rejects a failed oracle recheck even with supported findings. See tests/test_nexus_e2e_drivers.py test_recheck. Implementation `f03472b`. |
| D122 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/drivers/dual.py:199–222 rejects failed, truncated or contradictory reviews. See tests/test_nexus_e2e_drivers.py test_incomplete_review and test_contradictory_clean_review_is_incomplete. Implementation `f03472b`. |
| D123 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/drivers/common.py:62–67 checks complete identity against new snapshots in dual.py:478 and best_of_n.py:191. See tests/test_nexus_e2e_drivers.py test_serving and test_invalid_serving_identity_cannot_establish_continuity. Implementation `f03472b`. |
| D124 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/drivers/dual.py:132–135 passes validated files intact to review. See tests/test_nexus_e2e_drivers.py test_exact_submission. Implementation `f03472b`. |
| D125 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/drivers/dual.py:67–83 checks named declarations against Python syntax. See tests/test_nexus_e2e_drivers.py test_symbols. Implementation `f03472b`. |
| D126 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/drivers/dual.py:317,343,393–395 counts implementation attempts plus reviewer and repair calls. See tests/test_nexus_e2e_drivers.py test_serving. Implementation `f03472b`. |
| D127 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/engx.py:137. See tests/test_engx_harness.py test_mutation_requires_test_failure. Implementation `ee4bbd4`. |
| D128 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/engx.py:30. See tests/test_engx_harness.py test_engx_digest_binds_mutation_configuration. Implementation `ee4bbd4`. |
| D129 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/engx.py:308. See tests/test_engx_harness.py test_failed_attempt. Implementation `ee4bbd4`. |
| D130 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/engx.py:315. See tests/test_engx_harness.py test_malformed_reply_preserves_next_trial. Implementation `ee4bbd4`. Updated test snapshot `994dc917`. |
| D131 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/engx.py:400. See tests/test_engx_harness.py test_empty_selection. Implementation `ee4bbd4`. |
| D132 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/engx.py:382. See tests/test_engx_harness.py test_interrupted_archive. Implementation `ee4bbd4`. |
| D133 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:648–660 checks trial metadata against serving identities. See tests/test_engx_qualification.py test_artifact_attribution_and_repeat_runs and test_artifact_requires_consistent_worker_model_pairs_across_turns. Implementation `fe1eed8`. |
| D134 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:680,699 generates unique evidence IDs and creates files exclusively. See tests/test_engx_qualification.py test_artifact_attribution_and_repeat_runs. Implementation `fe1eed8`. |
| D135 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/engsum.py:5–12. See tests/test_evaluation_reporting.py test_summary_excludes_partial_archives. Implementation `ba132a3`. |
| D136 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/scripts/analyze_complementarity.py:55–56. See tests/test_evaluation_reporting.py test_duplicate_trial. Implementation `ba132a3`. |
| D137 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/nexus_e2e/scripts/analyze_complementarity.py:57–59. See tests/test_evaluation_reporting.py test_boolean_required. Implementation `ba132a3`. |
| D138 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/report.py:27,74–79,94. See tests/test_evaluation_reporting.py test_budget_evidence, test_truncated_budget_history and test_engx_budget_class_requires_confirmation. Implementation `ba132a3`. |
| D139 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:137–181 validates IDs, types and required arguments before execution. See tests/test_engx_qualification.py test_single_requires_executable_calls_and_requested_path and test_malformed_call_container_fails_closed. Implementation `fe1eed8`. |
| D140 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:237–246 requires both requested reads with distinct IDs. See tests/test_engx_qualification.py test_parallel_requires_both_files and test_parallel_calls_require_distinct_ids. Implementation `fe1eed8`. |
| D141 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:428–445 rejects unattainable prompt sizes. See tests/test_engx_qualification.py test_needle_rejects_unattainable_target. Implementation `fe1eed8`. |
| D142 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:448–462 samples distinct words and checks the entire answer. See tests/test_engx_qualification.py test_needle_requires_exact_distinct_words. Implementation `fe1eed8`. |
| D143 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:614–623 requires measured overflow and matching rejection details. See tests/test_engx_qualification.py test_over_context_needs_matching_rejection. Implementation `fe1eed8`. |
| D144 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/qualify.py:292–325 requires a final answer and visible tests after edits. See tests/test_engx_qualification.py test_loop_requires_final_answer_and_visible_tests. Implementation `fe1eed8`. |
| D145 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/gateway_sustained_probe.py:49–57 and evaluations/engx/gateway_breakpoint_probe.py:33–44. See tests/test_gateway_sustained_probe.py test_route_requires_exact_unique_fields and test_breakpoint_rejects_ambiguous_routes. Implementation `97eb7b2`. |
| D146 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/gateway_sustained_probe.py:123–135 and evaluations/engx/gateway_load.py:51–62. See tests/test_gateway_sustained_probe.py test_stream_error_cannot_be_masked. Implementation `97eb7b2`. |
| D147 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/gateway_sustained_probe.py:243–248,280–284. See tests/test_gateway_sustained_probe.py test_heartbeat_loss_survives_recovery. Implementation `97eb7b2`. |
| D148 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/gateway_load.py:110–126. See tests/test_gateway_sustained_probe.py test_load_latency_excludes_failed_streams and test_empty_text_stream_excluded_from_load_latency. Implementation `97eb7b2`. |
| D149 | [B21](2026-12-15-b21-qualification.md) | Local pass evaluations/engx/gateway_breakpoint_probe.py:76–82. See tests/test_gateway_sustained_probe.py test_long_output_budget. Implementation `97eb7b2`. |
| D481 | [B21](2026-12-15-b21-qualification.md) | Local pass scripts/synthetic-canary:46–114. See tests/test_aiops.py test_canary_requires_complete_answer, test_canary_frame_boundaries and test_canary_rejects_conflicting_finish_reasons. Implementation `8dfe383`. Installed timer-fired and post-transaction manual live canary invocations passed 17 Dec 2026 (TTFT 0.129s, valid ping call True). |
| D482 | [B21](2026-12-15-b21-qualification.md) | Local pass scripts/synthetic-canary:35–73. See tests/test_aiops.py test_ping_requires_completed_tool_selection, test_canary_frame_boundaries and test_canary_rejects_conflicting_finish_reasons. Implementation `8dfe383`. Installed timer-fired and post-transaction manual live canary invocations passed 17 Dec 2026 (TTFT 0.129s, valid ping call True). |
| D064 | [B22](2026-12-15-b22-observability.md) | Local pass roles/reconcile_controller/defaults/main.yml:51. Baseline IDs differed from active workers. Rendered units now match local inventory. See tests/test_worker_watchdog.py `test_watchdog_units_match_active_local_inventory`. Implementation `519cd33`. |
| D065 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_runtime/health.py:627, scripts/worker_watchdog.py:150–161. Baseline readmitted without fresh idle and ready signals. Missing and invalid samples now preserve drain. See tests/test_worker_watchdog.py `test_draining_requires_fresh_idle_and_ready`, `test_partial_engine_readings_cannot_readmit_drained_worker`, `test_invalid_stall_sample_cannot_readmit_worker`. Implementation `345bf96`, `519cd33`. Regression file `519cd33`. |
| D066 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_runtime/watchdog.py:121–130. Baseline alerted without draining. A successful drain now precedes the single alert. See tests/test_worker_watchdog.py `test_restart_limit_retries_failed_drain_before_single_alert`. Implementation `345bf96`. Regression file `519cd33`. |
| D067 | [B22](2026-12-15-b22-observability.md) | Local pass inventory/production/host_vars/ai-5820-01.yml:44–46. See tests/test_validation_aggregation.py test_production_local_validation_targets. Implementation `283de21`. |
| D068 | [B22](2026-12-15-b22-observability.md) | Local pass inventory/production/host_vars/ai-5820-01.yml:54. See tests/test_validation_aggregation.py test_production_local_validation_targets. Implementation `283de21`. |
| D069 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_runtime/aiops.py:100–136. See tests/test_aiops.py test_undated_repeat_survives_window_and_reload and test_undated_legacy_repair_then_recurrence_across_restarts. Three legacy copies, restart, resolution and recurrence verified with temporary storage. Implementation `345bf96`. Regression file `8dfe383`. |
| D070 | [B22](2026-12-15-b22-observability.md) | Local pass roles/validation/files/aggregate_validation.py:440. See tests/test_validation_aggregation.py test_invalid_completion_time_is_not_recent. Implementation `283de21`. |
| D071 | [B22](2026-12-15-b22-observability.md) | Local pass roles/validation/files/aggregate_validation.py:436–441. See tests/test_validation_aggregation.py test_invalid_completion_time_is_not_recent. Implementation `283de21`. |
| D072 | [B22](2026-12-15-b22-observability.md) | Local pass roles/monitoring/tasks/evidence_sync.yml:5–12 and roles/monitoring/templates/sync-evidence.sh.j2:7–24. See tests/test_operations_contract.py test_rendered_evidence_sync_arguments. Local recorder confirmed literal arguments and rejection of blank inputs. Implementation `eae2042`. |
| D073 | [B22](2026-12-15-b22-observability.md) | Local pass roles/monitoring/files/write-textfile-metrics.sh:176–184,346–363. See tests/test_monitoring_textfile_metrics.py test_sensor_loss_preserves_critical_until_real_recovery, test_sensor_loss_after_muted_measurement and test_invalid_gpu_limit_uses_configured_thresholds. Implementation `46e0b40`. |
| D074 | [B22](2026-12-15-b22-observability.md) | Local pass roles/monitoring/files/write-textfile-metrics.sh:446–471. See tests/test_monitoring_textfile_metrics.py test_failed_gateway_scrape_replaces_old_samples. Implementation `46e0b40`. Updated test snapshot `fba10171`. |
| D075 | [B22](2026-12-15-b22-observability.md) | Local pass roles/monitoring/files/write-textfile-metrics.sh:364 and roles/monitoring/templates/monitoring.env.j2:7. See tests/test_monitoring_textfile_metrics.py test_disabled_notifications_preserve_temperature_metrics and test_sensor_loss_after_muted_measurement. Implementation `46e0b40`. |
| D076 | [B22](2026-12-15-b22-observability.md) | Local pass roles/validation/files/aggregate_validation.py:464–480. See tests/test_validation_aggregation.py test_gpu_stack_distribution_identity. Implementation `283de21`. |
| D452 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_runtime/telemetry.py:535–542,713–714. See tests/test_client_telemetry_api.py test_telemetry_matches_strict_health[stale] and test_stopped_worker_withholds_recent_engine_stats. Implementation `345bf96`. Regression file `b56cbb4`. |
| D453 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_runtime/telemetry.py:538–542. See tests/test_client_telemetry_api.py test_telemetry_matches_strict_health[drained]. Implementation `345bf96`. Regression file `b56cbb4`. |
| D454 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_runtime/telemetry.py:718,737. See tests/test_client_telemetry_api.py test_admission_total_uses_displayed_queue_depths and test_queue_totals_with_stale_and_drained_workers. Implementation `345bf96`. Regression file `b56cbb4`. |
| D455 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_runtime/telemetry.py:634–645 and orchestrator_runtime/health.py:30–32,310,669. See tests/test_client_telemetry_api.py test_engine_freshness_matches_health and test_stopped_worker_withholds_recent_engine_stats. Implementation `345bf96`. Regression file `b56cbb4`. Additional regression and fix `test_engine_freshness_before_first_sample` at `58a95ff4`. |
| D456 | [B22](2026-12-15-b22-observability.md) | Local pass observability/tools/build_dashboards.py:101. See tests/test_observability_as_code.py test_workers_healthy_has_idle_value. Implementation `09503df`. |
| D457 | [B22](2026-12-15-b22-observability.md) | Local pass observability/prometheus/rules/aihost.rules.yml:88. See tests/test_observability_as_code.py test_promtool_unit_tests_for_every_rule_pass and test_deployed_host_rules_and_worker_units. Implementation `09503df`. |
| D458 | [B22](2026-12-15-b22-observability.md) | Local pass observability/prometheus/rules/aihost.rules.yml:156. See tests/test_observability_as_code.py test_promtool_unit_tests_for_every_rule_pass and test_deployed_host_rules_and_worker_units. Implementation `09503df`. |
| D459 | [B22](2026-12-15-b22-observability.md) | Local pass observability/prometheus/rules/aihost.rules.yml:142–143. See tests/test_observability_as_code.py test_promtool_unit_tests_for_every_rule_pass and test_deployed_host_rules_and_worker_units. Implementation `09503df`. |
| D460 | [B22](2026-12-15-b22-observability.md) | Local pass observability/prometheus/prometheus.example.yml:15–29. See tests/test_observability_as_code.py test_energy_scrapes_share_host_identity and test_example_scrapes_produce_energy_per_token. Implementation `09503df`. Energy-per-token regression updated in `2afcb734`. |
| D461 | [B22](2026-12-15-b22-observability.md) | Local pass roles/observability/templates/vmalert-recording-rules.yml.j2:188–196. See tests/test_observability_as_code.py test_worker_down_fires_for_current_inventory_only. Implementation `09503df`. |
| D462 | [B22](2026-12-15-b22-observability.md) | Local pass roles/observability/files/notify-outages.py:11–51. See tests/test_observability_as_code.py test_gateway_outage_notifications_without_gateway and test_outage_notifier_provisioned_before_gateway_access. Implementation `09503df`. Journal labels fixed in `6401c2a`, `test_outage_journal_labels_are_extracted_at_source`. Synthetic firing and resolution received by installed Loki in `833fd56`. Live controlled gateway outage produced VMAlert pending then notifier FIRING/RESOLVED journal/state transitions 17 Dec 2026; outage-time firing covered by recorded installed-notifier tests. |
| D463 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_runtime/aiops.py:137–158. See tests/test_aiops.py test_resolution_and_rotation. Implementation `345bf96`. Regression file `8dfe383`. |
| D464 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_runtime/aiops.py:39–54 and orchestrator_gateway/asgi.py:226. See tests/test_aiops.py test_receiver. Implementation `345bf96`. Regression file `8dfe383`. |
| D465 | [B22](2026-12-15-b22-observability.md) | Local pass scripts/aiops-rca:53–69. See tests/test_aiops.py test_rca_uses_incident_host_for_evidence. Implementation `8dfe383`. |
| D466 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_runtime/aiops.py:89–99,120–136. See tests/test_aiops.py test_late_failure_is_resolved_history_once and test_delayed_trace_does_not_replace_an_active_cause. Implementation `345bf96`. Regression file `8dfe383`. |
| D467 | [B22](2026-12-15-b22-observability.md) | Local pass scripts/aiops-rca:24–33 and orchestrator_runtime/failures.py:26–39. See tests/test_aiops.py test_rca_counts_terminal_http_errors_across_rotation[rotation]. Implementation `345bf96`, `8dfe383`. Regression file `8dfe383`. Live nonzero terminal HTTP error accounting across trace rotation and installed RCA query passed 17 Dec 2026. |
| D468 | [B22](2026-12-15-b22-observability.md) | Local pass orchestrator_gateway/asgi_limits.py:118–134. See tests/test_aiops.py test_rca_counts_terminal_http_errors_across_rotation[recovered-provider]. Implementation `345bf96`. Regression file `8dfe383`. Live nonzero terminal HTTP error accounting across trace rotation and installed RCA query passed 17 Dec 2026. |
| D469 | [B22](2026-12-15-b22-observability.md) | Local pass scripts/aihost-status:64–65,95–99. See tests/test_gateway_ops.py test_digest_draining_despite_available_workers and test_status_rejects_draining_endpoint_despite_http_success. Implementation `8dfe383`. Regression file `148b3d6`. |
| D470 | [B22](2026-12-15-b22-observability.md) | Local pass scripts/aihost-status:103–107. See tests/test_gateway_ops.py test_digest_prioritizes_old_active_incidents. Implementation `8dfe383`. Regression file `148b3d6`. |
| D471 | [B22](2026-12-15-b22-observability.md) | Local pass scripts/aihost-status:68–83,165–169. See tests/test_gateway_ops.py test_digest_preserves_health_on_metrics_failure. Implementation `8dfe383`. Regression file `148b3d6`. |
| D472 | [B22](2026-12-15-b22-observability.md) | Local pass scripts/aihost-status:109–118. See tests/test_gateway_ops.py test_digest_missing_history_differs_from_idle and test_digest_unusable_history. Implementation `8dfe383`. Regression file `148b3d6`. Updated test snapshot `35d39a1e`. |
| D007 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass orchestrator_runtime/watchdog.py:121–130. Baseline alerted without draining. A successful drain now precedes the single alert. See tests/test_worker_watchdog.py `test_restart_limit_retries_failed_drain_before_single_alert`. Implementation `345bf96`. Regression file `519cd33`. |
| D008 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass orchestrator_runtime/health.py:627, scripts/worker_watchdog.py:150–161. Baseline readmitted without fresh idle and ready signals. Missing and invalid samples now preserve drain. See tests/test_worker_watchdog.py `test_draining_requires_fresh_idle_and_ready`, `test_partial_engine_readings_cannot_readmit_drained_worker`, `test_invalid_stall_sample_cannot_readmit_worker`. Implementation `345bf96`, `519cd33`. Regression file `519cd33`. |
| D010 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/worker_watchdog.py:190. Baseline made 12 attempts for two workers in one pass. Each worker now gets one attempt per pass with matching evidence. See tests/test_worker_watchdog.py `test_failed_drain_waits_for_next_pass_without_starving_other_workers`. Implementation `519cd33`. Additional regression and fix `test_drain_exception_preserves_peer_attempt_and_evidence` at `2e84eca0`. |
| D011 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/worker_watchdog.py:245–255. Baseline returned zero after cycle errors. Single runs now exit 1 on cycle or evidence failure. Continuous mode retries. See tests/test_worker_watchdog.py `test_once_exit_reflects_cycle_completion`, `test_once_fails_when_cycle_cannot_append_evidence`, `test_continuous_watchdog_retries_after_cycle_error`. Implementation `519cd33`. Additional regression and fix `test_drain_exception_preserves_peer_attempt_and_evidence` at `2e84eca0`. |
| D220 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass orchestrator_runtime/aiops.py:113–119. See tests/test_aiops.py test_delayed_firing_cannot_reverse_resolution. Implementation `345bf96`. Regression file `8dfe383`. Recorded-scope notification evidence accepted 17 Dec 2026 (local tests plus live/installed path checks; not all variants live-exercised). |
| D221 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/aiops-loop:72–77. See tests/test_aiops.py test_changed_cause_requires_new_report_and_action[manual]. Implementation `8dfe383`. Recorded-scope notification evidence accepted 17 Dec 2026 (local tests plus live/installed path checks; not all variants live-exercised). |
| D222 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/aiops-loop:103–117. See tests/test_aiops.py test_changed_cause_requires_new_report_and_action[cooldown]. Implementation `8dfe383`. Recorded-scope notification evidence accepted 17 Dec 2026 (local tests plus live/installed path checks; not all variants live-exercised). |
| D223 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/aiops-rca:46–48. See tests/test_aiops.py test_health_503_evidence_only_for_health and test_recovery_requires_current_worker_failure. Implementation `8dfe383`. Recorded-scope notification evidence accepted 17 Dec 2026 (local tests plus live/installed path checks; not all variants live-exercised). |
| D224 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass orchestrator_runtime/remediation.py:56–87. See tests/test_aiops.py test_truncated_reservation_tail_after_expiry and test_busy_controller_and_truncated_audit. Implementation `345bf96`. Regression file `8dfe383`. Recorded-scope notification evidence accepted 17 Dec 2026 (local tests plus live/installed path checks; not all variants live-exercised). |
| D225 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/aiops-loop:76–77,124–132. See tests/test_aiops.py test_retry_dispatch_after_unsuccessful_action[unconfirmed] and test_failed_push_does_not_block_confirmed_retry. Implementation `8dfe383`. Recorded-scope notification evidence accepted 17 Dec 2026 (local tests plus live/installed path checks; not all variants live-exercised). |
| D226 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass orchestrator_runtime/remediation.py:92–97. See tests/test_aiops.py test_busy_cli_preserves_remediation_budget. Policy `345bf96`, CLI integration `8dfe383` (scripts/aiops-remediate:76). Regression file `8dfe383`. Recorded-scope notification evidence accepted 17 Dec 2026 (local tests plus live/installed path checks; not all variants live-exercised). |
| D473 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/aiops-loop:120–132,171–172. See tests/test_aiops.py test_triage_failures_notify_and_remain_retryable. Implementation `8dfe383`. Live aihost-loop rca_failed notification/retry and journal marker passed 17 Dec 2026. |
| D474 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/aiops-loop:124–132. See tests/test_aiops.py test_retry_dispatch_after_unsuccessful_action and test_failure_notification_retry_does_not_close_incident. Implementation `8dfe383`. Recorded-scope notification evidence accepted 17 Dec 2026 (local tests plus live/installed path checks; not all variants live-exercised). |
| D475 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/aiops-remediate:59–66. See tests/test_aiops.py test_changed_cause_requires_new_report_and_action and test_dispatch_rejects_device_change_with_identical_action. Implementation `8dfe383`. Recorded-scope notification evidence accepted 17 Dec 2026 (local tests plus live/installed path checks; not all variants live-exercised). |
| D476 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/aiops-loop:101–132. See tests/test_aiops.py test_triage_failures_notify_and_remain_retryable[rca_failed]. Implementation `8dfe383`. Live aihost-loop rca_failed notification/retry and journal marker passed 17 Dec 2026. |
| D480 | [B23](2026-12-15-b23-watchdog-incidents.md) | Local pass scripts/synthetic-canary:134–157. See tests/test_aiops.py test_canary_replays_unacknowledged_firing_before_recovery. Implementation `8dfe383`. Additional regression and fix `test_canary_recovers_interrupted_first_write` at `25e7f1d3`. Recorded-scope notification evidence accepted 17 Dec 2026 (local tests plus live/installed path checks; not all variants live-exercised). |

### MS-S1 scheduled generation failure on 15 December 2026

The 14:34:52 UTC reconciliation failed at tasks/reliability_validate.yml:10. Gateway evidence at 14:38:44–49 showed thinking enabled with a 256-token cap followed by length and output_limit. A replay succeeded with 15 tokens, so a passing retry alone cannot establish reliability. The MS-S1 alias enables reasoning by default (inventory/production/host_vars/ai-ms-s1-max-01.yml:221–232). Follow the remote gateway canary at roles/qualification_canary/files/canary.py:37–40 for the bounded Loom health request only. Keep cache disabled, the original cap, model match, positive usage and complete output checks.

XERJ ahb09recovery729 located the earlier probe at watchdog.py:108. The new request contract failed on MS-S1 before the change at roles/inference_health/files/watchdog.py:127–135. All 40 cases in tests/test_reliability_health.py passed after the change, including unchanged T5820 requests. A bounded remote TLS replay returned HTTP 200 with the expected model, stop, nonempty content and two completion tokens.

The scoped controller publication of 7deb67f passed 11 tasks with four changes. MS-S1 reconciliation and the two-host watchdog both resolved to that release with matching watchdog bytes. Both timers were active. The installed tasks/reliability_validate.yml passed a fresh authenticated generation check on MS-S1 with four successful tasks and no changes. The earlier failed full reconciliation remains distinct from this gate replay. No worker or gateway restart was requested.

### D005 and D159 baseline replay through f1956c02

Register lines 27 and 23 identify the same commit-addressed branch at
`6133646:tests/test_gateway_release_identity.py:39`. D005 is canonical.
D159 shares all six cases. The verifier itself is a CI check and requires
no host rollout. Independent review remains pending.

Use an isolated directory as the working directory with the repository
virtual environment on PATH. Extract the test file and
`roles/orchestrator_gateway/files/gateway-artifact.py` from each revision
at their repository paths. For the baseline only, append a newline,
`import shutil` and lines 82–120 of the test file at `f1956c02`.
The first attempt omitted that fixture import and is excluded.

- `pytest tests/test_gateway_release_identity.py -q --tb=short -k commit_identity_checks_shipped_files`
  on `6133646` reproduced six GATEWAY_CODE NameErrors on the unchanged
  commit control. The same selection at `cacfbb1` passed all six cases,
  including modified modules and locks hidden from ordinary Git diffs.
- In the full checkout at `f1956c02`,
  `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short -k 'commit_identity_checks_shipped_files or release_id_names_a_commit'`
  passed all eight cases, including both inventory artifact digests.

### D157 and D158 verification at d3fd2cb8

D157 used the current test at tests/test_gateway_release_identity.py:123 in
an isolated tree. Selecting `-k production_lock` against the production lock
at 6133646 failed for absent cryptography, cffi and pycparser. The same test
passed at 345bf96. The installed authentication evidence is in the B01
specification lines 109–123. Hosted job 152813267601 subsequently passed its
production-only RS256 step at f1956c02.

D158 followed tests/test_gateway_release_identity.py:317–402 using the nine
selected role tasks, the production lock and three synthetic modules.
Both installed helpers matched the source SHA-256
`dd792c89976c32aee546de083bc644a1cf3a85ba98d5f66588cc0591be27a3b6`.
The temporary play used root group ownership, removed service notifications
and redirected all destinations into fresh remote temporary directories.
After the first four tasks, source existed without either RELEASE_ID or
ARTIFACT.json. Starting again under the same identity sealed the release.
A third pass changed nothing. Altering one module produced a nonzero
preflight with content conflicts and the seal checksum remained unchanged.
Both cleanup tasks succeeded. This exercises the interruption boundary
without terminating a live deployment or activating the synthetic release.

- `.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/d158.bnEgew25/playbooks/replay.yml --limit ai-5820-01,ai-ms-s1-max-01` passed 45 tasks per host, eight changed, zero failures or skips. Temporary controller log and generator were stored alongside playbooks in that scratch directory.
- `.venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short -k 'production_lock or gateway_staging or verification_precede_publication'` passed three checks.

Independent review remains open for both IDs.

### D156 Docker 29 follow-up

At f51ab664, test_docker_29_cleanup_requires_exact_container_name failed
on the lowercase absence response at tests/integration/baseline_container_harness.py:92.
After scoping case-insensitivity to the diagnostic prefix,
`.venv/bin/pytest tests/test_ci_harness_images.py -q --tb=short` passed seven tests.
A Docker 29.10.2 replay created a stopped ubuntu:24.04 container with
pull disabled and no network. Directing the child CLI to an absent socket
raised HarnessError and left the original ID intact. Restoring the normal
socket and retrying cleanup removed that ID and set cleaned. Repeating
cleanup succeeded. The daemon and other containers were unchanged.

### B02 paired replay at 24db6472

Each isolated directory contained tests/test_evidence_continuity.py from
24db6472 at its root, an empty orchestrator_runtime/__init__.py and
orchestrator_runtime/evidence.py from the indicated revision. The repository
venv ran `python -m pytest test_evidence_continuity.py -q --tb=short` in each.
At 6133646 ten failed and two blocked-writer read controls passed.
At 345bf96 and 24db6472 all twelve passed. The two fixed modules have
the installed SHA-256 recorded in the B02 specification.

- D027, D268 and D384 failed byte separation at line 19.
- D269 and D384 failed separation or raised UnicodeDecodeError on a torn tail
  in the two cases at line 25.
- D270 and D383 exposed stale heads after directory sync failure at lines
  39 and 125, including both handoff variants. The higher-limit reopen
  at line 152 also failed the sealed-byte check.
- D271 and D386 failed chain verification across threads and processes
  at lines 66 and 85.
- D385 omitted chain_genesis from the retry stream at line 100.

Independent review remains open.

### B23 installed gauge verification at 24db6472

The controller snapshot publication alone left the timer's service bound
to the previous MS-S1 snapshot. After reconciliation released the lock,
playbooks/reconcile-controller.yml with localhost limit, worker_watchdog tag,
both inference hosts and the explicit shared release directory passed six
tasks with two changed. The loaded watchdog working directory matched the
reconciliation directory and watchdog.py matched source byte for byte.
The timer was active and the legacy worker watchdog stayed disabled.
The snapshot interpreter replayed MetricsRegistry output for three worker
IDs at 0, 119 and 120 seconds. Only the last met the stall threshold.
A second series for that worker suppressed its evidence while preserving
the other readings. No live worker failure was induced.

### B03 gateway restore replay through e3cb5cdf

Each temporary tree contained the selected revision of
evaluations/qualify_gateway_restore.py, evaluations/backup_gateway_state.py
and orchestrator_runtime/evidence.py with empty package initializers.
Copy tests/test_gateway_restore_qualification.py from e3cb5cdf to each
tree's root and run the repository venv's
`python -m pytest test_gateway_restore_qualification.py -q --tb=short`.

| Revision | Failed | Passed | Observed result |
| --- | ---: | ---: | --- |
| 6133646 | 29 | 8 | Original restore, chain, state and inventory regressions |
| 345bf96 | 5 | 32 | Retention accepted Boolean counts, float sizes, unknown schema and two duplicate-key cases |
| 97fc2021 | 0 | 37 | Both restore and retention reject each ambiguous inventory |
| e3cb5cdf | 0 | 37 | Current replay |

Two failures masked later assertions in the original tree. For a second
baseline-only pass, omit original test lines 140–142 and 197–198 from the
temporary copy and add `-k 'probe_rotation or relocated_legacy'`. Both
remaining checks failed independently. All fixed runs used the intact file.

- D272 failed the single-record increment at the original restore line 144
  during rotation. D277 separately emitted counts 1,1,1,1,4 instead of
  1,2,3,4,4 (test lines 129–145).
- D273 and D387 lost complete unterminated records or rejected a large
  complete record (lines 116 and 297). D274 accepted nine malformed drain
  states (line 169).
- D275 and D389 returned success under optimized Python with a false head
  or count (line 149). D390 accepted a false predecessor head (line 207).
- D276 and D391 rejected the relocated second backup. D388 separately
  accepted restoration after deletion of a legacy attachment and its
  inventory entry (lines 185–205).

The replay used synthetic files. Controller retention, Vault restoration
and independent review require separate evidence.

### B03 controller retention replay through b0d26538

Use the isolated B03 restore layout with tests/test_gateway_backup.py from
b0d26538. On 6133646, the initial-retention fixture substituted local
`tar -C <fixture> -cf - .` for SSH at Popen because transfer_snapshot
did not yet exist. No controller or remote production storage participated.

`python -m pytest test_gateway_backup.py -q --tb=short -k 'manifest_must_cover_payload or damage_blocks_pruning or controller_initial_retention or cleanup_failure_preserves_primary_error'`
reproduced seven failures on 6133646.

- D015/D279/D393 accepted omitted evidence, omitted gateway state and empty
  inventories (line 79). D278/D392 allowed pruning with a damaged newer
  snapshot in the four-copy fixture (line 96).
- D280 rejected the MS-S1 path. D396 reported seven retained copies after
  publishing only one T5820 snapshot (line 105).
- D394 surfaced the cleanup timeout instead of the source failure (line 124).
- D395 was tested separately on a temporary baseline copy. Shortening only
  the archive communicate timeout from 180 to 0.2 seconds and delaying the
  local tar producer by 0.6 seconds still produced success in 0.631 seconds.
  The corrected transfer test at line 142 expects TimeoutExpired for a
  three-second silent producer with the same 0.2-second budget.

`python -m pytest test_gateway_backup.py -q --tb=short` passed 32 cases
each on 345bf96 and b0d26538, including the timestamp tie at line 265.
The working directory of aihost-gateway-backup.service resolved to 24db6472.
Both controller scripts, evidence.py and the test file matched b0d26538
byte for byte. In that directory the repository venv ran
`python -B -m pytest tests/test_gateway_backup.py -q --tb=short -p no:cacheprovider`
with 32 passes. This exercised installed source with synthetic snapshots
and simulated SSH. Independent review remains open.

### B03 and B04 Vault exporter comparison through 56b698f5

Copy tests/test_vault_snapshot_backup.py from 56b698f5 alongside each
revision's roles/vault_snapshot_backup in an isolated tree. For 6133646
only, insert `def export_snapshot(snapshot: bytes, passphrase_path: Path) -> None:`
before line 69 of the exporter to call the existing post-download body
directly. The test bypasses AppRole authentication. The original body
and its checks remain unchanged. Run the repository venv's
`python -m pytest tests/test_vault_snapshot_backup.py -q --tb=short`.

| Revision | Failed | Passed |
| --- | ---: | ---: |
| 6133646 | 16 | 3 |
| d644d6b3 | 4 | 15 |
| ac5f19fc | 4 | 15 |
| aa5eb617 | 0 | 19 |
| 56b698f5 | 0 | 19 |

D036/D218/D281 reproduced destination reuse on failed second retrieval
(line 70). D283 failed the custom credential directory (line 99).
D217/D282 accepted invalid content at lines 92, 118, 130 and 142.
The remaining four failures at ac5f19fc accepted duplicate fields,
nonfinite values, overflow and UTF-16 metadata.

The installed /usr/local/sbin/vault-encrypted-raft-backup.py matched
source SHA-256 487330e82912fa3b3055aee47890df897496fc41fa0b7af8f406f551e3e280ca.
A separate source replay used real GPG with a disposable passphrase,
synthetic archives, temporary staging and in-memory SMB operations.
A verified first download succeeded. Removing the last 25 ciphertext
bytes on the next download failed without a success receipt. The first
object remained byte-identical and staging directories were removed.
This does not exercise custody or clean-VM restoration under
docs/security/issue-4-vault-gap-and-design.md:111–123.

### B04 D292 and D293 gateway interruption replay at 78a4c9d2

On ai-5820-01 and ai-ms-s1-max-01 the temporary Ansible play
/tmp/b04kill.rqfzZwXW/check.yml transferred playbooks/files/rotate_clients.py
and verified its SHA-256 before import. Only CLIENTS and REGISTRY paths
were redirected to disposable state. A child running main received SIGKILL
after the first token replacement and directory sync, both for a fresh
selection and when adding workload to a pending monitoring rotation.
The parent verified the signal, subset refusal, premature completion
refusal and rejection of the previous receipt where present. A full retry
reacquired the lock, preserved the published bytes and completed. Registry
mode was 0640 and repeating B made no changes or new receipt. Each host
reported five successful tasks including cleanup and zero failures.
This exercises real host file operations with synthetic credentials.
Live gateway reload and Grafana credential delivery were outside the replay.

### B05 installed promotion interruption replay at 39cab3f5

Both controller service WorkingDirectory values resolved to the same
snapshot.release-hme8vjli at 24db6472. Direct comparison matched
roles/reconcile_controller/files/deployment_fence.py, lease_condition.py
and tests/test_reliability_fence.py against 39cab3f5. From that snapshot
`PYTHONDONTWRITEBYTECODE=1 .venv/bin/pytest tests/test_reliability_fence.py -q --tb=short -p no:cacheprovider`
passed all 44 tests twice, including the legacy cancellation cases.

XERJ ahfix6133646lease402 located Deployment at baseline line 45.
The installed promotion sequence at deployment_fence.py:186–215 was
exercised with `.venv/bin/python -B /tmp/b05kill.SvySIzFS/replay.py`.
In a disposable directory, the child received SIGKILL immediately after
unlinking either the override or the lease. The parent verified signal
termination and the surviving journal and new golden pins, removed the
fixture runtime directory and opened a fresh Deployment. Check restored
the original golden pins or absence and the candidate override. Scheduled
selection matched the candidate. Manual retry committed it and removed
the journal, override and lease. All eight combinations of two host schemas,
two interruption points and two initial golden states passed on both runs.
These were repeated runs on one controller, with simulated runtime loss.
No physical reboot, production lease change or independent review occurred.

### D517 partial cleanup deployment at 2ed43cc0

The scoped Ansible play /tmp/b06deploy.YNTT3vE1/install.yml checked
accepted inventory release IDs, absence of pending and retired journals,
active gateway units and unchanged GPU and Loom service PIDs before and
after installing the helper with backup enabled. Both gateways passed
six tasks with one change each and returned idle. Both helper hashes
changed from a7598272f8bff6e9939f4f19b1f04998c58d67e97964ad32f402f0bb8c708434
to 2e4e7d41642857111aee8a9820f8630820e0bae6637df8a8f83ba66cafb6eed9.

The controller play passed 19 tasks with seven changes. Both reconciliation
units and the watchdog resolved to 2ed43cc0 with byte-identical helpers
and active timers. All 51 tests in tests/test_gateway_activation_journal.py
passed in the checkout and again in the installed controller snapshot.
Failures were simulated in disposable journals. No live rollback or
gateway restart was triggered.

### B07 installed SQLite ownership acceptance at 9d63eea8

The previous accepted releases on both hosts ended in
02dccd55956bacfb86e9eaeb857c5df825a741f2158522a7a1747d807f8852da.
The orchestrator-tagged inference play ran on MS-S1 then T5820.
It reported 104 and 109 successful tasks respectively, each with 16
changes and no failures, unreachable hosts or rescues. Health checks
passed. On each host the active release directory, accepted receipt and
recomputed gateway artifact digest matched the inventory release ending
in c55f2f75d0a111ae3c2e2a6c55c9013ab495e2de2cec8f6bbdf164dc1acfd19f.
No activation journal was pending. Both services were active with zero
error-priority or more severe entries among the last 50 journal records.
Loom, llama GPU0 and Strata GPU1 retained their service PIDs.

The temporary guard.yml and probe.yml in /tmp/b07release.XaCe8LvI
verified the installed release and ran tests/test_responses_endpoint.py
with -W error using each release venv, temporary test dependencies and
synthetic gateway requests. Both passed all 107 cases without warnings.
MS-S1 gateway PID 3487642 and T5820 gateway PID 676756 stayed unchanged
during the tests. The warning failures reported at 255d86c4 did not recur.

The controller installation passed 19 tasks with seven changes.
Both reconciliation services and the watchdog resolved to 9d63eea8,
with matching state.py and both host variable files. All three timers
were active. This verifies local deployment independently of hosted CI.

### Duplicate trigger checks through 5612a016

- D046 and D402 (register lines 567 and 201) both delete a maximum lease
  after a one-second rollback. In separate temporary directories, reserve
  at 100 with ttl 7200 and check at 99. At 6133646 the check returned allow,
  deleted the file and admitted scheduled execution. At 5612a016 it
  returned skip, rejected scheduled execution, preserved identical lease
  bytes and allowed expiry at 7300. See deployment_fence.py:117–130.
  `.venv/bin/pytest tests/test_reliability_fence.py -q --tb=short`
  passed 44 cases including tests/test_reliability_fence.py:251–256.
- D159 and D005 (register lines 23 and 27) use the same undefined name in
  the same commit branch. The six-case replay above at f1956c02 already
  establishes this mapping.
- D398 and D098 (register lines 191 and 173) differ in severity but share
  the same false retry condition at 6133646 in
  roles/reconcile_controller/tasks/main.yml:46–56. An unchanged checkout
  and existing executable skip bootstrap regardless of prior failure.
  tests/test_reconcile_reload_gates.py:191–207,241–260 creates that
  executable before failing and checks four bootstrap calls over two
  revisions with same-revision retries. This is a source comparison
  using prior test evidence. Only the lease replay ran again here.

These checks establish trigger equivalence. Independent acceptance and
production deployment verification remain separate.

### Test reference audit through 95aa8646

All 517 IDs matched their register batches and specification links.
The 17 duplicate rows shared named tests with their canonical rows.
After updating D047, D396, D407 and D408, all 783 links to 537 distinct
test functions matched a Python syntax tree from a cited commit that
changed the corresponding test file. The audit resolved 111 distinct
seven-character revisions in HEAD history. The comparison covers test
functions only. Fixture behavior, implementation attribution, command
results, reviewer decisions and installed behavior require separate evidence.

### D394–D396 implementation replay at 4688b7ee

Export evaluations/backup_gateway_state.py, evaluations/qualify_gateway_restore.py,
orchestrator_runtime, orchestrator_gateway and orchestrator_contract separately
from d644d6b3 and its child 345bf96. Run the same controller main entry point
in fresh processes with temporary roots, simulated SSH commands and a local
tar subprocess. The release fixture uses the T5820 prefix. These local checks
exercise the original inline transfer as well as its replacement.

| ID | Stimulus | d644d6b3 | 345bf96 |
| --- | --- | --- | --- |
| D394 | Fail snapshot with source unavailable, then time out remote cleanup | Cleanup timeout masked the failure and left one pending directory | Original diagnostic surfaced and no pending directory remained Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D395 | Replace archive producer with a child sleeping one second. Scale the transfer timer and original communicate deadline to 100 ms | Empty archive error after 1.03 s | TimeoutExpired after 0.10 s and no pending directory Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D396 | Publish one real snapshot with default keep=7 | Reported seven retained | Reported one retained Timer-fired scheduled backup receipt passed 17 Dec 2026. |

The corresponding regression cases start at tests/test_gateway_backup.py:128,
146 and 109. At 4688b7ee, `.venv/bin/pytest tests/test_gateway_backup.py -q --tb=short`
passed 45 cases. D396 concerns the count on first publication. The later
per-appliance retention change at f419d70c is separate. No installed backup
or production connection was used. Independent review remains open.

### Restore continuity attribution through a694a14c

Use the same tests/test_gateway_restore_qualification.py from a694a14c
in isolated exports of evaluations/qualify_gateway_restore.py,
orchestrator_runtime, orchestrator_gateway and orchestrator_contract.
In both temporary test copies duplicate the fixture at line 129 as
test_anchor_only, skipping snapshot, restore and the restored count assertion
so a rotation failure cannot mask the anchor result. In the line 185 fixture
omit the second snapshot and its equality check so D276 cannot mask D388.

`python -m pytest tests/test_gateway_restore_qualification.py -q --tb=short -k 'probe_rotation or anchor_only or optimized_restore or relocated_legacy or predecessor_head'`
failed all six on d644d6b3 and passed all six on its child 345bf96.

| ID | Test line at a694a14c | Parent failure | Fixed behavior |
| --- | --- | --- | --- |
| D272 | 129 | Valid rotation failed the single additional record assertion | Accepted linked genesis and probe, four records total Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D277 | 129, isolated anchor variant | Counts 1,1,1,1,4 | Counts 1,2,3,4,4 across reopen Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D275 | 149 | Optimized Python exited zero for a bad head | Nonzero exit with continuity diagnostic Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D389 | 149 | Optimized Python exited zero for count 99 | Nonzero exit with continuity diagnostic Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D388 | 185 | Restore accepted removal of the attachment from disk and inventory | Attachment error Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D390 | 207 | Verification accepted a forged predecessor head after rehashing the active chain | Verification rejected the mismatch Timer-fired scheduled backup receipt passed 17 Dec 2026. |

The unmodified checkout passed all 42 cases with
`.venv/bin/pytest tests/test_gateway_restore_qualification.py -q --tb=short`.
These are local results. Installed acceptance and independent review remain open.

### D281–D283 exporter replay through 3d76e3f6

Export roles/vault_snapshot_backup from 83b9e1b9 and d644d6b3 into
separate directories. Use tests/test_vault_snapshot_backup.py from
3d76e3f6 with simulated Vault and SMB. Exclude the early helper-based
attempt because the parent lacks export_snapshot. In temporary copies
route the seven invalid data cases at line 93 through export_response(data)
to exercise main on both revisions. Assert len(data) > 1024 for each.
The missing state case originally passed the old size check's rejection
path, so add a hex ID from 2048 random bytes to the otherwise unchanged
metadata before calculating its checksum to exercise the larger archive.

`python -m pytest tests/test_vault_snapshot_backup.py -q --tb=short -k 'interrupted_same_second or reject_invalid_snapshot or environment_matches'`
gave nine failures and one pass on the parent and ten passes on d644d6b3.

- D281 (line 180) left one remote key after an interrupted second upload.
  The fix preserved the first object and used a separate key for the partial upload.
- D282 (line 93) accepted JSON, bad digest, bad size, missing checksums,
  absent metadata, absent state and truncated gzip. The fix rejected all
  seven before encryption or upload.
- D283 (line 100) passed the default path control but ignored the custom
  directory. After correction both renders matched all four destinations
  at roles/vault_snapshot_backup/tasks/main.yml:39,48,59,70.

The unchanged checkout passed 21 tests with
`.venv/bin/pytest tests/test_vault_snapshot_backup.py -q --tb=short`.
This replay used no real credentials or NAS. Independent review and
installed restore acceptance remain open.

### D292 and D293 rotation replay through edde621f

Use temporary monitoring credentials and a matching registry with fchown
stubbed. Stage A then B in separate fixtures for each scenario. For D292,
simulate the unconditional pending file removal from the old playbook
after A observes pending work. On later revisions call complete_reload
with A's receipt. Retry B. For D293 replay A after B and compare both
the token bytes and B's receipt. At 5ed07cad B reported no change with
no pending reload in the first fixture and A replaced B in the second.
At a07afe22, 380df075, 78a4c9d2 and edde621f both fixtures preserved B.

Use the edde621f test file against each rotation helper after 5ed07cad.
`python -m pytest tests/test_ops_dr.py -q --tb=short -k 'rotation_completion_rechecks_partial_successor or rotation_reserves_scope_before_first_token'`
exposed two further D292 failures at a07afe22. Completion acknowledged
a changed marker and a reduced selection could proceed after interruption.
380df075 fixed the first case (tests/test_ops_dr.py:515). The second
remained red until 78a4c9d2 (line 595). Both passed at edde621f.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_ops_dr.py -q --tb=short`
passed all 20 cases locally. No production rotation or reload was performed.

### Vault initialization replay through 786cc1c0

Export roles/vault_post_init/files and playbooks/vault-post-init.yml
from 70a92acb and 5ed07cad separately. Copy tests/test_vault_post_init.py
from 786cc1c0 into both exports. Use mocked Vault responses, simulated
CLI invocation and temporary private directories.

`python -m pytest tests/test_vault_post_init.py -q --tb=short -k 'ambiguous_health or blank_recovery or recovery_publication_syncs or existing_records or missing_seed or converge_unseals'`
produced five failures and one passing control on 70a92acb. All six
passed on 5ed07cad. The focused replay excludes an unrelated mock setup
failure from a wider selection because the parent lacks sync_directory.

| ID | Test line | Parent failure | Corrected outcome |
| --- | --- | --- | --- |
| D284 | 443 | Missing initialized field invoked the init CLI mock | All ambiguous health fixtures stopped before CLI invocation Disposable local Vault initialization/post-init drill passed 17 Dec 2026. |
| D285 | 452 | Empty share accepted | Blank share or token rejected before publication Disposable local Vault initialization/post-init drill passed 17 Dec 2026. |
| D286 | 538 | Three file syncs without directory syncs | Each file sync followed by directory sync after publication Installed-script fsync/resume replay passed 17 Dec 2026 (no production Vault process involved); D397 live timer lock-skip contention passed separately. |
| D287 | 303,310 | Existing records required an absent gateway_client seed | Existing records required no writes. Absent records still required seed material on both revisions Disposable local Vault initialization/post-init drill passed 17 Dec 2026. |
| D288 | 253 | Successful unseal reported unchanged | Unseal counted once and repeat convergence reported unchanged Disposable local Vault initialization/post-init drill passed 17 Dec 2026. |

`.venv/bin/pytest tests/test_vault_post_init.py -q --tb=short` passed
all 27 tests at 786cc1c0. This checks sync ordering without simulating
power loss. Production recovery and independent review remain open.

### D289–D291 migration replay through c35f9ead

Export roles/vault_platform_credentials and the T5820 host variables
from cacfbb1a and 6b2a7241. Run the c35f9ead test file in each export.
`python -m pytest tests/test_vault_platform_credentials.py -q --tb=short -k 'production_worker_roster or rollback_uses or rollback_replace or rollback_detects or migration_rechecks or migration_cleanup or migration_interruption'`
failed 12 cases on the parent and passed all 12 on the fix.

- D289. Direct rendering before adding stopped fixtures showed only
  worker1 on 8002. The fix also rendered Strata worker2 on 8001.
- D290. Rollback requested the proposed owner and group. Four restart
  drift variants falsely reported restoration and three forward drift
  variants returned success. The corrected helper rejected each drift.
- D291. Failed rollback publication and interrupted staging left temporary
  files. Cleanup also removed a reused staging name. The fix passed all
  three filesystem checks.

The separate mixed migration finding in B04 used simulated service
restarts. Installed verification and independent review remain pending.

### D294 export retry attribution through 9256a445

Use playbooks/vault-post-init.yml and roles/vault_snapshot_backup/tasks/main.yml
from 8843e893 and ac5f19fc separately. In both temporary copies of
tests/test_ops_dr.py:323–415 from 9256a445, select the verification task
by either its old or new register name. Leave the role conditions and
the caller's unrelated snapshot_verification.changed=false unchanged.
Use the repository virtual environment on PATH and local synthetic roles.

`python -m pytest tests/test_ops_dr.py -q --tb=short -k post_init_workload_interruption`
failed at 8843e893 because no export file existed after retry. At ac5f19fc
the same handoff survived workload interruption, failed export, successful
retry and unchanged convergence. The installed copies matched the original
files with mode 0400. One simulated export succeeded across the two final runs.

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_ops_dr.py -q --tb=short`
passed all 20 tests in the unchanged checkout. The local fixture replaces
systemd with a command and omits root ownership. This replay establishes
retry behavior locally. It does not exercise interruption on the live controller.

### D219 retention replay through 0c56fd75

Export scripts/aihost-backup separately at 5ed07cad and a07afe22 with
tests/test_ops_dr.py from 0c56fd75. Run
`python -m pytest tests/test_ops_dr.py -q --tb=short -k 'backup_clock_regression or backup_retention or backup_directory_sync'`.
All four failed on the parent. The new archive lost its retention slot,
unrelated timestamp lookalikes were removed, directory sync failure was
never triggered and an archive-shaped key disappeared. All four passed
on a07afe22 and at 0c56fd75. The script was identical at both revisions.

Additional local recovery check using a temporary mode 0600 key named
aihost-20000101T000000000000Z.tar.gz.enc in the archive directory.
Generate reports/index with successive values 1 through 9, invoking
scripts/aihost-backup after each write. Rename the first eight outputs
to dates 99990101 through 99990108 with time 000000000000Z before the
next invocation. Leave the ninth at its actual timestamp. Decrypt every
remaining archive using OpenSSL AES-256-CBC with PBKDF2 and the original
key file. Reading reports/index from each gzip tar returned exactly
2 through 9 once each. This checks retained content under a simulated
clock rollback using temporary data. Independent review remains open.

### D097, D098, D397, D398 and D399 publication replay through 06b22e79

Use a temporary local repository with three commits A, B and C. Keep
Cargo version 1.2.3 throughout. Record the source revision in a tracked
file, the successful bootstrap revision in .venv/ready and the build
revision in a comment in the generated version-reporting shell script.
Ignore both build directories. At a07afe22 run the seven Ansible tasks
starting at roles/reconcile_controller/tasks/main.yml:35 on localhost
without async or polling. Never install units. At 06b22e79 run
roles/reconcile_controller/files/prepare_snapshot.py:87–137 with the
same build fixtures and a temporary public CA.

| Operation | Old active source / bootstrap / build | Current active source / bootstrap / build |
| --- | --- | --- |
| Publish A | A / A / A | A / A / A |
| Fail B bootstrap after creating launcher | B / A / A | A / A / A |
| Retry B successfully | B / A / A | B / B / B |
| Fail C build before replacing binary | C / C / A | B / B / B |
| Retry C successfully | C / C / A | C / C / C |

Both old failures exited 2. Both old retries exited 0 despite stale
artifacts. The current publisher retained the prior physical path on
failure, then switched on retry. A second invocation for each successful
revision returned changed=false with the same physical path.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_reconcile_reload_gates.py -q --tb=short`
passed 26 cases including both variants at tests/test_reconcile_reload_gates.py:191–292.
The active path was inspected after each step. No live timer or concurrent
reader was started. Installed acceptance and independent review remain open.

### D100–D103 execution evidence replay through ad938944

Export scripts, schemas and tests/fixtures/schemas at 004a1374 and
7857cc09 separately with tests/test_finalize_evidence.py from ad938944.
`python -m pytest tests/test_finalize_evidence.py -q --tb=short -k 'execution_metadata_must or successful_recap_for_another or refinalization_uses_current'`
failed all three on the parent and passed all three on 7857cc09.
The parent certified another host's recap (D100, line 845), accepted
missing execution status and absent or different limits (D101 and D103,
line 826) and returned success after the log changed to failed=1
(D102, line 856). The later interrupted loop case is recorded separately
in B05. This replay used temporary evidence directories only.

### D096, D099, D400 and D401 controller replay through 18c28742

Use temporary exports of scripts, schemas and roles/reconcile_controller
with the test_run_wrapper.py fake tools and test_reconcile_reload_gates.py
from 18c28742. Render the secondary service for ai-ms-s1-max-01 and pass
its candidate state root to the simulated reconcile.yml runner. Supply
a clean Git status, a 40-character pin and a successful peer recap with
ok=2. The initial empty-output stub caused an unrelated finalization error
and was excluded. Each cell reports exit code and playbook invocation.

| Secondary invocation | a07afe22 | 004a1374 | 18c28742 |
| --- | --- | --- | --- |
| Primary journal deploying | 75, no | 0, yes | 0, yes |
| Peer journal deploying | 0, yes | 75, no | 75, no |
| No journal, different clean HEAD | 0, yes | 65, no | 65, no |

The original role assertion accepted two identical peer names on localhost.
At 004a1374 the same input exited 2 on uniqueness. The original lock
preflight returned 255 at simulated activation. The fixed local play
prepared the included peer's private directory and converged on repeat.
A real temporary Git commit change also failed the primary precondition.
Git blame identifies 004a1374 for both the runner comparison and the
pre-recovery check. The later 7857cc09 changed execution evidence.

With the virtual environment first on PATH,
`.venv/bin/pytest tests/test_reconcile_reload_gates.py -q --tb=short -k 'runner_rejects_clean or primary_rejects_wrong or secondary_timer_lock or controller_target_validation or extra_unit_uses_fleet'`
passed five cases at 18c28742. The first three selections failed on
a07afe22 and passed on 004a1374. No live unit or timer was activated.

### D403 and D404 lease recovery replay through f68df3e7

Export roles/reconcile_controller/files and tasks/reliability_fence.yml
with the f68df3e7 test file. Run
`python -m pytest tests/test_reliability_fence.py -q --tb=short -k 'promotion_failure_preserves or interrupted_promotion_recovers or failed_preflight_releases or overlapping_preflight or cancelled_legacy_renewal'`.
At 7857cc09 all eight promotion cases and both explicit-time cancellation
cases failed. Exclude the two newer live-clock API cases at that revision.
At 036f8e35 those ten passed but both cancelled legacy renewal clock
steps failed. At 63a62a4e all twelve passed. The subsequent mixed-version
renewal fix has separate evidence in B05. Installed recovery remains open.

### B06 D514–D517 activation recovery replay at 07f8c74c

Use tests/test_gateway_activation_journal.py from 07f8c74c with each
revision of roles/orchestrator_gateway/files/gateway-activation.py in
a temporary tree. Run
`python -m pytest tests/test_gateway_activation_journal.py -q --tb=short -k 'first_install or async_same_release or delayed_restore or malformed_history'`.
All 11 selected cases failed at 6133646f and passed at e196fbe.
The full journal file passed all 51 cases at 07f8c74c.

- D514 (lines 302–330) reported a completed stop while active and lost
  the timeout journal. The fixed helper waits for inactivity and retains
  pending state on timeout.
- D515 (lines 333–354) reported restoration before the invocation changed.
  Replay verifies a single restart and eventual recovery after timeout.
- D516 (lines 358–379) accepted both content and permission drift.
  Both cases now require baseline repair before recovery completes.
- D517 (lines 383–392) failed on truncated, null, array and deeply nested
  history. Recovery now replaces each with the pending transaction receipt.
  The selector also matched two impossible stopped_first_install receipts.

These runs simulate service transitions. Installed acceptance and independent
review remain separate.

### B06 health races and D517 receipt recovery through 8549892f

Repeat the preceding temporary-tree procedure with the 8549892f test file
and `-k 'rechecks_after_health or partial_receipt or nonfinite_receipt or commit_replay or duplicate_receipt or partial_terminal'`.

| Helper | Passed / 20 | Observed change |
| --- | --- | --- |
| 6133646f | 0 | Premature terminal responses, missed exceptions and failed cleanup recovery |
| e196fbe | 7 | Five health and manifest checks (lines 448–497) and two pending receipt checks (394–412) passed |
| 918f3468 | 16 | Seven incomplete commit receipts and two duplicate status cases (510–546) also passed |
| 2ed43cc0 | 20 | Fresh instances recovered accepted and restored receipts after SystemExit and OSError during deletion (551–579) |
| 8549892f | 20 | All selected cases still passed |

The helper and test file are unchanged between 2ed43cc0 and 8549892f.
The checkout helper SHA-256 matches the recorded 2ed43cc0 deployment
digest above. This comparison does not establish current host state.

### B07 Responses history and compaction replay at a3061b53

Export orchestrator_contract, orchestrator_gateway and orchestrator_runtime
together at each revision. Copy tests/test_responses_endpoint.py from
a3061b53 into the export and run
`python -m pytest tests/test_responses_endpoint.py -q --tb=short -k 'locked_history or history_io or tier_activity or chained_instructions_do or single_turn_cannot or compaction_requires or compact_retains'`.
At 6133646f ten failed and two passed. Two additional TestClient portal
teardown errors are excluded from the defect count. All twelve passed at
345bf96a. The complete endpoint file passed 107 tests at a3061b53.

- D248/D316/D317/D371 (tests 354–411). Both response modes failed on
  the DELETE during history lookup at 6133646f orchestrator_runtime/state.py:52.
  Both instrumented reads ran on the event loop. These failures precede
  the save, so they do not independently reproduce a save-only failure.
  Fixed runs exercised failed writes, completed delivery and store=false.
- D318 (413–424). Tier activity left expired response rows on the baseline.
- D249 (426–436). The baseline replay began with the user turn instead
  of the new system instructions.
- D250/D251 (440–448 and 600–608). Single turns with matched or orphaned
  results and single turns following system or developer preambles all
  returned 200 before the fix. All four now return 400 before dispatch.
  Multi-turn orphan rejection and valid tool-turn retention (336) passed
  on both revisions and serve as controls.

### D248 and D317 isolated save failure

Using the preceding 6133646f export with the updated endpoint tests, run
`python -m pytest tests/test_responses_endpoint.py -q --tb=short -k busy_save`.
Both test_busy_save_after_completion_without_history variants reached
ResponseStore.put after the provider call and raised database is locked.
At 565d1161 with the new tests all 109 endpoint cases passed. Both new
cases observed SQLITE_BUSY and received completed text with store=false.
The stream ended with exactly one response.completed event.

### B07 session tier replay through afc6e02c

Export orchestrator_contract, orchestrator_gateway, orchestrator_runtime
and inventory/production/host_vars/ai-5820-01.yml from each revision.
Use tests/test_orchestrator_runtime.py from afc6e02c and run
`python -m pytest tests/test_orchestrator_runtime.py -q --tb=short -k 'session_tier or auto_tier_write or unavailable_tier or auto_explicit_session'`.
At 6133646f ten failed and one passed. At 345bf96a and afc6e02c all
eleven passed with temporary SQLite databases and local adapters.

- D252/D369. The writer-held case (1295–1316) and child process (1615–1649)
  both failed on the read-side DELETE at orchestrator_runtime/state.py:52.
  The fixed child saw the committed deep tier throughout the competing
  write and successfully upgraded to loom after rollback.
- D253/D370. The injected write error (1319–1338) propagated from
  orchestrator_runtime/runtime.py:1661 on the baseline. Both fixed
  runs returned the answer after one adapter call and one attempted write.
  The closed database (1341) and five malformed tier cases (1491) also
  failed before the fix and passed afterward.
- D254. Without contention, a second session with the same prompt wrongly
  selected deep at baseline. Both fixed runs routed it to minicpm5 and
  retained deep for the original session after a prompt edit. The separate
  client isolation case (1503) passed on all three revisions.

### B07 drain persistence and shadow dispatch through 91d28a87

Export orchestrator_contract, orchestrator_gateway and orchestrator_runtime
at each revision. Copy tests/{fake_llama,test_gateway_platform,test_orchestrator_runtime}.py
from 91d28a87 into tests. Run
`python -m pytest tests/test_gateway_platform.py -q --tb=short -k 'overlapping_drain or two_concurrent_worker or shadow_granted or repeated_shadow or malformed_shadow or shadow_replan'`.
Using local fake workers, 12 cases failed and one passed at 6133646f.
All 13 passed at both 345bf96a and 91d28a87.

- D298 (816–847, 892). Forcing the older save to finish late lost the
  persisted drain at restart. The ordinary concurrent two-worker case
  passed even on the baseline in this run.
- D299 (851–873, 1359–1394). The baseline sent 4072 tokens to a worker
  with a 512-token context. After a capacity change it also exceeded
  the remaining 480 tokens and dispatched despite drain or shutdown
  during prompt counting. Both fixed runs respected all three boundaries.
- D300 (851–873, 1240–1261, 1314). A timeout and five malformed output
  cases each left the baseline limit at two. Repeated timeouts raised
  the limit to three. Both fixed runs reduced it to one and kept the
  primary request successful.

### B08 tiered quota replay through bc182c07

Export orchestrator_contract, orchestrator_gateway and orchestrator_runtime
at each revision. Use tests/test_tiered_quotas.py and
tests/test_orchestrator_runtime.py from bc182c07. Run
`python -m pytest tests/test_tiered_quotas.py -q --tb=short -k 'alias_and_pool or tier_refill or completion_utc or save_retries or quota_saves or same_pool_retry or full_minute'`.
All 13 cases failed at 6133646f and passed at 345bf96a and bc182c07.

- D019/D341/D441/D500 and D020/D342/D442 (145–161, 253–271).
  The baseline limited the first one-RPM call and the same-pool retry.
  Removing the global limit exposed a separate charge of 16 tokens to
  engineering/w instead of the requested alias.
- D021/D343/D443/D501 and D344/D444 (166–185, 512–529).
  Both fresh tiers rejected the replenished credit at line 183.
  Restored tiers failed during the initial burst at line 178.
  Model and pool failed after a full minute of fractional refills.
  The global control failed earlier at line 521 and therefore provides
  no baseline evidence about fractional replenishment.
- D445/D504 (188–206). The new UTC day contained zero of seven tokens.
- D022/D345/D446/D503 (209–216). Ordinary retry recovered zero of five
  tokens after the missing parent directory became available.
- D502 (219–250). Overlapping saves persisted five total tokens while
  memory held twelve. Both fixed runs matched the reopened ledger to
  the complete in-memory record.

### B08 D260–D263 qualification replay

Use the preceding export procedure with tests/test_qualification_correctness.py
from this change in place of the tiered quota file. Run
`python -m pytest tests/test_qualification_correctness.py -q --tb=short -k 'pool_admission or alias_budget or full_minute or ordinary_quota'`.
All eight failed at 6133646f and passed at 345bf96a. The complete
qualification file passed 31 cases on 88926ff2 with the expanded tests.

- D260 (176). The baseline rejected the first call. Fixed runs dispatched
  once and denied the second call.
- D261 (188). The baseline dispatched twice without restart and dispatched
  again after restart. Fixed runs preserved the 17-token alias and pool
  balances with no second dispatch in either case.
- D262 (233). Both tiers failed with and without intervening checks.
  Fixed runs dispatched exactly three times at 0, 60 and 120 seconds.
- D263 (255). The previous file survived a failed replacement. Ordinary
  retry restored zero tokens on the baseline and all 17 after the fix.

### B08 D346–D350 administrative and in-place reload through 47e6a8f2

Export orchestrator_contract, orchestrator_gateway and orchestrator_runtime
at each revision. Copy tests/test_enterprise_phase4.py and
tests/test_orchestrator_runtime.py from 47e6a8f2 into tests. Run
`python -m pytest tests/test_enterprise_phase4.py -q --tb=short -k 'reload or invalid_registry or route_failure or bad_client_record'`.
At 6133646f 29 failed and three passed. At 345bf96a and 47e6a8f2 all
32 passed. These tests use local registries and in-memory adapters.

- D346/D349 (351–361, 413–419, 431–474). Malformed JSON changed the
  baseline router and a missing file raised no error. The invalid route,
  18 invalid client records and three malformed registry structures also
  failed. Both fixed revisions retained the existing configuration.
- D347 (364–373). Baseline usage fell from 73 to zero. Fixed revisions
  retained all 73 tokens and updated the existing handler registry.
- D348 (376–382, 422–428). The baseline returned weight 1.0 for both
  retained weight 9 and explicit weight 7. Both fixed revisions kept
  the latency sample and applied the expected weight.
- D350 (385–410). Both an existing cache entry and an answer completing
  across reload returned stale lead output on the baseline. Fixed runs
  fetched aux after reload and reused it on the subsequent request.
- Explicit empty clients, JWT-only configuration and empty allowlists
  with a zero context limit passed on all revisions. Signal delivery
  requires a separate replay.

### B08 D505–D509 administrative and signal replay through 5df4180b

Use the preceding export procedure with tests/test_resilience_reload_egress.py
in place of the enterprise test file. Both test files come from 5df4180b.
Run `python -m pytest tests/test_resilience_reload_egress.py -q --tb=short -k 'admin_reload or sighup_during'`.
All six failed at 6133646f and passed at 345bf96a and 5df4180b.
The full checkout file passed all 14 tests.

- D505 (199–210). Reload reduced 28 tokens to the 11 already saved.
  Both fixed revisions retained and persisted all 28.
- D506 (213–229). Admission after reload erased the 17 in-flight tokens.
  Both fixed runs kept 17 against engineering/w1 and its original lead pool.
- D507/D509 (233–244). The baseline switched to deep despite malformed
  JSON and accepted a missing file. Both fixed runs rejected both inputs
  and retained lead, registry identity and cache namespace.
- D508 (247–253). The baseline reset weight 9 to 2. Fixed runs kept
  weight 9 and the 45 ms latency measurement.

The subprocess (296–355) sent itself SIGHUP during inference and ran
reload on its main thread. The baseline reached the new route but failed
the weight check before checking usage. Both fixed runs retained the
measurement and recovered 45 tokens from disk (11 saved, 17 pending,
17 in flight). The listener and provider were local test doubles.
No production process received a signal.

### B09 shutdown and selection replay on 5a76656b with expanded tests

Export orchestrator_contract, orchestrator_gateway and orchestrator_runtime
at each revision with tests/test_orchestrator_runtime.py and the updated
tests/test_worker_watchdog.py. Run
`python -m pytest tests/test_worker_watchdog.py -q --tb=short -k 'duplicate_ids or shutdown_during_planning or selection_evidence_failure or shutdown_after_selection or primary_replan'`.
All nine failed at 6133646f and passed at 345bf96a and 5a76656b.
The final checkout watchdog file passed 54 cases.

- D009/D338/D426 (295–329, 721–750). The baseline lost the remaining
  active call after either queue timeout or peer completion. With both
  providers blocked it signalled one of two cancellation events. Fixed
  runs signalled both before release and cleared both counters afterward.
- D267/D302 (332–356, 392–406). Shutdown during planning or after
  selection allowed one baseline dispatch. Fixed runs returned 503
  with zero adapter calls.
- D301/D336/D425 (359–382). Selection evidence failure left one slot
  and one tracked request on the baseline. Fixed runs cleared both,
  preserved the adaptive limit and allowed retry.
- The three replan cases at 612–651 never reached the injected change
  on the baseline. Fixed runs dispatched only the stable case. The
  baseline cannot establish behavior after a replan that never ran.

### B09 drain publication and recovery at 42f676a

Export orchestrator_contract, orchestrator_gateway and orchestrator_runtime
with the updated tests/test_tiered_quotas.py and tests/test_orchestrator_runtime.py.
Run `python -m pytest tests/test_tiered_quotas.py -q --tb=short -k drain`.
At 6133646f 15 failed and one passed. At 01236aee only the two new
duplicate-key cases failed. All 53 checkout tests in this file passed
after the fix.

- D023/D264/D421/D512 (291–338). Both HTTP implementations returned
  200 on failed drain and undrain publication. Fixed runs returned 503,
  preserved the previous bytes and recovered after retry and restart.
- D265/D423/D513 (347–415). Baseline concurrent writers lost one drain,
  stale shutdown dropped another and a stale pending change undid a
  child process undrain. The unrelated pending change case passed before
  and after. Fixed runs reopened the expected worker sets.
- D266/D422 (381–389). The baseline failed startup validation checks
  for truncated, unreadable and malformed state. Fixed runs rejected all.
- D422/D512 follow-up (532–547). Repeated drained or worker keys produced
  false success at 01236aee. Both now preserve the file, keep the worker
  locally drained, return 503 and reject restart. Both inventory pins and
  release directories match the new gateway digest. Deployment pending.

### B09 streaming cancellation replay on 72805571 with expanded tests

Export orchestrator_contract, orchestrator_gateway and orchestrator_runtime
with tests/test_orchestrator_runtime.py and the updated streaming test file.
Run `python -m pytest tests/test_streaming_backpressure.py -q --tb=short -k 'stream_selection_failure or stream_start_cancellation or unsupported_stream_keeps or stream_cancellation_is_terminal or cancelled_streams_do_not_earn'`.
All ten failed at 6133646f and passed at 345bf96a and 72805571.
All 47 checkout streaming tests passed.

- D236/D238 (156–178). Selection evidence failure leaked the only slot.
  Unsupported streaming halved capacity from eight to four. Fixed runs
  freed both reservations and preserved the unsupported worker's limit.
- D237/D239 (182–230, 433–447). Baseline partial returns and late frames
  reported success. Timeout, disconnect and provider exceptions reported
  blocked. Explicit cancellation lost the stream flag. Fixed runs checked
  worker and model attribution, timing, cancellation evidence and output
  suppression, including cancellation at stream start.
- D339 (test_cancelled_streams_do_not_earn_capacity). Five explicit
  cancellations raised the baseline limit from two to three. Both fixed
  runs held it at two with zero outstanding calls and raised it to three
  after five subsequent successes.

### B09 D295–D297 watchdog replay and ownership race at 9c768d0

Hold the tests and gateway modules at 669b3a22 and vary only
roles/inference_health/files. Run
`python -m pytest tests/test_reliability_health.py -q --tb=short -k 'watchdog_defers or readmit_rejects or missing_observation or incomplete_drain or readmit_requires or invalid_drain_receipt or stale_readmission or watchdog_drain_receipt'`.
At 6133646f 22 failed and the stale-to-fresh tick passed. All 23 passed
at 07d33ae0 and 669b3a22. Coverage includes busy drain responses and
health proofs, older or ambiguous timestamps, missing workers and
incomplete ownership observations.

The new replacement_drain case failed separately at 669b3a22.
A simulated HTTPS transport replaced the drain after the health check
and passed the actual request header to the runtime. The fixed watchdog
received a conflict, preserved pending recovery, then retired the stale
record without releasing the replacement drain. All 51 checkout cases
passed. Controller rollout and installed verification remain pending.

### B09 provider and queue replay through 2dd2361f with updated ordering control

Export orchestrator_contract, orchestrator_gateway and orchestrator_runtime
with tests/fake_llama.py, tests/test_orchestrator_runtime.py and the updated
tests/test_gateway_platform.py. Run
`python -m pytest tests/test_gateway_platform.py -q --tb=short -k 'provider_send_enforces or provider_rechecks_budget or provider_close_error or waiting_request_rechecks or disjoint_waiter or priority_then'`.
Eight failed and three passed at 6133646f. All eleven passed at
345bf96a and 2dd2361f.

- D303/D304 (980, 1000, 1335). The baseline accepted a pre-cancelled
  request and a 60 ms response against a 20 ms deadline. Cancellation
  and deadline expiry during connection construction also went unnoticed.
  Close errors masked both terminal outcomes. Fixed runs prevented
  dispatch on pre-send cancellation or expiry and retained terminal
  exceptions. Active requests and ordinary close errors passed throughout.
- D337 (929). The baseline completed on a worker marked unhealthy while
  waiting. Fixed runs sent no requests to that worker.
- D340 (265, 955). The baseline timed out despite an eligible idle worker.
  Both fixed runs used the idle worker. All three revisions passed the
  synchronized competing-ticket control, including same-client FIFO.

### B09 D423–D424 drain and queue replay at 711fba2

Export orchestrator_contract, orchestrator_gateway and orchestrator_runtime
with tests/test_orchestrator_runtime.py and tests/test_gateway_fast_admission.py
from d8d12657. Run
`python -m pytest tests/test_gateway_fast_admission.py -q --tb=short -k 'fast_drain or fast_idle or full_queue or ticket_expires or ticket_on_wake'`.
At 6133646f 23 failed and two passed. At 345bf96a and d8d12657 all 25 passed.

- D423 (207–251). Delaying drain publication left lead drained on restart
  despite an active in-memory worker. Fixed runs serialized undrain and
  reopened the same empty drain set.
- D424 (256–289, 387–423, 566–597). The baseline rejected eligible idle
  workers and mishandled expired waiters. Fixed runs honored competing
  priority, fair share and arrival order.
- D424 follow-up. Both new one_slot_per_waiter cases failed on d8d12657
  with a full queue despite two free slots. Both now grant surplus capacity
  while preserving the first waiter's preferred worker. All 59 tests in
  the checkout file passed. Both release pins and directories matched the
  computed artifact digest. Production rollout and concurrency checks remain open.

### B09 D427 validation cancellation at 3dbd509

Running `python -m pytest tests/test_gateway_failover.py -q --tb=short -W error -k capacity_recovery`
failed all nine cases at 6133646f. At 345bf96a and 41555ad1 seven passed.
Cancellation during validation returned success and raised capacity to three
or reported rejection at two. Both verdicts now return cancellation at two.
The next successful call restores capacity. All 42 cases passed without the
filter in the checkout. Both inventory release directories and IDs matched
the computed digest. Deployment and independent review remain open.

### B09 D266 and D267 isolated gateway platform replay

With checkout fixtures and each revision's runtime, contract and gateway,
`timeout 30 python -m pytest tests/test_gateway_platform.py -q --tb=short -W error -k 'truncated_drain or drain_restart or shutdown_while_counting or shutdown_during_planning'`
failed all four at 6133646f and passed all four at 345bf96a and f9ca0184.

- D266 (tests/test_gateway_platform.py:882–913). The original test stopped
  at an acknowledged failed write. The independent restart dispatched once
  and returned ok on truncated JSON at baseline. Both fixed revisions
  rejected startup and dispatched once only after recovery with {}.
- D267 (tests/test_gateway_platform.py:933–944,1101–1116). Baseline
  planning allowed a provider request after shutdown. Both fixed revisions
  tracked planning as busy, refused dispatch and released all reservations.

These runs used a loopback provider. Installed acceptance and review remain open.

### B10 D244–D247 Responses replay through b83f1c46

Isolated exports of orchestrator_contract, orchestrator_runtime and
orchestrator_gateway used the b83f1c46 endpoint tests and worker fixture.
Strict warning handling stopped collection at tests/test_responses_endpoint.py:8
on all three revisions. Retaining the Starlette TestClient deprecation as a
visible warning, run the following with the checkout virtual environment.

```sh
timeout 30 python -m pytest tests/test_responses_endpoint.py -q --tb=short -W error -W default::starlette.exceptions.StarletteDeprecationWarning -k 'runtime_shutdown or partial_generation_failure or compaction_rejects_unusable or compaction_rejects_contradictory or test_compact or invalid_delta_preserves'
```

6133646f failed 28 and passed three. Both 345bf96a and b83f1c46 passed
all 31 including related compaction and continuation controls. The checkout
passed all 109 without the filter under a 60-second timeout, with one warning.

- D244 (tests/test_responses_endpoint.py:469–493,703–738). Both shutdown
  paths lost the terminal event at baseline. The runtime test now observes
  exactly one failure, partial reasoning retained and zero reservations.
- D245 (500–514,682–700). Eight unusable summaries and six contradictory
  stopped responses now yield HTTP 502 without replacement history.
- D246/D247 (469–493). Reasoning alone changed from dispatch_unknown to
  generation_started. Mixed output changed from in_progress to incomplete
  across reasoning, text and the tool call.

The in-process client and simulated providers do not establish installed
shutdown behavior. Independent review remains open.

### B10 listener, shutdown and shadow replay through db932c3e

Each isolated export used its own orchestrator_contract, orchestrator_runtime
and orchestrator_gateway with db932c3e tests/test_gateway_platform.py,
tests/fake_llama.py and tests/test_orchestrator_runtime.py. Line numbers
below refer to tests/test_gateway_platform.py.

`timeout 75 python -m pytest tests/test_gateway_platform.py -q --tb=short -W error -k 'listener_exit or sync_listener or shutdown or zero_grace or shadow'`
gave 25 failures and two passes at 6133646f. All 27 passed at both
345bf96a and db932c3e, including the shadow replan cases at 1383.

- D351/D510 (1050–1076). Each listener position exited zero at baseline.
  Both fixed exports ran cleanup once, stopped the peer and exited one.
  roles/orchestrator_gateway/templates/orchestrator-gateway.service.j2:32
  specifies Restart=on-failure. No systemd restart was exercised.
- D354 (1079–1098). The remote listener omitted the body limit at baseline.
  Both constructors now receive 2500000 bytes in the mocked sync setup.
- D352/D353/D511 (933–944, 1101–1140, 1288–1294). Baseline dispatched
  after shutdown, lost inflight accounting during validation and charging,
  and failed the zero-grace idle check after completion. Fixed exports
  refused dispatch, tracked both stages and recognized idle after return.
- D377/D378 (1155–1183). Rejected submission previously raised RuntimeError
  and streamed input yielded no comparison. Primary success now survives
  rejection and a nonstreaming replay produces comparison evidence.
- D379/D380 (1186–1204). Both changed arguments and changed finish reasons
  previously counted as identical while equivalent outputs hashed differently.
  Equality and hash checks now agree and both finish reasons are recorded.
- D381 (1264–1285, 1338–1349). Repeated timeouts raised capacity to three
  at baseline. The fixed limit was one after timeouts and in each of five
  malformed output cases. No failed replay retained a reservation.
- D382 (1207–1261). Baseline waited for admission and submitted three jobs.
  Both fixed exports avoided waiting and limited submission to two jobs,
  cancelling both at shutdown and releasing all reservations.

Installed behavior and independent review remain open.

### B10 streaming replay and callback boundary at c6e979a

With 490611b0 fixtures in isolated contract, runtime and gateway exports,
`timeout 30 python -m pytest tests/test_streaming_backpressure.py -q --tb=short -W error -W default::starlette.exceptions.StarletteDeprecationWarning -k 'cancelled_stream_never or expiry_during or full_queue or bounded_reader or budget_ends or stream_close_error or stream_response_headers'`
failed 18 and passed two at 6133646f. All 20 passed at 345bf96a and 490611b0.

- D355 (284–342). Baseline exceeded 36 reads. Fixed consumers retained
  64 ordered chunks and released blocked readers on all three exits.
- D357 (244–253). Pre-cancellation went from one POST to none.
- D356/D430/D431 (257–280,451–516,583–612). Baseline accepted late DONE
  and delivered expired content. Fixed polling rejected both at 10 and
  48 ms against 10 ms and preserved terminal outcomes through cleanup.
- D355/D430 follow-up (648–672). Both stream_start_stops cases constructed
  a reader at 490611b0. The check at orchestrator_runtime/stream_adapter.py:324
  now skips reader creation after cancellation or expiry during on_start.
  All 49 checkout tests passed without the filter with one Starlette warning.
  Both inventory IDs and release directories matched the artifact digest.
  Deployment and independent review remain open.

### B10 D428 and D429 transport handoffs at c0b21d2

Isolated exports of the contract, runtime and gateway used the expanded
tests/test_orchestrator_runtime.py with
`timeout 30 python -m pytest tests/test_orchestrator_runtime.py -q --tb=short -W error -k 'nonstream or provider_completion_budget'`.
6133646f failed 19 and passed four. Both 345bf96a and d038c3ba passed
19 including the final poll checks at 1520–1566 but failed all four
test_nonstream_stops_before_next_read cases.

The worker now rechecks its budget after POST and after headers
(orchestrator_runtime/stream_adapter.py:150–159). A cancellation or
15 ms deadline prevents the next blocking read. The acquired response
is closed on interruption and the caller closes the connection.
`timeout 60 .venv/bin/python -m pytest tests/test_orchestrator_runtime.py -q --tb=short -W error`
passed all 165 tests. Both inventory release IDs and directories matched
the artifact digest. These controlled-clock tests use mock connections.
Installed verification and independent review remain open.

### B11 D001 literal binary cleanup at 252b0c6

At 99281d73 the enabled tagged case in tests/test_gateway_release_identity.py:199–260
left a literal $HOME-shadow file behind when the expanded path named a directory.
The inspection and unlink tasks in roles/vllm_top_console/tasks/main.yml:75–99
now both disable argument expansion. Six disposable localhost Ansible runs
preserved the expanded directory marker and symlink target. Disabled runs
kept the configured files. Enabled cleanup removed the literal file and
the second run reported zero changes.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short`
passed 47 tests. Earlier host evidence predates this change. Rollout and
independent review remain open.

### B11 D012 publisher launch path at 3c96bed

At 844a92be, tests/test_worker_watchdog.py:409–473 installed the unit
under a temporary controller home containing a space. systemd-analyze
verify failed because the executable ended at the first space.
With playbooks/vllm-top-fleet.yml:41–55 quoting both arguments, verification
passed and the command retained the complete executable and CA pattern.
The second Ansible run reported zero changes and preserved the existing
directory mode and unrelated service.

`PATH="$PWD/.venv/bin:$PATH" timeout 100 .venv/bin/python -m pytest tests/test_worker_watchdog.py -q --tb=short -W error`
passed 54 cases. `.venv/bin/yamllint playbooks/vllm-top-fleet.yml` passed.
The fixture stops before activation. Deployment, live publication and
independent review remain unverified.

### B11 D030 forced handler ordering at 642f86d

At b3fdd8af the added assertion in tests/test_response_cache.py:257
observed reload followed by restart despite a failed reload under
`--force-handlers`. roles/hrx_loom/handlers/main.yml:2–13 now records
the reload result and suppresses that restart. The local fixture retained
the unit marker, retried reload and restart once and then converged.
Dependency-only changes still restarted once without a reload.

`PATH="$PWD/.venv/bin:$PATH" timeout 160 .venv/bin/python -m pytest tests/test_response_cache.py -q --tb=short -W error`
passed all 32 tests. yamllint and offline ansible-lint passed on the
handler file. The fixture simulated pip and service operations. Live
deployment, worker readiness and independent review remain open.

### B11 D037–D039 local replay and direct readiness at 735c366

At 4a257ef6 all three worker_probe_http_status variants in
tests/test_single_host_qualification.py:341–384 sent absolute proxy URLs
when http_proxy pointed at the loopback fixture. Both curl branches in
roles/inference_service/tasks/main.yml:219–225 now bypass proxy settings.
The fixture saw only /v1/models with the intended authentication and
rejected HTTP 302 even when the response contained the expected model.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_single_host_qualification.py -q --tb=short -W error`
passed all 62 cases. D037 (95–168) retained credential restart intent
on interruption and converged after cleanup. D039 (411–442) preserved
the unit file on simulated inspection and stop failures and removed it
after success. yamllint and offline ansible-lint passed for the role task
file. No production worker or service manager was exercised. Deployment
and independent review remain open.

### B11 D160–D162 Strata replay at 67b36e9

At b9dd153a, with a local HTTP proxy enabled for the stale-model case,
the probe accepted the proxy's matching ID. With the proxy enabled for
all cases the original probe also missed the worker redirect. The direct
curl request at roles/strata_worker/tasks/instance.yml:187 now passes
only the matching HTTP 200 response in tests/test_strata_worker_contract.py:179–226.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_strata_worker_contract.py -q --tb=short -W error`
passed all eight tests. D160 dispatch exclusions (32–61), D161 interrupted
transition and failed drain (108–176), and D162 delay calculations (75–83)
passed locally. Seven intervals of 129 seconds cover the configured 900
seconds. This verifies the schedule without a live startup. yamllint and
offline ansible-lint passed on the task file. Deployment, installed timing
and independent review remain open.

### B11 D163–D167 and D416–D420 worker replay at fdd6377

At 0eaf2944 the health probe accepted HTTP 204, HTTP 302 and a proxy
success for a worker returning HTTP 503. The loopback test at
tests/test_worker_drain_contract.py:521–568 uses real curl and substitutes
systemctl and runuser. roles/llama_cpp_container/tasks/start_worker.yml:157–190
now requires direct HTTP 200 before marker removal when health checks are
enabled. An inactive unit still returns 42.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_worker_drain_contract.py -q --tb=short -W error`
passed all 32 cases including required drain credentials, conditional
readmission, interrupted key and unit updates, retirement failure,
GPU lending, idle checks and slot persistence. yamllint and offline
ansible-lint passed on the task file. Production deployment, installed
verification and independent review remain open.

### B12 D043 and D405 recap integrity at d794abc

At 1d50d418 duplicate baseline rows for one host allowed a simulated
deployment to finish successfully. Duplicate rows, inconsistent counters
and an oversized integer produced six failures including subtests.
evaluations/engx/candidate_recovery.py:132–158 now tracks all hosts per
recap and bounds decimal counters to 19 digits before conversion.
tests/test_candidate_recovery_transaction.py:231–261 and 284–304 verify
exit 4 with only baseline execution, reset at the next recap and rejection
of malformed counters.

With the virtual environment on PATH, `timeout 100 .venv/bin/python -m pytest tests/test_candidate_recovery_transaction.py -q --tb=short -W error -k 'recap or production or predeployment or controller_requires or no_matching_hosts or direct_runner or appliance_guard'`
passed 11 tests and 34 subtests including D047 and D048. The unfiltered
180-second run exited 124 after 21 progress dots without a summary.
Collection confirmed wrapper_death was last. A separate 105-second run
with `-k wrapper_death` passed in 21.29 seconds. These local fixtures
do not verify controller deployment or live restoration. Independent
review remains open.

### B12 D150–D153 observer verification at 1c9e148

At 1b56cec9 the second of three simulated samples returned nonzero from
systemctl show but included ActiveState=active. The observer declared
recovery at that point. evaluations/engx/gateway_breakpoint_observe.py:161–218
now discards failed unit output, records unit_error and avoids attributing
root cgroup statistics to an unknown service. Failed timer queries no
longer publish active from partial stdout.

`.venv/bin/python -m pytest tests/test_gateway_breakpoint_observer.py -q --tb=short -W error`
passed 15 cases. tests/test_gateway_breakpoint_observer.py:67–256 covers
release identity, typed idle counters, observation deadlines and unavailable
journal evidence. Lines 259 onward verify interrupted streaks and timer
failures using simulated commands and clocks. Deployment, live recovery
and independent review remain open.

### B12 D192–D196 lifecycle validation provenance at 3ac6864

At 771286f8 both inherited_validation cases in tests/test_lifecycle_workflows.py:167–169
returned zero and wrote upgrade-transition.json despite the fixture's
failing validation. An extra variable supplied a prior zero return code.
playbooks/upgrade.yml:199–204 now rejects pre-existing results before
receipt inspection and component dispatch. Both local tagged runs stopped
at that assertion and produced no receipt.

`PATH="$PWD/.venv/bin:$PATH" timeout 200 .venv/bin/python -m pytest tests/test_lifecycle_workflows.py -q --tb=short -W error`
passed all 35 tests covering registry authorization, tagged validation,
component dispatch and completion evidence. yamllint and offline
ansible-lint passed for playbooks/upgrade.yml. The fixture substitutes
validation results and does not perform a live upgrade or rollback.
Controller rollout and independent review remain open.

### B12 D408–D412 restoration replay at 35bf47e

At 33af38bd both test_conflicting_gateway_evidence cases at
tests/test_candidate_restore_contract.py:362–378 printed production success
despite contradictory model or drain state fields. The decoder at
evaluations/engx/verify_production_gateway.py:9–13,29 rejects repeated
keys at any depth. Both cases passed on replay with no receipt.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_candidate_restore_contract.py -q --tb=short -W error`
passed 21 tests including registration counts, release checks, replaced model
coverage, identity and drain validation with simulated services and HTTP.
Live recovery and independent review remain outstanding.

### B12 D413–D415 candidate rollback replay at 8fb9d47

At 333dd729 test_invalid_lender_fails_before_any_role dispatched both
fixture roles for a GPU 1 lender and GPU 0 candidate. Their files caused
three subsequent subtest failures. The mismatch now runs last.
playbooks/candidate.yml:49–53 checks GPU identity for deployment only.
All five invalid lender subtests passed on replay.

`PATH="$PWD/.venv/bin:$PATH" timeout 240 .venv/bin/python -m pytest tests/test_candidate_failure_execution.py -q --tb=short -W error`
passed 15 tests and 15 subtests in 226.11s. Local role doubles checked
gateway counts through rescue, inventory profiles and retired unit names,
and retained unit files for failed stops or missing or active status
(tests/test_candidate_failure_execution.py:110–172,199–217).
No live swap. Controller rollout and independent review remain open.

### B13 D032–D035 storage and Netplan replay at ee808b1

At ae7025a9 tests/test_storage_contract.py:322–336 accepted two conflicting
volume groups for one device when the expected row came first. The check
in roles/storage/tasks/lvm.yml:79–87 now requires one matching row.
The focused unique_membership case passed after the change.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_storage_contract.py -q --tb=short -W error`
passed 15 tests covering mount identity, size and reserve arithmetic,
tag propagation and staged Netplan retry using local fixtures. YAML lint
passed. Managed-host acceptance and independent review remain open.

### B13 D077–D078 hardware aggregation replay at 0211e77

At 8827ee27 tests/test_validation_aggregation.py:813–824 reproduced
three false passes with a contradictory expected_device_count or a float
in expected_count or device_count. roles/validation/files/aggregate_validation.py:325–340
now validates every supplied count. All four focused cases passed.

`PATH="$PWD/.venv/bin:$PATH" timeout 240 .venv/bin/python -m pytest tests/test_validation_aggregation.py -q --tb=short -W error`
passed 58 tests including ROCm classifier output, ambiguous observations
and independent XPU collection with a local stub. Physical qualification,
deployment and independent review remain open.

### B13 D079–D081 identity replay at c11a362

At 9cd8644d the two pci_duplicate cases in tests/test_hardware_validation.py:352–400
incorrectly granted physical acceptance when a conflicting vendor row with
a different UUID or ordinal preceded the approved row at the same address.
Duplicate approved rows already failed the BAR check. The classifier at
roles/hardware_validation/files/classify_hardware.py:83–87,163 counts all
PCI rows before vendor filtering can hide an address collision.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_hardware_validation.py -q --tb=short -W error`
passed all 63 fixture tests including missing provenance, incomplete
ordinals and ROCm after removing a redundant counter from the ROCm helper.
Live qualification, deployment and independent review remain open.

### B13 D082–D085 hardware evidence replay at 4b976da

At c3489ebd test_firmware_source_markers granted physical acceptance for
both unavailable source markers. roles/hardware_validation/files/classify_hardware.py:191–203
now returns not_tested for these inputs. All three focused cases passed,
including the authoritative BIOS export control.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_hardware_validation.py -q --tb=short -W error`
passed 66 local tests including tests/test_hardware_validation.py:403–431
for multiple BAR sizes, approved integrated GPU link exemptions and
bound driver provenance. Live qualification, rollout and review remain open.

### B13 D086 sysctl replay at e50649d

At 424f3fd2 test_sysctl_readback_requires_exact_integer accepted empty
stdout for a zero target. roles/os_tuning/tasks/apply_memory.yml:43–44
now compares trimmed output with decimal text. The focused Jinja test
passed six cases including failed command, zero and fractional output.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_tuning_contract.py -q --tb=short -W error`
passed 46 tests including tests/test_tuning_contract.py:494–522 using
local Ansible with matched, missing and mismatched telemetry. YAML lint
passed. Managed-host rollout and independent review remain open.

### B13 D087–D089 CPU power replay at b57e992

At 34d80fc6 test_epp_requires_known_online_cpus returned accepted code 5
for a missing CPU list. roles/os_tuning/files/set_cpu_power.py:44–47
now returns 1 for missing or invalid lists in both modes. The focused
test passed including unsupported EPP on a known CPU.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_tuning_contract.py -q --tb=short -W error`
passed 47 tests. tests/test_tuning_contract.py:419–471 exercises exit
priority and online governor data and checks task ordering. The refresh
at roles/os_tuning/tasks/main.yml:151 precedes emission at line 205.
This is local ordering evidence. Live convergence, deployment and
independent review remain open.

### B13 D090–D095 tuning replay at bbd4f0c

Against the 24fa7fcb gate, test_boot_reservation_matches_capacity_check
failed its second localhost assertion because hugepages=99999 passed with
reservations disabled. roles/os_tuning/tasks/safety_gates.yml:14–20 now
checks count and both size options against the capacity-checked declaration.
All eight local Ansible cases passed with the revised gate.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_tuning_contract.py -q --tb=short -W error`
passed 48 tests covering persistent NUMA drift, CPU change reporting,
memory boundaries, kernel gate order, HugeTLB size and empty manifests.
YAML lint passed. No boot configuration changed. Installed acceptance
and independent review remain open.

### B13 D197 baseline counter replay at 7f5cbd3

At 8408a796 the shadow case at tests/test_validation_aggregation.py:545–587
returned zero despite forced second-pass changes. The supplied expression
tracked the live counter instead of preserving the first reading.
playbooks/commission.yml:163–166 rejected it on replay, leaving the
checkpoint not_tested and the fixture role state absent.

`PATH="$PWD/.venv/bin:$PATH" timeout 240 .venv/bin/python -m pytest tests/test_validation_aggregation.py -q --tb=short -W error`
passed 59 tests including normal convergence and second-pass drift with
local role doubles. YAML lint passed. Ansible warned that custom strategy
plugins are deprecated. Deployment and independent review remain open.

### B13 D198–D200 commissioning checkpoint replay at 2251ba7

At cd8d183a both test_omix_reboot_evidence_cannot_be_overridden cases
returned zero with the marker present. playbooks/commission.yml:275,296,319–321,345
rejects supplied stat evidence and uses the fresh observation directly.
Both localhost cases at tests/test_validation_aggregation.py:835–865
stopped with inference not_tested. A false reboot flag left OMIX
reboot_required and a supplied stat left OMIX not_tested.

`PATH="$PWD/.venv/bin:$PATH" timeout 240 .venv/bin/python -m pytest tests/test_validation_aggregation.py -q --tb=short -W error`
passed 61 tests including skipped and inherited runtime checks. YAML lint
passed. The Intel role was a double. No live driver installation or
reboot occurred. Deployment and independent review remain open.

### B13 D201–D203 validation replay at 15f0292

At 254fbe10 tests/test_validation_aggregation.py:866–888 exposed three
non-object check crashes and two false passes for a +00:60 offset and
a completion one nanosecond in the future. The aggregator at
roles/validation/files/aggregate_validation.py:168–170,441–455 now blocks
malformed required records and checks gateway timestamps with a T separator,
seconds, optional decimal fraction and Z or signed HH:MM offset.
All seven focused cases passed including the exact upper bound.

`PATH="$PWD/.venv/bin:$PATH" timeout 240 .venv/bin/python -m pytest tests/test_validation_aggregation.py -q --tb=short -W error`
passed all 68 tests. Deployment and independent review remain open.

### B13 D204–D207 hardware acceptance replay at e40ed49

At 254fbe10 both inherited-variable cases at tests/test_hardware_validation.py:526–561
returned zero with simulated classification. playbooks/commission.yml:415–420
now rejects either inherited variable after stale checkpoint invalidation.
Both checkpoints stayed not_tested. The fresh ROCm fixture produced pass
and platform_accepted_engines_deferred as required.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_hardware_validation.py -q --tb=short -W error`
passed 69 tests including missing provenance, duplicate UUIDs, invalid
ordinals and warning exit behavior. YAML lint passed. Local role doubles
exercise control flow only. Deployment, physical qualification and
independent review remain open.

### B13 D208–D211 PCI discovery replay at c2da97b

At 1e4bc045 the numeric display and misleading device name tests in
tests/test_hardware_inventory_rocm.py missed three display classes and
included an audio function. roles/hardware_inventory/files/collect_hardware.py:70–78
now prefers the class field. All four regressions and a label-only
compatibility control passed.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_hardware_inventory_rocm.py -q --tb=short -W error`
passed 27 tests including integrated link exemptions, later BAR sizes and
bound driver provenance. Live collection and independent review remain open.

### B13 D212 ROCm NPU identity replay at 1c78519

At b621cd27 both cpu_first and dsp_first cases in
tests/test_hardware_inventory_rocm.py:165–198 allowed physical acceptance
despite conflicting top-level agent names. The collector at
roles/hardware_inventory/files/collect_hardware.py:231–244 now retains
disputed names with unknown type. Both cases and the nested ISA control passed.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_hardware_inventory_rocm.py -q --tb=short -W error`
passed 30 tests using local fixtures. Deployment, physical NPU qualification
and independent review remain open.

### B13 D213–D216 LVM replay at 36ff993

At 4164a906 tests/test_storage_contract.py:77–105 accepted a subdirectory
bind mount on the expected kernel device. roles/storage/tasks/lvm.yml:37,144
now requires FSROOT / for the declared volume. The focused case passed
and local findmnt JSON supplied the expected fsroot key.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_storage_contract.py -q --tb=short -W error`
passed 15 tests including binary size conversion, reserve boundaries,
oversized volume preservation and VG-specific evidence selection. YAML
lint passed after shortening the diagnostic. No disks were modified.
Installed acceptance and independent review remain open.

### B14 D168–D172 SYCL replay at cb1f162

At 44d7fd8c the focused readiness tests failed 3 of 16 cases. The validator accepted extra choices, embedded choice errors and numeric overflow. roles/llama_cpp_sycl/files/validate_llama.py:21–25,80–81,99–105 rejects all three. All 16 focused cases passed after correction.

`PATH="$PWD/.venv/bin:$PATH" timeout 210 .venv/bin/python -m pytest tests/test_llama_contract.py -q --tb=short -W error` passed 31 tests including fresh installation, build stamps, activation ordering and fallback identity. Installed acceptance and independent review remain open.

### B14 D173–D179 registry replay at 39db4c1

At 8c5bdb92 test_model_pin_requires_exact_strings accepted main followed by a newline. roles/model_registry/tasks/main.yml:19–31 now requires the actual end of each pin string. A localhost Ansible replay of the assertion task accepted a valid nested artifact with zero changes.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_model_registry_contract.py -q --tb=short -W error` passed 28 tests covering URL rendering, nested staging, atomic replacement, capacity, retention, managed stamps and path/hash pairing. Independent review and applicable installed checks remain open.

### B15 D013–D014 and D233–D235 staged admission replay at e6438a56

Exported the three gateway modules and dependency lock from Git into a temporary directory with the admission tests and their fixtures. Both inventory release IDs passed `gateway-artifact.py . gateway-requirements.lock --verify-stage "$release" < ARTIFACT.json` against the controller manifest with digest `ba15705d6a2d5024814a524633ed59430476d35c13a658468955dbc6e545a526`.

From the stage with the repository virtual environment on PATH, `PYTHONPATH="$PWD" timeout 90 python -m pytest tests/test_gateway_fast_admission.py -q --tb=short -W error` passed all 59 tests. tests/test_gateway_fast_admission.py:308–380 and 429–470 exercise health loss, qualification expiry, repeated context reductions, slot accounting, allowed fallback and shadow dispatch against orchestrator_runtime/runtime.py:1204–1211,1821–1842,2895–2904. Post-test manifest verification passed. Independent review and installed acceptance remain open.

### B15 D026, D031 and D326–D332 staged replay at 25fbc0b1

Both inventory IDs matched the preceding admission digest. tests/test_smart_gateway_enterprise.py:568–727 exercised open-pool ranking, fallback dispatch, route IDs, reset isolation and recovery credit. Strict warning collection stopped at line 18 because Starlette deprecated the installed httpx TestClient fallback. With only that warning displayed normally, 46 tests passed with one warning.

```sh
PYTHONPATH="$PWD" timeout 90 python -m pytest tests/test_smart_gateway_enterprise.py -q --tb=short -W error -W 'default:Using `httpx` with `starlette.testclient` is deprecated:starlette.exceptions.StarletteDeprecationWarning'
```

For each release ID on the temporary stage, appending a comment to orchestrator_runtime/circuit_breaker.py caused both --preflight and --verify-stage to reject the content against ARTIFACT.json. Restoring the file passed --verify-stage for each ID. Independent review and installed verification remain open.

### B15 D230–D232 and D333–D335 health replay at 34899379

At 1c5ce646 both evidence failure cases in tests/test_orchestrator_observability.py:716–748 returned strict HTTP 200 after a partial observation omitted the alias. orchestrator_runtime/capacity.py:121–125 now retains the mismatch. Both regressions verify HTTP 503, no dispatch and subsequent recovery on matching identity.

`PATH="$PWD/.venv/bin:$PATH" timeout 90 .venv/bin/python -m pytest tests/test_orchestrator_observability.py -q --tb=short -W error` passed 25 cases including stale and expired workers, concurrent registry updates, drain and recovery actions. Both inventory IDs passed --verify-stage at digest `3b14e1940ba6cd554d5e9c6bcab1bd0bd5b95f9a6d865ddbeda194facf143695`. The same 25 tests passed in the exported stage with PYTHONPATH set to that directory. Post-test manifest verification passed. Earlier admission and breaker runs used the prior digest. Independent review and installed acceptance remain open.

### B15 D227–D229 and D477–D479 canary replay at 72c9138

At cb934f88 the focused HTTP regression had 3 failures and 17 passes. The canary renewed on choice errors, message errors and numeric overflow. roles/qualification_canary/files/canary.py:26–30,63–79 now rejects those responses. tests/test_ops_guards.py:92–149 checks preservation of the prior receipt, one request and connection cleanup.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_ops_guards.py -q --tb=short -W error` passed all 42 tests including peer identity changes, empty routes and scheduling. Offline fixtures only. Installed acceptance and independent review remain open.

### B16 cache and outcomes replay at 678d0829

D025, D028–029, D255–258, D319–325, D372–376 and D437–440. At ecfaafc6 the new test in tests/test_response_cache.py:511–522 retrieved a session-specific candidate from get_semantic with similarity 1.0. orchestrator_runtime/cache.py:236–242 now checks the stored key as well as the request fingerprint. The normal runtime lookup already supplied the scoped key.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_response_cache.py -q --tb=short -W error` passed 33 tests locally. Both inventory IDs passed --verify-stage for digest `a3fd8d3a07a6b4d0640ee2c5601d7b321fbbffb2cf8713aaf50831f66c241379`. The exported stage passed 32 tests with `PYTHONPATH="$PWD" timeout 90 python -m pytest tests/test_response_cache.py -q --tb=short -W error -k 'not loom_dependency_restart_notifications'`. Only the unrelated local Loom handler fixture was excluded there. Post-test manifest verification passed. Independent review and installed acceptance remain open.

### B17 D024 staged stream timing replay at 5a7256af

Both host release IDs passed --verify-stage for digest `a3fd8d3a07a6b4d0640ee2c5601d7b321fbbffb2cf8713aaf50831f66c241379`. In the exported stage with the checkout virtual environment on PATH, 53 tests passed with one Starlette TestClient deprecation warning. Post-test manifest verification passed.

```sh
PYTHONPATH="$PWD" timeout 90 python -m pytest tests/test_tiered_quotas.py -q --tb=short -W error -W 'default:Using `httpx` with `starlette.testclient` is deprecated:starlette.exceptions.StarletteDeprecationWarning'
```

tests/test_tiered_quotas.py:417–508,550–567 exercised orchestrator_gateway/asgi.py:434 and server.py:520. Both transports reported zero intervals for reset, empty and single-output streams, one eight-second interval for buffered tool publication, and two intervals totaling six seconds for three outputs under the fixture clock. The recorded average agreed with the histogram. orchestrator_runtime/runtime.py:2765–2766 consumes that average and vllm-top/src/fleet/telemetry.rs:122–123 reads the histogram sum and count. No live streaming or dashboard verification was performed. Independent review remains open.

### B17 D240, D305, D363–364, D435–436, D496 and D499 provider replay at 458a4413

At a13c0e16 all six duplicate_provider_fields cases failed. Regular and streaming decoders accepted conflicting finish reasons, tool identifiers and usage counts. orchestrator_runtime/stream_adapter.py:16–20,256,382 rejects duplicate fields before delivery. tests/test_gateway_provider_adapter_contract.py:228–365 covers terminal ordering, interleaving, identity, usage preservation and the new malformed payloads.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_gateway_provider_adapter_contract.py -q --tb=short -W error` passed 34 tests. Both release IDs passed --verify-stage at digest `a29e195573946a7e27d1f3bb21ad9babc9ba99335d044051e65825114275a26e`. All 34 passed in the exported stage and post-test manifest verification passed. The D024 timing replay used the preceding digest. Installed acceptance and independent review remain open.

### B17 D241–243, D306, D308–311, D358–362, D432–434 and D491–493 runtime replay at 2021db5b

The final unusable_call fixture against db614804 failed 4 of 13 cases. A nested duplicate key, numeric overflow, a 5000-digit integer and 10000 levels of array nesting now produce HTTP 502 with zero tool callbacks and released admission capacity. The local decoder accepted 2000 levels, so the recursion fixture uses 10000. orchestrator_runtime/runtime.py:75–103,2406–2410,2558–2568 validates arguments and handles parser limits. tests/test_orchestrator_runtime.py:1396–1399 forwards decoder keyword options through the deadline stub, repairing both decode-phase tests.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_orchestrator_runtime.py -q --tb=short -W error` passed 169 tests. Both release IDs passed --verify-stage at digest `3657b894f7b90541fd6dfd6e6cbb596f1c6cda6c40668acf03e0e28e03d87736`. All 169 passed in the exported stage and post-test manifest verification passed. Earlier transport checks used preceding digests. Installed acceptance and independent review remain open.

### B17 D307, D494–D495 and D497–D498 staged replay at c21803aa

Both host release IDs passed --verify-stage for digest `3657b894f7b90541fd6dfd6e6cbb596f1c6cda6c40668acf03e0e28e03d87736`. Collection in the repository virtual environment alone stopped on Starlette's deprecated fallback because httpx2 was absent. With the existing isolated httpx2 and httpcore2 2.16.0 dependencies matching requirements-gateway-test.lock versions, all 49 tests passed with warnings treated as errors. The post-test manifest matched.

```sh
PYTHONPATH="$PWD:/tmp/b23-red.oE82dzRt/deps" timeout 90 python -m pytest tests/test_streaming_backpressure.py -q --tb=short -W error
```

tests/test_streaming_backpressure.py:257–280 verifies rejection after dequeue even for DONE. Lines 345–390 and 519–535 verify one cancellation terminal, incomplete partial items, slot release and peer reasoning visibility. Lines 393–431 check reasoning estimates, exact provider counts, per-client/model/pool charges and withheld tool usage. These are offline tests. Independent review and installed acceptance remain open.

### B18 D002–004, D006, D312–315, D365–368 and D487–490 endpoint replay at b393f360

At d2fce9bc the contradictory_stopped and summary_provider selection failed 5 of 12 cases. orchestrator_runtime/stream_adapter.py:259–270 now rejects provider errors before normalization. orchestrator_gateway/responses.py:377–390 rejects errors in the choice or message even when the runtime returns a stopped textual completion. The endpoint tests require HTTP 502 without replacement output.

`PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=/tmp/b23-red.oE82dzRt/deps timeout 120 .venv/bin/python -m pytest tests/test_responses_endpoint.py -q --tb=short -W error` passed 115 tests locally. Both inventory IDs passed --verify-stage for digest `f050cf7509daff77fcfa05e52b90526d62867bdb1004c342b440719c5c997d09`. The exported stage passed 115 tests and post-test manifest verification. D483–486 require separate forwarder replay. Independent review and installed acceptance remain open.

### B18 D483–D486 forwarder replay at cb50187

At d0208c16 both ambiguous_response_chain tests failed when a duplicate null value replaced the primary history ID. scripts/aihost-local-failover:28–32,92 now rejects duplicate fields with HTTP 400. tests/test_gateway_failover.py:526–532 checks both host fixtures and zero upstream dispatches.

`PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=/tmp/b23-red.oE82dzRt/deps timeout 120 .venv/bin/python -m pytest tests/test_gateway_failover.py -q --tb=short -W error` passed 44 tests. The loopback switch at tests/test_gateway_failover.py:350–424 checked primary continuation, standby HTTP 409, explicit full replay, routing controls and separate upstream and caller IDs. The local user service was inactive. No production switch or service activation occurred. Independent review and installed acceptance remain open.

### B19 D259 and D447–D451 registry replay at 26d5da65

Against ee6d48f1 the final invalid_clients selection failed 3 cases and passed the malformed digest control. orchestrator_runtime/clients.py:24–29,189 now rejects duplicate JSON fields before publication. tests/test_client_telemetry_api.py:614–650 checks continued authentication and matching cached and bypassed routes after rejection. Other cases cover pending balances, exhausted buckets, HTTP credential rotation and per-client telemetry eviction.

`PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=/tmp/b23-red.oE82dzRt/deps timeout 120 .venv/bin/python -m pytest tests/test_client_telemetry_api.py -q --tb=short -W error` passed 32 tests locally. Both inventory IDs passed --verify-stage for digest `9197467eea9f72c8c0fbeb9212aa0a26236f3d5ad9a30b6176e3b87ee92c37dd`. All 32 passed in the exported stage and the final manifest matched. No production credentials changed. Installed acceptance and independent review remain open.

### B20 D042 duration replay at 78d6c05

At 5a07df9b three direct calls with 3005.5, infinity and NaN reached the mocked monitor constructor. The 3006 control was rejected. evaluations/qualify_single_host.py:31–35 now validates the integer range before calculating the required count. tests/test_single_host_qualification.py:234–264,332–339 checks rejection before credentials or monitoring and every supported second against the 500-request budget.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_single_host_qualification.py -q --tb=short -W error` passed 65 offline tests. No live soak ran. Independent review remains open.

### B20 D049–D054 capability and validity replay at 55737d1

At 8d2b4e62 the focused selection (-k 'ambiguous or duplicate_stop or invalid_expression') failed eight cases and passed one. evaluations/capability_mix/orchestration_probe.py:34–105,166–201 rejects duplicate fields, ambiguous completions and invalid tool turns before fixture delivery or full credit.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_capability_mix_research_contract.py -q --tb=short -W error` passed 28 tests. tests/test_capability_mix_research_contract.py:57–202 covers interruption and failure contradictions, calculator arguments and exact answers, routing stop conditions and CAIS mode and budget drift. Offline only. Independent review and applicable installed acceptance remain open.

### B20 D055–062, D108–115, D180–183, D186–191 benchmark replay at 54bf82b5

At d5e05e0f the focused selection (-k 'invalid_terminal_metrics or invalid_vllm_terminal') failed eight cases and passed eleven. roles/benchmarking/files/run_benchmark.py:484–500,688–735 now rejects duplicate stream fields and malformed timing evidence with request metadata retained.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_benchmark_remediation.py -q --tb=short -W error` passed all 92 tests. tests/test_benchmark_remediation.py:563–952 exercises sampling, abort and deadline handling, workload and identity checks, raw evidence, correctness, transport classification and completion metrics. Offline replay only. Installation via roles/benchmarking/tasks/main.yml:4–24, installed acceptance and independent review remain open.

### B20 D063 watchdog exit replay at 54aa7508

With only scripts/worker_watchdog.py loaded from 45dfcf94 through a temporary scripts package path, the current tests/test_worker_watchdog.py:476–514,610–616 selection (-k 'once_exit or once_fails or continuous_watchdog') failed both error exits with 0 instead of 1. The successful cycle and continuous retry controls passed. The implementation from 519cd33 at scripts/worker_watchdog.py:245–259 propagates the one-shot failure to sys.exit and logs only the exception type.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_worker_watchdog.py -q --tb=short -W error` passed all 54 tests. Offline replay only. Independent review and installed acceptance remain open.

### B20 D104–D107 contract replay at 2a431d2b

An isolated CLI copy of scripts/validate_contract.py from 7a637010 with current schemas, fixtures and tests/test_contract_validation.py:39–82 failed all four -k cli_rejects cases after valid controls. The cases change a correctness failure reason, interruption flag, observed model or per-host failure count. Current checks at scripts/validate_contract.py:247,334–336,423 reject those contradictions. Tests at tests/test_contract_validation.py:120–149 also cover physical cards claiming simulated success and individual recap counter mismatches.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_contract_validation.py -q --tb=short -W error` passed 26 tests and 17 subtests. No runtime changes. Independent review and applicable installed acceptance remain open.

### B20 D184–D185 schedule and sizing replay at 4731f176

At 09a4c50b the current tests/test_benchmark_contract.py:235–331 selection (-k 'scheduled_index_matches or invalid_catalog_numbers or catalog_sizing') failed three schedule cases and passed 17 controls, including all 16 sizing cases. D184 changed roles/benchmarking/tasks/main.yml in 4c9b5b39. D185 was already implemented in B14. With only filter_plugins exported, -k 'invalid_catalog_numbers or catalog_sizing' failed 13 and passed three at 99f99176, then passed all 16 at bd864962. Corrected the D185 implementation reference.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_benchmark_contract.py -q --tb=short -W error` passed 35 tests including tests/test_benchmark_contract.py:333–365 running the simulated schedule twice on localhost in reverse profile order. Independent review and applicable installed acceptance remain open.

### B21 D016–D018, D133–D134, D139–D144 EngX qualification replay at 5012456c

With qualify.py from ee4bbd43 and current local dependencies the selection -k 'single_requires or parallel_requires or complete_python or bare_json or loop_requires or needle or over_context or attribution_and_repeat' had 34 failures and two passes. This compares historical behavior and interfaces. At e2a447f0 two new overflow fixtures allowed a preceding edit in the same turn. Both now reject the turn before editing. evaluations/engx/qualify.py:530–552 validates finite JSON floats.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_engx_qualification.py -q --tb=short -W error` passed 70 tests. tests/test_engx_qualification.py:37–277 covers executable calls, requested reads, final and structured answers, attribution, unique evidence, token targets, retrieval and rejection details. Scripted responses only. Independent review and applicable installed acceptance remain open.

### B21 D040–D041 cooperative case and soak replay at 3308f81a

With the evaluation modules and cooperative case list from 17a1e5f7, both tests selected by -k 'malicious_case_exercises or empty_generations' failed. At be815739 all 15 new cases selected by -k 'one_assistant or late_text' failed. evaluations/qualify_single_host.py:240–277 now rejects ambiguous choices, incorrect indices, refusals, non-assistant messages, tool calls, aborted finishes and late choices.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_single_host_qualification.py -q --tb=short -W error` passed 80 tests. tests/test_single_host_qualification.py:267–329,444–502 covers untrusted claims, worker, scope, authority and validation changes, empty generation receipts and malformed replies. No live soak. Independent review and applicable installed acceptance remain open.

### B21 D116–D120 comparison replay at 76f68367

At f03472bf all 11 cases selected by -k 'measured_verdict or zero_escape_verdict or same_stamp' failed. At 5d436928 the initial task_coverage cases failed ten negative checks and passed two controls. evaluations/nexus_e2e/scripts/comparison_summary.py:10–75 checks measured trial dimensions and matching task sets when reported.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_nexus_e2e_comparisons.py -q --tb=short -W error` passed 64 tests. tests/test_nexus_e2e_comparisons.py:21–86,185–249 covers verdicts, signed gaps, token costs, separate archives, escape attribution and task coverage. Synthetic trials only. Independent review and applicable installed acceptance remain open.

### B21 D121–D126 driver replay at 8ef29556

With drivers and scripts from ce0d7986 and current offline fixtures, -k 'exact_submission or incomplete_review or recheck or symbols or test_serving' failed 13 cases and passed one. At 4a9b988f, -k 'duplicate_review or declaration_kind' failed five and passed one. evaluations/nexus_e2e/drivers/dual.py:47–89 now rejects duplicate finding keys and checks the requested declaration kind and name.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_nexus_e2e_drivers.py -q --tb=short -W error` passed all 54 tests. tests/test_nexus_e2e_drivers.py:21–142,240–270 covers file fidelity, review completeness, oracle rechecks, symbol detection, identity drift and worker call counts with offline fixtures. Independent review and applicable installed acceptance remain open.

### B21 D127–D132 EngX harness replay at 994dc917

With engx.py from 148b3d67 and current local dependencies the original harness file failed 21 cases and passed three. At 49312fa7 the expanded -k malformed_reply selection failed seven timing cases and passed seven controls. evaluations/engx/engx.py:259–287,354–367 now checks timing values and the derived estimate inside the failed-attempt boundary.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_engx_harness.py -q --tb=short -W error` passed 34 tests. tests/test_engx_harness.py:15–126 covers mutation outcomes, digest inputs, attempt accounting, interrupted archive writes, empty selections, subsequent trials and valid timing controls. Synthetic tests only. Independent review and applicable installed acceptance remain open.

### B21 D135–D138 reporting replay at 4ccbb2d2

The three reporting scripts from fe1eed84 failed 23 tests and passed five with current offline fixtures before expansion. At f8dc141c the 14 new trial_identity and conflicting_packet cases failed. evaluations/nexus_e2e/scripts/analyze_complementarity.py:37–77 now checks task and repetition types and duplicate JSON fields. The warnings-as-errors run also exposed three unclosed input failures fixed at evaluations/engx/report.py:46–47.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_evaluation_reporting.py -q --tb=short -W error` passed all 42 tests. tests/test_evaluation_reporting.py:13–124 covers partial archives, duplicate trials, Boolean acceptance, incomplete budget history, terminal attribution and packet integrity. Offline only. Independent review and applicable installed acceptance remain open.

### B21 D145–D149 gateway probe replay at 7c6ebf58

With the four probe modules from f0faec54, -k 'route_requires or stream_error or heartbeat_loss or load_latency or long_output_budget or breakpoint_rejects' failed all seven selected checks. At 23dc7e30 a choice-level error followed by valid text incorrectly passed. evaluations/engx/probe_stream.py:25–43 now rejects nested errors and malformed text deltas. The regression was folded into the existing frame sequence test with six additional cases.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_gateway_sustained_probe.py -q --tb=short -W error` passed 27 tests. tests/test_gateway_sustained_probe.py:311–465 exercises worker identity, stream errors, observer loss, latency exclusion and long-output budget with offline fixtures. No live sustained or breakpoint traffic. Independent review and applicable installed acceptance remain open.

### B21 D481–D482 synthetic canary replay at 3967c0c4

At 09503df0 the historical scripts failed ten and passed two cases selected by -k 'canary_requires_complete_answer or ping_requires_completed'. At eca182e0 all twelve contradictory_canary cases failed. An exploratory omitted-type rejection conflicted with tests/test_aiops.py:215–216 and was discarded. scripts/synthetic-canary:30–62,110–136 checks assistant identity, nested failures, refusals, competing calls and malformed containers.

`PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=/tmp/b23-red.oE82dzRt/deps timeout 120 .venv/bin/python -m pytest tests/test_aiops.py -q --tb=short -W error` passed 90 tests including tests/test_aiops.py:390–426,796–838,924–949. All 41 B21 register IDs appear exactly once in the replay headings. Offline only. Controller installation, live acceptance and independent review remain open.

### B22 D064–D066 worker watchdog replay at 490a3c01

With watchdog, ladder and controller defaults from d644d6b3 against current inventory, -k 'units_match_active or draining_requires or restart_limit_retries' failed six checks. At 01404f87 seven of eight incomplete_admin_detail cases failed. scripts/worker_watchdog.py:107–116 now requires explicit clearance and positive capacity using orchestrator_gateway/asgi.py:700, orchestrator_gateway/server.py:280 and orchestrator_runtime/runtime.py:820–841.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_worker_watchdog.py -q --tb=short -W error` passed 62 tests. tests/test_worker_watchdog.py:517–574,664–705 and test_incomplete_admin_detail_keeps_worker_drained cover inventory, fresh readings, restart exhaustion, failed drains and recovery with fake gateway and systemd. Controller deployment, installed acceptance and independent review remain open.

### B22 D067–D068, D070–D071, D076 validation replay at af0840c3

At 97eb7b2f the historical aggregator and host inventory failed 22 and passed two current tests selected by -k 'production_local_validation_targets or invalid_completion_time or completion_precision or gpu_stack_distribution'. The source only checked the lower time bound. 283de212 introduced timezone and upper-bound checks. 15f0292a hardened precision. At ec4ce73e four new ambiguous_completion cases failed. roles/validation/files/aggregate_validation.py:419–462 now skips repeated JSON fields and recursion failures while retaining subsequent valid records.

`PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/python -m pytest tests/test_validation_aggregation.py -q --tb=short -W error` passed 72 tests including tests/test_validation_aggregation.py:521–529,600–668,875–909. Inventory and synthetic evidence only. Installed acceptance and independent review remain open.

### B22 D069, D463–D468 incident replay at 6e8c17d2

Against an isolated archive of d644d6b3 with current tests/test_aiops.py,
-k 'undated or resolution_and_rotation or receiver or late_failure or delayed_trace or rca_uses_incident or rca_counts_terminal'
gave 11 failures and one pass. The delayed_trace test required a newer
public_incident import, so D466 relies on the direct missing history
reproduction at tests/test_aiops.py:83–91. The old receiver merged two
events, active retention and undated reload failed, and RCA selected the
wrong host (tests/test_aiops.py:29–82,428–438,461–488).
Rotation lost the only 504 and a recovered attempt contributed a spurious
503 (tests/test_aiops.py:491–536). Current middleware and RCA fixtures
also check expiry at 3600 seconds and unavailable storage.

With the virtual environment on PATH and the temporary HTTP client dependencies
on PYTHONPATH, timeout 120 .venv/bin/python -m pytest tests/test_aiops.py -q --tb=short -W error
passed all 90 tests. Offline evidence only. Independent review and installed
acceptance remain separate.

### B22 D072 evidence sync replay at 9496f904

With roles/monitoring archived from 6133646 and the current test copied
into the temporary tree, -k rendered_evidence_sync_arguments failed at
tests/test_operations_contract.py:222 because the installer used copy.
PATH="$PWD/.venv/bin:$PATH" timeout 60 .venv/bin/pytest tests/test_operations_contract.py -q --tb=short
passed all 27 current tests. The recorder at tests/test_operations_contract.py:227–263
checked literal arguments, normalized trailing slashes, rejected empty paths
and propagated exit 23 without appending success. This reconfirms the prior
local replay in 2026-12-15-b22-observability.md:85. No transfer was attempted.

### B22 D073–D075 monitoring replay at fba10171

The 6133646 monitoring role failed all six current fixtures selected with
-k 'sensor_loss or disabled_notifications or failed_gateway_scrape or invalid_gpu_limit'.
At e509a1a4 the new D074 fixture emitted contradictory scrape results.
roles/monitoring/files/write-textfile-metrics.sh:453–457 now rejects reserved
samples and declarations. tests/test_monitoring_textfile_metrics.py:385–458
also verifies recovery, muted notifications and invalid limits.
sh -n roles/monitoring/files/write-textfile-metrics.sh passed.
PATH="$PWD/.venv/bin:$PATH" timeout 90 .venv/bin/pytest tests/test_monitoring_textfile_metrics.py -q --tb=short
passed all 20 offline tests. Deployment and independent review remain open.

### B22 D452–D455 telemetry replay at 58a95ff4

On 6133646 the current tests/test_client_telemetry_api.py selection
-k 'telemetry_matches_strict_health or engine_freshness or admission_total or queue_totals or stopped_worker'
failed nine cases and passed three. At cbe62e67 test_engine_freshness_before_first_sample
reported stale false with no observation. orchestrator_runtime/telemetry.py:630–640
now withholds unobserved stats and preserves separate health and availability.
timeout 90 python -m pytest tests/test_client_telemetry_api.py -q --tb=short -W error
passed all 33 tests in the checkout and staged archive. Both host release
IDs passed gateway-artifact.py --verify-stage with digest
8cf2764a7a7e1b719283e79aeedb0f5c2bccbd43a3e5ed1bd8b8ee7f064c6fc5.
Manifest verification passed after testing. Deployment and independent review remain open.

### B22 D456–D462 observability replay at f1dded10

With current inventory and fixtures, the archived 6133646 observability
role and examples failed all eight checks selected by -k 'workers_healthy
or energy_scrapes or deployed_host_rules or gateway_outage or outage_notifier
or worker_down or example_scrapes or promtool_unit'. Isolating each of
AihostWorkerEngineStatsMissing and AihostMetricsFileStale in its own rule
group with observability/prometheus/tests/aihost.rules.test.yml:338–383
gave empty alerts at eight minutes on 6133646 and the expected warning
for instance a only on current rules.

promtool check rules observability/prometheus/rules/aihost.rules.yml
accepted 44 rules. promtool test rules observability/prometheus/tests/aihost.rules.test.yml
passed including distinct 2 and 30 degree headroom and one critical alert.
PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/pytest tests/test_observability_as_code.py -q --tb=short
passed all 21 tests including dashboard generation parity, host identity,
current versus retired services, loopback notifier and local reload retry
(tests/test_observability_as_code.py:116–131,210–406). This replay did
not exercise live delivery or independent review.

### B22 D469–D472 gateway digest replay at 35d39a1e

With the archived 6133646 status script, current tests/test_gateway_ops.py
-k 'digest or status_rejects' produced 22 failures and two passes.
At 7e4be364 all three test_digest_rejects_unconfirmed_history cases
incorrectly succeeded. scripts/aihost-status:39–43 now requires successful
query status and rejects partial results. The offline cases at
tests/test_gateway_ops.py:102–220 cover draining, active incident priority,
unavailable metrics, invalid history and valid idle zeroes.
PATH="$PWD/.venv/bin:$PATH" timeout 60 .venv/bin/pytest tests/test_gateway_ops.py -q --tb=short -W error
passed all 29 tests. Controller CLI only. No live query or independent review.

### B23 D007, D008, D010 and D011 watchdog replay at 2e84eca0

On 6133646, current tests/test_worker_watchdog.py selected with
-k 'restart_limit_retries or draining_requires or partial_engine or invalid_stall or failed_drain_waits or once_exit or once_fails or continuous_watchdog or drain_exception'
gave 23 failures and two passes. At c104dcdd both drain_exception cases
attempted only worker a. scripts/worker_watchdog.py:104–106,186–194,224–228
records a failed drain, lets b proceed and surfaces the exception after
writing evidence. Tests check redaction and no service actions.
PATH="$PWD/.venv/bin:$PATH" timeout 90 .venv/bin/python -m pytest tests/test_worker_watchdog.py -q --tb=short -W error
passed 64 tests. Controller deployment and independent acceptance remain open.

### B23 D220–D226, D473–D476 and D480 replay at 25e7f1d3

With 6133646 code and current tests/test_aiops.py, nine failures and one
pass covered delayed firing, canary replay, interrupted first write, health
503, current worker failure, truncated reservation, controller contention
and legacy approval. Replacing only scripts/aiops-rca in that temporary
archive to supply the current report header helper, all twelve changed
cause, triage failure and unsuccessful dispatch retry fixtures failed
(tests/test_aiops.py:599–621,841–846).

At 70515a32 an empty start file caused IndexError before notification.
scripts/synthetic-canary:160–177 now publishes the reconstructed timestamp
by replacement. tests/test_aiops.py:949–969 verifies firing retry and
resolution share one identity. With the temporary HTTP client dependencies
on PYTHONPATH, timeout 120 .venv/bin/python -m pytest tests/test_aiops.py -q --tb=short -W error
passed all 91 tests. No external notification or service action was attempted.

The register and batch-linked ledger rows have identical ID sets, 517 unique
IDs across 23 batches. This reconciliation covers local evidence only.
Independent review, rollout and installed acceptance remain separate.

### Deployment reconciliation against a79d6f20

On 16 December the user service manager reported the same WorkingDirectory
(snapshot.release-hglk042q) for both reconciliation units, gateway backup,
watchdog and worker watchdog. Across 992 tracked paths under roles, scripts,
inventory, playbooks, evaluations, orchestrator_runtime, orchestrator_gateway,
orchestrator_contract, tasks and plugins, 935 regular files matched, the lab
group_vars symlink target matched and 56 files differed. All 56 installed
copies matched 21a50940. Reproduce the change list with
git diff --name-only 21a50940 a79d6f20 -- roles scripts inventory playbooks evaluations orchestrator_runtime orchestrator_gateway orchestrator_contract tasks plugins.

| Component | Evidence and remaining acceptance |
| --- | --- |
| Controller | Republish the reviewed snapshot after the MS-S1 baseline is reconciled. Check all five working directories, backup and recovery tools, deployment fence and timer state. The diff includes 20 role files, 16 evaluation files, five plays and five scripts. Do not execute commissioning, tuning or candidate changes just to publish source. |
| Worker watchdog | Disabled and inactive with no PID, consistent with playbooks/reconcile-controller.yml:10–16. Keep that setting. The separate inference_health recovery path invokes its own watchdog at roles/inference_health/tasks/recover.yml:29,52. |
| Both gateways | Seven runtime files, one gateway file and two host variable files differ. Snapshot pins match the historical 442f1a78 acceptance at 2026-12-15-b12-candidate-transactions.md:444–455. Recomputed target digest 8cf2764a7a7e1b719283e79aeedb0f5c2bccbd43a3e5ed1bd8b8ee7f064c6fc5 matches both current pins. Require peer-first activation, receipt, digest, worker identity and authenticated readiness checks. No current remote observation in this comparison. |
| Installed helpers | Compare managed destinations before scoped updates, including roles/monitoring/tasks/main.yml:105–113 and roles/vault_platform_credentials/tasks/main.yml:168. Controller publication cannot establish remote copies or isolated Vault restoration. |
| Local commands | The installed aihost-status, synthetic-canary, aiops-loop, aiops-remediate and aiops-rca links resolved to checkout scripts and matched byte for byte. Scheduled execution and delivery still need separate evidence. |

With .venv/bin first on PATH, timeout 90 .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short
exited 124 after 46 progress marks. The same file with timeout 100 and
-k interrupted_source_install passed one case in 40.87 seconds. With
timeout 120 and -k 'not interrupted_source_install' the other 46 passed
in 57.00 seconds. These were isolated local release checks.

### B12 protected worker discrepancy on 16 December 2026

The local b12release.AavMWODR guard.yml:11–24 required MS-S1 Loom MainPID
33717. The 01:15 UTC guard-ai-ms-s1-max-01.log recap passed four tasks
with no changes or failures. The controller journal for
aihost-reconcile-ai-ms-s1-max-01.service recorded lease-skip at 01:32.
The aihost-watchdog.service MS-S1 recaps at 01:47:26, 01:49:48, 01:52:08,
01:54:22 and 01:56:44 each reported zero changed, unreachable and failed
tasks. These surround the 01:55:04 lead baseline failure recorded in
2026-12-15-b12-candidate-transactions.md:571–574. A restart task name in
the journal alone does not establish dispatch.

The subsequent peer.yml:6 guard did not establish the expected identity.
The controller records cannot attribute a service transition or prove
that it caused HTTP 503. Preserve the original baseline until the peer
invocation, service manager lifecycle and failure window can be checked.
No remote command, replacement baseline or rollout was performed here.

### B11 D038 delayed client replay

Fast gate 49708961745 on d038c3ba reported TimeoutExpired on the 200-False
probe. With BASH_ENV pointing to a temporary file containing sleep 2.25,
the same node at 7cdb9ad5 timed out in 7.10 seconds. Serving through
subprocess completion at tests/test_single_host_qualification.py:375–386
passed the delayed case in 3.21 seconds. This demonstrates a reproducible
race but does not establish the hosted runner's scheduling history.
PATH="$PWD/.venv/bin:$PATH" timeout 120 .venv/bin/pytest tests/test_single_host_qualification.py -q --tb=short
passed 80 tests. No production behavior changed.

### Gateway CI worker drain recovery replay at 6777a8bb

Quality job 153057963152 failed test_lost_ack_controller_recovery at
32882bb3. An isolated archive without a controller .venv reproduced
FileNotFoundError for .venv/bin/ansible-playbook. The fa0aaca0 fix in
tests/test_worker_drain_contract.py:478–518 resolves Ansible beside
the executing interpreter and verifies ownership after a lost response.

uv pip check passed for the Python 3.12.3 gateway environment. Offline
uv pip sync --dry-run --require-hashes against requirements-gateway-test.lock
reported no changes across 32 packages. The first current archive omitted
tests/test_asgi_worker_slot_route.py, ansible.cfg and filter_plugins and
failed five tests. Restoring those paths from 6777a8bb with no controller
.venv present, PYTHONPATH=. PYTHONWARNINGS=error timeout 150 .venv-gateway-test/bin/python -m pytest tests/test_worker_drain_contract.py -q --tb=short -W error
passed all 32 cases in 47.95 seconds. This verifies the local recovery
fixture. Hosted quality run 49726775257 was queued when checked.

### Test reference audit through 2264caf3

The initial comparison found 54 rows whose named tests had changed since
their cited revisions. Updated test snapshots identify the latest commit
touching each affected file while preserving original implementation
attribution. Added four links for the D010, D011, D455 and D480 follow-ups.
The repeated Python AST comparison described under 29dbf28 found zero
mismatches across 517 rows, 796 row and function pairs, 549 distinct
functions and 147 cited revision strings. Each of the 17 duplicate rows
shares a named regression with each canonical reference (18 links).

No row records a reviewer disposition. The reviewer mentioned in D126
is part of the workload under test. No Reviewed-by trailers were found
in 6133646..2264caf3. These checks establish traceability only. Per-case
review, trigger equivalence, rollout applicability and installed outcomes
still require confirmation under delivery rule 6.

### Rollout applicability by defect at 6abb0981

Use this table with the individual regression rows above. Each range is
inclusive. The last column describes the remaining check unless it explicitly
records evidence. No row grants independent acceptance. For conditional
roles, verify applicability against inventory before applying anything.
A dormant feature can be checked in isolation without enabling it in production.

The controller comparison at a79d6f20 identified 56 differing files. The
subsequent changes through 6abb0981 touched tests and documentation only.
The gateway group below requires both hosts to accept the 8cf2764a release,
with matching receipt, running directory, artifact digest, worker identity,
health and relevant installed regression evidence. Historical 442f1a78
acceptance is documented in the B12 specification at lines 444–455.

| Defect IDs | Target | Evidence or outstanding check |
| --- | --- | --- |
| D005 D154–D156 D159 | CI and disposable harnesses | No service rollout. Confirm locked imports, release identity, tuning and cleanup in hosted jobs. |
| D157–D158 D514–D517 | Gateway packaging and activation | Local staging passed. Verify production dependencies, sealed install, journal completion and rollback evidence on each host. Exercise injected failures only in isolation. |
| D027 D268–D271 D383–D386 | Gateway evidence store | Verify the accepted release and replay rotation, restart and chain checks on disposable data. |
| D015 D272–D280 D387–D396 | Gateway backup and restore | Refresh controller backup code. Verify manifest, retention and recovery in an empty isolated destination before relying on pruning. |
| D036 D217–D218 D281–D283 | Vault snapshot export | Compare exporter and credential paths. Verify retained object integrity and isolated restoration with the custodian. |
| D219 | Backup retention | Verify the installed backup command preserves the configured decryption key and newest valid archive. Timer-fired scheduled backup receipt passed 17 Dec 2026. |
| D284–D288 D294 | Vault provisioning | Exercise bootstrap, sealed startup and handoff retry on an isolated VM. Never initialize production for a replay. |
| D289–D293 | Platform credentials | B04 lines 139–143 record earlier helper verification. Compare current helper bytes and roster. Exercise migration and rotation on isolated credentials. |
| D096–D103 D397–D404 | Controller deployment and leases | Verify published snapshot, unit bindings, execution metadata, promotion recovery and fence behavior. |
| D248–D254 D298–D300 D316–D318 D369–D371 | Gateway state | Verify restart, contention and durable recovery with the installed modules and temporary storage. |
| D019–D022 D260–D263 D341–D350 D441–D446 D500–D509 | Gateway accounting | Replay quota and reload cases after the B19 configuration checks. |
| D009 D023 D236–D239 D264–D267 D301–D304 D336–D340 D421–D427 | Gateway admission | Verify drain ownership, queue, cancellation and restart behavior on the accepted release. |
| D295–D297 | Controller inference health | Verify the active recovery play uses the updated snapshot and retains drains when evidence is incomplete. |
| D244–D247 D351–D357 D377–D382 D428–D431 D510–D513 | Gateway lifecycle | Replay deadline, shutdown and stream cancellation cases with isolated providers. |
| D001 D012 | Console fleet | Check publisher and enabled console hosts, including preservation of unmanaged terminals. |
| D030 | MS-S1 Loom | Resolve the B12 identity discrepancy before verifying handler behavior and readiness. Live Loom dependency-marker restart, health and metrics verification passed 17 Dec 2026. |
| D037–D039 | Inference service role | Validate enabled instances, direct worker model probes and retirement behavior. |
| D160–D162 | Strata role | Confirm managed instance selection, unit contents and GPU ownership. |
| D163–D167 D416–D420 | Container llama role | Verify installed restart intent, slot handling and drain ownership. Preserve existing drains. |
| D151–D153 | Controller qualification probes | Verify typed idle evidence, deadlines and unavailable journal handling in an isolated replay. |
| D414–D415 | Candidate cleanup | Verify inventory cleanup names, successful stop and explicit inactivity before production startup. |
| D043–D048 D150 D405–D413 | Candidate workflow | Refresh the controller snapshot and verify fresh baseline and restoration receipts. The failed lead baseline establishes no swap acceptance. |
| D192–D196 | Lifecycle plays | Verify transitions, defaults and rollback on disposable targets before an applicable upgrade. |
| D032–D035 D213–D216 | Host baseline, network and storage | Compare intended device and network state. Replay destructive paths only on disposable devices. |
| D077–D085 D197–D212 D067–D068 D070–D071 D076 | Inventory and validation | Verify installed collector, classifier and aggregation logic against current local worker inventory and fresh observations. |
| D086–D094 | OS tuning | Check applicable host controls, effective values and idempotence. |
| D095 | Kernel manifest validator | No running service. Require a nonempty verified manifest before kernel use. Installed live read-only tuning drift and helper validation passed 17 Dec 2026. |
| D168–D172 | SYCL role | Check applicable device, binary, launch options and model identity without displacing active workers. |
| D173–D179 | Model registry | Confirm artifact path, size, stamp and retention checks on the managed source. Use isolated pruning fixtures. |
| D013–D014 D026 D031 D230–D235 D326–D335 | Gateway eligibility | Confirm current health, admission and peer selection using both accepted gateways. |
| D227–D229 D477–D479 | Qualification canary | Check deployed canary and model identity. D228 also needs the gateway peer identity check. |
| D025 D028–D029 D255–D258 D319–D325 D372–D376 D437–D440 | Gateway routing and cache | Compare cold and warm decisions on the accepted release. |
| D024 D240–D243 D305–D311 D358–D364 D432–D436 D491–D499 | Gateway provider handling | Verify malformed and interrupted responses with synthetic providers on installed code. |
| D002–D004 D006 D312–D315 D365–D368 D487–D490 | Gateway Responses API | Verify chained requests, compaction and failover on the accepted release. |
| D483–D486 | Local failover command | Verify the actual client entry point and its selection behavior against pinned endpoints. |
| D259 D447–D451 | Gateway clients | Verify reload, usage continuity and telemetry isolation before repeating B08. |
| D042 D049–D054 D104–D107 D016–D018 D040–D041 D116–D149 | Qualification tools | Refresh applicable snapshot copies. Check evaluator, driver and reporting behavior with offline inputs. No long qualification ramp implied. |
| D055–D062 D108–D115 D180–D191 | Benchmarking | Compare the staged runner and validation logic. Verify interrupted and rejected runs using fixtures. |
| D063–D064 D066 D007 D010–D011 | Controller worker watchdog | Disabled by playbooks/reconcile-controller.yml:14. Refresh snapshot and test in isolation. Preserve disabled state. |
| D065 D008 | Gateway and worker watchdog | Verify exported stall readings on the accepted gateway and offline readmission decisions in the disabled controller executor. |
| D069 D220 D463–D464 D466 | Gateway incident receiver | Replay grouped, delayed, resolved and retained incidents against installed modules with temporary storage. |
| D072 | Evidence sync | Disabled by default. Check rendered paths and failure propagation with a recorder. No external transfer required for that check. |
| D073–D075 | Monitoring writer | Compare installed writer and environment. Verify stale scrape replacement, sensor loss and notification settings. |
| D452–D455 | Gateway telemetry | Staged checks passed. Verify worker availability, queue totals and cold-start freshness on accepted code. |
| D456–D462 | Grafana and alerting | Earlier dashboard, evaluator and notifier evidence appears above. Verify current rules, series joins, service roster and independent outage delivery. |
| D465 D469–D472 | Controller RCA and digest | Installed command links matched checkout. Verify host selection, degraded health and history reporting. |
| D467–D468 | Gateway counters and controller RCA | Verify terminal status accounting across rotation and installed aggregation together. |
| D221–D226 D473–D476 | Controller incident automation | Command links matched. Verify report binding, contention, retries and operator notification with isolated state and fake dispatch. D223 also depends on gateway health evidence. |
| D480–D482 | Synthetic canary | Installed link matched. Verify scheduled invocation and delivery retry without sending test notices to operators. |

### B03 retained gateway backup recovery on 16 December 2026

The user manager showed aihost-gateway-backup.service last exited
successfully at 00:02:23 UTC with keep 7. Its executable and working
directory referenced snapshot.release-hglk042q. Git blob comparisons
matched 21a50940 for both evaluation scripts and orchestrator_runtime/evidence.py.
Only evidence.py also matched ee82a27b. Per-source retention and stricter
state validation still require controller publication.

Using ee82a27b, evaluations/backup_gateway_state.py:31–49 verified the newest
of seven retained copies (20261216T000101Z-9e9bc4374725). The source receipt
parsed. evaluations/qualify_gateway_restore.py:253–293 restored into a new
private temporary directory. The chain advanced from 103810 to 103811
records with continuity preserved, valid state JSON and two legacy
attachments, one genesis-attested. The temporary directory was removed.
No pruning ran. This verifies one real archive with checkout code only.
The other six copies, installed retention, and independent review remain open.

### B03 remaining retained copies on 16 December 2026

At 9e41c37e the backup service was inactive. A bounded local replay called
evaluations/backup_gateway_state.py:31–49,77–93 and
evaluations/qualify_gateway_restore.py:253–293 on the other six copies.
Each receipt matched the newest source. Manifest verification, continuity,
JSON validation and byte comparison of each included gateway-state.json
and client-usage.json passed. Each probe wrote only to its private temporary
restore. All seven source directories remained in place.

| Archive | Original records | Restored including probe |
| --- | ---: | ---: |
| 20261210T000206Z-25b197f2160d | 98418 | 98419 |
| 20261211T000108Z-bba22b2eaf56 | 99840 | 99841 |
| 20261212T000308Z-3ddc19774fe1 | 100027 | 100028 |
| 20261213T000052Z-67d23d347cb1 | 100277 | 100278 |
| 20261214T000352Z-4cf25343f3c7 | 101770 | 101771 |
| 20261215T140212Z-096329fbcdb5 | 103617 | 103618 |

This completes isolated recovery for the seven retained gateway copies.
Controller publication, installed retention and independent review remain open.

### B03 scheduled backup unit deployment on 16 December 2026

The controller backup unit alone now uses backup-eecd5d09.release-tytqoio4
at eecd5d09c8e4f83dfe5a81c4c67db8ca0f939d18. The prepared release passed
46 tests in tests/test_gateway_backup.py. Both reconciliation units remained
on snapshot.release-hglk042q. System and user reconciliation, watchdog and
backup jobs were inactive before deployment. No snapshot lock was held.

Using playbooks/reconcile-controller.yml with production and localhost
inventories, limit localhost, tags always,gateway_backup and the absolute
release path as reconcile_controller_snapshot_dir, check/apply/check
reported three successful tasks each and 1/1/0 changed. Only service paths
changed. The loaded working directory matched and no reload was pending.
The timer file matched its saved copy and the timer was active with next
trigger 17 December 00:00:11 UTC. No backup or pruning was forced.

Rollback uses the same scoped play with the previous absolute release
path ending in snapshot.release-hglk042q. The saved prior service SHA-256
was d9dd105f4020592cd3ec6b486d36f2c6e5129e3b977fe05c86c80a274e56f7f5.
Verify the first scheduled receipt, retention and recovery before closing
installed acceptance. A later shared controller publication must also
verify the resulting backup pin.

### B04 controller export and retention checks on 16 December 2026

At 32659c57 the installed Vault exporter and timer SHA-256 values matched
roles/vault_snapshot_backup/files. The service matched the rendered template
with no drop-ins or pending reload. The four configured credential paths
matched templates/vault-backup.env.j2:2–5. File ownership and permissions
matched roles/vault_snapshot_backup/tasks/main.yml:18–102,144–152.
The timer was enabled and active. The service succeeded at 00:08:52 UTC.
The latest uploaded_verified receipt named a nonempty object dated today.
This records the exporter's download, decryption and comparison at upload
(roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py:149–190).
Fresh retrieval and isolated Vault recovery with the custodian remain open.

D219 concerns a separate controller command. The installed aihost-backup
matched scripts/aihost-backup byte for byte. In a private scratch directory
with scripts/aihost-backup linked to the installed command, pytest ran
tests/test_ops_dr.py -k 'backup_clock_regression or backup_retention or backup_directory_sync'.
Four passed, 16 deselected. Disposable inputs verified key survival,
decryption of the current report after clock rollback, preservation of
unrelated names and no pruning on sync failure. The enabled user timer
was active but the service had no recorded last exit in the current manager.
No production archives were pruned.

### B04 retained Vault object verification on 16 December 2026

At 5a5e033b, with the exporter inactive, a separate SMB3 get retrieved
the single object named in the latest successful 16 December receipt.
Its encrypted byte count matched. Batch GPG decryption with the installed
passphrase file and symmetric key caching disabled succeeded. Plaintext
went through a pipe into the installed validate_snapshot function, matching
roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py:92–146.
Scoped XERJ lookup missed the definition. The installed exporter SHA-256 was
487330e82912fa3b3055aee47890df897496fc41fa0b7af8f406f551e3e280ca.
Archive structure, metadata, state length and both internal SHA-256 entries
passed. The private temporary directory under /run was removed.

The receipt contains size and name only. This check cannot establish an
independent original digest or authenticate the sealed checksum. Isolated
Vault restore, custodian unseal and application checks remain open.

### B22 evaluator and notification configuration on 16 December 2026

At b0a41c28 one Ansible read on grafana queried /api/v1/rules once.
All 55 group/name pairs matched the inventory render. All reported ok,
including 31 inactive alerts and 24 recording rules. Installed rules
SHA-256 b2dd3863a78a7490e76faacea84192a15840da66b90d9d5a44281b168efce943
matched the saved December 15 render. Its parsed YAML equaled the fresh
render despite differences in scalar formatting. No reload was warranted.

The evaluator unit and CA matched the rendered unit and inventory CA.
Running notifier arguments matched roles/observability/templates/aihost-observability-vmalert.service.j2:14–17.
The token was a nonempty root-owned regular file with mode 0600.
The outage script, timer and rendered service matched the artifacts at
roles/observability/tasks/aiops.yml:2–27. Its timer was active and the
05:56:57 UTC invocation succeeded. Scoped XERJ search ranked unrelated
runtime code first, so these comparisons used the checkout directly.
No webhook was sent. Token validity, delivery and live series joins
remain separate checks.

### B22 live series joins on 16 December 2026

At fcbe1f58 eight instant queries on Grafana's local VictoriaMetrics used
evaluation timestamp 1797400699. Four worker_info series had four unique
(instance, gpu) keys. The matching (instance, worker_id) health series
all reported 1, aged 3.13 seconds on T5820 and 14.22 seconds on MS-S1.
The dashboard sum at observability/tools/build_dashboards.py:101 counts
four gateway entries, including both the Loom peer alias and local Loom.
All four scheduler queue series reported zero.

The card energy join in roles/observability/templates/vmalert-recording-rules.yml.j2:79–85
matched GPU 0 to MiniCPM5 and GPU 1 to Strata on T5820. Only those workers
had positive 15-minute engine generation rates and recorded joules per
token. Both Loom rates were zero. No Loom card energy join was observed.
Scoped XERJ lookup missed the metric, verified against the template directly.
This sample does not establish live inference, protected process identity,
admission availability or telemetry behavior on the pending gateway release.

### B22 host dashboard and Loom readback on 16 December 2026

At 2afcb734 the host dashboard deployment preserved the 29 existing
entries apart from the energy fix and layout changes, adding the tracked
Loom row and five panels. The previous JSON SHA-256 was
dd67e0c2bf2d616c43dfad6638fb7dcdefb85f891800db545bb41a49d8cfe7dc.
Grafana stored 35 entries. At 1797400745 the stored energy query returned
two positive T5820 measurements instead of six series including four zeros.

The ordered 11 Loom expressions from the Grafana resource matched
observability/tools/build_dashboards.py:284–299 via the generated JSON.
Eight bounded VictoriaMetrics requests used requested time 1797400971.
Each raw metric had one MS-S1 series. Admission was open with zero active
or queued requests. Counters showed two completions, 46 input tokens,
two output tokens and zero failures, cancellations or rejections.
These values came from samples without dashboard fallbacks.

Scrape success was 1. The attempt timestamp 1797400921 was 50 seconds
before the requested time. The initial age expression returned 20.513
seconds. A subsequent evaluation at the same requested timestamp returned
35.384 seconds with time() at 1797400956.382. The evaluator clock differed
from the requested timestamp near the live edge. This check establishes
telemetry presence only. It does not identify the running process or
qualify the gateway inference path.

### B22 Loom scrape-age rollout on 16 December 2026

At e67f426e the Grafana-only Ansible run saved the installed host dashboard
(SHA-256 66015e861125dfb1e9ee73de9779f68be77be86f2ac28d5e0f1aa47f76f96593),
checked it against the prior revision, replaced the dashboard and verified
the installed checksum. Six tasks succeeded. Only the age panel changed.
After the provisioning interval, the Grafana resource contained the
calculateField subtraction and millisecond unit from
observability/tools/build_dashboards.py:298–313.

One three-minute VictoriaMetrics query using the stored target returned
13 samples. Replaying the stored field selection and subtraction against
the plotted timestamps gave ages in seconds of 48, 63, 18, 33, 48, 63,
18, 33, 48, 63, 17, 32 and 47. All nine unchanged-attempt intervals
advanced by 15 seconds and three new attempts reset the age. This checks
the stored settings and live data. Browser rendering remains unverified.

### Grafana provisioning discrepancy on 16 December 2026

At ba450f2c systemd on grafana showed Grafana and its image renderer
active. The canonical panel 28 render route for the dashboard at
docs/observability.md:156 returned HTTP 302 to login on loopback.
No rendered image was obtained. The reason for the redirect remains
unconfirmed. No secret values were printed or changed.

The running Grafana unit used /etc/local-ai/observability/grafana/admin.env
(root-owned regular file, 0600). The independent secrets service was
not installed. Compare roles/observability/tasks/main.yml:605–628 and
roles/observability/templates/aihost-observability-grafana.service.j2:14
with the installed unit before considering a scoped migration. Preserve
the existing encryption key per docs/observability.md:104. No restart
or credential rotation was attempted.

### D073–D075 monitoring writer verification on 16 December 2026

Both reconciliation services loaded f8a65a6b, the monitoring backport of
fba10171 onto 21a50940. Both timers remained enabled and active. The separate
backup service retained eecd5d09. The backup and two watchdog unit checksums
were unchanged. The monitoring-only Ansible deployment backed up the old
writer on each host and installed the new writer at the destination from
roles/monitoring/tasks/main.yml:105–113. Each oneshot completed successfully
and wrote a newer gateway.prom with exactly one successful scrape status and
additional samples (06:28:50 UTC on MS-S1 and 06:28:51 UTC on T5820).

Ansible readback on both hosts matched the tested writer SHA-256
`ef97cf841c92c9176675cdd770a83855023e4a31573ea04f3b581dfab35daadc`.
Both environments enabled notifications, used warning and critical thresholds
of 75 and 85 °C and margins of 25 and 15 °C respectively, consistent with
roles/monitoring/templates/monitoring.env.j2:7–11. Both gpu.prom files
reported temperature availability 1 and severity 0.

`timeout 60 .venv/bin/pytest tests/test_monitoring_textfile_metrics.py -q --tb=short -k 'sensor_loss or disabled_notifications or invalid_gpu_limit or failed_gateway_scrape'`
passed six cases (tests/test_monitoring_textfile_metrics.py:385–459).
Sensor loss, recovery, muted notifications and invalid gateway responses
were exercised with local fixtures against the matching writer. No production
fault was injected or alert delivery tested. Independent review remains open.

### Controller incident and digest checks on 16 December 2026

At 690f90bb both installed commands matched the committed scripts byte for
byte. In an isolated working directory with scripts/aihost-status linked to
the installed command and a temporary HOME, pytest selected 24 cases from
tests/test_gateway_ops.py:95–220 with `-k 'digest or rejects_draining'`.
All passed, including HTTP success during drain, old active incidents,
unavailable metrics, missing history and idle samples (D469–D472).

The installed scripts/aiops-rca:24–38,53–74 ran with fake gateway and SSH
transport and a disposable SQLite store. D465 selected 10.0.8.6 and Loom
for an MS-S1 incident recorded on T5820, then 10.0.8.5 and both local
workers for a T5820 incident. The embedded query summed two recent 503
rows to six, excluded past-window and future records, and returned null
for absent storage. D467–D468 still require installed gateway accounting
and rotation evidence.

At fa619388 the loaded canary and digest service and timer files matched
the repository, with no service overrides or pending reload. The canary
timer triggered at 06:33:41 UTC and the service exited zero at 06:33:43.
The previous digest run predates the current verification. All 91 cases
in tests/test_aiops.py passed with warnings treated as errors, including
isolated retries at lines 552–566 and 949 onward. No operator delivery
was triggered by these checks. Independent review remains open.

### D467–D468 installed module replay on 16 December 2026

Ansible resolved each live gateway PID's working directory to release
442f1a78 and checked the same PID after inspection. Both hosts matched
f625dd45 for orchestrator_runtime/failures.py:26–39 (SHA-256
`961fa164bc9ef66f8818db52c41ad926687151a7c508c4cc813a294ccaaaad6b`)
and orchestrator_gateway/asgi_limits.py:118–134
(`9105589cc2d7801a5026ee63ca00f7b8b108ebf5a5b802359be5c6d3c19ab9d2`).
Both read-only SQLite queries returned zero rows in the preceding hour.

Ansible fetched those two T5820 modules. After byte comparison, an isolated
Python process selected them by fully qualified import name and verified
both file paths before invoking pytest on tests/test_aiops.py:491 onward
with -k test_rca_counts_terminal_http_errors_across_rotation. All four
cases passed using disposable storage, local dependencies and the controller
RCA query. Coverage included missing storage, rotation, a recovered provider
and their combined sequence. Production traffic and logs were untouched.
No live nonzero count or production rotation was observed. Recheck module
identity at gateway promotion. Independent review remains open.

### D069, D220, D463, D464 and D466 installed receiver replay on 16 December 2026

Both live gateway working directories resolved to 442f1a78. Ansible
verified unchanged gateway PIDs during inspection. Both copies matched
c5c852c6 for orchestrator_runtime/aiops.py:39–158 (SHA-256
`514aeaa379ce0bbeaca93bb88aaebb93aa3daad840370ba935291ce80a395a54`)
and orchestrator_gateway/asgi.py:226
(`0669a25ef89263c076d1573f2492f376f28941075acddda50a4df04fc01518cc`).

Ansible fetched both T5820 modules for a byte comparison and isolated
pytest replay. The harness verified both import paths at session finish.
With warnings treated as errors, 11 cases passed in tests/test_aiops.py
(lines 13–104, 428–460, 543–551 and 709–745). Coverage included concurrent
correlation, grouped webhook redaction, independent resolution, delayed
firing and trace handling, recurrence after restart and retention of active
incidents during rotation. The replay used local dependencies, an in-process
HTTP client and disposable state. No live webhook was sent. Independent
review and confirmation at the next gateway release remain open.

### B02 installed evidence module replay on 16 December 2026

For D027, D268–D271 and D383–D386, read-only Ansible checks on both
gateways found an accepted last.json with target_release equal to RELEASE_ID
and the running process directory name (442f1a78). Gateway PIDs stayed
unchanged through inspection. Each fetched orchestrator_runtime/evidence.py
matched 61772d1d byte for byte and had SHA-256
`7152992c2b1cea0b6e224877795427d05d069b5d8efa0d2e6686195bbbf7a4c0`.

Each host had a separate local replay directory with the fetched module,
an empty package initializer and an unchanged copy of
tests/test_evidence_continuity.py:1–260. With HOME and PYTHONPATH set
to that directory, the controller virtual environment ran
`python -m pytest test_evidence_continuity.py -q --tb=short -W error`.
All 13 cases passed separately for T5820 and MS-S1, including torn and
unterminated tails, rotation interruptions, ordered streaming and concurrent
processes sharing a head. All faults used disposable files. No production
chain was read or changed. This check covers the module and receipt only.
Full release verification at promotion and independent review remain open.

### Deployment differences after B20 and B21 controller promotion

On 16 December, both loaded reconciliation units selected 1ee55e46.
Comparing that commit to 726bbd53 with docs and tests excluded identified
24 changed files. The following groups count files, not defect reports.

| Files | Deployment evidence and remaining checks |
| ---: | --- |
| 10 | Eight gateway modules and two production host variable files. Preserve the paired 442f1a78 pins until promotion of 8cf2764a and verify both installed releases after activation. |
| 6 | Byte comparisons against the loaded gateway backup directory (backup and restore qualification), both watchdog directories and the installed status and synthetic canary links matched 726bbd53. Keep these separate pins. The new backup still needs a scheduled receipt. |
| 1 | The Vault credential helper matched 886b2d83, the installed revision recorded in B04. Its deployment role is invoked by playbooks/vault-post-init.yml:111–118. |
| 6 | Grafana dashboard JSON, template, generator, two role task files and Vault setup CLI. See B22 for dashboard evidence. Preserve the encryption key and verify migration before removing legacy credentials. The old vault_secrets main task deletes the file prematurely. Do not use that snapshot for migration. The site preflight selects a different task file (playbooks/site.yml:23–29). |
| 1 | Local failover script. Retain offline coverage until the optional listener is deployed. |

The last successful controller exits at 09:07:08 and 09:38:13 UTC both
preceded promotion. Neither proves scheduled execution of 1ee55e46.

### D333 capacity artifact coverage on 16 December

For both inventory targets, exercise every gateway module changed between
1ee55e46 and 3b681f25. A staged change to orchestrator_runtime/capacity.py
must invalidate the digest and fail both preflight and seal verification
without rewriting the seal. The original selection with
`-k 'current_gateway_artifact_replay and capacity'` collected zero cases.
Scoped XERJ missed the parameterized test. Local comparison found the
omission at tests/test_gateway_release_identity.py:263–272.

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short`
passed all 49 cases including both capacity mutations. Both inventory
release IDs matched the proposed manifest digest
8cf2764a7a7e1b719283e79aeedb0f5c2bccbd43a3e5ed1bd8b8ee7f064c6fc5.
The staging fixtures at tests/test_gateway_release_identity.py:273–306
are local. Production activation and rollback remain separate checks.

### B06 rollback inputs on 16 December at 10:01 UTC

Read-only Ansible checks on T5820 and MS-S1 passed with two tasks each,
zero changes and zero failures. Both accepted receipts, RELEASE_ID files,
process working directories and loaded systemd working directories agreed
on 442f1a78. All 47 Python file hashes matched the f8a65a6b baseline.
Neither host had a pending activation journal or required daemon reload.
Both gateway PIDs remained stable during the check.

The three rollback inputs at roles/orchestrator_gateway/tasks/main.yml:465–483
were regular, nonempty and root-owned. Unit, environment and readiness modes
were 0644, 0644 and 0755 respectively. The first probe incorrectly assumed
private environment file permissions. The rerun checked the declared 0644
at lines 972–975. No environment values were printed. Terminal receipts
omit activation file hashes (roles/orchestrator_gateway/files/gateway-activation.py:196–200).
This confirms input availability only. Render comparison and rollback
rehearsal remain separate checks.

### B06 isolated activation comparison on 16 December

Compared 1ee55e46 and 8e9511b6 using local Ansible with the controller
Python interpreter and each revision's production inventory. The entire
gateway role was unchanged, including gateway-readiness.py. For both hosts
the unit and environment templates at roles/orchestrator_gateway/tasks/main.yml:969–998
produced byte-identical output after substituting the 442f1a78 digest
with 8cf2764a. These four comparisons cover desired state only.

The disk-backed run was interrupted after three passes during slow journal
writes. The complete rerun passed 51 cases with
`TMPDIR=/dev/shm PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_activation_journal.py -q --tb=short`.
The rehearsal used temporary files and simulated service control and health
(tests/test_gateway_activation_journal.py:25–52). Live rollback and
power-loss durability remain unverified by this run.

### B06 gateway candidate after retirement guard promotion on 16 December

Both loaded controller working directories resolved to fc53f99e with
clean tracked files. The local and remote backport/gateway-8cf2764a
heads matched a166ba08461a310faae5181ea7d57bbf8e6db652. Its diff against
fc53f99e contains only eight gateway modules, two host variable files and
tests/test_gateway_release_identity.py. The gateway packages, deployment
role, production inventory, both guarded playbooks and release test match
d7edeed8. The computed digest was
8cf2764a7a7e1b719283e79aeedb0f5c2bccbd43a3e5ed1bd8b8ee7f064c6fc5.

From that candidate worktree with the primary virtual environment on PATH,
`TMPDIR=/dev/shm python -m pytest tests/test_gateway_release_identity.py -q --tb=short`
passed 49 cases. Lines 273–306 stage the host manifests, verify seals
twice and reject modified content. This exercise did not activate either
gateway or change the loaded controller revisions.

### B06 isolated snapshot after renderer safeguard integration on 16 December

Built gateway-f4ee907d.release-ujhbpn8w from the verified remote tip
f4ee907d. Both loaded controller trees matched a9144051. The candidate
retains the retirement and renderer guards. Its only differences from
a9144051 are the eight gateway modules, two production host variable
files and tests/test_gateway_release_identity.py.

The snapshot receipt matched the source public CAs and revision.
The console binary matched the loaded snapshot. Both proposed units
passed systemd-analyze --user verify and Ansible restored both prior
units in a temporary directory. With the built virtual environment on PATH,
`TMPDIR=/dev/shm python -m pytest tests/test_gateway_release_identity.py -q --tb=short`
passed 49 cases and left the snapshot clean. Its gateway digest is
8cf2764a7a7e1b719283e79aeedb0f5c2bccbd43a3e5ed1bd8b8ee7f064c6fc5.
No live unit selected this candidate. Peer readiness and installed
gateway acceptance remain open.

### D046 and D402 installed snapshot replay

On 16 December the loaded watchdog working directory selected cee03b93
and both controller units selected a9144051. Each deployment_fence.py
matched its own Git revision. In separate temporary roots, the current
tests/test_reliability_fence.py imported each installed files directory
through a symlink with bytecode disabled. Both passed the two cases at
lines 251–267 selected by
`-k 'maximum_lease_survives_backward_clock or live_clock_uses_elapsed_time'`.
The maximum lease blocked scheduled work at time 99 after acquisition
at 100. The boot clock case preserved expiry across wall clock jumps.

The loaded watchdog ExecStart supplied deploy_mode=scheduled, matching
roles/inference_health/templates/aihost-watchdog.service.j2:21.
tasks/reliability_fence.yml:48–62 restricts reservation to manual mode
and lines 109–115 run the scheduled check. This replay covers the shared
trigger against both installed implementations with temporary lease
state. It excludes live clock changes and independent reviewer sign-off.

### Installed backup manifest and retention replay

The gateway backup service selected eecd5d09. Its Python interpreter
ran a copy of tests/test_gateway_backup.py from the installed working
directory using temporary HOME and TMPDIR. Six cases passed.

- Lines 78–96 cover D015, D279 and D393. Removing only the evidence
  entry, only the state entry or all entries caused both verification
  and restore to reject the inventory before creating a destination.
- Lines 99–105 cover D278 and D392. Damage to the second newest copy
  preserved all three or four snapshots at keep=2. Lines 47–57 confirm
  that an intact set still prunes the oldest and preserves unrelated data.

These tests used synthetic snapshots. Scheduled production retention
still requires its own receipt.

### Independent recovery from a second backup

The installed gateway backup interpreter at eecd5d09 passed all 42
cases from tests/test_gateway_restore_qualification.py in an isolated
temporary directory. Lines 115–126 preserve the exact bytes, count and
chain head for one and two complete records without a final newline
(D273 and D387). Lines 185–211 now remove the original attachment and
both earlier copies before recovering from the second backup. The new
restore preserved chain continuity and recovered the original bytes.
The damaged first backup still failed validation (D276 and D391).
Only synthetic data was used.

### D044, D045 and D100–D102 installed controller finalization on 16 December

Both reconciliation units selected handoff-a9144051.release-e4l53mat.
The installed scripts/finalize-evidence.py, scripts/finalize_evidence.py,
scripts/validate_contract.py and scripts/run-ansible-snapshot matched
05d0979a byte for byte. The schemas directory also matched. In a disposable
directory with isolated HOME and PYTHONPATH, copies of those installed
files and schemas plus the current test and schema fixtures passed
`python -m pytest tests/test_finalize_evidence.py -q --tb=short`
(33 tests and four subtests). tests/test_finalize_evidence.py:845–869,
972–990,1042–1054 exercise wrong-host success, changed logs, interrupted
execution and failed loop items. This verifies the installed finalizer on
synthetic inputs. It does not certify a live run or independent review.

### D098 and D398 installed bootstrap verification on 16 December

Both controller services use a9144051e28ac31769320b4e880ca6d9ae03bf96.
The installed reconcile_controller role matched 4b6c89a7 excluding Python
caches. The live readiness file matched the recomputed record for both
gateway CAs and both executables. Checkout and version validation passed
(roles/reconcile_controller/files/prepare_snapshot.py:45–66,92–101).

With a copy of the installed role and isolated HOME and PYTHONPATH,
`python -m pytest tests/test_reconcile_reload_gates.py -q --tb=short -k failed_snapshot_never_publishes_and_retry_rebuilds`
passed both cases. tests/test_reconcile_reload_gates.py:191–292 injects
bootstrap and build failures across two revisions. The previous target
survived each failure, retries rebuilt, and subsequent unchanged runs
skipped publication. No failure was injected into the live controller.

### D005 and D159 hosted and local verification on 16 December

[Hosted quality job 153364600028](https://github.com/mikeholownych/homelab-ai/actions/runs/49781199445/job/153364600028)
at 8cdbf08e reported 3,397 passed, two skipped and 210 passing subtests.
The aggregate log did not identify individual cases. The test file,
gateway-artifact.py, Makefile and quality workflow were unchanged through
c6fae4a2. At that revision, with the virtual environment first on PATH,
`.venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short`
passed all 49 cases without skips. Lines 82–120 check matching commits
before each of six mutations, including two hidden from Git status.
The commit verifier is test-only. Both inventory entries use SHA-256.
This result establishes neither gateway activation nor CI for c6fae4a2.

### D100–D102 live finalization on 16 December 2026

Both scheduled reconcile.yml runs had null structured recaps. Reading
the installed scripts/finalize_evidence.py:389–420 discover_recap result
from each run reproduced the exact host and totals in its captured
manifest (tests/test_finalize_evidence.py:992–1019). The controller,
manifest and runner revisions matched a9144051. Neither run was simulated.
Both had exit code zero, complete finalization and zero failed, unreachable,
rescued or ignored tasks. Each run passed `sha256sum --check SHA256SUMS`
for ansible.log, ansible-run.json and manifest.json.

| Host | Run UTC | Completed UTC | OK | Changed | Skipped |
| --- | --- | --- | ---: | ---: | ---: |
| ai-5820-01 | 2026-12-16T160510Z | 16:10:01 | 243 | 1 | 206 |
| ai-ms-s1-max-01 | 2026-12-16T153506Z | 15:39:07 | 170 | 2 | 212 |

This verifies normal log-based finalization. Interrupted and wrong-host
inputs remain isolated tests. Neither run includes the new Loom candidate.

### B13 MS-S1 validation and B11 D030 rollout checks on 16 December 2026

Both controller units loaded f52a640c, the backport of 68b3da26.
The seven backup and watchdog unit checksums were unchanged. The latest
receipts checked at 16:41 UTC still identified a9144051. Scheduled runs
of the new revision require separate verification.

The MS-S1 inputs in inventory/production/host_vars/ai-ms-s1-max-01.yml:41–53
reached the installed aggregator via roles/validation/tasks/main.yml:35–78.
The check reused physical hardware and PCI evidence in a temporary directory.
Required services, recent worker completion and stamp freshness passed.
A repeat with normal role precedence, the snapshot hardware profile and
blocking failures enabled passed all seven Ansible tasks including cleanup.
Vault access remained NOT_TESTED. No new inference request was issued.

The kernel recorded an AMDGPU fault for Loom PID 2496064 at 15:28:59 UTC.
The watchdog requested recovery at 15:29:16 UTC when PID 3626361 started.
The executable and model matched, and the dbef25b6 preflight reported
healthy_gateway_idle. The installed program still had digest prefix
7b397ac4. Recovery does not establish D030 restart behavior.

Both live gateways matched all 48 baseline manifest entries, including
the dependency lock. Their unit and environment files matched the f52a640c
renders by SHA-256. The dbef25b6 gateway render changed only the worker
revision. The 248541b6 render then changed only the gateway digest.
Both candidate controller snapshots passed receipt and systemd checks.
Ansible restored both prior unit files byte for byte in each temporary
rollback rehearsal. Neither candidate was activated on the hosts.

### B14 D173–D179 installed controller and managed hosts, 16 December 2026

Both reconciliation units selected f52a640c. The installed snapshot passed
all 28 tests with `python -m pytest tests/test_model_registry_contract.py -q --tb=short -W error -p no:cacheprovider`.
Effective inventory disabled the registry and declared no models on either
host. The checks below used the installed tasks on ai-5820-01 and
ai-ms-s1-max-01 without enabling the registry or downloading weights.

* D176. The available space measured by roles/model_registry/tasks/disk_budget.yml:2–47
  agreed with `df -B1 --output=avail /var/lib/local-ai/models` within 0.1 GiB
  on each host. With an 80 GiB reserve, the task accepted 0.125 GiB and
  rejected 1000000.125 GiB. The rescue checked the failing task, demand
  and safety floor message. Each host reported 11 successful tasks, one
  expected rescue and zero changes.
* D177 and D178. Under a temporary unprivileged cache with redundant path
  separators, roles/model_registry/tasks/prune_model_revisions.yml:5–40
  kept the older selected `rev` and removed `REV` and `latest` at keep=1.
  Both `a/x` and `b/x` retained their distinct contents. The stamp read by
  roles/model_registry/tasks/read_stamps.yml:2–43 disappeared from the
  refreshed map after moving only `b/x` outside the revision. Each host
  passed 14 tasks including cleanup. Production cache contents were untouched.

### B03 D396 installed retention rehearsal, 16 December 2026

Using the backup service's eecd5d09 interpreter and code, copied the seven
retained snapshots into a private temporary directory under /dev/shm.
An eighth copy duplicated the latest snapshot with a timestamp earlier
than all seven. With this copy designated as published and keep=7,
evaluations/backup_gateway_state.py:96–118 removed only the prior oldest
copy dated 10 December. The published and original latest manifests matched
after verification. The production directory list was unchanged and the
temporary directory was removed. The first scheduled receipt, retention
outcome and restore under this revision still need verification.

### B06 and B15 gateway rollout on 16 December 2026

Both hosts accepted the gateway-only revision `f28f04da` over `f52a640c`.
The release digest was
`8cf2764a7a7e1b719283e79aeedb0f5c2bccbd43a3e5ed1bd8b8ee7f064c6fc5`
in `inventory/production/host_vars/ai-5820-01.yml:361` and
`inventory/production/host_vars/ai-ms-s1-max-01.yml:223` at that revision.
Each run used `ansible-playbook -i inventory/production/hosts.yml playbooks/inference.yml --limit <host> --tags orchestrator`.

| Host | Ansible ok | Changed | Protected processes unchanged during deployment |
| --- | ---: | ---: | --- |
| ai-5820-01 | 112 | 19 | llama-server 716986 and Strata 717199 |
| ai-ms-s1-max-01 | 107 | 19 | Loom 3626361 with unchanged systemd invocation |

Both runs had zero failures, unreachable hosts, rescues or ignored errors.
Each active gateway ran from the inventory release directory with an accepted
receipt and no pending activation. All 48 file hashes matched on each host.
The unit and environment matched their renders. The last 50 journal entries
per gateway contained no errors at priority 3 or higher severity.

Both user reconciliation services loaded the verified `f28f04da` snapshot.
Their timers were enabled and active. Backup and watchdog units retained
their checksums. Scheduled execution under the new pins and the separate
Loom worker upgrade remain open.

### D333 installed gateway replay on 16 December 2026

Ansible resolved each running gateway's working directory, checked its
release ID and all 48 hashes, then ran the installed virtual environment's
Python with a temporary pytest harness and the test file from `8da2b604`.
All 25 tests in `tests/test_orchestrator_observability.py` passed on each
host with warnings treated as errors. Both gateway PIDs stayed unchanged.

At lines 717–750, the two evidence-write failures each left strict health
at HTTP 503 during the failed write and after an incomplete model update.
No request reached the test adapter until the correct model identity
restored HTTP 200 and one successful dispatch. The replay used isolated
runtime instances. It did not inject faults into the serving gateways.

### Installed admission controls on 16 December 2026

Both hosts passed all 59 cases in `tests/test_gateway_fast_admission.py`
from `f03234a6` with warnings treated as errors. The harness checked the
running release directory against inventory and verified 48 hashes before
importing admission and runtime modules from the installed release.
Gateway PIDs 4008912 and 3580388 stayed unchanged.

The budget tests at lines 72–94 used defaults, the environment template
and only the relevant worker and dispatch fields from `f28f04da`.
The wire test at line 115 used in-process ASGI. Lines 207–600 cover drain
serialization, grant revalidation, waiter expiry, cancellation and queue
ordering with synthetic workers. This does not establish live saturation
behavior or production throughput.

### B16 installed cache and outcome replay on 16 December 2026

On each host, the installed gateway passed all 32 runtime cases from
`tests/test_response_cache.py` at `0b74cea1` after verification of the
release directory and 48 file hashes. The first run also collected two
controller tests that failed to import YAML and Jinja2. Repeating with
`-k "not test_loom_"` selected only the runtime cases. Both gateway PIDs
remained unchanged. The fixtures used isolated state and in-memory workers.

On the controller, `.venv/bin/pytest tests/test_response_cache.py -q --tb=short`
passed all 34 cases including the role simulation at line 152 and the Loom
pin check at line 525. These checks cover the proposed worker role in main.
The installed gateway revision `f28f04da` retains the earlier Loom pin.

### B17 installed streaming backpressure on 16 December 2026

Each gateway passed all 49 cases in `tests/test_streaming_backpressure.py`
from `a14298ca` with warnings treated as errors. This covers the regressions
linked to D307, D491–D495 and D497–D498. The harness checked 48 hashes and
imported the stream adapter from the running release directory on each
host. Both serving PIDs stayed unchanged.

The disconnect cases at line 50 used temporary loopback listeners and
synthetic workers. Lines 284–344 check bounded reader cleanup and ordering.
Lines 433–518 check cancellation, deadlines and preservation of terminal
outcomes across close errors. The harness supplied temporary HTTP test
client dependencies. No production inference requests were made.

### B17 installed provider adapter on 16 December 2026

Both hosts passed all 34 cases in `tests/test_gateway_provider_adapter_contract.py`
from `9d8b7b2b` with warnings treated as errors. The file covers D240, D305,
D363, D364, D435, D436, D496 and D499. Lines 228–364 exercise terminal
frames, malformed tool fragments, split and interleaved tool calls, usage
trailers and duplicate fields. The tests used mocked providers and temporary
loopback servers. Each replay verified 48 hashes and loaded the stream
adapter from the installed release. Both serving gateway PIDs stayed unchanged.

### D024 installed timing and quota checks on 16 December 2026

Each host passed all 53 cases in `tests/test_tiered_quotas.py` from
`27ffb38e` with warnings treated as errors. The harness verified all 48
hashes and imported the client registry and runtime from each installed
gateway release. Both serving gateway PIDs stayed unchanged.

The ASGI and synchronous HTTP fixtures used a controlled clock. Lines
498–508 verify that three output frames produce two intervals totaling
six seconds and that the request record matches the histogram average.
The quota tests used temporary usage files and disposable child processes.
No production quota state or live worker capacity was used.

### B18 installed Responses API on 16 December 2026

Each installed gateway passed all 115 cases in `tests/test_responses_endpoint.py`
from `da03d120` with warnings treated as errors. The harness verified all
48 file hashes and imported the Responses and state modules from the running
release directory. Both serving PIDs stayed unchanged.

The in-process ASGI tests cover D002–D004, D006, D312–D315, D365–D368 and
D487–D490. Lines 622–843 exercise unavailable history, partial output,
shutdown, compacted parallel calls, failed persistence and provider errors.
These tests used fixture credentials and temporary state. D483–D486 concern
the separate local failover script and are outside this replay.

### B19 installed client registry and telemetry on 16 December 2026

Each host passed all 33 cases in `tests/test_client_telemetry_api.py`
from `3d695b0d` with warnings treated as errors. This covers D259 and
D447–D451. The harness verified 48 hashes and loaded the client registry
and telemetry modules from each running release directory. Both serving
gateway PIDs remained unchanged.

Lines 529–615 check client isolation, eviction order, retained usage and
credential rotation. Lines 665–818 check telemetry against strict health,
queue totals, record ownership and administrative reload behavior. The tests
used temporary loopback servers and in-process ASGI with fixture clients.
Production credentials were unchanged.

### B17 installed runtime failure on 16 December 2026

**Open for D311, D360 and D434.** Both installed gateways at `f28f04da`
passed 167 of 169 cases in `tests/test_orchestrator_runtime.py` from
`0efb95d4`. Each replay verified 48 hashes before running isolated fixtures.
At lines 1446–1462, `test_unusable_call_identity_or_arguments[calls12]`
returned `ok` for an argument containing 10,000 nested arrays. The contract
requires a blocked result, HTTP 502 and no delivered chunks. The first
status assertion failed, so the later assertions remain unverified.
The local pass does not establish this behavior on the installed interpreters.

Separately, the schema test failed to import `rpds.rpds` from the temporary
controller dependency bundle. Deployment schema validation remains unverified
in this replay. Neither test sent production inference requests.

### B17 portable argument validation candidate on 16 December 2026

The new boundary test at tests/test_orchestrator_runtime.py:1446 failed
at depth 129 before the change and passed at depth 128. With the explicit
pre-decode check, all 171 cases passed locally and on each host using
Python 3.14.4 in the gateway virtual environment. The host harness copied
the deployed packages into temporary storage, replaced runtime.py there
and supplied the CPython 3.14 rpds wheel for schema validation. The original
10,000-array case and the schema test passed. Both gateway PIDs stayed
unchanged. D311, D360 and D434 still require rollout and installed replay.

### B17 installed verification for D311, D360 and D434 on 16 December 2026

The gateway-only backport `74aee9ef` replaced `f28f04da` on T5820 and MS-S1.
Both hosts accepted digest
`aa2ee767507bf83b45b13cbe464029dd7cdf2036cb48085ff493774e2cc4c436`.
The scoped Ansible runs reported 112 and 107 successful tasks respectively,
19 changes each and zero failures. The rendered units and environments
matched. Both GPU workers and Loom kept their process identities. Both
controllers loaded the new snapshot. Scheduled execution remains unverified.

All 171 cases in `tests/test_orchestrator_runtime.py` from `ee8b503c` passed
on each host with warnings treated as errors. The harness checked 48 file
hashes and module origins in each running gateway's release directory.
It used temporary fixtures and the CPython 3.14 schema dependency. It loaded
the installed runtime directly. Gateway PIDs 3727037 and 4100974 stayed
unchanged during replay.

Lines 1446–1478 cover the 128 and 129 container boundary and the original
10,000-array failure. The excessive inputs returned HTTP 502 without tool
delivery or a held slot. The schema check also passed. This resolves the
installed failures recorded above. Independent review remains open.

### B11 D001 and D012 fleet check on 16 December 2026

Both enabled tty1 consoles ran the root-owned mode 0755 binary matching
the verified `74aee9ef` snapshot (SHA-256
`49e9cb91dd9640a08649444ef9ee17cc0051ee4edc704e7452bc2c6215ab1527`).
Neither host had a configured shadow binary or superseded checkout.
Unmanaged vllm-top sessions observed by process metadata were PID 1016294
on T5820 and 2282169 on MS-S1. Neither terminal was accessed.

Both pinned CAs matched. The fleet.json checks from
playbooks/vllm-top-fleet.yml found three workers, three GPUs and zero errors
on each host, with ages of 0.14 seconds on T5820 and 0.13 seconds on MS-S1.
The running publisher and snapshot both report 1.2.4. The publisher
executable instead hashed to
`7f0a979ac3333950c19e9a04d2be7fa091fed56e96a9b18eb0be73417b70374a`.
Its installed ExecStart lacks the quoting at playbooks/vllm-top-fleet.yml:41–55.
D012 requires a publisher update and fresh delivery checks. This read-only
inspection did not exercise removal of files on production hosts.

### B11 D012 installed publisher verification on 16 December 2026

The production inventory did not select localhost. From the verified
`74aee9ef` snapshot, the publisher-only invocation was
`ansible-playbook -i localhost, -e "ansible_python_interpreter=$PWD/.venv/bin/python" playbooks/vllm-top-fleet.yml --limit localhost`.
It reported seven successful tasks, three changes and zero failures.
The previous binary, unit and CA files were backed up before the change.

At 17:37:42 UTC the enabled publisher started as PID 1606191. Its running
executable matched the snapshot byte for byte. ExecStart quoted both paths
as specified in playbooks/vllm-top-fleet.yml:41–55. The last 50 entries
requested returned 25 with no error priorities. Both fleet files postdated
the restart. T5820 and MS-S1 reported ages of 3.70 and 3.64 seconds,
respectively, each with three workers, three GPUs and zero errors.
Managed tty1 PIDs 3905188 and 1741325 and unmanaged PIDs 1016294 and
2282169 were unchanged. No remote console role ran.

### B11 D001 managed console convergence on 16 December 2026

From the pinned `74aee9ef` snapshot, two runs of
`ansible-playbook -i inventory/production/hosts.yml playbooks/vllm-top-fleet.yml --limit ai-5820-01,ai-ms-s1-max-01`
passed the feed checks and reached roles/vllm_top_console/tasks/main.yml:75–140.
Each run reported 10 successful tasks on T5820 and 12 on MS-S1 with
zero changes, failures or unreachable hosts. No shadow copies or old
checkouts were present. Actual file removal and archival remain covered
by the disposable fixtures at tests/test_gateway_release_identity.py:199–260.

Both tty1 services stayed active with PIDs 3905188 and 1741325. Their
journals returned five and ten entries respectively with no error priorities.
The unmanaged processes 1016294 and 2282169 retained their original terminals.

### B11 D160–D162 Strata service on 16 December 2026

On T5820 at controller revision `74aee9ef`, inventory selected the enabled
legacy mapping at roles/strata_worker/tasks/main.yml:22–41. Six read-only
Ansible tasks passed with zero changes. The CLI digest matched. Check-mode
previews at roles/strata_worker/tasks/instance.yml:68–96 matched the installed
configuration, expert profile and unit. No restart marker was present.

An initial check incorrectly expected the GPU child to own the listener.
The enabled service parent 716954 owned 127.0.0.1:8001 and its child 717199
held /dev/dri/renderD129 in the same systemd control group. The effective
startup timeout was 15 minutes. One direct execution of the readiness shell
at instance.yml:182–199 required HTTP 200 and the configured model ID and
passed. No cold start, retry sequence or live drain recovery was triggered.

### B11 D163–D167 and D416–D420 installed controls on 16 December 2026

Five read-only Ansible tasks passed on T5820 with zero changes. The unit
preview at roles/llama_cpp_container/tasks/main.yml:175–188 matched. The
enabled GPU 0 service retained PID 716962 and llama-server 716986 held
renderD128. Strata retained PIDs 716954 and 717199. The runtime user owned
the nonempty mode 0400 worker key. The drain credential was present, drain
was enabled, force restart was off and no pending marker or retired paths
were present. One gateway-user probe from tasks/start_worker.yml:157–180
required direct HTTP 200 on loopback port 8002 and passed.

The container role, gateway, runtime and contract matched the pinned
`74aee9ef` tree. With the updated tests at `0f84b01a`,
`.venv/bin/python -m pytest tests/test_worker_drain_contract.py -q --tb=short -W error`
passed all 32 cases. Drain transitions, key replacement, restart, retirement,
GPU lending and failed slot persistence were exercised in fixtures only.

### B11 D037–D039 inference service applicability on 16 December 2026

Effective inventory at `74aee9ef` disabled the inference_service role on
both hosts. Read-only Ansible checks found the inventory retirement targets
`aihost-llama-worker1.service` on T5820 and `llama-hip-qwen3-8-27b.service`
on MS-S1 inactive with LoadState=not-found, MainPID=0 and no unit file or
symlink at the configured path. The separate MS-S1 rollback definition
`aihost-gufo-worker.service` remained loaded, disabled and inactive.

The pinned role matched main at `f8c0d342`.
`.venv/bin/python -m pytest tests/test_single_host_qualification.py -q --tb=short -W error`
passed all 80 cases. Credential restart intent, model identity, direct
HTTP readiness and failed retirement were exercised in fixtures. No
enabled worker in this role required a live model probe. No services changed.

### B12 D413–D415 candidate cleanup on 16 December 2026

The active T5820 controller snapshot matched 74aee9ef byte for byte for
playbooks/candidate.yml, roles/llama_cpp_container/tasks/main.yml and
inventory/production/host_vars/ai-5820-01.yml. Candidate profiles, retired
names and production workers matched 6a96898f. Read-only Ansible checks
of all five profile units and both retired units from inventory lines
755–960 found LoadState=not-found, ActiveState=inactive, MainPID=0 and
no file or symlink under /etc/systemd/system for each.

The whole file reached 150 seconds after seven dots (exit 124).
`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_candidate_failure_execution.py -q --tb=short -W error -k 'invalid_lender or gateway_count or production_profiles or candidate_retirement'`
passed four tests and nine subtests with eleven deselected. Stop failures,
inactivity checks and gateway counts during rescue were exercised in
fixtures. The live observation establishes current cleanup only. Fresh
baseline and restoration receipts remain outstanding.

### B12 recovery receipt validation on 16 December 2026

The T5820 controller's active.json referenced 0eee2ca26e454c83ab471467a84fd07a
with phase restored_verified and verifier exit 0. Both receipts were from
26 November on gateway 957a01d4. Each had two completions, no replaced_model
and no observed_model fields. Calling verified_evidence directly from the
pinned 74aee9ef controller returned False for both baseline.json and
restored.json (evaluations/engx/candidate_recovery.py:75–129). Neither
receipt qualifies the current release. Both files were preserved.

The pinned recovery module and playbooks/candidate.yml matched c330e62d.
`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_candidate_recovery_transaction.py -q --tb=short -W error -k 'production_evidence or production_verifier or rejected_baseline or verification_failure_blocks or recovery_refuses or no_matching_hosts'`
passed seven tests and thirteen subtests with fifteen deselected. Recovery
after failed verification was isolated. A current production baseline
must pass before a swap can supply new restoration evidence.

### B12 T5820 production baseline rejection on 16 December 2026

On controller 74aee9ef, a standalone qwen36-lead baseline using
playbooks/verify_candidate_restoration.yml with retries reduced to zero
in a private copy passed appliance, model discovery and admission checks.
The first completion reached engineering/qwen4-loom via engineering/lead.
It stopped with 386 content characters and zero separate reasoning
characters. The exact READY check at evaluations/engx/verify_production_gateway.py:74–89
rejected it (request SHA-256 e124b0ac93af6c61844d7c818fa815b9d0473e2ea80472e5541defcae1a7330d).
The four requests ended before deep and direct inference. No baseline
receipt was written and no swap ran. Recheck lead response handling before
attempting the transaction. The response length alone cannot identify a cause.

### B12 Loom response comparison on 16 December 2026

One appliance health check and four uncached TLS completions used the
pinned verifier's headers and settings (evaluations/engx/verify_production_gateway.py:23–29,69–74).
With a new shared probe ID the original system and user messages returned
exact READY on both engineering/lead and engineering/qwen4-loom.
Removing the system message on lead produced 421 characters without
READY. The single user prompt from roles/inference_health/files/watchdog.py:157
returned exact READY on lead. All four reported engineering/qwen4-loom,
stop and zero separate reasoning characters. No output contained think tags.

These observations rule out a persistent failure of the lead alias.
The probe ID differed from the rejected baseline, so the comparison
cannot distinguish input sensitivity from intermittent worker behavior.
No production receipt was issued. Retain the strict check and the unique
probe ID. Do not substitute the simpler prompt to obtain a passing result.

### B12 identical-input replay on 16 December 2026

After one appliance check, seven uncached lead completions alternated
two payloads with the same fresh probe ID, starting with the verifier
messages at evaluations/engx/verify_production_gateway.py:69–74.
All returned one engineering/qwen4-loom choice with stop and zero
separate reasoning characters. SHA-256 prefixes below cover the serialized
HTTP body and reply content respectively.

| Messages | Requests | Request prefix | Response prefix | Exact READY |
| --- | ---: | --- | --- | ---: |
| System and user | 4 | 09de7d2466ccf731 | e4ff2d6a41777224 | 0/4 (320 characters each) |
| Same user message alone | 3 | 4f5bf0cd4f5dc771 | c2e3ac47f4a32546 | 3/3 |

Identical inputs produced identical outputs within this sample. The
previous comparison had the opposite outcome with another probe ID.
Neither prompt form reliably establishes readiness across IDs. Preserve
the verifier and compare fresh IDs after the guarded Loom update.

### D030 staged Loom takeover and rollback checks on 16 December 2026

The b67a266d controller snapshot passed readiness validation. Both rendered
controller units passed systemd-analyze verification and isolated Ansible
rollback to the installed 74aee9ef units. The gateway artifact manifest
remained identical (aa2ee767). Read-only Ansible SHA-256 checks matched
the live gateway.env and systemd unit on both hosts to 74aee9ef. The
b67a266d renders changed only the Loom card revision in each gateway.env.
The MS-S1 service matched the candidate template after removal of the
new revision comment and revision-specific model directory suffix.
No managed files changed.

With s pointing to the built b67a266d controller snapshot,
`PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest "$s/tests/test_hrx_loom_takeover_preflight.py" -p no:cacheprovider -q --tb=short -W error`
passed all ten cases. These tests do not establish live idleness or
authorize a new worker PID baseline. Worker activation, live recovery and
post-activation checks remain open.

### B13 D087–D088 CPU discovery rollout and D095 manifest on 16 December 2026

Both installed CPU helpers still matched the parent of b57e9925 (66cf7f73).
The collectors remained current (acb4d238). Ansible backed up and replaced
only /usr/local/libexec/local-ai-set-cpu-power from controller 74aee9ef.
Both installed SHA-256 values matched
5eca468c262683aa5cb383a0b5e960fc4df65b9f5c8c164c7c0bce71955ac1d5.
A second copy changed neither host. Missing online CPU discovery now
fails even for EPP alone (roles/os_tuning/files/set_cpu_power.py:44–47).

On T5820, `/usr/local/libexec/local-ai-set-cpu-power --validate --governor performance --epp performance`
matched both attributes on all eight online CPUs with zero writes.
MS-S1 baseline manages neither attribute (profiles/tuning/baseline.yml:15–16).
`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_tuning_contract.py -q --tb=short -W error`
passed 48 tests. `python3 kernel/checksums/validate_checksums.py` verified
the two config fragments and metadata template in the tracked manifest.
This covers inputs only. No kernel image was installed or verified.

### Installed gateway test evidence correction on 16 December 2026

An audit of retained disposable gateway probe playbooks and logs found
twelve runs with test passes and two malformed-checksum warnings per run
(one per host). The indented manifest checked the dependency lock alone.
The affected runs covered nine distinct test files including retries.
Their pytest outcomes stand, but the inline checks do not prove package
identity. The separate release acceptance playbook used an unindented
manifest. The failed enterprise collection was superseded by the strict
B15 run recorded in 2026-12-15-b15-eligibility.md:193–210.

The 74aee9ef artifact tool regenerated 48 entries for aa2ee767. The list
matched the deployment manifest exactly. Only orchestrator_runtime/runtime.py
differed from f28f04da. From the pinned controller,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.WKIErNSIPD/probe.yml`
ran `sha256sum --strict -c --quiet` before and after the isolated
test_orchestrator_runtime.py replay. Both hosts passed all 171 tests
with warnings as errors. Both checks passed on both hosts without warnings,
and gateway PIDs 3727037 and 4100974 remained unchanged.

All nine affected files passed strict replay. See the quota verification below.

### B09 and B15 strict admission replay on 16 December 2026

From controller 74aee9ef,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.rmrPvLKUY7/probe.yml`
passed all 59 tests in tests/test_gateway_fast_admission.py on each host
using the installed admission and runtime modules, disposable state and
inventory limits from the pinned controller. This included drain failure
and serialization (lines 185–207), changed grants and shadow dispatch
(lines 308–429) and queue contention (line 566). The regenerated aa2ee767
manifest passed strict verification of all 48 entries before and after
each run without warnings. Gateway PIDs 3727037 and 4100974 were stable.
No live queue or drain state was changed.

### B15 strict observability replay on 16 December 2026

From controller 74aee9ef,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.A6VJaoroG4/probe.yml`
passed all 25 tests in tests/test_orchestrator_observability.py on each
installed gateway with warnings treated as errors. Lines 672–789 cover
stale and expired workers, serialized health updates, capacity mismatch
during evidence failures, drain readiness, clock changes and recovery
commands. The harness checked release-local capacity and runtime imports.
All 48 aa2ee767 manifest entries passed strict SHA-256 verification before
and after both runs. Gateway PIDs 3727037 and 4100974 stayed unchanged.
Worker failures and recovery were simulated in disposable state.

### B17 strict streaming replay on 16 December 2026

From controller 74aee9ef,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.I7eifr9Ml5/probe.yml`
passed all 49 tests in tests/test_streaming_backpressure.py on each
gateway with warnings treated as errors. The harness verified the loaded
stream adapter and runtime paths against the running release. Cases at
lines 330–647 exercised queue order, cancellation, partial output,
deadline handling and capacity accounting with isolated providers.
All 48 aa2ee767 manifest entries passed strict SHA-256 checks before
and after each run. Gateway PIDs 3727037 and 4100974 remained unchanged.

### B16 strict response cache replay on 16 December 2026

From controller 74aee9ef,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.3n2arlaU1d/probe.yml`
passed 32 tests in tests/test_response_cache.py on each installed gateway
with two Loom role tests deselected. Coverage included concurrent feedback,
replay and session-scoped canary isolation (lines 473–523). Both gateways
loaded release-local cache and runtime modules. All 48 aa2ee767 entries
passed strict SHA-256 checks before and after each run. Gateway PIDs
3727037 and 4100974 remained unchanged.

At 67127e36, `PATH="$PWD/.venv/bin:$PATH" timeout 160 .venv/bin/python -m pytest tests/test_response_cache.py -q --tb=short -W error -k test_loom_`
passed the two remaining tests with 32 deselected. Restart notifications
and package identity were verified locally without a live worker restart.

### B17 strict provider adapter replay on 16 December 2026

From controller 74aee9ef,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.XmwtjXDrSa/probe.yml`
passed all 34 tests in tests/test_gateway_provider_adapter_contract.py
on each gateway with warnings treated as errors. Lines 228–348 exercised
terminal choices, fragmented tool calls, usage trailers and duplicate
provider fields using simulated responses. The harness verified release-local
stream adapter and runtime imports. All 48 aa2ee767 manifest entries passed
strict SHA-256 checks before and after each run. Gateway PIDs 3727037
and 4100974 remained unchanged.

### B19 and B22 strict client telemetry replay on 16 December 2026

From controller 74aee9ef,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.56TO9FhK2i/probe.yml`
passed all 33 cases in tests/test_client_telemetry_api.py on each
gateway with warnings treated as errors. Lines 607–818 cover client
reload and usage continuity, request ownership, queue totals, stale
workers and freshness before the first sample. Tests used isolated
client data and left production credentials unchanged. The harness
verified release-local clients, telemetry and runtime imports and all
48 aa2ee767 checksums before and after testing. Gateway PIDs 3727037
and 4100974 remained unchanged.

### B18 strict Responses API replay on 16 December 2026

From controller 74aee9ef,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.CU46BKlvKx/probe.yml`
passed all 115 tests in tests/test_responses_endpoint.py on each gateway
with warnings treated as errors. Lines 611–834 cover unavailable history,
partial output, shutdown, compacted parallel calls and storage failures.
The tests used isolated fixtures. The harness checked release-local
Responses, state, session affinity and runtime imports. All 48 aa2ee767
manifest entries passed strict SHA-256 verification before and after each
run. Gateway PIDs 3727037 and 4100974 remained unchanged.

### B08 strict quota verification on 16 December 2026

From controller 74aee9ef,
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.fmxBQh8pXW/probe.yml`
passed all 53 tests in tests/test_tiered_quotas.py per gateway with warnings
treated as errors. Lines 419–716 cover stream timing, refill, concurrent
publication and rotation. Both hosts reported zero changes.

Across the nine affected archives, 571 tests passed per gateway. Archived
test files matched the checkout. Each run verified the same 48 aa2ee767
manifest entries before and after pytest. Gateway PIDs 3727037 and 4100974
remained unchanged. This closes the checksum evidence gap for these runs.

### Scheduled reconciliation after the 74aee9ef rollout, 16 December 2026

The T5820 timer fired at 18:01:04 UTC. Receipt
`ai-5820-01/2026-12-16T180111Z` passed `sha256sum --check SHA256SUMS`.
The manifest and Ansible run both matched the controller checkout at
74aee9ef. The non-simulated reconcile.yml run targeted only ai-5820-01,
exited zero and finalized at 18:05:56 UTC, matching systemd.

MS-S1 remains open. At 18:18 UTC systemd reported exec-condition and the
latest receipt, `ai-ms-s1-max-01/2026-12-16T163032Z`, recorded a9144051.
That receipt predates the rollout and fails the current revision check.

### B23 operator journal delivery on 16 December 2026

`cmp scripts/aiops-loop ~/.local/bin/aiops-loop` passed for the command
loaded by aihost-loop.service. For all ten .done markers with change
times since midnight UTC, the complete message matched a record from
`journalctl --user -u aihost-loop.service --since '2026-12-16 00:00:00 UTC' -o json --no-pager`
within two seconds of the marker change. No .pending files remained.
scripts/aiops-loop:23–28,66–71,126–133 route messages to the journal
when no endpoint is supplied and rename completed notifications after
delivery. This verifies local journal delivery only. Independent outage
notification and external webhook receipt remain unverified.

### D462 live outage evidence on 16 December 2026

`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.LPc2tn1DRT/read.yml`
passed on grafana with zero changes. The installed reporter matched
roles/observability/files/notify-outages.py (SHA-256
3a56a593cdb260ac820fb37efeb5e9bc041f93e3b39308610afca29129ff0d51).
The retained aihost-outages.service journal since December 15 contained
no matching FIRING or RESOLVED transitions (lines 40–51). Its destination
is the local journal (roles/observability/templates/aihost-outages.service.j2:11–17).

One VMAlert metrics read showed 2312 alerts sent, 10 dial errors across
29 dials and zero connection read or write errors. These cumulative
counters describe the separate notifier and cannot date the failures or
establish receipt during an outage. No notification was triggered.

### D462 notifier failure window on 16 December 2026

The Grafana task in
`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.TJMEvvqvNU/read.yml`
found ten connection refusals between 05:22:42 and 05:27:27 UTC on
14 December in the current VMAlert invocation. The count matches the ten
dial errors. No later refusal appeared in the sampled 2000 journal records.
The gateway task failed because journalctl returned 1 for the webhook
filter. A diagnostic rerun with /tmp/tmp.I5TDijGbf6/read.yml confirmed
empty output and stderr, and found 29 incident files, most recently
modified at 17:37:04 UTC on 16 December. Local traces also feed this
store (orchestrator_runtime/aiops.py:80–92), so these timestamps alone
cannot prove webhook recovery. Both reads made zero host changes.

### VMAlert webhook recovery confirmed on 16 December 2026

`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.tVPsKh3WcY/read.yml`
passed with zero changes. Eight T5820 event keys matched SHA-256 over
the empty trace identifier, historical ALERTS_FOR_STATE labels excluding
__name__, and UTC firing timestamp serialized with sorted JSON keys.
Local traces use a filename instead (orchestrator_runtime/aiops.py:73–79,90–97).
Four AIHostRapidMemoryClimb events matched at activation plus 300 seconds
and four AIHostGTTHeadroomPredicted events at activation plus 900 seconds
(roles/observability/templates/vmalert-recording-rules.yml.j2:391–408).
Matches span 02:30:00 to 17:35:30 UTC on December 16. Two synthetic canary
events were excluded. This establishes delivery after the December 14
refusals. D462 still needs evidence for the independent outage reporter.

### D462 installed reporter replay and outage timeline, 16 December 2026

`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.i6aAoSn2Uz/read.yml`
passed on Grafana with zero changes. VictoriaMetrics ALERTS since December
14 showed 28 firing gateway samples, all on December 14. The latest was
06:20:30 UTC. The installed script's birth time was December 15 at 13:43:55
and systemctl showed the timer active since 13:44:02 UTC that day. Later
pending samples through December 16 at 17:31 UTC did not reach firing.
Both rules require one minute (roles/observability/templates/vmalert-recording-rules.yml.j2:197–209).

The checksum-verified installed command ran five times against a loopback
fixture with temporary state and captured output. Using historical labels
for two gateways and one target, simulated pending, firing, repeated firing,
clear and repeated clear emitted respectively 0, 3, 0, 3 and 0 messages.
Exact instances and priority prefixes matched and persisted state ended
empty (roles/observability/files/notify-outages.py:40–51). This verifies
the installed transition logic without a gateway. Live journal delivery
during a post-install outage has no observed firing event to check.

### D462 installed journal delivery on 16 December 2026

`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.1S8ZL0eAuX/check.yml`
passed on Grafana. Transient unit d462-test-111ce6cf92 ran the verified
installed reporter four times in a private network with only a loopback
VMAlert fixture. It used the dynamic user, journal output, priority parsing
and address restrictions from roles/observability/templates/aihost-outages.service.j2:6–16
with a temporary runtime directory in place of production state.

Two firing responses followed by two empty responses produced exactly two
stdout records in the system journal for this unit. FIRING had priority 2
and RESOLVED had priority 5, both for OrchestratorGatewayDown instance
d462-test.invalid. The runtime directory was removed. This demonstrates
independent journal delivery without gateway access under simulated outage
conditions. No production outage or external notification was triggered.

### Grafana host-key bootstrap rehearsal on 16 December 2026

`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.wrjdFNmmJZ/check.yml`
passed on grafana with zero changes. Both consumers were active, the
secrets service was absent and /run was tmpfs. The encrypted archive and
runtime directory were absent. Legacy admin.env was root-owned mode 0600.

In a private mount namespace with a temporary tmpfs over /var/lib/systemd,
systemd-creds 259 created its first host key and sealed two dummy files
using roles/vault_secrets/tasks/main.yml:49–64. Archive comparison and
byte comparisons after extraction passed. Decryption with a wrong
credential name failed as expected. The real host key was absent before
and after. This exercised bootstrap only. The production rotation still
requires a scoped read/update token (scripts/vault-observability-setup.py:112–128).

### Vault recovery binary identity on 16 December 2026

`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.wTtB5bJVWz/pin.yml`
passed on vault-vm with zero changes. The cached Linux amd64 2.1.1 archive
matched the SHA-256 pin at roles/vault_server/defaults/main.yml:5–9.
Its vault member and the running executable both hashed to
9884f0701448caa8b466b8360d1113dc7e1289596d3a8715b3231d08243046a5.
The process executable and /usr/local/bin/vault shared the same inode
before and after verification. The version command reported Vault v2.1.1
and the service PID remained stable. This establishes the source binary
for the isolated restore described at docs/security/issue-4-vault-gap-and-design.md:111–123.
No snapshot was applied.

### MS-S1 Loom staging checks on 16 December 2026

`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.vsLDme9weR/cache.yml`
verified the installed chat tokenizer, BF16 projector, Q8_0 MTP and Q4_K_M
model by size and SHA-256 against the b3db17de asset lock. The 807a999f
and b3db17de lockfiles both hashed to
ce8cb7f65cafbda3a9c30d2bf84ae7799dab306a83d3cb8183c5a327f32fe43a.
The alternate Q4_K_M MTP is outside the chat selection. This does not
verify the new program or guarantee cache reuse during loom-fetch
(roles/hrx_loom/tasks/main.yml:207–237).

With candidate b67a266d the watchdog probe and both rendered watchdog
units matched MS-S1 in check mode. All four tests in tests/test_loom_watchdog.py
passed. The rendered worker unit matched the installed unit after removing
the revision comment and directory suffix. Both retain 127.0.0.1:18080
and 52613349376 memory bytes. No worker restart or transfer was initiated.

### Scheduled reconciliation verified on both hosts, 16 December 2026

MS-S1 receipt `ai-ms-s1-max-01/2026-12-16T183329Z` finalized at 18:37:47
UTC. The service exited successfully at 18:37:48 UTC. This supersedes the
earlier skipped invocation. Both this receipt and T5820 receipt
`ai-5820-01/2026-12-16T180111Z` passed `sha256sum --strict --check SHA256SUMS`.
Each manifest and Ansible run matched its controller checkout at
`74aee9efaa273696c672fa4cc98e02e4e7b3de46`. Each non-simulated reconcile.yml
run targeted its own host, exited zero and finalized as complete.
This closes scheduled reconciliation for 74aee9ef only. The staged Loom
revision b67a266d was outside these runs.

### B12 candidate failure execution replay on 16 December 2026

At dfa89489, `PATH="$PWD/.venv/bin:$PATH" timeout 360 .venv/bin/python -m pytest tests/test_candidate_failure_execution.py -q --tb=short -W error -n 3`
passed all 15 tests and 15 subtests in 99.88 seconds (exit 0).
This resolves the incomplete 150-second run. The localhost fixtures
copy the production play and substitute roles (tests/test_candidate_failure_execution.py:25–45).
Controller interruption and explicit recovery were exercised locally
(lines 310–345). Fresh live baseline and restoration receipts remain open.

### B04 synthetic Vault Raft recovery on 16 December 2026

The Vault 2.1.1 archive matched roles/vault_server/defaults/main.yml:5–9
and the executable matched the SHA-256 recorded above for vault-vm.
A disposable Ubuntu 6.8.0-155-generic initramfs guest reported only lo.
The guest used two sequential single-node Vault servers with distinct
empty Raft directories, independent single-share initialization and
loopback HTTP. Both reported sealed after initialization and became
active after unseal. The source wrote a KV marker, saved a snapshot,
overwrote the marker and read back the new value before shutdown.
The target accepted the synthetic snapshot via snapshot-force, resealed,
then accepted the source unseal key. The health endpoint returned HTTP
success with initialized true, sealed false and standby false. Reading
the marker with the source token returned the original value.
Only phase names and the PASS-restored result were emitted by the drill.

`timeout 210 qemu-system-x86_64 -accel tcg -cpu max -smp 2 -m 3072 -nodefaults -nic none -display none -serial stdio -no-reboot -kernel os/boot/vmlinuz-$(uname -r) -initrd initrd -append 'console=ttyS0 quiet panic=1'`
exited zero with the temporary fixture. This exercises Vault mechanics only.
Production recovery still needs the approved VM, persistent storage, TLS,
custodian ceremony, real backup and application, policy, auth and audit
checks in docs/security/issue-4-vault-gap-and-design.md:111–123.

### B04 synthetic authorization and audit recovery on 16 December 2026

The preceding QEMU command with an extended temporary guest fixture exited
zero with PASS-restored after the audit assertions. The source enabled a
file audit device and AppRole and issued synthetic role credentials before
snapshot creation. After source shutdown the fixture moved its audit log
aside. On the restored target the reader ACL text matched the source, the
AppRole mount and file device were present, and login with the original
role credentials issued a token carrying only the reader policy. That token
read the pre-snapshot value, received HTTP 403 on update and read the same
unchanged value again. The new log contained a login response, a read
response matching the request ID and an update error for the fixture key.
This covers synthetic local audit delivery only. The production checks at
docs/security/issue-4-vault-gap-and-design.md:111–123 remain open.

### D294 installed AppRole verification on 16 December 2026

At 3915c32f, `PATH="$PWD/.venv/bin:$PATH" timeout 180 .venv/bin/python -m pytest tests/test_ops_dr.py -q --tb=short -W error -k 'backup_approle or post_init'`
passed three tests with 17 deselected. The isolated play used a synthetic
handoff and simulated export for partial delivery and interrupted retries.
A separate read-only controller check found both installed AppRole files
and .verified-pair were nonempty regular root:root files with mode 0400.
Recomputing the receipt from the two file checksums in role order matched
the installed receipt (roles/vault_snapshot_backup/tasks/main.yml:118–156).
No credential or checksum was logged. The backup unit reported success
at 00:08:52 UTC. This checks the installed pair and previous service result.
No new export or production interruption was performed.

### Compression fallback under automatic routing

Given a MiniCPM5 compression helper returning provider error 400,
both the default and maximum reasoning profiles must dispatch exactly
one parent request with the untouched tool history. The maximum profile
must exercise Deep as the parent. Count calls across all adapters.
XERJ ahb07drain82173 located the import near runtime.py:27. Current
orchestrator_runtime/runtime.py:1535–1547 dispatches the helper separately
and orchestrator_runtime/tool_compression.py:54–56 preserves the history.

At 0b601253 the added maximum-profile case reproduced the one-call
assertion from run 49774910093. The revised test observed MiniCPM5
then Deep and verified the original history at dispatch and on return.
The historical run did not record the parent worker, so its route is
unconfirmed. Both focused cases passed and
`.venv/bin/pytest tests/test_orchestrator_runtime.py -q --tb=short`
passed 172 tests. No production routing changed.
