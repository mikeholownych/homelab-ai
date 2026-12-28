#!/usr/bin/env python3
"""Controller-side worker identity validation for worker doctor evidence.

This is the controller-owned enforcement path (CTL-04). It independently
verifies the relationship between inventory identity, expected hostname,
worker identity, observed hostname, and invocation identity.

Usage:
  validate_doctor_identity_controller.py <expected_hostname> <expected_worker_id>

Reads the base64-encoded report from stdin, validates identity binding,
exits 0 if valid, 3 if invalid.

Validation rules:
  - observed hostname must match expected_hostname
  - worker_id must match expected_worker_id
  - Mismatched identity is rejected
"""

from __future__ import annotations

import base64
import json
import sys


def main() -> int:
    if len(sys.argv) != 3:
        print(
            "usage: validate_doctor_identity_controller.py "
            "<expected_hostname> <expected_worker_id>",
            file=sys.stderr,
        )
        return 2

    expected_hostname = sys.argv[1]
    expected_worker_id = sys.argv[2]

    encoded = sys.stdin.read()
    try:
        report = json.loads(base64.b64decode(encoded.strip(), validate=True))
        if not isinstance(report, dict):
            raise ValueError("report must be an object")
    except Exception as exc:  # pragma: no cover - defensive
        print(f"error: cannot decode report: {exc}", file=sys.stderr)
        return 3

    observed = report.get("observed")
    if not isinstance(observed, dict):
        print("CTL-04 IDENTITY FAILED: invalid observed object", file=sys.stderr)
        return 3
    observed_hostname = observed.get("hostname")
    if not observed_hostname:
        print(
            "CTL-04 IDENTITY FAILED: observed hostname is missing from evidence",
            file=sys.stderr,
        )
        return 3

    if observed_hostname != expected_hostname:
        print(
            "CTL-04 IDENTITY FAILED: hostname mismatch: "
            f"expected '{expected_hostname}', got '{observed_hostname}'",
            file=sys.stderr,
        )
        return 3

    worker_id = report.get("worker_id")
    if not worker_id:
        print(
            "CTL-04 IDENTITY FAILED: worker_id is missing from evidence",
            file=sys.stderr,
        )
        return 3

    if worker_id != expected_worker_id:
        print(
            "CTL-04 IDENTITY FAILED: worker_id mismatch: "
            f"expected '{expected_worker_id}', got '{worker_id}'",
            file=sys.stderr,
        )
        return 3

    print("Controller-side identity validation OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
