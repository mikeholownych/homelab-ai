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
    assert "ExecCondition=" in unit and "lease_condition.py {{ reconcile_controller_target }}" in unit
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
        assert not pins_match_routes({key: "a" * 40}, routes)
    assert not pins_match_routes(pins, [dict(route, state="stopped") for route in routes])
    source = (ROOT / "tasks/reliability_fence.yml").read_text()
    assert source.index("pins_match_routes") < source.index("manual --owner")
    assert "reliability_effective_pins | pins_match_routes" in source
