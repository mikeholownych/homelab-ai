"""Contract tests for the promoted Loom capacity surface and context-bucketed admission control."""
from __future__ import annotations

import dataclasses
import json
import threading
from pathlib import Path

import jsonschema
import pytest

from orchestrator_runtime import (
    AdmissionController,
    AdmissionRejected,
    CapacitySurface,
    CapabilityRegistry,
    EvidenceStore,
    MetricsRegistry,
    OrchestratorRuntime,
)
from orchestrator_runtime import runtime as runtime_module
from tests.test_orchestrator_runtime import worker

ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = ROOT / "profiles/capacity/loom-ms-s1-surface.json"
SCHEMA_PATH = ROOT / "schemas/loom-capacity-surface.schema.json"


def load_profile() -> dict:
    return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))


def test_promoted_loom_profile_conforms_to_schema_and_preserves_measured_envelope():
    profile = load_profile()
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(profile)
    envelope = {
        context: entry["max_qualified_concurrency"]
        for context, entry in profile["qualified_envelope"].items()
    }
    assert envelope == {"4096": 4, "16384": 2, "32768": 4, "65536": 4, "131072": 2}


def test_exact_bucket_lookup_and_conservative_monotonic_option():
    profile = load_profile()
    exact = CapacitySurface.from_mapping(profile)
    assert exact.mode == "exact"
    assert [exact.cap_for(tokens) for tokens in (4096, 16384, 32768, 65536, 131072)] == [4, 2, 4, 4, 2]
    assert exact.cap_for(4000) == 4
    assert exact.cap_for(100_000) == 2
    with pytest.raises(Exception, match="exceeds capacity surface maximum"):
        exact.cap_for(131_073)

    monotonic = CapacitySurface.from_mapping(profile, mode="conservative_monotonic")
    assert [monotonic.cap_for(tokens) for tokens in (4096, 16384, 32768, 65536, 131072)] == [4, 2, 2, 2, 2]


def make_controller(*, worker_id: str = "loom", slots: int = 64, surface: dict | None = None):
    metrics = MetricsRegistry()
    controller = AdmissionController(queue_max=8, max_wait_seconds=0.05, metrics=metrics)
    controller.set_slots(worker_id, slots)
    if surface is not None:
        controller.set_capacity_surface(worker_id, surface)
    return controller, metrics


def acquire(controller: AdmissionController, worker_id: str, context_tokens: int | None, *, wait: bool = False) -> str:
    ticket = controller.new_ticket(worker_id, context_tokens=context_tokens)
    return controller.acquire(ticket, lambda: [worker_id], wait=wait)


def test_4k_requests_are_capped_at_four_and_fifth_is_backpressured():
    controller, metrics = make_controller(surface=load_profile())
    granted: list[int] = []
    try:
        for _ in range(4):
            assert acquire(controller, "loom", 4000) == "loom"
            granted.append(4000)
        with pytest.raises(AdmissionRejected) as excinfo:
            acquire(controller, "loom", 4000)
        assert excinfo.value.code == "capacity_exhausted"
        assert excinfo.value.status == 429
        assert metrics.admission_context_bucket_cap.get(worker_id="loom", context_bucket="4096") == 4
        assert metrics.admission_context_bucket_cap.get(worker_id="loom", context_bucket="16384") == 2
        assert metrics.admission_surface_rejections_total.get(
            worker_id="loom", reason="context_bucket_full") == 1
    finally:
        for context in granted:
            controller.release("loom", ok=True, context_tokens=context)


def test_128k_requests_are_capped_at_two_and_third_is_backpressured():
    controller, _metrics = make_controller(surface=load_profile())
    granted: list[int] = []
    try:
        for _ in range(2):
            assert acquire(controller, "loom", 100_000) == "loom"
            granted.append(100_000)
        with pytest.raises(AdmissionRejected) as excinfo:
            acquire(controller, "loom", 100_000)
        assert excinfo.value.code == "capacity_exhausted"
        assert excinfo.value.status == 429
    finally:
        for context in granted:
            controller.release("loom", ok=True, context_tokens=context)


def test_mixed_workload_two_active_long_requests_block_a_third_request_for_the_long_envelope():
    controller, _metrics = make_controller(surface=load_profile())
    granted: list[int] = []
    try:
        for _ in range(2):
            assert acquire(controller, "loom", 100_000) == "loom"
            granted.append(100_000)
        with pytest.raises(AdmissionRejected) as excinfo:
            acquire(controller, "loom", 4000)
        assert excinfo.value.code == "capacity_exhausted"
        assert excinfo.value.status == 429
    finally:
        for context in granted:
            controller.release("loom", ok=True, context_tokens=context)


def test_context_above_surface_maximum_is_rejected_with_context_window_exceeded():
    controller, metrics = make_controller(surface=load_profile())
    with pytest.raises(AdmissionRejected) as excinfo:
        acquire(controller, "loom", 131_073)
    assert excinfo.value.code == "context_window_exceeded"
    assert excinfo.value.status == 413
    assert metrics.admission_surface_rejections_total.get(
        worker_id="loom", reason="context_window_exceeded") == 1


def test_worker_without_capacity_surface_keeps_static_max_concurrency_behavior():
    controller, _metrics = make_controller(worker_id="static", slots=2, surface=None)
    granted: list[int] = []
    try:
        for _ in range(2):
            assert acquire(controller, "static", 500_000) == "static"
            granted.append(500_000)
        with pytest.raises(AdmissionRejected) as excinfo:
            acquire(controller, "static", 500_000)
        assert excinfo.value.code == "capacity_exhausted"
        assert excinfo.value.status == 429
    finally:
        for context in granted:
            controller.release("static", ok=True, context_tokens=context)


class _BlockingAdapter:
    def __init__(self) -> None:
        self.release = threading.Event()
        self.ready = threading.Event()
        self._lock = threading.Lock()
        self.started = 0

    def complete(self, request, timeout, **kwargs):
        with self._lock:
            self.started += 1
            if self.started >= 2:
                self.ready.set()
        self.release.wait(5)
        return {"content": "ok", "tool_calls": [], "usage": {"prompt_tokens": 100_000, "completion_tokens": 1}}


def test_runtime_passes_estimated_prompt_tokens_into_admission_surface(tmp_path, monkeypatch):
    record = dataclasses.replace(
        worker("loom"),
        capacity_surface=load_profile(),
        max_concurrency=64,
        context_limit=131072,
    )
    adapter = _BlockingAdapter()
    runtime = OrchestratorRuntime(
        CapabilityRegistry([record]),
        {"loom": adapter},
        EvidenceStore(tmp_path / "evidence.jsonl"),
    )
    monkeypatch.setattr(runtime_module, "_conservative_prompt_estimate", lambda _request: 100_000)
    runtime.admission.max_wait_seconds = 0.05
    request = {"model": "engineering/loom", "messages": [{"role": "user", "content": "hello"}]}
    results: list[dict] = []

    def caller() -> None:
        results.append(runtime.complete(dict(request)))

    threads = [threading.Thread(target=caller) for _ in range(2)]
    for thread in threads:
        thread.start()
    try:
        assert adapter.ready.wait(5), "two long-context requests must occupy the measured 128k ceiling"
        limited = runtime.complete(dict(request))
        assert limited["http_status"] == 429
        assert limited["failure_class"] == "capacity_exhausted"
        assert runtime.metrics.admission_context_bucket_cap.get(
            worker_id="loom", context_bucket="131072") == 2
    finally:
        adapter.release.set()
        for thread in threads:
            thread.join(timeout=5)
    assert len(results) == 2
    assert all(result["status"] == "ok" for result in results)
    assert runtime.admission.inflight("loom") == 0
