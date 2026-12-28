"""Explicit behavioural evidence for mutation attribution."""


class InvariantViolation(AssertionError):
    """An invariant failed at a designated behavioural assertion."""


def require(condition: bool, invariant_id: str) -> None:
    if not condition:
        raise InvariantViolation(invariant_id)
