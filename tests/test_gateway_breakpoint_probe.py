from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "evaluations/engx"))

import gateway_breakpoint_probe as probe  # noqa: E402


def test_breakpoint_probe_supports_the_documented_bounded_levels() -> None:
    assert probe.BREAKPOINT_LEVELS == (1, 2, 4, 8, 16, 32, 64)
