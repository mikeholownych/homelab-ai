"""Bounded, process-local idempotency for authenticated inference requests."""

from __future__ import annotations

import asyncio
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field

from starlette.responses import JSONResponse, Response, StreamingResponse


@dataclass
class Entry:
    digest: bytes
    ready: threading.Event = field(default_factory=threading.Event)
    response: CachedResponse | None = None
    expires: float = 0


@dataclass(frozen=True)
class CachedResponse:
    status: int
    headers: tuple[tuple[bytes, bytes], ...]
    body: bytes
    streaming: bool

    def replay(self) -> Response:
        headers = [
            (k, v)
            for k, v in self.headers
            if k.lower() not in (b"content-length", b"x-idempotency-replayed")
        ]
        headers.append((b"x-idempotency-replayed", b"true"))
        if self.streaming:

            async def chunks():
                for offset in range(0, len(self.body), 65536):
                    yield self.body[offset : offset + 65536]

            response = StreamingResponse(chunks(), status_code=self.status)
        else:
            response = Response(self.body, status_code=self.status)
        response.raw_headers = headers
        if not self.streaming:
            response.raw_headers.append(
                (b"content-length", str(len(self.body)).encode())
            )
        return response


class InMemoryIdempotencyStore:
    """Keep active reservations until release and evict completed entries by LRU."""

    def __init__(
        self,
        max_entries: int = 2048,
        ttl_seconds: float = 900.0,
        max_payload_bytes: int = 2 * 1024 * 1024,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_entries < 1 or ttl_seconds <= 0 or max_payload_bytes < 1:
            raise ValueError("idempotency limits must be positive")
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self.max_payload_bytes = max_payload_bytes
        self.clock = clock
        self._entries: OrderedDict[tuple[str, str, str, str], Entry] = OrderedDict()
        self._lock = threading.Lock()

    def _expire(self) -> None:
        now = self.clock()
        for key, entry in list(self._entries.items()):
            if entry.response is not None and entry.expires <= now:
                del self._entries[key]

    def acquire(
        self, key: tuple[str, str, str, str], digest: bytes
    ) -> tuple[str, Entry | None]:
        with self._lock:
            self._expire()
            entry = self._entries.get(key)
            if entry is not None:
                if entry.digest != digest:
                    return "mismatch", None
                self._entries.move_to_end(key)
                return ("replay" if entry.response is not None else "pending"), entry
            if len(self._entries) >= self.max_entries:
                victim = next(
                    (k for k, e in self._entries.items() if e.response is not None),
                    None,
                )
                if victim is None:
                    return "full", None
                del self._entries[victim]
            entry = Entry(digest)
            self._entries[key] = entry
            return "acquired", entry

    def finish(
        self,
        key: tuple[str, str, str, str],
        entry: Entry,
        response: CachedResponse | None,
    ) -> None:
        with self._lock:
            if self._entries.get(key) is entry:
                if response is None:
                    del self._entries[key]
                else:
                    entry.response = response
                    entry.expires = self.clock() + self.ttl_seconds
                    self._entries.move_to_end(key)
            entry.ready.set()

    async def reserve(
        self, key: tuple[str, str, str, str], digest: bytes
    ) -> tuple[str, Entry | None]:
        state, entry = self.acquire(key, digest)
        if state == "pending" and entry is not None:
            # Keep coalescing bounded without occupying the shared executor.
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 0.25
            while (
                not entry.ready.is_set() and (remaining := deadline - loop.time()) > 0
            ):
                await asyncio.sleep(min(0.02, remaining))
            state, entry = self.acquire(key, digest)
        return state, entry


def reservation_error(state: str) -> Response:
    if state == "mismatch":
        return JSONResponse(
            {"error": {"code": "idempotency_key_mismatch"}}, status_code=422
        )
    if state == "pending":
        return JSONResponse(
            {"error": {"code": "idempotency_in_flight"}},
            status_code=409,
            headers={"Retry-After": "2"},
        )
    return JSONResponse(
        {"error": {"code": "idempotency_store_full"}},
        status_code=503,
        headers={"Retry-After": "2"},
    )


class ReservedResponse(Response):
    """Commit only after a complete successful ASGI send, including SSE completion."""

    def __init__(
        self,
        response: Response,
        store: InMemoryIdempotencyStore,
        key: tuple[str, str, str, str],
        entry: Entry,
    ) -> None:
        super().__init__()
        self.response = response
        self.store = store
        self.key = key
        self.entry = entry

    async def __call__(self, scope, receive, send) -> None:
        body = bytearray()
        status = 0
        headers = ()
        complete = False
        overflow = False
        streaming = isinstance(self.response, StreamingResponse)

        async def capture(message):
            nonlocal status, headers, complete, overflow
            await send(message)
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = tuple(message["headers"])
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                if len(body) + len(chunk) > self.store.max_payload_bytes:
                    overflow = True
                    body.clear()
                if not overflow:
                    body.extend(chunk)
                complete = not message.get("more_body", False)

        cached = None
        try:
            await self.response(scope, receive, capture)
            stream_ok = not streaming or getattr(self.response, "cache_success", False)
            if complete and not overflow and 200 <= status < 300 and stream_ok:
                cached = CachedResponse(status, headers, bytes(body), streaming)
        finally:
            self.store.finish(self.key, self.entry, cached)
