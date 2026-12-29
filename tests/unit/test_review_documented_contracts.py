"""Conformance checks for reviewed operator procedures and path expansion."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def test_gateway_venv_path_with_trailing_slash():
    result = subprocess.run(
        ["make", "-s", "--no-print-directory",
         "--eval=print-gateway-path:;@echo $(GATEWAY_TEST_PYTHON)",
         "print-gateway-path", "VENV_DIR=.venv/"],
        cwd=ROOT, capture_output=True, text=True, check=True)
    assert result.stdout.strip() == str(ROOT / ".venv/-gateway-test/bin/python")


def test_installation_and_signing_procedures_require_isolated_state():
    plan = (ROOT / "docs/assurance/ew01-lab-qualification-plan.md").read_text()
    ceremony = (ROOT / "docs/release-integrity.md").read_text()
    assert "Require every destination" in plan and "to be unused" in plan
    assert "ownership, mode and" in plan and "content digest" in plan
    assert "isolated disposable worktree" in ceremony
    assert "signature.signed_payload_sha256" in ceremony
    assert "--root <isolated-worktree> verify-bundle" in ceremony
