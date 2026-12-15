"""Offline contracts for effective worker limits and bounded convergence."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "roles"
GPU = (
    "hrx_loom",
    "strata_worker",
    "inference_service",
    "vllm_xpu",
    "llama_cpp_container",
    "llama_cpp_sycl",
    "llama_cpp_hip",
    "llama_cpp_vulkan",
)


@pytest.mark.parametrize("role", GPU)
def test_worker_limits(role):
    units = list((ROLES / role / "templates").glob("*.service.j2"))
    assert units
    for path in units:
        if "watchdog" in path.name:
            continue
        unit = path.read_text()
        for setting in (
            "TimeoutStopSec=15\n",
            "KillMode=mixed\n",
            "Restart=on-failure\n",
            "StartLimitBurst=",
            "MemoryMax=",
            "OOMScoreAdjust=",
        ):
            assert setting in unit, path
        for line in unit.splitlines():
            if "podman stop -t " in line:
                assert int(line.split(" -t ")[1].split()[0]) < 15


@pytest.mark.parametrize(
    "host,role",
    [("ai-5820-01", "llama_cpp_container"), ("ai-ms-s1-max-01", "hrx_loom")],
)
def test_invalid_capacity_is_rejected(host, role):
    from filter_plugins.worker_limits import valid_worker_limits

    data = yaml.safe_load(
        (ROOT / f"inventory/production/host_vars/{host}.yml").read_text()
    )
    values = {
        **yaml.safe_load((ROLES / role / "defaults/main.yml").read_text()),
        **data,
    }
    assert valid_worker_limits(host, values)
    assert "valid_worker_limits" in (ROLES / role / "tasks/main.yml").read_text()
    if role == "hrx_loom":
        assert not valid_worker_limits(host, dict(values, hrx_loom_device="cuda"))
        assert not valid_worker_limits(
            host, dict(values, hrx_loom_memory_bytes=60129542145)
        )
    else:
        worker = data["llama_cpp_container_workers"]["worker1"]
        for change in (
            {"gpu": 1},
            {"context": 131073},
            {"args": worker["args"] + ["-np", "4"]},
            {"env": {"ZE_AFFINITY_MASK": "1"}},
            {"args": worker["args"][:-1] + ["3"]},
        ):
            assert not valid_worker_limits(
                host,
                dict(
                    values,
                    llama_cpp_container_workers={"worker1": {**worker, **change}},
                ),
            )
    route = data["orchestrator_gateway_workers"][-1]
    for field in ("max_concurrency", "context_limit", "gpu_assignment"):
        saved = route[field]
        route[field] = 9999999
        assert not valid_worker_limits(host, values)
        route[field] = saved


def tasks(node):
    if isinstance(node, list):
        for child in node:
            yield from tasks(child)
    if isinstance(node, dict):
        yield node
        for key in ("tasks", "pre_tasks", "post_tasks", "block", "rescue", "always"):
            yield from tasks(node.get(key))


def test_bounded_operations():
    errors = []
    for pattern in ("roles/*/tasks/*.yml", "playbooks/**/*.yml", "tasks/*.yml"):
        for path in ROOT.glob(pattern):
            if "ansible.builtin." not in path.read_text():
                continue
            for task in tasks(yaml.safe_load(path.read_text())):
                for module in ("uri", "wait_for"):
                    args = task.get("ansible.builtin." + module)
                    if args and not (
                        "timeout" in args and {"retries", "delay"} <= task.keys()
                    ):
                        errors.append((path.name, task["name"]))
                if (
                    "ansible.builtin.get_url" in task
                    or "podman, pull" in str(task.get("ansible.builtin.command"))
                ) and not {"async", "poll"} <= task.keys():
                    errors.append((path.name, task["name"]))
    assert not errors, errors


def test_vllm_has_no_unbounded_child_retry():
    for name in ("vllm-xpu-runner.sh", "vllm-readiness-probe.sh"):
        content = (ROLES / "vllm_xpu/files" / name).read_text()
        assert not any(
            line.lstrip().startswith(("while ", "sleep "))
            for line in content.splitlines()
        )


def test_loom_has_only_one_recovery_owner():
    loom = (ROLES / "hrx_loom/tasks/main.yml").read_text()
    assert "Enable the Loom HTTP liveness watchdog timer" not in loom
    assert "Stop the legacy watchdog before controller-managed recovery" in loom
    assert not (ROLES / "hrx_loom/files/hrx-loom-watchdog.py").exists()


def test_limits_are_service_directives_only():
    for role in GPU:
        for unit in (ROLES / role / "templates").glob("*.service.j2"):
            header = unit.read_text().split("\n[Service]\n")[0]
            assert "MemoryMax=" not in header and "OOMScoreAdjust=" not in header


def test_strata_has_exclusive_gpu_one_and_no_shadow_pins():
    profile = yaml.safe_load(
        (ROOT / "inventory/production/host_vars/ai-5820-01.yml").read_text()
    )
    assert profile["strata_worker_enabled"] and not profile.get("strata_workers")
    assert profile["strata_worker_port"] == 8001
    config = yaml.safe_load(
        (
            ROLES / "strata_worker/files" / profile["strata_worker_config_source"]
        ).read_text()
    )
    assert config["gpu"] == 1
    assert config["args"][config["args"].index("--max-context") + 1] == "65536"
    assert (
        "strata_worker_profile.gpu == 1"
        in (ROLES / "strata_worker/tasks/instance.yml").read_text()
    )


def test_qualification_uses_bounded_waits_and_protects_auth():
    directory = ROOT / "playbooks/qualification"
    for path in directory.glob("files/*.sh"):
        for line in path.read_text().splitlines():
            assert not line.strip().startswith(("sleep ", "while ")), path
            assert "fuser -k" not in line, path
    for path in directory.glob("ms_s1*.yml"):
        for task in tasks(yaml.safe_load(path.read_text())):
            script = task.get("ansible.builtin.shell", "")
            assert "sleep " not in script
            if "Authorization:" in script:
                assert task.get("no_log") and "Bearer $KEY" not in script


def test_qualification_diagnostics_do_not_collect_process_secrets():
    folder = ROOT / "playbooks/qualification"
    sources = [folder / "ms_s1_memory_baseline.yml", *folder.glob("templates/*.sh.j2")]
    for path in sources:
        text = path.read_text()
        for unsafe in (
            "-p Environment",
            "systemctl cat",
            "pmem,args",
            "Bearer $KEY",
            "sleep 2",
        ):
            assert unsafe not in text


def test_qualification_scripts_parse_and_stop_only_owned_pids():
    import subprocess

    import jinja2

    folder = ROOT / "playbooks/qualification"
    for source in [*folder.glob("templates/*.sh.j2"), *folder.glob("files/*.sh")]:
        script = source.read_text()
        if source.suffix == ".j2":
            script = jinja2.Template(script).render(memqual_ctx_ladder=[4096])
        subprocess.run(["bash", "-n"], input=script, text=True, check=True)
    stop = (folder / "files/inferssd_stop_eval.sh").read_text()
    assert "serve.pid" in stop and "tail " in stop and "/proc/[0-9]" not in stop


def test_r4_gpu_zero_swap_requires_stopped_production_and_one_bounded_candidate():
    from filter_plugins.worker_limits import valid_worker_limits

    host = "ai-5820-01"
    data = yaml.safe_load(
        (ROOT / f"inventory/production/host_vars/{host}.yml").read_text()
    )
    production = data["llama_cpp_container_workers"]["worker1"]
    for profile in data["llama_cpp_container_candidate_profiles"].values():
        if profile["replaces"] != "worker1":
            continue
        assert profile["replaces_gateway_worker_id"] == production["worker_id"]
        workers = {
            "worker1": dict(production, state="stopped"),
            "candidate": profile["worker"],
        }
        routes = [
            dict(profile["gateway_worker"], role="candidate"),
            {"worker_id": production["worker_id"], "state": "stopped"},
        ]
        values = {
            "llama_cpp_container_workers": workers,
            "orchestrator_gateway_workers": routes,
        }
        assert valid_worker_limits(host, values)
        workers["worker1"] = production
        assert not valid_worker_limits(host, values)


def test_gpu_transfers_fit_the_remaining_writer_budget():
    from filter_plugins.worker_limits import transfer_budget

    assert transfer_budget(100, 2000) == 1200
    assert transfer_budget(100, 400) == 240
    with pytest.raises(ValueError):
        transfer_budget(500, 550)
    for role in ("llama_cpp_container", "hrx_loom"):
        source = (ROLES / role / "tasks/main.yml").read_text()
        assert "transfer_budget" in source
        assert "async: 21600" not in source


def test_candidate_rescue_checks_retained_ownership_once():
    fence = yaml.safe_load((ROOT / "tasks/candidate_fence.yml").read_text())
    checks = [
        task for task in fence if task.get("register") == "candidate_recovery_view"
    ]
    assert len(checks) == 1
    check = checks[0]
    assert check["ansible.builtin.uri"]["timeout"] == 5
    assert check["retries"] == check["delay"] == 0
