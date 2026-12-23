"""Rules, alerts and dashboards are code: they must validate, evaluate correctly and only use metrics that exist."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import jinja2
import yaml

from orchestrator_runtime import MetricsRegistry
from orchestrator_runtime.metrics import Histogram

ROOT = Path(__file__).resolve().parents[1]
OBS = ROOT / "observability"
RULES = OBS / "prometheus/rules/aihost.rules.yml"
PROMTOOL = shutil.which("promtool") or str(Path.home() / ".local/bin/promtool")
have_promtool = Path(PROMTOOL).exists()

# node_exporter series the rules and dashboards rely on (each verified against the live exporter when added).
NODE_METRICS = {
    "node_cpu_seconds_total", "node_memory_MemAvailable_bytes", "node_memory_MemTotal_bytes", "node_memory_Cached_bytes",
    "node_filesystem_avail_bytes", "node_filesystem_size_bytes", "node_systemd_unit_state",
    "node_boot_time_seconds", "node_memory_SwapTotal_bytes", "node_memory_SwapFree_bytes",
    "node_pressure_cpu_waiting_seconds_total", "node_pressure_memory_waiting_seconds_total",
    "node_pressure_io_waiting_seconds_total", "node_disk_read_bytes_total", "node_disk_written_bytes_total",
    "node_disk_io_time_seconds_total", "node_network_receive_bytes_total",
    "node_network_transmit_bytes_total", "node_network_receive_errs_total",
    "node_network_transmit_errs_total",
    "node_pressure_memory_stalled_seconds_total", "node_pressure_io_stalled_seconds_total",
    "node_disk_io_time_weighted_seconds_total", "node_disk_io_now", "node_systemd_units",
}
HRX_LOOM_METRICS = {
    "loom_serve_model_active_requests", "loom_serve_model_queued_requests",
    "loom_serve_model_admission_open", "loom_serve_model_completed_total",
    "loom_serve_model_rejected_total", "loom_serve_model_cancelled_total",
    "loom_serve_model_failed_total", "loom_serve_model_input_tokens_total",
    "loom_serve_model_output_tokens_total", "loom_serve_model_observation",
}
CANARY_METRICS = {
    "aihost_synthetic_canary_success",
    "aihost_synthetic_canary_last_attempt_timestamp_seconds",
    "aihost_synthetic_canary_last_success_timestamp_seconds",
    "aihost_synthetic_canary_duration_seconds",
}
DEADMAN_METRICS = {
    "aihost_deadman_healthy",
    "aihost_deadman_last_check_timestamp_seconds",
}
ALERTMANAGER_METRICS = {
    "alertmanager_alerts",
    "alertmanager_config_last_reload_successful",
    "alertmanager_notifications_total",
    "alertmanager_notifications_failed_total",
}
# Declared in the gateway registry but never emitted today (unused paths): a panel on
# these would be permanently empty, which looks like "no problem" instead of "no data".
NEVER_EMITTED = {
    "aihost_inference_streaming_requests_total",
}


def _gateway_names() -> set[str]:
    names: set[str] = set()
    for metric in MetricsRegistry()._metrics:
        names.add(metric.name)
        if isinstance(metric, Histogram):
            names |= {f"{metric.name}_{suffix}" for suffix in ("bucket", "sum", "count")}
    return names


def _textfile_names() -> set[str]:
    names: set[str] = set()
    for relative in (
        "roles/monitoring/files/write-textfile-metrics.sh",
        "scripts/aihost-posture-exporter",
    ):
        script = (ROOT / relative).read_text()
        names |= set(re.findall(r"\baihost_[a-z0-9_]+", script))
    return names


def _exprs_in_rules() -> list[str]:
    doc = yaml.safe_load(RULES.read_text())
    return [r["expr"] for g in doc["groups"] for r in g["rules"]]


def _recorded() -> set[str]:
    doc = yaml.safe_load(RULES.read_text())
    return {r["record"] for g in doc["groups"] for r in g["rules"] if "record" in r}


def _exprs_in_dashboards() -> list[tuple[str, str]]:
    found = []
    for path in sorted((OBS / "grafana/dashboards").glob("*.json")):
        for panel in json.loads(path.read_text())["panels"]:
            for target in panel.get("targets", []):
                found.append((path.name, target["expr"]))
    for path in sorted((ROOT / "roles/observability/templates").glob("aihost-*.json.j2")):
        text = path.read_text()
        for raw in re.findall(r'"expr":\s*"((?:\\.|[^"])*)"', text):
            found.append((path.name, json.loads('"' + raw + '"')))
    return found


def _referenced(expr: str) -> set[str]:
    without_labels = re.sub(r"\{[^{}]*\}", "", expr)
    return set(re.findall(r"\b(?:aihost|node|homelab_ai|loom|alertmanager)[_:][A-Za-z0-9_:]*", without_labels))


def test_every_referenced_metric_exists_and_is_actually_emitted():
    known = (_gateway_names() | _textfile_names() | _recorded() | NODE_METRICS | HRX_LOOM_METRICS | CANARY_METRICS
             | DEADMAN_METRICS | ALERTMANAGER_METRICS)
    problems = []
    for expr in _exprs_in_rules() + [e for _, e in _exprs_in_dashboards()]:
        for name in _referenced(expr):
            if name not in known:
                problems.append(f"unknown metric {name} in: {expr[:90]}")
            if name in NEVER_EMITTED:
                problems.append(f"{name} is never emitted but is used in: {expr[:90]}")
    assert not problems, "\n".join(problems)


def test_every_recording_rule_is_used_somewhere_and_follows_the_naming_convention():
    expressions = _exprs_in_rules() + [e for _, e in _exprs_in_dashboards()]
    for name in _recorded():
        assert re.fullmatch(r"aihost:[a-z0-9_]+:[a-z0-9_]+", name), f"{name} must be level:metric:operations"
    unused = [n for n in _recorded() if not any(n in e for e in expressions)]
    assert not unused, f"recorded but never used by an alert, another rule or a panel: {unused}"


def test_alerts_have_severity_and_a_summary_and_wait_before_firing():
    doc = yaml.safe_load(RULES.read_text())
    alerts = [r for g in doc["groups"] for r in g["rules"] if "alert" in r]
    assert alerts
    for a in alerts:
        assert a["labels"]["severity"] in ("warning", "critical"), a["alert"]
        assert a["annotations"]["summary"], a["alert"]
        assert a.get("for"), f"{a['alert']} must have a for: duration so a single bad scrape cannot page"


def test_committed_dashboards_match_the_generator_and_are_well_formed():
    result = subprocess.run([sys.executable, str(OBS / "tools/build_dashboards.py"), "--check"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    for path in (OBS / "grafana/dashboards").glob("*.json"):
        board = json.loads(path.read_text())
        assert board["uid"] and board["title"] and board["panels"]
        ids = [p["id"] for p in board["panels"]]
        assert len(ids) == len(set(ids)), "panel ids must be unique"
        for panel in board["panels"]:
            if panel["type"] not in {"stat", "timeseries", "bargauge", "gauge", "table"}:
                continue
            assert panel["description"], f"{path.name}: '{panel['title']}' needs a description"
            assert panel["fieldConfig"]["defaults"].get("unit"), f"{path.name}: '{panel['title']}' needs a unit"
            assert panel["targets"], panel["title"]


DASHBOARD_TEMPLATES = (
    "aihost-host-overview",
    "aihost-inference",
    "aihost-host",
    "observability-stack-health",
    "aihost-slo-executive",
    "aihost-security-compliance",
    "agentic-itsm",
)
DASHBOARD_UIDS = {
    "aihost-host-overview": "aihost-appliance-telemetry",
    "aihost-inference": "aihost-inference",
    "aihost-host": "aihost-host",
    "observability-stack-health": "observability-stack-health",
    "aihost-slo-executive": "aihost-slo-executive",
    "aihost-security-compliance": "aihost-security-compliance",
    "agentic-itsm": "agentic-itsm",
}
ALLOWED_DATASOURCE_UIDS = {"${DS_PROMETHEUS}", "loki", "tempo"}
SPLIT_SCRAPE_PREFIXES = (
    "node_", "aihost_gpu_", "aihost_llama_", "aihost_metrics_", "aihost_reconciliation_",
    "aihost_worker_", "aihost_engine_", "aihost_inference_", "aihost_http_", "aihost_scheduler_",
    "aihost_auto_route_", "aihost_route_", "aihost_authority_", "aihost_guardrail_",
    "aihost_gateway_", "aihost_outcomes_", "aihost_requests_", "aihost_retries_",
    "aihost_shadow_", "aihost_streaming_", "aihost_reasoning_", "aihost_prompt_token",
    "aihost_client_", "aihost_local_origin_", "aihost_preflight_", "aihost_evidence_",
    "aihost_cais_", "aihost_ttft_", "aihost_hrx_loom_metrics_", "loom_", "homelab_ai_",
    "aihost_completion_", "aihost_provider_", "aihost_max_tokens_", "aihost_circuit_breaker_",
    "aihost_admission_", "aihost_trace_",
)


def _template_board(name: str) -> dict:
    raw = (ROOT / "roles/observability/templates" / f"{name}.json.j2").read_text()
    body = raw.split("{% raw %}", 1)[1].rsplit("{% endraw %}", 1)[0]
    return json.loads(body)


def test_all_dashboard_templates_are_well_formed_with_unique_ids_and_datasources():
    for name in DASHBOARD_TEMPLATES:
        board = _template_board(name)
        assert board["uid"] == DASHBOARD_UIDS[name] and board["title"] and board["panels"]
        ids = [panel["id"] for panel in board["panels"]]
        assert len(ids) == len(set(ids)), f"{name}: panel IDs must be unique"
        variables = {v["name"]: v for v in board["templating"]["list"]}
        assert "DS_PROMETHEUS" in variables
        assert variables["DS_PROMETHEUS"]["type"] == "datasource"
        for panel in board["panels"]:
            if panel["type"] == "row":
                continue
            for holder in (panel, *panel.get("targets", [])):
                datasource = holder.get("datasource")
                if datasource is None:
                    continue
                if datasource.get("type") == "prometheus":
                    assert datasource.get("uid") == "${DS_PROMETHEUS}", f"{name}: {panel['title']}"
                else:
                    assert datasource.get("uid") in ALLOWED_DATASOURCE_UIDS, f"{name}: {panel['title']}"
            if panel["type"] in {"stat", "timeseries", "bargauge", "gauge", "table"}:
                assert panel.get("description"), f"{name}: '{panel['title']}' needs a description"
                assert panel["fieldConfig"]["defaults"].get("unit"), f"{name}: '{panel['title']}' needs a unit"
                assert panel.get("targets"), f"{name}: '{panel['title']}' needs a target"


def test_dashboard_templating_variables_are_used_where_declared():
    expected = {
        "aihost-host-overview": ["DS_PROMETHEUS", "instance"],
        "aihost-inference": ["DS_PROMETHEUS", "instance", "worker", "model"],
        "aihost-host": ["DS_PROMETHEUS", "instance"],
        "observability-stack-health": ["DS_PROMETHEUS"],
        "aihost-slo-executive": ["DS_PROMETHEUS", "instance"],
        "aihost-security-compliance": ["DS_PROMETHEUS", "instance"],
        "agentic-itsm": ["DS_PROMETHEUS"],
    }
    for name in DASHBOARD_TEMPLATES:
        board = _template_board(name)
        assert [v["name"] for v in board["templating"]["list"]] == expected[name]
        exprs = "\n".join(t.get("expr", "") for p in board["panels"] for t in p.get("targets", []))
        for variable in ("$instance", "$worker", "$model"):
            if variable.lstrip("$") in expected[name]:
                assert variable in exprs, f"{name}: declared {variable} is never used"


def test_gpu_memory_dashboards_use_92_warn_and_96_critical_thresholds():
    for name in ("aihost-host-overview", "aihost-host"):
        board = _template_board(name)
        ratio_panels = [
            p for p in board["panels"]
            if any("aihost:gpu_vram_usage_ratio:ratio" in t.get("expr", "") for t in p.get("targets", []))
        ]
        assert ratio_panels, name
        for panel in ratio_panels:
            steps = panel["fieldConfig"]["defaults"]["thresholds"]["steps"]
            values = {step["value"] for step in steps}
            assert {0.92, 0.96} <= values, f"{name}: {panel['title']} missing 92/96 thresholds"
            assert "92%" in panel["description"] and "96%" in panel["description"]
    rules = yaml.safe_load(RULES.read_text())
    gpu_memory = [r for g in rules["groups"] for r in g["rules"]
                  if r.get("alert") in {"AihostGpuMemoryPressureWarning", "AihostGpuMemoryPressureCritical"}]
    by_name = {r["alert"]: r for r in gpu_memory}
    assert "> 0.92" in by_name["AihostGpuMemoryPressureWarning"]["expr"]
    assert "> 0.96" in by_name["AihostGpuMemoryPressureCritical"]["expr"]


def test_split_scrape_dashboard_queries_pin_job_labels_to_avoid_duplicate_series():
    prefixes = "|".join(re.escape(prefix) for prefix in SPLIT_SCRAPE_PREFIXES)
    selector = re.compile(r"\b((?:" + prefixes + r")[A-Za-z0-9_:]*)(?:\{([^{}]*)\})?")
    problems = []
    for name in DASHBOARD_TEMPLATES:
        board = _template_board(name)
        for panel in board["panels"]:
            for target in panel.get("targets", []):
                expr = target.get("expr", "")
                for match in selector.finditer(expr):
                    metric, labels = match.group(1), match.group(2) or ""
                    if "job=" not in labels:
                        problems.append(f"{name}: {panel['title']} plots {metric} without a job label: {expr[:90]}")
    assert not problems, "\n".join(problems)


def test_aiops_dashboards_expose_canary_deadman_and_alertmanager_health():
    board = _template_board("observability-stack-health")
    exprs = {t.get("expr", "") for p in board["panels"] for t in p.get("targets", [])}
    assert "aihost_synthetic_canary_success" in exprs
    assert "aihost_deadman_healthy" in exprs
    assert "time() - aihost_deadman_last_check_timestamp_seconds" in exprs
    assert any("alertmanager_alerts" in e and 'state="active"' in e for e in exprs)
    assert any("alertmanager_alerts" in e and 'state="suppressed"' in e for e in exprs)
    titles = {p.get("title") for p in board["panels"]}
    assert {"Synthetic canary success", "Canary heartbeat age", "Dead-man switch health",
            "Dead-man check age", "Alertmanager active alerts",
            "Alertmanager inhibited/suppressed alerts"} <= titles


def test_overview_uses_current_worker_units():
    board = _template_board("aihost-host-overview")
    exprs = {t.get("expr", "") for p in board["panels"] for t in p.get("targets", [])}
    assert any('name="aihost-llama-gpu0.service"' in e for e in exprs)
    assert any('name="aihost-strata-worker.service"' in e for e in exprs)
    assert not any("aihost-llama-worker1.service" in e or "aihost-llama-worker2.service" in e for e in exprs)


def test_loom_age_uses_plotted_time_even_when_evaluator_repeats_samples():
    board = json.loads((OBS / "grafana/dashboards/aihost-host.json").read_text())
    panel = next(p for p in board["panels"] if p["title"] == "Loom telemetry scrape age")
    target, = panel["targets"]
    assert target["range"] and target["expr"] == (
        'aihost_hrx_loom_metrics_scrape_timestamp_seconds{job="aihost_gateway",instance=~"$instance"} * 1000'
    )
    transform, = panel["transformations"]
    assert transform["id"] == "calculateField"
    options = transform["options"]
    assert options["mode"] == "binary" and options["replaceFields"] and options["timeSeries"]
    binary = options["binary"]
    assert binary["operator"] == "-"
    assert binary["left"]["matcher"] == {"id": "byName", "options": "Time"}
    assert binary["right"]["matcher"] == {"id": "byName", "options": target["legendFormat"]}
    assert panel["fieldConfig"]["defaults"]["unit"] == "ms"
    samples = [(30, 0), (45, 0), (60, 0), (75, 70)]
    scale = int(target["expr"].split()[-1])
    frames = [{"Time": t * 1000, target["legendFormat"]: attempt * scale} for t, attempt in samples]
    left, right = (binary[side]["matcher"]["options"] for side in ("left", "right"))
    assert [frame[left] - frame[right] for frame in frames] == [30000, 45000, 60000, 5000]


def test_hrx_loom_dashboard_and_template_alerts_cover_live_engine_telemetry():
    host_dashboard = json.loads((OBS / "grafana/dashboards/aihost-host.json").read_text())
    panel_exprs = {target["expr"] for panel in host_dashboard["panels"] for target in panel.get("targets", [])}
    for metric in ("loom_serve_model_active_requests", "loom_serve_model_queued_requests",
                   "loom_serve_model_completed_total", "aihost_hrx_loom_metrics_scrape_success"):
        matching = [expr for expr in panel_exprs if expr.startswith(f"{metric}{{")]
        assert matching, f"{metric} must be plotted with explicit job/instance labels"
        assert all('job="aihost_gateway"' in expr for expr in matching)
    outcome = next(panel for panel in host_dashboard["panels"] if panel.get("title") == "Loom telemetry scrape outcome")
    age = next(panel for panel in host_dashboard["panels"] if panel.get("title") == "Loom telemetry scrape age")
    assert outcome["fieldConfig"]["defaults"]["unit"] == "short"
    assert age["fieldConfig"]["defaults"]["unit"] == "ms"

    template = (ROOT / "roles/observability/templates/vmalert-recording-rules.yml.j2").read_text()
    for alert in ("HRXLoomMetricsScrapeFailed", "HRXLoomMetricsScrapeStale", "HRXLoomMetricsBridgeMissing"):
        assert f"alert: {alert}" in template
    assert "latest local scrape-attempt timestamp" in template
    template_env = jinja2.Environment()
    template_env.filters["bool"] = bool
    rendered = template_env.from_string(template).render(
        observability_vllm_recording_rules_enabled=False
    )
    rendered_rules = yaml.safe_load(rendered)
    alerts = {rule["alert"]: rule for group in rendered_rules["groups"] for rule in group["rules"] if "alert" in rule}
    assert alerts["HRXLoomMetricsScrapeFailed"]["labels"]["severity"] == "critical"
    assert alerts["HRXLoomMetricsScrapeStale"]["for"] == "1m"
    assert alerts["HRXLoomMetricsBridgeMissing"]["for"] == "3m"


@pytest.mark.skipif(not have_promtool, reason="promtool is not installed (a test-time dependency only)")
def test_promtool_accepts_the_rules_and_the_example_config():
    for args in (["check", "rules", str(RULES)], ["check", "config", str(OBS / "prometheus/prometheus.example.yml")]):
        result = subprocess.run([PROMTOOL, *args], capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(not have_promtool, reason="promtool is not installed (a test-time dependency only)")
def test_promtool_unit_tests_for_every_rule_pass():
    result = subprocess.run([PROMTOOL, "test", "rules", str(OBS / "prometheus/tests/aihost.rules.test.yml")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_aiops_rules_match_deployment():
    template = (ROOT / "roles/observability/templates/vmalert-recording-rules.yml.j2").read_text()
    group = next(g for g in yaml.safe_load(RULES.read_text())["groups"] if g["name"] == "aihost_aiops")
    assert {r["alert"] for r in group["rules"] if "alert" in r} == {
        "AIHostHighTTFTAnomaly", "AIHostFrequentFailover", "AIHostGPUMemoryExhaustionPredicted",
        "AIHostGTTHeadroomPredicted", "AIHostRapidMemoryClimb", "AihostITLDegradation",
        "AihostITLJitterHigh", "AihostInFlightFailoverSpike"}
    assert "AihostITLDegradation" in template and "AihostInFlightFailoverSpike" in template


def test_notifier_uses_file_auth_and_pinned_remote_tls():
    template = (ROOT / "roles/observability/templates/aihost-observability-vmalert.service.j2").read_text()
    defaults = yaml.safe_load((ROOT / "roles/observability/defaults/main.yml").read_text())
    inventory = yaml.safe_load((ROOT / "inventory/production/host_vars/grafana.yml").read_text())
    env = jinja2.Environment(trim_blocks=True)
    unit = env.from_string(template)
    assert "-notifier.url=http://127.0.0.1:9093" in unit.render(defaults)
    assert "-notifier.url=http://127.0.0.1:9093" in unit.render(defaults | inventory)
    alertmanager = env.from_string((ROOT / "roles/observability/templates/alertmanager.yml.j2").read_text()).render(defaults | inventory)
    config = yaml.safe_load(alertmanager)
    assert config["route"]["receiver"] == "aihost-webhook"
    assert config["route"]["group_wait"] == "30s" and config["route"]["group_interval"] == "5m" and config["route"]["repeat_interval"] == "4h"
    webhook = config["receivers"][0]["webhook_configs"][0]
    assert webhook["url"] == "https://10.0.8.5:8443/aiops/webhook/api/v2/alerts"
    assert webhook["http_config"]["bearer_token_file"] == "/etc/local-ai/observability/vmalert/monitoring.token"
    assert webhook["http_config"]["tls_config"]["ca_file"] == "/etc/local-ai/observability/vmalert/gateway-ca.crt"
    assert any("OrchestratorGatewayDown" in str(rule.get("source_matchers")) for rule in config["inhibit_rules"])
    assert any("AihostTargetDown" in str(rule.get("source_matchers")) for rule in config["inhibit_rules"])


def test_forecasts_use_host_memory_pool():
    group = next(g for g in yaml.safe_load(RULES.read_text())["groups"] if g["name"] == "aihost_aiops")
    for name, host in [("AIHostGPUMemoryExhaustionPredicted", "ai-5820-01"),
                       ("AIHostGTTHeadroomPredicted", "ai-ms-s1-max-01")]:
        rule = next(r for r in group["rules"] if r.get("alert") == name)
        assert rule["labels"]["severity"] == "warning"
        assert all(part in rule["expr"] for part in ("predict_linear(", "21600", host, "or vector(0)"))


def test_memory_climb_window():
    group = next(g for g in yaml.safe_load(RULES.read_text())["groups"] if g["name"] == "aihost_aiops")
    rule = next(r for r in group["rules"] if r.get("alert") == "AIHostRapidMemoryClimb")
    assert "deriv(aihost:gpu_vram_usage_ratio:ratio[30m])" in rule["expr"]
    assert "or vector(0)" in rule["expr"] and rule["labels"]["severity"] == "warning"


def test_workers_healthy_has_idle_value():
    board = json.loads((OBS / "grafana/dashboards/aihost-inference.json").read_text())
    panel = next(p for p in board["panels"] if p["title"] == "Workers healthy")
    assert panel["targets"][0]["expr"].endswith(" or vector(0)")


def test_energy_scrapes_share_host_identity():
    jobs = yaml.safe_load((OBS / "prometheus/prometheus.example.yml").read_text())["scrape_configs"]
    assert [j["static_configs"][0]["labels"].get("instance") for j in jobs] == ["ai-5820-01"] * 2
    keep = jobs[1]["metric_relabel_configs"][0]
    assert keep["action"] == "keep"
    assert re.fullmatch(keep["regex"], "aihost_gpu_energy_joules_total")
    assert not re.fullmatch(keep["regex"], "aihost_worker_info")
    assert not re.fullmatch(keep["regex"], "aihost_engine_generation_tokens_total")


def test_deployed_host_rules_and_worker_units():
    template = (ROOT / "roles/observability/templates/vmalert-recording-rules.yml.j2").read_text()
    env = jinja2.Environment()
    env.filters["bool"] = bool
    rendered = env.from_string(template).render(observability_vllm_recording_rules_enabled=False)

    def expressions(source):
        return {r.get("record", r.get("alert")): r["expr"]
                for g in yaml.safe_load(source)["groups"] for r in g["rules"]}

    deployed = expressions(rendered)
    example = expressions(RULES.read_text())
    for key in ("aihost:gpu_temperature_headroom_celsius:min", "AihostWorkerEngineStatsMissing",
                "AihostMetricsFileStale"):
        assert deployed[key] == example[key].replace('job="node"', 'job="aihost"')
    pattern = re.search(r'name=~"([^"]+)"', deployed["InferenceWorkerDown"]).group(1)
    assert re.fullmatch(pattern, "aihost-llama-gpu0.service")
    assert re.fullmatch(pattern, "aihost-strata-worker.service")
    assert not re.fullmatch(pattern, "aihost-llama-worker1.service")


def test_gateway_outage_notifications_without_gateway(tmp_path):
    import http.server
    import threading
    import time

    script = ROOT / "roles/observability/files/notify-outages.py"
    payload = {"status": "success", "data": {"alerts": [
        {"state": "firing", "labels": {"alertname": "OrchestratorGatewayDown", "instance": "a"}},
        {"state": "firing", "labels": {"alertname": "AihostTargetDown", "instance": "b"}},
        {"state": "pending", "labels": {"alertname": "OrchestratorGatewayDown", "instance": "c"}},
    ]}}
    state = {"alerts": "ok", "vm": "ok", "rules": "ok", "alloy": "ok", "canary": "ok"}
    imports = []

    class Evaluator(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode()
            if self.path != "/api/v1/import/prometheus":
                self.send_response(404); self.end_headers(); return
            imports.append(body)
            self.send_response(204); self.end_headers()

        def do_GET(self):
            if self.path == "/api/v1/alerts":
                if state["alerts"] != "ok":
                    self.send_response(200); self.end_headers()
                    self.wfile.write(json.dumps({"status": "error", "data": {"alerts": []}}).encode())
                    return
                body = json.dumps(payload).encode()
            elif self.path == "/health":
                if state["vm"] != "ok":
                    self.send_response(503); self.end_headers(); self.wfile.write(b"down"); return
                body = b"OK"
            elif self.path == "/api/v1/rules":
                if state["rules"] != "ok":
                    self.send_response(200); self.end_headers()
                    self.wfile.write(json.dumps({"status": "success", "data": {"groups": [
                        {"name": "g", "rules": [{"health": "err", "lastError": "bad"}]}]}}).encode())
                    return
                body = json.dumps({"status": "success", "data": {"groups": [{"name": "g", "rules": [
                    {"health": "ok", "lastError": ""}]}]}}).encode()
            elif self.path == "/api/v0/web/components":
                if state["alloy"] != "ok":
                    self.send_response(503); self.end_headers(); self.wfile.write(b"down"); return
                body = json.dumps([
                    {"name": "prometheus.scrape", "health": {"state": "healthy"}},
                    {"name": "prometheus.remote_write", "health": {"state": "healthy"}}]).encode()
            elif self.path.startswith("/api/v1/query?"):
                if state["vm"] != "ok":
                    self.send_response(503); self.end_headers(); self.wfile.write(b"down"); return
                stamp = time.time() - (30 if state["canary"] == "ok" else 1300)
                body = json.dumps({"status": "success", "data": {"result": [
                    {"metric": {}, "value": [time.time(), str(stamp)]}]}}).encode()
            else:
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

    with http.server.HTTPServer(("127.0.0.1", 0), Evaluator) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_port

        def notify():
            return subprocess.run([sys.executable, str(script), str(port), str(tmp_path),
                                   "--vm-port", str(port), "--alloy-port", str(port)],
                                  capture_output=True, text=True, timeout=6)

        try:
            result = notify()
            assert result.returncode == 0, result.stderr
            assert imports and 'aihost_deadman_healthy{instance="grafana"} 1' in imports[-1]
            assert 'aihost_deadman_last_check_timestamp_seconds{instance="grafana"}' in imports[-1]
            assert result.stdout.splitlines() == [
                "<2>FIRING AihostTargetDown instance=b", "<2>FIRING OrchestratorGatewayDown instance=a"]
            assert notify().stdout == ""
            state["alerts"] = "error"
            failed = notify()
            assert failed.returncode != 0 and "RESOLVED" not in failed.stdout
            assert "FIRING ObservabilityDeadman instance=grafana component=vmalert-alerts" in failed.stdout
            assert 'aihost_deadman_healthy{instance="grafana"} 0' in imports[-1]
            state["alerts"] = "ok"
            state["vm"] = "down"
            failed = notify()
            assert failed.returncode != 0
            assert "RESOLVED ObservabilityDeadman instance=grafana component=vmalert-alerts" in failed.stdout
            assert "FIRING ObservabilityDeadman instance=grafana component=victoriametrics" in failed.stdout
            state["vm"] = "ok"
            state["canary"] = "stale"
            failed = notify()
            assert failed.returncode != 0
            assert "RESOLVED ObservabilityDeadman instance=grafana component=victoriametrics" in failed.stdout
            assert "FIRING ObservabilityDeadman instance=grafana component=canary" in failed.stdout
            state["canary"] = "ok"
            payload["data"]["alerts"] = []
            recovered = notify()
            assert recovered.returncode == 0, recovered.stderr
            lines = recovered.stdout.splitlines()
            assert "<5>RESOLVED AihostTargetDown instance=b" in lines
            assert "<5>RESOLVED OrchestratorGatewayDown instance=a" in lines
            assert "<5>RESOLVED ObservabilityDeadman instance=grafana component=canary" in lines
        finally:
            server.shutdown()
            thread.join()


def test_outage_notifier_provisioned_before_gateway_access():
    role = ROOT / "roles/observability"
    tasks = (role / "tasks/aiops.yml").read_text()
    assert tasks.index("aihost-outages.timer") < tasks.index("ansible.builtin.slurp")
    unit = (role / "templates/aihost-outages.service.j2").read_text()
    assert "notify-outages.py {{ observability_vmalert_http_port }}" in unit
    assert "StandardOutput=journal" in unit and "StateDirectory=aihost-outages" in unit
    assert "OnUnitActiveSec=30s" in (role / "files/aihost-outages.timer").read_text()


@pytest.mark.skipif(not have_promtool, reason="promtool is not installed")
def test_worker_down_fires_for_current_inventory_only(tmp_path):
    host = yaml.safe_load((ROOT / "inventory/production/host_vars/ai-5820-01.yml").read_text())
    current = [host["llama_cpp_container_workers"]["worker1"]["service_name"], host["strata_worker_service_name"]]
    retired = ["aihost-llama-worker1.service", "aihost-llama-worker2.service"]
    source = (ROOT / "roles/observability/templates/vmalert-recording-rules.yml.j2").read_text()
    env = jinja2.Environment()
    env.filters["bool"] = bool
    rendered = env.from_string(source).render(observability_vllm_recording_rules_enabled=False)
    rule, = [r for g in yaml.safe_load(rendered)["groups"] for r in g["rules"]
             if r.get("alert") == "InferenceWorkerDown"]
    (tmp_path / "worker.yml").write_text(yaml.safe_dump({"groups": [{"name": "worker", "rules": [rule]}]}))
    expected = [{
        "exp_labels": dict(instance="ai-5820-01", name=name, state="active", severity="critical", service="inference"),
        "exp_annotations": {
            "summary": f"Inference worker {name} is DOWN",
            "description": f"Worker service {name} is not in active state on ai-5820-01.",
            "current_value": "0",
            "threshold": "1",
            "runbook_hint": "Inspect worker unit, engine logs and drain state; restart through managed recovery",
        },
    } for name in current]
    case = {
        "interval": "30s",
        "input_series": [
            {"series": f'node_systemd_unit_state{{instance="ai-5820-01",name="{name}",state="active"}}',
             "values": "0x4"} for name in current + retired],
        "alert_rule_test": [
            {"alertname": rule["alert"], "eval_time": "30s", "exp_alerts": []},
            {"alertname": rule["alert"], "eval_time": "1m", "exp_alerts": expected}],
    }
    (tmp_path / "test.yml").write_text(yaml.safe_dump({
        "rule_files": ["worker.yml"], "evaluation_interval": "30s", "tests": [case]}))
    result = subprocess.run([PROMTOOL, "test", "rules", "test.yml"], cwd=tmp_path,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(not have_promtool, reason="promtool is not installed")
def test_example_scrapes_produce_energy_per_token(tmp_path):
    jobs = yaml.safe_load((OBS / "prometheus/prometheus.example.yml").read_text())["scrape_configs"]

    def series(job, metric, values):
        target = job["static_configs"][0]
        instance = target.get("labels", {}).get("instance", target["targets"][0])
        return {"series": f'{metric},instance="{instance}",job="{job["job_name"]}"}}', "values": values}

    gateway, node = jobs
    record = "aihost:joules_per_generated_token_incl_idle:rate15m"
    case = {
        "interval": "1m",
        "input_series": [
            series(node, 'aihost_gpu_energy_joules_total{domain="card",gpu="0"', "0+120x16"),
            series(gateway, 'aihost_worker_info{worker_id="w1",gpu="0"', "1x16"),
            series(gateway, 'aihost_engine_generation_tokens_total{worker_id="w1"', "0+60x16"),
        ],
        "promql_expr_test": [{"expr": record, "eval_time": "15m", "exp_samples": [
            {"labels": record + '{instance="ai-5820-01",worker_id="w1"}', "value": 2}]}],
    }
    board = json.loads((OBS / "grafana/dashboards/aihost-host.json").read_text())
    panel = next(p for p in board["panels"] if p["title"].startswith("Energy per generated token"))
    target = panel["targets"][0]
    case["input_series"].extend([
        series(node, 'aihost_gpu_energy_joules_total{domain="card",gpu="1"', "0+120x16"),
        series(gateway, 'aihost_worker_info{worker_id="idle",gpu="1"', "1x16"),
        series(gateway, 'aihost_engine_generation_tokens_total{worker_id="idle"', "0x16"),
        series(gateway, 'aihost_worker_info{worker_id="unknown",gpu="2"', "1x16"),
        series(gateway, 'aihost_engine_generation_tokens_total{worker_id="unknown"', "0x16"),
    ])
    case["promql_expr_test"].append({
        "expr": target["expr"].replace("$instance", ".*").replace("$worker", ".*").replace("$model", ".*"),
        "eval_time": "15m", "exp_samples": [
            {"labels": record + '{instance="ai-5820-01",worker_id="w1"}', "value": 2},
            {"labels": '{instance="ai-5820-01",worker_id="idle"}', "value": 0},
        ],
    })
    fixture = tmp_path / "energy.yml"
    fixture.write_text(yaml.safe_dump({"rule_files": [str(RULES)], "tests": [case]}))
    result = subprocess.run([PROMTOOL, "test", "rules", str(fixture)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr


def test_outage_journal_labels_are_extracted_at_source():
    config = (ROOT / "roles/observability/templates/config.alloy.j2").read_text()
    source = config.split('loki.source.journal "system" {', 1)[1].split("\n}", 1)[0]
    assert "relabel_rules = loki.relabel.journal.rules" in source
    assert "[loki.write.loki.receiver]" in source
    rules = config.split('loki.relabel "journal" {', 1)[1].split("\n}", 1)[0]
    for key, label in [("__journal__systemd_unit", "unit"), ("__journal_priority_keyword", "level")]:
        assert f'source_labels = ["{key}"]' in rules and f'target_label  = "{label}"' in rules


def test_operator_directory_modes():
    tasks = yaml.safe_load((ROOT / "roles/observability/tasks/aiops_status.yml").read_text())
    paths = [task["ansible.builtin.file"] for task in tasks if "ansible.builtin.file" in task]
    operator = [entry for entry in paths if entry.get("path", "").endswith(("/.local/bin", "/.config/systemd/user"))]
    assert len(operator) == 2
    assert [entry.get("mode") for entry in operator] == ["u+rwx,go-w", "0700"]


def test_gateway_rule_reload_retries(tmp_path):
    role = ROOT / "roles/observability"
    tasks = yaml.safe_load((role / "tasks/gateway_telemetry.yml").read_text())
    handlers = yaml.safe_load((role / "handlers/main.yml").read_text())
    block = tasks[-1]["block"]
    actions = block[2:-1]
    listeners = [task for task in handlers if task.get("listen") == "Apply gateway recording rules"]
    signals = tmp_path / "signals"
    for task in actions + listeners:
        if "ansible.builtin.command" in task:
            assert "--signal=HUP aihost-observability-vmalert.service" in task["ansible.builtin.command"]
            task["ansible.builtin.command"] = f"/bin/sh {tmp_path}/signal"
    (tmp_path / "signal").write_text(f"echo hup >> {signals}\ntest -f {tmp_path}/ready\n")
    rules = tmp_path / "vmalert/recording-rules.yml"
    rules.parent.mkdir()
    rules.write_text("old")
    play = tmp_path / "reload.yml"
    play.write_text(yaml.safe_dump([dict(hosts="localhost", gather_facts=False,
                                         vars=dict(observability_config_dir=str(tmp_path), merged_rules="new",
                                                   rules_differ="{{ lookup('file', '" + str(rules) + "') != 'new' }}"),
                                         tasks=actions, handlers=listeners)]))
    command = [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", "-c", "local", str(play)]
    for expected in (1, 2, 2):
        result = subprocess.run(command, capture_output=True, text=True, timeout=45)
        assert (result.returncode == 0) == (expected == 2), result.stdout
        assert rules.read_text() == "new"
        assert signals.read_text().splitlines() == ["hup"] * expected
        (tmp_path / "ready").touch()


def test_rules_file_matches_deployed_template_and_promtool_drift_check():
    result = subprocess.run([sys.executable, str(OBS / "tools/render_rules.py"), "--check"],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    if have_promtool:
        checked = subprocess.run([PROMTOOL, "check", "rules", str(RULES)], capture_output=True, text=True)
        assert checked.returncode == 0, checked.stdout + checked.stderr


def test_alloy_fast_gateway_and_slow_host_scrape_split():
    template = (ROOT / "roles/observability/templates/config.alloy.j2").read_text()
    env = jinja2.Environment()
    env.filters["bool"] = bool
    rendered = env.from_string(template).render(
        observability_scrape_aihost_enabled=True,
        observability_scrape_aihost_endpoint="10.0.8.5:9100",
        observability_aihost_instance="ai-5820-01",
        observability_scrape_aihost_extra_targets=[{"endpoint": "10.0.8.6:9100", "instance": "ai-ms-s1-max-01"}],
        observability_alloy_http_port=12345,
        observability_vm_http_port=8428,
        observability_vmalert_http_port=8880,
        observability_alertmanager_http_port=9093,
        observability_loki_enabled=False,
        observability_tempo_enabled=False,
        observability_vllm_scrape_enabled=False,
        observability_textfile_metrics_dir="/var/lib/local-ai/metrics",
    )
    assert 'prometheus.scrape "aihost"' in rendered
    assert 'prometheus.scrape "aihost_gateway"' in rendered
    blocks = {name: rendered.split(f'prometheus.scrape "{name}"', 1)[1].split("\n}", 1)[0]
              for name in ("aihost", "aihost_gateway", "observability_self")}
    assert 'scrape_interval = "30s"' in blocks["aihost"]
    assert 'scrape_interval = "10s"' in blocks["aihost_gateway"]
    assert 'scrape_interval = "60s"' in blocks["observability_self"]
    assert '"127.0.0.1:9093"' in blocks["observability_self"] and '"job" = "alertmanager"' in blocks["observability_self"]
    relabel = {name: rendered.split(f'prometheus.relabel "{name}"', 1)[1].split("\n}", 1)[0]
               for name in ("aihost", "aihost_gateway")}
    assert 'action        = "keep"' in relabel["aihost"] and 'action        = "keep"' in relabel["aihost_gateway"]
    host_keep = relabel["aihost"].split('regex         = "', 1)[1].split('"', 1)[0]
    gateway_keep = relabel["aihost_gateway"].split('regex         = "', 1)[1].split('"', 1)[0]
    assert re.fullmatch(host_keep, "aihost_gpu_vram_used_bytes")
    assert re.fullmatch(host_keep, "node_cpu_seconds_total")
    assert re.fullmatch(host_keep, "up")
    assert not re.fullmatch(host_keep, "aihost_inference_completions_total")
    assert not re.fullmatch(host_keep, "loom_serve_model_active_requests")
    assert re.fullmatch(gateway_keep, "aihost_inference_completions_total")
    assert re.fullmatch(gateway_keep, "aihost_worker_health_status")
    assert re.fullmatch(gateway_keep, "aihost_gateway_metrics_last_success_timestamp_seconds")
    assert re.fullmatch(gateway_keep, "loom_serve_model_active_requests")
    assert re.fullmatch(gateway_keep, "up")
    assert not re.fullmatch(gateway_keep, "aihost_gpu_vram_used_bytes")
    assert not re.fullmatch(gateway_keep, "node_cpu_seconds_total")
