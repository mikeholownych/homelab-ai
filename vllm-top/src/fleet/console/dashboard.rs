//! Cluster data in the same btop layout and widgets as the local dashboard.
use super::*;
use crate::ui::{
    chrono_free_clock, compute_layout, draw_throughput_series, gradient_meter, kpi, panel,
    scaled_history,
};
use ratatui::{
    layout::{
        Constraint::{Length, Min, Percentage},
        Layout, Rect,
    },
    style::Style,
    text::Span,
    widgets::{Row, Table},
    Frame,
};

fn name(w: &Value) -> &str {
    w["name"].as_str().or(w["id"].as_str()).unwrap_or("?")
}
fn host(w: &Value) -> &str {
    w["host"].as_str().unwrap_or("?")
}
fn count(v: &Value) -> String {
    v.as_f64().map_or("—".into(), |x| thousands(x as u64))
}
fn pane(f: &mut Frame, area: Rect, title: &str) -> Rect {
    let b = panel(title);
    let inner = b.inner(area);
    f.render_widget(b, area);
    inner
}
fn lines(f: &mut Frame, area: Rect, title: &str, rows: Vec<Line>) {
    f.render_widget(Paragraph::new(rows).block(panel(title)), area);
}

pub(super) fn render(f: &mut Frame, r: &Report, h: &History, v: &View) {
    let area = f.area();
    let extra = u16::from(
        v.boxes.requests
            && r.routing
                .iter()
                .flat_map(|r| r["selections"].as_array().into_iter().flatten())
                .any(|s| bucket(s) == "other" && s["count"].as_f64().unwrap_or_default() > 0.),
    );
    let mut sz = compute_layout(
        area.height - 1 - extra,
        area.width,
        r.workers.len(),
        v.boxes,
    );
    sz.requests += extra;
    if sz.graphs > 0 {
        let n = if v.pin.is_some() {
            1
        } else {
            r.workers.len().max(1)
        };
        let spare = sz.detail.saturating_sub(2 + 5 * n as u16);
        sz.detail -= spare;
        sz.graphs += spare;
    }
    let [top, status, overview, graphs, details, instances, routing, footer] = Layout::vertical([
        Length(1),
        Length(1),
        Length(sz.overview),
        Length(sz.graphs),
        Length(sz.detail),
        Length(sz.instances),
        Length(sz.requests),
        Length(1),
    ])
    .areas(area);
    let mut tabs = vec![
        " vllm-top ".black().on_cyan().bold(),
        " CLUSTER  ".cyan().bold(),
        if v.pin.is_none() {
            " all ".black().on_green()
        } else {
            " all ".gray()
        },
    ];
    for (i, w) in r.workers.iter().enumerate() {
        let tab = Span::raw(format!(" {}:{} ", i + 1, name(w)));
        tabs.push(if w["stalled"] == true {
            tab.on_red().bold()
        } else if v.pin == Some(i) {
            tab.black().on_cyan()
        } else if v.selected == i {
            tab.cyan().bold()
        } else {
            tab.gray()
        });
    }
    let [left, right] = Layout::horizontal([Min(0), Length(35)]).areas(top);
    f.render_widget(Line::from(tabs), left);
    let state = if v.frozen {
        "FROZEN"
    } else if v.replay {
        "REPLAY"
    } else if v.feed {
        "FEED"
    } else {
        "LIVE"
    };
    f.render_widget(
        Line::from(format!(
            "{} │ poll {}ms │ {state} ",
            chrono_free_clock(),
            v.ms
        ))
        .right_aligned()
        .bold(),
        right,
    );
    let mut health = vec![" AIOps  ".cyan().bold()];
    for e in &r.errors {
        health.push(format!("PARTIAL {e}  ").red().bold());
    }
    for a in &r.aiops {
        let s = Span::raw(format!(
            "{}  {}  incidents {}  breakers {}   ",
            host(a),
            if a["ready"] == true {
                "ready"
            } else {
                "unready"
            },
            a["active_incidents"],
            a["open_breakers"]
        ));
        health.push(
            if a["ready"] != true || a["active_incidents"] != 0 || a["open_breakers"] != 0 {
                s.yellow().bold()
            } else {
                s.green()
            },
        );
    }
    f.render_widget(Line::from(health), status);
    let workers: Vec<_> = r
        .workers
        .iter()
        .enumerate()
        .filter(|(i, _)| v.pin.is_none_or(|p| p == *i))
        .map(|(_, w)| w)
        .collect();
    let sum = |key: &str| {
        workers
            .iter()
            .filter_map(|w| w[key].as_f64())
            .reduce(|a, b| a + b)
            .map_or("—".into(), crate::util::fmt_si)
    };
    if sz.overview > 0 {
        let mut spans = kpi(
            "MODEL",
            v.pin
                .and_then(|i| r.workers.get(i))
                .map_or(format!("all · {} workers", workers.len()), |w| {
                    name(w).into()
                }),
            Color::White,
        );
        for (label, key, color) in [
            ("RUN", "running", Color::Green),
            ("WAIT", "waiting", Color::Yellow),
            ("GEN tok/s", "decode_tok_s", Color::Green),
            ("PROMPT tok/s", "prompt_tok_s", Color::Blue),
        ] {
            spans.extend(kpi(label, sum(key), color));
        }
        if let Some(watts) = r
            .gpus
            .iter()
            .filter_map(|g| g["power_w"].as_f64())
            .reduce(|a, b| a + b)
        {
            spans.extend(kpi("GPU PWR", format!("{watts:.1} W"), Color::Cyan));
        }
        lines(f, overview, " overview ", vec![Line::from(spans)]);
    }
    if sz.graphs > 0 {
        let active = workers.iter().any(|w| {
            ["active_work", "decode_tok_s", "prompt_tok_s"]
                .iter()
                .any(|k| w[*k].as_f64().is_some_and(|x| x > 0.))
        });
        let target = if active {
            (graphs.height / 2).clamp(18, 32)
        } else {
            14
        };
        if graphs.height >= target + 8 && !workers.is_empty() && area.width >= 120 {
            let [main, devices] = Layout::vertical([Length(target), Min(8)]).areas(graphs);
            main_panels(f, main, &workers, h);
            let cols = Layout::horizontal(vec![Min(1); workers.len()]).split(devices);
            for (w, col) in workers.iter().zip(cols.iter()) {
                gpu_history(f, *col, w, h);
            }
        } else {
            main_panels(f, graphs, &workers, h);
        }
    }
    if sz.detail > 0 {
        detail(f, details, &workers, r, h);
    }
    if sz.instances > 0 {
        table(f, instances, r, v, h);
    }
    if sz.requests > 0 {
        routes(f, routing, r);
    }
    let mut keys = vec![format!(" vllm-top v{} ", env!("CARGO_PKG_VERSION"))
        .black()
        .on_dark_gray()];
    if v.editing {
        keys.push(format!(" filter: {}_  Enter confirm  Esc clear", v.filter).cyan());
    } else {
        for (key, label) in [
            ("q", "quit"),
            ("Tab", "cycle"),
            ("1-9/a", "instance"),
            ("?", "help"),
            ("F1-5", "boxes"),
            ("/", "filter"),
            ("Space", "freeze"),
            ("s", "save"),
            ("+/-", "speed"),
            ("f", "failures"),
            ("R", "RCA"),
        ] {
            keys.push(format!("  {key} ").cyan().bold());
            keys.push(label.gray());
        }
        if !v.feed && !v.replay {
            keys.push("  d drain  u preview".cyan());
        }
    }
    f.render_widget(Line::from(keys), footer);
}

// Hold each observation for its share of the visible window. Never generate
// intermediate measurements or bridge missing samples with invented values.
fn fit(data: &[f64], width: u16) -> Vec<f64> {
    let n = width as usize;
    if data.len() >= n {
        return data[data.len() - n..].to_vec();
    }
    if data.is_empty() {
        return vec![];
    }
    (0..n).map(|i| data[i * data.len() / n]).collect()
}

fn gpu_history(f: &mut Frame, area: Rect, w: &Value, h: &History) {
    let a = pane(
        f,
        area,
        &format!(" GPU history · {} · GPU{} ", name(w), w["gpu"]),
    );
    let Some(t) = w["id"].as_str().and_then(|id| h.get(id)) else {
        return;
    };
    let rows = Layout::vertical([Length(1), Min(1), Length(1), Min(1)]).split(a);
    for (i, label, ring, unit, scale) in [
        (0, "power", &t.watts, "W", 50.),
        (2, "busy", &t.busy, "%", 100.),
    ] {
        let Some(Some(current)) = ring.back() else {
            f.render_widget(Line::from(format!("{label}  n/a")).dark_gray(), rows[i]);
            continue;
        };
        let data: Vec<_> = ring
            .iter()
            .rev()
            .map_while(|v| *v)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();
        let max = data.iter().copied().fold(0., f64::max);
        let ceiling = if i == 0 {
            (max * 1.2 / scale).ceil().max(1.) * scale
        } else {
            scale
        };
        f.render_widget(
            Line::from(vec![
                format!("{label:<6} {current:5.1} {unit}").bold(),
                format!("   peak {max:.1}   scale {ceiling:.0} {unit}").dark_gray(),
            ]),
            rows[i],
        );
        let plot = rows[i + 1];
        let graph = scaled_history(&fit(&data, plot.width), plot.height as usize, ceiling);
        f.render_widget(Paragraph::new(graph), plot);
    }
}

fn main_panels(f: &mut Frame, area: Rect, workers: &[&Value], h: &History) {
    let [left, right] = Layout::horizontal([Percentage(46), Percentage(54)]).areas(area);
    let a = pane(f, left, " throughput ");
    let rows = Layout::vertical([Length(1), Min(1), Length(1), Min(1)]).split(a);
    let trends: Vec<_> = workers
        .iter()
        .filter_map(|w| h.get(w["id"].as_str()?))
        .collect();
    for (idx, label, color) in [
        (0, "gen tok/s", Color::Green),
        (2, "prompt tok/s", Color::Blue),
    ] {
        let mut data = Vec::new();
        for offset in (1..=60).rev() {
            let sample = trends
                .iter()
                .filter_map(|t| {
                    let ring = if idx == 0 { &t.rates } else { &t.prompts };
                    ring[ring.len().checked_sub(offset)?]
                })
                .reduce(|a, b| a + b);
            if let Some(x) = sample {
                data.push(x);
            }
        }
        if data.is_empty() {
            f.render_widget(
                Line::from(format!("{label}   awaiting samples")).dark_gray(),
                rows[idx],
            );
        } else {
            let plot = rows[idx + 1];
            if data.iter().all(|x| *x == 0.) {
                f.render_widget(
                    Line::from(vec![
                        label.to_owned().fg(color).bold(),
                        "  0   idle".dark_gray(),
                    ]),
                    rows[idx],
                );
                f.render_widget(
                    Line::from("─".repeat(plot.width as usize)).dark_gray(),
                    Rect::new(plot.x, plot.bottom().saturating_sub(1), plot.width, 1),
                );
            } else {
                draw_throughput_series(f, label, color, &fit(&data, plot.width), rows[idx], plot);
            }
        }
    }
    let [cache, latency] = Layout::vertical([Length(7.min(area.height / 2)), Min(1)]).areas(right);
    let mut meters = Vec::new();
    for w in workers {
        let pool = w["pool_resident_tokens"]
            .as_f64()
            .zip(w["pool_capacity_tokens"].as_f64())
            .filter(|(_, c)| *c > 0.)
            .map(|(u, c)| u / c);
        let label = format!(
            "{} {}",
            name(w).split_whitespace().next().unwrap_or("?"),
            if pool.is_some() { "Loom pool" } else { "KV" }
        );
        let label = if pool.is_some() {
            format!(
                "{label} {} / {}",
                count(&w["pool_resident_tokens"]),
                count(&w["pool_capacity_tokens"])
            )
        } else if w["kv_capacity_tokens"].is_number() {
            format!(
                "{label} {} / {}",
                count(&w["kv_used_tokens"]),
                count(&w["kv_capacity_tokens"])
            )
        } else {
            label
        };
        meters.push(if let Some(ratio) = pool.or(w["kv_cache_usage"].as_f64()) {
            gradient_meter(&label, ratio, cache.width.saturating_sub(2))
        } else {
            Line::from(format!("{label} n/a")).dark_gray()
        });
    }
    for slot in workers
        .iter()
        .filter_map(|w| w["slot_fill"].as_array())
        .flatten()
    {
        let used = slot["used_tokens"].as_u64().unwrap_or_default();
        let cap = slot["capacity"].as_u64().unwrap_or_default();
        if cap > 0 {
            meters.push(gradient_meter(
                &format!(
                    "Slot {}: {} / {}",
                    slot["id"],
                    thousands(used),
                    thousands(cap)
                ),
                used as f64 / cap as f64,
                cache.width.saturating_sub(2),
            ));
        }
    }
    lines(f, cache, " kv cache · slots ", meters);
    let a = pane(f, latency, " latency · TTFT p95 (s) · 5m ");
    let [list, plot] = Layout::vertical([Length(workers.len() as u16), Min(0)]).areas(a);
    let mut peak = vec![];
    let mut labels = vec![];
    for w in workers {
        let value = w["ttft_p95_s"].as_f64();
        let mut row = vec![Span::raw(format!(
            "{:<25} {:>6}  ",
            name(w),
            if value.is_none() {
                "no samples".into()
            } else {
                fmt(&w["ttft_p95_s"])
            }
        ))];
        if let Some(t) = w["id"].as_str().and_then(|id| h.get(id)) {
            if let Some(x) = value {
                if t.ttft.iter().flatten().all(|y| (*y - x).abs() < 0.005) {
                    row.push("steady".dark_gray());
                } else {
                    row.push(spark(&t.ttft).cyan());
                }
            }
            for (i, x) in t.ttft.iter().rev().enumerate() {
                if let Some(x) = x {
                    peak.resize(peak.len().max(i + 1), 0f64);
                    peak[i] = peak[i].max(*x);
                }
            }
        }
        let line = Line::from(row);
        labels.push(if value.is_some_and(|x| x >= 2.) {
            line.yellow().bold()
        } else if value.is_some() {
            line.green()
        } else {
            line.dark_gray()
        });
    }
    f.render_widget(Paragraph::new(labels), list);
    peak.reverse();
    if plot.height > 0 && !peak.is_empty() {
        if peak.iter().all(|x| (*x - peak[0]).abs() < 0.005) {
            f.render_widget(
                Line::from("─".repeat(plot.width as usize)).dark_gray(),
                plot,
            );
        } else {
            f.render_widget(
                Paragraph::new(scaled_history(
                    &fit(&peak, plot.width),
                    plot.height as usize,
                    2.,
                )),
                plot,
            );
        }
    }
}

fn gpu_meter(label: &str, value: f64, width: u16) -> Line<'static> {
    let percent = crate::util::fmt_pct(value.clamp(0., 1.));
    let pad = if width >= 45 {
        30usize.saturating_sub(percent.len())
    } else {
        0
    };
    gradient_meter(&format!("{label:<pad$}"), value, width)
}

fn detail(f: &mut Frame, area: Rect, workers: &[&Value], r: &Report, h: &History) {
    let [service, gpu, session] =
        Layout::horizontal([Percentage(31), Percentage(36), Percentage(33)]).areas(area);
    let mut services = vec![];
    let mut cards = vec![];
    let mut totals = vec![];
    let tall = area.height >= 2 + 5 * workers.len() as u16;
    for w in workers {
        let title = Line::from(name(w).to_owned()).cyan().bold();
        services.push(title.clone());
        services.push(Line::from(format!("{} GPU{}", host(w), w["gpu"])));
        let state = format!(
            "{}  run {}  wait {}{}",
            w["drain"].as_str().unwrap_or("—"),
            count(&w["running"]),
            count(&w["waiting"]),
            w["age_s"]
                .as_u64()
                .map_or(String::new(), |s| format!("  Age {s}s"))
        );
        services.push(if w["stalled"] == true {
            Line::from(format!("STALLED? {state}")).red().bold()
        } else {
            Line::from(state).green()
        });
        if tall {
            services
                .push(Line::from(w["public_model_id"].as_str().unwrap_or("—").to_owned()).gray());
            services.push(
                Line::from(format!(
                    "qualification {}d",
                    count(&w["qualification_days"])
                ))
                .dark_gray(),
            );
        }
        totals.push(title);
        totals.push(Line::from(format!(
            "prompt {}   gen {}",
            count(&w["prompt_tokens"]),
            count(&w["generation_tokens"])
        )));
        if let Some(x) = w["cache_hit_ratio"].as_f64() {
            totals.push(gradient_meter("prefix hit", x, session.width - 2));
        } else if w["pool_capacity_tokens"].is_number() {
            totals.push(Line::from(format!(
                "prefix hit · no samples   pool {} / {}",
                count(&w["pool_resident_tokens"]),
                count(&w["pool_capacity_tokens"])
            )));
        } else {
            totals.push(Line::from("prefix hit n/a").dark_gray());
        }
        if tall {
            let graph = w["id"]
                .as_str()
                .and_then(|id| h.get(id))
                .map_or(String::new(), |t| spark(&t.rates));
            let last = w["last_decode_tok_s"]
                .as_f64()
                .or_else(|| h.get(w["id"].as_str()?)?.last_decode);
            let last = match (last, w["decode_avg_tok_s"].as_f64()) {
                (Some(x), _) => format!("last {x:.1}"),
                (_, Some(x)) => format!("avg {x:.1}"),
                _ => "last —".into(),
            };
            let line = Line::from(format!(
                "live {} tok/s  {last} tok/s  {graph}",
                fmt(&w["decode_tok_s"])
            ));
            totals.push(
                if w["active_work"].as_f64().unwrap_or(0.) > 0.
                    && w["decode_tok_s"].as_f64().is_some_and(|x| x < 5.)
                {
                    line.yellow()
                } else {
                    line.green()
                },
            );
        }
        if let Some(g) = r
            .gpus
            .iter()
            .find(|g| g["host"] == w["host"] && g["gpu"] == w["gpu"])
        {
            let warn = if g["thermal_warning"] == true {
                "THERMAL "
            } else if g["power_warning"] == true {
                "POWER "
            } else {
                ""
            };
            let label = Line::from(format!(
                "{warn}gpu{} {} · {}",
                g["gpu"],
                g["device"].as_str().unwrap_or("?"),
                host(g)
            ));
            cards.push(if warn.is_empty() {
                label.cyan().bold()
            } else {
                label.red().bold()
            });
            cards.push(Line::from(format!(
                "{} W   {}°C   {}% busy",
                fmt(&g["power_w"]),
                fmt(&g["temp_c"]),
                fmt(&g["busy_percent"])
            )));
            if let Some((used, total)) = g["used_bytes"]
                .as_f64()
                .zip(g["total_bytes"].as_f64())
                .filter(|(_, x)| *x > 0.)
            {
                let cap = g["loom_cap_bytes"].as_f64();
                let label = format!(
                    "{} {:.2}/{:.1} GiB",
                    if cap.is_some() { "GTT" } else { "VRAM" },
                    used / GIB as f64,
                    total / GIB as f64
                );
                cards.push(gpu_meter(&label, used / total, gpu.width - 2));
                if let Some(limit) = cap.filter(|x| *x > 0.) {
                    let ratio = used / limit;
                    let badge = cap_status(ratio);
                    let cap_gib = limit / GIB as f64;
                    let label = badge.map_or(
                        format!("Loom cap {cap_gib:.0} GiB"),
                        |b| format!("{b} Loom cap {cap_gib:.0} GiB"),
                    );
                    let mut meter = gpu_meter(&label, ratio, gpu.width - 2);
                    if let Some(b) = badge {
                        meter.spans[0].style = Style::default()
                            .fg(if b == "CRIT" {
                                Color::Red
                            } else {
                                Color::Yellow
                            })
                            .bold();
                    }
                    cards.push(meter);
                }
            }
            if tall {
                if let Some(x) = g["busy_percent"].as_f64() {
                    cards.push(gpu_meter("util", x / 100., gpu.width - 2));
                }
            }
        } else {
            cards.push(Line::from(format!("{} GPU unavailable", host(w))).yellow());
        }
    }
    lines(f, service, " service ", services);
    lines(f, gpu, " gpu ", cards);
    lines(f, session, " session · engine totals ", totals);
}

fn table(f: &mut Frame, area: Rect, r: &Report, v: &View, h: &History) {
    let header = Row::new([
        "#",
        "instance",
        "host",
        "gpu",
        "status",
        "run",
        "wait",
        "gen tok/s",
        "TTFT p95",
        "cache",
        "decode history",
    ])
    .white()
    .on_dark_gray()
    .bold();
    let rows = r
        .workers
        .iter()
        .enumerate()
        .filter(|(_, w)| name(w).to_lowercase().contains(&v.filter.to_lowercase()))
        .map(|(i, w)| {
            let stalled = w["stalled"] == true;
            let row = Row::new([
                format!(
                    "{}{}",
                    if v.pin == Some(i) {
                        "◆"
                    } else if i == v.selected {
                        "▶"
                    } else {
                        " "
                    },
                    i + 1
                ),
                name(w).into(),
                host(w).into(),
                count(&w["gpu"]),
                if stalled {
                    "STALLED?".into()
                } else {
                    w["drain"].as_str().unwrap_or("—").into()
                },
                count(&w["running"]),
                count(&w["waiting"]),
                fmt(&w["decode_tok_s"]),
                fmt(&w["ttft_p95_s"]),
                w["cache_hit_ratio"]
                    .as_f64()
                    .map_or("—".into(), crate::util::fmt_pct),
                w["id"]
                    .as_str()
                    .and_then(|id| h.get(id))
                    .map_or(String::new(), |t| {
                        let series = spark(&t.rates);
                        let width = area.width.saturating_sub(100) as usize;
                        let chars: Vec<_> = series.chars().collect();
                        if chars.is_empty() {
                            String::new()
                        } else {
                            (0..width).map(|i| chars[i * chars.len() / width]).collect()
                        }
                    }),
            ]);
            if stalled {
                row.red().bold()
            } else if i == v.selected {
                row.cyan().bold()
            } else {
                row
            }
        });
    f.render_widget(
        Table::new(
            rows,
            [
                Length(3),
                Length(area.width.saturating_sub(83).clamp(10, 26)),
                Length(16),
                Length(3),
                Length(9),
                Length(4),
                Length(4),
                Length(9),
                Length(8),
                Length(6),
                Min(0),
            ],
        )
        .header(header)
        .block(panel(" instances ")),
        area,
    );
}

fn bucket(s: &Value) -> &str {
    s["reason"]
        .as_str()
        .filter(|r| REASONS.contains(r))
        .unwrap_or("other")
}

fn routes(f: &mut Frame, area: Rect, r: &Report) {
    let [left, right] = Layout::horizontal([Percentage(54), Percentage(46)]).areas(area);
    let mut routes = vec![];
    let mut reasons = std::collections::BTreeMap::new();
    let mut ingress = vec![];
    for route in &r.routing {
        let mut total = 0.;
        for s in route["selections"].as_array().into_iter().flatten() {
            let n = s["count"].as_f64().unwrap_or_default();
            total += n;
            *reasons.entry(bucket(s)).or_insert(0.) += n;
        }
        if total > 0.
            || route["max_tokens_clamped_total"]
                .as_f64()
                .unwrap_or_default()
                > 0.
        {
            ingress.push(format!(
                "{}   {total:.0} selections   clamps {}",
                host(route),
                count(&route["max_tokens_clamped_total"])
            ));
        }
    }
    routes.push(
        Line::from(if ingress.is_empty() {
            "No ingress selections".into()
        } else {
            ingress.join("   ")
        })
        .cyan()
        .bold(),
    );
    let total = reasons.values().sum::<f64>().max(1.);
    for reason in REASONS.into_iter().chain(["other"]) {
        let n = reasons.remove(reason).unwrap_or_default();
        if reason == "other" && n == 0. {
            continue;
        }
        routes.push(gradient_meter(
            &format!("{reason:<20} {n:>6.0}"),
            n / total,
            left.width.saturating_sub(2),
        ));
    }
    lines(f, left, " requests · engineering/auto ", routes);
    let mut peers = vec![];
    for a in &r.aiops {
        let tls = a["tls_days"].as_i64();
        peers.push(
            Line::from(format!("{}   RTT {} ms", host(a), count(&a["http_rtt_ms"])))
                .cyan()
                .bold(),
        );
        let cb = match a["open_breakers"].as_u64() {
            Some(0) => "closed".into(),
            Some(n) => format!("{n} open"),
            None => "unknown".into(),
        };
        let line = Line::from(format!(
            "  active {}  queued {}  CB {cb}",
            count(&a["active_work"]),
            count(&a["queued_work"])
        ));
        peers.push(if a["open_breakers"] != 0 {
            line.yellow().bold()
        } else {
            line
        });
        let expiry = Line::from(format!(
            "  TLS {}d",
            tls.map_or("—".into(), |x| x.to_string())
        ));
        peers.push(if tls.is_some_and(|d| d <= 7) {
            expiry.yellow().bold()
        } else {
            expiry
        });
    }
    lines(f, right, " gateway · peers ", peers);
}

#[test]
fn idle_replay_uses_gpu_history_and_keeps_table_compact() {
    let mut r = Report::default();
    r.workers.push(json!({"host":"alpha","id":"mini","gpu":0,"ttft_p95_s":0.97,"decode_tok_s":0.,"prompt_tok_s":0.}));
    r.gpus
        .push(json!({"host":"alpha","gpu":0,"power_w":45,"busy_percent":10}));
    let mut h = History::new();
    for i in 0..16 {
        r.gpus[0]["power_w"] = json!(40 + i);
        replay_history(&r, &mut h);
    }
    let mut terminal = ratatui::Terminal::new(ratatui::backend::TestBackend::new(236, 78)).unwrap();
    terminal
        .draw(|f| render(f, &r, &h, &View::default()))
        .unwrap();
    let b = terminal.backend().buffer();
    let text = b.content.iter().map(|c| c.symbol()).collect::<String>();
    assert!(text.contains("GPU history"));
    assert!(text.contains("steady"));
    assert!(text.contains("idle"));
    let (summary, gpu) = text.split_once("GPU history").unwrap();
    assert!(!summary.contains("⣿⣿⣿"));
    assert!(gpu.contains("⣿⣿⣿") || gpu.contains("███"));
    let header = text.split_once("instance ").unwrap().1;
    assert!(header.find("host").unwrap() < 32);
    r.workers[0]["decode_tok_s"] = json!(20.);
    r.workers[0]["ttft_p95_s"] = json!(1.4);
    replay_history(&r, &mut h);
    terminal
        .draw(|f| render(f, &r, &h, &View::default()))
        .unwrap();
    let b = terminal.backend().buffer();
    let active = b.content.iter().map(|c| c.symbol()).collect::<String>();
    assert!(!active.contains("steady"));
    assert!(active.contains("gen tok/s 20"));
    assert!(active.find("GPU history").unwrap() > summary.len());
    assert_eq!(fit(&[1., 3.], 6), vec![1., 1., 1., 3., 3., 3.]);
}

#[test]
fn compact_idle_view_keeps_both_slots() {
    let mut r = Report::default();
    for id in ["mini", "deep", "loom"] {
        r.workers.push(json!({"id":id}));
    }
    r.workers[0]["slot_fill"] = json!([{"id":0,"capacity":65536},{"id":1,"capacity":65536}]);
    let mut terminal = ratatui::Terminal::new(ratatui::backend::TestBackend::new(240, 67)).unwrap();
    terminal
        .draw(|f| render(f, &r, &History::new(), &View::default()))
        .unwrap();
    let text = terminal
        .backend()
        .buffer()
        .content
        .iter()
        .map(|c| c.symbol())
        .collect::<String>();
    assert!(text.contains("Slot 0") && text.contains("Slot 1"));
}

#[test]
fn ingress_and_idle_turn() {
    let mut t = Trend::default();
    let now = Instant::now();
    for (i, n) in [0., 473., 473.].into_iter().enumerate() {
        t.timing(&json!({"itl":{"count":100.+n,"seconds":if i==0{2.}else{7.}}}));
        t.record(
            now + Duration::from_secs(i as u64 * 19),
            false,
            Some((0., n)),
            None,
            None,
        );
    }
    assert_eq!(t.last_decode, Some(94.6));
    assert_eq!(t.decode, Some(0.));
    let mut r = Report::default();
    r.workers.push(json!({"id":"deep","kv_cache_usage":0.00534,"kv_capacity_tokens":65536,"kv_used_tokens":350,"decode_tok_s":0}));
    r.routing.push(json!({"host":"primary","selections":[{"reason":"interactive","count":4},{"reason":"interactive","count":3},{"reason":"intent_fast","count":1}]}));
    r.routing.push(json!({"host":"empty-peer","selections":[]}));
    r.aiops
        .push(json!({"host":"primary","active_work":2,"queued_work":3,"open_breakers":0}));
    r.gpus
        .push(json!({"used_bytes":48*GIB,"total_bytes":61*GIB,"loom_cap_bytes":55*GIB}));
    let h = History::from([("deep".into(), t)]);
    let mut terminal = ratatui::Terminal::new(ratatui::backend::TestBackend::new(240, 67)).unwrap();
    terminal
        .draw(|f| render(f, &r, &h, &View::default()))
        .unwrap();
    let text = terminal
        .backend()
        .buffer()
        .content
        .iter()
        .map(|c| c.symbol())
        .collect::<String>();
    for item in [
        "350 / 65,536",
        "last 94.6 tok/s",
        "active 2  queued 3  CB closed",
        "8 selections",
        "other",
        "WARN Loom cap",
        "intent_debug_review",
        "inflight_failover",
    ] {
        assert!(text.contains(item), "{item}");
    }
    let buffer = terminal.backend().buffer();
    let warn = text
        .chars()
        .collect::<Vec<_>>()
        .windows(4)
        .position(|s| s == ['W', 'A', 'R', 'N'])
        .unwrap();
    assert_eq!(buffer.content[warn].fg, Color::Yellow);
    let rows: Vec<_> = buffer
        .content
        .chunks(240)
        .map(|row| row.iter().map(|c| c.symbol()).collect::<String>())
        .collect();
    let panel = |name: &str| rows.iter().position(|r| r.contains(name)).unwrap();
    assert_eq!(panel(" instances ") - panel(" service "), 7);
    assert!(!text.contains("empty-peer"));
}
