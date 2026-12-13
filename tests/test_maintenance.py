"""Offline maintenance contracts."""
import hashlib
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_sealed_history_is_outside_active_tree():
    archive = ROOT / "evidence/sealed-experiments.tar.gz"
    assert not any(p.is_dir() for p in ROOT.glob("phase[0-9]*"))
    assert not (ROOT / "scripts/run-phase-tests.sh").exists()
    assert "test-phases" not in (ROOT / "Makefile").read_text()
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == "499bd9c2eb53a375ea0461dc1a8487c58e4f03312d26a0ecb451ec939559a28e"
    with tarfile.open(archive) as bundle:
        files = [m.name for m in bundle if m.isfile()]
        assert len(files) == 1108
        assert all(any(p.startswith(f"phase{i}/evidence/") for p in files) for i in range(15))


def test_make_maintenance_commands():
    import subprocess

    def render(target):
        return subprocess.check_output(
            ["make", "-n", target, "HOST=ai-5820-01"], cwd=ROOT, text=True,
        )

    assert "playbooks/status.yml" in render("status")
    assert 'scripts/deploy-host.sh "$HOST"' in render("deploy")
    recovery = render("recover")
    assert "flock -n" in recovery and 'playbooks/recover.yml --limit "$HOST"' in recovery
    assert "deploy_mode=scheduled" in recovery
    verify = render("verify")
    for gate in ("--syntax-check", "ansible-lint", "yamllint", "gitleaks", "pytest", "git diff --check"):
        assert gate in verify
    assert "bootstrap-tools" not in verify and "pip install" not in verify
    for target in ("deploy", "recover"):
        result = subprocess.run(["make", target, "HOST=all"], cwd=ROOT, capture_output=True, timeout=5)
        assert result.returncode != 0


def test_deploy_checks_promotion_after_site():
    script = (ROOT / "scripts/deploy-host.sh").read_text()
    assert script.index("playbooks/site.yml") < script.index("playbooks/status.yml")
    assert "require_promotion=true" in script
    assert "if approval.exists()" in script
