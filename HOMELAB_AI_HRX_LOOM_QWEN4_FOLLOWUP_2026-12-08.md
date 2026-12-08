# Homelab-AI HRX Loom / Qwen4 Follow-up — 2026-12-08

## Scope and authority

This is a dated follow-up to the earlier gateway qualification reports. It does not replace them. Work was limited to Homelab-AI and performed from mike-dev at `/home/mike/Projects/aihost`.

- Repository: `/home/mike/Projects/aihost`
- Branch / HEAD at investigation start: `main` / `06332245c440476463ce26337ea5b7aef7b78c4d`.
- Follow-up report publication commit: `dc5cfa93b4ee8133642990a62a0588954731a4e7`, pushed to `origin/main`; the report-only commit contains no deployed source or inventory changes.
- Origin: `main` matched the publication commit after push.
- Worktree: clean; no tracked or untracked user work was changed.
- Controller snapshot: `06332245c440476463ce26337ea5b7aef7b78c4d`, as recorded by the prior handoff. No handoff or rollout was run in this follow-up.
- Reviewed gateway artifact digest: `61801266c926c476434a5369b8262d0c025d5cb5bf43dacf9c6007d2b044b4ab`.
- MS-S1 release ID: `ms-s1-gateway-sha256-61801266c926c476434a5369b8262d0c025d5cb5bf43dacf9c6007d2b044b4ab`.
- Previously verified MS-S1 deployed hashes: `RELEASE_ID` file `54cae4e68effa7b6a6857fb9d404216117440e40f35d5c5706db7e7b850370ca`; `ARTIFACT.json` `0f39c5d547a226074843fc212d26ba1c733097bdb440587f1120536103d5d017`; gateway environment `7003bf4644428f4661a9389ef37a60fe770089739c64c7d47fc4287e582b26c4`; gateway systemd unit `3c149a2f028645e42ee100eb666de95b6cdb6968387bfa2ebe9f89172e81266c`; metrics writer `d071c4915e694ec94cd6383bbac06875fab8ee5e5afa12b424f2951a30b021a8`.
- Previously verified ai-5820-01 hashes (not refreshed in this follow-up): release ID file `4a013280beec4518c17ab18ee81c90ac1b69b38fe6da674125c0aff0c1c43660`; `ARTIFACT.json` `0f39c5d547a226074843fc212d26ba1c733097bdb440587f1120536103d5d017`; gateway environment `4c3761e7018a7f1001089d62406a3143d562d7f847a3a991d2f30afbf79da2f5`; gateway systemd unit `0c8da2507d075bd157364da5ffa1f0ed84830fbdb790c384a3ce08540c3929d9`.
- No source, inventory, dependency, or manual host changes were made. The normal scheduled ai-5820-01 reconciliation ran after this report was first written; its evidence is recorded below.

## HRX Loom operating guidance applied

The supplied [Operate a model server workflow](https://rocm.github.io/hrx-system/loom/serving/workflows/operate-model-server/) separates server process, model registration, request admission, and parameter residency. It distinguishes `/readyz` (server can accept registration) from `/ready` (a prepared model is open for inference); `/v1/status` exposes registrations, actual server resources, admission, and queued/active work. The Qwen4 host checks below used `/ready` and `/v1/status` in addition to gateway strict health. Loom is loopback-only on MS-S1; TLS and authentication are provided by the gateway endpoint.

## Fresh MS-S1 evidence

All times are UTC on 2026-12-08.

### Authentication

Command: `playbooks/gateway_support_probe.yml`, limited to `ai-ms-s1-max-01`, feature `auth`, run ID `loomauth20261208`. The existing qualification credential was read by Ansible with `no_log`; no credential was printed or stored in evidence.

- Missing credential: HTTP 401, `WWW-Authenticate: Bearer realm="aihost-gateway"`.
- Qualification credential on the admin-only route: HTTP 403, no `WWW-Authenticate` challenge.
- Result: PASS for the current MS-S1 endpoint at `https://10.0.8.6:8443`.
- Sanitized evidence: `evidence/gateway-support-probe/loomauth20261208/ai-ms-s1-max-01-auth-auth.json` (private/ignored evidence directory).

### Qwen4 request and recovery attempt

The probe used the exact production alias `engineering/qwen4-loom`, a synthetic request, a 64-token cap, and cache bypass. The existing probe playbook still lists stale MS-S1 aliases, so the invocation supplied an extra-var allowlist containing only the current Qwen4 alias. This changed no repository or host files.

| Run | Start UTC | HTTP | Route header | Result |
|---|---:|---:|---|---|
| `q4reason20261208` | 10:49:20.943 | 503 | `rule=alias:engineering/qwen4-loom;pool=loom;worker=-;fallback=false` | Failed; no completion or finish reason |
| `q4recovery20261208` | 10:52:00.255 | 503 | `rule=alias:engineering/qwen4-loom;pool=loom;worker=-;fallback=false` | Recovery request failed; further probes stopped |

Sanitized evidence is in `evidence/gateway-support-probe/{q4reason20261208,q4recovery20261208}/`.

Immediate evidence collection after the first failure recorded:

- Gateway and Loom services active with zero restarts; prior Vulkan and Gufo services inactive as intended by the Qwen4 takeover.
- Strict gateway health HTTP 200, ready, one of one workers healthy/available, zero active and queued gateway work; release ID matched the reviewed artifact.
- Loom `/ready` HTTP 200 for `Qwen/Qwen4-35B-A3B`.
- Loom `/v1/status`: registration `ready`, admission `open`, active `0`, queued `0`, parameter operation idle; AMD Radeon 8060S device present.
- Host memory: 122 GiB total, 81 GiB available; no swap pressure; Loom cgroup `oom=0`, `oom_kill=0`, `oom_group_kill=0`.
- GPU: 0% busy, 25 C edge temperature, 37% allocated memory.
- Activation recovery timer: active/waiting.
- Gateway journal contained only a periodic evidence-chain anchor during the request interval; no request-correlated gateway or Loom journal line was available.

After the failed recovery request, at 10:56:08Z, gateway strict health still reported the same healthy/available worker, Loom `/ready` was 200, `/v1/status` remained ready/open with zero active/queued requests, both services had zero restarts, and the activation recovery timer remained active.

The two request IDs were queried against request-scoped telemetry using the existing qualification identity. Both returned 404 (no request record). The live probe currently discards the error response body and only records HTTP status, route, request ID, and semantic-shape booleans. Thus the exact response error code was not preserved. The route header's `worker=-` plus the source branch in `orchestrator_runtime/runtime.py` that returns `pool_unavailable` when a route has no eligible candidate is consistent with pre-dispatch pool unavailability, but the error code is not proven from this response. No provider dispatch is claimed.

## Gate matrix update

| Gate | Status | Evidence / remaining gap |
|---|---|---|
| HMG-01 — n=1 contract | OPEN for current MS-S1 release | Current Qwen4 gateway request and attempted recovery both returned 503. No current-release completion exists. Local contract coverage remains from the prior report. |
| HMG-02 — authentication | PASS for current MS-S1 endpoint | Fresh 401 plus Bearer challenge and separate 403 above. |
| HMG-03 — least_busy boundary | PASS only for documented process-local contract | Existing implementation/evidence says process-local active-slot utilization; it is not used by this explicit alias route. No fleet-wide claim. |
| HMG-04 — provider conformance | OPEN | Qwen4 gateway routing failed before a provider response could be validated. No tool, structured-output, streaming, usage, or finish-reason claims are closed by this run. |
| HMG-05 — operational qualification | NOT STARTED on MS-S1 | No load or breaking-point phase was started because the single-request gateway baseline failed and its recovery request failed. Do not move to the other host until this host has a passing recovery request and its evidence is captured. |
| HMG-06 — schema parity | OPEN for live parity | Prior local OpenAPI and consistency tests remain valid; live Qwen4 request parity is unverified. |

No new Google-hypothesis probes were run in this follow-up. Their previous dispositions remain as documented in the existing Google claims ledger; this follow-up does not upgrade them.

### Feature-by-host/provider conformance snapshot

This matrix lists the current configured aliases from `playbooks/gateway_support_probe.yml`. “Not established” means no current-release live evidence was produced in this follow-up; earlier d34 evidence is stale for current MS-S1.

| Host | Provider/model alias | Text / n=1 | Stream / finish / usage | Tool calling | Structured output | Other schema features | Current disposition |
|---|---|---|---|---|---|---|---|
| ai-ms-s1-max-01 | HRX Loom / `engineering/qwen4-loom` → `Qwen/Qwen4-35B-A3B` | One bounded text probe and one recovery attempt both returned 503; no choice/finish/usage response | Not probed | Not probed; gateway currently declares unavailable | Not probed; gateway currently declares unavailable | Loom `/v1/status` advertises text and image input, but gateway reports image, reasoning, and controllable reasoning unavailable; streaming is declared only | **Blocked at route selection**; no feature conformance claim |
| ai-5820-01 | configured aliases `engineering/lead`, `engineering/lead-reasoning`, `engineering/deep`, `engineering/interactive-rocm` | Not freshly probed here | Not freshly probed here | Not freshly probed here | Not freshly probed here | Options, image, reasoning, seed/stop and other schema fields not freshly assessed here | **Unverified in this follow-up**; prior evidence must be joined only after exact current host release verification |

Required follow-up rows per alias remain: ordinary non-streaming text, streaming, `n=1`, finish reason, usage when emitted, tool call shape/finish metadata (inert schema; never execute), exact structured-output mode/schema, and every additional feature retained by OpenAPI. Unsupported features must be proven rejected before dispatch or removed from the claimed contract with a regression test.

### HMG-05 claim separation

- Safe checks completed here: readiness and strict health, one failed normal request plus one failed recovery request, authentication, route/worker observation, zero active/queued work, restart counters, Loom admission state, memory/OOM counters, GPU use/temperature, and recovery-timer state.
- Deterministic local-fake checks carried by the existing test suite include provider failure, routing rejection, cancellation, and streaming error paths; these do not qualify physical host failure or capacity behavior.
- Untested disruptive properties: worker loss/restart under load, resource exhaustion/breaking point, sustained goodput, host failure, and production rollback exercise. No claim is made for these properties. The agreed load plan remains authorized, but its baseline/recovery gate is currently failing on MS-S1.

## Suite and repository checks carried forward

The final-source checks recorded by the preceding qualification run are unchanged because HEAD and source files did not change:

- `scripts/check-gateway-quality`: 319 passed.
- Focused MS-S1/HRX Loom takeover contract tests: 17 passed.
- Full repository `.venv/bin/pytest -q`: 1,216 passed, 19 skipped, 136 subtests passed, one existing Starlette/httpx deprecation warning.
- `playbooks/reconcile.yml --syntax-check`: passed.
- Ansible full check mode: MS-S1 `ok=90 changed=17 failed=0`; ai-5820-01 `ok=138 changed=4 failed=0` (check-mode predicted changes only).
- `git diff --check`: passed.
- Artifact digest verification: `61801266c926c476434a5369b8262d0c025d5cb5bf43dacf9c6007d2b044b4ab`.

These results do not make the failed live request pass. The prior isolated retry of the Docker users-group suite also passed; the prior full-suite timeout and retry disposition are in the preceding report.

## Release parity and other host

The controller handoff and MS-S1 rollout to snapshot `06332245...` succeeded in the preceding run. The scheduled ai-5820-01 reconciliation then ran at `2026-12-08T11:00:14Z` to `11:04:16Z` from that same pinned snapshot. Its evidence directory is `/home/mike/.local/share/aihost/reconcile/evidence/ai-5820-01/2026-12-08T110018Z/`; run metadata records exit 0, 176 OK, 1 changed, 0 failed/unreachable, and the log shows the single change was the successful reconciliation stamp. No older artifact was restored.

At `11:05:31Z`, ai-5820-01 was active with zero restarts, strict health ready, 2/2 workers healthy, active/queued work zero, and the exact release/config hashes listed above. At `11:05:48Z`, MS-S1 was active with zero restarts, strict health ready, 1/1 worker healthy, active/queued work zero, Loom `/ready` 200, registration ready/admission open, and the same exact release/config hashes listed above. Host-specific release ID text differs by design; both `ARTIFACT.json` digests equal the reviewed digest. No production files were hand-edited.

The successful scheduled run confirms the controller continues to reconcile ai-5820-01 from the pushed source pin `06332245...`; the report-only `dc5cfa9` commit is not a deployment input. Before another live qualification phase, verify no controller service or shared lock is active and account for the next timer (MS-S1 11:31:32Z; ai-5820-01 12:01:10Z at the time of this capture).

## Verdict and exact remaining actions

**PARTIALLY SUPPORTED.** The Qwen4/Loom host is installed and idle, and its authentication gate passed. Gateway inference through the current route is not reliable: two bounded calls returned 503 while strict health and Loom readiness remained green. The exact 503 error body was not retained and request telemetry has no record; therefore provider conformance, release-level n=1, and MS-S1 load qualification remain open.

1. Improve the local support-probe evidence path so it records only sanitized error code, execution status, retryability, and any gateway failure class; never store response text, tool arguments, or credentials.
2. Diagnose why the gateway can report the Loom worker healthy/available while the Qwen4 alias returns `worker=-` and 503. Use the controller-owned committed/pushed source path for any fix; do not hand-edit the host or roll repeatedly over the current snapshot.
3. Establish one known-good Qwen4 gateway completion, then verify its route, completion shape, usage/finish metadata, and empty queue. Only then resume one-at-a-time feature probes and proceed to the authorized MS-S1 ramp/plateau/breakpoint plan.
4. If any load phase fails, capture incident evidence and complete recovery on MS-S1 before touching ai-5820-01. No breaking-point or sustained-load run occurred in this follow-up.
5. Revalidate ai-5820-01 exact hashes and health, complete its required live gates, produce the feature-by-host/provider matrix, and observe post-validation controller reconciliation before a final verdict.
