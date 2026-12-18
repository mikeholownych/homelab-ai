#!/usr/bin/env python3
"""Verify a release bundle's SBOM/attestations and emit a provenance statement.

Works for an unsigned CI candidate bundle and for the offline-signed release
bundle. When a CI verification receipt is supplied, its digest and test counts
are bound into the provenance statement.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--tests-receipt", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-signed", action="store_true")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    bundle = args.bundle.resolve()
    rb = load_module("release_bundle", root / "scripts/release-bundle.py")
    manifest = json.loads((bundle / "release-manifest.json").read_text(encoding="utf-8"))
    errors = rb.validate_manifest(manifest)
    payload = rb.canonical_json({k: v for k, v in manifest.items() if k != "signature"})
    payload_digest = rb.sha256_bytes(payload)
    if payload_digest != manifest["signature"]["signed_payload_sha256"]:
        errors.append("signed payload digest does not match manifest body")
    spec = rb.load_spec(root / "spec/aihost-system.spec.yml")
    stable_spec = rb.sha256_bytes(rb.normalized_spec_bytes(spec))
    if stable_spec != manifest["system_spec"]["sha256"]:
        errors.append("system spec digest does not match manifest")
    sbom_path = bundle / manifest["sbom"]["path"]
    if not sbom_path.is_file() or rb.sha256_bytes(rb.canonical_json(rb.load_json(sbom_path))) != manifest["sbom"]["sha256"]:
        errors.append("SBOM digest does not match manifest")
    attestations_path = bundle / "attestations.json"
    if (not attestations_path.is_file()
            or rb.sha256_bytes(rb.canonical_json(rb.load_json(attestations_path)))
            != rb.canonical_attestation_digest(manifest)):
        errors.append("attestation index does not match manifest")
    subject_digests = {s["sha256"] for s in manifest["subjects"]}
    for subject in manifest["subjects"]:
        if subject["kind"] not in rb.LOCAL_KINDS:
            continue
        path = root / subject["path_or_ref"]
        if not path.is_file() or path.is_symlink() or rb.sha256_file(path) != subject["sha256"]:
            errors.append(f"release subject digest mismatch: {subject['path_or_ref']}")
    for attestation in manifest["attestations"]:
        if attestation["subject_sha256"] not in subject_digests:
            errors.append("attestation subject not in manifest")
        predicate = bundle / attestation["predicate_path"]
        if not predicate.is_file() or rb.sha256_bytes(rb.canonical_json(rb.load_json(predicate))) != attestation["predicate_sha256"]:
            errors.append(f"attestation predicate mismatch: {attestation['predicate_path']}")
    signature_path = bundle / "release-manifest.sig"
    signature_present = signature_path.is_file()
    if args.require_signed and not signature_present:
        errors.append("signed release bundle required but release-manifest.sig is missing")
    if signature_present:
        trust_key = root / "trust/release-signing.pub"
        errors.extend(rb.verify_bundle_errors(bundle, trust_key, root))

    receipt = None
    if args.tests_receipt:
        if not args.tests_receipt.is_file():
            errors.append("tests receipt is missing")
        else:
            data = json.loads(args.tests_receipt.read_text(encoding="utf-8"))
            if not data.get("ok"):
                errors.append("tests receipt is not ok")
            if data.get("release_manifest_digest") != payload_digest and data.get("candidate_payload_digest") not in (None, payload_digest):
                errors.append("tests receipt is not bound to this release candidate digest")
            receipt = {
                "path": str(args.tests_receipt),
                "sha256": sha256_file(args.tests_receipt),
                "commit": data.get("commit"),
                "fast_gate_tests_passed": (data.get("fast_gate") or {}).get("tests_passed"),
                "fast_gate_exit_code": (data.get("fast_gate") or {}).get("exit_code"),
                "make_epq_exit_code": (data.get("make_epq") or {}).get("exit_code"),
            }

    doc = {
        "schema_version": "1.0.0",
        "evidence_id": "EPQ-WAVE4-RELEASE-PROVENANCE",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "release_id": manifest.get("release_id"),
        "release_manifest_digest": payload_digest,
        "source": manifest.get("source"),
        "system_spec_sha256": stable_spec,
        "subjects": len(manifest.get("subjects", [])),
        "sbom": manifest.get("sbom"),
        "attestations": len(manifest.get("attestations", [])),
        "attestations_sha256": rb.canonical_attestation_digest(manifest),
        "signature_present": signature_present,
        "signature_method": manifest.get("signature", {}).get("method"),
        "trust_anchor": "trust/release-signing.pub",
        "tests_receipt": receipt,
        "ok": not errors,
        "errors": errors,
    }
    doc["digest"] = hashlib.sha256(
        json.dumps({k: v for k, v in doc.items() if k != "digest"},
                   sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.output:
        pass
    print(json.dumps({"ok": doc["ok"], "signed": signature_present,
                      "release_manifest_digest": payload_digest,
                      "subjects": doc["subjects"], "attestations": doc["attestations"],
                      "output": str(args.output)}, sort_keys=True))
    return 0 if doc["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
