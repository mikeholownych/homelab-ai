"""Read-only, hardware-agnostic GPU probe embedded in the binary.

Run on the monitored host. Devices are discovered from sysfs and vendor
tooling; no device count, index list, worker id, model, pool or credential
path is assumed.
"""
import concurrent.futures
import json
import subprocess
import sys
import time
from pathlib import Path


def read(path: Path) -> int:
    return int(path.read_text().strip())


def limits(device: Path) -> dict:
    def sensor(name: str, scale: int) -> float | None:
        try:
            return read(next(device.glob(f"hwmon/hwmon*/{name}"))) / scale
        except (OSError, ValueError, StopIteration):
            return None

    # Xe sensor numbering is sparse. Select the sensor closest to its own limit.
    values = {"power_cap_w": sensor("power1_cap", 1000000)}
    hottest = None
    for path in sorted(device.glob("hwmon/hwmon*/temp*_input")):
        base = path.name.removesuffix("_input")
        temp = sensor(path.name, 1000)
        if temp is None:
            continue
        limit = sensor(base + "_max", 1000) or sensor(base + "_crit", 1000)
        ratio = temp / limit if limit and limit > 0 else -1
        if hottest is None or (ratio, temp) > hottest:
            hottest = (ratio, temp)
            values.update(temp_c=temp, temp_limit_c=limit)
    return {k: v for k, v in values.items() if v is not None}


def device_name(device: Path) -> str:
    try:
        vendor = (device / "uevent").read_text().split("VENDOR=", 1)[1].splitlines()[0]
        return {"0x1002": "AMD GPU", "0x8086": "Intel GPU", "0x10de": "NVIDIA GPU"}.get(
            vendor.strip().lower(), "GPU"
        )
    except (OSError, IndexError):
        return "GPU"


def pci_bar_bytes(bdf: str) -> int | None:
    """Largest mapped PCI BAR aperture for a device (e.g. discrete VRAM)."""
    try:
        total = 0
        for line in (Path("/sys/bus/pci/devices") / bdf / "resource").read_text().splitlines():
            fields = line.split()
            if len(fields) < 2:
                continue
            start, end = int(fields[0], 16), int(fields[1], 16)
            if end > start:
                total = max(total, end - start + 1)
        return total or None
    except (OSError, ValueError):
        return None


def intel_devices() -> list[dict]:
    try:
        doc = json.loads(subprocess.check_output(
            ["xpu-smi", "discovery", "-j"], timeout=2))
        devices = [d for d in doc.get("device_list") or []
                   if isinstance(d, dict) and d.get("device_type") == "GPU"]
        devices.sort(key=lambda d: int(d.get("device_id", 0)))
        return devices
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return []


def intel(index: int, device: dict) -> dict | None:
    try:
        bdf = str(device.get("pci_bdf_address") or "")
        idle = Path("/sys/bus/pci/devices") / bdf / "tile0/gt0/gtidle/idle_residency_ms"
        before = read(idle) if idle.exists() else None
        start = time.monotonic()
        stats = json.loads(subprocess.check_output(
            ["xpu-smi", "stats", "-d", str(index), "-j"], timeout=1))
        bdf = str(stats.get("pci_bdf") or bdf)
        path = Path("/sys/bus/pci/devices") / bdf / "tile0/gt0/gtidle/idle_residency_ms"
        if before is not None and path.exists():
            delta = read(path) - before
            elapsed = (time.monotonic() - start) * 1000
            busy = max(0, min(100, 100 * (1 - delta / elapsed))) if elapsed >= 50 and delta >= 0 else None
        else:
            busy = None
        used_mib = (((stats.get("memory") or {}).get("used_mib") or {})
                    .get("tile_0") or {}).get("current")
        used_bytes = round(float(used_mib) * 1048576) if used_mib is not None else None
        total_bytes = pci_bar_bytes(bdf)
        power = (((stats.get("power") or {}).get("gpu_power_w") or {})
                 .get("tile_0") or {}).get("current")
        row = {
            "gpu": index,
            "device": device.get("device_name") or "Intel GPU",
            "used_bytes": used_bytes,
            "total_bytes": total_bytes,
            "busy_percent": busy,
            "power_w": power,
        }
        row.update(limits(Path("/sys/bus/pci/devices") / bdf))
        return row
    except (OSError, ValueError, TypeError, KeyError, AttributeError,
            subprocess.SubprocessError):
        return None


def amd_cards() -> list[dict]:
    rows = []
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]*/device")):
        try:
            gtt_total_path = card / "mem_info_gtt_total"
            vram_total_path = card / "mem_info_vram_total"
            if not gtt_total_path.exists() and not vram_total_path.exists():
                continue
            gtt_total = read(gtt_total_path) if gtt_total_path.exists() else 0
            vram_total = read(vram_total_path) if vram_total_path.exists() else 0
            if gtt_total > vram_total:
                used = read(card / "mem_info_gtt_used")
                total = gtt_total
            else:
                used = read(card / "mem_info_vram_used")
                total = vram_total
            if total <= 0:
                continue
            power = next(card.glob("hwmon/hwmon*/power1_average"), None) or next(
                card.glob("hwmon/hwmon*/power1_input"), None)
            busy = read(card / "gpu_busy_percent") if (card / "gpu_busy_percent").exists() else None
            row = {
                "gpu": len(rows),
                "device": device_name(card),
                "used_bytes": used,
                "total_bytes": total,
                "busy_percent": busy,
                "power_w": read(power) / 1e6 if power else None,
            }
            row.update(limits(card))
            rows.append(row)
        except (OSError, ValueError):
            continue
    return rows


def main() -> None:
    devices = intel_devices()
    if devices:
        pairs = [(int(d.get("device_id", index)), d) for index, d in enumerate(devices)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(pairs))) as pool:
            rows = [row for row in pool.map(lambda pair: intel(pair[0], pair[1]), pairs) if row]
        if rows:
            print(json.dumps(rows))
            return
    print(json.dumps(amd_cards()))


if __name__ == "__main__":
    main()
