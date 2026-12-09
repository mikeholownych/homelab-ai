from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from orchestrator_runtime import CapabilityRegistry, HealthManager, MetricsRegistry
from orchestrator_runtime.engine_stats import extract, parse_prometheus, with_observed
from orchestrator_runtime.runtime import _cached_prompt_tokens
from tests.test_orchestrator_runtime import worker

VLLM = """# HELP vllm:num_requests_running running
# TYPE vllm:num_requests_running gauge
vllm:num_requests_running{engine="0",model_name="m"} 1.0
vllm:num_requests_waiting{engine="0",model_name="m"} 0.0
vllm:kv_cache_usage_perc{engine="0",model_name="m"} 0.25
vllm:prompt_tokens_total{engine="0",model_name="m"} 1000.0
vllm:generation_tokens_total{engine="0",model_name="m"} 250.0
vllm:prefix_cache_queries_total{engine="0",model_name="m"} 800.0
vllm:prefix_cache_hits_total{engine="0",model_name="m"} 600.0
vllm:time_to_first_token_seconds_bucket{engine="0",le="0.1"} 5.0
"""
LLAMA = """# TYPE llamacpp:prompt_tokens_total counter
llamacpp:prompt_tokens_total 4096
llamacpp:tokens_predicted_total 512
llamacpp:requests_processing 1
llamacpp:requests_deferred 2
llamacpp:kv_cache_usage_ratio 0.5
"""

HRX_LOOM = """# TYPE loom_serve_model_active_requests gauge
loom_serve_model_active_requests{model="Qwen/Qwen4-35B-A3B",kind="text"} 1
loom_serve_model_queued_requests{model="Qwen/Qwen4-35B-A3B",kind="text"} 2
loom_serve_model_input_tokens_total{model="Qwen/Qwen4-35B-A3B",kind="text"} 1200
loom_serve_model_output_tokens_total{model="Qwen/Qwen4-35B-A3B",kind="text"} 340
loom_serve_model_completed_total{model="Qwen/Qwen4-35B-A3B",kind="text"} 21
loom_serve_model_observation{model="Qwen/Qwen4-35B-A3B",field="pool_resident",unit="tokens"} 400
loom_serve_model_observation{model="Qwen/Qwen4-35B-A3B",field="pool_capacity",unit="tokens"} 2894800
loom_serve_model_observation{model="Qwen/Qwen4-35B-A3B",field="prefix_cache_endpoints",unit="prefixes"} 3
loom_serve_model_first_output_seconds_bucket{model="Qwen/Qwen4-35B-A3B",kind="text",le="0.1"} 4
loom_serve_model_first_output_seconds_bucket{model="Qwen/Qwen4-35B-A3B",kind="text",le="+Inf"} 4
loom_serve_model_first_output_seconds_sum{model="Qwen/Qwen4-35B-A3B",kind="text"} 0.8
loom_serve_model_first_output_seconds_count{model="Qwen/Qwen4-35B-A3B",kind="text"} 4
loom_serve_model_request_duration_seconds_bucket{model="Qwen/Qwen4-35B-A3B",kind="text",outcome="completed",le="1"} 3
loom_serve_model_request_duration_seconds_bucket{model="Qwen/Qwen4-35B-A3B",kind="text",outcome="completed",le="+Inf"} 3
loom_serve_model_request_duration_seconds_sum{model="Qwen/Qwen4-35B-A3B",kind="text",outcome="completed"} 3.6
loom_serve_model_request_duration_seconds_count{model="Qwen/Qwen4-35B-A3B",kind="text",outcome="completed"} 3
loom_serve_model_request_duration_seconds_bucket{model="Qwen/Qwen4-35B-A3B",kind="text",outcome="rejected",le="+Inf"} 5
loom_serve_model_request_duration_seconds_sum{model="Qwen/Qwen4-35B-A3B",kind="text",outcome="rejected"} 0.2
loom_serve_model_request_duration_seconds_count{model="Qwen/Qwen4-35B-A3B",kind="text",outcome="rejected"} 5
"""


def test_vllm_series_are_mapped_to_neutral_names():
    stats = extract("vllm", VLLM)
    assert stats["requests_running"] == 1.0 and stats["requests_waiting"] == 0.0
    assert stats["kv_cache_usage"] == 0.25
    assert (stats["prompt_tokens_total"], stats["generation_tokens_total"]) == (1000.0, 250.0)
    assert stats["prefix_cache_hit_ratio"] == 0.75


def test_llama_series_are_mapped_and_missing_ones_are_unknown_not_zero():
    stats = extract("llama.cpp", LLAMA)
    assert (stats["requests_running"], stats["requests_waiting"], stats["kv_cache_usage"]) == (1, 2, 0.5)
    assert stats["generation_tokens_total"] == 512 and stats["prefix_cache_hit_ratio"] is None
    partial = extract("llama.cpp", "llamacpp:prompt_tokens_total 7\n")
    assert partial["requests_running"] is None and partial["kv_cache_usage"] is None


def test_unknown_engine_or_empty_metrics_yield_nothing():
    assert extract("unknown", VLLM) is None
    assert extract("vllm", "# nothing here\n") is None
    assert extract("llama.cpp", "garbage line\nnot_a_metric{x=\"y\"} NaN\n") is None


def test_hrx_loom_maps_reported_counters_and_completed_only_latency():
    stats = extract("hrx_loom", HRX_LOOM)
    assert stats["requests_running"] == 1 and stats["requests_waiting"] == 2
    assert stats["prompt_tokens_total"] == 1200 and stats["generation_tokens_total"] == 340
    assert stats["requests_completed_total"] == 21
    assert "kv_cache_usage" not in stats and stats["prefix_cache_hit_ratio"] is None
    assert stats["pool_resident_tokens"] == 400
    assert stats["pool_capacity_tokens"] == 2894800
    assert stats["pool_usage_ratio"] == 400 / 2894800
    assert stats["prefix_cache_endpoints"] == 3
    assert set(stats["latency"]) == {"ttft", "e2e"}
    assert stats["latency"]["ttft"]["count"] == 4
    assert stats["latency"]["e2e"]["count"] == 3
    assert stats["latency"]["e2e"]["sum"] == 3.6


def test_hrx_loom_without_metrics_returns_unknown():
    assert extract("hrx_loom", "# no series\n") is None


def test_parser_sums_labelled_samples_and_ignores_comments():
    assert parse_prometheus('a{x="1"} 2\na{x="2"} 3\n# c\nb 4\n') == {"a": 5.0, "b": 4.0}


def test_cached_usage_requires_a_valid_provider_prompt_denominator():
    assert _cached_prompt_tokens({"usage": {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 25}}}) == 25
    for usage in (
        {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 101}},
        {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": True}},
        {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": "25"}},
        {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": -1}},
        {"prompt_tokens_details": {"cached_tokens": 25}},
    ):
        assert _cached_prompt_tokens({"usage": usage}) is None


GUFO = """gufo_prompt_tokens_total 5000
gufo_request_success_total 41
gufo_time_to_first_token_seconds_bucket{le="0.1"} 2
gufo_time_to_first_token_seconds_bucket{le="0.5"} 6
gufo_time_to_first_token_seconds_bucket{le="+Inf"} 6
gufo_time_to_first_token_seconds_sum 1.2
gufo_time_to_first_token_seconds_count 6
gufo_e2e_request_latency_seconds_bucket{le="1"} 1
gufo_e2e_request_latency_seconds_bucket{le="+Inf"} 6
gufo_e2e_request_latency_seconds_sum 12.0
gufo_e2e_request_latency_seconds_count 6
gufo_request_queue_seconds_bucket{le="+Inf"} 6
gufo_request_queue_seconds_sum 0.6
gufo_request_queue_seconds_count 6
gufo_inter_token_latency_seconds_bucket{le="+Inf"} 300
gufo_inter_token_latency_seconds_sum 12.0
gufo_inter_token_latency_seconds_count 300
"""


def test_gufo_latency_histograms_and_completed_total_are_published():
    stats = extract("llama.cpp", GUFO)
    assert stats["requests_completed_total"] == 41.0
    ttft = stats["latency"]["ttft"]
    assert ttft["count"] == 6.0 and ttft["sum"] == 1.2
    assert ttft["buckets"] == [[0.1, 2.0], [0.5, 6.0], ["+Inf", 6.0]]
    assert set(stats["latency"]) == {"ttft", "queue", "e2e", "itl"}


def test_latency_alone_is_usable_and_absent_families_stay_absent():
    stats = extract("llama.cpp", 'gufo_request_queue_seconds_bucket{le="+Inf"} 3\n')
    assert stats["latency"]["queue"]["buckets"] == [["+Inf", 3.0]]
    assert "ttft" not in stats["latency"]


def test_strata_finished_requests_are_the_completed_total():
    stats = extract("strata", "strata:requests_total 12\nllamacpp:prompt_tokens_total 904\n")
    assert stats["requests_completed_total"] == 12.0


class _Engine(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.headers.get("Authorization") != "Bearer sekret-worker-token-123":
            self.send_response(401); self.end_headers(); return
        body = (json.dumps({"data": []}) if self.path == "/v1/models" else LLAMA).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def log_message(self, *a):
        return


class _LoomMetrics(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.headers.get("Authorization") != "Bearer loom-worker-token":
            self.send_response(401); self.end_headers(); return
        body = HRX_LOOM.encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def log_message(self, *a):
        return


def test_health_publishes_loom_pool_observations_and_request_usage_cache_stats():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LoomMetrics)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        w = worker("loom-worker")
        object.__setattr__(w, "endpoint", f"http://127.0.0.1:{server.server_address[1]}")
        object.__setattr__(w, "auth_token", "loom-worker-token")
        object.__setattr__(w, "engine", "hrx_loom")
        metrics = MetricsRegistry()
        metrics.inference_prompt_tokens_total.inc(1000, worker_id="loom-worker", model="engineering/loom-worker", source="provider")
        metrics.inference_prompt_tokens_cached_total.inc(250, worker_id="loom-worker", model="engineering/loom-worker")
        health = HealthManager(CapabilityRegistry([w]), {}, metrics)
        health.collect_all_engine_stats()
        _, payload = health.check()
        stats = payload["workers"]["loom-worker"]["engine_stats"]
        assert stats["requests_running"] == 1 and stats["requests_waiting"] == 2
        assert stats["requests_completed_total"] == 21
        assert stats["latency"]["e2e"]["count"] == 3
        assert "kv_cache_usage" not in stats
        assert stats["pool_resident_tokens"] == 400 and stats["pool_capacity_tokens"] == 2894800
        assert stats["pool_usage_ratio"] == 400 / 2894800 and stats["prefix_cache_endpoints"] == 3
        assert stats["prompt_tokens_cached_total"] == 250
        assert stats["provider_prompt_tokens_total"] == 1000
        assert stats["prefix_cache_hit_ratio"] == 0.25
        assert stats["prefix_cache_hit_ratio_source"] == "provider_usage"
        assert "loom-worker-token" not in json.dumps(payload)
    finally:
        server.shutdown(); server.server_close()


def test_health_publishes_pool_engine_and_stats_without_exposing_credentials():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Engine)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        w = worker("w1")
        object.__setattr__(w, "endpoint", f"http://127.0.0.1:{server.server_address[1]}")
        object.__setattr__(w, "auth_token", "sekret-worker-token-123")
        object.__setattr__(w, "engine", "llama.cpp")
        object.__setattr__(w, "pool", "aux")
        health = HealthManager(CapabilityRegistry([w]), {}, MetricsRegistry())
        assert health.probe_worker("w1") is True
        _, payload = health.check()
        summary = payload["workers"]["w1"]
        assert summary["pool"] == "aux" and summary["engine"] == "llama.cpp"
        assert summary["engine_stats"]["kv_cache_usage"] == 0.5
        assert abs(summary["engine_stats"]["observed_at"] - time.time()) < 5
        assert "sekret-worker-token-123" not in json.dumps(payload)  # credentials are never published
    finally:
        server.shutdown(); server.server_close()


def test_stats_collection_failure_never_changes_health():
    w = worker("w2"); object.__setattr__(w, "engine", "vllm")
    health = HealthManager(CapabilityRegistry([w]), {}, MetricsRegistry())
    _, payload = health.check()
    assert payload["workers"]["w2"]["engine_stats"] is None


def test_stats_refresh_independently_of_health_and_stale_stats_are_not_published():
    from orchestrator_runtime import health as health_module

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Engine)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        w = worker("w3")
        object.__setattr__(w, "endpoint", f"http://127.0.0.1:{server.server_address[1]}")
        object.__setattr__(w, "auth_token", "sekret-worker-token-123")
        object.__setattr__(w, "engine", "llama.cpp")
        hm = HealthManager(CapabilityRegistry([w]), {}, MetricsRegistry())
        hm.collect_all_engine_stats()          # no /v1/models probe involved
        _, payload = hm.check()
        assert payload["workers"]["w3"]["engine_stats"]["requests_waiting"] == 2
        # age the stored observation beyond the publish window: it must disappear, not look current
        hm._engine_stats["w3"]["observed_at"] -= health_module.ENGINE_STATS_MAX_AGE_SECONDS + 1
        _, payload = hm.check()
        assert payload["workers"]["w3"]["engine_stats"] is None
    finally:
        server.shutdown(); server.server_close()


# ----------------------------------------------------------------------------- llama.cpp build 11347 shape
LLAMA_NEW = """llamacpp:prompt_tokens_total 1000
llamacpp:prompt_tokens_cached_total 9000
llamacpp:prompt_seconds_total 12.5
llamacpp:tokens_predicted_total 400
llamacpp:tokens_predicted_seconds_total 5.0
llamacpp:requests_processing 1
llamacpp:requests_deferred 0
"""


def _slot(*, n_ctx=65536, prompt=0, decoded=0, processing=False, processed=0):
    return {"id": 0, "n_ctx": n_ctx, "is_processing": processing, "n_prompt_tokens": prompt,
            "n_prompt_tokens_processed": processed, "next_token": [{"n_decoded": decoded, "n_remain": -1}]}


def test_llama_cached_tokens_drive_prefix_hit_ratio_and_seconds_totals_are_published():
    stats = extract("llama.cpp", LLAMA_NEW)
    assert stats["prefix_cache_hit_ratio"] == 0.9           # 9000 / (9000 + 1000)
    assert stats["prompt_tokens_cached_total"] == 9000 and stats["generation_seconds_total"] == 5.0
    assert stats["kv_cache_usage"] is None                  # this build exposes no KV series: unknown, not zero
    assert extract("llama.cpp", "llamacpp:prompt_tokens_total 7\n")["prefix_cache_hit_ratio"] is None


def test_slots_supply_kv_usage_and_in_flight_tokens_when_metrics_have_no_kv_series():
    idle = extract("llama.cpp", LLAMA_NEW, [_slot(prompt=13107)])
    assert idle["kv_cache_usage"] == 13107 / 65536 and idle["generation_tokens_in_flight"] == 0   # retained context
    prefill = extract("llama.cpp", LLAMA_NEW, [_slot(prompt=4096, decoded=0, processing=True, processed=2048)])
    assert abs(prefill["kv_cache_usage"] - 4096 / 65536) < 1e-9
    assert (prefill["generation_tokens_in_flight"], prefill["prompt_tokens_in_flight"]) == (0, 2048)
    # Once decoding begins (decoded > 0), llama-server has already committed the prompt tokens into
    # llamacpp:prompt_tokens_total; prompt_tokens_in_flight must be 0 to avoid double-counting.
    decoding = extract("llama.cpp", LLAMA_NEW, [_slot(prompt=100, decoded=300, processing=True, processed=23)])
    assert abs(decoding["kv_cache_usage"] - 400 / 65536) < 1e-9
    assert (decoding["generation_tokens_in_flight"], decoding["prompt_tokens_in_flight"]) == (300, 0)


def test_an_engine_kv_series_wins_over_the_slots_estimate_and_bad_slots_are_ignored():
    assert extract("llama.cpp", LLAMA + "", [_slot(prompt=60000)])["kv_cache_usage"] == 0.5
    for bad in (None, [], "x", [{"n_ctx": 0}], [None], [{"n_ctx": 10}, 3]):
        stats = extract("llama.cpp", LLAMA_NEW, bad)
        assert stats["kv_cache_usage"] is None and "generation_tokens_in_flight" not in stats


def test_live_counters_never_go_backwards_within_an_epoch_and_reset_on_engine_restart():
    from orchestrator_runtime.engine_stats import with_live_counters

    def stats(done, flight): return {"generation_tokens_total": done, "generation_tokens_in_flight": flight,
                                     "prompt_tokens_total": 0.0, "prompt_tokens_in_flight": 0.0}
    a = with_live_counters(stats(1000, 300), None);          assert a["generation_tokens_live"] == 1300
    # request finished between the two reads: completed not yet visible, in-flight already gone -> raw sum dips
    b = with_live_counters(stats(1000, 0), a);               assert b["generation_tokens_live"] == 1300
    c = with_live_counters(stats(1420, 0), b);               assert c["generation_tokens_live"] == 1420
    # engine restarted: completed total decreased -> guard resets instead of holding the old high-water mark
    d = with_live_counters(stats(10, 0), c);                 assert d["generation_tokens_live"] == 10
    assert "generation_tokens_live" not in with_live_counters({"generation_tokens_total": 5.0}, None)


def test_live_prompt_counter_does_not_double_count_on_prefill_to_decode_and_heals_when_idle():
    from orchestrator_runtime.engine_stats import with_live_counters

    # Full llama-server lifecycle for a 63,456-token prompt followed by 64 decoded tokens.
    m0 = "llamacpp:prompt_tokens_total 70827\nllamacpp:tokens_predicted_total 198\nllamacpp:requests_processing 1\n"
    m1 = "llamacpp:prompt_tokens_total 134283\nllamacpp:tokens_predicted_total 198\nllamacpp:requests_processing 1\n"
    m2 = "llamacpp:prompt_tokens_total 134283\nllamacpp:tokens_predicted_total 262\nllamacpp:requests_processing 0\n"

    s_pre = with_live_counters(extract("llama.cpp", m0, [_slot(prompt=63456, decoded=0, processing=True, processed=61440)]), None)
    assert s_pre["prompt_tokens_live"] == 70827 + 61440
    # Prefill completes, decode starts: prompt_tokens_total jumps +63456 while /slots still reports processed=63456.
    s_dec = with_live_counters(extract("llama.cpp", m1, [_slot(prompt=63465, decoded=9, processing=True, processed=63456)]), s_pre)
    assert s_dec["prompt_tokens_in_flight"] == 0.0
    assert s_dec["prompt_tokens_live"] == 134283.0
    assert s_dec["generation_tokens_live"] == 207.0
    # Request finishes: counters settle cleanly without freezing future prompts.
    s_idle = with_live_counters(extract("llama.cpp", m2, [_slot(prompt=63520, decoded=0, processing=False, processed=0)]), s_dec)
    assert s_idle["prompt_tokens_live"] == 134283.0
    assert s_idle["generation_tokens_live"] == 262.0

    # Overshoot self-healing: two consecutive idle polls resync live to completed.
    overshot = {"prompt_tokens_total": 100.0, "prompt_tokens_in_flight": 0.0, "prompt_tokens_live": 500.0,
                "generation_tokens_total": 10.0, "generation_tokens_in_flight": 0.0, "generation_tokens_live": 10.0}
    healed = with_live_counters({"prompt_tokens_total": 100.0, "prompt_tokens_in_flight": 0.0,
                                 "generation_tokens_total": 10.0, "generation_tokens_in_flight": 0.0}, overshot)
    assert healed["prompt_tokens_live"] == 100.0


class _LlamaWithSlots(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.headers.get("Authorization") != "Bearer sekret-worker-token-123":
            self.send_response(401); self.end_headers(); return
        if self.path == "/slots":
            body = json.dumps([_slot(prompt=200, decoded=50, processing=True, processed=20)])
        elif self.path == "/metrics":
            body = LLAMA_NEW
        else:
            body = json.dumps({"data": []})
        data = body.encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def log_message(self, *a):
        return


def test_health_collects_slots_for_llama_cpp_and_publishes_live_fields():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LlamaWithSlots)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        w = worker("w4")
        object.__setattr__(w, "endpoint", f"http://127.0.0.1:{server.server_address[1]}")
        object.__setattr__(w, "auth_token", "sekret-worker-token-123")
        object.__setattr__(w, "engine", "llama.cpp")
        hm = HealthManager(CapabilityRegistry([w]), {}, MetricsRegistry())
        hm.collect_all_engine_stats()
        hm.collect_all_engine_stats()
        stats = hm.check()[1]["workers"]["w4"]["engine_stats"]
        assert stats["generation_tokens_live"] == 450 and stats["prompt_tokens_live"] == 1000
        assert abs(stats["kv_cache_usage"] - 250 / 65536) < 1e-9 and stats["prefix_cache_hit_ratio"] == 0.9
    finally:
        server.shutdown(); server.server_close()


def test_a_missing_slots_endpoint_leaves_metrics_stats_intact():
    class NoSlots(_LlamaWithSlots):
        def do_GET(self):  # noqa: N802
            if self.path == "/slots":
                self.send_response(404); self.end_headers(); return
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), NoSlots)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        w = worker("w5")
        object.__setattr__(w, "endpoint", f"http://127.0.0.1:{server.server_address[1]}")
        object.__setattr__(w, "auth_token", "sekret-worker-token-123")
        object.__setattr__(w, "engine", "llama.cpp")
        hm = HealthManager(CapabilityRegistry([w]), {}, MetricsRegistry())
        hm.collect_all_engine_stats()
        stats = hm.check()[1]["workers"]["w5"]["engine_stats"]
        assert stats["generation_tokens_total"] == 400 and stats["kv_cache_usage"] is None
        assert "generation_tokens_live" not in stats
    finally:
        server.shutdown(); server.server_close()


def test_with_observed_fills_gateway_completions_and_ttft():
    stats = extract("llama.cpp", "llamacpp:prompt_tokens_total 7\n")
    out = with_observed(stats, requests_completed=3,
                        ttft={"count": 2, "sum": 0.3, "buckets": {"0.05": 1, "0.1": 1, "+Inf": 2}})
    assert out["requests_completed_total"] == 3
    assert out["requests_completed_source"] == "gateway"
    ttft = out["latency"]["ttft"]
    assert ttft["count"] == 2 and ttft["source"] == "gateway"
    assert [b for b, _ in ttft["buckets"]] == [0.05, 0.1, "+Inf"]
    assert ttft["buckets"][-1] == ["+Inf", 2]


def test_with_observed_never_overrides_engine_values():
    stats = extract("llama.cpp", GUFO)
    before_total = stats["requests_completed_total"]
    before_ttft = stats["latency"]["ttft"]["count"]
    with_observed(stats, requests_completed=999,
                  ttft={"count": 7, "sum": 1.0, "buckets": {"+Inf": 7}})
    assert stats["requests_completed_total"] == before_total
    assert stats["latency"]["ttft"]["count"] == before_ttft
    assert "requests_completed_source" not in stats or stats.get("requests_completed_source") != "gateway"


def test_counter_get_partial_sums_only_matching_series():
    m = MetricsRegistry()
    m.inference_completions_total.inc(2, worker_id="w", outcome="completed", failure_class="none")
    m.inference_completions_total.inc(1, worker_id="w", outcome="failed", failure_class="provider")
    m.inference_completions_total.inc(9, worker_id="other", outcome="completed", failure_class="none")
    assert m.inference_completions_total.get_partial(worker_id="w", outcome="completed") == 2
    assert m.inference_completions_total.get_partial(worker_id="w") == 3
    assert m.inference_completions_total.get_partial(outcome="completed") == 11


def test_health_merges_gateway_observations_into_llama_stats():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LlamaWithSlots)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        w = worker("w6")
        object.__setattr__(w, "endpoint", f"http://127.0.0.1:{server.server_address[1]}")
        object.__setattr__(w, "auth_token", "sekret-worker-token-123")
        object.__setattr__(w, "engine", "llama.cpp")
        metrics = MetricsRegistry()
        metrics.inference_completions_total.inc(4, worker_id="w6", outcome="completed", failure_class="none")
        metrics.inference_ttft_seconds.observe(0.2, worker_id="w6")
        hm = HealthManager(CapabilityRegistry([w]), {}, metrics)
        hm.collect_all_engine_stats()
        stats = hm.check()[1]["workers"]["w6"]["engine_stats"]
        assert stats["requests_completed_total"] == 4
        assert stats["requests_completed_source"] == "gateway"
        assert stats["latency"]["ttft"]["count"] == 1
    finally:
        server.shutdown(); server.server_close()
