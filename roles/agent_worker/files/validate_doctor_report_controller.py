#!/usr/bin/env python3
"""Validate an agent worker doctor report against the pinned JSON schema.

This is the controller-side validation of evidence returned by the agent
worker role. It runs on the controller (not the managed node) and uses the
authoritative pinned schema from the repository. Worker-side validation
remains supplementary and does not substitute for this controller check.

Usage:
  validate_doctor_report_controller.py <schema_path>

Reads the base64-encoded report from stdin, validates against the schema,
exits 0 if valid, 3 if invalid.
"""

from __future__ import annotations

import base64
import json
import sys

import jsonschema


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: validate_doctor_report_controller.py <schema_path>",
              file=sys.stderr)
        return 2

    schema_path = sys.argv[1]
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)

    encoded = sys.stdin.read()
    try:
        report = json.loads(base64.b64decode(encoded.strip(), validate=True))
    except (ValueError, UnicodeError):
        print("Invalid report encoding", file=sys.stderr)
        return 3

    validator = jsonschema.Draft202012Validator(schema)
    errors = [f"{e.json_path}: {e.message}" for e in validator.iter_errors(report)]
    if errors:
        print("CONTROLLER-SIDE SCHEMA VALIDATION FAILED:", file=sys.stderr)
        print("\n".join(errors), file=sys.stderr)
        return 3

    print("Controller-side schema validation OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
