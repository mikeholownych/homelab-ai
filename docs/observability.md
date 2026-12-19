# Observability Architecture

The production stack has two coordinated layers: local operational failure monitoring on the hosts/controller, and the continuous metrics/logs/traces stack on the dedicated `grafana` host (`10.0.8.2`). Current live verification evidence for Wave 2 is retained in `docs/observability-wave2-verification.md`; the dashboard suite has since expanded from the four dashboards recorded there to six.

## 1. Operational failure monitoring (implemented)

- `aihost-alert@.service`: `OnFailure=` hook on lifecycle timers; appends local alert records and supports an argv-only forwarding command via `/etc/local-ai/alert.env` (`AIHOST_ALERT_COMMAND`).
- `notify-outages.py` / `aihost-outages.timer` on the observability host checks VictoriaMetrics `/health`, vmalert rule health, Alloy component health, and synthetic-canary freshness, publishing `ObservabilityDeadman` transitions and dead-man textfile metrics.
- Drift and validation status artifacts (`/var/lib/local-ai/evidence/reconcile-last.json`, drift status) feed the posture exporter and `aihost_reconciliation_timer_active`. On both active inference hosts `aihost_reconciliation_timer_active == 0` is by design: scheduled reconciliation runs from the controller (`docs/operations.md`), not from an on-host timer.
- Prometheus/vmalert alerts route through local Alertmanager to the authenticated gateway AIOps webhook (`https://10.0.8.5:8443/aiops/webhook/api/v2/alerts`) and the controller incident journal. External paging (PagerDuty/Slack/email) is intentionally unconfigured in the single-organization boundary (`docs/operations/epq11-single-org-notification-boundary.md`).

## 2. Continuous telemetry stack (implemented on `grafana`)

All components are fetched by `roles/observability` with exact SHA-256 pins and run loopback-only where applicable:

| Component | Role | Pinned version |
|---|---|---|
| Grafana Alloy | scrapes node_exporter/textfiles and gateway metrics, forwards logs to Loki, remote-writes to VictoriaMetrics | `v1.19.2` |
| VictoriaMetrics single-node | TSDB store and recording-rule target | `v1.150.0` |
| vmalert | evaluates rendered recording and alerting rules, writes derived series back to VictoriaMetrics | from pinned `vmutils` tarball |
| Alertmanager | groups and routes alerts to the gateway AIOps webhook | `0.35.1` |
| Grafana | six dashboards over VictoriaMetrics/Loki/Tempo datasources | `13.2.0` |
| Grafana Image Renderer | headless panel PNG snapshots on loopback `:8081` | `4.1.5` |
| Loki | local log aggregation (30-day retention) fed by Alloy | `v3.7.6` |
| Tempo | OTLP traces (gRPC `:4317`, HTTP `:4318`) and service-graph metrics generator | `v3.1.0` |
| Synthetic canary | controller-side end-to-end heartbeat via gateway | repository script |

The `observability` role defaults fail closed (`observability_stack_status: pre_verification_fail_closed`, `observability_install_enabled: false`); the `grafana` host is marked `commissioned` and the stack is active. The inference hosts keep `features.observability: false` because the stack runs on `grafana`.

### Metrics collection paths

1. **Host and GPU telemetry:** `roles/monitoring/files/write-textfile-metrics.sh` runs every 60 seconds via `aihost-metrics.timer` on `ai-5820-01` and `ai-ms-s1-max-01`.
   - Intel host: hwmon per-sensor temperatures/limits (`pkg`, `vram`, `pcie`, `mctrl`), energy, RC6 idle residency, throttle state, PCIe link width/speed, DRM fdinfo VRAM accounting, thermal severity guard (warn 75°C / crit 85°C, kernel-limit tightened), and `aihost_metrics_last_success_timestamp_seconds`.
   - MS-S1 host: edge temperatures, package power, `gpu_busy_percent`, GTT memory pool under `aihost_gpu_vram_*`, and HRX Loom model-server metrics from `http://127.0.0.1:18080/metrics` into `hrx-loom.prom`.
2. **Gateway metrics bridge:** each gateway listens on loopback `127.0.0.1:8010/metrics` in local mode; the textfile writer polls it into `gateway.prom` (atomic tempfile rename), exposing worker health, routing decisions, dispatches, request durations, authority validations, and gateway scrape status.
3. **Alloy ingestion:** Alloy on `10.0.8.2` scrapes both inference hosts (`10.0.8.5:9100`, `10.0.8.6:9100`, `job="aihost"`), the loopback gateway scrapes, and observability components; it remote-writes to VictoriaMetrics at `http://127.0.0.1:8428` and forwards logs to Loki.
4. **Model page-cache and faults:** `fincore` on mapped GGUF files (`aihost_llama_model_file_cached_bytes`/`size_bytes`) and procfs major-fault counters.

### Rules and thresholds

`observability/prometheus/rules/aihost.rules.yml` is rendered from `roles/observability/templates/vmalert-recording-rules.yml.j2` by `observability/tools/render_rules.py`; it currently contains **48 alerts and 29 recording rules**. Every alert has severity, summary/description, current value, threshold, `for:` duration, and a non-empty `runbook_hint` (verified in EPQ-11 evidence and the alert/runbook matrix). Key thresholds:

- GPU memory/GTT pressure: warning `> 0.92` for 10m, critical `> 0.96` for 5m (`AihostGpuMemoryPressureWarning` / `Critical`), with matching 92% / 96% markers on both `aihost-host-overview` and `aihost-host`.
- Host memory: `HostHighMemoryUsage >= 92%` for 3m; `HostMemoryPressureHigh` when utilization `>= 85%` or memory PSI wait `> 0.05`.
- Engine KV cache: near-full `> 0.9` for 10m, pressure `> 0.80` for 5m; Strix Halo GTT near saturation `> 0.94`.
- Thermal: warning `>= 75°C` for 2m, critical `>= 85°C` for 1m, plus kernel-limit headroom `< 10°C`.
- Worker/engine liveness: `InferenceWorkerDown` for `aihost-llama-gpu0.service` / `aihost-strata-worker.service`; engine stalled warning `> 30s`, critical `> 120s` (watchdog restart threshold 120s).
- Telemetry freshness: host textfile stale `> 180s` for 2m; gateway bridge stale/failed for 2m; Loom scrape bridge missing/stale thresholds in the `HRXLoom*` rules.

The gateway TLS alert `AihostGatewayCertExpiringSoon` maps to the explicit operator runbook action `gateway-tls-cert-renewal` (`docs/operations/gateway-tls-cert-renewal.md`). `orchestrator_runtime/aiops.py` classifies alert/cause strings and preserves bounded `runbook_hint` annotations; all 48 production alerts carry a hint in `assurance/evidence/epq11-alert-runbook-matrix.json`.

### Distributed tracing and service graph

Grafana Tempo runs with the embedded `metrics_generator`:
- OTLP receivers listen on gRPC `:4317` and HTTP `:4318`.
- Loki datasource derived fields link `traceID`/`trace_id` entries to Tempo (`uid: tempo`).
- Tempo writes `traces_service_graph_request_total` and `traces_spanmetrics_*` to VictoriaMetrics (`http://127.0.0.1:8428/api/v1/write`), populating Grafana Service Map/Node Graph.

Backend pipeline readiness is verified with constructed telemetry spans. Native in-process instrumentation across Nexus, the gateway, and inference workers remains an unproven boundary; trace panels remain unpopulated during normal production inference and W3C `traceparent`/`tracestate` handling is limited to the documented gateway behavior.

## 3. Operational dashboards suite (six dashboards)

Templates live in `roles/observability/templates/aihost-*.json.j2` and are synced to `observability/grafana/dashboards/*.json` by `python3 observability/tools/build_dashboards.py`; `--check` is contract-tested.

| Dashboard Name | UID | Scope |
|---|---|---|
| **aihost Appliance & GPU Telemetry** | `aihost-appliance-telemetry` | High-level appliance overview, worker/gateway availability, active workload, GPU thermals/power, CPU saturation, telemetry freshness, active alerts, Loki logs |
| **AIHost - inference** | `aihost-inference` | Prompt/decode speeds, prefix-cache hit ratio, p50/p95 duration, queue latency, outcomes, KV cache occupancy, routing decisions, dispatches, authority validations, release lifecycle |
| **AIHost - host and GPU** | `aihost-host` | Per-GPU frequencies/power/energy/thermals/throttles/PCIe, per-core CPU saturation, memory/swap/PSI, disk/network, page-cache residency, HRX Loom row |
| **Observability Stack Infrastructure Health** | `observability-stack-health` | Alloy targets/remote-write, VictoriaMetrics, Loki, Tempo, vmalert, Alertmanager/canary/dead-man health, scope boundary notes |
| **AIHost - SLO Executive** | `aihost-slo-executive` | 7d/30d gateway availability SLO/error budget, goodput vs bounded overload, worker recovery SLOs, AIOps closed-loop summary, EPQ 16/16, snapshot/drift posture, Vault/tmpfs/Raft backup age |
| **AIHost - security compliance** | `aihost-security-compliance` | 401/403 auth/RBAC/pinning denials, quota utilization, guardrail/DLP violations, TLS expiry, Vault/tmpfs isolation, encrypted Raft backup RPO |

All dashboards include cross-navigation links, units, descriptions, and template variables (`DS_PROMETHEUS` on all; `instance` on overview/host/inference; `worker` and `model` on inference). Queries use explicit job labels and zero/idle fallbacks (`or vector(0)` etc.) because telemetry is sparse when idle.

## 4. Operational boundaries and limitations

- **GPU VRAM/GTT accounting:** Intel `xe` DRM fdinfo (`drm-pdev`, resident/total VRAM KiB) and PCI BAR2 aperture give per-device VRAM; MS-S1 exports amdgpu GTT usage under the same `aihost_gpu_vram_*` series. Loom does not export a KV occupancy gauge; its pool residency (`loom_serve_model_observation`) is distinct from KV occupancy, and prefix-hit ratios come from provider usage fields.
- **PCIe topology on `ai-5820-01`:** physical slots negotiate Gen3 x16 (8 GT/s) on the C422 platform; the x1/2.5 GT/s endpoint metric reflects the onboard bridge-to-graphics-tile link, not a slot defect. Both slot and endpoint metrics are plotted separately.
- **Alert notification boundary:** alerts are evaluated every 15s and routed to local Alertmanager -> authenticated gateway AIOps webhook/controller incident journal and local alert audit logs; external paging is not configured. Firing alerts will not page on-call personnel unless external delivery is separately configured.
- **Reconciliation timer:** `aihost_reconciliation_timer_active == 0` on inference hosts is expected because scheduled reconciliation runs from the controller snapshot.
- **Metric absence vs zero:** absent counters (e.g. `outcome="rejected"` when idle) render as no data unless a fallback is defined; physical gauges and fallback expressions render measured zeros.

## 5. Secrets, installation and verification checklist

The Grafana admin password, encryption `secret_key`, and image-renderer token are three distinct values read from one Vault secret (`secret/local-ai/observability/grafana-admin`) into root-only mode-0600 tmpfs files under `/run/aihost-observability/`; the role fails closed if any value is missing, empty, or equal to another. Rotating `secret_key` is destructive for Grafana-encrypted datasource secrets/sessions. See `docs/vault.md` and `docs/security/key-custody-and-rotation.md`.

Verification checklist (run before enabling/changing the stack):
1. `grafana` host is present with the runtime account, filesystem, and tmpfs secret delivery working.
2. Vault secret `secret/local-ai/observability/grafana-admin` exists with three distinct values.
3. `python3 observability/tools/render_rules.py --check` and `python3 observability/tools/build_dashboards.py --check` pass; `promtool check rules` and `promtool test rules` pass.
4. VictoriaMetrics `/api/v1/status/tsdb` returns `status=success` with positive `data.totalSeries`; all expected scrape targets are `up == 1` (both inference hosts, gateways, Alloy, observability services).
5. `aihost:gpu_temperature_celsius:peak` and the Loom/GPU memory series are present in VictoriaMetrics; Grafana datasource queries and rendered panels return data; canary heartbeat is fresh (`aihost_synthetic_canary_success == 1`) and dead-man metrics are healthy.

In check mode the install role is inert: it renders templates and records `observability_validation_status: NOT_TESTED` without downloading, starting, or mutating services.
