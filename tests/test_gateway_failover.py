from concurrent.futures import ThreadPoolExecutor
from threading import Event
from datetime import datetime, timezone
from pathlib import Path
import runpy
from unittest.mock import Mock

import pytest
import yaml

from roles.qualification_canary.files import canary


def test_qualified_canaries(tmp_path):
    cfg = yaml.safe_load(Path("inventory/production/host_vars/ai-5820-01.yml").read_text())
    routes = [r for r in cfg["orchestrator_gateway_workers"] if r.get("status") == "qualified"]
    assert {r["public_model_id"] for r in routes} == {
        "engineering/ornith15", "engineering/deep", "engineering/qwen4-loom"}
    for route in routes:
        assert route["valid_until"] == "2027-02-18T15:34:57+00:00"
        assert canary.renew(route, tmp_path, datetime.now(timezone.utc), lambda r: (200, "stop"))
        assert (tmp_path / (route["worker_id"] + ".json")).exists()


@pytest.mark.parametrize("states,expected", [
    ([True], "https://10.0.8.5:8443"),
    ([False, True], "https://10.0.8.6:8443"),
    ([TimeoutError(), True], "https://10.0.8.6:8443"),
    ([False, False], None),
])
def test_selection(states, expected):
    helper = runpy.run_path("scripts/aihost-failover-endpoint")
    probe = Mock(side_effect=states)
    assert helper["select"](probe)["endpoint"] == expected
    assert probe.call_count == len(states)


def test_peer_model_and_chain():
    forward = runpy.run_path("scripts/aihost-local-failover")["peer_body"]
    assert forward({"model": "engineering/auto"})["model"] == "engineering/qwen4-loom"
    with pytest.raises(ValueError):
        forward({"model": "engineering/deep", "previous_response_id": "resp_local"})


def test_staged_limits_contract():
    text = Path("playbooks/activate_staged_limits.yml").read_text()
    play, = yaml.safe_load(text)
    assert play["hosts"] == "ai-ms-s1-max-01" and play["serial"] == 1
    assert "never" in play["tags"] and play["vars"]["reboot_for_kernel_args"] is False
    for gate in ("active_work == 0", "queued_work == 0", "--memory_bytes=59055800320"):
        assert text.index(gate) < text.index("state: restarted")
    assert "amdgpu.lockup_timeout=60000" in text and "/proc/cmdline" in text
    assert "aihost-hrx-loom.service" in text and "/health?strict=true" in text
    for task in play["tasks"]:
        if "ansible.builtin.reboot" in task or "ansible.builtin.systemd_service" in task:
            assert "not ansible_check_mode" in task["when"]


def test_local_forwarder_auth_and_stream(monkeypatch):
    import io
    import json
    from types import SimpleNamespace

    module = runpy.run_path("scripts/aihost-local-failover")
    handler = module["Forwarder"]
    upstream = Mock()
    response = upstream.getresponse.return_value
    response.status = 200
    response.getheader.return_value = None
    response.read1.side_effect = [b"data: ok\n\n", b""]
    gateway = Mock(return_value=(upstream, {"Content-Type": "application/json"}))
    monkeypatch.setitem(module["ops"], "gateway", gateway)
    monkeypatch.setitem(module["helper"], "select", lambda: {"host": "ai-ms-s1-max-01"})
    request = handler.__new__(handler)
    request.server = SimpleNamespace(authorization=b"fixture")
    request.send_error = Mock()
    request.headers = {}
    request.forward()
    request.send_error.assert_called_once_with(401)
    gateway.assert_not_called()
    from email.message import Message
    request.headers = Message()
    request.headers["Authorization"] = "fixture"
    body = b'{"model":"engineering/auto"}'
    request.headers["Content-Length"] = str(len(body))
    request.rfile = io.BytesIO(body)
    request.wfile = io.BytesIO()
    request.path = "/v1/responses"
    request.command = "POST"
    request.send_response = request.send_header = request.end_headers = Mock()
    request.forward()
    assert json.loads(upstream.request.call_args.args[2])["model"] == "engineering/qwen4-loom"
    assert request.wfile.getvalue() == b"data: ok\n\n"
    upstream.request.assert_called_once()
    upstream.close.assert_called_once()


def test_canary_uses_authorized_worker_identity():
    unit = Path("roles/qualification_canary/templates/canary.service.j2").read_text()
    assert "User={{ orchestrator_gateway_user" in unit
    assert "LoadCredential=routes.json:/etc/local-ai/orchestrator/canary.json" in unit
    script = Path(canary.__file__).read_text()
    assert 'Path(os.environ["CREDENTIALS_DIRECTORY"]) / "routes.json"' in script


@pytest.fixture
def gateway(tmp_path):
    from tests.test_gateway_fast_admission import close, runtime

    instance = runtime(tmp_path)
    try:
        yield instance
    finally:
        close(instance)


def shared_request():
    return {"request_id": "shared", "model": "engineering/lead",
            "messages": [{"role": "user", "content": "hello"}]}


def test_selection_write_failure_frees_single_slot(gateway, monkeypatch):
    append = gateway.evidence.append

    def write(event, **fields):
        if event == "worker_selected":
            raise OSError("write failed")
        return append(event, **fields)

    with monkeypatch.context() as patch:
        patch.setattr(gateway.evidence, "append", write)
        with pytest.raises(OSError, match="write failed"):
            gateway.complete(shared_request())
    assert gateway.inflight_count() == gateway.admission.inflight("lead") == 0
    assert gateway.complete(shared_request(), deadline_ms=500)["status"] == "ok"


def test_duplicate_id_retains_first_call_for_shutdown(gateway, monkeypatch):
    entered, cancel = Event(), Event()
    adapter = gateway.adapters["lead"]
    complete = adapter.complete

    def wait_for_cancel(*args, **kwargs):
        entered.set()
        assert cancel.wait(3)
        return complete(*args, **kwargs)

    monkeypatch.setattr(adapter, "complete", wait_for_cancel)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(gateway.complete, shared_request(), cancel=cancel)
        try:
            assert entered.wait(2)
            assert gateway.complete(shared_request(), deadline_ms=50)["http_status"] in (429, 504)
            assert gateway.inflight_count() == 1
            assert not gateway.wait_idle(0)
            assert cancel.is_set()
        finally:
            cancel.set()
        assert first.result()["status"] != "ok"
    assert gateway.inflight_count() == 0


@pytest.mark.parametrize("reason", ["cancel", "quota", "400", "500", "empty", "validation"])
def test_no_capacity_recovery_without_success(gateway, monkeypatch, reason):
    from orchestrator_runtime.clients import Client, QuotaExceeded
    from orchestrator_runtime.stream_adapter import RequestCancelled
    from tests.test_gateway_fast_admission import hold

    admission = gateway.admission
    admission.set_slots("lead", 2)
    hold(gateway, "lead")
    admission.release("lead", ok=False)
    assert admission.limit("lead") == 1
    client = Client("test", "", frozenset({"workload"}), pool_quotas={"lead": {}})
    if reason in ("400", "500"):
        from orchestrator_runtime.failover import ProviderError

        error = ProviderError("invalid", status=int(reason), body="Failed to parse tool call arguments")
        monkeypatch.setattr(gateway.adapters["lead"], "complete", Mock(side_effect=error))
    elif reason == "empty":
        monkeypatch.setattr(gateway.adapters["lead"], "complete", Mock(return_value={"content": " "}))
    elif reason == "validation":
        monkeypatch.setattr(gateway, "validator", lambda output: False)
    elif reason == "cancel":
        monkeypatch.setattr(gateway.adapters["lead"], "complete", Mock(side_effect=RequestCancelled()))
    else:
        def admit(client, *, model=None, pool=None):
            if pool == "lead":
                raise QuotaExceeded("quota", 1)

        monkeypatch.setattr(gateway, "registry_clients_admit", admit)
    for _ in range(admission.aimd_increase_after):
        result = gateway.complete(shared_request(), client=client if reason == "quota" else None)
        assert result["status"] == {
            "quota": "limited", "cancel": "cancelled", "400": "rejected", "500": "rejected",
            "empty": "blocked", "validation": "blocked",
        }[reason]
        if reason == "quota":
            assert result["failure_class"] == "pool_quota_exceeded"
        assert admission.inflight("lead") == gateway.inflight_count() == 0
        assert admission.limit("lead") == 1
    monkeypatch.undo()
    threshold = admission.aimd_increase_after
    for successes in range(1, threshold + 1):
        assert gateway.complete(shared_request())["status"] == "ok"
        assert admission.limit("lead") == (2 if successes == threshold else 1)


def test_cancellation_preserves_partial_capacity_recovery(gateway, monkeypatch) -> None:
    from orchestrator_runtime.stream_adapter import RequestCancelled
    from tests.test_gateway_fast_admission import hold

    admission = gateway.admission
    admission.set_slots("lead", 4)
    hold(gateway, "lead")
    admission.release("lead", ok=False)
    for _ in range(admission.aimd_increase_after - 1):
        assert gateway.complete(shared_request())["status"] == "ok"
    assert admission.limit("lead") == 2
    with monkeypatch.context() as patch:
        patch.setattr(gateway.adapters["lead"], "complete", Mock(side_effect=RequestCancelled()))
        assert gateway.complete(shared_request())["status"] == "cancelled"
    assert admission.inflight("lead") == gateway.inflight_count() == 0
    assert admission.limit("lead") == 2
    assert gateway.complete(shared_request())["status"] == "ok"
    assert admission.limit("lead") == 3


@pytest.fixture
def local_proxy(monkeypatch):
    import io
    import json
    from email.message import Message
    from types import SimpleNamespace

    module = runpy.run_path("scripts/aihost-local-failover")
    upstream = Mock()
    response = upstream.getresponse.return_value
    response.status = 200
    response.getheader.side_effect = {
        "Content-Type": "application/json", "X-Request-ID": "req-one",
        "X-AIHost-Routed-Model": module["LOOM"], "X-AIHost-Termination": "output_limit",
        "X-AIHost-Route-Reason": "inflight_failover", "Retry-After": "5", "Set-Cookie": "private",
    }.get
    response.read1.side_effect = [b"{}", b""]
    gateway = Mock(return_value=(upstream, {"Authorization": "peer"}))
    monkeypatch.setitem(module["ops"], "gateway", gateway)

    def post(host, body, **headers):
        monkeypatch.setitem(module["helper"], "select", lambda: {"host": host})
        handler = module["Forwarder"]
        request = handler.__new__(handler)
        request.server = SimpleNamespace(authorization=b"fixture")
        request.path = "/v1/responses"
        request.command = "POST"
        request.headers = Message()
        request.headers["Authorization"] = "fixture"
        for name, value in headers.items():
            request.headers[name] = value
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        request.headers["Content-Length"] = str(len(payload))
        request.rfile, request.wfile = io.BytesIO(payload), io.BytesIO()
        request.send_error, request.send_response = Mock(), Mock()
        request.send_header, request.end_headers = Mock(), Mock()
        request.forward()
        return request

    return post, gateway, upstream


@pytest.mark.parametrize("host", ["ai-5820-01", "ai-ms-s1-max-01"])
def test_proxy_preserves_dispatch_controls(local_proxy, host):
    post, _, upstream = local_proxy
    controls = {"X-Session-ID": "session", "X-Task-Class": "coding",
                "X-AIHost-Priority": "interactive", "X-AIHost-Deadline-Ms": "3400",
                "X-AIHost-Attempt": "2", "X-AIHost-Previous-Request": "req-zero",
                "X-AIHost-Reasoning-Effort": "low", "X-AIHost-Reasoning": "on"}
    post(host, {"model": "engineering/auto", "input": "go"},
         **{k.lower(): v for k, v in controls.items()}, Cookie="private", Host="localhost")
    upstream.request.assert_called_once()
    assert upstream.request.call_args.args[3] == {
        "Content-Type": "application/json", "Authorization": "peer", **controls}


@pytest.mark.parametrize("host", ["ai-5820-01", "ai-ms-s1-max-01"])
def test_proxy_preserves_caller_request_id(local_proxy, host):
    post, _, upstream = local_proxy
    request = post(host, {"model": "engineering/auto", "input": "go"}, **{"x-request-id": "caller-id"})
    upstream.request.assert_called_once()
    assert upstream.request.call_args.args[3]["X-Request-ID"] == "caller-id"
    request.send_header.assert_any_call("X-Request-ID", "req-one")


@pytest.mark.parametrize("values", [["one", "two"], ["bad\tid"], [" callered "]])
def test_forwarded_request_id_is_sanitized(monkeypatch, values):
    import io
    import json
    import runpy
    from email.message import Message
    from types import SimpleNamespace
    from uuid import UUID

    module = runpy.run_path("scripts/aihost-local-failover")
    upstream = Mock()
    response = upstream.getresponse.return_value
    response.status = 200
    response.getheader.side_effect = {
        "Content-Type": "application/json", "X-Request-ID": "upstream-id",
    }.get
    response.read1.side_effect = [b"{}", b""]
    monkeypatch.setitem(module["ops"], "gateway", Mock(return_value=(upstream, {"Authorization": "peer"})))
    monkeypatch.setitem(module["helper"], "select", lambda: {"host": "ai-5820-01"})
    handler = module["Forwarder"]
    request = handler.__new__(handler)
    request.server = SimpleNamespace(authorization=b"fixture")
    request.path = "/v1/responses"
    request.command = "POST"
    request.headers = Message()
    request.headers["Authorization"] = "fixture"
    for value in values:
        request.headers.add_header("X-Request-ID", value)
    payload = json.dumps({"model": "engineering/auto", "input": "go"}).encode()
    request.headers["Content-Length"] = str(len(payload))
    request.rfile, request.wfile = io.BytesIO(payload), io.BytesIO()
    request.send_error, request.send_response = Mock(), Mock()
    request.send_header, request.end_headers = Mock(), Mock()
    request.forward()
    forwarded = upstream.request.call_args.args[3]["X-Request-ID"]
    assert (UUID(forwarded).version == 4) if values != [" callered "] else forwarded == " callered "


@pytest.mark.parametrize("host", ["ai-5820-01", "ai-ms-s1-max-01"])
def test_proxy_preserves_result_metadata(local_proxy, host):
    post, _, _ = local_proxy
    request = post(host, {"model": "engineering/auto", "input": "go"})
    assert dict(call.args for call in request.send_header.call_args_list) == {
        "Content-Type": "application/json", "X-Request-ID": "req-one", "Retry-After": "5",
        "X-AIHost-Routed-Model": "engineering/qwen4-loom", "X-AIHost-Termination": "output_limit",
        "X-AIHost-Route-Reason": "inflight_failover", "Connection": "close"}


def test_loom_chain_requires_explicit_replay_on_standby(local_proxy):
    import json
    post, gateway, upstream = local_proxy
    body = {"model": "engineering/qwen4-loom", "previous_response_id": "resp_primary",
            "input": [{"type": "function_call_output", "call_id": "c", "output": "42"}]}
    rejected = post("ai-ms-s1-max-01", body)
    rejected.send_error.assert_called_once_with(409, "Resend full history on failover")
    gateway.assert_not_called()
    replay = {"model": body["model"], "input": [
        {"role": "user", "content": "lookup"},
        {"type": "function_call", "call_id": "c", "name": "lookup", "arguments": "{}"}, *body["input"]]}
    post("ai-ms-s1-max-01", replay)
    upstream.request.assert_called_once()
    assert json.loads(upstream.request.call_args.args[2]) == replay


def test_primary_keeps_response_chain(local_proxy):
    import json
    post, _, upstream = local_proxy
    body = {"model": "engineering/qwen4-loom", "previous_response_id": "resp_primary", "input": "go"}
    post("ai-5820-01", body)
    assert json.loads(upstream.request.call_args.args[2]) == body


@pytest.mark.parametrize("previous", ["", False, 0, "resp_primary"])
def test_standby_rejects_any_non_null_chain_before_model_remap(local_proxy, previous):
    post, gateway, _ = local_proxy
    request = post("ai-ms-s1-max-01", {"model": "engineering/auto", "input": "go",
                                       "previous_response_id": previous})
    request.send_error.assert_called_once_with(409, "Resend full history on failover")
    gateway.assert_not_called()


@pytest.mark.parametrize("host", ["ai-5820-01", "ai-ms-s1-max-01"])
def test_submitted_post_never_replayed_after_lost_response(local_proxy, host):
    post, gateway, upstream = local_proxy
    upstream.getresponse.side_effect = ConnectionResetError()
    request = post(host, {"model": "engineering/auto", "input": "go", "previous_response_id": None},
                   **{"X-Request-ID": "req-lost"})
    request.send_error.assert_called_once_with(502)
    gateway.assert_called_once()
    upstream.request.assert_called_once()
    assert upstream.request.call_args.args[3]["X-Request-ID"] == "req-lost"
    upstream.close.assert_called_once()


def test_forwarder_http_switch_requires_full_replay(monkeypatch):
    import json
    from http.client import HTTPConnection
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    module = runpy.run_path("scripts/aihost-local-failover")
    received = []
    stream = b'event: response.incomplete\ndata: {"type":"response.incomplete"}\n\n'

    class Peer(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.headers, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("X-Request-ID", "upstream-id")
            self.send_header("X-AIHost-Termination", "output_limit")
            self.send_header("X-AIHost-Route-Reason", "fallback")
            self.end_headers()
            self.wfile.write(stream)

    address = ("127.0.0.1", 0)
    with ThreadingHTTPServer(address, Peer) as peer, ThreadingHTTPServer(address, module["Forwarder"]) as proxy:
        proxy.authorization = b"Bearer local"
        select = Mock(side_effect=[{"host": host} for host in ("ai-5820-01", "ai-ms-s1-max-01", "ai-ms-s1-max-01")])
        monkeypatch.setitem(module["helper"], "select", select)
        destinations = []

        def connect(host, ip, timeout, *, peer):
            destinations.append((host, peer))
            return HTTPConnection(*peer_address, timeout=2), {"Authorization": "Bearer upstream"}

        peer_address = peer.server_address
        monkeypatch.setitem(module["ops"], "gateway", connect)

        def post(body):
            connection = HTTPConnection(*proxy.server_address, timeout=3)
            try:
                connection.request("POST", "/v1/responses", json.dumps(body), {
                    "Authorization": "Bearer local", "x-request-id": "caller-id",
                    "x-session-id": "session", "x-aihost-deadline-ms": "1234"})
                response = connection.getresponse()
                return response.status, response.headers, response.read()
            finally:
                connection.close()

        threads = [Thread(target=server.serve_forever, args=(0.05,), daemon=True) for server in (peer, proxy)]
        for thread in threads:
            thread.start()
        try:
            result = {"type": "function_call_output", "call_id": "c", "output": "42"}
            chain = {"model": module["LOOM"], "previous_response_id": "resp_primary", "input": [result], "stream": True}
            assert post(chain)[0] == 200
            status, headers, _ = post(chain)
            assert status == 409
            assert headers.get_all("X-Request-ID") == ["caller-id"]
            assert len(received) == 1 and received[0][1] == chain
            replay = {"model": "engineering/auto", "stream": True, "input": [
                {"role": "user", "content": "lookup"},
                {"type": "function_call", "call_id": "c", "name": "lookup", "arguments": "{}"}, result]}
            status, headers, data = post(replay)
            assert destinations == [("ai-5820-01", True), ("ai-ms-s1-max-01", True)]
            assert status == 200 and data == stream
            assert headers["X-Request-ID"] == "upstream-id"
            assert headers["X-AIHost-Termination"] == "output_limit"
            assert headers["X-AIHost-Route-Reason"] == "fallback"
            assert len(received) == 2 and received[1][1] == dict(replay, model=module["LOOM"])
            for sent, _ in received:
                assert sent["Authorization"] == "Bearer upstream"
                assert sent["X-Request-ID"] == "caller-id"
                assert sent["X-Session-ID"] == "session"
                assert sent["X-AIHost-Deadline-Ms"] == "1234"
        finally:
            proxy.shutdown()
            peer.shutdown()
            for thread in threads:
                thread.join(timeout=1)


@pytest.mark.parametrize("status,expected", [("draining", False), ("healthy", True)])
def test_forwarder_operator_readiness(monkeypatch, status, expected):
    import json

    helper = runpy.run_path("scripts/aihost-failover-endpoint")
    conn = Mock()
    response = conn.getresponse.return_value
    response.status = 200
    response.read.return_value = json.dumps({"ready": True, "status": status}).encode()
    connect = Mock(return_value=(conn, {}))
    monkeypatch.setitem(helper["ops"], "gateway", connect)
    assert helper["healthy"]("ai-ms-s1-max-01", "10.0.8.6") is expected
    assert not connect.call_args.kwargs.get("peer")
    conn.close.assert_called_once()


def test_forwarder_models_use_operator(monkeypatch):
    from email.message import Message

    module = runpy.run_path("scripts/aihost-local-failover")
    monkeypatch.setitem(module["helper"], "select", lambda: {"host": "ai-ms-s1-max-01"})
    conn = Mock()
    conn.getresponse.return_value.read1.return_value = b""
    connect = Mock(return_value=(conn, {}))
    monkeypatch.setitem(module["ops"], "gateway", connect)
    request = Mock(command="GET", path="/v1/models", headers=Message())
    request.headers["Authorization"] = "Bearer local"
    request.server.authorization = b"Bearer local"
    module["Forwarder"].forward(request)
    assert not connect.call_args.kwargs.get("peer")
    conn.request.assert_called_once()


@pytest.mark.parametrize("ids", [[], ["one", "two"], ["bad\tid"], ["caller:123"]])
def test_local_error_request_id(ids):
    from http.client import HTTPConnection
    from http.server import HTTPServer
    from threading import Thread
    from uuid import UUID

    handler = runpy.run_path("scripts/aihost-local-failover")["Forwarder"]
    with HTTPServer(("127.0.0.1", 0), handler) as server:
        server.authorization = b"Bearer local"
        conn = HTTPConnection(*server.server_address, timeout=3)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            conn.putrequest("GET", "/v1/models")
            for value in ids:
                conn.putheader("X-Request-ID", value)
            conn.endheaders()
            response = conn.getresponse()
            response.read()
            assert response.status == 401
            values = response.headers.get_all("X-Request-ID", [])
            assert len(values) == 1
            if ids == ["caller:123"]:
                assert values == ids
            else:
                assert UUID(values[0]).version == 4
        finally:
            conn.close()
            server.shutdown()
            thread.join(timeout=3)
            assert not thread.is_alive()


@pytest.mark.parametrize("verdict", [True, False])
def test_capacity_recovery_cancelled_during_validation(gateway, monkeypatch, verdict):
    from tests.test_gateway_fast_admission import hold

    admission = gateway.admission
    admission.set_slots("lead", 4)
    hold(gateway, "lead")
    admission.release("lead", ok=False)
    for _ in range(admission.aimd_increase_after - 1):
        assert gateway.complete(shared_request())["status"] == "ok"
    assert admission.limit("lead") == 2
    cancel = Event()

    def validate(output):
        cancel.set()
        return verdict

    with monkeypatch.context() as patch:
        patch.setattr(gateway, "validator", validate)
        result = gateway.complete(dict(shared_request(), request_id="during-validation"), cancel=cancel)
    assert cancel.is_set()
    assert (result["status"], admission.limit("lead")) == ("cancelled", 2)
    assert gateway.inflight_count() == admission.inflight("lead") == 0
    events = [row["event"] for row in gateway.evidence.records() if row.get("request_id") == "during-validation"]
    assert events.count("request_cancelled") == 1
    assert "response_validated" not in events and "response_rejected" not in events
    assert gateway.complete(shared_request())["status"] == "ok"
    assert admission.limit("lead") == 3


@pytest.mark.parametrize("host", ["ai-5820-01", "ai-ms-s1-max-01"])
def test_forwarder_rejects_ambiguous_response_chain(local_proxy, host):
    post, gateway, upstream = local_proxy
    request = post(host, b'{"model":"engineering/qwen4-loom","input":"continue",'
                         b'"previous_response_id":"resp_primary","previous_response_id":null}')
    request.send_error.assert_called_once_with(400)
    gateway.assert_not_called()
    upstream.request.assert_not_called()
