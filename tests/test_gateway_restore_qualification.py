"""Restore qualification must preserve chain continuity and reject incomplete/corrupt backups."""
import io
import json

import pytest

from evaluations.qualify_gateway_restore import copy_prefix, restore, snapshot
from orchestrator_runtime.evidence import EvidenceStore


def source_state(tmp_path, monkeypatch):
    monkeypatch.setenv('ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES', '1024')
    source = tmp_path / 'live'
    source.mkdir()
    store = EvidenceStore(source / 'evidence-chain.jsonl', anchor_stream=io.StringIO())
    for i in range(12):
        store.append('test', value='x' * 200, index=i)
    (source / 'client-usage.json').write_text('{"client":2}')
    (source / 'gateway-state.json').write_text('{}')
    return source, store


def test_sealed_backup_restores_continuity_without_modifying_live_state(tmp_path, monkeypatch):
    source, store = source_state(tmp_path, monkeypatch)
    before = {p.name: p.read_bytes() for p in source.iterdir()}
    backup = tmp_path / 'backup'
    manifest = snapshot(source, backup)
    assert any('.sealed-' in name for name in manifest['files'])
    result = restore(backup, tmp_path / 'restored')
    assert result['passed'] and result['continuity_preserved']
    assert store.head == manifest['evidence_head']
    assert before == {p.name: p.read_bytes() for p in source.iterdir()}
    assert (backup.stat().st_mode & 0o777) == 0o700


def test_restore_rejects_tampered_backup(tmp_path, monkeypatch):
    source, _ = source_state(tmp_path, monkeypatch)
    backup = tmp_path / 'backup'
    snapshot(source, backup)
    (backup / 'client-usage.json').write_text('{"client":0}')
    with pytest.raises(ValueError, match='digest mismatch'):
        restore(backup, tmp_path / 'restored')


def test_prefix_omits_only_partial_final_line_and_enforces_budget(tmp_path):
    source = tmp_path / 'source'
    source.write_bytes(b'{"complete":1}\n{"incomplete":')
    target = tmp_path / 'snapshot'
    copy_prefix(source, target, 1024)
    assert target.read_bytes() == b'{"complete":1}\n'
    with pytest.raises(ValueError, match='byte budget'):
        copy_prefix(source, tmp_path / 'too-large', 1)


def test_copy_prefix_reports_truncated_byte_count(tmp_path):
    source = tmp_path / 'source'
    source.write_bytes(b'{"complete":1}\n{"partial":')
    target = tmp_path / 'snapshot'
    copied = copy_prefix(source, target, 1024)
    assert copied == target.stat().st_size == len(b'{"complete":1}\n')


def test_backup_will_not_overwrite_or_include_credentials(tmp_path, monkeypatch):
    source, _ = source_state(tmp_path, monkeypatch)
    (source / 'clients.json').write_text('{"secret":"do-not-copy"}')
    backup = tmp_path / 'backup'
    manifest = snapshot(source, backup)
    assert 'clients.json' not in manifest['files']
    with pytest.raises(FileExistsError):
        snapshot(source, backup)
    assert 'do-not-copy' not in json.dumps(manifest)


def test_legacy_genesis_attachments_are_preserved_with_honest_provenance(tmp_path):
    import hashlib
    source = tmp_path / 'live'
    source.mkdir()
    old = source / 'legacy.jsonl'
    old.write_bytes(b'old sealed format\n')
    digest = hashlib.sha256(old.read_bytes()).hexdigest()
    EvidenceStore(source / 'evidence-chain.jsonl', anchor_stream=io.StringIO()).genesis(
        sealed_predecessors=[{'path': str(old), 'sha256': digest}])
    manifest = snapshot(source, tmp_path / 'backup')
    attachment = manifest['legacy_attachments'][0]
    assert attachment['genesis_attested'] and attachment['sha256'] == digest
    assert (tmp_path / 'backup' / attachment['snapshot_file']).read_bytes() == old.read_bytes()
    assert restore(tmp_path / 'backup', tmp_path / 'restored')['legacy_attachments'] == 1


def test_legacy_mismatch_and_out_of_root_reference_fail_closed(tmp_path):
    import hashlib
    source = tmp_path / 'live'
    source.mkdir()
    old = source / 'legacy.jsonl'
    old.write_bytes(b'old format\n')
    EvidenceStore(source / 'evidence-chain.jsonl', anchor_stream=io.StringIO()).genesis(
        sealed_predecessors=[{'path': str(old), 'sha256': hashlib.sha256(b'other').hexdigest()}])
    with pytest.raises(ValueError, match='differs from genesis'):
        snapshot(source, tmp_path / 'bad-backup')
    outside = tmp_path / 'other.jsonl'
    outside.write_text('outside\n')
    other = tmp_path / 'other-live'
    other.mkdir()
    EvidenceStore(other / 'evidence-chain.jsonl', anchor_stream=io.StringIO()).genesis(
        sealed_predecessors=[{'path': str(outside), 'unreadable': 'PermissionError'}])
    with pytest.raises(ValueError, match='outside allowed'):
        snapshot(other, tmp_path / 'outside-backup')


def test_previously_unreadable_legacy_file_is_captured_without_historical_attestation(tmp_path):
    source = tmp_path / 'live'
    source.mkdir()
    old = source / 'legacy.jsonl'
    old.write_text('unattested old bytes\n')
    EvidenceStore(source / 'evidence-chain.jsonl', anchor_stream=io.StringIO()).genesis(
        sealed_predecessors=[{'path': str(old), 'unreadable': 'PermissionError'}])
    manifest = snapshot(source, tmp_path / 'backup')
    assert manifest['legacy_attachments'][0]['genesis_attested'] is False
    result = restore(tmp_path / 'backup', tmp_path / 'restored')
    assert result['legacy_attachments'] == 1 and result['genesis_attested_legacy_attachments'] == 0


@pytest.mark.parametrize('records', [1, 2])
def test_snapshot_keeps_complete_unterminated_record(tmp_path, records):
    source = tmp_path / 'live'
    source.mkdir()
    path = source / 'evidence-chain.jsonl'
    store = EvidenceStore(path)
    for i in range(records):
        store.append('item', index=i)
    path.write_bytes(path.read_bytes().rstrip(b'\n'))
    manifest = snapshot(source, tmp_path / 'copy')
    assert manifest['evidence_records'] == records and manifest['evidence_head'] == store.head
    assert (tmp_path / 'copy' / path.name).read_bytes() == path.read_bytes()


def test_probe_rotation_and_cumulative_anchors(tmp_path, monkeypatch):
    import orchestrator_runtime.evidence as evidence
    monkeypatch.setenv('ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES', '1024')
    monkeypatch.setattr(evidence, 'ANCHOR_EVERY', 1)
    source = tmp_path / 'live'
    source.mkdir()
    anchors = io.StringIO()
    path = source / 'evidence-chain.jsonl'
    store = EvidenceStore(path, anchor_stream=anchors)
    store.append('small')
    store.append('large', data='X' * 1500)
    snapshot(source, tmp_path / 'copy')
    result = restore(tmp_path / 'copy', tmp_path / 'restore')
    assert result['restored_records'] == 4
    store.append('rotate')
    EvidenceStore(path, anchor_stream=anchors)
    assert [int(line.split('records=')[1].split()[0]) for line in anchors.getvalue().splitlines()] == [1, 2, 3, 4, 4]


@pytest.mark.parametrize('field,value', [('evidence_head', 'bad'), ('evidence_records', 99)])
def test_optimized_restore_checks_manifest(tmp_path, monkeypatch, field, value):
    import subprocess
    import sys
    source, _ = source_state(tmp_path, monkeypatch)
    backup = tmp_path / 'copy'
    manifest = snapshot(source, backup)
    manifest[field] = value
    (backup / 'snapshot.json').write_text(json.dumps(manifest))
    result = subprocess.run([sys.executable, '-O', '-m', 'evaluations.qualify_gateway_restore',
                             'restore', '--source', str(backup), '--target', str(tmp_path / 'restore')],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode != 0 and 'continuity' in result.stderr


@pytest.mark.parametrize('bad', [
    b'{"drained":[]}', b'{"drained":{"w":false}}', b'{"drained":{"w":0}}',
    b'{"drained":{"w":1e999}}', b'{"drained":{"w":"1"}}',
    b'{"drain_revisions":[]}', b'{"drain_revisions":{"w":true}}',
    b'{"drain_revisions":{"w":-1}}', b'{"drain_revisions":{"w":1.5}}',
])
def test_reject_bad_drain_state(tmp_path, monkeypatch, bad):
    import hashlib
    source, _ = source_state(tmp_path, monkeypatch)
    backup = tmp_path / 'copy'
    manifest = snapshot(source, backup)
    name = 'gateway-state.json'
    (source / name).write_bytes(bad)
    with pytest.raises(ValueError, match='state'):
        snapshot(source, tmp_path / 'invalid')
    (backup / name).write_bytes(bad)
    manifest['files'][name] = dict(bytes=len(bad), sha256=hashlib.sha256(bad).hexdigest())
    (backup / 'snapshot.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='state'):
        restore(backup, tmp_path / 'restore')


def test_relocated_legacy_can_be_backed_up_and_missing_attachment_fails(tmp_path):
    import hashlib
    source = tmp_path / 'live'
    source.mkdir()
    old = source / 'legacy.jsonl'
    old.write_bytes(b'original')
    EvidenceStore(source / 'evidence-chain.jsonl').genesis(
        sealed_predecessors=[{'path': str(old), 'sha256': hashlib.sha256(old.read_bytes()).hexdigest()}])
    backup = tmp_path / 'copy'
    manifest = snapshot(source, backup)
    old.unlink()
    restore(backup, tmp_path / 'restored')
    second = snapshot(tmp_path / 'restored', tmp_path / 'second')
    assert second['legacy_attachments'] == manifest['legacy_attachments']
    name = manifest['legacy_attachments'][0]['snapshot_file']
    # The second backup must restore independently of both earlier copies.
    (tmp_path / 'restored').rename(tmp_path / 'retired')
    (tmp_path / 'retired' / name).unlink()
    del manifest['files'][name]
    (backup / name).unlink()
    recovered = tmp_path / "recovered"
    result = restore(tmp_path / "second", recovered)
    assert result["continuity_preserved"] and result["legacy_attachments"] == 1
    assert (recovered / name).read_bytes() == b"original"
    (backup / 'snapshot.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='attachment'):
        restore(backup, tmp_path / 'invalid')


def test_predecessor_head_must_match_sealed_bytes(tmp_path, monkeypatch):
    from orchestrator_runtime.evidence import record_hash, verify_file
    source, _ = source_state(tmp_path, monkeypatch)
    path = source / 'evidence-chain.jsonl'
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[0]['sealed_predecessor']['head'] = '0' * 64
    for i, row in enumerate(rows):
        if i:
            row['previous_hash'] = rows[i - 1]['record_hash']
        row['record_hash'] = record_hash(row)
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    assert not verify_file(path)[0]


@pytest.mark.parametrize("with_proof", [False, True])
def test_valid_drain_state_round_trip(tmp_path, monkeypatch, with_proof):
    source, _ = source_state(tmp_path, monkeypatch)
    raw = b'{"drained":{"w":1.5,"v":2},"drain_revisions":{"w":0,"v":3}}'
    if with_proof:
        raw = json.dumps(dict(json.loads(raw), drain_proofs={"v": {"digest": "a" * 64, "revision": 3}})).encode()
    (source / 'gateway-state.json').write_bytes(raw)
    snapshot(source, tmp_path / 'backup')
    assert restore(tmp_path / 'backup', tmp_path / 'target')['passed']
    assert (tmp_path / 'target/gateway-state.json').read_bytes() == raw


@pytest.mark.parametrize("invalid", ["manifest", "receipt", "unapproved"])
def test_restore_rejects_invalid_inventory_before_copy(tmp_path, monkeypatch, invalid):
    source, _ = source_state(tmp_path, monkeypatch)
    backup = tmp_path / "backup"
    manifest = snapshot(source, backup)
    metadata = backup / "snapshot.json"
    if invalid == "manifest":
        metadata.symlink_to(metadata.rename(tmp_path / "external.json"))
    elif invalid == "receipt":
        (backup / "backup-receipt.json").mkdir()
    else:
        (backup / "extra.txt").write_bytes((backup / "gateway-state.json").read_bytes())
        manifest["files"]["extra.txt"] = manifest["files"]["gateway-state.json"]
        metadata.write_text(json.dumps(manifest))
    target = tmp_path / "restored"
    with pytest.raises(ValueError, match="inventory|manifest|receipt"):
        restore(backup, target)
    assert not target.exists()


def test_restore_verifies_copied_state_bytes(tmp_path, monkeypatch):
    import shutil

    source, _ = source_state(tmp_path, monkeypatch)
    backup = tmp_path / "backup"
    snapshot(source, backup)
    copy = shutil.copyfile

    def changed_copy(src, dst):
        copy(src, dst)
        if dst.name == "client-usage.json":
            dst.write_text('{"client":3}')

    monkeypatch.setattr(shutil, "copyfile", changed_copy)
    with pytest.raises(ValueError, match="digest mismatch"):
        restore(backup, tmp_path / "restored")


@pytest.mark.parametrize("attested", [True, False])
def test_rotated_legacy_attestation_requires_boolean(tmp_path, monkeypatch, attested):
    import hashlib

    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1024")
    source = tmp_path / "live"
    source.mkdir()
    legacy = source / "legacy.jsonl"
    legacy.write_bytes(b"historical evidence\n")
    anchor = {"path": str(legacy)}
    if attested:
        anchor["sha256"] = hashlib.sha256(legacy.read_bytes()).hexdigest()
    store = EvidenceStore(source / "evidence-chain.jsonl", anchor_stream=io.StringIO())
    store.genesis(sealed_predecessors=[anchor])
    for _ in range(3):
        store.append("event", payload="x" * 1100)
    backup = tmp_path / "backup"
    manifest = snapshot(source, backup)
    assert sum(".sealed-" in name for name in manifest["files"]) == 2
    legacy.unlink()
    result = restore(backup, tmp_path / "valid")
    assert result["legacy_attachments"] == 1
    assert result["genesis_attested_legacy_attachments"] == int(attested)
    manifest["legacy_attachments"][0]["genesis_attested"] = int(attested)
    (backup / "snapshot.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="attachment metadata"):
        restore(backup, tmp_path / "invalid")


def test_large_unterminated_record_across_interrupted_rotation(tmp_path, monkeypatch):
    import os

    source = tmp_path / "live"
    source.mkdir()
    path = source / "evidence-chain.jsonl"
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1024")
    writer = EvidenceStore(path)
    writer.append("first", payload="x" * (1024**2 + 1))
    original = path.read_bytes().rstrip(b"\n")
    path.write_bytes(original)

    def interrupt(*args):
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            writer.append("second")
    seal = source / f"{path.name}.sealed-{writer.head}"
    assert seal.samefile(path)
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", str(4 * 1024**2))
    for phase, count in (("linked", 1), ("rotated", 3)):
        if phase == "rotated":
            writer = EvidenceStore(path)
            writer.append("second")
        backup = tmp_path / phase
        manifest = snapshot(source, backup)
        assert manifest["evidence_head"] == writer.head
        assert manifest["evidence_records"] == count
        assert (backup / (path.name if count == 1 else seal.name)).read_bytes() == original
        result = restore(backup, tmp_path / f"restored-{phase}")
        assert result["continuity_preserved"] and result["restored_records"] == count + 1
        assert seal.read_bytes() == original


def test_snapshot_cannot_trim_damage_from_sealed_segment(tmp_path, monkeypatch):
    source, _ = source_state(tmp_path, monkeypatch)
    seal = next(source.glob("evidence-chain.jsonl.sealed-*"))
    with seal.open("ab") as stream:
        stream.write(b'{"partial":')
    with pytest.raises(ValueError, match="digest mismatch"):
        snapshot(source, tmp_path / "copy")


@pytest.mark.parametrize("invalid", ["boolean", "float", "schema", "duplicate", "nested"])
def test_ambiguous_inventory_rejected_before_restore_and_retention(tmp_path, invalid):
    from evaluations.backup_gateway_state import verify_snapshot

    source = tmp_path / "source"
    source.mkdir()
    EvidenceStore(source / "evidence-chain.jsonl", anchor_stream=io.StringIO()).append("first")
    backup = tmp_path / "backup"
    manifest = snapshot(source, backup)
    assert manifest["evidence_records"] == 1
    if invalid == "boolean":
        manifest["evidence_records"] = True
    elif invalid == "float":
        entry = manifest["files"]["evidence-chain.jsonl"]
        entry["bytes"] = float(entry["bytes"])
    elif invalid == "schema":
        manifest["schema_version"] = 999
    raw = json.dumps(manifest)
    if invalid == "duplicate":
        raw = '{"evidence_records": 9,' + raw[1:]
    elif invalid == "nested":
        raw = raw.replace('"bytes":', '"bytes": 0, "bytes":')
    (backup / "snapshot.json").write_text(raw)
    with pytest.raises(ValueError, match="inventory"):
        verify_snapshot(backup)
    target = tmp_path / "restore"
    with pytest.raises(ValueError, match="inventory"):
        restore(backup, target)
    assert not target.exists()


@pytest.mark.parametrize("raw", [
    b'{"drain_proofs":[]}', b'{"drain_proofs":null}',
    '{}'.encode('utf-16'), '{}'.encode('utf-8-sig'),
], ids=["proof-list", "proof-null", "utf16", "bom"])
def test_unloadable_gateway_state_is_never_certified(tmp_path, monkeypatch, raw):
    import hashlib
    from evaluations.backup_gateway_state import verify_snapshot

    source, _ = source_state(tmp_path, monkeypatch)
    backup = tmp_path / "copy"
    manifest = snapshot(source, backup)
    name = "gateway-state.json"
    (source / name).write_bytes(raw)
    (backup / name).write_bytes(raw)
    manifest["files"][name] = dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    (backup / "snapshot.json").write_text(json.dumps(manifest))
    for operation in (lambda: verify_snapshot(backup), lambda: snapshot(source, tmp_path / "invalid"),
                      lambda: restore(backup, tmp_path / "restore")):
        with pytest.raises(ValueError, match="state"):
            operation()
