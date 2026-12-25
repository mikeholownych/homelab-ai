"""Engine adapters: what a worker really is, what it can hold, and exactly how many tokens a request costs.

The gateway owns admission and sizing, so it needs the worker's *observed* identity and limits rather than the
numbers someone typed into the inventory. Every call here is read-only and bounded (it never generates): llama.cpp
answers `/props`, `/apply-template` and `/tokenize`; vLLM answers `/v1/models`, `/version` and `/tokenize`.
A failed observation is reported as None (unknown), never as a fabricated value; callers fail closed on unknown.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

ATTESTATIONS = Path("/var/lib/aihost-attestations")


def effective_expiry(worker: Any) -> str:
    """Honor only a recent success for this qualified worker and artifact identity."""
    original = worker.valid_until
    if worker.status != "qualified" or Path(worker.worker_id).name != worker.worker_id:
        return original
    try:
        record = json.loads((ATTESTATIONS / (worker.worker_id + ".json")).read_text())
        if any(record[key] != getattr(worker, key) for key in (
                "worker_id", "model_id", "revision", "artifact_digest", "runtime_image_digest", "endpoint")):
            return original
        if any(record[key] != getattr(worker, key, None) for key in ("remote_gateway_worker_id", "remote_model_id")):
            return original
        checked = datetime.fromisoformat(record["checked_at"])
        expiry = datetime.fromisoformat(record["valid_until"])
        if (checked <= datetime.now(timezone.utc) and expiry == checked + timedelta(days=14)
                and expiry > datetime.fromisoformat(original.replace("Z", "+00:00"))):
            return record["valid_until"]
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        pass
    return original


# Request fields that change the rendered prompt (and therefore the token count). Sampling parameters do not.
_TEMPLATE_FIELDS = ("messages", "tools", "tool_choice", "parallel_tool_calls", "chat_template_kwargs", "response_format")


@dataclass(frozen=True)
class EngineObservation:
    engine: str
    engine_version: str | None
    model_path: str | None
    model_alias: str | None
    quantization: str | None
    ctx_per_slot: int | None
    slots_total: int | None
    declared: dict[str, bool] = field(default_factory=dict)
    observed_at: float = 0.0

    def limits_tuple(self) -> tuple[Any, ...]:
        return (self.engine, self.engine_version, self.model_path, self.model_alias, self.quantization,
                self.ctx_per_slot, self.slots_total, tuple(sorted(self.declared.items())))


class EngineAdapter:
    """Base adapter: an engine it does not know is observed as nothing (callers fall back to fail-closed rules)."""

    engine = "unknown"

    def __init__(self, endpoint: str, token: str = "", timeout: float = 3.0) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _get(self, path: str) -> Any:
        request = urllib.request.Request(self.endpoint + path, headers=self._headers(), method="GET")
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read(4 * 1024 * 1024).decode())

    def _post(self, path: str, body: dict[str, Any], timeout: float | None = None) -> Any:
        request = urllib.request.Request(self.endpoint + path, json.dumps(body).encode(), headers=self._headers(), method="POST")
        with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
            return json.loads(response.read(64 * 1024 * 1024).decode())

    def observe(self) -> EngineObservation | None:
        return None

    def count_prompt(self, request: dict[str, Any]) -> int | None:
        return None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


class LlamaCppAdapter(EngineAdapter):
    engine = "llama.cpp"

    def observe(self) -> EngineObservation | None:
        try:
            props = self._get("/props")
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None
        return self.parse_props(props)

    @classmethod
    def parse_props(cls, props: Any) -> EngineObservation | None:
        if not isinstance(props, dict):
            return None
        settings = props.get("default_generation_settings") or {}
        caps = props.get("chat_template_caps") or {}
        modalities = props.get("modalities") or {}
        declared = {
            "tools": bool(caps.get("supports_tool_calls") or caps.get("supports_tools")),
            "parallel_tool_calls": bool(caps.get("supports_parallel_tool_calls")),
            "vision": bool(modalities.get("vision")),
            # llama.cpp constrains output to response_format json_schema / json_object through its grammar engine.
            "structured_output": True,
            "reasoning": bool(caps.get("supports_reasoning_effort") or caps.get("supports_preserve_reasoning")),
        }
        return EngineObservation(
            engine=cls.engine,
            engine_version=str(props.get("build_info")) if props.get("build_info") else None,
            model_path=props.get("model_path"),
            model_alias=props.get("model_alias"),
            quantization=props.get("model_ftype"),
            # Current llama.cpp reports nested defaults; older builds and lightweight /props implementations
            # expose n_ctx directly. Both are observations from the server, not inventory fallbacks.
            ctx_per_slot=_int(settings.get("n_ctx") or props.get("n_ctx")),
            slots_total=_int(props.get("total_slots")),
            declared=declared,
            observed_at=time.time(),
        )

    def __init__(self, endpoint: str, token: str = "", timeout: float = 3.0) -> None:
        super().__init__(endpoint, token, timeout)
        self._counts: OrderedDict[bytes, int] = OrderedDict()
        self._count_lock = threading.Lock()

    def count_prompt(self, request: dict[str, Any]) -> int | None:
        # The runtime invokes synchronous engine hooks in its bounded dispatch executor.
        return asyncio.run(self.count_prompt_async(request))

    async def count_prompt_async(self, request: dict[str, Any]) -> int | None:
        body = {key: request[key] for key in _TEMPLATE_FIELDS if key in request}
        # Preserve dictionary order because templates may serialize tool schemas verbatim.
        key = hashlib.sha256(json.dumps(body, separators=(",", ":")).encode()).digest()
        with self._count_lock:
            if key in self._counts:
                self._counts.move_to_end(key)
                return self._counts[key]

        async def fetch() -> int | None:
            async with httpx.AsyncClient(headers=self._headers(), timeout=0.25, trust_env=False) as client:
                rendered = (await client.post(self.endpoint + "/apply-template", json=body)).raise_for_status().json()
                prompt = rendered.get("prompt") if isinstance(rendered, dict) else None
                if not isinstance(prompt, str):
                    return None
                payload = {"content": prompt, "add_special": True, "parse_special": True}
                data = (await client.post(self.endpoint + "/tokenize", json=payload)).raise_for_status().json()
                ids = data.get("tokens") if isinstance(data, dict) else None
                return len(ids) if isinstance(ids, list) and all(type(i) is int for i in ids) else None

        try:
            count = await asyncio.wait_for(fetch(), timeout=0.25)
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError, OSError):
            return None
        if count is not None:
            with self._count_lock:
                self._counts[key] = count
                self._counts.move_to_end(key)
                if len(self._counts) > 256:
                    self._counts.popitem(last=False)
        return count


class StrataAdapter(LlamaCppAdapter):
    """Strata serves a llama-server-shaped API (/props, /slots, /v1/models, reasoning_content).

    It needs its own engine name so monitors show the real engine and the stats collector can use
    Strata's Prometheus path (/metrics/prometheus) instead of llama-server's /metrics.
    """

    engine = "strata"

    def count_prompt(self, request: dict[str, Any]) -> int | None:
        # Strata has no /apply-template route; the gateway falls back to its estimated count.
        return None


class VllmAdapter(EngineAdapter):
    engine = "vllm"

    def observe(self) -> EngineObservation | None:
        try:
            models = self._get("/v1/models")
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None
        try:
            version = self._get("/version")
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            version = {}
        return self.parse(models, version)

    @staticmethod
    def parse(models: Any, version: Any) -> EngineObservation | None:
        data = (models or {}).get("data") if isinstance(models, dict) else None
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            return None
        entry = data[0]
        return EngineObservation(
            engine="vllm",
            engine_version=(version or {}).get("version") if isinstance(version, dict) else None,
            model_path=entry.get("root"),
            model_alias=entry.get("id"),
            quantization=None,
            ctx_per_slot=_int(entry.get("max_model_len")),
            # vLLM batches continuously and does not publish a slot count; the inventory declares concurrency.
            slots_total=None,
            declared={"structured_output": True},
            observed_at=time.time(),
        )

    def count_prompt(self, request: dict[str, Any]) -> int | None:
        body = {key: request[key] for key in ("messages", "tools", "chat_template_kwargs") if key in request}
        body["model"] = request.get("model")
        body["add_generation_prompt"] = True
        try:
            counted = self._post("/tokenize", body, timeout=10.0)
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None
        return _int(counted.get("count")) if isinstance(counted, dict) else None


class GatewayPeerAdapter(EngineAdapter):
    """Observe one worker through a remote Homelab-AI gateway's authenticated health API.

    The peer remains an OpenAI-compatible provider for generation. This adapter is only for
    health, exact child identity, capacity, and engine telemetry; it never sends inference.
    """

    def __init__(self, endpoint: str, token: str, worker_id: str, *, expected_model_id: str | None = None,
                 expected_artifact_digest: str | None = None, expected_runtime_image_digest: str | None = None,
                 expected_revision: str | None = None, timeout: float = 3.0) -> None:
        super().__init__(endpoint, token, timeout)
        self.worker_id = worker_id
        self.expected_model_id = expected_model_id
        self.expected_artifact_digest = expected_artifact_digest
        self.expected_runtime_image_digest = expected_runtime_image_digest
        self.expected_revision = expected_revision

    def inspect(self) -> tuple[dict[str, Any] | None, str | None]:
        try:
            payload = self._get("/health?strict=true")
        except Exception as exc:  # noqa: BLE001 - defensive blind except is intentional
            return None, f"remote_gateway_unreachable:{type(exc).__name__}"
        if not isinstance(payload, dict) or payload.get("ready") is not True or payload.get("status") != "healthy":
            return None, "remote_gateway_not_ready"
        workers = payload.get("workers")
        worker = workers.get(self.worker_id) if isinstance(workers, dict) else None
        if not isinstance(worker, dict):
            return None, "remote_gateway_worker_missing"
        if worker.get("healthy") is not True or worker.get("status") != "healthy":
            return None, "remote_gateway_worker_unhealthy"
        if worker.get("engine") != "hrx_loom":
            return None, "remote_gateway_engine_mismatch"
        if worker.get("qualification_status") not in {"measured", "provisional", "qualified"}:
            return None, "remote_gateway_qualification_inactive"
        valid_until = worker.get("valid_until")
        try:
            expiry = datetime.fromisoformat(str(valid_until).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None, "remote_gateway_qualification_expiry_unknown"
        if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
            return None, "remote_gateway_qualification_expired"
        if self.expected_model_id and worker.get("model_id") != self.expected_model_id:
            return None, "remote_gateway_model_mismatch"
        if self.expected_artifact_digest and worker.get("artifact_digest") != self.expected_artifact_digest:
            return None, "remote_gateway_artifact_mismatch"
        if self.expected_runtime_image_digest and worker.get("runtime_image_digest") != self.expected_runtime_image_digest:
            return None, "remote_gateway_runtime_mismatch"
        if self.expected_revision and worker.get("revision") != self.expected_revision:
            return None, "remote_gateway_revision_mismatch"
        return worker, None

    def observe(self) -> EngineObservation | None:
        worker, error = self.inspect()
        if error or worker is None:
            return None
        capacity = worker.get("capacity")
        if not isinstance(capacity, dict):
            return None
        context = _int(capacity.get("ctx_per_slot"))
        slots = _int(capacity.get("slots_total") or capacity.get("concurrency_limit"))
        if context is None or slots is None:
            return None
        capabilities = worker.get("capabilities")
        declared = {
            str(name): bool(value.get("available"))
            for name, value in capabilities.items()
            if isinstance(capabilities, dict) and isinstance(value, dict)
        } if isinstance(capabilities, dict) else {}
        return EngineObservation(
            engine="hrx_loom",
            engine_version=capacity.get("engine_version"),
            model_path=None,
            model_alias=capacity.get("model_alias") or worker.get("model_id"),
            quantization=capacity.get("quantization"),
            ctx_per_slot=context,
            slots_total=slots,
            declared=declared,
            observed_at=time.time(),
        )

    @staticmethod
    def engine_stats(worker: dict[str, Any]) -> dict[str, Any] | None:
        """Copy only the selected worker's neutral stats; never forward arbitrary health payload fields."""
        source = worker.get("engine_stats")
        if not isinstance(source, dict):
            return None
        numeric = {
            "requests_running", "requests_waiting", "requests_completed_total", "prompt_tokens_total",
            "provider_prompt_tokens_total", "prompt_tokens_cached_total", "generation_tokens_total",
            "pool_resident_tokens", "pool_capacity_tokens", "pool_usage_ratio", "prefix_cache_endpoints",
            "prefix_cache_hit_ratio", "prompt_tokens_in_flight", "generation_tokens_in_flight",
            "prompt_seconds_total", "generation_seconds_total",
        }
        result = {key: value for key, value in source.items()
                  if key in numeric and isinstance(value, (int, float)) and not isinstance(value, bool)
                  and math.isfinite(float(value))}
        latency = source.get("latency")
        if isinstance(latency, dict):
            result["latency"] = {name: value for name, value in latency.items()
                                 if name in {"ttft", "e2e"} and isinstance(value, dict)}
        return result or None


_ADAPTERS: dict[str, type[EngineAdapter]] = {"llama.cpp": LlamaCppAdapter, "vllm": VllmAdapter, "strata": StrataAdapter}


def adapter_for(engine: str, endpoint: str | None, token: str | None, *,
                remote_gateway_worker_id: str | None = None, remote_model_id: str | None = None,
                 remote_artifact_digest: str | None = None, remote_runtime_image_digest: str | None = None,
                 remote_revision: str | None = None) -> EngineAdapter | None:
    if remote_gateway_worker_id and endpoint:
        return GatewayPeerAdapter(endpoint, token or "", remote_gateway_worker_id,
                                  expected_model_id=remote_model_id,
                                  expected_artifact_digest=remote_artifact_digest,
                                  expected_runtime_image_digest=remote_runtime_image_digest,
                                  expected_revision=remote_revision)
    cls = _ADAPTERS.get(engine)
    if cls is None or not endpoint:
        return None
    return cls(endpoint, token or "")
