#!/usr/bin/env python3
"""Validate an agent worker doctor report against the JSON schema.

Reads the report from stdin and the schema path from argv[1].
Exits 0 if valid, 3 if invalid.
"""
import json
import sys
import jsonschema


def main() -> int:
    schema_path = sys.argv[1]
    schema = json.load(open(schema_path, encoding="utf-8"))
    try:
        report = json.load(sys.stdin)
    except (ValueError, UnicodeError):
        print("Invalid report JSON", file=sys.stderr)
        return 3
    validator = jsonschema.Draft202012Validator(schema)
    errors = [f"{e.json_path}: {e.message}" for e in validator.iter_errors(report)]
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 3
    print("schema validation OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
