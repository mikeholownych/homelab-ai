# B22 Observability

## D064–066 Worker watchdog
Render the scheduled unit with exactly the active local gateway workers and their declared services (inventory/production/host_vars/ai-5820-01.yml:185–186,291,629,725 and roles/reconcile_controller/defaults/main.yml:51–53). Missing stall telemetry must never authorize recovery. Require a zero reading and gateway readiness before readmission (scripts/worker_watchdog.py:119–137). When out of restart allowance, confirm a drain before alerting once and abandoning. A failed drain must remain retryable and cannot authorize systemd operations (orchestrator_runtime/watchdog.py:121–131). Exercise with fake gateway and systemd only.

The command `.venv/bin/pytest tests/test_worker_watchdog.py -q --tb=short` moved from seven failures and 26 passes to 33 passes. Tests rendered the configured unit against production inventory and exercised missing, nonzero, and unready readings, recovery, failed drains and single-alert abandonment without deployment.

## D067–068, D070–071 Production validation
Verify service and completion coverage independently for each GPU. Accept the exact 24-hour cutoff and reject timestamps one microsecond outside either boundary.
The T5820 service and inference gates must cover both active local workers, excluding stopped rollback services and remote peers. Applicability reasons must identify the deployed engines (inventory/production/host_vars/ai-5820-01.yml:41–54,185–186,291,603–604,629,725). Exercise the inventory inputs passed by roles/validation/tasks/main.yml:64–68 with simulated systemctl and evidence. Reject future and timezone-naive records without losing other valid observations (roles/validation/files/aggregate_validation.py:424–439,494–509).

All four production inventory cases failed before the target correction. Afterward `.venv/bin/pytest tests/test_validation_aggregation.py -q --tb=short` passed 31 tests. The parent 97eb7b2f checked only the lower bound. Commit 283de212 added the upper bound and timezone guard for D070–071. Additional fixtures verify that invalid timestamps cannot satisfy the gate or erase valid offset-aware evidence.

## D069 Undated alerts
After restart, only the latest of three legacy copies may remain active. A later recurrence after explicit resolution must get a distinct identity and subsequent retries must retain it.
Keep repeated deliveries of the same active alert on its original incident across the 60-second grouping boundary and process restarts. A resolution must clear that event, including stale duplicates persisted by earlier versions, while leaving unrelated causes active. Allow a new incident after resolution or expiry outside the window (orchestrator_runtime/aiops.py:45–52,74–106 and tests/test_aiops.py:58–67).

Two regressions reproduced duplicate incidents and a stale active cause. After the change, `.venv/bin/pytest tests/test_aiops.py -q --tb=short` passed 31 tests with one Starlette TestClient deprecation warning. Tests cover persisted recovery and independent resolution of unrelated causes.

## D072 Evidence sync rendering
The rendered executable must independently reject blank source and destination values, including whitespace, before invoking rsync. Preserve nonblank paths verbatim except for normalizing the source trailing slash.
Render the sync executable using the monitoring role's template action, including the source directory, destination and log path as literal shell arguments (roles/monitoring/tasks/evidence_sync.yml:5–12, original files/sync-evidence.sh:7–18). Preserve disabled defaults and reject an unconfigured destination before rsync (defaults/main.yml:15–23). Exercise the installed command with a local argument recorder, including whitespace, quotes and shell metacharacters.

The new regression failed against the copy action. After switching to a template, `.venv/bin/pytest tests/test_operations_contract.py -q --tb=short` passed all 27 tests. A temporary localhost play with the install task (ownership omitted, temporary destination) passed Ansible template rendering and /bin/sh -n validation with an empty default destination. No transfer or timer changes occurred.

## D073–075 Textfile monitoring
During sensor loss, retain the latest measured severity independently of the notification switch. A cool reading while notifications are disabled must supersede earlier heat, and a held alarm alone cannot trigger notifications.
Preserve outstanding thermal alarms when all readings disappear. Mark measurement availability and require a real cool reading for recovery (write-textfile-metrics.sh:42–43,333–362,401–407). The rendered monitoring_gpu_temp_alert_enabled setting must gate local notifications without suppressing telemetry (monitoring.env.j2:1–11). On gateway scrape failure replace stale samples atomically with explicit failure status, following the Loom collector pattern (write-textfile-metrics.sh:424–461). Use synthetic hwmon and stub curl.

The three new offline regressions failed before remediation. Afterward `.venv/bin/pytest tests/test_monitoring_textfile_metrics.py -q --tb=short` passed 17 tests. The writer now holds the prior alarm during sensor loss and gates local alerts (lines 345–354). A failed or empty gateway response produces only a scrape failure gauge (lines 438–454). The switch governs local notifications only. Prometheus rules still receive measured severity.

## D076 Ubuntu identity
Ubuntu versions require a complete numeric major.minor or major.minor.patch token. VERSION may append a space and release description. A malformed numeric prefix alone cannot establish acceptance.
Require ID=ubuntu and version at least 24.04.4 for the Ubuntu checklist item (roles/validation/files/aggregate_validation.py:447–475). Known non-Ubuntu distributions fail regardless of version or ID_LIKE. Missing identity or missing Ubuntu version remains NOT_TESTED. Report the actual identity and evidence path. Preserve point-release precedence and independent hardware gates (tests/test_validation_aggregation.py:398–410).

The five distribution fixtures reproduced incorrect acceptance or evidence attribution before the change. Afterward `.venv/bin/pytest tests/test_validation_aggregation.py -q --tb=short` passed 36 tests including the 24.04.3 and 24.04.4 boundary cases.

## D452–455 Client telemetry
Accept engine observations only for ages from zero through 15 seconds inclusive. Reject future observations even within rounding precision. Confirm queue totals across independent pools.
Worker and appliance views must share fresh health and routing eligibility (health.py:189–192,281–293,320–324, runtime.py:565–568,1081–1090). Drained workers may be healthy but are unavailable. The admission total must equal the displayed pool depths (admission.py:214–216, telemetry.py:696–707). Apply the health engine-stat expiry threshold before rounding, retain stale metadata and withhold expired cache values (health.py:26,298, telemetry.py:617–625,664–667).

Five regression cases failed before implementation, with fresh-worker and exact-expiry controls passing. Afterward `.venv/bin/pytest tests/test_client_telemetry_api.py -q --tb=short` passed 19 tests. Worker and appliance scopes use one eligibility snapshot (telemetry.py:535–542,714), engine age is checked before rounding (638), and the admission total uses the reported pool depths (737).

## D456–461 Dashboard availability and host identity
Evaluate the rendered worker-down rule with both active and both retired units inactive. Only current units should fire after one minute.
Workers healthy must show zero with no series (observability/tools/build_dashboards.py:101). Keep instance through thermal and worker comparisons, and alert after five minutes without a timestamp on a reachable exporter (observability/prometheus/rules/aihost.rules.yml:88,141,154). Use the actual Alloy job (roles/observability/templates/config.alloy.j2:9–18). The example must share instance across both jobs for the energy join (rules:82–85). Monitor both current units from inventory/production/host_vars/ai-5820-01.yml:186,291 and exclude retired units.

Four regression checks failed initially, including a promtool many-to-many error. The example filters gateway mirrors from node_exporter (roles/monitoring/files/write-textfile-metrics.sh:438–454). After regeneration all 14 tests in tests/test_observability_as_code.py passed, including the per-instance critical alert and rendered VMAlert checks.

## D462 Independent outage notifications
The primary webhook depends on the gateway (roles/observability/templates/aihost-observability-vmalert.service.j2:14, inventory/production/host_vars/grafana.yml:109). Preserve authenticated delivery and independently report firing gateway and target outages by instance to the evaluator journal, forwarded by config.alloy.j2:71–105. Read VMAlert on loopback with a deadline, preserve last known state on failure, suppress repeats and emit recovery on a successful clear. Provision before gateway credential retrieval. No new inbound listener or gateway credentials.

Two tests failed before implementation. All 16 observability tests passed with a loopback evaluator stub and no gateway. The check covers concurrent outages, pending alerts, duplicate suppression, evaluator errors and recovery. systemd-analyze verify accepted both units, and yamllint and the Grafana-scoped site syntax check passed. No live deployment or Loki delivery check was performed. The 30-second timer records transitions observed at sample time.

## D463, D464 and D466 Incident lifecycle
Resolving a gateway outage must leave host memory active. A delayed trace joining an active incident remains resolved and cannot override its active cause.
Protect every active row across reloads. Fill remaining slots in the 100-row history with newest resolved rows, allowing overflow only for active rows (orchestrator_runtime/aiops.py:95–103). Separate gateway and memory alerts on one host, retaining validated event names and status in the authenticated API without arbitrary labels, annotations or internal hashes (orchestrator_gateway/asgi.py:209–225). Preserve worker correlation and legacy records. Correlate retained failures after the 60-second active window as resolved history, once per trace, without reviving an outage or creating incidents for unsolicited resolutions (orchestrator_runtime/aiops.py:63–71).

Three regression tests failed before the changes. All 32 tests in tests/test_aiops.py passed afterward, including 102 active incidents followed by rotation and restart, independent host alerts through the authenticated endpoint, and delayed trace ingestion at 61 seconds. The public projection (orchestrator_runtime/aiops.py:39–46, orchestrator_gateway/asgi.py:226) uses the stored cause for legacy events whose original names were never saved. Rotation (aiops.py:135–145) preserves active records first.

## D465, D467 and D468 RCA evidence
At whole-second precision the counting window excludes the bucket exactly one hour old and includes the current second. Exercise both inventory hosts as evidence sources.
Use the gateway selected in scripts/aiops-rca:54–70 to locate the incident. Collect evidence only from its inventory-mapped host (scripts/aihost-status:16), rejecting unknown hosts before SSH. Keep the 50 private diagnostic traces (orchestrator_runtime/failures.py:42–44), including recovered attempts (tests/test_orchestrator_runtime.py:1207–1224). Independently count final HTTP errors at the response boundary (orchestrator_gateway/asgi_limits.py:126–134) in persistent one-second buckets. Exclude successful retries, future and expired samples, and report unavailable evidence when no counter exists.

Both fixtures failed initially. The peer received primary service evidence and the retained trace sample contained 49 forbidden errors and one recovered 503. The gateway now persists final errors (orchestrator_gateway/asgi_limits.py:133–134, orchestrator_runtime/failures.py:26–41). RCA reads counters and selects an allowlisted evidence host (scripts/aiops-rca:24–35,60–68). All 34 tests in tests/test_aiops.py passed. The replay counted all 50 forbidden responses and the timeout, excluded the recovered 503, and distinguished unavailable from expired counts. Counts begin with the first recorded error after installation. No historical backfill from ambiguous attempts.

## D469–472 Digest accuracy
An HTTP 200 metrics body lacking the gateway counter declaration is unavailable. A malformed history sample must produce an incomplete digest without losing the current gateway report.
Report gateway HTTP readiness independently of available worker counts (scripts/aihost-status:56–65, orchestrator_gateway/asgi.py:238–241). Show active incidents before recent resolutions. Metrics failure must preserve known health, model and incident evidence with an explicit partial failure (scripts/aihost-status:117–119). Missing historical samples must fail the digest while measured zero remains valid (scripts/aihost-status:69–92).

Four digest regressions failed before implementation. All nine tests in tests/test_gateway_ops.py passed afterward. scripts/aihost-status:61–70 separates HTTP state from worker availability and prioritizes active rows. Lines 82–84 distinguish measured zero from no usable history. Lines 130–136 fetch optional metrics last so a failed scrape leaves health and incidents visible. Verification used local fixtures only.

### D472 malformed historical samples

XERJ aihost-hrx-20261212 returned no passage for the gateway counter. On disk scripts/aihost-status:37–44,77–93 must require a timestamp and nonnegative value pair before reporting measured history. Reject Boolean values, invalid timestamps, negative counts, strings in place of arrays and surplus fields. Preserve zero counts and the idle histogram NaN fallback.

tests/test_gateway_ops.py:169–190 reproduced six false successes before the change. All 21 offline tests passed after scripts/aihost-status:40–54 validated sample shape, timestamp and value. The idle histogram control retained a measured zero.

### D469 worker metadata follow-up


The three regression cases failed before the change and passed afterward. `/home/mike/Projects/aihost/.venv/bin/pytest tests/test_gateway_ops.py -q --tb=short` passed all 32 tests. Commit `39d3350e` was pushed and the `aiops_status` role was applied to localhost; `~/.local/bin/aihost-status` resolves to this worktree. The bounded installed digest invocation exited 1 because T5820 returned HTTP 503 with zero of three workers available; it correctly reported MS-S1 HTTP 200 ready with one of one worker available. A read-only health check showed all three T5820 workers healthy and qualified but drained. This explains the zero eligible count; the check did not establish why or by whom they were drained, and no drain state was changed.

D467 and D468 require independent replays for missing evidence, 51 terminal errors, and a recovered provider attempt alongside one terminal failure. Missing storage must not short-circuit either count assertion.

D069 and D463–D468 replay on 6133646 failed 12 of 13 selected cases. Independent rotation and recovered-provider cases in tests/test_aiops.py:491–539 both failed on baseline. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_aiops.py -q --tb=short` passed all 70 cases locally with one Starlette TestClient deprecation warning. Storage and gateway fixtures were local.

### Installed HTTP error counter storage follow-up

`FailureContext.finish_error` stores counters in `/var/log/local-ai/failures/http-errors.sqlite`. The gateway service creates the failure directory, but the shared `/var/log/local-ai` parent may not permit traversal, and a pre-existing database may retain root ownership. The role sets the parent to mode `0751` (traverse without listing), then repairs ownership and mode `0640` only when the database already exists; it does not replace or create the database.

At `18815873`, both regression tests failed because the traversal and ownership tasks were absent. Commit `a293a72f` adds them. `/home/mike/Projects/aihost/.venv/bin/pytest tests/test_gateway_failure_storage.py -q --tb=short` passed both tests. The site playbook syntax check and `git diff --check` passed. The three task definitions match the deployed source at `12807e97` exactly.

The installed write-path check was performed on both production gateways on 16 December 2026. An authenticated GET to one intentionally unsupported path on each host returned 404, and each database immediately recorded `(404, total=1)`. The gateway account completed a `BEGIN IMMEDIATE`/rollback probe through its service mount namespace. `/var/log/local-ai` was mode `0751`; the database was mode `0640`, owned by `aihost-gateway:aihost-gateway`. A two-minute post-probe journal query found no new persistence warning. These bounded probes did not dispatch inference.

At 00:33:29 UTC on 17 December, read-only checks found both live gateway PIDs still using release digest `aa2ee767507bf83b45b13cbe464029dd7cdf2036cb48085ff493774e2cc4c436`. Both hosts' `failures.py` and `asgi_limits.py` hashes matched the tested source. The previous-hour database totals were T5820: 719 responses with status 503 and one 404; MS-S1: one 404. T5820's three workers were reporting healthy and qualified but drained in the same bounded check, consistent with the 503 count. The exact-source replay `/home/mike/Projects/aihost/.venv/bin/pytest tests/test_aiops.py -q --tb=short -k test_rca_counts_terminal_http_errors_across_rotation` passed all four cases: missing storage, 51 terminal errors across trace rotation, a recovered provider attempt, and the combined terminal/recovered sequence. These checks used read-only production queries and disposable replay storage. Independent per-ID review remains open.

The supplied T5820 syslog includes three `Could not persist final HTTP error count` messages at 23:04:53, 23:04:59 and 23:05:05 UTC on 16 December. Commit `12807e97` was recorded at 23:26:12 UTC, so these are before-fix observations and do not contradict the post-deployment write-path check.

D072 must also preserve rsync failure status without writing a success marker. Check null inputs and normalize repeated trailing source slashes.

D072 replay against 6133646 failed on the copy action. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_operations_contract.py -q --tb=short` passed all 27 tests including null input, repeated slashes and exit 23 without a success marker. A temporary localhost Ansible play rendered the install task with ownership omitted and confirmed exact arguments through a local recorder. No evidence transfer or timer changes.

D073 must fall back to configured thresholds when a sensor limit is unreadable or malformed. D074 must discard a response with malformed sample values even if another aihost sample is valid.

D073–D075 replay on 6133646 failed six selected cases. Two additional failures reproduced locally before validating critical limits and gateway sample shapes in roles/monitoring/files/write-textfile-metrics.sh:176–184,451–460. `sh -n roles/monitoring/files/write-textfile-metrics.sh` and `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_monitoring_textfile_metrics.py -q --tb=short` passed with 20 offline cases. Sample checks cover names and numeric values, with label syntax left to the exposition parser.

D452 and D455 require stopped workers to withhold engine statistics even if a recent sample remains in memory. Preserve its observation timestamp and mark it stale.

D452–D455 replay on 6133646 failed eight cases and passed three. A stopped worker still exposed a recent cache value locally before the change in orchestrator_runtime/telemetry.py:638. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_client_telemetry_api.py -q --tb=short` passed all 28 cases after correction. Both inventory identities refreshed for the runtime change. Independent SHA-256 checks of all 48 files matched 46efa924bcca4d1a2e09153d4480f5d970003d9aa971a0e6ffd9cc441459e227 and both inventory release IDs and directory names. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_release_identity.py -q --tb=short` passed all 44 tests, including the two-host replay and 13 drift cases per host at tests/test_gateway_release_identity.py:235–278. This verifies temporary staged copies only.

D460 requires evaluating the actual energy recording rule using instance labels derived from both supplied scrape jobs. A card consuming 120 J per 60 generated tokens must yield 2 J/token.

D456–D462 replay with current fixtures on 6133646 failed eight selected checks, including the missing independent notifier. Isolated `promtool test rules test.yml` runs for AihostWorkerEngineStatsMissing and AihostMetricsFileStale each returned no alerts on baseline and passed on current rules. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_observability_as_code.py -q --tb=short` passed all 18 tests including the example energy join and a loopback VMAlert fixture. No deployed alert delivery was exercised.

D471 requires preserving health and incident data when declared route counters are invalid. D469 requires both CLI modes to reject a draining gateway even with HTTP 200 and a contradictory readiness flag.

D469–D472 offline replay of the expanded checks on 6133646 produced 19 failures and two passes. Four invalid counter cases and a contradictory draining status failed locally before the shared readiness and counter checks at scripts/aihost-status:64–83. Both modes now require explicit readiness. `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest tests/test_gateway_ops.py -q --tb=short` passed 26 tests.

### D462 journal delivery identity

Extract the journal unit and priority before Alloy drops internal journal
labels. Preserve the systemd-journal job and host in Loki. Verify delivery
with a bounded query for the installed outage service.

At ad549bc the live Loki label list contained only host, job and service_name.
The focused test at tests/test_observability_as_code.py:363 failed before
roles/observability/templates/config.alloy.j2:100 applied the journal rules
at ingestion. XERJ aihost-hrx-20261212 located observability defaults at
main.yml:15. The Grafana-only template deployment matched the previous
configuration except for source comments and retained a backup of SHA-256
`8a7a79c08c7ca90aebb4ba5eec6333bce10d4aa6f30882a15122aef24bd172eb`.
Installed Alloy validation passed, Ansible changed one task and the installed
config SHA-256 was `8f9361082bfacec855ebbbad609fb6b8ecc5ef1207f975f25c6da9325ade5ede`.
Reload returned 200. Alloy remained active with zero level=error matches
in 50 journal lines. Loki exposed level and unit, and a query requiring
both labels returned two init.scope lifecycle messages referencing
aihost-outages.service. No actual outage transition was observed, so this
does not prove firing or recovery delivery. The notifier digest matched.
`.venv/bin/pytest tests/test_observability_as_code.py -q --tb=short` passed
19 tests. Evidence sync remains disabled without a configured destination
(roles/monitoring/defaults/main.yml:17–19).

### D462 installed notifier through Loki

At 6401c2a, the Grafana-only Ansible replay ran the installed notifier
(SHA-256 3a56a593cdb260ac820fb37efeb5e9bc041f93e3b39308610afca29129ff0d51)
in a transient DynamicUser service with private temporary state, journal
output, priority prefixes and loopback-only networking. The four evaluator
replies followed tests/test_observability_as_code.py:247–289 for one
synthetic gateway. Firing, repeated firing, evaluator error with an empty
list, and successful empty list yielded saved set sizes 1, 1, 1, 0.
The evaluator error returned nonzero. Only the first and fourth calls
emitted transitions, at journal priorities 2 and 5.

The installed Loki query_range endpoint returned exactly two events for
the following LogQL query with limit 8.

```logql
{job="systemd-journal",unit="b22-synthetic-1797354935.service"} |= "instance=b22-synthetic.invalid"
```

| Loki timestamp (ns) | level | transition |
| --- | --- | --- |
| 1797354937683241000 | crit | FIRING OrchestratorGatewayDown |
| 1797354938121917000 | notice | RESOLVED OrchestratorGatewayDown |

This verifies the independent journal path through Alloy to Loki. The
production timer and its state were untouched. No real gateway outage,
VMAlert rule evaluation or external webhook delivery was exercised.

### Scoped monitoring deployment retries

XERJ search updated_gateway_rules under obsfix1fa2523e located
roles/observability/tasks/gateway_telemetry.yml:54–64 at 1fa2523e.
After a failed HUP, the next deployment must signal the evaluator again
even if the rules already match. A third unchanged run must send no signal.
Require running services before mutation. Controller command and unit
directories at aiops_status.yml:10 and :30 must deny group and other writes
and preserve private directory access.

The isolated Ansible replay in test_gateway_rule_reload_retries initially
observed only one signal after two attempts. The fixed replay saw cumulative
counts 1, 2, 2. test_operator_directory_modes initially found two missing
modes. All 21 observability tests passed. A live read-only comparison found
53 identical panels, matching descriptions and equal rule groups by name.
Avoid rewriting either file for serialization or group ordering alone.

### Portable ratio fixtures

At `7ef95115`, XERJ query `estimated share` under `ahprom7ef95115` located
`observability/prometheus/rules/aihost.rules.yml:54`. Ubuntu promtool 2.45.3
failed `promtool test rules observability/prometheus/tests/aihost.rules.test.yml`
at the assertions on lines 49, 112 and 316 by one floating-point step each.
Use whole per-second rates and require exact 0.1, 0.2 and 0.8 samples with
unchanged labels on both 2.45.3 and 3.15.0. Preserve caller rejection,
both token sources and both cache tiers.

### D065 explicit readiness

Scoped XERJ missed parse_stalled. Both admin endpoints use worker_detail
(orchestrator_gateway/server.py:280 and orchestrator_runtime/runtime.py:820–841).
At scripts/worker_watchdog.py:107–109 require explicit registration,
positive integer concurrency capacity and an explicit null blocked_reason.
An incomplete observation cannot authorize undrain even with a zero gauge.

### D070–071 completion record integrity

Scoped XERJ missed _inference_check. At roles/validation/files/aggregate_validation.py:430–455
discard an entire ambiguous JSON line before selecting a timestamp or worker.
Repeated fields must never replace a future timestamp or a different worker.
A record beyond decoder recursion limits cannot interrupt later observations.

D074 must reject gateway payloads containing the collector's own scrape
status metric or its HELP/TYPE declarations. Otherwise the appended result
can contradict the payload or invalidate the textfile. Preserve unrelated
series with similar prefixes. Scoped XERJ search for gateway_scrape_success
missed the symbol. Verified the append in roles/monitoring/files/write-textfile-metrics.sh:466–472
and the failure fixture in tests/test_monitoring_textfile_metrics.py:410–427.

D455 covers cold starts. Until a worker has an engine observation, return
null observation time and age, stale true and no cache values. Worker health
remains independent. The scoped XERJ definition search missed engine_stats_fresh.
Local references are orchestrator_runtime/health.py:30–32,309–317 and
orchestrator_runtime/telemetry.py:625–646.

D472 requires a successful, complete historical query. An error or partial
response carrying a valid zero sample must leave current gateway evidence
visible and return nonzero. A complete success with that sample remains
valid. XERJ scoped definition search missed history. Checked scripts/aihost-status:26–57,108–116
and tests/test_gateway_ops.py:177–195 directly.

### Follow-up to D457, host energy panel

At 1ab606b4 observability/tools/build_dashboards.py:240–241 returned two
measurements and four unscoped zeros for four worker entries. Preserve
(instance, worker_id) in the series and legend. Return zero only for a
worker with measured card energy and zero generation rate. Omit unknown
energy. Package watts from roles/monitoring/files/write-textfile-metrics.sh:210–217
are not a cumulative card counter. Scoped XERJ search missed the metric.

### Loom scrape age at the latest plotted timestamp

At 68022994 the range panel generated by observability/tools/build_dashboards.py:298–299
understated age near the latest sample. Eight read-only requests on Grafana
isolated the effect to evaluator latency compensation. A scoped XERJ search
for latencyOffset found no repository setting. No server flags were changed.

At end 1797401042 the default instant time() was 1797401012.385.
With latency_offset=1ms on just the comparison request it was 1797401042.
A 90-second range at step 15s showed the same scrape timestamp 1797400982
for the final three points. Default time() repeated 1797401012 at all three
points. The stored expression therefore returned 30, 30, 30 seconds.
The comparison range returned 30, 45, 60. Historical evaluation at
1797400971 now returned the expected 50 seconds.

Acceptance requires the panel to distinguish the time of evaluation from
the time displayed. For a fixed attempt timestamp, each 15-second increase
in displayed time must increase age by 15 seconds. A new scrape resets
the age and a missing bridge must remain distinguishable from a fresh
scrape. Preserve latency compensation for unrelated panels. Verify the
provisioned panel and its range behavior separately.

### D456–D462 provisioned dashboard and rule comparison on 16 December

At 953cca72, `PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest tests/test_observability_as_code.py -q --tb=short -W error`
passed all 22 cases. Tests at lines 116–152,181–202,231–409 and 418–445
cover generator consistency, plotted time, idle values, rule evaluation,
energy joins, inventory worker alerts, outage notification and reload retry.

Ansible fetch limited to grafana copied five files into temporary local
storage without modifying the VM. The installed inference dashboard's 53
panels and the host dashboard's 35 panels matched their respective generated
JSON arrays and both descriptions matched. The four installed VMAlert groups
matched the rendered template by name with vLLM recording rules disabled.
`promtool check rules /tmp/b22live.YL6xw9KU/recording-rules.yml` accepted all
55 rules. The installed outage notifier and timer matched the role files
byte for byte. This verifies provisioning. Authenticated Grafana rendering,
external delivery and independent review remain separate checks.

### D073–D075 installed textfile writers on 16 December

At edc15310, `sh -n roles/monitoring/files/write-textfile-metrics.sh` passed.
`PATH="$PWD/.venv/bin:$PATH" .venv/bin/python -m pytest tests/test_monitoring_textfile_metrics.py -q --tb=short -W error`
passed 20 cases. Tests at lines 385–450 use synthetic sensors and HTTP
responses to verify alarm retention and recovery, muted notifications,
invalid limits and replacement of stale or contradictory gateway samples.

Read-only Ansible checks on ai-5820-01 and ai-ms-s1-max-01 found the same
installed writer SHA-256 as the tested script,
ef97cf841c92c9176675cdd770a83855023e4a31573ea04f3b581dfab35daadc.
Both metrics timers were active, both services last exited 0 and both
notification switches were true. Temperature availability and gateway
scrape success were 1 on each host. GPU and gateway files were 28 seconds
old on T5820 and 29 seconds old on MS-S1. No live fault was injected or
notification setting changed. Independent review remains open.

### D067, D068, D070, D071 and D076 aggregation replay on 16 December

The aggregator matching the installed copies (283de212) passed 22 cases
and failed six. The controller (13a4a7a7) and proposed revision (801b8dd5)
each passed all 28 selected cases with 44 deselected. The six failures
cover subsecond precision, an invalid offset, duplicate timestamp, worker
and termination fields, and excessive nesting in synthetic records
(tests/test_validation_aggregation.py:875–910). The controller and proposed
aggregators shared SHA-256
a8f3da7a832140f9c7dff53dfb5f2afd88668db5ea8335ec69575144388ef30e.
Independent review remains open.

```sh
python -m pytest tests/test_validation_aggregation.py -q --tb=short -W error -k 'production_local_validation_targets or invalid_completion_time or gpu_stack_distribution_identity or completion_precision or ambiguous_completion'
```

After the reconciliation checks returned inactive, the validation-only
Ansible play replaced /usr/local/libexec/local-ai-validate-aggregate on
both hosts. Each reported six successful tasks, one change and zero
failures. Both installed hashes matched the passing revision above, with
root ownership and mode 0755. No worker was restarted or live validation
workload run.

### D452–D455 gateway telemetry replay on 16 December

Ran pytest with `tests/test_client_telemetry_api.py -q --tb=short -W error -vv`
in separate archives of 13a4a7a7 and 92fef31f using the same controller
host variables. Verified that the ASGI, runtime, telemetry, client and
test modules loaded from each archive.

The controller passed 11 of 12 telemetry cases and 29 of 33 overall.
It reported fresh engine data before the first sample (D455). The other
three failures covered invalid registry, identity and quota reloads in B19.
The proposed revision passed all 33. The telemetry cases cover strict
health, drained and stale workers, queue totals, stopped workers and
engine freshness (tests/test_client_telemetry_api.py:665–760,818–826).
The fix in 58a95ff4 (orchestrator_runtime/telemetry.py:630–643) withholds
missing observations while preserving healthy worker availability.
Gateway promotion, installed verification and independent review remain open.

### D072 evidence sync replay on 16 December

Compared roles/monitoring/{defaults/main.yml,tasks/main.yml,
tasks/evidence_sync.yml,templates/sync-evidence.sh.j2} byte for byte with
the 13a4a7a7 controller snapshot. All four matched. Production inventory
has no enable override. The default is false (defaults/main.yml:17) and
the timer follows that setting (tasks/evidence_sync.yml:40–41).

`.venv/bin/pytest tests/test_operations_contract.py -q --tb=short -k evidence_sync`
passed three tests with 24 deselected. The local recorder at
tests/test_operations_contract.py:214–263 confirmed literal arguments,
one trailing source slash, blank input rejection before invocation and
exit 23 propagation without a false completion entry. No off-host transfer
was attempted. Independent review remains open.

### D064–D066 worker watchdog replay on 16 December

The installed aihost-worker-watchdog.service was disabled and inactive
as configured in playbooks/reconcile-controller.yml:14. Its two --unit
arguments matched roles/reconcile_controller/defaults/main.yml:51–53.
The unit contains --apply. Leave it disabled during replacement.

Ran the following in isolated copies with fake gateway and systemd adapters:

```sh
python -m pytest tests/test_worker_watchdog.py -q --tb=short -W error -vv -k 'watchdog_units_match or draining_requires or partial_engine or invalid_stall or restart_limit or incomplete_admin'
```

The installed 21a50940 executor passed 19 and failed seven, excluding
the inventory render checked separately above. Controller 13a4a7a7 passed
20 and failed the same seven. Proposed a587bcf4 passed all 27 including
the inventory render (tests/test_worker_watchdog.py:517–534). All failures
were premature undrains on incomplete or invalid admin detail after a
zero stall reading (tests/test_worker_watchdog.py:766–785). The corrected
Gateway.ready at scripts/worker_watchdog.py:111 keeps the drain until
valid detail arrives. Failed-drain retry and single-alert checks passed
(tests/test_worker_watchdog.py:555–574). Replacement of the disabled
executor, live gateway stall evidence and independent review remain open.

### D064–D066 disabled executor replacement on 16 December

Prepared a dedicated f7f23e93 snapshot. The user-scoped Ansible render
matched the previous unit with only the revision and snapshot paths
substituted. systemd-analyze --user verify passed. All three reconciliation
checks returned inactive. The scoped Ansible deployment completed eight
tasks with one change and zero failures. After daemon reload, the installed
unit matched the render, systemd reported the new working directory and
the service remained disabled and inactive (playbooks/reconcile-controller.yml:14).

Using the checkout test environment from that installed working directory,
the preceding pytest selection with -p no:cacheprovider passed 27 cases
with 37 deselected, including all seven previous failures. The executor
was never started. Live stall readings and independent review remain open.

### D065 installed parser and live stall gauges on 16 December

At 09:17:34 UTC the f7f23e93 snapshot interpreter ran Gateway.stalled()
once and Gateway.ready(worker) for each configured local worker against
the authenticated T5820 TLS gateway (scripts/worker_watchdog.py:38–58,
90–94,111–122). Both b0-live-minicpm5-gpu0 and b0-live-strata-deep-worker
returned an explicit 0.0 stalled seconds, 0.0 running requests and
readiness true. The three GETs exercised the installed parser and live
admin response format. No drain, restart or readmission was attempted.
Fault handling remains supported by the isolated replay above. Independent
review remains open.

### D069 and D463–D468 incident and RCA replay on 16 December

In isolated archives of controller 13a4a7a7 and proposed 3d42651e, each
run passed 16 cases with 75 deselected, including the ASGI receiver.

```sh
python -m pytest tests/test_aiops.py -q --tb=short -W error -vv -k 'correlation or resolution or receiver or late_failure or same_labels or undated or rca_uses or rca_counts or delayed_trace or delayed_firing'
```

The receiver, resolution, legacy recurrence and delayed events used
temporary storage (tests/test_aiops.py:13–104,428–460,543–551,709–745).
The incident-host check used mocked SSH. The rotation fixture retained
50 traces but counted 50 forbidden responses and one timeout, excluding a
recovered provider failure. Counts expired at 3600 seconds and stayed
expired after clock rollback (tests/test_aiops.py:461–542).

The installed aiops-rca link resolved to scripts/aiops-rca. Controller
orchestrator_runtime/{aiops,failures}.py and orchestrator_gateway/{asgi,
asgi_limits}.py matched the previously verified gateway archive byte for
byte. These four files and the RCA script were unchanged in the proposed
revision. No live incidents were submitted. Independent review remains open.

### D469–D472 scheduled digest and status replay on 16 December

In separate archives with the same regression file, ran
`python -m pytest tests/test_gateway_ops.py -q --tb=short -W error -k 'digest or status'`.
Controller snapshot 13a4a7a7 passed 22 and failed three. It returned
success for missing status, explicit error and partial history responses
(tests/test_gateway_ops.py:208–218). Revision 39f90f4e passed all 25
selected cases with four deselected. The fixtures also exercised draining
with HTTP 200 and 503, old active incidents ahead of resolutions, retained
health during metrics failure and measured zero versus missing history
(tests/test_gateway_ops.py:102–205).

The loaded user service runs ~/.local/bin/aihost-status --digest as
specified in roles/observability/files/aihost-digest.service:9. That link
resolved to the checkout and matched the passing script byte for byte,
including scripts/aihost-status:40–43. The timer was active and the
07:00:02 UTC invocation exited zero. Failure paths were tested offline.
No unit change was required. Independent review remains open.

### Concurrent scrape test contract on 16 December

Fast gate 49738329752 reported a connection reset. The offline fixture
must accept all 20 loopback connections before dispatch, run ten inference
requests and ten scrapes concurrently without retries, read every response
and count exactly ten received inferences. Bound connection and barrier
waits. Keep production listener settings unchanged. A paused accept loop
with GatewayServer (orchestrator_gateway/server.py:625–627) inherited a
backlog of five and timed out on connection seven in a local probe.
That reproduces queue pressure without establishing the CI reset cause.

The preconnection regression timed out with the inherited backlog.
A test-only subclass now queues all clients before the accept loop.
A barrier releases the alternating request types together. Each response
must contain the expected reply or uptime gauge. The inference counter
is checked after all requests finish (tests/test_orchestrator_observability.py:520–577).
Scoped XERJ missed GatewayServer. Local inspection confirmed its inherited
queue setting. With TMPDIR=/dev/shm the file passed 25 tests. The focused
case also passed with default temporary storage and warnings as errors.
