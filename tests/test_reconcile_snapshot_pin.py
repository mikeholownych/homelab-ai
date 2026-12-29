"""Exercise the actual controller role tasks against a failing preparation."""
import os
from pathlib import Path
import subprocess
import sys

import yaml

from tools.ada.invariants import require

ROOT = Path(__file__).resolve().parents[1]


def test_failed_preparation_preserves_approved_pin(tmp_path):
    tasks = yaml.safe_load((ROOT / "roles/reconcile_controller/tasks/main.yml").read_text())
    selected = [task for task in tasks if task["name"] ==
                "Prepare and publish a complete pinned controller release"]
    assert len(selected) == 1
    # Run the original tasks locally without the production asynchronous timeout.
    for task in selected:
        task.pop("async", None)
        task.pop("poll", None)
    pin = tmp_path / "approved-ref"
    pin.write_text("a" * 40 + "\n")
    fail = tmp_path / "failed-preparation"
    fail.write_text("#!/bin/sh\nexit 1\n")
    fail.chmod(0o755)
    play = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
             "vars": {"reconcile_controller_snapshot_ref": "b" * 40,
                      "reconcile_controller_approved_snapshot_file": str(pin),
                      "reconcile_controller_source_repo": str(tmp_path),
                      "reconcile_controller_approved_snapshot_file": str(pin),
                      "reconcile_controller_snapshot_dir": str(tmp_path / "active"),
                      "reconcile_controller_cargo": "unused",
                      "reconcile_controller_target": "local",
                      "reconcile_controller_extra_targets": [],
                      "ansible_playbook_python": str(fail)},
             "tasks": selected}]
    play_file = tmp_path / "play.yml"
    play_file.write_text(yaml.safe_dump(play))
    result = subprocess.run([sys.executable, "-m", "ansible.cli.playbook", "-i", "localhost,", str(play_file)],
                            capture_output=True, text=True, timeout=60,
                            env=dict(os.environ, ANSIBLE_NOCOLOR="1"))
    assert result.returncode != 0 and "Prepare and publish a complete pinned controller release" in result.stdout
    require(pin.read_text() == "a" * 40 + "\n", "RECONCILE_FAILED_PREPARE_PIN")

def test_pin_write_failure_prevents_publication(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []
    def fail(*args):
        raise OSError("pin write failed")
    monkeypatch.setattr(module, "write_pin", fail)
    monkeypatch.setattr(module, "publish", lambda *args: calls.append(args))
    try:
        module.publish_with_pin(tmp_path / "active", tmp_path / "release", tmp_path / "pin", "b" * 40)
    except OSError:
        pass
    else:
        require(False, "RECONCILE_PIN_BEFORE_PUBLICATION")
    require(not calls, "RECONCILE_PIN_BEFORE_PUBLICATION")


def test_publication_failure_restores_approved_pin(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    pin = tmp_path / "pin"
    pin.write_bytes(b"previous\n")
    def fail(*args):
        raise OSError("publication failed")
    monkeypatch.setattr(module, "publish", fail)
    try:
        module.publish_with_pin(tmp_path / "active", tmp_path / "release", pin, "b" * 40)
    except OSError:
        pass
    else:
        require(False, "RECONCILE_PIN_ROLLBACK")
    require(pin.read_bytes() == b"previous\n", "RECONCILE_PIN_ROLLBACK")
