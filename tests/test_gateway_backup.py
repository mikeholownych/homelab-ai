"""Backups must fail closed on corruption and never extract links or traversal members."""
import io
import tarfile

import pytest

from evaluations.backup_gateway_state import extract_snapshot, prune, verify_snapshot
from evaluations.qualify_gateway_restore import restore, snapshot
from orchestrator_runtime.evidence import EvidenceStore


def make_backup(root, name):
    source = root / ('source-' + name)
    source.mkdir()
    EvidenceStore(source / 'evidence-chain.jsonl', anchor_stream=io.StringIO()).append('probe')
    target = root / name
    snapshot(source, target)
    return target


def test_verify_detects_evidence_tampering(tmp_path):
    backup = make_backup(tmp_path, '20261031T010000Z-aaaaaaaaaaaa')
    verify_snapshot(backup)
    with (backup / 'evidence-chain.jsonl').open('ab') as stream:
        stream.write(b'{}\n')
    with pytest.raises(ValueError, match='hash/size'):
        verify_snapshot(backup)


@pytest.mark.parametrize('name,kind', [('../escape', tarfile.REGTYPE), ('./clients.json', tarfile.REGTYPE),
                                      ('./evidence-chain.jsonl', tarfile.SYMTYPE)])
def test_archive_rejects_traversal_credentials_and_links(tmp_path, name, kind):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w') as archive:
        member = tarfile.TarInfo(name)
        member.type = kind
        if kind == tarfile.SYMTYPE:
            member.linkname = '/etc/passwd'
        else:
            member.size = 2
        archive.addfile(member, io.BytesIO(b'{}') if kind == tarfile.REGTYPE else None)
    raw.seek(0)
    with tarfile.open(fileobj=raw, mode='r|') as archive, pytest.raises(ValueError):
        extract_snapshot(archive, tmp_path)


def test_retention_only_removes_whole_verified_owned_snapshots(tmp_path):
    names = ['20261031T010000Z-aaaaaaaaaaaa', '20261031T020000Z-bbbbbbbbbbbb', '20261031T030000Z-cccccccccccc']
    for name in names:
        make_backup(tmp_path, name)
    unrelated = tmp_path / 'operator-archive'
    unrelated.mkdir()
    removed = prune(tmp_path, 2)
    assert removed == names[:1]
    assert unrelated.exists()
    for name in names[1:]:
        verify_snapshot(tmp_path / name)


def test_verification_rejects_missing_legacy_attachment(tmp_path):
    import hashlib
    import json
    source = tmp_path / 'live'
    source.mkdir()
    old = source / 'legacy.jsonl'
    old.write_text('old bytes\n')
    EvidenceStore(source / 'evidence-chain.jsonl', anchor_stream=io.StringIO()).genesis(
        sealed_predecessors=[{'path': str(old), 'sha256': hashlib.sha256(old.read_bytes()).hexdigest()}])
    backup = tmp_path / 'backup'
    manifest = snapshot(source, backup)
    verify_snapshot(backup)
    manifest['legacy_attachments'] = []
    (backup / 'snapshot.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='attachment missing'):
        verify_snapshot(backup)


@pytest.mark.parametrize("omit", ["evidence-chain.jsonl", "gateway-state.json", "all"])
def test_manifest_must_cover_payload(tmp_path, omit):
    import json
    source = tmp_path / 'live'
    source.mkdir()
    EvidenceStore(source / 'evidence-chain.jsonl').append('probe')
    (source / 'gateway-state.json').write_text('{}')
    backup = tmp_path / 'backup'
    manifest = snapshot(source, backup)
    if omit == "all":
        manifest['files'].clear()
    else:
        del manifest['files'][omit]
    (backup / 'snapshot.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='inventory'):
        verify_snapshot(backup)
    with pytest.raises(ValueError, match='inventory'):
        restore(backup, tmp_path / 'restored')
    assert not (tmp_path / 'restored').exists()


@pytest.mark.parametrize("count", [3, 4])
def test_damage_blocks_pruning_before_any_deletion(tmp_path, count):
    copies = [make_backup(tmp_path, f'20261031T0{i}0000Z-aaaaaaaaaaaa') for i in range(count)]
    (copies[-2] / 'evidence-chain.jsonl').write_bytes(b'bad')
    with pytest.raises(ValueError, match='hash/size'):
        prune(tmp_path, 2)
    assert all(p.exists() for p in copies)


@pytest.mark.parametrize("prefix", ["ms-s1", "t5820"])
def test_controller_initial_retention_and_release(tmp_path, monkeypatch, capsys, prefix):
    import json
    import shutil
    import subprocess
    from evaluations import backup_gateway_state as controller
    backup = make_backup(tmp_path, "template")
    root = tmp_path / "backups"
    release = f"/var/lib/aihost/releases/{prefix}-gateway-sha256-" + "a" * 64
    monkeypatch.setattr(controller.sys, "argv", ["backup", "--backup-root", str(root)])
    monkeypatch.setattr(controller.subprocess, "run",
                        lambda *a, **kw: subprocess.CompletedProcess([], 0, release))
    monkeypatch.setattr(controller, "transfer_snapshot",
                        lambda argv, pending: shutil.copytree(backup, pending, dirs_exist_ok=True))
    assert controller.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["retained"] == 1
    verify_snapshot(root / result["snapshot"])


def test_cleanup_failure_preserves_primary_error(tmp_path, monkeypatch):
    import subprocess
    from evaluations import backup_gateway_state as controller

    def remote(argv, **kwargs):
        if "systemctl" in argv[-1]:
            return subprocess.CompletedProcess([], 0, "/var/lib/aihost/releases/t5820-gateway-fixture")
        if "rm -rf" in argv[-1]:
            raise subprocess.TimeoutExpired("cleanup", 180)
        raise subprocess.CalledProcessError(1, argv, stderr="source unavailable")

    monkeypatch.setattr(controller.sys, "argv", ["backup", "--backup-root", str(tmp_path)])
    monkeypatch.setattr(controller.subprocess, "run", remote)
    with pytest.raises(RuntimeError, match="source unavailable"):
        controller.main()
    assert not list(tmp_path.glob(".pending-*"))


def test_timeout_interrupts_blocked_archive_read(tmp_path):
    import subprocess
    import sys
    from evaluations import backup_gateway_state as controller
    with pytest.raises(subprocess.TimeoutExpired):
        controller.transfer_snapshot([sys.executable, "-c", "import time; time.sleep(3)"], tmp_path, timeout=0.2)


def test_local_archive_transfer_round_trip(tmp_path):
    from evaluations.backup_gateway_state import transfer_snapshot
    source = make_backup(tmp_path, "snapshot")
    pending = tmp_path / "pending"
    pending.mkdir()
    transfer_snapshot(["tar", "-C", str(source), "-cf", "-", "."], pending, timeout=5)
    assert verify_snapshot(pending) == verify_snapshot(source)


def test_controller_rejects_unrecognized_release(tmp_path, monkeypatch):
    import subprocess
    from evaluations import backup_gateway_state as controller
    monkeypatch.setattr(controller.sys, "argv", ["backup", "--backup-root", str(tmp_path)])
    monkeypatch.setattr(controller.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(
        [], 0, "/var/lib/aihost/releases/unknown-gateway-fixture"))
    with pytest.raises(ValueError, match="unexpected gateway release"):
        controller.main()
    assert not list(tmp_path.glob(".pending-*"))


@pytest.mark.parametrize('name,bad', [
    ('gateway-state.json', b'{"drained":{"worker":0}}'),
    ('gateway-state.json', b'{"drain_revisions":{"worker":false}}'),
    ('client-usage.json', b'[]'),
])
def test_unrestorable_state_blocks_retention_until_corrected(tmp_path, name, bad):
    import hashlib
    import json

    copies = [make_backup(tmp_path, f'20261031T0{i}0000Z-aaaaaaaaaaaa') for i in range(3)]
    metadata = copies[1] / 'snapshot.json'
    manifest = json.loads(metadata.read_text())

    def replace_state(raw):
        (copies[1] / name).write_bytes(raw)
        manifest['files'][name] = dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        metadata.write_text(json.dumps(manifest))

    replace_state(bad)
    with pytest.raises(ValueError, match='state'):
        prune(tmp_path, 2)
    assert all(copy.exists() for copy in copies)
    replace_state(b'{}')
    assert prune(tmp_path, 2) == [copies[0].name]


@pytest.mark.parametrize('schema', [1, 2])
def test_controller_rejects_inconsistent_legacy_attestation(tmp_path, schema):
    import json

    source = tmp_path / 'live'
    source.mkdir()
    old = source / 'old.jsonl'
    old.write_bytes(b'old')
    EvidenceStore(source / 'evidence-chain.jsonl', anchor_stream=io.StringIO()).genesis(
        sealed_predecessors=[{'path': str(old)}])
    backup = tmp_path / 'backup'
    manifest = snapshot(source, backup)
    verify_snapshot(backup)
    manifest['schema_version'] = schema
    manifest['legacy_attachments'][0]['genesis_attested'] = True
    (backup / 'snapshot.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='attachment'):
        verify_snapshot(backup)


@pytest.mark.parametrize("index", [0, 3])
@pytest.mark.parametrize("kind", ["directory", "link", "dangling"])
def test_receipt_path_cannot_hide_unverified_payload(tmp_path, index, kind):
    copies = [make_backup(tmp_path, f'20261031T0{i}0000Z-aaaaaaaaaaaa') for i in range(4)]
    receipt = copies[index] / "backup-receipt.json"
    if kind == "directory":
        receipt.mkdir()
        (receipt / "unlisted").write_text("preserve")
    else:
        receipt.symlink_to("snapshot.json" if kind == "link" else "missing")
    with pytest.raises(ValueError, match="receipt"):
        prune(tmp_path, 2)
    assert all(copy.exists() for copy in copies)


@pytest.mark.parametrize("extra", [
    "unapproved.txt",
    "evidence-chain.jsonl.sealed-" + "a" * 64,
    "legacy-evidence-" + "b" * 64 + ".jsonl",
])
def test_pruning_rejects_manifested_but_unreferenced_payload(tmp_path, extra):
    import json

    copies = [make_backup(tmp_path, f'20261031T0{i}0000Z-aaaaaaaaaaaa') for i in range(4)]
    backup = copies[-1]
    metadata = backup / "snapshot.json"
    manifest = json.loads(metadata.read_text())
    active = "evidence-chain.jsonl"
    (backup / extra).write_bytes((backup / active).read_bytes())
    manifest["files"][extra] = manifest["files"][active]
    metadata.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="inventory"):
        prune(tmp_path, 2)
    assert all(copy.exists() for copy in copies)


def test_controller_accepts_referenced_segments_after_rotation(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1024")
    source = tmp_path / "live"
    source.mkdir()
    store = EvidenceStore(source / "evidence-chain.jsonl", anchor_stream=io.StringIO())
    for index in range(3):
        store.append("probe", index=index, data="x" * 1100)
    backup = tmp_path / "copy"
    manifest = snapshot(source, backup)
    assert sum(".sealed-" in name for name in manifest["files"]) == 2
    assert verify_snapshot(backup) == manifest


def test_controller_preserves_new_snapshot_on_timestamp_tie(tmp_path, monkeypatch, capsys):
    import json
    import shutil
    import subprocess
    import sys
    from datetime import datetime, timezone
    from unittest.mock import Mock
    from evaluations import backup_gateway_state as controller

    root = tmp_path / "backups"
    root.mkdir()
    for suffix in ("b", "c"):
        prior = make_backup(root, "20261031T010000Z-" + suffix * 12)
        (prior / "backup-receipt.json").write_text(json.dumps({"source_host": "mike@10.0.8.5"}))
    live = tmp_path / "live"
    live.mkdir()
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1024")
    path = live / "evidence-chain.jsonl"
    store = EvidenceStore(path, anchor_stream=io.StringIO())
    store.append("first", data="x" * 1100)
    store.append("second", data="y" * (1024**2 + 1))
    path.write_bytes(path.read_bytes().rstrip(b"\n"))
    scratch = tmp_path / "scratch"
    local_run = subprocess.run

    def remote(argv, **kwargs):
        if "input" in kwargs:
            return local_run([sys.executable, "-W", "error", "-", "snapshot",
                              "--source", str(live), "--target", str(scratch)], **kwargs)
        if "rm -rf" in argv[-1]:
            shutil.rmtree(scratch)
            return subprocess.CompletedProcess(argv, 0)
        return subprocess.CompletedProcess(argv, 0, "/var/lib/aihost/releases/t5820-gateway-abcdef1")

    clock = Mock()
    clock.now.return_value = datetime(2026, 10, 31, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(controller, "datetime", clock)
    monkeypatch.setattr(controller.uuid, "uuid4", Mock(side_effect=[Mock(hex=c * 32) for c in "ad"]))
    monkeypatch.setattr(sys, "argv", ["backup", "--backup-root", str(root), "--keep", "2"])
    monkeypatch.setattr(controller.subprocess, "run", remote)
    monkeypatch.setattr(controller, "transfer_snapshot",
                        lambda argv, pending: shutil.copytree(scratch, pending, dirs_exist_ok=True))
    assert controller.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["snapshot"] not in result["pruned_snapshots"]
    published = root / result["snapshot"]
    assert verify_snapshot(published)["evidence_head"] == store.head
    retained = controller.snapshot_directories(root)
    assert len(retained) == result["retained"] == 2
    with next(live.glob("*.sealed-*")).open("ab") as stream:
        stream.write(b'{"partial":')
    with pytest.raises(RuntimeError, match="digest mismatch"):
        controller.main()
    assert not capsys.readouterr().out
    assert controller.snapshot_directories(root) == retained
    assert not scratch.exists() and not list(root.glob(".pending-*"))
    for retained_copy in retained:
        verify_snapshot(retained_copy)


def test_retention_does_not_count_other_appliances(tmp_path):
    import json

    copies = [make_backup(tmp_path, f'20261031T0{i}0000Z-aaaaaaaaaaaa') for i in range(5)]
    for copy, host in zip(copies, ["t5820", None, "ms-s1", "ms-s1", "ms-s1"]):
        if host:
            (copy / "backup-receipt.json").write_text(json.dumps({"source_host": host}))
    assert prune(tmp_path, 2, published=copies[-1]) == [copies[2].name]
    assert all(copy.exists() for copy in (copies[0], copies[1], *copies[3:]))


@pytest.mark.parametrize("raw", ["{}", '{"source_host":null}', '{"source_host":" "}',
                                 '{"source_host":"one","source_host":"two"}', "{"])
def test_ambiguous_source_blocks_all_pruning(tmp_path, raw):
    copies = [make_backup(tmp_path, f'20261031T0{i}0000Z-aaaaaaaaaaaa') for i in range(4)]
    (copies[-1] / "backup-receipt.json").write_text(raw)
    with pytest.raises(ValueError):
        prune(tmp_path, 2)
    assert all(copy.exists() for copy in copies)


@pytest.mark.parametrize("keep", [-1, 0, True, 1, 31])
def test_invalid_retention_cannot_delete_snapshots(tmp_path, keep):
    copies = [make_backup(tmp_path, f'20261031T0{i}0000Z-aaaaaaaaaaaa') for i in range(3)]
    with pytest.raises(ValueError, match="keep"):
        prune(tmp_path, keep)
    assert all(copy.exists() for copy in copies)


def test_publish_prunes_only_the_current_source(tmp_path):
    import json

    copies = [make_backup(tmp_path, f'20261031T0{i}0000Z-aaaaaaaaaaaa') for i in range(6)]
    for i, copy in enumerate(copies):
        host = "t5820" if i % 2 else "ms-s1"
        (copy / "backup-receipt.json").write_text(json.dumps({"source_host": host}))
    assert prune(tmp_path, 2, published=copies[-1]) == [copies[1].name]
    assert copies[0].exists()
    assert prune(tmp_path, 2) == [copies[0].name]


def test_retained_transfers_restore_independently(tmp_path):
    import json
    import subprocess
    import sys
    from evaluations.backup_gateway_state import transfer_snapshot

    source = tmp_path / "source"
    copies = tmp_path / "copies"
    source.mkdir()
    copies.mkdir()
    store = EvidenceStore(source / "evidence-chain.jsonl", anchor_stream=io.StringIO())

    def run(op, src, dst):
        assert not dst.exists()
        return json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "evaluations.qualify_gateway_restore",
                    op,
                    "--source",
                    src,
                    "--target",
                    dst,
                ],
                timeout=6,
            )
        )

    targets = []
    for i in range(1, 4):
        store.append("fixture")
        (source / "gateway-state.json").write_text(
            json.dumps({"drained": {"fixture": i}})
        )
        (source / "client-usage.json").write_text(json.dumps({"fixture": i}))
        staging = tmp_path / str(i)
        run("snapshot", source, staging)
        target = copies / f"20261216T00000{i}Z-aaaaaaaaaaaa"
        targets.append(target)
        target.mkdir()
        transfer_snapshot(
            ["tar", "-C", str(staging), "-cf", "-", "."], target, timeout=5
        )
        (target / "backup-receipt.json").write_text('{"source_host":"fixture"}')
        assert verify_snapshot(target) == verify_snapshot(staging)
    bad = targets[1] / "client-usage.json"
    old = bad.read_bytes()
    bad.write_bytes(b"{}")
    with pytest.raises(ValueError, match="hash/size"):
        prune(copies, 2, published=target)
    assert all(t.exists() for t in targets)
    bad.write_bytes(old)
    assert prune(copies, 2, published=target) == [targets[0].name]
    for i, t in enumerate(targets[1:], 2):
        dst = tmp_path / f"restored{i}"
        result = run("restore", t, dst)
        assert (
            result["passed"]
            and result["continuity_preserved"]
            and result["restored_records"] == i + 1
        )
        for name in ["gateway-state.json", "client-usage.json"]:
            assert (dst / name).read_bytes() == (tmp_path / str(i) / name).read_bytes()
        assert verify_snapshot(t)["evidence_records"] == i
