"""Engine wiring contract for ai-ms-s1-max-01.

The bake-off winner promoted in Phase 3a was llama.cpp HIP. The 2026-12-05 cutover (commit ``85c117b``) replaced it
with Gufo via the generic inference_service role; the HIP worker stays declared as the rollback artifact.
"""
from pathlib import Path
import re

import yaml

ROOT = Path(__file__).resolve().parents[1]
HOST = "ai-ms-s1-max-01"
ENGINE_FLAGS = (
    "llama_cpp_container_enabled",
    "llama_cpp_hip_enabled",
    "llama_cpp_vulkan_enabled",
    "vllm_rocm_enabled",
    "sglang_rocm_enabled",
    "inference_service_enabled",
)


def load(path: str):
    return yaml.safe_load((ROOT / path).read_text())


def host_vars() -> dict:
    return load(f"inventory/production/host_vars/{HOST}.yml")


def test_ms_s1_runs_gufo_plus_the_declared_vulkan_trial():
    hv = host_vars()
    assert hv["node_roles"]["inference"] is True
    assert hv["capabilities"]["inference"] is True
    enabled = [flag for flag in ENGINE_FLAGS if hv.get(flag)]
    if hv.get("hrx_loom_managed") and hv.get("hrx_loom_enabled"):
        assert hv["hrx_loom_exclusive"] is True
        assert enabled == []
        assert hv["hrx_loom_listen"] == "127.0.0.1:18080"
        return
    assert set(enabled) == {"inference_service_enabled", "llama_cpp_vulkan_enabled"}
    # The pair is only allowed because the trial explicitly opts into shared-APU coexistence.
    assert hv["llama_cpp_vulkan_coexist"] is True
    (worker,) = hv["inference_service_workers"]
    assert worker["worker_id"] == "ms-s1-gufo-qwen38-27b"
    assert worker["container_name"] == "gufo-qwen38-27b"
    assert worker["port"] == 8101
    # The HIP worker is the documented rollback path, not a third running engine.
    assert hv["llama_cpp_hip_enabled"] is False
    assert "llama-hip-qwen3-8-27b.service" in hv["inference_service_retired_units"]


def test_ms_s1_vulkan_trial_is_the_qwen36_mtp_worker():
    hv = host_vars()
    loom_evaluation = (
        hv.get("hrx_loom_managed") is True
        and hv.get("hrx_loom_enabled") is True
        and hv.get("hrx_loom_exclusive") is True
    )
    assert hv["llama_cpp_vulkan_enabled"] is (not loom_evaluation)
    (worker,) = hv["llama_cpp_vulkan_workers"].values()
    assert worker["service_name"] == "llama-vulkan-qwen36-mtp.service"
    assert worker["port"] == 8112
    # The declared production worker stays unchanged, but is disabled during exclusive Loom evaluation.
    # Trial context is smaller than the 65k measurement because Gufo shares the APU.
    assert worker["context"] == 32768
    assert worker["model_file"] == "qwen3.6-35b-a3b-mtp/Qwen3.6-35B-A3B-MTP-UD-Q4_K_M.gguf"
    assert worker["args"][:5] == ["-ngl", "99", "-fa", "on", "--jinja"]
    assert worker["args"][-4:] == ["--spec-type", "draft-mtp", "--spec-draft-n-max", "2"]


def test_host_not_in_lab_inventory():
    lab = load("inventory/lab/hosts.yml")
    for name, group in lab["all"]["children"].items():
        assert HOST not in (group or {}).get("hosts", {}), name
    assert not (ROOT / f"inventory/lab/host_vars/{HOST}.yml").exists()


def test_loom_checks_listen_port_before_stopping_production_engines():
    tasks = (ROOT / "roles/hrx_loom/tasks/main.yml").read_text()
    port_check = tasks.index("Require the configured Loom listen port to be free before starting the GPU owner")
    gpu_stop = tasks.index("Stop and disable incumbent GPU engines before Loom gets exclusive access")
    assert port_check < gpu_stop
    assert "state: stopped" in tasks[port_check:gpu_stop]


def test_loom_reconcile_preserves_an_already_running_managed_model_server():
    role_tasks = load("roles/hrx_loom/tasks/main.yml")
    loom_block = next(task["block"] for task in role_tasks if task["name"] == "Install and run pinned Qwen4 on the integrated GPU")
    service_probe = next(task for task in loom_block if task["name"] == "Inspect whether the managed Loom server is already running")
    port_check = next(task for task in loom_block if task["name"] == "Require the configured Loom listen port to be free before starting the GPU owner")
    gpu_wait = next(task for task in loom_block if task["name"] == "Wait until incumbent GPU allocations have been released")
    gpu_stop = next(task for task in loom_block if task["name"] == "Stop and disable incumbent GPU engines before Loom gets exclusive access")

    assert service_probe["ansible.builtin.command"]["argv"] == [
        "systemctl",
        "is-active",
        "{{ hrx_loom_service }}",
    ]
    assert service_probe["changed_when"] is False
    assert service_probe["check_mode"] is False
    assert loom_block.index(service_probe) < loom_block.index(port_check) < loom_block.index(gpu_stop)
    assert port_check["when"] == ["not ansible_check_mode", "hrx_loom_service_active.rc != 0"]
    assert gpu_wait["when"] == ["not ansible_check_mode", "hrx_loom_service_active.rc != 0"]


def test_loom_model_digest_verification_fails_closed(tmp_path):
    import hashlib
    import os
    import subprocess

    role_tasks = load("roles/hrx_loom/tasks/main.yml")
    loom_block = next(task["block"] for task in role_tasks if task["name"] == "Install and run pinned Qwen4 on the integrated GPU")
    names = (
        "Hash each pinned HRX Loom model artifact",
        "Require every HRX Loom model artifact to match its pinned SHA-256",
    )
    checks = [next(task for task in loom_block if task["name"] == name) for name in names]
    digest_index = loom_block.index(checks[0])
    unit_index = loom_block.index(next(task for task in loom_block if task["name"] == "Preview the loopback-only Loom service unit"))
    assert digest_index < unit_index

    defaults = load("roles/hrx_loom/defaults/main.yml")
    relative_paths = defaults["hrx_loom_model_relative_paths"]
    model_dir = tmp_path / "loom-model"
    digests = []
    for index, relative in enumerate(relative_paths):
        target = model_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f"loom-artifact-{index}".encode())
        digests.append(hashlib.sha256(target.read_bytes()).hexdigest())

    def run(expected):
        play = dict(
            hosts="localhost",
            connection="local",
            gather_facts=False,
            tasks=checks,
            vars=dict(
                hrx_loom_enabled=True,
                hrx_loom_model_dir=str(model_dir),
                hrx_loom_model_relative_paths=relative_paths,
                hrx_loom_artifact_file_sha256=expected,
            ),
        )
        playbook = tmp_path / "digest.yml"
        playbook.write_text(yaml.safe_dump([play]))
        return subprocess.run(
            [ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", str(playbook)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"},
        )

    assert run(digests).returncode == 0
    mismatch = run([digests[0], "0" * 64, digests[2]])
    assert mismatch.returncode != 0 and "Fail-closed model artifact digest check for HRX Loom" in mismatch.stdout
    (model_dir / relative_paths[2]).unlink()
    missing = run(digests)
    assert missing.returncode != 0 and "Fail-closed model artifact digest check for HRX Loom" in missing.stdout


def test_gpu_stack_stays_rocm_only():
    hv = host_vars()
    assert hv["rocm_install_enabled"] is True
    assert hv["intel_gpu_install_enabled"] is False


def test_winner_pins_match_bakeoff_recommendation():
    hv = host_vars()
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", hv["llama_cpp_hip_digest"])
    assert hv["llama_cpp_hip_digest"] == (
        "sha256:9c44da4d33fa3e1250ec910d3af7b7acd1154baef3fe0efda53d91ae4a9f4184"
    )
    assert hv["llama_cpp_hip_drain_via_gateway"] is False
    workers = hv["llama_cpp_hip_workers"]
    assert len(workers) == 1
    worker = next(iter(workers.values()))
    assert worker["model_file"] == "qwen3.8-27b/Qwen3.8-27B-UD-Q4_K_M.gguf"
    assert worker["served_name"] == "Qwen3.8-27B-UD-Q4_K_M"
    assert worker["port"] == 8101
    assert worker["context"] == 65536
    assert worker["args"] == ["-ngl", "99", "-fa", "on", "--jinja", "-np", "1", "--metrics"]

def test_hip_role_is_disabled_by_default_and_fail_closed():
    defaults = load("roles/llama_cpp_hip/defaults/main.yml")
    assert defaults["llama_cpp_hip_enabled"] is False
    assert defaults["llama_cpp_hip_host"] == "127.0.0.1"
    assert defaults["llama_cpp_hip_drain_via_gateway"] is False
    tasks = (ROOT / "roles/llama_cpp_hip/tasks/main.yml").read_text()
    assert "sha256:[0-9a-f]{64}" in tasks


def test_hip_unit_has_no_sycl_or_policy_coupling():
    unit = (ROOT / "roles/llama_cpp_hip/templates/llama-hip.service.j2").read_text()
    for forbidden in (
        "local-ai.intel/gpu",
        "ONEAPI",
        "ZE_AFFINITY",
        "SYCL",
        "aihost-inference-policy",
        "HSA_OVERRIDE_GFX_VERSION",
    ):
        assert forbidden not in unit, forbidden
    for required in ("--device /dev/kfd", "--device /dev/dri", "--group-add keep-groups", "--network host"):
        assert required in unit, required


def test_site_wires_hip_role_behind_enable_flag_and_tag():
    assert "import_playbook: inference.yml" in (ROOT / "playbooks/site.yml").read_text()
    play = yaml.safe_load((ROOT / "roles/inference_worker/tasks/main.yml").read_text())
    tasks = [
        t for t in play
        if (t.get("ansible.builtin.import_role") or {}).get("name") == "llama_cpp_hip"
    ]
    assert len(tasks) == 1
    task = tasks[0]
    assert "llama_cpp_hip_enabled | default(false) | bool" in task["when"]
    assert "llama_cpp_hip" in task["tags"]


def test_commissioning_doc_covers_phase_2():
    doc = (ROOT / "docs/commissioning.md").read_text()
    assert "MS-S1 Max Phase 2" in doc
    assert "--tags llama_cpp_hip" in doc
