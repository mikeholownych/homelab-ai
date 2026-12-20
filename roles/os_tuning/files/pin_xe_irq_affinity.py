#!/usr/bin/env python3
"""Pin Intel Xe PCI MSI IRQ affinity by BDF order for the ai-5820-01 dual-B65 host.

Usage: pin_xe_irq_affinity.py --map 0=0,4 --map 1=2,6

The PCI functions are sorted by BDF; index 0 is the first Arc Pro B65 (GPU 0) and
index 1 is the second (GPU 1). Each matching device's MSI IRQ affinity is written
to /proc/irq/<irq>/smp_affinity_list. Missing GPUs are a no-op so the unit is
safe on hosts without Xe devices.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

VENDOR_ID = "0x8086"
DEVICE_ID = "0xe222"
SYSFS_PCI_DEVICES = Path("/sys/bus/pci/devices")
PROC_IRQ = Path("/proc/irq")


def parse_mapping(values: list[str]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for raw in values:
        index_text, separator, cpus = raw.partition("=")
        if not separator:
            raise SystemExit(f"invalid --map {raw!r}; expected INDEX=CPULIST")
        try:
            index = int(index_text)
        except ValueError as error:
            raise SystemExit(f"invalid GPU index in --map {raw!r}") from error
        cpus = ",".join(part.strip() for part in cpus.split(",") if part.strip())
        if index < 0 or not cpus:
            raise SystemExit(f"invalid --map {raw!r}; index must be >= 0 and CPU list non-empty")
        mapping[index] = cpus
    return mapping


def gpu_bdfs(sysfs: Path = SYSFS_PCI_DEVICES) -> list[Path]:
    devices: list[Path] = []
    if not sysfs.is_dir():
        return devices
    for device in sorted(sysfs.iterdir(), key=lambda item: item.name):
        try:
            vendor = (device / "vendor").read_text(encoding="utf-8").strip().lower()
            device_id = (device / "device").read_text(encoding="utf-8").strip().lower()
        except OSError:
            continue
        if vendor == VENDOR_ID and device_id == DEVICE_ID:
            devices.append(device)
    return devices


def device_irqs(device: Path) -> list[int]:
    msi_irqs = device / "msi_irqs"
    if not msi_irqs.is_dir():
        return []
    return sorted(int(entry.name) for entry in msi_irqs.iterdir() if entry.name.isdigit())


def pin_irq(irq: int, cpus: str, proc_irq: Path = PROC_IRQ) -> bool:
    target = proc_irq / str(irq) / "smp_affinity_list"
    current = target.read_text(encoding="utf-8").strip()
    desired = ",".join(part.strip() for part in cpus.split(",") if part.strip())
    if current == desired:
        return False
    target.write_text(desired + "\n", encoding="utf-8")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--map", action="append", default=[], metavar="INDEX=CPULIST", dest="mappings")
    args = parser.parse_args(argv)
    mapping = parse_mapping(args.mappings)
    if not mapping:
        return 0
    bdfs = gpu_bdfs()
    if not bdfs:
        return 0
    for index, cpus in sorted(mapping.items()):
        if index >= len(bdfs):
            print(f"warning: Xe GPU index {index} not present ({len(bdfs)} found)", file=sys.stderr)
            continue
        bdf = bdfs[index]
        for irq in device_irqs(bdf):
            changed = pin_irq(irq, cpus)
            print(f"{bdf.name} irq {irq} -> {cpus} {'changed' if changed else 'unchanged'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
