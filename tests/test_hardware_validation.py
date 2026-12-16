import importlib.util
import json
from pathlib import Path

import pytest
import subprocess
import yaml


ROOT = Path(__file__).parents[1]
MODULE_PATH = ROOT / "roles/hardware_validation/files/classify_hardware.py"
COLLECTOR_PATH = ROOT / "roles/hardware_inventory/files/collect_hardware.py"


def load_classifier():
    spec = importlib.util.spec_from_file_location("classify_hardware", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_hardware", COLLECTOR_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("fixture", "status", "rule"),
    [
        ("healthy", "pass", None),
        ("gpu_count", "blocking", "gpu_count"),
        ("rebar_missing", "blocking", "resizable_bar_enabled"),
        ("level_zero_missing", "blocking", "level_zero_detected"),
        ("pcie_degraded", "blocking", "pcie_link_health"),
        ("gpu_model", "blocking", "gpu_model_match"),
        ("vram_mismatch", "blocking", "gpu_memory"),
        ("single_drm_node", "blocking", "dual_bdf_correlation"),
        ("single_level_zero", "blocking", "dual_bdf_correlation"),
    ],
)
def test_fixture_classification(fixture, status, rule):
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / f"tests/fixtures/hardware/{fixture}.json").read_text())
    result = classifier.classify(profile, observed)
    assert result["simulated"] is True
    assert result["physical_acceptance"] is False
    assert result["status"] == status
    if rule:
        assert any(c["rule"] == rule and c["severity"] == "blocking" for c in result["checks"])


@pytest.mark.parametrize(
    ("fixture", "status", "rule"),
    [
        ("d5820_healthy", "pass", None),
        ("d5820_p4000", "warning", "unexpected_gpu_devices"),
    ],
)
def test_d5820_fixture_classification(fixture, status, rule):
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/d5820_dual_b65.yml").read_text())
    observed = json.loads((ROOT / f"tests/fixtures/hardware/{fixture}.json").read_text())
    result = classifier.classify(profile, observed)
    assert result["simulated"] is True
    assert result["physical_acceptance"] is False
    assert result["status"] == status
    if rule:
        assert any(c["rule"] == rule and c["status"] == "fail" and c["severity"] == "warning"
                   for c in result["checks"])


def test_unexpected_gpu_warns_but_approved_pair_still_passes():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/d5820_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/d5820_p4000.json").read_text())
    result = classifier.classify(profile, observed)
    for blocking_rule in ("gpu_count", "gpu_model_match", "gpu_memory", "level_zero_detected",
                          "dual_bdf_correlation", "resizable_bar_enabled", "pcie_link_health"):
        check = next(item for item in result["checks"] if item["rule"] == blocking_rule)
        assert check["status"] == "pass", blocking_rule
    assert result["status"] == "warning"
    assert result["physical_acceptance"] is False


def test_d5820_rebar_disabled_fails_closed():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/d5820_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/d5820_healthy.json").read_text())
    observed["pci"][0]["rebar_enabled"] = False
    result = classifier.classify(profile, observed)
    assert result["status"] == "blocking"
    assert any(c["rule"] == "resizable_bar_enabled" and c["status"] == "fail" and c["severity"] == "blocking"
               for c in result["checks"])


def test_width_uses_physical_slot_capability():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["pci"][0].update({"slot_width": 8, "current_width": 8})
    result = classifier.classify(profile, observed)
    assert not any(c["rule"] == "pcie_link_health" and c["severity"] == "blocking" for c in result["checks"])


def test_unknown_psu_is_informational():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["power_supplies"] = []
    result = classifier.classify(profile, observed)
    assert any(c["rule"] == "psu_inventory" and c["severity"] == "informational" for c in result["checks"])


def test_role_commands_are_read_only_and_never_report_changed():
    tasks = yaml.safe_load((ROOT / "roles/hardware_inventory/tasks/main.yml").read_text())
    command_tasks = [task for task in tasks if "ansible.builtin.command" in task]
    assert command_tasks
    assert all(task.get("changed_when") is False for task in command_tasks)
    assert all("ignore_errors" not in task for task in command_tasks)


@pytest.mark.parametrize("role_name", ["hardware_inventory", "hardware_validation"])
def test_install_parent_exists_before_executable_copy(role_name):
    tasks = yaml.safe_load((ROOT / f"roles/{role_name}/tasks/main.yml").read_text())
    executable_copy_index = next(
        index for index, task in enumerate(tasks)
        if task.get("ansible.builtin.copy", {}).get("mode") == "0755"
    )
    parent_index = next(
        index for index, task in enumerate(tasks)
        if task.get("ansible.builtin.file", {}).get("state") == "directory"
        and "install_dir" in str(task.get("ansible.builtin.file", {}).get("path"))
    )
    assert parent_index < executable_copy_index


def test_classifier_writes_required_machine_readable_evidence(tmp_path):
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(json.dumps(profile))
    result = subprocess.run(
        [str(MODULE_PATH), "--profile", str(profile_path), "--observed",
         str(ROOT / "tests/fixtures/hardware/healthy.json"), "--output-dir", str(tmp_path)],
        check=False, capture_output=True, text=True,
    )
    assert result.returncode == 0
    for name in ("hardware.json", "pci.json", "memory.json", "storage.json", "firmware.json"):
        document = json.loads((tmp_path / name).read_text())
        assert document["simulated"] is True
        assert "expected" in document and "observed" in document
        assert {"severity", "status", "rationale"} <= document.keys()


def test_collector_has_no_simulation_mode_and_requires_core_sources():
    source = (ROOT / "roles/hardware_inventory/files/collect_hardware.py").read_text()
    assert "argparse" not in source
    for command in ("lspci", "lsblk", "ip"):
        assert f'["{command}"' in source
    assert '"simulated": False' in source


def test_realistic_lspci_parser_uses_explicit_link_fields_and_slot_width():
    collector = load_collector()
    pci = collector.parse_lspci(
        (ROOT / "tests/fixtures/hardware/lspci_b65.txt").read_text(),
        (ROOT / "tests/fixtures/hardware/dmidecode_slots.txt").read_text(),
    )
    assert pci[0]["bdf"] == "0000:41:00.0"
    assert pci[0]["vendor_id"] == "8086"
    assert pci[0]["device_id"] == "e222"
    assert pci[0]["device_max_generation"] == 5
    assert pci[0]["device_max_width"] == 16
    assert pci[0]["current_generation"] == 4
    assert pci[0]["current_width"] == 16
    assert pci[0]["slot_width"] == 16
    assert pci[0]["bar_sizes_gib"] == [32.0]
    assert pci[0]["rebar_enabled"] is True
    assert pci[0]["kernel_driver"] == "xe"
    assert pci[1]["kernel_driver"] == "xe"
    # AER counters are captured best-effort; absent sysfs on CI records clearly.
    assert pci[0]["aer_counters"]["status"] == "unavailable"
    assert "no AER sysfs attributes" in pci[0]["aer_counters"]["reason"]
    assert pci[1]["slot_width"] == 8
    assert pci[1]["current_width"] == 8


def test_realistic_level_zero_parser_reports_bdf_and_vram_not_bar():
    collector = load_collector()
    devices = collector.parse_level_zero((ROOT / "tests/fixtures/hardware/zeinfo_b65.json").read_text())
    assert [item["bdf"] for item in devices] == ["0000:41:00.0", "0000:61:00.0"]
    assert all(item["memory_gib"] == 32 for item in devices)
    assert all(item["memory_source"] == "level_zero_global_memory" for item in devices)


def test_unknown_vram_and_unbound_level_zero_cannot_pass():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["level_zero_devices"][0]["memory_gib"] = None
    observed["level_zero_devices"][1]["bdf"] = "0000:ff:00.0"
    result = classifier.classify(profile, observed)
    assert result["status"] == "blocking"
    assert result["physical_acceptance"] is False


def test_above4g_unknown_is_not_tested_not_inferred_from_bar():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["firmware"]["above_4g_decoding"] = {"value": None, "source": "not exposed", "confidence": "unknown"}
    result = classifier.classify(profile, observed)
    check = next(item for item in result["checks"] if item["rule"] == "above_4g_decoding_enabled")
    assert check["status"] == "not_tested"
    assert result["status"] == "not_tested"
    assert result["physical_acceptance"] is False


def test_required_unproven_prerequisite_exits_nonzero(tmp_path):
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["firmware"]["above_4g_decoding"] = {
        "value": None, "source": "not exposed", "confidence": "unknown"
    }
    profile_path, observed_path = tmp_path / "profile.json", tmp_path / "observed.json"
    profile_path.write_text(json.dumps(profile))
    observed_path.write_text(json.dumps(observed))
    process = subprocess.run(
        [str(MODULE_PATH), "--profile", str(profile_path), "--observed", str(observed_path),
         "--output-dir", str(tmp_path / "evidence")],
        check=False, capture_output=True, text=True,
    )
    assert process.returncode == 3
    assert json.loads(process.stdout)["status"] == "not_tested"


def test_gen3_blocks_even_if_device_claims_gen3_maximum():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["pci"][0].update({"device_max_generation": 3, "current_generation": 3})
    result = classifier.classify(profile, observed)
    check = next(item for item in result["checks"] if item["rule"] == "pcie_link_health")
    assert check["status"] == "fail"
    assert check["severity"] == "blocking"


def test_gpu_identity_must_bind_to_same_pci_bdf():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["pci"][1]["device_id"] = "ffff"
    result = classifier.classify(profile, observed)
    check = next(item for item in result["checks"] if item["rule"] == "gpu_model_match")
    assert check["status"] == "fail"


def test_successful_live_observation_grants_commissioning_acceptance():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["simulated"] = False
    result = classifier.classify(profile, observed)
    assert result["status"] == "pass"
    assert result["physical_acceptance"] is True


def test_bijective_correlation_accepts_healthy_two_device_mapping():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    result = classifier.classify(profile, observed)
    assert result["status"] == "pass"
    corr_check = next(c for c in result["checks"] if c["rule"] == "dual_bdf_correlation")
    assert corr_check["status"] == "pass"
    assert len(corr_check["observed"]) == 2
    for dev in corr_check["observed"]:
        assert dev["pci_bdf"] in ("0000:41:00.0", "0000:61:00.0")
        assert dev["drm_card"].startswith("/dev/dri/card")
        assert dev["render_node"].startswith("/dev/dri/renderD")
        assert dev["level_zero_uuid"] is not None
        assert dev["xpu_ordinal"] in (0, 1, "xpu:0", "xpu:1")


def test_bijective_correlation_rejects_duplicate_render_nodes():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["gpus"][1]["render_node"] = observed["gpus"][0]["render_node"]
    result = classifier.classify(profile, observed)
    assert result["status"] == "blocking"
    corr_check = next(c for c in result["checks"] if c["rule"] == "dual_bdf_correlation")
    assert corr_check["status"] == "fail"
    assert corr_check["severity"] == "blocking"


def test_collector_discovers_drm_and_correlates_level_zero(tmp_path, monkeypatch):
    collector = load_collector()
    bdf = "0000:41:00.0"
    sysfs_bdf_drm = tmp_path / "sys/bus/pci/devices" / bdf / "drm"
    sysfs_bdf_drm.mkdir(parents=True)
    (sysfs_bdf_drm / "card0").mkdir()
    (sysfs_bdf_drm / "renderD128").mkdir()

    original_path = collector.Path
    monkeypatch.setattr(collector, "Path", lambda *parts: tmp_path / original_path(*parts).relative_to("/") if str(parts[0]).startswith("/sys") else original_path(*parts))
    card, render = collector.collect_drm_nodes(bdf)
    assert card == "/dev/dri/card0"
    assert render == "/dev/dri/renderD128"



def test_ms_s1_max_healthy_passes_rocm_backend():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/ms_s1_max_strix_halo.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/ms_s1_max_healthy.json").read_text())
    result = classifier.classify(profile, observed)
    assert result["status"] == "pass"
    assert result["physical_acceptance"] is False  # simulated
    assert not any(
        c["rule"] in ("level_zero_detected", "dual_bdf_correlation") and c["status"] == "fail"
        for c in result["checks"]
    )
    pcie = next(c for c in result["checks"] if c["rule"] == "pcie_link_health")
    assert pcie["status"] == "not_applicable"
    assert "unified memory" in pcie["rationale"]


def test_ms_s1_max_missing_npu_blocks():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/ms_s1_max_strix_halo.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/ms_s1_max_npu_missing.json").read_text())
    result = classifier.classify(profile, observed)
    assert result["status"] == "blocking"
    assert any(
        c["rule"] in ("rocm_npu_agent", "npu_device_node") and c["severity"] == "blocking"
        for c in result["checks"]
    )


def test_d5820_healthy_still_uses_level_zero_path():
    classifier = load_classifier()
    profile = yaml.safe_load((ROOT / "profiles/hardware/d5820_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/d5820_healthy.json").read_text())
    result = classifier.classify(profile, observed)
    assert result["status"] == "pass"
    assert any(c["rule"] == "level_zero_detected" for c in result["checks"])


@pytest.mark.parametrize("case", ["missing_flag", "numeric_flag", "duplicate", "uuid_conflict", "ordinal_missing",
                                  "pci_duplicate_uuid", "pci_duplicate_ordinal",
                                  "gpu_alias", "pci_alias", "raw_alias", "compact_duplicate",
                                  "ordinal_alias", "ordinal_negative", "ordinal_range", "no_source", "low_confidence"])
def test_incomplete_or_conflicting_observations_cannot_commission(case):
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["simulated"] = False
    devices = observed["level_zero_devices"]
    if case == "missing_flag":
        del observed["simulated"]
    elif case == "numeric_flag":
        observed["simulated"] = 0
    elif case in ("pci_duplicate_uuid", "pci_duplicate_ordinal"):
        first = observed["pci"][0]
        conflict = {"level_zero_uuid": "different"} if case == "pci_duplicate_uuid" else {"xpu_ordinal": 1}
        observed["pci"].insert(0, dict(first, vendor_id="ffff", **conflict))
    elif case == "compact_duplicate":
        duplicate = devices[0]["uuid"].replace("-", "")
        for record in (devices[1], observed["gpus"][1], observed["pci"][1]):
            record["level_zero_uuid"] = duplicate
        devices[1]["uuid"] = duplicate
    elif case == "duplicate":
        for key in ("uuid", "level_zero_uuid"):
            devices[1][key] = devices[0][key]
    elif case == "uuid_conflict":
        devices[1]["uuid"] = "different"
    elif case in ("gpu_alias", "pci_alias", "raw_alias"):
        record = {"gpu_alias": observed["gpus"], "pci_alias": observed["pci"], "raw_alias": devices}[case][0]
        record.pop("level_zero_uuid", None)
        record["deviceUUID"] = "different"
    elif case == "ordinal_missing":
        for device in observed["pci"] + observed["gpus"]:
            device.pop("xpu_ordinal", None)
    elif case == "ordinal_alias":
        observed["gpus"][1]["xpu_ordinal"] = "xpu:0"
    elif case == "ordinal_negative":
        for group in ("gpus", "pci"):
            for index, device in enumerate(observed[group]):
                device["xpu_ordinal"] = -1 - index
    elif case == "ordinal_range":
        observed["gpus"][1]["xpu_ordinal"] = 2
    elif case == "no_source":
        observed["firmware"]["above_4g_decoding"] = {"value": True}
    else:
        observed["firmware"]["above_4g_decoding"]["confidence"] = "unknown"
    result = load_classifier().classify(profile, observed)
    assert result["physical_acceptance"] is False
    assert result["status"] in ("blocking", "not_tested")


def test_rebar_uses_all_current_sizes():
    text = (ROOT / "tests/fixtures/hardware/lspci_b65.txt").read_text()
    text = text.replace("BAR 2:", "BAR 0: current size: 256MB, supported: 32GB\n\t\tBAR 2:")
    collector = load_collector()
    assert collector.parse_lspci(text, "")[0]["rebar_enabled"] is True
    assert collector.parse_lspci(text.replace("current size: 32GB", "current size: 8GB"), "")[0]["rebar_enabled"] is False


def test_integrated_gpu_link_exemption():
    collector = load_collector()
    text = "0000:bd:00.0 VGA compatible controller [0300]: AMD [1002:1586]\n Kernel driver in use: amdgpu"
    with pytest.raises(RuntimeError):
        collector.parse_lspci(text, "")
    profile = yaml.safe_load((ROOT / "profiles/hardware/ms_s1_max_strix_halo.yml").read_text())
    pci = collector.parse_lspci(text, "", profile)
    assert pci[0]["current_width"] is None
    with pytest.raises(RuntimeError):
        collector.parse_lspci(text.replace("1002:1586", "8086:e222"), "", profile)


def test_driver_provenance_uses_bound_module(monkeypatch):
    collector = load_collector()
    pci = [{"kernel_driver": "amdgpu"}]
    calls = []
    monkeypatch.setattr(collector, "run", lambda command, required: calls.append(command) or "6.17\n")
    assert collector.driver_provenance(pci) == {"name": "amdgpu", "version": "6.17"}
    assert calls == [["modinfo", "-F", "version", "amdgpu"]]
    assert collector.driver_provenance(pci + [{}]) == {"name": None, "version": None}
    assert collector.driver_provenance([]) == {"name": None, "version": None}


def test_level_zero_parser_preserves_identity_conflicts():
    collector = load_collector()
    device = {"pci_bdf": "0000:41:00.0", "global_memory_size": 32 << 30, "uuid": "first", "device_id": 0}
    with pytest.raises(ValueError, match="conflicting"):
        collector.parse_level_zero(json.dumps([device, dict(device, uuid="second")]))
    with pytest.raises(ValueError, match="conflicting"):
        collector.parse_level_zero(json.dumps([dict(device, device_uuid="second")]))
    with pytest.raises(ValueError, match="ordinal"):
        collector.parse_level_zero(json.dumps([dict(device, device_id=False)]))


def test_warning_preserves_evidence_and_fails_cli(tmp_path):
    profile = yaml.safe_load((ROOT / "profiles/hardware/d5820_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/d5820_p4000.json").read_text())
    observed["simulated"] = False
    (tmp_path / "profile").write_text(json.dumps(profile))
    (tmp_path / "observed").write_text(json.dumps(observed))
    result = subprocess.run([MODULE_PATH, "--profile", "profile", "--observed", "observed",
                             "--output-dir", "."], cwd=tmp_path, capture_output=True, text=True, timeout=10)
    report = json.loads(result.stdout)
    assert report["status"] == "warning" and report["physical_acceptance"] is False
    assert json.loads((tmp_path / "hardware.json").read_text())["severity"] == "warning"
    assert result.returncode != 0


def test_commission_requires_physical_result_before_writes(tmp_path):
    plays = yaml.safe_load((ROOT / "playbooks/commission.yml").read_text())
    tasks = next(play["tasks"] for play in plays if "gpu_validation" in play["tags"])
    first_write = next(i for i, task in enumerate(tasks) if "ansible.builtin.copy" in task)
    gate = next(task for task in tasks[:first_write] if "ansible.builtin.assert" in task)
    accepted = dict(status="pass", simulated=False, physical_acceptance=True)
    cases = [accepted, dict(accepted, simulated=True), dict(accepted, physical_acceptance=False),
             dict(accepted, status="warning"), dict(accepted, simulated=0)]
    results = [{"rc": 0, "stdout": json.dumps(case)} for case in cases]
    for invalid in ({"rc": False}, {"rc": 1}, {"failed": True}, {"skipped": True}):
        results.append({**results[0], **invalid})
    check = {**gate, "loop": results, "register": "attempts", "ignore_errors": True,
             "vars": {**gate["vars"], "hardware_validation_result": "{{ item }}"}}
    verify = {"ansible.builtin.assert": {"that": [
        "attempts.results | map(attribute='failed') | list == [false, true, true, true, true, true, true, true, true]"]}}
    local = tmp_path / "gate.yml"
    local.write_text(yaml.safe_dump([dict(hosts="localhost", gather_facts=False, tasks=[check, verify])]))
    result = subprocess.run([ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local],
                            cwd=tmp_path, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_missing_provenance_persists_blocking_hardware_evidence(tmp_path):
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    del observed["simulated"]
    (tmp_path / "observed").write_text(json.dumps(observed))
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    (tmp_path / "profile").write_text(json.dumps(profile))
    result = subprocess.run([MODULE_PATH, "--profile", "profile", "--observed", "observed",
                             "--output-dir", "."], cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert result.returncode == 2
    evidence = json.loads((tmp_path / "hardware.json").read_text())
    assert evidence["status"] == "fail" and evidence["severity"] == "blocking"
    assert any(check["rule"] == "simulation_provenance" for check in evidence["checks"])


@pytest.mark.parametrize("usable_gib, expected", [(61.22, "pass"), (60, "pass"), (68, "pass"),
                                                  (59.99, "warning"), (68.01, "warning"), (32, "warning")])
def test_d5820_installed_memory(usable_gib: float, expected: str) -> None:
    profile = yaml.safe_load((ROOT / "profiles/hardware/d5820_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/d5820_healthy.json").read_text())
    observed["memory"]["total_gib"] = usable_gib
    observed["power_supplies"] = []
    result = load_classifier().classify(profile, observed)
    checks = {row["rule"]: row for row in result["checks"]}
    assert result["status"] == expected
    assert checks["memory_capacity"]["status"] == ("pass" if expected == "pass" else "fail")
    assert checks["psu_inventory"]["status"] == "not_tested"
    assert result["physical_acceptance"] is False


@pytest.mark.parametrize("source,accepted", [
    ("not exposed by Linux sources", False),
    ("  Not  Exposed  ", False),
    ("bios_setup_export", True),
])
def test_firmware_source_markers(source, accepted):
    profile = yaml.safe_load((ROOT / "profiles/hardware/p620_dual_b65.yml").read_text())
    observed = json.loads((ROOT / "tests/fixtures/hardware/healthy.json").read_text())
    observed["simulated"] = False
    observed["firmware"]["above_4g_decoding"]["source"] = source
    result = load_classifier().classify(profile, observed)
    assert result["physical_acceptance"] is accepted
    if not accepted:
        assert result["status"] == "not_tested"


@pytest.mark.parametrize("override", ["hardware_validation_result", "hardware_report", None])
def test_commission_requires_fresh_hardware_evidence(tmp_path, override):
    import os

    plays = yaml.safe_load((ROOT / "playbooks/commission.yml").read_text())
    play = next(play for play in plays if "gpu_validation" in play["tags"])
    play.update(hosts="localhost", connection="local", gather_facts=False, vars={"rocm_install_enabled": True})
    accepted = dict(status="pass", simulated=False, physical_acceptance=True)
    observed = dict(accepted, simulated=True, physical_acceptance=False) if override else accepted
    for role in ("hardware_inventory", "hardware_validation"):
        folder = tmp_path / "roles" / role / "tasks"
        folder.mkdir(parents=True)
        tasks = [] if role == "hardware_inventory" else [
            {"ansible.builtin.set_fact": {"hardware_validation_result": {"rc": 0, "stdout": json.dumps(observed)}}}]
        (folder / "main.yml").write_text(yaml.safe_dump(tasks))
    extra = {"hardware_validation_result": {"rc": 0, "stdout": json.dumps(accepted)}, "hardware_report": accepted}
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    receipts = [checkpoints / f"{name}.json" for name in ("gpu_validation", "phase1_acceptance")]
    for path in receipts:
        path.write_text('{"status":"pass","stale":true}')
    local = tmp_path / "attempt.yml"
    (tmp_path / "commission").mkdir()
    for path, text in [(local, yaml.safe_dump([play])),
                       (tmp_path / "commission/begin.yml", (ROOT / "playbooks/commission/begin.yml").read_text())]:
        path.write_text(text.replace("/var/lib/local-ai/evidence/checkpoints", str(checkpoints))
                        .replace("owner: root", "owner: null").replace("group: root", "group: null"))
    result = subprocess.run([ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", local, "--tags", "gpu_validation",
                             "-e", json.dumps({override: extra[override]} if override else {})],
                            cwd=tmp_path, capture_output=True, text=True, timeout=40,
                            env={**os.environ, "ANSIBLE_BECOME": "false", "ANSIBLE_CACHE_PLUGIN": "memory"})
    assert (result.returncode != 0) == bool(override), result.stdout + result.stderr
    for path in receipts:
        record = json.loads(path.read_text())
        expected = "pass" if path == receipts[0] else "platform_accepted_engines_deferred"
        assert "stale" not in record and record["status"] == ("not_tested" if override else expected)
