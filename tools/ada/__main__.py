"""Offline-only ADA operator entry point."""
import argparse
import json
from pathlib import Path
import sys

from . import assurance as ada


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("verify", "install", "publish", "restore", "sbom"))
    for name in ("artifacts", "manifest", "policy", "approval", "signature"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--policy-pin", required=True, help="SHA-256 from independent trusted policy channel")
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--store", type=Path)
    parser.add_argument("--venv-dir", default="venv")
    args = parser.parse_args()
    try:
        manifest, policy, approval = [ada.decode(ada.bounded_read(p, 8 * 1024 * 1024))
                                     for p in (args.manifest, args.policy, args.approval)]
        signature = ada.bounded_read(args.signature, 1024).decode("ascii").strip()
        inputs = (args.artifacts, manifest, policy, approval, signature, args.policy_pin)
        if args.operation == "verify":
            result = {"manifest_sha256": ada.verify_bundle(*inputs)}
        elif args.operation == "install":
            if not args.destination:
                parser.error("--destination is required")
            result = ada.install(*inputs, args.destination, args.venv_dir)
        elif args.operation == "publish":
            if not args.store:
                parser.error("--store is required")
            result = ada.publish_bundle(*inputs, args.store)
        elif args.operation == "restore":
            if not args.store or not args.destination:
                parser.error("--store and --destination are required")
            result = ada.restore_bundle(*inputs[1:], args.store, args.destination)
        else:
            ada.verify_bundle(*inputs)
            result = ada.sbom(manifest)
        print(json.dumps(result, sort_keys=True, indent=2))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"ADA rejected: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
