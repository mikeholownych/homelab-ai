# Gateway reconciliation, sustained-load and recovery follow-up

**Evidence cut:** 2026-12-08 02:36 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. No Nexus Code or other client repository was inspected or changed.

## Current source, desired state and release identity

- Repository: `/home/mike/Projects/aihost`, branch `main`; the clean pre-change `HEAD` and `origin/main` were `9892071f776087609fa9902343a074ca0a20ef2c`. The sustained-probe/sample playbooks, regression tests and this new report were committed and pushed as `376907454ad3386ecefe54de12c5e521e75d31a0`. The controller snapshot was advanced to that exact SHA and is clean. This report revision is documentation-only; its pushed SHA and resulting controller pin are recorded in the terminal completion result.
- The authoritative unattended desired state is the detached committed snapshot at `/home/mike/.local/share/aihost/reconcile/snapshot`. `aihost-reconcile.timer` owns `ai-5820-01`; `aihost-reconcile-ai-ms-s1-max-01.timer` owns `ai-ms-s1-max-01`. Both timers remain enabled. The exact handoff is documented in `docs/operations/reconciliation-reloads.md`; no host was hand-edited and no timer was disabled.
- Before the handoff, the controller snapshot was clean at `9892071f776087609fa9902343a074ca0a20ef2c`. Its primary scheduled run completed 2026-12-08 02:03:17–02:06:35 UTC with exit 0, `176 ok, 1 changed (completion stamp), 0 failed, 0 unreachable`, and recorded `git_sha=9892071…`, `result=success`, `source=controller`.
- Full artifact digest on both hosts: `a62ff60c0720676c4a8d9b58f38da77fac332946361d9bc655607ada88290794`. Manifest: `41ca423ca68bbe31aa0e1b3f80b30a64d6790df5045fd2a9da74100eef93c9bb`. Dependency lock: `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa`.

| Host | Full release ID | Release-ID file SHA-256 | Environment SHA-256 | Systemd unit SHA-256 | Host-variable file SHA-256 |
|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-a62ff60c0720676c4a8d9b58f38da77fac332946361d9bc655607ada88290794` | `5d7b206dbebf5dcb0b4ea2312c8706fd9649a95142481cf50344e63300c52f39` | `2d9b1f4022b0ae40bf853c3348fd5df71b7fc9df3af42a4ef53f876d61c5855a` | `6406a63960aee0e6bd1fd7400ba0c7fe3271b6b5b052f9bbe54535730e10f647` | `5c6b02b034fcb7c2541dac3099cc5c84f2d0dc6a22bfc23cc48cecefe119942a` |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-a62ff60c0720676c4a8d9b58f38da77fac332946361d9bc655607ada88290794` | `ddcb4b3e175ee1f4cb5be773620a1dc296e86543801ee7a8370b5a88b2b6b94c` | `aef55a8e697f0410cca01b02e45dffe4e176df03452b80a672d61bb1aac2143a` | `a8b9079ea48db686d0e5666a141610d76938eacb4fea4d8b79a84c105e93f8cf` | `fbc8961a1fb06716c3dbcdb1f314283d54f6a40cd76ef9a2c95c0d3535ed19ba` |

Both hosts' release IDs encode the same complete artifact digest. Their host-specific environment, unit, release-ID and inventory hashes are expected to differ. Common manifest and dependency-lock hashes match. The controller handoff changes the pinned repository revision; it does not change the gateway artifact or host configuration hashes.

### Drift explanation and handoff

Reconciliation intentionally restores the state in its committed snapshot. The earlier return to artifact `7ebc19e` was expected: the then-pinned `c6269c…` checkout declared that artifact. This was stale desired state, not a host identity mismatch. A manual host deployment cannot establish durable desired state.

The handoff used the documented order: wait for both reconciliation services and the snapshot lock to be idle; verify the pushed commit, desired artifact/manifest/host variables and unchanged dependency inputs; update the snapshot with `playbooks/reconcile-controller.yml`, skipping only the already verified `controller_tools_bootstrap` and `controller_vllm_top_build` tasks; verify clean snapshot HEAD and timer/unit ownership; then run the controller-owned primary reconciliation and verify it before MS-S1. The 02:03 primary reconciliation above completed before the handoff. The post-handoff primary and MS-S1 runs and scheduled preservation checks are recorded in the completion result and are prerequisites for closing release parity.

The two-host reconciliation `--check --diff` completed from mike-dev with exit 0: 5820 `138 ok/3 predicted changed/89 skipped`; MS1 `93 ok/3 predicted changed/134 skipped`; no failures or unreachable hosts. `strata_worker : Verify the pinned Strata CLI hash` and `Assert the CLI hash` both passed. Check mode displayed an `unknown` Git SHA only in its simulated stamp diff; a subsequent read-only check confirmed the real host stamps remained unchanged at `9892071…` (`02:06:33Z` on 5820; `01:32:17Z` on MS1). No change was applied by check mode.

### Controller handoff, deployment and scheduled preservation

The handoff followed `docs/operations/reconciliation-reloads.md`. Before updating the snapshot, both reconciliation services were inactive, no `run-ansible-snapshot` process was running, and the snapshot lock was idle. Dependency inputs did not change between `9892071…` and `3769074…`; the controller's existing Ansible 2.21.3 and built `vllm-top` 1.1.1 were verified. The controller snapshot playbook completed with `18 ok, 6 changed, 0 failed`, skipped only `controller_tools_bootstrap,controller_vllm_top_build`, and left a clean detached snapshot at the pushed SHA. Both timers remained active and both units pointed at the snapshot.

| Controller run | UTC interval | Result and host stamp |
|---|---|---|
| Controller-owned 5820 run | 02:22:17–02:25:32 | Exit 0; `176 ok, 1 changed (completion stamp), 0 failed/unreachable`; stamp `git_sha=376907454ad3386ecefe54de12c5e521e75d31a0`, success at 02:25:30Z. |
| Controller-owned MS1 run | 02:26:11–02:28:14 | Exit 0; `124 ok, 1 changed (completion stamp), 0 failed/unreachable`; stamp `git_sha=376907454ad3386ecefe54de12c5e521e75d31a0`, success at 02:28:13Z. |
| Subsequent scheduled MS1 run | 02:33:45–02:35:46 | Exit 0; `124 ok, 1 changed (completion stamp), 0 failed/unreachable`; same pinned SHA and artifact preserved. |

Read-only snapshots after the controller-owned runs: 5820 at 02:25:59Z and MS1 at 02:28:44Z both showed exact a62 artifact verification, matching common manifest and dependency-lock digests, the per-host hashes in the table above, expected worker counts (3/2), ready gateways, active=0, queued=0, recovery timer active, and zero OOM counters. The scheduled MS1 stamp again recorded the exact pin and success.

Final level-1 low-rate smoke `gateway_breakpoint_probe.yml` ran one host at a time. 5820 (`20261208T0229PIN5820`, 02:29:01.686–02:29:01.917Z) and MS1 (`20261208T0229PINMS1`, 02:29:26.622–02:29:27.004Z) each returned one HTTP 200, one choice index 0, finish `stop`, exactly one `[DONE]`, expected worker and no fallback. Both post-smoke snapshots show ready/idle and exact a62/config hashes; private evidence files are mode 0600.

## Current live load and recovery evidence

Runs used synthetic prompts, cache bypass, eight-way concurrency, mixed plain/stream requests and a 128-token cap. Evidence records metadata and resource samples, not prompts, completions, credentials or tool arguments. Hosts were tested sequentially. The next host was not load-tested until recovery and a passing smoke were recorded on the prior host.

| Host / run | Load and observed boundary | Failure capture and recovery |
|---|---|---|
| MS1 `20261208T0041MS1SOAK` | Planned 30 minutes at concurrency 8; stopped after 789.082 seconds when ROCm edge temperature reached the configured 90°C abort. 355/355 requests HTTP 200 (177 stream, 178 plain); 157,676 prompt and 21,747 completion tokens; 0.4499 goodput rps; p50/p95/p99 latency 17.727/18.855/19.015s; TTFT 15.484/16.509/16.515s. This is not a passed plateau. | GPU cooled to 42°C and host was ready with 2 workers, active=0, queued=0 by 00:54:22Z (about 27s after abort); later 36°C. No OOM. The in-playbook observer kept sampling after the client summary, delaying formal recovery accounting to 555.327s. A known-good smoke passed; final snapshot at 01:45:26Z showed a62, ready, idle, 2 workers, recovery timer active, OOM counters zero. |
| 5820 ramp `20261208T0106P5820RAMP` | Concurrency 1, 2, 4, and 8 each passed. Each response was HTTP 200, one choice index 0, finish `stop`, exactly one `[DONE]`, expected `b0-live-vllm-worker1` route, no fallback. | Ready with 3 workers and idle queues after each batch; peak observed GPU temperature 44°C; no OOM. |
| 5820 sustained `20261208T0111P5820SOAK` | Planned 30 minutes at concurrency 8; stopped at 1,092.049 seconds (18m12s), after first HTTP 503 at sequence 898. 900 requests total: 899 HTTP 200, one 503, then one in-flight 200 with invalid/incomplete response contract. 450 stream/450 plain; 399,492 prompt and 63,605 completion tokens; goodput 0.8223 rps; p50/p95/p99 latency 2.947/7.052/14.447s; TTFT 0.392/4.421/12.004s. | Gateway health observation failed after the 503. `aihost-vllm-worker1.service` failed with exit-code at 01:27:45Z and restarted at 01:27:56Z; logs show model compilation resumed. GPU peaked at 70°C; no OOM/kernel events; available host memory stayed 43–51 GiB. Independent recovery observer recorded three stable ready/idle samples at 01:32:59, 01:33:10 and 01:33:21Z: 338.372s from first failure. A known-good smoke passed at 01:35:32Z; final state ready with 3 workers, idle, OOM=0, recovery timer active, artifact a62. |

The 5820 sustained failure demonstrates an actual worker restart and recovery; it does not establish a passing 30-minute plateau or explain the triggering 503. The one worker restart was observed in the test window; the service's cumulative `NRestarts=13` predates this run and cannot be attributed solely to it. No OOM occurred. No additional requests were generated after the first terminal failure and in-flight requests settled. The earlier 16/32/64 ramp ended at 64 with 429 admission responses; that measures gateway admission, not worker capacity. The latest sustained harness change makes ROCm/XPU temperature normalization and the configured 90°C stop explicit, and exits sampling as soon as the client writes its terminal summary; those corrections are local source until the committed controller handoff completes.

## Provider, schema and support gates

The live feature results below are bounded synthetic evidence on the a62 artifact. They establish response shape/capability for these paths only. The API contract is OpenAPI `2026-12-06.v1` and `docs/superpowers/specs/2026-12-06-gateway-provider-contract.md`.

| Host / provider path | Text, stream, finish, usage, n=1 | Inert tools / parallel | Structured output | Other tested capabilities and limits |
|---|---|---|---|---|
| 5820 `engineering/lead` / vLLM | Pass; one choice, `stop`, usage on bounded plain/stream probes. | Valid tool structure; generated calls not executed. | JSON Schema and `json_object` pass. | `max_completion_tokens`, `top_p`, penalties, `stop`, `seed`, reasoning `none`; default, `interactive`, `auto` route probes. |
| 5820 `engineering/lead-reasoning` / vLLM | Pass for bounded probes. | Valid, including parallel. | JSON Schema and `json_object` pass. | Token cap, `top_p`, penalties, reasoning `none`; no general reasoning-length claim. |
| 5820 `engineering/deep` / Strata | Pass for bounded probes. | Tool and parallel tool pass at 512-token cap; earlier 128-token attempt ended `length`. | JSON Schema and `json_object` pass. | Token cap, `top_p`, penalties; only tested call shape is covered. |
| 5820 `engineering/interactive-rocm` / remote MS1 HIP llama.cpp | Bounded text/stream/finish/usage pass. | First max-128 tool probe ended `length`; a distinct max-512 inert tool probe returned a valid call. | Structured-output probe passes. | Image rejected before dispatch; evidence is for this remote path only. |
| MS1 `engineering/interactive-rocm` / HIP llama.cpp | Fresh bounded plain/stream pass; finish and usage present. | Valid tool shape, including parallel. | JSON Schema and `json_object` pass. | Representative token cap, `top_p`, penalties, `stop`, `seed`, reasoning `none`; default route; image rejected before dispatch. |
| MS1 `engineering/interactive-moe` / Vulkan llama.cpp | Bounded plain/stream probe passes after correcting the review harness's overstrict exact-`READY` assertion. | Valid tool shape, including parallel. | JSON Schema and `json_object` pass. | Representative token cap, `top_p`, penalties, `stop`, `seed`, reasoning `none`; image rejected before dispatch. No semantic-quality claim. |

Cross-cutting status: `n>1` returns HTTP 422 `unsupported_feature`, `not_dispatched`, with no route on both hosts; image input is rejected as unsupported before dispatch; stream `include_usage=true` is proven on 5820 lead and MS1 HIP. Usage omission/provider `include_usage=false`, every retained OpenAPI operation and option on every provider, complete default/auto route matrix, and live 503/429 body/header/dispatch parity remain unverified. Strict tool/JSON modes reject before dispatch. Semantic cache is disabled live; only local bypass behavior is claimed. Targeted traceparent correlation reached Tempo on both hosts after deployment, with no prompt, generated content, tool arguments or credentials found in the examined spans. This is not a complete audit of all log/trace sinks.

The `Invalid API Key` lines supplied from MS1 remain in retained syslog as historical entries; a direct query of 2026-12-07 05:13:45–05:14:03Z returned the supplied Vulkan worker and `podman` records. A fresh filtered query since the 00:39:33Z baseline returned `-- No entries --`. The earlier numeric `wc -l` check was invalid because it counted that no-entry notice as one line. The current local `aihost-metrics` writer reads `/proc` and sysfs, Grafana Alloy scrapes node exporter and local textfile metrics, and the vLLM scrape is disabled. These checks do not identify the source of the historical rejected requests, so the observability-client idea remains unconfirmed. No credentials were changed. If entries recur, capture the caller process and request path while the burst is active.

| Gate | Status | Evidence boundary |
|---|---|---|
| HMG-01 n=1 | PASS for tested contract | Plain/stream and one-choice shape pass; n>1 is rejected before dispatch on both. |
| HMG-02 authentication | PASS for tested paths | Missing credential gives 401 with Bearer challenge; existing under-scoped identity gives 403 separately on both. No credential change. |
| HMG-03 least_busy | PASS for process-local contract only | Active-slot utilization is process-local and unused by production routes. One gateway process per host sees local state; no fleet-wide balancing claim. |
| HMG-04 provider conformance | PARTIAL | Six named provider paths have bounded text/stream and selected tool/structured evidence. Option combinations and usage omission are open. |
| HMG-05 operational qualification | PARTIAL / OPEN | 5820 failed its 30-minute sustained run and recovered after a real worker restart; MS1 stopped at a temperature guardrail. Host failure, OOM/resource exhaustion and rollback exercise remain untested. |
| HMG-06 schema parity | PARTIAL | Local schema/route checks and selected live 401/403/422/positive paths agree; not every operation/error/feature/provider pair was live-tested. |
| High/Critical findings | OPEN | An independent review of the severity register and retained support envelope has not been completed. |

### Remaining Google hypotheses

1. One host or homogeneous worker pool serves every route: refuted; there are two front doors and distinct vLLM, Strata, HIP and Vulkan routes.
2. Model/context identities are uniform across the fleet: refuted by observed host/provider/model differences.
3. Small output caps explain reasoning truncation: partly supported by bounded token-cap probes; no general reasoning-length boundary established.
4. Gateway transformations corrupt choices/tools/finish/usage/structured output: partly refuted on the six tested paths; untested combinations remain.
5. Long SSE silence requires heartbeats: unknown; only bounded short streams were exercised.
6. Errors do not identify dispatch state: n>1 pre-dispatch is confirmed; live 503/429 dispatch certainty remains unknown.
7. Semantic cache can replay stale tool/action results: no live cache behavior claimed because semantic cache is disabled; local bypass tests pass.
8. Trace correlation/redaction is incomplete: targeted current trace IDs reached Tempo with no sensitive content in inspected spans; full sink audit remains open.
9. Heterogeneous workers are interchangeable or fleet-balanced: unsupported; `least_busy` is process-local and not used by production routes.

## Operational boundary and rollback

Safe live checks completed include readiness, plain/stream smoke, tested auth, route evidence, trace correlation, resource observation under bounded traffic, and review of recovery/controller rollback mechanisms. Deterministic local fakes cover queue-full, breaker-open, timeout, ambiguous dispatch, mid-stream drop, cancellation, malformed output, unavailable worker and retry suppression. They do not prove live fault tolerance. Disruptive properties still untested: worker loss on demand (the observed load-related restart is not a controlled failure test), gateway restart/loss, host failure/reboot, OOM or resource exhaustion, sustained capacity beyond the bounded runs, and exercising a committed production rollback. The prior verified artifact rollback target is `af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`; it was not activated in this qualification.

## Commands and results

- `.venv/bin/pytest -q tests/test_gateway_sustained_probe.py`: **12 passed** after adding tests for ROCm temperature normalization, 90°C abort, summary-driven loop exit, fail-closed missing health, and consistency with `benchmarking_abort_temperature_c`.
- `sh scripts/check-gateway-quality`: **319 passed**.
- `.venv/bin/pytest -q`: **1,199 passed, 19 skipped, 136 subtests passed, 1 warning, 0 failures**, 906.29 seconds. The warning is the existing Starlette/httpx TestClient deprecation in `tests/test_enterprise_phase4.py:17`.
- `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_sustained_probe.yml --syntax-check`: passed.
- `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile.yml --syntax-check`: passed.
- `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile.yml --check --diff --limit ai-5820-01,ai-ms-s1-max-01`: exit 0, recap above; Strata pinned CLI hash and assert passed. The three predicted changes per host include content/dependency and completion-stamp check-mode predictions; the operation did not change either host's real stamp, which remained at `9892071…`.
- `git diff --check`: passed before final commit.
- The corrected `os_tuning_kernel_memory` expectation is consistent with `roles/os_tuning/tasks/emit_checks.yml:53`, `roles/validation/files/aggregate_validation.py:40`, and `tests/test_data_contracts.py:302-303`; the optional warning is emitted and aggregated as specified. The full post-correction suite passed, so no current product defect is evidenced.
- No dependency was installed or upgraded. The changed sustained-probe threshold matches `roles/benchmarking/defaults/main.yml` (90°C); no unrelated network, TLS, credential, model, or host settings were changed.

## Supported envelope and verdict

**PARTIALLY SUPPORTED.** Evidence supports the tested authenticated TLS Chat Completions `n=1` shapes, named bounded provider paths/features, cache-bypassed requests, process-local routing boundary, and the measured recovery after one 5820 worker restart. It does not support a 30-minute plateau on either host in this latest qualification, complete schema/provider parity, general capacity/SLO, OOM/host-failure tolerance, production rollback, fleet balancing, or untested error-certainty claims. These exclusions still need independent acceptance against the gateway's intended purpose.

## Exact remaining actions and dependencies

1. **Complete release parity:** let the pushed commit become the snapshot's exact pinned HEAD; verify controller unit/timer ownership, then run 5820 and MS1 controller services sequentially and confirm both host stamps and exact artifact/config hashes. Observe one later scheduled run for each host. Dependency: idle services/locks at handoff and successful controller-owned Ansible runs.
2. **Finish MS1 sustained qualification:** fix and deploy the temperature/sampling harness correction through the pushed pinned snapshot, then rerun the bounded 30-minute plateau only after a cool, idle baseline; stop on the first guardrail or failure and complete same-host evidence/recovery/smoke before any other load. Dependency: controller-pinned harness and healthy baseline.
3. **Diagnose 5820 sustained 503/worker restart:** inspect correlated gateway/upstream/worker evidence and fix any confirmed defect before another sustained run. Do not repeat the run without a specific diagnostic question. Dependency: redacted request-correlated evidence sufficient to identify the failing layer.
4. **Close HMG-04/HMG-06:** test every retained OpenAPI feature/operation across each claimed host/provider route, including `include_usage=false`, provider usage omission, remaining option/default routes, live 503/429 response and dispatch parity; otherwise document an evidence-based narrower contract with regression tests and independent review. Dependency: bounded per-route provider probes and schema/runtime review.
5. **Close HMG-05 only for accepted guarantees:** conduct remaining one-host-at-a-time gateway/worker/host/rollback tests if those guarantees remain in scope, preserving evidence and recovering each host before the next; otherwise obtain independent approval for explicit exclusions. Dependency: verified recovery access and accepted operational envelope.
6. **Independent closure:** review final diff, provider matrix, full-suite result, controller pin, scheduled preservation runs, exact live host hashes, and severity register. Dependency: completed release parity and evidence above.
