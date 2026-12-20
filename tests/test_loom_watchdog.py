from pathlib import Path

from jinja2 import Template

ROLE = Path("roles/hrx_loom")


def test_watchdog_schedule():
    timer = Template((ROLE / "templates/watchdog.timer.j2").read_text()).render()
    assert "OnUnitActiveSec=30s" in timer
    service = Template((ROLE / "templates/watchdog.service.j2").read_text()).render(
        hrx_loom_service="aihost-hrx-loom.service", hrx_loom_worker_id="ms-s1-hrx-loom-qwen4")
    assert "Type=oneshot" in service and "TimeoutStartSec=20s" in service
    assert "aihost-hrx-loom.service ms-s1-hrx-loom-qwen4" in service


def test_rolling_restart_budget(tmp_path):
    from roles.hrx_loom.files import loom_watchdog as wd
    state = tmp_path / "history"
    assert [wd.reserve(state, t) for t in (1, 31, 61, 91, 600, 601)] == [True, True, True, False, False, True]


def test_fault_threshold():
    from roles.hrx_loom.files import loom_watchdog as wd
    assert not wd.failed({})
    assert not wd.failed({"healthy": False, "consecutive_failures": 4})
    assert wd.failed({"healthy": False, "consecutive_failures": 5})
    assert wd.failed({"circuit_breaker": "open", "consecutive_failures": 8})
    assert not wd.failed({"healthy": True, "consecutive_failures": 5})


def test_recovery_targets_only_current_invocation(monkeypatch, tmp_path):
    from unittest.mock import Mock
    from roles.hrx_loom.files import loom_watchdog as wd
    monkeypatch.setattr(wd, "HISTORY", tmp_path / "history")
    run = Mock(return_value=Mock(returncode=0, stdout=b"driver_failure DATA_LOSS(15)"))
    monkeypatch.setattr(wd.subprocess, "run", run)
    monkeypatch.setattr(wd, "invocation", Mock(side_effect=["old", "new", "new", "new"]))
    wd.check("loom.service", "worker")
    assert run.call_count == 1 and "_SYSTEMD_INVOCATION_ID=old" in run.call_args.args[0]
    wd.check("loom.service", "worker")
    assert run.call_args.args[0] == ["systemctl", "--no-block", "try-restart", "loom.service"]


def test_recovery_defers_unhealthy_restart_during_worker_startup_grace(monkeypatch, tmp_path):
    from unittest.mock import Mock
    from roles.hrx_loom.files import loom_watchdog as wd
    monkeypatch.setattr(wd, "HISTORY", tmp_path / "history")
    monkeypatch.setattr(wd, "invocation", lambda unit: "current")
    monkeypatch.setattr(wd, "startup_grace_active", lambda unit: True)
    run = Mock(return_value=Mock(returncode=1, stdout=b""))
    monkeypatch.setattr(wd.subprocess, "run", run)
    monkeypatch.setattr(wd, "unhealthy", lambda worker: True)
    wd.check("unit.service", "worker")
    assert not any(call.args[0][-2:] == ["try-restart", "unit.service"] for call in run.call_args_list)
