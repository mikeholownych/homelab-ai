from __future__ import annotations

import io
import json
import sys
from pathlib import Path
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "evaluations/engx"))

import gateway_support_probe as probe  # noqa: E402


def run_probe(monkeypatch, tmp_path, feature: str, response: dict, model: str = "engineering/lead"):
    output = tmp_path / f"{feature}.json"
    argv = ["gateway_support_probe.py", "--base", "https://gateway.example:8443", "--ca", "ca.pem",
            "--feature", feature, "--run-id", "Probe1234", "--output", str(output)]
    if model:
        argv.extend(["--model", model])
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"qualification":"synthetic-test-token"}'))
    monkeypatch.setattr(probe, "send", lambda *args, **kwargs: response)
    result = probe.main()
    return result, json.loads(output.read_text(encoding="utf-8"))


def test_json_object_probe_checks_returned_json_shape_without_persisting_content(monkeypatch, tmp_path) -> None:
    response = {"status": 200, "request_id": "req1", "seconds": 0.1, "route": "worker=w1;fallback=false",
                "body": {"model": "engineering/lead", "choices": [{"index": 0,
                "message": {"content": '{"status":"ready","count":3}'}, "finish_reason": "stop"}]}}
    result, record = run_probe(monkeypatch, tmp_path, "json-object", response)
    assert result == 0 and record["passed"]
    assert record["result"]["json_shape_valid"]
    assert "ready" not in json.dumps(record)


def test_vision_probe_checks_synthetic_image_result_without_persisting_content(monkeypatch, tmp_path) -> None:
    captured = {}
    output = tmp_path / "vision.json"
    monkeypatch.setattr(sys, "argv", ["gateway_support_probe.py", "--base", "https://gateway.example:8443",
        "--ca", "ca.pem", "--feature", "vision", "--run-id", "VisionProbe1", "--model", "engineering/qwen4-loom",
        "--max-tokens", "128", "--output", str(output)])
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"qualification":"synthetic-test-token"}'))

    def send(_base, _ca, _token, body, _path, _traceparent):
        captured.update(body)
        return {"status": 200, "request_id": "req-vision", "seconds": 0.1,
                "route": "worker=ms-s1-hrx-loom-qwen4;fallback=false",
                "body": {"choices": [{"index": 0, "message": {"content": "RED"}, "finish_reason": "stop"}]}}

    monkeypatch.setattr(probe, "send", send)
    result = probe.main()
    record = json.loads(output.read_text(encoding="utf-8"))
    parts = captured["messages"][0]["content"]
    assert result == 0 and record["passed"]
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert record["result"]["semantic_image_result"] == "red"
    assert "RED" not in json.dumps(record)


def test_parallel_tools_probe_inspects_both_inert_calls_but_records_no_arguments(monkeypatch, tmp_path) -> None:
    calls = [{"id": "call-a", "type": "function", "function": {"name": "inert_alpha",
              "arguments": '{"label":"safe-alpha"}'}},
             {"id": "call-b", "type": "function", "function": {"name": "inert_beta",
              "arguments": '{"label":"safe-beta"}'}}]
    response = {"status": 200, "request_id": "req2", "seconds": 0.1,
                "body": {"choices": [{"index": 0, "message": {"tool_calls": calls},
                "finish_reason": "tool_calls"}]}}
    result, record = run_probe(monkeypatch, tmp_path, "parallel-tools", response)
    assert result == 0 and record["passed"]
    assert record["result"]["support_result"] == "parallel_calls"
    assert "safe-alpha" not in json.dumps(record)


@pytest.mark.parametrize("feature", ["stop", "options"])
def test_stop_probes_do_not_mention_the_stop_sentinel_in_their_prompt(monkeypatch, tmp_path, feature: str) -> None:
    captured = {}
    output = tmp_path / f"{feature}.json"
    monkeypatch.setattr(sys, "argv", ["gateway_support_probe.py", "--base", "https://gateway.example:8443",
        "--ca", "ca.pem", "--feature", feature, "--run-id", "Probe1234", "--model", "engineering/lead",
        "--output", str(output)])
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"qualification":"synthetic-test-token"}'))
    response = {"status": 200, "request_id": "req-stop", "seconds": 0.1,
                "route": "worker=w1;fallback=false",
                "body": {"choices": [{"index": 0, "message": {"content": "READY"},
                "finish_reason": "stop"}], "usage": {"prompt_tokens": 8, "completion_tokens": 1}}}
    def send(_base, _ca, _token, body, _path, _traceparent):
        captured.update(body)
        return response

    monkeypatch.setattr(probe, "send", send)
    result = probe.main()
    record = json.loads(output.read_text(encoding="utf-8"))
    prompt = captured["messages"][0]["content"]
    assert result == 0 and record["passed"]
    assert captured["stop"] == ["__AIHOST_STOP__"]
    assert prompt == "Reply with exactly READY."
    assert "__AIHOST_STOP__" not in prompt
    assert "READY" not in json.dumps(record)


def test_parallel_tool_capability_rejection_is_only_passed_when_pre_dispatch(monkeypatch, tmp_path) -> None:
    response = {"status": 422, "request_id": "req3", "seconds": 0.1,
                "body": {"error": {"code": "capability_unsupported", "execution_status": "not_dispatched",
                "retryable": False}}}
    result, record = run_probe(monkeypatch, tmp_path, "parallel-tools", response)
    assert result == 0 and record["passed"]
    assert record["result"]["support_result"] == "pre_dispatch_rejection"


def test_image_feature_is_passed_only_for_explicit_pre_dispatch_rejection(monkeypatch, tmp_path) -> None:
    response = {"status": 422, "request_id": "req4", "seconds": 0.1,
                "body": {"error": {"code": "capability_unsupported", "execution_status": "not_dispatched",
                "retryable": False}}}
    result, record = run_probe(monkeypatch, tmp_path, "image-reject", response)
    assert result == 0 and record["passed"]
    assert record["result"]["support_result"] == "pre_dispatch_rejection"


def test_default_route_probe_omits_model_and_records_route_identity(monkeypatch, tmp_path) -> None:
    response = {"status": 200, "request_id": "req5", "seconds": 0.1, "route": "worker=w1;fallback=false",
                "body": {"model": "engineering/lead", "choices": [{"index": 0,
                "message": {"content": "Synthetic completion."}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 3}}}
    result, record = run_probe(monkeypatch, tmp_path, "default-route", response, model="")
    assert result == 0 and record["passed"]
    assert record["model"] is None
    assert record["result"]["resolved_model"] == "engineering/lead"
    assert record["result"]["content_present"]
    assert record["result"]["choice_index_present"]
    assert "Synthetic completion" not in json.dumps(record)


def test_default_route_failure_records_safe_content_shape_and_missing_choice_index(monkeypatch, tmp_path) -> None:
    response = {"status": 200, "request_id": "req5-empty", "seconds": 0.1,
                "route": "worker=w1;fallback=false",
                "body": {"model": "engineering/interactive-rocm", "choices": [{
                    "message": {"content": ""}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 8, "completion_tokens": 0}}}
    result, record = run_probe(monkeypatch, tmp_path, "default-route", response, model="")
    assert result == 0 and not record["passed"]
    shape = record["result"]
    assert shape["content_present"] is False
    assert shape["content_type"] == "str"
    assert shape["content_chars"] == 0
    assert shape["content_sha256"] is None
    assert shape["choice_index_present"] is False


def test_sampling_option_probe_records_only_shape_hash_route_and_usage(monkeypatch, tmp_path) -> None:
    response = {"status": 200, "request_id": "req6", "seconds": 0.1, "route": "worker=w1;fallback=false",
                "body": {"choices": [{"index": 0, "message": {"content": "READY."},
                "finish_reason": "stop"}], "usage": {"prompt_tokens": 5, "completion_tokens": 1}}}
    result, record = run_probe(monkeypatch, tmp_path, "max-completion", response)
    assert result == 0 and record["passed"]
    assert record["result"]["semantic_shape_valid"]
    assert record["result"]["route"] == "worker=w1;fallback=false"
    assert record["result"]["content_chars"] == 6
    assert "READY" not in json.dumps(record)


def test_failed_probe_records_sanitized_dispatch_certainty_only(monkeypatch, tmp_path) -> None:
    response = {"status": 503, "request_id": "req-pool", "seconds": 0.1,
                "route": "rule=alias:qwen4;pool=loom;worker=-;fallback=false",
                "body": {"error": {"message": "private backend detail", "code": "pool_unavailable",
                                    "execution_status": "not_dispatched", "retryable": False}}}
    result, record = run_probe(monkeypatch, tmp_path, "reasoning-none", response)
    assert result == 0 and not record["passed"]
    assert record["result"]["error_code"] == "pool_unavailable"
    assert record["result"]["execution_status"] == "not_dispatched"
    assert record["result"]["retryable"] is False
    assert "private backend detail" not in json.dumps(record)
