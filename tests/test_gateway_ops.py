import asyncio
import json
from pathlib import Path
import runpy
import subprocess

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
        return 200, {"scheduler": {"available_workers": 3, "total_workers": 3}}, [{"id": "private"}], (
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
