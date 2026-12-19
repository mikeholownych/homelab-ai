"""Admission control: the gateway applies a capacity ceiling and keeps a bounded queue of its own.

Whether that ceiling also prevents engine-side queueing depends on the capacity tracker's evidence source and accuracy.

Each worker has an in-flight count and a bounded adaptive concurrency limit (start at the capacity ceiling supplied by
the capacity tracker, halve on explicit distress, grow back after healthy completions). Requests that cannot be
admitted wait in a bounded per-pool queue ordered by priority class, then fair share across clients, then arrival (R2).
Waiting ends at admission, at the request's deadline (R7), at the queue's maximum wait, or when the client goes away
(R1). Drained workers (R5) admit nothing new. Everything here is deterministic given arrival order.
"""
from __future__ import annotations

import itertools
import statistics
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

PRIORITIES = {"interactive": 0, "batch": 1, "background": 2}

# Context-bucketed capacity surfaces are measured artifacts (schemas/loom-capacity-surface.schema.json).
# The default lookup is the exact measured bucket: the smallest measured context tier >= the request's prompt
# tokens supplies that tier's qualified concurrency ceiling. ``conservative_monotonic`` instead takes the prefix
# minimum over tiers up to the request's tier so larger contexts can never have a higher ceiling than a smaller
# one (for the measured MS-S1 Loom surface: 4096 -> 4, 16384 -> 2, 32768 -> 2, 65536 -> 2, 131072 -> 2).
SURFACE_MODES = ("exact", "conservative_monotonic")


class CapacitySurfaceError(ValueError):
    """The capacity surface is absent, malformed, or uses an unknown lookup mode."""


@dataclass(frozen=True)
class CapacityBucket:
    max_context_tokens: int
    max_concurrency: int


@dataclass(frozen=True)
class CapacitySurface:
    """Deterministic context-bucketed concurrency envelope promoted from a capacity-surface artifact."""

    buckets: tuple[CapacityBucket, ...]
    worker_id: str | None = None
    mode: str = "exact"

    @classmethod
    def from_mapping(cls, data: Any, *, mode: str = "exact",
                     conservative_monotonic: bool | None = None) -> "CapacitySurface":
        if conservative_monotonic is True:
            mode = "conservative_monotonic"
        if mode not in SURFACE_MODES:
            raise CapacitySurfaceError(f"unknown capacity surface mode {mode!r}; expected one of {SURFACE_MODES}")
        if not isinstance(data, dict):
            raise CapacitySurfaceError("capacity surface must be a JSON object")
        envelope = data.get("qualified_envelope")
        if not isinstance(envelope, dict) or not envelope:
            raise CapacitySurfaceError("capacity surface requires a non-empty qualified_envelope")
        buckets: list[CapacityBucket] = []
        for raw_context, entry in envelope.items():
            try:
                context = int(raw_context)
            except (TypeError, ValueError) as exc:
                raise CapacitySurfaceError(f"invalid context bucket {raw_context!r}") from exc
            if context <= 0:
                raise CapacitySurfaceError(f"context bucket must be positive, got {context}")
            if not isinstance(entry, dict):
                raise CapacitySurfaceError(f"context bucket {context} must be an object")
            concurrency = entry.get("max_qualified_concurrency")
            if isinstance(concurrency, bool) or not isinstance(concurrency, int) or concurrency < 0:
                raise CapacitySurfaceError(f"context bucket {context} has invalid max_qualified_concurrency")
            buckets.append(CapacityBucket(context, concurrency))
        if not buckets:
            raise CapacitySurfaceError("capacity surface has no context buckets")
        buckets.sort(key=lambda item: item.max_context_tokens)
        identity = data.get("profile_identity") if isinstance(data.get("profile_identity"), dict) else {}
        worker_id = identity.get("worker_id") if isinstance(identity.get("worker_id"), str) else None
        return cls(tuple(buckets), worker_id=worker_id, mode=mode)

    @property
    def max_context_tokens(self) -> int:
        return self.buckets[-1].max_context_tokens

    def bucket_index(self, context_tokens: int) -> int:
        tokens = max(0, int(context_tokens))
        if tokens > self.max_context_tokens:
            raise CapacitySurfaceError(f"context {tokens} exceeds capacity surface maximum {self.max_context_tokens}")
        return next(index for index, bucket in enumerate(self.buckets) if tokens <= bucket.max_context_tokens)

    def cap_for(self, context_tokens: int) -> int:
        """Qualified concurrency ceiling for one request at ``context_tokens``."""
        index = self.bucket_index(context_tokens)
        if self.mode == "conservative_monotonic":
            return min(bucket.max_concurrency for bucket in self.buckets[: index + 1])
        return self.buckets[index].max_concurrency

    def effective_limit(self, context_tokens: int, active_contexts: Iterable[int] = ()) -> int:
        """Minimum ceiling across the incoming tier and every active request tier on the worker."""
        ceiling = self.cap_for(context_tokens)
        for active in active_contexts:
            ceiling = min(ceiling, self.cap_for(active))
        return max(0, ceiling)


class AdmissionRejected(Exception):
    def __init__(self, code: str, status: int, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.retry_after = retry_after


class AdmissionCancelled(Exception):
    """The client went away (or its deadline hit) while it was waiting; nothing was dispatched."""


class PoolUnavailable(Exception):
    """No worker in the pool is eligible at all (as opposed to eligible but busy): the caller may fall back."""


@dataclass
class Ticket:
    pool: str
    priority: str = "interactive"
    client_id: str = "default"
    deadline: float | None = None  # time.monotonic() value
    seq: int = 0
    max_wait_seconds: float | None = None
    # Prompt tokens for context-bucketed capacity surfaces; None uses the surface's most conservative maximum tier.
    context_tokens: int | None = None
    enqueued_at: float = field(default_factory=time.monotonic)
    granted_at: float | None = None
    eligible_workers: tuple[str, ...] = field(default=(), init=False, compare=False)
    wait_seconds: float = 0.0
    cancelled: threading.Event = field(default_factory=threading.Event)


@dataclass
class _WorkerSlots:
    inflight: int = 0
    limit: int = 1
    ceiling: int = 1
    healthy_streak: int = 0
    durations: deque = field(default_factory=lambda: deque(maxlen=50))
    active_contexts: list[int] = field(default_factory=list)
    surface: CapacitySurface | None = None


class AdmissionController:
    def __init__(self, *, queue_max: int = 32, max_wait_seconds: float = 120.0, metrics=None,
                 aimd_increase_after: int = 5) -> None:
        self.queue_max = queue_max
        self.max_wait_seconds = max_wait_seconds
        self.metrics = metrics
        self.aimd_increase_after = aimd_increase_after
        self._cond = threading.Condition(threading.RLock())
        self._workers: dict[str, _WorkerSlots] = {}
        self._queues: dict[str, list[Ticket]] = {}
        self._served: dict[tuple[str, str], int] = {}
        self._drained: dict[str, float] = {}
        self._seq = itertools.count(1)

    # ------------------------------------------------------------------ capacity input
    def set_slots(self, worker_id: str, slots_total: int) -> None:
        """The known capacity ceiling bounds admission; the capacity tracker labels observed vs declared values."""
        slots_total = max(1, int(slots_total))
        with self._cond:
            slot = self._workers.setdefault(worker_id, _WorkerSlots(limit=slots_total, ceiling=slots_total))
            if slot.ceiling != slots_total:
                previous_ceiling = slot.ceiling
                slot.ceiling = slots_total
                # Before AIMD has reduced the limit, a newly observed larger worker should start at
                # its full slot count. Preserve an already-adapted limit when only the ceiling changes.
                if slot.limit == previous_ceiling:
                    slot.limit = slots_total
                else:
                    slot.limit = max(1, min(slot.limit, slots_total))
            self._export(worker_id, slot)
            self._cond.notify_all()

    def set_capacity_surface(self, worker_id: str, surface: CapacitySurface | dict[str, Any] | None, *,
                             mode: str = "exact", conservative_monotonic: bool | None = None) -> None:
        """Bind a measured context-bucketed concurrency envelope to a worker; None restores static admission."""
        parsed = surface if isinstance(surface, CapacitySurface) or surface is None else CapacitySurface.from_mapping(
            surface, mode=mode, conservative_monotonic=conservative_monotonic)
        with self._cond:
            slot = self._workers.setdefault(worker_id, _WorkerSlots())
            slot.surface = parsed
            self._export(worker_id, slot)
            self._cond.notify_all()

    def _export(self, worker_id: str, slot: _WorkerSlots) -> None:
        if self.metrics is not None:
            self.metrics.worker_concurrency_limit.set(slot.limit, worker_id=worker_id)
            gauge = getattr(self.metrics, "admission_context_bucket_cap", None)
            if gauge is not None and slot.surface is not None:
                for bucket in slot.surface.buckets:
                    try:
                        bucket_cap = min(slot.ceiling, slot.surface.cap_for(bucket.max_context_tokens))
                    except CapacitySurfaceError:
                        bucket_cap = 0
                    gauge.set(bucket_cap, worker_id=worker_id,
                              context_bucket=str(bucket.max_context_tokens))

    def _context_for(self, slot: _WorkerSlots, ticket: Ticket) -> int | None:
        if slot.surface is None:
            return None
        if ticket.context_tokens is None:
            return slot.surface.max_context_tokens
        return max(0, int(ticket.context_tokens))

    def _surface_fits(self, slot: _WorkerSlots, *, ticket_context: int, worker_id: str,
                      reserved_count: int, reserved_contexts: list[int],
                      ticket: Ticket | None = None) -> bool:
        if slot.inflight + reserved_count >= slot.limit:
            return False
        if slot.surface is None:
            return True
        if ticket_context > slot.surface.max_context_tokens:
            return False
        ceiling = slot.surface.effective_limit(
            ticket_context, [*slot.active_contexts, *reserved_contexts])
        return slot.inflight + reserved_count < min(slot.limit, ceiling)

    def _metric_surface_rejection(self, worker_id: str, reason: str) -> None:
        if self.metrics is not None:
            counter = getattr(self.metrics, "admission_surface_rejections_total", None)
            if counter is not None:
                counter.inc(worker_id=worker_id, reason=reason)

    # ------------------------------------------------------------------ drain (R5)
    def drain(self, worker_id: str, *, since: float | None = None) -> None:
        with self._cond:
            self._drained.setdefault(worker_id, time.time() if since is None else since)
            self._cond.notify_all()

    def undrain(self, worker_id: str) -> None:
        with self._cond:
            self._drained.pop(worker_id, None)
            self._cond.notify_all()

    def drained(self) -> dict[str, float]:
        with self._cond:
            return dict(self._drained)

    def inflight(self, worker_id: str) -> int:
        with self._cond:
            slot = self._workers.get(worker_id)
            return slot.inflight if slot else 0

    def limit(self, worker_id: str) -> int:
        with self._cond:
            slot = self._workers.get(worker_id)
            return slot.limit if slot else 0

    def load_snapshot(self) -> dict[str, tuple[int, int]]:
        """Return an atomic in-process snapshot of active requests and current admitted slot limits."""
        with self._cond:
            return {worker_id: (slot.inflight, slot.limit) for worker_id, slot in self._workers.items()}

    def queue_depth(self, pool: str | None = None) -> int:
        with self._cond:
            if pool is not None:
                return len(self._queues.get(pool, []))
            return sum(len(q) for q in self._queues.values())

    # ------------------------------------------------------------------ admission
    def new_ticket(self, pool: str, *, priority: str = "interactive", client_id: str = "default",
                   deadline: float | None = None, max_wait_seconds: float | None = None,
                   context_tokens: int | None = None) -> Ticket:
        return Ticket(pool=pool, priority=priority if priority in PRIORITIES else "interactive",
                      client_id=client_id, deadline=deadline, seq=next(self._seq),
                      max_wait_seconds=max_wait_seconds, context_tokens=context_tokens)

    def _order_key(self, ticket: Ticket) -> tuple[int, int, int]:
        return (PRIORITIES[ticket.priority], self._served.get((ticket.pool, ticket.client_id), 0), ticket.seq)

    def _wait_limit(self, ticket: Ticket) -> float:
        if ticket.max_wait_seconds is None:
            return self.max_wait_seconds
        return min(self.max_wait_seconds, ticket.max_wait_seconds)

    def _still_waiting(self, ticket: Ticket, now: float) -> bool:
        return (not ticket.cancelled.is_set()
                and (ticket.deadline is None or now < ticket.deadline)
                and now - ticket.enqueued_at < self._wait_limit(ticket))

    def _retry_after(self, pool: str, position: int) -> int:
        durations = [d for slot in self._workers.values() for d in slot.durations]
        typical = statistics.median(durations) if durations else 30.0
        return int(min(120, max(1, round(typical * (position + 1)))))

    def acquire(self, ticket: Ticket, candidates: Callable[[], Iterable[str]], *, wait: bool = True) -> str:
        """Block until a slot on one of ``candidates()`` (ordered by preference) is granted to this ticket.

        ``candidates`` is re-evaluated on every wake so health, drain and capacity changes are honoured while waiting.
        Raises PoolUnavailable when nothing in the pool is eligible at all, AdmissionRejected for queue-full,
        max-wait and deadline, and AdmissionCancelled when the client went away.
        """
        with self._cond:
            queue = self._queues.setdefault(ticket.pool, [])
            # A full waiting queue still permits an immediate grant on idle capacity.
            queued = wait and len(queue) < self.queue_max
            if queued:
                queue.append(ticket)
                self._metric_queue(ticket.pool)

            def check_ticket() -> tuple[float, float]:
                if ticket.cancelled.is_set():
                    raise AdmissionCancelled()
                now = time.monotonic()
                if ticket.deadline is not None and now >= ticket.deadline:
                    raise AdmissionRejected("deadline_exceeded", 504, "deadline passed while queued")
                wait_limit = self._wait_limit(ticket)
                if now - ticket.enqueued_at >= wait_limit:
                    raise AdmissionRejected("capacity_exhausted", 429, f"no capacity in pool '{ticket.pool}' within "
                                            f"{wait_limit:.3f}s",
                                            self._retry_after(ticket.pool, queue.index(ticket) if queued else len(queue)))
                return now, wait_limit

            try:
                while True:
                    check_ticket()
                    eligible = [w for w in candidates() if w not in self._drained]
                    # Eligibility callbacks can outlast a deadline or observe a disconnect.
                    now, wait_limit = check_ticket()
                    if not eligible:
                        raise PoolUnavailable(ticket.pool)
                    # Preserve queue order only where tickets compete for the same worker.
                    ticket.eligible_workers = tuple(eligible)
                    rank = self._order_key(ticket)
                    # Each earlier waiter can consume only one slot, even if it
                    # accepts multiple workers. Preserve its candidate order.
                    reserved: dict[str, int] = {}
                    reserved_contexts: dict[str, list[int]] = {}
                    for other in sorted(queue, key=self._order_key):
                        if self._order_key(other) >= rank:
                            break
                        if not self._still_waiting(other, now):
                            continue
                        for candidate in other.eligible_workers:
                            if candidate in self._drained:
                                continue
                            available = self._workers.setdefault(candidate, _WorkerSlots())
                            count = reserved.get(candidate, 0)
                            other_context = self._context_for(available, other)
                            if other_context is None:
                                fits = available.inflight + count < available.limit
                            else:
                                fits = self._surface_fits(
                                    available, ticket_context=other_context, worker_id=candidate,
                                    reserved_count=count,
                                    reserved_contexts=reserved_contexts.get(candidate, []), ticket=other)
                            if fits:
                                reserved[candidate] = count + 1
                                if other_context is not None:
                                    reserved_contexts.setdefault(candidate, []).append(other_context)
                                break
                    context_rejection: tuple[str, int, int] | None = None
                    surface_blocked: str | None = None
                    for worker_id in eligible:
                        slot = self._workers.setdefault(worker_id, _WorkerSlots())
                        ticket_context = self._context_for(slot, ticket)
                        if ticket_context is None:
                            fits = slot.inflight + reserved.get(worker_id, 0) < slot.limit
                        else:
                            if slot.surface is not None and ticket_context > slot.surface.max_context_tokens:
                                context_rejection = (worker_id, ticket_context, slot.surface.max_context_tokens)
                                continue
                            fits = self._surface_fits(
                                slot, ticket_context=ticket_context, worker_id=worker_id,
                                reserved_count=reserved.get(worker_id, 0),
                                reserved_contexts=reserved_contexts.get(worker_id, []), ticket=ticket)
                            if not fits and slot.inflight + reserved.get(worker_id, 0) < slot.limit:
                                surface_blocked = worker_id
                        if fits:
                            slot.inflight += 1
                            if ticket_context is not None:
                                slot.active_contexts.append(ticket_context)
                            self._served[(ticket.pool, ticket.client_id)] = self._served.get((ticket.pool, ticket.client_id), 0) + 1
                            wait_seconds = max(0.0, time.monotonic() - ticket.enqueued_at)
                            ticket.wait_seconds = wait_seconds
                            ticket.granted_at = time.monotonic()
                            if self.metrics is not None and hasattr(self.metrics, "scheduler_queue_wait_seconds"):
                                self.metrics.scheduler_queue_wait_seconds.observe(wait_seconds, worker_id=worker_id)
                            return worker_id
                    if context_rejection is not None:
                        worker_id, tokens, maximum = context_rejection
                        self._metric_surface_rejection(worker_id, "context_window_exceeded")
                        raise AdmissionRejected(
                            "context_window_exceeded", 413,
                            f"request context {tokens} tokens exceeds qualified capacity surface maximum {maximum} "
                            f"for worker '{worker_id}'")
                    if not wait:
                        if surface_blocked is not None:
                            self._metric_surface_rejection(surface_blocked, "context_bucket_full")
                        raise AdmissionRejected("capacity_exhausted", 429, "no idle capacity")
                    if not queued:
                        raise AdmissionRejected("capacity_exhausted", 429, f"pool '{ticket.pool}' queue is full",
                                                self._retry_after(ticket.pool, len(queue)))
                    remaining = max(0.001, wait_limit - (time.monotonic() - ticket.enqueued_at))
                    if ticket.deadline is not None:
                        remaining = min(remaining, max(0.001, ticket.deadline - time.monotonic()))
                    self._cond.wait(min(0.25, remaining))
            finally:
                if queued:
                    queue.remove(ticket)
                    self._metric_queue(ticket.pool)
                    self._cond.notify_all()

    def _metric_queue(self, pool: str) -> None:
        if self.metrics is not None:
            self.metrics.scheduler_queue_depth.set(len(self._queues.get(pool, [])), pool=pool)

    def release(self, worker_id: str, *, ok: bool | None, duration: float | None = None, distress: bool = False,
                context_tokens: int | None = None) -> None:
        """Free the slot and adapt the limit: halve on explicit distress or failure; add one after healthy completions.

        Pass ok=None when no provider outcome was observed.
        Whole-call duration is deliberately not a distress signal: prompt and output lengths change it even when the
        engine is healthy. Timeouts and provider failures pass ``distress=True``; successful long generations remain
        healthy and can use the capacity ceiling supplied by the tracker. ``context_tokens`` releases the matching
        context-bucket occupancy for a worker with a capacity surface.
        """
        with self._cond:
            slot = self._workers.setdefault(worker_id, _WorkerSlots())
            slot.inflight = max(0, slot.inflight - 1)
            if slot.active_contexts:
                if context_tokens is not None and max(0, int(context_tokens)) in slot.active_contexts:
                    slot.active_contexts.remove(max(0, int(context_tokens)))
                else:
                    slot.active_contexts.pop(0)
            if duration is not None and ok:
                slot.durations.append(duration)
            if distress or ok is False:
                slot.limit = max(1, slot.limit // 2)
                slot.healthy_streak = 0
            elif ok:
                slot.healthy_streak += 1
                if slot.healthy_streak >= self.aimd_increase_after and slot.limit < slot.ceiling:
                    slot.limit += 1
                    slot.healthy_streak = 0
            self._export(worker_id, slot)
            self._cond.notify_all()
