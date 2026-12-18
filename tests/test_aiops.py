import json
from concurrent.futures import ThreadPoolExecutor

import pytest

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
    old = c.update([alert("worker_unhealthy", "old")], 99)[0]
    newer = [alert("worker_unhealthy", str(i)) for i in range(101)]
    rows = c.update(newer, 100)
    assert len(rows) == 102 and all(row["status"] == "active" for row in rows)
    c.update([dict(a, status="resolved") for a in newer], 101)
    rows = Correlator(tmp_path, tmp_path / "none").update([], 102)
    assert old["id"] in {r["id"] for r in rows if r["status"] == "active"}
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

        outages = [{"labels": {"instance": "h", "alertname": name, "extra": "private"},
                    "annotations": {"summary": "private"}}
                   for name in ("OrchestratorGatewayDown", "HostHighMemoryUsage")]
        assert client.post("/aiops/webhook", json=outages).status_code == 200
        response = client.get("/aiops/incidents")
        assert "private" not in response.text
        rows = [r for r in response.json()["incidents"] if r["device"] == "host"]
        assert len(rows) == 2
        assert {r["root_cause"]: r["events"] for r in rows} == {
            "gateway_down": [{"alertname": "OrchestratorGatewayDown", "status": "active"}],
            "host_memory": [{"alertname": "HostHighMemoryUsage", "status": "active"}],
        }

        assert client.post("/aiops/webhook", json=[dict(outages[0], status="resolved")]).status_code == 200
        rows = client.get("/aiops/incidents").json()["incidents"]
        assert {r["root_cause"]: r["status"] for r in rows if r["device"] == "host"} == {
            "gateway_down": "resolved", "host_memory": "active",
        }


def test_late_failure_is_resolved_history_once(tmp_path):
    traces = tmp_path / "logs"
    traces.mkdir()
    (traces / "failure-a.json").write_text(json.dumps(
        dict(timestamp="1970-01-01T00:01:40Z", error_code="timeout", worker_id="w")))
    row, = Correlator(tmp_path, traces).update([alert("worker", status="resolved")], 161)
    assert (row["start"], row["status"], row["root_cause"]) == (100, "resolved", "latency_anomaly")
    assert Correlator(tmp_path, traces).update([], 500) == [row]


def test_same_labels_new_window_and_expiry(tmp_path):
    c = Correlator(tmp_path, tmp_path / "none")
    a = alert("worker_unhealthy")
    c.update([a], 1)
    assert len(c.update([a], 61)) == 1
    assert c.update([alert("worker_unhealthy", status="resolved")], 61)[0]["status"] == "resolved"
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
    monkeypatch.setitem(scope, "fetch", lambda *_: (200, {"ready": True, "scheduler": {"available_workers": 1, "total_workers": 1}},
                                                   [], f'# TYPE {scope["COUNTER"]} counter', [row, row | {"start": 0, "status": "resolved"}]))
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
    assert run(1500, root_cause="cert_or_attestation_expiring") == "manual_review"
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
    heartbeat = []
    state = tmp_path / "state"
    probes = []

    def probe(payload):
        probes.append(payload)
        assert payload["model"] == "engineering/auto" and payload["max_tokens"] == 16
        return True

    assert not canary["cycle"](lambda p: False, events.append, state,
                               heartbeat=lambda passed, now: heartbeat.append(passed))
    assert heartbeat == [False]
    assert events[-1]["status"] == "firing"
    assert events[-1]["labels"]["alertname"] == "AIHostSyntheticCanaryFailed"
    assert canary["cycle"](probe, events.append, state,
                           heartbeat=lambda passed, now: heartbeat.append(passed))
    assert heartbeat == [False, True]
    assert events[-1]["status"] == "resolved" and events[0]["startsAt"] == events[1]["startsAt"]
    assert len(probes) == 2 and probes[0]["stream"] and probes[1]["tools"]
    assert not state.exists()


def test_canary_heartbeat_metrics_and_publish(tmp_path, monkeypatch):
    import runpy
    from types import SimpleNamespace

    canary = runpy.run_path("scripts/synthetic-canary")
    payload = canary["heartbeat_payload"](1000.25, False, 900.5)
    assert "aihost_synthetic_canary_success 0 1000250" in payload
    assert "aihost_synthetic_canary_last_attempt_timestamp_seconds 1000.250000 1000250" in payload
    assert "aihost_synthetic_canary_last_success_timestamp_seconds 900.500000 1000250" in payload
    calls = []
    result = SimpleNamespace(returncode=0)
    def fake_run(command, input=None, **kwargs):
        calls.append((command, input))
        return result
    globals_ = canary["publish_heartbeat"].__globals__
    monkeypatch.setitem(globals_["ops"], "SSH", ["ssh"])
    monkeypatch.setattr(globals_["subprocess"], "run", fake_run)
    state = tmp_path / "synthetic-heartbeat"
    canary["publish_heartbeat"](True, 1000.25, path=state)
    assert "aihost_synthetic_canary_success 1 1000250" in calls[-1][1]
    assert "aihost_synthetic_canary_last_success_timestamp_seconds 1000.250000" in calls[-1][1]
    assert state.read_text().strip() == "1000.250000"
    canary["publish_heartbeat"](False, 1060.0, path=state)
    assert "aihost_synthetic_canary_success 0 1060000" in calls[-1][1]
    assert "aihost_synthetic_canary_last_success_timestamp_seconds 1000.250000" in calls[-1][1]
    result.returncode = 22
    with pytest.raises(ValueError):
        canary["publish_heartbeat"](True, 1120.0, path=state)
    assert state.read_text().strip() == "1000.250000"


def test_canary_output_contract():
    import runpy
    canary = runpy.run_path("scripts/synthetic-canary")
    assert canary["valid_text"]("ok", 4.99)
    assert not canary["valid_text"]("ok", 5.0)
    assert not canary["valid_text"](" ", 0.2)
    assert not canary["valid_tool"]({"choices": [{"message": {"content": "ok"}}]})
    assert canary["valid_tool"]({"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
        {"function": {"name": "ping", "arguments": "{}"}}]}}]})


def test_controller_schedules():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "roles"
    canary = root / "synthetic_canary/files/aihost-synthetic-canary.timer"
    digest = root / "observability/files/aihost-digest.timer"
    assert "OnUnitActiveSec=5m" in canary.read_text()
    assert "OnCalendar=07:00:00" in digest.read_text() and "Persistent=true" in digest.read_text()
    for timer in (canary, digest):
        unit = timer.with_suffix(".service").read_text()
        assert "Type=oneshot" in unit and "UMask=0077" in unit
        assert "restart" not in unit.lower()
    assert "OnFailure=aihost-alert@%n" in canary.with_suffix(".service").read_text()
    alert_unit = root / "synthetic_canary/files/aihost-alert@.service"
    assert alert_unit.exists() and "user unit %i failed" in alert_unit.read_text()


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
                                  b'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\ndata: [DONE]\n')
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
                scope["cli"]["rca"]["report_header"](row) + "\n## Recommended command\nmalicious\n\n## Auto remediable\nFalse\n")
        return "executed"

    monkeypatch.setitem(scope, "command", command)
    handle(row["host"], row, False)
    assert calls == []
    handle(row["host"], row, True)
    handle(row["host"], row, True)
    assert calls == ["aiops-rca", "push"]
    row["id"] = "d" * 64
    (tmp_path / f"RCA-{row['id']}.md").write_text(scope["cli"]["rca"]["report_header"](row) + "\n## Auto remediable\nTrue\n")
    handle(row["host"], row, True)
    handle(row["host"], row, True)
    assert calls[2:] == ["aiops-remediate", "push"]
    row.update(id="e" * 64, root_cause="latency_anomaly")
    (tmp_path / f"RCA-{row['id']}.md").write_text(scope["cli"]["rca"]["report_header"](row) + "\n## Auto remediable\nTrue\n")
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
    (tmp_path / f"RCA-{uid}.md").write_text(scope["cli"]["rca"]["report_header"](row) + "\n## Auto remediable\nTrue\n")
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


@pytest.mark.parametrize("finish", ["length", "stop", None, "tool_calls"])
def test_ping_requires_completed_tool_selection(finish):
    import runpy
    canary = runpy.run_path("scripts/synthetic-canary")
    call = {"type": "function", "function": {"name": "ping", "arguments": "{}"}}
    choice = {"finish_reason": finish, "message": {"tool_calls": [call]}}
    assert canary["valid_tool"]({"choices": [choice]}) is (finish == "tool_calls")


@pytest.mark.parametrize("parts,finish,extra,expected", [
    ([{"content": "OK", "tool_calls": [{"index": 0}]}], "stop", "", False),
    ([" O", "K\n"], "stop", "", True),
    (["wrong-answer"], "stop", "", False),
    (["OK", " trailing"], "stop", "", False),
    (["OK"], "length", "", False),
    (["OK"], None, "", False),
    (["OK"], "stop", 'data: {"error":{"message":"private"}}\n', False),
    (["OK"], "stop", "event: error\n", False),
])
def test_canary_requires_complete_answer(monkeypatch, capsys, parts, finish, extra, expected):
    import io
    import runpy
    from types import SimpleNamespace

    canary = runpy.run_path("scripts/synthetic-canary")
    chunks = [{"delta": part if isinstance(part, dict) else {"content": part}} for part in parts]
    chunks.append({"delta": {}, "finish_reason": finish})
    data = "".join("data: " + json.dumps({"choices": [choice]}) + "\n" for choice in chunks)
    response = io.BytesIO((data + extra + "data: [DONE]\n").encode())
    response.status = 200
    conn = SimpleNamespace(request=lambda *args: None, getresponse=lambda: response, close=response.close)
    monkeypatch.setitem(canary["ops"], "gateway", lambda *_: (conn, {}))
    assert canary["probe"](canary["TEXT"]) is expected
    assert response.closed
    output = capsys.readouterr().out
    assert "wrong-answer" not in output and "private" not in output


def test_undated_repeat_survives_window_and_reload(tmp_path):
    c = Correlator(tmp_path, tmp_path / "none")
    firing = alert("worker_unhealthy")
    original, = c.update([firing], 1)
    repeated, = Correlator(tmp_path, tmp_path / "none").update([firing], 122)
    assert repeated["id"] == original["id"] and repeated["start"] == 1
    resolved, = c.update([dict(firing, status="resolved")], 200)
    assert resolved["status"] == "resolved"
    assert c.update([], 201) == [resolved]


def test_expired_undated_alert_can_recur(tmp_path):
    c = Correlator(tmp_path, tmp_path / "none")
    firing = alert("worker_unhealthy")
    c.update([dict(firing, endsAt="1970-01-01T00:00:30Z")], 1)
    latest, earlier = c.update([firing], 70)
    assert latest["status"] == "active" and earlier["status"] == "resolved"


def test_resolution_repairs_legacy_duplicates_without_clearing_other_causes(tmp_path):
    c = Correlator(tmp_path, tmp_path / "none")
    firing = alert("gpu_driver_fault")
    original, = c.update([firing], 1)
    c.update([alert("worker_unhealthy")], 2)
    duplicate = dict(original, id="a" * 64, start=80)
    (tmp_path / f"incident-{duplicate['id']}.json").write_text(json.dumps(duplicate))
    c.update([dict(firing, status="resolved")], 140)
    latest, earlier = c.update([], 141)
    assert latest["status"] == "resolved"
    assert earlier["status"] == "active" and earlier["root_cause"] == "worker_unhealthy"
    assert all(row["status"] == "resolved" for row in c.update([alert("worker_unhealthy", status="resolved")], 142))


def test_rca_uses_incident_host_for_evidence(monkeypatch):
    import runpy
    import subprocess

    context = runpy.run_path("scripts/aiops-rca")["context"]
    row = dict(id="a" * 64, host="ai-ms-s1-max-01", start=1, status="active",
               root_cause="host_memory", device="host")
    calls = []

    def lookup(host, path):
        assert (host, path) == ("ai-5820-01", "/aiops/incidents")
        return {"incidents": [row]}

    def ssh(args, **kwargs):
        calls.append((args[-2], kwargs["input"].splitlines()[0]))
        return "{}"

    monkeypatch.setitem(context.__globals__, "request", lookup)
    monkeypatch.setattr(subprocess, "check_output", ssh)
    context("ai-5820-01", row["id"])
    assert calls == [("10.0.8.6", "WORKERS=['aihost-hrx-loom.service']")]
    row["host"] = "ai-5820-01"
    context("ai-5820-01", row["id"])
    assert calls[-1] == ("10.0.8.5", "WORKERS=['aihost-llama-gpu0.service', 'aihost-strata-worker.service']")
    row["host"] = "unknown"
    with pytest.raises(ValueError):
        context("ai-5820-01", row["id"])
    assert len(calls) == 2


@pytest.mark.parametrize("statuses,expected", [
    pytest.param([], None, id="missing-storage"),
    pytest.param([504] + [403] * 50, {"504": 1, "403": 50}, id="rotation"),
    pytest.param([403, 200], {"403": 1}, id="recovered-provider"),
    pytest.param([504] + [403] * 50 + [200], {"504": 1, "403": 50}, id="combined"),
])
def test_rca_counts_terminal_http_errors_across_rotation(tmp_path, monkeypatch, capsys, statuses, expected):
    import asyncio
    import runpy
    import subprocess
    from types import SimpleNamespace
    from orchestrator_gateway.asgi_limits import GatewayMetricsMiddleware
    from orchestrator_runtime import failures
    from orchestrator_runtime.metrics import MetricsRegistry

    monkeypatch.setattr(failures, "DIRECTORY", tmp_path)
    source = runpy.run_path("scripts/aiops-rca")["CONTEXT"].replace("/var/log/local-ai/failures", str(tmp_path))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="active\n"))

    def counts():
        exec(source, {"WORKERS": []})
        return json.loads(capsys.readouterr().out)["last_hour_http_errors"]

    async def app(scope, receive, send):
        if scope["status"] == 200:
            failures.current.get().record(503, "provider")
        await send({"type": "http.response.start", "status": scope["status"]})

    middleware = GatewayMetricsMiddleware(app, SimpleNamespace(metrics=MetricsRegistry()))

    async def dispatch(statuses):
        for status in statuses:
            await middleware({"type": "http", "status": status}, None, lambda msg: asyncio.sleep(0))

    import time
    now = int(time.time())
    monkeypatch.setattr(time, "time", lambda: now)
    asyncio.run(dispatch(statuses))
    assert counts() == expected
    if not statuses:
        return
    assert len(list(tmp_path.glob("failure-*.json"))) == min(50, len(statuses))
    monkeypatch.setattr(time, "time", lambda: now + 3599)
    assert counts() == expected
    monkeypatch.setattr(time, "time", lambda: now + 3600)
    assert counts() == {}
    monkeypatch.setattr(time, "time", lambda: now - 60)
    assert counts() == {}
    monkeypatch.setattr(time, "time", lambda: now + 3601)
    assert counts() == {}


def test_delayed_firing_cannot_reverse_resolution(tmp_path):
    c = Correlator(tmp_path, tmp_path / "none")
    event = dict(alert("worker"), startsAt="1970-01-01T00:00:10Z")
    c.update([event], 10)
    c.update([dict(event, status="resolved")], 20)
    assert c.update([event], 100)[0]["status"] == "resolved"
    assert c.update([dict(event, startsAt="1970-01-01T00:02:00Z")], 120)[0]["status"] == "active"


def test_canary_replays_unacknowledged_firing_before_recovery(tmp_path):
    import runpy
    cycle = runpy.run_path("scripts/synthetic-canary")["cycle"]
    state = tmp_path / "state"
    events = []

    def fail(event):
        raise TimeoutError

    with pytest.raises(TimeoutError):
        cycle(lambda _: False, fail, state)
    assert cycle(lambda _: True, events.append, state)
    assert [e["status"] for e in events] == ["firing", "resolved"]
    assert events[0]["startsAt"] == events[1]["startsAt"]


@pytest.fixture
def triage(tmp_path, monkeypatch):
    import runpy
    import sys
    scope = runpy.run_path("scripts/aiops-loop")["main"].__globals__
    row = dict(id="b" * 64, host="ai-5820-01", device="b0-live-minicpm5-gpu0",
               root_cause="worker_unhealthy", status="active")
    calls = []
    monkeypatch.setattr(sys, "argv", ["aiops-loop", "--apply"])
    monkeypatch.setitem(scope, "STATE", tmp_path / "state")
    monkeypatch.setitem(scope, "REPORTS", tmp_path)
    monkeypatch.setitem(scope, "notify", calls.append)
    monkeypatch.setitem(scope["cli"]["ops"], "HOSTS", {row["host"]: ""})
    monkeypatch.setitem(scope["cli"]["rca"], "request", lambda *_: {"incidents": [row]})

    def run(outcome):
        def command(name, *args):
            calls.append(name)
            if name == "aiops-rca":
                if outcome == "rca_failed":
                    raise TimeoutError
                header = scope["cli"]["rca"]["report_header"](row)
                (tmp_path / f"RCA-{row['id']}.md").write_text(header + "\n## Auto remediable\nTrue\n")
            return outcome
        monkeypatch.setitem(scope, "command", command)
        return scope["main"]()

    return run, row, calls


@pytest.mark.parametrize("first", ["executed", "cooldown", "manual"])
def test_changed_cause_requires_new_report_and_action(triage, first):
    run, row, calls = triage
    if first == "manual":
        row["root_cause"] = "latency_anomaly"
    assert run(first) == 0
    calls.clear()
    row["root_cause"] = "gpu_driver_fault"
    assert run("executed") == 0
    assert calls[:2] == ["aiops-rca", "aiops-remediate"]
    assert "gpu_driver_fault" in calls[-1]


@pytest.mark.parametrize("failure", ["failed", "unhealthy", "health_unavailable", "unconfirmed", "rca_failed"])
def test_triage_failures_notify_and_remain_retryable(triage, failure):
    run, row, calls = triage
    assert run(failure) == 1
    assert failure in calls[-1] and row["id"][:12] in calls[-1]
    calls.clear()
    assert run("executed") == 0
    assert "aiops-remediate" in calls
    calls.clear()
    assert run("executed") == 0 and not calls


def test_health_503_evidence_only_for_health(monkeypatch):
    import runpy
    request = runpy.run_path("scripts/aiops-rca")["request"]

    class Gateway:
        status = 503
        def request(self, *args): pass
        def getresponse(self): return self
        def read(self, size): return b'{"workers":{"w":{"healthy":false}}}'
        def close(self): pass

    monkeypatch.setitem(request.__globals__["ops"], "gateway", lambda *_: (Gateway(), {}))
    assert not request("ai-5820-01", "/health")["workers"]["w"]["healthy"]
    with pytest.raises(ValueError):
        request("ai-5820-01", "/aiops/incidents")


def test_busy_controller_and_truncated_audit(tmp_path):
    from orchestrator_runtime.remediation import remediate
    row = dict(id="a" * 64, host="ai-5820-01", device="b0-live-minicpm5-gpu0",
               root_cause="worker_unhealthy", status="active")
    audit = tmp_path / "audit"
    calls = []

    def run(now, ready=True):
        return remediate(row, audit, lambda *args: calls.append(args), lambda _: 200,
                         apply=True, now=now, available=lambda: ready)["outcome"]

    assert run(1, False) == "controller_busy" and not calls
    assert run(2) == "executed"
    with audit.open("a") as f:
        f.write('{"timestamp":')
    assert run(3) == "cooldown"
    assert run(4000) == "executed" and len(calls) == 2
    assert all(json.loads(line) for line in audit.read_text().splitlines())


@pytest.mark.parametrize("status,expected", [("unhealthy", 0), ("stale", 1), ("unknown", 1)])
def test_recovery_requires_current_worker_failure(monkeypatch, status, expected):
    import runpy
    import sys
    cli = runpy.run_path("scripts/aiops-remediate")
    worker = "b0-live-minicpm5-gpu0"
    row = dict(id="a" * 64, host="ai-5820-01", device=worker, root_cause="worker_unhealthy", status="active")
    monkeypatch.setattr(sys, "argv", [
        "aiops-remediate", "--apply", "--incident-id", row["id"], "--expected-cause", row["root_cause"],
        "--expected-action", ":".join(cli["policy"]["plan"](row))])
    calls = []

    def request(host, path):
        if path == "/aiops/incidents":
            return {"incidents": [row]}
        assert path == "/health"
        return {"workers": {worker: {"healthy": False, "status": status, "consecutive_failures": 1}}}

    def remediate(*args, **kwargs):
        calls.append(kwargs["apply"])
        return {"outcome": "executed"}

    monkeypatch.setitem(cli["rca"], "request", request)
    monkeypatch.setitem(cli["policy"], "remediate", remediate)
    assert cli["main"]() == expected
    assert calls == ([] if expected else [True])


def test_failure_notification_retry_does_not_close_incident(tmp_path, monkeypatch):
    import runpy
    loop = runpy.run_path("scripts/aiops-loop")
    scope = loop["deliver"].__globals__
    pending = tmp_path / "test.retry.pending"
    pending.write_text("unconfirmed")
    sent = []
    monkeypatch.setitem(scope, "notify", sent.append)
    loop["deliver"](pending)
    assert sent == ["unconfirmed"] and not list(tmp_path.iterdir())


@pytest.mark.parametrize("index,kind", [(1, "function"), (0, "custom"), (False, "function"), (0.0, "function")])
def test_canary_rejects_mismatched_ping(index, kind):
    import runpy
    canary = runpy.run_path("scripts/synthetic-canary")
    call = {"type": kind, "function": {"name": "ping", "arguments": "{}"}}
    choice = {"index": index, "finish_reason": "tool_calls", "message": {"tool_calls": [call]}}
    assert not canary["valid_tool"]({"choices": [choice]})


def test_undated_legacy_repair_then_recurrence_across_restarts(tmp_path):
    def reload_and_update(now, *alerts):
        return Correlator(tmp_path, tmp_path / "none").update(list(alerts), now)

    firing = alert("worker_unhealthy")
    original, = reload_and_update(1, firing)
    for start in (62, 123):
        copy = dict(original, id=f"{start:064x}", start=start)
        (tmp_path / f"incident-{copy['id']}.json").write_text(json.dumps(copy))

    repaired = reload_and_update(184, firing)
    assert [r["start"] for r in repaired if r["status"] == "active"] == [123]
    closed = reload_and_update(185, dict(firing, status="resolved"))
    assert len(closed) == 3 and all(r["status"] == "resolved" for r in closed)
    reopened = reload_and_update(246, firing)
    active, = [r for r in reopened if r["status"] == "active"]
    assert active["id"] not in {r["id"] for r in closed}
    assert reload_and_update(307, firing) == reopened
    assert all(r["status"] == "resolved" for r in reload_and_update(308, dict(firing, status="resolved")))


def test_delayed_trace_does_not_replace_an_active_cause(tmp_path):
    from orchestrator_runtime.aiops import public_incident

    traces = tmp_path / "logs"
    traces.mkdir()
    current, = Correlator(tmp_path, traces).update([alert("timeout")], 150)
    (traces / "failure-a.json").write_text(json.dumps(
        dict(timestamp="1970-01-01T00:01:40Z", error_code="worker", host="h", worker_id="w")))
    for now in (161, 500):
        row, = Correlator(tmp_path, traces).update([], now)
        assert row["id"] == current["id"] and row["root_cause"] == "latency_anomaly"
        events = public_incident(row, now)["events"]
        assert len(events) == 2
        assert {e["alertname"]: e["status"] for e in events} == {"timeout": "active", "worker": "resolved"}


def test_failed_push_does_not_block_confirmed_retry(tmp_path, monkeypatch):
    import runpy
    handle = runpy.run_path("scripts/aiops-loop")["handle"]
    scope = handle.__globals__
    monkeypatch.setitem(scope, "STATE", tmp_path / "state")
    monkeypatch.setitem(scope, "REPORTS", tmp_path)
    row = dict(id="c" * 64, host="ai-5820-01", device="host", root_cause="cert_or_attestation_expiring", status="active")
    header = scope["cli"]["rca"]["report_header"](row)
    (tmp_path / f"RCA-{row['id']}.md").write_text(header + "\n## Auto remediable\nTrue\n")
    results = iter(["unconfirmed", "executed"])

    def dispatch(name, *args):
        assert name == "aiops-remediate"
        assert args[args.index("--expected-binding") + 1] == scope["cli"]["rca"]["incident_key"](row)
        return next(results)

    def offline(message):
        raise TimeoutError

    monkeypatch.setitem(scope, "command", dispatch)
    monkeypatch.setitem(scope, "notify", offline)
    with pytest.raises(TimeoutError):
        handle(row["host"], row, True)
    assert scope["eligible"](scope["marker"](row["host"], row))
    with pytest.raises(TimeoutError):
        handle(row["host"], row, True)
    assert handle(row["host"], row, True)
    pending, = scope["STATE"].glob("*.pending")
    assert "executed" in pending.read_text()


def test_dispatch_rejects_device_change_with_identical_action(monkeypatch):
    import runpy
    import sys
    cli = runpy.run_path("scripts/aiops-remediate")
    row = dict(id="a" * 64, host="ai-5820-01", device="gpu0", root_cause="cert_or_attestation_expiring", status="active")
    monkeypatch.setattr(sys, "argv", [
        "aiops-remediate", "--apply", "--incident-id", row["id"], "--expected-cause", row["root_cause"],
        "--expected-action", ":".join(cli["policy"]["plan"](row)),
        "--expected-binding", cli["rca"]["incident_key"](row)])
    monkeypatch.setitem(cli["rca"], "request", lambda *_: {"incidents": [dict(row, device="gpu1")]})
    monkeypatch.setitem(cli["policy"], "remediate", lambda *a, **kw: pytest.fail("unexpected dispatch"))
    assert cli["main"]() == 1


@pytest.mark.parametrize("stream,extra,index,expected", [
    (False, b"", 0, True), (False, b"x", 0, False),
    (True, b"", 0, True), (True, b" x", 0, False),
    (True, b"", False, False), (True, b"", 0.0, False),
])
def test_canary_frame_boundaries(monkeypatch, stream, extra, index, expected):
    import io
    import runpy
    from types import SimpleNamespace

    canary = runpy.run_path("scripts/synthetic-canary")
    if stream:
        choice = {"index": index, "finish_reason": "stop", "delta": {"content": "OK"}}
        body = b"data: " + json.dumps({"choices": [choice]}).encode() + b"\n"
        body += b"data: [DONE]".ljust(8191) + extra + b"\n"
    else:
        call = {"type": "function", "function": {"name": "ping", "arguments": "{}"}}
        choice = {"index": index, "finish_reason": "tool_calls", "message": {"tool_calls": [call]}}
        body = json.dumps({"choices": [choice]}).encode().ljust(65536) + extra
    response = io.BytesIO(body)
    response.status = 200
    conn = SimpleNamespace(request=lambda *args: None, getresponse=lambda: response, close=response.close)
    monkeypatch.setitem(canary["ops"], "gateway", lambda *_: (conn, {}))
    assert canary["probe"](canary["TEXT" if stream else "TOOL"]) is expected
    assert response.closed


@pytest.mark.parametrize("stream", [True, False])
def test_canary_rejects_conflicting_finish_reasons(monkeypatch, stream):
    import io
    import runpy
    from types import SimpleNamespace

    canary = runpy.run_path("scripts/synthetic-canary")
    if stream:
        body = (b'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"length",'
                b'"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
    else:
        body = (b'{"choices":[{"message":{"tool_calls":[{"type":"function","function":'
                b'{"name":"ping","arguments":"{}"}}]},"finish_reason":"length",'
                b'"finish_reason":"tool_calls"}]}')
    response = io.BytesIO(body)
    response.status = 200
    conn = SimpleNamespace(request=lambda *args: None, getresponse=lambda: response, close=response.close)
    monkeypatch.setitem(canary["ops"], "gateway", lambda *_: (conn, {}))
    assert not canary["probe"](canary["TEXT" if stream else "TOOL"])
    assert response.closed


@pytest.mark.parametrize("failure", ["failed", "unhealthy", "health_unavailable", "unconfirmed"])
def test_retry_dispatch_after_unsuccessful_action(triage, failure):
    run, _, calls = triage
    run(failure)
    calls.clear()
    run("executed")
    assert calls.count("aiops-remediate") == 1


def test_truncated_reservation_tail_after_expiry(tmp_path):
    from orchestrator_runtime.remediation import remediate

    row = dict(id="a" * 64, host="ai-5820-01", device="b0-live-minicpm5-gpu0",
               root_cause="worker_unhealthy", status="active")
    audit = tmp_path / "audit"
    calls = []
    audit.write_text('{"timestamp":')
    result = remediate(row, audit, lambda *args: calls.append(args), lambda _: 200, apply=True, now=4000)
    assert result["outcome"] == "executed" and len(calls) == 1
    assert [json.loads(line)["outcome"] for line in audit.read_text().splitlines()] == [
        "truncated_tail", "reserved", "executed"]


def test_busy_cli_preserves_remediation_budget(monkeypatch, tmp_path):
    import subprocess
    import runpy
    import sys

    cli = runpy.run_path("scripts/aiops-remediate")
    row = dict(id="a" * 64, host="ai-5820-01", device="b0-live-minicpm5-gpu0",
               root_cause="worker_unhealthy", status="active")
    audit = tmp_path / "audit"
    monkeypatch.setitem(cli["main"].__globals__, "AUDIT", audit)
    monkeypatch.setitem(cli["rca"], "request", lambda *_: {"incidents": [row]})
    monkeypatch.setattr(sys, "argv", ["aiops-remediate", "--apply", "--incident-id", row["id"]])
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: "active\ninactive\ninactive\n")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected dispatch"))
    assert cli["main"]() == 1
    assert [json.loads(line)["outcome"] for line in audit.read_text().splitlines()] == ["controller_busy"]


def test_changed_cause_rechecks_legacy_approval_before_dispatch(tmp_path, monkeypatch):
    import runpy

    handle = runpy.run_path("scripts/aiops-loop")["handle"]
    scope = handle.__globals__
    row = dict(id="a" * 64, host="ai-5820-01", device="b0-live-minicpm5-gpu0",
               root_cause="gpu_driver_fault", status="active")
    report = tmp_path / f"RCA-{row['id']}.md"
    report.write_text(f"# Incident {row['id']}\n\nAdvisory only. No command was executed.\n"
                      "\n## Root cause hypothesis\nworker_unhealthy\n\n## Auto remediable\nTrue\n")
    calls = []

    def command(name, *args):
        calls.append(name)
        if name == "aiops-rca":
            header = scope["cli"]["rca"]["report_header"](row)
            report.write_text(header + "\n## Auto remediable\nFalse\n")
        return "executed"

    monkeypatch.setitem(scope, "STATE", tmp_path / "state")
    monkeypatch.setitem(scope, "REPORTS", tmp_path)
    monkeypatch.setitem(scope, "command", command)
    monkeypatch.setitem(scope, "notify", lambda message: None)
    assert scope["cli"]["policy"]["plan"](row)
    handle(row["host"], row, True)
    assert calls == ["aiops-rca"]


def test_local_notification_without_push_endpoint(tmp_path, monkeypatch, capsys):
    import runpy

    deliver = runpy.run_path("scripts/aiops-loop")["deliver"]
    monkeypatch.delenv("AIOPS_NOTIFY_URL", raising=False)
    pending = tmp_path / "incident.retry.pending"
    message = "AIHost ai-5820-01 incident aaaaaaaaaaaa (worker_unhealthy): rca_failed"
    pending.write_text(message)
    deliver(pending)
    assert capsys.readouterr().err.splitlines() == [message]
    assert not pending.exists()


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("fault", ["role", "refusal", "error", "choice_error", "function_call", "malformed"])
def test_contradictory_canary_response(monkeypatch, capsys, stream, fault):
    import io
    import runpy
    from types import SimpleNamespace

    canary = runpy.run_path("scripts/synthetic-canary")
    call = {"type": "function", "function": {"name": "ping", "arguments": "{}"}}
    message = {"content": "OK"} if stream else {"tool_calls": [call]}
    choice = {"finish_reason": "stop" if stream else "tool_calls"}
    if fault == "choice_error":
        choice["error"] = {}
    elif fault == "malformed":
        message = ["private"]
    else:
        message[fault] = {"role": "user", "refusal": "private", "error": {}, "function_call": {}}[fault]
    choice["delta" if stream else "message"] = message
    body = json.dumps({"choices": [choice]}).encode()
    response = io.BytesIO(b"data: " + body + b"\ndata: [DONE]\n" if stream else body)
    response.status = 200
    conn = SimpleNamespace(request=lambda *args: None, getresponse=lambda: response, close=response.close)
    monkeypatch.setitem(canary["ops"], "gateway", lambda *_: (conn, {}))
    assert not canary["probe"](canary["TEXT" if stream else "TOOL"])
    assert response.closed and "private" not in capsys.readouterr().out


def test_canary_recovers_interrupted_first_write(tmp_path):
    import runpy
    from datetime import datetime

    cycle = runpy.run_path("scripts/synthetic-canary")["cycle"]
    state = tmp_path / "synthetic-start"
    state.touch()
    events = []

    def offline(event):
        events.append(event)
        assert state.read_text().strip() == event["startsAt"]
        raise TimeoutError

    with pytest.raises(TimeoutError):
        cycle(lambda _: True, offline, state)
    assert cycle(lambda _: True, events.append, state)
    assert [event["status"] for event in events] == ["firing", "firing", "resolved"]
    assert len({event["startsAt"] for event in events}) == 1
    assert datetime.fromisoformat(events[0]["startsAt"]).tzinfo is not None
    assert not state.exists()


def test_new_aiops_causes_and_bounded_annotations(tmp_path):
    c = Correlator(tmp_path, tmp_path / "none")
    annotations = {
        "summary": "GPU memory pressure\nsecret=should-remain-only-bounded",
        "description": "x" * 900,
        "runbook_hint": "Check VRAM",
        "current_value": "0.95",
        "threshold": "0.90",
        "private_debug": "do-not-persist",
    }
    for i, (alertname, cause) in enumerate([
        ("AihostEngineStalled", "engine_stalled"),
        ("AihostGpuMemoryPressureCritical", "gpu_memory"),
        ("AihostITLJitterHigh", "itl_latency"),
        ("AihostSyntheticCanaryStale", "canary_stale"),
    ]):
        event = {"labels": {"alertname": alertname, "host": "h", "worker_id": f"w{i}"},
                 "annotations": annotations, "startsAt": f"1970-01-01T00:0{i}:00Z"}
        rows = c.update([event], 400 + i)
        row = next(r for r in rows if r["device"] == f"w{i}")
        assert row["root_cause"] == cause
        stored = next(iter(row["events"].values()))["annotations"]
        assert set(stored) == {"summary", "description", "runbook_hint", "current_value", "threshold"}
        assert "private_debug" not in stored
        assert stored["description"] == "x" * 512
        assert "\n" not in stored["summary"]
    # Persisted incident JSON carries the bounded annotations.
    data = [json.loads(p.read_text()) for p in tmp_path.glob("incident-*.json")]
    assert any(event.get("annotations", {}).get("runbook_hint") == "Check VRAM"
               for row in data for event in row["events"].values())
