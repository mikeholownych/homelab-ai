"""Stage a candidate ID behind an existing admission barrier as the gateway user."""
from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import sys
import tempfile
from pathlib import Path
from typing import Any


def _validate(state: dict[str, Any]) -> None:
    if not isinstance(state, dict) or not all(isinstance(state.get(key), dict)
                                              for key in ("drained", "drain_revisions")):
        raise ValueError("missing drain state")
    for key, stamp in state["drained"].items():
        if not key or type(stamp) not in (float, int) or not math.isfinite(stamp) or stamp <= 0:
            raise ValueError("invalid drain receipt")
    if any(type(n) is not int or n < 0 for n in state["drain_revisions"].values()):
        raise ValueError("invalid drain revision")


def _change(state: dict[str, Any], worker: str, stamp: float | None) -> dict[str, Any]:
    drains = state["drained"].copy()
    revisions = state["drain_revisions"].copy()
    if stamp is None:
        del drains[worker]
    else:
        drains[worker] = stamp
    revisions[worker] = revisions.get(worker, 0) + 1
    result = {**state, "drained": drains, "drain_revisions": revisions}
    if "drain_proofs" in state:
        proofs = state["drain_proofs"].copy()
        proofs.pop(worker, None)
        if proofs:
            result["drain_proofs"] = proofs
        else:
            del result["drain_proofs"]
    return result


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


def transfer(path: Path, baseline: dict[str, Any], outgoing: str, incoming: str, phase: str) -> bool:
    """Compare against the original transaction snapshot even on retries."""
    _validate(baseline)
    if not incoming or outgoing not in baseline["drained"] or incoming in baseline["drained"]:
        raise ValueError("invalid transfer endpoints")
    dual = _change(baseline, incoming, baseline["drained"][outgoing])
    if phase == "prepare":
        expected, desired = baseline, dual
    elif phase in ("commit", "abort"):
        expected = dual
        desired = _change(dual, outgoing if phase == "commit" else incoming, None)
    else:
        raise ValueError("invalid transfer phase")

    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if path.is_symlink() or path.stat().st_uid != os.geteuid():
            raise ValueError("state must belong to the invoking gateway user")
        current = json.loads(path.read_text(encoding="utf-8"))
        _validate(current)
        if current == desired or (phase == "abort" and current == baseline):
            return False
        if current != expected:
            raise ValueError("drain ownership changed")
        _publish(path, desired)
        return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("outgoing")
    parser.add_argument("incoming")
    parser.add_argument("phase", choices=("prepare", "commit", "abort"))
    args = parser.parse_args()
    print(json.dumps({"changed": transfer(args.state, json.load(sys.stdin), args.outgoing, args.incoming, args.phase)}))
