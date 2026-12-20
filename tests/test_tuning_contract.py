from __future__ import annotations

import importlib.util
import json
import py_compile
import subprocess
import sys
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import validate_contract  # noqa: E402

TUNING_DIR = REPO_ROOT / "profiles" / "tuning"
TUNING_POLICY = REPO_ROOT / "policies" / "tuning.yml"
ROLE_DIR = REPO_ROOT / "roles" / "os_tuning"
COLLECTOR_PATH = ROLE_DIR / "files" / "collect_telemetry.py"
HELPER_PATH = ROLE_DIR / "files" / "set_cpu_power.py"
AGGREGATOR_PATH = REPO_ROOT / "roles" / "validation" / "files" / "aggregate_validation.py"
MANAGED_SUBSYSTEMS = (
    "cpu",
    "numa",
    "memory",
    "transparent_hugepages",
    "hugepages",
    "io",
    "irq",
    "kernel",
)
TUNING_CHECK_IDS = (
    "os_tuning_profile",
    "os_tuning_governor",
    "os_tuning_thp",
    "os_tuning_hugepages",
    "os_tuning_sysctl",
    "os_tuning_kernel_memory",
    "running_kernel",
    "numa_topology",
)


def load_yaml(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def profile_names() -> list[str]:
    return sorted(path.stem for path in TUNING_DIR.glob("*.yml"))


def subsystem_deltas(candidate: dict, baseline: dict) -> list[str]:
    changed = []
    for subsystem in MANAGED_SUBSYSTEMS:
        if candidate["os_tuning"][subsystem] != baseline["os_tuning"][subsystem]:
            changed.append(subsystem)
    return changed


class TuningProfileContractTests(unittest.TestCase):
    def test_expected_profile_set_exists(self) -> None:
        self.assertEqual(
            [
                "baseline",
                "custom_kernel_candidate",
                "d5820_dual_b65",
                "inference_candidate_01",
                "inference_candidate_02",
                "ms_s1_max_strix_halo_unified_memory",
            ],
            profile_names(),
        )

    def test_every_tuning_profile_validates_against_versioned_schema(self) -> None:
        for name in profile_names():
            document = load_yaml(TUNING_DIR / f"{name}.yml")
            errors = validate_contract.collect_schema_errors("tuning_profile", document)
            self.assertEqual([], errors, f"{name} failed schema validation: {errors}")

    def test_schema_is_registered_in_contract_registry(self) -> None:
        paths = validate_contract.get_schema_paths()
        self.assertTrue(paths["tuning_profile"].exists())

    def test_schema_rejects_unknown_governor_value(self) -> None:
        document = load_yaml(TUNING_DIR / "baseline.yml")
        document["profile_name"] = "negative_test"
        document["state"] = "candidate"
        document["os_tuning"]["cpu"]["governor"] = "turbo"
        self.assertNotEqual([], validate_contract.collect_schema_errors("tuning_profile", document))

    def test_baseline_is_conservative_and_authoritative(self) -> None:
        document = load_yaml(TUNING_DIR / "baseline.yml")
        state = document["os_tuning"]
        self.assertEqual("baseline", document["state"])
        for field in ("governor", "energy_performance_preference", "cstate_policy"):
            self.assertIsNone(state["cpu"][field])
        self.assertFalse(state["cpu"]["affinity_enabled"])
        self.assertEqual("default", state["numa"]["policy"])
        self.assertFalse(state["numa"]["runtime_binding_enabled"])
        for field in ("swappiness", "dirty_ratio", "dirty_background_ratio", "zone_reclaim_mode"):
            self.assertIsNone(state["memory"][field])
        self.assertEqual("default", state["transparent_hugepages"]["enabled"])
        self.assertEqual("default", state["transparent_hugepages"]["defrag"])
        self.assertFalse(state["hugepages"]["enabled"])
        self.assertIsNone(state["hugepages"]["size_kib"])
        self.assertIsNone(state["io"]["scheduler"])
        self.assertIsNone(state["io"]["read_ahead_kb"])
        self.assertFalse(state["irq"]["affinity_enabled"])
        self.assertEqual({}, state["kernel"]["sysctl"])
        self.assertEqual([], state["kernel"]["cmdline"])
        self.assertIsNone(state["kernel"]["expected_release"])
        self.assertFalse(state["custom_kernel"]["enabled"])

    def test_candidates_are_single_subsystem_experiments_derived_from_baseline(self) -> None:
        baseline = load_yaml(TUNING_DIR / "baseline.yml")
        for name in ("inference_candidate_01", "inference_candidate_02"):
            candidate = load_yaml(TUNING_DIR / f"{name}.yml")
            self.assertEqual("candidate", candidate["state"], name)
            self.assertEqual("baseline", candidate["parent_baseline"], name)
            deltas = subsystem_deltas(candidate, baseline)
            self.assertEqual(1, len(deltas), f"{name} must change exactly one subsystem, got {deltas}")

    def test_high_risk_classes_stay_disabled_in_every_shipped_profile(self) -> None:
        for name in profile_names():
            profile = load_yaml(TUNING_DIR / f"{name}.yml")["os_tuning"]
            self.assertFalse(profile["custom_kernel"]["enabled"], name)
            self.assertFalse(profile["numa"]["runtime_binding_enabled"], name)
            self.assertFalse(profile["irq"]["affinity_enabled"], name)


class TuningPolicyContractTests(unittest.TestCase):
    def test_promotion_policy_declares_full_lifecycle(self) -> None:
        policy = load_yaml(TUNING_POLICY)
        self.assertEqual("1.0.0", policy["schema_version"])
        authoritative_expectations = {
            "baseline": True,
            "accepted": True,
            "candidate": False,
            "rejected": False,
        }
        for state, expected_authoritative in authoritative_expectations.items():
            self.assertIn(state, policy["states"])
            self.assertEqual(expected_authoritative, policy["states"][state]["authoritative"], state)

    def test_promotion_criteria_thresholds_exist_and_are_sane(self) -> None:
        criteria = load_yaml(TUNING_POLICY)["promotion"]["criteria"]
        self.assertGreaterEqual(criteria["min_runs_per_profile"], 3)
        self.assertGreater(criteria["min_generation_throughput_improvement_pct"], 0.0)
        self.assertTrue(criteria["correctness_required"])
        self.assertTrue(criteria["stability_required"])
        self.assertTrue(criteria["reboot_persistence_required"])
        self.assertTrue(criteria["soak_required"])

    def test_rejection_procedure_preserves_evidence_and_rolls_back(self) -> None:
        rejection = load_yaml(TUNING_POLICY)["rejection"]
        procedure = "\n".join(rejection["procedure"])
        self.assertIn("rejected", procedure)
        self.assertIn("reconverge", procedure)

    def test_custom_kernel_requires_prebuilt_first_with_documented_justification(self) -> None:
        kernel_rules = load_yaml(TUNING_POLICY)["kernel_experiments"]
        self.assertTrue(kernel_rules["prebuilt_first"])
        self.assertTrue(kernel_rules["supported_sources_only"])
        self.assertTrue(kernel_rules["pin_in_git"])
        self.assertTrue(kernel_rules["retain_previous_kernel"])
        self.assertGreaterEqual(len(kernel_rules["custom_kernel_requires"]), 3)


class OsTuningRoleStructureTests(unittest.TestCase):
    REQUIRED_ROLE_FILES = (
        "defaults/main.yml",
        "tasks/main.yml",
        "handlers/main.yml",
        "meta/main.yml",
        "files/collect_telemetry.py",
        "files/set_cpu_power.py",
        "templates/95-aihost-tuning.cfg.j2",
        "templates/61-aihost-io.rules.j2",
        "templates/aihost-cpu-power.service.j2",
        "templates/aihost-xe-irq-affinity.service.j2",
        "templates/62-aihost-xe-irq.rules.j2",
        "tasks/apply_irq.yml",
        "files/pin_xe_irq_affinity.py",
    )

    def test_role_files_present(self) -> None:
        for relative in self.REQUIRED_ROLE_FILES:
            self.assertTrue((ROLE_DIR / relative).exists(), relative)

    def test_role_tasks_avoid_shell_module_blanket_ignore_errors_and_latest_state(self) -> None:
        for path in sorted((ROLE_DIR / "tasks").glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("ansible.builtin.shell:", text, path.name)
            self.assertNotIn("ignore_errors", text, path.name)
            self.assertNotIn("state: latest", text, path.name)

    def test_role_commands_always_declare_changed_semantics(self) -> None:
        for path in sorted((ROLE_DIR / "tasks").glob("*.yml")):
            tasks = yaml.safe_load(path.read_text(encoding="utf-8")) or []
            for task in tasks:
                if not isinstance(task, dict):
                    continue
                has_command = any(
                    isinstance(key, str) and key.startswith("ansible.builtin.command") for key in task
                )
                if has_command:
                    self.assertIn(
                        "changed_when",
                        task,
                        f"{path.name}: command task '{task.get('name')}' must declare changed_when",
                    )

    def test_safety_gates_cover_all_certification_flags(self) -> None:
        gates = (ROLE_DIR / "tasks" / "safety_gates.yml").read_text(encoding="utf-8")
        self.assertIn("os_tuning_irq_affinity_certified", gates)
        self.assertIn("os_tuning_numa_binding_certified", gates)
        self.assertIn("os_tuning_custom_kernel_certified", gates)

    def test_defaults_keep_high_risk_classes_uncertified(self) -> None:
        defaults = load_yaml(ROLE_DIR / "defaults" / "main.yml")
        self.assertFalse(defaults["os_tuning_irq_affinity_certified"])
        self.assertFalse(defaults["os_tuning_numa_binding_certified"])
        self.assertFalse(defaults["os_tuning_custom_kernel_certified"])
        self.assertFalse(defaults["os_tuning_kernel_drift_autoremediate"])
        self.assertLessEqual(defaults["os_tuning_hugepages_max_host_memory_pct"], 50)
        self.assertEqual("baseline", defaults["os_tuning_profile"])

    def test_role_file_paths_do_not_collide_with_base_os(self) -> None:
        defaults = load_yaml(ROLE_DIR / "defaults" / "main.yml")
        base_os_defaults = load_yaml(REPO_ROOT / "roles" / "base_os" / "defaults" / "main.yml")
        self.assertNotEqual(
            defaults["os_tuning_grub_dropin_path"],
            base_os_defaults.get("base_os_grub_dropin_path"),
        )
        self.assertIn("95-aihost-tuning.cfg", defaults["os_tuning_grub_dropin_path"])


class TelemetryCollectorTests(unittest.TestCase):
    def test_python_sources_compile_without_execution_side_effects(self) -> None:
        for source in (COLLECTOR_PATH, HELPER_PATH, ROLE_DIR / "files" / "pin_xe_irq_affinity.py"):
            py_compile.compile(str(source), doraise=True)

    def test_collector_avoids_shell_out_patterns(self) -> None:
        text = COLLECTOR_PATH.read_text(encoding="utf-8")
        self.assertNotIn("shell=True", text)
        self.assertNotIn("os.system", text)

    def test_collector_produces_all_evidence_sections_on_this_host(self) -> None:
        result = subprocess.run(
            [sys.executable, str(COLLECTOR_PATH)], capture_output=True, text=True, timeout=120, check=False
        )
        self.assertEqual(0, result.returncode, result.stderr)
        observed = json.loads(result.stdout)
        for section in ("numa", "interrupts", "cpu_power", "memory_policy", "hugepages", "io", "kernel"):
            self.assertIn(section, observed)
        self.assertIs(observed["simulated"], False)
        self.assertIsInstance(observed["kernel"]["running_release"], str)
        self.assertIsInstance(observed["kernel"]["gpu_memory"], dict)
        self.assertIsInstance(observed["interrupts"]["total_irq_lines"], int)

    def test_bracketed_choice_parses_active_thp_mode(self) -> None:
        module = load_module("collect_telemetry_under_test", COLLECTOR_PATH)
        self.assertEqual("always", module.bracketed_choice("[always] madvise never"))
        self.assertEqual("madvise", module.bracketed_choice("always [madvise] never"))
        self.assertIsNone(module.bracketed_choice("always madvise never"))

    def test_helper_exposes_validate_mode_interface(self) -> None:
        help_result = subprocess.run(
            [sys.executable, str(HELPER_PATH), "--help"], capture_output=True, check=False
        )
        self.assertEqual(0, help_result.returncode)
        self.assertIn(b"--validate", help_result.stdout)


class ValidationIntegrationTests(unittest.TestCase):
    def test_aggregator_knows_all_tuning_checks(self) -> None:
        aggregator = load_module("aggregate_validation_under_test", AGGREGATOR_PATH)
        for check_id in TUNING_CHECK_IDS:
            self.assertIn(check_id, aggregator.REQUIRED_CHECKS_SPEC, check_id)

    def test_validation_policy_lists_matching_check_ids(self) -> None:
        policy_ids = {
            item["id"] for item in load_yaml(REPO_ROOT / "policies" / "validation.yml")["required_checks"]
        }
        for check_id in TUNING_CHECK_IDS:
            self.assertIn(check_id, policy_ids, check_id)

    def test_inventory_selects_baseline_profile_with_feature_enabled(self) -> None:
        host_vars = load_yaml(REPO_ROOT / "inventory/production/host_vars/ai-p620-01.yml")
        self.assertEqual("baseline", host_vars["os_tuning_profile"])
        self.assertTrue(host_vars["features"]["os_tuning"])

    def test_site_playbook_includes_os_tuning_before_runtime_roles(self) -> None:
        site = (REPO_ROOT / "playbooks/site.yml").read_text(encoding="utf-8")
        tuning_position = site.find("name: os_tuning")
        pytorch_position = site.find("name: pytorch_xpu")
        vllm_position = site.find("name: vllm_xpu")
        self.assertGreater(tuning_position, -1)
        self.assertGreater(pytorch_position, tuning_position)
        self.assertGreater(vllm_position, pytorch_position)

    def test_read_only_paths_disable_mutations(self) -> None:
        for playbook in ("validate.yml", "drift-check.yml"):
            text = (REPO_ROOT / "playbooks" / playbook).read_text(encoding="utf-8")
            self.assertIn("os_tuning_apply_mutations: false", text, playbook)


if __name__ == "__main__":
    unittest.main()


class HugepagesParamContractTests(unittest.TestCase):
    """The generator and the allowlist must agree on kernel syntax (1G/2M, no B)."""

    def _patterns(self):
        defaults = load_yaml(ROLE_DIR / "defaults" / "main.yml")
        return defaults["os_tuning_allowed_boot_parameter_patterns"]

    def test_generated_hugepages_params_match_allowlist(self) -> None:
        import re

        patterns = self._patterns()
        generated = [
            "transparent_hugepage=always",
            "default_hugepagesz=1G",
            "hugepagesz=2M",
            "hugepages=512",
            "pcie_aspm.policy=performance",
            "pcie_aspm=off",
        ]
        for param in generated:
            self.assertTrue(
                any(re.match(str(p), param) for p in patterns),
                f"{param} generated by the role is rejected by its own allowlist",
            )

    def test_kernel_rejects_b_suffixed_sizes(self) -> None:
        import re

        patterns = self._patterns()
        for bad in ("default_hugepagesz=1GB", "hugepagesz=2MB"):
            self.assertFalse(
                any(re.match(str(p), bad) for p in patterns),
                f"{bad} is not valid kernel syntax but the allowlist accepts it",
            )

    def test_d5820_profile_manages_vfs_cache_pressure_and_aspm_off(self) -> None:
        profile = load_yaml(TUNING_DIR / "d5820_dual_b65.yml")["os_tuning"]
        assert profile["kernel"]["sysctl"]["vm.vfs_cache_pressure"] == 50
        assert "pcie_aspm=off" in profile["kernel"]["cmdline"]
        assert "pcie_aspm.policy=performance" not in profile["kernel"]["cmdline"]


class UnifiedMemoryProfileContractTests(unittest.TestCase):
    """The Strix Halo unified-memory candidate must move only the kernel window."""

    PROFILE = TUNING_DIR / "ms_s1_max_strix_halo_unified_memory.yml"
    MANAGED_PARAMS = ["amdgpu.gttsize=126976", "ttm.pages_limit=32505856"]

    def test_profile_is_a_kernel_only_candidate_derived_from_baseline(self) -> None:
        baseline = load_yaml(TUNING_DIR / "baseline.yml")
        candidate = load_yaml(self.PROFILE)
        self.assertEqual("candidate", candidate["state"])
        self.assertEqual("baseline", candidate["parent_baseline"])
        self.assertEqual(["kernel"], subsystem_deltas(candidate, baseline))
        self.assertEqual(self.MANAGED_PARAMS, candidate["os_tuning"]["kernel"]["cmdline"])

    def test_allowlist_accepts_only_numeric_unified_memory_values(self) -> None:
        import re

        defaults = load_yaml(ROLE_DIR / "defaults" / "main.yml")
        patterns = defaults["os_tuning_allowed_boot_parameter_patterns"]
        for param in self.MANAGED_PARAMS:
            self.assertTrue(
                any(re.match(str(pattern), param) for pattern in patterns),
                f"{param} would be rejected by the tuning allowlist",
            )
        for bad in ("amdgpu.gttsize=all", "ttm.pages_limit=unlimited", "amdgpu.gttsize="):
            self.assertFalse(
                any(re.match(str(pattern), bad) for pattern in patterns),
                f"{bad} is not a numeric memory window but the allowlist accepts it",
            )

    def test_iommu_policy_is_a_separate_experiment(self) -> None:
        candidate = load_yaml(self.PROFILE)
        params = candidate["os_tuning"]["kernel"]["cmdline"]
        self.assertFalse(
            any(param.startswith(("amd_iommu=", "iommu=")) for param in params),
            "IOMMU must stay out of the memory-only candidate",
        )

    def test_collector_records_memory_window_inputs(self) -> None:
        module = load_module("collect_telemetry_gpu_memory_under_test", COLLECTOR_PATH)
        snapshot = module.collect_gpu_memory()
        for key in ("amdgpu_gttsize_mb", "ttm_pages_limit", "gtt_total_bytes", "gtt_total_bytes_by_card"):
            self.assertIn(key, snapshot)


class CpuPowerHelperToleranceTests(unittest.TestCase):
    def test_missing_cpufreq_attributes_record_unavailable_not_failure(self) -> None:
        helper = load_module("set_cpu_power_under_test", HELPER_PATH)
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            cpu = Path(directory) / "cpu0"
            (cpu / "cpufreq").mkdir(parents=True)
            helper.online_cpus = lambda: [cpu]
            self.assertEqual(helper.apply_to_cpus("energy_performance_preference", "performance", False), 5)


def test_tuning_idempotency_exercises_disposable_enforcement():
    script = REPO_ROOT / "scripts/check-tuning-idempotency"
    # Never launch the legacy privileged localhost smoke from this regression.
    assert "os_tuning_enforcement.yml" in script.read_text()
    result = subprocess.run([str(script)], cwd=REPO_ROOT, text=True, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "first-run recap:" in result.stdout
    assert "second-run recap:" in result.stdout


def test_cpu_power_exit_priority(tmp_path, monkeypatch):
    import pytest

    helper = load_module("power", HELPER_PATH)
    cpu = tmp_path / "cpu0"
    freq = cpu / "cpufreq"
    freq.mkdir(parents=True)
    monkeypatch.setattr(helper, "online_cpus", lambda: [cpu])
    governor = freq / "scaling_governor"
    governor.write_text("powersave")
    args = ["power", "--governor", "performance", "--epp", "performance"]

    def run(*extra):
        monkeypatch.setattr(sys, "argv", args + list(extra))
        with pytest.raises(SystemExit) as result:
            helper.main()
        return result.value.code

    assert run("--validate") == 4
    assert run() == 3
    assert run() == 5
    (freq / "energy_performance_preference").write_text("balance_power")
    assert run() == 3
    assert run() == 0
    (freq / "energy_performance_preference").unlink()
    governor.unlink()
    governor.mkdir()
    assert run("--validate") == 1


def test_all_online_governors(tmp_path):
    collector = load_module("telemetry", COLLECTOR_PATH)
    (tmp_path / "online").write_text("0-1,3")
    for cpu, mode in [(0, "performance"), (1, "powersave")]:
        freq = tmp_path / f"cpu{cpu}/cpufreq"
        freq.mkdir(parents=True)
        (freq / "scaling_governor").write_text(mode)
    observed = collector.collect_cpu_power(tmp_path)["governors"]
    assert observed["cpu0"] == "performance" and observed["cpu1"] == "powersave"
    assert observed["cpu3"]["status"] == "unavailable"
    assert "cpu2" not in observed


def test_tuning_order_and_stable_numa():
    tasks = load_yaml(ROLE_DIR / "tasks/main.yml")
    includes = [task.get("ansible.builtin.include_tasks") for task in tasks]
    assert includes.index("kernel_drift.yml") < next(i for i, t in enumerate(tasks) if "ansible.builtin.apt" in t)
    assert includes.index("apply_thp.yml") < includes.index("refresh.yml") < includes.index("emit_checks.yml")
    assert includes.index("refresh.yml") < includes.index("persist_evidence.yml")
    baseline = next(t for t in tasks if "numa-fingerprint.txt" in t.get("ansible.builtin.copy", {}).get("dest", ""))
    assert baseline["ansible.builtin.copy"]["force"] is False


def test_hugepage_capacity_requires_observations():
    from jinja2 import Environment

    env = Environment()
    env.filters["bool"] = bool
    gate = load_yaml(ROLE_DIR / "tasks/safety_gates.yml")[0]["ansible.builtin.assert"]["that"]
    for memory, expected in [({}, False), (0, False), (8, False), (16, True)]:
        tuning = dict(config=dict(os_tuning=dict(hugepages=dict(enabled=True, size_kib=1048576, count=4))),
                      host_memory_gib=memory)
        assert all(env.compile_expression(expr)(tuning=tuning, os_tuning_hugepages_max_host_memory_pct=25)
                   for expr in gate) is expected


def test_empty_kernel_checksums_fail(tmp_path):
    validator = load_module("checksums", REPO_ROOT / "kernel/checksums/validate_checksums.py")
    manifest = tmp_path / "SHA256SUMS"
    for content in ("", "# no artifacts\n"):
        manifest.write_text(content)
        passed, failed, errors = validator.validate_checksums_file(manifest, tmp_path)
        assert not passed and failed and errors


def test_tuning_checks_from_live_values(tmp_path):
    import os

    emit = load_yaml(ROLE_DIR / "tasks/emit_checks.yml")[0]
    profile = load_yaml(TUNING_DIR / "baseline.yml")
    profile["os_tuning"]["cpu"]["governor"] = "performance"
    profile["os_tuning"]["hugepages"] = dict(enabled=True, size_kib=1048576, count=4)
    tasks = []
    for mode, sysctl, size, expected in [
        ("performance", 10, 1048576, "PASS"), ("powersave", 20, 2048, "FAIL"), (None, None, None, "NOT_TESTED")
    ]:
        observed = dict(cpu_power=dict(scaling_governor="performance", governors={"cpu0": "performance", "cpu1": mode}),
                        memory_policy=dict(live_sysctl={} if sysctl is None else {"vm.swappiness": sysctl}),
                        hugepages=dict(meminfo=dict(HugePages_Total=4, Hugepagesize=size, Hugepagesize_unit="kB"),
                                       transparent_hugepage_enabled_mode="never"), kernel=dict(running_release="test"))
        tasks.append({"ansible.builtin.set_fact": {"os_tuning_observed": observed}})
        tasks.append(emit)
        tasks.append({"ansible.builtin.assert": {"that": [
            f"os_tuning_checks.os_tuning_{key}.status == '{expected}'" for key in ("governor", "sysctl", "hugepages")]}})
    play = dict(hosts="localhost", gather_facts=False, connection="local", tasks=tasks,
                vars=dict(os_tuning_config=profile, os_tuning_managed_sysctl={"vm.swappiness": 10},
                          os_tuning_numa_stability="PASS"))
    path = tmp_path / "test.yml"
    path.write_text(yaml.safe_dump([play]))
    result = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", path], cwd=tmp_path,
                            env={**os.environ, "ANSIBLE_CACHE_PLUGIN": "memory", "ANSIBLE_BECOME": "false"},
                            timeout=30, text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_persistent_numa_drift_never_promotes_itself(tmp_path):
    import os

    main = load_yaml(ROLE_DIR / "tasks/main.yml")
    start = next(i for i, task in enumerate(main) if task["name"].startswith("Inspect previous NUMA"))
    tasks = main[start:-1]
    # Keep fixture ownership with the test runner.
    for key in ("owner", "group"):
        del tasks[-1]["ansible.builtin.copy"][key]
    plays = []
    for nodes, status in [(1, "first_observation"), (2, "FAIL"), (2, "FAIL"), (1, "PASS")]:
        observed = dict(numa=dict(numactl_hardware=dict(node_count=nodes), gpu_numa_nodes={}))
        check = {"ansible.builtin.assert": {"that": [f"os_tuning_numa_stability == '{status}'"]}}
        plays.append(dict(hosts="localhost", gather_facts=False, connection="local", tasks=tasks + [check],
                          vars=dict(os_tuning_work_dir=str(tmp_path), os_tuning_observed=observed)))
    path = tmp_path / "numa.yml"
    path.write_text(yaml.safe_dump(plays))
    result = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", path], cwd=tmp_path,
                            env={**os.environ, "ANSIBLE_CACHE_PLUGIN": "memory", "ANSIBLE_BECOME": "false"},
                            timeout=40, text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_power_helper_uses_kernel_online_set(tmp_path, monkeypatch):
    helper = load_module("power", HELPER_PATH)
    monkeypatch.setattr(helper, "Path", lambda _: tmp_path)
    for cpu in ("cpu0", "cpu2"):
        freq = tmp_path / cpu / "cpufreq"
        freq.mkdir(parents=True)
        (freq / "scaling_governor").write_text("performance")
    online = tmp_path / "online"
    online.write_text("0-1,3\n")
    assert helper.apply_to_cpus("scaling_governor", "performance", True) == 1
    assert helper.online_cpus() == [tmp_path / f"cpu{i}" for i in (0, 1, 3)]
    online.write_text("0,3-1")
    assert helper.apply_to_cpus("scaling_governor", "performance", True) == 1
    assert load_module("telemetry", COLLECTOR_PATH).collect_cpu_power(tmp_path)["governors"] == {}


def test_capacity_uses_exact_kernel_memory(monkeypatch):
    from jinja2 import Environment

    collector = load_module("telemetry", COLLECTOR_PATH)
    env = Environment()
    env.filters["bool"] = bool
    gate = load_yaml(ROLE_DIR / "tasks/safety_gates.yml")[0]["ansible.builtin.assert"]["that"]
    config = dict(os_tuning=dict(hugepages=dict(enabled=True, size_kib=1048576, count=4)))
    monkeypatch.setattr(collector, "read_int", lambda _: 0)
    for reading, expected in [
        ("16777216 kB", True), ("16777215 kB", False), ("16777216 B", False),
        ("unknown kB", False), ("", False), ("16777216 kB\nMemTotal: 16777216 kB", False),
    ]:
        monkeypatch.setattr(collector, "read_text", lambda path: (
            f"MemTotal: {reading}\n" if str(path) == "/proc/meminfo" else ""))
        memory = collector.collect_memory_policy()["host_memory_gib"]
        tuning = dict(config=config, host_memory_gib=memory)
        assert all(env.compile_expression(expr)(tuning=tuning, os_tuning_hugepages_max_host_memory_pct=25)
                   for expr in gate) is expected, reading


def test_single_power_change_survives_matching_attribute(tmp_path, monkeypatch):
    import pytest

    helper = load_module("power", HELPER_PATH)
    freq = tmp_path / "cpufreq"
    freq.mkdir()
    monkeypatch.setattr(helper, "online_cpus", lambda: [tmp_path])
    monkeypatch.setattr(sys, "argv", ["power", "--governor", "performance", "--epp", "performance"])
    attrs = [freq / "scaling_governor", freq / "energy_performance_preference"]
    for changed in attrs:
        for attr in attrs:
            attr.write_text("powersave" if attr == changed else "performance")
        with pytest.raises(SystemExit) as result:
            helper.main()
        assert result.value.code == 3
        assert changed.read_text().strip() == "performance"


def test_sysctl_readback_requires_exact_integer():
    from jinja2 import Environment

    verify = next(task for task in load_yaml(ROLE_DIR / "tasks/apply_memory.yml")
                  if task["name"].startswith("Verify active sysctl"))
    failed = Environment().compile_expression(verify["failed_when"])
    for output, rc, target, reject in [
        ("0", 0, 0, False), ("10\n", 0, 10, False), ("0", 1, 0, True),
        ("", 0, 0, True), ("unknown", 0, 0, True), ("10.5", 0, 10, True),
    ]:
        assert failed(os_tuning_sysctl_active=dict(stdout=output, rc=rc),
                      item=dict(value=target)) is reject, output


def test_epp_requires_known_online_cpus(tmp_path, monkeypatch):
    helper = load_module("power", HELPER_PATH)
    monkeypatch.setattr(helper, "Path", lambda _: tmp_path)
    attribute = "energy_performance_preference"
    freq = tmp_path / "cpu0/cpufreq"
    freq.mkdir(parents=True)
    online = tmp_path / "online"
    for validate in (True, False):
        online.unlink(missing_ok=True)
        assert helper.apply_to_cpus(attribute, "performance", validate) == 1
        online.write_text("0,3-1")
        assert helper.apply_to_cpus(attribute, "performance", validate) == 1
        assert not (freq / attribute).exists()
        online.write_text("0")
        assert helper.apply_to_cpus(attribute, "performance", validate) == 5


def test_boot_reservation_matches_capacity_check(tmp_path):
    import os

    gate = load_yaml(ROLE_DIR / "tasks/safety_gates.yml")[0]
    tasks = []
    for enabled, arg, valid in [
        (False, "transparent_hugepage=never", True),
        (False, "hugepages=99999", False),
        (True, "hugepages=4", True),
        (True, "hugepagesz=2M", True),
        (True, "default_hugepagesz=2M", True),
        (True, "hugepages=99999", False),
        (True, "hugepagesz=1G", False),
        (True, "default_hugepagesz=1G", False),
    ]:
        profile = dict(hugepages=dict(enabled=enabled, size_kib=2048, count=4), kernel=dict(cmdline=[arg]))
        tasks.append({"ansible.builtin.set_fact": {"os_tuning_config": {"os_tuning": profile}}})
        tasks.append(dict(gate, register="decision", ignore_errors=True))
        tasks.append({"ansible.builtin.assert": {"that": [f"(decision is succeeded) == {valid}"]}})
    play = dict(hosts="localhost", gather_facts=False, connection="local", tasks=tasks,
                vars=dict(os_tuning_observed=dict(memory_policy=dict(host_memory_gib=16)),
                          os_tuning_hugepages_max_host_memory_pct=25))
    path = tmp_path / "capacity.yml"
    path.write_text(yaml.safe_dump([play]))
    result = subprocess.run([REPO_ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", path], cwd=tmp_path,
                            env={**os.environ, "ANSIBLE_CACHE_PLUGIN": "memory", "ANSIBLE_BECOME": "false"},
                            timeout=40, text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr
