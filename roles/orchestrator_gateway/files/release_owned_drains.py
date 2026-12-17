"""Remove only rollout-owned drain entries from gateway-state.json after a failed R5 swap.

Reads an ownership map {worker_id: drain_since} as JSON on stdin. Entries whose stored drain
stamp still equals the rollout-owned stamp are removed; every other drain entry is preserved.
The update is atomic, fsynced, revision-tracked, and verified from disk before returning.
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import sys
import tempfile
from pathlib import Path
from typing import Any


def _validate_stamp(value: Any, label: str) -> None:
    if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"invalid {label}")


def _validate_state(state: Any) -> None:
    if not isinstance(state, dict) or not isinstance(state.get("drained"), dict):
        raise ValueError("missing drain state")
    for worker, stamp in state["drained"].items():
        if not isinstance(worker, str) or not worker:
            raise ValueError("invalid drain worker")
        _validate_stamp(stamp, "drain receipt")
    revisions = state.get("drain_revisions", {})
    if not isinstance(revisions, dict) or any(
            not isinstance(worker, str) or type(number) is not int or number < 0
            for worker, number in revisions.items()):
        raise ValueError("invalid drain revision")
    if "drain_proofs" in state and not isinstance(state["drain_proofs"], dict):
        raise ValueError("invalid drain proofs")


def _validate_owned(raw: Any) -> dict[str, float]:
    if not isinstance(raw, dict):
        raise ValueError("owned drains must be a JSON object")
    owned: dict[str, float] = {}
    for worker, stamp in raw.items():
        if not isinstance(worker, str) or not worker:
            raise ValueError("invalid owned worker")
        _validate_stamp(stamp, "owned stamp")
        owned[worker] = stamp
    return owned


def _publish(path: Path, state: dict[str, Any]) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(state, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temporary.unlink(missing_ok=True)


def release_owned(path: Path, owned: dict[str, Any]) -> dict[str, Any]:
    owned = _validate_owned(owned)
    if path.is_symlink():
        raise ValueError("gateway state must not be a symbolic link")
    if not path.exists():
        return {"changed": False, "released": [], "already_absent": sorted(owned),
                "skipped_mismatch": [], "preserved": [], "remaining_drained": {},
                "verified": True}
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.is_symlink() or path.stat().st_uid != os.geteuid():
            raise ValueError("state must belong to the invoking gateway user")
        state = json.loads(path.read_text(encoding="utf-8"))
        _validate_state(state)
        original_drained = dict(state["drained"])
        drained = dict(original_drained)
        revisions = dict(state.get("drain_revisions", {}))
        proofs = dict(state.get("drain_proofs", {}))
        released: list[str] = []
        already_absent: list[str] = []
        skipped_mismatch: list[str] = []
        for worker, stamp in sorted(owned.items()):
            if worker not in drained:
                already_absent.append(worker)
                continue
            if drained[worker] != stamp or type(drained[worker]) not in (float, int):
                skipped_mismatch.append(worker)
                continue
            del drained[worker]
            revisions[worker] = revisions.get(worker, 0) + 1
            proofs.pop(worker, None)
            released.append(worker)
        changed = bool(released)
        desired = dict(state)
        if changed:
            desired["drained"] = drained
            desired["drain_revisions"] = revisions
            if proofs:
                desired["drain_proofs"] = proofs
            else:
                desired.pop("drain_proofs", None)
            _publish(path, desired)
        verified_state = json.loads(path.read_text(encoding="utf-8"))
        _validate_state(verified_state)
        if verified_state != desired:
            raise ValueError("gateway state verification failed after drain cleanup")
        preserved_expected = {worker: stamp for worker, stamp in original_drained.items()
                              if worker not in released}
        if verified_state["drained"] != preserved_expected:
            raise ValueError("unrelated drain entries changed during cleanup")
        for worker in released:
            if worker in verified_state["drained"]:
                raise ValueError("owned drain remains after cleanup")
        for worker in skipped_mismatch:
            if worker not in verified_state["drained"]:
                raise ValueError("unowned drain was removed")
        return {
            "changed": changed,
            "released": sorted(released),
            "already_absent": sorted(already_absent),
            "skipped_mismatch": sorted(skipped_mismatch),
            "preserved": sorted(preserved_expected),
            "remaining_drained": verified_state["drained"],
            "verified": True,
        }


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: release_owned_drains.py STATE")
    try:
        result = release_owned(Path(sys.argv[1]), json.load(sys.stdin))
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise SystemExit(f"drain cleanup refused: {error}") from None
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
