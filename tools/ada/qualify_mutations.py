"""Run ADA through the repository harness after its independent integration."""
import argparse
import json
import importlib
from pathlib import Path
import sys

from .mutations import register


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ada-only", action="store_true")
    args = parser.parse_args()
    try:
        harness = importlib.import_module("scripts.mutation_test")
    except ModuleNotFoundError as exc:
        if exc.name not in ("scripts.mutation_test", "scripts"):
            raise
        print("BLOCKED: repository critical mutation harness is not present", file=sys.stderr)
        return 2
    additions = {}
    register(additions)
    if set(additions) & set(harness.CRITICAL_MUTATIONS):
        raise ValueError("duplicate mutation identity")
    if args.ada_only:
        harness.CRITICAL_MUTATIONS.clear()
    harness.CRITICAL_MUTATIONS.update(additions)
    result = harness.run_all_mutations()
    args.output.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(f"{result['mutations_killed']}/{result['total_mutations']} KILLED")
    return 0 if result["all_killed"] else 1


if __name__ == "__main__":
    sys.exit(main())
