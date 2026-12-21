# Dynamic Discovery Audit — vllm-top 1.4.0

Pre-refactor inventory of hardcoded values and static assumptions (v1.3.0 source and the
stale standalone repository at `/home/mike/Projects/vllm-top`, which was still at 0.8.0 and
lacked the fleet modules). Everything below is fixed in 1.4.0.

| File | Hardcoded value / static assumption found | Resolution |
| --- | --- | --- |
| `src/fleet.rs` | Static per-host worker lists (`b0-live-ornith15-gpu0`, `b0-live-strata-deep-worker`, `ms-s1-hrx-loom-qwen4`), fixed GPU indices `0`/`1`, fixed two-host/four-part poll arrays, `for n in 0..(2-i)` GPU count, hardcoded device names, worker-id-specific KV/slot branches, hardcoded `slots=2`/`ctx=65536`, hardcoded peer worker/model fallbacks. | Workers are enumerated from `/health` each poll and remote peer mirrors skipped generically by endpoint locality. Metadata/capacity/GPU labels flow from gateway payload + `/metrics`; GPU rows iterate whatever the probe returns; host count is dynamic. |
| `src/fleet_config.rs` | `FleetWorker`/`workers` list, `gpu_kind` (`intel-slots`/`amd`), built-in `default_fleet()` with hardcoded hostnames, private IPs, worker IDs/names/GPUs. | Endpoint-only `FleetHost`; `#[serde(deny_unknown_fields)]` rejects `workers`, `gpus`, `gpu_kind`; no built-in host/worker defaults. |
| `src/fleet_gpu.py` | Hardcoded worker credential path `/etc/local-ai/llama/ornith15-gpu0/worker-api-key`, loopback port `8002` `/slots`, port `18080` Loom cap probe, fixed Intel indices `(0, 1)`, hardcoded device strings, fixed B65 32 GiB constant. | Auto-detects Intel via `xpu-smi discovery -j` + PCI resource size + sysfs idle/temp limits, or AMD/APU via DRM GTT/VRAM/hwmon discovery; outputs normalized rows for every discovered GPU. No worker credentials, engine endpoints or fixed indices. |
| `src/fleet/telemetry.rs` | `peer_prefix_metrics` filtered to hardcoded model `engineering/qwen4-loom` and worker `ms-s1-hrx-loom-qwen4-peer`; `REASONS` fixed category list is protocol-level routing reason grouping. | Removed engine/worker-specific fallback; added generic `worker_gpu_labels` parsed from `aihost_worker_info`. |
| `src/fleet/console.rs` | Hardcoded worker-ID allowlist in failure trail rendering; hardcoded model title `engineering/auto`; Loom cap UI; fixed slot fallback text. | Worker IDs are accepted only if syntactically safe; route title is generic; dynamic slot/capacity capacity rendering; Loom cap UI removed. |
| `src/fleet/console/dashboard.rs` | Hardcoded `engineering/auto` title, `Loom pool`, `Loom cap` labels and cap warning logic. | Generic gateway/pool/memory labels; capacity meters derive from gateway/GPU payloads only. |
| `src/fleet/frames.rs` | `[Window; 2]` fixed two-host poll windows. | `Vec<Window>` sized from configured host count. |
| `fleet.example.toml` | Hardcoded private IPs/hostnames, worker IDs/names, GPU indices, `gpu_kind`, `[[hosts.workers]]` blocks. | Endpoint-only example (`gateway-a.example`, `gateway-b.example`) with only name/address/CA/token placeholders. |
| `src/cli.rs` | `--cluster` conflicted with `--config`, preventing endpoint configs; help text implied fixed fleet. | `--cluster --config FILE` supported; help is fleet-generic. |
| `src/orchestrator.rs`, `src/discover.rs`, `src/source.rs`, `src/app.rs`, `src/ui/mod.rs`, `src/main.rs` | Test fixtures/examples used production worker IDs, model names, aliases and device names. | Replaced with generic `worker-a`/`worker-b`/`worker-c`, `model-x`, `engineering/test`; protocol metric names (`vllm:*`, engine exposition families) remain as parser inputs, not worker/model assumptions. |
| `tests/fixtures/**`, `tests/test_vllm_top.py` | Hardcoded worker IDs, model names, MiniCPM/Qwen/Ornith expectations, hardcoded GPU `slots` probe test, fixed two-host config assumptions. | Generic fixtures; tests verify dynamic add/remove discovery from live `/health`, peer-mirror exclusion, endpoint-only config rejection, dynamic capacity/GPU assignment and auto-detected GPU probing. |
| `README.md` | Hardcoded private IPs, hardware constants, static worker/host claims, Loom cap and slot-credential documentation. | Documented endpoint-only config, live gateway discovery and hardware-agnostic GPU probes. |

## Authoritative gateway payload used by `vllm-top`

- `GET /health?strict=true` (monitoring/operator scope): `workers` map keyed by `worker_id`, each with `status`, `healthy`, `pool`, `engine`, `model_id`, `public_model_id`, `endpoint`, `drain`, `capacity` (`ctx_per_slot`, `slots_total`, `concurrency_limit`), optional `hardware_class`, `valid_until`, `engine_stats`, `circuit_breaker`.
- `GET /metrics` (monitoring/operator scope): `aihost_worker_info{worker_id,pool,engine,model,gpu}` supplies live `gpu_assignment`; `aihost_*` latency/routing families supply TTFT/ITL/route counters.
- `GET /v1/models` (workload/monitoring scope): serving mapping `worker_id`, `pool`, `model_id`, `engine`, `artifact_digest`; confirmed consistent with `/health`.
- `GET /aiops/incidents` (monitoring/operator scope): active/resolved incident state for the AIOps banner.
- `GET /admin/workers` (admin scope): same worker detail plus endpoint/capabilities; not required for discovery because `/health` + `/metrics` cover dynamic worker/GPU metadata. `hardware_class` and `gpu_assignment` are passed through if the gateway payload includes them; current gateway `/health` omits them, so the monitor uses `/metrics` for GPU labels and treats `hardware_class` as optional metadata.
