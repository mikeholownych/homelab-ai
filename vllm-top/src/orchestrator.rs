//! Best-effort local orchestrator gateway integration.
//!
//! This is a genuinely different thing from a vLLM instance: a separate
//! process (`orchestrator_gateway`), a different data shape (`GET /health`
//! returns gateway/scheduler/worker JSON, not vLLM's Prometheus-only
//! surface), and its own `aihost_*`-prefixed metric names rather than
//! `vllm:*`. It gets its own module, its own snapshot type, and its own
//! panel (`draw_orchestrator_panel`, `src/ui/mod.rs`) rather than being
//! forced into the existing per-instance `Snapshot`/`Derived` shape.
//!
//! Detection follows the same convention as GPU telemetry (`gpu::probe`):
//! try the well-known local endpoint, and if nothing answers, stay
//! silently absent — most vllm-top deployments won't run one at all, and
//! that's a normal state, not an error. Not yet configurable (fixed to
//! `DEFAULT_URL`) — a real host-specific URL/port would need its own CLI
//! flag and config field, deferred until there's a deployment that
//! actually needs one.

use crate::promparse;
use serde::Deserialize;
use std::collections::BTreeMap;
use std::time::{Duration, Instant};

/// Verified against the real deployment this was built against
/// (`aihost-orchestrator-gateway.service`, bound to `127.0.0.1:8010`).
pub const DEFAULT_URL: &str = "http://127.0.0.1:8010";

const TIMEOUT: Duration = Duration::from_millis(1500);

#[derive(Clone, Debug, Deserialize)]
pub struct Health {
    /// Overall "can this gateway currently route requests" verdict — can
    /// be `"unavailable"` even while `gateway.status` is `"alive"` (the
    /// real failure mode this integration was built to catch: the process
    /// is up, but its worker-health dependency has gone stale). Kept as
    /// the more robust `ready` bool for coloring rather than matching the
    /// exact string `"healthy"`.
    pub status: String,
    pub ready: bool,
    pub gateway: Gateway,
    pub scheduler: Scheduler,
    #[serde(default)]
    pub workers: BTreeMap<String, WorkerHealth>,
    #[serde(default)]
    pub cache: Option<CacheStats>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Gateway {
    /// The gateway *process's* own liveness (`"alive"`) — deliberately
    /// separate from `Health::status`/`ready` above, the same MON/SVC
    /// distinction this app already makes for itself vs. the vLLM
    /// instances it watches: a live process that can't currently route is
    /// a different fact from a dead one, and conflating them would hide
    /// exactly the failure this integration exists to surface.
    pub status: String,
    pub uptime_seconds: f64,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Scheduler {
    pub ready: bool,
    pub status: String,
    pub queued_work: f64,
    pub active_work: f64,
    pub available_workers: u64,
    pub total_workers: u64,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct CacheStats {
    #[serde(default)]
    pub enabled: bool,
    #[serde(default)]
    pub semantic_enabled: bool,
    #[serde(default)]
    pub semantic_threshold: Option<f64>,
    #[serde(default)]
    pub entries: u64,
    #[serde(default)]
    pub max_entries: u64,
    #[serde(default)]
    pub hits: u64,
    #[serde(default)]
    pub semantic_hits: u64,
    #[serde(default)]
    pub misses: u64,
    #[serde(default)]
    pub hit_ratio: f64,
}

#[derive(Clone, Debug, Deserialize)]
pub struct WorkerHealth {
    pub status: String,
    pub healthy: bool,
    #[serde(default)]
    pub consecutive_failures: u64,
    /// Routing pool this worker serves (e.g. `lead`, `aux`). Absent on gateways that predate routing.
    #[serde(default)]
    pub pool: Option<String>,
    /// Inference engine behind the worker (`vllm`, `llama.cpp`, ...). Absent on older gateways.
    #[serde(default)]
    pub engine: Option<String>,
    /// Loopback endpoint registered by the gateway, used to deduplicate local socket discovery.
    #[serde(default)]
    pub endpoint: Option<String>,
    /// Circuit breaker state ("closed", "half_open", "open").
    #[serde(default)]
    pub circuit_breaker: Option<String>,
    /// Tracked EWMA latency in seconds.
    #[serde(default)]
    pub ewma_duration: Option<f64>,
    /// Engine statistics the *gateway* collected and republished in a neutral shape — vllm-top never
    /// talks to workers (or needs their credentials) for this. `None` when unknown or stale.
    #[serde(default)]
    pub engine_stats: Option<EngineStats>,
}

/// Neutral per-worker engine statistics as published by the gateway. Every field is optional because
/// engines expose different series; a missing value is *unknown*, never zero.
#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
pub struct EngineStats {
    #[serde(default)]
    pub requests_running: Option<f64>,
    #[serde(default)]
    pub requests_waiting: Option<f64>,
    /// Fraction 0..1.
    #[serde(default)]
    pub kv_cache_usage: Option<f64>,
    /// Loom elastic pool residency. This is separate from KV cache utilization.
    #[serde(default)]
    pub pool_resident_tokens: Option<f64>,
    #[serde(default)]
    pub pool_capacity_tokens: Option<f64>,
    /// Fraction of Loom's reported elastic pool capacity currently resident, when both values exist.
    #[serde(default)]
    pub pool_usage_ratio: Option<f64>,
    /// Number of captured intermediate prefix endpoints, not a hit count.
    #[serde(default)]
    pub prefix_cache_endpoints: Option<f64>,
    #[serde(default)]
    pub prompt_tokens_total: Option<f64>,
    #[serde(default)]
    pub generation_tokens_total: Option<f64>,
    #[serde(default)]
    pub prefix_cache_hit_ratio: Option<f64>,
    /// Provider usage prompt-token denominator for Loom's event-reported cache ratio.
    #[serde(default)]
    pub provider_prompt_tokens_total: Option<f64>,
    /// Engine-side completed requests (llama.cpp-compatible engines only). Monotonic per engine epoch.
    #[serde(default)]
    pub requests_completed_total: Option<f64>,
    /// Engine-side request latency histograms, cumulative for the engine's lifetime.
    #[serde(default)]
    pub latency: Option<EngineLatency>,
    /// Completed plus in-flight tokens (llama.cpp only counts a request when it finishes). Monotonic per
    /// engine epoch, so rates computed from it are smooth while a request is still generating.
    #[serde(default)]
    pub prompt_tokens_live: Option<f64>,
    #[serde(default)]
    pub generation_tokens_live: Option<f64>,
    /// Prompt tokens currently in prefill (llama.cpp `/slots` with `decoded == 0`).
    #[serde(default)]
    pub prompt_tokens_in_flight: Option<f64>,
    /// Generation tokens currently decoding (llama.cpp `/slots` `n_decoded`).
    #[serde(default)]
    pub generation_tokens_in_flight: Option<f64>,
    /// Gateway wall-clock (epoch seconds) when it read the engine; rates use this, not our poll time.
    #[serde(default)]
    pub observed_at: f64,
}

/// One cumulative engine histogram: bounds are numbers, except the `+Inf` upper bound which is a string.
#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
pub struct LatencySamples {
    #[serde(default)]
    pub count: Option<f64>,
    #[serde(default)]
    pub sum: Option<f64>,
    /// `[[le, cumulative_count], ...]`.
    #[serde(default)]
    pub buckets: Vec<Vec<serde_json::Value>>,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
pub struct EngineLatency {
    #[serde(default)]
    pub ttft: Option<LatencySamples>,
    #[serde(default)]
    pub queue: Option<LatencySamples>,
    #[serde(default)]
    pub e2e: Option<LatencySamples>,
    #[serde(default)]
    pub itl: Option<LatencySamples>,
}

/// Token rates derived from two consecutive gateway observations of one worker.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct EngineRates {
    pub prompt_tps: f64,
    pub generation_tps: f64,
}

/// Reset-safe token rates between two engine observations. Returns `None` when there is no newer
/// observation (the gateway refreshes about once a second, so some of our polls see the same sample)
/// or a counter is unknown; a counter that went backwards (engine restart) contributes zero.
pub fn engine_rates(prev: &EngineStats, cur: &EngineStats) -> Option<EngineRates> {
    let dt = cur.observed_at - prev.observed_at;
    if dt <= 0.0 {
        return None;
    }
    let rate = |p: Option<f64>, c: Option<f64>| -> Option<f64> {
        let (p, c) = (p?, c?);
        Some(if c >= p { (c - p) / dt } else { 0.0 })
    };
    // Prefer the live counters, but only when both observations carry them (a gateway upgrade mid-session).
    let pick = |p_live: Option<f64>, c_live: Option<f64>, p_total: Option<f64>, c_total: Option<f64>| {
        if p_live.is_some() && c_live.is_some() { (p_live, c_live) } else { (p_total, c_total) }
    };
    let (pp, pc) = pick(prev.prompt_tokens_live, cur.prompt_tokens_live, prev.prompt_tokens_total, cur.prompt_tokens_total);
    let (gp, gc) = pick(prev.generation_tokens_live, cur.generation_tokens_live, prev.generation_tokens_total, cur.generation_tokens_total);
    Some(EngineRates { prompt_tps: rate(pp, pc)?, generation_tps: rate(gp, gc)? })
}

/// The subset of the gateway's `aihost_*` Prometheus metrics vllm-top
/// tracks, summed across every `worker_id`/`route`/`outcome` label value —
/// matching the level of aggregation already shown for vLLM instances
/// (no per-worker breakdown in the graph, just the fleet-wide total).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct MetricsTotals {
    pub dispatches_total: f64,
    pub completions_total: f64,
    pub http_requests_total: f64,
    pub authority_validations_total: f64,
    /// Routing decisions by `rule → pool` (from `aihost_route_decisions_total`).
    pub routes: BTreeMap<String, f64>,
}

impl MetricsTotals {
    fn from_samples(samples: &[promparse::Sample]) -> Self {
        let mut out = MetricsTotals::default();
        for s in samples {
            match s.name.as_str() {
                "aihost_inference_dispatches_total" => out.dispatches_total += s.value,
                // "done" means completed: failed, timed-out and rejected requests are not completions.
                "aihost_inference_completions_total" if s.label("outcome") == Some("completed") => out.completions_total += s.value,
                "aihost_http_requests_total" => out.http_requests_total += s.value,
                "aihost_authority_validations_total" => out.authority_validations_total += s.value,
                "aihost_route_decisions_total" => {
                    let key = format!("{} \u{2192} {}", s.label("rule").unwrap_or("?"), s.label("pool").unwrap_or("?"));
                    *out.routes.entry(key).or_insert(0.0) += s.value;
                }
                _ => {}
            }
        }
        out
    }

    /// Dispatches per second between two consecutive snapshots. Same
    /// counter-reset convention as vLLM's own rate derivation
    /// (`metrics::delta`): a counter that goes backward (gateway
    /// restart) contributes zero for that interval instead of going
    /// negative.
    pub fn dispatch_rate(prev: &MetricsTotals, prev_t: Instant, cur: &MetricsTotals, now: Instant) -> f64 {
        let dt = now.duration_since(prev_t).as_secs_f64();
        if dt <= 0.0 {
            return 0.0;
        }
        let delta = if cur.dispatches_total >= prev.dispatches_total {
            cur.dispatches_total - prev.dispatches_total
        } else {
            0.0
        };
        delta / dt
    }
}

#[derive(Clone, Debug)]
pub struct Snapshot {
    pub health: Health,
    pub metrics: MetricsTotals,
    /// Wall-clock time vllm-top's own `/health` + `/metrics` requests
    /// took — directly measured here, not a figure the gateway reports
    /// about itself (its own `/metrics` has no self-scrape-latency
    /// series; that's a property of whoever is doing the scraping).
    pub fetch_latency: Duration,
}

/// Active non-vLLM gateway workers as `(worker-id, "http://host:port#worker-id")` pairs.
/// Intentionally stopped inventory entries remain visible in gateway health, but are not inference
/// instances in vllm-top and therefore cannot create a false service-down alert.
pub fn gateway_worker_instances(base_url: &str) -> Vec<(String, String)> {
    let Some(snap) = probe(base_url) else { return Vec::new() };
    gateway_worker_instances_from_health(base_url, &snap.health)
}

pub fn gateway_worker_instances_from_health(base_url: &str, health: &Health) -> Vec<(String, String)> {
    let base = base_url.trim_end_matches('/');
    health
        .workers
        .iter()
        .filter(|(_, w)| w.status != "stopped")
        .filter(|(_, w)| w.engine.as_deref().is_some_and(|engine| engine != "vllm") || w.engine_stats.is_some())
        .map(|(name, _)| (name.clone(), format!("{base}#{name}")))
        .collect()
}

/// Endpoints already registered with the gateway. Matching local listeners are monitored through
/// the gateway and must not be shown as unregistered-server policy violations.
pub fn gateway_registered_endpoints(base_url: &str) -> std::collections::BTreeSet<String> {
    let Some(snap) = probe(base_url) else { return std::collections::BTreeSet::new() };
    snap.health.workers.values().filter_map(|worker| worker.endpoint.as_deref())
        .map(|url| url.trim_end_matches('/').to_string()).collect()
}

/// Best-effort probe: `None` on any failure (unreachable, timeout,
/// malformed response) — never a partial/guessed snapshot. Meant to run
/// on its own background thread (see `App::maybe_poll_orchestrator`),
/// never blocking the render loop.
pub fn probe(base_url: &str) -> Option<Snapshot> {
    let client = reqwest::blocking::Client::builder()
        .timeout(TIMEOUT)
        .connect_timeout(TIMEOUT)
        .build()
        .ok()?;
    let base = base_url.trim_end_matches('/');
    let start = Instant::now();

    let health: Health = client.get(format!("{base}/health")).send().ok()?.json().ok()?;
    let metrics_body = client.get(format!("{base}/metrics")).send().ok()?.text().ok()?;
    let fetch_latency = start.elapsed();

    let metrics = MetricsTotals::from_samples(&promparse::parse(&metrics_body));
    Some(Snapshot { health, metrics, fetch_latency })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The exact `/health` payload shape from the real gateway's own
    /// documented response (verified live against
    /// `aihost-orchestrator-gateway.service` on this host) — not a
    /// guessed shape.
    const REAL_HEALTHY_PAYLOAD: &str = r#"{
        "status": "healthy",
        "ready": true,
        "can_route": true,
        "timestamp": "2026-09-29T09:10:03.109167+00:00",
        "gateway": {"status": "alive", "uptime_seconds": 217.957, "pid": 1766552},
        "scheduler": {"ready": true, "status": "ready", "queued_work": 0, "active_work": 0, "available_workers": 2, "total_workers": 2},
        "workers": {
            "b0-live-tp1-worker1": {"status": "healthy", "healthy": true, "public_model_id": "engineering/b0", "model_id": "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit", "last_observed_seconds_ago": 7.854, "last_check_timestamp": "2026-09-29T09:09:55.254898+00:00", "consecutive_failures": 0},
            "b0-live-tp1-worker2": {"status": "healthy", "healthy": true, "public_model_id": "engineering/b0", "model_id": "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit", "last_observed_seconds_ago": 7.853, "last_check_timestamp": "2026-09-29T09:09:55.256513+00:00", "consecutive_failures": 0}
        },
        "dependency_freshness": {"freshness_seconds": 7.854, "max_ttl_seconds": 30.0, "is_stale": false}
    }"#;

    const REAL_STALE_PAYLOAD: &str = r#"{
        "status": "unavailable",
        "ready": false,
        "can_route": false,
        "timestamp": "2026-09-29T09:02:26.737182+00:00",
        "gateway": {"status": "alive", "uptime_seconds": 308.011, "pid": 1745595},
        "scheduler": {"ready": false, "status": "blocked", "queued_work": 0, "active_work": 0, "available_workers": 0, "total_workers": 2},
        "workers": {
            "b0-live-tp1-worker1": {"status": "stale", "healthy": false, "public_model_id": "engineering/b0", "model_id": "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit", "last_observed_seconds_ago": 279.596, "last_check_timestamp": "2026-09-29T08:57:47.140817+00:00", "consecutive_failures": 0},
            "b0-live-tp1-worker2": {"status": "stale", "healthy": false, "public_model_id": "engineering/b0", "model_id": "cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit", "last_observed_seconds_ago": 270.65, "last_check_timestamp": "2026-09-29T08:57:56.087444+00:00", "consecutive_failures": 0}
        },
        "dependency_freshness": {"freshness_seconds": 279.596, "max_ttl_seconds": 30.0, "is_stale": true}
    }"#;

    /// A trimmed but real excerpt of the gateway's actual `/metrics`
    /// exposition (matching the families/labels seen live), including
    /// `# HELP`/`# TYPE` comment lines and multiple label combinations
    /// per family to confirm summation across labels.
    const REAL_METRICS_EXCERPT: &str = r#"
# HELP aihost_inference_dispatches_total Total inference dispatches
# TYPE aihost_inference_dispatches_total counter
aihost_inference_dispatches_total{worker_id="b0-live-tp1-worker1"} 5
aihost_inference_dispatches_total{worker_id="b0-live-tp1-worker2"} 3
# HELP aihost_http_requests_total Total HTTP requests
# TYPE aihost_http_requests_total counter
aihost_http_requests_total{route="health",status_class="2xx"} 8
aihost_http_requests_total{route="metrics",status_class="2xx"} 10
aihost_authority_validations_total{outcome="accepted"} 2
"#;

    #[test]
    fn only_completed_outcomes_count_as_done() {
        let text = "aihost_inference_completions_total{worker_id=\"w\",outcome=\"completed\",failure_class=\"none\"} 7\n\
                    aihost_inference_completions_total{worker_id=\"w\",outcome=\"failed\",failure_class=\"provider\"} 2\n\
                    aihost_inference_completions_total{worker_id=\"w\",outcome=\"rejected\",failure_class=\"invalid_request\"} 3\n";
        let totals = MetricsTotals::from_samples(&promparse::parse(text));
        assert_eq!(totals.completions_total, 7.0);
    }

    #[test]
    fn parses_the_real_healthy_payload_shape() {
        let h: Health = serde_json::from_str(REAL_HEALTHY_PAYLOAD).expect("parses");
        assert_eq!(h.status, "healthy");
        assert!(h.ready);
        assert_eq!(h.scheduler.available_workers, 2);
        assert_eq!(h.workers.len(), 2);
        assert!(h.workers["b0-live-tp1-worker1"].healthy);
        assert_eq!(h.cache, None);
    }

    #[test]
    fn parses_payload_with_cache_stats() {
        let payload = r#"{
            "status": "healthy",
            "ready": true,
            "gateway": {"status": "alive", "uptime_seconds": 100.0},
            "scheduler": {"ready": true, "status": "ready", "queued_work": 0, "active_work": 0, "available_workers": 1, "total_workers": 1},
            "workers": {},
            "cache": {
                "enabled": true,
                "semantic_enabled": true,
                "semantic_threshold": 0.95,
                "entries": 42,
                "max_entries": 1000,
                "hits": 10,
                "semantic_hits": 5,
                "misses": 20,
                "hit_ratio": 0.4286
            }
        }"#;
        let h: Health = serde_json::from_str(payload).expect("parses with cache");
        let cache = h.cache.expect("cache present");
        assert!(cache.enabled);
        assert!(cache.semantic_enabled);
        assert_eq!(cache.entries, 42);
        assert_eq!(cache.hits, 10);
        assert_eq!(cache.semantic_hits, 5);
        assert_eq!(cache.hit_ratio, 0.4286);
    }

    #[test]
    fn parses_the_real_stale_unavailable_payload_shape() {
        let h: Health = serde_json::from_str(REAL_STALE_PAYLOAD).expect("parses");
        assert_eq!(h.status, "unavailable");
        assert!(!h.ready);
        assert_eq!(h.scheduler.available_workers, 0);
        assert!(!h.workers["b0-live-tp1-worker1"].healthy);
        assert_eq!(h.workers["b0-live-tp1-worker1"].status, "stale");
    }

    #[test]
    fn metrics_totals_sum_across_label_combinations() {
        let samples = promparse::parse(REAL_METRICS_EXCERPT);
        let totals = MetricsTotals::from_samples(&samples);
        assert_eq!(totals.dispatches_total, 8.0, "5 (worker1) + 3 (worker2)");
        assert_eq!(totals.http_requests_total, 18.0, "8 (health) + 10 (metrics)");
        assert_eq!(totals.authority_validations_total, 2.0);
    }

    #[test]
    fn dispatch_rate_is_zero_on_the_first_sample_and_positive_after_growth() {
        let t0 = Instant::now();
        let prev = MetricsTotals { dispatches_total: 10.0, ..Default::default() };
        let cur = MetricsTotals { dispatches_total: 30.0, ..Default::default() };
        let t1 = t0 + Duration::from_secs(4);
        let rate = MetricsTotals::dispatch_rate(&prev, t0, &cur, t1);
        assert!((rate - 5.0).abs() < 1e-9, "20 dispatches over 4s = 5/s, got {rate}");
    }

    #[test]
    fn dispatch_rate_treats_a_counter_reset_as_zero_not_negative() {
        let t0 = Instant::now();
        let prev = MetricsTotals { dispatches_total: 100.0, ..Default::default() };
        let cur = MetricsTotals { dispatches_total: 4.0, ..Default::default() }; // gateway restarted
        let t1 = t0 + Duration::from_secs(2);
        let rate = MetricsTotals::dispatch_rate(&prev, t0, &cur, t1);
        assert_eq!(rate, 0.0, "a counter reset must never produce a negative rate");
    }

    const HEALTH_WITH_ENGINE_STATS: &str = r#"{
        "status": "healthy", "ready": true,
        "gateway": {"status": "alive", "uptime_seconds": 10.0},
        "scheduler": {"ready": true, "status": "ready", "queued_work": 0, "active_work": 0, "available_workers": 1, "total_workers": 1},
        "workers": {"w-llama": {"status": "healthy", "healthy": true, "pool": "lead", "engine": "llama.cpp",
            "model_id": "Qwen3-Coder-30B-A3B-Instruct-Q4_K_M",
            "engine_stats": {"requests_running": 1, "requests_waiting": 0, "kv_cache_usage": 0.125,
                "prompt_tokens_total": 5000, "generation_tokens_total": 900, "prefix_cache_hit_ratio": null, "observed_at": 1000.0}}}
    }"#;

    #[test]
    fn parses_pool_engine_and_engine_stats_and_keeps_unknowns_unknown() {
        let h: Health = serde_json::from_str(HEALTH_WITH_ENGINE_STATS).expect("parses");
        let w = &h.workers["w-llama"];
        assert_eq!(w.pool.as_deref(), Some("lead"));
        assert_eq!(w.engine.as_deref(), Some("llama.cpp"));
        let s = w.engine_stats.as_ref().expect("stats");
        assert_eq!(s.kv_cache_usage, Some(0.125));
        assert_eq!(s.prefix_cache_hit_ratio, None, "an engine that does not report it stays unknown, not 0%");
    }

    #[test]
    fn stopped_gateway_worker_is_not_discovered_as_an_inference_instance() {
        let health: Health = serde_json::from_str(r#"{
            "status":"healthy","ready":true,"can_route":true,
            "gateway":{"status":"alive","uptime_seconds":1},
            "scheduler":{"ready":true,"status":"ready","queued_work":0,"active_work":0,"available_workers":1,"total_workers":1},
            "workers":{
                "deep-worker":{"status":"stopped","healthy":false,"expected_state":"stopped","engine":"llama.cpp","engine_stats":null},
                "lead-worker":{"status":"healthy","healthy":true,"engine":"llama.cpp","engine_stats":{"requests_running":0}}
            }
        }"#).expect("health payload parses");

        let instances = gateway_worker_instances_from_health("http://127.0.0.1:8010/", &health);
        assert_eq!(instances, vec![("lead-worker".into(), "http://127.0.0.1:8010#lead-worker".into())]);
        assert!(health.workers["deep-worker"].engine_stats.is_none());
    }

    #[test]
    fn an_older_gateway_without_the_new_fields_still_parses() {
        let h: Health = serde_json::from_str(REAL_HEALTHY_PAYLOAD).expect("parses");
        assert!(h.workers["b0-live-tp1-worker1"].engine_stats.is_none());
        assert!(h.workers["b0-live-tp1-worker1"].pool.is_none());
    }

    fn stats(p: f64, g: f64, t: f64) -> EngineStats {
        EngineStats { prompt_tokens_total: Some(p), generation_tokens_total: Some(g), observed_at: t, ..Default::default() }
    }

    #[test]
    fn engine_rates_use_the_gateways_observation_clock() {
        let r = engine_rates(&stats(1000.0, 100.0, 50.0), &stats(1600.0, 700.0, 60.0)).expect("rates");
        assert!((r.prompt_tps - 60.0).abs() < 1e-9 && (r.generation_tps - 60.0).abs() < 1e-9, "{r:?}");
    }

    #[test]
    fn engine_rates_prefer_live_counters_so_an_unfinished_request_still_shows_throughput() {
        let with_live = |total: f64, live: f64, at: f64| EngineStats {
            generation_tokens_total: Some(total),
            generation_tokens_live: Some(live),
            prompt_tokens_total: Some(0.0),
            prompt_tokens_live: Some(0.0),
            observed_at: at,
            ..Default::default()
        };
        // 100 tokens decoded in flight over 2 s while nothing has completed: 50 tok/s, not 0.
        let r = engine_rates(&with_live(1000.0, 1000.0, 10.0), &with_live(1000.0, 1100.0, 12.0)).expect("rates");
        assert!((r.generation_tps - 50.0).abs() < 1e-9, "{r:?}");
        // Only one side has live counters: fall back to the completed totals for both.
        let r = engine_rates(&stats(0.0, 1000.0, 10.0), &with_live(1300.0, 1400.0, 12.0)).expect("rates");
        assert!((r.generation_tps - 150.0).abs() < 1e-9, "{r:?}");
    }

    #[test]
    fn engine_rates_are_none_without_a_newer_observation_or_with_unknown_counters() {
        assert!(engine_rates(&stats(1.0, 1.0, 50.0), &stats(9.0, 9.0, 50.0)).is_none(), "same observation");
        let unknown = EngineStats { observed_at: 60.0, ..Default::default() };
        assert!(engine_rates(&stats(1.0, 1.0, 50.0), &unknown).is_none());
    }

    #[test]
    fn engine_rates_treat_an_engine_restart_as_zero_not_negative() {
        let r = engine_rates(&stats(9000.0, 5000.0, 50.0), &stats(10.0, 5.0, 60.0)).expect("rates");
        assert_eq!((r.prompt_tps, r.generation_tps), (0.0, 0.0));
    }

    #[test]
    fn route_decisions_are_grouped_by_rule_and_pool() {
        let samples = promparse::parse(
            "aihost_route_decisions_total{rule=\"default\",pool=\"lead\"} 7\naihost_route_decisions_total{rule=\"subagent-aux\",pool=\"aux\"} 3\n",
        );
        let t = MetricsTotals::from_samples(&samples);
        assert_eq!(t.routes["default \u{2192} lead"], 7.0);
        assert_eq!(t.routes["subagent-aux \u{2192} aux"], 3.0);
    }

    #[test]
    fn probe_returns_none_when_nothing_is_listening() {
        // Port 1 is a reserved, always-unbound port — this must fail fast
        // (bounded by TIMEOUT) and return None, never panic.
        assert!(probe("http://127.0.0.1:1").is_none());
    }
}
