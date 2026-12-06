# Homelab-AI gateway support-gates follow-up

**Evidence cut:** 2026-12-06 19:00 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected or modified.

## Executive result

The controller’s old pin deterministically restored the old release: scheduled reconciliation checks out its immutable commit with force and reapplies that commit’s host variables. The former controller snapshot was `c6269c195b40da021a1a945f658420a6bbd96df7`, whose committed host variables named the `7ebc19e` releases. The manual deployment of the newer digest was therefore temporary.

The reviewed source was committed and pushed, and the controller handoff followed the documented code-only procedure. Controller snapshot `2da83a9f6511b10c52d046f2f6305f2d234fe9cd` now names the new artifact for both hosts. Reconciliation completed on `ai-5820-01` only. It deployed the new gateway artifact and passed readiness; post-deployment normal/stream, authentication, pre-dispatch rejection, non-strict structured JSON, and tool-call checks produced useful evidence. MS-S1 remains on the old release, so parity is not established.

The gateway role created a new per-release virtualenv and executed its gateway dependency-lock install task on 5820. This conflicts with the operating constraint against installing or upgrading dependencies. The already-running reconciliation transaction was allowed to finish to avoid leaving 5820 partially activated. No MS-S1 deployment or breakpoint/load ramp was started. The MS-S1 controller timer remains active and, at the last observation, was scheduled for 19:32:23 UTC; it will apply the pinned new release unless the conflicting direction is resolved through an established controller handoff. The main timer was scheduled for 19:02:15 UTC and points at the same snapshot.

## Repository and controller identity

- Repository: `/home/mike/Projects/aihost`, branch `main`.
- Source at live deployment: `2da83a9f6511b10c52d046f2f6305f2d234fe9cd` (pushed to `origin/main`). The follow-up report and bounded probe-cap adjustment are being committed separately after the evidence cut.
- Content-addressed gateway artifact: `af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`.
- Canonical `ARTIFACT.json` bytes for the new artifact: `b0782fe12ce7a5303ba04fedf72144cbbb8d7f3c6141a60b9dabfd842008f624`.
- The pinned controller checkout is `/home/mike/.local/share/aihost/reconcile/snapshot`, clean at `2da83a9f6511b10c52d046f2f6305f2d234fe9cd`. Both reconciliation unit descriptions name that commit; both timers are active.
- The scheduled reconciliation runner uses the pinned snapshot, per-target locks, and `reconcile.yml`. The candidate-recovery hook runs before it; its retained `active.json` is terminal (`restored_verified`, run `0eee2ca26e454c83ab471467a84fd07a`) with successful restoration and verification, so it is not replayed. The worker watchdog is separately active and uses the pinned snapshot. Activation-recovery timers run on both serving hosts. The daily backup timer does not deploy. A client-side conformance timer is not a release controller.
- The handoff compared `requirements.txt`, `requirements.yml`, `vllm-top/Cargo.toml`, and `vllm-top/Cargo.lock`; there was no change. The pre-existing controller tools were verified as Ansible core 2.21.3 and `vllm-top` 1.1.1, matching the source Cargo version. Only the documented controller tool-bootstrap and `vllm-top`-build tasks were skipped. Both controller updates passed.
- Source commits pushed during this run: `52e0d72d26d4324ed0763e8593c1d350d5914325` and `2da83a9f6511b10c52d046f2f6305f2d234fe9cd`. The original dirty/untracked Homelab-AI work was preserved and included; no reset, clean, stash, or revert was used.

## Host state and release evidence

| Host | Desired release in pinned snapshot | Live release at 18:59:54 UTC | Readiness/workers | Manifest SHA-256 | Environment SHA-256 | Unit SHA-256 |
|---|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8` | same | ready, 3/3, active 0, queued 0; recovery timer active | `b0782fe12ce7a5303ba04fedf72144cbbb8d7f3c6141a60b9dabfd842008f624` | `72ba3c3bc4c03539a1cef9b95bfc59f3ad3b88b141ed3f6e75f0a706779c5824` | `064dc6628b363fe08ebb53628eb727df55885b7594de787320be6805d6646eb9` |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8` | `ms-s1-gateway-7ebc19e` | ready, 2/2, active 0, queued 0; recovery timer active | `8bcc58cbbd0a0c67ce7a2811b777fe0d52581d6bcb4e0dd03f89ec19a465edff` | `0002a566e0cb8f215f24caa982f255c794b264236e890fb92bf53cab6e9a34da` | `812da89cb39802b5ff3b326968e805b6b9df1136c494d765e85994803ad703a0` |

At the 18:41 pre-deployment baseline, 5820 was on `t5820-gateway-7ebc19e` with manifest `8bcc58cbbd0a0c67ce7a2811b777fe0d52581d6bcb4e0dd03f89ec19a465edff`, environment `3aaf2536d80efd28d3cc24deba2e7bda2395d217467cb035cab350c4e40e14a1`, and unit `6137febecf07c6b5c504de53d50035f0dd50656c45352f3ab3a6f2cea6d639dd`. MS-S1 was on the old release with the hashes in the table. Both hosts were ready and idle; the 1 GiB gateway cgroup limits had zero OOM counters.

The controller-owned 5820 run was `2026-12-06T184552Z`, snapshot SHA `2da83a9…`, started 18:45:53 and completed 18:53:46 UTC with exit 0 (`181 ok, 20 changed, 46 skipped, 0 failed/unreachable`). It verified authenticated gateway health. The new release manifest file hash and `RELEASE_ID` file hash are shown above; the live release ID exactly matches the full content digest. The run changed the retired `aihost-vllm-worker1.service` state and installed/started `b0-live-vllm-worker1`; it also created the release venv and executed the pinned gateway dependency install. Model service transitions were source-managed, with zero active gateway requests at baseline. No rollback occurred. This report treats the dependency-install conflict as a stop condition for further release rollout.

## Live probe evidence

Pre-deployment, each host passed one ordinary and one streaming request at concurrency one with a 256-token cap, HTTP 200 and `finish_reason=stop`: `evidence/gateway-google-review/20261206T1841ZPRE/`. For MS-S1 this is evidence for the old `7ebc19e` release only.

After deployment, 5820 passed the same normal/stream smoke at 18:55 UTC: `evidence/gateway-google-review/20261206T1855ZPOST/ai-5820-01.json`. Normal response had one index-0 choice, `stop`, usage, no public private-reasoning field, and the expected synthetic output; stream had one `[DONE]`, `stop`, and the expected output. The gateway was ready with 3 workers, zero active/queued requests, active recovery timer, and zero cgroup OOM events after the probes.

| Host/release | Model/provider path | Feature | Result | Evidence boundary |
|---|---|---|---|---|
| 5820 / new digest | `engineering/lead` → `b0-live-vllm-worker1` (vLLM) | ordinary text, streaming, finish, usage, n=1 | PASS | Post-deployment smoke, low rate. |
| 5820 / new digest | same | n=2 | PASS rejection | HTTP 422 `unsupported_feature`, `execution_status=not_dispatched`, `retryable=false`; no provider dispatch. |
| 5820 / new digest | same | missing auth / under-scoped auth | PASS | 401 with Bearer challenge; 403 without challenge using existing qualification identity. |
| 5820 / new digest | same | non-strict JSON schema | PASS | HTTP 200, exact requested JSON shape, `finish_reason=stop`. |
| 5820 / new digest | same | inert tool call, cap 64 | FAIL, cap-limited | HTTP 200 but one tool call ended with `finish_reason=length` and invalid/truncated arguments. Evidence retained; no execution. |
| 5820 / new digest | same | inert tool call, cap 256 | PASS | One valid call with nonempty ID, expected function/JSON arguments, `finish_reason=tool_calls`; never executed. This resolves the specific 64-token truncation uncertainty on this route only. |
| 5820 / new digest | same | strict function schema / strict JSON schema | PASS rejection | Both return HTTP 422 `unsupported_feature`, `not_dispatched`, `retryable=false`. Strict enforcement is excluded from the supported request contract. |
| 5820 / new digest | `engineering/lead-reasoning` → same worker | all live features | NOT RUN | Alias-specific behavior is not established. |
| 5820 / new digest | `engineering/deep` → `b0-live-strata-deep-worker` (Strata) | all live features | NOT RUN | Provider/model conformance not established. |
| 5820 / new digest | `engineering/interactive-rocm` → remote MS-S1 HIP worker (llama.cpp) | all live features | NOT RUN | No live probe on current 5820 route. |
| MS-S1 / old `7ebc19e` | `engineering/interactive-rocm` → HIP llama.cpp worker | ordinary text, streaming, finish, usage, n=1 | PASS, old release only | Pre-deployment smoke at 18:41. It does not qualify the desired digest. |
| MS-S1 / old `7ebc19e` | `engineering/interactive-moe` → Vulkan llama.cpp worker | all live features | NOT RUN | No current-release evidence. |

Probe records are mode 0600 and omit response text, credentials, and tool arguments. Probe commands used `playbooks/gateway_review_probe.yml` and `playbooks/gateway_support_probe.yml` from mike-dev. The semantic cache reported disabled and empty; no live cache hit claim is made. Traceparent was attached to synthetic requests and a correlated response header was observed on smoke, but a Tempo/collector receipt was not checked in this run. No prompt/tool/secret logging claim is made without that collector review.

## Gate matrix

| Gate | Status | Evidence and remaining gap |
|---|---|---|
| HMG-01 n=1 / n>1 | PARTIAL | Local tests pass. Current 5820 normal and stream pass; current 5820 n=2 is rejected before dispatch. MS-S1 still runs the old release, so the desired release is unverified there. |
| HMG-02 auth | PARTIAL | Current 5820 401 challenge and 403 with existing scoped identity pass. No corresponding probe against the desired MS-S1 release. |
| HMG-03 least_busy | CLOSED for narrow claim | Deterministic process-local active-slot utilization; not selected by current production routes. Separate processes do not share load state; no fleet-wide balancing claim. |
| HMG-04 provider conformance | PARTIAL | Current 5820 lead path passed text, stream, non-strict structured output, and inert tool call at 256. Other aliases/engines and MS-S1 desired release are untested. Strict schema modes are explicitly rejected. |
| HMG-05 operational qualification | OPEN | Ordinary smoke and resource observations only. The authorized breaking-point ramp was not started because release parity is open and the pinned deployment runs a prohibited dependency install. No capacity, worker-loss, host-failure, rollback-exercise, or recovery-under-fault claim. |
| HMG-06 OpenAPI/schema parity | PARTIAL | Versioned OpenAPI, route/schema consistency tests, and current 5820 validation/rejection behavior agree for probes above. Full feature and provider parity is not established across hosts. |

### Google hypothesis dispositions at this evidence cut

1. **Topology differs from original model description — confirmed for observed topology.** Separate gateways with 3 and 2 workers; no HA inference.
2. **Model/context claims stale — refuted only for runtime identities observed.** Per-worker feature parity remains open.
3. **Reasoning consumes a small output cap — confirmed in prior bounded MS-S1 evidence.** The 32-token case ended with `length`; this run’s 64-token tool case did too. Neither proves general completion at a fixed cap.
4. **Choices/tools/finish/usage/truncation may be misrepresented — partially refuted.** n>1 rejects; current 5820 lead preserves one-choice finish/usage and passed tool/JSON shapes at 256. Other provider routes remain open.
5. **SSE idle timeout requires heartbeats — not reproduced/unverified.** Short streams had no comment heartbeat; long idle behavior was not probed.
6. **Errors hide execution certainty — local-only except safe known rejection.** Local tests distinguish pre-dispatch rejection from ambiguous provider failures and mid-stream loss. No upstream failure was induced live.
7. **Semantic cache unsafe for actions — disabled in live configuration; bypass local-only.** No action-bearing cache request was sent.
8. **Trace correlation incomplete — partially refuted locally and on smoke headers.** No collector receipt/log redaction review for this release pair.
9. **Heterogeneous routing misrepresents pool support — confirmed as a boundary.** Distinct vLLM, Strata, HIP/ROCm, and Vulkan paths; no cross-engine feature-parity claim.

## Local validation, rollback, and operational boundary

- `sh scripts/check-gateway-quality`: 316 passed.
- Focused streaming regression: 1 passed. Release-identity and observability focus: 5 passed.
- `.venv/bin/pytest -q` after the duplicate-TTFT correction and stale expectation fix: 1,164 passed, 19 skipped, 136 subtests passed, 0 failed; one Starlette/httpx deprecation warning. This full run preceded only operations/probe harness edits; gateway product code was unchanged afterward.
- The `os_tuning_kernel_memory` failure was a stale test expectation: policy and aggregator include this optional warning check under `when_os_tuning_manages_kernel_memory`. The test now asserts that contract; no implementation defect was found.
- Ansible syntax checks passed for gateway support/review/breakpoint/recovery and controller playbooks. Controller task listing with the documented skip tags omitted only tools bootstrap and `vllm-top` build. The gateway-role check-mode run against both hosts completed with 44 ok, 12 changed, 33 skipped per host, zero failures/unreachable. `git diff --check` passed.
- A staged-files Gitleaks scan flagged one generic-api-key false positive in the claims specification’s synthetic token-cap narrative; inspection found no credential. No secret value was added to the report.
- Activation-recovery timers are active; old immutable releases remain present as rollback targets. No production rollback exercise occurred. The 5820 deployment’s controller evidence directory is `/home/mike/.local/share/aihost/reconcile/evidence/ai-5820-01/2026-12-06T184552Z`; it reports `validation: NOT_TESTED`, so its exit 0 is not independent qualification.
- Safe live checks completed: pre/post low-rate text and stream smoke, current 5820 auth and route rejection, current 5820 feature probes, health/worker/queue/resource observations, and recovery-mechanism review.
- Deterministic local fakes cover queue-full, breaker-open, provider timeout, ambiguous dispatch, mid-stream failure, cancellation, malformed output, unavailable worker, and retry suppression. They do not establish live fault tolerance.
- Disruptive properties left untested: real worker loss/restart, resource exhaustion, sustained load/goodput, host failure, and production rollback. The prepared breakpoint plan uses one host at a time, levels 1/2/4/8/16/32, 16 output tokens, 45-second request timeout below the 120-second watchdog, stop at first failure/health/resource threshold, capture incident evidence, then require three stable ready/idle recovery samples before touching the second host. It was not executed because the exact new release is not on both hosts and its role installs dependencies.

## Supported envelope and verdict

**PARTIALLY SUPPORTED.** Evidence supports a narrow 5820 `engineering/lead` envelope for ordinary text and short streaming at concurrency one, n=1, non-strict structured JSON, and an inert tool call when given a 256-token cap. Authentication and known pre-dispatch rejection behavior are observed on 5820. The release is healthy after these probes.

The task’s multi-host supported envelope is not established: MS-S1 still runs `7ebc19e`, provider conformance is incomplete across claimed paths, HMG-05 remains open, no load boundary/recovery measurement exists, and the dependency-install conflict blocks safe parity deployment under the current constraints. No HA, fleet balancing, sustained goodput, capacity, worker-loss recovery, full OpenAI compatibility, strict-schema enforcement, or cross-engine feature parity claim is supported.

## Exact remaining actions and dependencies

1. Resolve the conflict between the no-dependency-install constraint and the pinned role’s per-release venv installation before the next MS-S1 timer. The timer is active and currently points to the new desired release; do not mistake its automatic run for independent approval of the dependency install.
2. After the constraint is resolved, use the documented controller handoff and sequential controller services; deploy MS-S1, then verify exact artifact/manifest/environment/unit hashes, readiness, workers, active/queued work, recovery timer, and post-deploy smoke before any load test.
3. Re-run auth, n=1/n>1, provider/model feature matrix, traces/collector redaction checks, and schema parity on both hosts at the same release. Do not reuse old-release MS-S1 evidence as current evidence.
4. Run the bounded breaking-point ramp one host at a time. At the first failure, preserve incident evidence and finish recovery verification on that host before moving to the second. If recovery fails, stop.
5. Keep the verdict PARTIALLY SUPPORTED until parity, all claimed provider paths, full-suite disposition, and the support-envelope decision for HMG-05 are independently reviewed.
