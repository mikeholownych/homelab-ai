use crate::{cli::Cli, config::InstanceDef, metrics::Snapshot, source};
use anyhow::{ensure, Result};
use reqwest::{blocking::Client, redirect::Policy, Certificate};
use serde::Serialize;
use serde_json::{json, Value};
use std::{
    fs,
    process::{Command, Stdio},
    sync::{mpsc, Arc},
    thread,
    time::{Duration, Instant},
};

const LIMIT: Duration = Duration::from_millis(1500);
const HOSTS: [(&str, &str); 2] = [("ai-5820-01", "10.0.8.5"), ("ai-ms-s1-max-01", "10.0.8.6")];
const GIB: u64 = 1 << 30;

#[derive(Default, Serialize)]
struct Report {
    workers: Vec<Value>,
    gpus: Vec<Value>,
    errors: Vec<String>,
}

fn worker(host: &str, id: &str, s: Snapshot) -> Value {
    json!({"host":host,"id":id,"model":s.model,"running":s.running,"waiting":s.waiting,
        "kv_cache_usage":s.has.kv.then_some(s.kv_cache_usage),
        "pool_resident_tokens":s.has.loom_pool.then_some(s.pool_resident_tokens),
        "pool_capacity_tokens":s.has.loom_pool.then_some(s.pool_capacity_tokens),
        "prompt_tokens":s.prompt_tokens,"generation_tokens":s.generation_tokens,
        "cached_tokens":s.prompt_tokens_cached})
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

fn on_host(i: usize) -> bool {
    fs::read_to_string("/etc/hostname")
        .is_ok_and(|s| s.trim().split('.').next() == Some(HOSTS[i].0))
}

// Only fixed commands and inventory addresses go through SSH. Never forward a credential
// in argv, diagnostics or a URL. Bound the child even when the outer poll times out.
fn probe(i: usize, script: &str) -> Result<Vec<u8>> {
    let mut cmd = Command::new("timeout");
    cmd.args(["-k", "0.1", "1.4"]);
    if on_host(i) {
        cmd.args(["sh", "-c", script]);
    } else {
        cmd.args([
            "ssh",
            "-T",
            "-oBatchMode=yes",
            "-oStrictHostKeyChecking=yes",
            "-oConnectTimeout=1",
            HOSTS[i].1,
            script,
        ]);
    }
    let out = cmd.stdin(Stdio::null()).stderr(Stdio::null()).output()?;
    ensure!(out.status.success(), "probe failed");
    Ok(out.stdout)
}

fn file(i: usize, path: &str) -> Result<Vec<u8>> {
    Ok(fs::read(path.replace("{host}", HOSTS[i].0))?)
}

fn health(i: usize, cli: &Cli) -> Result<Value> {
    let (host, ip) = HOSTS[i];
    let dir = format!("evidence/{host}");
    let ca = if let Some(path) = &cli.ca_cert {
        file(i, path)?
    } else {
        let alias = if i == 0 { "t5820" } else { "ms-s1" };
        fs::read(format!("{dir}/gateway-ca.crt"))
            .or_else(|_| {
                fs::read(format!(
                    "/etc/local-ai/orchestrator/clients/{host}/gateway-ca.crt"
                ))
            })
            .or_else(|_| {
                fs::read(format!(
                    "/usr/local/share/ca-certificates/aihost-{alias}-gateway-ca.crt"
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
        file(i, path)?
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
            Err(_) => probe(i, READ_CLIENT)?,
        }
    };
    let token = std::str::from_utf8(&bytes)?.trim();
    ensure!(!token.is_empty(), "empty token");
    let url = cli
        .urls
        .get(i)
        .cloned()
        .unwrap_or_else(|| format!("https://{ip}:8443"));
    let response = client
        .get(format!("{}/health", url.trim_end_matches('/')))
        .bearer_auth(token)
        .send()?;
    ensure!(
        response.status().is_success() || response.status().as_u16() == 503,
        "gateway unavailable"
    );
    Ok(response.json()?)
}

fn gpu(i: usize) -> Result<Value> {
    let kind = if i == 0 { "intel" } else { "amd" };
    let script = format!(
        "python3 - {kind} <<'PY'\n{}\nPY",
        include_str!("fleet_gpu.py")
    );
    Ok(serde_json::from_slice(&probe(i, &script)?)?)
}

fn gauges(i: usize, raw: Value) -> Result<Vec<Value>> {
    let mut rows = vec![];
    for n in 0..(2 - i) {
        let g = &raw[n];
        let mut row = json!({"host":HOSTS[i].0,"gpu":n,"busy_percent":g["busy"]});
        if i == 0 {
            row["device"] = json!("Intel Arc B65");
            row["used_bytes"] = json!(g["memory"]["used_mib"]["tile_0"]["current"]
                .as_f64()
                .map(|v| (v * 1048576.) as u64));
            row["total_bytes"] = json!(32 * GIB);
            row["power_w"] = g["power"]["gpu_power_w"]["tile_0"]["current"].clone();
        } else {
            row["device"] = json!("AMD Strix Halo GTT");
            row["used_bytes"] = g["used"].clone();
            row["total_bytes"] = g["total"].clone();
            row["power_w"] = g["watts"].clone();
            row["loom_cap_bytes"] = json!(49 * GIB);
        }
        ensure!(
            row["used_bytes"].is_number() && row["total_bytes"].is_number(),
            "missing memory"
        );
        rows.push(row);
    }
    Ok(rows)
}

fn workers(i: usize, body: Value, report: &mut Report) {
    let host = HOSTS[i].0;
    let defs: &[(&str, &str, u8)] = if i == 0 {
        &[
            ("b0-live-minicpm5-gpu0", "MiniCPM5 llama.cpp SYCL", 0),
            ("b0-live-strata-deep-worker", "Strata Deep", 1),
        ]
    } else {
        &[("ms-s1-hrx-loom-qwen4", "Qwen4 hrx-loom", 0)]
    };
    for &(id, name, gpu) in defs {
        match source::samples_from_gateway_health(&body, id) {
            Ok(samples) if !samples.is_empty() => {
                let mut row = worker(host, id, Snapshot::extract(&samples));
                row["name"] = json!(name);
                row["gpu"] = json!(gpu);
                if i == 0 && gpu == 0 {
                    // Configured geometry. Gateway reports occupancy, not individual slots.
                    row["slots"] = json!(2);
                    row["context_per_slot"] = json!(65536);
                }
                report.workers.push(row);
            }
            _ => report.errors.push(format!("{host} {id} unavailable")),
        }
    }
}

fn poll(cli: Arc<Cli>) -> Report {
    let deadline = Instant::now() + LIMIT;
    let (tx, rx) = mpsc::channel();
    let mut parts = [None, None, None, None];
    for index in 0..parts.len() {
        let (tx, cli) = (tx.clone(), cli.clone());
        thread::spawn(move || {
            let result = if index % 2 == 0 {
                health(index / 2, &cli)
            } else {
                gpu(index / 2)
            };
            let _ = tx.send((index, result));
        });
    }
    drop(tx);
    while let Ok((index, result)) =
        rx.recv_timeout(deadline.saturating_duration_since(Instant::now()))
    {
        parts[index] = Some(result);
    }
    let mut report = Report::default();
    for (index, part) in parts.into_iter().enumerate() {
        let i = index / 2;
        let component = if index % 2 == 0 { "gateway" } else { "GPU" };
        let reason = match part {
            None => "timeout",
            Some(Err(_)) => "unavailable",
            Some(Ok(body)) if index % 2 == 0 => {
                workers(i, body, &mut report);
                continue;
            }
            Some(Ok(body)) => match gauges(i, body) {
                Ok(rows) => {
                    report.gpus.extend(rows);
                    continue;
                }
                Err(_) => "incomplete",
            },
        };
        report
            .errors
            .push(format!("{} {component} {reason}", HOSTS[i].0));
    }
    report
}

fn render(report: &Report) {
    println!("vllm-top   |   CLUSTER");
    for e in &report.errors {
        println!("! PARTIAL  {e}");
    }
    for w in &report.workers {
        let cache = if w["pool_capacity_tokens"].is_number() {
            format!(
                "Loom pool {}/{}",
                w["pool_resident_tokens"], w["pool_capacity_tokens"]
            )
        } else {
            w["kv_cache_usage"]
                .as_f64()
                .map_or("KV n/a".into(), |v| format!("KV {:.1}%", v * 100.))
        };
        println!(
            "{:<17} GPU{} {:<24} run {} wait {}  {} {}",
            w["host"].as_str().unwrap(),
            w["gpu"],
            w["name"].as_str().unwrap(),
            w["running"],
            w["waiting"],
            cache,
            if w["slots"].is_number() {
                "2 x 65,536"
            } else {
                ""
            }
        );
    }
    for g in &report.gpus {
        let used = g["used_bytes"].as_f64().unwrap() / GIB as f64;
        let total = g["total_bytes"].as_f64().unwrap() / GIB as f64;
        let fmt = |key: &str| g[key].as_f64().map_or("n/a".into(), |v| format!("{v:.1}"));
        let cap = if g["loom_cap_bytes"].is_number() {
            format!("  {:.1}% of 49 GiB cap", used / 49. * 100.)
        } else {
            String::new()
        };
        println!(
            "{:<17} GPU{} {:<20} {used:.2}/{total:.1} GiB  {}%  {} W{cap}",
            g["host"].as_str().unwrap(),
            g["gpu"],
            g["device"].as_str().unwrap(),
            fmt("busy_percent"),
            fmt("power_w")
        );
    }
}

pub fn run(cli: Cli) -> Result<()> {
    ensure!(
        cli.urls.is_empty()
            || (cli.urls.len() == 2
                && cli.ca_cert.is_some()
                && cli.token_file.is_some()
                && cli.urls.iter().all(|u| u.starts_with("https://"))),
        "custom fleet URLs require two HTTPS URLs and explicit CA and token files"
    );
    let cli = Arc::new(cli);
    loop {
        let report = poll(cli.clone());
        if cli.json {
            println!("{}", serde_json::to_string(&report)?);
        } else {
            if !cli.once {
                print!("\x1b[2J\x1b[H");
            }
            render(&report);
        }
        if cli.once {
            return Ok(());
        }
        thread::sleep(Duration::from_millis(cli.poll_ms.unwrap_or(2000).max(200)));
    }
}
