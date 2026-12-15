#!/usr/bin/env python3
"""Idempotently enforce a CPU governor and energy-performance preference.

Writes scaling_governor / energy_performance_preference for every online CPU.
Compares current values first so repeated runs make no changes.

Exit codes:
  0  state matched (or --validate found no mismatch)
  3  changes were applied
  4  (--validate only) active state does not match the requested values
  5  requested attribute does not exist on this platform (e.g. no EPP on
     CPUs without amd-pstate/intel_pstate support) - recorded, never fatal
  1  hard failure (permission denied, write error, no cpufreq at all)
"""

import argparse
import json
import re
import sys
from pathlib import Path


def online_cpus() -> list[Path]:
    base = Path("/sys/devices/system/cpu")
    try:
        online = (base / "online").read_text().strip()
    except OSError:
        return []
    indices = set()
    for span in online.split(","):
        if not re.fullmatch(r"[0-9]+(?:-[0-9]+)?", span):
            return []
        bounds = span.split("-")
        first, last = int(bounds[0]), int(bounds[-1])
        if first > last:
            return []
        indices.update(range(first, last + 1))
    return [base / f"cpu{index}" for index in sorted(indices)]


def apply_to_cpus(attribute, value, validate_only):
    changed = 0
    mismatched = []
    cpus = online_cpus()
    if not cpus:
        print(json.dumps({"status": "unavailable", "reason": "online CPU list unavailable or invalid"}))
        return 1 if attribute == "scaling_governor" else 5
    missing_attribute = False
    for cpu in cpus:
        attribute_path = cpu / "cpufreq" / attribute
        if not attribute_path.exists():
            missing_attribute = True
            continue
        try:
            current = attribute_path.read_text().strip()
        except PermissionError as error:
            print(json.dumps({"status": "error", "reason": f"{attribute_path}: {error}"}))
            return 1
        except OSError as error:
            print(json.dumps({"status": "error", "reason": f"{attribute_path}: {error}"}))
            return 1
        if current == value:
            continue
        mismatched.append({"cpu": cpu.name, "current": current, "expected": value})
        if not validate_only:
            try:
                attribute_path.write_text(f"{value}\n")
                changed += 1
            except (OSError, PermissionError) as error:
                print(json.dumps({"status": "error", "reason": f"{attribute_path}: {error}"}))
                return 1
    if missing_attribute:
        print(json.dumps({
            "status": "unavailable",
            "reason": f"{attribute} not exposed by this platform's cpufreq driver",
            "cpu_count": len(cpus),
            "mismatched": mismatched,
        }))
        if attribute == "scaling_governor":
            return 1
        if validate_only and mismatched:
            return 4
        return 3 if changed else 5

    result = {
        "status": "matched" if not mismatched else ("validated-mismatch" if validate_only else "applied"),
        "changed": 0 if validate_only else changed,
        "mismatched": mismatched,
        "cpu_count": len(cpus),
    }
    print(json.dumps(result))
    if mismatched and validate_only:
        return 4
    return 3 if changed else 0


def main():
    parser = argparse.ArgumentParser(description="Set CPU governor or EPP across all CPUs")
    parser.add_argument("--governor", default=None)
    parser.add_argument("--epp", default=None)
    parser.add_argument("--validate", action="store_true", help="Only verify; change nothing")
    args = parser.parse_args()
    codes = []
    if args.governor:
        codes.append(apply_to_cpus("scaling_governor", args.governor, args.validate))
    if args.epp and 1 not in codes:
        codes.append(apply_to_cpus("energy_performance_preference", args.epp, args.validate))
    # Unsupported optional EPP cannot hide errors, validation drift or successful writes.
    raise SystemExit(next((code for code in (1, 4, 3, 5) if code in codes), 0))


if __name__ == "__main__":
    main()
