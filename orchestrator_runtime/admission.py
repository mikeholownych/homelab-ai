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
from typing import Callable, Iterable

PRIORITIES = {"interactive": 0, "batch": 1, "background": 2}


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

    def _export(self, worker_id: str, slot: _WorkerSlots) -> None:
        if self.metrics is not None:
            self.metrics.worker_concurrency_limit.set(slot.limit, worker_id=worker_id)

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
                   deadline: float | None = None, max_wait_seconds: float | None = None) -> Ticket:
        return Ticket(pool=pool, priority=priority if priority in PRIORITIES else "interactive",
                      client_id=client_id, deadline=deadline, seq=next(self._seq),
                      max_wait_seconds=max_wait_seconds)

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
                            if available.inflight + count < available.limit:
                                reserved[candidate] = count + 1
                                break
                    for worker_id in eligible:
                        slot = self._workers.setdefault(worker_id, _WorkerSlots())
                        if slot.inflight + reserved.get(worker_id, 0) < slot.limit:
                            slot.inflight += 1
                            self._served[(ticket.pool, ticket.client_id)] = self._served.get((ticket.pool, ticket.client_id), 0) + 1
                            wait_seconds = max(0.0, time.monotonic() - ticket.enqueued_at)
                            ticket.wait_seconds = wait_seconds
                            ticket.granted_at = time.monotonic()
                            if self.metrics is not None and hasattr(self.metrics, "scheduler_queue_wait_seconds"):
                                self.metrics.scheduler_queue_wait_seconds.observe(wait_seconds, worker_id=worker_id)
                            return worker_id
                    if not wait:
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

    def release(self, worker_id: str, *, ok: bool | None, duration: float | None = None, distress: bool = False) -> None:
        """Free the slot and adapt the limit: halve on explicit distress or failure; add one after healthy completions.

        Pass ok=None when no provider outcome was observed.
        Whole-call duration is deliberately not a distress signal: prompt and output lengths change it even when the
        engine is healthy. Timeouts and provider failures pass ``distress=True``; successful long generations remain
        healthy and can use the capacity ceiling supplied by the tracker.
        """
        with self._cond:
            slot = self._workers.setdefault(worker_id, _WorkerSlots())
            slot.inflight = max(0, slot.inflight - 1)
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
