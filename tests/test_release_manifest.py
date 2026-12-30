"""EPQ-02 signed release manifest, SBOM and attestation contracts."""
from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import jsonschema
import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

spec = importlib.util.spec_from_file_location("release_bundle", ROOT / "scripts/release-bundle.py")
assert spec and spec.loader
rb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rb)

CREATED_AT = "2026-12-18T00:00:00Z"
RELEASE_ID = "aihost-wave1-foundation-sha256-" + "a" * 64
COPY_PATHS = [
    "spec/aihost-system.spec.yml",
    "requirements.txt",
    "requirements-quality.lock",
    "requirements-gateway-test.lock",
    "roles/orchestrator_gateway/files/gateway-requirements.lock",
    "vllm-top/Cargo.lock",
    "requirements.yml",
    "tasks/system_spec_preflight.yml",
    "orchestrator_gateway",
    "orchestrator_runtime",
    "orchestrator_contract",
    "inventory/production/host_vars",
    "profiles/hardware",
]


def write_ed25519_pair(directory: Path) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    private = directory / "release-signing.key"
    public = directory / "release-signing.pub"
    private.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))
    public.write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ))
    return private, public


def synthetic_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    for rel in COPY_PATHS:
        source = ROOT / rel
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(
                source, target,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
        else:
            shutil.copy2(source, target)
    # Synthetic releases start unbound; the binding is applied by a dedicated test.
    spec_path = root / "spec/aihost-system.spec.yml"
    spec_data = yaml.safe_load(spec_path.read_text())
    spec_data["release_binding"]["release_manifest_digest"] = None
    spec_path.write_text(yaml.safe_dump(spec_data, sort_keys=False, allow_unicode=True))
    monkeypatch.setattr(rb, "source_identity", lambda _root: {
        "repository": "synthetic",
        "commit": "b" * 40,
        "tree_sha": "c" * 40,
        "dirty": False,
    })
    return root


def build_signed_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    root = synthetic_repo(tmp_path, monkeypatch)
    private, public = write_ed25519_pair(tmp_path)
    bundle = tmp_path / "bundle"
    assert rb.main([
        "--root", str(root), "build",
        "--output", str(bundle),
        "--release-id", RELEASE_ID,
        "--created-at", CREATED_AT,
        "--public-key", str(public),
    ]) == 0
    # Only disposable test keys are used here. The production CLI cannot sign.
    key = serialization.load_pem_private_key(private.read_bytes(), password=None)
    payload = (bundle / "release-manifest.payload.json").read_bytes()
    (bundle / "release-manifest.sig").write_text(json.dumps({
        "algorithm": "ed25519", "signature": key.sign(payload).hex(),
        "key_fingerprint": rb.key_fingerprint(key.public_key()),
    }, sort_keys=True) + "\n")
    spec_path = root / "spec/aihost-system.spec.yml"
    spec_data = yaml.safe_load(spec_path.read_text())
    spec_data["release_binding"]["release_manifest_digest"] = manifest_of(bundle)["signature"]["signed_payload_sha256"]
    spec_path.write_text(yaml.safe_dump(spec_data, sort_keys=False))
    return root, bundle, public


def manifest_of(bundle: Path) -> dict:
    return json.loads((bundle / "release-manifest.json").read_text())


def save_manifest(bundle: Path, manifest: dict) -> None:
    (bundle / "release-manifest.json").write_text(rb.canonical_json(manifest).decode() + "\n")


def test_build_preserves_published_evidence(tmp_path, monkeypatch):
    root = synthetic_repo(tmp_path, monkeypatch)
    releases = root / "evidence/releases"
    old = releases / ("aihost-wave0-old-sha256-" + "0" * 64)
    old.mkdir(parents=True)
    (old / "release-manifest.json").write_text("{}\n")
    _, public = write_ed25519_pair(tmp_path)
    args = ["--root", str(root), "build", "--release-id", RELEASE_ID,
            "--created-at", CREATED_AT, "--public-key", str(public)]
    assert rb.main([*args, "--output", str(releases / RELEASE_ID)]) != 0
    assert (old / "release-manifest.json").read_text() == "{}\n"
    output = tmp_path / "unsigned"
    assert rb.main([*args, "--output", str(output)]) == 0
    assert (old / "release-manifest.json").read_text() == "{}\n"
    assert (output / "release-manifest.json").is_file()


def test_manifest_schema_validation_and_required_fields():
    schema = json.loads((ROOT / "schemas/release-manifest.schema.json").read_text())
    validator = jsonschema.Draft202012Validator(schema)
    assert not validator.is_valid({"schema_version": "1.0.0"})
    messages = [error.message for error in validator.iter_errors({})]
    assert any("'subjects' is a required property" in message for message in messages)
    assert any("'signature' is a required property" in message for message in messages)


def test_build_sign_verify_and_target_roundtrip(tmp_path, monkeypatch):
    root, bundle, public = build_signed_bundle(tmp_path, monkeypatch)
    assert rb.verify_bundle_errors(bundle, public, root) == []
    assert rb.main([
        "--root", str(root), "verify-bundle", "--bundle", str(bundle),
        "--public-key", str(public), "--json",
    ]) == 0
    manifest = manifest_of(bundle)
    observed = {
        subject["name"]: subject["sha256"]
        for subject in manifest["subjects"] if subject["kind"] in rb.REMOTE_KINDS
    }
    assert observed
    assert rb.main([
        "--root", str(root), "verify-target", "--bundle", str(bundle),
        "--public-key", str(public), "--observed", str(_write_json(tmp_path / "observed.json", observed)),
        "--json",
    ]) == 0


def test_verify_target_fails_closed_on_observed_digest_mismatch(tmp_path, monkeypatch):
    root, bundle, public = build_signed_bundle(tmp_path, monkeypatch)
    manifest = manifest_of(bundle)
    observed = {
        subject["name"]: "0" * 64
        for subject in manifest["subjects"] if subject["kind"] in rb.REMOTE_KINDS
    }
    observed_path = _write_json(tmp_path / "observed.json", observed)
    assert rb.main([
        "--root", str(root), "verify-target", "--bundle", str(bundle),
        "--public-key", str(public), "--observed", str(observed_path), "--json",
    ]) == 1


def test_verify_bundle_fails_closed_on_tamper(tmp_path, monkeypatch):
    root, bundle, public = build_signed_bundle(tmp_path, monkeypatch)
    manifest = manifest_of(bundle)

    tampered = copy.deepcopy(manifest)
    tampered["subjects"][0]["sha256"] = "f" * 64
    assert any("digest mismatch" in err for err in rb.verify_bundle_errors(
        _bundle_with_manifest(tmp_path / "subject-tamper", bundle, tampered), public, root
    ))

    tampered = copy.deepcopy(manifest)
    tampered["created_at"] = "2027-01-01T00:00:00Z"
    assert any("signed payload digest" in err for err in rb.verify_bundle_errors(
        _bundle_with_manifest(tmp_path / "body-tamper", bundle, tampered), public, root
    ))

    no_sig = tmp_path / "no-signature"
    shutil.copytree(bundle, no_sig)
    (no_sig / "release-manifest.sig").unlink()
    assert any("signature is missing" in err for err in rb.verify_bundle_errors(no_sig, public, root))

    sig_doc = json.loads((bundle / "release-manifest.sig").read_text())
    sig_doc["signature"] = "00" + sig_doc["signature"][2:]
    bad_sig = tmp_path / "bad-signature"
    shutil.copytree(bundle, bad_sig)
    _write_json(bad_sig / "release-manifest.sig", sig_doc)
    assert any("signature verification failed" in err for err in rb.verify_bundle_errors(bad_sig, public, root))

    bad_sbom = tmp_path / "bad-sbom"
    shutil.copytree(bundle, bad_sbom)
    sbom = json.loads((bad_sbom / "sbom.cdx.json").read_text())
    sbom["components"][0]["version"] = "tampered"
    _write_json(bad_sbom / "sbom.cdx.json", sbom)
    assert any("SBOM digest" in err for err in rb.verify_bundle_errors(bad_sbom, public, root))

    missing_predicate = tmp_path / "missing-predicate"
    shutil.copytree(bundle, missing_predicate)
    predicate = manifest["attestations"][0]["predicate_path"]
    (missing_predicate / predicate).unlink()
    assert any("predicate is missing" in err for err in rb.verify_bundle_errors(
        missing_predicate, public, root
    ))


def test_verify_bundle_rejects_wrong_trust_key_and_missing_trust_file(tmp_path, monkeypatch):
    _root, bundle, _public = build_signed_bundle(tmp_path / "first", monkeypatch)
    other_private, other_public = write_ed25519_pair(tmp_path / "second")
    assert other_private.exists()
    errors = rb.verify_bundle_errors(bundle, other_public, ROOT)
    assert any("fingerprint is not trusted" in err for err in errors)
    assert any("signature verification failed" in err for err in errors)
    assert rb.main([
        "verify-bundle", "--bundle", str(bundle),
        "--public-key", str(tmp_path / "missing.pub"), "--json",
    ]) == 1


def test_release_pin_binding_and_inventory_parity(tmp_path, monkeypatch):
    root, bundle, public = build_signed_bundle(tmp_path, monkeypatch)
    manifest = manifest_of(bundle)
    spec_path = root / "spec/aihost-system.spec.yml"
    spec_data = yaml.safe_load(spec_path.read_text())
    spec_data["release_binding"]["release_manifest_digest"] = None
    spec_path.write_text(yaml.safe_dump(spec_data, sort_keys=False))
    assert rb.main([
        "--root", str(root), "verify-release-pin", "--bundle", str(bundle),
        "--public-key", str(public), "--json",
    ]) == 1  # spec binding is still null
    spec_path = root / "spec/aihost-system.spec.yml"
    spec_data = yaml.safe_load(spec_path.read_text())
    spec_data["release_binding"]["release_manifest_digest"] = manifest["signature"]["signed_payload_sha256"]
    spec_path.write_text(yaml.safe_dump(spec_data, sort_keys=False))
    assert rb.verify_bundle_errors(bundle, public, root) == []
    assert rb.main([
        "--root", str(root), "verify-release-pin", "--bundle", str(bundle),
        "--public-key", str(public), "--json",
    ]) == 0


def test_committed_trust_key_is_public_only_and_evidence_bundle_verifies():
    trust = (ROOT / "trust/release-signing.pub").read_text()
    assert "BEGIN PUBLIC KEY" in trust
    assert "PRIVATE KEY" not in trust
    assert "fingerprint: sha256:" in trust
    bundles = sorted((ROOT / "evidence/releases").glob("*/release-manifest.json"))
    assert bundles, "Wave 1 acceptance requires an offline-signed evidence release bundle"
    for manifest_path in bundles:
        assert rb.verify_bundle_errors(manifest_path.parent, rb.DEFAULT_TRUST_KEY, ROOT, historical=True) == []


def test_historical_authenticity_does_not_authorize_current_release(tmp_path, monkeypatch):
    root, bundle, public = build_signed_bundle(tmp_path, monkeypatch)
    spec_path = root / "spec/aihost-system.spec.yml"
    data = yaml.safe_load(spec_path.read_text())
    data["release_binding"]["release_manifest_digest"] = "0" * 64
    spec_path.write_text(yaml.safe_dump(data, sort_keys=False))
    assert rb.verify_bundle_errors(bundle, public, root, historical=True) == []
    assert rb.verify_bundle_errors(bundle, public, root)
    assert rb.main(["--root", str(root), "verify-historical", "--bundle", str(bundle),
                    "--public-key", str(public), "--json"]) == 0


def test_documentation_describes_signing_and_fail_closed_modes():
    text = (ROOT / "docs/release-integrity.md").read_text()
    for phrase in ("Ed25519", "private key", "verify-bundle", "verify-target", "SBOM", "fail closed"):
        assert phrase in text


def _load_installed_verifier():
    module_spec = importlib.util.spec_from_file_location(
        "verify_installed_artifacts", ROOT / "scripts/verify-installed-artifacts.py")
    assert module_spec and module_spec.loader
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


def _installed_observed(verifier) -> dict:
    spec = verifier.load_spec(verifier.DEFAULT_SPEC)
    expected = verifier.expected_from_spec(spec)
    cli = verifier.expected_cli_from_host_vars()
    host = "ai-5820-01"
    artifacts = dict(expected)
    artifacts["strata_cli"] = cli[host]
    return spec, cli, {"hosts": {host: {"artifacts": artifacts}}}


def test_installed_artifacts_accept_matching_digests():
    verifier = _load_installed_verifier()
    spec, cli, observed = _installed_observed(verifier)
    result = verifier.verify(spec, observed, as_of=datetime(2026, 12, 18, tzinfo=timezone.utc),
                             cli_by_host=cli)
    assert result["ok"] is True and result["errors"] == []
    assert all(check["status"] == "PASS" for check in result["checks"])
    assert result["receipt_sha256"]


@pytest.mark.parametrize("artifact_key", [
    "strata_cli",
])
def test_installed_artifacts_refuse_cli_digest_mismatch(artifact_key):
    verifier = _load_installed_verifier()
    spec, cli, observed = _installed_observed(verifier)
    observed["hosts"]["ai-5820-01"]["artifacts"][artifact_key] = "0" * 64
    result = verifier.verify(spec, observed, as_of=datetime(2026, 12, 18, tzinfo=timezone.utc),
                             cli_by_host=cli)
    assert result["ok"] is False
    assert any(artifact_key in error for error in result["errors"])


def test_installed_artifacts_refuse_model_digest_mismatch():
    verifier = _load_installed_verifier()
    spec, cli, observed = _installed_observed(verifier)
    model_keys = [key for key in observed["hosts"]["ai-5820-01"]["artifacts"] if key.startswith("model:")]
    assert model_keys, "spec must pin at least one active model artifact"
    observed["hosts"]["ai-5820-01"]["artifacts"][model_keys[0]] = "f" * 64
    result = verifier.verify(spec, observed, as_of=datetime(2026, 12, 18, tzinfo=timezone.utc),
                             cli_by_host=cli)
    assert result["ok"] is False
    assert any(model_keys[0] in error for error in result["errors"])


def test_installed_artifacts_refuse_missing_artifact():
    verifier = _load_installed_verifier()
    spec, cli, observed = _installed_observed(verifier)
    model_keys = [key for key in observed["hosts"]["ai-5820-01"]["artifacts"] if key.startswith("model:")]
    del observed["hosts"]["ai-5820-01"]["artifacts"][model_keys[0]]
    result = verifier.verify(spec, observed, as_of=datetime(2026, 12, 18, tzinfo=timezone.utc),
                             cli_by_host=cli)
    assert result["ok"] is False
    assert any(model_keys[0] in error for error in result["errors"])


def test_installed_artifacts_enforce_valid_until_expiry():
    verifier = _load_installed_verifier()
    spec, cli, observed = _installed_observed(verifier)
    expired = verifier.verify(spec, observed, as_of=datetime(2027, 3, 1, tzinfo=timezone.utc),
                              cli_by_host=cli)
    assert expired["ok"] is False
    assert any("valid_until expired" in error for error in expired["errors"])
    valid = verifier.verify(spec, observed, as_of=datetime(2026, 12, 18, tzinfo=timezone.utc),
                            cli_by_host=cli)
    assert valid["ok"] is True


def test_installed_artifacts_cli_fails_closed_with_exit_code(tmp_path):
    verifier = _load_installed_verifier()
    _spec, _cli, observed = _installed_observed(verifier)
    observed["hosts"]["ai-5820-01"]["artifacts"]["strata_cli"] = "0" * 64
    observed_path = _write_json(tmp_path / "observed.json", observed)
    output = tmp_path / "receipt.json"
    code = verifier.main([
        "--observed", str(observed_path), "--output", str(output),
        "--as-of", "2026-12-18T00:00:00Z",
    ])
    assert code == verifier.MISMATCH_EXIT
    receipt = json.loads(output.read_text())
    assert receipt["ok"] is False and receipt["status"] == "mismatch"


def _write_json(path: Path, value) -> Path:
    path.write_text(json.dumps(value, sort_keys=True) + "\n")
    return path


def _bundle_with_manifest(path: Path, source: Path, manifest: dict) -> Path:
    shutil.copytree(source, path)
    save_manifest(path, manifest)
    return path
