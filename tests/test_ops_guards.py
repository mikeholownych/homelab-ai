"""Offline contracts for rolling qualification and non-disruptive GPU guards."""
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
    assert 0 < cap <= min(52 * 2**30, total * 0.82, total - 12 * 2**30)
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
    worker = Mock(**route)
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
