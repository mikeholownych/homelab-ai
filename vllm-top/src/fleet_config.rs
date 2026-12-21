use anyhow::{ensure, Context, Result};
use serde::Deserialize;
use std::path::PathBuf;

/// One gateway host monitored in --cluster mode.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FleetHost {
    /// Hostname used in reports and for CA/token file lookup.
    pub name: String,
    /// HTTPS address (host:port) of the gateway.
    pub address: String,
    /// Path to the gateway CA certificate (supports {host} placeholder).
    #[serde(default)]
    pub ca_cert: Option<String>,
    /// Path to the bearer token file (supports {host} placeholder).
    #[serde(default)]
    pub token_file: Option<String>,
}

/// Complete fleet configuration for --cluster mode.
///
/// Workers, GPUs, models, pools and engines are discovered live from each
/// gateway's HTTP API. Configuration is limited to connection endpoints and
/// polling cadence so promotion or failover never requires a config edit.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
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

    /// Iterate hosts with their index.
    pub fn iter(&self) -> std::slice::Iter<'_, FleetHost> {
        self.hosts.iter()
    }

    /// Empty config for offline replay and managed read-only feeds.
    pub fn empty() -> Self {
        Self { hosts: Vec::new(), poll_ms: default_poll_ms(), history: default_history() }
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

/// Load the endpoint-only fleet config if one can be found.
pub fn load_optional(explicit: Option<&str>) -> Result<Option<(FleetConfig, Option<PathBuf>)>> {
    let Some(path) = config_path_order(explicit) else {
        return Ok(None);
    };
    let text = std::fs::read_to_string(&path)
        .with_context(|| format!("reading fleet config {}", path.display()))?;
    let config: FleetConfig = toml::from_str(&text)
        .with_context(|| format!("parsing fleet config {}", path.display()))?;
    ensure!(!config.hosts.is_empty(), "fleet config defines no hosts");
    for host in &config.hosts {
        ensure!(!host.name.trim().is_empty(), "fleet host name must not be empty");
        ensure!(!host.address.trim().is_empty(), "fleet host address must not be empty");
    }
    let unique: std::collections::BTreeSet<_> = config.hosts.iter().map(|h| &h.name).collect();
    ensure!(unique.len() == config.hosts.len(), "fleet host names must be unique");
    Ok(Some((config, Some(path))))
}

/// Load the endpoint-only fleet config. Returns (config, config_source_path).
pub fn load(explicit: Option<&str>) -> Result<(FleetConfig, Option<PathBuf>)> {
    load_optional(explicit)?.ok_or_else(|| {
        anyhow::anyhow!(
            "no fleet config found; provide --config FILE or create \
             ~/.config/vllm-top/fleet.toml with [[hosts]] gateway endpoints"
        )
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_endpoint_only_fleet_config() {
        let toml = r#"
poll_ms = 2000
history = 240

[[hosts]]
name = "host-a"
address = "gateway-a.example:8443"
ca_cert = "/etc/local-ai/orchestrator/clients/{host}/gateway-ca.crt"
token_file = "/etc/local-ai/orchestrator/clients/{host}/operator.token"

[[hosts]]
name = "host-b"
address = "gateway-b.example:8443"
"#;
        let cfg: FleetConfig = toml::from_str(toml).expect("parses");
        assert_eq!(cfg.hosts.len(), 2);
        assert_eq!(cfg.poll_ms, 2000);
        assert_eq!(cfg.history, 240);
        assert_eq!(cfg.hosts[0].name, "host-a");
        assert_eq!(cfg.hosts[0].address, "gateway-a.example:8443");
        assert!(cfg.hosts[1].ca_cert.is_none());
    }

    #[test]
    fn rejects_static_workers_gpus_and_gpu_kind_blocks() {
        for extra in [
            "gpu_kind = \"intel-slots\"\n",
            "[[hosts.workers]]\nid = \"worker-a\"\nname = \"model-x\"\ngpu = 0\n",
        ] {
            let toml = format!(
                "[[hosts]]\nname = \"host-a\"\naddress = \"gateway-a.example:8443\"\n{extra}"
            );
            assert!(toml::from_str::<FleetConfig>(&toml).is_err(), "{extra}");
        }
        let toml = "[[hosts]]\nname = \"host-a\"\naddress = \"gateway-a.example:8443\"\ngpus = [0, 1]\n";
        assert!(toml::from_str::<FleetConfig>(toml).is_err());
    }

    #[test]
    fn rejects_empty_hosts_and_missing_config() {
        let toml = "poll_ms = 1000\n";
        let cfg: FleetConfig = toml::from_str(toml).expect("serde allows empty hosts");
        assert!(cfg.hosts.is_empty());
        assert!(load(Some("/nonexistent/fleet.toml")).is_err());
    }

    #[test]
    fn no_hardcoded_worker_models_gpus_or_private_hosts_in_fleet_source() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
        let mut text = String::new();
        for path in [
            "src/fleet.rs",
            "src/fleet_config.rs",
            "src/fleet/telemetry.rs",
            "src/fleet/console.rs",
            "src/fleet/console/dashboard.rs",
            "src/fleet_gpu.py",
            "fleet.example.toml",
        ] {
            let raw = std::fs::read_to_string(root.join(path)).unwrap_or_default();
            let cut = ["#[cfg(test)]", "#[test]"]
                .iter()
                .filter_map(|marker| raw.find(marker))
                .min()
                .unwrap_or(raw.len());
            text.push_str(&raw[..cut]);
        }
        for needle in [
            "minicpm5",
            "ornith15",
            "b0-live-",
            "ms-s1-hrx",
            "ai-5820-01",
            "ai-ms-s1-max-01",
            "10.0.8.5",
            "10.0.8.6",
            "engineering/auto",
            "engineering/qwen4",
            "Qwen4",
            "Strata Deep",
            "Ornith 1.5",
            "gpu_kind",
        ] {
            assert!(!text.contains(needle), "hardcoded {needle} remains");
        }
    }
}
