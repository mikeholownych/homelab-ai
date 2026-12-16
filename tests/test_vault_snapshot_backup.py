"""Exercise the exporter without Vault, credentials or network access."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile

import jinja2
import pytest
import yaml


JSON_ERROR = json.dumps({"error": "x" * 1200}, separators=(",", ":")).encode()
ROLE = Path(__file__).resolve().parents[1] / "roles/vault_snapshot_backup"
spec = importlib.util.spec_from_file_location("exporter", ROLE / "files/vault-encrypted-raft-backup.py")
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)


def archive(*, bad_hash=False, bad_size=False, missing=None, size=2048, metadata=None):
    state = os.urandom(size)
    meta = json.dumps(dict(Index=12, Term=3, Version=1, Size=len(state) + int(bad_size))).encode()
    if metadata is not None:
        meta = metadata
    files = {"meta.json": meta, "state.bin": state}
    files["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in files.items()
    ).encode()
    files["SHA256SUMS.sealed"] = b"opaque"
    if bad_hash:
        files["state.bin"] = state[::-1]
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, content in files.items():
            if name != missing:
                info = tarfile.TarInfo(name)
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
    return buf.getvalue()


@pytest.fixture
def backup(tmp_path, monkeypatch):
    remote = {}
    calls = []
    monkeypatch.setenv("VAULT_BACKUP_SMB_DIRECTORY", "snapshots")
    monkeypatch.setenv("VAULT_BACKUP_SMB_SHARE", "//fixture/share")
    make_temp = tempfile.TemporaryDirectory
    monkeypatch.setattr(exporter.tempfile, "TemporaryDirectory",
                        lambda **kwargs: make_temp(dir=tmp_path))

    def run(cmd):
        calls.append(cmd[0])
        if cmd[0] == "gpg":
            shutil.copyfile(cmd[-1], cmd[cmd.index("--output") + 1])
        else:
            operation, src, dest = cmd[-1].split()
            if operation == "put":
                remote[dest] = Path(src).read_bytes()
            else:
                Path(dest).write_bytes(remote[src])

    monkeypatch.setattr(exporter, "run", run)
    return remote, calls


def test_repeat_export_preserves_previous_object(backup, tmp_path, monkeypatch):
    remote, _ = backup
    exporter.export_snapshot(archive(), tmp_path / "unused")
    previous = remote.copy()
    run = exporter.run

    def fail_download(cmd):
        if cmd[-1].startswith("get "):
            raise RuntimeError("download failed")
        run(cmd)

    monkeypatch.setattr(exporter, "run", fail_download)
    with pytest.raises(RuntimeError, match="download failed"):
        exporter.export_snapshot(archive(), tmp_path / "unused")
    assert len(remote) == 2 and previous.items() <= remote.items()


@pytest.mark.parametrize("data", [
    JSON_ERROR, archive(bad_hash=True), archive(bad_size=True),
    archive(missing="SHA256SUMS"), archive(missing="meta.json"), archive(missing="state.bin"),
    archive()[:-6],
], ids=["json", "hash", "size", "checksums", "metadata", "state", "truncated"])
def test_reject_invalid_snapshot_before_export(backup, tmp_path, data):
    with pytest.raises(RuntimeError, match="Raft snapshot"):
        exporter.export_snapshot(data, tmp_path / "unused")
    assert backup == ({}, [])


@pytest.mark.parametrize("directory", ["/etc/aihost-vault-backup", "/srv/custom-backup"])
def test_environment_matches_installed_credentials(directory):
    settings = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    settings["vault_snapshot_backup_runtime_dir"] = directory
    template = jinja2.Template((ROLE / "templates/vault-backup.env.j2").read_text(), undefined=jinja2.StrictUndefined)
    env = dict(line.split("=", 1) for line in template.render(**settings).splitlines())
    names = {"CA": "vault-ca.crt", "ROLE_ID_FILE": "snapshot-role-id",
             "SECRET_ID_FILE": "snapshot-secret-id", "PASSPHRASE_FILE": "backup-passphrase"}
    for key, name in names.items():
        assert env["VAULT_BACKUP_" + key] == f"{directory}/credentials/{name}"


def test_unsealed_archive_with_large_state(backup, tmp_path):
    data = archive(missing="SHA256SUMS.sealed", size=1048577)
    exporter.export_snapshot(data, tmp_path / "unused")
    assert list(backup[0].values()) == [data]


@pytest.mark.parametrize("trailer", [b"", bytes(512), bytes(1024) + b"unexpected"],
                         ids=["missing", "one-block", "trailing-data"])
def test_reject_incomplete_or_extra_tar_data(backup, tmp_path, trailer):
    import gzip

    raw = gzip.decompress(archive())
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
        tar.getmembers()
        body = raw[:tar.offset]
    with pytest.raises(RuntimeError, match="Raft snapshot"):
        exporter.export_snapshot(gzip.compress(body + trailer), tmp_path / "unused")
    assert backup == ({}, [])


def test_reject_concatenated_snapshots(backup, tmp_path):
    with pytest.raises(RuntimeError, match="Raft snapshot"):
        exporter.export_snapshot(archive() + archive(), tmp_path / "unused")
    assert backup == ({}, [])


@pytest.mark.parametrize("metadata", [
    b'{"Size":1,"Size":2048,"Index":12,"Term":3,"Version":1}',
    b'{"Size":2048,"Index":12,"Term":3,"Version":1,"Configuration":NaN}',
    b'{"Size":2048,"Index":12,"Term":3,"Version":1,"Configuration":{"x":1e999}}',
    '{"Size":2048,"Index":12,"Term":3,"Version":1}'.encode("utf-16"),
], ids=["duplicate-size", "nonfinite", "overflow", "utf16"])
def test_reject_ambiguous_raft_metadata_before_export(backup, tmp_path, metadata):
    with pytest.raises(RuntimeError, match="Raft snapshot"):
        exporter.export_snapshot(archive(metadata=metadata), tmp_path / "unused")
    assert backup == ({}, [])


@pytest.fixture
def export_response(backup, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    for key in ("ROLE_ID_FILE", "SECRET_ID_FILE", "PASSPHRASE_FILE", "CA"):
        path = tmp_path / key
        path.write_text("fixture")
        monkeypatch.setenv("VAULT_BACKUP_" + key, str(path))
    monkeypatch.setenv("VAULT_BACKUP_ADDR", "https://fixture.invalid")
    real_stat = Path.stat

    def stat(path, *args, **kwargs):
        if path.parent == tmp_path and path.name in {"ROLE_ID_FILE", "SECRET_ID_FILE", "PASSPHRASE_FILE"}:
            return SimpleNamespace(st_uid=0, st_mode=0o600)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(exporter.ssl, "create_default_context", Mock())
    clock = Mock()
    clock.now.return_value = exporter.datetime.datetime(2026, 12, 16, tzinfo=exporter.datetime.timezone.utc)
    monkeypatch.setattr(exporter.datetime, "datetime", clock)

    def export(data):
        login = io.BytesIO(b'{"auth":{"client_token":"fixture","lease_duration":300}}')
        monkeypatch.setattr(exporter.urllib.request, "urlopen", Mock(side_effect=[login, io.BytesIO(data)]))
        exporter.main()

    return export


def test_interrupted_same_second_upload(backup, export_response, monkeypatch):
    remote, _ = backup
    export_response(archive())
    previous = remote.copy()
    assert len(previous) == 1
    run = exporter.run

    def interrupt(cmd):
        if cmd[-1].startswith("put "):
            _, src, dest = cmd[-1].split()
            remote[dest] = Path(src).read_bytes()[:64]
            raise RuntimeError("upload interrupted")
        run(cmd)

    monkeypatch.setattr(exporter, "run", interrupt)
    with pytest.raises(RuntimeError, match="upload interrupted"):
        export_response(archive())
    assert len(remote) == 2 and previous.items() <= remote.items()


def test_json_error_response_never_reaches_encryption(backup, export_response):
    data = JSON_ERROR
    assert len(data) == 1212
    with pytest.raises(RuntimeError, match="Raft snapshot"):
        export_response(data)
    assert backup == ({}, [])


def test_download_must_produce_fresh_plaintext(backup, export_response, monkeypatch, capsys):
    remote, _ = backup
    export_response(archive())
    previous = remote.copy()
    capsys.readouterr()
    run = exporter.run

    def missing_output(cmd):
        if cmd[0] == "gpg" and Path(cmd[-1]).name == "downloaded.gpg":
            return
        run(cmd)

    monkeypatch.setattr(exporter, "run", missing_output)
    with pytest.raises(RuntimeError, match="NAS snapshot verification failed"):
        export_response(archive())
    assert "uploaded_verified" not in capsys.readouterr().out
    assert previous.items() <= remote.items()
