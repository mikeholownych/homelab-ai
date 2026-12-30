"""Executable contract predicates for offline specification qualification.

These functions do not implement a provider or grant execution authority.
"""


def lease_current(now, expires_at, supplied_epoch, current_epoch, consumed=False):
    return now < expires_at and supplied_epoch == current_epoch and not consumed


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


def event_chain_current(event, expected_sequence, previous_digest):
    """Check sequence and predecessor before accepting an event."""
    if event["sequence"] != expected_sequence:
        return False
    if expected_sequence == 0:
        return "previous_digest" not in event
    return event.get("previous_digest") == previous_digest


def artifact_current(actual_session, expected_session, actual_job, expected_job, data, size, digest_hex):
    import hashlib
    return (actual_session == expected_session and actual_job == expected_job
            and len(data) == size and hashlib.sha256(data).hexdigest() == digest_hex)
