"""Boundary tests for the Sigstore adapter. Real verification uses external evidence."""
import json
import subprocess

import pytest

from tools.ada import publisher as p
from tools.ada.invariants import require


@pytest.mark.parametrize("case", [
    "ROOT", "DIGEST", "PUBLISHER", "PROOF", "IDENTITY", "LOG", "PREDICATE", "SUBJECT",
    "SIGNATURE", "VERSION", "VALID", "SAN", "EXECUTABLE", "ENVIRONMENT",
    "OUTER", "MISSING", "BOOLEAN",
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
    document = {"version": 1, "attestation_bundles": [bundle]}
    if case == "MISSING":
        del document["version"]
    if case == "BOOLEAN":
        document["version"] = True
    if case == "OUTER":
        document["version"] = 2
    filename = "pkg-1-py3-none-any.whl"
    sha = p.digest(b"wheel")
    cert = {"subjectAlternativeName": identity, "issuer": p.ISSUER}
    statement = {"_type": "https://in-toto.io/Statement/v1", "predicateType": p.PREDICATE,
                 "subject": [{"name": filename, "digest": {"sha256": sha}}]}
    result = {"signature": {"certificate": cert}, "verifiedTimestamps": [{"type": "Tlog"}],
              "statement": statement}
    if case == "VERSION":
        bundle["attestations"][0]["version"] = True
    if case == "PUBLISHER":
        bundle["publisher"]["workflow"] = "other.yml"
    if case == "PROOF":
        bundle["attestations"][0]["verification_material"]["transparency_entries"] = [{}]
    if case == "IDENTITY":
        cert["issuer"] = "other"
    if case == "SAN":
        cert["subjectAlternativeName"] += "/different"
    if case == "LOG":
        result["verifiedTimestamps"] = []
    if case == "PREDICATE":
        statement["predicateType"] = "other"
    if case == "SUBJECT":
        statement["subject"][0]["name"] = "other.whl"

    def verifier(args, **kwargs):
        require(args[0] == "/usr/bin/gh", "ADA_PUBLISH_EXECUTABLE")
        tmp = kwargs["cwd"]
        require(kwargs.get("env") == {
            "HOME": str(tmp), "GH_CONFIG_DIR": str(tmp / "config"),
            "PATH": "/usr/bin:/bin", "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1",
        }, "ADA_PUBLISH_ENVIRONMENT")
        assert args[1:3] == ["attestation", "verify"]
        assert args[args.index("--cert-identity") + 1] == identity
        assert args[args.index("--custom-trusted-root") + 1] == "roots.jsonl"
        assert (tmp / "artifact").read_bytes() == b"wheel" or case == "DIGEST"
        assert (tmp / "roots.jsonl").read_bytes() == b"{}\n"
        actual = json.loads((tmp / "bundle.json").read_bytes())
        assert actual["dsseEnvelope"] == {
            "payload": "fixture", "payloadType": "application/vnd.in-toto+json",
            "signatures": [{"sig": "fixture"}],
        }
        assert actual["verificationMaterial"]["certificate"] == {"rawBytes": "fixture"}
        # Even plausible stdout cannot override a non-zero verifier exit.
        completed = subprocess.CompletedProcess(
            args, int(case == "SIGNATURE"), json.dumps([{"verificationResult": result}])
        )
        if kwargs["check"]:
            completed.check_returncode()
        return completed

    monkeypatch.setattr(subprocess, "run", verifier)
    errors = {"OUTER": "provenance version", "MISSING": "provenance version",
              "BOOLEAN": "provenance version", "SAN": "certificate identity",
              "VERSION": "attestation version", "ROOT": "root pin", "DIGEST": "artifact digest", "PUBLISHER": "publisher mismatch",
              "PROOF": "missing inclusion proof", "IDENTITY": "certificate identity",
              "LOG": "log time", "PREDICATE": "predicate", "SUBJECT": "subject mismatch"}
    try:
        observed = p.verify_publish(
            b"bad" if case == "DIGEST" else b"wheel", filename, sha,
            json.dumps(document).encode(), identity, b"{}",
            p.digest(b"bad" if case == "ROOT" else b"{}"),
        )
    except ValueError as exc:
        assert str(exc) == errors[case]
    except subprocess.CalledProcessError:
        assert case == "SIGNATURE"
    else:
        require(case in {"VALID", "EXECUTABLE", "ENVIRONMENT"} and observed == result, "ADA_PUBLISH_" + case)
