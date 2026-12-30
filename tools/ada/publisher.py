"""Inspect a single PyPI Publish attestation with GitHub CLI's Sigstore verifier.

The caller supplies an independently pinned Sigstore root and expected signer.
The returned evidence conveys no publisher authorization or installation rights.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

from tools.ada.assurance import check, decode, digest

ISSUER = "https://token.actions.githubusercontent.com"
PREDICATE = "https://docs.pypi.org/attestations/publish/v1"


def verify_publish(
    wheel: bytes, filename: str, sha256: str, provenance: bytes,
    identity: str, root: bytes, root_sha256: str,
) -> dict:
    """Require one GitHub publisher, one attestation and a logged exact subject."""
    check(digest(root) == root_sha256, "root pin")
    check(digest(wheel) == sha256, "artifact digest")
    match = re.fullmatch(
        r"https://github\.com/([\w.-]+/[\w.-]+)/\.github/workflows/([\w.-]+\.ya?ml)"
        r"@refs/(?:tags|heads)/[\w./+-]+", identity, re.ASCII,
    )
    check(match is not None, "expected signer")
    repo, workflow = match.groups()
    document = decode(provenance)
    version = document.get("version")
    check(type(version) is int and version == 1, "provenance version")
    bundle, = document["attestation_bundles"]
    publisher = bundle["publisher"]
    check((publisher["kind"], publisher["repository"], publisher["workflow"])
          == ("GitHub", repo, workflow), "publisher mismatch")
    attestation, = bundle["attestations"]
    check(type(attestation["version"]) is int and attestation["version"] == 1, "attestation version")
    material = attestation["verification_material"]
    entry, = material["transparency_entries"]
    check(bool(entry.get("inclusionProof")), "missing inclusion proof")
    envelope = attestation["envelope"]
    sigstore = {
        "mediaType": "application/vnd.dev.sigstore.bundle.v0.3+json",
        "verificationMaterial": {
            "certificate": {"rawBytes": material["certificate"]},
            "tlogEntries": [entry],
        },
        "dsseEnvelope": {
            "payload": envelope["statement"], "payloadType": "application/vnd.in-toto+json",
            "signatures": [{"sig": envelope["signature"]}],
        },
    }
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        (tmp / "artifact").write_bytes(wheel)
        (tmp / "bundle.json").write_text(json.dumps(sigstore))
        (tmp / "roots.jsonl").write_text(json.dumps(decode(root)) + "\n")
        result = subprocess.run(
            ["/usr/bin/gh", "attestation", "verify", "artifact", "--bundle", "bundle.json",
             "--custom-trusted-root", "roots.jsonl", "--repo", repo, "--format", "json",
             "--cert-identity", identity, "--cert-oidc-issuer", ISSUER,
             "--predicate-type", PREDICATE],
            cwd=tmp, capture_output=True, timeout=20, check=True,
            stdin=subprocess.DEVNULL,
            env={"HOME": directory, "GH_CONFIG_DIR": str(tmp / "config"),
                 "PATH": "/usr/bin:/bin", "GH_PROMPT_DISABLED": "1",
                 "GH_NO_UPDATE_NOTIFIER": "1"},
        )
    record, = json.loads(result.stdout)
    verified = record["verificationResult"]
    cert = verified["signature"]["certificate"]
    check(cert["subjectAlternativeName"] == identity and cert["issuer"] == ISSUER,
          "certificate identity")
    check(any(t["type"] == "Tlog" for t in verified["verifiedTimestamps"]), "log time")
    statement = verified["statement"]
    check(statement["_type"] == "https://in-toto.io/Statement/v1"
          and statement["predicateType"] == PREDICATE, "predicate")
    check(statement["subject"] == [{"name": filename, "digest": {"sha256": sha256}}],
          "subject mismatch")
    return verified
