import pytest

from orchestrator_runtime.watchdog import Action, Ladder, Policy, StallTracker


def test_stall_tracker_counts_only_running_work_without_progress():
    t = StallTracker()
    assert t.update("w", 0, 1, 10) == 0
    assert t.update("w", 60, 1, 10) == 60          # running, nothing moved
    assert t.update("w", 90, 1, 11) == 0           # progress resets
    assert t.update("w", 200, 0, 11) == 0          # idle engine is never stalled
    assert t.update("w", 300, None, 11) == 0       # unknown reading is never a stall
    assert t.update("w", 310, 1, None) == 0


def drive(ladder, now, stalled, results=None):
    """Ask, then report success for whatever was asked; returns the list of actions taken."""
    taken = []
    for _ in range(10):
        action = ladder.decide("w", stalled, now)
        if action is None:
            break
        taken.append(action)
        ladder.performed("w", action, now, (results or {}).get(action, True))
        if action in (Action.UNDRAIN, Action.ALERT):  # a restarted worker's stall clock starts over
            break
    return taken


def test_ladder_order_drain_then_stop_restart_readmit():
    p = Policy(stuck_after_s=120, drain_wait_s=30)
    ladder = Ladder(p)
    assert drive(ladder, 0, 119) == []                       # not stuck yet
    assert drive(ladder, 1, 121) == [Action.DRAIN]           # stuck: stop routing first
    assert drive(ladder, 20, 140) == []                      # drain_wait not elapsed
    assert drive(ladder, 40, 160) == [Action.STOP, Action.RESTART, Action.UNDRAIN]
    assert ladder.phase("w") == "healthy"


def test_ladder_forces_kill_only_after_graceful_stop_fails():
    ladder = Ladder(Policy(drain_wait_s=0))
    taken = drive(ladder, 0, 500, results={Action.STOP: False})
    assert taken == [Action.DRAIN, Action.STOP, Action.KILL, Action.RESTART, Action.UNDRAIN]


def test_ladder_undrains_a_worker_that_recovered_while_draining():
    ladder = Ladder(Policy(drain_wait_s=30))
    assert drive(ladder, 0, 200) == [Action.DRAIN]
    assert drive(ladder, 10, 0) == [Action.UNDRAIN]          # progress resumed before any stop
    assert ladder.phase("w") == "healthy"


def test_ladder_limits_restarts_per_hour_then_abandons_and_alerts_once():
    ladder = Ladder(Policy(drain_wait_s=0, max_restarts_per_hour=2))
    now = 0.0
    for _ in range(2):
        assert drive(ladder, now, 500)[-1] is Action.UNDRAIN
        now += 100
    assert drive(ladder, now, 500) == [Action.DRAIN, Action.ALERT]
    assert ladder.phase("w") == "abandoned"
    assert drive(ladder, now + 10, 500) == []                # stays out of rotation, no repeat alerts
    ladder.reset("w")
    assert drive(ladder, now + 4000, 500)[0] is Action.DRAIN  # old restarts aged out, human reset


def test_failed_restart_or_kill_abandons_the_worker():
    ladder = Ladder(Policy(drain_wait_s=0))
    drive(ladder, 0, 500, results={Action.STOP: False, Action.KILL: False})
    assert ladder.phase("w") == "abandoned"


# ------------------------------------------------------------------------------------------------ executor
class FakeGateway:
    def __init__(self, stalled):
        self.stalled_map, self.calls, self.ready_now = stalled, [], True

    fresh_after_restart = False
    running: dict = {}
    progress: dict = {}

    def slot(self, w, action):
        self.calls.append(("slot-" + action, w))
        return {"status": "saved" if action == "save" else "restored", "tokens": 1234, "seconds": 0.2}

    def stalled(self):
        if self.fresh_after_restart:
            self.stalled_map = {w: 0.0 for w in self.stalled_map}
        return dict(self.stalled_map)
    def drain(self, w): self.calls.append(("drain", w)); return True
    def undrain(self, w): self.calls.append(("undrain", w)); self.stalled_map[w] = 0.0; return True
    def ready(self, w): return self.ready_now


class FakeSystemd:
    def __init__(self, stop_ok=True, gw=None): self.calls, self.stop_ok, self.gw = [], stop_ok, gw
    def stop(self, u): self.calls.append(("stop", u)); return self.stop_ok
    def kill(self, u): self.calls.append(("kill", u)); return True
    def restart(self, u):
        self.calls.append(("restart", u))
        if self.gw is not None:                       # the engine comes back: later readings are fresh and idle
            self.gw.fresh_after_restart = True
        return True


def test_parse_stalled_reads_the_gateway_series_by_worker():
    from scripts.worker_watchdog import parse_stalled
    text = ('# TYPE aihost_engine_stalled_seconds gauge\n'
            'aihost_engine_stalled_seconds{worker_id="w1",pool="lead",engine="llama.cpp"} 150\n'
            'aihost_engine_stalled_seconds{worker_id="w2",pool="deep",engine="llama.cpp"} 0\n'
            'aihost_engine_requests_running{worker_id="w1",pool="lead",engine="llama.cpp"} 1\n')
    assert parse_stalled(text) == {"w1": 150.0, "w2": 0.0}


def test_dry_run_logs_only_the_next_rung_and_touches_nothing():
    from scripts.worker_watchdog import run_once
    gw, sd, log = FakeGateway({"w1": 500}), FakeSystemd(), []
    recs = run_once(gw, sd, Ladder(Policy()), {"w1": "u1"}, 0.0, apply=False, evidence=log.append, verify_started={})
    assert [r["action"] for r in recs] == ["drain"] and recs[0]["applied"] is False
    assert gw.calls == [] and sd.calls == []


def test_apply_walks_the_ladder_in_order_and_records_every_rung():
    from scripts.worker_watchdog import run_once
    gw, log = FakeGateway({"w1": 500}), []
    sd = FakeSystemd(gw=gw)
    ladder, verify = Ladder(Policy(drain_wait_s=0)), {}
    run_once(gw, sd, ladder, {"w1": "u1"}, 0.0, apply=True, evidence=log.append, verify_started=verify)
    assert [r["action"] for r in log] == ["drain", "stop", "restart"]        # not readmitted in the same pass: the reading is stale
    assert ladder.phase("w1") == "verifying" and ("undrain", "w1") not in gw.calls
    run_once(gw, sd, ladder, {"w1": "u1"}, 5.0, apply=True, evidence=log.append, verify_started=verify)   # next poll: fresh idle reading
    assert [r["action"] for r in log] == ["drain", "stop", "restart", "undrain"]
    assert gw.calls == [("drain", "w1"), ("undrain", "w1")] and sd.calls == [("stop", "u1"), ("restart", "u1")]
    assert ladder.phase("w1") == "healthy" and all(r["ok"] for r in log)


def test_apply_forces_a_kill_when_the_graceful_stop_fails_and_never_touches_other_workers():
    from scripts.worker_watchdog import run_once
    gw, sd, log = FakeGateway({"w1": 500, "w2": 0}), FakeSystemd(stop_ok=False), []
    run_once(gw, sd, Ladder(Policy(drain_wait_s=0)), {"w1": "u1", "w2": "u2"}, 0.0, apply=True, evidence=log.append, verify_started={})
    assert [c[0] for c in sd.calls] == ["stop", "kill", "restart"] and all(c[1] == "u1" for c in sd.calls)


def test_a_worker_that_never_becomes_ready_is_abandoned_not_readmitted():
    from scripts.worker_watchdog import READY_WAIT_S, run_once
    gw, sd, log = FakeGateway({"w1": 500}), FakeSystemd(), []
    gw.ready_now = False
    ladder, verify = Ladder(Policy(drain_wait_s=0)), {}
    run_once(gw, sd, ladder, {"w1": "u1"}, 0.0, apply=True, evidence=log.append, verify_started=verify)
    assert ladder.phase("w1") == "verifying" and ("undrain", "w1") not in gw.calls
    run_once(gw, sd, ladder, {"w1": "u1"}, READY_WAIT_S + 1, apply=True, evidence=log.append, verify_started=verify)
    assert ladder.phase("w1") == "abandoned" and log[-1]["action"] == "abandon"


def test_systemd_uses_the_short_stop_timeout_only_for_the_graceful_stop(monkeypatch):
    import subprocess
    from scripts.worker_watchdog import Systemd
    seen = []

    def fake_run(argv, **kw):
        seen.append((argv[-2], kw["timeout"]))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    sd = Systemd("h", timeout=90, stop_timeout=5)
    sd.stop("u"); sd.kill("u"); sd.restart("u")
    assert seen == [("stop", 5), ("-s", 90), ("restart", 90)] or [t for _, t in seen] == [5, 90, 90]


def test_a_timed_out_stop_is_a_failed_stop(monkeypatch):
    import subprocess
    from scripts.worker_watchdog import Systemd

    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(subprocess, "run", boom)
    assert Systemd("h", stop_timeout=1).stop("u") is False


def _render_unit(apply, units=None):
    import jinja2
    from pathlib import Path
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    env.filters["bool"] = lambda x: x in (True, "true", "True")
    tpl = env.from_string((Path(__file__).parents[1] / "roles/reconcile_controller/templates/aihost-worker-watchdog.service.j2").read_text())
    return tpl.render(reconcile_controller_watchdog_apply=apply, reconcile_controller_snapshot_ref="a" * 40,
                      reconcile_controller_watchdog_token_file="/h/t", reconcile_controller_snapshot_dir="/h/snap",
                      reconcile_controller_watchdog_base="https://gw:8443", reconcile_controller_watchdog_ca="/h/ca",
                      reconcile_controller_watchdog_host="host", reconcile_controller_watchdog_stuck_after=120,
                      reconcile_controller_watchdog_max_restarts_per_hour=3, reconcile_controller_evidence_dir="/h/ev",
                      reconcile_controller_watchdog_slot_save_interval=300,
                      reconcile_controller_watchdog_units=units or {"w1": "u1.service", "w2": "u2.service"})


def test_scheduled_unit_is_dry_run_by_default_and_needs_the_operators_token_file():
    unit = _render_unit(False)
    assert "ConditionPathExists=/h/t" in unit and "--apply" not in unit and "dry-run" in unit
    assert "--unit w1=u1.service" in unit and "--unit w2=u2.service" in unit and "--max-restarts-per-hour 3" in unit
    assert "--slot-save-interval 300" in unit


def test_scheduled_unit_acts_only_when_apply_is_switched_on_and_every_continuation_line_is_intact():
    unit = _render_unit(True)
    assert unit.count("--apply") == 1 and "APPLY" in unit.splitlines()[1]
    exec_block = unit.split("ExecStart=")[1].split("\nRestart=")[0]
    assert "\n\n" not in exec_block                      # a blank line would end the systemd line continuation
    assert exec_block.rstrip().endswith("--apply")


def test_idle_workers_are_saved_on_the_interval_and_busy_stalled_or_dry_run_workers_are_not():
    from scripts.worker_watchdog import run_once
    gw, log, saved, prog = FakeGateway({"w1": 0.0, "w2": 0.0, "w3": 200.0}), [], {}, {}
    gw.running = {"w1": 0.0, "w2": 1.0, "w3": 1.0}                         # w1 idle, w2 serving, w3 stalled
    gw.progress = {"w1": 500.0, "w2": 900.0, "w3": 900.0}
    units = {"w1": "u1", "w2": "u2", "w3": "u3"}
    ladder = Ladder(Policy(stuck_after_s=10_000))                           # keep the ladder out of this test
    run_once(gw, FakeSystemd(), ladder, units, 1000.0, apply=True, evidence=log.append, verify_started={}, slot_saved=saved, slot_interval=300, slot_progress=prog)
    assert [r["action"] for r in log] == ["slot_save"] and log[0]["worker"] == "w1" and log[0]["tokens"] == 1234
    log.clear(); gw.calls.clear()
    run_once(gw, FakeSystemd(), ladder, units, 1100.0, apply=True, evidence=log.append, verify_started={}, slot_saved=saved, slot_interval=300)
    assert log == []                                                         # interval not elapsed
    run_once(gw, FakeSystemd(), ladder, units, 1400.0, apply=True, evidence=log.append, verify_started={}, slot_saved=saved, slot_interval=300,
             slot_progress=prog)
    assert log == []                                                         # interval elapsed but w1 completed nothing new: no rewrite of an unchanged state
    gw.progress["w1"] = 650.0                                                # w1 finished more work
    run_once(gw, FakeSystemd(), ladder, units, 1800.0, apply=True, evidence=log.append, verify_started={}, slot_saved=saved, slot_interval=300,
             slot_progress=prog)
    assert [r["worker"] for r in log] == ["w1"]                              # only the changed, idle worker is saved
    log.clear(); gw.calls.clear()
    run_once(gw, FakeSystemd(), ladder, units, 9999.0, apply=False, evidence=log.append, verify_started={}, slot_saved=saved, slot_interval=300)
    assert all(c[0] != "slot-save" for c in gw.calls)                        # dry run never saves
    run_once(gw, FakeSystemd(), ladder, units, 99999.0, apply=True, evidence=log.append, verify_started={}, slot_saved=saved, slot_interval=0)
    assert all(c[0] != "slot-save" for c in gw.calls)                        # interval 0 = feature off


def test_a_restarted_worker_gets_its_saved_state_restored_before_it_is_readmitted():
    from scripts.worker_watchdog import run_once
    gw, log = FakeGateway({"w1": 500}), []
    sd = FakeSystemd(gw=gw)
    ladder, verify, saved = Ladder(Policy(drain_wait_s=0)), {}, {}
    run_once(gw, sd, ladder, {"w1": "u1"}, 0.0, apply=True, evidence=log.append, verify_started=verify, slot_saved=saved, slot_interval=300)
    assert [r["action"] for r in log] == ["drain", "stop", "restart"]       # not ready yet: nothing restored, not readmitted
    run_once(gw, sd, ladder, {"w1": "u1"}, 5.0, apply=True, evidence=log.append, verify_started=verify, slot_saved=saved, slot_interval=300)
    order = [c[0] for c in gw.calls]
    assert order.index("slot-restore") < order.index("undrain")             # restore first, then readmit
    assert [r["action"] for r in log][-2:] == ["slot_restore", "undrain"] and log[-2]["tokens"] == 1234


def test_parse_progress_sums_prompt_and_generation_tokens_per_worker():
    from scripts.worker_watchdog import parse_progress
    text = ('aihost_engine_prompt_tokens_total{worker_id="w1",pool="lead",engine="llama.cpp"} 1000\n'
            'aihost_engine_generation_tokens_total{worker_id="w1",pool="lead",engine="llama.cpp"} 250\n'
            'aihost_engine_prompt_tokens_cached_total{worker_id="w1",pool="lead",engine="llama.cpp"} 9999\n'
            'aihost_engine_prompt_tokens_total{worker_id="w2",pool="deep",engine="llama.cpp"} 7\n')
    assert parse_progress(text) == {"w1": 1250.0, "w2": 7.0}


def test_dual_gpu_watchdog(tmp_path, monkeypatch):
    from pathlib import Path
    from unittest.mock import Mock
    from jinja2 import Template
    from roles.hrx_loom.files import loom_watchdog as wd

    role = Path("roles/dual_gpu_watchdog")
    timer = Template((role / "templates/watchdog.timer.j2").read_text()).render()
    assert "OnUnitActiveSec=30s" in timer
    service = Template((role / "templates/watchdog.service.j2").read_text()).render()
    assert "Type=oneshot" in service and "--dual-gpu" in service
    limits = (role / "files/limits.conf").read_text()
    assert "StartLimitBurst=3" in limits and "StartLimitIntervalSec=600" in limits
    monkeypatch.setattr(wd, "invocation", lambda unit: "active-id")
    for (unit, worker), fault in zip(wd.DUAL_GPU.items(), (b"CL_OUT_OF_RESOURCES", b"ZE_RESULT_ERROR_DEVICE_LOST"), strict=True):
        run = Mock(return_value=Mock(returncode=0, stdout=fault))
        monkeypatch.setattr(wd.subprocess, "run", run)
        for _ in range(4):
            wd.check(unit, worker, history=tmp_path / unit, faults=wd.SYCL_FAULTS)
        assert sum(c.args[0][-2:] == ["try-restart", unit] for c in run.call_args_list) == 3
        assert wd.failed({"healthy": False, "consecutive_failures": 5})
        assert not wd.failed({"healthy": False, "consecutive_failures": 4})


def tracked_runtime(tmp_path):
    from orchestrator_runtime import CapabilityRegistry, EvidenceStore, InMemoryAdapter, OrchestratorRuntime
    from tests.test_orchestrator_runtime import worker

    return OrchestratorRuntime(CapabilityRegistry([worker("w")]), {"w": InMemoryAdapter("ok")},
                               EvidenceStore(tmp_path / "events.jsonl"))


def tracked_request(text):
    return {"request_id": "shared", "model": "engineering/w", "messages": [{"role": "user", "content": text}]}


@pytest.mark.parametrize("queued", [True, False])
def test_duplicate_ids_remain_independently_cancellable(tmp_path, monkeypatch, queued):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    runtime = tracked_runtime(tmp_path)
    if queued:
        runtime.admission.set_slots("w", 1)
        runtime.admission.max_wait_seconds = 0.1
    started, resume, cancel = Event(), Event(), Event()

    def complete(request, timeout, **kwargs):
        if request["messages"][-1]["content"] == "slow":
            started.set()
            assert resume.wait(5)
        return {"content": "ok"}

    monkeypatch.setattr(runtime.adapters["w"], "complete", complete)
    with ThreadPoolExecutor(1) as executor:
        slow = executor.submit(runtime.complete, tracked_request("slow"), cancel=cancel)
        try:
            assert started.wait(2)
            fast = runtime.complete(tracked_request("fast"))
            assert fast["request_id"] == "shared"
            if queued:
                assert fast["failure_class"] == "capacity_exhausted"
            else:
                assert fast["status"] == "ok"
            assert runtime.inflight_count() == 1
            runtime.begin_shutdown()
            assert not runtime.wait_idle(0)
            assert cancel.is_set()
        finally:
            resume.set()
        slow.result(timeout=2)
    assert runtime.inflight_count() == 0


def test_shutdown_during_planning_prevents_dispatch(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    runtime = tracked_runtime(tmp_path)
    plan = runtime._plan
    started, resume = Event(), Event()

    def delayed(*args, **kwargs):
        started.set()
        assert resume.wait(5)
        return plan(*args, **kwargs)

    monkeypatch.setattr(runtime, "_plan", delayed)
    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(runtime.complete, tracked_request("planning"))
        try:
            assert started.wait(2)
            runtime.begin_shutdown()
            assert not runtime.wait_idle(0)
        finally:
            resume.set()
        result = future.result(timeout=2)
        assert (runtime.adapters["w"].calls, result.get("http_status")) == (0, 503)
    assert runtime.inflight_count() == 0


def test_selection_evidence_failure_releases_capacity(tmp_path, monkeypatch):
    runtime = tracked_runtime(tmp_path)
    runtime.admission.set_slots("w", 4)
    runtime.admission.acquire(runtime.admission.new_ticket("lead"), lambda: ["w"])
    runtime.admission.release("w", ok=False)
    append = runtime.evidence.append

    def fail_selection(event, **kwargs):
        if event == "worker_selected":
            raise OSError("selection evidence unavailable")
        return append(event, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(runtime.evidence, "append", fail_selection)
        for _ in range(runtime.admission.aimd_increase_after):
            with pytest.raises(OSError, match="selection evidence"):
                runtime.complete(tracked_request("fail"))
            assert (runtime.admission.inflight("w"), runtime.inflight_count()) == (0, 0)
            assert runtime.admission.limit("w") == 2
    assert not runtime.adapters["w"].calls
    assert runtime.admission.inflight("w") == runtime.inflight_count() == 0
    assert runtime.admission.limit("w") == 2
    assert_dispatch_counts(runtime, 0)
    assert runtime.complete(tracked_request("retry"))["status"] == "ok"
    assert_dispatch_counts(runtime, 1)


def assert_dispatch_counts(runtime, expected):
    metrics = runtime.metrics
    assert metrics.inference_dispatches_total.get(worker_id="w", model="engineering/w") == expected
    assert metrics.scheduler_dispatch_decisions_total.get(worker_id="w", decision="dispatched") == expected


def test_shutdown_after_selection_does_not_count_dispatch(tmp_path, monkeypatch):
    runtime = tracked_runtime(tmp_path)
    append = runtime.evidence.append

    def stop_after_selection(event, **kwargs):
        result = append(event, **kwargs)
        if event == "worker_selected":
            runtime.begin_shutdown()
        return result

    monkeypatch.setattr(runtime.evidence, "append", stop_after_selection)
    result = runtime.complete(tracked_request("shutdown"))
    assert (runtime.adapters["w"].calls, result.get("http_status")) == (0, 503)
    assert runtime.admission.inflight("w") == runtime.inflight_count() == 0
    assert_dispatch_counts(runtime, 0)


def test_fleet_publisher_installs_on_fresh_controller(tmp_path):
    import os
    import shlex
    import shutil
    from pathlib import Path
    import subprocess
    import sys

    import yaml

    root = Path(__file__).resolve().parents[1]
    play = yaml.safe_load((root / "playbooks/vllm-top-fleet.yml").read_text())[0]
    # Exercise only the controller's filesystem tasks, without contacting a service manager.
    tasks = play["tasks"]
    play["tasks"] = tasks[:next(i for i, task in enumerate(tasks) if "ansible.builtin.systemd_service" in task)]
    assert all("ansible.builtin.file" in task or "ansible.builtin.copy" in task
               or "ansible.builtin.stat" in task or "ansible.builtin.template" in task for task in play["tasks"])
    play["vars"]["ansible_python_interpreter"] = sys.executable
    fixture = tmp_path / "playbooks/install.yml"
    fixture.parent.mkdir()
    fixture.write_text(yaml.safe_dump([play]))
    binary = tmp_path / "vllm-top/target/release/vllm-top"
    binary.parent.mkdir(parents=True)
    binary.write_text("fixture binary")
    for host in ("ai-5820-01", "ai-ms-s1-max-01"):
        cert = tmp_path / "evidence" / host / "gateway-ca.crt"
        cert.parent.mkdir(parents=True)
        cert.write_text(f"fixture CA for {host}")

    home = tmp_path / "controller home"
    home.mkdir()
    units = home / ".config/systemd/user"
    assert not units.exists()
    env = dict(os.environ, HOME=str(home), ANSIBLE_NOCOLOR="1", ANSIBLE_CACHE_PLUGIN="memory",
               ANSIBLE_BECOME="false")
    cmd = [str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(fixture)]
    for attempt in range(2):
        run = subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=40)
        assert run.returncode == 0, run.stdout + run.stderr
        base = home / ".local/lib/aihost-vllm-top"
        installed = base / "vllm-top"
        assert base.stat().st_mode & 0o777 == 0o700
        assert installed.read_bytes() == binary.read_bytes()
        assert installed.stat().st_mode & 0o777 == 0o700
        for host in ("ai-5820-01", "ai-ms-s1-max-01"):
            pin = base / f"{host}.crt"
            assert pin.read_text() == f"fixture CA for {host}"
            assert pin.stat().st_mode & 0o777 == 0o600
        unit = units / "vllm-top-publisher.service"
        if not attempt and shutil.which("systemd-analyze"):
            subprocess.run(["systemd-analyze", "verify", str(unit)], check=True, timeout=15, env=env)
        command = next(line.removeprefix("ExecStart=") for line in unit.read_text().splitlines()
                       if line.startswith("ExecStart="))
        assert shlex.split(command) == [
            str(installed), "--cluster", "--publish", "--config", str(base / "fleet.toml"),
            "--ca-cert", str(base / "{host}.crt"),
        ]
        assert unit.stat().st_mode & 0o777 == 0o644
        if not attempt:
            assert units.stat().st_mode & 0o777 == 0o700
            units.chmod(0o750)
            (units / "unrelated.service").write_text("keep")
        else:
            assert "changed=0" in run.stdout
            assert units.stat().st_mode & 0o777 == 0o750
            assert (units / "unrelated.service").read_text() == "keep"


@pytest.fixture
def watchdog_cli(tmp_path, monkeypatch):
    from scripts import worker_watchdog as watchdog

    token = tmp_path / "token"
    token.write_text("fixture")
    monkeypatch.setattr(watchdog, "Gateway", lambda *args: object())
    monkeypatch.setattr(watchdog.sys, "argv", [
        "worker_watchdog", "--base", "https://example.invalid", "--ca", "unused",
        "--token-file", str(token), "--host", "unused", "--unit", "w=fixture.service",
        "--interval", "7",
    ])
    return watchdog


@pytest.mark.parametrize("failed", [True, False])
def test_once_exit_reflects_cycle_completion(watchdog_cli, monkeypatch, capsys, failed):
    from unittest.mock import Mock

    watchdog_cli.sys.argv.append("--once")
    cycle = Mock(side_effect=OSError("private details") if failed else None)
    monkeypatch.setattr(watchdog_cli, "run_once", cycle)
    monkeypatch.setattr(watchdog_cli.time, "sleep", lambda _: pytest.fail("unexpected retry"))
    assert watchdog_cli.main() == (1 if failed else 0)
    cycle.assert_called_once()
    assert capsys.readouterr().out == ('{"error": "OSError"}\n' if failed else "")


def test_continuous_watchdog_retries_after_cycle_error(watchdog_cli, monkeypatch):
    from unittest.mock import Mock

    cycle = Mock(side_effect=[OSError(), KeyboardInterrupt()])
    sleep = Mock(side_effect=[None, KeyboardInterrupt()])
    monkeypatch.setattr(watchdog_cli, "run_once", cycle)
    monkeypatch.setattr(watchdog_cli.time, "sleep", sleep)
    with pytest.raises(KeyboardInterrupt):
        watchdog_cli.main()
    sleep.assert_called_once_with(7)
    assert cycle.call_count == 2


def test_watchdog_units_match_active_local_inventory():
    from pathlib import Path
    import yaml

    root = Path(__file__).parents[1]
    host = yaml.safe_load((root / "inventory/production/host_vars/ai-5820-01.yml").read_text())
    defaults = yaml.safe_load((root / "roles/reconcile_controller/defaults/main.yml").read_text())
    units = defaults["reconcile_controller_watchdog_units"]
    local = {w["worker_id"]: w for w in host["orchestrator_gateway_workers"]
             if w.get("state") != "stopped" and w["endpoint"].startswith("http://127.0.0.1:")}
    expected = {w["worker_id"]: w["service_name"] for w in host["llama_cpp_container_workers"].values()}
    expected.update({key: host["strata_worker_service_name"] for key, w in local.items() if w["engine"] == "strata"})
    assert units.keys() == local.keys()
    assert units == expected
    rendered = _render_unit(defaults["reconcile_controller_watchdog_apply"], units)
    for key, unit in expected.items():
        assert f"--unit {key}={unit}" in rendered


@pytest.mark.parametrize("value,ready", [(None, False), (None, True), (0, False), (1, True)])
def test_draining_requires_fresh_idle_and_ready(value, ready):
    from scripts.worker_watchdog import run_once
    gw, sd, ladder = FakeGateway({"w": 200}), FakeSystemd(), Ladder()

    def tick(now):
        run_once(gw, sd, ladder, {"w": "unit"}, now, apply=True, evidence=lambda _: None, verify_started={})

    tick(0)
    gw.stalled_map = {} if value is None else {"w": value}
    gw.ready_now = ready
    tick(60)
    assert ladder.phase("w") == "draining" and gw.calls == [("drain", "w")]
    assert not sd.calls
    gw.stalled_map, gw.ready_now = {"w": 0}, True
    tick(61)
    assert gw.calls[-1] == ("undrain", "w")


def test_restart_limit_retries_failed_drain_before_single_alert(monkeypatch):
    from scripts.worker_watchdog import run_once
    gw, sd = FakeGateway({"w": 500}), FakeSystemd()
    ladder = Ladder(Policy(max_restarts_per_hour=0, drain_wait_s=0))
    log = []
    monkeypatch.setattr(gw, "drain", lambda worker: False)
    for now in range(3):
        if now == 1:
            monkeypatch.setattr(gw, "drain", lambda worker: True)
        run_once(gw, sd, ladder, {"w": "unit"}, now, apply=True, evidence=log.append, verify_started={})
    assert [(r["action"], r["ok"]) for r in log] == [("drain", False), ("drain", True), ("alert", True)]
    assert not sd.calls and ladder.phase("w") == "abandoned"


@pytest.mark.parametrize("partial", [
    {"generation_tokens_total": 10},
    {"requests_running": 1},
    {"requests_running": -1},
    {"requests_running": 1, "generation_tokens_total": float("nan")},
])
def test_partial_engine_readings_cannot_readmit_drained_worker(partial, monkeypatch):
    from orchestrator_runtime import CapabilityRegistry, MetricsRegistry
    from orchestrator_runtime.health import HealthManager
    from scripts.worker_watchdog import parse_stalled, run_once

    metrics = MetricsRegistry()
    health = HealthManager(CapabilityRegistry([]), metrics=metrics)
    gw, sd, ladder = FakeGateway({"w": 200}), FakeSystemd(), Ladder()
    worker = {"worker_id": "w"}

    def tick(now):
        run_once(gw, sd, ladder, {"w": "unit"}, now, apply=True, evidence=lambda _: None, verify_started={})

    tick(0)
    clock = iter([1.0, 61.0, 63.0])
    from types import SimpleNamespace
    monkeypatch.setattr("orchestrator_runtime.health.time", SimpleNamespace(monotonic=lambda: next(clock)))
    busy = {"requests_running": 1, "generation_tokens_total": 10}
    health._export_engine_metrics(worker, busy)
    health._export_engine_metrics(worker, partial)
    gw.stalled_map = parse_stalled(metrics.render_prometheus_text())
    tick(60)
    assert ladder.phase("w") == "draining"
    assert "w" not in gw.stalled_map and not sd.calls
    health._export_engine_metrics(worker, busy)
    gw.stalled_map = parse_stalled(metrics.render_prometheus_text())
    assert gw.stalled_map == {"w": 60.0}
    tick(61)
    assert ladder.phase("w") == "draining"
    health._export_engine_metrics(worker, {"requests_running": 0})
    gw.stalled_map = parse_stalled(metrics.render_prometheus_text())
    tick(63)
    assert gw.calls == [("drain", "w"), ("undrain", "w")]


def test_once_fails_when_cycle_cannot_append_evidence(watchdog_cli, monkeypatch, tmp_path, capsys):
    gateway = FakeGateway({"w": 500})
    monkeypatch.setattr(watchdog_cli, "Gateway", lambda *args: gateway)
    watchdog_cli.sys.argv.extend(["--once", "--evidence", str(tmp_path)])
    assert watchdog_cli.main() == 1
    assert capsys.readouterr().out == '{"error": "IsADirectoryError"}\n'
    assert gateway.calls == []


@pytest.mark.parametrize("change", ["drain", "unhealthy", "stable"])
def test_primary_replan_rechecks_drain(tmp_path, monkeypatch, change: str) -> None:
    from dataclasses import replace

    runtime = tracked_runtime(tmp_path)

    def change_worker(target, worker_id: str) -> None:
        if change == "drain":
            target.admission.drain(worker_id)
        elif change == "unhealthy":
            target.registry.update_health(worker_id, False)

    acquire = runtime.admission.acquire
    plan = runtime._plan
    replans = []

    def grant(*args, **kwargs):
        worker = acquire(*args, **kwargs)
        state = replace(runtime.capacity.state(worker), limits_version="changed")
        monkeypatch.setattr(runtime.capacity, "state", lambda key: state)

        def replan(*args, **kwargs):
            replans.append(worker)
            change_worker(runtime, worker)
            return plan(*args, **kwargs)

        monkeypatch.setattr(runtime, "_plan", replan)
        return worker

    monkeypatch.setattr(runtime.admission, "acquire", grant)
    result = runtime.complete(tracked_request("replan"))
    assert replans == ["w"]
    assert runtime.admission.inflight("w") == runtime.inflight_count() == 0
    assert runtime.adapters["w"].calls == int(change == "stable")
    assert_dispatch_counts(runtime, int(change == "stable"))
    if change != "stable":
        reference = tracked_runtime(tmp_path)
        change_worker(reference, "w")
        expected = reference.complete(tracked_request("already unavailable"))
        assert result["status"] == expected["status"]
        assert result["failure_class"] == expected["failure_class"]
    else:
        assert result["status"] == "ok"


@pytest.mark.parametrize("sample", [
    'worker_id="w"} 1e-999',
    'worker_id="w"} 0invalid', 'worker_id="w"} 0e', 'worker_id="w"} 1e999',
    'worker_id="w"} -1', 'other_worker_id="w"} 0',
    'worker_id="w"} 150\naihost_engine_stalled_seconds{worker_id="w"} 0',
    'worker_id="w"} NaN\naihost_engine_stalled_seconds{worker_id="w"} 0',
    'worker_id="x",worker_id="w"} 0',
])
def test_invalid_stall_sample_cannot_readmit_worker(sample):
    from scripts.worker_watchdog import parse_stalled, run_once

    gw, sd, ladder = FakeGateway({"w": 200}), FakeSystemd(), Ladder()
    kwargs = dict(apply=True, evidence=lambda _: None, verify_started={})
    run_once(gw, sd, ladder, {"w": "unit"}, 0, **kwargs)
    gw.ready_now = True
    gw.stalled_map = parse_stalled('aihost_engine_stalled_seconds{' + sample +
                                   '\naihost_engine_stalled_seconds{pool="deep",worker_id="good"} 1e2\n')
    run_once(gw, sd, ladder, {"w": "unit"}, 60, **kwargs)
    assert ladder.phase("w") == "draining" and gw.calls == [("drain", "w")]
    assert gw.stalled_map == {"good": 100.0}
    assert not sd.calls


def test_failed_drain_waits_for_next_pass_without_starving_other_workers(monkeypatch):
    from unittest.mock import Mock
    from scripts.worker_watchdog import run_once

    gw, sd, ladder = FakeGateway({"a": 500, "b": 500}), FakeSystemd(), Ladder()
    drain = Mock(return_value=False)
    monkeypatch.setattr(gw, "drain", drain)
    evidence = []
    for now in (0, 60):
        run_once(gw, sd, ladder, {"a": "first", "b": "second"}, now,
                 apply=True, evidence=evidence.append, verify_started={})
        assert [call.args[0] for call in drain.call_args_list] == ["a", "b"]
        assert [(row["worker"], row["action"], row["ok"]) for row in evidence] == [
            ("a", "drain", False), ("b", "drain", False)]
        assert not sd.calls
        drain.reset_mock()
        evidence.clear()


def test_watchdog_reload_after_all_dropins():
    from itertools import product
    from pathlib import Path

    import yaml
    from jinja2 import Environment, StrictUndefined

    tasks = yaml.safe_load(Path("roles/dual_gpu_watchdog/tasks/main.yml").read_text())
    services = [task["ansible.builtin.systemd_service"] for task in tasks
                if "ansible.builtin.systemd_service" in task]
    assert len(services) == 1
    timer, = services
    assert timer["name"] == "aihost-dual-gpu-watchdog.timer"
    assert timer["state"] == "started"
    assert tasks[-1]["ansible.builtin.systemd_service"] == timer
    results = [task["register"] for task in tasks if "register" in task]
    assert len(set(results)) == 3
    reload_template = Environment(undefined=StrictUndefined).from_string(timer["daemon_reload"])
    for changes in product((False, True), repeat=3):
        context = {key: {"changed": value} for key, value in zip(results, changes, strict=True)}
        assert reload_template.render(context) == str(any(changes))


def test_duplicate_ids_both_cancelled_before_either_returns(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Event

    runtime = tracked_runtime(tmp_path)
    runtime.admission.set_slots("w", 2)
    ready = Barrier(3, timeout=3)
    release = Event()
    cancellations = [Event(), Event()]

    def complete(request, timeout, **kwargs):
        ready.wait()
        assert release.wait(5)
        return {"content": "ok"}

    monkeypatch.setattr(runtime.adapters["w"], "complete", complete)
    with ThreadPoolExecutor(2) as executor:
        calls = [executor.submit(runtime.complete, tracked_request(str(i)), cancel=event)
                 for i, event in enumerate(cancellations)]
        try:
            ready.wait()
            runtime.begin_shutdown()
            assert not runtime.wait_idle(0)
            assert sorted(event.is_set() for event in cancellations) == [True, True]
            assert runtime.inflight_count() == runtime.admission.inflight("w") == 2
        finally:
            release.set()
        for call in calls:
            call.result(timeout=2)
    assert runtime.inflight_count() == runtime.admission.inflight("w") == 0


@pytest.mark.parametrize("change", [
    {"registered": False}, {"registered": 1}, {"capacity": "unknown"},
    {"capacity": {"concurrency_limit": False}}, {"capacity": {"concurrency_limit": 0}},
    {"blocked_reason": ""}, {"blocked_reason": "capacity_unknown"}, None,
])
def test_incomplete_admin_detail_keeps_worker_drained(monkeypatch, change):
    import json
    from scripts.worker_watchdog import Gateway, run_once

    gw, sd, ladder = FakeGateway({"w": 200}), FakeSystemd(), Ladder()
    detail = {"registered": True, "capacity": {"concurrency_limit": 1}, "blocked_reason": None}
    snapshot = dict(detail, **(change or {}))
    if change is None:
        del snapshot["blocked_reason"]
    monkeypatch.setattr(gw, "_call", lambda path: json.dumps({"workers": {"w": snapshot}}), raising=False)
    monkeypatch.setattr(gw, "ready", lambda worker: Gateway.ready(gw, worker))
    kwargs = dict(apply=True, evidence=lambda _: None, verify_started={})
    run_once(gw, sd, ladder, {"w": "unit"}, 0, **kwargs)
    gw.stalled_map = {"w": 0}
    run_once(gw, sd, ladder, {"w": "unit"}, 60, **kwargs)
    assert gw.calls == [("drain", "w")] and not sd.calls
    snapshot = detail
    run_once(gw, sd, ladder, {"w": "unit"}, 61, **kwargs)
    assert gw.calls[-1] == ("undrain", "w")


@pytest.mark.parametrize("failure", [TimeoutError("private details"), ValueError("private details")])
def test_drain_exception_preserves_peer_attempt_and_evidence(monkeypatch, failure):
    from unittest.mock import Mock
    from scripts.worker_watchdog import run_once

    gw, sd, ladder = FakeGateway({"a": 500, "b": 500}), FakeSystemd(), Ladder()
    drain = Mock(side_effect=[failure, True])
    monkeypatch.setattr(gw, "drain", drain)
    evidence = []
    with pytest.raises(type(failure)):
        run_once(gw, sd, ladder, {"a": "first", "b": "second"}, 0,
                 apply=True, evidence=evidence.append, verify_started={})
    assert [call.args[0] for call in drain.call_args_list] == ["a", "b"]
    assert [(r["worker"], r["action"], r["ok"]) for r in evidence] == [
        ("a", "drain", False), ("b", "drain", True)]
    assert "private details" not in repr(evidence)
    assert ladder.phase("a") == "healthy" and ladder.phase("b") == "draining"
    assert not sd.calls
