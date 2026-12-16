import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
COLLECTOR_PATH = ROOT / "roles/hardware_inventory/files/collect_hardware.py"

ROCMINFO_STRIX_HALO = """\
ROCk module version 6.14.14 is loaded
=====================
HSA System Attributes
=====================
Runtime Version:         1.18
==========
HSA Agents
==========
*******
Agent 1
*******
  Name:                    AMD RYZEN AI MAX+ 395 w/ Radeon 8060S
  Uuid:                    CPU-XX
  Marketing Name:          AMD RYZEN AI MAX+ 395 w/ Radeon 8060S
  Vendor Name:             CPU
  Device Type:             CPU
  Pool Info:
    Pool 1
      Segment:                 GLOBAL; FLAGS: FINE GRAINED
      Size:                    64288768(0x3d4f000) KB
    Pool 2
      Segment:                 GLOBAL; FLAGS: EXTENDED FINE GRAINED
      Size:                    64288768(0x3d4f000) KB
*******
Agent 2
*******
  Name:                    gfx1151
  Uuid:                    GPU-XX
  Marketing Name:          AMD Radeon Graphics
  Vendor Name:             AMD
  Device Type:             GPU
  Pool Info:
    Pool 1
      Segment:                 GLOBAL; FLAGS: COARSE GRAINED
      Size:                    64288768(0x3d4f000) KB
    Pool 2
      Segment:                 GROUP
      Size:                    64(0x40) KB
*******
Agent 3
*******
  Name:                    aie2p
  Uuid:                    AIE-XX
  Marketing Name:          RyzenAI-npu5
  Vendor Name:             AMD
  Device Type:             DSP
  Pool Info:
    Pool 1
      Segment:                 GLOBAL; FLAGS: KERNARG, COARSE GRAINED
      Size:                    65536(0x10000) KB
*** Done ***
"""

PROC_MODULES = (
    "amdgpu 20000000 45 - Live 0x0000000000000000\n"
    "amdxdna 143360 0 - Live 0x0000000000000000\n"
)


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_hardware", COLLECTOR_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fake_run(outputs):
    def _run(command, required=True):
        return outputs.get(command[0], "")
    return _run


def test_strix_halo_rocm_agents_and_npu_collected(tmp_path):
    collector = load_collector()
    modules = tmp_path / "modules"
    modules.write_text(PROC_MODULES)
    node = tmp_path / "accel0"
    node.touch()

    result = collector.collect_amd_observations(
        run_fn=fake_run({"rocminfo": ROCMINFO_STRIX_HALO}),
        proc_modules=modules,
        device_node=str(node),
    )

    agents = {a["name"]: a for a in result["rocm"]["agents"]}
    assert [a["name"] for a in result["rocm"]["agents"]] == [
        "AMD RYZEN AI MAX+ 395 w/ Radeon 8060S", "gfx1151", "aie2p"]
    assert agents["gfx1151"]["device_type"] == "GPU"
    assert agents["gfx1151"]["memory_gib"] == 61.3
    assert agents["gfx1151"]["marketing_name"] == "AMD Radeon Graphics"
    assert agents["aie2p"]["device_type"] == "DSP"
    assert "memory_gib" not in agents["aie2p"]
    assert agents["aie2p"]["marketing_name"] == "RyzenAI-npu5"
    assert agents["AMD RYZEN AI MAX+ 395 w/ Radeon 8060S"]["device_type"] == "CPU"
    assert result["npu"] == {
        "kernel_module_loaded": True,
        "device_node": str(node),
        "device_node_exists": True,
    }


def test_npu_module_falls_back_to_lsmod_and_missing_node(tmp_path):
    collector = load_collector()
    result = collector.collect_amd_observations(
        run_fn=fake_run({
            "rocminfo": ROCMINFO_STRIX_HALO,
            "lsmod": "Module Size Used by\namdxdna 143360 0\n",
        }),
        proc_modules=tmp_path / "missing_modules",
        device_node=str(tmp_path / "no_accel"),
    )
    assert result["npu"]["kernel_module_loaded"] is True
    assert result["npu"]["device_node_exists"] is False


def test_nothing_added_when_rocm_and_npu_absent(tmp_path):
    collector = load_collector()
    result = collector.collect_amd_observations(
        run_fn=fake_run({"lsmod": "Module Size Used by\nxe 1 0\n"}),
        proc_modules=tmp_path / "missing_modules",
        device_node=str(tmp_path / "no_accel"),
    )
    assert result == {}


def test_parse_rocminfo_empty_text():
    assert load_collector().parse_rocminfo("") == []


def strix_profile():
    return yaml.safe_load((ROOT / "profiles/hardware/ms_s1_max_strix_halo.yml").read_text())


@pytest.mark.parametrize("controller", ["Display controller", "3D controller"])
def test_integrated_gpu_without_link_fields(monkeypatch, controller):
    collector = load_collector()
    monkeypatch.setattr(collector, "collect_drm_nodes", lambda bdf: (None, None))
    monkeypatch.setattr(collector, "collect_aer", lambda bdf: {})
    monkeypatch.setattr(collector, "run", fake_run({"modinfo": "6.17"}))
    text = f"""0000:ff:00.0 {controller} [0302]: AMD [1002:1586]
    Kernel driver in use: amdgpu
    BAR 0: current size: 256MB
    BAR 2: current size: 16GB"""
    pci = collector.parse_lspci(text, "", strix_profile())
    assert len(pci) == 1 and pci[0]["current_width"] is None
    assert pci[0]["rebar_enabled"] is True
    assert collector.driver_provenance(pci) == {"name": "amdgpu", "version": "6.17"}
    with pytest.raises(RuntimeError, match="PCIe link"):
        collector.parse_lspci(text.replace("1586", "1234"), "", strix_profile())


@pytest.mark.parametrize("kind", ["DSP", "CPU", "GPU", None, "mixed", "missing_type",
                                  "conflicting_types", "spaced_types", "spaced_name",
                                  "cpu_first", "dsp_first"])
def test_npu_identity_requires_dsp(kind):
    path = ROOT / "roles/hardware_validation/files/classify_hardware.py"
    spec = importlib.util.spec_from_file_location("classify_hardware", path)
    classifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(classifier)
    observed = json.loads((ROOT / "tests/fixtures/hardware/ms_s1_max_healthy.json").read_text())
    observed["simulated"] = False
    agent = next(a for a in observed["rocm"]["agents"] if a["name"] == "aie2p")
    if kind in ("missing_type", "conflicting_types", "spaced_types"):
        raw = ROCMINFO_STRIX_HALO + "*******\nAgent 4\n*******\n  Name: aie2p\n"
        if kind == "spaced_types":
            raw += "  Device Type: DSP\n  Device Type : CPU\n"
        if kind == "conflicting_types":
            raw += "  Device Type: DSP\n  Device Type: CPU\n"
        observed["rocm"]["agents"] = load_collector().parse_rocminfo(raw)
    elif kind in ("cpu_first", "dsp_first"):
        names = ("cpu", "aie2p") if kind == "cpu_first" else ("aie2p", "cpu")
        raw = ROCMINFO_STRIX_HALO + "*******\nAgent 4\n*******\n"
        raw += f"  Name: {names[0]}\n  Name : {names[1]}\n  Device Type: DSP\n"
        observed["rocm"]["agents"] = load_collector().parse_rocminfo(raw)
    elif kind == "spaced_name":
        raw = ROCMINFO_STRIX_HALO + "*******\nAgent 4\n*******\n  Name : aie2p\n  Device Type: CPU\n"
        observed["rocm"]["agents"] = load_collector().parse_rocminfo(raw)
    elif kind == "mixed":
        observed["rocm"]["agents"].append(dict(agent, device_type="CPU"))
    else:
        agent["device_type"] = kind
    result = classifier.classify(strix_profile(), observed)
    assert result["physical_acceptance"] is (kind == "DSP")
    check = next(c for c in result["checks"] if c["rule"] == "rocm_npu_agent")
    assert check["status"] == ("pass" if kind == "DSP" else "fail")


def linked_gpu(controller="Display controller", details=""):
    return f"""0000:ff:00.0 {controller} [0302]: AMD [1002:1586]
    LnkCap: Speed 16GT/s, Width x16
    LnkSta: Speed 16GT/s, Width x16
    {details}"""


def test_linked_3d_controller_is_discovered():
    pci = load_collector().parse_lspci(linked_gpu("3D controller"), "")
    assert [item["device_id"] for item in pci] == ["1586"]


def test_later_bar_current_size_counts():
    pci = load_collector().parse_lspci(linked_gpu(details=(
        "BAR 0: current size: 256MB, supported: 32GB\n    BAR 2: current size: 16384MB")), "")
    assert pci[0]["rebar_enabled"] is True


@pytest.mark.parametrize("fields, expected", [
    ("Kernel driver in use: amdgpu", "amdgpu"),
    ("Kernel driver in use: \n    Kernel modules: amdgpu", None),
    ("Kernel driver in use: amdgpu\n    Kernel driver in use: xe", None),
])
def test_bound_driver_evidence(monkeypatch, fields, expected):
    collector = load_collector()
    calls = []
    monkeypatch.setattr(collector, "run", lambda command, required: calls.append(command) or "6.17")
    pci = collector.parse_lspci(linked_gpu(details=fields), "")
    assert pci[0]["kernel_driver"] == expected
    assert collector.driver_provenance(pci)["name"] == expected
    assert calls == ([["modinfo", "-F", "version", expected]] if expected else [])


def test_spaced_npu_name_preserves_conflicting_agent():
    raw = ROCMINFO_STRIX_HALO + "*******\nAgent 4\n*******\n  Name : aie2p\n  Device Type: CPU\n"
    agents = load_collector().parse_rocminfo(raw)
    assert [a["device_type"] for a in agents if a["name"] == "aie2p"] == ["DSP", "CPU"]


def test_blank_agent_name_does_not_consume_device_type():
    raw = "*******\nAgent 1\n*******\n  Name:   \n  Device Type: DSP\n"
    assert load_collector().parse_rocminfo(raw) == []


@pytest.mark.parametrize("code", ["0300", "0302", "0380"])
def test_numeric_display_class_without_label(code):
    collector = load_collector()
    text = linked_gpu("Class", "Kernel driver in use: amdgpu").replace("0302", code)
    assert [row["kernel_driver"] for row in collector.parse_lspci(text, "")] == ["amdgpu"]
    header = text.splitlines()[0]
    assert collector.parse_lspci(header, "", strix_profile())[0]["current_width"] is None
    with pytest.raises(RuntimeError, match="PCIe link"):
        collector.parse_lspci(header, "")


def test_device_name_cannot_override_pci_class():
    text = linked_gpu("Audio device").replace("[0302]: AMD", "[0403]: VGA audio")
    assert load_collector().parse_lspci(text, "") == []


def test_display_label_without_numeric_class():
    text = linked_gpu("3D controller").replace(" [0302]", "")
    assert load_collector().parse_lspci(text, "")[0]["device_id"] == "1586"


def test_nested_isa_name_does_not_conflict_with_agent():
    raw = ("*******\nAgent 1\n*******\n  Name: aie2p\n  Name: aie2p\n  Device Type: DSP\n"
           "  ISA Info:\n    ISA 1\n      Name: nested\n")
    assert load_collector().parse_rocminfo(raw) == [{"name": "aie2p", "device_type": "DSP"}]
