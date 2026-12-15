#!/usr/bin/env python3
"""Content manifest for immutable gateway artifacts; no imports from the release."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

MODULES = ("orchestrator_gateway", "orchestrator_runtime", "orchestrator_contract")


def require_regular_if_present(path: Path) -> None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("gateway artifact entry must be a regular file")


def manifest(root, lock, *, partial=False):
    files = {}
    for name in MODULES:
        module = root / name
        if module.is_symlink() or (module.exists() and not module.is_dir()):
            raise ValueError("invalid gateway module directory")
        for p in sorted(module.rglob("*")):
            if p.is_symlink():
                raise ValueError("gateway artifacts must not contain symbolic links")
            if p.is_dir():
                continue
            require_regular_if_present(p)
            if "__pycache__" not in p.relative_to(root).parts and p.suffix != ".pyc":
                files[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    require_regular_if_present(lock)
    if not partial or lock.exists():
        files["gateway-requirements.lock"] = hashlib.sha256(lock.read_bytes()).hexdigest()
    if partial:
        return files
    if not all(any(k.startswith(name + "/") for k in files) for name in MODULES):
        raise ValueError("incomplete gateway artifact")
    return files


def manifest_digest(value):
    """Return a stable identity for the complete module and dependency-lock manifest."""
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def check_stage(root, lock, release, expected, *, complete):
    """Only missing files in an unsealed, matching stage may be filled in."""
    marker = root / "RELEASE_ID"
    seal = root / "ARTIFACT.json"
    for path in (root, marker, seal):
        if path.is_symlink():
            raise ValueError("gateway release paths must not be symbolic links")
    require_regular_if_present(marker)
    require_regular_if_present(seal)
    for name in expected:
        if name != "gateway-requirements.lock" and (root / name).is_dir():
            raise ValueError("gateway source must be a regular file")
    sealed = seal.exists()
    if (complete or sealed or marker.exists()) and marker.read_text().strip() != release:
        raise ValueError("gateway release identity mismatch")
    if sealed and json.loads(seal.read_text()) != expected:
        raise ValueError("existing artifact content is immutable")
    partial = not (sealed or complete)
    actual = manifest(root, lock, partial=partial)
    if not actual.items() <= expected.items() or (not partial and actual != expected):
        raise ValueError("gateway release content conflicts with controller manifest")


def main():
    a = argparse.ArgumentParser()
    a.add_argument("root", type=Path)
    a.add_argument("lock", type=Path)
    a.add_argument("--verify", type=Path)
    a.add_argument("--digest", action="store_true", help="print SHA-256 of the canonical content manifest")
    stage = a.add_mutually_exclusive_group()
    stage.add_argument("--preflight", metavar="RELEASE")
    stage.add_argument("--verify-stage", metavar="RELEASE")
    args = a.parse_args()
    if args.preflight is not None or args.verify_stage is not None:
        check_stage(args.root, args.lock, args.preflight or args.verify_stage, json.load(sys.stdin),
                    complete=args.verify_stage is not None)
        return
    actual = manifest(args.root, args.lock)
    if args.verify:
        expected = json.loads(args.verify.read_text())
        if actual != expected:
            raise SystemExit("gateway artifact content verification failed")
    elif args.digest:
        print(manifest_digest(actual))
    else:
        print(json.dumps(actual, sort_keys=True))


if __name__ == "__main__":
    main()
