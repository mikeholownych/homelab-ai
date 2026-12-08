# HRX Loom Qwen4 live gateway follow-up

**Evidence cut:** 2026-12-08 18:20 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. No Nexus Code or other client repository was inspected or changed.

## Current source and reconciliation authority

- Source checkout: `/home/mike/Projects/aihost`, branch `main`, HEAD and `origin/main` at evidence cut `55652e23df237e6f16cd23b9fe432b48c9696bb5`; worktree clean. Existing evidence files are ignored/private and were preserved.
- The pinned detached snapshot at `/home/mike/.local/share/aihost/reconcile/snapshot` is clean at the same full SHA. `aihost-reconcile.timer` owns `ai-5820-01`; `aihost-reconcile-ai-ms-s1-max-01.timer` owns MS1. Both timers are active. The snapshot lock was free before checks. Unit descriptions name snapshot `55652e23df23`.
- The reported 07:40 state is stale: its MS1 gateway-start failure has since been reconciled. The current release is the shared `c561f5456774de033541878d5b04bb0b9903b5b245571b35abee8e8ebad27c9b` artifact on both hosts. This is the exact desired digest in both inventory host-variable files and both release IDs. The host release IDs differ only by host prefix.
- The scheduled primary reconciliation ran 18:04:50–18:08:14 UTC from the pinned snapshot. The controller run record has exit 0; recap was 176 OK, 1 expected completion-stamp change, 0 failed, 0 unreachable. Both gateways remained on the intended artifact afterward. No hand edit or controller bypass occurred.

| Host | Full release ID | Artifact digest | ARTIFACT.json SHA-256 | Dependency lock SHA-256 | RELEASE_ID file SHA-256 | Environment SHA-256 | Unit SHA-256 | Inventory host-vars SHA-256 |
|---|---|---|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-c561f5456774de033541878d5b04bb0b9903b5b245571b35abee8e8ebad27c9b` | `c561f5456774de033541878d5b04bb0b9903b5b245571b35abee8e8ebad27c9b` | `816a6a640e68b6847ef0d57b91de8d10b6b0824a24e8b9ca3f00ac55cb2d41cf` | `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa` | `b02a85946d2d122534b4fcc7caf33887a1300b6a498add4e46bc243c20e1e64a` | `2e1893c77771f3bc93352f6d5a0f0360428f82b5907f3eaa2ef09194f575f3b0` | `04cbf439168804520e3b1bb0ef29e5d01501d8e8d8abc9479ee1e439daa94b63` | `a2b355afeac881ed741c3ad17226ac4427e942832c3e97b9ecc2ce68667e60c6` |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-c561f5456774de033541878d5b04bb0b9903b5b245571b35abee8e8ebad27c9b` | `c561f5456774de033541878d5b04bb0b9903b5b245571b35abee8e8ebad27c9b` | `816a6a640e68b6847ef0d57b91de8d10b6b0824a24e8b9ca3f00ac55cb2d41cf` | `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa` | `3dfc438426cc3ffd330ab7c2180402614ad978b0cf688bcf371a007da0fff91f` | `db2b010004352a1ac919384fd66272af621d2a725c06abe17b53db9596647b3b` | `6e4c15446b7b5e020ea81d57085a37f456b074c1a67a1819936c1c9ab2dc3ee1` | `141bdf4e25d1fbaabe821eb2092dcb648a7a1d306cb7f4eee10aa9d6cc0517f4` |

The content-addressed artifact digest was recomputed on mike-dev with `gateway-artifact.py` and matched inventory and live release IDs. The on-host verifier passed on both hosts. Host-specific environment, systemd unit and release-ID file hashes are expected to differ.

## Current live state and evidence

After the scheduled reconciliation and again after check-mode validation:

- 5820: strict health ready, 2/2 workers available, active=0, queued=0, gateway active with `NRestarts=0`.
- MS1: strict health ready, 1/1 Loom worker available, active=0, queued=0, gateway active with `NRestarts=0`.
- Both report semantic caching disabled and empty. No live cache hit behavior is claimed.
- MS1 recovery timer was active in the recovery observations. No cgroup OOM/high/max counters or kernel OOM messages were observed.

Current-release live probes:

| Host/path and UTC | Probe | Result |
|---|---|---|
| 5820 `engineering/lead`, vLLM worker `b0-live-vllm-worker1`, 18:14Z | One plain and one stream synthetic request, max 128 tokens | Both HTTP 200; one choice at index 0; `stop`; usage present; correct route; one `[DONE]`; no stream errors. Response traceparent headers were present for both requests. Private reasoning absent. |
| Both hosts, 17:59Z | Missing credential and existing under-scoped qualification identity | Both endpoints returned 401 with `WWW-Authenticate: Bearer realm="aihost-gateway"`; restricted identity returned 403. No credentials were created or rotated. |
| MS1 `engineering/qwen4-loom`, 17:59Z | `n=2` contract request | HTTP 422 `unsupported_feature`, `execution_status=not_dispatched`, `retryable=false`, no route. |
| MS1 Loom, 17:55Z | Explicit `reasoning_effort=none`, max 256 | HTTP 200, expected synthetic READY shape, `stop`, route `ms-s1-hrx-loom-qwen4`, no private reasoning. |
| MS1 Loom, 17:54Z | Earlier plain and stream smoke used `X-AIHost-Reasoning: off`, max 64 | HTTP 200 for both, one choice and usage, stream completed with one `[DONE]`; both ended `length` at 64 completion tokens and failed the READY semantic assertion. Response text was not retained. This is a real semantic-smoke failure, not a gateway availability failure. The later explicit `reasoning_effort=none` request passed, but because the control and token cap both differed, this does not isolate the cause. Do not claim the gateway header and provider reasoning-control paths are equivalent. |
| MS1 Loom, 18:16–18:20Z | Inert tool call, non-strict JSON Schema, `json_object`, parallel tools, image input | Each received HTTP 422 `capability_unsupported`, `not_dispatched`, `retryable=false`, no route. No tool was executed and no image was sent to a provider. The probe harness marked single-tool, structured and json-object cases `passed=false` because those branches only recognize positive provider output; the actual gateway outcome was the intended safe pre-dispatch rejection. Parallel-tool and image-rejection branches recognized the rejection as passing. |

The failed 17:54 semantic smoke was retained mode `0600`. A distinct explicit-reasoning probe then passed. A read-only recovery observer recorded three stable ready/idle samples at 17:56:30, 17:56:40 and 17:56:50 UTC, exact MS1 release `c561…`, one worker, active=0, queued=0, recovery timer active, and zero OOM counters. The 18:00 auth and `n=2` tests were followed by the routine 18:04 controller run; no further smoke was needed for recovery. The later recovery snapshot is `evidence/gateway-breakpoint/Q4MS1Smoke1754/recovery-observe.json`.

### Current load and operational evidence

- MS1 HRX Loom/Qwen4 sustained run `Q4MS1Sustain1649`, 16:49:09–17:19:22 UTC: 1,509/1,509 HTTP 200 over 1,813.2 seconds (30m13s), concurrency 4, 50 requests/minute, 754 non-stream and 755 stream requests, no truncation. p50/p95/p99 latency 1.207/2.032/2.082 seconds; TTFT p50/p95/p99 0.294/0.565/0.703 seconds. This is a measured profile, not an SLO.
- MS1 production admission batch `Q4MS1R1746`, concurrency 16: 12 HTTP 200 routed to Loom and 4 HTTP 503 `service_unavailable`, with no route/worker for rejected rows. Gateway remained ready and drained to zero. Metrics increased by 12 dispatches, matching the 12 successful requests; this supports (but does not independently prove from response body) pre-dispatch admission rejection for the four 503s. This is the first observed overload boundary. No additional MS1 load was sent after it. Same-host recovery and a known-good smoke passed; no OOM or worker loss occurred.
- 5820 current-release baseline at 18:14Z passed, but there is no current-`c561` sustained or breakpoint run. An earlier 5820 sustained record on a prior artifact ended after 899 HTTP 200 and one HTTP 503 at about 18 minutes; it is not current-release qualification and did not meet the 30-minute plateau.
- No live worker-loss, gateway termination, host reboot/failure, resource-exhaustion, rollback, or OOM test has been run. Such outcomes remain unqualified. Do not infer their behavior from fake-provider tests or recovery timers.

## Ansible, source tests and schema evidence

Commands/results:

- `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile.yml --check --diff --limit ai-5820-01,ai-ms-s1-max-01`: exit 0; 5820 `138 ok, 4 predicted changed, 158 skipped, 0 failed`; MS1 `90 ok, 4 predicted changed, 206 skipped, 0 failed`. The Strata CLI hash assertion passed. The four predicted changes per host are check-mode predictions; `reconcile-last.json` remained unchanged on both hosts, gateway main PIDs/restart counts and release IDs were unchanged, and both hosts remained healthy/idle. The predicted stamp diff contains `git_sha=unknown`, which did not reach either host.
- `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile.yml --syntax-check`: passed.
- `git diff --check`: passed; worktree clean before this report.
- The latest source-level canonical gateway quality run after the sustained-probe code correction was 319 passed. Focused sustained/breakpoint tests were 20 passed. The full repository suite after the code correction was 1,226 passed, 19 skipped, 136 subtests passed, 1 Starlette/httpx deprecation warning, 0 failures. No source code changed after those runs; this follow-up adds evidence/reporting only. `os_tuning_kernel_memory` passed in that full suite; the expectation is tied to the optional warning emitted by the OS tuning role and aggregated by validation, not an unexplained failure.
- Local schema/runtime checks pass for their covered cases, but they do not prove every live provider/schema combination below.

| Host / provider path | Text, streaming, finish, usage, n=1 | Tools / structured output | Other feature evidence | Current limitation |
|---|---|---|---|---|
| 5820 / vLLM `engineering/lead` | Current plain+stream baseline passes; `stop`, usage, one choice | Not freshly tested on `c561` | Current auth; traceparent response correlation; cache disabled | Sampling option matrix, tool modes, schema modes, image rejection, auto/default routes and Tempo receipt are not current-release complete. |
| 5820 / Strata `engineering/deep` | Not freshly tested on `c561` | Not freshly tested on `c561` | Worker healthy in current strict health | No current provider conformance beyond readiness. |
| MS1 / HRX Loom `engineering/qwen4-loom` | Explicit `reasoning_effort=none` plain passes. Generic two-mode smoke at max64 returned `length`; current stream with explicit body reasoning control remains unverified. | Tool, non-strict structured, json_object and parallel-tool requests are safely rejected before dispatch. | `n=2` and image input rejected before dispatch; auth passes; cache disabled. | Sampling fields/aliases, strict modes, default/auto selection, and current stream behavior with explicit reasoning control remain open. |

The active MS1 worker is `ms-s1-hrx-loom-qwen4`, model `Qwen/Qwen4-35B-A3B`, route `engineering/qwen4-loom`, loopback endpoint `127.0.0.1:18080`, model artifact digest `ed973b193da4e1d8755e3735b6fc92d0e1d9c8f7d30bd2bde442fbc0de5e7928`, context cap 32,768, and four declared text rows. The host has one built-in GPU and the Loom worker owns it exclusively. The [HRX Loom operating guide](https://rocm.github.io/hrx-system/loom/serving/workflows/operate-model-server/) distinguishes registration readiness from prepared-model readiness and documents that Loom itself does not provide remote auth/TLS; this deployment keeps Loom loopback-only behind the gateway.

## Gate matrix and remaining hypotheses

| Gate | Status | Reason |
|---|---|---|
| HMG-01 n=1 | **Partial** | Current 5820 plain+stream passes. MS1 one-choice response shape is present, but the generic 64-token request failed semantic completion; explicit reasoning-none plain passes, while equivalent stream evidence remains open. `n=2` is correctly rejected pre-dispatch on MS1. |
| HMG-02 authentication | **Pass for tested paths** | Current release 401 challenge and existing restricted-identity 403 both verified on both hosts. |
| HMG-03 least_busy | **Closed only for process-local contract** | Deterministic process-local active-slot utilization; not used by current production route. No fleet-balancing claim. |
| HMG-04 provider conformance | **Partial** | Current 5820 vLLM baseline and selected Loom behavior are verified. Other 5820 provider, current Loom stream with explicit reasoning control, option combinations and full schema claims remain open. Unsupported Loom capabilities are rejected before dispatch. |
| HMG-05 operational qualification | **Partial / open** | MS1 has a passing 30-minute concurrency-4 plateau and a measured overload boundary at 16 with recovery. 5820 has no current-artifact plateau. Worker/host failures, OOM, and rollback exercise remain untested. |
| HMG-06 schema parity | **Partial** | Local schema tests and current live auth, n=2, image, tool/structured rejection agree on tested cases. Full provider-by-feature and error-schema parity is not proven. |
| Independent severity/support review | **Open** | This report was not reviewed by a separate reviewer. |

Remaining Google hypotheses: heterogeneous provider pools and model/context identities are confirmed (the hosts are not interchangeable); the Qwen4 max64 semantic failure cannot be causally isolated between output budget and reasoning-control path; no transformation defect is established; long SSE heartbeat behavior is unknown; safe pre-dispatch 422 paths are current, while overload 503 body/header and dispatch certainty have only partial evidence; cache behavior is disabled live; traceparent headers are current on 5820 but full collector/log redaction review is not current for MS1 `c561`; least_busy is not fleet-wide.

## Supported envelope and verdict

**PARTIALLY SUPPORTED.** The exact `c561` artifact is committed, pushed and pinned in the clean controller snapshot; both hosts are healthy and release-parity is exact. Current evidence supports 5820 `engineering/lead` plain/stream baseline and a measured MS1 Loom/Qwen4 concurrency-4 sustained profile, with overload rejection first observed at a 16-request batch and recovery afterward. MS1 Qwen4 auth, `n=2`, image, tool and structured capability rejection are current. Broad provider/schema conformance, current 5820 load qualification, Loom stream under explicit reasoning control, disruptive operational guarantees, and independent review remain open. This evidence does not support a fleet-wide stability, OOM tolerance, high-availability, or rollback guarantee.

## Exact remaining actions and dependencies

1. Complete current-release MS1 Qwen4 stream verification with explicit `reasoning_effort=none` and a sufficient output cap; then recheck trace receipt/redaction at the configured collector. **Dependency:** one bounded diagnostic stream and read-only collector query.
2. Complete the live feature matrix for 5820 Strata and the retained vLLM features/options, plus Qwen4 sampling/default-route claims; update local probe assertions so a correct pre-dispatch rejection is represented as a passing unsupported-feature result for single tool/structured/json-object probes. **Dependency:** provider-specific bounded probes and regression coverage.
3. Run the 30-minute sustained and first-failure breakpoint procedure on current `c561` 5820 one host at a time; preserve first-failure stop and same-host recovery before any MS1 test. **Dependency:** a fresh idle baseline and next safe reconciliation window.
4. Perform scoped worker/gateway recovery and rollback qualification only within the established controller procedure; host reboot/OOM remains excluded until the recovery path is reviewed and the test is individually bounded. **Dependency:** documented rollback target and independently reviewed recovery plan.
5. Recheck MS1 after its scheduled 18:31 UTC reconciliation; current primary scheduled reconciliation at 18:04 passed. **Dependency:** completion of the MS1 timer-owned run.
6. Obtain a separate read-only review of this report, severity register, live matrix and final support envelope. **Dependency:** independent reviewer availability.

Until these items close, retain **PARTIALLY SUPPORTED**.

## Post-cut update: pushed snapshot and scheduled MS1 reconciliation

After the 18:20Z evidence cut above, the report was committed and pushed as `b368528688f3df5d838a9e896fd8ebb74b3cc880`. The runtime and dependency inputs were unchanged by that report-only commit. The documented controller handoff advanced the clean snapshot to the same full SHA; both controller unit descriptions name it, both timers remain active, and the dependency comparison was empty. The existing Ansible environment and built `vllm-top` binary were verified before skipping only the controller tool-bootstrap/build tasks.

Controller-owned reconciliation results from that pin:

- Primary 5820 run: 18:23:42–18:27:12 UTC, exit 0, `176 ok, 1 changed (completion stamp), 0 failed, 0 unreachable`.
- Scheduled MS1 run: 18:31:39–18:34:45 UTC, exit 0, `134 ok, 2 changed, 0 failed, 0 unreachable`. The Loom fetch task is explicitly marked changed whenever the hash-locked fetch command succeeds; the task verifies locked model sources and all expected package files. This is not evidence of a changed model revision.
- Both host reconciliation stamps now name `git_sha=b368528688f3df5d838a9e896fd8ebb74b3cc880` and `result=success`. Post-run strict health shows both on exact artifact `c561…`, gateways active with zero restarts, MS1 1/1 worker and 5820 2/2 workers, both idle. MS1 Loom `/readyz`, `/ready`, `/v1/status`, and `/v1/models` all report ready; status identifies the AMD Radeon 8060S device, Qwen4 model, and zero active/queued requests.

Additional MS1 current-release contract probes:

| Feature | Result |
|---|---|
| Strict tool calling | HTTP 422 `unsupported_feature`, `not_dispatched`, `retryable=false`; probe passed. |
| Strict JSON Schema | HTTP 422 `unsupported_feature`, `not_dispatched`, `retryable=false`; probe passed. |
| Default route with no explicit model | HTTP 200, one choice at index 0, `stop`, usage present; resolved model `engineering/qwen4-loom`, route `rule=default` to the Loom worker. |

These results close the current Qwen4 strict-mode and default-route checks. They do not resolve the generic 64-token semantic-smoke failure or prove stream behavior with explicit `reasoning_effort=none`.

The scheduled MS1 reconciliation item listed in the 18:20Z remaining-actions section is complete. The primary schedule and MS1 timer both now point at `b368528…`. The remaining live 5820 sustained/breakpoint qualification is deferred until after its next scheduled reconciliation at 19:04 UTC so the controlled run cannot overlap its controller owner.
