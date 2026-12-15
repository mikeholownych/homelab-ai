"""CI prebuilds the container harness images; their tags and Dockerfiles must be exactly the harness's own."""
import importlib.util
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from unittest.mock import Mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_harness():
    spec = importlib.util.spec_from_file_location("harness", ROOT / "tests/integration/baseline_container_harness.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ci_prebuilds_every_harness_image_under_the_harness_tag():
    harness = load_harness()
    steps = yaml.safe_load((ROOT / ".github/workflows/quality.yml").read_text())["jobs"]["quality"]["steps"]
    built = {step["with"]["tags"]: step["with"]["file"] for step in steps
             if str(step.get("uses", "")).startswith("docker/build-push-action@")}
    expected = {cfg["harness_image"]: str(Path(cfg["dockerfile"]).relative_to(ROOT)) for cfg in harness.RELEASE_CONFIGS.values()}
    assert built == expected
    quality = next(step for step in steps if step.get("run") == "make quality")
    assert quality["env"]["AIHOST_HARNESS_PREBUILT"] == "1"


@pytest.mark.parametrize("failure", [
    CompletedProcess([], 0, "still present", ""),
    CompletedProcess([], 1, "", "Cannot connect to the Docker daemon"),
    CompletedProcess([], 1, "", "Error: No such object: other"),
    TimeoutExpired("docker inspect", 1),
])
def test_cleanup_retries_until_docker_confirms_absence(monkeypatch, failure):
    harness = load_harness()
    # Avoid process-wide signal and atexit registrations.
    target = harness.DockerBaselineHarness.__new__(harness.DockerBaselineHarness)
    target.container_name = "baseline-fixture"
    target.cleaned = False
    removed = CompletedProcess([], 0, "", "")
    absent = CompletedProcess([], 1, "", "Error: No such object: baseline-fixture\n")
    run = Mock(side_effect=[removed, failure, removed, absent])
    monkeypatch.setattr(harness.subprocess, "run", run)

    with pytest.raises((harness.HarnessError, TimeoutExpired)):
        target.cleanup()
    assert not target.cleaned
    target.cleanup()
    assert target.cleaned
    target.cleanup()
    assert [call.args[0][1] for call in run.call_args_list] == ["rm", "inspect", "rm", "inspect"]


def test_cleanup_after_failed_removal_requires_named_absence(monkeypatch):
    harness = load_harness()
    target = harness.DockerBaselineHarness.__new__(harness.DockerBaselineHarness)
    target.container_name = "baseline-fixture"
    target.cleaned = False
    unavailable = CompletedProcess([], 1, "", "Cannot connect to the Docker daemon")
    missing = CompletedProcess([], 1, "", "Error response from daemon: No such container: baseline-fixture")
    run = Mock(side_effect=[unavailable, unavailable, TimeoutExpired("docker rm", 1), missing, missing])
    monkeypatch.setattr(harness.subprocess, "run", run)

    with pytest.raises(harness.HarnessError, match="Cannot connect"):
        target.cleanup()
    assert not target.cleaned
    with pytest.raises(TimeoutExpired):
        target.cleanup()
    assert not target.cleaned
    target.cleanup()
    assert target.cleaned


def test_docker_29_cleanup_requires_exact_container_name(monkeypatch):
    harness = load_harness()
    target = harness.DockerBaselineHarness.__new__(harness.DockerBaselineHarness)
    target.container_name = "baseline-fixture"
    target.cleaned = False
    removed = CompletedProcess([], 0, "", "")
    other = CompletedProcess([], 1, "", "error: no such object: Baseline-fixture\n")
    absent = CompletedProcess([], 1, "", "error: no such object: baseline-fixture\n")
    run = Mock(side_effect=[removed, other, removed, absent])
    monkeypatch.setattr(harness.subprocess, "run", run)

    with pytest.raises(harness.HarnessError):
        target.cleanup()
    assert not target.cleaned
    target.cleanup()
    assert target.cleaned
