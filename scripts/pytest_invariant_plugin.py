"""Attach machine-readable behavioural invariant identity to pytest reports."""
import pytest

from scripts.invariant_evidence import InvariantViolation


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if call.when == "call" and call.excinfo and isinstance(call.excinfo.value, InvariantViolation):
        error = call.excinfo.value
        item.user_properties.extend([
            ("qualification.invariant_id", error.invariant_id),
            ("qualification.phase", call.when),
            ("qualification.nodeid", item.nodeid),
            ("qualification.exception", type(error).__module__ + "." + type(error).__qualname__),
        ])
        report.user_properties = list(item.user_properties)
