# B01 • Release verification

Batch contract and register references are in the local planning documents dated 2026-12-15 under B01.

## D005 and D159

Given a resolvable commit prefix and a matching release directory, when CI checks production inventory, accept identical gateway module trees and the exact dependency lock. Reject changed, removed or additional shipped files including untracked files. Ignore Python caches and unrelated paths. Missing history or a failed Git comparison must fail verification. Preserve manifest-addressed verification for both hosts. The check reads the checkout without changing deployment state. Block promotion on disagreement and revert the verifier change if either identity format regresses.

## Other B01 acceptance examples

- D154 and D157 require clean environment checks against the declared installation inputs before accepting deployment dependencies.
- D155 requires observable enforcement on a disposable target and no changes on a second pass.
- D156 requires a failed cleanup to remain retryable until confirmed absent.
- D158 requires a retry after interrupted source installation to recover an unsealed directory without overwriting a sealed release.

## Evidence at 6133646 plus working changes

D005 and D159 both cite the same undefined name at the original line 39. Both reach the same commit comparison. The four variants of `tests/test_gateway_release_identity.py:73` exercise this branch against a temporary Git history. Running `.venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short` produced four NameError failures and three passes before the change, then seven passes. State is Green pending review. No runtime files changed.

XERJ indexing under `ahfix6133646b0155ec6b` stalled and the isolated retry under `ahfix6133646b01isol` timed out. No search result was verified. Repeat `def manifest` and `search "manifest digest"` after recovery. Local references checked directly were `roles/orchestrator_gateway/files/gateway-artifact.py:8–22` for shipped paths and `tests/test_gateway_release_identity.py:42–54` for the comparison. The manifest includes nontracked additions, so the comparison checks membership as well as tracked changes.

## D154

Given a fresh Python 3.12 environment with only the quality job's hashed requirements, the provider contract file must collect and exercise both server engines without skipping ASGI or importing packages from the developer environment. Keep shared controller pins intact. Dependency conflicts or missing hashes block promotion.

At 6133646 plus working changes, installing only requirements.txt in an isolated Python 3.12 environment yielded a Starlette collection error at `tests/test_gateway_provider_contract.py:8`. With the additional hashed wheels, pip check passed and `python -m pytest tests/test_gateway_provider_contract.py -q --tb=short` passed all 34 cases. The quality workflow at `.github/workflows/quality.yml:40` and local bootstrap at `Makefile:44` use the same inputs. The wheel reference is `requirements-gateway-test.lock:3–34`. Shared pins remain controlled by requirements.txt. State is Green pending review and CI. XERJ search timed out, so these references were verified directly.

## D155

Given a temporary sysctl drop-in with an obsolete managed key and an unrelated entry, the real memory enforcement task must remove only the obsolete key. Require a positive first change count, exact expected bytes after each run and zero changes on the second pass. Keep discovery smoke separate. No privileged writes or live kernel settings are required.

D155 Green pending review. At 6133646 plus working changes, tests/test_tuning_contract.py:408 failed against the old smoke-only script. The replacement uses roles/os_tuning/tasks/apply_memory.yml:20–31. Direct execution of scripts/check-tuning-idempotency reported changed=1 then changed=0 with both file comparisons passing. The targeted file passed 34 tests with one hardware-dependent skip. This verifies stale policy cleanup only. XERJ indexing timed out under ahfix6133646tune7647f2, so the task reference was verified on disk.

## D156

After forced removal, require explicit Docker inspection evidence that the named object is absent. A surviving container, transport failure, unrelated missing object or timeout must leave cleanup retryable. A subsequent successful cleanup makes later calls no-ops. Use scripted subprocess responses without a Docker daemon.

D156 Green pending review. XERJ prefix `ahfix6133646docker9bc6` indexed the original cleanup excerpt at 6133646. After service recovery, `xerj def cleanup` located excerpt line 17, corresponding to tests/integration/baseline_container_harness.py:67. Search for `DockerBaselineHarness cleanup` located the constructor and retry registration at lines 52–61. The first four regressions failed before the change. After adding the named absence check and an additional removal failure test, `.venv/bin/pytest tests/test_ci_harness_images.py -q --tb=short` passed six tests. No live Docker operations were used.

## D157

Given a clean Ubuntu x86_64 CPython 3.14 environment installed solely from the production lock with binary wheels and required hashes, verify the gateway can authenticate a valid RS256 client and reject an expired token. No test dependencies or persistent keys. The lock must include the complete crypto dependency chain and both host release directories must match its new artifact digest. Block promotion on failure and retain prior immutable releases for rollback.

D157 Green pending CI and installed acceptance. At 6133646, XERJ prefix ahfix6133646jwt157 with def _resolve_jwt_algorithms and search "manifest lock" identified orchestrator_runtime/clients.py:78–92 and roles/orchestrator_gateway/files/gateway-artifact.py:11–22. The initial lock lacked three pins and a clean CPython 3.14.3 installation lacked the RS256 algorithm. A fresh install with --require-hashes --only-binary=:all: passed pip check and python -B -m tests.gateway_production_auth_probe for valid and expired tokens. The release identity file passed all eight tests. Both inventory hosts now reference artifact f6edb843ed6ad971781f50d9a695303b4dedb57c1b43dc3fe68562d1ccedaf88. No deployment performed.

## D158

Given an interrupted installation without ARTIFACT.json, permit only a subset of the controller manifest with byte-identical files and a matching release marker if present. Reject conflicting files, symlinks and differing seals before source installation. A sealed release must already be complete. Require exact verification of staged content before publishing the seal. On failure leave the previous activation unchanged and retain the partial directory for inspection or retry.

D158 Green pending review and deployed evidence. On 6133646 plus working changes, XERJ prefix ahfix6133646stage158 resolved manifest at roles/orchestrator_gateway/files/gateway-artifact.py:11. Search for existing_manifest found no task passage. Verified the role directly at roles/orchestrator_gateway/tasks/main.yml:531–545 and 793–806. Two regressions failed before implementation. All ten tests in tests/test_gateway_release_identity.py passed afterward. The syntax fixture lacked an inference host. Isolated Ansible execution with the helper path redirected to the checkout passed preflight on partial content and both read-only verification commands on complete content. No host installation or activation was exercised.

## Integrated source check after B23
At 6133646 plus working changes, XERJ batch search for manifest under ahfix6133646stage158 returned gateway-artifact.py. Confirmed roles/orchestrator_gateway/files/gateway-artifact.py:9–34 includes all three source trees and the lock. Both host cases at tests/test_gateway_release_identity.py:23–39 failed on stale cf56ed0a pins. Regenerated the ID and release directory in inventory/production/host_vars/ai-5820-01.yml:361–363 and ai-ms-s1-max-01.yml:210–212 using digest 4e8458ad796bf3474374fe6f87847f0d2975ea9fa632d40a7fbae3cdd8a477be. All 13 tests passed with the same command. These are desired inventory values only. Recompute after further shipped source edits.

### D158 current artifact replay

Given the controller manifest and either inventory release, copy the listed files and lock to temporary storage. Verify the complete stage before sealing. Two subsequent preflight and verification passes must preserve the seal. A changed lock must fail preflight. XERJ query `manifest` under ahfix6133646stage158 located the baseline helper at gateway-artifact.py:11. Current copy and seal inputs follow roles/orchestrator_gateway/tasks/main.yml:546–573,793–813.

## D158 follow-up on staging path types

Reject a directory in place of an expected file and any special file in a
module, lock, release marker or seal before reading it. A FIFO with no writer
must produce a prompt failure. Preserve valid partial module directories.
XERJ def manifest and search "manifest digest" under ahfix6133646stage158
resolved gateway-artifact.py:11. Check the current helper and staging tests
against disk because the indexed signature predates partial staging.

### D005 and D159 follow-up

Given a matching commit with a module or lock marked assume-unchanged, when its bytes change, then verification must reject the shipped content even if Git reports a clean diff. An unchanged checkout with ignored bytecode still passes.

Both hidden changes at tests/test_gateway_release_identity.py:82 passed verification before the correction (two failures, six passes). The raw Git object comparison at line 61 covers all shipped paths from roles/orchestrator_gateway/files/gateway-artifact.py:17–34. Running `.venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short -k 'commit_identity or release_id_names'` then passed all eight selected cases, including both inventory digest controls.

### Integrated verification after the Git comparison change

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short` passed 46 tests in 66.25 seconds on 6133646 plus working changes. In tests/test_gateway_release_identity.py, lines 24–66 and 82–120 cover both inventory digests and six temporary Git cases for D005/D159. Line 123 checks D157 dependency pins only. For D158, lines 133–195 exercise the helper and inspect task order, line 258 replays both staged artifacts and line 295 checks nonregular entries. The helper replay does not execute interrupted Ansible tasks or prove installed recovery.

### D158 rendered retry

Given a temporary release interrupted immediately after Ansible copies the source, a retry under the same identity must publish the exact manifest. Another retry must report zero changes. A later edit to sealed source must fail preflight without replacing the edit or seal. XERJ ahfix6133646stage158 located the earlier manifest function. Current inputs are defined at roles/orchestrator_gateway/files/gateway-artifact.py:17–36 and tasks/main.yml:486–497.

An isolated localhost play with 6133646 roles/orchestrator_gateway/tasks/main.yml:523–542 rejected existing source without a seal with “Existing unsealed release cannot be overwritten” (failed=1). `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short -k interrupted_source` passed one test at tests/test_gateway_release_identity.py:310. Nine selected tasks ran against synthetic packages and lock, with the helper relocated, owner and group omitted, and restart notification removed. The injected interruption left source without a marker or seal. Retry sealed the expected manifest, repeat reported changed=0, and sealed drift failed without overwriting evidence. Installed recovery and handler behavior remain open.

### Gateway activation after staging

Given a prepared gateway drain and two notifications, flushing handlers must restart once before readmission. Repeating unchanged must do neither. A persisted ownership mismatch must stop before restart. If the replacement reports an additional running worker outside the drain, admission must remain fenced. Worker-only restarts continue to check just their targets.

Follow-up outside the original register. The replacement admitted the original worker despite an extra running worker in the new health response. The replay recorded restart followed by readmission where only restart was expected (one failure, 13 passes). tasks/r5_restore.yml now passes the gateway flag to filter_plugins/r5.py so gateway readiness rechecks global idle and membership. Worker-only restarts retain target scope.

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_r5_activation.py -q --tb=short` passed 14 tests. The localhost replay used the real handler, flush, persisted state check and readiness predicates. Synthetic health results and event records replaced HTTP and systemd. A prepared drain was assumed. The unchanged replay emitted no events and a persisted ownership mismatch blocked restart. Installed behavior remains unverified.

The scope regression at tests/test_reconcile_reload_gates.py:373 evaluates tasks/r5_restore.yml:14–15 using the values from roles/orchestrator_gateway/tasks/restart.yml:50–52 and roles/strata_worker/tasks/instance.yml:215–222. Removing the third filter argument in a temporary copy reproduced erroneous gateway acceptance of an extra worker. The current predicate rejected extra membership, queued work and a different release for gateway recovery while permitting targeted worker recovery. Changed drain ownership blocked both. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_reconcile_reload_gates.py -q --tb=short` passed all 23 tests.

## Source verification by defect

The review baseline is `6133646`. The following revisions identify the implementation and its regression coverage. Installed authentication and interrupted deployment recovery require separate operational evidence.

| Defects | Revision | Scope |
|---|---|---|
| D005, D159 | `cacfbb1` | Both reports reach the same undefined name at tests/test_gateway_release_identity.py:39 in the baseline. The same commit comparison exercises both. |
| D154 | `ba8e487` | Quality job, local quality target and hashed dependency inputs |
| D155 | `99f9917` | Disposable tuning enforcement and repeat execution |
| D156 | `043e6db` | Container cleanup and retry after ambiguous removal |
| D157 | `345bf96` | Production dependency lock and authentication probe |
| D158 | `cacfbb1` | Gateway staging, sealing and retry |

For D156, replaying the final tests on `334b2c9` yielded five failures and one pass. On `043e6db` all six passed with warnings treated as errors. The test uses simulated subprocess results. See tests/test_ci_harness_images.py:31–74 and tests/integration/baseline_container_harness.py:67–96.

### D005, D157–159 installed and replay checks at 0ea1821

XERJ def manifest and search "manifest digest" under ahfix6133646stage158
both returned gateway-artifact.py:11. On T5820 and MS-S1, a read-only
Ansible play selected the working directory of the running gateway PID,
checked the basename against the inventory release ID and ran
`venv/bin/python3 -B -` with tests/gateway_production_auth_probe.py on stdin.
Both Python 3.14.4 installations accepted the valid ephemeral RS256 client
and rejected its expired token. Both matched the checkout SHA-256 values
for orchestrator_runtime/clients.py
`b54797ca040d3ceba4355fc0f9e93104e852eaa0240231815dcaa218b0bdb52c`
and gateway-requirements.lock
`0b35e5da3a2a2be9721e6bff52be0e275ef3bfa2a7870918458d3cb93f0069a9`.
The gateway PIDs remained 2699269 and 2050059 respectively. This validates
the installed authentication library with synthetic credentials.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short`
passed 47 cases including interrupted staging in temporary storage.

### Hosted quality gate follow-up

GitHub Actions job 152740014690 at 6401c2a failed Makefile:48.
Local yamllint reproduced all 11 line-length errors across seven files.
After folding the scalars, yaml.safe_load returned identical documents for
each file. Promtool checked 44 rules and passed the rule fixtures. No live
configuration changed. Hosted quality acceptance remains pending.

### Hosted lint follow-up for the dual GPU watchdog

At 7eeb69f the role reported three unscoped task results and a conditional
reload. Install all drop-ins before scheduling the timer. Request one daemon
reload if limits, units or prechecks changed, and none on a clean replay.
Only the watchdog timer may be started by the role.

XERJ search gpu_prechecks under dualwatch7eeb69f1 located
roles/dual_gpu_watchdog/tasks/main.yml:58 at 7eeb69f. The precheck reload
at lines 60–63 followed a separate timer operation at lines 35–40.
test_watchdog_reload_after_all_dropins failed with two systemd operations.
All 53 tests in tests/test_worker_watchdog.py now pass including all eight
change combinations. Role lint and YAML lint passed.

### Loom staging retry contract

XERJ search loom_grub_check under loomstage907626e located
roles/hrx_loom/tasks/stage.yml:29. At 907626e lines 26–36 accepted substring
matches even in comments. Require an exact timeout argument on a Linux
boot entry. Lines 39–50 must retry pending systemd metadata on explicit
staging even after the template has converged. Never restart Loom.

tests/test_ops_guards.py::test_loom_staging_retries reproduced grep accepting
600000 for 60000. All 38 file tests then passed including five boot lines
and four reload decisions. The read-only systemctl query has a local lint
exception because systemd_service requires an action parameter.

### Fast gate package source isolation

Job 152801290048 at 09dc0789 failed with HTTP 403 from a third-party
repository while Ubuntu Noble indexes were reachable. XERJ ahfast09dc0789apt
located Prometheus at .github/workflows/fast-gate.yml:42–45. On Ubuntu
24.04 both APT commands must use only ubuntu.sources, retain signature
checks, leave runner configuration intact and stop if update fails.

The regression at tests/test_ops_dr.py:582 observed an unrestricted
apt-get update before the change. With the scoped arguments,
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_ops_dr.py -q --tb=short`
passed 18 tests including an injected update failure. Ubuntu 24.04
apt-get --print-uris update listed only Ubuntu sources and apt-get -s
resolved Prometheus. No local package or source changes were applied.

### D156 Docker 29 cleanup

At f51ab664, XERJ def cleanup under ahcleanupf51ab664 located
tests/integration/baseline_container_harness.py:67. Docker 29.10.2
returned lowercase `error: no such object: <name>` for an absent object.
Accept that wording with status 1 and an exact name. A different case
in the name, daemon failure or a surviving object must leave cleanup retryable.

### Hosted repository quality requires promtool

Job 152818783889 on 24db6472 failed at Makefile:60 because
roles/observability/tasks/main.yml:498–509 invokes promtool even
in check mode. XERJ ahfast09dc0789apt found fast-gate.yml:51.
Require the same Ubuntu-only package installation in the quality job
before make quality. Fail on package errors and retain rule validation.

At ab349f10 test_fast_gate_prometheus_sources failed on the missing
quality prerequisite. All 20 tests in tests/test_ops_dr.py passed after
adding it. Local check mode with promtool exposed two more failures in
roles/observability/tasks/aiops.yml:56,121. Ansible resolved the optional
gateway before skipping its block and attempted to inspect an absent
vmalert unit. Keep delegation resolvable when skipped and require live
mode for activation. The observability_gate_check.yml check then passed
27 tasks including the final NOT_TESTED assertion. YAML and role lint
passed. Hosted quality still requires confirmation.

### Galaxy bootstrap reliability, 16 December 2026

Hosted Fast gate 49647044972 attempt 2 failed resolving community.general
from a cache entry with expires and paginated but no results. Attempt 3
passed that step without source changes. Given incomplete server metadata,
the Make bootstrap, quality workflow and both harness builds must bypass
the Galaxy response cache. Keep the same requirements file, fail on
installation error, and never delete a shared cache. A real network outage
may still fail bootstrap. XERJ galaxyfixdc53af67 query collection install
located the bootstrap recipe at Makefile:43-45 on dc53af67.

tests/test_maintenance.py::test_collection_bootstraps_bypass_incomplete_galaxy_cache
failed on the missing flag, then passed with all four paths updated.
.venv/bin/pytest tests/test_maintenance.py -q --tb=short passed six tests.
Both local Noble and Resolute harness clients advertised --no-cache.
The local install reused installed collections, so only clean runner
evidence can establish fresh hosted resolution.
