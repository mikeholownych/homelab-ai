"""Independent contract identity and cross-language vector tests."""
import copy
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/ec1"))
import contract
from canonical import digest
from scripts.invariant_evidence import require


def test_contract_vectors():
    vectors = contract.parse_unique((ROOT / "tools/ec1/contract-vectors.json").read_text())
    identities = []
    for vector in vectors:
        try:
            result = contract.verify_contract(contract.parse_unique(vector["raw"]), vector.get("pin"))
        except (ValueError, TypeError, KeyError):
            result = None
        assert result == vector["expected"], vector["name"]
        if result:
            identities.append(result)
    assert identities[0] == identities[1] == identities[2]
    assert identities[-1] == identities[0]
    assert len(set(identities)) == len(identities) - 3
    subprocess.run(["node", "tools/ec1/contract.ts", "tools/ec1/contract-vectors.json",
                    "tools/ec1/contract-manifest.json"], cwd=ROOT, check=True, timeout=30)


def test_contract_preimage_invariant():
    m = json.loads((ROOT / "tools/ec1/contract-manifest.json").read_text())
    body = {k: v for k, v in m.items() if k != "digest"}
    require(contract.preimage(m) == body, "EC_MANIFEST_PREIMAGE")


def test_contract_file_digest_invariant():
    _field_identity("sha256", "c" * 64, "EC_MANIFEST_FILE_DIGEST")


def test_contract_file_length_invariant():
    _field_identity("bytes", 12345, "EC_MANIFEST_FILE_LENGTH")


def _field_identity(field, value, marker):
    m = json.loads((ROOT / "tools/ec1/contract-manifest.json").read_text())
    changed = copy.deepcopy(m)
    changed["files"][0][field] = value
    require(digest(contract.preimage(m)) != digest(contract.preimage(changed)), marker)


def test_contract_duplicate_invariant():
    try:
        contract.parse_unique('{"format":1,"format":2}')
    except ValueError as exc:
        require("duplicate" in str(exc), "EC_MANIFEST_DUPLICATE")
    else:
        require(False, "EC_MANIFEST_DUPLICATE")


def test_contract_pin_invariant():
    m = json.loads((ROOT / "tools/ec1/contract-manifest.json").read_text())
    try:
        contract.verify_contract(m, "sha256:" + "0" * 64)
    except ValueError as exc:
        require("obsolete" in str(exc), "EC_MANIFEST_PIN")
    else:
        require(False, "EC_MANIFEST_PIN")


def test_contract_schema_invariant():
    m = json.loads((ROOT / "tools/ec1/contract-manifest.json").read_text())
    m["format"] = "unsupported"
    m["digest"] = digest({k: v for k, v in m.items() if k != "digest"})
    try:
        contract.verify_contract(m)
    except ValueError as exc:
        require("schema" in str(exc), "EC_MANIFEST_SCHEMA")
    else:
        require(False, "EC_MANIFEST_SCHEMA")


def test_contract_canonical_invariant():
    m = json.loads((ROOT / "tools/ec1/contract-manifest.json").read_text())
    try:
        contract.verify_contract(m)
    except ValueError:
        require(False, "EC_MANIFEST_CANONICAL")


def test_vector_generator_reproduces_invariant(tmp_path):
    import shutil
    for name in ("generate-contract-vectors.py", "canonical.py", "contract.py"):
        shutil.copyfile(ROOT / "tools/ec1" / name, tmp_path / name)
    subprocess.run([sys.executable, str(tmp_path / "generate-contract-vectors.py")], check=True, timeout=30)
    require((tmp_path / "contract-vectors.json").read_bytes() ==
            (ROOT / "tools/ec1/contract-vectors.json").read_bytes(), "EC_VECTOR_GENERATOR")
