"""Executable contract predicates for offline specification qualification.

These functions do not implement a provider or grant execution authority.
"""


def lease_current(now, expires_at, supplied_epoch, current_epoch):
    return now < expires_at and supplied_epoch == current_epoch


def idempotency_result(previous_digest, incoming_digest):
    if previous_digest is None:
        return "new"
    return "cached" if previous_digest == incoming_digest else "conflict"


def cancellation_result(state, cancel_won):
    if state in {"completed", "failed", "cancelled"}:
        return state
    return "cancelled" if cancel_won else "effects_unknown"


def retry_after_missing_history():
    return "effects_unknown"
