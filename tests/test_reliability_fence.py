"""Offline deployment ownership, pin and ExecCondition contracts."""
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/reconcile_controller"
sys.path.insert(0, str(ROLE / "files"))
import deployment_fence as fence  # noqa: E402
import lease_condition  # noqa: E402

HOST = "ai-5820-01"
PIN = {"llama_cpp_container_digest": "sha256:" + "a" * 64}


@pytest.fixture
def state(tmp_path):
    return fence.Deployment(tmp_path / "run", tmp_path / "etc", HOST)


def test_single_writer_reclaims_after_expiration(state):
    owner = state.run("reserve", now=100, ttl=60)
    assert state.run("check", now=159) == "skip"
    for operation in ("scheduled", "reserve"):
        with pytest.raises(ValueError):
            state.run(operation, now=159)
    assert state.run("check", now=160) == "allow"
    assert not state.lease.exists()
    state.run("reserve", now=161)
    with pytest.raises(ValueError):
        state.run("manual", now=162, owner=owner, pins=PIN)


def test_scheduled_merges_override_and_promotion_is_compare_and_swap(state):
    owner = state.run("reserve", now=100, ttl=60)
    golden = {"strata_worker_cli_sha256": "b" * 64}
    state.golden.parent.mkdir()
    state.golden.write_text(json.dumps(golden))
    effective = state.run("manual", now=101, owner=owner, pins=PIN)
    assert effective == golden | PIN
    with pytest.raises(ValueError):
        state.run("promote", now=102, owner=owner, pins=PIN)
    assert json.loads(state.golden.read_text()) == golden
    assert state.run("scheduled", now=160) == effective
    with pytest.raises(ValueError):
        state.run("promote", now=161, owner=owner, pins=effective)
    owner = state.run("reserve", now=162)
    state.run("promote", now=163, owner=owner, pins=effective)
    assert json.loads(state.golden.read_text()) == effective
    assert not state.override.exists()
    assert state.run("scheduled", now=164) == effective


@pytest.mark.parametrize("pins", [
    {"ansible_connection": "local"}, {"llama_cpp_container_digest": "latest"},
    {"hrx_loom_card_revision": "a" * 40}, {"orchestrator_gateway_release_id": "fake"},
])
def test_forbidden_pins_do_not_create_candidates(state, pins):
    owner = state.run("reserve", now=1)
    with pytest.raises(ValueError):
        state.run("manual", now=2, owner=owner, pins=pins)
    assert not state.override.exists()


def test_condition_exit_codes_and_wiring(monkeypatch):
    for result, code in [("allow", 0), ("skip", 1), ("unknown", 255)]:
        monkeypatch.setattr(lease_condition, "probe", lambda host: result)
        assert lease_condition.condition(HOST) == code
    unit = (ROLE / "templates/aihost-reconcile.service.j2").read_text()
    assert "ExecCondition=" in unit and "lease_condition.py {{ target }}" in unit
    assert yaml.safe_load((ROOT / "playbooks/reconcile.yml").read_text())[0]["vars"]["deploy_mode"] == "scheduled"
    tasks = (ROOT / "tasks/reliability_fence.yml").read_text()
    assert tasks.index("reserve") < tasks.index("systemctl") < tasks.index("manual --owner")
    assert "ansible_check_mode" in tasks and "aihost-watchdog.service" in tasks
    promote = (ROOT / "tasks/reliability_promote.yml").read_text()
    assert "reliability_validation_passed" in promote and "ansible_run_tags" in promote


def test_owner_survives_a_second_import_with_skipped_registers():
    tasks = (ROOT / "tasks/reliability_fence.yml").read_text()
    promote = (ROOT / "tasks/reliability_promote.yml").read_text()
    assert "reliability_lease_owner:" in tasks
    assert "reliability_lease_owner" in promote
    assert "fence_reservation.stdout" not in promote


def test_partial_promotion_fails_before_reservation_and_requires_both_markers():
    tasks = (ROOT / "tasks/reliability_fence.yml").read_text()
    assert tasks.index("'promote' in ansible_run_tags") < tasks.index("reserve")
    assert "ansible_skip_tags | length == 0" in tasks
    promote = (ROOT / "tasks/reliability_promote.yml").read_text()
    assert "reliability_converged" in promote and "reliability_validation_passed" in promote
    site = yaml.safe_load((ROOT / "playbooks/site.yml").read_text())
    assert "when" not in site[-1]["tasks"][-1]
    assert "converge" in site[-1]["pre_tasks"][0]["tags"]


def test_imported_inference_play_rechecks_the_original_lease_and_candidate(state):
    owner = state.run("reserve", now=1, ttl=60)
    state.run("manual", now=2, owner=owner, pins=PIN)
    assert state.run("verify", now=3, owner=owner, pins=PIN) == PIN
    with pytest.raises(ValueError):
        state.run("verify", now=4, owner=owner, pins={})
    with pytest.raises(ValueError):
        state.run("verify", now=61, owner=owner, pins=PIN)
    assert "verify --owner" in (ROOT / "tasks/reliability_fence.yml").read_text()


def test_disabled_runtimes_cannot_be_promoted():
    for host, key in [(HOST, 'vllm_xpu_version'), ('ai-ms-s1-max-01', 'llama_cpp_hip_digest'),
                      ('ai-ms-s1-max-01', 'llama_cpp_vulkan_digest')]:
        assert key not in fence.SCHEMA[host]


@pytest.mark.parametrize("host", list(fence.SCHEMA))
def test_pins_require_matching_active_gateway_identity(host):
    from filter_plugins.worker_limits import pins_match_routes

    profile = yaml.safe_load((ROOT / f"inventory/production/host_vars/{host}.yml").read_text())
    loom = yaml.safe_load((ROOT / "roles/hrx_loom/defaults/main.yml").read_text())
    pins = {key: (loom | profile)[key] for key in fence.SCHEMA[host]}
    routes = profile["orchestrator_gateway_workers"]
    assert pins_match_routes(pins, routes)
    for key in pins:
        bogus = "z" * 40 if key == "vllm_top_console_commit" else "a" * 40
        assert not pins_match_routes({key: bogus}, routes)
    assert not pins_match_routes(pins, [dict(route, state="stopped") for route in routes])
    source = (ROOT / "tasks/reliability_fence.yml").read_text()
    assert source.index("pins_match_routes") < source.index("manual --owner")
    assert "reliability_effective_pins | pins_match_routes" in source


def test_retry_rotates_writer_and_preserves_candidate(state):
    owner = state.run("reserve", now=100, ttl=60, operator="a" * 64)
    state.run("manual", now=101, owner=owner, pins=PIN)
    before = state.lease.read_bytes()
    for operator in ("", "b" * 64):
        with pytest.raises(ValueError, match="in progress"):
            state.run("reserve", now=130, operator=operator, renew=True)
        assert state.lease.read_bytes() == before
    with pytest.raises(ValueError):
        state.run("reserve", now=130, operator="a" * 64)
    retry = state.run("reserve", now=130, ttl=120, operator="a" * 64, renew=True)
    assert retry != owner
    assert state.run("check", now=249) == "skip"
    with pytest.raises(ValueError):
        state.run("promote", now=150, owner=owner, pins=PIN)
    assert state.run("promote", now=150, owner=retry, pins=PIN) == PIN


def test_legacy_lease_requires_original_token(state):
    token = state.run("reserve", now=100, ttl=60)
    with pytest.raises(ValueError):
        state.run("reserve", now=101, operator="a" * 64, renew=True)
    assert state.run("reserve", now=102, owner=token) != token


def test_deploy_checks_condition_between_validation_and_promotion():
    deploy = (ROOT / "scripts/deploy-host.sh").read_text()
    assert "trap restore EXIT" in deploy and "flock -n" in deploy
    assert "fence,converge,validate,promote" in deploy
    assert "reliability_lease_renew=true" in deploy
    tasks = (ROOT / "tasks/reliability_promote.yml").read_text()
    assert tasks.index("reliability_validation_passed") < tasks.index("lease_condition.py") < tasks.index("promote --owner")
    assert "reconcile_probe.rc != 1" in tasks


@pytest.mark.parametrize("rc", [0, 2])
def test_deploy_restores_only_active_target_units(tmp_path, rc):
    import os
    import subprocess

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    wrapper = scripts / "deploy-host.sh"
    wrapper.write_bytes((ROOT / "scripts/deploy-host.sh").read_bytes())
    tools = tmp_path / ".venv/bin"
    tools.mkdir(parents=True)
    for name, body in {
        "git": "exit 0",
        "python": "echo '{}'",
        "ansible-playbook": f"echo play >> calls; exit {rc}",
        "systemctl": """
case "$*" in
    is-active*) exit 4 ;;
    *ExecStart*) echo ai-ms-s1-max-01 ;;
    *show*aihost-reconcile.timer) echo active ;;
    *show*) echo inactive ;;
    *) echo "$*" >> calls ;;
esac""",
    }.items():
        tool = tools / name
        tool.write_text("#!/bin/sh\n" + body + "\n")
        tool.chmod(0o700)
    result = subprocess.run(["bash", str(wrapper), HOST], timeout=10,
                            env=dict(os.environ, PATH=f"{tools}:/usr/bin:/bin"))
    assert result.returncode == rc
    assert (tmp_path / "calls").read_text().splitlines() == [
        "--user stop aihost-reconcile.timer", "play", *(["play"] if rc == 0 else []),
        "--user start aihost-reconcile.timer",
    ]


def test_original_owner_can_bind_retry_key_without_accepting_another_owner(state):
    original = state.run("reserve", now=100, ttl=60)
    key = "c" * 64
    state.run("reserve", now=110, owner=original, operator=key, ttl=120)
    assert state.run("check", now=200) == "skip"
    with pytest.raises(ValueError, match="in progress"):
        state.run("reserve", now=201, owner="different", operator=key, renew=True)
    state.run("reserve", now=202, operator=key, renew=True, ttl=120)
    assert state.run("check", now=321) == "skip"


def test_superseded_engine_only_tolerates_missing_unit():
    from jinja2 import Environment

    tasks = yaml.safe_load((ROOT / "roles/strata_worker/tasks/instance.yml").read_text())
    task = next(t for t in tasks if t["name"] == "Stop and disable the superseded engine")
    failed = Environment().compile_expression(task["failed_when"])
    unit = "aihost-llama-worker2.service"
    for message, expected in [
        (f"Could not find the requested service {unit}: host", False),
        ("Could not find the requested service other.service: host", True),
        ("Failed to stop unit: Access denied", True),
        ("", True),
    ]:
        assert failed(item=unit, **{task["register"]: {"failed": True, "msg": message}}) == expected
    assert not failed(item=unit, **{task["register"]: {"failed": False}})


def test_probe_keeps_the_module_result_without_the_removed_tree_option(monkeypatch):
    import subprocess

    seen = {}

    def fake_run(argv, **kwargs):
        seen["argv"] = list(argv)
        seen["env"] = kwargs.get("env") or {}
        Path(seen["env"]["AIHOST_HOST_RESULT"]).write_text(
            json.dumps({"stdout": json.dumps("allow"), "rc": 0})
        )
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(lease_condition.subprocess, "run", fake_run)
    assert lease_condition.probe(HOST) == "allow"
    assert "--tree" not in seen["argv"]
    assert seen["env"]["ANSIBLE_CALLBACKS_ENABLED"] == "host_result"
    assert seen["env"]["ANSIBLE_LOAD_CALLBACK_PLUGINS"] == "true"
    assert seen["env"]["ANSIBLE_SSH_ARGS"] == "-o ControlMaster=no -o ControlPersist=no"
    assert seen["env"]["ANSIBLE_CALLBACK_PLUGINS"].endswith("callback_plugins")
    assert (ROLE / "files" / "callback_plugins" / "host_result.py").is_file()


def test_host_result_callback_writes_the_module_payload(tmp_path):
    import os
    import subprocess

    dest = tmp_path / "result.json"
    env = os.environ.copy()
    env.update({
        "ANSIBLE_CALLBACK_PLUGINS": str(ROLE / "files" / "callback_plugins"),
        "ANSIBLE_CALLBACKS_ENABLED": "host_result",
        "ANSIBLE_LOAD_CALLBACK_PLUGINS": "true",
        "AIHOST_HOST_RESULT": str(dest),
        "ANSIBLE_DEPRECATION_WARNINGS": "false",
    })
    result = subprocess.run(
        [str(Path(sys.executable).with_name("ansible")), "localhost", "-i", "localhost,", "-c", "local",
         "-m", "ansible.builtin.command", "-a", "echo allow"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "tree has been deprecated" not in result.stderr
    payload = json.loads(dest.read_text())
    assert payload["stdout"].strip() == "allow"


def test_reconcile_lock_condition_skips_only_live_contention(tmp_path):
    import fcntl

    lock = tmp_path / "ansible-snapshot.lock"
    assert lease_condition.lock_condition(lock) == 0
    with lock.open("a") as writer:
        fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert lease_condition.lock_condition(lock) == 1
    assert lease_condition.lock_condition(lock) == 0
    link = tmp_path / "link"
    link.symlink_to(lock)
    assert lease_condition.lock_condition(link) == 255
    assert lease_condition.lock_condition(tmp_path) == 255
    unit = (ROLE / "templates/aihost-reconcile.service.j2").read_text()
    assert unit.index("lease_condition.py --lock {{ reconcile_controller_unit_lock_dir }}/ansible-snapshot.lock") < unit.index("ExecStartPre=")


def test_maximum_lease_survives_backward_clock(state):
    state.run("reserve", now=100, ttl=7200)
    assert state.run("check", now=99) == "skip"
    with pytest.raises(ValueError, match="in progress"):
        state.run("scheduled", now=99)
    assert state.run("check", now=7300) == "allow"


def test_live_clock_uses_elapsed_time(state, monkeypatch):
    monkeypatch.setattr(fence.time, "time", lambda: 100)
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 500)
    state.run("reserve", ttl=60)
    monkeypatch.setattr(fence.time, "time", lambda: 1000)
    assert state.run("check") == "skip"
    monkeypatch.setattr(fence.time, "time", lambda: 1)
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 560)
    assert state.run("check") == "allow"


@pytest.mark.parametrize("failed", ["override", "lease"])
@pytest.mark.parametrize("interrupted", [False, True])
def test_promotion_failure_preserves_retry(state, monkeypatch, failed, interrupted):
    owner = state.run("reserve", now=100)
    golden = {"strata_worker_cli_sha256": "b" * 64}
    fence.write(state.golden, golden)
    effective = state.run("manual", now=101, owner=owner, pins=PIN)
    unlink = Path.unlink
    error = KeyboardInterrupt if interrupted else OSError

    def fail(path, *args, **kwargs):
        if path == getattr(state, failed):
            raise error
        unlink(path, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "unlink", fail)
        with pytest.raises(error):
            state.run("promote", now=102, owner=owner, pins=effective)
    if interrupted:
        assert state.run("check", now=103) == "skip"
    assert fence.read(state.golden) == golden
    assert fence.read(state.override) == PIN
    assert state.run("promote", now=104, owner=owner, pins=effective) == effective
    assert not state.lease.exists() and not state.override.exists()


def test_failed_preflight_releases_only_current_reservation(state):
    original = state.run("reserve", now=100, operator="fixture")
    retry = state.run("reserve", now=101, operator="fixture", renew=True)
    with pytest.raises(ValueError):
        state.run("cancel", now=102, owner=original)
    state.run("cancel", now=103, owner=retry)
    assert fence.read(state.lease)["owner"] == original
    state.run("cancel", now=104, owner=original)
    assert state.run("check", now=105) == "allow"
    block = yaml.safe_load((ROOT / "tasks/reliability_fence.yml").read_text())[-1]["block"]
    preflight = next(task for task in block if "rescue" in task)
    assert "systemctl" in preflight["block"][0]["ansible.builtin.command"]["argv"]
    cancel, stop = preflight["rescue"]
    assert "cancel --owner {{ reliability_lease_owner | quote }}" in cancel["ansible.builtin.script"]["cmd"]
    assert cancel["no_log"] and "ansible.builtin.fail" in stop


def test_preflight_cancellation_cannot_release_staged_candidate(state):
    owner = state.run("reserve", now=100)
    state.run("manual", now=101, owner=owner, pins=PIN)
    with pytest.raises(ValueError, match="preflight"):
        state.run("cancel", now=102, owner=owner)
    assert state.run("check", now=103) == "skip"
    assert state.run("verify", now=104, owner=owner, pins=PIN) == PIN


def test_renewal_preserves_remaining_legacy_lease_on_boot_clock(state, monkeypatch):
    owner = state.run("reserve", now=100, ttl=7200)
    assert "boot_deadline" not in fence.read(state.lease)
    monkeypatch.setattr(fence.time, "time", lambda: 99)
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 500)
    renewed = state.run("reserve", owner=owner, ttl=60)
    state.run("manual", owner=renewed, pins=PIN)
    monkeypatch.setattr(fence.time, "time", lambda: 99999)
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 7700)
    assert state.run("check") == "skip"
    with pytest.raises(ValueError, match="in progress"):
        state.run("scheduled")
    monkeypatch.setattr(fence.time, "time", lambda: 1)
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 7701)
    assert state.run("check") == "allow"


def test_overlapping_preflight_cancellations_restore_staged_owner(state):
    owner = state.run("reserve", now=100, operator="fixture", ttl=60)
    state.run("manual", now=101, owner=owner, pins=PIN)
    original = fence.read(state.lease)
    first = state.run("reserve", now=102, operator="fixture", renew=True)
    second = state.run("reserve", now=103, operator="fixture", renew=True)
    with pytest.raises(ValueError, match="lease lost"):
        state.run("cancel", now=104, owner=first)
    state.run("cancel", now=105, owner=second)
    state.run("cancel", now=106, owner=first)
    assert fence.read(state.lease) == original
    assert state.run("verify", now=107, owner=owner, pins=PIN) == PIN
    with pytest.raises(ValueError, match="in progress"):
        state.run("scheduled", now=159)
    assert state.run("check", now=160) == "allow"


@pytest.mark.parametrize("failed", ["override", "lease"])
@pytest.mark.parametrize("golden", [None, {"strata_worker_cli_sha256": "b" * 64}])
def test_interrupted_promotion_recovers_after_runtime_loss(state, monkeypatch, failed, golden):
    import shutil

    if golden:
        fence.write(state.golden, golden)
    owner = state.run("reserve", now=100)
    effective = state.run("manual", now=101, owner=owner, pins=PIN)
    unlink = Path.unlink

    def interrupt(path, *args, **kwargs):
        if path == getattr(state, failed):
            raise KeyboardInterrupt
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "unlink", interrupt)
        with pytest.raises(KeyboardInterrupt):
            state.run("promote", now=102, owner=owner, pins=effective)
    shutil.rmtree(state.lease.parent)
    fresh = fence.Deployment(state.lease.parent, state.golden.parent, HOST)
    assert fresh.run("check", now=103) == "allow"
    assert not fresh.lease.exists()
    assert fresh.golden.exists() == bool(golden)
    assert fence.read(fresh.golden) == (golden or {})
    assert fence.read(fresh.override) == PIN
    assert fresh.run("scheduled", now=104) == effective
    retry = fresh.run("reserve", now=105)
    fresh.run("promote", now=106, owner=retry, pins=effective)
    shutil.rmtree(fresh.lease.parent)
    assert fresh.run("check", now=107) == "allow"
    assert fence.read(fresh.golden) == effective
    assert not fresh.override.exists()


def test_final_promotion_sync_failure_preserves_retry(state, monkeypatch):
    owner = state.run("reserve", now=100)
    state.run("manual", now=101, owner=owner, pins=PIN)
    sync = fence.sync_directory

    def fail_commit(directory):
        if not state.journal.exists() and not state.lease.exists():
            raise OSError("commit sync")
        sync(directory)

    with monkeypatch.context() as scoped:
        scoped.setattr(fence, "sync_directory", fail_commit)
        with pytest.raises(OSError, match="commit sync"):
            state.run("promote", now=102, owner=owner, pins=PIN)
    assert state.run("check", now=103) == "skip"
    assert not state.golden.exists() and fence.read(state.override) == PIN
    assert state.run("promote", now=104, owner=owner, pins=PIN) == PIN


def test_legacy_promotion_journal_still_recovers(state):
    owner = state.run("reserve", now=100)
    state.run("manual", now=101, owner=owner, pins=PIN)
    lease = fence.read(state.lease)
    fence.write(state.lease, {**lease, "promotion": {"golden": None, "override": PIN}})
    fence.write(state.golden, PIN)
    state.override.unlink()
    assert state.run("check", now=102) == "skip"
    assert fence.read(state.lease) == lease
    assert not state.golden.exists() and fence.read(state.override) == PIN


@pytest.mark.parametrize("wall", [1, 99999])
def test_cancelled_legacy_renewal_preserves_original_boot_deadline(state, monkeypatch, wall):
    owner = state.run("reserve", now=100, ttl=60)
    state.run("manual", now=101, owner=owner, pins=PIN)
    monkeypatch.setattr(fence.time, "time", lambda: 110)
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 500)
    retry = state.run("reserve", owner=owner, ttl=1800)
    monkeypatch.setattr(fence.time, "time", lambda: wall)
    state.run("cancel", owner=retry)
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 549)
    assert state.run("verify", owner=owner, pins=PIN) == PIN
    with pytest.raises(ValueError, match="in progress"):
        state.run("scheduled")
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 550)
    assert state.run("check") == "allow"


@pytest.mark.parametrize("invalid", [{}, {"expires": False}, {"boot_deadline": False},
                                     {"boot_deadline": float("inf")}, {"boot_deadline": -1}])
def test_invalid_lease_blocks_scheduled_writer(state, invalid):
    owner = state.run("reserve")
    receipt = fence.read(state.lease)
    assert receipt["owner"] == owner
    fence.write(state.lease, {**receipt, **invalid} if invalid else {})
    original = state.lease.read_bytes()
    for operation in ("check", "scheduled"):
        with pytest.raises(ValueError, match="Invalid deployment lease"):
            state.run(operation)
        assert state.lease.read_bytes() == original


@pytest.mark.parametrize("wall", [1, 99999])
def test_nested_legacy_renewal_restores_staged_deadline(state, monkeypatch, wall):
    owner = state.run("reserve", now=100, ttl=60)
    state.run("manual", now=101, owner=owner, pins=PIN)
    first = state.run("reserve", now=110, owner=owner, ttl=1800)
    # 036f8e35 attached elapsed time only to the new preflight.
    receipt = fence.read(state.lease)
    receipt["boot_deadline"] = 2300
    fence.write(state.lease, receipt)
    monkeypatch.setattr(fence.time, "time", lambda: 110)
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 500)
    second = state.run("reserve", owner=first, ttl=1800)
    monkeypatch.setattr(fence.time, "time", lambda: wall)
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 501)
    state.run("cancel", owner=second)
    state.run("cancel", owner=first)
    assert state.run("verify", owner=owner, pins=PIN) == PIN
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 549)
    assert state.run("check") == "skip"
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 550)
    assert state.run("check") == "allow"


def test_nested_expired_legacy_owner_is_not_revived(state, monkeypatch):
    owner = state.run("reserve", now=100, ttl=60)
    first = state.run("reserve", now=110, owner=owner, ttl=1800)
    monkeypatch.setattr(fence.time, "time", lambda: 200)
    monkeypatch.setattr(fence.time, "clock_gettime", lambda clock: 20)
    second = state.run("reserve", owner=first)
    monkeypatch.setattr(fence.time, "time", lambda: 1)
    state.run("cancel", owner=second)
    state.run("cancel", owner=first)
    assert state.run("check") == "allow"
