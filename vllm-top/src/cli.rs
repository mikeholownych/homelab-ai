use crate::config::SourceKind;
use clap::Parser;

#[derive(clap::ValueEnum, Debug, Clone, Copy, Default, PartialEq)]
pub enum Theme {
    #[default]
    Default,
    HighContrast,
    Mono,
}

/// btop-style terminal monitor for vLLM usage and performance.
#[derive(Parser, Debug)]
#[command(name = "vllm-top", version, about, long_about = None)]
pub struct Cli {
    /// Monitor both fleet gateways and their GPUs.
    #[arg(long, conflicts_with_all = ["demo", "api_key", "config"])]
    pub cluster: bool,
    /// Read a live controller snapshot (read-only, expires after 15 seconds).
    #[arg(long, conflicts_with_all = ["publish", "demo", "config", "urls", "api_key", "token_file", "ca_cert", "replay"])]
    pub fleet_file: Option<std::path::PathBuf>,
    /// Controller only. Continuously publish fleet telemetry to both consoles over SSH.
    #[arg(long, requires = "cluster", conflicts_with_all = ["once", "replay", "record", "urls"])]
    pub publish: bool,
    /// Play saved fleet JSON or JSONL frames offline.
    #[arg(long, conflicts_with_all = ["record","demo","urls","token_file","ca_cert","api_key","config"])]
    pub replay: Option<std::path::PathBuf>,
    /// Write fleet snapshots to a new private JSONL file.
    #[arg(long, requires = "cluster")]
    pub record: Option<std::path::PathBuf>,
    /// Fleet console palette.
    #[arg(long, value_enum, default_value_t=Theme::Default)]
    pub theme: Theme,
    /// Emit a machine-readable snapshot.
    #[arg(long, requires = "once", conflicts_with = "demo")]
    pub json: bool,
    /// Pinned fleet CA file (supports {host}).
    #[arg(long, requires = "cluster")]
    pub ca_cert: Option<String>,
    /// Fleet bearer credential file (supports {host}).
    #[arg(long, requires = "cluster")]
    pub token_file: Option<String>,
    /// Add/override a fleet host as name=ip_or_url (repeatable). Requires --cluster.
    #[arg(long, requires = "cluster", value_name = "HOST=ADDR")]
    pub host: Vec<String>,

    /// Endpoint to monitor: a vLLM server URL (direct) or a Prometheus base URL.
    /// Repeat the flag to monitor several instances.
    #[arg(short = 'u', long = "url", value_name = "URL")]
    pub urls: Vec<String>,

    /// Source kind for every --url given on the command line
    #[arg(long, value_enum, default_value_t = SourceKind::Direct)]
    pub kind: SourceKind,

    /// API key for every --url given on the command line, and for a
    /// locally discovered instance. Falls back to VLLM_API_KEY if unset.
    #[arg(long, value_name = "KEY")]
    pub api_key: Option<String>,

    /// TOML config file. Defaults to ./vllm-top.toml then
    /// ~/.config/vllm-top/config.toml when omitted.
    #[arg(short, long, value_name = "FILE")]
    pub config: Option<String>,

    /// Poll interval in milliseconds (min 200)
    #[arg(long, value_name = "MS")]
    pub poll_ms: Option<u64>,

    /// Number of history samples kept per graph (min 16)
    #[arg(long, value_name = "N")]
    pub history: Option<usize>,

    /// Fetch once, print a text summary and exit (no TUI)
    #[arg(long)]
    pub once: bool,

    /// Render a single frame with synthetic data to stdout (UI preview)
    #[arg(long)]
    pub demo: bool,

    /// Seconds between local rediscovery scans for inference servers that
    /// appear or disappear while the console runs (0 disables rescanning).
    #[arg(long, value_name = "SECS", default_value_t = 5)]
    pub rediscover: u64,

    /// Listening port the discovery scan never probes, in addition to the
    /// built-in non-inference ports (22, 53, 631, 9100). Repeatable.
    #[arg(long = "ignore-port", value_name = "PORT")]
    pub ignore_ports: Vec<u16>,
}
