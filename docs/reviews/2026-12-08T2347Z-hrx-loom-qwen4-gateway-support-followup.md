# HRX Loom Qwen4 gateway support follow-up

**Evidence cut:** 2026-12-08 23:47 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. No Nexus Code or other client repository was inspected or changed.

## Repository, release authority, and worktree

- Checkout: `/home/mike/Projects/aihost`, branch `main`, `HEAD = origin/main = 25c1c01c458aa98b8605bcc3694332cca14fb077` at the evidence cut. The checkout was clean before this report was added. Previous user files were preserved; no reset, clean, stash, or revert was used. Private runtime evidence remains under ignored `evidence/` paths.
- The runtime-source commit `25c1c01c458aa98b8605bcc3694332cca14fb077` is committed and pushed. It is the controller's full-SHA snapshot pin. The clean detached snapshot at `/home/mike/.local/share/aihost/reconcile/snapshot` resolved to this exact commit. Both host timers are enabled and target their own host through `scripts/run-ansible-snapshot`; no other deployment owner was found in the controller units inspected.
- A scheduled 5820 reconciliation at 22:01 UTC failed before host work with exit 73, `reconciliation/candidate lock is busy`, while the live MS-S1 qualification playbook owned the candidate lock. It did not modify 5820. After that playbook's recovery completed and the lock released, the normal systemd controller service was started at 23:19:39 and completed successfully at 23:23:08 against the same `25c1c01c` pin. The 23:33:58 scheduled MS-S1 run completed successfully at 23:37:07 against that pin. The 23:03 primary timer failure was therefore recovered through the controller-owned systemd entry point; no competing Ansible deployment was run.
- The controller snapshot lock is `/home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock`. Controller handoff remains through `playbooks/reconcile-controller.yml` and the existing lock, with the complete 40-character pushed SHA. Manual host edits and timer disabling were not used.
- Both scheduled/controller runs and the subsequent check-mode preserve the reviewed artifact. On-host reconciliation stamps report `result=success`, `source=controller`, and `git_sha=25c1c01c458aa98b8605bcc3694332cca14fb077` (5820 23:23:06Z; MS-S1 23:37:05Z). The check-mode's proposed `git_sha=unknown` stamp was not applied.

## Exact deployed release at 23:46:09 UTC

Both live hosts are on gateway artifact `c296c22ddcc87275dc256e654a1d0ab24d1e45fcc706fe319a78ac55c217d530`. The artifact verifier passed on both. Shared manifest SHA-256 is `fecb5be16c18533e8fef61151a23a26bf4cfd50c728fc4263f5595e0728aab9e`; shared dependency-lock SHA-256 is `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa`.

| Host | Full release ID | Environment SHA-256 | systemd unit SHA-256 | RELEASE_ID file SHA-256 | Health at 23:46:09Z |
|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-c296c22ddcc87275dc256e654a1d0ab24d1e45fcc706fe319a78ac55c217d530` | `f047034ef45d2fd3a037067355b389bce9141e876676bbf3e99369ad040a552f` | `255742454add74a975b21fe6ef4e2f15dc010c10db0b073505cfbd86d51ba138` | `08b85f37ef98ee76b81390aa8b9100d54181ca79bb425d4511177d15aea7e042` | ready, 2/2 workers, active=0, queued=0 |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-c296c22ddcc87275dc256e654a1d0ab24d1e45fcc706fe319a78ac55c217d530` | `7ec4b42bd2a70651b7698f104a1900c7cafa88745ca270c3ab4834e8a0a42b4d` | `0c4547683f56b106d4c8d02f4f80d74489708b5f3464af2682807a56f20d45e0` | `0a583d372ccdaca9c5c7e1527a464184d68eb6704ec2e09afee1213671721b40` | ready, 1/1 worker, active=0, queued=0 |

The recovery timer was active on both hosts; the gateway cgroup OOM counters were zero. Gateway PIDs were unchanged across the final full Ansible check-mode (`363700` on 5820, `1907597` on MS-S1). The only intended configuration difference is host-specific environment, unit, and release-ID content; both are derived from the same reviewed artifact and inventory pin.

## Current-release live API evidence

The evidence below is from `c296…`, not the earlier `c561…`, `f414…`, `af703…`, or `7ebc…` releases.

| Host/provider/model | Current live result | Boundary |
|---|---|---|
| 5820 / vLLM / `engineering/lead` | One bounded non-stream and one stream request returned HTTP 200, one choice at index 0, `finish_reason=stop`, usage present, expected route, and no private-reasoning field. A 30-minute workload did not complete; see operational evidence below. | Current baseline behavior only; plateau stability failed before 30 minutes. |
| MS-S1 / HRX Loom / `engineering/qwen4-loom` (`Qwen/Qwen4-35B-A3B`) | Bounded plain and stream probes at 128 tokens returned HTTP 200 and `stop`. The earlier 64-token pair returned `length`; the response content was not retained. The live probe stores only hashes/metadata. | 128-token synthetic prompts completed. The 64-token result is a real output-budget limitation for that prompt, not proof of a gateway transform defect. |
| MS-S1 / HRX Loom / inert tool request | HTTP 422 `capability_unsupported`, `execution_status=not_dispatched`, `retryable=false`, no route. No generated call was executed. | Tool calling is not supported on this provider/model path. |
| MS-S1 / HRX Loom / structured-output request | HTTP 422 `capability_unsupported`, `execution_status=not_dispatched`, `retryable=false`, no route; JSON response-shape validation therefore did not pass. | Structured output is not supported on this provider/model path. |
| Both hosts / `n=2` | HTTP 422 `unsupported_feature`, `execution_status=not_dispatched`, `retryable=false`, no route on each current endpoint. | The gateway's one-choice contract is enforced before provider dispatch. |
| Both hosts / authentication | Missing credential returned HTTP 401 with `WWW-Authenticate: Bearer realm="aihost-gateway"`. Existing under-scoped qualification identity returned HTTP 403. | Existing identity only; no credential was created or rotated. |

Current evidence files are in `evidence/gateway-support-probe/20261208T2152Q4/`, `20261208T2153Q4/`, `20261208T2155AUTH/`, `20261208T2156N2/`, and `20261208T2157N2/`. One first attempt to combine n=2 probes used the 5820 model alias for MS-S1; its inventory assertion rejected the request before dispatch. The corrected MS-S1-specific probe passed.

### HMG-04/HMG-06 finite feature matrix

| Host / provider path | Feature claimed or assessed | Capability/local evidence | Current live result | Status/limitation |
|---|---|---|---|---|
| 5820 / vLLM `engineering/lead` | Ordinary text, stream, n=1 choice, finish reason, usage | Gateway quality tests and current route contract tests | Plain+stream both 200; one choice; `stop`; usage present | PASS for this baseline only. |
| 5820 / Strata `engineering/deep` | Ordinary text, stream, finish, usage, tools, structured output | Worker and local route/capability validation exist | No current-release provider probe | Open; do not infer conformance from readiness. |
| MS-S1 / HRX Loom `engineering/qwen4-loom` | Ordinary text, streaming, finish, usage, n=1 | HRX Loom route and local contract tests | Plain+stream 128-token probes pass; sustained profile has 755 plain and 754 stream successes, all `stop`; one choice/usage reported by probes | PASS for tested requests only. |
| MS-S1 / HRX Loom | n>1 | Local n=1 contract test | HTTP 422, `not_dispatched` | PASS for rejection contract. |
| MS-S1 / HRX Loom | Tool call serialization / tool finish metadata | Inert tool-schema live probe; local route/capability tests | HTTP 422 capability rejection before dispatch | Explicitly unsupported; no tool executed. Does not prove tool serialization. |
| MS-S1 / HRX Loom | JSON object / JSON Schema structured output | Local schema tests; live structured probe | HTTP 422 capability rejection before dispatch | Explicitly unsupported; no structured output is claimed for this path. |
| Both hosts | 401 challenge and restricted-identity 403 | Auth middleware/schema tests | 401+challenge and 403 on both | PASS for these authentication cases. |
| Both hosts | Parallel tools, strict/non-strict JSON modes, reasoning-control variants, token-limit aliases, temperature/top-p/seed/stop/penalties, image rejection, default/auto routing, stream usage options, unsupported-field schemas | Local schema/capability tests cover subsets | Not all combinations probed on `c296` | Open; no cross-provider feature-parity claim. |

The latest schema and source tests do not establish every live provider/model feature. The completed table is deliberately limited to the current probes; older `c561` provider results are not carried forward as current evidence. Cache is disabled live on both hosts, so no live cache behavior is claimed. The configured process-local utilization metric is not used for production route selection and is not fleet-wide balancing.

The earlier interactive-model READY mismatch remains **causally unresolved**. On current MS-S1 evidence, a 64-token reasoning-off request ended with `length`, while a distinct 128-token `reasoning_effort=none` probe completed with `stop`. Because both the control field and budget changed, this does not isolate the cause. The gateway does not currently provide safe adapter-boundary raw capture; no claim is made about provider serialization versus gateway transformation. A one-time redacted boundary diagnostic is still needed before assigning cause.

## Current-artifact sustained load, first failure, and recovery

Testing was one host at a time with the other host held ready. Workload was synthetic, mixed streaming and non-streaming, 128-token cap, and the existing scoped qualification identity. No tool was executed. The observer stopped the workload at the first terminal condition and recorded resource samples. The applied guard was 90°C GPU temperature; no OOM or host-level outage was induced.

### 5820 / vLLM `engineering/lead`

- Run: `evidence/gateway-breakpoint/20261208T2208Z5820C296/`.
- Started 22:06:41Z, concurrency 8, offered 0.8333 requests/sec (50/minute), max 128 tokens. At 22:27:25Z the client stopped with `failure_class=blocked`: 1,035 HTTP 200 and 2 HTTP 503, 519 non-streaming and 518 streaming requests, 1,037 requests total, 20:44 observed duration, 0.8317 successful requests/sec, 59.542 completion tokens/sec, no truncation. TTFT p50/p95/p99 was 0.405/1.067/1.076s; latency p50/p95/p99 was 3.079/3.310/3.332s.
- The observer's strict-health request returned `HTTPError` after the first service-level failure; its snapshot showed the gateway systemd process still active, `/metrics` HTTP 200, recovery timer active, and zero OOM/cgroup OOM counters. The exact strict-health HTTP status was not retained. This is a failure before the planned 30-minute plateau completed; 8-way/50-rpm is not qualified as a stable 30-minute envelope on 5820.
- Subsequent observer samples first showed strict health ready again at 22:32:23Z. The playbook then recorded three stable ready/idle samples, a successful known-good plain+stream smoke, final 2/2 workers, active=0/queued=0, exact `c296…`, and zero OOM. The playbook's recovery measurement was 785.7 seconds from client stop because the recovery observer ran only after the bounded sample loop completed; readiness was already restored in earlier samples. The post-recovery smoke passed. No further 5820 load was sent.
- The observer loop continued read-only sampling after the client had already stopped because the loop-level condition was evaluated before the included task loop. This did not generate further model traffic, but delayed the formal recovery observer. Fix the sampling-loop stop condition before using this harness for another long run.

### MS-S1 / HRX Loom Qwen4

- Sustained run: `evidence/gateway-breakpoint/20261208T2242ZMS1C296/`. Started 22:41:14Z; completed 23:11:27Z after 1,813.2 seconds at concurrency 4 and 50 requests/minute. 1,509/1,509 requests returned HTTP 200: 755 non-streaming, 754 streaming, no truncation; 0.8322 requests/sec and 75.4553 completion tokens/sec. TTFT p50/p95/p99 was 0.294/0.568/0.704s; latency p50/p95/p99 was 1.211/2.073/2.084s. Worker stayed ready; no OOM; observed GPU temperature stayed below the 90°C abort guard. Recovery observer and post-plateau smoke passed (200/200) with 1/1 worker and zero active/queued work.
- Production admission ramp: `evidence/gateway-breakpoint/20261208T2338MS1C296/`. Concurrency 1, 2, 4 and 8 batches passed (1/1, 2/2, 4/4, 8/8). At 16, 12 requests returned valid HTTP 200 and 4 returned HTTP 503 `service_unavailable`, each with no route/worker. The first failure was treated as the boundary; no higher level was attempted. Incident capture at 23:39:38Z found gateway/worker ready, recovery timer active, zero OOM, and no OOM kernel messages. Three stable recovery samples passed; recovery measured 55.9 seconds; the two-request smoke returned 200/200; final state was exact `c296…`, 1/1 worker, idle, recovery timer active, zero OOM.

The 5820 and MS-S1 results are different and are not interchangeable. The MS-S1 result characterizes this Qwen4/HRX Loom profile; it does not establish 5820 provider behavior or host-failure tolerance.

## Ansible, tests, check-mode, and release validation

Commands and results:

- `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile.yml --syntax-check`: PASS.
- `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile-controller.yml --syntax-check`: PASS.
- `flock --wait 30 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile.yml --check --diff --limit ai-5820-01,ai-ms-s1-max-01`: exit 0. Recap: 5820 `ok=138 changed=4 failed=0 skipped=158`; MS-S1 `ok=90 changed=4 failed=0 skipped=206`. The Strata CLI hash assertion passed. Four changes per host are check-mode predictions, including generated release content and the completion stamp; no write/restart occurred. Post-check snapshots retained exact artifact/config hashes and PIDs; reconciliation stamps retained their controller SHA. The check-mode stamp's `git_sha=unknown` was only a predicted diff.
- Focused vllm-top console check-mode after the hostvar change: PASS, `ok=8 changed=3 failed=0`; the proposed TOML has exactly one gateway entry and no direct Loom duplicate. Final live `vllm-top --once` on MS-S1 displayed one `hrx_loom` gateway row for `Qwen/Qwen4-35B-A3B`, live GPU telemetry, and current engine statistics. Missing Loom metrics remain unknown rather than fabricated.
- `sh scripts/check-gateway-quality`: 319 passed. Focused orchestrator stats/release tests: 38 passed; HRX Loom metrics adapter tests: 24 passed. These were run after the final source/config change at `25c1c01c`.
- `.venv/bin/pytest -q`: 1,229 passed, 19 skipped, 136 subtests passed, 0 failures, one Starlette/httpx deprecation warning. The earlier `os_tuning_kernel_memory` expectation passed in this full suite; it is tied to the optional OS-tuning warning aggregation, not an unexplained failure.
- `.venv/bin/python roles/orchestrator_gateway/files/gateway-artifact.py . roles/orchestrator_gateway/files/gateway-requirements.lock --digest`: `c296c22ddcc87275dc256e654a1d0ab24d1e45fcc706fe319a78ac55c217d530`; both on-host verifiers pass.
- `git diff --check`: to be rerun after this report is added. The final support-report commit is documentation-only; it does not alter the runtime artifact or dependency lock.

## Operations evidence and unsupported claims

- Recovery timers are active on both hosts; observed recovery evidence is documented above. Controller reconciliation after deployment preserved the exact release on both hosts. A production rollback exercise was not performed.
- No live worker termination/restart, gateway termination, backend loss injection, host reboot/failure, resource exhaustion, or OOM test was performed. Fake-provider tests are not evidence of those live operational properties. Capacity beyond the measured profiles is unknown.
- Semantic cache is disabled and empty on both hosts. No cache-hit behavior is claimed.
- Current vllm-top gateway telemetry is proven on MS-S1 for HRX Loom and is no longer duplicated by a direct Loom row. Tempo/current-collector receipt and a full current-release log/trace redaction review are not complete on both hosts; no complete trace propagation claim is made.
- The reported 503 behavior at concurrency 16 is observed as admission/service-unavailable behavior; the 4 rejected MS-S1 rows had no route or worker. The 5820 strict-health HTTPError's exact status and internal dispatch certainty were not captured. No provider failure was deliberately induced.
- The HRX Loom host has one built-in GPU; the Loom worker is configured to own it exclusively. This report relies on the repository's [HRX Loom operate-model-server guide](https://rocm.github.io/hrx-system/loom/serving/workflows/operate-model-server/) for its readiness/operation terminology and on live host observations for deployment state.

## Gate matrix and support envelope

| Gate | Status | Evidence / remaining gap |
|---|---|---|
| HMG-01 n=1 | **PASS for tested paths** | Current 5820 and MS-S1 text/stream requests return one choice; `n=2` is rejected before dispatch on both. Does not imply all provider variants. |
| HMG-02 authentication | **PASS for tested cases** | Current endpoints return 401 with challenge and 403 for the existing restricted identity. |
| HMG-03 least_busy | **Closed only for process-local contract** | Deterministic active-slot utilization; not used by the current production route; no fleet-wide balancing claim. |
| HMG-04 provider conformance | **PARTIAL** | Current vLLM baseline and HRX Loom/Qwen4 text/stream are proven; tool/structured are safely rejected on Loom. Strata and many schema features/options remain untested live. |
| HMG-05 operational qualification | **PARTIAL** | MS-S1 completed a 30-minute plateau and admission boundary with recovery. 5820 reached a strict-health failure at 20:44 and recovered. Worker/gateway/host failure and rollback exercises remain open. |
| HMG-06 schema/runtime parity | **PARTIAL** | Current auth, n>1, text/stream, tool and structured cases are consistent with observed runtime. All schema-retained fields, provider combinations, error schemas, collector traces and route defaults are not proven. |
| Interactive READY mismatch | **OPEN** | 64-token request ended with `length`, 128-token reasoning-none request ended with `stop`; controls differed, so causal layer is unknown. |
| Independent closure review | **OPEN** | No separate read-only reviewer has reviewed this final evidence bundle. |

**Supported envelope:** bounded synthetic n=1 ordinary text and streaming on 5820 `engineering/lead` and MS-S1 `engineering/qwen4-loom` at the observed request/token profiles; Qwen4 sustained concurrency 4/50 rpm for 30 minutes; explicit pre-dispatch rejection of n>1 and current Loom tool/structured requests; tested authentication behavior. The measured 5820 8-way profile failed before 30 minutes and is excluded as a stable operating guarantee. The MS-S1 concurrency-16 batch produced four 503s; this is the observed admission boundary, not an SLO. No guarantee is made for broad provider parity, host/high availability, OOM tolerance, rollback, worker-loss recovery, sustained 5820 operation, or capacity beyond measured points.

**Verdict: PARTIALLY SUPPORTED.** Release identity and parity are current and exact, but provider/schema conformance, 5820 sustained stability, interactive mismatch diagnosis, disruptive failure/rollback guarantees, collector trace parity, and independent review remain open. This verdict is not upgraded by local fake-provider coverage or the existence of recovery timers.

## Exact remaining actions and dependencies

1. Fix the sustained observer loop so the first terminal event ends resource polling immediately, add a deterministic regression test, and rerun its local harness tests. **Dependency:** scoped Ansible/evaluation source fix and the project's locked test environment.
2. Run one redacted adapter-boundary diagnostic for the interactive READY mismatch; if no safe raw-boundary capture can be added, record the limitation and keep the cause open. **Dependency:** a one-time synthetic live request and privacy-reviewed field-only capture.
3. Complete current-release live conformance for 5820 Strata, remaining vLLM/Strata/Qwen4 schema features, route defaults, option aliases, JSON/image modes, and stream-usage variants; update OpenAPI/support claims only with capability evidence and regression tests. **Dependency:** provider-specific inert bounded probes and review of retained schema claims.
4. Complete current collector/Tempo correlation and log/trace redaction review on both hosts. **Dependency:** read-only collector access and current-release trace evidence.
5. Keep HMG-05 partial until the 5820 plateau failure is diagnosed and the supported sustained envelope is reviewed; worker/gateway/host failure and production rollback remain untested. **Dependency:** a reviewed low-risk operations plan and a safe recovery window for each disruptive test.
6. Obtain an independent read-only closure review. **Dependency:** reviewer availability.
7. After the documentation-only report commit/push, advance the controller snapshot through its existing lock/handoff and observe a subsequent controller-owned reconciliation. **Dependency:** the report commit SHA and an idle controller lock.

Until these actions close, retain **PARTIALLY SUPPORTED**.
