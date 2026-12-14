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
