"""Executable checks for operator instructions affecting trust and rollback."""
from pathlib import Path
import re
from scripts.invariant_evidence import require

ROOT = Path(__file__).resolve().parents[2]


def test_release_ceremony_requires_independent_key_invariant():
    doc = (ROOT / "docs/release-integrity.md").read_text()
    command = re.search(r"python scripts/release-bundle.py .*?verify-bundle[^\n]*", doc)
    require(command is not None and "--public-key <independently-trusted-public-key>" in command.group(),
            "RELEASE_DOC_TRUST_ANCHOR")
    require(all(word in doc for word in ('"algorithm": "ed25519"', '"key_fingerprint"', '"signature"')),
            "RELEASE_DOC_TRUST_ANCHOR")


def test_rollback_destination_inventory_invariant():
    doc = (ROOT / "docs/assurance/ew01-lab-qualification-plan.md").read_text()
    require("validate_doctor_report.py" in doc and "controller-only" in doc
            and "controller validator paths" not in doc, "EW_DOC_DESTINATIONS")


def test_bound_release_make_targets_invariant(tmp_path):
    import json
    import yaml
    from scripts.assurance_case import latest_manifest
    spec = tmp_path / "spec/aihost-system.spec.yml"
    spec.parent.mkdir(parents=True)
    digest = "b" * 64
    spec.write_text(yaml.safe_dump({"release_binding": {"release_manifest_digest": digest}}))
    for name, value in (("old", "a" * 64), ("bound", digest)):
        p = tmp_path / "evidence/releases" / name / "release-manifest.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({"signature": {"signed_payload_sha256": value}}))
    require(latest_manifest(tmp_path).parent.name == "bound", "RELEASE_BOUND_SELECTION")
    make = (ROOT / "Makefile").read_text()
    for target in ("epq", "ci-local"):
        block = re.search(r"^" + target + r":\n(.*?)(?=^\S|\Z)", make, re.M | re.S).group(1)
        require("latest_manifest(ROOT).parent" in block and "find evidence/releases" not in block,
                "RELEASE_BOUND_SELECTION")
