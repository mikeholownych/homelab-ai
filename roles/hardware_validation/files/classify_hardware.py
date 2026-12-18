#!/usr/bin/env python3
"""Pure expected/observed hardware classifier and evidence splitter."""

import argparse
import os
import sys
import json
from collections import Counter
from pathlib import Path
from uuid import UUID


def _check(rule, expected, observed, passed, severity, rationale):
    return {"rule": rule, "expected": expected, "observed": observed,
            "status": "pass" if passed else "fail", "severity": "informational" if passed else severity,
            "rationale": rationale}


def _norm_id(val):
    if val is None:
        return ""
    s = str(val).lower().strip()
    return s[2:] if s.startswith("0x") else s


_UUID_KEYS = ("level_zero_uuid", "uuid", "device_uuid", "deviceUuid", "deviceUUID")


def _device_uuid(device: dict) -> str | None:
    values = [device[key] for key in _UUID_KEYS if device.get(key) is not None]
    if not values or not all(isinstance(value, str) and value.strip() for value in values):
        return None
    normalized = set()
    for value in values:
        identifier = value.strip().lower()
        try:
            normalized.add(str(UUID(identifier)))
        except ValueError:
            # Preserve opaque identifiers emitted by other diagnostics.
            normalized.add(identifier)
    return normalized.pop() if len(normalized) == 1 else None


def _ordinal(value: object) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str):
        digits = value.removeprefix("xpu:")
        if digits.isascii() and digits.isdecimal() and len(digits) <= 9:
            return int(digits)
    return None


def classify(profile, observed):
    checks = []
    product_name = observed.get("dmi", {}).get("product_name", "")
    platform = profile["platform"]
    expected_model = platform["machine_type_model"]
    aliases = [pattern for pattern in platform.get("product_name_patterns", [])
               if pattern != expected_model]
    machine_ok = expected_model in product_name or any(pattern in product_name for pattern in aliases)
    checks.append(_check("machine_model", expected_model, product_name, machine_ok,
                         "blocking", "The hardware profile is valid only for its declared machine type."))
    cpu_model = observed.get("cpu", {}).get("model", "")
    cpu_ok = any(pattern in cpu_model for pattern in profile["cpu"]["model_patterns"])
    checks.append(_check("cpu_model", profile["cpu"]["model_patterns"], cpu_model, cpu_ok,
                         "blocking", "CPU identity must match the version-controlled platform profile."))
    expected_gpus = profile["gpu"]["count_expected"]
    gpus = observed.get("gpus", [])
    pci = observed.get("pci", [])
    approved = {(_norm_id(item["vendor_id"]), _norm_id(item["device_id"])): item["model"]
                for item in profile["gpu"]["approved_pci_devices"]}
    approved_ids = set(approved)
    approved_gpus = [gpu for gpu in gpus
                     if (_norm_id(gpu.get("vendor_id", "")),
                         _norm_id(gpu.get("device_id", ""))) in approved_ids]
    approved_pci = [item for item in pci
                    if (_norm_id(item.get("vendor_id", "")),
                        _norm_id(item.get("device_id", ""))) in approved_ids]
    checks.append(_check("gpu_count", expected_gpus, [gpu.get("bdf") for gpu in approved_gpus],
                         len(approved_gpus) == expected_gpus, "blocking",
                         "All intended accelerators must enumerate; only approved PCI devices count."))
    identities = [{"bdf": gpu.get("bdf"), "vendor_id": gpu.get("vendor_id"),
                   "device_id": gpu.get("device_id")} for gpu in approved_gpus]
    pci_counts = Counter(str(item["bdf"]).lower() for item in pci if item.get("bdf"))
    pci_by_bdf = {str(item.get("bdf", "")).lower(): item for item in pci if item.get("bdf")}
    model_ok = len(approved_gpus) == expected_gpus and all(
        pci_counts[str(gpu.get("bdf", "")).lower()] == 1
        and _norm_id(pci_by_bdf[str(gpu.get("bdf", "")).lower()].get("vendor_id", "")) ==
        _norm_id(gpu.get("vendor_id", ""))
        and _norm_id(pci_by_bdf[str(gpu.get("bdf", "")).lower()].get("device_id", "")) ==
        _norm_id(gpu.get("device_id", ""))
        for gpu in approved_gpus
    )
    checks.append(_check("gpu_model_match", profile["gpu"]["approved_pci_devices"], identities, model_ok,
                         "blocking", "GPU identity is resolved only from approved vendor/device PCI IDs."))
    unexpected = [{"bdf": gpu.get("bdf"), "vendor_id": gpu.get("vendor_id"),
                   "device_id": gpu.get("device_id")} for gpu in gpus
                  if (_norm_id(gpu.get("vendor_id", "")),
                      _norm_id(gpu.get("device_id", ""))) not in approved_ids]
    checks.append(_check("unexpected_gpu_devices", "only approved accelerator PCI IDs", unexpected,
                         not unexpected, "warning",
                         "Anything outside the approved accelerator set must be removed from the certified design."))
    backend = profile.get("compute_evidence_backend", "level_zero")
    if backend == "rocm":
        return _classify_rocm(profile, observed, checks, approved_gpus, approved_pci)
    memory_target = profile["gpu"]["expected_models"][0]["memory_gib"]["approximate"]
    memory_tolerance = profile["gpu"]["expected_models"][0]["memory_gib"]["tolerance_gib"]
    level_zero = observed.get("level_zero_devices", [])
    pci_bdfs = {str(gpu.get("bdf", "")).lower() for gpu in approved_gpus}
    level_zero_by_bdf = {str(device.get("bdf", "")).lower(): device for device in level_zero
                         if device.get("bdf")}
    raw_uuids = {_device_uuid(device) for device in level_zero}
    trustworthy_l0 = (None not in raw_uuids and len(raw_uuids) == expected_gpus and
                      len(level_zero) == expected_gpus and set(level_zero_by_bdf) == pci_bdfs and
                      all(device.get("memory_source") == "level_zero_global_memory"
                          for device in level_zero))
    gpu_memory = [level_zero_by_bdf.get(bdf, {}).get("memory_gib") for bdf in sorted(pci_bdfs)]
    gpu_memory_ok = len(gpu_memory) == expected_gpus and all(
        isinstance(value, (int, float)) and abs(value - memory_target) <= memory_tolerance
        for value in gpu_memory
    )
    checks.append(_check("gpu_memory", f"{memory_target} GiB +/- {memory_tolerance} GiB", gpu_memory,
                         trustworthy_l0 and gpu_memory_ok, "blocking",
                         "VRAM must come from BDF-correlated Level Zero global-memory diagnostics, never BAR size."))
    checks.append(_check("level_zero_detected", {"count": expected_gpus, "bdfs": sorted(pci_bdfs)},
                         level_zero, trustworthy_l0, "blocking",
                         "Exactly two trustworthy Level Zero devices must bind one-to-one to GPU PCI BDFs."))
    correlated_gpus = []
    for gpu in approved_gpus:
        bdf = str(gpu.get("pci_bdf") or gpu.get("bdf") or "").lower()
        pci_dev = pci_by_bdf.get(bdf, {})
        l0_dev = level_zero_by_bdf.get(bdf, {})
        vendor_id = _norm_id(gpu.get("vendor_id") or pci_dev.get("vendor_id"))
        device_id = _norm_id(gpu.get("device_id") or pci_dev.get("device_id"))
        pci_id = f"{vendor_id}:{device_id}" if vendor_id and device_id else None
        kernel_driver = gpu.get("kernel_driver") or pci_dev.get("kernel_driver")
        drm_card = gpu.get("drm_card") or pci_dev.get("drm_card")
        render_node = gpu.get("render_node") or pci_dev.get("render_node")
        l0_uuid = _device_uuid(l0_dev)
        for record in (gpu, pci_dev):
            if any(record.get(key) is not None for key in _UUID_KEYS) and _device_uuid(record) != l0_uuid:
                l0_uuid = None
        ordinals = {_ordinal(record["xpu_ordinal"]) for record in (gpu, pci_dev, l0_dev)
                    if record.get("xpu_ordinal") is not None}
        xpu_ordinal = ordinals.pop() if len(ordinals) == 1 else None
        correlated_gpus.append({
            "pci_bdf": bdf if bdf else None,
            "pci_id": pci_id,
            "kernel_driver": kernel_driver,
            "drm_card": drm_card,
            "render_node": render_node,
            "level_zero_uuid": l0_uuid,
            "xpu_ordinal": xpu_ordinal,
        })
    corr_bdfs = [c["pci_bdf"] for c in correlated_gpus if c["pci_bdf"]]
    corr_renders = [c["render_node"] for c in correlated_gpus
                    if c["render_node"] and c["render_node"].startswith("/dev/dri/renderD")]
    corr_cards = [c["drm_card"] for c in correlated_gpus
                  if c["drm_card"] and c["drm_card"].startswith("/dev/dri/card")]
    corr_uuids = [c["level_zero_uuid"] for c in correlated_gpus if c["level_zero_uuid"]]
    corr_xpu = [c["xpu_ordinal"] for c in correlated_gpus if c["xpu_ordinal"] is not None]
    bijective_ok = (
        len(correlated_gpus) == expected_gpus
        and all(pci_counts[bdf] == 1 for bdf in corr_bdfs)
        and len(corr_bdfs) == expected_gpus and len(set(corr_bdfs)) == expected_gpus
        and len(corr_renders) == expected_gpus and len(set(corr_renders)) == expected_gpus
        and len(corr_cards) == expected_gpus and len(set(corr_cards)) == expected_gpus
        and len(corr_uuids) == expected_gpus and len(set(corr_uuids)) == expected_gpus
        and len(level_zero) == expected_gpus and set(level_zero_by_bdf) == set(corr_bdfs)
        and set(corr_xpu) == set(range(expected_gpus))
        and all(c["pci_bdf"] and c["render_node"] and c["drm_card"] and c["level_zero_uuid"]
                for c in correlated_gpus)
    )
    checks.append(_check(
        "dual_bdf_correlation",
        f"Bijective 1-to-1 correlation across {expected_gpus} approved BDFs, DRM cards, render nodes, Level Zero UUIDs, and XPU ordinals",
        correlated_gpus,
        bijective_ok,
        "blocking",
        "Bijective correlation between PCI BDF, DRM card, render node, Level Zero device UUID, and XPU ordinal is required for compute acceptance."
    ))
    rebar_targets = [item.get("rebar_enabled") for item in approved_pci]
    rebar_ok = len(approved_pci) == expected_gpus and all(value is True for value in rebar_targets)
    checks.append(_check("resizable_bar_enabled", True, rebar_targets,
                         rebar_ok, "blocking", "Large BAR is required for the intended GPU memory mapping."))
    checks.append(_above_4g_check(profile, observed))
    checks.append(_pcie_link_check(profile, approved_pci, expected_gpus, "blocking"))
    checks.extend(_memory_psu_checks(profile, observed))
    return _finalize(profile, observed, checks)


def _above_4g_check(profile, observed):
    above4g = observed.get("firmware", {}).get("above_4g_decoding", {})
    above4g_value = above4g.get("value") if isinstance(above4g, dict) else None
    source = above4g.get("source") if isinstance(above4g, dict) else None
    normalized_source = " ".join(source.lower().split()) if isinstance(source, str) else ""
    if above4g_value is None or (above4g_value is True and (
            normalized_source in {"", "unknown", "not exposed", "not exposed by linux sources"}
            or above4g.get("confidence") != "authoritative")):
        return {"rule": "above_4g_decoding_enabled", "expected": True, "observed": above4g,
                "status": profile["firmware"]["above_4g_decoding"]["undiscoverable_status"],
                "severity": "informational",
                "rationale": "Linux does not expose an authoritative setting; commissioning must verify BIOS."}
    return _check("above_4g_decoding_enabled", True, above4g, above4g_value is True,
                  "blocking", "Only an explicit sourced BIOS observation may satisfy this check.")


def _pcie_link_check(profile, approved_pci, expected_gpus, severity):
    if profile.get("pcie", {}).get("applicable", True) is False:
        return {
            "rule": "pcie_link_health",
            "expected": "not applicable",
            "observed": [{
                "bdf": item.get("bdf"),
                "current_generation": item.get("current_generation"),
                "current_width": item.get("current_width"),
                "slot_width": item.get("slot_width"),
            } for item in approved_pci],
            "status": "not_applicable",
            "severity": "informational",
            "rationale": profile["pcie"].get(
                "not_applicable_reason", "Discrete PCIe slot lane validation is not applicable to this platform."
            ),
        }
    ratio_min = profile["pcie"]["material_degradation"]["minimum_negotiated_to_slot_ratio"]
    unhealthy = []
    expected_generation = profile["pcie"]["host_link"]["expected_negotiated_generation"]
    for index, link in enumerate(approved_pci):
        slot_width = int(link.get("slot_width") or 0)
        current_width = int(link.get("current_width") or 0)
        generation = int(link.get("current_generation") or 0)
        if not slot_width or current_width / slot_width < ratio_min or generation < expected_generation:
            unhealthy.append({"gpu": index, "slot_width": slot_width, "current_width": current_width,
                              "expected_generation": expected_generation, "current_generation": generation})
    return _check("pcie_link_health", f">={ratio_min} of each physical slot capability", unhealthy,
                  len(approved_pci) == expected_gpus and not unhealthy, severity,
                  "Negotiated width is compared with that GPU's actual physical slot capability.")


def _memory_psu_checks(profile, observed):
    memory = observed.get("memory", {}).get("total_gib")
    target = profile["memory"]["installed_gib"]["expected"]
    tolerance = profile["memory"]["installed_gib"]["tolerance_gib"]
    psus = observed.get("power_supplies", [])
    return [
        _check("memory_capacity", target, memory,
               isinstance(memory, (int, float)) and abs(memory - target) <= tolerance,
               "warning", "Initial memory capacity is allowed to vary within policy tolerance."),
        {"rule": "psu_inventory", "expected": "record where discoverable", "observed": psus,
         "status": "pass" if psus else "not_tested", "severity": "informational",
         "rationale": "Workstation PSU telemetry is not always exposed by firmware."},
    ]


def _finalize(profile, observed, checks):
    simulated = observed.get("simulated") is not False
    if type(observed.get("simulated")) is not bool:
        checks.append(_check("simulation_provenance", "explicit boolean", observed.get("simulated"),
                             False, "blocking", "Physical evidence must explicitly declare simulated=false."))
    blocking = any(item["status"] == "fail" and item["severity"] == "blocking" for item in checks)
    warning = any(item["status"] == "fail" and item["severity"] == "warning" for item in checks)
    required_incomplete = (
        profile["firmware"]["above_4g_decoding"]["required"] is True
        and any(item["rule"] == "above_4g_decoding_enabled" and item["status"] == "not_tested"
                for item in checks)
    )
    status = ("blocking" if blocking else "not_tested" if required_incomplete else
              "warning" if warning else "pass")
    physical_acceptance = (not simulated) and status == "pass"
    return {"schema_version": "1.0.0", "simulated": simulated,
            "physical_acceptance": physical_acceptance, "status": status, "checks": checks}


def _classify_rocm(profile, observed, checks, approved_gpus, approved_pci):
    """ROCm/HSA evidence backend (AMD APU profiles); Level Zero checks are not applicable."""
    expected_gpus = profile["gpu"]["count_expected"]
    memory_model = profile["gpu"]["expected_models"][0]["memory_gib"]
    memory_target = memory_model["approximate"]
    memory_tolerance = memory_model["tolerance_gib"]
    gpu_hsa_name = profile["gpu"].get("hsa_name", "gfx1151")

    pci_by_bdf = {str(item.get("bdf", "")).lower(): item for item in observed.get("pci", [])
                  if item.get("bdf")}
    drivers, render_nodes = [], []
    for gpu in approved_gpus:
        pci_dev = pci_by_bdf.get(str(gpu.get("bdf", "")).lower(), {})
        drivers.append({"bdf": gpu.get("bdf"),
                        "kernel_driver": gpu.get("kernel_driver") or pci_dev.get("kernel_driver")})
        render_nodes.append({"bdf": gpu.get("bdf"),
                             "render_node": gpu.get("render_node") or pci_dev.get("render_node")})
    checks.append(_check("gpu_kernel_driver", {"count": expected_gpus, "kernel_driver": "amdgpu"}, drivers,
                         len(drivers) == expected_gpus and all(d["kernel_driver"] == "amdgpu" for d in drivers),
                         "blocking", "Approved AMD GPUs must be bound to the amdgpu kernel driver."))
    render_ok = (len(render_nodes) == expected_gpus and
                 all(str(n["render_node"] or "").startswith("/dev/dri/renderD") for n in render_nodes) and
                 len({n["render_node"] for n in render_nodes}) == expected_gpus)
    checks.append(_check("gpu_render_node", {"count": expected_gpus, "render_node": "/dev/dri/renderD*"},
                         render_nodes, render_ok, "blocking",
                         "Each approved GPU must expose a distinct DRM render node for compute."))

    agents = observed.get("rocm", {}).get("agents", [])
    gpu_agents = [a for a in agents if a.get("device_type") == "GPU" and a.get("name") == gpu_hsa_name]
    checks.append(_check("rocm_gpu_agent", {"count": expected_gpus, "name": gpu_hsa_name}, gpu_agents,
                         len(gpu_agents) == expected_gpus, "blocking",
                         "ROCm must enumerate the expected GPU HSA agent."))
    gpu_memory = [a.get("memory_gib") for a in gpu_agents]
    checks.append(_check("gpu_memory", f"{memory_target} GiB +/- {memory_tolerance} GiB", gpu_memory,
                         len(gpu_memory) == expected_gpus and all(
                             isinstance(v, (int, float)) and abs(v - memory_target) <= memory_tolerance
                             for v in gpu_memory),
                         "blocking", "GPU memory must come from the ROCm GPU agent pool, never BAR size."))

    npu = profile.get("npu", {})
    if npu.get("required") is True:
        npu_obs = observed.get("npu", {})
        npu_agents = [a for a in agents if a.get("name") == npu["hsa_name"]]
        checks.append(_check("rocm_npu_agent", {"name": npu["hsa_name"], "device_type": "DSP"}, npu_agents,
                             bool(npu_agents) and all(a.get("device_type") == "DSP" for a in npu_agents),
                             "blocking", "ROCm must enumerate the NPU HSA agent for this profile."))
        checks.append(_check("npu_kernel_module", npu.get("kernel_module"),
                             npu_obs.get("kernel_module_loaded"),
                             npu_obs.get("kernel_module_loaded") is True, "blocking",
                             "The NPU kernel module must be loaded."))
        node_ok = (npu_obs.get("device_node") == npu["device_node"]
                   and npu_obs.get("device_node_exists") is True)
        checks.append(_check("npu_device_node", npu["device_node"],
                             {"device_node": npu_obs.get("device_node"),
                              "exists": npu_obs.get("device_node_exists")},
                             node_ok, "blocking", "The NPU accel device node must exist."))

    if profile["firmware"]["above_4g_decoding"]["required"] is True:
        checks.append(_above_4g_check(profile, observed))
    else:
        above4g = observed.get("firmware", {}).get("above_4g_decoding", {})
        value = above4g.get("value") if isinstance(above4g, dict) else None
        checks.append({"rule": "above_4g_decoding_enabled", "expected": "informational", "observed": above4g,
                       "status": "pass" if value is True else
                       profile["firmware"]["above_4g_decoding"]["undiscoverable_status"],
                       "severity": "informational",
                       "rationale": "Above-4G decoding is not required for this unified-memory platform."})
    if profile["firmware"].get("resizable_bar", {}).get("required") is True:
        rebar = [item.get("rebar_enabled") for item in approved_pci]
        checks.append(_check("resizable_bar_enabled", True, rebar,
                             len(approved_pci) == expected_gpus and all(v is True for v in rebar),
                             "blocking", "Large BAR is required for the intended GPU memory mapping."))
    else:
        checks.append({"rule": "resizable_bar_enabled", "expected": "informational",
                       "observed": [item.get("rebar_enabled") for item in approved_pci],
                       "status": "not_applicable", "severity": "informational",
                       "rationale": "Resizable BAR is not required for this unified-memory platform."})

    ratio_min = profile["pcie"]["material_degradation"]["minimum_negotiated_to_slot_ratio"]
    checks.append(_pcie_link_check(profile, approved_pci, expected_gpus,
                                   "informational" if ratio_min == 0.0 else "blocking"))
    checks.extend(_memory_psu_checks(profile, observed))
    return _finalize(profile, observed, checks)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile")
    parser.add_argument("--profile-json", default=os.environ.get("AIHOST_HARDWARE_PROFILE_JSON"))
    parser.add_argument("--observed", required=True)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--no-write", action="store_true", help="Print classification only; write no evidence files")
    args = parser.parse_args()
    if args.profile:
        profile = json.loads(Path(args.profile).read_text())
    elif args.profile_json is not None:
        profile = json.loads(args.profile_json)
    else:
        parser.error("--profile or --profile-json is required")
    observed = json.loads(sys.stdin.read() if args.observed == "-" else Path(args.observed).read_text())
    result = classify(profile, observed)
    def evidence(expected, actual, rules, rationale):
        relevant = [item for item in result["checks"] if item["rule"] in rules]
        failed = [item for item in relevant if item["status"] == "fail"]
        unproven = [item for item in relevant if item["status"] == "not_tested"]
        severity = "blocking" if any(item["severity"] == "blocking" for item in failed) else \
            "warning" if failed else "informational"
        return {"simulated": result["simulated"], "expected": expected, "observed": actual,
                "severity": severity, "status": "fail" if failed else "not_tested" if unproven else "pass",
                "rationale": rationale,
                "checks": relevant}

    documents = {
        "hardware.json": evidence(profile, observed,
                                  {"simulation_provenance", "machine_model", "cpu_model", "gpu_count",
                                   "gpu_model_match",
                                   "gpu_memory", "level_zero_detected", "unexpected_gpu_devices",
                                   "dual_bdf_correlation", "gpu_kernel_driver", "gpu_render_node",
                                   "rocm_gpu_agent", "rocm_npu_agent", "npu_kernel_module",
                                   "npu_device_node"},
                                  "Platform and accelerator comparison against the selected Git profile."),
        "pci.json": evidence(profile["pcie"], observed.get("pci", []),
                             {"pcie_link_health", "resizable_bar_enabled"},
                             "Link health uses each observed physical slot capability."),
        "memory.json": evidence(profile["memory"], observed.get("memory", {}), {"memory_capacity"},
                                "Capacity and DIMM topology are recorded independently."),
        "storage.json": evidence("discovered", observed.get("storage", []), set(),
                                 "NVMe identity, size, and firmware are discovery data."),
        "firmware.json": evidence(profile["firmware"], observed.get("firmware", {}),
                                  {"above_4g_decoding_enabled", "psu_inventory"},
                                  "BIOS, device firmware, decoding state, and discoverable PSU data."),
    }
    if not args.no_write:
        if not args.output_dir:
            parser.error("--output-dir is required unless --no-write is set")
        output = Path(args.output_dir)
        output.mkdir(parents=True, exist_ok=True)
        for name, document in documents.items():
            (output / name).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, separators=(",", ":")))
    exit_codes = {"pass": 0, "blocking": 2, "not_tested": 3, "warning": 4}
    raise SystemExit(exit_codes[result["status"]])


if __name__ == "__main__":
    main()
