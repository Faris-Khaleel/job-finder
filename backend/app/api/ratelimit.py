"""In-process inbound rate limiter for the REST API.

A sliding window per caller (API key hash, else client address). It is
deliberately in-process: this is a single-operator self-hosted service. If it
is ever run behind multiple API replicas, move the counters to Postgres/Redis.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable


class RateLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window_seconds
        self.clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        if self.limit <= 0:
            return True, 0
        now = self.clock()
        with self._lock:
            if len(self._hits) > 1000:
                cutoff = now - self.window
                for stale_key in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
                    del self._hits[stale_key]
            hits = self._hits[key]
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                retry_after = max(1, math.ceil(self.window - (now - hits[0])))
                return False, retry_after
            hits.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def caller_key(api_key: str | None, client_host: str | None, expected_key: str = "") -> str:
    """Bucket by a *valid* API key, otherwise by client address.

    An unvalidated header must not mint a fresh bucket: otherwise sending a
    random X-API-Key per request bypasses the limiter and grows memory without
    bound.
    """
    if api_key and expected_key and hmac.compare_digest(api_key.encode(), expected_key.encode()):
        return "key:" + hashlib.sha256(api_key.encode()).hexdigest()[:16]
    return "ip:" + (client_host or "unknown")
