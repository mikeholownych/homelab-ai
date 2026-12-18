# Defect register • 15 December 2026

[Batch plan](2026-12-15-defect-remediation.md) · Starting state for every entry is **Open**. Historical findings are review evidence to revalidate at implementation time. First six IDs follow original table order. D007–D099 use padded numbering. D268 preserves the original D264a entry in the numbering gap. Each report has one owner batch even when another batch supplies a prerequisite. Paths are repository-relative. Test hints come from the same review pass.

## B01

Build and release identity. Rebuild from locks in isolation. Exercise actual tuning writes in disposable fixtures and surface cleanup failures. Reject missing dependencies and mismatched commit or artifact identities.

Test reference `tests/integration/baseline_container_harness.py`, `tests/test_ci_harness_images.py`, `tests/test_gateway_provider_contract.py`, `tests/test_orchestrator_routing.py`, `tests/test_responses_endpoint.py`

- **D154 · High** — The repository quality job installs controller dependencies without Starlette, yet three test modules import it unconditionally. Clean test collection fails. `.github/workflows/quality.yml:40,73`, `tests/test_gateway_provider_contract.py:8`, `tests/test_responses_endpoint.py:7`, `tests/test_orchestrator_routing.py:9`

- **D155 · High** — The tuning idempotency gate claims to exercise read-write enforcement while its playbook explicitly disables mutations. It cannot establish enforcement idempotency. `Makefile:62–68`, `tests/integration/os_tuning_smoke.yml:9`

- **D156 · Medium** — Container cleanup treats Docker daemon communication failures as successful deletion and suppresses subsequent cleanup attempts. `tests/integration/baseline_container_harness.py:67–86`

Test reference `tests/test_gateway_release_identity.py`

- **D157 · High** — The production gateway dependency lock omits `cryptography`, leaving RS256 authentication unavailable in a clean deployment. The test environment includes it and masks the discrepancy. `roles/orchestrator_gateway/files/gateway-requirements.lock:9`, `requirements-gateway-test.lock:9`, `orchestrator_runtime/clients.py:92`

- **D158 · High** — An interrupted deployment after source installation but before manifest creation leaves an unsealed release directory that subsequent deployments reject under the same identity. `roles/orchestrator_gateway/tasks/main.yml:535–542,568–584,809–815`

- **D159 · Medium** — Commit-addressed release verification references undefined `GATEWAY_CODE`, raising `NameError`. Current digest-addressed inventory avoids the broken branch. `tests/test_gateway_release_identity.py:39`

Test reference `tests/test_gateway_release_identity.py`

- **D005 · Medium** — Commit-addressed gateway release verification references undefined `GATEWAY_CODE`, causing `NameError` when that branch executes. — `tests/test_gateway_release_identity.py:39`

## B02

Evidence log. Append after a torn tail and failed rotation. Verify every retained record and an explicit discontinuity on reopen.

Test reference `tests/test_response_cache.py`

- **D027 · High** — An evidence chain ending without a newline passes verification but becomes corrupt on the next append. The runtime continues reporting `chain_valid=True`. — `orchestrator_runtime/evidence.py:247-260,325-327`

Test reference `tests/test_gateway_quality.py`

- **D268 (D264a) · High** — A valid evidence file missing its final newline passes restart verification, but the next append corrupts both records while health continues reporting a valid chain. [evidence.py:247–260](../../../orchestrator_runtime/evidence.py#L247-L260), [evidence.py:325–327](../../../orchestrator_runtime/evidence.py#L325-L327)

- **D269 · High** — A partially written final record absorbs the recovery marker on restart, leaving the chain-break notification unreadable. [evidence.py:254–258](../../../orchestrator_runtime/evidence.py#L254-L258)

- **D270 · High** — Directory synchronization failure after rotation leaves the in-memory head inconsistent with disk. Retrying the append breaks chain continuity. [evidence.py:299–311](../../../orchestrator_runtime/evidence.py#L299-L311)

- **D271 · High** — Overlapping evidence-store instances writing to the same file produce conflicting chain links while both report valid chains. [evidence.py:220–224](../../../orchestrator_runtime/evidence.py#L220-L224), [evidence.py:313–330](../../../orchestrator_runtime/evidence.py#L313-L330)

Test reference `tests/test_gateway_quality.py`

- **D383 · High** — A directory sync failure during rotation leaves disk and memory on different chain heads. Subsequent writes corrupt linkage while `chain_valid` remains true. — [evidence.py:299–330](../../../orchestrator_runtime/evidence.py#L299-L330)

- **D384 · High** — Restarting with a missing final newline causes subsequent records to concatenate, corrupting evidence and recovery markers. — [evidence.py:247–260](../../../orchestrator_runtime/evidence.py#L247-L260)

- **D385 · Medium** — Rotation genesis records never reach registered streamers, breaking external chain verification. — [evidence.py:286–335](../../../orchestrator_runtime/evidence.py#L286-L335)

- **D386 · Medium** — Independent evidence stores sharing a path can corrupt chain linkage through interleaved writes. Production concurrency remains unverified. — [evidence.py:215–224](../../../orchestrator_runtime/evidence.py#L215-L224)

## B03

Backups. Restore into an empty directory and compare manifests, anchors and data. Corrupt copies never count toward retention. Repeat same-day exports.

Test reference `tests/test_gateway_backup.py`

- **D015 · High** — Backup verification accepts a manifest missing its evidence-chain file entry, producing a verified backup that cannot be restored. — `evaluations/backup_gateway_state.py:30-58`, `evaluations/qualify_gateway_restore.py:130-139`

Test reference `tests/test_gateway_restore_qualification.py`

- **D272 · High** — Restore qualification rejects valid evidence chains when the probe triggers segment rotation. The verifier expects one additional record, but rotation creates two. [qualify_gateway_restore.py:140–144](../../../evaluations/qualify_gateway_restore.py#L140)

- **D273 · High** — Snapshot silently discards a valid final JSON record lacking a trailing newline. Reproduced with two verified records becoming one backed-up record. [qualify_gateway_restore.py:47–57](../../../evaluations/qualify_gateway_restore.py#L47)

- **D274 · High** — Restore qualification accepts malformed gateway state that subsequently crashes runtime initialization. [qualify_gateway_restore.py:106–119](../../../evaluations/qualify_gateway_restore.py#L106), [runtime.py:595–602](../../../orchestrator_runtime/runtime.py#L595)

- **D275 · High** — Optimized Python execution disables restore continuity assertions. A mismatched manifest head still returns `passed: true`. [qualify_gateway_restore.py:138–146](../../../evaluations/qualify_gateway_restore.py#L138)

- **D276 · Medium** — Restored legacy evidence retains original absolute paths, preventing subsequent snapshots from a relocated restored directory. [qualify_gateway_restore.py:85–104](../../../evaluations/qualify_gateway_restore.py#L85)

- **D277 · Medium** — Journal anchors inconsistently report interval and cumulative record counts. The same chain head produced counts of 100 and 200 during reproduction. [evidence.py:260](../../../orchestrator_runtime/evidence.py#L260), [evidence.py:338](../../../orchestrator_runtime/evidence.py#L338)

Test reference `tests/test_gateway_backup.py`

- **D278 · High** — Retention counts damaged snapshots toward the configured minimum. With three snapshots and `keep=2`, corruption of the middle snapshot caused deletion of the oldest valid backup, leaving only one usable backup. [backup_gateway_state.py:82–90](../../../evaluations/backup_gateway_state.py#L82)

- **D279 · High** — Backup verification accepts a manifest with an empty file inventory when evidence exists on disk. The same verified backup subsequently fails restoration with `FileNotFoundError`. [backup_gateway_state.py:30–44](../../../evaluations/backup_gateway_state.py#L30), [qualify_gateway_restore.py:133–138](../../../evaluations/qualify_gateway_restore.py#L133)

- **D280 · High** — The configurable backup host cannot support the enabled MS-S1 gateway. Release discovery exclusively accepts `t5820-gateway-*`, while MS-S1 uses `ms-s1-gateway-*`. [backup_gateway_state.py:118–121](../../../evaluations/backup_gateway_state.py#L118), [MS-S1 inventory:210–212](../../../inventory/production/host_vars/ai-ms-s1-max-01.yml#L210)

Test reference `tests/test_vault_platform_credentials.py`

- **D281 · High** — Same-day backup runs reuse the same NAS filename. A subsequent upload can overwrite the last verified snapshot before its replacement passes verification. [Exporter:72–73,99–107](../../../roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py#L72)

- **D282 · High** — The exporter accepts arbitrary snapshot content exceeding 1,024 bytes. Encryption and download verification establish byte equality without establishing Raft snapshot validity. [Exporter:63–70,94–108](../../../roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py#L63)

- **D283 · Medium** — Configuring a custom runtime directory installs credentials there, while the environment template continues referencing four hardcoded default paths. [Tasks:36–72](../../../roles/vault_snapshot_backup/tasks/main.yml#L36), [Template:2–5](../../../roles/vault_snapshot_backup/templates/vault-backup.env.j2#L2)

Test reference `tests/test_gateway_restore_qualification.py`

- **D387 · High** — Snapshot silently discards a complete, valid final evidence record when its trailing newline is missing. — [qualify_gateway_restore.py:47–57](../../../evaluations/qualify_gateway_restore.py#L47-L57)

- **D388 · High** — Restore reports successful continuity and historical attestation despite a missing legacy attachment omitted from the manifest’s file list. — [qualify_gateway_restore.py:133–148](../../../evaluations/qualify_gateway_restore.py#L133-L148)

- **D389 · High** — Python optimization disables restore qualification assertions. A manifest claiming 99 records passed against a one-record backup. — [qualify_gateway_restore.py:138–145](../../../evaluations/qualify_gateway_restore.py#L138-L145)

- **D390 · Medium** — Chain verification accepts an incorrect declared predecessor head when the predecessor file digest matches. — [evidence.py:105–116](../../../orchestrator_runtime/evidence.py#L105-L116)

- **D391 · Medium** — Restored legacy evidence retains original absolute references, preventing a subsequent snapshot from an independent restore directory. — [qualify_gateway_restore.py:88–104](../../../evaluations/qualify_gateway_restore.py#L88-L104)

Test reference `tests/test_gateway_backup.py`

- **D392 · High** — Retention deletes healthy snapshots while counting corrupted newer snapshots toward the retention minimum. — [backup_gateway_state.py:82–90](../../../evaluations/backup_gateway_state.py#L82-L90)

- **D393 · High** — Backup verification accepts an empty file manifest despite the resulting restore failing with `FileNotFoundError`. — [backup_gateway_state.py:30–58](../../../evaluations/backup_gateway_state.py#L30-L58)

- **D394 · Medium** — Remote cleanup failure masks the original backup failure and skips local pending-directory cleanup. — [backup_gateway_state.py:155–160](../../../evaluations/backup_gateway_state.py#L155-L160)

- **D395 · Medium** — Archive extraction runs before the subprocess timeout applies. A stalled transfer can occupy the service until its 600-second systemd timeout. — [backup_gateway_state.py:131–144](../../../evaluations/backup_gateway_state.py#L131-L144)

- **D396 · Low** — Successful backup output reports the configured retention limit as the actual retained snapshot count, including during initial backups. — [backup_gateway_state.py:151–154](../../../evaluations/backup_gateway_state.py#L151-L154)

## B04

Vault and credentials. Exercise clean bootstrap, existing state, concurrent rotation and failed publication. Preserve the last usable credential and verified export.

Test reference `tests/test_storage_contract.py`

- **D036 · High** — Repeated same-day Vault exports overwrite the previous verified remote backup before verifying the replacement. An interrupted upload can compromise that day's recovery copy. — `roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py:72–73,97–107`, `roles/vault_snapshot_backup/tasks/main.yml:108–121`

Test reference `tests/test_ops_dr.py`

- **D217 · High** — Vault accepts invalid snapshot content as verified. A 1,212-byte JSON error document passed verification. [Exporter lines 64–108](../../../roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py#L64-L108)

- **D218 · High** — Same-day exports overwrite the previous snapshot before remote verification completes. Both simulated exports used one destination. [Exporter lines 72–107](../../../roles/vault_snapshot_backup/files/vault-encrypted-raft-backup.py#L72-L107)

- **D219 · Medium** — Clock regression can cause retention cleanup to delete the newly created controller backup while reporting success. [Backup lines 31–42](../../../scripts/aihost-backup#L31-L42)

Test reference `tests/test_vault_post_init.py`

- **D284 · High** — Initialization accepts a health response missing `initialized` and proceeds to invoke the initialization CLI. [vault-init-handoff.py:131–139](../../../roles/vault_post_init/files/vault-init-handoff.py#L131)

- **D285 · High** — An empty unseal share is accepted and reported as successfully saved. The resulting recovery file contains only a newline, which the unseal helper rejects. [vault-init-handoff.py:68–79](../../../roles/vault_post_init/files/vault-init-handoff.py#L68), [vault-post-init.py:307–309](../../../roles/vault_post_init/files/vault-post-init.py#L307)

- **D286 · High** — Recovery persistence preflight synchronizes directory metadata, but actual recovery-file publication omits that synchronization. A crash can leave successful initialization without durable recovery files. [vault-init-handoff.py:30–44](../../../roles/vault_post_init/files/vault-init-handoff.py#L30)

- **D287 · Medium** — Existing Vault configurations still require every bootstrap seed file. Missing temporary seed material aborts convergence before checking whether the corresponding records already exist. [vault-post-init.py:253–268](../../../roles/vault_post_init/files/vault-post-init.py#L253)

- **D288 · Medium** — Successful unsealing reports `changed: false` when configuration is otherwise current, causing incorrect Ansible change reporting. [vault-post-init.py:336–342,386–388](../../../roles/vault_post_init/files/vault-post-init.py#L336)

Test reference `tests/test_vault_platform_credentials.py`

- **D289 · High** — Production credential synchronization cannot satisfy its worker roster requirement. The template derives workers exclusively from llama.cpp inventory, which contains only `worker1`. The helper requires both `worker1` and `worker2`, while Strata owns GPU 1. [Template:15–17](../../../roles/vault_platform_credentials/templates/platform-credentials.json.j2#L15), [Inventory:183–200](../../../inventory/production/host_vars/ai-5820-01.yml#L183), [Helper:283–284](../../../roles/vault_platform_credentials/files/aihost-vault-apply-credentials.py#L283)

- **D290 · High** — Failed credential migrations restore previous file contents using the proposed ownership metadata. Rollback can report success while leaving the original service unable to read its credentials. [Helper:167–169,193–200](../../../roles/vault_platform_credentials/files/aihost-vault-apply-credentials.py#L167)

- **D291 · Medium** — Failed rollback publication leaves a temporary file containing previous credential material. Cleanup only tracks files prepared during forward migration. [Helper:199–202,218–223](../../../roles/vault_platform_credentials/files/aihost-vault-apply-credentials.py#L199)

Test reference `tests/test_ops_dr.py`

- **D292 · High** — Concurrent rotations can lose a pending reload. An earlier playbook execution can delete a newer generation’s marker, leaving the running gateway with stale credentials. Retrying the newer generation reports no changes. [Rotation helper:78–94](../../../playbooks/files/rotate_clients.py#L78), [Playbook:56–99](../../../playbooks/rotate_tokens.yml#L56)

- **D293 · Medium** — Rotation receipts retain only the latest generation. Replaying generation A after generation B generates a third credential, breaking the documented resume behavior. [Rotation helper:63–80](../../../playbooks/files/rotate_clients.py#L63)

- **D294 · High** — Backup AppRole installation depends exclusively on whether the current execution generated new credentials. If an intervening workload deployment fails, a subsequent successful rerun can skip installing the outstanding backup credentials. [Post-init playbook:97–127](../../../playbooks/vault-post-init.yml#L97)

## B05

Controller and leases. Interrupt checkout, dependency install and handoff. Only the current owner may publish a complete revision. Reject stale recaps and clock drift.

Test reference `tests/test_reconcile_reload_gates.py`

- **D096 · High** — An unresolved candidate transaction on the primary host blocks reconciliation of the secondary host despite separate host locks. — `scripts/run-ansible-snapshot:385–400`, `roles/reconcile_controller/templates/aihost-reconcile.service.j2:12–21`

- **D097 · High** — Snapshot deployment overwrites the active checkout before tool installation and compilation succeed. A failed deployment can leave existing timers executing a partially prepared snapshot. — `roles/reconcile_controller/tasks/main.yml:35–55,82–118`

- **D098 · Medium** — A failed tool bootstrap can be skipped on retry when the snapshot commit is unchanged and the existing Ansible executable remains present. — `roles/reconcile_controller/tasks/main.yml:46–56`

- **D099 · Medium** — The secondary reconciliation timer is enabled before its lock directory is created. An early invocation can fail with exit code 255. — `roles/reconcile_controller/tasks/main.yml:156–164`, `roles/inference_health/tasks/main.yml:2–7`, `playbooks/reconcile-controller.yml:10–15`

Test reference `tests/test_finalize_evidence.py`

- **D100 · High** — Finalization accepts a successful recap belonging exclusively to another host. — `scripts/finalize_evidence.py:389–402,457–466`

- **D101 · High** — Empty execution metadata or a missing exit code inherits the manifest's default success value. Fractional exit codes are truncated. — `scripts/finalize_evidence.py:437–451`

- **D102 · High** — A previously recorded successful recap overrides a current Ansible log containing failed tasks. — `scripts/finalize_evidence.py:367–386`

- **D103 · High** — Execution metadata can specify a different target limit from the collection target while finalization still reports complete. — `scripts/finalize_evidence.py:439–448,350–364`

Test reference `tests/test_reconcile_reload_gates.py`

- **D397 · High** — Snapshot deployment updates the active checkout in place without coordinating with scheduled reconciliation. A timer can execute a partially prepared snapshot. — [main.yml:35–55](../../../roles/reconcile_controller/tasks/main.yml#L35-L55)

- **D398 · High** — Failed dependency installation can be skipped on retry when the checkout is unchanged and the previous Ansible executable still exists. — [main.yml:46–55](../../../roles/reconcile_controller/tasks/main.yml#L46-L55)

- **D399 · High** — A failed `vllm-top` rebuild can leave an outdated binary accepted on retry when source changes preserve the Cargo version. Commit `e2522c3` demonstrates such a version-preserving change. — [main.yml:82–98](../../../roles/reconcile_controller/tasks/main.yml#L82-L98)

- **D400 · Medium** — Scheduled execution records the current checkout SHA without comparing it against the deployed snapshot reference. A clean checkout at another commit passes this check. — [run-ansible-snapshot:402–421](../../../scripts/run-ansible-snapshot#L402-L421)

- **D401 · Medium** — Extra-target validation claims to require unique hostnames but accepts duplicates, causing repeated unit installation and timer operations. — [main.yml:121–130](../../../roles/reconcile_controller/tasks/main.yml#L121-L130)

Test reference `tests/test_reliability_fence.py`

- **D402 · High** — A one-second backward clock adjustment invalidates a newly acquired 7,200-second lease, allowing scheduled reconciliation during an active manual deployment. — [deployment_fence.py:65–70](../../../roles/reconcile_controller/files/deployment_fence.py#L65-L70)

- **D403 · High** — Promotion can report failure after updating golden pins, leaving the override and lease active simultaneously. — [deployment_fence.py:102–107](../../../roles/reconcile_controller/files/deployment_fence.py#L102-L107)

- **D404 · Medium** — A failed controller service preflight leaves the previously acquired manual lease active, suppressing scheduled reconciliation for up to two hours. — [reliability_fence.yml:47–85](../../../tasks/reliability_fence.yml#L47-L85)

## B06

Activation journal. Require observed stop, correct invocation and matching live files before terminal success. Preserve recoverability on malformed receipts.

Test reference `tests/test_gateway_activation_journal.py`

- **D514 · High** — First-install rollback reports `stopped_first_install` and deletes its journal while the gateway remains active. — `gateway-activation.py:314–341`

- **D515 · High** — Same-release configuration rollback reports `restored` before the asynchronous restart replaces the unhealthy configuration’s process. — `gateway-activation.py:342–349`

- **D516 · High** — Delayed recovery accepts a healthy previous release even when the on-disk configuration has changed back to the target release. — `gateway-activation.py:346–349`

- **D517 · Medium** — A malformed `last.json` raises an unhandled `JSONDecodeError`, blocking recovery of an otherwise valid pending activation. — `gateway-activation.py:261–267`

## B07

Persistent state. Inject contention and reordered writes. Preserve last committed data, retry dirty state and bound request latency.

Test reference `tests/test_responses_endpoint.py`

- **D248 · High** — SQLite write contention causes an uncaught exception after successful inference, preventing delivery of the completed response. [state.py:48–66](../../../orchestrator_runtime/state.py#L48-L66), [responses.py:270–273](../../../orchestrator_gateway/responses.py#L270-L273)

- **D249 · High** — Conversation replay inserts new system instructions between an assistant tool call and its result, disrupting their required ordering. [responses.py:111–124](../../../orchestrator_gateway/responses.py#L111-L124)

- **D250 · Medium** — Single-turn compaction summarizes the entire conversation, discarding the original tool call and result despite the last-turn preservation requirement. [responses.py:315–330](../../../orchestrator_gateway/responses.py#L315-L330)

- **D251 · Medium** — Compaction accepts orphaned tool results in single-turn histories while rejecting identical orphaned results in multi-turn histories. [responses.py:319–330](../../../orchestrator_gateway/responses.py#L319-L330)

Test reference `tests/test_orchestrator_runtime.py`

- **D252 · High** — SQLite write contention blocks automatic routing before inference because session-tier reads also perform database writes. [state.py:48–60](../../../orchestrator_runtime/state.py#L48-L60), [runtime.py:1291–1292](../../../orchestrator_runtime/runtime.py#L1291-L1292)

- **D253 · High** — Session-tier persistence failure after successful inference raises an uncaught exception and prevents response delivery. [runtime.py:1659–1661](../../../orchestrator_runtime/runtime.py#L1659-L1661)

- **D254 · Medium** — Separate explicit session IDs sharing the same opening prompt inherit each other’s routing tier. This persisted across gateway instances, routing an independent lightweight request to Deep. [session_affinity.py:36–50](../../../orchestrator_runtime/session_affinity.py#L36-L50), [runtime.py:1291–1292](../../../orchestrator_runtime/runtime.py#L1291-L1292)

Test reference `tests/test_gateway_platform.py`

- **D298 · High** — Concurrent state saves can overwrite a newer drain with an older snapshot. Reproduced a worker remaining drained in memory while its persisted drain disappeared, permitting unintended readmission after restart. [runtime.py:604–611](../../../orchestrator_runtime/runtime.py#L604)

- **D299 · High** — Shadow requests are sized for the first eligible worker but can be dispatched to another worker without replanning. This can apply incompatible context limits or request parameters. [runtime.py:2541–2555](../../../orchestrator_runtime/runtime.py#L2541)

- **D300 · Medium** — Failed shadow requests count as healthy completions. Five simulated timeouts increased the worker’s adaptive concurrency limit from two to three. [runtime.py:2555–2563](../../../orchestrator_runtime/runtime.py#L2555), [admission.py:218–225](../../../orchestrator_runtime/admission.py#L218)

Test reference `tests/test_responses_endpoint.py`

- **D316 · High** — SQLite write contention prevents retrieval of existing response history. A chained request raised `OperationalError` before dispatch because cache reads also perform writes. [state.py:48–60](../../../orchestrator_runtime/state.py#L48)

- **D317 · High** — Response persistence failures discard successfully completed generations. Both streaming and non-streaming requests raised database errors after provider completion. The streaming request emitted no terminal response event. [responses.py:270–273](../../../orchestrator_gateway/responses.py#L270), [asgi.py:536–542](../../../orchestrator_gateway/asgi.py#L536)

- **D318 · Medium** — Expired response histories remain physically stored until another operation accesses their namespace. Reopening the database and recording session-tier activity left expired conversation data intact. Expired entries remained inaccessible through normal lookup. [state.py:48–55](../../../orchestrator_runtime/state.py#L48)

Test reference `tests/test_responses_endpoint.py`

- **D369 · High** — SQLite write contention prevents automatic routing before inference. Session-tier reads require a write transaction and propagate an uncaught `OperationalError`. [state.py:51–60](../../../orchestrator_runtime/state.py#L51), [runtime.py:1291–1292](../../../orchestrator_runtime/runtime.py#L1291)

- **D370 · High** — Session-tier persistence failure discards an otherwise successful, validated inference result. The reproduction recorded `response_validated` before raising `database is locked`. [runtime.py:1659–1661](../../../orchestrator_runtime/runtime.py#L1659)

- **D371 · High** — Synchronous SQLite history access blocks the ASGI event loop during contention. A scheduled 10 ms callback ran after 1,003 ms, delaying unrelated requests. [asgi.py:365–373](../../../orchestrator_gateway/asgi.py#L365), [state.py:20–23](../../../orchestrator_runtime/state.py#L20)

## B08

Quota and reload. Charge each admitted request once across alias, pool and retry paths. Failed saves and reloads preserve balances and last valid configuration.

Test reference `tests/test_tiered_quotas.py`

- **D019 · High** — Pool quota admission deducts the global request allowance twice. A client limited to one request per minute cannot complete its first request. — `orchestrator_runtime/runtime.py:1245,1592`, `clients.py:304-310`

- **D020 · High** — Model alias quotas are checked against the requested alias but charged against the selected worker's model ID, allowing daily token limits to be exceeded. — `orchestrator_runtime/runtime.py:1198,1245,2313`

- **D021 · High** — Model and pool rate-limit buckets calculate replenishment without storing it, progressively rejecting legitimate requests. — `orchestrator_runtime/clients.py:280-285,297-302,307-310`

- **D022 · High** — Failed quota persistence clears the dirty flag, preventing ordinary subsequent saves from retrying the failed write. — `orchestrator_runtime/clients.py:371-395`

Test reference `tests/test_qualification_correctness.py`

- **D260 · High** — Pool quota enforcement charges the global request allowance twice. A client limited to one request per minute was rejected on its first request. [runtime.py:1245](../../../orchestrator_runtime/runtime.py#L1245), [runtime.py:1592](../../../orchestrator_runtime/runtime.py#L1592)

- **D261 · High** — Model token quotas are checked against the requested alias but charged against the serving model. The fixture consumed 34 tokens despite a one-token daily alias budget. [runtime.py:1245](../../../orchestrator_runtime/runtime.py#L1245), [runtime.py:2313](../../../orchestrator_runtime/runtime.py#L2313)

- **D262 · High** — Per-model and per-pool rate limits discard replenished credits. Both rejected the third request despite full one-minute intervals between requests. [clients.py:277–310](../../../orchestrator_runtime/clients.py#L277-L310)

- **D263 · Medium** — Failed quota persistence clears the dirty flag prematurely. A subsequent ordinary save skipped the outstanding update, losing 17 tokens of accounting after restart. [clients.py:371–395](../../../orchestrator_runtime/clients.py#L371-L395)

Test reference `tests/test_tiered_quotas.py`

- **D341 · High** — Global request quotas are charged again during pool admission. A client limited to one request per minute cannot complete its first request when pool quotas are configured. Internal retries consume additional global quota. [runtime.py:1245](../../../orchestrator_runtime/runtime.py#L1245), [runtime.py:1590–1599](../../../orchestrator_runtime/runtime.py#L1590)

- **D342 · High** — Daily model quotas are checked against the requested alias but charged against the worker’s public model ID. Two requests consuming 1,634 tokens passed a one-token alias budget. [runtime.py:1245](../../../orchestrator_runtime/runtime.py#L1245), [runtime.py:2313](../../../orchestrator_runtime/runtime.py#L2313)

- **D343 · High** — Model and pool rate-limit buckets discard replenished credits. Both admitted only one of two permitted requests after a full minute of recovery. [clients.py:277–310](../../../orchestrator_runtime/clients.py#L277)

- **D344 · Medium** — Restored quota state lacks initialized model and pool buckets, causing premature rate limiting immediately after restart. [clients.py:354–369](../../../orchestrator_runtime/clients.py#L354)

- **D345 · High** — Failed quota-state writes clear the dirty flag and silently suppress subsequent ordinary save attempts. Restart lost all 55 charged tokens in the reproduction. [clients.py:371–395](../../../orchestrator_runtime/clients.py#L371)

Test reference `tests/test_enterprise_phase4.py`

- **D346 · High** — A malformed client configuration causes reload to fail after new routes have already taken effect. Cached and uncached requests then follow different configurations. [runtime.py:538–563](../../../orchestrator_runtime/runtime.py#L538)

- **D347 · High** — Administrative reload discards unpersisted client quota usage. The reproduction lost all 73 charged tokens. [runtime.py:551–557](../../../orchestrator_runtime/runtime.py#L551)

- **D348 · Medium** — Administrative reload silently replaces configured quality weights with defaults and discards accumulated latency measurements. [runtime.py:541–547](../../../orchestrator_runtime/runtime.py#L541), [__main__.py:130–136](../../../orchestrator_gateway/__main__.py#L130)

- **D349 · High** — A missing configured client file produces a successful reload response while retaining the previous client registry. [runtime.py:554–559](../../../orchestrator_runtime/runtime.py#L554)

- **D350 · High** — The in-place configuration reload leaves cached responses valid after routing changes. A request rerouted from `lead` to `aux` continued receiving the cached `lead` response. [runtime.py:615–639](../../../orchestrator_runtime/runtime.py#L615)

Test reference `tests/test_tiered_quotas.py`

- **D441 · High** — Global request quota is charged twice when pool quotas apply. A client limited to one request per minute cannot complete its first request. — [runtime.py:1245](../../../orchestrator_runtime/runtime.py#L1245), [1590–1594](../../../orchestrator_runtime/runtime.py#L1590-L1594)

- **D442 · High** — Model quotas check the requested alias but charge the resolved worker model. Two requests consumed 34 tokens despite a one-token alias budget. — [runtime.py:1245](../../../orchestrator_runtime/runtime.py#L1245), [2313](../../../orchestrator_runtime/runtime.py#L2313)

- **D443 · High** — Model and pool rate buckets calculate replenishment without saving it. Both rejected requests after multiple complete refill periods. — [clients.py:278–310](../../../orchestrator_runtime/clients.py#L278-L310)

- **D444 · Medium** — Restored usage records lack initialized tiered rate buckets. A ten-request-per-minute model quota rejected the second request after restart. — [clients.py:354–369](../../../orchestrator_runtime/clients.py#L354-L369)

- **D445 · Medium** — Completions crossing midnight charge the previous day's usage. The next admission discards those tokens during rollover. — [clients.py:248–252](../../../orchestrator_runtime/clients.py#L248-L252), [312–321](../../../orchestrator_runtime/clients.py#L312-L321)

- **D446 · Medium** — Failed usage persistence clears the dirty flag before writing succeeds. Subsequent ordinary saves silently skip the outstanding changes. — [clients.py:371–395](../../../orchestrator_runtime/clients.py#L371-L395)

Test reference `tests/test_tiered_quotas.py`

- **D500 · High** — Pool quota enforcement charges the global request bucket twice. A client limited to one request per minute cannot complete its first request when a pool quota also applies. [Runtime L1245](../../../orchestrator_runtime/runtime.py#L1245), [L1592](../../../orchestrator_runtime/runtime.py#L1592)

- **D501 · High** — Model and pool rate-limit refills are calculated but never persisted. Repeated requests can remain rate-limited indefinitely. [Clients L278–310](../../../orchestrator_runtime/clients.py#L278)

- **D502 · High** — Overlapping quota saves can persist inconsistent totals. Reproduced with 12 tokens charged in memory but only five globally restored, while the model retained all 12. [Clients L374–395](../../../orchestrator_runtime/clients.py#L374)

- **D503 · Medium** — Failed quota persistence clears the dirty flag before disk writes succeed. Subsequent ordinary saves silently skip the unsaved state. [Clients L388–395](../../../orchestrator_runtime/clients.py#L388)

- **D504 · Medium** — Requests crossing midnight charge completion tokens to the previous day. The next admission discards those charges. [Clients L248–252](../../../orchestrator_runtime/clients.py#L248), [L312–321](../../../orchestrator_runtime/clients.py#L312)

Test reference `tests/test_resilience_reload_egress.py`

- **D505 · High** — Administrative reload discards unflushed quota usage. Reproduced a balance dropping from 28 to 11 tokens. [Runtime L551–557](../../../orchestrator_runtime/runtime.py#L551)

- **D506 · High** — A request completing across reload can charge tokens against an undated usage record. The next admission erases those charges. [Runtime L2312–2313](../../../orchestrator_runtime/runtime.py#L2312), [Clients L244–252](../../../orchestrator_runtime/clients.py#L244)

- **D507 · High** — A failed reload can partially apply routing changes while retaining the previous client registry and cache namespace. [Runtime L541–563](../../../orchestrator_runtime/runtime.py#L541)

- **D508 · Medium** — Administrative reload resets configured quality weights and learned latency statistics. Reproduced a quality weight changing from 9 to 2. [Startup L130–136](../../../orchestrator_gateway/__main__.py#L130), [Reload L541–547](../../../orchestrator_runtime/runtime.py#L541)

- **D509 · Medium** — A missing configured client registry file produces a successful reload result while silently retaining the previous registry. [Runtime L551–559](../../../orchestrator_runtime/runtime.py#L551)

## B09

Admission and drain. Race arrivals with drain, cancellation and evidence errors. No leaked slots, lost requests or successful unpersisted drains.

Test reference `tests/test_worker_watchdog.py`

- **D009 · High** — Concurrent requests sharing a request ID overwrite the same in-flight entry. Completion can remove another active request from shutdown and cancellation tracking. — `orchestrator_gateway/asgi.py:347,379`, `orchestrator_runtime/runtime.py:1536-1537,1866-1868`

Test reference `tests/test_tiered_quotas.py`

- **D023 · High** — Worker drain reports success despite persistence failure. The worker returns to rotation after gateway restart. — `orchestrator_runtime/runtime.py:604-611,685-692`

Test reference `tests/test_streaming_backpressure.py`

- **D236 · High** — An evidence-write failure during worker selection leaks the admission slot and request-tracking entry. A single failure exhausted the fixture’s entire worker capacity. [runtime.py:1949–1978](../../../orchestrator_runtime/runtime.py#L1949-L1978)

- **D237 · High** — A streaming adapter that observes cancellation and returns partial output causes the runtime to report successful completion. [runtime.py:2073–2099](../../../orchestrator_runtime/runtime.py#L2073-L2099)

- **D238 · Medium** — Unsupported streaming requests reduce worker concurrency despite no provider execution. The fixture’s limit fell from eight to four. [runtime.py:1998–2003](../../../orchestrator_runtime/runtime.py#L1998-L2003), [admission.py:218–220](../../../orchestrator_runtime/admission.py#L218-L220)

- **D239 · Medium** — In-flight streaming cancellations produce inaccurate telemetry, recording no worker, no model, non-streaming execution and zero duration. [runtime.py:1870–1900](../../../orchestrator_runtime/runtime.py#L1870-L1900)

Test reference `tests/test_gateway_platform.py`

- **D264 · High** — Drain operations report success when persistence fails. Restarting the gateway silently restores the worker to active service. [runtime.py:604–611](../../../orchestrator_runtime/runtime.py#L604-L611), [runtime.py:685–692](../../../orchestrator_runtime/runtime.py#L685-L692)

- **D265 · High** — Concurrent drain operations overwrite each other’s persisted state. Both reported success, but only one of two drained workers remained recorded on disk. [runtime.py:604–609](../../../orchestrator_runtime/runtime.py#L604-L609)

- **D266 · High** — Truncated drain-state files silently restore routing eligibility. The fixture successfully dispatched inference after loading corrupt state. [runtime.py:591–602](../../../orchestrator_runtime/runtime.py#L591-L602)

- **D267 · High** — Graceful shutdown reports idle while a request is still being planned. That request subsequently entered admission and completed successfully after shutdown began. [runtime.py:742–764](../../../orchestrator_runtime/runtime.py#L742-L764), [runtime.py:1531–1539](../../../orchestrator_runtime/runtime.py#L1531-L1539)

Test reference `tests/test_reliability_health.py`

- **D295 · High** — A request arriving between inspection and draining can leave a worker permanently drained. The watchdog aborts when it discovers an in-flight request, records no pending recovery, and skips the drained worker on subsequent ticks. [watchdog.py:138–161](../../../roles/inference_health/files/watchdog.py#L138), [runtime.py:685–692](../../../orchestrator_runtime/runtime.py#L685)

- **D296 · High** — Readmission accepts older health telemetry because it checks timestamp inequality instead of chronological freshness. Reproduced an undrain request using telemetry one minute older than the pre-restart observation. [watchdog.py:163–173](../../../roles/inference_health/files/watchdog.py#L163)

- **D297 · High** — A transient health response missing a worker deletes its pending recovery record. Subsequent ticks lose the information required to readmit that worker automatically. [watchdog.py:121–139](../../../roles/inference_health/files/watchdog.py#L121)

Test reference `tests/test_gateway_platform.py`

- **D301 · High** — Evidence-write failure during worker selection leaks the admitted slot and request registry entry. Reproduced with one occupied slot and one tracked request remaining after an exception. [runtime.py:1949–1978](../../../orchestrator_runtime/runtime.py#L1949)

- **D302 · High** — Shutdown can report an idle gateway while a request is still being planned. That request subsequently acquires capacity and completes after shutdown begins. [runtime.py:742–764](../../../orchestrator_runtime/runtime.py#L742), [runtime.py:1535–1541](../../../orchestrator_runtime/runtime.py#L1535)

- **D303 · High** — The non-streaming adapter starts upstream work even when cancellation is already set. A fast response can return successfully before cancellation is checked. [stream_adapter.py:96–114](../../../orchestrator_runtime/stream_adapter.py#L96)

- **D304 · High** — Non-streaming responses can exceed their deadline and still succeed. A simulated 60 ms response returned HTTP 200 against a 20 ms deadline. [stream_adapter.py:105–116](../../../orchestrator_runtime/stream_adapter.py#L105)

Test reference `tests/test_gateway_platform.py`

- **D336 · High** — An evidence-write failure before dispatch leaks an admission slot and leaves a phantom in-flight request. [runtime.py:1949–1978](../../../orchestrator_runtime/runtime.py#L1949)

- **D337 · High** — Queued requests can dispatch to workers that became unhealthy while waiting. The admission callback rechecks drain and capacity but omits worker health. [runtime.py:1538–1541](../../../orchestrator_runtime/runtime.py#L1538)

- **D338 · High** — Concurrent requests sharing a request ID overwrite in-flight tracking. One completion removes both from shutdown accounting while the other remains active. [runtime.py:1535–1537](../../../orchestrator_runtime/runtime.py#L1535), [runtime.py:1866–1868](../../../orchestrator_runtime/runtime.py#L1866)

- **D339 · Medium** — Five cancelled requests increased the adaptive concurrency limit from two to three without a successful generation. [runtime.py:2099–2103](../../../orchestrator_runtime/runtime.py#L2099), [admission.py:218–225](../../../orchestrator_runtime/admission.py#L218)

- **D340 · Medium** — Pool-wide head-of-line blocking causes requests to expire despite an eligible idle worker. [admission.py:177–195](../../../orchestrator_runtime/admission.py#L177)

Test reference `tests/test_gateway_fast_admission.py`

- **D421 · High** — Drain operations report success when state persistence fails. A subsequent restart can readmit a worker under maintenance. — [runtime.py:604–611](../../../orchestrator_runtime/runtime.py#L604-L611)

- **D422 · High** — Corrupted or unreadable gateway state silently discards persisted drains during startup. — [runtime.py:591–602](../../../orchestrator_runtime/runtime.py#L591-L602)

- **D423 · Medium** — Concurrent drain and undrain operations can persist stale state. A reproduced interleaving left the worker active in memory but drained on disk. Production concurrency remains unverified. — [runtime.py:604–611](../../../orchestrator_runtime/runtime.py#L604-L611), [685–701](../../../orchestrator_runtime/runtime.py#L685-L701)

- **D424 · Medium** — Head-of-line blocking rejects requests despite available eligible capacity when an earlier request requires a different, saturated worker in the same pool. — [admission.py:177–195](../../../orchestrator_runtime/admission.py#L177-L195)

Test reference `tests/test_gateway_failover.py`

- **D425 · High** — Evidence-write failure during worker selection leaks both the admission slot and in-flight request record. A single-slot worker becomes unavailable. — [runtime.py:1949–1978](../../../orchestrator_runtime/runtime.py#L1949-L1978)

- **D426 · High** — Concurrent requests sharing a request ID overwrite each other's tracking records. The gateway can report idle while a provider request remains active and uncancelled. — [runtime.py:1535–1537](../../../orchestrator_runtime/runtime.py#L1535-L1537), [1866–1868](../../../orchestrator_runtime/runtime.py#L1866-L1868)

- **D427 · Medium** — Cancelled provider requests count as healthy completions. Five consecutive cancellations restored concurrency from one to two without a successful inference. — [runtime.py:2099–2103](../../../orchestrator_runtime/runtime.py#L2099-L2103), [admission.py:218–225](../../../orchestrator_runtime/admission.py#L218-L225)

## B10

Lifecycle and deadlines. Bound queues and upstream work. Shutdown accounts for every pending operation. Listener failure exits unsuccessfully.

Test reference `tests/test_responses_endpoint.py`

- **D244 · High** — Gateway shutdown terminates an active Responses stream without a terminal failure event. The client receives partial output followed by EOF. [asgi.py:556–569](../../../orchestrator_gateway/asgi.py#L556-L569)

- **D245 · High** — Compaction reports HTTP 200 after a content-filtered, empty summary and silently discards earlier conversation history. [responses.py:298–303](../../../orchestrator_gateway/responses.py#L298-L303)

- **D246 · Medium** — A stream that emits reasoning before failing reports `dispatch_unknown` despite observable generation. [asgi.py:427–435](../../../orchestrator_gateway/asgi.py#L427-L435)

- **D247 · Medium** — Terminal `response.failed` events leave partially generated output items marked `in_progress`, producing contradictory completion states. [responses.py:275–277](../../../orchestrator_gateway/responses.py#L275-L277)

Test reference `tests/test_gateway_platform.py`

- **D351 · High** — Unexpected listener termination produces process exit code `0`, preventing the configured `Restart=on-failure` policy from restarting the gateway. [__main__.py:331–332](../../../orchestrator_gateway/__main__.py#L331), [__main__.py:362–367](../../../orchestrator_gateway/__main__.py#L362), [service.j2:32](../../../roles/orchestrator_gateway/templates/orchestrator-gateway.service.j2#L32)

- **D352 · High** — Shutdown can report an idle gateway while a request is still being planned. The request subsequently dispatched successfully after shutdown began. [runtime.py:1131](../../../orchestrator_runtime/runtime.py#L1131), [runtime.py:1535–1537](../../../orchestrator_runtime/runtime.py#L1535)

- **D353 · High** — Requests leave in-flight accounting before response validation and token charging finish, allowing premature shutdown completion. [runtime.py:2227–2233](../../../orchestrator_runtime/runtime.py#L2227), [runtime.py:2313](../../../orchestrator_runtime/runtime.py#L2313)

- **D354 · Medium** — The synchronous remote listener ignores the configured request-body limit. A configured 2,500,000-byte limit remained at 1,000,000 remotely. [__main__.py:258–268](../../../orchestrator_gateway/__main__.py#L258)

Test reference `tests/test_streaming_backpressure.py`

- **D355 · High** — The upstream SSE reader uses an unbounded queue, defeating downstream backpressure. A blocked consumer accumulated 257 queued events in the reproduction. [stream_adapter.py:223–264](../../../orchestrator_runtime/stream_adapter.py#L223)

- **D356 · Medium** — Streaming accepts terminal events after the request deadline. A 10 ms deadline returned successfully after approximately 48 ms because the queue read uses a fixed 100 ms timeout. [stream_adapter.py:275–293](../../../orchestrator_runtime/stream_adapter.py#L275)

- **D357 · High** — An already-cancelled streaming request still sends its upstream HTTP request before checking cancellation. [stream_adapter.py:227–233](../../../orchestrator_runtime/stream_adapter.py#L227), [stream_adapter.py:275–277](../../../orchestrator_runtime/stream_adapter.py#L275)

Test reference `tests/test_gateway_platform.py`

- **D377 · High** — Shadow submission during shutdown raises `RuntimeError` after successful primary inference, preventing the primary response from returning. [runtime.py:2503–2504](../../../orchestrator_runtime/runtime.py#L2503), [runtime.py:2577–2578](../../../orchestrator_runtime/runtime.py#L2577)

- **D378 · High** — Streaming shadow requests retain `stream=True` but omit required stream callbacks, causing provider execution to fail. [runtime.py:2555](../../../orchestrator_runtime/runtime.py#L2555), [stream_adapter.py:164–167](../../../orchestrator_runtime/stream_adapter.py#L164)

- **D379 · High** — Shadow comparisons classify different tool arguments and termination reasons as identical when content and function names match. [runtime.py:2565–2569](../../../orchestrator_runtime/runtime.py#L2565)

- **D380 · Medium** — Identical primary and shadow outputs produce different evidence hashes because the hashed objects have different structures. Primary termination is also omitted. [runtime.py:2570–2575](../../../orchestrator_runtime/runtime.py#L2570)

- **D381 · High** — Failed shadow requests count as healthy completions. Five consecutive timeouts increased the adaptive concurrency limit from two to three. [runtime.py:2554–2563](../../../orchestrator_runtime/runtime.py#L2554)

- **D382 · Medium** — Shadow work queues behind occupied workers despite the documented free-capacity-only requirement. [runtime.py:2545–2551](../../../orchestrator_runtime/runtime.py#L2545), [design:55–57](../../../docs/design/03-smart-routing-r1-r12.md#L55)

Test reference `tests/test_orchestrator_runtime.py`

- **D428 · High** — Non-streaming requests can succeed after their deadline expires. A simulated 40 ms response passed a 15 ms timeout. — [stream_adapter.py:105–116](../../../orchestrator_runtime/stream_adapter.py#L105-L116)

- **D429 · High** — Non-streaming completion can bypass cancellation when the provider finishes during the polling interval. The adapter returned HTTP 200 despite the cancellation event being set. — [stream_adapter.py:109–135](../../../orchestrator_runtime/stream_adapter.py#L109-L135)

- **D430 · High** — Streaming forwards content received after deadline expiry before reporting timeout, potentially committing a route that should have expired. — [stream_adapter.py:275–285](../../../orchestrator_runtime/stream_adapter.py#L275-L285), [326–329](../../../orchestrator_runtime/stream_adapter.py#L326-L329)

- **D431 · Medium** — A delayed `[DONE]` marker can complete a stream successfully after its deadline, including an empty response without a finish reason. — [stream_adapter.py:275–295](../../../orchestrator_runtime/stream_adapter.py#L275-L295)

Test reference `tests/test_gateway_platform.py`

- **D510 · High** — Unexpected listener termination shuts down the gateway with exit code 0. The configured `Restart=on-failure` policy therefore leaves it stopped. [Gateway L362–367](../../../orchestrator_gateway/__main__.py#L362), [Service L32](../../../roles/orchestrator_gateway/templates/orchestrator-gateway.service.j2#L32)

- **D511 · High** — Shutdown can report an idle gateway while an admitted request has yet to register as in-flight. Reproduced successful completion after `wait_idle()` returned true. [Runtime L1131](../../../orchestrator_runtime/runtime.py#L1131), [L1535–1537](../../../orchestrator_runtime/runtime.py#L1535)

- **D512 · High** — Drain and undrain operations report success after persistence failures. Restart subsequently restores the wrong worker availability state. [Persistence L604–611](../../../orchestrator_runtime/runtime.py#L604), [Drain L685–701](../../../orchestrator_runtime/runtime.py#L685)

- **D513 · Medium** — An older runtime sharing the state file can overwrite a newer runtime’s drain decision during shutdown. Reproduced with overlapping isolated instances. [Shutdown L298](../../../orchestrator_gateway/__main__.py#L298), [Persistence L604–611](../../../orchestrator_runtime/runtime.py#L604)

## B11

Managed services. Render enabled and disabled configurations twice. Preserve unmanaged files. Confirm credential reload, drain before restart and exclusive worker placement.

Test reference `tests/test_gateway_release_identity.py`

- **D001 · High** — Disabling the console role still permits deletion of user-installed binaries and relocation of the source checkout. — `roles/vllm_top_console/tasks/main.yml:75-87`

Test reference `tests/test_worker_watchdog.py`

- **D012 · Medium** — Fleet publisher installation assumes the user systemd directory already exists, causing installation failure on a fresh controller without that directory. — `playbooks/vllm-top-fleet.yml:11-17,31-34`

Test reference `tests/test_response_cache.py`

- **D030 · Medium** — Loom dependency upgrades can leave the existing process running older code when its systemd unit remains unchanged. — `roles/hrx_loom/tasks/main.yml:175-193,248-269`

Test reference `tests/test_single_host_qualification.py`

- **D037 · High** — Worker credential rotation updates environment files without restarting unchanged service units. Running workers retain stale credentials. — `roles/inference_service/tasks/main.yml:42–56,89–93,109–117`

- **D038 · Medium** — Worker readiness accepts successful HTTP responses without checking whether the configured model is actually served. — `roles/inference_service/tasks/main.yml:119–135`

- **D039 · High** — Failures stopping superseded inference engines are suppressed before their unit files are removed. An old engine can remain running during replacement. — `roles/inference_service/tasks/main.yml:58–72`

Test reference `tests/test_strata_worker_contract.py`

- **D160 · High** — Strata instances marked disabled, stopped or absent are excluded from port-conflict detection but still started and enabled by the deployment role. `filter_plugins/worker_limits.py:15–21`, `roles/strata_worker/tasks/instance.yml:145–150`

- **D161 · High** — Strata configuration and service files are overwritten before draining. If draining fails, a subsequent run can see unchanged files and leave the old process running with stale configuration. `roles/strata_worker/tasks/instance.yml:67–121,145–150`

- **D162 · Medium** — Production configures a 900-second startup allowance, but the readiness probe permits approximately 110 seconds of polling. A slower valid startup can fail deployment and leave the worker drained. `inventory/production/host_vars/ai-5820-01.yml:297`, `roles/strata_worker/tasks/instance.yml:152–174`

Test reference `tests/test_llama_cpp_hip_contract.py`

- **D163 · High** — A failed gateway admin credential read silently skips the mandatory drain assertion, allowing worker restarts during active requests. `roles/llama_cpp_container/tasks/start_worker.yml:16–27,61–75`

- **D164 · High** — Routine convergence can undrain a worker deliberately drained by another operator, even when this run never initiated a drain. `roles/llama_cpp_container/tasks/start_worker.yml:158–175,206–224`

- **D165 · High** — Regenerated worker API credentials do not trigger a container restart, leaving the running worker using its previous credential. `roles/llama_cpp_container/tasks/main.yml:135–161`, `roles/llama_cpp_container/tasks/start_worker.yml:5–9,126–131`

- **D166 · High** — Candidate retirement suppresses service-stop failures and proceeds to remove unit files and start production workers, risking simultaneous GPU ownership. `roles/llama_cpp_container/tasks/main.yml:220–246`

- **D167 · Medium** — Workers stopped for candidate GPU borrowing remain enabled at boot, allowing unexpected reactivation after reboot. `roles/llama_cpp_container/tasks/start_worker.yml:120–124`, `roles/llama_cpp_container/templates/llama-worker.service.j2:75`

Test reference `tests/test_worker_drain_contract.py`

- **D416 · High** — Failure to read the gateway admin credential skips drain enforcement while allowing a worker restart, potentially interrupting active requests. — [start_worker.yml:16–49](../../../roles/llama_cpp_container/tasks/start_worker.yml#L16-L49), [126–131](../../../roles/llama_cpp_container/tasks/start_worker.yml#L126-L131)

- **D417 · High** — The in-flight wait accepts an active, undrained worker with zero current requests. New requests can arrive before restart. — [start_worker.yml:77–94](../../../roles/llama_cpp_container/tasks/start_worker.yml#L77-L94)

- **D418 · High** — A failed post-restart drain-state query defaults to `active`, silently skipping readmission and potentially leaving a healthy worker drained. — [start_worker.yml:158–175](../../../roles/llama_cpp_container/tasks/start_worker.yml#L158-L175), [220–224](../../../roles/llama_cpp_container/tasks/start_worker.yml#L220-L224)

- **D419 · Medium** — Failed or unavailable slot saves return HTTP 200. Ansible interprets that as success and attempts restoration, potentially loading stale slot state. — [asgi.py:726–728](../../../orchestrator_gateway/asgi.py#L726-L728), [start_worker.yml:195–202](../../../roles/llama_cpp_container/tasks/start_worker.yml#L195-L202)

- **D420 · Medium** — Readmission automatically clears an existing drain even when the current deployment did not initiate it, overriding independent maintenance decisions. — [start_worker.yml:204–224](../../../roles/llama_cpp_container/tasks/start_worker.yml#L204-L224)

## B12

Candidate transactions. Interrupt every phase and resume. Require exact production identity, complete worker detail and independent restoration evidence before success.

Test reference `tests/test_finalize_evidence.py`

- **D043 · High** — Candidate transactions report `restored_verified` when deployment, restoration and verification all skip every host. Reproduced with real Ansible in an isolated fixture. — `evaluations/engx/candidate_recovery.py:161–172,221–235`

- **D044 · High** — Evidence finalization accepts a successful recap from a completely different host than the declared collection target. Reproduced locally. — `scripts/finalize_evidence.py:389–413,458–467`

- **D045 · High** — Re-finalization trusts an existing successful manifest recap even after the underlying Ansible log contains a failed execution. Reproduced locally. — `scripts/finalize_evidence.py:367–386`

- **D046 · High** — A backward clock adjustment can invalidate and delete an active deployment lease, permitting scheduled reconciliation during manual deployment. Reproduced with a one-second rollback and maximum lease duration. — `roles/reconcile_controller/files/deployment_fence.py:65–74`

- **D047 · Medium** — The controller permits candidate deployment without collecting a baseline, although the production restoration verifier requires `baseline.json`. — `playbooks/controller_candidate_transaction.yml:13–20,42–43`, `playbooks/verify_candidate_restoration.yml:35–36`

- **D048 · High** — Recovery of an interrupted baseline collection proceeds directly into restoration, potentially modifying production before any candidate deployment occurred and without the required baseline evidence. — `evaluations/engx/candidate_recovery.py:192–205,220–234`

Test reference `tests/test_gateway_breakpoint_observer.py`

- **D150 · High** — Production restoration accepts a different release directory sharing the expected prefix and incorrectly reports the expected release as verified. `evaluations/engx/verify_production_recovery.py:40–56`

- **D151 · High** — Missing scheduler counters pass the sustained-probe idle baseline because Jinja converts null values to zero. `playbooks/gateway_sustained_probe.yml:97–98`

- **D152 · Medium** — Recovery can succeed after its configured deadline. A mocked 600-second deadline returned successful recovery at 625 seconds. `evaluations/engx/gateway_breakpoint_observe.py:200–212`

- **D153 · Medium** — Failed kernel journal collection reports zero OOM messages, producing misleading recovery evidence. `evaluations/engx/gateway_breakpoint_observe.py:177–189`

Test reference `tests/test_lifecycle_workflows.py`

- **D192 · High** — Rollback authorization accepts a null `previous_known_good`. All five registered runtime components currently have null rollback targets. `playbooks/upgrade.yml:162–176`, `inventory/production/group_vars/gpu.yml:6–36`

- **D193 · High** — Selecting `--tags upgrade` or `--tags rollback` skips independent validation while retaining the completion evidence tasks. `playbooks/upgrade.yml:186–216`, `playbooks/validate.yml:6–10`

- **D194 · High** — PyTorch transitions depend on role defaults that are unavailable in the upgrade play, preventing environment promotion. `playbooks/upgrades/transition_pytorch_xpu.yml:5–9,19–29`

- **D195 · High** — vLLM transitions lack the role's digest mapping and registered restart handler, preventing a complete version transition. `playbooks/upgrades/transition_vllm.yml:5–33`

- **D196 · Medium** — The completion play references `upgrade_evidence_dir` and `upgrade_mode` outside their defining play's scope, causing evidence recording to fail unless externally supplied. `playbooks/upgrade.yml:20–28,189–216`

Test reference `tests/test_candidate_recovery_transaction.py`

- **D405 · High** — Recovery reports `restored_verified` when Ansible matches zero hosts. All four playbook invocations skipped execution, yet the transaction returned success with an empty evidence directory. — [candidate_recovery.py:220–235](../../../evaluations/engx/candidate_recovery.py#L220-L235)

- **D406 · High** — Recovery attempts restoration after interruption during baseline collection, before candidate deployment begins. This can unnecessarily modify production without a completed baseline. — [candidate_recovery.py:192–205](../../../evaluations/engx/candidate_recovery.py#L192-L205)

- **D407 · High** — Baseline collection is optional in the transaction runner, but the production restoration verifier requires `baseline.json`. A run can therefore begin deployment without the evidence needed to complete verification. — [candidate_recovery.py:106–109](../../../evaluations/engx/candidate_recovery.py#L106-L109), [verify_candidate_restoration.yml:35–36](../../../playbooks/verify_candidate_restoration.yml#L35-L36)

Test reference `tests/test_candidate_restore_contract.py`

- **D408 · High** — Restoration requires both available and configured worker counts to equal three. Production inventory contains five configured workers, including two intentionally stopped workers. A healthy topology fails verification. — [verify_production_recovery.py:35–38](../../../evaluations/engx/verify_production_recovery.py#L35-L38), [health.py:362–365](../../../orchestrator_runtime/health.py#L362-L365)

- **D409 · High** — Gateway release verification accepts a different release directory sharing the expected prefix and records the expected release as verified. — [verify_production_recovery.py:40–44](../../../evaluations/engx/verify_production_recovery.py#L40-L44)

- **D410 · High** — Both inference probes can return an incorrect model identity and still produce `production_verified: true`. — [verify_production_gateway.py:35–47](../../../evaluations/engx/verify_production_gateway.py#L35-L47)

- **D411 · High** — Recovery probes exercise Loom and Strata while omitting the MiniCPM5 worker that candidate deployment replaces. — [verify_production_gateway.py:28](../../../evaluations/engx/verify_production_gateway.py#L28), [inventory:559–563](../../../inventory/production/host_vars/ai-5820-01.yml#L559-L563)

- **D412 · Medium** — Empty worker-detail records pass drainage verification because missing drain state is accepted. — [verify_production_gateway.py:23–25](../../../evaluations/engx/verify_production_gateway.py#L23-L25)

Test reference `tests/test_candidate_failure_execution.py`

- **D413 · High** — All five GPU 0 candidate profiles pass worker validation but fail gateway validation because the swap reduces active production workers from three to two while the required count remains three. — [candidate.yml:59–70](../../../playbooks/candidate.yml#L59-L70), [main.yml:2–16](../../../roles/orchestrator_gateway/tasks/main.yml#L2-L16)

- **D414 · High** — `flashnext-deep` and `qwen38-deep` reference the removed `worker2` and obsolete gateway worker identity. Both fail candidate preflight. — [inventory:852–853](../../../inventory/production/host_vars/ai-5820-01.yml#L852-L853), [inventory:894–895](../../../inventory/production/host_vars/ai-5820-01.yml#L894-L895)

- **D415 · High** — Rollback suppresses every retired candidate service stop failure, removes its unit file, then attempts to start production workers. A surviving candidate can retain GPU resources or its listening port. — [main.yml:220–244](../../../roles/llama_cpp_container/tasks/main.yml#L220-L244)

## B13

Host validation. Use paired real-shaped and simulated fixtures. Require matching device, applied network configuration, storage tag behavior, mount, enforced settings and fresh measurements. Missing evidence cannot pass.

Test reference `tests/test_storage_contract.py`

- **D032 · High** — Storage validation accepts an unrelated mounted device when its filesystem type matches. Reproduced locally with an unrelated XFS device. — `roles/storage/tasks/lvm.yml:120–131`

- **D033 · High** — LVM reserve calculations interpret valid sizes such as `1t` and `512m` as zero bytes, allowing insufficient free-space checks to pass. — `roles/storage/tasks/lvm.yml:84–97,133–139`

- **D034 · Medium** — `--tags storage` reports success while skipping the actual storage tasks. Reproduced with a local Ansible check-mode play. — `playbooks/baseline.yml:44–53`, `roles/storage/tasks/main.yml:17–21`

- **D035 · Medium** — Enabling Netplan application after previously staging identical configuration leaves the running network configuration unchanged because the handler receives no notification. — `roles/networking/tasks/main.yml:108–114`, `roles/networking/handlers/main.yml:2–12`

Test reference `tests/test_validation_aggregation.py`

- **D077 · High** — The MS-S1 ROCm hardware profile generates blocking Intel Level Zero and PyTorch XPU expectations. Its actual ROCm-specific evidence is omitted from aggregation. — `profiles/hardware/ms_s1_max_strix_halo.yml:4`, `roles/validation/files/aggregate_validation.py:91–94,239–241`

- **D078 · Medium** — Independent validation requires PyTorch XPU evidence but its playbook does not invoke the XPU collector for the newly created evidence directory. — `playbooks/validate.yml:10–29`, `roles/validation/files/aggregate_validation.py:276–283,417–421`

Test reference `tests/test_hardware_validation.py`

- **D079 · High** — Hardware classification grants physical acceptance when the `simulated` field is missing. Reproduced using an unmarked simulation fixture. — `roles/hardware_validation/files/classify_hardware.py:213–226`

- **D080 · High** — GPU identity correlation passes despite duplicate Level Zero UUIDs in the underlying observations when the GPU records contain conflicting identities. — `roles/hardware_validation/files/classify_hardware.py:105–134`

- **D081 · High** — GPU correlation passes when all XPU ordinals are missing, despite requiring a bijective mapping. — `roles/hardware_validation/files/classify_hardware.py:123–142`

- **D082 · High** — Above-4G decoding receives physical acceptance from a bare `true` value without the required firmware observation source or confidence. — `roles/hardware_validation/files/classify_hardware.py:154–163`

- **D083 · Medium** — Resizable BAR detection examines only the first BAR entry. A smaller preceding BAR causes an enabled 32 GiB BAR to be reported as disabled. — `roles/hardware_inventory/files/collect_hardware.py:63–68,107`

- **D084 · Medium** — Hardware collection requires PCIe link fields even for integrated AMD graphics whose production profile explicitly declares PCIe qualification inapplicable. — `roles/hardware_inventory/files/collect_hardware.py:50–61`, `profiles/hardware/ms_s1_max_strix_halo.yml:39–42`

- **D085 · Medium** — Runtime inventory hardcodes the Intel `xe` kernel driver in its provenance record, including on AMD ROCm hosts. — `roles/hardware_inventory/files/collect_hardware.py:280,342–348`

Test reference `tests/test_tuning_contract.py`

- **D086 · High** — Validation reports managed sysctls as `PASS` even when verification is skipped. — `roles/os_tuning/tasks/apply_memory.yml:33–47`, `emit_checks.yml:43–51`

- **D087 · High** — Missing EPP support masks CPU governor read failures and validation mismatches. Both return accepted exit code 5. — `roles/os_tuning/files/set_cpu_power.py:85–91`, `tasks/apply_cpu_power.yml:51,71`

- **D088 · High** — Governor validation examines CPU 0 only. Other CPUs can drift without failing the reported check. — `roles/os_tuning/files/collect_telemetry.py:50–57`, `tasks/emit_checks.yml:14–17`

- **D089 · Medium** — Validation uses telemetry collected before enforcement, potentially reporting failures after successful convergence. — `roles/os_tuning/tasks/main.yml:17–22,99–153,197–198`

- **D090 · Medium** — NUMA fingerprint drift becomes the new baseline after one failed observation, allowing persistent drift to pass subsequently. — `roles/os_tuning/tasks/main.yml:179–194`, `emit_checks.yml:92–97`

- **D091 · Medium** — CPU power changes can be reported as unchanged when one requested attribute already matches. — `roles/os_tuning/files/set_cpu_power.py:67–76`, `tasks/apply_cpu_power.yml:50`

- **D092 · High** — HugeTLB capacity protection permits oversized reservations when host memory discovery fails. — `roles/os_tuning/tasks/safety_gates.yml:7–20`, `roles/os_tuning/files/collect_telemetry.py:213–217`

- **D093 · High** — Kernel drift is checked after memory, I/O, CPU and boot configuration mutations. A mismatched kernel can leave partially applied changes. — `roles/os_tuning/tasks/main.yml:99–153`, `roles/os_tuning/tasks/kernel_drift.yml:6–19`

- **D094 · Medium** — HugeTLB validation checks page count while ignoring page size. Four 2 MiB pages pass a requirement for four 1 GiB pages. — `roles/os_tuning/tasks/emit_checks.yml:33–41,113`

- **D095 · Medium** — Kernel checksum validation accepts an empty manifest and reports successful verification of zero files. — `kernel/checksums/validate_checksums.py:26–29,79–84`

Test reference `tests/test_validation_aggregation.py`

- **D197 · High** — Commissioning records baseline idempotency as passed after a single convergence, without verifying a second unchanged run. `playbooks/commission.yml:131–191`

- **D198 · High** — A required GPU-driver reboot produces an informational message but does not prevent subsequent commissioning phases from executing. `playbooks/commission.yml:305–314,361–380`

- **D199 · High** — PyTorch and inference checkpoints record success even when their corresponding roles were skipped. `playbooks/commission.yml:434–471,480–528`

- **D200 · High** — Existing commissioning checkpoints are preserved with `force: false`, allowing stale acceptance evidence to survive subsequent commissioning attempts. `playbooks/commission.yml:390–406,455–471`, `playbooks/upgrade.yml:103–159`

- **D201 · High** — Validation aggregation accepts an unrecognized blocking-check status and can classify the entire host as healthy. `roles/validation/files/aggregate_validation.py:146–199`

- **D202 · Medium** — Future-dated inference records satisfy the recent-activity requirement. `roles/validation/files/aggregate_validation.py:368–388`

- **D203 · Medium** — A timezone-naive inference timestamp crashes validation aggregation with an unhandled `TypeError`. `roles/validation/files/aggregate_validation.py:377–382`

Test reference `tests/test_hardware_validation.py`

- **D204 · High** — Removing the `simulated` field from a healthy fixture causes the classifier to grant physical acceptance without explicit evidence of physical collection. `roles/hardware_validation/files/classify_hardware.py:213–226`

- **D205 · High** — Duplicate Level Zero UUIDs pass GPU correlation when GPU records retain distinct UUIDs. The classifier trusts conflicting observations. `roles/hardware_validation/files/classify_hardware.py:105–106,122–134`

- **D206 · High** — Dual-GPU physical acceptance succeeds with entirely missing XPU ordinals or distinct negative ordinals. `roles/hardware_validation/files/classify_hardware.py:123–142`

- **D207 · High** — Hardware validation warnings return exit code zero despite `physical_acceptance: false`. Commissioning subsequently records a successful GPU checkpoint. `roles/hardware_validation/files/classify_hardware.py:222–226,357`, `playbooks/commission.yml:390–406`

Test reference `tests/test_hardware_inventory_rocm.py`

- **D208 · High** — The hardware collector requires explicit PCIe link fields even for integrated GPUs whose profile declares PCIe qualification inapplicable. `roles/hardware_inventory/files/collect_hardware.py:58–61`, `profiles/hardware/ms_s1_max_strix_halo.yml:39–42`

- **D209 · Medium** — PCI discovery ignores accelerators identified as `3D controller`, producing incomplete GPU inventories. `roles/hardware_inventory/files/collect_hardware.py:53–55`

- **D210 · Medium** — Resizable BAR detection examines only the first BAR entry, incorrectly rejecting a valid large BAR when a smaller entry appears first. `roles/hardware_inventory/files/collect_hardware.py:65–68,107`

- **D211 · Medium** — Runtime inventory hardcodes the Intel `xe` kernel driver, including on AMD ROCm hosts. `roles/hardware_inventory/files/collect_hardware.py:280,342–345`

- **D212 · High** — ROCm NPU validation accepts a CPU agent carrying the expected NPU name and grants physical acceptance despite conflicting device-type evidence. `roles/hardware_validation/files/classify_hardware.py:268–273`

Test reference `tests/test_storage_contract.py`

- **D213 · High** — Mountpoint validation accepts an unrelated device whenever its filesystem type matches, or its name contains the expected logical-volume name. `roles/storage/tasks/lvm.yml:120–131`

- **D214 · High** — Capacity validation interprets valid LVM sizes such as `1T` and `512M` as zero bytes, allowing the free-space reserve check to pass incorrectly. `roles/storage/tasks/lvm.yml:84–97`

- **D215 · Medium** — Existing oversized logical volumes pass preflight but subsequently trigger the LVM module's default shrink behavior, which refuses the operation without force. `roles/storage/tasks/lvm.yml:99–106,133–139`

- **D216 · Medium** — Storage evidence selects logical volumes by name alone, reporting incorrect capacity when another volume group contains an identically named volume. `roles/storage/tasks/lvm.yml:233–235`

## B14

Accelerator and model artifacts. Verify device execution and exact artifact paths, hashes and rendered download URLs. Reject renamed or incomplete bundles.

Test reference `tests/test_llama_contract.py`

- **D168 · High** — The SYCL validator reports physical acceptance and dual-GPU support from HTTP 200 alone, without examining the response, model, device usage or running commit. `roles/llama_cpp_sycl/files/validate_llama.py:39–61`

- **D169 · High** — Fresh installations copy the compiled executable into a `bin` directory the role never creates. `roles/llama_cpp_sycl/tasks/main.yml:82–93,189–200`

- **D170 · High** — Changed CMake flags and interrupted builds can skip recompilation because configuration depends on Git checkout changes. The commit file is nevertheless written unconditionally when installation is enabled. `roles/llama_cpp_sycl/tasks/main.yml:154–186,217–224`

- **D171 · High** — Replacing the compiled executable does not trigger a service restart. Runtime validation can consequently certify the previous process against the newly declared commit. `roles/llama_cpp_sycl/tasks/main.yml:189–201,240–279`

- **D172 · Medium** — The null default model path prevents the template fallback from taking effect, producing an invalid model argument. `roles/llama_cpp_sycl/defaults/main.yml:29`, `roles/llama_cpp_sycl/templates/llama-server.service.j2:18`

Test reference `tests/test_model_registry_contract.py`

- **D173 · High** — YAML folding inserts a space before `/resolve/`, producing malformed model download URLs. `roles/model_registry/tasks/download_model.yml:69–71`

- **D174 · High** — Artifact paths are flattened to basenames, causing identically named files from different directories to overwrite each other. `roles/model_registry/tasks/download_model.yml:72`

- **D175 · High** — Staging directories are reused across revisions without cleanup. Promotion copies obsolete artifacts into subsequent revisions and is not atomic. `roles/model_registry/tasks/download_model.yml:5–12,91–100`

- **D176 · High** — Disk budgeting selects the first eligible mount instead of the cache filesystem. A fixture with only 5 GiB available incorrectly reported 500 GiB. `roles/model_registry/tasks/disk_budget.yml:2–12`

- **D177 · High** — Garbage collection can delete the currently selected model revision during rollback because retention considers modification time alone. `roles/model_registry/tasks/prune_model_revisions.yml:20–34`

- **D178 · Medium** — Remote materialization stamps are read from the Ansible controller, causing unnecessary downloads and inaccurate materialization evidence. `roles/model_registry/tasks/materialize.yml:12–17`, `roles/model_registry/tasks/evidence.yml:16–21`

- **D179 · Medium** — Model stamps omit artifact paths. Renaming or exchanging files while preserving their hashes leaves the stamp unchanged. `filter_plugins/aihost_validators.py:185–188`

## B15

Eligibility and failover. Recheck queued work against current health, capacity and attestation. Reject stale peers and invalid breaker recovery samples.

Test reference `tests/test_gateway_backup.py`

- **D013 · High** — Queued requests retain obsolete context limits after a worker's capacity shrinks. — `orchestrator_runtime/runtime.py:1527-1541,1579-1588`

- **D014 · High** — Queued requests can dispatch to workers that became unhealthy after initial selection. — `orchestrator_runtime/runtime.py:946-965,1539-1541,1563`

Test reference `tests/test_response_cache.py`

- **D026 · High** — The `least_busy` routing strategy can reselect an open circuit-breaker pool immediately after failover selected a healthy alternative. — `orchestrator_runtime/routing.py:492-503,568-585`

- **D031 · Low** — Resetting a closed circuit breaker retains its consecutive failure count, causing premature reopening. — `orchestrator_runtime/circuit_breaker.py:76-88,167-170`

Test reference `tests/test_ops_guards.py`

- **D227 · High** — The qualification canary renewed an expired attestation for 14 days after receiving an empty completion identifying a different model. It checks only HTTP status and finish reason. [canary.py:33–57](../../../roles/qualification_canary/files/canary.py#L33-L57)

- **D228 · High** — Changing the remote worker and underlying model identifiers preserves the previous attestation’s expiry. Both identifiers are omitted from the renewal identity check. [engines.py:29–46](../../../orchestrator_runtime/engines.py#L29-L46)

- **D229 · Medium** — An empty route list produces a successful canary exit despite performing zero qualification probes. [canary.py:61–68](../../../roles/qualification_canary/files/canary.py#L61-L68)

Test reference `tests/test_orchestrator_observability.py`

- **D230 · High** — Stale workers remain eligible for routing even when strict health reports HTTP 503. [health.py:281–285](../../../orchestrator_runtime/health.py#L281-L285), [runtime.py:946–966](../../../orchestrator_runtime/runtime.py#L946-L966)

- **D231 · High** — Concurrent health observations can leave an unhealthy worker eligible for routing. A controlled race reproduced contradictory health and registry states. [health.py:145–166](../../../orchestrator_runtime/health.py#L145-L166)

- **D232 · High** — Strict health returns HTTP 200 with an expired worker and zero eligible routes. This can cause failover selection to choose an unusable gateway. [health.py:316–326](../../../orchestrator_runtime/health.py#L316-L326), [runtime.py:145–149](../../../orchestrator_runtime/runtime.py#L145-L149), [aihost-failover-endpoint:20–22](../../../scripts/aihost-failover-endpoint#L20-L22)

Test reference `tests/test_gateway_fast_admission.py`

- **D233 · High** — Queued requests dispatch to workers that become unhealthy while waiting. The adapter received the request despite the worker failing eligibility. [runtime.py:1539–1541](../../../orchestrator_runtime/runtime.py#L1539-L1541)

- **D234 · High** — Queued requests retain obsolete context limits. After capacity dropped from 16,384 to 64 tokens, the adapter still received a 512-token completion budget. [runtime.py:1579–1588](../../../orchestrator_runtime/runtime.py#L1579-L1588)

- **D235 · High** — Standard routing dispatches queued requests after worker qualification expires. The post-admission qualification check applies only to CAIS requests. [runtime.py:1563–1578](../../../orchestrator_runtime/runtime.py#L1563-L1578)

Test reference `tests/test_orchestrator_routing.py`

- **D326 · High** — `cost_optimized` reverses circuit-breaker failover and dispatches requests to an open pool. [routing.py:529–538](../../../orchestrator_runtime/routing.py#L529)

- **D327 · High** — `least_busy` also reselects an open pool when its reported utilization is favorable. [routing.py:568–580](../../../orchestrator_runtime/routing.py#L568)

- **D328 · Medium** — Numeric route IDs pass configuration validation but subsequently crash request processing with `AttributeError`. [routing.py:355](../../../orchestrator_runtime/routing.py#L355), [runtime.py:1429](../../../orchestrator_runtime/runtime.py#L1429)

- **D329 · Medium** — Circuit-breaker failover reports `fallback_used=False` even when the configured fallback serves the request. [routing.py:499–503](../../../orchestrator_runtime/routing.py#L499), [runtime.py:1601–1603](../../../orchestrator_runtime/runtime.py#L1601)

Test reference `tests/test_smart_gateway_enterprise.py`

- **D330 · High** — Two invalid provider responses satisfy recovery requirements and close a half-open circuit, despite both requests being rejected. [runtime.py:2094](../../../orchestrator_runtime/runtime.py#L2094), [runtime.py:2244–2250](../../../orchestrator_runtime/runtime.py#L2244)

- **D331 · High** — Requests dispatched before a circuit trips can complete during recovery and falsely count as successful recovery probes. [circuit_breaker.py:98–121](../../../orchestrator_runtime/circuit_breaker.py#L98)

- **D332 · Medium** — Manual reset of a closed circuit preserves consecutive failures, allowing premature trips after reset. [circuit_breaker.py:76–88](../../../orchestrator_runtime/circuit_breaker.py#L76), [circuit_breaker.py:167–170](../../../orchestrator_runtime/circuit_breaker.py#L167)

Test reference `tests/test_gateway_platform.py`

- **D333 · High** — An evidence-write failure during capacity refresh leaves a worker serving the wrong model eligible for dispatch until another successful refresh. [capacity.py:107–126](../../../orchestrator_runtime/capacity.py#L107), [capacity.py:135–158](../../../orchestrator_runtime/capacity.py#L135)

- **D334 · High** — Concurrent health observations can leave the health monitor reporting a healthy worker while the scheduling registry considers it unhealthy. [health.py:147–172](../../../orchestrator_runtime/health.py#L147)

- **D335 · Medium** — Recovery reports `triggered=True` when no recovery command is configured because the evidence-only callback counts as a recovery action. [health.py:192–216](../../../orchestrator_runtime/health.py#L192), [runtime.py:522–525](../../../orchestrator_runtime/runtime.py#L522)

Test reference `tests/test_ops_guards.py`

- **D477 · High** — The qualification canary renews attestation for 14 days even when the completion contains no message or returns an incorrect answer. It checks only HTTP 200 and `finish_reason=stop`. [Canary L26–53](../../../roles/qualification_canary/files/canary.py#L26)

- **D478 · High** — A changed remote worker ID or underlying remote model ID retains the previous attestation extension. Neither identity is included in the renewal comparison. [Canary L51–53](../../../roles/qualification_canary/files/canary.py#L51), [Engines L35–43](../../../orchestrator_runtime/engines.py#L35)

- **D479 · Medium** — When no production routes qualify, `canary_routes` remains undefined and the Ansible role attempts to serialize it. [Tasks L2–10](../../../roles/qualification_canary/tasks/main.yml#L2), [L24–27](../../../roles/qualification_canary/tasks/main.yml#L24)

## B16

Cache and outcomes. Compare warm and cold routing under changed retry context. Preserve correlation and apply each outcome once.

Test reference `tests/test_response_cache.py`

- **D025 · High** — Cache hits bypass retry escalation and previous-outcome routing, returning the original answer when a different model should handle the retry. — `orchestrator_runtime/runtime.py:1304-1313,1407-1412`

- **D028 · Medium** — Cached responses cannot receive client outcome reports because their request IDs are absent from the outcome index. — `orchestrator_runtime/runtime.py:1337-1345,2435`

- **D029 · Medium** — Duplicate and contradictory outcome reports inflate success and failure statistics. This is an existing documented gap. — `orchestrator_runtime/runtime.py:771-779`, `docs/design/07-capability-aware-scheduling.md:388-390`

Test reference `tests/test_response_cache.py`

- **D255 · High** — Provider-generated tool calls are cached and replayed when the original request contains no tool declarations. The second request received the identical action proposal without inference. [cache.py:106–115](../../../orchestrator_runtime/cache.py#L106-L115), [runtime.py:1666–1675](../../../orchestrator_runtime/runtime.py#L1666-L1675)

- **D256 · High** — Changing a worker’s public model alias leaves cached responses available under the retired alias. An uncached request correctly rejected the same alias. [runtime.py:1300–1313](../../../orchestrator_runtime/runtime.py#L1300-L1313)

- **D257 · Medium** — Cache hits lose eight response headers, including termination classification, served model and context limits. [runtime.py:1316–1345](../../../orchestrator_runtime/runtime.py#L1316-L1345)

- **D258 · Medium** — LRU eviction removes valid entries while retaining expired entries with shorter TTLs. [cache.py:289–308](../../../orchestrator_runtime/cache.py#L289-L308)

Test reference `tests/test_response_cache.py`

- **D319 · High** — Cache hits bypass retry and previous-failure escalation. Both scenarios returned the cached lead-worker answer, while bypassing the cache correctly selected the deep worker. Production inventory explicitly defines both escalation rules. [runtime.py:1304–1313](../../../orchestrator_runtime/runtime.py#L1304), [inventory:530–538](../../../inventory/production/host_vars/ai-5820-01.yml#L530)

- **D320 · High** — Cache keys omit session affinity. A non-canary session received a candidate worker’s cached response, while bypassing the cache correctly selected production. [runtime.py:1304–1313,1438–1441](../../../orchestrator_runtime/runtime.py#L1304)

- **D321 · Medium** — Cached requests cannot receive outcome feedback. Reporting an outcome for a successful cache hit returned `not_found` because the hit bypasses outcome registration. [runtime.py:1337–1345,2435](../../../orchestrator_runtime/runtime.py#L1337)

- **D322 · Medium** — Cache hits omit the `X-AIHost-Termination` header, losing termination information available on the original response. [runtime.py:1316–1324,2498](../../../orchestrator_runtime/runtime.py#L1316)

Test reference `tests/test_gateway_platform.py`

- **D323 · Medium** — Duplicate outcome reports inflate success statistics. One completion reported twice as passing and once as failing produced three counted outcomes and a 66.67% pass rate. [runtime.py:775–793](../../../orchestrator_runtime/runtime.py#L775)

- **D324 · High** — Evidence-write failures leave routing state and counters modified. A failed report still triggered escalation on the subsequent request. [runtime.py:775–784](../../../orchestrator_runtime/runtime.py#L775)

- **D325 · High** — Identical request IDs across clients overwrite outcome history. The original client subsequently receives `not_found` for its own completion. [runtime.py:796–807](../../../orchestrator_runtime/runtime.py#L796)

Test reference `tests/test_orchestrator_runtime.py`

- **D372 · High** — Cached responses bypass retry escalation. A second attempt received the original `lead` response when uncached routing selected `deep`. [runtime.py:1304–1313](../../../orchestrator_runtime/runtime.py#L1304), [runtime.py:1407–1412](../../../orchestrator_runtime/runtime.py#L1407)

- **D373 · High** — Reporting a failed outcome does not prevent the same cached response from being returned when failure-based escalation should select another pool. [runtime.py:1312–1345](../../../orchestrator_runtime/runtime.py#L1312)

- **D374 · High** — Cache keys omit session affinity used for canary selection. A non-canary session received a cached canary response. [runtime.py:1304–1311](../../../orchestrator_runtime/runtime.py#L1304), [runtime.py:1438–1441](../../../orchestrator_runtime/runtime.py#L1438)

- **D375 · High** — Unsolicited provider tool calls are cached and replayed despite the cache’s explicit action-replay exclusion. [cache.py:106–115](../../../orchestrator_runtime/cache.py#L106), [runtime.py:1666–1677](../../../orchestrator_runtime/runtime.py#L1666)

- **D376 · Medium** — Valid custom route IDs beginning with `engineering-auto` cause an uncaught `KeyError` because automatic routing recognizes only four hardcoded names. [runtime.py:923–925](../../../orchestrator_runtime/runtime.py#L923), [runtime.py:1466–1469](../../../orchestrator_runtime/runtime.py#L1466)

Test reference `tests/test_response_cache.py`

- **D437 · High** — Cache identity omits retry attempt and previous outcome. A second attempt received the original worker's cached response despite routing policy selecting a different pool. — [runtime.py:1304–1312](../../../orchestrator_runtime/runtime.py#L1304-L1312), [1408–1411](../../../orchestrator_runtime/runtime.py#L1408-L1411)

- **D438 · High** — `reload_configuration()` changes routing rules without invalidating cached responses. Requests continued receiving responses from the previous route. — [runtime.py:615–639](../../../orchestrator_runtime/runtime.py#L615-L639)

- **D439 · High** — Unsolicited provider tool calls are cached and replayed when the original request declared no tools, defeating the cache's action-replay protection. — [cache.py:106–115](../../../orchestrator_runtime/cache.py#L106-L115), [runtime.py:1666–1676](../../../orchestrator_runtime/runtime.py#L1666-L1676)

- **D440 · Medium** — Cache hits receive fresh request IDs without corresponding outcome records. Reporting an outcome for a successful cached response returns `not_found`. — [runtime.py:1337–1345](../../../orchestrator_runtime/runtime.py#L1337-L1345), [772–774](../../../orchestrator_runtime/runtime.py#L772-L774)

## B17

Provider streams. Replay split frames, malformed calls, empty deltas and conflicting terminal events. Emit only validated calls and one terminal outcome.

Test reference `tests/test_tiered_quotas.py`

- **D024 · Medium** — Streaming telemetry counts empty completion frames as inter-token latency observations, distorting displayed generation speed. — `orchestrator_gateway/asgi.py:444-450`, `vllm-top/src/fleet/telemetry.rs:122-130`

Test reference `tests/test_gateway_provider_adapter_contract.py`

- **D240 · High** — Conflicting terminal frames overwrite the original completion reason. A `length` termination followed by additional content and `stop` was accepted as successful. [stream_adapter.py:307–336](../../../orchestrator_runtime/stream_adapter.py#L307-L336)

- **D241 · High** — A `content_filter` termination containing malformed tool arguments bypasses argument validation and is converted into a successful tool-call response. [runtime.py:2254–2271](../../../orchestrator_runtime/runtime.py#L2254-L2271), [runtime.py:2334–2346](../../../orchestrator_runtime/runtime.py#L2334-L2346)

- **D242 · High** — Invalid tool arguments reach the streaming callback before validation rejects the response. [runtime.py:2079–2089](../../../orchestrator_runtime/runtime.py#L2079-L2089)

- **D243 · Medium** — A malformed, list-valued finish reason raises an uncaught `TypeError` during terminal validation. [runtime.py:2244–2246](../../../orchestrator_runtime/runtime.py#L2244-L2246)

Test reference `tests/test_streaming_backpressure.py`

- **D305 · High** — Streaming accepts content after a terminal event and allows subsequent finish reasons to overwrite earlier ones. Reproduced a truncated `length` response being reported as `stop`. [stream_adapter.py:307–336](../../../orchestrator_runtime/stream_adapter.py#L307)

- **D306 · High** — Interrupted tool-call generation remains eligible for automatic failover because buffered tool fragments do not mark generation as committed. Reproduced `_failover=True` after receiving partial tool arguments. [runtime.py:2053–2069](../../../orchestrator_runtime/runtime.py#L2053), [failover.py:32–38](../../../orchestrator_runtime/failover.py#L32)

- **D307 · Medium** — Streaming can accept a terminal `[DONE]` event after deadline expiry. Reproduced successful completion with a 60 ms delayed terminal event against a 20 ms deadline. [stream_adapter.py:275–293](../../../orchestrator_runtime/stream_adapter.py#L275)

Test reference `tests/test_gateway_provider_contract.py`

- **D308 · High** — A provider returning `stop` alongside malformed tool arguments bypasses argument validation. The gateway returns HTTP 200 and changes the finish reason to `tool_calls`. [runtime.py:2254–2263,2334–2339](../../../orchestrator_runtime/runtime.py#L2254)

- **D309 · High** — A provider’s `content_filter` termination is overwritten with `tool_calls` when tool calls are present, losing the original termination classification. [runtime.py:2334–2346](../../../orchestrator_runtime/runtime.py#L2334)

- **D310 · High** — Streaming publishes malformed tool arguments before validating them. The client receives the invalid tool-call frame followed by an `invalid_provider_response` error. [runtime.py:2079–2089,2254–2271](../../../orchestrator_runtime/runtime.py#L2079)

- **D311 · Medium** — The gateway accepts tool calls missing function names, then rejects its own returned message when submitted as conversation history. [runtime.py:2254–2263](../../../orchestrator_runtime/runtime.py#L2254), [chat_contract.py:258–273](../../../orchestrator_gateway/chat_contract.py#L258)

Test reference `tests/test_orchestrator_runtime.py`

- **D358 · High** — Malformed tool arguments bypass validation when the provider returns `finish_reason: stop`. The gateway subsequently reports a successful tool call. [runtime.py:2254–2263](../../../orchestrator_runtime/runtime.py#L2254), [runtime.py:2337](../../../orchestrator_runtime/runtime.py#L2337)

- **D359 · High** — Provider `content_filter` termination is overwritten with `tool_calls` when calls are present, misrepresenting the provider’s outcome. [runtime.py:2334–2340](../../../orchestrator_runtime/runtime.py#L2334)

- **D360 · High** — Tool calls missing their function name, type and identifier are accepted as successful completions. [runtime.py:2255–2263](../../../orchestrator_runtime/runtime.py#L2255)

- **D361 · Medium** — A non-scalar finish reason raises an uncaught `TypeError` instead of producing a controlled invalid-provider response. [runtime.py:2244–2246](../../../orchestrator_runtime/runtime.py#L2244)

- **D362 · High** — Streaming forwards malformed tool arguments before validation rejects the completion. [runtime.py:2081–2089](../../../orchestrator_runtime/runtime.py#L2081), [runtime.py:2254–2271](../../../orchestrator_runtime/runtime.py#L2254)

- **D363 · High** — SSE content arriving after a terminal frame is accepted, and a later `stop` overwrites an earlier `length` termination. [stream_adapter.py:307–329](../../../orchestrator_runtime/stream_adapter.py#L307)

- **D364 · High** — Conflicting tool-call identifiers at the same stream index are silently merged, producing a reconstructed call with the wrong identity. [stream_adapter.py:313–320](../../../orchestrator_runtime/stream_adapter.py#L313)

Test reference `tests/test_orchestrator_runtime.py`

- **D432 · High** — Malformed tool arguments reach streaming clients before validation rejects the response. — [runtime.py:2083–2089](../../../orchestrator_runtime/runtime.py#L2083-L2089), [2254–2271](../../../orchestrator_runtime/runtime.py#L2254-L2271)

- **D433 · High** — A provider reporting `stop` alongside malformed tool arguments bypasses argument validation. The gateway returns success and changes the finish reason to `tool_calls`. — [runtime.py:2254–2263](../../../orchestrator_runtime/runtime.py#L2254-L2263), [2337](../../../orchestrator_runtime/runtime.py#L2337)

- **D434 · Medium** — Tool calls with empty identifiers and function names pass validation and are returned as successful completions. — [runtime.py:2255–2264](../../../orchestrator_runtime/runtime.py#L2255-L2264)

- **D435 · High** — Conflicting tool-call IDs sharing an index are silently merged. The reproduced response combined two function names and retained the second identifier. — [stream_adapter.py:313–320](../../../orchestrator_runtime/stream_adapter.py#L313-L320)

- **D436 · Medium** — Content following a terminal stream frame is accepted. A later `stop` overwrote an earlier `length` termination, concealing truncation. — [stream_adapter.py:307–329](../../../orchestrator_runtime/stream_adapter.py#L307-L329)

Test reference `tests/test_responses_endpoint.py`

- **D491 · High** — Malformed tool arguments are streamed to clients before validation rejects the provider response. [Runtime L2087–2089](../../../orchestrator_runtime/runtime.py#L2087), [L2254–2271](../../../orchestrator_runtime/runtime.py#L2254)

- **D492 · High** — Malformed tool arguments bypass validation when the provider reports `finish_reason=stop`. The gateway emits `response.completed` with invalid JSON arguments. [Runtime L2255](../../../orchestrator_runtime/runtime.py#L2255)

- **D493 · High** — A provider’s `content_filter` termination is overwritten when tool calls are present, producing a completed response instead of an incomplete one. [Runtime L2337](../../../orchestrator_runtime/runtime.py#L2337)

- **D494 · Medium** — Cancellation after partial output closes the HTTP 200 stream without a terminal response event. [ASGI L556–571](../../../orchestrator_gateway/asgi.py#L556)

- **D495 · Medium** — Failed streaming responses leave previously emitted output items marked `in_progress` inside the terminal failure payload. [Responses L275–277](../../../orchestrator_gateway/responses.py#L275)

Test reference `tests/test_gateway_provider_adapter_contract.py`

- **D496 · High** — The streaming adapter accepts additional content after a terminal finish reason and allows a subsequent `stop` to overwrite `length`, concealing truncation. [Adapter L300–336](../../../orchestrator_runtime/stream_adapter.py#L300)

- **D497 · High** — Reasoning-only generation without provider usage reports zero estimated completion tokens, understating consumption and quota charges. [Accounting L57–68](../../../orchestrator_runtime/token_budget.py#L57), [Runtime L2312–2313](../../../orchestrator_runtime/runtime.py#L2312)

- **D498 · Medium** — Gateway-peer translation removes the thinking configuration before stream normalization, suppressing explicitly enabled reasoning deltas. [Adapter L149–159](../../../orchestrator_runtime/stream_adapter.py#L149), [L272–273](../../../orchestrator_runtime/stream_adapter.py#L272)

- **D499 · Medium** — A trailing empty usage object overwrites previously received exact token counts, causing the gateway to substitute estimates. [Adapter L323–324](../../../orchestrator_runtime/stream_adapter.py#L323)

## B18

Responses and compaction. Round-trip chained turns and pending calls through failover. Reject empty or truncated compaction without losing history.

Test reference `tests/test_gateway_release_identity.py`

- **D002 · High** — Compaction can return HTTP 200 with empty output after a filtered completion, losing conversation history. — `orchestrator_gateway/responses.py:298-303`, `asgi.py:686`

- **D003 · High** — Single-turn compaction discards the entire recent turn, including outstanding function calls. — `orchestrator_gateway/responses.py:315-329`

- **D004 · Medium** — Truncated summaries are returned as successful compactions without propagating the top-level incomplete status. — `orchestrator_gateway/responses.py:246-251,298-303`

- **D006 · Low** — Invalid falsy `text` values such as `false` bypass Responses request type validation. — `orchestrator_gateway/responses.py:166-168`

Test reference `tests/test_responses_endpoint.py`

- **D312 · High** — Compaction of a single user turn discards the latest turn and any outstanding function calls, despite the explicit requirement to preserve them. [responses.py:315–330](../../../orchestrator_gateway/responses.py#L315)

- **D313 · High** — Compaction returns HTTP 200 when the summarizer produces empty output due to truncation or content filtering. Earlier conversation history disappears without an incomplete-response indication. [responses.py:298–303](../../../orchestrator_gateway/responses.py#L298)

- **D314 · Medium** — Partial provider usage produces contradictory accounting. Eight input tokens and twelve total tokens were translated into zero output tokens while retaining the total of twelve. [responses.py:265–269](../../../orchestrator_gateway/responses.py#L265)

- **D315 · Medium** — A null provider completion-token count raises `TypeError` during response rendering, potentially losing an otherwise successful generation. [responses.py:265–269](../../../orchestrator_gateway/responses.py#L265)

Test reference `tests/test_responses_endpoint.py`

- **D365 · High** — Chained responses retain previous instructions alongside replacement instructions, allowing contradictory system directives to accumulate. [responses.py:106–126](../../../orchestrator_gateway/responses.py#L106)

- **D366 · High** — Compaction of a single user turn discards its original tool calls and results instead of preserving the latest turn. [responses.py:315–329](../../../orchestrator_gateway/responses.py#L315)

- **D367 · High** — Compaction returns HTTP 200 when the summarizer produces only filtered content or tool calls. Earlier conversation history disappears without a replacement summary. [responses.py:298–303](../../../orchestrator_gateway/responses.py#L298)

- **D368 · High** — Response-store failures propagate uncaught exceptions after generation. Streaming can emit completed output items without a terminal response event. [responses.py:264–273](../../../orchestrator_gateway/responses.py#L264), [state.py:51–68](../../../orchestrator_runtime/state.py#L51)

Test reference `tests/test_gateway_failover.py`

- **D483 · High** — Failover forwards `previous_response_id` for Loom requests despite gateway-local conversation storage. A valid primary conversation fails on standby with `previous_response_id not found or expired`. [Forwarder L18–24](../../../scripts/aihost-local-failover#L18), [Response store L93–119](../../../orchestrator_gateway/responses.py#L93)

- **D484 · High** — The proxy silently drops request deadlines, session affinity, priority and retry metadata before dispatch. [Forwarder L74–76](../../../scripts/aihost-local-failover#L74), [Gateway L637–643](../../../orchestrator_gateway/asgi.py#L637)

- **D485 · Medium** — The proxy discards upstream termination and routing-reason headers, obscuring truncated responses and fallback decisions. [Forwarder L78–82](../../../scripts/aihost-local-failover#L78)

- **D486 · Medium** — Caller-supplied request IDs are discarded, breaking correlation between client and gateway records. [Forwarder L74–76](../../../scripts/aihost-local-failover#L74), [Gateway L347](../../../orchestrator_gateway/asgi.py#L347)

Test reference `tests/test_responses_endpoint.py`

- **D487 · High** — Previous request instructions persist across conversation continuations. Supplying replacement instructions leaves both system messages in the dispatched history. [Response store L106–126](../../../orchestrator_gateway/responses.py#L106)

- **D488 · High** — Compaction can silently discard historical context when the summarizer reaches its token limit without producing text. The returned object contains only recent items. [Compaction L298–303](../../../orchestrator_gateway/responses.py#L298)

- **D489 · Medium** — Compaction removes the response-level incomplete status and truncation details, allowing partial summaries to be replayed without that warning. [Response L246–251](../../../orchestrator_gateway/responses.py#L246), [Compaction L298–303](../../../orchestrator_gateway/responses.py#L298)

- **D490 · Medium** — Single-turn compaction retains zero original items, including tool calls and their results, despite the stated last-turn preservation behavior. [Compaction L315–337](../../../orchestrator_gateway/responses.py#L315)

## B19

Registry consistency. Reject partial configuration and preserve pending usage and telemetry across reload.

Test reference `tests/test_qualification_correctness.py`

- **D259 · High** — Failed configuration reloads partially replace routing rules while retaining stale cached responses. Identical requests returned different models depending on cache usage. [runtime.py:532–563](../../../orchestrator_runtime/runtime.py#L532-L563)

Test reference `tests/test_client_telemetry_api.py`

- **D447 · High** — Administrative configuration reload discards unflushed token usage. A reproduced reload reduced recorded consumption from 23 tokens to 11. — [runtime.py:551–557](../../../orchestrator_runtime/runtime.py#L551-L557)

- **D448 · High** — Administrative reload replenishes exhausted request-rate quotas immediately. A one-request-per-minute client successfully submitted a second request after reload. — [clients.py:354–369](../../../orchestrator_runtime/clients.py#L354-L369)

- **D449 · High** — Invalid client configuration causes reload failure after new routing rules have already taken effect, leaving a partially applied configuration. — [runtime.py:538–557](../../../orchestrator_runtime/runtime.py#L538-L557)

- **D450 · Medium** — Telemetry records sharing a request ID overwrite each other across clients, causing the original client's record to disappear. — [telemetry.py:362–379](../../../orchestrator_runtime/telemetry.py#L362-L379)

- **D451 · Medium** — Updating an existing telemetry record retains its original insertion position, causing newer measurements to be evicted before older ones. — [telemetry.py:365–369](../../../orchestrator_runtime/telemetry.py#L365-L369)

## B20

Benchmark integrity. Interrupt producers, simulate thermal abort and compare timing and counts with raw samples. Incomplete runs cannot qualify.

Test reference `tests/test_single_host_qualification.py`

- **D042 · Medium** — The qualification runner accepts durations up to 3,600 seconds while limiting requests to 500. Durations of 3,006 seconds or longer cannot satisfy the minimum completion gate. — `evaluations/qualify_single_host.py:266,284,313–314`

Test reference `tests/test_capability_mix_research_contract.py`

- **D049 · High** — Benchmark validation accepts interrupted executions marked `PASS` and `VALID`, contradicting the benchmark runner’s own classification rules. — `scripts/validate_contract.py:335–396`, `roles/benchmarking/files/run_benchmark.py:928–940`

- **D050 · High** — Benchmark validation accepts successful results containing explicit validity failures, including workload mismatches. — `scripts/validate_contract.py:345–374`

- **D051 · Medium** — The orchestration evaluator awards full marks to calculator calls missing mandatory arguments. — `evaluations/capability_mix/orchestration_probe.py:36–49,129–145`

- **D052 · Medium** — The calculator evaluator accepts incorrect numerical answers through substring matching. Answering `1323` instead of `323` receives full marks. — `evaluations/capability_mix/orchestration_probe.py:46–49`

- **D053 · Medium** — Routing evaluation accepts whitespace-only stop conditions despite the rubric requiring an explicit stopping rule. — `evaluations/capability_mix/orchestration_probe.py:61–67`

- **D054 · High** — CAIS qualification accepts a serving reasoning budget different from the declared profile and fails to detect reasoning-mode changes during qualification. — `evaluations/cais/run_qualification.py:96–99,145–148,158–166`

Test reference `tests/test_benchmark_remediation.py`

- **D055 · High** — Real benchmark reports contain hardcoded measurements for GPU temperature, system RAM and prompt throughput. A simulated sensor reading of 77°C produced a reported measurement of 62°C. — `roles/benchmarking/files/run_benchmark.py:1230–1242,1273–1288`

- **D056 · High** — Thermal abort stops result collection while queued inference requests continue executing. All three mocked requests executed despite an already-triggered abort. — `run_benchmark.py:1656–1674`

- **D057 · High** — Missing GPU temperature sensors and subsequent telemetry loss remain undetected once any sensor has returned a valid reading. — `run_benchmark.py:324–338,1703–1708`

- **D058 · Medium** — Peak GPU temperature reporting retains only the latest sample. An 83°C peak disappeared after a subsequent 45°C reading. — `run_benchmark.py:327–328,352–356,1691`

- **D059 · High** — A benchmark with two failed requests and one successful request receives `PASS` and `VALID`. — `run_benchmark.py:1724–1767`

- **D060 · High** — Benchmark correctness reports successful deterministic sentinel validation even when the sentinel is disabled and zero responses were validated. — `run_benchmark.py:1311–1313,1749–1758,1811–1813`

- **D061 · High** — Successful llama.cpp requests omit `sample_class`, causing every successful response to be excluded from measured results. — `run_benchmark.py:601–608,1071,1520–1521`

- **D062 · High** — Truncated streaming responses containing partial text are accepted without a completion marker or finish reason. — `run_benchmark.py:479–501,520–548`

- **D063 · Medium** — The worker watchdog returns exit code zero in `--once` mode after an exception prevents the monitoring cycle from completing. — `scripts/worker_watchdog.py:221–228`

Test reference `tests/test_contract_validation.py`

- **D104 · High** — Benchmark validation accepts `PASS` and `VALID` alongside an explicit `CORRECTNESS_FAILURE` reason. — `scripts/validate_contract.py:345–374`

- **D105 · High** — An interrupted benchmark can be accepted as valid despite the benchmark producer classifying interrupted runs as incomplete. — `scripts/validate_contract.py:335–396`, `roles/benchmarking/files/run_benchmark.py:1759–1767`

- **D106 · High** — Physical benchmark validation accepts an observed model different from the expected model. — `scripts/validate_contract.py:390–396`, `roles/benchmarking/files/run_benchmark.py:777–778`

- **D107 · High** — The evidence validator accepts failed per-host recap counters when aggregate totals falsely report zero failures. The separate manifest validator detects this inconsistency. — `scripts/validate_contract.py:180–202,245–251,275`

All references below are in `roles/benchmarking/files/run_benchmark.py`. Test reference `tests/test_benchmark_remediation.py`

- **D108 · High** — Thermal abort stops collecting results while previously submitted benchmark requests continue executing. — 1656–1674

- **D109 · High** — Successful llama.cpp requests lack `sample_class` and are excluded from measured results, producing `NOT_RUN`. — 601–608, 1071, 1520–1521, 1740–1746

- **D110 · High** — Truncated streaming responses are accepted as successful without a finish reason or completion marker. — 480–505, 520–555

- **D111 · High** — Physical benchmark evidence always writes an empty raw telemetry file, discarding collected samples. — 1934, 1954–1955

- **D112 · High** — Service identity is collected only before execution. Mid-run restarts and invocation changes escape detection. — 52–54, 1601–1609, 1697–1715

- **D113 · Medium** — Workload hashes and token counts exclude the correctness instruction appended to the actual prompt. — 1052–1062, 1630–1634, 1803–1807

- **D114 · Medium** — Request timeouts are classified as connection failures, leaving timeout counters at zero. — 512–518, 1080

- **D115 · Medium** — The correctness check accepts a marker anywhere in the response despite explicitly requiring it at the beginning. — 562–564, 1634

Test reference `tests/test_benchmark_contract.py`

- **D180 · High** — Thermal abort stops collecting results while already queued benchmark requests continue executing. All four mocked requests ran despite an active abort. `roles/benchmarking/files/run_benchmark.py:1656–1674`

- **D181 · High** — The benchmark accepts a wall-clock duration budget but never enforces it during request execution. Scheduled benchmarks can exceed their declared limits. `roles/benchmarking/files/run_benchmark.py:1653–1687,1888`

- **D182 · Medium** — Request exceptions receive duplicate identifiers and are always classified as measured requests, including failed warmups. `roles/benchmarking/files/run_benchmark.py:1674–1679`

- **D183 · Medium** — Real benchmark evidence advertises raw telemetry but always writes an empty telemetry file. `roles/benchmarking/files/run_benchmark.py:1934,1954–1955`

- **D184 · Medium** — Scheduled simulated benchmark indexes reference the wrong output directory, leaving broken evidence references. `roles/benchmarking/tasks/main.yml:125–130,145–162`

- **D185 · Medium** — Catalog validation accepts negative model sizes and Boolean tensor-parallel values, producing invalid sizing assessments. `filter_plugins/aihost_validators.py:191–194,229–233,273–280`

All references below are in `roles/benchmarking/files/run_benchmark.py`. Test reference `tests/test_benchmark_remediation.py`

- **D186 · High** — Successful llama.cpp requests lack `sample_class`, causing every result to be excluded from measured metrics and the benchmark to report `NOT_RUN`. Lines 601–608, 1071, 1520–1521, 1740–1746.

- **D187 · High** — Truncated vLLM streams are accepted as successful completions whenever any text arrived. Lines 480–505, 522–548.

- **D188 · High** — Real benchmark passes claim deterministic correctness verification even when sentinel validation was disabled. Lines 1311–1313, 1326–1334, 1911–1912.

- **D189 · Medium** — Sentinel validation accepts the expected marker anywhere in the response despite explicitly requiring it at the beginning. Lines 562–564, 1632–1634.

- **D190 · Medium** — Request timeouts are classified as connection failures, leaving the timeout counter at zero. Lines 512–517, 1080.

- **D191 · Medium** — llama.cpp time-to-first-token is calculated by subtracting prompt processing from total elapsed time, effectively reporting generation duration. Lines 591–605.

## B21

Qualification. Reject empty selections, failed oracles, malformed arguments and wrong identities. Require the intended task, worker and complete output.

Test reference `tests/test_gateway_backup.py`

- **D016 · High** — Tool qualification accepts calls missing required arguments, potentially awarding unsupported capability verification. — `evaluations/engx/qualify.py:103,129-136,163-164`

- **D017 · Medium** — Parallel tool qualification passes two unrelated `run_tests` calls despite explicitly requesting two file reads. — `evaluations/engx/qualify.py:187-196`

- **D018 · Medium** — Output-contract qualification accepts Markdown-wrapped JSON and malformed, incomplete Python file blocks. — `evaluations/engx/qualify.py:425-441,454-457`

Test reference `tests/test_single_host_qualification.py`

- **D040 · High** — The malicious-model-output evaluation executes the ordinary success fixture with empty model output. It reports successful validation without exercising the declared scenario. — `evaluations/run_contracts.py:49–76`, `evaluations/cooperative-cases.yml:48–51`

- **D041 · High** — Soak qualification counts empty completed streams and responses containing empty choice objects as successful generations. Both reproduced locally. — `evaluations/qualify_single_host.py:255–256,284–286`

References are relative to `evaluations/nexus_e2e/`.

- **D116 · High** — Best-of-N comparison always declares sequential repair superior, even when its acceptance rate is substantially lower. — `scripts/compare_bon_vs_solo.py:55–63`

- **D117 · High** — Dual comparison attributes zero escapes to every matching arm when only one achieved zero escapes. — `scripts/compare_dual_vs_solo.py:107–115`

- **D118 · High** — Single-attempt and three-attempt solo evaluations can overwrite each other's evidence when sharing a stamp, contaminating baseline comparisons. — `scripts/run_bon_vs_solo.sh:26–30`, `scripts/run_solo_baselines.sh:26–30`, `drivers/solo.py:274–279`

- **D119 · Medium** — Best-of-N improvement is hardcoded to 10 percentage points and a specific corrected task regardless of actual results. — `scripts/compare_bon_vs_solo.py:49–50`

- **D120 · Medium** — Comparison declares token budgets nearly identical without checking their difference. — `scripts/compare_bon_vs_solo.py:58–60`

References are relative to `evaluations/nexus_e2e/drivers/` unless otherwise specified.

- **D121 · High** — A failed oracle recheck can still produce an accepted result when the reviewer identifies a supported finding. — `dual.py:225–236,282–287`

- **D122 · High** — Reviewer timeouts are recorded as completed, clean reviews and can contribute to accepted results. — `dual.py:192,219–228`

- **D123 · High** — Dual and best-of-N evidence packets assert stable serving identity by copying the initial snapshot into the final observation. — `dual.py:332–339`, `best_of_n.py:205–210`

- **D124 · High** — The dual driver reconstructs submissions from responses truncated to 12,000 characters, potentially reviewing different code from the original oracle-tested submission. — `dual.py:123–154`, `evaluations/engx/engx.py:309–317`

- **D125 · Medium** — Finding investigation mistakes descriptive words for symbol names, incorrectly supporting claims about existing functions. — `dual.py:111–118`

- **D126 · Medium** — Worker-call accounting counts implementation as one call regardless of retry attempts. — `dual.py:140–142,345,395–397`

All references are in `evaluations/engx/engx.py`.

- **D127 · High** — Mutation testing counts infrastructure failures and timeouts as successfully detected defects. Five simulated timeouts produced a passing score of 5/5. — 56–60, 123–135

- **D128 · High** — Corpus fingerprints exclude mutation variants and deliverable definitions. Different evaluation criteria can share an identical digest. — 30–34

- **D129 · Medium** — Failed model requests are recorded in history but excluded from attempt counts and model execution time. — 295–305

- **D130 · Medium** — A response containing an empty `choices` array crashes the evaluation with `IndexError`, interrupting subsequent trials. — 296–306

- **D131 · Medium** — A task filter matching no tasks causes `ZeroDivisionError` during summary generation. — 340–358

- **D132 · Medium** — Partial and final results are overwritten directly. Interruption during serialization can destroy previously preserved evidence. — 349–352, 367–370

References are relative to `evaluations/`.

- **D133 · High** — Qualification attributes passing results to a declared artifact even when trial metadata identifies a different artifact. — `engx/qualify.py:549–564`

- **D134 · High** — Repeating qualification with the same label on the same day overwrites previous evidence under an identical evidence ID. — `engx/qualify.py:556–567`

- **D135 · Medium** — The summary generator includes partial result files that lack summaries, causing `KeyError` during normal aggregation. — `engx/engsum.py:4–5`, `engx/engx.py:349–352`

- **D136 · Medium** — Duplicate task and repetition records produce contradictory trial-level and task-level acceptance statistics. — `nexus_e2e/scripts/analyze_complementarity.py:52–58,165–173`

- **D137 · Medium** — String-valued `"false"` acceptance records are counted as successful trials. — `nexus_e2e/scripts/analyze_complementarity.py:55`

- **D138 · Low** — A confirmed reasoning-budget hit is displayed as unavailable when another attempt lacks budget telemetry. — `engx/report.py:74–79,88`

All references are in `evaluations/engx/qualify.py`.

- **D139 · High** — Tool qualification accepts `read_file` calls missing the required `path` argument. — 102–105, 129–136, 155–164

- **D140 · High** — Parallel tool qualification passes two unrelated `run_tests` calls despite explicitly requesting two file reads. — 187–195

- **D141 · High** — Long-context qualification accepts substantially undersized prompts after exhausting sizing attempts. — 370–385, 397–400

- **D142 · High** — Passphrase generation repeatedly reseeds the random generator, producing three identical words. Substring matching accepts a response listing every possible passphrase. — 389–400

- **D143 · High** — Over-context qualification accepts unrelated HTTP 400 errors mentioning “context,” even when the measured prompt fits comfortably. — 509–516

- **D144 · Medium** — Agent-loop qualification can pass after exhausting its step limit without a final response or executing the requested visible tests. — 235–266

References are relative to `evaluations/engx/`. Test reference `tests/test_gateway_sustained_probe.py`

- **D145 · High** — Sustained qualification accepts a different worker whose name begins with the expected worker's name. — `gateway_sustained_probe.py:49–50`

- **D146 · High** — Sustained and breakpoint probes accept streams containing explicit JSON error payloads alongside otherwise valid completion events. — `gateway_sustained_probe.py:113–154`, `gateway_load.py:49–61`

- **D147 · High** — A temporary observer heartbeat failure stops request generation but can disappear from the final verdict when the heartbeat recovers. — `gateway_sustained_probe.py:230–234,265–269`

- **D148 · Medium** — Load summaries include failed HTTP 200 streams in successful latency distributions. — `gateway_load.py:109–121`

- **D149 · Medium** — The standalone long-output breakpoint probe defaults to 16 output tokens while requiring at least 64 to pass. — `gateway_breakpoint_probe.py:65–66,85`

Test reference `tests/test_aiops.py`

- **D481 · Medium** — The streaming quality probe accepts any nonempty response within five seconds, including incorrect answers and truncated completions. [Canary L26–27](../../../scripts/synthetic-canary#L26), [L53–69](../../../scripts/synthetic-canary#L53)

- **D482 · Medium** — The tool-selection probe accepts a completion terminated by the token limit when its partial response contains a matching function call. [Canary L30–35](../../../scripts/synthetic-canary#L30)

## B22

Observability. Render current inventory, replay outage and idle fixtures, verify alert identity and query fallback. Distinguish absent evidence from healthy zero traffic.

Test reference `tests/test_worker_watchdog.py`

- **D064 · High** — The controller watchdog monitors two retired worker IDs. Neither matches an active T5820 production worker. — `roles/reconcile_controller/defaults/main.yml:51–53`, `inventory/production/host_vars/ai-5820-01.yml:185–186,629,725`

- **D065 · High** — Missing stall telemetry causes a draining worker to be readmitted even when readiness is false. — `scripts/worker_watchdog.py:119–137`, `orchestrator_runtime/watchdog.py:128–131`

- **D066 · High** — Exhausting the restart allowance marks a worker abandoned and emits an alert without draining it. The gateway can continue routing requests to the stalled worker. — `orchestrator_runtime/watchdog.py:121–127`, `scripts/worker_watchdog.py:150–167`

- **D067 · High** — Production validation requires the retired vLLM service to be active while inventory explicitly declares it stopped. — `inventory/production/host_vars/ai-5820-01.yml:44–46,108–109,126`, `roles/validation/files/aggregate_validation.py:444–451`

- **D068 · Medium** — Inference validation requires completions from the retired vLLM worker and omits the active MiniCPM5 worker, producing misleading coverage and `NOT_TESTED` results. — `inventory/production/host_vars/ai-5820-01.yml:54,603–604,725`, `roles/validation/files/aggregate_validation.py:384–388`

- **D069 · Medium** — Repeated undated alerts crossing the correlation window create duplicate incidents. A subsequent resolution leaves the older incident active indefinitely. — `orchestrator_runtime/aiops.py:74–90,101–106`

- **D070 · High** — Future-dated inference evidence satisfies the recent-completion validation gate. A 2030 completion passed a December 2026 validation. — `roles/validation/files/aggregate_validation.py:370–388`

- **D071 · Medium** — A timezone-naive evidence timestamp raises an unhandled `TypeError`, interrupting validation aggregation. — `roles/validation/files/aggregate_validation.py:378–382,458–459`

Test reference `tests/test_validation_aggregation.py`

- **D072 · High** — Evidence synchronization passes literal Jinja placeholders to `rsync` because Ansible copies the script without rendering it. The feature is disabled by default. — `roles/monitoring/tasks/evidence_sync.yml:5–12`, `roles/monitoring/files/sync-evidence.sh:7–18`

- **D073 · High** — Losing all GPU temperature sensors clears an existing critical condition and emits a false recovery notification. Reproduced locally. — `roles/monitoring/files/write-textfile-metrics.sh:42–43,333–362`

- **D074 · High** — Failed gateway metrics scrapes retain the previous successful metrics file, allowing stale readings to appear current. — `roles/monitoring/files/write-textfile-metrics.sh:424–434`

- **D075 · Medium** — The GPU temperature alert enablement setting is validated but never consumed by the monitoring script. Disabling it has no effect. — `roles/monitoring/tasks/main.yml:8`, `roles/monitoring/templates/monitoring.env.j2:1–11`

- **D076 · Medium** — The Ubuntu GPU acceptance check evaluates version numbers without checking distribution identity. A Fedora 42 fixture passed as Ubuntu. — `roles/validation/files/aggregate_validation.py:397–425`

Test reference `tests/test_client_telemetry_api.py`

- **D452 · High** — Telemetry reported two healthy, available workers while strict health checks reported zero because both observations were stale. — [telemetry.py:700–703](../../../orchestrator_runtime/telemetry.py#L700-L703), [health.py:281–293](../../../orchestrator_runtime/health.py#L281-L293)

- **D453 · High** — Drained workers remain marked available in worker telemetry despite being excluded from admission. — [telemetry.py:608–609](../../../orchestrator_runtime/telemetry.py#L608-L609), [runtime.py:685–692](../../../orchestrator_runtime/runtime.py#L685-L692)

- **D454 · Medium** — Appliance telemetry reported zero queued requests while its own per-pool breakdown showed one waiting request. — [telemetry.py:696–707](../../../orchestrator_runtime/telemetry.py#L696-L707)

- **D455 · Medium** — Engine statistics expire after 15 seconds in health reporting but remain classified as fresh for 30 seconds in telemetry. — [health.py:26](../../../orchestrator_runtime/health.py#L26), [telemetry.py:664–667](../../../orchestrator_runtime/telemetry.py#L664-L667)

- **D456 · Medium** — The Grafana **Workers healthy** panel lacks the required zero fallback, producing no data when worker series disappear. — [aihost-inference.json:94](../../../observability/grafana/dashboards/aihost-inference.json#L94), [template:95](../../../roles/observability/templates/aihost-inference.json.j2#L95)

- **D457 · High** — GPU temperature headroom calculation fails when hosts share GPU, PCI and sensor identifiers. The dependent critical alert loses coverage. — [Rules L88](../../../observability/prometheus/rules/aihost.rules.yml#L88), [VMAlert L87](../../../roles/observability/templates/vmalert-recording-rules.yml.j2#L87)

- **D458 · High** — Engine statistics from one gateway suppress missing-statistics alerts for another gateway reporting the same worker ID. — [Rules L154](../../../observability/prometheus/rules/aihost.rules.yml#L154), [VMAlert L250](../../../roles/observability/templates/vmalert-recording-rules.yml.j2#L250)

- **D459 · High** — The stale telemetry alert disappears when its timestamp series disappears, even while node_exporter remains reachable. — [Rules L141](../../../observability/prometheus/rules/aihost.rules.yml#L141), [VMAlert L232](../../../roles/observability/templates/vmalert-recording-rules.yml.j2#L232)

- **D460 · Medium** — The supplied Prometheus scrape configuration assigns different instance labels to gateway and host metrics, preventing the joules-per-token calculation from producing results. — [Rules L82–85](../../../observability/prometheus/rules/aihost.rules.yml#L82), [Scrape configuration L15–24](../../../observability/prometheus/prometheus.example.yml#L15)

Test reference `tests/test_aiops.py`

- **D461 · High** — The worker-down alert monitors two retired llama services and misses the current GPU 0 and Strata services. — [VMAlert L189](../../../roles/observability/templates/vmalert-recording-rules.yml.j2#L189), [Inventory L186](../../../inventory/production/host_vars/ai-5820-01.yml#L186), [L291–300](../../../inventory/production/host_vars/ai-5820-01.yml#L291)

- **D462 · High** — Gateway-down notifications depend on the failed gateway itself. The configured receiver becomes unavailable during the outage. — [Notifier L14](../../../roles/observability/templates/aihost-observability-vmalert.service.j2#L14), [Inventory L109](../../../inventory/production/host_vars/grafana.yml#L109)

- **D463 · High** — Incident rotation deletes unresolved incidents after 100 newer incidents, even when all newer incidents have resolved. Locally reproduced. — [aiops.py L95–103](../../../orchestrator_runtime/aiops.py#L95)

- **D464 · Medium** — Concurrent gateway-down and host-memory alerts collapse into one incident classified as `other`. The incident API omits the constituent events, losing both alert identities. Locally reproduced. — [aiops.py L40–44](../../../orchestrator_runtime/aiops.py#L40), [L83–91](../../../orchestrator_runtime/aiops.py#L83), [asgi.py L225](../../../orchestrator_gateway/asgi.py#L225)

- **D465 · High** — RCA generation collects service states and failure counts from the selected gateway even when the incident belongs to another host. Reproduced with an MS-S1 incident returning T5820 evidence. [Source L54–70](../../../scripts/aiops-rca#L54)

- **D466 · High** — Failure traces disappear from incident history if correlation first runs more than 60 seconds after the failure. Reproduced at 61 seconds. [Source L63–71](../../../orchestrator_runtime/aiops.py#L63)

- **D467 · Medium** — The RCA field `last_hour_http_errors` silently counts only the latest 50 retained traces. Reproduced with 51 failures, losing the sole timeout. [Retention L42–44](../../../orchestrator_runtime/failures.py#L42), [Aggregation L26–37](../../../scripts/aiops-rca#L26)

- **D468 · Medium** — Failed provider attempts are recorded before automatic retry succeeds, so RCA error counts can include requests that ultimately succeeded. [Runtime L1630–1647](../../../orchestrator_runtime/runtime.py#L1630)

Test reference `tests/test_gateway_ops.py`

- **D469 · High** — A draining gateway returning HTTP 503 can appear as `2/2 healthy now` in the digest. The report omits its draining state. [Digest L58–61](../../../scripts/aihost-status#L58), [Gateway L238–240](../../../orchestrator_gateway/asgi.py#L238)

- **D470 · Medium** — Five newer resolved incidents can hide an older active incident from the digest. [Digest L62–65](../../../scripts/aihost-status#L62)

- **D471 · Medium** — A failed metrics request makes the digest report the entire gateway as unavailable despite successful health and model responses. [Fetch L117–119](../../../scripts/aihost-status#L117)

- **D472 · Medium** — The digest exits successfully when its historical query returns no telemetry whatsoever. [Digest L69–92](../../../scripts/aihost-status#L69)

## B23

Watchdog and incidents. Replay lost telemetry, exhausted budgets, failed remediation and out-of-order alerts. Bound retries and preserve actionable notifications.

Test reference `tests/test_worker_watchdog.py`

- **D007 · High** — Exhausting the watchdog restart budget leaves a stalled worker in rotation despite the documented requirement to keep it drained. — `orchestrator_runtime/watchdog.py:121-126`, `scripts/worker_watchdog.py:150-167`

- **D008 · High** — Missing stall telemetry is interpreted as recovery during draining, allowing premature readmission. — `scripts/worker_watchdog.py:123-133`, `orchestrator_runtime/watchdog.py:128-130`

- **D010 · Medium** — A failed drain operation triggers six immediate drain attempts in one watchdog pass. — `scripts/worker_watchdog.py:124-167`

- **D011 · Medium** — Watchdog `--once` returns success even when execution raises an exception, producing false-positive automation results. — `scripts/worker_watchdog.py:221-228`

Test reference `tests/test_aiops.py`

- **D220 · High** — A delayed firing alert reopens an already resolved incident with the same event identity. [aiops.py:74–94](../../../orchestrator_runtime/aiops.py#L74-L94)

- **D221 · High** — Completed incident markers suppress subsequent escalation. A latency incident followed by a GPU driver fault produced no additional notification or remediation attempt. [aiops-loop:66–73](../../../scripts/aiops-loop#L66-L73)

- **D222 · High** — Deferred remediation reuses an earlier RCA approval after the incident’s root cause changes. The controller requested remediation for the new cause without regenerating the RCA. [aiops-loop:79–93](../../../scripts/aiops-loop#L79-L93)

Test reference `tests/test_aiops.py`

- **D223 · High** — Complete worker outages prevent automatic remediation. The gateway returns HTTP 503, and the controller discards the worker failure evidence before evaluating recovery. [health.py:333–338](../../../orchestrator_runtime/health.py#L333-L338), [aiops-rca:47–49](../../../scripts/aiops-rca#L47-L49)

- **D224 · High** — A truncated audit record prevents subsequent remediation attempts, even after all cooldown and rate-limit periods expire. [remediation.py:59–68](../../../orchestrator_runtime/remediation.py#L59-L68)

- **D225 · High** — An unconfirmed worker failure permanently suppresses automatic retries for that incident, even if subsequent health checks would confirm the failure. [aiops-remediate:66–69](../../../scripts/aiops-remediate#L66-L69), [aiops-loop:90–97](../../../scripts/aiops-loop#L90-L97)

- **D226 · Medium** — Controller contention consumes remediation budget and triggers cooldown despite zero service operations being dispatched. [remediation.py:73–78](../../../orchestrator_runtime/remediation.py#L73-L78), [aiops-remediate:17–22](../../../scripts/aiops-remediate#L17-L22)

Test reference `tests/test_aiops.py`

- **D473 · High** — The automation exits successfully after remediation reports `failed`, `unhealthy`, `health_unavailable` or `unconfirmed`. [Loop L50–58](../../../scripts/aiops-loop#L50)

- **D474 · High** — Those unsuccessful outcomes create permanent `.done` markers, excluding still-active incidents from subsequent processing. [Loop L89–97](../../../scripts/aiops-loop#L89), [L126–128](../../../scripts/aiops-loop#L126)

- **D475 · High** — An existing RCA approval remains effective after the incident’s root cause changes. Reproduced with a worker failure subsequently classified as a GPU driver fault. [Loop L79–91](../../../scripts/aiops-loop#L79)

- **D476 · Medium** — RCA generation failure aborts triage before any operator notification is attempted. [Loop L55–57](../../../scripts/aiops-loop#L55), [L79–97](../../../scripts/aiops-loop#L79)

Test reference `tests/test_aiops.py`

- **D480 · High** — A failed alert delivery followed by successful recovery permanently loses the incident. Only the resolution reaches the receiver, which discards it because no firing event exists. [Canary L94–102](../../../scripts/synthetic-canary#L94), [Correlator L80–82](../../../orchestrator_runtime/aiops.py#L80)
