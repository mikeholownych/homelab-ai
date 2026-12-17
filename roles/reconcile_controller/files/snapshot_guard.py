"""Refuse to reconcile from a snapshot that disagrees with the approved release pin."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

REF = re.compile(r"^[0-9a-f]{40}$")
MISMATCH_EXIT = 78


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     prefix=f".{path.name}.", delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        except Exception:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def write_status(path: Path, payload: dict) -> None:
    atomic_write(path, json.dumps(payload, indent=2, sort_keys=True) + "\n")


def write_metrics(path: Path | None, target: str, status: str) -> None:
    if path is None:
        return
    safe_target = target.replace("\\", "\\\\").replace('"', '\\"')
    safe_status = status.replace("\\", "\\\\").replace('"', '\\"')
    ok = 1 if status == "ok" else 0
    text = (
        f'aihost_reconcile_preflight_ok{{target="{safe_target}",status="{safe_status}"}} {ok}\n'
        f'aihost_reconcile_preflight_mismatch{{target="{safe_target}"}} {1 - ok}\n'
    )
    atomic_write(path, text)


def snapshot_head(snapshot_dir: Path) -> str:
    output = subprocess.check_output(
        ["git", "-c", "safe.directory=*", "rev-parse", "HEAD"],
        cwd=snapshot_dir, text=True, stderr=subprocess.PIPE,
    )
    return output.strip()


def evaluate(snapshot_dir: Path, approved_file: Path, unit_ref: str | None) -> tuple[dict, str]:
    checked_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "target": None,
        "checked_at": checked_at,
        "ok": False,
        "status": "error",
        "failure_class": "preflight_error",
        "approved_ref": None,
        "snapshot_head": None,
        "unit_ref": unit_ref,
        "snapshot_dir": str(snapshot_dir),
        "approved_file": str(approved_file),
    }
    try:
        approved_ref = approved_file.read_text(encoding="utf-8").strip()
    except OSError as error:
        payload["error"] = f"cannot read approved snapshot pin: {error}"
        return payload, "error"
    payload["approved_ref"] = approved_ref
    try:
        head = snapshot_head(snapshot_dir)
    except (OSError, subprocess.CalledProcessError) as error:
        payload["error"] = f"cannot read snapshot git HEAD: {error}"
        return payload, "error"
    payload["snapshot_head"] = head
    if not REF.fullmatch(approved_ref):
        payload["failure_class"] = "invalid_approved_ref"
        payload["error"] = f"approved snapshot pin is not a full commit: {approved_ref!r}"
        return payload, "error"
    if not unit_ref:
        payload["failure_class"] = "missing_unit_ref"
        payload["error"] = "AIHOST_SNAPSHOT_REF is not set"
        return payload, "error"
    if not REF.fullmatch(unit_ref):
        payload["failure_class"] = "invalid_unit_ref"
        payload["error"] = f"unit snapshot ref is not a full commit: {unit_ref!r}"
        return payload, "error"
    mismatches = []
    if head != approved_ref:
        mismatches.append(f"snapshot HEAD {head} != approved pin {approved_ref}")
    if unit_ref != approved_ref:
        mismatches.append(f"unit AIHOST_SNAPSHOT_REF {unit_ref} != approved pin {approved_ref}")
    if head != unit_ref:
        mismatches.append(f"snapshot HEAD {head} != unit AIHOST_SNAPSHOT_REF {unit_ref}")
    if mismatches:
        payload.update({
            "status": "mismatch",
            "failure_class": "snapshot_pin_mismatch",
            "error": "; ".join(mismatches),
        })
        return payload, "mismatch"
    payload.update({"ok": True, "status": "ok", "failure_class": None})
    return payload, "ok"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-dir", required=True, type=Path)
    parser.add_argument("--approved-file", required=True, type=Path)
    parser.add_argument("--status-file", required=True, type=Path)
    parser.add_argument("--metrics-file", type=Path)
    parser.add_argument("--target", default="ai-5820-01")
    args = parser.parse_args(argv)
    payload, status = evaluate(args.snapshot_dir.absolute(), args.approved_file.absolute(),
                               os.environ.get("AIHOST_SNAPSHOT_REF"))
    payload["target"] = args.target
    payload["status"] = status
    write_status(args.status_file, payload)
    metrics_file = args.metrics_file
    if metrics_file is None:
        metrics_file = args.status_file.with_suffix(".prom")
    write_metrics(metrics_file, args.target, status)
    if status != "ok":
        print(f"reconcile preflight refused ({payload['failure_class']}): {payload['error']}",
              file=sys.stderr)
        return MISMATCH_EXIT
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
