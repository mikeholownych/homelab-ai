"""Fail closed on incomplete R5 telemetry, including boolean or string counts."""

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


class FilterModule:
    def filters(self) -> dict:
        return {"r5_matches_receipt": r5_matches_receipt, "r5_members": r5_members, "r5_idle": r5_idle, "r5_ready": r5_ready,
                "r5_health_response": r5_health_response}
