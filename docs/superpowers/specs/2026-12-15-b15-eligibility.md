# B15 gateway eligibility and failover

D013–014 and D233–235 share the admission boundary. Revalidate the granted worker against current eligibility after acquisition. Reject expired or unhealthy workers and re-size changed context limits even on the original worker. Release unused slots without recording a worker failure. Preserve permitted fallback and explicit alias boundaries.

A background replay also needs current eligibility and limits after grant. Discard stale grants without penalizing the worker and continue to serve valid replays.

XERJ ahb07drain82173 located admission.py:155. On disk orchestrator_runtime/admission.py:152 and orchestrator_runtime/runtime.py:1662–1672 cover the candidate callback. The post-grant check at runtime.py:1706–1729 reuses eligibility and compares effective context and limits version with the sized plan at :1117–1141. Three failing adapter-call regressions passed after remediation. tests/test_gateway_fast_admission.py:286 onward also checks smaller usable budgets, authorized failover and slot release. Used the fast admission test reference for the overlapping D013–014 and D233–235 findings because tests/test_gateway_backup.py:1 covers archive integrity.

D026, D031 and D326–329, D332 require open pools to rank behind available pools regardless of cost or load, with eligibility checked again at dispatch. Keep open pools in configured fallback metadata for recovery. Report breaker failover when a fallback serves the request. Reject non-string explicit route IDs. Manual reset must clear a closed breaker's failure history.

D330–331 require worker and pool recovery credit only after response validation and only for calls started during the current recovery interval. A rejected provider response cannot count as a successful probe.

A manual reset starts a new observation interval even when already closed. Neither success nor failure from a request started before reset may alter the new failure sequence.

XERJ ahb07drain82173 located runtime.py:1432 in an earlier snapshot. Current orchestrator_runtime/routing.py:356–358 and :496–515 validate IDs and separate open pools before ranking. orchestrator_runtime/runtime.py:460–463, :1054–1056 and :1751–1752 share breaker state, enforce availability and report failover. circuit_breaker.py:113 and :172–174 isolate late successes and clear failures on reset. runtime.py:2591 credits validated outputs. Nine routing/reset tests and two recovery cases failed before changes. All 40 tests in tests/test_smart_gateway_enterprise.py passed, including valid recovery and explicit unknown load ordering. No deployment.

D227–229 require one bounded completion per eligible route, a matching response model, a single stopped assistant reply of OK and matching served model for peer calls. Refuse renewals with changed remote identity or missing identity fields. Empty route sets must exit unsuccessfully.

An OK reply accompanied by an error, refusal or legacy function call cannot renew qualification. If either peer identity field is supplied, both must be nonblank strings before probing.

D477–479 overlap the same canary contracts. No eligible routes must clear any earlier selection, serialize an empty list and disable scheduling. A manual invocation with no routes must still fail.

XERJ ahb07drain82173 found the runtime reference to effective_expiry. The definition lookup exceeded four seconds. Verified orchestrator_runtime/engines.py:29–46 directly. roles/qualification_canary/files/canary.py:37–53 checks the response and peer header provided by orchestrator_runtime/runtime.py:67–76 and orchestrator_gateway/asgi.py:666. Canary lines 69–70 bind both remote IDs. Records missing those fields revert to inventory expiry. Lines 83–84 reject empty input. roles/qualification_canary/tasks/main.yml:2–13 and :48–53 reset selection and control the timer. Ten HTTP, identity and empty-list cases plus a repeated Ansible selection initially failed. All 18 targeted tests passed offline. No live renewal or scheduling change.

D230–232 and D333–335 require stale observations to block admission, matching registry and monitor state under concurrent updates, and unavailable readiness when no eligible production worker remains. Publish observed capacity and identity mismatches together before writing evidence. Only a recovery action may count as triggered.

A backward wall-clock adjustment cannot extend worker health. Reject future timestamps and expire observations after the monotonic TTL even if wall time appears recent.

XERJ ahb07drain82173 located WorkerRecord.eligible in the runtime reference. Current orchestrator_runtime/runtime.py:148–157, :538–541 and :1052–1057 connect static eligibility and fresh health to readiness. health.py:147–192 serializes observations, registry writes and metrics. Lines 313–338 call admission outside the health lock to avoid reversing acquisition order. capacity.py:107–127 publishes mismatches before evidence writes. runtime.py:529 and health.py:207–222 separate recovery action from evidence. Five failures reproduced. All 21 tests in tests/test_orchestrator_observability.py passed offline, including both observation orders and last-worker drain and return. No live services changed.

### D227–228 incomplete canary identity

XERJ ahb07drain82173 returned runtime.py:36 for effective_expiry. The six required identity fields at orchestrator_runtime/engines.py:36–37 must be nonblank strings before roles/qualification_canary/files/canary.py:67 issues a request. Missing fields must fail that route without aborting later routes or changing existing receipts. A reply with malformed tool_calls cannot qualify. Absent, null and empty arrays represent no calls.

Seven cases failed before the change. tests/test_ops_guards.py:93–127,192–204 now cover malformed tool metadata and absent, blank or Boolean identity values with a preserved prior receipt. All 30 local tests passed with simulated probes.

D013 and D234 require the resized plan to match the effective context and limits version after post-sizing eligibility checks. A second capacity change must release the slot and suppress stale primary and shadow dispatch without unbounded retries.

D013–014 and D233–235 replay on 6133646 failed 10 of 11 grant cases. In the working tree, a second reduction from 256 to 64 tokens after sizing still reached the primary and shadow adapters. Both now check effective context and limits version again after checking eligibility. All 44 tests passed with `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_fast_admission.py -q --tb=short`. Both inventory IDs were regenerated from the local manifest. Staged artifact replay and installed acceptance are separate checks.

### Staged verification after the second capacity change fix

The 48-file manifest digest was `ee2ab733c3b5dca9e76d60713dad793c0cd420f62ac75e1a1dba3c29a884b49a` before and after the run. The runtime.py entry matched its independently computed SHA-256. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short` passed 40 tests. Both inventory release directories matched their IDs. tests/test_gateway_release_identity.py:235–279 staged both hosts' artifacts, verified each seal twice and rejected all 22 altered copies during preflight and sealed verification. Installed dependencies and running services remain unverified.

D331 recovery isolation applies to late failures as well as successful probes. A pre-trip call must not restart the cooldown during recovery or after recovery completes. A failure from a current half-open probe must still reopen the circuit.

D026, D031 and D326–332 replay at 6133646 failed 10 of 14 selected cases. Explicitly sharing the router breaker registry with the baseline runtime exposed four additional failures for invalid or prior-interval responses and manual reset. Valid recovery passed in that fixture. Two new working-tree cases reproduced late pre-trip failures reopening both recovering and recovered circuits. orchestrator_runtime/circuit_breaker.py:91–94,137 now isolates those results while preserving current probe failures. All 44 tests passed with `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_smart_gateway_enterprise.py -q --tb=short` with one Starlette TestClient deprecation warning. Inventory identities were refreshed for both hosts.

D331 release verification must detect a change to orchestrator_runtime/circuit_breaker.py in both host artifacts, rejecting the changed copy during preflight and sealed verification while preserving the original manifest.

D331 staged replay passed all 42 tests using `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short`. tests/test_gateway_release_identity.py:235–277 covered 12 altered files on each of two temporary host copies. Both preflight and sealed verification rejected all 24 changes. A separate SHA-256 calculation checked each of the 48 manifest entries and the canonical digest `80240c7e670e0c0605ce2b072f9285fb041590277251e4807a467922b023f9b9` against both release IDs and directory names. Installed service behavior remains unverified.

D227 and D477 require a complete, unambiguous response before renewal. A mismatched Content-Length, duplicate JSON fields at any depth or nonstandard numeric constants must preserve the prior receipt. D228 and D478 require the same single-component worker ID on receipt creation and lookup.

D227–229 and D477–479 replay at 6133646 failed all 30 selected cases, including missing peer metadata on a successful probe, extended expiry after identity changes and retained canary selections. Five further cases failed in the working tree before the response and worker ID checks. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_ops_guards.py -q --tb=short` passed all 35 cases. HTTP fixtures verified one request per attempted probe and unchanged prior receipts on rejection. Ansible selection ran locally. No production probes or attestation writes occurred.

D333 requires an observed model mismatch to prevent dispatch even when evidence storage resumes before the next capacity refresh. D335 requires a whitespace-only recovery command to behave like an absent command, without spawning a process or recording a recovery.

D230–232 and D333–335 replay at 6133646 failed nine selected tests. Stale and mismatched workers served requests, expired and drained workers returned ready, both registry races reproduced and evidence alone counted as recovery. A separate working-tree failure reproduced a whitespace-only command reporting recovery. orchestrator_runtime/health.py:211 now skips that command. The strengthened mismatch test restores evidence writes and checks that the adapter receives no calls. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_orchestrator_observability.py -q --tb=short` passed 24 tests locally.

D335 release verification must cover the changed health module on both hosts. Modifying the staged module must change the digest and fail preflight and sealed verification without altering the seal.

D335 staged verification passed all 44 tests with `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short`. tests/test_gateway_release_identity.py:235–278 checked 13 changed files per host, including health.py. Preflight and sealed verification each rejected all 26 altered copies. Independent SHA-256 checks of 48 entries and the canonical manifest confirmed `c49ec6f1b093c3d8fca01caec911b8c19c600bd86a3644736fbca09c8b4e9dd6` against both inventory IDs and release directory names before and after the run. Installed services remain unverified.

### D227 and D478 peer topology

A route explicitly configured with gateway-peer topology still requires both remote identities when both fields are absent or null. Reject it before any network request and preserve the last receipt. Local routes without remote identities remain eligible.

XERJ ahb07drain82173 returned runtime.py:36 for effective_expiry. Verified receipt identity at orchestrator_runtime/engines.py:29–46. tests/test_ops_guards.py:232 failed both absent and null cases at f9881ac. After 0caef85, roles/qualification_canary/files/canary.py:86–89 requires the pair for peer topology. PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_ops_guards.py -q --tb=short passed 37 cases. Deployed playbooks/inference.yml with qualification_canary to ai-5820-01 and ai-ms-s1-max-01. Both installed helpers matched SHA-256 4ce45a9c81d85af5584bbfe3dd83c34668fed21e18f73584280a1f70011a26ab and both timers were active. No live renewal was triggered manually.

### D230–232 and D333–335 installed module check

At bda109d, XERJ ahb07drain82173 returned no recovery_command hit. Verified orchestrator_runtime/health.py:207–236,327–342, runtime.py:581–584,1118–1122 and capacity.py:118–127 on disk. tests/test_orchestrator_observability.py:715–742 now checks strict readiness inside each failing evidence callback, rejection after storage resumes and one successful dispatch after a corrected model observation.

Against 6133646, python -m pytest tests/test_orchestrator_observability.py -q --tb=short -k 'capacity_mismatch or stale_observation or expired_worker or cannot_overtake or recovery_evidence or last_worker or clock_adjustment or blank_recovery' reproduced 11 failures. The capacity-change write failure permitted dispatch. The inventory-mismatch write failure left strict health reporting 200. PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_orchestrator_observability.py -q --tb=short passed all 25 on the current checkout.

Read-only Ansible checks on ai-5820-01 and ai-ms-s1-max-01 resolved each gateway MainPID working directory to its inventory release ending in 02dccd55956bacfb86e9eaeb857c5df825a741f2158522a7a1747d807f8852da. Installed SHA-256 hashes matched the checkout on both hosts for health.py (2b8d3cb98e91), capacity.py (0cb76424de1d) and runtime.py (b471eb334fb1), shown as prefixes. This supersedes the earlier staged-only note for these modules. Failure injection was local.

### D479 selection isolation

XERJ canary5891d7c8 located canary_routes at
roles/qualification_canary/tasks/main.yml:8. Unrelated caller variables
must not supply the serialized routes, credentials or timer decision.
Replay a qualified then an empty selection with a conflicting extra variable.

### D333 incomplete follow-up observation

After a model identity mismatch, a capacity observation without a model alias cannot establish recovery. Preserve the block, strict HTTP 503 and zero adapter calls until the engine reports the expected identity. Engines that never published a mismatch retain their existing behavior. XERJ ahb07drain82173 returned no match. orchestrator_runtime/engines.py:138 permits absent aliases and orchestrator_runtime/capacity.py:115–122 replaces the mismatch map on refresh.

### D227 and D477 contradictory canary responses

An otherwise valid OK reply carrying a choice or message error, or a JSON number that overflows to infinity, must leave the previous receipt intact. Require one request and close the connection in every case. XERJ ahb07drain82173 located the effective_expiry reference in runtime.py:36. orchestrator_runtime/engines.py:29–46 consumes the receipt written by roles/qualification_canary/files/canary.py:105–111.

### D013, D014 and D233–235 queued eligibility replay

The three gateway packages in controller 35ce3a16 matched f8a65a6b by
git diff. Separate archives of 35ce3a16 and ecfc6898 each passed 15 cases
with 44 deselected. Both used the current test and worker fixture copied
into a local tests package. An initial run referencing the main checkout's
test path imported its runtime and was discarded. After pytest.main returned,
the harness asserted that runtime.py, admission.py and the test module all
resolved under the corresponding archive.

`pytest tests/test_gateway_fast_admission.py --import-mode=importlib -q --tb=short -W error -k 'grant_rechecks_worker or changed_grant_still_serves'`

The cases at tests/test_gateway_fast_admission.py:308,349,429 exercised
health loss, qualification expiry, shrinking context, valid replanning
and shadow grants. These were isolated adapter tests. They did not exercise
a production queue or resolve the distinct D424 spare-slot failure.

### D026, D031 and D326–332 enterprise failover replay

The isolated 35ce3a16 and ecfc6898 archives each passed 18 cases with 28
deselected. After each run the harness checked that runtime.py,
circuit_breaker.py and the test module loaded from that archive. The
breaker implementation matched across revisions.

`pytest tests/test_smart_gateway_enterprise.py --import-mode=importlib -q --tb=short -W error -k 'open_pool or reset_closed or pool_breaker or invalid_explicit or circuit_breaker_fast or recovery_credit or late_pretrip or manual_reset'`

At tests/test_smart_gateway_enterprise.py:105,568–632, both least_busy and
cost_optimized routing avoided the open pool and used the fallback. Adapter
call counts confirmed dispatch resumed after reset. Lines 633–725 exercised
invalid explicit route IDs, recovery credit for current valid probes, late
results across a manual reset and failures from before the breaker tripped.
These tests used local adapters. No production breaker was tripped or reset.

### D230–232 and D333–335 provider eligibility replay

`pytest tests/test_orchestrator_observability.py --import-mode=importlib -q --tb=short -W error -k 'stale_observation or clock_adjustment or health_updates or expired_worker or last_worker_drain or capacity_mismatch or recovery_evidence or blank_recovery'`

Controller source 35ce3a16 passed nine cases and failed both D333 variants
at tests/test_orchestrator_observability.py:740–748. After a confirmed wrong
model, an observation without an alias restored strict readiness to HTTP 200
instead of retaining 503. This occurred with either evidence event failing.
Replacing only orchestrator_runtime/capacity.py with 34899379 in a fresh
archive passed all 11 cases. Lines 121–125 retain the identity mismatch
until the worker supplies identity evidence. The proposed ecfc6898 source
also passed all 11, including zero adapter calls while blocked and one
after the expected model returned. Each run deselected 14 cases and verified
the loaded runtime, capacity and test module paths inside its own archive.
D333 still requires gateway rollout and installed verification. No live
worker identity was modified.

### D227–229 and D477–479 canary replay

`python -m pytest tests/test_ops_guards.py -q --tb=short -W error -k '(canary or peer_renewal) and not synthetic'`

With the same inventory and gateway packages from 35ce3a16, the controller
role passed 32 cases and failed three. Numeric overflow, a choice error and
a message error each renewed a receipt incorrectly. Using the role from
72c9138d passed 35 cases with seven deselected. The harness checked the
loaded canary and engines paths inside each archive. The HTTP fixture checks
receipt preservation and one request and close per response at
tests/test_ops_guards.py:141–148. Peer identity, empty selection and local
Ansible scheduling checks at lines 151–257 passed on both versions.
The role and test in backport 13a4a7a7 match 72c9138d. Controller and
managed-host rollout remain open. No production canary ran in this replay.

### D227 and D477 installation on 16 December 2026

Both scheduled controller units now load 13a4a7a7. Snapshot validation,
both CA inputs, binary parity and systemd unit verification passed.
Reconciliation and watchdog services were idle before installation. With
both reconciliation locks held, both timers stayed enabled and active and
all seven backup and watchdog unit checksums matched.

From the new snapshot, `ansible-playbook -i inventory/production/hosts.yml /tmp/b13host.l3enWBCZ/helper15.yml --limit ai-5820-01,ai-ms-s1-max-01`
applied only roles/qualification_canary/tasks/main.yml:22–26 after checking
each existing file against the old and new digests. Both hosts reported
five successful tasks, one change and zero failures. Each installed helper
was root-owned, mode 0755, SHA-256
`4a25de36996b5c9e8f44a15d48f58b9d2ce9d37e47308a055b409f8bb53f4290`.
No canary was invoked, no receipts were renewed and no worker or gateway
was restarted. D333 remains outside this controller backport.

### D228 installed peer renewal on 16 December 2026

From controller 74aee9ef, `.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/peer95.iJEKayoX/check.yml`
passed three tasks per host with zero changes. Installed canary routes
matched the controller for the T5820 peer and MS-S1 child. Both sides
agreed on public and underlying models, child worker, revision, artifact
and runtime hashes. Each gateway process retained its PID. SHA-256
checks matched engines.py (72d65bb2) and the canary (4a25de36).

On each host the installed canary wrote a temporary peer receipt using
a simulated HTTP 200 and stop result (roles/qualification_canary/files/canary.py:85–113).
With a one-day original expiry, the installed gateway accepted the
fourteen-day extension for matching identity. Changing only the remote
worker ID or only the remote model ID independently returned the original
expiry (orchestrator_runtime/engines.py:29–48). No production receipt
was renewed. This checks identity binding without live inference.

### D026, D031 and D326–332 installed routing on 16 December 2026

The first disposable harness lacked the locked httpx2 backend. Test
collection failed under warnings-as-errors. Indenting the manifest inside
the shell heredoc also left 47 malformed lines. Discard that run. Earlier
harnesses using the same indentation cannot establish full file parity
from a non-strict checksum exit code alone.

For the retry, the scratch package included hash-checked httpx2 and
httpcore2 from requirements-gateway-test.lock:12–14. The controller
required 48 manifest entries and each host ran
`sha256sum --strict -c --quiet` on the unindented list in the running
gateway's release directory before importing its routing and breaker code.
From 74aee9ef, `.venv/bin/ansible-playbook -i inventory/production/hosts.yml /tmp/tmp.xfaj9OCTRz/probe.yml`
passed three tasks per host with zero changes. Both aa2ee767 releases
passed the 18 enterprise failover cases selected above with 28 deselected
and warnings treated as errors. Both gateway PIDs remained unchanged.
Adapters and evidence files were isolated. No live breaker was tripped.
