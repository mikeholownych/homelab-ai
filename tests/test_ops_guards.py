"""Offline contracts for rolling qualification and non-disruptive GPU guards."""
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "roles"


def host(name):
    return yaml.safe_load((ROOT / f"inventory/production/host_vars/{name}.yml").read_text())


def test_tier_aliases_match_existing_policies():
    aliases = host("ai-5820-01")["orchestrator_gateway_model_aliases"]
    for tier, model in [("fast", "minicpm5"), ("reason", "deep"), ("long", "qwen4-loom")]:
        assert aliases["engineering/" + tier] == aliases["engineering/" + model]


def test_headroom_staged_without_activation():
    data = host("ai-ms-s1-max-01")
    total = 65868951552
    cap = data["hrx_loom_memory_bytes"]
    assert cap == 59055800320
    assert 0 < cap <= min(55 * 2**30, total * 0.90, total - 6 * 2**30)
    assert data["hrx_loom_lockup_timeout_ms"] == 60000
    tasks = (ROLES / "hrx_loom/tasks/stage.yml").read_text()
    assert "amdgpu.lockup_timeout=" in tasks and "update-grub" in tasks
    assert "state: restarted" not in tasks and "ansible.builtin.reboot" not in tasks


def test_port_conflicts_include_instances_and_legacy():
    from filter_plugins.worker_limits import conflicting_gpu_ports

    values = host("ai-5820-01")
    assert not conflicting_gpu_ports(values)
    values["strata_worker_port"] = "8002"
    assert conflicting_gpu_ports(values) == [8002]
    values["strata_workers"] = [{"port": 8002, "enabled": False}, {"port": 8001}]
    assert not conflicting_gpu_ports(values)
    values["strata_workers"][0]["enabled"] = True
    assert conflicting_gpu_ports(values) == [8002]
    values["llama_cpp_container_enabled"] = False
    assert not conflicting_gpu_ports(values)
    for role in ("strata_worker", "llama_cpp_container"):
        first = yaml.safe_load((ROLES / role / "tasks/main.yml").read_text())[0]
        assert "conflicting_gpu_ports" in str(first["ansible.builtin.assert"])


def test_gpu_guards_pass_named_fields_not_the_deprecated_vars_dict():
    magic_vars = re.compile(r"(?<![\w.])vars(?!\s*:)")
    port_fields = (
        "llama_cpp_container_enabled",
        "strata_worker_enabled",
        "llama_cpp_container_workers",
        "strata_worker_instances",
        "strata_workers",
        "strata_worker_port",
    )
    for role in ("llama_cpp_container", "strata_worker", "hrx_loom"):
        text = (ROLES / role / "tasks/main.yml").read_text()
        assert magic_vars.search(text) is None, role
    for role in ("llama_cpp_container", "strata_worker"):
        task = yaml.safe_load((ROLES / role / "tasks/main.yml").read_text())[0]
        rendered = str(task["vars"]["gpu_port_values"])
        assert "conflicting_gpu_ports" in str(task["ansible.builtin.assert"])
        for field in port_fields:
            assert field in rendered
    limits = {
        "llama_cpp_container": (
            "llama_cpp_container_workers",
            "orchestrator_gateway_workers",
        ),
        "hrx_loom": (
            "hrx_loom_device",
            "hrx_loom_exclusive",
            "hrx_loom_memory_bytes",
            "hrx_loom_worker_id",
            "orchestrator_gateway_workers",
        ),
    }
    for role, fields in limits.items():
        tasks = yaml.safe_load((ROLES / role / "tasks/main.yml").read_text())
        task = next(item for item in tasks if "valid_worker_limits" in str(item))
        rendered = str(task["vars"]["worker_limit_values"])
        for field in fields:
            assert field in rendered


def test_precheck_is_device_specific():
    from roles.dual_gpu_watchdog.files.vram_precheck import stale

    stats = {"device_index": 1, "memory": {"used_mib": {"tile_0": {"current": 1024}}}}
    ps = {"device_util_by_proc_list": []}
    assert not stale(1, stats, ps)
    stats["memory"]["used_mib"]["tile_0"]["current"] = 1025
    assert stale(1, stats, ps)
    assert not stale(0, stats, ps)
    ps["device_util_by_proc_list"].append({"device_id": 1})
    assert not stale(1, stats, ps)
    tasks = (ROLES / "dual_gpu_watchdog/tasks/main.yml").read_text()
    assert "ExecStartPre=" in tasks and "vram-precheck" in tasks


def test_renewal_is_bounded_and_identity_scoped(tmp_path, monkeypatch):
    from roles.qualification_canary.files import canary
    from orchestrator_runtime import engines

    monkeypatch.setattr(engines, "ATTESTATIONS", tmp_path)
    route = next(w for w in host("ai-ms-s1-max-01")["orchestrator_gateway_workers"] if w.get("status") == "qualified")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    route["valid_until"] = (now + timedelta(days=1)).isoformat()
    probe = Mock(return_value=(200, "stop"))
    assert canary.renew(route, tmp_path, now, probe)
    probe.assert_called_once_with(route)
    from types import SimpleNamespace
    worker = SimpleNamespace(**route)
    assert engines.effective_expiry(worker) == (now + timedelta(days=14)).isoformat()
    for result in [(503, "stop"), (200, "length"), (200, None), TimeoutError()]:
        probe = Mock(side_effect=[result])
        assert not canary.renew(route, tmp_path, now + timedelta(days=7), probe)
        probe.assert_called_once()
        assert engines.effective_expiry(worker) == (now + timedelta(days=14)).isoformat()
    worker.revision = "different"
    assert engines.effective_expiry(worker) == route["valid_until"]
    timer = (ROLES / "qualification_canary/files/canary.timer").read_text()
    assert "OnCalendar=weekly" in timer and "Persistent=true" in timer


@pytest.mark.parametrize("case", ["valid", "missing", "empty", "wrong", "model", "served", "tool", "multiple",
                                  "oversize", "error", "refusal", "function_call", "bad_tools",
                                  "short", "duplicate_model", "duplicate_answer", "nonfinite",
                                  "overflow", "choice_error", "message_error"])
def test_canary_validates_actual_http_completion(case, tmp_path, monkeypatch):
    import json
    from roles.qualification_canary.files import canary

    route = next(w for w in host("ai-5820-01")["orchestrator_gateway_workers"] if w.get("remote_gateway_worker_id"))
    route.pop("token_file", None)
    route["endpoint"] = "https://example.invalid"
    route["valid_until"] = "2000-01-01T00:00:00Z"
    message = {"role": "assistant", "content": {"empty": "", "wrong": "NO"}.get(case, "OK\n")}
    if case == "tool":
        message["tool_calls"] = [{"id": "unexpected"}]
    if case == "bad_tools":
        message["tool_calls"] = {}
    doc = {"model": "unexpected" if case == "model" else route["model_id"],
           "choices": [{"message": message, "finish_reason": "stop"}] * (2 if case == "multiple" else 1)}
    if case == "error":
        doc["error"] = {"message": "provider failure"}
    if case == "choice_error":
        doc["choices"][0]["error"] = {"message": "provider failure"}
    if case == "message_error":
        message["error"] = {"message": "provider failure"}
    if case == "refusal":
        message["refusal"] = "declined"
    if case == "function_call":
        message["function_call"] = {"name": "unexpected", "arguments": "{}"}
    if case == "missing":
        del doc["choices"][0]["message"]
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    raw = json.dumps(doc).encode() + (b" " * 65536 if case == "oversize" else b"")
    if case == "duplicate_model":
        raw = b'{"model":"other",' + raw[1:]
    if case == "duplicate_answer":
        raw = raw.replace(b'"content":', b'"content":"NO","content":')
    if case == "nonfinite":
        raw = b'{"usage":NaN,' + raw[1:]
    if case == "overflow":
        raw = b'{"usage":1e999,' + raw[1:]
    headers = {"X-AIHost-Served-Model": "wrong" if case == "served" else route["remote_model_id"],
               "Content-Length": str(len(raw) + (case == "short"))}
    response.getheader.side_effect = headers.get
    receipt = tmp_path / (route["worker_id"] + ".json")
    receipt.write_text("previous")
    response.read.side_effect = lambda size: raw[:size]
    monkeypatch.setattr(canary.http.client, "HTTPSConnection", Mock(return_value=connection))
    assert canary.renew(route, tmp_path, datetime.now(timezone.utc)) is (case == "valid")
    if case == "valid":
        assert json.loads(receipt.read_text())["remote_model_id"] == route["remote_model_id"]
    else:
        assert receipt.read_text() == "previous"
    connection.request.assert_called_once()
    connection.close.assert_called_once()


@pytest.mark.parametrize("key", ["remote_gateway_worker_id", "remote_model_id"])
def test_peer_renewal_cannot_follow_identity_change(key, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from roles.qualification_canary.files import canary
    from orchestrator_runtime import engines

    monkeypatch.setattr(engines, "ATTESTATIONS", tmp_path)
    route = next(w for w in host("ai-5820-01")["orchestrator_gateway_workers"] if w.get("remote_gateway_worker_id"))
    route["valid_until"] = "2000-01-01T00:00:00Z"
    now = datetime.now(timezone.utc)
    assert canary.renew(route, tmp_path, now, lambda _: (200, "stop"))
    assert engines.effective_expiry(SimpleNamespace(**route)) == (now + timedelta(days=14)).isoformat()
    route[key] = "changed"
    assert engines.effective_expiry(SimpleNamespace(**route)) == route["valid_until"]


def test_empty_canary_routes_fail(tmp_path):
    import subprocess
    import sys

    (tmp_path / "routes.json").write_text("[]")
    result = subprocess.run([sys.executable, ROLES / "qualification_canary/files/canary.py"],
                            env={"CREDENTIALS_DIRECTORY": str(tmp_path)}, timeout=5)
    assert result.returncode == 1


def test_canary_scheduling_tracks_current_selection(tmp_path):
    import subprocess

    tasks = yaml.safe_load((ROLES / "qualification_canary/tasks/main.yml").read_text())
    select = [task for task in tasks if "ansible.builtin.set_fact" in task]
    timer = tasks[-1]["ansible.builtin.systemd_service"]
    play = []
    for active in (True, False):
        check = {"ansible.builtin.assert": {"that": [
            f"selected | from_json | length == {int(active)}",
            "not (selected | from_json) or (selected | from_json)[0].status == 'qualified'",
            "canary_routes == ['unrelated']",
            f"scheduled | bool == {active}",
            f"timer_state == '{'started' if active else 'stopped'}'"]},
            "vars": {"scheduled": timer["enabled"], "timer_state": timer["state"],
                     "selected": next(t["ansible.builtin.copy"]["content"] for t in tasks
                                      if "content" in t.get("ansible.builtin.copy", {}))}}
        play.append(dict(hosts="localhost", gather_facts=False, tasks=select + [check],
                         vars={"orchestrator_gateway_workers": [{"status": "qualified" if active else "measured"}]}))
    local = tmp_path / "select.yml"
    local.write_text(yaml.safe_dump(play))
    result = subprocess.run([ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local,
                             "-e", '{"canary_routes":["unrelated"]}'],
                            cwd=tmp_path, timeout=20, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("key", ["remote_gateway_worker_id", "remote_model_id"])
def test_canary_rejects_partial_peer_identity(key, tmp_path):
    from roles.qualification_canary.files import canary

    route = next(w for w in host("ai-5820-01")["orchestrator_gateway_workers"] if w.get("remote_gateway_worker_id"))
    route.pop(key)
    probe = Mock(return_value=(200, "stop"))
    assert not canary.renew(route, tmp_path, datetime.now(timezone.utc), probe)
    probe.assert_not_called()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("key", ["worker_id", "model_id", "revision", "artifact_digest", "runtime_image_digest",
                                 "endpoint"])
def test_canary_requires_complete_identity_before_probe(key, tmp_path):
    from roles.qualification_canary.files import canary

    route = next(w for w in host("ai-ms-s1-max-01")["orchestrator_gateway_workers"] if w.get("status") == "qualified")
    receipt = tmp_path / (route["worker_id"] + ".json")
    receipt.write_text("prior")
    probe = Mock(return_value=(200, "stop"))
    route.pop(key)
    for candidate in (route, {**route, key: " "}, {**route, key: False}):
        assert not canary.renew(candidate, tmp_path, datetime.now(timezone.utc), probe)
    probe.assert_not_called()
    assert list(tmp_path.iterdir()) == [receipt]
    assert receipt.read_text() == "prior"

def test_canary_requires_single_component_worker_id(tmp_path):
    from roles.qualification_canary.files import canary

    route = next(w for w in host("ai-ms-s1-max-01")["orchestrator_gateway_workers"] if w.get("status") == "qualified")
    probe = Mock(return_value=(200, "stop"))
    for name in ("nested/worker", ".", ".."):
        assert not canary.renew(dict(route, worker_id=name), tmp_path, datetime.now(timezone.utc), probe)
    probe.assert_not_called()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("missing", [True, False])
def test_canary_peer_topology_requires_both_identities(tmp_path, missing):
    from roles.qualification_canary.files import canary

    route = next(w for w in host("ai-5820-01")["orchestrator_gateway_workers"]
                 if w.get("topology") == "hrx-loom-gateway-peer")
    for key in ("remote_gateway_worker_id", "remote_model_id"):
        if missing:
            del route[key]
        else:
            route[key] = None
    receipt = tmp_path / (route["worker_id"] + ".json")
    receipt.write_text("prior")
    probe = Mock(return_value=(200, "stop"))
    assert not canary.renew(route, tmp_path, datetime.now(timezone.utc), probe)
    probe.assert_not_called()
    assert receipt.read_text() == "prior"


def test_loom_staging_retries(tmp_path):
    import subprocess
    from jinja2 import Environment, StrictUndefined

    tasks = yaml.safe_load((ROLES / "hrx_loom/tasks/stage.yml").read_text())
    env = Environment(undefined=StrictUndefined)
    check = next(t for t in tasks if t.get("ansible.builtin.command", {}).get("argv", [""])[0] == "grep")
    config = tmp_path / "grub.cfg"
    argv = [env.from_string(arg).render(hrx_loom_lockup_timeout_ms=60000)
            for arg in check["ansible.builtin.command"]["argv"][:-1]]
    for line, rc in [
        ("  linux /vmlinuz amdgpu.lockup_timeout=600000", 1),
        ("# linux /vmlinuz amdgpu.lockup_timeout=60000", 1),
        ("linux /vmlinuz amdgpuXlockup_timeout=60000", 1),
        ("  linux /vmlinuz amdgpu.lockup_timeout=60000 quiet", 0),
        ("linuxefi /vmlinuz amdgpu.lockup_timeout=60000", 0),
    ]:
        config.write_text(line + "\n")
        assert subprocess.run([*argv, config]).returncode == rc

    reload_task = next(t for t in tasks if "ansible.builtin.systemd_service" in t)
    conditions = [env.compile_expression(expr) for expr in reload_task["when"]]
    for tags, changed, pending, expected in [
        (["gpu_stage"], False, "yes", True),
        (["gpu_stage"], False, "no", False),
        (["gpu_stage"], True, "no", True),
        (["all"], False, "yes", False),
    ]:
        assert all(expr(ansible_run_tags=tags, hrx_loom_unit_staged={"changed": changed},
                        hrx_loom_reload_needed={"stdout": pending}) for expr in conditions) == expected


def test_synthetic_canary_private_directories(tmp_path):
    import os
    import subprocess

    tasks = yaml.safe_load((ROLES / "synthetic_canary/tasks/main.yml").read_text())
    directories = [t for t in tasks if t.get("ansible.builtin.file", {}).get("state") == "directory"]
    command = tmp_path / ".local/bin"
    units = tmp_path / ".config/systemd/user"
    for path in (command, units):
        path.mkdir(parents=True)
        path.chmod(0o775)
    play = tmp_path / "directories.yml"
    play.write_text(yaml.safe_dump([dict(hosts="localhost", gather_facts=False, tasks=directories)]))

    def apply():
        return subprocess.run([ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", "-c", "local", play],
                              env={**os.environ, "HOME": str(tmp_path)}, cwd=tmp_path,
                              timeout=30, capture_output=True, text=True, check=True).stdout

    apply()
    assert command.stat().st_mode & 0o777 == 0o755
    assert units.stat().st_mode & 0o777 == 0o700
    command.chmod(0o700)
    assert "changed=0" in apply()
    assert command.stat().st_mode & 0o777 == 0o700
