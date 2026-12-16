"""Bounded opt-in queueing must preserve explicit aliases and never retry after dispatch."""
import time
from pathlib import Path

import pytest
import yaml

from orchestrator_runtime import CapabilityRegistry, EvidenceStore, InMemoryAdapter, OrchestratorRuntime, Router, RouteConfigError
from tests.test_orchestrator_runtime import worker

RULES = [
    {'id': 'fast', 'match': {'task_class': ['interactive-fast']}, 'pool': 'lead', 'fallback': ['deep'],
     'fallback_on_saturation': True, 'max_queue_wait_ms': 30},
    {'id': 'default', 'match': {}, 'pool': 'lead'},
]


def runtime(tmp_path, *, state_path=None):
    lead, deep = worker('lead'), worker('deep')
    object.__setattr__(lead, 'pool', 'lead'); object.__setattr__(deep, 'pool', 'deep')
    for w in (lead, deep): object.__setattr__(w, 'max_concurrency', 1)
    r = OrchestratorRuntime(CapabilityRegistry([lead, deep]),
        {'lead': InMemoryAdapter('lead'), 'deep': InMemoryAdapter('deep')}, EvidenceStore(tmp_path / 'e.jsonl'),
        router=Router.from_config(RULES, {'engineering/lead': 'lead'}), state_path=state_path)
    return r


def hold(r, pool):
    return r.admission.acquire(r.admission.new_ticket(pool), lambda: [pool])


def close(r):
    for name in ('http_dispatch', 'http_tokenize'):
        executor = getattr(r, name, None)
        if executor is not None: executor.shutdown()


def test_fast_route_uses_available_fallback_without_waiting_for_long_primary(tmp_path):
    r = runtime(tmp_path); hold(r, 'lead')
    try:
        start = time.monotonic()
        result = r.complete({'model': 'engineering/b0', 'messages': [{'role': 'user', 'content': 'hello'}]}, task_class='interactive-fast')
        assert result['status'] == 'ok' and result['route']['worker_id'] == 'deep'
        assert result['route']['fallback_used']
        assert time.monotonic() - start < .3
    finally:
        r.admission.release('lead', ok=True); close(r)


def test_both_busy_return_retryable_capacity_before_overall_deadline(tmp_path):
    r = runtime(tmp_path); hold(r, 'lead'); hold(r, 'deep')
    try:
        start = time.monotonic()
        result = r.complete({'model': 'engineering/b0', 'messages': [{'role': 'user', 'content': 'hello'}]}, task_class='interactive-fast', deadline_ms=1000)
        assert result['http_status'] == 429 and result['failure_class'] == 'capacity_exhausted'
        assert result['retry_after'] > 0
        assert time.monotonic() - start < .3
    finally:
        for p in ('lead', 'deep'):r.admission.release(p, ok=True)
        close(r)


def test_runtime_queue_budget_can_match_expanded_dispatch_ceiling(tmp_path, monkeypatch):
    monkeypatch.setenv('ORCHESTRATOR_QUEUE_MAX', '64')
    r = runtime(tmp_path)
    try:
        assert r.admission.queue_max == 64
    finally:
        close(r)


def test_ansible_client_budget_matches_global_dispatch_and_pool_queue_is_independent():
    root = Path(__file__).resolve().parents[1]
    defaults = yaml.safe_load(
        (root / 'roles/orchestrator_gateway/defaults/main.yml').read_text(encoding='utf-8'))
    template = (root / 'roles/orchestrator_gateway/templates/gateway.env.j2').read_text(encoding='utf-8')
    assert defaults['orchestrator_gateway_http_client_dispatch_limit'] == '{{ orchestrator_gateway_http_dispatch_limit }}'
    assert defaults['orchestrator_gateway_queue_max'] == 32
    assert 'ORCHESTRATOR_QUEUE_MAX={{ orchestrator_gateway_queue_max }}' in template


def test_production_http_dispatch_budget_covers_active_slots_and_each_pool_queue():
    root = Path(__file__).resolve().parents[1]
    for host in ('ai-5820-01', 'ai-ms-s1-max-01'):
        variables = yaml.safe_load(
            (root / f'inventory/production/host_vars/{host}.yml').read_text(encoding='utf-8'))
        workers = [worker for worker in variables['orchestrator_gateway_workers']
                   if worker.get('state') != 'stopped' and worker.get('role') in (None, 'production')]
        active_slots = sum(int(worker['max_concurrency']) for worker in workers)
        active_pools = {worker['pool'] for worker in workers}
        queue_budget = int(variables['orchestrator_gateway_queue_max']) * len(active_pools)
        required = active_slots + queue_budget
        assert variables['orchestrator_gateway_http_dispatch_limit'] == required
        assert variables['orchestrator_gateway_http_client_dispatch_limit'] >= required


def test_pinned_alias_keeps_its_model_and_own_deadline(tmp_path):
    r = runtime(tmp_path); hold(r, 'lead')
    try:
        start = time.monotonic()
        result = r.complete({'model': 'engineering/lead', 'messages': [{'role': 'user', 'content': 'hello'}]}, task_class='interactive-fast', deadline_ms=120)
        assert result['http_status'] == 504 and result['failure_class'] == 'deadline_exceeded'
        assert time.monotonic() - start >= .10
        assert not any(e.get('worker_id') == 'deep' for e in r.evidence.records())
    finally:
        r.admission.release('lead', ok=True); close(r)


@pytest.mark.parametrize('value', [0, -1, True, 1.5, '100', 120001])
def test_invalid_queue_budgets_are_rejected(value):
    with pytest.raises(RouteConfigError):
        Router.from_config([{**RULES[0], 'max_queue_wait_ms': value}, RULES[1]], {})


def test_asgi_reports_fallback_and_retry_after_over_the_supported_wire_contract(tmp_path):
    import asyncio
    httpx = pytest.importorskip('httpx')
    pytest.importorskip('starlette')
    from orchestrator_gateway import create_asgi_gateway
    r = runtime(tmp_path); hold(r, 'lead')
    app = create_asgi_gateway(r, 'fixture-token')
    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://fixture',
            headers={'Authorization': 'Bearer fixture-token', 'X-Task-Class': 'interactive-fast'}) as client:
            request = {'model': 'engineering/b0', 'messages': [{'role': 'user', 'content': 'hello'}]}
            response = await client.post('/v1/chat/completions', json=request)
            assert response.status_code == 200
            assert 'worker=deep;fallback=true' in response.headers['X-AIHost-Route']
            hold(r, 'deep')
            try:
                response = await client.post('/v1/chat/completions', json=request)
                assert response.status_code == 429 and int(response.headers['Retry-After']) > 0
            finally:r.admission.release('deep', ok=True)
    try:asyncio.run(exercise())
    finally:r.admission.release('lead', ok=True); close(r)


def test_fallback_does_not_bypass_client_pool_authority(tmp_path):
    from orchestrator_runtime.clients import Client
    r = runtime(tmp_path); hold(r, 'lead')
    client = Client('restricted', '0' * 64, frozenset({'workload'}), allowed_pools=frozenset({'lead'}))
    try:
        result = r.complete({'model': 'engineering/b0', 'messages': [{'role': 'user', 'content': 'hello'}]},
                            task_class='interactive-fast', client=client)
        assert result['http_status'] == 429
        assert not any(e.get('worker_id') == 'deep' for e in r.evidence.records())
    finally:r.admission.release('lead', ok=True); close(r)


def test_request_deadline_still_preempts_the_route_queue_budget(tmp_path):
    r = runtime(tmp_path); hold(r, 'lead')
    try:
        result = r.complete({'model': 'engineering/b0', 'messages': [{'role': 'user', 'content': 'hello'}]},
                            task_class='interactive-fast', deadline_ms=10)
        assert result['http_status'] == 504
        assert not any(e.get('worker_id') == 'deep' for e in r.evidence.records())
    finally:r.admission.release('lead', ok=True); close(r)


def test_explicit_interactive_model_is_discoverable_with_both_serving_pools(tmp_path):
    r = runtime(tmp_path)
    rules = [{**RULES[0], 'id': 'interactive-model', 'match': {'model': ['engineering/interactive']}}, RULES[1]]
    r.router = Router.from_config(rules, {'engineering/lead': 'lead'})
    try:
        views = r.alias_view()
        view = next(v for v in views if v['id'] == 'engineering/interactive')
        assert {s['pool'] for s in view['serving']} == {'lead', 'deep'}
        hold(r, 'lead')
        result = r.complete({'model': 'engineering/interactive', 'messages': [{'role': 'user', 'content': 'hello'}]})
        assert result['status'] == 'ok' and result['route']['worker_id'] == 'deep'
    finally:r.admission.release('lead', ok=True); close(r)


def test_legacy_model_selection_also_respects_client_pool_authority(tmp_path):
    from orchestrator_runtime.clients import Client
    r = runtime(tmp_path); r.router = None
    client = Client('restricted', '0' * 64, frozenset({'workload'}), allowed_pools=frozenset({'lead'}))
    try:
        result = r.complete({'model': 'engineering/deep', 'messages': [{'role': 'user', 'content': 'hello'}]}, client=client)
        assert result['status'] != 'ok'
        assert r.adapters['deep'].calls == 0
    finally:close(r)


def test_fast_drain_failure_does_not_acknowledge(tmp_path):
    state = tmp_path / "unavailable" / "state.json"
    r = runtime(tmp_path, state_path=state)
    try:
        assert r.drain("lead")["status"] == "persistence_failed"
        assert "lead" in r.admission.drained()
        assert not any(row["event"] == "worker_drained" for row in r.evidence.records())
    finally:
        close(r)


@pytest.mark.parametrize("broken_link", [False, True])
def test_fast_drain_unreadable_state_prevents_start(tmp_path, broken_link):
    state = tmp_path / "state.json"
    if broken_link:
        state.symlink_to(tmp_path / "missing")
    else:
        state.write_text('{"drained":')
    with pytest.raises((ValueError, OSError)):
        runtime(tmp_path, state_path=state)


def test_fast_drain_and_undrain_are_serialized(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    state = tmp_path / "state.json"
    r = runtime(tmp_path, state_path=state)
    captured, resume, attempted = Event(), Event(), Event()
    write = Path.write_text

    def delayed(path, data, **kwargs):
        if path == state.with_suffix(".tmp") and not captured.is_set():
            captured.set()
            assert resume.wait(3)
        return write(path, data, **kwargs)

    def undrain():
        attempted.set()
        return r.undrain("lead")

    monkeypatch.setattr(Path, "write_text", delayed)
    try:
        with ThreadPoolExecutor(2) as executor:
            first = executor.submit(r.drain, "lead")
            assert captured.wait(2)
            second = executor.submit(undrain)
            try:
                assert attempted.wait(1)
                try:
                    second.result(timeout=0.1)
                except TimeoutError:
                    serialized = True
                else:
                    serialized = False
            finally:
                resume.set()
            assert first.result()["status"] == "drained"
            assert second.result()["status"] == "active"
        restarted = runtime(tmp_path, state_path=state)
        try:
            assert restarted.admission.drained() == r.admission.drained() == {}
            assert serialized, "undrain completed before drain publication"
        finally:
            close(restarted)
    finally:
        close(r)


@pytest.mark.parametrize("queue_max", [1, 2])
@pytest.mark.parametrize("choices", [("deep",), ("lead", "deep")], ids=["independent", "fallback"])
def test_fast_idle_worker_bypasses_unrelated_queue(tmp_path, queue_max: int, choices: tuple[str, ...]) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from orchestrator_runtime.admission import AdmissionRejected

    r = runtime(tmp_path)
    controller = r.admission
    controller.queue_max = queue_max
    waiting = Event()

    def busy_only():
        waiting.set()
        return ["lead"]

    hold(r, "lead")
    try:
        with ThreadPoolExecutor(1) as executor:
            first = controller.new_ticket("shared", max_wait_seconds=2)
            pending = executor.submit(controller.acquire, first, busy_only)
            try:
                assert waiting.wait(1)
                ticket = controller.new_ticket("shared", max_wait_seconds=0.1)
                assert controller.acquire(ticket, lambda: choices) == "deep"
                controller.release("deep", ok=True)
                assert controller.queue_depth("shared") == 1
                if queue_max == 1:
                    with pytest.raises(AdmissionRejected, match="queue is full"):
                        controller.acquire(controller.new_ticket("shared"), busy_only)
            finally:
                controller.release("lead", ok=True)
            assert pending.result(timeout=1) == "lead"
            controller.release("lead", ok=True)
    finally:
        close(r)


@pytest.fixture
def releases(monkeypatch):
    from orchestrator_runtime.admission import AdmissionController

    outcomes = []
    release = AdmissionController.release

    def record(controller, worker_id, *, ok, **kwargs):
        outcomes.append((worker_id, ok))
        return release(controller, worker_id, ok=ok, **kwargs)

    monkeypatch.setattr(AdmissionController, "release", record)
    return outcomes


@pytest.mark.parametrize("change", ["health", "expiry", "context", "second_shrink", "late_health", "late_expiry"])
def test_grant_rechecks_worker_before_dispatch(tmp_path, monkeypatch, change, releases):
    from dataclasses import replace

    r = runtime(tmp_path)
    acquire = r.admission.acquire
    grants = []
    replanned = []
    late = change in ("second_shrink", "late_health", "late_expiry")
    if late:
        change_after_replan(r, monkeypatch, grants, change, replanned)

    def change_at_grant(ticket, candidates):
        granted = acquire(ticket, candidates)
        grants.append(granted)
        if late:
            r.capacity._states[granted] = replace(r.capacity.state(granted), ctx_per_slot=256)
        elif change == "health":
            r.registry.update_health(granted, False)
        elif change == "expiry":
            r.registry.register(replace(r.registry.record(granted), valid_until="2000-01-01T00:00:00Z"))
        else:
            state = r.capacity.state(granted)
            r.capacity._states[granted] = replace(state, ctx_per_slot=64)
        return granted

    monkeypatch.setattr(r.admission, "acquire", change_at_grant)
    try:
        result = r.complete({"model": "engineering/lead", "max_tokens": 512,
                             "messages": [{"role": "user", "content": "hello"}]})
        assert grants == ["lead"]
        if late:
            assert replanned == grants
        assert releases == [("lead", None)]
        assert r.adapters["lead"].calls == r.adapters["deep"].calls == 0
        assert result["status"] != "ok"
        assert r.admission.inflight("lead") == 0
    finally:
        close(r)


@pytest.mark.parametrize("fallback", [True, False])
def test_changed_grant_still_serves_when_possible(tmp_path, monkeypatch, fallback, releases):
    from dataclasses import replace

    r = runtime(tmp_path)
    acquire = r.admission.acquire
    forwarded = []

    def change_at_grant(ticket, candidates):
        granted = acquire(ticket, candidates)
        if granted == "lead":
            if fallback:
                r.registry.update_health(granted, False)
            else:
                r.capacity._states[granted] = replace(r.capacity.state(granted), ctx_per_slot=256)
        return granted

    def capture(request, timeout):
        forwarded.append(request["max_tokens"])
        return {"content": "ok", "tool_calls": []}

    monkeypatch.setattr(r.admission, "acquire", change_at_grant)
    monkeypatch.setattr(r.adapters["lead"], "complete", capture)
    try:
        result = r.complete({"model": "engineering/b0", "max_tokens": 512,
                             "messages": [{"role": "user", "content": "hello"}]}, task_class="interactive-fast")
        assert result["status"] == "ok"
        if fallback:
            assert releases == [("lead", None), ("deep", True)]
            assert not forwarded and r.adapters["deep"].calls == 1
        else:
            assert releases == [("lead", True)]
            assert len(forwarded) == 1 and 0 < forwarded[0] < 256
        assert r.admission.inflight("lead") == r.admission.inflight("deep") == 0
    finally:
        close(r)


@pytest.mark.parametrize("state", ["live", "cancelled", "deadline", "timeout"])
def test_full_queue_reserves_capacity_only_for_live_waiters(state):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from orchestrator_runtime.admission import AdmissionCancelled, AdmissionController, AdmissionRejected

    controller = AdmissionController(queue_max=1, max_wait_seconds=3)
    controller.acquire(controller.new_ticket("pool"), lambda: ["w"])
    waiting = Event()
    first = controller.new_ticket("pool")

    def candidates():
        waiting.set()
        return ["w"]

    with ThreadPoolExecutor(1) as executor:
        pending = executor.submit(controller.acquire, first, candidates)
        assert waiting.wait(1)
        # Keep the notified waiter asleep until the new arrival has tried admission.
        with controller._cond:
            if state == "cancelled":
                first.cancelled.set()
            elif state == "deadline":
                first.deadline = time.monotonic() - 1
            elif state == "timeout":
                first.enqueued_at -= 4
            controller.release("w", ok=True)
            next_ticket = controller.new_ticket("pool")
            if state == "live":
                with pytest.raises(AdmissionRejected, match="queue is full"):
                    controller.acquire(next_ticket, candidates)
            else:
                assert controller.acquire(next_ticket, candidates) == "w"
        if state == "live":
            assert pending.result(timeout=1) == "w"
        else:
            with pytest.raises(AdmissionCancelled if state == "cancelled" else AdmissionRejected):
                pending.result(timeout=1)
        controller.release("w", ok=True)
    assert controller.queue_depth() == controller.inflight("w") == 0


@pytest.mark.parametrize("change", ["health", "expiry", "context", "second_shrink", "late_health", "late_expiry", "none"])
def test_shadow_grant_rechecks_worker(tmp_path, monkeypatch, change, releases):
    from dataclasses import replace
    from types import SimpleNamespace
    from orchestrator_runtime.reasoning import RoutePolicy

    r = runtime(tmp_path)
    acquire = r.admission.acquire
    grants = []
    replanned = []
    late = change in ("second_shrink", "late_health", "late_expiry")
    if late:
        change_after_replan(r, monkeypatch, grants, change, replanned)

    def change_at_grant(ticket, candidates, **kwargs):
        granted = acquire(ticket, candidates, **kwargs)
        grants.append(granted)
        if late:
            r.capacity._states[granted] = replace(r.capacity.state(granted), ctx_per_slot=256)
        elif change == "health":
            r.registry.update_health(granted, False)
        elif change == "expiry":
            r.registry.register(replace(r.registry.record(granted), valid_until="2000-01-01T00:00:00Z"))
        elif change == "context":
            r.capacity._states[granted] = replace(r.capacity.state(granted), ctx_per_slot=64)
        return granted

    monkeypatch.setattr(r.admission, "acquire", change_at_grant)
    request = {"model": "engineering/lead", "max_tokens": 512, "messages": [{"role": "user", "content": "hi"}]}
    primary = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
    try:
        policy = RoutePolicy()
        plan = r._plan(request, r.registry.record("lead"), policy, None)
        r._shadow("deep", "shadow-test", request, primary, plan, SimpleNamespace(policy=policy))
        r._shadow_executor.shutdown()
        assert grants == ["deep"]
        if late:
            assert replanned == grants
        assert releases == [("deep", True if change == "none" else None)]
        assert r.admission.inflight("deep") == 0
        assert r.adapters["deep"].calls == int(change == "none")
    finally:
        close(r)


@pytest.mark.parametrize("workers", [[], ["w"]])
@pytest.mark.parametrize("state", ["cancelled", "deadline", "timeout"])
def test_ticket_expires_during_candidate_enumeration(state, workers):
    from orchestrator_runtime.admission import AdmissionCancelled, AdmissionController, AdmissionRejected

    controller = AdmissionController(queue_max=1, max_wait_seconds=3)
    ticket = controller.new_ticket("pool", client_id="first")

    def candidates():
        yield from workers
        if state == "cancelled":
            ticket.cancelled.set()
        elif state == "deadline":
            ticket.deadline = time.monotonic() - 1
        else:
            ticket.enqueued_at -= 4

    with pytest.raises(AdmissionCancelled if state == "cancelled" else AdmissionRejected) as caught:
        controller.acquire(ticket, candidates)
    if state != "cancelled":
        assert caught.value.code == ("deadline_exceeded" if state == "deadline" else "capacity_exhausted")
    assert ticket.granted_at is None
    assert controller.queue_depth() == controller.inflight("w") == 0
    assert controller._served.get(("pool", "first"), 0) == 0


def change_after_replan(r, monkeypatch, grants, change, replanned):
    from dataclasses import replace

    plan = r._plan

    def resize(*args, **kwargs):
        sized = plan(*args, **kwargs)
        if grants:
            worker_id = grants[-1]
            replanned.append(worker_id)
            if change == "late_health":
                r.registry.update_health(worker_id, False)
            elif change == "late_expiry":
                r.registry.register(replace(r.registry.record(worker_id), valid_until="2000-01-01T00:00:00Z"))
            else:
                r.capacity._states[worker_id] = replace(r.capacity.state(worker_id), ctx_per_slot=64)
        return sized

    monkeypatch.setattr(r, "_plan", resize)


@pytest.mark.parametrize("cancel", [False, True])
def test_ticket_on_wake_after_capacity_returns(cancel):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from orchestrator_runtime.admission import AdmissionCancelled, AdmissionController

    controller = AdmissionController(queue_max=1, max_wait_seconds=3)
    controller.acquire(controller.new_ticket("pool"), lambda: ["w"])
    ticket = controller.new_ticket("pool", client_id="waiting")
    enumerated = Event()
    released = False

    def candidates():
        yield "w"
        if released and cancel:
            ticket.cancelled.set()
        enumerated.set()

    with ThreadPoolExecutor(1) as executor:
        pending = executor.submit(controller.acquire, ticket, candidates)
        assert enumerated.wait(1)
        with controller._cond:
            assert controller.queue_depth() == 1
            released = True
            controller.release("w", ok=True)
        if cancel:
            with pytest.raises(AdmissionCancelled):
                pending.result(timeout=2)
            assert ticket.granted_at is None
        else:
            assert pending.result(timeout=2) == "w"
            controller.release("w", ok=True)

    assert controller._served.get(("pool", "waiting"), 0) == int(not cancel)
    assert controller.queue_depth() == controller.inflight("w") == 0
    assert controller.acquire(controller.new_ticket("pool"), lambda: ["w"]) == "w"
    controller.release("w", ok=True)


@pytest.mark.parametrize("waiting_priority,new_priority,previous,expected", [
    ("batch", "interactive", "new", "shared"),
    ("interactive", "batch", "waiting", "fallback"),
    ("interactive", "interactive", "waiting", "shared"),
    ("interactive", "interactive", "new", "fallback"),
    ("interactive", "interactive", "other", "fallback"),
])
def test_full_queue_orders_competing_grants(waiting_priority, new_priority, previous, expected):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from orchestrator_runtime.admission import AdmissionController

    controller = AdmissionController(queue_max=1, max_wait_seconds=3)
    initial = controller.new_ticket("pool", client_id=previous)
    assert controller.acquire(initial, lambda: ["shared"]) == "shared"
    waiting = controller.new_ticket("pool", priority=waiting_priority, client_id="waiting")
    ready = Event()

    def candidates():
        ready.set()
        return ["shared"]

    with ThreadPoolExecutor(1) as executor:
        pending = executor.submit(controller.acquire, waiting, candidates)
        assert ready.wait(1)
        with controller._cond:
            assert controller.queue_depth("pool") == 1
            controller.release("shared", ok=True)
            arrival = controller.new_ticket("pool", priority=new_priority, client_id="new")
            granted = controller.acquire(arrival, lambda: ["shared", "fallback"])
            controller.release(granted, ok=True)
            assert granted == expected
        assert pending.result(timeout=2) == "shared"
        controller.release("shared", ok=True)
    assert controller.queue_depth() == 0
    assert controller.inflight("shared") == controller.inflight("fallback") == 0
    for client in ("waiting", "new"):
        assert controller._served[("pool", client)] == 1 + int(client == previous)


@pytest.mark.parametrize("workers", [("first", "first"), ("first", "second")])
def test_full_queue_reserves_one_slot_per_waiter(workers: tuple[str, str]) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from orchestrator_runtime.admission import AdmissionController

    controller = AdmissionController(queue_max=1, max_wait_seconds=3)
    controller.set_slots("first", workers.count("first"))
    choices = tuple(dict.fromkeys(workers))
    for worker_id in workers:
        assert controller.acquire(controller.new_ticket("pool"), lambda: choices) == worker_id
    ready = Event()

    def candidates():
        ready.set()
        return choices

    with ThreadPoolExecutor(1) as executor:
        pending = executor.submit(controller.acquire, controller.new_ticket("pool"), candidates)
        assert ready.wait(1)
        with controller._cond:
            assert controller.queue_depth() == 1
            for worker_id in workers:
                controller.release(worker_id, ok=True)
            arrival = controller.new_ticket("pool", priority="background")
            granted = controller.acquire(arrival, lambda: choices)
            assert granted == workers[1]
        assert pending.result(timeout=2) == workers[0]
        for worker_id in workers:
            controller.release(worker_id, ok=True)
    assert controller.queue_depth() == 0
    assert all(controller.inflight(worker_id) == 0 for worker_id in workers)
