from __future__ import annotations

import faulthandler
import hashlib
import json
import os
import signal
import ssl
import sys
import threading
import time
from pathlib import Path
from typing import Any

from orchestrator_gateway.server import GatewayServer, create_gateway
from orchestrator_runtime.aiops import Correlator
from orchestrator_runtime import (
    CapabilityRegistry,
    ClientRegistry,
    EvidenceStore,
    GuardrailScanner,
    HealthManager,
    MetricsRegistry,
    OpenAIProviderAdapter,
    OrchestratorRuntime,
    Router,
    WorkerRecord,
)
from orchestrator_runtime.cais import CaisService
from orchestrator_runtime.smart_router import QualityModel


def read_secret(name: str, file_name: str | None = None) -> str:
    path = os.environ.get(file_name) if file_name else None
    if path and Path(path).exists():
        return Path(path).read_text(encoding="utf-8").strip()
    return os.environ.get(name, "")


def _credential_path(token_file: str) -> Path:
    path = Path(token_file)
    if path.is_absolute():
        return path
    root = os.environ.get("CREDENTIALS_DIRECTORY")
    if not root:
        raise RuntimeError("relative worker credential requires CREDENTIALS_DIRECTORY")
    return Path(root) / path


def _capacity_surface(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        path = Path(value)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[1] / path
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"capacity surface {value!r} must be a JSON object")
        return loaded
    raise ValueError("worker capacity_surface must be an object or a profile path")


def worker_records() -> list[WorkerRecord]:
    specs = os.environ.get("ORCHESTRATOR_WORKER_SPECS")
    if specs:
        records = []
        for spec in json.loads(specs):
            # A deliberately auth-less backend is permitted only when the host inventory opts in
            # with auth_mode=none. Its listener must remain private (validated by the Ansible role).
            if spec.get("state", "running") == "stopped":
                continue
            auth_mode = spec.get("auth_mode", "bearer")
            if auth_mode not in {"bearer", "none"}:
                raise ValueError(f"unsupported worker auth_mode for {spec.get('worker_id', '<unknown>')}")
            token = None if auth_mode == "none" else _credential_path(spec["token_file"]).read_text(encoding="utf-8").strip()
            records.append(
                WorkerRecord(
                    worker_id=spec["worker_id"],
                    public_model_id=spec["public_model_id"],
                    model_id=spec["model_id"],
                    revision=spec["revision"],
                    artifact_digest=spec["artifact_digest"],
                    runtime_image_digest=spec["runtime_image_digest"],
                    topology=spec["topology"],
                    gpu_assignment=tuple(spec["gpu_assignment"]),
                    capabilities=frozenset(spec["capabilities"]),
                    context_limit=int(spec["context_limit"]),
                    max_concurrency=int(spec["max_concurrency"]),
                    resource_envelope=spec.get("resource_envelope", {}),
                    evidence_ids=tuple(spec["evidence_ids"]),
                    registry_version=int(spec.get("registry_version", 1)),
                    measured_at=spec["measured_at"],
                    valid_until=spec["valid_until"],
                    status=spec.get("status", "measured"),
                    endpoint=spec["endpoint"],
                    auth_token=token,
                    pool=spec.get("pool", "lead"),
                    engine=spec.get("engine", "unknown"),
                    reasoning_budget=spec.get("reasoning_budget"),
                    role=spec.get("role", "production"),
                    hardware_class=spec.get("hardware_class", "unspecified"),
                    remote_gateway_worker_id=spec.get("remote_gateway_worker_id"),
                    remote_model_id=spec.get("remote_model_id"),
                    capacity_surface=_capacity_surface(spec.get("capacity_surface")),
                )
            )
        return records

    worker_endpoint = os.environ["ORCHESTRATOR_WORKER_ENDPOINT"]
    worker_token = read_secret("ORCHESTRATOR_WORKER_TOKEN", "ORCHESTRATOR_WORKER_TOKEN_FILE")
    worker_id = os.environ.get("ORCHESTRATOR_WORKER_ID", "live-worker-1")
    return [
        WorkerRecord(
            worker_id=worker_id,
            public_model_id=os.environ.get("ORCHESTRATOR_PUBLIC_MODEL_ID", "engineering/default"),
            model_id=os.environ["ORCHESTRATOR_MODEL_ID"],
            revision=os.environ["ORCHESTRATOR_MODEL_REVISION"],
            artifact_digest=os.environ["ORCHESTRATOR_ARTIFACT_DIGEST"],
            runtime_image_digest=os.environ["ORCHESTRATOR_RUNTIME_IMAGE_DIGEST"],
            topology=os.environ.get("ORCHESTRATOR_TOPOLOGY", "unknown"),
            gpu_assignment=tuple(filter(None, os.environ.get("ORCHESTRATOR_GPU_ASSIGNMENT", "").split(","))),
            capabilities=frozenset(filter(None, os.environ.get("ORCHESTRATOR_CAPABILITIES", "navigation").split(","))),
            context_limit=int(os.environ.get("ORCHESTRATOR_CONTEXT_LIMIT", "16384")),
            max_concurrency=int(os.environ.get("ORCHESTRATOR_MAX_CONCURRENCY", "1")),
            resource_envelope={"source": "environment"},
            evidence_ids=(os.environ["ORCHESTRATOR_EVIDENCE_ID"],),
            registry_version=int(os.environ.get("ORCHESTRATOR_REGISTRY_VERSION", "1")),
            measured_at=os.environ["ORCHESTRATOR_MEASURED_AT"],
            valid_until=os.environ["ORCHESTRATOR_VALID_UNTIL"],
            endpoint=worker_endpoint,
            auth_token=worker_token,
            capacity_surface=_capacity_surface(os.environ.get("ORCHESTRATOR_CAPACITY_SURFACE")),
        )
    ]


def load_router(workers: list[WorkerRecord]) -> Router | None:
    """Build the route table from ORCHESTRATOR_ROUTES / ORCHESTRATOR_MODEL_ALIASES.

    An invalid table, one that references a pool with no registered worker, or one whose ordinary rules could route
    production traffic to a candidate pool, aborts start-up (fail closed) instead of silently routing somewhere
    unintended. Candidate pools are reachable only through qualification aliases, canary and shadow (R4).
    """
    raw_routes = os.environ.get("ORCHESTRATOR_ROUTES")
    if not raw_routes:
        return None
    quality_raw = os.environ.get("ORCHESTRATOR_POOL_QUALITY_WEIGHTS", "{}")
    quality_model = QualityModel(json.loads(quality_raw) if quality_raw else None)
    router = Router.from_config(
        json.loads(raw_routes),
        json.loads(os.environ.get("ORCHESTRATOR_MODEL_ALIASES", "{}")),
        quality_model=quality_model,
    )
    known = {worker.pool for worker in workers}
    missing = router.referenced_pools() - known
    if missing:
        raise RuntimeError(f"route table references pools with no worker: {sorted(missing)}")
    candidate_pools = {w.pool for w in workers if w.role == "candidate"}
    for rule in router.rules:
        leaked = ({rule.pool, *rule.fallback} & candidate_pools)
        if leaked:
            raise RuntimeError(f"rule '{rule.rule_id}' routes ordinary traffic to candidate pool(s) {sorted(leaked)}")
    for name, alias in router.alias_specs.items():
        if alias.pool in candidate_pools and alias.scope != "qualification":
            raise RuntimeError(f"alias '{name}' exposes candidate pool '{alias.pool}' without the qualification scope")
    return router


def seal_predecessors(paths: str) -> list[dict[str, object]]:
    """R11: earlier chains that cannot be continued are sealed, not rewritten. Their sha256 is taken here, when the new
    chain starts and nothing writes to them any more, and recorded in the new chain's genesis record."""
    sealed = []
    for path in paths.split():
        try:
            digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            with Path(path).open(encoding="utf-8", errors="replace") as stream:
                lines = sum(1 for _ in stream)
            sealed.append({"path": path, "sha256": digest, "records": lines})
        except OSError as error:
            sealed.append({"path": path, "unreadable": type(error).__name__})
    return sealed


def load_guardrails() -> GuardrailScanner | None:
    """Build the inline guardrail scanner from the configured gateway policy.

    ``enforce`` rejects violating requests; ``monitor`` flags and records them without blocking.
    The switch defaults to enforce so a deployment cannot silently lose DLP coverage.
    """
    policy = (os.environ.get("ORCHESTRATOR_GUARDRAIL_POLICY")
              or os.environ.get("ORCHESTRATOR_GUARDRAIL_MODE")
              or "enforce").strip().lower()
    if policy in ("off", "none", "disabled"):
        return None
    if policy not in ("monitor", "enforce"):
        raise RuntimeError(f"unsupported ORCHESTRATOR_GUARDRAIL_POLICY {policy!r}; expected monitor or enforce")
    truthy = ("1", "true", "yes", "on")
    detect_secrets = os.environ.get("ORCHESTRATOR_GUARDRAIL_DETECT_SECRETS", "true").strip().lower() in truthy
    detect_injection = os.environ.get("ORCHESTRATOR_GUARDRAIL_DETECT_INJECTION", "true").strip().lower() in truthy
    return GuardrailScanner(
        action="flag" if policy == "monitor" else "reject",
        detect_secrets=detect_secrets,
        detect_injection=detect_injection,
    )


def load_clients() -> ClientRegistry:
    """Per-client registry (R6) when configured; otherwise the legacy bearer tokens become workload clients."""
    state = os.environ.get("ORCHESTRATOR_STATE_DIR")
    state_path = Path(state) / "client-usage.json" if state else None
    registry_file = os.environ.get("ORCHESTRATOR_CLIENTS_FILE")
    if registry_file:
        return ClientRegistry.from_file(registry_file, state_path=state_path)
    tokens = [("default", read_secret("ORCHESTRATOR_CLIENT_TOKEN", "ORCHESTRATOR_CLIENT_TOKEN_FILE"))]
    extra = os.environ.get("ORCHESTRATOR_CLIENT_TOKEN_EXTRA_FILE")
    if extra and Path(extra).exists():
        tokens.append(("opencode", Path(extra).read_text(encoding="utf-8").strip()))
    return ClientRegistry.from_tokens([(cid, t) for cid, t in tokens if t])


def main() -> None:
    workers = worker_records()
    registry = CapabilityRegistry(workers)
    metrics = MetricsRegistry()
    adapters = {
        worker.worker_id: OpenAIProviderAdapter(
            worker.endpoint or "", worker.auth_token or "", worker.model_id,
            gateway_peer=bool(worker.remote_gateway_worker_id),
        )
        for worker in workers
    }
    scheduling_mode = os.environ.get("ORCHESTRATOR_SCHEDULING_MODE", "CONFIGURATION_B_PLUS")
    health = HealthManager(registry, adapters, metrics, probe_interval_seconds=10.0, auto_start=False,
                           scheduling_mode=scheduling_mode)
    router = load_router(workers)
    evidence = EvidenceStore(os.environ.get("ORCHESTRATOR_EVIDENCE_PATH", "orchestrator-evidence.jsonl"))
    if evidence.head is None:
        evidence.genesis(release=os.environ.get("ORCHESTRATOR_RELEASE_ID", "unknown"),
                         sealed_predecessors=seal_predecessors(os.environ.get("ORCHESTRATOR_EVIDENCE_PREDECESSORS", "")))
    state_dir = os.environ.get("ORCHESTRATOR_STATE_DIR")
    capability_evidence = json.loads(os.environ.get("ORCHESTRATOR_CAPABILITY_EVIDENCE", "{}") or "{}")
    runtime = OrchestratorRuntime(
        registry,
        adapters,
        evidence,
        diagnostic_lineage=os.environ.get("ORCHESTRATOR_DIAGNOSTIC_LINEAGE") == "true",
        guardrails=load_guardrails(),
        metrics=metrics,
        health=health,
        scheduling_mode=scheduling_mode,
        router=router,
        capability_evidence=capability_evidence,
        state_path=Path(state_dir) / "gateway-state.json" if state_dir else None,
        cais=CaisService(os.environ.get("ORCHESTRATOR_CAIS_MODE", "off").strip().lower(),
                         os.environ.get("ORCHESTRATOR_CAIS_DIR"), state_dir, evidence=evidence, metrics=metrics),
    )
    runtime.clients = load_clients()
    health.start()

    monitoring_token = read_secret("ORCHESTRATOR_MONITORING_TOKEN", "ORCHESTRATOR_MONITORING_TOKEN_FILE") or None
    allow_worker_pinning = os.environ.get("ORCHESTRATOR_ALLOW_WORKER_PINNING") == "true"
    engine = os.environ.get("ORCHESTRATOR_SERVER_ENGINE", "sync").strip().lower()
    servers: list[Any] = []

    # Loopback listener: monitoring only (vllm-top, node textfile, readiness). Workload here is refused.
    local_host = os.environ.get("ORCHESTRATOR_HOST", "127.0.0.1")
    local_port = int(os.environ.get("ORCHESTRATOR_PORT", "8010"))
    local_mode = os.environ.get("ORCHESTRATOR_LOCAL_LISTENER_MODE", "local")
    remote_host = os.environ.get("ORCHESTRATOR_REMOTE_HOST")

    max_body_bytes = int(os.environ.get("ORCHESTRATOR_MAX_BODY_BYTES", "1000000"))
    if engine == "asgi":
        from orchestrator_gateway.asgi import AsgiServerWrapper, create_asgi_gateway
        local_app = create_asgi_gateway(
            runtime, clients=runtime.clients, monitoring_token=monitoring_token,
            require_monitoring_auth=os.environ.get("ORCHESTRATOR_REQUIRE_MONITORING_AUTH") == "true",
            allow_worker_pinning=allow_worker_pinning, listener=local_mode,
            max_body_bytes=max_body_bytes)
        servers.append(AsgiServerWrapper(local_app, local_host, local_port))

        if remote_host:
            cert, key = os.environ.get("ORCHESTRATOR_TLS_CERT"), os.environ.get("ORCHESTRATOR_TLS_KEY")
            if not cert or not key:
                raise RuntimeError("the remote listener requires ORCHESTRATOR_TLS_CERT and ORCHESTRATOR_TLS_KEY")
            ca_cert = os.environ.get("ORCHESTRATOR_TLS_CA_CERT")
            require_client_cert = os.environ.get("ORCHESTRATOR_TLS_REQUIRE_CLIENT_CERT") == "true"
            cert_reqs = ssl.CERT_REQUIRED if require_client_cert else (ssl.CERT_OPTIONAL if ca_cert else ssl.CERT_NONE)
            remote_port = int(os.environ.get("ORCHESTRATOR_REMOTE_PORT", "8443"))
            remote_app = create_asgi_gateway(
                runtime, clients=runtime.clients, monitoring_token=monitoring_token,
                require_monitoring_auth=True, allow_worker_pinning=allow_worker_pinning,
                listener="remote",
                max_body_bytes=max_body_bytes)
            servers.append(AsgiServerWrapper(
                remote_app, remote_host, remote_port,
                ssl_keyfile=key, ssl_certfile=cert,
                ssl_ca_certs=ca_cert, ssl_cert_reqs=cert_reqs,
            ))
    else:
        servers.append(GatewayServer((local_host, local_port), create_gateway(
            runtime, clients=runtime.clients, monitoring_token=monitoring_token,
            require_monitoring_auth=os.environ.get("ORCHESTRATOR_REQUIRE_MONITORING_AUTH") == "true",
            allow_worker_pinning=allow_worker_pinning, listener=local_mode,
            max_body_bytes=max_body_bytes)))

        # Remote listener: the only workload entry point (TLS; requests from the host's own addresses are refused).
        if remote_host:
            remote = GatewayServer((remote_host, int(os.environ.get("ORCHESTRATOR_REMOTE_PORT", "8443"))), create_gateway(
                runtime, clients=runtime.clients, monitoring_token=monitoring_token, require_monitoring_auth=True,
                allow_worker_pinning=allow_worker_pinning, listener="remote", max_body_bytes=max_body_bytes))
            cert, key = os.environ.get("ORCHESTRATOR_TLS_CERT"), os.environ.get("ORCHESTRATOR_TLS_KEY")
            if not cert or not key:
                raise RuntimeError("the remote listener requires ORCHESTRATOR_TLS_CERT and ORCHESTRATOR_TLS_KEY")
            ca_cert = os.environ.get("ORCHESTRATOR_TLS_CA_CERT")
            require_client_cert = os.environ.get("ORCHESTRATOR_TLS_REQUIRE_CLIENT_CERT") == "true"
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(cert, key)
            if ca_cert:
                context.load_verify_locations(cafile=ca_cert)
                context.verify_mode = ssl.CERT_REQUIRED if require_client_cert else ssl.CERT_OPTIONAL
            remote.socket = context.wrap_socket(remote.socket, server_side=True)
            servers.append(remote)

    grace = float(os.environ.get("ORCHESTRATOR_SHUTDOWN_GRACE_SECONDS", "30"))

    def stop_sequence() -> None:  # R12
        runtime.begin_shutdown()
        for server in servers:
            server.shutdown()  # stop accepting; in-flight handler threads continue
        drained = runtime.wait_idle(grace)
        for server in servers:
            close = getattr(server, "server_close", None)
            if close is not None:
                close()
        for executor_name in ("http_dispatch", "http_tokenize"):
            executor = getattr(runtime, executor_name, None)
            if executor is not None:
                executor.shutdown()
        runtime.save_state()
        if runtime.clients is not None:
            runtime.clients.save_state()
        evidence.append("gateway_stopped", graceful=drained, inflight_at_exit=runtime.inflight_count())
        health.stop()

    def reload_sequence() -> None:
        try:
            result = runtime.reload_config()
        except Exception as exc:  # noqa: BLE001 - defensive blind except is intentional
            print(f"Failed to hot-reload gateway configuration: {exc}", file=sys.stderr, flush=True)
            result = None

        if runtime.cais is not None and runtime.cais.enabled:
            # never raises: a failed load leaves CAIS failing closed, legacy routing untouched. Going through the
            # runtime also cancels in-flight work whose qualification the delivered ledger withdrew.
            runtime.cais_reload()
        if result is not None:
            evidence.append("configuration_reloaded", clients_count=result["clients_count"],
                            rules_count=result["rules_count"])

        # Resolve open incidents for workers no longer in the active registry (e.g. MiniCPM5 retired).
        try:
            active_worker_ids = {w["worker_id"] for w in runtime.registry.snapshot()}
            reconciler = Correlator(Path("/var/lib/local-ai/incidents"))
            resolved = reconciler.reconcile_workers(active_worker_ids)
            if resolved:
                ids = ", ".join(r["id"][:12] for r in resolved)
                print(f"AIOps reconciliation: resolved {len(resolved)} retired-worker incident(s): {ids}",
                      file=sys.stderr, flush=True)
        except Exception as exc:  # noqa: BLE001 - defensive blind except is intentional
            print(f"AIOps reconciliation failed: {exc}", file=sys.stderr, flush=True)

    serve_until_stopped(servers, stop_sequence, reload_sequence=reload_sequence)
    sys.exit(0)


def serve_until_stopped(servers: list, stop_sequence, reload_sequence=None, poll_seconds: float = 0.5) -> None:
    """Run every listener until SIGTERM/SIGINT, then run ``stop_sequence`` on the main thread.

    The signal handler only records the signal: starting a thread (or touching any lock) inside a handler can deadlock
    when the signal interrupts the main thread while it holds a threading lock, which once left a stop hanging until
    systemd's SIGKILL (2026-10-09). The main thread waits in bounded steps, so a pending handler always runs promptly.
    SIGUSR1 dumps every thread's stack to stderr (the journal) for diagnosing a stuck process.
    SIGHUP requests dynamic configuration hot-reloading on the main thread."""
    received: list[int] = []
    reload_requested: list[int] = []
    signal.signal(signal.SIGTERM, lambda signum, frame: received.append(signum))
    signal.signal(signal.SIGINT, lambda signum, frame: received.append(signum))
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, lambda signum, frame: reload_requested.append(signum))
    faulthandler.register(signal.SIGUSR1, all_threads=True)
    threads = [threading.Thread(target=s.serve_forever, name=f"listener-{i}") for i, s in enumerate(servers)]
    for thread in threads:
        thread.start()
    while not received and all(thread.is_alive() for thread in threads):
        if reload_requested:
            reload_requested.clear()
            if reload_sequence is not None:
                try:
                    reload_sequence()
                except Exception as ex:  # noqa: BLE001 - defensive blind except is intentional
                    print(f"Error executing hot configuration reload: {ex}", file=sys.stderr, flush=True)
        time.sleep(poll_seconds)
    unexpected = not received
    if unexpected:
        print("One or more listener threads terminated unexpectedly, shutting down gateway", file=sys.stderr, flush=True)
    stop_sequence()
    for thread in threads:
        thread.join()
    if unexpected:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
