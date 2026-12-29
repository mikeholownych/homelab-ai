"""Use the repository invariant type when EW-01's mutation harness is present."""
try:
    from scripts.invariant_evidence import require
except ModuleNotFoundError as exc:
    if exc.name != "scripts.invariant_evidence":
        raise

    def require(condition, invariant_id):
        if not condition:
            raise AssertionError(invariant_id)
