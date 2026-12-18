"""Refuse to reconcile from a snapshot that disagrees with the approved release pin."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import yaml
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

REF = re.compile(r"^[0-9a-f]{40}$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
MISMATCH_EXIT = 78
DEFAULT_SPEC = "spec/aihost-system.spec.yml"
DEFAULT_TRUST_KEY = "trust/release-signing.pub"


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     prefix=f".{path.name}.", delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        except Exception:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def write_status(path: Path, payload: dict) -> None:
    atomic_write(path, json.dumps(payload, indent=2, sort_keys=True) + "\n")


def write_metrics(path: Path | None, target: str, status: str) -> None:
    if path is None:
        return
    safe_target = target.replace("\\", "\\\\").replace('"', '\\"')
    safe_status = status.replace("\\", "\\\\").replace('"', '\\"')
    ok = 1 if status == "ok" else 0
    text = (
        f'aihost_reconcile_preflight_ok{{target="{safe_target}",status="{safe_status}"}} {ok}\n'
        f'aihost_reconcile_preflight_mismatch{{target="{safe_target}"}} {1 - ok}\n'
    )
    atomic_write(path, text)


def snapshot_head(snapshot_dir: Path) -> str:
    output = subprocess.check_output(
        ["git", "-c", "safe.directory=*", "rev-parse", "HEAD"],
        cwd=snapshot_dir, text=True, stderr=subprocess.PIPE,
    )
    return output.strip()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _read_manifest(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("release manifest is not a JSON object")
    return data


def _load_trust_key(path: Path) -> Ed25519PublicKey:
    text = path.read_text(encoding="utf-8")
    pem = [line for line in text.splitlines() if not line.startswith("#") and line.strip()]
    key = serialization.load_pem_public_key("\n".join(pem).encode("utf-8"))
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("trusted release signing key must be Ed25519")
    return key


def _spec_release_digest(spec_path: Path) -> str:
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict):
        raise ValueError("system spec is not a mapping")
    value = spec.get("release_binding", {}).get("release_manifest_digest")
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise ValueError("system spec is not bound to a release manifest digest")
    return value


def _manifest_candidates(snapshot_dir: Path, manifest_ref: str) -> list[Path]:
    if manifest_ref == "auto":
        return sorted((snapshot_dir / "evidence/releases").glob("*/release-manifest.json"))
    return [Path(manifest_ref)]


def verify_release_provenance(snapshot_dir: Path, manifest_ref: str, spec_path: Path,
                              trust_key_path: Path) -> tuple[dict, str, str | None]:
    """Bind the approved snapshot to a signed release manifest matching the spec pin."""
    info: dict = {
        "release_manifest": None,
        "release_manifest_digest": None,
        "release_source_commit": None,
        "release_key_fingerprint": None,
    }
    try:
        expected = _spec_release_digest(spec_path)
    except (OSError, ValueError, yaml.YAMLError) as error:
        return info, "release_provenance_unbound", f"cannot read release binding: {error}"
    candidates = _manifest_candidates(snapshot_dir, manifest_ref)
    if not candidates:
        return info, "release_provenance_unbound", "no release manifest found for provenance binding"
    errors: list[str] = []
    signature_failures = 0
    for candidate in candidates:
        try:
            manifest = _read_manifest(candidate)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            errors.append(f"{candidate}: {error}")
            continue
        signature = manifest.get("signature")
        if not isinstance(signature, dict):
            errors.append(f"{candidate}: missing signature block")
            continue
        signed = signature.get("signed_payload_sha256")
        if not isinstance(signed, str) or not DIGEST.fullmatch(signed):
            errors.append(f"{candidate}: malformed signed payload digest")
            continue
        payload = canonical_json({k: v for k, v in manifest.items() if k != "signature"})
        if sha256_bytes(payload) != signed:
            errors.append(f"{candidate}: signed payload digest does not match manifest body")
            continue
        if signed != expected:
            # Historical bundles may coexist; auto-discovery selects the one
            # matching the spec binding. An explicit path must match.
            errors.append(f"{candidate}: manifest digest {signed} != spec binding {expected}")
            continue
        sig_path = candidate.with_name("release-manifest.sig")
        try:
            trust_key = _load_trust_key(trust_key_path)
            sig_doc = json.loads(sig_path.read_text(encoding="utf-8"))
            if sig_doc.get("algorithm") != "ed25519":
                raise ValueError("unsupported signature algorithm")
            signature_bytes = bytes.fromhex(str(sig_doc.get("signature", "")))
            trust_key.verify(signature_bytes, payload)
        except (OSError, ValueError, json.JSONDecodeError, InvalidSignature, TypeError) as error:
            signature_failures += 1
            errors.append(f"{candidate}: release signature verification failed: {error}")
            continue
        info.update({
            "release_manifest": str(candidate),
            "release_manifest_digest": signed,
            "release_source_commit": (manifest.get("source") or {}).get("commit"),
            "release_key_fingerprint": signature.get("key_fingerprint"),
        })
        return info, "ok", None
    message = "; ".join(errors) or "no valid signed release manifest matched the release binding"
    failure = "release_provenance_mismatch"
    if errors and signature_failures == len(errors):
        failure = "release_signature_invalid"
    return info, failure, message


def evaluate(snapshot_dir: Path, approved_file: Path, unit_ref: str | None,
             release_manifest: str | None = None, spec: Path | None = None,
             trust_key: Path | None = None) -> tuple[dict, str]:
    checked_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "target": None,
        "checked_at": checked_at,
        "ok": False,
        "status": "error",
        "failure_class": "preflight_error",
        "approved_ref": None,
        "snapshot_head": None,
        "unit_ref": unit_ref,
        "snapshot_dir": str(snapshot_dir),
        "approved_file": str(approved_file),
        "release_provenance": None,
        "release_manifest": None,
        "release_manifest_digest": None,
        "release_source_commit": None,
        "release_key_fingerprint": None,
    }
    try:
        approved_ref = approved_file.read_text(encoding="utf-8").strip()
    except OSError as error:
        payload["error"] = f"cannot read approved snapshot pin: {error}"
        return payload, "error"
    payload["approved_ref"] = approved_ref
    try:
        head = snapshot_head(snapshot_dir)
    except (OSError, subprocess.CalledProcessError) as error:
        payload["error"] = f"cannot read snapshot git HEAD: {error}"
        return payload, "error"
    payload["snapshot_head"] = head
    if not REF.fullmatch(approved_ref):
        payload["failure_class"] = "invalid_approved_ref"
        payload["error"] = f"approved snapshot pin is not a full commit: {approved_ref!r}"
        return payload, "error"
    if not unit_ref:
        payload["failure_class"] = "missing_unit_ref"
        payload["error"] = "AIHOST_SNAPSHOT_REF is not set"
        return payload, "error"
    if not REF.fullmatch(unit_ref):
        payload["failure_class"] = "invalid_unit_ref"
        payload["error"] = f"unit snapshot ref is not a full commit: {unit_ref!r}"
        return payload, "error"
    mismatches = []
    if head != approved_ref:
        mismatches.append(f"snapshot HEAD {head} != approved pin {approved_ref}")
    if unit_ref != approved_ref:
        mismatches.append(f"unit AIHOST_SNAPSHOT_REF {unit_ref} != approved pin {approved_ref}")
    if head != unit_ref:
        mismatches.append(f"snapshot HEAD {head} != unit AIHOST_SNAPSHOT_REF {unit_ref}")
    if mismatches:
        payload.update({
            "status": "mismatch",
            "failure_class": "snapshot_pin_mismatch",
            "error": "; ".join(mismatches),
        })
        return payload, "mismatch"
    if release_manifest:
        spec_path = spec if spec else snapshot_dir / DEFAULT_SPEC
        trust_path = trust_key if trust_key else snapshot_dir / DEFAULT_TRUST_KEY
        info, prov_status, prov_error = verify_release_provenance(
            snapshot_dir, release_manifest, spec_path, trust_path)
        payload.update(info)
        payload["release_provenance"] = prov_status
        if prov_status != "ok":
            payload.update({
                "status": "mismatch",
                "failure_class": prov_status,
                "error": prov_error,
            })
            return payload, "mismatch"
    payload.update({"ok": True, "status": "ok", "failure_class": None})
    return payload, "ok"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-dir", required=True, type=Path)
    parser.add_argument("--approved-file", required=True, type=Path)
    parser.add_argument("--status-file", required=True, type=Path)
    parser.add_argument("--metrics-file", type=Path)
    parser.add_argument("--target", default="ai-5820-01")
    parser.add_argument("--release-manifest",
                        help="release manifest path, or 'auto' to bind signed provenance")
    parser.add_argument("--spec", type=Path, help="system spec path for the release binding")
    parser.add_argument("--trust-key", type=Path, help="release signing public key")
    args = parser.parse_args(argv)
    payload, status = evaluate(args.snapshot_dir.absolute(), args.approved_file.absolute(),
                               os.environ.get("AIHOST_SNAPSHOT_REF"),
                               release_manifest=args.release_manifest, spec=args.spec,
                               trust_key=args.trust_key)
    payload["target"] = args.target
    payload["status"] = status
    write_status(args.status_file, payload)
    metrics_file = args.metrics_file
    if metrics_file is None:
        metrics_file = args.status_file.with_suffix(".prom")
    write_metrics(metrics_file, args.target, status)
    if status != "ok":
        print(f"reconcile preflight refused ({payload['failure_class']}): {payload['error']}",
              file=sys.stderr)
        return MISMATCH_EXIT
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
