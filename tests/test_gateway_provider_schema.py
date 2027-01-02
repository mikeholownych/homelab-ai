from __future__ import annotations

import json
from pathlib import Path

import jsonschema

from orchestrator_gateway import create_asgi_gateway
from orchestrator_runtime import CapabilityRegistry, EvidenceStore, InMemoryAdapter, OrchestratorRuntime
from tests.test_orchestrator_runtime import worker

ROOT = Path(__file__).resolve().parents[1]


def test_openapi_json_and_embedded_request_schemas_are_valid():
    spec = json.loads((ROOT / "schemas/gateway-provider.openapi.json").read_text())
    assert spec["openapi"] == "3.1.0"
    assert spec["info"]["version"] == "2026-12-06.v1"
    assert "not a formal IETF or ISO standard" in spec["info"]["description"]
    schemas = spec["components"]["schemas"]
    for name in ("Message", "ChatCompletionResponse"):
        jsonschema.Draft202012Validator.check_schema(schemas[name])
    request_schema = dict(schemas["ChatCompletionRequest"])
    request_schema["properties"] = dict(request_schema["properties"])
    request_schema["properties"]["messages"] = {"type": "array", "minItems": 1, "items": schemas["Message"]}
    jsonschema.Draft202012Validator.check_schema(request_schema)
    validator = jsonschema.Draft202012Validator(request_schema)
    valid = {"messages": [{"role": "user", "content": "hello"}], "n": 1, "cache": False}
    invalid = {"messages": [{"role": "user", "content": "hello"}], "n": 2}
    assert validator.is_valid(valid)
    assert validator.is_valid({**valid, "stream": True, "stream_options": {"include_usage": True}})
    assert not validator.is_valid({**valid, "stream": True, "stream_options": {"include_usage": False}})
    assert not validator.is_valid(invalid)
    assert not validator.is_valid({**valid, "logprobs": True})


def test_openapi_method_paths_match_asgi_route_declarations(tmp_path):
    runtime = OrchestratorRuntime(CapabilityRegistry([worker("schema-worker")]),
                                  {"schema-worker": InMemoryAdapter("ok")}, EvidenceStore(tmp_path / "evidence.jsonl"))
    app = create_asgi_gateway(runtime, "schema-test")
    spec = json.loads((ROOT / "schemas/gateway-provider.openapi.json").read_text())
    implementation = {}
    for route in app.routes:
        path = getattr(route, "path", None)
        methods = {method.lower() for method in (getattr(route, "methods", ()) or ())} - {"head", "options"}
        if path and methods:
            implementation[path] = methods
    documented = {path: set(item) for path, item in spec["paths"].items()}
    assert documented == implementation
    discovery = spec["paths"]["/.well-known/nexus-provider.json"]["get"]
    assert discovery["security"] == []
    assert spec["security"] == [{"BearerAuth": []}]


def test_compaction_and_alert_contracts():
    spec = json.loads((ROOT / "schemas/gateway-provider.openapi.json").read_text())
    paths = spec["paths"]
    ids = [operation["operationId"] for item in paths.values() for operation in item.values()]
    assert len(ids) == len(set(ids))
    for path, valid, invalid in [
        ("/v1/responses/compact",
         [{"model": "m", "input": [{"role": "user", "content": word} for word in ("one", "two")]}],
         [{"input": []}, {"model": "m", "input": "one"}, {"model": "m", "input": [{}, {}], "stream": True}]),
        *[(path, [[], {"alerts": []}], [{}, {"alerts": None}, [{}] * 257, {"alerts": [{}] * 257}])
          for path in ("/aiops/webhook", "/aiops/webhook/api/v2/alerts")],
    ]:
        body = paths[path]["post"]["requestBody"]
        assert body["required"]
        schema = body["content"]["application/json"]["schema"]
        validator = jsonschema.Draft202012Validator(dict(schema, components=spec["components"]))
        assert all(validator.is_valid(value) for value in valid)
        assert not any(validator.is_valid(value) for value in invalid)
