# Observability Wave 2 Verification Evidence

Date: 2026-12-17 UTC. This is the historical Wave 2 verification record; current thresholds and the six-dashboard suite are documented in `docs/observability.md` and rendered from code. Scope: approved observability coverage, canary/dead-man,
Alertmanager, cardinality, fast/slow scrape split, and single-source rules.
All host changes were applied through Ansible from `inventory/production/hosts.yml`.

## Batch 1 — GPU memory export, canary heartbeat and dead-man switch

### Commits

- `0885cf0e` — aggregate GPU DRM clients, canary heartbeat metrics, outage dead-man checks
- `8922d236` — tolerate racy `/proc` exits during DRM aggregation
- `e035656e` — emit canary heartbeat with correct timestamp argument order

### Implementation

- `roles/monitoring/files/write-textfile-metrics.sh` scans all `/proc/*/fdinfo` DRM clients,
  deduplicates by `(pdev, drm-client-id)`, sums per-device resident VRAM/GTT, and keeps
  `aihost_llama_worker_vram_resident_bytes` scoped to `llama-server`.
- `scripts/synthetic-canary` emits
  `aihost_synthetic_canary_success`,
  `aihost_synthetic_canary_last_attempt_timestamp_seconds`, and
  `aihost_synthetic_canary_last_success_timestamp_seconds` via VM import through the
  existing controller SSH path.
- `roles/synthetic_canary` uses a 5m timer and `OnFailure=aihost-alert@%n` with a user
  `aihost-alert@.service` template.
- `roles/observability/files/notify-outages.py` now probes VictoriaMetrics `/health`,
  vmalert `/api/v1/rules` health, Alloy component health, and canary freshness and
  publishes `ObservabilityDeadman` transitions independently of vmalert.

### Deployment output

- Monitoring role deployment:
  - `ai-5820-01`: `ok=15 changed=1 failed=0`
  - `ai-ms-s1-max-01`: `ok=15 changed=1 failed=0`
  - `grafana`: `ok=11 changed=0 failed=0` (metrics writer disabled on observability-only host)
- Observability aiops deployment on `grafana`: `ok=16 changed=4 failed=0`
- Synthetic canary role on controller: `ok=5 changed=2 failed=0`

### Verification

- `tests/test_monitoring_textfile_metrics.py tests/test_observability_as_code.py tests/test_aiops.py`:
  **135 passed** after Batch 1 implementation; regression added for Strata fdinfo
  `30,020,068 KiB` on `0000:93:00.0` and duplicate client-id deduplication.
- Live VRAM after deployment:
  - T5820 GPU 0: `aihost_gpu_vram_used_bytes=20,693,733,376` (ratio `0.6023`)
  - T5820 GPU 1: `aihost_gpu_vram_used_bytes=30,740,549,632` (ratio `0.8947`, previously `0`)
  - MS-S1 GPU 0: ratio `0.6213`
- Live canary heartbeat:
  - `aihost_synthetic_canary_success 1`
  - `aihost_synthetic_canary_last_success_timestamp_seconds` ingested; age fell below 20m
- Simulated failing canary (`cycle` with failing probe):
  - `events=[('AIHostSyntheticCanaryFailed', 'firing')]`
  - heartbeat emitted `aihost_synthetic_canary_success 0`
- `notify-outages` dead-man service on `grafana`: `start_rc=0`, `Result=success`,
  `deadman.json=[]`; previous simulated failure transitioned `RESOLVED`.

## Batch 2 — Rules, Alertmanager, inhibition and incident annotations

### Commits

- `03690082` — deploy Alertmanager, standardized P1 rules, bounded incident annotations
- `e03b078d`, `28730834` — controller promtool validation fixes
- `00d59260`, `4321d1f0` — gateway release pins/directories for the aiops annotation release

### Implementation

- `roles/observability/templates/vmalert-recording-rules.yml.j2` now has 45 alerts and 29
  recording rules, preserving `instance` across GPU temperature, thermal severity, worker
  error ratio and streaming slow-consumer alerts. Every alert has `service` label and
  `summary`, `description`, `current_value`, `threshold` and `runbook_hint` annotations.
- New alerts include engine stall, GPU memory pressure, KV cache pressure, host memory
  pressure, ITL degradation/jitter, tightened TTFT anomaly, inflight failover spike,
  circuit breaker half-open/flapping, idle GPU power, gateway metrics scrape failure, and
  stale canary.
- `roles/observability/templates/alertmanager.yml.j2` deploys Alertmanager v0.35.1 pinned by
  SHA-256 (`626bb9ae...`, binary `53d39b35...`) on `10.0.8.2`, loopback `127.0.0.1:9093`,
  with grouping `group_wait: 30s`, `group_interval: 5m`,
  `repeat_interval: 4h`, authenticated webhook
  `https://10.0.8.5:8443/aiops/webhook/api/v2/alerts`, bearer token file and pinned CA,
  and inhibition rules for `OrchestratorGatewayDown` and `AihostTargetDown`.
- vmalert notifier now points to local Alertmanager.
- `orchestrator_runtime/aiops.py` persists bounded/sanitized whitelist annotations
  (`summary`, `description`, `runbook_hint`, `current_value`, `threshold`) and maps
  `engine_stalled`, `gpu_memory`, `itl_latency`, `canary_stale`, `gpu_power` and
  observability causes.

### Deployment output

- Alertmanager role on `grafana`: `ok=10 changed=9 failed=0`
- Notifier/rules update: `ok=16 changed=3 failed=0`
- Full rules install: `ok=6 changed=5 failed=0`
- Gateway release deployment after pinning `1aeca1addbda62a23d2929b10b74086ece18c39619cf12c865a1a79713a6c37c`:
  - `ai-5820-01`: `ok=99 changed=7 failed=0`
  - `ai-ms-s1-max-01`: `ok=74 changed=1 failed=0`
  - Both strict health HTTP 200, `ready=true`, release `...-sha256-1aeca...`, workers 3/1.

### Verification

- `promtool check rules observability/prometheus/rules/aihost.rules.yml`: **SUCCESS, 74 rules**
- `promtool test rules observability/prometheus/tests/aihost.rules.test.yml`: **SUCCESS**
- Live vmalert rule groups: `aihost_aiops=13`, `aihost_alerts=36`,
  `aihost_gateway_tls=1`, `aihost_host_synthesis=24`; all health `ok`, no evaluation errors.
- Alertmanager `/api/v2/status`: version `0.35.1`, cluster `ready`.
- Live delivery test via Alertmanager API:
  - Posted `AihostEngineStalled` smoke alert to Alertmanager at `20:03:20Z`.
  - Alertmanager delivered authenticated webhook to gateway; gateway `/aiops/incidents`
    returned incident root cause `engine_stalled`, device `observability-test`, host
    `smoke-observability-test`.
  - Persisted incident file contained bounded annotations: `summary`, `description`,
    `runbook_hint`, `current_value: "42"`, `threshold: "30s"`; no private extra field.
  - Smoke incident was subsequently resolved directly on the gateway and removed from
    Alertmanager active alerts.
- Tests: `tests/test_aiops.py` and `tests/test_observability_as_code.py` passed after
  receiver/annotation updates.

## Batch 3 — Cardinality, 10s/30s split and single-source rules

### Commits

- `53ca0282` — split fast gateway scrape, lightweight timer, bounded cache model labels
- `8235b24a` — gateway release pins/directories for bounded labels
- `6862c4ad` — preserve `up` series and dedupe GPU/worker energy join
- `5a205485` — aggregate prefix cache ratio across split jobs
- `50e694e7` — guard memory forecasts against telemetry initialization steps
- `51598216` — alloy relabel test asserts `up` and family partition

### Implementation

- `orchestrator_runtime/runtime.py` adds `_bounded_model_label` and applies it to
  `aihost_gateway_cache_hits_total` / `aihost_gateway_cache_misses_total`; unknown model
  strings map to `unknown`.
- `write-textfile-metrics.sh gateway` polls only localhost gateway `/metrics` and
  hrx-loom; new `aihost-gateway-metrics.timer` runs it every 10s with `OnFailure`.
- Alloy has separate `prometheus.relabel` filters and scrapes:
  - `aihost`: 30s host/GPU/node profile
  - `aihost_gateway`: 10s gateway/hrx profile
  - `observability_self`: 60s
  - both relabel filters retain `up`.
- `AihostMetricsFileStale` tightened to `>180s for 2m`; gateway bridge alert tightened to
  `success==0` or timestamp `>60s` for `2m`.
- `observability/prometheus/rules/aihost.rules.yml` is rendered directly from
  `roles/observability/templates/vmalert-recording-rules.yml.j2` via
  `observability/tools/render_rules.py`; drift test `--check` plus promtool drift check.

### Deployment output

- Monitoring role deployment:
  - `ai-5820-01`: `ok=17 changed=3 failed=0`
  - `ai-ms-s1-max-01`: `ok=17 changed=3 failed=0`
  - `grafana`: `ok=11 changed=0 failed=0`
- Rules + Alloy deployment on `grafana`: `ok=12 changed=10 failed=0` (final reload)
- Gateway release deployment after pinning `b565d4ae7411e36957dddbff262a0332864726798838623cee418cd9607bb468`:
  - `ai-5820-01`: `ok=99 changed=16 failed=0`
  - `ai-ms-s1-max-01`: `ok=97 changed=16 failed=0`
  - Both strict health HTTP 200, `ready=true`, release
    `...-sha256-b565d4ae...`, workers 3/1.

### Verification

- `up`: **10/10 targets = 1** (aihost x2, aihost_gateway x2, alloy, integrations/unix,
  loki, tempo, victoriametrics, vmalert).
- Metric-family overlap across `job=aihost` and `job=aihost_gateway` excluding `up`: **[]**
  (zero duplicate scraped families).
- Gateway bridge freshness: T5820 ~5s, MS-S1 ~13s (thresholds 60s); host/GPU freshness
  ~51s/53s (thresholds 180s).
- VRAM ratio after split: T5820 GPU0 `0.6023`, GPU1 `0.8950`; MS-S1 GPU0 `0.6213`.
- VictoriaMetrics: `totalSeries=16077`, `totalLabelValuePairs=82973`, active query series
  `count({__name__!=""})=14323`; storage remains modest (~400MB class).
- vmalert groups remain `13/36/1/24`, all health `ok`; live rules SHA-256
  `b769238a...61c4` equals repository
  `observability/prometheus/rules/aihost.rules.yml` SHA-256.
- Active vmalert/Alertmanager alert state at final check (`20:24:17Z`):
  - `AihostGpuMemoryPressureWarning` firing for `ai-5820-01` GPU 1 at ratio `0.8950`
    (the threshold at that time was 0.80; the current rules use 0.92 warning / 0.96 critical) — expected real condition exposed by the P0 exporter fix.
  - No other firing alerts; no vmalert syntax/evaluation errors; `AihostGpuIdlePowerHigh`
    pending state cleared after power returned below threshold at the final check.
- Tests after final changes:
  - `tests/test_monitoring_textfile_metrics.py`,
    `tests/test_observability_as_code.py`,
    `tests/test_observability_contract.py`,
    `tests/test_orchestrator_observability.py`,
    `tests/test_aiops.py`,
    `tests/test_operations_contract.py`: **210 passed**.
  - `promtool check rules`: **74 rules SUCCESS**; `promtool test rules`: **SUCCESS**.
  - Simulated canary failure: firing `AIHostSyntheticCanaryFailed` and success=0 heartbeat;
    stale canary promtool case fires `AihostSyntheticCanaryStale` after 20m threshold.

## Operational State

- Production gateways healthy: T5820 3 workers, MS-S1 1 worker, both `ready=true`.
- Observability services on `10.0.8.2` active: Alertmanager, vmalert, Alloy, VictoriaMetrics,
  Grafana, Loki, Tempo, `aihost-outages.timer`, `aihost-observability-vmalert.service`.
- Manual deployment leases cleared on both inference hosts; scheduled reconciliation
  services inactive at final check.
- Pre-existing unrelated dirty working-tree files (`docs/observability.md`,
  `vllm-top/src/fleet/console.rs`, untracked plans/reports/locks) were not touched.

## Dashboard Audit & Deployment (2026-12-17)

- Audited all four provisioned dashboards against the live VictoriaMetrics catalog and
  `aihost.rules.yml`; fixed stale overview worker units (`aihost-llama-gpu0.service`,
  `aihost-strata-worker.service`), duplicate panel IDs, missing descriptions/units, and
  split-scrape queries lacking `job` labels.
- Added dashboard variables: `DS_PROMETHEUS` on all; `instance` on overview/host/inference;
  `worker` and `model` on inference only. Added drilldown defaults and GPU memory warning
  92% / critical 96% markers in both overview and host VRAM ratio panels.
- Inference additions: engine stalled duration, inter-token latency mean/p50/p95/jitter,
  wall-clock prompt throughput, response cache hit ratio, clarified route-reason panel,
  KV cache 80%/90% markers, circuit breaker value mappings, and inflight failover/clamp
  rate. Host additions: idle-vs-active GPU power split and scoped GTT/Loom pool utilization.
  Stack health additions: synthetic canary success/age, dead-man health/check age,
  Alertmanager active/suppressed stats, and Alertmanager-state/canary-freshness histories.
- Added `alertmanager` to the Alloy self-scrape targets and published
  `aihost_deadman_healthy` / `aihost_deadman_last_check_timestamp_seconds` from
  `notify-outages.py` through VictoriaMetrics import.
- Scoped deployment `ansible-playbook -i inventory/production/hosts.yml playbooks/gateway_telemetry.yml --limit grafana --tags aiops,alloy,dashboards`:
  `ok=25 changed=10 failed=0`; deployed dashboard files match repository templates.
- Verification `20:53Z`: observability services active; `alertmanager` target `up=1`;
  `aihost_deadman_healthy=1` with age ~24s; Grafana API returned all four dashboards deployed in that wave (the suite now has six) and
  `/api/ds/query` through VictoriaMetrics returns live values for deadman, Alertmanager,
  canary, GPU VRAM ratio, engine stalled, and ITL p95 queries.
- Targeted tests: `tests/test_gateway_ops.py::test_dashboard_and_expiry` plus
  `tests/test_observability_as_code.py` — **31 passed**. `promtool` rule/config tests pass.
- Note: one pre-existing warning `AihostGatewayMetricsScrapeFailed` on `ai-ms-s1-max-01`
  remains active because that host's `gateway.prom` lacks the last-success timestamp metric;
  the dashboard and Alertmanager correctly report it as active.
