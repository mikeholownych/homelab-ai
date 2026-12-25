"""Deterministic, non-blocking health and readiness manager for the T5820 orchestrator.

Distinguishes gateway process liveness, scheduler readiness, and downstream worker health.
Guarantees fail-closed evaluation, bounded freshness, and zero inference side effects on scrape.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shlex
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Callable

logger = logging.getLogger(__name__)

from . import engine_stats
from .engines import GatewayPeerAdapter
from .watchdog import StallTracker

# Engine stats older than this are not published (they would look current but be stale).
ENGINE_STATS_MAX_AGE_SECONDS = 15.0

# Strict identifier for worker ids accepted by the auto-recovery command template.
# Prevents shell metacharacters in a worker id from reaching the executed command.
_WORKER_ID_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


def engine_stats_fresh(age: float) -> bool:
    """Reject future readings after clock changes as well as expired readings."""
    return 0 <= age <= ENGINE_STATS_MAX_AGE_SECONDS


# neutral engine-stat name -> registry attribute that exports it (all labelled worker_id, pool, engine)
_ENGINE_METRICS = {
    "requests_running": "engine_requests_running",
    "requests_waiting": "engine_requests_waiting",
    "kv_cache_usage": "engine_kv_cache_usage_ratio",
    "prefix_cache_hit_ratio": "engine_prefix_cache_hit_ratio",
    "generation_tokens_in_flight": "engine_generation_tokens_in_flight",
    "prompt_tokens_in_flight": "engine_prompt_tokens_in_flight",
    "prompt_tokens_total": "engine_prompt_tokens_total",
    "prompt_tokens_cached_total": "engine_prompt_tokens_cached_total",
    "generation_tokens_total": "engine_generation_tokens_total",
    "prompt_seconds_total": "engine_prompt_seconds_total",
    "generation_seconds_total": "engine_generation_seconds_total",
    "pool_resident_tokens": "engine_pool_resident_tokens",
    "pool_capacity_tokens": "engine_pool_capacity_tokens",
    "pool_usage_ratio": "engine_pool_usage_ratio",
    "prefix_cache_endpoints": "engine_prefix_cache_endpoints",
}

if TYPE_CHECKING:
    from orchestrator_runtime.metrics import MetricsRegistry
    from orchestrator_runtime.runtime import CapabilityRegistry, ProviderAdapter


@dataclass
class WorkerHealthState:
    """Observed health state for a single model worker."""

    worker_id: str
    healthy: bool
    status: str  # "healthy", "unhealthy", "stale", "unknown"
    last_observed_timestamp: float
    last_observed_iso: str
    check_duration_seconds: float = 0.0
    error_message: str | None = None
    consecutive_failures: int = 0
    observed_monotonic: float = field(default_factory=time.monotonic)

    def age(self, now: float) -> float:
        """Keep future wall timestamps invalid and bound freshness across clock adjustments."""
        elapsed = now - self.last_observed_timestamp
        return elapsed if elapsed < 0 else max(elapsed, time.monotonic() - self.observed_monotonic)


class HealthManager:
    """Manages worker health observations and evaluates gateway health and readiness."""

    def __init__(
        self,
        registry: CapabilityRegistry,
        adapters: dict[str, ProviderAdapter] | None = None,
        metrics: MetricsRegistry | None = None,
        *,
        max_freshness_seconds: float = 30.0,
        probe_interval_seconds: float = 10.0,
        start_time: float | None = None,
        auto_start: bool = False,
        scheduling_mode: str | None = None,
    ) -> None:
        self.registry = registry
        self.adapters = adapters or {}
        self.metrics = metrics
        self.max_freshness_seconds = max_freshness_seconds
        self.probe_interval_seconds = probe_interval_seconds
        self.start_time = start_time or time.time()
        self.scheduling_mode = scheduling_mode or os.environ.get("ORCHESTRATOR_SCHEDULING_MODE", "CONFIGURATION_B_PLUS")
        self._states: dict[str, WorkerHealthState] = {}
        self._engine_stats: dict[str, dict[str, Any]] = {}
        self._stalls = StallTracker()
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._poll_thread: threading.Thread | None = None
        self._stats_thread: threading.Thread | None = None
        self.stats_interval_seconds = max(0.5, float(os.environ.get("ORCHESTRATOR_ENGINE_STATS_INTERVAL_SECONDS", "1.0")))
        # Run after every probe cycle (the runtime re-observes worker capacity here, docs/design/01).
        self.cycle_hooks: list[Any] = []
        # Extra per-worker fields for /health supplied by the runtime (capacity, capabilities, drain, endpoint).
        self.worker_detail: Any = None
        self.cache_stats_supplier: Any = None
        self.warmup_enabled = os.environ.get("ORCHESTRATOR_WARMUP_PROBING_ENABLED", "true").lower() in ("true", "1", "yes")
        self.auto_recovery_threshold = int(os.environ.get("ORCHESTRATOR_AUTO_RECOVERY_THRESHOLD", "3"))
        self.auto_recovery_cooldown = float(os.environ.get("ORCHESTRATOR_AUTO_RECOVERY_COOLDOWN_SECONDS", "120.0"))
        self._last_recovery_time: dict[str, float] = {}
        self.recovery_hook: Any = None
        self.recovery_observer: Callable[[str, str], Any] | None = None
        self.eligible_workers: Callable[[], set[str]] | None = None

        # Initialize health states for all workers currently registered
        self._sync_registered_workers()

        if auto_start:
            self.start()

    def _sync_registered_workers(self) -> None:
        """Ensure all workers in the registry have an initial observation state."""
        now = time.time()
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            for worker_dict in self.registry.snapshot():
                wid = worker_dict["worker_id"]
                is_stopped = worker_dict.get("status") == "stopped"
                is_healthy = not is_stopped and bool(worker_dict.get("healthy", True))
                if wid not in self._states:
                    self._states[wid] = WorkerHealthState(
                        worker_id=wid,
                        healthy=is_healthy,
                        status="stopped" if is_stopped else "healthy" if is_healthy else "unhealthy",
                        last_observed_timestamp=now,
                        last_observed_iso=now_iso,
                        check_duration_seconds=0.0,
                        consecutive_failures=0 if is_healthy or is_stopped else 1,
                    )
                    if self.metrics:
                        self.metrics.worker_health_status.set(1.0 if is_healthy else 0.0, worker_id=wid)
                        self.metrics.worker_last_check_timestamp_seconds.set(now, worker_id=wid)
                        self.metrics.scheduler_worker_available.set(1.0 if is_healthy else 0.0, worker_id=wid)

    def record_worker_observation(
        self,
        worker_id: str,
        healthy: bool,
        duration: float = 0.0,
        error: str | None = None,
    ) -> None:
        """Record the outcome of an inference execution or background probe."""
        with self._lock:
            now = time.time()
            now_iso = datetime.now(timezone.utc).isoformat()
            self.registry.update_health(worker_id, healthy)
            prev = self._states.get(worker_id)
            consecutive = (0 if healthy else (prev.consecutive_failures + 1 if prev else 1))
            status = "healthy" if healthy else "unhealthy"
            self._states[worker_id] = WorkerHealthState(
                worker_id=worker_id,
                healthy=healthy,
                status=status,
                last_observed_timestamp=now,
                last_observed_iso=now_iso,
                check_duration_seconds=duration,
                error_message=error,
                consecutive_failures=consecutive,
            )

            if self.metrics:
                self.metrics.worker_health_status.set(1.0 if healthy else 0.0, worker_id=worker_id)
                self.metrics.worker_last_check_timestamp_seconds.set(now, worker_id=worker_id)
                self.metrics.worker_check_duration_seconds.set(duration, worker_id=worker_id)
                self.metrics.scheduler_worker_available.set(1.0 if healthy else 0.0, worker_id=worker_id)
                if not healthy and error:
                    err_type = "timeout" if ("timeout" in error.lower() or "timed out" in error.lower()) else "connection_error"
                    self.metrics.provider_errors_total.inc(worker_id=worker_id, error_type=err_type)

            worker = next((w for w in self.registry.snapshot() if w["worker_id"] == worker_id), None)
            # A peer gateway owns its recovery. Never pass a remote worker id to this host's local
            # recovery command; it could target an unrelated unit.
            remote_gateway_peer = bool(worker and worker.get("remote_gateway_worker_id"))
            if not healthy and not remote_gateway_peer and consecutive >= self.auto_recovery_threshold:
                last_rec = self._last_recovery_time.get(worker_id, 0.0)
                if now - last_rec >= self.auto_recovery_cooldown:
                    self._last_recovery_time[worker_id] = now
                    threading.Thread(
                        target=self.recover_worker,
                        args=(worker_id, f"consecutive_failures_{consecutive}"),
                        name=f"auto-recover-{worker_id}",
                        daemon=True,
                    ).start()

    def is_fresh_and_healthy(self, worker_id: str) -> bool:
        with self._lock:
            state = self._states.get(worker_id)
            return bool(state and state.healthy and 0 <= state.age(time.time()) <= self.max_freshness_seconds)

    def recover_worker(self, worker_id: str, reason: str = "manual") -> dict[str, Any]:
        """Trigger worker recovery action via configured command or handler."""
        result = {"worker_id": worker_id, "triggered": False, "reason": reason, "timestamp": time.time()}
        recovery_cmd = os.environ.get("ORCHESTRATOR_AUTO_RECOVERY_COMMAND")
        if recovery_cmd and recovery_cmd.strip():
            if not _WORKER_ID_RE.match(worker_id or ""):
                result["error"] = f"worker_id rejected (invalid identifier): {worker_id!r}"
                logger.warning("recover_worker %s: %s", worker_id, result["error"])
            else:
                try:
                    template_tokens = shlex.split(recovery_cmd)
                except ValueError as exc:
                    result["error"] = f"recovery command template could not be parsed: {exc}"
                    logger.warning("recover_worker %s: %s", worker_id, result["error"])
                else:
                    # Substitute {worker_id} per argument token and never invoke a shell,
                    # so operator-supplied templates and worker ids cannot inject commands.
                    args = [token.replace("{worker_id}", worker_id) for token in template_tokens]
                    import subprocess
                    try:
                        subprocess.Popen(args, shell=False)
                        result["triggered"] = True
                        result["command"] = " ".join(args)  # informational only; not shell-executed
                    except Exception as e:  # noqa: BLE001 - defensive blind except is intentional
                        result["error"] = str(e)
        if self.recovery_hook is not None:
            try:
                self.recovery_hook(worker_id, reason)
                result["triggered"] = True
            except Exception as e:  # noqa: BLE001 - defensive blind except is intentional
                result["error"] = str(e)
        if result["triggered"] and self.recovery_observer is not None:
            try:
                self.recovery_observer(worker_id, reason)
            except Exception as e:  # noqa: BLE001 - defensive blind except is intentional
                result["error"] = str(e)
        if result["triggered"] and self.metrics and hasattr(self.metrics, "worker_auto_recoveries_total"):
            try:
                self.metrics.worker_auto_recoveries_total.inc(worker_id=worker_id)
            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                pass
        return result

    def check(self, *, strict: bool = False) -> tuple[int, dict[str, Any]]:
        """Evaluate non-blocking operational health and return (http_status, json_dict).

        Does NOT make downstream network calls during evaluation.
        """
        with self._lock:
            self._sync_registered_workers()
            now = time.time()
            now_iso = datetime.now(timezone.utc).isoformat()
            registered_workers = {w["worker_id"]: w for w in self.registry.snapshot()}
            active_workers = {
                wid: worker for wid, worker in registered_workers.items()
                if worker.get("status") != "stopped"
            }
            total_registered = len(active_workers)

            worker_summaries: dict[str, dict[str, Any]] = {}
            healthy_count = 0
            unhealthy_count = 0
            stale_count = 0
            max_age = 0.0

            for wid, worker_record in registered_workers.items():
                if worker_record.get("status") == "stopped":
                    worker_summaries[wid] = {
                        "status": "stopped",
                        "healthy": False,
                        "expected_state": "stopped",
                        "blocked_reason": "operator_stopped",
                        "pool": worker_record.get("pool", "lead"),
                        "engine": worker_record.get("engine", "unknown"),
                        "engine_stats": None,
                        "public_model_id": worker_record.get("public_model_id", "unknown"),
                        "model_id": worker_record.get("model_id", "unknown"),
                        "last_observed_seconds_ago": None,
                        "last_check_timestamp": None,
                        "consecutive_failures": 0,
                    }
                    continue
                state = self._states.get(wid)
                if state is None:
                    worker_summaries[wid] = {
                        "status": "unknown",
                        "healthy": False,
                        "public_model_id": worker_record.get("public_model_id", "unknown"),
                        "model_id": worker_record.get("model_id", "unknown"),
                        "last_observed_seconds_ago": None,
                        "last_check_timestamp": None,
                        "consecutive_failures": 0,
                    }
                    unhealthy_count += 1
                    continue

                age = state.age(now)
                if age > max_age:
                    max_age = age

                is_stale = not 0 <= age <= self.max_freshness_seconds
                if is_stale:
                    status_str = "stale"
                    stale_count += 1
                    effective_healthy = False
                elif not state.healthy:
                    status_str = "unhealthy"
                    unhealthy_count += 1
                    effective_healthy = False
                else:
                    status_str = "healthy"
                    healthy_count += 1
                    effective_healthy = True

                published_stats = self._engine_stats.get(wid)
                if published_stats is not None and not engine_stats_fresh(now - published_stats["observed_at"]):
                    published_stats = None
                worker_summaries[wid] = {
                    "status": status_str,
                    "healthy": effective_healthy,
                    "pool": worker_record.get("pool", "lead"),
                    "engine": worker_record.get("engine", "unknown"),
                    "engine_stats": published_stats,
                    "public_model_id": worker_record.get("public_model_id", "unknown"),
                    "model_id": worker_record.get("model_id", "unknown"),
                    "last_observed_seconds_ago": round(max(0.0, age), 3),
                    "last_check_timestamp": state.last_observed_iso,
                    "consecutive_failures": state.consecutive_failures,
                }

        # Admission checks freshness while holding its own lock. Never call back
        # into admission for details or readiness while holding the health lock.
        if self.worker_detail is not None:
            for wid, summary in worker_summaries.items():
                try:
                    summary.update(self.worker_detail(wid))
                except Exception:  # noqa: BLE001 - detail is additive; health must still answer
                    pass
        eligible = (self.eligible_workers() if self.eligible_workers is not None else
                    {w.worker_id for w in self.registry.candidates(frozenset(), include_candidates=False)})
        available = sum(wid in eligible and summary["healthy"] for wid, summary in worker_summaries.items())

        # Deterministic status resolution
        if available == 0:
            overall_status = "unavailable"
            ready = False
            can_route = False
            http_status = HTTPStatus.SERVICE_UNAVAILABLE
        elif healthy_count == total_registered:
            overall_status = "healthy"
            ready = True
            can_route = True
            http_status = HTTPStatus.OK
        else:
            # At least one worker available: degraded but functional
            overall_status = "degraded"
            ready = True
            can_route = True
            http_status = HTTPStatus.SERVICE_UNAVAILABLE if strict else HTTPStatus.OK

        queued_work = 0
        active_work = 0
        if self.metrics:
            queued_work = int(self.metrics.scheduler_queued_work.get())
            active_work = int(self.metrics.scheduler_active_work.get())

        payload = {
            "status": overall_status,
            "ready": ready,
            "can_route": can_route,
            "timestamp": now_iso,
            "gateway": {
                "status": "alive",
                "uptime_seconds": round(now - self.start_time, 3),
                "pid": os.getpid(),
            },
            "scheduler": {
                "ready": can_route,
                "status": "ready" if can_route else "blocked",
                "scheduling_mode": self.scheduling_mode,
                "queued_work": queued_work,
                "active_work": active_work,
                "available_workers": available,
                "total_workers": total_registered,
                "configured_workers": len(registered_workers),
                "stopped_workers": len(registered_workers) - total_registered,
            },
            "workers": worker_summaries,
            "dependency_freshness": {
                "freshness_seconds": round(max_age, 3),
                "max_ttl_seconds": self.max_freshness_seconds,
                "is_stale": stale_count > 0,
            },
        }

        if getattr(self, "cache_stats_supplier", None) is not None:
            try:
                payload["cache"] = self.cache_stats_supplier()
            except Exception:  # noqa: BLE001 - cache stats are additive; health must still answer
                pass

        return int(http_status), payload

    def _warmup_worker(self, worker_record: dict[str, Any], endpoint: str, headers: dict[str, str]) -> bool:
        """Issue a synthetic 1-token prompt to warm up engine memory/kernels before admitting traffic."""
        model_id = worker_record.get("model_id") or worker_record.get("public_model_id") or "default"
        payload = json.dumps({
            "model": model_id,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
        }).encode("utf-8")
        warmup_headers = {**headers, "Content-Type": "application/json"}
        url = endpoint.rstrip("/") + "/v1/chat/completions"
        req = urllib.request.Request(url, data=payload, headers=warmup_headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return 200 <= resp.status < 300
        except Exception:  # noqa: BLE001 - defensive blind except is intentional
            return False

    def probe_worker(self, worker_id: str) -> bool:
        """Probe a single worker via lightweight non-inference /v1/models call or adapter check."""
        worker_record = None
        for w in self.registry.snapshot():
            if w["worker_id"] == worker_id:
                worker_record = w
                break
        if worker_record is None:
            return False
        if worker_record.get("status") == "stopped":
            # An operator-stopped worker is expected not to answer. Do not turn
            # that configured state into a health failure or alter its metrics.
            return False

        endpoint = worker_record.get("endpoint")
        auth_token = worker_record.get("auth_token")

        if endpoint and (endpoint.startswith("http://") or endpoint.startswith("https://")):
            remote_worker_id = worker_record.get("remote_gateway_worker_id")
            if remote_worker_id:
                peer = GatewayPeerAdapter(
                    endpoint, auth_token or "", remote_worker_id,
                    expected_model_id=worker_record.get("remote_model_id"),
                    expected_artifact_digest=worker_record.get("artifact_digest"),
                    expected_runtime_image_digest=worker_record.get("runtime_image_digest"),
                    expected_revision=worker_record.get("revision"),
                )
                t0 = time.monotonic()
                remote_worker, error = peer.inspect()
                elapsed = time.monotonic() - t0
                if error or remote_worker is None:
                    self.record_worker_observation(worker_id, healthy=False, duration=elapsed,
                                                   error=error or "remote_gateway_worker_unavailable")
                    return False
                self.record_worker_observation(worker_id, healthy=True, duration=elapsed)
                peer_headers = {"Authorization": f"Bearer {auth_token}"} if auth_token else {}
                self._collect_engine_stats(worker_record, endpoint, peer_headers, remote_worker=remote_worker)
                return True

            url = endpoint.rstrip("/") + "/v1/models"
            headers = {}
            if auth_token:
                headers["Authorization"] = f"Bearer {auth_token}"
            req = urllib.request.Request(url, headers=headers, method="GET")
            t0 = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=2.0) as resp:
                    elapsed = time.monotonic() - t0
                    if 200 <= resp.status < 300:
                        prev = self._states.get(worker_id)
                        was_down = (prev is None) or (not prev.healthy)
                        if was_down and self.warmup_enabled:
                            warm_ok = self._warmup_worker(worker_record, endpoint, headers)
                            if not warm_ok:
                                self.record_worker_observation(worker_id, healthy=False, duration=elapsed, error="warmup_failed")
                                return False
                        self.record_worker_observation(worker_id, healthy=True, duration=elapsed)
                        self._collect_engine_stats(worker_record, endpoint, headers)
                        return True
                    else:
                        self.record_worker_observation(worker_id, healthy=False, duration=elapsed, error=f"http_{resp.status}")
                        return False
            except Exception as exc:  # noqa: BLE001 - defensive blind except is intentional
                elapsed = time.monotonic() - t0
                self.record_worker_observation(worker_id, healthy=False, duration=elapsed, error=str(exc))
                return False
        else:
            is_healthy = bool(worker_record.get("healthy", True))
            self.record_worker_observation(worker_id, healthy=is_healthy, duration=0.0)
            return is_healthy

    def _collect_engine_stats(self, worker_record: dict[str, Any], endpoint: str, headers: dict[str, str], *,
                              remote_worker: dict[str, Any] | None = None) -> None:
        """Best-effort read of the engine's own metrics, re-published in a neutral shape.

        Never affects health: a failure here only leaves the previous stats in place until they age
        out of the published view (see ENGINE_STATS_MAX_AGE_SECONDS).
        """
        engine = worker_record.get("engine", "unknown")
        if engine in ("unknown", "", None):
            return
        try:
            if worker_record.get("remote_gateway_worker_id"):
                peer = GatewayPeerAdapter(
                    endpoint, worker_record.get("auth_token") or "", worker_record["remote_gateway_worker_id"],
                    expected_model_id=worker_record.get("remote_model_id"),
                    expected_artifact_digest=worker_record.get("artifact_digest"),
                    expected_runtime_image_digest=worker_record.get("runtime_image_digest"),
                    expected_revision=worker_record.get("revision"),
                )
                if remote_worker is None:
                    remote_worker, error = peer.inspect()
                    if error or remote_worker is None:
                        self._engine_unreachable(worker_record, RuntimeError(error or "remote_gateway_unavailable"))
                        return
                stats = peer.engine_stats(remote_worker)
                if stats is None:
                    return
            else:
                # Strata exposes its Prometheus text at /metrics/prometheus; /metrics is its JSON monitor view.
                metrics_path = worker_record.get("metrics_path") or ("/metrics/prometheus" if engine == "strata" else "/metrics")
                req = urllib.request.Request(endpoint.rstrip("/") + metrics_path, headers=headers, method="GET")
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    body = resp.read(4_000_000).decode("utf-8", errors="replace")
                slots = None
                if engine in ("llama.cpp", "strata"):
                    # Live per-request progress (KV occupancy, in-flight tokens); optional and never fatal.
                    try:
                        slots_req = urllib.request.Request(endpoint.rstrip("/") + "/slots", headers=headers, method="GET")
                        with urllib.request.urlopen(slots_req, timeout=2.0) as slots_resp:
                            slots = json.loads(slots_resp.read(4_000_000).decode("utf-8", errors="replace"))
                    except Exception:  # noqa: BLE001 - defensive blind except is intentional
                        slots = None
                stats = engine_stats.extract(engine, body, slots)
        except Exception as exc:  # noqa: BLE001 - defensive blind except is intentional
            self._engine_unreachable(worker_record, exc)
            return
        if stats is not None and self.metrics is not None:
            # llama.cpp has no completion counter or latency histograms; fill those from the gateway's
            # own per-worker observations. Engine-provided values are never overwritten.
            try:
                wid = worker_record["worker_id"]
                stats = engine_stats.with_observed(
                    stats,
                    requests_completed=self.metrics.inference_completions_total.get_partial(
                        worker_id=wid, outcome="completed"),
                    ttft=self.metrics.inference_ttft_seconds.get_distribution(worker_id=wid),
                )
            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                pass
            if engine == "hrx_loom":
                # Loom v0.3.0 reports cached tokens in completion usage, not /metrics. Aggregate only
                # provider-reported prompt usage so this ratio never mixes estimated gateway counts.
                try:
                    wid = worker_record["worker_id"]
                    model = str(worker_record.get("public_model_id") or worker_record.get("model_id") or "")
                    prompt_total = self.metrics.inference_prompt_tokens_total.get_partial(
                        worker_id=wid, model=model, source="provider")
                    cached_total = self.metrics.inference_prompt_tokens_cached_total.get_partial(
                        worker_id=wid, model=model)
                    stats["provider_prompt_tokens_total"] = prompt_total
                    stats["prompt_tokens_cached_total"] = cached_total
                    if prompt_total > 0:
                        stats["prefix_cache_hit_ratio"] = min(1.0, cached_total / prompt_total)
                        stats["prefix_cache_hit_ratio_source"] = "provider_usage"
                except Exception:  # noqa: BLE001 - defensive blind except is intentional
                    pass
        if stats is not None:
            stats["observed_at"] = time.time()
            with self._lock:
                engine_stats.with_live_counters(stats, self._engine_stats.get(worker_record["worker_id"]))
                self._engine_stats[worker_record["worker_id"]] = stats
            self._export_engine_metrics(worker_record, stats)

    def _engine_labels(self, worker_record: dict[str, Any]) -> dict[str, str]:
        return {"worker_id": worker_record["worker_id"], "pool": str(worker_record.get("pool", "lead")),
                "engine": str(worker_record.get("engine", "unknown"))}

    def _export_engine_metrics(self, worker_record: dict[str, Any], stats: dict[str, Any]) -> None:
        """Republish engine state as Prometheus series; a value the engine does not report is removed, not zeroed."""
        if not self.metrics:
            return
        labels = self._engine_labels(worker_record)
        self._export_stall(worker_record["worker_id"], stats, labels)
        for key, attribute in _ENGINE_METRICS.items():
            metric = getattr(self.metrics, attribute)
            value = stats.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                metric.set(float(value), **labels)
            else:
                metric.remove(**labels)
        # Re-export NVMe MoE streaming gauges when reported by the worker engine.
        model_label = str(worker_record.get("model_id") or worker_record.get("public_model_id") or "unknown")
        nvme_labels = {"worker_id": worker_record["worker_id"], "model": model_label}
        bw = stats.get("nvme_stream_bandwidth_bytes_per_sec")
        if isinstance(bw, (int, float)) and not isinstance(bw, bool):
            self.metrics.nvme_stream_bandwidth_bytes_per_sec.set(float(bw), **nvme_labels)
        io_wait = stats.get("nvme_io_wait_ratio")
        if isinstance(io_wait, (int, float)) and not isinstance(io_wait, bool):
            self.metrics.nvme_io_wait_ratio.set(float(io_wait), **nvme_labels)

    @staticmethod
    def _is_timeout(exc: BaseException) -> bool:
        return isinstance(exc, (TimeoutError, socket.timeout)) or (
            isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, (TimeoutError, socket.timeout)))

    def _engine_unreachable(self, worker_record: dict[str, Any], exc: BaseException) -> None:
        """A failed stats read. A *timeout* from a worker that was running work is a stall (the wedged main loop cannot answer
        /metrics either), so the stall clock keeps counting; a refused connection or an HTTP error (crash, model loading) is the
        health checker's business and clears the stall state instead of guessing."""
        worker_id = worker_record["worker_id"]
        if not self.metrics:
            return
        labels = self._engine_labels(worker_record)
        if self._is_timeout(exc) and self._stalls.active(worker_id):
            self.metrics.engine_stalled_seconds.set(self._stalls.unresponsive(worker_id, time.monotonic()), **labels)
        else:
            self._stalls.forget(worker_id)
            self.metrics.engine_stalled_seconds.remove(**labels)

    _PROGRESS_KEYS = ("prompt_tokens_in_flight", "generation_tokens_in_flight", "prompt_tokens_total", "generation_tokens_total")

    def _export_stall(self, worker_id: str, stats: dict[str, Any], labels: dict[str, str]) -> None:
        """Watchdog input: how long the engine has been running work without progress or stalled on PCIe/NVMe I/O."""
        def counter(value: Any) -> bool:
            return type(value) in (int, float) and math.isfinite(value) and value >= 0

        known = [float(stats[k]) for k in self._PROGRESS_KEYS if counter(stats.get(k))]
        running = stats.get("requests_running")
        if not counter(running) or (running > 0 and not known):
            # A partial scrape cannot prove progress. Keep the last good baseline
            # so an unchanged counter on the next scrape cannot look like recovery.
            self.metrics.engine_stalled_seconds.remove(**labels)
            return
        raw_io_wait = stats.get("nvme_io_wait_ratio")
        io_wait = float(raw_io_wait) if isinstance(raw_io_wait, (int, float)) and not isinstance(raw_io_wait, bool) else None
        stalled = self._stalls.update(
            worker_id,
            time.monotonic(),
            running,
            sum(known) if known else None,
            nvme_io_wait_ratio=io_wait,
        )
        self.metrics.engine_stalled_seconds.set(stalled, **labels)

    def _retire_engine_metrics(self, worker_record: dict[str, Any]) -> None:
        if not self.metrics:
            return
        labels = self._engine_labels(worker_record)
        if not self._stalls.active(worker_record["worker_id"]):  # an unresponsive worker keeps its stall series: that is the alarm
            self.metrics.engine_stalled_seconds.remove(**labels)
        for attribute in _ENGINE_METRICS.values():
            getattr(self.metrics, attribute).remove(**labels)

    def collect_all_engine_stats(self) -> None:
        """Refresh engine statistics for every worker (independent of health probing)."""
        for w in self.registry.snapshot():
            if w.get("status") == "stopped":
                self._stalls.forget(w["worker_id"])
                if self.metrics:
                    self.metrics.engine_stalled_seconds.remove(**self._engine_labels(w))
                continue
            endpoint, token = w.get("endpoint"), w.get("auth_token")
            if not endpoint or not str(endpoint).startswith(("http://", "https://")):
                continue
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            if self.metrics:
                self.metrics.worker_info.set(
                    1.0, worker_id=w["worker_id"], pool=str(w.get("pool", "lead")), engine=str(w.get("engine", "unknown")),
                    model=str(w.get("model_id", "unknown")), gpu=",".join(str(g) for g in w.get("gpu_assignment") or []) or "unknown")
            self._collect_engine_stats(w, endpoint, headers)
            # A reading that has aged out must disappear from the scrape instead of freezing at its last value.
            with self._lock:
                published = self._engine_stats.get(w["worker_id"])
                stale = published is not None and not engine_stats_fresh(time.time() - published["observed_at"])
            if stale:
                self._retire_engine_metrics(w)

    def _stats_loop(self) -> None:
        """Frequent, lightweight engine-stats refresh so monitors can derive smooth token rates."""
        while not self._stop_event.is_set():
            try:
                self.collect_all_engine_stats()
            except Exception:  # noqa: BLE001 - stats loop must keep running despite one worker scrape failure
                pass
            if self._stop_event.wait(self.stats_interval_seconds):
                break

    def probe_all(self) -> None:
        """Probe all currently registered workers, then run the cycle hooks (capacity re-observation)."""
        for w in self.registry.snapshot():
            if w.get("status") == "stopped":
                continue
            self.probe_worker(w["worker_id"])
        for hook in list(self.cycle_hooks):
            try:
                hook()
            except Exception:  # noqa: BLE001 - a hook must never stop health probing
                pass

    def _poll_loop(self) -> None:
        """Periodic background polling loop that refreshes worker health."""
        # Initial probe
        try:
            self.probe_all()
        except Exception:  # noqa: BLE001 - poll loop must keep probing despite one cycle failure
            pass

        while not self._stop_event.is_set():
            if self._stop_event.wait(self.probe_interval_seconds):
                break
            try:
                self.probe_all()
            except Exception:  # noqa: BLE001 - defensive blind except is intentional
                pass

    def start(self) -> None:
        """Start background polling thread."""
        with self._lock:
            if self._poll_thread is not None and self._poll_thread.is_alive():
                return
            self._stop_event.clear()
            self._poll_thread = threading.Thread(
                target=self._poll_loop, daemon=True, name="HealthManagerPoller"
            )
            self._poll_thread.start()
            self._stats_thread = threading.Thread(target=self._stats_loop, daemon=True, name="EngineStatsPoller")
            self._stats_thread.start()

    def stop(self) -> None:
        """Stop background polling thread."""
        self._stop_event.set()
        if self._poll_thread is not None:
            self._poll_thread.join(timeout=2.0)
        if self._stats_thread is not None:
            self._stats_thread.join(timeout=2.0)
