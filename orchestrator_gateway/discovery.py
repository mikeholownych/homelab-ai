"""Public Nexus provider discovery for the ASGI gateway."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from orchestrator_runtime import OrchestratorRuntime

DISCOVERY_PATH = "/.well-known/nexus-provider.json"


class AuthConfig(BaseModel):
    required: bool = True
    type: Literal["bearer", "none"] = "bearer"
    env_hint: str = "HOMELAB_AI_API_KEY"


class Capabilities(BaseModel):
    streaming: bool = True
    tool_calling: bool = True
    reasoning_effort: bool = True


class ModelProfile(BaseModel):
    model: str
    context_window: int
    max_output_tokens: int


class DurabilityHints(BaseModel):
    first_token_timeout_ms: int
    stream_idle_timeout_ms: int
    supports_idempotency_key: bool = True


class NexusProviderManifest(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    provider_id: Literal["homelab-ai-gateway"] = "homelab-ai-gateway"
    display_name: str = "Homelab AI Orchestrator"
    base_url: str
    auth: AuthConfig
    capabilities: Capabilities
    profiles: dict[str, ModelProfile]
    durability_hints: DurabilityHints


def discovery_router(
    runtime: OrchestratorRuntime, idempotency_active: Callable[[], bool]
) -> APIRouter:
    router = APIRouter()

    @router.api_route(
        DISCOVERY_PATH, methods=["GET", "HEAD"], response_model=NexusProviderManifest
    )
    async def manifest(request: Request) -> NexusProviderManifest | Response:
        configured_url = os.environ.get("ORCHESTRATOR_PUBLIC_URL")
        base_url = (configured_url or str(request.base_url)).rstrip("/")
        views = {view["id"]: view for view in runtime.alias_view()}
        profiles = {}
        for name, model, context, output in (
            ("default", "engineering/auto", 65536, 8192),
            ("fast", "engineering/fast", 32768, 4096),
        ):
            view = views.get(model, {})
            profiles[name] = ModelProfile(
                model=model,
                context_window=view.get("context_length") or context,
                max_output_tokens=view.get("max_completion_tokens") or output,
            )
        result = NexusProviderManifest(
            base_url=base_url,
            auth=AuthConfig(),
            capabilities=Capabilities(),
            profiles=profiles,
            durability_hints=DurabilityHints(
                supports_idempotency_key=bool(idempotency_active()),
                first_token_timeout_ms=int(
                    os.environ.get("ORCHESTRATOR_FIRST_TOKEN_TIMEOUT_MS", "45000")
                ),
                stream_idle_timeout_ms=int(
                    os.environ.get("ORCHESTRATOR_STREAM_IDLE_TIMEOUT_MS", "15000")
                ),
            ),
        )
        if request.method == "HEAD":
            body = result.model_dump_json().encode()
            return Response(
                headers={"Content-Length": str(len(body))},
                media_type="application/json",
            )
        return result

    return router
