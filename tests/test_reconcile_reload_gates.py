"""Exercise reconciliation reload decisions without touching a system manager."""
from itertools import product
from pathlib import Path

import pytest
import yaml
from jinja2 import StrictUndefined
from jinja2.nativetypes import NativeEnvironment

ROOT = Path(__file__).resolve().parents[1]
ENV = NativeEnvironment(undefined=StrictUndefined)
ENV.filters["bool"] = bool


def tasks(role, section="tasks", file="main.yml"):
    return yaml.safe_load((ROOT / "roles" / role / section / file).read_text())


def walk_tasks(items):
    for item in items:
        yield item
        for section in ("block", "rescue", "always"):
            yield from walk_tasks(item.get(section, []))


def task(role, name, section="tasks", file="main.yml"):
    return next(t for t in walk_tasks(tasks(role, section, file)) if t["name"] == name)


CASES = [
    ("orchestrator_gateway", "Establish the activation recovery timer", "tasks", "main.yml", ["orchestrator_gateway_activation_units"]),
    ("inference_policy", "Establish inference policy before any worker starts", "tasks", "main.yml", ["inference_policy_unit"]),
    ("inference_policy", "Reload inference policy", "handlers", "main.yml", ["inference_policy_unit"]),
    ("orchestrator_gateway", "Establish persistent gateway state", "tasks", "main.yml", ["orchestrator_gateway_unit", "orchestrator_gateway_removed_dropins"]),
    ("orchestrator_gateway", "Reload gateway systemd unit", "handlers", "main.yml", ["orchestrator_gateway_unit", "orchestrator_gateway_removed_dropins"]),
    ("vllm_top_console", "Enable the console service", "tasks", "main.yml", ["vllm_top_console_unit"]),
    ("vllm_top_console", "Restart vllm-top console", "handlers", "main.yml", ["vllm_top_console_unit"]),
    ("monitoring", "Establish textfile metrics timer state", "tasks", "main.yml", ["monitoring_metrics_units"]),
    ("monitoring", "Manage evidence sync timer state", "tasks", "evidence_sync.yml", ["monitoring_evidence_sync_service_unit", "monitoring_evidence_sync_timer_unit"]),
]


@pytest.mark.parametrize("role,name,section,file,variables", CASES)
def test_reload_only_for_changed_units(role, name, section, file, variables):
    expression = task(role, name, section, file)["ansible.builtin.systemd_service"]["daemon_reload"]
    for flags in product([False, True], repeat=len(variables)):
        context = {v: {"changed": flag} for v, flag in zip(variables, flags)}
        assert ENV.from_string(expression).render(context) is any(flags)
    # Skipped template tasks have no changed field.
    assert ENV.from_string(expression).render({v: {"skipped": True} for v in variables}) is False


@pytest.mark.parametrize("role,name,variables", [
    ("inference_origin", "Reload systemd after removing workload originators", ["inference_origin_removed_units"]),
    ("llama_cpp_container", "Reload systemd after installing or retiring unit files", ["llama_cpp_container_units", "llama_cpp_container_removed_units"]),
])
def test_standalone_reload_skipped_without_unit_changes(role, name, variables):
    expression = "{{ " + task(role, name)["when"][-1] + " }}"
    for flags in product([False, True], repeat=len(variables)):
        context = {v: {"changed": flag} for v, flag in zip(variables, flags)}
        assert ENV.from_string(expression).render(context) is any(flags)
    assert ENV.from_string(expression).render({v: {"skipped": True} for v in variables}) is False


def test_workers_reload_once_before_start_sequence_and_keep_drain():
    main = tasks("llama_cpp_container")
    reload_index = next(i for i, t in enumerate(main) if t["name"] == "Reload systemd after installing or retiring unit files")
    start_index = next(i for i, t in enumerate(main) if t.get("ansible.builtin.include_tasks") == "start_worker.yml")
    assert reload_index < start_index
    start = tasks("llama_cpp_container", file="start_worker.yml")
    assert all("daemon_reload" not in t.get("ansible.builtin.systemd_service", {}) for t in start)
    names = [t["name"] for t in start]
    drain = next(i for i, n in enumerate(names) if n.startswith("Assert drain succeeded"))
    worker_start = next(i for i, n in enumerate(names) if n.startswith("Ensure the worker"))
    assert drain < worker_start


def test_inference_reconcile_allows_gateway_role_to_install_locked_dependencies():
    play = yaml.safe_load((ROOT / "playbooks/inference.yml").read_text())[0]
    pre_task_names = [item["name"] for item in play["pre_tasks"]]
    pre_tasks = play["pre_tasks"]
    gateway_tasks = tasks("orchestrator_gateway")
    dependency_task = next(item for item in gateway_tasks if item["name"] == "Install gateway ASGI dependencies into virtual environment")
    assert "Inspect the pinned gateway release virtualenv" not in pre_task_names
    assert "Refuse reconciliation that would install gateway dependencies" not in pre_task_names
    assert "ansible.builtin.pip" in dependency_task
    assert dependency_task["ansible.builtin.pip"]["requirements"] == "{{ orchestrator_gateway_requirements_path }}"
    assert dependency_task["ansible.builtin.pip"]["virtualenv"] == "{{ orchestrator_gateway_venv_dir }}"
    assert play["roles"]
    firewall_task = next(
        item for item in pre_tasks
        if item.get("name") == "Apply declared inference API firewall allowlist before gateway activation"
    )
    assert firewall_task["community.general.ufw"]["port"] == "{{ item.0.port }}"
    assert firewall_task["community.general.ufw"]["src"] == "{{ item.1 }}"
    assert firewall_task["loop"] == "{{ security_inference_api_port_cidrs | subelements('cidrs') }}"

def test_gateway_restart_reloads_only_inside_verified_r5_handoff():
    role = "orchestrator_gateway"
    handler = task(role, "Restart gateway service", "handlers")
    assert handler["ansible.builtin.include_tasks"] == "{{ role_path }}/tasks/restart.yml"
    assert handler["when"] == [
        "not ansible_check_mode",
        "orchestrator_gateway_previous_activation.results[0].content is defined",
    ]
    drain, persisted, ownership, idle, restart, restore, finish = tasks(role, file="restart.yml")
    assert drain["ansible.builtin.include_tasks"] == "../../../tasks/r5_drain.yml"
    assert drain["when"] == "not orchestrator_gateway_r5_prepared | default(false) | bool"
    assert drain["vars"]["r5_gateway"] is restore["vars"]["r5_gateway"] is True
    assert persisted["ansible.builtin.slurp"]["src"].endswith("/gateway-state.json")
    assert persisted["register"] == "orchestrator_gateway_r5_state"
    assert "(orchestrator_gateway_r5_state.content | b64decode | from_json).drained == r5_owned" in (
        ownership["ansible.builtin.assert"]["that"]
    )
    assert idle["ansible.builtin.uri"]["url"].endswith("/health")
    assert 0 < idle["ansible.builtin.uri"]["timeout"] <= 5
    assert 0 < idle["retries"] <= 2 and 0 < idle["delay"] <= 2
    for check in ("status == 200", "r5_idle(r5_targets, true)", "drain.since", "== r5_owned"):
        assert check in idle["until"]
    assert restart["ansible.builtin.systemd_service"] == {
        "name": "aihost-orchestrator-gateway.service", "daemon_reload": True, "state": "restarted",
    }
    assert 0 < restart["timeout"] <= 1450
    assert restore["ansible.builtin.include_tasks"] == "../../../tasks/r5_restore.yml"
    fresh, readmit = yaml.safe_load((ROOT / "tasks/r5_restore.yml").read_text())
    assert "r5_ready(r5_owned, r5_before)" in fresh["until"]
    assert "release_id == orchestrator_gateway_release_id" in fresh["until"]
    assert readmit["ansible.builtin.uri"]["url"].endswith("/undrain")
    assert readmit["loop"] == "{{ r5_targets }}"
    assert finish["ansible.builtin.set_fact"]["orchestrator_gateway_r5_prepared"] is False


def test_extra_unit_uses_fleet_snapshot_and_host_specific_fence():
    defaults = tasks("reconcile_controller", "defaults")
    extra = next(t for t in tasks("reconcile_controller") if t["name"].startswith("Install the reconciliation units of"))
    peer = "ai-ms-s1-max-01"
    values = dict(defaults, reconcile_controller_root="/controller", aihost_watchdog_hosts=["ai-5820-01", peer],
                  reconcile_controller_snapshot_ref="a" * 40)
    for key, value in extra["vars"].items():
        values[key] = ENV.from_string(value).render(**values, item=[peer]) if isinstance(value, str) else value
    values["reconcile_controller_snapshot_dir"] = ENV.from_string(defaults["reconcile_controller_snapshot_dir"]).render(**values)
    service = ROOT / "roles/reconcile_controller/templates/aihost-reconcile.service.j2"
    rendered = ENV.from_string(service.read_text()).render(**values)
    assert "WorkingDirectory=/controller/snapshot\n" in rendered
    assert f"lease_condition.py {peer}" in rendered and f"--target {peer}" in rendered


def test_gateway_venv_detects_real_lock_drift_only():
    import subprocess
    import sys
    from importlib.metadata import version

    gateway = tasks("orchestrator_gateway")
    permissions = next(t for t in gateway if t["name"].startswith("Set permissions on gateway virtual"))
    assert not permissions["ansible.builtin.file"].get("recurse")
    probe = next(t for t in gateway if t.get("register") == "orchestrator_gateway_lock_check")
    assert probe["check_mode"] is False and probe["changed_when"] is False
    command = probe["ansible.builtin.command"]
    assert "gateway-requirements.lock" in command["stdin"]
    for pin, expected in [(f"pytest=={version('pytest')}", 0), ("pytest==0", 3), ("absent-fixture==1", 3)]:
        result = subprocess.run([sys.executable, *command["argv"][1:]], timeout=5, text=True,
                                input=f"# lock\n{pin} --hash=sha256:{'0' * 64}\n")
        assert result.returncode == expected
    install = next(t for t in gateway if t.get("ansible.builtin.pip", {}).get("requirements"))
    assert "orchestrator_gateway_lock_check.rc" in str(install["when"])
    assert "--require-hashes" in install["ansible.builtin.pip"]["extra_args"]
    assert install["notify"] == "Restart gateway service"
