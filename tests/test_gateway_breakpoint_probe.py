from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "evaluations/engx"))

import gateway_breakpoint_probe as probe  # noqa: E402


def test_breakpoint_probe_supports_the_documented_bounded_levels() -> None:
    assert probe.BREAKPOINT_LEVELS == (1, 2, 4, 8, 16, 32, 36, 37, 64, 96)
    assert set(probe.WORKLOAD_PROMPTS) == {"short", "long-output"}


def test_ms1_breakpoint_route_uses_the_locked_loom_model_profile() -> None:
    import yaml

    play = yaml.safe_load((REPO_ROOT / "playbooks/gateway_breakpoint_probe.yml").read_text())[0]
    host = yaml.safe_load((REPO_ROOT / "inventory/production/host_vars/ai-ms-s1-max-01.yml").read_text())
    worker = next(item for item in host["orchestrator_gateway_workers"]
                  if item["worker_id"] == "ms-s1-hrx-loom-qwen4")
    assert play["vars"]["gateway_breakpoint_models"]["ai-ms-s1-max-01"] == "engineering/qwen4-loom"
    assert play["vars"]["gateway_breakpoint_expected_workers"]["ai-ms-s1-max-01"] == worker["worker_id"]
    assert worker["context_limit"] == 131072
    assert worker["max_concurrency"] == 8
    assert worker["resource_envelope"]["http_connection_limit"] == 64
    assert worker["resource_envelope"]["initial_rows"] == 4


def test_breakpoint_recovery_maps_current_models_and_active_worker_counts() -> None:
    import yaml

    recovery = yaml.safe_load((REPO_ROOT / "playbooks/gateway_breakpoint_recovery.yml").read_text())[0]
    recovery_vars = recovery["vars"]
    breakpoint = yaml.safe_load((REPO_ROOT / "playbooks/gateway_breakpoint_probe.yml").read_text())[0]["vars"]
    assert recovery_vars["gateway_breakpoint_recovery_levels"] == list(probe.BREAKPOINT_LEVELS)
    for host in ("ai-5820-01", "ai-ms-s1-max-01"):
        inventory = yaml.safe_load((REPO_ROOT / f"inventory/production/host_vars/{host}.yml").read_text())
        active_workers = [w for w in inventory["orchestrator_gateway_workers"]
                          if w.get("state", "active") != "stopped" and w.get("enabled", True)]
        assert recovery_vars["gateway_breakpoint_worker_counts"][host] == len(active_workers)
        assert recovery_vars["gateway_breakpoint_models"][host] == breakpoint["gateway_breakpoint_models"][host]


def test_breakpoint_recovery_smoke_has_a_bounded_nontruncating_cap_and_precise_gates() -> None:
    import yaml

    recovery = yaml.safe_load((REPO_ROOT / "playbooks/gateway_breakpoint_recovery.yml").read_text())[0]
    assert recovery["vars"]["gateway_breakpoint_recovery_smoke_max_tokens"] == 128
    smoke = next(task for task in recovery["tasks"]
                 if task.get("name") == "Send a low-rate known-good smoke after recovery")
    argv = smoke["ansible.builtin.command"]["argv"]
    max_tokens_index = argv.index("--max-tokens")
    assert argv[max_tokens_index + 1] == "{{ gateway_breakpoint_recovery_smoke_max_tokens | string }}"
    names = [task.get("name") for task in recovery["tasks"]]
    assert "Require three stable ready and idle samples before continuing" in names
    assert "Require the bounded post-recovery synthetic smoke to pass" in names
    assert "Require the verified release and idle post-smoke state before continuing" in names


def test_breakpoint_probe_passes_through_the_requested_token_cap(monkeypatch, tmp_path, capsys) -> None:
    import io
    import json

    captured = {}
    class FakeGateway:
        def __init__(self, *args):
            pass

    def fake_stream(_gateway, prompt, max_tokens, request_id, messages=None):
        captured["max_tokens"] = max_tokens
        captured["timeout"] = _gateway.timeout
        captured["prompt"] = prompt
        captured["request_id"] = request_id
        return {"status": 200, "route": "rule=alias:test;pool=loom;worker=worker-a;fallback=false",
                "choice_indices": [0], "content_chars": 5, "done_count": 1,
                "finish_reason": "stop", "failure_class": None}

    monkeypatch.setattr(probe, "Gateway", FakeGateway)
    monkeypatch.setattr(probe, "stream_request", fake_stream)
    monkeypatch.setattr("sys.stdin", io.StringIO('{"qualification":"redacted-fixture"}'))
    output = tmp_path / "probe.json"
    monkeypatch.setattr("sys.argv", [
        "gateway_breakpoint_probe.py", "--base", "https://gateway.invalid", "--model", "engineering/qwen4-loom",
        "--expected-worker", "worker-a", "--ca", "unused.pem", "--run-id", "testRun123", "--level", "1",
        "--max-tokens", "128", "--output", str(output),
    ])
    assert probe.main() == 0
    assert captured["max_tokens"] == 128
    assert captured["timeout"] == 100
    record = json.loads(output.read_text())
    assert record["max_tokens"] == 128
    assert "redacted-fixture" not in output.read_text()


def test_long_output_workload_requires_minimum_tokens_to_count_as_a_pass() -> None:
    row = {
        "status": 200,
        "route": "rule=alias:test;pool=loom;worker=worker-a;fallback=false",
        "choice_indices": [0],
        "content_chars": 250,
        "done_count": 1,
        "finish_reason": "length",
        "completion_tokens": 63,
    }
    assert not probe.grade_response(dict(row), "worker-a", min_completion_tokens=64)["passed"]
    row["completion_tokens"] = 64
    assert probe.grade_response(dict(row), "worker-a", min_completion_tokens=64)["passed"]


def test_long_output_probe_does_not_append_short_answer_instruction(monkeypatch, tmp_path, capsys) -> None:
    import io
    import json

    captured = {}

    class FakeGateway:
        def __init__(self, *args):
            pass

    def fake_stream(_gateway, prompt, max_tokens, request_id, messages=None):
        captured.update(prompt=prompt, messages=messages, max_tokens=max_tokens)
        return {"status": 200, "route": "rule=alias:test;pool=loom;worker=worker-a;fallback=false",
                "choice_indices": [0], "content_chars": 250, "done_count": 1,
                "finish_reason": "length", "completion_tokens": 64}

    monkeypatch.setattr(probe, "Gateway", FakeGateway)
    monkeypatch.setattr(probe, "stream_request", fake_stream)
    monkeypatch.setattr("sys.stdin", io.StringIO('{"qualification":"redacted-fixture"}'))
    output = tmp_path / "long-output.json"
    monkeypatch.setattr("sys.argv", [
        "gateway_breakpoint_probe.py", "--base", "https://gateway.invalid", "--model", "engineering/qwen4-loom",
        "--expected-worker", "worker-a", "--ca", "unused.pem", "--run-id", "testRun124", "--level", "1",
        "--workload", "long-output", "--max-tokens", "128", "--output", str(output),
    ])

    assert probe.main() == 0
    assert captured["messages"] == [{"role": "user", "content": probe.WORKLOAD_PROMPTS["long-output"]}]
    assert "one short sentence" not in captured["messages"][0]["content"]
    record = json.loads(output.read_text())
    assert record["workload"] == "long-output"
    assert record["minimum_completion_tokens"] == 64
    assert record["limitations"][0] == "one synthetic long-output prompt batch"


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
