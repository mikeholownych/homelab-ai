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


def attempt_transition(state, bound_identity, supplied_identity, action):
    """Reference ordering for one durably bound admission attempt."""
    if supplied_identity != bound_identity:
        return "rejected"
    if state in {"completed", "failed", "cancelled"}:
        return state
    if action == "cancel":
        return "cancelled"
    if action == "admit" and state == "pending":
        return "admitted"
    return "effects_unknown"
