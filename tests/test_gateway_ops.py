import asyncio
import json
from pathlib import Path
import runpy
import subprocess

import pytest
import yaml


def test_failure_rotation(tmp_path, monkeypatch):
    from orchestrator_gateway.asgi_limits import GatewayMetricsMiddleware
    from orchestrator_runtime import failures
    from orchestrator_runtime.metrics import MetricsRegistry
    from types import SimpleNamespace
    monkeypatch.setattr(failures, "DIRECTORY", tmp_path)

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 403})
        await send({"type": "http.response.body", "body": b'{"error":{"code":"private"}}'})

    middleware = GatewayMetricsMiddleware(app, SimpleNamespace(metrics=MetricsRegistry()))
    for _ in range(52):
        asyncio.run(middleware({"type": "http", "path": "/private"}, None, lambda msg: asyncio.sleep(0)))
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 50
    assert all("private" not in p.read_text() for p in files)
    data = json.loads(files[0].read_text())
    assert set(data) == {"timestamp", "route", "routed_model", "estimated_tokens", "status_code", "error_code"}
    assert data["status_code"] == 403


def test_dashboard_and_expiry():
    static = json.loads(Path("observability/grafana/dashboards/aihost-inference.json").read_text())
    template = Path("roles/observability/templates/aihost-inference.json.j2").read_text()
    panels = static["panels"][-3:]
    assert json.loads(template.split("{% raw %}")[1].split("{% endraw %}")[0])["panels"][-3:] == panels
    for panel, metric in zip(panels, ["auto_route_selections_total", "ttft_seconds_bucket", "max_tokens_clamped_total"]):
        expr = panel["targets"][0]["expr"]
        assert metric in expr and "or vector(0)" in expr
    groups = yaml.safe_load(Path("observability/prometheus/rules/aihost.rules.yml").read_text())["groups"]
    alert = next(r for g in groups for r in g["rules"] if r.get("alert") == "AIHostGatewayCertExpiringSoon")
    assert "30 * 86400" in alert["expr"]
    assert alert["expr"] in Path("roles/observability/templates/vmalert-recording-rules.yml.j2").read_text()


def test_status_cli(monkeypatch, capsys):
    cli = runpy.run_path("scripts/aihost-status")
    def fetch(host, ip):
        return 200, {"ready": True, "scheduler": {"available_workers": 3, "total_workers": 3}}, [{"id": "private"}], (
            '# TYPE aihost_auto_route_selections_total counter\naihost_auto_route_selections_total{model="private"} 7'), []
    monkeypatch.setitem(cli["main"].__globals__, "fetch", fetch)
    assert cli["main"]() == 0
    text = capsys.readouterr().out
    assert "Incidents" in text
    assert "3/3" in text and "7" in text and "private" not in text and "ai-ms-s1-max-01" in text


def test_hook_checks_index(tmp_path):
    hook = Path(".githooks/pre-commit").resolve()
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    git("init", "-q")
    for name in ["orchestrator_runtime", "orchestrator_gateway", "orchestrator_contract",
                 "roles/orchestrator_gateway/files", "inventory/production/host_vars"]:
        (tmp_path / name).mkdir(parents=True)
        (tmp_path / name / "stub").touch()
    role = Path("roles/orchestrator_gateway/files")
    (tmp_path / role / "gateway-requirements.lock").touch()
    script = role / "gateway-artifact.py"
    (tmp_path / script).write_bytes(script.read_bytes())
    digest = subprocess.check_output(["python3", script, ".", role / "gateway-requirements.lock", "--digest"],
                                     cwd=tmp_path, text=True).strip()
    for host, prefix in [("ai-5820-01", "t5820"), ("ai-ms-s1-max-01", "ms-s1")]:
        release = f"{prefix}-gateway-sha256-{digest}"
        (tmp_path / f"inventory/production/host_vars/{host}.yml").write_text(
            f"orchestrator_gateway_release_id: {release}\norchestrator_gateway_release_dir: >-\n  /var/lib/aihost/releases/{release}\n")
    git("add", ".")
    subprocess.run([hook], cwd=tmp_path, check=True)
    stub = tmp_path / "orchestrator_gateway/stub"
    stub.write_text("changed")
    git("add", ".")
    stub.write_text("")
    assert subprocess.run([hook], cwd=tmp_path).returncode != 0


def test_leaf_expiry_metric(monkeypatch):
    from orchestrator_runtime.metrics import MetricsRegistry
    monkeypatch.setenv("ORCHESTRATOR_TLS_CERT", "leaf.pem")
    monkeypatch.setattr("ssl._ssl._test_decode_cert", lambda path: {"notAfter": "Jan  1 00:00:00 2030 GMT"})
    assert MetricsRegistry().gateway_tls_not_after_seconds.get() == 1893456000


def digest_scope(monkeypatch, tmp_path):
    scope = runpy.run_path("scripts/aihost-status")["digest"].__globals__
    monkeypatch.setitem(scope, "HOSTS", {"test": "127.0.0.1"})
    monkeypatch.setitem(scope, "RCA_DIR", tmp_path)
    monkeypatch.setitem(scope, "history", lambda: {"clamps": 0})
    return scope


def test_digest_draining_despite_available_workers(monkeypatch, tmp_path, capsys):
    scope = digest_scope(monkeypatch, tmp_path)
    health = {"scheduler": {"available_workers": 2, "total_workers": 2}, "status": "draining", "ready": False}
    monkeypatch.setitem(scope, "fetch", lambda *_: (503, health, [], f'# TYPE {scope["COUNTER"]} counter', []))
    assert scope["digest"]() == 1
    output = capsys.readouterr().out
    assert "draining" in output and "503" in output and "2/2" in output and "healthy now" not in output


@pytest.mark.parametrize("scheduler", [None, {}, {"available_workers": "bad", "total_workers": 2}])
def test_digest_reports_readiness_when_worker_counts_are_unavailable(monkeypatch, tmp_path, capsys, scheduler):
    scope = digest_scope(monkeypatch, tmp_path)
    health = {"ready": True}
    if scheduler is not None:
        health["scheduler"] = scheduler
    monkeypatch.setitem(scope, "fetch", lambda *_: (200, health, [], f'# TYPE {scope["COUNTER"]} counter', []))

    assert scope["digest"]() == 0
    output = capsys.readouterr().out
    assert "HTTP 200  ready" in output
    assert "workers unavailable" in output


def test_digest_prioritizes_old_active_incidents(monkeypatch, tmp_path, capsys):
    import time
    scope = digest_scope(monkeypatch, tmp_path)
    health = {"scheduler": {"available_workers": 2, "total_workers": 2}, "ready": True}
    row = dict(start=time.time(), host="test", device="host", status="resolved", root_cause="host_memory")
    rows = [row] * 5 + [dict(row, start=1, status="active", root_cause="gateway_down")]
    monkeypatch.setitem(scope, "fetch", lambda *_: (200, health, [], f'# TYPE {scope["COUNTER"]} counter', rows))
    assert scope["digest"]() == 0
    output = capsys.readouterr().out
    assert output.index("gateway_down") < output.index("host_memory")


@pytest.mark.parametrize("metrics_status,valid,bad_value", [
    (503, False, None), (200, False, None), (200, True, None),
    (200, False, "NaN"), (200, False, "+Inf"), (200, False, "-1"), (200, False, "invalid"),
])
def test_digest_preserves_health_on_metrics_failure(monkeypatch, tmp_path, capsys, metrics_status, valid, bad_value):
    scope = digest_scope(monkeypatch, tmp_path)

    class Gateway:
        def request(self, method, path, headers):
            self.path = path

        def getresponse(self):
            self.status = metrics_status if self.path == "/metrics" else 200
            return self

        def read(self, limit):
            if self.path == "/metrics" and bad_value:
                counter = scope["COUNTER"]
                return f'# TYPE {counter} counter\n{counter}{{model="test"}} {bad_value}\n'.encode()
            if self.path == "/metrics" and valid:
                from orchestrator_runtime.metrics import MetricsRegistry
                return MetricsRegistry().render_prometheus_text().encode()
            return json.dumps({
                "/health?strict=true": {"ready": True, "scheduler": {"available_workers": 1, "total_workers": 2}},
                "/v1/models": {"data": [{}]},
                "/aiops/incidents": {"incidents": []},
                "/metrics": {},
            }[self.path]).encode()

        def close(self):
            pass

    monkeypatch.setitem(scope, "gateway", lambda *_: (Gateway(), {}))
    assert scope["digest"]() == int(not valid)
    output = capsys.readouterr().out
    assert "1/2" in output and "Incidents" in output
    assert ("metrics unavailable" in output) is not valid
    assert scope["main"]() == int(not valid)
    assert "1/2" in capsys.readouterr().out


def test_digest_missing_history_differs_from_idle(monkeypatch, tmp_path, capsys):
    scope = digest_scope(monkeypatch, tmp_path)
    health = {"scheduler": {"available_workers": 2, "total_workers": 2}, "ready": True}
    monkeypatch.setitem(scope, "fetch", lambda *_: (200, health, [], f'# TYPE {scope["COUNTER"]} counter', []))
    assert scope["digest"]() == 0
    capsys.readouterr()
    monkeypatch.setitem(scope, "history", lambda: {})
    assert scope["digest"]() == 1
    assert "history unavailable" in capsys.readouterr().out


@pytest.mark.parametrize("sample", [[], [1, "NaN"], [1, "Inf"], "10", [1, False], [1, "-1"],
                                    [None, "0"], [True, "0"], [1, "0", "extra"]])
def test_digest_unusable_history(monkeypatch, tmp_path, capsys, sample):
    scope = runpy.run_path("scripts/aihost-status")["digest"].__globals__
    monkeypatch.setitem(scope, "HOSTS", {"test": "127.0.0.1"})
    monkeypatch.setitem(scope, "RCA_DIR", tmp_path)
    health = {"scheduler": {"available_workers": 1, "total_workers": 2}, "ready": True}
    monkeypatch.setitem(scope, "fetch", lambda *_: (200, health, [], f'# TYPE {scope["COUNTER"]} counter', []))
    reply = {"status": "success", "data": {"result": [{"metric": {"stat": "clamps"}, "value": sample}]}}
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: json.dumps(reply))
    assert scope["digest"]() == 1
    output = capsys.readouterr().out
    assert "1/2 workers available" in output and "history unavailable" in output


def test_digest_history_preserves_zero_with_idle_histogram(monkeypatch):
    history = runpy.run_path("scripts/aihost-status")["history"]
    reply = {"status": "success", "data": {"result": [{"metric": {"stat": "clamps"}, "value": [1, "0"]},
                                 {"metric": {"stat": "ttft"}, "value": [1.5, "NaN"]}]}}
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: json.dumps(reply))
    assert history() == {"clamps": 0}


def test_status_rejects_draining_endpoint_despite_http_success(monkeypatch, tmp_path, capsys):
    scope = digest_scope(monkeypatch, tmp_path)
    health = {"scheduler": {"available_workers": 2, "total_workers": 2}, "status": "draining", "ready": True}
    metrics = f'# TYPE {scope["COUNTER"]} counter\n'
    monkeypatch.setitem(scope, "fetch", lambda *_: (200, health, [], metrics, []))
    assert scope["main"]() == 1
    assert "Client endpoint unavailable" in capsys.readouterr().out


@pytest.mark.parametrize("metadata", [{}, {"status": "error"}, {"status": "success", "isPartial": True}])
def test_digest_rejects_unconfirmed_history(monkeypatch, tmp_path, capsys, metadata):
    scope = digest_scope(monkeypatch, tmp_path)
    history = runpy.run_path("scripts/aihost-status")["history"]
    monkeypatch.setitem(scope, "history", history)
    health = {"scheduler": {"available_workers": 1, "total_workers": 2}, "ready": True}
    monkeypatch.setitem(scope, "fetch", lambda *_: (200, health, [], f'# TYPE {scope["COUNTER"]} counter', []))
    reply = {**metadata, "data": {"result": [{"metric": {"stat": "clamps"}, "value": [1, "0"]}]}}
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: json.dumps(reply))
    assert scope["digest"]() == 1
    output = capsys.readouterr().out
    assert "1/2 workers available" in output and "history unavailable" in output
