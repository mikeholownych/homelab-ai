use crate::config::SourceKind;
use crate::orchestrator::{EngineLatency, LatencySamples};
use crate::promparse::{self, Sample};
use anyhow::{bail, Context, Result};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

/// A place samples can be pulled from.
pub trait MetricsSource: Send + Sync {
    fn fetch(&self) -> Result<Vec<Sample>>;
}

pub fn build(kind: SourceKind, url: &str, api_key: Option<&str>) -> Result<Arc<dyn MetricsSource>> {
    crate::config::check_url(kind, url)?;
    let client = client()?;
    let api_key = api_key.map(|s| s.to_string());
    Ok(match kind {
        SourceKind::Direct => Arc::new(DirectSource {
            url: url.to_string(),
            client,
            api_key,
            cached_model: Mutex::new(None),
            slots_supported: AtomicBool::new(true),
        }),
        SourceKind::Limited => Arc::new(LimitedSource { url: url.to_string(), client }),
        SourceKind::Ollama => Arc::new(OllamaSource { url: url.to_string(), client }),
        SourceKind::Gateway => {
            let (base, worker) = url.split_once('#').unwrap_or((url, ""));
            Arc::new(GatewaySource { base: base.to_string(), worker: worker.to_string(), client })
        }
        SourceKind::Prometheus => Arc::new(PrometheusSource {
            url: url.to_string(),
            client,
            api_key,
        }),
    })
}

/// A discovered OpenAI-compatible server without a recognized metrics schema.
/// Poll only its model-list endpoint and report liveness with all metrics absent.
struct LimitedSource {
    url: String,
    client: reqwest::blocking::Client,
}

impl MetricsSource for LimitedSource {
    fn fetch(&self) -> Result<Vec<Sample>> {
        let endpoint = format!("{}/v1/models", self.url.trim_end_matches('/'));
        let response = self.client.get(&endpoint).send().with_context(|| format!("GET {endpoint}"))?;
        if response.status().is_success() || response.status().as_u16() == 401 || response.status().as_u16() == 403 {
            return Ok(Vec::new());
        }
        response.error_for_status().with_context(|| format!("GET {endpoint}"))?;
        Ok(Vec::new())
    }
}

/// An Ollama server. `/api/ps` is the only live state it publishes: which models are loaded and
/// how much of each sits in GPU memory. There are no request or token counters, so every rate stays
/// absent (`n/a`), never zero.
struct OllamaSource {
    url: String,
    client: reqwest::blocking::Client,
}

impl MetricsSource for OllamaSource {
    fn fetch(&self) -> Result<Vec<Sample>> {
        let endpoint = format!("{}/api/ps", self.url.trim_end_matches('/'));
        let body: serde_json::Value = self
            .client
            .get(&endpoint)
            .send()
            .and_then(|r| r.error_for_status())
            .with_context(|| format!("GET {endpoint}"))?
            .json()
            .with_context(|| format!("decode {endpoint}"))?;
        Ok(samples_from_ollama_ps(&body))
    }
}

pub fn samples_from_ollama_ps(body: &serde_json::Value) -> Vec<Sample> {
    let mut out = Vec::new();
    for model in body.get("models").and_then(serde_json::Value::as_array).into_iter().flatten() {
        let Some(name) = model.get("name").or_else(|| model.get("model")).and_then(serde_json::Value::as_str) else {
            continue;
        };
        let labels = std::collections::BTreeMap::from([("model_name".to_string(), name.to_string())]);
        out.push(Sample { name: "ollama:model_loaded".into(), labels: labels.clone(), value: 1.0 });
        for (field, series) in [("size", "ollama:model_size_bytes"), ("size_vram", "ollama:model_vram_bytes")] {
            if let Some(value) = model.get(field).and_then(serde_json::Value::as_f64) {
                out.push(Sample { name: series.into(), labels: labels.clone(), value });
            }
        }
    }
    out
}

/// One-time, best-effort metadata for a Direct-kind instance: vLLM's own
/// reported version (`/version`, unauthenticated on every vLLM deployment
/// observed) and the served model's configured context length
/// (`/v1/models`, which — like every `/v1` endpoint — needs a credential
/// when the server requires one). Never retried on a poll cadence; called
/// once at startup. Both fields are `None` on any failure, missing
/// credential, or unexpected response shape — never guessed.
pub fn probe_direct_info(url: &str, api_key: Option<&str>) -> (Option<String>, Option<u64>) {
    let Ok(client) = reqwest::blocking::Client::builder()
        .timeout(Duration::from_millis(1500))
        .connect_timeout(Duration::from_millis(1500))
        .build()
    else {
        return (None, None);
    };
    let base = url.trim_end_matches('/');

    #[derive(serde::Deserialize)]
    struct VersionResponse {
        version: String,
    }
    let version = client
        .get(format!("{base}/version"))
        .send()
        .ok()
        .filter(|r| r.status().is_success())
        .and_then(|r| r.json::<VersionResponse>().ok())
        .map(|v| v.version);

    #[derive(serde::Deserialize)]
    struct ModelsResponse {
        data: Vec<ModelInfo>,
    }
    #[derive(serde::Deserialize)]
    struct ModelInfo {
        #[serde(default)]
        max_model_len: Option<u64>,
    }
    let mut req = client.get(format!("{base}/v1/models"));
    if let Some(key) = api_key {
        req = req.bearer_auth(key);
    }
    let max_model_len = req
        .send()
        .ok()
        .filter(|r| r.status().is_success())
        .and_then(|r| r.json::<ModelsResponse>().ok())
        .and_then(|m| m.data.first().and_then(|d| d.max_model_len));

    (version, max_model_len)
}

fn client() -> Result<reqwest::blocking::Client> {
    Ok(reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(5))
        .connect_timeout(Duration::from_secs(3))
        .user_agent(concat!("vllm-top/", env!("CARGO_PKG_VERSION")))
        .build()?)
}

/// Scrapes a server's own Prometheus-format `/metrics` endpoint. Native `vllm:*`
/// series pass through unchanged; `llamacpp:*` (llama.cpp / Halogen) series are
/// mapped onto the same `vllm:*` vocabulary the rest of the app reads, enriched
/// with `/slots` (when exposed) and `/v1/models` (cached once).
pub struct DirectSource {
    url: String,
    client: reqwest::blocking::Client,
    api_key: Option<String>,
    cached_model: Mutex<Option<Option<String>>>,
    slots_supported: AtomicBool,
}

impl DirectSource {
    fn model_name(&self) -> Option<String> {
        let mut guard = self.cached_model.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(cached) = guard.as_ref() {
            return cached.clone();
        }
        let endpoint = format!("{}/v1/models", self.url.trim_end_matches('/'));
        let mut req = self.client.get(&endpoint);
        if let Some(key) = &self.api_key {
            req = req.bearer_auth(key);
        }
        let found = req
            .send()
            .ok()
            .filter(|r| r.status().is_success())
            .and_then(|r| r.json::<serde_json::Value>().ok())
            .and_then(|v| {
                v.get("data")
                    .and_then(serde_json::Value::as_array)
                    .and_then(|arr| arr.first())
                    .and_then(|m| m.get("id"))
                    .and_then(serde_json::Value::as_str)
                    .map(str::to_string)
            });
        *guard = Some(found.clone());
        found
    }

    fn fetch_slots(&self) -> Option<serde_json::Value> {
        if !self.slots_supported.load(Ordering::Relaxed) {
            return None;
        }
        let endpoint = format!("{}/slots", self.url.trim_end_matches('/'));
        let mut req = self.client.get(&endpoint);
        if let Some(key) = &self.api_key {
            req = req.bearer_auth(key);
        }
        let resp = req.send().ok()?;
        let code = resp.status().as_u16();
        if matches!(code, 404 | 405 | 501) {
            self.slots_supported.store(false, Ordering::Relaxed);
            return None;
        }
        if !resp.status().is_success() {
            return None;
        }
        resp.json().ok()
    }
}

impl MetricsSource for DirectSource {
    fn fetch(&self) -> Result<Vec<Sample>> {
        let endpoint = format!("{}/metrics", self.url.trim_end_matches('/'));
        let mut req = self.client.get(&endpoint);
        if let Some(key) = &self.api_key {
            req = req.bearer_auth(key);
        }
        let resp = req
            .send()
            .with_context(|| format!("GET {endpoint}"))?
            .error_for_status()
            .with_context(|| format!("GET {endpoint}"))?;
        let body = resp.text().context("reading /metrics body")?;
        let samples = promparse::parse(&body);
        if !samples.iter().any(|s| s.name.starts_with("vllm:"))
            && samples.iter().any(|s| s.name.starts_with("llamacpp:"))
        {
            let model = self.model_name();
            let slots = self.fetch_slots();
            return Ok(normalize_llamacpp_samples(&samples, model.as_deref(), slots.as_ref()));
        }
        if samples.iter().any(|s| s.name.starts_with("loom_serve_model_")) {
            return Ok(normalize_hrx_loom_samples(&samples));
        }
        Ok(samples)
    }
}

/// Extract KV occupancy and uncommitted in-flight token counts from llama.cpp `/slots`.
/// Prompt tokens are counted as in-flight only while `decoded == 0` because llama-server
/// commits `n_prompt_tokens_processed` into `llamacpp:prompt_tokens_total` as soon as
/// prompt evaluation finishes and decoding begins.
fn summarize_llama_slots(slots: &serde_json::Value) -> Option<(f64, f64, f64)> {
    let arr = slots.as_array()?;
    if arr.is_empty() {
        return None;
    }
    let (mut used, mut capacity, mut gen_in_flight, mut prompt_in_flight) = (0.0, 0.0, 0.0, 0.0);
    for slot in arr {
        let obj = slot.as_object()?;
        let n_ctx = obj.get("n_ctx").and_then(serde_json::Value::as_f64)?;
        if n_ctx <= 0.0 {
            return None;
        }
        let decoded = obj
            .get("next_token")
            .and_then(|nt| nt.as_array().and_then(|a| a.first()).or(Some(nt)))
            .and_then(|nt| nt.get("n_decoded"))
            .and_then(serde_json::Value::as_f64)
            .unwrap_or(0.0);
        let prompt = obj.get("n_prompt_tokens").and_then(serde_json::Value::as_f64).unwrap_or(0.0);
        capacity += n_ctx;
        used += prompt + decoded;
        if obj.get("is_processing").and_then(serde_json::Value::as_bool) == Some(true) {
            gen_in_flight += decoded;
            if decoded <= 0.0 {
                prompt_in_flight += obj
                    .get("n_prompt_tokens_processed")
                    .and_then(serde_json::Value::as_f64)
                    .unwrap_or(0.0);
            }
        }
    }
    Some(((used / capacity).clamp(0.0, 1.0), gen_in_flight, prompt_in_flight))
}

/// Pure translation of direct `llamacpp:*` (and `halogen:*`) Prometheus samples onto the `vllm:*`
/// series `Snapshot::extract` understands.
pub fn normalize_llamacpp_samples(
    samples: &[Sample],
    model_name: Option<&str>,
    slots: Option<&serde_json::Value>,
) -> Vec<Sample> {
    let sum_series = |name: &str| -> Option<f64> {
        let mut found = false;
        let mut total = 0.0;
        for s in samples {
            if s.name == name {
                found = true;
                total += s.value;
            }
        }
        found.then_some(total)
    };

    let slot_stats = slots.and_then(summarize_llama_slots);
    let mut out = Vec::new();
    let mut push = |name: &str, value: Option<f64>| {
        if let Some(v) = value {
            let mut labels = std::collections::BTreeMap::new();
            if let Some(m) = model_name.filter(|m| !m.is_empty()) {
                labels.insert("model_name".to_string(), m.to_string());
            }
            out.push(Sample { name: name.to_string(), labels, value: v });
        }
    };

    push("vllm:num_requests_running", sum_series("llamacpp:requests_processing"));
    push("vllm:num_requests_waiting", sum_series("llamacpp:requests_deferred"));
    push(
        "vllm:kv_cache_usage_perc",
        sum_series("llamacpp:kv_cache_usage_ratio").or_else(|| slot_stats.map(|(kv, _, _)| kv)),
    );

    let gen_total = sum_series("llamacpp:tokens_predicted_total")
        .map(|base| base + slot_stats.map(|(_, g, _)| g).unwrap_or(0.0));
    push("vllm:generation_tokens_total", gen_total);

    let prompt_processed = sum_series("llamacpp:prompt_tokens_total")
        .map(|base| base + slot_stats.map(|(_, _, p)| p).unwrap_or(0.0));
    let prompt_cached = sum_series("llamacpp:prompt_tokens_cached_total")
        .or_else(|| sum_series("halogen:prompt_tokens_cached_total"));
    match (prompt_processed, prompt_cached) {
        (Some(p), Some(c)) => {
            push("vllm:prompt_tokens_total", Some(p + c));
            push("vllm:prompt_tokens_cached_total", Some(c));
            push("vllm:prefix_cache_queries_total", Some(p + c));
            push("vllm:prefix_cache_hits_total", Some(c));
        }
        (p, _) => push("vllm:prompt_tokens_total", p),
    }

    if let Some((_, g_flight, p_flight)) = slot_stats {
        push("aihost:prompt_tokens_in_flight", Some(p_flight));
        push("aihost:generation_tokens_in_flight", Some(g_flight));
    }
    if let Some(done) = sum_series("halogen:requests_total") {
        let mut labels = std::collections::BTreeMap::new();
        labels.insert("finished_reason".to_string(), "completed".to_string());
        if let Some(m) = model_name.filter(|m| !m.is_empty()) {
            labels.insert("model_name".to_string(), m.to_string());
        }
        out.push(Sample { name: "vllm:request_success_total".to_string(), labels, value: done });
    }
    out
}

/// Translate HRX Loom's Prometheus families onto the neutral series consumed by vllm-top.
/// Elastic-pool residency and prefix endpoint count keep Loom-specific names; they are not
/// vLLM KV occupancy or cumulative prefix-hit counters. Absent families remain absent.
pub fn normalize_hrx_loom_samples(samples: &[Sample]) -> Vec<Sample> {
    let mut out = Vec::new();
    for sample in samples {
        let (name, require_completed) = if sample.name == "loom_serve_model_observation" {
            let name = match sample.label("field") {
                Some("pool_resident") if sample.label("unit") == Some("tokens") => {
                    "loom:pool_resident_tokens"
                }
                Some("pool_capacity") if sample.label("unit") == Some("tokens") => {
                    "loom:pool_capacity_tokens"
                }
                Some("prefix_cache_endpoints") if sample.label("unit") == Some("prefixes") => {
                    "loom:prefix_cache_endpoints"
                }
                _ => continue,
            };
            (name, false)
        } else {
            match sample.name.as_str() {
                "loom_serve_model_active_requests" => ("vllm:num_requests_running", false),
                "loom_serve_model_queued_requests" => ("vllm:num_requests_waiting", false),
                "loom_serve_model_input_tokens_total" => ("vllm:prompt_tokens_total", false),
                "loom_serve_model_output_tokens_total" => ("vllm:generation_tokens_total", false),
                "loom_serve_model_completed_total" => ("vllm:request_success_total", false),
                "loom_serve_model_first_output_seconds_bucket" => ("vllm:time_to_first_token_seconds_bucket", false),
                "loom_serve_model_first_output_seconds_count" => ("vllm:time_to_first_token_seconds_count", false),
                "loom_serve_model_first_output_seconds_sum" => ("vllm:time_to_first_token_seconds_sum", false),
                "loom_serve_model_request_duration_seconds_bucket" => ("vllm:e2e_request_latency_seconds_bucket", true),
                "loom_serve_model_request_duration_seconds_count" => ("vllm:e2e_request_latency_seconds_count", true),
                "loom_serve_model_request_duration_seconds_sum" => ("vllm:e2e_request_latency_seconds_sum", true),
                _ => continue,
            }
        };
        if require_completed && sample.label("outcome") != Some("completed") {
            continue;
        }
        let mut labels = std::collections::BTreeMap::new();
        if let Some(model) = sample.label("model") {
            labels.insert("model_name".to_string(), model.to_string());
        }
        if let Some(le) = sample.label("le") {
            labels.insert("le".to_string(), le.to_string());
        }
        if sample.name == "loom_serve_model_completed_total" {
            labels.insert("finished_reason".to_string(), "completed".to_string());
        }
        out.push(Sample { name: name.to_string(), labels, value: sample.value });
    }
    let resident: f64 = out
        .iter()
        .filter(|s| s.name == "loom:pool_resident_tokens")
        .map(|s| s.value)
        .sum();
    let capacity: f64 = out
        .iter()
        .filter(|s| s.name == "loom:pool_capacity_tokens")
        .map(|s| s.value)
        .sum();
    if capacity > 0.0 {
        out.push(Sample {
            name: "loom:pool_usage_ratio".to_string(),
            labels: std::collections::BTreeMap::new(),
            value: (resident / capacity).clamp(0.0, 1.0),
        });
    }
    out
}

/// One worker's engine statistics, republished by the orchestrator gateway in a neutral shape and mapped
/// here onto the `vllm:*` series the rest of the app understands. Series the engine does not report are
/// simply absent (shown as unavailable), never emitted as zero.
pub struct GatewaySource {
    base: String,
    worker: String,
    client: reqwest::blocking::Client,
}

impl MetricsSource for GatewaySource {
    fn fetch(&self) -> Result<Vec<Sample>> {
        let base = self.base.trim_end_matches('/');
        let endpoint = format!("{base}/health");
        let resp = self
            .client
            .get(&endpoint)
            .send()
            .with_context(|| format!("GET {endpoint}"))?;
        let status = resp.status();
        // Gateway /health returns 503 with a full JSON payload when any worker is degraded;
        // parse the body so healthy workers continue reporting and unhealthy ones show their exact status.
        let resp = if status.as_u16() == 503 {
            resp
        } else {
            resp.error_for_status().with_context(|| format!("GET {endpoint}"))?
        };
        let body: serde_json::Value = resp
            .json()
            .context("parsing gateway /health")?;
        let mut samples = samples_from_gateway_health(&body, &self.worker)?;
        // Gateway-measured request latency and completions (best effort: engine stats stand on their own).
        if let Ok(text) = self.client.get(format!("{base}/metrics")).send().and_then(|r| r.text()) {
            samples.extend(samples_from_gateway_metrics(&promparse::parse(&text), &self.worker));
        }
        Ok(samples)
    }
}

/// Pure mapping of one worker's republished engine statistics onto the `vllm:*` series the rest of the app
/// reads. A series the engine does not report is absent (the UI shows n/a), never emitted as zero.
///
/// Token counters prefer the gateway's `*_tokens_live` values (completed plus in-flight): llama.cpp only
/// bumps its own counters when a request finishes, which would make throughput a single-poll spike.
/// Prompt tokens follow vLLM's meaning (cached tokens included) so the cached ratio is cached / all.
pub fn samples_from_gateway_health(body: &serde_json::Value, worker: &str) -> Result<Vec<Sample>> {
    let w = body
        .get("workers")
        .and_then(|ws| ws.get(worker))
        .with_context(|| format!("gateway does not list worker {worker:?}"))?;
    if w.get("status").and_then(|s| s.as_str()) == Some("stopped") {
        // The registry entry is intentionally retained for configuration and
        // routing identity, but it is not a running inference service.
        return Ok(Vec::new());
    }
    if w.get("healthy").and_then(|h| h.as_bool()) == Some(false) {
        bail!("gateway reports worker {worker:?} {}", w.get("status").and_then(|s| s.as_str()).unwrap_or("unhealthy"));
    }
    let stats = w
        .get("engine_stats")
        .filter(|v| v.is_object())
        .with_context(|| format!("gateway publishes no engine statistics for {worker:?}"))?;
    let model = w.get("model_id").and_then(|m| m.as_str()).unwrap_or("").to_string();
    let num = |key: &str| stats.get(key).and_then(|v| v.as_f64());
    let mut out = Vec::new();
    let mut push = |name: &str, value: Option<f64>| {
        if let Some(v) = value {
            let mut labels = std::collections::BTreeMap::new();
            if !model.is_empty() {
                labels.insert("model_name".to_string(), model.clone());
            }
            out.push(Sample { name: name.to_string(), labels, value: v });
        }
    };
    push("vllm:num_requests_running", num("requests_running"));
    push("vllm:num_requests_waiting", num("requests_waiting"));
    push("vllm:kv_cache_usage_perc", num("kv_cache_usage"));
    // Loom's elastic pool is not a vLLM KV allocator; keep it as separately named telemetry.
    push("loom:pool_resident_tokens", num("pool_resident_tokens"));
    push("loom:pool_capacity_tokens", num("pool_capacity_tokens"));
    push("loom:pool_usage_ratio", num("pool_usage_ratio"));
    push("loom:prefix_cache_endpoints", num("prefix_cache_endpoints"));
    push("vllm:generation_tokens_total", num("generation_tokens_live").or_else(|| num("generation_tokens_total")));
    let processed = num("prompt_tokens_live").or_else(|| num("prompt_tokens_total"));
    let cache_counts = num("provider_prompt_tokens_total")
        .zip(num("prompt_tokens_cached_total"))
        .or_else(|| processed.zip(num("prompt_tokens_cached_total")));
    match cache_counts {
        Some((p, c)) => {
            let provider_total = num("provider_prompt_tokens_total");
            push("vllm:prompt_tokens_total", Some(provider_total.unwrap_or(p + c)));
            push("vllm:prompt_tokens_cached_total", Some(c));
            push("vllm:prefix_cache_queries_total", Some(provider_total.unwrap_or(p + c)));
            push("vllm:prefix_cache_hits_total", Some(c));
        }
        _ => push("vllm:prompt_tokens_total", processed),
    }
    push("vllm:request_success_total", num("requests_completed_total"));
    drop(push);
    // Engine-side histograms travel in the neutral shape; map them back onto the series the UI reads.
    if let Some(latency) = stats
        .get("latency")
        .and_then(|value| serde_json::from_value::<EngineLatency>(value.clone()).ok())
    {
        gateway_histogram(&mut out, "vllm:time_to_first_token_seconds", latency.ttft.as_ref(), &model);
        gateway_histogram(&mut out, "vllm:request_queue_time_seconds", latency.queue.as_ref(), &model);
        gateway_histogram(&mut out, "vllm:e2e_request_latency_seconds", latency.e2e.as_ref(), &model);
        gateway_histogram(&mut out, "vllm:inter_token_latency_seconds", latency.itl.as_ref(), &model);
    }
    if out.is_empty() {
        bail!("gateway engine statistics for {worker:?} are empty");
    }
    if let Some(v) = num("observed_at") {
        out.push(Sample { name: "aihost:observed_at".to_string(), labels: std::collections::BTreeMap::new(), value: v });
    }
    if let Some(v) = num("prompt_tokens_in_flight") {
        out.push(Sample { name: "aihost:prompt_tokens_in_flight".to_string(), labels: std::collections::BTreeMap::new(), value: v });
    }
    if let Some(v) = num("generation_tokens_in_flight") {
        out.push(Sample { name: "aihost:generation_tokens_in_flight".to_string(), labels: std::collections::BTreeMap::new(), value: v });
    }
    Ok(out)
}

/// Map one neutral engine histogram onto the vLLM series name the UI already parses.
fn gateway_histogram(out: &mut Vec<Sample>, series: &str, hist: Option<&LatencySamples>, model: &str) {
    let Some(hist) = hist else { return };
    for bucket in &hist.buckets {
        let (Some(le), Some(value)) = (bucket.first(), bucket.get(1)) else { continue };
        let le = match le {
            serde_json::Value::Number(number) => number.to_string(),
            serde_json::Value::String(text) => text.clone(),
            _ => continue,
        };
        let Some(value) = value.as_f64() else { continue };
        let mut labels = std::collections::BTreeMap::new();
        labels.insert("le".to_string(), le);
        if !model.is_empty() {
            labels.insert("model_name".to_string(), model.to_string());
        }
        out.push(Sample { name: format!("{series}_bucket"), labels, value });
    }
    for (suffix, value) in [("_count", hist.count), ("_sum", hist.sum)] {
        let Some(value) = value else { continue };
        let mut labels = std::collections::BTreeMap::new();
        if !model.is_empty() {
            labels.insert("model_name".to_string(), model.to_string());
        }
        out.push(Sample { name: format!("{series}{suffix}"), labels, value });
    }
}

/// The gateway's own per-worker request metrics, renamed onto the series vllm-top already understands:
/// end-to-end latency, time to first token, scheduler queue wait, inter-token latency, and completed requests.
pub fn samples_from_gateway_metrics(samples: &[Sample], worker: &str) -> Vec<Sample> {
    let mut out = Vec::new();
    for s in samples.iter().filter(|s| s.label("worker_id") == Some(worker)) {
        let renamed = match s.name.as_str() {
            "aihost_inference_duration_seconds_bucket" => Some("vllm:e2e_request_latency_seconds_bucket"),
            "aihost_inference_duration_seconds_sum" => Some("vllm:e2e_request_latency_seconds_sum"),
            "aihost_inference_duration_seconds_count" => Some("vllm:e2e_request_latency_seconds_count"),
            "aihost_inference_ttft_seconds_bucket" => Some("vllm:time_to_first_token_seconds_bucket"),
            "aihost_inference_ttft_seconds_sum" => Some("vllm:time_to_first_token_seconds_sum"),
            "aihost_inference_ttft_seconds_count" => Some("vllm:time_to_first_token_seconds_count"),
            "aihost_scheduler_queue_wait_seconds_bucket" => Some("vllm:request_queue_time_seconds_bucket"),
            "aihost_scheduler_queue_wait_seconds_sum" => Some("vllm:request_queue_time_seconds_sum"),
            "aihost_scheduler_queue_wait_seconds_count" => Some("vllm:request_queue_time_seconds_count"),
            "aihost_inference_inter_token_latency_seconds_bucket" => Some("vllm:inter_token_latency_seconds_bucket"),
            "aihost_inference_inter_token_latency_seconds_sum" => Some("vllm:inter_token_latency_seconds_sum"),
            "aihost_inference_inter_token_latency_seconds_count" => Some("vllm:inter_token_latency_seconds_count"),
            "aihost_inference_completions_total" if s.label("outcome") == Some("completed") => Some("vllm:request_success_total"),
            _ => None,
        };
        let Some(name) = renamed else { continue };
        let mut labels = std::collections::BTreeMap::new();
        if let Some(le) = s.label("le") {
            labels.insert("le".to_string(), le.to_string());
        }
        if name == "vllm:request_success_total" {
            labels.insert("finished_reason".to_string(), "completed".to_string());
        }
        out.push(Sample { name: name.to_string(), labels, value: s.value });
    }
    out
}

/// Runs an instant vector query against Prometheus for every `vllm:` metric.
pub struct PrometheusSource {
    url: String,
    client: reqwest::blocking::Client,
    api_key: Option<String>,
}

#[derive(serde::Deserialize)]
struct PromResponse {
    status: String,
    error: Option<String>,
    data: PromData,
}

#[derive(serde::Deserialize)]
struct PromData {
    #[serde(default)]
    result: Vec<PromResult>,
}

#[derive(serde::Deserialize)]
struct PromResult {
    #[serde(default)]
    metric: std::collections::BTreeMap<String, String>,
    value: (f64, String),
}

impl MetricsSource for PrometheusSource {
    fn fetch(&self) -> Result<Vec<Sample>> {
        let endpoint = format!("{}/api/v1/query", self.url.trim_end_matches('/'));
        let mut req = self
            .client
            .get(&endpoint)
            .query(&[("query", "{__name__=~\"vllm:.*\"}")]);
        if let Some(key) = &self.api_key {
            req = req.bearer_auth(key);
        }
        let resp = req
            .send()
            .with_context(|| format!("GET {endpoint}"))?
            .error_for_status()
            .with_context(|| format!("GET {endpoint}"))?;

        let body = resp.text().context("reading Prometheus response body")?;
        parse_prometheus_response(&body)
    }
}

/// Decode a Prometheus `/api/v1/query` JSON body into flat samples. Split
/// out from `fetch` so it's testable without a live server.
fn parse_prometheus_response(body: &str) -> Result<Vec<Sample>> {
    let parsed: PromResponse = serde_json::from_str(body).context("decoding Prometheus response")?;
    if parsed.status != "success" {
        bail!(
            "prometheus query failed: {}",
            parsed.error.unwrap_or_else(|| "unknown error".into())
        );
    }

    let mut out = Vec::with_capacity(parsed.data.result.len());
    for series in parsed.data.result {
        let Some(name) = series.metric.get("__name__").cloned() else {
            continue;
        };
        let Ok(value) = series.value.1.parse::<f64>() else {
            continue;
        };
        let labels = series
            .metric
            .into_iter()
            .filter(|(k, _)| k != "__name__")
            .collect();
        out.push(Sample { name, labels, value });
    }
    if out.is_empty() {
        bail!("no vllm: metrics found (is this the right Prometheus?)");
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_successful_prometheus_response() {
        let body = r#"{
            "status": "success",
            "data": {
                "resultType": "vector",
                "result": [
                    {"metric": {"__name__": "vllm:num_requests_running", "model_name": "m"}, "value": [1700000000, "3"]},
                    {"metric": {"__name__": "vllm:num_requests_waiting"}, "value": [1700000000, "7"]}
                ]
            }
        }"#;
        let samples = parse_prometheus_response(body).expect("parses");
        assert_eq!(samples.len(), 2);
        assert_eq!(samples[0].name, "vllm:num_requests_running");
        assert_eq!(samples[0].value, 3.0);
        assert_eq!(samples[0].label("model_name"), Some("m"));
        assert_eq!(samples[1].name, "vllm:num_requests_waiting");
        assert_eq!(samples[1].value, 7.0);
    }

    #[test]
    fn rejects_non_success_status_with_the_reported_error() {
        let body = r#"{"status": "error", "error": "bad query", "data": {"result": []}}"#;
        let err = parse_prometheus_response(body).unwrap_err();
        assert!(err.to_string().contains("bad query"), "{err}");
    }

    #[test]
    fn rejects_an_empty_but_successful_result_as_the_wrong_prometheus() {
        let body = r#"{"status": "success", "data": {"result": []}}"#;
        assert!(parse_prometheus_response(body).is_err());
    }

    #[test]
    fn skips_series_with_unparseable_values_rather_than_failing_the_whole_batch() {
        let body = r#"{
            "status": "success",
            "data": {
                "result": [
                    {"metric": {"__name__": "vllm:ok"}, "value": [1700000000, "5"]},
                    {"metric": {"__name__": "vllm:bad"}, "value": [1700000000, "not-a-number"]}
                ]
            }
        }"#;
        let samples = parse_prometheus_response(body).expect("parses");
        assert_eq!(samples.len(), 1);
        assert_eq!(samples[0].name, "vllm:ok");
    }
}

#[cfg(test)]
mod gateway_tests {
    use super::*;
    use crate::metrics::Snapshot;

    fn health(worker_json: &str) -> serde_json::Value {
        serde_json::from_str(&format!(r#"{{"workers": {{"w-llama": {worker_json}}}}}"#)).unwrap()
    }

    #[test]
    fn maps_neutral_engine_stats_onto_the_series_the_app_understands() {
        let body = health(r#"{"status":"healthy","healthy":true,"model_id":"Qwen3-Coder-Q4","engine_stats":{
            "requests_running":1,"requests_waiting":2,"kv_cache_usage":0.25,
            "prompt_tokens_total":5000,"generation_tokens_total":900,"prefix_cache_hit_ratio":null,"observed_at":1.0}}"#);
        let samples = samples_from_gateway_health(&body, "w-llama").expect("samples");
        let snap = Snapshot::extract(&samples);
        assert_eq!((snap.running, snap.waiting, snap.kv_cache_usage), (1.0, 2.0, 0.25));
        assert_eq!((snap.prompt_tokens, snap.generation_tokens), (5000.0, 900.0));
        assert_eq!(snap.model.as_deref(), Some("Qwen3-Coder-Q4"));
    }

    #[test]
    fn loom_pool_and_prefix_state_are_distinct_from_kv_and_prefix_hits() {
        let body = health(r#"{"status":"healthy","healthy":true,"model_id":"Qwen/Qwen4-35B-A3B","engine":"hrx_loom","engine_stats":{
            "requests_running":0,"pool_resident_tokens":400,"pool_capacity_tokens":2894800,
            "pool_usage_ratio":0.000138,"prefix_cache_endpoints":3,"kv_cache_usage":null,"prefix_cache_hit_ratio":null}}"#);
        let samples = samples_from_gateway_health(&body, "w-llama").expect("samples");
        assert!(samples.iter().any(|s| s.name == "loom:pool_resident_tokens" && s.value == 400.0));
        assert!(samples.iter().any(|s| s.name == "loom:pool_capacity_tokens" && s.value == 2894800.0));
        assert!(samples.iter().any(|s| s.name == "loom:prefix_cache_endpoints" && s.value == 3.0));
        assert!(!samples.iter().any(|s| s.name == "vllm:kv_cache_usage_perc"));
        assert!(!samples.iter().any(|s| s.name == "vllm:prefix_cache_hits_total"));
    }

    #[test]
    fn loom_cached_usage_counts_feed_prefix_hit_rate_without_timings_payloads() {
        let body = health(r#"{"status":"healthy","healthy":true,"engine_stats":{
            "prompt_tokens_total":800,"provider_prompt_tokens_total":1000,
            "prompt_tokens_cached_total":250,"prefix_cache_hit_ratio":0.25}}"#);
        let snap = Snapshot::extract(&samples_from_gateway_health(&body, "w-llama").unwrap());
        assert!(snap.has.prefix);
        assert_eq!((snap.prefix_hits, snap.prefix_queries), (250.0, 1000.0));
        assert_eq!(snap.cached_ratio(), Some(0.25));
    }

    #[test]
    fn an_unreported_series_is_absent_not_zero() {
        let body = health(r#"{"healthy":true,"engine_stats":{"requests_running":3,"kv_cache_usage":null}}"#);
        let samples = samples_from_gateway_health(&body, "w-llama").expect("samples");
        assert!(samples.iter().any(|s| s.name == "vllm:num_requests_running"));
        assert!(!samples.iter().any(|s| s.name == "vllm:kv_cache_usage_perc"), "unknown kv usage must not be emitted as 0");
    }

    #[test]
    fn missing_unhealthy_or_stats_less_workers_are_errors_not_fake_data() {
        let body = health(r#"{"healthy":true,"engine_stats":null}"#);
        assert!(samples_from_gateway_health(&body, "w-llama").is_err(), "no stats published");
        assert!(samples_from_gateway_health(&body, "nope").is_err(), "unknown worker");
        let down = health(r#"{"healthy":false,"status":"stale","engine_stats":{"requests_running":1}}"#);
        assert!(samples_from_gateway_health(&down, "w-llama").is_err(), "an unhealthy worker is not shown as live");
    }

    #[test]
    fn stopped_worker_is_not_a_metrics_failure_or_fake_live_instance() {
        let body = health(r#"{"healthy":false,"status":"stopped","expected_state":"stopped","engine_stats":null}"#);
        let samples = samples_from_gateway_health(&body, "w-llama").expect("intentional stop is not a scrape failure");
        assert!(samples.is_empty(), "stopped worker must not publish fabricated metrics");
    }

    const GATEWAY_METRICS: &str = r#"aihost_inference_completions_total{worker_id="w-llama",outcome="completed"} 418
aihost_inference_completions_total{worker_id="w-llama",outcome="failed"} 1
aihost_inference_completions_total{worker_id="other",outcome="completed"} 99
aihost_inference_duration_seconds_bucket{worker_id="w-llama",model="m",le="1.0"} 100
aihost_inference_duration_seconds_bucket{worker_id="w-llama",model="m",le="10.0"} 400
aihost_inference_duration_seconds_bucket{worker_id="w-llama",model="m",le="+Inf"} 418
aihost_inference_duration_seconds_sum{worker_id="w-llama",model="m"} 2090.0
aihost_inference_duration_seconds_count{worker_id="w-llama",model="m"} 418
aihost_inference_duration_seconds_count{worker_id="other",model="m"} 7
"#;

    #[test]
    fn live_counters_and_cached_tokens_follow_vllm_semantics() {
        let body = health(r#"{"healthy":true,"model_id":"m","engine_stats":{
            "requests_running":1,"requests_waiting":0,"kv_cache_usage":0.2,
            "generation_tokens_total":400,"generation_tokens_live":450,
            "prompt_tokens_total":1000,"prompt_tokens_live":1020,"prompt_tokens_cached_total":9000}}"#);
        let snap = Snapshot::extract(&samples_from_gateway_health(&body, "w-llama").unwrap());
        assert_eq!(snap.generation_tokens, 450.0, "in-flight tokens must be counted so throughput is not a completion spike");
        assert_eq!(snap.prompt_tokens, 10_020.0, "vLLM semantics: processed + cached");
        assert_eq!(snap.prompt_tokens_cached, 9000.0);
        assert!((snap.cached_ratio().unwrap() - 9000.0 / 10_020.0).abs() < 1e-9);
        assert_eq!((snap.prefix_hits, snap.prefix_queries), (9000.0, 10_020.0));
        assert!(snap.has.kv && snap.has.prefix);
    }

    #[test]
    fn ollama_loaded_models_name_the_instance_and_leave_rates_absent() {
        let body: serde_json::Value = serde_json::from_str(include_str!("../tests/fixtures/ollama/ps.json")).unwrap();
        let samples = samples_from_ollama_ps(&body);
        let snap = crate::metrics::Snapshot::extract(&samples);
        assert_eq!(snap.model.as_deref(), Some("qwen3:8b"));
        assert!(samples.iter().any(|s| s.name == "ollama:model_vram_bytes" && s.value == 6_260_000_000.0));
        assert!(samples.iter().all(|s| !s.name.starts_with("vllm:")), "no fabricated vLLM series");
        assert!(samples_from_ollama_ps(&serde_json::json!({"models": []})).is_empty(), "nothing loaded is nothing");
    }

    #[test]
    fn availability_follows_what_the_engine_reports() {
        let body = health(r#"{"healthy":true,"engine_stats":{"requests_running":0,"kv_cache_usage":null,
            "generation_tokens_total":5,"prompt_tokens_total":7}}"#);
        let snap = Snapshot::extract(&samples_from_gateway_health(&body, "w-llama").unwrap());
        assert!(!snap.has.kv, "no KV figure: n/a, not 0%");
        assert!(!snap.has.prefix, "no cached-token series: n/a, not 0%");
        assert!(!snap.has.ttft && !snap.has.queue && !snap.has.e2e && !snap.has.itl);
        assert_eq!((snap.generation_tokens, snap.prompt_tokens), (5.0, 7.0), "falls back to the completed totals");
    }

    #[test]
    fn engine_latency_histograms_and_completed_total_survive_the_gateway_round_trip() {
        let body = health(r#"{"healthy":true,"model_id":"m","engine_stats":{
            "requests_running":0,
            "requests_completed_total":41,
            "latency":{
              "ttft":{"count":6,"sum":1.2,"buckets":[[0.1,2],[0.5,6],["+Inf",6]]},
              "e2e":{"count":6,"sum":12.0,"buckets":[[1.0,1],["+Inf",6]]}
            }}}"#);
        let samples = samples_from_gateway_health(&body, "w-llama").unwrap();
        let snap = Snapshot::extract(&samples);
        assert_eq!(snap.success_total, 41.0, "done reflects the engine's own completed total");
        assert!(snap.has.ttft && snap.has.e2e);
        assert!(!snap.has.queue && !snap.has.itl, "absent families stay n/a");
        assert_eq!(snap.ttft.count, 6.0);
        assert!(snap.ttft.p50 > 0.0 && snap.ttft.p50 <= 0.5);
        assert_eq!(snap.e2e.count, 6.0);
    }

    #[test]
    fn gateway_request_metrics_become_e2e_latency_and_completions_for_one_worker_only() {
        let samples = samples_from_gateway_metrics(&promparse::parse(GATEWAY_METRICS), "w-llama");
        let snap = Snapshot::extract(&samples);
        assert!(snap.has.e2e && !snap.has.ttft && !snap.has.queue && !snap.has.itl, "only e2e is present in standard GATEWAY_METRICS");
        assert_eq!(snap.e2e.count, 418.0);
        assert!((snap.e2e.avg - 5.0).abs() < 1e-9, "avg = sum/count = 2090/418");
        assert!(snap.e2e.p99 > 1.0, "p99 comes from the real bucket layout incl. +Inf, got {}", snap.e2e.p99);
        assert_eq!(snap.success_total, 418.0, "only outcome=completed counts as a success");
        assert!(samples_from_gateway_metrics(&promparse::parse(GATEWAY_METRICS), "nobody").is_empty());
    }

    #[test]
    fn gateway_request_metrics_map_ttft_queue_and_itl_when_present() {
        const EXTENDED: &str = r#"
aihost_inference_ttft_seconds_bucket{worker_id="w-llama",le="0.1"} 10
aihost_inference_ttft_seconds_bucket{worker_id="w-llama",le="+Inf"} 10
aihost_inference_ttft_seconds_sum{worker_id="w-llama"} 0.5
aihost_inference_ttft_seconds_count{worker_id="w-llama"} 10
aihost_scheduler_queue_wait_seconds_bucket{worker_id="w-llama",le="0.05"} 10
aihost_scheduler_queue_wait_seconds_bucket{worker_id="w-llama",le="+Inf"} 10
aihost_scheduler_queue_wait_seconds_sum{worker_id="w-llama"} 0.2
aihost_scheduler_queue_wait_seconds_count{worker_id="w-llama"} 10
aihost_inference_inter_token_latency_seconds_bucket{worker_id="w-llama",le="0.02"} 50
aihost_inference_inter_token_latency_seconds_bucket{worker_id="w-llama",le="+Inf"} 50
aihost_inference_inter_token_latency_seconds_sum{worker_id="w-llama"} 0.8
aihost_inference_inter_token_latency_seconds_count{worker_id="w-llama"} 50
"#;
        let samples = samples_from_gateway_metrics(&promparse::parse(EXTENDED), "w-llama");
        let snap = Snapshot::extract(&samples);
        assert!(snap.has.ttft && snap.has.queue && snap.has.itl);
        assert_eq!(snap.ttft.count, 10.0);
        assert_eq!(snap.queue.count, 10.0);
        assert_eq!(snap.itl.count, 50.0);
    }

    #[test]
    fn direct_llamacpp_and_halogen_metrics_normalize_onto_vllm_series() {
        const HALOGEN: &str = "\
llamacpp:prompt_tokens_total 60611
llamacpp:tokens_predicted_total 192
llamacpp:requests_processing 1
llamacpp:requests_deferred 0
llamacpp:kv_cache_usage_ratio 0.1167
halogen:requests_total 3
halogen:prompt_tokens_cached_total 1000
";
        let raw = promparse::parse(HALOGEN);
        let mapped = normalize_llamacpp_samples(&raw, Some("halogen-qwen3.8-27b"), None);
        let snap = Snapshot::extract(&mapped);
        assert_eq!(snap.model.as_deref(), Some("halogen-qwen3.8-27b"));
        assert_eq!((snap.running, snap.waiting), (1.0, 0.0));
        assert!((snap.kv_cache_usage - 0.1167).abs() < 1e-6);
        assert_eq!(snap.prompt_tokens, 61_611.0);
        assert_eq!(snap.prompt_tokens_cached, 1_000.0);
        assert_eq!(snap.generation_tokens, 192.0);
        assert_eq!(snap.success_total, 3.0);
        assert!(snap.has.kv && snap.has.prefix);

        // With llama.cpp /slots: prefill adds in-flight prompt tokens; decode does NOT double-count them.
        const LLAMA: &str = "\
llamacpp:prompt_tokens_total 1000
llamacpp:tokens_predicted_total 50
llamacpp:requests_processing 1
";
        let raw_llama = promparse::parse(LLAMA);
        let slots_prefill = serde_json::json!([{"n_ctx": 65536, "is_processing": true, "n_prompt_tokens": 4096, "n_prompt_tokens_processed": 2048, "next_token": [{"n_decoded": 0}]}]);
        let pre = Snapshot::extract(&normalize_llamacpp_samples(&raw_llama, Some("qwen"), Some(&slots_prefill)));
        assert_eq!(pre.prompt_tokens, 3048.0);
        assert_eq!(pre.prompt_in_flight, Some(2048.0));
        assert_eq!(pre.generation_tokens, 50.0);

        let slots_decode = serde_json::json!([{"n_ctx": 65536, "is_processing": true, "n_prompt_tokens": 4106, "n_prompt_tokens_processed": 4096, "next_token": [{"n_decoded": 10}]}]);
        let dec = Snapshot::extract(&normalize_llamacpp_samples(&raw_llama, Some("qwen"), Some(&slots_decode)));
        assert_eq!(dec.prompt_tokens, 1000.0, "must not double-count prompt tokens once decoding starts");
        assert_eq!(dec.prompt_in_flight, Some(0.0));
        assert_eq!(dec.generation_tokens, 60.0);
    }
}

#[cfg(test)]
mod hrx_loom_tests {
    use super::normalize_hrx_loom_samples;
    use crate::metrics::Snapshot;
    use crate::promparse;

    #[test]
    fn maps_only_live_loom_metrics_and_keeps_unpublished_families_unavailable() {
        const LOOM: &str = r#"
loom_serve_model_active_requests{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1"} 1
loom_serve_model_queued_requests{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1"} 2
loom_serve_model_input_tokens_total{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1"} 500
loom_serve_model_output_tokens_total{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1"} 50
loom_serve_model_completed_total{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1"} 3
loom_serve_model_first_output_seconds_bucket{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1",le="1"} 2
loom_serve_model_first_output_seconds_bucket{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1",le="+Inf"} 3
loom_serve_model_first_output_seconds_count{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1"} 3
loom_serve_model_first_output_seconds_sum{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1"} 1.5
loom_serve_model_request_duration_seconds_bucket{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1",outcome="completed",le="5"} 3
loom_serve_model_request_duration_seconds_bucket{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1",outcome="failed",le="5"} 1
loom_serve_model_request_duration_seconds_count{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1",outcome="completed"} 3
loom_serve_model_request_duration_seconds_count{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1",outcome="failed"} 1
loom_serve_model_request_duration_seconds_sum{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1",outcome="completed"} 6
loom_serve_model_request_duration_seconds_sum{model="Qwen/Qwen4-35B-A3B",kind="text",incarnation="1",outcome="failed"} 9
loom_serve_model_observation{model="Qwen/Qwen4-35B-A3B",field="retained_bytes"} 4096
loom_serve_model_observation{model="Qwen/Qwen4-35B-A3B",field="pool_resident",unit="tokens"} 400
loom_serve_model_observation{model="Qwen/Qwen4-35B-A3B",field="pool_capacity",unit="tokens"} 2894800
loom_serve_model_observation{model="Qwen/Qwen4-35B-A3B",field="prefix_cache_endpoints",unit="prefixes"} 3
"#;
        let normalized = normalize_hrx_loom_samples(&promparse::parse(LOOM));
        let snapshot = Snapshot::extract(&normalized);
        assert_eq!(snapshot.model.as_deref(), Some("Qwen/Qwen4-35B-A3B"));
        assert_eq!((snapshot.running, snapshot.waiting), (1.0, 2.0));
        assert_eq!((snapshot.prompt_tokens, snapshot.generation_tokens), (500.0, 50.0));
        assert_eq!(snapshot.success_total, 3.0);
        assert_eq!((snapshot.ttft.count, snapshot.e2e.count), (3.0, 3.0));
        assert!((snapshot.e2e.avg - 2.0).abs() < 1e-9, "failed request duration is excluded");
        assert!(snapshot.has.ttft && snapshot.has.e2e);
        assert!(snapshot.has.loom_pool);
        assert_eq!(snapshot.pool_resident_tokens, 400.0);
        assert_eq!(snapshot.pool_capacity_tokens, 2_894_800.0);
        assert!((snapshot.pool_usage_ratio - 400.0 / 2_894_800.0).abs() < 1e-12);
        assert_eq!(snapshot.prefix_cache_endpoints, 3.0);
        assert!(!snapshot.has.kv && !snapshot.has.prefix && !snapshot.has.queue && !snapshot.has.itl);
        assert!(normalized.iter().all(|s| !s.name.contains("observation")));
        assert!(!normalized.iter().any(|s| s.name == "vllm:kv_cache_usage_perc"));
        assert!(!normalized.iter().any(|s| s.name == "vllm:prefix_cache_hits_total"));
    }
}
