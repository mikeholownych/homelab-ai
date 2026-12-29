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
