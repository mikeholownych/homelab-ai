from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "evaluations/engx"))

import gateway_review_probe as probe  # noqa: E402


def test_ready_semantic_check_accepts_plain_provider_punctuation() -> None:
    assert probe.is_ready_response("READY")
    assert probe.is_ready_response("READY.")
    assert probe.is_ready_response("READY!")
    assert probe.is_ready_response(" ready.\n")
    assert not probe.is_ready_response("NOT READY")
    assert not probe.is_ready_response("READY AND MORE")
