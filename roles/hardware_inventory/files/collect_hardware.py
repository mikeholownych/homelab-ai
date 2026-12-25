#!/usr/bin/env python3
"""Collect a non-mutating Linux hardware snapshot from standard interfaces."""

import json
import os
import re
import subprocess
from pathlib import Path


def run(command, required=True):
    try:
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout
    except (FileNotFoundError, subprocess.CalledProcessError) as error:
        if required:
            raise RuntimeError(f"required hardware source failed: {' '.join(command)}: {error}") from error
        return ""


def _generation(speed):
    return 5 if speed >= 32 else 4 if speed >= 16 else 3 if speed >= 8 else 2 if speed >= 5 else 1


def parse_slots(text):
    slots = {}
    for block in text.split("Handle "):
        bdf = re.search(r"Bus Address:\s*([0-9a-fA-F:.]+)", block)
        width = re.search(r"Data Bus Width:\s*(\d+)x", block) or \
                re.search(r"Type:\s*x?(\d+)\s+PCI Express", block) or \
                re.search(r"Type:\s*PCI Express.*?\bx(\d+)", block)
        if bdf and width:
            slots[bdf.group(1).lower()] = int(width.group(1))
    return slots


def collect_drm_nodes(bdf):
    """Find drm_card (/dev/dri/card*) and render_node (/dev/dri/renderD*) under sysfs."""
    drm_dir = Path("/sys/bus/pci/devices") / bdf / "drm"
    drm_card = None
    render_node = None
    if drm_dir.exists() and drm_dir.is_dir():
        for entry in sorted(drm_dir.iterdir()):
            name = entry.name
            if re.match(r"^card\d+$", name) and not drm_card:
                drm_card = f"/dev/dri/{name}"
            elif re.match(r"^renderD\d+$", name) and not render_node:
                render_node = f"/dev/dri/{name}"
    return drm_card, render_node


def _bound_driver(section: str) -> str | None:
    fields = re.findall(r"^[ \t]*Kernel driver in use[ \t]*:([^\n]*)", section, re.M)
    names = {field.strip() for field in fields}
    if len(names) != 1:
        return None
    name = names.pop()
    return name if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name) else None


def parse_lspci(text, slots_text, profile=None):
    profile = profile or {}
    exempt_ids = set()
    if profile.get("pcie", {}).get("applicable") is False:
        exempt_ids = {(item["vendor_id"].lower(), item["device_id"].lower())
                      for item in profile["gpu"]["approved_pci_devices"]}
    slots = parse_slots(slots_text)
    devices = []
    for section in text.strip().split("\n\n"):
        lines = section.splitlines()
        if not lines:
            continue
        # Prefer the numeric class over translated labels and device names.
        pci_class = re.search(r"\[([0-9a-fA-F]{4})\]:", lines[0])
        if pci_class:
            if pci_class[1] not in {"0300", "0302", "0380"}:
                continue
        elif not re.search(r"VGA|Display controller|3D controller", lines[0], re.I):
            continue
        identity = re.search(r"^([0-9a-fA-F:.]+).*\[([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\]", lines[0])
        cap = re.search(r"LnkCap:.*Speed (\d+(?:\.\d+)?)GT/s, Width x(\d+)", section)
        sta = re.search(r"LnkSta:.*Speed (\d+(?:\.\d+)?)GT/s.*Width x(\d+)", section)
        if not identity or ((not cap or not sta)
                            and (identity.group(2).lower(), identity.group(3).lower()) not in exempt_ids):
            raise RuntimeError(f"required explicit PCIe link fields missing: {lines[0]}")
        bdf = identity.group(1).lower()
        bars = [int(value) * {"K": 1 / 1024 / 1024, "M": 1 / 1024, "G": 1, "T": 1024}[unit.upper()]
                for value, unit in re.findall(r"Region \d+:.*\[size=(\d+)([KMGT])\]", section, re.I)]
        sizes = re.findall(r"BAR \d+: current size: (\d+)([MG])B", section)
        rebar_gib = max((int(value) / 1024 if unit == "M" else int(value) for value, unit in sizes), default=0)
        drm_card, render_node = collect_drm_nodes(bdf)
        slot_width = slots.get(bdf)
        max_gen = _generation(float(cap.group(1))) if cap else None
        max_width = int(cap.group(2)) if cap else None
        cur_gen = _generation(float(sta.group(1))) if sta else None
        cur_width = int(sta.group(2)) if sta else None
        if slot_width is None and cap and sta:
            pci_dev_path = Path("/sys/bus/pci/devices") / bdf
            if pci_dev_path.exists():
                for parent in pci_dev_path.resolve().parents:
                    p_bdf = parent.name.lower()
                    if p_bdf in slots:
                        slot_width = slots[p_bdf]
                        speed_f = parent / "current_link_speed"
                        width_f = parent / "current_link_width"
                        max_s_f = parent / "max_link_speed"
                        max_w_f = parent / "max_link_width"
                        if speed_f.exists() and width_f.exists():
                            try:
                                s_val = float(re.search(r"(\d+(?:\.\d+)?)", speed_f.read_text()).group(1))
                                cur_gen = _generation(s_val)
                                cur_width = int(width_f.read_text().strip())
                            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                                pass
                        if max_s_f.exists() and max_w_f.exists():
                            try:
                                ms_val = float(re.search(r"(\d+(?:\.\d+)?)", max_s_f.read_text()).group(1))
                                max_gen = _generation(ms_val)
                                max_width = int(max_w_f.read_text().strip())
                            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                                pass
                        break
        devices.append({"bdf": bdf, "vendor_id": identity.group(2).lower(),
                        "device_id": identity.group(3).lower(),
                        "device_max_generation": max_gen,
                        "device_max_width": max_width,
                        "current_generation": cur_gen,
                        "current_width": cur_width, "slot_width": slot_width,
                        "bar_sizes_gib": bars, "rebar_enabled": rebar_gib >= 16,
                        "aer_counters": collect_aer(bdf),
                        "kernel_driver": _bound_driver(section),
                        "drm_card": drm_card, "render_node": render_node})
    return devices


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def parse_level_zero(text):
    if not text:
        return []
    payload = json.loads(text)
    unique = {}
    for item in _walk(payload):
        bdf = next((item.get(key) for key in ("pci_bdf", "pciAddress", "bdf", "pci_bdf_address") if item.get(key)), None)
        memory = next((item.get(key) for key in ("global_memory_size", "globalMemorySize", "memory_bytes", "memory_physical_size_byte")
                       if item.get(key) is not None), None)
        if bdf and memory is not None:
            aliases = ("uuid", "device_uuid", "deviceUuid", "deviceUUID", "level_zero_uuid")
            uuids = [item[key] for key in aliases if item.get(key) is not None]
            if any(not isinstance(value, str) or not value.strip() for value in uuids):
                raise ValueError(f"invalid Level Zero UUID for {bdf}")
            if len({value.strip().lower() for value in uuids}) > 1:
                raise ValueError(f"conflicting Level Zero UUIDs for {bdf}")
            uuid = uuids[0].strip() if uuids else None
            dev = {"bdf": str(bdf).lower(), "name": item.get("name") or item.get("device_name"),
                   "memory_gib": round(int(memory) / (1024 ** 3)),
                   "memory_source": "level_zero_global_memory"}
            if uuid:
                dev["uuid"] = str(uuid)
                dev["level_zero_uuid"] = str(uuid)
            xpu_ord = item.get("device_id")
            if xpu_ord is not None:
                if not re.fullmatch(r"[0-9]+", str(xpu_ord)):
                    raise ValueError(f"invalid XPU ordinal for {bdf}")
                dev["xpu_ordinal"] = int(xpu_ord)
            if unique.setdefault(dev["bdf"], dev) != dev:
                raise ValueError(f"conflicting Level Zero records for {bdf}")
    return [unique[bdf] for bdf in sorted(unique)]


def sys_text(name):
    path = Path("/sys/class/dmi/id") / name
    return path.read_text().strip() if path.exists() else None


def collect_iommu():
    """Read-only IOMMU state: kernel groups, DMAR devices, cmdline flags."""
    try:
        group_count = len(list(Path("/sys/kernel/iommu_groups").iterdir()))
    except OSError:
        group_count = None
    try:
        dmar_devices = sorted(path.name for path in Path("/sys/class/iommu").iterdir())
    except OSError:
        dmar_devices = []
    try:
        cmdline = Path("/proc/cmdline").read_text().split()
    except OSError:
        cmdline = []
    return {
        "kernel_iommu_groups": group_count,
        "iommu_devices": dmar_devices,
        "intel_iommu_on": "intel_iommu=on" in cmdline,
        "iommu_pt": any(param.startswith("iommu.pt=") for param in cmdline),
        "source": "sysfs+/proc/cmdline",
    }


def collect_aer(bdf):
    """Per-device PCIe AER error counters when the sysfs attributes exist."""
    counters = {}
    base = Path("/sys/bus/pci/devices") / bdf
    for name in ("aer_dev_correctable", "aer_dev_fatal", "aer_dev_nonfatal"):
        path = base / name
        if not path.exists():
            continue
        entries = {}
        try:
            for line in path.read_text().splitlines():
                fields = line.split()
                if len(fields) == 2:
                    entries[fields[0]] = int(fields[1])
        except (OSError, ValueError):
            continue
        counters[name] = entries
    if not counters:
        return {"status": "unavailable", "reason": f"no AER sysfs attributes under {bdf}"}
    return counters


def parse_rocminfo(text):
    """Parse rocminfo Agent blocks into name/device_type/marketing_name; GPU coarse pool -> memory_gib."""
    agents = []
    for block in re.split(r"^\*{3,}\s*\nAgent \d+\s*\n\*{3,}\s*$", text or "", flags=re.M)[1:]:
        fields = re.findall(r"^([ \t]*)Name[ \t]*:([^\n]*)", block, re.M)
        if not fields:
            continue
        # Nested ISA records have their own Name fields below the agent.
        depth = min(len(indent.expandtabs()) for indent, _ in fields)
        names = {value.strip() for indent, value in fields if len(indent.expandtabs()) == depth}
        if len(names) != 1 or "" in names:
            agents.extend({"name": name, "device_type": None} for name in sorted(names) if name)
            continue
        # Retain ambiguous agents so a second, valid DSP cannot mask conflicting evidence.
        types = {value.strip().upper() for value in re.findall(r"^[ \t]*Device[ \t]+Type[ \t]*:([^\n]*)", block, re.M)}
        device_type = types.pop() if len(types) == 1 else None
        agent = {"name": names.pop(), "device_type": device_type or None}
        marketing = re.search(r"^\s*Marketing Name:\s*(.+?)\s*$", block, re.M)
        if marketing and marketing.group(1) != agent["name"]:
            agent["marketing_name"] = marketing.group(1)
        coarse = re.search(r"FLAGS:[^\n]*COARSE GRAINED[^\n]*\n\s*Size:\s*(\d+)(?:\(0x[0-9a-fA-F]+\))?\s*KB",
                           block)
        if coarse and agent["device_type"] == "GPU":
            agent["memory_gib"] = round(int(coarse.group(1)) / 1024 / 1024, 1)
        agents.append(agent)
    return agents


def collect_npu(run_fn=run, proc_modules=Path("/proc/modules"), device_node="/dev/accel/accel0"):
    """AMD XDNA NPU evidence: amdxdna kernel module and accel device node."""
    try:
        modules = proc_modules.read_text()
    except OSError:
        modules = run_fn(["lsmod"], required=False)
    loaded = any(line.split(maxsplit=1)[0] == "amdxdna" for line in modules.splitlines() if line.strip())
    return {"kernel_module_loaded": loaded, "device_node": device_node,
            "device_node_exists": Path(device_node).exists()}


def collect_amd_observations(run_fn=run, proc_modules=Path("/proc/modules"), device_node="/dev/accel/accel0"):
    """ROCm/NPU observations; returns {} when no AMD evidence exists so Intel output is unchanged."""
    result = {}
    agents = parse_rocminfo(run_fn(["rocminfo"], required=False))
    if agents:
        result["rocm"] = {"agents": agents}
    npu = collect_npu(run_fn, proc_modules, device_node)
    if agents or npu["kernel_module_loaded"] or npu["device_node_exists"]:
        result["npu"] = npu
    return result


def driver_provenance(pci: list[dict]) -> dict:
    drivers = {item.get("kernel_driver") for item in pci}
    name = drivers.pop() if len(drivers) == 1 and all(drivers) else None
    version = run(["modinfo", "-F", "version", name], required=False).strip() if name else None
    return {"name": name, "version": version or None}


def main():
    cpuinfo = Path("/proc/cpuinfo").read_text()
    memory_kib = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                          if line.startswith("MemTotal:")))
    profile = json.loads(os.environ.get("AIHOST_HARDWARE_PROFILE", "{}"))
    pci = parse_lspci(run(["lspci", "-Dnnvv"]), run(["dmidecode", "--type", "slot"]), profile)
    level_zero_raw = run(["zeinfo", "-j"], required=False)
    if not level_zero_raw.strip():
        xpu_raw = run(["xpu-smi", "discovery", "-j"], required=False)
        if xpu_raw.strip():
            try:
                disco = json.loads(xpu_raw)
                detailed = []
                for d in disco.get("device_list", []):
                    dev_id = d.get("device_id")
                    if dev_id is not None:
                        det = run(["xpu-smi", "discovery", "-d", str(dev_id), "-j"], required=False)
                        if det.strip():
                            detailed.append(json.loads(det))
                        else:
                            detailed.append(d)
                    else:
                        detailed.append(d)
                level_zero_raw = json.dumps({"devices": detailed})
            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                pass
    level_zero = parse_level_zero(level_zero_raw)
    lsblk = json.loads(run(["lsblk", "--json", "--bytes", "-o",
                            "NAME,TYPE,SIZE,MODEL,SERIAL,WWN,REV,FSTYPE,MOUNTPOINTS"]))
    links = json.loads(run(["ip", "-json", "link", "show"]))
    dimms_text = run(["dmidecode", "--type", "memory"])
    firmware_text = run(["fwupdmgr", "get-devices", "--json"], required=False)
    psu_text = run(["dmidecode", "--type", "39"], required=False)
    level_zero_packages = run(["dpkg-query", "-W", "-f=${Package}=${Version}\\n",
                               "libze1", "libze-intel-gpu1", "intel-opencl-icd"], required=False)
    dimms = []
    for block in dimms_text.split("Memory Device"):
        locator, size = re.search(r"Locator:\s*(.+)", block), re.search(r"Size:\s*(.+)", block)
        if locator and size and "No Module Installed" not in size.group(1):
            dimms.append({"locator": locator.group(1).strip(), "size": size.group(1).strip()})
    level_zero_by_bdf = {item["bdf"]: item for item in level_zero if item.get("bdf")}
    gpu_records = []
    for item in pci:
        bdf = item["bdf"]
        l0_dev = level_zero_by_bdf.get(bdf, {})
        l0_uuid = l0_dev.get("level_zero_uuid") or l0_dev.get("uuid")
        xpu_ord = l0_dev.get("xpu_ordinal") if l0_dev.get("xpu_ordinal") is not None else item.get("xpu_ordinal")
        drm_card = item.get("drm_card")
        render_node = item.get("render_node")
        if drm_card is None or render_node is None:
            sys_card, sys_render = collect_drm_nodes(bdf)
            drm_card = drm_card or sys_card
            render_node = render_node or sys_render
        gpu_records.append({
            "bdf": bdf,
            "vendor_id": item["vendor_id"],
            "device_id": item["device_id"],
            "pci_bdf": bdf,
            "pci_id": f"{item['vendor_id']}:{item['device_id']}",
            "kernel_driver": item.get("kernel_driver"),
            "drm_card": drm_card,
            "render_node": render_node,
            "level_zero_uuid": l0_uuid,
            "xpu_ordinal": xpu_ord,
        })
    above_4g = {"value": None, "source": "not exposed by Linux sources",
                "confidence": "unknown"}
    for candidate_path in (Path("/var/lib/local-ai/hardware/bios_export.json"),
                           Path("/etc/local-ai/bios_export.json")):
        if candidate_path.is_file():
            try:
                data = json.loads(candidate_path.read_text())
                if "above_4g_decoding" in data:
                    above_4g = data["above_4g_decoding"]
                    break
            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                pass
    observed = {
        "simulated": False,
        "dmi": {"manufacturer": sys_text("sys_vendor"), "product_name": sys_text("product_name"),
                "serial_number": sys_text("product_serial"), "asset_tag": sys_text("chassis_asset_tag"),
                "bios_version": sys_text("bios_version")},
        "cpu": {"model": next((line.split(":", 1)[1].strip() for line in cpuinfo.splitlines()
                                 if line.startswith("model name")), "")},
        "memory": {"total_gib": round(memory_kib / 1024 / 1024, 2), "dimms": dimms},
        "gpus": gpu_records,
        "pci": pci, "iommu": collect_iommu(), "level_zero_devices": level_zero,
        "storage": [item for item in lsblk["blockdevices"]
                    if item.get("type") == "disk" and item["name"].startswith("nvme")],
        "nics": [{"name": item.get("ifname"), "mac": item.get("address"), "mtu": item.get("mtu")}
                 for item in links if item.get("link_type") == "ether"],
        "firmware": {"bios_version": sys_text("bios_version"),
                     "above_4g_decoding": above_4g,
                     "devices": json.loads(firmware_text) if firmware_text else []},
        "power_supplies": [{"raw": block.strip()} for block in psu_text.split("System Power Supply")
                            if "Power Unit Group" in block],
        "runtime_versions": {
            "kernel": run(["uname", "-r"]).strip(),
            "kernel_driver": driver_provenance(pci),
            "level_zero_packages": sorted(line for line in level_zero_packages.splitlines() if line),
        },
    }
    observed.update(collect_amd_observations())
    print(json.dumps(observed, sort_keys=True))


if __name__ == "__main__":
    main()
