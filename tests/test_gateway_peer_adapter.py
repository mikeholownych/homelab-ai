from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from orchestrator_runtime.capacity import CapacityTracker
from orchestrator_runtime.engines import GatewayPeerAdapter, adapter_for
from orchestrator_runtime.health import HealthManager
from orchestrator_runtime.metrics import MetricsRegistry
from orchestrator_runtime.runtime import CapabilityRegistry, WorkerRecord


MODEL_ID = "Qwen/Qwen4-35B-A3B"
ARTIFACT = "sha256:" + "a" * 64
RUNTIME_DIGEST = "sha256:" + "b" * 64
REVISION = "checkpoint-qwen4"


def peer_payload(*, healthy: bool = True, model_id: str = MODEL_ID, artifact: str = ARTIFACT,
                 runtime_digest: str = RUNTIME_DIGEST, revision: str = REVISION, expired: bool = False) -> dict:
    expiry = datetime.now(timezone.utc) + timedelta(hours=-1 if expired else 1)
    return {
        "status": "healthy" if healthy else "degraded",
        "ready": healthy,
        "workers": {
            "ms-s1-hrx-loom-qwen4": {
                "status": "healthy" if healthy else "unhealthy",
                "healthy": healthy,
                "engine": "hrx_loom",
                "model_id": model_id,
                "artifact_digest": artifact,
                "runtime_image_digest": runtime_digest,
                "revision": revision,
                "qualification_status": "provisional",
                "valid_until": expiry.isoformat(),
                "capacity": {
                    "engine": "hrx_loom", "engine_version": "0.3.0", "model_alias": MODEL_ID,
                    "ctx_per_slot": 32768, "slots_total": 4, "concurrency_limit": 4,
                },
                "capabilities": {"reasoning": {"available": True, "provenance": "declared"}},
                "engine_stats": {
                    "requests_running": 0.0, "requests_waiting": 0.0,
                    "pool_resident_tokens": 320.0, "pool_capacity_tokens": 2894800.0,
                    "pool_usage_ratio": 320 / 2894800, "prefix_cache_endpoints": 0.0,
                    "reasoning": "must not be forwarded",
                    "latency": {"ttft": {"count": 1, "sum": 0.2}, "prompt": {"secret": "drop"}},
                },
            }
        },
    }


class PeerServer:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.requests: list[tuple[str, str | None]] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                owner.requests.append((self.path, self.headers.get("Authorization")))
                body = json.dumps(owner.payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()


def make_worker(endpoint: str, token: str = "peer-token") -> WorkerRecord:
    now = datetime.now(timezone.utc)
    return WorkerRecord(
        worker_id="ms1-peer", public_model_id="engineering/qwen4-loom", model_id="engineering/qwen4-loom",
        revision=REVISION, artifact_digest=ARTIFACT, runtime_image_digest=RUNTIME_DIGEST,
        topology="hrx-loom-peer", gpu_assignment=("remote-integrated-gpu-0",),
        capabilities=frozenset({"navigation", "reasoning"}), context_limit=32768, max_concurrency=4,
        resource_envelope={"remote_worker_id": "ms-s1-hrx-loom-qwen4"}, evidence_ids=("peer-fixture",),
        registry_version=1, measured_at=now.isoformat(), valid_until=(now + timedelta(hours=1)).isoformat(),
        endpoint=endpoint, auth_token=token, pool="loom", engine="hrx_loom",
        remote_gateway_worker_id="ms-s1-hrx-loom-qwen4", remote_model_id=MODEL_ID,
    )


def test_gateway_peer_observes_exact_child_identity_and_capacity_without_inference() -> None:
    server = PeerServer(peer_payload())
    try:
        worker = make_worker(server.endpoint)
        adapter = adapter_for(
            worker.engine, worker.endpoint, worker.auth_token,
            remote_gateway_worker_id=worker.remote_gateway_worker_id,
            remote_model_id=worker.remote_model_id,
            remote_artifact_digest=worker.artifact_digest,
            remote_runtime_image_digest=worker.runtime_image_digest,
            remote_revision=worker.revision,
        )
        assert isinstance(adapter, GatewayPeerAdapter)
        observation = adapter.observe()
        assert observation is not None
        assert (observation.engine, observation.model_alias, observation.ctx_per_slot, observation.slots_total) == (
            "hrx_loom", MODEL_ID, 32768, 4,
        )
        assert observation.declared["reasoning"] is True
        assert server.requests == [("/health?strict=true", "Bearer peer-token")]

        stats = adapter.engine_stats(peer_payload()["workers"]["ms-s1-hrx-loom-qwen4"])
        assert stats is not None
        assert stats["pool_resident_tokens"] == 320.0
        assert stats["pool_capacity_tokens"] == 2894800.0
        assert "reasoning" not in stats
        assert "prompt" not in stats["latency"]
    finally:
        server.close()


def test_gateway_peer_fails_closed_on_model_or_artifact_mismatch() -> None:
    for payload, expected in (
        (peer_payload(expired=True), "remote_gateway_qualification_expired"),
        (peer_payload(model_id="unexpected-model"), "remote_gateway_model_mismatch"),
        (peer_payload(artifact="sha256:" + "c" * 64), "remote_gateway_artifact_mismatch"),
        (peer_payload(runtime_digest="sha256:" + "c" * 64), "remote_gateway_runtime_mismatch"),
        (peer_payload(revision="unexpected-revision"), "remote_gateway_revision_mismatch"),
        (peer_payload(healthy=False), "remote_gateway_not_ready"),
    ):
        server = PeerServer(payload)
        try:
            adapter = GatewayPeerAdapter(
                server.endpoint, "peer-token", "ms-s1-hrx-loom-qwen4",
                expected_model_id=MODEL_ID, expected_artifact_digest=ARTIFACT,
                expected_runtime_image_digest=RUNTIME_DIGEST, expected_revision=REVISION,
            )
            worker, error = adapter.inspect()
            assert worker is None
            assert error == expected
        finally:
            server.close()


def test_peer_health_imports_pool_telemetry_and_never_runs_local_recovery() -> None:
    server = PeerServer(peer_payload())
    try:
        worker = make_worker(server.endpoint)
        registry = CapabilityRegistry([worker])
        metrics = MetricsRegistry()
        health = HealthManager(registry, adapters={}, metrics=metrics, auto_start=False)
        assert health.probe_worker(worker.worker_id) is True
        assert health._engine_stats[worker.worker_id]["pool_resident_tokens"] == 320.0
        assert health._engine_stats[worker.worker_id]["pool_capacity_tokens"] == 2894800.0
        rendered = metrics.render_prometheus_text()
        assert 'aihost_engine_pool_resident_tokens{worker_id="ms1-peer",pool="loom",engine="hrx_loom"} 320' in rendered
        assert 'aihost_engine_pool_capacity_tokens{worker_id="ms1-peer",pool="loom",engine="hrx_loom"} 2894800' in rendered
        assert 'aihost_engine_prefix_cache_endpoints{worker_id="ms1-peer",pool="loom",engine="hrx_loom"} 0' in rendered
        assert server.requests and all(path == "/health?strict=true" for path, _ in server.requests)

        tracker = CapacityTracker(
            registry.snapshot,
            {worker.worker_id: adapter_for(
                worker.engine, worker.endpoint, worker.auth_token,
                remote_gateway_worker_id=worker.remote_gateway_worker_id,
                remote_model_id=worker.remote_model_id,
                remote_artifact_digest=worker.artifact_digest,
                remote_runtime_image_digest=worker.runtime_image_digest,
                remote_revision=worker.revision,
            )},
        )
        state = tracker.refresh(worker.worker_id)
        assert state is not None
        assert state.source == "observed"
        assert (state.ctx_per_slot, state.slots_total) == (32768, 4)
        assert tracker.mismatch(worker.worker_id) == {}

        called: list[str] = []
        health.auto_recovery_threshold = 1
        health.recovery_hook = lambda *_args: called.append("local-recovery")
        health.record_worker_observation(worker.worker_id, healthy=False, error="remote_gateway_not_ready")
        assert called == []
    finally:
        server.close()
