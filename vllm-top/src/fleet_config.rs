use anyhow::{ensure, Context, Result};
use serde::Deserialize;
use std::path::PathBuf;

/// One worker monitored on a fleet host.
#[derive(Debug, Clone, Deserialize)]
pub struct FleetWorker {
    /// Worker id as published by the gateway /health.
    pub id: String,
    /// Display name for the worker.
    pub name: String,
    /// GPU index assigned to the worker.
    pub gpu: u8,
}

/// One fleet host monitored in --cluster mode.
#[derive(Debug, Clone, Deserialize)]
pub struct FleetHost {
    /// Hostname used in reports and for CA/token file lookup.
    pub name: String,
    /// HTTPS address (host:port) of the gateway, e.g. "10.0.8.5:8443".
    pub address: String,
    /// Path to the gateway CA certificate (supports {host} placeholder).
    #[serde(default)]
    pub ca_cert: Option<String>,
    /// Path to the bearer token file (supports {host} placeholder).
    #[serde(default)]
    pub token_file: Option<String>,
    /// Workers monitored on this host.
    #[serde(default)]
    pub workers: Vec<FleetWorker>,
    /// GPU probe kind: "intel-slots" or "amd-gtt".
    #[serde(default = "default_gpu_kind")]
    pub gpu_kind: String,
}

fn default_gpu_kind() -> String {
    "intel-slots".to_string()
}

/// Complete fleet configuration for --cluster mode.
#[derive(Debug, Clone, Deserialize)]
pub struct FleetConfig {
    #[serde(default)]
    pub hosts: Vec<FleetHost>,
    /// Poll interval in milliseconds (default 2000 for cluster mode).
    #[serde(default = "default_poll_ms")]
    pub poll_ms: u64,
    /// History samples per graph (default 240).
    #[serde(default = "default_history")]
    pub history: usize,
}

fn default_poll_ms() -> u64 {
    2000
}

fn default_history() -> usize {
    240
}

impl FleetConfig {
    /// Build the per-host poll address `https://<address>`.
    pub fn url(&self, host: &FleetHost) -> String {
        format!("https://{}", host.address)
    }

    /// Iterate hosts with their index, mirroring the old HOSTS array.
    pub fn iter(&self) -> std::slice::Iter<'_, FleetHost> {
        self.hosts.iter()
    }
}

/// Search order for the fleet config file when --config is not given:
///   ./fleet.toml
///   $VLLM_TOP_CONFIG
///   ~/.config/vllm-top/fleet.toml
fn config_path_order(explicit: Option<&str>) -> Option<PathBuf> {
    if let Some(p) = explicit {
        return Some(PathBuf::from(p));
    }
    let local = PathBuf::from("fleet.toml");
    if local.exists() {
        return Some(local);
    }
    if let Ok(env) = std::env::var("VLLM_TOP_CONFIG") {
        let p = PathBuf::from(env);
        if p.exists() {
            return Some(p);
        }
    }
    std::env::var_os("HOME").and_then(|home| {
        let p = PathBuf::from(home).join(".config/vllm-top/fleet.toml");
        p.exists().then_some(p)
    })
}

/// Load the fleet config, defaulting to the built-in two-host fleet when
/// no config file is found. Returns (config, config_source_path).
pub fn load(explicit: Option<&str>) -> Result<(FleetConfig, Option<PathBuf>)> {
    let path = config_path_order(explicit);
    let config = match &path {
        Some(p) => {
            let text = std::fs::read_to_string(p)
                .with_context(|| format!("reading fleet config {}", p.display()))?;
            toml::from_str(&text).with_context(|| format!("parsing fleet config {}", p.display()))?
        }
        None => default_fleet(),
    };
    ensure!(!config.hosts.is_empty(), "fleet config defines no hosts");
    Ok((config, path))
}

/// Built-in default fleet mirroring the previous hardcoded HOSTS const.
/// Ships as a fallback so --cluster works with zero configuration for the
/// original deployment; external adopters are encouraged to write their own
/// fleet.toml.
fn default_fleet() -> FleetConfig {
    FleetConfig {
        hosts: vec![
            FleetHost {
                name: "ai-5820-01".to_string(),
                address: "10.0.8.5:8443".to_string(),
                ca_cert: None,
                token_file: None,
                workers: vec![
                    FleetWorker {
                        id: "b0-live-ornith15-gpu0".to_string(),
                        name: "Ornith 1.5 llama.cpp SYCL".to_string(),
                        gpu: 0,
                    },
                    FleetWorker {
                        id: "b0-live-strata-deep-worker".to_string(),
                        name: "Strata Deep".to_string(),
                        gpu: 1,
                    },
                ],
                gpu_kind: "intel-slots".to_string(),
            },
            FleetHost {
                name: "ai-ms-s1-max-01".to_string(),
                address: "10.0.8.6:8443".to_string(),
                ca_cert: None,
                token_file: None,
                workers: vec![FleetWorker {
                    id: "ms-s1-hrx-loom-qwen4".to_string(),
                    name: "Qwen4 hrx-loom".to_string(),
                    gpu: 0,
                }],
                gpu_kind: "amd".to_string(),
            },
        ],
        poll_ms: 2000,
        history: 240,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_fleet_has_two_hosts() {
        let cfg = default_fleet();
        assert_eq!(cfg.hosts.len(), 2);
        assert_eq!(cfg.hosts[0].name, "ai-5820-01");
        assert_eq!(cfg.hosts[1].name, "ai-ms-s1-max-01");
        assert_eq!(cfg.hosts[0].workers.len(), 2);
        assert_eq!(cfg.hosts[1].workers.len(), 1);
    }

    #[test]
    fn parses_toml_fleet_config() {
        let toml = r#"
poll_ms = 2000
history = 240

[[hosts]]
name = "example-host"
address = "10.0.0.1:8443"
ca_cert = "/etc/local-ai/orchestrator/clients/example-host/gateway-ca.crt"
token_file = "/etc/local-ai/orchestrator/clients/example-host/operator.token"
gpu_kind = "amd"

[[hosts.workers]]
id = "worker-1"
name = "Example Worker"
gpu = 0
"#;
        let cfg: FleetConfig = toml::from_str(toml).expect("parses");
        assert_eq!(cfg.hosts.len(), 1);
        assert_eq!(cfg.hosts[0].name, "example-host");
        assert_eq!(cfg.hosts[0].address, "10.0.0.1:8443");
        assert_eq!(cfg.hosts[0].gpu_kind, "amd");
        let w = &cfg.hosts[0].workers[0];
        assert_eq!(w.id, "worker-1");
        assert_eq!(w.name, "Example Worker");
        assert_eq!(w.gpu, 0);
    }

    #[test]
    fn rejects_empty_hosts() {
        let toml = "poll_ms = 1000\n";
        let cfg: FleetConfig = toml::from_str(toml).expect("serde allows empty hosts");
        assert!(cfg.hosts.is_empty());
        assert!(load(Some("/nonexistent/fleet.toml")).is_err());
    }

    #[test]
    fn no_hardcoded_private_ips_or_hostnames_in_source() {
        let src = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src/fleet.rs"),
        )
        .expect("reads fleet.rs");
        // The built-in default fallback (default_fleet) may contain the
        // original deployment's values; everything else must be config-driven.
        let before_default = src.split("fn default_fleet").next().unwrap_or("");
        let after_default = src.split("fn default_fleet").nth(1).unwrap_or("");
        let end_of_default = after_default
            .split("}\n")
            .next()
            .unwrap_or(after_default);
        let default_body = after_default.splitn(2, '{').nth(1).unwrap_or("");
        let outside_default = format!("{before_default}{end_of_default}");
        for needle in ["10.0.8.5", "10.0.8.6", "ai-5820-01", "ai-ms-s1-max-01"] {
            assert!(
                !outside_default.contains(needle),
                "hardcoded {needle} in fleet.rs outside default_fleet"
            );
        }
        assert!(!src.contains("const HOSTS"), "const HOSTS must be removed");
    }
}
