"""Generate or verify the deterministic, non-self-referential EC-1 inventory."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

from canonical import digest
from contract import parse_unique, verify_contract
from qualify import MAP, unique_object

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "tools/ec1/contract-manifest.json"


def path_order(path):
    return path.relative_to(ROOT).as_posix().encode("utf-16-be")


def inventory(source_commit):
    if not isinstance(source_commit, str) or not re.fullmatch(r"[0-9a-f]{40}", source_commit):
        raise ValueError("full provider source commit required")
    subprocess.run(["git", "merge-base", "--is-ancestor", source_commit, "HEAD"], cwd=ROOT, check=True)
    # The source commit identifies the independently reviewable implementation.
    for name in ("provider.py", "scenarios.py", "transport.py"):
        path = "tools/ec1/" + name
        committed = subprocess.check_output(["git", "show", source_commit + ":" + path], cwd=ROOT)
        if committed != (ROOT / path).read_bytes():
            raise ValueError("provider source differs from pinned revision: " + path)
    paths = list((ROOT / "schemas/ec1").rglob("*"))
    paths += list((ROOT / "docs/adr").glob("00*-ec1-*.md"))
    paths += [ROOT / "docs/specs/ec-1-protocol.md", ROOT / "docs/specs/ec-1-canonical-encoding.md"]
    paths += list((ROOT / "tools/ec1").iterdir())
    files = []
    for path in sorted(set(paths), key=path_order):
        if path == OUT or path.name == "__pycache__":
            continue
        if path.is_symlink():
            raise ValueError("symlink forbidden in contract inventory")
        if path.is_dir():
            continue
        data = path.read_bytes()
        files.append({"path": path.relative_to(ROOT).as_posix(), "bytes": len(data),
                      "sha256": hashlib.sha256(data).hexdigest()})
    fixtures = sorted((ROOT / "schemas/ec1/fixtures").glob("*.json"), key=path_order)
    body = {
        "format": "EC-1-byte-inventory-v2", "protocol_version": "1.0.0",
        "digest_algorithm": "sha256", "provider_source_commit": source_commit,
        "files": files,
        "schemas": [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "schemas/ec1").glob("*.schema.json"), key=path_order)],
        "operations": {k: "schemas/ec1/" + v + ".schema.json" +
                       ("#/$defs/" + k if v == "artifact-receipt" else "") for k, v in sorted(MAP.items())},
        "fixtures": [{"path": p.relative_to(ROOT).as_posix(),
                      "scenario": json.loads(p.read_text(), object_pairs_hook=unique_object)["category"]} for p in fixtures],
        "canonical_vectors": "tools/ec1/vectors.json",
        "receipt_vector": "tools/ec1/receipt-vector.json",
        "adrs": [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "docs/adr").glob("00*-ec1-*.md"), key=path_order)],
    }
    result = {**body, "digest": digest(body)}
    verify_contract(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--provider-source-commit")
    args = parser.parse_args()
    existing = parse_unique(OUT.read_text()) if args.check else None
    if existing:
        verify_contract(existing)
    revision = existing["provider_source_commit"] if existing else args.provider_source_commit
    expected = inventory(revision)
    if args.check:
        if existing != expected:
            raise ValueError("contract inventory mismatch")
    else:
        OUT.write_text(json.dumps(expected, indent=2) + "\n")
    print(expected["digest"])
