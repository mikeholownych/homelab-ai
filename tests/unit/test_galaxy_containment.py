"""Repository-managed acquisition remains blocked during the upstream incident."""
import importlib.util
from pathlib import Path
import subprocess
import sys

from scripts.invariant_evidence import require

ROOT = Path(__file__).resolve().parents[2]


def test_guard():
    result = subprocess.run([sys.executable, "-m", "tools.ada.incident_guard"], cwd=ROOT,
                            capture_output=True, text=True, timeout=5)
    require(result.returncode != 0 and "BLOCKED_UPSTREAM_SECURITY_INCIDENT" in result.stderr,
            "GALAXY_GUARD")


def test_harness(monkeypatch):
    monkeypatch.delenv("ADA_CI_SEAL", raising=False)
    spec = importlib.util.spec_from_file_location("harness", ROOT / "tests/integration/baseline_container_harness.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from unittest.mock import patch
    contacted = []
    with patch.object(sys, "argv", ["harness"]), patch.object(
            module, "DockerBaselineHarness", side_effect=lambda **kw: contacted.append(kw)):
        require(module.main() != 0 and not contacted, "GALAXY_HARNESS")


def test_images():
    for name in ("baseline", "resolute"):
        text = (ROOT / ("tests/integration/Dockerfile." + name)).read_text()
        require([line.strip() for line in text.splitlines() if "incident_guard.py" in line and line.lstrip().startswith("RUN ")] ==
                ["RUN --network=none python3 /tmp/incident_guard.py"] and
                "ansible-galaxy collection install" not in text, "GALAXY_IMAGES")


def test_ci_and_make():
    workflow = (ROOT / ".github/workflows/quality.yml").read_text()
    make = (ROOT / "Makefile").read_text()
    import yaml
    steps = yaml.safe_load(workflow)["jobs"]
    guard_steps = [step for job in steps.values() for step in job.get("steps", [])
                   if "tools.ada.incident_guard" in str(step.get("run", ""))]
    require(len(guard_steps) == 1 and guard_steps[0]["run"] == "/usr/bin/python3 -B -m tools.ada.incident_guard" and
            guard_steps[0].get("continue-on-error", False) is False and
            "ansible-galaxy collection install" not in workflow and
            "bootstrap-tools:\n\t$(PYTHON_BIN) -m tools.ada.incident_guard" in make,
            "GALAXY_CI")
