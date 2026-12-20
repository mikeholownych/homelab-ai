"""Contract tests for the Loom 2D capacity-surface qualification runner."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import httpx
import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evaluations" / "cais"))

import qualify_loom_surface as runner  # noqa: E402

SCHEMA_PATH = ROOT / "schemas/loom-capacity-surface.schema.json"
MODEL_ID = "Qwen/Qwen4-35B-A3B"
ARTIFACT_DIGEST = "sha256:" + "e" * 64
RELEASE_DIGEST = "a" * 64


def profile_document(**overrides):
    document = {
        "worker_id": "ms-s1-hrx-loom-qwen4",
        "model_id": MODEL_ID,
        "artifact_digest": ARTIFACT_DIGEST,
        "runtime_image_digest": "sha256:" + "d" * 64,
        "engine": "hrx_loom",
        "topology": "hrx-loom",
        "hardware_class": "amd-ryzen-ai-max-plus-395-radeon-8060s",
        "reasoning_budget": 4096,
        "reasoning": {"mode": "on", "budget": 4096, "answer_allowance": 8192},
    }
    document.update(overrides)
    return document


def models_payload(artifact_digest=ARTIFACT_DIGEST):
    return {
        "object": "list",
        "data": [
            {
                "id": "engineering/qwen4-loom",
                "serving": [
                    {
                        "worker_id": "ms-s1-hrx-loom-qwen4",
                        "pool": "loom",
                        "role": "production",
                        "model_id": MODEL_ID,
                        "artifact_digest": artifact_digest,
                        "quantization": "Q4_K_M",
                        "engine": "hrx_loom",
                    }
                ],
            }
        ],
    }


def health_payload():
    return {
        "status": "healthy",
        "ready": True,
        "release_id": "ms-s1-gateway-sha256-" + "1" * 64,
        "release_manifest_digest": RELEASE_DIGEST,
        "workers": {
            "ms-s1-hrx-loom-qwen4": {
                "healthy": True,
                "model_id": MODEL_ID,
                "artifact_digest": ARTIFACT_DIGEST,
            }
        },
    }


def sse_response(content='{"status":"ok","summary":"ok"}', completion_tokens=2):
    midpoint = max(1, len(content) // 2)
    events = [
        {"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]},
        {"choices": [{"index": 0, "delta": {"content": content[:midpoint]}}]},
        {"choices": [{"index": 0, "delta": {"content": content[midpoint:]}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {
            "choices": [],
            "usage": {"prompt_tokens": 128, "completion_tokens": completion_tokens},
        },
    ]
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=body.encode("utf-8"),
    )


def install_transport(monkeypatch, *, serving_artifact=ARTIFACT_DIGEST, fail_cell=None):
    calls: list[dict] = []
    prompt_pattern = re.compile(r"context_tokens=(\d+) concurrency=(\d+)")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/models":
            calls.append({"method": request.method, "path": path})
            return httpx.Response(200, json=models_payload(serving_artifact))
        if path == "/health":
            calls.append({"method": request.method, "path": path})
            assert request.url.params.get("strict") == "true"
            return httpx.Response(200, json=health_payload())
        if path == "/v1/chat/completions":
            body = json.loads(request.content.decode("utf-8"))
            prompt = body["messages"][0]["content"]
            match = prompt_pattern.search(prompt)
            context = int(match.group(1)) if match else None
            concurrency = int(match.group(2)) if match else None
            calls.append({
                "method": request.method,
                "path": path,
                "context_tokens": context,
                "concurrency": concurrency,
                "reasoning_effort": body.get("reasoning_effort"),
                "max_tokens": body.get("max_tokens"),
            })
            if fail_cell and (context, concurrency) == fail_cell:
                return httpx.Response(503, json={"error": {"message": "capacity exhausted"}})
            return sse_response()
        return httpx.Response(404, json={"error": "not found"})

    def build_client(base, timeout=runner.DEFAULT_REQUEST_TIMEOUT):
        return httpx.Client(
            base_url="https://test.invalid",
            transport=httpx.MockTransport(handler),
            timeout=timeout,
        )

    monkeypatch.setattr(runner, "_build_client", build_client)
    return calls


def write_inputs(tmp_path: Path, **profile_overrides):
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps(profile_document(**profile_overrides)))
    token = tmp_path / "token"
    token.write_text("test-token")
    return profile, token


def validate_surface(path: Path) -> dict:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    artifact = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(artifact)
    return artifact


def test_synthetic_probe_disables_reasoning_budget_truncation(tmp_path, monkeypatch):
    calls = install_transport(monkeypatch)
    profile, token = write_inputs(tmp_path)
    out = tmp_path / "surface.json"
    assert runner.main([
        "run",
        "--base", "https://test.invalid",
        "--token-file", str(token),
        "--profile", str(profile),
        "--out", str(out),
        "--grid-json", '{"4096":[1]}',
    ]) == 0
    chat = [call for call in calls if call["path"] == "/v1/chat/completions"]
    assert len(chat) == 1
    assert chat[0]["reasoning_effort"] == "none"
    assert chat[0]["max_tokens"] == runner.DEFAULT_MAX_TOKENS


def test_metrics_parser_supports_node_exporter_drm_and_hwmon_gauges():
    text = "\n".join([
        'node_drm_memory_gtt_used_bytes{card="card0"} 20311793664',
        'node_hwmon_temp_celsius{chip="amdgpu",sensor="edge"} 48.5',
        'node_hwmon_temp_celsius{chip="k10temp",sensor="Tctl"} 41.0',
        'aihost_gpu_temperature_limit_celsius{gpu="0",sensor="edge"} 100',
        'aihost_gpu_vram_used_bytes{gpu="0",bdf="0000:bd:00.0"} 20311793664',
    ])
    parsed = runner.parse_prometheus_metrics(text)
    assert parsed["gtt_bytes"] == 20311793664
    assert parsed["thermal_c"] == 48.5


def test_sysfs_sampler_parser_reads_gtt_bytes_and_millidegree_temps():
    parsed = runner.parse_sysfs_sampler_output(
        "gtt 20311793664\ntemp 48500\ntemp 41000\n"
    )
    assert parsed == {"gtt_bytes": 20311793664, "thermal_c": 48.5}


def test_fetch_metrics_snapshot_falls_back_to_sysfs_sampler(monkeypatch):
    client = httpx.Client(base_url="https://test.invalid", transport=httpx.MockTransport(
        lambda request: httpx.Response(404)))
    snapshot = runner.fetch_metrics_snapshot(
        client,
        {"Authorization": "Bearer test"},
        None,
        sysfs_sampler=lambda: {"gtt_bytes": 12345, "thermal_c": 44.5},
    )
    assert snapshot == {"gtt_bytes": 12345, "thermal_c": 44.5}


def test_fail_closed_on_artifact_digest_mismatch(tmp_path, monkeypatch):
    calls = install_transport(
        monkeypatch, serving_artifact="sha256:" + "0" * 64
    )
    profile, token = write_inputs(tmp_path)
    out = tmp_path / "surface.json"
    with pytest.raises(SystemExit) as excinfo:
        runner.main([
            "run",
            "--base", "https://test.invalid",
            "--token-file", str(token),
            "--model", "engineering/qwen4-loom",
            "--profile", str(profile),
            "--out", str(out),
            "--grid-json", '{"4096":[1]}',
        ])
    assert "identity mismatch" in str(excinfo.value)
    assert not out.exists()
    assert all(call["path"] != "/v1/chat/completions" for call in calls)


def test_fail_fast_pruning_marks_higher_concurrencies_without_requests(tmp_path, monkeypatch):
    calls = install_transport(monkeypatch, fail_cell=(16384, 8))
    profile, token = write_inputs(tmp_path)
    out = tmp_path / "surface.json"
    grid = {"4096": [1, 2], "16384": [1, 2, 4, 8, 16, 32], "32768": [1]}
    assert runner.main([
        "run",
        "--base", "https://test.invalid",
        "--token-file", str(token),
        "--profile", str(profile),
        "--out", str(out),
        "--grid-json", json.dumps(grid),
    ]) == 0
    artifact = validate_surface(out)
    cells = {(cell["context_tokens"], cell["concurrency"]): cell for cell in artifact["cells"]}
    assert cells[(16384, 8)]["status"] == "UNSUPPORTED_PRUNED"
    for concurrency in (16, 32):
        cell = cells[(16384, concurrency)]
        assert cell["status"] == "UNSUPPORTED_PRUNED"
        assert cell["skipped"] is True
        assert cell["requests"] == 0
        assert cell["pruned_by"] == {"context_tokens": 16384, "concurrency": 8}
    chat_calls = [call for call in calls if call["path"] == "/v1/chat/completions"]
    assert not any(
        call["context_tokens"] == 16384 and call["concurrency"] in {16, 32}
        for call in chat_calls
    )
    assert any(
        call["context_tokens"] == 32768 and call["concurrency"] == 1
        for call in chat_calls
    )
    assert artifact["qualified_envelope"]["16384"]["max_qualified_concurrency"] == 4


def test_offline_rescore_is_deterministic_and_schema_conformant(tmp_path, monkeypatch):
    install_transport(monkeypatch)
    profile, token = write_inputs(tmp_path)
    raw = tmp_path / "raw-surface.json"
    assert runner.main([
        "run",
        "--base", "https://test.invalid",
        "--token-file", str(token),
        "--profile", str(profile),
        "--out", str(raw),
        "--grid-json", '{"4096":[1,2]}',
    ]) == 0
    raw_artifact = validate_surface(raw)
    measured = runner._parse_iso(raw_artifact["measured_at"])
    recommended = runner._parse_iso(raw_artifact["recommended_valid_until"])
    assert (recommended - measured).days == 60

    def no_network(*_args, **_kwargs):
        raise AssertionError("rescore must not perform network access")

    monkeypatch.setattr(runner, "_build_client", no_network)
    first = tmp_path / "rescore-1.json"
    second = tmp_path / "rescore-2.json"
    assert runner.main(["rescore", str(raw), "--out", str(first)]) == 0
    assert runner.main(["rescore", str(raw), "--out", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()
    validate_surface(first)

    tampered = json.loads(raw.read_text(encoding="utf-8"))
    tampered["cells"][0]["schema_validity"] = 0.5
    tampered_path = tmp_path / "tampered.json"
    tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
    rescored_path = tmp_path / "tampered-rescored.json"
    assert runner.main(["rescore", str(tampered_path), "--out", str(rescored_path)]) == 0
    rescored = validate_surface(rescored_path)
    assert all(cell["status"] == "UNSUPPORTED_PRUNED" for cell in rescored["cells"])
    assert rescored["qualified_envelope"]["4096"]["max_qualified_concurrency"] == 0
