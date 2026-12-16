# B11 managed services

D001 requires both ordinary and console_cleanup runs to leave user binaries and source trees untouched while the console is disabled. Enabled cleanup must act only on configured paths, preserve unrelated files and retain the checkout under its superseded name. Repeat each local scenario twice to check convergence.

XERJ prefix elevenconsole82147 located the role task passage at main.yml:30. Direct inspection confirmed missing conditions at roles/vllm_top_console/tasks/main.yml:75–87. Both disabled runs deleted the temporary binary and the move split a checkout path containing spaces before the change. Conditions at :81 and :93 now protect cleanup and the move uses argv at :86. All 13 tests in tests/test_gateway_release_identity.py passed, including six local Ansible runs against temporary paths. Enabled coverage was restricted to the cleanup tag.

D012 requires publisher installation to create the controller's user systemd directory before copying the unit. A second run must leave files unchanged. Existing directory permissions and unrelated units must survive. Exercise the local installation tasks with fixture artifacts and a temporary HOME, stopping before service activation.

XERJ prefix elevend012pub7914 located the publisher directory task at playbooks/vllm-top-fleet.yml:13. The new regression failed at the unit copy on an empty home. Lines 31–40 now create the directory only when missing. Both isolated installations passed, with zero changes on the second run. All 24 tests in tests/test_worker_watchdog.py passed.

D030 requires a changed pip installation to restart Loom at the existing handler flush after artifact validation and before readiness checks. Simultaneous dependency and unit changes must reload systemd before a single restart. Unchanged, disabled and check-mode runs must not trigger a restart.

XERJ prefix loomfixd03082147 located the installation passage at main.yml:53. The dependency-only fixture initially produced no restart. roles/hrx_loom/tasks/main.yml:192 and :258 now notify the shared handler at roles/hrx_loom/handlers/main.yml:6 before the flush at tasks/main.yml:262. Six local Ansible scenarios exercised real change detection and handler ordering with simulated pip output, unit changes and service actions. All nine tests in tests/test_response_cache.py passed.

D037–039 require credential-only changes to restart only affected services, with failed credential reads blocking deployment. Worker readiness requires an exact model ID in the OpenAI data array, using model_id or the configured --served-model-name. Preserve explicit wait opt-outs. Before unit removal, skip only absent inactive units and propagate inspection and stop failures.

XERJ prefix d037workers20165 located the environment loop at main.yml:43 before edits. Six cases failed initially. roles/inference_service/tasks/main.yml:36 and :58 protect credential reads and record environment changes for the restart set at :118. Inspection and retirement at :75 and :84 precede removal. The probe at :148 checks exact IDs and uses stdin for authorization headers. All 29 tests in tests/test_single_host_qualification.py passed with temporary credential files, simulated curl responses and rendered retirement conditions. A local role syntax check passed. No managed services were contacted.

D160–162 require dispatch to match active instance selection in filter_plugins/worker_limits.py:15–21. Preview all three installed artifacts before the drain and leave them untouched on drain failure. Keep readiness bounded to eight attempts spanning the configured startup window in inventory/production/host_vars/ai-5820-01.yml:297 before readmission.

XERJ prefix stratab11d16084512 returned the transition logic in instance.yml. roles/strata_worker/tasks/main.yml:18–20 filters inactive entries. roles/strata_worker/tasks/instance.yml:67–95 previews the same module arguments used after the fence at :117 in installs at :126–136. The delay at :178 spans 903 seconds across seven retries for a 900-second setting, excluding request duration. Three regression tests failed before implementation and all four tests in tests/test_strata_worker_contract.py passed afterward. Local contract checks only.

D163–164 require a configured gateway drain on restart or stop even if the credential read fails. Preserve explicit force and opt-out controls. Only readmit a worker when this run created its drain and the current drain still has the same timestamp. Use orchestrator_runtime/runtime.py:751–752,766–776 for the gateway contract.

XERJ prefix llmadrain163522 located the gateway conditions at start_worker.yml:34 before edits. roles/llama_cpp_container/tasks/start_worker.yml:24–28 and :73 share the mutation guard so failed reads cannot skip the assertion. Readmission at :218–227 checks creation and timestamp against the latest view. Both new regressions failed initially. All four tests in tests/test_worker_drain_contract.py passed after the changes. These local expression checks do not exercise concurrent replacement between the view and the undrain POST.

D165–167 require credential changes to enter the same per-worker drain and restart path as unit changes. Candidate retirement must propagate inspection and stop failures before deletion and production startup, skipping only absent inactive units as in roles/inference_service/tasks/main.yml:75–91. Workers lending their GPU must be stopped and disabled until reactivated.

XERJ prefix b11llamak165904 returned main.yml for the credential register at roles/llama_cpp_container/tasks/main.yml:161. The restart decision at roles/llama_cpp_container/tasks/start_worker.yml:7–10 combines both result lists by worker key. The stop at :119–124 disables boot activation. Inspection and retirement at roles/llama_cpp_container/tasks/main.yml:210–229 precede removal and the single reload at :239. Three new cases failed before implementation. All seven tests in tests/test_worker_drain_contract.py passed locally with rendered conditions and task ordering checks. No live system manager was exercised.

D168–169 and D172 require valid JSON health, the configured model ID and a nonempty completion before readiness passes. HTTP probes cannot attest GPU activity or the running commit. Keep physical and dual-GPU claims false and distinguish requested provenance. Create the executable directory before copying and resolve null model paths consistently in the unit and probe.

XERJ prefix sycl16893317 located validate_llama.py:16. roles/llama_cpp_sycl/files/validate_llama.py:58–80 verifies health, model discovery and completion independently. The executable directory at roles/llama_cpp_sycl/tasks/main.yml:189 precedes installation. The probe at :276 uses the model basename alias rendered in roles/llama_cpp_sycl/templates/llama-server.service.j2:18. Six cases failed before implementation and all 15 tests in tests/test_llama_contract.py passed afterward using local HTTP response doubles and template checks. Physical acceptance remains uncertified.

D170–171 require the installed executable digest, pinned commit, plain commit file and ordered CMake arguments to agree before skipping a build. Invalidate completion evidence before compilation, reset cached options, and publish provenance only after installation and service activation. Retrying an interrupted activation must restart even if the binary copy is unchanged. Validation follows activation.

XERJ prefix sycl170834917 located the checkout-only configuration guard. roles/llama_cpp_sycl/tasks/main.yml:154 checks installed evidence, returning 3 for a rebuild and failing on unexpected execution errors. Invalidation at :201 and the handler flush at :287 precede commit and stamp publication at :316 and :329. Both new tests failed before implementation. All 17 tests in tests/test_llama_contract.py passed with a temporary installation and task ordering checks. Role syntax and YAML lint passed. No compiler or systemd operation ran.

D416–420 require the credential and ownership guards from D163–164, an idle and continuously drained worker before mutation, and a successful post-restart state read before restoration or readmission. Slot restoration requires an explicit saved result for this worker. Failed and unavailable saves must yield non-success HTTP responses.

XERJ prefix drain417926481 located orchestrator_gateway/asgi.py:726. The response mapping at :736–737 distinguishes saved, unavailable and failed outcomes from orchestrator_runtime/runtime.py:823–831. roles/llama_cpp_container/tasks/start_worker.yml:87 and :177 require a successful view of the same idle drain. Lines 212–213 verify the save outcome and worker. D416 and D420 reuse the credential and ownership checks at :74 and :234–243. Three additional regressions failed before implementation. All ten tests in tests/test_worker_drain_contract.py passed, including an in-process ASGI fixture. Both inventory release paths match the recomputed local gateway artifact digest. No deployment was performed.

### D030 failed validation

A dependency change must not schedule a restart before the model artifact assertion succeeds, even with Ansible forced handlers. Exercise the real assertion with a missing artifact and require a failed play with no restart.

The forced-handler fixture reproduced a restart on missing model.json. The notification previously attached to pip now follows the unit task in roles/hrx_loom/tasks/main.yml:260–270. The shared handler in roles/hrx_loom/handlers/main.yml:6 still runs once when both inputs change. All 21 tests passed with `.venv/bin/pytest tests/test_response_cache.py -q --tb=short`, including seven local Ansible scenarios using simulated pip and systemd actions.

### D164 concurrent replacement

Carry the original drain timestamp in X-AIHost-Drain-Since on worker readmission. Both listeners must check it under the runtime state lock before publishing a change. A replaced or missing drain yields HTTP 409 and leaves state untouched. Unconditional operator calls remain supported.

The stale request returned 200 before the fix. roles/llama_cpp_container/tasks/start_worker.yml:227 now supplies the receipt timestamp. orchestrator_gateway/asgi.py:703–705 and orchestrator_gateway/server.py:426–428 forward it to orchestrator_runtime/runtime.py:828–836 for comparison under the same lock as publication. All 11 tests passed with `.venv/bin/pytest tests/test_worker_drain_contract.py -q --tb=short` using in-process ASGI and a local synchronous listener. Deploy the updated gateway before relying on the header. Older listeners ignore it.

### D165 and D417–418 edge cases

A credential file containing only whitespace needs a generated replacement. Drain observations must use numeric timestamps and integer request counts. JSON booleans cannot establish ownership or prove zero active requests.

Tests reproduced an empty generated value for whitespace-only input and false being accepted as zero. roles/llama_cpp_container/tasks/main.yml:141 checks decoded and trimmed content. start_worker.yml:90–94,183–187 now validates count and timestamp types on both sides of the restart. All 12 worker drain tests passed.

D001 enabled cleanup may unlink stale binary files and symlinks. It must
preserve a directory and its contents at a configured binary path, and
must never follow a binary symlink to remove its target. Repeat cleanup
without further changes.

XERJ elevenconsole82147 returned main.yml:29. The prior removal task
deleted the fixture directory recursively. Inspection and unlink at
roles/vllm_top_console/tasks/main.yml:75–99 preserve the marker and link
target in tests/test_gateway_release_identity.py:185–231. All three local
cleanup cases passed across six runs. No managed host was contacted.

D038 readiness requires HTTP 200 from the selected worker itself and an
exact model ID. A redirect with matching JSON cannot prove readiness.
Recognize both split and joined --served-model-name arguments, preserving
the explicit model_id override and wait opt-out.

XERJ d037workers20165 returned main.yml without a line number. Direct
inspection at roles/inference_service/tasks/main.yml:148–180 confirmed
the split-only argument lookup and missing status check. Both regressions
failed before correction at tests/test_single_host_qualification.py:308–339.
All 54 tests passed with real curl against a temporary loopback server
and simulated authenticated probes. No production service was probed.

D162 requires a successful readiness attempt to return HTTP 200 and a
data array containing the installed Strata profile's exact model_name.
Reject redirects, malformed responses and a stale model before readmission.
The GPU 1 gateway route must agree with the profile before the drain.
Keep the existing eight-attempt startup window.

XERJ stratab11d16084512 returned instance.yml:21 in the reference. The
current role compares the GPU 1 route at roles/strata_worker/tasks/instance.yml:23
and checks the installed profile at lines 168–193. The old probe accepted HTTP
302. Five loopback responses and the inventory comparison at
tests/test_strata_worker_contract.py:157–211 passed after the change.
All seven tests passed without accessing a live worker.

D164/D420 apply across gateway generations sharing a state file. While
holding the file lock, reject a conditional readmission if the persisted
drain disappeared or changed ownership. A stale drain request must not
replace another gateway's existing ownership stamp. Return 409 without
changing the shared file. A current owner can still readmit its worker.

XERJ ahb07drain82173 located undrain at runtime.py:694. The shared file
checks at orchestrator_runtime/runtime.py:666–679 now reject stale ownership
before writing. Both cases in tests/test_worker_drain_contract.py:255–284
failed before the fix. All 14 tests passed with local gateway instances.
A rejected gateway retains its local drain until refreshed.

### D001 disabled source relocation

Use a simple checkout name for the ordinary disabled run so the original move command can succeed. Check binary, checkout and archive existence together before reading the directory marker. Keep the spaced checkout for tagged cleanup.

Copied the updated test file into a temporary archive of roles/vllm_top_console at 6133646. All three cases failed. Ordinary disabled cleanup exited successfully but removed the binary and archived the checkout. Both tagged runs exited 2. Locally `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short -k console_cleanup_respects_enablement` passed three cases with two local Ansible executions each.

### Fleet publisher and watchdog replay

Copied the working test file into an isolated 6133646 archive and ran `python -m pytest tests/test_worker_watchdog.py -q --tb=short -k 'fleet_publisher or once_exit or continuous_watchdog or watchdog_units or draining_requires or restart_limit_retries or partial_engine or once_fails or failed_drain_waits or invalid_stall_sample'`. Twenty-three cases failed and two passed. D012 failed at unit copy after binary and CA installation. D010 made twelve drain attempts across two workers in a single pass. Locally `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_worker_watchdog.py -q --tb=short` passed 51 tests. The two publisher runs used temporary files and stopped before service activation. Watchdog actions used simulated workers. See the acceptance ledger for D007–008, D010–012 and D063–066.

### D030 recovery after an interrupted upgrade

After pip changes dependencies, retain a restart request across failed artifact verification. With an unchanged unit and satisfied packages the next verified run must restart once. Subsequent runs must converge. Failed pip commands must not schedule restarts. Clear pending work only after successful handler execution.

The fixture at tests/test_response_cache.py:152 reproduced no restart for a dependency-only change against 6133646. Before the marker fix, a second local run with valid artifacts and already satisfied dependencies also produced no restart. The role now writes /var/lib/aihost-hrx-loom-restart.pending after pip changes dependencies and removes it after the handler flush. The local test observed retention through failed validation and simulated restart failure, one successful retry, then no further restart. Failed pip left no marker. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_response_cache.py -q --tb=short` passed all 28 tests. Ansible ran locally with simulated pip, unit and systemd actions.

### D037–039 interrupted rotation and readiness inputs

If deployment stops after rotating an environment file but before starting workers, the next run must restart only workers with outstanding changes. Successful starts must clear those requests. Input validation must accept the same joined and separate served-model-name arguments as the readiness probe, reject empty names and respect wait opt-outs.

Simulated inspection and stop errors must halt retirement before unit deletion. Exercise the successful path on the same temporary fixture to demonstrate that the removal task is reachable.

Against 6133646, `python -m pytest tests/test_single_host_qualification.py -q --tb=short -k 'rotation_restart_set or retirement_propagates or (probe_requires_exact_id and False)'` produced six failures and five passes. Before this change the local retry lost the rotation and validation rejected the joined argument. Afterward the file passed 55 cases. Three additional retirement tests passed with `-k retirement_failure_keeps`. These use local Ansible with temporary files and simulated service actions. No live workers were contacted.

D165 requires a regenerated key to trigger a drained restart even after interruption between credential installation and service mutation. Clear pending state only after health succeeds or the worker is stopped.

D163–167 and D416–420 regression evidence in tests/test_worker_drain_contract.py against 6133646 included skipped mandatory drains, stale readmission, missed key changes, suppressed stop errors, missing disablement, invalid drain checks and failed saves treated as successes. The local Ansible retry fixture at line 288 also failed on pass two before the pending marker change. All 16 tests passed after remediation. The fixture simulates interruption by skipping service mutation and runs no systemd commands.

D161 also covers interruption after installation. An interrupted transition must still require a drain and restart when every file preview matches. Successful readiness clears the pending state.

Against 6133646 the dispatch condition accepted a disabled instance, the failed drain changed installed files, and the readiness delays totaled 70 seconds for a 900-second allowance. Before the interruption fix, test_strata_transition_recovery also observed fixture_fenced=false on retry. All eight tests in tests/test_strata_worker_contract.py passed locally after remediation. The fixture uses local file tasks and simulates the fence and service transition. No live readiness timing was measured.

### D030 unit-only restart retry

XERJ loomfixd03082147 found handlers.yml:6. At 54f7de17
roles/hrx_loom/tasks/main.yml:259–299 only pip changes leave a durable
request. If the unit alone changes and reload or restart fails, the next
verified run must reload and restart once even with an unchanged template.
Keep that request through failed artifact validation. After success the
following run should do neither. Preserve dependency-only behavior.

At 54f7de17 the simulated restart failed and the unchanged retry ran
neither handler at tests/test_response_cache.py:259. After adding the
unit preview and durable marker, both reload and restart failures recovered
on retry and converged. Local Ansible simulated service actions.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_response_cache.py -q --tb=short`
passed 32 tests. yamllint and ansible-lint passed for the role task file.

### Staged limits preflight

At `7cd9c30f`, XERJ prefix `ahstaged7cd9c30f` query `health` located
`playbooks/activate_staged_limits.yml:36–57`. Require one strict request
with a ten-second timeout and no retries before the idle check. A failed
request must stop activation immediately. Only the post-activation check
at lines 81–90 waits for readiness. The initial run of
`.venv/bin/pytest tests/test_reliability_workers.py -q --tb=short -k bounded_operations`
failed at `tests/test_reliability_workers.py:117` on the missing explicit retry policy.

### B11 follow-up to D165, interrupted worker unit installation

At ffb81436, XERJ search for llama_cpp_container_units in workerunit48179
located main.yml. The index command reached catalog finalization before
the 20 second observation limit. On disk, roles/llama_cpp_container/tasks/main.yml:149–175
persists a credential restart but installs units without equivalent intent.
start_worker.yml:11–17 determines whether to drain and restart.

Given an unchanged credential and a changed worker unit, interruption
after installation must leave a restart pending for that worker alone.
An unchanged retry must require drain, daemon reload and restart. Clear
the marker after health or confirmed stop. A third run must converge.

At ffb81436, `test_unit_restart_survives_interrupted_install` failed on
the unchanged retry because llama_cpp_container_unit_changed was false.
Previewing the template before installation and using the pending marker
to request daemon reload on start passed that test. The second worker
remained unchanged. Local Ansible ran file operations in a temporary
directory and evaluated the service arguments without restarting workers.
`.venv/bin/pytest tests/test_worker_drain_contract.py -q --tb=short`
passed all 17 tests. Both role task files passed yamllint and ansible-lint.

### D165 installed controller credential recovery

Controller release 1b49e6ca was installed with 19 successful tasks and
zero failures. Both reconciliation units and the watchdog referenced that
release and their timers were active. Both role task files matched Git.

The local replay script `bash /tmp/b11proof.2bxN60Lk/replay.sh` uses the
installed Ansible executable with `-i localhost, -c local play.yml`.
It extracts roles/llama_cpp_container/tasks/main.yml:123–174 and
start_worker.yml:5–22,145–152,179–183 from the pinned controller.
A disposable Type=notify process reads a synthetic key only on startup.
The test removes its input file and ends the first play immediately after
credential installation. The service invocation stayed unchanged and the
loaded digest differed from the replacement. One restart marker remained.

| Play | OK | Changed | Failed | Observation |
|---|---:|---:|---:|---|
| Interrupted install | 4 | 2 | 0 | Replacement written, old key still loaded |
| Recovery | 8 | 2 | 0 | New invocation loaded the replacement before marker removal |
| Convergence | 7 | 0 | 0 | Same invocation and matching digest, no marker |

The service status was active and the last 50 journal entries showed two
starts including initial startup. Cleanup stopped the temporary unit.
The replay selected user scope, omitted enablement for the transient
unit and substituted loaded-key equality for the HTTP health probe.
It did not exercise gateway drain, production worker credentials or GPU
placement. The script is temporary local evidence.

### D163, D164 and D417–420 drain receipt identity

At a3572758, XERJ search for llama_cpp_container_drained in workerunit48179
located start_worker.yml:32. The current role at
roles/llama_cpp_container/tasks/start_worker.yml:63–81 treats any 200 as
drained and any not_found 404 as exempt. The gateway at
orchestrator_runtime/runtime.py:819–836 supplies the worker ID on both.
Require the requested worker on both paths and an explicit drained result
with boolean creation status on success. A retry after a failed restart
must preserve an existing drain. Its new run does not own readmission.

At a3572758, `-k drain_receipt_identity` accepted two unrelated or
unidentified 404s and three invalid 200s. The other three controls
passed. With identity, state and boolean checks all eight passed.
`.venv/bin/pytest tests/test_worker_drain_contract.py -q --tb=short`
passed 25 tests. The receipt cases evaluate role expressions with synthetic
replies. They include the created=false retry and current-run ownership.
Both yamllint and ansible-lint passed for start_worker.yml.

Controller 320d3b65 deployed with 19 successful tasks and zero failures.
Both reconciliation services and the watchdog referenced the pinned
revision with identical start_worker.yml files and active timers.
The temporary /tmp/b11identity.28bA9Iue/check.py replay ran installed
Ansible with `-i localhost, -c local check.yml`. It used the installed
receipt facts, drain assertion and readmission conditions with synthetic
responses and simulated service actions. Both wrong-worker replies blocked
mutation, matching not_found permitted it, restart failure prevented
readmission, the retry preserved the existing drain and a newly owned
drain permitted return. All six assertions passed with 30 successful tasks,
zero changes and three expected rescued failures. No live worker was drained.

### D166–167 installed retirement and GPU placement

At 1ed6476f, XERJ search for llama_cpp_container_stale_candidate_units
in workerunit48179 located main.yml. The installed controller at 320d3b65
executes roles/llama_cpp_container/tasks/main.yml:242–288 before worker
startup and start_worker.yml:143–148 disables a stopped GPU lender.

The temporary replay in /tmp/b11place.YmKGwbfq used the installed Python
and `retire.py "$dir"` with dir set to the controller working directory.
Installed Ansible ran the retirement tasks against a unique user unit
running sleep. The fixture selected user scope and redirected unit removal
to the temporary runtime unit. With RefuseManualStop=yes systemd refused
the stop. Ansible failed at that task, never ran removal and left the
service active with its file intact. After lifting the refusal, the lender
task stopped and disabled the unit. Re-enabling and starting it for the
retirement control yielded five successful tasks, two changes, an inactive
service and no unit file. After daemon reload the repeat changed nothing.
The journal recorded two starts. The fixture cleaned up the unit.

`.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/b11place.YmKGwbfq/verify.yml --limit ai-5820-01`
completed two tasks without changes. At observation time the services
declared in inventory/production/host_vars/ai-5820-01.yml:186,291 were
active and enabled. GPU0 service PID 716962 had llama-server PID 716986
listening on loopback 8002 with renderD128. Strata service PID 716954
listened on loopback 8001 with Strata PID 717199 using renderD129.
The GPU1 llama unit was inactive with no main PID. Candidate unit and
unit-file counts were both zero. This verifies current placement only.
No production candidate swap or reboot was performed.

### Shared reload recovery after interrupted worker installation

Hosted quality run 49633074202 identified a regression in 1b49e6ca.
At 8ff488a5 tests/test_reconcile_reload_gates.py:65–75 still requires
one shared reload before the worker sequence. XERJ workerunit48179 query
llama_cpp_container_removed_candidates located main.yml. On disk the
shared reload at roles/llama_cpp_container/tasks/main.yml:294–304 misses
outstanding restart markers. On an unchanged retry, inspect the configured
workers' pending markers before that reload. Restart only the changed
worker after drain. An unchanged third pass must skip reload and restart.

The revised test_unit_restart_survives_interrupted_install failed at the
first retry with zero shared reloads on 8ff488a5. After moving the marker
check before the shared reload, the fixture recorded one reload across
the two retry passes and no per-worker daemon reload argument.
`.venv/bin/pytest tests/test_worker_drain_contract.py -q --tb=short`
passed 25 tests. Both modified role files passed yamllint and ansible-lint.

D001 literal shadow paths. The role indexed under elevenconsole82147
(main.yml:36) predates the inspection and unlink tasks now at
roles/vllm_top_console/tasks/main.yml:75–99. Both operations must use
the same literal filename. A configured binary with a dollar-prefixed
variable name must be removed only when enabled, leaving its expanded
counterpart untouched. Repeated cleanup must converge.

D012 publisher launch paths. XERJ elevend012pub7914 located the unit copy
at vllm-top-fleet.yml:31 in the original play. The current service at
playbooks/vllm-top-fleet.yml:41–58 must preserve the binary and certificate
pattern as separate complete arguments even when HOME contains spaces.
Check the installed unit with systemd-analyze verify where available,
without starting a service. Repeat the existing installation checks.

D030 reload failure ordering. XERJ loomfixd03082147 located the Loom
validation block at main.yml:23 in the reference. The current unit change
notifies both handlers at roles/hrx_loom/tasks/main.yml:293–302.
With forced handlers, a failed reload must prevent restarting against
the previous definition. Retain the pending transition for a verified retry.
Check the exact handler sequence for each failure.

D038 direct worker readiness. XERJ d037workers20165 returned main.yml
without line numbers. Both curl branches at roles/inference_service/tasks/main.yml:219–225
must reach the configured worker directly even with HTTP proxy variables
set. Exercise the rendered probe with and without fixture authentication
under a local proxy setting. Require an origin-form /v1/models request
and reject redirects. Never send real credentials in this test.

D161/D162 direct Strata readiness. XERJ stratab11d16084512 located
instance.yml:29 in the reference. Before the current pending restart
is cleared at roles/strata_worker/tasks/instance.yml:209–213, the probe
at lines 182–207 must confirm the installed model on the worker itself.
A proxy returning the expected ID must not override a stale worker response.
Preserve the bounded retry schedule and existing redirect rejection.

D165/D418 health before clearing restart intent. XERJ workerunit48179
located start_worker.yml:32 in the earlier role. The health task at
roles/llama_cpp_container/tasks/start_worker.yml:157–180 must require
direct HTTP 200 from the local worker before the pending marker is cleared.
Redirects, empty 204 responses, proxy successes and unavailable service
responses must fail. Preserve exit 42 for inactive systemd units.

### D038 loopback fixture lifetime

Fast gate job 153124464178 exceeded the subprocess timeout for HTTP 200
with separate model arguments. Scoped XERJ lookup missed the test. At
tests/test_single_host_qualification.py:375–384 the listener stopped
serving after two seconds even though the client could still be starting.
Keep the fixture serving until the subprocess exits and stop it on failure.
A 2.25 second shell startup delay must still allow exactly one direct
request. Preserve the production curl deadline at roles/inference_service/tasks/main.yml:222–225.

### Container worker health fixture lifetime

At e4fd0ab3 tests/test_worker_drain_contract.py:521–568 accepts requests
for two seconds while the subprocess has six seconds to finish. Require
exactly one direct health request after a 2.25 second startup delay and
zero requests when the service is inactive. Keep the restart marker gate
at roles/llama_cpp_container/tasks/start_worker.yml:157–186 unchanged.
Scoped XERJ lookup missed the test symbol. Verified both paths locally.

With BASH_ENV delaying the active shell by 2.25 seconds, the HTTP 200
node raised TimeoutExpired at e4fd0ab3 and passed in 3.16 seconds with
the listener running until client completion. PYTHONPATH=. PYTHONWARNINGS=error
timeout 150 .venv-gateway-test/bin/python -m pytest tests/test_worker_drain_contract.py -q --tb=short -W error
passed all 32 tests. No production timeout or service behavior changed.

### D162 delayed readiness client

The rendered probe from roles/strata_worker/tasks/instance.yml:182 must
reach /v1/models directly exactly once per case even when Bash starts
2.25 seconds late. Require the expected verdict for all five responses
and stop the fixture on failure. The scoped XERJ definition search missed
the fixture, verified at tests/test_strata_worker_contract.py:179–226
on c057fdf2. Its two-second listener can expire before the client runs.

### D001 and D012 console checks on 16 December 2026

Both scheduled reconciliation units referenced snapshot.release-ntf4b6op
at f8a65a6b. Its console task file matched that commit. Read-only Ansible
checks found both consoles enabled and running on /dev/tty1 with no
pending daemon reload. Each /usr/local/bin/vllm-top was root-owned,
mode 0755 and reported 1.2.4. The controller publisher was enabled and
running. Both installed CA files matched evidence/<host>/gateway-ca.crt.
No terminal sessions were opened and no live cleanup ran.

Archive roles/vllm_top_console from each revision into separate temporary
homes. Copy tests/test_gateway_release_identity.py from a7c95c7e under
tests/ and run
`python -m pytest tests/test_gateway_release_identity.py -q --tb=short -W error -k console_cleanup`.
At f8a65a6b both disabled cases passed but enabled cleanup left the literal
$HOME-shadow file in place (line 244). At a7c95c7e all three cases passed
including repeat convergence. The fix from 252b0c65 at
roles/vllm_top_console/tasks/main.yml:75–100 is absent from the scheduled
snapshot. The production defaults at roles/vllm_top_console/defaults/main.yml:29–34
do not contain the synthetic dollar-prefixed name. No live file loss was
observed. Publisher installation into a fresh home requires separate testing.

### D012 publisher path replay on 16 December 2026

The reconciliation snapshot's playbooks/vllm-top-fleet.yml matched
f8a65a6b. With tests/test_worker_watchdog.py from e0c4e9f0 and each
playbook under its own temporary root, run
`python -m pytest tests/test_worker_watchdog.py -q --tb=short -W error -k fleet_publisher`.
The pinned playbook failed systemd-analyze verification because the path
split at the space in controller home. At e0c4e9f0 both installs passed
inside one test (63 deselected). The second changed zero files, preserved
mode 0750 and left the unrelated unit intact (lines 409–474).

The live publisher unit passed systemd-analyze --user verify. The running
executable matched the installed binary and the argument vector preserved
the CA path. No service activation was needed for this test. Backport
ef5ea3de adds only playbooks/vllm-top-fleet.yml and
roles/vllm_top_console/tasks/main.yml changes to f8a65a6b. Git comparison
confirmed both the entire console role and publisher playbook match the
tested source. Controller publication remains open.

### D001 and D012 controller publication

Both scheduled reconciliation services now load console-ef5ea3de.release-hii_b63f.
Snapshot validation and the readiness receipt matched ef5ea3de and both
inventory CAs. The release binary matched f8a65a6b byte for byte. Each
Ansible template rendered unchanged on its second pass. Only the release
path and revision differed from the installed units. Both passed
`systemd-analyze --user verify` before installation.

Ansible installed both units under the two nonblocking snapshot locks.
After daemon-reload, `systemctl --user show` confirmed both loaded working
directories. Both timers remained enabled and active. All seven backup and
watchdog unit checksums matched. This verifies controller publication.
No reconciliation, console cleanup or publisher restart was forced.

### D037–D039 production applicability at c08d9460

`ansible-inventory --list` resolved inference_service_enabled to false for
both hosts in both the installed ef5ea3de snapshot and the checkout.
See inventory/production/host_vars/ai-5820-01.yml:205 and
inventory/production/host_vars/ai-ms-s1-max-01.yml:86. The include at
roles/inference_worker/tasks/main.yml:18–24 skips this role even with
worker definitions present. No running worker requires rotation or
retirement through this role.

`PATH="$PWD/.venv/bin:$PATH" timeout 150 .venv/bin/python -m pytest tests/test_single_host_qualification.py -q --tb=short -W error -k 'worker or retirement'`
passed 27 cases with 53 deselected. The installed role matches D037 and
D039. Its only difference from the tested role is the missing proxy
bypass in both curl branches at roles/inference_service/tasks/main.yml:219–225.
Include D038 in the next controller promotion before enabling this role.

### Worker controller publication at 1524157d

The two reconciliation services now load workers-1524157d.release-du8vlyyw.
This resolves the D038 publication item above. The five backported roles
match b7dcaba4, including the Loom reload guard, direct inference,
container and Strata probes, and strict SYCL response validation.
The isolated Strata run initially lacked inventory. With the snapshot
inventory and filters linked, all eight tests passed using
`python -m pytest tests/test_strata_worker_contract.py -q --tb=short -W error`.

Snapshot validation and the readiness receipt matched both gateway CAs.
The console binary matched ef5ea3de. Both rendered units passed
`systemd-analyze --user verify` and differed only in revision and path.
Ansible installed them under both snapshot locks. After daemon-reload,
`systemctl --user show` confirmed both working directories and loaded
states. Both timers were enabled and active. All seven backup and watchdog
unit checksums matched. No worker restart or manual reconciliation was
requested. Live worker behavior and independent acceptance remain open.

### T5820 direct readiness from installed 1524157d

The loaded controller working directory supplied the inventory, Ansible
executable and two task bodies. A temporary play ran only the command at
roles/llama_cpp_container/tasks/start_worker.yml:157–173 and shell at
roles/strata_worker/tasks/instance.yml:182–201 once each without retry
or failure overrides. The worker1 health endpoint on 8002 returned 200.
Strata on 8001 returned 200 with the installed profile model ID in data.
Both service MainPIDs and both worker process identities matched their
protected baseline before and after the probes. The play limited to
ai-5820-01 reported four successes, zero changes and zero failures.
This checks readiness only. It does not exercise restart, drain,
generation, or MS-S1 behavior.

### D163–D167 installed controller replay

The first partial archive omitted orchestrator_contract, preventing seven
imports. A complete git archive of the loaded controller revision 1524157d
with only tests/test_worker_drain_contract.py replaced from b9ca4645
passed all 32 cases in 48.04 seconds. The archived llama_cpp_container
role matched the installed directory recursively. With disposable HOME
and PYTHONPATH set to the archive, the installed environment ran
`timeout 120 "$s/.venv/bin/python" -m pytest tests/test_worker_drain_contract.py -q --tb=short -W error`.

Coverage includes interrupted key and unit changes, retirement failure,
GPU lending, drain ownership, stale readmission and lost acknowledgements
(tests/test_worker_drain_contract.py:53–521). The gateway ran in isolation.
No production drain, restart or candidate transition was exercised.

### D030 installed controller replay

The MS-S1 reconciliation unit loaded 1524157d. Its installed hrx_loom
role matched the archive recursively. In that archive with disposable
HOME and tests/test_response_cache.py from f97e1ed0,
`timeout 180 "$s/.venv/bin/python" -m pytest tests/test_response_cache.py::test_loom_dependency_restart_notifications -q --tb=short -W error`
passed in 75.88 seconds. The fixture (lines 152–264) exercised local
Ansible notifications with simulated package and service actions.
A failed reload suppressed restart. Both reload and restart failures
recovered on retry and the subsequent run took no service action.
This verifies roles/hrx_loom/handlers/main.yml:1–13 in isolation.
No MS-S1 process was contacted or rebaselined.

### B11 acceptance cross-check at a22d7163

All 19 register entries map to the following evidence. Independent review
remains open for every entry.

| IDs | Evidence and limits |
| --- | --- |
| D001, D012 | Controller publication and publisher verification above. Cleanup exercised in fixtures only. |
| D030 | Installed role replay above. MS-S1 identity and live readiness remain unresolved. |
| D037–D039 | Both inventories disable generic inference. Isolated tests and worker snapshot publication cover these tasks. |
| D160–D162 | T5820 selected the legacy instance. All three installed artifacts matched. Direct readiness passed. Startup failure and delayed readiness were simulated. |
| D163–D167 | Installed role replay covered drain ownership, interrupted changes, retirement and GPU lending. Live readiness passed without a swap. |
| D416–D420 | The same 32-case replay covered missing credentials, both idle checks, slot failure and existing drains (tests/test_worker_drain_contract.py:53–183,185–287). No production drain was issued. |

For D160–D162, a temporary check-mode play used the loaded snapshot's
roles/strata_worker/tasks/main.yml:22–41 legacy selection and the three
preview tasks in tasks/instance.yml:67–96 with absolute source paths.
`ansible-playbook -i "$s/inventory/production/hosts.yml" "$d/preview.yml" --limit ai-5820-01 --check`
returned six successes, zero changes and zero failures. The run config,
expert profile and systemd unit matched. Protected process checks passed
before and after. This did not measure GPU allocation or restart latency.
