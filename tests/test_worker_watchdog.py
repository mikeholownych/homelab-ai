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
    assert drive(ladder, now, 500) == [Action.ALERT]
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


def _render_unit(apply):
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
                      reconcile_controller_watchdog_units={"w1": "u1.service", "w2": "u2.service"})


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
