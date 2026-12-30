#!/usr/bin/env python3
"""Controller-side invocation identity validation for worker doctor evidence.

This is the controller-owned enforcement path (CTL-03). It binds returned
evidence to the specific controller-initiated invocation and rejects
missing, incorrect, or previous invocation identifiers.

Usage:
  validate_doctor_invocation_controller.py <expected_invocation_id>

Reads the base64-encoded report from stdin, validates invocation identity,
exits 0 if valid, 3 if invalid.

Validation rules:
  - invocation_id must be present
  - invocation_id must match the expected invocation ID
  - Missing or incorrect invocation identity is rejected
"""

from __future__ import annotations

import base64
import json
import sys


def main() -> int:
    if len(sys.argv) != 2:
        print(
            "usage: validate_doctor_invocation_controller.py <expected_invocation_id>",
            file=sys.stderr,
        )
        return 2

    expected_invocation_id = sys.argv[1]

    encoded = sys.stdin.read()
    try:
        report = json.loads(base64.b64decode(encoded.strip(), validate=True))
        if not isinstance(report, dict):
            raise ValueError("report must be an object")
    except Exception as exc:  # pragma: no cover - defensive
        print(f"error: cannot decode report: {exc}", file=sys.stderr)
        return 3

    invocation_id = report.get("invocation_id")
    if not invocation_id:
        print(
            "CTL-03 INVOCATION FAILED: invocation_id is missing from evidence",
            file=sys.stderr,
        )
        return 3

    if invocation_id != expected_invocation_id:
        print(
            "CTL-03 INVOCATION FAILED: invocation_id mismatch: "
            f"expected '{expected_invocation_id}', got '{invocation_id}'",
            file=sys.stderr,
        )
        return 3

    print("Controller-side invocation identity validation OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
