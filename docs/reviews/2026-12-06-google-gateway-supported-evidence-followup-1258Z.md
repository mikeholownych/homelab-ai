# Homelab-AI Gateway supported-by-evidence follow-up

**Evidence cut:** 2026-12-06 12:58 UTC\
**Verdict:** **PARTIALLY SUPPORTED**\
**Scope:** Homelab-AI only. Both configured production gateway hosts are in scope, including MS-S1. This report supersedes the earlier statement that MS-S1 rollout remained blocked.

## 1. Checkout and preservation

- Repository: `/home/mike/Projects/aihost` on `mike-dev`.
- Branch: `main`; HEAD: `c6269c195b40da021a1a945f658420a6bbd96df7` (`origin/main` matched).
- The checkout was already dirty at task start: 19 tracked files had modifications and the review/spec/plan/probe/runbook work was untracked. Those changes were inspected and preserved. This continuation appended dated evidence to the existing claims ledger, spec and plan; updated the existing probe/runbook to handle the discovered token-budget case and verify SSE terminal uniqueness; and added this new report. It did not reset, clean, stash, commit or push.
- No Nexus Code or other client repository was inspected, changed, tested or deployed. No model selection, worker configuration, TLS, firewall, credential or inventory topology was changed.

## 2. Specification, plan and implementation

- Claim specification and operating envelope: [`2026-12-06-google-gateway-claims-spec.md`](../superpowers/specs/2026-12-06-google-gateway-claims-spec.md).
- Ordered plan and follow-up: [`2026-12-06-google-gateway-remediation-plan.md`](../superpowers/plans/2026-12-06-google-gateway-remediation-plan.md).
- Maintained provider contract: [`2026-12-06-gateway-provider-contract.md`](../superpowers/specs/2026-12-06-gateway-provider-contract.md); machine-readable OpenAPI 3.1.0 subset: [`gateway-provider.openapi.json`](../../schemas/gateway-provider.openapi.json), version `2026-12-06.v1`.
- Claim ledger: [`2026-12-06-google-gateway-claims-ledger.md`](2026-12-06-google-gateway-claims-ledger.md).
- Existing gateway implementation changes in the checkout are in `orchestrator_gateway/{asgi.py,chat_contract.py,server.py}`, `orchestrator_runtime/{cache.py,runtime.py,tracing.py}`, the gateway Ansible role and release identity helper, schema, and focused tests. This continuation did not change gateway runtime modules.
- Probe/report/runbook changes: `evaluations/engx/gateway_review_probe.py`, `playbooks/gateway_review_probe.yml`, and [`gateway-google-review-live-runbook.md`](../operations/gateway-google-review-live-runbook.md).

The contract targets a documented Chat Completions subset as a vendor convention, not a formal standard and not full OpenAI API compatibility. Formal HTTP, SSE and W3C references are recorded in the spec: RFC 9110, WHATWG Server-sent events and W3C Trace Context. `n=1` is the only supported choice count; `n>1`, strict tool/JSON schema modes and unknown semantic fields are rejected. Capability evidence gates tools, structured output, vision and reasoning. Routing uses deterministic rules; `least_busy` means fresh process-local active-slot utilization, not queue depth or distributed load. The two live gateway hosts have independent front doors, but no gateway failover or host failure test has been demonstrated.

## 3. Local validation

Commands run from the repository root; no dependency was installed for local checks.

| Command | Result |
|---|---|
| `sh scripts/check-gateway-quality` | Exit 0; **315 passed in 93.28s**; warnings treated as errors. |
| `.venv-gateway-test/bin/python -m pytest -W error -q tests/test_gateway_provider_contract.py tests/test_gateway_provider_schema.py tests/test_gateway_provider_adapter_contract.py tests/test_orchestrator_runtime.py tests/test_response_cache.py tests/test_otlp_tracing.py tests/test_orchestrator_routing.py tests/test_gateway_auth_hardening.py` | Exit 0; **119 passed in 16.27s**. |
| `git diff --check && .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/inference.yml --syntax-check && .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_review_probe.yml --syntax-check && .venv/bin/python roles/orchestrator_gateway/files/gateway-artifact.py . roles/orchestrator_gateway/files/gateway-requirements.lock --digest` | Exit 0; digest `cf87467ed4cb7deb2e1201fcd90ab544581e463d8f3a507412b060662fc7254c`. |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -c 'import ast; from pathlib import Path; ast.parse(Path("evaluations/engx/gateway_review_probe.py").read_text())' && .venv/bin/python evaluations/engx/gateway_review_probe.py --help >/dev/null` | Exit 0 after probe-cap changes. |
| `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_review_probe.yml --syntax-check` | Exit 0 after probe-cap changes. |
| `git diff --check` | Exit 0 after all edits. |

Relevant test identifiers include `test_n_greater_than_one_is_rejected_before_any_provider_dispatch`, `test_n_one_retains_single_choice_contract`, `test_provider_503_is_reported_as_ambiguous_and_not_retryable`, `test_midstream_provider_failure_is_generation_started_without_done`, `test_feature_request_does_not_reach_worker_without_capability`, `test_parallel_tools_require_parallel_tool_capability`, `test_tool_call_history_requires_tool_capability`, `test_malformed_tool_semantics_fail_before_dispatch`, `test_nonstream_adapter_preserves_single_choice_finish_reason_and_usage`, `test_stream_adapter_preserves_usage_finish_and_done_termination`, `test_runtime_rejects_unrepresentable_finish_and_malformed_completed_tool_calls`, `test_runtime_does_not_expose_provider_private_reasoning`, `test_least_busy_ranks_known_utilization_and_uses_pool_name_for_ties`, `test_least_busy_unknown_load_is_not_zero_and_preserves_unknown_order`, `test_least_busy_equal_utilization_tie_and_concurrent_decisions_are_deterministic`, `test_expired_jwt_is_401_with_bearer_challenge`, `test_valid_but_under_scoped_identity_is_403_without_challenge`, `test_action_bearing_requests_bypass_cache_even_when_forced`, `test_malformed_tracestate_is_dropped_without_trusting_or_replacing_valid_traceparent`, and both schema/route consistency tests in `tests/test_gateway_provider_schema.py`.

The canonical full repository suite was not run. The quality gate and focused suites are source-level/local evidence, not live interoperability or failure qualification. The XERJ node was under its memory breaker during this turn; a new local prefix could not be indexed. The only changes after that failure were to the already-used bounded probe harness and documentation, not gateway runtime source.

## 4. Live inventory, identities and baseline

All Ansible commands below ran on `mike-dev` under `/home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock`.

| Host | Live endpoint and model/worker observations | Current identity and health |
|---|---|---|
| `ai-5820-01` | TLS `10.0.8.5:8443`, management `127.0.0.1:8010`; workers `b0-live-vllm-worker1` (vLLM, `Qwen3.8-27B-INT4`, lead), `b0-live-strata-deep-worker` (Strata, `qwen3.8-flash-next-coder-iq1_m`, deep), and remote `ms-s1-hip-qwen38-27b` (llama.cpp/HIP, `Qwen3.8-27B-UD-Q4_K_M`, rocm). | `t5820-gateway-sha256-cf87467ed4cb7deb2e1201fcd90ab544581e463d8f3a507412b060662fc7254c`; at `2026-12-06T12:58:33.489465Z`, service active, healthy/ready, 3/3 workers healthy, 0 active and 0 queued. |
| `ai-ms-s1-max-01` | TLS `10.0.8.6:8443`, management `127.0.0.1:8010`; workers `ms-s1-hip-qwen38-27b` (llama.cpp/HIP/Gufo, `Qwen3.8-27B-UD-Q4_K_M`, rocm; alias `engineering/interactive-rocm`) and `ms-s1-vulkan-qwen36-mtp` (llama.cpp/Vulkan, `Qwen3.6-35B-A3B-MTP-UD-Q4_K_M`, moe; alias `engineering/interactive-moe`). | `ms-s1-gateway-sha256-cf87467ed4cb7deb2e1201fcd90ab544581e463d8f3a507412b060662fc7254c`; at `2026-12-06T12:58:33.396893Z`, service active, healthy/ready, 2/2 workers healthy, 0 active and 0 queued. |

Both gateways run the same content-addressed source/dependency artifact digest, but separate deployment releases and configuration files. On MS-S1 after deployment, artifact manifest SHA-256 was `f23ff4ce26fae07035d26a63794abed0cb610c324de864f52272d54e217340c0`, gateway environment SHA-256 `9e84289ee7c9ebe2ac3dae0fc5b475f64e39e94ef0fd486ba22373171f14c180`, and systemd unit SHA-256 `35e2108d5bd9af117bb210991c77310a8c588cf5b22d81c20651f09756d09bf7`. The staged-source verifier recomputed the release digest exactly. The previous MS-S1 environment and unit hashes were respectively `0002a566e0cb8f215f24caa982f255c794b264236e890fb92bf53cab6e9a34da` and `812da89cb39802b5ff3b326968e805b6b9df1136c494d765e85994803ad703a0`.

The old MS-S1 baseline at `2026-12-06T11:50:36Z` used `max_tokens=32`. The provider returned `finish_reason=length`, empty visible content, `completion_tokens=32` and `reasoning_tokens=32`. The request had asked for a tiny exact answer, but its cap was consumed before answer generation. The new gateway correctly preserves `length` and filters private reasoning. The probe harness now allows a recorded cap (default 32, maximum 512). A 256-token cap was selected for this bounded smoke; it does not change the public default or model settings.

Resource observations at `2026-12-06T12:56:58–12:56:59Z`, before the final MS-S1 probe: MS-S1 gateway cgroup `MemoryCurrent=37,289,984`, `MemoryMax=1,073,741,824`, `TasksCurrent=6`, `TasksMax=256`; host available memory `67,644,710,912` bytes. 5820 gateway cgroup `MemoryCurrent=67,059,712`, `MemoryMax=1,073,741,824`, `TasksCurrent=8`, `TasksMax=256`; host available memory `46,864,011,264` bytes. These are point-in-time observations, not capacity or stress tests.

## 5. MS-S1 rollout and bounded validation

Pre-deploy check command:

```sh
flock --wait 60 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock \
  .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/inference.yml \
  --check --diff --tags orchestrator --skip-tags gateway_tls --limit ai-ms-s1-max-01
```

It exited 0 (`ok=43 changed=12 failed=0 skipped=23`). The reviewed expected changes were a new immutable gateway release directory and isolated virtualenv from the existing hash-pinned lock, new release manifest, and gateway environment/unit paths referencing the new release. No TLS, worker/model, firewall or other service changes were in the diff. Immediately before deployment at 12:49:40Z, the host was active/ready, idle, and both workers were healthy.

Deployment command:

```sh
flock --wait 60 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock \
  .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/inference.yml \
  --tags orchestrator --skip-tags gateway_tls --limit ai-ms-s1-max-01
```

The controlled one-host rollout completed by `2026-12-06T12:52:34Z`, exit 0, `ok=64 changed=15 unreachable=0 failed=0 skipped=2`. The activation journal committed, readiness reported the new release, and service/recovery timer were active. No rollback was triggered. The old release `ms-s1-gateway-7ebc19e` remains on disk as the rollback target; its ID and the active recovery timer were verified after deployment.

The first post-deploy bounded run was:

```sh
flock --wait 60 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock \
  .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_review_probe.yml \
  --limit ai-ms-s1-max-01 -e review_probe_run_id=20261206T1253Z -e review_probe_max_tokens=256
```

It exited 0 with two HTTP 200 results and `finish_reason=stop`; its metadata is `evidence/gateway-google-review/20261206T1253Z/ai-ms-s1-max-01.json` (mode 0600). The harness was then strengthened to fail on duplicate `[DONE]` and to compare the stream content hash to the synthetic expected answer. That modified harness was validated with Python AST parsing, `--help`, Ansible syntax-check and `git diff --check`.

The stronger second run was:

```sh
flock --wait 60 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock \
  .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_review_probe.yml \
  --limit ai-ms-s1-max-01 -e review_probe_run_id=20261206T1257Z -e review_probe_max_tokens=256
```

It exited 0 (`ok=5 changed=1 failed=0`). At `12:57:11–12:57:13Z`, the normal request took 1.394137s and stream 0.780815s. Both had HTTP 200, choice index 0, `stop`, five characters matching the expected answer hash, cache bypass, and no public private-reasoning field. The stream had exactly one finish reason, exactly one `[DONE]`, zero error events and zero comment heartbeats. Both routed via `engineering/interactive-rocm` to `ms-s1-hip-qwen38-27b`. Completion usage was 46 tokens (43 reasoning) in each response. Metadata is `evidence/gateway-google-review/20261206T1257Z/ai-ms-s1-max-01.json` (mode 0600); prompts, answer text, reasoning content, credentials and tool arguments are not stored.

At `12:58:33Z`, strict health on both hosts again showed the new 5820/MS-S1 release IDs, active services, healthy workers and zero active/queued work. Warning/error journal query for MS-S1 returned `-- No entries --`. No rollback occurred.

## 6. HMG-01 through HMG-06 disposition

| Finding | Status and evidence | Live status and remaining action |
|---|---|---|
| HMG-01 choices collapsed | **Resolved for the documented `n=1` contract.** `chat_contract.py` rejects `n>1` before dispatch; `test_n_greater_than_one_is_rejected_before_any_provider_dispatch`, `test_n_one_retains_single_choice_contract`, and adapter tests enforce cardinality/index, finish reason and usage. Multiple choices are explicitly unsupported. | `PASS_LIVE` for one choice on 5820 and MS-S1. The rejection path itself is `PASS_LOCAL_ONLY`. |
| HMG-02 missing 401 challenge | **Code fix and local auth tests pass.** Both handlers add Bearer `WWW-Authenticate`; 403 remains distinct. Tests include `test_expired_jwt_is_401_with_bearer_challenge` and `test_valid_but_under_scoped_identity_is_403_without_challenge`. | Live 401/403 was `NOT_RUN_RISK`; no invalid credential probe was sent. Do not claim live HTTP auth semantics verified. |
| HMG-03 least_busy fallback | **Resolved in source/local routing tests.** Active-slot utilization is fresh and deterministic with stable tie behavior; unknown load is ordered after known values, never treated as zero. Tests: `test_least_busy_ranks_known_utilization_and_uses_pool_name_for_ties`, `test_least_busy_unknown_load_is_not_zero_and_preserves_unknown_order`, `test_least_busy_equal_utilization_tie_and_concurrent_decisions_are_deterministic`. | Live route headers were stable for tested aliases, but no least_busy multi-request/load behavior was induced. Queue-aware/distributed routing is not claimed. |
| HMG-04 semantic capabilities | **Partially resolved; remains open.** Versioned support matrix, strict ingress, fail-closed fake-provider eligibility, private-reasoning filtering, finish/tool-output validation and unsupported strict schema rejection have local coverage. See `test_feature_request_does_not_reach_worker_without_capability`, `test_parallel_tools_require_parallel_tool_capability`, `test_tool_call_history_requires_tool_capability`, `test_malformed_tool_semantics_fail_before_dispatch`, `test_runtime_rejects_unrepresentable_finish_and_malformed_completed_tool_calls`, and `test_runtime_does_not_expose_provider_private_reasoning`. | Ordinary non-tool text is `PASS_LIVE` on both hosts. Real-provider tool/schema/reasoning feature conformance is incomplete, and no tool-call payload was requested in production. Complete per-provider conformance or explicitly reject any feature lacking evidence. |
| HMG-05 operations qualification | **Open.** There is no separate test environment. | Normal/stream smoke, health, queue state and point-in-time resource signals are `PASS_LIVE`. Cancellation, idle timeout/heartbeat, worker loss/recovery, saturation, forced breaker, resource exhaustion, degraded startup, rollback exercise, load/goodput and host failure are `NOT_RUN_RISK` or `PASS_LOCAL_ONLY`. Do not perform those disruptive cases on serving hosts without an isolated safe procedure. |
| HMG-06 versioned machine-readable contract | **Implemented for the documented subset; parity remains partial.** OpenAPI 3.1.0 v`2026-12-06.v1`; tests `test_openapi_json_and_embedded_request_schemas_are_valid` and `test_openapi_method_paths_match_asgi_route_declarations`. | The simple normal/stream subset was exercised live. Every schema field, error and admin path was not. Schema presence is not blanket runtime conformance. |

## 7. Google assertion ledger

| # | Disposition | Evidence and residual |
|---|---|---|
| 1 topology | **Partially confirmed; original two-SYCL description refuted.** Current runtime is two independent gateway hosts with three workers on 5820 and two on MS-S1; current models and engines are listed in §4. | Live health observed both host identities and worker sets. No HA claim. |
| 2 model IDs/context | **Refuted as stale.** Current live identities differ from the asserted model pair; capacities and aliases are health/inventory specific. | Desired inventory is not used as runtime proof; exact runtime IDs are recorded in §4. |
| 3 reasoning/truncation | **Confirmed for the original 32-token MS-S1 probe, safely bounded.** Its 32 completion tokens were all reasoning and finish was `length`; new gateway preserved `length` and filtered private reasoning. | At 256 tokens, new MS-S1 release returned a visible short answer and `stop`. This does not imply every cap avoids truncation. |
| 4 choices, finish, usage, tools, SSE | **Partially resolved.** Contract rejects `n>1`; local tests cover index, finish, usage, malformed tool output and incomplete stream. Both hosts returned one correct short normal/stream result; no private reasoning leaked in those new-release smokes. | Cross-provider and tool-call conformance is incomplete. |
| 5 heartbeat/idle timeout | **Unverified, not reproduced.** No heartbeat was added. Headers wait for stream start; no idle was deliberately induced and downstream idle timeout is unknown. | Short streams produced zero comment heartbeats; cannot establish whether one is needed. |
| 6 error/execution certainty | **Implemented locally, live fault semantics unverified.** Provider 503/reset are ambiguous; pre-dispatch and post-output stream states are covered in tests; mid-stream failure emits no success `[DONE]`. | No live provider failure or dispatch fault was induced. |
| 7 semantic cache | **Semantic matching was disabled in observed live health (`semantic_enabled=false`).** Deterministic cache exists; action/tool transcripts bypass lookup/write even when forced; local regression test passes. | Both MS-S1 probes explicitly bypassed cache. No live action-bearing cache request was sent. |
| 8 W3C trace/correlation | **Partially confirmed in code.** Traceparent validation, tracestate sanitizing and request ID correlation have local tests. | Live probe verified `X-Request-ID` response correlation but sent no traceparent and did not verify collector receipt. |
| 9 heterogeneous hosts | **Confirmed as deployed design; no new host was provisioned.** MS-S1 is already live and is now on the same exact gateway artifact digest. | Its ROCm route passed the bounded smoke. Vulkan route and cross-engine feature conformance remain unqualified. |

## 8. Supported envelope and remaining blocker

The strongest live-supported subset at this evidence cut is the authenticated TLS Chat Completions path with `n=1`, ordinary synthetic text input, cache bypass, and short normal/stream completions on the recorded current releases and tested routes: 5820's vLLM lead route and MS-S1's ROCm/Gufo route. The 256-token probe cap was test-only; it is not a published minimum or global performance target. One short response per mode is a smoke, not latency or goodput qualification. Other documented fields remain subject to the contract's capability/validation rules and local tests; unsupported fields are rejected. There is no claim of full OpenAI API compatibility.

The goal cannot reach **SUPPORTED BY EVIDENCE** with the current operating constraints: HMG-05 requires representative operational qualification, but no separate test environment exists and the required fault/load/restart/cancellation cases would disrupt serving hosts. HMG-04 also needs broader real-provider feature conformance. Those are explicit blockers, not favorable assumptions. The evidence supports **PARTIALLY SUPPORTED** for the narrow smoke-tested subset only.

No live cancellation, idle heartbeat/timeout, authentication challenge, 403, action-bearing cache, tool call, provider error, saturation/load, worker loss/recovery, forced breaker, degraded startup, resource exhaustion, rollback exercise, or host failure test was performed. No inference request was made on 5820 during this continuation because read-only health saw active work at 12:41 UTC; its prior 12:25 normal/stream live smoke remains the evidence for that host.

## 9. Independent closure review

The final diff and current health were reviewed separately from the earlier implementation record. The quality gate and focused tests were rerun in this continuation. Both current deployment IDs match the recomputed source/dependency digest; both hosts were active, healthy and idle at 12:58:33Z. MS-S1's old release and recovery timer remain available; deployment did not require rollback. Open findings and `NOT_RUN_RISK` cases above are not closed by the two short live smokes.

No commit or push was made.
