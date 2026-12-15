import io
import os
from pathlib import Path
import secrets
import subprocess
import tarfile
import tempfile

import yaml


def test_fast_gate():
    workflow = yaml.load(Path(".github/workflows/fast-gate.yml").read_text(), Loader=yaml.BaseLoader)
    assert workflow["on"]["push"]["branches"] == ["main"]
    assert "pull_request" in workflow["on"]
    assert workflow["permissions"] == {"contents": "read"}
    runs = "\n".join(step.get("run", "") for step in workflow["jobs"]["fast"]["steps"])
    for command in ("tests/test_*.py", "not test_docker_users_group_transition_probe_passes",
                    "make syntax", "build_dashboards.py", "git diff --exit-code", "promtool check rules"):
        assert command in runs


def test_backup(tmp_path):
    source = tmp_path / "input"
    source.mkdir()
    (source / "report").write_text("sample report")
    dest = tmp_path / "output"
    cmd = ["scripts/aihost-backup", "--source-dir", str(source), "--dest-dir", str(dest)]
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}
    subprocess.run(cmd + ["--dry-run"], check=True, env=env)
    assert not dest.exists()
    assert subprocess.run(cmd, env=env).returncode != 0
    env["AIHOST_BACKUP_PASSPHRASE"] = secrets.token_hex(32)
    for _ in range(9):
        subprocess.run(cmd, check=True, env=env)
    archives = sorted(dest.glob("*.enc"))
    assert len(archives) == 8
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in archives)
    data = subprocess.check_output(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2",
                                    "-pass", "env:AIHOST_BACKUP_PASSPHRASE", "-in", str(archives[-1])], env=env)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        assert archive.extractfile("input/report").read() == b"sample report"
    timer = Path("roles/observability/files/aihost-backup.timer").read_text()
    assert "OnCalendar=Sun 03:00:00" in timer and "Persistent=true" in timer


def test_rotation_contract():
    text = Path("playbooks/rotate_tokens.yml").read_text()
    play, = yaml.safe_load(text)
    assert set(play["tags"]) == {"never", "rotate_tokens"}
    assert play["serial"] == 1
    for word in ("operator", "workload", "monitoring", "vmalert", "rotation_id", "vault_managed_clients",
                 "no_log: true", "not ansible_check_mode", "systemctl reload aihost-orchestrator-gateway",
                 "health?strict=true", "status_code: 200"):
        assert word in text
    assert "state: restarted" not in text
    unit = Path("roles/orchestrator_gateway/templates/orchestrator-gateway.service.j2").read_text()
    assert "LoadCredential=monitoring:" not in unit


def test_backup_private_key_file(tmp_path):
    source = tmp_path / "reports"
    source.mkdir()
    dest = tmp_path / "archives"
    cmd = ["scripts/aihost-backup", "--source-dir", str(source), "--dest-dir", str(dest)]
    with tempfile.NamedTemporaryFile(dir=tmp_path) as key:
        env = {"PATH": os.environ["PATH"], "AIHOST_BACKUP_KEY_FILE": key.name}
        os.fchmod(key.fileno(), 0o644)
        assert subprocess.run(cmd, env=env).returncode != 0
        os.fchmod(key.fileno(), 0o600)
        key.write(secrets.token_hex(32).encode())
        key.flush()
        subprocess.run(cmd, env=env, check=True)
    assert len(list(dest.glob("*.enc"))) == 1


def test_backup_clock_regression(tmp_path):
    source = tmp_path / "reports"
    source.mkdir()
    (source / "current").write_bytes(b"after rollback")
    dest = tmp_path / "backups"
    dest.mkdir()
    prior = [dest / f"aihost-999901{day:02d}T000000000000Z.tar.gz.enc" for day in range(1, 9)]
    for path in prior:
        path.write_bytes(b"previous")
    unrelated = dest / "manual.enc"
    unrelated.write_bytes(b"keep")
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path),
           "AIHOST_BACKUP_PASSPHRASE": secrets.token_hex(32)}
    subprocess.run(["scripts/aihost-backup", "--source-dir", source, "--dest-dir", dest],
                   check=True, env=env)
    remaining = set(dest.glob("aihost-*.enc"))
    assert remaining.intersection(prior) == set(prior[1:])
    assert unrelated.read_bytes() == b"keep"
    current, = remaining.difference(prior)
    data = subprocess.check_output(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2",
                                    "-pass", "env:AIHOST_BACKUP_PASSPHRASE", "-in", current], env=env)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        assert archive.extractfile("reports/current").read() == b"after rollback"


def test_rotation_interleaving_and_replay(tmp_path, monkeypatch, capsys):
    import fcntl
    import importlib.util
    import json
    import pytest

    spec = importlib.util.spec_from_file_location("rotation", "playbooks/files/rotate_clients.py")
    rotation = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rotation)
    rotation.CLIENTS = tmp_path
    rotation.REGISTRY = tmp_path / "registry"
    monkeypatch.setattr(rotation.os, "fchown", lambda *_: None)
    token = tmp_path / "monitoring.token"
    token.write_text("fixture")
    token.chmod(0o600)
    rotation.REGISTRY.write_text(json.dumps({"clients": [
        {"client_id": "monitoring", "token_sha256": rotation.digest("fixture")}
    ]}))
    pending = tmp_path / ".reload-pending"
    def stage(generation):
        rotation.main(["monitoring", "", generation])
        return json.loads(capsys.readouterr().out)

    first = stage("A")
    second = stage("B")
    assert first["changed"] and second["changed"]
    assert first["pending"] != second["pending"]
    current = token.read_bytes()
    with pytest.raises(ValueError):
        rotation.rotate(["monitoring"], set(), "A")
    assert token.read_bytes() == current
    lock = os.open(tmp_path, os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(BlockingIOError):
            rotation.main(["--complete", second["pending"]])
    finally:
        os.close(lock)
    rotation.main(["--complete", first["pending"]])
    assert capsys.readouterr().out.strip() == "superseded"
    assert pending.read_text() == second["pending"]
    assert stage("B") == {"changed": False, "pending": second["pending"]}
    rotation.main(["--complete", second["pending"]])
    assert capsys.readouterr().out.strip() == "completed"
    assert not pending.exists()
    with pytest.raises(ValueError):
        rotation.rotate(["monitoring"], set(), "A")
    assert token.read_bytes() == current
    assert not pending.exists()


def test_post_init_retries_backup_install_without_reissuing_credentials():
    play = yaml.safe_load(Path("playbooks/vault-post-init.yml").read_text())[-1]
    backup, = play["roles"]
    assert backup["role"] == "vault_snapshot_backup"
    assert "when" not in backup
    assert backup["vars"]["vault_snapshot_backup_run_now"] is False
    tasks = yaml.safe_load(Path("roles/vault_snapshot_backup/tasks/main.yml").read_text())
    condition = next(t["when"] for t in tasks if t.get("register") == "vault_snapshot_backup_run")
    for name in ("vault_snapshot_backup_role_id", "vault_snapshot_backup_secret_id"):
        assert any(task.get("register") == name for task in tasks)
        assert name + ".changed" in condition


def test_backup_retention_ignores_unrelated_timestamp_lookalikes(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    dest = tmp_path / "archives"
    dest.mkdir()
    previous = [dest / f"aihost-202601{day:02d}T000000000000Z.tar.gz.enc" for day in range(1, 9)]
    for path in previous:
        path.write_bytes(b"archive")
    unrelated = [dest / f"aihost-{stamp}T000000000000Z.tar.gz.enc" for stamp in ("0000test", "20000231")]
    for path in unrelated:
        path.write_bytes(b"manual")
    link = dest / "aihost-20000101T000000000000Z.tar.gz.enc"
    link.symlink_to(unrelated[0])
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path),
           "AIHOST_BACKUP_PASSPHRASE": secrets.token_hex(32)}
    subprocess.run(["scripts/aihost-backup", "--source-dir", source, "--dest-dir", dest],
                   check=True, env=env)
    assert all(path.exists() and path.read_bytes() == b"manual" for path in unrelated)
    assert link.is_symlink()
    assert not previous[0].exists()
    assert all(path.exists() for path in previous[1:])


def test_backup_directory_sync_failure_preserves_all_prior_copies(tmp_path, monkeypatch):
    import runpy
    import stat
    import sys

    import pytest

    source = tmp_path / "source"
    source.mkdir()
    dest = tmp_path / "archives"
    dest.mkdir()
    previous = [dest / f"aihost-202601{day:02d}T000000000000Z.tar.gz.enc" for day in range(1, 9)]
    for path in previous:
        path.write_bytes(b"previous")
    monkeypatch.delenv("AIHOST_BACKUP_KEY_FILE", raising=False)
    monkeypatch.setenv("AIHOST_BACKUP_PASSPHRASE", secrets.token_hex(32))
    monkeypatch.setattr(sys, "argv", ["aihost-backup", "--source-dir", str(source), "--dest-dir", str(dest)])
    sync = os.fsync

    def reject_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("publication not durable")
        sync(fd)

    monkeypatch.setattr(os, "fsync", reject_directory)
    main = runpy.run_path("scripts/aihost-backup")["main"]
    mask = os.umask(0o077)
    try:
        with pytest.raises(OSError, match="publication not durable"):
            main()
    finally:
        os.umask(mask)
    assert all(path.read_bytes() == b"previous" for path in previous)
    assert len(list(dest.glob("aihost-*.tar.gz.enc"))) == 9


def test_rotation_retries_registry_sync_before_reload_completion(tmp_path, monkeypatch, capsys):
    import importlib.util
    import json
    import stat

    import pytest

    spec = importlib.util.spec_from_file_location("rotation", "playbooks/files/rotate_clients.py")
    rotation = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rotation)
    clients = tmp_path / "clients"
    clients.mkdir()
    rotation.CLIENTS = clients
    rotation.REGISTRY = tmp_path / "registry"
    monkeypatch.setattr(rotation.os, "fchown", lambda *_: None)
    token = clients / "monitoring.token"
    token.write_text("fixture")
    token.chmod(0o600)
    rotation.REGISTRY.write_text(json.dumps({"clients": [
        {"client_id": "monitoring", "token_sha256": rotation.digest("fixture")}
    ]}))
    sync = os.fsync

    def fail_registry(fd):
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode) and os.path.samestat(info, tmp_path.stat()):
            raise OSError("registry sync failed")
        sync(fd)

    args = ["monitoring", "", "A"]
    pending = clients / ".reload-pending"
    monkeypatch.setattr(os, "fsync", fail_registry)
    with pytest.raises(OSError, match="registry sync failed"):
        rotation.main(args)
    receipt = pending.read_text()
    published = token.read_bytes()
    with pytest.raises(OSError, match="registry sync failed"):
        rotation.main(args)
    with pytest.raises(OSError, match="registry sync failed"):
        rotation.main(["--complete", receipt])
    assert pending.read_text() == receipt
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(os, "fsync", sync)
    rotation.main(args)
    assert json.loads(capsys.readouterr().out) == {"changed": False, "pending": receipt}
    assert token.read_bytes() == published
    rotation.main(["--complete", receipt])
    assert not pending.exists()


def test_backup_approle_partial_install_resumes_locally(tmp_path):
    import sys

    play = yaml.safe_load(Path("playbooks/vault-post-init.yml").read_text())[-1]
    backup, = play["roles"]
    role_tasks = yaml.safe_load(Path("roles/vault_snapshot_backup/tasks/main.yml").read_text())
    copies = [task for task in role_tasks if task.get("register") in {"vault_snapshot_backup_role_id", "vault_snapshot_backup_secret_id"}]
    assert [task["register"] for task in copies] == ["vault_snapshot_backup_role_id", "vault_snapshot_backup_secret_id"]
    for task in copies:
        params = task["ansible.builtin.copy"]
        assert params.pop("owner") == params.pop("group") == "root"
        assert params["dest"].startswith("{{ vault_snapshot_backup_runtime_dir }}/credentials/")
    handoff = tmp_path / "handoff" / "snapshot-approle"
    handoff.mkdir(parents=True)
    credentials = tmp_path / "runtime" / "credentials"
    credentials.mkdir(parents=True)
    for name in ("role-id", "secret-id"):
        (handoff / name).write_text("fixture-" + name)
        (handoff / name).chmod(0o400)
    variables = {k: v for k, v in backup["vars"].items() if k in {
        "vault_snapshot_backup_role_id_source", "vault_snapshot_backup_secret_id_source",
        "vault_snapshot_backup_run_now",
    }}
    variables.update(vault_post_init_handoff_dir=str(handoff.parent),
                     vault_snapshot_backup_runtime_dir=str(credentials.parent),
                     ansible_python_interpreter=sys.executable)
    condition = next(t["when"] for t in role_tasks if t.get("register") == "vault_snapshot_backup_run")
    variables["vault_snapshot_backup_verification"] = {"changed": False}
    # Stop the first installation after RoleID. Resume with unchanged handoff files.
    tasks = [copies[0]]
    for changed in ("true", "false"):
        tasks.extend(copies)
        tasks.append({"ansible.builtin.assert": {"that": [
            "not vault_snapshot_backup_role_id.changed",
            f"vault_snapshot_backup_secret_id.changed == {changed}",
            f"({condition}) == {changed}",
        ]}})
    fixture = tmp_path / "retry.yml"
    fixture.write_text(yaml.safe_dump([dict(hosts="localhost", connection="local", become=False,
                                            gather_facts=False, vars=variables, tasks=tasks)]))
    subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", str(fixture)],
                   cwd=tmp_path, check=True, timeout=45, env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]})
    for name in ("role-id", "secret-id"):
        installed = credentials / ("snapshot-" + name)
        assert installed.read_bytes() == (handoff / name).read_bytes()
        assert installed.stat().st_mode & 0o777 == 0o400


def test_post_init_workload_interruption_replays_backup_role(tmp_path):
    import json
    import sys

    plays = yaml.safe_load(Path("playbooks/vault-post-init.yml").read_text())
    # Keep play boundaries, fatal error handling, role conditions and tmpfs cleanup.
    sources = plays[1]["tasks"][0]["block"][0]
    assert "ansible.builtin.stat" in sources
    sources["loop"] = []
    fixture = tmp_path / "retry.yml"
    fixture.write_text(yaml.safe_dump(plays))
    inventory = tmp_path / "hosts"
    inventory.write_text("localhost ansible_connection=local\nai-5820-01 ansible_connection=local\n")
    handoff = tmp_path / "handoff/snapshot-approle"
    handoff.mkdir(parents=True)
    runtime = tmp_path / "runtime"
    installed = runtime / "credentials"
    installed.mkdir(parents=True)
    exports = tmp_path / "exports"

    def role(name, tasks):
        directory = tmp_path / "roles" / name / "tasks"
        directory.mkdir(parents=True)
        (directory / "main.yml").write_text(yaml.safe_dump(tasks))

    # The issuer records whether it created a new handoff on this invocation.
    issuer = tmp_path / "issue.py"
    issuer.write_text("""
import json, sys
from pathlib import Path
directory = Path(sys.argv[1])
new = not (directory / 'secret-id').exists()
if new:
    for name in ('role-id', 'secret-id'):
        (directory / name).write_text('synthetic-' + name)
print(json.dumps({'snapshot_handoff_changed': new}))
""")
    role("vault_post_init", [{
        "ansible.builtin.command": {"argv": [sys.executable, str(issuer), str(handoff)]},
        "register": "vault_post_init_result",
        "changed_when": "(vault_post_init_result.stdout | from_json).snapshot_handoff_changed",
    }])
    role("vault_platform_credentials", [{
        "ansible.builtin.fail": {"msg": "synthetic workload interruption"},
        "when": "interrupt_workload",
    }])
    tasks = yaml.safe_load(Path("roles/vault_snapshot_backup/tasks/main.yml").read_text())
    copies = [t for t in tasks if t["name"].startswith("Install the protected snapshot AppRole")]
    assert len(copies) == 2
    for task in copies:
        params = task["ansible.builtin.copy"]
        assert params["dest"].startswith("{{ vault_snapshot_backup_runtime_dir }}/credentials/")
        params.pop("owner")
        params.pop("group")
    export = next(t for t in tasks if t.get("register") == "vault_snapshot_backup_run")
    verification = [t for t in tasks if t.get("register") == "vault_snapshot_backup_verification"]
    for t in verification + tasks[tasks.index(export)+1:]:
        t["ansible.builtin.copy"].pop("owner")
        t["ansible.builtin.copy"].pop("group")
    assert export.pop("ansible.builtin.systemd_service")["name"] == "vault-encrypted-raft-backup.service"
    export["ansible.builtin.command"] = {"argv": [
        sys.executable, "-c", "import sys\nif sys.argv[2] == 'fail': sys.exit(1)\n"
        "open(sys.argv[1], 'a').write('export\\n')", str(exports), "{{ export_mode }}"]}
    role("vault_snapshot_backup", [*copies, *verification, *tasks[tasks.index(export):]])

    def run(interrupt, export_mode="ok"):
        variables = dict(ansible_become=False, ansible_python_interpreter=sys.executable,
                         vault_post_init_enabled=True, interrupt_workload=interrupt, export_mode=export_mode,
                         snapshot_verification={"changed": False},
                         vault_post_init_handoff_dir=str(handoff.parent),
                         vault_snapshot_backup_runtime_dir=str(runtime))
        return subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", str(inventory),
                               str(fixture), "-e", json.dumps(variables)], cwd=tmp_path,
                              env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
                              capture_output=True, text=True, timeout=45)

    failed = run(True)
    assert failed.returncode and "synthetic workload interruption" in failed.stdout, failed.stdout + failed.stderr
    assert not list(installed.iterdir()) and not exports.exists()
    originals = {name: (handoff / name).stat().st_mtime_ns for name in ("role-id", "secret-id")}
    interrupted = run(False, "fail")
    assert interrupted.returncode and not exports.exists()
    assert all((installed / ("snapshot-" + name)).is_file() for name in originals)
    for _ in range(2):
        result = run(False)
        assert result.returncode == 0, result.stdout + result.stderr
        for name, stamp in originals.items():
            assert (handoff / name).stat().st_mtime_ns == stamp
            dest = installed / ("snapshot-" + name)
            assert dest.is_file(), result.stdout
            assert dest.read_bytes() == (handoff / name).read_bytes()
            assert dest.stat().st_mode & 0o777 == 0o400
        assert exports.read_text() == "export\n"


def test_backup_retention_preserves_configured_key(tmp_path):
    source = tmp_path / "reports"
    source.mkdir()
    (source / "report").write_bytes(b"current")
    dest = tmp_path / "archives"
    dest.mkdir()
    key = dest / "aihost-20000101T000000000000Z.tar.gz.enc"
    key.touch(mode=0o600)
    key.write_text(secrets.token_hex(32))
    previous = [dest / f"aihost-999901{day:02d}T000000000000Z.tar.gz.enc" for day in range(1, 9)]
    for path in previous:
        path.write_bytes(b"previous")
    env = {"PATH": os.environ["PATH"], "AIHOST_BACKUP_KEY_FILE": str(key)}
    subprocess.run(["scripts/aihost-backup", "--source-dir", source, "--dest-dir", dest],
                   check=True, env=env)
    assert key.is_file()
    assert not previous[0].exists() and all(path.exists() for path in previous[1:])
    current, = set(dest.iterdir()).difference(previous, [key])
    data = subprocess.check_output(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2",
                                    "-pass", "file:" + str(key), "-in", str(current)], env=env)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        assert archive.extractfile("reports/report").read() == b"current"


def test_rotation_cannot_acknowledge_unverified_clients(tmp_path, monkeypatch, capsys):
    import importlib.util
    import json
    import pytest

    spec = importlib.util.spec_from_file_location("rotation", "playbooks/files/rotate_clients.py")
    rotation = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rotation)
    rotation.CLIENTS = tmp_path
    rotation.REGISTRY = tmp_path / "registry"
    monkeypatch.setattr(rotation.os, "fchown", lambda *_: None)
    names = ["monitoring", "workload"]
    for name in names:
        token = tmp_path / (name + ".token")
        token.write_text("fixture")
        token.chmod(0o600)
    rotation.REGISTRY.write_text(json.dumps({"clients": [
        {"client_id": name, "token_sha256": rotation.digest("fixture")} for name in names
    ]}))
    args = [",".join(names), "", "A"]
    rotation.main(args)
    pending = tmp_path / ".reload-pending"
    receipt = json.loads(capsys.readouterr().out)["pending"]
    assert receipt.endswith(":monitoring,workload")
    for value in (receipt, "A:" + "a" * 32, "A"):
        pending.write_text(value)
        before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
        for generation in ("A", "B"):
            with pytest.raises(ValueError, match="pending"):
                rotation.main(["monitoring", "", generation])
            assert capsys.readouterr().out == ""
            assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
        rotation.main(args)
        assert json.loads(capsys.readouterr().out) == {"changed": False, "pending": value}
    rotation.main(["--complete", value])
    assert capsys.readouterr().out.strip() == "completed"
    assert not pending.exists()

    # A newer rotation can stop after replacing a per-client marker but
    # before publishing the new global receipt.
    pending.write_text("A")
    marker = tmp_path / ".rotation-workload"
    state = json.loads(marker.read_text())
    state.update(id="B", superseded=["A"])
    marker.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="pending"):
        rotation.main(["monitoring", "", "A"])
    assert capsys.readouterr().out == ""
    rotation.main([",".join(names), "", "B"])
    assert json.loads(capsys.readouterr().out)["pending"].endswith(":monitoring,workload")


def test_rotation_requires_successful_credential_inspection(tmp_path):
    import sys

    play, = yaml.safe_load(Path("playbooks/rotate_tokens.yml").read_text())
    inspect = next(task for task in play["tasks"] if task.get("register") == "credentials")
    assert "LoadCredential" in inspect["ansible.builtin.command"]
    assert inspect["no_log"]
    tasks = []
    for status, output, failed in [(1, "", True), (0, "monitoring:fixture", True), (0, "", False)]:
        probe = dict(inspect, ignore_errors=True)
        probe["ansible.builtin.command"] = {"argv": [
            sys.executable, "-c", f"print({output!r}); raise SystemExit({status})"]}
        tasks.extend([probe, {"ansible.builtin.assert": {"that": [f"(credentials is failed) == {failed}"]}}])
    fixture = tmp_path / "inspect.yml"
    fixture.write_text(yaml.safe_dump([dict(hosts="localhost", connection="local", gather_facts=False,
        vars=dict(rotation_clients=["vmalert"], ansible_python_interpreter=sys.executable), tasks=tasks)]))
    result = subprocess.run([str(Path(sys.executable).with_name("ansible-playbook")), "-i", "localhost,", fixture],
                            cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_rotation_completion_rechecks_partial_successor(tmp_path, monkeypatch, capsys):
    import importlib.util
    import json

    spec = importlib.util.spec_from_file_location("rotation", "playbooks/files/rotate_clients.py")
    rotation = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rotation)
    rotation.CLIENTS = tmp_path
    rotation.REGISTRY = tmp_path / "registry"
    monkeypatch.setattr(rotation.os, "fchown", lambda *_: None)
    token = tmp_path / "vmalert.token"
    token.write_text("fixture")
    token.chmod(0o600)
    rotation.REGISTRY.write_text(json.dumps({"clients": [
        {"client_id": "vmalert", "token_sha256": rotation.digest("fixture")}
    ]}))
    rotation.main(["vmalert", "", "A"])
    expected = json.loads(capsys.readouterr().out)["pending"]
    pending = tmp_path / ".reload-pending"
    marker = tmp_path / ".rotation-vmalert"
    for path, replacement in [
        (marker, json.dumps(dict(json.loads(marker.read_text()), id="B"))),
        (token, "different"),
        (rotation.REGISTRY, json.dumps({"clients": [{"client_id": "vmalert", "token_sha256": "different"}]})),
    ]:
        original = path.read_bytes()
        path.write_text(replacement)
        rotation.main(["--complete", expected])
        assert capsys.readouterr().out.strip() == "superseded"
        assert pending.read_text() == expected
        path.write_bytes(original)
    rotation.main(["--complete", expected])
    assert capsys.readouterr().out.strip() == "completed"
    assert not pending.exists()


def test_rotation_stops_before_delivery_on_superseded_receipt():
    import jinja2

    play, = yaml.safe_load(Path("playbooks/rotate_tokens.yml").read_text())
    task = next(t for t in play["tasks"] if t.get("register") == "completed")
    failed = jinja2.Environment().compile_expression(task["failed_when"])
    for rc, output, expected in [(0, "superseded", True), (1, "completed", True), (0, "completed\n", False)]:
        assert failed(completed=dict(rc=rc, stdout=output)) == expected
    delivery = next(t for t in play["tasks"] if t["name"].startswith("Deliver rotated"))
    command = delivery["block"][0]["ansible.builtin.command"]
    assert command["stdin_add_newline"] is False
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["b64decode"] = lambda value: value
    selected = {"results": [{"item": "operator", "content": "other"}, {"item": "vmalert", "content": "verified"}]}
    assert env.from_string(command["stdin"]).render(selected=selected) == "verified"


def test_fast_gate_prometheus_sources(tmp_path):
    workflow = yaml.safe_load(Path(".github/workflows/fast-gate.yml").read_text())
    script = next(step["run"] for step in workflow["jobs"]["fast"]["steps"]
                  if step["name"] == "Install Prometheus tooling")
    quality = yaml.safe_load(Path(".github/workflows/quality.yml").read_text())
    steps = quality["jobs"]["quality"]["steps"]
    gate = next(i for i, step in enumerate(steps) if step.get("run") == "make quality")
    assert any(step.get("run") == script for step in steps[:gate])
    sudo = tmp_path / "sudo"
    sudo.write_text('#!/bin/sh\necho "$@"\nexit "$RESULT"\n')
    sudo.chmod(0o755)
    for result in (0, 42):
        run = subprocess.run(["/bin/bash", "-e", "-c", script], text=True, capture_output=True,
                             env={"PATH": str(tmp_path), "RESULT": str(result)})
        assert run.returncode == result
        commands = run.stdout.splitlines()
        assert len(commands) == (1 if result else 2)
        for command in commands:
            assert command.startswith("apt-get ")
            assert "-o Dir::Etc::sourcelist=/etc/apt/sources.list.d/ubuntu.sources" in command
            assert "-o Dir::Etc::sourceparts=-" in command
            assert "allow-unauthenticated" not in command
        assert commands[0].endswith(" update")
        if not result:
            assert commands[1].endswith(" install -y --no-install-recommends prometheus")


def test_rotation_reserves_scope_before_first_token(tmp_path, monkeypatch):
    import importlib.util
    import json
    import pytest

    spec = importlib.util.spec_from_file_location("rotation", "playbooks/files/rotate_clients.py")
    rotation = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rotation)
    monkeypatch.setattr(rotation.os, "fchown", lambda *_: None)
    names = ["workload", "monitoring"]
    for case in ("fresh", "expanded"):
        root = tmp_path / case
        root.mkdir()
        rotation.CLIENTS = root
        rotation.REGISTRY = root / "registry"
        for name in names:
            token = root / (name + ".token")
            token.write_text("fixture")
            token.chmod(0o600)
        rotation.REGISTRY.write_text(json.dumps({"clients": [
            {"client_id": name, "token_sha256": rotation.digest("fixture")} for name in names
        ]}))
        pending = root / ".reload-pending"
        if case == "expanded":
            rotation.rotate(["monitoring"], set(), "A")
            old = pending.read_text()
        first = root / "workload.token"
        replace = rotation.replace

        def interrupt(path, data):
            replace(path, data)
            if path == first:
                raise OSError("interrupted")

        with monkeypatch.context() as patch:
            patch.setattr(rotation, "replace", interrupt)
            with pytest.raises(OSError, match="interrupted"):
                rotation.rotate(names, set(), "B")
        published = first.read_bytes()
        with pytest.raises(ValueError, match="pending"):
            rotation.rotate(["monitoring"], set(), "C")
        if case == "expanded":
            assert not rotation.complete_reload(old)
        assert not rotation.complete_reload(pending.read_text())
        assert rotation.rotate(names, set(), "B")
        assert first.read_bytes() == published
        assert rotation.complete_reload(pending.read_text())
        assert not pending.exists()


def test_notifier_rejects_delayed_delivery(tmp_path):
    import base64
    import sys

    target = tmp_path / "monitoring.token"
    helper = Path("roles/observability/files/install_notifier.py")

    def deliver(expected, value):
        return subprocess.run([sys.executable, helper, target, expected],
                              input=base64.b64encode(value), capture_output=True, timeout=5)

    winner = b"new-fixture\n"
    assert deliver("missing", winner).returncode == 0
    inode = target.stat().st_ino
    assert deliver("missing", b"stale-fixture").returncode != 0
    assert target.read_bytes() == winner
    assert deliver("missing", winner).stdout == b"unchanged\n"
    assert target.stat().st_ino == inode
    assert target.stat().st_mode & 0o777 == 0o600
    import hashlib
    previous = hashlib.sha256(winner).hexdigest()
    assert deliver(previous, b"next").returncode == 0
    assert deliver(previous, b"delayed").returncode != 0
    assert target.read_bytes() == b"next"
