import json
from concurrent.futures import ThreadPoolExecutor

from orchestrator_runtime.aiops import Correlator


def alert(name, worker="w", status="firing"):
    return {"labels": {"alertname": name, "host": "h", "worker_id": worker}, "status": status}


def test_correlation(tmp_path):
    traces = tmp_path / "logs"
    traces.mkdir()
    (traces / "a.json").write_text(json.dumps(dict(timestamp="1970-01-01T00:01:40Z",
                                                   error_code="worker", host="h", worker_id="w")))
    c = Correlator(tmp_path, traces)
    a = alert("AIHostHighTTFTAnomaly")
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: c.update([a], 101), range(8)))
    row, = c.update([], 102)
    assert row["root_cause"] == "worker_unhealthy"
    assert len(row["events"]) == 2
    assert c.update([alert("gpu_driver_fault")], 110)[0]["root_cause"] == "gpu_driver_fault"
    assert len(Correlator(tmp_path, traces).update([alert("worker_unhealthy")], 162)) == 2


def test_resolution_and_rotation(tmp_path):
    c = Correlator(tmp_path, tmp_path / "none")
    c.update([alert("worker_unhealthy")], 10)
    assert c.update([alert("worker_unhealthy", status="resolved")], 11)[0]["status"] == "resolved"
    rows = c.update([alert("worker_unhealthy", str(i)) for i in range(101)], 100)
    assert len(rows) == len(list(tmp_path.glob("incident-*.json"))) == 100


def test_receiver(tmp_path, monkeypatch):
    import secrets
    import pytest
    pytest.importorskip("httpx")
    from starlette.testclient import TestClient
    from orchestrator_gateway import asgi
    from orchestrator_runtime import CapabilityRegistry, EvidenceStore, OrchestratorRuntime, ClientRegistry

    monkeypatch.setattr(asgi, "Correlator", lambda **kw: Correlator(tmp_path, tmp_path / "none"))
    runtime = OrchestratorRuntime(CapabilityRegistry([]), {}, EvidenceStore(tmp_path / "e.jsonl"))
    token = secrets.token_hex()
    app = asgi.create_asgi_gateway(runtime, clients=ClientRegistry([]), monitoring_token=token, listener="local")
    with TestClient(app) as client:
        assert client.get("/aiops/incidents").status_code == 401
        assert client.post("/aiops/webhook", json=[]).status_code == 401
        client.headers["Authorization"] = "Bearer " + token
        assert client.post("/aiops/webhook", json=[{}]).status_code == 400
        assert client.post("/aiops/webhook/api/v2/alerts", json=[alert("AihostWorkerUnhealthy")]).status_code == 200
        assert client.get("/aiops/incidents").json()["incidents"][0]["root_cause"] == "worker_unhealthy"


def test_same_labels_new_window_and_expiry(tmp_path):
    c = Correlator(tmp_path, tmp_path / "none")
    a = alert("worker_unhealthy")
    c.update([a], 1)
    assert len(c.update([a], 61)) == 1
    assert len(c.update([a], 62)) == 2
    b = dict(alert("gpu_driver_fault"), startsAt="1970-01-01T00:01:03Z", endsAt="1970-01-01T00:01:05Z")
    assert c.update([b], 63)[0]["root_cause"] == "gpu_driver_fault"
    assert c.update([], 66)[0]["root_cause"] == "worker_unhealthy"


def test_rca_offline(tmp_path):
    import subprocess
    data = dict(summary="Synthetic incident", root_cause_hypothesis="Test input", blast_radius="None",
                recommended_command="scripts/aihost-status", auto_remediable=False)
    mock = tmp_path / "mock.json"
    mock.write_text(json.dumps(data))
    args = ["scripts/aiops-rca", "--mock-response", str(mock), "--output-dir", str(tmp_path)]
    assert "Synthetic incident" in subprocess.check_output(args + ["--dry-run"], text=True)
    assert not list(tmp_path.glob("*.md"))
    subprocess.run(args, check=True)
    report, = tmp_path.glob("RCA-*.md")
    assert "Synthetic incident" in report.read_text()
    for field, value in (("summary", "Bearer mock-value"), ("auto_remediable", "true")):
        mock.write_text(json.dumps(data | {field: value}))
        result = subprocess.run(args, capture_output=True)
        assert result.returncode and b"mock-value" not in result.stderr + result.stdout


def test_digest(monkeypatch, capsys, tmp_path):
    import runpy
    import time
    cli = runpy.run_path("scripts/aihost-status")
    scope = cli["main"].__globals__
    row = dict(start=time.time(), status="active", root_cause="latency_anomaly", device="gpu", host="h")
    monkeypatch.setitem(scope, "fetch", lambda *_: (200, {"scheduler": {"available_workers": 1, "total_workers": 1}},
                                                   [], "", [row, row | {"start": 0, "status": "resolved"}]))
    monkeypatch.setitem(scope, "history", lambda: {"engineering/deep": 4, "ttft": 1.25, "clamps": 2})
    monkeypatch.setitem(scope, "RCA_DIR", tmp_path)
    (tmp_path / "RCA-test.md").write_text("## Summary\nSynthetic test\n")
    assert cli["main"](["--digest"]) == 0
    output = capsys.readouterr().out
    assert "engineering/deep" in output and "1.25" in output and "Synthetic test" in output
    assert "resolved" not in output and "latency_anomaly" in output


def test_rca_fallback():
    import runpy
    cli = runpy.run_path("scripts/aiops-rca")
    calls = []

    def ask(payload):
        calls.append(payload["model"])
        assert payload["response_format"]["type"] == "json_schema"
        if len(calls) == 1:
            raise ValueError
        return dict(summary="ok", root_cause_hypothesis="unknown", blast_radius="none",
                    recommended_command="true", auto_remediable=False)

    assert cli["generate"]({}, ask)["summary"] == "ok"
    assert calls == ["engineering/reason", "engineering/fast"]


def test_remediation_policy(tmp_path):
    from orchestrator_runtime.remediation import remediate
    path = tmp_path / "audit.jsonl"
    calls = []
    row = dict(id="a" * 64, host="ai-5820-01", device="b0-live-minicpm5-gpu0",
               root_cause="worker_unhealthy", status="active", recommended_command="touch /tmp/unsafe")

    def run(now, apply=True, **kw):
        return remediate(row | kw, path, lambda *args: calls.append(args), lambda host: 200,
                         apply=apply, now=now)["outcome"]

    assert run(0, False) == "dry_run"
    for bad in [dict(root_cause="sh -c true"), dict(device="gpu0; true"), dict(host="other"),
                dict(status="resolved"), dict(root_cause="latency_anomaly")]:
        assert run(1, **bad) == "rejected"
    assert not calls
    assert run(10) == "executed"
    assert calls == [("ai-5820-01", "restart", "aihost-llama-gpu0.service")]
    assert run(609, root_cause="gpu_driver_fault", device="0") == "cooldown"
    assert run(610, root_cause="gpu_driver_fault") == "executed"
    assert run(1500, root_cause="cert_or_attestation_expiring") == "rate_limited"
    assert run(3610, root_cause="cert_or_attestation_expiring") == "executed"
    assert calls[-1][1:] == ("start", "aihost-qualification-canary.service")
    assert path.stat().st_mode & 0o777 == 0o600
    assert "touch" not in path.read_text() and "sh -c" not in path.read_text()
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert records[-1]["post_health_status"] == 200
    assert sum(r["outcome"] == "reserved" for r in records) == 3


def test_canary_cycle(tmp_path):
    import runpy
    canary = runpy.run_path("scripts/synthetic-canary")
    events = []
    state = tmp_path / "state"
    probes = []

    def probe(payload):
        probes.append(payload)
        assert payload["model"] == "engineering/auto" and payload["max_tokens"] == 16
        return True

    assert not canary["cycle"](lambda p: False, events.append, state)
    assert events[-1]["status"] == "firing"
    assert events[-1]["labels"]["alertname"] == "AIHostSyntheticCanaryFailed"
    assert canary["cycle"](probe, events.append, state)
    assert events[-1]["status"] == "resolved" and events[0]["startsAt"] == events[1]["startsAt"]
    assert len(probes) == 2 and probes[0]["stream"] and probes[1]["tools"]
    assert not state.exists()


def test_canary_output_contract():
    import runpy
    canary = runpy.run_path("scripts/synthetic-canary")
    assert canary["valid_text"]("ok", 4.99)
    assert not canary["valid_text"]("ok", 5.0)
    assert not canary["valid_text"](" ", 0.2)
    assert not canary["valid_tool"]({"choices": [{"message": {"content": "ok"}}]})
    assert canary["valid_tool"]({"choices": [{"message": {"tool_calls": [
        {"function": {"name": "ping", "arguments": "{}"}}]}}]})


def test_controller_schedules():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "roles"
    canary = root / "synthetic_canary/files/aihost-synthetic-canary.timer"
    digest = root / "observability/files/aihost-digest.timer"
    assert "OnUnitActiveSec=15m" in canary.read_text()
    assert "OnCalendar=07:00:00" in digest.read_text() and "Persistent=true" in digest.read_text()
    for timer in (canary, digest):
        unit = timer.with_suffix(".service").read_text()
        assert "Type=oneshot" in unit and "UMask=0077" in unit
        assert "restart" not in unit.lower()


def test_failed_remediation_consumes_budget(tmp_path):
    from orchestrator_runtime.remediation import remediate
    row = dict(id="b" * 64, host="ai-ms-s1-max-01", device="ms-s1-hrx-loom-qwen4",
               root_cause="worker_unhealthy", status="active")

    def fail(*_):
        raise TimeoutError("sensitive diagnostic")

    audit = tmp_path / "log"
    assert remediate(row, audit, fail, fail, apply=True, now=1)["outcome"] == "failed"
    assert remediate(row, audit, fail, fail, apply=True, now=2)["outcome"] == "cooldown"
    assert "sensitive diagnostic" not in audit.read_text()


def test_canary_stream_ignores_role_and_reasoning(monkeypatch):
    import io
    import runpy
    canary = runpy.run_path("scripts/synthetic-canary")

    class Connection:
        def request(self, *args):
            pass

        def getresponse(self):
            response = io.BytesIO(b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n'
                                  b'data: {"choices":[{"delta":{"reasoning_content":"internal"}}]}\n'
                                  b'data: {"choices":[{"delta":{"content":"OK"}}]}\ndata: [DONE]\n')
            response.status = 200
            return response

        def close(self):
            pass

    monkeypatch.setitem(canary["ops"], "gateway", lambda *_: (Connection(), {}))
    from types import SimpleNamespace
    for delay, expected in ((4.9, True), (5.1, False)):
        clock = iter([0, 1, 2, delay, 6])
        monkeypatch.setitem(canary["probe"].__globals__, "time", SimpleNamespace(monotonic=lambda: next(clock)))
        assert canary["probe"](canary["TEXT"]) is expected


def test_ttft_long_prefill():
    from orchestrator_runtime import MetricsRegistry
    metrics = MetricsRegistry()
    for histogram, labels in ((metrics.ttft_seconds, {"model": "m"}),
                              (metrics.inference_ttft_seconds, {"worker_id": "w"})):
        histogram.initialize(**labels)
        assert histogram.get_summary(**labels) == (0, 0)
        assert 'le="60.0"' in "\n".join(histogram.collect())
        for value in (12, 25, 54, 72):
            histogram.observe(value, **labels)
        counts = histogram.get_distribution(**labels)["buckets"]
        assert [counts[str(x)] for x in (10., 15., 30., 60.)] == [0, 1, 2, 3]


def test_loop_dry_run_veto_and_dedup(tmp_path, monkeypatch):
    import runpy
    loop = runpy.run_path("scripts/aiops-loop")
    handle = loop["handle"]
    calls = []
    row = dict(id="c" * 64, host="ai-5820-01", device="b0-live-minicpm5-gpu0",
               root_cause="worker_unhealthy", status="active")
    scope = handle.__globals__
    monkeypatch.setitem(scope, "REPORTS", tmp_path)
    monkeypatch.setitem(scope, "STATE", tmp_path / "state")
    monkeypatch.setitem(scope, "notify", lambda msg: calls.append("push"))

    def command(name, *args):
        calls.append(name)
        if name == "aiops-rca":
            (tmp_path / f"RCA-{row['id']}.md").write_text(
                f"# Incident {row['id']}\n\n## Recommended command\nmalicious\n\n## Auto remediable\nFalse\n")
        return "executed"

    monkeypatch.setitem(scope, "command", command)
    handle(row["host"], row, False)
    assert calls == []
    handle(row["host"], row, True)
    handle(row["host"], row, True)
    assert calls == ["aiops-rca", "push"]
    row["id"] = "d" * 64
    (tmp_path / f"RCA-{row['id']}.md").write_text(f"# Incident {row['id']}\n\n## Auto remediable\nTrue\n")
    handle(row["host"], row, True)
    handle(row["host"], row, True)
    assert calls[2:] == ["aiops-remediate", "push"]
    row.update(id="e" * 64, root_cause="latency_anomaly")
    (tmp_path / f"RCA-{row['id']}.md").write_text(f"# Incident {row['id']}\n\n## Auto remediable\nTrue\n")
    handle(row["host"], row, True)
    assert calls[4:] == ["push"]


def test_loop_notification_formats(monkeypatch):
    import runpy
    import http.client
    sent = []

    class Connection:
        def __init__(self, *args, timeout):
            assert timeout == 5

        def request(self, method, path, body, headers):
            assert method == "POST"
            sent.append(json.loads(body))

        def getresponse(self):
            from types import SimpleNamespace
            return SimpleNamespace(status=204)

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)
    notify = runpy.run_path("scripts/aiops-loop")["notify"]
    monkeypatch.delenv("AIOPS_NOTIFY_URL", raising=False)
    notify("brief")
    assert not sent
    for domain in ("ntfy.sh", "discord.com", "hooks.slack.com"):
        monkeypatch.setenv("AIOPS_NOTIFY_URL", "https://" + domain + "/test")
        notify("brief")
    assert sent == [{"topic": "test", "message": "brief"}, {"content": "brief"}, {"text": "brief"}]


def test_loop_deferral_and_push_retry(monkeypatch, tmp_path):
    import runpy
    import pytest
    loop = runpy.run_path("scripts/aiops-loop")
    handle = loop["handle"]
    scope = handle.__globals__
    state = tmp_path / "state"
    monkeypatch.setitem(scope, "STATE", state)
    monkeypatch.setitem(scope, "REPORTS", tmp_path)
    uid = "a" * 64
    row = dict(id=uid, host="ai-5820-01", device="host", root_cause="cert_or_attestation_expiring", status="active")
    (tmp_path / f"RCA-{uid}.md").write_text(f"# Incident {uid}\n\n## Auto remediable\nTrue\n")
    actions = []

    def command(name, *args):
        assert name == "aiops-remediate" and "--apply" in args
        actions.append(name)
        return "cooldown" if len(actions) == 1 else "executed"

    def offline(message):
        raise TimeoutError

    monkeypatch.setitem(scope, "command", command)
    monkeypatch.setitem(scope, "notify", offline)
    handle(row["host"], row, True)
    with pytest.raises(TimeoutError):
        handle(row["host"], row, True)
    handle(row["host"], row, True)
    pending, = state.glob("*.pending")
    messages = []
    monkeypatch.setitem(scope, "notify", messages.append)
    loop["deliver"](pending)
    handle(row["host"], row, True)
    assert len(actions) == 2 and len(messages) == 1 and "executed" in messages[0]
