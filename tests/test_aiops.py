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
