from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

from orchestrator_contract import Authority, Task

from . import reasoning as reasoning_policy
from .admission import AdmissionCancelled, AdmissionController, AdmissionRejected, PoolUnavailable, PRIORITIES
from .cache import ResponseCache
from . import cais as cais_policy
from .capabilities import intersect, requirements as capability_requirements
from .capacity import CapacityTracker
from .circuit_breaker import CircuitBreakerRegistry
from . import failures
from .tool_compression import compact_history
# Preserve the original runtime import surface for adapters and callers.
from .failover import ProviderError, can_failover
from .session_affinity import _SessionTiers, _session_key, _affinity_key, _hash
from .stream_adapter import (  # noqa: F401  # re-exported for orchestrator_gateway.asgi
    InMemoryAdapter,
    OpenAIProviderAdapter,
    RequestCancelled,
    StreamCancellation,
    _unique_fields,
)
from .token_budget import (_conservative_prompt_estimate,
                           _token_counts, _cached_prompt_tokens)
from .smart_router import QualityModel
from .clients import Client, ClientRegistry, QuotaExceeded, clamp_priority, effective_model_id
from .engines import LlamaCppAdapter, adapter_for, effective_expiry
from .evidence import EvidenceStore, scrub
from .guardrails import GuardrailScanner, INJECTION_PATTERNS, SECRET_PATTERNS
from .health import HealthManager
from .metrics import MetricsRegistry
from .routing import RouteDecision, Router, context_window_fits
from .telemetry import RequestTelemetryBuffer, RequestTelemetryRecord, TelemetryService
from .tracing import OTLPTraceExporter, Span, TraceContext

# Tokens kept free between prompt + completion and the context window (template/stop tokens the count may not see).
SAFETY_MARGIN_TOKENS = 16
# Smallest completion worth dispatching; below this the request is rejected as context overflow instead.
MIN_COMPLETION_TOKENS = 64
LOOM_WARMUP_SECONDS = 60
AUTO_MIN_HEADROOM = 1024
AUTO_PROMPT_LIMIT = 115000
# Remembered requests for outcome reporting (R10) and escalation lookups (R3).
_OUTCOME_INDEX_SIZE = 10_000
_PROVIDER_FINISH_REASONS = (None, "stop", "length", "tool_calls", "content_filter")


# Qualification state found at dispatch time -> the CAIS failure the client receives.
_CAIS_LAPSED = {"revoked": "qualification_revoked", "suspended": "qualification_suspended",
                "expired": "qualification_expired", "context_unsupported": "context_unsupported"}


AUTO_CONTEXT_LIMIT = min(131072, int(os.getenv("ORCHESTRATOR_AUTO_CONTEXT_LIMIT", "131072")))


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


def _finite_argument(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite tool argument")
    return number


_MAX_ARGUMENT_DEPTH = 128


def _check_argument_depth(arguments: str) -> None:
    """Bound nesting before decoding. Leave syntax validation to json.loads."""
    depth = 0
    quoted = escaped = False
    for char in arguments:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > _MAX_ARGUMENT_DEPTH:
                raise ValueError("excessive tool argument nesting")
        elif char in "]}":
            depth -= 1


def _validate_provider_calls(calls: Any) -> None:
    if not isinstance(calls, list):
        raise ValueError("expected a tool call array")
    seen: set[str] = set()
    for call in calls:
        if not isinstance(call, dict) or call.get("type") != "function":
            raise ValueError("invalid tool type")
        identifier = call.get("id")
        if not isinstance(identifier, str) or not identifier.strip() or identifier in seen:
            raise ValueError("invalid tool ID")
        seen.add(identifier)
        function = call.get("function")
        if not isinstance(function, dict):
            raise ValueError("missing tool function")
        name = function.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("invalid function name")
        arguments = function.get("arguments")
        if not isinstance(arguments, str):
            raise ValueError("expected tool arguments as a JSON object")
        _check_argument_depth(arguments)
        if not isinstance(
                json.loads(arguments, parse_constant=_reject_json_constant, parse_float=_finite_argument,
                           object_pairs_hook=_unique_fields), dict):
            raise ValueError("expected tool arguments as a JSON object")


def _valid_shadow_output(output: Any) -> bool:
    if not isinstance(output, dict):
        return False
    finish = output.get("provider_finish_reason")
    content = output.get("content")
    if finish not in _PROVIDER_FINISH_REASONS or (content is not None and not isinstance(content, str)):
        return False
    calls = output.get("tool_calls")
    if calls is not None:
        _validate_provider_calls(calls)
    if finish == "tool_calls":
        return bool(calls)
    return bool((content and content.strip()) or calls or finish in ("length", "content_filter"))


def _completion_headers(plan: Any, worker: Any, route: dict[str, Any]) -> dict[str, str]:
    headers = {
        "X-AIHost-Context-Limit": str(plan.context_length),
        "X-AIHost-Prompt-Tokens": str(plan.prompt_tokens) if plan.token_source == "exact" else f"~{plan.prompt_tokens}",
        "X-AIHost-Prompt-Tokens-Source": plan.token_source,
        "X-AIHost-Context-Remaining": str(max(0, plan.context_length - plan.prompt_tokens)),
        "X-AIHost-Max-Completion": str(plan.max_completion),
        "X-AIHost-Limits-Version": plan.limits_version,
        "X-AIHost-Served-Model": worker.model_id,
    }
    if "auto_reason" in route:
        headers["X-AIHost-Routed-Model"] = worker.public_model_id
        headers["X-AIHost-Route-Reason"] = route["auto_reason"]
    return headers


def _split_hit(key: str, percent: float) -> bool:
    """Deterministic percentage split (canary/shadow) on a stable key."""
    return int(_hash(["split", key])[:8], 16) % 10_000 < int(percent * 100)


@dataclass(frozen=True)
class WorkerRecord:
    worker_id: str
    public_model_id: str
    model_id: str
    revision: str
    artifact_digest: str
    runtime_image_digest: str
    topology: str
    gpu_assignment: tuple[str, ...]
    capabilities: frozenset[str]
    context_limit: int
    max_concurrency: int
    resource_envelope: dict[str, Any]
    evidence_ids: tuple[str, ...]
    registry_version: int
    measured_at: str
    valid_until: str
    status: str = "measured"
    healthy: bool = True
    endpoint: str | None = None
    auth_token: str | None = None
    pool: str = "lead"
    engine: str = "unknown"
    # Worker-side hard reasoning cap (--reasoning-budget); None = the model does not reason (Design 02 L1).
    reasoning_budget: int | None = None
    # production | candidate (R4): candidates are reachable only through explicit candidate aliases / canary / shadow.
    role: str = "production"
    # Hardware class the profile was qualified on (CAIS execution-profile identity, docs/design/07); never inferred.
    hardware_class: str = "unspecified"
    # A gateway peer is a real remote worker behind another authenticated gateway. Its health and
    # capacity are observed through that gateway; generation still uses the OpenAI provider adapter.
    remote_gateway_worker_id: str | None = None
    remote_model_id: str | None = None
    # Measured context-bucketed concurrency envelope (schemas/loom-capacity-surface.schema.json) bound to this worker.
    capacity_surface: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.revision in {"", "main", "latest"}:
            raise ValueError("worker revision must be exact")
        if not self.evidence_ids:
            raise ValueError("worker capability records require evidence")
        if self.role not in ("production", "candidate"):
            raise ValueError("worker role must be production or candidate")
        if self.remote_gateway_worker_id and (not self.remote_model_id or not self.artifact_digest.startswith("sha256:")):
            raise ValueError("gateway peers require an exact remote model id and sha256 artifact digest")

    @property
    def identity_hash(self) -> str:
        return _hash({
            "worker_id": self.worker_id,
            "public_model_id": self.public_model_id,
            "model_id": self.model_id,
            "revision": self.revision,
            "artifact_digest": self.artifact_digest,
            "runtime_image_digest": self.runtime_image_digest,
            "topology": self.topology,
            "gpu_assignment": self.gpu_assignment,
            "remote_gateway_worker_id": self.remote_gateway_worker_id,
            "remote_model_id": self.remote_model_id,
        })

    def eligible(self, required: frozenset[str], context_tokens: int, concurrency: int) -> bool:
        if self.status not in {"measured", "provisional", "qualified"} or not self.healthy:
            return False
        if datetime.fromisoformat(effective_expiry(self).replace("Z", "+00:00")) <= datetime.now(timezone.utc):
            return False
        return (
            required <= self.capabilities
            and context_tokens <= self.context_limit
            and concurrency <= self.max_concurrency
        )


class CapabilityRegistry:
    def __init__(self, workers: list[WorkerRecord] | None = None) -> None:
        self._workers: dict[str, WorkerRecord] = {}
        self._selection_cursors: dict[str | None, int] = {}
        self._lock = threading.RLock()
        for worker in workers or []:
            self.register(worker)

    def register(self, worker: WorkerRecord) -> None:
        with self._lock:
            self._workers[worker.worker_id] = worker

    def update_health(self, worker_id: str, healthy: bool) -> None:
        with self._lock:
            if worker_id in self._workers:
                worker = self._workers[worker_id]
                self._workers[worker_id] = WorkerRecord(**{**worker.__dict__, "healthy": healthy})

    def record(self, worker_id: str) -> WorkerRecord | None:
        with self._lock:
            return self._workers.get(worker_id)

    def candidates(
        self, required: frozenset[str], *, pool: str | None = None, public_model_id: str | None = None,
        include_candidates: bool = True,
    ) -> list[WorkerRecord]:
        """Workers that pass the static gates (status, validity, inventory capabilities, health), unordered."""
        with self._lock:
            return [
                worker for worker in self._workers.values()
                if (public_model_id is None or worker.public_model_id == public_model_id)
                and (pool is None or worker.pool == pool)
                and (include_candidates or worker.role != "candidate")
                and worker.eligible(required, 0, 1)
            ]

    def select(
        self, required: frozenset[str], *, context_tokens: int = 0, concurrency: int = 1,
        public_model_id: str | None = None, affinity_key: str | None = None, pool: str | None = None,
    ) -> WorkerRecord:
        with self._lock:
            candidates = [
                worker for worker in self._workers.values()
                if (public_model_id is None or worker.public_model_id == public_model_id)
                and (pool is None or worker.pool == pool)
                and worker.eligible(required, context_tokens, concurrency)
            ]
        if not candidates:
            raise LookupError("no worker proves the requested capability")
        return self.prefer(candidates, affinity_key, public_model_id)[0]

    def prefer(self, candidates: list[WorkerRecord], affinity_key: str | None, cursor_key: str | None) -> list[WorkerRecord]:
        """Order candidates by preference: prefix cache affinity if warm, rendezvous hashing on the conversation, else round robin."""
        if affinity_key:
            warm_worker = getattr(self, "_prefix_affinity", {}).get(affinity_key)
            if warm_worker:
                matching = [w for w in candidates if w.worker_id == warm_worker]
                others = [w for w in candidates if w.worker_id != warm_worker]
                if matching:
                    return matching + sorted(others, key=lambda worker: _hash([affinity_key, worker.worker_id]), reverse=True)
            return sorted(candidates, key=lambda worker: _hash([affinity_key, worker.worker_id]), reverse=True)
        ordered = sorted(candidates, key=lambda worker: worker.worker_id)
        with self._lock:
            cursor = self._selection_cursors.get(cursor_key, 0)
            self._selection_cursors[cursor_key] = cursor + 1
        start = cursor % len(ordered)
        return ordered[start:] + ordered[:start]

    def get(
        self, worker_id: str, required: frozenset[str], *, context_tokens: int = 0, concurrency: int = 1,
        public_model_id: str | None = None,
    ) -> WorkerRecord:
        with self._lock:
            worker = self._workers.get(worker_id)
        if (
            worker is None
            or (public_model_id is not None and worker.public_model_id != public_model_id)
            or not worker.eligible(required, context_tokens, concurrency)
        ):
            raise LookupError("requested worker is unavailable or lacks the requested capability")
        return worker

    def public_models(self) -> list[str]:
        with self._lock:
            return sorted({
                worker.public_model_id for worker in self._workers.values()
                if worker.role != "candidate" and worker.eligible(frozenset(), 0, 1)
            })

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [worker.__dict__.copy() for worker in self._workers.values()]


class ProviderAdapter(Protocol):
    def complete(self, request: dict[str, Any], timeout: float) -> dict[str, Any]: ...


@dataclass
class TaskNode:
    node_id: str
    capabilities: frozenset[str]
    dependencies: frozenset[str] = frozenset()
    state: str = "pending"
    artifact_id: str | None = None
    artifact_accepted: bool = False


class TaskGraph:
    def __init__(self, task_id: str) -> None:
        self.task_id = task_id
        self._nodes: dict[str, TaskNode] = {}

    def add(self, node_id: str, *, capabilities: set[str] | frozenset[str], dependencies: set[str] | frozenset[str] = frozenset()) -> None:
        if node_id in self._nodes or node_id in dependencies:
            raise ValueError("invalid or duplicate task node")
        if not dependencies <= self._nodes.keys():
            raise ValueError("dependencies must be declared before dependents")
        self._nodes[node_id] = TaskNode(node_id, frozenset(capabilities), frozenset(dependencies))

    def ready(self) -> list[TaskNode]:
        return [
            node for node in self._nodes.values()
            if node.state == "pending"
            and all(self._nodes[dep].state == "accepted" and self._nodes[dep].artifact_accepted for dep in node.dependencies)
        ]

    def start(self, node_id: str) -> None:
        node = self._nodes[node_id]
        if node not in self.ready():
            raise ValueError("task dependency gate is not satisfied")
        node.state = "running"

    def complete(self, node_id: str, *, artifact_content: str, accepted: bool) -> str:
        node = self._nodes[node_id]
        if node.state != "running":
            raise ValueError("task is not running")
        node.artifact_id = _hash({"task_id": self.task_id, "node_id": node_id, "content": artifact_content})
        node.artifact_accepted = accepted
        node.state = "accepted" if accepted else "blocked"
        return node.artifact_id

    def accept(self, node_id: str) -> None:
        node = self._nodes[node_id]
        if node.state != "blocked" or not node.artifact_id:
            raise ValueError("only a completed artifact can be accepted")
        node.state = "accepted"
        node.artifact_accepted = True

    def nodes(self) -> list[TaskNode]:
        return list(self._nodes.values())


class GraphScheduler:
    """Small dependency-gated scheduler; handlers run only after predecessors accept."""

    def __init__(self, metrics: MetricsRegistry | None = None) -> None:
        self.metrics = metrics

    def run(
        self,
        graph: TaskGraph,
        handlers: dict[str, Any],
        *,
        mode: str = "dependency-gated",
        max_workers: int = 4,
        metrics: MetricsRegistry | None = None,
    ) -> None:
        active_metrics = metrics or self.metrics
        if mode not in {"serial", "parallel", "dependency-gated"}:
            raise ValueError("unsupported scheduling mode")
        while pending := graph.ready():
            if active_metrics:
                active_metrics.scheduler_queued_work.set(len(pending))
                blocked = sum(1 for n in graph.nodes() if n.state == "pending" and n not in pending)
                active_metrics.scheduler_dependency_blocked_work.set(blocked)
            if mode == "serial" or len(pending) == 1:
                selected = pending[:1]
            else:
                selected = pending
            for node in selected:
                graph.start(node.node_id)
            if active_metrics:
                active_metrics.scheduler_active_work.inc(len(selected))
                active_metrics.scheduler_queued_work.set(max(0, len(pending) - len(selected)))
            try:
                if len(selected) == 1:
                    results = [(selected[0], handlers[selected[0].node_id]())]
                else:
                    with ThreadPoolExecutor(max_workers=min(max_workers, len(selected))) as pool:
                        futures = [(node, pool.submit(handlers[node.node_id])) for node in selected]
                        results = [(node, future.result()) for node, future in futures]
            finally:
                if active_metrics:
                    active_metrics.scheduler_active_work.dec(len(selected))
            for node, result in results:
                graph.complete(node.node_id, artifact_content=str(result), accepted=True)
        if active_metrics:
            active_metrics.scheduler_queued_work.set(0)
            blocked = sum(1 for n in graph.nodes() if n.state == "pending")
            active_metrics.scheduler_dependency_blocked_work.set(blocked)


@dataclass
class _Plan:
    """A fully sized request for one worker: reasoning policy applied, prompt counted, completion bounded."""

    worker: WorkerRecord
    forwarded: dict[str, Any]
    thinking: bool
    reasoning_budget: int
    prompt_tokens: int
    token_source: str
    context_length: int
    max_completion: int
    limits_version: str
    clamped: tuple[str, ...]


@dataclass
class _ContextReject:
    prompt_tokens: int
    token_source: str
    context_length: int
    requested: int | None
    available: int
    worker_id: str
    limits_version: str
    minimum: int


@dataclass
class _ContextWindowReject:
    prompt_tokens: int
    prompt_count_source: str
    effective_max_tokens: int
    required_tokens: int
    available_fallback_context: int
    context_length: int
    worker_id: str
    limits_version: str


class OrchestratorRuntime:
    def __init__(
        self,
        registry: CapabilityRegistry,
        adapters: dict[str, ProviderAdapter],
        evidence: EvidenceStore,
        *,
        max_body_bytes: int = 1_000_000,
        validator: Any | None = None,
        diagnostic_lineage: bool = False,
        metrics: MetricsRegistry | None = None,
        health: HealthManager | None = None,
        scheduling_mode: str | None = None,
        router: Router | None = None,
        engines: dict[str, Any] | None = None,
        capability_evidence: dict[str, dict[str, Any]] | None = None,
        admission: AdmissionController | None = None,
        prompt_policy: str | None = None,
        state_path: str | Path | None = None,
        budget_message: str | None = None,
        guardrails: GuardrailScanner | None = None,
        cache: ResponseCache | None = None,
        tracer: OTLPTraceExporter | None = None,
        cais: "cais_policy.CaisService | None" = None,
    ) -> None:
        # Capability-aware scheduling (docs/design/07). None or mode "off": capability requests fail closed with
        # cais_disabled; requests without a capability header never touch it.
        self.cais = cais
        if tracer is None:
            otlp_ep = (
                os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
                or os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
                or os.environ.get("ORCHESTRATOR_OTLP_ENDPOINT")
            )
            if otlp_ep:
                tracer = OTLPTraceExporter(
                    otlp_ep,
                    service_name=os.environ.get("OTEL_SERVICE_NAME", "aihost-gateway"),
                )
        self.guardrails = guardrails
        self.tracer = tracer
        self.cache = cache if cache is not None else ResponseCache(
            max_entries=int(os.environ.get("ORCHESTRATOR_CACHE_MAX_ENTRIES", "1024")),
            default_ttl=float(os.environ.get("ORCHESTRATOR_CACHE_TTL_SECONDS", "3600")),
            enabled=os.environ.get("ORCHESTRATOR_CACHE_ENABLED", "true").lower() in ("true", "1", "yes"),
        )
        # A shared cache must not bridge gateway configurations or model reloads.
        self._cache_namespace = uuid.uuid4().hex
        self.router = router
        self.registry = registry
        self.adapters = adapters
        self.evidence = evidence
        self.max_body_bytes = max_body_bytes
        self.validator = validator
        self.diagnostic_lineage = diagnostic_lineage
        self.metrics = metrics or MetricsRegistry()
        if self.guardrails is not None:
            self._initialize_guardrail_metrics()
        self.scheduling_mode = scheduling_mode or os.environ.get("ORCHESTRATOR_SCHEDULING_MODE", "CONFIGURATION_B_PLUS")
        # Whole-response wait for non-streamed upstream calls. Long agent turns (large prefill plus
        # a long completion at tens of tokens/s) routinely exceed a minute, so the default is generous.
        # Because a dispatch slot (ORCHESTRATOR_HTTP_DISPATCH_LIMIT) is held for the whole wait, an
        # upstream timeout larger than the dispatch concurrency allows can exhaust admission capacity;
        # size ORCHESTRATOR_UPSTREAM_TIMEOUT_SECONDS together with ORCHESTRATOR_HTTP_DISPATCH_LIMIT.
        self.upstream_timeout = float(os.environ.get("ORCHESTRATOR_UPSTREAM_TIMEOUT_SECONDS", "600"))
        self.health = health or HealthManager(self.registry, self.adapters, self.metrics, scheduling_mode=self.scheduling_mode)
        self.prompt_policy = prompt_policy or os.environ.get("ORCHESTRATOR_PROMPT_POLICY", "hash")
        self.budget_message = budget_message or os.environ.get("ORCHESTRATOR_REASONING_BUDGET_MESSAGE",
                                                              reasoning_policy.DEFAULT_BUDGET_MESSAGE)
        self.admission = admission or AdmissionController(
            queue_max=int(os.environ.get("ORCHESTRATOR_QUEUE_MAX", "32")),
            max_wait_seconds=float(os.environ.get("ORCHESTRATOR_QUEUE_MAX_WAIT_SECONDS", "120")),
            metrics=self.metrics,
        )
        for record in self.registry.snapshot():
            if record.get("capacity_surface") is not None:
                self.admission.set_capacity_surface(record["worker_id"], record["capacity_surface"])
        self.circuit_breakers = (getattr(self.router, "circuit_breakers", None)
                                 or CircuitBreakerRegistry(evidence=self.evidence, metrics=self.metrics))
        if self.router is not None and getattr(self.router, "circuit_breakers", None) is None:
            self.router.circuit_breakers = self.circuit_breakers
        for record in self.registry.snapshot():
            wid = record.get("worker_id")
            model = record.get("public_model_id") or record.get("model_id") or record.get("model")
            if wid:
                self.circuit_breakers.worker_breaker(wid)
                if isinstance(self.metrics, MetricsRegistry):
                    self.metrics.inference_ttft_seconds.initialize(worker_id=wid)
                    if model:
                        self.metrics.ttft_seconds.initialize(model=model)
                if hasattr(self.metrics, "streaming_slow_consumer_disconnects_total"):
                    try:
                        self.metrics.streaming_slow_consumer_disconnects_total.inc(0, worker_id=wid)
                    except Exception:  # noqa: BLE001 - best-effort metric init must not fail worker registration
                        pass
            for m in filter(None, {model, record.get("model_id"), record.get("public_model_id")}):
                if hasattr(self.metrics, "gateway_cache_hits_total"):
                    try:
                        self.metrics.gateway_cache_hits_total.inc(0, model=m)
                    except Exception:  # noqa: BLE001 - best-effort metric init must not fail worker registration
                        pass
                if hasattr(self.metrics, "gateway_cache_misses_total"):
                    try:
                        self.metrics.gateway_cache_misses_total.inc(0, model=m)
                    except Exception:  # noqa: BLE001 - best-effort metric init must not fail worker registration
                        pass
        if self.router is not None and hasattr(self.router, "route_table") and getattr(self.router.route_table, "pools", None):
            for pool_name in self.router.route_table.pools.keys():
                self.circuit_breakers.pool_breaker(pool_name)
        shadow_workers = 2
        self._shadow_slots = threading.BoundedSemaphore(shadow_workers)
        self._shadow_executor = ThreadPoolExecutor(max_workers=shadow_workers, thread_name_prefix="shadow-worker")
        if engines is None:
            engines = {}
            for record in self.registry.snapshot():
                adapter = adapter_for(
                    record.get("engine", "unknown"), record.get("endpoint"), record.get("auth_token"),
                    remote_gateway_worker_id=record.get("remote_gateway_worker_id"),
                    remote_model_id=record.get("remote_model_id"),
                    remote_artifact_digest=record.get("artifact_digest") if record.get("remote_gateway_worker_id") else None,
                    remote_runtime_image_digest=record.get("runtime_image_digest")
                    if record.get("remote_gateway_worker_id") else None,
                    remote_revision=record.get("revision") if record.get("remote_gateway_worker_id") else None,
                )
                if adapter is not None:
                    engines[record["worker_id"]] = adapter
        self.capacity = CapacityTracker(self.registry.snapshot, engines, evidence=self.evidence, metrics=self.metrics,
                                        verified=capability_evidence)
        self._state_save_lock = threading.Lock()
        self.state_path = Path(state_path) if state_path else None
        self.shutting_down = threading.Event()
        self._lock = threading.RLock()
        self._inflight: dict[int, dict[str, Any]] = {}
        self._warming_since: dict[str, float] = {}
        self._inflight_lock = threading.Lock()
        self._outcome_index: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self._outcome_totals: dict[tuple[str, str, str], dict[str, int]] = {}
        self._outcome_lock = threading.Lock()
        self.telemetry = RequestTelemetryBuffer(max_size=10_000)
        self.telemetry_service = TelemetryService(self, self.telemetry)
        self.metrics.evidence_chain_valid.set(1.0 if getattr(self.evidence, "chain_valid", True) else 0.0)
        self._sessions = _SessionTiers()
        self._worker_prefix_affinity: OrderedDict[str, str] = OrderedDict()
        setattr(self.registry, "_prefix_affinity", self._worker_prefix_affinity)
        if self.health is not None:
            self.health.cache_stats_supplier = self.cache.stats if self.cache else None
            self.health.recovery_observer = (
                lambda wid, reason: self.evidence.append("worker_auto_recovery", worker_id=wid, reason=reason)
                if self.evidence else None
            )
        self._load_state()
        self.refresh_capacity()
        if hasattr(self.health, "cycle_hooks"):
            self.health.cycle_hooks.append(self.refresh_capacity)
            self.health.worker_detail = self.worker_detail
            self.health.eligible_workers = lambda: {
                w.worker_id for w in self._eligible(None, frozenset(), None, frozenset(), False, set())
                if w.worker_id in self.adapters
            }

    def reload_config(self) -> dict[str, Any]:
        """Hot-reload route rules, model aliases, and client registries in-memory without restarting."""
        reloaded = {"timestamp": time.time(), "rules_count": 0, "aliases_count": 0, "clients_count": 0}
        with self._lock:
            raw_routes = os.environ.get("ORCHESTRATOR_ROUTES")
            raw_weights = os.environ.get("ORCHESTRATOR_POOL_QUALITY_WEIGHTS")
            reloaded.update(self._apply_reload(
                os.environ.get("ORCHESTRATOR_CLIENTS_FILE") or None,
                json.loads(raw_routes) if raw_routes else None,
                json.loads(os.environ.get("ORCHESTRATOR_MODEL_ALIASES", "{}")) if raw_routes else None,
                QualityModel(json.loads(raw_weights)) if raw_weights else None,
            ))
            if getattr(self, "clients", None) is not None:
                reloaded["clients_count"] = len(self.clients.clients())
            if raw_routes:
                reloaded["aliases_count"] = len(self.router.alias_specs)

            if self.evidence is not None:
                try:
                    self.evidence.append(
                        "config_reloaded",
                        rules_count=reloaded["rules_count"],
                        aliases_count=reloaded["aliases_count"],
                        clients_count=reloaded["clients_count"],
                    )
                except Exception:  # noqa: BLE001 - defensive blind except is intentional
                    pass

            if hasattr(self.metrics, "gateway_config_reloads_total"):
                self.metrics.gateway_config_reloads_total.inc()

        return reloaded

    # ================================================================== capacity / state
    def refresh_capacity(self) -> None:
        self.capacity.refresh_all()
        drained = self.admission.drained()
        for record in self.registry.snapshot():
            state = self.capacity.state(record["worker_id"])
            if state is not None:
                self.admission.set_slots(record["worker_id"], state.slots_total)
            self.metrics.worker_drained.set(1.0 if record["worker_id"] in drained else 0.0, worker_id=record["worker_id"])

    def _read_drains(self) -> tuple[dict[str, float], dict[str, int], dict[str, Any]]:
        if self.state_path is None:
            return {}, {}, {}

        def unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            fields = dict(pairs)
            if len(fields) != len(pairs):
                raise ValueError("duplicate field in gateway drain state")
            return fields

        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
        except RecursionError as exc:
            raise ValueError("excessive nesting in gateway drain state") from exc
        except FileNotFoundError:
            if self.state_path.is_symlink():
                raise
            return {}, {}, {}
        drained = state.get("drained", {}) if isinstance(state, dict) else None
        if not isinstance(drained, dict) or any(
            type(stamp) not in (int, float) or not 0 < stamp <= sys.float_info.max
            for stamp in drained.values()
        ):
            raise ValueError("invalid gateway drain state")
        revisions = state.get("drain_revisions", {})
        if not isinstance(revisions, dict) or any(type(n) is not int or n < 0 for n in revisions.values()):
            raise ValueError("invalid gateway drain revisions")
        proofs = state.get("drain_proofs", {})
        if not isinstance(proofs, dict):
            raise ValueError("invalid drain proofs")
        return drained, revisions, proofs

    def _load_state(self) -> None:
        drained, self._drain_revisions, _ = self._read_drains()
        for worker_id, since in drained.items():
            if self.registry.record(worker_id) is not None:
                # Keep the R5 ownership stamp across a gateway process replacement.
                self.admission.drain(worker_id, since=since)
        self._saved_drains = self.admission.drained()

    def _persist_drains(self, target: dict[str, float], worker_id: str | None = None,
                        *, expected_since: str | None = None, acquisition: str | None = None) -> bool | None:
        """Merge under the writer lock. None signals an ownership conflict, False a storage failure."""
        if self.state_path is None:
            return True
        path = self.state_path
        try:
            with path.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                latest, revisions, proofs = self._read_drains()
                # Retain a revision even after reactivation. A timestamp alone cannot
                # distinguish a newer drain/undrain cycle from no change at all.
                if worker_id is not None:
                    # Another gateway may have changed ownership since our in-memory check.
                    if expected_since is not None and (
                            worker_id not in latest or str(latest[worker_id]) != expected_since):
                        return None
                    if worker_id in target and worker_id in latest and latest[worker_id] != target[worker_id]:
                        return None
                    if acquisition is not None and worker_id in latest:
                        return None
                    changed = {worker_id}
                else:
                    changed = {
                        key for key in self._saved_drains.keys() | target.keys()
                        if target.get(key) != self._saved_drains.get(key)
                        and latest.get(key) == self._saved_drains.get(key)
                        and revisions.get(key) == self._drain_revisions.get(key)
                    }
                for key in changed:
                    if key in target:
                        latest[key] = target[key]
                    else:
                        latest.pop(key, None)
                    revisions[key] = revisions.get(key, 0) + 1
                    proofs.pop(key, None)
                    if acquisition is not None:
                        proofs[key] = {
                            "digest": hashlib.sha256(f"{acquisition}:{key}".encode()).hexdigest(),
                            "revision": revisions[key],
                        }
                tmp = path.with_suffix(".tmp")
                state = {"drained": latest, "drain_revisions": revisions}
                if proofs:
                    state["drain_proofs"] = proofs
                tmp.write_text(json.dumps(state), encoding="utf-8")
                tmp.replace(path)
        except (OSError, ValueError):
            return False
        for key in changed:
            self._drain_revisions[key] = revisions[key]
        if worker_id is None:
            self._saved_drains = target
        elif worker_id in target:
            self._saved_drains[worker_id] = target[worker_id]
        else:
            self._saved_drains.pop(worker_id, None)
        return True

    def save_state(self) -> bool:
        with self._state_save_lock:
            saved = self._persist_drains(self.admission.drained())
        if getattr(self, "clients", None) is not None:
            self.clients.save_state()
        return saved is True

    def _apply_reload(
        self, clients_file: str | Path | None, routes: list[dict[str, Any]] | None,
        aliases: dict[str, Any] | None, quality: QualityModel | None = None,
    ) -> dict[str, int]:
        """Validate both inputs before publishing either under the runtime lock."""
        current = self.router
        staged = None
        if routes is not None:
            staged = Router.from_config(
                routes, aliases, circuit_breakers=self.circuit_breakers,
                latency_tracker=current.latency_tracker if current else None,
                cost_model=current.cost_model if current else None,
                quality_model=quality or (current.quality_model if current else None),
            )
            workers = self.registry.snapshot()
            missing = staged.referenced_pools() - {w["pool"] for w in workers}
            if missing:
                raise ValueError(f"new route table references unregistered pools: {sorted(missing)}")
            candidates = {w["pool"] for w in workers if w["role"] == "candidate"}
            if any({rule.pool, *rule.fallback} & candidates for rule in staged.rules):
                raise ValueError("ordinary routes cannot target candidate pools")
            if any(a.pool in candidates and a.scope != "qualification" for a in staged.alias_specs.values()):
                raise ValueError("candidate aliases require qualification scope")

        counts = {}
        if clients_file is not None:
            live = getattr(self, "clients", None)
            state_dir = os.environ.get("ORCHESTRATOR_STATE_DIR")
            path = Path(state_dir) / "client-usage.json" if state_dir and live is None else None
            prepared = ClientRegistry.from_file(clients_file, state_path=path)
            if live is None:
                self.clients = prepared
            else:
                live.apply_configuration(prepared)
            counts["clients_count"] = len(prepared.clients())
        if staged is not None:
            self.router = staged
            counts["rules_count"] = len(staged.rules)
        self._cache_namespace = uuid.uuid4().hex
        if self.cache is not None:
            self.cache.clear()
        return counts

    def reload_configuration(
        self,
        *,
        clients_file: str | Path | None = None,
        routes: list[dict[str, Any]] | None = None,
        aliases: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Hot-reload client registry and routing table in-place without dropping in-flight requests."""
        with self._lock:
            reloaded = self._apply_reload(clients_file, routes, aliases)
        self.evidence.append(
            "configuration_reloaded",
            clients_count=reloaded.get("clients_count"),
            rules_count=reloaded.get("rules_count"),
        )
        return reloaded

    def worker_detail(self, worker_id: str) -> dict[str, Any]:
        """Per-worker fields for /health: what the gateway observes and enforces (Design 01 section 6)."""
        record = self.registry.record(worker_id)
        if record is not None and record.status == "stopped":
            return {
                "registered": True,
                "endpoint": record.endpoint,
                "role": record.role,
                "expected_state": "stopped",
                "blocked_reason": "operator_stopped",
                "drain": {"state": "drained" if worker_id in self.admission.drained() else "active",
                          "since": self.admission.drained().get(worker_id),
                          "inflight": self.admission.inflight(worker_id)},
            }
        state = self.capacity.state(worker_id)
        drained = self.admission.drained()
        detail: dict[str, Any] = {
            "registered": True,
            "endpoint": record.endpoint if record else None,
            "role": record.role if record else None,
            "artifact_digest": record.artifact_digest if record else None,
            "runtime_image_digest": record.runtime_image_digest if record else None,
            "revision": record.revision if record else None,
            "qualification_status": record.status if record else None,
            "valid_until": effective_expiry(record) if record else None,
            "reasoning_budget": record.reasoning_budget if record else None,
            "capacity": None if state is None else {
                **state.as_dict(), "inflight": self.admission.inflight(worker_id),
                "concurrency_limit": self.admission.limit(worker_id),
            },
            "inventory_mismatch": self.capacity.mismatch(worker_id),
            "blocked_reason": self.capacity.blocked_reason(worker_id),
            "capabilities": {name: cap.as_dict() for name, cap in self.capacity.capabilities(worker_id).items()},
            "drain": {"state": "drained" if worker_id in drained else "active",
                      "since": drained.get(worker_id), "inflight": self.admission.inflight(worker_id)},
        }
        if self.circuit_breakers is not None:
            cb = self.circuit_breakers.worker_breaker(worker_id)
            detail["circuit_breaker"] = cb.state.value.lower()
        if self.router is not None and getattr(self.router, "latency_tracker", None) is not None:
            detail["ewma_duration"] = round(self.router.latency_tracker.worker_duration(worker_id), 4)
        return detail

    # ================================================================== R5 drain
    def drain(self, worker_id: str, *, actor: str = "admin", acquisition: str | None = None) -> dict[str, Any]:
        if acquisition is not None and not re.fullmatch("[0-9a-f]{32}", acquisition):
            return {"status": "invalid_acquisition", "worker_id": worker_id, "http_status": 400}
        if self.registry.record(worker_id) is None:
            return {"status": "not_found", "worker_id": worker_id}
        with self._state_save_lock:
            created = worker_id not in self.admission.drained()
            self.admission.drain(worker_id)
            since = self.admission.drained()[worker_id]
            self.metrics.worker_drained.set(1.0, worker_id=worker_id)
            saved = self._persist_drains(self.admission.drained(), worker_id,
                                         acquisition=acquisition if created else None)
            if saved is None:
                return {"status": "drain_changed", "worker_id": worker_id, "http_status": 409}
            if not saved:
                return self._drain_failure(worker_id, actor, "drain")
            if getattr(self, "clients", None) is not None:
                self.clients.save_state()
            inflight = self.admission.inflight(worker_id)
            self.evidence.append("worker_drained", worker_id=worker_id, actor=actor, inflight=inflight)
        return {"status": "drained", "worker_id": worker_id, "inflight": inflight, "since": since, "created": created}

    def undrain(self, worker_id: str, *, actor: str = "admin", expected_since: str | None = None) -> dict[str, Any]:
        if self.registry.record(worker_id) is None:
            return {"status": "not_found", "worker_id": worker_id}
        with self._state_save_lock:
            target = self.admission.drained()
            if expected_since is not None and (worker_id not in target or str(target[worker_id]) != expected_since):
                return {"status": "drain_changed", "worker_id": worker_id, "http_status": 409}
            target.pop(worker_id, None)
            saved = self._persist_drains(target, worker_id, expected_since=expected_since)
            if saved is None:
                return {"status": "drain_changed", "worker_id": worker_id, "http_status": 409}
            if not saved:
                return self._drain_failure(worker_id, actor, "undrain")
            self.admission.undrain(worker_id)
            self.metrics.worker_drained.set(0.0, worker_id=worker_id)
            if getattr(self, "clients", None) is not None:
                self.clients.save_state()
            self.evidence.append("worker_undrained", worker_id=worker_id, actor=actor)
        return {"status": "active", "worker_id": worker_id}

    def _drain_failure(self, worker_id: str, actor: str, action: str) -> dict[str, Any]:
        self.evidence.append("worker_state_persistence_failed", worker_id=worker_id, actor=actor, action=action)
        return {"status": "persistence_failed", "worker_id": worker_id, "http_status": 503}

    # ================================================================== slot-state persistence (llama.cpp --slot-save-path)
    def slot_state_name(self, record: "WorkerRecord") -> str:
        """File name for a worker's saved slot state. The fingerprint (model artifact, runtime image, context window) means state saved by a
        different model or image is never found, so a restart that changes either starts cold instead of loading incompatible state."""
        fingerprint = _hash([record.artifact_digest, record.runtime_image_digest, record.model_id, record.context_limit])[:12]
        return f"{record.worker_id}-{fingerprint}.bin"

    def worker_slot(self, worker_id: str, action: str, *, actor: str = "admin") -> dict[str, Any]:
        """Save or restore slot 0 of a llama.cpp worker through the gateway (the gateway holds the worker credential; worker ports stay closed).
        Admin-initiated only; the file name is derived here, never taken from the caller. Never returns conversation content."""
        if action not in ("save", "restore"):
            return {"status": "unsupported", "worker_id": worker_id, "reason": "unknown_action"}
        record = self.registry.record(worker_id)
        if record is None:
            return {"status": "not_found", "worker_id": worker_id}
        if record.engine != "llama.cpp" or not record.endpoint or not str(record.endpoint).startswith(("http://", "https://")):
            return {"status": "unsupported", "worker_id": worker_id, "reason": "engine_has_no_slot_persistence"}
        headers = {"Content-Type": "application/json"}
        if record.auth_token:
            headers["Authorization"] = f"Bearer {record.auth_token}"
        body = json.dumps({"filename": self.slot_state_name(record)}).encode()
        request = urllib.request.Request(record.endpoint.rstrip("/") + f"/slots/0?action={action}", body, headers, method="POST")
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=60.0) as response:
                payload = json.loads(response.read(1_000_000).decode("utf-8", errors="replace") or "{}")
            result = {"status": "saved" if action == "save" else "restored", "worker_id": worker_id,
                      "tokens": payload.get("n_saved" if action == "save" else "n_restored"),
                      "bytes": payload.get("n_written" if action == "save" else "n_read"), "seconds": round(time.monotonic() - started, 2)}
        except urllib.error.HTTPError as error:
            # 400/404 with --slot-save-path unset, or no saved file for this fingerprint yet: not an error worth failing a restart over.
            result = {"status": "unavailable", "worker_id": worker_id, "http_status": error.code}
        except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
            result = {"status": "failed", "worker_id": worker_id, "error": type(error).__name__}
        self.evidence.append(f"worker_slot_{action}", worker_id=worker_id, actor=actor, outcome=result["status"],
                             tokens=result.get("tokens"), bytes=result.get("bytes"))
        return result

    # ================================================================== R12 graceful stop
    def begin_shutdown(self) -> None:
        self.shutting_down.set()
        if hasattr(self, "_shadow_executor"):
            self._shadow_executor.shutdown(wait=False, cancel_futures=True)
        if getattr(self, "clients", None) is not None:
            self.clients.save_state(force=True)

    def inflight_count(self) -> int:
        with self._inflight_lock:
            return len(self._inflight)

    def wait_idle(self, grace_seconds: float) -> bool:
        deadline = time.monotonic() + grace_seconds
        while time.monotonic() < deadline:
            if self.inflight_count() == 0:
                return True
            time.sleep(max(0.0, min(0.2, deadline - time.monotonic())))
        with self._inflight_lock:
            entries = list(self._inflight.values())
        if not entries:
            return True
        for entry in entries:
            entry["cancel_reason"] = "gateway_shutdown"
            entry["cancel"].set()
        return False

    # ================================================================== R10 outcomes
    def report_outcome(self, client: Client | None, request_id: str, outcome: str, detail: str | None = None) -> dict[str, Any]:
        if outcome not in ("pass", "fail", "partial"):
            return {"status": "rejected", "message": "outcome must be pass|fail|partial"}
        client_id = client.client_id if client else "default"
        with self._outcome_lock:
            served = self._outcome_index.get((client_id, request_id))
            if served is None or served["client_id"] != client_id:
                return {"status": "not_found", "message": "unknown request id for this client"}
            if served["outcome"] is not None:
                if served["outcome"] != outcome:
                    return {"status": "rejected", "message": "outcome already recorded for this request"}
                return {"status": "recorded", "request_id": request_id, "outcome": outcome}
            self.evidence.append("outcome_reported", request_id=request_id, client_id=client_id, outcome=outcome,
                                 route_rule=served["rule"], route_pool=served["pool"], worker_id=served["worker_id"],
                                 model_artifact=served["artifact"], source="client_reported",
                                 detail=scrub(detail, self.prompt_policy) if detail else None)
            served["outcome"] = outcome
            key = (served["rule"], served["pool"], served["model"])
            totals = self._outcome_totals.setdefault(key, {"pass": 0, "fail": 0, "partial": 0})
            totals[outcome] += 1
        self.metrics.outcomes_total.inc(rule=served["rule"], pool=served["pool"], model=served["model"], outcome=outcome)
        return {"status": "recorded", "request_id": request_id, "outcome": outcome}

    def outcome_summary(self) -> list[dict[str, Any]]:
        with self._outcome_lock:
            rows = []
            for (rule, pool, model), counts in sorted(self._outcome_totals.items()):
                total = sum(counts.values())
                rows.append({"rule": rule, "pool": pool, "model": model, **counts, "total": total,
                             "pass_rate": round(counts["pass"] / total, 4) if total else None,
                             "source": "client_reported"})
            return rows

    def _bounded_model_label(self, model: str | None) -> str:
        """Map raw request model strings into the bounded known-model label space."""
        if not isinstance(model, str) or not model:
            return "unknown"
        known: set[str] = set()
        router = getattr(self, "router", None)
        if router is not None:
            known.update((getattr(router, "alias_specs", {}) or {}).keys())
            for rule in getattr(router, "rules", []) or []:
                known.update(getattr(rule, "models", ()) or ())
        try:
            known.update(self.registry.public_models())
        except AttributeError:
            pass
        for record in self.registry.snapshot():
            for key in ("public_model_id", "model_id", "remote_model_id"):
                value = record.get(key)
                if isinstance(value, str) and value:
                    known.add(value)
        return model if model in known else "unknown"

    def _remember(self, request_id: str, entry: dict[str, Any]) -> None:
        with self._outcome_lock:
            self._outcome_index.setdefault((entry["client_id"], request_id), entry)
            while len(self._outcome_index) > _OUTCOME_INDEX_SIZE:
                self._outcome_index.popitem(last=False)

    def previous_outcome(self, request_id: str | None, client_id: str) -> str | None:
        if not request_id:
            return None
        with self._outcome_lock:
            entry = self._outcome_index.get((client_id, request_id))
            return entry.get("outcome") if entry and entry["client_id"] == client_id else None

    # ================================================================== client-facing views
    def alias_view(self, client: Client | None = None) -> list[dict[str, Any]]:
        """Describe reachable workers and common capabilities, including the auto long-context ceiling."""
        scopes = client.scopes if client else frozenset({"workload"})
        entries: dict[str, list[str]] = {}
        if self.router is not None:
            for name, spec in self.router.alias_specs.items():
                if spec.scope == "qualification" and "qualification" not in scopes:
                    continue
                entries[name] = [spec.pool]
            for rule in self.router.rules:
                if rule.models:
                    for model in rule.models:
                        if model == "engineering/auto" and model not in self.router.alias_specs:
                            entries.setdefault(model, []).extend([rule.pool, *rule.fallback])
                        else:
                            entries.setdefault(model, [rule.pool, *rule.fallback])
        for model in self.registry.public_models():
            if model not in entries:
                pools = [] if self.router is None else None
                entries[model] = pools if pools is not None else sorted({w["pool"] for w in self.registry.snapshot()
                                                                          if w["public_model_id"] == model})
        views = []
        for name, pools in sorted(entries.items()):
            workers = [w for w in self.registry.snapshot()
                       if (w["pool"] in pools if pools else w["public_model_id"] == name)]
            if name == "engineering/auto":
                eligible = self._eligible(None, frozenset({"navigation"}), None, frozenset(), False, set())
                reachable = {w.worker_id for w in eligible
                             if (client is None or client.permits_pool(w.pool))
                             and (self.circuit_breakers is None or self.circuit_breakers.is_pool_available(w.pool))}
                workers = [w for w in workers if w["worker_id"] in reachable]
            views.append(self._describe_alias(name, workers))
        return views

    def _describe_alias(self, name: str, workers: list[dict[str, Any]]) -> dict[str, Any]:
        states = [self.capacity.state(w["worker_id"]) for w in workers]
        known = [s for s in states if s is not None]
        context = min((s.ctx_per_slot for s in known), default=0)
        if name == "engineering/auto":
            context = min(AUTO_CONTEXT_LIMIT, max((s.ctx_per_slot for s in known), default=0))
        # The policy a plain request for this model gets: an alias's own policy, else the rule table's decision for a
        # first attempt with no task class (what the client receives unless it sends routing signals). Reporting a
        # blank "default" here once told clients engineering/b0 reasoned while the default rule turned it off.
        policy = (self.router.decide(model=name, task_class=None, has_tools=False, prompt_tokens=0).policy
                  if self.router else reasoning_policy.RoutePolicy())
        caps = intersect(self.capacity.capabilities(w["worker_id"]) for w in workers)
        budgets = [w.get("reasoning_budget") for w in workers if w.get("reasoning_budget")]
        reasoning_budget = min(budgets) if budgets and len(budgets) == len(workers) else 0
        if policy.budget:
            reasoning_budget = min(reasoning_budget, policy.budget) if reasoning_budget else 0
        max_completion = max(0, min(context - SAFETY_MARGIN_TOKENS, (reasoning_budget if policy.mode != "off" else 0) + policy.answer_allowance)) if context else 0
        version = _hash(sorted(s.limits_version for s in known))[:16] if known else None
        return {
            "id": name, "object": "model", "owned_by": "aihost-orchestrator",
            "context_length": context or None, "max_model_len": context or None,
            "max_completion_tokens": max_completion or None, "limits_version": version,
            "reasoning": {"budget": reasoning_budget, "mode": policy.mode},
            "serving": [{"worker_id": w["worker_id"], "pool": w["pool"], "role": w.get("role", "production"),
                         "model_id": w["model_id"], "artifact_digest": w["artifact_digest"],
                         "quantization": s.quantization if s else None, "engine": s.engine if s else w.get("engine"),
                         "engine_version": s.engine_version if s else None, "capacity_source": s.source if s else "unknown"}
                        for w, s in zip(workers, states)],
            "capabilities": {cap: value.as_dict() for cap, value in caps.items()},
        }

    def count_tokens(self, request: dict[str, Any], client: Client | None = None) -> dict[str, Any]:
        """POST /v1/tokenize: the exact prompt size of a request on a worker its model/alias reaches."""
        model = request.get("model")
        for view in self.alias_view(client):
            if view["id"] != model:
                continue
            for served in view["serving"]:
                record = self.registry.record(served["worker_id"])
                if record is None or self.capacity.blocked_reason(record.worker_id):
                    continue
                engine = self.capacity.engines.get(record.worker_id)
                count = engine.count_prompt(request) if engine else None
                source = "exact" if count is not None else "estimated_conservative"
                return {"model": model, "prompt_tokens": count if count is not None else _conservative_prompt_estimate(request),
                        "source": source, "context_length": view["context_length"], "limits_version": view["limits_version"],
                        "worker_id": record.worker_id}
        return {"status": "not_found", "message": f"unknown model {model!r}"}

    # ================================================================== request path
    def _initialize_guardrail_metrics(self) -> None:
        """Expose zero-valued guardrail series at startup for configured rule/action labels."""
        scanner = self.guardrails
        if scanner is None or scanner.action == "none":
            return
        violation_types: set[str] = set()
        if scanner.detect_secrets:
            violation_types.update(("secret_detected", "output_secret_detected"))
            violation_types.update(name for name, _ in SECRET_PATTERNS)
            violation_types.update(name for name, _ in scanner.custom_patterns)
        if scanner.detect_injection:
            violation_types.add("prompt_injection")
            violation_types.update(name for name, _ in INJECTION_PATTERNS)
        if not violation_types:
            return
        actions = {scanner.action}
        if scanner.action == "reject":
            actions.add("redact")  # streamed output cannot be retracted; it is redacted in flight
        for direction in ("ingress", "egress"):
            for action in sorted(actions):
                for violation_type in sorted(violation_types):
                    self.metrics.guardrail_violations_total.initialize(
                        direction=direction, action=action, violation_type=violation_type,
                    )

    def _requirements_ok(self, worker_id: str, needs: frozenset[str]) -> list[str]:
        caps = self.capacity.capabilities(worker_id)
        return sorted(name for name in needs if not caps.get(name) or not caps[name].available)

    def _pool_load_snapshot(self) -> dict[str, dict[str, int | None]]:
        """Aggregate the admission controller's atomic active/slot snapshot by configured pool."""
        slots = self.admission.load_snapshot()
        totals: dict[str, list[int]] = {}
        unknown: set[str] = set()
        for worker in self.registry.snapshot():
            pool = str(worker.get("pool", "lead"))
            load = slots.get(worker["worker_id"])
            if load is None or load[1] <= 0:
                unknown.add(pool)
                continue
            aggregate = totals.setdefault(pool, [0, 0])
            aggregate[0] += load[0]
            aggregate[1] += load[1]
        result: dict[str, dict[str, int | None]] = {}
        for pool in set(totals) | unknown:
            active, capacity = totals.get(pool, [0, 0])
            if pool in unknown or capacity <= 0:
                result[pool] = {"active": None, "capacity": None}
            else:
                result[pool] = {"active": active, "capacity": capacity}
        return result

    def _auto_order(self, pools: list[str], decision: RouteDecision, sticky: str | None) -> tuple[list[str], str]:
        """Order authorized candidates by sticky preference without excluding fallback pools."""
        rule = decision.rule_id
        reason = {"engineering-auto": "interactive", "engineering-auto-deep": "high_effort",
                  "engineering-auto-prefill": "prefill", "engineering-auto-long": "long_context"}.get(rule, "interactive")
        if decision.intent == "intent_debug_review":
            reason = decision.intent
        elif decision.intent == "intent_fast" and rule == "engineering-auto-prefill":
            reason = decision.intent
        load = self._pool_load_snapshot()
        busy = {pool for pool, state in load.items() if state["capacity"]
                and state["active"] >= state["capacity"]}
        if sticky in ("deep", "loom"):
            ordered = ([sticky] if sticky in pools else [])
            ordered.extend(sorted((p for p in pools if p != sticky),
                                  key=lambda p: -_SessionTiers.ranks.get(p, -1)))
            if ordered and ordered[0] == sticky and sticky in busy and any(p not in busy for p in ordered[1:]):
                # A saturated sticky backend must not force queueing while a healthy fallback has capacity.
                ordered = ([p for p in ordered[1:] if p not in busy]
                           + [sticky] + [p for p in ordered[1:] if p in busy])
            return ordered, "session_sticky"
        if rule == "engineering-auto-long":
            # Local pools are fit-checked backups only.
            return pools, reason
        if pools and pools[0] in busy and any(p not in busy for p in pools):
            reason = "slot_spillover"
        return sorted(pools, key=busy.__contains__), reason

    def _eligible(self, pool: str | None, required: frozenset[str], public_model: str | None,
                  needs: frozenset[str], include_candidates: bool, missing: set[str],
                  pinned_worker_id: str | None = None) -> list[WorkerRecord]:
        drained = self.admission.drained()
        out = []
        for worker in self.registry.candidates(required, pool=pool, public_model_id=public_model,
                                               include_candidates=include_candidates):
            if not self.health.is_fresh_and_healthy(worker.worker_id):
                continue
            if worker.worker_id in drained or self.capacity.blocked_reason(worker.worker_id):
                continue
            if (
                self.circuit_breakers is not None
                and (not self.circuit_breakers.is_worker_available(worker.worker_id)
                     or (worker.pool and not self.circuit_breakers.is_pool_available(worker.pool)))
            ):
                continue
            lacking = self._requirements_ok(worker.worker_id, needs)
            if lacking:
                missing.update(lacking)
                continue
            out.append(worker)
        return out

    def _worker_context_limit(self, worker: WorkerRecord, request: dict[str, Any]) -> int:
        state = self.capacity.state(worker.worker_id)
        context = state.ctx_per_slot if state is not None else worker.context_limit
        if request.get("model") == "engineering/auto":
            context = min(context, AUTO_CONTEXT_LIMIT)
        return int(context)

    @staticmethod
    def _effective_max_from_applied(request: dict[str, Any],
                                    applied: reasoning_policy.AppliedReasoning) -> int:
        asked = [value for key in ("max_tokens", "max_completion_tokens")
                 if isinstance(value := request.get(key), int) and not isinstance(value, bool) and value > 0]
        requested = min(asked) if asked else None
        return min(applied.output_cap, requested or applied.output_cap)

    def _effective_max_tokens(self, request: dict[str, Any], worker: WorkerRecord,
                              policy: reasoning_policy.RoutePolicy, profile: str | None) -> int:
        return self._effective_max_from_applied(
            request, self._prepare_prompt(request, worker, policy, profile))

    def _filter_context_fit_candidates(
        self,
        workers: list[WorkerRecord],
        request: dict[str, Any],
        estimated_input_tokens: int,
        policy: reasoning_policy.RoutePolicy,
        profile: str | None,
        cais_by_worker: dict[str, Any],
        counts: dict[str, int | None],
    ) -> tuple[list[WorkerRecord], list[tuple[WorkerRecord, int, int, int, str]]]:
        fitting: list[WorkerRecord] = []
        rejected: list[tuple[WorkerRecord, int, int, int, str]] = []
        for worker in workers:
            worker_policy = (self._cais_route_policy(cais_by_worker, worker, policy)
                             if cais_by_worker else policy)
            applied = self._prepare_prompt(request, worker, worker_policy, profile)
            effective_max = self._effective_max_from_applied(request, applied)
            engine = self.capacity.engines.get(worker.worker_id)
            if worker.worker_id in counts:
                counted = counts[worker.worker_id]
            else:
                counted = engine.count_prompt(applied.request) if engine is not None else None
                counts[worker.worker_id] = counted
            input_tokens = counted if counted is not None else estimated_input_tokens
            source = "exact" if counted is not None else "estimated_conservative"
            context = self._worker_context_limit(worker, request)
            if context_window_fits(context, input_tokens, effective_max):
                fitting.append(worker)
            else:
                rejected.append((worker, context, effective_max, int(input_tokens), source))
        return fitting, rejected

    def _route_context_ceilings(self, pools: list[str | None],
                                request: dict[str, Any]) -> dict[str | None, int]:
        ceilings: dict[str | None, int] = {}
        for pool in pools:
            values = []
            for row in self.registry.snapshot():
                if pool is not None and row.get("pool") != pool:
                    continue
                worker = self.registry.record(row["worker_id"])
                if worker is not None:
                    values.append(self._worker_context_limit(worker, request))
            ceilings[pool] = max(values, default=0)
        return ceilings

    def _request_fits_route_fallback(
        self,
        *,
        request: dict[str, Any],
        estimated_input_tokens: int,
        policy: reasoning_policy.RoutePolicy,
        profile: str | None,
        pools: list[str | None],
        skip_pool: str | None,
        capabilities: frozenset[str],
        needs: frozenset[str],
        include_candidates: bool,
        public_model: str | None,
        worker_id: str | None,
        client: Any,
        excluded: set[str],
        cais_by_worker: dict[str, Any],
        cais_eval: Any,
        route: dict[str, Any],
        model_defaulted: bool,
    ) -> bool:
        for other_pool in pools:
            if other_pool == skip_pool:
                continue
            candidates = self._eligible(
                other_pool, capabilities,
                public_model if (other_pool is None and worker_id is None and cais_eval is None
                                 and not (self.router is None and model_defaulted)) else None,
                needs,
                include_candidates or (other_pool is not None and route.get("canary") == other_pool),
                set(), pinned_worker_id=worker_id,
            )
            if cais_eval is not None:
                candidates = [w for w in candidates if w.worker_id in cais_by_worker]
            if client is not None:
                candidates = [w for w in candidates if client.permits_pool(w.pool)]
            if worker_id:
                candidates = [w for w in candidates if w.worker_id == worker_id]
            candidates = [w for w in candidates if w.worker_id not in excluded]
            for candidate in candidates:
                candidate_policy = (self._cais_route_policy(cais_by_worker, candidate, policy)
                                    if cais_eval is not None else policy)
                effective = self._effective_max_tokens(request, candidate, candidate_policy, profile)
                if context_window_fits(self._worker_context_limit(candidate, request),
                                       estimated_input_tokens, effective):
                    return True
        return False

    def _prepare_prompt(self, request: dict[str, Any], worker: WorkerRecord, policy: reasoning_policy.RoutePolicy,
                        profile: str | None) -> reasoning_policy.AppliedReasoning:
        caps = self.capacity.capabilities(worker.worker_id)
        # Deliberately wider than the capability gate: a worker configured with a server budget may reason, so it is
        # bounded (fail closed). Routing a reasoning requirement to it still needs the engine's declaration or
        # verified evidence; configuration is not proof the model reasons.
        worker_reasons = worker.reasoning_budget is not None or bool(caps.get("reasoning") and caps["reasoning"].available)
        mini = worker.pool in ("ornith15", "minicpm5") and not worker.remote_gateway_worker_id
        fast = mini and (profile == "off" or (profile is None and request.get("reasoning_effort") is None))
        if fast:
            profile = "off"
        applied = reasoning_policy.apply(request, policy, worker_cap=worker.reasoning_budget,
                                         worker_reasons=worker_reasons, profile=profile)
        forwarded = applied.request
        if fast:
            forwarded.setdefault("chat_template_kwargs", {})["enable_thinking"] = False
            forwarded.setdefault("temperature", 0.7)
            forwarded.setdefault("top_p", 0.80)
            forwarded.setdefault("top_k", 20)
        fmt = forwarded.get("response_format")
        native_schema = worker.worker_id in {"b0-live-ornith15-gpu0", "b0-live-minicpm5-gpu0"} and worker.engine == "llama.cpp"
        if mini and not native_schema and isinstance(fmt, dict) and fmt.get("type") == "json_schema":
            # Keep the compatibility path for older MiniCPM servers without native grammar support.
            schema = json.dumps(fmt["json_schema"]["schema"], separators=(",", ":"))
            instruction = "Return only a JSON object matching this schema: " + schema
            messages = list(forwarded["messages"])
            if messages and messages[0]["role"] == "system" and isinstance(messages[0]["content"], str):
                messages[0] = dict(messages[0], content=messages[0]["content"] + "\n" + instruction)
            else:
                messages.insert(0, {"role": "system", "content": instruction})
            forwarded.update(messages=messages, response_format={"type": "json_object"})
        if worker.remote_gateway_worker_id and applied.thinking:
            # Preserve the normalized client effort across the public gateway boundary.
            forwarded["reasoning_effort"] = {"low": "low", "standard": "medium", "max": "high"}.get(
                profile, request.get("reasoning_effort", "high"))
        for key in ("request_id", "id_slot", "cache_prompt"):
            forwarded.pop(key, None)
        if mini and worker.engine == "llama.cpp" and worker.max_concurrency == 2:
            prefix = _session_key(request["messages"])
            if prefix:
                forwarded.update(id_slot=int(prefix, 16) % 2, cache_prompt=True)
        return applied

    def _plan_limits_current(self, plan: _Plan, request: dict[str, Any]) -> bool:
        state = self.capacity.state(plan.worker.worker_id)
        if state is None or state.limits_version != plan.limits_version:
            return False
        context = state.ctx_per_slot
        if request.get("model") == "engineering/auto":
            context = min(context, AUTO_CONTEXT_LIMIT)
        return context == plan.context_length

    def _plan(self, request: dict[str, Any], worker: WorkerRecord, policy: reasoning_policy.RoutePolicy,
              profile: str | None, counts: dict[str, int | None] | None = None) -> _Plan | _ContextReject:
        applied = self._prepare_prompt(request, worker, policy, profile)
        forwarded = applied.request
        engine = self.capacity.engines.get(worker.worker_id)
        counted = counts[worker.worker_id] if counts is not None and worker.worker_id in counts else (
            engine.count_prompt(forwarded) if engine is not None else None)
        source = "exact" if counted is not None else "estimated_conservative"
        prompt_tokens = counted if counted is not None else _conservative_prompt_estimate(forwarded)
        self.metrics.prompt_token_counts_total.inc(source=source)
        state = self.capacity.state(worker.worker_id)
        context = state.ctx_per_slot if state is not None else worker.context_limit
        auto = request.get("model") == "engineering/auto"
        if auto:
            context = min(context, AUTO_CONTEXT_LIMIT)
        limits_version = state.limits_version if state is not None else "unknown"
        # Solve 1.1 * (prompt + completion) <= context before reserving output.
        # A requested maximum is an upper bound, not a minimum allocation.
        usable = context - SAFETY_MARGIN_TOKENS
        if auto:
            usable = min(context * 10 // 11, AUTO_PROMPT_LIMIT + AUTO_MIN_HEADROOM)
        minimum = AUTO_MIN_HEADROOM if auto else MIN_COMPLETION_TOKENS
        available = usable - prompt_tokens
        asked = [v for k in ("max_tokens", "max_completion_tokens")
                 if isinstance(v := request.get(k), int) and not isinstance(v, bool) and v > 0]
        requested = min(asked) if asked else None
        if available < minimum:
            return _ContextReject(prompt_tokens, source, context, requested, max(0, available),
                                  worker.worker_id, limits_version, minimum)
        bound = min(applied.output_cap, available, requested or applied.output_cap)
        forwarded["max_tokens"] = bound
        if "max_completion_tokens" in forwarded:
            forwarded["max_completion_tokens"] = bound
        clamped = applied.clamped + (("max_tokens",) if requested and requested > bound else ())
        return _Plan(worker, forwarded, applied.thinking, applied.budget, prompt_tokens, source, context, bound,
                     limits_version, clamped)

    def _reject_context(self, request_id: str, reject: _ContextReject, client_id: str) -> dict[str, Any]:
        self.metrics.inference_requests_total.inc(status="rejected")
        self.evidence.append("routing_rejected", request_id=request_id, client_id=client_id,
                             failure_class="context_length_exceeded", worker_id=reject.worker_id,
                             prompt_tokens=reject.prompt_tokens, token_source=reject.token_source,
                             context_length=reject.context_length, available_completion=reject.available)
        if hasattr(self, "telemetry"):
            try:
                worker_rec = self.registry.record(reject.worker_id)
                self.telemetry.record(RequestTelemetryRecord(
                    request_id=request_id,
                    client_id=client_id,
                    worker_id=reject.worker_id,
                    pool=getattr(worker_rec, "pool", "unknown") if worker_rec else "unknown",
                    model=getattr(worker_rec, "public_model_id", "unknown") if worker_rec else "unknown",
                    model_id=getattr(worker_rec, "model_id", "unknown") if worker_rec else "unknown",
                    artifact_digest=getattr(worker_rec, "artifact_digest", "unknown") if worker_rec else "unknown",
                    stream=False,
                    priority="unknown",
                    status="rejected",
                    termination="output_limit",
                    finish_reason="length",
                    prompt_tokens=reject.prompt_tokens,
                    completion_tokens=0,
                    cached_prompt_tokens=None,
                    queue_duration_seconds=0.0,
                    ttft_seconds=None,
                    ttft_provenance=None,
                    inter_token_latency_seconds=None,
                    itl_provenance=None,
                    duration_seconds=0.0,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    error_message="context_length_exceeded",
                    details={"context_length": reject.context_length, "available_completion": reject.available},
                ))
            except Exception:  # noqa: BLE001 - best-effort telemetry must not alter a client-facing rejection
                pass
        return {
            "status": "rejected", "failure_class": "context_length_exceeded", "request_id": request_id, "http_status": 400,
            "message": (f"Prompt is {reject.prompt_tokens} tokens ({reject.token_source}); the model context limit is "
                        f"{reject.context_length}. {reject.available} tokens remain for the completion (minimum "
                        f"{reject.minimum}). Reduce the conversation size."),
            "details": {"prompt_tokens": reject.prompt_tokens, "prompt_tokens_source": reject.token_source,
                        "context_length": reject.context_length, "requested_completion": reject.requested,
                        "available_completion": reject.available, "min_completion": reject.minimum,
                        "worker_id": reject.worker_id, "limits_version": reject.limits_version},
        }

    def _reject_context_window(self, request_id: str, reject: _ContextWindowReject,
                               client_id: str) -> dict[str, Any]:
        self.metrics.inference_requests_total.inc(status="rejected")
        self.evidence.append(
            "routing_rejected", request_id=request_id, client_id=client_id,
            failure_class="context_window_exceeded", worker_id=reject.worker_id,
            prompt_tokens=reject.prompt_tokens, token_source=reject.prompt_count_source,
            effective_max_tokens=reject.effective_max_tokens, required_tokens=reject.required_tokens,
            available_fallback_context=reject.available_fallback_context,
            context_length=reject.context_length,
        )
        if hasattr(self, "telemetry"):
            try:
                worker_rec = self.registry.record(reject.worker_id)
                self.telemetry.record(RequestTelemetryRecord(
                    request_id=request_id,
                    client_id=client_id,
                    worker_id=reject.worker_id,
                    pool=getattr(worker_rec, "pool", "unknown") if worker_rec else "unknown",
                    model=getattr(worker_rec, "public_model_id", "unknown") if worker_rec else "unknown",
                    model_id=getattr(worker_rec, "model_id", "unknown") if worker_rec else "unknown",
                    artifact_digest=getattr(worker_rec, "artifact_digest", "unknown") if worker_rec else "unknown",
                    stream=False,
                    priority="unknown",
                    status="rejected",
                    termination="output_limit",
                    finish_reason="length",
                    prompt_tokens=reject.prompt_tokens,
                    completion_tokens=0,
                    cached_prompt_tokens=None,
                    queue_duration_seconds=0.0,
                    ttft_seconds=None,
                    ttft_provenance=None,
                    inter_token_latency_seconds=None,
                    itl_provenance=None,
                    duration_seconds=0.0,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    error_message="context_window_exceeded",
                    details={"required_tokens": reject.required_tokens,
                             "available_fallback_context": reject.available_fallback_context,
                             "effective_max_tokens": reject.effective_max_tokens,
                             "context_length": reject.context_length},
                ))
            except Exception:  # noqa: BLE001 - best-effort telemetry must not alter a client-facing rejection
                pass
        return {
            "status": "rejected",
            "failure_class": "context_window_exceeded",
            "request_id": request_id,
            "http_status": 413,
            "message": (
                f"Request requires {reject.required_tokens} tokens ({reject.prompt_tokens} input + "
                f"{reject.effective_max_tokens} reserved output) but the available fallback context is "
                f"{reject.available_fallback_context} tokens; the larger-context pool is unavailable or saturated. "
                "Reduce the conversation or retry when the larger-context pool has capacity."
            ),
            "details": {
                "required_tokens": reject.required_tokens,
                "available_fallback_context": reject.available_fallback_context,
                "prompt_tokens": reject.prompt_tokens,
                "prompt_tokens_source": reject.prompt_count_source,
                "effective_max_tokens": reject.effective_max_tokens,
                "context_length": reject.context_length,
                "worker_id": reject.worker_id,
                "limits_version": reject.limits_version,
            },
        }

    def complete(
        self,
        request: dict[str, Any],
        *,
        capabilities: frozenset[str] = frozenset({"navigation"}),
        timeout: float | None = None,
        worker_id: str | None = None,
        affinity: str | None = None,
        task_class: str | None = None,
        client: Client | None = None,
        priority: str | None = None,
        deadline_ms: int | None = None,
        attempt: int = 1,
        previous_request: str | None = None,
        reasoning_profile: str | None = None,
        cancel: threading.Event | None = None,
        on_stream_start: Callable[[dict[str, Any]], None] | None = None,
        on_stream_chunk: Callable[[dict[str, Any]], None] | None = None,
        stream_timing: dict[str, Any] | None = None,
        trace_context: TraceContext | None = None,
        cache_headers: dict[str, str] | None = None,
        cais_requirement: "cais_policy.CaisRequirement | None" = None,
    ) -> dict[str, Any]:
        # The public correlation ID can be reused by simultaneous callers.
        cancel = cancel or threading.Event()
        entry = {"cancel": cancel, "cancel_reason": None}
        with self._inflight_lock:
            self._inflight[id(entry)] = entry
        try:
            return self._complete_tracked(
                request, entry, capabilities=capabilities, timeout=timeout, worker_id=worker_id,
                affinity=affinity, task_class=task_class, client=client, priority=priority, deadline_ms=deadline_ms,
                attempt=attempt, previous_request=previous_request, reasoning_profile=reasoning_profile,
                cancel=cancel, on_stream_start=on_stream_start, on_stream_chunk=on_stream_chunk,
                stream_timing=stream_timing, trace_context=trace_context, cache_headers=cache_headers,
                cais_requirement=cais_requirement,
            )
        finally:
            with self._inflight_lock:
                self._inflight.pop(id(entry))

    def _complete_tracked(
        self, request: dict[str, Any], entry: dict[str, Any], *,
        capabilities: frozenset[str], timeout: float | None, worker_id: str | None,
        affinity: str | None, task_class: str | None, client: Client | None, priority: str | None,
        deadline_ms: int | None, attempt: int, previous_request: str | None, reasoning_profile: str | None,
        cancel: threading.Event, on_stream_start: Callable[[dict[str, Any]], None] | None,
        on_stream_chunk: Callable[[dict[str, Any]], None] | None, stream_timing: dict[str, Any] | None,
        trace_context: TraceContext | None, cache_headers: dict[str, str] | None,
        cais_requirement: "cais_policy.CaisRequirement | None",
    ) -> dict[str, Any]:
        if request.get("reasoning_effort") in ("none", "minimal"):
            reasoning_profile = "off"
        trace_context = trace_context or TraceContext.new_root()
        t0_ns = time.time_ns()
        timeout = self.upstream_timeout if timeout is None else timeout
        request_id = request.get("request_id") or str(uuid.uuid4())
        client_id = client.client_id if client else "default"
        if type(request.get("n", 1)) is not int or request.get("n", 1) != 1:
            return {"status": "unsupported", "failure_class": "unsupported_feature", "request_id": request_id,
                    "http_status": 422, "message": "this gateway contract supports n=1 only"}
        self.metrics.inference_requests_total.inc(status="received")
        if self.shutting_down.is_set():
            return {"status": "unavailable", "failure_class": "gateway_restarting", "request_id": request_id,
                    "http_status": 503, "retry_after": 15, "message": "gateway is restarting; retry shortly",
                    "trace_context": trace_context}

        # Enterprise inline DLP & prompt guardrails
        if self.guardrails is not None:
            guard_result = self.guardrails.inspect(request)
            if guard_result.rejected:
                self.metrics.guardrail_violations_total.inc(
                    direction="ingress",
                    action="reject",
                    violation_type=guard_result.violation_type or "unknown",
                )
                self.evidence.append(
                    "guardrail_violation",
                    request_id=request_id,
                    client_id=client_id,
                    violation_type=guard_result.violation_type,
                    reason=guard_result.reason,
                    trace_id=trace_context.trace_id,
                    span_id=trace_context.span_id,
                )
                return {
                    "status": "rejected",
                    "failure_class": "guardrail_violation",
                    "request_id": request_id,
                    "http_status": 400,
                    "message": f"Request blocked by security guardrails: {guard_result.reason}",
                    "details": {"violation_type": guard_result.violation_type},
                    "trace_context": trace_context,
                }
            if guard_result.redacted and guard_result.sanitized_request is not None:
                self.metrics.guardrail_violations_total.inc(
                    direction="ingress",
                    action="redact",
                    violation_type=guard_result.violation_type or "unknown",
                )
                request = guard_result.sanitized_request
            if guard_result.flagged:
                self.metrics.guardrail_violations_total.inc(
                    direction="ingress",
                    action="flag",
                    violation_type=guard_result.violation_type or "unknown",
                )
                self.evidence.append(
                    "guardrail_flagged",
                    request_id=request_id,
                    client_id=client_id,
                    violation_type=guard_result.violation_type,
                    reason=guard_result.reason,
                    trace_id=trace_context.trace_id,
                    span_id=trace_context.span_id,
                )

        messages = request.get("messages")
        if not isinstance(messages, list) or not messages:
            self.metrics.inference_requests_total.inc(status="rejected")
            self.metrics.scheduler_admission_backpressure_total.inc(reason="request_shape")
            return {"status": "rejected", "failure_class": "request_shape", "request_id": request_id,
                    "trace_context": trace_context}

        # Normalize omitted/null/empty models before RBAC and all downstream sizing/routing.
        raw_public_model = request.get("model")
        public_model = effective_model_id(raw_public_model)
        model_defaulted = public_model != raw_public_model
        if model_defaulted:
            request = {**request, "model": public_model}
        # Model-level RBAC & Quotas
        estimate = _conservative_prompt_estimate(request)
        failure = failures.current.get()
        if failure:
            failure.estimated_tokens = estimate
        if client is not None:
            if not client.permits_model(public_model):
                self.evidence.append(
                    "authorization_rejected",
                    request_id=request_id,
                    client_id=client_id,
                    failure_class="model_forbidden",
                    model=public_model,
                    trace_id=trace_context.trace_id,
                    span_id=trace_context.span_id,
                )
                return {
                    "status": "forbidden",
                    "failure_class": "model_forbidden",
                    "request_id": request_id,
                    "http_status": 403,
                    "message": f"client {client_id!r} is not authorized for model {public_model!r}",
                    "trace_context": trace_context,
                }
            if client.max_context_tokens is not None and estimate > client.max_context_tokens:
                self.evidence.append(
                    "admission_rejected",
                    request_id=request_id,
                    client_id=client_id,
                    failure_class="context_limit_exceeded",
                    trace_id=trace_context.trace_id,
                    span_id=trace_context.span_id,
                )
                return {
                    "status": "rejected",
                    "failure_class": "context_limit_exceeded",
                    "request_id": request_id,
                    "http_status": 400,
                    "message": f"request prompt tokens ({estimate}) exceed client limit ({client.max_context_tokens})",
                    "trace_context": trace_context,
                }

        last = (request.get("messages") or [{}])[-1]
        if priority is None and (task_class in ("subagent", "batch", "background") or
                                 isinstance(last, dict) and last.get("role") in ("tool", "function", "function_call_output")):
            priority = "batch"

        # R6 quotas, R2 priority (monotonic), R7 deadline
        clamped_fields: list[str] = []
        if client is not None:
            try:
                self.registry_clients_admit(client, model=public_model)
            except QuotaExceeded as error:
                if self.tracer is not None:
                    self.tracer.record_span(Span("admission", trace_context.trace_id, os.urandom(8).hex(), trace_context.span_id, attributes={"status": "REJECTED", "code": "quota_exceeded"}, status_code=2, status_message=str(error)))
                self.metrics.admission_rejections_total.inc(code="quota_exceeded", pool="-")
                self.evidence.append("admission_rejected", request_id=request_id, client_id=client_id, failure_class="quota_exceeded",
                                     trace_id=trace_context.trace_id, span_id=trace_context.span_id)
                return {"status": "limited", "failure_class": "quota_exceeded", "request_id": request_id, "http_status": 429,
                        "retry_after": error.retry_after, "message": str(error), "trace_context": trace_context}
            priority, was_clamped = clamp_priority(priority, client, PRIORITIES)
            if was_clamped:
                clamped_fields.append("priority")
        elif priority not in PRIORITIES:
            priority = "interactive"

        compress = next((v.lower() for k, v in (cache_headers or {}).items()
                         if k.lower() == "x-aihost-compress-tool-outputs"), None)
        automatic = public_model == "engineering/auto" and compress is None
        if ((automatic or compress == "true") and not worker_id and cais_requirement is None
                and not cancel.is_set() and self.router is not None and "engineering/fast" in self.router.alias_specs
                and (client is None or (client.permits_model("engineering/fast") and
                                        (client.permits_pool("ornith15") or client.permits_pool("minicpm5"))))):
            started = time.monotonic()
            remaining = min(timeout, deadline_ms / 1000) if deadline_ms is not None else timeout

            def summarize(helper: dict[str, Any]) -> dict[str, Any]:
                budget = min(5.0, remaining / 3)
                if budget < 0.1 or cancel.is_set():
                    return {}
                # Use normal guardrails, quotas and admission. Do not overwrite the parent trace.
                token = failures.current.set(failures.FailureContext(failure.route) if failure else None)
                try:
                    return self.complete(helper, client=client, timeout=budget, deadline_ms=int(budget * 1000),
                                         cancel=cancel, priority="batch", reasoning_profile="off")
                finally:
                    failures.current.reset(token)

            updated = compact_history(messages, automatic=automatic, explicit=compress == "true", dispatch=summarize)
            if updated is not messages:
                messages = updated
                request = {**request, "messages": messages}
                estimate = _conservative_prompt_estimate(request)
            elapsed = time.monotonic() - started
            timeout = max(0.001, timeout - elapsed)
            if deadline_ms is not None:
                deadline_ms = max(0, deadline_ms - int(elapsed * 1000))

        session_key = _session_key(messages, client_id, affinity) if public_model == "engineering/auto" else None
        sticky = self._sessions.get(session_key) if session_key else None
        affinity_key = _affinity_key(request, affinity)
        prior_outcome = self.previous_outcome(previous_request, client_id)
        # Deterministic Response Cache lookup
        cache_key = None
        # Never serve a qualified request from cache: the entry may predate a suspension or revocation.
        explicit_reasoning = (reasoning_profile not in (None, "off")
                              or request.get("reasoning_effort") not in (None, "none", "minimal"))
        if cais_requirement is None and not explicit_reasoning and self.cache is not None \
                and self.cache.is_cacheable(request, cache_headers):
            identities = [{k: w.get(k) for k in (
                "worker_id", "revision", "artifact_digest", "runtime_image_digest",
                "model_id", "public_model_id", "context_limit", "reasoning_budget", "pool",
                "role", "remote_gateway_worker_id", "remote_model_id",
            )} for w in self.registry.snapshot()]
            cache_key = self.cache.compute_key(request, public_model, reasoning_profile, scope={
                "attempt": attempt, "previous_outcome": prior_outcome, "affinity": affinity_key or request_id,
                "session_tier": sticky if sticky in ("deep", "loom") else None,
                "runtime": self._cache_namespace, "client": client_id, "worker": worker_id,
                "client_context_limit": client.max_context_tokens if client else None,
                "client_allowed_pools": sorted(client.allowed_pools) if client and client.allowed_pools is not None else None,
                "capabilities": sorted(capabilities), "task_class": task_class,
                "identities": sorted(identities, key=lambda w: w["worker_id"]),
            })
            metadata: dict[str, Any] = {}
            cached_resp = self.cache.get(cache_key, metadata=metadata)
            if cached_resp is not None:
                self.metrics.gateway_cache_hits_total.inc(model=self._bounded_model_label(public_model))
                self.metrics.inference_requests_total.inc(status="cached")
                headers = {
                    **metadata["headers"],
                    "X-AIHost-Cache": "HIT",
                    "X-Request-ID": request_id,
                }
                if public_model == "engineering/auto":
                    headers["X-AIHost-Routed-Model"] = cached_resp["model"]
                    headers["X-AIHost-Route-Reason"] = "cache_hit"
                if trace_context is not None:
                    headers.update(trace_context.to_headers())
                self.evidence.append(
                    "cache_hit",
                    request_id=request_id,
                    client_id=client_id,
                    model=public_model,
                    cache_key=cache_key,
                    trace_id=trace_context.trace_id if trace_context else None,
                    span_id=trace_context.span_id if trace_context else None,
                )
                self._remember(request_id, {**metadata["served"], "client_id": client_id, "outcome": None})
                if self.tracer is not None:
                    self.tracer.record_span(Span("cache", trace_context.trace_id, os.urandom(8).hex(), trace_context.span_id, attributes={"aihost.cache.status": "HIT", "model": public_model or "unknown"}))
                    self.tracer.record_span(Span("request", trace_context.trace_id, trace_context.span_id, trace_context.parent_span_id, start_time_ns=t0_ns, end_time_ns=time.time_ns(), attributes={"gen_ai.system": "aihost", "client.id": client_id, "aihost.cache.status": "HIT", "status": "ok"}, kind=2))
                return {
                    "status": "ok",
                    "request_id": request_id,
                    "response": cached_resp,
                    "route": {"rule_id": "cache", "pool": "cache", "worker_id": "cache", "fallback_used": False},
                    "headers": headers,
                    "trace_context": trace_context,
                    "cached": True,
                }
            else:
                self.metrics.gateway_cache_misses_total.inc(model=self._bounded_model_label(public_model))
                if self.tracer is not None:
                    self.tracer.record_span(Span("cache", trace_context.trace_id, os.urandom(8).hex(), trace_context.span_id, attributes={"aihost.cache.status": "MISS", "model": public_model or "unknown"}))
        else:
            if self.tracer is not None:
                self.tracer.record_span(Span("cache", trace_context.trace_id, os.urandom(8).hex(), trace_context.span_id, attributes={"aihost.cache.status": "BYPASS", "model": public_model or "unknown"}))

        if self.tracer is not None:
            self.tracer.record_span(Span("admission", trace_context.trace_id, os.urandom(8).hex(), trace_context.span_id, attributes={"status": "ADMITTED", "priority": priority}))
        deadline = None
        if deadline_ms is not None:
            deadline = time.monotonic() + max(0, deadline_ms) / 1000.0
            timeout = min(timeout, max(0.001, deadline_ms / 1000.0))

        include_candidates = False
        policy = reasoning_policy.RoutePolicy()
        decision: RouteDecision | None = None
        counts: dict[str, int | None] = {}
        cais_eval: cais_policy.CaisEvaluation | None = None
        cais_by_worker: dict[str, cais_policy.Candidate] = {}
        if cais_requirement is not None:
            # Qualification is a hard eligibility gate evaluated before (and instead of) the rule table: rules, canary,
            # shadow and alias fallbacks cannot add a worker the evaluation did not admit.
            reasoning_profile = None  # the qualification fixes the reasoning policy it was evidenced under
            cais_started = time.perf_counter()
            cais_eval = self._cais_evaluate(cais_requirement, public_model, worker_id, estimate, client)
            if self.metrics is not None and hasattr(self.metrics, "cais_decision_seconds"):
                self.metrics.cais_decision_seconds.observe(time.perf_counter() - cais_started)
            if cais_eval.failure_class:
                return self._cais_deny(request_id, client_id, cais_eval, trace_context)
            cais_by_worker = {c.worker_id: c for c in cais_eval.candidates}
            pools = [None]
            route = {"rule_id": "cais", "pool": None, "fallback_used": False,
                     "reason": f"capability {cais_requirement.capability!r} (decision {cais_eval.decision_id})"}
        elif worker_id:
            if client is not None and not client.permits_worker_pinning():
                return {"status": "forbidden", "failure_class": "worker_pin_forbidden", "request_id": request_id,
                        "http_status": 403, "message": "worker pinning requires admin or qualification scope",
                        "trace_context": trace_context}
            pinned = self.registry.record(worker_id)
            if pinned is None or not pinned.eligible(capabilities, 0, 1):
                return self._capability_reject(request_id, client_id)
            if client is not None:
                if pinned.role == "candidate" and not client.permits_candidate_pinning():
                    return {"status": "forbidden", "failure_class": "worker_pin_forbidden",
                            "request_id": request_id, "http_status": 403,
                            "message": "candidate worker pinning requires qualification scope",
                            "trace_context": trace_context}
                if not client.permits_pool(pinned.pool):
                    return {"status": "forbidden", "failure_class": "pool_forbidden", "request_id": request_id,
                            "http_status": 403, "message": f"client {client_id!r} is not authorized for pool {pinned.pool!r}",
                            "trace_context": trace_context}
                if not client.permits_model(pinned.public_model_id):
                    return {"status": "forbidden", "failure_class": "model_forbidden", "request_id": request_id,
                            "http_status": 403,
                            "message": f"client {client_id!r} is not authorized for pinned worker model {pinned.public_model_id!r}",
                            "trace_context": trace_context}
            pools: list[str | None] = [pinned.pool]
            route: dict[str, Any] = {"rule_id": "pinned", "pool": pinned.pool, "fallback_used": False, "reason": "explicit worker pin"}
            include_candidates = True
        elif self.router is not None:
            # Fast local GPU 0 inference always disables thinking, independent of the eventual route policy.
            # Reuse even a timeout in this dispatch so admission cannot pay the deadline twice.
            if (public_model == "engineering/auto"
                    and (reasoning_profile == "off" or (reasoning_profile is None and request.get("reasoning_effort") is None))):
                for fast_pool in ("ornith15", "minicpm5"):
                    if client is not None and not client.permits_pool(fast_pool):
                        continue
                    fast_candidates = self._eligible(fast_pool, capabilities, None, frozenset(), False, set())
                    if not fast_candidates:
                        continue
                    for candidate in fast_candidates:
                        engine = self.capacity.engines.get(candidate.worker_id)
                        if isinstance(engine, LlamaCppAdapter) and engine.engine == "llama.cpp" and not candidate.remote_gateway_worker_id:
                            prompt = self._prepare_prompt(request, candidate, policy, reasoning_profile)
                            exact = engine.count_prompt(prompt.request)
                            counts[candidate.worker_id] = exact
                            if exact is not None:
                                estimate = exact
                            break
                    break
            decision = self.router.decide(model=public_model, task_class=task_class, has_tools=bool(request.get("tools")),
                                          prompt_tokens=estimate, attempt=attempt,
                                          reasoning_effort="high" if reasoning_profile == "max" else (
                                              reasoning_profile if public_model == "engineering/auto" else None),
                                          previous_outcome=prior_outcome,
                                          request=request, pool_load=self._pool_load_snapshot())
            if getattr(decision, "complexity", None) is not None:
                self.metrics.requests_by_complexity_tier_total.inc(tier=decision.complexity.tier)
            if client is not None and not client.permits_pool(decision.pool):
                return {"status": "forbidden", "failure_class": "pool_forbidden", "request_id": request_id,
                        "http_status": 403, "message": f"client {client_id!r} is not authorized for pool {decision.pool!r}",
                        "trace_context": trace_context}
            if decision.scope == "qualification":
                if client is not None and "qualification" not in client.scopes:
                    self.evidence.append("routing_rejected", request_id=request_id, client_id=client_id, failure_class="scope",
                                         route_rule=decision.rule_id, trace_id=trace_context.trace_id, span_id=trace_context.span_id)
                    return {"status": "forbidden", "failure_class": "scope", "request_id": request_id, "http_status": 403,
                            "message": f"model {public_model!r} requires the qualification scope",
                            "trace_context": trace_context}
                include_candidates = True
            policy = decision.policy
            # Keep auto opt-in for thinking. Plain requests must still work on non-reasoning peers.
            if decision.rule_id.startswith("engineering-auto") and not explicit_reasoning:
                reasoning_profile = "off"
            pools = list(decision.pools)
            reason_code = ("least_busy_load_unavailable" if decision.strategy == "least_busy"
                           and "load_unavailable" in decision.reason else
                           "least_busy_selected" if decision.strategy == "least_busy" else
                           "strategy_selected")
            route = {"rule_id": decision.rule_id, "pool": decision.pool, "fallback_used": False,
                     "reason": decision.reason, "strategy": decision.strategy, "reason_code": reason_code}
            if decision.canary and _split_hit(affinity_key or request_id, decision.canary[1]):
                pools = [decision.canary[0], *pools]
                include_candidates = True
                route["canary"] = decision.canary[0]
        else:
            pools = [None]
            route = {"rule_id": "legacy", "pool": None, "fallback_used": False, "reason": "no route table configured"}

        # Fallback and canary pools require the same authority as the preferred pool.
        if client is not None:
            pools = [pool for pool in pools if client.permits_pool(pool)]

        reasoning_requested = (cais_eval is None and policy.mode == "on" and reasoning_profile != "off")
        explicit_reasoning = (reasoning_profile not in (None, "off")
                              or request.get("reasoning_effort") not in (None, "none", "minimal"))
        if explicit_reasoning and policy.mode != "on":
            return {"status": "unsupported", "failure_class": "unsupported_feature", "request_id": request_id,
                    "http_status": 422, "message": "the selected route policy does not permit reasoning"}
        reasoning_requested = reasoning_requested or explicit_reasoning
        try:
            needs = capability_requirements(request, reasoning_requested=reasoning_requested)
        except (TypeError, ValueError, AttributeError):
            return {"status": "rejected", "failure_class": "invalid_request", "request_id": request_id,
                    "http_status": 400, "message": "chat request has an invalid semantic field shape"}
        if reasoning_profile is not None and reasoning_profile not in reasoning_policy.PROFILES:
            return {"status": "rejected", "failure_class": "invalid_reasoning_profile", "request_id": request_id,
                    "http_status": 400, "message": f"unknown reasoning profile {reasoning_profile!r}"}

        auto = decision is not None and decision.rule_id.startswith("engineering-auto")
        if auto:
            affinity_key = _hash([client_id, decision.rule_id, affinity_key])
            pools, route["auto_reason"] = self._auto_order(pools, decision, sticky)
        missing: set[str] = set()
        context_reject: _ContextReject | None = None
        context_window_reject: _ContextWindowReject | None = None
        pool_context_ceilings = self._route_context_ceilings(pools, request)
        high_context_ceiling = max(pool_context_ceilings.values(), default=0)
        fallback_context_ceiling = max(
            (value for value in pool_context_ceilings.values() if value < high_context_ceiling), default=0)
        high_context_unavailable = False
        any_candidate = False
        excluded: set[str] = set()
        retried = False
        retry_failure = None
        index = 0
        admitted_pools: set[str] = set()
        while index < len(pools):
            pool = pools[index]
            ordered_all = self._eligible(pool, capabilities,
                                         public_model if (pool is None and worker_id is None and cais_eval is None
                                                          and not (self.router is None and model_defaulted)) else None,
                                         needs, include_candidates or (pool is not None and route.get("canary") == pool), missing,
                                         pinned_worker_id=worker_id)
            if cais_eval is not None:
                ordered_all = [w for w in ordered_all if w.worker_id in cais_by_worker]
            if client is not None:
                ordered_all = [w for w in ordered_all if client.permits_pool(w.pool)]
            if worker_id:
                ordered_all = [w for w in ordered_all if w.worker_id == worker_id]
            ordered_all = [w for w in ordered_all if w.worker_id not in excluded]
            if not ordered_all:
                if (pool_context_ceilings.get(pool, 0) == high_context_ceiling
                        and high_context_ceiling > fallback_context_ceiling > 0):
                    high_context_unavailable = True
                index += 1
                continue
            if auto:
                fitting, context_rejected = self._filter_context_fit_candidates(
                    ordered_all, request, estimate, policy, reasoning_profile,
                    cais_by_worker if cais_eval is not None else {}, counts)
                if context_rejected:
                    sample = max(context_rejected, key=lambda item: (item[1], item[3] + item[2]))
                    max_context = max(item[1] for item in context_rejected)
                    max_effective = max(item[2] for item in context_rejected)
                    prompt_tokens = max(item[3] for item in context_rejected)
                    token_source = sample[4]
                    state = self.capacity.state(sample[0].worker_id)
                    limits_version = state.limits_version if state is not None else "unknown"
                    required_tokens = prompt_tokens + max_effective
                    context_window_reject = _ContextWindowReject(
                        prompt_tokens=prompt_tokens,
                        prompt_count_source=token_source,
                        effective_max_tokens=max_effective,
                        required_tokens=required_tokens,
                        available_fallback_context=max_context,
                        context_length=max_context,
                        worker_id=sample[0].worker_id,
                        limits_version=limits_version,
                    )
                    asked = [value for key in ("max_tokens", "max_completion_tokens")
                             if isinstance(value := request.get(key), int)
                             and not isinstance(value, bool) and value > 0]
                    context_reject = _ContextReject(
                        prompt_tokens=prompt_tokens,
                        token_source=token_source,
                        context_length=max_context,
                        requested=min(asked) if asked else None,
                        available=max(0, max_context - prompt_tokens - SAFETY_MARGIN_TOKENS),
                        worker_id=sample[0].worker_id,
                        limits_version=limits_version,
                        minimum=AUTO_MIN_HEADROOM,
                    )
                ordered_all = fitting
            if not ordered_all:
                index += 1
                continue
            any_candidate = True
            if cais_eval is not None:
                ordered = sorted(ordered_all, key=lambda w: cais_by_worker[w.worker_id].rank_key)
            else:
                ordered = self.registry.prefer(ordered_all, affinity_key, public_model if pool is None else pool)
            plan = self._plan(request, ordered[0], self._cais_route_policy(cais_by_worker, ordered[0], policy),
                              reasoning_profile, counts)
            # A worker-specific count after routing can cross the long-context
            # threshold. Only narrow the authorized fallback list, never add a new pool here.
            if (auto and plan.token_source == "exact" and plan.prompt_tokens > estimate
                    and decision.rule_id != "engineering-auto-long"
                    and (plan.prompt_tokens > 48000 or (decision.rule_id == "engineering-auto"
                         and not decision.intent and sticky not in ("deep", "loom")))):
                sized = self.router.decide(model=public_model, task_class=task_class,
                                           has_tools=bool(request.get("tools")), prompt_tokens=plan.prompt_tokens,
                                           request=request, attempt=attempt)
                if sized.rule_id in ("engineering-auto-long", "engineering-auto-prefill"):
                    pools = [p for p in sized.pools if p in pools[index:]]
                    if sticky in ("deep", "loom"):
                        if sticky == sized.pool:
                            pools, route["auto_reason"] = self._auto_order(pools, sized, sticky)
                        else:
                            # The sized rule's primary pool leads; the session tier remains the first fallback.
                            primary = [p for p in pools if p == sized.pool]
                            rest = sorted((p for p in pools if p != sized.pool),
                                          key=lambda p: (p != sticky, -_SessionTiers.ranks.get(p, -1)))
                            pools = primary + rest
                            route["auto_reason"] = "session_sticky"
                    elif route["auto_reason"] != "intent_debug_review":
                        route["auto_reason"] = "long_context" if sized.rule_id == "engineering-auto-long" else "prefill"
                    index = 0
                    decision, policy = sized, sized.policy
                    route.update(rule_id=sized.rule_id, pool=sized.pool, reason=sized.reason)
                    continue
            if isinstance(plan, _ContextReject):
                context_reject = plan  # fit-checked fallback: a later pool may have a larger window
                effective_max = self._effective_max_tokens(
                    request, ordered[0], self._cais_route_policy(cais_by_worker, ordered[0], policy),
                    reasoning_profile)
                context_window_reject = _ContextWindowReject(
                    prompt_tokens=plan.prompt_tokens,
                    prompt_count_source=plan.token_source,
                    effective_max_tokens=effective_max,
                    required_tokens=plan.prompt_tokens + effective_max,
                    available_fallback_context=plan.context_length,
                    context_length=plan.context_length,
                    worker_id=plan.worker_id,
                    limits_version=plan.limits_version,
                )
                if auto:
                    route["auto_reason"] = "context_fit"
                index += 1
                continue
            pool_is_high_context = (
                pool_context_ceilings.get(pool, 0) == high_context_ceiling
                and high_context_ceiling > fallback_context_ceiling > 0)
            if pool_is_high_context:
                load = self._pool_load_snapshot().get(pool) if pool is not None else None
                pool_busy = bool(
                    load and load.get("capacity") and isinstance(load.get("active"), int)
                    and load["active"] >= load["capacity"])
                if pool_busy:
                    fallback_fits = self._request_fits_route_fallback(
                        request=request, estimated_input_tokens=estimate, policy=policy,
                        profile=reasoning_profile, pools=pools, skip_pool=pool, capabilities=capabilities,
                        needs=needs, include_candidates=include_candidates, public_model=public_model,
                        worker_id=worker_id, client=client, excluded=excluded, cais_by_worker=cais_by_worker,
                        cais_eval=cais_eval, route=route, model_defaulted=model_defaulted,
                    )
                    if fallback_fits:
                        if auto:
                            index += 1
                            continue
                    else:
                        high_context_unavailable = True
                        if context_window_reject is None:
                            effective = self._effective_max_tokens(
                                request, ordered[0],
                                self._cais_route_policy(cais_by_worker, ordered[0], policy)
                                if cais_eval is not None else policy,
                                reasoning_profile)
                            state = self.capacity.state(ordered[0].worker_id)
                            context_window_reject = _ContextWindowReject(
                                prompt_tokens=estimate,
                                prompt_count_source="estimated_conservative",
                                effective_max_tokens=effective,
                                required_tokens=estimate + effective,
                                available_fallback_context=fallback_context_ceiling,
                                context_length=fallback_context_ceiling,
                                worker_id=ordered[0].worker_id,
                                limits_version=state.limits_version if state is not None else "unknown",
                            )
                        return self._reject_context_window(request_id, context_window_reject, client_id)
            # Workers that can take this exact sized request: same served model (same tokenizer, so the count holds)
            # and a window at least as large. Anything else is re-planned only if it ends up being granted.
            planned_state = self.capacity.state(plan.worker.worker_id)
            same_model = [w for w in ordered if w.worker_id == plan.worker.worker_id or (
                planned_state is not None and (s := self.capacity.state(w.worker_id)) is not None
                and s.model_alias == planned_state.model_alias and s.ctx_per_slot >= planned_state.ctx_per_slot)]
            ticket = self.admission.new_ticket(pool or "default", priority=priority, client_id=client_id, deadline=deadline,
                                               context_tokens=plan.prompt_tokens,
                                               max_wait_seconds=(decision.max_queue_wait_ms / 1000.0
                                                                 if decision and decision.max_queue_wait_ms is not None else None))
            if self.shutting_down.is_set():
                return self._cancelled(request_id, client_id, pool, "gateway_shutdown", queued=True)
            ticket.cancelled = cancel

            def still_eligible() -> list[str]:
                current = self._eligible(
                    pool, capabilities,
                    public_model if pool is None and worker_id is None and cais_eval is None
                    and not (self.router is None and model_defaulted) else None,
                    needs, include_candidates or (pool is not None and route.get("canary") == pool), set(),
                    pinned_worker_id=worker_id,
                )
                available = {w.worker_id: w for w in current}
                return [w.worker_id for w in same_model if available.get(w.worker_id) == w]

            try:
                granted_id = self.admission.acquire(ticket, still_eligible)
            except PoolUnavailable:
                if (pool_context_ceilings.get(pool, 0) == high_context_ceiling
                        and high_context_ceiling > fallback_context_ceiling > 0):
                    high_context_unavailable = True
                index += 1
                continue
            except AdmissionCancelled:
                return self._cancelled(request_id, client_id, pool, entry.get("cancel_reason") or
                                       ("gateway_shutdown" if self.shutting_down.is_set() else "client_disconnect"), queued=True)
            except AdmissionRejected as rejection:
                high_context_pool = (
                    pool_context_ceilings.get(pool, 0) == high_context_ceiling
                    and high_context_ceiling > fallback_context_ceiling > 0)
                if rejection.code == "capacity_exhausted" and high_context_pool:
                    high_context_unavailable = True
                    fallback_fits = self._request_fits_route_fallback(
                        request=request, estimated_input_tokens=estimate, policy=policy,
                        profile=reasoning_profile, pools=pools, skip_pool=pool, capabilities=capabilities,
                        needs=needs, include_candidates=include_candidates, public_model=public_model,
                        worker_id=worker_id, client=client, excluded=excluded, cais_by_worker=cais_by_worker,
                        cais_eval=cais_eval, route=route, model_defaulted=model_defaulted,
                    )
                    if not fallback_fits:
                        if context_window_reject is None:
                            effective = self._effective_max_tokens(
                                request, ordered[0],
                                self._cais_route_policy(cais_by_worker, ordered[0], policy)
                                if cais_eval is not None else policy,
                                reasoning_profile) if ordered else 0
                            context_window_reject = _ContextWindowReject(
                                prompt_tokens=estimate,
                                prompt_count_source="estimated_conservative",
                                effective_max_tokens=effective,
                                required_tokens=estimate + effective,
                                available_fallback_context=fallback_context_ceiling,
                                context_length=fallback_context_ceiling,
                                worker_id=worker_id or "none",
                                limits_version="unknown",
                            )
                        return self._reject_context_window(request_id, context_window_reject, client_id)
                if rejection.code == "capacity_exhausted" and decision is not None \
                        and (decision.fallback_on_saturation or sticky in ("deep", "loom") or auto) \
                        and index + 1 < len(pools):
                    self.evidence.append("saturation_fallback", request_id=request_id, client_id=client_id, from_pool=pool)
                    index += 1
                    continue
                self.metrics.admission_rejections_total.inc(code=rejection.code, pool=str(pool))
                self.evidence.append("admission_rejected", request_id=request_id, client_id=client_id,
                                     failure_class=rejection.code, route_pool=pool)
                return {"status": "limited" if rejection.status == 429 else "deadline", "failure_class": rejection.code,
                        "request_id": request_id, "http_status": rejection.status, "retry_after": rejection.retry_after,
                        "message": rejection.message, "route": route}
            worker = next(w for w in same_model if w.worker_id == granted_id)
            if cais_eval is not None:
                # Re-check after queueing: a suspension/revocation/expiry while queued must not be executed, and the
                # worker granted must still BE the qualified profile. The id is registered first, so a suspension
                # landing between this check and dispatch is still seen by cais_enforce_in_flight.
                candidate = cais_by_worker.get(worker.worker_id)
                entry["cais_qualification_id"] = candidate.qualification.qualification_id if candidate else None
                lapsed = (self.cais.admits(candidate, self.registry.record(worker.worker_id), cais_eval.required_context)
                          if candidate is not None else cais_policy.INVALID)
                if lapsed is not None:
                    self.admission.release(worker.worker_id, ok=None, context_tokens=ticket.context_tokens)
                    return self._cais_deny(request_id, client_id, cais_eval, trace_context,
                                           failure_class=_CAIS_LAPSED.get(lapsed, "no_qualified_model"),
                                           message=f"qualification check failed while the request was queued ({lapsed})",
                                           worker_id=worker.worker_id)
            # A grant reserves a slot only. Health, qualification and capacity can change
            # between the last queue callback and the caller receiving that slot.
            try:
                if granted_id not in still_eligible() or self.capacity.state(granted_id) is None:
                    self.admission.release(granted_id, ok=None, context_tokens=ticket.context_tokens)
                    excluded.add(granted_id)
                    continue
                if granted_id != plan.worker.worker_id or not self._plan_limits_current(plan, request):
                    replanned = self._plan(request, worker, self._cais_route_policy(cais_by_worker, worker, policy),
                                           reasoning_profile)
                    if isinstance(replanned, _ContextReject):
                        self.admission.release(granted_id, ok=None, context_tokens=ticket.context_tokens)
                        context_reject = replanned
                        effective_max = self._effective_max_tokens(
                            request, worker,
                            self._cais_route_policy(cais_by_worker, worker, policy)
                            if cais_eval is not None else policy,
                            reasoning_profile)
                        context_window_reject = _ContextWindowReject(
                            prompt_tokens=replanned.prompt_tokens,
                            prompt_count_source=replanned.token_source,
                            effective_max_tokens=effective_max,
                            required_tokens=replanned.prompt_tokens + effective_max,
                            available_fallback_context=replanned.context_length,
                            context_length=replanned.context_length,
                            worker_id=replanned.worker_id,
                            limits_version=replanned.limits_version,
                        )
                        excluded.add(granted_id)
                        continue
                    # Prompt counting may have blocked while the granted worker drained.
                    if granted_id not in still_eligible() or not self._plan_limits_current(replanned, request):
                        self.admission.release(granted_id, ok=None, context_tokens=ticket.context_tokens)
                        excluded.add(granted_id)
                        continue
                    plan = replanned
            except Exception:
                self.admission.release(granted_id, ok=None, context_tokens=ticket.context_tokens)
                raise
            target_pool = pool if pool is not None else worker.pool
            if client is not None and target_pool in client.pool_quotas and target_pool not in admitted_pools:
                try:
                    self.registry_clients_admit(client, pool=target_pool)
                    admitted_pools.add(target_pool)
                except QuotaExceeded as error:
                    self.admission.release(worker.worker_id, ok=None, context_tokens=ticket.context_tokens)
                    self.metrics.admission_rejections_total.inc(code="pool_quota_exceeded", pool=target_pool)
                    self.evidence.append("admission_rejected", request_id=request_id, client_id=client_id, failure_class="pool_quota_exceeded",
                                         trace_id=trace_context.trace_id if trace_context else None, span_id=trace_context.span_id if trace_context else None)
                    return {"status": "limited", "failure_class": "pool_quota_exceeded", "request_id": request_id, "http_status": 429,
                            "retry_after": error.retry_after, "message": str(error), "trace_context": trace_context}
            route_now = {**route, "pool": target_pool, "fallback_used": index > 0 and not route.get("canary")}
            if auto:
                route_now["fallback_used"] = target_pool != decision.pool
                sticky_fallback = sticky in ("deep", "loom") and target_pool != sticky
                if retried:
                    route_now["auto_reason"] = "inflight_failover"
                elif sticky_fallback:
                    route_now["auto_reason"] = "session_sticky_fallback"
                elif index and route_now["auto_reason"] != "context_fit":
                    route_now["auto_reason"] = "eligible_fallback"
                if sticky_fallback:
                    self.evidence.append(
                        "sticky_session_fallback", request_id=request_id, client_id=client_id,
                        route_rule=str(route.get("rule_id")), sticky_pool=sticky,
                        selected_pool=target_pool, worker_id=worker.worker_id,
                    )
            if decision is not None and decision.breaker_failover and not route.get("canary"):
                route_now["fallback_used"] = True
            stream_start = on_stream_start
            if cais_eval is not None and on_stream_start is not None:
                # Streamed headers leave before generation ends, so the qualification identity travels with them.
                cais_headers = self._cais_headers(cais_eval, cais_by_worker.get(worker.worker_id), worker)

                def stream_start(meta: dict[str, Any], _inner=on_stream_start, _extra=cais_headers) -> None:
                    _inner({**meta, "headers": {**(meta.get("headers") or {}), **_extra}})
            if failure:
                failure.routed_model = worker.public_model_id
                failure.worker_id = worker.worker_id
                failure.estimated_tokens = plan.prompt_tokens
                failure.recorded_status = None
            outcome = self._dispatch(request_id, plan, route_now, client, client_id, priority, timeout, cancel, entry,
                                     clamped_fields, deadline, decision, request, stream_start, on_stream_chunk,
                                     ticket=ticket, stream_timing=stream_timing, trace_context=trace_context,
                                     t0_ns=t0_ns)
            if auto:
                # A provider can reject a request before sending any stream metadata.
                outcome.setdefault("headers", {}).update({
                    "X-AIHost-Routed-Model": worker.public_model_id,
                    "X-AIHost-Route-Reason": route_now["auto_reason"],
                })
            if failure and outcome.get("status") in ("blocked", "retry"):
                code = outcome.get("failure_class", "upstream_error")
                failure.record(outcome.get("http_status") or (504 if code == "timeout" else 502), code)
            if outcome.pop("_failover", False) and auto and not retried and not cancel.is_set():
                retry_failure = outcome
                # A peer may have an exact count while local tokenizers only estimate.
                if worker.pool == "loom" and plan.prompt_tokens > 65536:
                    return outcome
                if deadline is not None:
                    timeout = min(timeout, deadline - time.monotonic())
                    if timeout <= 0:
                        return self._cancelled(request_id, client_id, pool, "deadline", queued=False)

            if (retry_failure or outcome.get("status") == "retry") and not retried:
                retried = True
                excluded.add(worker.worker_id)
                self.metrics.retries_total.inc(reason=outcome.get("failure_class", "pre_generation"))
                continue  # same pool first (other workers), then fallbacks
            if outcome.get("status") == "retry":
                outcome = {"status": "blocked", "failure_class": "provider", "request_id": request_id}
            if cais_eval is not None and outcome.get("status") == "ok" and not request.get("stream") and (
                    entry.get("cancel_reason") == "qualification_revoked"
                    or self.cais.still_effective(entry.get("cais_qualification_id") or "") is not None):
                # An adapter that cannot be cancelled ran to completion after the qualification was withdrawn: the
                # answer is withheld rather than delivered under a qualification that no longer holds.
                outcome = self._cancelled(request_id, client_id, pool, "qualification_revoked", queued=False)
            if cais_eval is not None:
                self._cais_annotate(outcome, cais_eval, cais_by_worker.get(worker.worker_id), worker, request_id,
                                    client_id)
            if outcome.get("status") == "ok":
                if auto and session_key:
                    self._sessions.record(session_key, worker.pool)
                elif affinity_key and worker:
                    self._worker_prefix_affinity[affinity_key] = worker.worker_id
                    if len(self._worker_prefix_affinity) > 1024:
                        self._worker_prefix_affinity.popitem(last=False)
                if cache_key and self.cache is not None and not request.get("stream"):
                    resp_obj = outcome.get("response")
                    if isinstance(resp_obj, dict):
                        self.cache.set(
                            cache_key,
                            resp_obj,
                            metadata={
                                "headers": {k: v for k, v in outcome.get("headers", {}).items()
                                            if k.startswith("X-AIHost-")},
                                "served": {"rule": str(route_now["rule_id"]), "pool": str(target_pool or worker.pool),
                                           "model": worker.model_id, "worker_id": worker.worker_id,
                                           "artifact": worker.artifact_digest},
                            },
                            request=request,
                            model_id=public_model,
                            reasoning_effort=reasoning_profile,
                        )
                        self.metrics.gateway_cache_entries.set(self.cache.size())
                outcome.setdefault("headers", {})
                if "X-AIHost-Cache" not in outcome["headers"]:
                    outcome["headers"]["X-AIHost-Cache"] = "MISS" if cache_key else "BYPASS"
            return outcome

        if context_window_reject is not None and high_context_unavailable:
            return self._reject_context_window(request_id, context_window_reject, client_id)
        if worker_id and not any_candidate and route.get("rule_id") == "pinned":
            self.metrics.scheduler_dispatch_decisions_total.inc(worker_id="none", decision="rejected_unavailable")
            self.metrics.inference_completions_total.inc(worker_id="none", outcome="failed", failure_class="worker_unavailable")
            self.evidence.append("routing_rejected", request_id=request_id, client_id=client_id,
                                 failure_class="worker_unavailable", worker_id=worker_id)
            return {"status": "blocked", "failure_class": "worker_unavailable", "request_id": request_id,
                    "http_status": 503, "message": f"pinned worker {worker_id!r} is unavailable", "route": route,
                    "trace_context": trace_context}
        if retry_failure:
            return retry_failure
        if context_reject is not None:
            return self._reject_context(request_id, context_reject, client_id)
        if cais_eval is not None:
            failure = "worker_unavailable"
            if not any_candidate and missing:
                failure = "policy_denied"  # qualified profiles exist but lack an API feature this request needs
            return self._cais_deny(request_id, client_id, cais_eval, trace_context, failure_class=failure,
                                   message=("qualified execution profiles exist but none is currently healthy and "
                                            "admissible" if failure == "worker_unavailable" else
                                            f"qualified workers lack required features: {sorted(missing)}"))
        if not any_candidate and missing:
            self.metrics.scheduler_dispatch_decisions_total.inc(worker_id="none", decision="rejected_capability")
            self.metrics.inference_completions_total.inc(worker_id="none", outcome="rejected", failure_class="capability")
            self.evidence.append("routing_rejected", request_id=request_id, client_id=client_id,
                                 failure_class="capability_unsupported", missing=sorted(missing))
            return {"status": "unsupported", "failure_class": "capability_unsupported", "request_id": request_id,
                    "http_status": 422, "missing_capabilities": sorted(missing),
                    "message": f"no reachable worker provides: {', '.join(sorted(missing))}"}
        if decision is not None:
            maintenance = False
            if decision.pinned_alias:
                members = {w["worker_id"] for w in self.registry.snapshot()
                           if w["pool"] == decision.pool and w["role"] != "candidate" and w["status"] != "stopped"}
                maintenance = decision.in_maintenance(members, set(self.admission.drained()))
            failure = "pool_maintenance" if maintenance else "pool_unavailable"
            self.metrics.scheduler_dispatch_decisions_total.inc(worker_id="none", decision="rejected_pool_unavailable")
            self.metrics.inference_completions_total.inc(worker_id="none", outcome="failed", failure_class="pool_unavailable")
            self.evidence.append("routing_rejected", request_id=request_id, client_id=client_id, failure_class=failure,
                                 route_rule=decision.rule_id, route_pools=list(decision.pools))
            if maintenance:
                return {"status": "unavailable", "failure_class": failure, "request_id": request_id,
                        "http_status": 503, "retry_after": 30, "route": route,
                        "message": "The requested model is drained for maintenance."}
            return {"status": "blocked", "failure_class": "pool_unavailable", "request_id": request_id,
                    "message": f"No healthy worker is available in pool(s) {list(decision.pools)} (rule '{decision.rule_id}').",
                    "route": {"rule_id": decision.rule_id, "pool": decision.pool, "fallback_used": False, "reason": decision.reason}}
        return self._capability_reject(request_id, client_id)

    # ================================================================== capability-aware scheduling (docs/design/07)
    def _cais_evaluate(self, requirement: "cais_policy.CaisRequirement", public_model: str | None,
                       worker_id: str | None, estimate: int, client: Client | None) -> "cais_policy.CaisEvaluation":
        workers = [w for w in (self.registry.record(r["worker_id"]) for r in self.registry.snapshot()) if w is not None]
        # An explicit pin, alias or served model name narrows the choice; it never widens it. Only an omitted model
        # or the explicit any-model name lets CAIS choose among every qualified profile; any other name that resolves
        # to nothing is denied (policy_denied) rather than silently served by some other model.
        restrict: set[str] | None = None
        if worker_id:
            restrict = {worker_id}
        elif public_model and self.router is not None and public_model in self.router.alias_specs:
            pool = self.router.alias_specs[public_model].pool
            restrict = {w.worker_id for w in workers if w.pool == pool}
        elif public_model and any(w.public_model_id == public_model for w in workers):
            restrict = {w.worker_id for w in workers if w.public_model_id == public_model}
        elif public_model and public_model not in cais_policy.ANY_MODEL:
            restrict = set()
        if client is not None:
            permitted = {w.worker_id for w in workers if client.permits_pool(w.pool)}
            restrict = permitted if restrict is None else restrict & permitted
        latency = {}
        tracker = getattr(self.router, "latency_tracker", None) if self.router is not None else None
        if tracker is not None:
            latency = {wid: m["ewma_duration_ms"] for wid, m in tracker.snapshot()["workers"].items()}
        if self.cais is None:
            service = cais_policy.CaisService("off", None, None)
            return service.evaluate(requirement, [], required_context=estimate)
        return self.cais.evaluate(requirement, workers, required_context=estimate, restrict_to=restrict,
                                  latency_ms=latency)

    @staticmethod
    def _cais_route_policy(by_worker: dict[str, "cais_policy.Candidate"], worker: WorkerRecord,
                           default: reasoning_policy.RoutePolicy) -> reasoning_policy.RoutePolicy:
        candidate = by_worker.get(worker.worker_id)
        if candidate is None:
            return default
        return reasoning_policy.RoutePolicy.from_config(candidate.qualification.reasoning or None)

    def _cais_metric(self, capability: str, result: str) -> None:
        if self.metrics is None or not hasattr(self.metrics, "cais_requests_total"):
            return
        snapshot = self.cais.snapshot if self.cais is not None else None
        known = snapshot is not None and snapshot.catalog is not None and capability in snapshot.catalog.capabilities
        self.metrics.cais_requests_total.inc(capability=capability if known else "unknown", result=result)

    def _cais_deny(self, request_id: str, client_id: str, evaluation: "cais_policy.CaisEvaluation",
                   trace_context: TraceContext | None, *, failure_class: str | None = None, message: str | None = None,
                   worker_id: str | None = None) -> dict[str, Any]:
        failure = failure_class or evaluation.failure_class or "no_qualified_model"
        detail = evaluation.describe(internal=False)  # no ledger heads or ranking inputs to clients
        self.evidence.append("cais_routing_decision", request_id=request_id, client_id=client_id, outcome="denied",
                             failure_class=failure, worker_id=worker_id, decision=evaluation.describe(),
                             trace_id=trace_context.trace_id if trace_context else None)
        self._cais_metric(evaluation.requirement.capability, failure)
        return {"status": "rejected" if cais_policy.FAILURES.get(failure, 422) < 500 else "unavailable",
                "failure_class": failure, "request_id": request_id, "http_status": cais_policy.FAILURES.get(failure, 422),
                "message": message or evaluation.message or failure,
                "details": {"cais": detail},
                "headers": {"X-AIHost-Routing-Decision": evaluation.decision_id},
                "trace_context": trace_context}

    def _cais_annotate(self, outcome: dict[str, Any], evaluation: "cais_policy.CaisEvaluation",
                       candidate: "cais_policy.Candidate | None", worker: WorkerRecord, request_id: str,
                       client_id: str) -> None:
        qualification = candidate.qualification if candidate else None
        profile = cais_policy.profile_digest(cais_policy.profile_identity(worker))
        outcome.setdefault("headers", {}).update(self._cais_headers(evaluation, candidate, worker))
        if isinstance(outcome.get("route"), dict):
            outcome["route"]["cais_decision"] = evaluation.decision_id
        self.evidence.append(
            "cais_routing_decision", request_id=request_id, client_id=client_id,
            outcome=outcome.get("status"), failure_class=outcome.get("failure_class"), worker_id=worker.worker_id,
            execution_profile=profile, qualification_id=qualification.qualification_id if qualification else None,
            qualification_bundle_sha256=qualification.bundle_sha256 if qualification else None,
            model_id=worker.model_id, artifact_digest=worker.artifact_digest, decision=evaluation.describe())
        self._cais_metric(evaluation.requirement.capability,
                          "served" if outcome.get("status") == "ok" else str(outcome.get("failure_class") or "failed"))

    @staticmethod
    def _cais_headers(evaluation: "cais_policy.CaisEvaluation", candidate: "cais_policy.Candidate | None",
                      worker: WorkerRecord) -> dict[str, str]:
        headers = {
            "X-AIHost-Routing-Decision": evaluation.decision_id,
            "X-AIHost-Capability": evaluation.requirement.capability,
            "X-AIHost-Execution-Profile": cais_policy.profile_digest(cais_policy.profile_identity(worker)),
        }
        if candidate is not None:
            headers["X-AIHost-Qualification-Id"] = candidate.qualification.qualification_id
            headers["X-AIHost-Qualification-Evidence"] = candidate.qualification.independence
        return headers

    def cais_suspend(self, qualification_id: str, *, reason_code: str, authority: str, revoke: bool = False,
                     detail: str | None = None) -> dict[str, Any]:
        """Admin suspension/revocation, then cancel in-flight work that relied on the qualification."""
        if self.cais is None or not self.cais.enabled:
            raise OSError("capability-aware routing is not enabled")
        result = self.cais.suspend(qualification_id, reason_code=reason_code, authority=authority, revoke=revoke,
                                   detail=detail)
        result["cancelled_in_flight"] = self.cais_enforce_in_flight()
        return result

    def cais_rebaseline(self, *, authority: str) -> dict[str, Any]:
        """Admin: accept the current ledgers as the anti-rollback baseline, then enforce whatever they now say."""
        if self.cais is None or not self.cais.enabled:
            raise OSError("capability-aware routing is not enabled")
        result = self.cais.rebaseline(authority=authority)
        result["cancelled_in_flight"] = self.cais_enforce_in_flight()
        return result

    def cais_reload(self) -> dict[str, Any]:
        """Reload authoritative state (admin endpoint and SIGHUP), then cancel in-flight work it withdrew."""
        if self.cais is None:
            return {"mode": "off"}
        self.cais.reload()
        status = self.cais.status()
        status["cancelled_in_flight"] = self.cais_enforce_in_flight()
        return status

    def cais_enforce_in_flight(self) -> int:
        """Cancel in-flight requests whose qualification no longer holds (revocation during execution policy)."""
        if self.cais is None:
            return 0
        cancelled = 0
        with self._inflight_lock:
            entries = list(self._inflight.values())
        for entry in entries:
            qid = entry.get("cais_qualification_id")
            if qid and self.cais.still_effective(qid) is not None and not entry["cancel"].is_set():
                entry["cancel_reason"] = "qualification_revoked"
                entry["cancel"].set()
                cancelled += 1
        return cancelled

    def registry_clients_admit(self, client: Client, *, model: str | None = None, pool: str | None = None) -> None:
        clients = getattr(self, "clients", None)
        if clients is not None:
            clients.admit(client, model=model, pool=pool, pool_only=pool is not None)

    def _capability_reject(self, request_id: str, client_id: str) -> dict[str, Any]:
        self.metrics.scheduler_dispatch_decisions_total.inc(worker_id="none", decision="rejected_capability")
        self.metrics.inference_completions_total.inc(worker_id="none", outcome="rejected", failure_class="capability")
        self.evidence.append("routing_rejected", request_id=request_id, client_id=client_id, failure_class="capability")
        return {"status": "unsupported", "failure_class": "capability", "request_id": request_id}

    def _cancelled(
        self, request_id: str, client_id: str, pool: Any, reason: str, *, queued: bool,
        plan: _Plan | None = None, stream: bool = False, priority: str = "unknown",
        duration: float = 0.0, queue_wait: float | None = None,
    ) -> dict[str, Any]:
        worker = plan.worker if plan else None
        self.metrics.requests_cancelled_total.inc(reason=reason, pool=str(pool))
        self.evidence.append("request_cancelled", request_id=request_id, client_id=client_id, reason=reason,
                             stage="queued" if queued else "in_flight", route_pool=pool)
        if hasattr(self, "telemetry"):
            try:
                self.telemetry.record(RequestTelemetryRecord(
                    request_id=request_id,
                    client_id=client_id,
                    worker_id=worker.worker_id if worker else "none",
                    pool=str(pool),
                    model=worker.public_model_id if worker else "none",
                    model_id=worker.model_id if worker else "none",
                    artifact_digest=worker.artifact_digest if worker else "none",
                    stream=stream,
                    priority=priority,
                    status="cancelled",
                    termination=None,
                    finish_reason=None,
                    prompt_tokens=plan.prompt_tokens if plan else 0,
                    completion_tokens=0,
                    cached_prompt_tokens=None,
                    queue_duration_seconds=queue_wait,
                    ttft_seconds=None,
                    ttft_provenance=None,
                    inter_token_latency_seconds=None,
                    itl_provenance=None,
                    duration_seconds=duration,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    error_message=reason,
                ))
            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                pass
        if reason == "gateway_shutdown":
            return {"status": "unavailable", "failure_class": "gateway_restarting", "request_id": request_id,
                    "http_status": 503, "retry_after": 15, "message": "gateway is restarting; retry shortly"}
        if reason == "deadline":
            return {"status": "deadline", "failure_class": "deadline_exceeded", "request_id": request_id, "http_status": 504,
                    "message": "deadline passed before the worker finished"}
        if reason == "qualification_revoked":
            return {"status": "rejected", "failure_class": "qualification_revoked", "request_id": request_id,
                    "http_status": 409, "message": ("the serving qualification was suspended or revoked during "
                                                    "execution; any output already received must not be trusted")}
        return {"status": "cancelled", "failure_class": "client_disconnect", "request_id": request_id, "http_status": 499}

    def _dispatch(self, request_id: str, plan: _Plan, route: dict[str, Any], client: Client | None, client_id: str,
                  priority: str, timeout: float, cancel: threading.Event, entry: dict[str, Any],
                  clamped_fields: list[str], deadline: float | None, decision: RouteDecision | None,
                  original: dict[str, Any], on_stream_start: Callable[[dict[str, Any]], None] | None = None,
                  on_stream_chunk: Callable[[dict[str, Any]], None] | None = None,
                  ticket: Any = None, stream_timing: dict[str, Any] | None = None,
                  trace_context: TraceContext | None = None,
                  t0_ns: int | None = None) -> dict[str, Any]:
        t0_ns = t0_ns or time.time_ns()
        worker = plan.worker
        release_context = ticket.context_tokens if ticket is not None else plan.prompt_tokens
        clamped = tuple(clamped_fields) + plan.clamped
        for name in clamped:
            self.metrics.client_limit_clamped_total.inc(client_id=client_id, field=name)
        adapter = self.adapters.get(worker.worker_id)
        if adapter is None:
            self.admission.release(worker.worker_id, ok=False, distress=True, context_tokens=release_context)
            self.metrics.scheduler_dispatch_decisions_total.inc(worker_id=worker.worker_id, decision="rejected_unhealthy")
            self.metrics.inference_completions_total.inc(worker_id=worker.worker_id, outcome="failed", failure_class="adapter_unavailable")
            self.health.record_worker_observation(worker.worker_id, healthy=False, error="adapter_unavailable")
            self.evidence.append("routing_rejected", request_id=request_id, client_id=client_id,
                                 failure_class="adapter_unavailable", worker_id=worker.worker_id,
                                 trace_id=trace_context.trace_id if trace_context else None,
                                 span_id=trace_context.span_id if trace_context else None)
            return {"status": "blocked", "failure_class": "adapter_unavailable", "request_id": request_id,
                    "trace_context": trace_context}

        try:
            if "auto_reason" in route:
                self.metrics.auto_route_selections_total.inc(model=worker.public_model_id, reason=route["auto_reason"])
            if "max_tokens" in clamped:
                self.metrics.max_tokens_clamped_total.inc()
            self.metrics.route_decisions_total.inc(rule=str(route["rule_id"]), pool=str(route["pool"]))
            self.evidence.append(
                "worker_selected", request_id=request_id, client_id=client_id, worker_id=worker.worker_id,
                worker_identity=worker.identity_hash, route_rule=route["rule_id"], route_pool=route["pool"],
                route_reason=route.get("auto_reason", route.get("reason_code")),
                route_fallback=route["fallback_used"], priority=priority, prompt_tokens=plan.prompt_tokens,
                prompt_tokens_source=plan.token_source, max_completion=plan.max_completion, context_length=plan.context_length,
                limits_version=plan.limits_version, thinking=plan.thinking, reasoning_budget=plan.reasoning_budget,
                clamped=list(clamped), request_hash=_hash({k: original.get(k) for k in ("messages", "tools")}),
                message_count=len(original.get("messages") or []), tools=[(t.get("function") or {}).get("name")
                                                                           for t in original.get("tools") or [] if isinstance(t, dict)],
                trace_id=trace_context.trace_id if trace_context else None,
                span_id=trace_context.span_id if trace_context else None,
            )
        except BaseException:
            self.admission.release(worker.worker_id, ok=None, context_tokens=release_context)
            raise

        started = time.monotonic()
        self.metrics.scheduler_active_work.inc()
        self.metrics.worker_inflight.inc(worker_id=worker.worker_id)
        self.metrics.worker_max_concurrency.set(self.admission.limit(worker.worker_id) or worker.max_concurrency,
                                                worker_id=worker.worker_id)
        released = False
        auto_dispatch = "auto_reason" in route
        committed = False

        def release(ok: bool | None, distress: bool = False, duration: float | None = None) -> None:
            nonlocal released
            if not released:
                released = True
                self.admission.release(worker.worker_id, ok=ok, duration=duration, distress=distress,
                                       context_tokens=release_context)

        def cancelled_result() -> dict[str, Any]:
            release(None)
            reason = entry.get("cancel_reason") or ("deadline" if deadline is not None and time.monotonic() >= deadline
                                                    else "gateway_shutdown" if self.shutting_down.is_set() else "client_disconnect")
            return self._cancelled(
                request_id, client_id, route.get("pool") or worker.pool, reason, queued=False,
                plan=plan, stream=bool(original.get("stream")), priority=priority,
                duration=time.monotonic() - started, queue_wait=ticket.wait_seconds if ticket else None,
            )

        def record_failure(message: str, call_duration: float) -> None:
            if hasattr(self, "telemetry"):
                try:
                    self.telemetry.record(RequestTelemetryRecord(
                        request_id=request_id, client_id=client_id, worker_id=worker.worker_id,
                        pool=str(route.get("pool") or worker.pool), model=worker.public_model_id,
                        model_id=worker.model_id, artifact_digest=worker.artifact_digest,
                        stream=bool(original.get("stream")), priority=priority,
                        status="failed", termination=None, finish_reason=None,
                        prompt_tokens=plan.prompt_tokens, completion_tokens=0, cached_prompt_tokens=None,
                        queue_duration_seconds=round(ticket.wait_seconds, 6) if ticket else 0.0,
                        ttft_seconds=None, ttft_provenance=None, inter_token_latency_seconds=None,
                        itl_provenance=None, duration_seconds=round(call_duration, 6),
                        timestamp=datetime.now(timezone.utc).isoformat(), error_message=message,
                    ))
                except Exception:  # noqa: BLE001 - defensive blind except is intentional
                    pass

        try:
            child_trace = trace_context.child_span() if trace_context is not None else None
            adapter_kwargs: dict[str, Any] = {}
            if getattr(adapter, "supports_cancel", False):
                adapter_kwargs["cancel"] = cancel
            try:
                import inspect
                sig = inspect.signature(adapter.complete)
                if "trace_context" in sig.parameters or any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values()):
                    adapter_kwargs["trace_context"] = child_trace
            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                pass

            if deadline is not None:
                # Queue time shares the same budget as generation, including helper passes.
                timeout = min(timeout, deadline - time.monotonic())
                if timeout <= 0:
                    release(None)
                    return self._cancelled(request_id, client_id, route["pool"], "deadline", queued=True)

            if original.get("stream"):
                if not getattr(adapter, "supports_streaming", False) or on_stream_start is None or on_stream_chunk is None:
                    release(None)
                    return {"status": "unsupported", "failure_class": "streaming_unavailable", "request_id": request_id,
                            "http_status": 422, "message": "the selected worker adapter does not support streaming",
                            "trace_context": trace_context}

                def start_stream(*args: Any, **kwargs: Any) -> None:
                    if on_stream_start is not None:
                        stream_headers = _completion_headers(plan, worker, route)
                        stream_headers["X-AIHost-Cache"] = "BYPASS"
                        if trace_context is not None:
                            stream_headers.update(trace_context.to_headers())
                        on_stream_start({
                            "id": "chatcmpl-" + request_id.replace("-", "")[:24],
                            "created": int(time.time()), "model": worker.public_model_id,
                            "headers": stream_headers,
                            "route": {**route, "worker_id": worker.worker_id},
                            "worker_id": worker.worker_id,
                        })

                stream_chunk_handler = on_stream_chunk
                if self.guardrails is not None and self.guardrails.action != "none":
                    scanner = self.guardrails
                    patterns = ((SECRET_PATTERNS + scanner.custom_patterns)
                                if scanner.detect_secrets else ())
                    metric_action = "redact" if scanner.action in ("redact", "reject") else "flag"

                    def sanitize_stream_chunk(chunk: dict[str, Any]) -> None:
                        if not patterns:
                            return
                        def scan_field(container: dict[str, Any], field: str) -> None:
                            value = container.get(field)
                            if not isinstance(value, str):
                                return
                            current = value
                            for pattern_name, pattern in patterns:
                                if pattern.search(current):
                                    if metric_action == "redact":
                                        current = pattern.sub(scanner.redaction_mask, current)
                                        container[field] = current
                                    self.metrics.guardrail_violations_total.inc(
                                        direction="egress", action=metric_action, violation_type=pattern_name,
                                    )
                                    self.evidence.append(
                                        "stream_guardrail_violation", request_id=request_id, client_id=client_id,
                                        worker_id=worker.worker_id, direction="egress",
                                        action=metric_action, violation_type=pattern_name,
                                    )
                        def walk(value: Any) -> None:
                            if isinstance(value, dict):
                                for field in GuardrailScanner.TEXT_FIELDS:
                                    if isinstance(value.get(field), str):
                                        scan_field(value, field)
                                for key, child in value.items():
                                    if key not in GuardrailScanner.TEXT_FIELDS and isinstance(child, (dict, list)):
                                        walk(child)
                            elif isinstance(value, list):
                                for item in value:
                                    if isinstance(item, (dict, list)):
                                        walk(item)
                        walk(chunk)
                else:
                    def sanitize_stream_chunk(chunk: dict[str, Any]) -> None:
                        return None

                # Defer HTTP headers and at most one role frame until output commits the route.
                pending_role = None

                def commit_stream(*args: Any, **kwargs: Any) -> None:
                    nonlocal committed
                    if cancel.is_set():
                        raise RequestCancelled()
                    if not committed:
                        committed = True
                        start_stream()
                        if cancel.is_set():
                            raise RequestCancelled()
                        if pending_role is not None:
                            stream_chunk_handler(pending_role)
                            if cancel.is_set():
                                raise RequestCancelled()

                def forward_chunk(chunk: dict[str, Any]) -> None:
                    nonlocal pending_role
                    # Inspect provider deltas (including tool-call names/arguments) before any
                    # fragments are withheld for final tool-call assembly.
                    if self.guardrails is not None:
                        sanitize_stream_chunk(chunk)
                    # Tool fragments cannot be repaired until the complete JSON string is known.
                    choices = chunk.get("choices") or []
                    delta = (choices[0].get("delta") or {}) if choices else {}
                    if delta.get("tool_calls"):
                        commit_stream()
                    if "tool_calls" in delta:
                        delta = {k: v for k, v in delta.items() if k != "tool_calls"}
                        if not delta:
                            return
                        chunk = dict(chunk, choices=[dict(choices[0], delta=delta)])
                    if auto_dispatch and not committed:
                        if not any(v for k, v in delta.items() if k != "role"):
                            if delta.get("role"):
                                pending_role = chunk
                            return
                    commit_stream()
                    stream_chunk_handler(chunk)

                adapter_kwargs["on_stream_start"] = (lambda *args, **kwargs: None) if auto_dispatch else commit_stream
                adapter_kwargs["on_stream_chunk"] = forward_chunk
            if cancel.is_set() or self.shutting_down.is_set():
                raise RequestCancelled()
            self.metrics.scheduler_dispatch_decisions_total.inc(worker_id=worker.worker_id, decision="dispatched")
            self.metrics.inference_dispatches_total.inc(worker_id=worker.worker_id, model=worker.public_model_id)
            try:
                output = adapter.complete(plan.forwarded, timeout, **adapter_kwargs)
            except RequestCancelled:
                raise
            except Exception as error:
                # Closing a cancelled stream may surface as a transport or provider error.
                if cancel.is_set():
                    raise RequestCancelled() from error
                raise
            if cancel.is_set():
                raise RequestCancelled()
            if original.get("stream"):
                commit_stream()
            calls = output.get("tool_calls")
            if isinstance(calls, list) and calls:
                from orchestrator_gateway.chat_contract import repair_tool_call_arguments

                for call in calls:
                    fn = call.get("function") if isinstance(call, dict) else None
                    if isinstance(fn, dict) and isinstance(fn.get("arguments"), str):
                        try:
                            fn["arguments"] = repair_tool_call_arguments(fn["arguments"])
                        except (ValueError, RecursionError):
                            # Leave parser-limit failures for the standard response rejection below.
                            continue
            if cancel.is_set():
                raise RequestCancelled()
            call_duration = time.monotonic() - started
            if self.router is not None and getattr(self.router, "latency_tracker", None) is not None:
                self.router.latency_tracker.record(worker.worker_id, route.get("pool") or worker.pool, duration=call_duration)
            self.health.record_worker_observation(worker.worker_id, healthy=True, duration=call_duration)
        except RequestCancelled:
            return cancelled_result()
        except TimeoutError:
            call_duration = time.monotonic() - started
            # A request exhausting its time budget is not a worker liveness
            # observation. Keep bounded capacity backoff, but let independent
            # health probes identify an unavailable worker. Respect the original deadline on failover.
            release(False, distress=True)
            if hasattr(self, "telemetry"):
                try:
                    self.telemetry.record(RequestTelemetryRecord(
                        request_id=request_id, client_id=client_id, worker_id=worker.worker_id,
                        pool=str(route.get("pool") or worker.pool), model=worker.public_model_id,
                        model_id=worker.model_id, artifact_digest=worker.artifact_digest,
                        stream=bool(original.get("stream")), priority=priority, status="timed_out",
                        termination=None, finish_reason=None, prompt_tokens=plan.prompt_tokens,
                        completion_tokens=0, cached_prompt_tokens=None,
                        queue_duration_seconds=round(ticket.wait_seconds, 6) if ticket else 0.0,
                        ttft_seconds=None, ttft_provenance=None, inter_token_latency_seconds=None,
                        itl_provenance=None, duration_seconds=round(call_duration, 6),
                        timestamp=datetime.now(timezone.utc).isoformat(), error_message="timeout",
                    ))
                except Exception:  # noqa: BLE001 - defensive blind except is intentional
                    pass
            if deadline is not None and time.monotonic() >= deadline - 0.05:
                return self._cancelled(request_id, client_id, route["pool"], "deadline", queued=False)
            self.metrics.provider_errors_total.inc(worker_id=worker.worker_id, error_type="timeout")
            self.metrics.inference_completions_total.inc(worker_id=worker.worker_id, outcome="timed_out", failure_class="timeout")
            self.evidence.append("execution_failed", request_id=request_id, client_id=client_id, worker_id=worker.worker_id,
                                 failure_class="timeout")
            return {"status": "blocked", "failure_class": "timeout", "request_id": request_id,
                    "_failover": auto_dispatch and not committed and call_duration < timeout}
        except ProviderError as error:
            call_duration = time.monotonic() - started
            pool_unavailable = error.pool_unavailable()
            if worker.pool == "loom" and pool_unavailable and (error.status is None or error.status >= 500):
                now = time.monotonic()
                with self._inflight_lock:
                    since = self._warming_since.setdefault(worker.worker_id, now)
                if now - since < LOOM_WARMUP_SECONDS:
                    release(False)
                    self.metrics.inference_completions_total.inc(worker_id=worker.worker_id, outcome="failed",
                                                               failure_class="warming")
                    self.evidence.append("worker_warming", request_id=request_id, worker_id=worker.worker_id)
                    return {"status": "blocked", "failure_class": "warming", "http_status": 503,
                            "request_id": request_id, "_failover": auto_dispatch and not committed}
            malformed_history = error.status == 500 and "Failed to parse tool call arguments" in error.body
            if malformed_history or (error.status is not None and 400 <= error.status < 500 and error.status not in (401, 403, 408, 429)):
                # The worker answered correctly; the request was invalid for it (e.g. context overflow, or an
                # assistant tool call in the history whose arguments are not valid JSON: llama.cpp reports that as 500).
                release(None)
                self.health.record_worker_observation(worker.worker_id, healthy=True, duration=call_duration)
                failure_class = "context_length_exceeded" if ("maximum context length" in error.body or "context size" in error.body) else "invalid_request"
                self.metrics.inference_completions_total.inc(worker_id=worker.worker_id, outcome="rejected", failure_class=failure_class)
                self.evidence.append("execution_failed", request_id=request_id, client_id=client_id, worker_id=worker.worker_id,
                                     failure_class=failure_class, error=type(error).__name__, detail=scrub(error.body[:512], self.prompt_policy))
                message = error.body
                try:
                    message = json.loads(error.body)["error"]["message"]
                except (ValueError, KeyError, TypeError):
                    pass
                if hasattr(self, "telemetry"):
                    try:
                        self.telemetry.record(RequestTelemetryRecord(
                            request_id=request_id, client_id=client_id, worker_id=worker.worker_id,
                            pool=str(route.get("pool") or worker.pool), model=worker.public_model_id,
                            model_id=worker.model_id, artifact_digest=worker.artifact_digest,
                            stream=bool(original.get("stream")), priority=priority,
                            status="rejected", termination=None, finish_reason=None,
                            prompt_tokens=plan.prompt_tokens, completion_tokens=0, cached_prompt_tokens=None,
                            queue_duration_seconds=round(ticket.wait_seconds, 6) if ticket else 0.0,
                            ttft_seconds=None, ttft_provenance=None, inter_token_latency_seconds=None,
                            itl_provenance=None, duration_seconds=round(call_duration, 6),
                            timestamp=datetime.now(timezone.utc).isoformat(), error_message=str(message)[:200],
                        ))
                    except Exception:  # noqa: BLE001 - defensive blind except is intentional
                        pass
                return {"status": "rejected", "failure_class": failure_class, "request_id": request_id, "message": str(message)[:1000]}
            release(False, distress=True)
            if self.circuit_breakers is not None:
                self.circuit_breakers.record_failure(
                    worker.worker_id, pool_name=route.get("pool"), error=error, started_at=started,
                )
            self.metrics.inference_completions_total.inc(worker_id=worker.worker_id, outcome="failed", failure_class="provider")
            self.health.record_worker_observation(worker.worker_id, healthy=False, duration=call_duration, error=str(error))
            self.evidence.append("execution_failed", request_id=request_id, client_id=client_id, worker_id=worker.worker_id,
                                 failure_class="provider", error=type(error).__name__,
                                 detail=scrub(str(error)[:512], self.prompt_policy), pre_generation=error.pre_generation)
            record_failure(str(error)[:200], call_duration)
            if can_failover(error, auto=auto_dispatch, committed=committed):
                return {"status": "blocked", "failure_class": "provider", "request_id": request_id,
                        "http_status": 503, "_failover": True}
            if error.pre_generation and not committed:
                # Nothing was generated and nothing was sent to the client: a retry elsewhere is safe (R7).
                return {"status": "retry", "failure_class": "pre_generation", "request_id": request_id}
            return {"status": "blocked", "failure_class": "provider", "request_id": request_id}
        except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
            call_duration = time.monotonic() - started
            if self.circuit_breakers is not None:
                self.circuit_breakers.record_failure(
                    worker.worker_id, pool_name=route.get("pool"), error=error, started_at=started,
                )
            release(False, distress=True)
            self.metrics.inference_completions_total.inc(worker_id=worker.worker_id, outcome="failed", failure_class="worker")
            self.health.record_worker_observation(worker.worker_id, healthy=False, duration=call_duration, error=str(error))
            self.evidence.append("execution_failed", request_id=request_id, client_id=client_id, worker_id=worker.worker_id,
                                 failure_class="worker", error=type(error).__name__)
            record_failure(type(error).__name__, call_duration)
            if can_failover(error, auto=auto_dispatch, committed=committed):
                return {"status": "blocked", "failure_class": "worker", "request_id": request_id,
                        "http_status": 503, "_failover": True}
            return {"status": "blocked", "failure_class": "worker", "request_id": request_id}
        else:
            # A responsive provider earns capacity only after its output passes validation.
            if self.validator is not None:
                is_valid = bool(self.validator(output))
                if cancel.is_set():
                    return cancelled_result()
                self.metrics.authority_validations_total.inc(outcome="accepted" if is_valid else "rejected")
                if not is_valid:
                    self.metrics.inference_completions_total.inc(worker_id=worker.worker_id, outcome="failed", failure_class="external_validation")
                    self.evidence.append("response_rejected", request_id=request_id, client_id=client_id, worker_id=worker.worker_id,
                                         failure_class="external_validation")
                    return {"status": "blocked", "failure_class": "external_validation", "request_id": request_id}
            else:
                self.metrics.authority_validations_total.inc(outcome="accepted")

            # A provider may return extensions, but an unknown terminal reason cannot be
            # represented faithfully by the gateway's public Chat Completions subset.
            provider_finish = output.get("provider_finish_reason")
            if provider_finish not in _PROVIDER_FINISH_REASONS:
                self.metrics.inference_completions_total.inc(
                    worker_id=worker.worker_id, outcome="failed", failure_class="invalid_provider_response")
                self.evidence.append("response_rejected", request_id=request_id, client_id=client_id,
                                     worker_id=worker.worker_id, failure_class="invalid_provider_response")
                return {"status": "blocked", "failure_class": "invalid_provider_response",
                        "http_status": 502, "request_id": request_id}

            provider_tool_calls = output.get("tool_calls")
            if provider_tool_calls is None:
                provider_tool_calls = []
            try:
                _validate_provider_calls(provider_tool_calls)
                if provider_finish == "tool_calls" and not provider_tool_calls:
                    raise ValueError("tool_calls terminal reason without tool calls")
            except (ValueError, RecursionError):
                self.metrics.inference_completions_total.inc(
                    worker_id=worker.worker_id, outcome="failed", failure_class="invalid_provider_response")
                self.evidence.append("response_rejected", request_id=request_id, client_id=client_id,
                                     worker_id=worker.worker_id, failure_class="invalid_provider_response",
                                     reason="malformed_tool_arguments")
                return {"status": "blocked", "failure_class": "invalid_provider_response",
                        "http_status": 502, "request_id": request_id}

            if provider_finish in ("length", "content_filter"):
                provider_tool_calls = []

            content = output.get("content")
            if provider_finish in (None, "stop") and not provider_tool_calls \
                    and (not isinstance(content, str) or not content.strip()):
                self.metrics.inference_completions_total.inc(
                    worker_id=worker.worker_id, outcome="failed", failure_class="invalid_provider_response")
                self.evidence.append("response_rejected", request_id=request_id, client_id=client_id,
                                     worker_id=worker.worker_id, failure_class="invalid_provider_response",
                                     reason="empty_user_facing_completion")
                return {"status": "blocked", "failure_class": "invalid_provider_response",
                        "http_status": 502, "request_id": request_id,
                        "message": "provider completed without user-facing content"}

            if cancel.is_set():
                return cancelled_result()
            release(True, duration=call_duration)
        finally:
            if not released:
                release(None)
            self.metrics.scheduler_active_work.dec()
            self.metrics.worker_inflight.dec(worker_id=worker.worker_id)

        total_duration = time.monotonic() - started
        pool_label = str(route["pool"] or worker.pool)
        self.metrics.inference_duration_seconds.observe(total_duration, worker_id=worker.worker_id, model=worker.public_model_id, pool=pool_label)

        timings = output.get("timings")
        if not original.get("stream") and isinstance(timings, dict):
            prompt_ms = timings.get("prompt_ms")
            if prompt_ms is not None and isinstance(prompt_ms, (int, float)) and prompt_ms >= 0:
                self.metrics.inference_ttft_seconds.observe(prompt_ms / 1000.0, worker_id=worker.worker_id)
            pred_per_token_ms = timings.get("predicted_per_token_ms")
            if pred_per_token_ms is not None and isinstance(pred_per_token_ms, (int, float)) and pred_per_token_ms > 0:
                self.metrics.inference_inter_token_latency_seconds.observe(pred_per_token_ms / 1000.0, worker_id=worker.worker_id)
            elif timings.get("predicted_ms") and timings.get("predicted_n"):
                n = timings["predicted_n"]
                if isinstance(n, (int, float)) and n > 0:
                    pred_ms = timings["predicted_ms"]
                    if isinstance(pred_ms, (int, float)) and pred_ms > 0:
                        self.metrics.inference_inter_token_latency_seconds.observe((pred_ms / n) / 1000.0, worker_id=worker.worker_id)

        prompt_tokens, completion_tokens, usage_source = _token_counts(output, plan.prompt_tokens)
        self.metrics.inference_prompt_tokens_total.inc(prompt_tokens, worker_id=worker.worker_id, model=worker.public_model_id, source=usage_source[0])
        self.metrics.inference_completion_tokens_total.inc(completion_tokens, worker_id=worker.worker_id, model=worker.public_model_id, source=usage_source[1])
        cached_prompt_tokens = _cached_prompt_tokens(output)
        if usage_source[0] == "provider" and cached_prompt_tokens is not None:
            self.metrics.inference_prompt_tokens_cached_total.inc(
                cached_prompt_tokens, worker_id=worker.worker_id, model=worker.public_model_id)
        if client is not None and getattr(self, "clients", None) is not None:
            self.clients.charge_tokens(client, prompt_tokens + completion_tokens, model=original.get("model") or worker.public_model_id, pool=worker.pool)
        if self.tracer is not None:
            self.tracer.record_span(Span(
                "inference",
                trace_context.trace_id,
                os.urandom(8).hex(),
                trace_context.span_id,
                attributes={
                    "gen_ai.request.model": worker.public_model_id,
                    "aihost.worker_id": worker.worker_id,
                    "aihost.route.pool": pool_label,
                    "gen_ai.usage.prompt_tokens": prompt_tokens,
                    "gen_ai.usage.completion_tokens": completion_tokens,
                },
            ))

        termination, exhausted = reasoning_policy.classify(output, budget=plan.reasoning_budget, budget_message=self.budget_message)
        self.metrics.completion_terminations_total.inc(worker_id=worker.worker_id, pool=pool_label, termination=termination)
        if exhausted:
            self.metrics.reasoning_budget_exhausted_total.inc(worker_id=worker.worker_id, pool=pool_label)

        tool_calls = provider_tool_calls
        # Incomplete generations must retain their provider termination reason.
        finish_reason = "tool_calls" if tool_calls else (provider_finish or "stop")
        message = {"role": "assistant", "content": output.get("content", ""), "tool_calls": tool_calls}
        response = {
            "id": "chatcmpl-" + request_id.replace("-", "")[:24],
            "object": "chat.completion",
            "created": int(time.time()),
            "model": worker.public_model_id,
            "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        }
        if isinstance(output.get("usage"), dict):
            response["usage"] = output["usage"]
        if isinstance(output.get("timings"), dict):
            response["timings"] = output["timings"]

        # Egress DLP output inspection
        if self.guardrails is not None:
            egress_result = self.guardrails.inspect_output(response)
            if egress_result.rejected:
                self.metrics.guardrail_violations_total.inc(
                    direction="egress",
                    action="reject",
                    violation_type=egress_result.violation_type or "unknown",
                )
                self.evidence.append(
                    "egress_guardrail_violation",
                    request_id=request_id,
                    client_id=client_id,
                    violation_type=egress_result.violation_type,
                    reason=egress_result.reason,
                    detected_patterns=egress_result.detected_patterns,
                    trace_id=trace_context.trace_id if trace_context else None,
                    span_id=trace_context.span_id if trace_context else None,
                )
                self.metrics.inference_completions_total.inc(
                    worker_id=worker.worker_id,
                    outcome="failed",
                    failure_class="egress_guardrail_violation",
                )
                return {
                    "status": "blocked",
                    "failure_class": "egress_guardrail_violation",
                    "request_id": request_id,
                    "http_status": 500,
                    "message": f"Generated output blocked by security guardrails: {egress_result.reason}",
                    "details": {"violation_type": egress_result.violation_type},
                    "trace_context": trace_context,
                }
            if egress_result.redacted and egress_result.sanitized_request is not None:
                self.metrics.guardrail_violations_total.inc(
                    direction="egress",
                    action="redact",
                    violation_type=egress_result.violation_type or "unknown",
                )
                response = egress_result.sanitized_request
                self.evidence.append(
                    "egress_guardrail_redacted",
                    request_id=request_id,
                    client_id=client_id,
                    violation_type=egress_result.violation_type,
                    detected_patterns=egress_result.detected_patterns,
                    trace_id=trace_context.trace_id if trace_context else None,
                    span_id=trace_context.span_id if trace_context else None,
                )
            elif egress_result.flagged:
                self.metrics.guardrail_violations_total.inc(
                    direction="egress",
                    action="flag",
                    violation_type=egress_result.violation_type or "unknown",
                )
                self.evidence.append(
                    "egress_guardrail_flagged",
                    request_id=request_id,
                    client_id=client_id,
                    violation_type=egress_result.violation_type,
                    detected_patterns=egress_result.detected_patterns,
                    trace_id=trace_context.trace_id if trace_context else None,
                    span_id=trace_context.span_id if trace_context else None,
                )
        if original.get("stream") and tool_calls:
            # Publish only the inspected response, including any egress redactions.
            tool_calls = response["choices"][0]["message"]["tool_calls"]
            try:
                _validate_provider_calls(tool_calls)
            except (ValueError, RecursionError):
                return {"status": "blocked", "failure_class": "invalid_provider_response",
                        "http_status": 502, "request_id": request_id}
            try:
                if cancel.is_set():
                    raise RequestCancelled()
                delta = {"tool_calls": [dict(call, index=i) for i, call in enumerate(tool_calls)]}
                stream_chunk_handler({"choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
                if cancel.is_set():
                    raise RequestCancelled()
            except (RequestCancelled, OSError):
                return self._cancelled(
                    request_id, client_id, pool_label, entry.get("cancel_reason") or "client_disconnect",
                    queued=False, plan=plan, stream=True, priority=priority,
                    duration=time.monotonic() - started, queue_wait=ticket.wait_seconds if ticket else None,
                )

        if self.diagnostic_lineage:
            self.evidence.append(
                "response_lineage",
                request_id=request_id,
                worker_id=worker.worker_id,
                model_id=worker.model_id,
                provider_status=output.get("provider_status"),
                provider_finish_reason=output.get("provider_finish_reason"),
                tool_call_count=len(tool_calls),
                tool_calls=[
                    {"id": call.get("id"), "name": (call.get("function") or {}).get("name")}
                    for call in tool_calls
                ],
                normalized_finish_reason=finish_reason,
            )
        self.metrics.inference_completions_total.inc(worker_id=worker.worker_id, outcome="completed", failure_class="none")
        self.evidence.append("response_validated", request_id=request_id, client_id=client_id, worker_id=worker.worker_id,
                             elapsed_ms=round((time.monotonic() - started) * 1000, 3), response_hash=_hash(response),
                             termination=termination, reasoning_budget_exhausted=exhausted, finish_reason=finish_reason)
        if self.circuit_breakers is not None:
            with self._inflight_lock:
                self._warming_since.pop(worker.worker_id, None)
            self.circuit_breakers.record_success(worker.worker_id, pool_name=route.get("pool"), started_at=started)
        self._remember(request_id, {"client_id": client_id, "rule": str(route["rule_id"]), "pool": pool_label,
                                    "model": worker.model_id, "worker_id": worker.worker_id,
                                    "artifact": worker.artifact_digest, "outcome": None})
        ttft = None
        ttft_provenance = None
        itl = None
        itl_provenance = None
        if stream_timing and stream_timing.get("ttft") is not None:
            ttft = stream_timing["ttft"]
            ttft_provenance = "streaming_first_chunk"
            if stream_timing.get("avg_itl") is not None:
                itl = stream_timing["avg_itl"]
                itl_provenance = "streaming_delta_intervals"
        elif isinstance(timings, dict):
            prompt_ms = timings.get("prompt_ms")
            if prompt_ms is not None and isinstance(prompt_ms, (int, float)) and prompt_ms >= 0:
                ttft = prompt_ms / 1000.0
                ttft_provenance = "engine_reported_timings"
            pred_per_token_ms = timings.get("predicted_per_token_ms")
            if not pred_per_token_ms and timings.get("predicted_ms") and timings.get("predicted_n"):
                n = timings["predicted_n"]
                if isinstance(n, (int, float)) and n > 0:
                    pred_per_token_ms = timings["predicted_ms"] / n
            if pred_per_token_ms is not None and isinstance(pred_per_token_ms, (int, float)) and pred_per_token_ms > 0:
                itl = pred_per_token_ms / 1000.0
                itl_provenance = "engine_reported_timings"

        if ttft is not None:
            self.metrics.ttft_seconds.observe(ttft, model=worker.public_model_id)

        # Loom reports cache usage in OpenAI usage details, not /metrics counters.
        if cached_prompt_tokens is None and isinstance(timings, dict):
            cached_prompt_tokens = timings.get("cache_n")

        if hasattr(self, "telemetry"):
            try:
                self.telemetry.record(RequestTelemetryRecord(
                    request_id=request_id,
                    client_id=client_id,
                    worker_id=worker.worker_id,
                    pool=pool_label,
                    model=worker.public_model_id,
                    model_id=worker.model_id,
                    artifact_digest=worker.artifact_digest,
                    stream=bool(original.get("stream")),
                    priority=priority,
                    status="completed",
                    termination=termination,
                    finish_reason=finish_reason,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cached_prompt_tokens=int(cached_prompt_tokens) if cached_prompt_tokens is not None else None,
                    queue_duration_seconds=round(ticket.wait_seconds, 6) if ticket else 0.0,
                    ttft_seconds=round(ttft, 6) if ttft is not None else None,
                    ttft_provenance=ttft_provenance,
                    inter_token_latency_seconds=round(itl, 6) if itl is not None else None,
                    itl_provenance=itl_provenance,
                    duration_seconds=round(total_duration, 6),
                    timestamp=datetime.now(timezone.utc).isoformat(),
                ))
            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                pass  # Telemetry failure must never disrupt completion response
        headers = _completion_headers(plan, worker, route)
        headers["X-AIHost-Termination"] = termination + (";reasoning_budget_exhausted" if exhausted else "")
        if clamped:
            headers["X-AIHost-Clamped"] = ",".join(clamped)
        if trace_context is not None:
            headers.update(trace_context.to_headers())
        if decision is not None and decision.shadow and _split_hit("shadow:" + request_id, decision.shadow[1]):
            self._shadow(decision.shadow[0], request_id, original, response, plan, decision)
        if self.tracer is not None:
            self.tracer.record_span(Span(
                "request",
                trace_context.trace_id,
                trace_context.span_id,
                trace_context.parent_span_id,
                start_time_ns=t0_ns,
                end_time_ns=time.time_ns(),
                attributes={
                    "gen_ai.system": "aihost",
                    "aihost.request_id": request_id,
                    "client.id": client_id,
                    "gen_ai.response.model": worker.public_model_id,
                    "aihost.worker_id": worker.worker_id,
                    "aihost.route.pool": pool_label,
                    "gen_ai.usage.prompt_tokens": prompt_tokens,
                    "gen_ai.usage.completion_tokens": completion_tokens,
                    "status": "ok",
                },
                kind=2,
            ))
        return {"status": "ok", "request_id": request_id, "response": response,
                "route": {**route, "worker_id": worker.worker_id}, "headers": headers,
                "trace_context": trace_context}

    # ================================================================== R4 shadow
    def _shadow(self, pool: str, request_id: str, original: dict[str, Any], primary: dict[str, Any], plan: _Plan,
                decision: RouteDecision) -> None:
        """Replay the request on a candidate pool in the background; never returned, only compared and evidenced."""

        cancel = threading.Event()

        def run() -> None:
            if self.shutting_down.is_set():
                return
            replay = dict(original, stream=False)
            replay.pop("stream_options", None)
            missing: set[str] = set()
            workers = self._eligible(pool, frozenset(), None, frozenset(), True, missing)
            if not workers:
                self.metrics.shadow_comparisons_total.inc(pool=pool, result="no_capacity")
                return
            plans: dict[str, _Plan] = {}
            for worker in workers:
                candidate = self._plan(replay, worker, decision.policy, None)
                if isinstance(candidate, _Plan):
                    plans[worker.worker_id] = candidate
            if not plans:
                self.metrics.shadow_comparisons_total.inc(pool=pool, result="context")
                return
            ticket = self.admission.new_ticket(
                pool, priority="background", client_id="shadow",
                context_tokens=max(plan.prompt_tokens for plan in plans.values()))
            try:
                granted = self.admission.acquire(ticket, lambda: list(plans), wait=False)
            except (AdmissionRejected, AdmissionCancelled, PoolUnavailable):
                self.metrics.shadow_comparisons_total.inc(pool=pool, result="no_capacity")
                return
            adapter = self.adapters.get(granted)
            started = time.monotonic()
            ok: bool | None = False
            try:
                if self.shutting_down.is_set() or cancel.is_set():
                    ok = None
                    return
                replay_plan = plans[granted]
                current = self._eligible(pool, frozenset(), None, frozenset(), True, set())
                state = self.capacity.state(granted)
                if replay_plan.worker not in current or state is None:
                    ok = None
                    self.metrics.shadow_comparisons_total.inc(pool=pool, result="no_capacity")
                    return
                if not self._plan_limits_current(replay_plan, replay):
                    updated = self._plan(replay, replay_plan.worker, decision.policy, None)
                    if isinstance(updated, _ContextReject):
                        ok = None
                        self.metrics.shadow_comparisons_total.inc(pool=pool, result="context")
                        return
                    replay_plan = updated
                    # Prompt counting can block while the worker drains or shutdown starts.
                    if (replay_plan.worker not in self._eligible(pool, frozenset(), None, frozenset(), True, set())
                            or not self._plan_limits_current(replay_plan, replay)):
                        ok = None
                        self.metrics.shadow_comparisons_total.inc(pool=pool, result="no_capacity")
                        return
                if self.shutting_down.is_set() or cancel.is_set():
                    ok = None
                    return
                kwargs = {"cancel": cancel} if getattr(adapter, "supports_cancel", False) else {}
                output = adapter.complete(replay_plan.forwarded, self.upstream_timeout, **kwargs) if adapter else None
                ok = _valid_shadow_output(output)
            except Exception:  # noqa: BLE001
                output, ok = None, False
            finally:
                self.admission.release(granted, ok=None if cancel.is_set() else ok, duration=time.monotonic() - started,
                                       context_tokens=ticket.context_tokens)
            primary_message = primary["choices"][0]["message"]
            if cancel.is_set():
                return
            if not ok:
                self.metrics.shadow_comparisons_total.inc(pool=pool, result="error")
                return

            def comparable(message: dict[str, Any], finish: str | None) -> dict[str, Any]:
                functions = [call["function"] for call in message.get("tool_calls") or []]
                return {
                    "content": message.get("content"),
                    "tools": [(fn.get("name"), fn.get("arguments")) for fn in functions],
                    "finish": finish or ("tool_calls" if functions else "stop"),
                }

            left = comparable(primary_message, primary["choices"][0].get("finish_reason"))
            right = comparable(output, output.get("provider_finish_reason"))
            same_names = [name for name, _ in left["tools"]] == [name for name, _ in right["tools"]]
            result = "identical" if left == right else ("same_tools" if same_names else "different")
            self.metrics.shadow_comparisons_total.inc(pool=pool, result=result)
            self.evidence.append("shadow_compared", request_id=request_id, shadow_pool=pool, shadow_worker=granted,
                                 primary_hash=_hash(left), shadow_hash=_hash(right),
                                 tool_call_names_equal=same_names, content_equal=left["content"] == right["content"],
                                 primary_finish=left["finish"], shadow_finish=right["finish"],
                                 shadow_latency_ms=round((time.monotonic() - started) * 1000, 1))

        # ThreadPoolExecutor accepts unlimited pending jobs. Drop excess replays.
        if self.shutting_down.is_set() or not self._shadow_slots.acquire(blocking=False):
            self.metrics.shadow_comparisons_total.inc(pool=pool, result="no_capacity")
            return
        entry = {"cancel": cancel, "cancel_reason": None}
        with self._inflight_lock:
            self._inflight[id(entry)] = entry

        def finished(_: object = None) -> None:
            with self._inflight_lock:
                self._inflight.pop(id(entry))
            self._shadow_slots.release()

        try:
            future = self._shadow_executor.submit(run)
        except RuntimeError:
            # Shutdown may close the executor after the primary has succeeded.
            finished()
            self.metrics.shadow_comparisons_total.inc(pool=pool, result="error")
            return
        future.add_done_callback(finished)

    def execute_tool(self, task: Task, authority: Authority, tool_name: str, arguments: dict[str, Any], executor: Any) -> dict[str, Any]:
        if not tool_name or not isinstance(arguments, dict) or not authority.allows(task, "execute"):
            self.metrics.authority_rejections_total.inc(reason="unauthorized_action")
            self.evidence.append("execution_rejected", task_id=task.task_id, tool_name=tool_name, failure_class="authority")
            return {"status": "blocked", "failure_class": "authority"}
        self.metrics.authority_validations_total.inc(outcome="accepted")
        self.evidence.append("execution_authorized", task_id=task.task_id, tool_name=tool_name, arguments_hash=_hash(arguments))
        try:
            result = executor(tool_name, arguments)
        except Exception as error:  # noqa: BLE001 - defensive blind except is intentional
            self.evidence.append("execution_failed", task_id=task.task_id, tool_name=tool_name, failure_class="execution", error=type(error).__name__)
            return {"status": "failed", "failure_class": "execution"}
        self.evidence.append("execution_verified", task_id=task.task_id, tool_name=tool_name, result_hash=_hash(result))
        return {"status": "executed", "result": result}
