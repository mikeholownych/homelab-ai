"""Discovery is public while gateway operations remain authenticated."""

from fastapi.testclient import TestClient

from orchestrator_gateway import create_asgi_gateway
from tests.test_gateway_auth_hardening import build_runtime


def test_discovery_manifest_and_auth(tmp_path, monkeypatch):
    runtime = build_runtime(tmp_path)
    monkeypatch.setattr(
        runtime,
        "alias_view",
        lambda: [
            {
                "id": "engineering/auto",
                "context_length": 98304,
                "max_completion_tokens": 12000,
            },
            {
                "id": "engineering/fast",
                "context_length": 24576,
                "max_completion_tokens": 3072,
            },
        ],
    )
    monkeypatch.setenv("ORCHESTRATOR_PUBLIC_URL", "https://gateway.example:8443/")
    monkeypatch.setenv("ORCHESTRATOR_FIRST_TOKEN_TIMEOUT_MS", "51000")
    monkeypatch.setenv("ORCHESTRATOR_STREAM_IDLE_TIMEOUT_MS", "17000")
    with TestClient(
        create_asgi_gateway(runtime, "test-key", require_monitoring_auth=True)
    ) as client:
        response = client.get("/.well-known/nexus-provider.json")
        assert response.status_code == 200
        manifest = response.json()
        assert manifest["schema_version"] == "1.0"
        assert manifest["provider_id"] == "homelab-ai-gateway"
        assert manifest["display_name"] == "Homelab AI Orchestrator"
        assert manifest["base_url"] == "https://gateway.example:8443"
        assert manifest["auth"] == {
            "required": True,
            "type": "bearer",
            "env_hint": "HOMELAB_AI_API_KEY",
        }
        assert all(manifest["capabilities"].values())
        assert manifest["profiles"] == {
            "default": {
                "model": "engineering/auto",
                "context_window": 98304,
                "max_output_tokens": 12000,
            },
            "fast": {
                "model": "engineering/fast",
                "context_window": 24576,
                "max_output_tokens": 3072,
            },
        }
        assert manifest["durability_hints"] == {
            "first_token_timeout_ms": 51000,
            "stream_idle_timeout_ms": 17000,
            "supports_idempotency_key": True,
        }
        head = client.head("/.well-known/nexus-provider.json")
        assert head.status_code == 200
        assert not head.content
        assert head.headers["content-type"] == "application/json"
        for path in ("/v1/models", "/v1/admin/status", "/admin/workers", "/metrics"):
            assert client.get(path).status_code in (401, 403)
            assert client.get(
                path, headers={"Authorization": "Bearer invalid"}
            ).status_code in (401, 403)
        assert client.post("/.well-known/nexus-provider.json").status_code == 405


def test_discovery_fallback_and_request_url(tmp_path, monkeypatch):
    monkeypatch.delenv("ORCHESTRATOR_PUBLIC_URL", raising=False)
    monkeypatch.delenv("ORCHESTRATOR_FIRST_TOKEN_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("ORCHESTRATOR_STREAM_IDLE_TIMEOUT_MS", raising=False)
    runtime = build_runtime(tmp_path)
    monkeypatch.setattr(runtime, "alias_view", list)
    with TestClient(
        create_asgi_gateway(runtime, "test-key"), base_url="https://gateway.example"
    ) as client:
        manifest = client.get("/.well-known/nexus-provider.json").json()
    assert manifest["base_url"] == "https://gateway.example"
    assert manifest["profiles"]["default"]["context_window"] == 65536
    assert manifest["profiles"]["fast"]["max_output_tokens"] == 4096
    assert manifest["durability_hints"]["first_token_timeout_ms"] == 45000


def test_discovery_uses_registered_alias_limits(tmp_path):
    from orchestrator_runtime.routing import Router, RouteRule

    runtime = build_runtime(tmp_path)
    runtime.router = Router(
        [RouteRule(rule_id="default", pool="lead")],
        aliases={"engineering/fast": "lead"},
    )
    with TestClient(create_asgi_gateway(runtime, "test-key")) as client:
        manifest = client.get("/.well-known/nexus-provider.json").json()
    view = next(
        item for item in runtime.alias_view() if item["id"] == "engineering/fast"
    )
    assert manifest["profiles"]["fast"]["context_window"] == (
        view["context_length"] or 32768
    )
    assert manifest["profiles"]["fast"]["max_output_tokens"] == (
        view["max_completion_tokens"] or 4096
    )
