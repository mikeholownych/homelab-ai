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
        result = subprocess.run(["make", target, "HOST=all"], check=False, cwd=ROOT, capture_output=True, timeout=5)
        assert result.returncode != 0


def test_deploy_checks_promotion_after_site():
    script = (ROOT / "scripts/deploy-host.sh").read_text()
    assert script.index("playbooks/site.yml") < script.index("playbooks/status.yml")
    assert "require_promotion=true" in script
    assert "if approval.exists()" in script


def test_r5_members_requires_complete_gateway_view():
    from filter_plugins.r5 import r5_idle, r5_members

    assert r5_members({}) == []
    assert r5_members({"workers": None}) == []
    assert r5_members({"workers": {"a": {"status": "healthy"}, "b": {"status": "stopped"}}}) == ["a"]
    assert not r5_idle({"scheduler": {"active_work": 0, "queued_work": 0}}, ["a"], True)


def test_status_renders_with_and_without_membership(tmp_path):
    import json
    import subprocess

    import yaml

    play = yaml.safe_load((ROOT / "playbooks/status.yml").read_text())[0]
    play["hosts"] = "localhost"
    play["tasks"] = play["tasks"][-2:]
    play["vars"]["deployment"] = {"stdout": json.dumps({"golden": {}, "lease_seconds": 0, "override": False})}
    fixture = tmp_path / "status.yml"
    worker = {"status": "healthy", "drain": {"state": "active"}}
    for payload, promote, success in [
        ({"release_id": "test", "workers": {"worker-a": worker}}, False, True),
        ({"status": "ok"}, False, True),
        ({"release_id": "test"}, True, False),
        ({"workers": {}}, False, False),
    ]:
        play["vars"].update(gateway={"status": 200, "json": payload}, require_promotion=promote,
                            orchestrator_gateway_release_id="test", reliability_pins={})
        fixture.write_text(yaml.safe_dump([play]))
        result = subprocess.run(
            [ROOT / ".venv/bin/ansible-playbook", "-i", "localhost,", "-c", "local", fixture],
            check=False, cwd=ROOT, text=True, capture_output=True, timeout=30,
        )
        assert (result.returncode == 0) == success, result.stdout
        if not success:
            assert "members | length > 0" in " ".join(result.stdout.split())
        elif "workers" in payload:
            assert "worker-a" in result.stdout
        else:
            assert "unavailable" in result.stdout


def test_collection_bootstraps_fail_closed_during_incident():
    import subprocess
    import sys

    guard = subprocess.run([sys.executable, "-m", "tools.ada.incident_guard"], cwd=ROOT,
                           capture_output=True, text=True, timeout=5)
    assert guard.returncode != 0
    assert "BLOCKED_UPSTREAM_SECURITY_INCIDENT" in guard.stderr
    for name in ("tests/integration/Dockerfile.baseline", "tests/integration/Dockerfile.resolute"):
        text = (ROOT / name).read_text()
        assert "RUN --network=none python3 /tmp/incident_guard.py" in text
        assert "ansible-galaxy collection install" not in text

def test_collection_guard_commands_do_not_mask_failure():
    import yaml
    workflow = yaml.safe_load((ROOT / ".github/workflows/quality.yml").read_text())
    guards = [step for job in workflow["jobs"].values()
              for step in job.get("steps", [])
              if "tools.ada.incident_guard" in str(step.get("run", ""))]
    assert len(guards) == 1
    assert guards[0]["run"] == "/usr/bin/python3 -B -m tools.ada.incident_guard"
    assert guards[0].get("continue-on-error", False) is False
    for name in ("baseline", "resolute"):
        lines = (ROOT / ("tests/integration/Dockerfile." + name)).read_text().splitlines()
        assert [line.strip() for line in lines if line.lstrip().startswith("RUN ")
                and "incident_guard.py" in line] == ["RUN --network=none python3 /tmp/incident_guard.py"]
