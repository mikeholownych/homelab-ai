# HRX Loom, vLLM-top, and gateway support follow-up

**Evidence cut:** 2026-12-09 03:36 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected or changed.

## Repository, preserved work, and release authority

- Runtime-source checkout: `/home/mike/Projects/aihost`, branch `main`, `HEAD = origin/main = 3b227b206ced47bed049e42123cc3fe161aa4651` before this report-only change. The five dashboard/rule/test correction files were this task's own in-progress changes; they were committed and pushed. This report is documentation only. No pre-existing user changes were altered, and no reset, clean, stash, or revert was used. Private run evidence is ignored under `evidence/` and remains mode 0600.
- The immutable controller snapshot at `/home/mike/.local/share/aihost/reconcile/snapshot` is clean at the same full SHA. It is the authority for desired host state. The source checkout and an arbitrary manual host deployment are not authoritative.
- `aihost-reconcile.timer` runs `aihost-reconcile.service` for `ai-5820-01`; `aihost-reconcile-ai-ms-s1-max-01.timer` runs its matching per-host service. Both timers are active. Their `ExecStart` calls `scripts/run-ansible-snapshot` in the pinned checkout. The shared and per-host lock files are under `/home/mike/.local/share/aihost/reconcile/lock/`; all three were idle before handoff. `playbooks/reconcile-controller.yml` is the documented snapshot handoff; `playbooks/reconcile.yml` is the host desired-state application. No alternate host deployment owner was found in the inspected systemd units and schedules.
- The earlier MS-S1 rollback to `7ebc19e` was expected controller behavior: its detached snapshot was pinned to a committed revision whose desired host release named the older artifact. A manual deploy cannot persist against that pin. The current controller was explicitly moved to a pushed full SHA containing the reviewed c296 release IDs and configuration. The intended state and the immutable controller input now agree.
- Handoff followed `docs/operations/reconciliation-reloads.md`: services inactive, no runner process, nonblocking probes confirmed all locks idle; dependency inputs were unchanged (`requirements.txt`, `requirements.yml`, `vllm-top/Cargo.toml`, `vllm-top/Cargo.lock`); snapshot venv and vllm-top binary were present and version-checked. `playbooks/reconcile-controller.yml` updated the pin to `3b227b206ced47bed049e42123cc3fe161aa4651`, skipping only `controller_tools_bootstrap,controller_vllm_top_build`. The primary controller service ran to success before the MS-S1 service was started. A scheduled-run acceptance addendum is pending below.
- The working source initially stood at pushed `318b51f` with the current dashboard correction in progress. That correction split the dimensionless scrape-success gauge from scrape age in seconds, fixed the stale-alert wording to say scrape-attempt timestamp, and added regression assertions. It was committed and pushed as `3b227b2`; the reviewed dashboard and alert sources are now part of the pinned commit.

## Exact release and live state after controller reconciliation

The gateway artifact did not change in this observability/vllm-top work. Both host variables, the controller snapshot, live release IDs, and verified files agree on digest `c296c22ddcc87275dc256e654a1d0ab24d1e45fcc706fe319a78ac55c217d530`. The same content is installed on both hosts; expected host-specific environment, unit and release-name hashes differ.

Before handoff, the preceding controller runs had left both endpoints healthy and idle (5820 at 02:11Z, MS-S1 at 02:15Z); the 02:42Z Ansible check-mode run predicted no runtime change and wrote nothing. After the new snapshot was installed, the primary-first 5820 run completed with `176 ok, 1 changed` (stamp only) in `evidence/ai-5820-01/2026-12-09T024419Z/`; the following MS-S1 run completed with `134 ok, 2 changed` in `evidence/ai-ms-s1-max-01/2026-12-09T024828Z/`. The two MS-S1 changes were the pinned Loom fetch task (defined `changed_when` as success) and the reconciliation stamp; this does not indicate a new model revision. Strict gateway health passed. The 03:00:39Z scheduled 5820 run then completed at 03:04:02Z with `176 ok, 1 changed` (completion stamp only), exit 0, and the same full source SHA. Its Ansible log SHA-256 is `13ee55d8df2779002ca87ae909d5e91961f02a3414b1b9694baf11e41378fb44`; its manifest SHA-256 is `c26b4a89a09aa40a7bd1eecfd06e8926192e7a7ed62bc5cd759fd85fc269ed64`. The 03:31:50Z scheduled MS-S1 run completed at 03:35:09Z with `134 ok, 2 changed`, exit 0, and the same full source SHA. It is recorded in the addendum.

| Host | Full release ID | Artifact digest | `ARTIFACT.json` SHA-256 | Dependency lock SHA-256 | `RELEASE_ID` file SHA-256 | Environment SHA-256 | systemd unit SHA-256 | Post-reconcile strict health |
|---|---|---|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-c296c22ddcc87275dc256e654a1d0ab24d1e45fcc706fe319a78ac55c217d530` | `c296c22ddcc87275dc256e654a1d0ab24d1e45fcc706fe319a78ac55c217d530` | `fecb5be16c18533e8fef61151a23a26bf4cfd50c728fc4263f5595e0728aab9e` | `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa` | `08b85f37ef98ee76b81390aa8b9100d54181ca79bb425d4511177d15aea7e042` | `f047034ef45d2fd3a037067355b389bce9141e876676bbf3e99369ad040a552f` | `255742454add74a975b21fe6ef4e2f15dc010c10db0b073505cfbd86d51ba138` | ready; 2/2 healthy; active=0; queued=0 |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-c296c22ddcc87275dc256e654a1d0ab24d1e45fcc706fe319a78ac55c217d530` | `c296c22ddcc87275dc256e654a1d0ab24d1e45fcc706fe319a78ac55c217d530` | `fecb5be16c18533e8fef61151a23a26bf4cfd50c728fc4263f5595e0728aab9e` | `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa` | `0a583d372ccdaca9c5c7e1527a464184d68eb6704ec2e09afee1213671721b40` | `7ec4b42bd2a70651b7698f104a1900c7cafa88745ca270c3ab4834e8a0a42b4d` | `0c4547683f56b106d4c8d02f4f80d74489708b5f3464af2682807a56f20d45e0` | ready; 1/1 healthy; active=0; queued=0 |

Both on-host artifact verifiers returned success and recomputed the full c296 digest. The reviewed inventory files that set those release IDs hash to `8c2104f6ee8194ef8bb257d57910e975fb1ca2ec3d27862952db5ec2dd6ef68a` (5820) and `1576faf6bd40e89c08b35179e6f5781c66ae94163cf4f292c7a5b83124d9d329` (MS-S1). Both gateway units are active at `/etc/systemd/system/aihost-orchestrator-gateway.service`. Reconciliation stamps report `source=controller`, `result=success`, full git SHA `3b227b206ced47bed049e42123cc3fe161aa4651`: 5820 completed at 02:47:47Z; MS-S1 at 02:51:35Z. MS-S1 has one built-in GPU, AMD Radeon Graphics at `0000:bd:00.0`, assigned to the single `hrx_loom` worker. The recovery timer was active on both hosts.

The latest MS-S1 engine check found `aihost-hrx-loom.service` active/running with `NRestarts=0`; the old Gufo and Vulkan worker services were inactive. Loom's local `/metrics` endpoint returned HTTP 200. This confirms Loom currently owns the single GPU path on that host.

## HRX Loom / Qwen4, vLLM-top, and observability

The MS-S1 Qwen4 path is now using the engine identified for this host: HRX Loom serving `Qwen/Qwen4-35B-A3B`. AMD's [Qwen4 35B A3B article](https://www.amd.com/en/blogs/2026/run-qwen4-35b-a3b-on-amd-ryzen-ai-max-agentic-and-pcs-radeon-gpus.html) reports early results using HRX Loom 0.3.0 on Ryzen AI Max+ hardware. The host's read-only version command reports `loom-serve 0.3.0 (commit e2c41a720363911c04606ce0f4417e2d55630352)`. The article motivates this engine choice; its early throughput numbers are not treated as a benchmark for this deployment. Evidence below is from the exact currently deployed gateway release, not merely an idle daemon check:

- A new bounded authenticated TLS request after the latest controller reconciliation used `engineering/qwen4-loom`, `reasoning_effort=none`, and a 128-token cap. It returned HTTP 200, `finish_reason=stop`, valid READY shape, no private-reasoning field, and routed to `ms-s1-hrx-loom-qwen4` in 0.3163s. The request and trace IDs and result metadata are in `evidence/gateway-support-probe/20261209T0256Q4/ai-ms-s1-max-01-reasoning-none-engineering_qwen4_loom.json`; no response text or credential is stored. A post-request strict-health check found the worker ready and active/queued counts returned to zero.
- The current `vllm-top --once` output has exactly one gateway row for `Qwen/Qwen4-35B-A3B`, engine metrics, run=0, wait=0, and KV `n/a` where Loom exports no KV gauge. It reports AMD Radeon Graphics (`0000:bd:00.0`), GPU memory 50,486/62,818 MiB (80.4%), 13.1 W, 0% utilization, and 24°C. Its attribution and authentication labels remain `unknown`; this display is not an authentication probe. The managed binary is vllm-top 1.1.1, SHA-256 `4c8150ed3d9790fe15f78dc08055dd19c1637260d285a13dde897ad1a020ae70`, matching the pinned controller build.
- The MS-S1 node-exporter bridge exposes `aihost_hrx_loom_metrics_scrape_success 1`; the post-scheduled-run scrape-attempt timestamp corresponds to 2026-12-09 03:36 UTC. The added dashboard has separate scrape-outcome and scrape-age panels and Loom request, queue/admission, outcome, token, and scrape telemetry; three rendered alert rules cover scrape failure, staleness, and a missing bridge. Local rendering and contract tests pass.
- These dashboard panels and alert rules are **not live Grafana evidence**. Alloy, VictoriaMetrics, vmalert, Grafana, Loki and Tempo are all inactive on the observability host; UFW is inactive. Inventory now fails closed with `observability_install_enabled: false` and `observability_stack_status: pre_verification_fail_closed` because management and OTLP source CIDRs cannot currently be enforced. Gateways still target the central OTLP collector, so loopback-only binding is not a safe substitute. Trace receipt/correlation and live alert evaluation remain unverified until the network/security precondition is resolved.
- A targeted MS-S1 journal query found no `unauthorized: Invalid API Key` messages since 2026-12-09 00:00 UTC. This does not identify the source of the earlier Dec 7 burst. Observability checks remain a plausible explanation, not a proven root cause; no credential was changed.

## HMG-04 / HMG-06 finite feature-by-host/provider matrix

| Host / provider / model path | Feature | Local capability/schema evidence | Live result on c296 | Disposition |
|---|---|---|---|---|
| 5820 / vLLM / `engineering/lead` | Plain text, stream, `n=1`, choice index, finish reason, usage | Gateway quality and route-contract tests | Bounded plain and stream each HTTP 200; one choice at index 0; `stop`; usage present | Pass for these requests; not a 30-minute stability claim. |
| 5820 / Strata / `engineering/deep` | Plain, stream, finish/usage, tools, structured output | Local route/capability coverage | No current live provider probe | Open; readiness is not conformance. |
| MS-S1 / HRX Loom / `engineering/qwen4-loom` | Plain text, stream, `n=1`, finish and usage | Loom route and local contract tests | 128-token plain and stream probes returned 200/`stop`, one choice and usage; sustained run completed 755 plain + 754 stream requests successfully; new reasoning-none 128-token probe returned 200/`stop` | Pass for these bounded cases only. |
| Both hosts / all claimed routes | `n>1` | Local one-choice contract | HTTP 422 `unsupported_feature`, `execution_status=not_dispatched` | Safe rejection contract passes; no multi-choice support claimed. |
| Both hosts | Authentication | Middleware/schema tests | Missing key: HTTP 401 with Bearer `WWW-Authenticate`; existing restricted identity: HTTP 403 | Pass for tested identities; no credentials created/rotated. |
| MS-S1 / HRX Loom | Inert tool schema and tool-call metadata | Capability tests | HTTP 422 `capability_unsupported`, `not_dispatched` | Explicitly unsupported; no generated tool call executed. Tool serialization is not proven. |
| MS-S1 / HRX Loom | JSON object and JSON Schema output | Local response/schema tests | HTTP 422 `capability_unsupported`, `not_dispatched` | Explicitly unsupported; no structured output claimed. |
| Both hosts / all providers | Parallel tools; strict and non-strict JSON modes; token-limit aliases; temperature, top-p, seed, stop and penalties; image rejection; default/auto routing; stream usage options; unsupported-field/error schemas | Local tests cover subsets | Not every provider/feature combination has a fresh live probe | Open; no cross-engine parity claim. |

The OpenAPI file also describes operations outside chat generation. Local schema consistency is covered by the passing test suite, but live request/response parity for these paths was not established in this evidence cut:

| OpenAPI operation group | Local schema/implementation evidence | Live evidence and boundary |
|---|---|---|
| `GET /v1/models`, `GET /v1/routes`, `POST /v1/tokenize` | Versioned operation and request/response schemas | No current-release parity probe in this cut. |
| `POST /v1/outcomes`, `GET /v1/outcomes/summary` | Versioned operations and local contract tests | No live outcome-write/summary probe in this cut. |
| `GET /health`, `GET /metrics` | Health/metrics schema and local tests | Strict health is live on both hosts; node-exporter scrape and Loom bridge metrics are live on MS-S1. Complete field-by-field response parity is not claimed. |
| `GET /v1/cais`, CAIS reload/rebaseline, qualification-state actions, gateway reload, admin status, worker recovery/slot/actions, admin worker listing/UI | Versioned operations and local authorization/contract tests | Not live-exercised here; state-changing admin operations were not invoked. |

Consequently HMG-06 remains partial even where local OpenAPI consistency tests pass. The retained schema is broader than the currently evidenced provider feature envelope.

Earlier live `n>1`, auth, text/stream, and unsupported-feature results are detailed in the preceding [support report](2026-12-08T2347Z-hrx-loom-qwen4-gateway-support-followup.md). The gateway runtime artifact and its host configuration have not changed since that evidence. Cache is disabled live; no cache-hit/replay behavior is claimed. HMG-03 remains closed only for deterministic process-local active-slot utilization, which is unused by production route selection and is not fleet balancing.

### Unresolved Google hypotheses

| # | Hypothesis | Current evidence and status |
|---:|---|---|
| 1 | One homogeneous provider pool serves both hosts. | Refuted: independent gateways and differing vLLM, Strata and HRX Loom paths. |
| 2 | Model/context identity is uniform across the fleet. | Refuted: host/model identities differ; no fleet-wide context claim. |
| 3 | Output cap alone explains the Qwen4 READY mismatch. | Unresolved: an earlier 64-token request ended `length`, while the 128-token reasoning-none request and the new current-release reasoning-none request ended `stop`; budget and control differed. |
| 4 | Gateway transformation corrupts provider output/features. | No defect established for tested text/stream paths; tool and structured capabilities are rejected before dispatch. Other adapter/provider combinations remain untested. |
| 5 | Long SSE silence requires heartbeat handling. | Unknown; short stream checks and a sustained mixed stream profile do not characterize a long silent stream. |
| 6 | Error responses fail to state whether dispatch occurred. | `n>1` rejection is explicitly pre-dispatch. Admission 503 was observed at the first failure boundary; exact live upstream-503 response/dispatch certainty is incomplete. Local deterministic tests cover fault-state logic. |
| 7 | Semantic cache can replay stale results. | Cache disabled on live hosts; no live hit/replay claim. Local bypass tests remain. |
| 8 | Trace correlation/redaction is incomplete. | A trace ID is recorded for the new probe, but central Tempo is inactive; end-to-end receipt and a complete prompt/tool/secret sink audit are not proven. |
| 9 | Workers are interchangeable or fleet-balanced. | Refuted as a supported claim: `least_busy` is process-local and unused by production routing; no shared fleet balancing exists. |

## Operational qualification and failure boundary (HMG-05)

The test plan used one host at a time, synthetic requests, a bounded 128-token cap, and stopped generating load at the first observed failure, then captured evidence and recovered that host before any other host was tested. The 5820 run and recovery/smoke preceded the MS-S1 plateau; the MS-S1 plateau and recovery preceded its later admission-boundary run. MS-S1 evidence is under `evidence/gateway-breakpoint/20261208T2242ZMS1C296/` (30-minute plateau) and `evidence/gateway-breakpoint/20261208T2338MS1C296/` (first admission boundary/recovery); 5820 evidence is under `evidence/gateway-breakpoint/20261208T2208Z5820C296/`. Full measurements are also in the preceding support report.

1. **Safe live checks completed:** strict readiness, worker/route identity, bounded plain and stream requests, auth and pre-dispatch rejection, current vllm-top/HRX Loom metrics, ordinary resource observations, recovery timer and rollback-mechanism review. MS-S1 completed a 30m13s concurrency-4/50-rpm plateau (1,509/1,509 successes, mixed plain and stream) and recovered after the measured concurrency-16 admission boundary (12 HTTP 200, 4 HTTP 503; no higher level sent); three stable samples and a 200/200 smoke followed, with recovery measured at 55.9 seconds. 5820's concurrency-8/50-rpm run stopped at 20m44s after two HTTP 503 and a strict-health request error. Readiness first returned at 22:32:23Z after client stop at 22:27:25Z; the formal recovery observer reported 785.7 seconds because its sample loop continued after traffic stopped. The subsequent smoke passed, but the planned 30-minute plateau did not.
2. **Deterministic local fault coverage:** queue-full, breaker-open, provider timeout, ambiguous dispatch, mid-stream drop, cancellation, malformed output, unavailable worker and retry suppression are covered with local fakes. This establishes gateway logic only.
3. **Disruptive operational properties not tested:** actual worker/gateway loss and restart under serving load, resource exhaustion/OOM, host failure, production rollback exercise, and 5820's full 30-minute target plateau. No OOM or host outage was induced because the first observed service/admission failure is the stopping boundary. A recovery timer is not treated as proof of fault recovery.

An envelope limited to the measured per-host/provider cases could exclude HA, host/worker-loss tolerance, OOM survival and general capacity guarantees, but whether those exclusions meet the gateway's stated purpose has not received independent review. HMG-05 therefore remains partial; no broad operational qualification is claimed. The prior rollback candidate was artifact `af703905f13de2cf97417b50fe54bdcddd61a59f0aa4917ec5b27a6da6cf8ce8`, but a rollback was not executed here and its files must be reverified before use.

## Tests, Ansible, source review, and kernel-memory test disposition

| Command/check | Result |
|---|---|
| `sh scripts/check-gateway-quality` | 319 passed (89.16s) on the final source state. |
| `.venv/bin/pytest -q tests/test_observability_as_code.py tests/test_observability_contract.py tests/test_gateway_sustained_probe.py` | 40 passed (6.77s); verifies rendered Loom panels, separate units, alerts and observer termination behavior. |
| `.venv/bin/pytest -q` | 1,232 passed, 19 skipped, 136 subtests passed, 0 failures; one Starlette/httpx TestClient deprecation warning (929.27s). This is after the duplicate-TTFT correction. |
| `cargo test --locked --offline --quiet`; `cargo build --release --locked --offline --quiet` | 163 tests passed; release build succeeded. No dependency was installed or upgraded. |
| `.venv/bin/ansible-playbook site.yml --syntax-check`; `reconcile.yml --syntax-check`; `reconcile-controller.yml --syntax-check` | All passed. |
| `.venv/bin/ansible-playbook reconcile.yml --check --diff --limit ai-5820-01,ai-ms-s1-max-01` | Exit 0; 5820 `ok=138 changed=3 failed=0`; MS-S1 `ok=90 changed=3 failed=0`. Changes are check-mode predictions, including a synthetic `git_sha=unknown` stamp; check mode made no host writes. |
| `.venv/bin/ansible-playbook playbooks/site.yml --check --diff --limit grafana --tags observability` | Exit 0, `ok=0 changed=0 skipped=1`; the observability feature is disabled, so no central-stack installation was attempted. |
| `.venv/bin/python roles/orchestrator_gateway/files/gateway-artifact.py . roles/orchestrator_gateway/files/gateway-requirements.lock --digest` and both on-host verifier commands | `c296c22ddcc87275dc256e654a1d0ab24d1e45fcc706fe319a78ac55c217d530`; both verifiers pass. |
| `git diff --check` | Pass. |

The old `os_tuning_kernel_memory` full-suite expectation was stale. `roles/os_tuning/tasks/emit_checks.yml:53` emits the optional tuning warning, `roles/validation/files/aggregate_validation.py:40` includes that warning in aggregation, and `tests/test_data_contracts.py:302-303` now checks applicability/severity. The corrected complete suite passes; this was a test-contract correction, not grounds to dismiss the earlier failure as unrelated. The broad pre-existing `cargo fmt --check` formatting discrepancy was not changed because formatting thousands of unrelated lines would alter the reviewed diff.

The final diff review covered the dashboard generator and rendered dashboard, alert template, tests, Grafana host inventory gate, release/controller desired state, and the exact live hashes above. Runtime release/configuration identity matches the pinned source. No live vmalert/Grafana/Tempo parity can be inferred while those services are stopped. No separate independent reviewer has completed severity or support-envelope review.

## Gate verdict and exact remaining actions

| Gate | Status | Evidence boundary |
|---|---|---|
| HMG-01 — `n=1` contract | PASS for tested routes | Plain/stream tests return one choice; `n>1` is rejected pre-dispatch. Does not establish every provider option. |
| HMG-02 — authentication | PASS for tested identities | Missing-key 401/challenge and restricted-identity 403 on both current endpoints; no credential change. |
| HMG-03 — `least_busy` | Closed for process-local contract only | Deterministic local active-slot metric; unused in production route selection and not fleet-wide. |
| HMG-04 — provider conformance | PARTIAL | vLLM lead and HRX Loom/Qwen4 tested paths pass; Strata and many retained features/options are open; Loom tools/structured output are explicitly unsupported. |
| HMG-05 — operational qualification | PARTIAL | MS-S1 plateau and first admission boundary/recovery measured; 5820 plateau ended early. Worker/host loss, OOM, and rollback exercise remain untested. |
| HMG-06 — schema/runtime parity | PARTIAL | Local OpenAPI consistency tests pass; only selected chat/auth/health behavior has current live evidence. Observability collector and numerous API operations have no live parity evidence. |

**PARTIALLY SUPPORTED.** The exact c296 gateway artifact/configuration is stable on both hosts and in the pinned controller snapshot. HMG-01 and HMG-02 pass for the tested requests and identities; HMG-03 passes only for its process-local boundary. MS-S1 HRX Loom/Qwen4 has a passing sustained profile, a measured first admission-failure boundary and current engine/metrics visibility. The remaining provider matrix, live observability stack/trace receipt, 5820 30-minute failure diagnosis, disruptive operations, and independent review prevent `SUPPORTED BY EVIDENCE`.

Remaining actions and dependencies:

1. Resolve HMG-04/HMG-06 for every retained feature/provider/host combination, including 5820 Strata and remaining vLLM/Qwen4 options; otherwise narrow the API/schema with regression tests to explicitly supported behavior. Do not imply tool or structured-output support on HRX Loom.
2. Establish and enforce management and OTLP source CIDRs before enabling central observability. Then deploy the stack through Ansible and verify live dashboards, alerts, trace correlation and redaction. **Dependency:** approved network source ranges and firewall policy.
3. Diagnose the 5820 first-failure event and decide whether a narrower measured envelope is acceptable. Preserve the one-host-at-a-time, stop-at-first-failure, evidence-then-recovery sequence. No higher load is justified by the current data.
4. Obtain independent read-only review of retained support claims, HMG-05 exclusions and the severity register. Without that review, do not promote to `SUPPORTED BY EVIDENCE`.

Earlier current-provider and load details remain in [the 2026-12-08 support report](2026-12-08T2347Z-hrx-loom-qwen4-gateway-support-followup.md). This report adds the pushed HRX Loom observability/vllm-top work and current controller-owned release evidence.

## Scheduled MS-S1 acceptance addendum

The normal timer-owned MS-S1 run at 03:31:50Z completed at 03:35:09Z from snapshot `3b227b206ced47bed049e42123cc3fe161aa4651`. Evidence is in `evidence/ai-ms-s1-max-01/2026-12-09T033149Z/`: run exit 0, `134 ok, 2 changed, 0 unreachable, 0 failed`, manifest finalization complete. The Ansible log SHA-256 is `5abaad6e07cd81792e5c2d9c55745dd2c98cca5b5b761597ed7bcb4ad93e2379`; manifest SHA-256 is `131e35f85ec9992d22db86c5d54d32a0e6b6c397d40ddc5a0dc8e32dfb896e38`. The two reported changes were the hash-locked Loom fetch task (success is marked changed by design) and the reconciliation stamp; this is not a model revision change. The stamp records `source=controller`, `result=success`, and the same full SHA.

After that scheduled run, both on-host artifact verifiers still recomputed c296 and matched the recorded manifest/lock/environment/unit/RELEASE_ID hashes above. Strict health on 5820 is ready with 2/2 workers, active=0, queued=0; MS-S1 is ready with 1/1 `hrx_loom` worker, active=0, queued=0. Both recovery timers and both controller timers are active. MS-S1 Loom is active with zero restarts, incumbent GPU workers inactive, and `vllm-top --once` still shows one Qwen4 Loom row. The live Loom bridge scrape-success metric remains 1 with a 03:36Z timestamp. The snapshot is clean at the full 3b227b2 SHA; no old release was restored.
