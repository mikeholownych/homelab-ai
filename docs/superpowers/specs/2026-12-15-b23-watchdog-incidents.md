# B23 Watchdog and incidents

## D007, D008, D010 and D011
Enforce isolation before the single restart-budget alert (orchestrator_runtime/watchdog.py:121–134). A failed drain ends the current worker pass and retries on the next poll. Missing stall readings never authorize readmission. Require fresh recovery and readiness (scripts/worker_watchdog.py:119–137,165–168). A one-shot exception must exit nonzero while continuous operation waits for the next interval (scripts/worker_watchdog.py:222–233).

At the producer (orchestrator_runtime/health.py:605–620), withdraw the gauge for missing or invalid running counts and for busy workers with no valid progress. Explicit idle is valid without progress counters. Verify through the Prometheus renderer, watchdog parser and fake executor.

Existing protections for isolation, retries and CLI exits were reverified (tests/test_worker_watchdog.py:447–470,492–522). Four new producer-to-executor fixtures initially readmitted the worker. The exporter now withdraws incomplete readings without losing the last good progress baseline. All 37 tests in tests/test_worker_watchdog.py passed including unchanged counters following a gap and explicit idle recovery.

## D220–226, D473–476 and D480
Recheck the full report binding at dispatch, including devices that map to the same action. Failed delivery of a retryable outcome must not block the next attempt. A completed action supersedes a queued failure notice and remains protected against repeat dispatch.
Resolved event identities must resist delayed firing (orchestrator_runtime/aiops.py:111–133). Persist unacknowledged canary starts across recovery (scripts/synthetic-canary:106–122). Bind both approvals and completion markers to host, device, cause and incident. Regenerate unbound or changed reports before action. Notify on RCA failures, keep unsuccessful outcomes retryable and exit nonzero, while preserving notification-only retries after success (scripts/aiops-loop:50–139). Retain the one-action bound. Accept 503 evidence only for worker health checks (scripts/aiops-rca:41–50). Check controller availability before reservation, preserve charged dispatch failures, and recover truncated audit tails under lock without losing valid reservations (scripts/aiops-remediate:16–24, orchestrator_runtime/remediation.py:57–81).

The initial replay failed 12 cases. After binding report headers (scripts/aiops-rca:77–83), the eight loop cases still failed until completion and notification handling changed (scripts/aiops-loop:64–130,152–169). Two additional tests demonstrated stale and unknown readings could authorize a restart. Require explicit unhealthy status and positive failure count (orchestrator_runtime/health.py:284–311, scripts/aiops-remediate:68–73). A controller availability check precedes reservation and incomplete final appends are repaired under lock (orchestrator_runtime/remediation.py:56–96). The canary persists delivery acknowledgment (scripts/synthetic-canary:120–132). All 50 tests in tests/test_aiops.py passed with one Starlette deprecation warning. No production action or external push was attempted.

Legacy reports lack a binding and require regeneration. Legacy ID-only completion markers cannot establish the current cause and are ignored. Existing action cooldown and audit limits still apply. Delivery of a previously successful action's queued notification remains separate from retryable failure notifications.

### D008 unambiguous stall readings

XERJ aihost-hrx-20261212 located scripts/worker_watchdog.py:34. At the parser boundary require an exact worker_id label and one complete finite nonnegative sample per worker. A malformed value, duplicate series or similarly named label must never authorize readmission. Keep independent worker evidence usable.

tests/test_worker_watchdog.py:638–660 reproduced eight invalid readings and a ninth false recovery from 1e-999 rounding to zero. scripts/worker_watchdog.py:37–56 now rejects these readings. All 50 targeted tests passed with simulated executor actions.

### D010 retry isolation

With restart budget available, a failed drain must wait until the next pass before retrying. Another stalled worker must still receive its own drain attempt in the same pass. Verify the calls and evidence independently of the exhausted-budget path.

D224, D226 and D474 must independently demonstrate audit repair, zero reservations on contention and dispatch after an unsuccessful outcome. Use an isolated audit, fake controller and synthetic RCA.

D220–226, D473–476 and D480 replay on 6133646 failed 19 of 20 selected cases. The temporary baseline fixture wrote that revision's ID-only RCA header. Tests independently reproduced truncated JSON, reservations during contention and four suppressed retries. The current digest fixture supplies readiness and a declared idle counter. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_aiops.py -q --tb=short` passed 76 tests with one Starlette TestClient deprecation warning. All dispatch and notification checks used local substitutes.

### D295 readmission across controller invocations

After restart, an unchanged health timestamp must leave the selected drain
pending. A later tick must verify fresh healthy idle evidence and release
only that drain once, without returning another restart candidate.

At 833fd56 the scheduled watchdog WorkingDirectory matched the repository
for roles/inference_health/files/watchdog.py:141–249 (SHA-256
`4d044193a7f1e4d20e86d86d511249f89e69634051d7d6bfe966b564fd9e8903`)
and roles/inference_health/tasks/recover.yml:42–65
(`cd8199b66df95ef7860a88e682c4fc6dec77041790ac4723b894e1aabb61ff64`).
The installed helper deferred a busy drain, then selected the isolated unit
b23-fixture-5793a5c0f93744d18719397af15af289.service when idle.
Installed Ansible ran the restart task with user scope and no privilege
escalation. The unit was active with a new invocation ID. Stale health
preserved pending state, fresh health yielded one undrain, and the invocation
ID stayed unchanged. The transient sleep service was stopped in cleanup.
Gateway replies and timestamps were simulated. This exercises controller
behavior and systemd, without exercising production worker recovery.

`PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_reliability_health.py -q --tb=short`
passed 41 tests including test_stale_readmission_survives_until_fresh_tick.

### Attribute finite watchdog evidence

At 79d9345b, XERJ def gauge under ahb09recovery729 returned watchdog.py:44.
On disk roles/inference_health/files/watchdog.py:45–54,177–183 supplies
restart evidence from the gauges defined in orchestrator_runtime/metrics.py:420–426
and GPU samples. Require a unique exact label, a single finite nonnegative
number and unambiguous sample boundaries. Invalid input must neither
trigger a drain nor abort inspection. Preserve scientific notation and
arbitrary label order. Test malformed duplicates alongside a valid stall.

### D010 and D011 drain exceptions

A transport or malformed reply error during drain must allow the next
worker its turn. Emit both outcomes without private response text before
reporting the cycle error to the CLI. Do not advance the failed worker.
Scoped XERJ lookup missed run_once. Verified scripts/worker_watchdog.py:80–83,101–102,181–198,212–214,253–261
and orchestrator_runtime/watchdog.py:145–147.

### D480 interrupted first write

An empty legacy synthetic-start file records a failure whose timestamp
was never persisted. Reconstruct the start at detection, persist before
delivery and reuse that identity through retries and resolution. Publish
new timestamps by replacement as for delivery acknowledgments. Scoped XERJ
lookup missed cycle. Checked scripts/synthetic-canary:153–177 and
tests/test_aiops.py:552–565 locally.

### D220–D226, D473–D476 and D480 replay on 16 December

Ran the same test file in isolated controller and proposed archives.

```sh
python -m pytest tests/test_aiops.py -q --tb=short -W error -vv -k 'delayed_firing or changed_cause or health_503 or recovery_requires or truncated or retry_dispatch or failed_push or busy_cli or triage_failures or failure_notification or dispatch_rejects or canary_replays or canary_recovers or local_notification or remediation_policy or failed_remediation or loop_'
```

Controller 13a4a7a7 passed 31 cases. Its only failure was an IndexError
after an interrupted first canary write. Revision abfd9872 passed all 32
with 59 deselected. The recovery fixture confirms persistence before
delivery and one start time across two firing attempts and resolution
(tests/test_aiops.py:949–969, scripts/synthetic-canary:153–177).
The selection also covered delayed events, changed causes, notification
and dispatch retries, worker eligibility, audit truncation and preserved
budgets during contention (tests/test_aiops.py:543–700,746–795,841–923).

The installed aiops-loop, aiops-remediate, aiops-rca and synthetic-canary
links resolved to the passing checkout scripts. Both user timers were
active. The loaded loop and canary services used those links and last
exited zero at 09:20:26 and 09:19:22 UTC respectively. No live fault or
remediation was triggered by the replay. Independent review remains open.

### D007, D008, D010 and D011 installed replay on 16 December

The disabled, inactive worker watchdog unit selected f7f23e93. Its
scripts/worker_watchdog.py, orchestrator_runtime/health.py,
orchestrator_runtime/watchdog.py and tests/test_worker_watchdog.py
matched the checkout at fcc0f2c2 byte for byte. From the unit working
directory, the snapshot interpreter passed 33 cases with 31 deselected.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD" .venv/bin/python -m pytest tests/test_worker_watchdog.py -q --tb=short -W error -p no:cacheprovider -k 'restart_limit or draining_requires or partial_engine or invalid_stall or incomplete_admin or failed_drain or drain_exception or once_exit or once_fails or continuous_watchdog' -vv
```

The tests verified isolation before a single alert, retained drains on
incomplete inputs, one attempt per worker per pass and peer evidence
after an exception (tests/test_worker_watchdog.py:537–609,672–704,766–804).
Single runs failed on cycle or evidence errors and continuous mode retried
(lines 492–516 and 610–619). Gateway and service actions were simulated.
The live idle readings are recorded under D065 in the B22 specification.
Independent review remains open.
