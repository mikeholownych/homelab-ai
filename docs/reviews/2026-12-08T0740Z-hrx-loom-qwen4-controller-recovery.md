# HRX Loom Qwen4 controller recovery and support-gates follow-up

**Evidence cut:** 2026-12-08 07:48 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected or changed.

## Repository and authority

- Deployment source checkout: `/home/mike/Projects/aihost`, branch `main`; runtime/inventory commit `25a2eb150c369a889cd7deb35056c38bbbae3c06` is pushed and exactly pinned in the controller snapshot. It was committed as `Qualify MS-S1 Qwen4 on HRX Loom`. This report and the load-runbook clarification are documentation-only follow-ups; they do not change Ansible, inventory, dependency or runtime inputs, so they do not require a new host deployment or pin advance. No pre-existing worktree changes were overwritten.
- Authoritative unattended desired state: detached controller checkout `/home/mike/.local/share/aihost/reconcile/snapshot`, clean at the same full SHA. `aihost-reconcile.timer` owns `ai-5820-01`; `aihost-reconcile-ai-ms-s1-max-01.timer` owns MS-S1. Both timers remain active. The controller snapshot update used `playbooks/reconcile-controller.yml -e reconcile_controller_snapshot_ref=25a2eb150c369a889cd7deb35056c38bbbae3c06 --skip-tags controller_tools_bootstrap`. Dependency inputs were unchanged; the existing Ansible environment was verified, and vllm-top was rebuilt because its Rust source changed. No timer was disabled and no host was hand-edited.
- The MS-S1 host variables and controller snapshot agree on the intended gateway artifact digest `61801266c926c476434a5369b8262d0c025d5cb5bf43dacf9c6007d2b044b4ab`. The intended exclusive Loom worker is `ms-s1-hrx-loom-qwen4`, model `Qwen/Qwen4-35B-A3B`, route `engineering/qwen4-loom`, loopback endpoint `127.0.0.1:18080`, model artifact digest `ed973b193da4e1d8755e3735b6fc92d0e1d9c8f7d30bd2bde442fbc0de5e7928`, context cap 32,768 and four declared text rows. Former MS-S1 HIP/Vulkan workers are retained as `stopped` rollback records. The 5820 inventory also marks its remote MS-S1 HIP record stopped, removes `engineering/interactive-rocm`, and uses its two local workers; this avoids making 5820 readiness depend on a GPU worker retired for Loom.

## Reconciliation and release evidence

At 07:04 UTC, the old `f6bdfca5…` primary reconcile restarted 5820's gateway. The old snapshot still required the remote MS-S1 HIP worker. Its strict health checks returned 503: the health payload showed two healthy local workers and `ms-s1-hip-qwen38-27b` unhealthy at `10.0.8.6:8101` with 271 consecutive failures. Activation rollback restored the previous unit and environment, but restarting that gateway also failed because the same required worker was unavailable. The run exited 2 at 07:28:52Z. This was stale desired-state coupling, not a release-ID mismatch.

After the snapshot was advanced, the new primary run on 5820 completed successfully at 07:31:58–07:38:47Z: `180 ok, 21 changed, 0 failed, 0 unreachable, 117 skipped`. The MS-S1 scheduled timer fired at 07:32:25Z, while the primary was still running. Its host-specific controller run exited 2 after 8 seconds, before changing anything: its preflight GET to `http://127.0.0.1:8010/health?strict=true` received connection refused. The MS-S1 gateway is still `activating/start-pre`, `NRestarts=3`. Its activation-recovery helper reports `idle`; the recovery timer is active. No load phase was started.

The later read-only `reconcile.yml --check --diff --limit ai-ms-s1-max-01` completed with `89 ok, 17 predicted changed, 0 failed, 208 skipped`. It confirms the committed configuration would install artifact 618, the auth-less loopback Loom adapter, stopped legacy workers, direct Loom observability and vllm-top configuration. Check mode made no changes. The normal controller run cannot reach those tasks because the strict-health preflight fails first. The strict-health gate was not bypassed.

| Host | Live release and state at evidence cut | Exact hashes |
|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-61801266c926c476434a5369b8262d0c025d5cb5bf43dacf9c6007d2b044b4ab`; service active, strict health 200/ready, 2/2 local workers healthy, active=0, queued=0. On-host artifact helper passed. | Release-ID file `4a013280beec4518c17ab18ee81c90ac1b69b38fe6da674125c0aff0c1c43660`; ARTIFACT.json file `0f39c5d547a226074843fc212d26ba1c733097bdb440587f1120536103d5d017`; environment `4c3761e7018a7f1001089d62406a3143d562d7f847a3a991d2f30afbf79da2f5`; unit `0c8da2507d075bd157364da5ffa1f0ed84830fbdb790c384a3ce08540c3929d9`. |
| `ai-ms-s1-max-01` | Still running old `ms-s1-gateway-sha256-a62ff60c0720676c4a8d9b58f38da77fac332946361d9bc655607ada88290794`; gateway is in start-pre and port 8010 refuses connections. The old on-host artifact helper passes for that old release. Loom itself is active and ready. | Release-ID file `ddcb4b3e175ee1f4cb5be773620a1dc296e86543801ee7a8370b5a88b2b6b94c`; ARTIFACT.json file `41ca423ca68bbe31aa0e1b3f80b30a64d6790df5045fd2a9da74100eef93c9bb`; environment `aef55a8e697f0410cca01b02e45dffe4e176df03452b80a672d61bb1aac2143a`; unit `a8b9079ea48db686d0e5666a141610d76938eacb4fea4d8b79a84c105e93f8cf`. |

The 5820 release manifest file hash above is not the canonical release digest; the on-host verifier passed and the release ID encodes the canonical digest. Host-specific unit and environment hashes are expected to differ.

## Loom operation and direct Qwen4 evidence

At 07:34:53Z, MS-S1 Loom `/readyz`, `/ready`, and `/v1/models` each returned 200; registration was ready for Qwen4. Metrics showed active=0, queued=0, completed_total=2 and failed_total=0 before the direct probes. The GPU busy counter was 0, host `MemAvailable` 85,551,668 KiB, Loom cgroup `MemoryCurrent` 1,148,416,000 bytes, 14 tasks, `NRestarts=0`. Loom retained-memory accounting previously showed an 83,000,000,000-byte limit and reservation above that limit; reserved bytes are not physical memory use and are not used as such here.

Three bounded **direct-to-Loom** requests were sent from MS-S1 loopback; none went through the unavailable gateway and no response text or reasoning was retained:

| Probe | Result | Interpretation |
|---|---|---|
| Non-stream, default reasoning, `max_tokens=8` | HTTP 200, one choice, `finish_reason=length`, 8 completion tokens, empty visible content, reasoning field present. | Eight tokens were insufficient because the model used them for reasoning. This is a cap-related incomplete response, not a service failure. |
| Non-stream, `reasoning_effort=none`, `max_tokens=64` | HTTP 200, one choice at index 0, `finish_reason=stop`, usage 29 prompt / 2 completion / 31 total, five visible characters matching the synthetic READY check, no reasoning field. | Direct Qwen4 generation passed with the model's supported `none` setting. |
| Stream, `reasoning_effort=none`, `max_tokens=64`, usage requested | HTTP 200, five SSE events, four choice deltas, `finish_reason=stop`, 31 prompt / 4 completion / 35 total tokens, `[DONE]` received. | Direct Loom stream passed. This does not verify gateway transformation or trace propagation. |

After these requests, Loom metrics showed active=0, queued=0, completed_total=5, failed_total=0. The gateway endpoint still refused connections. Current 5820 gateway health reports semantic caching disabled. A fresh syslog search for `Invalid API Key` since 07:25Z found no matches; older supplied entries remain historical. Read-only inspection of the active MS-S1 `ExecStartPre` process (PID 1050966) shows the old readiness input still includes `ms-s1-hip-qwen38-27b` at `10.0.8.6:8101` with `worker-hip-token` and `ms-s1-vulkan-qwen36-mtp` at `127.0.0.1:8112` with `worker-moe-token`; neither record is marked stopped. Those are the retired GPU endpoints. This makes repeated readiness authentication a plausible source of rejected-key messages, but no caller was captured at the supplied 05:13Z event time, so the observability hypothesis is not conclusively resolved.

vllm-top and metrics integration state: 5820's active console binary hash `e4b1d0df02c47f1a935970993aa7acbbf2ff8097e27faed095ee9a6ac12a6369` matches the rebuilt controller snapshot binary; its TUI service is active. MS-S1's active console still has the old gateway-only configuration for the stopped HIP and Vulkan workers and binary hash `0109cf3cc38187747ecda0e82830272bb521307ff36b4b068953712496e0f3a2`; the new direct Loom instance has not been installed there. The metrics timer is active on both hosts, but the Loom textfile bridge remains a predicted change on MS-S1 until the gateway preflight can pass.

## Provider and schema conformance matrix

Current live gateway conformance is blocked on MS-S1 and was not re-proven on the changed 618 artifact on 5820. Prior a62/d34 gateway evidence is historical and is not counted as current MS-S1 evidence. Local schema/adapter tests pass; they do not substitute for live gateway results.

| Host / path | Ordinary text | Streaming | Finish / usage | n=1 semantics | Inert tool call | Structured output | Current evidence and limit |
|---|---|---|---|---|---|---|---|
| 5820 / vLLM lead `engineering/b0` | Not freshly probed on 618 | Not freshly probed | Not freshly probed | Not freshly probed | Not freshly probed | Not freshly probed | Gateway is live on 618 with two workers; prior provider evidence is on a different artifact. |
| 5820 / Strata deep `engineering/deep` | Not freshly probed on 618 | Not freshly probed | Not freshly probed | Not freshly probed | Not freshly probed | Not freshly probed | Same limitation; 5820 strict health and artifact verification pass. |
| MS-S1 / HRX Loom Qwen4 direct | Pass with reasoning none, cap 64 | Pass with reasoning none, cap 64 | `stop`; usage emitted | One choice, index 0 on direct response | Not tested | Not tested | Direct local server only; gateway is unavailable. Eight-token default-reasoning probe was truncated before visible content. |
| MS-S1 / gateway `engineering/qwen4-loom` | Blocked | Blocked | Blocked | Blocked | Not tested | Not tested | New route exists in committed inventory but is not deployed. |
| MS-S1 / former HIP and Vulkan | Not claimed | Not claimed | Not claimed | Not claimed | Not claimed | Not claimed | Both are stopped in committed desired state; old gateway config remains on host until safe reconciliation succeeds. |

## Gate matrix and Google hypotheses

| Gate | Status | Evidence boundary |
|---|---|---|
| HMG-01 n=1 | **Partial** | Direct Loom text and stream return one choice; current gateway n=1 and n>1 behavior is not live-verified. Local contract tests pass. |
| HMG-02 authentication | **Partial** | Current gateway cannot answer. Prior 401/403 evidence is stale for this release. No credentials were changed. |
| HMG-03 least_busy | **Closed only for the documented boundary** | Strategy remains deterministic process-local active-slot utilization and is not used by the current production routes. No fleet-wide claim. |
| HMG-04 provider conformance | **Open** | Direct Loom text/stream only; no current gateway, tool or structured-output evidence for Qwen4. |
| HMG-05 operational qualification | **Open** | No gateway plateau or breaking-point run. Model-ready idle checks and direct smokes do not qualify operational load or recovery. |
| HMG-06 schema parity | **Open** | Local OpenAPI consistency tests pass; current live gateway parity cannot be checked. |
| High/Critical findings | **Not independently reviewed** | Independent review of retained claims and issue severity remains outstanding. |

Remaining Google hypotheses: (1) one homogeneous worker pool: refuted by 5820 vLLM/Strata and MS-S1 Loom; (2) uniform model/context identity: refuted, and Loom's advertised context is 1,048,576 while the gateway inventory deliberately caps at 32,768; (3) output cap explains reasoning truncation: supported for the 8-token probe only; (4) gateway transforms damage outputs: unresolved because current gateway path is unavailable; (5) SSE heartbeat need: unknown, only a short direct stream was tested; (6) dispatch certainty for upstream errors: no current live test; (7) semantic-cache stale replay: no live cache behavior claimed, 5820 currently reports caching disabled; (8) trace correlation/redaction completeness: not tested on this release; (9) workers are interchangeable/fleet-balanced: unsupported, least_busy is process-local and unused in production routing.

## Verification, error review and operational boundary

- `scripts/check-gateway-quality`: **319 passed**.
- `cargo test --locked --offline` in `vllm-top`: **162 passed**.
- Focused provider, inventory, monitoring, sustained/breakpoint and vault-contract run: **83 passed, 2 subtests passed**.
- `.venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/site.yml --syntax-check`: passed. `playbooks/reconcile.yml --check --diff --limit ai-ms-s1-max-01`: exit 0, `89 ok, 17 predicted changed, 208 skipped, 0 failed`. The broader `site.yml --check --diff` was interrupted read-only after it exposed unrelated locale/timezone baseline drift; no changes were applied.
- `gateway-artifact.py . roles/orchestrator_gateway/files/gateway-requirements.lock --digest`: `61801266c926c476434a5369b8262d0c025d5cb5bf43dacf9c6007d2b044b4ab`, matching both desired host release IDs. On-host artifact verification passes for 5820's current 618 release and MS-S1's still-installed a62 release. `git diff --check` passed before commit.
- The stable post-commit full repository run completed: `1210 passed, 19 skipped, 136 subtests passed, 1 warning, 0 failures` in 1002.46 seconds. The warning is the existing Starlette/httpx TestClient deprecation at `tests/test_enterprise_phase4.py:17`. The `os_tuning_kernel_memory` expectation is consistent with the optional warning emitted in `roles/os_tuning/tasks/emit_checks.yml`, aggregated in `roles/validation/files/aggregate_validation.py`, and asserted in `tests/test_data_contracts.py`; it passed in this full run, so no current regression is evidenced.
- After the full suite, only the Markdown load procedure was clarified: sustained traffic remains capped at 50 requests/minute, while the one-shot breakpoint batches use explicitly bounded concurrency and identity quotas. If MS-S1's concurrency-8 probe passes but admission limits shield higher concurrency, the procedure applies a committed temporary profile to MS-S1 too, keeps Loom's worker concurrency at four rows, and uses batches 16/32/64 with first-failure capture and recovery. No runtime or test code changed after the full suite.
- No dependency was installed or upgraded. No prompt, key, tool argument or generated response was written to evidence. No load, stress, OOM or worker-disruption test was attempted.

The [HRX Loom operate-model-server documentation](https://rocm.github.io/hrx-system/loom/serving/workflows/operate-model-server/) describes separate server/model readiness and states Loom has no built-in remote TLS/auth; this deployment keeps Loom on loopback and uses a gateway adapter without an Authorization header. The live `/ready` success is model-server evidence, not gateway readiness.

## Supported envelope and verdict

**PARTIALLY SUPPORTED.** The current 5820 gateway is deployed and healthy on artifact 618 with two local workers. MS-S1's Loom model is running and passed bounded direct text and stream requests when reasoning is set to `none`. MS-S1 gateway support, current release parity, provider/schema conformance, and operational load qualification are not established. The intended support envelope cannot be marked `SUPPORTED BY EVIDENCE` while the current gateway is unavailable and required live gates remain open.

## Exact remaining actions and dependencies

1. Resolve MS-S1 gateway recovery through a documented controller-owned path that restores strict gateway health without bypassing the quiescence gate. The activation helper is `idle`; the old gateway is in `start-pre`, while Loom is ready and idle. Current Ansible preflight therefore refuses to apply the new stopped-worker/readiness configuration. **Dependency:** a reviewed recovery procedure that establishes the required quiescent evidence and allows the pinned Ansible source to converge.
2. After that recovery, rerun the MS-S1 controller service from the pinned `25a2eb1…` snapshot; verify gateway 618, unit/environment/manifest hashes, route `engineering/qwen4-loom`, one Loom worker, strict health and empty queues. **Dependency:** gateway recovery in item 1; no host hand-edit or ad hoc rollout.
3. Re-run gateway auth, n=1 plain/stream, n>1 pre-dispatch rejection, API schema parity, trace/redaction, and direct/cache observations against the deployed artifact. Test tool calling and structured output only if retained in the claimed Qwen4 envelope; otherwise explicitly keep them unsupported.
4. Run the MS-S1 baseline, four-row ramp/plateau, then the explicit concurrency-8 breaking batch through the gateway. At the first failure, stop new requests, capture evidence, recover MS-S1, and verify readiness before any other host load. **Dependency:** successful pinned deployment and full pre-load baseline.
5. Commit and push this report and load-runbook clarification; then perform independent review of the final diff, controller state, live hashes, severity register and support envelope. **Dependency:** independent reviewer acceptance after MS-S1 recovery evidence is available.

Until items 1–5 complete, HMG-01/02/04/05/06 and the final release-parity verdict remain open or partial as listed above.
