mod console;
mod frames;
mod telemetry;
use crate::{cli::Cli, config::InstanceDef, fleet_config::{self, FleetConfig}, metrics::Snapshot, source};
use anyhow::{ensure, Result};
use frames::Frames;
use reqwest::{blocking::Client, redirect::Policy, Certificate};
use serde::Serialize;
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    fs,
    process::{Command, Stdio},
    sync::{mpsc, Arc},
    thread,
    time::{Duration, Instant},
};
use telemetry::*;

const LIMIT: Duration = Duration::from_millis(4000);
const GIB: u64 = 1 << 30;

#[derive(Default, Serialize, serde::Deserialize)]
#[serde(default)]
struct Report {
    workers: Vec<Value>,
    gpus: Vec<Value>,
    errors: Vec<String>,
    routing: Vec<Value>,
    aiops: Vec<Value>,
}

fn worker(host: &str, id: &str, s: Snapshot) -> Value {
    json!({"cache_hit_ratio":s.cached_ratio(),
        "host":host,"id":id,"model":s.model,"running":s.running,"waiting":s.waiting,
        "kv_cache_usage":s.has.kv.then_some(s.kv_cache_usage),
        "pool_resident_tokens":s.has.loom_pool.then_some(s.pool_resident_tokens),
        "pool_capacity_tokens":s.has.loom_pool.then_some(s.pool_capacity_tokens),
        "prompt_tokens":s.prompt_tokens,"generation_tokens":s.generation_tokens,
        "cached_tokens":s.prompt_tokens_cached,"stalled":false})
}

pub fn local(defs: Vec<InstanceDef>) -> Result<()> {
    let mut report = Report::default();
    for def in defs {
        match source::build(def.kind, &def.url, def.api_key.as_deref()).and_then(|src| src.fetch())
        {
            Ok(samples) => {
                report
                    .workers
                    .push(worker("local", &def.name, Snapshot::extract(&samples)))
            }
            Err(_) => report.errors.push(format!("{} unavailable", def.name)),
        }
    }
    println!("{}", serde_json::to_string(&report)?);
    Ok(())
}

fn on_host(i: usize, config: &FleetConfig) -> bool {
    fs::read_to_string("/etc/hostname")
        .is_ok_and(|s| s.trim().split('.').next() == Some(config.hosts[i].name.as_str()))
}

// Only fixed commands and inventory addresses go through SSH. Never forward a credential
// in argv, diagnostics or a URL. Bound the child even when the outer poll times out.
fn probe(i: usize, config: &FleetConfig, script: &str) -> Result<Vec<u8>> {
    let mut cmd = Command::new("timeout");
    // Bound the SSH child so a hung handshake cannot stall the per-host poll.
    cmd.args(["-k", "1", "8"]);
    if on_host(i, config) {
        cmd.args(["sh", "-c", script]);
    } else {
        cmd.args([
            "ssh",
            "-T",
            "-oBatchMode=yes",
            "-oStrictHostKeyChecking=yes",
            "-oConnectTimeout=2",
            config.hosts[i].address.split(':').next().unwrap_or(&config.hosts[i].address),
            script,
        ]);
    }
    let out = cmd.stdin(Stdio::null()).stderr(Stdio::null()).output()?;
    ensure!(out.status.success(), "probe failed");
    Ok(out.stdout)
}

fn file(i: usize, config: &FleetConfig, path: &str) -> Result<Vec<u8>> {
    Ok(fs::read(path.replace("{host}", &config.hosts[i].name))?)
}

/// Last known-good GPU telemetry per host, retained briefly so a single
/// transient SSH probe timeout does not blank GPU telemetry to unavailable.
#[derive(Default, Clone)]
struct GpuCache {
    entries: BTreeMap<usize, (Instant, Value)>,
}

/// A cached GPU reading is trusted for this long (~2-3 ticks at the 4s publish
/// cadence) before GPU telemetry falls back to unavailable.
const GPU_CACHE_TTL: Duration = Duration::from_secs(10);

struct Gateway {
    client: Client,
    url: String,
    token: String,
}

fn gateway(i: usize, config: &FleetConfig, cli: &Cli) -> Result<Gateway> {
    let host = &config.hosts[i];
    let dir = format!("evidence/{}", host.name);
    let ca = if let Some(path) = &cli.ca_cert {
        file(i, config, path)?
    } else if let Some(ca_path) = &host.ca_cert {
        fs::read(ca_path.replace("{host}", &host.name))?
    } else {
        fs::read(format!("{dir}/gateway-ca.crt"))
            .or_else(|_| {
                fs::read(format!(
                    "/etc/local-ai/orchestrator/clients/{}/gateway-ca.crt",
                    host.name
                ))
            })
            .or_else(|_| {
                fs::read(format!(
                    "/usr/local/share/ca-certificates/aihost-{}-gateway-ca.crt",
                    host.name
                ))
            })?
    };
    let client = Client::builder()
        .https_only(true)
        .no_proxy()
        .redirect(Policy::none())
        .tls_built_in_root_certs(false)
        .add_root_certificate(Certificate::from_pem(&ca)?)
        .timeout(LIMIT)
        .build()?;
    let bytes = if let Some(path) = &cli.token_file {
        file(i, config, path)?
    } else if let Some(token_path) = &host.token_file {
        fs::read(token_path.replace("{host}", &host.name))?
    } else {
        const READ_CLIENT: &str = r#"
            for f in /etc/local-ai/orchestrator/clients/operator.token /etc/local-ai/orchestrator/clients/monitoring.token; do
                cat "$f" 2>/dev/null || sudo -n cat "$f" 2>/dev/null || continue
                exit 0
            done
            exit 1"#;
        match fs::read(format!("{dir}/operator.token"))
            .or_else(|_| fs::read(format!("{dir}/monitoring.token")))
        {
            Ok(bytes) => bytes,
            Err(_) => match probe(i, config, READ_CLIENT) {
                Ok(b) => b,
                Err(e) => return Err(e),
            },
        }
    };
    let token = std::str::from_utf8(&bytes)?.trim();
    ensure!(!token.is_empty(), "empty token");
    let url = cli
        .urls
        .get(i)
        .cloned()
        .unwrap_or_else(|| FleetConfig::url(config, host));
    Ok(Gateway {
        client,
        url: url.trim_end_matches('/').into(),
        token: token.into(),
    })
}

impl Gateway {
    fn get(&self, path: &str) -> Result<Value> {
        let start = Instant::now();
        let response = self
            .client
            .get(format!("{}{path}", self.url))
            .bearer_auth(&self.token)
            .send()?;
        ensure!(
            response.status().is_success()
                || (path.starts_with("/health") && response.status().as_u16() == 503),
            "gateway returned HTTP {} for {}",
            response.status(),
            path
        );
        if path == "/metrics" {
            return Ok(Value::String(response.text()?));
        }
        let mut body: Value = response.json()?;
        ensure!(body.is_object(), "malformed gateway response");
        if path.starts_with("/health") {
            body["http_rtt_ms"] = json!(start.elapsed().as_millis());
        }
        if path == "/aiops/incidents" {
            ensure!(body["incidents"].is_array(), "invalid incidents");
        }
        Ok(body)
    }
}

fn gpu(i: usize, config: &FleetConfig) -> Result<Value> {
    let script = format!("python3 - <<'PY'\n{}\nPY", include_str!("fleet_gpu.py"));
    Ok(serde_json::from_slice(&probe(i, config, &script)?)?)
}

fn gauges(host_name: &str, raw: Value, gpu_stale: bool) -> Result<Vec<Value>> {
    let mut rows = vec![];
    let items = raw.as_array().cloned().unwrap_or_default();
    for (n, g) in items.iter().enumerate() {
        let mut row = g.clone();
        row["host"] = json!(host_name);
        if row.get("gpu").and_then(Value::as_u64).is_none() {
            row["gpu"] = json!(n);
        }
        for key in ["used_bytes", "total_bytes", "busy_percent", "power_w", "temp_c",
                    "temp_limit_c", "power_cap_w"] {
            if !row.get(key).is_some_and(|v| v.is_number()) {
                row[key] = Value::Null;
            }
        }
        ensure!(
            row["used_bytes"].is_number() && row["total_bytes"].is_number(),
            "missing memory"
        );
        row["thermal_warning"] = json!(near_limit(&row, "temp_c", "temp_limit_c"));
        row["power_warning"] = json!(near_limit(&row, "power_w", "power_cap_w"));
        row["stale"] = json!(gpu_stale);
        rows.push(row);
    }
    Ok(rows)
}

fn gpu_index(label: Option<&str>) -> u8 {
    let Some(label) = label else { return 0 };
    let trimmed = label.trim();
    if let Ok(index) = trimmed.parse::<u8>() {
        return index;
    }
    let digits: String = trimmed
        .rsplit(|c: char| !c.is_ascii_digit())
        .next()
        .unwrap_or("")
        .chars()
        .take_while(|c| c.is_ascii_digit())
        .collect();
    digits.parse::<u8>().unwrap_or(0)
}

fn is_local_worker(detail: &Value) -> bool {
    let Some(endpoint) = detail.get("endpoint").and_then(Value::as_str) else {
        return true;
    };
    if endpoint.is_empty() {
        return true;
    }
    endpoint.starts_with("http://127.")
        || endpoint.starts_with("http://localhost")
        || endpoint.starts_with("http://[::1]")
        || endpoint.starts_with("https://127.")
        || endpoint.starts_with("https://localhost")
        || endpoint.starts_with("https://[::1]")
}

fn workers(
    host: &str,
    body: &Value,
    gpu_labels: &BTreeMap<String, String>,
    report: &mut Report,
) {
    let Some(map) = body.get("workers").and_then(Value::as_object) else {
        report.errors.push(format!("{host} gateway workers missing"));
        return;
    };
    for (id, detail) in map {
        if detail.get("status").and_then(Value::as_str) == Some("stopped")
            || detail.get("expected_state").and_then(Value::as_str) == Some("stopped")
        {
            continue;
        }
        if !is_local_worker(detail) {
            continue;
        }
        let samples = source::samples_from_gateway_health(body, id);
        let mut row = match samples {
            Ok(samples) if !samples.is_empty() => worker(host, id, Snapshot::extract(&samples)),
            Ok(_) => continue,
            Err(_) => {
                let mut row = worker(host, id, Snapshot::extract(&[]));
                row["metrics_error"] = json!(true);
                row
            }
        };
        let model_id = detail["model_id"].as_str().filter(|s| !s.is_empty());
        let public_model_id = detail["public_model_id"].as_str().filter(|s| !s.is_empty());
        row["name"] = json!(model_id.or(public_model_id).unwrap_or(id.as_str()));
        row["model_id"] = detail["model_id"].clone();
        row["public_model_id"] = detail["public_model_id"].clone();
        row["pool"] = detail["pool"].clone();
        row["engine"] = detail["engine"].clone();
        row["status"] = detail["status"].clone();
        row["healthy"] = detail["healthy"].clone();
        row["role"] = detail["role"].clone();
        row["hardware_class"] = detail
            .get("hardware_class")
            .cloned()
            .unwrap_or(Value::Null);
        row["qualification_days"] =
            json!(detail["valid_until"].as_str().and_then(expiry_days));
        row["drain"] = detail["drain"]["state"].clone();
        let inflight = detail["drain"]["inflight"].as_f64().unwrap_or_default();
        row["active_work"] =
            json!(inflight.max(row["running"].as_f64().unwrap_or_default()));
        let stats = &detail["engine_stats"];
        for key in ["generation_tokens_total", "generation_seconds_total"] {
            row[key] = json!(stats[key].as_f64());
        }
        if !stats["prompt_tokens_cached_total"].is_number() {
            row["cache_hit_ratio"] = Value::Null;
        }
        for key in ["prompt_tokens", "generation_tokens"] {
            if !stats[format!("{key}_live")].is_number()
                && !stats[format!("{key}_total")].is_number()
            {
                row[key] = Value::Null;
            }
        }
        if row["cache_hit_ratio"].is_null() {
            if let Some(ratio) = prefix_ratio(stats) {
                row["cache_hit_ratio"] = json!(ratio);
            }
        }
        let capacity = &detail["capacity"];
        let slots = capacity["slots_total"]
            .as_u64()
            .or_else(|| capacity["concurrency_limit"].as_u64());
        if let Some(slots) = slots {
            row["slots"] = json!(slots);
        }
        if let Some(ctx) = capacity["ctx_per_slot"].as_u64() {
            row["context_per_slot"] = json!(ctx);
            if let Some(slots) = slots {
                row["kv_capacity_tokens"] = json!(slots.saturating_mul(ctx));
                if let Some(usage) = row["kv_cache_usage"].as_f64() {
                    row["kv_used_tokens"] =
                        json!((usage.clamp(0., 1.) * slots as f64 * ctx as f64).round() as u64);
                }
            }
        }
        let assignment = detail
            .get("gpu_assignment")
            .and_then(Value::as_array)
            .and_then(|a| a.first())
            .and_then(Value::as_str)
            .map(str::to_owned)
            .or_else(|| gpu_labels.get(id).cloned());
        row["gpu_assignment"] = json!(assignment);
        row["gpu"] = json!(gpu_index(assignment.as_deref()));
        report.workers.push(row);
    }
}

/// Poll one host's endpoints under its own deadline, independent of sibling
/// hosts, so a slow or failed peer cannot starve this host's results.
fn poll_host(
    i: usize,
    config: FleetConfig,
    cli: Arc<Cli>,
    paths: &[&str; 3],
) -> [Option<Result<Value>>; 4] {
    let (tx, rx) = mpsc::channel();
    let mut parts: [Option<Result<Value>>; 4] = Default::default();

    let gpu_tx = tx.clone();
    let config_gpu = config.clone();
    thread::spawn(move || {
        let _ = gpu_tx.send((3, gpu(i, &config_gpu)));
    });

    let gateway_tx = tx.clone();
    // Own the path strings so they can cross the `'static` thread boundary.
    let owned_paths = [paths[0].to_string(), paths[1].to_string(), paths[2].to_string()];
    let config_gw = config.clone();
    thread::spawn(move || {
        match gateway(i, &config_gw, &cli) {
            Ok(client) => {
                let client = Arc::new(client);
                for (n, path) in owned_paths.iter().enumerate() {
                    let (path_tx, client) = (gateway_tx.clone(), client.clone());
                    let path = path.clone();
                    thread::spawn(move || {
                        let _ = path_tx.send((n, client.get(path.as_str())));
                    });
                }
            }
            Err(e) => {
                let _ = gateway_tx.clone().send((0, Err(e)));
            }
        }
    });

    drop(tx);
    let deadline = Instant::now() + LIMIT;
    while let Ok((index, result)) =
        rx.recv_timeout(deadline.saturating_duration_since(Instant::now()))
    {
        if index < 4 {
            parts[index] = Some(result);
        }
    }
    parts
}

fn poll(
    config: &FleetConfig,
    cli: Arc<Cli>,
    windows: &mut [Window],
    gpu_cache: &mut GpuCache,
) -> Report {
    const PATHS: [&str; 3] = ["/health?strict=true", "/metrics", "/aiops/incidents"];
    let mut report = Report::default();

    let handles: Vec<_> = (0..config.hosts.len())
        .map(|i| {
            let cli = cli.clone();
            let config = config.clone();
            thread::spawn(move || poll_host(i, config, cli, &PATHS))
        })
        .collect();
    let mut host_results = Vec::with_capacity(handles.len());
    for handle in handles {
        host_results.push(handle.join().expect("host poll thread panicked"));
    }

    for (i, mut chunk) in host_results.into_iter().enumerate() {
        let host = &config.hosts[i].name;
        let no_extra = !chunk[1..3].iter().any(|r| matches!(r, Some(Ok(_))));
        let live_gpu = chunk[3].as_ref().and_then(|r| r.as_ref().ok()).cloned();
        let mut take = |n: usize, name: &str| -> Option<Value> {
            match chunk[n].take() {
                Some(Ok(v)) => Some(v),
                Some(Err(e)) => {
                    report.errors.push(format!("{host} {name}: {e}"));
                    None
                }
                None => {
                    report.errors.push(format!("{host} {name} timeout"));
                    None
                }
            }
        };
        let health = take(0, "gateway");
        let (text, incidents) = if health.is_none() && no_extra {
            (None, None)
        } else {
            (take(1, "metrics"), take(2, "incidents"))
        };
        let mut cards = take(3, "GPU");
        let mut gpu_stale = false;
        if cards.is_none() {
            if let Some((ts, body)) = gpu_cache.entries.get(&i) {
                if Instant::now().duration_since(*ts) <= GPU_CACHE_TTL {
                    cards = Some(body.clone());
                    gpu_stale = true;
                }
            }
        }
        if let Some(body) = &live_gpu {
            gpu_cache.entries.insert(i, (Instant::now(), body.clone()));
        } else if cards.is_none() {
            gpu_cache.entries.remove(&i);
        }
        report
            .aiops
            .push(incident_state(host, health.as_ref(), incidents.as_ref()));
        let state = report.aiops.last_mut().unwrap();
        state["http_rtt_ms"] = health
            .as_ref()
            .map(|v| v["http_rtt_ms"].clone())
            .unwrap_or_default();
        let metric_text = match &text {
            Some(Value::String(text)) => Some(text.as_str()),
            _ => None,
        };
        let gpu_labels = metric_text.map(worker_gpu_labels).unwrap_or_default();
        if let Some(body) = health {
            workers(host, &body, &gpu_labels, &mut report);
        }
        if let Some(Value::String(text)) = text {
            let (routes, ttft) = metrics(host, &text, &mut windows[i], Instant::now());
            report.aiops[i]["tls_days"] = routes["tls_days"].clone();
            report.routing.push(routes);
            for w in report.workers.iter_mut().filter(|w| w["host"] == *host) {
                let model = w["public_model_id"]
                    .as_str()
                    .or_else(|| w["model"].as_str())
                    .unwrap_or("");
                let recent = ttft.recent.get(model);
                let lifetime = ttft.lifetime.get(model);
                w["ttft_p95_s"] = json!(recent);
                w["ttft_lifetime_p95_s"] = json!(lifetime);
                w["itl"] = json!(ttft.itl.get(w["id"].as_str().unwrap_or("")));
            }
        }
        if let Some(body) = cards {
            match gauges(host, body, gpu_stale) {
                Ok(rows) => report.gpus.extend(rows),
                Err(_) => report.errors.push(format!("{host} GPU incomplete")),
            }
        }
    }
    report
}

// Transfer only the public report schema. No gateway credentials or remote shell
// arguments are derived from telemetry. Atomic rename keeps readers on whole frames.
fn deliver(ip: &str, data: &[u8]) -> Result<()> {
    use std::io::Write;
    let script = r#"set -eu
        umask 077
        mkdir -p .config/vllm-top
        cd .config/vllm-top
        tmp=$(mktemp .fleet.XXXXXXXX)
        trap 'rm -f "$tmp"' EXIT
        cat > "$tmp"
        mv -f "$tmp" fleet.json"#;
    let mut child = Command::new("timeout")
        .args([
            "-k",
            "1",
            "3",
            "ssh",
            "-T",
            "-oBatchMode=yes",
            "-oStrictHostKeyChecking=yes",
            "-oConnectTimeout=2",
            ip,
            script,
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    let wrote = child.stdin.take().unwrap().write_all(data);
    ensure!(child.wait()?.success(), "transfer failed");
    Ok(wrote?)
}

fn publish(config: &FleetConfig, cli: Arc<Cli>, mut frames: Frames) -> Result<()> {
    let mut history = History::new();
    while let Some(report) = frames.next(&cli, &mut history)? {
        let data = serde_json::to_vec(&report)?;
        thread::scope(|scope| {
            for host in &config.hosts {
                let ip = host.address.split(':').next().unwrap_or(&host.address);
                let bytes = &data;
                let host_name = host.name.clone();
                scope.spawn(move || {
                    if deliver(ip, bytes).is_err() {
                        eprintln!("{host_name} snapshot delivery failed");
                    }
                });
            }
        });
        thread::sleep(Duration::from_secs(4));
    }
    Ok(())
}

pub fn run(cli: Cli) -> Result<()> {
    let load = fleet_config::load_optional(cli.config.as_deref())?;
    let (mut config, _config_path) = match load {
        Some(pair) => pair,
        None if cli.replay.is_some() || cli.fleet_file.is_some() => (FleetConfig::empty(), None),
        None => anyhow::bail!(
            "no fleet config found; provide --config FILE or create \
             ~/.config/vllm-top/fleet.toml with [[hosts]] gateway endpoints"
        ),
    };
    // --host name=ip_or_url overrides add/replace fleet hosts.
    for override_str in &cli.host {
        let (name, addr) = override_str
            .split_once('=')
            .ok_or_else(|| anyhow::anyhow!("--host requires name=addr format, got {override_str:?}"))?;
        let name = name.trim();
        let addr = addr.trim();
        ensure!(!name.is_empty() && !addr.is_empty(), "empty --host name or address");
        if let Some(existing) = config.hosts.iter_mut().find(|h| h.name == name) {
            existing.address = addr.to_string();
        } else {
            config.hosts.push(fleet_config::FleetHost {
                name: name.to_string(),
                address: addr.to_string(),
                ca_cert: None,
                token_file: None,
            });
        }
    }
    ensure!(
        !config.hosts.is_empty() || cli.replay.is_some() || cli.fleet_file.is_some(),
        "fleet config defines no hosts"
    );
    ensure!(
        cli.urls.is_empty()
            || (cli.urls.len() == config.hosts.len()
                && cli.ca_cert.is_some()
                && cli.token_file.is_some()
                && cli.urls.iter().all(|u| u.starts_with("https://"))),
        "custom fleet URLs require one HTTPS URL per configured host and explicit CA and token files"
    );
    let cli = Arc::new(cli);
    let mut frames = Frames::new(&cli, config.clone())?;
    if cli.publish {
        return publish(&config, cli, frames);
    }
    if cli.once {
        let mut history = History::new();
        let report = frames
            .next(&cli, &mut history)?
            .ok_or_else(|| anyhow::anyhow!("empty replay"))?;
        if cli.json {
            println!("{}", serde_json::to_string(&report)?);
        } else {
            console::once(&report, &history);
        }
        return Ok(());
    }
    let hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        let _ = crate::ui::restore();
        hook(info);
    }));
    let result = console::interactive(cli, frames);
    crate::ui::restore()?;
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stall_requires_continuous_idle_work_and_low_power() {
        let mut h = Trend::default();
        let t = Instant::now();
        for (sec, expected) in [(0, false), (5, false), (15, false), (16, true)] {
            h.record(
                t + Duration::from_secs(sec),
                true,
                Some((9., 2.)),
                Some(12.),
                Some(1.),
            );
            assert_eq!(h.stalled, expected);
        }
        h.record(
            t + Duration::from_secs(17),
            true,
            Some((9., 3.)),
            Some(12.),
            None,
        );
        assert!(!h.stalled);
        assert_eq!(h.decode, Some(1.));
        for sec in 18..90 {
            h.record(
                t + Duration::from_secs(sec),
                true,
                Some((9., 3.)),
                Some(100.),
                None,
            );
        }
        assert!(!h.stalled);
        assert_eq!(h.rates.len(), 60);
        assert_eq!(h.ttft.len(), 60);
    }

    #[test]
    fn graph_preserves_gaps_and_range() {
        assert_eq!(spark(&[Some(0.), Some(1.), None, Some(7.)].into()), " ▂ █");
    }

    #[test]
    fn routing_histogram_and_banner() {
        let (routes, ttft) = metrics(
            "host",
            r#"aihost_auto_route_selections_total{reason="busy",model="m"} 5
aihost_max_tokens_clamped_total 2
aihost_ttft_seconds_bucket{model="m",le="1"} 18
aihost_ttft_seconds_bucket{model="m",le="60"} 20
aihost_ttft_seconds_bucket{model="m",le="+Inf"} 20"#,
            &mut Window::default(),
            Instant::now(),
        );
        assert_eq!(routes["selections"][0]["count"], 5.);
        assert_eq!(routes["max_tokens_clamped_total"], 2.);
        assert_eq!(ttft.lifetime["m"], 30.5);
        let state = incident_state(
            "host",
            Some(&json!({"workers":{"a":{"circuit_breaker":"open"}}})),
            Some(&json!({"incidents":[{"status":"resolved"},{"status":"active"}]})),
        );
        assert_eq!(state["active_incidents"], 1);
        assert_eq!(state["open_breakers"], 1);
    }
}

#[cfg(test)]
mod action_tests {
    use super::*;
    #[test]
    fn only_explicit_yes_can_commit_a_pending_action() {
        use crossterm::event::KeyCode::*;
        for (key, expected) in [
            (Esc, false),
            (Enter, false),
            (Char('n'), false),
            (Char('d'), false),
            (Char('y'), true),
        ] {
            let mut modal = console::Modal::Confirm("drain".into());
            assert_eq!(modal.confirm(key).is_some(), expected);
            assert!(modal.confirm(Char('n')).is_none());
        }
    }
}
