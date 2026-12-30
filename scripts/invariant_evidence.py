"""Explicit behavioural evidence for mutation attribution."""


class InvariantViolation(AssertionError):
    """An invariant failed at a designated behavioural assertion."""

    def __init__(self, invariant_id: str):
        import re
        if not re.fullmatch(r"[A-Z][A-Z0-9_]+", invariant_id):
            raise ValueError("Invalid invariant identifier")
        self.invariant_id = invariant_id
        super().__init__(invariant_id)


def require(condition: bool, invariant_id: str) -> None:
    if not condition:
        raise InvariantViolation(invariant_id)
