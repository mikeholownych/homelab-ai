"""Fail closed on incomplete R5 telemetry, including boolean or string counts."""

import hashlib
import re
import secrets
from datetime import datetime
from math import isfinite
from typing import Any


def r5_members(view: dict[str, Any]) -> list[str]:
    workers = view.get("workers")
    if not isinstance(workers, dict):
        return []
    return [name for name, worker in workers.items() if worker["status"] != "stopped"]


def _zero(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value == 0


def r5_idle(view: dict, targets: list[str], gateway: bool) -> bool:
    if not targets:
        return False
    if gateway:
        scheduler = view.get("scheduler", {})
        if not all(_zero(scheduler.get(key)) for key in ("active_work", "queued_work")):
            return False
        if set(r5_members(view)) != set(targets):
            return False
    for name in targets:
        drain = view.get("workers", {}).get(name, {}).get("drain", {})
        if drain.get("state") != "drained" or not _zero(drain.get("inflight")):
            return False
        stamp = drain.get("since")
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or not stamp > 0:
            return False
    return True


def r5_health_response(response: dict[str, Any], owned: dict) -> bool:
    """A fully drained gateway has no routable workers until readmission."""
    view = response.get("json")
    if not isinstance(view, dict):
        return False
    if response.get("status") == 200:
        return True
    scheduler = view.get("scheduler")
    return (
        response.get("status") == 503
        and view.get("status") == "unavailable"
        and view.get("ready") is False and view.get("can_route") is False
        and isinstance(view.get("gateway"), dict) and view["gateway"].get("status") == "alive"
        and isinstance(scheduler, dict) and _zero(scheduler.get("available_workers"))
        and r5_idle(view, list(owned), True)
        and all(view["workers"][name]["drain"]["since"] == stamp for name, stamp in owned.items())
    )


def r5_ready(view: dict, owned: dict, before: dict, gateway: bool = False) -> bool:
    if not r5_idle(view, list(owned), gateway):
        return False
    for name, stamp in owned.items():
        worker = view["workers"][name]
        if worker["drain"]["since"] != stamp or worker.get("status") != "healthy":
            return False
        try:
            if datetime.fromisoformat(worker["last_check_timestamp"]) <= datetime.fromisoformat(before[name]):
                return False
        except (KeyError, ValueError, TypeError):
            return False
    return True


def r5_matches_receipt(saved: dict, identity: dict, response: dict) -> bool:
    """A receipt can only recover the same completed, still idle drain."""
    if not isinstance(saved, dict) or saved.get("identity") != identity:
        return False
    owned, before = saved.get("owned"), saved.get("before")
    if not isinstance(owned, dict) or not isinstance(before, dict) or owned.keys() != before.keys():
        return False
    view = response.get("json", {})
    if not r5_health_response(response, owned) or not r5_idle(view, list(owned), True):
        return False
    if not identity.get("release") or view.get("release_id") != identity["release"]:
        return False
    for name, stamp in owned.items():
        if isinstance(stamp, bool) or not isinstance(stamp, (float, int)) or not isfinite(stamp):
            return False
        if view["workers"][name]["drain"]["since"] != stamp:
            return False
        try:
            datetime.fromisoformat(before[name])
        except (ValueError, TypeError):
            return False
    return True


def r5_resume_transfer(saved: dict, identity: dict, response: dict) -> dict:
    """Select the live side without inferring ownership from timestamps alone."""
    if saved.get("readmitting") is True:
        targets, owned = saved["targets"], saved["owned"]
        view = response["json"]
        if (saved["identity"] != identity or not isinstance(owned, dict)
                or sorted(owned) != sorted(targets) or sorted(targets) != sorted(r5_members(view))):
            raise ValueError("changed readmission identity or membership")
        retained = {key: stamp for key, stamp in owned.items()
                    if view["workers"][key]["drain"]["state"] != "active"}
        checkpoint = {"identity": identity, "targets": targets, "owned": retained,
                      "acquisition": secrets.token_hex(16)}
        r5_pending_drains(checkpoint, identity, response)
        return checkpoint
    if "transfer" not in saved:
        return saved
    pending = saved["transfer"]
    outgoing, incoming = pending["outgoing"], pending["incoming"]
    owned = pending["baseline"]["drained"].copy()
    before = pending["before"].copy()
    memberships = [set(identity["production"]), set(identity["selected"])]
    if (saved["identity"] != identity or set(owned) not in memberships
            or owned.keys() != before.keys() or outgoing not in owned or incoming in owned
            or (set(owned) - {outgoing}) | {incoming} not in memberships):
        raise ValueError("invalid transfer identity or membership")
    phase = "abort"
    if incoming in r5_members(response["json"]):
        owned[incoming] = owned.pop(outgoing)
        before[incoming] = before.pop(outgoing)
        if not r5_ready(response["json"], owned, before, True):
            raise ValueError("replacement has no fresh readiness proof")
        phase = "commit"
    return {**saved, "owned": owned, "before": before, "phase": phase}


def r5_recover_ack(saved: dict, view: dict, state: dict) -> dict:
    """Recover one lost POST reply only from a matching gateway generation."""
    nonce = saved["acquisition"]
    if not isinstance(nonce, str) or not re.fullmatch("[0-9a-f]{32}", nonce):
        raise ValueError("invalid acquisition")
    remaining = [key for key in saved["targets"] if key not in saved["owned"]]
    if not remaining:
        return saved
    key = remaining[0]
    drain = view["workers"][key]["drain"]
    if drain.get("state") == "active":
        return saved
    proof = state.get("drain_proofs", {}).get(key, {})
    revision = state.get("drain_revisions", {}).get(key)
    stamp = state.get("drained", {}).get(key)
    if (not isinstance(revision, int) or isinstance(revision, bool) or revision <= 0
            or isinstance(proof.get("revision"), bool) or proof.get("revision") != revision
            or proof.get("digest") != hashlib.sha256(f"{nonce}:{key}".encode()).hexdigest()
            or drain.get("state") != "drained" or drain.get("since") != stamp
            or isinstance(stamp, bool) or not isinstance(stamp, (int, float))
            or not isfinite(stamp) or stamp <= 0):
        raise ValueError("missing gateway creation proof")
    return {**saved, "owned": {**saved["owned"], key: stamp}}


def r5_proof_failure(response: dict | None) -> str:
    """Safe readmission-proof summary. Health results are no_log because they carry the bearer token."""
    if not isinstance(response, dict):
        return "status=none"
    view = response.get("json")
    if not isinstance(view, dict):
        return f"status={response.get('status')}"
    workers = view.get("workers")
    parts: list[str] = []
    if isinstance(workers, dict):
        for name in sorted(workers):
            worker = workers[name]
            if not isinstance(worker, dict):
                parts.append(f"{name}:invalid")
                continue
            drain = worker.get("drain") if isinstance(worker.get("drain"), dict) else {}
            parts.append(
                f"{name}:status={worker.get('status')}:drain={drain.get('state')}:"
                f"since={drain.get('since')}:checked={worker.get('last_check_timestamp')}"
            )
    return (
        f"status={response.get('status')} ready={view.get('ready')} "
        f"can_route={view.get('can_route')} release_id={view.get('release_id')} "
        f"workers={','.join(parts)}"
    )


def r5_pending_drains(saved: dict, identity: dict, response: dict) -> list[str]:
    """Only resume acknowledged drains on the same live gateway."""
    view = response["json"]
    targets, owned = saved["targets"], saved["owned"]
    if (saved["identity"] != identity or not identity.get("release")
            or view.get("release_id") != identity["release"]
            or not targets or sorted(targets) != sorted(r5_members(view))
            or not isinstance(owned, dict) or not owned.keys() <= set(targets)
            or not r5_health_response(response, owned)):
        raise ValueError("changed acquisition identity")
    pending = []
    for worker in targets:
        drain = view["workers"][worker]["drain"]
        if worker in owned:
            stamp = owned[worker]
            if (isinstance(stamp, bool) or not isinstance(stamp, (int, float))
                    or not isfinite(stamp) or stamp <= 0 or drain.get("state") != "drained"
                    or isinstance(drain.get("since"), bool) or drain.get("since") != stamp):
                raise ValueError("changed drain ownership")
        elif drain.get("state") == "active":
            pending.append(worker)
        else:
            raise ValueError("unacknowledged drain")
    return pending


def r5_ordered_receipts(owned: dict, targets: list[str]) -> dict:
    return {"results": [{"json": {"since": owned[key]}} for key in targets]}


class FilterModule:
    def filters(self) -> dict:
        return {"r5_recover_ack": r5_recover_ack, "r5_pending_drains": r5_pending_drains, "r5_ordered_receipts": r5_ordered_receipts,
                "r5_resume_transfer": r5_resume_transfer,
                "r5_matches_receipt": r5_matches_receipt, "r5_members": r5_members, "r5_idle": r5_idle, "r5_ready": r5_ready,
                "r5_health_response": r5_health_response, "r5_proof_failure": r5_proof_failure}
