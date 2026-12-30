"""Behavioral checks for historical release and contained acquisition boundaries."""
import importlib.util
from pathlib import Path
import subprocess
import sys

import yaml

from scripts.invariant_evidence import require

ROOT = Path(__file__).resolve().parents[2]


def test_historical_release_does_not_authorize_current_source_invariant(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("release_test_helpers", ROOT / "tests/test_release_manifest.py")
    helpers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helpers)
    # Fixed public RFC 8032 test vector, confined to the temporary fixture.
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"))
    def fixed_test_pair(directory):
        private, public = directory / "test.key", directory / "test.pub"
        private.write_bytes(key.private_bytes(serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        public.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo))
        return private, public
    monkeypatch.setattr(helpers, "write_ed25519_pair", fixed_test_pair)
    root, bundle, public = helpers.build_signed_bundle(tmp_path, monkeypatch)
    path = root / "spec/aihost-system.spec.yml"
    data = yaml.safe_load(path.read_text())
    data["release_binding"]["release_manifest_digest"] = "0" * 64
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    require(helpers.rb.verify_bundle_errors(bundle, public, root, historical=True) == [], "RELEASE_HISTORICAL_AUTHORITY")
    require(bool(helpers.rb.verify_bundle_errors(bundle, public, root)), "RELEASE_HISTORICAL_AUTHORITY")


def test_legacy_acquisition_is_blocked_invariant(tmp_path):
    env = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env)], check=True)
    executable = env / "bin/ansible-galaxy"
    marker = tmp_path / "invoked"
    executable.write_text(f'#!/bin/sh\ntouch "{marker}"\n')
    executable.chmod(0o755)
    result = subprocess.run([str(env / "bin/python"), str(ROOT / "scripts/install-ansible-collections.py")],
                            capture_output=True, text=True, timeout=10)
    require(result.returncode != 0 and "BLOCKED_UPSTREAM_SECURITY_INCIDENT" in result.stderr
            and not marker.exists(), "GALAXY_LEGACY_ENTRY_BLOCKED")


def test_cli_registry_matches_import_invariant():
    import scripts.mutation_test as harness
    result = subprocess.run([sys.executable, str(ROOT / "scripts/mutation_test.py"), "--list-mutations"],
                            capture_output=True, text=True, check=True, timeout=30)
    listed = [line.strip() for line in result.stdout.splitlines()
              if line.startswith("  ") and not line.startswith("    ")]
    require(listed == list(harness.CRITICAL_MUTATIONS), "HARNESS_CLI_REGISTRY_PARITY")
