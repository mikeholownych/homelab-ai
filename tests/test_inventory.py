from __future__ import annotations

import configparser
import hashlib
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_ROOT = REPO_ROOT / "inventory" / "production"
LAB_ROOT = REPO_ROOT / "inventory" / "lab"
PRODUCTION_INVENTORY = PRODUCTION_ROOT / "hosts.yml"
LAB_INVENTORY = LAB_ROOT / "hosts.yml"
PRODUCTION_HOST_VARS = PRODUCTION_ROOT / "host_vars" / "ai-p620-01.yml"
PRODUCTION_HOST_VARS_5820 = PRODUCTION_ROOT / "host_vars" / "ai-5820-01.yml"
PRODUCTION_GROUP_VARS = PRODUCTION_ROOT / "group_vars"
INVENTORY_README = REPO_ROOT / "inventory" / "README.md"

PRODUCTION_HOSTS = ("ai-p620-01", "ai-5820-01")
ACTIVE_PRODUCTION_HOSTS = ("ai-5820-01", "ai-ms-s1-max-01")

REQUIRED_PATHS = (
    INVENTORY_README,
    PRODUCTION_INVENTORY,
    PRODUCTION_GROUP_VARS / "all.yml",
    PRODUCTION_GROUP_VARS / "inference.yml",
    PRODUCTION_GROUP_VARS / "gpu.yml",
    PRODUCTION_GROUP_VARS / "cluster.yml",
    PRODUCTION_GROUP_VARS / "monitoring.yml",
    PRODUCTION_HOST_VARS,
    PRODUCTION_HOST_VARS_5820,
    LAB_INVENTORY,
)

HOST_PROFILES = {
    "ai-p620-01": "p620_dual_b65",
    "ai-5820-01": "d5820_dual_b65",
}

HOST_CONNECTIONS = {
    "ai-p620-01": {"ansible_host": "CHANGE_ME"},
    "ai-5820-01": {"ansible_host": "10.0.8.5", "ansible_user": "mike"},
}

IDENTITY_TAG_TOKENS = {"production", "p620_dual_b65", "inference", "gpu", "ai-p620-01"}


def load_yaml(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def run_ansible_inventory(inventory_path: Path) -> tuple[dict[str, object], str]:
    executable = REPO_ROOT / ".venv" / "bin" / "ansible-inventory"
    command = [str(executable if executable.exists() else "ansible-inventory"), "-i", str(inventory_path), "--list"]
    env = os.environ.copy()
    env["ANSIBLE_CONFIG"] = str(REPO_ROOT / "ansible.cfg")
    output = subprocess.run(
        command,
        cwd=REPO_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(output.stdout), output.stderr


def run_playbook_list_hosts(inventory_path: Path, playbook_path: Path) -> str:
    executable = REPO_ROOT / ".venv" / "bin" / "ansible-playbook"
    command = [str(executable if executable.exists() else "ansible-playbook"), "-i", str(inventory_path), str(playbook_path), "--list-hosts"]
    env = os.environ.copy()
    env["ANSIBLE_CONFIG"] = str(REPO_ROOT / "ansible.cfg")
    output = subprocess.run(
        command,
        cwd=REPO_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return output.stdout


class InventoryContractTests(unittest.TestCase):
    def test_ansible_default_inventory_is_production_and_local_checks_use_fixture(self) -> None:
        parser = configparser.ConfigParser()
        parser.read(REPO_ROOT / "ansible.cfg", encoding="utf-8")
        self.assertEqual("inventory/production/hosts.yml", parser["defaults"]["inventory"])

        makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("-i tests/fixtures/inventory/healthy.yml --check tests/integration/baseline_os.yml", makefile)
        self.assertIn("localhost-safe", makefile)

    def test_required_inventory_contract_files_exist(self) -> None:
        missing = sorted(str(path.relative_to(REPO_ROOT)) for path in REQUIRED_PATHS if not path.exists())
        self.assertEqual([], missing, f"Missing inventory contract paths: {missing}")

    def test_production_host_metadata_matches_contract(self) -> None:
        for hostname in PRODUCTION_HOSTS:
            path = PRODUCTION_ROOT / "host_vars" / f"{hostname}.yml"
            host_vars = load_yaml(path)
            expected_profile = HOST_PROFILES[hostname]
            with self.subTest(host=hostname):
                for key, value in HOST_CONNECTIONS[hostname].items():
                    self.assertEqual(value, host_vars[key])
                self.assertEqual("production", host_vars["node_metadata"]["environment"])
                self.assertEqual(hostname, host_vars["node_metadata"]["hostname"])
                self.assertEqual(expected_profile, host_vars["hardware_profile"])
                self.assertEqual({"inference": True, "gpu": True}, host_vars["node_roles"])
                self.assertEqual("worker", host_vars["cluster"]["node_role"])
                self.assertEqual(
                    {"worker": True, "api": False, "scheduler": False, "storage": False},
                    host_vars["cluster"]["roles"],
                )
                self.assertEqual(
                    {
                        "gpu": True,
                        "inference": True,
                        "benchmarking": True,
                        "monitoring": True,
                        "cluster_eligible": True,
                    },
                    host_vars["capabilities"],
                )
                self.assertEqual(
                    {
                        "monitoring": True,
                        "scheduled_reconciliation": True,
                        "os_tuning": True,
                        "observability": False,
                        "model_registry": False,
                        "clustering": False,
                        "cmdb_export": False,
                        "itsm_integration": False,
                        "ray_enabled": False,
                        "distributed_vllm_enabled": False,
                    },
                    host_vars["features"],
                )

                for tag in host_vars.get("tags", []):
                    self.assertNotIn(tag, IDENTITY_TAG_TOKENS)

                self.assertEqual(
                    {
                        "enabled": False,
                        "name": None,
                        "membership_state": "standalone",
                        "node_role": "worker",
                        "roles": {"worker": True, "api": False, "scheduler": False, "storage": False},
                        "capabilities": {
                            "ray": False,
                            "distributed_vllm": False,
                            "worker_service": True,
                            "api_service": False,
                            "scheduler_service": False,
                            "storage_service": False,
                        },
                        "ray_enabled": False,
                        "distributed_vllm_enabled": False,
                        "endpoints": {
                            "api_base_url": None,
                            "scheduler_address": None,
                            "ray_gcs_address": None,
                            "object_storage_url": None,
                        },
                        "fleet": {
                            "id": None,
                            "coordinator": None,
                            "peer_hosts": [],
                            "quorum_size": None,
                        },
                    },
                    host_vars["cluster"],
                )
                self.assertEqual(
                    {
                        "primary_bind_address": None,
                        "management_fqdn": None,
                        "metrics_endpoint": None,
                    },
                    host_vars["network_endpoints"],
                )

    def test_production_inventory_parses_and_keeps_host_metadata_authoritative(self) -> None:
        inventory, stderr = run_ansible_inventory(PRODUCTION_INVENTORY)
        self.assertEqual("", stderr.strip())

        self.assertEqual(["production", "inference", "gpu", "cluster", "monitoring"], inventory["ai_hosts"]["children"])
        # agent_execution must NOT be under ai_hosts (separate convergence scope)
        self.assertNotIn("agent_execution", inventory["ai_hosts"]["children"])
        # agent_execution must be a top-level group under all
        self.assertIn("agent_execution", inventory["all"]["children"])
        for group in ("production", "inference", "gpu", "cluster", "monitoring"):
            self.assertEqual(set(ACTIVE_PRODUCTION_HOSTS), set(inventory[group]["hosts"]))
            self.assertEqual(len(ACTIVE_PRODUCTION_HOSTS), len(inventory[group]["hosts"]))

        self.assertEqual(["ai-p620-01"], inventory["uncommissioned_hosts"]["hosts"])
        self.assertEqual(["vault-vm"], inventory["vault_servers"]["hosts"])

        hostvars = inventory["_meta"]["hostvars"]["ai-p620-01"]
        self.assertEqual("production", hostvars["node_metadata"]["environment"])
        self.assertEqual("p620_dual_b65", hostvars["hardware_profile"])
        self.assertEqual("CHANGE_ME", hostvars["ansible_host"])
        self.assertEqual(False, hostvars["features"]["clustering"])
        self.assertEqual(False, hostvars["features"]["ray_enabled"])
        self.assertEqual(False, hostvars["features"]["distributed_vllm_enabled"])
        self.assertIn("secret_paths", hostvars)
        self.assertNotIn("inference_secret_paths", hostvars)
        self.assertEqual("worker", hostvars["cluster"]["node_role"])

        hostvars_5820 = inventory["_meta"]["hostvars"]["ai-5820-01"]
        self.assertEqual("production", hostvars_5820["node_metadata"]["environment"])
        self.assertEqual("d5820_dual_b65", hostvars_5820["hardware_profile"])
        self.assertEqual("10.0.8.5", hostvars_5820["ansible_host"])
        self.assertEqual("mike", hostvars_5820["ansible_user"])
        self.assertEqual(False, hostvars_5820["features"]["clustering"])
        self.assertEqual(False, hostvars_5820["features"]["ray_enabled"])
        self.assertEqual(False, hostvars_5820["features"]["distributed_vllm_enabled"])
        self.assertIn("inference_secret_paths", hostvars_5820)
        self.assertIn("gpu_secret_paths", hostvars_5820)
        self.assertIn("cluster_secret_paths", hostvars_5820)
        self.assertIn("monitoring_secret_paths", hostvars_5820)
        self.assertIn("cluster_defaults", hostvars_5820)
        self.assertEqual("worker", hostvars_5820["cluster"]["node_role"])
        self.assertEqual("unselected", hostvars_5820["model_selection_controls"]["serving_model"]["selection_state"])
        self.assertIsNone(hostvars_5820["model_selection_controls"]["serving_model"]["model_id"])
        self.assertEqual("disabled", hostvars_5820["model_selection_controls"]["benchmark_model"]["execution_state"])
        self.assertEqual(950, hostvars_5820["benchmarking_psu_capacity_watts"])
        self.assertEqual(200, hostvars_5820["benchmarking_gpu_tdp_watts"])
        self.assertIsNone(hostvars_5820["cluster"]["endpoints"]["api_base_url"])

    def test_production_site_playbook_list_hosts_resolves_ai_hosts(self) -> None:
        output = run_playbook_list_hosts(PRODUCTION_INVENTORY, REPO_ROOT / "playbooks" / "site.yml")
        for hostname in ACTIVE_PRODUCTION_HOSTS:
            self.assertIn(hostname, output)
        self.assertNotIn("ai-p620-01", output)

    def test_lab_inventory_parses_and_mirrors_production_structure(self) -> None:
        inventory, stderr = run_ansible_inventory(LAB_INVENTORY)
        self.assertEqual("", stderr.strip())
        self.assertIn("ai-5820-test-01", inventory["_meta"]["hostvars"])
        self.assertNotIn("ai-ms-s1-max-01", inventory["_meta"]["hostvars"])
        self.assertEqual(["ai-5820-test-01"], sorted(inventory["lab"]["hosts"]))
        self.assertIn("ai-5820-test-01", inventory["gpu"]["hosts"])
        for group in ("inference", "cluster", "monitoring"):
            self.assertIn("ai-5820-test-01", inventory[group]["hosts"])
        hostvars = inventory["_meta"]["hostvars"]["ai-5820-test-01"]
        self.assertEqual("lab", hostvars["node_metadata"]["environment"])
        self.assertEqual("d5820_dual_b65", hostvars["hardware_profile"])
        self.assertEqual("127.0.0.1", hostvars["ansible_host"])

    def test_group_vars_use_only_secret_path_references_and_disabled_commissioning_profiles(self) -> None:
        all_vars = load_yaml(PRODUCTION_GROUP_VARS / "all.yml")
        inference_vars = load_yaml(PRODUCTION_GROUP_VARS / "inference.yml")
        gpu_vars = load_yaml(PRODUCTION_GROUP_VARS / "gpu.yml")

        for secret_path in all_vars["secret_paths"].values():
            self.assertIsInstance(secret_path, str)
            self.assertTrue(secret_path.startswith("secret/"), secret_path)

        for secret_path in inference_vars["inference_secret_paths"].values():
            self.assertTrue(secret_path.startswith("secret/"), secret_path)

        for secret_path in gpu_vars["gpu_secret_paths"].values():
            self.assertTrue(secret_path.startswith("secret/"), secret_path)

        for model_profile in inference_vars["model_profiles"].values():
            self.assertEqual(False, model_profile["enabled"])
            self.assertEqual("commissioning_required", model_profile["commissioning_state"])
            self.assertIsNone(model_profile["model_id"])

        for runtime_profile in gpu_vars["runtime_profiles"].values():
            self.assertEqual(False, runtime_profile["enabled"])
            self.assertEqual("commissioning_required", runtime_profile["commissioning_state"])
            self.assertIsNone(runtime_profile["current"])
            self.assertIsNone(runtime_profile["candidate"])
            self.assertIsNone(runtime_profile["previous_known_good"])

        self.assertEqual(
            None,
            inference_vars["model_selection_controls"]["serving_model"]["config_path"],
        )
        self.assertIsNone(inference_vars["model_selection_controls"]["serving_model"]["model_id"])
        self.assertIsNone(inference_vars["model_selection_controls"]["serving_model"]["tensor_parallel_size"])
        self.assertEqual(
            "unselected",
            inference_vars["model_selection_controls"]["benchmark_model"]["selection_state"],
        )
        self.assertIsNone(inference_vars["model_selection_controls"]["benchmark_model"]["config_path"])

    def test_inventory_docs_explain_reserved_environment_key_and_operator_inputs(self) -> None:
        readme = INVENTORY_README.read_text(encoding="utf-8")
        self.assertIn("node_metadata.environment", readme)
        self.assertIn("Ansible reserves the flat variable name `environment`", readme)
        self.assertIn("sole exception", readme)
        self.assertIn("operator input", readme)
        self.assertIn("ansible_host", readme)

    def test_gateway_access_policy_separates_identity_and_worker_credentials(self) -> None:
        host_vars = load_yaml(PRODUCTION_HOST_VARS_5820)
        users_defaults = load_yaml(REPO_ROOT / "roles/users/defaults/main.yml")
        gateway_unit = (REPO_ROOT / "roles/orchestrator_gateway/templates/orchestrator-gateway.service.j2").read_text()
        policy = (REPO_ROOT / "roles/inference_policy/templates/aihost-policy.nft.j2").read_text()

        self.assertEqual("aihost-gateway", users_defaults["users_gateway_service_account"]["name"])
        self.assertTrue(host_vars["inference_policy_enabled"])
        self.assertNotIn("inference_policy_worker_ports", host_vars)
        # Local Intel workers (loopback, covered by the nft owner-match policy). The retired MS-S1 HIP worker remains
        # in inventory for rollback while the active Loom peer is reached through the gateway TLS endpoint.
        local_workers = [w for w in host_vars["orchestrator_gateway_workers"] if w["endpoint"].startswith("http://127.0.0.1:")]
        remote_workers = [w for w in host_vars["orchestrator_gateway_workers"] if w not in local_workers and w.get("state") != "stopped"]
        self.assertEqual([8001, 8002], [w["port"] for w in local_workers if w.get("state") != "stopped"])
        self.assertEqual([8000], [w["port"] for w in local_workers if w.get("state") == "stopped"])
        self.assertEqual(["ms-s1-hrx-loom-qwen4-peer"], [worker["worker_id"] for worker in remote_workers])
        self.assertTrue(remote_workers[0]["endpoint"].startswith("https://10.0.8.6:8443"))
        self.assertNotIn("port", remote_workers[0])
        self.assertEqual("stopped", next(w["state"] for w in host_vars["orchestrator_gateway_workers"]
                                          if w["worker_id"] == "ms-s1-hip-qwen38-27b"))
        self.assertEqual(["10.0.8.95/32", "10.0.8.6/32", "10.0.8.2/32"], host_vars["inference_policy_gateway_client_cidrs"])
        self.assertEqual(
            host_vars["inference_policy_gateway_client_cidrs"],
            host_vars["orchestrator_gateway_remote_client_cidrs"],
        )
        self.assertEqual("local", host_vars["orchestrator_gateway_local_listener_mode"])
        self.assertEqual("10.0.8.5", host_vars["orchestrator_gateway_remote_host"])
        for worker in host_vars["orchestrator_gateway_workers"]:
            self.assertTrue(worker["token_file"].startswith("worker-"))
            self.assertNotEqual(worker["token_file"], worker["credential_source"])
        for worker in local_workers:
            self.assertTrue(worker["credential_source"].startswith("/etc/local-ai/llama/"))
        for worker in host_vars["orchestrator_gateway_workers"]:
            if worker not in local_workers:
                self.assertTrue(worker["credential_source"].startswith("/etc/local-ai/orchestrator/"))
        self.assertIn("LoadCredential={{ worker.credential_name }}:{{ worker.credential_source }}", gateway_unit)
        self.assertNotIn("SupplementaryGroups=", gateway_unit)
        self.assertIn("meta skuid != @gateway_uids", policy)
        self.assertIn("worker_remote_denied", policy)
        self.assertIn("gateway_remote_denied", policy)

    def test_onhost_evaluation_retirement_requires_the_pinned_evidence_archive(self) -> None:
        host_vars = load_yaml(PRODUCTION_HOST_VARS_5820)
        origin_defaults = load_yaml(REPO_ROOT / "roles/inference_origin/defaults/main.yml")
        origin_tasks = (REPO_ROOT / "roles/inference_origin/tasks/main.yml").read_text()
        self.assertTrue(host_vars["inference_origin_retire_onhost_tools"])
        active_units = {worker["name"] for worker in host_vars.get("inference_service_workers", [])}
        active_units.update(w["service_name"] for w in host_vars["llama_cpp_container_workers"].values())
        active_units.add(host_vars["strata_worker_service_name"])
        retired_units = set(host_vars.get("inference_origin_retired_units", origin_defaults["inference_origin_retired_units"]))
        retired_services = set(host_vars.get("inference_origin_retired_services", origin_defaults["inference_origin_retired_services"]))
        self.assertFalse(active_units & retired_units, "on-host retirement must not delete a declared worker unit")
        self.assertFalse(active_units & retired_services, "on-host retirement must not stop a declared worker service")
        self.assertEqual(64, len(origin_defaults["inference_origin_evidence_sha256"]))
        self.assertIn("inference_origin_archive_stat.stat.checksum == inference_origin_evidence_sha256", origin_tasks)
        self.assertIn("Remove archived direct-worker evaluation checkout from the host", origin_tasks)
        with (REPO_ROOT / "evaluations/engx/evidence/engx-evidence-2026-10-07.tar.gz").open("rb") as archive:
            self.assertEqual(origin_defaults["inference_origin_evidence_sha256"], hashlib.sha256(archive.read()).hexdigest())

    def test_change_me_occurs_only_for_ansible_host(self) -> None:
        command = ["rg", "-n", "CHANGE_ME", "inventory"] if shutil.which("rg") else ["grep", "-rn", "CHANGE_ME", "inventory"]
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(all(line.endswith("ansible_host: CHANGE_ME") for line in lines), lines)


if __name__ == "__main__":
    unittest.main()
