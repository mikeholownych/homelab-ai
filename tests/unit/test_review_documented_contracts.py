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
    assert result.stdout.strip() == str(ROOT / ".venv-gateway-test/bin/python")
    environment = subprocess.run(
        ["make", "-s", "--no-print-directory",
         "--eval=print-gateway-env:;@echo $(GATEWAY_TEST_ENV)",
         "print-gateway-env", "VENV_DIR=.venv/"],
        cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    assert environment == str(ROOT / ".venv-gateway-test")
    makefile = (ROOT / "Makefile").read_text()
    assert "python3 -m venv $(GATEWAY_TEST_ENV)" in makefile
    assert "$(GATEWAY_TEST_ENV)/bin/python -m pip install" in makefile


def test_installation_and_signing_procedures_require_isolated_state():
    plan = (ROOT / "docs/assurance/ew01-lab-qualification-plan.md").read_text()
    ceremony = (ROOT / "docs/release-integrity.md").read_text()
    assert "Require every destination" in plan and "to be unused" in plan
    assert "ownership, mode and" in plan and "content digest" in plan
    assert "isolated disposable worktree" in ceremony
    assert "signature.signed_payload_sha256" in ceremony
    assert "--root <isolated-worktree> verify-bundle" in ceremony



def test_assurance_descriptions_match_verification_scope():
    authority = (ROOT / "docs/security/qualification-authority.md").read_text()
    closure = (ROOT / "docs/assurance/ew01-closure-dispositions.md").read_text()
    ledger = (ROOT / "EVIDENCE-LEDGER.md").read_text()
    assert "signed payload reconstructed from the manifest" in authority
    assert "does\nnot authenticate the archived payload file or SHA256SUMS" in authority
    assert "validates report contents, schema, freshness, invocation and identity binding" in closure
    assert "Historical conformance assessment" in ledger
    assert "EPQ\nauthorization remains at 10/16" in ledger



def test_worker_mutation_documentation_names_installed_paths():
    design = (ROOT / "docs/design/08-agent-execution-plane.md").read_text()
    matrix = (ROOT / "docs/design/agent-execution-findings-matrix.md").read_text()
    assert "limited to the evidence directory" not in design
    assert "/usr/local/libexec/agent-worker-doctor" in design
    assert "controller-side evidence validation" in matrix
