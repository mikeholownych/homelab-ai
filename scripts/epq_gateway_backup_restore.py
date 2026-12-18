#!/usr/bin/env python3
"""Verify the latest gateway evidence/state backup and restore it into isolation.

Reads the controller backup copies, verifies chain/state digests and retention,
restores into a disposable directory, appends a continuity probe there, and
records hashes/timing. The live gateway and live evidence are never modified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluations.backup_gateway_state import NAME, snapshot_directories, verify_snapshot  # noqa: E402
from evaluations.qualify_gateway_restore import restore  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dir_manifest_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.iterdir()):
        if path.is_file():
            digest.update(path.name.encode())
            digest.update(b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup-root", type=Path,
                        default=Path.home() / ".local/share/aihost/gateway-backups")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "assurance/evidence/epq-06-gateway-backup-restore.json")
    parser.add_argument("--keep", type=int, default=7)
    args = parser.parse_args(argv)
    backup_root = args.backup_root
    snapshots = snapshot_directories(backup_root)
    if not snapshots:
        raise SystemExit("no gateway backup snapshots found")
    latest = snapshots[-1]
    snapshot_before = dir_manifest_sha256(latest)
    verified = verify_snapshot(latest)
    receipt = json.loads((latest / "backup-receipt.json").read_text(encoding="utf-8"))
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="epq06-gateway-restore-") as temporary:
        target = Path(temporary) / "restored"
        result = restore(latest, target)
        restored_manifest = dir_manifest_sha256(target)
    restore_seconds = round(time.monotonic() - started, 3)
    snapshot_after = dir_manifest_sha256(latest)
    source_unchanged = snapshot_before == snapshot_after
    spec = __import__("yaml").safe_load((ROOT / "spec/aihost-system.spec.yml").read_text(encoding="utf-8"))
    release_digest = spec["release_binding"]["release_manifest_digest"]
    head = __import__("subprocess").run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                        capture_output=True, text=True, check=True).stdout.strip()
    created_at = datetime.fromisoformat(receipt["created_at"])
    now = datetime.now(timezone.utc)
    rpo_seconds = round((now - created_at).total_seconds(), 3)
    retained = [p.name for p in snapshots]
    retention_ok = (len(retained) == args.keep and len(retained) >= 2 and
                    all(NAME.fullmatch(name) for name in retained))
    ok = (result["passed"] and result["continuity_preserved"]
          and result["backup_records"] == verified["evidence_records"]
          and result["backup_records"] >= 101770
          and source_unchanged and retention_ok)
    doc = {
        "schema_version": "1.0.0",
        "evidence_id": "EPQ-WAVE4-GATEWAY-BACKUP-RESTORE",
        "generated_at": now.isoformat(),
        "baseline_head": head,
        "release_manifest_digest": release_digest,
        "snapshot": {
            "path": str(latest),
            "name": latest.name,
            "manifest_sha256": file_sha256(latest / "snapshot.json"),
            "snapshot_content_sha256_before": snapshot_before,
            "snapshot_content_sha256_after": snapshot_after,
            "source_unchanged": source_unchanged,
            "created_at": receipt["created_at"],
            "source_host": receipt.get("source_host"),
            "release_directory": receipt.get("release_directory"),
            "evidence_records": verified["evidence_records"],
            "evidence_head": verified["evidence_head"],
            "verified": True,
        },
        "restore": {
            **result,
            "restored_manifest_sha256": restored_manifest,
            "restore_seconds_rto": restore_seconds,
            "data_age_seconds_rpo": rpo_seconds,
        },
        "retention": {
            "keep": args.keep,
            "retained_count": len(retained),
            "snapshots": retained,
            "retention_verified": retention_ok,
        },
        "ok": ok,
    }
    doc["digest"] = hashlib.sha256(
        json.dumps({k: v for k, v in doc.items() if k != "digest"},
                   sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"ok": ok, "records": result["backup_records"],
                      "restored_records": result["restored_records"],
                      "continuity_preserved": result["continuity_preserved"],
                      "rto_seconds": restore_seconds, "rpo_seconds": rpo_seconds,
                      "retained": len(retained), "output": str(args.output)}, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
