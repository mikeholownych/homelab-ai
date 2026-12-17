"""Snapshot hash-policy gateway evidence/state and verify restoration in a separate directory.

Run as root on the appliance with the deployed release on PYTHONPATH. Never modifies live state.
Output directories must be new. No credentials or TLS keys are copied. Snapshot consistency is per
file; this is not a transactionally consistent full host or authentication backup.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
from pathlib import Path
import shutil
import sys
import time

from orchestrator_runtime.evidence import EvidenceStore, verify_file

MAX_BYTES = 512 * 1024**2


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for data in iter(lambda: stream.read(1024**2), b''):
            h.update(data)
    return h.hexdigest()


def copy_prefix(source: Path, target: Path, budget: int, *, trim_partial: bool = True) -> int:
    """Copy an opened inode's initial prefix; omit a partially written final JSONL record."""
    with source.open('rb') as src, target.open('xb') as dst:
        size = os.fstat(src.fileno()).st_size
        if size > budget:
            raise ValueError('snapshot byte budget exceeded')
        remaining = size
        while remaining:
            data = src.read(min(1024**2, remaining))
            if not data:
                raise ValueError('source shrank during snapshot')
            dst.write(data)
            remaining -= len(data)
        dst.flush()
    if not trim_partial:
        return size
    with target.open('r+b') as stream:
        # Find the start of the last record even when it spans multiple blocks.
        cursor = size
        while cursor:
            start = max(0, cursor - 1024**2)
            stream.seek(start)
            last = stream.read(cursor - start).rfind(b'\n')
            if last >= 0:
                cursor = start + last + 1
                break
            cursor = start
        if cursor < size:
            stream.seek(cursor)
            try:
                json.loads(stream.read())
            except ValueError as error:
                if not cursor:
                    raise ValueError('no complete evidence record') from error
                stream.truncate(cursor)
                size = cursor
    return size


def legacy_name(path: str) -> str:
    return 'legacy-evidence-' + hashlib.sha256(path.encode()).hexdigest() + '.jsonl'


def validate_state(name: str, raw: bytes) -> None:
    if len(raw) > 1024**2:
        raise ValueError('oversized state')
    try:
        state = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError) as error:
        raise ValueError('invalid state JSON') from error
    if not isinstance(state, dict):
        raise ValueError('invalid state')
    if name != 'gateway-state.json':
        return
    # Match OrchestratorRuntime._read_drains without importing the runtime on the controller.
    drained = state.get('drained', {})
    if not isinstance(drained, dict) or any(
        type(stamp) not in (int, float) or not 0 < stamp <= sys.float_info.max
        for stamp in drained.values()
    ):
        raise ValueError('invalid gateway drain state')
    revisions = state.get('drain_revisions', {})
    if not isinstance(revisions, dict) or any(type(n) is not int or n < 0 for n in revisions.values()):
        raise ValueError('invalid gateway state revisions')
    if not isinstance(state.get('drain_proofs', {}), dict):
        raise ValueError('invalid gateway state drain proofs')


def snapshot(source: Path, target: Path) -> dict:
    target.mkdir(mode=0o700, parents=False, exist_ok=False)
    active = 'evidence-chain.jsonl'
    used = copy_prefix(source / active, target / active, MAX_BYTES)
    current = target / active
    names = [active]
    while True:
        with current.open() as stream:
            first = json.loads(stream.readline())
        previous = first.get('sealed_predecessor')
        if not previous:
            break
        name = previous.get('file')
        if not name or Path(name).name != name or name in names:
            raise ValueError('invalid predecessor')
        used += copy_prefix(source / name, target / name, MAX_BYTES - used, trim_partial=False)
        names.append(name)
        current = target / name
    valid, count, head, problems = verify_file(target / active)
    if not valid:
        raise ValueError('snapshot chain invalid: ' + str(problems[:3]))
    # Older genesis records reference immutable archives using a separate legacy format.
    # Preserve them too, without pretending an unreadable-at-genesis file was historically attested.
    attachments = []
    referenced = set()
    for chain_name in list(names):
        with (target / chain_name).open() as stream:
            genesis = json.loads(stream.readline())
        for anchor in genesis.get('sealed_predecessors', []):
            legacy = Path(anchor.get('path', ''))
            if str(legacy) in referenced:
                continue
            referenced.add(str(legacy))
            name = legacy_name(str(legacy))
            # A restored chain keeps its original hashed path. Prefer its local immutable copy.
            local = source / name
            if local.is_symlink():
                raise ValueError('invalid local legacy attachment')
            if not local.is_file():
                if (not legacy.is_absolute() or legacy.is_symlink() or legacy.suffix != '.jsonl'
                        or legacy.resolve().parent not in (source.resolve(), Path('/var/lib/aihost/evidence').resolve())):
                    raise ValueError('legacy evidence path outside allowed evidence roots')
                local = legacy
            used += copy_prefix(local, target / name, MAX_BYTES - used, trim_partial=False)
            actual = digest(target / name)
            if anchor.get('sha256') and actual != anchor['sha256']:
                raise ValueError('legacy evidence differs from genesis anchor')
            names.append(name)
            attachments.append({'source_path': str(legacy), 'snapshot_file': name, 'sha256': actual,
                                'genesis_sha256': anchor.get('sha256'),
                                'genesis_attested': bool(anchor.get('sha256'))})
    # These are non-secret JSON runtime state files, not clients.json or credential files.
    for name in ['gateway-state.json', 'client-usage.json']:
        path = source / name
        if path.exists():
            for attempt in range(3):
                try:
                    raw = path.read_bytes()
                    validate_state(name, raw)
                    break
                except ValueError:
                    if attempt == 2:
                        raise
                    time.sleep(.1)
            (target / name).write_bytes(raw)
            names.append(name)
    manifest = {'schema_version': 2, 'evidence_records': count, 'evidence_head': head,
                'legacy_attachments': attachments,
                'files': {name: {'sha256': digest(target / name), 'bytes': (target / name).stat().st_size} for name in names}}
    (target / 'snapshot.json').write_text(json.dumps(manifest, indent=2) + '\n')
    for path in target.iterdir():
        path.chmod(0o600)
    return manifest


def validate_attachments(target: Path, manifest: dict) -> None:
    """Compare legacy declarations with the verified files and their genesis records."""
    files = manifest['files']
    active = 'evidence-chain.jsonl'
    attachments = {}
    referenced = set()
    name = active
    while True:
        if name not in files or name in referenced:
            raise ValueError('invalid chain inventory')
        referenced.add(name)
        with (target / name).open() as stream:
            first = json.loads(stream.readline())
        for anchor in first.get('sealed_predecessors', []):
            original = anchor['path']
            local = legacy_name(original)
            if local not in files:
                raise ValueError('legacy attachment missing')
            referenced.add(local)
            actual = files[local]['sha256']
            if anchor.get('sha256') and anchor['sha256'] != actual:
                raise ValueError('legacy attachment differs from genesis')
            attachments[original] = dict(source_path=original, snapshot_file=local, sha256=actual,
                                         genesis_sha256=anchor.get('sha256'), genesis_attested=bool(anchor.get('sha256')))
        previous = first.get('sealed_predecessor')
        if not previous:
            break
        name = previous['file']
        if not name.startswith(active + '.sealed-'):
            raise ValueError('invalid predecessor inventory')
    if set(files) - {'gateway-state.json', 'client-usage.json'} != referenced:
        raise ValueError('unreferenced evidence in snapshot inventory')
    declared = manifest.get('legacy_attachments', [])
    if attachments and not declared:
        raise ValueError('legacy attachment missing from manifest')
    if (not isinstance(declared, list) or len(declared) != len(attachments)
            or any(not isinstance(a, dict) or not isinstance(a.get('source_path'), str)
                   or not isinstance(a.get('genesis_attested'), bool) for a in declared)
            or {a['source_path']: a for a in declared} != attachments):
        raise ValueError('legacy attachment metadata mismatch')


ALLOWED = re.compile(r'^(snapshot\.json|gateway-state\.json|client-usage\.json|evidence-chain\.jsonl(?:\.sealed-[0-9a-f]{64})?|legacy-evidence-[0-9a-f]{64}\.jsonl)$')


def _inventory_object(pairs: list[tuple[str, object]]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate snapshot inventory key')
    return obj


def read_inventory(root: Path) -> dict:
    metadata = root / 'snapshot.json'
    if metadata.is_symlink() or not metadata.is_file():
        raise ValueError('invalid snapshot manifest')
    receipt = root / 'backup-receipt.json'
    if receipt.is_symlink() or (receipt.exists() and not receipt.is_file()):
        raise ValueError('invalid backup receipt path')
    manifest = json.loads(metadata.read_text(), object_pairs_hook=_inventory_object)
    if (not isinstance(manifest, dict) or type(manifest.get('schema_version')) is not int
            or manifest['schema_version'] not in (1, 2)):
        raise ValueError('unsupported snapshot inventory schema')
    if type(manifest.get('evidence_records')) is not int or manifest['evidence_records'] < 0:
        raise ValueError('invalid snapshot inventory continuity count')
    files = manifest.get('files')
    payload = {path.name for path in root.iterdir()} - {'snapshot.json', 'backup-receipt.json'}
    if not isinstance(files, dict) or 'evidence-chain.jsonl' not in files or set(files) != payload:
        raise ValueError('snapshot inventory does not cover the complete payload')
    if any(not ALLOWED.fullmatch(name) for name in files):
        raise ValueError('unexpected snapshot inventory member')
    for entry in files.values():
        if (not isinstance(entry, dict) or type(entry.get('bytes')) is not int
                or entry['bytes'] < 0):
            raise ValueError('invalid snapshot inventory byte count')
    return manifest


def restore(source: Path, target: Path) -> dict:
    manifest = read_inventory(source)
    files = manifest['files']
    active = 'evidence-chain.jsonl'
    target.mkdir(mode=0o700, parents=False, exist_ok=False)
    for name, expected in files.items():
        member = source / name
        if (Path(name).name != name or member.is_symlink() or not member.is_file()
                or member.stat().st_size != expected['bytes'] or digest(member) != expected['sha256']):
            raise ValueError('backup digest mismatch')
        shutil.copyfile(member, target / name)
        (target / name).chmod(0o600)
        if (target / name).stat().st_size != expected['bytes'] or digest(target / name) != expected['sha256']:
            raise ValueError('restored payload digest mismatch')
        if name in ('gateway-state.json', 'client-usage.json'):
            validate_state(name, (target / name).read_bytes())
    valid, count, head, problems = verify_file(target / active)
    if not valid or count != manifest['evidence_records'] or head != manifest['evidence_head']:
        raise ValueError('backup continuity mismatch: ' + str(problems[:3]))
    validate_attachments(target, manifest)
    store = EvidenceStore(target / active, anchor_stream=io.StringIO())
    if not store.chain_valid or store.head != head:
        raise ValueError('restored chain continuity mismatch')
    probe_id = store.append('qualification_restore_probe', source_head=head)
    valid, restored_count, restored_head, problems = verify_file(target / active)
    probe = store.records()[-1]
    with (target / active).open() as stream:
        first = json.loads(stream.readline())
    rotated = (first.get('event') == 'chain_genesis' and head is not None
               and first.get('sealed_predecessor', {}).get('head') == head)
    predecessor = first['record_hash'] if rotated else head
    if (not valid or restored_count != count + 1 + int(rotated) or restored_head != probe['record_hash']
            or probe['evidence_id'] != probe_id or probe['previous_hash'] != predecessor):
        raise ValueError('probe continuity mismatch: ' + str(problems[:3]))
    return {'passed': True, 'backup_records': count, 'restored_records': restored_count,
            'continuity_preserved': True,
            'legacy_attachments': len(manifest.get('legacy_attachments', [])),
            'genesis_attested_legacy_attachments': sum(a['genesis_attested'] for a in manifest.get('legacy_attachments', [])),
            'state_json_valid': all(isinstance(json.loads((target / name).read_text()), dict)
                for name in manifest['files'] if name.endswith('.json')),
            'scope': 'evidence chain and per-file non-secret runtime state; no auth/TLS/model/host restore'}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['snapshot', 'restore'])
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--target', type=Path, required=True)
    args = parser.parse_args()
    result = (snapshot if args.operation == 'snapshot' else restore)(args.source, args.target)
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
