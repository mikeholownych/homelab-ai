"""Read-only GPU probe embedded in the binary and run on the monitored host."""
import concurrent.futures
import json
import subprocess
import sys
import time
from pathlib import Path


def read(path: Path) -> int:
    return int(path.read_text().strip())


def intel(index: int) -> dict:
    # Match by PCI address because DRM card numbering can change across boots.
    idle = Path("/sys/bus/pci/devices")
    counters = list(idle.glob("*/tile0/gt0/gtidle/idle_residency_ms"))
    before = {p: read(p) for p in counters}
    start = time.monotonic()
    stats = json.loads(subprocess.check_output(
        ["xpu-smi", "stats", "-d", str(index), "-j"], timeout=1))
    path = idle / stats["pci_bdf"] / "tile0/gt0/gtidle/idle_residency_ms"
    delta = read(path) - before[path]
    elapsed = (time.monotonic() - start) * 1000
    if elapsed >= 50 and delta >= 0:
        stats["busy"] = max(0, min(100, 100 * (1 - delta / elapsed)))
    return stats


def amd() -> dict:
    device = next(Path("/sys/class/drm").glob("card*/device/mem_info_gtt_total")).parent
    power = next(device.glob("hwmon/hwmon*/power1_average"), None)
    if power is None:
        power = next(device.glob("hwmon/hwmon*/power1_input"), None)
    return dict(used=read(device / "mem_info_gtt_used"),
                total=read(device / "mem_info_gtt_total"),
                busy=read(device / "gpu_busy_percent"),
                watts=read(power) / 1e6 if power else None)


if sys.argv[1] == "amd":
    print(json.dumps([amd()]))
else:
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        print(json.dumps(list(pool.map(intel, (0, 1)))))
