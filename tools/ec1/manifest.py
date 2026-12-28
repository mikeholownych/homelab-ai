"""Generate or verify the non-self-referential EC-1 byte inventory."""
import argparse
import hashlib
import json
from pathlib import Path

from canonical import digest
from qualify import unique_object

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "tools/ec1/contract-manifest.json"


def inventory():
    paths = list((ROOT / "schemas/ec1").rglob("*.json"))
    paths += list((ROOT / "docs/adr").glob("00*-ec1-*.md"))
    paths += [ROOT / "docs/specs/ec-1-protocol.md",
              ROOT / "docs/specs/ec-1-canonical-encoding.md"]
    paths += [p for p in (ROOT / "tools/ec1").iterdir()
              if p.is_file() and p != OUT and p.suffix in {".py", ".ts", ".json"}]
    files = [{"path": p.relative_to(ROOT).as_posix(),
              "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
             for p in sorted(set(paths), key=lambda p: p.relative_to(ROOT).as_posix())]
    body = {"format": "EC-1-byte-inventory-v1", "files": files}
    return {**body, "digest": digest(body)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    expected = inventory()
    if args.check:
        if json.loads(OUT.read_text(), object_pairs_hook=unique_object) != expected:
            raise ValueError("contract inventory mismatch")
    else:
        OUT.write_text(json.dumps(expected, indent=2) + "\n")
    print(expected["digest"])
