use super::*;
use std::collections::{BTreeMap, VecDeque};

pub(super) fn prefix_ratio(stats: &Value) -> Option<f64> {
    let prompt = stats["prompt_tokens_total"].as_f64().filter(|n| *n > 0.)?;
    let cached = stats["prompt_tokens_cached_total"].as_f64()?;
    Some((cached / prompt).clamp(0., 1.))
}

pub(super) fn peer_prefix_metrics(text: &str) -> Option<f64> {
    let mut prompt = None;
    let mut cached = None;
    for s in crate::promparse::parse(text) {
        if !s.value.is_finite()
            || s.value < 0.
            || !(s.label("model") == Some("engineering/qwen4-loom")
                || ["worker", "worker_id"]
                    .iter()
                    .any(|key| s.label(key) == Some("ms-s1-hrx-loom-qwen4-peer")))
        {
            continue;
        }
        match s.name.as_str() {
            "aihost_engine_prompt_tokens_total" => prompt = Some(s.value),
            "aihost_engine_prompt_tokens_cached_total" => cached = Some(s.value),
            _ => {}
        }
    }
    prefix_ratio(&json!({"prompt_tokens_total":prompt,"prompt_tokens_cached_total":cached}))
}

pub(super) const REASONS: [&str; 5] = [
    "interactive",
    "intent_debug_review",
    "session_sticky",
    "long_context",
    "inflight_failover",
];

pub(super) fn cap_status(ratio: f64) -> Option<&'static str> {
    if ratio >= 0.95 {
        Some("CRIT")
    } else if ratio >= 0.85 {
        Some("WARN")
    } else {
        None
    }
}

type Buckets = Vec<(f64, f64)>;
#[derive(Default)]
pub(super) struct Window {
    samples: BTreeMap<String, VecDeque<(Instant, Buckets)>>,
}

impl Window {
    fn recent(&mut self, model: &str, now: Instant, buckets: Buckets) -> Buckets {
        let q = self.samples.entry(model.into()).or_default();
        while q
            .front()
            .is_some_and(|(at, _)| now.duration_since(*at) > Duration::from_secs(300))
        {
            q.pop_front();
        }
        if let Some((_, old)) = q.back() {
            if old.len() != buckets.len()
                || old
                    .iter()
                    .zip(&buckets)
                    .any(|(a, b)| a.0 != b.0 || a.1 > b.1)
            {
                q.clear();
            }
        }
        q.push_back((now, buckets));
        q.back()
            .unwrap()
            .1
            .iter()
            .zip(&q[0].1)
            .map(|(a, b)| (a.0, a.1 - b.1))
            .collect()
    }
}

#[derive(Default)]
pub(super) struct Timing {
    pub(super) recent: BTreeMap<String, f64>,
    pub(super) lifetime: BTreeMap<String, f64>,
    pub(super) itl: BTreeMap<String, Value>,
}

pub(super) fn metrics(
    host: &str,
    text: &str,
    window: &mut Window,
    now: Instant,
) -> (Value, Timing) {
    let mut timing = Timing::default();
    let mut routes = BTreeMap::new();
    let mut bins = BTreeMap::<String, Vec<(f64, f64)>>::new();
    let mut tls = None;
    let mut clamps = 0.;
    for sample in crate::promparse::parse(text) {
        let count = sample.value;
        if !count.is_finite() || count < 0. {
            continue;
        }
        let model = sample.label("model").unwrap_or("");
        match sample.name.as_str() {
            "aihost_auto_route_selections_total" => {
                if let Some(reason) = sample.label("reason") {
                    *routes
                        .entry((model.to_owned(), reason.to_owned()))
                        .or_insert(0.) += count;
                }
            }
            "aihost_gateway_tls_not_after_seconds" if count > 0. => {
                tls = Some(days_left(count as i64))
            }
            "aihost_max_tokens_clamped_total" => clamps += count,
            "aihost_inference_inter_token_latency_seconds_sum"
            | "aihost_inference_inter_token_latency_seconds_count" => {
                if let Some(id) = sample.label("worker_id") {
                    let key = if sample.name.ends_with("_sum") {
                        "seconds"
                    } else {
                        "count"
                    };
                    timing.itl.entry(id.into()).or_default()[key] = json!(count);
                }
            }
            "aihost_ttft_seconds_bucket" => {
                if let Some(le) = sample
                    .label("le")
                    .and_then(|s| s.parse::<f64>().ok())
                    .filter(|x| *x >= 0.)
                {
                    bins.entry(model.into()).or_default().push((le, count));
                }
            }
            _ => {}
        }
    }
    let selections: Vec<_> = routes
        .into_iter()
        .map(|((model, reason), count)| json!({"model":model,"reason":reason,"count":count}))
        .collect();
    for (model, mut buckets) in bins {
        buckets.sort_by(|a, b| a.0.total_cmp(&b.0));
        if let Some(p) = p95(&buckets) {
            timing.lifetime.insert(model.clone(), p);
        }
        if let Some(p) = p95(&window.recent(&model, now, buckets)) {
            timing.recent.insert(model, p);
        }
    }
    let other: f64 = selections
        .iter()
        .filter(|s| !REASONS.contains(&s["reason"].as_str().unwrap_or("")))
        .filter_map(|s| s["count"].as_f64())
        .fold(0., |sum, count| sum + count);
    (
        json!({"host":host,"selections":selections,"other":other,"tls_days":tls,"max_tokens_clamped_total":clamps}),
        timing,
    )
}

fn p95(buckets: &Buckets) -> Option<f64> {
    let total = buckets.last()?.1;
    if total == 0. {
        return None;
    }
    let target = total * 0.95;
    let (mut lower, mut prev) = (0., 0.);
    for &(upper, count) in buckets {
        if count >= target {
            let q = if upper.is_infinite() {
                lower
            } else {
                lower + (upper - lower) * (target - prev) / (count - prev)
            };
            return Some(q.min(60.));
        }
        (lower, prev) = (upper, count);
    }
    None
}

pub(super) fn incident_state(
    host: &str,
    health: Option<&Value>,
    incidents: Option<&Value>,
) -> Value {
    let active = incidents
        .and_then(|v| v["incidents"].as_array())
        .map(|rows| rows.iter().filter(|r| r["status"] == "active").count());
    let open = health.and_then(|v| v["workers"].as_object()).map(|ws| {
        ws.values()
            .filter(|w| matches!(w["circuit_breaker"].as_str(), Some("open" | "half_open")))
            .count()
    });
    let scheduler = health.map(|h| &h["scheduler"]);
    json!({"host":host,"active_work":scheduler.and_then(|s|s["active_work"].as_u64()),"queued_work":scheduler.and_then(|s|s["queued_work"].as_u64()),"active_incidents":active,"open_breakers":open,"ready":health.and_then(|v|v["ready"].as_bool())})
}

type Series = VecDeque<Option<f64>>;
#[derive(Default)]
pub(super) struct Trend {
    last: Option<(Instant, f64, f64)>,
    itl: Option<(f64, f64)>,
    engine: Option<(f64, f64)>,
    since: Option<Instant>,
    active_since: Option<Instant>,
    pub(super) stalled: bool,
    pub(super) decode: Option<f64>,
    pub(super) last_decode: Option<f64>,
    pub(super) rates: Series,
    pub(super) prompts: Series,
    pub(super) watts: Series,
    pub(super) busy: Series,
    pub(super) ttft: Series,
}

impl Trend {
    pub(super) fn timing(&mut self, w: &Value) -> Option<f64> {
        let itl = w["itl"]["count"].as_f64().zip(w["itl"]["seconds"].as_f64());
        let engine = w["generation_tokens_total"]
            .as_f64()
            .zip(w["generation_seconds_total"].as_f64());
        let rate = |old: Option<(f64, f64)>, new: Option<(f64, f64)>| {
            let ((a, b), (n, t)) = old.zip(new)?;
            (n > a && t > b)
                .then(|| (n - a) / (t - b))
                .filter(|v| v.is_finite())
        };
        if [itl.zip(self.itl), engine.zip(self.engine)]
            .into_iter()
            .flatten()
            .any(|(a, b)| a.0 < b.0 || a.1 < b.1)
        {
            self.last_decode = None;
        }
        self.last_decode = rate(self.itl, itl)
            .or_else(|| rate(self.engine, engine))
            .or(self.last_decode);
        self.itl = itl;
        self.engine = engine;
        // A cold scrape only establishes an average, never a completed turn.
        rate(Some((0., 0.)), itl).or_else(|| rate(Some((0., 0.)), engine))
    }

    fn sample_gpu(&mut self, gpus: &[Value], w: &Value) {
        let gpu = gpus
            .iter()
            .find(|g| g["host"] == w["host"] && g["gpu"] == w["gpu"]);
        for (ring, key) in [
            (&mut self.watts, "power_w"),
            (&mut self.busy, "busy_percent"),
        ] {
            if ring.len() == 60 {
                ring.pop_front();
            }
            ring.push_back(gpu.and_then(|g| g[key].as_f64()));
        }
    }
    pub(super) fn record(
        &mut self,
        now: Instant,
        active: bool,
        counters: Option<(f64, f64)>,
        power: Option<f64>,
        ttft: Option<f64>,
    ) {
        let current = counters.map(|(p, g)| (now, p, g));
        let delta = self
            .last
            .zip(current)
            .and_then(|((time, p, g), (_, prompt, gen))| {
                let dt = now.duration_since(time).as_secs_f64();
                (dt > 0. && prompt >= p && gen >= g).then(|| ((prompt - p) / dt, (gen - g) / dt))
            });
        if active {
            self.active_since.get_or_insert(now);
        } else {
            self.active_since = None;
        }
        self.last = current;
        self.decode = delta.map(|(_, g)| g);
        // The initial active reading establishes the earliest possible start.
        if !active || !power.is_some_and(|w| (0.0..50.0).contains(&w)) || counters.is_none() {
            self.since = None;
        } else if delta != Some((0., 0.)) || self.since.is_none() {
            self.since = Some(now);
        }
        self.stalled = self
            .since
            .is_some_and(|t| now.duration_since(t) > Duration::from_secs(15));
        for (ring, value) in [
            (&mut self.prompts, delta.map(|(p, _)| p)),
            (&mut self.rates, self.decode),
            (&mut self.ttft, ttft),
        ] {
            if ring.len() == 60 {
                ring.pop_front();
            }
            ring.push_back(value);
        }
    }
}

pub(super) fn spark(values: &Series) -> String {
    let max = values
        .iter()
        .flatten()
        .copied()
        .fold(0., f64::max)
        .max(f64::EPSILON);
    values
        .iter()
        .map(|v| {
            v.filter(|x| *x > 0.).map_or(' ', |x| {
                ['▁', '▂', '▃', '▄', '▅', '▆', '▇', '█']
                    [(7. * x / max).round().clamp(0., 7.) as usize]
            })
        })
        .collect()
}

pub(super) type History = BTreeMap<String, Trend>;
pub(super) fn update(report: &mut Report, history: &mut History) {
    let now = Instant::now();
    history.retain(|id, _| report.workers.iter().any(|w| w["id"] == *id));
    for w in &mut report.workers {
        let power = report
            .gpus
            .iter()
            .find(|g| g["host"] == w["host"] && g["gpu"] == w["gpu"])
            .and_then(|g| g["power_w"].as_f64());
        let id = w["id"].as_str().unwrap().to_owned();
        let trend = history.entry(id).or_default();
        let counters = w["prompt_tokens"]
            .as_f64()
            .zip(w["generation_tokens"].as_f64());
        w["decode_avg_tok_s"] = json!(trend.timing(w));
        trend.sample_gpu(&report.gpus, w);
        trend.record(
            now,
            w["active_work"].as_f64().unwrap_or_default() > 0.,
            counters,
            power,
            w["ttft_p95_s"].as_f64(),
        );
        w["age_s"] = json!(trend.active_since.map(|t| now.duration_since(t).as_secs()));
        w["stalled"] = json!(trend.stalled);
        w["prompt_tok_s"] = json!(trend.prompts.back());
        w["decode_tok_s"] = json!(trend.decode);
        w["last_decode_tok_s"] = json!(trend.last_decode);
    }
}

pub(super) fn near_limit(g: &Value, key: &str, limit: &str) -> Option<bool> {
    let cap = g[limit].as_f64().filter(|v| *v > 0.)?;
    Some(g[key].as_f64()? >= cap * 0.95)
}

fn days_left(epoch: i64) -> i64 {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs() as i64;
    (epoch - now).div_euclid(86400)
}

pub(super) fn expiry_days(text: &str) -> Option<i64> {
    let value = text.parse::<toml::value::Datetime>().ok()?;
    let (d, t) = (value.date?, value.time?);
    let offset = match value.offset? {
        toml::value::Offset::Z => 0,
        toml::value::Offset::Custom { minutes } => i64::from(minutes) * 60,
    };
    // SAFETY: all-zero libc tm fields are valid, including null tm_zone.
    let mut tm: libc::tm = unsafe { std::mem::zeroed() };
    tm.tm_year = i32::from(d.year) - 1900;
    tm.tm_mon = i32::from(d.month) - 1;
    tm.tm_mday = d.day.into();
    tm.tm_hour = t.hour.into();
    tm.tm_min = t.minute.into();
    tm.tm_sec = t.second.into();
    // SAFETY: timegm receives an initialized, exclusively held tm.
    Some(days_left(unsafe { libc::timegm(&mut tm) } as i64 - offset))
}

pub(super) fn replay_history(report: &Report, history: &mut History) {
    for w in &report.workers {
        let Some(id) = w["id"].as_str() else { continue };
        let h = history.entry(id.to_owned()).or_default();
        h.last_decode = w["last_decode_tok_s"]
            .as_f64()
            .filter(|x| *x > 0.)
            .or(h.last_decode);
        h.sample_gpu(&report.gpus, w);
        for (ring, key) in [
            (&mut h.prompts, "prompt_tok_s"),
            (&mut h.rates, "decode_tok_s"),
            (&mut h.ttft, "ttft_p95_s"),
        ] {
            if ring.len() == 60 {
                ring.pop_front();
            }
            ring.push_back(w[key].as_f64());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rolling_ttft_excludes_old_prefill_idle_and_reset() {
        let mut window = Window::default();
        let start = Instant::now();
        let mut sample = |s, n| {
            let text=format!("aihost_ttft_seconds_bucket{{model=\"loom\",le=\"1\"}} {n}\naihost_ttft_seconds_bucket{{model=\"loom\",le=\"10\"}} {}",n+100);
            metrics("local", &text, &mut window, start + Duration::from_secs(s))
                .1
                .recent
                .get("loom")
                .copied()
        };
        assert_eq!(sample(0, 0), None);
        assert_eq!(sample(5, 1), Some(0.95));
        assert_eq!(sample(305, 1), None);
        assert_eq!(sample(306, 0), None);
        assert_eq!(sample(307, 1), Some(0.95));
    }
    #[test]
    fn cap_boundaries() {
        assert_eq!(cap_status(0.8499), None);
        assert_eq!(cap_status(0.85), Some("WARN"));
        assert_eq!(cap_status(0.9499), Some("WARN"));
        assert_eq!(cap_status(0.95), Some("CRIT"));
    }
    #[test]
    fn active_seconds_fallback() {
        let mut trend = Trend::default();
        for (n, t) in [(100, 4.), (120, 4.5), (120, 4.5)] {
            trend.timing(&json!({"generation_tokens_total":n,"generation_seconds_total":t}));
        }
        assert_eq!(trend.last_decode, Some(40.));
    }
}
