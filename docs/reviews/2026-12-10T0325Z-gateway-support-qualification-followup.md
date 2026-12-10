# Gateway support qualification continuation

**Evidence cut:** 2026-12-10 03:26 UTC
**Verdict:** **PARTIALLY SUPPORTED**
**Scope:** Homelab-AI only. The Nexus Code or any client repository was not inspected or modified.

This follow-up records the sampler correction, exact post-reconciliation host state, full-suite and check-mode results, MS1 vllm-top observation, and the latest T5820 failure boundary. It does not close provider conformance, MS1 sustained qualification, or the independent review gate.

## Repository and release authority

- Development checkout: `/home/mike/Projects/aihost`, branch `main`, `HEAD=origin/main=1f4051b99653b3cf7588c5b12075a58acc97451d` before this follow-up is committed.
- Pre-existing untracked user report `docs/reviews/2026-12-09T0915Z-gateway-capacity-sustained-support-followup.md` remains untouched and unstaged. Task-owned modifications are `docs/observability.md`, `evaluations/engx/gateway_sustained_probe.py`, `playbooks/gateway_sustained_probe.yml`, `playbooks/gateway_sustained_sample.yml`, and `tests/test_gateway_sustained_probe.py`.
- The immutable controller checkout at `/home/mike/.local/share/aihost/reconcile/snapshot` is clean and pinned to `1f4051b99653b3cf7588c5b12075a58acc97451d`. It is the authoritative unattended desired-state input; host-local changes are temporary. Both user timers are active. The 03:02:49 UTC T5820 schedule ran from 03:02:51 to 03:07:34 with exit 0; the MS1 schedule is next due at 03:31:31 UTC. No snapshot handoff has yet been made for this follow-up.
- The local gateway artifact command returned `9b38edb63482c13981e466ae40ef6aa1ed617eb34ec5e063fc22cff69e5d0fdf`.

The 03:25:58 UTC read-only observer capture is in `evidence/gateway-support-followup/20261210T0324Z/post-check-host-snapshots.log` (mode 0600). Both hosts still run the same artifact and manifest after the scheduled T5820 reconcile and full Ansible check mode:

| Host | Release ID | Artifact SHA-256 | Manifest | Dependency lock | Environment | RELEASE_ID file | Unit | Health after check mode |
|---|---|---|---|---|---|---|---|---|
| `ai-5820-01` | `t5820-gateway-sha256-9b38edb63482c13981e466ae40ef6aa1ed617eb34ec5e063fc22cff69e5d0fdf` | `9b38edb63482c13981e466ae40ef6aa1ed617eb34ec5e063fc22cff69e5d0fdf` | `2d84cd5842f6f4a3d2fff389bccf272cecd29d9176e56ac22a013a6cdd89b357` | `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa` | `3b0e173e412a25315624b93c5a6651ac9632397cda5b46eef529bbd249a9df4c` | `1af035f748d471dbe8787c5f89b7977707ad0f341f7767227166c5197003c852` | `de7fc0cdacb12e8a03a41457fbf23d7ba45ce74accc1a0115e5729520e059cb3` | Ready, 2 workers, active=0, queued=0; PID 763028; recovery timer active; OOM counters 0 |
| `ai-ms-s1-max-01` | `ms-s1-gateway-sha256-9b38edb63482c13981e466ae40ef6aa1ed617eb34ec5e063fc22cff69e5d0fdf` | same | `2d84cd5842f6f4a3d2fff389bccf272cecd29d9176e56ac22a013a6cdd89b357` | `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa` | `dbbd78eb017f27503ee463acf84ba56520da071ad19f3648f4b172d4813cd156` | `30e7142240bd695b62fa0a9d0d8c308688c571b687509040717ed79536fb1f38` | `e619df7ea6bef6190d2077d2a75d97282531dc916caae8031b7bf3d668656728` | Ready, 1 worker, active=0, queued=0; PID 3522439; recovery timer active; OOM counters 0 |

The two 03:18 post-check PIDs matched the 03:08 pre-check PIDs. No gateway or model worker was restarted by check mode. Host-specific environment, release-ID, and unit hashes intentionally differ.

## MS1 vllm-top display and Loom telemetry

At 03:24:46 UTC the managed `vllm-top-console.service` TTY1 was captured read-only. `/usr/local/bin/vllm-top` is SHA-256 `d70030d89d12665ecfd4bd100e12dc370ce4f9a68d4a918b2c0719ff8afe004e`, version 1.1.1. TTY1 showed **Loom pool**, `pool resident 0.0%`, `pool tokens 704/2894800`, and no `kv cache n/a (not reported by this engine)` line. A one-shot using `/home/mike/.config/vllm-top/config.toml` likewise showed `loom pool 704/2894800 tok` and the configured MS1 gateway worker. The user's separately attached terminal is not controllable from the managed TTY; this evidence establishes the managed console state only.

The 02:46 UTC gateway health record identified prefix-hit values as `provider_usage`: 0 cached tokens across 992,123 provider prompt tokens. At 03:24 the TTY still displayed 0% cached/hit. This is a provider-usage observation, not a Loom `/metrics` KV gauge. Loom's elastic pool residency must not be named KV occupancy. Live semantic response caching remains disabled.

## Sampler correction and validation

The old looped `include_tasks` expanded all 240 child iterations before Ansible could observe early workload completion. After a failure, it drained no-op tasks and delayed evidence/recovery. The playbook now initializes index 0 and uses a dynamically recursive include that stops when the async job/summary is complete or the iteration cap is reached. A localhost Ansible reproduction stopped after two samples and kept the integer index type. The test asserts the recursive include and cap.

The HTTPError handler in `gateway_sustained_probe.py` now records only safe certainty fields (response request ID, route, error type/code, dispatch status, and retryable) and omits the error message/body. Its focused test passes.

| Check | Command | Result |
|---|---|---|
| Focused sampler suite | `.venv/bin/pytest -q tests/test_gateway_sustained_probe.py` | 18 passed |
| Canonical gateway quality | `sh scripts/check-gateway-quality` | 326 passed in 107.10s |
| Full repository suite, after sampler/harness changes | `.venv/bin/pytest -q` | 1,264 passed, 2 skipped, 140 subtests, 0 failures; one existing Starlette/httpx deprecation warning; 1,728.76s |
| `os_tuning_kernel_memory` disposition | Full suite above; implementation/test contract at `roles/os_tuning/tasks/emit_checks.yml:53`, `roles/validation/files/aggregate_validation.py:40`, `tests/test_data_contracts.py:302-303` | Passed; it is the optional tuning warning contract, not an unexplained failure |
| Ansible syntax | `site.yml`, `reconcile.yml`, `reconcile-controller.yml`, `gateway_sustained_probe.yml`, `gateway_breakpoint_probe.yml`, `gateway_breakpoint_recovery.yml` with `--syntax-check` | All passed |
| Full read-only check mode | `flock --wait 30 .../ansible-snapshot.lock .venv/bin/ansible-playbook -i inventory/production/hosts.yml playbooks/reconcile.yml --check --diff --limit ai-5820-01,ai-ms-s1-max-01` | Exit 0; 5820 `ok=138 changed=3 failed=0`, MS1 `ok=90 changed=3 failed=0`. The three changes are check-mode predictions, including the timestamped reconciliation stamp (`git_sha=unknown`). The previously reported strata-worker hash assertion did not recur. Post-check PIDs and release hashes are unchanged. |
| Loom display source test suite | `cd vllm-top && cargo test --locked --offline` | 168 passed (no vllm-top source change in this follow-up) |
| Live artifact digest | `.venv/bin/python roles/orchestrator_gateway/files/gateway-artifact.py . roles/orchestrator_gateway/files/gateway-requirements.lock --digest` | Matches both host verifiers: `9b38edb...` |
| Diff whitespace | `git diff --check` | Passed |

## Latest 9b38edb live behavior and provider matrix

T5820's bounded run `T5820R9bSustainR3D20261210T0208` reached a real device failure; it is not a sustained pass. The synthetic mixed workload used concurrency 8, 50 requests/minute, 128-token cap. It sent 289 requests (287 HTTP 200, two HTTP 503) for 346.482 seconds before stopping at the first failure. Latency p50/p95/p99 was 3.0138/3.3044/3.3198 seconds and measured goodput was 62.4246 completion tokens/second. `aihost-vllm-worker1.service` failed with Level Zero `UR_RESULT_ERROR_DEVICE_LOST`; kernel logs recorded Xe CCS and BCS GT engine resets. No kernel/cgroup OOM, host reboot, or host loss occurred. Gateway health returned after load stopped; three stable recovery samples, two HTTP 200 smokes, idle queue, timer active, and release verifier passed. The formal recovery observer reported 301.154 seconds; the delayed first recovery sample came from the old statically expanded loop. Full event analysis: `evidence/gateway-breakpoint/T5820R9bSustainR3D20261210T0208/failure-analysis.json`. The exact failure class fields were added to the harness after this incident, so the two rows contain HTTP 503 certainty metadata only through correlated engine/kernel evidence.

MS1 run `Ms1R9bSustainR6D20261209T2357` did not complete its plateau: an external watchdog stopped it after 11 requests due to comparing the idle baseline to the first sample. Recovery and two smokes passed, but it is not a plateau pass. Prior 30-minute MS1 results are on older artifact `44e5658b...`; they do not qualify 9b.

| Host/provider/model | Feature | Current evidence and result | Boundary |
|---|---|---|---|
| MS1 / HRX Loom / `engineering/qwen4-loom` | `n>1` | `MS1Q4N2D20261209T2343`: HTTP 422 `unsupported_feature`, `not_dispatched`, nonretryable, no route | Pass for tested current 9b shape |
| MS1 / HRX Loom | Missing credential / restricted credential | `MS1Q4Auth20261209T2344`: 401 with Bearer challenge; 403 without challenge | Pass for those identities; no credentials changed |
| MS1 / HRX Loom | Sampling/options, stop, seed, penalties, max completion, reasoning-none, top-p | `MS1Q4FeatD20261209T2344`: bounded 16-token probes returned 200, `finish_reason=stop`, valid semantic and usage shape for tested options | Narrow single-case conformance |
| MS1 / HRX Loom | Tools, parallel tools, strict tool, structured output, strict JSON, image | Tool/structured/image features returned 422 `capability_unsupported` or `unsupported_feature`, `not_dispatched`, no route | Explicitly unsupported/rejected; tool-call serialization and structured output are not claimed. Some feature probe records are `passed=false` because support was expected by the probe, despite a safe pre-dispatch rejection. |
| MS1 / HRX Loom | Default route | HTTP 200, but the 16-token case ended `length` | Do not use as READY/content-shape qualification |
| MS1 / HRX Loom | Stream, ordinary n=1 text/usage | Older 9b mixed R6 stopped early at 11 requests; no current 30-minute proof | Open; re-run after sampler commit and reconciliation |
| 5820 / vLLM `engineering/lead` | Mixed text/stream at concurrency 8 | In R3, the 287 successful cases included both modes before device loss; two following 503s correlated to worker/device failure | Basic observed output only; not a plateau pass |
| 5820 / Strata `engineering/deep` | Text/stream/tools/structured | Prior 44e evidence exists; not repeated on 9b | Open for current 9b |
| Both / all routes | Provider-wide options, usage and schema parity | Local contract tests pass; some per-provider live cases exist on older release | Not closed; no cross-engine parity claim |

HMG-03 remains bounded to deterministic process-local active-slot utilization, unused by the current production route and not fleet-wide balancing. Semantic cache is disabled live. `n>1` live rejection and auth evidence on MS1 are fresh for 9b; T5820 current-release auth and `n>1` still need fresh probe evidence. Central trace receipt and complete OpenAPI live parity are not established. The earlier `interactive-moe` READY mismatch remains unresolved; the report evidence distinguishes a `length` finish from a valid READY response but does not isolate model nondeterminism versus adapter transformation.

## Gate status and exact remaining actions

| Gate | Status | Reason |
|---|---|---|
| HMG-01 | PARTIAL | MS1 `n>1` pre-dispatch rejection and n=1 forms have evidence; fresh T5820 `n>1` check is outstanding. T5820 current run had successful n=1 plain/stream calls before the engine failure. |
| HMG-02 | PARTIAL | MS1 401/403 is fresh; T5820 needs current 9b auth evidence. |
| HMG-03 | PASS for process-local contract only | No fleet-wide or production-route balancing claim. |
| HMG-04 | PARTIAL | HRX Loom text/options are bounded; tool/structured features reject pre-dispatch; Strata and vLLM complete current-release matrices remain open. |
| HMG-05 | PARTIAL | T5820 hit a real device-loss boundary and recovered; no 30-minute 9b plateau. MS1 9b plateau remains untested. Worker/gateway/host loss, OOM, and rollback exercise remain open. |
| HMG-06 | PARTIAL | Local schema consistency passes, but complete live OpenAPI/provider parity, trace receipt, and central alert evaluation remain open. |

The report verdict stays **PARTIALLY SUPPORTED**. The revised sampler and read-only validation are ready for the committed controller handoff. Remaining dependencies are: commit/push the scoped changes; after the 03:31 MS1 timer finishes, advance the controller snapshot using `docs/operations/reconciliation-reloads.md`; verify controller-owned convergence; rerun MS1 30-minute mixed plateau and bounded breaking-point phase with immediate capture/recovery; then perform fresh T5820 current-release auth/`n>1` and a 30-minute stable profile only below its observed device-loss boundary; complete provider/schema probes and independent support-envelope review. The next MS1 load run must finish its evidence capture and recovery before any T5820 test starts.

## Post-cut reconciliation and TUI recheck

The scheduled MS1 reconciliation triggered at 03:31:31 UTC completed at 03:34:42 UTC with exit 0 (`ok=134 changed=2 unreachable=0 failed=0 skipped=160`). Its run record is under `/home/mike/.local/share/aihost/reconcile/evidence/ai-ms-s1-max-01/2026-12-10T033133Z/`. Both scheduled reconciliation timers remained active afterward. The controller snapshot remained at `1f4051b99653b3cf7588c5b12075a58acc97451d`; the snapshot handoff was not attempted while the service or lock was active.

Fresh read-only observer records at 03:35:45 UTC are `evidence/gateway-support-followup/20261210T0336Z/{5820,ms1}-snapshot.json`. Both gateways were ready and idle, release verification passed, and the recovery timers were active. Both still ran artifact `9b38edb63482c13981e466ae40ef6aa1ed617eb34ec5e063fc22cff69e5d0fdf`, manifest `2d84cd5842f6f4a3d2fff389bccf272cecd29d9176e56ac22a013a6cdd89b357`, and dependency lock `180ae6b9a571dbfcffd33c0d0fb2c486d16b4921b40a292af831099517319baa`. Host-specific environment, release-ID, and unit hashes matched the table above; gateway PIDs were unchanged (T5820 763028, MS1 3522439).

At 03:31 UTC the separate MS1 `pts/2` TUI process was PID 3666015, started from `/usr/local/bin/vllm-top` with SHA-256 `d70030d89d12665ecfd4bd100e12dc370ce4f9a68d4a918b2c0719ff8afe004e`, the same binary as the managed TTY1 service. A fresh one-shot using the managed config reported `pool 704/2894800 tok`; a one-shot without an explicit config showed the same Loom pool. A `SIGWINCH` redraw request was sent to PID 3666015 and the process remained running. Its terminal contents cannot be read without taking over `pts/2`, so the content after redraw remains unverified. No vllm-top source or host configuration change was needed based on the accessible live evidence.
