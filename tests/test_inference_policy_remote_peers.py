"""Remote gateway peers have no local worker ports to reserve in nftables."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_port_derivation_skips_endpoint_only_gateway_peers(tmp_path: Path) -> None:
    role_tasks = yaml.safe_load((ROOT / "roles/inference_policy/tasks/main.yml").read_text())
    derive_ports = role_tasks[0]
    play = [{
        "hosts": "localhost",
        "connection": "local",
        "gather_facts": False,
        "vars": {
            "inference_policy_enabled": True,
            "inference_policy_worker_ports": [9000],
            "inference_policy_candidate_ports": [9002],
            "llama_cpp_container_workers": {},
            "orchestrator_gateway_workers": [
                {"worker_id": "local", "port": 8000},
                {"worker_id": "peer", "role": "candidate", "endpoint": "https://10.0.8.6:8443"},
            ],
        },
        "tasks": [
            derive_ports,
            {"ansible.builtin.assert": {"that": [
                "inference_policy_worker_ports == [8000, 9000]",
                "inference_policy_candidate_ports == [9002]",
            ]}},
        ],
    }]
    playbook = tmp_path / "derive-policy-ports.yml"
    playbook.write_text(yaml.safe_dump(play))
    ansible = Path(sys.executable).parent / "ansible-playbook"
    result = subprocess.run(
        [str(ansible), "-i", "localhost,", str(playbook)],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_policy_changes_reload_without_restarting_dependent_workers():
    role = ROOT / "roles/inference_policy"
    handlers = yaml.safe_load((role / "handlers/main.yml").read_text())
    handler = next(task for task in handlers if task["name"] == "Reload inference policy")
    assert handler["ansible.builtin.systemd_service"]["state"] == "reloaded"
    unit = (role / "templates/aihost-inference-policy.service.j2").read_text()
    assert "ExecReload=/usr/local/sbin/aihost-inference-policy" in unit
