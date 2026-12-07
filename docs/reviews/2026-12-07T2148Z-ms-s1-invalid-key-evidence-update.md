# MS-S1 invalid API-key evidence update

**Evidence cut:** 2026-12-07 21:48 UTC

**Scope:** Homelab-AI only. No Nexus Code or client repository was inspected.

## Release authority and current host state

The repository is `/home/mike/Projects/aihost`, branch `main`, clean before this report, with local `HEAD` and `origin/main` both at `d520922cfbe2d904a2c5b32c619baac4e3579fc6`. The reconciliation snapshot remains detached at the committed and pushed runtime source `4a06c00165c5f146afde640336c320ca30f8cd85`. The later `d520922` commits contain report updates and do not change the runtime artifact or desired release, so no controller pin change is needed for this report.

Read-only checks at 21:46 UTC found `aihost-orchestrator-gateway.service` active on both hosts, with the running process paths resolving to the same full artifact digest `f414ad2be3f939f3dd8a5f650c865641ea77ae05a0a320b214ceeb668370cac8`. The activation recovery timer was active on both. The previous 21:33 evidence cut records strict readiness, worker counts, idle queues, full release/config hashes, and the successful scheduled reconciliation stamps; this update did not rerun model requests. The next scheduled reconciliation times remain 22:04:58 UTC for `ai-5820-01` and 22:31:13 UTC for `ai-ms-s1-max-01`.

## Invalid-key log distinction

The supplied 05:13 UTC `Invalid API Key` entries remain in retained syslog. They are historical records; their continued presence does not show that the error is still happening. A fresh journal query from 21:33:00 through 21:46 UTC found zero matching entries on MS-S1 (and zero on 5820).

The gateway's independent engine-stat collector makes authenticated worker metrics requests, and its configured refresh interval is one second (`orchestrator_runtime/health.py:430-468, 584-595`). The approximately one-second spacing in the supplied entries is consistent with that path. Prior read-only checks established that both the configured worker key and the gateway's loaded worker credential matched, and each returned HTTP 200 from the Vulkan worker `/metrics` endpoint. The explicit observability probes also returned HTTP 200 for `/metrics` and `/slots` at 05:21 UTC. These results support gateway observability as the leading hypothesis, but do not prove which process generated the historical rejected requests or why they were rejected at that time.

At 21:46 UTC, the managed `vllm-top` process was configured with `auto_discover = false`; its observed TCP connections were to the gateway listener on `127.0.0.1:8010`, with no connection to worker port 8112. This makes direct worker discovery by the currently running console an unlikely explanation for a new error burst. No credentials, service configuration, or running processes were changed during this check.

The prior detailed attribution and credential investigation is in [the 20:22 observability/auth follow-up](2026-12-07T2022Z-observability-auth-log-followup.md). The current finding remains: historical root cause unconfirmed; no fresh invalid-key messages in the observed interval. If the entries recur, capture synchronized gateway stats-poll events and worker-side caller/path metadata before changing polling or credentials.

## Commands and results

- `git rev-parse HEAD origin/main`: both `d520922cfbe2d904a2c5b32c619baac4e3579fc6`.
- `git -C /home/mike/.local/share/aihost/reconcile/snapshot rev-parse HEAD`: `4a06c00165c5f146afde640336c320ca30f8cd85`.
- `systemctl --user list-timers --all 'aihost-reconcile*'`: both host-specific timers active with the next runs recorded above.
- Ansible read-only unit/process/journal query from mike-dev: gateway active on both; process paths contain the full shared artifact digest; recovery timers active; zero `Invalid API Key` entries since 21:33 UTC.
- MS-S1 read-only process/config/socket query: `vllm-top` has `auto_discover = false` and established connections to local gateway port 8010.
- No source, host configuration, credentials, or runtime state changed. No deployment was performed.

**Verdict remains PARTIALLY SUPPORTED.** This evidence update closes no additional HMG gate. HMG-04/HMG-06 provider and schema coverage and HMG-05 operational qualification remain as listed in the 21:33 follow-up.
