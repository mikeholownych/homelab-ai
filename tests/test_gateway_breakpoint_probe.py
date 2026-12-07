from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "evaluations/engx"))

import gateway_breakpoint_probe as probe  # noqa: E402


def test_breakpoint_probe_supports_the_documented_bounded_levels() -> None:
    assert probe.BREAKPOINT_LEVELS == (1, 2, 4, 8, 16, 32, 64)


def test_breakpoint_grading_requires_expected_worker_and_complete_stream() -> None:
    row = {
        "status": 200,
        "route": "rule=alias:test;pool=lead;worker=worker-a;fallback=false",
        "choice_indices": [0],
        "content_chars": 5,
        "done_count": 1,
        "finish_reason": "stop",
    }
    assert probe.grade_response(dict(row), "worker-a")["passed"]
    wrong_worker = probe.grade_response(dict(row), "worker-b")
    assert not wrong_worker["route_valid"] and not wrong_worker["passed"]
    missing_done = probe.grade_response({**row, "done_count": 0}, "worker-a")
    assert not missing_done["response_valid"] and not missing_done["passed"]
    fallback = probe.grade_response({**row, "route": row["route"].replace("false", "true")}, "worker-a")
    assert not fallback["route_valid"] and not fallback["passed"]


def test_stream_request_records_route_and_request_ids_without_response_text(monkeypatch) -> None:
    import io
    import json
    import gateway_load

    class Response(io.BytesIO):
        status = 200
        headers = {
            "X-Request-ID": "req-response",
            "X-AIHost-Route": "rule=alias:test;pool=lead;worker=worker-a;fallback=false",
        }
        def __enter__(self): return self
        def __exit__(self, *args): return False

    chunks = [
        {"choices": [{"index": 0, "delta": {"content": "private synthetic output"}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]
    payload = b"".join(b"data: " + json.dumps(chunk).encode() + b"\n\n" for chunk in chunks) + b"data: [DONE]\n\n"
    sent = {}

    class Gateway:
        base, model, headers, context, timeout = "https://gateway.invalid", "model", {"Authorization": "Bearer test"}, None, 2

    def capture_urlopen(request, **kwargs):
        sent.update(request.header_items())
        return Response(payload)

    monkeypatch.setattr(gateway_load.urllib.request, "urlopen", capture_urlopen)
    row = gateway_load.stream_request(Gateway(), "synthetic", max_tokens=16, request_id="req-requested")
    assert row["requested_request_id"] == "req-requested"
    assert row["response_request_id"] == "req-response"
    assert row["route"].endswith("worker=worker-a;fallback=false")
    assert row["choice_indices"] == [0] and row["done_count"] == 1
    assert row["content_chars"] == len("private synthetic output")
    assert row["finish_reason"] == "stop"
    assert "private synthetic output" not in repr(row)
    assert sent["X-request-id"] == "req-requested"
    assert Gateway.headers == {"Authorization": "Bearer test"}
