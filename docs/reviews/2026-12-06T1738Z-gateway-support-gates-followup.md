# Homelab-AI Gateway Support Gates Follow-up

**Evidence cut:** 2026-12-06 17:38 UTC\
**Verdict:** **PARTIALLY SUPPORTED**\
**Scope:** Homelab-AI gateway only. No client repository was inspected or changed.

## 1. Checkout and preservation

- Repository: `/home/mike/Projects/aihost` (`mike-dev`)
- Branch: `main`
- HEAD: `c6269c195b40da021a1a945f658420a6bbd96df7`
- At task start, 30 tracked/untracked worktree entries were already present. They were preserved; no reset, clean, stash, commit, or push was performed. This follow-up adds one runtime correction and this new report, and appends current evidence to the existing spec/plan without replacing prior reports.
- The user-requested original 2026-12-06 review and the prior completion report are present: `docs/reviews/2026-12-06-google-gateway-supported-evidence-followup-1258Z.md` and `docs/reviews/2026-12-06-google-gateway-completion.md`.
- Contract: `docs/superpowers/specs/2026-12-06-gateway-provider-contract.md`; ordered plan: `docs/superpowers/plans/2026-12-06-google-gateway-remediation-plan.md`.

## 2. Current live state and deployment blocker

Read-only Ansible checks from mike-dev at 2026-12-06T17:38:08Z returned strict health on both hosts. Both were healthy/ready and idle. This is current health evidence, not proof of full compatibility or recovery.

A final read-only identity/readiness recheck at 17:44Z confirmed the same live release IDs on both hosts, 3/3 workers on 5820 and 2/2 on MS-S1, zero active/queued requests, and active recovery timers. It did not recalculate config or manifest hashes; the exact hashes below are from the 17:38:08Z capture.

| Host / TLS endpoint | Current release / artifact manifest SHA-256 | Gateway env SHA-256 | Unit SHA-256 | Ready workers; active/queued | Service state |
|---|---|---|---|---|---|
| `ai-5820-01` / `https://10.0.8.5:8443` | `t5820-gateway-sha256-d34ed49e4dcac8523ae83b413816e08f68c43eeff824daa934890f5a87856adf`; `240eafb01a885d732df60bf229455cd3c005445b148764e70555801d729313fc` | `7d412f81d0fd70f4cf0603543cda54ddfe407fda0e483700083a0fca4ccc140e` | `0e1c053a38eb825150204a78cbbafee64b33ae52bdd7f766a754dcb4f605f940` | 3/3; 0/0 | active since 17:24:55Z; ~35.9 MB, 7 tasks; recovery timer active |
| `ai-ms-s1-max-01` / `https://10.0.8.6:8443` | `ms-s1-gateway-7ebc19e`; `8bcc58cbbd0a0c67ce7a2811b777fe0d52581d6bcb4e0dd03f89ec19a465edff` | `0002a566e0cb8f215f24caa982f255c794b264236e890fb92bf53cab6e9a34da` | `812da89cb39802b5ff3b326968e805b6b9df1136c494d765e85994803ad703a0` | 2/2; 0/0 | active since 17:35:53Z; ~36.5 MB, 5 tasks; recovery timer active |

An immutable reconcile checkout under `/home/mike/.local/share/aihost/reconcile/snapshot` was observed running `reconcile.yml` with pinned `git_commit_sha=c6269c195b40da021a1a945f658420a6bbd96df7` against MS-S1. It restored `7ebc19e` after the mike-dev Ansible rollout had installed `d34ed49e…`. This is a concrete controller/source-of-truth conflict. The mike-dev inventory now names the corrected digest `af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`, but it is not deployed. No competing rollout was attempted because it would be overwritten and could cause repeated restarts. The active controller snapshot must be refreshed or handed off through its established owner before another rollout.

The current MS-S1 release is healthy but not the reviewed checkout artifact. The prior both-host auth, trace, and normal/stream smokes at `d34ed49e…` are historical evidence only for MS-S1. 5820 remains on d34, which also predates the last local metric correction. Therefore exact reviewed-artifact parity is **BLOCKED**.

## 3. Implementation and local validation

The latest correction removes a second TTFT histogram observation at runtime completion. The HTTP streaming layer already records TTFT when the first chunk arrives; recording it again at completion caused the canonical observability test to see count 2 for one request. This correction is in `orchestrator_runtime/runtime.py`; the regression is `tests/test_universal_observability.py::test_streaming_request_observes_ttft_and_inter_token_latency`.

The correction changes the content-addressed gateway artifact from `d34ed49e…` to `af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`. Both host_vars release ID and directory entries were updated to that digest. This is the only new code behavior change in this final continuation.

Exact validation commands/results:

| Command | Result |
|---|---|
| `.venv/bin/pytest -q tests/test_universal_observability.py::test_streaming_request_observes_ttft_and_inter_token_latency` | 1 passed in 1.08s |
| `sh scripts/check-gateway-quality` after digest update | 316 passed in 89.00s |
| `.venv/bin/pytest -q tests/test_gateway_release_identity.py tests/test_universal_observability.py` | 5 passed in 1.86s |
| `.venv/bin/pytest -q tests/test_data_contracts.py::DataContractTests::test_validation_policy_requires_blocking_and_advisory_checks tests/test_universal_observability.py::test_streaming_request_observes_ttft_and_inter_token_latency` | 1 passed, 1 failed; unrelated data-contract assertion expects no `os_tuning_kernel_memory`, but current policy includes it |
| `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/inference.yml --syntax-check` | exit 0 |
| `git diff --check` | exit 0 |
| `.venv/bin/python roles/orchestrator_gateway/files/gateway-artifact.py . roles/orchestrator_gateway/files/gateway-requirements.lock --digest` | `af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8` |
| Full `.venv/bin/pytest -q` (run before the final duplicate-metric fix) | 1,162 passed, 19 skipped, 136 subtests passed, 2 failed, 1 warning, 1173.47s. Failures: the unrelated data-contract assertion above and the duplicate-TTFT test, which now passes in isolation and in the canonical gateway suite. Warning: Starlette test-client deprecation regarding httpx. The full repository suite was not rerun after the small correction. |

The final artifact was not Ansible check-diffed or deployed: live discovery showed an active automated controller using a stale pinned checkout. An earlier d34 deployment check-mode/diff had exited 0 and showed release staging/environment/unit changes only, but that does not establish a clean diff for the new `af703905…` artifact.

## 4. Evidence references and live checks

### Baseline and post-deployment inference smokes

Before the earlier d34 rollout, bounded 256-token normal and stream probes passed on both hosts:

- `evidence/gateway-google-review/20261206T1644ZPRE/ai-ms-s1-max-01.json`
- `evidence/gateway-google-review/20261206T1645ZPRE/ai-5820-01.json`

After the earlier d34 rollout, both hosts returned one choice, index 0, `finish_reason=stop`, one SSE `[DONE]`, usage where emitted, cache bypass, and no public private-reasoning field:

- MS-S1: `evidence/gateway-google-review/20261206T1717ZPOST/ai-ms-s1-max-01.json` and `evidence/gateway-google-review/20261206T1720ZTRACEMS1/ai-ms-s1-max-01.json`; route `engineering/interactive-rocm` to `ms-s1-hip-qwen38-27b`.
- 5820: `evidence/gateway-google-review/20261206T1653ZPOST/ai-5820-01.json` and `evidence/gateway-google-review/20261206T1730ZTRACE5820/ai-5820-01.json`; route `engineering/lead` to `b0-live-vllm-worker1`.

The user-supplied prior report records MS-S1's earlier 32-token generation ending honestly with `finish_reason=length`; it was not repeated. No stress, load, or long-prefill request was issued. No current smoke was run against MS-S1 after the controller reverted it, and no smoke was run against the new `af703905…` artifact.

### Authentication

At 2026-12-06T17:25:56Z (`ai-5820-01`) and 17:25:58Z (`ai-ms-s1-max-01`), unauthenticated read-only `GET /v1/models` over verified TLS using the host CA returned 401 and `WWW-Authenticate: Bearer realm="aihost-gateway"`, with echoed request IDs `auth-final-20261206T1740Z-ai-5820-01` and `auth-final-20261206T1740Z-ai-ms-s1-max-01`. The `1740Z` part is an opaque caller-supplied request label, not the observed timestamp. Read-only `/admin/workers` with the existing least-privilege qualification identity returned 403 without a challenge, request IDs `auth403-final-20261206T1740Z-ai-5820-01` and `auth403-final-20261206T1740Z-ai-ms-s1-max-01`. These checks predate MS-S1's 17:35:53Z release reversion. The 5820 check remains current for d34; the MS-S1 current release must be checked again after artifact stability is restored. Credentials were not recorded.

### Trace, cache, routing, and telemetry

- Earlier trace probes retained the supplied trace ID, returned request IDs, reached Tempo at `10.0.8.2:3200`, and matched both request IDs to spans on both hosts. The synthetic prompt marker was absent. Evidence: `20261206T1720ZTRACEMS1` and `20261206T1730ZTRACE5820` above. MS-S1 now runs an older release, so its trace result is historical.
- Live health reported semantic matching disabled at the earlier d34 evidence cut. Cache action/tool bypass is covered locally; no action-bearing request was sent to a live provider.
- Production configuration does not select `least_busy`. The two independent gateway processes do not share a load counter. Local tests cover deterministic process-local utilization, ties, unknown load, concurrent decisions, and worker changes. No live ranking was induced.
- Health telemetry is directly observed from gateway health and Tempo trace receipt. This report does not treat source configuration alone as proof of telemetry backend coverage.

## 5. Gate matrix

| Gate | Disposition | Evidence and remaining owner/action |
|---|---|---|
| A / HMG-02 live auth | **PARTIAL** | Local tests cover 401 challenge paths and 403 distinction. Live 401 and read-only 403 passed on both hosts at the d34 evidence cut. Current 5820 remains d34; current MS-S1 is `7ebc19e`, so recheck MS-S1 after stable redeployment. No credential creation/rotation. |
| B / HMG-03 least_busy | **CLOSED for documented local scope; no live production use** | Defined as in-process active admitted requests divided by observed slot capacity, known-load deterministic ties, unknown after known. Fake tests cover stale/missing, ties, concurrency and worker churn. Production has separate gateway processes and no `least_busy` route. No fleet-wide claim or controlled live ranking result. |
| C / HMG-04 provider conformance and HMG-06 schema parity | **OPEN / PARTIAL** | Matrix and OpenAPI v`2026-12-06.v1` exist and local fail-closed contract tests pass. Live ordinary `n=1` text and stream evidence exists on both hosts for d34, but MS-S1 has since reverted. Real tool-call/JSON-schema probes, every capability-claimed worker path, and exact current-artifact parity remain unverified. Unsupported features must continue to be rejected. |
| D / stream, cancellation, truncation | **PARTIAL** | d34 live short streams passed on both hosts historically. Current 5820 remains d34; MS-S1 is older. Local stream contract tests cover framing and malformed/truncated paths. `finish_reason=length` was observed in the prior 32-token MS-S1 run. No live cancellation or idle-timeout/heartbeat case was induced; no heartbeat was added. |
| E / HMG-05 operational qualification | **OPEN** | No isolated qualification lane deployed. cgroup v2 was present; production unit has 1 GiB MemoryMax and TasksMax 256, but no private network namespace or CPU quota. Egress isolation, temporary-unit lifecycle, cleanup, and inability to reach real tools/providers were not proven together. Worker loss, saturation, load/goodput, exhaustion, degraded startup, cancellation, rollback exercise, and host failure were not run live. |
| F / cache and trace | **PARTIAL** | Semantic matching observed disabled on d34 at prior evidence cut; action-bearing bypass is local-only. Traceparent/request-ID-to-Tempo evidence passed on both hosts under d34, but MS1's current release is older. Privacy regression tests omit prompt content and keep IDs out of metric labels. |
| G / rollback/recovery | **PARTIAL** | Activation-recovery timers were active on both hosts at 17:38Z and previous releases existed. No deliberate production rollback test. Controller reconciliation itself restored MS1 to the old release; this proves a source-of-truth drift, not successful application rollback. Exact rollback target verification after current drift and a stable deployment are required. |
| HMG-01 choices | **PASS for supported n=1 contract, with current MS1 evidence stale** | Local tests reject `n>1` before dispatch and preserve the one-choice shape. Live one-choice text/stream smokes passed on both d34 releases at the evidence cut; revalidate after MS1 redeployment. Multi-choice remains explicitly unsupported. |
| HMG-02 auth | **PARTIAL** | See Gate A. |
| HMG-03 routing | **PASS_LOCAL_ONLY for process-local scope** | See Gate B. No live `least_busy` route is configured or claimed. |
| HMG-04 capability enforcement | **OPEN** | Fake heterogeneous-provider tests prove fail-closed selection. Live feature conformance is incomplete across host/model/provider paths, especially tools and structured output. |
| HMG-05 operations | **OPEN** | See Gate E. |
| HMG-06 versioned contract | **PARTIAL** | OpenAPI/schema and local consistency tests exist; exact current deployment and real-provider field parity are not established. |

Key local regression identifiers (files are under `tests/`): HMG-01 `test_n_greater_than_one_is_rejected_before_any_provider_dispatch`, `test_n_one_retains_single_choice_contract`, `test_nonstream_adapter_preserves_single_choice_finish_reason_and_usage`, `test_stream_adapter_preserves_usage_finish_and_done_termination`; HMG-02 `test_every_unauthorized_api_path_has_bearer_challenge`, `test_valid_but_under_scoped_identity_is_403_without_challenge`, `test_expired_jwt_is_401_with_bearer_challenge`; HMG-03 `test_least_busy_ranks_known_utilization_and_uses_pool_name_for_ties`, `test_least_busy_unknown_load_is_not_zero_and_preserves_unknown_order`, `test_least_busy_equal_utilization_tie_and_concurrent_decisions_are_deterministic`; HMG-04 `test_feature_request_does_not_reach_worker_without_capability`, `test_parallel_tools_require_parallel_tool_capability`, `test_tool_call_history_requires_tool_capability`, `test_malformed_tool_semantics_fail_before_dispatch`, `test_runtime_rejects_unrepresentable_finish_and_malformed_completed_tool_calls`; HMG-05 local-only fault examples `test_streaming_forwards_upstream_deltas_and_disconnect_aborts_generation`, `test_a_worker_killed_mid_stream_is_an_error_event_never_a_clean_stop`, `test_graceful_shutdown_refuses_new_work_and_finishes_or_cancels_inflight`; HMG-06 `test_openapi_json_and_embedded_request_schemas_are_valid`, `test_openapi_method_paths_match_asgi_route_declarations`. These identifiers do not upgrade local tests to live evidence.

## 6. Google hypothesis ledger

| Hypothesis | Disposition | Evidence boundary / follow-up |
|---|---|---|
| 1. Current topology differs from the original model description | **CONFIRMED for current observed topology** | Separate gateway processes: 5820 with 3 workers; MS-S1 with 2. Do not infer HA from two hosts or shared-model equivalence. |
| 2. Earlier model/context claims are stale | **REFUTED for current runtime identities** | Live health reports current host-specific model IDs/capacities; inventory alone is not runtime proof. Per-worker feature parity remains unverified. |
| 3. Reasoning budget can consume a small output cap and truncate | **CONFIRMED in prior bounded MS-S1 evidence** | The 32-token request ended with `length`; 256-token d34 smoke produced a short visible answer. Preserve `length`; this does not promise completion for all caps. Current MS-S1 release differs. |
| 4. Choices, tools, finish, usage, and truncation may be misrepresented | **PARTIALLY REFUTED** | `n>1` rejects, private reasoning is filtered, finish/usage preservation and malformed tool rejection have local tests; one-choice finish/usage stream/text smokes passed on d34. Real tool-call/schema conformance and current MS-S1 artifact are open. |
| 5. SSE idle timeout may require heartbeats | **NOT REPRODUCED / UNVERIFIED** | No idle timeout reproduced and no heartbeat added. Short streams observed zero comment heartbeats. No costly prefill was used to test idle behavior. |
| 6. Generic errors may hide execution certainty | **LOCAL_ONLY** | Code/tests distinguish known pre-dispatch rejection from ambiguous provider HTTP/reset and mid-stream uncertainty. No live provider failure was induced; a generic 503 is not asserted to mean NOT_EXECUTED. |
| 7. Semantic cache may be unsafe for actions | **CURRENTLY DISABLED at observed evidence cut; bypass test is local** | Health reported semantic matching disabled. Deterministic tests bypass action/tool requests. No live action-bearing cache request. |
| 8. Trace context and operation correlation may be incomplete | **PARTIALLY REFUTED** | Gateway validation/propagation tests pass; both d34 hosts returned correlated request IDs and Tempo spans without synthetic prompt marker. Current MS1 release has reverted, so recheck after stable deployment. |
| 9. Heterogeneous routing may misrepresent pool support | **CONFIRMED as a limitation** | MS-S1 stays in scope; it is not excluded. It has distinct ROCm and Vulkan routes, but only the ROCm route has this continuation's d34 smoke. No new host or worker was provisioned. Cross-engine feature parity and deployment stability remain open. |

## 7. Host-local qualification lane decision

The requested lane was not deployed. Existing systemd/cgroup v2 controls and observed free memory are not sufficient by themselves to prove a safe lane. The production service has `MemoryMax=1G`, `TasksMax=256`, `PrivateDevices=true`, but no CPU quota, `PrivateNetwork`, or verified egress-deny policy. No existing Ansible lifecycle was found that simultaneously guarantees loopback-only binding, isolated config/state/cache/log/evidence paths, no credentials, no public/provider egress, hard resource/runtime caps, and verified cleanup. Adding a runtime dependency or improvising host config would violate the constraints. The lane is therefore **REJECTED for this run as insufficiently bounded**, not passed. Gateway-process fault simulations remain local-only; actual worker loss/recovery remains untested.

## 8. Live commands, exclusions, rollback, and final envelope

Live checks used read-only Ansible from mike-dev:

```sh
.venv/bin/ansible -i inventory/production/hosts.yml ai-5820-01,ai-ms-s1-max-01 -b -m shell -a 'python3 -c '\''import json,urllib.request,subprocess,os,time,pathlib; d=json.load(urllib.request.urlopen("http://127.0.0.1:8010/health?strict=true",timeout=3)); s=dict(x.split("=",1) for x in subprocess.check_output(["systemctl","show","aihost-orchestrator-gateway.service","-p","MainPID","-p","ActiveEnterTimestamp","-p","MemoryCurrent","-p","TasksCurrent"],text=True).splitlines() if "=" in x); pid=int(s["MainPID"]); cwd=os.readlink(f"/proc/{pid}/cwd"); p=pathlib.Path(cwd)/"ARTIFACT.json"; print(json.dumps({"observed_unix":time.time(),"host":os.uname().nodename,"release_id":d.get("release_id"),"ready":d.get("ready"),"workers":d.get("scheduler",{}).get("total_workers"),"active":d.get("scheduler",{}).get("active_work"),"queued":d.get("scheduler",{}).get("queued_work"),"systemd":s,"cwd":cwd,"manifest_sha256":subprocess.check_output(["sha256sum",str(p)],text=True).split()[0] if p.exists() else None,"env_sha256":subprocess.check_output(["sha256sum","/etc/local-ai/orchestrator/gateway.env"],text=True).split()[0],"unit_sha256":subprocess.check_output(["sha256sum","/etc/systemd/system/aihost-orchestrator-gateway.service"],text=True).split()[0],"recovery_timer":subprocess.check_output(["systemctl","is-active","aihost-gateway-activation-recovery.timer"],text=True).strip()},sort_keys=True))'\'''
```

The probe collected host identity, process release/cwd, strict readiness, worker counts, active/queued counts, unit/env/manifest hashes, service memory/tasks, and activation recovery timer status. No prompts, tokens, tool arguments, or personal data were requested or stored.

Safe live checks **not run** against the current final digest: exact-release readiness/smoke, auth on current MS-S1, current MS-S1 trace receipt, live tool/structured-output conformance. They are blocked by the stale automated reconcile source and current release mismatch. Live cancellation, worker loss, saturation/load, forced breaker, resource exhaustion, degraded startup, worker recovery, long-idle heartbeat, host failure, and production rollback exercise were not run because no documented safe isolated procedure existed. They are not inferred from fake tests.

Rollback/recovery: no intentional rollback was executed. Both recovery timers were active; no rollback to a new artifact was attempted. The separate controller's MS-S1 restoration to `7ebc19e` is recorded as drift, not a validated rollback rehearsal. Current exact `af703905…` artifact has not been installed; there is no final-deployment rollback result to claim.

Supported envelope remains limited to the documented authenticated TLS Chat Completions subset: one choice (`n=1`), text-only ordinary messages, selected capability-gated fields, and short normal/SSE completions on specifically observed routes. There is no full OpenAI API compatibility claim, no multi-choice, no broad tool/schema conformance claim, no fleet-wide least-busy, no HA, no load/goodput/performance promise, and no worker-loss recovery promise. The exact implementation artifact is not stable across both hosts.

**Final verdict: PARTIALLY SUPPORTED.** The canonical gateway suite and focused tests support code-level claims, and live evidence supports only the historical d34 smoke paths plus current health on both hosts. Provider conformance and operational qualification remain open, a full repository test still has an unrelated failure, and automated deployment drift prevents the reviewed artifact from being established on both supported hosts. Do not relabel as supported until those gates are closed with fresh evidence.

No commit or push was made.
