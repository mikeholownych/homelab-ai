# Homelab-AI Gateway work completion report

**Date:** 2026-12-06\
**Readiness:** **PARTIALLY SUPPORTED**. The gateway now has a bounded, versioned Chat Completions subset and regression coverage for the confirmed code defects HMG-01 through HMG-03. Semantic capability enforcement is materially stronger but is not independently qualified across real heterogeneous providers. HMG-05 is open because no non-production deployment was identified or exercised. Repository tests do not establish production readiness, complete provider interoperability, or formal conformance to the OpenAI API.

## 1. Current checkout and protection

- Root: `/home/mike/Projects/aihost`
- Branch: `main`
- HEAD: `54bcce4ddbe6ccdacc56fd11b9b17dd714c118fe`
- Initial worktree: tracked files clean; two pre-existing untracked review reports present. Both were read and left untouched: `HOMELAB_AI_GATEWAY_REVIEW_2026-12-06.md` and `HOMELAB_AI_GATEWAY_REVIEW_2026-12-06T0807Z.md`.
- No service, production endpoint, deployment, host configuration, credential, Git history, or dependency was changed. No commit or push was made.

The baseline in [the specification](docs/superpowers/specs/2026-12-06-gateway-provider-contract.md) records each finding against the starting checkout. At that point HMG-01..04 and HMG-06 were still valid; HMG-05 was an existing operations evidence gap. The baseline sources and line references are cited there.

## 2. Finding disposition

| ID | Status | Work and evidence | Remaining limit / external dependency |
|---|---|---|---|
| HMG-01 | **Implemented and validated** | Contract v1 explicitly supports `n=1`; ingress rejects `n>1` with 422 before adapter dispatch (`orchestrator_gateway/chat_contract.py:70-76`, sync validation at `orchestrator_gateway/server.py:453-457`, ASGI at `orchestrator_gateway/asgi.py:300-303`). Provider adapter rejects invalid choice count/index (`orchestrator_runtime/runtime.py:415-420`, streaming at `:519-526`). Tests: `tests/test_gateway_provider_contract.py`, `tests/test_gateway_provider_adapter_contract.py`; fake provider now emits required index in `tests/fake_llama.py:150`. | Multi-choice generation is deliberately not supported. Supporting it requires a new end-to-end contract and provider capability evidence. |
| HMG-02 | **Implemented and validated** | Unauthorized helpers add Bearer challenges (`orchestrator_gateway/asgi.py:155-162`, `orchestrator_gateway/server.py:202-207`); tests cover missing, malformed, invalid/expired credentials and distinguish 403 under-scope responses (`tests/test_gateway_auth_hardening.py`). RFC 9110 §15.5.2 and §11.6.1 require a challenge on 401. | The configured public auth scheme is Bearer; challenge does not disclose credential validation detail. |
| HMG-03 | **Implemented and validated** | Atomic active/slot snapshot (`orchestrator_runtime/admission.py:124-129`) is aggregated (`orchestrator_runtime/runtime.py:1182-1204`) and used for deterministic pool ranking with pool-name tie break; missing/invalid load is ranked after known loads in configured order (`orchestrator_runtime/routing.py:503-523`). Runtime route returns `strategy`, stable `reason_code`, and the selection reason (`orchestrator_runtime/runtime.py:1580-1588`); tests cover ordered load, unknown load, ties, concurrency and returned reason code. | This is process-local active-slot utilization, not queue-depth or distributed load awareness. Per-worker exclusion reasons are not yet exposed, so full route explainability is not claimed. |
| HMG-04 | **Partially implemented** | Shared validator runs before dispatch (`orchestrator_gateway/chat_contract.py:56-75`, ASGI and sync ingress references above); unknown semantic keys and unsupported content types fail closed; malformed known fields return 400. Tools, structured output, vision, parallel tools and explicit reasoning require corresponding evidence/policy. Local tests assert ineligible fake providers receive no calls (`tests/test_gateway_provider_contract.py`). A bounded production probe later found a tool-contract failure on `engineering/lead` while `engineering/deep` passed; see §6.1. | Accepted sampling and token-control fields are passed through; provider-specific semantic preservation has not been verified against a representative set of real providers. The observed production lead failure also needs diagnosis. Keep provider-neutrality and complete semantic equivalence claims open pending conformance runs. |
| HMG-05 | **Open / incomplete qualification** | Bounded production smoke and concurrency/load probes were executed after explicit user authorization; details and limits are in §6.1. The non-production procedure and evidence template remain at `docs/operations/gateway-provider-qualification.md`, `docs/operations/gateway-qualification-evidence.schema.json`, and `docs/operations/templates/gateway-qualification-evidence.template.json`. | Worker loss/recovery, host resource-limit and degraded-start tests, rollback, single-host recovery, stable-baseline repeat measurements, and exact current-checkout release qualification remain open. |
| HMG-06 | **Implemented and validated within the documented subset** | OpenAPI 3.1.0 contract version `2026-12-06.v1` added at `schemas/gateway-provider.openapi.json`; support matrix, examples, exclusions and version policy are in the specification. Consistency test checks documented paths/methods against ASGI route declarations (`tests/test_gateway_provider_schema.py:33-46`); schema, references, and evidence template were validated locally. | Schema presence is not runtime conformance. This is a gateway subset and does not claim full OpenAI API compatibility. Extend contract tests as the supported endpoint surface evolves. |

## 3. Specification and plan

- Specification: [gateway provider contract](docs/superpowers/specs/2026-12-06-gateway-provider-contract.md)
- Sequenced implementation plan: [gateway provider contract plan](docs/superpowers/plans/2026-12-06-gateway-provider-contract-plan.md)
- API schema: [OpenAPI 3.1 contract](schemas/gateway-provider.openapi.json)
- Operational procedure: [non-production qualification runbook](docs/operations/gateway-provider-qualification.md)

The user-recommended order was retained: revalidate baseline, write contract/plan, enforce ingress and capability semantics, address auth and routing, add schema/docs and qualification procedure, then validate. One deliberate contract decision is to reject `n>1` before dispatch instead of promising unsupported multi-choice behavior. The OpenAI Chat Completions API is a de facto vendor contract, not a formal IETF/ISO standard. The compatibility source was the OpenAI Chat Completions API reference (`https://developers.openai.com/api/reference/resources/chat`, accessed 2026-12-06; no fixed version identifier published there). HTTP behavior was checked against RFC 9110 (June 2022, `https://www.rfc-editor.org/rfc/rfc9110.html`, including §§11.6.1, 15.5.2 and 15.5.6). SSE framing was checked against the WHATWG HTML Living Standard (`https://html.spec.whatwg.org/multipage/server-sent-events.html`, page updated 2026-12-05). OpenAI JSON chunk shape and `[DONE]` are vendor conventions, not requirements of the SSE standard.

## 4. Implementation summary

- Added shared request validation across ASGI and sync gateway ingress. Unsupported semantic inputs no longer become empty capability requirements or reach providers silently.
- Defined `n=1` contract behavior and validated provider response choice count/index in JSON and streaming adapters.
- Added Bearer challenge headers to unauthorized paths while preserving challenge-free 403 responses.
- Implemented deterministic `least_busy` pool ordering from a locked local admission snapshot. Unknown load is not treated as zero. The strategy does not measure queue depth.
- Added OpenAPI schema, schema/route consistency tests, support matrix, and a bounded operational qualification runbook/evidence template.
- Updated the local fake provider fixture to return choice index 0; this was required by the newly enforced response contract.
- Corrected two quality-test fixtures to send a valid user message and a provider choice with index 0, so those tests now exercise their intended streaming and metadata behavior under strict request/response validation.

## 5. Validation

### Automated tests

Command:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. .venv/bin/python -m pytest -p no:cacheprovider -q \
  tests/test_gateway_provider_contract.py \
  tests/test_gateway_provider_schema.py \
  tests/test_gateway_provider_adapter_contract.py \
  tests/test_gateway_auth_hardening.py \
  tests/test_orchestrator_routing.py \
  tests/test_smart_gateway_enterprise.py \
  tests/test_orchestrator_gateway.py \
  tests/test_streaming_backpressure.py \
  tests/test_gateway_fast_admission.py \
  tests/test_gateway_platform.py
```

Result: **exit 0; 163 passed, 1 warning**. Warning: installed Starlette test client reports that `httpx` fallback is deprecated in favor of `httpx2`; the repository's dedicated `.venv-gateway-test` is absent. No dependencies were installed. Tests use local fakes and do not prove real backend interoperability.

### Schema and worktree checks

- `python3 -m json.tool schemas/gateway-provider.openapi.json >/dev/null` — exit 0.
- `python3 -m json.tool docs/operations/gateway-qualification-evidence.schema.json >/dev/null` — exit 0.
- `python3 -m json.tool docs/operations/templates/gateway-qualification-evidence.template.json >/dev/null` — exit 0.
- `.venv/bin/python` validation — OpenAPI component schemas and local component references valid; evidence schema valid; template validates with format checks; installed `jsonschema` version 4.26.0.
- `git diff --check` — exit 0.
- Final `git status --short --branch` and `git rev-parse HEAD` confirmed branch/HEAD unchanged and both original untracked reports preserved.

The test environment was initially absent. After the user explicitly authorized installing the missing packages, I created the ignored `.venv-gateway-test` with Python 3.12.3 and synchronized the exact hash-pinned, wheel-only lock. No project dependency or lock file was changed. The former blocked attempts were `sh scripts/check-gateway-quality` (exit 127: `.venv-gateway-test/bin/python` absent) and `GATEWAY_TEST_PYTHON=.venv/bin/python sh scripts/check-gateway-quality` (exit 1: missing `httpx2`).

At this stage of the work, before the latest HMG-04 strict-mode change, the exact quality gate reported **exit 1; 300 passed, 2 failed in 212.32s**. Both failures are `tests/test_gateway_release_identity.py`, which assert production release IDs still name code identical to commit `e8e41807b4dfe57766f29037c789efea4c342684`. The gateway source in this checkout has authorized, uncommitted changes, so this release identity check correctly blocks treating the working tree as that deployed release. I preserved both checks and the deployed release IDs. The other two failures from the first run were test-fixture mismatches (missing choice index 0 and malformed empty message); those fixtures were corrected and both tests passed on that run. The latest gate result after the strict-mode change is in §11. No production artifact was built or deployed.

## 6. Qualification truth and remaining work

**Operational tests actually run in non-production: none.** Under explicit user authorization, bounded authenticated smoke and concurrency probes were run against the production deployment. They are separate from source validation and do not close HMG-05. The 300 passing tests in the pinned quality suite use local components/fakes; two release-identity checks fail as described in §6.2. No worker interruption/recovery, host resource-limit or degraded-start test, rollback, or single-host failure exercise occurred. HMG-05 remains open.

### 6.1 Production probe follow-up (2026-12-06)

The user explicitly authorized production actions. The repository's guarded controller entrypoint was used, with a unique run label so prior evidence in the shared output directory was not overwritten:

```sh
/home/mike/.local/share/aihost/reconcile/snapshot/.venv/bin/ansible-playbook \
  playbooks/controller_qualification_probe.yml \
  -e probe_label=gw-review-20261206-a \
  -e probe_concurrency=1 \
  -e probe_repeats=1
```

The entrypoint completed with exit 0 (`localhost ok=1 failed=0`). The nested, guarded production probe ran against `ai-5820-01` (`https://10.0.8.5:8443`) from 2026-12-06 08:59:15 to 08:59:25 UTC. Its counters and hash-only request records are at `/home/mike/work/correctness-20261023/gw-review-20261206-a-engineering-{lead,deep}.json`; the DRM sample is `/home/mike/work/correctness-20261023/gw-review-20261206-a-drm.jsonl`. It performed one non-stream and one streamed synthetic `READY` request plus one three-turn synthetic tool case per model, concurrency 1. Both models returned HTTP 200 and passed both basic response checks. The lead tool case failed its harness's `tool_contract` check on turn 0 (HTTP 200, `finish_reason=tool_calls`); the deep tool case passed all three turns. This is a failure signal, not a harness pass. The deployed model metadata identified `engineering/lead` worker artifact `sha256:fd5c287e3a03f30b0e53fd5fe66ec90ab5fdd94807f7f8df699cca3ae9534910` and `engineering/deep` artifact `sha256:935587187e4b734ef8bbdf37ce19c897cc63830f59135715c7d1458c12faf6a2`; these are worker model artifacts, not the gateway source/release hash. The sampler wrote 21 observations through 08:59:27 UTC, and its stop file read `stopped`; the gateway service remained `active` after the probe.

A separate load-mode invocation was attempted through the same controller entrypoint:

```sh
/home/mike/.local/share/aihost/reconcile/snapshot/.venv/bin/ansible-playbook \
  playbooks/controller_qualification_probe.yml \
  -e probe_label=gw-review-20261206-load \
  -e probe_concurrency=1 \
  -e probe_repeats=1 \
  -e probe_mode=load
```

The first load-mode attempt failed before reaching the remote playbook (`localhost failed=1`) because `flock --wait 60` could not acquire `/home/mike/.local/share/aihost/reconcile/lock/ansible-snapshot.lock`. Read-only process inspection showed the owner was `run-ansible-snapshot` targeting production host `ai-5820-01`; the gateway was active. The lock was respected and no load-mode inference requests were sent.

After the lock cleared, the same guarded entrypoint was run with a new label:

```sh
/home/mike/.local/share/aihost/reconcile/snapshot/.venv/bin/ansible-playbook \
  playbooks/controller_qualification_probe.yml \
  -e probe_label=gw-review-20261206-load-b \
  -e probe_concurrency=1 \
  -e probe_repeats=1 \
  -e probe_mode=load
```

It completed with `localhost ok=1 failed=0`. From 09:22:26 to 09:23:51 UTC, the load harness exercised concurrent streaming levels 1, 2, and 4, then a long/short/long synthetic interleave, for 24 requests per model. All 21 sweep requests per model and all three interleave requests returned HTTP 200. Sweep p95 TTFT at concurrency 4 was 3.90s for lead and 1.31s for deep; at concurrency 1 it was 0.96s and 1.72s respectively. Interleave long-request TTFT was 9.57s/0.45s for lead and 6.58s/0.19s for deep (first/second long request). These are a small observed run, not an SLO pass: no defensible threshold/baseline exists here, and the short-run sample does not establish p95/p99 service guarantees. Resource samples are at `/home/mike/work/correctness-20261023/gw-review-20261206-load-b-drm.jsonl`; 180 samples were recorded between 09:22:25 and 09:23:54 UTC. The sampler stop file read `stopped` and the gateway service remained `active` afterward.

Both production probe sets identified model artifacts `sha256:fd5c287e3a03f30b0e53fd5fe66ec90ab5fdd94807f7f8df699cca3ae9534910` (lead) and `sha256:935587187e4b734ef8bbdf37ce19c897cc63830f59135715c7d1458c12faf6a2` (deep). They are worker model artifacts, not the gateway source/release hash. The source checkout remains `54bcce4ddbe6ccdacc56fd11b9b17dd714c118fe`; the deployed gateway release identity was not established as this exact source artifact, so these probes do not qualify the uncommitted changes in this checkout.

### 6.2 Test environment and final quality gate

After the user authorized package installation, the pinned gate environment was created and synchronized with:

```sh
uv venv --python /usr/bin/python3.12 --no-python-downloads .venv-gateway-test
uv pip sync --python .venv-gateway-test/bin/python --require-hashes --only-binary :all: requirements-gateway-test.lock
sh scripts/check-gateway-quality
```

The sync installed 32 locked packages, including `httpx2==2.16.0`; the gate no longer fails at environment preflight. Final output: **300 passed, 2 failed in 212.32s**. The two remaining failures are the production release identity cases for `ai-5820-01` and `ai-ms-s1-max-01`, each confirming the working gateway code differs from its configured deployed commit. They remain release blockers until a committed release artifact and matching deployment identity are established. They were not silenced or made to pass by editing production inventory.

| Owner | Action | Dependency | Acceptance evidence |
|---|---|---|---|
| Gateway maintainer | Qualify accepted semantics across representative heterogeneous providers; focus on sampling/token controls, tools, structured output, image handling, stream usage and cancellation. | Identified non-production environment and provider versions/artifacts. | Exact artifact/config hashes, provider matrix, raw non-sensitive results, and verified semantic preservation or explicit exclusions. |
| Non-production operator | Execute bounded runbook cases and complete evidence template. | Safe designated environment, ownership, cleanup and rollback verified. | Reviewed evidence record for exact release artifact; thresholds baselined or owner-approved; no prompt/secret capture. |
| Gateway maintainer | Reconcile the two release-identity failures for a future committed release artifact; keep production inventory bound to code actually shipped. | Authorized commit/release workflow; no release action was performed here. | Both release identity cases pass on the exact release snapshot, with the full pinned quality gate green. |

## 7. Risks and compatibility notes

- Clients that request `n>1` now receive explicit 422 `unsupported_feature` rather than a misleading single-choice success. This is a deliberate, documented boundary.
- Unknown semantic request fields and unsupported modalities now fail with 422. Clients depending on previously forwarded extension fields may need a documented gateway extension or a contract update.
- `least_busy` uses process-local active-slot utilization only. It cannot account for queue depth or load observed by another gateway process.
- Sampling and token-control fields accepted by the schema are passed to the chosen provider. This repository validation does not establish that every backend honors them identically.
- A machine-readable schema and local fake-provider tests do not establish full vendor API compatibility, external HTTP conformance beyond checked cases, production security, or availability.

## 8. Readiness gates

Do not claim “first-class, standards-compliant smart-routing provider” or production readiness until: (1) provider-specific conformance evidence demonstrates the supported semantic subset, (2) route decision and exclusion diagnostics are exercised under heterogeneous health/capacity changes, (3) the established gateway quality workflow passes in its pinned environment, and (4) HMG-05 non-production qualification evidence is complete for the exact release artifact and representative deployment. The current evidence supports a versioned, deliberately narrow gateway contract with improved local routing and error behavior; it does not support those broader claims.

## 9. Final continuation update (2026-12-06)

This section supersedes stale checkout, validation, release-gate, and deployment statements above. The earlier sections preserve the initial assessment history.

### Checkout and source release

- Current repository: `/home/mike/Projects/aihost`, branch `main`, HEAD `c6269c195b40da021a1a945f658420a6bbd96df7`; `origin/main` matched at final inspection.
- Tracked worktree is clean. The two pre-existing, untracked review reports remain untouched. This completion report is the only other untracked file.
- Source commits were pushed: `26605ad` (gateway contract/routing), `3bb5251` (first production promotion), `7ebc19e` (cache extension and hardware applicability), `eeb9256` (production promotion), and `c6269c1` (guarded validation evidence collection).
- The deployed gateway artifact/release ID is commit `7ebc19e` on both production hosts; `c6269c1` changes validation evidence collection, not gateway source. The checked-in production IDs are `t5820-gateway-7ebc19e` and `ms-s1-gateway-7ebc19e` in their host variable files.

### Final finding dispositions

| Finding | Final status | Current evidence and remaining work |
|---|---|---|
| HMG-01 | Implemented and validated | `n>1` is rejected before provider dispatch; `tests/test_gateway_provider_contract.py`, `tests/test_gateway_provider_adapter_contract.py`, and the quality gate cover the rejection and adapter response checks. Multi-choice generation remains an explicit unsupported contract feature. |
| HMG-02 | Implemented and validated | Bearer `WWW-Authenticate` is centralized on 401 paths; 403 remains separate. `tests/test_gateway_auth_hardening.py` and the quality gate pass. |
| HMG-03 | Implemented and validated | `least_busy` deterministically ranks by process-local active-slot utilization/capacity; unknown load is not treated as zero. It is not queue-depth or cluster-wide load aware. Routing tests and the quality gate pass. |
| HMG-04 | Partially implemented; production signal remains | Fail-closed feature validation, cache extension handling, eligibility checks, and fake-provider no-dispatch tests are present. Final bounded production probe confirmed both streaming and non-streaming responses pass for both aliases, and deep tool flow passed; lead tool-contract check failed at turn 0 with HTTP 200/`tool_calls`. This is a real unresolved compatibility signal, not a pass. Sampling/token controls and heterogeneous provider semantics need broader conformance evidence. |
| HMG-05 | Open | Production reconciliation, smoke, and a small load probe are evidence of limited deployment operation only. No non-production host exists; worker-loss/restart, degraded-start, resource-limit, cancellation under failure, rollback, single-host failure-domain, and repeatable baseline/performance qualification remain unrun. Host validation reports are also `NOT_TESTED` because some hardware/runtime checks lack observations. |
| HMG-06 | Implemented and validated within the subset | OpenAPI 3.1 contract, support matrix, examples, exclusions, compatibility policy, and schema/route consistency test are present. No claim of full OpenAI API compatibility is made. |

### Production deployment and checks

Both gateways were reconciled to release `7ebc19e` through the guarded deployment workflow. Captured manifests on the controller:

- `~/.local/share/aihost/reconcile/evidence/ai-5820-01/2026-12-06T102614Z/manifest.json`: source snapshot `eeb92566458a0efcfe5e64eca1fe236ff3ae16e5`, `reconcile.yml`, exit 0; 179 ok, 19 changed, 0 failed, 0 unreachable.
- `~/.local/share/aihost/reconcile/evidence/ai-ms-s1-max-01/2026-12-06T103733Z/manifest.json`: same source snapshot and playbook, exit 0; 122 ok, 2 changed, 0 failed, 0 unreachable.
- The deployment playbook's activation check requires HTTP 200, `ready=true`, and the configured release ID; the implementation is in `roles/orchestrator_gateway/tasks/main.yml` around the activation health task.

The last bounded production probe was run using the guarded, lock-owning entrypoint:

```sh
/home/mike/.local/share/aihost/reconcile/snapshot/.venv/bin/ansible-playbook \
  playbooks/controller_qualification_probe.yml \
  -e probe_label=gw-review-20261206-final \
  -e probe_concurrency=1 \
  -e probe_repeats=1 \
  -e probe_mode=qualification
```

Exit 0 at the controller entrypoint; evidence files are `/home/mike/work/correctness-20261023/gw-review-20261206-final-engineering-{lead,deep}.json`. For each alias, one non-stream and one streamed synthetic request returned HTTP 200 and passed the harness checks. `engineering/deep` passed the one-turn tool flow; `engineering/lead` returned HTTP 200 with `finish_reason=tool_calls` but failed the harness's `tool_contract` check on turn 0. This probe validates a narrow live path, not comprehensive API conformance or the standalone MS gateway front door.

The exact current-checkout quality gate was rerun after the final production probe:

```sh
sh scripts/check-gateway-quality
```

Result: **exit 0; 302 passed in 112.90s**. It ran from the existing pinned `.venv-gateway-test`; no dependencies were installed in this continuation. This is a source/repository gate, not the HMG-05 operational qualification gate.

Current guarded validation artifacts were also captured with the `c6269c1` snapshot:

- `~/.local/share/aihost/reconcile/evidence/ai-5820-01/2026-12-06T105620Z/manifest.json`: `validate.yml`, exit 0; 61 ok, 7 changed, 0 failed, 0 unreachable. `validation.json` is `NOT_TESTED` with 18 PASS, 6 NOT_APPLICABLE, and 2 NOT_TESTED (`pytorch_xpu`, `intel_gpu_stack_status`).
- `~/.local/share/aihost/reconcile/evidence/ai-ms-s1-max-01/2026-12-06T104854Z/manifest.json`: `validate.yml`, exit 0; 59 ok, 7 changed, 0 failed, 0 unreachable. `validation.json` is `NOT_TESTED` with 7 PASS, 9 NOT_APPLICABLE, and 10 NOT_TESTED. `pcie_topology` is `NOT_APPLICABLE` as declared by `profiles/hardware/ms_s1_max_strix_halo.yml`; the AMD Radeon 8060S is the host's integrated GPU using unified memory, so there are no discrete PCIe slot lanes to qualify. The reported `NOT_APPLICABLE` is the correct result, not a missing lane test.

One attempted primary validation used the wrapper without adding its existing virtualenv to `PATH`; it stopped locally with exit 127 (`ansible-playbook: command not found`), made no remote connection, and produced an `incomplete` manifest at `2026-12-06T105540Z`. It was immediately corrected using the snapshot virtualenv; the successful run above is the authoritative validation result.

### Credential-output containment note

An earlier service-status diagnostic in this session included a credential embedded in a retired vLLM worker command line. Its value is intentionally not reproduced in this report. Initial rotation attempts were blocked by a held global reconciliation lock. After that lock cleared, a scoped one-shot key regeneration completed with no secret output. The rotation playbook revealed a unit-name collision between the retired vLLM role and the active inference-service role; its “stopped” task also stopped the active lead worker. I immediately restored the inventory-declared inference topology with `playbooks/inference.yml`. See §10 for final recovery evidence. The gateway uses a separate worker credential source, and the rotated retired-worker key was not the gateway's live credential.

### Remaining work and release truth

- **Gateway maintainer:** investigate and resolve the `engineering/lead` production tool-contract failure; acceptance is a repeated bounded tool-contract run that passes without weakening the client assertion or hiding tool arguments/results.
- **Gateway maintainer:** expand provider conformance across every documented semantic field and each actual backend, with tests proving ineligible providers receive no request. Acceptance is a versioned provider matrix with raw non-sensitive evidence tied to exact gateway/backend/model artifacts.
- **Operations owner:** execute the non-production HMG-05 runbook when a safe non-production host exists. Since none is available, worker failure/recovery, resource caps, degraded startup, rollback, cancellation under provider loss, and the single-host failure domain are **not run**. Do not represent the production smoke/load probes as substitutes.
- **Validation owner:** provide valid evidence for the two primary-host NOT_TESTED checks and ten MS-S1 NOT_TESTED checks, or declare architecture-inapplicable checks with documented profile rationale. Do not convert missing observations into PASS.
- **Operations owner:** repair the overlapping vLLM/inference-service unit ownership before any future one-shot vLLM role invocation on this host. The current production state was restored and verified in §10.

**Final verdict remains PARTIALLY SUPPORTED.** Before the latest local strict-mode change, the source quality gate passed; after that change, the two release-identity checks correctly fail because the local source no longer matches the deployed release IDs (§11). Both production gateways were deployed and passed bounded health/inference checks, but the lead tool flow has an observed failure, host-validation artifacts remain incomplete, and required operational qualification has not run. The system is deployed; full provider conformance and production readiness are not established.

## 10. Recovery and final verification (2026-12-06)

### Production recovery after the unit collision

The scoped retired-key regeneration briefly stopped `aihost-vllm-worker1.service`, because both roles reference the same unit name. This was an operator error in the temporary recovery playbook. The inference host's documented serving procedure, `playbooks/inference.yml`, was then run against `ai-5820-01` under the global and host reconciliation locks:

```sh
"$HOME/.local/share/aihost/reconcile/snapshot/.venv/bin/ansible-playbook" \
  -i "$HOME/.local/share/aihost/reconcile/snapshot/inventory/production/hosts.yml" \
  "$HOME/.local/share/aihost/reconcile/snapshot/playbooks/inference.yml" \
  --limit ai-5820-01
```

It reinstalled and started the inventory-declared inference worker, waited for its model API, and completed the authenticated gateway health check. Recap: **175 ok, 3 changed, 0 failed, 0 unreachable**. The host's inference service is now active; the retired standalone `vllm.service` remains inactive.

A subsequent read-only check reported `aihost-vllm-worker1.service=active`, `aihost-orchestrator-gateway.service=active`, and strict health HTTP 200 with `status=healthy`, `ready=true`, `can_route=true`, and `release_id=t5820-gateway-7ebc19e`. All three configured workers were healthy (lead, deep, and ROCm); no queued or active work was observed at the check time. This verifies restored readiness after the interruption; it does not replace sustained availability qualification.

The production smoke was rerun after recovery with the guarded controller entrypoint:

```sh
/home/mike/.local/share/aihost/reconcile/snapshot/.venv/bin/ansible-playbook \
  playbooks/controller_qualification_probe.yml \
  -e probe_label=gw-review-20261206-recovery \
  -e probe_concurrency=1 \
  -e probe_repeats=1 \
  -e probe_mode=qualification
```

The entrypoint exited 0. Evidence is `/home/mike/work/correctness-20261023/gw-review-20261206-recovery-engineering-{lead,deep}.json`. Both aliases again passed one streamed and one non-streamed synthetic latency request. Deep passed all three tool-contract turns. Lead still failed turn 0.

To characterize that failure without capturing generated content, one additional bounded lead request recorded only structure. It returned HTTP 200, one choice, the requested tool name, a call ID, parseable JSON arguments, and `finish_reason=tool_calls`; the argument object contained the unexpected key `quantity` while the forced `read_stock` tool schema declared no properties and `additionalProperties: false`. No argument value, prompt response, or raw tool payload was printed or saved. This points to backend/model schema non-adherence rather than gateway alteration. The probe checks a behavior worth validating with client/provider contracts; the Chat Completions convention does not by itself guarantee the model will always produce schema-valid tool arguments. Keep HMG-04 partially supported and do not claim the lead provider honors strict tool schemas.

The production gateway is restored and healthy at this verification point. The prior scoped rotation also exposed a maintenance hazard: do not invoke the retired vLLM role's dual-worker tasks on this host until its shared unit ownership is corrected. HMG-05 remains open; this recovery and smoke ran on production, not in a non-production qualification environment.

## 11. Latest HMG-04 iteration (2026-12-06)

The capability review found a concrete strictness gap: the public request validator accepted `function.strict=true` and `response_format.json_schema.strict=true`, while routing only required generic `tools` or `structured_output` capabilities. No provider capability or evidence represented strict schema enforcement. Local code now rejects both explicit strict modes with 422 `unsupported_feature` before dispatch. Omitted/false strict remains the non-strict pass-through behavior, and the schema/spec state this limit.

Changed paths:

- `orchestrator_gateway/chat_contract.py`: fail-closed checks for strict tool and JSON-schema output requests.
- `tests/test_gateway_provider_contract.py`: ASGI and sync tests prove both request forms return 422 without calling the adapter.
- `schemas/gateway-provider.openapi.json` and `docs/superpowers/specs/2026-12-06-gateway-provider-contract.md`: document strict-mode exclusion and pre-dispatch response.

Validation after this local change:

- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. .venv-gateway-test/bin/python -m pytest -p no:cacheprovider -q tests/test_gateway_provider_contract.py tests/test_gateway_provider_schema.py` — **30 passed in 3.57s**, including explicit strict-false acceptance and strict-true pre-dispatch rejection for both gateway engines.
- `python3 -m json.tool schemas/gateway-provider.openapi.json >/dev/null` — exit 0.
- `git diff --check` — exit 0.
- `sh scripts/check-gateway-quality` — **300 passed, 2 failed in 92.24s**. Both failures are `tests/test_gateway_release_identity.py`: the source diff from committed gateway code `7ebc19e` no longer matches either production release ID. No other quality-gate test failed.

These changes are not deployed. The production gateways remain on `7ebc19e`, which is healthy after the recovery in §10 but does not include the new strict-mode rejection. The full gate's release-identity check is intentionally left intact. The task's governing instruction explicitly withheld authorization for Git commits and pushes; creating a release commit, updating release identity, pushing the controller snapshot, and deploying requires that authorization. Do not alter production release IDs to make the gate pass against uncommitted code.

HMG-04 remains **partially supported**: strict requests now fail closed in the local source, but this fix is not deployed, and the live lead provider still emitted an extra `quantity` key for a non-strict `read_stock` schema. HMG-05 remains open for unavailable non-production failure/recovery qualification. The current deployed service remains verified healthy; the exact release gate for the new source remains blocked on a commit/release identity.
