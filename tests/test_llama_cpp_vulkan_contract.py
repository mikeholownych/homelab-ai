"""Contract: the Vulkan/RADV worker mirrors the HIP worker's safety rails with the DRM-render device mapping."""
import subprocess
from pathlib import Path

import jinja2
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/llama_cpp_vulkan"
ANSIBLE_PLAYBOOK = ROOT / ".venv/bin/ansible-playbook"

WORKER = {
    "service_name": "llama-vulkan-test.service",
    "container_name": "llama-vulkan-test",
    "served_name": "test-model",
    "port": 8111,
    "context": 4096,
    "model_file": "m.gguf",
}


def load(path: str):
    return yaml.safe_load((ROOT / path).read_text())


def render_unit(**overrides) -> str:
    variables = {
        "llama_cpp_vulkan_uid": 999,
        "llama_cpp_vulkan_user": "aihost-runtime",
        "llama_cpp_vulkan_home": "/var/lib/aihost-runtime",
        "llama_cpp_vulkan_storage_root": "/var/lib/local-ai/podman-aihost-runtime",
        "llama_cpp_vulkan_model_dir": "/var/lib/local-ai/models/gguf",
        "llama_cpp_vulkan_image": "ghcr.io/ggml-org/llama.cpp",
        "llama_cpp_vulkan_digest": "sha256:" + "0" * 64,
        "llama_cpp_vulkan_host": "127.0.0.1",
        "llama_cpp_vulkan_default_args": ["-ngl", "99"],
        "llama_cpp_vulkan_default_env": {"AMD_VULKAN_ICD": "RADV"},
        "llama_cpp_vulkan_config_root": "/etc/local-ai/llama-vulkan",
        "llama_cpp_vulkan_api_key_required": False,
        "llama_worker": WORKER,
        "llama_worker_key": "qwen",
    }
    variables.update(overrides)
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["bool"] = bool
    env.filters["combine"] = lambda a, b: {**(a or {}), **(b or {})}
    return env.from_string((ROLE / "templates/llama-vulkan.service.j2").read_text()).render(**variables)


def test_defaults_are_fail_closed():
    defaults = load("roles/llama_cpp_vulkan/defaults/main.yml")
    assert defaults["llama_cpp_vulkan_enabled"] is False
    assert defaults["llama_cpp_vulkan_host"] == "127.0.0.1"
    assert defaults["llama_cpp_vulkan_api_key_required"] is False
    assert defaults["llama_cpp_vulkan_drain_via_gateway"] is False
    assert defaults["llama_cpp_vulkan_require_gpu"] is True
    assert defaults["llama_cpp_vulkan_default_env"] == {"AMD_VULKAN_ICD": "RADV"}


def test_unit_uses_drm_render_device_and_never_kfd():
    unit = render_unit()
    assert "--device /dev/dri --group-add keep-groups" in unit
    # Vulkan must not open the ROCm compute device.
    assert "/dev/kfd" not in unit
    assert "AMD_VULKAN_ICD=RADV" in unit
    for required in ("--network host", "SupplementaryGroups=render video", "--security-opt no-new-privileges"):
        assert required in unit, required


def test_per_worker_env_overrides_defaults():
    unit = render_unit(llama_worker={**WORKER, "env": {"AMD_VULKAN_ICD": "AMDVLK"}})
    assert "AMD_VULKAN_ICD=AMDVLK" in unit
    assert "AMD_VULKAN_ICD=RADV" not in unit


def test_unit_passes_api_key_file_only_when_required():
    open_unit = render_unit()
    assert "--api-key-file" not in open_unit
    assert "worker-api-key" not in open_unit

    keyed = render_unit(llama_cpp_vulkan_api_key_required=True, llama_cpp_vulkan_host="10.0.8.6")
    assert "--api-key-file /cfg/api-key" in keyed
    assert "-v /etc/local-ai/llama-vulkan/qwen/worker-api-key:/cfg/api-key:ro" in keyed
    assert "--host 10.0.8.6 --port 8111" in keyed
    # The key itself must never be rendered into a world-readable unit file.
    assert "--api-key " not in keyed


def test_key_files_are_private_and_redacted():
    tasks = (ROLE / "tasks/main.yml").read_text()
    assert "{{ llama_cpp_vulkan_config_root }}/{{ item.key }}/worker-api-key" in tasks
    assert 'mode: "0400"' in tasks
    assert "lookup('ansible.builtin.password', '/dev/null" in tasks
    assert tasks.count("no_log: true") >= 3


def test_role_refuses_a_second_engine_on_the_apu():
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    guard = next(t for t in tasks if "Refuse a second inference engine" in t["name"])
    conditions = " ".join(guard["ansible.builtin.assert"]["that"])
    for flag in (
        "llama_cpp_hip_enabled",
        "llama_cpp_container_enabled",
        "inference_service_enabled",
        "vllm_rocm_enabled",
        "sglang_rocm_enabled",
        "strata_worker_enabled",
    ):
        assert flag in conditions, flag
    assert "sha256:[0-9a-f]{64}" in (ROLE / "tasks/main.yml").read_text()


def test_role_guards_against_silent_llvmpipe_fallback():
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    guard = next(t for t in tasks if "Require a RADV device" in t["name"])
    conditions = " ".join(guard["ansible.builtin.assert"]["that"])
    assert "radv" in conditions
    assert "llvmpipe" in conditions
    assert "llama_cpp_vulkan_require_gpu | bool" in guard["when"]
    # The probe must run the container with the render group, which is what prevents the CPU fallback.
    probe = next(t for t in tasks if "Enumerate Vulkan devices" in t["name"])
    argv = " ".join(str(a) for a in probe["ansible.builtin.command"]["argv"])
    assert "--group-add keep-groups" in argv
    assert "--list-devices" in argv


def test_site_wires_vulkan_role_behind_enable_flag_and_tag():
    assert "import_playbook: inference.yml" in (ROOT / "playbooks/site.yml").read_text()
    play = yaml.safe_load((ROOT / "roles/inference_worker/tasks/main.yml").read_text())
    tasks = [
        t for t in play
        if (t.get("ansible.builtin.import_role") or {}).get("name") == "llama_cpp_vulkan"
    ]
    assert len(tasks) == 1
    task = tasks[0]
    assert "llama_cpp_vulkan_enabled | default(false) | bool" in task["when"]
    assert "llama_cpp_vulkan" in task["tags"]


def test_ms_s1_trial_is_pinned_and_declared():
    hv = load("inventory/production/host_vars/ai-ms-s1-max-01.yml")
    loom_evaluation = (
        hv.get("hrx_loom_managed") is True
        and hv.get("hrx_loom_enabled") is True
        and hv.get("hrx_loom_exclusive") is True
    )
    assert hv["llama_cpp_vulkan_enabled"] is (not loom_evaluation)
    assert hv["llama_cpp_vulkan_coexist"] is True
    assert hv["llama_cpp_vulkan_api_key_required"] is True
    assert hv["llama_cpp_vulkan_digest"].startswith("sha256:")
    assert len(hv["llama_cpp_vulkan_digest"]) == len("sha256:") + 64
    assert len(hv["llama_cpp_vulkan_workers"]) == 1


def _guard_task():
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    task = tasks[0]
    return {"name": "bind guard", "ansible.builtin.assert": task["ansible.builtin.assert"], "when": task["when"]}


@pytest.mark.skipif(not ANSIBLE_PLAYBOOK.exists(), reason="ansible not bootstrapped (.venv)")
@pytest.mark.parametrize(
    ("host", "key_required", "expected_rc"),
    [("127.0.0.1", False, 0), ("10.0.8.6", False, 2), ("10.0.8.6", True, 0)],
)
def test_bind_guard_rejects_unauthenticated_lan_bind(tmp_path: Path, host, key_required, expected_rc):
    playbook = [{
        "hosts": "localhost",
        "connection": "local",
        "gather_facts": False,
        "vars": {
            "llama_cpp_vulkan_enabled": True,
            "llama_cpp_vulkan_digest": "sha256:" + "0" * 64,
            "llama_cpp_vulkan_workers": {"w": WORKER},
            "llama_cpp_vulkan_drain_via_gateway": False,
            "llama_cpp_vulkan_host": host,
            "llama_cpp_vulkan_api_key_required": key_required,
        },
        "tasks": [_guard_task()],
    }]
    path = tmp_path / "guard.yml"
    path.write_text(yaml.safe_dump(playbook))
    result = subprocess.run(
        [str(ANSIBLE_PLAYBOOK), "-i", "localhost,", str(path)],
        capture_output=True, text=True, cwd=tmp_path, check=False,
    )
    assert result.returncode == expected_rc, result.stdout + result.stderr
