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

fn execute(cli: &Cli, w: &Value, action: &str) -> Result<String> {
    let i = HOSTS
        .iter()
        .position(|(name, _)| w["host"] == *name)
        .ok_or_else(|| anyhow::anyhow!("unknown host"))?;
    let host = HOSTS[i].0;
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
    let api = gateway(i, cli)?;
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

fn lines(report: &Report, history: &History, selected: usize) -> Vec<Line<'static>> {
    let mut out = vec![Line::from("vllm-top   |   CLUSTER   •   AIOps").bold()];
    for a in &report.aiops {
        let line = Line::from(format!(
            "{}  active incidents {}  open breakers {}  ready {}",
            a["host"].as_str().unwrap(),
            a["active_incidents"],
            a["open_breakers"],
            a["ready"]
        ));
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
            .unwrap()
            .iter()
            .map(|s| {
                format!(
                    "{} / {} {:.0}",
                    s["model"].as_str().unwrap(),
                    s["reason"].as_str().unwrap(),
                    s["count"].as_f64().unwrap()
                )
            })
            .collect::<Vec<_>>()
            .join("  ");
        out.push(
            Line::from(format!(
                "engineering/auto  {}  clamps {:.0}  {}",
                r["host"].as_str().unwrap(),
                r["max_tokens_clamped_total"].as_f64().unwrap(),
                clean(&detail)
            ))
            .cyan(),
        );
    }
    for (n, w) in report.workers.iter().enumerate() {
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
        let stalled = w["stalled"] == true;
        let row = Line::from(format!(
            "{} {} GPU{} {} {} {} run {} wait {}  {} {}",
            if n == selected { "▶" } else { " " },
            w["host"].as_str().unwrap(),
            w["gpu"],
            w["name"].as_str().unwrap(),
            if stalled { "STALLED?" } else { "" },
            w["drain"].as_str().unwrap_or("?"),
            w["running"],
            w["waiting"],
            cache,
            if w["slots"].is_number() {
                "2 × 65,536"
            } else {
                ""
            }
        ));
        out.push(if stalled {
            row.red().bold()
        } else if n == selected {
            row.bold()
        } else {
            row
        });
        if let Some(h) = history.get(w["id"].as_str().unwrap()) {
            out.push(
                Line::from(format!(
                    "  TTFT p95 {:>6}s  {}",
                    fmt(&w["ttft_p95_s"]),
                    spark(&h.ttft)
                ))
                .fg(Color::Cyan),
            );
            out.push(
                Line::from(format!(
                    "  Decode {:>6} tok/s  {}",
                    fmt(&w["decode_tok_s"]),
                    spark(&h.rates)
                ))
                .green(),
            );
        }
    }
    for g in &report.gpus {
        let used = g["used_bytes"].as_f64().unwrap() / GIB as f64;
        let total = g["total_bytes"].as_f64().unwrap() / GIB as f64;
        let cap = if g["loom_cap_bytes"].is_number() {
            format!("  {:.1}% of 49 GiB cap", used / 49. * 100.)
        } else {
            String::new()
        };
        out.push(Line::from(format!(
            "{} GPU{} {} {used:.2}/{total:.1} GiB  {}%  {} W{cap}",
            g["host"].as_str().unwrap(),
            g["gpu"],
            g["device"].as_str().unwrap(),
            fmt(&g["busy_percent"]),
            fmt(&g["power_w"])
        )));
    }
    out
}

pub(super) fn once(report: &Report, history: &History) {
    for line in lines(report, history, 0) {
        println!("{line}");
    }
}

fn draw(
    frame: &mut ratatui::Frame,
    report: &Report,
    history: &History,
    selected: usize,
    modal: &Modal,
) {
    let mut content = lines(report, history, selected);
    content.push(Line::from("↑↓ worker   R RCA   d drain/undrain   u preview   q quit").bold());
    frame.render_widget(
        Paragraph::new(content).wrap(Wrap { trim: false }),
        frame.area(),
    );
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

pub(super) fn interactive(cli: Arc<Cli>) -> Result<()> {
    let mut terminal = crate::ui::init()?;
    let mut history = History::new();
    let mut selected = 0;
    let mut modal = Modal::Closed;
    let mut next = Instant::now();
    let mut report = Report::default();
    loop {
        if Instant::now() >= next && !matches!(modal, Modal::Confirm(_)) {
            let previous = report.workers.get(selected).map(|w| w["id"].clone());
            report = poll(cli.clone());
            selected = report
                .workers
                .iter()
                .position(|w| Some(&w["id"]) == previous.as_ref())
                .unwrap_or(0);
            update(&mut report, &mut history);
            next = Instant::now() + Duration::from_millis(cli.poll_ms.unwrap_or(2000).max(200));
        }
        terminal.draw(|f| draw(f, &report, &history, selected, &modal))?;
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
        if key.code == Char('q')
            || (key.code == Char('c') && key.modifiers.contains(KeyModifiers::CONTROL))
        {
            return Ok(());
        }
        match &mut modal {
            Modal::Confirm(_) => {
                if let Some(action) = modal.confirm(key.code) {
                    let result=execute(&cli,&report.workers[selected],&action).unwrap_or_else(|_|{
                        "Action unconfirmed. Check authorization and current state before retrying.".into()
                    });
                    modal = Modal::View(clean(&result), 0);
                    next = Instant::now();
                }
            }
            Modal::View(_, offset) => match key.code {
                Esc | Char('R') => modal = Modal::Closed,
                Up => *offset = offset.saturating_sub(1),
                Down => *offset = offset.saturating_add(1),
                PageUp => *offset = offset.saturating_sub(10),
                PageDown => *offset = offset.saturating_add(10),
                Home => *offset = 0,
                _ => {}
            },
            Modal::Closed => match key.code {
                Up => selected = selected.saturating_sub(1),
                Down if selected + 1 < report.workers.len() => selected += 1,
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
                .draw(|f| draw(f, &report, &history, 0, &modal))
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
