#!/usr/bin/env python3
"""Verify the signed release manifest against the spec, all assurance records and the tracker."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    module_spec = importlib.util.spec_from_file_location(name, path)
    assert module_spec and module_spec.loader
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--bundle", type=Path, help="release bundle directory (default: latest)")
    parser.add_argument("--public-key", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--output", type=Path, help="optional JSON receipt output")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    rb = load_module("release_bundle", root / "scripts/release-bundle.py")
    ac = load_module("assurance_case", root / "scripts/assurance_case.py")
    trust_key = args.public_key or (root / "trust/release-signing.pub")
    if args.bundle:
        bundle = args.bundle.resolve()
    else:
        manifests = sorted((root / "evidence/releases").glob("*/release-manifest.json"))
        if not manifests:
            print("verify-release-manifest: no release manifest", file=sys.stderr)
            return 1
        bundle = manifests[-1].parent
    errors = rb.verify_bundle_errors(bundle, trust_key, root)
    manifest = json.loads((bundle / "release-manifest.json").read_text(encoding="utf-8"))
    payload_digest = manifest.get("signature", {}).get("signed_payload_sha256")
    spec = rb.load_spec(root / "spec/aihost-system.spec.yml")
    if spec.get("release_binding", {}).get("release_manifest_digest") != payload_digest:
        errors.append("release pin does not match signed manifest payload digest")

    tracker_path = root / "assurance/EPQ-1.0-tracker.json"
    records_dir = root / "assurance/records"
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        valid_rc = ac.validate(root)
        verify_rc = ac.verify(root, bundle / "release-manifest.json")
    if valid_rc != 0:
        errors.append("assurance validation failed")
    if verify_rc != 0:
        errors.append("assurance verification failed")
    tracker = json.loads(tracker_path.read_text(encoding="utf-8"))
    records = ac.load_records(root)
    record_digests = {epq_id: sha256_file(records_dir / f"{epq_id}.json") for epq_id in sorted(records)}
    records_digest = hashlib.sha256(
        json.dumps(record_digests, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    tracker_digest = sha256_file(tracker_path)
    if tracker.get("satisfied") != 16 or tracker.get("total") != 16:
        errors.append(f"tracker is not 16/16 ({tracker.get('satisfied')}/{tracker.get('total')})")
    if tracker.get("release_manifest_digest") != payload_digest:
        errors.append("tracker release_manifest_digest does not match signed manifest")
    if records_dir.is_dir():
        stale = []
        for epq_id, record in records.items():
            if record.get("release", {}).get("release_manifest_digest") != payload_digest:
                stale.append(epq_id)
        if stale:
            errors.append("records not bound to signed manifest: " + ",".join(sorted(stale)))
    receipt = {
        "schema_version": "1.0.0",
        "ok": not errors,
        "errors": errors,
        "bundle": str(bundle),
        "release_id": manifest.get("release_id"),
        "release_manifest_digest": payload_digest,
        "source_commit": manifest.get("source", {}).get("commit"),
        "system_spec_digest": manifest.get("system_spec", {}).get("sha256"),
        "tracker_path": str(tracker_path.relative_to(root)),
        "tracker_sha256": tracker_digest,
        "tracker_satisfied": tracker.get("satisfied"),
        "tracker_total": tracker.get("total"),
        "records_digest": records_digest,
        "record_sha256": record_digests,
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(receipt, sort_keys=True))
    elif errors:
        print("\n".join(errors), file=sys.stderr)
    else:
        print("verify-release-manifest: OK")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
