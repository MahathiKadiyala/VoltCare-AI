from __future__ import annotations

from collections import defaultdict, deque
from threading import Lock
from time import monotonic


class InMemoryRateLimiter:
    """Single-process sliding-window limiter for the initial single-worker API."""

    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def consume(self, key: str, limit: int, window_seconds: int) -> int | None:
        now = monotonic()
        cutoff = now - window_seconds
        with self._lock:
            events = self._events[key]
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= limit:
                return max(1, int(events[0] + window_seconds - now + 0.999))
            events.append(now)
            if len(self._events) > 5000:
                expired = [
                    event_key
                    for event_key, values in self._events.items()
                    if not values or values[-1] <= cutoff
                ]
                for event_key in expired:
                    self._events.pop(event_key, None)
                while len(self._events) > 5000:
                    self._events.pop(next(iter(self._events)))
            return None
