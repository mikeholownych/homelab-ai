# Homelab-AI Google gateway review and remediation completion

**Date:** 2026-12-06\
**Scope:** Homelab-AI only. No client repository was inspected or changed.\
**Readiness verdict:** **PARTIALLY SUPPORTED.** Source changes passed the gateway quality gate and were deployed through Ansible to `ai-5820-01`; bounded normal and streaming smoke checks passed there. `ai-ms-s1-max-01` remains on its prior release because its pre-deployment synthetic baseline returned no visible answer with `finish_reason=length` and a private-reasoning-field marker. That failure blocks a safe canary until the behavior is understood. HMG-05 remains open: production smoke does not substitute for operational qualification.

## 1. Checkout and preserved work

- Repository root: `/home/mike/Projects/aihost`
- Host: `mike-dev`; branch: `main`; HEAD: `c6269c195b40da021a1a945f658420a6bbd96df7` (`origin/main` matched at baseline).
- Pre-existing modified files preserved: `docs/superpowers/specs/2026-12-06-gateway-provider-contract.md`, `orchestrator_gateway/chat_contract.py`, `schemas/gateway-provider.openapi.json`, and `tests/test_gateway_provider_contract.py`.
- Pre-existing untracked files preserved: `HOMELAB_AI_GATEWAY_COMPLETION_2026-12-06T0846Z.md`, `HOMELAB_AI_GATEWAY_REVIEW_2026-12-06.md`, and `HOMELAB_AI_GATEWAY_REVIEW_2026-12-06T0807Z.md`.
- No commit or push was made. No client code, model configuration, firewall, TLS, credentials, or host provisioning was changed.

## 2. Google claim dispositions

The detailed claim ledger is [`2026-12-06-google-gateway-claims-ledger.md`](2026-12-06-google-gateway-claims-ledger.md). Runtime observations are distinct from inventory desired state.

| # | Disposition | Evidence summary |
|---|---|---|
| 1 | **Partially confirmed** | `ai-5820-01:8443` is live. Runtime health showed three heterogeneous workers (vLLM, Strata, llama.cpp/HIP), not two SYCL workers. Post-deploy 5820 health remained ready with all three workers healthy. |
| 2 | **Refuted** | Runtime model IDs and settings differ from the claimed pair. On 5820 the observed models were Qwen3.8-27B-INT4 and qwen3.8-flash-next-coder-iq1_m, both 64k context/4k reasoning budget; a remote Qwen3.8-27B HIP worker had 64k context and no reasoning. MS-S1 has separate ROCm and Vulkan models, with 64k and 32k contexts. |
| 3 | **Confirmed for a bounded observation** | At `ai-ms-s1-max-01`, the `20261206T1150Z` normal and stream probes returned HTTP 200 with `finish_reason=length`, zero visible answer characters, and a boolean private-reasoning-presence marker. Cause is unproven; no raw output or private reasoning was recorded. |
| 4 | **Partially confirmed** | The bounded MS-S1 observation exposed private reasoning presence; 5820 normal/stream probes returned `stop` and `[DONE]`. Code now strips private reasoning from public payloads, rejects unknown finish reasons and malformed completed tool arguments. The post-change smoke exercised only 5820; broad usage/tool/multichoice preservation is not established. |
| 5 | **Not verifiable as a live failure** | No idle timeout was induced or measured. No heartbeat was added. Source confirms stream headers wait for runtime stream start, so a post-header heartbeat would not address pre-header delay. |
| 6 | **Partially confirmed** | Provider 503/reset are classified as dispatch-ambiguous; only authoritative connection refusal is treated as pre-dispatch. Stable execution status/retry fields are exposed and covered locally. Fault states were not injected live. |
| 7 | **Partially confirmed** | Deterministic response caching exists; live semantic matching was disabled. Action-bearing/tool transcript requests now bypass lookup and write, including forced-cache requests; regression tests pass. |
| 8 | **Partially confirmed** | W3C trace context and `X-Request-ID` correlation exist; tracestate validation was tightened. OTLP is configured in 5820 desired state, but collector receipt and live trace propagation were not verified. |
| 9 | **Confirmed as already deployed** | `ai-ms-s1-max-01` is a separate live gateway with two healthy heterogeneous worker pools. No provisioning or model change occurred. |

## 3. HMG-01–HMG-06 disposition

| Finding | Status | Evidence and remaining limit |
|---|---|---|
| HMG-01 multiple choices silently collapsed | **Already resolved by explicit rejection** | `n > 1` is rejected before provider dispatch; `n=1` is the declared contract. Tests assert zero provider calls for rejected input. This is not multi-choice support. |
| HMG-02 missing `WWW-Authenticate` on 401 | **Already resolved** | Both gateway handlers include the Bearer challenge; auth tests check challenge and 403 distinction. RFC 9110 §15.5.2 is the source. |
| HMG-03 `least_busy` not load-ranked | **Already resolved in source** | Strategy orders by active-slot utilization with deterministic configured-order tie breaks; it is not queue-depth aware. Routing tests cover selection behavior. |
| HMG-04 incomplete semantic capability enforcement | **Partially implemented; open** | Capability validation and new output-integrity checks are locally tested and now live on 5820. The exhaustive feature-to-provider matrix and MS-S1 post-change behavior are not fully qualified. |
| HMG-05 operational qualification gaps | **Open** | No separate test environment exists. Only bounded low-rate smoke ran on production; no saturation, worker loss, resource exhaustion, cancellation under load, degraded startup, rollback exercise, performance/goodput, or failure-domain qualification was run. |
| HMG-06 missing versioned machine-readable contract | **Implemented; runtime parity partial** | OpenAPI 3.1.0 contract version `2026-12-06.v1`, route/schema checks, examples and support boundary exist. Schema presence does not establish full vendor API conformance. |

## 4. Specification, plan, and runbook

- Specification: [`2026-12-06-google-gateway-claims-spec.md`](../superpowers/specs/2026-12-06-google-gateway-claims-spec.md)
- Sequenced implementation plan: [`2026-12-06-google-gateway-remediation-plan.md`](../superpowers/plans/2026-12-06-google-gateway-remediation-plan.md)
- Claim ledger: [`2026-12-06-google-gateway-claims-ledger.md`](2026-12-06-google-gateway-claims-ledger.md)
- Live rollout/probe/rollback runbook: [`gateway-google-review-live-runbook.md`](../operations/gateway-google-review-live-runbook.md)
- Machine-readable contract: [`gateway-provider.openapi.json`](../../schemas/gateway-provider.openapi.json)

OpenAI Chat Completions is treated as a de facto vendor API convention, not a formal standard. The specification records the OpenAI API reference viewed 2026-12-06, W3C Trace Context Recommendation (2021-11-23), WHATWG SSE Living Standard revision (2026-12-05), and RFC 9110 (June 2022), with exact checked behavior and URLs.

## 5. Implementation and changed paths

Gateway behavior and regression coverage changed in:

- `orchestrator_runtime/runtime.py`, `orchestrator_runtime/cache.py`, `orchestrator_runtime/tracing.py`
- `orchestrator_gateway/asgi.py`, `orchestrator_gateway/server.py`, `orchestrator_gateway/chat_contract.py`
- `schemas/gateway-provider.openapi.json`
- `tests/test_gateway_platform.py`, `tests/test_gateway_provider_adapter_contract.py`, `tests/test_gateway_provider_contract.py`, `tests/test_gateway_release_identity.py`, `tests/test_orchestrator_runtime.py`, `tests/test_otlp_tracing.py`, `tests/test_response_cache.py`
- `roles/orchestrator_gateway/files/gateway-artifact.py`, `roles/orchestrator_gateway/tasks/main.yml`
- `inventory/production/host_vars/ai-5820-01.yml`, `inventory/production/host_vars/ai-ms-s1-max-01.yml` (desired release identity only)
- New probe support: `evaluations/engx/gateway_review_probe.py`, `playbooks/gateway_review_probe.yml`
- New task docs: the spec, plan, ledger, runbook and this completion report.

The release identity now binds the exact gateway module/dependency-lock manifest to a SHA-256 identity without requiring a commit. Computed digest: `cf87467ed4cb7deb2e1201fcd90ab544581e463d8f3a507412b060662fc7254c`. `n > 1` remains explicitly rejected. No SSE heartbeat was added because an idle failure was not demonstrated. Provider 503/reset now remain ambiguous; post-output stream failures do not emit a successful `[DONE]` terminal.

## 6. Local validation

All commands were run from the repository root using existing pinned environments; no packages were installed.

| Command | Result |
|---|---|
| `.venv/bin/pytest -q tests/test_orchestrator_runtime.py tests/test_gateway_provider_adapter_contract.py tests/test_gateway_platform.py tests/test_response_cache.py tests/test_otlp_tracing.py tests/test_gateway_provider_contract.py tests/test_gateway_auth_hardening.py tests/test_orchestrator_routing.py` | Exit 0; 159 passed; one Starlette/httpx deprecation warning. This run preceded final error-contract test additions. |
| `.venv/bin/pytest -q tests/test_gateway_provider_contract.py tests/test_gateway_provider_schema.py tests/test_gateway_provider_adapter_contract.py tests/test_orchestrator_runtime.py tests/test_response_cache.py tests/test_otlp_tracing.py` | Exit 0; 75 passed; one Starlette/httpx deprecation warning. |
| `.venv/bin/pytest -q tests/test_gateway_provider_contract.py tests/test_gateway_provider_schema.py` | Exit 0; 34 passed; one Starlette/httpx deprecation warning. |
| `.venv/bin/pytest -q tests/test_gateway_release_identity.py tests/test_gateway_activation.py tests/test_gateway_provider_contract.py tests/test_gateway_provider_schema.py` | Exit 0; 39 passed; one Starlette/httpx deprecation warning. |
| `sh scripts/check-gateway-quality` (captured with `CHECK_GATE_EXIT_CODE`) | **Exit 0; 315 passed in 91.88s.** Uses existing `.venv-gateway-test` with warnings treated as errors. |
| `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/inference.yml --syntax-check` | Exit 0 after deployment-role changes. |
| `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_review_probe.yml --syntax-check` | Exit 0. |
| `.venv/bin/python roles/orchestrator_gateway/files/gateway-artifact.py . roles/orchestrator_gateway/files/gateway-requirements.lock --digest` | Output exactly matched `cf87467ed4cb7deb2e1201fcd90ab544581e463d8f3a507412b060662fc7254c`. |

The final gateway quality gate passed. Tests with local fakes do not prove live interoperability or operational qualification.

## 7. Controlled deployment and live checks

All Ansible operations ran from `mike-dev` while holding `/home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock`.

**Pre-deploy check mode:**

```sh
flock --wait 60 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/inference.yml --check --diff --tags orchestrator --skip-tags gateway_tls --limit ai-5820-01
```

Recap: `ok=43 changed=12 unreachable=0 failed=0 skipped=23`. TLS tasks were excluded; review scope was the gateway role.

**Canary deployment, only `ai-5820-01`:**

```sh
flock --wait 60 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/inference.yml --tags orchestrator --skip-tags gateway_tls --limit ai-5820-01
```

Ansible recap: `ok=64 changed=15 unreachable=0 failed=0 skipped=2 rescued=0 ignored=0`. Activation began `2026-12-06 12:23:38 UTC`; strict readiness passed and activation journal returned to `idle`. No rollback was triggered.

Post-deploy runtime evidence for `ai-5820-01`:

- Service active; TLS listener `10.0.8.5:8443`; local listener `127.0.0.1:8010`.
- Strict health ready/healthy; all three configured workers healthy and idle.
- Release ID: `t5820-gateway-sha256-cf87467ed4cb7deb2e1201fcd90ab544581e463d8f3a507412b060662fc7254c`.
- Artifact file SHA-256: `f23ff4ce26fae07035d26a63794abed0cb610c324de864f52272d54e217340c0`.
- Active gateway environment SHA-256: `12a38ee5ebba0ea540112d628d27a70f28a15cacff20bb6d4274527184b7fe4f`.
- Systemd unit SHA-256: `7d005c66a7c19d3587f92dbdbbbf74a290693ebe03f33addef8f8ffe1b7b9f1c`.
- Previous known-good release remains `t5820-gateway-7ebc19e`; rollback was available but not used.

Post-deploy probe command:

```sh
flock --wait 60 /home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_review_probe.yml --limit ai-5820-01 -e review_probe_run_id=20261206T1225Z
```

Run `20261206T1225Z` passed both low-rate synthetic normal and streaming requests: HTTP 200, `stop`, choice index 0, stream `[DONE]`, five visible output characters, no private reasoning field, expected vLLM lead route and cache bypass. Redacted metadata is at `evidence/gateway-google-review/20261206T1225Z/ai-5820-01.json` (mode 0600). Earlier 5820 baseline run `20261206T1150Z` also passed. These are narrow smoke checks, not broad protocol or capacity evidence.

**MS-S1 deployment status:** No deployment was attempted on `ai-ms-s1-max-01`. Its observed live release remains `ms-s1-gateway-7ebc19e`. The `20261206T1150Z` baseline failed the known-good short-answer assertion (HTTP 200, `length`, zero visible answer characters, private-reasoning marker), so rollout was stopped per the pre-deployment safety gate. No second inference was sent there. The configured desired release ID is content-addressed, but that does not mean it is deployed.

Final read-only strict health at `2026-12-06T12:31:37Z` confirmed both gateways active/healthy/ready and idle. 5820 still reported the content-addressed release with all three workers healthy; MS-S1 still reported `ms-s1-gateway-7ebc19e` with both ROCm and Vulkan workers healthy. This is a point-in-time health check, not a recovery or availability qualification.

No live queue saturation, worker loss/restart, forced breaker, memory exhaustion, cancellation fault, invalid-auth lockout probe, benchmark, tool execution, or collector-receipt check was performed. The MS-S1 baseline command exited 2 due to its failed assertion; host health remained active/ready. HMG-05 stays open.

## 8. Remaining work and owners

| Owner | Action | Closure evidence / dependency |
|---|---|---|
| Gateway maintainer | Diagnose MS-S1 `length`/empty-visible-output behavior without recording reasoning; add/retain regression coverage for incomplete tool output and stream termination. | Exact worker/runtime/model identity, deterministic local tests, then safe live baseline approval before any rollout. |
| Gateway maintainer | Complete semantic request support matrix and provider evidence coverage across all configured adapters. | Table-driven tests demonstrate each unsupported semantic request is rejected before dispatch or routed only to evidenced providers. |
| Release/operator | Decide whether to retry MS-S1 rollout after its baseline issue is resolved. | Current health and release identity, reviewed Ansible plan, successful plain/stream preflight, rollback path. |
| Operations owner | Run operational qualification in a representative non-production environment when available. | Exact-release evidence for streaming idle/cancel, worker loss/recovery, limits, latency/TTFT/goodput, degraded startup, rollback, and host failure domain. No such environment is available now. |

### Readiness limits

The deployed 5820 code passed the stated source quality gate and a narrow normal/stream smoke. The second gateway is not updated. Capability coverage, cross-provider interoperability, live telemetry receipt, and production failure/load behavior remain incomplete. Do not claim broad API compatibility, fully provider-neutral routing, production readiness, or HMG-05 closure from this evidence.
