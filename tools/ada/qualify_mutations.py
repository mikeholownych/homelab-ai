"""Run ADA through the repository harness after its independent integration."""
import argparse
import json
import importlib
from pathlib import Path
import sys



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        harness = importlib.import_module("scripts.mutation_test")
    except ModuleNotFoundError as exc:
        if exc.name not in ("scripts.mutation_test", "scripts"):
            raise
        print("BLOCKED: repository critical mutation harness is not present", file=sys.stderr)
        return 2
    required = {f"ADA-M{i:02d}" for i in range(1, 112)}
    if not required <= set(harness.CRITICAL_MUTATIONS):
        print("BLOCKED: shared harness lacks mandatory ADA registry integration", file=sys.stderr)
        return 2
    result = harness.run_all_mutations()
    args.output.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(f"{result['mutations_killed']}/{result['total_mutations']} KILLED")
    return 0 if result["all_killed"] else 1


if __name__ == "__main__":
    sys.exit(main())
