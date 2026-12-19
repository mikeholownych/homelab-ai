#!/usr/bin/env python3
"""EPQ-02 deterministic release bundle builder and fail-closed verifier.

The private signing key is never read from or written to this repository.  The
builder emits a canonical unsigned payload; an operator signs that payload
offline with Ed25519; ``sign`` stores only the detached signature.  Verification
loads the public key from ``trust/release-signing.pub`` and refuses to proceed
on any mismatch, missing file, or malformed trust anchor.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import jsonschema
import yaml
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_SCHEMA = ROOT / "schemas/release-manifest.schema.json"
SPEC_PATH = ROOT / "spec/aihost-system.spec.yml"
DEFAULT_TRUST_KEY = ROOT / "trust/release-signing.pub"
GATEWAY_MODULES = ("orchestrator_gateway", "orchestrator_runtime", "orchestrator_contract")
LOCAL_KINDS = {
    "gateway-code", "gateway-lock", "ansible-role", "playbook", "config-template",
    "python-wheel-lock", "rust-lock", "host-config",
}
REMOTE_KINDS = {"container-image", "engine-binary", "model-artifact"}


class ReleaseError(Exception):
    """Fail-closed verification or build error."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReleaseError(f"cannot read JSON {path}: {exc}") from exc


def load_spec(path: Path = SPEC_PATH) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ReleaseError(f"cannot read system spec {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ReleaseError("system spec must be a mapping")
    return data


def normalized_spec_bytes(spec: dict[str, Any]) -> bytes:
    """Canonical spec bytes with the circular release-binding digest nulled."""
    value = copy.deepcopy(spec)
    binding = value.get("release_binding")
    if isinstance(binding, dict):
        binding["release_manifest_digest"] = None
    return yaml.safe_dump(value, sort_keys=True, allow_unicode=True, width=4096).encode("utf-8")


def load_public_key(path: Path) -> Ed25519PublicKey:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReleaseError(f"trusted release public key is missing: {path}") from exc
    pem_lines = [line for line in text.splitlines() if not line.startswith("#") and line.strip()]
    try:
        key = serialization.load_pem_public_key("\n".join(pem_lines).encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise ReleaseError(f"trusted release public key is malformed: {path}") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise ReleaseError("release signing key must be Ed25519")
    return key


def key_fingerprint(key: Ed25519PublicKey) -> str:
    der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return "sha256:" + sha256_bytes(der)


def validate_manifest(manifest: Any) -> list[str]:
    schema = load_json(MANIFEST_SCHEMA)
    validator = jsonschema.Draft202012Validator(schema)
    return sorted(error.message for error in validator.iter_errors(manifest))


def git_output(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, text=True
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ReleaseError(f"git {' '.join(args)} failed: {exc}") from exc
    return result.stdout.strip()


def source_identity(root: Path) -> dict[str, Any]:
    status = git_output(root, "status", "--porcelain")
    if status:
        raise ReleaseError("refusing to build a release from a dirty working tree")
    commit = git_output(root, "rev-parse", "HEAD")
    tree = git_output(root, "rev-parse", "HEAD^{tree}")
    if not re.fullmatch(r"[a-f0-9]{40}", commit) or not re.fullmatch(r"[a-f0-9]{40}", tree):
        raise ReleaseError("invalid git commit/tree identity")
    return {
        "repository": git_output(root, "remote", "get-url", "origin") or "local",
        "commit": commit,
        "tree_sha": tree,
        "dirty": False,
    }


def local_subjects(root: Path, spec: dict[str, Any]) -> list[dict[str, Any]]:
    subjects: list[dict[str, Any]] = []

    def add(path: Path, kind: str, version: str, *, name: str | None = None) -> None:
        rel = path.relative_to(root).as_posix()
        if not path.is_file() or path.is_symlink():
            raise ReleaseError(f"release subject is not a regular file: {rel}")
        subjects.append({
            "name": name or rel,
            "kind": kind,
            "path_or_ref": rel,
            "sha256": sha256_file(path),
            "size_bytes": path.stat().st_size,
            "version": version,
        })

    # The system spec is bound by the dedicated ``system_spec`` section using a
    # release-stable digest; it is not a raw local subject (binding is circular).
    for rel, kind in (
        ("requirements.txt", "python-wheel-lock"),
        ("requirements-quality.lock", "python-wheel-lock"),
        ("requirements-gateway-test.lock", "python-wheel-lock"),
        ("roles/orchestrator_gateway/files/gateway-requirements.lock", "gateway-lock"),
        ("vllm-top/Cargo.lock", "rust-lock"),
        ("requirements.yml", "ansible-role"),
    ):
        add(root / rel, kind, spec["spec_revision"])
    for module in GATEWAY_MODULES:
        directory = root / module
        if not directory.is_dir() or directory.is_symlink():
            raise ReleaseError(f"gateway module directory is missing: {module}")
        for path in sorted(directory.rglob("*")):
            rel = path.relative_to(root).parts
            if path.is_symlink() or "__pycache__" in rel or path.suffix == ".pyc":
                continue
            if path.is_file():
                add(path, "gateway-code", spec["spec_revision"])
    for path in sorted((root / "inventory/production/host_vars").glob("*.yml")):
        if path.name != "TEMPLATE.yml":
            add(path, "host-config", spec["spec_revision"])
    for path in sorted((root / "profiles/hardware").glob("*.yml")):
        if path.name not in {"template.yml", "vm_standard.yml"}:
            add(path, "host-config", spec["spec_revision"])
    add(root / "tasks/system_spec_preflight.yml", "config-template", spec["spec_revision"])
    return subjects


def artifact_subjects(spec: dict[str, Any]) -> list[dict[str, Any]]:
    subjects: list[dict[str, Any]] = []
    for name, model in sorted(spec.get("models", {}).items()):
        if model.get("lifecycle") != "active":
            continue
        digests = model.get("artifact_sha256", [])
        paths = model.get("artifact_paths", [])
        for index, digest in enumerate(digests):
            ref = paths[index] if index < len(paths) else model.get("source_repo", name)
            subjects.append({
                "name": f"model:{name}:{index}",
                "kind": "model-artifact",
                "path_or_ref": ref,
                "sha256": digest,
                "size_bytes": 0,
                "version": model.get("source_revision", spec["spec_revision"]),
            })
    for name, engine in sorted(spec.get("engines", {}).items()):
        if engine.get("lifecycle") != "active":
            continue
        digest = str(engine.get("runtime_digest", "")).removeprefix("sha256:")
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ReleaseError(f"engine {name} has no SHA-256 runtime digest")
        kind = "container-image" if engine.get("type") == "llama.cpp-sycl" else "engine-binary"
        subjects.append({
            "name": f"engine:{name}",
            "kind": kind,
            "path_or_ref": engine.get("version_or_revision", name),
            "sha256": digest,
            "size_bytes": 0,
            "version": engine.get("version_or_revision", spec["spec_revision"]),
        })
    return subjects


def build_sbom(root: Path, spec: dict[str, Any], subjects: list[dict[str, Any]], created_at: str) -> dict[str, Any]:
    components: list[dict[str, Any]] = []

    def add_pypi(lock: Path) -> None:
        for raw in lock.read_text(encoding="utf-8").splitlines():
            line = raw.strip().rstrip("\\").strip()
            if not line or line.startswith("#") or "==" not in line:
                continue
            name, version = line.split("==", 1)
            component: dict[str, Any] = {
                "type": "library",
                "name": name.strip().lower().replace("_", "-"),
                "version": version.strip(),
                "purl": f"pkg:pypi/{name.strip().lower().replace('_', '-')}@{version.strip()}",
            }
            match = re.search(r"--hash=sha256:([a-f0-9]{64})", raw)
            if match:
                component["hashes"] = [{"alg": "SHA-256", "content": match.group(1)}]
            components.append(component)

    for rel in (
        "requirements.txt",
        "requirements-quality.lock",
        "requirements-gateway-test.lock",
        "roles/orchestrator_gateway/files/gateway-requirements.lock",
    ):
        add_pypi(root / rel)

    cargo_text = (root / "vllm-top/Cargo.lock").read_text(encoding="utf-8")
    for block in cargo_text.split("[[package]]")[1:]:
        name_match = re.search(r'^name = "([^"]+)"', block, re.MULTILINE)
        version_match = re.search(r'^version = "([^"]+)"', block, re.MULTILINE)
        if name_match and version_match:
            components.append({
                "type": "library",
                "name": name_match.group(1),
                "version": version_match.group(1),
                "purl": f"pkg:cargo/{name_match.group(1)}@{version_match.group(1)}",
            })

    for subject in subjects:
        if subject["kind"] not in REMOTE_KINDS:
            continue
        components.append({
            "type": "file" if subject["kind"] == "model-artifact" else "container",
            "name": subject["name"],
            "version": subject["version"],
            "hashes": [{"alg": "SHA-256", "content": subject["sha256"]}],
            "properties": [{"name": "aihost:path_or_ref", "value": subject["path_or_ref"]}],
        })

    components.sort(key=lambda item: (item["type"], item["name"], item["version"], item.get("purl", "")))
    serial_suffix = sha256_bytes(canonical_json(components))
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{serial_suffix[:8]}-{serial_suffix[8:12]}-{serial_suffix[12:16]}-{serial_suffix[16:20]}-{serial_suffix[20:32]}",
        "version": 1,
        "metadata": {
            "timestamp": created_at,
            "component": {
                "type": "application",
                "name": "aihost-production",
                "version": spec["spec_revision"],
                "bom-ref": "aihost-production",
            },
        },
        "components": components,
    }


def build_attestations(
    spec: dict[str, Any],
    subjects: list[dict[str, Any]],
    created_at: str,
    observer: str,
) -> list[dict[str, Any]]:
    attestations: list[dict[str, Any]] = []
    for subject in subjects:
        if subject["kind"] not in REMOTE_KINDS:
            continue
        if subject["kind"] == "model-artifact":
            model_name = subject["name"].split(":", 2)[1]
            model = spec["models"][model_name]
            predicate: dict[str, Any] = {
                "subject_sha256": subject["sha256"],
                "predicate_type": "model-hash",
                "source_repo": model.get("source_repo"),
                "source_revision": model.get("source_revision"),
                "artifact_path": subject["path_or_ref"],
                "qualification": model.get("qualification", {}),
            }
        else:
            engine_name = subject["name"].split(":", 1)[1]
            engine = spec["engines"][engine_name]
            predicate = {
                "subject_sha256": subject["sha256"],
                "predicate_type": "container-digest" if subject["kind"] == "container-image" else "engine-hash",
                "engine_type": engine.get("type"),
                "version_or_revision": engine.get("version_or_revision"),
                "runtime_digest": engine.get("runtime_digest"),
            }
        safe_name = re.sub(r"[^a-z0-9._-]+", "-", subject["name"].lower())
        predicate_path = f"attestations/{safe_name}.json"
        attestations.append({
            "subject_sha256": subject["sha256"],
            "predicate_type": predicate["predicate_type"],
            "predicate_path": predicate_path,
            "predicate_sha256": sha256_bytes(canonical_json(predicate)),
            "observed_at": created_at,
            "observer": observer,
        })
        predicate["predicate_path"] = predicate_path
        predicate["observer"] = observer
        predicate["observed_at"] = created_at
        # The digest above covers the predicate *without* envelope metadata so
        # that regenerating the same release with a new timestamp is stable.
        (subject["_predicate_path"], subject["_predicate_bytes"]) = (
            Path(predicate_path), canonical_json(predicate_without_envelope(predicate))
        )
    return attestations


def predicate_without_envelope(predicate: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in predicate.items()
        if key not in {"predicate_path", "observer", "observed_at"}
    }


def prune_superseded_bundles(root: Path, output: Path) -> list[str]:
    """Remove older bundles when publishing a new bundle under evidence/releases.

    The repository keeps exactly one active signed bundle. Earlier bundles fail
    verification as soon as the system spec release binding advances, so a new
    build removes superseded sibling bundles automatically instead of leaving
    stale evidence that breaks repository quality gates.
    """
    releases_dir = (root / "evidence/releases").resolve()
    output = output.resolve()
    if output.parent != releases_dir:
        return []
    removed: list[str] = []
    for child in sorted(releases_dir.iterdir(), key=lambda path: path.name):
        if child.name == output.name or child.is_symlink() or not child.is_dir():
            continue
        if not any(
            (child / name).is_file()
            for name in ("release-manifest.json", "release-manifest.payload.json", "SHA256SUMS")
        ):
            continue
        shutil.rmtree(child)
        removed.append(child.name)
    return removed


def build_bundle(args: argparse.Namespace) -> int:
    root = ROOT if args.root is None else Path(args.root).resolve()
    output = Path(args.output).resolve()
    if output.exists() and any(output.iterdir()):
        raise ReleaseError(f"release output directory must be empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    spec = load_spec(root / "spec/aihost-system.spec.yml")
    source = source_identity(root)
    public_key = load_public_key(Path(args.public_key))
    subjects = local_subjects(root, spec) + artifact_subjects(spec)
    sbom = build_sbom(root, spec, subjects, args.created_at)
    attestations = build_attestations(spec, subjects, args.created_at, args.observer)

    manifest = {
        "schema_version": "1.0.0",
        "release_id": args.release_id,
        "created_at": args.created_at,
        "source": source,
        "system_spec": {
            "path": "spec/aihost-system.spec.yml",
            "sha256": sha256_bytes(normalized_spec_bytes(spec)),
            "normalized_sha256": sha256_bytes(normalized_spec_bytes(spec)),
        },
        "subjects": [{key: value for key, value in subject.items() if not key.startswith("_")}
                     for subject in subjects],
        "sbom": {
            "format": "cyclonedx-json",
            "spec_version": "1.5",
            "path": "sbom.cdx.json",
            "sha256": sha256_bytes(canonical_json(sbom)),
        },
        "attestations": attestations,
        "signature": {
            "method": "ed25519-detached",
            "key_fingerprint": key_fingerprint(public_key),
            "signed_payload_sha256": "",
            "bundle_path": f"evidence/releases/{args.release_id}",
        },
    }
    payload = canonical_json({key: value for key, value in manifest.items() if key != "signature"})
    manifest["signature"]["signed_payload_sha256"] = sha256_bytes(payload)
    (output / "release-manifest.payload.json").write_bytes(payload)
    (output / "release-manifest.json").write_bytes(canonical_json(manifest) + b"\n")
    (output / "sbom.cdx.json").write_bytes(canonical_json(sbom) + b"\n")
    (output / "attestations.json").write_bytes(canonical_json(attestations) + b"\n")
    (output / "attestations").mkdir(exist_ok=True)
    for subject in subjects:
        if "_predicate_path" in subject:
            (output / subject["_predicate_path"]).write_bytes(subject["_predicate_bytes"] + b"\n")
    hashes = {
        path.relative_to(output).as_posix(): sha256_file(path)
        for path in sorted(output.rglob("*"))
        if path.is_file()
    }
    (output / "SHA256SUMS").write_text(
        "".join(f"{digest}  {name}\n" for name, digest in hashes.items()), encoding="utf-8"
    )
    prune_superseded_bundles(root, output)
    print(json.dumps({
        "release_id": args.release_id,
        "signed_payload_sha256": manifest["signature"]["signed_payload_sha256"],
        "subjects": len(manifest["subjects"]),
        "attestations": len(attestations),
        "next": "sign the payload offline, then place release-manifest.sig in the bundle",
    }, sort_keys=True))
    return 0


def sign_bundle(args: argparse.Namespace) -> int:
    bundle = Path(args.bundle).resolve()
    private_key_data = Path(args.private_key).read_bytes()
    private_key = serialization.load_pem_private_key(private_key_data, password=None)
    if not isinstance(private_key, Ed25519PrivateKey):
        raise ReleaseError("release signing key must be Ed25519")
    payload_path = bundle / "release-manifest.payload.json"
    if not payload_path.is_file():
        raise ReleaseError("unsigned payload is missing from the bundle")
    payload = payload_path.read_bytes()
    signature = private_key.sign(payload)
    fingerprint = key_fingerprint(private_key.public_key())
    (bundle / "release-manifest.sig").write_text(json.dumps({
        "algorithm": "ed25519",
        "signature": signature.hex(),
        "key_fingerprint": fingerprint,
    }, sort_keys=True) + "\n", encoding="utf-8")
    print(f"signed payload with key {fingerprint}")
    return 0


def verify_bundle_errors(bundle: Path, trust_key: Path, root: Path) -> list[str]:
    errors = validate_manifest(load_json(bundle / "release-manifest.json"))
    if errors:
        return errors
    manifest = load_json(bundle / "release-manifest.json")
    payload = canonical_json({key: value for key, value in manifest.items() if key != "signature"})
    if sha256_bytes(payload) != manifest["signature"]["signed_payload_sha256"]:
        errors.append("signed payload digest does not match manifest body")
    if manifest["signature"]["method"] != "ed25519-detached":
        errors.append("unsupported signature method")
    try:
        public_key = load_public_key(trust_key)
    except ReleaseError as exc:
        errors.append(str(exc))
        return errors
    fingerprint = key_fingerprint(public_key)
    if manifest["signature"]["key_fingerprint"] != fingerprint:
        errors.append("release key fingerprint is not trusted")
    sig_path = bundle / "release-manifest.sig"
    if not sig_path.is_file():
        errors.append("detached signature is missing")
    else:
        signature_doc = load_json(sig_path)
        if signature_doc.get("algorithm") != "ed25519":
            errors.append("detached signature algorithm is not ed25519")
        if signature_doc.get("key_fingerprint") != fingerprint:
            errors.append("detached signature key fingerprint is not trusted")
        try:
            signature_bytes = bytes.fromhex(signature_doc.get("signature", ""))
            public_key.verify(signature_bytes, payload)
        except (InvalidSignature, ValueError, TypeError):
            errors.append("detached signature verification failed")
    spec_path = root / "spec/aihost-system.spec.yml"
    if not spec_path.is_file():
        errors.append("system spec is missing")
    else:
        spec = load_spec(spec_path)
        # Both digests are release-stable: the circular release-binding field is
        # normalized to null before hashing so binding a manifest cannot drift it.
        stable_spec_digest = sha256_bytes(normalized_spec_bytes(spec))
        if stable_spec_digest != manifest["system_spec"]["sha256"]:
            errors.append("system spec digest does not match manifest")
        if stable_spec_digest != manifest["system_spec"]["normalized_sha256"]:
            errors.append("normalized system spec digest does not match manifest")
        bound = spec.get("release_binding", {}).get("release_manifest_digest")
        if bound is not None and bound != manifest["signature"]["signed_payload_sha256"]:
            errors.append("system spec is bound to a different release manifest")
        inventory_drift = []
        for host_name, host in spec.get("hosts", {}).items():
            if host.get("lifecycle") != "active_production":
                continue
            release_id = host.get("gateway", {}).get("release_id")
            if not release_id or not re.fullmatch(r"[a-z0-9-]+-sha256-[a-f0-9]{64}", release_id):
                inventory_drift.append(f"{host_name}: invalid gateway release id")
                continue
            host_vars = root / f"inventory/production/host_vars/{host_name}.yml"
            if host_vars.is_file():
                text = host_vars.read_text(encoding="utf-8")
                if f"orchestrator_gateway_release_id: {release_id}" not in text:
                    inventory_drift.append(f"{host_name}: inventory release id drift")
        errors.extend(inventory_drift)
    sbom_path = bundle / manifest["sbom"]["path"]
    if not sbom_path.is_file():
        errors.append("SBOM file is missing")
    elif sha256_bytes(canonical_json(load_json(sbom_path))) != manifest["sbom"]["sha256"]:
        errors.append("SBOM digest does not match manifest")
    if sha256_bytes(canonical_json(load_json(bundle / "attestations.json"))) != canonical_attestation_digest(manifest):
        errors.append("attestation index does not match manifest")
    subject_digests = {subject["sha256"] for subject in manifest["subjects"]}
    for subject in manifest["subjects"]:
        if subject["kind"] not in LOCAL_KINDS:
            continue
        path = root / subject["path_or_ref"]
        if not path.is_file() or path.is_symlink():
            errors.append(f"release subject is missing: {subject['path_or_ref']}")
        elif sha256_file(path) != subject["sha256"]:
            errors.append(f"release subject digest mismatch: {subject['path_or_ref']}")
    for attestation in manifest["attestations"]:
        if attestation["subject_sha256"] not in subject_digests:
            errors.append(f"attestation subject is not in manifest: {attestation['subject_sha256']}")
        predicate_path = bundle / attestation["predicate_path"]
        if not predicate_path.is_file():
            errors.append(f"attestation predicate is missing: {attestation['predicate_path']}")
        elif sha256_bytes(canonical_json(load_json(predicate_path))) != attestation["predicate_sha256"]:
            errors.append(f"attestation predicate digest mismatch: {attestation['predicate_path']}")
    return errors


def canonical_attestation_digest(manifest: dict[str, Any]) -> str:
    return sha256_bytes(canonical_json(manifest["attestations"]))


def verify_bundle(args: argparse.Namespace) -> int:
    errors = verify_bundle_errors(
        Path(args.bundle).resolve(), Path(args.public_key), ROOT if args.root is None else Path(args.root).resolve()
    )
    if args.json:
        print(json.dumps({"ok": not errors, "errors": errors}, sort_keys=True))
    elif errors:
        print("\n".join(errors), file=sys.stderr)
    else:
        print("verify-bundle: OK")
    return 1 if errors else 0


def verify_target(args: argparse.Namespace) -> int:
    errors = verify_bundle_errors(
        Path(args.bundle).resolve(), Path(args.public_key), ROOT if args.root is None else Path(args.root).resolve()
    )
    observed = load_json(Path(args.observed))
    if not isinstance(observed, dict):
        errors.append("observed hash file must be a mapping")
        observed = {}
    manifest = load_json(Path(args.bundle).resolve() / "release-manifest.json")
    for subject in manifest.get("subjects", []):
        if subject.get("kind") not in REMOTE_KINDS:
            continue
        actual = observed.get(subject["name"])
        if actual != subject["sha256"]:
            errors.append(f"observed digest mismatch for {subject['name']}")
    if args.json:
        print(json.dumps({"ok": not errors, "errors": errors}, sort_keys=True))
    elif errors:
        print("\n".join(errors), file=sys.stderr)
    else:
        print("verify-target: OK")
    return 1 if errors else 0


def verify_release_pin(args: argparse.Namespace) -> int:
    bundle = Path(args.bundle).resolve()
    errors = verify_bundle_errors(
        bundle, Path(args.public_key), ROOT if args.root is None else Path(args.root).resolve()
    )
    manifest = load_json(bundle / "release-manifest.json")
    root = ROOT if args.root is None else Path(args.root).resolve()
    spec = load_spec(root / "spec/aihost-system.spec.yml")
    expected = spec.get("release_binding", {}).get("release_manifest_digest")
    if expected != manifest["signature"]["signed_payload_sha256"]:
        errors.append("release pin does not match signed manifest payload digest")
    if args.json:
        print(json.dumps({"ok": not errors, "errors": errors}, sort_keys=True))
    elif errors:
        print("\n".join(errors), file=sys.stderr)
    else:
        print("verify-release-pin: OK")
    return 1 if errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="repository root (default: script parent)")
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="build an unsigned deterministic release bundle")
    build.add_argument("--output", required=True)
    build.add_argument("--release-id", required=True)
    build.add_argument("--created-at", required=True)
    build.add_argument("--observer", default="offline-release-builder")
    build.add_argument("--public-key", default=str(DEFAULT_TRUST_KEY))
    build.set_defaults(func=build_bundle)

    sign = sub.add_parser("sign", help="sign the bundle payload with an offline Ed25519 key")
    sign.add_argument("--bundle", required=True)
    sign.add_argument("--private-key", required=True)
    sign.set_defaults(func=sign_bundle)

    for name, func, help_text in (
        ("verify-bundle", verify_bundle, "verify schema, signature, SBOM and subjects"),
        ("verify-target", verify_target, "verify bundle plus observed deployed artifact digests"),
        ("verify-release-pin", verify_release_pin, "verify the system spec release binding"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("--bundle", required=True)
        command.add_argument("--public-key", default=str(DEFAULT_TRUST_KEY))
        command.add_argument("--json", action="store_true")
        command.add_argument("--observed", help="observed digest mapping (verify-target only)")
        command.set_defaults(func=func)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "command", None) == "verify-target" and not args.observed:
        raise ReleaseError("verify-target requires --observed")
    try:
        return args.func(args)
    except ReleaseError as exc:
        print(f"release error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
