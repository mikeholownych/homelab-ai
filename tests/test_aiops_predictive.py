"""Phase 4 predictive trend alerts, routing class and dashboard alignment."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import yaml

from orchestrator_runtime.aiops import Correlator
from orchestrator_runtime.remediation import plan

ROOT = Path(__file__).resolve().parents[1]


def _rendered_rules():
    return yaml.safe_load((ROOT / "observability/prometheus/rules/aihost.rules.yml").read_text())


def test_predictive_rules_are_warning_only_and_have_sustained_for_windows():
    rules = {r["alert"]: r for g in _rendered_rules()["groups"] for r in g["rules"] if "alert" in r}
    kv = rules["AihostKvCacheExhaustionPredicted"]
    assert kv["for"] == "10m" and kv["labels"]["severity"] == "warning"
    assert kv["labels"]["class"] == "predictive_warning"
    assert "predict_linear(" in kv["expr"] and "[15m]" in kv["expr"] and "1800" in kv["expr"]
    assert "> 0.90" in kv["expr"] and "aihost_engine_requests_running" in kv["expr"]
    leak = rules["AihostGpuMemoryLeakPredicted"]
    assert leak["for"] == "15m" and leak["labels"]["severity"] == "warning"
    assert "predict_linear(" in leak["expr"] and "[30m]" in leak["expr"] and "3600" in leak["expr"]
    assert "> 0.94" in leak["expr"]
    decode = rules["AihostDecodeThroughputDegradation"]
    assert decode["for"] == "10m" and decode["labels"]["severity"] == "warning"
    assert "aihost:engine_decode_tokens_per_second:rate5m[10m]" in decode["expr"]
    assert "0.35" in decode["expr"] and "aihost_engine_requests_running" in decode["expr"]


def test_predictive_alerts_route_to_predictive_warning_without_destructive_plan(tmp_path):
    c = Correlator(tmp_path, tmp_path / "none")
    for i, alertname in enumerate((
            "AihostKvCacheExhaustionPredicted",
            "AihostGpuMemoryLeakPredicted",
            "AihostDecodeThroughputDegradation")):
        rows = c.update([{"labels": {"alertname": alertname, "host": "h", "worker_id": f"w{i}"},
                          "status": "firing", "startsAt": f"1970-01-01T00:0{i}:00Z"}], 100 + i)
        row = next(r for r in rows if r["device"] == f"w{i}")
        assert row["root_cause"] == "predictive_warning"
        assert plan(row) is None


def test_dashboards_surface_budget_states_and_predictive_trends():
    def board(name):
        raw = (ROOT / "roles/observability/templates" / f"{name}.json.j2").read_text()
        body = raw.split("{% raw %}", 1)[1].rsplit("{% endraw %}", 1)[0]
        return json.loads(body)

    health = board("observability-stack-health")
    titles = {p.get("title") for p in health["panels"]}
    assert {"AIOps action budget usage (60m)", "AIOps budget suppressed (24h)",
            "AIOps VERIFYING incidents", "AIOps manual_review incidents",
            "AIOps incidents by lifecycle state", "Predictive warnings active"} <= titles
    health_exprs = "\n".join(t.get("expr", "") for p in health["panels"] for t in p.get("targets", []))
    for metric in ("aihost_aiops_budget_suppressed_total", "aihost_aiops_cluster_actions_last_hour",
                   "aihost_aiops_incidents", "aihost_aiops_active_actions"):
        assert metric in health_exprs
    inference = board("aihost-inference")
    ititles = {p.get("title") for p in inference["panels"]}
    assert {"KV cache exhaustion projection (30m)", "GPU memory leak projection (1h)",
            "Decode throughput vs rolling baseline", "Predictive warning indicators and active_run"} <= ititles
    iexprs = "\n".join(t.get("expr", "") for p in inference["panels"] for t in p.get("targets", []))
    assert "predict_linear(aihost_engine_kv_cache_usage_ratio" in iexprs
    assert "predict_linear(aihost:gpu_vram_usage_ratio:ratio" in iexprs
    assert "Aihost(KvCacheExhaustionPredicted|GpuMemoryLeakPredicted|DecodeThroughputDegradation)" in iexprs


def test_rules_and_promtool_tests_are_clean():
    promtool = shutil.which("promtool") or str(Path.home() / ".local/bin/promtool")
    assert Path(promtool).exists()
    check = subprocess.run([promtool, "check", "rules",
                            str(ROOT / "observability/prometheus/rules/aihost.rules.yml")],
                           capture_output=True, text=True)
    assert check.returncode == 0, check.stdout + check.stderr
    tests = subprocess.run([promtool, "test", "rules",
                            str(ROOT / "observability/prometheus/tests/aihost.rules.test.yml")],
                           capture_output=True, text=True)
    assert tests.returncode == 0, tests.stdout + tests.stderr
