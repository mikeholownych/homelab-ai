"""Engine-agnostic worker statistics.

The gateway already holds each worker's credential and polls it, so it is the right place to read an
inference engine's own Prometheus metrics and re-publish them in one neutral shape. Monitors then read
only the gateway and never need a worker key. Parsers are tolerant: a missing series is reported as
``None`` (unknown) and never as a fabricated zero.
"""
from __future__ import annotations

import re
from typing import Any

_SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{[^}]*\})?\s+([-+0-9.eEInfNa]+)\s*(?:\d+)?$')

# neutral name -> candidate engine series (first present wins; labelled series are summed)
_VLLM = {
    "requests_running": ("vllm:num_requests_running",),
    "requests_waiting": ("vllm:num_requests_waiting",),
    "kv_cache_usage": ("vllm:kv_cache_usage_perc", "vllm:gpu_cache_usage_perc"),
    "prompt_tokens_total": ("vllm:prompt_tokens_total",),
    "generation_tokens_total": ("vllm:generation_tokens_total",),
    "prefix_cache_queries_total": ("vllm:prefix_cache_queries_total",),
    "prefix_cache_hits_total": ("vllm:prefix_cache_hits_total",),
    "requests_completed_total": ("vllm:request_success_total",),
}
_LLAMA = {
    "requests_running": ("llamacpp:requests_processing",),
    "requests_waiting": ("llamacpp:requests_deferred",),
    "kv_cache_usage": ("llamacpp:kv_cache_usage_ratio",),
    "prompt_tokens_total": ("llamacpp:prompt_tokens_total",),
    "generation_tokens_total": ("llamacpp:tokens_predicted_total",),
    "prompt_tokens_cached_total": ("llamacpp:prompt_tokens_cached_total",),
    "prompt_seconds_total": ("llamacpp:prompt_seconds_total",),
    "generation_seconds_total": ("llamacpp:tokens_predicted_seconds_total",),
    "nvme_io_wait_ratio": ("homelab_ai_nvme_io_wait_ratio",),
    "nvme_stream_bandwidth_bytes_per_sec": ("homelab_ai_nvme_stream_bandwidth_bytes_per_sec",),
    # Gufo exposes a llama.cpp-compatible surface plus its own success counter. Native
    # llama-server has no completion counter, so this stays None there.
    "requests_completed_total": (
        "gufo_request_success_total",
        "strata:requests_total",
        "llamacpp:request_success_total",
        "strata_request_success_total",
    ),
}
_HRX_LOOM = {
    "requests_running": ("loom_serve_model_active_requests",),
    "requests_waiting": ("loom_serve_model_queued_requests",),
    "prompt_tokens_total": ("loom_serve_model_input_tokens_total",),
    "generation_tokens_total": ("loom_serve_model_output_tokens_total",),
    "requests_completed_total": ("loom_serve_model_completed_total",),
}
_MAPS = {"vllm": _VLLM, "llama.cpp": _LLAMA, "strata": _LLAMA, "hrx_loom": _HRX_LOOM}

# Latency histograms per engine, keyed by the neutral family name vllm-top uses.
_VLLM_LATENCY = {
    "ttft": "vllm:time_to_first_token_seconds",
    "queue": "vllm:request_queue_time_seconds",
    "e2e": "vllm:e2e_request_latency_seconds",
    "itl": "vllm:inter_token_latency_seconds",
}
_LLAMA_LATENCY = {
    "ttft": "gufo_time_to_first_token_seconds",
    "queue": "gufo_request_queue_seconds",
    "e2e": "gufo_e2e_request_latency_seconds",
    "itl": "gufo_inter_token_latency_seconds",
}
_HRX_LOOM_LATENCY = {
    "ttft": "loom_serve_model_first_output_seconds",
    "e2e": "loom_serve_model_request_duration_seconds",
}
_LATENCY_MAPS = {"vllm": _VLLM_LATENCY, "llama.cpp": _LLAMA_LATENCY, "strata": _LLAMA_LATENCY,
                 "hrx_loom": _HRX_LOOM_LATENCY}


def parse_prometheus(text: str) -> dict[str, float]:
    """Sum every labelled sample of each series name; comments and malformed lines are ignored."""
    totals: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = _SAMPLE.match(line.strip())
        if not match:
            continue
        try:
            value = float(match.group(2))
        except ValueError:
            continue
        if value != value or value in (float("inf"), float("-inf")):
            continue
        totals[match.group(1)] = totals.get(match.group(1), 0.0) + value
    return totals


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else None


_HIST_SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{([^}]*)\})?\s+([-+0-9.eEInfNa]+)\s*(?:\d+)?$')
_LE_LABEL = re.compile(r'\ble="([^"]*)"')


def parse_histogram(text: str, base: str, label_filters: dict[str, str] | None = None) -> dict[str, Any] | None:
    """Read one cumulative Prometheus histogram as ``{count, sum, buckets}``.

    ``le`` keeps the wire spelling for ``+Inf`` because it is not a JSON number;
    every other bound is returned as a float. Duplicate bounds (several label
    sets for one worker) are summed.
    """
    buckets: dict[str, float] = {}
    count: float | None = None
    total: float | None = None
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = _HIST_SAMPLE.match(line.strip())
        if not match:
            continue
        name, labels, raw = match.group(1), match.group(2) or "", match.group(3)
        if label_filters and any(
            not re.search(rf'(?:^|,)\s*{re.escape(key)}="{re.escape(value)}"(?:,|$)', labels)
            for key, value in label_filters.items()
        ):
            continue
        try:
            value = float(raw)
        except ValueError:
            continue
        if value != value or value in (float("inf"), float("-inf")):
            continue
        if name == base + "_bucket":
            le = _LE_LABEL.search(labels)
            if le:
                buckets[le.group(1)] = buckets.get(le.group(1), 0.0) + value
        elif name == base + "_count":
            count = (count or 0.0) + value
        elif name == base + "_sum":
            total = (total or 0.0) + value
    if not buckets and count is None and total is None:
        return None

    def bound(value: str) -> float | str:
        return value if value in ("+Inf", "Inf") else float(value)

    ordered = sorted(buckets.items(), key=lambda item: float("inf") if item[0] in ("+Inf", "Inf") else float(item[0]))
    return {
        "count": count,
        "sum": total,
        "buckets": [[bound(le), value] for le, value in ordered],
    }


def _loom_observations(text: str) -> dict[str, float]:
    """Read Loom's labeled pool observations without treating them as vLLM KV metrics."""
    fields = {
        "pool_resident": "pool_resident_tokens",
        "pool_capacity": "pool_capacity_tokens",
        "prefix_cache_endpoints": "prefix_cache_endpoints",
    }
    totals: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = _HIST_SAMPLE.match(line.strip())
        if not match or match.group(1) != "loom_serve_model_observation":
            continue
        field = re.search(r'(?:^|,)\s*field="([^"]+)"(?:,|$)', match.group(2) or "")
        unit = re.search(r'(?:^|,)\s*unit="([^"]+)"(?:,|$)', match.group(2) or "")
        name = fields.get(field.group(1)) if field else None
        if name is None:
            continue
        expected_unit = "prefixes" if name == "prefix_cache_endpoints" else "tokens"
        if unit and unit.group(1) != expected_unit:
            continue
        try:
            value = float(match.group(3))
        except ValueError:
            continue
        if value >= 0 and value not in (float("inf"), float("-inf")):
            totals[name] = totals.get(name, 0.0) + value
    resident, capacity = totals.get("pool_resident_tokens"), totals.get("pool_capacity_tokens")
    if resident is not None and capacity is not None and capacity > 0:
        totals["pool_usage_ratio"] = min(1.0, resident / capacity)
    return totals


def _distribution_to_histogram(dist: dict[str, Any]) -> dict[str, Any]:
    """Convert MetricsRegistry histogram output to the parse_histogram shape.

    The registry keeps cumulative bucket counts as a mapping; engine_stats publishes buckets as an
    ordered list of ``[bound, cumulative_count]`` pairs, with ``+Inf`` kept as the wire spelling.
    """

    def bound(value: str) -> float | str:
        return value if value in ("+Inf", "Inf") else float(value)

    buckets = dist.get("buckets") or {}
    ordered = sorted(
        ((bound(str(le)), count) for le, count in buckets.items()),
        key=lambda item: float("inf") if isinstance(item[0], str) else item[0],
    )
    return {"count": dist.get("count"), "sum": dist.get("sum"), "buckets": [[b, c] for b, c in ordered]}


def with_observed(stats: dict[str, Any] | None, *, requests_completed: float | None = None,
                  ttft: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Fill engine-side gaps with the gateway's own observations.

    llama.cpp exposes neither a completion counter nor latency histograms, so for those workers the
    gateway's per-worker counters are the only source. Engine-provided values always win; this only
    fills ``None``/absent fields and marks the provenance as ``gateway``.
    """
    if stats is None:
        return None
    if stats.get("requests_completed_total") is None and requests_completed is not None:
        stats["requests_completed_total"] = float(requests_completed)
        stats["requests_completed_source"] = "gateway"
    has_ttft = isinstance(stats.get("latency"), dict) and "ttft" in stats["latency"]
    if not has_ttft and isinstance(ttft, dict) and (ttft.get("count") or 0) > 0:
        histogram = _distribution_to_histogram(ttft)
        histogram["source"] = "gateway"
        stats.setdefault("latency", {})["ttft"] = histogram
    return stats


def slots_summary(slots: Any) -> dict[str, float] | None:
    """llama.cpp ``/slots``: live per-request progress that the cumulative counters only report on completion.

    KV occupancy is the tokens currently held by each slot (prompt plus tokens decoded so far) over its
    context window; for an idle slot that is the retained context. Returns None for an unusable payload.
    """
    if not isinstance(slots, list) or not slots:
        return None
    used = capacity = gen_in_flight = prompt_in_flight = 0.0
    for slot in slots:
        if not isinstance(slot, dict):
            return None
        n_ctx = _number(slot.get("n_ctx"))
        if not n_ctx or n_ctx <= 0:
            return None
        next_token = slot.get("next_token")
        if isinstance(next_token, list):
            next_token = next_token[0] if next_token and isinstance(next_token[0], dict) else {}
        decoded = _number((next_token or {}).get("n_decoded")) or 0.0
        prompt = _number(slot.get("n_prompt_tokens")) or 0.0
        capacity += n_ctx
        used += prompt + decoded
        if slot.get("is_processing") is True:
            gen_in_flight += decoded
            # llama-server commits n_prompt_tokens_processed into llamacpp:prompt_tokens_total as
            # soon as prompt evaluation finishes (when decoding begins, decoded > 0), while keeping
            # n_prompt_tokens_processed populated until the slot releases. Counting it once
            # decoded > 0 double-counts the entire prompt and freezes prompt_tokens_live.
            if decoded <= 0.0:
                prompt_in_flight += _number(slot.get("n_prompt_tokens_processed")) or 0.0
    return {
        "kv_cache_usage": min(1.0, used / capacity),
        "generation_tokens_in_flight": gen_in_flight,
        "prompt_tokens_in_flight": prompt_in_flight,
    }


def with_live_counters(stats: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    """Add monotonic ``*_tokens_live`` counters (completed + in flight).

    The two reads are not atomic, so the raw sum can dip for one poll when a request finishes between
    them. Consumers treat a decreasing counter as an engine restart, so within one counter epoch the
    value does not go backwards while in-flight work transitions to completed. When nothing is in
    flight across two consecutive polls, resync to ``completed`` so any transient overshoot can never
    permanently freeze the counter. When the completed total itself decreases the engine restarted and
    the guard resets.
    """
    for total, flight, live in (
        ("generation_tokens_total", "generation_tokens_in_flight", "generation_tokens_live"),
        ("prompt_tokens_total", "prompt_tokens_in_flight", "prompt_tokens_live"),
    ):
        completed, in_flight = stats.get(total), stats.get(flight)
        if completed is None or in_flight is None:
            continue
        value = completed + in_flight
        before = (previous or {}).get(live)
        before_total = (previous or {}).get(total)
        before_flight = (previous or {}).get(flight)
        idle_settled = in_flight == 0.0 and before_flight == 0.0
        if before is not None and before_total is not None and completed >= before_total and not idle_settled:
            value = max(value, before)
        stats[live] = value
    return stats


def extract(engine: str, metrics_text: str, slots: Any = None) -> dict[str, Any] | None:
    """Neutral stats for a known engine, or None when the engine is unknown or exposes nothing usable."""
    mapping = _MAPS.get(engine)
    if mapping is None:
        return None
    series = parse_prometheus(metrics_text)
    stats: dict[str, Any] = {}
    for neutral, candidates in mapping.items():
        stats[neutral] = next((series[c] for c in candidates if c in series), None)
    if engine == "hrx_loom":
        stats.update(_loom_observations(metrics_text))
    queries, hits = stats.get("prefix_cache_queries_total"), stats.get("prefix_cache_hits_total")
    stats["prefix_cache_hit_ratio"] = (hits / queries) if queries and hits is not None else None
    stats.pop("prefix_cache_queries_total", None)
    stats.pop("prefix_cache_hits_total", None)
    latency: dict[str, Any] = {}
    for family, base in (_LATENCY_MAPS.get(engine) or {}).items():
        # Loom request durations include failed and rejected outcomes; publish only completed
        # requests as end-to-end completion latency. Other Loom histogram labels are summed.
        filters = {"outcome": "completed"} if engine == "hrx_loom" and family == "e2e" else None
        parsed = parse_histogram(metrics_text, base, filters)
        if parsed is not None:
            latency[family] = parsed
    if latency:
        stats["latency"] = latency
    if all(v is None for v in stats.values() if not isinstance(v, dict)) and not latency:
        return None
    if engine in ("llama.cpp", "strata"):
        cached, processed = stats.get("prompt_tokens_cached_total"), stats.get("prompt_tokens_total")
        if cached is not None and processed is not None and cached + processed > 0:
            stats["prefix_cache_hit_ratio"] = cached / (cached + processed)
        live = slots_summary(slots)
        if live is not None:
            if stats.get("kv_cache_usage") is None:
                stats["kv_cache_usage"] = live["kv_cache_usage"]
            stats["generation_tokens_in_flight"] = live["generation_tokens_in_flight"]
            stats["prompt_tokens_in_flight"] = live["prompt_tokens_in_flight"]
    return stats
