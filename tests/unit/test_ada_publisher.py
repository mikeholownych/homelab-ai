"""Boundary tests for the Sigstore adapter. Real verification uses external evidence."""
import json
import subprocess

import pytest

from tools.ada import publisher as p
from tools.ada.invariants import require


@pytest.mark.parametrize("case", [
    "ROOT", "DIGEST", "PUBLISHER", "PROOF", "IDENTITY", "LOG", "PREDICATE", "SUBJECT",
    "SIGNATURE", "VALID",
])
def test_attestation_boundary(monkeypatch, case):
    identity = "https://github.com/example/pkg/.github/workflows/publish.yml@refs/tags/v1"
    bundle = {
        "publisher": {"kind": "GitHub", "repository": "example/pkg", "workflow": "publish.yml"},
        "attestations": [{
            "version": 1,
            "verification_material": {
                "certificate": "fixture",
                "transparency_entries": [{"inclusionProof": {"logIndex": 1}}],
            },
            "envelope": {"statement": "fixture", "signature": "fixture"},
        }],
    }
    filename = "pkg-1-py3-none-any.whl"
    sha = p.digest(b"wheel")
    cert = {"subjectAlternativeName": identity, "issuer": p.ISSUER}
    statement = {"_type": "https://in-toto.io/Statement/v1", "predicateType": p.PREDICATE,
                 "subject": [{"name": filename, "digest": {"sha256": sha}}]}
    result = {"signature": {"certificate": cert}, "verifiedTimestamps": [{"type": "Tlog"}],
              "statement": statement}
    if case == "PUBLISHER":
        bundle["publisher"]["workflow"] = "other.yml"
    if case == "PROOF":
        bundle["attestations"][0]["verification_material"]["transparency_entries"] = [{}]
    if case == "IDENTITY":
        cert["issuer"] = "other"
    if case == "LOG":
        result["verifiedTimestamps"] = []
    if case == "PREDICATE":
        statement["predicateType"] = "other"
    if case == "SUBJECT":
        statement["subject"][0]["name"] = "other.whl"

    def verifier(args, **kwargs):
        assert args[:3] == ["gh", "attestation", "verify"]
        assert args[args.index("--cert-identity") + 1] == identity
        assert args[args.index("--custom-trusted-root") + 1] == "roots.jsonl"
        if case == "SIGNATURE" and kwargs["check"]:
            raise subprocess.CalledProcessError(1, args)
        return subprocess.CompletedProcess(args, 0, json.dumps([{"verificationResult": result}]))

    monkeypatch.setattr(subprocess, "run", verifier)
    errors = {"ROOT": "root pin", "DIGEST": "artifact digest", "PUBLISHER": "publisher mismatch",
              "PROOF": "missing inclusion proof", "IDENTITY": "certificate identity",
              "LOG": "log time", "PREDICATE": "predicate", "SUBJECT": "subject mismatch"}
    try:
        observed = p.verify_publish(
            b"bad" if case == "DIGEST" else b"wheel", filename, sha,
            json.dumps({"attestation_bundles": [bundle]}).encode(), identity, b"{}",
            p.digest(b"bad" if case == "ROOT" else b"{}"),
        )
    except ValueError as exc:
        assert str(exc) == errors[case]
    except subprocess.CalledProcessError:
        assert case == "SIGNATURE"
    else:
        require(case == "VALID" and observed == result, "ADA_PUBLISH_" + case)
