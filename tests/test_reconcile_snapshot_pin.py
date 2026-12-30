"""Exercise the actual controller role tasks against a failing preparation."""
import os
from pathlib import Path
import subprocess
import sys

import yaml

from tools.ada.invariants import require

ROOT = Path(__file__).resolve().parents[1]


def run_preparation_task(tmp_path, *, succeeds):
    tasks = yaml.safe_load((ROOT / "roles/reconcile_controller/tasks/main.yml").read_text())
    selected = [task for task in tasks if task["name"] ==
                "Prepare and publish a complete pinned controller release"]
    assert len(selected) == 1
    for task in selected:
        task.pop("async", None)
        task.pop("poll", None)
    pin = tmp_path / "approved-ref"
    pin.write_text("a" * 40 + "\n")
    role = tmp_path / "role"
    (role / "files").mkdir(parents=True)
    marker = tmp_path / "executed"
    script = ("from pathlib import Path\nimport json, sys\n"
              f"Path({str(marker)!r}).write_text('executed')\n")
    if succeeds:
        script += ("Path(sys.argv[5]).write_text(sys.argv[2] + '\\n')\n"
                   "print(json.dumps({'changed': True, 'release': sys.argv[3]}))\n")
    else:
        script += "print('intended preparation failure', file=sys.stderr)\nsys.exit(1)\n"
    (role / "files/prepare_snapshot.py").write_text(script)
    play = [{"hosts": "localhost", "connection": "local", "gather_facts": False, "become": False,
             "vars": {"role_path": str(role), "reconcile_controller_snapshot_ref": "b" * 40,
                      "reconcile_controller_approved_snapshot_file": str(pin),
                      "reconcile_controller_source_repo": str(tmp_path),
                      "reconcile_controller_snapshot_dir": str(tmp_path / "active"),
                      "reconcile_controller_cargo": "unused",
                      "reconcile_controller_target": "local",
                      "reconcile_controller_extra_targets": []},
             "tasks": selected}]
    play_file = tmp_path / "play.yml"
    play_file.write_text(yaml.safe_dump(play))
    result = subprocess.run([sys.executable, "-m", "ansible.cli.playbook", "-i", "localhost,", str(play_file)],
                            capture_output=True, text=True, timeout=60,
                            env=dict(os.environ, ANSIBLE_NOCOLOR="1"))
    assert marker.exists() and marker.read_text() == "executed", result.stdout + result.stderr
    return result, pin


def test_failed_preparation_preserves_approved_pin(tmp_path):
    result, pin = run_preparation_task(tmp_path, succeeds=False)
    assert result.returncode != 0 and "intended preparation failure" in result.stdout
    require(pin.read_text() == "a" * 40 + "\n", "RECONCILE_FAILED_PREPARE_PIN")


def test_successful_preparation_records_new_pin(tmp_path):
    result, pin = run_preparation_task(tmp_path, succeeds=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert pin.read_text() == "b" * 40 + "\n"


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


def test_prepare_publishes_with_pin_invariant(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    active, pin = tmp_path / "active", tmp_path / "pin"
    pin.write_bytes(b"previous\n")
    monkeypatch.setattr(module, "public_cas", lambda *args: {})
    monkeypatch.setattr(module, "validate", lambda *args: None)
    monkeypatch.setattr(module, "readiness_record", lambda *args: "{}")
    def run(argv, *, cwd, **kwargs):
        if argv[:2] == ["git", "clone"]:
            (Path(argv[-1]) / ".git").mkdir()
    monkeypatch.setattr(module.subprocess, "run", run)
    def fail_publish(*args):
        raise OSError("publication failed")
    monkeypatch.setattr(module, "publish", fail_publish)
    try:
        module.prepare(str(tmp_path), "b" * 40, active, "unused", pin, ["local"])
    except OSError as exc:
        require(str(exc) == "publication failed", "RECONCILE_PREPARE_WIRING")
    else:
        require(False, "RECONCILE_PREPARE_WIRING")
    require(pin.read_bytes() == b"previous\n", "RECONCILE_PREPARE_WIRING")
    def succeed_publish(destination, release):
        require(pin.read_bytes() == b"b" * 40 + b"\n", "RECONCILE_PREPARE_WIRING")
        destination.symlink_to(release)
    monkeypatch.setattr(module, "publish", succeed_publish)
    require(module.prepare(str(tmp_path), "b" * 40, active, "unused", pin, ["local"]),
            "RECONCILE_PREPARE_WIRING")
    require(active.is_symlink() and pin.read_bytes() == b"b" * 40 + b"\n",
            "RECONCILE_PREPARE_WIRING")


def test_restore_failure_preserves_publication_error_invariant(tmp_path, monkeypatch, caplog):
    import importlib.util
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    pin = tmp_path / "pin"
    pin.write_bytes(b"previous\n")
    write = module.write_pin
    def write_pin(path, data):
        if data == b"previous\n":
            raise OSError("restore failed")
        write(path, data)
    def fail_publish(*args):
        raise ValueError("publication failed")
    monkeypatch.setattr(module, "write_pin", write_pin)
    monkeypatch.setattr(module, "publish", fail_publish)
    try:
        module.publish_with_pin(tmp_path / "active", tmp_path / "release", pin, "b" * 40)
    except Exception as exc:
        require(type(exc) is ValueError and str(exc) == "publication failed",
                "RECONCILE_RESTORE_DIAGNOSTIC")
    else:
        require(False, "RECONCILE_RESTORE_DIAGNOSTIC")
    require("restore failed" in caplog.text, "RECONCILE_RESTORE_DIAGNOSTIC")


def test_existing_snapshot_repairs_pin_invariant(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    release = tmp_path / "release"
    (release / ".git").mkdir(parents=True)
    (release / ".git/aihost-ready").write_text("valid")
    active = tmp_path / "active"
    active.symlink_to(release)
    pin = tmp_path / "pin"
    monkeypatch.setattr(module, "public_cas", lambda *args: {})
    monkeypatch.setattr(module, "readiness_record", lambda *args: "valid")
    monkeypatch.setattr(module, "validate", lambda *args: None)
    for existing in ("stale", None, "matching"):
        if existing == "stale":
            pin.write_text("old")
        elif existing is None:
            pin.unlink()
        changed = module.prepare(tmp_path, "b" * 40, active, "unused", pin, ["local"])
        require(changed is (existing != "matching"), "RECONCILE_PIN_REPAIR")
        require(pin.read_text() == "b" * 40 + "\n", "RECONCILE_PIN_REPAIR")
    pin.unlink()
    pin.symlink_to(tmp_path / "elsewhere")
    try:
        module.prepare(tmp_path, "b" * 40, active, "unused", pin, ["local"])
    except ValueError:
        pass
    else:
        require(False, "RECONCILE_PIN_REPAIR")


def test_explicit_pin_argument_invariant(tmp_path):
    script = ROOT / "roles/reconcile_controller/files/prepare_snapshot.py"
    result = subprocess.run([sys.executable, str(script), str(tmp_path), "b" * 40,
                             str(tmp_path / "active"), "unused", "[]"],
                            capture_output=True, text=True, timeout=10)
    require(result.returncode != 0 and "explicit pin" in result.stderr
            and not (tmp_path / "approved-snapshot-ref").exists(),
            "RECONCILE_EXPLICIT_PIN")


def test_interrupt_preserves_matching_pin_invariant(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    active, release, pin = tmp_path / "active", tmp_path / "release", tmp_path / "pin"
    release.mkdir()
    for published in (False, True):
        pin.write_text("old\n")
        def interrupt(*args):
            if published:
                active.symlink_to(release)
            raise KeyboardInterrupt()
        monkeypatch.setattr(module, "publish", interrupt)
        try:
            module.publish_with_pin(active, release, pin, "b" * 40)
        except KeyboardInterrupt:
            pass
        else:
            require(False, "RECONCILE_INTERRUPT_PIN")
        expected = "b" * 40 + "\n" if published else "old\n"
        require(pin.read_text() == expected, "RECONCILE_INTERRUPT_PIN")


def test_interrupted_pin_write_restores_previous_invariant(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    pin = tmp_path / "pin"
    pin.write_text("old\n")
    original = module.write_pin
    def interrupt(path, data):
        original(path, data)
        if data == b"b" * 40 + b"\n":
            raise KeyboardInterrupt()
    monkeypatch.setattr(module, "write_pin", interrupt)
    try:
        module.publish_with_pin(tmp_path / "active", tmp_path / "release", pin, "b" * 40)
    except KeyboardInterrupt:
        pass
    else:
        require(False, "RECONCILE_INTERRUPTED_PIN_WRITE")
    require(pin.read_text() == "old\n", "RECONCILE_INTERRUPTED_PIN_WRITE")


def test_shared_pin_publication_serializes_rollback_invariant(tmp_path, monkeypatch):
    import importlib.util
    import threading
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    pin = tmp_path / "pin"
    pin.write_text("old\n")
    entered, proceed, second_started = threading.Event(), threading.Event(), threading.Event()
    errors = []
    def publish(active, release):
        if active.name == "active-a":
            entered.set()
            if not proceed.wait(5):
                raise RuntimeError("test synchronization timed out")
            raise KeyboardInterrupt()
        (tmp_path / "published-b").write_text("yes")
    monkeypatch.setattr(module, "publish", publish)
    def first():
        try:
            module.publish_with_pin(tmp_path / "active-a", tmp_path / "release-a", pin, "a" * 40)
        except KeyboardInterrupt:
            pass
        except BaseException as exc:
            errors.append(exc)
    def second():
        second_started.set()
        try:
            module.publish_with_pin(tmp_path / "active-b", tmp_path / "release-b", pin, "b" * 40)
        except BaseException as exc:
            errors.append(exc)
    a, b = threading.Thread(target=first), threading.Thread(target=second)
    a.start()
    assert entered.wait(5)
    b.start()
    assert second_started.wait(5)
    # A separately opened descriptor must contend with the held publication lock.
    import fcntl
    lock_path = pin.with_name(pin.name + ".publish.lock")
    with lock_path.open("a") as contender:
        try:
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            contended = True
        else:
            contended = False
    proceed.set()
    a.join(5)
    b.join(5)
    require(contended and not a.is_alive() and not b.is_alive() and not errors
            and (tmp_path / "published-b").exists() and pin.read_text() == "b" * 40 + "\n",
            "RECONCILE_SHARED_PIN_SERIALIZATION")


def test_existing_snapshot_repair_holds_shared_lock_invariant(tmp_path, monkeypatch):
    import importlib.util
    from contextlib import contextmanager
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    release = tmp_path / "release"
    (release / ".git").mkdir(parents=True)
    (release / ".git/aihost-ready").write_text("{}")
    active, pin = tmp_path / "active", tmp_path / "pin"
    active.symlink_to(release)
    held, writes = [], []
    @contextmanager
    def lock(path):
        held.append(path)
        try:
            yield
        finally:
            held.pop()
    def write(path, data):
        writes.append((path, data, list(held)))
    monkeypatch.setattr(module, "shared_pin_lock", lock)
    monkeypatch.setattr(module, "write_pin", write)
    monkeypatch.setattr(module, "public_cas", lambda *args: {})
    monkeypatch.setattr(module, "readiness_record", lambda *args: "{}")
    monkeypatch.setattr(module, "validate", lambda *args: None)
    changed = module.prepare(str(tmp_path), "b" * 40, active, "unused", pin, ["local"])
    require(changed and writes == [(pin, b"b" * 40 + b"\n", [pin])], "RECONCILE_REPAIR_PIN_LOCK")


def test_publication_syncs_parent_directories_invariant(tmp_path, monkeypatch):
    import importlib.util
    import stat
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    pin_dir, active_dir = tmp_path / "pins", tmp_path / "active-dir"
    pin_dir.mkdir()
    active_dir.mkdir()
    pin, active, release = pin_dir / "pin", active_dir / "active", active_dir / "release"
    release.mkdir()
    synced = []
    real_fsync = os.fsync
    def fsync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            synced.append(Path(os.readlink(f"/proc/self/fd/{fd}")))
        return real_fsync(fd)
    monkeypatch.setattr(module.os, "fsync", fsync)
    module.publish_with_pin(active, release, pin, "a" * 40)
    require(pin_dir in synced and active_dir in synced and active.resolve() == release
            and pin.read_text() == "a" * 40 + "\n", "RECONCILE_PUBLICATION_DIRECTORY_SYNC")


def test_existing_snapshot_retry_completes_directory_sync_invariant(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    active_dir, release_dir, pin_dir = (tmp_path / name for name in ("active", "releases", "pins"))
    for directory in (active_dir, release_dir, pin_dir):
        directory.mkdir()
    active, release, pin = active_dir / "current", release_dir / "release", pin_dir / "pin"
    (release / ".git").mkdir(parents=True)
    (release / ".git/aihost-ready").write_text("valid")
    monkeypatch.setattr(module, "public_cas", lambda *args: {})
    monkeypatch.setattr(module, "readiness_record", lambda *args: "valid")
    monkeypatch.setattr(module, "validate", lambda *args: None)
    sync = module.sync_directory
    def fail_active(path):
        if path == active_dir:
            raise OSError("injected directory sync failure")
        sync(path)
    monkeypatch.setattr(module, "sync_directory", fail_active)
    try:
        module.publish_with_pin(active, release, pin, "a" * 40)
    except OSError:
        pass
    else:
        require(False, "RECONCILE_RETRY_DIRECTORY_SYNC")
    synced = []
    def record(path):
        synced.append(path)
        sync(path)
    monkeypatch.setattr(module, "sync_directory", record)
    module.prepare(str(tmp_path), "a" * 40, active, "unused", pin, ["local"])
    require(set(synced) >= {active_dir, release_dir, pin_dir}, "RECONCILE_RETRY_DIRECTORY_SYNC")


def test_legacy_directory_publication_syncs_both_parents_invariant(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    active_dir, release_dir, pin_dir = (tmp_path / name for name in ("active", "releases", "pins"))
    for directory in (active_dir, release_dir, pin_dir):
        directory.mkdir()
    active, release, pin = active_dir / "current", release_dir / "release", pin_dir / "pin"
    active.mkdir()
    (active / "legacy").write_text("preserve")
    release.mkdir()
    synced = []
    sync = module.sync_directory
    def record(path):
        synced.append(path)
        sync(path)
    monkeypatch.setattr(module, "sync_directory", record)
    module.publish_with_pin(active, release, pin, "a" * 40)
    require(active_dir in synced and release_dir in synced and pin_dir in synced
            and active.resolve() == release
            and (release.with_name("release.previous") / "legacy").read_text() == "preserve",
            "RECONCILE_LEGACY_DIRECTORY_SYNC")


def test_symlink_parent_publication_failure_preserves_active_release_invariant(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("prepare_snapshot", ROOT /
        "roles/reconcile_controller/files/prepare_snapshot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    real_parent = tmp_path / "real"
    real_parent.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real_parent, target_is_directory=True)
    active, pin = alias / "current", tmp_path / "pin"
    old = tmp_path / "old"
    old.mkdir()
    active.symlink_to(old)
    pin.write_text("a" * 40 + "\n")
    monkeypatch.setattr(module, "public_cas", lambda *args: {})
    monkeypatch.setattr(module, "readiness_record", lambda *args: "ready")
    monkeypatch.setattr(module, "validate", lambda *args: None)
    def run(argv, **kwargs):
        if argv[0:2] == ["git", "clone"]:
            (Path(argv[-1]) / ".git").mkdir()
    monkeypatch.setattr(module.subprocess, "run", run)
    sync = module.sync_directory
    def fail_after_rename(path):
        if path == alias:
            raise OSError("injected post-rename directory sync failure")
        sync(path)
    monkeypatch.setattr(module, "sync_directory", fail_after_rename)
    try:
        module.prepare(str(tmp_path), "b" * 40, active, "unused", pin, ["local"])
    except OSError:
        pass
    else:
        require(False, "RECONCILE_SYMLINK_PARENT_PUBLICATION")
    require(active.is_symlink() and active.resolve().is_dir()
            and (active.resolve() / ".git/aihost-ready").read_text() == "ready"
            and pin.read_text() == "b" * 40 + "\n",
            "RECONCILE_SYMLINK_PARENT_PUBLICATION")
