#!/usr/bin/env python3
"""Controller-side freshness validation for worker doctor evidence.

This is the controller-owned enforcement path (CTL-02). It independently
determines evidence freshness against the controller's trusted clock and
does NOT trust the worker's self-reported `fresh` field.

Usage:
  validate_doctor_freshness_controller.py <max_clock_skew_seconds>

Reads the base64-encoded report from stdin, validates freshness against
the controller's current time, exits 0 if valid, 3 if invalid.

Validation rules:
  - checked_at and expiry must parse as ISO-8601 datetimes
  - expiry must equal checked_at + ttl (within bounded clock skew)
  - expiry must be in the future relative to now (reject expired)
  - checked_at must not be in the future relative to now (reject future timestamps)
  - clock skew between checked_at and now must be bounded
"""

from __future__ import annotations

import base64
import json
import sys
from datetime import datetime, timezone, timedelta


def main() -> int:
    if len(sys.argv) != 3:
        print(
            "usage: validate_doctor_freshness_controller.py <max_clock_skew_seconds> <expected_ttl_seconds>",
            file=sys.stderr,
        )
        return 2

    try:
        max_clock_skew_seconds = int(sys.argv[1])
        expected_ttl = int(sys.argv[2])
        if max_clock_skew_seconds < 0 or expected_ttl <= 0:
            raise ValueError("invalid bounds")
    except ValueError:
        print(
            "error: max_clock_skew_seconds must be an integer",
            file=sys.stderr,
        )
        return 2

    encoded = sys.stdin.read()
    try:
        report = json.loads(base64.b64decode(encoded.strip(), validate=True))
        if not isinstance(report, dict):
            raise ValueError("report must be an object")
    except Exception as exc:  # pragma: no cover - defensive
        print(f"error: cannot decode report: {exc}", file=sys.stderr)
        return 3

    now = datetime.now(timezone.utc)

    # Validate checked_at and expiry parse as ISO-8601 datetimes.
    try:
        checked = datetime.fromisoformat(
            report["checked_at"].replace("Z", "+00:00")
        )
        expires = datetime.fromisoformat(report["expiry"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError) as exc:
        print(
            f"CTL-02 FRESHNESS FAILED: invalid timestamps: {exc}",
            file=sys.stderr,
        )
        return 3

    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=timezone.utc)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)

    # Reject future checked_at timestamps (within bounded skew).
    if checked > now + timedelta(seconds=max_clock_skew_seconds):
        print(
            "CTL-02 FRESHNESS FAILED: checked_at is in the future relative to "
            f"trusted time {now.isoformat()}",
            file=sys.stderr,
        )
        return 3

    # Reject expired reports.
    if expires <= now:
        print(
            f"CTL-02 FRESHNESS FAILED: report expired at "
            f"{expires.isoformat()}; trusted time is {now.isoformat()}",
            file=sys.stderr,
        )
        return 3

    # Expiry must match checked_at + ttl within bounded skew.
    ttl_seconds = report.get("report_ttl_seconds", 0)
    if type(ttl_seconds) is not int or ttl_seconds != expected_ttl:
        print("CTL-02 FRESHNESS FAILED: unexpected TTL", file=sys.stderr)
        return 3
    expected_expiry = checked + timedelta(seconds=ttl_seconds)
    if abs((expires - expected_expiry).total_seconds()) > max_clock_skew_seconds:
        print(
            "CTL-02 FRESHNESS FAILED: expiry "
            f"{expires.isoformat()} inconsistent with checked_at "
            f"{checked.isoformat()} + ttl {ttl_seconds}s",
            file=sys.stderr,
        )
        return 3

    print("Controller-side freshness validation OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
