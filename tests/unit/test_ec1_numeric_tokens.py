"""Exact numeric-token conformance across the EC-1 parsers."""
import subprocess
import sys
from pathlib import Path

from scripts.invariant_evidence import require

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/ec1"))
from contract import parse_unique


def test_contract_numeric_tokens_invariant():
    for token, expected in [("1e1", 10), ("1.00", 1), ("-2.5e1", -25)]:
        require(parse_unique(token) == expected, "EC_NUMERIC_INTEGER")
    for token in ["1.0000000000000001", "9007199254740990.5", "1e-999"]:
        try:
            parse_unique(token)
        except ValueError:
            continue
        require(False, "EC_NUMERIC_FRACTION")
    script = """
import {parseUnique} from './tools/ec1/contract.ts';
for (const [token, expected] of [['1e1',10],['1.00',1],['-2.5e1',-25]]) {
  if (parseUnique(token) !== expected) process.exit(1);
}
for (const token of ['1.0000000000000001','9007199254740990.5','1e-999']) {
  try { parseUnique(token); } catch { continue; }
  process.exit(1);
}
"""
    result = subprocess.run(["node", "--experimental-strip-types", "--input-type=module", "-e", script],
                            cwd=ROOT, capture_output=True, text=True, timeout=20)
    require(result.returncode == 0, "EC_NUMERIC_TYPESCRIPT")
