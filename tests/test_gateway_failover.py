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
        "engineering/minicpm5", "engineering/deep", "engineering/qwen4-loom"}
    for route in routes:
        assert route["valid_until"] == "2026-12-31T00:00:00+00:00"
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
    for gate in ("active_work == 0", "queued_work == 0", "--memory_bytes=52613349376"):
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
