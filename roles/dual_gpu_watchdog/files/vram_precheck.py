#!/usr/bin/python3
"""Read-only, device-scoped Intel GPU diagnostic before a worker start."""
import json
import subprocess
import sys
from pathlib import Path


def stale(device: int, stats: dict, ps: dict) -> bool:
    used = sum(tile["current"] for tile in stats["memory"]["used_mib"].values())
    return (int(stats["device_index"]) == device and used > 1024
            and ps["device_util_by_proc_list"] == [])


def query(command: str, device: int) -> dict:
    result = subprocess.check_output(["/usr/bin/xpu-smi", command, "-d", str(device), "-j"],
                                     timeout=5, stderr=subprocess.DEVNULL)
    return json.loads(result)


def main(device: int) -> None:
    try:
        stats = query("stats", device)
        render = Path("/dev/dri/by-path") / f"pci-{stats['pci_bdf']}-render"
        if not render.resolve(strict=True).name.startswith("renderD"):
            raise ValueError("unexpected render node")
        if stale(device, stats, query("ps", device)):
            print(f"<4>GPU {device}: stale VRAM above 1024 MiB with no active processes", file=sys.stderr)
    except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError) as error:
        print(f"<4>GPU {device}: VRAM diagnostic unavailable ({type(error).__name__})", file=sys.stderr)


if __name__ == "__main__":
    main(int(sys.argv[1]))
