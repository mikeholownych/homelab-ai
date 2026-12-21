use super::*;
use crossterm::event::{self, Event, KeyCode, KeyEventKind, KeyModifiers};
use ratatui::{
    layout::Margin,
    style::{Color, Stylize},
    text::Line,
    widgets::{Block, Clear, Paragraph, Wrap},
};

pub(super) enum Modal {
    Closed,
    Confirm(String),
    View(String, u16),
}

impl Modal {
    pub(super) fn confirm(&mut self, key: KeyCode) -> Option<String> {
        if let Self::Confirm(action) = std::mem::replace(self, Self::Closed) {
            if key == KeyCode::Char('y') {
                return Some(action);
            }
        }
        None
    }
}

fn brief() -> Result<String> {
    let file = fs::read_dir("/var/log/local-ai/rca")?
        .flatten()
        .filter(|f| {
            f.file_type().is_ok_and(|t| t.is_file())
                && f.file_name()
                    .to_str()
                    .is_some_and(|n| n.starts_with("RCA-") && n.ends_with(".md"))
        })
        .max_by_key(|f| f.metadata().and_then(|m| m.modified()).ok())
        .ok_or_else(|| anyhow::anyhow!("no RCA"))?;
    Ok(fs::read_to_string(file.path())?)
}

fn execute(cli: &Cli, config: &FleetConfig, w: &Value, action: &str) -> Result<String> {
    let i = config
        .hosts
        .iter()
        .position(|h| w["host"] == *h.name)
        .ok_or_else(|| anyhow::anyhow!("unknown host"))?;
    let host = &config.hosts[i].name;
    let id = w["id"].as_str().unwrap();
    if action == "preview" {
        ensure!(
            cli.urls.is_empty(),
            "custom targets do not support controller preview"
        );
        // Resolve a checkout build relative to the executable, never the launch directory.
        let exe = std::env::current_exe()?;
        let program = exe
            .ancestors()
            .find(|dir| dir.ends_with("vllm-top/target"))
            .map(|dir| dir.join("../../scripts/aiops-remediate"))
            .filter(|path| path.is_file())
            .unwrap_or_else(|| "aiops-remediate".into());
        let out = Command::new("timeout")
            .args(["-k", "1", "15"])
            .arg(program)
            .args(["--dry-run", "--host", host])
            .stdin(Stdio::null())
            .output()?;
        let mut text = format!("Dry run for {host} ({})", out.status);
        for line in String::from_utf8_lossy(&out.stdout).lines() {
            if let Ok(item) = serde_json::from_str::<Value>(line) {
                text.push_str(&format!(
                    "\n{}  {}  {}",
                    item["incident_id"], item["action"], item["outcome"]
                ));
            } else if line.starts_with("GET /aiops/incidents HTTP 200 | ") {
                text.push_str(&format!("\n{line}"));
            }
        }
        return Ok(text);
    }
    let (before, after) = match action {
        "drain" => ("active", "drained"),
        "undrain" => ("drained", "active"),
        _ => anyhow::bail!("invalid action"),
    };
    let api = gateway(i, config, cli)?;
    let current = api.get("/health?strict=true")?;
    ensure!(
        current["workers"][id]["drain"]["state"] == before,
        "state changed"
    );
    let response = api
        .client
        .post(format!("{}/admin/workers/{id}/{action}", api.url))
        .bearer_auth(&api.token)
        .json(&json!({}))
        .send()?;
    ensure!(response.status().is_success(), "admin request failed");
    let body: Value = response.json()?;
    ensure!(
        body["status"] == after && body["worker_id"] == id,
        "unexpected result"
    );
    Ok(format!("{host} / {id} is {after}"))
}

fn clean(text: &str) -> String {
    let mut hidden = false;
    text.lines()
        .map(|line| {
            let lower = line.to_ascii_lowercase();
            if lower.contains("begin ") && lower.contains("private key") {
                hidden = true;
            }
            let redact = hidden || lower.contains("bearer ") || lower.contains("authorization:");
            if lower.contains("end ") && lower.contains("private key") {
                hidden = false;
            }
            if redact {
                "[redacted]".into()
            } else {
                line.chars().filter(|c| !c.is_control()).collect::<String>()
            }
        })
        .collect::<Vec<_>>()
        .join("\n")
}

fn fmt(v: &Value) -> String {
    v.as_f64().map_or("—".into(), |x| format!("{x:.2}"))
}

use crate::cli::Theme;

fn thousands(n: u64) -> String {
    if n < 1000 {
        n.to_string()
    } else {
        format!("{},{:03}", thousands(n / 1000), n % 1000)
    }
}

fn slot_bar(slot: &Value) -> String {
    let used = slot["used_tokens"].as_u64().unwrap_or_default();
    let capacity = slot["capacity"].as_u64().unwrap_or_default();
    if capacity == 0 {
        return "Slot unavailable".into();
    }
    let ratio = used as f64 / capacity as f64;
    let fill = (10. * ratio).round().min(10.) as usize;
    format!(
        "Slot {}: {} / {} [{:.0}%] {}{}",
        slot["id"],
        thousands(used),
        thousands(capacity),
        ratio * 100.,
        "█".repeat(fill),
        "░".repeat(10 - fill)
    )
}

fn failure_line(v: &Value) -> Option<String> {
    let code = v["status_code"]
        .as_u64()
        .filter(|x| (400..600).contains(x))?;
    let reason = match v["error_code"].as_str() {
        Some(
            s @ ("timeout"
            | "warming"
            | "worker"
            | "invalid_provider_response"
            | "adapter_unavailable"
            | "pre_generation"
            | "provider"
            | "upstream_error"
            | "bad_request"
            | "unauthorized"
            | "forbidden"
            | "too_many_requests"
            | "service_unavailable"
            | "gateway_timeout"
            | "internal_server_error"),
        ) => s,
        _ => "request_failed",
    };
    let stamp = v["timestamp"]
        .as_str()
        .and_then(|s| s.parse::<toml::value::Datetime>().ok())
        .map(|v| v.to_string())
        .unwrap_or_default();
    let worker = v["worker_id"]
        .as_str()
        .filter(|s| {
            matches!(
                *s,
                "b0-live-ornith15-gpu0"
                    | "b0-live-strata-deep-worker"
                    | "ms-s1-hrx-loom-qwen4"
                    | "ms-s1-hrx-loom-qwen4-peer"
            )
        })
        .unwrap_or("gateway");
    Some(format!("{stamp}  HTTP {code}  {reason}  {worker}"))
}

fn failures() -> Result<String> {
    let mut files: Vec<_> = fs::read_dir("/var/log/local-ai/failures")?
        .flatten()
        .filter(|f| {
            f.file_type().is_ok_and(|t| t.is_file())
                && f.file_name()
                    .to_str()
                    .is_some_and(|n| n.starts_with("failure-") && n.ends_with(".json"))
                && f.metadata().is_ok_and(|m| m.len() <= 4096)
        })
        .collect();
    files.sort_by_key(|f| std::cmp::Reverse(f.metadata().and_then(|m| m.modified()).ok()));
    let rows: Vec<_> = files
        .iter()
        .take(50)
        .filter_map(|f| failure_line(&serde_json::from_slice(&fs::read(f.path()).ok()?).ok()?))
        .collect();
    Ok(if rows.is_empty() {
        "No recent failure traces".into()
    } else {
        rows.join("\n")
    })
}

mod dashboard;

struct View {
    boxes: crate::app::BoxVisibility,
    feed: bool,
    filter: String,
    editing: bool,
    selected: usize,
    pin: Option<usize>,
    frozen: bool,
    ms: u64,
    theme: Theme,
    replay: bool,
}
impl Default for View {
    fn default() -> Self {
        Self {
            boxes: Default::default(),
            feed: false,
            filter: String::new(),
            editing: false,
            selected: 0,
            pin: None,
            frozen: false,
            ms: 2000,
            theme: Theme::Default,
            replay: false,
        }
    }
}
impl View {
    fn control(&mut self, key: char, count: usize) {
        match key {
            '1'..='9' => {
                let n = key as usize - '1' as usize;
                if n < count {
                    self.selected = n;
                    self.pin = if self.pin == Some(n) { None } else { Some(n) };
                }
            }
            '0' => self.pin = None,
            ' ' => self.frozen = !self.frozen,
            '+' => self.ms = (self.ms / 2).max(200),
            '-' => self.ms = (self.ms * 2).min(60000),
            _ => {}
        }
    }
}

fn format_lines(report: &Report, history: &History, view: &View, width: u16) -> Vec<Line<'static>> {
    let narrow = width < 100;
    let mut out = vec![Line::from(format!(
        "vllm-top v{} | CLUSTER • AIOps  {}ms {:6} {}",
        env!("CARGO_PKG_VERSION"),
        view.ms,
        if view.frozen { "FROZEN" } else { "" },
        if view.replay { "REPLAY" } else { "" }
    ))
    .bold()];
    for a in &report.aiops {
        let host = a["host"].as_str().unwrap_or("?");
        let line = Line::from(if narrow {
            format!(
                "{host} incidents {} breakers {} ready {}",
                a["active_incidents"], a["open_breakers"], a["ready"]
            )
        } else {
            format!(
                "{host}  active incidents {}  open breakers {}  ready {}",
                a["active_incidents"], a["open_breakers"], a["ready"]
            )
        });
        out.push(
            if a["active_incidents"] != 0 || a["open_breakers"] != 0 || a["ready"] != true {
                line.yellow().bold()
            } else {
                line.green()
            },
        );
    }
    for e in &report.errors {
        out.push(Line::from(format!("! PARTIAL  {e}")).red());
    }
    for r in &report.routing {
        let detail = r["selections"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|s| {
                format!(
                    "{} / {} {:.0}",
                    s["model"].as_str().unwrap_or("?"),
                    s["reason"].as_str().unwrap_or("?"),
                    s["count"].as_f64().unwrap_or_default()
                )
            })
            .collect::<Vec<_>>()
            .join("  ");
        out.push(
            Line::from(format!(
                "engineering/auto  {}  clamps {:.0}  {}",
                r["host"].as_str().unwrap_or("?"),
                r["max_tokens_clamped_total"].as_f64().unwrap_or_default(),
                clean(&detail)
            ))
            .cyan(),
        );
    }
    for (n, w) in report.workers.iter().enumerate() {
        if view.pin.is_some_and(|p| p != n) {
            continue;
        }
        let focused = n == view.selected;
        let stalled = w["stalled"] == true;
        let name = w["name"]
            .as_str()
            .or_else(|| w["id"].as_str())
            .unwrap_or("?");
        let age = w["age_s"]
            .as_u64()
            .map(|v| format!(" Age {v}s"))
            .unwrap_or_default();
        let prefix = if view.pin == Some(n) {
            "◆"
        } else if focused {
            "▶"
        } else {
            " "
        };
        let addr = if narrow {
            String::new()
        } else {
            format!("{} GPU{} ", w["host"].as_str().unwrap_or("?"), w["gpu"])
        };
        let row = Line::from(format!(
            "{prefix}{} {addr}{name} {} {} run {} wait {}{age}",
            n + 1,
            if stalled { "STALLED?" } else { "" },
            w["drain"].as_str().unwrap_or("?"),
            w["running"],
            w["waiting"]
        ));
        out.push(if stalled {
            row.red().bold()
        } else if focused {
            row.bold()
        } else {
            row
        });
        if !narrow || focused {
            let cache = if w["pool_capacity_tokens"].is_number() {
                format!(
                    "pool {}/{}",
                    w["pool_resident_tokens"], w["pool_capacity_tokens"]
                )
            } else {
                w["kv_cache_usage"]
                    .as_f64()
                    .map_or("KV n/a".into(), |v| format!("KV {:.1}%", v * 100.))
            };
            let reuse = w["cache_hit_ratio"]
                .as_f64()
                .map_or("—".into(), |v| format!("{:.1}%", v * 100.));
            out.push(Line::from(format!("   {cache}   Cache {reuse}")));
            if let Some(slots) = w["slot_fill"].as_array() {
                for slot in slots {
                    out.push(Line::from(format!("   {}", slot_bar(slot))));
                }
            } else if w["slots"].is_number() {
                out.push(Line::from("   Slot readings unavailable"));
            }
        }
        if let Some(h) = history.get(w["id"].as_str().unwrap_or("")) {
            let size = usize::from(width.saturating_sub(25)).min(60);
            for (label, key, series) in [
                ("TTFT p95 s", "ttft_p95_s", &h.ttft),
                ("Decode tok/s", "decode_tok_s", &h.rates),
            ] {
                let value = w[key].as_f64();
                let warn = value.is_some_and(|v| {
                    if key == "ttft_p95_s" {
                        v >= 2.
                    } else {
                        w["active_work"].as_f64().unwrap_or_default() > 0. && v < 5.
                    }
                });
                let graph = spark(series)
                    .chars()
                    .skip(series.len().saturating_sub(size))
                    .collect::<String>();
                let line = Line::from(format!(
                    " {} {label:12} {:>6}  {graph}",
                    if warn { "!" } else { " " },
                    fmt(&w[key])
                ));
                out.push(if warn {
                    line.yellow().bold()
                } else if value.is_none() {
                    line
                } else {
                    line.green()
                });
            }
        }
    }
    for g in &report.gpus {
        let used = g["used_bytes"].as_f64().unwrap_or_default() / GIB as f64;
        let total = g["total_bytes"].as_f64().unwrap_or_default() / GIB as f64;
        let cap_gib = g["loom_cap_bytes"].as_f64().unwrap_or_default() / GIB as f64;
        let status = cap_status(used / cap_gib).filter(|_| cap_gib > 0.);
        let cap = if cap_gib > 0. {
            format!(
                " {} {:.1}% of {:.0} GiB",
                status.unwrap_or(""),
                used / cap_gib * 100.,
                cap_gib
            )
        } else {
            String::new()
        };
        let warn = format!(
            "{}{}",
            if g["thermal_warning"] == true {
                " THERMAL"
            } else {
                ""
            },
            if g["power_warning"] == true {
                " POWER"
            } else {
                ""
            }
        );
        let host = if narrow {
            ""
        } else {
            g["host"].as_str().unwrap_or("?")
        };
        let line = Line::from(format!(
            "{host} GPU{} {}{warn} {used:.2}/{total:.1} GiB {}% {} W {}°C{cap}",
            g["gpu"],
            g["device"].as_str().unwrap_or("?"),
            fmt(&g["busy_percent"]),
            fmt(&g["power_w"]),
            fmt(&g["temp_c"])
        ));
        out.push(if status == Some("WARN") && warn.is_empty() {
            line.yellow().bold()
        } else if warn.is_empty() && status.is_none() {
            line
        } else {
            line.red().bold()
        });
    }
    for a in &report.aiops {
        let days = report
            .workers
            .iter()
            .filter(|w| w["host"] == a["host"])
            .filter_map(|w| w["qualification_days"].as_i64())
            .min();
        let line = Line::from(format!(
            "{} RTT {} ms  Qual {}d  TLS {}d",
            a["host"].as_str().unwrap_or("?"),
            a["http_rtt_ms"],
            days.map_or("—".into(), |v| v.to_string()),
            a["tls_days"].as_i64().map_or("—".into(), |v| v.to_string())
        ));
        out.push(
            if days.is_some_and(|d| d <= 7) || a["tls_days"].as_i64().is_some_and(|d| d <= 7) {
                line.yellow().bold()
            } else {
                line
            },
        );
    }
    out
}

pub(super) fn once(report: &Report, history: &History) {
    for line in format_lines(report, history, &View::default(), 120) {
        println!("{line}");
    }
}
fn draw(
    frame: &mut ratatui::Frame,
    report: &Report,
    history: &History,
    view: &View,
    modal: &Modal,
) {
    let selected = view.selected;
    if frame.area().width >= 90 && frame.area().height >= 35 {
        dashboard::render(frame, report, history, view);
    } else {
        let mut content = format_lines(report, history, view, frame.area().width);
        let help = if frame.area().width < 100 {
            "1–9 pin  Space pause  s save  +/- speed  f logs  R RCA  q quit"
        } else {
            "1–9 pin  ↑↓ select  Space freeze  s save  +/- speed  f failures  R RCA  d drain  u preview  q quit"
        };
        let mut footer = content.split_off(content.len() - report.aiops.len());
        footer.push(Line::from(help).bold());
        let [body, bottom] = ratatui::layout::Layout::vertical([
            ratatui::layout::Constraint::Min(1),
            ratatui::layout::Constraint::Length(footer.len() as u16),
        ])
        .areas(frame.area());
        frame.render_widget(Paragraph::new(content).wrap(Wrap { trim: false }), body);
        frame.render_widget(Paragraph::new(footer), bottom);
    }
    if view.theme != Theme::Default {
        let buf = frame.buffer_mut();
        for cell in &mut buf.content {
            let alert = matches!(cell.fg, Color::Red | Color::Yellow);
            cell.fg = if view.theme == Theme::Mono {
                Color::Reset
            } else if alert {
                Color::Black
            } else {
                Color::White
            };
            cell.bg = if view.theme == Theme::Mono {
                Color::Reset
            } else if alert {
                Color::Yellow
            } else {
                Color::Black
            };
        }
    }
    let (title, text, offset) = match modal {
        Modal::Closed => return,
        Modal::Confirm(action) => {
            let w = &report.workers[selected];
            (
                "Operator action",
                format!(
                    "{action}  {} / {}\nConfirm action? [y/N]",
                    w["host"].as_str().unwrap(),
                    w["id"].as_str().unwrap()
                ),
                0,
            )
        }
        Modal::View(body, offset) => ("↑↓ PgUp/PgDn scroll   Esc/R close", body.clone(), *offset),
    };
    let area = frame.area().inner(Margin {
        horizontal: 2,
        vertical: 2,
    });
    frame.render_widget(Clear, area);
    frame.render_widget(
        Paragraph::new(text)
            .block(Block::bordered().title(title))
            .wrap(Wrap { trim: false })
            .scroll((offset, 0)),
        area,
    );
}

pub(super) fn interactive(cli: Arc<Cli>, mut frames: Frames) -> Result<()> {
    let mut terminal = crate::ui::init()?;
    let mut history = History::new();
    let mut view = View {
        ms: cli.poll_ms.unwrap_or(2000).clamp(200, 60000),
        theme: cli.theme,
        feed: cli.fleet_file.is_some(),
        replay: cli.replay.is_some(),
        ..View::default()
    };
    let mut ended = false;
    let mut modal = Modal::Closed;
    let mut next = Instant::now();
    let mut report = Report::default();
    let config = frames.config.clone();
    loop {
        if !ended && !view.frozen && Instant::now() >= next && !matches!(modal, Modal::Confirm(_)) {
            let previous = report.workers.get(view.selected).map(|w| w["id"].clone());
            if let Some(frame) = frames.next(&cli, &mut history)? {
                report = frame;
                let found = report
                    .workers
                    .iter()
                    .position(|w| Some(&w["id"]) == previous.as_ref());
                view.selected = found.unwrap_or(0);
                if view.pin.is_some() {
                    view.pin = found;
                }
            } else {
                ended = true;
                view.frozen = true;
            }
            next = Instant::now() + Duration::from_millis(view.ms);
        }
        terminal.draw(|f| draw(f, &report, &history, &view, &modal))?;
        let selected = view.selected;
        if !event::poll(Duration::from_millis(150))? {
            continue;
        }
        let Event::Key(key) = event::read()? else {
            continue;
        };
        if key.kind != KeyEventKind::Press {
            continue;
        }
        use KeyCode::*;
        if view.editing {
            match key.code {
                Esc => {
                    view.filter.clear();
                    view.editing = false;
                }
                Enter => view.editing = false,
                Backspace => {
                    view.filter.pop();
                }
                Char(c) => view.filter.push(c),
                _ => {}
            }
            continue;
        }
        if key.code == Char('q')
            || (key.code == Char('c') && key.modifiers.contains(KeyModifiers::CONTROL))
        {
            return Ok(());
        }
        match &mut modal {
            Modal::Confirm(_) => {
                if let Some(action) = modal.confirm(key.code) {
                    let result = execute(&cli, &config, &report.workers[selected], &action).unwrap_or_else(|_| {
                        "Action unconfirmed. Check authorization and current state before retrying.".into()
                    });
                    modal = Modal::View(clean(&result), 0);
                    next = Instant::now();
                }
            }
            Modal::View(_, offset) => match key.code {
                Esc | Char('R' | 'f') => modal = Modal::Closed,
                Up => *offset = offset.saturating_sub(1),
                Down => *offset = offset.saturating_add(1),
                PageUp => *offset = offset.saturating_sub(10),
                PageDown => *offset = offset.saturating_add(10),
                Home => *offset = 0,
                _ => {}
            },
            Modal::Closed => match key.code {
                Char('/') => view.editing = true,
                F(1) => view.boxes.overview ^= true,
                F(2) => view.boxes.graphs ^= true,
                F(3) => view.boxes.detail ^= true,
                F(4) => view.boxes.instances ^= true,
                F(5) => view.boxes.requests ^= true,
                Char('a') => view.pin = None,
                Char('p') if !ended => view.frozen ^= true,
                Tab | Right | BackTab | Left => {
                    let count = report.workers.len() + 1;
                    let step = if matches!(key.code, Tab | Right) {
                        1
                    } else {
                        count - 1
                    };
                    view.pin = ((view.pin.map_or(0, |i| i + 1) + step) % count).checked_sub(1);
                    view.selected = view.pin.unwrap_or(0);
                }
                Char('?') => {
                    modal = Modal::View(
                        "Tab / arrows   cycle workers     a   aggregate
1–9   pin     0   reset     /   filter instances
F1–F5   overview, graphs, detail, instances, routing
Space / p   freeze     +/-   refresh     s   snapshot
f   failures     R   RCA     q   quit"
                            .into(),
                        0,
                    )
                }
                Up => {
                    view.selected = selected.saturating_sub(1);
                    view.pin = None;
                }
                Down if selected + 1 < report.workers.len() => {
                    view.selected += 1;
                    view.pin = None;
                }
                Char(c @ ('0'..='9' | ' ' | '+' | '-')) => {
                    view.control(c, report.workers.len());
                    if ended {
                        view.frozen = true;
                    }
                    if matches!(c, '+' | '-' | ' ') {
                        next = Instant::now();
                    }
                }
                Char('s') => {
                    modal = Modal::View(
                        frames::export(&report).unwrap_or_else(|_| "Snapshot export failed".into()),
                        0,
                    )
                }
                Char('f') if !view.replay => {
                    modal = Modal::View(
                        failures().unwrap_or_else(|_| "No readable failure traces".into()),
                        0,
                    )
                }
                Char('R' | 'f' | 'd' | 'u') if view.replay => {
                    modal = Modal::View("Offline replay — live logs and actions disabled".into(), 0)
                }
                Char('d' | 'u') if cli.fleet_file.is_some() => {
                    modal = Modal::View("Read-only controller feed".into(), 0)
                }
                Char('d' | 'u') if view.frozen => {
                    modal = Modal::View("Resume live polling before performing actions".into(), 0)
                }
                Char('R') => {
                    modal = Modal::View(
                        clean(&brief().unwrap_or_else(|_| "No readable RCA brief".into())),
                        0,
                    )
                }
                Char('d' | 'u') if !report.workers.is_empty() => {
                    let action = match (key.code, report.workers[selected]["drain"].as_str()) {
                        (Char('u'), _) => "preview",
                        (_, Some("active")) => "drain",
                        (_, Some("drained")) => "undrain",
                        _ => {
                            modal = Modal::View("Unknown drain state".into(), 0);
                            continue;
                        }
                    };
                    modal = Modal::Confirm(action.into());
                }
                _ => {}
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn overlay_scroll_and_incident_banner() {
        let mut terminal =
            ratatui::Terminal::new(ratatui::backend::TestBackend::new(100, 20)).unwrap();
        let mut report = Report::default();
        report
            .aiops
            .push(json!({"host":"test","active_incidents":2,"open_breakers":1,"ready":false}));
        let history = History::new();
        let mut page = |modal: Modal| {
            terminal
                .draw(|f| draw(f, &report, &history, &View::default(), &modal))
                .unwrap();
            terminal
                .backend()
                .buffer()
                .content
                .iter()
                .map(|cell| cell.symbol())
                .collect::<String>()
        };
        assert!(page(Modal::Closed).contains("active incidents 2  open breakers 1"));
        let body = clean("first line\nsecond line\nAuthorization: withheld\n");
        let visible = page(Modal::View(body, 1));
        assert!(visible.contains("second line"));
        assert!(!visible.contains("first line"));
        assert!(!visible.contains("withheld"));
    }
}

#[cfg(test)]
mod batch_three {
    use super::*;
    #[test]
    fn fill_bar_and_failure_allowlist() {
        let line = slot_bar(&json!({"id":0,"used_tokens":32768,"capacity":65536}));
        assert!(line.contains("Slot 0: 32,768 / 65,536 [50%]"));
        assert!(line.contains("█████"));
        let trace = failure_line(
            &json!({"status_code":503,"error_code":"warming","body":"hidden","headers":"hidden"}),
        )
        .unwrap();
        assert!(trace.contains("503") && trace.contains("warming") && !trace.contains("hidden"));
    }

    #[test]
    fn pin_freeze_and_speed() {
        let mut view = View::default();
        view.control('2', 3);
        assert_eq!(view.pin, Some(1));
        view.control('2', 3);
        assert_eq!(view.pin, None);
        view.control(' ', 3);
        assert!(view.frozen);
        let ms = view.ms;
        view.control('+', 3);
        assert!(view.ms < ms);
        view.control('-', 3);
        assert_eq!(ms, view.ms);
    }
}

#[cfg(test)]
mod layout_tests {
    use super::*;
    #[test]
    fn narrow_pin_and_palette_preserve_alert_and_footer() {
        let mut report = Report::default();
        report.aiops.push(json!({"host":"alpha","active_incidents":1,"open_breakers":0,"ready":true,"http_rtt_ms":13,"tls_days":20}));
        report.workers = vec![
            json!({"id":"one","name":"FIRST","host":"alpha"}),
            json!({"id":"two","name":"SECOND","host":"alpha","stalled":true,"qualification_days":5}),
        ];
        for (width, theme) in [(78, Theme::Mono), (120, Theme::HighContrast)] {
            let mut view = View {
                theme,
                ..View::default()
            };
            view.control('2', 2);
            let mut terminal =
                ratatui::Terminal::new(ratatui::backend::TestBackend::new(width, 20)).unwrap();
            terminal
                .draw(|f| draw(f, &report, &History::new(), &view, &Modal::Closed))
                .unwrap();
            let cells = &terminal.backend().buffer().content;
            let text = cells.iter().map(|c| c.symbol()).collect::<String>();
            assert!(
                text.contains("SECOND") && text.contains("STALLED?") && !text.contains("FIRST")
            );
            assert!(text.contains("RTT 13 ms  Qual 5d  TLS 20d"));
            if theme == Theme::Mono {
                assert!(cells
                    .iter()
                    .all(|c| c.fg == Color::Reset && c.bg == Color::Reset));
            } else {
                assert!(cells
                    .iter()
                    .any(|c| c.bg == Color::Yellow && c.fg == Color::Black));
            }
        }
    }
}

#[test]
fn wide_dashboard_preserves_btop_panels_at_console_sizes() {
    let mut r = Report::default();
    for i in 0..3 {
        r.workers
            .push(json!({"id":format!("worker-{i}"),"host":"test","gpu":i}));
    }
    for (width, height) in [(236, 78), (240, 67), (480, 135), (100, 35)] {
        let mut terminal =
            ratatui::Terminal::new(ratatui::backend::TestBackend::new(width, height)).unwrap();
        terminal
            .draw(|f| draw(f, &r, &History::new(), &View::default(), &Modal::Closed))
            .unwrap();
        let b = terminal.backend().buffer();
        let text = b.content.iter().map(|c| c.symbol()).collect::<String>();
        for title in [
            "overview",
            "throughput",
            "kv cache",
            "latency",
            "service",
            "gpu",
            "session",
            "instances",
            "engineering/auto",
            "worker-2",
        ] {
            assert!(text.contains(title), "{width}x{height} missing {title}");
        }
        for y in 2..height - 1 {
            assert!(
                !(0..width).all(|x| b[(x, y)].symbol() == " "),
                "empty row {y}"
            );
            assert_ne!(b[(width - 1, y)].symbol(), " ", "missing right edge at {y}");
        }
    }
}
